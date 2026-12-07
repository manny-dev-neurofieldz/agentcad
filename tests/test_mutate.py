"""The mutation runner (tools/mutate.py), run on a throwaway package, never on maceff-agentcad itself."""

import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location("mutate", Path(__file__).resolve().parent.parent / "tools" / "mutate.py")
mutate = importlib.util.module_from_spec(SPEC)
sys.modules["mutate"] = mutate
SPEC.loader.exec_module(mutate)

CALC = "def add(a, b):\n    return a + b\n\n\ndef sign(x):\n    return 1 if x > 0 else -1\n"
TESTS = ("from calc import add, sign\n\n\ndef test_add():\n    assert add(2, 3) == 5\n\n\n"
         "def test_sign_weak():\n    assert sign(5) == 1\n\n\ndef test_sign_strong():\n    assert sign(0) == -1\n")


def _git(repo, *words):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *words],
                   check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "src" / "calc.py").write_text(CALC)
    (root / "tests" / "test_calc.py").write_text(TESTS)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "start")
    return root


def _mutant(old, new, test, file="src/calc.py"):
    return {"file": file, "old": old, "new": new, "test": f"tests/test_calc.py::{test}"}


def _run(repo, *mutants):
    return [(m["test"].split("::")[1], outcome) for m, outcome in mutate.run(list(mutants), repo, repo / "src")]


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_a_mutant_its_own_test_fails_on_is_caught_and_one_it_passes_on_is_missed(repo):
    got = _run(repo, _mutant("a + b", "a - b", "test_add"),
               _mutant("x > 0", "x >= 0", "test_sign_weak"),        # 5 is positive either way: nobody notices
               _mutant("x > 0", "x >= 0", "test_sign_strong"))
    assert got == [("test_add", "CAUGHT"), ("test_sign_weak", "MISSED"), ("test_sign_strong", "CAUGHT")]


def test_old_text_not_found_exactly_once_is_refused_before_any_edit(repo):
    before = _sha(repo / "src" / "calc.py")
    with pytest.raises(mutate.Refused, match="found 0 times"):
        _run(repo, _mutant("a * b", "a - b", "test_add"))
    with pytest.raises(mutate.Refused, match="found 2 times"):
        _run(repo, _mutant("return", "pass", "test_add"))
    assert _sha(repo / "src" / "calc.py") == before


def test_a_target_with_uncommitted_changes_is_refused(repo):
    (repo / "src" / "calc.py").write_text(CALC + "# edited\n")
    with pytest.raises(mutate.Refused, match="uncommitted changes"):
        _run(repo, _mutant("a + b", "a - b", "test_add"))
    assert (repo / "src" / "calc.py").read_text().endswith("# edited\n")      # untouched, not restored over


def test_the_file_is_restored_by_hash_after_a_caught_a_missed_and_a_failing_run(repo):
    target = repo / "src" / "calc.py"
    before = _sha(target)
    _run(repo, _mutant("a + b", "a - b", "test_add"), _mutant("x > 0", "x >= 0", "test_sign_weak"))
    assert _sha(target) == before
    assert subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True,
                          text=True).stdout == ""
    # the edit that breaks the import makes the test error out; the file is still put back
    got = _run(repo, _mutant("def add(a, b):", "def add(a, b)", "test_add"))
    assert got == [("test_add", "CAUGHT")] or got == [("test_add", "ERROR")]
    assert _sha(target) == before


def test_a_named_test_that_fails_without_the_edit_is_a_broken_baseline_not_a_catch(repo):
    (repo / "tests" / "test_calc.py").write_text(TESTS.replace("== 5", "== 6"))
    _git(repo, "commit", "-q", "-am", "break the test")
    assert _run(repo, _mutant("a + b", "a - b", "test_add")) == [("test_add", "BASELINE-FAILS")]


def test_the_command_reports_each_mutant_and_exits_one_when_any_is_missed(repo, tmp_path, capsys):
    records = tmp_path / "m.json"
    records.write_text(json.dumps({"mutants": [_mutant("a + b", "a - b", "test_add"),
                                               _mutant("x > 0", "x >= 0", "test_sign_weak")]}))
    assert mutate.main([str(records), "--repo", str(repo)]) == 1
    out = capsys.readouterr().out
    assert "CAUGHT" in out and "MISSED" in out and "1 of 2 mutant(s) caught" in out
    records.write_text(json.dumps([_mutant("a + b", "a - b", "test_add")]))
    assert mutate.main([str(records), "--repo", str(repo)]) == 0


def test_the_command_refuses_with_exit_two_and_a_message(repo, tmp_path, capsys):
    records = tmp_path / "m.toml"
    records.write_text('[[mutants]]\nfile = "src/calc.py"\nold = "nothing here"\nnew = "x"\n'
                       'test = "tests/test_calc.py::test_add"\n')
    assert mutate.main([str(records), "--repo", str(repo)]) == 2
    assert "found 0 times" in capsys.readouterr().err


@pytest.mark.parametrize("signame", ["SIGTERM", "SIGHUP"])
def test_a_run_stopped_by_a_signal_restores_the_file_and_leaves_no_test_running(repo, tmp_path, signame):
    import os
    import signal
    import time
    pidfile = tmp_path / "pytest.pid"
    slow = f"import os, time; open({str(pidfile)!r}, 'w').write(str(os.getpid())); time.sleep(60); return a + b"
    mutants = tmp_path / "m.json"
    mutants.write_text(json.dumps({"mutants": [_mutant("return a + b", slow, "test_add")]}))
    before = _sha(repo / "src" / "calc.py")
    tool = Path(__file__).resolve().parent.parent / "tools" / "mutate.py"
    proc = subprocess.Popen([sys.executable, str(tool), str(mutants), "--repo", str(repo)],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    deadline = time.time() + 60
    while not pidfile.exists() and time.time() < deadline:
        time.sleep(0.1)
    assert pidfile.exists(), "the mutant never ran"
    time.sleep(0.3)
    child = int(pidfile.read_text())
    proc.send_signal(getattr(signal, signame))
    proc.wait(timeout=30)
    assert _sha(repo / "src" / "calc.py") == before                     # the mutant is gone from the source
    time.sleep(0.5)
    with pytest.raises(ProcessLookupError):                             # and so is its test process
        os.kill(child, 0)
    assert proc.returncode != 0


def test_a_leftover_mutant_is_named_as_one_with_how_to_restore_it(repo):
    (repo / "src" / "calc.py").write_text(CALC.replace("a + b", "a - b"))
    with pytest.raises(mutate.Refused, match="git checkout -- src/calc.py"):
        mutate.run([_mutant("a - b", "a * b", "test_add")], repo, repo / "src")
