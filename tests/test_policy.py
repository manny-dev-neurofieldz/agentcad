"""Policies ship with each capability: the reader, the contract and the lints.

Parity: maceff-agentcad's reader extracts exactly what a reference reader of the same
format extracts from the same files (goldens and frozen copies of the texts they
were generated from, in ``tests/data/policy_golden/``).
Contract: every leaf command is governed by exactly one policy, and a policy
names every flag of the commands it governs, so a new command or flag arrives
with its policy text. Lints: every packaged policy is ASCII,
names no absolute path or particular person or lab, keeps fences at column 0,
carries the header fields, and numbers its content like its navigation guide.
"""

import argparse
import json
import re
from pathlib import Path

import pytest

from maceff_agentcad import cli
from maceff_agentcad import policy as pol
from maceff_agentcad.bundle import leaves

DATA = Path(__file__).resolve().parent / "data"
GOLDENS = json.loads((DATA / "policy_golden" / "goldens.json").read_text())

LAB_NAMES = re.compile(r"\b(Manny|Craig|NeuroFieldz|Dropbox|pa_manny\w*)\b")
ABS_PATH = re.compile(r"(^|[\s(`'\"])/(home|opt|tmp|Users|shared_workspace|mnt|var)/")


def _text(name):
    """The text a golden was generated from: the edge-case fixture, or a frozen copy of a shipped
    policy as it was then (parity tests the reader's rules, so a policy's wording can change
    without regenerating goldens)."""
    if name == "policy_fixture.md":
        return (DATA / name).read_text()
    return (DATA / "policy_golden" / name).read_text()


def _numbered(first, lines):
    return [[n, line] for n, line in enumerate(lines, first)]


# --- parity with the reference reader ------------------------------------------------------

@pytest.mark.parametrize("name", sorted(GOLDENS))
def test_navigation_matches_the_reference(name):
    lines, _ = pol.navigation(_text(name))
    assert _numbered(1, lines) == GOLDENS[name]["navigate"]["lines"]


@pytest.mark.parametrize("name,number", [(n, s) for n in sorted(GOLDENS) for s in GOLDENS[n]["sections"]])
def test_sections_match_the_reference(name, number):
    golden = GOLDENS[name]["sections"][number]
    assert golden["rc"] == 0
    first, lines = pol.section(_text(name), number)
    assert _numbered(first, lines) == golden["lines"]


@pytest.mark.parametrize("name", sorted(GOLDENS))
def test_boundary_and_line_reads_match_the_reference(name):
    first, lines = pol.after_boundary(_text(name))
    assert _numbered(first, lines) == GOLDENS[name]["from_nav_boundary"]["lines"]
    first, lines = pol.line_range(_text(name), "3:9")
    assert _numbered(first, lines) == GOLDENS[name]["lines_3_9"]["lines"]


def test_a_missing_section_is_a_named_error():
    with pytest.raises(pol.PolicyError, match="section 7 not found"):
        pol.section(_text("policy_fixture.md"), "7")


@pytest.mark.parametrize("spec", ["0:5", "-3:2", "9:3", "100000:"])
def test_a_line_range_that_holds_no_line_is_refused(spec):
    """It printed nothing and ended well, which reads as an empty policy."""
    with pytest.raises(pol.PolicyError, match="holds no line"):
        pol.line_range(_text("policy_fixture.md"), spec)


# --- the contract ------------------------------------------------------------------

def _leaves(parser):
    return (path for path, _, _ in leaves(parser))


def _claims():
    claims = {}
    for p in pol.all_policies():
        for command in p.commands:
            claims.setdefault(command, []).append(p.name)
    return claims


def test_every_command_is_governed_by_at_most_one_policy():
    doubled = {c: names for c, names in _claims().items() if len(names) > 1}
    assert not doubled, f"commands claimed by several policies: {doubled}"


def test_every_command_is_governed_by_a_policy():
    unclaimed = set(_leaves(cli.build_parser())) - set(_claims())
    assert not unclaimed, ("commands no policy governs (name each in a policy's Commands line): "
                           + ", ".join(" ".join(c) for c in sorted(unclaimed)))


def test_a_practice_policy_governs_no_command():
    assert pol.Policy("x", "", {"Commands": "none"}).commands == []
    assert pol.Policy("x", "", {"Commands": "maceff_agentcad fit, maceff_agentcad gcode view"}).commands == [("fit",), ("gcode", "view")]
    practice = [p.name for p in pol.all_policies() if p.header.get("Commands", "").strip().lower() == "none"]
    assert practice, "the practice policies ship too"


def test_no_policy_claims_a_command_that_does_not_exist():
    leaves = set(_leaves(cli.build_parser()))
    ghosts = set(_claims()) - leaves
    assert not ghosts, f"policies claim missing commands: {sorted(ghosts)}"


def _command_parser(path):
    parser = cli.build_parser()
    for word in path:
        parser = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction)).choices[word]
    return parser


def _names(text, option):
    """``option`` appears in ``text`` as a whole flag: ``--output`` is not named by ``--output-dir``."""
    return re.search(r"(?<![\w-])" + re.escape(option) + r"(?![\w-])", text) is not None


@pytest.mark.parametrize("name", [p.name for p in pol.all_policies() if p.commands])
def test_a_policy_names_every_flag_of_the_commands_it_governs(name):
    p = pol.get_policy(name)
    missing = []
    for command in p.commands:
        for action in _command_parser(command)._actions:
            if isinstance(action, argparse._HelpAction) or not action.option_strings:
                continue
            spelled = [o for o in action.option_strings if o.startswith("--")] or action.option_strings
            if not any(_names(p.text, option) for option in spelled):
                missing.append(f"{' '.join(command)} {spelled[0]}")
    assert not missing, "flags the policy does not name: " + ", ".join(missing)


def test_the_flag_check_reads_whole_flags():
    assert _names("use `--output-dir` here", "--output-dir")
    assert not _names("use `--output-dir` here", "--output")
    assert not _names("a --json-schema", "--json")
    assert _names("-o/--output, then", "--output")


def test_the_inspection_policy_documents_the_stl_section_flags():
    # probe section belongs to the recovery policy; the flags only an STL source uses are documented here too
    section = [o for a in _command_parser(("probe", "section"))._actions for o in a.option_strings]
    assert {"--axis", "--axis-center"} <= set(section)
    text = pol.get_policy("probe-inspect").text
    assert all(_names(text, flag) for flag in ("--axis", "--axis-center"))


# --- lints ---------------------------------------------------------------------------

POLICIES = [p.name for p in pol.all_policies()]


def test_the_package_ships_policies():
    assert {"maceff-agentcad-policies", "maceff-agentcad-session", "maceff-agentcad-gcode"} <= set(POLICIES)


@pytest.mark.parametrize("name", POLICIES)
def test_policy_lints(name):
    p = pol.get_policy(name)
    text = p.text
    assert text.isascii(), "policies are plain ASCII"
    assert not ABS_PATH.search(text), "no absolute file paths"
    assert not LAB_NAMES.search(text), f"no particular people, agents or labs: {LAB_NAMES.search(text).group(0)}"
    fences = [line for line in text.split("\n") if line.lstrip().startswith(("```", "~~~"))]
    assert all(line.startswith(("```", "~~~")) for line in fences), "code fences start at column 0"
    assert len(fences) % 2 == 0, "code fences are balanced"
    for field in ("Type", "Scope", "Status", "Commands"):
        assert field in p.header, f"header field **{field}** missing"
    lines = text.split("\n")
    assert lines.count(pol.BOUNDARY) == 1, "exactly one line is the boundary"
    boundary_at = lines.index(pol.BOUNDARY)
    assert not any(pol.BOUNDARY in line for line in lines[:boundary_at]), \
        "no mention of the boundary before it (navigation splits at the first occurrence)"
    guide, content = "\n".join(lines[:boundary_at]), "\n".join(lines[boundary_at + 1:])
    assert "## Purpose" in guide and "## CEP Navigation Guide" in guide
    guide_numbers = re.findall(r"^\*\*(\d+(?:\.\d+)*) ", guide, flags=re.M)
    content_numbers = [m.rstrip(".") for m in re.findall(r"^#{2,4} (\d+(?:\.\d+)*\.?) ", content, flags=re.M)]
    assert guide_numbers == content_numbers, "the navigation guide numbers its topics like the content"


# --- the enabling pattern --------------------------------------------------------------

#: Policies not yet written in the enabling pattern (maceff-agentcad-policies, section 2.2). This list only shrinks: a
#: policy upgraded while still listed fails below, so the list cannot hide a policy that is done.
NOT_YET_UPGRADED = set()
UPGRADED = [n for n in POLICIES if n not in NOT_YET_UPGRADED]


def _top_headings(text):
    """(number, title) of each top-level numbered content heading, in order."""
    content = text.split(pol.BOUNDARY, 1)[1]
    return [(m.group(1), m.group(2).strip()) for m in re.finditer(r"^## (\d+)\.? (.+)$", content, flags=re.M)]


def test_the_not_yet_upgraded_list_names_only_policies_that_exist_and_are_not_upgraded():
    assert NOT_YET_UPGRADED <= set(POLICIES), f"no such policy: {sorted(NOT_YET_UPGRADED - set(POLICIES))}"
    done = [n for n in NOT_YET_UPGRADED if f"## {pol.REACHING}" in pol.get_policy(n).text]
    assert not done, f"upgraded, so remove them from NOT_YET_UPGRADED: {sorted(done)}"
    assert {"maceff-agentcad-policies", "maceff-agentcad-engines", "maceff-agentcad-start"} <= set(UPGRADED)


@pytest.mark.parametrize("name", UPGRADED)
def test_an_upgraded_policy_says_when_to_reach_for_it_then_recipes_then_constraints_with_their_probes(name):
    p = pol.get_policy(name)
    guide = p.text.split(pol.BOUNDARY, 1)[0]
    purpose, reach, nav = (guide.find(h) for h in ("## Purpose", f"## {pol.REACHING}", "## CEP Navigation Guide"))
    assert -1 < purpose < reach < nav, f"## {pol.REACHING} comes after the Purpose and before the guide"
    headings = _top_headings(p.text)
    titles = [t for _, t in headings]
    assert pol.PATTERN_SECTIONS[0] in titles and pol.PATTERN_SECTIONS[1] in titles, titles
    at = titles.index(pol.PATTERN_SECTIONS[0])
    assert titles[at + 1] == pol.PATTERN_SECTIONS[1], "Constraints to Probe follows Recipes"
    assert any(t.startswith("Integration") for t in titles[at + 2:]), "both come before the integration section"
    found = pol.recipes(p)
    assert len(found) >= (2 if p.commands else 1), "a command policy carries two recipes, a practice policy one"
    _, lines = pol.section(p.text, headings[at + 1][0])
    items = [line for line in lines if line.startswith("- ")]
    assert items, "the constraints are a list"
    unprobed = [line for line in items if "`maceff_agentcad " not in line and "tests/" not in line]
    assert not unprobed, f"each constraint names the command or test that probes it: {unprobed}"


@pytest.mark.parametrize("name", POLICIES)
def test_a_diagram_in_a_policy_is_a_mermaid_kind_a_code_host_renders(name):
    for at, body in pol.mermaid_blocks(pol.get_policy(name)):
        first = next((line.strip() for line in body if line.strip()), "")
        assert first and first.split()[0] in pol.MERMAID_KINDS, f"{name} line {at}: {first!r}"


# --- the command ---------------------------------------------------------------------

def test_policy_list_names_each_policy_with_the_map_by_goal_first(capsys):
    cli.main(["policy", "list"])
    out = capsys.readouterr().out
    for name in ("maceff-agentcad-policies", "maceff-agentcad-session", "maceff-agentcad-gcode"):
        assert name in out
    assert out.split()[0] == "maceff-agentcad-start", "an arriving agent reads the map by goal first"
    cli.main(["policy", "list", "--json"])
    records = json.loads(capsys.readouterr().out)
    assert any("maceff_agentcad session iterate" in r["commands"] for r in records)


def test_policy_navigate_and_read(capsys):
    cli.main(["policy", "navigate", "session"])
    assert "1.2 Iterating" in capsys.readouterr().out
    cli.main(["policy", "read", "session", "--section", "2.1"])
    out = capsys.readouterr().out
    assert "The Tray" in out and "Render Gate" not in out


def test_policy_read_of_an_unknown_name_fails(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["policy", "read", "no-such-policy"])
    assert exc.value.code == 1
    assert "no policy named" in capsys.readouterr().err


def test_the_ledger_points_at_policies_and_sections_that_exist():
    ledger = (Path(__file__).resolve().parents[1] / "docs" / "policy_ledger.md").read_text()
    assert ledger.isascii()
    refs, missing = 0, []
    for line in ledger.split("\n"):
        cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.startswith("|") else []
        if len(cells) < 2 or set(cells[-1]) <= set("-"):
            continue
        for name, number in re.findall(r"`([a-z0-9-]+)(?: (\d+(?:\.\d+)*))?`", cells[-1]):
            refs += 1
            try:
                text = pol.get_policy(name).text
                if number:
                    pol.section(text, number)
            except pol.PolicyError:
                missing.append(f"{name} {number}".strip())
    assert refs > 100, "the ledger maps its sources"
    assert not missing, "the ledger points at missing policies or sections: " + ", ".join(sorted(set(missing)))


def test_the_policy_about_policies_says_a_refusal_names_its_flag():
    """The convention the flag contract test enforces is written where command authors read it."""
    text = pol.get_policy("maceff-agentcad-policies").text
    assert "names the flag that caused the refusal" in text and "exits 2" in text
