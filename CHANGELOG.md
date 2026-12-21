# Changelog

## 0.1.4 (2026-12-21)

Found by running [argprobe](https://github.com/Prime-agentai/argprobe) (black-box argument prober)
against cachebreak 0.1.3; each defect was replayed by hand before the fix.

- `check --max-usd inf` (or `1e999`, which parses to infinity) exited 0 `ok` on a session that fails
  without it: a budget that can never be exceeded. Only finite budgets are accepted now (`nan` and
  negatives already were). To tolerate everything, pass an explicit large number such as `1e9`, or
  list the causes with `--allow`.
- `list`/`summary` with `--prices <missing file>` exited 0 whenever the projects dir held no
  sessions, because the price file was only read per session, after the "no sessions" early return.
  `--prices` is now read before any command runs, so a bad file is always exit 2.
- Tests 108 -> 113 (4 of the new ones fail on 0.1.3).

## 0.1.3 (2026-12-19)

Found by checking `check` and `show` against transcripts that contain nothing to analyse, after
confirming on 89 real sessions (3,168 requests) that an independent scan of the raw usage fields
finds the same zero breaks cachebreak reports.

- `cachebreak check` exited 0 with `ok: 1 session(s), no disallowed cache breaks` for an empty file,
  a file of garbage, or a transcript with no model requests: a green CI gate that verified nothing.
  It now exits 2 with `no model requests found (N malformed lines); nothing was checked`.
- `cachebreak show` on such a file printed "No cache breaks. Every request re-used the previous
  prefix." about zero requests. It now says there were no model requests.
- A UTF-8 byte-order mark (PowerShell `>`, some Windows editors) made the first record count as a
  malformed line and silently dropped it, so every later request was compared with the wrong
  predecessor. The BOM is now ignored.
- The `summary` header did not say that it defaults to the last 7 days (16 sessions where
  `--since all` finds 89). It now reads `(last 7d)`, and `--json` has a `window` field.
- Tests 98 -> 108 (9 of the new ones fail on 0.1.2).

## 0.1.2 (2026-12-11)

Found by running the CLI against 157 real Claude Code sessions and then probing the flags.

- Flags given before the subcommand were silently dropped. `cachebreak --root DIR summary` analysed
  `~/.claude/projects` instead of `DIR`, and `--prices FILE`, `--json`, `--min-tokens` and
  `--no-color` were ignored the same way (a bad `--prices` path passed without a word). They now
  apply whether they come before or after the subcommand.
- `--since 99999999999d` (or an equally huge minutes/hours/weeks count) crashed with a traceback;
  it is now a one-line error. `--since 0d` (an empty window), and an empty `--since ''` that used to
  mean "no filter" are errors too.
- `list --since all` is accepted, as `summary` already did.
- "no sessions with model requests" now names the `--project` filter, so a mistyped project is not
  read as an idle machine.
- Tests 81 -> 98 (15 of the new ones fail on 0.1.1).

## 0.1.1 (2026-11-29)

Input validation; found by probing every user-supplied value with awkward input.

- `--prices FILE`: negative, infinite, `NaN` and boolean prices used to be accepted and produced negative or `nan` dollar figures; a `null` optional price crashed with a traceback. Misspelt fields (`cache_read` for `read`) were silently ignored and priced at the default. All are now one-line `cachebreak: --prices: ...` errors (exit 2); an unreadable or invalid file names the flag too.
- `summary` over zero sessions printed a green "no cache breaks found", indistinguishable from a clean bill of health. It now says `no sessions with model requests under <root>` (and the `--since` window). `--json` output is unchanged.
- An explicit `--root` that does not exist is an error (exit 2) for every command, not a quiet empty report. A missing *default* projects directory (no Claude Code on the machine) stays graceful.
- `list -n 0` / negative `-n` showed one row; `--max-usd nan` and negative values, negative `--top` and `--min-tokens` were accepted. All are rejected by the argument parser.
- Tests 50 -> 81 (24 of the new ones fail on 0.1.0).

## 0.1.0 (2026-11-17)

First release.

- `list`, `show`, `summary` and `check` commands, all with `--json` output.
- Detects cache breaks per chain (main thread and each subagent), with these causes: compaction, model switch, system/tools shape diff, params diff, history rewrite, TTL expiry, CLI version change and unexplained.
- Proven causes come from Claude Code 2.1.3xx `api-request` records. Older transcripts fall back to usage plus timestamps.
- Dollar pricing per request model (list prices as of 2026-11-17, per-model cache-read discounts, Haiku 5.5 long-prompt tier) with `--prices` overrides.
- Context-tax estimate: what each tool result cost to write once and re-read on every later turn.
- `scripts/bust-matrix.sh` measures what breaks the cache on your Claude Code version.
