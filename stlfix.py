#!/usr/bin/env python3
"""stlfix: repair broken 3D-printing meshes. Run `stlfix --help` for usage."""
import os
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import trimesh


QUIET = False


def log(*args, **kw):
    """Progress and explanations go to stderr, so stdout stays clean for
    the one-line results (handy for scripts and pipes)."""
    if not QUIET:
        print(*args, file=sys.stderr, **kw)


@contextmanager
def step(msg):
    """Show a step with a live timer so you can tell it hasn't frozen."""
    err = sys.stderr
    if QUIET:
        yield
        return
    if not err.isatty():
        start = time.time()
        yield
        log(f"  ✓ {msg} ({time.time() - start:.1f}s)")
        return
    done = threading.Event()
    start = time.time()
    spin = "|/-\\"

    def tick():
        i = 0
        while not done.wait(0.25):
            err.write(f"\r  {spin[i % 4]} {msg}... {time.time() - start:.0f}s ")
            err.flush()
            i += 1

    t = threading.Thread(target=tick, daemon=True)
    err.write(f"  - {msg}...")
    err.flush()
    t.start()
    try:
        yield
    finally:
        done.set()
        t.join()
        err.write(f"\r  ✓ {msg} ({time.time() - start:.1f}s)      \n")
        err.flush()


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
    """Count the problems slicers complain about."""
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
    log(f"  {title}")
    for k, v in r.items():
        log(f"    {k:<20} {v}")


QUICK_BUDGET = 30  # seconds the quick repair may spend before switching methods


def fill_holes(mesh):
    """Close each hole with a fan of triangles around its center.

    Works for the typical holes in downloaded or exported models (a few
    missing triangles, an open cap). Odd-shaped holes are left for the
    rebuild step, which handles anything."""
    edges = mesh.edges  # directed, as they appear in faces
    key = np.sort(edges, axis=1)
    _, inv, counts = np.unique(key, axis=0, return_inverse=True, return_counts=True)
    boundary = edges[counts[inv.ravel()] == 1]
    if len(boundary) == 0:
        return mesh
    # The hole's own edges run the opposite way to the faces around it.
    nxt = {}
    for a, b in boundary:
        if b in nxt:          # a vertex where two holes touch: too tricky here
            return mesh
        nxt[b] = a
    verts = [mesh.vertices]
    faces = [mesh.faces]
    n = len(mesh.vertices)
    seen = set()
    for start in list(nxt):
        if start in seen:
            continue
        loop, v = [], start
        while v not in seen:
            seen.add(v)
            loop.append(v)
            v = nxt.get(v)
            if v is None:
                return mesh   # not a closed loop
        if v != start or len(loop) < 3:
            return mesh
        center = mesh.vertices[loop].mean(axis=0)
        verts.append(center[None])
        ring = np.array(loop)
        faces.append(np.c_[ring, np.roll(ring, -1), np.full(len(ring), n)])
        n += 1
    return trimesh.Trimesh(np.vstack(verts), np.vstack(faces), process=True)


def fix_body(body):
    """Patch one separate body (shell): face direction and simple holes.

    Anything this can't close is left for the rebuild step."""
    if body.is_watertight and body.is_winding_consistent and body.volume > 0:
        return body  # already clean, leave it alone
    fixed = body.copy()
    trimesh.repair.fix_winding(fixed)
    if not fixed.is_watertight:
        fixed = fill_holes(tidy(fixed))
        trimesh.repair.fix_winding(fixed)
    tidy(fixed)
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
            fb = fix_body(b)
        # A loose scrap (stray triangles that can't form a solid) is junk:
        # it can't print and it's what keeps the errors coming back.
        if (not fb.is_watertight and fb.area < 0.02 * total_area) or \
                (fb.is_watertight and abs(fb.volume) < 1e-3):
            dropped += 1
            continue
        kept.append(fb)
    if not kept:
        return None
    if dropped:
        log(f"  Removed {dropped} loose scrap(s) of stray triangles.")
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
        # a slicer's mesh boolean union but done properly.
        try:
            with step(f"Merging {len(kept)} pieces"):
                merged = (trimesh.boolean.union(solids, engine="manifold")
                          if len(solids) > 1 else solids[0])
                if pockets:
                    merged = trimesh.boolean.difference([merged] + pockets, engine="manifold")
            if merged.is_watertight and len(merged.faces) > 0:
                fixed = merged
                if len(solids) > 1:
                    log(f"  Merged {len(solids)} bodies into one solid.")
        except Exception as e:
            log(f"  (Couldn't merge bodies: {e}; keeping them separate.)")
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


def consistent_faces(mesh):
    """Point every piece's faces outward (and hollows' faces inward), since
    the inside test below counts which way each surface faces."""
    pieces = []
    for b, cavity in classify_bodies(mesh):
        b = b.copy()
        trimesh.repair.fix_winding(b)
        vol = b.volume
        if (vol < 0) != cavity and abs(vol) > 1e-9:
            b.invert()
        pieces.append(b)
    return trimesh.util.concatenate(pieces) if pieces else mesh


def rebuild_solid(mesh, max_cells=6e7):
    """Heavy-duty fix: re-create the part as one clean solid.

    Edges get softened by about half the detail size, which is far below
    what a 0.4 mm nozzle can print.
    """
    occ, lo, cell = occupancy(consistent_faces(mesh), max_cells)
    if not occ.any():
        return None, float(cell.max())
    keep_faces = max(100_000, 3 * len(mesh.faces))
    return surface_from_grid(occ, lo, cell, keep_faces), float(cell.max())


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
        log("  Already clean.")
        mesh.already_clean = True
        return mesh
    if not (force_rebuild or shredded):
        fixed = quick_repair(mesh)
        if fixed is not None:
            with step("Checking the quick repair"):
                if not is_clean(report(tidy(fixed.copy()))):
                    fixed = None
    if fixed is None:
        log("  This mesh is too tangled to patch, so rebuilding it as one clean solid.")
        with step("Rebuilding solid (can take up to a minute)"):
            fixed, pitch = rebuild_solid(mesh)
        if fixed is None:
            log("✗ Couldn't rebuild this one.")
            return None
        log(f"  Rebuilt at {pitch:.2f} mm detail.")
    return fixed


def fix_mesh_file(path, out, opts):
    with step("Loading file"):
        mesh = trimesh.load(path, force="mesh", process=True)
    fixed = repair(mesh, opts["rebuild"])
    if fixed is None:
        log("  Original left untouched.")
        return False
    if getattr(fixed, "already_clean", False):
        log("  Nothing to fix, so no new file was written.")
        return "clean"
    with step("Saving"):
        fixed.export(out)
    # Check the saved file itself, read back the way a slicer reads it.
    with step("Re-checking the saved file"):
        after = report(tidy(trimesh.load(out, force="mesh", process=True)))
    show("After:", after)
    ok = is_clean(after)
    if after["non-manifold edges"] and after["bodies"] > 1:
        log("  Leftover non-manifold edges usually mean two pieces touch only along"
            " an edge or corner.\n  Move one so they overlap a little"
            " (0.1 mm or more), re-export, and run stlfix again.")
    return ok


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
    log(f"  Found {total} part(s) inside the 3MF.")
    ok_all, part, new_entries, changed = True, 0, list(entries), False
    for n in models:
        info, data = entries[n]
        root, objs = _mesh_objects(data)
        if not objs:
            continue
        for obj in objs:
            part += 1
            log(f"\n  ── Part {part} of {total} ──")
            fixed = repair(_read_mesh(obj), opts["rebuild"])
            if fixed is None:
                ok_all = False
                log("  Left this part as it was.")
                continue
            if getattr(fixed, "already_clean", False):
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
        log("  Nothing to fix, so no new file was written.")
        return "clean"
    with step("Saving"):
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for info, data in new_entries:
                name = info.filename.lower()
                # Old sliced G-code would no longer match the fixed model.
                if name.endswith(".gcode") or name.endswith(".gcode.md5"):
                    continue
                z.writestr(info.filename, data, zipfile.ZIP_DEFLATED)
    log("  Everything else in the 3MF (plates, settings, other parts) is kept."
        " Painted colors or seams on repaired parts are reset.")
    return ok_all


# ---------- running it ----------

EXTS = (".stl", ".3mf", ".obj")


def check_file(path):
    with step("Loading file"):
        mesh = tidy(trimesh.load(path, force="mesh", process=True))
    with step(f"Checking {len(mesh.faces):,} triangles"):
        r = report(mesh)
    show("Report:", r)
    return "clean" if is_clean(r) else "broken"


def output_path(path, opts):
    if opts["output"]:
        return Path(opts["output"]).expanduser()
    ext = ".3mf" if path.suffix.lower() == ".3mf" and not opts["stl"] else ".stl"
    return path.with_name(path.stem + "_fixed" + ext)


def fix_file(path, opts):
    """Returns (status, output path or None). Status is one of:
    clean, fixed, broken (check mode), partial, failed, missing."""
    path = Path(path).expanduser()
    if not path.is_file():
        print(f"stlfix: can't find {path}", file=sys.stderr)
        return "missing", None
    log(f"\n▶ {path.name}")
    try:
        if opts["check"]:
            return check_file(path), None
        out = output_path(path, opts)
        if out.suffix.lower() == ".3mf" and path.suffix.lower() == ".3mf":
            try:
                ok = fix_3mf(path, out, opts)
            except Exception as e:
                log(f"  Couldn't edit this 3MF in place ({e}); saving an STL instead.")
                out = out.with_suffix(".stl")
                ok = fix_mesh_file(path, out, opts)
        else:
            ok = fix_mesh_file(path, out, opts)
        if ok == "clean":
            return "clean", None
        return ("fixed" if ok else "partial"), (out if out.exists() else None)
    except Exception as e:
        print(f"stlfix: {path.name}: {e}", file=sys.stderr)
        return "failed", None


def expand(args):
    files = []
    for a in args:
        p = Path(a).expanduser()
        if p.is_dir():
            found = sorted(f for f in p.iterdir()
                           if f.suffix.lower() in EXTS and not f.stem.endswith("_fixed"))
            log(f"Found {len(found)} model file(s) in {p}")
            files += found
        else:
            files.append(p)
    return files


# ---------- self-update ----------

__version__ = "2.2.0"
# Where `stlfix --update` gets the newest version.
UPDATE_URL = os.environ.get(
    "STLFIX_UPDATE_URL", "https://gitlab.com/bathiggs/stlfix/-/raw/main/stlfix.py")


def self_update():
    import re
    import ssl
    import urllib.request
    me = Path(__file__).resolve()
    if "site-packages" in me.parts or "dist-packages" in me.parts:
        # Installed as a package (pipx, uv or pip): let that tool do updates.
        log(f"You have stlfix {__version__}, installed as a Python package. Update it with")
        log("the tool you installed it with:")
        log("  pipx upgrade stlfix")
        log("  uv tool upgrade stlfix")
        log("  pip install --upgrade stlfix")
        return 0
    log(f"You have stlfix {__version__}. Checking for a newer version...")
    try:
        import certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(UPDATE_URL, timeout=20, context=ctx) as r:
            text = r.read().decode("utf-8")
    except Exception as e:
        log(f"✗ Couldn't reach the update server: {e}")
        return 1
    m = re.search(r'^__version__ = "([^"]+)"', text, re.M)
    if not m or "def main" not in text:
        log("✗ The download didn't look like stlfix; nothing changed.")
        return 1
    new = m.group(1)
    if tuple(map(int, new.split("."))) <= tuple(map(int, __version__.split("."))):
        log(f"✓ Already up to date ({__version__}).")
        return 0
    me.with_suffix(".py.bak").write_text(me.read_text())
    me.write_text(text)
    log(f"✓ Updated {__version__} → {new}. (Previous version saved as {me.name}.bak)")
    return 0


HELP = """stlfix {v} - repair broken 3D-printing meshes

Usage:
  stlfix [options] FILE|FOLDER ...

Fixes the mesh errors slicers complain about: non-manifold edges, flipped
or inside-out faces, holes, stray triangles, and overlapping or shredded
parts (e.g. after a cut or boolean). Works with any slicer or printer.
Reads STL, 3MF and OBJ. The input is never modified.

  stlfix part.stl            write part_fixed.stl
  stlfix part.3mf            write part_fixed.3mf (everything else in it kept)
  stlfix ~/models            every .stl/.3mf/.obj in the folder
  stlfix -o out.stl in.stl   choose the output name (one input only)

Options:
  -c, --check       report problems only; write nothing
  -o, --output F    output file (only with a single input)
  -q, --quiet       no progress or details, just the result lines
      --stl         from a 3MF, write a plain STL instead
      --rebuild     skip the exact patch-up; rebuild as one solid
      --update      replace this program with the newest version
      --version     print the version
  -h, --help        this help

Output:
  Progress and details go to stderr. Each input gets one line on stdout:
      STATUS<TAB>INPUT<TAB>OUTPUT
  STATUS is clean, fixed, broken (--check), partial, failed or missing.
  OUTPUT is the file written, or - if none.

Exit status:
  0  everything clean or fixed
  1  something is still broken, couldn't be fixed, or wasn't found
  2  bad command-line usage

Project page: https://gitlab.com/bathiggs/stlfix"""


def usage_error(msg):
    print(f"stlfix: {msg}\nTry 'stlfix --help'.", file=sys.stderr)
    sys.exit(2)


def main():
    global QUIET
    argv = sys.argv[1:]
    if not argv:
        print(HELP.format(v=__version__), file=sys.stderr)
        sys.exit(2)
    opts = {"check": False, "stl": False, "rebuild": False, "output": None}
    inputs = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("-h", "--help"):
            print(HELP.format(v=__version__))
            sys.exit(0)
        elif a == "--version":
            print(f"stlfix {__version__}")
            sys.exit(0)
        elif a == "--update":
            sys.exit(self_update())
        elif a in ("-c", "--check"):
            opts["check"] = True
        elif a in ("-q", "--quiet"):
            QUIET = True
        elif a == "--stl":
            opts["stl"] = True
        elif a == "--rebuild":
            opts["rebuild"] = True
        elif a in ("-o", "--output") or a.startswith("--output="):
            if "=" in a:
                opts["output"] = a.split("=", 1)[1]
            elif i + 1 < len(argv):
                i += 1
                opts["output"] = argv[i]
            else:
                usage_error(f"{a} needs a file name")
        elif a == "--":
            inputs += argv[i + 1:]
            break
        elif a.startswith("-") and a != "-":
            usage_error(f"unknown option {a}")
        else:
            inputs.append(a)
        i += 1
    files = expand(inputs)
    if not files:
        usage_error("no model files given")
    if opts["output"] and len(files) != 1:
        usage_error("-o/--output works with exactly one input file")
    if opts["output"] and opts["check"]:
        usage_error("--check doesn't write anything, so -o makes no sense with it")

    results = []
    for f in files:
        status, out = fix_file(f, opts)
        results.append((f, status, out))
        print(f"{status}\t{f}\t{out or '-'}", flush=True)
    if len(results) > 1:
        counts = {}
        for _, st, _ in results:
            counts[st] = counts.get(st, 0) + 1
        log("\nSummary: " + ", ".join(f"{n} {st}" for st, n in counts.items()))
    sys.exit(0 if all(st in ("clean", "fixed") for _, st, _ in results) else 1)


if __name__ == "__main__":
    main()
