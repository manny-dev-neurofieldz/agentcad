"""The size coupon (examples/size_coupon): its record names the sizes the program builds, an empty record says what to
fill in, and a filled one is what ``records measured`` sums up."""

import re
import runpy
from pathlib import Path
from types import SimpleNamespace

import pytest

from maceff_agentcad import records

COUPON = Path(__file__).parent.parent / "examples" / "size_coupon"
RECORD = COUPON / "record" / "job.toml"


def _sizes():
    return records.read_toml(RECORD)["item"][0]["measured"]


def _filled(folder, read):
    """A copy of the record as a user leaves it: days, printer and material filled in, ``read(size)`` as each reading."""
    text = RECORD.read_text(encoding="utf-8")
    for key, value in (("date", "2026-01-31"), ("printer", "MK4"), ("material", "PLA"), ("date_printed", "2026-01-31"),
                       ("verdict", "success")):
        text, n = re.subn(rf'(?m)^{key} = ""', f'{key} = "{value}"', text)
        assert n == 1, key
    readings = iter([read(s) for s in _sizes()])
    text = re.sub(r"(?m)^measured_mm = \[\]$", lambda m: f"measured_mm = {next(readings)}", text)
    assert next(readings, None) is None
    (folder / "job.toml").write_text(text, encoding="utf-8")
    return folder


def test_the_record_names_the_sizes_the_program_builds():
    pytest.importorskip("build123d")
    from build123d import GeomType
    part = runpy.run_path(str(COUPON / "source" / "size_coupon.py"))["build"]()
    round_ = [f for f in part.faces() if f.geom_type == GeomType.CYLINDER]
    plate = 3.0
    built = {"hole": sorted(round(2 * f.radius, 6) for f in round_ if f.bounding_box().max.Z <= plate + 1e-6),
             "outside": sorted(round(2 * f.radius, 6) for f in round_ if f.bounding_box().min.Z >= plate - 1e-6),
             "height": [round(part.bounding_box().size.Z, 6)]}
    named = {kind: sorted(s["designed_mm"] for s in _sizes() if s["kind"] == kind) for kind in built}
    assert named == built
    assert len(part.solids()) == 1


def test_an_empty_record_says_what_to_fill_in():
    said = "\n".join(f"{p.key}: {p.message}" for p in records.load(RECORD).problems)
    assert "[job] date" in said and "date_printed is empty" in said
    assert said.count("measured_mm") == len(_sizes())


def test_a_filled_record_is_summed_up(tmp_path):
    off = {"hole": -0.15, "outside": 0.05, "height": 0.0}
    found = records.load(_filled(tmp_path, lambda s: [s["designed_mm"] + off[s["kind"]]] * 2))
    assert not [p for p in found.problems if p.severity == "error"]
    assert {g["kind"]: round(g["mean_mm"], 6) for g in records.misses(found)} == off


def test_a_library_with_nothing_measured_is_told_what_to_print(tmp_path, capsys):
    (tmp_path / "job.toml").write_text('[job]\ndate = "2026-01-31"\n[[item]]\npart = "clip"\n', encoding="utf-8")
    from maceff_agentcad.commands.records import cmd_records_measured
    assert cmd_records_measured(SimpleNamespace(path=str(tmp_path), printer="", material="", json=False)) == 2
    assert "examples/size_coupon" in capsys.readouterr().err
    with pytest.raises(ValueError, match="examples/size_coupon"):
        records.printed_change(tmp_path)
    assert (COUPON / "source" / "size_coupon.py").is_file()
