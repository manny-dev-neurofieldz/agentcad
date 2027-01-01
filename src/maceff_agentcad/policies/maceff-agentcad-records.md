# Records: Part, Job and Fit Records Others Can Rely On

**Type**: Capability Policy (records)
**Scope**: Any agent or person who writes or reads part, job or fit records, or derives owed work from them
**Status**: ACTIVE
**Commands**: maceff_agentcad records check, maceff_agentcad records measured, maceff_agentcad duties

## Purpose

A part library keeps its history in record files: what each part is and how it fits its neighbours, what each print job sent to which printer, and how each print came out. Most of a record is prose, written for the next person. A few fields are structured, so that a tool can rely on them without reading the prose: the day a job was staged and the day it printed, the verdict on a print, when a fit was measured, against which part, with what result and on which sources. Owed work follows from those fields alone: a fit to re-run because a source it measured has changed, a print whose planned day has passed, a print nobody has judged yet. This policy says which fields are structured, what each must hold, how prose and structure live side by side, and what `maceff_agentcad records check` reports.

## Reaching for It

- Whether a library's part and print-job records read as their contracts say: `maceff_agentcad records check LIBRARY`.
- By how much a printer misses the design in a material, before a clearance is chosen: `maceff_agentcad records measured LIBRARY` (section 3.2).
- What the records say is owed (a verdict to record, a plan past its day, a fit to re-run): `maceff_agentcad duties LIBRARY`.
- A fit record's content: `maceff-agentcad-fit`, section 6.

## CEP Navigation Guide

**1 Record Files and Libraries**
- Which files are records, and what does a library hold?
- Which folders are not read, and what does a catalog add?

**2 Part Records**
- Which fields of a part record are structured, and what must each hold?

**2.1 Fit Records**
- What does a fit record state, and where can it live?
- What is a snapshot, and why record one?
- Why should a fit be recorded on both parts?

**3 Job Records**
- Which fields of a job record are structured, and what must each hold?

**3.1 Verdicts**
- Which verdicts can a print have, and what does each require?
- Where does a sentence about the print go?

**3.2 Sizes Measured on a Print**
- How is what the calipers read kept, and which kinds of size are told apart?
- What does a library of such sizes say about the next part's clearances?

**4 The Check**
- What does the check read, and what does it report?
- Which problems are errors and which are warnings, and what do the exit codes mean?

**5 Owed Work**
- Which work do the records say is owed, and from which fields?
- What makes two runs agree on the same duty?

**5.1 Declaring Owed Work on a Role**
- What does a dry run show, and what does applying change?
- How is a duty that was declared before recognised?
- What does the command never do to a role?
- What is reported when a closed duty's work is owed again?
- Why are the duties declared without dates?

**6 Writing Structured Fields from Prose**
- How is a structured field filled in from an older record without inventing anything?

**7 Recipes**
- How is a records library checked, what does it say is owed, and what were its prints measured at?

**8 Constraints to Probe**
- Which limits of the records check are found by a command first?

**9 Integration with Other Policies**
- Which policies write or read these records?

**10 Anti-Patterns**
- Which ways of writing records defeat the tools that read them?

**11 Evolution and Feedback**
- How does this policy change?

=== CEP_NAV_BOUNDARY ===

## 1 Record Files and Libraries

Four kinds of file are records:

- `part.toml`, one in each part's folder: what the part is, how it is made, what it mates with, and its fit records.
- `job.toml`, one in each print job's folder: what was sent to which printer, when, and how it came out.
- `exports/<project>.print.json`, the print manifest a project's finalize writes: among other things, the fit records `maceff_agentcad fit` and finalize leave there.
- `catalog.toml`, optionally, at the top of a library: a list of parts (`[[part]]` tables with a `slug`) that may have no folder yet.

A library is any folder that holds such files, at any depth. Folders whose names begin with `_` or `.` are not read: they hold templates, tools and caches, and a template with empty fields is not a record. The parts a library knows are the slugs of its part records and the slugs its catalog lists; a reference to any other name is reported (section 4).

## 2 Part Records

The structured fields of a `part.toml`:

- `[identity] slug`: the part's stable name, required, the same as its folder's name. Two records with one slug are an error.
- `[status] state`: one of `candidate` (known to exist, its files not yet in the library), `draft`, `print-tested`, `validated`, `superseded`, when present.
- `[relations] mates_with` and `supersedes`: lists of part slugs; `superseded_by`: a part slug or empty. Each should name a part the library knows.
- `[fit.<mate>]`: the part's fit records (section 2.1).

Everything else in a part record is prose and free: the description, the design intent, the provenance, the variants, how it is made (`[fabrication]`). The days a part was staged and printed are not written in the part record: they are in the job records that name it, once.

### 2.1 Fit Records

A fit record says that two parts were fitted, when, and with what result. In a part record it is a table named for the mate:

```
[fit.clip]
recorded = 2026-01-04T10:00:00        # when the fit was measured: a TOML date-time, or "2026-01-04T10:00"
counterpart = "clip"                  # the other part's slug
verdict = "pass"                      # pass | fail | unmeasured | measured
verdict_note = "The tab seats with 0.1 mm a side."
snapshots = [
    { path = "source/bracket.py", sha256 = "<64 hex digits>" },
    { path = "../clip/source/clip.scad", sha256 = "<64 hex digits>" },
]
```

`recorded`, `counterpart` and `verdict` are required. The verdict uses the words `maceff_agentcad fit` writes: `pass` (every window at or above its nominal clearance, no overlap), `fail`, `unmeasured` (something could not be measured), `measured` (numbers without windows to judge them by). A sentence about the fit goes in `verdict_note`, or any other key: the verdict itself is one word, so a tool can read it.

A snapshot names a file the fit measured, relative to the record's folder, and its SHA-256 at the time. Snapshots are optional, but a fit without them cannot tell anyone whether it still holds: with them, a changed source shows as a changed digest, and the fit is owed again. `maceff_agentcad fit` and finalize write fit records into the print manifests of both projects, with a snapshot of each source, of the modules it imports from its own folder, and the program's parameter values; the check reads those too.

A fit is one event between two parts. Record it on both: the check warns when the other part's record has no fit naming this part, because whoever reads only that part would not know the fit exists.

## 3 Job Records

The structured fields of a `job.toml`:

- `[job] date`: the day the job was staged (its files ready for the slicer or printer), required.
- `[job] planned`: the day the print is planned for, when there is one.
- `[job] xy_size_compensation`: what the slicer moved each wall by, in mm, when sizes were measured on the print (section 3.2).
- `[[item]]`: one table per part the job prints, at least one. `part` names the part's slug (required); `quantity`, when present, is a whole number of at least 1; `stl`, when present, names a file in the job's folder; `verdict` (section 3.1) may judge one item apart from the rest, as when a job prints two variants and one fits.
- What `maceff_agentcad stage` reads to stage the job again (`maceff-agentcad-print-intent`, section 3.1): each item's `stl`, `quantity` and `pose`, the tables `[print]`, `[slice.<target>]` and `[qc]`, and `[stage] base_config`, the configuration file kept beside the record. The check reads the quantity and whether the mesh is there, and leaves the rest to stage. A job kept with them can be printed again without its project.
- `[outcome] date_printed`: the day it printed, or empty while it has not.
- `[outcome] verdict`: the verdict on the print (section 3.1).

Dates are TOML dates or ISO strings (`2026-03-06`); a date and time is accepted where a date is asked for.

### 3.1 Verdicts

A job's verdict, and an item's, is one of:

- `success`: printed and judged good.
- `partial`: printed; some of it is good, some is not (say which in the prose, or judge the items one by one).
- `failed`: printed and not usable.
- `pending`: printed, not judged yet.
- `cancelled`: will not print.

The first four say a print happened, so they need `[outcome] date_printed`; `cancelled` with a print date is a contradiction. A printed job with no verdict (or an empty one, as a template leaves it) reads as not judged yet, like `pending`. When the items carry their own verdicts, the job's sums them up: `pending` while any item is, `success` or `failed` when all items agree, otherwise `partial`. A sentence about the print goes in `[outcome] result` or any other key; the verdict is one word.

### 3.2 Sizes Measured on a Print

A printed hole comes out smaller than drawn and a peg often larger, by an amount that belongs to the printer, the material and the settings. A verdict does not keep it; a measured size does. Each is a table under the item it was read from:

```toml
[[item.measured]]
what = "middle hole, across x"        # which size, in words
kind = "hole"                         # hole | outside | height
designed_mm = 6.2
measured_mm = [6.02, 6.06, 6.04]      # one reading, or several of the same size
```

- `kind` is `hole` for what something goes into (a slot too), `outside` for a size across the layers' plane (a peg, a width), `height` for one up through the layers. A printer misses each by its own amount.
- `designed_mm` is the size in the design that was printed, not the one wanted: a hole already drawn larger to come out right is designed at the larger size.
- Calipers' inner jaws have flats, so they read a small hole a few hundredths too small: with flats of 0.5 mm, 0.03 mm at 4 mm and under 0.01 at 16. Gauge pins in fine steps are better there. A drill set is too coarse: the largest that goes in may be 0.1 mm smaller than the hole. Read a post halfway up, away from the first layer's bulge.
- Nothing measured yet: `examples/size_coupon` in this package's repository is a plate of holes and posts to print for it, with a `job.toml` that has every designed size and waits for the readings.
- All four fields are required, and the job needs its `[outcome] date_printed`. A reading more than 1 mm and more than a tenth away from the design is a warning: a slip, or another size.

`maceff_agentcad records measured <path> [--printer NAME] [--material NAME] [--json]` sums them up by `[job] printer` and `material`, as the records word them (case and spaces do not matter): by how much holes, outsides and heights come out large or small on average, the least and the greatest, and every size that says so. Several readings of one size count once, as their mean. Two things add up in a miss: a fixed part (the line's width, the first layer's bulge) and shrinkage, which grows with the length. So a long size shrinks by more than a short one, and a mean over both can even have the wrong sign for a small part: go by the measured sizes near yours. Where the sizes disagree by more than 0.2 mm, or some came out large and some small, the line says so. It exits 2 when nothing was measured on such a print.

A clearance is a gap between two printed sizes, so take both misses into account: with holes 0.15 mm small and pegs 0.05 mm large, a peg drawn 0.2 mm smaller than its hole, 0.1 mm on each side, has no gap left. `maceff_agentcad fit --printed <path>` does that sum for a pair's own window (`maceff-agentcad-fit`, section 4.1). Change the `clearance` or the hole's size in the program, where a reader sees it.

For a gap between two printed parts the slicer can do it instead, for every such pair at once. Where at least two holes and two outsides were measured on a printer in a material, and the sizes agree, `records measured` names PrusaSlicer's `xy_size_compensation` for it (`compensations` in the JSON). That setting moves every wall outward by its value: at -0.05 a hole comes out 0.1 mm wider, a peg 0.1 mm thinner, and a wall between two holes 0.1 mm thinner too. What to add to it is a quarter of the difference between the two misses: then both have the same miss, which a gap between them doesn't see.

- What is bought doesn't shrink along. Where a material shrinks, the setting that is right for two printed parts makes a hole for a screw or an insert smaller than before, and the line says so: draw that hole by `maceff_agentcad hardware --printed`.
- Say what a job was sliced with: `xy_size_compensation = -0.05` in its `[job]`, `0.0` where the slicer's setting was 0. Prints with another value are told apart, and a job that doesn't say is a group of its own. The line then names the new value, and otherwise only what to add. `fit --printed` and `hardware --printed` go by the value printed last, and say how many sizes they leave out. Two prints of one day need their time for that (`date_printed = 2026-01-31T15:30:00`), and are refused without it; `--printed` takes one print's `job.toml` too.
- Put the value in the project's `[slice.prusaslicer]`, where `gcode check` looks for it in the sliced file.
- Use one or the other: a hole drawn larger for the printer and then sliced with the compensation comes out too large. Sizes measured on prints made with it already have it in them, so drawing by those is right again.

The numbers are what was measured, not a promise: one size is no rule, and another nozzle, layer height or slicer setting gives another miss, so write those in the record.

## 4 The Check

`maceff_agentcad records check <path> [--json] [--stale-days N] [--as-of DATE]` reads every record under a folder (a library or a project), or one record file, and checks the structured fields above. It prints what it read (parts, jobs, how many printed and how many of those have no verdict, fit records, parts only the catalog lists), then each problem with its file and key:

- **Errors**: a required field missing; a value of the wrong type, or a table written as one (`status = "draft"` for `[status]`, `[item]` for `[[item]]`); a word outside its enumeration; a date that does not read as a date; a verdict that contradicts the print date; two records with one slug; a snapshot without a well-formed digest; a record that is not readable at all.
- **Warnings**: a reference to a part the library does not know; a fit recorded on one side only; a snapshot or `stl` file that is not where the record says; a slug that differs from its folder's name; a job printed before the day it was staged; a print or a fit dated after today; two jobs whose folders have one name, since a duty names a job by it; a job verdict that differs from what its items' verdicts sum to; a staged job with neither a print date nor a cancelled verdict, staged more than `--stale-days` days (default 14) before the day asked about.

A staged job nobody printed or cancelled is a plan that was dropped or a print that was never written down, and the day it was staged makes it older each day: the check counts its age to `--as-of` (a date, default today), and the warning names the key `[job] date`. A job whose verdict is `cancelled`, or whose items all are, is exempt, and so is one with a print date. `--stale-days` takes a whole number of days, 0 or more; a value that is not, or an `--as-of` that is not a date, is refused by name with exit 2. The warning depends on the day asked about, so a check run on a later day can warn of a job it passed before.

The exit code is 0 with no errors (warnings allowed), 1 with errors, 2 when the path does not exist or holds no records. `--json` prints the whole reading (schema `maceff_agentcad.records/1`): every part, job and fit as read, each snapshot's file named from the checked folder, and every problem. Tools that derive owed work read that, not the files.

One record file checked alone is checked for its own fields only: the parts and fits it refers to are in other files, so references are checked when its library is. The check never edits a record.

## 5 Owed Work

`maceff_agentcad duties <path> [--as-of DATE] [--json] [--declare-on ROLE [--apply]]` reads the same records and lists the work they say is owed, from the structured fields alone:

- **Record a verdict**: a job that printed (`[outcome] date_printed`) and has no verdict, or a pending one. A job without a verdict of its own whose items all carry verdicts is judged by their sum (section 3.1).
- **Print by the plan**: a job whose `[job] planned` day is before the day asked about (`--as-of`, default today), that has not printed and is not cancelled.
- **Re-run a fit**: a fit whose sources have changed since it was recorded (a snapshot's SHA-256 differs from the file's now, or the file is gone), or one that recorded no snapshots and so cannot say whether it still holds. A fit recorded on both parts, the same two parts at the same time, is one duty, and so is one an assembly's manifest holds too. Two parts that one program builds are named by its `part` parameter.

Each duty says what is owed, why, and the record files and keys it was read from. Each has a stable key (`record_verdict:job=<job>`, `print_by_plan:job=<job>`, `refit:<part>+<part>@<recorded>`): the same work owed on another day gives the same key, so a tool that files duties elsewhere can tell a new duty from one it filed before. The command exits 0 whatever is owed (owed work is not an error), and 2 when the path holds no records. When the records have errors it says so on stderr, since a duty read from a malformed field may be wrong, and still lists what it can read. `--json` prints the duties with the schema `maceff_agentcad.duties/1`. The command never edits a record and does not decide who owes the work.

### 5.1 Declaring Owed Work on a Role

Where the MacEff framework is installed (https://github.com/cversek/MacEff), the owed work can be held as duties on the standing role that keeps the library, so it is seen where that agent already looks. Who that role is, is the caller's to say: `--declare-on ROLE` names it on the command line, and nothing in a library or in maceff_agentcad records it.

`maceff_agentcad duties <path> --declare-on ROLE` reads the role's duties through MacEff's own command (`macf_tools role show ROLE --all --json`) and prints four lists: owed work with no duty yet (to declare); owed work already declared and open; owed work whose duty was closed (done or deferred), which is in nobody's open list; and duties declared earlier, still open, that the records no longer give. A role named by a prefix is reported by the id the roles command resolved. Nothing is changed. With `--apply` each missing duty is declared (`macf_tools role duty add`), titled with what is owed; its body says why, names the record files and keys it was read from, and ends with the line `maceff-agentcad-duty: <key>`. That line is how a later run recognises the duty, so applying twice declares nothing the second time. `--apply` without `--declare-on` is refused, and so is `--apply` on records that have errors, since a duty read from a malformed field may be wrong. With `--json` the same lists are under `roles`.

The command only reads and declares. It never closes, reopens, edits or removes a duty: work the records no longer give is reported for the duty's holder to close with the evidence, and work owed again under a closed duty is reported for the holder to reactivate or leave, as the role's own rules ask. A duty whose key line was edited out of its body is no longer recognised, and the work is declared again. Duties declared by hand, with no key line, are left out of every list. A role that cannot be read (no `macf_tools` on PATH, an unknown role, an answer that is not the documented JSON) is an error with exit 2, never an empty role, because an empty role would declare everything again.

Every duty is declared without a due date. In MacEff a dated duty needs a horizon, the lead time at which it starts to press, and that is its declarer's reasoning about the work; a generator has none to give. A planned day stays in the duty's text, and its holder may date the duty.

## 6 Writing Structured Fields from Prose

An older record states its facts in prose: "PRINTED 2026-10-07; quality pending", "FITS at nominal". When a structured field is filled in from such a record:

- Take the value only from what the record (or a file it names) says, never from memory or from what is likely. A print whose outcome is not written down is `pending`, not `success`.
- Keep the prose. Put the structured value beside it, and when it is read off a sentence, say which: a key such as `verdict_source` quoting the sentence it came from.
- A word that once held prose and now must hold one word (a fit's `verdict`) keeps its sentence under another key (`verdict_note`).
- A snapshot is recorded only when the file is known to be the one the fit measured (for example, it has not changed since the fit's day); otherwise leave snapshots out, and the fit reads as not anchored to its sources.
- Run the check after every batch of edits; a record the check reads cleanly is one a tool can rely on.

## 7 Recipes

```console
# recipe: fixtures
$ maceff_agentcad records check fixtures/records_library --as-of 2026-03-11
2 part(s), 5 job(s) (3 printed, 2 without a verdict), 3 fit record(s)
No problems: every structured field reads as its contract says.
```

```console
# recipe: fixtures
$ maceff_agentcad duties fixtures/records_library
4 duty(ies) owed
[record_verdict] record the verdict of job 2026-02-01_mk4_pla_clip
[print_by_plan] print job 2026-03-01_mk4_petg_bracket_v2
[refit] re-run the fit of bracket and clip
```

```console
# recipe: fixtures
$ maceff_agentcad records measured fixtures/records_library
MK4, PLA:
holes come out 0.15 mm small (2 size(s), from -0.16 to -0.14)
outsides come out 0.05 mm large (1 size(s)); one size is no rule
```

The check says the records are well formed; the duties say what they leave undone, each with the field it was read from. A `refit` duty appears when a source a fit measured has changed since the fit. Next: record the verdicts, then `maceff_agentcad duties` again. The measured sizes say what to allow for in the next part: a peg for that hole, drawn 0.2 mm smaller than it, would have no gap left.

## 8 Constraints to Probe

- A record is checked against its contract, not its sense: `maceff_agentcad records check LIBRARY` finds a malformed field; a verdict that is wrong but well formed reads as no problem.
- A duty is owed as of a day: `maceff_agentcad duties LIBRARY` states the date it judged by, so a plan's lateness is read against it.
- A part named by a job must be one the library knows: `maceff_agentcad records check` warns of a job item naming an unknown part.

## 9 Integration with Other Policies

- `maceff-agentcad-start`: where records sit after a print.
- `maceff-agentcad-fit`: measuring a fit, and the fit records it writes into both projects' manifests.
- `maceff-agentcad-print-intent`: the print manifest, where fit records are kept for a project.
- `maceff-agentcad-targets`: staging a job for a printer or slicer; the job record says when it was staged.
- `maceff-agentcad-gcode`: checking a sliced file, the evidence behind many verdicts.
- `maceff-agentcad-policies`: how this policy is found and read.

## 10 Anti-Patterns

- **Prose in a structured field**: `verdict = "FITS at nominal, mostly"` cannot be read by a tool; write `verdict = "pass"` and put the sentence beside it.
- **A size from memory**: a measured size written down without the calipers, or with the design's own number, makes the printer look exact.
- **A guessed verdict**: marking an unjudged print `success` because nothing bad was reported hides the work of judging it.
- **A date written twice**: a part record that repeats its jobs' print dates will disagree with them one day; the job record holds the date.
- **A fit on one side**: the part that does not record the fit is the one whose next change breaks it unnoticed.
- **A fit without snapshots**: it cannot say whether it still holds after either part changes.
- **Fixing the check by deleting the record**: a record with an error is history to correct, not to remove.

## 11 Evolution and Feedback

This policy ships with maceff-agentcad and changes with the record contract; a new structured field, enumeration or check updates this policy, the check and its tests in the same pull request.
