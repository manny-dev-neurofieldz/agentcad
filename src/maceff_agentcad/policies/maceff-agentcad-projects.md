# Projects: Where a Design Lives and How It Is Configured

**Type**: Capability Policy (projects and configuration)
**Scope**: Any agent or person creating, finding or configuring an maceff-agentcad project
**Status**: ACTIVE
**Commands**: maceff_agentcad new-project, maceff_agentcad projects, maceff_agentcad status, maceff_agentcad open, maceff_agentcad config-init, maceff_agentcad config-show

## Purpose

Every maceff-agentcad command works on a project: a folder whose `maceff-agentcad.toml` names the engine, the views, the print intent, the checks and the mates of one part or one assembly. This policy says what a project folder holds, how a command finds one, where a session writes, how a project is created or an existing folder made into one, how to see what a command will use, and which policy governs each table of the file.

## Reaching for It

- A new part with nowhere to live yet: `maceff_agentcad new-project NAME` (in the designs directory, or `-b BASE`).
- A folder you already keep the part in: `maceff_agentcad config-init` there, which makes it a project in place.
- Which settings a command will really use here: `maceff_agentcad config-show` (from this folder upward), or `maceff_agentcad status PROJECT` with its file counts.
- Where a project is, by name: `maceff_agentcad open NAME`; which projects exist: `maceff_agentcad projects`.
- What happened in a project's design: its session (`maceff_agentcad session status`, `maceff-agentcad-session`), not these commands.

## CEP Navigation Guide

**1 What a Project Is**
- What makes a folder a project, and what does it hold?
- How does a command find the project it is given?

**1.1 Where Outputs Go**
- Where does a session write its renders, exports and record?
- What must a project kept outside the designs directory state?

**1.2 Part Subprojects**
- How does an assembly declare its parts, and how many of each it uses?

**2 Creating a Project**
- How is a new project created, and what does it start with?
- How is an existing folder made a project?

**3 Inspecting Projects**
- How are the projects listed?
- How is one project's state read, or its path printed?
- How is the configuration a command will use shown?

**4 The maceff-agentcad.toml Tables**
- Which tables does the file hold, and which policy governs each?
- Which values does the template state that the designer has not chosen?

**5 Recipes**
- How is a project made where you want it, and its settings read back?

**6 Constraints to Probe**
- Which of a project's settings are checked by a command before a session relies on them?

**7 Integration with Other Policies**
- Which policies govern the work done inside a project?

**8 Anti-Patterns**
- Which ways of placing or configuring a project mislead?

**9 Evolution and Feedback**
- How does this policy change?

=== CEP_NAV_BOUNDARY ===

## 1 What a Project Is

A project is a folder with an `maceff-agentcad.toml` file; maceff-agentcad recognizes a project by that file and nothing else. The folder holds `source/` (the engine's source files), `renders/` (images), `exports/` (meshes and other geometry, and the print manifest), and once a session has run, `_work/` (the session record and every iteration's files) and `index.html` (the viewer).

A command given a PROJECT takes a name or a path. A name is looked up in the designs directory: the folder `MACEFF_AGENTCAD_DESIGNS_DIR` names, else `designs_dir` in `config.toml` in the user config folder (`$XDG_CONFIG_HOME/maceff-agentcad` or `~/.config/maceff-agentcad`), else the installed package's output defaults. A project's own settings cannot move it, because the lookup happens before any project is read. `new-project` without `-b` creates the project there, so its name is found. When no folder of that name is there, the argument is tried as a path. `status`, the session commands, `viewer`, `qc` and `stage` also find a part subproject by its own folder name under any project in the designs directory. `open` takes a name only.

### 1.1 Where Outputs Go

A key nobody reads is no mistake: a project file and a job record may hold what their owner wants. One that looks like a key that is read (`gat` for `gate` under `[qc]`, `quantiti` in an `[[item]]`) most likely is, and every command that reads the file for its work warns of it on stderr with the key it resembles (`records check` among its warnings). A look through many projects says nothing of theirs. The value is not used until the key is right.

A session writes into the folder that `[output] base_dir` and `sub_dir` name, joined with the project folder's name. A relative `base_dir` is relative to the `maceff-agentcad.toml` it is written in, so `base_dir = ".."` with `sub_dir = "."` names the project folder itself, wherever it is; projects made by `new-project` and `config-init` are written that way. A project without an `[output]` table (written by hand, or by an older template) uses the package defaults, and its sessions write to the folder of its name in the designs directory rather than to the folder it is in. Give such a project those two lines before its first session.

The same table sets `image_size` (pixels per side of a session's renders, default 1024), `default_views` (the camera presets a session renders) and `viewer_embed_mb` (each variant's meshes are embedded in the viewer up to this size and linked beside the page beyond it, default 8).

### 1.2 Part Subprojects

An assembly lists its parts in `[project] parts`: globs, relative to its folder, of part subprojects, each a folder with its own `maceff-agentcad.toml` (for example `parts = ["parts/*"]`). The parent then iterates and finalizes every part with `--all`, its viewer shows each part's latest mesh with a toggle, and `projects` lists the parts under it. A part's `[project] quantity` (default 1) says how many the assembly uses: the viewer labels the part's toggle with it, the print manifest lists it, and `stage` stages that many copies unless told otherwise.

## 2 Creating a Project

`maceff_agentcad new-project NAME` creates the folder `NAME` in the designs directory with `source/`, `renders/` and `exports/`, and writes `maceff-agentcad.toml` from the template unless the folder already has one: then the command says so, with the engine the project has, and changes nothing. `-e`/`--engine` names the engine the file declares (default `openscad`; `maceff_agentcad info` lists the registered engines), `-d`/`--description` its description, and `-b`/`--base-dir` another base directory: the project is then created in that directory's `mechanical_designs` folder, and its sessions write there. NAME is one folder name; a path, or an engine that is not registered, is refused before anything is written. The command ends with the next two commands to type.

`maceff_agentcad config-init` writes the template into the current directory, which makes that folder a project wherever it is. `-n`/`--name` sets the project name (default: the folder's name) and `-d`/`--description` the description. An existing `maceff-agentcad.toml` is kept, and the command exits 1, unless `-f`/`--force` is given. The file it writes declares the `openscad` engine; change `[project] engine` for another.

## 3 Inspecting Projects

`maceff_agentcad projects` names the designs directory and lists the projects that are its direct subfolders, with engine and description, each followed by the part subprojects it declares. A project kept anywhere else is not listed.

`maceff_agentcad status PROJECT` prints the project's resolved configuration and counts its files: sources, PNG renders, exports of each format and JSON manifests, and whether a viewer page exists. An `[engine]` table for another engine than the project's is marked: it's used only for a source of that engine. A project that isn't found is an error (exit 1). The state of its session is `maceff_agentcad session status` (`maceff-agentcad-session`).

`maceff_agentcad open NAME` prints where the project is, for a shell to change into: a name, a path or a part's own name, looked up as every command does. One that isn't there is an error (exit 1).

`maceff_agentcad config-show` prints the configuration found from the current directory upward, from the nearest `maceff-agentcad.toml` in this folder or a parent; none is an error (exit 1). The print lines it shows are typed fields that hold defaults where the file states nothing; what the project actually states is its `[print]` table (`maceff-agentcad-print-intent`).

## 4 The maceff-agentcad.toml Tables

| Table | Holds | Governed by |
|---|---|---|
| `[maceff-agentcad]` | `version`, the configuration format's version | this policy |
| `[project]` | `name`, `engine`, `description`, `parts`, `quantity` | this policy |
| `[output]` | `base_dir`, `sub_dir`, `image_size`, `default_views`, `viewer_embed_mb` | this policy, section 1.1 |
| `[engine.<name>]` | one engine's settings; only the project engine's table is used | `maceff-agentcad-engines` |
| `[print]` | the neutral print intent | `maceff-agentcad-print-intent` |
| `[slice]`, `[slice.<target>]` | a target's native slicer settings | `maceff-agentcad-print-intent`, `maceff-agentcad-gcode` |
| `[qc]`, `[printers.<name>]` | the design-rule checks and the printers they judge against | `maceff-agentcad-qc`, `maceff-agentcad-printers` |
| `[mates.<name>]` | a mate, its datums and its windows | `maceff-agentcad-fit` |

The template states a `[print]` table with a material, a layer height, an infill, a supports flag and a printer. Once in the file those values are the project's stated intent and reach the print manifest, whether or not anyone chose them: set them to what the part needs, or delete the lines that are not decided yet.

A value of the wrong kind in `[project]`, `[output]`, `[print]` or the `[engine.<name>]` table of an engine that comes with maceff-agentcad (`quantity = "two"`, `supports = "false"`, a view that is none) is an error for every command on that project, one line with the file and the key. A command that looks through many projects, such as `projects` or `gallery build`, says so and leaves that project out.

## 5 Recipes

A project made under a base folder you choose, then read back:

```console
# recipe: empty
$ maceff_agentcad new-project bracket -e build123d -d "a wall bracket" -b .
Created project: mechanical_designs/bracket
maceff-agentcad.toml - project config (engine: build123d)
$ maceff_agentcad status mechanical_designs/bracket
Name: bracket
Engine: build123d
Description: a wall bracket
source/  : 0 files
```

`status` takes the path because a project under another base is not in the designs directory, where a name is looked up (section 1). Next: put the source in `source/`, set the `[print]` lines to what the part needs (section 4), and start a session.

The folder you are in, made a project in place, and what a command will use there:

```console
# recipe: empty
$ maceff_agentcad config-init -n tray
Created ...maceff-agentcad.toml
$ maceff_agentcad config-show
Name: tray
Engine: openscad
Material: PLA
$ maceff_agentcad config-init
# exit 1
maceff-agentcad.toml already exists. Use --force to overwrite.
```

`Material: PLA` is the template speaking, not a decision: set the `[print]` table or delete its lines before a print (section 4). Next: change `[project] engine` if the part is not OpenSCAD.

## 6 Constraints to Probe

- A name is looked up only in the designs directory: `maceff_agentcad projects` names that folder and lists what a name can reach; set `MACEFF_AGENTCAD_DESIGNS_DIR` to move it, or pass a path for a project kept anywhere else.
- A project outside the designs directory writes its session where its `[output]` table says: `maceff_agentcad config-show` prints the designs directory that table names (`base_dir` joined with `sub_dir`), and the session writes into the folder of the project's name inside it (section 1.1).
- An existing `maceff-agentcad.toml` is never overwritten by accident: `maceff_agentcad config-init` refuses with exit 1 unless `--force`.
- The template states print values nobody chose: `maceff_agentcad config-show` prints them as the project's material, layer height and printer until the `[print]` table is edited.
- An assembly's parts are found by its `parts` globs: `maceff_agentcad projects` lists each project's parts under it, so a glob that matches nothing shows as a project without parts.

## 7 Integration with Other Policies

- `maceff-agentcad-start`: where making a project sits among the goals.
- `maceff-agentcad-session`: the design loop that runs inside a project.
- `maceff-agentcad-engines`: the engine a project names and its `[engine.<name>]` settings.
- `maceff-agentcad-print-intent`, `maceff-agentcad-qc`, `maceff-agentcad-fit`: the tables that state how the part prints, what it is checked against and how it mates.
- `maceff-agentcad-viewer`: the page a project's sessions produce, and the gallery of projects.
- `maceff-agentcad-policies`: how this policy is found and read.

## 8 Anti-Patterns

- **A project outside the designs directory without `[output]`**: its sessions write to another folder; the two lines of section 1.1 keep them in the project.
- **Template values left as intent**: a `[print]` table nobody edited states a material and a layer height nobody chose.
- **Looking up an unlisted project by name**: `projects` and `open` see only the designs directory; pass a path.

## 9 Evolution and Feedback

This policy ships with maceff-agentcad and changes with the project commands and the configuration file; a new table or key updates this policy in the same pull request.
