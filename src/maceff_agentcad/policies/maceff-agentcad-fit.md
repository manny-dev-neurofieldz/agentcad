# Fit and Mates: Testing a Mate with Both Bodies

**Type**: Capability Policy (assembly verification)
**Scope**: Any agent or person checking that two parts mate
**Status**: ACTIVE
**Commands**: maceff_agentcad fit, maceff_agentcad hardware

## Purpose

A mate stated in one part's program is a hypothesis; only a check with both bodies tests it. Every single-part instrument can pass while two parts meet line to line, bind on the way in, or miss each other by a millimetre. `maceff_agentcad fit` loads two parts (an exact shape, or a closed mesh for either), poses the second against the first, and measures overlap, clearance, the gap inside each declared window, and where the surfaces touch. This policy says how to declare a mate, how the pair is posed and measured, how to read the verdicts, and what is recorded.

## Reaching for It

- Two parts that must mate (a peg and its hole, a key and its slot, a lid and its rim): `maceff_agentcad fit`, with the mate declared in both parts, before either is printed.
- After any change to a mate's parameters: the same fit again; finalize runs every declared mate and records it (`maceff-agentcad-session`).
- A mate whose counterpart exists only as a mesh (an STL from OpenSCAD, a vendor, a scan of your own print): `maceff_agentcad fit` takes the STL on either side; its interference is an estimate, labelled as one (section 3.2).
- A part checked against an original it should match, rather than a part it should fit: `maceff_agentcad compare` (`maceff-agentcad-compare`).
- A clearance that depends on the printer and the material: `maceff_agentcad fit --printed LIBRARY` says what earlier prints leave of it (section 4.1); where nothing was measured yet, a printed plate of variants finds the real one (`maceff-agentcad-render-export`).

## CEP Navigation Guide

**1 Declaring Mates**
- Where is a mate declared, and what does each part state about its side?
- What do the datums fix, and what is left free when one is missing?

**1.1 The Assembly's Declaration**
- What does an assembly state about a mate that its parts do not?
- How does a mate name the two parts it joins?

**2 Posing the Pair**
- How is the second body placed when both parts declare datums?
- How is it placed when they do not?

**3 What Fit Measures**
- What do interference and clearance report, and what can neither show?
- Where do two parts overlap, how deep, and when does trimming not help?
- What is a window, and how is it measured?
- What does the contacts report answer that a window does not?
- What do the sampling options change?

**3.1 The Insertion Sweep**
- How is a part that binds on the way in found?

**3.2 A Mesh on Either Side**
- What does fit require of an STL, and what happens when it is open?
- Which numbers stay exact with a mesh on a side, and which become estimates?
- What does the fit record say about a mesh side and its resolution?

**3.3 Screws Through Both Parts**
- Do the screw holes of two parts line up, and does every screw of a pattern go in at once?
- How long must the screw be that holds them together?
- How does a mate say which screws hold it and how many, and when does that fail the fit?

**4 Verdicts**
- When does a window fail, and when is it unmeasured?
- What does the overall verdict say, and when does the command exit non-zero?

**4.1 The Gap Once Printed**
- What is left of a gap when both parts miss their design as earlier prints did?
- For which gaps does that forecast hold, and what does it leave unchanged?

**4.2 Screws, Nuts and Inserts**
- How large are the hole for a screw, the pocket for its head or nut, and the hole for a heat-set insert, and what is drawn to get them?
- Does a screw pass, bind or find room for its thread in the holes of a part that is drawn already, and does its head sit in the pocket?
- Is a screw of a given length long enough to get through its nut, and does it meet the bottom of a hole?
- Which screws would the holes of a part suit that somebody else drew?

**5 The Views**
- Which images does fit write, and how is overlapping material marked?

**6 Records**
- What does a fit record carry, and where is it written?
- What does session finalize do with declared mates?

**7 Recipes**
- What does a declared mate look like when it passes, and when the parts overlap?
- What does a fit against a mate that exists only as a mesh look like?

**8 Constraints to Probe**
- Which limits of a fit are found by a command before its verdict is trusted?

**9 Integration with Other Policies**
- Which policies govern the parts before and after a fit?

**10 Anti-Patterns**
- Which readings of a fit are wrong?

**11 Evolution and Feedback**
- How does this policy change?

=== CEP_NAV_BOUNDARY ===

## 1 Declaring Mates

A mate is declared under `[mates.NAME]` in an `maceff-agentcad.toml`, `job.toml` or `part.toml`. Each part declares its own side of the mate beside its source, in its own frame:

- `counterpart`: the other part's name;
- `axis`: a `point` and a `direction`, the axis the parts share (a bore and its pin, a slot's centre line);
- `key_line`: a `point` and a `direction` that fix the rotation about the axis;
- `rim_plane`: a `point` and a `normal`, the face the parts seat against;
- `window`, `nominal_mm`, `tol_mm`: a box `[x0, y0, z0, x1, y1, z1]` in this part's frame where the clearance is measured, the intended clearance, and the tolerance on it;
- `screw` and `screws`: which metric screw holds the two together and how many of them, `screw = "M3x12"` and `screws = 4` (section 3.3); one without the other is an error;
- `insertion` (the direction the part travels to assemble) and `dimensions` (named sizes, each with the `datum` it counts from) are read and kept for programs that use them; fit does not read them.

Vectors are three numbers. Directions and normals are normalised on load; a zero vector, a malformed entry, or a `rim_plane` or `key_line` without an `axis` is an error that names the mate and the key. An entry with only a window and a nominal stays valid.

Without a `key_line` on both sides the rotation about the axis is free; without a `rim_plane` on both sides the position along the axis is set by the axis points. Fit makes a fixed choice in each case and says so in its pose notes.

### 1.1 The Assembly's Declaration

An assembly (a project with part subprojects, or a print job) names the pair with `parts = [a, b]` and states the window, nominal and tolerance for it, and its screws, the window in the frame of the first part. Its parts state their own datums. In a project that is not an assembly, `counterpart` alone names the pair, the project being the other part.

## 2 Posing the Pair

`maceff_agentcad fit A B` keeps part A where it is and places part B:

- `--mate NAME` poses B from the datums both parts declare for NAME: B's axis onto A's axis, B's key line onto A's about it, B's rim plane onto A's along it. Each side is the nearest `[mates.NAME]` at or above that part's source; `--a-mates` and `--b-mates` name the file or folder instead, which is needed when one source builds both parts; they take effect with `--mate`, and alone each is named on stderr as ignored. A side with no declaration, or one without an `axis`, is an error that says what to declare, or to pose with `--map`. Given more than once, the first mate poses B and each further one is compared with it. The window and nominal are A's side's, or else those of the nearest declaration above it (an assembly's).
- `--map axis=x|y|z spin=DEG offset=X,Y,Z` turns B about the named axis and then moves it: the pose for a pair with no declared datums.
- `--offset X,Y,Z` with `--spin DEG` and `--spin-axis` is the same turn-then-move; `--mate` and `--map` each replace them. `--spin-axis` takes effect with `--spin`; alone it is named on stderr as ignored.
- With none of these, B stays as modelled, which is right when both parts are modelled in one assembly frame.

A build123d program whose `build()` takes `print_orient` is built with it false unless a define sets it, so parts meet in the assembly frame rather than in a print pose. `--a-define` and `--b-define` set each part's parameters; for a part that is not a program (a STEP file) they are named on stderr as ignored.

## 3 What Fit Measures

`interference_mm3` is the volume both bodies occupy (exact for two shapes, an estimate when a side is a mesh, section 3.2); zero is the only passing value for parts that must not overlap, and a boolean that fails is reported, never read as zero. `clearance_mm` is the smallest distance between the bodies; a line-to-line mate reads 0 here while every single-part instrument passes. Neither says where.

Two exact shapes that overlap get a line per place, largest first: each separate body of shared material with its volume, its depth, the point where it is deepest and its box. The depth is how far the faces of one part have to give way there, whichever part has less to give: a peg 0.05 mm too large in radius reads 0.05 mm. `(to the middle of part B)` means that no trimming of faces would do, because the overlap reaches the middle of that part; the parts are in the wrong place, or a hole is missing. `; all of part B is inside part A` says the same of a whole part. The six largest places have a depth, and `fit.json` lists every one under `overlaps` (`mm3`, `depth_mm`, `deepest`, `part`, `to_middle`, `min`, `max`). With a mesh on a side the places are not listed.

The kernel's cut of two shapes can fail without saying so: for some pairs of balls it gives the whole of the smaller one, marked as not valid. Such an answer is not used. The overlap is then estimated as with a mesh (section 3.2), its uncertainty widened by what the facets cut off a round surface, a line above it says why, and `fit.json` has `interference_cut_failed`.

A window is a box where one gap matters: a key tip, a flange, a hole wall. Per window, fit reports the smallest distance between the two surfaces inside the box, measured both ways over a lattice of points covering each surface (`min_mm`, with `p05_mm` the fifth percentile). A window in which one part has no surface says so; it is never read as clear. A window that holds two mates reports the nearer of them, so give each pair of faces its own window. Windows come from `--window NAME=x0,y0,z0,x1,y1,z1`, from `--mates-from PROJECT` and from `--mate`; when the parts are chosen with `part` defines, `--mates-from` keeps only that pair's entries.

Contacts answer where the parts meet, which a window answers only for the box it names. The points of A's surface lattice within `--contact-mm` (default 0.05; a negative value skips the report) of B's surface, measured to B's tessellated surface rather than to its sample points, are joined into regions; each region gives its centroid, its box and its closest distance. Points of B that come that close to A where none of A's does are regions too: a small B stands between the points of a large A.

`--step MM` sets the spacing of the surface lattice for windows and contacts (default: part A's bounding-box diagonal / 100). A finer step resolves smaller features and costs time; a minimum that changes when the step is halved was not resolved.

### 3.1 The Insertion Sweep

`--sweep x|y|z` with `--travel MM` and `--sweep-steps N` reports the interference with B moved along the positive axis by the travel (default 10 mm) and then back to its pose in N steps (default 10), so a part that binds on the way in is seen even when it fits once seated. A last line sums it up: free at every position tried, or from where to where it overlaps and by how much. A snap overlaps on the way by design; the exit status is that of the parts in place. `--travel` and `--sweep-steps` take effect with `--sweep`; alone each is named on stderr as ignored.

### 3.2 A Mesh on Either Side

Either part may be an STL instead of a STEP file or a program. Posing is unchanged: `--mate`, `--map` and `--offset`/`--spin` act on the mesh's triangles, and the datums live in the toml files beside the sources, not in the geometry. The mesh must be a closed surface. An STL with open edges (a hole in the skin, a missing facet) or non-manifold edges is refused before anything is measured, with exit 2 and the count of such edges and where the first one is, because an overlap is found by testing points for containment and an open skin has no inside.

With a mesh on a side, two things change and the rest does not:

- `interference_mm3` is an estimate, exact along z and sampled in x and y. A grid of columns covers the overlap of the two bounding boxes (about four million, never fewer than four along an axis, so a thin overlap is still resolved; a million at each `--sweep` position). A line along z through each column centre is crossed with the triangles of each body; between the crossings, where entries minus exits is positive, the line is inside, so each body fills a union of z-intervals in the column. The overlap in a column is the total length of the intersection of the two unions, and the volume is the sum of those lengths times the cell area. The columns are moved by a hair so no line runs along an edge or through a vertex. What is left is the error of reading each cell at its centre. The output says `~`, `ESTIMATED`, the column spacing and an uncertainty: for every cell, its area times the larger of the largest and the smallest column length among the cell and its eight neighbours measured from its own length (outside the box counts as zero), summed, plus the whole height of the box for a column whose crossings do not close. It is a bound when the length across a cell stays between its neighbours' extremes, which a surface that bends more slowly than the cell size does; it does not cover the tessellation of a shape, and it shrinks as the columns get finer. An overlap whose outline is thinner than the column spacing can be missed: when no column is inside both bodies but the surfaces come closer than the column spacing, the interference is printed `UNRESOLVED`, `fit.json` gives `interference_mm3` null with `interference_unresolved` true and the lattice's zero as `interference_estimate_mm3`, and the verdict is `unmeasured`: a gap and an overlap that thin cannot be told apart. Export a STEP from the source and fit that to settle it. The same estimate runs at each position of `--sweep` (fewer columns there, marked with `~`), under the same rule: a position where no overlap is resolved but the surfaces come closer than its column spacing prints `UNRESOLVED`, and its row has `interference_mm3` null and `unresolved` true.
- A shape on the other side is tessellated to a sag of a two-thousandth of its diagonal for the containment test, so an exact shape against a mesh is read to that tolerance.
- `clearance_mm`, the windows and the contacts use exact point-to-triangle distances from the points of a lattice on each surface (`--step` sets its spacing). With a mesh on a side the smallest clearance is read to the lattice spacing, stated beside it; it is 0 when the estimated interference is not.

`fit.json` and `--record` carry `mesh_sides` (for each mesh side: its source, triangle count and mean edge length), `interference_estimated`, `interference_spacing_mm` and `interference_uncertainty_mm3` (and, when unresolved, `interference_unresolved`, `interference_estimate_mm3` and `interference_note`), so a record says which side was a mesh and at what resolution. The cut views need exact shapes and are skipped, with a note on stderr, when a side is a mesh; the assembled and exploded views are written.

### 3.3 Screws Through Both Parts

`--screw M3` follows a screw through the pair as it is posed. Each place where a hole of A and a hole of B lie on one axis is told with what each hole does for that screw (`maceff_agentcad hardware`, section 4.2), and then:

- How far the two are out of line, and whether the screw still goes through. Two holes it passes leave it half the play of each: a 3.4 hole over a 3.4 hole leaves an M3 0.4. Over a thread or an insert only the one hole gives way, and 0.2 is left.
- Whether a pattern goes in together. A pair of holes can always be lined up; four can't. Where the worst pair is out of line, part B is shifted and turned about the screws' direction as well as it can be, and what is left is told. The pose itself is not changed: if the parts are held by something else, a pin or a rim, go by the pairs as placed.
- What holds the screw: the thread or the insert in one of the parts, else a nut, in its pocket or on the face. Two parts that both hold the thread are named, since such a screw doesn't clamp them.
- How long it must be: how much is clamped, where the nut or the hole ends, and the usual lengths that fit. In a thread or an insert those reach at least once the screw's diameter into the hole, or in a shallow one as deep as a nut is high, or all of it. Name a length, `M3x12`, and it says what that one does. Room between the parts is named and counts toward the length.
- A hole that ends on the other part, where that has no hole for the screw, with how far off the nearest one is. It may be the mistake itself, or a hole for something else.

A hole through the part that is a little wider than an insert wants counts as one the screw passes, since it is most often the plain hole of a larger screw (4.5 is an M4's), and both are said; a blind one counts as the insert's. Only holes near the screw's size are asked, so a partner drawn for another size shows as a missing one; `hardware --part` without a size says what it would suit. No head or nut gets to the bottom of a blind hole: where one would have to, nothing holds the screw. A nut slid into a slot from the side counts where the other part's head pulls it against its own part. Holes up to 10 mm apart are one screw's, a slot gives way along its length (two that cross, each along its own), and a hole with the other part's peg in it is left out. With `--printed` the holes are judged as they come out of the printer. Washers aren't counted, nor is it asked whether a tool gets to the head, or whether the nut and head have room on their face (`hardware --part` says that of each part by itself). By itself `--screw` reports and doesn't judge: neither the verdict nor the exit status changes. `fit.json` has it under `screws`, a record does not keep it, and a mesh on either side is refused.

Say how many screws hold the pair, and it is judged: `--screw M3x12 --screws 4`, or in the mate's table, which `--mate`, `--mates-from` and `session finalize` read:

```toml
[mates.lid]
parts = ["lid", "base"]
screw = "M3x12"
screws = 4
```

- A place counts when the screw goes through both parts as they are posed and holds: through the whole nut, or as deep in the thread or the insert as a nut is high (2.4 for an M3), or all of a hole that is shorter. A hole for a thread less than three turns deep (1.5 for an M3) doesn't hold, a rule of thumb for tapped sheet metal. One that is too long for its hole, binds, or is threaded in both parts doesn't count. With no length named, a place counts when one of the usual lengths would do; name an unusual one to have it judged.
- One side of the mate may say it, or the assembly. Where two of them say it and differ, that is an error that names both, and `session finalize` leaves the mate unfitted and says why.
- Fewer places than `screws` is a `fail`, and the command exits 1. More is a pass, and the count is told.
- A nut's height is the least that holds. A thread cut straight into plastic wants more, twice the screw's diameter as a rule of thumb: read how far the screw reaches from the place's own line.
- The pair is judged as posed. Where a shift of part B would line up as many holes as the mate has screws, the failing line says how far: if only the screws locate the two parts, the holes are right and the pose is off; if a pin or a rim holds them, the holes are wrong.
- The holes are judged as drawn, by `session finalize` too; add `--printed LIBRARY` to `fit` to judge them as they print.
- A mesh on either side makes it `unmeasured`, which is no pass. The record keeps the screw, both counts and the verdict under `screws`. The project's page shows them in its fit table.
- `--screw` asks about that screw instead of the declared ones, and says so. `--screws` without `--screw` is named on stderr as ignored.
- `--mates-from` with no `part` defines takes every mate of the project, those of other pairs too, whose screws then don't show up in this one: choose the pair with the defines, or name its mate with `--mate`.

## 4 Verdicts

A mate that says how many screws hold it is judged by them (section 3.3). A window with a `nominal_mm` gets a verdict: `fail` when its smallest clearance is below the nominal by more than the tolerance (`tol_mm`, default 0.05 mm), `unmeasured` when the window could not be read, and `pass` otherwise. An unmeasured window is never a pass. The verdict guards against too tight a mate: a clearance far above the nominal passes.

The overall verdict of a fit is `fail` (overlap beyond `--allow`, a failing window, or fewer screws that hold than declared), `unmeasured` (the overlap, a declared window or a declared screw could not be measured), `pass` (every declared nominal and count of screws met) or `measured` (numbers recorded, nothing declared to judge them by). The command exits 1 when a window fails, too few screws hold, or the interference exceeds `--allow` (mm^3, default 0), and 2 when the pose or the parts cannot be read.

### 4.1 The Gap Once Printed

A gap as drawn is not the gap in the hand: printed holes come out small and pegs often large. Where a library keeps sizes measured on its prints (`maceff-agentcad-records`, section 3.2), `--printed LIBRARY` says what is left of each window's smallest gap when these two parts miss their design as those prints did: on average, and from the worst hole with the worst peg to the best with the best. A size is measured across, so each side of the gap loses half of what the hole and the peg miss together. `--printer` and `--material` choose the prints, and are needed when the library has more than one kind; they take effect with `--printed`.

- It is for a gap all round or on both sides: a peg in a hole, a tab in a slot. A gap between two flat faces, or along the height of the layers, closes by another amount; `--printed` does not know which kind a window is.
- A kind that was never measured, holes or outsides, is taken as drawn and named. Parts that touch or overlap as drawn have no gap to take from, and the window says so.
- It is a forecast from other prints, so it changes neither a verdict nor the exit status. `fit.json` has it under `as_printed`; a record does not keep it.

### 4.2 Screws, Nuts and Inserts

Bought hardware is the other half of a mate that no program builds, and its sizes are looked up, not remembered. `maceff_agentcad hardware M3` gives what a screw of that thread needs of the part, for M2 to M8: the clearance hole (close, normal, loose), the hole to cut the thread in, the pockets for a socket head, a button head, a nut and a washer, the countersink, and the hole for a heat-set insert. Each row names its standard. An insert is told by its outside diameter, since the same thread comes in more than one: an M3 insert 4.6 mm wide wants a 4.0 mm hole, one 5 mm wide a 4.4 mm hole. Measure yours; another maker's sheet decides for its own. `--json` prints the same rows for a program to read.

- The sizes are the ones wanted on the print. With `--printed LIBRARY` each row also says what to draw, since a printed hole comes out smaller than drawn (`maceff-agentcad-records`, section 3.2). `--printer` and `--material` choose the prints. Only what lies across the layers' plane is corrected, and it is the mean of the holes measured: a hole lying on its side also sags at the top.
- A head's pocket is as much wider than the head as the normal hole is than the screw: a screw that can move in its hole takes its head along. So the pocket goes with the normal hole; with the loose one make it wider by as much. The countersink's depth is that of a 90 degree cone that ends at the normal hole. The nut's pocket has 0.2 mm of play across the flats, so that the nut drops in and cannot turn.
- A blind hole for an insert is drawn about 1 mm deeper than the insert is long, for the plastic it pushes ahead, and keeps the wall the row names.
- Write the size into the program as a named parameter, with where it comes from: `bore = 3.54  # M3 normal clearance, 3.4 on the print`. Then check the pair: the screw's path, and a tool's way to its head.

A part that is drawn already is asked with `--part PART`, a STEP file or a program (`--define`, or `-D`, sets its parameters). For each hole near the named size the command says whether the screw passes, binds, can have its thread cut there, or neither; where something stands in the hole (a bar, a pin, a neighbour's post), how much of it that leaves, and what the screw does in the rest, `blocked` where that is too narrow even for a thread; which heads the round pockets and countersinks of that hole take and how deep they sit, or how near the axis something stands in them that keeps the head out (in a six-sided pocket or a nut's slot nothing of the kind is looked for); whether the flat face round its end leans, so that a head lies on one edge (of a round face it isn't said); whether a six-sided pocket at its end, or a slot from the side, takes the nut; and which inserts go in. With `--printed LIBRARY` the holes are judged as they come out of the printer, which is where a hole drawn with little play turns from passing to binding.

- Leave the size out, `hardware --part PART`, and each hole is told with every screw of M2 to M8 it would suit: those that pass it, can cut their thread in it, or have an insert it is for, each with what its pockets take. Ask that first of a part somebody else drew, then name the screw. It says what would go in, not what the hole is for: a hole of 2, 5 or 10 mm may as well be for a pin, a shaft or a wire, and one of 3.4 passes an M3 and takes the thread of an M4. A hole up to 0.3 wider than an insert wants is told with that insert only where no screw passes it. So is one drawn for an insert that comes out of the printer narrower (`--printed`), with how much: draw it wider by that. A pocket that fits one head or nut is the best hint there is.
- With a size named, the holes that are not near it are counted with their widths: look there for one drawn far off.
- It reports and doesn't judge, so the exit status is 0 whatever it finds: whether a hole was meant to pass the screw or to hold its thread is yours to say.
- A hole's narrowest round step decides what the screw does. A nut's pocket is read where its six sides stand round the hole's own axis at the hole's end. One that the nut can't get into from outside is told as one to drop the nut into during a paused print. A pocket parted from its hole by up to 0.6 mm is told with it, and the material between is named: a layer printed as a bridge, which is drilled through afterwards. A slot is read where two walls stand at one distance from the hole's axis and it is open at the side: its width holds the nut, its height is what the nut has along the screw, and behind the hole it needs room for the nut's corner. The holes over and under such a slot are two, and each names it. A room closed on all sides with no six walls isn't read, nor a square nut's, nor a pocket that runs into its neighbour: silence doesn't mean that there is none. Nor is it told whether a tool gets to the screw. A mesh is refused.
- An end without a pocket puts the head, or the nut, on the face. Material that stands over that face nearer to the hole's axis than the smallest head or the nut needs is named with its distance, up to the height of that head or nut, so an overhang counts too; a nut is told apart by the room to lie there and the room to be turned. Only the hole's own body is asked, and a head that reaches over an edge is not named, since a boss is often drawn that way. At a hole for an insert nothing is said of that, since the other part lies there.
- Round a hole or a pocket that takes an insert, or is up to 0.3 wider than one wants, the thinnest material is measured, square to the hole and as drawn, and named where it is less than the insert's row wants (half of what the hole was drawn wider counts as material, since a print gives it back): the heat and the pull of the screw split a thin wall. Where the hole goes into a slanted or a round face, or through a chamfer, the slope itself isn't taken for a wall, up to 45 degrees from square to the hole; in a steeper face it is.
- Name a length, `M3x12`, and each hole says how far that screw gets: through the nut and how far past it, short of it, how much of its thread is in the hole, or that it meets material before its head sits. In a hole or a pocket that takes a heat-set insert it adds which of the usual lengths the screw goes through and how far it reaches into the others, the insert flush with the mouth it is set from, in a hole open at both ends the one the screw comes from (set from the other end it gives other numbers): too short a screw holds by a few turns and pulls the insert out. The head sits in the hole's own pocket or countersink where there is one, else on the face; a cylindrical head's length begins under the head, a countersunk one's at its top. Where another part lies between, `--over MM` gives its thickness, and the head sits on that. Where the two ends of a hole give different answers, each is named, `from +z`. An end with less room before it than the screw is long is left out, and a hole with no other is told as one the screw doesn't get into. How much thread is enough is yours to decide. Single numbers below 2 are a pitch (`M3x0.5`); write both as `M3x0.5x12`.

## 5 The Views

With `-o`/`--output-dir DIR`, fit writes `fit.json` and its views, part A grey and part B blue in each: `fit_assembled.png` and `fit_exploded.png`, seen from the side B leaves to, where the second draws B away along the axis to that side; `fit_cutaway.png`, both parts cut open along the plane through the mate's axis and key line; and `fit_section_1.png` and `fit_section_2.png`, the two planes that contain the axis. Overlapping material is filled in one flat red in the cutaway and both sections. The frame is A's side of the mate when the pose came from datums; otherwise it is B's bounding-box centre with z as the axis. The numbers on a section's axes count from the mate's axis point; without a mate they are A's own coordinates.

A view shows where to look; the numbers in section 4 decide. Look at every view before acting on it.

## 6 Records

`--record` writes a fit record into the fit table of print manifests (`exports/NAME.print.json`): with no project named, into each part's own project (under `--mate`, the folder where the part declares its side; otherwise the project holding its source); with projects named, into those. A record carries when it was measured, the mate, both sources and their defines, a snapshot of each source (its SHA-256, that of each module it imports from its own folder, and every `build()` parameter's value with the defines applied), the pose, the numbers, the window verdicts and the overall verdict. Files are named from the folder of the project the record is in, so a library can be moved or read on another machine. A later fit of the same mate, parts and defines replaces it, from whatever folder it is run and whichever part is named first. A project without a manifest is reported, not created: finalize it first. A named project that does not exist is refused before anything is measured (exit 2).

`maceff_agentcad session finalize` fits every mate the project declares and records it. The pair comes from `parts = [a, b]`, or from `counterpart` in a project that is not an assembly. Each name is a part subproject's latest iteration, or a value of the project source's `part` parameter. Both parts' own declarations pose the pair when both state datums; otherwise the pair is fitted as modelled and the pose notes say so. The record goes to both parts' manifests and to the project's, in place of the last finalize's record of that mate. The record of a mate that no `[mates]` table declares any more is taken out, and said; a fit run by hand stays. What is measured is the copy the session keeps of the latest iteration; the snapshot names the file that copy was read from, so an edit of that file shows as a fit to re-run. After the edit, iterate and then finalize: a finalize alone measures the old copy again, and the fit stays owed. A mate that cannot be fitted is reported with the reason and does not stop the finalize; a failing fit is printed and does not change finalize's exit status.

Fit reads build123d programs and STEP files as exact shapes and STL files as closed meshes; any other part is refused with the reason. An exact shape needs a solid: a part made of surfaces alone has no inside, would overlap nothing, and is refused with exit 2 however closed it looks. Faces that belong to no solid beside one that does are left out of the interference; the command says how many, and `fit.json` keeps the count under `loose_faces`.

## 7 Recipes

The peg and plate example declares its mate in both parts; one source builds both, so each side says where its part declares its half:

```console
# recipe: examples
$ maceff_agentcad fit examples/peg_plate/source/peg_plate.py examples/peg_plate/source/peg_plate.py --a-define part=plate --b-define part=peg --mate middle_peg --a-mates examples/peg_plate/parts/plate --b-mates examples/peg_plate/parts/peg
pose: no key line on both sides: the spin about the axis is free
interference 0 mm^3; clearance 0.05 mm
window middle_peg: PASS (clearance 0.05 mm; nominal 0.05 +/- 0.05 mm)
```

No overlap, and 0.05 mm all round in the window, which is the nominal. The pose note is read too: the spin is a choice fit made, harmless for a round peg and not for a keyed one. Next: `--record` writes the result into both parts' manifests (section 6).

The same pair with the peg 0.1 mm oversize, and an insertion sweep along the axis to see where it starts to bind:

```console
# recipe: examples
$ maceff_agentcad fit examples/peg_plate/source/peg_plate.py examples/peg_plate/source/peg_plate.py --a-define part=plate --b-define part=peg --b-define clearance=-0.1 --mate middle_peg --a-mates examples/peg_plate/parts/plate --b-mates examples/peg_plate/parts/peg --sweep z --travel 4 --sweep-steps 2
# exit 1
interference 4.76 mm^3; clearance 0 mm
overlap in 1 place:
4.76 mm^3, 0.05 mm deep at
window middle_peg: PASS
insertion at 4 mm out: interference 1.587 mm^3
insertion at 0 mm out: interference 4.76 mm^3
fit: INTERFERENCE (the bodies overlap)
```

The window still reads PASS: a window's verdict guards against too tight a gap within its tolerance, and an overlap reads as a gap near zero. The interference decides, and the command exits 1. The place says how much to take off: 0.05 mm all round, and its box is the whole wall of the hole. The sweep shows the overlap growing with depth from the first millimetres in, a peg too large all along rather than a burr at the bottom. Next: change the part the mate belongs to, and fit again.

The pair as drawn again, and what is left of the gap on a printer whose prints were measured:

```console
# recipe: fixtures
$ maceff_agentcad fit examples/peg_plate/source/peg_plate.py examples/peg_plate/source/peg_plate.py --a-define part=plate --b-define part=peg --mate middle_peg --a-mates examples/peg_plate/parts/plate --b-mates examples/peg_plate/parts/peg --printed fixtures/records_library
window middle_peg: PASS (clearance 0.05 mm; nominal 0.05 +/- 0.05 mm)
as printed (MK4, PLA: holes 0.15 mm small, outsides 0.05 mm large; 3 size(s) measured):
window middle_peg: about -0.050 mm left of 0.050 on each side, from -0.055 to -0.045: they would bind
```

The fit passes as drawn and would bind as printed. Next: decide how much play the pair needs on each side once printed, raise the `clearance` by twice what is missing to get there, and fit again. Here 0.05 mm is missing before there is any gap at all, so 0.05 mm of play takes 0.2 mm more `clearance`: 0.3 instead of 0.1.

The holes for an M3 screw, and what to draw for them on that printer:

```console
# recipe: fixtures
$ maceff_agentcad hardware M3 --printed fixtures/records_library
clearance hole, normal         3.40 -> draw 3.55   (ISO 273)
hole for an insert 4.6 wide    4.00 -> draw 4.15   (CNC Kitchen; the insert 3, 4 or 5.7 long, its hole 1 deeper, 1.6 of wall around it; ruthex asks for up to 0.1 less)
drawn for MK4, PLA: its holes come out 0.15 mm small on average
```

Next: name the size in the program, and print one hole before a plate of them.

The other way round, the example plate with 3.2 mm holes, asked for an M3 screw on that printer:

```console
# recipe: fixtures
$ maceff_agentcad hardware M3 --part examples/peg_plate/source/peg_plate.py -D part=plate -D hole_d=3.2 --printed fixtures/records_library
M3 in the holes near its size, as printed:
3 x hole d 3.2 along z, through, 6 long
3.05 across once printed
binds: 3.2 is the least it passes freely
judged for MK4, PLA: its holes come out 0.15 mm small on average
```

Without `--printed` the same holes read "passes, as in a close hole (3.2)". Next: draw them 3.55, the normal hole's row above, and ask again.

Whether a screw 12 long holds 2 mm of another part on that plate:

```console
# recipe: examples
$ maceff_agentcad hardware M3x12 --part examples/peg_plate/source/peg_plate.py -D part=plate -D hole_d=3.4 --over 2
passes, as in a normal hole (3.4)
12 long, with its head on 2 of another part, it stands 4.00 out at the far side
```

A nut is 2.4 high, so it goes on with 1.6 to spare. Next: set the nut into the plate, and ask how far the screw gets then.

Which screws the holes of a part would suit, where nobody wrote it down:

```console
# recipe: examples
$ maceff_agentcad hardware --part examples/peg_plate/source/peg_plate.py -D part=plate -D hole_d=3.4
3 x hole d 3.4 along z, through, 6 long
M3: passes, as in a normal hole (3.4)
M4: its thread can be cut here (3.3 wanted)
```

Next: choose by what the part is for, and ask again with that screw named.

Two of the example plates laid on each other, with holes for an M3:

```console
# recipe: examples
$ maceff_agentcad fit examples/peg_plate/source/peg_plate.py examples/peg_plate/source/peg_plate.py --a-define part=plate --b-define part=plate --a-define hole_d=2.5 --b-define hole_d=3.4 --map offset=0,0,6 --screw M3
interference 0 mm^3
3 x M3 along z at
with its head on the face of part B: 6.00 clamped, to where its thread begins in part A, 12.00 to the end of that hole
```

Next: pick a length from the line's end, and ask again with `--screw M3x10`.

A part built in build123d against the STL of its mate: the peg is exported to a mesh, then the plate program is fitted against it with `--map`, the offset seating the peg in the plate's middle hole as the assembly does (3 mm below the plate's centre plane).

```console
# recipe: examples
$ maceff_agentcad export examples/peg_plate/source/peg_plate.py -D part=peg -o peg.stl
Exported:
$ maceff_agentcad fit examples/peg_plate/source/peg_plate.py peg.stl --a-define part=plate --map offset=0,0,-3
part B is a mesh
interference ~0 mm^3 (ESTIMATED...clearance 0.04
```

The interference line says it is an estimate and gives the column spacing and the uncertainty after the number; the clearance is the 0.05 mm the hole was drawn with, read to the lattice spacing printed after it. Seeded overlap: the same peg moved 0.2 mm sideways leans 0.15 mm into the hole wall.

```console
# recipe: examples
$ maceff_agentcad export examples/peg_plate/source/peg_plate.py -D part=peg -o peg.stl
Exported:
$ maceff_agentcad fit examples/peg_plate/source/peg_plate.py peg.stl --a-define part=plate --map offset=0.2,0,-3
# exit 1
interference ~...ESTIMATED
fit: INTERFERENCE (the bodies overlap, by estimate)
```

The estimate turns positive, about 3.8 mm^3 with an uncertainty near an eighth of it: the overlap's outline in x and y is where the columns sample, and the bound is the cells that outline crosses. Next: for a verdict that must hold to a tenth of a millimetre, export a STEP from the source and fit that.

## 8 Constraints to Probe

- A mate is posed only from datums both parts declare: `maceff_agentcad fit A B --mate NAME` refuses a side with no `[mates.NAME]`, saying where it looked and what to declare.
- The spin and the seat are fit's choices when a key line or a rim plane is missing on a side: `maceff_agentcad fit` says so in its pose notes; read them before trusting a keyed or seated pair.
- A window's minimum is resolved only to the lattice step: `maceff_agentcad fit ... --step MM` at half the step must give the same minimum, or the feature was not resolved.
- A part that fits seated can bind on the way in: `maceff_agentcad fit ... --sweep AXIS` reports the interference along the travel.
- A mesh must be closed to be fitted: `maceff_agentcad fit A.step B.stl` refuses an open or non-manifold STL, exit 2, naming the file and how many edges are open; repair the mesh, or export a STEP from the source (`maceff_agentcad export -f step`) where one exists.
- With a mesh on a side the interference is an estimate: `maceff_agentcad fit ... --offset ...` prints `~` and `ESTIMATED` with the column spacing and uncertainty, and `fit.json` says `interference_estimated`; a seeded overlap is found with its bound, and one the columns miss while the surfaces come closer than their spacing is reported `UNRESOLVED`, never as zero.
- A record is written only where a manifest exists: `maceff_agentcad fit ... --record` reports a project without one; finalize it first.

## 9 Integration with Other Policies

- `maceff-agentcad-start`: where a fit sits among the goals.
- `maceff-agentcad-design-practice`: why a mate is a hypothesis until both bodies are posed.
- `maceff-agentcad-session`: finalize runs the declared mates; the print manifest carries the fit table.
- `maceff-agentcad-records`: what a fit record must hold wherever it is kept (a manifest, or a part record's `[fit.<mate>]` table), and the check that reads it.
- `maceff-agentcad-policies`: how this policy is found and read.

## 10 Anti-Patterns

- **An estimate printed as a volume**: with a mesh side the interference carries an uncertainty; quote it with the `~` and the spacing, never as an exact cubic millimetre figure.
- **A render as the fit**: an assembled view looks the same at 0.0 mm and at 0.6 mm; read the clearance, the windows and the contacts.
- **An empty window read as clear**: a window where one part has no surface measures nothing; move the box.
- **A free spin read as a pose**: with no key line on both sides, the rotation is a choice fit made, not a fact about the parts.
- **A number written twice**: a window or nominal typed into a toml by hand drifts from the program that places the parts; generate it from the same parameters, or derive the datums from the parts.
- **A pass read as a good fit**: the verdict guards against tight; a loose mate passes. Compare the clearance with the nominal.

## 11 Evolution and Feedback

This policy ships with maceff-agentcad and changes with the command it governs; a change to fit's behaviour, to the `[mates]` contract or to the fit record updates this policy in the same pull request.
