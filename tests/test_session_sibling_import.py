"""An iteration renders a copy of the source, so a module kept beside the source isn't found; the error says why."""

import pytest

from maceff_agentcad.config import OutputConfig, ProjectConfig
from maceff_agentcad.engines import get_engine, list_engines
from maceff_agentcad.session import DesignSession, sibling_import_note

ERROR = ["ModuleNotFoundError: No module named 'dims'"]


@pytest.mark.skipif("build123d" not in list_engines() or not get_engine("build123d").available(),
                    reason="build123d backend not available")
def test_an_iteration_says_why_a_module_beside_its_source_is_not_found(tmp_path):
    cfg = ProjectConfig(output=OutputConfig(base_dir=tmp_path, sub_dir="designs", default_views=["iso"], image_size=64))
    (tmp_path / "dims.py").write_text("W = 7\n")
    source = tmp_path / "part.py"
    source.write_text("from build123d import *\nfrom dims import W\nresult = Box(W, 5, 3)\n")
    session = DesignSession("part", get_engine("build123d"), config=cfg)
    errors = session.iterate(source.read_text(), origin=source).render_result.errors
    assert "No module named 'dims'" in errors[0]
    assert "'dims' is beside part.py" in errors[-1] and "copy of the source file alone" in errors[-1]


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
