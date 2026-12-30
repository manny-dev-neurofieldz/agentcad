# Print Intent: Stating a Print Once, Staging It Anywhere

**Type**: Capability Policy (print readiness)
**Scope**: Any agent or person stating how a part should print, or staging it for an output target
**Status**: ACTIVE
**Commands**: maceff_agentcad stage

## Purpose

How a part should print is decided once, by the designer, and should not be rewritten for every slicer. maceff-agentcad keeps the intent in neutral terms in the project, carries it into the print manifest, and lets each output target turn it into its own settings, with the target's native overrides beside it and every disagreement between the two reported. This policy says where intent is written, how native settings layer over it, and what `maceff_agentcad stage` does with both.

## Reaching for It

- Saying how a part should print, in terms any target understands: the `[print]` table (section 1).
- Writing finished parts as a job for an output target: `maceff_agentcad stage PROJECT --target NAME`.
- Printing a recorded job again: `maceff_agentcad stage JOB --target NAME` (section 3.1).
- Which targets exist and what each can do: `maceff_agentcad targets` (`maceff-agentcad-targets`).
- Reading what the slicer produced from a staged project: `maceff_agentcad gcode check` (`maceff-agentcad-gcode`).

## CEP Navigation Guide

**1 Neutral Intent**
- Where is print intent written, and which keys does it hold?
- Where does it go when a session is finalized?

**2 Native Settings**
- Where are a target's own settings written?
- Which settings does a bare slice table belong to?
- What happens when a native setting disagrees with the intent?

**3 Staging**
- What does stage write, and from what?
- How is a part posed and placed on the bed?
- How does a target that starts from the user's own configuration get it?
- What does stage print besides the files, and how does a refusal look?

**3.1 A Print Job Again**
- How is a print made before staged again, from its job record alone?
- What must the record hold for that?

**4 Recipes**
- How is a finished part staged for a target, and what is refused before anything is written?

**5 Constraints to Probe**
- Which limits of staging are found by a command before a job is written?

**6 Integration with Other Policies**
- Which policies govern the targets and the checks around staging?

**7 Anti-Patterns**
- Which ways of stating intent defeat it?

**8 Evolution and Feedback**
- How does this policy change?

=== CEP_NAV_BOUNDARY ===

## 1 Neutral Intent

The project's `[print]` table states the intent in neutral terms: `material`, `abrasive` (whether the filament needs a hardened nozzle, `true` or `false`), `layer_height`, `walls`, `infill_percent`, `supports`, `print_orientation`, `printer_profile`, `filament_profile`, and `target` (the output target the project is staged for). At `maceff_agentcad session finalize` the table goes into the print manifest verbatim as `print_intent`, and the keys it states also fill the manifest's own fields of the same names; a field it does not state keeps its default, which is never read as intent. A value its key does not take is an error that names the file, the table and the key: `supports = "false"` is text, not a no.

## 2 Native Settings

A target's own settings are written in `[slice.<target>]`, keyed by that tool's own names. A bare `[slice]` table holds the settings of the project's default target: the `[print] target`, else `prusaslicer`; `maceff_agentcad gcode check` reads it as before. A table under `[slice]` is a target's only when its keys are not a setting's own (`value`, `min`, `max`, `why`), so `temperature = { min = 270, max = 285 }` stays a setting.

A target's settings are the intent as the target maps it, then its native tables. Where a native value differs from the mapped one, the native value wins, and the disagreement is reported naming the key and both values: two statements of one setting are a coupling nobody enforces, and the report is where it shows. `maceff_agentcad gcode check` reads intent the same way, so a sliced file is judged against the settings `maceff_agentcad stage` would have written (`maceff-agentcad-gcode`).

## 3 Staging

`maceff_agentcad stage PROJECT --target NAME` writes a finalized project's parts for one output target (`maceff-agentcad-targets`): each part's export of its latest iteration (a project with part subprojects stages every part), posed as QC judged it (the `print_pose` its program states, else its `[qc] pose`, else the project's), placed with its lowest point on the bed and centred on the bed of the printer the target places on (the printer its configuration describes, for a target that has one, `maceff-agentcad-targets`; else the project's QC printer), in rows along x that are stacked along y, the whole centred on the bed: each part begins a row, its copies go on along it 5 mm apart and into further rows where the bed's width is used up, and different parts are 10 mm apart. Where that is deeper than the bed, parts share rows, the deepest first; rows still deeper are refused with both depths before anything is written. No part is turned to fit: the pose is the designer's. A brim or a raft in the job's settings gets its room at the bed's edge and between the parts (two brims stand edge to edge at the closest; a raft grows a point where a corner of the part looks towards the edge, and can go further than its room there, which `--slice` tells), and a plate that has no room for it is refused, naming the setting. A skirt gets its room where there is some; where there is none the plate is laid without it and a warning says so. `--copies N` sets the copies of each part (default: each part's `[project] quantity`; below 1 it is refused by name before anything is staged); `-o`/`--output` the folder (default: `exports/stage_<target>`). A target that starts from a complete configuration of the user's (the slicer targets, `maceff-agentcad-prusaslicer`) takes it with `--base-config PATH`, else from its entry in `targets.toml` in the maceff-agentcad user config folder; a target that takes none refuses the flag. The configuration is never part of a project, and neither it nor its credentials are printed.

With `--slice`, stage also slices what it wrote, headless, through the target (a target that does not declare `slice` is refused with its capabilities, and one whose slicer is not installed here is refused with what it is missing, both before anything is written, `maceff-agentcad-targets`). It prints `sliced:` and the file, how long the slicer reckons it prints and the filament it takes, and a warning for each part with a piece that starts in the air where the sliced settings lay no support: supports off, only where they are painted, or on the build plate only with the part itself underneath. A start that QC doesn't report, because the rule is off or the program accepts it, is left out. Then it reads the file as `maceff_agentcad gcode check` does against this project's intent, and as `maceff_agentcad gcode supports` does with the placement sidecar (`maceff-agentcad-gcode`). The exit status is the check's: 1 when a setting the intent states disagrees with the sliced file, so a staged and sliced plate that does not say what the designer wrote never passes in silence. A slicer that fails or writes nothing is one `Error:` line naming the project and the slicer's last word, exit 2. Where supports touch is advisory and does not change the exit status, but a support map that cannot be read at all is one `Error:` line naming the sliced file, exit 1: exit 0 means everything that was sliced was read. Only reading the file and the placement is reported that way; a failure in the support analysis after the reading is a defect in maceff-agentcad and surfaces as one, never as an unreadable file.

It prints which printer placed the parts and where its bed came from, the files written, then one `note:` line for each thing the target left out or changed and why (and one when QC judged the parts against a printer with another build volume, naming the width, depth or height that differs), one for each part of an assembly that states settings of its own the plate does not carry (a plate has the assembly's settings only), one when G-code of an earlier project still lies beside the new one, every `conflict:` between intent and native settings, and every `not mapped:` intent key with its reason. A target that does not write jobs is refused with its capabilities, and a part the QC gate holds back is refused with what the gate found (`maceff-agentcad-qc`), a part without an export of its latest iteration is refused with "finalize it first" (or, when that iteration did not build or is flat or empty, with "iterate again and finalize first"), before the target reads its base configuration. Any other refusal (a missing or incomplete base configuration, a native key the base configuration does not carry, a placement that leaves the bed) is one line on stderr beginning `Error:` with exit status 2, and no file is written.

### 3.1 A Print Job Again

`maceff_agentcad stage JOB --target NAME`, where JOB is a print job's `job.toml` or the folder that holds it (and no `maceff-agentcad.toml`), stages what the record lists, from the files kept beside it, with no project at hand. What it reads:

- each `[[item]]`: `stl` (required here, relative to the record), `quantity` (default 1) and `pose` (the form of `[qc] pose`); an item without a pose takes the job's `[qc] pose`, else it lies as its mesh does. Where that mesh is byte for byte an export of the part's own project, which QC judged in another pose, a warning names the pose to write into the item; the mesh is never turned unasked, for a record is staged as it was written;
- `[print]`, `[slice.<target>]`, `[qc]` and `[printers.<name>]`, as in a project (sections 1 and 2);
- `[stage] base_config`: the configuration the job was staged with, a file relative to the record. `--base-config` comes before it, as `--copies` comes before every quantity.

```toml
[[item]]
part = "clip"
stl = "clip.stl"
quantity = 4

[print]
supports = false

[stage]
base_config = "mk4_petg.ini"
```

A record that cannot be staged as it is written is refused by the item's number and nothing is written: an item without a mesh, a mesh or a base configuration that is not there, a quantity below one. Leaving such an item out would print a plate the record doesn't describe. Staging never changes the record; a print made again is a job of its own, with its own day (`maceff-agentcad-records`, section 3). The files go to `exports/stage_<target>` in the job's folder unless `-o` names another, and `--slice` checks the slice against the record as `gcode check --intent job.toml` does. A record whose verdict is `failed`, `partial` or `cancelled` is staged with a note that says so.

## 4 Recipes

Stage the finished hex tray for PrusaSlicer, taking the printer, filament and print settings from a file PrusaSlicer itself sliced (no slicer needs to run to stage):

```console
# recipe: fixtures
$ maceff_agentcad session start examples/hex_tray
Session started
$ maceff_agentcad session iterate examples/hex_tray examples/hex_tray/source/hex_tray.scad
Iteration v1 recorded
$ maceff_agentcad session finalize examples/hex_tray
Session finalized.
$ maceff_agentcad stage examples/hex_tray --target prusaslicer --base-config fixtures/golden_pair/peg.bgcode -o staged
staged hex_tray for prusaslicer on MK4IS (its bed from peg.bgcode): 1 part(s), 1 instance(s)
staged/hex_tray.3mf
note: base configuration: peg.bgcode (376 settings)
```

The part is placed on the bed the configuration describes, which is the bed the slicer will check. Next: open `staged/hex_tray.3mf` in the slicer, slice, and read the result with `maceff_agentcad gcode check` against the project's intent.

What is refused before anything is written: a count of copies below one, and a target that needs a configuration without one.

```console
# recipe: examples
$ maceff_agentcad session start examples/hex_tray
Session started
$ maceff_agentcad session iterate examples/hex_tray examples/hex_tray/source/hex_tray.scad
Iteration v1 recorded
$ maceff_agentcad session finalize examples/hex_tray
Session finalized.
$ maceff_agentcad stage examples/hex_tray --target generic --copies 0 -o staged
# exit 2
--copies 0: a count of copies is at least 1; nothing was staged
$ maceff_agentcad stage examples/hex_tray --target prusaslicer -o staged
# exit 2
no base configuration: pass --base-config PATH
```

A plate can be written and still be a poor one. After the notes and conflicts, stage prints `warning:` lines (advisory: they never change the files or the exit status) for three cases. Per-object overrides: a setting stored on one object of the project (a job built in code can state them, `maceff-agentcad-prusaslicer`) travels with the project file only, and a slicer or version that reads an object's settings differently drops it without saying so, so the warning names each object and key. A project that cannot be read back is named in a `note:` on stderr. Conflicting support thresholds: the slicer has one `support_material_threshold` per plate. A part needs support at an angle when it has downward faces further from vertical than its overhang limit (`[qc.limits] max_overhang_deg`, else the printer's default): the lowest angle at which those faces reach 4 mm2 together. It needs support left out up to an angle when it states a looser limit and has faces between the two: the highest angle at which the band's faces reach 4 mm2 together. QC measures angles from vertical; PrusaSlicer's key is measured from horizontal and supports slopes below it, so the warning prints both and the values to respect (above the first part's slope, at most the second's). When one part needs support at a slope the other needs left bare, no value serves both. A part from a grid engine (voxelcad) is left out of this check with a `note:`, because a marching-cubes mesh scatters its face angles so far that the lowest angle past the limit is the limit itself. No warning is printed for a pair when either part carries its own `support_material_threshold` (the fix; other pairs still warn), when the intent says `supports = false`, or for a part whose `[qc.severity] max_overhang` is `off`; a printer with no overhang limit prints one `note:` saying the check was skipped. Before these come the parts whose exported mesh is not all of the part (`maceff-agentcad-qc`, section 1.2), each with what is missing. A failure inside these advisory checks is one `warning check failed:` line on stderr; the files stay written and the exit status is unchanged.

```console
# illustration only (it needs a plate of two tilted parts, built by hand)
$ maceff_agentcad stage fixtures/two_tilted_parts --target prusaslicer --base-config fixtures/golden_pair/peg.bgcode -o staged
staged asm for prusaslicer on MK4IS (its bed from peg.bgcode): 2 part(s), 2 instance(s)
warning: support threshold: bracket needs support on overhangs from 48 deg from vertical (42 deg from horizontal), but hex_tray needs overhangs up to 55 deg from vertical (35 deg from horizontal) left unsupported. support_material_threshold is measured from horizontal and supports slopes below it: serving bracket needs a value above 42, keeping hex_tray bare needs at most 35, so no single value on one plate serves both. Add a support enforcer on bracket or a blocker on hex_tray, or stage the two on separate plates
```

Next: stage the two parts on separate plates (one `stage` per part project), or keep one plate and paint an enforcer or blocker on the object in the slicer, then slice and read the support map with `maceff_agentcad gcode supports`.

A third warning compares the base (from `--base-config`, or the default of `targets.toml`) with the filament it names. A base built by `maceff_agentcad base-config` carries `filament_settings_id`; stage resolves that preset's inherits chain in the installed vendor bundle and compares every key a filament preset can own with the base: against the chain where it sets the key, else against the slicer's own default (so `filament_abrasive = 1` on a PLA whose presets never mention it is flagged). The defaults come from a PrusaSlicer 2.9.6 snapshot shipped with the package (`targets/data/prusaslicer_filament_defaults.json`), named as the source in the warning; when a slicer of another version number is installed (only what follows the first `+` is ignored, so `2.9.6+UNKNOWN` is `2.9.6`; any other suffix, `-alpha1`, `rc1`, `.alpha1`, makes it its own version), stage asks it with a cube slice once per version and keeps the answer in the user's cache folder (`maceff_agentcad/` under `$XDG_CACHE_HOME` or `~/.cache`, written under a temporary name and renamed). A cache file that is not a non-empty map of text to text is treated as no cache and sliced again. Keys that could not be judged are counted in a note. A key that differs is named with both values and where the expected value came from. A key the base lacks is not judged. Values compare as the slicer writes them (`215.0` is `215`), and the same filament named for several extruders is compared value by value (lists separated by `,` or `;`; quoted strings such as `start_filament_gcode` are kept whole, since their G-code has its own `;`). A base that names no filament, names one the bundle does not define (a user preset, another bundle version), or names different filaments per extruder gets a note instead. With no slicer installed and no profiles folder named, the comparison is skipped without a word: staging never needed a slicer.

```console
# illustration only (the base was edited by hand after base-config wrote it)
$ maceff_agentcad stage hex_tray --target prusaslicer --base-config base_edit.ini -o staged
  warning: the base configuration's filament settings differ from the preset it names, 'Prusament PLA @PGIS' (PrusaResearch.ini 2.4.14), in 2 key(s): filament_max_volumetric_speed = 30 (the preset: 15, from *PLA*); temperature = 245 (the preset: 225, from Prusament PLA @PGIS). The base may have been edited after it was built, or built from another bundle version. Fix: rebuild it with `maceff_agentcad base-config`, or check these keys against the filament on the spool
```

Next: rebuild the base with `maceff_agentcad base-config`, or confirm with `maceff_agentcad base-audit` which other keys moved.

A staged project is stamped. Beside the 3MF, the prusaslicer target writes `<name>.stamp.json` (the writer and version, the UTC time, the md5 of the project and of the one it replaced, and the Application its model names). Nothing else changes in the files. Every later reader compares the project with that stamp: when the md5 differs, it says first which program last wrote the file and when, before analysing it. A PrusaSlicer re-save is the usual cause: it renames the model's Application to `PrusaSlicer-2.9.6` (checked with a headless `prusa-slicer --export-3mf`; the GUI keeps the settings in the project, the headless export without a loaded configuration drops them). A project with no stamp, an older one, is read without comment. Restaging into a folder whose project (the one this job writes, never a neighbour's) was changed after stage wrote it never overwrites the operator's copy: it is kept as `<name>.edited-<time of the edit>.3mf`, the staged project is written fresh, and stage says so.

```console
# illustration only (the 3MF was saved in the PrusaSlicer GUI after staging)
$ maceff_agentcad gcode check staged/plate.3mf
  warning: plate.3mf was written by PrusaSlicer-2.9.6 at 2026-12-08T21:47:18Z, not by maceff-agentcad 0.1.0's stage at 2026-12-08T21:41:02Z; its settings and placement may no longer be what stage wrote
$ maceff_agentcad stage hex_tray --target prusaslicer -o staged
  note: plate.3mf had been changed since stage wrote it (see its stamp); kept as plate.edited-20261208T214118Z.3mf, and the staged project is written fresh
```

What else to expect of the folder you stage into (tests/test_stage_stamp.py, tests/test_stage_lock.py):

- **A refused or failed stage changes nothing.** Everything is built first, under hidden names of the run's own; then the three files go into place together, and when a step fails, what was there comes back. A file that cannot be put back is named on stderr with where it sits.
- **An edit is kept, also one that lands late.** The project is judged once, under the lock, and the file that is then moved is compared with what was judged: a project saved meanwhile is moved aside like one saved before. Kept as `<name>.edited-<time>` is a project that differs from its stamp (the note says whether another stage wrote it, which its Application shows, as when two folders link to one file, or another program), one whose stamp cannot be read, one with no stamp unless stage wrote it, and one that cannot be read; the note says which. The new stamp goes in first, naming the md5 of the project it replaces, and the project last, so a stage killed at any step does not make its own project look edited: `gcode check` then says it is an earlier project of stage's, to stage again (or put back by hand).
- **Stages take turns.** A stage locks the folder (`flock`), and the folder of a link's target. One that finds it taken says so, waits up to 30 s, then refuses with exit 2. The lock ends with its holder, and leaves no file. Where a folder cannot be locked, a note says so. A command run under `flock DIR` of the same folder therefore refuses after 30 s.
- **`gcode check` waits for a stage** up to 2 s. After that, a project that differs from its stamp "could not be compared"; it is not called edited.
- **`--slice` reads its own G-code.** It works on a copy of the project and placement this run wrote, in a hidden folder, and puts the G-code beside the project only while that is still this run's. If it was replaced meanwhile, by another stage or a slicer, stage says so and exits 1.
- **Links stay links.** The new file is written to the target, and an edited project is kept beside the link.
- **A read-only folder** whose three files are writable is rewritten in place, in the same order. That is not atomic: a failure part-way says which files are new, and a project saved in the instant between the last look and the copy is written over; one saved before that is left as it is, and stage refuses. An edited project there is refused, since it cannot be kept. A link that leads back to itself is refused by that name.
- **What a killed stage left is named, never removed:** hidden `.tmp`, `.prev` and `.slice` names (also of a slice's G-code), in a `note: leftover from an interrupted stage` line that says what each is, also when the stage is refused. A `.prev` is the earlier copy, to rename back when the project is missing; one that another program last wrote (its Application) is an edited project and is said to be that, not to be deleted. A `.slice` folder is deleted once no prusa-slicer still runs from it. Files of a stage that is running are not named, and where that cannot be told, the note says that the process may still be running.
- **A project that cannot be read** is one `Error:` line from `gcode check`, exit 1; `stage` keeps it aside as it is.
- **Ctrl-C** is one line and exit 130, with no file half written and no working folder left. A project that was just being moved aside is under a hidden name, which the next stage names.

Next: diff the kept copy's settings against the intent with `maceff_agentcad gcode check` before deciding which of the two to slice.

## 5 Constraints to Probe

- Only a finalized part is staged: `maceff_agentcad stage PROJECT` refuses a part without an export of its latest iteration and says to finalize it.
- A target that needs a configuration refuses without one: `maceff_agentcad stage PROJECT --target prusaslicer` names `--base-config` and what it accepts.
- A plate's rows must fit the bed they are placed on: `maceff_agentcad stage` refuses rows deeper than the bed with both depths, before anything is written (tests/test_layout.py). Rows leave room for a brim by the width the settings state; supports that lean out past a part, and the loops that `min_skirt_length` adds, are known only to the slicer, so read `maceff_agentcad gcode check` on the sliced file (`maceff-agentcad-gcode`, section 15). Rows are laid by each part's box, so parts that would nest are placed further apart than they need.
- A per-object override is flagged: `maceff_agentcad stage` prints `warning: per-object overrides` naming each object and key (tests/test_stage_warnings.py), and none for a project without them.
- Support thresholds are warned about only when both parts say what they need: a part with no stated `[qc.limits] max_overhang_deg` never needs support left out, faces on the bed and under 4 mm2 in all are ignored, and each need is the lowest (or, left out, the highest) angle at which the faces reach that area, so a lone sliver does not warn. Unsure is no warning (tests/test_stage_warnings.py: a compatible pair, a pair with no stated limits, a voxelcad part on a mixed plate, and a pair covered by a per-object threshold stay silent). The rule does not read per-feature overhang limits from a program's annotations, bridge ceilings, or the layer height of the bed band.
- A base's filament settings are compared with the preset it names: `maceff_agentcad stage --base-config` warns, naming each key with both values, when a key differs from the preset's chain or, where the chain is silent, from the slicer's default, and stays silent for a base built from that preset; no name, an unknown name, or different filaments per extruder is a note (tests/test_stage_filament_preset.py).
- A project another program saved is reported, and a restage keeps it: `maceff_agentcad gcode check PROJECT.3mf` prints `warning: ... was written by <application> at <time>, not by maceff-agentcad` when the md5 differs from `<name>.stamp.json`, and nothing for an untouched or unstamped project; `maceff_agentcad stage` renames a changed project to `<name>.edited-<time>.3mf` instead of overwriting it (tests/test_stage_stamp.py: a neighbour's project in the same folder is left alone, a failed write leaves the old project, placement and stamp whole, a read-only folder is refused in a sentence for a changed project and rewritten in place for an untouched one, a link stays a link with its target updated, files of your own named `.tmp` or `.prev` are untouched, an edited linked project stays a link with the edited bytes kept as a copy, a leftover of a killed stage is named, an Application with a newline stays one line).
- A job record is staged whole or not at all: `maceff_agentcad stage job.toml` names the first `[[item]]` without a mesh, and writes nothing (tests/test_stage_job.py).
- A count of copies is at least 1: `maceff_agentcad stage --copies N` refuses below that by name.

## 6 Integration with Other Policies

- `maceff-agentcad-start`: where staging sits on the way to a print.
- `maceff-agentcad-targets`: the targets, their capabilities and the placement sidecar.
- `maceff-agentcad-prusaslicer`: the base configuration, the mapping of the intent and what the project holds.
- `maceff-agentcad-qc`: the printer, the pose and the checks to run before staging.
- `maceff-agentcad-gcode`: checking a sliced file against the native settings.
- `maceff-agentcad-records`: the job record a staged print keeps (the day staged, the day planned, the day printed, the verdict).
- `maceff-agentcad-policies`: how this policy is found and read.

## 7 Anti-Patterns

- **Intent in prose**: a print plan in notes cannot be checked or staged; state it in `[print]`.
- **The same setting in both tables without meaning it**: a native value that silently overrides the intent is a setting written twice; the conflict report exists to show it.
- **Staging an unfinalized part**: the export of the latest iteration is what is staged; finalize first.

## 8 Evolution and Feedback

This policy ships with maceff-agentcad and changes with the intent tables and the stage command; a change to either updates this policy in the same pull request.
