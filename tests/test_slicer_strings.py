"""PrusaSlicer's spelling of string settings, pinned to what 2.9.6 saved when it loaded each spelling on the left."""
from pathlib import Path

import pytest

from maceff_agentcad.gcode import check, slicer_strings as ss

#: (written, items): written is the spelling PrusaSlicer 2.9.6 saves for those items.
SAVED = [
    ('"first; with \\"quote\\"";"second\\\\path"', ['first; with "quote"', "second\\path"]),
    ("a;b", ["a", "b"]),
    ("plain;qx", ["plain", "qx"]),
    (";x", ["", "x"]),
    ('""', [""]),
    ("", []),
    ('"real\ttab";escttab;"q\\"z";"cr\\rx"', ["real\ttab", "escttab", 'q"z', "cr\rx"]),
]

#: (written, held): written is the spelling PrusaSlicer 2.9.6 saves for a single string setting holding ``held``
#: (start_gcode, notes, printer_notes); what it holds was read from the start G-code a real slice emitted.
SINGLE_SAVED = [
    ("line1\\nline2", "line1\nline2"),
    ('say "hi" and "esc"', 'say "hi" and "esc"'),
    ("C:\\\\path", "C:\\path"),
    ("real\ttab", "real\ttab"),
    ("cr\\rhere", "cr\rhere"),
    ('"; quoted whole"', '"; quoted whole"'),
    ("", ""),
]


@pytest.mark.parametrize("written,items", SAVED)
def test_a_list_reads_and_writes_the_way_the_slicer_saves_it(written, items):
    assert ss.split_list(written) == items
    assert ss.join_list(items) == written


@pytest.mark.parametrize("loaded,items", [('"a" ; "b"', ["a", "b"]), ('plain;"q\\x"', ["plain", "qx"]),
                                          ('"";"x"', ["", "x"])])
def test_a_list_written_loosely_reads_as_the_slicer_reads_it(loaded, items):
    """The slicer loaded these and saved them as the spellings above."""
    assert ss.split_list(loaded) == items


@pytest.mark.parametrize("written,held", SINGLE_SAVED)
def test_a_single_string_reads_and_writes_the_way_the_slicer_saves_it(written, held):
    assert ss.unescape(written) == held
    assert ss.escape_single(held) == written


@pytest.mark.parametrize("written,refused", [("trail\\", True), ("trail\\\\", False), ("trail\\\\\\", True),
                                             ("trail", False), ("", False), ("\\\\", False)])
def test_only_a_backslash_that_escapes_nothing_ends_a_value_the_slicer_refuses(written, refused):
    """PrusaSlicer 2.9.6 loaded printer_notes = trail\\\\ (an escaped backslash) and refused trail\\ and trail\\\\\\
    (Invalid value provided): the count of trailing backslashes decides, not whether there is one."""
    assert ss.ends_in_lone_backslash(written) is refused


@pytest.mark.parametrize("loaded,held", [("tab\\there", "tabthere"), ('say \\"esc\\"', 'say "esc"'),
                                         ("C:\\path", "C:path"), ("mid\\ space", "mid space"), ("x\\;y", "x;y")])
def test_a_single_string_written_loosely_reads_as_the_slicer_reads_it(loaded, held):
    """The slicer loaded these and held (and saved) the text on the right: an escape it does not know, \\t
    included, is the escaped character itself."""
    assert ss.unescape(loaded) == held


def test_a_lone_backslash_at_the_end_is_kept():
    assert ss.unescape("a\\") == "a\\" and ss.unescape("a\\nb") == "a\nb" and ss.unescape("\\x") == "x"


def test_a_semicolon_alone_does_not_make_a_list():
    assert not ss.is_string_list("start_gcode", "M17 ; enable steppers\\nG28")
    assert ss.is_string_list("filament_type", "ASA")                 # one word, written bare, still a list
    assert ss.is_string_list("some_future_list", '"a b";c')
    assert not ss.is_string_list("end_gcode", '"; MARK3 quoted whole"')   # a single string holds its quotes


def test_the_single_strings_are_the_golden_pairs_text_settings():
    """SINGLE_STRINGS is pinned to the slicer's own configuration: every G-code template, notes or format key the
    golden pair writes bare is in it, except the ones left out by name, and each member is there, bare."""
    from maceff_agentcad.gcode import bgcode
    from maceff_agentcad.gcode.sliced import is_setting_key

    golden = Path(__file__).parent / "data" / "golden_pair" / "peg.bgcode"
    config = {k: v for k, v in bgcode.read(golden).metadata["slicer_metadata"].items() if is_setting_key(k)}
    text = {k for k in config if (k.endswith(("_gcode", "_notes", "_format")) or k in ("notes", "post_process"))
            and k not in ss.STRING_LISTS}
    left_out = {"binary_gcode", "thumbnails_format", "post_process", "start_filament_gcode", "end_filament_gcode"}
    assert text - left_out == ss.SINGLE_STRINGS
    assert all(not config[k].startswith('"') for k in ss.SINGLE_STRINGS)
    assert all(config[k].startswith('"') for k in ("start_filament_gcode", "end_filament_gcode"))


def test_the_check_compares_an_asked_list_item_by_item():
    found = {"filament_notes": '"first; with \\"quote\\"";"second\\\\path"', "filament_type": "PLA;PETG"}
    asked = {"filament_notes": ['first; with "quote"', "second\\path"], "filament_type": ["PLA", "PETG"]}
    assert {f.key: f.severity for f in check.check(found, asked, "t")} == {"filament_notes": "ok", "filament_type": "ok"}
    assert check.check({"filament_type": "PLA;PETG"}, {"filament_type": ["PLA", "ASA"]}, "t")[0].severity == "error"
