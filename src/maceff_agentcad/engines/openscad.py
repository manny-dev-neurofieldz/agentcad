"""OpenSCAD engine backend.

Wraps the OpenSCAD CLI for rendering .scad files to PNG and exporting
meshes. Supports BOSL2, the Manifold backend, and native EGL headless
rendering.

A program declares its features for QC with ``echo("MACEFF_AGENTCAD_QC", "feature", ...)`` statements
(``maceff_agentcad.scadecho`` has the spelling). OpenSCAD runs once per rendered view and once for an
export, and each run prints the echoes on standard error; the engine reads the distinct
declaration lines of all of them and reports the records as ``metadata["qc_annotations"]``. A
declaration it cannot read or the validator refuses fails that render or export, as an invalid
annotation call fails a Python build. Other ECHO lines are ignored.
"""

import functools
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from maceff_agentcad import carried, lifeline, scadecho, whole
from maceff_agentcad.camera import CameraPreset, MULTI_VIEW_DEFAULT
from maceff_agentcad.engine import (
    CADEngine, Defines, RenderResult, ExportResult, ValidationResult,
)

# Default BOSL2 library path (container convention)
_DEFAULT_OPENSCADPATH = "/opt/openscad-libraries"

# maceff-agentcad format name -> OpenSCAD --export-format value
_EXPORT_FORMAT_FLAGS: Dict[str, str] = {
    "stl": "binstl",
    "3mf": "3mf",
    "off": "off",
    "amf": "amf",
}

_DEFAULTS: Dict[str, Any] = {
    "fa": 1.0,
    "fs": 0.5,
    "backend": "Manifold",
    "colorscheme": "Cornfield",
    "library_path": _DEFAULT_OPENSCADPATH,
    "binary": None,
}


@functools.lru_cache(maxsize=None)
def _backend_flag_supported(binary: str) -> bool:
    """Whether the installed OpenSCAD lists ``--backend`` in its help.

    Older releases (e.g. 2024.03) lack the flag and dump usage instead of
    rendering. Probed once per binary path; failures to probe are reported
    and treated as "unsupported" so the flag is dropped rather than guessed.
    """
    try:
        proc = subprocess.run([binary, "--help"], capture_output=True, encoding="utf-8", errors="replace", timeout=10)
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"maceff_agentcad warning: OpenSCAD --help probe failed (dropping --backend): {e}", file=sys.stderr)
        return False
    return "--backend" in (proc.stdout + proc.stderr)


#: How OpenSCAD says that a file the model needs isn't there. It goes on without the file, so it says so as a warning.
_NO_FILE = re.compile(r"WARNING: (?:Can't (?:find|open) (?:include file|library|import file) |The file '.*' couldn't be opened)")

_SCAD_NOISE = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"', re.S)
_SCAD_ASSIGN = re.compile(r"(?:^|;)\s*([A-Za-z_$][A-Za-z0-9_$]*)\s*=(?!=)")


def top_level_assignments(text: str) -> Optional[frozenset]:
    """Names assigned at depth 0 of braces, brackets and parentheses in OpenSCAD source; None when the source
    includes or uses another file (its variables are not in this text)."""
    text = _SCAD_NOISE.sub(" ", text)
    if re.search(r"^\s*(include|use)\s*<", text, re.M):
        return None
    depth, top = 0, []
    for ch in text:
        if ch in "{[(":
            depth += 1
            top.append(" ")
        elif ch in "}])":
            depth = max(0, depth - 1)
            top.append(";")
        else:
            top.append(ch if depth == 0 else " ")
    return frozenset(_SCAD_ASSIGN.findall("".join(top)))


def _shows_nothing(image: Path) -> bool:
    """Whether every row of a PNG is of one colour from side to side: a bare background, also one that shades from top to
    bottom. OpenSCAD draws an empty part so, and says nothing of it. False for a picture of a kind it doesn't write."""
    data, at, packed, head = image.read_bytes(), 8, b"", b""
    while at + 8 <= len(data):
        size, kind = int.from_bytes(data[at:at + 4], "big"), data[at + 4:at + 8]
        head, packed = (data[at + 8:at + 8 + size] if kind == b"IHDR" else head), packed + (data[at + 8:at + 8 + size] if kind == b"IDAT" else b"")
        at += size + 12
    if len(head) != 13 or head[8] != 8 or head[9] not in (2, 6) or head[12]:
        return False                                     # eight bits a channel, in colour, not interlaced
    wide, deep = int.from_bytes(head[:4], "big"), 3 if head[9] == 2 else 4
    try:
        rows = zlib.decompress(packed)
    except zlib.error:
        return False
    # whichever way a row of one colour is stored, what follows its first pixel is one pixel over and over
    return all(rows[k + 1 + deep:k + 1 + deep * wide] == rows[k + 1 + deep:k + 1 + 2 * deep] * (wide - 1)
               for k in range(0, len(rows), 1 + deep * wide))


class OpenSCADEngine(CADEngine):
    """OpenSCAD rendering engine with BOSL2 and Manifold support.

    ``[engine.openscad] binary`` (or ``MACEFF_AGENTCAD_OPENSCAD``) names the executable when PATH would
    find the wrong one; without it the engine takes the first ``openscad`` on PATH. ``maceff-agentcad
    info`` reports the engine as unavailable when the chosen binary will not run, so a broken
    install reads as absent rather than failing mid-render."""

    known_settings = ("fa", "fs", "backend", "colorscheme", "library_path", "binary")
    FILE_EXTENSION = ".scad"
    EXPORT_FORMATS = tuple(_EXPORT_FORMAT_FLAGS)

    def __init__(self, settings=None, **overrides):
        """Initialize from a settings table (dict or OpenSCADConfig) plus overrides."""
        super().__init__(settings, **overrides)
        # Which OpenSCAD: the project's setting, then MACEFF_AGENTCAD_OPENSCAD, then PATH. A machine can
        # carry two installs and the one PATH finds first can be the broken one (a build whose Qt or
        # allocator libraries went missing shadows a working older binary), so the choice is
        # configurable rather than discovered only.
        self._binary = str(
            self.setting("binary", _DEFAULTS["binary"])
            or os.environ.get("MACEFF_AGENTCAD_OPENSCAD")
            or shutil.which("openscad")
            or "openscad"
        )
        self._library_path = os.environ.get(
            "OPENSCADPATH", self.setting("library_path", _DEFAULTS["library_path"])
        )
        backend = self.setting("backend", _DEFAULTS["backend"])
        self._backend = backend if backend and _backend_flag_supported(self._binary) else ""
        self._color_scheme = self.setting("colorscheme", _DEFAULTS["colorscheme"])
        self._fa = self.setting("fa", _DEFAULTS["fa"])
        self._fs = self.setting("fs", _DEFAULTS["fs"])

    @property
    def name(self) -> str:
        return "OpenSCAD"

    @property
    def syntax_language(self) -> str:
        return "openscad"

    def parameters(self, source_path: Path) -> Optional[frozenset]:
        """The variables the file assigns at top level (outside every module, function and block), which is
        what OpenSCAD's ``-D`` overrides; None when the file includes or uses another, whose variables count too."""
        return top_level_assignments(Path(source_path).read_text(errors="replace", encoding="utf-8"))

    def available(self) -> bool:
        try:
            result = subprocess.run(
                [self._binary, "--version"],
                capture_output=True, encoding="utf-8", errors="replace", timeout=10,
            )
            return result.returncode == 0 or "OpenSCAD version" in result.stderr
        except (OSError, subprocess.TimeoutExpired):
            return False

    def version(self) -> Optional[str]:
        try:
            result = subprocess.run(
                [self._binary, "--version"],
                capture_output=True, encoding="utf-8", errors="replace", timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        # Version may be on stdout or stderr
        output = result.stdout.strip() or result.stderr.strip()
        match = re.search(r"OpenSCAD version (\S+)", output)
        return match.group(1) if match else (output or None)

    # --- command construction (public so tests can assert on argv) ---------

    def _common_args(self, defines: Defines) -> List[str]:
        args: List[str] = []
        if self._backend:
            args += ["--backend", self._backend]
        args += ["--render", "-D", f"$fa={self._fa}", "-D", f"$fs={self._fs}"]
        for k, v in (defines or {}).items():
            args += ["-D", f"{k}={v}"]
        return args

    def render_args(
        self,
        source_path: Path,
        out_file: Path,
        preset: CameraPreset,
        image_size: int = 1024,
        defines: Defines = None,
    ) -> List[str]:
        """Argument list (without the binary) for rendering one view."""
        args = self._common_args(defines)
        args += [
            "-o", str(out_file),
            f"--camera={preset.camera_string}",
            f"--imgsize={image_size},{image_size}",
            "--viewall", "--autocenter",
            f"--colorscheme={self._color_scheme}",
        ]
        if preset.orthographic:
            args.append("--projection=ortho")
        args.append(str(source_path))
        return args

    def export_args(
        self,
        source_path: Path,
        output_path: Path,
        fmt: str = "stl",
        defines: Defines = None,
    ) -> List[str]:
        """Argument list (without the binary) for exporting one file."""
        args = self._common_args(defines)
        args += ["--export-format", _EXPORT_FORMAT_FLAGS[fmt], "-o", str(output_path), str(source_path)]
        return args

    def _build_env(self, source_path: Optional[Path] = None) -> dict:
        """Environment with OPENSCADPATH set, the files carried with a session's copy of a source first in it."""
        env = os.environ.copy()
        folders = [self._library_path] if self._library_path else []
        if source_path is not None and carried.folder_of(source_path).is_dir():
            folders.insert(0, str(carried.folder_of(source_path)))
        if folders:
            env["OPENSCADPATH"] = os.pathsep.join(folders)
        return env

    def _run(self, args: List[str], timeout: int = 120, source_path: Optional[Path] = None) -> subprocess.CompletedProcess:
        """Run OpenSCAD with configured environment."""
        return lifeline.run([self._binary] + args, timeout=timeout, env=self._build_env(source_path))

    @staticmethod
    def _classify_stderr(stderr: str, errors: List[str], warnings: List[str]) -> None:
        """Sort OpenSCAD's stderr lines into errors and warnings, each line once: every view says it again. A file it
        can't find is an error: the model is built without it."""
        def add(lines: List[str], line: str) -> None:
            if line not in lines:
                lines.append(line)

        for line in (stderr or "").splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            # Informational lines; a QC declaration is read by scadecho, and its text (a reason that
            # says "WARNING") is not a diagnostic
            if "NoError" in stripped or stripped.startswith("Facets:") or scadecho.is_declaration(stripped):
                continue
            if stripped.startswith("ERROR"):
                # Shader errors are a headless-GL artefact, not a model error
                add(warnings if "shader" in stripped.lower() else errors, stripped)
            elif _NO_FILE.match(stripped):
                add(errors, stripped)
            elif "WARNING" in stripped:
                add(warnings, stripped)

    @staticmethod
    def _declared(runs: List[str], source_path: Path, metadata: Dict[str, Any], errors: List[str],
                  warnings: List[str]) -> None:
        """Read the QC declarations in the standard error of OpenSCAD's runs of ``source_path`` into
        ``metadata["qc_annotations"]``, each distinct line once. A line that cannot be read, or that the
        validator refuses, is an error of this render or export. The records name the file alone: an
        echo carries no line. Declarations under the old marker are not read, and one warning says so."""
        old = scadecho.old_marker_lines(*runs)
        if old:
            warnings.append(f'{source_path.name}: {len(old)} QC declaration(s) use the old marker '
                            f'"{scadecho.OLD_MARKER}" and are not read; rename it to "{scadecho.MARKER}"')
        try:
            records = scadecho.read(runs, source_path)
        except scadecho.EchoError as e:
            errors.append(f"{source_path.name}: QC declaration refused: {e}")
            return
        if records:
            metadata["qc_annotations"] = records

    # --- contract -----------------------------------------------------------

    def render(
        self,
        source_path: Path,
        output_dir: Path,
        views: Optional[List[str]] = None,
        image_size: int = 1024,
        defines: Defines = None,
    ) -> RenderResult:
        source_path = Path(source_path)
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)

        if views is None:
            views = MULTI_VIEW_DEFAULT

        images: Dict[str, Path] = {}
        errors: List[str] = []
        warnings: List[str] = []
        metadata: Dict[str, Any] = {}
        runs: List[str] = []            # each view is a process, and each prints the declarations again
        failed: Dict[int, List[str]] = {}            # exit status -> the views it was the end of
        t0 = time.monotonic()

        for view_name in views:
            preset = self.get_preset(view_name)
            out_file = output_dir / f"{source_path.stem}_{view_name}.png"
            args = self.render_args(source_path, out_file, preset, image_size, defines)

            try:
                result = self._run(args, source_path=source_path)
            except subprocess.TimeoutExpired:
                errors.append(f"{view_name}: render timed out")
                continue

            self._classify_stderr(result.stderr, errors, warnings)
            runs.append(result.stderr)
            match = re.search(r"Facets:\s+(\d+)", result.stderr or "")
            if match:
                metadata["facet_count"] = int(match.group(1))

            if out_file.exists() and out_file.stat().st_size > 0:
                images[view_name] = out_file
            elif result.returncode != 0:
                failed.setdefault(result.returncode, []).append(view_name)

        if images and not errors and all(_shows_nothing(image) for image in images.values()):
            errors.append("the part is empty: there is nothing to see in any view. A cut took everything away, or nothing is drawn")
        for status, which in failed.items():
            errors.append(f"{', '.join(which)}: render failed (exit {status})")
        self._declared(runs, source_path, metadata, errors, warnings)
        return RenderResult(
            images=images,
            success=len(images) > 0 and len(errors) == 0,
            errors=errors,
            warnings=warnings,
            render_time_ms=(time.monotonic() - t0) * 1000,
            metadata=metadata,
        )

    def export(
        self,
        source_path: Path,
        output_path: Path,
        fmt: str = "stl",
        defines: Defines = None,
    ) -> ExportResult:
        fmt = fmt.lower()
        if fmt not in self.supported_export_formats:
            return self._unsupported_format(fmt)

        source_path = Path(source_path)
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        return whole.export(output_path, fmt, lambda place: self._export_to(place, source_path, fmt, defines))

    def _export_to(self, output_path: Path, source_path: Path, fmt: str, defines: Defines) -> ExportResult:
        """The export itself, to a place beside the one asked for."""
        t0 = time.monotonic()
        try:
            result = self._run(self.export_args(source_path, output_path, fmt, defines), timeout=300, source_path=source_path)
        except subprocess.TimeoutExpired:
            return ExportResult(format=fmt, success=False, errors=[f"{fmt} export timed out"])

        elapsed_ms = (time.monotonic() - t0) * 1000
        if result.returncode != 0:
            return ExportResult(
                format=fmt,
                success=False,
                errors=[result.stderr.strip() or f"OpenSCAD exited {result.returncode}"],
                render_time_ms=elapsed_ms,
            )

        facets = 0
        match = re.search(r"Facets:\s+(\d+)", result.stderr or "")
        if match:
            facets = int(match.group(1))
        errors: List[str] = []
        warnings: List[str] = []
        self._classify_stderr(result.stderr, errors, warnings)

        produced = output_path.exists() and output_path.stat().st_size > 0
        if not produced:
            errors.append(f"OpenSCAD produced no {fmt} file")
        metadata: Dict[str, Any] = {"facet_count": facets} if facets else {}
        self._declared([result.stderr], source_path, metadata, errors, warnings)
        if produced and fmt == "stl":
            # OpenSCAD exposes no geometry through its CLI; the mesh it wrote
            # carries the bounding box, the volume and the body count.
            from maceff_agentcad.meshmeasure import measure_stl
            metadata.update(measure_stl(output_path))
            metadata["expected_solids"] = int(self.setting("expected_solids"))
        return ExportResult(
            output_path=output_path if produced else None,
            format=fmt,
            success=produced and not errors,
            errors=errors,
            warnings=warnings,
            facet_count=facets,
            render_time_ms=elapsed_ms,
            metadata=metadata,
        )

    def validate_syntax(self, code: str) -> ValidationResult:
        errors: List[str] = []
        warnings: List[str] = []

        with tempfile.NamedTemporaryFile(
            mode="w", suffix=self.file_extension, delete=False, encoding="utf-8"
        ) as f:
            f.write(code)
            tmp_path = f.name

        try:
            # Export the CSG tree to the null device: parses and evaluates the
            # source without rendering. The explicit format is required because
            # the null device has no suffix for OpenSCAD to infer one from.
            args = ["--backend", self._backend] if self._backend else []
            args += ["--export-format", "csg", "-o", os.devnull, tmp_path]
            result = self._run(args, timeout=30)
            self._classify_stderr(result.stderr, errors, warnings)
            if result.returncode != 0 and not errors:
                tail = (result.stderr or "").strip().splitlines()
                errors.append(tail[-1] if tail else f"OpenSCAD exited {result.returncode}")
        except subprocess.TimeoutExpired:
            errors.append("Syntax check timed out")
        finally:
            os.unlink(tmp_path)

        return ValidationResult(
            valid=len(errors) == 0,
            errors=errors,
            warnings=warnings,
        )
