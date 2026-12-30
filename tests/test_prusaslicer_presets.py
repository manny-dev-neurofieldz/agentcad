"""A base configuration built from named presets, and the audit for keys the presets do not give.

The unit tests run on a small synthetic vendor bundle (a printer, a print and two filament presets, with
abstract templates and an inheritance chain that overrides in order) and a synthetic default configuration. The
incident they reproduce: a donor configuration with a profile laid over it kept two filament keys of another
material (``filament_abrasive``, ``full_fan_speed_layer``), and the printer flagged the nozzle; the audit must
name both. The tests marked ``slicer`` need PrusaSlicer and the bundle it ships: there PrusaSlicer resolves the
same presets itself, and the two results are compared key by key.
"""

import json
from pathlib import Path

import pytest

from maceff_agentcad.targets import TargetError
from maceff_agentcad.targets import prusaslicer as ps
from maceff_agentcad.targets import prusaslicer_config as pconfig
from maceff_agentcad.targets import prusaslicer_presets as presets
from tests.gcode_fixtures import run_cli

BUNDLE = """# a small vendor bundle
[vendor]
name = Test Vendor
config_version = 9.1.2

[printer_model:T1]
name = Test One

[print:*common*]
perimeters = 2
fill_density = 15%
layer_height = 0.2
bridge_speed = 30

[print:*fast*]
perimeters = 3
bridge_speed = 60

[print:*quality*]
bridge_speed = 45

[print:0.20mm DRAFT]
inherits = *common*; *fast*; *quality*
layer_height = 0.20
compatible_printers_condition = nozzle_diameter[0]==0.4

[printer:*common*]
bed_shape = 0x0,100x0,100x100,0x100
retract_length = 1.0
retract_before_wipe = 70

[printer:Test One 0.4]
inherits = *common*
nozzle_diameter = 0.4
retract_length = 0.8
alias = T1

[filament:*common*]
temperature = 200
filament_abrasive = 0
full_fan_speed_layer = 0

[filament:*PLA*]
inherits = *common*
filament_type = PLA
temperature = 210
full_fan_speed_layer = 4

[filament:Test PLA]
inherits = *PLA*
filament_vendor = Maker
temperature = 215

[filament:Test CF]
inherits = *common*
filament_type = PETG
filament_abrasive = 1
temperature = 250
"""

DEFAULTS = {
    "perimeters": "3", "fill_density": "20%", "layer_height": "0.3", "bridge_speed": "60",
    "bed_shape": "0x0,200x0,200x200,0x200", "retract_length": "2", "retract_before_wipe": "0%",
    "nozzle_diameter": "0.4", "temperature": "200", "filament_abrasive": "0", "full_fan_speed_layer": "0",
    "filament_type": "PLA", "filament_vendor": "(Unknown)", "filament_retract_length": "nil",
    "start_gcode": "G28", "gcode_flavor": "reprap",
    "print_settings_id": "", "printer_settings_id": "", "filament_settings_id": "",
}
PERCENT = frozenset({"retract_before_wipe"})
NAMES = {"printer": "Test One 0.4", "print": "0.20mm DRAFT", "filament": "Test PLA"}
FLAGS = ["--printer", "Test One 0.4", "--print", "0.20mm DRAFT", "--filament", "Test PLA"]


@pytest.fixture
def bundle(tmp_path):
    path = tmp_path / "TestVendor.ini"
    path.write_text(BUNDLE)
    return presets.Bundle.load(path)


@pytest.fixture
def files(tmp_path):
    (tmp_path / "TestVendor.ini").write_text(BUNDLE)
    defaults = tmp_path / "defaults.ini"
    defaults.write_text("".join(f"{k} = {v}\n" for k, v in DEFAULTS.items()))
    return tmp_path / "TestVendor.ini", defaults


# --- the bundle and its chains -------------------------------------------------------------------------------

def test_a_chain_lays_parents_in_order_and_the_sections_own_keys_last(bundle):
    values, ancestor, chain = bundle.resolve("print", "0.20mm DRAFT")
    assert chain == ["*common*", "*fast*", "*quality*", "0.20mm DRAFT"]
    assert values["bridge_speed"] == "45" and ancestor["bridge_speed"] == "*quality*"      # the last parent wins
    assert values["perimeters"] == "3" and ancestor["perimeters"] == "*fast*"              # a later parent beats common
    assert values["fill_density"] == "15%" and ancestor["fill_density"] == "*common*"
    assert ancestor["layer_height"] == "0.20mm DRAFT"                                      # the section's own key wins


def test_links_between_presets_are_not_settings(bundle):
    values, _, _ = bundle.resolve("print", "0.20mm DRAFT")
    assert "inherits" not in values and "compatible_printers_condition" not in values
    assert "alias" not in bundle.resolve("printer", "Test One 0.4")[0]


def test_the_same_template_name_in_two_section_types_does_not_mix(bundle):
    assert bundle.resolve("printer", "Test One 0.4")[0]["retract_length"] == "0.8"
    assert "temperature" not in bundle.resolve("printer", "Test One 0.4")[0]
    assert bundle.resolve("filament", "Test CF")[2] == ["*common*", "Test CF"]


def test_an_unknown_preset_is_refused_with_near_names_and_an_unknown_parent_by_name(bundle, tmp_path):
    with pytest.raises(TargetError, match="no filament preset 'Test PL'.*Test PLA"):
        bundle.resolve("filament", "Test PL")
    broken = tmp_path / "Broken.ini"
    broken.write_text("[print:A]\ninherits = *gone*\nperimeters = 1\n")
    with pytest.raises(TargetError, match=r"'A' inherits '\*gone\*', which Broken.ini does not define"):
        presets.Bundle.load(broken).resolve("print", "A")


def test_a_loop_in_inherits_is_refused_not_followed(tmp_path):
    loop = tmp_path / "Loop.ini"
    loop.write_text("[print:A]\ninherits = B\n[print:B]\ninherits = A\n")
    with pytest.raises(TargetError, match="inherits itself"):
        presets.Bundle.load(loop).resolve("print", "A")


def test_a_file_that_is_not_a_vendor_bundle_is_refused(tmp_path):
    flat = tmp_path / "flat.ini"
    flat.write_text("perimeters = 2\n")
    with pytest.raises(TargetError, match="not a PrusaSlicer vendor bundle"):
        presets.Bundle.load(flat)


def test_the_bundle_version_line_is_read(bundle):
    assert bundle.version == "9.1.2"


# --- build ---------------------------------------------------------------------------------------------------

def test_the_base_starts_from_defaults_and_each_type_lays_its_own_keys(bundle):
    base = presets.build(bundle, DEFAULTS, NAMES)
    s = base.settings
    assert s["bed_shape"] == "0x0,100x0,100x100,0x100"            # printer
    assert s["perimeters"] == "3" and s["layer_height"] == "0.2"  # print; 0.20 is written as the slicer does
    assert s["temperature"] == "215" and s["full_fan_speed_layer"] == "4"   # filament
    assert s["gcode_flavor"] == "reprap"                          # nothing set it: the default
    assert base.source["gcode_flavor"] == {"from": "default"}
    assert base.source["bridge_speed"] == {"type": "print", "preset": "0.20mm DRAFT", "ancestor": "*quality*"}
    assert base.source["temperature"]["ancestor"] == "Test PLA"
    assert base.source["full_fan_speed_layer"]["ancestor"] == "*PLA*"


def test_a_percentage_the_bundle_writes_bare_is_the_percentage_the_slicer_reads(bundle):
    assert presets.build(bundle, DEFAULTS, NAMES, PERCENT).settings["retract_before_wipe"] == "70"   # as the bundle has it
    assert presets.canonical("0.30") == "0.3" and presets.canonical("2.0") == "2"
    assert presets.canonical("0.42") == "0.42" and presets.canonical("80", True) == "80%"   # mm stay mm
    assert presets.canonical("0x0,10x0") == "0x0,10x0"            # text is kept
    assert presets.canonical("2500,2500") == "2500,2500"


def test_the_preset_names_are_written_as_the_slicer_writes_them(bundle):
    s = presets.build(bundle, DEFAULTS, NAMES).settings
    assert s["print_settings_id"] == "0.20mm DRAFT"
    assert s["printer_settings_id"] == "Test One 0.4"
    assert s["filament_settings_id"] == '"Test PLA"'              # a list value, quoted when it needs it


def test_a_preset_key_the_slicer_does_not_know_is_reported_not_written(bundle):
    base = presets.build(bundle, {k: v for k, v in DEFAULTS.items() if k != "bridge_speed"}, NAMES)
    assert "bridge_speed" not in base.settings and "print:bridge_speed" in base.dropped


def test_the_provenance_names_the_bundle_the_slicer_and_each_key(bundle):
    base = presets.build(bundle, DEFAULTS, NAMES)
    prov = presets.provenance(base, bundle, "9.9.9")
    assert prov["schema"] == "maceff_agentcad.base_config/1" and prov["slicer"] == "9.9.9"
    assert prov["bundle"]["config_version"] == "9.1.2" and prov["bundle"]["file"] == "TestVendor.ini"
    assert len(prov["bundle"]["sha256"]) == 64
    assert prov["presets"]["filament"] == {"name": "Test PLA", "chain": ["*common*", "*PLA*", "Test PLA"]}
    json.dumps(prov)


# --- audit ---------------------------------------------------------------------------------------------------

def test_a_base_built_from_the_presets_audits_clean(bundle):
    base = presets.build(bundle, DEFAULTS, NAMES)
    leaks, counts = presets.audit(base.settings, bundle, DEFAULTS, NAMES)
    assert leaks == [] and counts["checked"] > 0


def test_a_donor_filament_keys_are_reported_with_where_each_expectation_came_from(bundle):
    """The incident: the donor was another material's configuration with the profile laid over it."""
    donor = dict(presets.build(bundle, DEFAULTS, NAMES).settings)
    donor["filament_abrasive"] = "1"
    donor["full_fan_speed_layer"] = "0"
    leaks, _ = presets.audit(donor, bundle, DEFAULTS, NAMES)
    by_key = {x.key: x for x in leaks}
    assert set(by_key) == {"filament_abrasive", "full_fan_speed_layer"}
    fan = by_key["full_fan_speed_layer"]
    assert (fan.found, fan.expected, fan.kind) == ("0", "4", "filament")
    assert "'*PLA*'" in fan.expected_from and "Test PLA" in fan.expected_from
    assert by_key["filament_abrasive"].expected_from == "filament preset 'Test PLA' (from '*common*')"


def test_a_key_no_preset_sets_is_judged_against_the_slicer_default(bundle):
    donor = dict(presets.build(bundle, DEFAULTS, NAMES).settings)
    donor["filament_retract_length"] = "1.4"                       # a nullable override: nil unless a preset says
    leaks, _ = presets.audit(donor, bundle, DEFAULTS, NAMES)
    # no section of this bundle owns it, so it is counted as unowned rather than judged
    assert [x.key for x in leaks] == [] and presets.audit(donor, bundle, DEFAULTS, NAMES)[1]["unowned"] >= 1


def test_a_nullable_override_a_preset_does_own_expects_nil_when_unset(bundle, tmp_path):
    path = tmp_path / "Own.ini"
    path.write_text(BUNDLE.replace("filament_type = PLA\n", "filament_type = PLA\n", 1)
                    + "\n[filament:Other]\ninherits = *common*\nfilament_retract_length = 0.4\n")
    own = presets.Bundle.load(path)
    donor = dict(presets.build(own, DEFAULTS, NAMES).settings)
    donor["filament_retract_length"] = "0.4"
    leaks, _ = presets.audit(donor, own, DEFAULTS, NAMES)
    assert [(x.key, x.expected) for x in leaks] == [("filament_retract_length", "nil")]


def test_a_value_the_slicer_writes_differently_is_not_a_leak(bundle):
    donor = dict(presets.build(bundle, DEFAULTS, NAMES).settings)
    donor["layer_height"], donor["retract_before_wipe"] = "0.20", "70"
    assert presets.audit(donor, bundle, DEFAULTS, NAMES, PERCENT)[0] == []
    donor["layer_height"] = "0.25"
    assert [x.key for x in presets.audit(donor, bundle, DEFAULTS, NAMES, PERCENT)[0]] == ["layer_height"]


def test_the_counts_say_what_was_absent_and_what_nobody_owns(bundle):
    donor = dict(presets.build(bundle, DEFAULTS, NAMES).settings)
    del donor["perimeters"]
    donor["something_else"] = "1"
    _, counts = presets.audit(donor, bundle, DEFAULTS, NAMES)
    assert [a.key for a in counts["absent"]] == ["perimeters"] and counts["unowned"] >= 1


# --- finding the bundle --------------------------------------------------------------------------------------

def test_the_bundle_is_found_from_the_flag_the_variable_then_the_program(tmp_path, monkeypatch):
    prefix = tmp_path / "opt"
    (prefix / "bin").mkdir(parents=True)
    (prefix / "resources" / "profiles").mkdir(parents=True)
    (prefix / "resources" / "profiles" / "PrusaResearch.ini").write_text(BUNDLE)
    program = prefix / "bin" / "prusa-slicer"
    program.write_text("#!/bin/sh\n")
    program.chmod(0o755)
    monkeypatch.setenv(ps.SLICER_ENV, str(program))
    monkeypatch.delenv(presets.PROFILES_ENV, raising=False)
    assert presets.find_bundle(None).resolve() == (prefix / "resources" / "profiles" / "PrusaResearch.ini").resolve()
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "PrusaResearch.ini").write_text(BUNDLE)
    monkeypatch.setenv(presets.PROFILES_ENV, str(other))
    assert presets.find_bundle(None) == other / "PrusaResearch.ini"
    explicit = tmp_path / "mine.ini"
    explicit.write_text(BUNDLE)
    assert presets.find_bundle(str(explicit)) == explicit


def test_no_bundle_anywhere_says_where_it_looked_and_what_to_pass(tmp_path, monkeypatch):
    monkeypatch.delenv(presets.PROFILES_ENV, raising=False)
    with pytest.raises(TargetError, match=r"no vendor bundle found.*--bundle PATH"):
        presets.find_bundle(str(tmp_path / "nowhere"))


# --- the commands --------------------------------------------------------------------------------------------

def test_base_config_writes_the_ini_and_its_provenance_beside_it(files, tmp_path, capsys):
    bundle_path, defaults = files
    out = tmp_path / "base.ini"
    rc, stdout, err = run_cli(capsys, "base-config", *FLAGS, "--bundle", bundle_path, "--defaults", defaults, "-o", out)
    assert rc == 0, err
    written = pconfig.parse_ini(out.read_text())
    assert written["temperature"] == "215" and written["bed_shape"] == "0x0,100x0,100x100,0x100"
    prov = json.loads((tmp_path / "base.provenance.json").read_text())
    assert prov["keys"]["temperature"]["preset"] == "Test PLA"
    assert "chain: Test One 0.4 <- *common*" in stdout


def test_audit_exits_one_on_the_donor_leak_and_names_both_keys(files, tmp_path, capsys):
    bundle_path, defaults = files
    out = tmp_path / "base.ini"
    run_cli(capsys, "base-config", *FLAGS, "--bundle", bundle_path, "--defaults", defaults, "-o", out)
    donor = tmp_path / "donor.ini"
    donor.write_text(out.read_text().replace("filament_abrasive = 0", "filament_abrasive = 1")
                     .replace("full_fan_speed_layer = 4", "full_fan_speed_layer = 0"))
    rc, stdout, _ = run_cli(capsys, "base-audit", donor, *FLAGS, "--bundle", bundle_path, "--defaults", defaults)
    assert rc == 1
    assert "leak: filament_abrasive = '1' in the file; expected '0'" in stdout
    assert "leak: full_fan_speed_layer = '0' in the file; expected '4'" in stdout
    assert "2 leak(s)" in stdout
    clean = run_cli(capsys, "base-audit", out, *FLAGS, "--bundle", bundle_path, "--defaults", defaults)
    assert clean[0] == 0 and "0 leak(s)" in clean[1]


def test_audit_json_lists_each_leak_as_a_record(files, tmp_path, capsys):
    bundle_path, defaults = files
    out = tmp_path / "base.ini"
    run_cli(capsys, "base-config", *FLAGS, "--bundle", bundle_path, "--defaults", defaults, "-o", out)
    out.write_text(out.read_text().replace("filament_abrasive = 0", "filament_abrasive = 1"))
    rc, stdout, _ = run_cli(capsys, "base-audit", out, *FLAGS, "--bundle", bundle_path, "--defaults", defaults, "--json")
    leak = json.loads(stdout)["leaks"][0]
    assert rc == 1 and leak["key"] == "filament_abrasive" and leak["owner"] == "filament"
    assert leak["expected_from"] == "filament preset 'Test PLA' (from '*common*')"


def test_an_unknown_preset_and_a_target_without_presets_are_refused_with_exit_two(files, tmp_path, capsys):
    bundle_path, defaults = files
    out = tmp_path / "base.ini"
    rc, _, err = run_cli(capsys, "base-config", "--printer", "Test One 0.4", "--print", "0.20mm DRAFT", "--filament",
                         "Nope", "--bundle", bundle_path, "--defaults", defaults, "-o", out)
    assert rc == 2 and "no filament preset 'Nope'" in err and not out.exists()
    rc, _, err = run_cli(capsys, "base-config", *FLAGS, "--target", "generic", "--bundle", bundle_path,
                         "--defaults", defaults, "-o", out)
    assert rc == 2 and "only prusaslicer" in err


# --- PrusaSlicer itself --------------------------------------------------------------------------------------

def _real():
    program = ps.slicer_program()
    if not program:
        pytest.skip("PrusaSlicer is not installed")
    try:
        bundle = presets.find_bundle(None)
    except TargetError:
        pytest.skip("the slicer's vendor bundle is not beside it")
    return program, presets.Bundle.load(bundle)


REAL = {"printer": "Original Prusa MK4S 0.4 nozzle", "print": "0.20mm SPEED @MK4S 0.4", "filament": "Generic PLA @MK4S"}


def test_prusaslicer_resolves_the_print_and_filament_presets_to_the_same_values(tmp_path):
    """Independence: the slicer's own resolution of the named presets against this module's. Its command line
    applies the print and filament presets and not the printer's, so those two layers are compared key by key; the
    printer layer is held by the next test."""
    program, bundle = _real()
    defaults = presets.slicer_defaults(program)
    ref = presets.slicer_resolve(program, bundle.path, REAL)
    percent = presets.percent_keys(program)
    base = presets.build(bundle, defaults, REAL, percent)
    skip = set(presets.ID_KEYS.values()) | presets.DERIVED_KEYS
    owned = {k for t in ("print", "filament") for k in bundle.owned_keys(t)} - skip
    judged = [k for k in sorted(owned) if k in base.settings]
    disagree = [(k, base.settings[k], ref.get(k)) for k in judged
                if presets.canonical(base.settings[k], k in percent) != presets.canonical(ref.get(k, ""), k in percent)]
    assert len(judged) > 150 and disagree == []


def test_a_base_built_here_survives_a_real_slice_and_audits_clean(tmp_path, capsys):
    program, bundle = _real()
    out = tmp_path / "base.ini"
    flags = ["--printer", REAL["printer"], "--print", REAL["print"], "--filament", REAL["filament"]]
    rc, _, err = run_cli(capsys, "base-config", *flags, "-o", out)
    assert rc == 0, err
    written = pconfig.parse_ini(out.read_text())
    for key in ("min_fan_speed", "max_fan_speed", "bridge_fan_speed", "overhang_fan_speed_0", "overhang_fan_speed_3"):
        assert "%" not in written[key], (key, written[key])           # the slicer writes these bare
    import subprocess
    stl = tmp_path / "cube.stl"
    stl.write_text(presets.cube_stl(20))                           # a 20 mm cube: enough to slice
    gcode = tmp_path / "bar.gcode"
    subprocess.run([program, "--threads", "1", "--load", str(out), "--export-gcode", "-o", str(gcode), str(stl)],
                   check=True, capture_output=True, timeout=300)
    for sliced in (out, gcode):
        rc, stdout, _ = run_cli(capsys, "base-audit", sliced, *flags)
        assert rc == 0 and "0 leak(s)" in stdout, stdout


def test_a_donor_with_two_filament_keys_of_another_material_is_caught_on_the_real_bundle(tmp_path, capsys):
    _real()
    out = tmp_path / "base.ini"
    flags = ["--printer", REAL["printer"], "--print", REAL["print"], "--filament", REAL["filament"]]
    run_cli(capsys, "base-config", *flags, "-o", out)
    import re
    text = out.read_text().replace("filament_abrasive = 0", "filament_abrasive = 1")
    text = re.sub(r"full_fan_speed_layer = (\d+)", lambda m: f"full_fan_speed_layer = {int(m.group(1)) + 7}", text)
    out.write_text(text)
    rc, stdout, _ = run_cli(capsys, "base-audit", out, *flags)
    assert rc == 1 and "filament_abrasive" in stdout and "full_fan_speed_layer" in stdout


def test_the_golden_pair_slice_agrees_with_the_printer_layer(tmp_path):
    """A real slice by PrusaSlicer (tests/data/golden_pair) of an Original Prusa MK4 Input Shaper 0.4 nozzle
    configuration: every printer-owned key of it matches the printer preset resolved here, save the binary G-code
    flag the slice was told on its command line. This is the independent check of the printer layer."""
    import gzip
    _, bundle = _real()
    gcode = tmp_path / "peg.gcode"
    gcode.write_bytes(gzip.decompress((Path(__file__).parent / "data" / "golden_pair" / "peg.gcode.gz").read_bytes()))
    defaults = presets.slicer_defaults(ps.slicer_program())
    names = {"printer": "Original Prusa MK4 Input Shaper 0.4 nozzle", "print": "0.20mm STRUCTURAL @MK4IS 0.4",
             "filament": "Prusament PLA @PGIS"}
    leaks, counts = presets.audit(pconfig.load(gcode), bundle, defaults, names, presets.percent_keys(ps.slicer_program()))
    assert counts["checked"] > 250
    assert [x.key for x in leaks if x.kind == "printer"] == ["binary_gcode"]
    assert {"filament_abrasive", "temperature"} <= {x.key for x in leaks}      # the donor was ASA: the audit sees it


# --- the result does not depend on the slicer being installed ---------------------------------------------------

def test_the_audit_gives_the_same_two_leaks_with_no_slicer_on_the_path(files, tmp_path, capsys, monkeypatch):
    """CI has no PrusaSlicer: the percentage-only settings come from the list shipped with the package, so a
    format-only difference (70% against 70) is not a leak there either."""
    bundle_path, defaults = files
    monkeypatch.setattr(ps, "slicer_program", lambda: None)
    monkeypatch.delenv(ps.SLICER_ENV, raising=False)
    out = tmp_path / "base.ini"
    run_cli(capsys, "base-config", *FLAGS, "--bundle", bundle_path, "--defaults", defaults, "-o", out)
    donor = tmp_path / "donor.ini"
    donor.write_text(out.read_text().replace("filament_abrasive = 0", "filament_abrasive = 1")
                     .replace("retract_before_wipe = 70", "retract_before_wipe = 70%"))
    rc, stdout, _ = run_cli(capsys, "base-audit", donor, *FLAGS, "--bundle", bundle_path, "--defaults", defaults)
    assert rc == 1 and "1 leak(s)" in stdout and "retract_before_wipe" not in stdout
    rc, stdout, _ = run_cli(capsys, "base-audit", "tests/data/base_config/donor.ini", *FLAGS, "--bundle", bundle_path,
                            "--defaults", defaults)
    assert rc == 1 and "2 leak(s)" in stdout


def test_the_shipped_percentage_list_names_its_slicer_and_the_provenance_says_which_list_was_used(files, tmp_path,
                                                                                               capsys, monkeypatch):
    shipped = presets.shipped_percent_keys()
    assert shipped["version"].startswith("2.") and "retract_before_wipe" in shipped["keys"]
    bundle_path, defaults = files
    monkeypatch.setattr(ps, "slicer_program", lambda: None)
    out = tmp_path / "base.ini"
    run_cli(capsys, "base-config", *FLAGS, "--bundle", bundle_path, "--defaults", defaults, "-o", out)
    prov = json.loads((tmp_path / "base.provenance.json").read_text())
    assert prov["percent_keys"] == {"source": "shipped", "slicer_version": shipped["version"], "count": len(shipped["keys"])}
    assert pconfig.parse_ini(out.read_text())["retract_before_wipe"] == "70"


def test_a_live_slicers_list_is_used_and_named_when_there_is_one(files, tmp_path, capsys, monkeypatch):
    bundle_path, defaults = files
    monkeypatch.setattr(ps, "slicer_program", lambda: "/nonexistent/prusa-slicer")
    monkeypatch.setattr(presets, "slicer_version", lambda program: "9.9.9")
    monkeypatch.setattr(presets, "percent_keys", lambda program: frozenset({"retract_before_wipe", "layer_height"}))
    out = tmp_path / "base.ini"
    run_cli(capsys, "base-config", *FLAGS, "--bundle", bundle_path, "--defaults", defaults, "-o", out)
    prov = json.loads((tmp_path / "base.provenance.json").read_text())
    assert prov["percent_keys"] == {"source": "slicer", "slicer_version": "9.9.9", "count": 2}


def test_the_shipped_list_equals_the_installed_slicers_when_the_versions_match():
    program, _ = _real()
    shipped = presets.shipped_percent_keys()
    if not presets.slicer_version(program).startswith(shipped["version"].split("+")[0]):
        pytest.skip("another PrusaSlicer version than the one the list was captured from")
    assert presets.percent_keys(program) == frozenset(shipped["keys"])
    assert presets.setting_choices(program) == presets.shipped_setting_choices()["choices"]


def test_the_slicers_help_is_read_across_its_line_breaks(tmp_path):
    program = tmp_path / "slicer"
    program.write_text("""#!/bin/sh
cat <<'END'
Infill options:
 --bottom-fill-pattern, --solid-fill-pattern
                     The lowest layers (all of them). (rectilinear,
                     monotonic; default: monotonic)
 --purge-share N     A share of the usual volume. (%,
                     default: 100%)
 --filament-type     Any name. (PLA, PET; default: PLA)
 --speed N           Speed. (mm/s, default: 60)
Other (one, two; default: one)
END
""", encoding="utf-8")
    program.chmod(0o755)
    assert presets.setting_choices(str(program)) == {"bottom_fill_pattern": ["rectilinear", "monotonic"]}
    assert presets.percent_keys(str(program)) == {"purge_share"}


# --- review round: absent keys, values as the slicer writes them, the sidecar name ------------------------------

def test_a_file_lacking_the_preset_keys_is_not_clean_and_lists_the_absent_keys(files, tmp_path, capsys):
    bundle_path, defaults = files
    thin = tmp_path / "thin.ini"
    thin.write_text("layer_height = 0.2\n")
    rc, stdout, _ = run_cli(capsys, "base-audit", thin, *FLAGS, "--bundle", bundle_path, "--defaults", defaults)
    assert rc == 1
    assert "absent: bed_shape (expected '0x0,100x0,100x100,0x100'" in stdout
    assert "absent: layer_height" not in stdout and "0 leak(s)" in stdout and "absent" in stdout.splitlines()[-1]
    rc, stdout, _ = run_cli(capsys, "base-audit", thin, *FLAGS, "--bundle", bundle_path, "--defaults", defaults, "--json")
    record = json.loads(stdout)
    assert rc == 1 and record["leaks"] == [] and "bed_shape" in {a["key"] for a in record["absent"]}
    assert record["absent"][0]["expected_from"]


def test_a_built_base_writes_values_as_the_slicer_does_never_adding_a_percent_sign(bundle):
    defaults = dict(DEFAULTS, max_fan_speed="0")
    text = BUNDLE.replace("full_fan_speed_layer = 4\n", "full_fan_speed_layer = 4\nmax_fan_speed = 100\n")
    path = bundle.path.with_name("Fan.ini")
    path.write_text(text)
    base = presets.build(presets.Bundle.load(path), defaults, NAMES, frozenset({"max_fan_speed", "retract_before_wipe"}))
    assert base.settings["max_fan_speed"] == "100"
    assert base.settings["retract_before_wipe"] == "70"
    donor = dict(base.settings, max_fan_speed="100%")                    # compared as the slicer reads them
    assert presets.audit(donor, presets.Bundle.load(path), defaults, NAMES,
                         frozenset({"max_fan_speed", "retract_before_wipe"}))[0] == []


def test_the_sidecar_keeps_the_whole_stem_of_a_name_with_dots(files, tmp_path, capsys):
    bundle_path, defaults = files
    out = tmp_path / "0.20mm.ini"
    rc, stdout, _ = run_cli(capsys, "base-config", *FLAGS, "--bundle", bundle_path, "--defaults", defaults, "-o", out)
    assert rc == 0 and (tmp_path / "0.20mm.provenance.json").is_file() and not (tmp_path / "0.provenance.json").exists()
    assert "and 0.20mm.provenance.json" in stdout
    plain = tmp_path / "base"                                            # no .ini: the name and the suffix
    run_cli(capsys, "base-config", *FLAGS, "--bundle", bundle_path, "--defaults", defaults, "-o", plain)
    assert (tmp_path / "base.provenance.json").is_file()
