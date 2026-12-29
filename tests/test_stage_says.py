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


START = [("mug", [16.0])]


@pytest.mark.parametrize("support, air, warned", [("0", START, True), ("1", START, False), ("0", [], False)])
def test_a_piece_in_the_air_is_warned_of_when_supports_are_off(tmp_path, capsys, support, air, warned):
    path = tf.write_gcode(tmp_path / "a.gcode", dict(tf.synthetic_config(), support_material=support))
    stage._say_print(path, air)
    out = capsys.readouterr().out
    assert "the slicer reckons 1m 2s to print" in out
    assert ("supports are off, and mug has 1 piece starting in the air: z 16.00 above the bed. Fix" in out) is warned


def test_several_are_counted_and_a_file_that_is_no_gcode_is_left_to_the_check(tmp_path, capsys):
    path = tf.write_gcode(tmp_path / "a.gcode", dict(tf.synthetic_config(), support_material="0"))
    stage._say_print(path, [("tray", START[0][1] * 3)])
    assert "tray has 3 pieces starting in the air: z 16.00 above the bed and 2 more" in capsys.readouterr().out
    (tmp_path / "b.gcode").write_bytes(b"nothing of the kind")
    (tmp_path / "c.bgcode").write_bytes(b"GCDE and then cut short")
    for name in ("b.gcode", "c.bgcode", "missing.gcode"):
        stage._say_print(tmp_path / name, START)
    assert capsys.readouterr().out == ""


def test_the_rule_turned_off_and_the_pose_are_heeded(tmp_path):
    """A hook whose tip hangs beside its post, upright and on its side."""
    from maceff_agentcad.engines import get_engine, list_engines
    if "build123d" not in list_engines() or not get_engine("build123d").available():
        pytest.skip("build123d backend not available")
    from maceff_agentcad import fit
    b3d = fit._b3d()
    hook = b3d.Box(10, 10, 40) + b3d.Pos(12, 0, 15) * b3d.Box(16, 10, 6) + b3d.Pos(18, 0, 5) * b3d.Box(4, 10, 20)
    b3d.export_stl(hook, str(tmp_path / "hook.stl"))
    upright, on_its_side = {"up": [0, 0, 1]}, {"up": [0, 1, 0]}
    found = stage._air_starts(tmp_path / "hook.stl", upright, qc.QCSettings())
    assert found == [pytest.approx(15, abs=0.1)], "from the bed, though the part is modelled around the origin"
    assert stage._air_starts(tmp_path / "hook.stl", on_its_side, qc.QCSettings()) == []
    assert stage._air_starts(tmp_path / "hook.stl", upright, qc.QCSettings(severity={"starts_in_air": "off"})) == []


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
