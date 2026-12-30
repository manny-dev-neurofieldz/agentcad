"""VARIANTS: a parameter swept over the values given, each built and measured, and a sweep that moves nothing refused.

Knobs asks whether a parameter matters, by one step either side of its base. A sweep asks how it matters: the
program is built at each value of one parameter, every build is measured the same six ways (volume, area,
bounding-box size, solid count, centroid, the inertia tensor about the centroid (moments and products); maceff_agentcad.knobs), and each measure is
read along the sweep: does it move at all, and does it move one way (rising or falling with the parameter) or not.

A sweep in which no measure moves is refused: every value builds the same part, so exporting or printing the
variants would make copies. Values that build the same part as another value are named, so a clamp or a branch
that swallows part of the range is seen before anything is printed. The record is schema
``maceff_agentcad.variants/1``.
"""
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCHEMA = "maceff_agentcad.variants/1"
MEASURES = ("volume", "area", "size", "solids", "centroid", "inertia")


def parse_sweep(spec: str) -> Tuple[str, List[str]]:
    """``NAME=V1,V2,...`` as (name, [values as typed]); at least two values, none repeated."""
    name, _, text = spec.partition("=")
    name = name.strip()
    values = [v.strip() for v in text.split(",") if v.strip()]
    if not name.isidentifier() or not values:
        raise ValueError(f"--sweep {spec!r}: expected NAME=V1,V2,... (for example wall=1.2,1.6,2.0)")
    if len(values) < 2:
        raise ValueError(f"--sweep {spec!r}: a sweep needs two values or more")
    if len(set(values)) != len(values):
        raise ValueError(f"--sweep {spec!r}: a value is given twice")
    return name, values


def _vectors(run: Dict[str, Any], measure: str) -> List[float]:
    """A measure of one run as a list of numbers (scalars as one)."""
    if measure == "size":
        return list(run["bbox_size"])
    if measure in ("centroid", "inertia"):
        return list(run.get(measure) or [])
    return [float(run[measure])]


def _same(a: List[float], b: List[float], ref: List[float], measure: str, size: float) -> bool:
    if len(a) != len(b):
        return False
    iscale = max([abs(x) for x in ref[:3]] + [1.0])           # the inertia tensor's own scale, its largest moment
    for x, y, r in zip(a, b, ref):
        tol = (1e-6 * size if measure == "centroid" else 1e-6 * iscale if measure == "inertia"
               else 1e-6 * max(1.0, abs(r)))
        if abs(x - y) > tol:
            return False
    return True


def _trend(values: List[float], series: List[List[float]], measure: str, size: float) -> str:
    """How a measure moves along the sweep: 'does not move', 'rises', 'falls' (per component, all one way) or
    'moves, not one way'."""
    ref = series[0]
    if all(_same(s, ref, ref, measure, size) for s in series[1:]):
        return "does not move"
    order = sorted(range(len(values)), key=lambda i: values[i])
    ups = downs = 0
    for comp in range(len(ref)):
        seq = [series[i][comp] for i in order]
        steps = [b - a for a, b in zip(seq, seq[1:])]
        tol = (1e-6 * size if measure == "centroid" else 1e-6 * max(1.0, abs(ref[comp])))
        steps = [d for d in steps if abs(d) > tol]
        if not steps:
            continue
        if all(d > 0 for d in steps):
            ups += 1
        elif all(d < 0 for d in steps):
            downs += 1
        else:
            return "moves, not one way"
    if ups and not downs:
        return "rises"
    if downs and not ups:
        return "falls"
    return "moves, one way per component"


def sweep(source: Path, spec: str, defines: Optional[Dict[str, str]] = None,
          measures: Sequence[str] = MEASURES) -> Dict[str, Any]:
    """Build ``source`` at each value of the swept parameter and measure each build."""
    from maceff_agentcad.engines.build123d_worker import _execute
    from maceff_agentcad.probe import naming_the_line
    from maceff_agentcad.knobs import _base_values, _build

    source = Path(source)
    if source.suffix.lower() != ".py":
        raise ValueError(f"{source}: variants builds a build123d program with a build(**params) function")
    name, texts = parse_sweep(spec)
    unknown = [m for m in measures if m not in MEASURES]
    if unknown:
        raise ValueError(f"--measure {unknown[0]}: the measures are {', '.join(MEASURES)}")
    defines = dict(defines or {})
    if name in defines:
        raise ValueError(f"-D {name}: the swept parameter is set by --sweep, not -D")
    with naming_the_line(str(source.absolute())):
        build = _execute(str(source)).get("build")
    if not callable(build):
        raise ValueError(f"{source}: a sweep needs a parametric build(**params); this source defines none")
    try:
        numbers = [float(t) for t in texts]
    except ValueError:
        numbers = [math.nan]
    if not all(math.isfinite(v) for v in numbers):
        raise ValueError(f"--sweep {spec!r}: every value is a number")
    _base_values(build, [name], {name: texts[0], **defines})       # the parameter exists and is a number
    runs = [{"value": numbers[i], "as_typed": texts[i], **_build(source, {**defines, name: texts[i]})}
            for i in range(len(texts))]
    built = [r for r in runs if r["ok"]]
    res: Dict[str, Any] = {"schema": SCHEMA, "source": str(source), "defines": defines, "parameter": name,
                           "measures": list(measures), "runs": runs, "trends": {}, "same_part": [], "moves": False}
    if len(built) < 2:
        res["verdict"] = "too few builds"
        return res
    size = max(max(r["bbox_size"]) for r in built) or 1.0
    vals = [r["value"] for r in built]
    for m in measures:
        series = [_vectors(r, m) for r in built]
        if any(not s for s in series):
            res["trends"][m] = "not measured"
            continue
        res["trends"][m] = _trend(vals, series, m, size)
    res["moves"] = any(t not in ("does not move", "not measured") for t in res["trends"].values())
    for i, a in enumerate(built):
        for b in built[i + 1:]:
            if all(_same(_vectors(a, m), _vectors(b, m), _vectors(a, m), m, size) for m in MEASURES
                   if _vectors(a, m) and _vectors(b, m)):
                res["same_part"].append([a["as_typed"], b["as_typed"]])
    res["verdict"] = "moves" if res["moves"] else "does not move"
    return res


def _row(r: Dict[str, Any], measures: Sequence[str]) -> str:
    if not r["ok"]:
        return f"  {r['as_typed']}: does not build ({r['error']})"
    cells = []
    fmt = lambda xs: " ".join(f"{(x if abs(x) > 1e-9 else 0.0):.4g}" for x in xs)      # numerical noise prints as 0
    for m in measures:
        if m == "volume":
            cells.append(f"volume {r['volume']:.6g}")
        elif m == "area":
            cells.append(f"area {r['area']:.6g}")
        elif m == "size":
            cells.append(f"size {fmt(r['bbox_size'])}")
        elif m == "solids":
            cells.append(f"solids {r['solids']}")
        elif m == "centroid":
            cells.append(f"centroid {fmt(r['centroid'])}")
        elif m == "inertia" and r.get("inertia"):
            cells.append(f"inertia {fmt(r['inertia'])}")
    return f"  {r['as_typed']}: " + ", ".join(cells)


def _bodies(res: Dict[str, Any]) -> str:
    """Which values give how many bodies: ``1 at 5, 10; 2 at 22: ...``."""
    at: Dict[int, List[str]] = {}
    for r in res["runs"]:
        if r["ok"]:
            at.setdefault(r["solids"], []).append(r["as_typed"])
    said = "; ".join(f"{n} at {', '.join(values)}" for n, values in sorted(at.items()))
    return f"{said}: the part is not the same number of bodies at every value"


def render(res: Dict[str, Any]) -> List[str]:
    out = [f"{res['source']}: {res['parameter']} swept over {len(res['runs'])} values"]
    out += [_row(r, res["measures"]) for r in res["runs"]]
    if res["verdict"] == "too few builds":
        out.append("TOO FEW BUILDS: fewer than two values build, so nothing can be compared")
        return out
    for m, t in res["trends"].items():
        if m == "solids" and t not in ("does not move", "not measured"):       # a count is told, not a direction
            t = _bodies(res)
        out.append(f"{m}: {t}")
    for a, b in res["same_part"]:
        out.append(f"SAME PART: {res['parameter']}={a} and {res['parameter']}={b} build the same part by every measure")
    if not res["moves"]:
        out.append(f"DOES NOT MOVE: every value of {res['parameter']} builds the same part by "
                   f"{', '.join(res['measures'])}; exporting the variants would make copies")
    return out
