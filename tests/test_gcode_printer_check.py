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
    assert "abrasive vs material" not in _by(res) and any("states neither [print] abrasive nor [print] material" in n for n in res.notes)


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


# --- review round: names, lists, unset fields, lines that do not read, a broken printers file -----------------------

@pytest.mark.parametrize("name", ["PETG-CF15", "PET-CF15", "PA12-CF15", "PA6-GF30", "PA-GF30", "PPS-CF10", "PA11CF", "pa_cf",
                                  "Carbon fibre PETG", "glass fiber nylon", "Glass-filled PA", "ASA-CF", "bronze fill PLA",
                                  "Steel-filled PLA", "PLA filled steel", "PLA Brass CF", "glow in the dark PLA"])
def test_filled_filaments_read_as_abrasive(name):
    assert printer_check.abrasive_material(name), name


@pytest.mark.parametrize("name", ["ASA", "TPU", "PLA", "PETG", "Polycarbonate", "polycarbonate blend", "PC", "non-abrasive PLA",
                                  "Glass clear PETG", "carbon-free PLA", "not abrasive PETG", "PA12", "Prusament PLA Galaxy Black"])
def test_plain_filaments_do_not_read_as_abrasive(name):
    assert printer_check.abrasive_material(name) is False, name


@pytest.mark.parametrize("name", ["PLA Silk Copper", "PETG Steel Blue", "PLA Stone Grey", "PLA Brass", "marble PLA"])
@pytest.mark.parametrize("flag", [0, 1])
def test_a_name_that_may_be_a_colour_or_a_fill_is_no_verdict(name, flag):
    res = _check(f"M862.1 P0.4 A{flag} F0\n", {}, name)
    assert "abrasive vs material" not in _by(res)
    assert any(f"[print] material {name} may name a colour or a fill; state [print] abrasive" in n for n in res.notes)


@pytest.mark.parametrize("stated, flag, severity", [(True, 1, "ok"), (True, 0, "warning"), (False, 0, "ok"), (False, 1, "warning")])
@pytest.mark.parametrize("material", ["PLA Brass", "PETG-CF15", "PLA", None])
def test_what_the_intent_states_wins_over_the_name(stated, flag, severity, material):
    res = printer_check.check(MK4, m862.parse(f"M862.1 P0.4 A{flag} F0\n"), {}, material, "test", abrasive=stated)
    f = _by(res)["abrasive vs material"]
    assert f.severity == severity and f"[print] abrasive = {str(stated).lower()}" in f.sentence()
    assert "as far as its name tells" not in f.sentence()


def test_a_guess_from_the_name_says_that_it_is_one():
    s = _by(_check("M862.1 P0.4 A1 F0\n", {}, "TPU"))["abrasive vs material"].sentence()
    assert "as far as its name tells" in s and "[print] abrasive = true or false" in s


@pytest.mark.parametrize("value, said", [("true", "[print] abrasive = true"), ('"yes"', "[print] abrasive must be true or false, not 'yes'")])
def test_gcode_check_reads_the_stated_value_from_the_intent(value, said, tmp_path):
    g, intent = tmp_path / "a.gcode", tmp_path / "intent.toml"
    g.write_text("M862.1 P0.4 A0 F0\nG1 X1\n", encoding="utf-8")
    intent.write_text(f'[print]\nmaterial = "PLA"\nabrasive = {value}\n', encoding="utf-8")
    res = printer_check.run(g, {}, intent, "mk4")
    assert said in " ".join([*res.notes, *(f.sentence() for f in res.findings)])


@pytest.mark.parametrize("value", ['"yes"', '"false"', "0"])
def test_a_mistyped_abrasive_costs_that_comparison_only(value, tmp_path):
    g, intent = tmp_path / "a.gcode", tmp_path / "intent.toml"
    g.write_text('M862.1 P0.6 A0 F0\nM862.3 P "MK3S"\nG1 X1\n', encoding="utf-8")
    intent.write_text(f'[print]\nmaterial = "PA6-CF"\nabrasive = {value}\n', encoding="utf-8")
    rc, out, _ = _run("gcode", "check", str(g), "--intent", str(intent), "--printer", "mk4")
    assert rc == 1 and "ERROR: nozzle:" in out and "ERROR: model:" in out
    assert out.count("[print] abrasive") == 1 and "[print] abrasive must be true or false" in out
    assert "abrasive filament" not in out                     # nor a guess from the name


@pytest.mark.parametrize("value, line", [("false", "ok: abrasive filament:"), ("true", "warning: abrasive filament:")])
def test_a_compared_abrasive_is_not_also_listed_as_not_checked(value, line, tmp_path):
    g, intent = tmp_path / "a.gcode", tmp_path / "intent.toml"
    g.write_text("M862.1 P0.4 A0 F0\nG1 X1\n", encoding="utf-8")
    intent.write_text(f'[print]\nmaterial = "PLA"\nabrasive = {value}\n', encoding="utf-8")
    _, out, _ = _run("gcode", "check", str(g), "--intent", str(intent), "--printer", "mk4")
    assert line in out and "not checked: [print] abrasive" not in out and "not checked: [print] material" in out


def test_a0_with_a_filled_material_is_a_warning_end_to_end():
    for mat in ("PA6-GF30", "PETG-CF15"):
        f = _by(_check("M862.1 P0.4 A0 F0\n", {}, mat))["abrasive vs material"]
        assert f.severity == "warning" and "will not warn" in f.sentence()
    assert _by(_check("M862.1 P0.4 A1 F0\n", {}, "PA6-GF30"))["abrasive vs material"].severity == "ok"
    assert _by(_check("M862.1 P0.4 A0 F0\n", {}, "Polycarbonate"))["abrasive vs material"].severity == "ok"


def test_a_multi_extruder_filament_abrasive_list_is_read_item_by_item():
    for value, expect in (("0,0,0,0,0", False), ("0,1", True), ("0;0", False), ("1", True), ("0", False)):
        res = _check("M862.1 P0.4\n", {"filament_abrasive": value}, "PLA")
        assert ("abrasive vs material" in _by(res) and _by(res)["abrasive vs material"].severity == "warning") == expect, value
    assert "extruder 2" in _by(_check("M862.1 P0.4\n", {"filament_abrasive": "0,1"}, "PLA"))["abrasive vs material"].sentence()
    assert m862.parse("M862.1 P0.4 A0.0 F0\n").abrasive is False and m862.parse("M862.1 P0.4 A1.0\n").abrasive is True


def test_a_printer_without_a_model_gets_a_note_not_a_model_verdict():
    bench = printers.from_table("bench", {"process": "fdm", "build_volume": [1, 2, 3], "nozzle_mm": 0.4}, "t")
    res = _check('M862.1 P0.4 A0 F0\nM862.3 P "MK4"\n', printer=bench)
    assert "M862.3 model" not in _by(res) and any("not checked: model" in n for n in res.notes)
    assert not [f for f in res.findings if f.severity == "error"]
    assert bench.matches_model("bench") and not bench.matches_model("MK4")          # the name still serves for choosing


def test_the_model_prefix_allows_letter_suffixes_only():
    assert MK4.matches_model("MK4S") and MK4.matches_model("MK4IS") and MK4.matches_model("MK4")
    assert not MK4.matches_model("MK40") and not MK4.matches_model("MK4.5")
    mk3 = printers.from_table("mk3", {"process": "fdm", "build_volume": [1, 2, 3], "model": "MK3"}, "t")
    assert mk3.matches_model("MK3S") and not mk3.matches_model("MK3.5") and not mk3.matches_model("MK3.9")


@pytest.mark.parametrize("line,nozzle,abr", [("M862.1P0.4A1", 0.4, True), ("m862.1 p0.4 a1 f0", 0.4, True),
                                             ("N12 M862.1 P0.4 A1*57", 0.4, True), ("   M862.1 P0.4*57", 0.4, None),
                                             ("M862.1 P0.6 A0 F1 ; nozzle", 0.6, False)])
def test_the_forms_of_an_m862_line_are_read(line, nozzle, abr):
    m = m862.parse(f"G28\n{line}\nG1 X1\n")
    assert (m.nozzle_mm, m.abrasive) == (nozzle, abr) and m.found and not m.unread


def test_a_line_that_does_not_read_is_reported():
    m = m862.parse("M862.1 Pabc A1\nM862.3\nM862.1 P0.4 A1 junk!\nM862.5 P2\n")
    assert len(m.unread) == 3
    res = printer_check.check(MK4, m, {}, None, "t")
    assert sum("not read" in n for n in res.notes) == 3 and any("M862.3" in n for n in res.notes)


def test_two_nozzle_lines_that_disagree_are_told():
    m = m862.parse("M862.1 P0.4 A0\nM862.1 P0.6 A0\n")
    assert m.nozzle_mm == 0.6 and any("disagree" in n for n in m.conflicts)
    assert any("disagree" in n for n in printer_check.check(MK4, m, {}, None, "t").notes)


def test_a_broken_printers_file_is_named_not_blamed_on_the_gcode(tmp_path, monkeypatch):
    cfgdir = tmp_path / "xdg" / "maceff-agentcad"
    cfgdir.mkdir(parents=True)
    (cfgdir / "printers.toml").write_text("[printers.bad\nprocess = 1\n")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    g = _gcode(tmp_path, ["M862.1 P0.4 A0 F0"], "; prusaslicer_config = begin\n; printer_model = MK4IS\n; prusaslicer_config = end\n")
    rc, out, err = _run("gcode", "check", str(g))
    assert "printers.toml" in out and "could not be read" in out and "the G-code could not be read" not in out


def test_choosing_says_when_it_had_a_choice():
    reg = printers.registry()
    reg["mk4b"] = printers.from_table("mk4b", {"process": "fdm", "build_volume": [1, 2, 3], "nozzle_mm": 0.4, "model": "MK4"}, "t")
    p, why = printer_check.choose("MK4IS", 0.4, None, None, reg)
    assert p.name == "mk4" and "mk4b" in why and "--printer" in why
    p, why = printer_check.choose("MK4IS", 0.9, None, None, reg)
    assert "nozzle" in why
    p, why = printer_check.choose("MK4IS", 0.4, None, "Original Prusa MK4 Input Shaper 0.4 nozzle", reg)
    assert p is not None and "printer_profile" in why and "names no printer" in why        # falls back to the file's model
    p, why = printer_check.choose("MK4IS", 0.4, "form3", "Original Prusa MK4", reg)
    assert p.name == "form3" and "printer_profile" in why


def test_the_flags_disagreeing_with_the_slicers_key_and_the_missing_flag_are_told():
    f = _by(_check("M862.1 P0.4 A0\n", {"filament_abrasive": "1"}, "PLA"))
    assert f["abrasive flags"].severity == "warning" and "A0" in f["abrasive flags"].sentence()
    res = _check("M862.1 P0.4\n", {}, "PLA-CF")
    assert any("not checked" in n and "PLA-CF" in n for n in res.notes)
    res = _check("M862.1 P0.4\n", {"nozzle_high_flow": "1"}, None, printer=printers.Printer("x", "X", "fdm", (1, 1, 1), 0.4, model="MK4", nozzle_high_flow=False))
    assert _by(res)["M862.1 high flow"].severity == "error"


def test_unread_lines_are_said_even_when_no_printer_is_chosen():
    m = m862.parse("M862.1 Pzz\nM862.3 P \"MK4\"\nM862.3 P \"XL\"\n")
    out = printer_check.check(None, m, {}, None, "the file names no printer model")
    text = "\n".join(out.notes)
    assert "not read" in text and "XL" in text


def test_high_flow_from_the_configuration_is_not_said_to_be_the_m862_line():
    m = m862.parse("M862.1 P0.4\n")
    p = printers.Printer(name="hf", label="hf", process="fdm", build_volume=(250, 210, 220), nozzle_mm=0.4,
                         nozzle_high_flow=False)
    out = printer_check.check(p, m, {"nozzle_high_flow": "1"}, None, "test")
    msg = " ".join(f.message for f in out.findings if f.key == "M862.1 high flow")
    assert "nozzle_high_flow = 1" in msg and "M862.1 line says F1" not in msg
