# Walkthrough: a snap arm and the post that stops it

A cantilever snap arm grows from a base block, and a post under its tip stops it. A part like this is judged by what a render cannot show: how far the arm moves under a finger, whether it lands on its stop before its root is overstrained, and how hard the snap feels. This walkthrough reads all three with the flex probe. Every command runs in CI exactly as printed, and the pictures are rebuilt from it.

**Skill**: design-session (see `maceff_agentcad policy navigate start`, the goal "Size a part whose job is to bend").
**Policies read**: `probe-flex` (the model and its limits, the spec, what a result says and when it is not settled), `design-practice` (a feature's job is measured on the dimension the job depends on).

## The spec

`source/snap_arm.flex.toml` cuts the part at mid-depth, holds the base block and the floor (the part sits on a bench), presses the tip with a force or moves it a set distance, and pairs the arm's underside with the post's top across their 0.8 mm gap. A watch follows the tip. The material is PETG (E 2000 MPa, yield 50 MPa).

## Try 1: the arm on its own

What would a firm press do if nothing stopped the arm? The `unstopped` case runs the press with the post's gap left out of the case.

```console
# recipe: examples
$ maceff_agentcad probe flex examples/snap_arm/source/snap_arm.py --spec examples/snap_arm/source/snap_arm.flex.toml --case unstopped --png flexpng
  PETG x1: peak strain 0.831 % at [0.15, 3.85] (reads low by about 17 %: 6 cells over the half-thickness); 16.63 MPa (0.3326 of yield, up to 0.3993); tip +2.62777 mm (linear)
# image: flexpng/unstopped_PETG_1.png -> unstopped_1N.png
```

![Try 1: 1 N with no post: the arm bends down through where the post stands](../../docs/images/snap_arm/unstopped_1N.png)

**Looked at**: the arm curved down from its root and, near its tip, drawn straight through the post's outline: with no stop in the case, nothing stops it. **Measured**: 1 N takes the tip 2.6 mm, three times the gap, and the root to 0.83 % strain, a third of PETG's yield as read; on this grid the root is 6 cells over its half-thickness, so the reading is about 17 % low and the arm is up to 0.4 of yield. Linear in force, so about 2.5 N would reach yield; a hand press does that easily.

## Try 2: with the post

```console
# recipe: examples
$ maceff_agentcad probe flex examples/snap_arm/source/snap_arm.py --spec examples/snap_arm/source/snap_arm.flex.toml --case press --png flexpng
case press: a finger presses the tip | gap pairs post 19
  PETG x0.2: first gap to close: post at x0.347193; gaps post open (0.33916 mm left); peak strain 0.166 % at [0.15, 3.85]
  PETG x2: first gap to close: post at x0.347193; gaps post CLOSED (takes 1.874 N); peak strain 0.237 % at [0.15, 3.85]
# image: flexpng/press_PETG_2.png -> press_2N.png
```

![Try 2: 2 N with the post: the arm's underside rests on the post](../../docs/images/snap_arm/press_2N.png)

**Looked at**: the arm bent down until its underside rests on the post's top; past the post only the short overhang tips further. **Measured**: the post is reached at 0.35 N. At 2 N, twice the load of try 1, the root is at 0.24 % strain, lower than at the moment of landing (0.29 %), because the post now carries the press and bends the arm back. The stop does the arm's job of not breaking.

## Try 3: how the snap feels

A snap is felt as the force to push it a set distance. The `travel` case moves the tip 0.5 mm, short of the post.

```console
# recipe: examples
$ maceff_agentcad probe flex examples/snap_arm/source/snap_arm.py --spec examples/snap_arm/source/snap_arm.flex.toml --case travel
  PETG x0.5: first gap to close: post at x0.823122; gaps post open (0.31405 mm left)...travel needs [0.0, -0.70326] N
```

**Measured**: 0.70 N for 0.5 mm, and the post is reached after 0.82 mm of tip travel. **Next**: the arm's thickness sets both numbers: stiffness goes as its cube, root strain at a given travel as the thickness itself. A thicker arm feels firmer and strains more before it lands; the spec's regions are in the part's coordinates, so a new thickness or gap gets a spec of its own.

## What this session shows

- The stop is part of the design: without it, a press the arm will see breaks it; with it, the root's strain stops rising when the arm lands.
- A force and a travel answer different questions: how far a press goes, and how hard a set motion is.
- Every number comes with the model's limits (linear plane stress, one section); a large motion is read with that in mind, which is why try 1 stays at 1 N.
