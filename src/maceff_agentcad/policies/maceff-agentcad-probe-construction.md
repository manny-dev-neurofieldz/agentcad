# Construction Probes: Why a Fillet Fails, and Whether a Part Releases

**Type**: Capability Policy (inspection)
**Scope**: Any agent or person whose fillet or chamfer will not build, or whose part must leave a mold or a die
**Status**: ACTIVE
**Commands**: maceff_agentcad probe fillet, maceff_agentcad probe draft

## Purpose

Two construction questions recur and cannot be answered from the finished part. A fillet that fails was asked of edges that existed at the moment of the call, often next to a tiny step left by an earlier operation, and later operations may remove those edges before anyone looks. A part meant to leave a mold, a die or a support needs every side face leaning the right way, and a render does not show a degree. `maceff_agentcad probe fillet` finds the call that fails and reports its edges as they were; `maceff_agentcad probe draft` measures the draft of every face against a pull direction. This policy says what each reports and how to act on it.

## Reaching for It

- A fillet or chamfer that fails, or builds in one revision and not the next: `maceff_agentcad probe fillet`, which finds that call and reports its edges as they were.
- Whether a part leaves a mold, a die or a support: `maceff_agentcad probe draft` against the pull direction.
- A fillet that built but may not be there: the face census and its change after the feature (`maceff-agentcad-build123d`, section 3).
- A width, an axis or a knob: `maceff-agentcad-probe-inspect`.

## CEP Navigation Guide

**1 Why a Fillet Fails**
- Which fillet or chamfer call of a program is looked into?
- What does the probe report about the selected edges and the part they belong to?

**1.1 Acting on the Result**
- What does a short step beside the chain mean, and what is the fix?
- Why is shrinking the radius until it builds the wrong fix?

**2 Draft Against a Pull Direction**
- How is draft measured on each face, and with what sign?
- Which faces are not judged, and why?
- How is a minimum draft enforced?

**3 Recipes**
- What does a fillet probe and a draft check look like, as commands?

**4 Constraints to Probe**
- Which limits of the construction probes are found by a command first?

**5 Integration with Other Policies**
- Which policies cover the construction these probes diagnose?

**6 Anti-Patterns**
- Which ways of handling a failing fillet or a draft check mislead?

**7 Evolution and Feedback**
- How does this policy change?

=== CEP_NAV_BOUNDARY ===

## 1 Why a Fillet Fails

`maceff_agentcad probe fillet PROGRAM` runs a build123d program (any other source is refused, by name) and records every call of `fillet` and `chamfer` it makes, the functions and a solid's own methods of those names, leaving the program unmodified. It looks into the first call that fails, also one whose exception the program swallows; when all of them build, into the first. `--at fillet` or `--at chamfer` and `--index` (counting from 0) choose another, and a program with fewer such calls is an error that says how many it saw. `-D`/`--define VAR=VAL` overrides the parameters of the program's `build()`. A program that fails before any such call is reported by the line it fails at.

The probe reports:

- the call, its line, the size the program asks for, and whether it builds; the program's other calls with it;
- the live part the selected edges belong to: volume, solid count, face and edge counts, validity;
- each selected edge: type, length and midpoint, marked SHORT when shorter than `--short` (default 0.2 mm);
- every short edge of the live part that touches the selection: the steps a fillet runs into;
- for a call that fails, about the largest size the whole selection takes, and what each edge takes alone. When each takes the full size alone, they run into each other: two opposite edges of a narrow face, for one. The probe then names the pairs that already fail together, with the distance between the two and about the size they do take together; the pair that takes least sets the limit and comes first. Where no pair sets it (the three top edges of a triangular block, for one), it says that it takes more than two. `--radii` tries the sizes you name instead, also on a call that builds;
- whether the live part is watertight.

On a sketch the selection is corners: each is given with the lengths of the two sides that meet there.

`-o`/`--output` writes the record as JSON. Select edges from the part (`part.edges()`, or a face's edges); edges built apart from the part carry no parent, and the probe says so.

### 1.1 Acting on the Result

A fillet that fails is pointing at an artifact. The usual one is a step or a line under a fifth of a millimetre left beside the chain by an earlier operation: a boolean that stopped just short, two levels that differ by a rounding. Find it in the steps list, remove what made it, and size the radius beside its neighbours. The largest size that builds is a clue, not the fix: a limit that equals another dimension (a corner's radius, half a face's width) says what the fillet runs into. Shrinking the radius until the call succeeds keeps the artifact and changes the design to fit it. Test a fillet at the step where it is applied, on the live part: the finished part may no longer have the edges the call selected.

## 2 Draft Against a Pull Direction

`maceff_agentcad probe draft SOURCE` takes a STEP file or a build123d program and measures, at a grid of `--samples` by `--samples` points on every face (default 7), the angle between the face and the pull direction: the arcsine of the outward normal's component along the unit pull. A positive draft releases, zero is a wall that drags, and a negative one is an undercut that locks; the sign rule is the same for a pocket and a boss. A curved face reports its range. `--pull x,y,z` sets the direction (default `0,0,1`). A face within one degree of perpendicular to the pull everywhere (a floor, a top, a parting face) is listed as perpendicular and given no draft: the probe says what it cannot judge instead of folding it into a number.

Side faces that lock are named whenever there are any (the worst three), and those with no draft are counted. `--min-draft DEG` judges the side faces: those whose smallest draft is under it are listed as UNDERCUT, no draft or too little, worst first (up to `--show` lines, default 12; without `--min-draft`, `--show` is named on stderr as ignored), and the command exits 1 when there is any. `-o`/`--output` writes the record as JSON, and `-D`/`--define` overrides a program's parameters (named as ignored for a STEP file). An STL is refused by name: draft is read on exact faces.

## 3 Recipes

The peg's chamfer, probed at the call that makes it: the edge it was asked of, and whether a size twice as large would still build.

```console
# recipe: examples
$ maceff_agentcad probe fillet examples/peg_plate/source/peg_plate.py --radii 1.0 -D part=peg
chamfer call 0 in examples/peg_plate/source/peg_plate.py: 1 edge(s) selected, size 0.5, line 21: builds
edge 0: circle 15.394 mm
whole selection at 1.0: ok
watertight: yes
```

One circular edge, the peg's top: the chamfer builds as written and is safe to grow to 1 mm. Asked for a call the program doesn't make, the probe refuses with the count it saw:

```console
# recipe: examples
$ maceff_agentcad probe fillet examples/peg_plate/source/peg_plate.py --at fillet -D part=peg
# exit 2
no fillet call number 0 (saw 0)
$ maceff_agentcad probe draft examples/peg_plate/source/peg_plate.py -D part=peg
2 side face(s), draft +0.000 .. +45.000 deg; 2 perpendicular to the pull (not judged)
no draft, it drags: 1 face(s)
```

Pulled along +z the peg's wall has no draft (0 degrees) and its chamfer 45; top and bottom are perpendicular and not judged. A mold for this peg would drag on its wall: add draft, or pull it another way.

## 4 Constraints to Probe

- Only a program makes calls: `maceff_agentcad probe fillet` refuses a STEP or a mesh by name, and a program with fewer calls than `--index` with the count it saw.
- The largest size is found by trying: `maceff_agentcad probe fillet PROGRAM --radii 2.9,3.1` checks one near the limit.
- A face square to the pull is not judged: `maceff_agentcad probe draft` lists such faces as perpendicular rather than folding them into a number.
- The draft is measured at a grid of points: `maceff_agentcad probe draft SOURCE --samples N` at a finer grid shows a curved face's true range.

## 5 Integration with Other Policies

- `maceff-agentcad-start`: where these probes sit among the goals.
- `maceff-agentcad-build123d`: the construction practice that keeps fillets building.
- `maceff-agentcad-probe-inspect`: rays, knobs and the inventory, for the rest of a part's inspection.
- `maceff-agentcad-qc`: design rules judged against a printer before staging.
- `maceff-agentcad-policies`: how this policy is found and read.

## 6 Anti-Patterns

- **Probing the finished part for a fillet that failed earlier**: later cuts removed the edges; probe the call.
- **A bare except around a fillet**: the failure ships silently on every revision while the part still reads valid; let it fail and probe it.
- **A draft check with no pull direction thought through**: the answer depends on the direction; state it from how the part leaves its mold or support.

## 7 Evolution and Feedback

This policy ships with maceff-agentcad and changes with these probes; a change to either updates this policy in the same pull request.
