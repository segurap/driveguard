import json
import sys

import pytest

from ci import record_autoware


@pytest.mark.parametrize(("runner_exit", "recording_exit", "expected"), [
    (0, 0, 0),
    (1, 0, 1),
    (0, 2, 2),
])
def test_optional_video_preserves_result_and_reports_failures(
    tmp_path, monkeypatch, runner_exit, recording_exit, expected
):
    media = tmp_path / "media"
    results = tmp_path / "evidence"
    media.mkdir()
    results.mkdir()

    def supervise(directory, command, recorder):
        assert command == ["bash", "run.sh", "--results-dir", str(results)]
        assert recorder[-4:] == ["--output-dir", str(media / "camera"), "--fps", "5"]
        (directory / "results/result.json").write_text("retained")
        (directory / "status.json").write_text(json.dumps({"runner_exit": runner_exit}))
        return recording_exit

    monkeypatch.setattr(record_autoware, "supervise", supervise)
    monkeypatch.setattr(record_autoware.signal, "signal", lambda *_: None)
    monkeypatch.setattr(sys, "argv", [
        "record_autoware", str(media), str(results), str(tmp_path), "camera.py",
        "bash", "run.sh", "--results-dir", str(results),
    ])

    assert record_autoware.main() == expected
    assert (results / "result.json").read_text() == "retained"
    assert not (media / "results").is_symlink()
