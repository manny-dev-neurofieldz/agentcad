"""Retraction read back by gcode check: the retractions the moves make, beside the values the slicer was set to.

Real slices (tests/data/golden_pair, README there): the peg in both encodings (retract_length 0.7 at 35 mm/s,
de-retract 25 mm/s, ramping lift), ``retract_wipe`` (1.2 mm at 40 mm/s, de-retract 30 mm/s, wipe with 70 %
before it, restart extra 0.1) and ``retract_zhop`` (0.5 mm at 45 mm/s, deretract_speed 0, a direct 0.4 mm lift).
Synthetic text only for what a slicer here does not write: firmware retraction, no configuration, no retraction.
"""
import contextlib
import gzip
import io
import json
from pathlib import Path

import pytest

from maceff_agentcad import cli
from maceff_agentcad.gcode import bgcode, retraction

DATA = Path(__file__).resolve().parent / "data" / "golden_pair"


def _text(name):
    path = DATA / name
    return gzip.decompress(path.read_bytes()).decode() if name.endswith(".gz") else bgcode.gcode_text(path)


def _config(text):
    from maceff_agentcad.gcode import check
    return check.config_from_text(text)


def _peg_config():
    from maceff_agentcad.gcode import check
    return check.embedded_config(DATA / "peg.bgcode")


def _by(findings):
    return {f.key: f for f in findings}


def _run(*argv):
    import sys
    from unittest import mock
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
            mock.patch.object(sys, "argv", ["maceff_agentcad", *map(str, argv)]):
        try:
            rc = cli.main()
        except SystemExit as e:
            rc = e.code
    return rc or 0, out.getvalue(), err.getvalue()


# --- the real peg, both encodings --------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["peg.gcode.gz", "peg.bgcode"])
def test_the_peg_reads_back_as_its_configuration_says(name):
    rb = retraction.read(_text(name))
    rec = rb.record()
    assert rec["count"] == 72 and rec["lengths"] == {"0.7": 72}
    assert rec["speeds_mm_s"] == {"35": 72} and rec["deretract_speeds_mm_s"] == {"25": 71}
    assert rec["primed"] == 71 and rec["restart_extras"] == {"0": 71}
    assert rec["custom"] == 1                                   # the start G-code's own E-2 is not the slicer's
    assert rec["firmware"] == 0 and rec["wipes"] == 0
    found = _by(retraction.check(rb, _peg_config()).findings)
    for key in ("retraction length", "retract speed", "deretract speed", "restart extra", "retraction lift"):
        assert found[key].severity == "ok", found[key].sentence()
    assert found["retraction length"].found == "0.7" and found["retraction length"].intended == "0.7"
    assert found["retract speed"].found == "35"
    # a ramping lift: the lifts vary, none above travel_max_lift
    assert "travel_max_lift = 1.5" in found["retraction lift"].sentence()


def test_both_encodings_of_the_peg_give_the_same_readback():
    assert retraction.read(_text("peg.gcode.gz")).record() == retraction.read(_text("peg.bgcode")).record()


# --- slices made here with other values ---------------------------------------------------------------------------

def test_a_wiping_slice_sums_its_wipe_into_one_retraction_and_reads_the_restart_extra():
    text = _text("retract_wipe.gcode.gz")
    rb = retraction.read(text)
    rec = rb.record()
    assert rec["lengths"] == {"1.2": rec["count"]}
    # the first retraction, after the purge line, has no printed path behind it to wipe along
    assert rec["wipes"] == rec["count"] - 1 and rb.retractions[0].wipe == 0 and rb.retractions[0].before_wipe == 1.2
    assert rec["speeds_mm_s"] == {"40": sum(rec["speeds_mm_s"].values())}
    assert rec["deretract_speeds_mm_s"] == {"30": rec["primed"]} and rec["restart_extras"] == {"0.1": rec["primed"]}
    assert rec["before_wipe"] == {"0.84": rec["wipes"]}
    found = _by(retraction.check(rb, _config(text)).findings)
    assert all(f.severity == "ok" for f in found.values()), [f.sentence() for f in found.values()]
    assert found["restart extra"].found == "0.1" and found["wipe"].found == "70%"
    assert "1 retraction does not wipe" in found["wipe"].sentence()


def test_a_direct_lift_slice_reads_its_lift_and_a_zero_deretract_speed_as_the_retract_speed():
    text = _text("retract_zhop.gcode.gz")
    rb = retraction.read(text)
    rec = rb.record()
    assert rec["lengths"] == {"0.5": rec["count"]} and rec["wipes"] == 0
    assert set(rec["lifts"]) <= {"0.4", "0"} and rec["lifts"]["0.4"] >= rec["count"] - 1
    found = _by(retraction.check(rb, _config(text)).findings)
    assert all(f.severity == "ok" for f in found.values()), [f.sentence() for f in found.values()]
    assert found["retraction lift"].found == "0.4"
    assert found["deretract speed"].found == "45" and "deretract_speed = 0" in found["deretract speed"].sentence()


# --- disagreements -------------------------------------------------------------------------------------------------

def test_an_edited_peg_warns_naming_both_values():
    text = _text("peg.gcode.gz")
    first = text.index("G1 E-.7 F2100")
    edited = text[:first] + text[first:].replace("G1 E-.7 F2100", "G1 E-.9 F1800", 5)
    found = _by(retraction.check(retraction.read(edited), _config(edited)).findings)
    length = found["retraction length"]
    assert length.severity == "warning" and "0.9" in length.sentence() and "retract_length = 0.7" in length.sentence()
    assert "67 of 72" in length.sentence() and "Fix:" in length.sentence()
    speed = found["retract speed"]
    assert speed.severity == "warning" and "30" in speed.sentence() and "retract_speed = 35" in speed.sentence()


def test_a_retract_speed_above_the_machine_limit_is_said():
    text = _text("peg.gcode.gz").replace("G1 E-.7 F2100", "G1 E-.7 F9000").replace("; retract_speed = 35", "; retract_speed = 150")
    found = _by(retraction.check(retraction.read(text), _config(text)).findings)
    assert found["retract speed"].severity == "warning"
    assert "M203" in found["retract speed"].sentence()        # the file's own limit line (review round 1)


def test_retractions_where_the_configuration_says_none_warn():
    text = "M83\n;LAYER_CHANGE\n;Z:0.2\nG1 X1 Y1 E1\nG1 E-.8 F2100\nG1 X9 Y9\nG1 E.8 F1500\nG1 X10 Y9 E1\n" \
           "; prusaslicer_config = begin\n; retract_length = 0\n; retract_speed = 35\n; prusaslicer_config = end\n"
    found = _by(retraction.check(retraction.read(text), _config(text)).findings)
    assert found["retraction length"].severity == "warning" and "retract_length = 0" in found["retraction length"].sentence()


# --- what cannot be compared ---------------------------------------------------------------------------------------

def test_firmware_retraction_is_counted_and_its_length_is_not_guessed():
    text = "M83\n;LAYER_CHANGE\n;Z:0.2\nG1 X1 Y1 E1\nG10\nG1 Z0.6\nG1 X9 Y9\nG1 Z0.2\nG11\nG1 X10 Y9 E1\n" \
           "; prusaslicer_config = begin\n; use_firmware_retraction = 1\n; retract_length = 0.7\n; prusaslicer_config = end\n"
    rb = retraction.read(text)
    assert rb.record()["firmware"] == 1 and rb.record()["count"] == 0
    res = retraction.check(rb, _config(text))
    assert not any(f.key in ("retraction length", "retract speed") for f in res.findings)
    assert any("firmware" in n and "not checked" in n and "M207" in n for n in res.notes)


def test_a_file_without_configuration_reports_the_moves_and_compares_nothing():
    text = "M83\n;LAYER_CHANGE\n;Z:0.2\nG1 X1 Y1 E1\nG1 E-.8 F2100\nG1 X9 Y9\nG1 E.8 F1500\nG1 X10 Y9 E1\n"
    res = retraction.check(retraction.read(text), {})
    assert res.findings == []
    assert any("1 retraction" in n and "0.8 mm" in n and "35 mm/s" in n for n in res.notes)
    assert any("not checked" in n and "configuration" in n for n in res.notes)


def test_a_file_without_retractions_says_so_without_a_verdict():
    text = "M83\n;LAYER_CHANGE\n;Z:0.2\nG1 X1 Y1 E1\n; prusaslicer_config = begin\n; retract_length = 0.7\n; prusaslicer_config = end\n"
    res = retraction.check(retraction.read(text), _config(text))
    assert res.findings == [] and any("no retraction" in n and "not checked" in n for n in res.notes)


def test_absolute_extrusion_and_a_filament_override_are_read():
    text = "M82\nG92 E0\n;LAYER_CHANGE\n;Z:0.2\nG1 X1 Y1 E5\nG1 E4.4 F2400\nG1 X9 Y9\nG1 E5 F2400\nG1 X10 Y9 E6\n" \
           "; prusaslicer_config = begin\n; retract_length = 0.7\n; filament_retract_length = 0.6\n; retract_speed = 35\n" \
           "; filament_retract_speed = 40\n; prusaslicer_config = end\n"
    found = _by(retraction.check(retraction.read(text), _config(text)).findings)
    assert found["retraction length"].severity == "ok" and "filament_retract_length = 0.6" in found["retraction length"].sentence()
    assert found["retract speed"].severity == "ok"


# --- through the command -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["peg.gcode.gz", "peg.bgcode"])
def test_the_command_prints_the_readback_and_json_carries_it(tmp_path, name):
    path = DATA / name
    if name.endswith(".gz"):
        path = tmp_path / "peg.gcode"
        path.write_text(_text(name))
    rc, out, err = _run("gcode", "check", path, "--intent", DATA / "peg_intent.toml")
    assert rc == 1                                              # the intent's layer_height error, as before
    assert "ok: retraction length: 72 retractions of 0.7 mm" in out
    assert "retraction: read from the moves:" in out
    rc, out, err = _run("gcode", "check", path, "--json")
    got = [f for f in json.loads(out) if f["rule"] == "retraction"]
    assert {f["key"] for f in got} >= {"retraction length", "retract speed", "deretract speed"}
    assert all(f["severity"] == "ok" for f in got)
    assert "retraction: read from the moves:" in err


# --- review round 1: what the reader cannot tell is not checked; causes are possibilities --------------------------
# Real-file variants below are edited copies of the real slices, made in the test by string replacement.

def _check_text(text):
    return retraction.check(retraction.read(text), _config(text))


def test_a_warning_states_its_cause_as_a_possibility_not_a_fact():
    text = _text("peg.gcode.gz")
    first = text.index("G1 E-.7 F2100")
    edited = text[:first] + text[first:].replace("G1 E-.7 F2100", "G1 E-.9 F2100", 5)
    sentence = _by(_check_text(edited).findings)["retraction length"].sentence()
    assert "may have been edited or post-processed" in sentence and "the file was edited" not in sentence


def test_a_peg_without_layer_comments_is_not_compared():
    # the peg with every ;LAYER_CHANGE line removed: its start G-code's E-2 can no longer be told apart
    text = "\n".join(l for l in _text("peg.gcode.gz").split("\n") if not l.startswith(";LAYER_CHANGE"))
    res = _check_text(text)
    assert res.findings == []
    assert any("not checked" in n and ";LAYER_CHANGE" in n for n in res.notes)
    assert any(n.startswith("retraction: read from the moves:") for n in res.notes)


def test_a_peg_with_a_tool_change_is_not_compared():
    # the peg with a T1 line after its first layer change, and retract_length given per extruder
    text = _text("peg.gcode.gz").replace(";LAYER_CHANGE\n", ";LAYER_CHANGE\nT1\n", 1)
    text = text.replace("; retract_length = 0.7\n", "; retract_length = 0.7,1.2\n")
    res = _check_text(text)
    assert res.findings == []
    assert any("not checked" in n and "T1" in n for n in res.notes)


def test_a_list_key_with_values_per_extruder_is_not_compared():
    text = _text("peg.gcode.gz").replace("; retract_length = 0.7\n", "; retract_length = 0.7,1.2\n")
    res = _check_text(text)
    found = _by(res.findings)
    assert "retraction length" not in found and found["retract speed"].severity == "ok"
    assert any("not checked" in n and "retract_length = 0.7,1.2" in n for n in res.notes)
    same = _text("peg.gcode.gz").replace("; retract_length = 0.7\n", "; retract_length = 0.7,0.7\n")
    assert _by(_check_text(same).findings)["retraction length"].severity == "ok"


def test_a_relative_z_hop_leaves_the_lift_unchecked():
    # the z-hop slice with its first hop rewritten as a relative move
    text = _text("retract_zhop.gcode.gz")
    at = text.index("G1 E-.5 F2700\nG1 Z.8 F720\n")
    text = text[:at] + text[at:].replace("G1 Z.8 F720\n", "G91\nG1 Z.4 F720\nG90\n", 1)
    res = _check_text(text)
    found = _by(res.findings)
    assert "retraction lift" not in found and found["retraction length"].severity == "ok"
    assert any("not checked" in n and "G91" in n for n in res.notes)


# --- review round 1: the machine limit is the file's own M203 line --------------------------------------------------

def _fast_peg():
    return _text("peg.gcode.gz").replace("G1 E-.7 F2100", "G1 E-.7 F9000").replace("; retract_speed = 35", "; retract_speed = 150")


def test_the_limit_warning_names_the_files_m203_line():
    f = _by(_check_text(_fast_peg()).findings)["retract speed"]
    assert f.severity == "warning" and "M203 X300 Y300 Z40 E100" in f.sentence() and "line 16" in f.sentence()


def test_a_higher_m203_limit_is_no_warning():
    text = _fast_peg().replace("M203 X300 Y300 Z40 E100", "M203 X300 Y300 Z40 E200")
    assert _by(_check_text(text).findings)["retract speed"].severity == "ok"


def test_without_an_m203_line_the_limit_is_not_asserted():
    text = "\n".join(l for l in _fast_peg().split("\n") if not l.startswith("M203"))
    res = _check_text(text)
    assert _by(res.findings)["retract speed"].severity == "ok"
    assert any("not checked" in n and "M203" in n and "machine_max_feedrate_e = 100" in n for n in res.notes)


# --- review round 1: two wipe layouts, as measured -------------------------------------------------------------------

def test_the_wipe_slice_has_two_layouts_and_the_finding_says_both():
    text = _text("retract_wipe.gcode.gz")
    rb = retraction.read(text)
    after = rb.record()["after_wipe"]
    assert after["0"] == 33 and sum(c for v, c in after.items() if v != "0") == 28
    sentence = _by(retraction.check(rb, _config(text)).findings)["wipe"].sentence()
    assert "33 finish along the wipe" in sentence and "28 finish standing still after it" in sentence


# --- follow-ups after review: guards count only the compared regions, settings that do not read, wording ------------
# Real-file variants are edited copies of the real slices, made in each test by string replacement.

def _end_custom(text, lines):
    """The text with lines added at the start of its end G-code (after the last ;TYPE:Custom)."""
    at = text.rindex(";TYPE:Custom\n") + len(";TYPE:Custom\n")
    return text[:at] + lines + text[at:]


def test_a_g91_move_in_the_end_gcode_leaves_the_slicers_lift_checked():
    text = _end_custom(_text("retract_zhop.gcode.gz"), "G91\nG1 Z10 F720\nG90\n")
    found = _by(_check_text(text).findings)
    assert found["retraction lift"].severity == "ok" and found["retraction lift"].found == "0.4"


def test_a_tool_line_in_the_start_gcode_does_not_stop_the_comparison():
    text = _text("peg.gcode.gz").replace("M83 ; extruder relative mode\n", "M83 ; extruder relative mode\nT1\n", 1)
    res = _check_text(text)
    assert _by(res.findings)["retraction length"].severity == "ok"
    assert not any("changes tool" in n for n in res.notes)


def test_per_extruder_values_are_compared_as_numbers():
    text = _text("peg.gcode.gz").replace("; retract_length = 0.7\n", "; retract_length = 0.7, 0.70\n")
    assert _by(_check_text(text).findings)["retraction length"].severity == "ok"


def test_an_m203_line_the_slicer_did_not_write_still_caps_and_is_named_as_such():
    # PrusaSlicer 2.9.6 with machine_limits_usage = time_estimate_only or ignore writes no M203 (checked by slicing);
    # a line in such a file came from custom G-code or an edit, and the firmware obeys it all the same.
    text = _fast_peg().replace("; machine_limits_usage = emit_to_gcode", "; machine_limits_usage = time_estimate_only")
    f = _by(_check_text(text).findings)["retract speed"]
    assert f.severity == "warning" and "machine_limits_usage = time_estimate_only" in f.sentence()
    assert "likely came from custom G-code, an edit, or a slice with other settings" in f.sentence()


def test_an_m203_limit_applies_only_from_where_it_is_set():
    text = "\n".join(l for l in _fast_peg().split("\n") if not l.startswith("M203"))
    rb0 = retraction.read(text)
    after = rb0.retractions[9].line                      # the limit set just after the 10th retraction
    lines = text.split("\n")
    lines.insert(after, "M203 X300 Y300 Z40 E100")
    text = "\n".join(lines)
    res = _check_text(text)
    f = _by(res.findings)["retract speed"]
    assert f.severity == "warning" and "62 retractions" in f.sentence() and f"line {after + 1}" in f.sentence()
    assert any("not checked" in n and "10 retractions" in n and "no M203" in n for n in res.notes)


def test_m203_e0_is_not_read_as_a_zero_speed():
    text = _fast_peg().replace("M203 X300 Y300 Z40 E100", "M203 X300 Y300 Z40 E0")
    res = _check_text(text)
    f = _by(res.findings)["retract speed"]
    assert f.severity == "ok" and "moves at 0 mm/s" not in f.sentence()
    assert any("not checked" in n and "E0" in n for n in res.notes)


def test_no_retraction_is_a_possibility_not_an_assertion_of_an_edit():
    text = "M83\n;LAYER_CHANGE\n;Z:0.2\nG1 X1 Y1 E1\n; prusaslicer_config = begin\n; retract_length = 0.7\n; prusaslicer_config = end\n"
    note = [n for n in _check_text(text).notes if "no retraction" in n][0]
    assert "or the file was edited" not in note and "may" in note


def test_one_wiping_retraction_is_described_without_a_zero_count():
    text = ("M83\n;LAYER_CHANGE\n;Z:0.2\nG1 X0 Y0 E1\nG1 X10 Y0 E1\nG1 E-.84 F2400\n;WIPE_START\nG1 X5 Y0 E-.36 F8000\n;WIPE_END\n"
            "G1 X20 Y20\nG1 E1.2 F1800\nG1 X30 Y20 E1\n; prusaslicer_config = begin\n; retract_length = 1.2\n"
            "; wipe = 1\n; retract_before_wipe = 70%\n; prusaslicer_config = end\n")
    sentence = _by(_check_text(text).findings)["wipe"].sentence()
    assert " 0 finish" not in sentence and "finishes along the wipe" in sentence


@pytest.mark.parametrize("name, key, raw, said", [
    ("peg.gcode.gz", "deretract_speed", None, "deretract_speed is absent"),
    ("peg.gcode.gz", "retract_restart_extra", "abc", "retract_restart_extra is unreadable: abc"),
    ("retract_zhop.gcode.gz", "retract_lift", "junk", "retract_lift is unreadable: junk"),
    ("retract_wipe.gcode.gz", "retract_before_wipe", "lots", "retract_before_wipe is unreadable: lots"),
    ("peg.gcode.gz", "retract_length", "0.7mm", "retract_length is unreadable: 0.7mm"),
    ("peg.gcode.gz", "retract_length", "nan", "retract_length is unreadable: nan"),
])
def test_a_setting_that_is_absent_or_unreadable_is_said(name, key, raw, said):
    text = _text(name)
    old = [l for l in text.split("\n") if l.startswith(f"; {key} = ")][0]
    text = text.replace(old + "\n", "" if raw is None else f"; {key} = {raw}\n")
    res = _check_text(text)
    assert any(n == f"retraction: not checked: {said}" for n in res.notes), res.notes
    assert not any(" ; . " in f.sentence() or "; ." in f.sentence() for f in res.findings)


def test_an_ok_line_prints_the_measured_value_beside_the_configured_one():
    text = _text("peg.gcode.gz").replace("; retract_speed = 35\n", "; retract_speed = 35.008\n")
    sentence = _by(_check_text(text).findings)["retract speed"].sentence()
    assert "72 retractions at 35 mm/s (F2100)" in sentence and "retract_speed = 35.008" in sentence
    assert "35.008 mm/s" not in sentence and "F2100.5" not in sentence


def test_a_lift_off_by_two_microns_per_rounding_reads_as_one_disagreement():
    text = _text("retract_zhop.gcode.gz").replace("; retract_lift = 0.4\n", "; retract_lift = 0.402\n")
    f = _by(_check_text(text).findings)["retraction lift"]
    assert f.severity == "warning" and "0 of 61 lifts" in f.sentence() and "61 lifts of 0.4 mm" in f.sentence()


def test_a_short_prime_says_less_not_negative_more():
    text = _text("peg.gcode.gz").replace("G1 E.7 F1500", "G1 E.5 F1500")
    sentence = _by(_check_text(text).findings)["restart extra"].sentence()
    assert "0.2 mm less than the retraction" in sentence and "-0.2" not in sentence


def test_a_3mf_says_it_holds_no_moves(tmp_path):
    import zipfile
    p = tmp_path / "project.3mf"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("Metadata/Slic3r_PE.config", "; retract_length = 0.7\n")
    assert retraction.run(p, {"retract_length": "0.7"}).notes == ["retraction: not checked: a 3MF holds no moves"]


def test_each_capping_m203_line_is_named_with_the_retractions_it_governs():
    # the peg's own M203 ... E100 from the start, and an E110 set just after the 10th retraction: both cap the fast
    # retract speed, 10 retractions under the first and 62 under the second.
    text = _fast_peg()
    rb0 = retraction.read(text)
    lines = text.split("\n")
    lines.insert(rb0.retractions[9].line, "M203 X300 Y300 Z40 E110")
    s = _by(_check_text("\n".join(lines)).findings)["retract speed"].sentence()
    assert "E100" in s and "E110" in s, s
    assert "limits the extruder to 100 mm/s for the 10 retractions" in s, s
    assert "limits the extruder to 110 mm/s for the 62 retractions" in s, s
