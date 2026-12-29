"""What stage says of a slice first: how long it prints, the filament it takes, and a piece that starts in the air."""

import pytest

from maceff_agentcad import qc
from maceff_agentcad.commands import stage
from maceff_agentcad.gcode import sliced
from tests import targetfixtures as tf



@pytest.mark.parametrize("stated, words", [
    ({"estimated printing time (normal mode)": "19h 21m 21s", "filament used [g]": "239.87", "filament used [mm]": "80424.23"},
     "19h 21m 21s to print, 240 g or 80.4 m of filament"),
    ({"filament used [g]": "3.456"}, "3.46 g of filament"),
    ({"filament used [mm]": "1200, 300"}, "1.5 m of filament"),
    ({"estimated printing time (normal mode)": "41s", "filament used [g]": "0.00"}, "41s to print"),
    ({}, ""),
])
def test_time_and_filament_in_words(stated, words):
    assert sliced.print_words(stated) == words


@pytest.mark.parametrize("write", [tf.write_gcode, tf.write_bgcode])
def test_the_settings_and_statistics_are_those_of_the_full_reading(tmp_path, write):
    path = write(tmp_path / "a.gcode", dict(tf.synthetic_config(), support_material="0"))
    whole = sliced.load(path)
    settings, stated = sliced.settings_and_statistics(path)
    assert settings["support_material"] == "0" and settings["layer_height"] == whole.config["layer_height"]
    assert sliced.print_words(stated) == sliced.print_words(whole.stated) != ""


START, OVER = [("mug", [(16.0, False)])], [("mug", [(16.0, True)])]


@pytest.mark.parametrize("settings, air, warned", [
    ({"support_material": "0"}, START, "supports are off, and mug has 1 piece starting in the air: z 16.00 above the bed. Fix: supports"),
    ({"support_material": "0"}, [], None),
    ({"support_material": "1", "support_material_auto": "1", "support_material_buildplate_only": "0"}, OVER, None),
    ({"support_material": "1", "support_material_auto": "0"}, START, "supports are only where they are painted, and mug has 1 piece"),
    ({"support_material": "1", "support_material_auto": "1", "support_material_buildplate_only": "1"}, START, None),
    ({"support_material": "1", "support_material_auto": "1", "support_material_buildplate_only": "1"}, OVER,
     "supports stand on the build plate only, and mug has 1 piece starting in the air over the part itself: z 16.00"),
])
def test_a_piece_in_the_air_is_warned_of_where_no_support_is_laid(tmp_path, capsys, settings, air, warned):
    path = tf.write_gcode(tmp_path / "a.gcode", dict(tf.synthetic_config(), **settings))
    stage._say_print(path, air)
    out = capsys.readouterr().out
    assert "the slicer reckons 1m 2s to print" in out
    assert (warned in out) if warned else ("warning" not in out)


def test_several_are_counted_and_a_file_that_is_no_gcode_is_left_to_the_check(tmp_path, capsys):
    path = tf.write_gcode(tmp_path / "a.gcode", dict(tf.synthetic_config(), support_material="0"))
    stage._say_print(path, [("tray", START[0][1] * 3)])
    assert "tray has 3 pieces starting in the air: z 16.00 above the bed and 2 more" in capsys.readouterr().out
    (tmp_path / "b.gcode").write_bytes(b"nothing of the kind")
    (tmp_path / "c.bgcode").write_bytes(b"GCDE and then cut short")
    for name in ("b.gcode", "c.bgcode", "missing.gcode"):
        stage._say_print(tmp_path / name, START)
    assert capsys.readouterr().out == ""


@pytest.fixture(scope="module")
def b3d():
    from maceff_agentcad.engines import get_engine, list_engines
    if "build123d" not in list_engines() or not get_engine("build123d").available():
        pytest.skip("build123d backend not available")
    from maceff_agentcad import fit
    return fit._b3d()


def starts(stl, up=(0, 0, 1), records=(), **settings):
    return stage._air_starts(stl, {"up": list(up)}, qc.QCSettings(**settings), qc.Annotated.from_records(records), 0.2)


def test_the_starts_heed_the_pose_the_rule_and_what_the_program_accepts(tmp_path, b3d):
    """A hook whose tip hangs beside its post, modelled around the origin."""
    hook = b3d.Box(10, 10, 40) + b3d.Pos(12, 0, 15) * b3d.Box(16, 10, 6) + b3d.Pos(18, 0, 5) * b3d.Box(4, 10, 20)
    stl = tmp_path / "hook.stl"
    b3d.export_stl(hook, str(stl))
    assert starts(stl) == [(pytest.approx(15, abs=0.1), False)], "from the bed"
    assert starts(stl, up=(0, 1, 0)) == []
    assert starts(stl, severity={"starts_in_air": "off"}) == []
    accepted = {"type": "suppress", "rule": "starts_in_air", "why": "painted by hand", "box": None}
    assert starts(stl, records=[accepted]) == []
    assert len(starts(stl, records=[dict(accepted, box=[-5, -5, -20, 5, 5, 20])])) == 1, "accepted elsewhere"


def test_a_start_over_the_part_itself_is_told_from_one_over_the_bed(tmp_path, b3d):
    post = b3d.Box(10, 10, 40) + b3d.Pos(12, 0, 15) * b3d.Box(16, 10, 6) + b3d.Pos(18, 0, 5) * b3d.Box(4, 10, 20)
    b3d.export_stl(post + b3d.Pos(8, 0, -19) * b3d.Box(40, 20, 2), str(tmp_path / "based.stl"))
    assert starts(tmp_path / "based.stl") == [(pytest.approx(15, abs=0.1), True)]


@pytest.mark.parametrize("program, in_file, height", [((1, 0, 0), None, 10), ((1, 0, 0), (0, 1, 0), 10), (None, (0, 1, 0), 20), (None, None, 40)])
def test_a_part_is_placed_in_the_pose_qc_judged(tmp_path, monkeypatch, capsys, b3d, program, in_file, height):
    """The pose a program states with print_pose was judged by QC and not used by stage: the part stood as modelled."""
    import json
    from maceff_agentcad import cli
    monkeypatch.setenv("MACEFF_AGENTCAD_DESIGNS_DIR", str(tmp_path))
    proj = tmp_path / "bar"
    proj.mkdir()
    pose = f"pose = {{ up = {list(in_file)} }}\n" if in_file else ""
    (proj / "maceff-agentcad.toml").write_text(
        f'[project]\nname = "bar"\nengine = "build123d"\n[output]\nbase_dir = "{tmp_path}"\nsub_dir = "."\n'
        f'default_views = ["iso"]\nimage_size = 64\n[qc]\nprinter = "mk4"\n{pose}')
    (proj / "bar.py").write_text("from build123d import *\nfrom maceff_agentcad.annotate import print_pose\n"
                                 + (f"print_pose(up={program})\n" if program else "") + "result = Box(10, 20, 40)\n")
    for argv in (["session", "start", "bar"], ["session", "iterate", "bar", str(proj / "bar.py")], ["session", "finalize", "bar"]):
        cli.main(argv)
    judged = capsys.readouterr().out
    assert f" x {height}.0 mm in the print pose" in judged
    try:
        cli.main(["stage", "bar", "--target", "generic", "-o", str(tmp_path / "out")])
    except SystemExit as e:
        assert not e.code
    placed = json.loads((tmp_path / "out" / "bar.placement.json").read_text())["instances"][0]["transform"]
    assert placed[2][3] == pytest.approx(height / 2), "the middle of the part, at half its height in the pose"


def test_qc_counts_its_heights_from_the_bed():
    """The same starts and wall for a part modelled around the origin and for one that stands on z = 0."""
    lim, said = {"min_wall_mm": (0.9, "process")}, []
    for down in (0.0, -20.0):
        start = {"at": (0.0, 0.0, 15.0 + down), "joins_mm": 32.0 + down}
        found, _ = qc.check_air_starts([start], qc.QCSettings(), qc.Annotated(), None, 0.05, False, bed=down)
        said.append(found[0][0].message.split("(part frame), ")[1])
    assert said[0] == said[1] and said[0].startswith("z 15.00 above the bed, and meets the rest of the part only at z 32.00")
    walls = [{"kind": "wall", "z_range": [2.0 + down, 2.6 + down], "layers": 4, "width_mm": 0.5, "at": [0, 0, 2.0 + down],
              "normal": [1, 0, 0], "depth_mm": 0.5, "depth_min_mm": 0.5} for down in (0.0, -20.0)]
    for down, wall in zip((0.0, -20.0), walls):
        found = qc.check_walls({"regions": [wall]}, lim, qc.QCSettings(), bed=down)
        assert "z 2.00 to 2.60 above the bed" in found[0][0].message
