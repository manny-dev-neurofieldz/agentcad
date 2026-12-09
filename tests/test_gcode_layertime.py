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


def test_m73_remaining_minutes_give_a_band_its_time_from_the_marks_at_its_edges():
    m = model.parse(M73_TEXT)
    t = layertime.table(m, "auto", 0.4)
    assert t["source"] == "m73" and t["total_s"] == 3600
    # layers of 5, 10, 15 and 30 minutes: two bands of two layers, 15 and 45 minutes
    assert [(x["layers"], x["mean_s"], x["min_s"], x["resolved"]) for x in t["bands"]] == [
        (2, 450.0, None, True), (2, 1350.0, None, True)]


def test_the_moves_give_layer_times_in_seconds():
    text = _text([_layer(0.2, _moves(2)), _layer(0.4, _moves(3)), _layer(0.6, _moves(5))])
    lt = layertime.layer_times(model.parse(text))
    assert lt["source"] == "estimate"
    # each line pair is 100 mm back (1 s) and 100 mm out (1 s), plus the 0.2 mm Z lift at 100 mm/s (2 ms); the
    # first layer starts at the origin, so its first "back" move is 0 mm long and it takes 3 s, not 4
    assert lt["seconds"] == pytest.approx([3.0, 6.0, 10.0], abs=0.05)


def test_a_short_print_with_m73_uses_the_estimate_and_says_why():
    short = _text([_layer(0.2, _moves(1), 3), _layer(0.4, _moves(1), 2)]) + "M73 P100 R0\n"
    t = layertime.table(model.parse(short))
    assert t["source"] == "estimate" and "too short" in t["note"]
    forced = layertime.table(model.parse(short), "m73")
    assert forced["source"] == "m73" and all(b["mean_s"] is None for b in forced["bands"])   # 1 minute: not resolved
    assert layertime.table(model.parse(_text([_layer(0.2, _moves(1))])), "m73")["source"] is None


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


# --- review round: M73 as marks at the edges of a band, what the notes say, the flags' limits, unrounded flags --------

def _m73_print(n_layers, seconds, first_mark_layer=0, final=True, mark="M73 P{p} R{r}", header=None, rise_at=None, z_of=None):
    """A print of ``n_layers`` layers of ``seconds`` each (0.2 mm), with an M73 line whenever the whole minutes left
    change, from layer ``first_mark_layer`` on; ``final`` ends with R0; ``rise_at`` adds 5 minutes at that layer."""
    total = n_layers * seconds
    out = ["M83\nG1 X0 Y0 F6000\n"] + ([header + "\n"] if header else [])
    last = None
    for i in range(n_layers):
        left = total - i * seconds + (300 if rise_at is not None and i >= rise_at else 0)
        r = int(-(-left // 60))
        body = ""
        if i >= first_mark_layer and r != last:
            body, last = mark.format(p=int(100 * i / n_layers), r=r) + "\n", r
        out.append(_layer(z_of(i) if z_of else round(0.2 * (i + 1), 1), body + _moves(1)))
    if final:
        out.append("M73 P100 R0\n")
    return "".join(out)


def _cli_json(capsys, *argv):
    rc, out, err = run_cli(capsys, *argv)
    return rc, (json.loads(out) if out.strip().startswith("{") else out), err


def test_under_m73_a_band_takes_its_time_from_the_marks_at_its_edges_and_has_no_min(tmp_path, capsys):
    f = _file(tmp_path, "m.gcode", _m73_print(300, 12))        # 60 minutes of 12 s layers
    rc, rec, _ = _cli_json(capsys, "gcode", "summary", f, "--json")
    lt = rec["layer_time"]
    assert rc == 0 and lt["source"] == "m73" and len(lt["bands"]) == 10
    for b in lt["bands"]:
        assert 10.0 <= b["mean_s"] <= 14.0 and b["min_s"] is None and b["resolved"] is True   # one 60 s step over 30 layers: +-2 s


def test_a_band_under_a_few_minute_steps_is_not_resolved_not_zero(tmp_path, capsys):
    f = _file(tmp_path, "m.gcode", _m73_print(300, 12))
    rc, rec, _ = _cli_json(capsys, "gcode", "summary", f, "--json", "--band-mm", "0.4")   # 2 layers: 24 s per band
    assert all(b["mean_s"] is None and b["resolved"] is False for b in rec["layer_time"]["bands"])
    rc, text, _ = run_cli(capsys, "gcode", "summary", f, "--band-mm", "0.4")
    assert "not resolved" in text


def test_a_band_that_cannot_be_timed_is_never_flagged_as_fine_and_a_resolved_one_flags(tmp_path, capsys):
    a = _file(tmp_path, "a.gcode", _m73_print(300, 12))
    b = _file(tmp_path, "b.gcode", _m73_print(300, 5))          # 25 minutes
    # 12 mm bands: 60 layers, 12 minutes in A and 5 in B, each +-1 minute step: A over B is about 2.4 (at least 2)
    rc, rec, _ = _cli_json(capsys, "gcode", "compare", a, b, "--json", "--time-source", "m73", "--band-mm", "12")
    lt = rec["layer_time"]
    assert lt["source"] == "m73" and lt["flagged"] == 5 and all(r["a_over_b"] > 1.5 for r in lt["bands"])
    rc, rec, _ = _cli_json(capsys, "gcode", "compare", a, b, "--json", "--time-source", "m73", "--band-mm", "0.4")
    lt = rec["layer_time"]
    assert lt["flagged"] == 0 and lt["unresolved"] == len(lt["bands"]) and all(r["b_over_a"] is None for r in lt["bands"])
    rc, text, _ = run_cli(capsys, "gcode", "compare", a, b, "--time-source", "m73", "--band-mm", "0.4")
    assert "not resolved" in text


def test_the_notes_say_what_m73_the_file_has(tmp_path):
    def note(text, source="auto"):
        return layertime.table(model.parse(text), source)

    late = note(_m73_print(300, 12, first_mark_layer=4))
    assert late["source"] == "m73" and "no M73" not in late["note"] and "first at layer 4" in late["note"]
    assert any(b["resolved"] for b in late["bands"][1:]) and late["bands"][0]["resolved"] is False  # layers 0-3 have no mark
    one_line = note(_m73_print(300, 12, mark="M73 P{p} R{r} Q{p} S{r}"))
    assert one_line["source"] == "m73"
    header_only = note("M73 P0 R3\n" + _text([_layer(0.2, _moves(1)), _layer(0.4, _moves(1))]))
    assert header_only["source"] == "estimate" and "before the first layer" in header_only["note"]
    forced = note("M73 P0 R3\n" + _text([_layer(0.2, _moves(1))]), "m73")
    assert forced["source"] is None and forced["bands"] == [] and "before the first layer" in forced["note"]
    no_final = note(_m73_print(300, 12, final=False))
    assert "no final" in no_final["note"] and "R0" in no_final["note"]
    rose = note(_m73_print(300, 12, rise_at=150))
    assert "rose" in rose["note"]
    none = note(_text([_layer(0.2, _moves(1))]))
    assert "no M73" in none["note"]


@pytest.mark.parametrize("flag,value", [("--band-mm", "nan"), ("--band-mm", "-1"), ("--band-mm", "inf"), ("--band-mm", "0")])
def test_a_band_height_that_is_not_a_positive_number_is_refused_in_both_commands(tmp_path, capsys, flag, value):
    a, b = _pair(tmp_path, 1, 1)
    for words in (("gcode", "summary", a), ("gcode", "compare", a, b)):
        rc, out, err = run_cli(capsys, *words, f"{flag}={value}")
        assert rc == 2 and "--band-mm" in err and "Traceback" not in err and not out


@pytest.mark.parametrize("value", ["nan", "inf", "0.5", "0", "-2"])
def test_a_factor_that_is_not_finite_or_is_below_one_is_refused(tmp_path, capsys, value):
    a, b = _pair(tmp_path, 1, 1)
    rc, out, err = run_cli(capsys, "gcode", "compare", a, b, f"--layer-time-factor={value}")
    assert rc == 2 and "--layer-time-factor" in err and not out
    rc, _, _ = run_cli(capsys, "gcode", "compare", a, b, "--layer-time-factor=1")
    assert rc == 0


def test_the_flag_is_decided_on_the_unrounded_times(tmp_path, capsys):
    def one_layer(distance):
        return _text([_layer(0.2, f"G1 X{distance} Y0 E1 F6000\n")])     # 100 mm/s: 3.04 s for 304 mm
    a, b = _file(tmp_path, "a.gcode", one_layer(304)), _file(tmp_path, "b.gcode", one_layer(200))
    rc, rec, _ = _cli_json(capsys, "gcode", "compare", a, b, "--json")
    row = rec["layer_time"]["bands"][0]
    assert row["a_over_b"] == pytest.approx(1.52, abs=0.001) and row["flagged"] is True        # 3.0 / 2.0 would not flag
    small_a, small_b = _file(tmp_path, "sa.gcode", one_layer(34)), _file(tmp_path, "sb.gcode", one_layer(20))
    rc, rec, _ = _cli_json(capsys, "gcode", "compare", small_a, small_b, "--json")
    assert rec["layer_time"]["bands"][0]["flagged"] is True                                    # 0.34 s vs 0.2 s: 1.7


def test_a_band_whose_layers_are_not_consecutive_is_timed_run_by_run(tmp_path, capsys):
    """Two objects printed one after the other: z goes back down, so a height band holds two runs of layers."""
    z_of = lambda i: round(0.2 * ((i % 150) + 1), 1)
    f = _file(tmp_path, "seq.gcode", _m73_print(300, 12, z_of=z_of))        # 60 minutes
    rc, rec, _ = _cli_json(capsys, "gcode", "summary", f, "--json", "--band-mm", "6")
    lt = rec["layer_time"]
    assert lt["source"] == "m73" and len(lt["bands"]) == 5
    for b in lt["bands"]:
        assert b["layers"] == 60 and b["resolved"] and 10.0 <= b["mean_s"] <= 14.0      # was 66.0 in every band
    assert sum(b["mean_s"] * b["layers"] for b in lt["bands"]) == pytest.approx(3600, rel=0.05)


def test_a_header_mark_is_the_start_of_the_first_layer(tmp_path):
    with_header = _m73_print(300, 12, header="M73 P0 R60")
    at = with_header.index("M73", with_header.index(";LAYER_CHANGE"))       # the first layer's own mark
    with_header = with_header[:at] + with_header[at:].replace("R60", "R59", 1)
    # the first layer holds its own M73 R59 line; the header said 60 before it began
    assert "R59" in with_header
    without = _m73_print(300, 12)
    a = layertime.table(model.parse(with_header), "m73", 6.0)["bands"][0]["mean_s"]
    b = layertime.table(model.parse(without), "m73", 6.0)["bands"][0]["mean_s"]
    assert a == pytest.approx(b)


def test_a_tiny_band_height_prints_its_digits(tmp_path, capsys):
    f = _file(tmp_path, "t.gcode", _text([_layer(0.2, _moves(1))]))
    rc, text, _ = run_cli(capsys, "gcode", "summary", f, "--band-mm", "1e-9")
    assert rc == 0 and "1e-09 mm band" in text and "0.0 mm band" not in text


def test_a_factor_of_exactly_one_flags_any_shorter_b(tmp_path, capsys):
    """The rule is strictly more than the factor: equal times are not flagged, 10.00 against 9.99 is."""
    one = lambda n: _text([_layer(0.2, f"G1 X{n} Y0 E1 F6000\n")])
    a, b = _file(tmp_path, "a.gcode", one(1000)), _file(tmp_path, "b.gcode", one(999))
    rc, rec, _ = _cli_json(capsys, "gcode", "compare", a, b, "--json", "--layer-time-factor", "1")
    assert rec["layer_time"]["flagged"] == 1
    rc, rec, _ = _cli_json(capsys, "gcode", "compare", a, a, "--json", "--layer-time-factor", "1")
    assert rec["layer_time"]["flagged"] == 0
