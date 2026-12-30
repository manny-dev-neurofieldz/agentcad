"""Parameter overrides for engines whose sources are Python modules.

The CLI passes ``-D name=value`` pairs as strings. An OpenSCAD source takes
them verbatim on its own command line; a Python source has no such channel,
so the convention shared by every Python-based engine is:

* if the module defines ``build(**params)``, the engine calls it with the
  overrides coerced to the types of the function's default values;
* otherwise the engine harvests a module-level object by name and reports
  that any overrides were ignored.

This module holds the coercion so each engine does not grow its own copy.
"""

import ast
import inspect
import math
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

class BadValue(ValueError):
    """An option has a value it does not take; the message names the option and what it takes."""


def numbers(text: str, count: int, said: str) -> List[float]:
    """``count`` numbers separated by commas, or a BadValue that starts with ``said`` (the option as given)."""
    try:
        found = [float(word) for word in text.split(",")]
    except ValueError:
        found = []
    if len(found) != count or not all(math.isfinite(v) for v in found):
        words = {1: "a number", 2: "two numbers", 3: "three numbers", 4: "four numbers", 6: "six numbers"}[count]
        raise BadValue(f"{said}: {text!r} is not {words}" + (" separated by commas" if count > 1 else ""))
    return found


def box(values: Sequence[float], said: str) -> List[float]:
    """A window as its two corners; the first one is the lower on every axis, or the window holds nothing."""
    half = len(values) // 2
    for axis, low, high in zip("xyz", values[:half], values[half:]):
        if not low < high:
            raise BadValue(f"{said}: {axis}0 is {low:g} and {axis}1 is {high:g}; the first corner is the lower one "
                           f"on every axis")
    return list(values)


_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def parse_define_value(text: str) -> Any:
    """Best-effort typed value from a ``-D`` string: literal if it parses, else the string."""
    try:
        return ast.literal_eval(text)
    except (ValueError, SyntaxError):
        return text


def coerce_to_type_of(value: str, exemplar: Any) -> Any:
    """Coerce ``value`` to the type of ``exemplar`` when that type is bool/int/float/str.

    Anything else falls back to ``parse_define_value``. Raises ValueError when
    the string cannot be read as the exemplar's type, so a typo in an override
    surfaces instead of silently becoming a string.
    """
    if isinstance(exemplar, bool):
        lowered = value.strip().lower()
        if lowered in _TRUE:
            return True
        if lowered in _FALSE:
            return False
        raise ValueError(f"expected a boolean, got {value!r}")
    if isinstance(exemplar, int):
        return int(value)
    if isinstance(exemplar, float):
        return float(value)
    if isinstance(exemplar, str):
        return value
    return parse_define_value(value)


def coerce_defines(defines: Optional[Mapping[str, str]], build: Callable[..., Any]) -> Dict[str, Any]:
    """Coerce string overrides against ``build``'s signature defaults.

    Parameters without a default (or with a non-scalar default) are parsed as
    Python literals. Unknown parameter names are passed through only when the
    function accepts ``**kwargs``; otherwise a ValueError names the parameter
    so the caller can report it.
    """
    if not defines:
        return {}
    sig = inspect.signature(build)
    accepts_kwargs = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    params: Dict[str, Any] = {}
    for key, raw in defines.items():
        if key in sig.parameters:
            default = sig.parameters[key].default
            exemplar = None if default is inspect.Parameter.empty else default
            try:
                params[key] = coerce_to_type_of(raw, exemplar)
            except ValueError as e:
                raise ValueError(f"-D {key}={raw}: {e}") from None
        elif accepts_kwargs:
            params[key] = parse_define_value(raw)
        else:
            raise ValueError(
                f"-D {key}: build() has no parameter '{key}' "
                f"(accepts: {', '.join(sig.parameters) or 'none'})"
            )
    return params


def build_parameters(source_text: str):
    """The parameter names of a module-level ``build()``, read from the source without running it; None when there
    is no ``build()``, it takes ``**kwargs``, or the source does not parse (the engine then reports what it finds)."""
    try:
        tree = ast.parse(source_text)
    except SyntaxError:
        return None
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "build":
            a = node.args
            if a.kwarg is not None:
                return None
            return frozenset(p.arg for p in [*a.posonlyargs, *a.args, *a.kwonlyargs])
    return None


def lacks_build(source_text: str) -> bool:
    """Whether a program surely has no ``build()``, read without running it: nothing in it binds the name, and no
    module but the CAD packages' own is imported whole, and nothing writes names or runs text. Overrides would then do nothing."""
    try:
        tree = ast.parse(source_text)
    except SyntaxError:
        return False                                      # the engine reports the syntax
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == "build":
            return False
        if isinstance(node, ast.Name) and node.id == "build" and isinstance(node.ctx, ast.Store):
            return False
        if isinstance(node, ast.Name) and node.id in ("globals", "exec"):
            return False
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if any((a.asname or a.name) == "build" for a in node.names):
                return False
            if any(a.name == "*" for a in node.names) and getattr(node, "module", None) not in ("build123d", "voxelcad", "math"):
                return False
    return True
