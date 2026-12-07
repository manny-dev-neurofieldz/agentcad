# Probe Flex: Strain, Stops and Pins of a Part That Bends

**Type**: Capability Policy (reading a compliant part)
**Scope**: Any agent or person sizing a spring arm, a snap, a pawl or any flat part whose job is to bend
**Status**: ACTIVE
**Commands**: maceff_agentcad probe flex

## Purpose

A part that bends is judged by what its geometry cannot show: how far it moves under a load, whether it lands on its stop first, how hard its root is strained when it does, and what a driving pin does to it. The flex probe answers those for one plane through the part, by linear plane stress on square cells, with gaps that close and rigid pins that push. It is a probe, not a full analysis: every number comes with the model's limits, and a case the model cannot settle is reported as **not settled**, never as a number.

## Reaching for It

- Sizing an arm, a snap or a pawl before printing it: `maceff_agentcad probe flex SOURCE --spec FLEX.toml`, so the root strain, the travel to the stop and the force are numbers, not guesses.
- Whether a stop is reached before the part yields: a `[[gap]]` in the spec; the probe gives the load at which it first closes.
- What a driving pin or a mating edge does: a `[[pin]]` carried along its path, step by step.
- Which voids and pins the part has, and what sits in them: `maceff_agentcad probe mates` (`maceff-agentcad-probe-mates`); the flex spec's regions are read from that census and the part's datums.
- Thicknesses and gaps along a line, to check a spec's regions: `maceff_agentcad probe rays` (`maceff-agentcad-probe-inspect`).

## CEP Navigation Guide

**1 The Model**
- What does the probe solve, and on what grid?
- Which limits are printed with every result?

**2 The Spec**
- Which tables does a spec hold, and how is a region named?
- How are loads, gaps, pins and watches written?

**2.1 Cases, Materials and Scales**
- How does one spec run several loads, materials and magnitudes?

**3 What It Reports**
- What does a result line say about gaps, strain, force and the watched points?
- When is a result not settled, and what does the probe say then?

**4 Recipes**
- What does a snap arm pressed past its stop look like, and pressed a set distance?

**5 Constraints to Probe**
- Which limits of the model are checked by a command before a number is trusted?

**6 Integration with Other Policies**
- Which policies does the flex probe work with?

**7 Anti-Patterns**
- Which readings of a flex result mislead?

**8 Evolution and Feedback**
- How does this policy change?

=== CEP_NAV_BOUNDARY ===

## 1 The Model

`maceff_agentcad probe flex SOURCE --spec FLEX.toml` cuts the part (a build123d program, with `-D`/`--define VAR=VAL` for its parameters, or a STEP file) at one plane, fills the section with square cells of the spec's grid, and solves linear plane stress for the spec's thickness. Gaps between named faces carry force only once closed; rigid pins push the part's boundary and never pull. Each result is solved from two starts, every contact as it stands and every contact closed, and must reach the same state.

The solver's bending is checked against closed form in the tests: a cantilever's tip deflection is within 1 % of Timoshenko's at a grid of 0.05 mm on a 1 mm beam, and a beam lands on a stop within 5 % of the beam formula's load. Stress is read as the average over a cell and its neighbours, away from holds, loads and contacts (the spec's `[solver].exclude`, default 0.3 mm), so a peak at a free surface reads low by about one cell over the half-thickness there (half the strain with two cells, a tenth with ten); each result says how many cells span the half-thickness at its peak and how low that reads, and gives the fraction of yield twice, as read and with that margin added (`of_yield_upper`). A finer grid reads closer. Every result ends with the model's limits: linear elastic plane stress, small displacement, frictionless penalty contact, one plane, constant thickness.

## 2 The Spec

A spec is TOML. `[section]` names the plane (`XY`, `XZ` or `YZ`), its `offset` along the third axis, the `grid` in mm, the `thickness` in mm and Poisson's ratio `nu` (default 0.34). Coordinates in the spec are the plane's two axes, in mm.

A region is `{circle = [u, v, r]}`, `{ring = [u, v, r_in, r_out]}`, `{box = [u0, v0, u1, v1]}` or `{segment = [[u, v], [u, v]], tol = mm}` (the nodes within `tol` of the segment, default 1.5 cells; a gap pairs only nodes on the part's boundary). `[[held]]` regions are fixed. A `[[load]]` has a `name`, a region `at`, and either `force = [Fu, Fv]` (N, shared by the region's nodes) or `travel = [du, dv]` (mm, the region moved; a zero component leaves it free that way, and the force the travel needs is reported). A `[[gap]]` has a `name`, a `pad` region, a `normal`, a `gap` in mm, and a `stop` region (another face of the part) or none (a fixed stop). With a stop, the gap must be the one the section has: the closest approach along the normal from a pad node to a stop node in line with it is measured, and a gap that differs from it by more than 0.6 of a cell is refused, naming both values, since the solve would otherwise land the pad at the stated gap, early or inside the stop. A `[[pin]]` has a `name`, a `centre`, a radius `r`, a path (`rotate = {about = [u, v], deg = D}` or `translate = [du, dv]`) and `steps`. A `[[watch]]` names a region whose displacement is reported along a `direction`, or radially from `radial_about`; with `clear = mm` it is judged against that distance. A `[[peak]]` names a region `in` which the peak strain is reported on its own, with no exclusion near contacts: the strain where the part's job is decided (an arm, a hinge), beside the overall peak.

### 2.1 Cases, Materials and Scales

Each `[[material]]` has a `name`, `E` and `yield` in MPa. Each `[[case]]` names its `loads` or its `pins`, the `gaps` it uses (default: all) and a `scale` list: each load is run at each scale, for each material. A pin case marches its pins along their paths. `--case NAME` runs one case; a name the spec does not hold is refused, exit 2, as is a spec entry that cannot be used (the message names the table and key).

## 3 What It Reports

For each case, material and scale: the load at which the first gap closes (exact, since the part is linear up to its first contact), each gap closed or open with the room left, the peak strain and where, each named peak, the stress in MPa and its fraction of yield, the force each closed gap's stop takes, the force a travel needs, and each watch: its linear displacement, the displaced position, and for a radial watch the size of a linear model's error there (about the square of the motion across the radius over the radius, since a linear field turns a rotation into a tangent). A watch with `clear` is **CLEAR** or **NOT CLEAR** by the linear displacement, and **WITHIN THE MODEL'S ERROR** when that is within the model's error of the clearance asked for: then the model cannot say, and an exact or nonlinear check decides. A pin step adds the force on the part and, for a rotating pin, the torque about its axis.

A result is **NOT SETTLED** when the contact set does not reach a fixed point within its passes (`[solver].iterations`, raised to the number of gap pairs plus ten, since a closed set that only shrinks frees at least one pair a pass; the reason says whether the set was still shrinking, then raise `[solver].iterations`, or changing back and forth), when the two starts end in different states, or when a pin ends inside the part's material (a false state of the contact model). It carries no number, and the command exits 1. `--json` prints the record; `--png DIR` writes the deformed shape at true scale coloured by stress, one figure per result and the last step of a pin march.

## 4 Recipes

A snap arm pressed at its tip, lightly and then past the post that stops it:

```console
# recipe: examples
$ maceff_agentcad probe flex examples/snap_arm/source/snap_arm.py --spec examples/snap_arm/source/snap_arm.flex.toml --case press
case press: a finger presses the tip | gap pairs post 19
  PETG x0.2: first gap to close: post at x0.347193; gaps post open (0.33916 mm left); peak strain 0.166 % at [0.15, 3.85]
  PETG x2: first gap to close: post at x0.347193; gaps post CLOSED (takes 1.874 N); peak strain 0.237 % at [0.15, 3.85]
```

The arm lands on the post at 0.35 N; at 2 N the root is strained less than at landing, because the post now carries the load and bends the arm back. If the landing strain were near the material's limit, the arm would be thickened or the gap shortened, and the spec run again.

The same arm pushed down a set distance, and the force that takes:

```console
# recipe: examples
$ maceff_agentcad probe flex examples/snap_arm/source/snap_arm.py --spec examples/snap_arm/source/snap_arm.flex.toml --case travel
  PETG x0.5: first gap to close: post at x0.823122; gaps post open (0.31405 mm left)...travel needs [0.0, -0.70326] N
```

## 5 Constraints to Probe

- The cut plane is one section: a part whose section changes through its thickness is read at the plane named; run `maceff_agentcad probe flex` at a second `offset` and compare.
- The grid sets how a surface reads: `maceff_agentcad probe flex` with `[section].grid` halved; a strain that moves by more than the answer can carry is not yet a measurement.
- A region that holds no cell is refused by name; `maceff_agentcad probe rays` across the region confirms the part is where the spec says.
- Large motion: `maceff_agentcad probe flex` with a `[[watch]]` that has `radial_about` and `clear` reports the linear displacement with the size of its error; a clearance within that error reads WITHIN THE MODEL'S ERROR, and the linear number alone is not trusted there.
- Contact is frictionless: a pin on a ramp that would lock by friction moves here; `maceff_agentcad probe flex --json` gives the pin force's two components, whose ratio is read against the friction angle.

## 6 Integration with Other Policies

- `maceff-agentcad-start`: where sizing a compliant part sits among the goals.
- `maceff-agentcad-probe-mates`: which voids hold pins, and which members load the part.
- `maceff-agentcad-probe-inspect`: rays and the inventory, for the spec's regions.
- `maceff-agentcad-design-practice`: a feature's job measured on the dimension the job depends on.
- `maceff-agentcad-policies`: how this policy is found and read.

## 7 Anti-Patterns

- **A flex number read as a full analysis**: the limits print with every result; a 3D part with changing section is read at more than one plane.
- **A not settled case rounded to a number**: it means the model could not say; change the steps, the grid or the spec, or settle it another way.
- **A stop assumed to act**: a gap closes in the result or it does not; a part sized as if its stop carried load, when the result says open, has no stop.

## 8 Evolution and Feedback

This policy ships with maceff-agentcad and changes with the probe; a new region, load or contact kind updates it in the same pull request.
