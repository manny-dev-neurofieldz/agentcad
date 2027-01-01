# Sliced Files: Reading What Will Actually Print

**Type**: Capability Policy (print verification)
**Scope**: Any agent or person checking a sliced file before it prints
**Status**: ACTIVE
**Commands**: maceff_agentcad gcode decode, maceff_agentcad gcode info, maceff_agentcad gcode summary, maceff_agentcad gcode check, maceff_agentcad gcode supports, maceff_agentcad gcode view, maceff_agentcad gcode thumbnails, maceff_agentcad gcode compare

## Purpose

The sliced file is the last artifact before plastic and the only one that records what the slicer decided: where supports go, which settings were really used, how much material each part takes. The `maceff_agentcad gcode` commands read it in pure Python, with no slicer installed. This policy says how to read one before a print, and how not to over-read what the commands report.

## Reaching for It

- What a sliced file is before it prints (its time, filament, layers, settings): `maceff_agentcad gcode summary`, for binary or plain G-code; `maceff_agentcad gcode info` for the header, blocks and metadata of a binary `.bgcode` only.
- Whether the slicer used the settings the project asked for: `maceff_agentcad gcode check FILE --project PROJECT` (or `--intent` a TOML file).
- Whether a plain text file arrived whole: `maceff_agentcad gcode check FILE` (section 1).
- Whether the printer will accept the file (its nozzle, model, hardened-nozzle and high-flow checks, which Prusa firmware makes from the `M862` lines): `maceff_agentcad gcode check FILE` reads them with no intent at all (section 13); `--printer NAME` picks the registry printer to compare with.
- Whether the file retracts as its slicer was set to (length, speeds, lift, wipe, restart extra): `maceff_agentcad gcode check FILE` reads the retraction moves back beside the file's own configuration (section 14).
- Whether everything the slicer lays down is on the bed (a brim or a skirt can leave it, and the slicer does not say so): `maceff_agentcad gcode check FILE` (section 15).
- Where supports touch the part: `maceff_agentcad gcode supports`; the toolpaths as a page: `maceff_agentcad gcode view`.
- Two slices of one part side by side: `maceff_agentcad gcode compare A B`.
- Whether a plate's layers cool as long as the reference's did: the layer-time table of `maceff_agentcad gcode summary` and the band flags of `maceff_agentcad gcode compare` (7.3).
- A file on a printer: fetch it first (`maceff-agentcad-printer-hosts`).

## CEP Navigation Guide

**1 What the Commands Read**
- Which files do the gcode commands accept?
- What does verification of a binary file check?
- What shows that a plain text file has lost its end, and what does each command do then?
- Which command also accepts a project file, and what does it read from it?

**2 Decoding and Inspecting**
- How is a binary file turned into plain G-code?
- What does the block table and metadata show?

**3 The Summary**
- What does the summary report?
- How is a summary checked for being right?

**4 Settings Against Intent**
- How is a file's slicing checked against what the project intended?
- What happens when no intent is declared?

**5 Where Supports Touch**
- What is a contact band?
- In which frame are bands reported, and how are they placed on the part?

**5.1 Testing a Band Without Placement**
- How can a band be judged before the part's placement is known?

**6 The Toolpath Page**
- What does the toolpath page show, and how big may it get?

**7 Comparing Two Slices**
- What does the comparison report, and for which files?
- What does its exit status mean?

**7.1 What the Numbers Are**
- Where does the time come from, and when is it missing?
- How are objects matched, and what happens to one that is in only one file?
- Why can a band count change when the supports did not?

**7.2 Settings That Are Never Compared**
- Which settings does the comparison leave out, and why?

**7.3 Layer Time by Height Band**
- Where does a layer's time come from, and which source is used when?
- Which direction of difference does the comparison flag, and with what factor?

**8 Recipes**
- How is a sliced file read and checked against the intent it was meant to print with?
- How are two slices compared?

**9 Constraints to Probe**
- Which limits of reading a sliced file are found by a command first?

**10 Integration with Other Policies**
- Where do sliced files meet the session and the manifest?

**11 Anti-Patterns**
- Which readings of these reports are wrong?

**12 Evolution and Feedback**
- How does this policy change?

**13 The Printer's Own Checks**
- Which lines of a sliced file does the printer check, and what does each carry?
- Which printer is the file compared with, and how is that chosen?
- Which materials read as abrasive, and what is said of a line that does not read?
- What is an error, what a warning, and what is "not checked"?
- How is an abrasive-filament flag compared with the material?

**14 Retraction Read Back**
- Which moves count as a retraction, and which are left out?
- What is read from them, and what is it compared with?
- What does a zero de-retract speed mean, and how is a ramping lift judged?
- What is said when the file cannot be compared?

**15 On the Bed**
- What does gcode check say of a brim or a skirt that leaves the bed?
- Which lines are left out, and when is nothing checked?

=== CEP_NAV_BOUNDARY ===

## 1 What the Commands Read

Every gcode command accepts a Prusa binary G-code file (`.bgcode`) or a plain G-code file; a plain file passes through decoding unchanged, so the same command works on either. A file of another kind (a mesh, a program, an empty file) is refused (exit 1). `maceff_agentcad gcode check` also accepts a PrusaSlicer project (a 3MF, told by its first bytes): it checks the configuration the project carries, as it checks a sliced file's. A 3MF written by another tool (or re-exported headless by the slicer) carries none, and the command refuses in one line (exit 1) saying to re-stage it or save it with its settings, after any writer warning below. When the project has a `<name>.stamp.json` from `maceff_agentcad stage` and its md5 no longer matches (another program saved it), the command prints `warning: ... was written by <application> at <time>, not by maceff-agentcad's stage at <time>` before anything else; with `--json` that line goes to stderr, and a project with no stamp is read without comment. The other commands read toolpaths, which a project does not hold.

A binary file is a sequence of blocks (file metadata, printer metadata, thumbnails, print metadata, slicer metadata, G-code), each with a checksum. The checksums are verified on every read; `--no-verify` skips them and says so on stderr. Use it only to inspect a file already known to be damaged. A file that is not what the command reads (a checksum that fails, a plain file given to `info` or `thumbnails`, which read only the binary format) is an error that names the file and the reason, with exit status 1.

Plain text has no checksum, and half a file reads like a lower part. What a slicer writes last shows it: PrusaSlicer's settings begin and never end, or the last progress mark (`M73`) is below 100 %. On such a file `gcode check` gives an error (`the file is cut short: ...`, rule `whole_file`, exit 1); `summary`, `supports`, `view` and `compare` print a warning on stderr and go on with what is there, and the summary's record carries `cut_short`. A command that takes the settings from the file (`base-audit`, a stage's base) refuses half of them. A file with neither mark, from a slicer that writes none, is not judged. Never print a file that is cut short: the lines that lift the nozzle and turn the heaters off are in the part that is missing. A file whose moves lay no filament is told too, by `summary`, `supports` and `compare` as a warning and by `gcode check` as one among its findings (rule `prints`): what is said of its settings is then not about a print.

## 2 Decoding and Inspecting

`maceff_agentcad gcode decode FILE` writes the plain G-code to stdout, or to the file `-o`/`--output` names. `maceff_agentcad gcode info FILE` prints the header, the block table and the printer and print metadata. `maceff_agentcad gcode thumbnails FILE -o DIR` writes the preview images the file carries into the folder `-o`/`--output` names (required), one path per line; a file that carries none says so rather than leaving an empty folder.

## 3 The Summary

`maceff_agentcad gcode summary FILE` models the file by layer, object and feature (perimeters, infill kinds, bridges, support material, support interface, skirt and brim) and reports: layers and top height, filament used, the printing time the file states, extrusion per object and per feature, the support share and the first and last layers that carry supports. `--json` prints the record (schema `maceff_agentcad.gcode.summary/1`), which also carries the printing time the file states for itself (`estimated_time`: seconds and the file's own text, or null when it states none). The time is read, never computed.

The summary checks itself: its filament total is computed the way the slicer reports it and is printed beside the total the file states. The two must agree. A disagreement means the reader or the file is wrong; stop and find out which before trusting any other number.

## 4 Settings Against Intent

`maceff_agentcad gcode check FILE --project DIR` (or `--intent FILE.toml`; one or the other, and given both the command refuses) compares the slicer settings embedded in the file with the intended values, keyed by the slicer's own setting names. The intent is read as the slicer's target sees it (`maceff-agentcad-print-intent`): the neutral `[print]` table as the target maps it then the bare `[slice]` table when the target is the file's default, then `[slice.<target>]`. A native value that differs from a mapped one wins, and the command prints the `conflict:`; each `[print]` key the target has no setting for is printed as `not checked:` with the reason; a `[print]` value the target cannot use is refused with exit status 2. A violated value is an error and the command exits 1; findings are sentences that name the key, both values, where the intent came from and the declared reason. Where it came from is the table that supplied the winning value: `job.toml [print] layer_height`, `job.toml [print] walls -> perimeters` (the neutral key and the setting it mapped to), `job.toml [slice]` or `job.toml [slice.prusaslicer]`; a later table that overrides an earlier one is the one named. `--json` prints each finding with its key, severity, found and intended values, reason, source (that same text), `overridden` (the earlier tables whose value for the key lost; empty when none did) and sentence, and also the rule (`slice_setting`), the layer that set the limit (the same text as the source) and the usual fix. With `--json`, stdout carries only the findings (`[]` when no intent is declared), and the `conflict:` and `not checked:` lines and the no-intent listing go to stderr.

With no print or slice intent the command prints the file's key settings and says there is nothing to check against. That is not a pass. Print-host credentials in an embedded configuration are never printed.

## 5 Where Supports Touch

`maceff_agentcad gcode supports FILE` finds the contact bands: the regions where support material lies within the contact distance (the file's own `support_material_contact_distance` unless `--contact-distance` is given) of a part, with each band's object, height range, area and bed position. Supports are printed in lines, so one ledge is touched by many strips: strips of one object up to 3.5 mm apart (a support's lines are usually 2 to 2.5 mm apart) are one band, and a band is one place where supports touch. Bands smaller than `--min-area` are hidden. The area is that of the support layer nearest the part. A file sliced without object labels gives its bands without a name, and one without feature comments can't say what is support: the command says so.

Bands are reported in the bed frame. With a placement sidecar (`--placement`, schema `maceff_agentcad.placement/1` or `/2`; its STLs are looked for in the sidecar's folder and the one above it, where a project keeps its exports, or only under `--stl-root` when it is given; `--stl-root` takes effect with `--placement`, and alone it is named on stderr as ignored), each band is also placed in its part's own frame, and judged by where its supports can come out: open to a side (rays along the bed in 72 directions, so a bore open at both ends is open however the part is turned); open towards the bed, when it is walled in along the bed but its way down is at least 20 mm wide (a cup or a lid on its rim); or in a cavity, which is an error and makes the command exit 1. A narrower opening towards the bed (a counterbore, a screw hole, also one in the ceiling of a wide lid) stays an error, and the message gives its width. A closed room with no opening at all (its surface is a shell of its own in the STL) is an error that says so: what is printed in there can never come out. An object whose contacts don't lie under its part was moved, turned or scaled in the slicer after it was placed: its bands say so and no region is checked. Each strip is judged before strips are joined, so contacts on the two sides of a thin wall are two bands. A slicer names the copies of a part `NAME (Instance 2)` where the sidecar says `NAME (2)`: they are matched by their number. Where the sidecar records an STL's checksum (`/2` does), a file that has changed since is not used: the band says so, and no region is checked. `--json` judges the same way and exits the same way: each band carries `region` (`cavity`, `below` or `outside`, or null when it could not be checked), `region_votes` (the votes of the rays along the bed, `cavity` or `outside`, or null), `open_below_mm` (how wide the way down to the bed is for a walled-in band, or null when there is none), `sealed` (true in a closed room with no opening) and `region_note` (why a region was not checked, or null when it was or no placement was given). The region check reads the STL with pyvista (the build123d extra); without it the bands are still listed, each says no region was checked and why, and nothing counts as a cavity. A placed STL that cannot be read (a corrupt file reads as one with no triangles) is the same: its bands are listed and say its STL could not be read. The contact distance, when `--contact-distance` is not given, is read with the file, from its own `support_material_contact_distance`. It must be a distance: a finite number of mm, 0 or more (0 is soluble supports printed touching the part). A value that is not one (not a number, nan, inf or negative, any of which would find no contact at all) makes the file one that cannot be read: one `Error:` line naming the file and the setting, exit 1; `gcode view` refuses it the same way, and `gcode compare` reports such a file as one it cannot read (exit 1). The same value given to `--contact-distance` is a usage error, exit 2. `--png`, which needs pyvista too, renders the parts from two opposite corners, since one contact may lie behind another, with their contact cells and a legend of the colours it uses (green on an outer surface, orange where a wide cavity opens towards the bed, red in any other cavity, grey where no region was checked), with `--json` too (the render's line then goes to stderr, so stdout stays JSON). Without pyvista, `--png` is refused before anything is read or printed: one `Error:` line saying it needs pyvista, exit 2.

### 5.1 Testing a Band Without Placement

A band's height needs no placement: add the contact distance to the band's top height and compare it with the height of the overhang the supports were meant for. A band at a height where no overhang was intended is a finding before any placement is known.

## 6 The Toolpath Page

`maceff_agentcad gcode view FILE` writes a standalone page of the toolpaths (to `<file>.toolpaths.html`, or the path `-o`/`--output` names, given `.html` when it has no such extension): per-feature colours with toggles and a layer range. A file that prints nothing is an error (exit 1), and no page is written. Toolpaths are embedded up to `--budget-mb`; above it every Nth layer is kept and the page says so. With `--placement` (and `--stl-root`, as for supports) the support contact cells are marked. `--artifact DIR` writes a page fragment for an artifact host instead of the page; `-o` and `--artifact` are one or the other.

## 7 Comparing Two Slices

`maceff_agentcad gcode compare A B` reads two sliced files, of either kind and in any mix, and reports for A, for B and as B minus A: the estimated printing time each file states; the filament used (the summary's own total beside the total the file states); layers and top height; the support share; the contact bands (their count and total area, found as `maceff_agentcad gcode supports` finds them); and the extrusion of each object, with its size where the two differ. Below the table it lists the settings that differ between the two embedded configurations: values that differ, and settings only one file carries. `--json` prints the record (schema `maceff_agentcad.gcode.compare/1`) with every differing setting; the text lists the first 20 and counts the rest, and `--all-settings` lists them all.

The command gives no verdict. It exits 0 once both files are read, 1 when a file cannot be read (the message names which), and 2 on a usage error. A verdict needs an intent to judge against: that is `maceff_agentcad gcode check`.

### 7.1 What the Numbers Are

- The time is the slicer's own estimate, read from the file's metadata or from the estimate comment a plain export carries. It is never computed here. A file that states none shows none, and no time difference is reported.
- Objects are matched by the name the slicer gave them. An object in only one file has a row of its own, marked as such, and its difference counts it as no filament in the other file. Extrusion that belongs to no object (skirt, priming) is a row too.
- An object's size is how far its extrusion reaches along the bed's x and y and in height, the line's width included, without its supports, raft and brim. Objects whose size differs are listed, and the line says when the same three sizes lie along other axes (turned) or every side changed by one factor (scaled). Neither shows in the settings. x and y count from 0.1 mm on, the height from more than one layer. An object turned by an angle that isn't a quarter turn just has another size, and one whose sides are alike can be turned without a word. A file without feature comments gives no sizes.
- Layers that print support and nothing else (a slicer may give supports heights of their own) count as layers and make the mean layer time of 7.3 shorter; a note says how many each file has.
- Contact bands smaller than `--min-area` (1 mm2 by default, as in `maceff_agentcad gcode supports`) are left out of the band rows, and the command says how many it left out. A band count that moves only through such small bands is not a change in where supports touch.
- A file without feature comments cannot say what is support, so its support figures are unknown, not zero.
- Every difference is computed from the values shown, to their precision: subtracting the two columns gives the third.

### 7.2 Settings That Are Never Compared

Settings that hold credentials or local paths (the print-host family and the post-processing scripts) are never compared, printed or put in the record. A plain file's settings are the ones inside its configuration block. The statistics and results it writes beside the block (filament used, estimated printing time, the highest layer, where the objects sit) are not settings and are not listed as such; a file without a block is read by name, since a setting's name has no spaces.

### 7.3 Layer Time by Height Band

A layer that finishes quickly has little time to cool before the next one lands on it: interlayer bonding, warping and overhang droop get worse. How long a layer takes depends on what else is on the plate. One part alone prints each layer faster than the same part among three others. So a slice meant for production is read against a reference slice of the same part.

`maceff_agentcad gcode summary FILE` ends with a table of layer time by height band: for each band the layer count, the mean and the minimum layer time in seconds. A band is `--band-mm` tall (default: the file's height over 10, rounded up to 0.1 mm, so at most 10 bands); edges are multiples of the width from z 0, and a layer belongs to the band its top z falls in. `--json` carries it as `layer_time` (source, note, band width, total, bands). The source is always named, and `--time-source` picks it:

- `m73`: the slicer's `M73 ... R..` remaining-time lines, in any form (`P R`, or with `Q S` on the same line). R is whole minutes, so a band takes its time from the marks at its two edges (the remaining time at its first layer less that at the next band's first layer, over its layer count) and a single layer cannot be timed: `min` is not reported. A band holding several runs of layers (z went back down, as in a sequential print) is timed run by run from each run's own marks. A band spanning fewer than 3 minute steps, or without a mark at an edge, is "not resolved" (null mean in the JSON), never a zero, and has no ratio in `compare`. The note says what was found: how many lines, where the first one is, the first and last R, a missing final R0, a rise in R.
- `estimate`: the moves, distance over feedrate (travel and extrusion alike, dwells included). There is no acceleration model, so it reads short on layers of many short moves. It is good for the ratio between two slices of one part, not as a prediction of the printer's clock.
- `auto` (the default): `m73` when the file has usable lines (R changes inside the print) and the print is at least 50 minutes, else `estimate`, and the note says why (no M73 lines; only in the header; too short). The 50 minute threshold is where a whole-minute step is a few percent of a band.

`maceff_agentcad gcode compare A B` adds the same table for both files on one band width (the taller file's), with B over A and A over B per band. A band is flagged when B's mean layer time is SHORTER than A's by more than `--layer-time-factor` (default 1.5; strictly more, so equal times are never flagged and, at factor 1, any shorter B is; A over B, on the unrounded means, must exceed it). The factor is a finite number of at least 1 and `--band-mm` a finite height above 0; anything else is a usage error, exit 2. Shorter is the harmful direction: B's layers get less time to cool than the reference's did. B longer than A is never flagged, because the extra time only cools more; both ratios are still shown, and the JSON (`layer_time` in the compare record) carries `b_over_a`, `a_over_b` and `flagged` per band. Both files are read from one source: if `auto` would choose differently for them, both use the estimate and the note says so. Bands are matched by their lower edge, so compare slices of one part.

Four copies of the peg take about three times as long per layer as one, and a lone peg against the four-copy reference is flagged in every band:

```console
# recipe: fixtures
$ maceff_agentcad gcode summary fixtures/golden_pair/peg_x4.gcode.gz
  layer time by 1.4 mm band (source: estimate)
$ maceff_agentcad gcode compare fixtures/golden_pair/peg_x4.gcode.gz fixtures/golden_pair/peg_x1.gcode.gz
SHORTER in B
10 of 10 band(s) flagged
```

The other way round (the production plate has more parts than the reference) nothing is flagged:

```console
# recipe: fixtures
$ maceff_agentcad gcode compare fixtures/golden_pair/peg_x1.gcode.gz fixtures/golden_pair/peg_x4.gcode.gz
0 of 10 band(s) flagged
```

## 8 Recipes

A real slice of the peg, read, then checked against an intent that asked for finer layers than it got:

```console
# recipe: fixtures
$ maceff_agentcad gcode summary fixtures/golden_pair/peg.bgcode
70 layers to z 14.0; filament 138.33 mm (0.37 g)
$ maceff_agentcad gcode supports fixtures/golden_pair/peg.bgcode
no support touches a part
$ maceff_agentcad gcode check fixtures/golden_pair/peg.bgcode --intent fixtures/golden_pair/peg_intent.toml
# exit 1
ERROR: layer_height is 0.2 in the file; peg_intent.toml [print] layer_height asks for 0.15
1 error(s)
```

The file was sliced at 0.2 mm where 0.15 was intended: the error says which setting, both values, which table of the intent file asked for it (`[print] layer_height` here, not `[slice]`) and the likely cause. Next: re-slice from the project, and check again before it prints.

An intent file that mixes the three tables names the table that won for each key:

```console
# recipe: fixtures
$ maceff_agentcad gcode check fixtures/golden_pair/peg.bgcode --intent fixtures/golden_pair/peg_mixed_intent.toml
# exit 1
conflict: layer_height: [print] maps to '0.15', the native table says 0.2 (native kept)
ok: layer_height = 0.2, as peg_mixed_intent.toml [slice] asks.
ok: perimeters = 6, as peg_mixed_intent.toml [print] walls -> perimeters asks.
ok: brim_width = 5, as peg_mixed_intent.toml [slice.prusaslicer] asks.
ERROR: fill_density is 80% in the file; peg_mixed_intent.toml [slice.prusaslicer] asks for 40%
```

`layer_height` and `brim_width` are each asked for twice; the later table wins and the line names it (the bare `[slice]` over `[print]`, `[slice.prusaslicer]` over `[slice]`). Next: if the winner is not the table you meant, delete the other entry.

The same slice written in both formats compares equal, the plain one gzipped:

```console
# recipe: fixtures
$ maceff_agentcad gcode compare fixtures/golden_pair/peg.bgcode fixtures/golden_pair/peg.gcode.gz
filament used (mm)         138.33  138.33     0.00
layers                         70      70        0
```

## 9 Constraints to Probe

- A plain file that lost its end is told by its last lines only: `maceff_agentcad gcode check FILE` on the first half of a sliced text file says so and exits 1 (tests/test_cut_short.py probes it at every line); a gap in the middle is not seen.
- A plain G-code file may be gzipped: `maceff_agentcad gcode summary FILE` unpacks it by its first bytes, and refuses one that starts like gzip and does not unpack.
- A project saved by another program is named first: `maceff_agentcad gcode check PROJECT.3mf` prints the `written by` warning when the stamp's md5 differs (tests/test_stage_stamp.py), and says nothing for an untouched or unstamped project.
- Without an intent there is no verdict: `maceff_agentcad gcode check FILE` lists the file's key settings and says no intent was declared; `--project` or `--intent` gives it one, and an intent file that cannot be read is refused by its flag.
- The printer's checks need a printer to compare with: `maceff_agentcad gcode check FILE --printer NAME` names one, and without it the check says "no printer to compare with" when the intent names none and the file's model matches no registry printer (section 13).
- Retraction is read only from the slicer's own moves: `maceff_agentcad gcode check FILE` counts a retraction in the start or end G-code apart ("1 in custom G-code (start or end) not counted") and compares none of it; `tests/test_gcode_retraction.py` probes the peg's start G-code retraction.
- A firmware retraction has no length in the file: `maceff_agentcad gcode check FILE` on a file with `G10`/`G11` counts them and says "not checked: firmware retraction" (the length and speeds are set by `M207`/`M208` in the firmware); `tests/test_gcode_retraction.py` probes it.
- A ramping lift has no single height: `maceff_agentcad gcode check FILE` on a file with `travel_ramping_lift = 1` reports the range of lifts and judges only that none exceeds `travel_max_lift`; `retract_lift` is not compared then.
- A speed the slicer writes is not the speed the printer moves at when it exceeds the file's own limit: `maceff_agentcad gcode check FILE` warns when `retract_speed` or `deretract_speed` exceeds the E of the file's `M203` line in effect at each move, from the line that sets it on, and names that line (PrusaSlicer 2.9.6 wrote `F9000` for 150 mm/s under `M203 ... E100`); moves with no `M203` E limit before them get a `not checked:` note, since only the firmware knows its limit then, and so does `M203 E0`, which is not read as a limit. `tests/test_gcode_retraction.py` probes the peg with the line removed, with `E200`, with `E0`, and with the line moved after the tenth retraction.
- `machine_limits_usage` says whether the slicer writes the limits, not whether the printer obeys them: `maceff_agentcad gcode check FILE` reads an `M203` line in any file. PrusaSlicer 2.9.6's `--help-fff` says only "How to apply the Machine Limits (emit_to_gcode, time_estimate_only, ignore; default: time_estimate_only)"; sliced here with `time_estimate_only` and with `ignore`, it wrote no `M203` line, so a line in such a file likely came from custom G-code, an edit, or a slice with other settings, and the warning says so. Each capping `M203` line is named with the retractions it governs (tests/test_gcode_retraction.py).
- What the reader cannot split is not compared: `maceff_agentcad gcode check FILE` says `not checked:` for a file without `;LAYER_CHANGE` comments, one whose compared moves change tool (`T1`), a setting given per extruder with different numbers (`retract_length = 0.7,1.2`, not `0.7, 0.70`), and the lift when any compared move is made under `G91`. A tool line or a `G91` in the start or end G-code does not count; `tests/test_gcode_retraction.py` probes each on an edited copy of a real slice.
- A setting that does not read is said, not skipped: `maceff_agentcad gcode check FILE` prints `not checked: <key> is absent` or `not checked: <key> is unreadable: <value>` (`0.7mm`, `abc`, `nan`) for each setting it would compare; a 3MF says `not checked: a 3MF holds no moves`.
- Supports are found only where the slicer labelled them: `maceff_agentcad gcode supports FILE` names the contact distance it used.
- Layer time has a named source: `maceff_agentcad gcode summary FILE --time-source m73` says the lines are missing when a file has none, and `auto` falls back to the estimate on a print under 50 minutes (tests/test_gcode_layertime.py probes the order and the threshold).
- Whole-minute M73 steps cannot time a short band: `maceff_agentcad gcode summary FILE --time-source m73` on the golden peg prints every band as not resolved; that is why `auto` does not use it there.
- The estimate has no acceleration: compare its total with the time the file states (`maceff_agentcad gcode compare A B` shows both) before reading an absolute figure.
- The flagged direction is B shorter than A by more than the factor, default 1.5: `maceff_agentcad gcode compare A B --layer-time-factor 1.2` moves the line, and the reverse comparison flags nothing (tests/test_gcode_layertime.py).

## 10 Integration with Other Policies

- `maceff-agentcad-start`: where reading a slice sits on the way to a print.
- `maceff-agentcad-session`: a finalized project's print manifest lists the sliced files found among its exports, with a toolpath page for each, and carries the project's `[slice]` intent.
- `maceff-agentcad-policies`: how this policy is found and read.

## 11 Anti-Patterns

- **A clean check without intent**: no `[print]` or `[slice]` intent means no verdict, not a passing one.
- **Bed coordinates as part coordinates**: without placement, a band's x and y say where on the plate it is, not where on the part.
- **Trusting a summary that disagrees with the file's stated total**: the disagreement is the first finding.
- **Reading past a failed checksum**: `--no-verify` is for inspecting damage, not for silencing it.
- **Taking a settings difference for the cause of a result difference**: the list shows what the two files carry. A result can move through a setting that did not change (the part moved, the model changed), and a setting that changed may do nothing for this part.
- **Comparing slices of differently named parts**: objects are matched by name, so two slices that name their parts differently share no object and every row reads "only in" one file. Compare slices of the same part.
- **Using a difference from a file that contradicts itself**: when a file's own filament total and the total it states disagree, the comparison says so. Settle that before using any number from that file.

## 12 Evolution and Feedback

This policy ships with maceff-agentcad and changes with the commands it governs; a change to a gcode command's behaviour updates this policy in the same pull request.

## 13 The Printer's Own Checks

A Prusa printer reads a few lines near the start of the G-code and warns before it heats, at the printer. `maceff_agentcad gcode check` reads the same lines first, from plain or binary files, and says what the printer will say:

- `M862.1 P0.4 A1 F0`: the nozzle diameter (`P`), whether the filament is abrasive and needs a hardened nozzle (`A`), whether the nozzle is a high-flow one (`F`). Older files lack `A` and `F`.
- `M862.3 P "MK4"`: the printer model.
- `M862.5` (the G-code level) and `M862.6` (a firmware feature the file needs, one line each) are read but not compared.

The file is compared with a registry printer (`maceff-agentcad-printers`). The printer is, in order: the one named by `--printer`; the intent file's own `[print] printer_profile` (a printer's label or name; the default profile a project carries without saying so does not count); the printer whose model matches the file's `M862.3` model (or `printer_model`), the one whose nozzle also matches when several do. The line `printer: NAME (where defined), why` says which was used. When none can be, the check says `no printer to compare with` and compares nothing; a resin printer has no `M862` lines to compare.

Each comparison names both sides: `the G-code's M862.1 line` for what the file says and `the printer registry (NAME, where defined)` for what the registry says.

- Nozzle diameter and model: a difference is an error (the printer would refuse the file), a match is ok. The model is compared only when the registry printer sets `model`; without it the check prints `not checked: model` (the printer's name still serves to choose it). A file's code may add letters to the registry's (`MK4IS` and `MK4S` match `MK4`) but not digits or dots (`MK3.5` is not `MK3`). Whether the firmware accepts the same variants is not known here.
- High flow (`F`, else the slicer's `nozzle_high_flow`) and hardened nozzle (`A1`): compared with the registry's `nozzle_high_flow` and `nozzle_hardened`. A difference, or `A1` on a printer whose nozzle is registered as not hardened, is an error. The registry fields default to unknown (the built-in MK4 does not claim either), and unknown is not a verdict: the check prints `not checked: hardened nozzle` and goes on. Set the fields in a `[printers.NAME]` table to turn the notes into checks.
- The abrasive flag against the material: the flag (`A`, else the slicer's `filament_abrasive`; a list for several extruders reads as true when any item is 1, and the finding names the extruder) is compared with the intent: `[print] abrasive = true` or `false` when it is stated, else what the name in `[print] material` suggests, and the warning then says that it is a guess. `A1` for a material that is not abrasive (ASA, TPU, PLA) is a warning naming the flag, the slicer's key and the material: the printer will warn about the nozzle for a filament that does not need one, and a wrong flag is usually a filament profile left from another spool. `A0` for an abrasive material (`PETG-CF15`, `PA6-GF30`) is a warning too, since the printer will not warn. `A` and `filament_abrasive` disagreeing is a warning of its own. A project that states neither, or a file that states neither flag, gets a note, not a verdict.
- Which materials read as abrasive when `[print] abrasive` is not stated: the name is split into words and numbers, and these words count: `cf` and `gf` (also `cfk`, `gfrp`, ... and joined to digits or after a hyphen, as in `PETG-CF15`, `PA11CF`), `carbon`, `abrasive`, `kevlar`, `aramid`, `glass` followed by `fiber`, `fibre`, `filled` or `reinforced` (a bare `glass` is a colour), `glow` and `mineral`. `steel`, `bronze`, `brass`, `copper`, `metal`, `marble`, `stone` and `ceramic` count beside `fill` or `filled`; alone they may be a colour (`PLA Brass`), and the file gets a note that asks for `[print] abrasive`, not a verdict. A word after `non`, `not`, `no` or before `free` does not count (`non-abrasive PLA`, `carbon-free`). Whole words only: `Polycarbonate` is not a carbon fill. Fills not in the list (wood, silk, other pigments) read as not abrasive, so a mismatch there is not reported.
- A line that does not read is told, never dropped: `M862.1P0.4A1`, lower case, indented, line-numbered (`N12`) and checksummed (`*57`) lines read; a known line with no numeric nozzle, no `P`, a flag that is not 0 or 1, or stray text gives `printer checks: not read: LINE: why`. Two lines of one kind that disagree (`M862.1 P0.4` then `M862.1 P0.6`) are told, and the last wins; a per-tool `T` word is not read as a tool.
- Which printer is used when several match: the one whose nozzle also matches, then the first in registry order, and the `printer:` line names the others (`also matches mk4b; name one with --printer`). An intent whose `printer_profile` names no registry printer (a slicer profile name such as `Original Prusa MK4 Input Shaper 0.4 nozzle` is usual) says so and falls back to the file's model. A broken `printers.toml` is named, with its error, in a `not checked` note.

A real slice of a 6 mm cube made for a 0.6 mm nozzle, checked against the MK4 the registry knows (0.4 mm):

```console
# recipe: fixtures
$ maceff_agentcad gcode check fixtures/golden_pair/cube_nozzle06.gcode.gz
# exit 1
printer: mk4 (built in), the file's model MK4
ERROR: nozzle: the G-code's M862.1 line says 0.6 mm; as the printer registry (mk4, built in) says, the nozzle is 0.4 mm. The printer will refuse the file at start. Fix: slice with the printer profile of the installed nozzle, or correct nozzle_mm in the registry if the nozzle was changed.
ok: model: the G-code's M862.3 line says MK4, as the printer registry (mk4, built in) says.
```

The error is the one the printer would raise, found before the file is sent. Next: re-slice with the installed nozzle's profile, or, if the nozzle was changed, correct `nozzle_mm` in the project's `[printers.mk4]` table.

The golden peg was sliced for an abrasive-flagged filament profile while its intent says ASA:

```console
# recipe: fixtures
$ maceff_agentcad gcode check fixtures/golden_pair/peg.bgcode --intent fixtures/golden_pair/peg_intent.toml
# exit 1
printer: mk4 (built in), the file's model MK4
not checked: hardened nozzle
warning: abrasive filament: M862.1 A1 (filament_abrasive = 1 in its configuration) marks the filament abrasive; [print] material says ASA, which is not abrasive as far as its name tells ([print] abrasive = true or false would state it).
```

Next: look at the filament profile's `filament_abrasive` setting and re-slice; to turn the `not checked` into a verdict, declare `nozzle_hardened` for the printer (`maceff-agentcad-printers`, section 3).

## 14 Retraction Read Back

`maceff_agentcad gcode check` also reads the retractions the moves actually make, from plain, gzipped or binary files alike, and reports them beside the values the file's own configuration block says it was sliced with. It needs no intent: the configuration is the claim and the moves are the evidence.

- Other legal spellings read the same: numbered lines with checksums, lines without spaces or with more of them, small letters, `G01` for `G1`, `X+10`, remarks in round brackets, inches (`G20`), relative moves (`G91`). Where a file has moves and no filament is read from any, `maceff_agentcad gcode summary FILE` warns (with `--json`, `unread` is true): it lays none, or its spelling is not known here. `M82` and `M83` alone say whether E is relative, as Klipper has it; a Marlin printer takes `G90` and `G91` for E too, and slicers write `M83` after them.
- Which moves count: a retraction begins at a move that pulls filament back (negative E) or at a firmware `G10`. The negative-E moves that follow it belong to it until the next positive E, whether or not they move in XY: a wipe retracts while it moves, so a wiping retraction is summed over its stationary part and its wipe moves. That positive E is the de-retraction when it does not move in XY (the slicer's prime). With `;LAYER_CHANGE` comments in the file, moves before the first one (the start G-code, which on the MK4 retracts 2 mm of its own) and moves under `;TYPE:Custom` (the end G-code) are custom G-code: counted apart, never compared. A wiping retraction comes in two layouts, both summed: on the wipe slice below, 33 of 61 retract 0.84 mm standing still and finish the remaining 0.36 mm along the wipe; the other 28 wipe a shorter path (0.06 to 0.09 mm of filament) and retract the rest standing still after `;WIPE_END`. The record counts that remainder as `after_wipe`, and the wipe finding says how many took each layout.
- What is read: the count (and how many began at a layer change, and how many were primed again: the last one, before the end G-code, never is), each retraction's length, the part made standing still before the wipe, the retract speed (the F of its first stationary retracting move; F is mm/min, the settings are mm/s), the de-retraction's length and speed, the restart extra (de-retraction minus retraction), and the lift (the highest Z between retraction and de-retraction, above the Z it primes at). One `retraction: read from the moves:` line says all of it, with a distribution (`varies: 0.7 mm x67, 0.9 mm x5`) where values differ.
- What it is compared with: `retract_length`, `retract_speed`, `deretract_speed`, `retract_restart_extra`, `retract_lift`, and `wipe` with `retract_before_wipe`, for the first extruder; a filament profile's `filament_<key>` override wins when it is set (`nil` is unset), and the finding names both. A `deretract_speed` of 0 means the retract speed: PrusaSlicer 2.9.6's `--help-fff` says of it "If left to zero, the retraction speed is used.", and the finding says so. With `travel_ramping_lift = 1` the lift ramps along the travel and "may not be reached if the next position is close to the old one" (the same help, of `travel_max_lift`), so the lifts are reported as a range and judged only against `travel_max_lift`; a layer change whose ramp ends at the new layer's Z has no lift above it. With a direct lift every lifted retraction must lift `retract_lift`; retractions without a lift are counted, since `retract_lift_above` and `retract_lift_below` limit it to a Z range.
- Rounding: agreement is within what the slicer writes, which is E to 5 decimals (a wiping retraction sums a few of them: 0.0002 mm), F in mm/min (half a mm/min), Z to 3 decimals (two of them in a lift: 0.001 mm) and the before-wipe share to half a percent.
- Verdicts: agreement is `ok:`, and its sentence prints what was measured (rounded as the slicer writes it) beside the configured value, so `retract_speed = 35.008` reads "72 retractions at 35 mm/s (F2100), as the file's configuration says (retract_speed = 35.008)"; a disagreement is a `warning:` that says how many are within the rounding of the configured value, what the others measure (a short prime reads "pushing 0.2 mm less than the retraction"), and a possible cause (the file may have been edited or post-processed after slicing, or its configuration block may come from another slice), with a `Fix:`. A cause is offered only where the reader can measure: what it cannot (below) is `not checked:`. Retractions where `retract_length = 0`, a wipe where `wipe = 0` (or none where `wipe = 1`), lifts where `retract_lift = 0`, and a configured speed above the E of the file's own `M203` line in effect at the move (mm/min when `gcode_flavor = reprapfirmware`), which the sentence quotes with its line number and the count of moves it caps, are warnings too. Nothing here is an error: the exit status is the settings check's and the printer checks'.
- Not compared, and said: a file with no configuration block (`not checked: the file carries no slicer configuration`); firmware retraction (`G10`/`G11`, or `use_firmware_retraction = 1`: the length and speeds are the firmware's `M207`/`M208`); a configured `retract_length` with no retraction in the moves (perhaps no travel long enough; the file may also have been edited); a setting that is absent or does not read as a finite number (`not checked: retract_lift is unreadable: junk`); a 3MF, which holds no moves; a retract speed when every retraction is made while wiping; a file without `;LAYER_CHANGE` comments (its start G-code's own retractions cannot be told from the slicer's); a file whose compared moves change tool (`T1` and up: retraction is set per extruder and the moves are not split by tool; a tool line in the start G-code does not count); a setting whose list holds different numbers per extruder (`retract_length = 0.7,1.2`; equal numbers such as `0.7, 0.70` are compared); the lift when any compared move is made under `G91` (relative positioning; a `G91` in the end G-code does not count); and the machine limit for moves with no `M203` E line before them, or under `M203 E0`. `--json` carries each finding (rule `retraction`, its key, the value found and the configured one, and the sentence); the `retraction:` lines go to stderr with the other notes.

An intent's `[slice]` table may still state `retract_length` and the rest by their PrusaSlicer names: the settings check (section 4) compares the intent with the configuration, and this read compares the configuration with the moves.

The real peg, in either encoding, retracts as it was set to:

```console
# recipe: fixtures
$ maceff_agentcad gcode check fixtures/golden_pair/peg.bgcode
retraction: read from the moves: 72 retractions (70 at layer changes, 71 primed again); length 0.7 mm; retract 35 mm/s; de-retract 25 mm/s; lift 0.048 to 1.5 mm; 1 in custom G-code (start or end) not counted
ok: retraction length: 72 retractions of 0.7 mm, as the file's configuration says (retract_length = 0.7).
ok: retract speed: 72 retractions at 35 mm/s (F2100), as the file's configuration says (retract_speed = 35).
ok: deretract speed: 71 de-retractions at 25 mm/s (F1500), as the file's configuration says (deretract_speed = 25).
ok: retraction lift: 2 lifts from 0.048 to 1.5 mm
$ maceff_agentcad gcode check fixtures/golden_pair/peg.gcode.gz
retraction: read from the moves: 72 retractions (70 at layer changes, 71 primed again); length 0.7 mm; retract 35 mm/s; de-retract 25 mm/s
```

Seventy of the 72 retractions are the layer changes of a 14 mm peg in 0.2 mm layers; their ramps end at the next layer's Z, so only two lift above it. Next: nothing to fix; a `warning:` here on a file sliced from the project means something rewrote its moves.

A slice made with wipe on (`retract_before_wipe = 70%`), a 1.2 mm retraction and 0.1 mm restart extra:

```console
# recipe: fixtures
$ maceff_agentcad gcode check fixtures/golden_pair/retract_wipe.gcode.gz
retraction: read from the moves: 62 retractions (15 at layer changes, 61 primed again); length 1.2 mm; retract 40 mm/s; de-retract 30 mm/s; restart extra 0.1 mm
ok: retraction length: 62 retractions of 1.2 mm, as the file's configuration says (retract_length = 1.2).
ok: restart extra: 61 de-retractions pushing 0.1 mm more than the retraction
ok: wipe: 61 wiping retractions with 70% before the wipe, ... 1 retraction does not wipe
```

Every retraction sums to the configured 1.2 mm in one of two layouts: 33 retract 0.84 mm standing still and 0.36 mm along the wipe; 28 retract 0.84 mm standing still, a shorter wipe, and the rest (0.27 to 0.30 mm) standing still after `;WIPE_END`. The first, after the purge line, has no printed path to wipe along. Next: compare the de-retraction's extra 0.1 mm with the blobs at seams before raising it.

## 15 On the Bed

PrusaSlicer refuses a part that leaves the bed. Of a brim, a skirt or a support that does, it says nothing, and slices the file. `maceff_agentcad gcode check FILE` reads every extrusion back and compares it with the `bed_shape` the file was sliced with; it needs no intent. A line whose middle is more than 0.05 mm outside is an `ERROR:` (exit status 1), one for each kind of line, with how far past which side: "Skirt/Brim is laid outside the bed: 4.6 mm past the left, 4.6 mm past the right". When everything is on the bed, one `ok:` line says that.

What the start and end G-code push out is left out (the lines under `;TYPE:Custom`, and what comes before the first layer): a printer's purge line belongs beside the bed. Nothing is checked, and a `not checked:` line says why, for a file without `;TYPE:` comments, which cannot tell a purge line from the print, and for one whose configuration carries no `bed_shape`. A 3MF project holds no lines.

`maceff_agentcad stage` keeps the room a brim, a raft or a skirt needs (`maceff-agentcad-print-intent`), so an error here on a staged plate is a skirt it warned about, a minimum skirt length, the point a raft grows beside a corner of its part, or a support that leans out: put fewer parts on the plate, or change that setting.
