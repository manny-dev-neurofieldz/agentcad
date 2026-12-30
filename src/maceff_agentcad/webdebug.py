"""Headless browser debugging for HTML viewer pages.

Opens an HTML file in headless Chromium via Playwright, captures JS console
errors, and reports them. Used to validate that three.js, highlight.js,
and STL viewer components load correctly.

Usage:
    from maceff_agentcad.webdebug import check_html
    errors = check_html("/path/to/index.html")
    for e in errors:
        print(e)

CLI:
    maceff_agentcad check /path/to/index.html
"""

import asyncio
import json
import os
import platform
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from maceff_agentcad.textfile import cut_page

INSTALL_FIX = "python -m playwright install chromium"
# ELF e_machine values of the architectures a Chromium build comes in
_ELF_MACHINES = {3: "i386", 40: "arm", 62: "x86_64", 183: "aarch64"}
_MACHINE_ALIASES = {"amd64": "x86_64", "x64": "x86_64", "arm64": "aarch64", "armv8l": "arm", "armv7l": "arm",
                    "i686": "i386", "i586": "i386"}
# where a build keeps its executable, by build folder prefix
_MAC_APP = "Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
_EXECUTABLES = {"chromium_headless_shell": ["chrome-headless-shell-linux64/chrome-headless-shell",
                                            "chrome-linux/headless_shell",
                                            "chrome-headless-shell-mac-arm64/chrome-headless-shell",
                                            "chrome-headless-shell-mac-x64/chrome-headless-shell",
                                            "chrome-headless-shell-win64/chrome-headless-shell.exe"],
                "chromium": ["chrome-linux64/chrome", "chrome-linux/chrome",
                             "chrome-mac-arm64/" + _MAC_APP, "chrome-mac-x64/" + _MAC_APP,
                             "chrome-mac/Chromium.app/Contents/MacOS/Chromium",
                             "chrome-win64/chrome.exe", "chrome-win/chrome.exe"]}


def browsers_cache_dir(env=None, home=None) -> Path:
    """Where Playwright keeps its browsers: PLAYWRIGHT_BROWSERS_PATH when set, else the per-user cache."""
    env = os.environ if env is None else env
    given = env.get("PLAYWRIGHT_BROWSERS_PATH")
    if given and given != "0":
        return Path(given)
    home = Path.home() if home is None else Path(home)
    if sys.platform == "win32":
        return Path(env.get("LOCALAPPDATA") or home / "AppData" / "Local") / "ms-playwright"
    if sys.platform == "darwin":
        return home / "Library" / "Caches" / "ms-playwright"
    return home / ".cache" / "ms-playwright"


def _playwright_dir() -> Optional[Path]:
    import importlib.util
    spec = importlib.util.find_spec("playwright")
    return Path(spec.origin).parent if spec and spec.origin else None


def _elf_machine(path: Path) -> Optional[str]:
    """The architecture an ELF file was built for, read from its header; None when it is not ELF or unreadable."""
    try:
        with open(path, "rb") as f:
            head = f.read(20)
    except OSError:
        return None
    if len(head) < 20 or head[:4] != b"\x7fELF":
        return None
    code = int.from_bytes(head[18:20], "little" if head[5] == 1 else "big")
    return _ELF_MACHINES.get(code, f"machine {code}")


def browser_problem(pkg_dir, cache_dir, machine: Optional[str] = None) -> Optional[str]:
    """One line naming why no browser can run here, or None when one can: Playwright is missing, the build the
    installed Playwright expects is not in the browser cache, or the cached executable is built for another
    architecture than MACHINE (default: this host's). Every message names the fix."""
    if pkg_dir is None:
        return f"Playwright is not installed; run: pip install playwright && {INSTALL_FIX}"
    machine = (machine or platform.machine()).lower()
    machine = _MACHINE_ALIASES.get(machine, machine)
    try:
        listing = Path(pkg_dir) / "driver" / "package" / "browsers.json"
        listed = json.loads(listing.read_text(encoding="utf-8"))["browsers"]
        revisions = {b["name"]: str(b["revision"]) for b in listed}
    except (OSError, ValueError, KeyError, TypeError):
        return None                       # a Playwright this check cannot read: leave the verdict to Playwright
    wanted = []                           # (folder, executables) in the order a headless launch prefers
    if "chromium-headless-shell" in revisions:
        wanted.append(("chromium_headless_shell-" + revisions["chromium-headless-shell"],
                       _EXECUTABLES["chromium_headless_shell"]))
    if "chromium" in revisions:
        wanted.append(("chromium-" + revisions["chromium"], _EXECUTABLES["chromium"]))
    cache_dir = Path(cache_dir)
    found, built_for = False, None
    for folder, exes in wanted:
        for rel in exes:
            exe = cache_dir / folder / rel
            if exe.is_file():
                found = True
                arch = _elf_machine(exe)
                if arch is None or arch == machine:
                    return None
                built_for = built_for or (folder, arch)
    if found:
        folder, arch = built_for
        return (f"The cached browser {cache_dir / folder} is built for {arch} but this machine is {machine}; "
                f"remove it and run: {INSTALL_FIX}")
    names = " or ".join(f for f, _ in wanted) or "a chromium build"
    revs = ", ".join(f"{k} {v}" for k, v in revisions.items() if k.startswith("chromium") and "tip" not in k)
    return (f"No browser build for the installed Playwright ({revs}): looked for {names} in {cache_dir}; "
            f"run: {INSTALL_FIX}")


@dataclass
class ConsoleEntry:
    """A captured browser console message."""
    level: str  # "log", "warning", "error", "info"
    text: str
    url: str = ""
    line: int = 0


@dataclass
class CheckResult:
    """Result of checking an HTML page."""
    path: Path
    errors: List[ConsoleEntry] = field(default_factory=list)
    warnings: List[ConsoleEntry] = field(default_factory=list)
    logs: List[ConsoleEntry] = field(default_factory=list)
    page_error: str = ""
    success: bool = True

    def summary(self) -> str:
        lines = [f"Check: {self.path}"]
        if self.page_error:
            lines.append(f"  PAGE ERROR: {self.page_error}")
        if self.errors:
            lines.append(f"  {len(self.errors)} JS error(s):")
            for e in self.errors:
                lines.append(f"    [{e.level}] {e.text}")
                if e.url:
                    lines.append(f"           at {e.url}:{e.line}")
        if self.warnings:
            lines.append(f"  {len(self.warnings)} warning(s)")
        if not self.errors and not self.page_error:
            lines.append("  OK — no JS errors")
        return "\n".join(lines)


async def _check_async(html_path: Path, timeout_ms: int = 10000) -> CheckResult:
    """Open HTML in headless Chromium and capture console output."""
    from playwright.async_api import async_playwright

    result = CheckResult(path=html_path)
    url = html_path.resolve().as_uri()

    async with async_playwright() as p:
        try:
            browser = await p.chromium.launch(headless=True)
        except Exception as e:          # a missing library, no memory: its own first line says which
            result.page_error = f"the browser did not start: {str(e).splitlines()[0]}"
            result.success = False
            return result
        page = await browser.new_page()

        def on_console(msg):
            entry = ConsoleEntry(
                level=msg.type,
                text=msg.text,
                url=msg.location.get("url", "") if msg.location else "",
                line=msg.location.get("lineNumber", 0) if msg.location else 0,
            )
            if msg.type == "error":
                result.errors.append(entry)
                result.success = False
            elif msg.type == "warning":
                result.warnings.append(entry)
            else:
                result.logs.append(entry)

        def on_page_error(error):
            result.page_error = str(error)
            result.success = False

        page.on("console", on_console)
        page.on("pageerror", on_page_error)

        try:
            await page.goto(url, wait_until="networkidle", timeout=timeout_ms)
            # Give scripts a moment to finish
            await page.wait_for_timeout(2000)
        except Exception as e:
            result.page_error = str(e)
            result.success = False

        await browser.close()

    return result


def check_html(html_path: str | Path, timeout_ms: int = 10000) -> CheckResult:
    """Check an HTML file for JS console errors. Synchronous wrapper. An empty or cut page is an error too, and no
    browser is started for it."""
    path = Path(html_path)
    cut = cut_page(path.read_text(encoding="utf-8", errors="replace")) if path.is_file() else ""
    if cut:
        return CheckResult(path=path, page_error=cut, success=False)
    return asyncio.run(_check_async(Path(html_path), timeout_ms))
