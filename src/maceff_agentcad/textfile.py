"""Reading files somebody else wrote: the text a person writes (sources, specs, placements, TOML), and what to say of
any file that is not what its name promises."""
from pathlib import Path
from typing import Any, Dict


class FileError(ValueError):
    """A file can't be read as what it should be; the message names it and says what to do."""


def said(e: BaseException) -> str:
    """An exception for a line of a report: a FileError is a sentence already, any other needs its kind in front."""
    if isinstance(e, FileError):
        return str(e)
    return f"{type(e).__name__}: {e}" if str(e) else type(e).__name__


class Damaged(FileError):
    """A part file (STEP, STL) is cut short, damaged, or something else."""

    def __init__(self, path, kind: str, why: str):
        with open(path, "rb") as f:
            pointer = f.read(40).startswith(b"version https://git-lfs")
        super().__init__(f"{path}: this is the pointer git-lfs leaves in place of the file: run `git lfs pull`" if pointer else
                         f"{path} can't be read as {kind}: {why}. If it was copied or downloaded, get it again")


class NotUtf8(FileError):
    """A text file is in another encoding."""


class NotToml(FileError):
    """A TOML file has a mistake in it."""


def cut_page(text: str, ends: bool = False) -> str:
    """What shows that an HTML page is empty or cut short, or "". A browser reports neither: it never runs a script
    that has no end. ``ends``: the page is one of ours, whose last word is ``</html>``."""
    if not text.strip():
        return "the page is empty"
    low = text.lower()
    if low.rfind("<script") > low.rfind("</script"):
        return "the page is cut short: its last script has no end, so it doesn't run"
    return "the page is cut short: it has no </html>" if ends and not low.rstrip().endswith("</html>") else ""


def read_utf8(path) -> str:
    """The text of ``path``, without the mark some editors put before it, or NotUtf8."""
    try:
        text = Path(path).read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError as e:
        line = e.object.count(b"\n", 0, e.start) + 1
        raise NotUtf8(f"{path}: line {line} is not UTF-8 text (byte 0x{e.object[e.start]:02x}); "
                      f"save the file as UTF-8") from None
    return text.replace("\r\n", "\n").replace("\r", "\n")


def read_toml(path) -> Dict[str, Any]:
    """The tables of a TOML file, or a FileError. For a Python that has a TOML reader."""
    from maceff_agentcad.config import tomllib

    try:
        return tomllib.loads(read_utf8(path))
    except tomllib.TOMLDecodeError as e:
        raise NotToml(f"{path}: cannot be read as TOML: {e}") from None
