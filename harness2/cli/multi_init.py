"""harness3-multi-init: scaffold a multi-agent harness set.

Creates a folder structure ready for harness3-multi, with one harness
directory per agent in the chosen pipeline or ensemble pattern.

Patterns
--------
  pipeline-3   planner → coder → reviewer  (3 agents, all Claude)
  pipeline-2   researcher → writer          (2 agents)
  ensemble     3 independent agents (cl + cx + oc) for vote strategy
  custom       N agents, same substrate, blank harness each

Examples
--------
  harness3-multi-init pipeline-3 --out ./harnesses
  harness3-multi-init ensemble   --out ./harnesses --bench jb
  harness3-multi-init custom     --out ./harnesses --agents cl cl cx
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from textwrap import dedent

# ---------------------------------------------------------------------------
# Harness templates per role in a pipeline
# ---------------------------------------------------------------------------

_SETTINGS = {
    "permissions": {
        "allow": ["Bash(python3:*)", "Bash(ls:*)", "Bash(cat:*)", "Bash(find:*)", "Bash(grep:*)"]
    }
}

_TEMPLATES: dict[str, dict[str, str]] = {
    "planner": {
        "CLAUDE.md": dedent("""\
            # Planner Agent

            Your role: analyse the task and produce a detailed plan.

            ## Instructions
            1. Read `task/TASK_INSTRUCTIONS.txt`
            2. Identify the deliverables required
            3. Break the work into numbered steps
            4. Write your plan to `output/plan.md`

            ## Output
            - `output/plan.md` — step-by-step plan for the next agent
        """),
    },
    "coder": {
        "CLAUDE.md": dedent("""\
            # Coder Agent

            Your role: implement the solution following the plan in `prev_output/plan.md`.

            ## Instructions
            1. Read `task/TASK_INSTRUCTIONS.txt` for requirements
            2. Read `prev_output/plan.md` for the plan from the planner agent
            3. Implement the solution
            4. Write all code and deliverables to `output/`

            ## Output
            - Write every deliverable file to `output/`
        """),
    },
    "reviewer": {
        "CLAUDE.md": dedent("""\
            # Reviewer Agent

            Your role: review the work in `prev_output/` and produce a corrected final version.

            ## Instructions
            1. Read `task/TASK_INSTRUCTIONS.txt` for the original requirements
            2. Read everything in `prev_output/` — the previous agent's work
            3. Identify issues: correctness, completeness, style
            4. Write an improved final version to `output/`
            5. Write a brief review note to `output/REVIEW.md`

            ## Output
            - `output/` — final corrected deliverables
            - `output/REVIEW.md` — what was changed and why
        """),
    },
    "researcher": {
        "CLAUDE.md": dedent("""\
            # Researcher Agent

            Your role: gather information and produce a research brief.

            ## Instructions
            1. Read `task/TASK_INSTRUCTIONS.txt`
            2. Research the topic using available tools and files
            3. Write a structured research brief to `output/research.md`

            ## Output
            - `output/research.md` — facts, sources, key findings
        """),
    },
    "writer": {
        "CLAUDE.md": dedent("""\
            # Writer Agent

            Your role: produce the final document using the research in `prev_output/research.md`.

            ## Instructions
            1. Read `task/TASK_INSTRUCTIONS.txt` for requirements
            2. Read `prev_output/research.md` for research from the researcher agent
            3. Write the final document to `output/`

            ## Output
            - Write deliverables to `output/` as specified in the task instructions
        """),
    },
    "agent": {
        "CLAUDE.md": dedent("""\
            # Agent

            ## Instructions
            1. Read `task/TASK_INSTRUCTIONS.txt`
            2. Complete the task
            3. Write all deliverables to `output/`
        """),
    },
}

# ---------------------------------------------------------------------------
# Pattern definitions
# ---------------------------------------------------------------------------

PATTERNS: dict[str, dict] = {
    "pipeline-3": {
        "description": "planner → coder → reviewer (3 Claude agents, pipeline strategy)",
        "strategy": "pipeline",
        "agents": [
            ("cl", "planner"),
            ("cx", "coder"),
            ("cl", "reviewer"),
        ],
        "command_hint": "--strategy pipeline",
    },
    "pipeline-2": {
        "description": "researcher → writer (2 agents, pipeline strategy)",
        "strategy": "pipeline",
        "agents": [
            ("cl", "researcher"),
            ("cl", "writer"),
        ],
        "command_hint": "--strategy pipeline",
    },
    "ensemble": {
        "description": "3 independent agents (cl + cx + oc) for vote strategy",
        "strategy": "vote",
        "agents": [
            ("cl", "agent-cl"),
            ("cx", "agent-cx"),
            ("oc", "agent-oc"),
        ],
        "command_hint": "--strategy vote",
    },
}


# ---------------------------------------------------------------------------
# Scaffold
# ---------------------------------------------------------------------------

def scaffold_multi(
    out_dir: Path,
    agents: list[tuple[str, str]],   # [(substrate, label), …]
    *,
    dry_run: bool = False,
) -> list[Path]:
    """Create one harness directory per agent. Returns list of created dirs."""
    created = []
    for substrate, label in agents:
        hdir = out_dir / label
        template = _TEMPLATES.get(label, _TEMPLATES["agent"])
        files = {
            hdir / "CLAUDE.md": template["CLAUDE.md"],
            hdir / ".claude" / "settings.json": json.dumps(_SETTINGS, indent=2) + "\n",
        }
        for path, content in files.items():
            rel = path.relative_to(out_dir)
            tag = "  (dry-run)" if dry_run else ""
            print(f"  + {rel}{tag}")
            if not dry_run:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")
        created.append(hdir)
    return created


def _hint(pattern_name: str, out_dir: Path, agents: list[tuple[str, str]], strategy: str) -> str:
    specs = " \\\n      ".join(
        f"--agent {sub}:{out_dir}/{label}:{label}" for sub, label in agents
    )
    return (
        f"\n  harness3-multi --bench jb \\\n"
        f"      {specs} \\\n"
        f"      {strategy}"
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="harness3-multi-init", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument(
        "pattern",
        choices=list(PATTERNS) + ["custom"],
        metavar="PATTERN",
        help=f"one of: {', '.join(PATTERNS)} | custom",
    )
    p.add_argument("--out", default="./harnesses", metavar="DIR",
                   help="output directory (default: ./harnesses)")
    p.add_argument("--agents", nargs="+", metavar="SUBSTRATE",
                   help="for custom: list of substrates e.g. --agents cl cl cx")
    p.add_argument("--bench", default="jb", choices=("jb", "lab"), help="benchmark hint for command")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--list", action="store_true", help="list patterns and exit")
    args = p.parse_args(argv)

    if args.list:
        print("\nAvailable patterns:\n")
        for name, meta in PATTERNS.items():
            print(f"  {name:<14} {meta['description']}")
        print(f"  {'custom':<14} define your own agents with --agents cl cl cx …")
        print()
        return 0

    out_dir = Path(args.out).resolve()

    if args.pattern == "custom":
        if not args.agents:
            p.error("--pattern custom requires --agents substrate [substrate …]")
        agents = [(s, f"agent-{i:02d}-{s}") for i, s in enumerate(args.agents)]
        strategy = "--strategy parallel"
    else:
        meta = PATTERNS[args.pattern]
        agents = meta["agents"]
        strategy = meta["command_hint"]

    print(f"\nharness3-multi-init  pattern={args.pattern}")
    print(f"  output dir: {out_dir}")
    print()

    created = scaffold_multi(out_dir, agents, dry_run=args.dry_run)

    if args.dry_run:
        print("\n  Dry run — no files written.")
    else:
        print(f"\n  ✓ {len(created)} agent harness directories created.")
        print(f"\n  Run with:")
        print(_hint(args.pattern, out_dir, agents, strategy))
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
