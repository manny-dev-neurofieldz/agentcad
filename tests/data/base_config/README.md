# Synthetic base-config fixtures

`TestVendor.ini` is a small invented vendor bundle (one printer, one print and two filament presets, with abstract
templates and an inheritance chain that overrides in order) and `defaults.ini` the default configuration that goes
with it. `donor.ini` is the base built from them with `Test PLA`, then changed in the two filament keys the real
incident leaked: `filament_abrasive` and `full_fan_speed_layer`. The `base-config` and `base-audit` recipes in the
PrusaSlicer policy run on these; nothing here is a real printer.
