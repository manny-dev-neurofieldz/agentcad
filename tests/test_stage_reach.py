"""What the slicer lays beside the parts, a brim, a skirt or a raft: its room on the plate, and what is said of a line
that leaves the bed all the same."""
import pytest

from maceff_agentcad.gcode import bedcheck
from maceff_agentcad.gcode.model import parse
from maceff_agentcad.targets import get_target
from maceff_agentcad.targets.prusaslicer import reach_of
from tests import targetfixtures as tf
from tests.gcode_fixtures import run_cli
from tests.test_flag_contract import _write_box_stl
from tests.test_prusaslicer_target import private_config_folder  # noqa: F401


@pytest.mark.parametrize("settings, part, plate", [
    ({"skirts": "0"}, 0, 0), ({"skirts": "1", "skirt_height": "0"}, 0, 0),
    ({"skirts": "0", "brim_width": "5"}, 5, 0), ({"skirts": "0", "brim_width": "5", "brim_separation": "0.5"}, 5.5, 0),
    ({"skirts": "0", "brim_width": "5", "brim_type": "inner_only"}, 0, 0),
    ({"skirts": "0", "brim_width": "5", "brim_type": "no_brim"}, 0, 0),
    ({"skirts": "0", "brim_width": "5", "raft_layers": "2"}, 9.48, 0),      # a raft, and then no brim
    ({"skirts": "0", "raft_layers": "1"}, 6.03, 0), ({"skirts": "0", "raft_layers": "1", "support_material_style": "snug"}, 2.0, 0),
    ({"skirts": "0", "raft_layers": "3", "support_material_style": "organic", "raft_expansion": "0"}, 3.95, 0),
    ({"skirts": "2", "skirt_distance": "3", "first_layer_height": "0.3"}, 0, 4.2),
    ({"skirts": "1", "brim_width": "5", "first_layer_extrusion_width": "0.5"}, 5, 6.5),
    ({"skirts": "1", "brim_width": "5", "first_layer_extrusion_width": "0.5", "draft_shield": "enabled"}, 5, 1.5),
    ({"skirts": "1", "skirt_distance": "2", "first_layer_extrusion_width": "0", "nozzle_diameter": "0.4,0.4"}, 0, 2.6),
    ({"skirts": "nil", "brim_width": "wide", "first_layer_height": "50%", "layer_height": "0.6"}, 0, 6.6),
])
def test_how_far_the_first_layer_reaches(settings, part, plate):
    reach = reach_of(settings)
    assert (reach.part, reach.plate) == (pytest.approx(part, abs=0.005), pytest.approx(plate)) and bool(reach.why) == bool(part)


# --- stage --------------------------------------------------------------------

def stage(folder, capsys, copies, *flags, width=36, **settings):
    """``stage`` for a job of boxes, 36 x 36 mm, on the 200 x 180 mm bed; (exit status, all that was said)."""
    _write_box_stl(folder / "box.stl", (0, 0, 0), (width, 36, 2))
    tf.write_ini(folder / "base.ini", tf.synthetic_config(**{k: str(v) for k, v in settings.items()}))
    (folder / "job.toml").write_text('[job]\ndate = "2026-02-01"\n[[item]]\npart = "box"\nstl = "box.stl"\n'
                                     f'quantity = {copies}\n[print]\nlayer_height = 0.25\n[stage]\nbase_config = "base.ini"\n')
    code, out, err = run_cli(capsys, "stage", str(folder / "job.toml"), "--target", "prusaslicer", "-o", str(folder / "out"), *flags)
    return code, out + err


@pytest.mark.parametrize("copies, settings, code, says", [
    (20, dict(skirts=0), 0, None), (12, dict(skirts=0, brim_width=5), 0, None),
    (15, dict(skirts=0, brim_width=5), 2, "with 5 mm round each for a brim (brim_width 5), deeper than the 180 mm bed"),
    (1, dict(skirts=0, brim_width=5, width=195), 2, "with 5 mm more on each side for a brim (brim_width 5), off the bed"),
    (12, dict(skirts=1), 0, None), (1, dict(skirts=0, brim_width=2, width=195), 0, None),
    (20, dict(skirts=1), 0, "the skirt will leave the bed: it takes 6.6 mm")])
def test_a_brim_takes_its_room_and_a_skirt_that_has_none_is_named(tmp_path, capsys, copies, settings, code, says):
    got, said = stage(tmp_path, capsys, copies, **settings)
    assert got == code, said
    assert says in said if says else "leave the bed" not in said


@pytest.mark.skipif(not get_target("prusaslicer").available(), reason="no PrusaSlicer on this machine")
@pytest.mark.parametrize("copies, settings, past", [
    (12, dict(skirts=0, brim_width=5, brim_separation=0.5), False), (9, dict(skirts=0, raft_layers=2), False),
    (12, dict(skirts=0, raft_layers=1), False), (12, dict(skirts=0, raft_layers=3, support_material_style="snug"), False),
    (9, dict(skirts=2, brim_width=3), False), (20, dict(skirts=1), True), (1, dict(skirts=1, min_skirt_length=9000), True)])
def test_what_the_slicer_lays_down_stays_on_the_bed_or_is_an_error(tmp_path, capsys, copies, settings, past):
    code, said = stage(tmp_path, capsys, copies, "--slice", **settings)
    assert ("Skirt/Brim is laid outside the bed" in said, code) == (past, int(past)), said
    assert past or "every line the slicer laid down is" in said
    assert "a raft grows a point" not in said


@pytest.mark.parametrize("settings, told", [(dict(skirts=0, raft_layers=2), 1), (dict(skirts=0, brim_width=5), 0)])
def test_a_raft_that_is_not_sliced_gets_a_word_about_its_corners(tmp_path, capsys, settings, told):
    code, said = stage(tmp_path, capsys, 1, **settings)
    assert (code, said.count("note: a raft grows a point")) == (0, told), said


# --- the check of a sliced file -------------------------------------------------

def sliced(*lines, feature="Skirt/Brim"):
    moves = "\n".join(f"G1 X{x} Y{y} E1" for x, y in lines)
    return parse(f"M83\n;TYPE:Custom\nG1 X-9 Y-4\nG1 X60 Y-4 E9\n;LAYER_CHANGE\n;Z:0.2\n;TYPE:{feature}\nG1 X10 Y10\n{moves}\n")


@pytest.mark.parametrize("lines, says", [
    ([(200, 90)], None), ([(204.6, 90)], "4.6 mm past the right"), ([(-3, 90), (10, 183)], "3.0 mm past the left, 3.0 mm past the back")])
def test_a_line_past_the_edge_is_an_error_and_a_purge_line_is_not(lines, says):
    out = bedcheck.check(sliced(*lines), tf.synthetic_config())
    assert not out.notes and [f.severity for f in out.findings] == ["error" if says else "ok"]
    assert says is None or says in out.findings[0].sentence()


def test_a_round_bed_has_no_corners():
    import math
    ring = ",".join(f"{100 + 100 * math.cos(math.radians(a))}x{100 + 100 * math.sin(math.radians(a))}" for a in range(0, 360, 5))
    out = bedcheck.check(sliced((100, 195), (15, 185)), tf.synthetic_config(bed_shape=ring))
    assert "past its round edge" in out.findings[0].message


@pytest.mark.parametrize("model, config, says", [
    (parse("M83\nG1 X10 Y10\nG1 X300 Y10 E1\n"), {}, "does not say which lines"),
    (sliced((300, 90)), {"bed_shape": None}, "no bed_shape"),
    (parse(";LAYER_CHANGE\n;TYPE:Custom\nM83\nG1 X9 Y9 E1\n"), {}, "lays nothing down")])
def test_what_cannot_be_checked_is_said(model, config, says):
    out = bedcheck.check(model, tf.synthetic_config(**config))
    assert not out.findings and says in out.notes[0]
