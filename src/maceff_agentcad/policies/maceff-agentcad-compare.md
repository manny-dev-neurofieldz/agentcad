# Compare: Does the Candidate Match the Original, and Where Not

**Type**: Capability Policy (comparison)
**Scope**: Any agent or person matching a part to an original: a replication, a revision, a rebuild from a STEP
**Status**: ACTIVE
**Commands**: maceff_agentcad compare

## Purpose

A replication or a revision is judged against something: an original STEP, a reference program, an earlier revision. `maceff_agentcad compare` answers in words first: what of the original's holes and flat sides moved, grew, went or came, or that the part is the same one laid otherwise. Then come three instruments of different strength: a gate on the number of section loops per plane, which catches a missing or extra feature outright; distances between the two sections inside named windows, which say where a feature differs and by how much; and a sampled deviation over the whole surface, which summarises, measured vertex to vertex and, more truthfully on flat faces, point to triangle. This policy says what each instrument measures, how to read it, and why the strongest number is rarely the smallest one.

## Reaching for It

- What did this edit do to the part, and nothing else? `maceff_agentcad compare BEFORE AFTER`, and read its first lines (section 1.1).
- Holes or walls that may have moved a fraction of a millimetre on a large flat part: `maceff_agentcad compare`, and read the point-to-triangle deviation (section 4.1), not the vertex one.
- A rebuild or a revision judged against an original STEP, a reference program or an earlier revision: `maceff_agentcad compare`, with planes through every feature that matters.
- Two parts that must fit together, rather than match: `maceff_agentcad fit` (`maceff-agentcad-fit`).
- What an original is made of, before building anything: the probes (`maceff-agentcad-probe-recover`, `maceff-agentcad-probe-inspect`).
- One knob's effect on one part: `maceff_agentcad probe knobs` (`maceff-agentcad-probe-inspect`).

## CEP Navigation Guide

**1 What Compare Takes**
- Which sources can be compared, and with which instruments?
- How are a program's parameters overridden?

**1.1 What Changed**
- Which changes does compare tell in words, and which does it leave to the distances?
- What does it say of a part that was only moved, turned or mirrored?

**2 The Loop-Count Gate**
- What does the gate compare, and when does it fail?
- What does a loop cap do to it?

**3 Windows and Overlays**
- How is a window named and placed on a section?
- What does a window report, and what images does compare write?

**4 Sampled Deviation**
- What does the deviation measure, in both directions?
- What sets its floor, and what does it not show?

**4.1 Point to Triangle**
- How does the point-to-triangle deviation differ from the vertex one, and which keys carry each?
- When do the two numbers disagree, and which one is read?

**5 Reading a Comparison**
- In which order are the numbers read, and what does each prove?

**6 Recipes**
- What does a comparison that passes look like, and one whose gate fails?

**7 Constraints to Probe**
- Which limits of a comparison are found by a command before its numbers are trusted?

**8 Integration with Other Policies**
- Which policies feed and use a comparison?

**9 Anti-Patterns**
- Which readings of a comparison mislead?

**10 Evolution and Feedback**
- How does this policy change?

=== CEP_NAV_BOUNDARY ===

## 1 What Compare Takes

`maceff_agentcad compare ORIGINAL CANDIDATE` takes two sources. When both are exact (a STEP file or a build123d program), they are sectioned on the planes named by `--planes` and compared loop by loop, then sampled; when either is a mesh (an STL), only the sampled deviation is reported, and a note says the loops were not compared. `-D`/`--define VAR=VAL` (repeatable) overrides a parameter of the candidate when it is a program; the original is read as it is. For a STEP or STL candidate, which has no parameters, `-D` is named on stderr as ignored. A program that defines no `build(**params)` can't take one, and the command stops there: the comparison would be of the part with itself.

The command prints what changed, each plane's loop counts, the windows and the deviation; with `-o`/`--output-dir DIR` it also writes overlay images and `compare.json` with every number. It exits 1 when the loop-count gate fails, and 0 otherwise.

### 1.1 What Changed

The first lines say how the candidate differs, the original's value first: volume, box, solids, through holes and faces, each only where it differs, and, between two exact parts, the faces:

- a hole or a round that is larger, smaller or elsewhere, with its diameter and where its axis stands; a rounded edge of another radius;
- a flat side that lies further in or out, by its coordinate, or by the distance along its normal where it is square to no axis;
- what only one of them has: a hole, a side, or the flat sides of one pocket or boss together, with the space they span.

Faces on the same plane or the same cylinder are taken as one, so a side that a slot cuts in two is still one side; one that others share its plane with is told as gone or new where nothing of the other part is in its place, such as a post missing from a grid. A face that is only trimmed otherwise, since its neighbour moved, is not told. Faces of other kinds (cones, balls, rings, free-form ones) are told by how many are new, gone or changed and where; how much they changed is left to the distances, and one that a neighbour only trims otherwise counts as changed. The least step told is 0.001 mm. Which of two sides moved is a reading: each is set beside the nearest of about its size. A hole or a single flat side that went far (the hole at the end of an arm made longer) is told as moved when as many of its size are gone as are new; otherwise, and for a whole post or pocket, a line says "gone" and another "new" for what you would call moved.

A part whose every face lies on a face of the other, all moved alike, edges and all, is told as **the same part**: in its place, moved, turned about an axis or mirrored. Then the numbers below show only how it lies. A mirroring is told only where no turning does it, and the line says that it is the other hand: a bracket for the left does not fit the right. A file with no surface in it (a line, an empty part) is refused. In `compare.json`: `facts`, `differences` and `faces`, with `faces.other_hand` true for a mirrored part.

## 2 The Loop-Count Gate

Each `--planes` entry names a section plane: `x=`, `y=` or `z=` followed by a coordinate or `mid` (the middle of each part's own extent on that axis). On each plane the two sections are counted as closed loops, and the gate fails when any plane's counts differ: a hole, a tooth, a slot or a rib that one part has and the other lacks changes the count, whatever the distances say. A plane beside both parts is refused (exit 2): no loops on both sides are equal, and say nothing. One through a gap that both parts have compares that gap, and no more. With no planes there is no gate.

`--max-loops N` keeps at most N loops per plane for the overlays and windows, and says so when it applies; the counts the gate compares are always the totals on the plane. Without `--planes` there are no loops to cap or to window, so `--max-loops` and `--window` are named on stderr as ignored; so they are when either source is a mesh, which has no exact loops. A cap on an instrument is the instrument's limit, not the part's: a count read from a capped listing elsewhere has hidden teeth before.

## 3 Windows and Overlays

`--window NAME=x0,y0,x1,y1` (repeatable) names a rectangle on the section plane, in the plane's own two axes: a `z=` plane keeps x and y, a `y=` plane keeps x and z, an `x=` plane keeps y and z. For each plane and window, compare reports the 95th percentile and the maximum of the distances from the original's section to the candidate's inside the window, or says that one side has no geometry there. Name a window per feature (a tooth, a slot end, a lip), so each number speaks for one feature.

With `-o`/`--output-dir`, each plane gets an overlay image of the two sections, and each window a zoomed overlay with its numbers; without it, windows are measured but no image is written, and a note says so.

## 4 Sampled Deviation

The deviation compares surface samples both ways: from the candidate to the original and from the original to the candidate. An exact source is sampled at its tessellation vertices (tolerance a thousandth of its diagonal), a mesh at its own vertices. Each direction reports the median, the 95th percentile, the maximum and the root mean square of the nearest-sample distances, and where the worst 5 % of the samples lie: their bounding box and up to five clusters with their size and largest distance. A distance under a millionth of the part's diagonal is the arithmetic's, and counts as none. The command prints it last, on one line, as `nearest-vertex deviation`; the rest is in `compare.json`.

Its floor is the sampling: two identical surfaces sampled at different vertices still differ by up to the vertex spacing. The two directions differ when one part has material the other lacks: a feature present only in the candidate shows in candidate to original. A tight deviation is not evidence of function: a beam half as thick and a hub a quarter too full can average out over the surface.

### 4.1 Point to Triangle

Beside the vertex deviation, compare measures from the points of a lattice on one surface (spacing a hundred-and-fiftieth of the larger bounding-box diagonal) to the triangles of the other, each distance the exact distance to the nearest triangle, both ways. It is printed first, as `point-to-triangle deviation`, with the same median, 95th percentile, maximum, rms and worst 5 % clusters, and written to `compare.json` under `deviation_surface` (with `step_mm`, the lattice spacing); the vertex numbers stay under `deviation`. A large flat face has vertices only at its edges, so nearest-vertex reads the distance to the neighbouring vertex wherever the two sources are faceted differently (an exact original against an STL, or an STL against an STL cut finer): a plate whose hole moved 0.2 mm reads 0.3 mm or more by vertices and 0.2 mm point to triangle. Its floor is the sagitta of the tessellation (an exact source here is cut to a twentieth of the lattice spacing) and a mesh's own faceting, not the vertex spacing.

When the two disagree, the vertex number carries the facet spacing and the point-to-triangle one the geometry; read the second, and use the first only to see how much of the first was sampling. It sees a feature in a mesh as well as in an exact source: an STL on either side is read by triangles in the same way, and nothing is refused for being open here, since no containment is tested.

## 5 Reading a Comparison

```mermaid
flowchart LR
    G{"loop counts equal on every plane?"} -- "no" --> F["a feature is missing or extra: find it, rebuild"]
    G -- "yes" --> W{"each window within its tolerance?"}
    W -- "no" --> L["that feature differs: by the window's p95 and max"]
    W -- "yes" --> D["deviation: summary, and the worst 5% the windows did not cover"]
```

Read what changed first: it names the features. Then the gate: a count that differs is a missing or extra feature, and no distance makes up for it. Then the windows, feature by feature: they say where the parts differ and by how much, at the resolution of exact curves. Then the point-to-triangle deviation, as the summary and as a pointer to regions the windows did not cover (its worst 5 %). For a replication, aim for window percentiles under the original's own export discretisation and a deviation at the tessellation's floor; for a revision, the windows over the changed features should show the change and the others nothing.

## 6 Recipes

A revision judged against the part it revises: the hook with a 6.4 mm peg against the 6.2 mm original, on the plane through the peg, with a window on the peg alone.

```console
# recipe: examples
$ maceff_agentcad compare examples/j_hook/source/j_hook.py examples/j_hook/source/j_hook.py --planes z=3 --window peg=-4,-4,4,4 -D peg_d=6.4
round d 6.2 -> 6.4 along z at x 0, y 0
z=3: loops 1 vs 1 ok
window peg: p95 0.1, max 0.1
deviation candidate->original p95 0.1
```

The first lines name the change, and nothing else is on them. The gate holds, and the window says the peg differs by 0.1 mm all round, which is the radius change asked for; the deviation agrees. Next: a window over each feature that should not have changed, each reading near zero.

A rebuild that lost a feature: the original plate has three holes, the candidate two. The gate fails whatever the distances say, and the command exits 1.

```console
# recipe: examples
$ maceff_agentcad export examples/peg_plate/source/peg_plate.py -f step -D part=plate -o plate.step
Exported:
$ maceff_agentcad compare plate.step examples/peg_plate/source/peg_plate.py --planes z=0 -D part=plate -D n=2
# exit 1
through holes 3 -> 2
z=0: loops 4 vs 3 DIFFERENT
loop-count gate: FAILED
```

Four loops are the plate's outline and its three holes. Next: find the missing loop on the overlay (`-o DIR`) and rebuild; no window or deviation is read while the gate fails.

The same plate with its outer holes 0.2 mm farther out, read by the point-to-triangle deviation: the holes at both ends moved 0.2 mm, the middle one did not.

```console
# recipe: examples
$ maceff_agentcad export examples/peg_plate/source/peg_plate.py -f step -D part=plate -o plate.step
Exported:
$ maceff_agentcad compare plate.step examples/peg_plate/source/peg_plate.py -D part=plate -D pitch=15.2
hole d 5 along z at x 15, y 0: moved 0.2 mm to x 15.2, y 0
point-to-triangle deviation candidate->original p95 ... max 0.2
```

The maximum is the hole shift, 0.2 mm, read to the triangle; the p95 is lower because only the walls of two holes moved. Next: window the moved holes on a plane (`--planes z=0 --window`) to read each one on its own.

A STEP candidate has no parameters, so a `-D` given to it is named as ignored, on stderr, and the comparison goes on:

```console
# recipe: examples
$ maceff_agentcad export examples/peg_plate/source/peg_plate.py -D part=plate -f step -o plate.step
Exported:
$ maceff_agentcad compare plate.step plate.step -D pitch=3
# on stderr:
-D ignored: it sets the parameters of a program candidate
```

## 7 Constraints to Probe

- Loops are counted only between exact sources: `maceff_agentcad compare A B --planes ...` says so in a `note:` line of its report when either is a mesh, and then reports the deviation alone.
- A plane that misses a feature cannot count it: `maceff_agentcad probe section SOURCE --planes ...` shows each plane's loops before they are compared (`maceff-agentcad-probe-recover`).
- A loop cap limits the overlays, never the gate: `maceff_agentcad compare ... --max-loops N` says when it applied.
- The point-to-triangle number is the geometry and the vertex number carries the facet spacing: `maceff_agentcad compare` prints both; a source compared with a differently faceted copy of itself shows the gap between them, and `deviation_surface` in `compare.json` is the one to quote.
- The deviation's floor is the sampling: `maceff_agentcad compare` of a source against itself reads near that floor, which is the smallest difference the number can show.
- A hole and a flat side are told by their faces: `maceff_agentcad compare` of two parts of more than 2000 faces says that it did not set them beside each other, and gives the measures and the distances.
- The cost grows with the faces and the surface triangles, not with the part's size: `maceff_agentcad compare` of two STEP files of 676 faces (about 65 thousand triangles each) peaks near 0.8 GB and takes about 15 s; the point-to-triangle step works in batches and by triangle size, and tests/test_compare_memory.py bounds its memory on a surface of tiny triangles beside large ones. Before comparing a part of many hundreds of faces, time `maceff_agentcad compare` on it with `ulimit -v` set and read the peak resident size, not the address space.
- `-D` reaches only a candidate that is a program: `maceff_agentcad compare` names it on stderr as ignored for a STEP or STL candidate.

## 8 Integration with Other Policies

- `maceff-agentcad-start`: where comparing sits among the goals.
- `maceff-agentcad-probe-recover`: the section loops and recovered curves a replication is built from.
- `maceff-agentcad-probe-inspect`: rays, knobs and the inventory, for what a comparison points at.
- `maceff-agentcad-reverse-engineering`: the order of work for a replication, of which compare is the last step.
- `maceff-agentcad-policies`: how this policy is found and read.

## 9 Anti-Patterns

- **The vertex deviation as the gap**: nearest-vertex distances include the spacing of the facets; quote the point-to-triangle number.
- **"Nothing changed" read off the words alone**: a free-form face that was pulled is "changed" in the list; by how much, and where the most, is in the distances.
- **The deviation alone**: a small p95 can hide a missing tooth and a misplaced wall; read the gate and the windows first.
- **One window over two features**: the nearer feature answers for both; name a window per feature.
- **A capped count as evidence**: a listing that kept N loops says nothing about loop N + 1.

## 10 Evolution and Feedback

This policy ships with maceff-agentcad and changes with `maceff_agentcad compare`; a change to its instruments updates this policy in the same pull request.
