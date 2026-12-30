"""Parameter override coercion shared by the Python-source engines.

The rule under test: a ``-D name=value`` string becomes the type of
``build()``'s default for that name, a typo in the value is an error rather
than a silent string, and an unknown name is rejected unless the function
takes ``**kwargs``.
"""

import os
import runpy

import pytest

from maceff_agentcad.params import coerce_defines, coerce_to_type_of, parse_define_value


def build(size=10, ratio=0.5, mirror=False, label="a", raw=None):
    return None


def build_kwargs(size=10, **extra):
    return None


def test_values_take_the_type_of_the_default():
    params = coerce_defines({"size": "20", "ratio": "0.25", "mirror": "yes", "label": "7"}, build)
    assert params == {"size": 20, "ratio": 0.25, "mirror": True, "label": "7"}
    assert isinstance(params["size"], int) and isinstance(params["ratio"], float)


def test_a_typo_in_a_typed_value_is_an_error_not_a_string():
    with pytest.raises(ValueError):
        coerce_defines({"size": "twenty"}, build)
    with pytest.raises(ValueError):
        coerce_to_type_of("maybe", True)


def test_untyped_defaults_parse_as_literals_and_fall_back_to_text():
    assert coerce_defines({"raw": "[1, 2]"}, build) == {"raw": [1, 2]}
    assert coerce_defines({"raw": "plain text"}, build) == {"raw": "plain text"}
    assert parse_define_value("3.5") == 3.5 and parse_define_value("abc") == "abc"


def test_unknown_names_are_rejected_unless_kwargs_are_accepted():
    with pytest.raises(ValueError) as exc:
        coerce_defines({"nope": "1"}, build)
    assert "nope" in str(exc.value) and "size" in str(exc.value)
    assert coerce_defines({"nope": "1", "size": "3"}, build_kwargs) == {"nope": 1, "size": 3}


def test_no_overrides_is_an_empty_mapping():
    assert coerce_defines(None, build) == {}
    assert coerce_defines({}, build) == {}


# --- reading a source's parameters without running it -------------------------------------------------------

def test_build_parameters_are_read_from_the_signature_not_run():
    from maceff_agentcad.params import build_parameters
    text = "raise SystemExit('never run')\n\ndef build(size=6.0, *, wall=1, flat=True):\n    pass\n"
    assert build_parameters(text) == {"size", "wall", "flat"}


def test_build_parameters_cannot_tell_without_a_closed_build():
    from maceff_agentcad.params import build_parameters
    assert build_parameters("def build(size=1, **more):\n    pass\n") is None     # takes any name
    assert build_parameters("result = 1\n") is None                               # no build(): harvested by name
    assert build_parameters("def build(:\n") is None                              # the engine reports the syntax


def test_openscad_parameters_are_the_top_level_assignments():
    from maceff_agentcad.engines.openscad import top_level_assignments
    text = ('size = 6; // width = 3\n/* depth = 2 */ label = "a = b";\nh=2;\n'
            'module m(r = 1) { inner = 2; }\nfunction f(x = 1) = x;\ncube([size, 4, h]);\nok = size == 6;\n')
    assert top_level_assignments(text) == {"size", "label", "h", "ok"}


def test_openscad_parameters_cannot_be_told_when_another_file_is_included():
    from maceff_agentcad.engines.openscad import top_level_assignments
    assert top_level_assignments("include <lib.scad>\nsize = 6;\n") is None
    assert top_level_assignments("use <lib.scad>\nsize = 6;\n") is None


def test_a_program_lacks_build_only_when_nothing_can_bring_one():
    from maceff_agentcad.params import lacks_build
    assert lacks_build("from build123d import *\nresult = Box(1, 1, 1)\n")
    for brings in ("def build(size=1):\n    pass\n", "build = lambda size=1: size\n", "from parts import build\n",
                   "from parts import make as build\n", "from parts import *\n", "try:\n    def build(a=1): pass\nexcept E: pass\n",
                   "def build(:\n", "globals()['build'] = lambda a=1: a\n", "exec(open('b.py').read())\n"):
        assert not lacks_build(brings), brings


@pytest.mark.parametrize("files, place", [
    ({"part.py": "x = 1\nresult = Box(1,1\n"}, "(part.py line 2: result = Box(1,1)"),
    ({"part.py": "import helper_a\n", "helper_a.py": "x = (1,\n"}, "(helper_a.py line 1: x = (1,)"),
    ({"part.py": "from sub_a import lib\nlib.make()\n", "sub_a/lib.py": "def make():\n    return 1 / 0\n"},
     f"({os.path.join('sub_a', 'lib.py')} line 2: return 1 / 0)"),
    # a package below the program is not the user's: the line that called it is
    ({"part.py": "import pack_a\npack_a.go()\n", "site-packages/pack_a.py": "def go():\n    return 1 / 0\n"},
     "(part.py line 2: pack_a.go())"),
])
def test_an_error_names_the_users_line_wherever_it_lies(tmp_path, monkeypatch, files, place):
    from maceff_agentcad.engines.subprocess_worker import place_in_source
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(text)
    for folder in (tmp_path / "site-packages", tmp_path):
        monkeypatch.syspath_prepend(str(folder))
    with pytest.raises(Exception) as failed:
        runpy.run_path(str(tmp_path / "part.py"))
    assert place_in_source(failed.value, str(tmp_path / "part.py")) == " " + place


@pytest.mark.parametrize("argv, said", [
    (["fit", "A", "B", "--offset=[0, 0, 1]"], "--offset: '[0, 0, 1]' is not three numbers separated by commas"),
    (["fit", "A", "B", "--offset=0,0"], "--offset: '0,0' is not three numbers"),
    (["fit", "A", "B", "--offset=0,0,nan"], "--offset: '0,0,nan' is not three numbers"),
    (["fit", "A", "B", "--spin", "nan"], "--spin nan: a finite number is needed"),
    (["fit", "A", "B", "--window", "1,2,3,4,5,6"], "expected NAME=x0,y0,z0,x1,y1,z1"),
    (["fit", "A", "B", "--window", "h=a,b,c,d,e,f"], "is not six numbers"),
    (["fit", "A", "B", "--window", "h=3,3,3,-3,-3,-3"], "x0 is 3 and x1 is -3; the first corner is the lower one"),
    (["fit", "A", "B", "--map", "offset=1,2"], "--map offset: '1,2' is not three numbers"),
    (["fit", "A", "B", "--map", "spin=x"], "--map spin: 'x' is not a number"),
    (["fit", "A", "B", "--sweep", "z", "--sweep-steps", "0"], "--sweep-steps 0"),
    (["fit", "A", "B", "--sweep", "z", "--travel", "0"], "--travel 0"),
    (["fit", "A", "B", "--step", "0"], "--step 0"),
    (["compare", "A", "B", "--window", "w=1,2,3"], "expected NAME=x0,y0,x1,y1"),
    (["probe", "section", "A", "--planes", "z=x"], "plane spec 'z=x': 'x' is not a number"),
    (["probe", "section", "A", "--planes", "w=1"], "expected x=|y=|z="),
    (["variants", "A", "--sweep", "size=1,b"], "every value is a number"),
    (["variants", "A", "--sweep", "size=1,nan"], "every value is a number"),
])
def test_an_option_with_a_value_it_does_not_take_is_refused_by_name(tmp_path, capsys, argv, said):
    """Not a traceback, not an answer to another question, and (an offset of nan) not a run without an end."""
    pytest.importorskip("build123d")
    from maceff_agentcad.cli import main
    source = tmp_path / "part.py"
    source.write_text("from build123d import *\n\ndef build(size=4.0):\n    return Box(size, 3, 2)\n")
    with pytest.raises(SystemExit) as end:
        main([str(source) if word in ("A", "B") else word for word in argv])
    assert end.value.code == 2 and said in capsys.readouterr().err
