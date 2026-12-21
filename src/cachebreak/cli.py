"""Command-line interface: ``cachebreak [list|show|summary|check]``."""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Sequence

from . import __version__
from .analyze import CAUSES, COMPACTION, Report, analyze, since_filter
from .pricing import PriceBook
from .discover import projects_root, resolve, session_files
from .report import (money, num, render_list, render_show, render_summary, report_json, break_json,
                     style_for)
from .transcript import load_session


COMMANDS = frozenset({"list", "show", "summary", "check"})


def _count(value: str) -> int:
    """argparse type: an integer >= 1 (a limit of 0 or less would silently show one row)."""
    try:
        n = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected a whole number, got {value!r}") from None
    if n < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {n}")
    return n


def _non_negative_int(value: str) -> int:
    try:
        n = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected a whole number, got {value!r}") from None
    if n < 0:
        raise argparse.ArgumentTypeError(f"must be 0 or more, got {n}")
    return n


def _usd(value: str) -> float:
    """argparse type: a finite dollar amount >= 0 (not nan, not inf/1e999, not negative).

    An infinite budget would let ``check`` pass every session, i.e. a gate that never closes.
    """
    try:
        x = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected a dollar amount, got {value!r}") from None
    if not math.isfinite(x) or x < 0:
        raise argparse.ArgumentTypeError(f"must be a finite number >= 0, got {value!r}")
    return x


def parse_since(value: str | None) -> datetime | None:
    if value is None:
        return None
    text = value.strip()
    if not text:
        raise argparse.ArgumentTypeError("--since is empty; use 30m, 12h, 7d, 2w or an ISO date")
    m = re.fullmatch(r"(\d+)\s*([mhdw])", text)
    if m:
        n = int(m.group(1))
        if n < 1:
            raise argparse.ArgumentTypeError(
                f"--since must reach back at least 1 {m.group(2)}, got {value!r}")
        unit = {"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}[m.group(2)]
        try:
            return datetime.now(timezone.utc) - timedelta(**{unit: n})
        except OverflowError:  # timedelta limit, or before year 1
            raise argparse.ArgumentTypeError(f"--since {value!r} reaches back too far; "
                                             "use a smaller number or 'all'") from None
    try:
        ts = datetime.fromisoformat(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"--since wants 30m, 12h, 7d, 2w or an ISO date, got {value!r}") from exc
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def _window(value: str | None) -> datetime | None:
    """``--since`` for list/summary: ``all`` (or no flag) means no lower bound."""
    return None if value is None or value.strip().lower() == "all" else parse_since(value)


def _common(sub: bool) -> argparse.ArgumentParser:
    """The flags every command takes, accepted before *and* after the subcommand.

    The copy attached to a subparser defaults to SUPPRESS: otherwise its defaults overwrite what
    was parsed before the subcommand, and ``cachebreak --root DIR summary`` silently read
    ``~/.claude/projects`` (and ``--prices``, ``--json``, ``--min-tokens`` were dropped too).
    """
    common = argparse.ArgumentParser(add_help=False)
    hide: dict[str, object] = {"default": argparse.SUPPRESS} if sub else {}
    common.add_argument("--root", **hide,  # type: ignore[arg-type]
                        help="projects directory (default: $CLAUDE_CONFIG_DIR/projects "
                             "or ~/.claude/projects), or one transcript file")
    common.add_argument("--json", action="store_true", **hide,  # type: ignore[arg-type]
                        help="machine-readable output")
    common.add_argument("--no-color", action="store_true", **hide,  # type: ignore[arg-type]
                        help="disable ANSI colors")
    common.add_argument("--min-tokens", type=_non_negative_int,
                        default=argparse.SUPPRESS if sub else 1024,
                        help="ignore re-writes smaller than this (default 1024)")
    common.add_argument("--prices", metavar="FILE", **hide,  # type: ignore[arg-type]
                        help="JSON price overrides: {model: {input, write_5m, write_1h, read, "
                             "output}} in $/MTok")
    return common


def _build_parser() -> argparse.ArgumentParser:
    common = _common(sub=False)
    sub_common = _common(sub=True)

    p = argparse.ArgumentParser(
        prog="cachebreak",
        description="Find every prompt-cache break in your Claude Code sessions, prove what "
                    "caused it, and price it. Reads local transcripts only; no network.",
        parents=[common])
    p.add_argument("--version", action="version", version=f"cachebreak {__version__}")
    sub = p.add_subparsers(dest="cmd")

    ls = sub.add_parser("list", parents=[sub_common], help="recent sessions with their breaks")
    ls.add_argument("--project", help="only projects whose directory name contains this")
    ls.add_argument("--since", help="only sessions active since (30m, 12h, 7d, ISO date; "
                                    "'all' for everything)")
    ls.add_argument("-n", "--limit", type=_count, default=15)

    sh = sub.add_parser("show", parents=[sub_common], help="full autopsy of one session")
    sh.add_argument("session", nargs="?", default="last",
                    help="session id (prefix), transcript path, or 'last' (default)")
    sh.add_argument("--top", type=_non_negative_int, default=10, help="costliest context items to show")

    sm = sub.add_parser("summary", parents=[sub_common], help="breaks by cause across sessions")
    sm.add_argument("--project")
    sm.add_argument("--since", default="7d", help="window (default 7d; 'all' for everything)")

    ck = sub.add_parser("check", parents=[sub_common],
                        help="exit 1 if sessions have cache breaks (for CI and harness tests)")
    ck.add_argument("sessions", nargs="+", help="session ids, transcript paths, or 'last'")
    ck.add_argument("--allow", default=COMPACTION,
                    help=f"comma-separated causes to tolerate (default {COMPACTION}); "
                         f"one of: {', '.join(CAUSES)}")
    ck.add_argument("--max-usd", type=_usd, default=0.0,
                    help="tolerate disallowed breaks up to this extra cost in $ (default 0)")
    return p


def _report(path: Path, args: argparse.Namespace, top: int = 10) -> Report:
    return analyze(load_session(path), min_tokens=args.min_tokens, top=top,
                   prices=PriceBook.from_file(args.prices))


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    raw = list(argv if argv is not None else sys.argv[1:])
    # No subcommand means "list", including list-only flags: `cachebreak -n 5 --since 1d`.
    if not COMMANDS & set(raw) and not {"-h", "--help", "--version"} & set(raw):
        raw.insert(0, "list")
    args = parser.parse_args(raw)
    root = projects_root(args.root)
    if args.root and not root.exists():
        print(f"cachebreak: --root {args.root} does not exist", file=sys.stderr)
        return 2
    st = style_for(sys.stdout, args.no_color)
    try:
        # Read --prices before any command can return early, so a bad file is an error even when
        # there is nothing to price (an empty projects dir used to exit 0 with the file unread).
        PriceBook.from_file(args.prices)
        if args.cmd == "list":
            return _cmd_list(args, root, st)
        if args.cmd == "show":
            return _cmd_show(args, root, st)
        if args.cmd == "summary":
            return _cmd_summary(args, root, st)
        if args.cmd == "check":
            return _cmd_check(args, root)
    except LookupError as exc:
        print(f"cachebreak: {exc}", file=sys.stderr)
        return 2
    except argparse.ArgumentTypeError as exc:
        print(f"cachebreak: {exc}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 0
    except (OSError, ValueError) as exc:
        print(f"cachebreak: {exc}", file=sys.stderr)
        return 2
    parser.print_help()
    return 2


def _scope(args: argparse.Namespace, since: datetime | None) -> str:
    """What narrowed an empty result, so a typo'd --project is not mistaken for an idle machine."""
    parts = []
    if args.project:
        parts.append(f"for project {args.project!r}")
    if since is not None:
        parts.append(f"since {args.since}")
    return (" " + " ".join(parts)) if parts else ""


def _cmd_list(args: argparse.Namespace, root: Path, st: object) -> int:
    since = _window(args.since)
    reports: list[Report] = []
    for path in session_files(root, args.project):
        r = _report(path, args, top=0)
        if r.requests == 0:
            continue
        if since and not since_filter([r.session], since):
            continue
        reports.append(r)
        if len(reports) >= args.limit:
            break
    if args.json:
        print(json.dumps([report_json(r) for r in reports], indent=2))
    else:
        if not reports:
            print(f"no sessions with model requests under {root}{_scope(args, since)}")
            return 0
        print(render_list(reports, st))  # type: ignore[arg-type]
    return 0


def _cmd_show(args: argparse.Namespace, root: Path, st: object) -> int:
    r = _report(resolve(args.session, root), args, top=args.top)
    if args.json:
        print(json.dumps(report_json(r), indent=2))
    else:
        print(render_show(r, st))  # type: ignore[arg-type]
    return 0


def _cmd_summary(args: argparse.Namespace, root: Path, st: object) -> int:
    since = _window(args.since)
    reports = [r for r in (_report(p, args) for p in session_files(root, args.project))
               if r.requests]
    reports = [r for r in reports if since is None or since_filter([r.session], since)]
    if args.json:
        causes: dict[str, dict[str, float]] = {}
        for r in reports:
            for b in r.breaks:
                c = causes.setdefault(b.cause, {"breaks": 0, "proven": 0, "cost_usd": 0.0})
                c["breaks"] += 1
                c["proven"] += int(b.proven)
                c["cost_usd"] = round(c["cost_usd"] + b.cost_usd, 6)
        print(json.dumps({"window": "all" if since is None else args.since,
                          "sessions": len(reports),
                          "requests": sum(r.requests for r in reports),
                          "total_usd": round(sum(r.total_usd for r in reports), 6),
                          "break_usd": round(sum(r.break_usd for r in reports), 6),
                          "causes": causes}, indent=2))
    elif not reports:
        # Never a green "no cache breaks found" when nothing was analysed at all.
        print(f"no sessions with model requests under {root}{_scope(args, since)}")
    else:
        print(render_summary(reports, st, "all" if since is None else args.since))  # type: ignore[arg-type]
    return 0


def _cmd_check(args: argparse.Namespace, root: Path) -> int:
    allowed = {c.strip() for c in args.allow.split(",") if c.strip()}
    unknown = allowed - set(CAUSES)
    if unknown:
        raise argparse.ArgumentTypeError(f"unknown cause(s) in --allow: {', '.join(sorted(unknown))}")
    failing = []
    results = []
    for target in args.sessions:
        r = _report(resolve(target, root), args)
        if r.requests == 0:
            # An empty or unreadable transcript analysed nothing; a green check would be a lie.
            lines = (f"; {r.session.bad_lines} malformed lines"
                     if r.session.bad_lines else "")
            raise LookupError(f"{target}: no model requests found{lines}; nothing was checked")
        bad = [b for b in r.breaks if b.cause not in allowed]
        cost = sum(b.cost_usd for b in bad)
        ok = cost <= args.max_usd if bad else True
        results.append({"session_id": r.session.session_id, "ok": ok,
                        "breaks": [break_json(b) for b in bad], "cost_usd": round(cost, 6)})
        if not ok:
            failing.append((r, bad, cost))
    if args.json:
        print(json.dumps({"ok": not failing, "sessions": results}, indent=2))
    else:
        for r, bad, cost in failing:
            print(f"FAIL {r.session.session_id}: {len(bad)} cache break(s), "
                  f"extra {money(cost)}")
            for b in bad:
                ev = b.evidence[0]
                print(f"  {b.cause}: re-wrote {num(b.lost_tokens)} tokens ({ev.detail})")
        if not failing:
            print(f"ok: {len(results)} session(s), no disallowed cache breaks")
    return 1 if failing else 0
