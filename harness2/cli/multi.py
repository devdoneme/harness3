"""harness3-multi: run multiple AI agents on the same tasks.

Strategies
----------
  parallel   All agents run concurrently on every task.
             Outputs are stored side-by-side for comparison.

  pipeline   Agents chain sequentially: agent-1 output/ is injected as
             context into agent-2, and so on (planner → coder → reviewer).

  vote       All agents run concurrently, then a judge LLM picks the best
             output for each task.

Examples
--------
  # Compare Claude vs Codex on JobBench
  harness3-multi --bench jb \\
      --agent cl:./harnesses/claude \\
      --agent cx:./harnesses/codex \\
      --strategy parallel --max-tasks 5

  # Pipeline: planner → coder → reviewer
  harness3-multi --bench jb \\
      --agent cl:./harnesses/planner:planner \\
      --agent cx:./harnesses/coder:coder \\
      --agent cl:./harnesses/reviewer:reviewer \\
      --strategy pipeline --max-tasks 3

  # Vote: three agents, judge picks winner
  harness3-multi --bench jb \\
      --agent cl:./harnesses/cl-v1:claude-v1 \\
      --agent cl:./harnesses/cl-v2:claude-v2 \\
      --agent oc:./harnesses/oc:opencode \\
      --strategy vote --max-tasks 10
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ..multi import AgentSpec, MultiHarnessRunner, parse_agent_spec


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="harness3-multi",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument(
        "--bench",
        choices=("jb", "lab"),
        default="jb",
        help="benchmark to run (default: jb)",
    )
    p.add_argument(
        "--agent",
        dest="agents",
        metavar="SPEC",
        action="append",
        required=True,
        help=(
            'agent spec: "substrate[:harness_dir[:label]]"  e.g.  cl:./harnesses/claude:planner  '
            "substrate: cl (claude) | cx (codex) | oc (opencode)"
        ),
    )
    p.add_argument(
        "--strategy",
        choices=("parallel", "pipeline", "vote"),
        default="parallel",
        help="multi-agent strategy (default: parallel)",
    )
    p.add_argument("--max-tasks", type=int, default=None, metavar="N")
    p.add_argument("--split", default="all", metavar="SPLIT")
    p.add_argument(
        "--timeout",
        type=int,
        default=3600,
        metavar="SECONDS",
        help="per-agent wall timeout (default: 3600)",
    )
    p.add_argument(
        "--max-workers",
        type=int,
        default=4,
        metavar="N",
        help="max parallel agent threads (default: 4)",
    )
    p.add_argument("--run-prefix", default="multi", metavar="PREFIX")
    p.add_argument("--dry-run", action="store_true", help="show config and exit")
    return p


def main(argv=None) -> int:
    p = _build_parser()
    args = p.parse_args(argv)

    # --- parse agent specs ---
    agents: list[AgentSpec] = []
    for raw in args.agents:
        try:
            agents.append(parse_agent_spec(raw))
        except Exception as exc:
            p.error(f"bad --agent spec {raw!r}: {exc}")

    # --- validate strategy constraints ---
    if args.strategy == "pipeline" and len(agents) < 2:
        p.error("--strategy pipeline requires at least 2 --agent specs")

    # --- print plan ---
    print(f"\nharness3-multi")
    print(f"  bench     : {args.bench}")
    print(f"  strategy  : {args.strategy}")
    print(f"  agents    :")
    for a in agents:
        print(f"    [{a.label}]  {a.substrate_name}  ←  {a.harness_dir}")
    print(f"  timeout   : {args.timeout}s per agent")
    print(f"  max-tasks : {args.max_tasks or 'all'}")
    print()

    if args.dry_run:
        print("Dry run — exiting.")
        return 0

    # --- build task list ---
    try:
        from ..benchmarks.jobbench import JobBenchAdapter
        from ..benchmarks.lab import LabAdapter

        if args.bench == "jb":
            adapter = JobBenchAdapter(substrate=agents[0].substrate_name)
        else:
            adapter = LabAdapter(substrate=agents[0].substrate_name)
        all_tasks = adapter.tasks(split=args.split)
    except Exception as exc:
        print(f"Error loading tasks: {exc}", file=sys.stderr)
        return 1

    tasks = all_tasks[: args.max_tasks] if args.max_tasks else all_tasks
    print(f"  tasks ({len(tasks)}):")
    for t in tasks[:5]:
        print(f"    {t}")
    if len(tasks) > 5:
        print(f"    … and {len(tasks) - 5} more")
    print()

    # --- run ---
    runner = MultiHarnessRunner(
        agents=agents,
        strategy=args.strategy,
        bench=args.bench,
        timeout=args.timeout,
        max_workers=args.max_workers,
    )

    failed = 0
    for i, task_id in enumerate(tasks):
        run_id = f"{args.run_prefix}/{i:04d}"
        print(f"[{i+1}/{len(tasks)}] {task_id} …", flush=True)
        multi = runner.run_one(task_id, run_id)
        print(multi.summary())
        print()
        if not any(r.ok for r in multi.results):
            failed += 1

    print(f"Done. {len(tasks) - failed}/{len(tasks)} tasks had at least one successful agent.")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
