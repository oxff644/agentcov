from __future__ import annotations

import io
import json
from pathlib import Path

from agentcov.git import line_range_digest
from agentcov.hooks import (
    events_from_payload,
    install_claude_hooks,
    install_codex_hooks,
    read_hook_payload,
    run_post_tool_use,
    run_stop,
    uninstall_claude_hooks,
    uninstall_codex_hooks,
)
from agentcov.models import CoverageEvent, LineRange
from agentcov.parser import PARSER_VERSION
from agentcov.storage import append_events, load_events


def test_events_from_codex_bash_payload(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("one\ntwo\nthree\n", encoding="utf-8")
    payload = {
        "session_id": "sess",
        "turn_id": "turn",
        "tool_use_id": "tool",
        "tool_name": "Bash",
        "tool_input": {"command": "sed -n '2,3p' src/app.py", "cwd": str(tmp_path)},
    }

    root, events = events_from_payload(payload)

    assert root == tmp_path
    assert len(events) == 1
    assert events[0].session_id == "sess"
    assert events[0].file == "src/app.py"
    assert [(r.start, r.end) for r in events[0].ranges] == [(2, 3)]


def test_events_from_top_level_command_payload(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("one\ntwo\nthree\n", encoding="utf-8")
    payload = {
        "command": "sed -n '1,2p' app.py",
        "cwd": str(tmp_path),
    }

    root, events = events_from_payload(payload, source="transcript-backfill")

    assert root == tmp_path
    assert len(events) == 1
    assert events[0].file == "app.py"
    assert [(r.start, r.end) for r in events[0].ranges] == [(1, 2)]


def test_events_from_read_payload_treat_offset_as_one_indexed(tmp_path: Path) -> None:
    # Same input and range as the Claude and Pi backfill tests.
    (tmp_path / "app.py").write_text("one\ntwo\nthree\nfour\n", encoding="utf-8")
    payload = {
        "tool_name": "Read",
        "tool_input": {"file_path": "app.py", "offset": 2, "limit": 2},
        "cwd": str(tmp_path),
    }

    _, events = events_from_payload(payload)

    assert len(events) == 1
    assert events[0].file == "app.py"
    assert [(r.start, r.end) for r in events[0].ranges] == [(2, 3)]


def test_events_from_read_payload_without_offset_start_at_line_one(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("one\ntwo\nthree\nfour\n", encoding="utf-8")
    payload = {
        "tool_name": "Read",
        "tool_input": {"file_path": "app.py", "limit": 2},
        "cwd": str(tmp_path),
    }

    _, events = events_from_payload(payload)

    assert len(events) == 1
    assert [(r.start, r.end) for r in events[0].ranges] == [(1, 2)]


def test_write_only_mcp_path_payload_is_not_counted_as_read(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("one\ntwo\nthree\n", encoding="utf-8")
    payload = {
        "tool_name": "mcp__filesystem__write_file",
        "tool_input": {
            "path": "app.py",
            "content": "replacement",
            "cwd": str(tmp_path),
        },
    }

    _, events = events_from_payload(payload)

    assert events == []


def test_read_like_mcp_path_payload_is_counted_as_read(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("one\ntwo\nthree\n", encoding="utf-8")
    payload = {
        "tool_name": "mcp__filesystem__read_file",
        "tool_input": {
            "path": "app.py",
            "start_line": 2,
            "end_line": 3,
            "cwd": str(tmp_path),
        },
    }

    _, events = events_from_payload(payload)

    assert len(events) == 1
    assert events[0].file == "app.py"
    assert [(r.start, r.end) for r in events[0].ranges] == [(2, 3)]


def test_path_payload_without_read_tool_marker_is_not_counted(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("one\ntwo\nthree\n", encoding="utf-8")
    payload = {
        "tool_name": "mcp__filesystem__stat",
        "tool_input": {
            "path": "app.py",
            "cwd": str(tmp_path),
        },
    }

    _, events = events_from_payload(payload)

    assert events == []


def test_metadata_get_mcp_path_payload_is_not_counted(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("one\ntwo\nthree\n", encoding="utf-8")
    payload = {
        "tool_name": "mcp__filesystem__get_file_info",
        "tool_input": {
            "path": "app.py",
            "cwd": str(tmp_path),
        },
    }

    _, events = events_from_payload(payload)

    assert events == []


def test_read_payload_outside_repo_is_recorded_as_unknown(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("one\ntwo\n", encoding="utf-8")
    outside = tmp_path / "outside.py"
    outside.write_text("secret\n", encoding="utf-8")
    payload = {
        "tool_name": "Read",
        "tool_input": {"file_path": str(outside), "limit": 5},
        "cwd": str(repo),
    }

    _, events = events_from_payload(payload)

    assert len(events) == 1
    assert events[0].kind == "unknown"
    assert events[0].tool_name == "Read"
    assert "outside the repository" in (events[0].reason or "")


def test_credentials_are_redacted_before_storage(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("one\ntwo\n", encoding="utf-8")
    command = "curl -H 'Authorization: Bearer tok3nvalue123' https://api.example/x && cat app.py"
    payload = {
        "tool_name": "Bash",
        "tool_input": {"command": command, "cwd": str(tmp_path)},
    }

    _, events = events_from_payload(payload)

    assert events
    for event in events:
        assert "tok3nvalue123" not in (event.command or "")
        assert "[REDACTED]" in (event.command or "")


def test_benign_placeholder_values_are_not_redacted(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("one\ntwo\n", encoding="utf-8")
    command = "TOKEN=$API_TOKEN cat app.py"
    payload = {
        "tool_name": "Bash",
        "tool_input": {"command": command, "cwd": str(tmp_path)},
    }

    _, events = events_from_payload(payload)

    assert events
    assert events[0].command == command


def test_live_hook_anchors_read_ranges_to_content(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("one\ntwo\nthree\n", encoding="utf-8")
    payload = {
        "tool_use_id": "tool-1",
        "tool_name": "Bash",
        "tool_input": {"command": "sed -n '1,2p' app.py", "cwd": str(tmp_path)},
    }

    assert run_post_tool_use(payload) == 1

    events = load_events(root=tmp_path)
    assert len(events) == 1
    assert events[0].parser_version == PARSER_VERSION
    assert events[0].ranges[0].digest == line_range_digest(["one", "two", "three"], 1, 2)


def test_backfill_style_events_carry_no_content_anchor(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("one\ntwo\n", encoding="utf-8")
    payload = {
        "tool_name": "Bash",
        "tool_input": {"command": "sed -n '1,2p' app.py", "cwd": str(tmp_path)},
    }

    _, events = events_from_payload(payload, source="transcript-backfill")

    assert len(events) == 1
    assert events[0].ranges[0].digest is None


def test_read_hook_payload_treats_malformed_stdin_as_empty() -> None:
    assert read_hook_payload(io.StringIO("not json")) == {}
    assert read_hook_payload(io.StringIO("[]")) == {}


def test_user_hook_dry_run_and_uninstall(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))

    path, merged, changed = install_codex_hooks(
        target="user",
        cwd=tmp_path,
        dry_run=True,
    )

    assert path == tmp_path / ".codex" / "hooks.json"
    assert changed is True
    assert "PostToolUse" in merged["hooks"]
    assert not path.exists()

    install_codex_hooks(target="user", cwd=tmp_path, dry_run=False)
    _, updated, changed = uninstall_codex_hooks(target="user", cwd=tmp_path, dry_run=False)

    assert changed is True
    assert updated.get("hooks") == {}


def test_install_and_uninstall_repo_hooks_preserves_unrelated_hooks(tmp_path: Path) -> None:
    hooks_path = tmp_path / ".codex" / "hooks.json"
    hooks_path.parent.mkdir()
    hooks_path.write_text(
        json.dumps(
            {
                "hooks": {
                    "PostToolUse": [
                        {
                            "matcher": "Bash",
                            "hooks": [{"type": "command", "command": "echo unrelated"}],
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )

    path, merged, changed = install_codex_hooks(
        target="repo",
        cwd=tmp_path,
        force=True,
        dry_run=False,
    )
    assert path == hooks_path
    assert changed is True
    commands = [
        hook["command"]
        for entry in merged["hooks"]["PostToolUse"]
        for hook in entry.get("hooks", [])
    ]
    assert "echo unrelated" in commands
    assert "agentcov hook post-tool-use" in commands

    _, updated, changed = uninstall_codex_hooks(
        target="repo",
        cwd=tmp_path,
        force=True,
        dry_run=False,
    )
    assert changed is True
    remaining = [
        hook["command"]
        for entry in updated["hooks"]["PostToolUse"]
        for hook in entry.get("hooks", [])
    ]
    assert remaining == ["echo unrelated"]


def test_install_and_uninstall_claude_hooks_preserves_settings(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    settings_path = tmp_path / ".claude" / "settings.json"
    settings_path.parent.mkdir()
    settings_path.write_text(
        json.dumps(
            {
                "permissions": {"allow": ["Bash(ls:*)"]},
                "hooks": {
                    "PostToolUse": [
                        {
                            "matcher": "Bash",
                            "hooks": [{"type": "command", "command": "echo unrelated"}],
                        }
                    ]
                },
            }
        ),
        encoding="utf-8",
    )

    path, merged, changed = install_claude_hooks(target="user", cwd=tmp_path, dry_run=False)

    assert path == settings_path
    assert changed is True
    assert merged["permissions"] == {"allow": ["Bash(ls:*)"]}
    commands = [
        hook["command"]
        for entry in merged["hooks"]["PostToolUse"]
        for hook in entry.get("hooks", [])
    ]
    assert "agentcov hook post-tool-use --agent claude" in commands
    assert "echo unrelated" in commands
    assert "Stop" in merged["hooks"]

    _, updated, changed = uninstall_claude_hooks(target="user", cwd=tmp_path, dry_run=False)

    assert changed is True
    assert updated["permissions"] == {"allow": ["Bash(ls:*)"]}
    remaining = [
        hook["command"]
        for entry in updated["hooks"]["PostToolUse"]
        for hook in entry.get("hooks", [])
    ]
    assert remaining == ["echo unrelated"]
    assert "Stop" not in updated["hooks"]


def test_claude_live_bash_payload_is_attributed_to_claude(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("one\ntwo\nthree\n", encoding="utf-8")
    payload = {
        "session_id": "claude-sess",
        "tool_name": "Bash",
        "tool_input": {"command": "sed -n '1,2p' app.py"},
        "tool_response": {"stdout": "one\ntwo\n"},
        "cwd": str(tmp_path),
    }

    assert run_post_tool_use(payload, agent="claude") == 1

    events = load_events(root=tmp_path)
    assert events[0].agent == "claude"
    assert events[0].source == "claude-post-tool-use"
    assert [(r.start, r.end) for r in events[0].ranges] == [(1, 2)]


def test_claude_live_grep_payload_records_search_seen(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("one\ntwo\nthree\n", encoding="utf-8")
    payload = {
        "tool_name": "Grep",
        "tool_input": {"pattern": "one", "path": "app.py", "output_mode": "content"},
        "tool_response": "1:one\n",
        "cwd": str(tmp_path),
    }

    assert run_post_tool_use(payload, agent="claude") == 1

    events = load_events(root=tmp_path)
    assert events[0].kind == "search_seen"
    assert events[0].file == "app.py"
    assert [(r.start, r.end) for r in events[0].ranges] == [(1, 1)]


def test_claude_live_read_is_capped_by_result_and_errors_record_nothing(
    tmp_path: Path,
) -> None:
    (tmp_path / "app.py").write_text("one\ntwo\nthree\nfour\n", encoding="utf-8")
    capped = {
        "tool_name": "Read",
        "tool_input": {"file_path": "app.py", "limit": 10},
        "tool_response": "     1→one\n     2→two\n",
        "cwd": str(tmp_path),
    }
    errored = {
        "tool_name": "Read",
        "tool_input": {"file_path": "app.py"},
        "tool_response": "Error: File does not exist.",
        "cwd": str(tmp_path),
    }

    assert run_post_tool_use(capped, agent="claude") == 1
    assert run_post_tool_use(errored, agent="claude") == 0

    events = load_events(root=tmp_path)
    assert len(events) == 1
    assert [(r.start, r.end) for r in events[0].ranges] == [(1, 2)]


def test_stop_writes_configured_auto_reports(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("one\ntwo\n", encoding="utf-8")
    (tmp_path / ".agentcov.toml").write_text(
        'auto_reports = ["lcov", "html"]\n',
        encoding="utf-8",
    )
    append_events(
        [
            CoverageEvent(
                repo_root=str(tmp_path),
                source="test",
                file="app.py",
                ranges=[LineRange(1, 1)],
            )
        ],
        root=tmp_path,
    )

    coverage_path = run_stop({"cwd": str(tmp_path)})

    assert coverage_path == tmp_path / ".agentcov" / "coverage.json"
    assert (tmp_path / ".agentcov" / "reports" / "agentcov.info").exists()
    assert (tmp_path / ".agentcov" / "reports" / "agentcov.html").exists()


def test_stop_keeps_coverage_json_when_auto_report_fails(monkeypatch, tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("one\ntwo\n", encoding="utf-8")
    (tmp_path / ".agentcov.toml").write_text('auto_reports = ["lcov"]\n', encoding="utf-8")
    append_events(
        [CoverageEvent(repo_root=str(tmp_path), file="app.py", ranges=[LineRange(1, 1)])],
        root=tmp_path,
    )

    import agentcov.report

    def fail_report(*args: object, **kwargs: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(agentcov.report, "write_lcov", fail_report)

    coverage_path = run_stop({"cwd": str(tmp_path)})

    assert coverage_path == tmp_path / ".agentcov" / "coverage.json"
    assert coverage_path.exists()
