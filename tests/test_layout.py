"""Where stage puts the copies of a plate's parts (maceff_agentcad.targets.layout)."""

import random

import pytest

from maceff_agentcad.targets.layout import COPY_GAP_MM, GAP_MM, arrange, arrange_with_skirt


def boxes(sizes, places):
    """(part, left, right, front, back) of every copy, from the bed's middle."""
    return [(i, x - w / 2, x + w / 2, y - d / 2, y + d / 2)
            for i, ((w, d, _), where) in enumerate(zip(sizes, places)) for x, y in where]


def test_copies_go_on_along_x_and_wrap_with_every_row_centred():
    places, depth = arrange([(21.1, 19, 8)], (100, 100))
    assert depth == pytest.approx(2 * 19 + COPY_GAP_MM)
    across = [-39.15, -13.05, 13.05, 39.15]
    assert places[0] == [(pytest.approx(x), pytest.approx(y)) for y in (-12, 12) for x in across]


def test_one_copy_of_each_part_is_a_row_along_y():
    places, depth = arrange([(30, 150, 1), (8, 8, 1)], (200, 180))
    assert depth == 168 and places == [[(0.0, -9.0)], [(0.0, 80.0)]]


def test_parts_share_rows_only_where_the_bed_is_short():
    sizes = [(30, 150, 1), (8, 25, 1)]
    (lid,), (peg,) = arrange(sizes, (200, 180))[0]
    assert lid[1] == peg[1] == 0 and peg[0] - lid[0] == pytest.approx(15 + GAP_MM + 4)
    assert arrange(sizes, (45, 180)) == (None, 185)


def test_random_plates_neither_overlap_nor_leave_the_bed():
    rng, laid, refused = random.Random(7), 0, 0
    for _ in range(3000):
        bed = (rng.uniform(100, 300), rng.uniform(100, 300))
        sizes = [(rng.uniform(2, 95), rng.uniform(2, 95), rng.randint(1, 9)) for _ in range(rng.randint(1, 6))]
        around = rng.choice((0.0, 0.0, 2.0, 7.0))
        places, depth = arrange(sizes, bed, around)
        if places is None:
            refused += 1
            assert depth > bed[1]
            continue
        laid += 1
        assert [len(p) for p in places] == [n for *_, n in sizes]
        found = boxes(sizes, places)
        assert all(abs(v) + around <= bed[0] / 2 + 1e-6 for _, a, b, _, _ in found for v in (a, b))
        assert all(abs(v) + around <= bed[1] / 2 + 1e-6 for *_, a, b in found for v in (a, b))
        for n, (p, a0, a1, a2, a3) in enumerate(found):
            for q, b0, b1, b2, b3 in found[n + 1:]:
                gap = max(COPY_GAP_MM if p == q else GAP_MM, 2 * around)
                assert max(b0 - a1, a0 - b1, b2 - a3, a2 - b3) >= gap - 1e-6, (sizes, bed)
    assert laid > 500 and refused > 500


def test_a_skirt_gets_room_where_there_is_some_and_never_costs_a_copy():
    row = [(36, 36, 5)]
    assert arrange_with_skirt(row, (200, 180), 0, 0)[2] is True
    places, _, fits = arrange_with_skirt(row, (200, 180), 0, 6.6)          # five fill the row: two rows, inside the skirt
    assert fits and len({y for _, y in places[0]}) == 2
    assert arrange_with_skirt([(36, 36, 20)], (200, 180), 0, 6.6) == (*arrange([(36, 36, 20)], (200, 180)), False)
    assert arrange_with_skirt([(195, 36, 1)], (200, 180), 0, 6.6)[2] is False      # one wide part
