"""QC: the printer registry and its process defaults, the [qc] limits and the layer that set each,
the build-volume rule in the declared print pose, the qc and printers commands, and the opt-in
gate at finalize (the viewer still written, no manifest, a non-zero exit)."""

import json
from pathlib import Path

import pytest

from maceff_agentcad import printers, qc
from maceff_agentcad.config import OutputConfig, ProjectConfig
from maceff_agentcad.engine import ExportResult
from maceff_agentcad.session import DesignSession
from tests.test_session import FakeEngine


def _box_stl(path: Path, size) -> Path:
    """An ASCII STL of the box from the origin to ``size``."""
    x, y, z = size
    c = [(0, 0, 0), (x, 0, 0), (x, y, 0), (0, y, 0), (0, 0, z), (x, 0, z), (x, y, z), (0, y, z)]
    faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
             (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    lines = ["solid box"]
    for f in faces:
        lines += ["facet normal 0 0 0", "outer loop"] + [f"vertex {c[i][0]} {c[i][1]} {c[i][2]}" for i in f]
        lines += ["endloop", "endfacet"]
    path.write_text("\n".join(lines + ["endsolid box"]) + "\n")
    return path


def _box_vertices(size):
    import numpy as np
    x, y, z = size
    return np.array([(a, b, c) for a in (0, x) for b in (0, y) for c in (0, z)], dtype=float)


class FakeBoxEngine(FakeEngine):
    """Exports a real box: a ``size = x, y, z`` line in the source sets its extents."""

    def export(self, source_path, output_path, fmt="stl", defines=None):
        size = (10.0, 10.0, 10.0)
        for line in Path(source_path).read_text().splitlines():
            if line.startswith("size"):
                size = tuple(float(v) for v in line.split("=")[1].split(","))
        _box_stl(Path(output_path), size)
        return ExportResult(output_path=Path(output_path), format=fmt, metadata=self._measure(source_path))


def test_the_registry_names_each_printers_process_volume_and_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    reg = printers.registry()
    mk4, form3 = reg["mk4"], reg["form3"]
    assert (mk4.process, mk4.build_volume, mk4.nozzle_mm) == ("fdm", (250.0, 210.0, 220.0), 0.4)
    assert (form3.process, form3.build_volume) == ("resin", (145.0, 145.0, 185.0))
    assert mk4.defaults()["min_wall_mm"] == pytest.approx(0.9) and form3.defaults()["min_wall_mm"] == 0.4
    # a user file adds a printer, and a project's table replaces one by name
    (tmp_path / "cfg" / "maceff-agentcad").mkdir(parents=True)
    (tmp_path / "cfg" / "maceff-agentcad" / "printers.toml").write_text(
        '[printers.xl]\nlabel = "Large FDM"\nprocess = "fdm"\nbuild_volume = [360, 360, 360]\nnozzle_mm = 0.6\n')
    (tmp_path / "maceff-agentcad.toml").write_text(
        '[project]\nname = "p"\n[printers.mk4]\nlabel = "MK4, short Z"\nprocess = "fdm"\n'
        'build_volume = [250, 210, 180]\nnozzle_mm = 0.4\n')
    reg = printers.registry(ProjectConfig.load(tmp_path / "maceff-agentcad.toml"))
    assert reg["xl"].source.endswith("printers.toml") and reg["xl"].defaults()["min_feature_mm"] == pytest.approx(0.675)
    assert reg["mk4"].build_volume[2] == 180 and reg["mk4"].source.endswith("maceff-agentcad.toml")
    with pytest.raises(KeyError, match="form3"):
        printers.get("nope", ProjectConfig.load(tmp_path / "maceff-agentcad.toml"))


def test_a_slicer_configuration_describes_its_printer():
    p = printers.from_slicer_config({"bed_shape": "0x0,250x0,250x210,0x210", "max_print_height": "220",
                                     "nozzle_diameter": "0.4,0.4"})
    assert p.process == "fdm" and p.build_volume == (250.0, 210.0, 220.0) and p.nozzle_mm == 0.4


def test_a_part_taller_than_the_mk4_is_flagged_and_lies_down_clean():
    mk4 = printers.registry()["mk4"]
    tall = _box_vertices((20, 20, 230))
    standing = qc.check_build_volume(tall, mk4)
    assert (standing.rule, standing.severity) == ("build_volume", "error")
    assert "230" in standing.found and "220" in standing.intended and "mk4" in standing.layer
    assert qc.check_build_volume(tall, mk4, pose={"up": [1, 0, 0]}).severity == "ok"
    # long along y as built: the bed fits it only turned a quarter about z, which the finding names
    long_y = qc.check_build_volume(_box_vertices((15, 240, 10)), mk4)
    assert long_y.severity == "warning" and "spin" in long_y.sentence() and "90" in long_y.sentence()


def test_the_same_part_on_the_form3_is_judged_by_its_volume_and_resin_defaults():
    form3 = printers.registry()["form3"]
    tall = _box_vertices((20, 20, 230))
    assert qc.check_build_volume(tall, form3).severity == "error"
    assert qc.check_build_volume(tall, form3, pose={"up": [1, 0, 0]}).severity == "error"   # 230 > the bed's diagonal
    limits = qc.limits(form3, qc.QCSettings())
    assert limits["min_wall_mm"] == (0.4, "process default (resin)")
    layered = qc.limits(printers.registry()["mk4"], qc.QCSettings(limits={"min_wall_mm": 1.6}))
    assert layered["min_wall_mm"] == (1.6, "project [qc]")
    assert layered["min_feature_mm"][1] == "process default (fdm, 0.4 mm nozzle)"


def _session(tmp_path, qc_table, size):
    cfg = ProjectConfig(output=OutputConfig(base_dir=tmp_path, sub_dir="designs", default_views=["iso"]))
    cfg.qc = qc_table
    s = DesignSession("tall", FakeBoxEngine(), config=cfg)
    s.iterate(f"volume = 10\nsize = {size}\n")
    return s


def test_the_gate_holds_back_the_manifest_and_marks_the_viewer(tmp_path):
    held = _session(tmp_path / "a", {"gate": True}, "20, 20, 230")
    html = held.finalize().read_text()
    assert held.qc_failed and not (held.project.exports_dir / "tall.print.json").exists()
    assert not held._finalized                                    # held, not finalized: iterate on without reopening
    assert "QC gate failed" in html and "build_volume" in html
    lying = _session(tmp_path / "b", {"gate": True, "pose": {"up": [1, 0, 0]}}, "20, 20, 230")
    lying.finalize()
    assert not lying.qc_failed and (lying.project.exports_dir / "tall.print.json").exists()
    shown = _session(tmp_path / "c", {}, "20, 20, 230")          # a [qc] table without the gate: shown, not held
    html = shown.finalize().read_text()
    assert not shown.qc_failed and (shown.project.exports_dir / "tall.print.json").exists()
    assert "build_volume" in html and "QC gate failed" not in html
    plain = _session(tmp_path / "d", None, "20, 20, 230")         # no [qc] table: nothing runs
    html = plain.finalize().read_text()
    assert not plain.qc_failed and "build_volume" not in html


def test_qc_and_printers_commands(tmp_path, monkeypatch, capsys):
    from maceff_agentcad import cli
    proj = tmp_path / "designs" / "tall"
    proj.mkdir(parents=True)
    (proj / "maceff-agentcad.toml").write_text(f'[project]\nname = "tall"\nengine = "fake"\n'
                                        f'[output]\nbase_dir = "{tmp_path}"\nsub_dir = "designs"\ndefault_views = ["iso"]\n'
                                        '[qc]\nprinter = "mk4"\n')
    monkeypatch.setattr(cli, "_engine_for", lambda name, cfg: FakeBoxEngine())
    (proj / "tall.fake").write_text("volume = 10\nsize = 20, 20, 230\n")
    cli.main(["session", "start", str(proj)])
    cli.main(["session", "iterate", str(proj), str(proj / "tall.fake")])
    capsys.readouterr()
    with pytest.raises(SystemExit) as e:
        cli.main(["qc", str(proj), "--json"])
    assert e.value.code == 1
    report = json.loads(capsys.readouterr().out)
    assert report["printer"]["name"] == "mk4" and report["findings"][0]["rule"] == "build_volume"
    assert not report["not_measured"], "every rule with a limit is measured"
    assert {"walls", "floors", "bridges"} <= set(report["sampled"])
    cli.main(["printers", "--json"])
    names = {p["name"] for p in json.loads(capsys.readouterr().out)}
    assert {"mk4", "form3"} <= names


def test_finalize_all_exits_non_zero_when_a_part_is_held(tmp_path, monkeypatch, capsys):
    from maceff_agentcad import cli
    monkeypatch.setattr(cli, "_engine_for", lambda name, cfg: FakeBoxEngine())
    asm = tmp_path / "designs" / "asm"
    (asm / "parts").mkdir(parents=True)
    out = 'default_views = ["iso"]\n'
    (asm / "maceff-agentcad.toml").write_text(f'[project]\nname = "asm"\nengine = "fake"\nparts = ["parts/*"]\n'
                                       f'[output]\nbase_dir = "{tmp_path}"\nsub_dir = "designs"\n{out}')
    for name, size in (("short", "20, 20, 20"), ("tall", "20, 20, 230")):
        d = asm / "parts" / name
        d.mkdir()
        (d / "maceff-agentcad.toml").write_text(f'[project]\nname = "{name}"\nengine = "fake"\n'
                                         f'[output]\nbase_dir = "{asm}"\nsub_dir = "parts"\n{out}[qc]\ngate = true\n')
        (d / f"{name}.fake").write_text(f"volume = 10\nsize = {size}\n")
        cli.main(["session", "start", str(d)])
        cli.main(["session", "iterate", str(d), str(d / f"{name}.fake")])
    (asm / "asm.fake").write_text("volume = 10\n")
    cli.main(["session", "start", str(asm)])
    cli.main(["session", "iterate", str(asm), str(asm / "asm.fake")])
    with pytest.raises(SystemExit) as e:
        cli.main(["session", "finalize", str(asm), "--all"])
    assert e.value.code == 1
    assert (asm / "parts" / "short" / "exports" / "short.print.json").exists()        # the other part still finalized
    assert not (asm / "parts" / "tall" / "exports" / "tall.print.json").exists()
    assert "tall" in capsys.readouterr().err


def test_a_viewer_rebuilt_from_disk_keeps_the_gate_banner_until_a_finalize_passes(tmp_path):
    from maceff_agentcad.viewer import regenerate_from_project_dir
    held = _session(tmp_path, {"gate": True}, "20, 20, 230")
    held.finalize()
    held.save_state()
    project_dir = held.project.project_dir
    assert "QC gate failed" in regenerate_from_project_dir(project_dir, cfg=held.config).read_text()
    held.config.qc = {"gate": True, "pose": {"up": [1, 0, 0]}}        # laid down: the gate passes
    held.finalize()
    held.save_state()
    assert not held.qc_failed and "qc_banner" not in held.project.metadata
    assert "QC gate failed" not in regenerate_from_project_dir(project_dir, cfg=held.config).read_text()


def test_a_held_page_does_not_show_an_older_versions_print_settings(tmp_path):
    """Its banner says that no manifest was written; the one on disk is of the version before."""
    from maceff_agentcad.viewer import regenerate_from_project_dir
    s = _session(tmp_path, {"gate": True}, "20, 20, 20")
    assert "Printer Profile" in s.finalize().read_text()
    s.save_state()
    assert "Printer Profile" in regenerate_from_project_dir(s.project.project_dir, cfg=s.config).read_text()
    s.reopen()
    s.iterate("volume = 10\nsize = 20, 20, 230\n")
    s.finalize()
    s.save_state()
    assert s.qc_failed and (s.project.exports_dir / "tall.print.json").exists()
    page = regenerate_from_project_dir(s.project.project_dir, cfg=s.config).read_text()
    assert "QC gate failed" in page and "Printer Profile" not in page


def test_a_viewer_rebuilt_from_disk_keeps_what_qc_found(tmp_path):
    """It showed the tray's findings alone, as if the print had none."""
    from maceff_agentcad.viewer import regenerate_from_project_dir

    def said(page):
        text = page.read_text()
        return text.count("finding-rule\">build_volume<"), text.count("finding-rule\">mesh_complete<")
    s = _session(tmp_path, {}, "20, 20, 230")
    assert said(s.finalize()) == (1, 0)
    s.save_state()
    folder = s.project.project_dir
    assert said(regenerate_from_project_dir(folder, cfg=s.config)) == (1, 0)
    s.config.qc = None                                               # QC is asked no more: neither page shows it
    assert said(s.finalize()) == (0, 0)
    s.save_state()
    assert said(regenerate_from_project_dir(folder, cfg=s.config)) == (0, 0)


def test_a_tags_page_shows_the_findings_frozen_with_it(tmp_path):
    """It showed none, and a reviewer reads the frozen copy."""
    import json
    import re
    from maceff_agentcad.viewer import regenerate_from_project_dir

    def rules(tag):
        page = regenerate_from_project_dir(tag, cfg=s.config).read_text()
        assert [f["rule"] for f in json.loads((tag / "TAG.json").read_text())["findings"]] == re.findall('finding-rule">(\\w+)<', page)
        return re.findall('finding-rule">(\\w+)<', page), "Tray: no warnings" in page
    s = _session(tmp_path, {}, "20, 20, 230")
    before = s.tag("before")
    s.finalize()
    after = s.tag("after")
    s.config.qc = {"pose": {"up": [1, 0, 0]}}                        # what is asked of the part later is nothing to a tag
    s.finalize()
    assert rules(before) == ([], True)
    assert rules(after)[0] == ["build_volume", "tips_over"]
    record = json.loads((before / "TAG.json").read_text())           # a tag from before: nothing is claimed of it
    del record["findings"]
    (before / "TAG.json").write_text(json.dumps(record))
    page = regenerate_from_project_dir(before, cfg=s.config).read_text()
    assert "Tray: no warnings" not in page and "finding-rule\">" not in page


def test_qc_answers_instead_of_the_tray_only_where_it_was_asked():
    from maceff_agentcad.qc import with_tray
    tray, own = [{"rule": "mesh_complete"}, {"rule": "solid_count"}], [{"rule": "min_wall"}]
    assert with_tray(tray, {"findings": own, "instead_of": ["mesh_complete"]}) == [tray[1], *own]
    assert with_tray(tray, {"findings": own, "instead_of": []}) == [*tray, *own]
    assert with_tray(None, {"findings": own, "instead_of": []}) == own


def _assembly(tmp_path, monkeypatch, asm_qc, part_qc):
    """An assembly with one part, a bar modelled 230 mm high, started and iterated."""
    from maceff_agentcad import cli
    monkeypatch.setattr(cli, "_engine_for", lambda name, cfg: FakeBoxEngine())
    asm = tmp_path / "designs" / "asm"
    bar = asm / "parts" / "bar"
    bar.mkdir(parents=True)
    out = 'default_views = ["iso"]\n'
    (asm / "maceff-agentcad.toml").write_text(f'[project]\nname = "asm"\nengine = "fake"\nparts = ["parts/*"]\n'
                                              f'[output]\nbase_dir = "{tmp_path}"\nsub_dir = "designs"\n{out}{asm_qc}')
    (bar / "maceff-agentcad.toml").write_text(f'[project]\nname = "bar"\nengine = "fake"\n'
                                              f'[output]\nbase_dir = "{asm}"\nsub_dir = "parts"\n{out}{part_qc}')
    (bar / "bar.fake").write_text("volume = 10\nsize = 20, 20, 230\n")
    cli.main(["session", "start", str(bar)])
    cli.main(["session", "iterate", str(bar), str(bar / "bar.fake")])
    return bar


LAID, ON_END = "pose = { up = [1, 0, 0] }\n", "pose = { up = [0, 0, 1] }\n"
FROM_ASM = "[qc] pose of the assembly asm"


@pytest.mark.parametrize("asm_qc, part_qc, pose_from, tall", [
    ("[qc]\n" + LAID, "", FROM_ASM, False),                    # stage lays it down, so QC judges it lying
    ("[qc]\n" + LAID, "[qc]\ngate = true\n", FROM_ASM, False),
    ("[qc]\n" + LAID, "[qc]\n" + ON_END, "[qc] pose", True),   # the part's own word comes first
    ("[qc]\n", "[qc]\n", "as modelled", True),
    ("", "", "as modelled", True),
])
def test_a_part_is_judged_in_the_pose_its_assembly_is_staged_in(tmp_path, monkeypatch, capsys, asm_qc, part_qc, pose_from, tall):
    from maceff_agentcad import cli
    from maceff_agentcad.config import find_project
    bar = _assembly(tmp_path, monkeypatch, asm_qc, part_qc)
    capsys.readouterr()
    try:
        status = cli.main(["qc", str(bar), "--json"]) or 0
    except SystemExit as e:
        status = e.code
    report = json.loads(capsys.readouterr().out)
    assert report["pose_from"] == pose_from
    # lying down it fits (turned on the bed, a warning says); on end it is 230 mm against the printer's 220
    assert any(f["rule"] == "build_volume" and f["severity"] == "error" for f in report["findings"]) == tall
    assert (status == 1) == tall
    monkeypatch.chdir(bar)                                     # the same from inside the part's folder
    assert (find_project(Path(".")).assembly() or find_project(bar)).name == "asm"


def test_an_assembly_in_an_assembly_asks_the_one_above(tmp_path, monkeypatch):
    from maceff_agentcad.config import find_project
    bar = _assembly(tmp_path, monkeypatch, "", "")
    (tmp_path / "designs" / "maceff-agentcad.toml").write_text('[project]\nname = "whole"\nparts = ["*"]\n[qc]\n' + LAID)
    for folder in (bar, bar.parent.parent):                       # as stage asks for the plate of the middle one
        found = qc.settings_with_assembly(find_project(folder))
        assert found.pose == {"up": [1, 0, 0]} and found.pose_from == "[qc] pose of the assembly whole"


def test_a_print_job_in_a_projects_folder_is_no_part_of_it(tmp_path):
    from maceff_agentcad.config import ProjectConfig
    (tmp_path / "maceff-agentcad.toml").write_text('[project]\nname = "J"\nparts = ["*"]\n[qc]\n' + LAID)
    (tmp_path / "job1").mkdir()
    (tmp_path / "job1" / "job.toml").write_text('[print]\nmaterial = "PLA"\n')
    assert qc.settings_with_assembly(ProjectConfig.load(tmp_path / "job1" / "job.toml")) is None


@pytest.mark.parametrize("mistake", ['pose = "up"', "pose = { up = [0, 0, 0] }", 'limits = { min_wall_mm = "thin" }', "severity = 3"])
def test_a_mistake_in_the_assemblys_qc_is_not_its_parts(tmp_path, monkeypatch, capsys, mistake):
    from maceff_agentcad import cli
    bar = _assembly(tmp_path, monkeypatch, "[qc]\n" + mistake + "\n", "[qc]\ngate = false\n")
    asm = bar.parent.parent
    capsys.readouterr()
    cli.main(["session", "finalize", str(bar)])
    err = capsys.readouterr().err
    assert f"Warning: {asm / 'maceff-agentcad.toml'}: [qc]" in err and "judged without it" in err
    with pytest.raises(ValueError, match=r"maceff-agentcad.toml: \[qc\]"):          # the assembly's own is still an error
        from maceff_agentcad.config import find_project
        qc.settings(find_project(asm))


def test_a_folder_the_assembly_does_not_list_is_no_part_of_it(tmp_path, monkeypatch):
    from maceff_agentcad.config import find_project
    bar = _assembly(tmp_path, monkeypatch, "[qc]\n" + LAID, "")
    asm = bar.parent.parent
    (asm / "maceff-agentcad.toml").write_text((asm / "maceff-agentcad.toml").read_text().replace('"parts/*"', '"others/*"'))
    assert find_project(bar).assembly() is None and qc.settings_with_assembly(find_project(bar)) is None
    (asm / "maceff-agentcad.toml").write_text("[project")      # and one that can't be read is passed over
    assert find_project(bar).assembly() is None


@pytest.mark.parametrize("key, value", [("severity", "error"), ("limits", [1]), ("pose", "up")])
def test_a_qc_key_that_should_be_a_table_says_what_one_looks_like(key, value):
    with pytest.raises(ValueError, match=rf"\[qc\] can't be used: {key} is a table, such as {{ .* }}, not "):
        qc.settings(ProjectConfig(qc={key: value}))
