# Copyright 2026 devdone <devdoneme@gmail.com>
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Tests for ClaudeSubstrate: surface spec, materialise, trajectory rendering,
env scrubbing, exec_argv, preflight, and full workflow integration."""

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

from harness2 import config
from harness2.core import schedule, tree
from harness2.core.proposer import Proposer, Reply
from harness2.core.spec import BenchPrompts, BenchSpec, ChannelSpec
from harness2.substrate.base import Install, RunRequest
from harness2.substrate.claude import (
    CLAUDE_ROOT_ENTRIES,
    CLAUDE_SURFACE,
    ClaudeSubstrate,
    final_message,
    render_events,
)
from harness2.demo import BASE_SCRIPT, DemoProposer


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _stream(*events: dict) -> str:
    return "\n".join(json.dumps(e) for e in events)


def _write_stream(path: Path, *events: dict) -> Path:
    path.write_text(_stream(*events), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# 1. SurfaceSpec properties
# ---------------------------------------------------------------------------

class ClaudeSurfaceTests(unittest.TestCase):
    def test_always_on_is_claude_md(self):
        self.assertEqual(CLAUDE_SURFACE.always_on, ("CLAUDE.md",))

    def test_hooks_file_is_settings_json(self):
        self.assertEqual(CLAUDE_SURFACE.hooks_file, ".claude/settings.json")

    def test_skill_dir(self):
        self.assertEqual(CLAUDE_SURFACE.skill_dir, ".claude/agents")

    def test_hook_events_include_core_events(self):
        for ev in ("PreToolUse", "PostToolUse", "SessionStart", "Stop"):
            self.assertIn(ev, CLAUDE_SURFACE.hook_events)

    def test_reject_empty_always_on(self):
        self.assertTrue(CLAUDE_SURFACE.reject_empty_always_on)

    def test_name(self):
        self.assertEqual(CLAUDE_SURFACE.name, "claude")

    def test_root_entries(self):
        self.assertIn("CLAUDE.md", CLAUDE_ROOT_ENTRIES)
        self.assertIn(".claude", CLAUDE_ROOT_ENTRIES)
        self.assertIn("scripts", CLAUDE_ROOT_ENTRIES)

    def test_substrate_name(self):
        self.assertEqual(ClaudeSubstrate.name, "cl")

    def test_surface_method(self):
        self.assertIs(ClaudeSubstrate().surface(), CLAUDE_SURFACE)

    def test_install_mode_in_spec(self):
        from harness2.core.spec import INSTALL_MODES
        self.assertIn("claude_root", INSTALL_MODES)


# ---------------------------------------------------------------------------
# 2. materialise()
# ---------------------------------------------------------------------------

class MaterialiseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def _make_tree(self, extras: dict | None = None) -> Path:
        d = self.root / "tree"
        d.mkdir()
        (d / "CLAUDE.md").write_text("# instructions\n")
        (d / ".claude").mkdir()
        (d / ".claude" / "settings.json").write_text('{"hooks": {}}\n')
        (d / "scripts").mkdir()
        (d / "scripts" / "helper.py").write_text("print('ok')\n")
        for rel, body in (extras or {}).items():
            p = d / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(body)
        return d

    def _spec(self):
        class _Spec:
            install_mode = "claude_root"
        return _Spec()

    def test_materialise_copies_root_entries(self):
        tree_dir = self._make_tree()
        install = ClaudeSubstrate().materialise(tree_dir, self._spec(), {})
        self.assertTrue((install.staging_dir / "CLAUDE.md").is_file())
        self.assertTrue((install.staging_dir / ".claude" / "settings.json").is_file())
        self.assertTrue((install.staging_dir / "scripts" / "helper.py").is_file())

    def test_materialise_install_mode_stored_in_extras(self):
        install = ClaudeSubstrate().materialise(self._make_tree(), self._spec(), {})
        self.assertEqual(install.extras["install_mode"], "claude_root")

    def test_materialise_wrong_mode_raises(self):
        class _BadSpec:
            install_mode = "workspace_config"
        with self.assertRaises(ValueError, msg="wrong mode should raise"):
            ClaudeSubstrate().materialise(self._make_tree(), _BadSpec(), {})

    def test_materialise_missing_claude_md_raises(self):
        empty = self.root / "empty"
        empty.mkdir()
        with self.assertRaises(ValueError):
            ClaudeSubstrate().materialise(empty, self._spec(), {})

    def test_materialise_ctx_file_entries_not_in_extras(self):
        tree_dir = self._make_tree()
        ctx = {"file:task.txt": "content", "token": "abc"}
        install = ClaudeSubstrate().materialise(tree_dir, self._spec(), ctx)
        self.assertNotIn("file:task.txt", install.extras)
        self.assertIn("token", install.extras)

    def test_materialise_missing_entry_skipped(self):
        d = self.root / "minimal"
        d.mkdir()
        (d / "CLAUDE.md").write_text("# hi\n")
        install = ClaudeSubstrate().materialise(d, self._spec(), {})
        self.assertFalse((install.staging_dir / "scripts").exists())
        self.assertFalse((install.staging_dir / ".claude").exists())

    def test_fingerprint_is_stable(self):
        tree_dir = self._make_tree()
        a = ClaudeSubstrate().materialise(tree_dir, self._spec(), {})
        b = ClaudeSubstrate().materialise(tree_dir, self._spec(), {})
        self.assertEqual(a.fingerprint, b.fingerprint)

    def test_fingerprint_changes_on_edit(self):
        tree_dir = self._make_tree()
        a = ClaudeSubstrate().materialise(tree_dir, self._spec(), {})
        (tree_dir / "CLAUDE.md").write_text("# changed\n")
        b = ClaudeSubstrate().materialise(tree_dir, self._spec(), {})
        self.assertNotEqual(a.fingerprint, b.fingerprint)


# ---------------------------------------------------------------------------
# 3. render_events()
# ---------------------------------------------------------------------------

class RenderEventsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def _path(self, name="stream.jsonl"):
        return self.tmp / name

    def test_assistant_text_rendered(self):
        p = _write_stream(self._path(),
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "Hello."}]}},
        )
        self.assertIn("[ASSISTANT] Hello.", render_events(p, obs_trunc=5000, max_chars=100_000))

    def test_thinking_block_rendered(self):
        p = _write_stream(self._path(),
            {"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": "step1"}]}},
        )
        self.assertIn("[THINKING] step1", render_events(p, obs_trunc=5000, max_chars=100_000))

    def test_tool_use_rendered(self):
        p = _write_stream(self._path(),
            {"type": "tool_use", "toolName": "Bash", "input": {"command": "ls"}},
        )
        out = render_events(p, obs_trunc=5000, max_chars=100_000)
        self.assertIn("[ACTION] Bash(", out)
        self.assertIn("ls", out)

    def test_tool_result_rendered(self):
        p = _write_stream(self._path(),
            {"type": "tool_result", "toolResult": {
                "is_error": False,
                "content": [{"type": "text", "text": "file1.py\n"}],
            }},
        )
        self.assertIn("[OBSERVATION] file1.py", render_events(p, obs_trunc=5000, max_chars=100_000))

    def test_tool_result_error_tag(self):
        p = _write_stream(self._path(),
            {"type": "tool_result", "toolResult": {
                "is_error": True,
                "content": [{"type": "text", "text": "not found"}],
            }},
        )
        self.assertIn("[OBSERVATION ERROR]", render_events(p, obs_trunc=5000, max_chars=100_000))

    def test_result_event_shows_cost(self):
        p = _write_stream(self._path(),
            {"type": "result", "subtype": "success", "is_error": False,
             "num_turns": 3, "total_cost_usd": 0.0025, "result": "Done."},
        )
        out = render_events(p, obs_trunc=5000, max_chars=100_000)
        self.assertIn("[HARNESS] session complete", out)
        self.assertIn("0.0025", out)

    def test_result_error_rendered(self):
        p = _write_stream(self._path(),
            {"type": "result", "subtype": "error", "is_error": True, "result": "API error"},
        )
        self.assertIn("[ERROR] API error", render_events(p, obs_trunc=5000, max_chars=100_000))

    def test_system_init_rendered(self):
        p = _write_stream(self._path(),
            {"type": "system", "subtype": "init", "model": "claude-sonnet-4-5"},
        )
        out = render_events(p, obs_trunc=5000, max_chars=100_000)
        self.assertIn("[HARNESS] claude init", out)
        self.assertIn("claude-sonnet-4-5", out)

    def test_obs_trunc_applied(self):
        long_text = "x" * 200
        p = _write_stream(self._path(),
            {"type": "tool_result", "toolResult": {
                "is_error": False,
                "content": [{"type": "text", "text": long_text}],
            }},
        )
        out = render_events(p, obs_trunc=50, max_chars=100_000)
        self.assertIn("…(+", out)

    def test_args_trunc_applied(self):
        p = _write_stream(self._path(),
            {"type": "tool_use", "toolName": "Bash", "input": {"command": "z" * 500}},
        )
        out = render_events(p, obs_trunc=5000, max_chars=100_000, args_trunc=100)
        self.assertIn("…(+", out)

    def test_max_chars_truncated(self):
        events = [
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "y" * 100}]}}
            for _ in range(20)
        ]
        p = _write_stream(self._path(), *events)
        out = render_events(p, obs_trunc=5000, max_chars=500)
        self.assertIn("…(+", out)
        self.assertLessEqual(len(out), 600)

    def test_empty_stream_returns_no_events_message(self):
        p = self._path()
        p.write_text("")
        self.assertIn("no parseable events", render_events(p, obs_trunc=5000, max_chars=100_000))

    def test_junk_lines_tolerated(self):
        p = self._path()
        p.write_text(
            "not json\n"
            + json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "ok"}]}})
            + "\nmore junk\n"
        )
        self.assertIn("[ASSISTANT] ok", render_events(p, obs_trunc=5000, max_chars=100_000))

    def test_missing_file_returns_error_string(self):
        out = render_events(self.tmp / "nonexistent.jsonl", obs_trunc=5000, max_chars=100_000)
        self.assertIn("failed to read", out)

    def test_null_bytes_stripped(self):
        p = self._path()
        p.write_bytes(
            json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "hi\x00there"}]}}).encode()
        )
        out = render_events(p, obs_trunc=5000, max_chars=100_000)
        self.assertNotIn("\x00", out)


# ---------------------------------------------------------------------------
# 4. final_message()
# ---------------------------------------------------------------------------

class FinalMessageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_result_event_wins(self):
        p = _write_stream(self.tmp / "s.jsonl",
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "interim"}]}},
            {"type": "result", "subtype": "success", "is_error": False, "result": "Final answer."},
        )
        self.assertEqual(final_message(p), "Final answer.")

    def test_last_assistant_text_fallback(self):
        p = _write_stream(self.tmp / "s.jsonl",
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "first"}]}},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "last"}]}},
        )
        self.assertEqual(final_message(p), "last")

    def test_error_result_not_returned(self):
        p = _write_stream(self.tmp / "s.jsonl",
            {"type": "result", "subtype": "error", "is_error": True, "result": "boom"},
        )
        self.assertEqual(final_message(p), "")

    def test_missing_file_returns_empty(self):
        self.assertEqual(final_message(self.tmp / "nope.jsonl"), "")


# ---------------------------------------------------------------------------
# 5. exec_argv()
# ---------------------------------------------------------------------------

class ExecArgvTests(unittest.TestCase):
    def test_contains_dangerously_skip(self):
        argv = ClaudeSubstrate().exec_argv("do it", Path("/ws"), "claude-sonnet-4-5")
        self.assertIn("--dangerously-skip-permissions", argv)

    def test_contains_print_flag(self):
        argv = ClaudeSubstrate().exec_argv("do it", Path("/ws"), "claude-sonnet-4-5")
        self.assertIn("-p", argv)

    def test_stream_json_format(self):
        argv = ClaudeSubstrate().exec_argv("do it", Path("/ws"), "claude-sonnet-4-5")
        self.assertIn("stream-json", argv)

    def test_model_included(self):
        argv = ClaudeSubstrate().exec_argv("do it", Path("/ws"), "claude-haiku-5-5")
        self.assertIn("claude-haiku-5-5", argv)

    def test_effort_included(self):
        argv = ClaudeSubstrate().exec_argv("do it", Path("/ws"), "m", effort="low")
        self.assertIn("low", argv)

    def test_no_model_when_empty(self):
        argv = ClaudeSubstrate().exec_argv("do it", Path("/ws"), "")
        self.assertNotIn("--model", argv)

    def test_no_effort_when_empty(self):
        argv = ClaudeSubstrate().exec_argv("do it", Path("/ws"), "m", effort="")
        self.assertNotIn("--effort", argv)


# ---------------------------------------------------------------------------
# 6. exec_env() — secret scrubbing
# ---------------------------------------------------------------------------

class ExecEnvTests(unittest.TestCase):
    _HOST = {
        "ANTHROPIC_API_KEY": "sk-ant",
        "ANTHROPIC_BASE_URL": "https://proxy.example/v1",
        "ANTHROPIC_AUTH_TOKEN": "tok-ant",
        "OPENAI_API_KEY": "sk-openai",
        "HARNESS2_JUDGE_API_KEY": "secret-judge",
        "GITHUB_TOKEN": "ghp_secret",
        "GOOGLE_APPLICATION_CREDENTIALS": "/adc.json",
    }

    def test_direct_api_keeps_anthropic_key(self):
        with patch.dict("os.environ", self._HOST):
            env = ClaudeSubstrate().exec_env(config.os.environ, use_vertex=False)
        self.assertIn("ANTHROPIC_API_KEY", env)
        self.assertIn("ANTHROPIC_BASE_URL", env)

    def test_direct_api_scrubs_other_secrets(self):
        with patch.dict("os.environ", self._HOST):
            env = ClaudeSubstrate().exec_env(config.os.environ, use_vertex=False)
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertNotIn("HARNESS2_JUDGE_API_KEY", env)
        self.assertNotIn("GITHUB_TOKEN", env)
        self.assertNotIn("ANTHROPIC_AUTH_TOKEN", env)

    def test_vertex_scrubs_anthropic_key(self):
        with patch.dict("os.environ", self._HOST):
            with patch.object(config, "VERTEX_PROJECT", "my-project"):
                with patch.object(config, "VERTEX_REGION", "us-central1"):
                    env = ClaudeSubstrate().exec_env(config.os.environ, use_vertex=True)
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertNotIn("ANTHROPIC_BASE_URL", env)

    def test_vertex_sets_identity_vars(self):
        with patch.dict("os.environ", self._HOST):
            env = ClaudeSubstrate().exec_env(
                config.os.environ, use_vertex=True, project="p1", region="us-east1"
            )
        self.assertEqual(env["CLAUDE_CODE_USE_VERTEX"], "1")
        self.assertEqual(env["ANTHROPIC_VERTEX_PROJECT_ID"], "p1")
        self.assertEqual(env["CLOUD_ML_REGION"], "us-east1")

    def test_vertex_project_falls_back_to_config(self):
        with patch.dict("os.environ", self._HOST):
            with patch.object(config, "VERTEX_PROJECT", "config-project"):
                with patch.object(config, "VERTEX_REGION", "eu-west1"):
                    env = ClaudeSubstrate().exec_env(config.os.environ, use_vertex=True)
        self.assertEqual(env["ANTHROPIC_VERTEX_PROJECT_ID"], "config-project")
        self.assertEqual(env["CLOUD_ML_REGION"], "eu-west1")

    def test_non_secret_passthrough(self):
        base = dict(self._HOST)
        base["MY_APP_VAR"] = "hello"
        env = ClaudeSubstrate().exec_env(base, use_vertex=False)
        self.assertIn("MY_APP_VAR", env)


# ---------------------------------------------------------------------------
# 7. execute() — requires launcher
# ---------------------------------------------------------------------------

class ExecuteTests(unittest.TestCase):
    def test_no_launcher_raises(self):
        sub = ClaudeSubstrate()
        install = Install(staging_dir=Path("/tmp"), fingerprint="fp")
        with self.assertRaises(RuntimeError, msg="no launcher should raise"):
            sub.execute("task", install, ["r1"], 60)

    def test_launcher_called_with_correct_request(self):
        called = []

        def launcher(req: RunRequest, install: Install):
            called.append((req, install))
            return [Path("/run/r1")]

        sub = ClaudeSubstrate(launcher=launcher)
        install = Install(staging_dir=Path("/staged"), fingerprint="fp")
        result = sub.execute("my_task", install, ["r1", "r2"], 120)
        self.assertEqual(len(called), 1)
        req, inst = called[0]
        self.assertEqual(req.task_ref, "my_task")
        self.assertEqual(req.run_ids, ("r1", "r2"))
        self.assertEqual(req.timeout, 120)
        self.assertEqual(result, [Path("/run/r1")])

    def test_timeout_coerced_to_int(self):
        called = []
        ClaudeSubstrate(launcher=lambda r, i: called.append(r) or []).execute(
            "t", Install(Path("/s"), "fp"), ["r"], 90.7
        )
        self.assertEqual(called[0].timeout, 90)


# ---------------------------------------------------------------------------
# 8. preflight()
# ---------------------------------------------------------------------------

class PreflightTests(unittest.TestCase):
    def test_missing_cli_raises(self):
        with patch("shutil.which", return_value=None):
            with self.assertRaises(RuntimeError, msg="missing CLI should raise"):
                ClaudeSubstrate().preflight()

    def test_missing_api_key_raises(self):
        with (
            patch("shutil.which", return_value="/usr/bin/claude"),
            patch.object(config, "CLAUDE_USE_VERTEX", False),
            patch.dict("os.environ", {}, clear=True),
        ):
            with self.assertRaises(config.ConfigError):
                ClaudeSubstrate().preflight(require_api_key=True)

    def test_vertex_missing_project_raises(self):
        with (
            patch("shutil.which", return_value="/usr/bin/claude"),
            patch.object(config, "VERTEX_PROJECT", ""),
        ):
            with self.assertRaises(config.ConfigError):
                ClaudeSubstrate().preflight(require_vertex=True)

    def test_cli_found_and_key_set_passes(self):
        with (
            patch("shutil.which", return_value="/usr/bin/claude"),
            patch.object(config, "CLAUDE_USE_VERTEX", False),
            patch.dict("os.environ", {"ANTHROPIC_API_KEY": "sk-test"}),
        ):
            ClaudeSubstrate().preflight(require_api_key=True)


# ---------------------------------------------------------------------------
# 9. read_trajectory() delegates to render_events
# ---------------------------------------------------------------------------

class ReadTrajectoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_read_trajectory_returns_rendered_string(self):
        p = _write_stream(self.tmp / "traj.jsonl",
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "done"}]}},
        )
        out = ClaudeSubstrate().read_trajectory(p, obs_trunc=5000, max_chars=100_000)
        self.assertIn("[ASSISTANT] done", out)


# ---------------------------------------------------------------------------
# 10. CLAUDE_SURFACE tree validation
# ---------------------------------------------------------------------------

class ClaudeSurfaceValidationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def _base_tree(self) -> tree.Tree:
        return {"CLAUDE.md": "# instructions\n"}

    def test_valid_tree_passes(self):
        from harness2.core.tree import validate
        validate(CLAUDE_SURFACE, self._base_tree())

    def test_empty_always_on_raises(self):
        from harness2.core.tree import validate
        with self.assertRaises(ValueError):
            validate(CLAUDE_SURFACE, {"CLAUDE.md": ""})

    def test_skill_without_description_raises(self):
        from harness2.core.tree import validate
        t = self._base_tree()
        t["CLAUDE.md"] += "- When X, read .claude/agents/myjob/SKILL.md\n"
        t[".claude/agents/myjob/SKILL.md"] = "# no frontmatter\n"
        with self.assertRaises(ValueError, msg="missing description should fail"):
            validate(CLAUDE_SURFACE, t)

    def test_skill_without_trigger_raises(self):
        from harness2.core.tree import validate
        t = self._base_tree()
        t[".claude/agents/myjob/SKILL.md"] = "---\ndescription: does X\n---\n# body\n"
        with self.assertRaises(ValueError, msg="untriggered skill should fail"):
            validate(CLAUDE_SURFACE, t)

    def test_valid_hook_file_passes(self):
        from harness2.core.tree import validate
        t = self._base_tree()
        t[".claude/settings.json"] = json.dumps({
            "hooks": {
                "PostToolUse": [
                    {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo hi"}]}
                ]
            }
        })
        validate(CLAUDE_SURFACE, t)

    def test_invalid_hook_event_raises(self):
        from harness2.core.tree import validate
        t = self._base_tree()
        t[".claude/settings.json"] = json.dumps({
            "hooks": {"UnknownEvent": [{"hooks": [{"type": "command", "command": "x"}]}]}
        })
        with self.assertRaises(ValueError):
            validate(CLAUDE_SURFACE, t)

    def test_broken_hook_json_raises(self):
        from harness2.core.tree import validate
        t = self._base_tree()
        t[".claude/settings.json"] = "not json {"
        with self.assertRaises(ValueError):
            validate(CLAUDE_SURFACE, t)

    def test_script_compiles(self):
        from harness2.core.tree import validate
        t = self._base_tree()
        t["scripts/compute.py"] = "total = sum([1, 2, 3])\n"
        validate(CLAUDE_SURFACE, t)

    def test_broken_script_raises(self):
        from harness2.core.tree import validate
        t = self._base_tree()
        t["scripts/bad.py"] = "def f(\n"
        with self.assertRaises(ValueError):
            validate(CLAUDE_SURFACE, t)


# ---------------------------------------------------------------------------
# 11. Full workflow with ClaudeSubstrate and a mock launcher
# ---------------------------------------------------------------------------

class ClaudeDemoAdapter:
    """DemoAdapter variant wired to ClaudeSubstrate with claude_root install mode."""

    def __init__(self, root: Path):
        self.root = root
        self.substrate = ClaudeSubstrate(launcher=self._launch)
        channel = ChannelSpec("claude_cli", "claude-sonnet-4-5")
        self.spec = BenchSpec(
            name="demo_claude",
            runs_root=root / "runs",
            install_mode="claude_root",
            prompts=BenchPrompts(work="reconcile signed amounts in a transaction ledger"),
            channels={"proposer": channel, "selector": channel},
            leak_globs=("reference_answer.txt",),
        )
        self.execution_count = 0
        base: tree.Tree = {"CLAUDE.md": "Reconcile the ledger using python scripts/summarize.py.\n"}
        base["scripts/summarize.py"] = BASE_SCRIPT
        tree.write_tree(self.substrate.surface(), base, self.base_harness(), stubs=False)
        for task_id, amounts in (
            ("ledger-1", "100.25\n-20.10\n5.00\n"),
            ("ledger-2", "35.50\n-10.25\n-5.00\n"),
        ):
            source = self.task_files(task_id)
            source.mkdir(parents=True, exist_ok=True)
            (source / "ledger.csv").write_text("amount\n" + amounts, encoding="utf-8")

    def _launch(self, req: RunRequest, install: Install) -> list[Path]:
        """Mock launcher: runs the actual Python script deterministically."""
        run_dirs = []
        for run_id in req.run_ids:
            self.execution_count += 1
            run_dir = self.root / "executions" / run_id
            run_dir.mkdir(parents=True, exist_ok=True)
            script = install.staging_dir / "scripts" / "summarize.py"
            task_id = req.task_ref
            result = subprocess.run(
                [sys.executable, str(script), str(self.task_files(task_id) / "ledger.csv")],
                capture_output=True,
                text=True,
                check=True,
                timeout=10,
                env=config.scrub_env(),
            )
            (run_dir / "answer.txt").write_text(result.stdout, encoding="utf-8")
            traj = json.dumps({
                "type": "assistant",
                "message": {"content": [{"type": "text", "text": result.stdout.strip()}]},
            }) + "\n" + json.dumps({
                "type": "result", "subtype": "success", "is_error": False,
                "num_turns": 1, "total_cost_usd": 0.0001, "result": result.stdout.strip(),
            })
            (run_dir / "stream.jsonl").write_text(traj, encoding="utf-8")
            run_dirs.append(run_dir)
        return run_dirs

    def tasks(self, split: str = "all") -> list[str]:
        return ["ledger-1", "ledger-2"]

    def domain_of(self, task_id: str) -> str:
        return "accounting"

    def task_prompt(self, task_id: str) -> str:
        return "Sum every signed amount in ledger.csv. Return Total: with two decimal places."

    def task_files(self, task_id: str) -> Path:
        return self.root / "sources" / task_id

    def base_harness(self) -> Path:
        return self.root / "base"

    def validate_tree(self, harness: tree.Tree) -> None:
        if "scripts/summarize.py" not in harness:
            raise ValueError("The local executor requires scripts/summarize.py")

    def execute(
        self, task_id: str, harness_dir: Path | None, run_id: str, *, timeout: int | None = None
    ) -> Path:
        install = self.substrate.materialise(
            harness_dir or self.base_harness(),
            type("S", (), {"install_mode": "claude_root"})(),
            {},
        )
        dirs = self.substrate.execute(task_id, install, [run_id], timeout=timeout or 30)
        return dirs[0]

    def delivered(self, run_dir: Path) -> bool:
        return (run_dir / "answer.txt").is_file()

    def trajectory(self, run_dir: Path, *, obs_trunc: int) -> str:
        return self.substrate.read_trajectory(
            run_dir / "stream.jsonl", obs_trunc=obs_trunc, max_chars=200_000
        )

    def deliverable_text(self, run_dir: Path) -> str:
        return (run_dir / "answer.txt").read_text(encoding="utf-8")

    def deliverable_files(self, run_dir: Path) -> dict[str, str]:
        return {"answer.txt": self.deliverable_text(run_dir)}


class ClaudeWorkflowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.adapter = ClaudeDemoAdapter(self.root)
        self.proposer = DemoProposer(
            ChannelSpec("opencode", "local/deterministic"),
        )

    def _run(self, k=1):
        return schedule.run_domain(
            "accounting",
            self.adapter.tasks(),
            k,
            adapter=self.adapter,
            prop=self.proposer,
            runs_root=self.adapter.spec.runs_root,
            library_root=self.root / "library" / str(k),
        )

    def test_base_execution_produces_correct_totals(self):
        # BASE_SCRIPT sums only positive amounts: ledger-1 → 100.25+5.00, ledger-2 → 35.50
        for task_id, expected in [("ledger-1", "105.25"), ("ledger-2", "35.50")]:
            with self.subTest(task=task_id):
                run_dir = self.adapter.execute(task_id, None, f"base-{task_id}")
                self.assertTrue(self.adapter.delivered(run_dir))
                text = self.adapter.deliverable_text(run_dir)
                self.assertIn(expected, text)

    def test_trajectory_has_shared_grammar(self):
        run_dir = self.adapter.execute("ledger-1", None, "traj-test")
        traj = self.adapter.trajectory(run_dir, obs_trunc=5000)
        self.assertIn("[ASSISTANT]", traj)
        self.assertIn("[HARNESS] session complete", traj)

    def test_substrate_name_is_cl(self):
        self.assertEqual(self.adapter.substrate.name, "cl")

    def test_install_mode_in_extras(self):
        spec = type("S", (), {"install_mode": "claude_root"})()
        install = self.adapter.substrate.materialise(self.adapter.base_harness(), spec, {})
        self.assertEqual(install.extras["install_mode"], "claude_root")

    def test_k1_workflow_runs_without_error(self):
        result = self._run(k=1)
        self.assertIsNotNone(result)

    def test_execution_count_matches_runs(self):
        self.adapter.execute("ledger-1", None, "c1")
        self.adapter.execute("ledger-2", None, "c2")
        self.assertEqual(self.adapter.execution_count, 2)


if __name__ == "__main__":
    unittest.main()
