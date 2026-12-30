"""A slip in one's own config.toml is said: the designs folder it names would quietly be another."""

import pytest

from maceff_agentcad import config
from tests.gcode_fixtures import run_cli


@pytest.fixture
def own(tmp_path, monkeypatch):
    monkeypatch.delenv(config.DESIGNS_ENV, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(config, "_SAID", set())
    (tmp_path / "maceff-agentcad").mkdir()
    return tmp_path / "maceff-agentcad" / "config.toml"


@pytest.mark.parametrize("text, says", [
    ('design_dir = "/x"\n', "design_dir is not read; the file holds designs_dir"), ('[output]\ndesigns_dir = "/x"\n', "output is not read"),
    ("designs_dir = 3\n", "designs_dir is 3, not a folder in quotes"), ("designs_dir = [\n", "cannot be read as TOML")])
def test_a_slip_is_said_once_and_the_default_is_used(own, capsys, text, says):
    own.write_text(text)
    default = config.OutputConfig().designs_dir
    assert config.default_designs_dir() == default and config.default_designs_dir() == default
    assert capsys.readouterr().err.count(says) == 1


def test_a_folder_of_the_file_s_name_is_said(own, capsys):
    own.mkdir()
    config.default_designs_dir()
    err = capsys.readouterr().err
    assert "config.toml: Is a directory" in err and "Errno" not in err


def test_a_designs_folder_that_is_a_file_is_refused_only_where_it_is_needed(own, tmp_path, capsys, monkeypatch):
    own.write_text(f'designs_dir = "{tmp_path / "later"}"\n')
    assert config.default_designs_dir() == tmp_path / "later" and capsys.readouterr().err == ""
    run_cli(capsys, "new-project", "one", "-b", tmp_path / "there")
    (tmp_path / "later").write_text("")
    rc, out, err = run_cli(capsys, "projects")
    assert rc == 1 and "which is a file" in err and len(err.strip().splitlines()) == 1
    rc, out, err = run_cli(capsys, "status", next((tmp_path / "there").rglob("maceff-agentcad.toml")).parent)
    assert rc == 0 and "one" in out, err
    rc, out, err = run_cli(capsys, "new-project", "two")
    assert rc and "Traceback" not in err and "later" in err, err
