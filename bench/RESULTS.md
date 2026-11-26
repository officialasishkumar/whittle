# Does compressing tool output change what a coding agent gets done?

Measured 26 Nov 2026 with Claude Code 2.1.332 on Claude Sonnet 5.5, through whittle.

## Setup

- **Tasks:** 17 real bugs planted one at a time in five open source projects at fixed commits
  (more-itertools, toolz, humanize in Python; spf13/cast and Masterminds/semver in Go), listed in
  [tasks.json](tasks.json). Each planted bug makes between 1 and 69 tests fail. A sixth candidate that
  broke no test was dropped. Every task starts from a fresh copy with a fresh one-commit git history,
  so the bug is not visible in `git diff` or `git log`.
- **Agent:** `claude -p` with Bash, Read, Edit, Write, Grep and Glob; no user settings, skills or MCP servers.
- **Two arms:** the same proxy with compression on (whittle) and off (`WHITTLE_DISABLE=1`, baseline).
- **Two suites:**
  - *plain:* "Some tests started failing after a recent change. Find the bug and fix it. Do not modify
    the tests." The agent runs whatever commands it likes.
  - *ci:* the agent is told to run `./ci.sh`, which runs the tests verbosely (`pytest -v`, `go test -v`),
    as many project CI scripts do.
- **Pass:** the project's full test suite passes afterwards and no test file changed.
- 3 runs per task per arm per suite: **204 runs**, plus 68 more runs with per-request context accounting.

Run it: [run.py](run.py); planted bugs checked by [check_tasks.py](check_tasks.py).

## Results

| suite | arm | runs | fixed | input tokens | cost (list price) | median turns |
|---|---|---:|---:|---:|---:|---:|
| plain | baseline | 51 | 51 | 7.44 M | $2.63 | 6 |
| plain | whittle | 51 | 51 | 7.31 M | $2.55 | 6 |
| ci (verbose) | baseline | 51 | 51 | 7.38 M | $2.68 | 6 |
| ci (verbose) | whittle | 51 | 51 | 7.41 M | $2.54 | 7 |

- **Compression never cost a fix:** 102 of 102 tasks were fixed with whittle, 102 of 102 without, and no
  run touched a test file.
- **Whittle cut the tool output it touched by half or more:** in the ci suite, test output went from
  144,859 to 21,987 tokens (−85%) and log-like output from 64,710 to 37,108 (−43%).
- **But total input barely moved** (−2% in plain, ±0 in ci, within run-to-run noise), because tool
  output is a small part of what the agent reads.

## Where a coding agent's context actually goes

With whittle's per-request accounting (`requests` table), 404 requests across both suites:

| part of each request | share of input tokens |
|---|---:|
| tool definitions (Bash, Read, Edit, …) | **71–74%** (about 11,900 tokens on every request) |
| system prompt | 10% |
| tool results (command output, file reads) | **8–10%**; 5–7% after whittle |
| the conversation (task, the model's text) | 7–9% |
| the model's own tool calls | under 1% |

Why tool output is small here:

1. **Agents limit it themselves.** Claude Code ran `pytest -q`, `go test ./...` without `-v`, and piped
   through `grep`/`tail`; it also caps very long command output.
2. **Tool definitions dominate, and they are cached.** The same ~12k tokens are re-sent on every turn
   and served from the prompt cache at a tenth of the price, so they dominate tokens more than cost.
3. **MCP tools are deferred.** Connecting the filesystem and Playwright MCP servers (41 tools) added
   about 400 tokens of tool *names*; their full schemas would have been 8,855 tokens on every request.

## What we changed in whittle because of this

- Whittle compressed two source-file reads (line-numbered output of the Read tool) as if they were logs.
  No fix failed because of it, but a file the agent asked to read must arrive unchanged, so whittle now
  never compresses line-numbered file reads (`looksLikeFileRead`).
- The proxy now records, for every request, how many tokens go to the system prompt, tool definitions,
  tool results (before and after compression), tool calls and the conversation.

## Limits

- One agent (Claude Code) and one model; agents without output caps or deferred tools (custom harnesses,
  older CLIs, OpenAI-compatible tools) will look different, and that is where compression matters most.
- Small, single-bug tasks: 6–7 turns each. Long sessions accumulate more tool output.
- Token shares use the o200k tokenizer, a close estimate for Claude's own counts; costs are Claude Code's
  list-price figures, not what a subscription is billed.
