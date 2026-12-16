# Copyright 2026 Google LLC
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

"""ClaudeSubstrate: Claude Code CLI as a solver substrate.

Carries the c1..c8 surface (CLAUDE_SURFACE), the one install mode (claude_root:
CLAUDE.md, .claude, and scripts copied to the workspace root, where
`claude --dangerously-skip-permissions` finds them), the `claude -p` flag contract,
and the stream-json trajectory renderer.

Authentication: direct API (ANTHROPIC_API_KEY) or Vertex AI
(CLAUDE_CODE_USE_VERTEX + ANTHROPIC_VERTEX_PROJECT_ID + CLOUD_ML_REGION).
Per-deployment differences are values in Install.extras, never subclasses.
"""

from __future__ import annotations

import json
import shutil
import socket
import tempfile
from pathlib import Path
from typing import Mapping

from .. import config
from ..core import runmark as RM
from ..core import tree as HT
from ..core.tree import SurfaceSpec
from .base import Install, Launcher, RunRequest

CLAUDE_SURFACE = SurfaceSpec(
    name="claude",
    always_on=("CLAUDE.md",),
    always_on_max=8_000,
    always_on_cap_reason=(
        "CLAUDE.md is read at session start and on every sub-agent spawn; "
        "very large files slow injection and compete with the agent's output budget"
    ),
    skill_dir=".claude/agents",
    skill_name_rule="overrides_dir",
    trigger_hint=(
        'Fix it by adding a trigger line naming `{name}` to CLAUDE.md, e.g. "When '
        "<the situation this skill handles>, read .claude/agents/{name}/SKILL.md "
        'and follow it."'
    ),
    autotrigger_file="CLAUDE.md",
    trigger_line="- When {desc}, read .claude/agents/{name}/SKILL.md and follow it.\n",
    subagent_requires_mode=False,
    plugin_dir=None,
    hooks_file=".claude/settings.json",
    hook_events=frozenset(
        {
            "PreToolUse",
            "PostToolUse",
            "PermissionRequest",
            "PreCompact",
            "PostCompact",
            "SessionStart",
            "SubagentStart",
            "SubagentStop",
            "UserPromptSubmit",
            "Stop",
        }
    ),
    compile_skill_scripts=True,
    reject_empty_always_on=True,
    stubs=(
        (
            "scripts/README.md",
            "<!-- c7: deterministic helpers, run as `python3 scripts/<name>.py`. "
            "Add one by emitting scripts/<name>.py. -->\n",
        ),
        (
            "sub_agents/README.md",
            "<!-- c5: delegated Claude Code sub-agent roles, each spawned via the Task tool "
            "in their OWN context. Add one as sub_agents/<name>/AGENT.md with frontmatter "
            "`description:`. -->\n",
        ),
        (
            ".claude/README.md",
            "<!-- c8: Claude Code hooks and settings -- the only lever that acts INSIDE the "
            "tool loop, so the model cannot skip it. Add ONE file, .claude/settings.json, "
            'with the hook schema: {"hooks": {"PostToolUse": [{"matcher": "Bash", "hooks": '
            '[{"type": "command", "command": "..."}]}]}}. A PostToolUse command that prints '
            '{"decision":"block","reason":"..."} feeds the reason back to the model. -->\n',
        ),
        (
            ".claude/agents/README.md",
            "<!-- c6: reusable Claude Code agent skills. Add one as "
            ".claude/agents/<name>/SKILL.md with YAML frontmatter: `description:` is REQUIRED "
            "(no frontmatter = skill silently dropped); `name:` is optional and must match "
            "the directory. Only name+description are advertised; the body is read on demand. "
            "-->\n",
        ),
    ),
)


CLAUDE_ROOT_ENTRIES = ("CLAUDE.md", ".claude", "scripts")


class ClaudeSubstrate:
    """Claude Code CLI behind the one Substrate interface."""

    name = "cl"

    def __init__(self, launcher: Launcher | None = None):
        self._launcher = launcher

    def surface(self) -> SurfaceSpec:
        return CLAUDE_SURFACE

    def materialise(self, tree_dir: Path, spec, ctx: Mapping[str, str]) -> Install:
        """Stage the claude_root entries for a copy to the workspace root; Claude Code
        reads CLAUDE.md and .claude/ from the working directory automatically."""
        if spec.install_mode != "claude_root":
            raise ValueError(
                f"install_mode {spec.install_mode!r} is not the claude mode; this substrate "
                f"has exactly one: 'claude_root'"
            )
        tree_dir = Path(tree_dir)
        if not HT.is_tree(CLAUDE_SURFACE, tree_dir):
            raise ValueError(f"{tree_dir} is not a claude harness tree (no CLAUDE.md)")
        staged = Path(tempfile.mkdtemp(prefix="adapt-cl-root-"))
        for entry in CLAUDE_ROOT_ENTRIES:
            src = tree_dir / entry
            if not src.exists():
                continue
            if src.is_dir():
                shutil.copytree(src, staged / entry)
            else:
                shutil.copy2(src, staged / entry)
        return Install(
            staging_dir=staged,
            fingerprint=RM.fingerprint(tree_dir),
            extras={
                "install_mode": "claude_root",
                **{k: v for k, v in ctx.items() if not k.startswith("file:")},
            },
        )

    def exec_argv(
        self,
        prompt: str,
        workspace: Path,
        model: str,
        *,
        effort: str = "high",
    ) -> list[str]:
        """The reference `claude -p` argv; the real launchers build their own.

        stream-json preserves per-event tool calls; --verbose emits tool_use/tool_result
        events that are absent from the compact json format.
        Callers use stdin=DEVNULL and `exec_env`.
        """
        argv = [
            shutil.which("claude") or "claude",
            "--dangerously-skip-permissions",
            "-p",
            prompt,
            "--output-format",
            "stream-json",
            "--verbose",
        ]
        if model:
            argv += ["--model", model]
        if effort:
            argv += ["--effort", effort]
        return argv

    def exec_env(
        self,
        base_env: Mapping[str, str],
        *,
        use_vertex: bool = False,
        project: str = "",
        region: str = "",
    ) -> dict[str, str]:
        """The reference environment for a `claude -p` execution.

        Direct API: keeps ANTHROPIC_API_KEY and ANTHROPIC_BASE_URL.
        Vertex AI: drops those keys and sets the Vertex identity variables instead.
        """
        if use_vertex:
            env = config.scrub_env(base_env)
            env["CLAUDE_CODE_USE_VERTEX"] = "1"
            env["ANTHROPIC_VERTEX_PROJECT_ID"] = project or config.VERTEX_PROJECT
            env["CLOUD_ML_REGION"] = region or config.VERTEX_REGION
        else:
            env = config.scrub_env(base_env, keep=("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL"))
        return env

    def execute(
        self, task_ref: str, install: Install, run_ids: list[str], timeout: int
    ) -> list[Path]:
        if self._launcher is None:
            raise RuntimeError(
                "ClaudeSubstrate was constructed without a launcher body; the benchmark "
                "adapter must supply one (it owns runner choice, auth flavour and "
                "read-back locations)"
            )
        return self._launcher(
            RunRequest(task_ref=task_ref, run_ids=tuple(run_ids), timeout=int(timeout)), install
        )

    def read_trajectory(
        self, stream_path: Path, *, obs_trunc: int, max_chars: int, args_trunc: int = 400
    ) -> str:
        return render_events(
            Path(stream_path), obs_trunc=obs_trunc, max_chars=max_chars, args_trunc=args_trunc
        )

    def preflight(
        self, *, require_vertex: bool = False, require_api_key: bool = False
    ) -> None:
        """Check the Claude Code CLI and credentials before money is spent."""
        cli = shutil.which("claude")
        if not cli:
            raise RuntimeError(
                "Claude Code CLI not found on PATH; install it with "
                "`npm install -g @anthropic-ai/claude-code` or add it to PATH"
            )
        use_vertex = config.CLAUDE_USE_VERTEX or require_vertex
        if use_vertex:
            if not config.VERTEX_PROJECT:
                raise config.ConfigError(
                    "Set GOOGLE_CLOUD_PROJECT (or HARNESS2_VERTEX_PROJECT) for Vertex AI"
                )
            host = (
                "aiplatform.googleapis.com"
                if config.VERTEX_REGION == "global"
                else f"{config.VERTEX_REGION}-aiplatform.googleapis.com"
            )
            with socket.create_connection((host, 443), timeout=5):
                pass
        elif require_api_key or not use_vertex:
            config.require("ANTHROPIC_API_KEY", needed_by="Claude Code direct API")


_TRUNC_FMT = "…(+{n} chars — render truncation)"


def _clip(s, n: int) -> str:
    s = "" if s is None else str(s)
    s = s.replace("\x00", "")
    if n <= 0 or len(s) <= n:
        return s
    return s[:n] + _TRUNC_FMT.format(n=len(s) - n)


def render_events(path: Path, *, obs_trunc: int, max_chars: int, args_trunc: int = 400) -> str:
    """Render a `claude -p --output-format stream-json --verbose` stream into the shared grammar.

    Each line is one JSON event. Parsing is defensive because the schema evolves across
    Claude Code versions.
    """
    try:
        raw = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return f"(failed to read trajectory: {e})"

    lines: list[str] = []
    for ln in raw.splitlines():
        ln = ln.strip()
        if not ln.startswith("{"):
            continue
        try:
            ev = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue

        etype = ev.get("type", "")

        if etype == "assistant":
            msg = ev.get("message") or {}
            for block in msg.get("content") or []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text":
                    txt = block.get("text", "")
                    if txt.strip():
                        lines.append(f"[ASSISTANT] {_clip(txt, obs_trunc)}")
                elif block.get("type") == "thinking":
                    txt = block.get("thinking", "")
                    if txt.strip():
                        lines.append(f"[THINKING] {_clip(txt, obs_trunc)}")

        elif etype == "tool_use":
            tool_name = ev.get("toolName") or ev.get("tool_name") or "tool"
            inp = ev.get("input") or {}
            args = json.dumps(inp, default=str, ensure_ascii=False) if inp else ""
            lines.append(f"[ACTION] {tool_name}({_clip(args, args_trunc)})")

        elif etype == "tool_result":
            result = ev.get("toolResult") or ev.get("tool_result") or {}
            is_error = result.get("is_error", False)
            content = result.get("content") or []
            if isinstance(content, list):
                txt = "\n".join(
                    b.get("text", "")
                    for b in content
                    if isinstance(b, dict) and b.get("type") == "text"
                )
            elif isinstance(content, str):
                txt = content
            else:
                txt = ""
            tag = "OBSERVATION ERROR" if is_error else "OBSERVATION"
            if txt.strip():
                lines.append(f"[{tag}] {_clip(txt, obs_trunc)}")

        elif etype == "result":
            if ev.get("is_error") or ev.get("subtype") == "error":
                msg = ev.get("result") or ""
                lines.append(f"[ERROR] {_clip(msg, 1000)}")
            usage = ev.get("usage") or {}
            if usage or ev.get("total_cost_usd") is not None:
                lines.append(
                    "[HARNESS] session complete | turns={t} cost=${c:.4f}".format(
                        t=ev.get("num_turns"),
                        c=float(ev.get("total_cost_usd") or 0),
                    )
                )

        elif etype == "system" and ev.get("subtype") == "init":
            model = ev.get("model", "")
            if model:
                lines.append(f"[HARNESS] claude init | model={model}")

    rendered = "\n".join(lines).strip()
    if not rendered:
        return "(no parseable events in trajectory)"
    if len(rendered) > max_chars:
        dropped = len(rendered) - max_chars
        rendered = rendered[:max_chars] + "\n" + _TRUNC_FMT.format(n=dropped)
    return rendered


def final_message(path: Path) -> str:
    """Last non-empty assistant text from the stream: the deliverable summary."""
    last = ""
    try:
        raw = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    for ln in raw.splitlines():
        ln = ln.strip()
        if not ln.startswith("{"):
            continue
        try:
            ev = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue
        if ev.get("type") == "result" and not ev.get("is_error"):
            txt = ev.get("result", "")
            if isinstance(txt, str) and txt.strip():
                last = txt
            continue
        if ev.get("type") == "assistant":
            msg = ev.get("message") or {}
            for block in msg.get("content") or []:
                if isinstance(block, dict) and block.get("type") == "text":
                    txt = block.get("text", "")
                    if txt.strip():
                        last = txt
    return last
