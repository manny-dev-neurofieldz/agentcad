"""maceff_agentcad hardware: the holes and pockets for a screw, its nut and an insert, held against another table."""

import csv
import json
from pathlib import Path

import pytest

from maceff_agentcad import hardware
from maceff_agentcad.cli import main

LIBRARY = Path(__file__).parent / "data" / "records_library"


def _run(capsys, *argv):
    try:
        code = main(["hardware", *map(str, argv)])
    except SystemExit as e:                     # how it ends where the exit status isn't 0
        code = e.code
    out = capsys.readouterr()
    return code or 0, out.out, out.err


def _rows(size, **kw):
    return {r["what"]: r for r in hardware.sizes(size, **kw)["rows"]}


@pytest.mark.parametrize("name, size", [("M3", "M3"), ("m3", "M3"), ("3", "M3"), ("M3x0.5", "M3"), ("M3x12", "M3"),
                                        ("M2,5", "M2.5"), (" 2.5 ", "M2.5"), ("3.0", "M3")])
def test_a_size_is_found_as_people_write_it(name, size):
    assert hardware.find(name) == size


@pytest.mark.parametrize("name", ["M7", "", "M", "M30", "1/4-20", "x"])
def test_an_unknown_size_names_the_ones_there_are(name):
    with pytest.raises(ValueError, match="M2, M2.5, M3, M4, M5, M6, M8"):
        hardware.find(name)


def table_rows(path):
    with open(path, encoding="utf-8") as f:
        return [{k.strip(): v for k, v in r.items() if k} for r in csv.DictReader(f)]


def test_the_table_agrees_with_another_one():
    """bd_warehouse keeps the same standards in its own tables, entered by other people."""
    data = Path(pytest.importorskip("bd_warehouse").__file__).parent / "data"

    def table(name):
        with open(data / f"{name}.csv", encoding="utf-8") as f:
            return {r["Size"].strip(): {k.strip(): v for k, v in r.items() if k} for r in csv.DictReader(f)}
    holes, washers = table("clearance_hole_sizes"), table("plain_washer_parameters")
    socket, button, nuts = table("socket_head_cap_parameters"), table("button_head_parameters"), table("hex_nut_parameters")
    inserts = [r for r in table_rows(data / "heatset_nut_parameters.csv") if r.get("CNCKitchen:dc")]
    for size, t in hardware.TABLE.items():
        fine = f"{size}-{t['pitch']:g}"
        assert t["clearance"] == tuple(float(holes[size][k]) for k in ("Close", "Normal", "Loose")), size
        assert t["socket"] == tuple(float(socket[fine][f"iso4762:{k}"]) for k in ("dk", "k")), size
        assert t["nut"] == tuple(float(nuts[fine][f"iso4032:{k}"]) for k in ("s", "m")), size
        assert t["washer"] == tuple(float(washers[size][f"iso7089:{k}"]) for k in ("d2", "h")), size
        theirs = {(float(r["CNCKitchen:s"]), float(r["CNCKitchen:dc"])) for r in inserts if r["Size"].startswith(fine + "-")}
        assert {(outside, hole) for outside, hole, _, _ in t["insert"]} == theirs, size
        if t["button"]:
            assert t["button"] == tuple(float(button[fine][f"iso7380_1:{k}"]) for k in ("dk", "k")), size


def test_what_goes_in_fits_and_its_pocket_follows_the_screw():
    for size, t in hardware.TABLE.items():
        close, normal, loose = t["clearance"]
        assert t["d"] < close < normal < loose and t["thread"] == pytest.approx(t["d"] - t["pitch"])
        rows = _rows(size)
        assert rows["socket head pocket"]["mm"] == pytest.approx(t["socket"][0] + normal - t["d"])
        assert rows["nut pocket, across the flats"]["mm"] > t["nut"][0]
        for outside, hole, _, _ in t["insert"]:
            assert t["d"] < rows[f"hole for an insert {outside:g} wide"]["mm"] == hole < outside
        if t["countersunk"]:                         # a 90 degree cone from the sharp edge to the shank is that deep
            across, high = t["countersunk"]
            assert high == pytest.approx((across - t["d"]) / 2, abs=0.011), size
            cone = rows["countersink, 90 degrees"]             # as drawn it ends at the hole, not at the shank
            assert cone["mm"] - 2 * cone["deep_mm"] == pytest.approx(normal), size
        assert ("button head pocket" in rows) == (t["button"] is not None)


def test_what_to_draw_is_the_size_wanted_less_the_printers_miss():
    small = {"printer": "MK4", "material": "PLA", "hole_mm": -0.15, "disagree": []}
    rows = _rows("M3", printed=small)
    assert rows["clearance hole, normal"]["draw_mm"] == 3.55
    assert all(r["draw_mm"] == pytest.approx(r["mm"] + 0.15) for r in rows.values())
    said = "\n".join(hardware.told(hardware.sizes("M3", {**small, "disagree": ["hole"]})))
    assert "-> draw 3.55" in said and "holes come out 0.15 mm small" in said and "the holes measured disagree" in said


def test_the_command(capsys, tmp_path):
    code, out, err = _run(capsys, "m3")
    assert code == 0 and "3.40" in out and "draw" not in out.splitlines()[2] and "--printed LIBRARY" in out
    code, out, err = _run(capsys, "M3", "--printed", LIBRARY, "--json")
    found = json.loads(out)
    assert code == 0 and found["size"] == "M3" and found["printed"]["material"] == "PLA"
    assert _run(capsys, "M7")[0] == 2
    code, out, err = _run(capsys, "M3", "--printer", "MK4")
    assert code == 0 and "--printer ignored" in err
    (tmp_path / "job.toml").write_text('[job]\ndate = "2026-01-31"\n[[item]]\npart = "clip"\n', encoding="utf-8")
    code, out, err = _run(capsys, "M3", "--printed", tmp_path)
    assert code == 2 and "examples/size_coupon" in err
