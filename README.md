# maceff-agentcad

A design loop for an AI agent and parametric CAD: write the part as code, render and measure it, look, change it, and know when it is right. One command line drives three CAD kernels (build123d, OpenSCAD, VoxelCAD), and every capability ships with a policy the agent reads before it acts.

| | | | |
|:---:|:---:|:---:|:---:|
| <img src="docs/images/hex_tray/v3_iso.png" width="190" alt="A hex pocket tray in OpenSCAD"> | <img src="docs/images/j_hook/v4_front.png" width="190" alt="A pegboard hook in build123d"> | <img src="docs/images/gyroid_support_plug/v1_iso.png" width="190" alt="A gyroid support plug in VoxelCAD"> | <img src="docs/images/peg_plate/try1_section.png" width="190" alt="A fit check, overlap in red"> |
| OpenSCAD: a tray, fixed in three iterations | build123d: a hook, and when to stop | VoxelCAD: a lattice, judged on the right printer | a fit with both bodies: the overlap in red |

Each picture comes from a [walkthrough](#walkthroughs) that runs as printed, replayed by `python examples/build_walkthroughs.py`.

> **Renamed.** This project was called agentcad. The command is now `maceff_agentcad` (`agentcad` still runs and says so on stderr; it is deprecated and will be removed in the next release), the package `maceff_agentcad`, the policies `maceff-agentcad-*` and the plugin's skills `/maceff-agentcad:<skill>`. The old data names are no longer read: rename a project's `agentcad.toml` to `maceff-agentcad.toml`, the `AGENTCAD_*` variables to `MACEFF_AGENTCAD_*`, the user config folder `~/.config/agentcad` to `~/.config/maceff-agentcad`, and the `AGENTCAD_QC` annotations in OpenSCAD sources to `MACEFF_AGENTCAD_QC`. An old `agentcad.toml` where a project is looked for, an `[agentcad]` table, or an `AGENTCAD_QC` echo is reported on stderr or as a render warning, never read.

## Start here

**As a person**

```bash
pip install -e ".[build123d]"            # OpenSCAD and VoxelCAD are optional engines
maceff_agentcad info                             # which engines are installed here
maceff_agentcad session start examples/hex_tray
maceff_agentcad session iterate examples/hex_tray examples/hex_tray/source/hex_tray.scad
```

Then open the four renders the iterate printed, and read [the hex tray walkthrough](examples/hex_tray/WALKTHROUGH.md) to see what they show.

**As an agent**

```bash
pip install -e ".[build123d]"
maceff_agentcad policy navigate start            # maceff-agentcad by goal: the skill, the policies and the first command
maceff_agentcad plugin export --target claude-code -o maceff-agentcad-plugin    # the skills, for a harness that loads plugins
```

Every agent harness reads the same know-how in its own form: a plugin (`claude-code`), a policy root for the [MacEff](https://github.com/cversek/MacEff) agent framework (`maceff`), one [AGENTS.md](AGENTS.md) (`agents-md`), or tool definitions for a model API (`api-tools`).

## Skills

| Skill | Use it when | Walkthrough |
|---|---|---|
| `start` | you have a goal and no map of the commands | (routes to the others) |
| `design-session` | designing, revising or replicating a part | [hex tray](examples/hex_tray/WALKTHROUGH.md), [J-hook](examples/j_hook/WALKTHROUGH.md), [gyroid plug](examples/gyroid_support_plug/WALKTHROUGH.md) |
| `render-gate` | any image or page maceff-agentcad produced is about to be acted on | every walkthrough's "Looked at" |
| `fit-check` | two parts must mate | [peg and plate](examples/peg_plate/WALKTHROUGH.md), [box and lid](examples/screw_box/WALKTHROUGH.md) |
| `reverse-engineer` | a part exists only as a STEP, a mesh or a design record | [plate from its STEP](examples/plate_recovery/WALKTHROUGH.md) |
| `print-prep` | a finished part is headed for a printer | [hex tray, part 2](examples/hex_tray/WALKTHROUGH.md#part-2-from-the-finished-tray-to-a-checked-slice) |
| `review` | before calling a design done, or reviewing someone else's | `maceff_agentcad policy navigate design-review` |

A skill asks; the policies answer. Each one reads the installed version's policies when it runs (`maceff_agentcad policy list`), so it never goes stale.

## The loop

```mermaid
flowchart LR
    S["session start"] --> I["session iterate: render and measure"]
    I --> L{"look at the renders, read the tray"}
    L -- "what looking cannot settle" --> P["probe: rays, sections, knobs, fit"]
    P --> C["change the source or a knob"]
    L -- "something to fix" --> C
    C --> I
    L -- "right" --> F["session finalize: exports, manifest, viewer"]
    F --> Q["qc, stage, read the slice"]
```

## Walkthroughs

Each walkthrough is one session as an agent lives it: the goal, the skill and the policies read, the commands as typed, every iteration's pictures with what was seen and what was changed. `python examples/build_walkthroughs.py` runs every command in them and rebuilds the pictures; `--verify` checks them without writing.

- [A hex tray in OpenSCAD](examples/hex_tray/WALKTHROUGH.md): pockets that meet at their corners, found by looking and measured by QC, fixed in two steps; then staged and its slice checked.
- [A pegboard hook in build123d](examples/j_hook/WALKTHROUGH.md): three print orientations tried, a quiet QC report that broke the peg's fit, and a decision.
- [A gyroid support plug in VoxelCAD](examples/gyroid_support_plug/WALKTHROUGH.md): the right printer, specks at the cut edge the render could not show, and a skin whose cost only the render showed.
- [A peg and its plate](examples/peg_plate/WALKTHROUGH.md): a clearance chosen with both bodies, an insertion sweep, a pass read with its number, and a census of what is in each hole before the plate is changed.
- [A lid held by four screws](examples/screw_box/WALKTHROUGH.md): holes that don't line up, a screw a millimetre too long, and a mate that says what holds it.
- [A plate rebuilt from its STEP](examples/plate_recovery/WALKTHROUGH.md): numbers recovered by the probes, not traced, and a gate that passed while the windows did not.
- [A snap arm and its stop](examples/snap_arm/WALKTHROUGH.md): a part whose job is to bend, read by the flex probe: what a press does with and without the post, and how the snap feels.

## How it is built

```mermaid
flowchart TB
    A["agent or person"] --> CLI["maceff-agentcad command line"]
    POL["policies: one per capability, read before acting"] -.-> A
    SK["skills: the questions, by goal"] -.-> A
    CLI --> E{"CADEngine contract"}
    E --> O["OpenSCAD"]
    E --> B["build123d"]
    E --> V["VoxelCAD"]
    CLI --> SES["sessions, tray, viewer"]
    CLI --> PR["probes, compare, fit"]
    CLI --> PT["QC, staging, G-code, printer hosts"]
```

## More

- [Reference](docs/reference.md): every engine, command family and convention in full.
- Policies: `maceff_agentcad policy list`, then `navigate` and `read`; [how they are written](docs/reference.md#policies).
- [Cold-start acceptance](docs/reference.md#cold-start-acceptance-before-a-release): the pre-release test that an agent arriving cold can use the tool.
- [The size coupon](examples/size_coupon/README.md): a 21-minute print to measure before a clearance is chosen; it says by how much your printer misses.
- [The gallery](https://manny-dev-neurofieldz.github.io/maceff-agentcad/): every example built by CI, each with its viewer.
- [Where the guidance came from](docs/policy_ledger.md).

## License

MIT
