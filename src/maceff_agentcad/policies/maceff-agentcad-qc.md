# QC: Design Rules Judged Before a Print

**Type**: Capability Policy (print readiness)
**Scope**: Any agent or person checking that a part can be printed before it is staged
**Status**: ACTIVE
**Commands**: maceff_agentcad qc, maceff_agentcad poses

## Purpose

Every print problem found after a print was a number that could have been read before it: a wall thinner than the nozzle can lay, a part taller than the printer. QC judges a part against the design rules of the printer it is meant for, before staging, and says in each finding what was measured, the limit, who set the limit, and the usual fix. This policy says how QC is configured, what it measures today, how its findings are read, and what its gate does at finalize.

## Reaching for It

- Before a finished part is staged or printed: `maceff_agentcad qc PROJECT` judges its latest iteration against its printer's design rules (walls, features, overhangs, bridges, pieces that start in the air, the bed).
- A rule that a feature breaks on purpose: declare the feature and its suppression in the program (`maceff_agentcad.annotate`, section 2) rather than ignoring the warning.
- Which way up to print a part: `maceff_agentcad poses PROJECT` measures it in several poses, for each declared surface (section 3).
- Which printer the rules come from: `maceff_agentcad printers` (`maceff-agentcad-printers`).
- What the slicer will do with the part: the staged project and the sliced file are read later (`maceff-agentcad-print-intent`, `maceff-agentcad-gcode`).

## CEP Navigation Guide

**1 What QC Judges**
- Which rules does QC measure, and how is each measured?
- Against which printer is a part judged?

**1.1 Bridges and Floors**
- When is a ceiling a bridge, and how is its span measured?
- What does an opening in a ceiling change, such as a screw's hole in the bottom of its pocket?
- How is a floor too thin across the layers found?

**1.2 A Mesh That Is Not All of the Part**
- What says that a wall is missing from the mesh QC measures?
- How is such a loss made an error, or accepted?

**1.3 Crowns and Starts in the Air**
- What does QC say of a round hole that lies on its side, and what helps?
- When does a piece start in the air, and why is that worse than an overhang?

**1.4 A Part That Tips Over**
- When is a part too tall for what it stands on, and how is that measured?
- What do a brim, supports and a raft change about it?

**2 Limits and Their Layers**
- Where does each limit come from, and in what order do the sources apply?
- How is a rule's severity changed or a rule turned off?

**2.1 Feature Annotations**
- How does a program declare its features, and what does a feature change about a finding?
- How does a program accept a finding, or loosen a limit, and where is that shown?
- How does a program stay runnable without maceff-agentcad?
- Which engines read a Python program's annotations, and what is different about a voxel part?

**2.2 Annotations from OpenSCAD**
- How does an OpenSCAD file declare a feature, a suppression or a pose?
- What must an annotation string avoid, and how exact are the numbers in it?
- Why does a finding from an OpenSCAD declaration name the file and no line?
- What happens when a declaration is printed again, or cannot be read?

**3 The Print Pose**
- How is the pose a part prints in declared, by the project or by the program?
- How does the build-volume rule use the pose and the bed?
- How are poses compared before one is chosen, and what does the comparison leave to the designer?

**4 Reading a Report**
- What does a finding carry?
- What does a rule that is not measured mean?
- When is a wall read off a voxel mesh, and when is it left unmeasured?
- When does the command exit non-zero?

**4.1 Fixes by Sensitivity**
- Which knob moves a failing finding, in which direction and by how much?
- What does a knob that moves nothing, or only one way, look like?
- How many rebuilds does it cost, and how is that bounded?
- For which engines does it work?

**5 The Gate at Finalize**
- When does QC run at finalize, and when does it hold a part back?
- What does a held part look like, and how does it continue?

**6 Recipes**
- What does a QC pass over a finished part say, and how is it read?

**7 Constraints to Probe**
- Which limits of QC are found by a command before its verdict is trusted?

**8 Integration with Other Policies**
- Which policies govern the printers, the session and the engines around QC?

**9 Anti-Patterns**
- Which readings of a QC report are wrong?

**10 Evolution and Feedback**
- How does this policy change?

=== CEP_NAV_BOUNDARY ===

## 1 What QC Judges

`maceff_agentcad qc PROJECT` judges the project's latest iteration. It measures the mesh of that iteration: the export finalize wrote, or, before a finalize, one exported for QC alone.

Measured today, on the mesh in its print pose:

- `build_volume`: the part's extent against the printer's build volume (section 3).
- `min_feature` and `min_wall`: the in-layer width of the material, the width the printer lays down. The part is cut at layer pitch (the project's `[print] layer_height`, coarser for a tall part, at most 400 sections, and the report says which); from points along every section edge a ray runs inward to the far boundary of the section, so the width is exact on the mesh. A corner is never read from inside itself: a hit closer than the limit along the boundary is two edges meeting, not the far side of a wall, and so are the two sides of a corner of 30 degrees or more read a little further out. A sharper edge is a blade, and is judged as thin. A width within 0.005 mm of its limit is at it. A neck that ends in a point is crossed by no such ray (two square holes that come corner to corner, a notch that reaches almost through), so from each inward corner of a section, one that turns by 20 degrees or more, the nearest boundary across the material is measured too; not on the mesh of a voxel engine, whose grid leaves small corners of its own. Each thin region is then checked through the part, along the inward normal of the faces it lies on: thin there too, it is a wall; thick behind, it is a layer cutting a sloped edge (a layer sliver), counted in the report and not judged. On the mesh of a voxel engine a width is read only where the mesh can show it (section 4).
- `max_overhang`: faces turned down further than the limit from vertical (by more than 0.1 degrees, for an STL rounds its coordinates), the face on the bed (within one layer of the lowest point) and the ceilings of bridges excepted, grouped into regions that share a vertex, each with its area and worst angle.
- `max_bridge` and the floors (section 1.1).
- `starts_in_air`: a piece whose first layer has nothing under it (section 1.3).
- `mesh_complete`: what the engine found missing from its own mesh (section 1.2).
- `sealed_room`, on a resin printer only: a hollow with no opening at all keeps the liquid resin it was printed in. It is a warning with the room's place and volume. The five largest are told one by one, and bubbles under 1 mm3 are left out. Any opening, however small, makes the hollow no longer sealed, so QC does not say whether a drain hole is wide enough or well placed.
- `tips_over`, on a filament printer: a body that stands on little of the bed for how high its centre of mass is (section 1.4).

A wall or floor finding that no feature annotation claims (section 2.1) is unattributed and never more than a warning, whatever its severity setting: QC cannot tell a defect from a feature it does not know. Where the project's `[qc] severity` asks for an error, the finding says that it stays a warning and why; declare the wall with `feature`, and it is one.

A part is judged against `--printer NAME` when given, else the project's `[qc] printer`, else the printer whose label equals the project's `[print] printer_profile`, else the Original Prusa MK4. `maceff_agentcad printers` lists the printers known (`maceff-agentcad-printers`).

### 1.1 Bridges and Floors

A ceiling is a set of faces within 5 degrees of facing straight down, above the first layer, joined where they share a vertex. Along each principal axis of its footprint (from the footprint's exact second moments), material within reach beyond both ends means the ceiling is held there; the reach is 2 mm or a fifth of the ceiling's extent, whichever is larger, so a fillet between a ceiling and its support still finds the support. A ceiling held along an axis is a bridge, and its span is its extent along that axis, the shorter one when it is held along both (a roof held all round). A bridge longer than `max_bridge_mm` is a `max_bridge` finding, unless the project's `[print]` table states `supports = true`, in which case the report lists it as supported. A ceiling held at one end or none is a cantilever or a floating roof, and stays an overhang. Every bridge is listed in the report with its span, width and verdict. The material has to be joined to the ceiling: a post across an air gap holds nothing.

An opening in a ceiling cuts the strands that would cross it, and each is then held at one end. Where that is more than a quarter of the ceiling along every axis it is held on, it is no bridge but an overhang, and the finding says how long the cut strands are: the ring round a screw's hole, when the pocket for its head faces the bed. A single layer across the opening, cut out after printing, makes a bridge of it. QC then tells that layer as a floor too thin, which it is: accept that one with `suppress`, and say in its reason that it is cut out. A pillar in the opening holds the strands, and cuts nothing.

A floor is found across the layers, which the in-layer width cannot do: each layer of a thin horizontal plate is wide. Vertical lines on a grid over the part (spaced at the wall limit, or the part's width over 120 when that is larger) give the material along z; a run shorter than the wall limit is thin there. A thin run whose grid neighbours have no thin run at that height is the rim of a thin area (a chamfer or a fillet), and is left out. Each thin area is judged by its median thickness, as a wall is, and reports its thinnest run and its area.

### 1.2 A Mesh That Is Not All of the Part

QC measures the exported mesh, so a wall that is not in the mesh is a wall no other rule can find thin. VoxelCAD compares its mesh with its voxels, and each loss it reports about the export QC reads (`maceff-agentcad-engines`, section 5) is a `mesh_complete` finding with the place and the setting to change. It is a warning; `[qc] severity = { mesh_complete = "error" }` makes the gate hold such a part, and `suppress("mesh_complete", why=...)` in the program accepts it. `maceff_agentcad stage` repeats the ones not accepted. It takes no `box`, since the finding is about the whole mesh. No finding is not proof, since the check has limits of its own. Where the installed VoxelCAD makes no such check, the report lists `mesh_complete` as not measured. The other engines' meshes follow the part's own faces, not a grid, so nothing is compared there, and an OpenSCAD part has no such entry. For a build123d program the finding names a cut or a join that the kernel got wrong, with its line: the mesh is then not the part the program describes.

### 1.3 Crowns and Starts in the Air

The roof of a round hole that lies on its side, of an arch or of a dome is one `max_overhang` finding, which calls it a crown and says how far across it is: both its rims stand on material and it covers all that lies between them. The width is that of the part past the limit, so at 45 degrees about 0.7 of a round hole's diameter. A crown a few millimetres across may print with a slight droop, and drilling cures it; a teardrop avoids it. QC has no limit for a crown's width and does not guess one: accept a small one with `suppress("max_overhang", why=..., box=...)`.

A piece starts in the air where the part's surface has a low point above the first layer, with the material over it, and rises by more than a layer before it meets anything that reaches lower: the bottom of a mug's handle, a post that hangs from a lid. Its first layer is drawn on nothing and falls, where an overhang at least hangs on to the layer under it. `starts_in_air` gives the place and the height at which the piece joins the rest, one finding for each start. It is a warning, and none is made where the project's `[print]` table states `supports = true`; the report lists those starts all the same.

### 1.4 A Part That Tips Over

A tall part on a small foot is knocked off the bed by the nozzle, often hours into the print. QC takes the area round all that the first layer touches (its convex hull, so four legs count as the table between them), and how far the body can lean before its centre of mass is past the edge of that area. Under 8 degrees is a `tips_over` warning; a square tower gets there at about 7 times as tall as it is wide. A centre of mass outside the area is told as such: then only the bed's grip holds the part up.

- A brim in the project's slicer settings (`brim_width` in `[slice]` or `[slice.prusaslicer]`) counts as part of the foot, and the finding names it. With supports planned in the print intent, or a raft, nothing is said.
- Each body on the bed is judged alone; bodies whose boxes meet are taken as one.
- What is judged is the finished shape, not each height on the way, and not how well the material sticks: a wide part can still come loose, and a warned one can print well with a clean bed.
- `suppress("tips_over", why=...)` accepts it, and `[qc] severity` makes it an error or turns it off.

## 2 Limits and Their Layers

A limit comes from the first of these that sets it, from the most specific:

1. a feature's annotation in the design's program (section 2.1);
2. the project's `[qc] limits` table, e.g. `limits = { min_wall_mm = 1.6 }`;
3. the printer's process defaults (`maceff-agentcad-printers`, section 2).

Every finding names the layer that set its limit (`project [qc]`, `process default (fdm, 0.4 mm nozzle)`, or, for the build volume, the printer and where it was defined), so a reader knows which number to argue with.

`[qc] severity` sets a rule's severity: `error`, `warning` or `off`, e.g. `severity = { build_volume = "warning" }`. A rule turned off is listed as not measured, with that reason.

### 2.1 Feature Annotations

A Python program, for the build123d or the VoxelCAD engine, can declare its features with `maceff_agentcad.annotate`, so that QC judges each one by its own job (an OpenSCAD file does the same with echo statements, section 2.2):

```
try:
    from maceff_agentcad.annotate import feature, suppress, print_pose
except ImportError:                       # without maceff-agentcad the annotations do nothing
    def feature(*args, **kwargs):
        pass
    suppress = print_pose = feature

def build(wall=1.2):
    ...
    feature("socket wall", box=(-6, -6, 0, 6, 6, 12), kind="wall")
    feature("flexure", box=(10, -2, 0, 20, 2, 4), kind="wall", min_wall_mm=0.5, why="the beam is the spring",
            knobs=("wall=0.1", "beam_len=10%"))
    suppress("max_overhang", box=(0, 0, 20, 30, 10, 22), why="the lid's underside; supports are planned")
    return part
```

A box is six numbers, `(x0, y0, z0, x1, y1, z1)`, in the part's own frame. A finding inside a feature's box belongs to that feature (the smallest box when several hold it): it names the feature and the file and line that declared it, takes the feature's own limits (`min_wall_mm`, `min_feature_mm`, `max_overhang_deg`, `max_bridge_mm`), and may be an error. The line is in the file the iteration was read from, not in the copy the session keeps, so it can be opened and edited.

`suppress(rule, why=..., box=...)` accepts a rule's findings, in the box or anywhere: they leave the findings and are listed in the report with the reason and the line. The reason is required; a suppression without one stops the build. A feature limit looser than the layer below it is listed the same way, with the feature's `why`; one loosened without a reason is also a warning. Each call is recorded per build, so a program built twice declares its features once. The build123d and VoxelCAD engines collect the annotations; the program runs unchanged where maceff-agentcad is not installed, through the fallback above.

The VoxelCAD engine executes a program more than once to size its grid, and the program's `feature` calls run each time; the engine keeps those of the pass that built the model, so a feature is declared once whatever the grid setting. A voxel mesh is written where the program built the part (the engine refuses a VoxelCAD that does not declare `EXPORT_FRAME = "world"`), so the offset is zero; a saved session whose record holds a non-zero `mesh_offset`, from an older release, is still put back by that offset before QC sets the boxes against it (the report's `resolution` block lists the offset it applied). A place on such a mesh is good to about the mesh's resolution (section 4), so QC matches a box within that distance, and a box around a feature of a voxel part should reach a resolution beyond the feature.

### 2.2 Annotations from OpenSCAD

OpenSCAD cannot import `maceff_agentcad.annotate`, so a file declares the same things with `echo` statements. The first value is the marker `"MACEFF_AGENTCAD_QC"`, the second the kind of declaration (`"feature"`, `"suppress"` or `"pose"`), and the rest are named arguments, which are the Python call's keyword arguments one to one:

```
echo("MACEFF_AGENTCAD_QC", "feature", name="socket wall", box=[-6, -6, 0, 6, 6, 12], kind="wall",
     min_wall_mm=0.5, why="the beam is the spring", knobs=["wall=0.2"]);
echo("MACEFF_AGENTCAD_QC", "suppress", rule="max_overhang", why="planned supports", box=[0, 0, 20, 30, 10, 22]);
echo("MACEFF_AGENTCAD_QC", "pose", up=[0, -1, 0], spin_deg=0);
```

`pose` takes `up` and `spin_deg`, or `matrix` (three rows of three numbers); `feature` takes `name`, `box`, `kind`, `why`, `knobs` and the limits `min_wall_mm`, `min_feature_mm`, `max_overhang_deg` and `max_bridge_mm`; `suppress` takes `rule`, `why` and `box`. An argument given as `undef` counts as not passed. The same checks apply as in Python: a feature needs a name and a box, a suppression needs its reason, a feature is declared once, the pose is stated once. Boxes are in the part's own frame, as in Python. The statement counts only where OpenSCAD evaluates it: an echo in a module that is never instantiated declares nothing. `maceff_agentcad qc --fixes` turns a Python program's knobs and does not apply here.

Two things to know when writing one:

- **No double quotes inside an annotation string.** OpenSCAD 2021.01 prints a string without escaping what is inside it, and newer releases escape it differently, so the engine tells the end of a string by the quote that is followed by a comma, a closing bracket or the end of the line. A quote inside a string can look like such an end. Keep the strings plain: no double quotes, no backslashes, one line.
- **Coordinates carry six significant digits.** OpenSCAD prints a number with six significant digits, so a box is exact to 0.01 mm up to 9999.99 mm, and a coordinate such as `123456789` is read back as `123457000`. Write the numbers a box needs, not computed ones with a long tail.

An echo carries no line number, so a finding from an OpenSCAD declaration names the file alone (`part.scad`), where a Python declaration names `file:line`. The path is the one you edit, not the copy a session keeps.

OpenSCAD runs once for each view rendered and once for an export, and each run prints the declarations again. The engine reads each distinct line once, in the order it first appeared, so the same declaration printed by every view, or by a module evaluated twice, is one declaration; two different lines that declare the same feature are an error, as in Python. A declaration the engine cannot read (a misspelt argument, an unknown kind, a missing box, a value that is not a string, number, vector, true, false or undef) or that the checks refuse fails that render or export, with the offending line in the message, as an invalid annotation call fails a Python build. Other echo lines are ignored.

## 3 The Print Pose

`[qc] pose` declares how the part sits on the bed: `up` is the part's direction that points up (default `[0, 0, 1]`, the part as modelled), and `spin_deg` turns it about the vertical after that. For example `pose = { up = [1, 0, 0] }` lays a part on its side, its x axis up.

A program can state its own pose instead, with `print_pose(up=..., spin_deg=...)` or the whole rotation as `print_pose(matrix=...)` (three rows; a reflection is refused). It takes the place of `[qc] pose`, and the report says which pose was used and where it came from.

A part of an assembly (a folder the assembly's `parts` name) that states no pose is judged in the pose of the assembly's `[qc]`, and one without a `[qc]` table by all of the assembly's: `maceff_agentcad stage` lays the assembly's plate out by the same rule, so a part is judged as it is printed. An assembly that states no pose either asks the assembly it is itself a part of. An assembly's `[qc]` that can't be used is passed over with a warning that names its file. The assembly is looked for in the folders above the part: a part it names from elsewhere (`parts = ["../shared/*"]`) is staged in the assembly's pose but judged as modelled, since a shared part may belong to several, so give such a part a pose of its own. The gate at finalize is still only for a project with a `[qc]` of its own.

The build-volume rule takes the part's extent in that pose. A part taller than the build height is an error, since no turn on the bed helps. A footprint that fits the bed as posed passes. A footprint that fits only when turned about the vertical is a warning that names the turn, trying a quarter turn first and then the smallest turn that fits. A footprint that fits at no turn is an error.

Before a pose is declared, `maceff_agentcad poses PROJECT` measures the part's own pose beside the other axes (or beside each `--up DIR`): the height and whether it fits the printer, the area on the bed, the area that overhangs past the limit and is no bridge, the longest bridge, how many pieces start in the air (section 1.3), at how many degrees of lean the part tips over (section 1.4; a brim is not counted, and a negative number is a part whose centre of mass is already outside its foot), and for each declared feature the area of it that lies on the bed or overhangs. A sealing face, an optical face or one against skin should do neither, so declare such a face as a feature with a thin box round it first. The command ranks nothing and slices nothing: the overhang area says where support would touch, not how much of it there would be. Sliced with PrusaSlicer's automatic supports, three parts in six poses each kept their best and worst pose, with support touching a half to four fifths of the area given, but poses whose areas differed by less than about 40 % could change places; three poses with no overhang but a bridge of 8 mm or more still got some, so read the bridge column too. Slice the one or two poses that remain (`maceff_agentcad stage --slice`) before choosing.

## 4 Reading a Report

A finding carries the rule, the severity (`error`, `warning` or `ok`), what was measured and what was intended, why the rule matters, the layer that set the limit, where on the part (in the part's own frame), and the usual fix; its sentence says all of it. A wall finding gives its narrowest in-layer width, the layers it runs over, and the material through the part at its thinnest. `--json` prints the printer, the pose and where it came from, every limit with its layer, what each measurement sampled (section pitch and spacing, layer slivers counted, the floor grid, every bridge with its verdict), the findings, the features the program declared, what was suppressed and which limits were loosened (each with its reason and line), and the rules not measured with the reason for each.

A rule that is not measured has no finding: QC never fails a part on a number it did not take, and a part with no mesh to read is reported as not measured, not as passing.

A mesh from a voxel engine cannot show everything. The engine reports `resolution_mm`, the finest feature its mesh can show: the voxel edge times the marching-cubes stride of the pipeline that ran (a 0.1 mm voxel at stride 2 resolves 0.2 mm). QC reads a width off such a mesh only where the mesh resolves at most half the smallest limit in force for the rule, the layered limit and any feature's own: against the MK4's 0.45 mm feature limit that is 0.225 mm, and against its 0.9 mm wall limit 0.45 mm. A rule the mesh is too coarse for is listed as not measured, with the resolution, the voxel size and stride, and the limit, for example "the mesh resolves 0.40 mm (voxel 0.2 mm x stride 2); a 0.45 mm limit needs 0.225 mm or finer", and its thin regions are not judged against it. When only the wall rule can be read, a thin region is judged against the wall limit alone; when neither can, walls and floors are not measured at all. The walls and floors that are read carry the resolution as their uncertainty, where the mesh of a CAD kernel is exact, and the printed sentence says so. Overhangs, bridges and the build volume do not depend on it. To measure a wall the report calls unmeasured, make the mesh finer: a smaller `voxel_size`, or `mc_stride = 1`, at the cost of a grid that grows with the cube of the voxel count. Before a finalize, `maceff_agentcad qc` exports the mesh again and judges it by that export's resolution; after one, by the resolution recorded with the iteration, and an iteration recorded before its engine reported a resolution has none, so iterate again to get it.

The command exits 1 when a finding is an error or the project is not found, and 2 when its session, its pose or its printer cannot be read, or when its latest iteration did not build, is flat or empty, or could not be measured: there is no part to judge.

### 4.1 Fixes by Sensitivity

A feature can name the build parameters that move it: `knobs=("wall", "r=0.2", "h=10%")`, each a name with an amount or a percentage of its value (a bare name moves by 10%). `maceff_agentcad qc PROJECT --fixes` takes every error a feature claims and, for each knob that feature names, rebuilds the program at the knob's value plus and minus its amount and measures the same rule again at the same place: the width of the wall, the thickness of the floor, the worst angle of the overhang, the span of the bridge. The finding's fix then says what each knob did, with the measured value, the change and whether it passes. A knob is `live` (both directions move it), `saturated` (only one does), `dead` (it moves nothing there: a knob the feature does not depend on), `partial` or `refused` (a value that does not build). A knob can surprise: a larger outer diameter can thin a wall when the bore grows with it, and the measurement says so. When a change leaves nothing thin near the place, the fix reads, on the new build, the line the measure read across the place (a wall's inward normal in its layer, the vertical through a floor). Material on that line near the place, at least the limit across, means the finding is cleared, and the fix says how much material is there; material there still under the limit is neither, and the fix says to look; no material means the material is gone, and the fix calls that a failure, not a fix. An overhang or a bridge has no such line, so its fix still names both readings: look at the part. A bore that breaks through a wall can leave thin lips near the place. So the line across the place is read on every build that still has something thin near it: no material on it as far out as thin regions are looked for (three times the limit, at least 2 mm) means the wall is gone, and the fix says so with the lips' width beside it ("lips of 0.141 mm remain near it") rather than reporting the lips as a thinner wall. A wall a knob only moves sideways is still on that line, and reads as its width. One limit remains: an opening narrower than that distance (a bore under about 1 mm in radius) has its own far side on the line, and reads as a value, not as gone.

The sweep rebuilds the program with build123d, so it works for a build123d project only: for a project on another engine, a VoxelCAD program included though it is a `.py` file too, the command says which engine the project uses and runs nothing, and the report is printed as usual. The program must define `build(**params)`; a knob with no default to start from takes its value from the iteration's defines. Every rebuild runs the program, so the sweep is bounded: `--max-runs N` (default 16, the base build included) caps the rebuilds, and a knob the budget did not reach is listed as not tried. Given without `--fixes`, `--max-runs` bounds nothing, and the command says it was ignored. The sweep runs only on errors a feature claims and only when asked; finalize does not run it. The JSON report carries every knob's record under `sensitivity`.

## 5 The Gate at Finalize

QC runs at `maceff_agentcad session finalize` only in a project that declares a `[qc]` table; a project without one finalizes as before. Its findings are shown on the newest variant of the viewer and printed.

With `[qc] gate = true`, an error holds the part back: finalize still writes the viewer, with a banner at the top saying why (kept in the session record, so a rebuilt viewer shows it too, until a finalize that is not held), but writes no print manifest, does not mark the session finalized, and exits 1. Fix the part and iterate again; no reopen is needed. A warning never holds a part back. `finalize --all` finalizes every part it can and exits 1 when any part was held back or could not be finalized, naming them. `maceff_agentcad stage` refuses a held part, alone, on an assembly's plate or by a job record that names its mesh, and writes nothing (`maceff-agentcad-print-intent`, section 3).

## 6 Recipes

The hex tray example's first version (`walkthrough/v1.scad`, before its walkthrough fixed it) judged against the default printer. QC finds the slivers its pockets leave along the rim, against the 0.45 mm of the smallest feature.

```console
# recipe: examples
$ maceff_agentcad session start examples/hex_tray
Session started
$ maceff_agentcad session iterate examples/hex_tray examples/hex_tray/walkthrough/v1.scad
Iteration v1 recorded
$ maceff_agentcad qc examples/hex_tray
hex_tray v1 against Original Prusa MK4
ok: build_volume
warning: min_feature: a wall 0.017 mm thick
limits: min_wall_mm 0.9
qc: 0 error(s), 4 warning(s)
```

Each warning gives the wall, where it is in the part's frame, which layers it spans and the limit with the layer that set it. What it doesn't say is as telling: the hexagonal pockets have a vertex, not a flat, along the row, so neighbours run into each other and the walls between them are missing. QC measures the material a part has, and a wall that isn't there is not a thin one: the top view shows it. Next: fix the source, iterate, and run QC again until the warnings that matter are gone; the hex tray walkthrough does that in two steps, and its last version is the example's source.

The same tray in other poses, before one is declared:

```console
# recipe: examples
$ maceff_agentcad session start examples/hex_tray
Session started
$ maceff_agentcad session iterate examples/hex_tray examples/hex_tray/walkthrough/v1.scad
Iteration v1 recorded
$ maceff_agentcad poses examples/hex_tray --up -z --up y
hex_tray v1 on Original Prusa MK4: overhang is the area past 45 deg
up z  ...  3337
up -z  ...  1199  ...  41.7
up y  ...  592
```

As modelled the tray has the largest first layer and nothing hanging. Turned over it rests on a third of that and spans 41.7 mm of air; stood on its side it has 592 mm2 of overhang. Next: keep the pose as modelled, or, where a turned pose is wanted for a surface's sake, declare it in `[qc] pose` and run QC on it.

QC judges an iteration, so a project with no session has nothing to judge:

```console
# recipe: examples
$ maceff_agentcad qc examples/j_hook
# exit 2
No session state at
```

Next: start a session and iterate the part (`maceff-agentcad-session`), then run QC.

## 7 Constraints to Probe

- QC judges the latest iteration, not the source as it is now: `maceff_agentcad session iterate` first, then `maceff_agentcad qc PROJECT`.
- A width is read off the mesh only where the mesh can show it: `maceff_agentcad qc` lists the rules it could not measure at a VoxelCAD part's resolution (`maceff-agentcad-engines`).
- The rules come from a printer: `maceff_agentcad qc` names the printer, its source and each limit's layer on its first and `limits:` lines; `maceff_agentcad printers` lists the choices.

## 8 Integration with Other Policies

- `maceff-agentcad-start`: where QC sits on the way to a print.
- `maceff-agentcad-printers`: the printers, their build volumes and process defaults.
- `maceff-agentcad-session`: finalize, the viewer, and the tray's own findings.
- `maceff-agentcad-engines`: the metadata an engine gives QC: the declarations of a program, and the resolution and frame of a voxel mesh.
- `maceff-agentcad-policies`: how this policy is found and read.

## 9 Anti-Patterns

- **A clean report read as a printable part**: rules that are not measured are listed for a reason; a part QC passed can still have a wall too thin to print.
- **Arguing with the wrong limit**: the finding names the layer that set it; change that layer, not a different one.
- **Turning a rule off to pass a gate**: `off` is listed in every report; fix the part, or set the limit in `[qc] limits` with the reason in a comment.
- **A pose in prose**: a pose written in notes is not the pose QC judged; declare it in `[qc] pose` or with `print_pose`.
- **A box around the whole part**: a feature that claims every finding turns every warning into an error of that feature and says nothing about which feature is thin; box the feature itself.
- **Suppressing to pass**: every suppression and loosened limit is listed with its reason; a reason a reviewer would not accept is a finding left unfixed.
- **A voxel part read as exact**: a wall measured on a voxel mesh is good to about the mesh's resolution, which its uncertainty states; a wall the report lists as not measured was not found thick, it was not looked at.
- **A quote in an OpenSCAD annotation string**: OpenSCAD prints strings without escaping them, so a quote can end the string early; the declaration then fails with its line in the message, or reads shorter than written.

## 10 Evolution and Feedback

This policy ships with maceff-agentcad and changes with the command it governs; a change to QC's rules, limits, pose or gate updates this policy in the same pull request.
