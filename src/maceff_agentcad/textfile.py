"""Reading the text files a person writes: sources, specs, placements."""
from pathlib import Path


class NotUtf8(ValueError):
    """A text file is in another encoding; the message names the file, the line and what to do."""


def read_utf8(path) -> str:
    """The text of ``path``, or NotUtf8."""
    data = Path(path).read_bytes()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as e:
        line = data.count(b"\n", 0, e.start) + 1
        raise NotUtf8(f"{path}: line {line} is not UTF-8 text (byte 0x{data[e.start]:02x}); "
                      f"save the file as UTF-8") from None
    return text.replace("\r\n", "\n").replace("\r", "\n")
