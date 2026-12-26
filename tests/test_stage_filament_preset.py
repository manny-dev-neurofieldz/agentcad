"""stage compares a base configuration's filament section with the filament preset it names
(stagecheck.filament_preset_drift): advisory only, keys the preset's own inherits chain sets."""

import json
import os
from pathlib import Path

from maceff_agentcad import stagecheck
from maceff_agentcad.targets import prusaslicer_presets as presets
from tests.test_prusaslicer_target import base  # noqa: F401

import pytest

DATA = Path(__file__).parent / "data" / "base_config"


@pytest.fixture(autouse=True)
def _own_cache(tmp_path, monkeypatch):
    """The per-version defaults cache goes to a test folder, never the user's own."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg-cache"))


def bundle():
    return presets.Bundle.load(DATA / "TestVendor.ini")


def base_for(name="Test PLA", **override):
    """The filament part of a base built from ``name``: the chain's values as base-config writes them."""
    values, _, _ = bundle().resolve("filament", name)
    settings = dict(values)
    settings["filament_settings_id"] = f'"{name}"'
    settings["layer_height"] = "0.2"                     # a print key: never judged here
    settings.update(override)
    return settings


def test_a_base_that_matches_its_named_filament_is_silent():
    warnings, notes = stagecheck.filament_preset_drift(base_for(), bundle())
    assert warnings == [] and notes == []


def test_a_changed_filament_key_is_named_with_both_values_and_where_the_preset_got_it():
    warnings, notes = stagecheck.filament_preset_drift(base_for(temperature="240", filament_abrasive="1"), bundle())
    assert len(warnings) == 1, warnings
    w = warnings[0]
    assert "'Test PLA'" in w and "2 key(s)" in w
    assert "temperature = 240" in w and "215" in w and "Test PLA" in w
    assert "filament_abrasive = 1" in w and "*common*" in w
    assert "may have been edited" in w and "Fix:" in w


def test_values_compare_as_the_slicer_writes_them():
    warnings, _ = stagecheck.filament_preset_drift(base_for(temperature="215.0"), bundle())
    assert warnings == []


def test_a_key_the_base_lacks_is_not_judged_here():
    settings = base_for()
    del settings["full_fan_speed_layer"]
    assert stagecheck.filament_preset_drift(settings, bundle()) == ([], [])


def test_no_named_filament_or_an_unknown_one_is_a_note_not_a_warning():
    settings = base_for()
    del settings["filament_settings_id"]
    warnings, notes = stagecheck.filament_preset_drift(settings, bundle())
    assert warnings == [] and len(notes) == 1 and "names no filament preset" in notes[0]
    warnings, notes = stagecheck.filament_preset_drift(base_for(filament_settings_id='"Mystery PLA"'), bundle())
    assert warnings == [] and len(notes) == 1 and "Mystery PLA" in notes[0] and "TestVendor.ini" in notes[0]


def test_one_filament_per_extruder_is_a_note():
    settings = base_for(filament_settings_id='"Test PLA";"Test CF"')
    warnings, notes = stagecheck.filament_preset_drift(settings, bundle())
    assert warnings == [] and len(notes) == 1 and "more than one filament" in notes[0]


def test_a_long_list_of_changes_is_shortened():
    many = {f"temperature": "1", "filament_type": "X", "filament_vendor": "Y", "filament_abrasive": "1",
            "full_fan_speed_layer": "9"}
    warnings, _ = stagecheck.filament_preset_drift(base_for(**many), bundle())
    assert "5 key(s)" in warnings[0] and "and 2 more" in warnings[0]


def test_a_key_the_preset_leaves_to_the_slicer_default_is_judged_against_that_default():
    # Test CF's chain never sets filament_vendor (only Test PLA does): its value is the slicer's default.
    defaults = {"filament_vendor": "(Unknown)"}
    warnings, _ = stagecheck.filament_preset_drift(base_for("Test CF", filament_vendor="Maker"), bundle(),
                                                   defaults=defaults)
    assert len(warnings) == 1 and "filament_vendor = Maker" in warnings[0] and "the slicer default" in warnings[0]
    assert stagecheck.filament_preset_drift(base_for("Test CF", filament_vendor="(Unknown)"), bundle(),
                                            defaults=defaults) == ([], [])


def test_without_the_slicer_defaults_a_default_key_is_left_unjudged_and_said():
    warnings, notes = stagecheck.filament_preset_drift(base_for("Test CF", filament_vendor="Maker"), bundle())
    assert warnings == [] and len(notes) == 1 and "1 filament key(s)" in notes[0] and "not judged" in notes[0]


def test_keys_the_slicer_was_seeded_with_to_find_its_defaults_are_not_judged_against_them():
    defaults = {"temperature": "200", "layer_height": "0.2"}
    settings = base_for("Test CF")
    settings["temperature"] = "250"
    assert stagecheck.filament_preset_drift(settings, bundle(), defaults=defaults) == ([], [])


def test_the_same_filament_on_every_extruder_compares_each_value():
    same = base_for(filament_settings_id='"Test PLA";"Test PLA"', temperature="215,215")
    assert stagecheck.filament_preset_drift(same, bundle()) == ([], [])
    one_off = base_for(filament_settings_id='"Test PLA";"Test PLA"', temperature="215,240")
    warnings, _ = stagecheck.filament_preset_drift(one_off, bundle())
    assert len(warnings) == 1 and "temperature = 215,240" in warnings[0]


def test_stage_names_a_drifted_filament_through_the_command(tmp_path, monkeypatch, capsys, base):
    from tests.test_stage_warnings import stage, tilted_plate
    monkeypatch.setenv(presets.PROFILES_ENV, str(DATA / "TestVendor.ini"))
    monkeypatch.setattr("maceff_agentcad.targets.prusaslicer.slicer_program", lambda: None)
    text = Path(base).read_text() + '\nfilament_settings_id = "Test PLA"\ntemperature = 240\n'
    Path(base).write_text(text)
    project = tilted_plate(tmp_path, monkeypatch, capsys, [("arm", 0, None)])
    rc, out, err = stage(capsys, project, base, tmp_path / "s")
    assert rc == 0, err
    assert "filament settings differ" in out and "temperature = 240" in out and "Test PLA" in out


def test_the_default_base_of_the_user_file_is_compared_too(tmp_path, monkeypatch, capsys, base):
    from maceff_agentcad.printers import user_config_dir
    from tests.gcode_fixtures import run_cli
    from tests.test_stage_warnings import tilted_plate
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv(presets.PROFILES_ENV, str(DATA / "TestVendor.ini"))
    monkeypatch.setattr("maceff_agentcad.targets.prusaslicer.slicer_program", lambda: None)
    Path(base).write_text(Path(base).read_text() + '\nfilament_settings_id = "Test PLA"\ntemperature = 240\n')
    user_config_dir().mkdir(parents=True)
    (user_config_dir() / "targets.toml").write_text(f'[prusaslicer]\nbase_config = "{base}"\n')
    project = tilted_plate(tmp_path, monkeypatch, capsys, [("arm", 0, None)])
    rc, out, err = run_cli(capsys, "stage", project, "--target", "prusaslicer", "-o", tmp_path / "s")
    assert rc == 0, err
    assert "filament settings differ" in out and "temperature = 240" in out


def test_no_bundle_and_no_slicer_is_quiet(tmp_path, monkeypatch, capsys, base):
    from tests.test_stage_warnings import stage, tilted_plate
    monkeypatch.delenv(presets.PROFILES_ENV, raising=False)
    monkeypatch.setattr("maceff_agentcad.targets.prusaslicer.slicer_program", lambda: None)
    Path(base).write_text(Path(base).read_text() + '\nfilament_settings_id = "Test PLA"\n')
    project = tilted_plate(tmp_path, monkeypatch, capsys, [("arm", 0, None)])
    rc, out, err = stage(capsys, project, base, tmp_path / "s")
    assert rc == 0, err
    assert "--bundle" not in out + err and "filament settings" not in out + err


def test_a_semicolon_list_of_the_same_filament_compares_each_value():
    same = base_for(filament_settings_id='"Test PLA";"Test PLA"', filament_type="PLA;PLA")
    assert stagecheck.filament_preset_drift(same, bundle()) == ([], [])


def _staged(tmp_path, monkeypatch, capsys, base, extra):
    from tests.test_stage_warnings import stage, tilted_plate
    monkeypatch.setenv(presets.PROFILES_ENV, str(DATA / "TestVendor.ini"))
    Path(base).write_text(Path(base).read_text() + extra)
    project = tilted_plate(tmp_path, monkeypatch, capsys, [("arm", 0, None)])
    return stage(capsys, project, base, tmp_path / "s")


def test_with_no_slicer_the_shipped_defaults_judge_what_the_preset_leaves_unset(tmp_path, monkeypatch, capsys, base):
    monkeypatch.setattr("maceff_agentcad.targets.prusaslicer.slicer_program", lambda: None)
    shipped = presets.shipped_filament_defaults()
    assert shipped["defaults"]["filament_vendor"] == "(Unknown)"
    rc, out, err = _staged(tmp_path, monkeypatch, capsys, base,
                           '\nfilament_settings_id = "Test CF"\nfilament_vendor = Maker\n')
    assert rc == 0, err
    assert "filament_vendor = Maker" in out and f"PrusaSlicer {shipped['version']} default shipped" in out, out


def test_a_slicer_of_the_shipped_version_is_not_asked_and_another_version_is(tmp_path, monkeypatch, capsys, base):
    shipped = presets.shipped_filament_defaults()
    monkeypatch.setattr("maceff_agentcad.targets.prusaslicer.slicer_program", lambda: "/fake/prusa-slicer")
    monkeypatch.setattr(presets, "slicer_version", lambda program: shipped["version"])

    def no_slice(program):
        raise AssertionError("the shipped defaults serve this version: no cube slice")
    monkeypatch.setattr(presets, "slicer_defaults", no_slice)
    rc, out, err = _staged(tmp_path, monkeypatch, capsys, base,
                           '\nfilament_settings_id = "Test CF"\nfilament_vendor = Maker\n')
    assert rc == 0, err
    assert "shipped" in out

    asked = []
    monkeypatch.setattr(presets, "slicer_version", lambda program: "9.9.9")
    monkeypatch.setattr(presets, "slicer_defaults", lambda program: asked.append(program) or {"filament_vendor": "Other"})
    rc, out, err = _staged(tmp_path / "again", monkeypatch, capsys, base, "")
    assert rc == 0, err
    assert asked == ["/fake/prusa-slicer"] and "the PrusaSlicer 9.9.9 default" in out and "Other" in out


def test_quoted_gcode_for_the_same_filament_on_every_extruder_is_compared_whole():
    # PrusaSlicer writes a string setting per extruder as quoted strings joined by ;, and G-code comments start
    # with ; themselves: splitting at every , or ; would compare fragments and warn.
    want = '"; Filament gcode\\nM900 K0.05 ; LA, PLA\\n"'
    b = bundle()
    b.sections[("filament", "Test PLA")]["start_filament_gcode"] = want
    same = base_for(filament_settings_id='"Test PLA";"Test PLA"', start_filament_gcode=f"{want};{want}")
    assert stagecheck.filament_preset_drift(same, b) == ([], [])
    other = base_for(filament_settings_id='"Test PLA";"Test PLA"',
                     start_filament_gcode=f'{want};"; Filament gcode\\nM900 K0.08 ; LA, PLA\\n"')
    warnings, _ = stagecheck.filament_preset_drift(other, b)
    assert len(warnings) == 1 and "start_filament_gcode" in warnings[0]


def test_a_slicer_whose_version_number_matches_the_snapshot_is_not_asked(tmp_path, monkeypatch, capsys, base):
    shipped = presets.shipped_filament_defaults()
    number = shipped["version"].split("+")[0]
    monkeypatch.setattr("maceff_agentcad.targets.prusaslicer.slicer_program", lambda: "/fake/prusa-slicer")
    monkeypatch.setattr(presets, "slicer_version", lambda program: number + "+linux-x64-GTK3")

    def no_slice(program):
        raise AssertionError("same version number: the shipped defaults serve it")
    monkeypatch.setattr(presets, "slicer_defaults", no_slice)
    rc, out, err = _staged(tmp_path, monkeypatch, capsys, base,
                           '\nfilament_settings_id = "Test CF"\nfilament_vendor = Maker\n')
    assert rc == 0, err
    assert "warning check failed" not in err, err          # the advisory step swallows errors: look for it
    assert "default shipped with maceff-agentcad" in out, out


def test_another_version_is_sliced_once_and_its_defaults_are_cached(tmp_path, monkeypatch, capsys, base):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setattr("maceff_agentcad.targets.prusaslicer.slicer_program", lambda: "/fake/prusa-slicer")
    monkeypatch.setattr(presets, "slicer_version", lambda program: "9.9.9")
    asked = []
    monkeypatch.setattr(presets, "slicer_defaults", lambda program: asked.append(1) or {"filament_vendor": "Other"})
    for run in ("a", "b"):
        rc, out, err = _staged(tmp_path / run, monkeypatch, capsys, base,
                               '\nfilament_settings_id = "Test CF"\nfilament_vendor = Maker\n' if run == "a" else "")
        assert rc == 0, err
        assert "the PrusaSlicer 9.9.9 default" in out
    assert asked == [1], "the second stage reads the cached defaults"


def _cache_file(tmp_path, version="9.9.9"):
    return tmp_path / "xdg-cache" / "maceff_agentcad" / f"prusaslicer_defaults_{version}.json"


@pytest.mark.parametrize("content", ["[]", "{}", '{"temperature": 5}', '{"a": ["b"]}', "null", "{"])
def test_a_cache_of_the_wrong_shape_is_sliced_again_and_replaced(tmp_path, monkeypatch, content):
    path = _cache_file(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(content)
    monkeypatch.setattr(presets, "slicer_defaults", lambda program: {"filament_vendor": "Other"})
    assert presets.cached_slicer_defaults("/fake", "9.9.9") == {"filament_vendor": "Other"}
    assert json.loads(path.read_text()) == {"filament_vendor": "Other"}


def test_the_cache_is_written_under_a_temporary_name_and_renamed(tmp_path, monkeypatch):
    monkeypatch.setattr(presets, "slicer_defaults", lambda program: {"filament_vendor": "Other"})
    renamed = []
    real = os.replace
    monkeypatch.setattr(os, "replace", lambda a, b: renamed.append((Path(a), Path(b))) or real(a, b))
    presets.cached_slicer_defaults("/fake", "9.9.9")
    assert len(renamed) == 1 and renamed[0][1] == _cache_file(tmp_path)
    assert renamed[0][0].parent == renamed[0][1].parent and renamed[0][0] != renamed[0][1]
    assert [p.name for p in renamed[0][1].parent.iterdir()] == [renamed[0][1].name]


def test_a_prerelease_version_keeps_its_suffix_and_only_the_build_is_stripped():
    assert presets.version_number("2.9.6-alpha1") == "2.9.6-alpha1"
    assert presets.version_number("2.9.6-rc1+linux-x64") == "2.9.6-rc1"
    assert presets.version_number("2.9.6+UNKNOWN") == "2.9.6"
    assert presets.version_number(" 2.10.0 ") == "2.10.0"
