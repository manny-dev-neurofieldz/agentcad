"""An engine's worker that dies without a result: the error says how it ended."""

import sys

import pytest

from maceff_agentcad.engines.subprocess_worker import run_worker


@pytest.mark.parametrize("ends, says", [
    ("raise SystemExit(3)", "fake worker produced no result (exit status 3)"),
    ("import sys; print('last words', file=sys.stderr); raise SystemExit(4)",
     "fake worker produced no result (exit status 4): last words"),
    pytest.param("import os, signal; os.kill(os.getpid(), signal.SIGKILL)", "fake worker produced no result (killed by SIGKILL)",
                 marks=pytest.mark.skipif(sys.platform == "win32", reason="no signals")),
])
def test_a_worker_without_a_result_is_reported_with_its_ending(tmp_path, monkeypatch, ends, says):
    (tmp_path / "fake_worker.py").write_text(ends + "\n")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    assert run_worker("fake_worker", {}, 20, label="fake")["errors"] == [says]
