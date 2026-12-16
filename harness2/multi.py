"""Multi-harness runner: run several AI agents on the same tasks.

Three strategies
----------------
parallel  All agents run the same task independently and concurrently.
          Results are collected side-by-side for comparison or scoring.

pipeline  Agents run sequentially; each agent receives the previous agent's
          output/ directory as extra context injected into its harness.

vote      All agents run independently (like parallel), then a judge LLM
          reads every output/ and picks the best one; the winner is returned
          as the canonical result.
"""

from __future__ import annotations

import concurrent.futures
import json
import shutil
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import config
from .core.spec import resolve_channel_model
from .substrate.base import Install, RunRequest

# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclass
class AgentSpec:
    """One agent in a multi-harness run."""

    substrate_name: str           # "cl", "cx", "oc"
    harness_dir: Path             # directory containing CLAUDE.md / AGENTS.md / …
    label: str = ""               # human-readable tag, e.g. "planner"

    def __post_init__(self):
        self.harness_dir = Path(self.harness_dir)
        if not self.label:
            self.label = f"{self.substrate_name}@{self.harness_dir.name}"


@dataclass
class AgentResult:
    agent: AgentSpec
    task_id: str
    run_id: str
    output_dir: Path | None
    error: str | None = None
    trajectory: str = ""
    score: float | None = None     # filled in by vote strategy

    @property
    def ok(self) -> bool:
        return self.error is None and self.output_dir is not None


@dataclass
class MultiResult:
    task_id: str
    strategy: str
    results: list[AgentResult] = field(default_factory=list)
    winner: AgentResult | None = None  # set by vote strategy

    def summary(self) -> str:
        lines = [f"task={self.task_id}  strategy={self.strategy}"]
        for r in self.results:
            status = "ok" if r.ok else f"error: {r.error}"
            score = f"  score={r.score:.3f}" if r.score is not None else ""
            winner = "  ← WINNER" if r is self.winner else ""
            lines.append(f"  [{r.agent.label}] {status}{score}{winner}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Substrate factory
# ---------------------------------------------------------------------------

def _make_substrate(agent: AgentSpec):
    """Return a bare substrate (no launcher) for materialise / read_trajectory."""
    name = agent.substrate_name
    if name == "cl":
        from .substrate.claude import ClaudeSubstrate
        return ClaudeSubstrate()
    if name == "cx":
        from .substrate.codex import CodexSubstrate
        return CodexSubstrate()
    if name == "oc":
        from .substrate.opencode import OpencodeSubstrate
        return OpencodeSubstrate()
    raise ValueError(f"unknown substrate {name!r}")


def _make_bench_adapter(bench: str, agent: AgentSpec):
    """Return a benchmark adapter wired to the given agent."""
    if bench == "jb":
        from .benchmarks.jobbench import JobBenchAdapter
        return JobBenchAdapter(substrate=agent.substrate_name)
    if bench == "lab":
        from .benchmarks.lab import LabAdapter
        return LabAdapter(substrate=agent.substrate_name)
    if bench == "wb":
        raise ValueError("wb needs --subset; use MultiHarnessRunner directly")
    raise ValueError(f"unknown bench {bench!r}")


# ---------------------------------------------------------------------------
# Core runner
# ---------------------------------------------------------------------------

class MultiHarnessRunner:
    """
    Run multiple AI agents on the same set of tasks.

    Parameters
    ----------
    agents      list of AgentSpec — each describes one agent
    strategy    "parallel" | "pipeline" | "vote"
    bench       benchmark name ("jb", "lab", …) — used to build adapters
    timeout     per-agent wall timeout in seconds
    max_workers max parallel threads (parallel / vote modes)
    """

    def __init__(
        self,
        agents: list[AgentSpec],
        *,
        strategy: str = "parallel",
        bench: str = "jb",
        timeout: int = 3600,
        max_workers: int = 4,
    ):
        if strategy not in ("parallel", "pipeline", "vote"):
            raise ValueError(f"strategy must be parallel / pipeline / vote, got {strategy!r}")
        if len(agents) < 1:
            raise ValueError("need at least one agent")
        if strategy == "pipeline" and len(agents) < 2:
            raise ValueError("pipeline needs at least two agents")
        self.agents = agents
        self.strategy = strategy
        self.bench = bench
        self.timeout = timeout
        self.max_workers = max_workers
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def run(self, task_ids: list[str], run_prefix: str = "multi") -> list[MultiResult]:
        """Run all tasks; returns one MultiResult per task."""
        dispatch = {
            "parallel": self._run_parallel,
            "pipeline": self._run_pipeline,
            "vote": self._run_vote,
        }[self.strategy]
        return [dispatch(tid, f"{run_prefix}/{i:04d}") for i, tid in enumerate(task_ids)]

    def run_one(self, task_id: str, run_id: str = "multi/0000") -> MultiResult:
        dispatch = {
            "parallel": self._run_parallel,
            "pipeline": self._run_pipeline,
            "vote": self._run_vote,
        }[self.strategy]
        return dispatch(task_id, run_id)

    # ------------------------------------------------------------------
    # Strategy implementations
    # ------------------------------------------------------------------

    def _run_parallel(self, task_id: str, run_id: str) -> MultiResult:
        multi = MultiResult(task_id=task_id, strategy="parallel")
        with concurrent.futures.ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            futures = {
                pool.submit(self._execute_agent, agent, task_id, f"{run_id}/{agent.label}"): agent
                for agent in self.agents
            }
            for fut in concurrent.futures.as_completed(futures):
                multi.results.append(fut.result())
        multi.results.sort(key=lambda r: r.agent.label)
        return multi

    def _run_pipeline(self, task_id: str, run_id: str) -> MultiResult:
        """Each agent sees the previous agent's output/ as extra context."""
        multi = MultiResult(task_id=task_id, strategy="pipeline")
        prev_output: Path | None = None

        for step, agent in enumerate(self.agents):
            extra = {}
            if prev_output is not None and prev_output.is_dir():
                # inject previous output files into the harness surface
                for f in prev_output.rglob("*"):
                    if f.is_file():
                        rel = f"prev_output/{f.relative_to(prev_output)}"
                        extra[rel] = f.read_bytes()

            result = self._execute_agent(
                agent, task_id, f"{run_id}/step{step:02d}_{agent.label}",
                extra_files=extra,
            )
            multi.results.append(result)
            if result.ok and result.output_dir is not None:
                prev_output = result.output_dir
            else:
                # pipeline broken — stop here
                break

        return multi

    def _run_vote(self, task_id: str, run_id: str) -> MultiResult:
        """Run all agents in parallel then pick the best output with an LLM judge."""
        multi = self._run_parallel(task_id, run_id)
        multi.strategy = "vote"
        ok_results = [r for r in multi.results if r.ok]
        if not ok_results:
            return multi
        if len(ok_results) == 1:
            multi.winner = ok_results[0]
            multi.winner.score = 1.0
            return multi

        # ask the judge to pick
        winner = self._judge_vote(task_id, ok_results)
        multi.winner = winner
        return multi

    # ------------------------------------------------------------------
    # Single-agent execution
    # ------------------------------------------------------------------

    def _execute_agent(
        self,
        agent: AgentSpec,
        task_id: str,
        run_id: str,
        extra_files: dict[str, bytes] | None = None,
    ) -> AgentResult:
        try:
            substrate = _make_substrate(agent)
            adapter = _make_bench_adapter(self.bench, agent)
            spec = adapter.spec

            # materialise harness
            install = substrate.materialise(agent.harness_dir, spec, extra_files or {})

            # inject extra file bytes into staging dir
            if extra_files:
                for rel_path, data in extra_files.items():
                    dest = install.staging_dir / rel_path
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(data)

            req = RunRequest(
                task_ref=task_id,
                run_ids=[run_id],
                timeout=self.timeout,
            )
            try:
                output_dirs = substrate.execute(task_id, install, [run_id], self.timeout)
                output_dir = output_dirs[0] if output_dirs else None
            finally:
                shutil.rmtree(install.staging_dir, ignore_errors=True)

            return AgentResult(
                agent=agent,
                task_id=task_id,
                run_id=run_id,
                output_dir=output_dir,
            )
        except Exception as exc:  # noqa: BLE001
            return AgentResult(
                agent=agent,
                task_id=task_id,
                run_id=run_id,
                output_dir=None,
                error=str(exc),
            )

    # ------------------------------------------------------------------
    # Vote judge
    # ------------------------------------------------------------------

    def _judge_vote(self, task_id: str, results: list[AgentResult]) -> AgentResult:
        """Call a judge LLM to pick the best output from competing agents."""
        try:
            from .judge import call_judge  # may not exist in all installations
        except ImportError:
            # fallback: pick first successful result
            return results[0]

        candidates = []
        for i, r in enumerate(results):
            flat = ""
            if r.output_dir and r.output_dir.is_dir():
                for f in sorted(r.output_dir.rglob("*")):
                    if f.is_file():
                        try:
                            flat += f"\n--- {f.name} ---\n{f.read_text(errors='replace')}"
                        except OSError:
                            pass
            candidates.append({"index": i, "label": r.agent.label, "output": flat[:8000]})

        prompt = (
            f"You are judging which AI agent produced the best output for task: {task_id}\n\n"
            + "\n\n".join(
                f"=== Agent {c['index']} ({c['label']}) ===\n{c['output']}"
                for c in candidates
            )
            + "\n\nWhich agent (0-indexed) produced the best output? "
            "Reply with a JSON object: {\"winner\": <index>, \"scores\": [<float 0-1 per agent>], \"reason\": \"...\"}"
        )
        try:
            raw = call_judge(prompt)
            parsed = json.loads(raw)
            winner_idx = int(parsed["winner"])
            for i, r in enumerate(results):
                r.score = float((parsed.get("scores") or [])[i]) if i < len(parsed.get("scores", [])) else None
            return results[winner_idx]
        except Exception:  # noqa: BLE001
            return results[0]


# ---------------------------------------------------------------------------
# Convenience: parse "--agent cl:./path" style spec strings
# ---------------------------------------------------------------------------

def parse_agent_spec(s: str, label: str = "") -> AgentSpec:
    """
    Parse "substrate:path[:label]" or just "substrate" (uses current dir).

    Examples
    --------
    "cl"                       → cl, cwd, label=""
    "cl:./harnesses/planner"   → cl, harnesses/planner, label=""
    "cl:./planner:planner"     → cl, harnesses/planner, label="planner"
    """
    parts = s.split(":", 2)
    substrate = parts[0].strip()
    path = Path(parts[1].strip()) if len(parts) > 1 else Path(".")
    lbl = parts[2].strip() if len(parts) > 2 else label
    return AgentSpec(substrate_name=substrate, harness_dir=path, label=lbl or f"{substrate}@{path.name}")
