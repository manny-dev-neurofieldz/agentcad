"""What a knob moves, in words: under each side of a sweep, the faces that moved, grew, went or came."""

import json

import pytest

from maceff_agentcad.engines import get_engine, list_engines

pytestmark = pytest.mark.skipif("build123d" not in list_engines() or not get_engine("build123d").available(),
                                reason="build123d backend not available")

PLATE = """from build123d import *

def build(d=4.0, pitch=20.0, t=5.0, x=0.0, tag=1.0):
    plate = Box(40, 30, t)
    for at in (x - pitch / 2, x + pitch / 2):
        plate = plate - Pos(at, 0, 0) * Cylinder(d / 2, 20)
    return plate
"""


@pytest.fixture
def sweep(tmp_path):
    from maceff_agentcad.knobs import knob_sweep
    source = tmp_path / "plate.py"
    source.write_text(PLATE)

    def run(knob):
        res = knob_sweep(source, [knob])
        json.dumps(res)                            # the record is numbers and words
        return res["knobs"][0]
    return run


def test_holes_that_grow_alike_share_a_line(sweep):
    knob = sweep("d=0.5")
    assert knob["plus"]["changed"] == ["2 x hole d 4 -> 4.5 along z, at x -10, y 0; x 10, y 0"]
    assert knob["minus"]["changed"] == ["2 x hole d 4 -> 3.5 along z, at x -10, y 0; x 10, y 0"]


def test_holes_that_spread_are_told_from_holes_that_shift(sweep):
    assert sweep("pitch=2")["plus"]["changed"] == ["2 x hole d 4 along z: moved 1 mm, not all one way, at x -10, y 0; x 10, y 0"]
    knob = sweep("x=1")
    assert knob["plus"]["changed"] == ["2 x hole d 4 along z: moved 1 mm towards +x, at x -10, y 0; x 10, y 0"]
    assert knob["minus"]["changed"] == ["2 x hole d 4 along z: moved 1 mm towards -x, at x -10, y 0; x 10, y 0"]


def test_a_thickness_moves_its_sides(sweep):
    said = sweep("t=1")["plus"]["changed"]
    assert "flat side towards +z: z 2.5 -> 3" in said and "flat side towards -z: z -2.5 -> -3" in said


def test_a_knob_no_measure_sees_is_live_by_the_faces(tmp_path):
    """Three holes in a triangle turned about the middle of a square plate: every measure stays, up to the inertia."""
    from maceff_agentcad.knobs import knob_sweep
    source = tmp_path / "turned.py"
    source.write_text("from math import cos, radians, sin\nfrom build123d import *\n\ndef build(turn=0.0):\n"
                      "    part = Box(40, 40, 5)\n    for k in range(3):\n        a = radians(turn + 120 * k)\n"
                      "        part = part - Pos(12 * cos(a), 12 * sin(a), 0) * Cylinder(2, 9)\n    return part\n")
    knob = knob_sweep(source, ["turn=20"])["knobs"][0]
    plus = knob["plus"]
    assert abs(plus["volume"]) < 1e-6 and abs(plus["area"]) < 1e-6 and not any(plus["centroid"]) and not any(plus["inertia"])
    assert len(plus["changed"]) == 1 and plus["changed"][0].startswith("3 x hole d 4 along z: moved ")
    assert knob["verdict"] == "live"


def test_a_dead_knob_says_nothing(sweep):
    knob = sweep("tag=1")
    assert knob["verdict"] == "dead" and knob["plus"]["changed"] == []


def test_the_words_go_under_each_sides_numbers(tmp_path, capsys):
    from maceff_agentcad import cli
    source = tmp_path / "plate.py"
    source.write_text(PLATE)
    cli.main(["probe", "knobs", str(source), "--knob", "d=0.5"])
    lines = capsys.readouterr().out.splitlines()
    at = next(i for i, line in enumerate(lines) if line.startswith("  +0.5 -> 4.5: "))
    assert lines[at + 1] == "      2 x hole d 4 -> 4.5 along z, at x -10, y 0; x 10, y 0"
    assert lines[at + 2].startswith("  -0.5 -> 3.5: ")


def test_a_part_of_too_many_faces_keeps_its_numbers(sweep, monkeypatch):
    from maceff_agentcad import changes
    monkeypatch.setattr(changes, "MAX_FACES", 5)
    plus = sweep("d=0.5")["plus"]
    assert plus["status"] == "changed" and plus["changed"] == [] and "faces: not set beside each other" in plus["note"]


def test_many_alike_are_counted_past_the_fourth():
    from build123d import Box, Cylinder, Pos

    from maceff_agentcad.changes import face_changes, short_lines
    def plate(r):
        part = Box(80, 10, 4)
        for i in range(6):
            part = part - Pos(12 * i - 30, 0, 0) * Cylinder(r, 9)
        return part
    line, = short_lines(face_changes(plate(1), plate(1.2)))
    assert line.startswith("6 x hole d 2 -> 2.4 along z, at ") and line.endswith("; and 2 more")
