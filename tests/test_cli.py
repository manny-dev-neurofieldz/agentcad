"""CLI smoke: the commands the contract test mirrors, run through argparse."""

import re
import sys

import pytest

from maceff_agentcad import cli
from maceff_agentcad.cli import main
from maceff_agentcad.engines import get_engine, list_engines

from .conftest import SOURCES


def _run(monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", ["maceff_agentcad"] + argv)
    main()


def test_info_lists_every_registered_engine(monkeypatch, capsys):
    _run(monkeypatch, ["info"])
    out = capsys.readouterr().out
    assert "Registered engines" in out
    for name in list_engines():
        assert f"  {name}:" in out
    assert "exports" in out


@pytest.mark.parametrize("engine_name", list_engines())
def test_render_and_export_through_the_cli(engine_name, monkeypatch, capsys, tmp_path):
    engine = get_engine(engine_name)
    if not engine.available() or engine_name not in SOURCES:
        pytest.skip(f"{engine.name} not available")
    src = tmp_path / f"m{engine.file_extension}"
    src.write_text(SOURCES[engine_name])
    out_dir = tmp_path / "out"

    _run(monkeypatch, ["render", str(src), "-e", engine_name, "-o", str(out_dir), "-v", "iso", "-s", "96"])
    assert (out_dir / "m_iso.png").stat().st_size > 0
    assert "Rendered 1 view" in capsys.readouterr().out

    _run(monkeypatch, ["export", str(src), "-e", engine_name, "-o", str(tmp_path / "m.stl"), "-D", "size=12"])
    assert (tmp_path / "m.stl").stat().st_size > 84
    assert "Exported" in capsys.readouterr().out

    with pytest.raises(SystemExit) as exc:
        _run(monkeypatch, ["export", str(src), "-e", engine_name, "--format", "xyz"])
    assert exc.value.code == 2                      # refused before anything runs, as a usage error
    err = capsys.readouterr().err
    assert "--format xyz" in err and ", ".join(engine.supported_export_formats) in err


def test_session_lifecycle_through_the_cli(monkeypatch, capsys, tmp_path):
    """start, iterate (with a per-iteration -D), tag, finalize, reopen,
    finalize again, status, a refused start, a forced start that archives,
    and the projects listing -- the loop a design goes through."""
    engine = get_engine("openscad")
    if not engine.available():
        pytest.skip("OpenSCAD not available")
    designs = tmp_path / "designs"
    project = designs / "cube"
    project.mkdir(parents=True)
    (project / "maceff-agentcad.toml").write_text(
        f'[project]\nname = "cube"\nengine = "openscad"\n'
        f'[output]\nbase_dir = "{tmp_path}"\nsub_dir = "designs"\nimage_size = 64\ndefault_views = ["iso"]\n'
    )
    src = tmp_path / "cube.scad"
    src.write_text("size = 10;\ncube(size);\n")

    _run(monkeypatch, ["session", "start", str(project)])
    assert "Session started" in capsys.readouterr().out

    _run(monkeypatch, ["session", "iterate", str(project), str(src)])
    out = capsys.readouterr().out
    assert "Iteration v1 recorded" in out and "Report v1" in out and "volume" in out

    _run(monkeypatch, ["session", "iterate", str(project), str(src), "-D", "size=20"])
    out = capsys.readouterr().out
    assert "Iteration v2 recorded" in out and "+700" in out.replace(" ", "")  # 8000 - 1000, printed as +7000

    _run(monkeypatch, ["session", "tag", str(project), "draft1", "--note", "review"])
    assert "Tagged v2 as 'draft1'" in capsys.readouterr().out
    assert (project / "tags" / "draft1" / "TAG.json").exists()
    with pytest.raises(SystemExit):
        _run(monkeypatch, ["session", "tag", str(project), "draft1"])
    capsys.readouterr()

    _run(monkeypatch, ["session", "finalize", str(project)])
    assert "Session finalized." in capsys.readouterr().out
    assert (project / "exports" / "cube_v2.stl").exists()

    _run(monkeypatch, ["session", "reopen", str(project)])
    assert "next iteration is v3" in capsys.readouterr().out
    _run(monkeypatch, ["session", "iterate", str(project), str(src)])
    capsys.readouterr()
    _run(monkeypatch, ["session", "finalize", str(project)])
    capsys.readouterr()
    _run(monkeypatch, ["session", "status", str(project)])
    assert "Iterations: 3/10" in capsys.readouterr().out

    _run(monkeypatch, ["session", "reopen", str(project)])
    capsys.readouterr()
    with pytest.raises(SystemExit):           # an open session refuses a plain start
        _run(monkeypatch, ["session", "start", str(project)])
    assert "Use --force" in capsys.readouterr().err
    _run(monkeypatch, ["session", "start", str(project), "-f"])
    assert "Archived previous session" in capsys.readouterr().out
    archives = list((project / "_work").glob("archive_*"))
    assert len(archives) == 1 and (archives[0] / "session.json").exists()

    monkeypatch.setenv("HOME", str(tmp_path))
    _run(monkeypatch, ["viewer", str(project), "--tag", "draft1"])
    assert (project / "tags" / "draft1" / "index.html").exists()


def test_export_variants_writes_one_file_per_value(monkeypatch, capsys, tmp_path):
    engine = get_engine("openscad")
    if not engine.available():
        pytest.skip("OpenSCAD not available")
    src = tmp_path / "cube.scad"
    src.write_text("size = 10;\ncube(size);\n")
    _run(monkeypatch, ["export", str(src), "-e", "openscad", "-o", str(tmp_path / "cube.stl"), "--variants", "size=8,10.5"])
    out = capsys.readouterr().out
    assert (tmp_path / "cube_size-8.stl").stat().st_size > 0
    assert (tmp_path / "cube_size-10p5.stl").stat().st_size > 0
    assert "size=8" in out and "size=10.5" in out


def test_an_output_named_without_an_extension_gets_the_formats(monkeypatch, capsys, tmp_path):
    """`-o plate` names the file; the format names its extension, for one export and for each variant."""
    if not get_engine("openscad").available():
        pytest.skip("OpenSCAD not available")
    src = tmp_path / "cube.scad"
    src.write_text("size = 10;\ncube(size);\n")
    _run(monkeypatch, ["export", str(src), "-e", "openscad", "-o", str(tmp_path / "single")])
    _run(monkeypatch, ["export", str(src), "-e", "openscad", "-o", str(tmp_path / "plate"), "--variants", "size=8,9"])
    assert (tmp_path / "single.stl").stat().st_size > 0 and not (tmp_path / "single").exists()
    assert (tmp_path / "plate_size-8.stl").is_file() and (tmp_path / "plate_size-9.stl").is_file()
    assert "single.stl" in capsys.readouterr().out
    _run(monkeypatch, ["export", str(src), "-e", "openscad", "-o", str(tmp_path / "plate.v2")])      # a dot is not an extension
    _run(monkeypatch, ["export", str(src), "-e", "openscad", "-o", str(tmp_path / "kept.STL")])      # the format's own, any case
    assert (tmp_path / "plate.v2.stl").is_file() and not (tmp_path / "plate.v2").exists()
    assert (tmp_path / "kept.STL").is_file() and not (tmp_path / "kept.STL.stl").exists()


def test_a_session_at_its_cap_names_the_commands_that_go_on(tmp_path):
    from maceff_agentcad.session import DesignSession

    session = DesignSession.__new__(DesignSession)
    session.max_iterations, session.iterations, session._finalized, session.defines = 0, [], False, {}
    with pytest.raises(RuntimeError) as e:
        session.iterate(str(tmp_path / "x.scad"))
    said = str(e.value)
    assert "maceff_agentcad session finalize" in said and "--max-iter" in said and "session.finalize()" not in said


def test_the_old_name_says_the_new_one_on_stderr_and_runs(capsys):
    from maceff_agentcad.cli import old_name_main

    with pytest.raises(SystemExit) as e:
        old_name_main(["--version"])
    assert e.value.code == 0
    out, err = capsys.readouterr()
    assert "maceff_agentcad" in out and "agentcad is now maceff_agentcad" in err
    assert "deprecated" in err and "removed in the next release" in err, "the notice says the name is going"
    assert "now maceff_agentcad" not in out, "a caller reading stdout sees the same output as the new name gives"


def test_gcode_view_names_its_page_html_and_thumbnails_says_when_there_are_none(tmp_path, capsys, monkeypatch):
    from pathlib import Path
    from maceff_agentcad import cli
    from maceff_agentcad.gcode import bgcode
    golden = Path(__file__).parent / "data" / "golden_pair" / "peg.bgcode"
    cli.main(["gcode", "view", str(golden), "-o", str(tmp_path / "pegview")])
    assert (tmp_path / "pegview.html").is_file() and not (tmp_path / "pegview").exists()
    capsys.readouterr()

    class NoThumbs:
        def thumbnails(self):
            return []
    monkeypatch.setattr(bgcode, "read", lambda path: NoThumbs())
    cli.main(["gcode", "thumbnails", str(golden), "-o", str(tmp_path / "th")])
    assert "no thumbnails in this file" in capsys.readouterr().out
    assert not (tmp_path / "th").exists()


@pytest.mark.parametrize("command", ["summary", "check", "supports", "decode", "view"])
@pytest.mark.parametrize("name, text, said", [
    ("part.stl", "solid part\nfacet normal 0 0 1\nendsolid part\n", "no line of G-code"), ("part.py", "T, D = 5.0, 6.0\n", "no line of G-code"),
    ("empty.gcode", "", "it is empty")])
def test_a_file_that_is_no_gcode_is_refused_not_read_as_an_empty_print(tmp_path, capsys, command, name, text, said):
    """gcode check of an STL ended with 0, as a clean file's does, and view wrote a page with nothing on it."""
    (tmp_path / name).write_text(text)
    with pytest.raises(SystemExit) as stop:
        cli.main(["gcode", command, str(tmp_path / name), *(["-o", str(tmp_path / "out")] if command in ("decode", "view") else [])])
    err = capsys.readouterr().err
    assert stop.value.code == 1 and "not a sliced file" in err and said in err
    assert sorted(f.name for f in tmp_path.iterdir()) == [name]


@pytest.mark.parametrize("data, read", [
    (b"\0\1mesh\n;\2\n", False), (b"M3 = 3.2\nT0: float = 1\nM3, M4\n", False), (b"T1,T2\n1,2\n", False),
    ("G28\n".encode("utf-16"), False),
    (b"G28\n", True), (b"\xef\xbb\xbfG28\n", True), (b"N10 G1X10Y5\n", True), (b"T0\r\n", True), (b"M104 S200 ; hot\n", True),
    (b"G1 X1 E1\n\0\0\0\0", True)])                         # cut off on a card: it ends in zeros
def test_what_is_read_as_gcode(tmp_path, data, read):
    """A binary mesh of ordinary size holds a line that starts with ; by chance, about once in 65 KB."""
    from maceff_agentcad.gcode import bgcode
    f = tmp_path / "f"
    f.write_bytes(data)
    if read:
        assert bgcode.plain_text(f)
    else:
        with pytest.raises(bgcode.NotSliced):
            bgcode.plain_text(f)


@pytest.mark.parametrize("command", ["info", "view", "summary", "decode"])
def test_a_folder_given_for_a_sliced_file_is_a_line(tmp_path, capsys, command):
    with pytest.raises(SystemExit) as stop:
        cli.main(["gcode", command, str(tmp_path)])
    assert stop.value.code == 1 and capsys.readouterr().err.startswith("Error: ")


def test_gcode_summary_says_how_long_the_print_takes(capsys):
    from pathlib import Path
    cli.main(["gcode", "summary", str(Path(__file__).parent / "data" / "golden_pair" / "peg.bgcode")])
    assert re.search(r"printing time (\d+[hms] ?)+, as the file states it", capsys.readouterr().out.splitlines()[0])


def test_open_finds_a_project_as_every_command_does_and_fails_on_none(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MACEFF_AGENTCAD_DESIGNS_DIR", str(tmp_path))
    for folder, text in (("asm", '[project]\nparts = ["parts/*"]\n'), ("asm/parts/k", "[project]\n")):
        (tmp_path / folder).mkdir(parents=True)
        (tmp_path / folder / "maceff-agentcad.toml").write_text(text)
    for given, folder in (("asm", "asm"), ("k", "asm/parts/k")):
        cli.main(["open", given])
        assert capsys.readouterr().out == f"{tmp_path / folder}\n"
    with pytest.raises(SystemExit) as stop:
        cli.main(["open", "nosuch"])
    said = capsys.readouterr()
    assert stop.value.code == 1 and said.out == "" and "project not found: nosuch" in said.err


def test_probe_rays_refuses_a_missing_source_by_name(tmp_path, capsys):
    from tests.gcode_fixtures import run_cli
    rc, out, err = run_cli(capsys, "probe", "rays", tmp_path / "none.py", "--line", "0,0,0:1,0,0")
    assert rc == 2 and "no such file" in err


PLAIN = "from build123d import *\nW = 40\nresult = Box(W, 20, 4)\n"


@pytest.fixture
def plain(tmp_path):
    if not get_engine("build123d").available():
        pytest.skip("build123d not available")
    (tmp_path / "plain.py").write_text(PLAIN)
    return tmp_path / "plain.py"


@pytest.mark.parametrize("flags, made", [
    (["-o", "x.step"], "x.step"), (["-o", "x.STP"], "x.STP"), (["-o", "x.3mf"], "x.3mf"), (["-o", "x.v2"], "x.v2.stl"),
    (["-o", "x"], "x.stl"), (["-o", "x", "-f", "step"], "x.step"), (["-o", "x.stp", "-f", "step"], "x.stp"),
    (["-o", "folder"], "folder/plain.stl"), (["-o", "new/"], "new/plain.stl"), ([], "plain.stl"),
])
def test_export_writes_the_format_the_output_names(monkeypatch, capsys, plain, flags, made):
    monkeypatch.chdir(plain.parent)
    (plain.parent / "folder").mkdir()
    _run(monkeypatch, ["export", "plain.py", "-e", "build123d", *flags])
    head = (plain.parent / made).read_bytes()[:16]
    assert head.startswith({"p": b"ISO-10303-21", "f": b"PK", "l": head[:1]}[made.lower()[-1]])
    files = sorted(str(p.relative_to(plain.parent)) for p in plain.parent.rglob("*.*") if p.is_file())
    assert files == sorted(["plain.py", made])


@pytest.mark.parametrize("flags, said", [
    (["-o", "x.obj"], "-o x.obj: build123d exports stl, step"),
    (["-o", "x.step", "-f", "stl"], "--format stl, but -o x.step names a step file"),
    (["-D", "W=60"], "-D W: plain.py has no build(), so it has no parameters. Fix: make the part in def build(W=...)"),
    (["--variants", "W=50,60"], "--variants W: plain.py has no build()"),
])
def test_export_refuses_what_it_would_not_do(monkeypatch, capsys, plain, flags, said):
    monkeypatch.chdir(plain.parent)
    with pytest.raises(SystemExit) as e:
        _run(monkeypatch, ["export", "plain.py", "-e", "build123d", *flags])
    assert e.value.code == 2 and said in capsys.readouterr().err
    assert [p.name for p in plain.parent.iterdir()] == ["plain.py"]


def test_an_export_in_pieces_says_so_and_an_error_names_its_line(monkeypatch, capsys, plain):
    monkeypatch.chdir(plain.parent)
    (plain.parent / "dims.py").write_text("def rib(b3d, t):\n    return b3d.Cylinder(-t, 10)\n")
    plain.write_text("import build123d as b3d\nimport dims\n\ndef build(W=40, hole=5.0, t=0.0):\n"
                     "    p = b3d.Box(W, 20, 4) - b3d.Cylinder(hole / 2, 10)\n    q = p + dims.rib(b3d, t) if t else p\n"
                     "    return q if W else b3d.Boxx(1)\n")
    _run(monkeypatch, ["export", "plain.py", "-e", "build123d"])
    assert "separate solids" not in capsys.readouterr().out
    _run(monkeypatch, ["export", "plain.py", "-e", "build123d", "--variants", "hole=5,24"])
    one, cut = capsys.readouterr().out.splitlines()
    assert "separate" not in one and cut.endswith(", 2 separate solids)")          # a 24 mm hole in a plate 20 wide
    for flags, where in ((["-D", "W=0"], "(plain.py line "), (["-D", "t=2"], "(dims.py line 2: return b3d.Cylinder(-t, 10))")):
        with pytest.raises(SystemExit) as e:
            _run(monkeypatch, ["export", "plain.py", "-e", "build123d", *flags])
        assert e.value.code == 1 and where in capsys.readouterr().err


def test_a_probe_prints_no_rounding_noise(monkeypatch, capsys, plain):
    monkeypatch.chdir(plain.parent)
    plain.write_text("from build123d import *\nresult = Pos(2.5, 15, 20) * Box(5, 30, 40) - Pos(0, 15, 25) * Rotation(0, 90, 0) * Cylinder(6, 20)\n")
    _run(monkeypatch, ["probe", "inventory", "plain.py"])
    out = capsys.readouterr().out
    assert out.startswith("bbox_min [0.0, 0.0, 0.0]  bbox_size [5.0, 30.0, 40.0]\n"), out
    _run(monkeypatch, ["probe", "rays", "plain.py", "--line=-10,3,25:1,0,0"])
    out = capsys.readouterr().out
    assert "-0.000" not in out and "(0.000, 3.000, 25.000) -> (5.000, 3.000, 25.000)" in out
