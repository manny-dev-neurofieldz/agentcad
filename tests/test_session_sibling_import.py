"""An iteration carries the modules its source imports from its own folder, and keeps them as they were."""

import json
import os
import subprocess
import sys

import pytest

from maceff_agentcad import carried
from maceff_agentcad.config import DESIGNS_ENV, OutputConfig, ProjectConfig
from maceff_agentcad.engines import get_engine, list_engines
from maceff_agentcad.session import DesignSession, sibling_import_note, source_hash

ERROR = ["ModuleNotFoundError: No module named 'dims'"]
PART = "from build123d import *\nfrom dims import W\nresult = Box(W, 5, 3)\n"


def _needs(engine):
    return pytest.mark.skipif(engine not in list_engines() or not get_engine(engine).available(),
                              reason=f"{engine} backend not available")


#: A module that also declares a feature, on its second line.
DECLARES = "from maceff_agentcad.annotate import feature\nfeature('slab', box=(-4, -3, -2, 4, 3, 2))\nW = 7\n"


def _session(tmp_path, engine="build123d", source=PART, dims="W = 7\n"):
    (tmp_path / "dims.py").write_text(dims)
    (tmp_path / "part.py").write_text(source)
    cfg = ProjectConfig(output=OutputConfig(base_dir=tmp_path, sub_dir="designs", default_views=["iso"], image_size=64))
    cfg.engine = engine
    return DesignSession("part", get_engine(engine), config=cfg), tmp_path / "part.py"


def _width(engine, source, out):
    result = engine.export(source, out, fmt="stl")
    assert result.success, result.errors
    return result.metadata["bbox_size"][0]


@_needs("build123d")
def test_an_iteration_keeps_the_module_it_was_built_with(tmp_path):
    session, source = _session(tmp_path)
    first = session.iterate(source.read_text(), origin=source)
    assert first.render_result.success, first.render_result.errors
    assert first.modules == {"dims.py": str(tmp_path / "dims.py")} and first.metadata["bbox_size"][0] == pytest.approx(7)

    (tmp_path / "dims.py").write_text("W = 9\n")
    second = session.iterate(source.read_text(), origin=source)
    assert second.metadata["bbox_size"][0] == pytest.approx(9)
    assert second.source_hash != first.source_hash and second.report.changed is not False

    (tmp_path / "dims.py").unlink()
    session.save_state()
    session = DesignSession.load_state("part", session.engine, session.config)
    assert [it.modules for it in session.iterations] == [{"dims.py": str(tmp_path / "dims.py")}] * 2
    tag = session.tag("review")
    session.finalize()
    project = session.project.project_dir
    for copy, width in ((session.iterations[0].source_path, 7), (session.iterations[1].source_path, 9),
                        (project / "source" / "part_v1.py", 7), (tag / "source" / "part_v2.py", 9)):
        assert _width(session.engine, copy, tmp_path / "again.stl") == pytest.approx(width), copy


@_needs("build123d")
@pytest.mark.parametrize("kept_in", ["_work", "tag", "source"])
def test_iterating_a_recorded_copy_goes_back_to_the_modules_it_was_built_with(tmp_path, kept_in):
    session, source = _session(tmp_path)
    first = session.iterate(source.read_text(), origin=source)
    if kept_in == "source":
        session.finalize()
        session.reopen()
    copy = {"_work": first.source_path, "source": session.project.project_dir / "source" / "part_v1.py"}.get(kept_in)
    copy = copy or session.tag("review") / "source" / "part_v1.py"
    (tmp_path / "dims.py").write_text("W = 9\n")
    (copy.parent / "dims.py").write_text("W = 11\n")                 # what is with the copy comes first
    again = session.iterate(copy.read_text(), origin=copy)
    assert again.render_result.success, again.render_result.errors
    assert again.metadata["bbox_size"][0] == pytest.approx(7) and again.source_hash == first.source_hash
    assert again.modules == {"dims.py": str(carried.folder_of(copy) / "dims.py")}


@_needs("build123d")
def test_two_iterations_run_in_one_process_each_with_its_own_module(tmp_path):
    from maceff_agentcad.engines.build123d_worker import _execute
    session, source = _session(tmp_path)
    first = session.iterate(source.read_text(), origin=source)
    (tmp_path / "dims.py").write_text("W = 9\n")
    second = session.iterate(source.read_text(), origin=source)
    assert [_execute(str(it.source_path))["W"] for it in (first, second, first)] == [7, 9, 7]
    assert not [p for p in sys.path if str(tmp_path) in p] and "dims" not in sys.modules


@_needs("voxelcad")
def test_a_voxelcad_iteration_carries_its_modules_too(tmp_path):
    session, source = _session(tmp_path, "voxelcad", "from voxelcad import Cube\nfrom dims import W\nmodel = Cube(size=W)\n")
    it = session.iterate(source.read_text(), origin=source)
    assert it.render_result.success, it.render_result.errors
    assert list(it.modules) == ["dims.py"]


@_needs("build123d")
def test_a_new_session_does_not_find_the_modules_of_an_earlier_one(tmp_path):
    session, source = _session(tmp_path)
    session.iterate(source.read_text(), origin=source)
    session.finalize()
    session.save_state()
    session.state_file.unlink()                                      # start --force --no-archive
    (tmp_path / "dims.py").unlink()
    again = DesignSession("part", session.engine, config=session.config)
    it = again.iterate("from build123d import *\nresult = Box(4, 5, 3)\n", origin=source)
    assert it.modules == {} and not carried.folder_of(it.source_path).exists()
    assert [p.read_text() for p in it.source_path.parent.glob("stale_*/part_v1_modules/dims.py")] == ["W = 7\n"]
    again.finalize()
    assert not carried.folder_of(session.project.project_dir / "source" / "part_v1.py").exists()


@_needs("build123d")
def test_the_commands_name_what_was_carried_and_where_a_feature_was_declared(tmp_path):
    _, source = _session(tmp_path, dims=DECLARES)
    run = [sys.executable, "-c", "import sys; from maceff_agentcad.cli import main; sys.exit(main())"]
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p), **{DESIGNS_ENV: str(tmp_path / "designs")})
    for args in (["new-project", "sib", "--engine", "build123d"], ["session", "start", "sib"],
                 ["session", "iterate", "sib", str(source)]):
        done = subprocess.run(run + args, cwd=tmp_path, env=env, capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
    assert "Copied with it: dims.py" in done.stdout
    judged = subprocess.run(run + ["qc", "sib", "--json"], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert json.loads(judged.stdout)["annotations"]["features"][0]["source"] == f"{tmp_path / 'dims.py'}:2"
    state = next(tmp_path.rglob("session.json"))
    assert json.loads(state.read_text())["iterations"][0]["modules"] == {"dims.py": str(tmp_path / "dims.py")}


def test_what_is_carried_is_what_the_imports_reach(tmp_path):
    files = {"dims.py": "import deeper\n", "deeper.py": "", "unused.py": "", "json.py": "", "lazy.py": "",
             "pkg/__init__.py": "from . import inner\nfrom .unused import x\nimport shared\n", "pkg/inner.py": "", "pkg/.old/x.py": "",
             "pkg/data.csv": "", "shared.py": "", "plain/sizes.py": "", "pytest/setup.py": "", "both.py": "",
             "both/__init__.py": "", "module.py": "", "module/x.py": "", "sys.py": ""}
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    code = ("import dims, sys, pytest, both, module\nfrom pkg.inner import *\nimport plain.sizes as s\nimport json\n"
            "def f():\n    import lazy\n")
    contents, files = carried.modules_of(code, tmp_path / "part.py")
    assert files == {name: str(tmp_path / name) for name in contents}
    assert list(contents) == [
        "both/__init__.py", "deeper.py", "dims.py", "json.py", "lazy.py", "module.py", "pkg/__init__.py",
        "pkg/inner.py", "plain/sizes.py", "shared.py"]
    assert carried.modules_of("import dims\nresult = (", tmp_path / "part.py") == ({}, {})


def test_the_hash_is_the_text_alone_without_modules_and_tells_names_and_contents_apart():
    assert source_hash("a", {}) == source_hash("a") == "ca978112ca1bbdca"      # as in records written before
    hashes = [source_hash("a", m) for m in ({}, {"x.py": b""}, {"y.py": b""}, {"x.py": b"1"}, {"x.py": b"", "y.py": b""})]
    assert len(set(hashes)) == 5


@_needs("build123d")
def test_finalize_names_the_users_file_for_a_feature_a_module_declares(tmp_path):
    session, source = _session(tmp_path, dims=DECLARES)
    session.config.qc = {}
    it = session.iterate(source.read_text(), origin=source)
    assert it.metadata["qc_annotations"][0]["file"] == str(carried.folder_of(it.source_path) / "dims.py")
    session.finalize()
    assert session.qc_report["annotations"]["features"][0]["source"] == f"{tmp_path / 'dims.py'}:2"


@_needs("build123d")
def test_a_module_named_like_the_copy_is_still_the_users(tmp_path):
    session, source = _session(tmp_path, source=PART.replace("dims", "part_v1"))
    (tmp_path / "part_v1.py").write_text("W = 7\n")
    it = session.iterate(source.read_text(), origin=source)
    assert it.render_result.success, it.render_result.errors
    assert list(it.modules) == ["part_v1.py"] and it.metadata["bbox_size"][0] == pytest.approx(7)


def test_a_carried_modules_origin_is_the_file_it_was_read_from(tmp_path):
    from maceff_agentcad.session import Iteration
    it = Iteration(1, "", "", source_path=tmp_path / "_work" / "p_v1.py", origin=str(tmp_path / "p.py"), modules={"dims.py": "/elsewhere/dims.py"})
    assert it.origins() == {str(tmp_path / "_work" / "p_v1.py"): str(tmp_path / "p.py"),
                            str(tmp_path / "_work" / "p_v1_modules" / "dims.py"): "/elsewhere/dims.py"}
    it.origin = None
    assert it.origins() is None


@_needs("build123d")
def test_a_module_named_only_as_text_is_not_carried_and_the_error_says_so(tmp_path):
    session, source = _session(tmp_path, source=PART.replace("from dims import W", "W = __import__('dims').W"))
    errors = session.iterate(source.read_text(), origin=source).render_result.errors
    assert "No module named 'dims'" in errors[0]
    assert "'dims' is beside part.py" in errors[-1] and "import it with an import statement" in errors[-1]


@pytest.mark.parametrize("module", ["dims", "dims.sizes"])
def test_a_package_folder_counts_and_a_dotted_name_is_its_first_part(tmp_path, module):
    (tmp_path / "dims").mkdir()
    note = sibling_import_note([f"Traceback\nModuleNotFoundError: No module named '{module}'"], tmp_path / "part.py")
    assert note and note.startswith("'dims' is beside part.py")


def test_nothing_is_added_when_the_module_is_not_beside_the_source_or_the_error_is_another(tmp_path):
    assert sibling_import_note(ERROR, tmp_path / "part.py") is None
    (tmp_path / "dims.py").write_text("")
    assert sibling_import_note(ERROR, tmp_path / "part.py")
    assert sibling_import_note(ERROR, None) is None
    assert sibling_import_note(["NameError: name 'dims' is not defined"], tmp_path / "part.py") is None
