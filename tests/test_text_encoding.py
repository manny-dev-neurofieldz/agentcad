"""Text is read and written as UTF-8, whatever encoding the machine's own settings name."""
import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

import maceff_agentcad
from maceff_agentcad.config import DESIGNS_ENV
from maceff_agentcad.engines import get_engine

PACKAGE = Path(maceff_agentcad.__file__).parent
FILES_BY_MODE = {"open": (1, "r"), "fdopen": (1, "r"), "NamedTemporaryFile": (0, "w+b"), "TemporaryFile": (0, "w+b")}


def _unnamed(tree):
    """The calls that read or write text and name no encoding."""
    for call in (n for n in ast.walk(tree) if isinstance(n, ast.Call)):
        name = getattr(call.func, "attr", getattr(call.func, "id", ""))
        given = {k.arg: k.value for k in call.keywords}
        if "encoding" in given or ast.dump(call.func) == ast.dump(ast.parse("os.open", mode="eval").body):
            continue
        if name in ("read_text", "write_text"):
            yield call
        elif name in FILES_BY_MODE:
            at, default = FILES_BY_MODE[name]
            mode = given.get("mode", call.args[at] if len(call.args) > at else ast.Constant(default))
            if not (isinstance(mode, ast.Constant) and "b" in mode.value):
                yield call
        elif any(getattr(given.get(k), "value", None) is True for k in ("text", "universal_newlines")):
            yield call


@pytest.mark.parametrize("code, found", [
    ("p.read_text()", 1), ("p.write_text(t)", 1), ("open(p)", 1), ("open(p, 'w')", 1), ("open(p, mode=m)", 1),
    ("run(c, text=True)", 1), ("NamedTemporaryFile('w')", 1), ("open(p, 'rb')", 0), ("open(p, encoding='utf-8')", 0),
    ("NamedTemporaryFile()", 0), ("os.open(p, 0)", 0), ("run(c, capture_output=True)", 0), ("Entry(text=t)", 0),
])
def test_the_search_finds_the_calls_that_name_no_encoding(code, found):
    assert len(list(_unnamed(ast.parse(code)))) == found


def test_every_text_file_and_every_programs_text_is_read_and_written_with_a_named_encoding():
    unnamed = [f"{path.relative_to(PACKAGE)}:{call.lineno}" for path in sorted(PACKAGE.rglob("*.py"))
               for call in _unnamed(ast.parse(path.read_text(encoding="utf-8")))]
    assert not unnamed, f"name encoding=\"utf-8\" at {', '.join(unnamed)}"


@pytest.mark.skipif(not get_engine("openscad").available(), reason="openscad not available")
def test_a_session_keeps_a_source_with_other_letters_where_the_locale_is_ascii(tmp_path):
    source = tmp_path / "part.scad"
    source.write_text("// Bohrung \u00d8 5 mm\ncube(5);\n", encoding="utf-8")
    env = {**os.environ, "LC_ALL": "POSIX", "PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0",
           DESIGNS_ENV: str(tmp_path / "designs"), "PYTHONPATH": os.pathsep.join([str(PACKAGE.parent), *sys.path[1:]])}
    env.pop("PYTHONIOENCODING", None)
    for argv in (["new-project", "part"], ["session", "start", "part"], ["session", "iterate", "part", str(source)],
                 ["session", "finalize", "part"]):
        run = "import sys; from maceff_agentcad.cli import main; sys.exit(main())"
        done = subprocess.run([sys.executable, "-c", run, *argv], capture_output=True, encoding="utf-8", errors="replace", env=env, cwd=tmp_path)
        assert done.returncode == 0, (argv, done.stderr)
    assert "Bohrung \u00d8" in (tmp_path / "designs" / "part" / "index.html").read_text(encoding="utf-8")
