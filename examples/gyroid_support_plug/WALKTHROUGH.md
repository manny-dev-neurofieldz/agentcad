# Walkthrough: a gyroid support plug in VoxelCAD, judged against the right printer

A flexible gyroid body under a friction-fit plug, built on a voxel grid. The lattice's sheets are meant to be thin. This walkthrough is one session that first judges the part against the wrong printer, then the right one, then makes two changes and looks at what each costs. It ends with a decision left to the designer, as a real session often does. Every command runs exactly as printed (`python examples/build_walkthroughs.py --verify` replays it), and the pictures are rebuilt from it. Each block runs in a workspace of its own, so it starts the session again and replays the iterations before it.

**Skill**: design-session, then render-gate (see `maceff_agentcad policy navigate start`).
**Policies read**: `engines` (why VoxelCAD: a lattice is a field, not faces; what `resolution_mm` means), `qc` (the printer the rules come from), `session` (the tray's solid count).

## Iteration 1: judged against the default printer

```console
# recipe: examples
$ maceff_agentcad session start examples/gyroid_support_plug
Session started for project 'gyroid_support_plug'
$ maceff_agentcad session iterate examples/gyroid_support_plug examples/gyroid_support_plug/source/gyroid_support_plug.py
Iteration v1 recorded
counts     solids
# image: examples/gyroid_support_plug/_work/v1/gyroid_support_plug_v1_iso.png -> v1_iso.png
$ maceff_agentcad qc examples/gyroid_support_plug
against Original Prusa MK4
warning: max_overhang
qc: 0 error(s), ... warning(s)
```

![Iteration 1, iso view](../../docs/images/gyroid_support_plug/v1_iso.png)

**Looked at**: the plug on a short open lattice of gyroid sheets. **Measured**: hundreds of QC warnings, nearly all overhangs across the lattice. They are true of an FDM printer, and beside the point: this part prints in resin. QC judges against the project's printer, which here is the default.

## Iteration 2: the printer it is made on

```console
# recipe: examples
$ maceff_agentcad session start examples/gyroid_support_plug
Session started
$ maceff_agentcad session iterate examples/gyroid_support_plug examples/gyroid_support_plug/source/gyroid_support_plug.py
Iteration v1 recorded
$ maceff_agentcad qc examples/gyroid_support_plug --printer form3
against Formlabs Form 3
warning: min_feature
limits: min_wall_mm 0.4 (process default (resin)), min_feature_mm 0.3
not measured: max_overhang (no overhang limit for this process
qc: 0 error(s), ... warning(s)
```

**Measured**: the overhang rule does not apply to this process, and dozens of warnings remain: slivers of sheet where the body's cylinder trims the lattice, under the resin process's 0.3 mm. How many depends on where the mesh lies, to a fraction of a voxel, so the counts here aren't printed. (A project states its printer in `[qc] printer`; `--printer` tries one without editing the file.)

The tray says one solid, and at some grids a line `pieces` as well: the trimmed edge sheds a few specks of about a voxel, which the mesh doesn't hold. Their number depends on the same thing, so it isn't printed either.

**Changed**: thicker sheets, `wall` from 0.35 to 0.5.

## Iteration 3: thicker sheets

```console
# recipe: examples
$ maceff_agentcad session start examples/gyroid_support_plug
Session started
$ maceff_agentcad session iterate examples/gyroid_support_plug examples/gyroid_support_plug/source/gyroid_support_plug.py
Iteration v1 recorded
$ maceff_agentcad session iterate examples/gyroid_support_plug examples/gyroid_support_plug/source/gyroid_support_plug.py -D wall=0.5
Iteration v2 recorded
on the grid, 1 in the mesh
# image: examples/gyroid_support_plug/_work/v2/gyroid_support_plug_v2_iso.png -> v3_iso.png
$ maceff_agentcad qc examples/gyroid_support_plug --printer form3
qc: 0 error(s), ... warning(s)
```

![Iteration 3, iso view: it looks whole](../../docs/images/gyroid_support_plug/v3_iso.png)

**Looked at**: one plug on an open lattice, the same as before to the eye. **Measured**: QC gives fewer warnings, and the tray counts more pieces on the grid than in the mesh, now at every grid tried from 256 cells up: bits of sheet cut off at the cylinder's edge, which a render at this size cannot show. They are specks of a voxel each, which the export smooths away, so the STL is one solid and there is no warning. A thinner sheet (`-D wall=0.2 -D lattice=0.75`) sheds a real island at this grid: the solid count warns of that one, and it would be debris in the resin tank.

**Changed**: a thin skin round the lattice to tie the cut sheet ends together (`walkthrough/skin.py`, a `skin` knob).

## Iteration 4: a skin round the lattice

```console
# recipe: examples
$ maceff_agentcad session start examples/gyroid_support_plug
Session started
$ maceff_agentcad session iterate examples/gyroid_support_plug examples/gyroid_support_plug/source/gyroid_support_plug.py
Iteration v1 recorded
$ maceff_agentcad session iterate examples/gyroid_support_plug examples/gyroid_support_plug/source/gyroid_support_plug.py -D wall=0.5
Iteration v2 recorded
$ maceff_agentcad session iterate examples/gyroid_support_plug examples/gyroid_support_plug/walkthrough/skin.py -D wall=0.5 -D skin=0.5
Iteration v3 recorded
counts     solids 1 (+0)
# image: examples/gyroid_support_plug/_work/v3/gyroid_support_plug_v3_iso.png -> v4_iso.png
$ maceff_agentcad qc examples/gyroid_support_plug --printer form3
qc: 0 error(s), ... warning(s)
```

![Iteration 4, iso view: the lattice closed into a cup](../../docs/images/gyroid_support_plug/v4_iso.png)

**Measured**: one solid with no pieces beside it, and fewer warnings again: floors of 0.25 to 0.3 mm against 0.3, about two voxels at this grid, which a finer `voxel_size` would settle either way. **Looked at**: and here the render changes the answer. The skin has closed the open lattice into a solid-walled cup, which makes a support meant to be flexible stiffer, and no number above says so.

## The decision this session leaves

Two ways to deal with the cut ends, each with a cost the instruments show differently: a skin (tied together, stiffer, closed; seen in the render) or the open lattice, whose free ends stay as QC lists them. Should a thinner sheet shed an island, `[engine.voxelcad] only_largest_component = true` drops it at export, which the volume shows. Which one is right depends on how flexible the support must be, which is the designer's call, made with both renders side by side.

## What this session shows

- QC's rules come from a printer; judge against the one the part is made on.
- The solid count is the file's; the `pieces` line says what the grid had besides: a sign that the lattice sheds bits, before one is large enough to print.
- The render caught what no number did: the skin's cost to the part's job.
