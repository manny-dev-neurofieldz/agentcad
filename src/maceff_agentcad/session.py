"""Design session - iteration lifecycle for the agentic feedback loop.

A DesignSession tracks the full history of a design's evolution:
each iteration captures the source code, rendered views, analysis notes,
and any modifications. The session integrates with DesignProject for
organized output and HTML viewer generation.

The agent drives the loop:
    1. session.iterate(code) - saves code, renders views
    2. Agent reads PNGs via Read tool, analyzes visually
    3. session.note(text) - records analysis/observations
    4. Agent modifies code, calls session.iterate(new_code)
    5. session.finalize() - exports STL, generates HTML viewer

Usage:
    session = DesignSession("bracket", engine)
    it = session.iterate(scad_code)          # renders, returns iteration
    session.note("Holes look solid, need tag('remove')")
    it = session.iterate(fixed_code)         # re-renders
    session.note("Through-holes confirmed from bottom view")
    result = session.finalize()              # STL + HTML viewer
"""

import hashlib
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from maceff_agentcad import carried
from maceff_agentcad.camera import STANDARD_PRESETS
from maceff_agentcad.config import OutputConfig, ProjectConfig
from maceff_agentcad.engine import CADEngine, RenderResult
from maceff_agentcad.output import DesignProject
from maceff_agentcad.findings import Finding
from maceff_agentcad.report import Report, changed_defines, compared_with, feature_effect, rejudge
from maceff_agentcad.textfile import FileError, read_utf8
from maceff_agentcad.viewer import version_rows

NOT_JUDGED = ("not judged: the export that wrote this mesh is unknown (its record is missing and it could not be "
              "written again), so where the mesh sits is not known")

SESSION_STATE_FILE = "session.json"
#: An iteration's exact shape, beside its images: what the next one is compared with.
SHAPE_FILE = "shape.brep"
#: Session record schema. 1: iterations carried paths and notes only.
#: 2: each iteration also keeps the measured metadata it was rendered with,
#: the defines in force, a hash of its source, and the feature-effect report
#: against the previous iteration. A v1 file loads with those fields absent.
#: 3: an iteration's judgments (the tray's findings) are kept apart from its
#: measurements, under "judgments", and the session records the rules they were
#: judged by. Judgments are recomputed from the measurements against the current
#: rules whenever a session loads, so a v2 file loads and is judged afresh.
SESSION_SCHEMA = 3


# what OpenSCAD answers when it is asked for the mesh of a drawing, or of nothing
_NOTHING_SOLID = ("not a 3D object", "top level object is empty")


@dataclass
class Iteration:
    """One iteration of the design loop."""
    number: int
    timestamp: str
    source_code: str
    source_path: Optional[Path] = None
    render_result: Optional[RenderResult] = None
    notes: List[str] = field(default_factory=list)
    #: Measured facts the engine reported for this iteration (METADATA_KEYS).
    #: Persisted so the record, not a re-render, answers what each iteration
    #: measured; ``feature_effect`` compares consecutive records.
    metadata: Dict[str, Any] = field(default_factory=dict)
    #: Parameter overrides in force for this iteration.
    defines: Dict[str, str] = field(default_factory=dict)
    #: sha256 of the source text and the modules carried with it, to tell "the source changed" from "it did not".
    source_hash: str = ""
    #: The feature-effect report against the previous iteration.
    report: Optional[Report] = None
    #: The file the source was read from (the user's, not the copy kept here): a QC finding that a
    #: program's annotation claims names its line in this file.
    origin: Optional[str] = None
    #: The modules carried with the copy: path in its modules folder -> the file it was read from.
    modules: Dict[str, str] = field(default_factory=dict)
    _saved_image_paths: Dict[str, Path] = field(default_factory=dict)

    def origins(self) -> Optional[Dict[str, str]]:
        """The user's file behind each file kept here: the source and the modules carried with it."""
        if not self.origin or not self.source_path:
            return None
        copies = carried.folder_of(self.source_path)
        return {str(self.source_path): self.origin, **{str(copies / name): file for name, file in self.modules.items()}}

    @property
    def image_paths(self) -> Dict[str, Path]:
        if self.render_result:
            return self.render_result.images
        return self._saved_image_paths

    def to_dict(self) -> Dict[str, Any]:
        return {
            "number": self.number,
            "timestamp": self.timestamp,
            "source_path": str(self.source_path) if self.source_path else None,
            "image_paths": {k: str(v) for k, v in self.image_paths.items()},
            "notes": list(self.notes),
            "metadata": dict(self.metadata),
            "defines": dict(self.defines),
            "source_hash": self.source_hash,
            "origin": self.origin,
            "modules": dict(self.modules),
            "report": self.report.to_dict() if self.report else None,
            "judgments": {"findings": [f.to_dict() for f in self.report.findings]} if self.report else None,
        }

    @property
    def failed(self) -> Optional[str]:
        """What the engine said when this iteration failed, or None for one that rendered."""
        if self.metadata.get("failed") or self.metadata.get("render_error"):
            return self.metadata.get("failed") or self.metadata["render_error"]
        return None if self.image_paths else self.metadata.get("measure_error")      # a record from before "failed"

    @property
    def no_part(self) -> Optional[Tuple[str, str]]:
        """What is wrong and why, for an iteration that left no part: it did not build, or what it made is flat or
        empty. None for a part, also for one whose pictures failed after it was measured, and for one that rendered and
        could not be measured (``unmeasured``): an export that ran out of time says nothing of the part."""
        volume = self.metadata.get("volume")
        if volume:
            return None
        if volume is not None:
            return "is flat or empty", self.failed or "its volume is 0"
        if self.failed:
            return "did not build", self.failed
        why = self.unmeasured
        return ("is flat or empty", why) if why and any(says in why for says in _NOTHING_SOLID) else None

    @property
    def unmeasured(self) -> Optional[str]:
        """Why an iteration that rendered has no measurements, when it has none."""
        return None if "volume" in self.metadata else self.metadata.get("measure_error")

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Iteration":
        src = Path(data["source_path"]) if data.get("source_path") else None
        code = read_utf8(src) if src and src.exists() else ""
        rep_data = data.get("report")
        judged = (data.get("judgments") or {}).get("findings") or []
        report = Report(lines=list(rep_data.get("lines", [])), warnings=list(rep_data.get("warnings", [])),
                        deltas=dict(rep_data.get("deltas", {})), changed=rep_data.get("changed"),
                        findings=[Finding.from_dict(f) for f in judged]) if rep_data else None
        return cls(
            number=data["number"],
            timestamp=data["timestamp"],
            source_code=code,
            source_path=src,
            notes=list(data.get("notes", [])),
            metadata=dict(data.get("metadata") or {}),
            defines=dict(data.get("defines") or {}),
            source_hash=data.get("source_hash") or (source_hash(code) if code else ""),
            report=report,
            origin=data.get("origin"),
            modules=dict(data.get("modules") or {}),
            _saved_image_paths={k: Path(v) for k, v in (data.get("image_paths") or {}).items()},
        )


_IN_PROJECT = re.compile(r"(?P<root>.+)[\\/]_work[\\/].+")


def _found_here(data: Dict[str, Any], project_dir: Path) -> None:
    """Point an iteration's record at the files of the folder it is in. A record names its files by their whole path:
    after a move they are gone, and in a copy they are the files of the project it was copied from. A file that is not
    in this folder keeps the path it has."""
    within = _IN_PROJECT.fullmatch(str(data.get("source_path") or ""))
    if not within:
        return
    root = within["root"]

    def here(path):
        if not isinstance(path, str) or not path.startswith((root + "/", root + "\\")):
            return path
        own = Path(project_dir, *re.split(r"[\\/]", path[len(root) + 1:]))
        return str(own) if own.exists() else path

    data["source_path"], data["origin"] = here(data["source_path"]), here(data.get("origin"))
    for table in ("image_paths", "modules"):
        data[table] = {key: here(path) for key, path in (data.get(table) or {}).items()}


def _names(name: Any, folder: Path) -> bool:
    """Whether ``name`` is this very folder's: as it is written, or in other capitals where those are the same, or by a
    link. A folder reached so keeps the name its record has; a copy or a renamed one has another."""
    if not isinstance(name, str) or Path(name).name != name:
        return False
    beside = folder.with_name(name)
    return folder.resolve().name == name or beside.exists() and beside.samefile(folder)


_NO_MODULE = re.compile(r"ModuleNotFoundError: No module named '([^'.]+)")


def sibling_import_note(errors: List[str], origin: Optional[Path]) -> Optional[str]:
    """What to do about a failed import of a module kept beside the source, else None.

    An iteration renders its own copy of the source with the modules its import statements name
    (``carried``); one that is named only as text, to ``importlib`` say, is not copied and not found.
    """
    found = _NO_MODULE.search("\n".join(errors))
    if found is None or origin is None:
        return None
    name, folder = found.group(1), Path(origin).resolve().parent
    if not ((folder / f"{name}.py").is_file() or (folder / name).is_dir()):
        return None
    return (
        f"'{name}' is beside {Path(origin).name}, but an iteration renders a copy of the source and of the modules "
        f"its import statements name, and none of them names '{name}': import it with an import statement"
    )


_NO_FILE = re.compile(r"(?:Can't (?:find|open)|The file) [a-z ]*'([^']+)'(?:\. in file (.+), line \d)?")


def missing_file_note(errors: List[str], copy: Path, origin: Optional[Path]) -> Optional[str]:
    """What to do about files that OpenSCAD doesn't find from the iteration's ``copy`` but would from the source."""
    if origin is None:
        return None
    there = Path(os.path.abspath(origin)).parent
    here, modules = os.path.realpath(Path(copy).parent), str(carried.folder_of(copy))
    names, left_out = [], []
    for name, named_in in _NO_FILE.findall("\n".join(errors)):
        if name.endswith(carried.NOT_CARRIED):
            left_out.append(name[:-len(carried.NOT_CARRIED)])
            continue
        # beside the file that names it, which OpenSCAD gives from the folder it runs in, or beside the source; an
        # older OpenSCAD names no file, and then it may be any of those carried
        folders = [os.path.realpath(os.path.dirname(named_in))] if named_in else sorted(f for f, _, _ in os.walk(modules))
        for folder in folders + [here]:
            path = os.path.realpath(os.path.join(folder, name))
            name_there = os.path.relpath(path, modules if path.startswith(modules + os.sep) else here)
            if (there / name_there).is_file():
                names.append(name_there)
                break
    notes, part = [], Path(origin).name
    if names:
        notes.append(
            f"{', '.join(dict.fromkeys(names))}: found from {part}, but an iteration renders a copy of the source and "
            f"of the files that include and use name in its folder or below, and nothing else: name the file by its "
            f"full path"
        )
    if left_out:
        notes.append(
            f"{', '.join(dict.fromkeys(left_out))}: not copied with {part}, because what it includes or uses would be "
            f"other files from the copy (it is a link, or it names a file that is not beside it, and {part} has its own "
            f"of that name): in it, name those files by their full path"
        )
    return "; ".join(notes) or None


def source_hash(text: str, modules: Optional[Dict[str, bytes]] = None) -> str:
    """One hash for a program: its text, and the name and content of each module carried with it."""
    h = hashlib.sha256(text.encode("utf-8"))
    for name, content in sorted((modules or {}).items()):
        h.update(f"\0{name}\0{len(content)}\0".encode("utf-8") + content)
    return h.hexdigest()[:16]


class DesignSession:
    """Manages the full iteration lifecycle for a design.

    Args:
        name: Design name (used for project folder and filenames).
        engine: CAD engine to render with.
        config: Optional project config (for output paths, engine settings).
        max_iterations: Safety limit to prevent infinite loops.
        views: Camera views to render each iteration.
    """

    def __init__(
        self,
        name: str,
        engine: CADEngine,
        config: Optional[ProjectConfig] = None,
        max_iterations: int = 10,
        views: Optional[List[str]] = None,
        params: Optional[Dict[str, Any]] = None,
        defines: Optional[Dict[str, str]] = None,
    ):
        self.name = name
        self.engine = engine
        self.config = config or ProjectConfig()
        self.max_iterations = max_iterations
        self.views = views or self.config.output.default_views
        self.params = params or {}
        #: Model parameter overrides passed to every render and export.
        self.defines: Dict[str, str] = dict(defines or {})
        self.iterations: List[Iteration] = []
        self._finalized = False
        #: Meshes of part subprojects gathered by ``finalize --all``:
        #: (name, path, quantity), attached to the latest variant so the
        #: viewer shows the assembly with one toggle per part.
        self.part_meshes: List[tuple] = []

        # Set up project
        self.project = DesignProject(
            name, self.config.output,
            source_extension=engine.file_extension,
            syntax_language=engine.syntax_language,
        )
        self.project.metadata["engine"] = engine.name
        self.project.metadata["started"] = datetime.now().isoformat()
        self.project.setup()

        # Working directory for intermediate files
        self._work_dir = self.project.project_dir / "_work"
        self._work_dir.mkdir(exist_ok=True)

    @property
    def iteration_count(self) -> int:
        return len(self.iterations)

    @property
    def current(self) -> Optional[Iteration]:
        return self.iterations[-1] if self.iterations else None

    def check_takes_another(self) -> None:
        """RuntimeError when no iteration can be added: the session is finalized, or has all it may hold."""
        if self._finalized:
            raise RuntimeError("Session already finalized; `maceff_agentcad session reopen` to continue it")
        if self.iteration_count >= self.max_iterations:
            raise RuntimeError(
                f"the session holds at most {self.max_iterations} iteration(s) and has them all: finalize it "
                f"(`maceff_agentcad session finalize`), or start again with a higher cap (`maceff_agentcad session start "
                f"--force --max-iter N`, which archives this record)"
            )

    def iterate(self, source_code: str, defines: Optional[Dict[str, str]] = None,
                origin: Optional[Path] = None) -> Iteration:
        """Submit new source code, render it, and record the iteration.

        ``defines`` are per-iteration overrides layered on the session's own;
        they are recorded on the iteration and do not change the session's.
        ``origin`` is the file the code was read from: the modules it imports (in OpenSCAD,
        the files it includes or uses) from that folder, or has with it as a copy, are copied too.
        Returns the Iteration with render results and image paths.
        Raises RuntimeError if the session is finalized (``reopen()`` first)
        or max_iterations is exceeded.
        """
        self.check_takes_another()
        effective = dict(self.defines)
        effective.update(defines or {})
        n = self.iteration_count + 1

        # Read once: what is hashed is what is kept and rendered, whatever happens to the originals meanwhile
        files_of = carried.scad_files_of if self.engine.syntax_language == "openscad" else carried.modules_of
        modules, read_from = files_of(source_code, Path(origin)) if origin else ({}, {})

        # Save source to work dir. Files already carrying this number belong
        # to a session the record does not know about (a restart before
        # archiving existed); they move aside rather than being overwritten,
        # so no export can later be mistaken for this iteration's.
        src_path = self._work_dir / f"{self.name}_v{n}{self.engine.file_extension}"
        render_dir = self._work_dir / f"v{n}"
        stale = [p for p in self._work_dir.glob(f"{self.name}_v{n}.*")]
        stale += [p for p in (render_dir, carried.folder_of(src_path)) if p.exists()]
        if stale:
            aside = self._work_dir / f"stale_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
            aside.mkdir(exist_ok=True)
            for item in stale:
                shutil.move(str(item), str(aside / item.name))
            print(f"maceff_agentcad warning: v{n} files from an unrecorded session moved to {aside}", file=sys.stderr)
        src_path.write_text(source_code, encoding="utf-8")
        carried.write(modules, src_path)
        render_dir.mkdir(exist_ok=True)
        previous = self.compared_with(n)
        self.engine.kept_shapes = (render_dir / SHAPE_FILE,
                                   self._work_dir / f"v{previous.number}" / SHAPE_FILE if previous else None)
        try:
            render_result = self.engine.render(
                src_path, render_dir,
                views=self.views,
                image_size=self.config.output.image_size,
                defines=effective or None,
            )
        finally:
            self.engine.kept_shapes = None

        if not render_result.success:
            note = (sibling_import_note(render_result.errors, origin)
                    or missing_file_note(render_result.errors, src_path, origin))
            if note:
                render_result.errors.append(note)

        metadata = dict(render_result.metadata)
        late = next((e for e in render_result.errors or [] if "timed out after" in e), None)
        if "volume" not in metadata and late:               # the same program again would take as long again
            metadata["measure_error"] = late
        elif "volume" not in metadata and "stl" in self.engine.supported_export_formats:
            # An engine whose render carries no geometry (OpenSCAD renders
            # through its CLI) still measures through the mesh it exports.
            measured = self.engine.export(
                src_path, render_dir / f"{self.name}_v{n}_measure.stl", fmt="stl",
                defines=effective or None,
            )
            if measured.success:
                for key, value in measured.metadata.items():
                    metadata.setdefault(key, value)
            else:
                metadata["measure_error"] = "; ".join(measured.errors) or "STL export for measurement failed"
        if not render_result.success and "measure_error" not in metadata:
            # measured, then refused by the render: without this the record reads as a sound iteration
            metadata["render_error"] = "; ".join(render_result.errors) or "the render failed"
        if not render_result.success:
            metadata["failed"] = "; ".join(render_result.errors) or "the render failed"

        if "face_changes" in metadata:
            metadata["face_changes"]["since"] = previous.number
        digest = source_hash(source_code, modules)
        report = feature_effect(
            previous.metadata if previous else None, metadata,
            source_changed=(digest != previous.source_hash) if previous and previous.source_hash else None,
            defines_changed=changed_defines(previous.defines, effective) if previous else (),
            **self.rules(),
        )

        iteration = Iteration(
            number=n,
            timestamp=datetime.now().isoformat(),
            source_code=source_code,
            source_path=src_path,
            render_result=render_result,
            metadata=metadata,
            defines=effective,
            source_hash=digest,
            report=report,
            origin=str(Path(origin).resolve()) if origin else None,
            modules=read_from,
        )
        self.iterations.append(iteration)
        return iteration

    def compared_with(self, number: int) -> Optional[Iteration]:
        """The iteration that iteration ``number`` is compared with: the last measured one before it."""
        rec = compared_with([{"metadata": it.metadata, "it": it} for it in self.iterations if it.number < number])
        return rec["it"] if rec else None

    def reopen(self) -> None:
        """Continue a finalized session: numbering carries on, nothing is reset."""
        self._finalized = False
        self.project.metadata["reopened"] = datetime.now().isoformat()

    # --- tags ---------------------------------------------------------------

    @property
    def tags_dir(self) -> Path:
        return self.project.project_dir / "tags"

    @property
    def tags(self) -> Dict[str, Dict[str, Any]]:
        """Frozen iterations under ``tags/``: name -> TAG.json contents.

        Read from the folders every time rather than cached in the record,
        so a record written before a tag (or archived after one) never
        disagrees with what is on disk.
        """
        found: Dict[str, Dict[str, Any]] = {}
        if not self.tags_dir.exists():
            return found
        for tag_file in sorted(self.tags_dir.glob("*/TAG.json")):
            try:
                found[tag_file.parent.name] = json.loads(tag_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as e:
                print(f"maceff_agentcad warning: tag record unreadable, skipped: {tag_file}: {e}", file=sys.stderr)
        return found

    def tag(self, name: str, note: Optional[str] = None) -> Path:
        """Freeze the latest iteration under ``tags/<name>/`` for a review round.

        Copies its source, renders, metadata and any export into a folder laid
        out like a project (source/, renders/, exports/) so the viewer can be
        regenerated over it, and writes TAG.json. Refuses to overwrite an
        existing tag: a reviewer's reference must not move under them.
        """
        if not self.iterations:
            raise RuntimeError("No iteration to tag - call iterate() first")
        if not name or "/" in name or name.startswith("."):
            raise ValueError(f"tag name {name!r} must be a plain folder name")
        it = self.iterations[-1]
        dest = self.tags_dir / name
        if dest.exists():
            raise FileExistsError(f"tag {name!r} already exists at {dest}; tags are frozen")
        (dest / "source").mkdir(parents=True)
        (dest / "renders").mkdir()
        (dest / "exports").mkdir()
        stem = f"{self.name}_v{it.number}"
        source = dest / "source" / f"{stem}{self.engine.file_extension}"
        source.write_text(it.source_code, encoding="utf-8")
        if it.source_path:
            carried.write(carried.read(it.source_path), source)
        for view, img in it.image_paths.items():
            if Path(img).exists():
                shutil.copy2(img, dest / "renders" / f"{stem}_{view}.png")
        exported = []
        written = it.source_path.stat().st_mtime if it.source_path and it.source_path.exists() else 0.0
        for candidate in list(self.project.exports_dir.glob(f"{stem}.*")) + list(self._work_dir.glob(f"{stem}.*")):
            if candidate.suffix.lower() in (".stl", ".step", ".3mf", ".svg", ".off", ".amf"):
                if candidate.stat().st_mtime < written:       # an earlier session's file of the same number
                    continue
                target = dest / "exports" / candidate.name
                if not target.exists():
                    shutil.copy2(candidate, target)
                    exported.append(candidate.name)
        if not exported and "stl" in self.engine.supported_export_formats and it.source_path:
            result = self.engine.export(it.source_path, dest / "exports" / f"{stem}.stl", fmt="stl",
                                        defines=it.defines or None)
            for warning in result.warnings:
                print(f"maceff_agentcad warning: tag {name!r} export: {warning}", file=sys.stderr)
            if result.success:
                exported.append(f"{stem}.stl")
            else:
                print(f"maceff_agentcad warning: tag {name!r} has no mesh: {'; '.join(result.errors)}", file=sys.stderr)
        from maceff_agentcad.qc import with_tray
        tray, qc = [f.to_dict() for f in it.report.findings] if it.report else None, it.metadata.get("qc_findings")
        record = {
            "tag": name,
            "iteration": it.number,
            "timestamp": datetime.now().isoformat(),
            "source_hash": it.source_hash,
            "defines": dict(it.defines),
            "metadata": dict(it.metadata),
            "exports": exported,
            "findings": with_tray(tray, qc) if qc else tray,        # as judged now: the tag's page does not judge again
            "note": note or "",
        }
        (dest / "TAG.json").write_text(json.dumps(record, indent=2, default=str), encoding="utf-8")
        (dest / "maceff-agentcad.toml").write_text(
            f'[project]\nname = "{self.name}"\nengine = "{self.config.engine}"\n'
            f'description = "tag {name} of {self.name}: iteration {it.number}"\n', encoding="utf-8"
        )
        return dest

    # --- archive --------------------------------------------------------------

    @classmethod
    def archive_previous(cls, project_name: str, config: Optional[ProjectConfig] = None,
                         reason: str = "") -> Optional[Path]:
        """Move an existing session record and its working files out of the way.

        ``session start -f`` used to overwrite session.json and restart
        numbering at v1, clobbering the earlier v1 files. Now the record and
        every ``_work/v*`` folder and ``_work/<name>_v*`` file move to
        ``_work/archive_<timestamp>/`` with a NOTE naming the reason, and so do
        its pictures and exports: v1 of the new session is another part. Returns
        the archive folder, or None when there was nothing to archive.
        """
        config = config or ProjectConfig()
        work = config.output.designs_dir / project_name / "_work"
        state = work / SESSION_STATE_FILE
        if not state.exists():
            return None
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        archive = work / f"archive_{stamp}"
        n = 1
        while archive.exists():
            n += 1
            archive = work / f"archive_{stamp}_{n}"
        archive.mkdir(parents=True)
        shutil.move(str(state), str(archive / SESSION_STATE_FILE))
        for item in sorted(work.iterdir()):
            if item.name.startswith("archive_") or item == archive:
                continue
            if (item.is_dir() and item.name.startswith("v")) or item.name.startswith(f"{project_name}_v"):
                shutil.move(str(item), str(archive / item.name))
        for kind in ("renders", "exports"):
            for item in sorted((work.parent / kind).glob(f"{project_name}_v*")):
                if item.is_file() and re.match(r"_v\d+(?=[._])", item.name[len(project_name):]):
                    (archive / kind).mkdir(exist_ok=True)
                    shutil.move(str(item), str(archive / kind / item.name))
        (archive / "NOTE.txt").write_text(
            f"Archived {datetime.now().isoformat()} before a new session start.\n"
            f"Reason: {reason or 'session start --force'}\n", encoding="utf-8"
        )
        return archive

    def note(self, text: str) -> None:
        """Add an analysis note to the current iteration."""
        if not self.iterations:
            raise RuntimeError("No iteration to annotate - call iterate() first")
        self.iterations[-1].notes.append(text)

    def _toolpath_pages(self) -> List[Dict[str, Any]]:
        """A toolpath page beside each sliced file (.bgcode or .gcode) in the exports folder; a file that cannot
        be read is warned about and skipped, never fatal to finalize."""
        from maceff_agentcad.gcode import bgcode, model, view

        out = []
        for f in sorted(self.project.exports_dir.glob("*.*")):
            if f.suffix.lower() not in (".bgcode", ".gcode"):
                continue
            page = f.with_suffix(".toolpaths.html")
            try:
                text = bgcode.gcode_text(f)
                cut = bgcode.cut_short(text)
                if cut:
                    print(f"maceff_agentcad warning: {f.name} is cut short: {cut}", file=sys.stderr)
                m = model.parse(text)
                view.write_page(m, page, title=f.stem, budget_mb=self.config.output.viewer_embed_mb)
            except Exception as e:   # one unreadable file must not stop the rest of finalize
                print(f"maceff_agentcad warning: {f.name}: no toolpath page ({type(e).__name__}: {e})", file=sys.stderr)
                continue
            out.append({"file": f.name, "toolpaths": page.name, "layers": len(m.layers)})
        return out

    def finalize(self, export_all: bool = False, findings_shown: bool = False) -> Path:
        """Export all iterations as variants, generate HTML viewer with version history.

        Idempotent: a second call rebuilds the variant list from the
        iterations rather than duplicating it, and exports only iterations
        that have no export yet unless ``export_all``. When the latest iteration
        did not build, is flat or empty, or has no mesh and was never measured, there is no part to finalize: the viewer is written with a
        banner, the manifest is not, and the session stays open (``unbuilt`` says
        why). ``findings_shown`` says
        that the caller prints the QC findings, so an export's warning that is
        one of them is not printed here too. Returns the path to the generated
        index.html.
        """
        self.exports_unwritten = 0
        self.exports_rewritten = 0
        self.exports_made_again = 0       # iterations whose export existed and was made again (export_all)
        self.exports_rewritten = 0        # ... and made again for want of a record of the frame it was written in
        self.exports_unwritten = 0        # exports that could not be written (the old file, if any, stays)
        self.partless: List[int] = []     # earlier iterations that left no part: nothing to export, not tried again
        self.unbuilt: Optional[Tuple[str, str]] = None        # the latest one's no_part, or why it has no mesh
        if not self.iterations:
            raise RuntimeError(f"{self.name} has no iteration to finalize: `maceff_agentcad session iterate "
                               f"{self.name} SOURCE` first")

        self._finalized = True
        self.project.variants.clear()

        from maceff_agentcad.engine import warning_text
        from maceff_agentcad import qc as qcmod
        held_back: List[str] = []         # the latest export's words on its mesh, until QC has had its say

        # Register EVERY iteration as a variant (latest first)
        for it in reversed(self.iterations):
            label = f"v{it.number}"
            if it is self.iterations[-1]:
                label += " (latest)"

            variant_params = dict(self.params)
            variant_params.update(version_rows(it.to_dict()))
            if it.notes:
                variant_params["notes"] = "\n".join(it.notes)

            variant = self.project.add_variant(label, variant_params)
            variant.source_code = it.source_code
            variant.source_path = it.source_path
            variant.findings = [f.to_dict() for f in it.report.findings] if it.report else None

            # Save source
            saved = self.project.save_source(
                variant, it.source_code,
                filename=f"{self.name}_v{it.number}{self.engine.file_extension}",
            )
            if it.source_path:
                carried.write(carried.read(it.source_path), saved)

            # Register renders
            for view, img_path in it.image_paths.items():
                if not Path(img_path).is_file():
                    print(f"maceff_agentcad warning: v{it.number}: its picture {img_path} is not there any more; the viewer "
                          f"goes without it", file=sys.stderr)
                    continue
                self.project.register_render(
                    variant, view, img_path,
                    filename=f"{self.name}_v{it.number}_{view}.png",
                )

            # Export STL for each iteration (the viewer's 3D tab reads STL);
            # an export already on disk is reused unless export_all.
            stl_path = self._work_dir / f"{self.name}_v{it.number}.stl"
            existing = self.project.exports_dir / f"{self.name}_v{it.number}.stl"
            src_mtime = it.source_path.stat().st_mtime if it.source_path and it.source_path.exists() else 0.0
            if it.no_part and (it is self.iterations[-1] or not export_all):
                self._set_aside(existing, src_mtime)
                if it is self.iterations[-1]:
                    self.unbuilt = it.no_part
                else:
                    self.partless.insert(0, it.number)
                continue
            if existing.exists() and export_all:
                self.exports_made_again += 1
            rewrite = False
            fresh = existing.exists() and not export_all and existing.stat().st_mtime >= src_mtime
            if fresh and qcmod.judged_facts(it.metadata, self.engine.MESH_FRAME) is None:
                # a grid engine's export no record ties to the facts it was written with (where its mesh
                # sits, how fine it is) is written again: QC must not judge it by the iteration's facts
                rewrite = True
                fresh = False
            if fresh:
                # an export at least as new as its source is the same geometry
                variant.stl_path = existing
                self._attach_part_meshes(variant, it)
                continue
            stl_result = self.engine.export(
                it.source_path, stl_path, fmt="stl", defines=it.defines or self.defines or None,
            )
            on_mesh = [warning_text(r) for r in stl_result.metadata.get("build_warnings") or [] if r.get("about") == "mesh"]
            for warning in stl_result.warnings:
                if findings_shown and it is self.iterations[-1] and warning in on_mesh:
                    held_back.append(f"maceff_agentcad warning: v{it.number} export: {warning}")
                    continue
                print(f"maceff_agentcad warning: v{it.number} export: {warning}", file=sys.stderr)
            if stl_result.success:
                self.exports_rewritten += rewrite
                it.metadata["export_facts"] = qcmod.export_facts(stl_result.metadata)
                self.project.register_stl(
                    variant, stl_result.output_path,
                    filename=f"{self.name}_v{it.number}.stl",
                )
                self._attach_part_meshes(variant, it)
            else:
                self._set_aside(existing, src_mtime)
                if it is self.iterations[-1] and it.unmeasured and not existing.exists():
                    self.unbuilt = "could not be measured", "; ".join(stl_result.errors) or it.unmeasured
                    continue                            # said once, by the banner
                self.exports_unwritten += 1
                for err in stl_result.errors:
                    print(f"maceff_agentcad warning: v{it.number} STL export failed (viewer without mesh): {err}",
                          file=sys.stderr)

        # QC for a project that declares [qc]: judged on the latest export; the gate holds the
        # manifest back on an error, and the viewer is still written, with a banner
        self.qc_report, self.qc_failed = None, False
        self.project.banner = None
        for key in ("held_by_qc", "qc_banner"):           # a finalize the gate does not hold clears an earlier hold
            self.project.metadata.pop(key, None)
        for it in self.iterations:
            it.metadata.pop("qc_findings", None)          # an earlier finalize's
        if self.unbuilt:
            self.project.banner = (f"Not finalized: v{self.iterations[-1].number}, the latest iteration, {self.unbuilt[0]} "
                                   f"({self.unbuilt[1]}), so no print manifest was written.")
            return self._held_viewer()
        qs = qcmod.settings(self.config)
        if qs is not None:
            qs = qcmod.settings_with_assembly(self.config)
            latest = self.iterations[-1]
            stl = self.project.exports_dir / f"{self.name}_v{latest.number}.stl"
            # the mesh QC reads is the finalize export's: its offset and resolution, not the iteration's
            mesh_md = qcmod.judged_facts(latest.metadata, self.engine.MESH_FRAME)
            self.qc_report = qcmod.run(self.config, stl if mesh_md is not None else None, qs,
                                       annotations=latest.metadata.get("qc_annotations"),
                                       origin_of=latest.origins(),
                                       resolution_mm=(mesh_md or {}).get("resolution_mm"),
                                       grid=qcmod.mesh_facts(mesh_md),
                                       no_mesh_reason=NOT_JUDGED if mesh_md is None else None,
                                       build_warnings=(mesh_md or {}).get("build_warnings"),
                                       mesh_checked=bool((mesh_md or {}).get("mesh_checked")))
            if self.project.variants:
                newest = self.project.variants[0]
                # the tray's word on the mesh gives way to QC's: the same check, on the mesh that was written.
                # Where QC had no mesh, or one nobody compared with the part, the tray's stays
                asked = stl.is_file() and bool((mesh_md or {}).get("mesh_checked"))
                kept = {"findings": self.qc_report["findings"], "instead_of": ["mesh_complete"] if asked else []}
                latest.metadata["qc_findings"] = kept                    # so a viewer rebuilt from disk shows them
                newest.findings = qcmod.with_tray(newest.findings, kept)
            held = qcmod.errors(self.qc_report)
            if qs.gate and held:
                self.qc_failed = True
                self.project.banner = (f"QC gate failed: {len(held)} error(s) on v{latest.number}, so no print "
                                       f"manifest was written. " + held[0]["sentence"])
            elif qs.gate and mesh_md is None:
                self.qc_failed = True
                self.project.banner = (f"QC gate failed: v{latest.number} was {NOT_JUDGED}; no print manifest "
                                       "was written")
        said = [f["sentence"] for f in (self.qc_report or {}).get("findings", []) if f["rule"] == "mesh_complete"]
        for line in held_back:
            if not any(sentence in line for sentence in said):
                print(line, file=sys.stderr)
        if self.qc_failed:
            self.project.metadata["held_by_qc"] = datetime.now().isoformat()
            return self._held_viewer()

        # Generate print manifest for final iteration
        from maceff_agentcad.manifest import PrintManifest
        manifest = PrintManifest(
            part_name=self.name,
            project_name=self.project.name,
            stl_filename=f"{self.name}_v{self.iterations[-1].number}.stl",
            design_iterations=self.iteration_count,
            engine=self.engine.name,
            agent_notes=[n for it in self.iterations for n in it.notes],
        )
        # The project's [print] intent fills the fields it states (the class defaults stay for the
        # rest), then session params override; the intent itself is kept verbatim
        intent = dict(getattr(self.config, "print_intent", {}) or {})
        for k in ("material", "layer_height", "infill_percent", "supports", "print_orientation",
                  "printer_profile", "filament_profile"):
            if k in intent:
                setattr(manifest, k, intent[k])
        manifest.print_intent = intent
        for k in ("material", "layer_height", "infill_percent", "supports",
                   "print_orientation", "printer_profile"):
            if k in self.params:
                setattr(manifest, k, self.params[k])
        manifest.slice_intent = dict(self.config.slice_intent)
        manifest.parts = ([{"name": name, "quantity": int(quantity), "stl_filename": Path(path).name}
                           for name, path, quantity in self.part_meshes]
                          or [{"name": self.name, "quantity": 1, "stl_filename": manifest.stl_filename}])
        manifest_path = self.project.exports_dir / f"{self.name}.print.json"
        if manifest_path.exists():
            try:
                manifest.fit = PrintManifest.load(manifest_path).fit   # fit results recorded earlier survive a re-finalize
            except (OSError, ValueError, TypeError, KeyError):
                pass

        manifest.sliced = self._toolpath_pages()
        manifest.save(manifest_path)
        self.project.metadata["manifest"] = str(manifest_path.name)

        # Add session metadata
        self.project.metadata["iterations"] = self.iteration_count
        self.project.metadata["finalized"] = datetime.now().isoformat()

        # Store manifest on project for viewer access
        self.project._manifest = manifest

        # Generate HTML viewer
        return self.project.generate_viewer()

    def _held_viewer(self) -> Path:
        """Held, not finalized: the viewer shows why; iterate on without reopening."""
        self._finalized = False
        self.project.metadata["qc_banner"] = self.project.banner          # kept, so a viewer rebuilt from disk shows it
        self.project.metadata["iterations"] = self.iteration_count
        return self.project.generate_viewer()

    def own_export(self, it: Iteration) -> Optional[Path]:
        """The STL in exports/ that this session's finalize wrote for an iteration, or None. A file of that name may be an
        earlier session's: ``start --no-archive`` leaves it there. The record says what finalize wrote; one from before it
        did is judged as finalize judges it, by whether the mesh is as new as the program."""
        stl = self.project.exports_dir / f"{self.name}_v{it.number}.stl"
        if not stl.is_file():
            return None
        made = it.source_path.stat().st_mtime if it.source_path and Path(it.source_path).exists() else 0.0
        return stl if "export_facts" in it.metadata or stl.stat().st_mtime >= made else None

    @staticmethod
    def _set_aside(existing: Path, src_mtime: float) -> None:
        """Another program's mesh (an earlier session's) under this iteration's name must not pass for its own."""
        if existing.exists() and existing.stat().st_mtime < src_mtime:
            existing.replace(existing.with_name(existing.name + ".old"))

    def _attach_part_meshes(self, variant, it: Iteration) -> None:
        """On the latest variant, replace the assembly's own mesh with the parts' meshes."""
        if not self.part_meshes or it is not self.iterations[-1]:
            return
        variant.meshes = []
        for name, path, quantity in self.part_meshes:
            variant.add_mesh(name, Path(path), quantity=quantity)

    def summary(self) -> str:
        """Human-readable session summary."""
        lines = [f"DesignSession: {self.name}"]
        lines.append(f"  Engine: {self.engine.name}")
        lines.append(f"  Iterations: {self.iteration_count}/{self.max_iterations}")
        for it in self.iterations:
            status = "FAILED" if it.failed else "NO PART" if it.no_part else "OK" if (it.render_result and it.render_result.success) or it.image_paths else "?"
            notes_count = len(it.notes)
            lines.append(f"  v{it.number}: [{status}] {notes_count} note(s)")
            if it.failed:
                lines.append(f"    {it.failed.splitlines()[0]}")
            elif it.no_part:
                lines.append(f"    {it.no_part[0]}: {it.no_part[1].splitlines()[0]}")
            if it.defines:
                lines.append("    -D " + " -D ".join(f"{k}={v}" for k, v in sorted(it.defines.items())))
            for note in it.notes:
                lines.append(f"    - {note}")
        for name, tag in self.tags.items():
            lines.append(f"  Tag {name}: v{tag.get('iteration', '?')}" + (f" ({tag['note']})" if tag.get("note") else ""))
        if self._finalized:
            lines.append(f"  Finalized: {self.project.project_dir}")
        return "\n".join(lines)

    @property
    def state_file(self) -> Path:
        return self._work_dir / SESSION_STATE_FILE

    def rules(self) -> Dict[str, Any]:
        """The tray's limits as the engine holds them now, with the layer that set each."""
        from maceff_agentcad.report import rules_of
        return rules_of(self.engine)

    def rejudge(self) -> None:
        """Judge every stored iteration's measurements against the current rules."""
        records = [{"metadata": it.metadata, "source_hash": it.source_hash, "defines": it.defines} for it in self.iterations]
        for it, report in zip(self.iterations, rejudge(records, **self.rules())):
            if report is not None:
                it.report = report

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema": SESSION_SCHEMA,
            "name": self.name,
            "engine_name": self.engine.name,
            "max_iterations": self.max_iterations,
            "views": list(self.views),
            "params": dict(self.params),
            "defines": dict(self.defines),
            "finalized": self._finalized,
            "project_metadata": dict(self.project.metadata),
            "tags": dict(self.tags),
            "judged_with": {k: v for k, v in self.rules().items()},
            "iterations": [it.to_dict() for it in self.iterations],
        }

    def save_state(self) -> Path:
        """Persist session state to {project_dir}/_work/session.json."""
        self._work_dir.mkdir(parents=True, exist_ok=True)
        path = self.state_file
        part = path.with_name(path.name + ".part")
        part.write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")
        part.replace(path)                       # the whole old record or the whole new one, never half of one
        return path

    @classmethod
    def load_state(
        cls,
        project_name: str,
        engine: CADEngine,
        config: Optional[ProjectConfig] = None,
    ) -> "DesignSession":
        """Reconstruct a session from {project_dir}/_work/session.json.

        Args:
            project_name: Project folder name (becomes session name).
            engine: Reconstructed engine (caller provides via get_engine()).
            config: Project config (defaults to fresh ProjectConfig()).

        The folder says which project this is, not the name in the record: a copied or renamed folder keeps the
        record of the project it was, and work in it must not land in that one.
        """
        config = config or ProjectConfig()
        project_dir = config.output.designs_dir / project_name
        state_path = project_dir / "_work" / SESSION_STATE_FILE
        if not state_path.exists():
            raise FileNotFoundError(
                f"No session state at {state_path}. Run `maceff_agentcad session start {project_name}` first."
            )

        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("iterations", []), list):
                raise ValueError("it holds no session")
        except ValueError as e:
            raise FileError(f"{state_path} is no whole session record ({e}): put back a good copy, or start again with "
                            f"`maceff_agentcad session start {project_name} --force`, which keeps this one in an archive") from e

        # Sanity: engine match
        if data.get("engine_name") and data["engine_name"] != engine.name:
            raise ValueError(
                f"Session was started with engine '{data['engine_name']}' "
                f"but loaded engine is '{engine.name}'."
            )

        session = cls(
            name=data["name"] if _names(data.get("name"), project_dir) else project_name,
            engine=engine,
            config=config,
            max_iterations=data.get("max_iterations", 10),
            # a view that never was one, kept from a project file since put right, would stop every render
            views=[v for v in data.get("views") or [] if v in STANDARD_PRESETS] or None,
            params=data.get("params") or {},
            defines=data.get("defines") or {},
        )
        session._finalized = data.get("finalized", False)
        for meta_k, meta_v in (data.get("project_metadata") or {}).items():
            session.project.metadata[meta_k] = meta_v        # the record, not this load, says when it began
        for it_data in data.get("iterations", []):
            _found_here(it_data, project_dir)
            session.iterations.append(Iteration.from_dict(it_data))
        session.rejudge()          # judgments follow today's rules; the measurements are what was stored
        return session
