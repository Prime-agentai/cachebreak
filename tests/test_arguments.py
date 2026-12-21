"""Flags before the subcommand, and the ``--since`` window: values that used to be dropped or crash."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cachebreak.cli import main

from test_cli import make_root


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def test_global_root_before_subcommand_is_honoured(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                  capsys: pytest.CaptureFixture[str]) -> None:
    # The subparser's own defaults used to overwrite --root parsed before the subcommand, so this
    # silently read ~/.claude/projects instead of the directory given.
    root = make_root(tmp_path)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "elsewhere"))
    for argv in (("--root", str(root), "summary", "--since", "all", "--json"),
                 ("summary", "--root", str(root), "--since", "all", "--json")):
        code, out, _ = run(capsys, *argv)
        assert code == 0 and json.loads(out)["sessions"] == 2, argv


def test_global_flags_before_subcommand_all_apply(tmp_path: Path,
                                                  capsys: pytest.CaptureFixture[str]) -> None:
    root = make_root(tmp_path)
    # --json
    code, out, _ = run(capsys, "--json", "--root", str(root), "list")
    assert code == 0 and isinstance(json.loads(out), list)
    # --min-tokens: both fixtures re-write 20k+ tokens, so a huge floor hides every break
    code, out, _ = run(capsys, "--min-tokens", "100000000", "--root", str(root), "summary",
                       "--since", "all", "--json")
    assert json.loads(out)["causes"] == {}
    code, out, _ = run(capsys, "--root", str(root), "summary", "--since", "all", "--json")
    assert json.loads(out)["causes"]
    # --no-color
    code, out, _ = run(capsys, "--no-color", "--root", str(root), "list")
    assert "\x1b[" not in out


def test_global_prices_before_subcommand_is_validated(tmp_path: Path,
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    root = make_root(tmp_path)
    code, out, err = run(capsys, "--prices", str(tmp_path / "nope.json"), "--root", str(root),
                         "summary", "--since", "all")
    assert code == 2 and "--prices" in err and out == ""
    prices = tmp_path / "p.json"
    prices.write_text(json.dumps({"claude-opus-5-5": {"input": 1000, "write_5m": 1000,
                                                       "write_1h": 1000, "read": 1000,
                                                       "output": 1000}}))
    _, base, _ = run(capsys, "--root", str(root), "summary", "--since", "all", "--json")
    _, priced, _ = run(capsys, "--prices", str(prices), "--root", str(root), "summary",
                       "--since", "all", "--json")
    assert json.loads(priced)["total_usd"] > json.loads(base)["total_usd"]


@pytest.mark.parametrize("cmd", ["list", "summary"])
@pytest.mark.parametrize("value", ["99999999999d", "99999999999999999999m", "0d", "0m", "", "  "])
def test_since_rejects_unusable_values(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                       cmd: str, value: str) -> None:
    root = make_root(tmp_path)
    code, out, err = run(capsys, cmd, "--root", str(root), "--since", value)
    assert code == 2 and out == "", (value, out)
    assert err.startswith("cachebreak: --since"), err
    assert "Traceback" not in err


def test_list_accepts_since_all_like_summary(tmp_path: Path,
                                             capsys: pytest.CaptureFixture[str]) -> None:
    root = make_root(tmp_path)
    code, out, _ = run(capsys, "list", "--root", str(root), "--since", "all", "--json")
    assert code == 0 and len(json.loads(out)) == 2
    # The default 7d window excludes the 2026-11-17 fixtures only when "now" is later than 7d after
    # them; "all" must always include them.


def test_empty_result_names_the_project_filter(tmp_path: Path,
                                               capsys: pytest.CaptureFixture[str]) -> None:
    root = make_root(tmp_path)
    for cmd in ("list", "summary"):
        code, out, _ = run(capsys, cmd, "--root", str(root), "--project", "nosuchproject",
                           "--since", "all")
        assert code == 0
        assert "for project 'nosuchproject'" in out, (cmd, out)


@pytest.mark.parametrize("cmd", ["list", "summary"])
def test_bad_prices_file_fails_even_when_there_is_nothing_to_price(
        cmd: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # The price book used to be read only per session, after the "no sessions" early return, so a
    # missing --prices file exited 0 whenever the projects dir was empty (found by argprobe).
    root = tmp_path / "projects"
    root.mkdir()
    code = main([cmd, "--root", str(root), "--prices", str(tmp_path / "nope.json")])
    cap = capsys.readouterr()
    assert code == 2 and "--prices" in cap.err and not cap.out


def test_bad_prices_file_fails_with_a_session_present_too(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = make_root(tmp_path)
    code = main(["check", "bbbb2222", "--root", str(root), "--prices", str(tmp_path / "nope.json")])
    assert code == 2 and "--prices" in capsys.readouterr().err
