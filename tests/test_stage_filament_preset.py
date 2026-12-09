"""stage compares a base configuration's filament section with the filament preset it names
(stagecheck.filament_preset_drift): advisory only, keys the preset's own inherits chain sets."""

from pathlib import Path

from maceff_agentcad import stagecheck
from maceff_agentcad.targets import prusaslicer_presets as presets

DATA = Path(__file__).parent / "data" / "base_config"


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
