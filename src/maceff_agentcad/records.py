"""Records: the structured fields of part and job records, read and checked.

A library is a folder of record files: a ``part.toml`` in each part's folder, a ``job.toml`` in each
print job's folder, the print manifests maceff-agentcad writes into a project's ``exports/`` folder, and
optionally a ``catalog.toml`` at the top that lists parts which have no folder yet. Most of a record
is prose for people. A few fields are structured, so that tools can rely on them:

* a part's ``[identity] slug``, ``[status] state`` and the slugs under ``[relations]``;
* a part's fit records, ``[fit.<mate>]``: when the fit was measured (``recorded``), the other part
  (``counterpart``), the verdict, and optionally a snapshot of each source it measured;
* a job's ``[job] date`` (the day it was staged) and ``planned`` (the day it should print), each
  ``[[item]]``'s ``part`` and ``quantity``, what was measured on the print (``[[item.measured]]``), and the ``[outcome]``'s ``date_printed`` and ``verdict``.

This module reads those fields into one model and checks them: types, enumerations, dates, and the
references between records (a job's part, a fit's counterpart, a fit recorded on both sides). It
never edits a record. What the fields are for (owed work: a fit to re-run after its sources changed,
a print past its planned date, a verdict to record) is derived from the model, not stored in it.
"""

import json
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Union

from maceff_agentcad.nearkeys import near
from maceff_agentcad.textfile import read_toml

#: A part's ``[status] state``; ``candidate``: known to exist, its files not yet in the library.
PART_STATES = ("candidate", "draft", "print-tested", "validated", "superseded")
#: What to do where no size was measured yet.
MEASURE_FIRST = ("to get some, print and measure a small part made for it: examples/size_coupon in the maceff-agentcad "
                 "repository, with a record to fill in")
#: A fit's verdict, in the words ``maceff_agentcad fit`` writes.
FIT_VERDICTS = ("pass", "fail", "unmeasured", "measured")
#: A job's (or an item's) verdict. ``pending``: printed, not judged yet; ``cancelled``: never printed.
JOB_VERDICTS = ("success", "partial", "failed", "pending", "cancelled")
#: The verdicts that say a print happened.
PRINTED_VERDICTS = ("success", "partial", "failed", "pending")
#: What a size measured on a print is of: a ``hole`` (or a slot: what something goes into), the ``outside`` across the
#: layers' plane (a peg, a width), or a ``height`` up through the layers. A printer misses each by its own amount.
MEASURED_KINDS = ("hole", "outside", "height")
#: The record files a library holds.
PART_FILE, JOB_FILE, CATALOG_FILE = "part.toml", "job.toml", "catalog.toml"
SCHEMA = "maceff_agentcad.records/1"

_SHA256 = re.compile(r"^[0-9a-f]{64}$")

When = Union[date, datetime]


def parse_when(value: Any) -> Optional[When]:
    """A date or a date and time from a TOML value: a native TOML date or date-time, or a string in
    ISO form (``2026-09-16``, ``2026-09-16T23:28``, ``2026-09-16 23:28``). None when it is not one."""
    if isinstance(value, (date, datetime)):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        return date.fromisoformat(text) if len(text) == 10 else datetime.fromisoformat(text)
    except ValueError:
        return None


def day_of(when: Optional[When]) -> Optional[date]:
    return when.date() if isinstance(when, datetime) else when


@dataclass
class Problem:
    severity: str              # error | warning
    path: str                  # the record file, relative to the checked folder
    key: str                   # where in the file, e.g. "[outcome] verdict"
    message: str

    def line(self) -> str:
        return f"{self.path} {self.key}: {self.message}"


@dataclass
class Fit:
    part: str                  # the part whose record holds it
    counterpart: str           # the other part
    name: str                  # the mate's name (the table name in a part record)
    recorded: Optional[str]    # ISO date or date and time
    verdict: str
    snapshots: List[Dict[str, Any]]
    path: str                  # the record file
    origin: str                # "part" (a part.toml table) or "manifest" (written by maceff_agentcad fit)
    sides: List[str] = field(default_factory=list)     # both parts, sorted, as a manifest's record names them


@dataclass
class Measured:
    what: str                  # which size, in words: "middle hole"
    kind: str                  # hole | outside | height
    designed_mm: float
    readings_mm: List[float]   # as read off the print, one or several


@dataclass
class Item:
    part: str
    quantity: Optional[int]
    verdict: Optional[str]
    measured: List[Measured] = field(default_factory=list)


@dataclass
class Job:
    slug: str                  # the job folder's name
    path: str
    staged: Optional[str]      # [job] date
    planned: Optional[str]
    printed: Optional[str]     # [outcome] date_printed
    verdict: Optional[str]
    items: List[Item]
    printer: str = ""          # [job] printer and material, as the record words them
    material: str = ""
    xy_size_compensation: Optional[float] = None    # [job], what the slicer moved each wall by; None: not said


@dataclass
class Part:
    slug: str
    path: str
    state: Optional[str]
    mates_with: List[str]
    supersedes: List[str]
    superseded_by: str
    fits: List[str]            # the names of its fit records


@dataclass
class Records:
    root: str
    parts: List[Part] = field(default_factory=list)
    jobs: List[Job] = field(default_factory=list)
    fits: List[Fit] = field(default_factory=list)
    catalog: List[str] = field(default_factory=list)        # slugs a catalog lists without a part record
    problems: List[Problem] = field(default_factory=list)
    alone: bool = False        # one record file read alone: references to other records are not checked

    def errors(self) -> List[Problem]:
        return [p for p in self.problems if p.severity == "error"]

    def warnings(self) -> List[Problem]:
        return [p for p in self.problems if p.severity == "warning"]

    def to_dict(self) -> Dict[str, Any]:
        return {"schema": SCHEMA, "root": self.root,
                "counts": {"parts": len(self.parts), "jobs": len(self.jobs), "fits": len(self.fits),
                           "catalog_only": len(self.catalog), "errors": len(self.errors()),
                           "warnings": len(self.warnings())},
                "parts": [asdict(p) for p in self.parts], "jobs": [asdict(j) for j in self.jobs],
                "fits": [asdict(f) for f in self.fits], "catalog_only": list(self.catalog),
                "references_checked": not self.alone, "problems": [asdict(p) for p in self.problems]}

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, default=str)        # a snapshot can carry a TOML date


def _iso(when: Optional[When]) -> Optional[str]:
    return when.isoformat() if when is not None else None


def _skipped(path: Path, root: Path) -> bool:
    """Folders whose names begin with ``_`` or ``.`` hold templates, tools and caches, not records."""
    return any(part.startswith(("_", ".")) for part in path.relative_to(root).parts[:-1])


def _files(root: Path, name: str) -> List[Path]:
    return sorted(p for p in root.rglob(name) if p.is_file() and not _skipped(p, root))


class _Reader:
    def __init__(self, root: Path):
        self.root = root
        self.out = Records(root=str(root))
        self.known: Dict[str, Path] = {}         # part slug -> its record file

    def rel(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.root))
        except ValueError:
            try:
                return str(Path(path).resolve().relative_to(self.root.resolve()))
            except ValueError:
                return str(path)

    def problem(self, severity: str, path: Path, key: str, message: str) -> None:
        self.out.problems.append(Problem(severity, self.rel(path), key, message))

    def load(self, path: Path) -> Optional[Dict[str, Any]]:
        try:
            data = read_toml(path)
        except Exception as e:  # a record that is not TOML says why; the others are still read
            self.problem("error", path, "(file)", str(e).removeprefix(f"{path}: "))
            return None
        for line in near(data):
            key, _, meant = line.partition(" is not read; ")
            self.problem("warning", path, key, f"is not read; {meant}")
        return data

    def table(self, path: Path, data: Dict[str, Any], name: str) -> Dict[str, Any]:
        """A record's ``[name]`` table; empty, with an error, when the record has something else by that name."""
        value = data.get(name)
        if value is None or isinstance(value, dict):
            return value or {}
        self.problem("error", path, f"[{name}]", f"is a table, [{name}] on a line of its own with its fields below; "
                                                 f"the record has {_short(value)!r}")
        return {}

    def when(self, path: Path, key: str, table: Dict[str, Any], name: str) -> Optional[When]:
        """The date in an optional field, None when it is empty or (with an error) no date."""
        value = table.get(name)
        if value in (None, ""):
            return None
        found = parse_when(value)
        if found is None:
            self.problem("error", path, key, f"{_said(value)} is not a date (YYYY-MM-DD)")
        return found

    # --- parts --------------------------------------------------------------------------------

    def read_part(self, path: Path, data: Dict[str, Any]) -> None:
        identity = self.table(path, data, "identity")
        slug = identity.get("slug")
        if not isinstance(slug, str) or not slug.strip():
            self.problem("error", path, "[identity] slug", "a part record names its slug")
            slug = path.parent.name
        elif slug != path.parent.name:
            self.problem("warning", path, "[identity] slug",
                         f"{slug!r} differs from the folder name {path.parent.name!r}")
        if slug in self.known:
            self.problem("error", path, "[identity] slug",
                         f"{slug!r} is also the slug of {self.rel(self.known[slug])}")
            return
        self.known[slug] = path
        status = self.table(path, data, "status")
        state = status.get("state")
        if state is not None and state not in PART_STATES:
            self.problem("error", path, "[status] state", f"{state!r} is not one of {', '.join(PART_STATES)}")
        relations = self.table(path, data, "relations")
        lists = {}
        for key in ("mates_with", "supersedes"):
            value = relations.get(key, [])
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                self.problem("error", path, f"[relations] {key}", "must be a list of part slugs")
                value = []
            lists[key] = value
        superseded_by = relations.get("superseded_by", "")
        if not isinstance(superseded_by, str):
            self.problem("error", path, "[relations] superseded_by", "is a part slug, or empty")
            superseded_by = ""
        fits = data.get("fit") or {}
        if not isinstance(fits, dict):
            self.problem("error", path, "[fit]", "fit records are tables, [fit.<mate>]")
            fits = {}
        self.out.parts.append(Part(slug, self.rel(path), state if isinstance(state, str) else None,
                                   lists["mates_with"], lists["supersedes"], superseded_by, sorted(fits)))
        for name, table in sorted(fits.items()):
            self.read_part_fit(path, slug, name, table)

    def read_part_fit(self, path: Path, slug: str, name: str, table: Any) -> None:
        key = f"[fit.{name}]"
        if not isinstance(table, dict):
            self.problem("error", path, key, "a fit record is a table")
            return
        recorded = parse_when(table.get("recorded"))
        if "recorded" not in table:
            self.problem("error", path, f"{key} recorded", "a fit record says when it was measured "
                                                            "(recorded = YYYY-MM-DDTHH:MM)")
        elif recorded is None:
            self.problem("error", path, f"{key} recorded", f"{_said(table['recorded'])} is not a date or a date and time")
        counterpart = table.get("counterpart")
        if not isinstance(counterpart, str) or not counterpart.strip():
            self.problem("error", path, f"{key} counterpart", "a fit record names the other part's slug")
            counterpart = ""
        elif counterpart == slug:
            self.problem("error", path, f"{key} counterpart", "a part does not fit itself")
        verdict = table.get("verdict")
        if verdict not in FIT_VERDICTS:
            self.problem("error", path, f"{key} verdict",
                         ("missing" if verdict is None else f"{_short(verdict)!r} is not")
                         + f" one of {', '.join(FIT_VERDICTS)}; a sentence about the fit belongs in verdict_note")
            verdict = verdict if isinstance(verdict, str) else ""
        snapshots = self.snapshots(path, f"{key} snapshots", table.get("snapshots", []), path.parent)
        self.out.fits.append(Fit(slug, counterpart, name, _iso(recorded), verdict, snapshots,
                                 self.rel(path), "part"))

    def snapshots(self, path: Path, key: str, value: Any, base: Path) -> List[Dict[str, Any]]:
        if not isinstance(value, list):
            self.problem("error", path, key, "is a list of {path, sha256} tables")
            return []
        out = []
        for i, snap in enumerate(value):
            if not isinstance(snap, dict) or not isinstance(snap.get("path"), str):
                self.problem("error", path, f"{key}[{i}]", "names the measured file: {path = ..., sha256 = ...}")
                continue
            digest = snap.get("sha256")
            target = (base / snap["path"]).resolve()
            if not isinstance(digest, str) or not _SHA256.match(digest):
                self.problem("error", path, f"{key}[{i}] sha256",
                             "is the file's SHA-256 as 64 lower-case hex digits")
            elif not target.is_file():
                self.problem("warning", path, f"{key}[{i}] path",
                             f"{snap['path']} is not there: the source the fit measured has moved or gone")
            # the same file named from the checked folder, whatever folder the record names it from
            out.append(dict(snap, file=self.rel(target)))
        return out

    # --- manifests (fit records maceff-agentcad wrote) -----------------------------------------------------

    def read_manifest(self, path: Path) -> None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            self.problem("error", path, "(file)", f"not readable as JSON: {e}")
            return
        if not isinstance(data, dict):
            self.problem("error", path, "(file)", "a print manifest is a JSON object")
            return
        own = str(data.get("project_name") or path.parent.parent.name)
        fits = data.get("fit") or []
        if not isinstance(fits, list):
            self.problem("error", path, "fit", "is a list of fit records")
            fits = []
        for i, rec in enumerate(fits):
            key = f"fit[{i}]"
            if not isinstance(rec, dict):
                self.problem("error", path, key, "a fit record is an object")
                continue
            recorded = parse_when(rec.get("recorded"))
            if recorded is None:
                self.problem("error", path, f"{key} recorded", "missing, or not a date and time")
            verdict = rec.get("verdict")
            if verdict not in FIT_VERDICTS:
                self.problem("error", path, f"{key} verdict", f"{_short(verdict)!r} is not one of {', '.join(FIT_VERDICTS)}")
            listed = [{"path": snap["source"], "sha256": snap.get("sha256"),
                       **({"params": snap["params"]} if "params" in snap else {})}
                      for snap in _files_measured(rec)]
            snaps = self.snapshots(path, f"{key} snapshots", listed, path.parent.parent)
            counterpart = self.other_side(rec, path.parent.parent)
            self.out.fits.append(Fit(own, counterpart, str(rec.get("mate") or ""), _iso(recorded),
                                     verdict if isinstance(verdict, str) else "", snaps, self.rel(path), "manifest",
                                     self.sides(rec, path.parent.parent)))

    def name_of(self, source: Path) -> str:
        """What the part a file belongs to is called: the slug of the part record at or above it, else the name of
        its project's folder, else the file's own name."""
        from maceff_agentcad.fit import project_of
        above = [folder for folder in source.parents]
        slugs = {os.path.realpath(p.parent): slug for slug, p in self.known.items()}
        project = project_of(source) if source.exists() else None
        for folder in above:
            if str(folder) in slugs:
                return slugs[str(folder)]
            if folder == project:
                return project.name
        return source.stem

    def other_side(self, rec: Dict[str, Any], project: Path) -> str:
        """The part a manifest's fit record was measured against: the side whose source is not in this project."""
        for side in ("a", "b"):
            source = _side(rec, side, project)
            if source and project.resolve() not in source.parents:
                return self.name_of(source)
        return ""

    def sides(self, rec: Dict[str, Any], project: Path) -> List[str]:
        """The two parts of a manifest's fit record, whichever project holds it: an assembly's manifest names a
        fit between two of its parts, and two parts can come from one program by its ``part`` parameter."""
        sources = [_side(rec, side, project) for side in ("a", "b")]
        if not all(sources):
            return []
        names = [self.name_of(source) for source in sources]
        if names[0] == names[1]:
            defines = [rec.get(f"{side}_defines") for side in ("a", "b")]
            parts = [d.get("part") if isinstance(d, dict) else None for d in defines]
            names = [str(part or source.stem) for part, source in zip(parts, sources)]
        return sorted(names)

    # --- jobs ---------------------------------------------------------------------------------

    def read_job(self, path: Path, data: Dict[str, Any]) -> None:
        job = self.table(path, data, "job")
        staged = parse_when(job.get("date"))
        if "date" not in job:
            self.problem("error", path, "[job] date", "a job record says the day it was staged (date = YYYY-MM-DD)")
        elif staged is None:
            self.problem("error", path, "[job] date", f"{_said(job['date'])} is not a date (YYYY-MM-DD)")
        planned = self.when(path, "[job] planned", job, "planned")
        outcome = self.table(path, data, "outcome")
        printed = self.when(path, "[outcome] date_printed", outcome, "date_printed")
        dated = outcome.get("date_printed") not in (None, "")        # a day is written there, readable or not
        verdict = self.verdict(path, "[outcome] verdict", outcome.get("verdict"), dated)
        if printed is not None and staged is not None and day_of(printed) < day_of(staged):
            self.problem("warning", path, "[outcome] date_printed",
                         f"{_iso(printed)} is before the day the job was staged ({_iso(staged)})")
        items = data.get("item") or []
        if isinstance(items, dict):
            self.problem("error", path, "[item]", "is written with two brackets, [[item]], once for each part it prints")
            items = [items]
        elif not isinstance(items, list) or not items:
            self.problem("error", path, "[[item]]", "a job record lists what it prints, one [[item]] per part")
            items = []
        parsed = []
        for i, item in enumerate(items):
            key = f"[[item]] {i + 1}"
            if not isinstance(item, dict):
                self.problem("error", path, key, "an item is a table")
                continue
            part = item.get("part")
            if not isinstance(part, str) or not part.strip():
                self.problem("error", path, f"{key} part", "an item names the part it prints, by slug")
                part = ""
            quantity = item.get("quantity")
            if quantity is not None and (not isinstance(quantity, int) or isinstance(quantity, bool) or quantity < 1):
                self.problem("error", path, f"{key} quantity", f"{quantity!r} is not a whole number of at least 1")
                quantity = None
            stl = item.get("stl")
            if isinstance(stl, str) and stl and not (path.parent / stl).is_file():
                self.problem("warning", path, f"{key} stl", f"{stl} is not in the job folder")
            parsed.append(Item(part, quantity, self.verdict(path, f"{key} verdict", item.get("verdict"), dated),
                               self.measured(path, key, item.get("measured"), dated)))
        xy = job.get("xy_size_compensation")
        if xy in (None, ""):                       # empty, as a template leaves it: not said
            xy = None
        elif isinstance(xy, bool) or not isinstance(xy, (int, float)) or not abs(xy) < 2:
            self.problem("error", path, "[job] xy_size_compensation", f"{_short(xy)!r} is not what the slicer moved each wall by, in mm")
            xy = None
        summed = sum_verdicts([i.verdict for i in parsed])
        if verdict and summed and verdict != summed:
            self.problem("warning", path, "[outcome] verdict",
                         f"{verdict!r}, but its items' verdicts sum to {summed!r}")
        self.out.jobs.append(Job(path.parent.name, self.rel(path), _iso(staged), _iso(planned), _iso(printed),
                                 verdict, parsed, *(str(job.get(k) or "").strip() for k in ("printer", "material")),
                                 None if xy is None else float(xy)))

    def measured(self, path: Path, item: str, value: Any, dated: bool) -> List[Measured]:
        """The sizes read off an item's prints, ``[[item.measured]]``; one that can't be read is a problem and left out."""
        if value is None:
            return []
        if not isinstance(value, list):
            self.problem("error", path, f"{item} measured", "is written with two brackets, [[item.measured]], once for each size")
            value = [value]
        if value and not dated:
            self.problem("error", path, f"{item} measured", "a size measured on a print, but [outcome] date_printed is empty")
        out = []
        for n, row in enumerate(value, 1):
            key = f"{item} measured {n}"
            if not isinstance(row, dict):
                self.problem("error", path, key, "a measured size is a table")
                continue
            what, kind, designed, read = (row.get(k) for k in ("what", "kind", "designed_mm", "measured_mm"))
            read = read if isinstance(read, list) else [read]
            slips = []
            if not isinstance(what, str) or not what.strip():
                slips.append(("what", "says in words which size was measured"))
            if kind not in MEASURED_KINDS:
                slips.append(("kind", ("missing" if kind is None else f"{_short(kind)!r} is not") + f" one of {', '.join(MEASURED_KINDS)}"
                               " (a peg or a width is an outside, a slot a hole)"))
            if not _length(designed):
                slips.append(("designed_mm", "is the size in the design, a number of mm over 0"))
            if not read or not all(map(_length, read)):
                slips.append(("measured_mm", "is what was read off the print, a number of mm over 0 or a list of them"))
            for name, message in slips:
                self.problem("error", path, f"{key} {name}", message)
            if slips:
                continue
            far = max(read, key=lambda r: abs(r - designed))
            if abs(far - designed) > max(1.0, 0.1 * designed):
                self.problem("warning", path, f"{key} measured_mm", f"{far:g} is far from the {designed:g} designed: a slip, or another size?")
            out.append(Measured(what.strip(), kind, float(designed), [float(r) for r in read]))
        return out

    def verdict(self, path: Path, key: str, value: Any, dated: bool) -> Optional[str]:
        if value is None or value == "":          # an empty verdict, as a template leaves it, is no verdict
            return None
        if value not in JOB_VERDICTS:
            self.problem("error", path, key, f"{_short(value)!r} is not one of {', '.join(JOB_VERDICTS)}; "
                                             "a sentence about the print belongs in result")
            return None
        if value in PRINTED_VERDICTS and not dated:
            self.problem("error", path, key, f"{value!r} says the job printed, but [outcome] date_printed is empty")
        if value == "cancelled" and dated:
            self.problem("error", path, key, "'cancelled' says the job never printed, but it has a date_printed")
        return value

    # --- references between records -------------------------------------------------------------

    def cross_check(self) -> None:
        known = set(self.known) | set(self.out.catalog)
        for part in self.out.parts:
            path = self.root / part.path
            for key, slugs in (("mates_with", part.mates_with), ("supersedes", part.supersedes),
                               ("superseded_by", [part.superseded_by] if part.superseded_by else [])):
                for slug in slugs:
                    if slug not in known:
                        self.problem("warning", path, f"[relations] {key}", f"{slug!r} is not a part this library knows")
        by_part: Dict[str, List[Fit]] = {}
        for fit in self.out.fits:
            by_part.setdefault(fit.part, []).append(fit)
        for fit in self.out.fits:
            if fit.origin != "part" or not fit.counterpart:
                continue
            path = self.root / fit.path
            if fit.counterpart not in known:
                self.problem("warning", path, f"[fit.{fit.name}] counterpart",
                             f"{fit.counterpart!r} is not a part this library knows")
            elif fit.counterpart in self.known and not any(f.counterpart == fit.part for f in by_part.get(fit.counterpart, [])):
                self.problem("warning", path, f"[fit.{fit.name}]",
                             f"recorded on this side only: {self.rel(self.known[fit.counterpart])} has no fit "
                             f"record with counterpart {fit.part!r}")
        first: Dict[str, Job] = {}
        for job in self.out.jobs:
            path = self.root / job.path
            if first.setdefault(job.slug, job) is not job:
                self.problem("warning", path, "(folder)", f"{first[job.slug].path} is a job of the same name: what is owed "
                                                          "is told apart by the job folder's name")
            for i, item in enumerate(job.items):
                if item.part and item.part not in known:
                    self.problem("warning", path, f"[[item]] {i + 1} part",
                                 f"{item.part!r} is not a part this library knows")


def sum_verdicts(verdicts: List[Optional[str]]) -> Optional[str]:
    """The verdict a job's items sum to, when every item has one: ``pending`` while any item is,
    the shared verdict when all agree, otherwise ``partial``. None when an item has no verdict."""
    if not verdicts or any(v is None for v in verdicts):
        return None
    if "pending" in verdicts:
        return "pending"
    return verdicts[0] if len(set(verdicts)) == 1 else "partial"


def misses(records: Records, printer: str = "", material: str = "") -> List[Dict[str, Any]]:
    """What the measured prints say of each printer and material: for holes, outsides and heights, by how much the
    print missed the design (``mean_mm``, positive where it came out larger, with the least and the greatest), and
    the sizes that say so. Prints sliced with another ``xy_size_compensation`` miss by another amount, so they are told
    apart (None: the job doesn't say). Several readings of one size count as their mean. ``printer`` and ``material`` narrow it,
    by the record's own words, whatever their case."""
    def same(a: str, b: str) -> bool:
        return " ".join(a.split()).casefold() == " ".join(b.split()).casefold()
    groups: Dict[Any, Dict[str, Any]] = {}
    names: Dict[Any, Any] = {}                     # one wording for a printer and material the records word in several
    for job in records.jobs:
        if (printer and not same(printer, job.printer)) or (material and not same(material, job.material)):
            continue
        for item in job.items:
            for m in item.measured:
                of = tuple(" ".join(w.split()).casefold() for w in (job.printer, job.material))
                name, stuff = names.setdefault(of, (job.printer, job.material))
                xy = job.xy_size_compensation
                group = groups.setdefault((*of, xy is not None, xy or 0.0, MEASURED_KINDS.index(m.kind)), {
                    "printer": name, "material": stuff, "xy_size_compensation": xy, "kind": m.kind, "sizes": []})
                read = sum(m.readings_mm) / len(m.readings_mm)
                group["sizes"].append({"job": job.slug, "printed": job.printed or "", "part": item.part, "what": m.what, "designed_mm": m.designed_mm,
                                       "measured_mm": read, "readings": len(m.readings_mm), "off_mm": read - m.designed_mm})
    out = []
    for _, group in sorted(groups.items()):
        off = [s["off_mm"] for s in group["sizes"]]
        out.append({**group, "mean_mm": sum(off) / len(off), "least_mm": min(off), "greatest_mm": max(off)})
    return out


def _compensated(xy: Optional[float]) -> str:
    return "that don't say their xy_size_compensation" if xy is None else f"sliced with xy_size_compensation {xy:g}"


def _printed_last(groups: Sequence[Mapping[str, Any]]) -> Optional[float]:
    """The ``xy_size_compensation`` of the print made last. Where prints with several values were made on that day, the time
    of day decides if all of them have it; a ``ValueError`` otherwise, since nothing in the records says which was last."""
    when: Dict[Optional[float], List[str]] = {}
    for g in groups:
        when.setdefault(g["xy_size_compensation"], []).extend(s["printed"] for s in g["sizes"])
    day = max(w[:10] for made in when.values() for w in made)
    that_day = {xy: [w for w in made if w[:10] == day] for xy, made in when.items() if any(w[:10] == day for w in made)}
    if len(that_day) > 1:
        last = {xy: max(made) for xy, made in that_day.items()}
        latest = [xy for xy, w in last.items() if w == max(last.values())]
        if len(latest) > 1 or any(len(w) <= 10 for made in that_day.values() for w in made):
            raise ValueError(f"prints {' and prints '.join(map(_compensated, that_day))} were all made on {day or 'no day named'}, and nothing says "
                             "which came last: give each its time ([outcome] date_printed = 2026-01-31T15:30:00), or name one print's job.toml")
        return latest[0]
    return next(iter(that_day))


def printed_change(where: Union[str, Path], printer: str = "", material: str = "") -> Dict[str, Any]:
    """What printing does to the gap between a hole and what goes into it, on each side, by the sizes measured on one
    printer's prints in one material: ``change_mm`` on average (negative: the gap closes), and from ``least_mm`` to
    ``greatest_mm`` when the worst hole meets the worst peg and the best the best. A hole or an outside that was never
    measured counts as printed true, and ``missing`` names it. Of prints sliced with several values of
    ``xy_size_compensation`` the ones printed last count; ``left_out`` is how many sizes the ``others`` have. A ``ValueError`` says what to choose or to measure."""
    records = load(place(str(where)))
    every, groups = misses(records), misses(records, printer, material)
    known = lambda gs: list(dict.fromkeys(  # noqa: E731
        f"{g['printer'] or 'no printer named'}, {g['material'] or 'no material named'}" for g in gs))
    if not every:
        raise ValueError(f"no job under {where} has a size measured on its print ([[item.measured]]); {MEASURE_FIRST}")
    if not groups:
        asked = " ".join(f"--{k} {v!r}" for k, v in (("printer", printer), ("material", material)) if v)
        raise ValueError(f"no size measured on a print with {asked}; there are: {'; '.join(known(every))}")
    if len(known(groups)) > 1:
        raise ValueError(f"sizes were measured on several kinds of print ({'; '.join(known(groups))}): "
                         "choose with --printer and --material")
    across = [g for g in groups if g["kind"] != "height"]
    if not across:
        raise ValueError(f"only heights were measured for {known(groups)[0]}: a gap takes a hole or an outside")
    last = _printed_last(across)
    by = {g["kind"]: g for g in across if g["xy_size_compensation"] == last}
    others: Dict[Optional[float], Dict[str, int]] = {}
    for g in across:
        if g["xy_size_compensation"] != last:
            others.setdefault(g["xy_size_compensation"], {"hole": 0, "outside": 0})[g["kind"]] = len(g["sizes"])
    true = {"mean_mm": 0.0, "least_mm": 0.0, "greatest_mm": 0.0, "sizes": []}
    hole, outside = by.get("hole", true), by.get("outside", true)
    return {"printer": groups[0]["printer"], "material": groups[0]["material"], "xy_size_compensation": last,
            "left_out": sum(n for counts in others.values() for n in counts.values()),
            "others": [{"xy_size_compensation": xy, **counts} for xy, counts in others.items()],
            "hole_mm": hole["mean_mm"], "outside_mm": outside["mean_mm"], "sizes": len(hole["sizes"]) + len(outside["sizes"]),
            "missing": [k for k in ("hole", "outside") if k not in by],
            "disagree": [k for k in ("hole", "outside") if k in by and disagree(by[k])],
            "change_mm": (hole["mean_mm"] - outside["mean_mm"]) / 2.0,          # a size is across: each side has half
            "least_mm": (hole["least_mm"] - outside["greatest_mm"]) / 2.0,
            "greatest_mm": (hole["greatest_mm"] - outside["least_mm"]) / 2.0}


def told_left_out(printed: Mapping[str, Any]) -> List[str]:
    """A line where sizes were left out because their prints were sliced with another compensation."""
    xy = printed.get("xy_size_compensation")
    return [f"  by the prints {_compensated(xy)}, the last printed; "
            f"{printed['left_out']} size(s) from prints with another are left out"] if printed.get("left_out") else []


def no_hole_measured(where: Union[str, Path], printed: Mapping[str, Any]) -> str:
    """Why a hole can't be corrected by these prints, and which others have holes measured."""
    have = [f"those {_compensated(o['xy_size_compensation'])} have {o['hole']}" for o in printed["others"] if o["hole"]]
    if have:
        return (f"the prints {_compensated(printed['xy_size_compensation'])}, the last printed under {where}, have no hole measured; "
                f"{'; '.join(have)}, but holes miss by another amount with another setting. Measure a hole on the last print")
    return f"no hole was measured under {where} on such a print; {MEASURE_FIRST}"


def disagree(group: Mapping[str, Any]) -> bool:
    """Whether a group's sizes missed by so different an amount that their mean is no guide to the next one: more than
    0.2 mm apart, or some clearly large and some small. A long size shrinks by more than a short one."""
    apart = group["greatest_mm"] - group["least_mm"]
    return apart > 0.2 + 1e-9 or (apart > 0.05 + 1e-9 and group["least_mm"] < 0 < group["greatest_mm"])


def _group_of(g: Mapping[str, Any]) -> Any:
    return g["printer"], g["material"], g.get("xy_size_compensation")


def whose(g: Mapping[str, Any]) -> str:
    """The prints a group or a ``printed_change`` is of, in words."""
    xy = g.get("xy_size_compensation")
    return (f"{g['printer'] or 'no printer named'}, {g['material'] or 'no material named'}"
            + ("" if xy is None else f", sliced with xy_size_compensation {xy:g}"))


def compensations(found: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """For each printer, material and setting in ``misses`` with two holes and two outsides measured that agree: the
    slicer setting that brings a gap between two printed parts out as drawn. PrusaSlicer's ``xy_size_compensation`` moves
    every wall outward by its value, so an outside grows by twice that and a hole shrinks by as much; a quarter of the
    difference between the two misses (``add``) leaves both with the same one (``hole_mm``, ``outside_mm``), which such a
    gap doesn't see. ``xy_size_compensation`` is the new value, where the jobs say what they were sliced with. ``worse``
    names what then misses by more than before: a hole for a bought screw is no better for it."""
    by: Dict[Any, Dict[str, Mapping[str, Any]]] = {}
    for g in found:
        by.setdefault(_group_of(g), {})[g["kind"]] = g
    out = []
    for (printer, material, was), kinds in by.items():
        hole, outside = kinds.get("hole"), kinds.get("outside")
        if not hole or not outside or any(len(g["sizes"]) < 2 or disagree(g) for g in (hole, outside)):
            continue
        add = round((hole["mean_mm"] - outside["mean_mm"]) / 4.0, 2)
        if add:
            left = {"hole": hole["mean_mm"] - 2 * add, "outside": outside["mean_mm"] + 2 * add}
            out.append({"printer": printer, "material": material, "was": was, "add": add,
                        "xy_size_compensation": None if was is None else round(was + add, 2) + 0.0,
                        "hole_mm": round(left["hole"], 3), "outside_mm": round(left["outside"], 3),
                        "worse": [k for k in left if abs(left[k]) > abs(kinds[k]["mean_mm"]) + 0.005]})
    return out


def _way(mm: float) -> str:
    off = round(mm, 2)
    return "as designed" if off == 0 else f"{abs(off):.2f} mm {'large' if off > 0 else 'small'}"


def _told_compensation(c: Mapping[str, Any]) -> str:
    setting = (f"{c['add']:+.2f} on PrusaSlicer's xy_size_compensation, added to what these prints had (not said: [job] xy_size_compensation)"
               if c["was"] is None else f"PrusaSlicer's xy_size_compensation at {c['xy_size_compensation']:g} instead of {c['was']:g}")
    line = (f"  a gap between two printed parts comes out as drawn with {setting}: holes then {_way(c['hole_mm'])}, "
            f"outsides {_way(c['outside_mm'])}. That, or sizes drawn for the printer, not both")
    if "hole" in c["worse"]:
        line += f". Holes for screws and inserts come out {'smaller' if c['hole_mm'] < 0 else 'larger'} than before"
    if "outside" in c["worse"]:
        line += f". Outsides come out {'smaller' if c['outside_mm'] < 0 else 'larger'} than before, beside anything not printed"
    return line


def told_misses(found: List[Dict[str, Any]]) -> List[str]:
    """``misses`` as lines of text."""
    lines, last = [], None
    settings = {(c["printer"], c["material"], c["was"]): c for c in compensations(found)}
    many = {"hole": "holes", "outside": "outsides", "height": "heights"}
    for i, g in enumerate(found):
        if _group_of(g) != last:
            last = _group_of(g)
            lines.append(f"{whose(g)}:")
        way, n = _way(g["mean_mm"]), len(g["sizes"])
        spread = f", from {g['least_mm']:+.2f} to {g['greatest_mm']:+.2f}" if n > 1 else ""
        lines.append(f"  {many[g['kind']]} come out {way} ({n} size(s){spread})"
                     + ("; one size is no rule" if n == 1 else "; they disagree, so go by the sizes near yours" if disagree(g) else ""))
        lines += [f"    {s['part']}, {s['what']}: designed {s['designed_mm']:g}, measured {s['measured_mm']:.2f}"
                  + (f" (mean of {s['readings']})" if s["readings"] > 1 else "") + f", {s['off_mm']:+.2f} ({s['job']})" for s in g["sizes"]]
        if last in settings and (i + 1 == len(found) or _group_of(found[i + 1]) != last):
            lines.append(_told_compensation(settings[last]))
    return lines


def _length(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value < float("inf")


def stale_jobs(records: Records, days: int, as_of: date) -> List[Problem]:
    """A warning for each job staged more than ``days`` days before ``as_of`` that has no print date and
    is not cancelled (by its own verdict, or by every item's). The check on a job's own fields cannot say
    this, since it depends on the day asked about; so it is separate from :func:`load`."""
    found = []
    for job in records.jobs:
        staged = day_of(parse_when(job.staged))
        cancelled = (job.verdict or sum_verdicts([i.verdict for i in job.items])) == "cancelled"
        if staged is None or job.printed or cancelled or (as_of - staged).days <= days:
            continue
        found.append(Problem("warning", job.path, "[job] date",
                             f"staged {staged.isoformat()}, {(as_of - staged).days} day(s) before {as_of.isoformat()}, "
                             "and neither printed ([outcome] date_printed) nor cancelled ([outcome] verdict)"))
    return found


def future_days(records: Records, today: date) -> List[Problem]:
    """A warning for each day something is said to have happened, a print or a fit, that is after ``today``."""
    said = [(job.path, "[outcome] date_printed", "printed", job.printed) for job in records.jobs]
    said += [(fit.path, f"[fit.{fit.name}] recorded" if fit.origin == "part" else f"fit {fit.name or '(no mate)'} recorded",
              "measured", fit.recorded) for fit in records.fits]
    return [Problem("warning", path, key, f"{when} is after today ({today.isoformat()}): not {verb} yet, or a slip in the date")
            for path, key, verb, when in said if when and day_of(parse_when(when)) > today]


def _said(value: Any) -> str:
    """A value as its TOML file has it: a time of day is ``10:00:00`` there."""
    return repr(_short(value)) if isinstance(value, (str, list, dict)) else str(value)


def _files_measured(rec: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The files a manifest's fit record has a digest of: each side's source, then the modules it imports."""
    sides = [snap for snap in (rec.get("a_snapshot"), rec.get("b_snapshot")) if isinstance(snap, dict)]
    found: Dict[Any, Dict[str, Any]] = {}
    modules = [m for s in sides if isinstance(s.get("modules"), list) for m in s["modules"] if isinstance(m, dict)]
    for snap in sides + modules:
        if snap.get("source") and isinstance(snap["source"], str):
            key = snap["source"], json.dumps(snap.get("params"), sort_keys=True, default=str)
            found.setdefault(key, snap)
    return list(found.values())


def _side(rec: Dict[str, Any], side: str, project: Path) -> Optional[Path]:
    source = rec.get(side)
    return (project / source).resolve() if isinstance(source, str) and source else None


def _short(value: Any, limit: int = 60) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return value[:limit - 3] + "..."
    return value


def place(given: str) -> Path:
    """The path given, or when nothing is there, the project of that name, as the other commands find it."""
    from maceff_agentcad.cli import _project_path

    path = Path(given)
    if path.exists():
        return path
    project = _project_path(given)
    return project if project.exists() else path


def load(where: Union[str, Path]) -> Records:
    """Every record under a folder (a library or a project), or one record file, read and checked."""
    where = Path(where)
    if not where.exists():
        raise FileNotFoundError(f"{where} does not exist")
    root = where if where.is_dir() else where.parent
    reader = _Reader(root)
    if where.is_dir():
        parts, jobs = _files(root, PART_FILE), _files(root, JOB_FILE)
        manifests = [p for p in sorted(root.rglob("*.print.json"))
                     if p.parent.name == "exports" and not _skipped(p, root)]
        catalog = root / CATALOG_FILE
    else:
        parts = [where] if where.name == PART_FILE else []
        jobs = [where] if where.name == JOB_FILE else []
        manifests = [where] if where.name.endswith(".print.json") else []
        catalog = None
        if not (parts or jobs or manifests):
            raise ValueError(f"{where.name} is not a record file ({PART_FILE}, {JOB_FILE} or a *.print.json manifest)")
    for path in parts:
        data = reader.load(path)
        if data is not None:
            reader.read_part(path, data)
    if catalog is not None and catalog.is_file():
        data = reader.load(catalog) or {}
        entries = data.get("part") or []
        if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
            reader.problem("error", catalog, "[[part]]", "a catalog lists its parts as [[part]] tables, two brackets, each with a slug")
            entries = [entries] if isinstance(entries, dict) else []
        listed = [e.get("slug") for e in entries]
        reader.out.catalog = sorted({s for s in listed if isinstance(s, str) and s and s not in reader.known})
    for path in jobs:
        data = reader.load(path)
        if data is not None:
            reader.read_job(path, data)
    for path in manifests:
        reader.read_manifest(path)
    if where.is_dir():
        reader.cross_check()
    else:
        reader.out.alone = True
    return reader.out


def summary(records: Records) -> List[str]:
    """The check as lines of text: what was read, then each error and warning."""
    n = records.to_dict()["counts"]
    printed = [j for j in records.jobs if j.printed]
    sizes = sum(len(i.measured) for j in records.jobs for i in j.items)
    lines = [f"Records under {records.root}: {n['parts']} part(s), {n['jobs']} job(s) "
             f"({len(printed)} printed, {sum(1 for j in printed if j.verdict in (None, 'pending'))} without a verdict), "
             f"{n['fits']} fit record(s)" + (f", {n['catalog_only']} part(s) listed only in the catalog" if n["catalog_only"] else "")
             + (f", {sizes} size(s) measured on prints" if sizes else "")]
    if records.alone:
        lines.append("One record read alone: references to other parts and fits are not checked (check its library for those).")
    for title, found in (("error", records.errors()), ("warning", records.warnings())):
        if found:
            lines.append(f"{len(found)} {title}(s):")
            lines.extend(f"  {p.line()}" for p in found)
    if not records.problems:
        lines.append("No problems: every structured field reads as its contract says.")
    return lines
