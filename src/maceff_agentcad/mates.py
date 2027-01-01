"""The ``[mates]`` contract: how a part declares the features it mates through.

A mate is declared in a project's ``maceff-agentcad.toml``, a ``part.toml`` or a
``job.toml`` under ``[mates.<name>]``. The window-only form (a box where the
clearance is measured, an optional nominal clearance, and the parts involved)
keeps working; a mate may also declare the datums that pose its two bodies
without a hand-written transform:

- ``axis``: a point and a direction, the shared axis of a bore and its pin;
- ``rim_plane``: a point and a normal, the face the parts seat against;
- ``key_line``: a point and a direction fixing rotation about the axis;
- ``insertion``: the direction one body travels to assemble;
- ``dimensions``: named sizes, each with the datum it counts from.

``screw`` and ``screws`` say which metric screw holds the two together, and how many.

Each vector is three numbers. Directions and normals are normalised on load,
and a zero vector is an error that names the mate and the key.
"""

import math
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from maceff_agentcad.params import BadValue, box

Vec = Tuple[float, float, float]
_FILES = ("maceff-agentcad.toml", "job.toml", "part.toml")


class MateError(ValueError):
    """A [mates] entry that cannot be read as declared."""


@dataclass
class Datum:
    point: Vec
    direction: Vec


@dataclass
class Mate:
    name: str
    window: Optional[List[float]] = None
    nominal_mm: Optional[float] = None
    tol_mm: Optional[float] = None
    parts: Optional[List[str]] = None
    counterpart: Optional[str] = None
    axis: Optional[Datum] = None
    rim_plane: Optional[Datum] = None
    key_line: Optional[Datum] = None
    insertion: Optional[Vec] = None
    screw: Optional[Tuple[str, int]] = None         # its name, M3x12, and how many
    dimensions: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    @property
    def has_datums(self) -> bool:
        return self.axis is not None


def _vector(name: str, key: str, value, unit: bool) -> Vec:
    try:
        x, y, z = (float(v) for v in value)
    except (TypeError, ValueError):
        raise MateError(f"mate {name}: {key} must be three numbers, got {value!r}")
    if not unit:
        return (x, y, z)
    length = math.sqrt(x * x + y * y + z * z)
    if length == 0.0:
        raise MateError(f"mate {name}: {key} is a zero vector")
    return (x / length, y / length, z / length)


def _datum(name: str, key: str, value) -> Datum:
    if not isinstance(value, dict) or "point" not in value or not ({"direction", "normal"} & set(value)):
        raise MateError(f"mate {name}: {key} needs a point and a direction (or normal)")
    direction = value.get("direction", value.get("normal"))
    return Datum(_vector(name, f"{key}.point", value["point"], unit=False),
                 _vector(name, f"{key}.direction", direction, unit=True))


def screw_of(name: str, entry: Dict[str, Any]) -> Optional[Tuple[str, int]]:
    """The screw a ``[mates.<name>]`` table says holds the pair, and how many of them; None where it names none."""
    if "screw" not in entry and "screws" not in entry:
        return None
    screw, many = entry.get("screw"), entry.get("screws")
    if not isinstance(screw, str):
        raise MateError(f'mate {name}: screw must name a metric screw, "M3" or "M3x12"' + (f", got {screw!r}" if "screw" in entry else ", and screws how many"))
    if isinstance(many, bool) or not isinstance(many, int) or many < 1:
        raise MateError(f"mate {name}: screws must say how many {screw} hold the pair, 1 or more" + (f", got {many!r}" if "screws" in entry else ""))
    from maceff_agentcad import hardware
    try:
        hardware.find(screw), hardware.length(screw)
    except ValueError as e:
        raise MateError(f"mate {name}: screw: {e}") from None
    return screw, many


def agreed_screw(name: str, said: Sequence[Tuple[Any, Optional[Tuple[str, int]]]]) -> Optional[Tuple[str, int]]:
    """The one screw and count that every declaration of a mate names, of ``(where, screw)`` pairs; None where none does.
    Two that differ are a MateError that names both: which one holds the pair can't be told from here."""
    from maceff_agentcad import hardware
    named = [(where, screw) for where, screw in said if screw]
    for where, (screw, many) in named[1:]:
        first, (which, count) = named[0]
        if (hardware.find(screw), hardware.length(screw), many) != (hardware.find(which), hardware.length(which), count):
            raise MateError(f"mate {name}: {first} says {count} x {which} and {where} says {many} x {screw}; they have to agree, or only one of them says it")
    return named[0][1] if named else None


def parse(name: str, entry: Dict[str, Any]) -> Mate:
    """One ``[mates.<name>]`` table as a Mate."""
    def number(key: str) -> Optional[float]:
        try:
            return float(entry[key]) if key in entry else None
        except (TypeError, ValueError):
            raise MateError(f"mate {name}: {key} must be a number, got {entry[key]!r}") from None

    try:
        window = [float(v) for v in entry["window"]] if "window" in entry else None
    except (TypeError, ValueError):
        raise MateError(f"mate {name}: window must be x0,y0,z0,x1,y1,z1, got {entry['window']!r}") from None
    mate = Mate(name=name, window=window, nominal_mm=number("nominal_mm"), tol_mm=number("tol_mm"),
                parts=list(entry["parts"]) if "parts" in entry else None,
                counterpart=entry.get("counterpart"), screw=screw_of(name, entry),
                dimensions=dict(entry.get("dimensions") or {}))
    if mate.window is not None:
        if len(mate.window) != 6 or not all(math.isfinite(v) for v in mate.window):
            raise MateError(f"mate {name}: window must be x0,y0,z0,x1,y1,z1")
        try:
            box(mate.window, f"mate {name}: window")
        except BadValue as e:
            raise MateError(str(e)) from None
    for key in ("axis", "rim_plane", "key_line"):
        if key in entry:
            setattr(mate, key, _datum(name, key, entry[key]))
    if "insertion" in entry:
        mate.insertion = _vector(name, "insertion", entry["insertion"], unit=True)
    if (mate.rim_plane or mate.key_line) and mate.axis is None:
        raise MateError(f"mate {name}: rim_plane and key_line pose a body only with an axis")
    return mate


def read_table(where: Path) -> Dict[str, Any]:
    """The raw ``[mates]`` table of a toml file, or of the first maceff-agentcad.toml, job.toml
    or part.toml in a folder; empty, with a note on stderr, when there is none."""
    from maceff_agentcad.config import say_near_keys, tomllib
    from maceff_agentcad.textfile import read_toml
    if tomllib is None:
        return {}
    given = Path(where)
    candidates = [given] if given.is_file() else [given / n for n in _FILES]
    path = next((c for c in candidates if c.exists()), None)
    if path is None:
        print(f"maceff_agentcad: no {', '.join(_FILES)} under {given}; no mates read", file=sys.stderr)
        return {}
    data = read_toml(path)
    say_near_keys(path, data)
    return dict(data.get("mates") or {})


def load(where: Path) -> Dict[str, Mate]:
    """Every mate declared at ``where``, parsed."""
    return {name: parse(name, entry) for name, entry in read_table(where).items()}


def load_all(folder: Path) -> Dict[str, Mate]:
    """Every mate declared in a folder's maceff-agentcad.toml, job.toml and part.toml together (the
    first declaration of a name, in that order, wins)."""
    found: Dict[str, Mate] = {}
    for fname in _FILES:
        path = Path(folder) / fname
        if path.is_file():
            for name, entry in read_table(path).items():
                found.setdefault(name, parse(name, entry))
    return found


def find(name: str, start: Path, max_up: int = 4) -> Optional[Tuple[Mate, Path]]:
    """The nearest declaration of mate ``name`` at or above ``start`` (a source file, a toml file or
    a folder): each folder's maceff-agentcad.toml, job.toml and part.toml in that order, walking up at
    most ``max_up`` folders. A part declares its own side of a mate beside its source, so the
    nearest declaration is that part's."""
    start = Path(start).absolute()                      # so the walk up does not end at the working folder
    if start.is_file() and start.suffix == ".toml":
        table = read_table(start)
        return (parse(name, table[name]), start) if name in table else None
    folder = start if start.is_dir() else start.parent
    for _ in range(max_up + 1):
        for fname in _FILES:
            path = folder / fname
            if path.is_file():
                table = read_table(path)
                if name in table:
                    return parse(name, table[name]), path
        if folder.parent == folder:
            break
        folder = folder.parent
    return None


def enclosing(name: str, declared_in: Path, max_up: int = 4) -> Optional[Tuple[Mate, Path]]:
    """The nearest declaration of ``name`` above the folder of ``declared_in``: an assembly's,
    which states the pair's window and nominal while each part states its own datums."""
    return find(name, Path(declared_in).parent.parent, max_up)


def pose_for(name: str, a_start: Path, b_start: Path) -> Dict[str, Any]:
    """Pose body B on body A through mate ``name``: each side's declaration is found from its own
    source (or the toml or folder given), and both must declare datums.

    Returns {matrix, notes, a: Mate, b: Mate, a_path, b_path}; a missing declaration or missing
    datums is a MateError that says what to declare, or to pose with ``--map`` instead."""
    found = {}
    for side, start in (("A", a_start), ("B", b_start)):
        hit = find(name, start)
        if hit is None:
            raise MateError(f"mate {name}: part {side} declares no [mates.{name}] at or above {start} "
                            f"(searched {', '.join(_FILES)}); declare its side there, or pose with --map")
        if not hit[0].has_datums:
            raise MateError(f"mate {name}: the declaration in {hit[1]} has no axis; datums pose a body "
                            f"(axis, then key_line and rim_plane), or pose with --map")
        found[side] = hit
    matrix, notes = pose_from_datums(found["A"][0], found["B"][0])
    return {"matrix": matrix, "notes": notes, "a": found["A"][0], "b": found["B"][0],
            "a_path": found["A"][1], "b_path": found["B"][1]}


# --- posing a body from declared datums ---------------------------------------------

def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(v):
    n = math.sqrt(_dot(v, v))
    return (v[0] / n, v[1] / n, v[2] / n)


def _frame(mate: Mate) -> Tuple[Vec, Vec, Vec, Vec, bool]:
    """(origin, x, y, z) of a mate's datum frame: z along the axis, x toward the key line
    (or a fixed perpendicular when none is declared, and the spin is then free)."""
    z = mate.axis.direction
    if mate.key_line is not None:
        k = mate.key_line.direction
        x = _sub(k, tuple(_dot(k, z) * c for c in z))
        if _dot(x, x) < 1e-12:
            raise MateError(f"mate {mate.name}: key_line is parallel to the axis")
        spin_fixed = True
    else:
        helper = (1.0, 0.0, 0.0) if abs(z[0]) < 0.9 else (0.0, 1.0, 0.0)
        x = _cross(helper, z)
        spin_fixed = False
    x = _unit(x)
    y = _cross(z, x)
    return mate.axis.point, x, y, z, spin_fixed


def pose_from_datums(a: Mate, b: Mate) -> Tuple[List[List[float]], List[str]]:
    """A 4x4 transform (row-major) that places body B so its mate's datums meet A's:
    axis onto axis, key line onto key line about it, rim plane onto rim plane along it."""
    if not (a.has_datums and b.has_datums):
        raise MateError(f"mates {a.name}/{b.name}: both need an axis to pose from datums")
    oa, xa, ya, za, fixed_a = _frame(a)
    ob, xb, yb, zb, fixed_b = _frame(b)
    # rotation R = Fa * Fb^T (columns are the frame axes)
    fa = (xa, ya, za)
    fb = (xb, yb, zb)
    rot = [[sum(fa[k][i] * fb[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
    det = (rot[0][0] * (rot[1][1] * rot[2][2] - rot[1][2] * rot[2][1])
           - rot[0][1] * (rot[1][0] * rot[2][2] - rot[1][2] * rot[2][0])
           + rot[0][2] * (rot[1][0] * rot[2][1] - rot[1][1] * rot[2][0]))
    if abs(det - 1.0) > 1e-9:
        raise MateError(f"mates {a.name}/{b.name}: the datum frames give an improper rotation (det {det:.6g})")

    def apply(p):
        return tuple(sum(rot[i][j] * p[j] for j in range(3)) for i in range(3))

    rb = apply(ob)
    t = _sub(oa, rb)
    notes = []
    if a.rim_plane is not None and b.rim_plane is not None:
        rim_b = tuple(c + d for c, d in zip(apply(b.rim_plane.point), t))
        shift = _dot(_sub(a.rim_plane.point, rim_b), za)
        t = tuple(c + shift * d for c, d in zip(t, za))
    else:
        notes.append("no rim planes on both sides: the position along the axis is the axis points'")
    if not (fixed_a and fixed_b):
        notes.append("no key line on both sides: the spin about the axis is free (a fixed choice was made)")
    matrix = [rot[0] + [t[0]], rot[1] + [t[1]], rot[2] + [t[2]], [0.0, 0.0, 0.0, 1.0]]
    return matrix, notes


def map_transform(axis: str = "z", spin_deg: float = 0.0, offset: Sequence[float] = (0.0, 0.0, 0.0)) -> List[List[float]]:
    """The 4x4 transform of ``fit --map``: a rotation of ``spin_deg`` about the named axis,
    then a translation by ``offset`` (the same order ``fit``'s offset and spin use)."""
    c, s = math.cos(math.radians(spin_deg)), math.sin(math.radians(spin_deg))
    rot = {"x": [[1, 0, 0], [0, c, -s], [0, s, c]],
           "y": [[c, 0, s], [0, 1, 0], [-s, 0, c]],
           "z": [[c, -s, 0], [s, c, 0], [0, 0, 1]]}.get(axis.lower())
    if rot is None:
        raise MateError(f"--map axis must be x, y or z, got {axis!r}")
    ox, oy, oz = (float(v) for v in offset)
    return [rot[0] + [ox], rot[1] + [oy], rot[2] + [oz], [0.0, 0.0, 0.0, 1.0]]
