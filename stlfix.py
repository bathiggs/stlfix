#!/usr/bin/env python3
"""stlfix: repair 3D models for printing. Run `stlfix --help` for usage."""
import multiprocessing
import os
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import trimesh
import pymeshfix


@contextmanager
def step(msg):
    """Show a step with a live timer so you can tell it hasn't frozen."""
    done = threading.Event()
    start = time.time()
    spin = "|/-\\"

    def tick():
        i = 0
        while not done.wait(0.25):
            sys.stdout.write(f"\r  {spin[i % 4]} {msg}... {time.time() - start:.0f}s ")
            sys.stdout.flush()
            i += 1

    t = threading.Thread(target=tick, daemon=True)
    sys.stdout.write(f"  - {msg}...")
    sys.stdout.flush()
    t.start()
    try:
        yield
    finally:
        done.set()
        t.join()
        sys.stdout.write(f"\r  ✓ {msg} ({time.time() - start:.1f}s)      \n")
        sys.stdout.flush()


def classify_bodies(mesh):
    """Split into separate shells and mark which ones are hollow pockets.

    Returns a list of (body, is_cavity). A shell that sits inside another
    shell is a pocket (a hollow inside the part), not a separate solid.
    """
    bodies = mesh.split(only_watertight=False)
    closed = [b for b in bodies if b.is_watertight]
    if len(closed) < 2 or len(closed) > 60:
        return [(b, False) for b in bodies]
    pos = []
    for b in closed:
        c = b.copy()
        if c.volume < 0:
            c.invert()
        pos.append(c)
    out = [(b, False) for b in bodies if not b.is_watertight]
    for i, b in enumerate(closed):
        probe = b.vertices[:1]
        depth = 0
        for j, other in enumerate(pos):
            if i == j or abs(other.volume) <= abs(pos[i].volume):
                continue
            try:
                if other.contains(probe)[0]:
                    depth += 1
            except Exception:
                pass
        out.append((b, depth % 2 == 1))
    return out


def report(mesh):
    """Count the problems Bambu Studio complains about."""
    edges = mesh.edges_sorted
    _, counts = np.unique(edges, axis=0, return_counts=True)
    open_edges = int((counts == 1).sum())
    nonmanifold = int((counts > 2).sum())
    parts = classify_bodies(mesh)
    inverted = sum(1 for b, cav in parts if b.is_watertight and (b.volume < 0) != cav)
    return {
        "triangles": len(mesh.faces),
        "bodies": sum(1 for _, cav in parts if not cav),
        "hollow pockets": sum(1 for _, cav in parts if cav),
        "open (hole) edges": open_edges,
        "non-manifold edges": nonmanifold,
        "winding consistent": bool(mesh.is_winding_consistent),
        "inside-out bodies": inverted,
        "watertight": bool(mesh.is_watertight),
    }


def show(title, r):
    print(f"  {title}")
    for k, v in r.items():
        print(f"    {k:<20} {v}")


QUICK_BUDGET = 30  # seconds the quick repair may spend before switching methods
_pool = None


def _meshfix(v, f):
    mf = pymeshfix.MeshFix(v, f)
    mf.repair(joincomp=False, remove_smallest_components=False)
    return np.asarray(mf.points), np.asarray(mf.faces)


def _run_meshfix(v, f, timeout):
    """Run MeshFix in a helper process so a stuck piece can be abandoned."""
    global _pool
    if _pool is None:
        _pool = multiprocessing.get_context("spawn").Pool(1)
    job = _pool.apply_async(_meshfix, (v, f))
    try:
        return job.get(timeout=max(timeout, 1))
    except multiprocessing.TimeoutError:
        _pool.terminate()
        _pool = None
        return None


def fix_body(body, deadline):
    """Repair one separate body (shell)."""
    if body.is_watertight and body.is_winding_consistent and body.volume > 0:
        return body  # already clean, leave it alone
    res = _run_meshfix(np.asarray(body.vertices, dtype=float),
                       np.asarray(body.faces, dtype=np.int32),
                       deadline - time.time())
    if res is None:
        return body  # ran out of time; the caller will switch methods
    fixed = trimesh.Trimesh(res[0], res[1], process=True)
    if len(fixed.faces) == 0:
        return body  # meshfix gave up; keep the original rather than lose it
    trimesh.repair.fix_normals(fixed)
    if fixed.is_watertight and fixed.volume < 0:
        fixed.invert()
    return fixed


def quick_repair(mesh):
    """Patch the existing surface. Exact, but gives up on badly shredded meshes."""
    bodies = mesh.split(only_watertight=False)
    total_area = sum(b.area for b in bodies) or 1.0
    kept, dropped = [], 0
    deadline = time.time() + QUICK_BUDGET
    for n, b in enumerate(bodies, 1):
        if time.time() > deadline:
            return None
        with step(f"Repairing piece {n} of {len(bodies)}"):
            fb = fix_body(b, deadline)
        # A loose scrap (stray triangles that can't form a solid) is junk:
        # it can't print and it's what keeps the errors coming back.
        if not fb.is_watertight and fb.area < 0.02 * total_area:
            dropped += 1
            continue
        kept.append(fb)
    if not kept:
        return None
    if dropped:
        print(f"  Removed {dropped} loose scrap(s) of stray triangles.")
    fixed = trimesh.util.concatenate(kept)
    if len(kept) > 1 and all(k.is_watertight for k in kept):
        # Shells inside other shells are hollow pockets: keep them hollow.
        parts = classify_bodies(fixed)
        solids = [b for b, cav in parts if not cav]
        pockets = [b for b, cav in parts if cav]
        for b in solids + pockets:
            if b.volume < 0:
                b.invert()
        # Merge overlapping/touching bodies into one clean solid, like
        # Bambu's Mesh Boolean union but done properly.
        try:
            with step(f"Merging {len(kept)} pieces"):
                merged = (trimesh.boolean.union(solids, engine="manifold")
                          if len(solids) > 1 else solids[0])
                if pockets:
                    merged = trimesh.boolean.difference([merged] + pockets, engine="manifold")
            if merged.is_watertight and len(merged.faces) > 0:
                fixed = merged
                if len(solids) > 1:
                    print(f"  Merged {len(solids)} bodies into one solid.")
        except Exception as e:
            print(f"  (Couldn't merge bodies: {e}; keeping them separate.)")
    fixed.merge_vertices()
    fixed.remove_unreferenced_vertices()
    return fixed


def occupancy(mesh, max_cells=6e7, min_pitch=0.05):
    """Voxelize: which small cubes are inside the part.

    Counts surfaces crossed along straight lines (so overlapping or
    duplicated faces don't matter) in all three directions and takes the
    majority. Returns (grid, lowest corner, cell size per axis).
    """
    lo, hi = mesh.bounds
    ext = hi - lo
    target = max(min_pitch, float((np.prod(ext + 0.2) / max_cells) ** (1 / 3)))
    # Fit a whole number of cells along each side so the outer size is exact.
    nx, ny, nz = np.maximum(np.ceil(ext / target).astype(int), 1)
    px, py, pz = ext / np.array([nx, ny, nz])

    centers = [lo[k] + (np.arange(n) + 0.5) * p
               for k, (n, p) in enumerate(zip((nx, ny, nz), (px, py, pz)))]

    def inside_along(axis):
        """Inside/outside test using straight lines along one axis."""
        u_ax, v_ax = [k for k in range(3) if k != axis]
        cu, cv, cw = centers[u_ax], centers[v_ax], centers[axis]
        nu, nv, nw = len(cu), len(cv), len(cw)
        pu, pv = (px, py, pz)[u_ax], (px, py, pz)[v_ax]
        keep = np.abs(mesh.face_normals[:, axis]) > 1e-9
        tris = mesh.triangles[keep][:, :, [u_ax, v_ax, axis]]
        signs = np.sign(mesh.face_normals[keep, axis])
        cols, ws, ss = [], [], []
        for (a, b, c), sgn in zip(tris, signs):
            x0, x1 = min(a[0], b[0], c[0]), max(a[0], b[0], c[0])
            y0, y1 = min(a[1], b[1], c[1]), max(a[1], b[1], c[1])
            i0 = max(int(np.ceil((x0 - lo[u_ax]) / pu - 0.5)), 0)
            i1 = min(int(np.floor((x1 - lo[u_ax]) / pu - 0.5)), nu - 1)
            j0 = max(int(np.ceil((y0 - lo[v_ax]) / pv - 0.5)), 0)
            j1 = min(int(np.floor((y1 - lo[v_ax]) / pv - 0.5)), nv - 1)
            if i1 < i0 or j1 < j0:
                continue
            I, J = np.meshgrid(np.arange(i0, i1 + 1), np.arange(j0, j1 + 1), indexing="ij")
            I, J = I.ravel(), J.ravel()
            v0, v1 = b[:2] - a[:2], c[:2] - a[:2]
            d = v0[0] * v1[1] - v0[1] * v1[0]
            if abs(d) < 1e-14:
                continue
            wx, wy = cu[I] - a[0], cv[J] - a[1]
            u = (wx * v1[1] - wy * v1[0]) / d
            v = (v0[0] * wy - v0[1] * wx) / d
            ins = (u >= 0) & (v >= 0) & (u + v <= 1)
            if not ins.any():
                continue
            cols.append(I[ins] * nv + J[ins])
            ws.append(a[2] + u[ins] * (b[2] - a[2]) + v[ins] * (c[2] - a[2]))
            ss.append(np.full(int(ins.sum()), -sgn, dtype=np.int16))
        if not cols:
            return np.zeros((nx, ny, nz), dtype=bool)
        cols, ws, ss = np.concatenate(cols), np.concatenate(ws), np.concatenate(ss)
        grid = np.zeros((nu * nv, nw + 1), dtype=np.int16)
        np.add.at(grid, (cols, np.searchsorted(cw, ws)), ss)
        occ = (np.cumsum(grid, axis=1, dtype=np.int16)[:, :nw] > 0).reshape(nu, nv, nw)
        # put axes back in x, y, z order
        order = [0, 0, 0]
        order[u_ax], order[v_ax], order[axis] = 0, 1, 2
        return np.transpose(occ, order)

    # Look along all three directions and go with the majority, so a gap
    # in one surface can't punch a hole in the rebuilt part.
    votes = inside_along(0).astype(np.uint8)
    votes += inside_along(1)
    votes += inside_along(2)
    return votes >= 2, lo, np.array([px, py, pz])


def surface_from_grid(occ, lo, cell, keep_faces):
    """Wrap a clean, simplified surface around a voxel grid."""
    from skimage import measure
    import fast_simplification

    occ = np.pad(occ, 1)
    verts, faces, _, _ = measure.marching_cubes(occ.astype(np.float32), 0.5)
    del occ
    verts = (verts - 0.5) * cell + lo
    # The raw result has millions of tiny triangles; thin it out. Gentler
    # settings are tried if a pass pinches the surface anywhere.
    out = None
    if len(faces) > keep_faces:
        for agg in (7, 4, 2):
            v2, f2 = fast_simplification.simplify(
                verts.astype(np.float32), faces.astype(np.int32),
                target_reduction=1 - keep_faces / len(faces), agg=agg)
            cand = orient(tidy(trimesh.Trimesh(v2, f2, process=True)))
            if is_clean(report(cand)):
                out = cand
                break
    if out is None:
        out = orient(tidy(trimesh.Trimesh(verts, faces, process=True)))
    return out


def rebuild_solid(mesh, max_cells=6e7):
    """Heavy-duty fix: re-create the part as one clean solid.

    Edges get softened by about half the detail size, which is far below
    what a 0.4 mm nozzle can print.
    """
    occ, lo, cell = occupancy(mesh, max_cells)
    if not occ.any():
        return None, float(cell.max())
    keep_faces = max(100_000, 3 * len(mesh.faces))
    return surface_from_grid(occ, lo, cell, keep_faces), float(cell.max())


def hollow(mesh, wall, hole=3.0):
    """Hollow a solid part to `wall` mm and drill a drain and a vent hole
    into every hollow, so resin can get out. Returns (mesh, info) or
    (None, reason)."""
    from scipy import ndimage

    if not mesh.is_watertight:
        return None, "the part isn't a closed solid"
    solid_ml = mesh.volume / 1000
    occ, lo, cell = occupancy(mesh, max_cells=3e7, min_pitch=wall / 4)
    if cell.max() > wall / 2:
        print(f"  (Part is large, so the wall is accurate to about {cell.max():.1f} mm.)")
    dist = ndimage.distance_transform_edt(np.pad(occ, 1), sampling=cell)[1:-1, 1:-1, 1:-1]
    inner = dist > wall
    del dist
    labels, n = ndimage.label(inner)
    if n == 0:
        return None, f"no part of it is thicker than {2 * wall:g} mm, so there's nothing to hollow"
    # Skip specks too small to matter.
    sizes = ndimage.sum(inner, labels, range(1, n + 1)) * np.prod(cell)
    keep_ids = [i + 1 for i, v in enumerate(sizes) if v >= max(20.0, (2 * wall) ** 3)]
    if not keep_ids:
        return None, "the thick areas are too small to be worth hollowing"
    inner = np.isin(labels, keep_ids)
    core = surface_from_grid(inner, lo, cell, keep_faces=60_000)
    cutters = [core]
    holes = []
    for cav in core.split(only_watertight=False):
        low = cav.vertices[np.argmin(cav.vertices[:, 2])]
        high = cav.vertices[np.argmax(cav.vertices[:, 2])]
        for kind, p in (("drain", low), ("vent", high)):
            q = trimesh.proximity.closest_point(mesh, [p])[0][0]
            d = q - p
            length = np.linalg.norm(d)
            d = d / length if length > 1e-6 else np.array([0, 0, -1.0 if kind == "drain" else 1.0])
            seg = np.array([p - d * 1.0, q + d * 1.0])
            cutters.append(trimesh.creation.cylinder(radius=hole / 2, segment=seg, sections=24))
            holes.append((kind, q))
    out = trimesh.boolean.difference([mesh] + cutters, engine="manifold")
    out = orient(tidy(out))
    if not out.is_watertight:
        return None, "the hollowed result didn't come out clean"
    info = {"before_ml": solid_ml, "after_ml": out.volume / 1000,
            "hollows": len(holes) // 2, "holes": holes, "cell": float(cell.max())}
    return out, info


def _fibonacci_dirs(n=500):
    i = np.arange(n) + 0.5
    phi = np.arccos(1 - 2 * i / n)
    theta = np.pi * (1 + 5 ** 0.5) * i
    d = np.c_[np.cos(theta) * np.sin(phi), np.sin(theta) * np.sin(phi), np.cos(phi)]
    return np.vstack([np.eye(3), -np.eye(3), d])


def support_scores(mesh, ups, resin):
    """Rough 'how much support would this need' for each up-direction (mm²)."""
    normals, areas = mesh.face_normals, mesh.area_faces
    cents, verts = mesh.triangles_center, mesh.vertices
    scores = np.empty(len(ups))
    for k in range(0, len(ups), 40):
        U = ups[k:k + 40].T
        nz = normals @ U                      # how much each face points up
        h = cents @ U - (verts @ U).min(axis=0)  # height above the plate
        if resin:
            # Resin: down-facing areas need supports, and big flat areas
            # parallel to the screen cause suction and failed layers.
            sc = (areas[:, None] * (nz < -0.5)).sum(0) + 0.5 * (areas[:, None] * (np.abs(nz) > 0.98)).sum(0)
        else:
            over = (nz < -0.707) & (h > 0.3)   # steeper than 45° and off the bed
            base = (nz < -0.999) & (h <= 0.3)   # flat on the bed: good grip
            sc = (areas[:, None] * over).sum(0) - 0.1 * (areas[:, None] * base).sum(0)
        scores[k:k + 40] = sc
    return scores


def best_orientation(mesh, resin):
    """Find the rotation that needs the least support. Returns (matrix, info)."""
    ups = _fibonacci_dirs()
    scores = support_scores(mesh, ups, resin)
    now = support_scores(mesh, np.array([[0, 0, 1.0]]), resin)[0]
    best = int(np.argmin(scores))
    # Express it as "turn around X, then around Y", easy to type into a slicer.
    ux, uy, uz = ups[best]
    a = np.arctan2(uy, uz)
    b = np.arctan2(-ux, np.hypot(uy, uz))
    R = (trimesh.transformations.rotation_matrix(b, [0, 1, 0])
         @ trimesh.transformations.rotation_matrix(a, [1, 0, 0]))
    return R, {"now": now, "best": scores[best],
               "angles": (np.degrees(a) + 0.0, np.degrees(b) + 0.0)}


def report_orientation(mesh, resin):
    with step("Trying 500 orientations"):
        R, o = best_orientation(mesh, resin)
    gain = o["now"] - o["best"]
    if gain < max(0.1 * abs(o["now"]), 50):
        print("  ✓ Orientation: the current one is already about as good as it gets.")
        return None
    rx, ry = o["angles"]
    what = "support / suction score" if resin else "area needing support"
    print(f"  Orientation: rotating {rx:.0f}° around X, then {ry:.0f}° around Y, cuts the {what}"
          f" from ~{max(o['now'], 0) / 100:.0f} cm² to ~{max(o['best'], 0) / 100:.0f} cm².")
    return R


def post_process(mesh, opts, can_rotate):
    """Optional extras after repair: orientation, then hollowing (so the
    drain holes end up at the bottom of the final orientation).
    Returns (mesh, changed)."""
    changed = False
    if opts.get("orient"):
        R = report_orientation(mesh, opts.get("resin", False))
        if R is not None:
            if can_rotate:
                mesh = mesh.copy()
                mesh.apply_transform(R)
                lo, hi = mesh.bounds
                mesh.apply_translation([-(lo[0] + hi[0]) / 2, -(lo[1] + hi[1]) / 2, -lo[2]])
                print("  Applied that rotation to the saved file.")
                changed = True
            else:
                print("  (Not applied inside a 3MF: type those angles into your slicer's rotate tool,"
                      " or use --stl to get a rotated STL.)")
    if opts.get("hollow"):
        wall = opts["hollow"]
        with step(f"Hollowing to {wall:g} mm walls"):
            out, info = hollow(mesh, wall)
        if out is None:
            print(f"  Didn't hollow: {info}.")
        else:
            saved = info["before_ml"] - info["after_ml"]
            print(f"  Hollowed: {info['before_ml']:.1f} ml → {info['after_ml']:.1f} ml of resin"
                  f" (saves {saved:.1f} ml, {saved / info['before_ml']:.0%}).")
            for kind, q in info["holes"]:
                print(f"    {kind} hole at x={q[0]:.0f} y={q[1]:.0f} z={q[2]:.0f}")
            mesh, changed = out, True
    return mesh, changed


def orient(mesh):
    """Make every face point outward."""
    trimesh.repair.fix_normals(mesh)
    if mesh.is_watertight and mesh.volume < 0:
        mesh.invert()
    return mesh


def tidy(mesh):
    """Weld near-identical points, drop zero-size slivers and duplicates."""
    mesh.merge_vertices(digits_vertex=5)
    mesh.update_faces(mesh.nondegenerate_faces(height=1e-7))
    mesh.update_faces(mesh.unique_faces())
    mesh.remove_unreferenced_vertices()
    return mesh


def is_clean(r):
    return (r["non-manifold edges"] == 0 and r["open (hole) edges"] == 0
            and r["inside-out bodies"] == 0)


def repair(mesh, force_rebuild=False):
    """Repair one mesh. Returns the fixed mesh, or None if it couldn't."""
    mesh = tidy(mesh)
    with step(f"Checking {len(mesh.faces):,} triangles"):
        before = report(mesh)
    show("Before:", before)

    fixed = None
    shredded = before["non-manifold edges"] > 50 or before["bodies"] > 50
    if is_clean(before) and not force_rebuild:
        print("  Already clean.")
        mesh.already_clean = True
        return mesh
    if not (force_rebuild or shredded):
        fixed = quick_repair(mesh)
        if fixed is not None:
            with step("Checking the quick repair"):
                if not is_clean(report(tidy(fixed.copy()))):
                    fixed = None
    if fixed is None:
        print("  This mesh is too tangled to patch, so rebuilding it as one clean solid.")
        with step("Rebuilding solid (can take up to a minute)"):
            fixed, pitch = rebuild_solid(mesh)
        if fixed is None:
            print("✗ Couldn't rebuild this one.")
            return None
        print(f"  Rebuilt at {pitch:.2f} mm detail.")
    return fixed


def finish(after, out):
    show("After:", after)
    ok = is_clean(after)
    print(("✓ Saved " if ok else "⚠ Saved (some problems remain) ") + str(out))
    if after["non-manifold edges"] and after["bodies"] > 1:
        print("  Leftover non-manifold edges usually mean two pieces touch only along"
              " an edge or corner.\n  Move the added part so it overlaps a little"
              " (0.1 mm or more), re-export, and run stlfix again.")
    return ok


def fix_mesh_file(path, out, opts):
    with step("Loading file"):
        mesh = trimesh.load(path, force="mesh", process=True)
    fixed = repair(mesh, opts["rebuild"])
    if fixed is None:
        print("  Original left untouched.")
        return False
    was_clean = getattr(fixed, "already_clean", False)
    fixed, changed = post_process(fixed, opts, can_rotate=True)
    if was_clean and not changed:
        print("✓ Nothing to fix, so no new file was written.")
        return "clean"
    with step("Saving"):
        fixed.export(out)
    # Check the saved file itself, read back the way a slicer reads it.
    with step("Re-checking the saved file"):
        after = report(tidy(trimesh.load(out, force="mesh", process=True)))
    return finish(after, out)


# ---------- 3MF: fix the meshes in place, keep everything else ----------

NS = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"


def _mesh_objects(xml_bytes):
    from lxml import etree
    root = etree.fromstring(xml_bytes)
    return root, root.findall(f".//{{{NS}}}object[{{{NS}}}mesh]")


def _read_mesh(obj):
    m = obj.find(f"{{{NS}}}mesh")
    vs = m.find(f"{{{NS}}}vertices").findall(f"{{{NS}}}vertex")
    ts = m.find(f"{{{NS}}}triangles").findall(f"{{{NS}}}triangle")
    v = np.array([[float(e.get("x")), float(e.get("y")), float(e.get("z"))] for e in vs])
    f = np.array([[int(e.get("v1")), int(e.get("v2")), int(e.get("v3"))] for e in ts])
    return trimesh.Trimesh(v, f, process=True)


def _write_mesh(obj, mesh):
    from lxml import etree
    m = obj.find(f"{{{NS}}}mesh")
    for tag, rows, fmt in (
        ("vertices", mesh.vertices, lambda r: {"x": f"{r[0]:.7g}", "y": f"{r[1]:.7g}", "z": f"{r[2]:.7g}"}),
        ("triangles", mesh.faces, lambda r: {"v1": str(r[0]), "v2": str(r[1]), "v3": str(r[2])}),
    ):
        holder = m.find(f"{{{NS}}}{tag}")
        for child in list(holder):
            holder.remove(child)
        child_tag = f"{{{NS}}}{tag[:-1] if tag == 'triangles' else 'vertex'}"
        for r in rows:
            etree.SubElement(holder, child_tag, fmt(r))


def fix_3mf(path, out, opts):
    """Repair every part inside a 3MF, keeping plates and settings."""
    import zipfile
    from lxml import etree

    with zipfile.ZipFile(path) as z:
        entries = [(i, z.read(i.filename)) for i in z.infolist()]
    models = [n for n, (i, _) in enumerate(entries) if i.filename.lower().endswith(".model")]
    total = sum(len(_mesh_objects(entries[n][1])[1]) for n in models)
    print(f"  Found {total} part(s) inside the 3MF.")
    ok_all, part, new_entries, changed = True, 0, list(entries), False
    for n in models:
        info, data = entries[n]
        root, objs = _mesh_objects(data)
        if not objs:
            continue
        for obj in objs:
            part += 1
            print(f"\n  ── Part {part} of {total} ──")
            fixed = repair(_read_mesh(obj), opts["rebuild"])
            if fixed is None:
                ok_all = False
                print("  Left this part as it was.")
                continue
            was_clean = getattr(fixed, "already_clean", False)
            fixed, extra = post_process(fixed, opts, can_rotate=False)
            if was_clean and not extra:
                continue
            changed = True
            fixed = tidy(fixed)
            _write_mesh(obj, fixed)
            after = report(fixed)
            show("After:", after)
            ok_all &= is_clean(after)
        new_entries[n] = (info, etree.tostring(root, xml_declaration=True,
                                               encoding="UTF-8", standalone=None))
    if not changed and ok_all:
        print("\n✓ Nothing to fix, so no new file was written.")
        return "clean"
    with step("Saving"):
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for info, data in new_entries:
                name = info.filename.lower()
                # Old sliced G-code would no longer match the fixed model.
                if name.endswith(".gcode") or name.endswith(".gcode.md5"):
                    continue
                z.writestr(info.filename, data, zipfile.ZIP_DEFLATED)
    print(("\n✓ Saved " if ok_all else "\n⚠ Saved (some problems remain) ") + str(out))
    print("  Your plates, print settings and filament choices are kept."
          " Any painted colors or seams on the fixed parts are reset.")
    return ok_all


# ---------- printability hints ----------

PRINTERS = {
    # name: (build volume in mm, thinnest reliable wall in mm, kind)
    "x1c": ((256, 256, 256), 0.8, "fdm"),
    "photon": ((115, 65, 155), 0.4, "resin"),
}


def wall_thickness(mesh, samples=3000):
    """Estimate local wall thickness by shooting rays inward from the surface."""
    if not mesh.is_watertight or len(mesh.faces) == 0:
        return None
    pts, fidx = trimesh.sample.sample_surface_even(mesh, samples, seed=1) \
        if hasattr(trimesh.sample, "sample_surface_even") else trimesh.sample.sample_surface(mesh, samples)
    normals = mesh.face_normals[fidx]
    origins = pts - normals * 1e-4
    locs, ray_i, tri_i = mesh.ray.intersects_location(origins, -normals, multiple_hits=False)
    if len(ray_i) == 0:
        return None
    # Ignore hits on a neighboring face at a sharp corner: a real opposite
    # wall faces the other way.
    facing = (mesh.face_normals[tri_i] * normals[ray_i]).sum(axis=1) < -0.5
    d = np.linalg.norm(locs - pts[ray_i], axis=1)
    keep = facing & (d > 1e-3)
    return d[keep], pts[ray_i][keep]


def analyze(mesh, printer, resin):
    """Print plain-English warnings about things that won't print well."""
    (bx, by, bz), min_wall, kind = PRINTERS[printer]
    label = {"x1c": "X1C", "photon": "Photon"}[printer]
    notes = []
    ext = mesh.extents
    xy, bed_xy = sorted(ext[:2]), sorted((bx, by))
    diag_ok = (xy[0] + xy[1]) / np.sqrt(2) <= bed_xy[0] and ext[2] <= bz
    if (xy[0] > bed_xy[0] or xy[1] > bed_xy[1]) and diag_ok and bed_xy[0] == bed_xy[1]:
        notes.append(f"Only fits the {label} turned diagonally: part is {ext[0]:.0f} x {ext[1]:.0f} mm,"
                     f" bed is {bx} x {by} mm. Rotate it 45° on the plate.")
    elif xy[0] > bed_xy[0] or xy[1] > bed_xy[1] or ext[2] > bz:
        notes.append(f"Too big for the {label}: part is {ext[0]:.0f} x {ext[1]:.0f} x {ext[2]:.0f} mm,"
                     f" build volume is {bx} x {by} x {bz} mm. Scale it, rotate it, or split it.")
    with step("Measuring wall thickness"):
        res = wall_thickness(mesh)
    if res is not None and len(res[0]):
        d, where = res
        thin = d < min_wall
        frac = thin.mean()
        if frac > 0.01:
            spot = where[np.argmin(d)]
            notes.append(f"Thin walls: about {frac:.0%} of the surface is under {min_wall} mm thick"
                         f" (thinnest ~{np.percentile(d, 1):.2f} mm, near x={spot[0]:.0f} y={spot[1]:.0f}"
                         f" z={spot[2]:.0f}). " + ("These may print weak or get skipped by the slicer."
                                                   if kind == "fdm" else "These may snap off or warp."))
    if resin:
        pockets = [b for b, cav in classify_bodies(mesh) if cav]
        for n, b in enumerate(pockets, 1):
            lo, hi = b.bounds
            low = b.vertices[np.argmin(b.vertices[:, 2])]
            high = b.vertices[np.argmax(b.vertices[:, 2])]
            notes.append(f"Trapped resin: sealed hollow #{n} ({abs(b.volume) / 1000:.1f} ml) has no way out."
                         f" Uncured resin inside can crack the part later. Add a drain hole (2.5 mm+)"
                         f" near x={low[0]:.0f} y={low[1]:.0f} z={low[2]:.0f} (the side closest to the"
                         f" build plate) and a vent hole near x={high[0]:.0f} y={high[1]:.0f} z={high[2]:.0f}.")
        if not pockets:
            print("  ✓ No sealed hollows, so no trapped resin.")
    if notes:
        print("\n  Printability notes:")
        for n in notes:
            print("   • " + n)
    elif not resin:
        print(f"  ✓ Fits the {label} and no thin walls found.")
    return notes


# ---------- running it ----------

EXTS = (".stl", ".3mf", ".obj")


def check_file(path, printer, resin):
    with step("Loading file"):
        mesh = tidy(trimesh.load(path, force="mesh", process=True))
    with step(f"Checking {len(mesh.faces):,} triangles"):
        r = report(mesh)
    show("Report:", r)
    clean = is_clean(r)
    print("  ✓ Clean, no repair needed." if clean else "  ✗ Needs repair. Run stlfix without --check.")
    notes = []
    if clean:
        notes = analyze(orient(mesh), printer, resin)
    else:
        print("  (Printability notes come after repair.)")
    return {"status": "clean" if clean else "needs repair", "notes": len(notes)}


def fix_file(path, opts):
    path = Path(path).expanduser()
    if not path.is_file():
        print(f"✗ Can't find {path}")
        return {"status": "not found", "notes": 0}
    print(f"\n▶ {path.name}")
    try:
        if opts["check"]:
            res = check_file(path, opts["printer"], opts["resin"])
            if opts["orient"] and res["status"] == "clean":
                report_orientation(tidy(trimesh.load(path, force="mesh", process=True)), opts["resin"])
            return res
        if path.suffix.lower() == ".3mf" and not opts["stl"]:
            out = path.with_name(path.stem + "_fixed.3mf")
            try:
                ok = fix_3mf(path, out, opts)
            except Exception as e:
                print(f"  Couldn't edit this 3MF in place ({e}); saving an STL instead.")
                out = path.with_name(path.stem + "_fixed.stl")
                ok = fix_mesh_file(path, out, opts)
        else:
            out = path.with_name(path.stem + "_fixed.stl")
            ok = fix_mesh_file(path, out, opts)
        notes = []
        target = path if ok == "clean" else out
        if target.exists():
            whole = tidy(trimesh.load(target, force="mesh", process=True))
            notes = analyze(whole, opts["printer"], opts["resin"])
        status = "clean" if ok == "clean" else ("fixed" if ok else "problems remain")
        return {"status": status, "notes": len(notes)}
    except Exception as e:
        print(f"✗ Something went wrong with this file: {e}")
        return {"status": "error", "notes": 0}


def expand(args):
    files = []
    for a in args:
        p = Path(a).expanduser()
        if p.is_dir():
            found = sorted(f for f in p.iterdir()
                           if f.suffix.lower() in EXTS and not f.stem.endswith("_fixed"))
            print(f"Found {len(found)} model file(s) in {p}")
            files += found
        else:
            files.append(p)
    return files


# ---------- self-update ----------

__version__ = "1.2.0"
# Where `stlfix --update` gets the newest version.
UPDATE_URL = os.environ.get(
    "STLFIX_UPDATE_URL", "https://gitlab.com/bathiggs/stlfix/-/raw/main/stlfix.py")


def self_update():
    import re
    import urllib.request
    if not UPDATE_URL:
        print("Updates aren't set up yet: stlfix hasn't been published online.")
        return 1
    print(f"You have stlfix {__version__}. Checking for a newer version...")
    import ssl
    try:
        import certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(UPDATE_URL, timeout=20, context=ctx) as r:
            text = r.read().decode("utf-8")
    except Exception as e:
        print(f"✗ Couldn't reach the update server: {e}")
        return 1
    m = re.search(r'^__version__ = "([^"]+)"', text, re.M)
    if not m or "def main" not in text:
        print("✗ The download didn't look like stlfix; nothing changed.")
        return 1
    new = m.group(1)
    if tuple(map(int, new.split("."))) <= tuple(map(int, __version__.split("."))):
        print(f"✓ Already up to date ({__version__}).")
        return 0
    me = Path(__file__).resolve()
    me.with_suffix(".py.bak").write_text(me.read_text())
    me.write_text(text)
    print(f"✓ Updated {__version__} → {new}. (Previous version saved as {me.name}.bak)")
    return 0


HELP = """stlfix {v}: repair 3D models that slicers flag (non-manifold edges,
flipped faces, holes, overlapping parts) and point out printing problems.

  stlfix part.stl               fix it, saves part_fixed.stl next to it
  stlfix part.3mf               fix inside the 3MF, keeps plates and settings
  stlfix ~/Downloads/models     fix every .stl/.3mf/.obj in a folder
  stlfix a.stl b.3mf c.obj      several at once

Options:
  --check     just report problems, don't write anything
  --resin     check for the Photon: trapped resin pockets, drain holes, its bed size
  --stl       from a 3MF, save a plain STL instead
  --rebuild   skip the quick patch and rebuild as one solid
  --hollow 2  hollow the part to 2 mm walls (any number) and drill a drain and
              a vent hole into each hollow. Saves resin; meant for resin prints.
  --orient    find the rotation that needs the least support (use with --resin
              for resin printing) and apply it to the saved STL
  --update    get the newest version of stlfix
  --version   show the version

The original file is never changed."""


def main():
    args = sys.argv[1:]
    hollow_mm = None
    rest = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--hollow" or a.startswith("--hollow="):
            val = a.split("=", 1)[1] if "=" in a else None
            if val is None and i + 1 < len(args):
                try:
                    float(args[i + 1])
                    val = args[i + 1]
                    i += 1
                except ValueError:
                    pass
            try:
                hollow_mm = float(val) if val is not None else 2.0
            except ValueError:
                print(f"--hollow needs a wall thickness in mm, like --hollow 2 (got {val}).")
                sys.exit(2)
            if not 0.5 <= hollow_mm <= 20:
                print("Pick a wall thickness between 0.5 and 20 mm.")
                sys.exit(2)
        else:
            rest.append(a)
        i += 1
    args = rest
    flags = {a for a in args if a.startswith("--")}
    if not sys.argv[1:] or flags & {"-h", "--help"} or "-h" in args:
        print(HELP.format(v=__version__))
        sys.exit(0 if args else 1)
    if "--version" in flags:
        print(f"stlfix {__version__}")
        sys.exit(0)
    if "--update" in flags:
        sys.exit(self_update())
    known = {"--check", "--resin", "--stl", "--rebuild", "--orient"}
    unknown = flags - known
    if unknown:
        print(f"Unknown option {', '.join(sorted(unknown))}. Run stlfix --help.")
        sys.exit(2)
    opts = {"check": "--check" in flags, "resin": "--resin" in flags,
            "stl": "--stl" in flags, "rebuild": "--rebuild" in flags,
            "orient": "--orient" in flags, "hollow": hollow_mm}
    if hollow_mm and opts["check"]:
        print("--hollow changes the model, so it can't be combined with --check.")
        sys.exit(2)
    opts["printer"] = "photon" if opts["resin"] else "x1c"
    files = expand([a for a in args if not a.startswith("--")])
    if not files:
        print("No model files to work on.")
        sys.exit(1)
    results = [(f, fix_file(f, opts)) for f in files]
    if len(results) > 1:
        print("\n── Summary ──")
        w = max(len(Path(f).name) for f, _ in results)
        for f, r in results:
            mark = {"clean": "✓", "fixed": "✓"}.get(r["status"], "⚠")
            extra = f"  ({r['notes']} printability note{'s' if r['notes'] != 1 else ''})" if r["notes"] else ""
            print(f"  {mark} {Path(f).name:<{w}}  {r['status']}{extra}")
    bad = [r for _, r in results if r["status"] not in ("clean", "fixed")]
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
