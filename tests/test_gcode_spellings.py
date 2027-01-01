"""A print file written another legal way is read the same: nothing here needs to know what the right numbers are."""
import gzip
import re
from pathlib import Path

import pytest

from maceff_agentcad.gcode import model, retraction

DATA = Path(__file__).parent / "data" / "golden_pair"
TEXT = gzip.decompress((DATA / "peg.gcode.gz").read_bytes()).decode()
MOVE = re.compile(r"(?m)^(G[0-3]|G92) ([^;\n]+)")
NUMBER = re.compile(r"([A-Z])(-?\d*\.?\d+)")


def numbered(text):
    def one(n, line):
        code = line.split(";")[0].strip()
        if not code:
            return line
        said, total = f"N{n} {code}", 0
        for ch in said:
            total ^= ord(ch)
        return f"{said}*{total}"
    return "\n".join(one(n, line) for n, line in enumerate(text.split("\n")))


def tight(text):
    return MOVE.sub(lambda m: m.group(0).replace(" ", ""), text)


def small(text):
    return MOVE.sub(lambda m: m.group(0).lower(), text)


def words(change):
    """Each word of each move, written another way."""
    return lambda text: MOVE.sub(lambda m: m.group(1) + " " + " ".join(change(w) for w in m.group(2).split()) + " ", text)


def capital_g_small_words(text):
    return words(str.lower)(text)


def parted(text):
    return words(lambda w: f"{w[0]} {w[1:]}")(text)


def signed(text):
    return words(lambda w: w if w[1:2] == "-" else f"{w[0]}+{w[1:]}")(text)


def two_digits(text):
    return re.sub(r"(?m)^G([0-3]) ", r"G0\1 ", text)


def remarks(text):
    return MOVE.sub(lambda m: m.group(0).rstrip() + " (to X1 Y2)", text)


def tabs(text):
    return MOVE.sub(lambda m: "  " + m.group(0).replace(" ", "\t"), text)


def inches(text):
    text = re.sub(r"(?m)^G21\b", "G20", text)
    return "G20\n" + MOVE.sub(lambda m: m.group(1) + " " + NUMBER.sub(lambda w: f"{w.group(1)}{float(w.group(2)) / 25.4:.7f}", m.group(2)), text)


def relative(text):
    """Every move under G91, from where the last one ended."""
    out, at = [], {"X": 0.0, "Y": 0.0, "Z": 0.0}
    for line in text.split("\n"):
        if MOVE.match(line) and not line.startswith("G92"):
            words = dict(NUMBER.findall(line.split(";")[0][2:]))
            new = {k: float(v) - at[k] if k in at else float(v) for k, v in words.items()}
            at.update({k: float(v) for k, v in words.items() if k in at})
            out.append("G91\n" + line[:2] + "".join(f" {k}{v:.6f}" for k, v in new.items()) + "\nG90")
        else:
            out.append(line)
    return "\n".join(out)


def told(text):
    m, back = model.parse(text), retraction.read(text)
    return {"filament": m.filament_used, "layers": len(m.layers), "objects": sorted(m.objects.values()), "paths": len(m.paths),
            "length": sum(p.length for p in m.paths), "time": sum(x.time_est for x in m.layers), "top": m.layers[-1].z,
            "retractions": len(back.retractions), "retracted": sum(r.length for r in back.retractions)}


@pytest.mark.parametrize("way", [numbered, tight, small, capital_g_small_words, parted, signed, two_digits, remarks, tabs, inches, relative])
def test_the_same_print_written_another_way_reads_the_same(way):
    first, other = told(TEXT), told(way(TEXT))
    assert first["filament"] > 100 and first["retractions"] > 0
    for what, value in first.items():
        assert other[what] == (pytest.approx(value, rel=1e-3) if isinstance(value, float) else value), what


def test_an_ordinary_file_is_not_touched_and_lines_keep_their_numbers():
    assert model.plain(TEXT) is TEXT
    for way in (numbered, tight, small):
        assert model.plain(way(TEXT)).count("\n") == TEXT.count("\n")


def test_a_spelling_nobody_knows_is_said_and_not_read_as_nothing(capsys, tmp_path):
    from maceff_agentcad import cli
    for name, text, warned in (("odd", MOVE.sub(lambda m: m.group(1) + " " + m.group(2).replace("E", "E="), TEXT), True), ("known", TEXT, False)):
        file = tmp_path / f"{name}.gcode"
        file.write_text(text)
        cli.main(["gcode", "summary", str(file)])
        assert ("no filament was read" in capsys.readouterr().err) == warned
        cli.main(["gcode", "summary", str(file), "--json"])
        assert ('"unread": true' in capsys.readouterr().out) == warned


def test_names_and_messages_keep_their_letters():
    text = "N1 M486 Aa part x10.stl*33\nN2 M117 G1x10 go*9\nG1X1.5Y-2E+.3 ; G1X1\n"
    assert model.plain(text) == "M486 Aa part x10.stl\nM117 G1x10 go\nG1 X1.5 Y-2 E.3 ; G1X1\n"


def test_g92_sets_where_the_head_is():
    one = "M83\nG1 X10 Y0 Z.2 F600\n{}G1 X{} E1\n"
    assert model.parse(one.format("G92 X0\n", 10)).paths[0].length == pytest.approx(10)
