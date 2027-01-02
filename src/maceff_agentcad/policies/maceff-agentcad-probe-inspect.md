# Inspection Probes: Rays, Knobs and the Census

**Type**: Capability Policy (inspection probes)
**Scope**: Any agent or person measuring what a part is made of: walls, voids, parameters, face types
**Status**: ACTIVE
**Commands**: maceff_agentcad probe rays, maceff_agentcad probe knobs, maceff_agentcad probe inventory, maceff_agentcad variants

## Purpose

A render shows a silhouette; it does not show how thick a wall is, how deep a bore goes, whether a gap is where it should be, which parameters of a program move the part at all, or whether a count of faces can be believed. The inspection probes measure those things. They read an exact source (a build123d program or a STEP file) exactly and a mesh to its tessellation, and every output says which it did. This policy says which probe answers which question, how to read the numbers, and what each one cannot tell.

## Reaching for It

- How thick a wall is, how wide a slot, where a cavity narrows: `maceff_agentcad probe rays`, along a line or a fan of lines.
- Which holes a part has, through or blind and how deep, how it was made, and where its axes are: `maceff_agentcad probe inventory`.
- Which parameters of a program matter, and which are dead: `maceff_agentcad probe knobs`.
- How one parameter moves the part across a range, before variants are exported or printed: `maceff_agentcad variants` (then `maceff_agentcad export --variants` writes them).
- A part's sections as loops, arcs and lines: `maceff_agentcad probe section` (`maceff-agentcad-probe-recover`); why a fillet fails, or a face's draft: `maceff-agentcad-probe-construction`.
- A part judged against an original: `maceff_agentcad compare` (`maceff-agentcad-compare`).

## CEP Navigation Guide

**1 Choosing the Probe**
- Which question does each inspection probe answer?
- When is a render, a count or a section the wrong tool?

**1.1 Exact and Sampled Sources**
- What does a program or STEP source give that a mesh does not?
- How does an output say which one it read?

**2 Rays: Material and Void Along Lines**
- What does a ray report, and for which sources?

**2.1 Lines and Fans**
- How is a line given, and how is a fan?
- How are fan angles counted?
- How far is a line followed, and where is that recorded?

**2.2 Reading the Intervals**
- What do entry, exit and length mean?
- What do clipped and enclosed say?
- How is a wall thickness read from a ray?

**2.3 What a Ray Cannot Tell**
- How far may a mesh and an exact source differ?
- What does a line that touches a surface, or lies in one, report?
- What does a warning about a mesh that is not closed mean?

**3 Inventory and the Census**
- What does inventory report, and for which sources?

**3.1 When the Census Cannot See Analytic Types**
- When do inventory and the iteration tray say the representation hides analytic types?
- What follows from that warning?

**3.2 Holes in Words**
- Which holes are through and which blind, how deep are they, and what steps do they have?
- What counts as open, as a slot or as a groove, and which holes can the inventory not name?

**4 Meshes in probe section**
- What changes when probe section is given an STL?
- Where are the flags that apply to every source documented?

**4.1 Loops from Triangles**
- How does a mesh loop differ from an exact one?
- How is a plane that passes through vertices, or lies in a face, read?

**4.2 Radial and Axial Extents**
- What are the radial and axial extents of a loop?
- How are the axis and its centre chosen, and when must they be named?

**5 Knobs: Which Parameters Matter**
- What does a knob sweep run, and how many builds does it cost?
- How is the base moved, and how is a delta given?

**5.1 Reading the Verdicts**
- What do live, saturated, dead, partial and refused mean?
- What does a dead verdict not prove?

**5.2 Variants: How a Parameter Moves the Part**
- What does a sweep build and measure, and when is it refused?

**6 Recipes**
- What do a width, an axis and a knob look like when measured, as commands?

**7 Constraints to Probe**
- Which limits of a probe are found by a command before its number is trusted?

**8 Integration with Other Policies**
- Which policies govern what surrounds these probes?

**9 Anti-Patterns**
- Which readings of these probes mislead?

**10 Evolution and Feedback**
- How does this policy change?

=== CEP_NAV_BOUNDARY ===

## 1 Choosing the Probe

- A wall, a floor, a bore, a gap or a rib along a direction: `maceff_agentcad probe rays`. It returns lengths, which a render cannot.
- Whether a parameter is worth tuning, and which ones the part ignores: `maceff_agentcad probe knobs`.
- What the whole part is made of (bounding box, volume, area, solid and face counts, face types, holes and round bodies, cylinder axes, loops on planes): `maceff_agentcad probe inventory`.
- The outline of the part on a plane: `maceff_agentcad probe section`, governed by the recover policy; section 4 covers an STL source.

A render is evidence of silhouette, orientation and gross error only. A number that a feature must meet (a wall of at least so much) is read from a ray or an inventory, never from a picture.

### 1.1 Exact and Sampled Sources

A build123d program or a STEP file is a boundary representation: every crossing of a line with a face is found exactly, and the numbers are the part's. An STL is a soup of triangles with no exact surface: the numbers are the tessellation's, to the tessellation's tolerance, and a polygon that approximates a circle is slightly smaller than the circle.

Every output names its kind. The rays record carries `kind` (`brep` or `mesh`) and `method`, and the text header repeats them; an inventory is always exact and refuses a mesh.

## 2 Rays: Material and Void Along Lines

`maceff_agentcad probe rays SOURCE` follows lines through a solid and reports, per line, the intervals of material and of void. SOURCE is a build123d program, a STEP file or an STL file. `-D VAR=VAL` (`--define`, repeatable) overrides a parameter of a program, as everywhere; it is ignored for a mesh, and the output says so. `--show N` caps the intervals printed per line (default 12; the cap is printed when it applies and the JSON keeps all), and `-o FILE` (`--output`) writes the record (schema `maceff_agentcad.probe.rays/1`) as JSON.

Rays need a solid. A face, a wire or an empty shape has no inside, and the command says so.

### 2.1 Lines and Fans

`--line X,Y,Z:DX,DY,DZ[:LEN]` (repeatable) is a line from the start point X,Y,Z along the direction DX,DY,DZ, which need not be a unit vector.

`--fan X,Y,Z:AX,AY,AZ:STEP[:FROM[:TO]]` (repeatable) is a set of lines that leave the point X,Y,Z on the axis along AX,AY,AZ, square to it, every STEP degrees. This is the reading for a bore, a boss or a turned part: from the axis outward, the radial wall in every direction. `--fan 5,0,0:0,0,1:45` gives eight lines, every 45 degrees about the Z axis through x=5, y=0, at the height of the point. `FROM` and `TO` limit the sweep (`TO` is included); the default is a full turn, which does not repeat its first line.

Angles follow the right-hand rule about the axis direction. 0 degrees is the world axis most nearly square to the fan axis (X, then Y, then Z when equally square): for an axis along Z, 0 degrees is +X and 90 degrees is +Y. Lines are labelled L1, L2, ... and F1@0, F1@45, ... (the fan's number and its angle).

A line is followed from its start, never behind it. Without a length it is followed through the part's bounding box, so a line begun far outside the part reports from where it enters; a line that misses the box reports no intervals and says so. `:LEN` on a line, or `--length L` for all lines without one, follows the line that far from its start instead. The range used is recorded on each line as `range` and `range_from` (`bounding box` or `length`).

### 2.2 Reading the Intervals

Each interval has a `kind` (`material` or `void`), an `entry` and an `exit` (distances along the line from its start, in the units of the part), their difference `length`, and the entry and exit points. Intervals tile the range with no gaps, alternating by kind. A line also carries totals: `material`, `void` and `enclosed_void`.

- `clipped_start` and `clipped_end` mark an interval that the end of the range cut short, not the part: a lower bound, never a thickness. A fan line begins on the axis, so its first interval is clipped when the axis lies inside a bore.
- `enclosed` on a void says material lies on both sides of it: a bore crossed, a gap in a wall, an internal cavity. A void that touches the start or the end of the range is open.
- A wall thickness is the `length` of a material interval that is not clipped, measured along a line square to the wall. An oblique line gives a longer interval, so aim the line along the wall's normal; a fan about a bore's axis is square to the bore wall everywhere.
- A depth is the length of the interval between two surfaces; a bore's diameter along a diameter line is its enclosed void.

### 2.3 What a Ray Cannot Tell

- A mesh differs from the exact part by its tessellation. A crossing on a curved wall can sit as far from the true surface as the tessellation's sagitta, and a line at a shallow angle to a surface moves the crossing by the sagitta divided by the sine of that angle. Compare mesh intervals with a tolerance of a few sagittas, not to the last digit, and expect a line that skims a curved wall to differ in kind.
- A line that only touches a surface (a tangent to a bore) does not open a gap. A line that lies in a face of the part is on its boundary and counts as material, for an exact source and for a mesh alike.
- A file that is cut short or damaged is refused by name, by every command that reads a part from a STEP file or an STL: the kernel answers such a STEP with an empty shape of volume 0, and the first half of an STL would pass for a whole mesh. A STEP that is whole and holds no shape, and the pointer git-lfs leaves in place of a file, are said to be that.
- A mesh that is not closed, or whose triangles are not consistently wound, has no inside along a line that crosses the fault. That line's record carries a warning, and its intervals are read from the crossing parity; repair or re-export the mesh before trusting intervals there. A mesh wound inward is read correctly.

## 3 Inventory and the Census

`maceff_agentcad probe inventory SOURCE` measures a build123d program or a STEP file exactly: bounding box, volume, area, validity, the solid, face, edge and vertex counts, the face census by surface type, its holes and round bodies in words (section 3.2), every cylindrical and conical face with its axis (origin and direction, never a centroid) and radius, and with `--planes` (x=, y= or z= followed by a number or `mid`) the closed loops where each named plane cuts the part. `--max-loops N` keeps at most N loops per plane, and each plane's count says how many were kept when it applies; without `--planes` there are no loops to cap, and it is named on stderr as ignored. `--show N` caps the printed face list. `-o FILE` (`--output`) writes the record as JSON, and `-D VAR=VAL` (`--define`) overrides a program's parameter; for a STEP file, which has none, it is named on stderr as ignored (and so in `probe rays`, where an STL's warning says the same).

### 3.1 When the Census Cannot See Analytic Types

A body converted to splines (a STEP written from a spline export, a mesh-to-solid result, many swept or lofted bodies) describes every surface as a BSpline. The census then counts no cylinders, cones, spheres or tori, and the cylinder list is empty, which looks like a finding and is the representation talking.

When 90 percent or more of the counted faces are BSpline, `probe inventory` prints a warning and records it in `census_notes` (for a compound it checks the whole shape, then each solid), and the iteration tray prints the same sentence in its warnings. Read the zero as unknown, not as none. To learn whether the part has a round feature, measure it: a fan of rays about the suspected axis (a bore shows as a constant radius in every direction), or the section loops on a plane across it.

### 3.2 Holes in Words

Under `holes and round bodies` the inventory names each hole once, and holes that differ in their place alone on one line with their number: `4 x hole d 3.2 along z, through, 10 long: at ...`. The record (`-o`) has the same as numbers under `holes`.

- **Steps.** Hollow round faces on one axis that meet end to end are one hole, its steps in order from the open end, or from the top: `d 6 for 8, then d 3.2 for 2` is a counterbore, `d 10 narrowing to 5 in 2.5` a countersink, `a point 2 deep` a drill's tip, `a ball for 3` a round end, `d 8 rounding to 6 in 1` a rounded rim.
- **Through or blind.** An end is open when there is no material 0.01 mm past it, asked in its middle and at eight places near its rim (for a slot, at five places along it). Where they differ the end is `open in part`: a floor that breaks into a cavity, a counterbore set beside its hole. So `through` means open at both ends, also for a hole that ends in a cavity of the part, and each wall of a tube that a drill crosses has a hole of its own. A blind hole's depth includes its tip, and is counted from the side it is open to.
- **Slots.** Two half-round ends of one radius that face each other with nothing between them are a slot, with its width, its overall length and which way that runs, and its depth.
- **The rest.** `round` is a pin, a boss or the outside of a turned part; `groove ... round a core` goes round material; `open at its side` is a hole whose wall is slit, with how far round it goes. `with something standing in it` is a hole that a bar, a pin or a neighbour's post fills in part, with the widest straight rod that still goes through (`rod` in the record, to about a fortieth of the hole's width). A snap pip or a modelled thread is told so too. What stands on the floor of a blind hole, no higher than the hole is wide, isn't looked for. `with something standing in its 6.5 step, 2.00 from its axis` is a wider step, a head's pocket or a countersink, that something stands in while the bore itself is clear (`clear` of that step in the record). A bore that its own steps narrow has nothing standing in it: its steps tell the width.

What it can't name: a hole that isn't round (a hexagon, a rectangle), a slot with steps, and a hole in a body of splines (section 3.1). `none` means no round ones. Whether a screw or a pin fits is not said here either; `maceff_agentcad fit` checks that against the other part.

## 4 Meshes in probe section

`maceff_agentcad probe section SOURCE` accepts an STL as well as a program or a STEP file; the file's suffix decides. The planes (`--planes`), the cap on loops (`--max-loops`), the number of lines printed (`--show`) and the JSON output (`-o`) behave as for an exact source and are described in `maceff-agentcad-probe-recover`, which governs the command. This section covers what an STL changes. `-D` is ignored for a mesh and the command says so.

### 4.1 Loops from Triangles

Each triangle is cut by the plane and the cut segments are joined into loops. A loop record has the keys of an exact loop (`edges`, `closed`, `n_edges`, `length`, `fit`, `total_on_plane`), and every edge is a `line`. Collinear segments are merged, so a flat face gives one edge however many triangles it is made of; a polylined circle stays a run of short edges, and `fit` reads a run of at least 12 as a circle with its radius and residual. `closed` is false for a chain that does not return to its start: a hole in the mesh.

The JSON carries `kind` `mesh` and a note, and the text says it too: the loops are the tessellation's section, not the part's exact edges, so lengths and radii are compared to a tolerance. A plane that passes exactly through vertices reads as moved a hair toward lower coordinates, so a face lying in it belongs to the part above it. At the lowest coordinate of the mesh nothing is below, so the plane reads as moved a hair up: a part standing on z=0 and cut at z=0 gives the outline of its bottom face, as the exact kernel does.

### 4.2 Radial and Axial Extents

Every mesh loop, and each plane over all its loops (including any a cap dropped), carries `extents`: the radial extent (the nearest and the farthest distance of the loop from an axis) and the axial extent (its lowest and highest position along that axis). These are the numbers a turned part or a profile is checked by.

`--axis x|y|z` names the axis the extents are measured about; the default is the normal of each plane, so a section at z=mid gives radii about the Z axis and an axial extent that is the plane's own coordinate. To read a profile through the axis, cut with a plane that contains it and name the axis: for a part turned about Z, `--planes y=0 --axis z` gives the distance from the axis to the wall as the radial extent and the height as the axial extent.

`--axis-center A,B` names where the axis passes, as the two coordinates across it in x, y, z order (for the Z axis, x then y). The default is the middle of the mesh's bounding box, which for a polygonal body of revolution is within a sagitta of the true axis; name the centre for a part whose axis lies elsewhere.

## 5 Knobs: Which Parameters Matter

`maceff_agentcad probe knobs SOURCE --knob NAME=DELTA` runs a build123d program that defines `build(**params)` at its base values and, for each knob, at the base plus DELTA and minus DELTA: two builds per knob and one for the base, never more, and the count is printed. `--knob` is repeatable, and a delta may be a percentage of the base, `--knob width=10%`. `-D VAR=VAL` (`--define`, repeatable) moves the base before the sweep, for a part that is worth tuning around a value other than its default. `-o FILE` (`--output`) writes the record (schema `maceff_agentcad.probe.knobs/1`).

Each run is measured six ways: volume, area, bounding-box size, solid count, the centroid, and the inertia tensor about the centroid (unit density: the three moments and the three products), and each side reports its change against the base. The centroid sees a feature moved one way; the moments of inertia see features spread apart or drawn together symmetrically, which leave every other measure as it was; the products see a symmetric move the moments cannot, such as two holes moved from one diagonal of a plate to the other.

Under each side's numbers the faces say what moved, as `maceff_agentcad compare` does (`changed` in the record): `4 x hole d 3.2 -> 3.5 along z, at ...`, `flat side towards +z: z 2 -> 2.4`. At most six lines, round sides that changed alike on one, with the way they moved (`towards +x`: a pattern shifted; `not all one way`: one that spread). Read them for what is missing or too much: a wall's knob that leaves the screw posts standing off the wall, a hole's knob that moves an edge.

A knob is a number: an integer's delta must be a whole number, and a boolean or a string is refused with a message. A run that does not build is recorded with its error, not hidden; a base that does not build stops the sweep.

### 5.1 Reading the Verdicts

- `live`: both sides change the part.
- `saturated`: one side changes the part and the other does nothing, so the knob is at a limit in that direction (a clamp, a minimum, a branch not taken). The record names the side that does nothing.
- `dead`: neither side changes anything the six measures or the faces can see. The parameter may be unused, shadowed, or overwritten before it is read.
- `partial`: one side does not build (a negative size, a fillet larger than its edge) and the error says why; `refused` means neither side builds.

A dead verdict names what was looked at, not a certainty. A knob that changes a label that is not built reads as dead, and a delta that stays inside a clamp or below a feature's resolution reads as no change. Sweep again with a larger delta, and read the program, before removing a knob.

### 5.2 Variants: How a Parameter Moves the Part

`maceff_agentcad variants SOURCE --sweep NAME=V1,V2,...` builds a build123d program at each value of one parameter (two or more, none repeated; `-D VAR=VAL`, `--define`, sets the others) and measures each build the six ways knobs does. It prints one row per value and, for each measure, how it moves along the sweep: `does not move`, `rises` or `falls` (every component one way as the parameter grows), or `moves, not one way`. `--measure NAME` (repeatable: `volume`, `area`, `size`, `solids`, `centroid`, `inertia`) narrows the measures; `-o FILE` (`--output`) writes the record (schema `maceff_agentcad.variants/1`).

A value that does not build, or builds an empty solid, is shown with its reason and left out of the comparison. Two values that build the same part by every measure are named (`SAME PART`): a clamp or a branch swallows part of the range. A sweep in which no measure moves is refused (`DOES NOT MOVE`, exit 1): every value builds the same part, so exporting the variants would make copies; fewer than two values that build is refused the same way. A sweep that cannot run (a parameter the program lacks, a value that is not a number, the swept parameter also set with `-D`) is refused with exit 2.

## 6 Recipes

How a plate was made, and how much wall stands between its middle hole and its edges: the inventory gives the holes' axes and radius, and a fan of rays from the middle hole's axis gives the wall in four directions.

```console
# recipe: examples
$ maceff_agentcad export examples/peg_plate/source/peg_plate.py -f step -D part=plate -o plate.step
Exported:
$ maceff_agentcad probe inventory plate.step
census {'plane': 6, 'cylinder': 3
3 x hole d 5 along z, through, 6 long: at x -15, y 0, z -3 to 3
cylinder r 2.5: axis through (0, 0, -4) along (0, 0, 1)
$ maceff_agentcad probe rays plate.step --fan 0,0,0:0,0,1:90 --length 12
brep, exact face crossings
F1@0: from (0.000, 0.000, 0.000) along (1.000, 0.000, 0.000)
void     t    0.0000 ->    2.5000
material 9.5000 in 1 run(s)
F1@90: from (0.000, 0.000, 0.000) along (0.000, 1.000, 0.000)
material 7.5000 in 1 run(s)
```

Each ray leaves the axis through the hole's void (2.5 mm, its radius) into material: towards the next hole along x the 12 mm ray ends still in material, and across the plate the wall to the long edge is 7.5 mm. Next: `--line` across the thinnest place to read it exactly.

Which knobs of a program move the part, and where a live knob moves it:

```console
# recipe: examples
$ maceff_agentcad probe knobs examples/peg_plate/source/peg_plate.py -D part=plate --knob pitch=2 --knob hole_d=0.5
knob pitch: base 15, delta 2
+2 -> 17: volume +0 (+0%), area +0 (+0%), bbox +0 +0 +0, solids +0, inertia +0 -1.508e+04 -1.508e+04
2 x hole d 5 along z: moved 2 mm, not all one way, at x -15, y 0; x 15, y 0
live: both sides change the part
knob hole_d: base 5, delta 0.5
3 x hole d 5 -> 5.5 along z, at x -15, y 0; x 0, y 0; x 15, y 0
live: both sides change the part
$ maceff_agentcad probe rays examples/peg_plate/source/peg_plate.py -D part=plate --line 10,0,0:1,0,0:12
void     t    2.5000 ->    7.5000  length    5.0000  (12.500, 0.000, 0.000) -> (17.500, 0.000, 0.000)  [enclosed]
$ maceff_agentcad probe rays examples/peg_plate/source/peg_plate.py -D part=plate -D pitch=17 --line 10,0,0:1,0,0:12
void     t    4.5000 ->    9.5000  length    5.0000  (14.500, 0.000, 0.000) -> (19.500, 0.000, 0.000)  [enclosed]
```

`pitch` spreads the three holes apart: volume, area, box and centroid stay as they were, and only the moments of inertia change, so among the numbers it is live by them alone. The faces say which holes moved, and how far; one ray along the row at both values finds the outer hole's 5 mm of void moved 2 mm out, from 12.5..17.5 to 14.5..19.5.

A peg's clearance swept before three test pegs are printed, read by the measures that say the peg got thinner:

```console
# recipe: examples
$ maceff_agentcad variants examples/peg_plate/source/peg_plate.py -D part=peg --sweep clearance=0.05,0.1,0.15 --measure volume --measure size
0.05: volume 267.606, size 4.95 4.95 14
0.15: volume 256.87, size 4.85 4.85 14
volume: falls
size: falls
```

Each step of 0.05 in clearance takes 0.05 off the peg's diameter, as the source says; the variants are different parts, so `maceff_agentcad export ... --variants clearance=0.05,0.1,0.15` is worth running. A sweep that read `DOES NOT MOVE` would mean the clearance never reached the peg.

## 7 Constraints to Probe

- An exact source gives exact crossings; a mesh gives its tessellation's: `maceff_agentcad probe rays SOURCE` says which on its first line (`brep` or `mesh`).
- A ray that starts inside material, or a line too short, reports a clipped stretch: `maceff_agentcad probe rays` marks it `[clipped at the start]` or `[clipped at the end]`.
- A census of mostly BSpline faces hides analytic types: `maceff_agentcad probe inventory` counts them, and a session warns when nine faces in ten are BSplines (section 3.1).
- Knobs says which sides move and how far, not what is left between them: a wall or a gap that a knob thins is read with `maceff_agentcad probe rays` or `maceff_agentcad probe section` at two of its values. A part of more than 2000 faces gets the numbers alone.
- A sweep is judged by the measures asked for: `maceff_agentcad variants SOURCE --sweep NAME=...` with every measure (no `--measure`) before a narrowed sweep's `DOES NOT MOVE` is believed.
- A knob's verdict holds only for the deltas tried: `maceff_agentcad probe knobs SOURCE --knob NAME=DELTA` at a second, larger delta shows whether a knob dead at a small step is dead.

## 8 Integration with Other Policies

- `maceff-agentcad-start`: where measuring a part sits among the goals.
- `maceff-agentcad-design-practice`: which practice each probe checks.
- `maceff-agentcad-session`: the tray after each iteration carries the census warning of section 3.1.
- `maceff-agentcad-probe-recover`: section loops of an exact source, fits and comparison; it governs `maceff_agentcad probe section` for every source, and section 4 here adds what an STL changes.
- `maceff-agentcad-policies`: how this and every other policy is found and read.

## 9 Anti-Patterns

- **Reading a clipped interval as a thickness**: an interval cut short by the range is a lower bound, whatever its length.
- **Trusting a zero from a spline census**: no cylinders counted is not no cylinders present when the census says it cannot see them.
- **Measuring a wall on a slant**: only a line along the wall's normal gives its thickness; aim it, or use a fan.
- **Comparing a mesh to the nominal to the last digit**: the tessellation is a stated approximation; the tolerance belongs to the comparison.
- **Judging a wall by its render**: a picture shows no thickness; ask a ray.
- **Reading mesh loops as exact edges**: a polylined circle has the tessellation's perimeter; read the fitted radius or the extents.
- **Calling a knob dead from one small delta**: a delta inside a clamp reads as no change; sweep a larger one.
- **Reading a saturated side as a broken knob**: it is at a limit, and the limit is the design's.

## 10 Evolution and Feedback

This policy ships with maceff-agentcad and changes with the commands it governs; a change to an inspection command's behaviour updates this policy in the same pull request.
