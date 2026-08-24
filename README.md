# agentcov

[![CI](https://img.shields.io/github/actions/workflow/status/trailofbits/agentcov/ci.yml?event=merge_group&label=CI)](https://github.com/trailofbits/agentcov/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/agentcov)](https://pypi.org/project/agentcov/)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue)](https://pypi.org/project/agentcov/)
[![License](https://img.shields.io/pypi/l/agentcov)](LICENSE)

`agentcov` tracks which lines in a repository were read by AI coding agents. It
maps AI read counts onto LCOV and textual `.gcov` reports, and it also writes a
native JSON format with per-line read counts, search hits, commands, and task
metadata.

## Install

With uv, from PyPI:

```sh
uv tool install agentcov
```

Or run it without installing anything:

```sh
uvx agentcov summary
```

With pipx:

```sh
pipx install agentcov
```

As a single file: every GitHub release attaches `agentcov.pyz`, a
self-contained [zipapp](https://docs.python.org/3/library/zipapp.html) that
runs anywhere Python 3.11+ is available. Because it is built and attested by
the release workflow, its provenance can be verified before running it:

```sh
curl -LO https://github.com/trailofbits/agentcov/releases/latest/download/agentcov.pyz
gh attestation verify agentcov.pyz --repo trailofbits/agentcov
python3 agentcov.pyz --help
```

From this repository:

```sh
uv tool install .
```

For local development:

```sh
uv sync --dev
uv run agentcov --help
```

## Quickstart

Install Codex hooks:

```sh
agentcov install-codex-hooks --user
```

Install Claude Code hooks:

```sh
agentcov install-claude-hooks --user
```

For a repo-local install instead:

```sh
agentcov install-codex-hooks --repo
agentcov install-claude-hooks --repo
```

Codex hooks are written to `~/.codex/hooks.json` (or `.codex/hooks.json`);
Claude Code hooks are merged into `~/.claude/settings.json` (or
`.claude/settings.json`). Both installers preserve unrelated configuration,
back up the file before writing, and have matching `uninstall-*-hooks`
commands.

Backfill an existing session:

```sh
agentcov backfill --agent auto --session-id <session-id>
agentcov backfill --agent auto --path ~/.codex/sessions/<session>.jsonl
agentcov backfill --agent pi --path ~/.pi/agent/sessions/<encoded-cwd>/<session>.jsonl
```

Import ranges recorded by another tool:

```sh
agentcov import agent-coverage.json
```

`import` accepts `agent-coverage`-style hierarchical JSON, or a plain array of
`{"cmd": "...", "ranges": ["src/app.ts:1:20"]}` entries.

Generate reports:

```sh
agentcov report --format lcov --counts full --out agentcov.info
agentcov report --format gcov --counts binary --out-dir coverage-gcov
agentcov html --out agentcov.html
agentcov summary
agentcov unread --limit 20
```

Render LCOV with standard tooling:

```sh
genhtml agentcov.info --output-directory coverage-html
```

## What It Captures

- Codex hook payloads from `Bash`, `apply_patch`, and MCP tools.
- Claude Code hook payloads from `Bash`, `Read`, `Grep`, and MCP tools, using
  the same translation layer as transcript backfill, so live events get the
  same grep attribution and read-result capping.
- Codex, Claude Code, and Pi transcript backfill from session id or JSONL path.
  Pi child sessions linked by `parentSession` are included when backfilling a
  Pi session path.
- Common shell reads: `sed`, `head`, `tail`, `cat`, `awk`, and `nl|sed`.
- `rg` and `grep` output as `search_seen`, separate from direct reads. Match
  lines and context lines are counted separately in the native JSON and HTML.
- Git-tracked text files that were never read, so untouched files show up with
  zero coverage.

Unsupported read-like shell shapes are recorded as unknown events rather than
being guessed as full-file reads.

Read ranges never claim more than the tool visibly returned: when output
evidence is available, truncated shell reads are capped and downgraded to
`inferred` with the original claim kept in the event `reason`, and reads that
produced no visible output are recorded as unknown. Reads that cannot be
attributed (for example a path outside the repository) are recorded as unknown
events instead of being dropped. Corrupt or newer-versioned lines in
`events.jsonl` are skipped and disclosed in reports instead of failing them.

Live hook events anchor each read range to a digest of the exact lines read.
When those lines later change, reports downgrade the affected lines to `low`
confidence and mark the range `content_changed`, so coverage distinguishes
"read this code" from "read an older version of this code". Backfilled
transcripts cannot recover historical content and carry no anchors.

Events record the parser version that produced them. Re-backfilling a
transcript after a parser upgrade replaces that tool call's older events in
reports (`superseded_events` in the summary) instead of double-counting both
interpretations.

## Outputs

- `.agentcov/events.jsonl`: append-only observed read events.
- `.agentcov/coverage.json`: native per-file and per-line coverage data.
- `agentcov.info`: LCOV tracefile compatible with `genhtml`.
- `coverage-gcov/*.gcov`: textual gcov-style files.
- `agentcov.html`: self-contained heatmap report.

`--counts full` writes observed read counts into LCOV/gcov output. `--counts
binary` writes `1` for read lines and `0` for unread lines.

The native JSON and HTML include compact attribution for read lines and ranges:
agent, session id, source, tool name, command, task path, timestamp, and
confidence when available. Unknown events are also surfaced so unsupported
commands can be audited instead of silently disappearing.

## Configuration

Create `.agentcov.toml` at the repo root when defaults need adjustment:

```toml
storage_dir = ".agentcov"
exclude = [".agentcov/", "node_modules/", "vendor/", "dist/", "build/", ".git/"]
include_lockfiles = true
auto_reports = ["json"]
```

`auto_reports` controls extra reports written on Codex `Stop`. JSON coverage is
always refreshed; add `lcov`, `gcov`, or `html` to write shareable reports under
`.agentcov/reports/`.

Recommended local ignore rules:

```gitignore
.agentcov/
```

Commit or archive `.agentcov/coverage.json`, LCOV, gcov, or HTML outputs only when
you want a durable audit artifact.

## Privacy

By default, `agentcov` stores commands, paths, line ranges, timestamps, session and
tool ids, agent names, and task attribution. Common credential shapes in
commands (bearer tokens, `sk-`/`ghp_`-style keys, AWS access key ids, and
`token=...`/`api_key=...` pairs) are replaced with `[REDACTED]` before events
are stored, so they do not reach the event log or any report. Backfilled transcripts may include
the agent's prompt or task label in `task_path` so reports can explain why a
line was inspected. It does not store raw tool output or source snippets in the
event log.

The native coverage JSON and HTML report include attribution from the event log.
The HTML report also embeds source lines because it is a source viewer; share
those files with the same care as the repository and transcript metadata.

## Roadmap

Not shipped yet:

- Richer HTML views: task and subagent filtering, a recency mode, and a
  directory treemap.
- Optional user-level storage, so coverage history can span repositories.
- Transcript backfill for agents beyond Codex, Claude Code, and Pi.
- Opt-in range repair for command shapes that are currently recorded as unknown,
  with inferred ranges marked as lower confidence.

## Development

```sh
make dev      # install the dev dependency group
make test     # pytest
make lint     # ruff format --check, ruff check, ty check
make format   # ruff format and ruff check --fix
make check    # lint and test
```

See [AGENTS.md](AGENTS.md) for the module layout, contribution notes, and the
release process.
