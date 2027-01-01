"""Part, job and fit records: the structured fields, read and checked (``maceff_agentcad records check``)."""

import json
import shutil
from pathlib import Path

import pytest

from maceff_agentcad import records
from maceff_agentcad.cli import main

LIBRARY = Path(__file__).parent / "data" / "records_library"


@pytest.fixture
def library(tmp_path):
    """A copy of the fixture library to break one field at a time."""
    root = tmp_path / "library"
    shutil.copytree(LIBRARY, root)
    return root


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert old in text, f"{old!r} not in {path}"
    path.write_text(text.replace(old, new, 1))


def _cli(argv):
    """The exit status of an maceff-agentcad command line (main exits only on a failure)."""
    try:
        return main(argv) or 0
    except SystemExit as e:
        return e.code


def _problems(root, severity=None):
    found = records.load(root).problems
    return [(p.severity, p.path, p.key, p.message) for p in found if severity is None or p.severity == severity]


def test_the_fixture_library_reads_clean_and_completely():
    found = records.load(LIBRARY)
    assert found.problems == []
    assert sorted(p.slug for p in found.parts) == ["bracket", "clip"]            # the template is not a part
    assert found.catalog == ["gasket"]
    jobs = {j.slug: j for j in found.jobs}
    assert len(jobs) == 5
    assert (jobs["2026-02-01_mk4_pla_clip"].staged, jobs["2026-02-01_mk4_pla_clip"].printed) == ("2026-02-01", "2026-02-01")
    assert jobs["2026-02-01_mk4_pla_clip"].verdict == "pending"
    assert jobs["2026-03-01_mk4_petg_bracket_v2"].planned == "2026-03-10"
    assert jobs["2026-03-01_mk4_petg_bracket_v2"].printed is None
    assert jobs["2026-03-02_form3_resin_gasket"].verdict == "cancelled"
    assert [(i.part, i.quantity) for i in jobs["2026-02-01_mk4_pla_clip"].items] == [("clip", 4)]
    fits = {(f.part, f.counterpart): f for f in found.fits}
    assert set(fits) == {("bracket", "clip"), ("clip", "bracket"), ("latch", "clip")}
    assert fits[("bracket", "clip")].recorded == "2026-01-04T10:00:00"
    assert fits[("clip", "bracket")].recorded == "2026-01-04T10:00:00"           # a string and a TOML date-time agree
    assert fits[("latch", "clip")].origin == "manifest"
    # every snapshot names its file from the checked folder, whichever folder the record names it from
    assert [s["file"] for s in fits[("clip", "bracket")].snapshots] == ["parts/bracket/source/bracket.py",
                                                                         "parts/clip/source/clip.scad"]
    assert [s["file"] for s in fits[("latch", "clip")].snapshots] == ["projects/latch/source/latch.py",
                                                                       "parts/clip/source/clip.scad"]


def test_the_expected_duties_fixture_names_records_that_exist():
    """The duties written down before any code derives them refer to jobs and parts the library has."""
    expected = json.loads((LIBRARY / "expected_duties.json").read_text())
    found = records.load(LIBRARY)
    jobs = {j.slug for j in found.jobs}
    parts = {p.slug for p in found.parts} | {f.part for f in found.fits}
    for duty in expected["duties"] + expected["not_owed"]:
        if "job" in duty:
            assert duty["job"] in jobs
        for part in duty.get("parts", duty.get("fit", [])):
            assert part in parts


@pytest.mark.parametrize("file, old, new, severity, key, says", [
    ("parts/bracket/part.toml", 'verdict = "pass"', 'verdict = "FITS at nominal"', "error", "[fit.clip] verdict",
     "verdict_note"),
    ("parts/bracket/part.toml", "recorded = 2026-01-04T10:00:00\n", "", "error", "[fit.clip] recorded", "when it was measured"),
    ("parts/bracket/part.toml", "recorded = 2026-01-04T10:00:00", 'recorded = "last week"', "error", "[fit.clip] recorded",
     "not a date"),
    ("parts/bracket/part.toml", 'counterpart = "clip"', 'counterpart = "bracket"', "error", "[fit.clip] counterpart",
     "does not fit itself"),
    ("parts/bracket/part.toml", 'sha256 = "66cff9', 'sha256 = "XYZ', "error", "[fit.clip] snapshots[0] sha256", "64"),
    ("parts/bracket/part.toml", 'path = "source/bracket.py"', 'path = "source/gone.py"', "warning",
     "[fit.clip] snapshots[0] path", "moved or gone"),
    ("parts/bracket/part.toml", 'state = "print-tested"', 'state = "done"', "error", "[status] state", "draft"),
    ("parts/bracket/part.toml", 'mates_with = ["clip"]', 'mates_with = ["clip", "hinge"]', "warning",
     "[relations] mates_with", "'hinge'"),
    ("parts/bracket/part.toml", 'mates_with = ["clip"]', 'mates_with = "clip"', "error", "[relations] mates_with",
     "list"),
    ("parts/bracket/part.toml", 'slug = "bracket"', 'slug = "bracket-2"', "warning", "[identity] slug", "folder name"),
    ("parts/clip/part.toml", 'slug = "clip"', 'slug = "bracket"', "error", "[identity] slug", "also the slug"),
    ("print_jobs/2026-01-05_mk4_pla_bracket/job.toml", 'verdict = "success"', 'verdict = "great"', "error",
     "[outcome] verdict", "result"),
    ("print_jobs/2026-01-05_mk4_pla_bracket/job.toml", 'date = "2026-01-05"', 'date = "next week"', "error",
     "[job] date", "not a date"),
    ("print_jobs/2026-01-05_mk4_pla_bracket/job.toml", 'date = "2026-01-05"\n', "", "error", "[job] date", "staged"),
    ("print_jobs/2026-01-05_mk4_pla_bracket/job.toml", 'date_printed = "2026-01-05"', 'date_printed = "2025-12-30"',
     "warning", "[outcome] date_printed", "before the day the job was staged"),
    ("print_jobs/2026-01-05_mk4_pla_bracket/job.toml", 'date_printed = "2026-01-05"', 'date_printed = ""', "error",
     "[outcome] verdict", "date_printed is empty"),
    ("print_jobs/2026-03-02_form3_resin_gasket/job.toml", 'verdict = "cancelled"',
     'verdict = "cancelled"\ndate_printed = "2026-03-03"', "error", "[outcome] verdict", "never printed"),
    ("print_jobs/2026-01-05_mk4_pla_bracket/job.toml", 'part = "bracket"', 'part = "wheel"', "warning",
     "[[item]] 1 part", "'wheel'"),
    ("print_jobs/2026-01-05_mk4_pla_bracket/job.toml", 'part = "bracket"', 'part = ""', "error", "[[item]] 1 part",
     "by slug"),
    ("print_jobs/2026-01-05_mk4_pla_bracket/job.toml", "quantity = 1", "quantity = 0", "error", "[[item]] 1 quantity",
     "at least 1"),
    ("print_jobs/2026-01-05_mk4_pla_bracket/job.toml", 'stl = "bracket.stl"', 'stl = "bracket_v9.stl"', "warning",
     "[[item]] 1 stl", "not in the job folder"),
    ("print_jobs/2026-03-01_mk4_petg_bracket_v2/job.toml", "quantity = 2", 'quantity = 2\nverdict = "success"', "error",
     "[[item]] 1 verdict", "date_printed is empty"),
    ("print_jobs/2026-03-01_mk4_petg_bracket_v2/job.toml", 'planned = "2026-03-10"', 'planned = "soon"', "error",
     "[job] planned", "not a date"),
    ("projects/latch/exports/latch.print.json", '"verdict": "pass"', '"verdict": "ok"', "error", "fit[0] verdict",
     "not one of"),
    ("projects/latch/exports/latch.print.json", '"sha256": "d97274e8', '"sha256": "d9', "error",
     "fit[0] snapshots[0] sha256", "64"),
])
def test_each_contract_rule_reports_at_its_file_and_key(library, file, old, new, severity, key, says):
    _edit(library / file, old, new)
    hits = [p for p in _problems(library) if p[1] == file and p[2] == key]
    assert hits, f"no problem at {file} {key}: {_problems(library)}"
    assert any(p[0] == severity and says in p[3] for p in hits), hits


def test_a_fit_recorded_on_one_side_only_is_reported_on_the_side_that_has_it(library):
    _edit(library / "parts/clip/part.toml", 'counterpart = "bracket"', 'counterpart = "gasket"')
    warned = _problems(library, "warning")
    assert ("warning", "parts/bracket/part.toml", "[fit.clip]") in [p[:3] for p in warned]
    assert any("recorded on this side only" in p[3] for p in warned)
    # a counterpart only the catalog knows is known: nothing to say about clip's fit itself
    assert not [p for p in warned if p[1] == "parts/clip/part.toml"]


def test_a_template_folder_and_a_hidden_folder_are_not_read(library):
    (library / ".cache").mkdir()
    shutil.copy(library / "_templates/part.toml", library / ".cache/part.toml")
    found = records.load(library)
    assert found.problems == [] and len(found.parts) == 2


def test_an_unreadable_record_is_an_error_and_the_rest_are_still_read(library):
    (library / "parts/clip/part.toml").write_text("[identity\nslug = ")
    found = records.load(library)
    assert ("error", "parts/clip/part.toml", "(file)") in [(p.severity, p.path, p.key) for p in found.problems]
    assert [p.slug for p in found.parts] == ["bracket"]
    assert len(found.jobs) == 5


def test_one_record_read_alone_checks_its_own_fields_only(library):
    found = records.load(library / "parts/bracket/part.toml")
    assert found.alone and found.problems == []          # its counterpart is elsewhere: not a warning
    assert [f.counterpart for f in found.fits] == ["clip"]
    _edit(library / "parts/bracket/part.toml", 'verdict = "pass"', 'verdict = "yes"')
    assert [p.key for p in records.load(library / "parts/bracket/part.toml").errors()] == ["[fit.clip] verdict"]
    with pytest.raises(ValueError):
        records.load(library / "catalog.toml")


def test_a_candidate_part_and_an_empty_verdict_are_valid(library):
    _edit(library / "parts/clip/part.toml", 'state = "draft"', 'state = "candidate"')
    _edit(library / "print_jobs/2026-03-01_mk4_petg_bracket_v2/job.toml", "quantity = 2",
          'quantity = 2\n\n[outcome]\nresult = ""\ndate_printed = ""\nverdict = ""')
    found = records.load(library)
    assert found.problems == []
    assert {j.slug: j.verdict for j in found.jobs}["2026-03-01_mk4_petg_bracket_v2"] is None


def test_a_job_verdict_that_disagrees_with_its_items_is_a_warning(library):
    job = library / "print_jobs/2026-01-05_mk4_pla_bracket/job.toml"
    _edit(job, "quantity = 1", 'quantity = 1\nverdict = "failed"')
    assert ("warning", "print_jobs/2026-01-05_mk4_pla_bracket/job.toml", "[outcome] verdict") in \
        [p[:3] for p in _problems(library)]
    assert records.sum_verdicts(["success", "failed"]) == "partial"
    assert records.sum_verdicts(["failed", "pending"]) == "pending"
    assert records.sum_verdicts(["success", "success"]) == "success"
    assert records.sum_verdicts(["success", None]) is None and records.sum_verdicts([]) is None


def test_parse_when_reads_dates_and_date_times_and_nothing_else():
    from datetime import date, datetime
    assert records.parse_when("2026-03-06") == date(2026, 3, 6)
    assert records.parse_when("2026-03-06 23:28") == datetime(2026, 3, 6, 23, 28)
    assert records.parse_when(date(2026, 3, 6)) == date(2026, 3, 6)
    for bad in ("", "next week", "2026-13-01", 20260306, None):
        assert records.parse_when(bad) is None


# --- the command --------------------------------------------------------------------------------

def test_check_prints_what_it_read_and_exits_zero_on_the_clean_library(capsys):
    assert _cli(["records", "check", str(LIBRARY), "--as-of", "2026-03-11"]) == 0
    out = capsys.readouterr().out
    assert "2 part(s), 5 job(s) (3 printed, 2 without a verdict), 3 fit record(s)" in out
    assert "1 part(s) listed only in the catalog" in out
    assert "No problems" in out


def test_check_exits_one_on_an_error_and_names_it(library, capsys):
    _edit(library / "print_jobs/2026-01-05_mk4_pla_bracket/job.toml", 'verdict = "success"', 'verdict = "great"')
    assert _cli(["records", "check", str(library), "--as-of", "2026-03-11"]) == 1
    out = capsys.readouterr().out
    assert "1 error(s):" in out
    assert "print_jobs/2026-01-05_mk4_pla_bracket/job.toml [outcome] verdict: 'great' is not one of" in out


def test_check_exits_zero_with_warnings_only(library, capsys):
    _edit(library / "print_jobs/2026-01-05_mk4_pla_bracket/job.toml", 'part = "bracket"', 'part = "wheel"')
    assert _cli(["records", "check", str(library), "--as-of", "2026-03-11"]) == 0
    assert "1 warning(s):" in capsys.readouterr().out


def test_check_json_is_the_whole_reading(capsys):
    assert _cli(["records", "check", str(LIBRARY), "--json", "--as-of", "2026-03-11"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["schema"] == "maceff_agentcad.records/1"
    assert data["counts"] == {"parts": 2, "jobs": 5, "fits": 3, "catalog_only": 1, "errors": 0, "warnings": 0}
    assert data["references_checked"] is True
    assert {j["slug"] for j in data["jobs"] if j["verdict"] == "pending"} == {"2026-02-01_mk4_pla_clip"}


def test_check_exits_two_for_a_missing_path_a_folder_without_records_or_a_file_that_is_not_one(tmp_path, capsys):
    assert _cli(["records", "check", str(tmp_path / "nowhere")]) == 2
    assert _cli(["records", "check", str(tmp_path)]) == 2
    (tmp_path / "notes.toml").write_text("x = 1\n")
    assert _cli(["records", "check", str(tmp_path / "notes.toml")]) == 2
    err = capsys.readouterr().err
    assert "does not exist" in err and "no part, job or fit records" in err and "is not a record file" in err


def test_records_without_a_subcommand_says_what_to_name(capsys):
    assert _cli(["records"]) == 2
    assert "check" in capsys.readouterr().err


# --- a staged job nobody printed or cancelled -----------------------------------------------------

STALE_JOB = "print_jobs/2026-03-01_mk4_petg_bracket_v2/job.toml"      # staged 03-01, no print date, no verdict


def test_a_staged_job_past_the_stated_age_with_no_print_date_and_no_cancelled_verdict_is_a_warning(library, capsys):
    from datetime import date
    found = records.load(library)
    warned = records.stale_jobs(found, 14, date(2026, 3, 20))
    assert [(w.severity, w.path, w.key) for w in warned] == [("warning", STALE_JOB, "[job] date")]
    assert "staged 2026-03-01, 19 day(s) before 2026-03-20" in warned[0].message
    assert records.stale_jobs(found, 14, date(2026, 3, 15)) == []             # exactly 14 days: not older
    assert [w.path for w in records.stale_jobs(found, 14, date(2026, 3, 16))] == [STALE_JOB]
    # the printed job, the cancelled one and the one with a print date are never stale, however old
    assert [w.path for w in records.stale_jobs(found, 0, date(2027, 1, 1))] == [STALE_JOB]
    assert _cli(["records", "check", str(library), "--as-of", "2026-03-20"]) == 0      # a warning is not an error
    out = capsys.readouterr().out
    assert "1 warning(s):" in out and f"{STALE_JOB} [job] date" in out


def test_stale_days_moves_the_line_and_a_cancelled_job_is_exempt(library, capsys):
    assert _cli(["records", "check", str(library), "--as-of", "2026-03-20", "--stale-days", "30", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["counts"]["warnings"] == 0
    _edit(library / STALE_JOB, 'planned = "2026-03-10"', 'planned = "2026-03-10"\n[outcome]\nverdict = "cancelled"')
    assert _cli(["records", "check", str(library), "--as-of", "2026-06-01", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["counts"]["warnings"] == 0


def test_stale_days_and_as_of_are_refused_by_name_when_they_are_not_usable(library, capsys):
    assert _cli(["records", "check", str(library), "--stale-days", "-1"]) == 2
    assert _cli(["records", "check", str(library), "--as-of", "soon"]) == 2
    err = capsys.readouterr().err
    assert "Error: --stale-days" in err and "Error: --as-of" in err


@pytest.mark.parametrize("file, text, key, says", [
    ("parts/a/part.toml", 'identity = "a"\n', "[identity]", "is a table"),
    ("parts/a/part.toml", 'status = "draft"\n[identity]\nslug = "a"\n', "[status]", "'draft'"),
    ("parts/a/part.toml", 'relations = ["b"]\n[identity]\nslug = "a"\n', "[relations]", "is a table"),
    ("jobs/j/job.toml", 'job = "x"\n[[item]]\npart = "a"\n', "[job]", "is a table"),
    ("jobs/j/job.toml", 'outcome = "good"\n[job]\ndate = 2026-03-01\n[[item]]\npart = "a"\n', "[outcome]", "'good'"),
    ("jobs/j/job.toml", '[job]\ndate = 2026-03-01\n[item]\npart = "a"\n', "[item]", "two brackets"),
    ("p/exports/p.print.json", "[]", "(file)", "a JSON object"),
    ("p/exports/p.print.json", '{"fit": {"a": 1}}', "fit", "a list of fit records"),
    ("catalog.toml", '[part]\nslug = "b"\n', "[[part]]", "two brackets"),
    ("catalog.toml", "part = 3\n", "[[part]]", "two brackets"),
])
def test_a_table_of_another_kind_is_an_error_at_its_place(tmp_path, capsys, file, text, key, says):
    path = tmp_path / file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    assert _cli(["records", "check", str(tmp_path)]) == 1                    # and never "no records": there is one
    out = capsys.readouterr().out
    assert f"{file} {key}: " in out and says in out
    assert _cli(["duties", str(tmp_path)]) == 0
    assert "record error(s)" in capsys.readouterr().err


@pytest.mark.parametrize("written, shown", [('"3/2/2026"', "'3/2/2026'"), ("10:00:00", "10:00:00")])
def test_a_print_day_that_does_not_read_is_one_error_and_is_not_called_empty(tmp_path, written, shown):
    path = tmp_path / "j" / "job.toml"
    path.parent.mkdir()
    path.write_text('[job]\ndate = 2026-03-01\n[[item]]\npart = "a"\nverdict = "success"\n'
                    f'[outcome]\ndate_printed = {written}\nverdict = "success"\n')
    assert [p.line() for p in records.load(tmp_path).errors()] == [
        f"j/job.toml [outcome] date_printed: {shown} is not a date (YYYY-MM-DD)"]


def test_a_print_or_a_fit_dated_after_today_is_a_warning(library, capsys):
    from datetime import date
    _edit(library / "print_jobs/2026-01-05_mk4_pla_bracket/job.toml", 'date_printed = "2026-01-05"',
          'date_printed = "2062-01-05"')
    _edit(library / "parts/bracket/part.toml", "recorded = 2026-01-04T10:00:00", "recorded = 2062-01-04T10:00:00")
    said = [p.line() for p in records.future_days(records.load(library), date(2026, 12, 30))]
    assert len(said) == 2 and all("is after today (2026-12-30)" in s for s in said)
    assert "[outcome] date_printed: 2062-01-05" in said[0] and "[fit.clip] recorded: 2062-01-04T10:00:00" in said[1]
    assert records.future_days(records.load(library), date(2062, 1, 5)) == []
    # a day in the past asked about does not make later prints future ones
    assert _cli(["records", "check", str(LIBRARY), "--as-of", "2026-01-02"]) == 0
    assert "after today" not in capsys.readouterr().out


def test_two_jobs_of_one_name_are_told_apart(tmp_path):
    for folder in ("x", "y"):
        (tmp_path / folder / "j").mkdir(parents=True)
        (tmp_path / folder / "j" / "job.toml").write_text('[job]\ndate = 2026-03-01\n[[item]]\npart = "a"\n')
    said = [p.line() for p in records.load(tmp_path).warnings() if p.key == "(folder)"]
    assert len(said) == 1 and said[0].startswith("y/j/job.toml") and "x/j/job.toml is a job of the same name" in said[0]


def test_no_value_of_another_kind_in_a_record_ends_in_a_traceback(library, monkeypatch):
    """Each value of a part record, a job record and a manifest in turn is one of another kind."""
    import copy
    from datetime import date, time
    from maceff_agentcad import duties
    read, day = records.read_toml, date(2026, 3, 20)

    def places(value, at=()):
        if at:
            yield at
        for key in (value if isinstance(value, dict) else range(len(value)) if isinstance(value, list) else ()):
            yield from places(value[key], at + (key,))

    def read_all():
        found = records.load(library)
        records.summary(found), found.to_json(), records.stale_jobs(found, 14, day), records.future_days(found, day)
        duties.summary(duties.derive(found, day), found, day)

    def changed(data, at, new):
        data = copy.deepcopy(data)
        inner = data
        for key in at[:-1]:
            inner = inner[key]
        inner[at[-1]] = new
        return data

    other = [3, "x", [1], {"q": 1}]
    for file in ("parts/bracket/part.toml", "print_jobs/2026-01-05_mk4_pla_bracket/job.toml", "catalog.toml"):
        data = read(library / file)
        for at in places(data):
            for new in other + [time(10, 0)]:
                now = changed(data, at, new)
                monkeypatch.setattr(records, "read_toml", lambda p: now if p == library / file else read(p))
                read_all()
    monkeypatch.setattr(records, "read_toml", read)
    path = library / "projects/latch/exports/latch.print.json"
    data = json.loads(path.read_text())
    data["fit"][0].update(a_defines={"part": "x"})
    data["fit"][0]["a_snapshot"]["modules"] = [{"source": "source/latch.py", "sha256": "0" * 64}]
    for at in places(data):
        for new in other:
            path.write_text(json.dumps(changed(data, at, new)))
            read_all()


# --- sizes measured on prints -------------------------------------------------------------------

BRACKET, CLIP = "print_jobs/2026-01-05_mk4_pla_bracket/job.toml", "print_jobs/2026-02-01_mk4_pla_clip/job.toml"


def test_the_prints_say_by_how_much_they_missed(capsys):
    holes, outsides = records.misses(records.load(LIBRARY))
    assert (holes["printer"], holes["material"], holes["kind"]) == ("MK4", "PLA", "hole")
    assert [s["measured_mm"] for s in holes["sizes"]] == pytest.approx([6.04, 3.26])         # three readings are one size
    assert (holes["mean_mm"], holes["least_mm"], holes["greatest_mm"]) == pytest.approx((-0.15, -0.16, -0.14))
    assert outsides["kind"] == "outside" and outsides["mean_mm"] == pytest.approx(0.05)
    assert _cli(["records", "measured", str(LIBRARY)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("MK4, PLA:\n  holes come out 0.15 mm small (2 size(s), from -0.16 to -0.14)\n"
                          "    bracket, middle hole, across x: designed 6.2, measured 6.04 (mean of 3), -0.16 (2026-01-05_mk4_pla_bracket)\n")
    assert "outsides come out 0.05 mm large (1 size(s)); one size is no rule" in out
    assert _cli(["records", "measured", str(LIBRARY / CLIP), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["schema"] == "maceff_agentcad.measured/1" and [g["kind"] for g in data["groups"]] == ["outside"]
    assert _cli(["records", "check", str(LIBRARY), "--as-of", "2026-03-11"]) == 0
    assert "3 size(s) measured on prints" in capsys.readouterr().out


def test_each_printer_and_material_misses_by_its_own_amount(library, capsys):
    _edit(library / CLIP, 'material = "PLA"', 'material = " petg "')
    _edit(library / BRACKET, 'printer = "MK4"', 'printer = "mk4"')               # the same printer, worded otherwise
    found = records.load(library)
    assert [(g["material"], g["kind"]) for g in records.misses(found)] == [("petg", "outside"), ("PLA", "hole")]
    assert [g["kind"] for g in records.misses(found, "MK4", "PETG")] == ["outside"]
    assert _cli(["records", "measured", str(library), "--material", "ABS"]) == 2
    assert "there are: MK4, petg; mk4, PLA" in capsys.readouterr().err
    _edit(library / CLIP, "measured_mm = 6.05", "measured_mm = 6")
    assert "outsides come out as designed (1" in "\n".join(records.told_misses(records.misses(records.load(library))))


def test_sizes_that_disagree_are_no_rule_for_the_next_one(library):
    def told(designed, measured):
        path = library / CLIP
        text = (LIBRARY / CLIP).read_text()
        path.write_text(text.replace("designed_mm = 6.0\nmeasured_mm = 6.05\n", "designed_mm = 10\nmeasured_mm = 10.05\n\n[[item.measured]]\n"
                                     f'what = "length"\nkind = "outside"\ndesigned_mm = {designed}\nmeasured_mm = {measured}\n'))
        [line] = [x for x in records.told_misses(records.misses(records.load(library))) if "outsides come out" in x]
        return line.strip()
    warned = "; they disagree, so go by the sizes near yours"
    assert told(200, 199.0) == "outsides come out 0.47 mm small (2 size(s), from -1.00 to +0.05)" + warned
    assert told(50, 50.26).endswith(warned) and not told(50, 50.25).endswith(warned)            # 0.21 and 0.20 apart
    assert told(20, 19.98).endswith(warned) and not told(20, 20.0).endswith(warned)
    assert told(20, 19.956).startswith("outsides come out as designed (2")                      # not "0.00 mm large"


def _misses(was=None, **kinds):
    return [{"printer": "MK4", "material": "PLA", "xy_size_compensation": was, "kind": kind, "mean_mm": sum(off) / len(off), "least_mm": min(off), "greatest_mm": max(off),
             "sizes": [{"part": "coupon", "what": "one", "designed_mm": 10.0, "measured_mm": 10 + x, "readings": 1, "off_mm": x, "job": "j"}
                       for x in off]} for kind, off in kinds.items()]


def test_the_slicer_setting_that_brings_a_gap_out_as_drawn():
    found = _misses(hole=[-0.16, -0.14], outside=[0.05, 0.05], height=[0.1, 0.1])
    [c] = records.compensations(found)
    assert (c["add"], c["hole_mm"], c["outside_mm"]) == (-0.05, -0.05, -0.05)                          # a gap between them: as drawn
    assert c["xy_size_compensation"] is None and c["worse"] == []                                      # nobody said what it was
    told = records.told_misses(found)
    assert "-0.05 on PrusaSlicer's xy_size_compensation, added to what these prints had" in told[-1]
    assert "holes then 0.05 mm small, outsides 0.05 mm small" in told[-1] and "screws" not in told[-1]


def test_the_new_value_is_named_where_the_old_one_is_known():
    found = _misses(was=-0.03, hole=[-0.15, -0.15], outside=[0.05, 0.05])
    assert records.compensations(found)[0]["xy_size_compensation"] == -0.08
    told = records.told_misses(found)
    assert told[0] == "MK4, PLA, sliced with xy_size_compensation -0.03:" and "xy_size_compensation at -0.08 instead of -0.03" in told[-1]
    assert records.compensations(_misses(was=0.05, hole=[-0.15, -0.15], outside=[0.05, 0.05]))[0]["xy_size_compensation"] == 0


def test_a_setting_that_makes_a_hole_for_a_bought_screw_worse_says_so():
    found = _misses(was=0.0, hole=[-0.1, -0.1], outside=[-0.3, -0.3])                                 # a material that shrinks
    [c] = records.compensations(found)
    assert (c["xy_size_compensation"], c["hole_mm"], c["outside_mm"], c["worse"]) == (0.05, -0.2, -0.2, ["hole"])
    assert "Holes for screws and inserts come out smaller than before" in records.told_misses(found)[-1]
    [c] = records.compensations(_misses(hole=[-0.3, -0.3], outside=[-0.1, -0.1]))
    assert c["worse"] == ["outside"]


COUPON = """[job]
date = "{day}"
printer = "MK4"
material = "PLA"
{xy}
[[item]]
part = "size_coupon"
""" + "".join(f"""
[[item.measured]]
what = "{kind} {d}"
kind = "{kind}"
designed_mm = {d}
measured_mm = {{{kind}{d}}}
""" for kind in ("hole", "outside") for d in (6, 10)) + """
[outcome]
date_printed = "{printed}"
verdict = "success"
"""


def _coupon(library, day, xy, hole, outside, printed=None, name="coupon"):
    folder = library / f"{day}_{name}"
    folder.mkdir(parents=True)
    (folder / "job.toml").write_text(COUPON.format(day=day, printed=printed or day, xy="" if xy is None else f"xy_size_compensation = {xy}", hole6=6 + hole, hole10=10 + hole,
                                                   outside6=6 + outside, outside10=10 + outside), encoding="utf-8")


@pytest.mark.parametrize("before", [None, 0.0])
def test_prints_before_and_after_the_setting_are_told_apart(tmp_path, capsys, before):
    """The advice followed once must not be given again for the prints that followed it."""
    _coupon(tmp_path, "2026-01-05", before, -0.15, -0.02)
    assert "-0.03" in records.told_misses(records.misses(records.load(tmp_path)))[-1]
    _coupon(tmp_path, "2026-01-09", -0.03, -0.09, -0.08)
    groups = records.misses(records.load(tmp_path))
    assert [(g["xy_size_compensation"], g["kind"], round(g["mean_mm"], 2)) for g in groups] in (
        [(before, "hole", -0.15), (before, "outside", -0.02), (-0.03, "hole", -0.09), (-0.03, "outside", -0.08)],
        [(-0.03, "hole", -0.09), (-0.03, "outside", -0.08), (before, "hole", -0.15), (before, "outside", -0.02)])
    assert [c["was"] for c in records.compensations(groups)] == [before]                              # the later prints need none
    change = records.printed_change(tmp_path)
    assert (round(change["hole_mm"], 2), change["xy_size_compensation"], change["left_out"]) == (-0.09, -0.03, 4)
    assert _cli(["hardware", "M3", "--printed", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "3.40 -> draw 3.49" in out and "MK4, PLA, sliced with xy_size_compensation -0.03: its holes" in out
    assert "the last printed; 4 size(s) from prints with another are left out" in out


@pytest.mark.parametrize("first, second", [(None, None), ("2026-01-05T10:00:00", None), (None, "2026-01-05T15:00:00"),
                                           ("2026-01-05T10:00:00", "2026-01-05T10:00:00")])
def test_two_settings_on_one_day_are_not_guessed_between(tmp_path, capsys, first, second):
    _coupon(tmp_path, "2026-01-05", None, -0.15, -0.02, printed=first)
    _coupon(tmp_path, "2026-01-05", -0.03, -0.09, -0.08, printed=second, name="coupon_again")
    with pytest.raises(ValueError, match="don't say their xy_size_compensation and prints sliced with xy_size_compensation -0.03 were all made "
                                         "on 2026-01-05, and nothing says which came last"):
        records.printed_change(tmp_path)
    one = records.printed_change(tmp_path / "2026-01-05_coupon_again" / "job.toml")                   # the way out the message names
    assert (one["xy_size_compensation"], one["left_out"]) == (-0.03, 0)


@pytest.mark.parametrize("first, second, last", [("10:00:00", "15:00:00", -0.03), ("15:00:00", "10:00:00", None)])
def test_the_time_of_day_settles_which_was_last(tmp_path, first, second, last):
    _coupon(tmp_path, "2026-01-05", None, -0.15, -0.02, printed=f"2026-01-05T{first}")
    _coupon(tmp_path, "2026-01-05", -0.03, -0.09, -0.08, printed=f"2026-01-05T{second}", name="coupon_again")
    assert records.printed_change(tmp_path)["xy_size_compensation"] == last


def test_a_last_print_without_holes_says_which_prints_have_them(tmp_path, capsys):
    _coupon(tmp_path, "2026-01-05", 0.0, -0.15, -0.02)
    _coupon(tmp_path, "2026-01-09", -0.03, -0.09, -0.08)
    path = tmp_path / "2026-01-09_coupon" / "job.toml"
    path.write_text(path.read_text(encoding="utf-8").replace('kind = "hole"', 'kind = "height"'), encoding="utf-8")
    with pytest.raises(SystemExit):
        main(["hardware", "M3", "--printed", str(tmp_path)])
    err = capsys.readouterr().err
    assert "sliced with xy_size_compensation -0.03, the last printed" in err and "have no hole measured" in err
    assert "those sliced with xy_size_compensation 0 have 2" in err and "no hole was measured" not in err


def test_a_compensation_that_is_no_number_is_an_error(tmp_path):
    _coupon(tmp_path, "2026-01-05", '"-5 %"', -0.15, -0.02)
    found = records.load(tmp_path)
    assert [p.key for p in found.errors()] == ["[job] xy_size_compensation"] and found.jobs[0].xy_size_compensation is None
    _coupon(tmp_path, "2026-01-06", '""', -0.15, -0.02)
    assert len(records.load(tmp_path).errors()) == 1                                                  # empty: not said


@pytest.mark.parametrize("kinds", [dict(hole=[-0.15, -0.15]), dict(hole=[-0.15], outside=[0.05, 0.05]), dict(hole=[-0.15, -0.15], outside=[0.05]),
                                   dict(hole=[-0.4, -0.1], outside=[0.05, 0.05]), dict(hole=[-0.01, -0.01], outside=[0.0, 0.0])])
def test_no_setting_is_named_from_too_little_or_from_sizes_that_disagree(kinds):
    found = _misses(**kinds)
    assert records.compensations(found) == [] and not any("xy_size" in line for line in records.told_misses(found))


def test_a_printer_worded_in_two_ways_is_one(library, capsys):
    _edit(library / BRACKET, 'printer = "MK4"', 'printer = "mk4"')
    _edit(library / CLIP, "measured_mm = 6.05\n", 'measured_mm = 6.05\n\n[[item.measured]]\nwhat = "width"\nkind = "outside"\n'
                                                  "designed_mm = 12\nmeasured_mm = 12.05\n")
    assert _cli(["records", "measured", str(library)]) == 0
    out = capsys.readouterr().out
    assert out.lower().count("mk4, pla:") == 1 and out.count("a gap between two printed parts") == 1
    assert _cli(["records", "measured", str(library), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["compensations"][0]["add"] == -0.05


@pytest.mark.parametrize("old, new, key, said", [
    ('kind = "outside"', 'kind = "peg"', "kind", "'peg' is not one of hole, outside, height (a peg or a width is an outside, a slot a hole)"),
    ('kind = "outside"\n', '', "kind", "missing one of hole, outside, height"),
    ('what = "tab width"', 'what = ""', "what", "says in words"),
    ("designed_mm = 6.0", "designed_mm = 0", "designed_mm", "a number of mm over 0"),
    ("measured_mm = 6.05", "measured_mm = []", "measured_mm", "or a list of them"),
    ("measured_mm = 6.05", 'measured_mm = "6.05"', "measured_mm", "or a list of them"),
    ("measured_mm = 6.05", "measured_mm = [6.05, true]", "measured_mm", "or a list of them")])
def test_a_measured_size_that_cannot_be_read_is_an_error_and_left_out(library, capsys, old, new, key, said):
    _edit(library / CLIP, old, new)
    [(severity, path, where, message)] = _problems(library)
    assert (severity, path, where) == ("error", CLIP, f"[[item]] 1 measured 1 {key}") and said in message
    assert _cli(["records", "measured", str(library)]) == 0
    told = capsys.readouterr()
    assert "outsides" not in told.out and "1 error(s), and a size that can't be read is left out" in told.err


def test_a_size_on_no_print_and_one_far_off_are_told(library, capsys):
    _edit(library / CLIP, "measured_mm = 6.05", "measured_mm = [6.05, 60.5]")
    assert _problems(library) == [("warning", CLIP, "[[item]] 1 measured 1 measured_mm",
                                   "60.5 is far from the 6 designed: a slip, or another size?")]
    _edit(library / BRACKET, 'date_printed = "2026-01-05"\nverdict = "success"', 'date_printed = ""')
    assert any(p[2] == "[[item]] 1 measured" and "date_printed is empty" in p[3] for p in _problems(library, "error"))
    _edit(library / CLIP, "[[item.measured]]", "[item.measured]")
    assert any("two brackets" in p[3] for p in _problems(library, "error"))
    assert _cli(["records", "measured", str(library / "parts/clip/part.toml")]) == 2
    assert "no job under" in capsys.readouterr().err


# --- what printing leaves of a gap ----------------------------------------------------------------

def test_a_hole_and_a_peg_each_take_half_their_miss_from_a_side(library):
    change = records.printed_change(library)
    assert (change["change_mm"], change["least_mm"], change["greatest_mm"]) == pytest.approx((-0.1, -0.105, -0.095))
    assert change["disagree"] == []
    assert change["sizes"] == 3 and change["missing"] == []
    _edit(library / CLIP, 'kind = "outside"', 'kind = "height"')
    change = records.printed_change(library)
    assert change["change_mm"] == pytest.approx(-0.075) and change["missing"] == ["outside"]      # taken as printed true
    _edit(library / CLIP, 'material = "PLA"', 'material = "PETG"')
    with pytest.raises(ValueError, match="several kinds of print .MK4, PETG; MK4, PLA.: choose with --printer and --material"):
        records.printed_change(library)
    with pytest.raises(ValueError, match="only heights were measured for MK4, PETG"):
        records.printed_change(library, material="petg")
    assert records.printed_change(library, "mk4", "pla")["hole_mm"] == pytest.approx(-0.15)


def test_a_fit_says_what_is_left_of_its_windows():
    from maceff_agentcad import fit
    change = {**records.printed_change(LIBRARY)}

    def said(drawn, **res):
        printed = fit.as_printed({"windows": {"peg": {"min_mm": drawn}, "empty": {"note": "no surface"}}, **res}, change)
        return printed["windows"], fit.printed_words(printed)
    windows, lines = said(0.3)
    assert windows["peg"]["mean_mm"] == pytest.approx(0.2) and list(windows) == ["peg"]
    assert lines == ["as printed (MK4, PLA: holes 0.15 mm small, outsides 0.05 mm large; 3 size(s) measured):",
                     "  window peg: about 0.200 mm left of 0.300 on each side, from 0.195 to 0.205"]
    assert said(0.05)[1][1].endswith("from -0.055 to -0.045: they would bind")
    assert said(0.1)[1][1].endswith("about 0.000 mm left of 0.100 on each side, from -0.005 to 0.005: they would bind")
    assert said(0.102)[1][1].endswith("from -0.003 to 0.007: the tightest would bind")
    assert "no gap to take from" in said(0.0)[1][1] and "no gap to take from" in said(0.3, interference_mm3=2.0)[1][1]
    assert said(0.3, interference_mm3=None, interference_unresolved=True)[0]["peg"]["mean_mm"] == pytest.approx(0.2)     # seated
    assert fit.printed_words(fit.as_printed({}, {**change, "disagree": ["hole", "outside"]}))[1] == (
        "  the holes and the outsides measured disagree: go by the sizes near this one (maceff_agentcad records measured)")
    assert fit.printed_words(fit.as_printed({}, change))[1] == "  no window was measured: name one with --mate or --window"
