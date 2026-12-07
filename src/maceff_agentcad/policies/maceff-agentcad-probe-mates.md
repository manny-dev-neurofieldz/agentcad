# Probe Mates: What Occupies Each Void of a Part

**Type**: Capability Policy (assembly reading)
**Scope**: Any agent or person about to change a part that lives among other parts
**Status**: ACTIVE
**Commands**: maceff_agentcad probe datums, maceff_agentcad probe mates

## Purpose

A part's bores and windows are where its neighbours meet it. A redesign that fills a window it took for a lightening hole, or moves a bore a shaft relies on, passes every single-part check, because a single part cannot know what passes through it. The census reads the assembly before the part is changed: each bore and window of the part with the member that occupies it and the clearance, each void no member reaches, each member that overlaps the part, and each member that sits nowhere near it.

## Reaching for It

- Before changing a part that has neighbours: `maceff_agentcad probe mates PART --with MEMBER ...`, so every void is either named with what occupies it or marked as having nothing.
- A part's posing facts alone (axes, radii, windows, the box): `maceff_agentcad probe datums PART`.
- A mate already declared in both parts, measured with both bodies posed from their datums: `maceff_agentcad fit` (`maceff-agentcad-fit`). The census finds which features have mates; fit measures one.
- Widths and gaps along a line: `maceff_agentcad probe rays` (`maceff-agentcad-probe-inspect`).

## CEP Navigation Guide

**1 Datums**
- What does a part's datum listing hold, and how are cylinders grouped into features?

**2 The Census**
- Which features does the census count, when is a member a feature's counterpart, and when is it only beside it?
- What does it say about a member that overlaps the part, or sits outside its layer?

**2.1 Members**
- How is a member named, given parameters, moved, or offered as one of several alternatives?

**2.2 Unposed Members**
- What does the census say when it cannot place a member against the part?

**3 Recipes**
- What does a census of a plate and its peg say, and what does an unposed member look like?

**4 Constraints to Probe**
- Which limits of the census are found by a command before its verdicts are trusted?

**5 Integration with Other Policies**
- Which policies use the census?

**6 Anti-Patterns**
- Which readings of a census mislead?

**7 Evolution and Feedback**
- How does this policy change?

=== CEP_NAV_BOUNDARY ===

## 1 Datums

`maceff_agentcad probe datums SOURCE` reads a build123d program (with `-D`/`--define VAR=VAL` for its parameters) or a STEP file and prints its box, its cylindrical features and its windows; `--json` prints the record. A cylindrical feature is every cylindrical face on one axis line with one radius, joined: a bore when the material is outside it, a boss when inside, with the point where it starts on its axis and its length along it. A round that sweeps less than 135 deg (a corner, a fillet) is outline, as the census counts it: the printed list leaves it out and says how many there are, and `--json` keeps it, marked `"outline": true`. The round ends of a window (an obround slot's half rounds) are part of the window, likewise left out of the list and marked `"window_end": true`. A window is an opening that is not round: an inner loop of a planar face, the loop on the far face of a through opening counted once, with its depth.

## 2 The Census

`maceff_agentcad probe mates PART --with MEMBER ...` counts the part's bores and windows and, for each, every member that puts material inside the space it leaves (a bore's cylinder, a window's prism through the part). Each counterpart is given with the volume it puts inside the feature and its clearance: the distance from the member, cut to the feature's own layer, to the feature's walls, so a lid or flange resting on the part does not stand in for the gap inside. A member with nothing inside whose nearest point comes within `--near` mm (default 1) of the walls is listed **beside it**, with that distance, and does not count: a lid resting over a hole is beside it at 0. A feature nothing is inside is printed as **no counterpart found**. A geometry operation that fails (a boolean, a distance, a face whose axis cannot be read) is never read as a measurement: it is printed as `measurement failed:` with what it was measuring, the record lists it under `problems`, and a feature it touches is **not settled**, with the member named, instead of no counterpart found. A boss is listed in the record but not judged: its counterpart is a bore of another part, which that part's census finds.

A concave arc of the part's outline is counted by the angle it sweeps. Under 135 deg it is a corner or a fillet, not a void: such arcs are counted in one line and not judged. From 135 deg it is a seat (a half round measures about 180, sometimes just under), and its space is the segment its chord closes, not the whole cylinder, which would reach into its neighbours. The round ends of a window (an obround slot's half rounds) belong to the window and are not counted as bores of their own.

Each member is also reported on its own: its interference with the part in mm^3 (any overlap at all is reported), and its extent along the part's thinnest axis beside the part's own, said when it is not in the part's layer. `--json` prints the whole census. A member spec that is malformed, a missing `--with`, and a negative `--near` are refused by the flag, exit 2.

### 2.1 Members

A member is `PATH`, a STEP file or a build123d program, placed as modelled. `PATH?KEY=VAL&KEY=VAL` sets a program's parameters (one source can build several parts). `PATH@DX,DY,DZ` moves it, in mm. `PATH@DX,DY,DZ/RX,RY,RZ` turns it first, in degrees about the X, then the Y, then the Z axis through the origin, then moves it, so a STEP modelled upside down or on its side is posed in the spec, with no program written only to turn it. `A|B` names alternatives for one slot: each is judged against the same features and reported with its slot, so the census says which alternative occupies which void and which overlaps.

### 2.2 Unposed Members

A member whose box does not come within `--near` of the part's is **unposed**: it was modelled in another frame, or not placed at all, and no feature is judged against it. The census never drops it silently. It lists the candidates instead: each boss of the member, parallel to a bore of the part and no wider, that could sit in it, so the member can be moved there (`@DX,DY,DZ`, with `/RX,RY,RZ` when it must also turn) or posed from declared datums by `maceff_agentcad fit`.

## 3 Recipes

A plate and the peg that sits in its middle hole, as the example models them:

```console
# recipe: examples
$ maceff_agentcad probe datums examples/peg_plate/source/peg_plate.py -D part=plate
bore r 2.5: axis through [-15.0, 0.0, -3.0] along [0.0, 0.0, 1.0], length 6
bore r 2.5: axis through [15.0, 0.0, -3.0] along [0.0, 0.0, 1.0], length 6
$ maceff_agentcad probe mates examples/peg_plate/source/peg_plate.py -D part=plate --with "examples/peg_plate/source/peg_plate.py?part=peg@0,0,-3"
bore r 2.5 at [-15.0, 0.0, -3.0]: no counterpart found
bore r 2.5 at [0.0, 0.0, -3.0]: peg_plate[part=peg] (slot 1) in it 113.144 mm^3, 0.05 mm to its wall
bore r 2.5 at [15.0, 0.0, -3.0]: no counterpart found
member peg_plate[part=peg] (slot 1): no interference
```

One peg occupies the middle bore with 0.05 mm all round; the outer bores have nothing in them, which for this assembly is the truth (the plate takes three pegs and one is posed). In a part being redesigned, a void marked **no counterpart found** is either a real lightening hole or a member left out of the census; which one is decided before the void is changed.

The same peg modelled somewhere else is unposed, with the bores it could sit in:

```console
# recipe: examples
$ maceff_agentcad probe mates examples/peg_plate/source/peg_plate.py -D part=plate --with "examples/peg_plate/source/peg_plate.py?part=peg@100,0,0"
unposed: nowhere near the part. Candidates: boss r 2.45 at [100.0, 0.0, 0.0] could sit in bore r 2.5 at [-15.0, 0.0, -3.0]
```

## 4 Constraints to Probe

- A void reads empty when its member is left out: `maceff_agentcad probe mates PART --with ...` with every member of the assembly; a member not given cannot be found.
- A member in another frame is not judged: `maceff_agentcad probe mates` marks it unposed and lists candidates; place it with `@DX,DY,DZ` or pose it with `maceff_agentcad fit --mate`.
- Clearance is the nearest gap to any wall of the feature, not along a declared direction of motion: `maceff_agentcad fit A B --mate NAME` measures a declared mate inside its window, and its sweep the travel.
- An arc under 135 deg is not judged: a pin seated in a shallow notch of the outline is found through the window or bore around it, or not at all; `maceff_agentcad probe datums PART` lists every arc with its axis.
- A STEP's tessellation does not enter: the census uses exact shapes; a mesh member is refused by the loader with its reason (`maceff_agentcad probe datums MESH.stl` says so).

## 5 Integration with Other Policies

- `maceff-agentcad-start`: where reading an assembly sits among the goals.
- `maceff-agentcad-design-practice`: a void without a named counterpart blocks a redesign.
- `maceff-agentcad-fit`: measuring a mate once the census has found it.
- `maceff-agentcad-probe-inspect`: rays and the inventory, for what a census points at.
- `maceff-agentcad-policies`: how this policy is found and read.

## 6 Anti-Patterns

- **A census with a member missing**: every void it should explain reads empty; give every member.
- **An unposed member read as absent**: it was not judged; pose it and run again.
- **A member beside a feature read as its counterpart**: a cover resting over a hole is beside it; what is in the hole is a separate question.
- **A void filled on the census's word alone**: no counterpart found means nothing given occupies it, not that nothing ever will.

## 7 Evolution and Feedback

This policy ships with maceff-agentcad and changes with the census; a new feature kind or member form updates it in the same pull request.
