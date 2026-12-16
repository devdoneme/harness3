<h3 align="center">
  Harness³ — Recursive Agent Harnessing for an Open World<br>
  <em>with Claude · Codex · OpenCode</em>
</h3>

<p align="center">
  <a href="https://arxiv.org/pdf/2610.14224"><img src="https://img.shields.io/badge/Paper-arXiv-EA4335?logo=arxiv&logoColor=white" alt="Paper"></a>
  <a href="docs/BENCHMARKS.md"><img src="https://img.shields.io/badge/Docs-Benchmark%20guides-FBBC04" alt="Benchmark guides"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache%202.0-34A853" alt="License"></a>
  <img src="https://img.shields.io/badge/Substrates-Claude%20%7C%20Codex%20%7C%20OpenCode-4285F4" alt="Substrates">
</p>

A **harness** is the system around a model that enables it to act as an agent:
prompts, tools, memory, skills, orchestration, and more. **Harnessing** is the
process of optimizing that system.

Harness³ is a fork of [Harness²](https://arxiv.org/abs/2610.14224) that extends
the original framework with **Claude Code CLI** as a third solver substrate,
alongside the existing OpenCode and Codex executors.

It connects two levels of recursion while keeping model weights fixed:

* **Task-level recursion** refines the execution harness for the current task
  through a contrastive **Propose–Probe–Compose** step.
* **Harnessing-level recursion** updates a persistent *improvement harness*
  with adopted harnesses and evidence-supported lessons from each task.

<p align="center">
  <img src="assets/harness2_pipeline.png" alt="Harness³ pipeline" width="100%">
</p>

## What's new in Harness³

| Feature | Harness² | Harness³ |
|---|---|---|
| OpenCode executor (`oc`) | ✅ | ✅ |
| Codex executor (`cx`) | ✅ | ✅ |
| **Claude Code executor (`cl`)** | ❌ | ✅ |
| Claude as improver/proposer | ✅ (partial) | ✅ |
| `claude_root` install mode | ❌ | ✅ |
| `CLAUDE.md` harness surface | ❌ | ✅ |
| `.claude/settings.json` hooks | ❌ | ✅ |

## Substrates

Harness³ supports three solver substrates. Each exposes a standard
`c1..c8` editable surface (always-on text, skills, subagents, scripts, hooks).

| Substrate | Flag | Always-on | Skills dir | Hooks file |
|---|---|---|---|---|
| **Claude Code** | `--substrate cl` | `CLAUDE.md` | `.claude/agents/` | `.claude/settings.json` |
| **Codex CLI** | `--substrate cx` | `AGENTS.md` | `.agents/skills/` | `.codex/hooks.json` |
| **OpenCode** | `--substrate oc` | `systemprompt.md` + `guardrails.md` | `skills/` | — |

## Contents

- [What's new in Harness³](#whats-new-in-harness³)
- [Substrates](#substrates)
- [Install](#install)
- [Configure models](#configure-models)
- [Run a benchmark](#run-a-benchmark)
- [Claude executor](#claude-executor)
- [Experiments](#experiments)
- [Results and resume](#results-and-resume)
- [Citation](#citation)
- [Contributing](#contributing)
- [License](#license)

## Install

Use **Python 3.12** and [uv](https://docs.astral.sh/uv/getting-started/installation/).
From the repository root:

```bash
uv venv --python 3.12 .venv
source .venv/bin/activate
uv pip install -e '.[render]'
harness3-demo --output runs/demo --k 2
```

The local demo runs both recursion modes with deterministic editors and real
Python executions. It requires no model credentials.

For model-backed benchmarks, install **Node.js 20+** and the
[benchmark dependencies](docs/SETUP.md#requirements). Then:

```bash
cp .env.example .env
# Edit .env — see Configure models below
```

## Configure models

### Claude executor (`cl`)

```bash
# Direct API (simplest)
ANTHROPIC_API_KEY=sk-ant-...
HARNESS2_CLAUDE_MODEL=claude-sonnet-4-5

# Or Vertex AI
HARNESS2_CLAUDE_USE_VERTEX=1
GOOGLE_CLOUD_PROJECT=your-project-id
HARNESS2_CLAUDE_MODEL=claude-sonnet-4-5
```

Claude Code CLI must be installed and authenticated:

```bash
npm install -g @anthropic-ai/claude-code
claude login          # or set ANTHROPIC_API_KEY
```

### Codex executor (`cx`)

```bash
HARNESS2_CODEX_BASE_URL=https://api.openai.com/v1
HARNESS2_CODEX_API_KEY=sk-...
HARNESS2_CODEX_MODEL=codex-mini-latest
```

See [docs/SETUP.md#codex-executor](docs/SETUP.md#codex-executor) for the
`harness3-bridge` local proxy workflow.

### OpenCode executor (`oc`) — default

```bash
GOOGLE_CLOUD_PROJECT=your-project-id
HARNESS2_SOLVER_MODEL=google-vertex/gemini-2.0-flash
HARNESS2_JUDGE_MODEL=gemini-2.0-flash
```

### Improver / proposer

The improver can run on either channel:

```bash
# Claude CLI (recommended for Claude-based setups)
HARNESS2_IMPROVER_MODEL=claude-sonnet-4-5   # used with --channel claude_cli

# OpenCode (default)
HARNESS2_IMPROVER_MODEL=anthropic/claude-sonnet-4-5
```

## Run a benchmark

Install, check, run, judge, report — same pattern for all benchmarks:

```bash
harness3-setup lab
harness3-check --bench lab
harness3 --bench lab --k 1 --mode parallel \
  --only-domains antitrust-competition --max-tasks 1
harness3-judge --bench lab --k 1 --mode parallel
harness3-report --bench lab --k 1 --mode parallel
```

| Benchmark | Tasks | Install |
|---|---|---|
| JobBench | Professional work | `harness3-setup jb` |
| LAB | Legal work | `harness3-setup lab` |
| WorkBuddy-Bench | Office, web, code | `harness3-setup wb` |

Add `--dry-run` to preview task selection without model calls.

## Claude executor

Pass `--substrate cl` to any run command to use Claude Code as the solver:

```bash
harness3 --bench jb --k 1 --mode parallel --substrate cl
harness3-judge --bench jb --k 1 --mode parallel --substrate cl
harness3-report --bench jb --k 1 --mode parallel --substrate cl
```

The Claude harness surface uses:

- **`CLAUDE.md`** — always-on instructions injected at session start
- **`.claude/agents/<name>/SKILL.md`** — skills loaded on demand
- **`sub_agents/<name>/AGENT.md`** — sub-agents spawned via the Task tool
- **`scripts/<name>.py`** — deterministic helpers
- **`.claude/settings.json`** — lifecycle hooks (PreToolUse, PostToolUse, …)

The solver runs `claude --dangerously-skip-permissions -p <prompt>
--output-format stream-json --verbose` and captures a JSONL trajectory.

## Experiments

Scale task-level recursion with `--k` and `--mode`:

| Option | Behavior |
|---|---|
| `--k 1` | One Propose–Probe–Compose step |
| `--k K --mode parallel` | Probe K general + K domain candidates, produce K compositions |
| `--k K --mode sequential` | Refine through K successive steps |
| `--substrate cl` | Claude Code executor |
| `--substrate cx` | Codex executor |
| `--substrate oc` | OpenCode executor (default) |

See [docs/EXPERIMENTS.md](docs/EXPERIMENTS.md) for task selection, concurrency,
reproducibility, and baseline comparisons.

## Results and resume

Results are saved under `runs/`, organized by benchmark and subset.
Repeat the same command to resume an interrupted run. Use a new
`HARNESS2_RUNS_DIR` when changing models or task selection.

## Citation

```bibtex
@article{xu2026harness2,
  title   = {Harness$^2$: Recursive Agent Harnessing for an Open World},
  author  = {Xu, Ruiyao and Chen, Yanfei and CuiZhu, Zhongying and Dalvi Mishra, Bhavana and Ming, Yifei and Yu, Han and Han, Rujun and Lee, Chen-Yu and Pfister, Tomas},
  journal = {arXiv preprint arXiv:2610.14224},
  year    = {2026},
  url     = {https://arxiv.org/abs/2610.14224}
}
```

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

Licensed under [Apache 2.0](LICENSE). Third-party code under
[`third_party/`](third_party/README.md), benchmarks, and datasets retain their
upstream licenses.
