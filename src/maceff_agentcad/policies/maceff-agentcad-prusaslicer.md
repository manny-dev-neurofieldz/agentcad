# PrusaSlicer Target: A Project File from a Complete Configuration

**Type**: Capability Policy (print readiness)
**Scope**: Any agent or person staging a part for PrusaSlicer, or reading what PrusaSlicer wrote
**Status**: ACTIVE
**Commands**: maceff_agentcad base-config, maceff_agentcad base-audit

## Purpose

PrusaSlicer slices from a complete configuration, and a part staged for it should arrive as a project that already carries the settings the designer stated, the pose the part prints in, and nothing the designer did not mean. The `prusaslicer` output target (`maceff-agentcad-targets`) writes that project as a 3MF from a base configuration the user supplies, layers the print intent and the native settings over it, and refuses what it cannot write truthfully. This policy says where the base configuration comes from, how the layers combine, what the project holds, what is never written, and how the bed is checked.

## Reaching for It

- Staging for PrusaSlicer, slicing headless, or reading its output: this practice, with `maceff_agentcad stage --target prusaslicer` and `maceff_agentcad gcode`.
- Another slicer: the neutral `generic` target (`maceff-agentcad-targets`).
- What the target maps from `[print]` and what it takes from the base configuration: section 2 below.
- A base configuration made from named presets instead of a donor file, and the check of one for keys the presets do not give: `maceff_agentcad base-config` and `maceff_agentcad base-audit` (section 1.2).

## CEP Navigation Guide

**1 The Base Configuration**
- What is the base configuration, and why does maceff-agentcad not ship one?
- Which files can supply it, and how is it passed to the target?
- What makes the target refuse a configuration?

**1.1 The Default**
- How is a default base configuration set, and where must it not be kept?

**1.2 A Base from Named Presets**
- How is a base configuration derived from a printer, a print and a filament preset, and where does the slicer's default come in?
- What does the provenance file say, and what does the audit call a leak?
- Where does the command look for the vendor bundle, and what does it not evaluate?

**2 The Settings a Project Carries**
- In what order are the settings layered?

**2.1 The Mapping**
- Which neutral intent keys have a PrusaSlicer setting, and in what form is each written?
- Which keys are reported as not mapped, and why?

**2.2 Overrides and Refusals**
- What happens when a native setting disagrees with the intent?
- When is a key refused by name?
- When is a value refused because the slicer has no such choice?
- What does a range in a native table do?

**2.3 What Is Never Written**
- Which settings never reach a project?

**3 The Project File**
- What does the 3MF hold, and in what order?
- How is a part's place stored?
- What is written for an object, and what is not built?

**4 The Bed**
- What is checked before a file is written, and against which bed?

**5 Reading**
- What does the target read, and which command checks a project?
- How does the target slice a project, and how is the output named?

**6 Recipes**
- How is a part staged from a configuration PrusaSlicer wrote, and its project read back?

**7 Constraints to Probe**
- Which of PrusaSlicer's limits are found by a command first?

**8 Integration with Other Policies**
- Which policies govern the pieces around this target?

**9 Anti-Patterns**
- Which uses of this target mislead?

**10 Evolution and Feedback**
- How does this policy change?

=== CEP_NAV_BOUNDARY ===

## 1 The Base Configuration

A PrusaSlicer project is only as right as the configuration under it: the printer's bed and start G-code, the filament's temperatures, the print profile's hundreds of values. maceff-agentcad does not ship one, because any copy would be somebody's printer. The user supplies the configuration the project starts from, and every setting the project carries is that configuration, changed only where the intent or a native table says so.

It is read from any one of these, told apart by the file's first bytes and not its name:

- an exported `.ini` (PrusaSlicer, File, Export, Export Config): `key = value` lines;
- a project 3MF saved from PrusaSlicer, or one this target wrote: its `Metadata/Slic3r_PE.config`;
- a sliced `.gcode` (the configuration block at its end) or `.bgcode` (its slicer metadata).

`maceff_agentcad stage PROJECT --target prusaslicer --base-config PATH` names it. A config bundle (a file of many `[section]` presets) is refused: it is not one configuration. So is a fragment: a configuration that lacks any of the settings every exported configuration carries (the printer technology, the bed and its height, the nozzle, the G-code flavor, the start and end G-code, the layer height, perimeters, infill density, the support switch, the filament and bed temperatures, the filament diameter) would be completed by PrusaSlicer with its own defaults, an empty start G-code among them, and nothing would say so. A configuration for resin printing is refused too: this target writes projects for filament printers.

### 1.1 The Default

When `--base-config` is not given, the target reads `base_config` under `[prusaslicer]` in `targets.toml` in the maceff-agentcad user config folder (`$XDG_CONFIG_HOME/maceff-agentcad`, else `~/.config/maceff-agentcad`); a relative path there is relative to that folder. A key outside a table and a base that is not there are refused with the file's name; a table that is no target's is named in a warning.

```
[prusaslicer]
base_config = "profiles/my_printer.ini"
```

The file names a path and holds no setting. The base configuration itself stays out of every project, public file and repository: an exported configuration can hold print-host credentials and local paths. With neither the flag nor the default, or with a file that cannot be read, `maceff_agentcad stage` prints one line that says how to supply one and exits with status 2.

### 1.2 A Base from Named Presets

A base made from a donor file (an export of another job, with a profile laid over it) keeps every key the profile does not set. In one real job two filament keys of the donor, `filament_abrasive` and `full_fan_speed_layer`, survived under a different material's profile, and the printer flagged the nozzle. `maceff_agentcad base-config` derives the base from the presets themselves, so each key has one named source:

1. the slicer's default configuration: PrusaSlicer slices a small cube with one empty preset of each kind in a fresh data folder, and the settings its G-code carries are every setting there is (`--save` and a slice with no preset leave out the per-preset keys, `filament_retract_length` among them);
2. the printer preset, then the print preset, then the filament preset, each resolved through its `inherits` chain in the vendor bundle (the `.ini` the slicer ships, `resources/profiles/PrusaResearch.ini`: later parents override earlier ones, the preset's own keys override all, a name in `*...*` is an abstract template) and each laying the keys of its own section type.

`--printer`, `--print` and `--filament` name the three presets exactly as the bundle does; `-o/--output FILE.ini` writes the base and `FILE.provenance.json` beside it (the whole name minus a trailing `.ini`: `0.20mm.ini` gives `0.20mm.provenance.json`): per key whether the slicer default or a preset supplied it (the preset and the ancestor in its chain that held the value), the presets' chains, the bundle's file name, version line and SHA-256, and the slicer's version. `--bundle` names the bundle file (or a folder holding `<vendor>.ini`; `--vendor` picks another vendor than `PrusaResearch`); without it the command reads the folder in `MACEFF_AGENTCAD_PRUSASLICER_PROFILES`, then `resources/profiles` beside the slicer program. `--defaults FILE` supplies the default configuration (a configuration PrusaSlicer exported) instead of asking the slicer. `--target` names the output target whose presets these are; only `prusaslicer` has any. A preset says which printers it is for, and the slicer's interface offers it only there: "Prusament PLA" is not offered for an MK4, which has "Prusament PLA @PG". Both commands read those conditions as the slicer does and warn on stderr of a print or filament preset that is not for the printer, or a filament that is not for the print preset, with the presets of the same first name that are; the provenance file and `base-audit --json` keep the same under `mismatches`. Values are written as the bundle states them (numbers trimmed: `0.30` is `0.3`); a percent sign is never added. Which settings are percentage-only comes from the option help of an installed `prusa-slicer --help-fff`, else from the list shipped with the package (captured from PrusaSlicer 2.9.6); the provenance file says which (`percent_keys`: source, slicer version, count), used only to compare (the slicer reads a bare `80` for `80%`), so the result does not depend on the slicer being installed and a format-only difference (`70%` against `70`) is never a leak.

`maceff_agentcad base-audit FILE` (an `.ini`, a project 3MF, a `.gcode` or a `.bgcode`; the same three preset flags, `--bundle`, `--vendor`, `--defaults` and `--target`) rebuilds the expectation the same way and compares it with the file, for every key some preset of the bundle owns. A leak is such a key whose value in the file differs from the expectation (compared as numbers, so `0.30` and `0.3` agree); each is listed with the value found, the value expected and where the expectation came from (the preset and ancestor, or the slicer default; for a nullable per-filament override such as `filament_retract_length` the expectation is `nil` unless a preset sets it). `--json` prints the same as records. A key some preset owns that the file does not carry at all is an absent key, its own finding: listed one per line with the value expected and its source (`absent: KEY (expected ..., from ...)`, and under `absent` with `--json`), because the slicer would fill it with its own default; a file of one setting is not a clean base. The exit status is 1 when there is a leak or an absent key, 0 when there is neither, 2 when it could not judge. The counts say how many keys were checked and how many keys no preset owns (never judged: the audit cannot tell a leak from a deliberate setting there). The `*_settings_id` names, the print-host family and `compatible_*_cummulative` (the slicer computes it) are not judged.

Two commands and not a `targets` subcommand: `targets` is a leaf command that reads no input, and each of these reads one kind of input.

## 2 The Settings a Project Carries

Three layers, each changing only what the one below it has:

1. the base configuration;
2. the neutral `[print]` intent, mapped (section 2.1);
3. the native settings, `[slice]` when PrusaSlicer is the project's default target and `[slice.prusaslicer]` over it (`maceff-agentcad-print-intent`).

### 2.1 The Mapping

| Intent key | PrusaSlicer setting | Written as |
|---|---|---|
| `layer_height` | `layer_height` | millimetres, over 0 |
| `walls` | `perimeters` | a whole number, 0 or more |
| `infill_percent` | `fill_density` | a percentage between 0 and 100, `25%` |
| `supports` | `support_material`, and with true also `support_material_auto` | `1` or `0`; the auto switch is set to `1` so that supports are generated where the model needs them, not only where an enforcer is painted |

A value that is not usable (a layer height of 0, a fractional number of walls, `supports = "yes"`) is refused naming the key. These are the only keys with a setting of their own; everything else stated in `[print]` is listed by `maceff_agentcad stage` as not mapped, with its reason:

- `material`: the filament profile in the base configuration carries the material. When the stated material differs from the base configuration's `filament_type`, `stage` says so; the project still carries the base configuration's filament, so supply a base configuration made for that filament.
- `abrasive`: the filament profile in the base configuration carries it (`filament_abrasive`). `maceff_agentcad gcode check` compares the two in the sliced file.
- `print_orientation`: orientation is the placement's job (the print pose in `[qc]` and the build item transforms), not a setting.
- `printer_profile` and `filament_profile`: they name profiles; the base configuration is the printer and the filament.
- `target` and `notes`: the first names the output target, the second is prose.
- any other key: this target has no setting for it, and none is guessed.

### 2.2 Overrides and Refusals

A native value over a mapped one wins, and the disagreement is reported naming the key and both values; the same value spelled differently (`true`, `1` and `"1"`) is one statement, not a conflict.

A mapped or native key that the base configuration does not carry is refused by name, with the nearest keys the base does carry: a mistyped key would otherwise be written as a setting nothing reads, and the project would silently not say what the designer wrote. A key that holds a credential, an address or a program to run is refused as well (section 2.3).

A string value is written the way PrusaSlicer spells it. A list of strings (`filament_notes`, `filament_settings_id`, ...) gets one item per element of a TOML list, each quoted only where the slicer quotes. A value with real line breaks (a multi-line `start_gcode` given as a TOML multi-line string) is plain text: its breaks and backslashes are escaped, its quotes and tabs stay as they are. A value on one line is written as given, so one copied from a configuration, where a break is already the two characters `\n`, is not escaped twice; there, `\\` is a backslash and any other backslash escapes the character after it (`\t` is the letter t, not a tab). A value that ends in a lone backslash is refused, as the slicer refuses it.

A switch given as a word in quotes (`support_material = "true"`) is refused, since PrusaSlicer reads every such word as 0. A bare number for `fill_density` gets its percent sign (`25` is written `25%`); a bare number over 0 and up to 1 could be a share or a percentage and is refused.

A setting that takes one of a fixed list of words (`fill_pattern`, `seam_position`, `brim_type`, ...) is refused when the word is not in the list, with the list and the nearest word: PrusaSlicer would read `fill_pattern = "Gyroid"` as `stars` and say nothing. The list comes with the package; a word that is not in it is looked up in the installed slicer, so a choice that a newer slicer added is taken. The base configuration's own value is not checked.

A native entry that states a range or a reason but no value (`temperature = { min = 270, max = 285 }`) is a check for `maceff_agentcad gcode check`, not a setting. It is not written, and the target says so. Where `[print]` states a value for the same setting, that value is written.

### 2.3 What Is Never Written

`post_process` is always written empty: it names a program that runs on the machine that slices. The print-host family (`printhost_*` and `print_host`: credentials, addresses, certificates) is never written; the target lists the names it left out of the base configuration, never the values. A native table that names one of these keys is refused.

## 3 The Project File

`<job>.3mf` holds, in this order and with fixed timestamps (the same job writes the same bytes):

- the package skeleton;
- `3D/3dmodel.model`: a core 3MF, one object per part and one build item per copy, each item's `transform` the 12 numbers of the part's model-to-bed placement in the row-vector convention of `maceff-agentcad-targets`, translation last; the version metadata marks it a PrusaSlicer project, so the placement stays the instance's transformation;
- `Metadata/Slic3r_PE.config`: the complete configuration, `; key = value` lines in key order;
- `Metadata/Slic3r_PE_model.config`: for each object its name, its instance count, its own settings and one volume over all its triangles.

`<job>.placement.json` is written beside it, as the generic target writes it (`maceff_agentcad.placement/2`, target `prusaslicer`). Copies after the first sit along the bed's x, each a part's width as posed plus a 5 mm gap.

A job may state settings for one part alone. They are written as the object's own settings, only for the keys PrusaSlicer lets one object override: `layer_height`, `perimeters`, `top_solid_layers`, `bottom_solid_layers`, `fill_density`, `fill_pattern`, `support_material`, `support_material_auto`, `support_material_buildplate_only`, `support_material_threshold`, `support_material_style` and `support_material_contact_distance`. Any other key is refused, since PrusaSlicer would not read it as an object's. A project's tables do not state them yet; a job built in code does.

Not built: support blockers and enforcers. A job has no way to state the region of one, so none is written; supports are controlled by the settings above.

## 4 The Bed

Before any file is written, every instance of every part is posed with its full placement and checked against the bed of the configuration that will slice it: `bed_shape` (its outline) and `max_print_height`. A part below the bed, higher than the printer prints, or reaching outside the outline is refused with the part, how far it reaches and the printer's name, and nothing is written. A rectangular bed is tested by its extent, any other outline by the corners of the part's footprint. A part exactly at an edge is on the bed.

`maceff_agentcad stage` centres the parts on the bed of this configuration, the bed the check reads, wherever `bed_shape` puts its origin (some put (0, 0) mid-bed). When the project's QC printer (`maceff-agentcad-qc`) has another build volume, stage says so in a note that names the dimension that differs (width, depth or height): QC judged the parts against that other printer. A plate of many copies can run past the bed: the refusal names the first copies that do and counts the rest.

## 5 Reading

The target reads the settings a sliced `.bgcode`, a plain `.gcode` or a project 3MF carries, as one set of key and value pairs. `maceff_agentcad gcode check` accepts a project 3MF as it accepts a sliced file and compares the configuration in it with the `[slice]` intent (`maceff-agentcad-gcode`); a 3MF written by another tool has no such configuration, and the command says so. A printer is described from any file that carries a configuration: its bed from `bed_shape`, its height from `max_print_height`, its nozzle from `nozzle_diameter`, as `maceff-agentcad-printers` reads a sliced file.

The target slices a project headless with PrusaSlicer's command line: `prusa-slicer` on PATH, or the program the `MACEFF_AGENTCAD_PRUSASLICER` environment variable names (a name that does not exist is not looked past). It runs `--export-gcode` on the project 3MF itself, so the sliced file carries exactly the settings and placements the project does, and names the output `.bgcode` or `.gcode` by its first bytes, never by an extension: the configuration's `binary_gcode` decides which PrusaSlicer writes. A slicer that exits non-zero, writes nothing or runs past ten minutes is refused in a sentence, and no sliced file is left behind. Without a slicer the target is not available (`maceff_agentcad targets` says so), and every other capability still works.

## 6 Recipes

The base configuration can be any file PrusaSlicer wrote: an exported `.ini`, a project 3MF, or a G-code it sliced, which carries its whole configuration.

```console
# recipe: fixtures
$ maceff_agentcad session start examples/hex_tray
Session started
$ maceff_agentcad session iterate examples/hex_tray examples/hex_tray/source/hex_tray.scad
Iteration v1 recorded
$ maceff_agentcad session finalize examples/hex_tray
Session finalized.
$ maceff_agentcad stage examples/hex_tray --target prusaslicer --base-config fixtures/golden_pair/peg.bgcode -o staged
note: base configuration: peg.bgcode (376 settings)
$ maceff_agentcad gcode check staged/hex_tray.3mf
printer_settings_id = Original Prusa MK4 Input Shaper 0.4 nozzle
layer_height = 0.2
```

The project carries the configuration it was staged with, readable before anything is sliced. Next: slice it (`maceff_agentcad stage ... --slice` where PrusaSlicer is installed) and check the result.

A base built from named presets, then audited. The first two commands run on a small invented bundle; the third shows the same commands on the bundle the slicer ships (the names are that bundle's; the output lines are what they print there).

```console
# recipe: fixtures
$ maceff_agentcad base-config --printer "Test One 0.4" --print "0.20mm DRAFT" --filament "Test PLA" --bundle fixtures/base_config/TestVendor.ini --defaults fixtures/base_config/defaults.ini -o base.ini
wrote base.ini (19 keys: 16 from presets, 3 from the slicer default) and base.provenance.json
  filament: Test PLA (chain: Test PLA <- *PLA* <- *common*)
$ maceff_agentcad base-audit base.ini --printer "Test One 0.4" --print "0.20mm DRAFT" --filament "Test PLA" --bundle fixtures/base_config/TestVendor.ini --defaults fixtures/base_config/defaults.ini
base.ini: 13 preset keys checked, 0 leak(s)
```

The audit of a donor whose filament keys are another material's names both and exits 1, which a script can test:

```console
# recipe: fixtures
$ maceff_agentcad base-audit fixtures/base_config/donor.ini --printer "Test One 0.4" --print "0.20mm DRAFT" --filament "Test PLA" --bundle fixtures/base_config/TestVendor.ini --defaults fixtures/base_config/defaults.ini
  leak: filament_abrasive = '1' in the file; expected '0' (from filament preset 'Test PLA' (from '*common*'))
  leak: full_fan_speed_layer = '0' in the file; expected '4' (from filament preset 'Test PLA' (from '*PLA*'))
donor.ini: 13 preset keys checked, 2 leak(s)
# exit 1
```

On the real bundle, with PrusaSlicer installed (it asks the slicer for its defaults and finds the bundle beside it), then slicing with the result:

```console
$ maceff_agentcad base-config --printer "Original Prusa MK4S 0.4 nozzle" --print "0.20mm SPEED @MK4S 0.4" --filament "Generic PLA @MK4S" -o base.ini
wrote base.ini (372 keys: 257 from presets, 115 from the slicer default) and base.provenance.json
$ prusa-slicer --load base.ini part.stl --export-gcode -o part.gcode
$ maceff_agentcad base-audit part.gcode --printer "Original Prusa MK4S 0.4 nozzle" --print "0.20mm SPEED @MK4S 0.4" --filament "Generic PLA @MK4S"
part.gcode: 300 preset keys checked, 0 leak(s)
```

## 7 Constraints to Probe

- A base configuration is required: `maceff_agentcad stage PROJECT --target prusaslicer` refuses without one and names what it accepts.
- A `[slice.prusaslicer]` key must be a setting of the base configuration: `maceff_agentcad stage` refuses an unknown key by name before writing.
- The bundle changes between slicer versions: a preset renamed or dropped is refused by name with the names that hold every word given (`maceff_agentcad base-config` with a wrong `--filament`); for a print or a filament, only names the slicer offers with the presets given before it, so `--print 0.20mm` lists the 0.20 mm presets of that printer, and the provenance file records the bundle's version line and hash so an old base can be told from a new bundle. `maceff_agentcad base-audit` against a newer bundle than the base was built from lists what moved as leaks.
- Abstract templates (`*common*`, `*PLA*`) are resolved, not offered: a `*...*` name given to `--filament` is a preset in the bundle's sense and builds, but it is not a preset the slicer shows. `maceff_agentcad base-config` lists a preset's whole chain in its output.
- Three presets that do not belong together still make a base: `maceff_agentcad base-config` warns, names the presets that fit, and builds it, since a print preset borrowed from another printer can be meant. A condition it cannot read is said to be not judged.
- What a leak is: a key a preset of the bundle owns whose value differs from the derivation of the named presets. A key no preset of the bundle sets is not judged (`maceff_agentcad base-audit` counts them), and a deliberate change to a preset value is a leak by this definition: audit a base before the intent is layered on it, or read the listed keys as the changes.
- The slicer's command line applies the print and filament presets but not the printer preset (PrusaSlicer 2.9.6 with `--printer-profile`), so the slicer's own resolution can only be compared for those two layers; the printer layer is held against a real slice of a configuration made in the slicer's interface (`tests/test_prusaslicer_presets.py`, the golden pair).
- A preset chosen in the slicer after loading the project can override it: `maceff_agentcad gcode check FILE --project PROJECT` reads the sliced file's real settings against the intent.

## 8 Integration with Other Policies

- `maceff-agentcad-start`: where PrusaSlicer sits on the way to a print.
- `maceff-agentcad-targets`: the contract this target implements, the placement and the generic target.
- `maceff-agentcad-print-intent`: `[print]`, `[slice.<target>]`, the conflict report and `maceff_agentcad stage`.
- `maceff-agentcad-gcode`: checking a sliced file against the native settings, and comparing slices.
- `maceff-agentcad-printers`: the printer a configuration describes.
- `maceff-agentcad-qc`: the print pose and the printer a part is judged against before it is staged.
- `maceff-agentcad-policies`: how this policy is found and read.

## 9 Anti-Patterns

- **A fragment as the base**: a few settings are not a printer; PrusaSlicer fills the rest with defaults. Supply an exported configuration.
- **The base configuration in a project**: it can carry credentials and local paths, and projects are shared. Keep it in the user config folder or pass it on the command line.
- **Reading a project's settings as the print**: the project says what PrusaSlicer was told. Only the sliced file says what it did; check that with `maceff_agentcad gcode check` on the `.gcode` or `.bgcode`.
- **Expecting `material` to change temperatures**: it changes nothing. Supply a base configuration made for the filament.
- **The same setting in both tables without meaning it**: a native value silently over the intent is a setting written twice; the conflict report is where it shows.
- **A typo kept alive**: a native key the base configuration lacks is refused on purpose; correct the name rather than adding the key to the base.

## 10 Evolution and Feedback

This policy ships with maceff-agentcad and changes with the target; a change to the mapping, the layering, the project file or the bed check updates this policy in the same pull request.
