"""HTML design viewer generator.

Uses the maceff_agentcad.templating API to build interactive project viewer pages.
Nothing here assumes a source language: the extension and highlighting
language come from the project (set by the session from its engine), and the
on-disk scan in ``regenerate_from_project_dir`` builds its filename pattern
from the registered engines.
"""

import json
import re
import sys
from datetime import datetime
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING, Dict, Iterable, List, Optional, Set
from urllib.parse import quote, unquote

from maceff_agentcad import whole
from maceff_agentcad.templating import Page

if TYPE_CHECKING:
    from maceff_agentcad.config import ProjectConfig
    from maceff_agentcad.output import DesignProject


def _relative(base: Path, target: Path) -> str:
    try:
        return str(target.relative_to(base))
    except ValueError:
        return str(target)


def _link(base: Path, target: Path) -> str:
    """The file as a page links it: a browser cuts an unquoted name at ``#`` or ``?`` and reads ``%41`` as A."""
    return quote(Path(_relative(base, target)).as_posix())


def _preview_mesh(path: Path, target_bytes: int) -> Optional[Path]:
    """A decimated copy of ``path`` for display, or None when no decimator is available."""
    try:
        import pyvista as pv
    except ImportError:
        return None
    try:
        mesh = pv.read(str(path))
        size = path.stat().st_size
        reduction = max(0.0, min(0.95, 1.0 - target_bytes / max(size, 1)))
        preview = mesh.decimate_pro(reduction) if reduction > 0 else mesh
        out = path.with_name(path.stem + "_preview.stl")
        with whole.writing(out) as part:
            preview.save(str(part), binary=True)
            cut = whole.cut_short(part, "stl")
            if cut:
                raise OSError(f"it was not written to its end ({cut})")
        return out
    except Exception as e:  # any decimation failure means "link it"; the page still loads
        print(f"maceff_agentcad warning: mesh preview not built for {path.name} (linking instead): {e}", file=sys.stderr)
        return None


def generate_html(project: "DesignProject", embed_mb: Optional[float] = None, cdn: bool = False,
                  embed_only_latest: bool = False) -> str:
    """Generate complete HTML viewer for a design project.

    Meshes of a variant are embedded inline while their total stays under
    ``embed_mb`` (the output config's ``viewer_embed_mb`` by default); past
    it, a decimated preview is embedded when PyVista is available and the
    full file is linked, else the files are linked beside the page and a
    badge says so. Either way the page loads.
    """
    base = project.project_dir
    cap = int((embed_mb if embed_mb is not None else getattr(project.config, "viewer_embed_mb", 8.0)) * 1024 * 1024)

    page = Page(project.name, cdn=cdn)
    for key, value in project.metadata.items():
        page.metadata(key, value)
    if getattr(project, "banner", None):
        page.banner(project.banner)

    for index, v in enumerate(project.variants):
        vb = page.variant(v.name)

        for key, value in v.params.items():
            # Notes are rendered separately, not as a param row
            if key == "notes":
                vb.notes(str(value))
            else:
                vb.param(key, value)

        for view_name, img_path in sorted(v.renders.items(), key=lambda r: (r[0] != "iso", r[0])):       # the one that shows the part first
            vb.render(view_name, _link(base, img_path))

        if getattr(v, "findings", None) is not None:
            vb.findings(v.findings)

        meshes = [m for m in v.meshes if m.path.exists()]
        total = sum(m.path.stat().st_size for m in meshes)
        if meshes and embed_only_latest and index > 0:
            # an artifact serves no mesh files, so older versions carry none
            vb.mesh_note("older version: mesh not included in the artifact (see the renders)")
        elif meshes and total <= cap:
            for m in meshes:
                vb.mesh(m.name, _link(base, m.path), data=m.path.read_bytes(), quantity=m.quantity)
        elif meshes:
            share = cap // max(len(meshes), 1)
            embedded = 0
            for m in meshes:
                preview = _preview_mesh(m.path, share)
                if preview is not None and preview.stat().st_size <= share:
                    vb.mesh(m.name, _link(base, m.path), data=preview.read_bytes(), quantity=m.quantity)
                    embedded += 1
                else:
                    vb.mesh(m.name, _link(base, m.path), data=None, quantity=m.quantity)
            mb = total / (1024 * 1024)
            vb.mesh_note(f"meshes total {mb:.1f} MB, over the {cap / (1024 * 1024):.0f} MB embed cap: "
                         + (f"{embedded} shown as decimated previews, " if embedded else "")
                         + "full files linked beside the page")

        code = v.source_code
        if not code and v.source_path and v.source_path.exists():
            code = v.source_path.read_text(encoding="utf-8", errors="replace")
        if code:
            name = v.source_path.name if v.source_path else f"{v.name}{project.source_extension}"
            vb.source(name, code, language=project.syntax_language)

        # Print manifest (if available on project)
        manifest = getattr(project, '_manifest', None)
        if manifest:
            from dataclasses import asdict
            vb.print_settings(asdict(manifest))

    return page.build()


_ARTIFACT_STRIP = ('<!DOCTYPE html>', '<html lang="en">', '<head>', '</head>', '<body>', '</body>', '</html>',
                   '<meta charset="UTF-8">', '<meta name="viewport" content="width=device-width, initial-scale=1.0">')
_ARTIFACT_CODE_CSS = ('<style>pre code.hljs{display:block;overflow-x:auto;padding:1em;background:#0d1117;color:#c9d1d9}'
                      '.hljs-keyword,.hljs-built_in{color:#ff7b72}.hljs-string{color:#a5d6ff}.hljs-comment{color:#8b949e}'
                      '.hljs-number{color:#79c0ff}.hljs-title,.hljs-function{color:#d2a8ff}</style>')


def write_artifact(project: "DesignProject", out_dir: Path, title: Optional[str] = None) -> Path:
    """Write the viewer as a page fragment for publishing on an artifact host that supplies the document shell.

    The artifact host supplies doctype, head and body, blocks external
    stylesheets, serves supporting files only in web media types (images,
    scripts, styles, JSON: an STL is refused), and downloads started by the
    page are inert. So: the page becomes a fragment keeping its <title> and
    <style>; the highlight stylesheet is replaced by a small inline palette;
    the latest variant's meshes are embedded inline (base64) and older
    variants carry none; renders are copied beside the fragment and
    referenced relatively; download links become plain labels; and
    ``files.json`` maps every published image to its source so the publisher
    can pass the map straight through. The vendored scripts stay inline (an
    inline script is allowed; only external hosts are restricted).
    """

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    base = project.project_dir
    files: Dict[str, str] = {}

    html = generate_html(project, embed_only_latest=True)
    for tag in _ARTIFACT_STRIP:
        html = html.replace(tag, "", 1)
    if title:
        html = re.sub(r"<title>[^<]*</title>", lambda _: f"<title>{escape(title)}</title>", html, count=1)
    html = re.sub(r'<link rel="stylesheet" href="https://cdnjs\.cloudflare\.com/ajax/libs/highlight\.js/[^"]+">',
                  _ARTIFACT_CODE_CSS, html, count=1)
    # copy the files the page references and rewrite download links to labels
    for v in project.variants:
        for view, img in v.renders.items():
            rel = _relative(base, img)
            if Path(img).exists():
                dest = out_dir / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                whole.copy(img, dest)
                files[rel] = str(img)
    html = re.sub(r'<a href="([^"]+)" download class="stl-download">([^<]*)</a>',
                  lambda m: f'<span class="stl-download" style="opacity:.6">{m[2]}: {escape(unquote(m[1]))}</span>', html)
    page = out_dir / "index.html"
    whole.write_text(page, html)
    whole.write_text(out_dir / "files.json", json.dumps(files, indent=2))
    return page


def version_pattern(extensions: Iterable[str]) -> "re.Pattern[str]":
    """Regex for ``{name}_v{N}[_view].{ext}`` over the given extensions (no dots)."""
    alternatives = "|".join(re.escape(ext.lstrip(".").lower()) for ext in sorted(set(extensions)))
    return re.compile(
        r"^(?P<name>.+)_v(?P<ver>\d+)(?P<rest>(?:_[A-Za-z0-9]+)?)\.(?P<ext>" + alternatives + r")$",
        re.IGNORECASE,
    )


def _scan_versioned_files(directory: Path, ext: str) -> Dict[int, Dict]:
    """Scan a directory for files matching ``{name}_v{N}[_view].{ext}``.

    Returns: {version_number: {"name": str, "files": {key: path}}}
    where key is "" for the base file (no _view suffix) or the view name.
    """
    ext = ext.lstrip(".").lower()
    pattern = version_pattern([ext])
    result: Dict[int, Dict] = {}
    if not directory.exists():
        return result
    for f in sorted(directory.iterdir()):
        if not f.is_file():
            continue
        m = pattern.match(f.name)
        if not m:
            continue
        n = int(m.group("ver"))
        key = m.group("rest").lstrip("_") if m.group("rest") else ""
        entry = result.setdefault(n, {"name": m.group("name"), "files": {}})
        entry["files"][key] = f
    return result


def version_rows(record: Dict) -> Dict[str, object]:
    """What a version's Parameters tab says, from its record in the session (or a tag's TAG.json): which iteration,
    when, every ``-D`` it was built with (the source shows only the defaults), and its measured size. A field that
    isn't what a session writes is left out."""
    rows: Dict[str, object] = {"iteration": record.get("number", record.get("iteration"))}
    if record.get("timestamp"):
        rows["timestamp"] = record["timestamp"]
    defines, measured = (v if isinstance(v, dict) else {} for v in (record.get("defines"), record.get("metadata")))
    rows.update({f"-D {name}": value for name, value in sorted(defines.items())})
    for row, key, said in (("size, mm", "bbox_size", lambda size: " x ".join(f"{v:.6g}" for v in size)),
                           ("volume, mm^3", "volume", lambda volume: f"{volume:.6g}")):
        try:
            if measured.get(key):
                rows[row] = said(measured[key])
        except (TypeError, ValueError):
            pass
    return rows


def _load_records(project_dir: Path) -> Dict[int, Dict]:
    """Each version's record: from the session's state, or in a tag's folder from its TAG.json."""
    state, tag = project_dir / "_work" / "session.json", project_dir / "TAG.json"
    try:
        if state.exists():
            return {int(it["number"]): it for it in json.loads(state.read_text(encoding="utf-8")).get("iterations", [])}
        if tag.exists():
            record = json.loads(tag.read_text(encoding="utf-8"))
            return {int(record["iteration"]): {**record, "notes": [record["note"]] if record.get("note") else []}}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        print(f"maceff_agentcad warning: session record unreadable (viewer built without it): {e}", file=sys.stderr)
    return {}


def of_this_session(project_dir: Path) -> Optional[Set[int]]:
    """The iterations the project's session holds, or None where no record says. ``session start --force`` begins again
    at v1 and leaves the earlier session's pictures and exports where they are: a v7 beside a record that ends at v3
    is that session's."""
    try:
        data = json.loads((Path(project_dir) / "_work" / "session.json").read_text(encoding="utf-8"))
        return {int(it["number"]) for it in data["iterations"]} or None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _load_session_banner(state_file: Path) -> Optional[str]:
    """The banner the last finalize left when the QC gate held it back, from the session state's project
    metadata; None when the last finalize was not held (or there is no state)."""
    if not state_file.exists():
        return None
    try:
        meta = json.loads(state_file.read_text(encoding="utf-8")).get("project_metadata") or {}
    except (OSError, ValueError, AttributeError):
        return None
    banner = meta.get("qc_banner")
    return banner if isinstance(banner, str) and banner else None


def _load_session_findings(state_file: Path, engine) -> Dict[int, List[Dict]]:
    """Each iteration's findings, judged now from the measurements a session state file stored,
    against the engine's current rules (what the session would say if it were loaded), then QC's of the last finalize."""
    from maceff_agentcad.qc import with_tray
    from maceff_agentcad.report import rejudge, rules_of
    by_version: Dict[int, List[Dict]] = {}
    if not state_file.exists():
        return by_version
    try:
        iterations = json.loads(state_file.read_text(encoding="utf-8")).get("iterations", [])
        for it, report in zip(iterations, rejudge(iterations, **rules_of(engine))):
            if report is not None:
                by_version[int(it["number"])] = [f.to_dict() for f in report.findings]
            kept = (it.get("metadata") or {}).get("qc_findings")
            if kept:                                                 # as the last finalize judged them: QC isn't run here
                number = int(it["number"])
                by_version[number] = with_tray(by_version.get(number), kept)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        print(f"maceff_agentcad warning: session findings unreadable (viewer built without them): {e}", file=sys.stderr)
    return by_version


def refresh(project_dir: Path) -> Optional[Path]:
    """Rebuild the page a project has, after its print manifest was changed from outside a finalize (a fit recorded in it);
    None for a project that has no page, or nothing to make one from any more."""
    if not (Path(project_dir) / "index.html").is_file():
        return None
    try:
        return regenerate_from_project_dir(project_dir)
    except RuntimeError:
        return None


def regenerate_from_project_dir(
    project_dir: Path,
    cfg: Optional["ProjectConfig"] = None,
    artifact_dir: Optional[Path] = None,
    title: Optional[str] = None,
) -> Path:
    """Scan a project directory and regenerate index.html from files on disk.

    Sources:
      - source/{name}_vN{engine extension}
      - renders/{name}_vN_{view}.png
      - exports/{name}_vN.{stl|step|...}
      - exports/{name}.print.json (optional)
      - _work/session.json (optional - sources iteration notes)

    The engine named by the project config decides which source extension is
    scanned, so a ``.py`` project is never mistaken for another engine's.

    Returns path to generated index.html.

    Raises:
        RuntimeError if no versioned files are found.
    """
    from maceff_agentcad.config import find_project, ProjectConfig
    from maceff_agentcad.engines import get_engine, all_export_formats
    from maceff_agentcad.output import DesignProject

    project_dir = Path(project_dir)
    if cfg is None:
        cfg = find_project(project_dir) or ProjectConfig()

    engine = get_engine(cfg.engine, settings=cfg.engine_settings(cfg.engine))
    source_ext = engine.file_extension
    export_formats = all_export_formats()

    source_dir = project_dir / "source"
    renders_dir = project_dir / "renders"
    exports_dir = project_dir / "exports"

    src_versions = _scan_versioned_files(source_dir, source_ext)
    render_versions = _scan_versioned_files(renders_dir, "png")
    export_versions: Dict[str, Dict[int, Dict]] = {
        fmt: _scan_versioned_files(exports_dir, fmt) for fmt in export_formats
    }

    all_versions = set(src_versions) | set(render_versions)
    for versions in export_versions.values():
        all_versions |= set(versions)
    if not all_versions:
        raise RuntimeError(
            f"No versioned files found in {project_dir}. "
            f"Expected files matching {{name}}_v{{N}}[_view].({source_ext.lstrip('.')}|png|"
            f"{'|'.join(export_formats)}) in source/, renders/, or exports/."
        )

    live = of_this_session(project_dir)
    if live and all_versions - live and all_versions & live:
        left = ", ".join(f"v{n}" for n in sorted(all_versions - live))
        print(f"maceff_agentcad viewer: {left} left out: not of the session at hand, but of one before it", file=sys.stderr)
        all_versions &= live

    records = _load_records(project_dir)
    findings_by_version = _load_session_findings(project_dir / "_work" / "session.json", engine)

    # Set up the DesignProject (sharing the same dir)
    project = DesignProject(
        project_dir.name, cfg.output,
        source_extension=source_ext, syntax_language=engine.syntax_language,
    )
    # The scanned folder is the authority for where the page goes: a tag
    # folder or a project whose config points elsewhere must not have its
    # page written into designs_dir/<folder name>.
    project._project_dir = project_dir
    project.metadata["regenerated"] = datetime.now().isoformat()
    project.metadata["engine"] = engine.name
    project.metadata["regenerated_from"] = project_dir.resolve().name     # no path: the page may be published
    project.banner = _load_session_banner(project_dir / "_work" / "session.json")     # a held QC gate stays shown

    # Add variants in REVERSE order (latest first), matching session.finalize()
    sorted_versions = sorted(all_versions, reverse=True)
    is_latest = True
    for n in sorted_versions:
        label = f"v{n}"
        if is_latest:
            label += " (latest)"
            is_latest = False
        record = records.get(n) or {"number": n}
        params = version_rows(record)
        if record.get("notes"):
            params["notes"] = "\n".join(record["notes"])

        variant = project.add_variant(label, params)
        if n in findings_by_version:
            variant.findings = findings_by_version[n]
        elif isinstance(record.get("findings"), list):              # a tag's: frozen with it
            variant.findings = record["findings"]

        # Source
        if n in src_versions and "" in src_versions[n]["files"]:
            src_path = src_versions[n]["files"][""]
            variant.source_path = src_path
            variant.source_code = src_path.read_text(encoding="utf-8", errors="replace")

        # Renders
        if n in render_versions and record.get("image_paths", True):      # none: it made no picture, so these are another's
            for view, path in render_versions[n]["files"].items():
                view_key = view or "default"
                variant.renders[view_key] = path

        # Mesh for the 3D view (STL is the only format the viewer can show)
        stl_versions = export_versions.get("stl", {})
        if n in stl_versions and "" in stl_versions[n]["files"] and record.get("image_paths", True):
            variant.stl_path = stl_versions[n]["files"][""]

    # Load print manifest if present
    if exports_dir.exists():
        manifest_files = sorted(exports_dir.glob("*.print.json"))
        if manifest_files and not project.banner:          # held: no manifest was written, and one there is an older version's
            from maceff_agentcad.manifest import PrintManifest
            try:
                manifest = PrintManifest.load(manifest_files[0])
                begun = min((str(it["timestamp"]) for it in records.values() if it.get("timestamp")), default="")
                if not (begun and manifest.created and str(manifest.created) < begun):      # else an earlier session's
                    project._manifest = manifest
            except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as e:
                print(
                    f"maceff_agentcad warning: print manifest unreadable (viewer built without it): {e}",
                    file=sys.stderr,
                )

    # An assembly that declares parts shows their latest meshes with toggles
    if project.variants and cfg.parts:
        parts = []
        for folder, part_cfg in cfg.part_projects():
            exports = {n: found["files"][""] for n, found in _scan_versioned_files(folder / "exports", "stl").items()
                       if "" in found["files"]}
            now = set(exports) & (of_this_session(folder) or set(exports))
            if now:
                parts.append((folder.name, exports[max(now)], part_cfg.quantity))
        if parts:
            project.variants[0].meshes = []
            for name, path, quantity in parts:
                project.variants[0].add_mesh(name, path, quantity=quantity)

    if artifact_dir is not None:
        return write_artifact(project, artifact_dir, title=title)
    return project.generate_viewer()
