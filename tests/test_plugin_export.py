"""maceff_agentcad plugin export: the package's skills and reviewer agent as a Claude Code plugin, the same bytes every
time, never deleting what it did not write, and valid by ``claude plugin validate --strict`` where Claude Code is
installed."""
import json
import shutil
import stat
import subprocess
from importlib import resources

import pytest

import maceff_agentcad
from maceff_agentcad import plugin
from tests.gcode_fixtures import run_cli


def _tree(root):
    """Every file and folder under ``root``: relative path -> (mode bits, bytes or None for a folder)."""
    out = {}
    for path in sorted(root.rglob("*")):
        mode = stat.S_IMODE(path.stat().st_mode)
        out[str(path.relative_to(root))] = (mode, path.read_bytes() if path.is_file() else None)
    return out


def _shipped_skills():
    return sorted(e.name for e in (resources.files("maceff_agentcad") / "skills").iterdir()
                  if e.is_dir() and not e.name.startswith(("_", ".")))


def test_an_export_holds_the_manifest_the_skills_the_reviewer_and_the_hooks(tmp_path):
    out = tmp_path / "plug"
    written = plugin.export(out)
    rel = sorted(str(p.relative_to(out)) for p in written)
    assert rel == sorted([".claude-plugin/plugin.json", ".claude-plugin/icon.png", "README.md", "hooks/hooks.json",
                          "hooks/run.sh", "agents/design-reviewer.md"]
                         + [f"skills/{s}/SKILL.md" for s in _shipped_skills()])
    readme = (out / "README.md").read_text()
    assert "`maceff-agentcad " not in readme, "the command is maceff_agentcad"
    assert all(f"/maceff-agentcad:{s}" in readme for s in _shipped_skills()) and len(readme.split()) >= 40
    icon = (out / ".claude-plugin/icon.png").read_bytes()
    assert icon[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = int.from_bytes(icon[16:20], "big"), int.from_bytes(icon[20:24], "big")
    assert width == height and 512 <= width <= 2048 and len(icon) < 2 * 1024 * 1024
    assert len(_shipped_skills()) >= 6
    meta = json.loads((out / ".claude-plugin/plugin.json").read_text())
    assert meta["name"] == "maceff-agentcad" and meta["version"] == maceff_agentcad.__version__
    assert meta["description"] and meta["author"]["name"]
    hooked = json.loads((out / "hooks/hooks.json").read_text())["hooks"]
    assert sorted(hooked) == ["PostToolUse", "PreToolUse", "SessionStart"]
    assert hooked["PostToolUse"][0]["matcher"] == "Bash" and "matcher" not in hooked["SessionStart"][0]
    assert hooked["PreToolUse"][0]["matcher"].split("|") == ["Edit", "Write", "MultiEdit", "NotebookEdit"]
    for event, entries in hooked.items():
        (hook,) = entries[0]["hooks"]
        assert hook["type"] == "command" and hook["command"].startswith('"${CLAUDE_PLUGIN_ROOT}/hooks/run.sh" ')
    for s in _shipped_skills():
        shipped = (resources.files("maceff_agentcad") / "skills" / s / "SKILL.md").read_bytes()
        assert (out / "skills" / s / "SKILL.md").read_bytes() == shipped, f"{s} copied byte for byte"
    assert not (out / ".claude-plugin/marketplace.json").exists()
    assert not list(out.rglob("*.py")) and not (out / "policies").exists(), "no code and no copied policies"


def test_the_same_package_exports_the_same_bytes_and_modes(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    plugin.export(a, with_marketplace=True)
    plugin.export(b, with_marketplace=True)
    assert _tree(a) == _tree(b)
    modes = {mode for mode, data in _tree(a).values() if data is not None}
    folders = {mode for mode, data in _tree(a).values() if data is None}
    assert modes == {0o644, 0o755} and folders == {0o755}
    assert [p for p, (mode, data) in _tree(a).items() if data is not None and mode == 0o755] == ["hooks/run.sh"]


def test_a_marketplace_offers_the_plugin_from_its_own_folder(tmp_path):
    out = tmp_path / "plug"
    plugin.export(out, with_marketplace=True)
    market = json.loads((out / ".claude-plugin/marketplace.json").read_text())
    assert market["name"] == "maceff-agentcad" and market["description"] and market["owner"]["name"]
    assert market["plugins"] == [{"name": "maceff-agentcad", "source": "./", "description": plugin.manifest()["description"],
                                  "version": maceff_agentcad.__version__}]


def test_an_earlier_export_is_replaced_whole_so_a_stale_skill_does_not_survive(tmp_path):
    out = tmp_path / "plug"
    plugin.export(out, with_marketplace=True)
    stale = out / "skills" / "retired-skill"
    stale.mkdir()
    (stale / "SKILL.md").write_text("---\nname: retired-skill\n---\n")
    plugin.export(out)
    assert not stale.exists() and not (out / ".claude-plugin/marketplace.json").exists()
    assert (out / "skills" / _shipped_skills()[0] / "SKILL.md").is_file()
    (out / "agents" / "my-agent.md").write_text("added by hand")   # inside the four entries everything is the export's
    plugin.export(out)
    assert not (out / "agents" / "my-agent.md").exists()


def test_a_folder_that_already_exists_keeps_its_own_mode(tmp_path):
    out = tmp_path / "plug"
    out.mkdir(mode=0o700)
    out.chmod(0o700)
    plugin.export(out)
    assert stat.S_IMODE(out.stat().st_mode) == 0o700
    assert stat.S_IMODE((out / "skills").stat().st_mode) == 0o755
    fresh = tmp_path / "fresh"
    plugin.export(fresh)
    assert stat.S_IMODE(fresh.stat().st_mode) == 0o755


@pytest.mark.parametrize("setup,said", [
    (lambda d: (d / "notes.txt").write_text("mine"), "notes.txt"),
    (lambda d: ((d / "skills").mkdir(), (d / "skills" / "x.md").write_text("mine")), "not an earlier maceff_agentcad export"),
    (lambda d: ((d / ".claude-plugin").mkdir(),
                (d / ".claude-plugin" / "plugin.json").write_text('{"name": "other"}')), "not an earlier maceff_agentcad export"),
])
def test_a_folder_holding_anything_else_is_refused_and_left_alone(tmp_path, setup, said):
    out = tmp_path / "plug"
    out.mkdir()
    setup(out)
    before = _tree(out)
    with pytest.raises(plugin.PluginError, match=said):
        plugin.export(out)
    assert _tree(out) == before, "nothing removed or written"


def test_the_command_writes_the_plugin_and_refuses_with_exit_2(tmp_path, capsys):
    out = tmp_path / "plug"
    rc, printed, _ = run_cli(capsys, "plugin", "export", "--target", "claude-code", "-o", out, "--marketplace")
    assert rc == 0 and "plugin.json" in printed and "claude plugin validate --strict" in printed
    assert (out / ".claude-plugin/marketplace.json").is_file()
    (tmp_path / "busy").mkdir()
    (tmp_path / "busy" / "mine.txt").write_text("x")
    rc, _, err = run_cli(capsys, "plugin", "export", "--target", "claude-code", "-o", tmp_path / "busy")
    assert rc == 2 and err.startswith("Error:") and "mine.txt" in err
    assert run_cli(capsys, "plugin", "export", "--target", "codex", "-o", out)[0] == 2


@pytest.mark.skipif(shutil.which("claude") is None, reason="Claude Code is not installed here")
def test_claude_code_validates_the_export_strictly(tmp_path):
    out = tmp_path / "plug"
    plugin.export(out, with_marketplace=True)
    for manifest in ("plugin.json", "marketplace.json"):
        done = subprocess.run(["claude", "plugin", "validate", "--strict", "--json",
                               str(out / ".claude-plugin" / manifest)], capture_output=True, text=True, timeout=120)
        report = json.loads(done.stdout)
        assert done.returncode == 0 and report["success"], (manifest, done.stdout[-2000:])
        assert not report["manifest"]["warnings"] and not report["manifest"]["errors"]
        assert all(not c["warnings"] and not c["errors"] for c in report["contents"])
        assert "README_MISSING" not in done.stdout + done.stderr and "ICON_MISSING" not in done.stdout + done.stderr
