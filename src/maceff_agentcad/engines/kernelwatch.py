"""Every cut and join of a build123d program, checked against what the two shapes share.

The kernel sometimes makes a wrong part and calls it valid: a ball whose centre lies on the wall of a hole took nothing
off, and with the two cuts in the other order the part lost its hole and had a volume of -14372. No rule on the finished
part can see that, since it doesn't know what the program asked for. The two shapes do: what a cut takes off is what they
share, and what a join adds is what they don't. Where the kernel finds nothing to take off, and misses the shared part as
well, a point of the tool deep inside the part gives it away.
"""
import contextlib
import math
import sys
import time
from typing import Any, Callable, Dict, Iterator, List, Optional

#: No longer than this for all the checks of one program: a thread's faces cost most.
SECONDS = 20.0
#: How far two sums of volumes may be apart: the kernel's volumes of curved bodies are good to about a millionth.
_APART_MM3, _APART = 1e-3, 2e-5
#: How many points are asked on a suspicion, and how many of them have to speak against the part.
_POINTS, _ENOUGH = 600, 3
#: How deep inside, in mm, a point has to lie to count.
_DEEP = 1e-3
_HINT = "Move or resize the tool by 0.01 mm, or cut in another order, and look at the part there."


def _volume(shapes) -> float:
    from maceff_agentcad.extent import volume_of
    return sum(volume_of(s) for s in shapes)


class _Bodies:
    """The solids of some shapes, asked whether a point lies in one of them. What answers is made once a solid, since to
    read all its faces takes the time."""

    def __init__(self, shapes):
        self.known = []
        for body in (s for shape in shapes for s in shape.solids()):
            box = body.bounding_box()
            self.known.append((tuple(box.min), tuple(box.max), body, []))

    def hold(self, p) -> Optional[bool]:
        """Whether *p* lies in a body; None where it lies on the skin of one, or as good as on it."""
        from OCP.BRepClass3d import BRepClass3d_SolidClassifier
        from OCP.gp import gp_Pnt
        from OCP.TopAbs import TopAbs_IN, TopAbs_ON
        for low, high, body, asked in self.known:
            if all(a - _DEEP < x < b + _DEEP for a, x, b in zip(low, p, high)):
                if not asked:
                    asked.append(BRepClass3d_SolidClassifier(body.wrapped))
                asked[0].Perform(gp_Pnt(*p), _DEEP)
                if asked[0].State() == TopAbs_ON:
                    return None
                if asked[0].State() == TopAbs_IN:
                    return True
        return False


def _reaches_inside(parts, tools) -> bool:
    """Whether a point of a tool's surface lies inside a part, and not on its skin."""
    part, faces = _Bodies(parts), [f for t in tools for f in t.faces()]
    some = ((0.5, 0.5), (0.2, 0.3), (0.8, 0.7))
    more = [(u, v) for u in (0.1, 0.3, 0.5, 0.7, 0.9) for v in (0.2, 0.5, 0.8)]             # a ball is one face
    for face in faces:
        for u, v in some if len(faces) > 2 else more:
            p = face.position_at(u, v)
            if part.hold(tuple(p)) and face.is_inside(p, _DEEP):
                return True
    return False


def _points_say_so(args, tools, made, cut: bool) -> bool:
    """A second witness, asked only on a suspicion: the volume that two shapes share can be the wrong one, and the part
    right. Points about the tool are looked for in the part before, in the tool and in what was made. The same points
    each time, so that a program is judged alike twice."""
    import random
    before, tool, after = _Bodies(args), _Bodies(tools), _Bodies([] if made.is_null else [made])
    draw, against = random.Random(1), 0
    boxes = [(low, high) for low, high, _, _ in tool.known]
    ours = [[f([b[k][i] for b in before.known]) for i in range(3)] for k, f in ((0, min), (1, max))]
    boxes = [(low, high) for low, high in (([max(a, b) for a, b in zip(low, ours[0])], [min(a, b) for a, b in zip(high, ours[1])])
                                           for low, high in boxes) if all(a < b for a, b in zip(low, high))]
    for n in range(_POINTS if boxes else 0):
        low, high = boxes[n % len(boxes)]
        p = tuple(draw.uniform(a, b) for a, b in zip(low, high))
        was, inside, is_now = before.hold(p), tool.hold(p), after.hold(p)
        if None not in (was, inside, is_now) and is_now != ((was and not inside) if cut else (was or inside)):
            against += 1
            if against == _ENOUGH:
                return True
    return False


def _wrong(real, shape, args, tools, made, cut: bool) -> str:
    """What is wrong with what the kernel made, as a clause, or ""."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    before, tool = _volume(args), _volume(tools)
    after = 0.0 if made.is_null else _volume([made])
    try:
        common = real(shape, args, tools, BRepAlgoAPI_Common())
        shared = 0.0 if common.is_null else _volume([common])
        shares = f"its tool shares {shared:.6g} mm^3 with the part"
    except Exception:  # noqa: BLE001 - the kernel fails at this too where it has made a wrong part
        shared, shares = math.nan, "what its tool shares with the part can't be told"
    near = max(_APART_MM3, _APART * max(before, tool))
    what, said = "this cut" if cut else "this join", ""
    if after < -near:
        return f"the kernel made a wrong part: {what} gave a volume of {after:.6g} mm^3"
    if cut and abs(before - after) <= near and not abs(shared) > near:
        said = f"{what} took nothing off, though its tool is inside the part" if _reaches_inside(args, tools) else ""
    elif cut and not abs(before - after - shared) <= near:        # so that a nan counts
        said = f"{what} took {before - after:.6g} mm^3 off, and {shares}"
    elif not cut and not abs(before + tool - shared - after) <= near:
        said = f"{what} gave {after:.6g} mm^3, and the two shapes have {before:.6g} and {tool:.6g} mm^3, of which they share {shared:.6g}"
    if said and _points_say_so(args, tools, made, cut):
        return f"the kernel made a wrong part: {said}"
    # The break can lie away from the tool, where no point was asked
    return f"the kernel made a part that it calls invalid itself: {said}" if said and not made.is_null and not made.is_valid else ""


@contextlib.contextmanager
def watching(source_path: str, say: Callable[[str], Any]) -> Iterator[List[Dict[str, Any]]]:
    """Check the cuts and joins of solids made within, and yield the list their records go to (``build_warnings``, about
    the mesh: what is exported is not the part the program describes). *say* is told each at the end, also where the
    program or its part is refused then: the line of the cut that went wrong is what its author needs."""
    import os

    from build123d.topology import Shape
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse

    from maceff_agentcad.engine import warning_text
    real, records, source = Shape._bool_op, [], os.path.realpath(source_path)
    state = {"busy": False, "spent": 0.0, "left": 0}

    def line() -> Optional[int]:
        """The line of the program itself, also where a module beside it made the cut."""
        frame = sys._getframe(2)
        while frame is not None and os.path.realpath(frame.f_code.co_filename) != source:
            frame = frame.f_back
        return frame.f_lineno if frame is not None else None

    def watched(self, args, tools, operation):
        args, tools = list(args), list(tools)
        made = real(self, args, tools, operation)
        cut = isinstance(operation, BRepAlgoAPI_Cut)
        if state["busy"] or not args or not tools or not (cut or isinstance(operation, BRepAlgoAPI_Fuse)):
            return made
        if state["spent"] > SECONDS:
            state["left"] += 1
            return made
        state["busy"], began = True, time.monotonic()
        try:
            # several tools at once may share something with each other, which is no matter for a cut
            if all(s.solids() for s in args + tools) and (cut or len(args) + len(tools) == 2):
                said = _wrong(real, self, args, tools, made, cut)
                record = {"category": "", "message": said, "line": line(), "about": "mesh", "hint": _HINT}
                if said and record not in records:
                    records.append(record)
        except Exception:  # noqa: BLE001, S110 - a check on the kernel by the kernel: what it can't answer isn't judged
            pass
        finally:
            state["busy"] = False
            state["spent"] += time.monotonic() - began
        return made

    Shape._bool_op = watched
    try:
        yield records
    finally:
        Shape._bool_op = real
        if state["left"]:
            records.append({"category": "", "message": f"{state['left']} cut(s) and join(s) weren't checked against the kernel's mistakes: "
                            f"the ones before took {SECONDS:g} s", "line": None, "about": "build", "hint": ""})
        for record in records:
            say(warning_text(record))
