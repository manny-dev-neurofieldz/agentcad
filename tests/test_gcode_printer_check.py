"""The printer's own M862 checks, read back by gcode check: the lines, the registry fields, the comparison."""
import contextlib
import gzip
import io
import json
from pathlib import Path

import pytest

from maceff_agentcad import cli, printers
from maceff_agentcad.gcode import m862, printer_check

DATA = Path(__file__).resolve().parent / "data" / "golden_pair"
MK4 = printers.BUILT_IN["mk4"]


def _check(m, config=None, material=None, printer=MK4):
    return printer_check.check(printer, m862.parse(m), config or {}, material, "test")


def _by(res):
    return {f.key: f for f in res.findings}


def _gcode(tmp_path, lines, config=""):
    p = tmp_path / "x.gcode"
    p.write_text("\n".join(lines) + "\nG1 X1 E1\n" + config)
    return p


def _run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = cli.main(list(argv)) if False else _main(argv)
    return rc, out.getvalue(), err.getvalue()


def _main(argv):
    import sys
    from unittest import mock
    with mock.patch.object(sys, "argv", ["maceff_agentcad", *argv]):
        try:
            rc = cli.main()
        except SystemExit as e:
            rc = e.code
    return rc or 0


# --- reading the lines ---------------------------------------------------------------------------------------

def test_the_four_lines_are_read_as_prusaslicer_writes_them():
    m = m862.parse('M862.1 P0.4 A1 F0 ; nozzle check\nM862.3 P "MK4" ; printer model check\n'
                   'M862.5 P2 ; g-code level check\nM862.6 P"Input shaper" ; FW feature check\nG1 X1\n')
    assert (m.nozzle_mm, m.abrasive, m.high_flow, m.model, m.gcode_level, m.features) == \
           (0.4, True, False, "MK4", "2", ["Input shaper"])
    assert len(m.lines) == 4 and m.found


def test_an_older_nozzle_line_has_no_flags_and_a_file_without_lines_says_so():
    m = m862.parse("M862.1 P0.6\n")
    assert (m.nozzle_mm, m.abrasive, m.high_flow) == (0.6, None, None)
    assert not m862.parse("G1 X1 E1\n").found


def test_the_binary_decoders_spacing_is_read_too():
    m = m862.parse('M862.1 P0.4 A0 F1\nM862.3P"MK4 IS"\n')
    assert m.high_flow is True and m.model == "MK4 IS"
    assert MK4.matches_model(m.model) and MK4.matches_model("MK4IS") and not MK4.matches_model("MINI")


def test_the_real_peg_slices_carry_the_same_lines_in_both_formats(tmp_path):
    plain = m862.parse(gzip.decompress((DATA / "peg.gcode.gz").read_bytes()).decode())
    from maceff_agentcad.gcode import bgcode
    binary = m862.parse(bgcode.gcode_text(DATA / "peg.bgcode"))
    assert (plain.nozzle_mm, plain.abrasive, plain.high_flow, plain.model) == (0.4, True, False, "MK4")
    assert (binary.nozzle_mm, binary.abrasive, binary.high_flow, binary.model) == \
           (plain.nozzle_mm, plain.abrasive, plain.high_flow, plain.model)


# --- the registry fields -------------------------------------------------------------------------------------

def test_the_registry_fields_default_to_unknown_and_read_from_a_table():
    assert MK4.nozzle_hardened is None and MK4.nozzle_high_flow is None and MK4.model == "MK4"
    p = printers.from_table("hx", {"process": "fdm", "build_volume": [1, 2, 3], "nozzle_mm": 0.6,
                                   "nozzle_hardened": True, "nozzle_high_flow": False, "model": "XL"}, "t")
    assert (p.nozzle_hardened, p.nozzle_high_flow, p.model) == (True, False, "XL")
    old = printers.from_table("o", {"process": "fdm", "build_volume": [1, 2, 3]}, "t")
    assert old.nozzle_hardened is None and old.to_dict()["nozzle_hardened"] is None
    with pytest.raises(ValueError, match="nozzle_hardened must be true or false"):
        printers.from_table("b", {"process": "fdm", "build_volume": [1, 2, 3], "nozzle_hardened": "yes"}, "t")


# --- each mismatch and match, on synthetic lines ---------------------------------------------------------------

def test_a_nozzle_that_differs_is_an_error_and_one_that_matches_is_ok():
    bad = _by(_check("M862.1 P0.6 A0 F0\n"))["M862.1 nozzle"]
    assert bad.severity == "error" and "M862.1 line says 0.6" in bad.sentence() and "printer registry" in bad.sentence()
    assert _by(_check("M862.1 P0.4 A0 F0\n"))["M862.1 nozzle"].severity == "ok"


def test_a_model_that_differs_is_an_error():
    assert _by(_check('M862.3 P "MINI"\n'))["M862.3 model"].severity == "error"
    assert _by(_check('M862.3 P "MK4"\n'))["M862.3 model"].severity == "ok"


def test_a_hardened_nozzle_the_registry_denies_is_an_error_and_an_unknown_one_a_note():
    soft = printers.Printer("mk4", "MK4", "fdm", (1, 1, 1), 0.4, model="MK4", nozzle_hardened=False)
    hard = printers.Printer("mk4", "MK4", "fdm", (1, 1, 1), 0.4, model="MK4", nozzle_hardened=True)
    line = "M862.1 P0.4 A1 F0\n"
    f = _by(_check(line, printer=soft))["M862.1 abrasive"]
    assert f.severity == "error" and "needs a hardened nozzle" in f.sentence() and "not hardened" in f.sentence()
    assert _by(_check(line, printer=hard))["M862.1 abrasive"].severity == "ok"
    res = _check(line)                                                  # the built-in MK4: hardened unknown
    assert "M862.1 abrasive" not in _by(res) and any("not checked: hardened nozzle" in n for n in res.notes)
    assert not [f for f in res.findings if f.severity == "error"]


def test_high_flow_is_compared_with_the_registry_when_it_says():
    hf = printers.Printer("mk4", "MK4", "fdm", (1, 1, 1), 0.4, model="MK4", nozzle_high_flow=False)
    assert _by(_check("M862.1 P0.4 A0 F1\n", printer=hf))["M862.1 high flow"].severity == "error"
    assert _by(_check("M862.1 P0.4 A0 F0\n", printer=hf))["M862.1 high flow"].severity == "ok"
    assert any("not checked: high-flow" in n for n in _check("M862.1 P0.4 A0 F1\n").notes)


def test_an_abrasive_flag_that_disagrees_with_the_material_is_a_warning_naming_both():
    f = _by(_check("M862.1 P0.4 A1 F0\n", {"filament_abrasive": "1"}, "TPU"))["abrasive vs material"]
    assert f.severity == "warning"
    s = f.sentence()
    assert "M862.1 A1" in s and "filament_abrasive = 1" in s and "[print] material says TPU" in s and "not abrasive" in s
    g = _by(_check("M862.1 P0.4 A0 F0\n", {"filament_abrasive": "0"}, "ASA-CF"))["abrasive vs material"]
    assert g.severity == "warning" and "will not warn" in g.sentence()
    assert _by(_check("M862.1 P0.4 A1 F0\n", {}, "PETG carbon fibre"))["abrasive vs material"].severity == "ok"
    assert _by(_check("M862.1 P0.4 A0 F0\n", {}, "PLA"))["abrasive vs material"].severity == "ok"


def test_without_a_material_the_abrasive_flag_is_not_checked_against_it():
    res = _check("M862.1 P0.4 A1 F0\n")
    assert "abrasive vs material" not in _by(res) and any("states no [print] material" in n for n in res.notes)


def test_the_slicers_own_key_stands_in_when_the_line_has_no_a():
    res = _check("M862.1 P0.4\n", {"filament_abrasive": "1"}, "ASA")
    assert _by(res)["abrasive vs material"].severity == "warning"


def test_the_material_words_that_make_a_filament_abrasive():
    assert [abr for abr in (printer_check.abrasive_material(m) for m in
                            ("ASA", "TPU", "PLA", "PETG", "ASA-CF", "PA12 GF", "Glass fibre nylon", "carbon-filled PETG"))] == \
           [False, False, False, False, True, True, True, True]


def test_a_resin_printer_or_no_printer_makes_a_note_not_a_verdict():
    res = printer_check.check(printers.BUILT_IN["form3"], m862.parse("M862.1 P0.4\n"), {}, None, "named")
    assert not res.findings and any("resin" in n for n in res.notes)
    res = printer_check.check(None, m862.parse("M862.1 P0.4\n"), {}, None, "no match")
    assert not res.findings and "--printer" in res.notes[0]


def test_which_printer_is_chosen():
    reg = printers.registry()
    reg["mk4_06"] = printers.from_table("mk4_06", {"process": "fdm", "build_volume": [1, 2, 3], "nozzle_mm": 0.6, "model": "MK4"}, "t")
    assert printer_check.choose("MK4IS", 0.4, None, None, reg)[0].name == "mk4"
    assert printer_check.choose("MK4IS", 0.6, None, None, reg)[0].name == "mk4_06"      # the nozzle breaks the tie
    assert printer_check.choose("MK4IS", 0.4, "form3", None, reg)[0].name == "form3"   # --printer wins
    assert printer_check.choose("MK4IS", 0.4, None, "Original Prusa MK4", reg)[0].name == "mk4"
    assert printer_check.choose("XL", None, None, None, reg)[0] is None
    with pytest.raises(KeyError, match="known"):
        printer_check.choose(None, None, "nope", None, reg)


# --- through the command ---------------------------------------------------------------------------------------

def test_the_command_flags_a_nozzle_the_registry_does_not_have(tmp_path):
    g = _gcode(tmp_path, ["M862.1 P0.6 A0 F0", 'M862.3 P "MK4"'], "; prusaslicer_config = begin\n; printer_model = MK4IS\n; prusaslicer_config = end\n")
    rc, out, err = _run("gcode", "check", str(g))
    assert rc == 1 and "ERROR: nozzle: the G-code's M862.1 line says 0.6 mm" in out
    rc, out, _ = _run("gcode", "check", str(g), "--json")
    assert rc == 1 and any(f["key"] == "M862.1 nozzle" and f["severity"] == "error" for f in json.loads(out))


def test_the_command_takes_the_printer_from_the_intent_or_the_flag(tmp_path):
    g = _gcode(tmp_path, ["M862.1 P0.4 A0 F0"])
    intent = tmp_path / "i.toml"
    intent.write_text('[print]\nprinter_profile = "Original Prusa MK4"\nmaterial = "PLA"\n[printers.mk4]\nlabel = "Original Prusa MK4"\n'
                      'process = "fdm"\nbuild_volume = [250, 210, 220]\nnozzle_mm = 0.6\nmodel = "MK4"\n')
    rc, out, _ = _run("gcode", "check", str(g), "--intent", str(intent))
    assert rc == 1 and "says 0.4 mm; as the printer registry (mk4, " in out and "the intent's [print] printer_profile" in out
    rc, out, err = _run("gcode", "check", str(g), "--printer", "nope")
    assert rc == 2 and "--printer" in err and "mk4" in err
    rc, out, _ = _run("gcode", "check", str(g), "--printer", "form3")
    assert rc == 0 and "form3" in out and "resin" in out


def test_the_real_peg_slice_says_what_the_printer_would(tmp_path):
    rc, out, _ = _run("gcode", "check", str(DATA / "peg.bgcode"), "--intent", str(DATA / "peg_intent.toml"))
    assert "ok: nozzle: the G-code's M862.1 line says 0.4 mm" in out and "ok: model: the G-code's M862.3 line says MK4" in out
    assert "warning: abrasive filament: M862.1 A1" in out and "[print] material says ASA" in out
    assert "not checked: hardened nozzle" in out


def test_a_real_slice_for_a_0_6_nozzle_is_flagged_against_the_mk4_registry_entry(tmp_path):
    g = tmp_path / "cube06.gcode"
    g.write_bytes(gzip.decompress((DATA / "cube_nozzle06.gcode.gz").read_bytes()))
    assert m862.parse(g.read_text()).nozzle_mm == 0.6
    rc, out, _ = _run("gcode", "check", str(g))
    assert rc == 1
    assert "ERROR: nozzle: the G-code's M862.1 line says 0.6 mm; as the printer registry (mk4, built in) says, the nozzle is 0.4 mm" in out
