"""Whether presets of a vendor bundle belong together: the conditions read here, and the slicer's own answer."""
import json
import subprocess

import pytest

from maceff_agentcad.targets import prusaslicer as ps
from maceff_agentcad.targets import prusaslicer_conditions as cond
from maceff_agentcad.targets import prusaslicer_presets as presets
from tests.gcode_fixtures import run_cli

MK4 = {"printer_notes": r"Don't remove\nPRINTER_VENDOR_PRUSA3D\nPRINTER_MODEL_MK4\nPG", "printer_model": "MK4",
       "nozzle_diameter": "0.4", "nozzle_high_flow": "0", "single_extruder_multi_material": "0"}
FIVE = dict(MK4, nozzle_diameter="0.4,0.4,0.6,0.4,0.4", printer_model='"XL5"')


@pytest.mark.parametrize("condition, settings, answer", [
    ("nozzle_diameter[0]==0.4", MK4, True),
    ("nozzle_diameter[0]==0.40", MK4, True),                       # numbers, not texts
    ("nozzle_diameter[0]!=0.8 and nozzle_diameter[0]!=0.6", MK4, True),
    ("nozzle_diameter[2]==0.6", FIVE, True),
    ("nozzle_diameter[7]==0.4", FIVE, True),                       # past the end: the first one's
    ("num_extruders>1", FIVE, True),
    ("num_extruders>1", MK4, False),
    ('printer_model=="XL5"', FIVE, True),
    ("printer_model=~/(MK3|MK4)/ and ! nozzle_high_flow[0]", MK4, True),
    ("printer_model=~/MK/", MK4, False),                           # a regular expression is for the whole text
    ("printer_notes=~/.*PG.*/", MK4, True),
    ("printer_notes!~/.*PG.*/", MK4, False),
    ("! (printer_notes=~/.*PG.*/ and single_extruder_multi_material)", MK4, True),
    ("printer_model==\"MK3\" or printer_model==\"MK4\" and nozzle_diameter[0]==0.6", MK4, False),      # and binds first
    ("(printer_model==\"MK4\" or printer_model==\"MK3\") and nozzle_diameter[0]==0.4", MK4, True),
    ("printer_model==\"MK4\" || num_extruders==1 && nozzle_diameter[0]>0.5", MK4, True),
    ("nozzle_diameter[0]>=0.4 and nozzle_diameter[0]<0.5", MK4, True),
    ("not nozzle_high_flow[0]", MK4, True),
])
def test_a_condition_is_true_of_a_printer_or_not(condition, settings, answer):
    assert cond.holds(condition, settings) is answer


@pytest.mark.parametrize("condition, says", [
    ("nozzle_diameter[0]==0.4 and", "ends too early"),
    ("(nozzle_diameter[0]==0.4", "not closed"),
    ("nozzle_diameter[0]==0.4 printer_model", "out of place"),
    ("colour==3", "no setting colour"),
    ("printer_model", "neither yes nor no"),
    ("printer_model=~\"MK4\"", "takes a /regular expression/"),
    ("printer_model=~/(MK4/", "MK4"),
    ("printer_model > 3", "not both numbers"),
    ("nozzle_diameter[0] % 2", "cannot read"),
    ("printer_model==\"MK4\" or colour==3", "no setting colour"),   # read to its end though the answer is known
])
def test_what_does_not_read_is_never_judged(condition, says):
    with pytest.raises(cond.Unreadable, match=says):
        cond.holds(condition, MK4)


VENDOR = """[vendor]
config_version = 1
[print:*all*]
layer_height = 0.2
compatible_printers_condition = printer_model=="A"
[print:Fine @A]
inherits = *all*
[print:Fine @B]
inherits = *all*
compatible_printers_condition = printer_model=="B"
[print:Any]
layer_height = 0.3
[printer:A]
printer_model = A
[printer:B]
printer_model = B
[filament:PLA @A]
temperature = 210
compatible_printers = "A";"A2"
[filament:PLA @B]
temperature = 215
compatible_printers_condition = printer_model=="B"
[filament:Thin]
temperature = 200
compatible_prints_condition = layer_height<0.25
[filament:Odd]
temperature = 200
compatible_printers_condition = printer_colour=="red"
"""


@pytest.fixture
def small(tmp_path):
    (tmp_path / "V.ini").write_text(VENDOR)
    (tmp_path / "defaults.ini").write_text("layer_height = 0.1\ntemperature = 0\nprinter_model = \n")
    return tmp_path


def _apart(small, printer, print_, filament):
    bundle = presets.Bundle.load(small / "V.ini")
    names = {"printer": printer, "print": print_, "filament": filament}
    return [(r["preset"], r["for"], r.get("instead", r.get("unread")))
            for r in cond.mismatches(bundle, {"layer_height": "0.1"}, names)]


def test_presets_are_matched_by_name_by_condition_and_through_what_they_inherit(small):
    assert _apart(small, "A", "Fine @A", "PLA @A") == [] == _apart(small, "B", "Fine @B", "PLA @B")
    assert _apart(small, "A", "Any", "PLA @A") == []                          # it says nothing: for every printer
    assert _apart(small, "A", "Fine @B", "PLA @B") == [("print", "printer", ["Fine @A"]), ("filament", "printer", ["PLA @A"])]
    assert _apart(small, "A", "Any", "Thin") == [("filament", "print", [])]
    assert _apart(small, "A", "Fine @A", "Thin") == []
    assert _apart(small, "A", "Fine @A", "Odd") == [("filament", "printer", "there is no setting printer_colour")]


def test_a_name_the_bundle_does_not_have_is_answered_with_those_that_belong(small, capsys):
    def said(printer, print_, filament):
        rc, _, err = run_cli(capsys, "base-config", "--bundle", small / "V.ini", "--defaults", small / "defaults.ini",
                             "--printer", printer, "--print", print_, "--filament", filament, "-o", small / "o.ini")
        assert rc == 2 and not (small / "o.ini").exists(), err
        return err.strip().split("; ", 1)[1]
    assert said("a", "?", "?") == "presets with that text: A"
    assert said("A", "fine", "?") == "presets for 'A' with that text: Fine @A"       # not Fine @B
    assert said("A", "@a FINE", "?") == "presets for 'A' with that text: Fine @A"
    assert said("A", "rough", "?") == "2 preset(s) for 'A', none with that text: Fine @A, Any"
    assert said("A", "Fine @A", "pla") == "presets for 'A' with that text: PLA @A"
    assert said("A", "Any", "x") == "2 preset(s) for 'A', none with that text: PLA @A, Odd"   # Odd isn't judged, so it is named


def test_a_template_is_taken_by_name_as_before(small, capsys):
    rc, _, err = run_cli(capsys, "base-config", "--bundle", small / "V.ini", "--defaults", small / "defaults.ini",
                         "--printer", "A", "--print", "*all*", "--filament", "PLA @A", "-o", small / "o.ini")
    assert rc == 0, err


def test_base_config_and_the_audit_say_what_does_not_belong_together(small, tmp_path, capsys):
    out = tmp_path / "base.ini"
    args = ["--bundle", small / "V.ini", "--defaults", small / "defaults.ini", "--printer", "A", "--print", "Fine @A"]
    rc, said, err = run_cli(capsys, "base-config", *args, "--filament", "PLA @B", "-o", out)
    assert rc == 0 and out.is_file()                                          # it can be meant, so it is built
    assert "Warning: filament preset 'PLA @B' is not for printer 'A'" in err and "there is PLA @A" in err
    kept = json.loads((tmp_path / "base.provenance.json").read_text())["mismatches"]
    assert [(m["name"], m["for_name"], m["instead"]) for m in kept] == [("PLA @B", "A", ["PLA @A"])]
    rc, said, err = run_cli(capsys, "base-audit", out, *args, "--filament", "PLA @B", "--json")
    assert rc == 0 and json.loads(said)["mismatches"] == kept and "is not for printer 'A'" in err
    rc, said, err = run_cli(capsys, "base-config", *args, "--filament", "PLA @A", "-o", out)
    assert rc == 0 and "Warning" not in err
    rc, said, err = run_cli(capsys, "base-config", *args, "--filament", "Odd", "-o", out)
    assert rc == 0 and "was not judged" in err and "printer_colour" in err


@pytest.mark.parametrize("printer", ["Original Prusa MK4 0.4 nozzle", "Original Prusa MINI & MINI+"])
def test_the_installed_slicer_offers_the_same_presets(tmp_path, printer):
    program = ps.slicer_program()
    if not program:
        pytest.skip("no PrusaSlicer here")
    try:
        path = presets.find_bundle(None)
    except Exception:
        pytest.skip("no vendor bundle here")
    bundle = presets.Bundle.load(path)
    data = presets._datadir(tmp_path, bundle=path)
    models = {name: s.get("variants", "") for (kind, name), s in bundle.sections.items() if kind == "printer_model"}
    (data / "PrusaSlicer.ini").write_text(
        "[presets]\n\n[vendor:PrusaResearch]\n"
        + "".join("model:%s = %s\n" % (m, ";".join('"%s"' % v.strip() for v in vs.split(";"))) for m, vs in models.items())
        + "\n[filaments]\n" + "".join(f"{n} = 1\n" for n in bundle.names("filament")), encoding="utf-8")
    asked = subprocess.run([program, "--datadir", str(data), "--printer-profile", printer, "--query-print-filament-profiles",
                            "--output", str(tmp_path / "q.json")], capture_output=True, text=True, timeout=120)
    if not (tmp_path / "q.json").is_file():
        pytest.skip(f"this slicer does not answer the question: {asked.stdout[-200:]}")
    offered = json.loads((tmp_path / "q.json").read_text())["print_profiles"]
    settings = {**presets.slicer_defaults(program), **bundle.resolve("printer", printer)[0]}
    for kind, theirs in (("print", {p["name"] for p in offered}),
                         ("filament", {f for p in offered for f in p["filament_profiles"]})):
        ours = {n for n in bundle.names(kind) if cond.fits(bundle, kind, n, "printer", printer, settings)}
        assert ours == theirs and len(ours) > 5, kind
