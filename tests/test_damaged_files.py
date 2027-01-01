"""A part file that is cut short, damaged or something else is refused by name: what is left of it would pass for a part."""

import struct

import pytest

from maceff_agentcad.engines import get_engine, list_engines
from maceff_agentcad.meshmeasure import measure_stl, read_stl
from maceff_agentcad.textfile import Damaged
from tests.gcode_fixtures import run_cli

needs_kernel = pytest.mark.skipif("build123d" not in list_engines() or not get_engine("build123d").available(),
                                  reason="build123d backend not available")
LFS = b"version https://git-lfs.github.com/spec/v1\noid sha256:0\nsize 9\n"
TRIANGLES = [((0, 0, 0), (1, 0, 0), (0, 1, 0)), ((0, 0, 0), (0, 1, 0), (0, 0, 1))]


def binary(triangles, count=None):
    body = b"".join(struct.pack("<12fH", 0, 0, 0, *(c for p in t for c in p), 0) for t in triangles)
    return bytes(80) + struct.pack("<I", len(triangles) if count is None else count) + body


def text(triangles):
    return ("solid x\n" + "".join("facet normal 0 0 0\nouter loop\n" + "".join(f"vertex {x} {y} {z}\n" for x, y, z in t)
                                  + "endloop\nendfacet\n" for t in triangles) + "endsolid x\n").encode()


@pytest.mark.parametrize("make", [binary, text])
def test_a_whole_stl_is_read_and_no_beginning_of_it_is(tmp_path, make):
    path, whole = tmp_path / "a.stl", make(TRIANGLES)
    path.write_bytes(whole)
    assert len(read_stl(path)[1]) == 2
    for n in range(len(whole) - 12):                    # up to the last line of the text, "endsolid x"
        path.write_bytes(whole[:n])
        with pytest.raises(Damaged):
            read_stl(path)


@pytest.mark.parametrize("data, says", [(b"garbage", "holds 7 bytes"), (binary(TRIANGLES, 520), "says 520, and there is room for 2"),
                                        (LFS, "git lfs pull"), (binary([((0, 0, float("nan")), (1, 0, 0), (0, 1, 0))]), "1 of its vertices"),
                                        (text(TRIANGLES).replace(b"vertex 1 0 0", b"vertex 1 0"), "line 5 is not a vertex")])
def test_the_refusal_says_what_is_wrong(tmp_path, capsys, data, says):
    path = tmp_path / "part.stl"
    path.write_bytes(data)
    rc, out, err = run_cli(capsys, "probe", "section", path, "--plane", "z=0")
    assert rc == 1 and "part.stl" in err and says in err and len(err.strip().splitlines()) == 1
    assert "mesh_error" in measure_stl(path)            # an engine's own export is still measured, never raised


def test_a_text_of_two_solids_is_whole_only_with_the_end_of_the_last(tmp_path):
    path, two = tmp_path / "a.stl", text(TRIANGLES) + text(TRIANGLES)
    path.write_bytes(two + b"\n" * 5000)
    assert len(read_stl(path)[1]) == 4
    for n in range(len(two) // 2 + 2, len(two) - 12):
        path.write_bytes(two[:n])
        with pytest.raises(Damaged):
            read_stl(path)


def test_an_empty_mesh_and_bytes_after_the_last_triangle_are_no_damage(tmp_path):
    path = tmp_path / "a.stl"
    for data, count in ((b"solid x\nendsolid x\n", 0), (binary([]), 0), (binary(TRIANGLES) + b"made by hand", 2)):
        path.write_bytes(data)
        assert len(read_stl(path)[1]) == count


@needs_kernel
def test_a_step_file_nothing_is_read_from_is_not_a_part_of_volume_0(tmp_path, capsys):
    import build123d as b3d
    whole, bad = tmp_path / "whole.step", tmp_path / "bad.step"
    b3d.export_step(b3d.Box(1, 2, 3), str(whole))
    data = whole.read_bytes()
    for content, says in ((b"", "0 bytes"), (b"garbage", "7 bytes"), (data[: len(data) // 2], "get it again"), (LFS, "git lfs pull")):
        bad.write_bytes(content)
        for argv in (("probe", "inventory", bad), ("probe", "section", bad), ("probe", "datums", bad), ("compare", whole, bad),
                     ("fit", whole, bad)):
            rc, out, err = run_cli(capsys, *argv)
            assert rc and "bad.step" in err and says in err and "Traceback" not in err and "volume 0" not in out, argv


@needs_kernel
def test_a_step_file_with_a_stretch_missing_is_refused_wherever_it_is(tmp_path):
    """Read as three bodies of four, as a volume of 1e98, or not at all: the kernel crashed."""
    import build123d as b3d

    from maceff_agentcad.probe import load_shape
    whole, bad = tmp_path / "whole.step", tmp_path / "bad.step"
    b3d.export_step(b3d.Compound([b3d.Pos(10 * i) * b3d.Box(1, 2, 3 + i) for i in range(4)]), str(whole))
    lines = whole.read_bytes().splitlines(True)
    data = next(i for i, line in enumerate(lines) if line.startswith(b"DATA")) + 1
    whole.write_bytes(b"".join([*lines[:data], b"/* it's #999999 */\n", *lines[data:]]))
    assert len(load_shape(whole).solids()) == 4
    for at in range(data + 5, len(lines) - 30, (len(lines) - data) // 16):
        bad.write_bytes(b"".join(lines[:at] + lines[at + 20:]))
        with pytest.raises(Damaged, match="line\\(s\\) that are not in it"):
            load_shape(bad)


@needs_kernel
def test_a_whole_step_file_without_a_shape_is_said_to_be_that(tmp_path, capsys):
    path = tmp_path / "sketch.step"
    path.write_text("ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION((''),'2;1');\nFILE_NAME('','',(''),(''),'','','');\n"
                    "FILE_SCHEMA(('AUTOMOTIVE_DESIGN'));\nENDSEC;\nDATA;\n#1=APPLICATION_CONTEXT('x');\nENDSEC;\nEND-ISO-10303-21;\n")
    rc, out, err = run_cli(capsys, "probe", "inventory", path)
    assert rc == 1 and "no shape in it" in err and "get it again" not in err


@needs_kernel
def test_a_section_without_a_loop_says_why(tmp_path, capsys):
    for name, text_ in (("box", "Box(10, 10, 8)"), ("skin", "Box(10, 10, 8).shells()[0]")):
        (tmp_path / f"{name}.py").write_text(f"from build123d import *\ndef build():\n    return {text_}\n")
    out = run_cli(capsys, "probe", "section", tmp_path / "box.py", "--plane", "z=99", "--plane", "z=0")[1]
    assert "z=99 (at 99): 0 loop(s): the plane does not cut the part, which spans z -4 to 4" in out and "z=0 (at 0): 1 loop(s)\n" in out
    assert "no solid, only surfaces" in run_cli(capsys, "probe", "section", tmp_path / "skin.py", "--plane", "z=0")[1]
