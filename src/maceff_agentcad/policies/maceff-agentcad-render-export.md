# Render and Export: A Single Look and a Single File

**Type**: Capability Policy (rendering and export)
**Scope**: Any agent or person rendering or exporting a source outside a design session
**Status**: ACTIVE
**Commands**: maceff_agentcad render, maceff_agentcad export

## Purpose

Most design work runs in a session, which keeps every iteration and compares each with the last. Sometimes one look or one file is all that is needed: a quick render of a source someone sent, an STL of a finished program, a plate of test pieces that differ in one dimension. `maceff_agentcad render` and `maceff_agentcad export` do that on any source, with the engine its project names. This policy says what each produces, where, how a variant plate is made, and when a session is the better tool.

## Reaching for It

- One look at a source someone sent, or at a knob's effect, with nothing to keep: `maceff_agentcad render`.
- One file of a finished program (STL for a slicer, STEP for another CAD tool): `maceff_agentcad export`.
- A plate of one feature at several values, to find a material's real clearance: `maceff_agentcad export --variants`.
- Anything that will be iterated: a session instead (`maceff-agentcad-session`), which compares each attempt with the last.
- Measuring a width, a section or a knob's effect on a build123d or STEP part: the probes (`maceff-agentcad-probe-inspect`).

## CEP Navigation Guide

**1 Rendering a Source**
- What does a render produce, and where?
- Which views and size does it use, and which engine?
- What does the report show?

**1.1 When a Session Is the Better Tool**
- What does a lone render not give that an iteration does?

**2 Exporting a Source**
- Which formats can be written, and where does the file go?

**2.1 Variant Plates**
- How is one file written per value of a parameter?
- What is a variant plate for?

**3 Recipes**
- What does a quick look, with its report, look like as commands?
- How is a clearance plate written?

**4 Constraints to Probe**
- Which limits of a render or an export are found by a command first?

**5 Integration with Other Policies**
- Which policies govern what a render shows and what an export becomes?

**6 Anti-Patterns**
- Which uses of a lone render or export mislead?

**7 Evolution and Feedback**
- How does this policy change?

=== CEP_NAV_BOUNDARY ===

## 1 Rendering a Source

`maceff_agentcad render SOURCE` renders the source to one PNG per view in `output/` beside the source, or in the folder `-o`/`--output-dir` names, and prints each image's path and what the engine measured. The engine is `-e`/`--engine`, else the one named by the nearest `maceff-agentcad.toml` from the source's folder upward (whose `[engine.<name>]` settings it also takes) when that engine reads this source, else the engine the source is for: a `.scad` file is OpenSCAD's, a `.py` file goes to the engine whose package it imports. A `.py` file that imports neither, or both, asks for `--engine`. `-v`/`--views` picks camera presets (default `iso`, `front`, `top`, `right`), `-s`/`--size` the image size in pixels (one number, 16 to 16384, default 1024), and `-D`/`--define VAR=VAL` (repeatable) overrides a parameter. Before anything runs, exit 2 refuses a `-D` without `=`, a `-D` name the source does not have (where the engine can read the names without running the source: the parameters of a Python source's `build()`, the variables an OpenSCAD file assigns at top level; a file that includes another, or a `build()` that takes any keyword, is passed on), and an `--engine` that reads another kind of file than the source; each message names the flag. A render fails, with exit 1, when the source is missing, the engine is not available, or the engine reports the render failed.

`--report` prints the measured report instead of the raw metadata: the tray an iteration prints, with values but no changes (there is no previous iteration), and its warnings on stderr.

`--exact`, on `render` and on `export`, gives a VoxelCAD part flat faces and sharp edges for this one run (`maceff-agentcad-engines`, section 5); an engine without the setting refuses it with exit 2.

### 1.1 When a Session Is the Better Tool

A lone render keeps no history: nothing compares it with the previous attempt, so the tray's change lines are absent and a source edit that changed nothing measurable goes unnoticed. It also takes neither the project's `[output] default_views` nor its `image_size`. For an OpenSCAD source the render measures only the facet count, because OpenSCAD's geometry is measured from an exported mesh, which an iteration makes and a lone render does not. Use `render` for one look; use a session (`maceff-agentcad-session`) for anything that will be iterated.

Every render is still subject to the render gate: open the images and say what they show before acting on them or sending them on.

## 2 Exporting a Source

`maceff_agentcad export SOURCE` writes the source as STL, or as the format `-f`/`--format` names, or as the one the extension of the output path names (`-o part.step`); the two disagreeing is refused, as is an extension of a format the engine doesn't write (`-o part.obj`); `maceff_agentcad info` lists the formats each engine writes, and a format the engine cannot write is refused before anything runs, naming `--format` and that list (exit 2). The file goes beside the source with the format's extension, or to `-o`/`--output`; an output path with no extension, or one that names no format, is given the format's, and a folder gets the file under the source's name. The engine is chosen as for a render (`-e`/`--engine`), and `-D`/`--define VAR=VAL` overrides parameters: those of the program's `build()`. A program without one has none, and is refused with exit 2 instead of being written unchanged. It prints the path, the format, the facet count where it applies and the time, and the number of solids where the part is in several, and exits 1 on failure. A Python program that fails is reported with the file and line it failed at.

### 2.1 Variant Plates

`--variants KNOB=v1,v2,...` writes one file per value of one parameter, each with the value in its name: `part_clearance-0p2.stl` for `clearance=0.2` (a dot becomes `p`), on top of any `-D` overrides. Each line printed gives the value, and the file's volume where the engine measured one. A malformed specification exits 2, as does a knob the source has no parameter for (named as for `-D`, section 1); a value that fails to export makes the command exit 1 after the others are written.

A variant plate is how a material's real clearance is found: print the same mating feature at several clearances side by side and keep the one that fits. As-printed is not nominal, and a single print at the nominal clearance says nothing about the margin either way.

## 3 Recipes

A quick look at a knob's effect, with the measured report rather than the raw metadata:

```console
# recipe: examples
$ maceff_agentcad render examples/j_hook/source/j_hook.py --views iso --report -o look
Report:
bbox       [35.6, 6.2, 33.5]
counts     solids 1, faces 10
valid      True
Rendered 1 view(s)
$ maceff_agentcad render examples/j_hook/source/j_hook.py -D reach=40 --views iso --report -o look_reach40
bbox       [45.6, 6.2, 33.5]
counts     solids 1
```

The box grew by the 10 mm the knob added and the part stayed one solid; the two images are then opened and compared (section 1.1). Next: if the change is wanted, iterate it in a session.

A clearance plate: one file per peg diameter, each with the value in its name and its volume, ready to print side by side.

```console
# recipe: examples
$ maceff_agentcad export examples/j_hook/source/j_hook.py --variants peg_d=6.0,6.2,6.4 -o plate.stl
Exported: ...plate_peg_d-6p0.stl (peg_d=6.0, volume 1384)
Exported: ...plate_peg_d-6p2.stl (peg_d=6.2, volume 1397)
Exported: ...plate_peg_d-6p4.stl (peg_d=6.4, volume 1411)
$ maceff_agentcad export examples/j_hook/source/j_hook.py --variants peg_dia=6.0,6.2
# exit 2
Error: --variants peg_dia: j_hook.py has no such parameter
```

The volume rises with the peg, by 13 then 14 mm^3: a little more each step, as the peg's section grows with the square of its diameter, which says each file differs only in the peg. Next: print them, keep the one that fits, and write its value into the source.

## 4 Constraints to Probe

- Where a command may write is looked at before it works: `maceff_agentcad export SOURCE -o PLACE`, and every other command with `-o`, `--png` or `--artifact`, refuses a place it can't write to, a file where it needs a folder and a folder where it needs a file (exit 2, `tests/test_outputs.py` probes each command). A missing folder is made. A disk that fills up later is one line, exit 1, and leaves no cut-off file: each file is written in a hidden folder beside its place and takes its name when it is whole, so an earlier file of that name stays until then (`tests/test_whole_files.py`). An STL is held against the number of triangles in its head, since a slicer may print one that is cut short.
- A `-D` or `--variants` name must be a parameter the source has: `maceff_agentcad render SOURCE -D name=value` refuses a misspelt name with exit 2 before anything runs and lists the names it has.
- A format is written only by the engines that list it: `maceff_agentcad info` lists each engine's formats, and `maceff_agentcad export SOURCE -f FORMAT` refuses another with that list.
- An OpenSCAD render measures only its facets: `maceff_agentcad render SOURCE --report` prints `n/a` for its box and volume; `maceff_agentcad export SOURCE` writes the mesh, and a session measures it.
- A lone render keeps no history to compare against: `maceff_agentcad session iterate` is where the change lines come from.

## 5 Integration with Other Policies

- `maceff-agentcad-start`: where a quick look sits among the goals.
- `maceff-agentcad-probe-inspect`: measuring what a render cannot show.
- `maceff-agentcad-engines`: the engines, their formats and their settings.
- `maceff-agentcad-session`: iterating a design, the tray and the render gate.
- `maceff-agentcad-print-intent`: what an exported part needs before it is staged for a printer.
- `maceff-agentcad-policies`: how this policy is found and read.

## 6 Anti-Patterns

- **Iterating with lone renders**: each look is unrelated to the last; nothing tells you the edit did not land.
- **A render reported unseen**: a render that was not looked at is not evidence.
- **One clearance printed and called the fit**: print a variant plate when the fit depends on the material.

## 7 Evolution and Feedback

This policy ships with maceff-agentcad and changes with the render and export commands; a change to either updates this policy in the same pull request.
