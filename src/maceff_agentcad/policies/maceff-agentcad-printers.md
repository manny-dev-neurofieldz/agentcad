# Printers: What Each Machine Can Make

**Type**: Capability Policy (print readiness)
**Scope**: Any agent or person choosing the printer a part is judged against, or adding one
**Status**: ACTIVE
**Commands**: maceff_agentcad printers

## Purpose

A design rule means nothing without the machine it is for: a wall that prints on a resin printer fails on a 0.4 mm FDM nozzle, and a part that fits one bed overhangs another. maceff-agentcad keeps a registry of printers, each naming its process, its build volume and, for FDM, its nozzle, with the process defaults QC applies when nothing closer to the part sets a limit. This policy says what the registry holds, how a printer is added, and how to read the defaults.

## Reaching for It

- Which printers QC and staging know, with their build volumes and process: `maceff_agentcad printers`.
- A printer of your own: a `[printers.NAME]` table in the project, or `printers.toml` in the user config folder (section 2).
- What a printer host (the machine's own server) holds: `maceff_agentcad printer` (`maceff-agentcad-printer-hosts`), a different command for a different thing.

## CEP Navigation Guide

**1 The Registry**
- Which printers are known without any configuration?
- Where else do printers come from, and which source wins?
- How is the registry listed?

**2 Process Defaults**
- Which limits does each process set by default?
- How are the defaults named in a finding?

**3 Adding a Printer**
- What does a printer table hold?
- What happens to a table that cannot be read?

**4 Printers from a Sliced File**
- Which settings of a sliced file describe its printer?
- Which registry fields does `gcode check` compare with the file's `M862` lines, and what does an unset one mean?

**5 Recipes**
- How are the known printers listed?

**6 Constraints to Probe**
- Which limits of the printer registry are found by a command first?

**7 Integration with Other Policies**
- Which policy uses the registry?

**8 Anti-Patterns**
- Which uses of the registry mislead?

**9 Evolution and Feedback**
- How does this policy change?

=== CEP_NAV_BOUNDARY ===

## 1 The Registry

Two printers are built in: `mk4`, the Original Prusa MK4 (FDM, 0.4 mm nozzle, 250 x 210 x 220 mm), and `form3`, the Formlabs Form 3 (resin, 145 x 145 x 185 mm).

More come from `printers.toml` in the maceff-agentcad user config folder (`$XDG_CONFIG_HOME/maceff-agentcad`, else `~/.config/maceff-agentcad`) and from a project's `[printers.<name>]` tables in its `maceff-agentcad.toml`. The built-ins come first, then the user file, then the project; a later source replaces an earlier printer of the same name, so a project can describe its own MK4 without touching anyone else's. Every printer records where it was defined. A name in the user file outside `[printers.<name>]`, and a key that looks like a misspelt one, is named in a warning.

`maceff_agentcad printers` lists the registry as seen from the current folder's project: name, label, process, nozzle, build volume and source. `--json` adds each printer's process defaults. When that project's file has a mistake, the command names it and lists the other printers without the project's.

## 2 Process Defaults

- FDM: a minimum wall of two extrusion lines and a minimum feature of one, a line being 1.125 times the nozzle (0.45 mm for a 0.4 mm nozzle, so walls of 0.9 mm); overhangs to 45 degrees; bridges to 10 mm.
- Resin: a minimum wall of 0.4 mm and a minimum feature of 0.3 mm.

A finding names these as `process default (fdm, 0.4 mm nozzle)` or `process default (resin)`. They are starting points, not the machine's limits: a project that knows better sets its own in `[qc] limits` (`maceff-agentcad-qc`, section 2).

## 3 Adding a Printer

A table holds `label`, `process` (`fdm` or `resin`), `build_volume = [x, y, z]` in mm and, for FDM, `nozzle_mm`:

```
[printers.xl]
label = "Large FDM printer"
process = "fdm"
build_volume = [360, 360, 360]
nozzle_mm = 0.6
```

Three optional keys say what the printer's firmware is told about; `gcode check` compares them with the sliced file's `M862` lines (`maceff-agentcad-gcode`, section 13):

```
[printers.mk4]
label = "Original Prusa MK4"
process = "fdm"
build_volume = [250, 210, 220]
nozzle_mm = 0.4
nozzle_hardened = true       # a hardened nozzle is fitted: abrasive filament (A1) is fine
nozzle_high_flow = false     # a standard nozzle: a file written for a high-flow one (F1) is an error
model = "MK4"                # the name the slicer writes in M862.3; a file's MK4IS and MK4S match, MK40 does not
```

Left out, `nozzle_hardened` and `nozzle_high_flow` are unknown, and `gcode check` says `not checked` for them instead of guessing; `model` left out means unknown too: a file's model is then not compared (`not checked: model`), though the printer's name still serves to choose it. A value that is not `true` or `false` is reported like any malformed table key. The built-in MK4 does not claim a hardened or high-flow nozzle either way: people swap them.

A table with an unknown process or a malformed build volume is reported on stderr, naming the table and the key, and skipped; the rest of the registry still loads.

## 4 Printers from a Sliced File

A slicer's printer configuration describes a printer too: the bed from `bed_shape` (its corner points), the height from `max_print_height`, the nozzle from `nozzle_diameter`. A sliced file carries all three in its embedded configuration, so the printer a file was sliced for can be compared with the one the part was judged against. The file's `M862.1` and `M862.3` lines (nozzle, abrasive, high flow, model) are compared with the printer's registry entry by `maceff_agentcad gcode check`; `maceff_agentcad printers --json` shows the fields it uses (`nozzle_mm`, `nozzle_hardened`, `nozzle_high_flow`, `model`).

## 5 Recipes

The printers built in, before any user or project table adds one:

```console
# recipe: empty
$ maceff_agentcad printers
mk4        Original Prusa MK4 (fdm, 0.4 mm nozzle), 250 x 210 x 220 mm; built in
form3      Formlabs Form 3 (resin), 145 x 145 x 185 mm; built in
```

Each line says where the printer was defined (`built in`, a user file, a project). Next: `maceff_agentcad printers --json` gives each printer's process defaults, which QC's limits come from.

```console
# recipe: empty
$ maceff_agentcad printers --json
"name": "mk4"
"process": "fdm"
"build_volume": [
```

The record is what QC and staging read: the build volume the bed check uses, the bed origin, and the process whose defaults set the limits.

## 6 Constraints to Probe

- A printer named by a project must exist in one of the layers: `maceff_agentcad printers` lists every printer the current folder can see, with the layer it came from.
- A hardened or high-flow nozzle is unknown until a table says: `maceff_agentcad printers --json` shows `"nozzle_hardened": null` for a printer that does not, and `maceff_agentcad gcode check` then prints `not checked` for it.
- A process default is a default, not a measurement of your machine: `maceff_agentcad printers --json` shows the defaults QC will use; set your own in a `[printers.NAME]` table.

## 7 Integration with Other Policies

- `maceff-agentcad-start`: where printers sit on the way to a print.
- `maceff-agentcad-qc`: judges a part against a printer from this registry.
- `maceff-agentcad-policies`: how this policy is found and read.

## 8 Anti-Patterns

- **The default printer by accident**: a project judged against the MK4 because nothing named its printer; set `[qc] printer`.
- **Defaults read as the machine's limits**: process defaults are generic; a material or nozzle that does better or worse belongs in the project's limits.
- **Editing a built-in in place**: replace it by name in the user file or the project, where the change is visible.

## 9 Evolution and Feedback

This policy ships with maceff-agentcad and changes with the command it governs; a change to the registry, its sources or its defaults updates this policy in the same pull request.
