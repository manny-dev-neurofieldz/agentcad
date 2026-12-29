"""Reading the text files a person writes: sources, specs, placements, TOML."""
from pathlib import Path
from typing import Any, Dict


class FileError(ValueError):
    """A file that was written by hand can't be read; the message names it and says what to do."""


def said(e: BaseException) -> str:
    """An exception for a line of a report: a FileError is a sentence already, any other needs its kind in front."""
    if isinstance(e, FileError):
        return str(e)
    return f"{type(e).__name__}: {e}" if str(e) else type(e).__name__


class NotUtf8(FileError):
    """A text file is in another encoding."""


class NotToml(FileError):
    """A TOML file has a mistake in it."""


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
