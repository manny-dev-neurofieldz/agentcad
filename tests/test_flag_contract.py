"""Every flag of a command that reads more than one kind of input does something on each kind it reads.

A flag that does nothing on some kind of input, and says nothing, passes every test written for the input it
was made for. ``probe section --arcs`` printed no arcs for an STL and exited 0; ``gcode check`` read a
``[slice.prusaslicer]`` table as one setting and never compared ``[print]``. Both had tests, for the inputs
their authors had in mind.

So each command that reads more than one kind of input is listed here with those kinds, and every flag with
what it does on each of them:

* CHANGES: the run's result (exit status, stdout, the files it writes) differs from the same run without the
  flag; a cell may also name a text the run must print (``shows``) or the exit status it must end with;
* REFUSES: the run exits non-zero with a message on stderr that names the flag;
* SAYS: the run's result is what it is without the flag, and stderr names the flag (ignored, and why);
* Same(why): the run's result is what it is without the flag, for the reason the cell gives.

A cell may run its flag together with others (``needs``); it is then compared with the run of those others
alone. Every run gets a fresh copy of the fixtures, and the run without the flag is made twice: a result that
differs between two identical runs could pass for an effect, so it fails instead. A run that writes into the
fixtures themselves would change the input of those after it, so it fails too.

Two walls keep the table whole. Every flag of a listed command has a cell (a new flag fails here until its
cell says what it does), and every command is either listed or exempt with a reason; the exempt list may only
shrink.
"""

import argparse
import contextlib
import hashlib
import inspect
import io
import json
import os
import re
import shutil
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Tuple
from unittest import mock

import pytest

from maceff_agentcad import cli
from maceff_agentcad.bundle import leaves
from maceff_agentcad.engines import get_engine, list_engines
from tests import gcode_fixtures as gf
from tests import targetfixtures as tf

B3D = "build123d" in list_engines() and get_engine("build123d").available()
ENGINE_UP = {name: name in list_engines() and get_engine(name).available() for name in ("build123d", "openscad", "voxelcad")}

CHANGES, REFUSES, SAYS = "changes", "refuses", "says"


def _voxelcad_has_exact():
    if not ENGINE_UP["voxelcad"]:
        return False
    from voxelcad.voxel_model import VoxelModel
    return "exact" in inspect.signature(VoxelModel.render_surface_mesh).parameters


EXACT_FACES = {"build123d": REFUSES, "openscad": REFUSES, "voxelcad": CHANGES if _voxelcad_has_exact() else SAYS}


@dataclass(frozen=True)
class Same:
    why: str


@dataclass(frozen=True)
class Cell:
    """A flag on a command: ``argv`` adds it with its value; ``needs`` is carried by both runs; ``outcome``
    holds for every kind, or is a {kind: outcome} map; ``shows`` is a text the flagged run must print and
    ``exit`` the status it must end with (default: the status of the run without the flag)."""
    flag: str
    argv: Tuple[str, ...]
    outcome: object
    needs: Tuple[str, ...] = ()
    shows: Optional[str] = None
    exit: Optional[int] = None

    def on(self, kind):
        return self.outcome[kind] if isinstance(self.outcome, dict) else self.outcome


@dataclass(frozen=True)
class Command:
    path: Tuple[str, ...]
    kinds: Dict[str, Tuple[str, ...]]               # kind -> the input words, paths under {D}
    cells: Tuple[Cell, ...]
    base: Tuple[str, ...] = ()                      # words every run carries after the inputs
    refused: Tuple[Tuple[str, Tuple[str, ...], str], ...] = ()   # (kind, inputs, a word the refusal names)
    geometry: bool = False                          # needs the build123d backend
    engine_kinds: bool = False                      # each kind is an engine's project; skipped where it is not up

    @property
    def name(self):
        return " ".join(self.path)


# --- fixtures: every kind of input, written once per session and copied for every run ---------------------

BLOCK = (
    "from math import cos, pi, sin\n"
    "from build123d import *\n"
    "\n"
    "def build(bore=10.0, length=40.0):\n"
    "    part = Box(length, 30, 20) - Pos(5, 0, 0) * Cylinder(bore / 2, 30)\n"
    "    part = fillet(part.edges().group_by(Axis.Z)[-1].filter_by(GeomType.LINE), radius=2)\n"
    "    with BuildSketch(Plane.XY.offset(10)) as pocket:\n"
    "        with BuildLine():\n"
    "            Line((-14, -3), (-6, -3))\n"
    "            ThreePointArc((-6, -3), (-3, 0), (-6, 3))\n"
    "            Line((-6, 3), (-14, 2.2))\n"
    "            Line((-14, 2.2), (-14, -3))\n"
    "        make_face()\n"
    "    part -= extrude(pocket.sketch, amount=-3)\n"
    "    ring = [((3.02, 3.0)[i % 2] * cos(pi * i / 12), (3.02, 3.0)[i % 2] * sin(pi * i / 12)) for i in range(24)]\n"
    "    return part - Pos(-12, 9, 0) * extrude(Polygon(*ring, align=None), amount=15, both=True)\n"
)
"""A 40 x 30 x 20 block (z -10..10) with a through bore of `bore` at x 5, its top edges rounded; a pocket 3 mm
deep at the top whose outline joins an arc of r 3 to a line 0.015 mm off tangent; and a through hole at
(-12, 9) whose 24 straight sides alternate between radii 3.02 and 3.0. z=mid cuts three loops (outer, bore,
the polygon, whose vertices fit one arc only at a tolerance over 0.01 mm); z=8.5 cuts the pocket, whose joint
is judged not tangent at the default tolerance."""

FILLETS = (
    "from build123d import *\n"
    "\n"
    "def build(r=1.0):\n"
    "    part = Box(20, 20, 10)\n"
    "    part = fillet(part.edges().filter_by(Axis.Z), radius=r)\n"
    "    part = chamfer(part.edges().group_by(Axis.Z)[-1], length=0.5)\n"
    "    part = fillet(part.edges().group_by(Axis.Z)[0], radius=0.5)\n"
    "    return part\n"
)

PLATE = (
    "from build123d import *\n"
    "\n"
    "def build(hole=2.0):\n"
    "    part = Box(40, 20, 6)\n"
    "    corner = part.edges().filter_by(Axis.Z).filter_by(lambda e: e.center().X > 19 and e.center().Y > 9)\n"
    "    return fillet(corner, 4) - Pos(10, 5, 0) * Cylinder(hole, 10)\n"
)
"""The solid the synthetic design dump's first sketch describes (tests/test_probe_recover.py)."""

SLOT = ("from build123d import *\n\ndef build(width=6.2):\n"
        "    return Box(20, 20, 10) - Pos(0, 0, 2.5) * Box(width, 30, 5)\n")
KEY = "from build123d import *\n\ndef build(width=6.0):\n    return Box(10, width, 4)\n"
MATES_SLOT = ('[mates.key_in_slot]\ncounterpart = "key"\n'
              'nominal_mm = {nominal}\nwindow = [-3.6, -4, 0.5, 3.6, 4, 3.5]\n'
              '[mates.key_in_slot.axis]\npoint = [0, 0, 0]\ndirection = [0, 0, 1]\n'
              '[mates.key_in_slot.key_line]\npoint = [0, 0, 0]\ndirection = [1, 0, 0]\n'
              '[mates.key_in_slot.rim_plane]\npoint = [0, 0, 0]\nnormal = [0, 0, 1]\n')
MATES_KEY = ('[mates.key_in_slot]\ncounterpart = "slot"\n'
             '[mates.key_in_slot.axis]\npoint = [0, 0, 0]\ndirection = [0, 0, 1]\n'
             '[mates.key_in_slot.key_line]\npoint = [0, 0, 0]\ndirection = [0, 1, 0]\n'
             '[mates.key_in_slot.rim_plane]\npoint = [0, 0, -2]\nnormal = [0, 0, -1]\n')
MATES_KEY_AWAY = MATES_KEY.replace("point = [0, 0, -2]", "point = [0, 0, -1]")


FLEX = (
    '[section]\nplane = "XY"\ngrid = 1.0\nthickness = 20\n'
    '[[held]]\nbox = [-21, -16, -15, 16]\n'
    '[[load]]\nname = "push"\nat = {{box = [15, -16, 21, 16]}}\nforce = [0, {force}]\n'
    '[[load]]\nname = "pull"\nat = {{box = [15, -16, 21, 16]}}\nforce = [10, 0]\n'
    '[[material]]\nname = "PLA"\nE = 3500\nyield = 60\n'
    '[[case]]\nname = "push"\nloads = ["push"]\n'
    '[[case]]\nname = "pull"\nloads = ["pull"]\n')
"""A flex spec for the block's mid-plane: its left end held, its right end pushed or pulled."""


def _write_geometry(root: Path):
    from build123d import export_step, export_stl
    from maceff_agentcad import probe

    def program(rel, text, step=True, stl=False):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        shape = probe.load_shape(path) if (step or stl) else None
        if step:
            export_step(shape, str(path.with_suffix(".step")))
        if stl:
            export_stl(shape, str(path.with_suffix(".stl")), tolerance=0.01, angular_tolerance=0.2)

    program("block.py", BLOCK, stl=True)
    (root / "block.flex.toml").write_text(FLEX.format(force=-10))
    (root / "block2.flex.toml").write_text(FLEX.format(force=-40))
    program("fillets.py", FILLETS, step=True)
    program("plate.py", PLATE)
    program("slot/source/slot.py", SLOT, stl=True)
    program("key/source/key.py", KEY, stl=True)
    data = (root / "block.stl").read_bytes()               # a block with one facet dropped: an open mesh
    count = struct.unpack_from("<I", data, 80)[0]
    (root / "open.stl").write_bytes(data[:80] + struct.pack("<I", count - 1) + data[84:84 + 50 * (count - 1)])
    (root / "slot" / "maceff-agentcad.toml").write_text(MATES_SLOT.format(nominal=0.1))
    (root / "key" / "part.toml").write_text(MATES_KEY)
    (root / "alt_slot").mkdir()
    (root / "alt_slot" / "maceff-agentcad.toml").write_text(MATES_SLOT.format(nominal=0.5))
    (root / "alt_key").mkdir()
    (root / "alt_key" / "part.toml").write_text(MATES_KEY_AWAY)
    from maceff_agentcad.manifest import PrintManifest
    (root / "slot" / "exports").mkdir()
    PrintManifest(part_name="slot", project_name="slot").save(root / "slot" / "exports" / "slot.print.json")
    shutil.copy(Path(__file__).parent / "data" / "design_dump_synthetic.json", root / "dump.json")


def _crc_broken(data: bytes) -> bytes:
    """The .bgcode with the last byte of its last block's CRC flipped."""
    return data[:-1] + bytes([data[-1] ^ 0xFF])


SETTINGS_MANY_A = {f"zz_setting_{i:02d}": "1" for i in range(30)}
SETTINGS_MANY_B = {f"zz_setting_{i:02d}": "2" for i in range(30)}


def _write_sliced(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    (root / "a.gcode").write_text(gf.BODY_A + gf.trailer(gf.TIME_A, gf.FILAMENT_A, dict(gf.CONFIG_A, **SETTINGS_MANY_A),
                                                         gf.GRAMS_A, 1.0))
    (root / "b.gcode").write_text(gf.BODY_B + gf.trailer(gf.TIME_B, gf.FILAMENT_B, dict(gf.CONFIG_B, **SETTINGS_MANY_B),
                                                         gf.GRAMS_B, 0.9))
    a_bg = gf.bgcode_bytes(gf.BODY_A, dict(gf.CONFIG_A, **SETTINGS_MANY_A), gf.TIME_A, gf.FILAMENT_A, gf.GRAMS_A)
    (root / "a.bgcode").write_bytes(a_bg)
    (root / "b.bgcode").write_bytes(gf.bgcode_bytes(gf.BODY_B, dict(gf.CONFIG_B, **SETTINGS_MANY_B), gf.TIME_B,
                                                    gf.FILAMENT_B, gf.GRAMS_B))
    (root / "a_badcrc.bgcode").write_bytes(_crc_broken(a_bg))
    # intent in each shape a reader meets: a project's flat [slice], a job's [print], a job's [slice.<target>]
    (root / "proj").mkdir()
    (root / "proj" / "maceff-agentcad.toml").write_text('[project]\nname = "proj"\n\n[slice]\nlayer_height = 0.2\n')
    (root / "job_print.toml").write_text('[print]\nlayer_height = 0.2\n')
    (root / "job_native.toml").write_text('[slice.prusaslicer]\nfill_density = "15%"\n')
    # a placement naming slice A's peg, its STL kept apart from the sidecar so --stl-root has work to do
    (root / "stls").mkdir()
    _write_box_stl(root / "stls" / "peg.stl", (0, 0, 0), (60, 60, 2))
    (root / "plate.placement.json").write_text(
        '{"schema": "maceff_agentcad.placement/1", "objects": [{"name": "peg.stl", "stl": "peg.stl", '
        '"instances": [{"label": "peg.stl", "bed_offset": [0, 0, 0]}]}]}')


def _write_box_stl(path: Path, lo, hi):
    (x0, y0, z0), (x1, y1, z1) = lo, hi
    v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7),
             (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    with open(path, "wb") as fh:
        fh.write(b"\0" * 80 + struct.pack("<I", len(faces)))
        for f in faces:
            fh.write(struct.pack("<12fH", 0, 0, 0, *[c for i in f for c in v[i]], 0))


QC_TUBE = (
    "try:\n"
    "    from maceff_agentcad.annotate import feature\n"
    "except ImportError:\n"
    "    def feature(*args, **kwargs):\n"
    "        pass\n"
    "from build123d import Align, Cylinder\n"
    "\n"
    "def build(wall=0.4, r=5.0, h=10.0, unused=1.0):\n"
    "    low = (Align.CENTER, Align.CENTER, Align.MIN)\n"
    "    part = Cylinder(r, h, align=low) - Cylinder(r - wall, h + 2, align=low)\n"
    "    feature(\"tube wall\", box=(-r - 1, -r - 1, -1, r + 1, r + 1, h + 1), kind=\"wall\",\n"
    "            knobs=(\"wall=0.1\", \"unused=0.5\", \"h=2\"))\n"
    "    return part\n"
)
"""A tube whose 0.4 mm wall is under the MK4's limit, claimed by a feature that names three knobs: one moves the
wall, two do not."""

QC_PROJECTS = {   # kind (an engine) -> project name, source file, its text, extra config
    "build123d": ("tube", "tube.py", lambda: QC_TUBE, ""),
    "openscad": ("plate", "plate.scad", lambda: (Path(__file__).parent / "data" / "qc_pin_hole.scad").read_text(), ""),
    "voxelcad": ("lattice", "lattice.py", lambda: (Path(__file__).parent / "data" / "qc_gyroid.py").read_text(),
                 "[engine.voxelcad]\nvoxel_size = 0.1\nmc_stride = 2\n"),
}


def _write_qc_projects(root: Path):
    """One project per engine, under qc/, each with a session that has iterated once. base_dir is relative to the
    config file, so a copy of the folder is a project of its own."""
    for kind, (name, filename, text, extra) in QC_PROJECTS.items():
        if not ENGINE_UP[kind]:
            continue
        proj, source = root / "qc" / name, root / "qc" / "src" / filename
        proj.mkdir(parents=True)
        source.parent.mkdir(exist_ok=True)
        source.write_text(text())
        (proj / "maceff-agentcad.toml").write_text(
            f'[project]\nname = "{name}"\nengine = "{kind}"\n{extra}'
            '[output]\nbase_dir = ".."\nsub_dir = "."\nimage_size = 64\ndefault_views = ["iso"]\n'
            '[qc]\nprinter = "mk4"\n')
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            for words in (["session", "start", str(proj)], ["session", "iterate", str(proj), str(source)]):
                try:
                    cli.main(words)
                except SystemExit as e:
                    assert e.code in (0, None), f"maceff_agentcad {' '.join(words)} failed while writing the fixtures"


RENDER_SOURCES = {   # kind (an engine) -> its source, sharing a parameter `size` so one -D cell means one thing
    "build123d": ("box.py", "from build123d import Box\n\ndef build(size=6.0):\n    return Box(size, 4, 2)\n", ""),
    "openscad": ("box.scad", "size = 6;\ncube([size, 4, 2]);\n", ""),
    "voxelcad": ("box.py", "from voxelcad import Cube\n\ndef build(size=6.0):\n    return Cube(size)\n",
                 "[engine.voxelcad]\nvoxel_size = 0.25\nmc_stride = 1\n"),
}


def _write_render_projects(root: Path):
    """One folder per engine under rx/, its source beside an maceff-agentcad.toml that names the engine, so render and
    export find the engine, the view and the image size from the project."""
    for kind, (filename, text, extra) in RENDER_SOURCES.items():
        folder = root / "rx" / kind
        folder.mkdir(parents=True)
        (folder / filename).write_text(text)
        (folder / "maceff-agentcad.toml").write_text(
            f'[project]\nname = "{kind}"\nengine = "{kind}"\n{extra}'
            '[output]\nimage_size = 64\ndefault_views = ["iso"]\n')


def _write_session_projects(root: Path):
    """Per engine, a project with no session yet (sx/<engine>) and one started and iterated once (sy/<engine>),
    each with its source in src/ beside the project folders; base_dir is relative, so a copy is its own project."""
    for kind, (filename, text, extra) in RENDER_SOURCES.items():
        if not ENGINE_UP[kind]:
            continue
        for group in ("sx", "sy"):
            proj, source = root / group / kind, root / group / "src" / kind / filename
            proj.mkdir(parents=True)
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_text(text)
            (proj / "maceff-agentcad.toml").write_text(
                f'[project]\nname = "{kind}"\nengine = "{kind}"\n{extra}'
                '[output]\nbase_dir = ".."\nsub_dir = "."\nimage_size = 64\ndefault_views = ["iso"]\n')
            if group == "sy":
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    for words in (["session", "start", str(proj)], ["session", "iterate", str(proj), str(source)]):
                        try:
                            cli.main(words)
                        except SystemExit as e:
                            assert e.code in (0, None), f"maceff_agentcad {' '.join(words)} failed while writing the fixtures"


STAGE_BOX = "from build123d import *\n\ndef build():\n    return Box(20, 10, 5)\n"


def _write_stage_project(root: Path):
    """A finalized one-part project (st/box), two complete PrusaSlicer base configurations that differ in their
    layer height, and a stand-in slicer (st/slicer/prusa-slicer) that copies a G-code carrying the base's settings
    to its --output. The runner names the stand-in for every run, so a machine with PrusaSlicer installed and one
    without judge --slice alike."""
    st = root / "st"
    proj, source = st / "box", st / "src" / "box.py"
    proj.mkdir(parents=True)
    source.parent.mkdir(parents=True)
    source.write_text(STAGE_BOX)
    (proj / "maceff-agentcad.toml").write_text(
        '[project]\nname = "box"\nengine = "build123d"\n'
        '[output]\nbase_dir = ".."\nsub_dir = "."\nimage_size = 64\ndefault_views = ["iso"]\n')
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        for words in (["session", "start", str(proj)], ["session", "iterate", str(proj), str(source)],
                      ["session", "finalize", str(proj)]):
            try:
                cli.main(words)
            except SystemExit as e:
                assert e.code in (0, None), f"maceff_agentcad {' '.join(words)} failed while writing the fixtures"
    tf.write_ini(st / "base.ini", tf.synthetic_config())
    tf.write_ini(st / "other.ini", tf.synthetic_config(layer_height="0.15"))
    slicer = st / "slicer"
    slicer.mkdir()
    tf.write_gcode(slicer / "made.gcode", tf.synthetic_config())
    (slicer / "prusa-slicer").write_text(
        '#!/bin/sh\nout=""; prev=""\nfor a in "$@"; do [ "$prev" = "--output" ] && out="$a"; prev="$a"; done\n'
        '[ -n "$out" ] && cp "$(dirname "$0")/made.gcode" "$out"\nexit 0\n')
    (slicer / "prusa-slicer").chmod(0o755)


def _write_records(root: Path):
    shutil.copytree(Path(__file__).parent / "data" / "records_library", root / "lib")


@pytest.fixture(scope="session")
def fixtures(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("flag_contract_inputs")
    if B3D:
        _write_geometry(root)
    _write_sliced(root)
    _write_records(root)
    _write_qc_projects(root)
    _write_render_projects(root)
    _write_session_projects(root)
    if B3D:
        _write_stage_project(root)
    return root


# --- running a command the way the CLI runs it --------------------------------------------------------------

@dataclass
class Run:
    code: object
    out: str
    err: str
    files: Dict[str, str]
    crash: Optional[str] = None

    def result(self):
        return self.code, self.out, tuple(sorted(self.files.items()))


def _png(data: bytes) -> str:
    """A PNG as its width, height and a digest of its pixel data: the chunks a render may stamp (a time, the
    software) are left out, so two renders of one input agree and a render of another size or shape does not."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return "image"
    width, height = struct.unpack(">II", data[16:24])
    pixels, at = hashlib.sha256(), 8
    while at + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[at:at + 8])
        if kind == b"IDAT":
            pixels.update(data[at + 8:at + 8 + length])
        at += 12 + length
    return f"image {width}x{height} {pixels.hexdigest()[:16]}"


def _content(path: Path, d: Path) -> str:
    """A file as the result sees it: text with the run's folder named <D>, a PNG by its size and pixels, other
    bytes by their digest. An STL's triangles are sorted first: OpenSCAD may write the same ones in another
    order from run to run."""
    if path.suffix.lower() == ".png":
        return _png(path.read_bytes())
    if path.suffix.lower() in (".jpg", ".jpeg", ".qoi"):
        return "image"
    data, stl = path.read_bytes(), path.suffix.lower() == ".stl"
    # a binary STL is 84 bytes and then 50 for each triangle; looked for before the text, since round
    # coordinates make bytes that also read as UTF-8
    if stl and len(data) >= 84 and len(data) == 84 + 50 * int.from_bytes(data[80:84], "little"):
        data = data[:84] + b"".join(sorted(data[at:at + 50] for at in range(84, len(data), 50)))
        return "sha256:" + hashlib.sha256(data).hexdigest()
    try:
        text = data.decode("utf-8").replace(str(d), "<D>")
        if stl:
            head, *facets = text.split("facet normal")
            tail = "endsolid" + facets[-1].partition("endsolid")[2] if facets else ""
            return head + "facet normal".join(sorted(f.partition("endsolid")[0] for f in facets)) + tail
        return text
    except UnicodeDecodeError:
        return "sha256:" + hashlib.sha256(data).hexdigest()


def test_the_order_of_an_stls_triangles_is_no_difference_and_a_moved_one_is(tmp_path):
    a, b = ("facet normal 0 0 %d\n  outer loop\n  endloop\nendfacet\n" % n for n in (1, 2))
    files = [tmp_path / f"{n}.stl" for n in range(3)]
    for path, body in zip(files, (a + b, b + a, a + a)):
        path.write_text(f"solid part\n{body}endsolid part\n")
    first, turned, other = (_content(p, tmp_path) for p in files)
    assert first == turned != other and first.endswith("endsolid part\n")


@pytest.mark.parametrize("corner, reads_as_text", [((60, 60, 2), True), ((-7.3, 1.1, 0.1), False)])
def test_the_same_holds_for_a_binary_stl(tmp_path, corner, reads_as_text):
    files = [tmp_path / f"{n}.stl" for n in range(3)]
    _write_box_stl(files[0], (0, 0, 0), corner)
    data = files[0].read_bytes()
    assert ("\ufffd" not in data.decode("utf-8", "replace")) == reads_as_text
    files[1].write_bytes(data[:84] + data[134:] + data[84:134])
    files[2].write_bytes(data[:84] + data[134:] + data[134:184])
    first, turned, other = (_content(p, tmp_path) for p in files)
    assert files[0].read_bytes() != files[1].read_bytes() and first == turned != other


def _snapshot(d: Path) -> Dict[str, str]:
    return {str(p.relative_to(d)): _content(p, d) for p in sorted(d.rglob("*")) if p.is_file()}


def _stamps(d: Path) -> Dict[str, Tuple[int, int]]:
    """Each file and folder of ``d`` with its size and the time it was last written."""
    return {str(p.relative_to(d)): (stat.st_size, stat.st_mtime_ns) for p in d.rglob("*") for stat in [p.lstat()]}


def _no_render(*args, **kwargs):
    return {}


def _stub_png(out, *args, **kwargs):
    Path(out).write_bytes(b"\x89PNG stub")


_RUNS = [0]
_DURATIONS = (re.compile(r"((?:runtime_s|runtime|seconds)\W+)[0-9.]+"),
              re.compile(r"()\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?"), re.compile(r"(\b)[0-9]+(?:\.[0-9]+)? ?ms\b"),
              re.compile(r"(\bin )[0-9]+(?:\.[0-9]+)? ?s\b"))


def _masked(text: str) -> str:
    """Text with its run times and wall-clock timestamps replaced by <t>: how long a run took, and when, is not
    something a flag is asked to change, and two runs of one input never agree on either. (A record that rewrites a
    time it should keep, as loading a session once did with its start, is pinned by its own test.)"""
    for pattern in _DURATIONS:
        text = pattern.sub(lambda m: m.group(1) + "<t>", text)
    return text


def run(fixtures: Path, scratch: Path, words) -> Run:
    """``maceff_agentcad <words>`` in-process, in a fresh copy of the fixtures ({D} in the words is that copy), with
    the renderers that need a display replaced by stubs that write their file. A run that changes the fixtures
    fails: it was sent to them by a path it read, and those after it would start from what it left."""
    shared = _stamps(fixtures)
    _RUNS[0] += 1
    d = scratch / f"run{_RUNS[0]:05d}"
    shutil.copytree(fixtures, d)
    for record in d.rglob("*.json"):                   # a session names its files by absolute path: a copy that
        text = record.read_text()                       # names its original would send the run there
        if str(fixtures) in text:
            record.write_text(text.replace(str(fixtures), str(d)))
    before = _snapshot(d)
    argv = [str(w).replace("{D}", str(d)) for w in words]
    out, err = io.StringIO(), io.StringIO()
    code, crash = 0, None
    cwd = os.getcwd()
    os.chdir(d)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch("maceff_agentcad.fit._render_pair", _no_render), mock.patch("maceff_agentcad.cli._supports_png", _stub_png), \
                mock.patch.dict(os.environ, {"MACEFF_AGENTCAD_PRUSASLICER": str(d / "st" / "slicer" / "prusa-slicer")}):
            cli.main(argv)
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    except Exception as e:                              # a traceback is never an answer: it fails every outcome
        crash, code = f"{type(e).__name__}: {e}", "crash"
    finally:
        os.chdir(cwd)
    after = _snapshot(d)
    files = {k: v for k, v in after.items() if before.get(k) != v}
    shutil.rmtree(d, ignore_errors=True)
    now = _stamps(fixtures)
    changed = sorted(name for name in {*shared, *now} if shared.get(name) != now.get(name))
    assert not changed, f"`maceff_agentcad {' '.join(map(str, words))}` changed the fixtures: {', '.join(changed)}"
    norm = str(d)
    files = {k: _masked(v) for k, v in files.items()}
    return Run(code, _masked(out.getvalue().replace(norm, "<D>")), _masked(err.getvalue().replace(norm, "<D>")),
               files, crash)


def _command_parser(path):
    parser = cli.build_parser()
    for word in path:
        parser = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction)).choices[word]
    return parser


def _options(path, flag):
    """Every spelling of ``flag`` on the command at ``path`` (``--define`` -> ("-D", "--define"))."""
    for action in _command_parser(path)._actions:
        if flag in action.option_strings:
            return tuple(action.option_strings)
    raise KeyError(f"{' '.join(path)} has no {flag}")


def _names(text, options):
    return any(re.search(r"(?<![\w-])" + re.escape(o) + r"(?![\w-])", text) for o in options)


def _echo(options):
    """A pattern for the flag's own name followed by a number: ``fit-tol 2 mm``, ``"fit_tol": 2.0``."""
    names = {o.lstrip("-") for o in options if len(o.lstrip("-")) > 1}
    names |= {n.replace("-", "_") for n in names}
    if not names:
        return None
    alt = "|".join(sorted(map(re.escape, names), key=len, reverse=True))
    return re.compile(r"(?<![\w-])(" + alt + r")([\"']?\s*[:=]?\s*)(-?\d[\d.]*(?:[eE][-+]?\d+)?)")


def _view(r: "Run", options, echo):
    """What a run says once the lines that merely name the flag are set aside and, when the run echoes the
    flag's value, every number after the flag's name is masked: a flag that prints itself back has not, by
    that alone, changed anything."""
    def mask(text):
        return echo.sub(r"\1\2<v>", text) if echo is not None else text
    out = "\n".join(line for line in r.out.splitlines() if not _names(line, options))
    return r.code, mask(out), tuple(sorted((k, mask(v)) for k, v in r.files.items()))


def _echoes(r: "Run", pattern, value) -> bool:
    if pattern is None or value is None:
        return False
    try:
        want = float(value)
    except ValueError:
        return False
    texts = [r.out, r.err, *r.files.values()]
    return any(float(m.group(3)) == want for t in texts for m in pattern.finditer(t) if m.group(3).strip("-."))


# --- the table --------------------------------------------------------------------------------------------

GEOMETRY = {"program": ("{D}/block.py",), "step": ("{D}/block.step",), "stl": ("{D}/block.stl",)}
EXACT = {k: v for k, v in GEOMETRY.items() if k != "stl"}
EXACT_ONLY = {"program": CHANGES, "step": SAYS, "stl": SAYS}     # -D: a program's parameters; a file has none
STL_ONLY = {"program": SAYS, "step": SAYS, "stl": CHANGES}
SLICED_A = {"gcode": ("{D}/a.gcode",), "bgcode": ("{D}/a.bgcode",)}

COMMANDS = (
    Command(("probe", "section"), GEOMETRY, geometry=True, cells=(
        Cell("--planes", ("--planes", "y=0"), CHANGES),
        Cell("--max-loops", ("--max-loops", "1"), CHANGES),
        Cell("--show", ("--show", "0"), CHANGES),
        Cell("--output", ("-o", "{D}/loops.json"), CHANGES),
        Cell("--define", ("-D", "bore=6"), EXACT_ONLY),
        Cell("--axis", ("--axis", "x"), STL_ONLY),
        Cell("--axis-center", ("--axis-center", "3,0"), STL_ONLY),
        Cell("--arcs", ("--arcs",), CHANGES, shows="arc"),
        Cell("--chain", ("--chain", "1"), CHANGES, shows="LOOP"),
        Cell("--min-len", ("--min-len", "35"), CHANGES, needs=("--chain", "1")),
        Cell("--min-len", ("--min-len", "1"), SAYS),
        Cell("--min-len", ("--min-len", "1"), SAYS, needs=("--arcs",)),
        Cell("--fit-tol", ("--fit-tol", "0.05"), CHANGES, needs=("--arcs",)),
        Cell("--fit-tol", ("--fit-tol", "0.05"), SAYS),
        Cell("--tangent-tol", ("--tangent-tol", "0.05"), CHANGES, needs=("--arcs", "--planes", "z=8.5")),
        Cell("--tangent-tol", ("--tangent-tol", "0.05"), SAYS),
    )),
    Command(("probe", "inventory"), EXACT, geometry=True,
            refused=(("stl", ("{D}/block.stl",), "STL"),), cells=(
        Cell("--planes", ("--planes", "z=mid"), CHANGES),
        Cell("--max-loops", ("--max-loops", "1"), CHANGES, needs=("--planes", "z=mid")),
        Cell("--max-loops", ("--max-loops", "1"), SAYS),
        Cell("--show", ("--show", "0"), CHANGES),
        Cell("--output", ("-o", "{D}/inv.json"), CHANGES),
        Cell("--define", ("-D", "bore=6"), {"program": CHANGES, "step": SAYS}),
    )),
    Command(("probe", "datums"), EXACT, geometry=True,
            refused=(("stl", ("{D}/block.stl",), "STL"),), cells=(
        Cell("--json", ("--json",), CHANGES),
        Cell("--define", ("-D", "bore=6"), {"program": CHANGES, "step": SAYS}),
    )),
    Command(("probe", "mates"), EXACT, geometry=True, base=("--with", "{D}/block.py@0,0,0"),
            refused=(("stl", ("{D}/block.stl",), "STL"),), cells=(
        Cell("--with", ("--with", "{D}/block.py@500,0,0"), CHANGES),
        Cell("--near", ("--near", "1000"), CHANGES, needs=("--with", "{D}/block.py@500,0,0")),
        Cell("--json", ("--json",), CHANGES),
        Cell("--define", ("-D", "bore=6"), {"program": CHANGES, "step": SAYS}),
    )),
    Command(("probe", "flex"), EXACT, geometry=True, base=("--spec", "{D}/block.flex.toml"),
            refused=(("stl", ("{D}/block.stl",), "STL"),), cells=(
        Cell("--case", ("--case", "pull"), CHANGES),
        Cell("--png", ("--png", "{D}/flexpng"), CHANGES),
        Cell("--json", ("--json",), CHANGES),
        Cell("--define", ("-D", "bore=6"), {"program": CHANGES, "step": SAYS}),
    )),
    Command(("probe", "rays"), GEOMETRY, geometry=True, base=("--line", "-30,0,0:1,0,0"), cells=(
        Cell("--line", ("--line", "0,-20,0:0,1,0"), CHANGES),
        Cell("--fan", ("--fan", "5,0,0:0,0,1:90"), CHANGES),
        Cell("--length", ("--length", "10"), CHANGES),
        Cell("--show", ("--show", "0"), CHANGES),
        Cell("--output", ("-o", "{D}/rays.json"), CHANGES),
        Cell("--define", ("-D", "bore=6"), EXACT_ONLY),
    )),
    Command(("probe", "draft"), EXACT, geometry=True, refused=(("stl", ("{D}/block.stl",), "STL"),), cells=(
        Cell("--pull", ("--pull", "1,0,0"), CHANGES),
        Cell("--min-draft", ("--min-draft", "1"), CHANGES, exit=1),
        Cell("--samples", ("--samples", "2"), CHANGES, needs=("-o", "{D}/draft.json")),
        Cell("--show", ("--show", "0"), CHANGES, needs=("--min-draft", "1")),
        Cell("--show", ("--show", "0"), SAYS),
        Cell("--output", ("-o", "{D}/draft.json"), CHANGES),
        Cell("--define", ("-D", "length=50"), {"program": CHANGES, "step": SAYS}, needs=("-o", "{D}/draft.json")),
    )),
    Command(("probe", "fillet"), {"program": ("{D}/fillets.py",)}, geometry=True,
            refused=(("step", ("{D}/fillets.step",), "program"),), cells=(
        Cell("--at", ("--at", "chamfer"), CHANGES),
        Cell("--index", ("--index", "1"), CHANGES),
        Cell("--radii", ("--radii", "3"), CHANGES),
        Cell("--short", ("--short", "15"), CHANGES),
        Cell("--output", ("-o", "{D}/fillet.json"), CHANGES),
        Cell("--define", ("-D", "r=2"), CHANGES),
    )),
    Command(("probe", "knobs"), {"program": ("{D}/block.py",)}, geometry=True, base=("--knob", "bore=1"),
            refused=(("step", ("{D}/block.step",), "program"), ("stl", ("{D}/block.stl",), "program")), cells=(
        Cell("--knob", ("--knob", "length=2"), CHANGES),
        Cell("--output", ("-o", "{D}/knobs.json"), CHANGES),
        Cell("--define", ("-D", "length=50"), CHANGES),
    )),
    Command(("variants",), {"program": ("{D}/block.py",)}, geometry=True, base=("--sweep", "bore=6,8"),
            refused=(("step", ("{D}/block.step",), "program"), ("stl", ("{D}/block.stl",), "program")), cells=(
        Cell("--measure", ("--measure", "volume"), CHANGES),
        Cell("--output", ("-o", "{D}/variants.json"), CHANGES),
        Cell("--define", ("-D", "length=50"), CHANGES),
    )),
    Command(("probe", "sketches"), {"dump": ("{D}/dump.json",)}, geometry=True, cells=(
        Cell("--sketch", ("--sketch", "side"), CHANGES),
        Cell("--against", ("--against", "{D}/plate.py"), CHANGES, shows="APPLIED"),
        Cell("--against", ("--against", "{D}/plate.step"), CHANGES, shows="APPLIED"),
        Cell("--tol", ("--tol", "5"), CHANGES, needs=("--against", "{D}/plate.step")),
        Cell("--tol", ("--tol", "5"), SAYS),
        Cell("--output", ("-o", "{D}/sk.json"), CHANGES),
    )),
    Command(("compare",), {k: v * 2 for k, v in GEOMETRY.items()}, geometry=True, cells=(
        Cell("--planes", ("--planes", "z=mid"), {"program": CHANGES, "step": CHANGES, "stl": CHANGES}),
        Cell("--window", ("--window", "w=-20,-15,20,15"), {"program": CHANGES, "step": CHANGES, "stl": SAYS},
             needs=("--planes", "z=mid")),
        Cell("--window", ("--window", "w=-20,-15,20,15"), SAYS),
        Cell("--max-loops", ("--max-loops", "1"), {"program": CHANGES, "step": CHANGES, "stl": SAYS},
             needs=("--planes", "z=mid")),
        Cell("--max-loops", ("--max-loops", "1"), SAYS),
        Cell("--output-dir", ("-o", "{D}/cmp"), CHANGES),
        Cell("--define", ("-D", "bore=6"), EXACT_ONLY),
    )),
    Command(("fit",), {"program": ("{D}/slot/source/slot.py", "{D}/key/source/key.py"),
                       "step": ("{D}/slot/source/slot.step", "{D}/key/source/key.step"),
                       "stl": ("{D}/slot/source/slot.stl", "{D}/key/source/key.stl")}, geometry=True,
            refused=(("open mesh", ("{D}/open.stl", "{D}/key/source/key.step"), "open"),), cells=(
        Cell("--offset", ("--offset", "0,0,20"), CHANGES, exit=0),
        Cell("--spin", ("--spin", "90"), CHANGES),
        Cell("--spin-axis", ("--spin-axis", "x"), CHANGES, needs=("--spin", "90")),
        Cell("--spin-axis", ("--spin-axis", "x"), SAYS),
        Cell("--map", ("--map", "axis=z", "spin=90"), CHANGES),
        Cell("--mate", ("--mate", "key_in_slot"), CHANGES, exit=0),
        Cell("--a-mates", ("--a-mates", "{D}/alt_slot"), CHANGES, needs=("--mate", "key_in_slot"), shows="nominal 0.5",
             exit=1),
        Cell("--a-mates", ("--a-mates", "{D}/alt_slot"), SAYS),
        Cell("--b-mates", ("--b-mates", "{D}/alt_key"), CHANGES, needs=("--mate", "key_in_slot"), exit=1),
        Cell("--b-mates", ("--b-mates", "{D}/alt_key"), SAYS),
        Cell("--window", ("--window", "w=-3.6,-4,0.5,3.6,4,3.5"), CHANGES),
        Cell("--mates-from", ("--mates-from", "{D}/slot"), CHANGES),
        Cell("--screw", ("--screw", "M3"), {"program": CHANGES, "step": CHANGES, "stl": REFUSES}),
        Cell("--screw", ("--screw", "M7"), REFUSES),
        Cell("--screws", ("--screws", "1"), {"program": CHANGES, "step": CHANGES, "stl": REFUSES}, needs=("--screw", "M3"), shows="1 x M3: FAIL", exit=1),
        Cell("--screws", ("--screws", "0"), REFUSES),
        Cell("--screws", ("--screws", "1"), SAYS),
        Cell("--sweep", ("--sweep", "z"), CHANGES),
        Cell("--travel", ("--travel", "4"), CHANGES, needs=("--sweep", "z")),
        Cell("--travel", ("--travel", "4"), SAYS),
        Cell("--sweep-steps", ("--sweep-steps", "3"), CHANGES, needs=("--sweep", "z")),
        Cell("--sweep-steps", ("--sweep-steps", "3"), SAYS),
        Cell("--step", ("--step", "2"), CHANGES),
        Cell("--contact-mm", ("--contact-mm", "-1"), CHANGES),
        Cell("--allow", ("--allow", "100000"), CHANGES, exit=0),
        Cell("--output-dir", ("-o", "{D}/fitout"), CHANGES),
        Cell("--record", ("--record",), CHANGES, needs=("--mate", "key_in_slot")),
        Cell("--printed", ("--printed", "{D}/lib"), CHANGES, needs=("--mate", "key_in_slot")),
        Cell("--printed", ("--printed", "{D}/nowhere"), REFUSES),
        Cell("--printer", ("--printer", "nosuch"), REFUSES, needs=("--printed", "{D}/lib")),
        Cell("--printer", ("--printer", "mk4"), SAYS),
        Cell("--material", ("--material", "nosuch"), REFUSES, needs=("--printed", "{D}/lib")),
        Cell("--material", ("--material", "pla"), SAYS),
        Cell("--a-define", ("--a-define", "width=8"), EXACT_ONLY),
        Cell("--b-define", ("--b-define", "width=5"), EXACT_ONLY),
    )),
    Command(("gcode", "decode"), dict(SLICED_A, badcrc=("{D}/a_badcrc.bgcode",)), cells=(
        Cell("--output", ("-o", "{D}/out.gcode"), {"gcode": CHANGES, "bgcode": CHANGES, "badcrc": Same(
            "a file whose checksum fails is refused, by name, before anything is written; --no-verify reads it")}),
        Cell("--no-verify", ("--no-verify",), {"gcode": SAYS, "bgcode": SAYS, "badcrc": CHANGES}, exit=0),
    )),
    Command(("gcode", "info"), {"bgcode": ("{D}/a.bgcode",), "badcrc": ("{D}/a_badcrc.bgcode",)},
            refused=(("gcode", ("{D}/a.gcode",), "bgcode"),), cells=(
        Cell("--no-verify", ("--no-verify",), {"bgcode": SAYS, "badcrc": CHANGES}, exit=0),
    )),
    Command(("gcode", "summary"), SLICED_A, refused=(("badcrc", ("{D}/a_badcrc.bgcode",), "CRC"),), cells=(
        Cell("--json", ("--json",), CHANGES),
        Cell("--band-mm", ("--band-mm", "0.4"), CHANGES),
        Cell("--time-source", ("--time-source", "m73"), CHANGES),       # the fixtures carry no M73: "unavailable"
        Cell("--time-source", ("--time-source", "estimate"), Same("the fixtures carry no M73 lines, so auto already reads the estimate")),
    )),
    Command(("gcode", "check"), SLICED_A, refused=(("badcrc", ("{D}/a_badcrc.bgcode",), "CRC"),), cells=(
        Cell("--project", ("--project", "{D}/proj"), CHANGES, shows="ok: layer_height = 0.2"),
        Cell("--intent", ("--intent", "{D}/job_print.toml"), CHANGES, shows="ok: layer_height = 0.2"),
        Cell("--intent", ("--intent", "{D}/job_native.toml"), CHANGES, shows="ok: fill_density = 15%"),
        Cell("--intent", ("--intent", "{D}/job_print.toml"), REFUSES, needs=("--project", "{D}/proj")),
        Cell("--json", ("--json",), CHANGES, needs=("--intent", "{D}/job_print.toml")),
        Cell("--json", ("--json",), CHANGES),
        Cell("--printer", ("--printer", "form3"), CHANGES, shows="form3"),
    )),
    Command(("gcode", "supports"), SLICED_A, refused=(("badcrc", ("{D}/a_badcrc.bgcode",), "CRC"),), cells=(
        Cell("--contact-distance", ("--contact-distance", "0.05"), CHANGES),
        Cell("--min-area", ("--min-area", "100000"), CHANGES),
        Cell("--placement", ("--placement", "{D}/plate.placement.json"), CHANGES),
        Cell("--stl-root", ("--stl-root", "{D}/stls"), CHANGES, needs=("--placement", "{D}/plate.placement.json"),
             shows="Votes", exit=1),
        Cell("--stl-root", ("--stl-root", "{D}/stls"), SAYS),
        Cell("--png", ("--png", "{D}/s.png"), CHANGES),
        Cell("--png", ("--png", "{D}/s.png"), CHANGES, needs=("--json",)),
        Cell("--json", ("--json",), CHANGES),
    )),
    Command(("gcode", "view"), SLICED_A, refused=(("badcrc", ("{D}/a_badcrc.bgcode",), "CRC"),), cells=(
        Cell("--output", ("-o", "{D}/v.html"), CHANGES),
        Cell("--output", ("-o", "{D}/v.html"), REFUSES, needs=("--artifact", "{D}/art")),
        Cell("--budget-mb", ("--budget-mb", "0.00001"), CHANGES),
        Cell("--placement", ("--placement", "{D}/plate.placement.json"), CHANGES),
        Cell("--stl-root", ("--stl-root", "{D}/stls"), CHANGES, needs=("--placement", "{D}/plate.placement.json")),
        Cell("--stl-root", ("--stl-root", "{D}/stls"), SAYS),
        Cell("--artifact", ("--artifact", "{D}/art"), CHANGES),
    )),
    Command(("gcode", "compare"), {"gcode": ("{D}/a.gcode", "{D}/b.gcode"), "bgcode": ("{D}/a.bgcode", "{D}/b.bgcode")},
            refused=(("badcrc", ("{D}/a_badcrc.bgcode", "{D}/b.bgcode"), "CRC"),), cells=(
        Cell("--json", ("--json",), CHANGES),
        Cell("--all-settings", ("--all-settings",), CHANGES),
        Cell("--all-settings", ("--all-settings",), Same("the JSON record lists every differing setting"),
             needs=("--json",)),
        Cell("--min-area", ("--min-area", "100000"), CHANGES),
        Cell("--band-mm", ("--band-mm", "0.4"), CHANGES),
        Cell("--time-source", ("--time-source", "m73"), CHANGES),       # the fixtures carry no M73: "unavailable"
        Cell("--time-source", ("--time-source", "estimate"), Same("the fixtures carry no M73 lines, so auto already reads the estimate")),
        Cell("--layer-time-factor", ("--layer-time-factor", "1.2"), CHANGES),
    )),
    Command(("qc",), {"build123d": ("{D}/qc/tube",), "openscad": ("{D}/qc/plate",), "voxelcad": ("{D}/qc/lattice",)},
            engine_kinds=True, cells=(
        Cell("--json", ("--json",), CHANGES),
        Cell("--printer", ("--printer", "form3"), CHANGES, exit=0),     # resin limits pass all three
        Cell("--fixes", ("--fixes",), {"build123d": CHANGES, "openscad": SAYS, "voxelcad": SAYS}),
        Cell("--max-runs", ("--max-runs", "2"), SAYS),
        Cell("--max-runs", ("--max-runs", "2"), {"build123d": CHANGES,
                                                 "openscad": Same("--fixes is refused on this engine: nothing to bound"),
                                                 "voxelcad": Same("--fixes is refused on this engine: nothing to bound")},
             needs=("--fixes",)),
    )),
    Command(("poses",), {"build123d": ("{D}/qc/tube",), "openscad": ("{D}/qc/plate",), "voxelcad": ("{D}/qc/lattice",)},
            engine_kinds=True, cells=(
        Cell("--json", ("--json",), CHANGES),
        Cell("--up", ("--up", "0,1,1"), CHANGES),
        Cell("--up", ("--up", "sideways"), REFUSES),
        Cell("--printer", ("--printer", "form3"), REFUSES),                   # resin has no overhang limit to compare by
    )),
    Command(("render",), {"build123d": ("{D}/rx/build123d/box.py",), "openscad": ("{D}/rx/openscad/box.scad",), "voxelcad": ("{D}/rx/voxelcad/box.py",)}, engine_kinds=True, base=("-o", "{D}/out"), cells=(
        Cell("--output-dir", ("--output-dir", "{D}/elsewhere"), CHANGES),
        Cell("--views", ("--views", "top"), CHANGES),
        Cell("--size", ("--size", "32"), CHANGES),
        Cell("--report", ("--report",), CHANGES),
        Cell("--exact", ("--exact",), EXACT_FACES),
        Cell("--define", ("--define", "size=8"), CHANGES),
        Cell("--define", ("--define", "nosuch=1"), REFUSES),
        Cell("--define", ("--define", "size"), REFUSES),
        Cell("--engine", ("--engine", "openscad"), {"build123d": REFUSES, "openscad": Same("the engine the project names"),
                                        "voxelcad": REFUSES}),
    )),
    Command(("export",), {"build123d": ("{D}/rx/build123d/box.py",), "openscad": ("{D}/rx/openscad/box.scad",), "voxelcad": ("{D}/rx/voxelcad/box.py",)}, engine_kinds=True, base=("-o", "{D}/out/part"), cells=(
        Cell("--output", ("--output", "{D}/elsewhere/part.stl"), CHANGES),
        Cell("--exact", ("--exact",), EXACT_FACES),
        Cell("--format", ("--format", "step"), {"build123d": CHANGES, "openscad": REFUSES, "voxelcad": REFUSES}),
        Cell("--variants", ("--variants", "size=6,8"), CHANGES),
        Cell("--variants", ("--variants", "nosuch=1,2"), REFUSES),
        Cell("--define", ("--define", "size=8"), CHANGES),
        Cell("--define", ("--define", "nosuch=1"), REFUSES),
        Cell("--define", ("--define", "size"), REFUSES),
        Cell("--engine", ("--engine", "openscad"), {"build123d": REFUSES, "openscad": Same("the engine the project names"),
                                        "voxelcad": REFUSES}),
    )),
    Command(("session", "start"), {"build123d": ("{D}/sx/build123d",), "openscad": ("{D}/sx/openscad",), "voxelcad": ("{D}/sx/voxelcad",)}, engine_kinds=True, cells=(
        Cell("--engine", ("--engine", "openscad"), {"build123d": CHANGES, "openscad": Same("the engine the project names"),
                                                    "voxelcad": CHANGES}),
        Cell("--max-iter", ("--max-iter", "3"), CHANGES),
        Cell("--define", ("--define", "size=8"), CHANGES),
        Cell("--force", ("--force",), SAYS),
        Cell("--no-archive", ("--no-archive",), SAYS),
        Cell("--no-archive", ("--no-archive",), Same("no session to archive or discard; --force says so"),
             needs=("--force",)),
    )),
    Command(("session", "iterate"), {"build123d": ("{D}/sy/build123d", "{D}/sy/src/build123d/box.py"), "openscad": ("{D}/sy/openscad", "{D}/sy/src/openscad/box.scad"), "voxelcad": ("{D}/sy/voxelcad", "{D}/sy/src/voxelcad/box.py")}, engine_kinds=True, cells=(
        Cell("--define", ("--define", "size=8"), CHANGES),
        Cell("--define", ("--define", "nosuch=1"), REFUSES),
        Cell("--all", ("--all",), SAYS),
    )),
    Command(("session", "finalize"), {"build123d": ("{D}/sy/build123d",), "openscad": ("{D}/sy/openscad",), "voxelcad": ("{D}/sy/voxelcad",)}, engine_kinds=True, cells=(
        Cell("--all", ("--all",), SAYS),
        Cell("--export-all", ("--export-all",), SAYS),         # a first finalize has no export to reuse
    )),
    Command(("stage",), {"generic": ("{D}/st/box", "--target", "generic"),
                         "prusaslicer": ("{D}/st/box", "--target", "prusaslicer", "--base-config", "{D}/st/base.ini")},
            geometry=True, cells=(
        Cell("--output", ("-o", "{D}/elsewhere"), CHANGES),
        Cell("--copies", ("--copies", "2"), CHANGES),
        Cell("--base-config", ("--base-config", "{D}/st/other.ini"), {"generic": REFUSES, "prusaslicer": CHANGES}),
        Cell("--slice", ("--slice",), {"generic": REFUSES, "prusaslicer": CHANGES}),
    )),
    Command(("records", "check"), {"library": ("{D}/lib",), "part": ("{D}/lib/parts/bracket/part.toml",),
                                   "job": ("{D}/lib/print_jobs/2026-02-01_mk4_pla_clip/job.toml",),
                                   "manifest": ("{D}/lib/projects/latch/exports/latch.print.json",)}, cells=(
        Cell("--json", ("--json",), CHANGES),
        # only a library or a job folder has a staged job to age: a part record or a manifest has none
        Cell("--stale-days", ("--stale-days", "3"), {
            "library": CHANGES, "part": Same("a part record has no staged job"),
            "job": Same("its one job is printed, so it is never stale"),
            "manifest": Same("a manifest has no staged job")}, needs=("--as-of", "2026-03-11")),
        Cell("--stale-days", ("--stale-days", "-1"), REFUSES),
        Cell("--as-of", ("--as-of", "2026-03-05"), {
            "library": CHANGES, "part": Same("a part record has no staged job"),
            "job": Same("its one job is printed, so it is never stale"),
            "manifest": Same("a manifest has no staged job")}),
    )),
    Command(("records", "measured"), {"library": ("{D}/lib",), "job": ("{D}/lib/print_jobs/2026-02-01_mk4_pla_clip/job.toml",)}, cells=(
        Cell("--json", ("--json",), CHANGES),
        Cell("--printer", ("--printer", "mk4"), Same("every measured print of the library is from that printer")),
        Cell("--printer", ("--printer", "Form 3"), REFUSES),
        Cell("--material", ("--material", "pla"), Same("every measured print of the library is in that material")),
        Cell("--material", ("--material", "PETG"), REFUSES),
    )),
    Command(("hardware",), {"size": ("M3",)}, cells=(
        Cell("--printed", ("--printed", "{D}/lib"), CHANGES),
        Cell("--printer", ("--printed", "{D}/lib", "--printer", "Form 3"), REFUSES),
        Cell("--material", ("--printed", "{D}/lib", "--material", "PETG"), REFUSES),
        Cell("--json", ("--json",), CHANGES),
        Cell("--part", ("--part", "{D}/block.step"), CHANGES),
        Cell("--part", ("--part", "{D}/block.stl"), REFUSES),
        Cell("--define", ("-D", "bore=6"), SAYS),
        Cell("--over", ("--over", "3"), SAYS),
        Cell("--over", ("--part", "{D}/block.step", "--over", "3"), REFUSES),
    )),
    Command(("duties",), {"library": ("{D}/lib",), "job": ("{D}/lib/print_jobs/2026-03-01_mk4_petg_bracket_v2/job.toml",),
                          "manifest": ("{D}/lib/projects/latch/exports/latch.print.json",)}, cells=(
        Cell("--as-of", ("--as-of", "2026-03-11"), CHANGES),
        Cell("--json", ("--json",), CHANGES),
        # a role nobody has: refused where the roles command is installed, and where it is not
        Cell("--declare-on", ("--declare-on", "no-such-role-for-the-flag-contract"), REFUSES),
        Cell("--apply", ("--apply",), REFUSES),
    )),
)

# Commands not in the table, each with why. The list may only shrink: a new command is listed above unless it
# reads a single kind of input, and an OWED entry is work still to do.
EXEMPT = {
    ("info",): "reads no input",
    ("projects",): "reads no input",
    ("config-show",): "reads no input (the current folder's config)",
    ("printers",): "reads no input",
    ("targets",): "reads no input",
    ("base-config",): "one kind of input: three preset names in a vendor bundle; held in test_prusaslicer_presets",
    ("base-audit",): "one kind of input: a configuration (every kind is read by one loader); held in test_prusaslicer_presets",
    ("plugin", "export"): "reads no input: it writes the package's own skills and agent; held in test_plugin_export",
    ("plugin", "hook"): "one kind of input: a harness's JSON payload on stdin; held in test_plugin_hooks",
    ("tool", "run"): "one kind of input: a tool name with its JSON input; held in test_tool_run",
    ("policy", "list"): "reads no input",
    ("policy", "navigate"): "one kind of input: a policy name",
    ("policy", "read"): "one kind of input: a policy name",
    ("new-project",): "one kind of input: a name",
    ("config-init",): "one kind of input: the current folder",
    ("status",): "one kind of input: a project",
    ("open",): "one kind of input: a project",
    ("viewer",): "one kind of input: a project",
    ("check",): "one kind of input: a page (or the project it is the page of)",
    ("gallery", "build"): "one kind of input: project folders",
    ("gallery", "check"): "one kind of input: a gallery folder",
    ("gcode", "thumbnails"): "one kind of input (.bgcode) and one flag, which is required",
    ("session", "reopen"): "one kind of input: a project",
    ("session", "tag"): "one kind of input: a project",
    ("session", "note"): "one kind of input: a project",
    ("session", "status"): "one kind of input: a project",
    ("printer", "list"): "one kind of input: a printer host; hosts are held to their contract in test_host_contract",
    ("printer", "files"): "one kind of input: a printer host; hosts are held to their contract in test_host_contract",
    ("printer", "get"): "one kind of input: a printer host; hosts are held to their contract in test_host_contract",
    ("printer", "status"): "one kind of input: a printer host; hosts are held to their contract in test_host_contract",
}


def _cases():
    for command in COMMANDS:
        for cell in command.cells:
            for kind in command.kinds:
                needs = f" with {' '.join(cell.needs)}" if cell.needs else ""
                yield pytest.param(command, cell, kind,
                                   id=f"{command.name} {' '.join(cell.argv)}{needs} [{kind}]".replace("{D}/", ""),
                                   marks=[pytest.mark.skipif(command.geometry and not B3D, reason="build123d not available"),
                                          pytest.mark.skipif(command.engine_kinds and not ENGINE_UP[kind],
                                                             reason=f"{kind} not available")])


_BASELINES: Dict[tuple, Run] = {}


def _json_leaves(value, at=""):
    """A JSON value's leaves as {dotted path: value}."""
    if isinstance(value, dict):
        return {k: v for key, item in value.items() for k, v in _json_leaves(item, f"{at}.{key}" if at else key).items()}
    if isinstance(value, list):
        return {k: v for i, item in enumerate(value) for k, v in _json_leaves(item, f"{at}[{i}]").items()}
    return {at: value}


def _lines_moved(where, a, b):
    la, lb = a.splitlines(), b.splitlines()
    said = [f"{where}: line {i + 1}: {x!r} then {y!r}" for i, (x, y) in enumerate(zip(la, lb)) if x != y]
    if len(la) != len(lb):
        said.append(f"{where}: {len(la)} lines then {len(lb)}")
    if a != b and not said:                              # a trailing newline or a line ending
        said.append(f"{where}: the text moved but no line did")
    return said


_ABSENT = object()


def _shown(value):
    return "absent" if value is _ABSENT else repr(value)


def _moved(first: "Run", second: "Run", fixtures: Path) -> str:
    """What differs between two runs of one input, field by field: the exit status, stdout's lines, and each file
    by its JSON leaves (with the value the fixture holds, when it holds the file) or by its lines. A value the run
    read from the clock moves between runs and not against its fixture's absence; a stored value that moves, and
    differs from what the fixture holds, is being rewritten (learning: find each moving field's source before
    masking it)."""
    said = [f"exit: {first.code} then {second.code}"] if first.code != second.code else []
    said += _lines_moved("stdout", first.out, second.out)
    for name in sorted(set(first.files) | set(second.files)):
        a, b = first.files.get(name), second.files.get(name)
        if a == b:
            continue
        if a is None or b is None:
            said.append(f"{name}: written by {'the second' if a is None else 'the first'} run only")
            continue
        try:
            ja, jb = _json_leaves(json.loads(a)), _json_leaves(json.loads(b))
        except ValueError:
            said += _lines_moved(name, a, b)
            continue
        held = fixtures / name
        try:                                             # the fixture seen as a run sees its files: its folder <D>,
            jf = _json_leaves(json.loads(_masked(_content(held, fixtures)))) if held.is_file() else None   # times <t>
        except ValueError:
            jf = None
        named = len(said)
        for key in sorted(set(ja) | set(jb)):
            x, y = ja.get(key, _ABSENT), jb.get(key, _ABSENT)
            if _shown(x) != _shown(y):                   # by repr: 1 and 1.0, true and 1 are equal in Python only
                note = f" (the fixture holds {jf[key]!r})" if jf is not None and key in jf else \
                    (" (not in the fixture)" if jf is not None else "")
                said.append(f"{name}: {key}: {_shown(x)} then {_shown(y)}{note}")
        if len(said) == named:                           # key order or spacing: never a disagreement with no name
            said.append(f"{name}: the text moved but no field did")
    return "\n".join(said)


def _baseline(fixtures, scratch, command, kind, needs):
    key = (command.path, kind, needs)
    if key not in _BASELINES:
        words = [*command.path, *command.kinds[kind], *command.base, *needs]
        first, second = run(fixtures, scratch, words), run(fixtures, scratch, words)
        assert first.crash is None, f"`maceff_agentcad {' '.join(words)}` crashed: {first.crash}"
        assert first.result() == second.result(), (
            f"`maceff_agentcad {' '.join(words)}` gives two results from one input, so no flag can be judged against it. "
            f"What moved (name each field's source before masking it):\n{_moved(first, second, fixtures)}")
        _BASELINES[key] = first
    return _BASELINES[key]


@pytest.fixture(scope="session")
def scratch(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("flag_contract_runs")


@pytest.mark.parametrize("command, cell, kind", list(_cases()))
def test_a_flag_changes_the_result_refuses_or_says_why_not(fixtures, scratch, command, cell, kind):
    base = _baseline(fixtures, scratch, command, kind, cell.needs)
    words = [*command.path, *command.kinds[kind], *command.base, *cell.needs, *cell.argv]
    got = run(fixtures, scratch, words)
    want = cell.on(kind)
    options = _options(command.path, cell.flag)
    pattern = _echo(options)
    value = cell.argv[1] if len(cell.argv) > 1 else None
    echo = pattern if _echoes(got, pattern, value) else None
    base_lines = set(base.out.splitlines())
    said = _names(got.err, options) or any(_names(line, options) for line in got.out.splitlines() if line not in base_lines)
    effect = _view(got, options, echo) != _view(base, options, echo)
    seen = ("crashed: " + got.crash if got.crash else "changed the result" if effect
            else "said so" if said else "did nothing and said nothing")
    where = (f"`maceff_agentcad {' '.join(words)}` [{kind}]: expected {want}, it {seen}\n"
             f"exit {base.code} -> {got.code}\nstdout:\n{got.out[-1500:]}\nstderr:\n{got.err[-1500:]}")
    assert got.crash is None, where
    if want == CHANGES:
        assert effect, where
        assert got.code == (base.code if cell.exit is None else cell.exit), where
        if cell.shows:
            assert cell.shows not in base.out + base.err, (f"{where}\n(the run without the flag shows "
                                                           f"{cell.shows!r} too, so it cannot tell the effect)")
            assert cell.shows in got.out + got.err, f"{where}\n(it should show {cell.shows!r})"
    elif want == REFUSES:
        assert got.code not in (0, None) and _names(got.err, options), where
    elif want == SAYS:
        assert not effect and said and got.code == base.code, where
    else:
        assert isinstance(want, Same) and want.why and not effect, where


@pytest.mark.parametrize("command, kind, inputs, word",
                         [pytest.param(c, k, i, w, id=f"{c.name} [{k}]",
                                       marks=[pytest.mark.skipif(c.geometry and not B3D, reason="build123d not available")])
                          for c in COMMANDS for k, i, w in c.refused])
def test_a_kind_a_command_does_not_read_is_refused_by_name(fixtures, scratch, command, kind, inputs, word):
    got = run(fixtures, scratch, [*command.path, *inputs, *command.base])
    assert got.crash is None, f"{command.name} on {kind} crashed: {got.crash}"
    assert got.code not in (0, None) and word.lower() in got.err.lower(), (
        f"{command.name} on {kind}: exit {got.code}\nstderr:\n{got.err}")


# --- the walls --------------------------------------------------------------------------------------------

def _flags(path):
    return {next((o for o in a.option_strings if o.startswith("--")), a.option_strings[0])
            for a in _command_parser(path)._actions
            if a.option_strings and not isinstance(a, argparse._HelpAction) and not a.required}


@pytest.mark.parametrize("command", COMMANDS, ids=lambda c: c.name)
def test_every_flag_of_a_listed_command_has_a_cell(command):
    flags, cells = _flags(command.path), {c.flag for c in command.cells}
    assert not flags - cells, f"{command.name}: flags without a cell (say what each does on every kind): {sorted(flags - cells)}"
    assert not cells - flags, f"{command.name}: cells for flags it does not have: {sorted(cells - flags)}"


@pytest.mark.parametrize("command", COMMANDS, ids=lambda c: c.name)
def test_every_cell_says_what_happens_on_every_kind(command):
    for cell in command.cells:
        if isinstance(cell.outcome, dict):
            assert set(cell.outcome) == set(command.kinds), f"{command.name} {cell.flag}: kinds {sorted(cell.outcome)}"
        for kind in command.kinds:
            want = cell.on(kind)
            assert want in (CHANGES, REFUSES, SAYS) or (isinstance(want, Same) and want.why.strip())


def _leaves(parser):
    return (path for path, _, _ in leaves(parser))


def test_every_command_is_listed_or_exempt_with_a_reason():
    leaves = set(_leaves(cli.build_parser()))
    listed = {c.path for c in COMMANDS}
    assert not listed & set(EXEMPT), f"listed and exempt: {sorted(listed & set(EXEMPT))}"
    missing = leaves - listed - set(EXEMPT)
    assert not missing, ("commands neither listed nor exempt (list each with the kinds it reads, or exempt it "
                         "with a reason): " + ", ".join(" ".join(m) for m in sorted(missing)))
    ghosts = (listed | set(EXEMPT)) - leaves
    assert not ghosts, f"entries for commands that do not exist: {sorted(ghosts)}"
    assert all(why.strip() for why in EXEMPT.values())


def test_every_declared_dependency_names_flags_its_command_has():
    """A dependency spelled wrong would never fire: the flag it names would never be given."""
    wrong = []
    for path in _leaves(cli.build_parser()):
        parser = _command_parser(path)
        options = {o for a in parser._actions for o in a.option_strings}
        for flag, any_of in parser.get_default("_requires") or ():
            wrong += [f"{' '.join(path)} {f}" for f in (flag, *any_of) if f not in options]
    assert not wrong, f"dependencies naming flags the command does not have: {wrong}"
    assert any(_command_parser(("fit",)).get_default("_requires") or ())


def test_a_dependent_flag_is_not_given_by_its_default():
    """main() names a dependent flag as ignored when it is given without what it needs. A default that counts
    as given would be named on every run, given or not, and a cell for it would pass on that line alone; so
    each one defaults to None and the command resolves its documented default (0 is a value given)."""
    looks_given = []
    for path in _leaves(cli.build_parser()):
        parser = _command_parser(path)
        defaults = argparse.Namespace(**{a.dest: a.default for a in parser._actions})
        for flag, _ in parser.get_default("_requires") or ():
            if cli._given(defaults, flag):
                value = getattr(defaults, flag.lstrip("-").replace("-", "_"))
                looks_given.append(f"{' '.join(path)} {flag} (default {value!r})")
    assert not looks_given, f"dependent flags whose default counts as given: {looks_given}"
    assert any(_command_parser(("fit",)).get_default("_requires") or ())


def test_the_runner_sees_a_flag_that_does_nothing(fixtures, scratch):
    """The control: a run judged against itself is the same, so a silent flag cannot pass for an effect."""
    words = ["gcode", "summary", "{D}/a.gcode"]
    assert run(fixtures, scratch, words).result() == run(fixtures, scratch, words).result()
    assert run(fixtures, scratch, words).result() != run(fixtures, scratch, [*words, "--json"]).result()


def test_a_run_that_changes_the_fixtures_fails_and_is_named(tmp_path, monkeypatch):
    """Every run works in a copy. A session names its files by absolute path, so without the copy's records
    pointing at the copy, qc wrote its rebuilt STL beside the original source: every cell still passed, and
    the shared fixtures changed under the runs that followed."""
    inputs, runs = tmp_path / "inputs", tmp_path / "runs"
    inputs.mkdir()
    (inputs / "a.txt").write_text("1")

    def stray(argv):
        path = inputs / argv[0]
        path.unlink() if argv[1] == "gone" else path.write_text(argv[1])

    monkeypatch.setattr(cli, "main", lambda argv: Path("a.txt").write_text("2"))
    assert run(inputs, runs, ["own copy"]).files == {"a.txt": "2"}
    monkeypatch.setattr(cli, "main", stray)
    for name, text in (("b.txt", "new"), ("a.txt", "22"), ("b.txt", "gone")):
        with pytest.raises(AssertionError, match=f"`maceff_agentcad {name} {text}` changed the fixtures: .*{name}"):
            run(inputs, runs, [name, text])


def test_an_echoed_value_is_not_an_effect_and_a_named_line_is_not_a_change():
    options = ("--fit-tol",)
    pattern = _echo(options)
    base = Run(0, "loop 1: 4 line(s); fit-tol 0.005 mm\n", "", {"r.json": '{"fit_tol": 0.005}'})
    echoed = Run(0, "loop 1: 4 line(s); fit-tol 2 mm\n", "", {"r.json": '{"fit_tol": 2.0}'})
    moved = Run(0, "loop 1: 1 arc(s); fit-tol 2 mm\n", "", {"r.json": '{"fit_tol": 2.0}'})
    assert _echoes(echoed, pattern, "2") and not _echoes(echoed, pattern, "3")
    assert _view(echoed, options, pattern) == _view(base, options, pattern)
    assert _view(moved, options, pattern) != _view(base, options, pattern)
    noted = Run(0, "loop 1: 4 line(s)\nwarning: --fit-tol ignored\n", "", {})
    assert _view(noted, options, None) == _view(Run(0, "loop 1: 4 line(s)\n", "", {}), options, None)


def test_a_baseline_that_disagrees_fails_with_what_moved_named(tmp_path, monkeypatch):
    """The wiring: _baseline's own failure leads with _moved's list, so a disagreement is read field by field
    wherever it happens (two stand-in runs that disagree on one stdout line)."""
    import sys
    runs = iter([Run(0, "same\nfirst\n", "", {}), Run(0, "same\nsecond\n", "", {})])
    monkeypatch.setattr(sys.modules[__name__], "run", lambda fixtures, scratch, words: next(runs))
    command = Command(("wired",), {"one": ("x",)}, cells=())
    with pytest.raises(AssertionError) as failed:
        _baseline(tmp_path, tmp_path, command, "one", ("--wiring-test",))
    message = str(failed.value)
    assert "What moved" in message and "stdout: line 2: 'first' then 'second'" in message, message
    assert "same" not in message.split("What moved", 1)[1].splitlines()[1], message      # the held line is unnamed


def test_a_baseline_that_disagrees_names_each_field_that_moved_and_what_its_fixture_holds(tmp_path):
    """Two runs of one input that disagree: the failure names the moving fields (a JSON key by its path, with both
    values and the value the fixture holds) instead of printing both results whole, so the source of each value is
    the first thing read. In the record below `created` moved and the fixture holds a third value: a stored value
    being rewritten, which is how the session bug of 2026-10-12 looked."""
    (tmp_path / "sy").mkdir()
    (tmp_path / "sy" / "session.json").write_text(json.dumps({"metadata": {"created": "T0", "name": "box"}, "n": 1}))
    a = Run(0, "Rendered 4 view(s)\nvariant 1\n", "",
            {"sy/session.json": json.dumps({"metadata": {"created": "T1", "name": "box"}, "n": 1}),
             "sy/page.html": "<p>\n<div data-variant-id=\"1\">\n</p>\n"})
    b = Run(0, "Rendered 4 view(s)\nvariant 2\n", "",
            {"sy/session.json": json.dumps({"metadata": {"created": "T2", "name": "box"}, "n": 1}),
             "sy/page.html": "<p>\n<div data-variant-id=\"2\">\n</p>\n"})
    said = _moved(a, b, tmp_path)
    assert "sy/session.json: metadata.created: 'T1' then 'T2' (the fixture holds 'T0')" in said, said
    assert "metadata.name" not in said and "session.json: n:" not in said, said   # fields that held still: unnamed
    assert "sy/page.html: line 2: '<div data-variant-id=\"1\">' then '<div data-variant-id=\"2\">'" in said, said
    assert "stdout: line 2: 'variant 1' then 'variant 2'" in said and "Rendered" not in said, said
    assert _moved(a, a, tmp_path) == ""


def test_what_the_fixture_holds_is_shown_as_a_run_shows_its_own_values(tmp_path):
    """A run's files name its folder <D> and mask times as <t>; the fixture's value beside them is read the same
    way, so a path or a time the fixture holds compares with the run's values instead of reading as a third,
    different value."""
    (tmp_path / "s.json").write_text(json.dumps({"stl": str(tmp_path / "parts" / "a.stl"), "k": 1,
                                                 "at": "2026-10-12T05:00:00"}))
    a = Run(0, "", "", {"s.json": json.dumps({"stl": "<D>/parts/a.stl", "k": 2, "at": "<t>"})})
    b = Run(0, "", "", {"s.json": json.dumps({"stl": "<D>/parts/b.stl", "k": 3, "at": "never"})})
    said = _moved(a, b, tmp_path)
    assert "s.json: stl: '<D>/parts/a.stl' then '<D>/parts/b.stl' (the fixture holds '<D>/parts/a.stl')" in said, said
    assert "s.json: k: 2 then 3 (the fixture holds 1)" in said, said
    assert "s.json: at: '<t>' then 'never' (the fixture holds '<t>')" in said, said
    assert str(tmp_path) not in said and "2026-10-12" not in said, said


def test_what_moved_names_text_that_moved_where_no_field_or_line_did_and_a_key_that_is_absent(tmp_path):
    """Leaves that compare equal in Python but differ as JSON (1 and 1.0, true and 1), keys in another order, a
    trailing newline, and a key on one side only: a disagreement is never reported with nothing under it."""
    def run(out, record):
        return Run(0, out, "", {"r.json": record})
    said = _moved(run("x\n", '{"a": 1, "b": true}'), run("x", '{"a": 1.0, "b": 1}'), tmp_path)
    assert "r.json: a: 1 then 1.0" in said and "r.json: b: True then 1" in said, said
    assert "stdout: the text moved but no line did" in said, said
    said = _moved(run("x", '{"a": 1, "b": 2}'), run("x", '{"b": 2, "a": 1}'), tmp_path)
    assert said == "r.json: the text moved but no field did", said
    said = _moved(run("x", '{"a": 1}'), run("x", '{"a": 1, "c": 2}'), tmp_path)
    assert said == "r.json: c: absent then 2", said


def test_an_option_that_takes_several_values_keeps_all_of_them_when_it_is_given_twice():
    """`--planes z=1 --planes z=2` cut the part at z=2 alone, and nothing said so."""
    import argparse
    seen = 0
    for path in _leaves(cli.build_parser()):
        for action in _command_parser(path)._actions:
            if action.option_strings and action.nargs in ("*", "+"):
                seen += 1
                assert isinstance(action, argparse._ExtendAction), (path, action.option_strings)
    assert seen >= 6
