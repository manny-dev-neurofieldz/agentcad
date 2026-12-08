"""Layer time by height band: from M73 when the file has it and is long enough, else from the moves; and B against A.

Synthetic files have times worked out by hand; tests/data/golden_pair holds real PrusaSlicer slices (the golden peg,
and one 14 mm peg sliced once with one copy and once with four copies on the plate).
"""
import gzip
import json
from pathlib import Path

import pytest

from maceff_agentcad.gcode import layertime, model, sliced
from tests.gcode_fixtures import run_cli

DATA = Path(__file__).resolve().parent / "data" / "golden_pair"


def _layer(z, body, remaining=None):
    m73 = "" if remaining is None else f"M73 P0 R{remaining}\n"
    return f";LAYER_CHANGE\n;Z:{z}\n;HEIGHT:0.2\n{m73}G1 Z{z} F6000\n;TYPE:Perimeter\n;WIDTH:0.45\n{body}"


def _moves(seconds_at_6000):
    """Extruding lines at F6000 (100 mm/s): 100 mm of travel is one second."""
    return "".join("G1 X0 Y0 F6000\nG1 X100 Y0 E1 F6000\n" for _ in range(seconds_at_6000))


def _text(layers):
    return "M83\nG1 X0 Y0 F6000\n" + "".join(layers)


def _file(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text)
    return p


# M73 R values (minutes left) at the start of four layers of 5, 10, 15 and 30 minutes (60 min in all)
M73_TEXT = _text([_layer(0.2, _moves(1), 60), _layer(0.4, _moves(1), 55), _layer(0.6, _moves(1), 45),
                  _layer(0.8, _moves(1), 30)]) + "M73 P100 R0\n"


def test_m73_remaining_minutes_become_layer_times():
    m = model.parse(M73_TEXT)
    lt = layertime.layer_times(m)
    assert lt["source"] == "m73" and lt["seconds"] == [300, 600, 900, 1800]
    b = layertime.bands(m, lt["seconds"], 0.4)
    assert [(x["layers"], x["mean_s"], x["min_s"]) for x in b] == [(2, 450.0, 300.0), (2, 1350.0, 900.0)]


def test_the_moves_give_layer_times_in_seconds():
    text = _text([_layer(0.2, _moves(2)), _layer(0.4, _moves(3)), _layer(0.6, _moves(5))])
    lt = layertime.layer_times(model.parse(text))
    assert lt["source"] == "estimate"
    # each line pair is 100 mm back (1 s) and 100 mm out (1 s), plus the 0.2 mm Z lift at 100 mm/s (2 ms); the
    # first layer starts at the origin, so its first "back" move is 0 mm long and it takes 3 s, not 4
    assert lt["seconds"] == pytest.approx([3.0, 6.0, 10.0], abs=0.05)


def test_a_short_print_with_m73_uses_the_estimate_and_says_why():
    short = _text([_layer(0.2, _moves(1), 3), _layer(0.4, _moves(1), 2)]) + "M73 P100 R0\n"
    lt = layertime.layer_times(model.parse(short))
    assert lt["source"] == "estimate" and "too short" in lt["note"]
    forced = layertime.layer_times(model.parse(short), "m73")
    assert forced["source"] == "m73" and forced["seconds"] == [60, 120]
    assert layertime.layer_times(model.parse(_text([_layer(0.2, _moves(1))])), "m73")["source"] is None


def test_summary_json_and_text_name_the_source(tmp_path, capsys):
    f = _file(tmp_path, "m.gcode", M73_TEXT)
    rc, out, _ = run_cli(capsys, "gcode", "summary", f, "--json", "--band-mm", "0.4")
    lt = json.loads(out)["layer_time"]
    assert rc == 0 and lt["source"] == "m73" and lt["band_mm"] == 0.4 and len(lt["bands"]) == 2
    rc, text, _ = run_cli(capsys, "gcode", "summary", f, "--band-mm", "0.4")
    assert "layer time by 0.4 mm band (source: m73)" in text
    rc, _, err = run_cli(capsys, "gcode", "summary", f, "--time-source", "bogus")
    assert rc == 2


def test_default_banding_is_at_most_ten_bands():
    assert layertime.default_band_mm(14.0) == 1.4 and layertime.default_band_mm(0.9) == 0.1
    m = model.parse(_text([_layer(round(0.2 * (i + 1), 1), _moves(1)) for i in range(25)]))
    assert len(layertime.table(m)["bands"]) <= 10


def _pair(tmp_path, a_seconds, b_seconds):
    layers = lambda n: [_layer(round(0.2 * (i + 1), 1), _moves(n)) for i in range(4)]
    return _file(tmp_path, "a.gcode", _text(layers(a_seconds))), _file(tmp_path, "b.gcode", _text(layers(b_seconds)))


def test_compare_flags_bands_where_b_is_shorter_than_a_by_more_than_the_factor(tmp_path, capsys):
    a, b = _pair(tmp_path, 10, 5)                         # B's layers take half as long
    rc, out, _ = run_cli(capsys, "gcode", "compare", a, b, "--json", "--band-mm", "0.4")
    lt = json.loads(out)["layer_time"]
    assert rc == 0 and lt["factor"] == 1.5 and lt["flagged"] == 2
    row = lt["bands"][0]
    assert row["a_over_b"] == pytest.approx(2.0, rel=0.05) and row["b_over_a"] == pytest.approx(0.5, rel=0.05)   # 5%: the first layer's zero-length first move skews band 0 (19 s vs 9 s of 2 layers, ratio 2.05)
    rc, text, _ = run_cli(capsys, "gcode", "compare", a, b, "--band-mm", "0.4")
    assert "SHORTER in B" in text and "2 of 2 band(s) flagged" in text
    rc, out, _ = run_cli(capsys, "gcode", "compare", a, b, "--json", "--band-mm", "0.4", "--layer-time-factor", "2.5")
    assert json.loads(out)["layer_time"]["flagged"] == 0


def test_compare_does_not_flag_longer_layers_but_shows_both_ratios(tmp_path, capsys):
    a, b = _pair(tmp_path, 5, 10)
    rc, out, _ = run_cli(capsys, "gcode", "compare", a, b, "--json", "--band-mm", "0.4")
    lt = json.loads(out)["layer_time"]
    assert lt["flagged"] == 0
    assert lt["bands"][0]["b_over_a"] == pytest.approx(2.0, rel=0.05) and lt["bands"][0]["a_over_b"] == pytest.approx(0.5, rel=0.05)   # 5%: see the first-layer note above


def test_compare_reads_both_files_from_one_source(tmp_path, capsys):
    long_m73 = _file(tmp_path, "m.gcode", M73_TEXT)
    plain = _file(tmp_path, "p.gcode", _text([_layer(0.2, _moves(2)), _layer(0.4, _moves(2))]))
    rc, out, _ = run_cli(capsys, "gcode", "compare", long_m73, plain, "--json")
    lt = json.loads(out)["layer_time"]
    assert lt["source"] == "estimate" and "different time sources" in lt["note"]


def test_compare_refuses_a_factor_that_is_not_positive(tmp_path, capsys):
    a, b = _pair(tmp_path, 1, 1)
    rc, _, err = run_cli(capsys, "gcode", "compare", a, b, "--layer-time-factor", "0")
    assert rc == 2 and "--layer-time-factor" in err


# --- real slices ------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def real(tmp_path_factory):
    d = tmp_path_factory.mktemp("real")
    out = {}
    for name in ("peg_x1", "peg_x4"):
        out[name] = d / f"{name}.gcode"
        out[name].write_bytes(gzip.decompress((DATA / f"{name}.gcode.gz").read_bytes()))
    return out


def test_real_slices_layer_time_follows_the_plate(real):
    one, four = (sliced.load(real[n]) for n in ("peg_x1", "peg_x4"))
    t1, t4 = layertime.table(one.model), layertime.table(four.model)
    assert t1["source"] == t4["source"] == "estimate"          # 4 and 11 minutes: M73 steps would swamp a band
    # the slicer states 3m 45s and 11m 17s; the estimate, without acceleration, lands within 15%
    assert t1["total_s"] == pytest.approx(225, rel=0.15) and t4["total_s"] == pytest.approx(677, rel=0.15)
    assert len(t1["bands"]) == 10
    ratios = [b4["mean_s"] / b1["mean_s"] for b1, b4 in zip(t1["bands"], t4["bands"])]
    assert all(2.4 < r < 3.5 for r in ratios)                  # four copies: layers about three times as long


def test_real_compare_flags_the_single_part_against_the_four_part_reference(real, capsys):
    rc, out, _ = run_cli(capsys, "gcode", "compare", real["peg_x4"], real["peg_x1"], "--json")
    lt = json.loads(out)["layer_time"]
    assert rc == 0 and lt["flagged"] == 10 and all(r["a_over_b"] > 2.4 for r in lt["bands"])
    rc, out, _ = run_cli(capsys, "gcode", "compare", real["peg_x1"], real["peg_x4"], "--json")
    assert json.loads(out)["layer_time"]["flagged"] == 0


def test_the_golden_peg_reads_the_same_in_both_formats():
    text = gzip.decompress((DATA / "peg.gcode.gz").read_bytes()).decode()
    plain = layertime.table(model.parse(text))
    binary = layertime.table(sliced.load(DATA / "peg.bgcode").model)
    assert plain == binary and plain["source"] == "estimate" and sum(b["layers"] for b in plain["bands"]) == 70
