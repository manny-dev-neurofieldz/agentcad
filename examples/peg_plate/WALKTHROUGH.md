# Walkthrough: a peg and its plate, checked with both bodies

A plate with three holes and the peg that presses into them, built from one source with a `part` parameter. Each part on its own measures as designed at every step below; only a check with both bodies says whether they fit. This walkthrough sizes the peg's clearance in three tries. Every command runs exactly as printed (`python examples/build_walkthroughs.py --verify` replays it), and the pictures are rebuilt from it.

**Skill**: fit-check (see `maceff_agentcad policy navigate start`).
**Policies read**: `fit` (declaring a mate, posing the pair, windows, verdicts, the insertion sweep), `design-practice` (a mate is a hypothesis until both bodies are posed; as-printed is not nominal), `render-export` (a clearance plate).

## The mate

The project declares `[mates.middle_peg]`: the middle peg in the middle hole, a nominal gap of 0.05 mm with a tolerance of 0.05 mm. The plate declares the hole's axis and its underside; the peg declares its own axis and base. `fit` poses the peg from those datums. The peg's diameter is `hole_d - clearance`, so the source's `clearance` knob is the one being chosen.

## Try 1: a peg 0.1 mm over the hole

```console
# recipe: examples
$ maceff_agentcad fit examples/peg_plate/source/peg_plate.py examples/peg_plate/source/peg_plate.py --a-define part=plate --b-define part=peg --b-define clearance=-0.1 --mate middle_peg --a-mates examples/peg_plate/parts/plate --b-mates examples/peg_plate/parts/peg --sweep z --travel 4 --sweep-steps 2 -o fit_oversize
# exit 1
interference 4.76 mm^3; clearance 0 mm
insertion at 4 mm out: interference 1.587 mm^3
insertion at 0 mm out: interference 4.76 mm^3
# image: fit_oversize/fit_section_1.png -> try1_section.png
fit: INTERFERENCE (the bodies overlap)
```

![Try 1: a section through the axis, the overlap in red](../../docs/images/peg_plate/try1_section.png)

**Looked at**: a section through the mate's axis, the plate grey, the peg blue, and a thin red band down each side of the peg through the plate: the overlap. **Measured**: 4.76 mm^3 of the peg inside the plate, growing steadily as the peg goes in, so it binds from the first millimetre rather than at a burr. The command exits 1.

## Try 2: line to line

```console
# recipe: examples
$ maceff_agentcad fit examples/peg_plate/source/peg_plate.py examples/peg_plate/source/peg_plate.py --a-define part=plate --b-define part=peg --b-define clearance=0 --mate middle_peg --a-mates examples/peg_plate/parts/plate --b-mates examples/peg_plate/parts/peg
interference 0 mm^3; clearance 0 mm
window middle_peg: PASS (clearance 0 mm; nominal 0.05 +/- 0.05 mm)
```

**Measured**: no overlap, and a PASS, at a clearance of exactly 0. The verdict guards against too tight a gap within its tolerance, and 0 is 0.05 below the nominal, on the edge. A pass is read with its number: a line-to-line press fit in a printed part will not go in.

## Try 3: the designed clearance

```console
# recipe: examples
$ maceff_agentcad fit examples/peg_plate/source/peg_plate.py examples/peg_plate/source/peg_plate.py --a-define part=plate --b-define part=peg --mate middle_peg --a-mates examples/peg_plate/parts/plate --b-mates examples/peg_plate/parts/peg -o fit_designed
interference 0 mm^3; clearance 0.05 mm
window middle_peg: PASS (clearance 0.05 mm; nominal 0.05 +/- 0.05 mm)
# image: fit_designed/fit_section_1.png -> try3_section.png
$ maceff_agentcad export examples/peg_plate/source/peg_plate.py -D part=peg --variants clearance=0.05,0.1,0.15 -o peg.stl
Exported: ...peg_clearance-0p05.stl (clearance=0.05
Exported: ...peg_clearance-0p15.stl (clearance=0.15
```

![Try 3: the same section at the designed clearance](../../docs/images/peg_plate/try3_section.png)

**Measured**: 0.05 mm all round, the nominal, with no overlap. **Next**: the nominal is a model's number. The printer takes its own share of a clearance, so three pegs are exported at 0.05, 0.1 and 0.15 to print beside one plate; the one that fits sets `clearance` in the source, and `maceff_agentcad fit ... --record` writes the result into both parts' manifests.

## Before changing the plate: what is in each hole

Say the plate is to be lightened. Three holes look alike, and a redesign that took one for a lightening hole would pass every check on the plate alone. The census reads the assembly first (`maceff-agentcad-probe-mates`).

```console
# recipe: examples
$ maceff_agentcad render examples/peg_plate/source/peg_plate.py -D part=plate -v iso -s 768 -o plate_alone
# image: plate_alone/peg_plate_iso.png -> plate_alone.png
$ maceff_agentcad probe mates examples/peg_plate/source/peg_plate.py -D part=plate --with "examples/peg_plate/source/peg_plate.py?part=peg@0,0,-3"
bore r 2.5 at [-15.0, 0.0, -3.0]: no counterpart found
bore r 2.5 at [0.0, 0.0, -3.0]: peg_plate[part=peg] (slot 1) in it 113.144 mm^3, 0.05 mm to its wall
bore r 2.5 at [15.0, 0.0, -3.0]: no counterpart found
```

![The plate alone: three holes that look alike](../../docs/images/peg_plate/plate_alone.png)

**Looked at**: a plate with three identical round holes; nothing in the picture says what each is for. **Measured**: given one peg, the census finds it in the middle hole at 0.05 mm and says the outer two have **no counterpart found**. That is true of what it was given, not of the assembly: the census was handed one member, and a member left out cannot be found.

```console
# recipe: examples
$ maceff_agentcad render examples/peg_plate/source/peg_plate.py -v iso -s 768 -o assembly
# image: assembly/peg_plate_iso.png -> assembly.png
$ maceff_agentcad probe mates examples/peg_plate/source/peg_plate.py -D part=plate --with "examples/peg_plate/source/peg_plate.py?part=peg@-15,0,-3" --with "examples/peg_plate/source/peg_plate.py?part=peg@0,0,-3|examples/peg_plate/source/peg_plate.py?part=peg&clearance=-0.1@0,0,-3" --with "examples/peg_plate/source/peg_plate.py?part=peg@15,0,-3"
bore r 2.5 at [-15.0, 0.0, -3.0]: peg_plate[part=peg]@-15,0,-3 (slot 1) in it 113.144 mm^3, 0.05 mm to its wall
bore r 2.5 at [0.0, 0.0, -3.0]: peg_plate[part=peg]@0,0,-3 (slot 2) in it 113.144 mm^3, 0.05 mm to its wall; peg_plate[part=peg][clearance=-0.1] (slot 2) in it 117.81 mm^3, 0 mm to its wall
bore r 2.5 at [15.0, 0.0, -3.0]: peg_plate[part=peg]@15,0,-3 (slot 3) in it 113.144 mm^3, 0.05 mm to its wall
member peg_plate[part=peg][clearance=-0.1] (slot 2, 1 of 2 alternatives): interference 4.7595 mm^3
```

![The assembly: a peg in every hole](../../docs/images/peg_plate/assembly.png)

**Looked at**: the assembly as the source builds it, a peg standing in each hole. **Measured**: with every member given, every hole is occupied at 0.05 mm, so none is a lightening hole. Slot 2 is offered two pegs: the designed one, and the 0.1 mm oversize peg of try 1, which the census names as interfering by the same 4.76 mm^3 that `fit` measured. **Next**: a hole that changes keeps its peg's clearance; the lightening goes elsewhere.

## What this session shows

- Each part alone is exactly as designed at every try; only the pair shows the fit.
- The insertion sweep tells binding all the way from a burr at the bottom.
- A PASS is a verdict on one side of a tolerance; the clearance beside it is the reading.
- A void read empty is read against the members given; the census names what is in each hole only when every member is there.
