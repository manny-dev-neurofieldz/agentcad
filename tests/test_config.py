"""Per-engine settings: parsed generically, delivered to the engine, visible in argv."""

from pathlib import Path

import pytest

from maceff_agentcad.camera import STANDARD_PRESETS
from maceff_agentcad.config import ProjectConfig, generate_config_template
from maceff_agentcad.engines import get_engine, list_engines

TOML = """
[project]
name = "cfgtest"
engine = "voxelcad"

[engine.openscad]
fa = 2.0
fs = 1.0
colorscheme = "Tomorrow"

[engine.build123d]
tolerance = 0.01

[engine.voxelcad]
voxel_size = 0.5
"""


@pytest.fixture
def cfg(tmp_path) -> ProjectConfig:
    path = tmp_path / "maceff-agentcad.toml"
    path.write_text(TOML)
    return ProjectConfig.load(path)


def test_every_engine_table_is_parsed(cfg):
    assert cfg.engine == "voxelcad"
    assert cfg.engine_settings("openscad") == {"fa": 2.0, "fs": 1.0, "colorscheme": "Tomorrow"}
    assert cfg.engine_settings("build123d") == {"tolerance": 0.01}
    assert cfg.engine_settings("voxelcad") == {"voxel_size": 0.5}
    assert cfg.engine_settings("nonexistent") == {}


def test_engine_settings_returns_a_copy(cfg):
    table = cfg.engine_settings("openscad")
    table["fa"] = 99
    assert cfg.engine_settings("openscad")["fa"] == 2.0


def test_legacy_openscad_dataclass_still_works(cfg):
    osc = cfg.get_openscad_config()
    assert (osc.fa, osc.fs, osc.colorscheme) == (2.0, 1.0, "Tomorrow")
    assert osc.backend == "Manifold"  # untouched default


@pytest.mark.skipif("openscad" not in list_engines(), reason="OpenSCAD engine not registered")
def test_openscad_settings_change_the_render_command(cfg, tmp_path):
    """[engine.openscad] fa/fs/colorscheme land in the argv OpenSCAD is invoked with."""
    engine = get_engine("openscad", settings=cfg.engine_settings("openscad"))
    args = engine.render_args(Path("model.scad"), tmp_path / "iso.png", STANDARD_PRESETS["iso"], 256)
    assert "$fa=2.0" in args and "$fs=1.0" in args
    assert "--colorscheme=Tomorrow" in args
    assert "--projection=ortho" not in args
    ortho = engine.render_args(Path("model.scad"), tmp_path / "front.png", STANDARD_PRESETS["front"], 256)
    assert "--projection=ortho" in ortho
    export = engine.export_args(Path("model.scad"), tmp_path / "m.3mf", fmt="3mf", defines={"w": "5"})
    assert export[-4:-2] == ["-o", str(tmp_path / "m.3mf")] or "-o" in export
    assert "--export-format" in export and "3mf" in export
    assert "w=5" in export


def test_show_lists_every_engine_table(cfg):
    text = cfg.show()
    assert "[engine.openscad]" in text and "[engine.build123d]" in text


def test_template_names_all_three_engines():
    text = generate_config_template("demo", "", "voxelcad")
    assert 'engine = "voxelcad"' in text
    for name in ("openscad", "voxelcad", "build123d"):
        assert f"[engine.{name}]" in text


def _session_folder(folder):
    """Where a session started on the project in ``folder`` writes: its designs dir plus the folder's name."""
    from maceff_agentcad.config import find_project
    from maceff_agentcad.output import DesignProject
    cfg = find_project(folder)
    return DesignProject(Path(folder).name, cfg.output).project_dir.resolve()


def test_a_new_project_keeps_its_outputs_in_its_own_folder(tmp_path, capsys):
    from maceff_agentcad.cli import main
    main(["new-project", "demo", "-b", str(tmp_path), "-e", "build123d"])
    folder = tmp_path / "mechanical_designs" / "demo"
    assert (folder / "maceff-agentcad.toml").is_file()
    assert _session_folder(folder) == folder.resolve()


def test_config_init_anywhere_keeps_outputs_in_that_folder(tmp_path, monkeypatch, capsys):
    from maceff_agentcad.cli import main
    folder = tmp_path / "elsewhere" / "bracket"
    folder.mkdir(parents=True)
    monkeypatch.chdir(folder)
    main(["config-init"])
    assert _session_folder(folder) == folder.resolve()


def test_a_project_with_only_the_old_file_is_not_read_and_says_how_to_rename_it(tmp_path, capsys):
    from maceff_agentcad.config import ProjectConfig, find_project
    (tmp_path / "agentcad.toml").write_text('[project]\nname = "old"\n')
    inner = tmp_path / "src"
    inner.mkdir()
    assert ProjectConfig.discover(inner) is None
    assert find_project(tmp_path) is None
    err = capsys.readouterr().err
    assert err.count("agentcad.toml") >= 1 and "maceff-agentcad.toml" in err
    assert str(tmp_path / "agentcad.toml") in err


def test_the_new_file_wins_and_the_old_one_beside_it_says_nothing(tmp_path, capsys):
    from maceff_agentcad.config import ProjectConfig
    (tmp_path / "agentcad.toml").write_text('[project]\nname = "old"\n')
    (tmp_path / "maceff-agentcad.toml").write_text('[project]\nname = "new"\n')
    assert ProjectConfig.discover(tmp_path).name == "new"
    assert capsys.readouterr().err == ""


def test_an_old_table_in_the_new_file_is_named_as_ignored(tmp_path, capsys):
    from maceff_agentcad.config import ProjectConfig
    (tmp_path / "maceff-agentcad.toml").write_text('[agentcad]\nversion = "9"\n\n[project]\nname = "p"\n')
    cfg = ProjectConfig.load(tmp_path / "maceff-agentcad.toml")
    assert cfg.version != "9"
    assert "[agentcad]" in capsys.readouterr().err


def test_project_names_are_looked_up_where_the_environment_or_user_config_says(tmp_path, monkeypatch, capsys):
    from maceff_agentcad.cli import main
    from maceff_agentcad.config import default_designs_dir

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.delenv("MACEFF_AGENTCAD_DESIGNS_DIR", raising=False)
    (tmp_path / "xdg" / "maceff-agentcad").mkdir(parents=True)
    (tmp_path / "xdg" / "maceff-agentcad" / "config.toml").write_text(f'designs_dir = "{tmp_path / "from_user"}"\n')
    assert default_designs_dir() == tmp_path / "from_user"
    monkeypatch.setenv("MACEFF_AGENTCAD_DESIGNS_DIR", str(tmp_path / "from_env"))   # the environment wins
    assert default_designs_dir() == tmp_path / "from_env"

    main(["new-project", "widget", "-e", "build123d"])                     # created where its name is found
    assert (tmp_path / "from_env" / "widget" / "maceff-agentcad.toml").is_file()
    capsys.readouterr()
    main(["projects"])
    assert "widget" in capsys.readouterr().out


def test_a_broken_user_config_falls_back_with_a_warning(tmp_path, monkeypatch, capsys):
    from maceff_agentcad.config import OutputConfig, default_designs_dir

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv("MACEFF_AGENTCAD_DESIGNS_DIR", raising=False)
    (tmp_path / "maceff-agentcad").mkdir()
    (tmp_path / "maceff-agentcad" / "config.toml").write_text("designs_dir = [\n")
    assert default_designs_dir() == OutputConfig().designs_dir
    assert "config.toml" in capsys.readouterr().err


def test_the_project_above_the_working_folder_is_found_from_a_relative_path(tmp_path, monkeypatch):
    """`cd project/source; maceff_agentcad render part.py` reads the project's engine and settings."""
    (tmp_path / "source").mkdir()
    (tmp_path / "maceff-agentcad.toml").write_text('[project]\nname = "p"\nengine = "build123d"\n')
    monkeypatch.chdir(tmp_path / "source")
    found = ProjectConfig.discover(Path("part.py").parent)
    assert found is not None and found.engine == "build123d"


def test_status_counts_every_format_finds_a_part_and_fails_on_a_wrong_name(tmp_path, monkeypatch, capsys):
    from maceff_agentcad.cli import main
    monkeypatch.setenv("MACEFF_AGENTCAD_DESIGNS_DIR", str(tmp_path))
    main(["new-project", "frame", "-e", "build123d"])
    toml = tmp_path / "frame" / "maceff-agentcad.toml"
    toml.write_text(toml.read_text().replace("[project]\n", '[project]\nparts = ["mechanical_designs/*"]\n', 1))
    main(["new-project", "bar", "-e", "build123d", "-b", str(tmp_path / "frame")])
    for name in ("bar_v1.stl", "bar_v1.step", "bar_v2.step"):
        (tmp_path / "frame" / "mechanical_designs" / "bar" / "exports" / name).write_text("x")
    capsys.readouterr()

    main(["status", "bar"])                                                     # by its own name, as the session finds it
    out = capsys.readouterr().out
    assert "Name: bar" in out and "1 STLs, 2 STEPs, 0 manifests" in out
    assert "[engine.openscad]" not in out or "(only for a source of that engine: this project's is build123d)" in out

    with pytest.raises(SystemExit) as stop:
        main(["status", "nosuch"])
    assert stop.value.code == 1 and "project not found: nosuch" in capsys.readouterr().err


def test_a_project_is_found_from_here_and_past_another_ones_mistake(tmp_path, monkeypatch, capsys):
    from maceff_agentcad.cli import main
    monkeypatch.setenv("MACEFF_AGENTCAD_DESIGNS_DIR", str(tmp_path))
    for folder, text in (("aa", "[project\n"), ("asm", '[project]\nname = "asm"\nparts = ["parts/*"]\n'),
                         ("asm/parts/bad", "[project\n"), ("asm/parts/k", '[project]\nname = "k"\n')):
        (tmp_path / folder).mkdir(parents=True)
        (tmp_path / folder / "maceff-agentcad.toml").write_text(text)

    main(["status", "k"])
    said = capsys.readouterr()
    assert "Name: k" in said.out and said.err.count("Warning:") == 1 and "aa" in said.err
    with pytest.raises(SystemExit):
        main(["status", "nosuch"])
    assert "project not found: nosuch" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["status", "bad"])                                                 # the one that was asked for says its own
    assert "project not found" not in capsys.readouterr().err

    monkeypatch.chdir(tmp_path / "asm" / "parts" / "k")
    for given, name in ((".", "k"), ("./", "k"), ("../k", "k"), ("../..", "asm")):
        main(["status", given])
        assert f"Name: {name}\n" in capsys.readouterr().out
