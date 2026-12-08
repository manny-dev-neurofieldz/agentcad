"""The page check names why no browser can run, before Playwright's generic error."""

import json
import struct
import sys

import pytest

from maceff_agentcad import cli, webdebug

FIX = "python -m playwright install chromium"


def _pkg(tmp_path, revision="1228", names=("chromium", "chromium-headless-shell")):
    pkg = tmp_path / "site" / "playwright"
    (pkg / "driver" / "package").mkdir(parents=True)
    (pkg / "driver" / "package" / "browsers.json").write_text(
        json.dumps({"browsers": [{"name": n, "revision": revision} for n in names]}))
    return pkg


def _elf(path, machine, data=1):
    """A 20-byte ELF header: magic, class, data order, then e_machine at offset 18."""
    path.parent.mkdir(parents=True, exist_ok=True)
    order = "<" if data == 1 else ">"
    head = b"\x7fELF" + bytes([2, data, 1]) + bytes(9) + struct.pack(order + "HH", 2, machine)
    path.write_bytes(head + bytes(40))


def _browser(cache, revision="1228", machine=62):
    _elf(cache / f"chromium_headless_shell-{revision}" / "chrome-headless-shell-linux64" / "chrome-headless-shell",
         machine)


def test_a_working_setup_has_no_problem(tmp_path):
    cache = tmp_path / "cache"
    _browser(cache)
    assert webdebug.browser_problem(_pkg(tmp_path), cache, "x86_64") is None


def test_no_playwright_names_the_install(tmp_path):
    msg = webdebug.browser_problem(None, tmp_path / "cache", "x86_64")
    assert "Playwright is not installed" in msg and "pip install playwright" in msg and FIX in msg
    assert "\n" not in msg


def test_a_missing_build_names_the_build_and_where_it_looked(tmp_path):
    cache = tmp_path / "cache"
    _browser(cache, revision="1100")                      # another build is there, the expected one is not
    msg = webdebug.browser_problem(_pkg(tmp_path, "1228"), cache, "x86_64")
    assert "1228" in msg and str(cache) in msg and FIX in msg and "\n" not in msg
    assert "chromium_headless_shell-1228" in msg


def test_a_browser_built_for_another_architecture_is_named(tmp_path):
    cache = tmp_path / "cache"
    _browser(cache, machine=183)                          # aarch64 binary on an x86_64 host
    msg = webdebug.browser_problem(_pkg(tmp_path), cache, "x86_64")
    assert "aarch64" in msg and "x86_64" in msg and FIX in msg and "\n" not in msg


@pytest.mark.parametrize("machine", ["aarch64", "arm64"])
def test_arm_hosts_match_an_arm_binary(tmp_path, machine):
    cache = tmp_path / "cache"
    _browser(cache, machine=183)
    assert webdebug.browser_problem(_pkg(tmp_path), cache, machine) is None


def test_a_big_endian_header_is_read_too(tmp_path):
    cache = tmp_path / "cache"
    _elf(cache / "chromium_headless_shell-1228" / "chrome-headless-shell-linux64" / "chrome-headless-shell", 62, data=2)
    assert webdebug.browser_problem(_pkg(tmp_path), cache, "x86_64") is None


def test_a_file_that_is_not_elf_is_not_judged(tmp_path):
    cache = tmp_path / "cache"
    exe = cache / "chromium_headless_shell-1228" / "chrome-headless-shell-linux64" / "chrome-headless-shell"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"#!/bin/sh\n")
    assert webdebug.browser_problem(_pkg(tmp_path), cache, "x86_64") is None


def test_the_full_chromium_build_also_counts(tmp_path):
    cache = tmp_path / "cache"
    _elf(cache / "chromium-1228" / "chrome-linux64" / "chrome", 62)
    assert webdebug.browser_problem(_pkg(tmp_path), cache, "x86_64") is None


def test_the_cache_dir_follows_the_environment(tmp_path):
    assert webdebug.browsers_cache_dir({"PLAYWRIGHT_BROWSERS_PATH": str(tmp_path / "b")}, tmp_path) == tmp_path / "b"
    assert webdebug.browsers_cache_dir({}, tmp_path).name == "ms-playwright"


def test_the_command_stops_with_the_cause_and_a_nonzero_status(tmp_path, monkeypatch, capsys):
    page = tmp_path / "p.html"
    page.write_text("<html></html>")
    monkeypatch.setattr(webdebug, "browser_problem", lambda *a, **k: f"no browser here; run {FIX}")
    monkeypatch.setattr(webdebug, "check_html", lambda *a, **k: pytest.fail("the browser must not be launched"))
    monkeypatch.setattr(sys, "argv", ["maceff-agentcad", "check", str(page)])
    with pytest.raises(SystemExit) as e:
        cli.main()
    assert e.value.code != 0
    err = capsys.readouterr().err
    assert "no browser here" in err and FIX in err


MAC_ARM = "chromium-1228/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
OTHER_LAYOUTS = [
    MAC_ARM,
    "chromium-1228/chrome-mac-x64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
    "chromium-1228/chrome-mac/Chromium.app/Contents/MacOS/Chromium",
    "chromium_headless_shell-1228/chrome-headless-shell-mac-arm64/chrome-headless-shell",
    "chromium_headless_shell-1228/chrome-headless-shell-mac-x64/chrome-headless-shell",
    "chromium-1228/chrome-win64/chrome.exe", "chromium-1228/chrome-win/chrome.exe",
    "chromium_headless_shell-1228/chrome-headless-shell-win64/chrome-headless-shell.exe",
    "chromium_headless_shell-1228/chrome-linux/headless_shell", "chromium-1228/chrome-linux/chrome"]


@pytest.mark.parametrize("rel", OTHER_LAYOUTS)
def test_a_cache_in_the_mac_or_windows_layout_is_found_and_not_judged_by_architecture(tmp_path, rel):
    cache = tmp_path / "cache"
    exe = cache / rel
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"\xcf\xfa\xed\xfe" + bytes(40))        # Mach-O or PE bytes: not ELF
    assert webdebug.browser_problem(_pkg(tmp_path), cache, "arm64") is None


def test_the_windows_cache_dir_is_under_local_app_data(tmp_path, monkeypatch):
    monkeypatch.setattr(webdebug.sys, "platform", "win32")
    got = webdebug.browsers_cache_dir({"LOCALAPPDATA": str(tmp_path / "L")}, tmp_path)
    assert got == tmp_path / "L" / "ms-playwright"
