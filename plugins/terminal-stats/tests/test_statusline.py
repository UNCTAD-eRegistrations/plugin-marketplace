"""Tests for the CTX panel of statusline-command.sh.

Claude Code sends `context_window.used_percentage` measured against the
auto-compact window, but `context_window_size` is the full model window.
The CTX panel must show the token count against the same window as the
percentage, and show the full window next to it.

The script needs bash, jq and bc. The tests run it in a scratch HOME so that
the developer's own settings and environment cannot change the result.
"""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "statusline-command.sh"
ANSI = re.compile(r"\x1b\[[0-9;]*m|\x1b\]8;;[^\x07]*\x07")

MISSING = [tool for tool in ("bash", "jq", "bc") if not shutil.which(tool)]
if MISSING and os.environ.get("CI"):
    # A skipped suite in CI looks like a green one. Fail loudly instead.
    raise RuntimeError("terminal-stats tests need: " + ", ".join(MISSING))
pytestmark = pytest.mark.skipif(
    bool(MISSING), reason="statusline-command.sh needs bash, jq and bc")

OPUS = "claude-opus-5-5"


def run_ctx(tmp_path, used, pct, size=1000000, model=OPUS,
            model_settings=None, env=None):
    """Run the script and return the CTX line (line 2) without colors."""
    home = tmp_path / "home"
    config = home / ".claude"
    config.mkdir(parents=True, exist_ok=True)
    if model_settings is not None:
        (config / "settings.json").write_text(
            json.dumps({"modelSettings": model_settings}))
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    payload = {
        "model": {"id": model, "display_name": "Test Model"},
        "workspace": {"current_dir": str(work)},
        "cost": {"total_cost_usd": 0, "total_duration_ms": 0},
        "context_window": {
            "context_window_size": size,
            "used_percentage": pct,
            "current_usage": {
                "input_tokens": 0,
                "cache_creation_input_tokens": 0,
                "cache_read_input_tokens": used,
            },
        },
    }
    run_env = {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "TMPDIR": str(tmp_path),
        "LC_ALL": "C",
    }
    run_env.update(env or {})
    result = subprocess.run(
        ["bash", str(SCRIPT)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=run_env,
        check=True,
        timeout=30,
    )
    lines = ANSI.sub("", result.stdout).splitlines()
    assert len(lines) == 3, result.stdout
    return lines[1]


def test_setting_window_shown_when_it_matches_claude_percentage(tmp_path):
    # The case from the bug report: 439k used, auto-compact at 500k of 1M.
    line = run_ctx(tmp_path, used=439000, pct=88,
                   model_settings={OPUS: {"autoCompactWindow": 500000}})
    assert "88% 439k/500k auto-compact" in line
    assert "window 1.0M" in line
    assert "439k/1.0M" not in line


def test_no_auto_compact_window_keeps_full_window(tmp_path):
    line = run_ctx(tmp_path, used=439000, pct=44)
    assert "44% 439k/1.0M" in line
    assert "auto-compact" not in line


def test_setting_ignored_when_claude_percentage_disagrees(tmp_path):
    # Auto-compact is off, so Claude Code measures against the full window.
    # A stale 500k setting must not relabel the tokens.
    line = run_ctx(tmp_path, used=439000, pct=44,
                   model_settings={OPUS: {"autoCompactWindow": 500000}})
    assert "44% 439k/1.0M" in line
    assert "auto-compact" not in line


def test_setting_for_another_model_is_ignored(tmp_path):
    line = run_ctx(tmp_path, used=300000, pct=30,
                   model_settings={"claude-fable-5-2": {"autoCompactWindow": 400000}})
    assert "30% 300k/1.0M" in line
    assert "auto-compact" not in line


def test_window_derived_from_percentage_when_nothing_matches(tmp_path):
    # "auto" is not a number, so the window comes from used / percentage,
    # rounded to 10k and marked as approximate.
    line = run_ctx(tmp_path, used=439000, pct=88,
                   model_settings={OPUS: {"autoCompactWindow": "auto"}})
    assert "88% 439k/~500k auto-compact" in line
    assert "window 1.0M" in line


def test_environment_window_wins_over_setting(tmp_path):
    line = run_ctx(tmp_path, used=300000, pct=75,
                   model_settings={OPUS: {"autoCompactWindow": 500000}},
                   env={"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "400000"})
    assert "75% 300k/400k auto-compact" in line


def test_empty_context_uses_configured_window(tmp_path):
    # With no tokens there is nothing to check against: trust the setting.
    line = run_ctx(tmp_path, used=0, pct=0,
                   model_settings={OPUS: {"autoCompactWindow": 500000}})
    assert "0% 0/500k auto-compact" in line
    assert "window 1.0M" in line


def test_settings_found_through_claude_config_dir(tmp_path):
    config = tmp_path / "alt-config"
    config.mkdir()
    (config / "settings.json").write_text(
        json.dumps({"modelSettings": {OPUS: {"autoCompactWindow": 500000}}}))
    line = run_ctx(tmp_path, used=439000, pct=88,
                   env={"CLAUDE_CONFIG_DIR": str(config)})
    assert "88% 439k/500k auto-compact" in line
