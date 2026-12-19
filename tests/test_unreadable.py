"""Transcripts that yield nothing to analyse must never produce an all-clear."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cachebreak.cli import main
from cachebreak.transcript import load_session

from factory import Transcript


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def test_utf8_bom_does_not_drop_the_first_record(tmp_path: Path) -> None:
    # PowerShell `>` and some editors write a BOM; json.loads rejected line 1, so the first
    # request vanished and every later one was compared against the wrong predecessor.
    t = Transcript()
    t.user("a").request(write=20_000, read=0).user("b").request(write=500, read=20_100)
    path = tmp_path / "bom.jsonl"
    path.write_bytes(b"\xef\xbb\xbf" + "\r\n".join(t.lines).encode() + b"\r\n")
    session = load_session(path)
    assert session.bad_lines == 0
    assert len(session.requests) == 2


@pytest.mark.parametrize("content", [b"", b"\n\n", b"not json at all\n", bytes(range(256))])
def test_check_never_passes_a_transcript_with_no_model_requests(
        tmp_path: Path, capsys: pytest.CaptureFixture[str], content: bytes) -> None:
    path = tmp_path / "dead.jsonl"
    path.write_bytes(content)
    for extra in ((), ("--json",)):
        code, out, err = run(capsys, "check", str(path), *extra)
        assert code == 2, (content, extra, out)
        assert "ok" not in out.lower()
        assert "no model requests" in err
        assert "nothing was checked" in err


def test_check_names_the_malformed_lines_when_that_is_why(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "garbled.jsonl"
    path.write_text("{oops\n{oops\n", encoding="utf-8")
    code, _, err = run(capsys, "check", str(path))
    assert code == 2 and "2 malformed lines" in err


def test_check_still_passes_a_real_clean_session(tmp_path: Path,
                                                 capsys: pytest.CaptureFixture[str]) -> None:
    t = Transcript()
    t.user("a").request(write=20_000, read=0).user("b").request(write=500, read=20_100)
    path = t.write(tmp_path / "projects")
    code, out, _ = run(capsys, "check", str(path))
    assert code == 0 and out.startswith("ok: 1 session(s)")


def test_one_dead_transcript_fails_a_multi_session_check(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    t = Transcript()
    t.user("a").request(write=20_000, read=0).user("b").request(write=500, read=20_100)
    good = t.write(tmp_path / "projects")
    dead = tmp_path / "dead.jsonl"
    dead.write_text("", encoding="utf-8")
    code, _, err = run(capsys, "check", str(good), str(dead))
    assert code == 2 and "dead" in err


def test_show_does_not_claim_requests_reused_the_prefix_when_there_were_none(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "dead.jsonl"
    path.write_text("{oops\n", encoding="utf-8")
    code, out, _ = run(capsys, "show", str(path), "--no-color")
    assert code == 0
    assert "re-used the previous prefix" not in out
    assert "No model requests" in out and "1 malformed" in out
    # --json stays machine-readable and says zero explicitly
    code, out, _ = run(capsys, "show", str(path), "--json")
    assert code == 0 and json.loads(out)["requests"] == 0


def test_summary_says_which_window_it_covers(tmp_path: Path,
                                             capsys: pytest.CaptureFixture[str]) -> None:
    # `summary` defaults to 7d; the old header ("16 sessions") hid that 89 existed.
    t = Transcript()
    t.user("a").request(write=20_000, read=0)
    root = tmp_path / "projects"
    t.write(root)
    _, out, _ = run(capsys, "summary", "--root", str(root), "--since", "all", "--no-color")
    assert "(last" not in out
    _, out, _ = run(capsys, "summary", "--root", str(root), "--since", "2000-01-01", "--no-color")
    assert "(last 2000-01-01)" in out
    _, out, _ = run(capsys, "summary", "--root", str(root), "--since", "all", "--json")
    assert json.loads(out)["window"] == "all"
    _, out, _ = run(capsys, "summary", "--root", str(root), "--json")
    assert json.loads(out)["window"] == "7d"
