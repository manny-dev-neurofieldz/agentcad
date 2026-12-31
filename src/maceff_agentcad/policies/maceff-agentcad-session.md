# Design Sessions: the Iterate, Look, Record Loop

**Type**: Capability Policy (design loop)
**Scope**: Any agent or person designing a part with maceff-agentcad
**Status**: ACTIVE
**Commands**: maceff_agentcad session start, maceff_agentcad session iterate, maceff_agentcad session reopen, maceff_agentcad session tag, maceff_agentcad session note, maceff_agentcad session finalize, maceff_agentcad session status

## Purpose

A design session is maceff-agentcad's unit of design work: a numbered sequence of iterations of one part, each rendered and measured, with notes, frozen tags for review, and a final set of exports, a print manifest and a viewer. This policy says how to run one so that every iteration is looked at and measured before the next, and so that what was decided can be found again.

## Reaching for It

- Designing, revising or replicating a part over more than one attempt: a session. Each iterate renders, measures and records; the history explains the design later.
- One look at a source, with nothing to keep: `maceff_agentcad render` (`maceff-agentcad-render-export`).
- A set of variants of one knob side by side: `maceff_agentcad export --variants` (`maceff-agentcad-render-export`), then iterate the one that wins.
- Two parts that must fit: still a session per part, then `maceff_agentcad fit` with both bodies (`maceff-agentcad-fit`).
- A finished part headed for a printer: finalize, then `maceff_agentcad qc` (`maceff-agentcad-qc`).

## CEP Navigation Guide

**1 The Session Loop**
- What is a session, and when is one better than a plain render?
- What is the order of work inside a session?

**1.1 Starting a Session**
- What does start create, and what do its defines do?
- What happens to an earlier session when one is started again?

**1.2 Iterating**
- What does one iteration produce?
- How do per-iteration defines differ from session defines?
- What does iterating a project with part subprojects do?

**2 Reading Each Iteration**
- What must be read after every iterate, before the next one?

**2.1 The Tray**
- What does the measured report contain?
- Which warnings does it raise, and what does each mean?

**2.2 The Render Gate**
- What must happen to a render before anyone acts on it or sends it?
- What can a render not show?

**3 Recording and Freezing**
- How are findings recorded against an iteration?
- When is a tag the right tool, and what does it freeze?
- How is a finished session continued?

**4 Finalizing**
- What does finalize write, and what does it reuse?
- What is the print manifest?

**5 Session Status**
- How is a session's state inspected?

**6 Recipes**
- What does a session look like from start to finalize, as commands?
- How is a revision frozen for a reviewer while work continues?

**7 Constraints to Probe**
- Which of a session's limits are found by a command before they cost an iteration?

**8 Integration with Other Policies**
- Which policies govern what happens after a session?

**9 Anti-Patterns**
- What mistakes does the loop exist to prevent?

**10 Evolution and Feedback**
- How does this policy change?

=== CEP_NAV_BOUNDARY ===

## 1 The Session Loop

A session holds one part's design history in its project folder: every iteration's source copy, renders, measured metadata and notes, under `_work/`. Use a session whenever a part takes more than one attempt, which is almost always; `maceff_agentcad render` is for a single look at a source.

The order of work is fixed: start, then for each attempt iterate, read the renders and the tray, note what was learned; tag a revision before handing it to a reviewer; finalize when the design is accepted.

```mermaid
flowchart TD
    S["session start PROJECT"] --> I["session iterate PROJECT SOURCE"]
    I --> R{"tray and renders read"}
    R -- "something to change" --> N["session note: what and why"]
    N --> E["edit the source, or -D a knob"]
    E --> I
    R -- "ready for a reviewer" --> T["session tag PROJECT NAME"]
    T --> E
    R -- "accepted" --> F["session finalize PROJECT"]
    F -- "more to do" --> O["session reopen PROJECT"]
    O --> I
```

### 1.1 Starting a Session

`maceff_agentcad session start PROJECT` begins iteration 1 of a new session for the project (a folder under the designs directory, or a path). `-D`/`--define VAR=VAL` (repeatable) sets parameter overrides applied to every iteration; `--engine` overrides the project's default engine; `--max-iter` caps the iterations.

Starting again over an unfinalized session requires `--force`. The earlier session record and the iteration files it names are moved to `_work/archive_<timestamp>/`, not deleted; `--no-archive` (with `--force`) discards them instead; without `--force` it is ignored, and says so, and a previous record is archived as usual. `--force` on a project with no session says there is nothing to overwrite. The earlier session's pictures and exports go into the archive with it, out of `renders/` and `exports/`. Until the next finalize, `exports/NAME.print.json` still describes the earlier session and names an STL that is now in the archive, as does a job record that points at `exports/NAME_vN.stl`: a record keeps a copy of its meshes in its own folder. `stage` and `qc` take a mesh only from the session at hand. Where files of an earlier session are still there, as after `--no-archive`, `viewer` and `gallery build` show only the iterations the present record holds, and `viewer` names the ones it leaves out. A record that is cut short is refused by name, and `--force` archives it like any other.

### 1.2 Iterating

`maceff_agentcad session iterate PROJECT SOURCE` renders the source at the project's views, measures the result and records iteration N: a copy of the source, the render images, the metadata and the tray report.

A program may import modules kept beside it, and an OpenSCAD one may `include` or `use` files in its folder or below. An iteration copies the ones its import statements (its `include` and `use` lines) name, and the ones those name, and prints their names; their content counts as source, so a change in one is a changed source in the tray. A later change to the original does not reach an iteration already recorded: its export, its QC and its tag use the copies. To go back to an earlier version, iterate its copy (`_work/NAME_vN.py`, or the one in a tag's `source/`): it comes with the modules it was built with.

`-D`/`--define VAR=VAL` on an iterate overrides a parameter for that iteration only, on top of the session's defines; the defines are recorded with the iteration and shown in the viewer.

`--all` also iterates every part subproject the project declares (`[project] parts` globs), with the same source, before the project itself; a project that declares none says so. Each part has a session of its own, started once with its folder; where one source builds every part by a parameter `part`, start it with that (`maceff_agentcad session start FOLDER -D part=NAME`), or each part is what the source builds without it, and iterate warns. A part without a session is skipped and named with the command that starts it; the rest go on, and the command exits 1 when any part was skipped or did not build. Nothing is iterated when the project's own session is finalized or full. A `-D` name the source does not have is refused before the iteration runs, as `render` refuses it (`maceff-agentcad-render-export`).

## 2 Reading Each Iteration

After every iterate, before the next: read the tray and look at every render. An iteration that is not read is a measurement thrown away, and the next edit is then a guess.

### 2.1 The Tray

The tray is the measured report printed by iterate (and by `maceff_agentcad render --report`). Its lines give the change since the previous iteration (the last one that was measured: an iteration that did not build is passed over, and the heading names the one compared with): volume and area, bounding box, the counts of solids, faces and through holes, the face census by surface type, edge statistics, validity, and run time.

For a build123d part the lines headed `changed` say what the change was, face by face: "hole d 5 -> 6 along z at x 10, y 0", "flat side towards +z: z 4 -> 3", a pocket's sides that are new or gone, or that the part is the same one, turned (`maceff-agentcad-compare`, section 1.1, has the rules). Read them against the edit: what was asked for should be there, and nothing else. A hole that only moved leaves volume, area and every count as they were, and shows here alone. `no face` means that the part is as it was. The shape is kept in each iteration's folder (`shape.brep`); without the earlier one the lines are left out.

Its warnings each name a defect a render does not show:

- the solid count differs from the expected count (one, unless the engine's `expected_solids` setting says otherwise): parts that should be one body are touching or apart (for a voxel part this is the count of the mesh; a line `pieces` names the grid's where it differs, `maceff-agentcad-engines`, section 5);
- the through holes differ from the number stated in `expected_through_holes` (nothing is judged until it is set): one ends blind, was missed by its cutter, or was closed by a voxel mesh. A blind hole counts for none, a tube for one, and two holes that cross for three. They are not counted in a part that touches itself along an edge (a round post against a wall): move the post, or let it overlap;
- short edges, with the shortest length: slivers that break fillets and slicers;
- the kernel reports the shape invalid;
- twisted faces: a free-form face whose nearly straight lines turn the same way by more than 60 degrees in the mean (a twisted loft, or a twist that is the design); a swept tube, a coil and a duct from a rectangle to a circle have none;
- nine faces in ten or more are BSpline surfaces: the representation hides analytic types, so a census of zero cylinders or cones is not evidence the part has none (`maceff-agentcad-probe-inspect`, section 3.1);
- a measurement that failed, named by its key;
- the source changed but nothing measurable did: the edit did not land. The same is said of a `-D` value that changed while the source did not: it may be the value the parameter already had (its default), or the part may not use the parameter (`maceff_agentcad probe knobs` tells).

Each warning is also a finding: the rule that judged it, the limit and the layer that set it (an engine default, or the project's setting), and the usual fix. The session record keeps measurements and judgments apart; whenever a session loads, its judgments are recomputed from the stored measurements against the current settings, so changing `expected_solids` re-judges every iteration without rendering again. The viewer shows each iteration's findings above its tabs, or says that the tray had no warnings.

### 2.2 The Render Gate

Look at every render before acting on the iteration or sending an image to anyone: open the image, describe what it shows, and compare that with what was intended. A metric that passed is not a render that was looked at.

A render cannot show connectivity (a tangent touch and a small gap look the same), wall thickness, or whether a feature is the requested size. Read the tray's solid count and measured values for those; a render is evidence of silhouette, orientation and gross error only.

## 3 Recording and Freezing

`maceff_agentcad session note PROJECT TEXT` attaches a note to the current iteration: what was learned, what the next iteration will change, what a number means.

`maceff_agentcad session tag PROJECT NAME [--note TEXT]` copies the latest iteration's source, renders, exports, metadata and findings into `tags/NAME/`, read-only, and refuses to overwrite an existing tag. Tag a revision before a review so the reviewer scores a frozen copy while work continues.

`maceff_agentcad session reopen PROJECT` clears a finalized session's finished state; iteration numbering continues from where it stopped.

## 4 Finalizing

`maceff_agentcad session finalize PROJECT` writes the session's results: an export per iteration (an existing export newer than its source is reused, unless a grid engine's session holds no record of the frame that export was written in, when it is written again and finalize says how many were and how many could not be; a mesh whose export is unknown and cannot be made again is reported as not judged, and with `[qc] gate = true` holds the session like an error (`qc` exits 1); the warnings an export makes are printed; `--export-all` re-exports every one and says how many existing exports it made again, or that it was ignored when none existed), the print manifest `exports/NAME.print.json`, and the HTML viewer `index.html`. `--all` also finalizes every declared part subproject, and says so when the project declares none.

There is no part to finalize when the latest iteration did not build, or is flat or empty. The same holds for one that rendered, was not measured (an export can run out of time) and still has no mesh when finalize asks for it again. Finalize says so, writes the viewer with a banner, writes no manifest, leaves the session open and exits 1. Iterate again and finalize then; to go back to the last iteration that built, run the command it prints, which iterates that one's source with its `-D`. An earlier iteration that left no part stays in the record and the viewer without a mesh; it is built again only with `--export-all`.

The print manifest carries what a print job needs: the parts, the print settings, any `[slice]` intent declared in the project, recorded fit results, and the sliced files found among the exports.

Finalize also fits every mate the project declares between two parts it can name, and records each fit in both parts' manifests and the project's; a mate that cannot be fitted is reported and does not stop the finalize (`maceff-agentcad-fit`, section 6).

## 5 Session Status

`maceff_agentcad session status PROJECT` prints the session's state: the engine, the iteration count against the maximum, each iteration's status (`OK`, or `FAILED` with what the engine said) with the `-D` it was built with and its notes, the tags with the iteration each one froze, and where the session was finalized if it was. The viewer's Parameters tab shows the same `-D`: the Source tab holds only the defaults they replaced.

## 6 Recipes

A session from start to finalize on the hex tray example: two iterations, the second turning a knob without editing the source, a note on why, and the finalize.

```console
# recipe: examples
$ maceff_agentcad session start examples/hex_tray
Session started for project 'hex_tray'
Max iter:    10
$ maceff_agentcad session iterate examples/hex_tray examples/hex_tray/source/hex_tray.scad
Iteration v1 recorded
Rendered 4 view(s)
bbox       [74, 47.88, 12]
counts     solids 1
$ maceff_agentcad session iterate examples/hex_tray examples/hex_tray/source/hex_tray.scad -D rows=2
Iteration v2 recorded
Report v2 vs v1:
bbox       [74, 34.02, 12] (+0, -13.86, +0)
counts     solids 1 (+0)
$ maceff_agentcad session note examples/hex_tray "two rows: the tray now fits a 40 mm drawer"
Note added to v2
$ maceff_agentcad session finalize examples/hex_tray
Session finalized.
HTML viewer: ...index.html
Iterations:  2
```

The second report is read against the first: one solid still, and 13.86 mm less depth, which is what dropping a row of pockets should do. Before the note, each iteration's four renders are opened and described (section 2.2). Next: `maceff_agentcad qc examples/hex_tray` for a print, or `maceff_agentcad viewer` to show it (`maceff-agentcad-viewer`).

Freezing a revision for a reviewer while work continues, and coming back to a finished session:

```console
# recipe: examples
$ maceff_agentcad session start examples/hex_tray
Session started
$ maceff_agentcad session iterate examples/hex_tray examples/hex_tray/source/hex_tray.scad
Iteration v1 recorded
$ maceff_agentcad session tag examples/hex_tray review-1 --note "pocket count settled"
Tagged v1 as 'review-1'
$ maceff_agentcad session tag examples/hex_tray review-1
# exit 1
tag 'review-1' already exists at ...; tags are frozen
$ maceff_agentcad session finalize examples/hex_tray
Session finalized.
$ maceff_agentcad session iterate examples/hex_tray examples/hex_tray/source/hex_tray.scad
# exit 1
Session already finalized; `maceff_agentcad session reopen` to continue it
$ maceff_agentcad session reopen examples/hex_tray
the next iteration is v2
$ maceff_agentcad session status examples/hex_tray
Iterations: 1/10
```

The reviewer reads `tags/review-1/`, which no later iterate changes (`maceff-agentcad-design-review`). Next: iterate on from v2.

## 7 Constraints to Probe

- A project folder may be copied, renamed or moved with its session: `maceff_agentcad session iterate FOLDER` and every other command work in the folder they are given, find the recorded sources and pictures there, and name new files after it. Files written under the old name stay as they are; `session finalize` writes the exports under the new one. The `[project] name` in the file is yours to change, and `maceff_agentcad projects` shows both until then. A copied assembly has parts of the same names as its original: name such a part by its folder, since its name alone is refused.
- A session already running on the project is not replaced by accident: `maceff_agentcad session start PROJECT` refuses with the record's iteration count and the three ways on; `maceff_agentcad session status PROJECT` shows the session first.
- A `-D` name must be a parameter of the source: `maceff_agentcad session iterate PROJECT SOURCE -D name=value` refuses a misspelt name before anything renders and lists the names the source takes.
- An iteration carries the program's modules, not its data: a module named only as text (to `importlib`), a data file opened by a relative path (OpenSCAD's `import()` and `surface()` too), an OpenSCAD file outside the source's folder and an OpenSCAD file whose own includes would be other files from the copy (a link to a file kept elsewhere; a file in a folder below that includes a library's file when the source has its own of that name) are not copied. A file that OpenSCAD can't find fails the iteration, since OpenSCAD would build the part without it. `maceff_agentcad session iterate` names what it copied; a file that is missing from that line has to be read by its full path, and then a later change to it changes what the iteration builds.
- A session holds at most its `--max-iter` iterations (default 10): `maceff_agentcad session status PROJECT` shows the count against the cap; past it, iterate refuses, and the way on is finalize, or `maceff_agentcad session start PROJECT --force --max-iter N`, which archives the record.
- A finalized session takes no iteration: `maceff_agentcad session iterate` refuses and names `maceff_agentcad session reopen`.
- A tag never changes once written: `maceff_agentcad session tag PROJECT NAME` refuses an existing name; pick a new one per revision.
- What a render cannot show (connectivity, wall thickness, a feature's size) is in the tray: `maceff_agentcad session iterate` prints the solid count and the box, and `maceff_agentcad probe` measures the rest (`maceff-agentcad-probe-inspect`).

## 8 Integration with Other Policies

- `maceff-agentcad-start`: where a session sits among the goals.
- `maceff-agentcad-engines`: which engine a session builds with, and what each measures.
- `maceff-agentcad-render-export`: a single render or export outside a session, and variants of a knob.
- `maceff-agentcad-viewer`: the viewer finalize writes.
- `maceff-agentcad-design-review`: what a reviewer does with a tag.
- `maceff-agentcad-qc`: judging a finalized part against its printer.
- `maceff-agentcad-gcode`: reading the sliced file a finalized part was printed from.
- `maceff-agentcad-fit`: declaring mates and testing them with both bodies; finalize runs the declared ones.
- `maceff-agentcad-policies`: how this and every other policy is found and read.

## 9 Anti-Patterns

- **Iterating blind**: editing again before reading the tray and the renders of the last iteration.
- **Trusting the render for connectivity**: a part that renders whole can be three solids; the tray's count is the gate.
- **Reviewing a moving target**: handing a reviewer the live project instead of a tag.
- **Restarting to hide history**: `start --force --no-archive` discards the record that explains the design; archive instead.

## 10 Evolution and Feedback

This policy ships with maceff-agentcad and changes with the commands it governs; a change to a session command's behaviour updates this policy in the same pull request.
