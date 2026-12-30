"""Whether presets of a PrusaSlicer vendor bundle belong together.

A print or filament preset says which printers it is for: by name (``compatible_printers``), or by a condition on
the printer's settings (``compatible_printers_condition``); a filament preset can say the same of the print preset
(``compatible_prints``, ``compatible_prints_condition``). The slicer's interface offers only presets that match. A
base configuration built from names alone takes any three, so this module asks the same question of the names.

A condition is an expression such as ``printer_notes=~/.*XL.*/ and nozzle_diameter[0]!=0.8 and ! nozzle_high_flow[0]``:
``or``/``||`` binds weakest, then ``and``/``&&``, then ``==``, ``!=``, ``=~`` and ``!~``, then ``<``, ``<=``, ``>`` and
``>=``, then ``!``/``not``. A regular expression matches the whole text. What this module cannot read it does not
judge: Unreadable, never a guess.
"""

import re
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from maceff_agentcad.targets import TargetError

_TOKEN = re.compile(r"""\s*(?:
    (?P<regex>(?<=~)\s*/(?:\\.|[^/\\])*/)
  | (?P<text>"(?:\\.|[^"\\])*")
  | (?P<number>\d+\.?\d*|\.\d+)
  | (?P<name>[A-Za-z_]\w*)
  | (?P<op>==|!=|=~|!~|<=|>=|&&|\|\||[<>!()\[\]\-])
)""", re.X)
_WORDS = {"and": "&&", "or": "||", "not": "!"}


class Unreadable(ValueError):
    """A condition this module cannot read, or a setting it needs that nobody gave."""


def _tokens(text: str) -> List[Tuple[str, str]]:
    found, at = [], 0
    text = text.rstrip()
    while at < len(text):
        m = _TOKEN.match(text, at)
        if not m:
            raise Unreadable(f"cannot read {text[at:at + 20]!r}")
        kind, word = m.lastgroup, m.group(m.lastgroup).strip()
        found.append(("op", _WORDS[word]) if kind == "name" and word in _WORDS else (kind, word))
        at = m.end()
    return found


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _truth(value: Any) -> bool:
    """A value where the expression needs yes or no: a comparison's answer, or a switch, ``0`` or ``1`` in the file."""
    if isinstance(value, bool):
        return value
    if value in ("0", "1", 0.0, 1.0):
        return value in ("1", 1.0)
    raise Unreadable(f"{value!r} is neither yes nor no")


class _Reader:
    """A recursive descent over the tokens. Every part is read even when the answer is known, so that a condition
    with a slip in it is unreadable for every printer and not only for some."""

    def __init__(self, tokens: List[Tuple[str, str]], setting: Callable[[str, int], str]):
        self.tokens, self.at, self.setting = tokens, 0, setting

    def next_is(self, *ops: str) -> Optional[str]:
        if self.at < len(self.tokens):
            kind, word = self.tokens[self.at]
            if kind == "op" and word in ops:
                self.at += 1
                return word
        return None

    def take(self) -> Tuple[str, str]:
        if self.at >= len(self.tokens):
            raise Unreadable("it ends too early")
        self.at += 1
        return self.tokens[self.at - 1]

    def either(self) -> Any:
        value = self.both()
        while self.next_is("||"):
            other = self.both()
            value = _truth(value) | _truth(other)
        return value

    def both(self) -> Any:
        value = self.equal()
        while self.next_is("&&"):
            other = self.equal()
            value = _truth(value) & _truth(other)
        return value

    def equal(self) -> Any:
        value = self.compared()
        while True:
            op = self.next_is("==", "!=", "=~", "!~")
            if op is None:
                return value
            if op in ("=~", "!~"):
                kind, word = self.take()
                if kind != "regex":
                    raise Unreadable(f"{op} takes a /regular expression/, not {word!r}")
                try:
                    hit = re.fullmatch(word[1:-1].replace(r"\/", "/"), str(value), re.S) is not None
                except re.error as e:
                    raise Unreadable(f"{word}: {e}") from None
            else:
                other = self.compared()
                a, b = _number(value), _number(other)
                hit = a == b if a is not None and b is not None else str(value) == str(other)
            value = hit if op in ("==", "=~") else not hit

    def compared(self) -> Any:
        value = self.single()
        while True:
            op = self.next_is("<=", ">=", "<", ">")
            if op is None:
                return value
            a, b = _number(value), _number(self.single())
            if a is None or b is None:
                raise Unreadable(f"{op} between values that are not both numbers")
            value = {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]

    def single(self) -> Any:
        if self.next_is("!"):
            return not _truth(self.single())
        if self.next_is("-"):
            value = _number(self.single())
            if value is None:
                raise Unreadable("a minus before something that is no number")
            return -value
        if self.next_is("("):
            value = self.either()
            if not self.next_is(")"):
                raise Unreadable("a ( is not closed")
            return value
        kind, word = self.take()
        if kind == "number":
            return float(word)
        if kind == "text":
            return re.sub(r"\\(.)", r"\1", word[1:-1])
        if kind == "name":
            if word in ("true", "false"):
                return word == "true"
            index = 0
            if self.next_is("["):
                kind, number = self.take()
                if kind != "number" or not number.isdigit() or not self.next_is("]"):
                    raise Unreadable(f"{word}[: a whole number and ] are expected")
                index = int(number)
            return self.setting(word, index)
        raise Unreadable(f"{word!r} is out of place")


def holds(condition: str, settings: Mapping[str, str]) -> bool:
    """Whether ``condition`` is true of ``settings`` (a configuration's keys and values, as its file writes them).
    Unreadable when it is not an expression this module knows, or names a setting that is not there."""
    def setting(name: str, index: int) -> str:
        if name == "num_extruders" and name not in settings and "nozzle_diameter" in settings:
            return str(len(settings["nozzle_diameter"].split(",")))
        if name not in settings:
            raise Unreadable(f"there is no setting {name}")
        value = settings[name]
        if re.fullmatch(r"[-\d.%]+(,[-\d.%]+)*", value):        # one value for each extruder; the first stands for more
            values = value.split(",")
            value = values[index] if index < len(values) else values[0]
        return value[1:-1] if len(value) > 1 and value[0] == value[-1] == '"' else value

    reader = _Reader(_tokens(condition), setting)
    answer = _truth(reader.either())
    if reader.at != len(reader.tokens):
        raise Unreadable(f"{reader.tokens[reader.at][1]!r} is out of place")
    return answer


def fits(bundle, kind: str, name: str, other: str, other_name: str, settings: Mapping[str, str]) -> bool:
    """Whether preset ``name`` (a print or a filament) is for ``other_name`` (a printer, or for a filament also a
    print), whose settings are ``settings``. A preset that says nothing is for every one."""
    listed = [_unquoted(n) for n in (bundle.link(kind, name, f"compatible_{other}s") or "").split(";")]
    listed = [n for n in listed if n]
    if listed:
        return other_name in listed
    condition = _unquoted(bundle.link(kind, name, f"compatible_{other}s_condition") or "")
    return not condition or holds(condition, settings)


def _unquoted(text: str) -> str:
    text = text.strip()
    if len(text) > 1 and text[0] == text[-1] == '"' and '"' not in re.sub(r"\\.", "", text[1:-1]):
        return re.sub(r"\\(.)", r"\1", text[1:-1])
    return text


def check_names(bundle, defaults: Dict[str, str], names: Dict[str, str]) -> None:
    """TargetError for the first of three names the bundle has no preset for, with the presets that may be meant: for a
    print or a filament, those the slicer offers with the presets named before it."""
    settings, before = dict(defaults), []
    for kind in ("printer", "print", "filament"):
        have = bundle.names(kind)
        if (kind, names[kind]) in bundle.sections:            # a template (*PLA*) too: it is not offered, but it builds
            settings.update(bundle.resolve(kind, names[kind])[0])
            before.append(kind)
            continue
        offered = [n for n in have if all(_offered(bundle, kind, n, other, names[other], settings) for other in before)]
        near = [n for n in offered if all(w in n.lower() for w in names[kind].lower().split())]
        with_it = f" for {names['printer']!r}" if before else ""
        said = f"{bundle.path.name} has no {kind} preset {names[kind]!r}"
        if near:
            said += f"; presets{with_it} with that text: {_some(near)}"
        elif offered:
            said += f"; {len(offered)} preset(s){with_it}, none with that text: {_some(offered)}"
        raise TargetError(said)


def _offered(bundle, kind: str, name: str, other: str, other_name: str, settings: Mapping[str, str]) -> bool:
    try:
        return fits(bundle, kind, name, other, other_name, settings)
    except Unreadable:
        return True                                   # not judged: better named than hidden


def _some(names: List[str], most: int = 12) -> str:
    return ", ".join(names[:most]) + (f" and {len(names) - most} more" if len(names) > most else "")


def mismatches(bundle, defaults: Dict[str, str], names: Dict[str, str]) -> List[Dict[str, Any]]:
    """What does not belong together in three named presets: one record for each pair the bundle says is no pair
    (``preset``, ``name``, ``for`` and, under ``instead``, the presets of the same first name that do fit), or that
    could not be judged (``unread`` says why). Empty when the slicer would offer the three together."""
    def of(kind: str) -> Dict[str, str]:
        return {**defaults, **bundle.resolve(kind, names[kind])[0]}

    printer, sheet = of("printer"), of("print")
    found: List[Dict[str, Any]] = []
    for kind, other, settings in (("print", "printer", printer), ("filament", "printer", printer),
                                  ("filament", "print", {**printer, **sheet})):
        record = {"preset": kind, "name": names[kind], "for": other, "for_name": names[other]}
        try:
            if fits(bundle, kind, names[kind], other, names[other], settings):
                continue
        except Unreadable as e:
            found.append(dict(record, unread=str(e)))
            continue
        first = names[kind].split(" @")[0]
        instead = []
        for candidate in bundle.names(kind):
            if candidate.split(" @")[0] == first and candidate != names[kind]:
                try:
                    if fits(bundle, kind, candidate, other, names[other], settings):
                        instead.append(candidate)
                except Unreadable:
                    pass
        found.append(dict(record, instead=instead))
    return found


def sentence(record: Dict[str, Any]) -> str:
    pair = f"{record['preset']} preset {record['name']!r} and {record['for']} {record['for_name']!r}"
    if "unread" in record:
        return f"whether {pair} belong together was not judged: the condition in the bundle: {record['unread']}"
    said = f"{record['preset']} preset {record['name']!r} is not for {record['for']} {record['for_name']!r}: the slicer does not offer it there"
    return said + (f"; for that {record['for']} there is {', '.join(record['instead'][:4])}" if record["instead"] else "")
