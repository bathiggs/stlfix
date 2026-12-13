"""Tests for stlfix. Run with:  pytest -q tests"""
import subprocess
import sys
import zipfile
from pathlib import Path

import numpy as np
import pytest
import trimesh

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import stlfix  # noqa: E402

SCRIPT = ROOT / "stlfix.py"


def run(*args, cwd=None):
    return subprocess.run([sys.executable, "-W", "ignore", str(SCRIPT), *map(str, args)],
                          capture_output=True, text=True, cwd=cwd, timeout=600)


def clean(mesh):
    return stlfix.is_clean(stlfix.report(stlfix.tidy(mesh.copy())))


# ---------- test models ----------

def broken_box():
    """Box with flipped faces, a hole, a filler cube overlapping it, and a stray scrap."""
    box = trimesh.creation.box(extents=[40, 20, 10]).subdivide().subdivide()
    f = box.faces.copy()
    f[:30] = f[:30, ::-1]
    f = np.delete(f, [100, 101, 102], axis=0)
    box = trimesh.Trimesh(box.vertices, f, process=False)
    cube = trimesh.creation.box(extents=[10, 10, 10])
    cube.apply_translation([15, 0, 5])
    return trimesh.util.concatenate([box, cube])


def shredded_box():
    """A box whose top is triangulated differently from its sides (cracks
    everywhere they meet), with part of the top overlaid twice and zero-area
    slivers: the kind of mess a cut plus Mesh Boolean leaves."""
    fine = trimesh.creation.box(extents=[12, 10, 6]).subdivide().subdivide().subdivide()
    coarse = trimesh.creation.box(extents=[12, 10, 6]).subdivide()
    on_top = lambda m: np.isclose(m.triangles_center[:, 2], 3)
    sides = trimesh.Trimesh(fine.vertices, fine.faces[~on_top(fine)])
    top = trimesh.Trimesh(coarse.vertices, coarse.faces[on_top(coarse)])
    extra = trimesh.Trimesh(fine.vertices, fine.faces[on_top(fine)][:40])
    sliver = trimesh.Trimesh([[0, 0, 3], [1, 0, 3], [2, 0, 3]], [[0, 1, 2]], process=False)
    return trimesh.util.concatenate([sides, top, extra, sliver])


# ---------- repair ----------

def test_quick_repair_fixes_flips_holes_and_overlap():
    fixed = stlfix.repair(broken_box())
    assert fixed is not None and clean(fixed)
    assert fixed.volume == pytest.approx(40 * 20 * 10 + 5 * 10 * 10, rel=0.01)


def test_rebuild_handles_shredded_mesh():
    mesh = shredded_box()
    assert not stlfix.is_clean(stlfix.report(stlfix.tidy(mesh.copy())))
    fixed = stlfix.repair(mesh, force_rebuild=True)
    assert clean(fixed)
    assert fixed.volume == pytest.approx(12 * 10 * 6, rel=0.01)
    assert np.allclose(fixed.bounds, [[-6, -5, -3], [6, 5, 3]], atol=0.01)
    # and the normal path (quick patch first, rebuild if needed) gets there too
    assert clean(stlfix.repair(shredded_box()))


def test_hollow_pocket_stays_hollow():
    outer = trimesh.creation.icosphere(3, 20)
    inner = trimesh.creation.icosphere(3, 15)  # wrongly facing outward
    fixed = stlfix.repair(trimesh.util.concatenate([outer, inner]))
    assert clean(fixed)
    assert fixed.volume == pytest.approx(outer.volume - inner.volume, rel=0.01)
    assert stlfix.report(fixed)["hollow pockets"] == 1


def test_clean_file_is_left_alone(tmp_path):
    p = tmp_path / "cube.stl"
    trimesh.creation.box(extents=[10, 10, 10]).export(p)
    r = run(p)
    assert r.returncode == 0, r.stdout
    assert not (tmp_path / "cube_fixed.stl").exists()


# ---------- 3MF ----------

def test_3mf_keeps_everything_but_the_mesh(tmp_path):
    src = tmp_path / "plate.3mf"
    trimesh.Scene([broken_box()]).export(src)
    with zipfile.ZipFile(src, "a") as z:
        z.writestr("Metadata/project_settings.config", "keep me")
        z.writestr("Metadata/plate_1.gcode", "stale")
    r = run(src)
    assert r.returncode == 0, r.stdout
    out = tmp_path / "plate_fixed.3mf"
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        assert z.read("Metadata/project_settings.config") == b"keep me"
    assert "Metadata/plate_1.gcode" not in names
    assert clean(trimesh.load(out, force="mesh"))


# ---------- checks, folders, hints ----------

def test_check_mode_writes_nothing(tmp_path):
    broken_box().export(tmp_path / "bad.stl")
    trimesh.creation.box(extents=[10, 10, 10]).export(tmp_path / "good.stl")
    r = run("--check", tmp_path)
    assert r.returncode == 1  # one file needs repair
    assert "Summary" in r.stdout
    assert sorted(p.name for p in tmp_path.iterdir()) == ["bad.stl", "good.stl"]


def test_folder_mode_fixes_everything(tmp_path):
    broken_box().export(tmp_path / "a.stl")
    broken_box().export(tmp_path / "b.stl")
    r = run(tmp_path)
    assert r.returncode == 0, r.stdout
    assert (tmp_path / "a_fixed.stl").exists() and (tmp_path / "b_fixed.stl").exists()


def test_bed_size_and_thin_walls():
    big = trimesh.creation.box(extents=[400, 20, 10])
    assert any("Too big" in n for n in stlfix.analyze(big, "x1c", False))
    outer = trimesh.creation.box(extents=[40, 40, 30])
    inner = trimesh.creation.box(extents=[39, 39, 30])
    inner.apply_translation([0, 0, 1])
    cup = trimesh.boolean.difference([outer, inner], engine="manifold")
    assert any("Thin walls" in n for n in stlfix.analyze(cup, "x1c", False))


def test_resin_finds_trapped_pocket():
    outer = trimesh.creation.icosphere(3, 20)
    inner = trimesh.creation.icosphere(3, 15)
    inner.invert()
    notes = stlfix.analyze(trimesh.util.concatenate([outer, inner]), "photon", True)
    assert any("Trapped resin" in n for n in notes)


# ---------- hollow and orient ----------

def test_hollow_saves_resin_and_drains():
    ball = trimesh.creation.icosphere(4, 20)
    out, info = stlfix.hollow(ball, 2.0)
    assert out is not None, info
    assert clean(out)
    assert info["after_ml"] < 0.4 * info["before_ml"]
    assert info["hollows"] == 1 and len(info["holes"]) == 2
    # holes open the hollow, so nothing is sealed inside
    assert stlfix.report(out)["hollow pockets"] == 0


def test_hollow_refuses_thin_parts():
    plate = trimesh.creation.box(extents=[30, 30, 3])
    out, reason = stlfix.hollow(plate, 2.0)
    assert out is None and "thicker" in reason


def test_orient_lays_l_shape_flat():
    wall = trimesh.creation.box(extents=[60, 5, 40])
    wall.apply_translation([0, 0, 20])
    roof = trimesh.creation.box(extents=[60, 30, 5])
    roof.apply_translation([0, 15, 42.5])
    L = trimesh.boolean.union([wall, roof], engine="manifold")
    R, o = stlfix.best_orientation(L, resin=False)
    assert o["best"] < 0.2 * o["now"]
    # the rotation really points the chosen direction up
    up = stlfix._fibonacci_dirs()[np.argmin(stlfix.support_scores(L, stlfix._fibonacci_dirs(), False))]
    assert np.allclose(R[:3, :3] @ up, [0, 0, 1], atol=1e-6)


def test_cli_options():
    assert run("--version").stdout.startswith("stlfix ")
    assert run("--bogus").returncode == 2
    assert run("--check", "--hollow", "2", "x.stl").returncode == 2
