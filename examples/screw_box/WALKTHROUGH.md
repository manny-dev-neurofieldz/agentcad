# Walkthrough: a lid held by four screws, checked before they are bought

A box and its lid, built from one source with a `part` parameter. Four M3 screws go through the lid into heat-set inserts in the box. The mate says so, `screw = "M3x8"` and `screws = 4`, and the pair fails until four of them go in and hold. None of the three tries overlaps anywhere, so the interference alone would have passed them all. Every command runs exactly as printed (`python examples/build_walkthroughs.py --verify` replays it), and the pictures are rebuilt from it.

**Skill**: fit-check (see `maceff_agentcad policy navigate start`).
**Policies read**: `fit` (declaring a mate, screws through both parts, screws, nuts and inserts, verdicts).

## What the screw wants

```console
# recipe: examples
$ maceff_agentcad hardware M3
clearance hole, normal         3.40
countersink, 90 degrees        6.72 x 1.66 deep
hole for an insert 4.6 wide    4.00
$ maceff_agentcad render examples/screw_box/source/screw_box.py -D lift=14 -v iso -s 768 -o raised
# image: raised/screw_box_iso.png -> raised.png
```

![The box with its lid raised: four countersunk holes over four blind ones](../../docs/images/screw_box/raised.png)

**Looked at**: the lid raised 14 mm, a countersunk hole over each corner post, a blind hole in each post. **Measured**: the sizes come from the table and stand in the source as named constants: a 3.4 hole with its countersink in the lid, a 4.0 hole in the box for an insert 4.6 wide. These are sizes wanted on the print; `--printed LIBRARY` says what to draw for a printer whose misses are known.

## Try 1: a lid that counts from its own edge

The lid overhangs the box by 1 mm all round. Both parts put their holes 6 mm from the edge, each from its own.

```console
# recipe: examples
$ maceff_agentcad fit examples/screw_box/source/screw_box.py examples/screw_box/source/screw_box.py --a-define part=lid --a-define own_edge=true --b-define part=box --mate lid_on_box --a-mates examples/screw_box/parts/lid --b-mates examples/screw_box/parts/box -o fit_own_edge
# exit 1
interference 0 mm^3; clearance 0 mm
the holes are 1.41 out of line, and the screw doesn't go through them: they leave it 0.20
the 4 places along z together: as placed the worst is 1.41 out of line; ...not all the screws go in at once
mate lid_on_box: 4 x M3x8: FAIL: no place takes and holds it
# image: fit_own_edge/fit_section_1.png -> try1_section.png
fit: NOT HELD AS DECLARED
```

![Try 1: a section through two screws, the lid's holes outside the box's](../../docs/images/screw_box/try1_section.png)

**Looked at**: a section through two opposite screws, the lid grey, the box blue. Both holes of the lid lie further out than the holes under them. **Measured**: 1.41 mm out of line at every corner, 1 mm along each edge, where the lid's hole leaves the screw 0.20. No shift of the box helps, since the two patterns differ in size. Had only the pose been off, the FAIL line would say how far to shift. **Changed**: the source works the places out once, from the box, and both parts use them (`own_edge` is off).

## Try 2: a screw from the drawer

```console
# recipe: examples
$ maceff_agentcad fit examples/screw_box/source/screw_box.py examples/screw_box/source/screw_box.py --a-define part=lid --b-define part=box --mate lid_on_box --a-mates examples/screw_box/parts/lid --b-mates examples/screw_box/parts/box --screw M3x10 --screws 4
# exit 1
10 long, with a countersunk head in part A, it is 1.00 too long: it meets material before its head sits
4 x M3x10: FAIL: no place takes and holds it
--screw M3x10 asked instead of what the mates declare: lid_on_box 4 x M3x8
```

**Measured**: the holes line up now, and a screw 10 long meets the bottom of its hole with its head still 1 mm proud. The lid is 3 thick and the hole 6 deep, so 9 is the most. Turned on by force, such a screw pulls the insert out. **Next**: the next shorter usual length.

## Try 3: the declared screw

```console
# recipe: examples
$ maceff_agentcad fit examples/screw_box/source/screw_box.py examples/screw_box/source/screw_box.py --a-define part=lid --b-define part=box --mate lid_on_box --a-mates examples/screw_box/parts/lid --b-mates examples/screw_box/parts/box -o fit_designed
part B: hole d 4 along z, blind, 6 deep from +z: takes an insert 4.6 wide, 3 or 4 long
8 long, with a countersunk head in part A, it reaches 5.00 into the hole of the insert
mate lid_on_box: 4 x M3x8: PASS: 4 places take and hold it
# image: fit_designed/fit_section_1.png -> try3_section.png
```

![Try 3: the same section, the lid's holes over the box's](../../docs/images/screw_box/try3_section.png)

**Looked at**: the same section, each hole of the lid over the one in its post. **Measured**: the screw reaches 5 mm into the hole, all the way through an insert 4 long, with 1 mm left under its tip.

## The joint goes on record

```console
# recipe: examples
$ maceff_agentcad session start examples/screw_box/parts/lid -D part=lid
$ maceff_agentcad session start examples/screw_box/parts/box -D part=box
$ maceff_agentcad session start examples/screw_box
$ maceff_agentcad session iterate examples/screw_box examples/screw_box/source/screw_box.py --all
$ maceff_agentcad session finalize examples/screw_box --all
lid_on_box (lid / box): PASS; interference 0 mm^3, clearance 0 mm, 4 x M3x8: PASS: 4 places take and hold it
recorded in 3 manifest(s)
```

**Measured**: finalize fits the pair from the two parts' own datums and writes the verdict into the manifests of the lid, the box and the assembly; the fit table on each page shows it. A later change of the lid's thickness or of a post is judged by the same four screws at the next finalize.

## What this session shows

- No overlap is not a joint: all three tries have 0 mm^3.
- A pattern of the wrong size can't be shifted right; a pattern in the wrong place can, and the FAIL line tells them apart.
- The length is part of the mate: a screw that is at hand may still be too long.
- A mate that states its screws keeps being checked; a look at the picture is done once.
