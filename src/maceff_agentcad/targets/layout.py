"""Where the copies of a plate's parts go: rows along x, stacked along y, the whole centred on the bed.

Each part begins a row of its own and its copies go on along x, into further rows where the bed's width is used up.
Where that is deeper than the bed, the parts share rows, the deepest first. Every part keeps its pose: nothing is
turned to fit, since the pose is the designer's. What the slicer lays beside a part, a brim, gets its room at the bed's
edge and between the copies."""

from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

GAP_MM = 10.0          # between different parts, edge to edge
COPY_GAP_MM = 5.0      # between copies of one part


@dataclass
class Row:
    items: List[Tuple[int, float]] = field(default_factory=list)      # (part, x of its left edge in the row)
    width: float = 0.0
    depth: float = 0.0


def _gap(around: float, *parts: int) -> float:
    return max(COPY_GAP_MM if len(set(parts)) == 1 else GAP_MM, 2 * around)


def _between(a: Row, b: Row, around: float) -> float:
    return _gap(around, *(part for part, _ in a.items + b.items))


def _rows(sizes: Sequence[Tuple[float, float, int]], order: Sequence[int], bed_width: float, around: float,
          share: bool) -> List[Row]:
    rows: List[Row] = []
    for part in order:
        width, depth, copies = sizes[part]
        for copy in range(copies):
            row = rows[-1] if rows and (share or copy) else None
            left = row.width + _gap(around, row.items[-1][0], part) if row else 0.0
            if row is None or left + width > bed_width + 1e-9:
                row, left = Row(), 0.0
                rows.append(row)
            row.items.append((part, left))
            row.width, row.depth = left + width, max(row.depth, depth)
    return rows


def _depth(rows: Sequence[Row], around: float) -> float:
    return sum(r.depth for r in rows) + sum(_between(a, b, around) for a, b in zip(rows, rows[1:]))


def arrange_with_skirt(sizes: Sequence[Tuple[float, float, int]], bed: Tuple[float, float], around: float = 0.0,
                       skirt: float = 0.0) -> Tuple[Optional[List[List[Tuple[float, float]]]], float, bool]:
    """``arrange`` with room for a skirt round the whole plate where there is some, else without it: a skirt holds no
    part. Also returns whether the skirt stays on the bed."""
    if skirt:
        places, needed = arrange(sizes, bed, around, skirt)
        if places is not None and all(abs(at[k]) + size[k] / 2 + around + skirt <= bed[k] / 2 + 1e-9
                                      for size, where in zip(sizes, places) for at in where for k in (0, 1)):
            return places, needed, True
    return (*arrange(sizes, bed, around), not skirt)


def arrange(sizes: Sequence[Tuple[float, float, int]], bed: Tuple[float, float], around: float = 0.0, edge: float = 0.0
            ) -> Tuple[Optional[List[List[Tuple[float, float]]]], float]:
    """For parts of (width along x, depth along y, copies): the offset of each copy's middle from the bed's, a list
    for each part, and the depth all rows take. No offsets where that is more than the bed has. A part wider than
    the bed gets a row to itself; whether it fits is the target's to say, which knows the bed's outline. ``around``
    is what the slicer lays round each part (a brim), ``edge`` what it lays round the whole plate."""
    margin = 2 * (around + edge)
    width, depth = bed[0] - margin, bed[1] - margin
    in_order = range(len(sizes))
    rows = _rows(sizes, in_order, width, around, share=False)
    if _depth(rows, around) > depth + 1e-9:
        rows = _rows(sizes, sorted(in_order, key=lambda i: -sizes[i][1]), width, around, share=True)
    total = _depth(rows, around)
    if total > depth + 1e-9:
        return None, total + margin
    places: List[List[Tuple[float, float]]] = [[] for _ in sizes]
    y = -total / 2
    for row, following in zip(rows, list(rows[1:]) + [None]):
        for part, left in row.items:
            places[part].append((left + sizes[part][0] / 2 - row.width / 2, y + row.depth / 2))
        y += row.depth + (_between(row, following, around) if following else 0.0)
    return places, total + margin
