"""harness3-init: scaffold a Claude harness surface for a new or existing project."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from textwrap import dedent

# ---------------------------------------------------------------------------
# Role catalogue
# ---------------------------------------------------------------------------

ROLES: dict[str, dict] = {
    "coding": {
        "label": "Software Development",
        "description": "Full-stack / backend / frontend engineering",
        "skills": ["write_tests", "code_review", "refactor", "debug"],
        "claude_md": dedent("""\
            # {project_name} — Software Development

            ## Stack
            {stack_hint}

            ## Coding conventions
            - Follow existing naming conventions in the codebase
            - Write tests for every new function (aim for ≥ 80 % coverage)
            - Prefer small, focused commits; one concern per PR
            - Run the test suite before marking a task done

            ## Workflow
            1. Read the task description and affected files first
            2. Write failing tests (TDD when possible)
            3. Implement the change
            4. Run tests: `{test_cmd}`
            5. Write deliverables to `output/`

            ## Off-limits
            - Do not modify lock files unless the task explicitly asks for a dependency change
            - Do not commit secrets or `.env` files
        """),
        "agents": {
            "write_tests.md": dedent("""\
                ---
                name: write_tests
                description: Write unit/integration tests for a given source file
                ---
                1. Read the source file carefully
                2. Identify edge cases and happy paths
                3. Write tests using the project's test framework
                4. Run the tests and fix until green
            """),
            "code_review.md": dedent("""\
                ---
                name: code_review
                description: Review a code diff for correctness, style, and security
                ---
                Check for:
                - Logic errors and off-by-one bugs
                - Security issues (injection, unvalidated input, hardcoded secrets)
                - Missing error handling
                - Naming and readability
                Output a markdown list of findings, severity: critical / warning / nit
            """),
            "debug.md": dedent("""\
                ---
                name: debug
                description: Diagnose and fix a failing test or runtime error
                ---
                1. Read the error message and stack trace
                2. Identify the root cause (do not guess — read the code)
                3. Apply the minimal fix
                4. Confirm the test passes after the fix
            """),
        },
    },

    "sales": {
        "label": "Sales",
        "description": "Lead management, proposals, pipeline reporting",
        "skills": ["write_proposal", "prospect_research", "pipeline_report", "follow_up_email"],
        "claude_md": dedent("""\
            # {project_name} — Sales Workspace

            ## Context
            {stack_hint}

            ## Tone & style
            - Professional but warm; avoid jargon
            - Personalise every proposal with the prospect's pain points
            - Keep emails under 150 words unless a long-form proposal is requested

            ## Workflow
            1. Read the prospect brief or CRM note in `task/`
            2. Research the prospect's industry and challenges
            3. Draft the deliverable (proposal / email / report) in `output/`

            ## Output format
            - Proposals: Markdown → converted to PDF by scripts/to_pdf.sh if available
            - Reports: CSV + summary Markdown
            - Emails: plain text, subject line on the first line
        """),
        "agents": {
            "write_proposal.md": dedent("""\
                ---
                name: write_proposal
                description: Write a sales proposal tailored to a specific prospect
                ---
                Structure:
                1. Executive summary (2–3 sentences)
                2. Understanding of the problem
                3. Proposed solution with key benefits
                4. Pricing / engagement model
                5. Next steps and CTA
                Tone: confident, concise, prospect-centric.
            """),
            "prospect_research.md": dedent("""\
                ---
                name: prospect_research
                description: Research a prospect company and summarise key facts for outreach
                ---
                Output sections:
                - Company overview (industry, size, revenue if public)
                - Recent news / triggers (funding, product launch, leadership change)
                - Pain points likely relevant to our product
                - Recommended angle for first contact
            """),
            "follow_up_email.md": dedent("""\
                ---
                name: follow_up_email
                description: Write a concise follow-up email after a sales meeting
                ---
                Include:
                - Reference to what was discussed
                - One clear next step with a date
                - No more than 3 short paragraphs
            """),
        },
    },

    "marketing": {
        "label": "Marketing",
        "description": "Content, campaigns, SEO, social media",
        "skills": ["write_content", "seo_audit", "campaign_brief", "social_post"],
        "claude_md": dedent("""\
            # {project_name} — Marketing Workspace

            ## Brand voice
            {stack_hint}

            ## Content rules
            - Lead with the audience benefit, not the product feature
            - Use active voice; avoid passive constructions
            - Every piece needs a clear CTA
            - SEO: target keyword in H1, first paragraph, and meta description

            ## Workflow
            1. Read the brief in `task/`
            2. Research audience and competitors if needed
            3. Draft in `output/` with filename matching the asset type

            ## Asset types
            - Blog post: `output/blog_post.md`
            - Social captions: `output/social_captions.md` (one per platform)
            - Campaign brief: `output/campaign_brief.md`
            - Ad copy: `output/ad_copy.md`
        """),
        "agents": {
            "write_content.md": dedent("""\
                ---
                name: write_content
                description: Write a blog post, landing page copy, or article
                ---
                1. Confirm target keyword and audience from the brief
                2. Write an outline first (H2/H3 structure)
                3. Expand each section; aim for scannable, ~300 words per section
                4. Add a compelling intro hook and a CTA at the end
            """),
            "social_post.md": dedent("""\
                ---
                name: social_post
                description: Write social media captions for LinkedIn, X (Twitter), and Facebook
                ---
                For each platform output:
                - LinkedIn: professional tone, 150–300 chars, include 3 hashtags
                - X: punchy, ≤ 280 chars, 1–2 hashtags
                - Facebook: conversational, can be longer, include an open question
            """),
            "seo_audit.md": dedent("""\
                ---
                name: seo_audit
                description: Audit a page or article for on-page SEO
                ---
                Check:
                - Target keyword present in title, H1, first 100 words
                - Meta description ≤ 160 chars with keyword
                - Internal links ≥ 2
                - Image alt text filled in
                - No keyword stuffing (density < 3%)
                Output a checklist with PASS / FAIL / SUGGESTION per item.
            """),
        },
    },

    "trading": {
        "label": "Trading / Quant Finance",
        "description": "Strategy research, backtesting, risk reports",
        "skills": ["backtest_strategy", "risk_report", "market_research", "data_pipeline"],
        "claude_md": dedent("""\
            # {project_name} — Trading & Quant Workspace

            ## Context
            {stack_hint}

            ## Rules
            - Never hard-code API keys; read from environment variables
            - All monetary values in the base currency defined in `config.py`
            - Backtest results must include: total return, Sharpe ratio, max drawdown, win rate
            - Every strategy must have a stop-loss rule

            ## Workflow
            1. Read the strategy spec or data task in `task/`
            2. Implement in Python (pandas / numpy / vectorbt / backtrader)
            3. Write results to `output/` as CSV + summary Markdown
            4. Run `python scripts/validate_output.py` before finishing

            ## Output format
            - Strategy code: `output/strategy.py`
            - Backtest results: `output/backtest_results.csv`
            - Summary report: `output/report.md`
        """),
        "agents": {
            "backtest_strategy.md": dedent("""\
                ---
                name: backtest_strategy
                description: Implement and backtest a trading strategy from a spec
                ---
                1. Parse the strategy rules from the spec
                2. Load OHLCV data from the data source configured in task/
                3. Implement entry/exit logic with vectorised operations
                4. Calculate: total return, annualised Sharpe, max drawdown, win rate
                5. Output equity curve CSV and summary to output/
            """),
            "risk_report.md": dedent("""\
                ---
                name: risk_report
                description: Generate a risk report for a portfolio or position
                ---
                Include:
                - VaR (95%, 99%) — historical and parametric
                - Expected Shortfall (CVaR)
                - Concentration risk (top 5 positions as % of portfolio)
                - Correlation matrix heatmap (save as output/corr_matrix.png)
            """),
            "data_pipeline.md": dedent("""\
                ---
                name: data_pipeline
                description: Build or fix a market data ingestion pipeline
                ---
                1. Identify the data source and schema
                2. Write ingestion script with error handling and retry logic
                3. Validate output: no nulls in OHLCV columns, timestamps monotonic
                4. Log ingestion stats (rows fetched, errors, duration)
            """),
        },
    },

    "ceo": {
        "label": "CEO",
        "description": "Executive decisions, board reports, strategy docs",
        "skills": ["board_report", "strategy_brief", "decision_memo", "stakeholder_update"],
        "claude_md": dedent("""\
            # {project_name} — CEO Executive Workspace

            ## Context
            {stack_hint}

            ## Communication style
            - Concise and data-driven; lead with the conclusion
            - Use the Pyramid Principle: answer first, then supporting evidence
            - Distinguish clearly between facts, analysis, and recommendations
            - Board materials: executive-level, no implementation detail

            ## Workflow
            1. Read the brief or data files in `task/`
            2. Synthesise key insights (do not bury the lead)
            3. Write output to `output/` in the specified format

            ## Output types
            - Board report: `output/board_report.md`
            - Decision memo: `output/decision_memo.md`
            - Strategy brief: `output/strategy_brief.md`
            - Stakeholder update: `output/stakeholder_update.md`
        """),
        "agents": {
            "board_report.md": dedent("""\
                ---
                name: board_report
                description: Write a board-level business report from raw data or briefing notes
                ---
                Structure:
                1. Executive Summary (3–5 bullet points)
                2. Performance vs. targets (table: metric / actual / target / variance)
                3. Key risks and mitigations
                4. Strategic priorities for next period
                5. Decisions required from the board
                Tone: direct, confident, no jargon.
            """),
            "decision_memo.md": dedent("""\
                ---
                name: decision_memo
                description: Write a one-page decision memo for an executive choice
                ---
                Structure:
                1. Decision required (one sentence)
                2. Context and background (3–5 sentences)
                3. Options considered (table: option / pros / cons / cost)
                4. Recommendation with rationale
                5. Risks if the recommendation is not followed
            """),
            "stakeholder_update.md": dedent("""\
                ---
                name: stakeholder_update
                description: Write a progress update email for investors or partners
                ---
                - 3–4 short paragraphs
                - Paragraph 1: headline achievement this period
                - Paragraph 2: challenges and how they were addressed
                - Paragraph 3: priorities for next period
                - Closing: next scheduled update date
            """),
        },
    },

    "cto": {
        "label": "CTO",
        "description": "Tech strategy, architecture decisions, engineering reports",
        "skills": ["adr", "tech_radar", "incident_report", "eng_report"],
        "claude_md": dedent("""\
            # {project_name} — CTO Technical Leadership Workspace

            ## Context
            {stack_hint}

            ## Principles
            - Architecture decisions must address: scalability, security, cost, operability
            - Every ADR must document the decision, context, options considered, and consequences
            - Incident reports follow blameless post-mortem format
            - Prefer reversible decisions; flag irreversible ones explicitly

            ## Workflow
            1. Read the technical brief or incident data in `task/`
            2. Analyse trade-offs before recommending
            3. Write output to `output/`

            ## Output types
            - ADR: `output/adr_<NNN>_<slug>.md`
            - Tech radar update: `output/tech_radar.md`
            - Incident post-mortem: `output/postmortem_<date>.md`
            - Engineering report: `output/eng_report.md`
        """),
        "agents": {
            "adr.md": dedent("""\
                ---
                name: adr
                description: Write an Architecture Decision Record (ADR)
                ---
                Template:
                ## Status: Proposed / Accepted / Deprecated / Superseded

                ## Context
                What is the issue we're seeing that is motivating this decision?

                ## Decision
                What is the change we're proposing or have agreed to implement?

                ## Options considered
                | Option | Pros | Cons |
                |--------|------|------|

                ## Consequences
                What becomes easier or harder as a result of this decision?
            """),
            "incident_report.md": dedent("""\
                ---
                name: incident_report
                description: Write a blameless post-mortem for a production incident
                ---
                Sections:
                1. Incident summary (severity, duration, customer impact)
                2. Timeline (UTC timestamps, what happened, who detected it)
                3. Root cause analysis (5-whys or fishbone)
                4. What went well
                5. Action items (owner, due date, priority)
                Tone: blameless — focus on systems, not individuals.
            """),
            "tech_radar.md": dedent("""\
                ---
                name: tech_radar
                description: Produce or update a technology radar entry
                ---
                Quadrants: Techniques / Tools / Platforms / Languages & Frameworks
                Rings: Adopt / Trial / Assess / Hold
                For each entry include:
                - Ring recommendation with justification
                - Current usage in the org
                - Risk level and reversibility
            """),
        },
    },

    "pm": {
        "label": "Project Manager",
        "description": "Project planning, sprint reports, stakeholder comms",
        "skills": ["sprint_report", "risk_register", "project_plan", "meeting_notes"],
        "claude_md": dedent("""\
            # {project_name} — Project Management Workspace

            ## Context
            {stack_hint}

            ## PM conventions
            - Every task has: owner, due date, status (todo/in-progress/done/blocked)
            - Risks have: probability (H/M/L), impact (H/M/L), mitigation, owner
            - Sprint reports compare planned vs. actual velocity
            - Meeting notes include decisions and action items with owners

            ## Workflow
            1. Read the project data or meeting notes in `task/`
            2. Process and structure the information
            3. Write output to `output/`

            ## Output types
            - Sprint report: `output/sprint_report.md`
            - Risk register: `output/risk_register.csv`
            - Project plan: `output/project_plan.md`
            - Meeting notes: `output/meeting_notes.md`
        """),
        "agents": {
            "sprint_report.md": dedent("""\
                ---
                name: sprint_report
                description: Generate a sprint report from task completion data
                ---
                Include:
                - Sprint goal and whether it was achieved
                - Planned vs. completed story points (table)
                - Carry-over items and reason
                - Blockers encountered and resolutions
                - Velocity trend (last 3 sprints if data available)
            """),
            "risk_register.md": dedent("""\
                ---
                name: risk_register
                description: Create or update a project risk register
                ---
                Output CSV with columns:
                ID, Risk Description, Probability (H/M/L), Impact (H/M/L),
                Risk Score (HH=9/HM=6/MM=4/HL=3/ML=2/LL=1),
                Mitigation Strategy, Owner, Status, Last Updated
            """),
        },
    },

    "data": {
        "label": "Data Analyst / Data Scientist",
        "description": "Data analysis, ML models, dashboards, reports",
        "skills": ["eda", "ml_model", "data_quality", "dashboard_spec"],
        "claude_md": dedent("""\
            # {project_name} — Data & Analytics Workspace

            ## Stack
            {stack_hint}

            ## Analysis conventions
            - Start every analysis with a data quality check
            - Document assumptions and data transformations
            - Use reproducible code (seed random states, pin library versions)
            - Visualisations: always label axes, include units, add a title

            ## Workflow
            1. Read the analysis brief and data files in `task/`
            2. Run EDA before modelling
            3. Write code and output to `output/`

            ## Output types
            - Analysis notebook/script: `output/analysis.py`
            - Figures: `output/figures/`
            - Report: `output/report.md`
            - Model: `output/model.pkl` + `output/model_card.md`
        """),
        "agents": {
            "eda.md": dedent("""\
                ---
                name: eda
                description: Run exploratory data analysis on a dataset
                ---
                Steps:
                1. Shape, dtypes, missing values, duplicates
                2. Descriptive statistics for numeric columns
                3. Value counts for categorical columns (top 10)
                4. Correlation matrix (numeric)
                5. Flag anomalies: outliers (IQR method), impossible values
                6. Write summary to output/eda_report.md and figures to output/figures/
            """),
            "ml_model.md": dedent("""\
                ---
                name: ml_model
                description: Train and evaluate a machine learning model from a spec
                ---
                1. Load and validate the training data
                2. Feature engineering as specified
                3. Train with cross-validation (k=5 default)
                4. Evaluate: accuracy/F1 for classification; RMSE/MAE for regression
                5. Save model and write model card (features, metrics, limitations)
            """),
            "data_quality.md": dedent("""\
                ---
                name: data_quality
                description: Run a data quality audit on a table or CSV
                ---
                Report:
                - Row count, column count
                - Null % per column
                - Duplicate rows
                - Type mismatches (e.g. numeric stored as string)
                - Business rule violations (as specified in task/)
                Output: output/dq_report.md + output/dq_issues.csv
            """),
        },
    },

    "hr": {
        "label": "Human Resources",
        "description": "Job descriptions, interview kits, onboarding, performance reviews",
        "skills": ["job_description", "interview_kit", "onboarding_plan", "perf_review"],
        "claude_md": dedent("""\
            # {project_name} — HR Workspace

            ## Context
            {stack_hint}

            ## HR writing principles
            - Inclusive language: avoid gendered pronouns in JDs, use "they/them"
            - Be specific about responsibilities and requirements; avoid vague adjectives
            - Performance reviews: behaviour-based evidence, not personality judgements
            - Compensation: always express as a range, never a single number in JDs

            ## Workflow
            1. Read the HR brief or data in `task/`
            2. Draft the deliverable following the template for the asset type
            3. Write to `output/`

            ## Output types
            - Job description: `output/jd_<role>.md`
            - Interview kit: `output/interview_kit_<role>.md`
            - Onboarding plan: `output/onboarding_plan.md`
            - Performance review template: `output/perf_review_template.md`
        """),
        "agents": {
            "job_description.md": dedent("""\
                ---
                name: job_description
                description: Write a job description for a given role
                ---
                Structure:
                1. Role title and team
                2. About the role (3–4 sentences)
                3. What you'll do (5–7 bullet points, action verbs)
                4. What we're looking for (required vs. nice-to-have, clearly separated)
                5. What we offer (benefits, salary range, work model)
                Use inclusive language throughout.
            """),
            "interview_kit.md": dedent("""\
                ---
                name: interview_kit
                description: Create a structured interview kit for a role
                ---
                Include per competency:
                - Competency name and definition
                - 2 behavioural questions (STAR format)
                - Follow-up probes
                - Scoring rubric (1–4 scale with descriptors)
                Competencies: derive from the job description in task/
            """),
        },
    },

    "finance": {
        "label": "Finance / Accounting",
        "description": "Financial models, budget reports, variance analysis",
        "skills": ["budget_report", "variance_analysis", "forecast", "financial_model"],
        "claude_md": dedent("""\
            # {project_name} — Finance Workspace

            ## Context
            {stack_hint}

            ## Finance conventions
            - All amounts in {currency} unless stated otherwise
            - Variances: positive = favourable, negative = unfavourable (for revenue);
              reverse for cost lines
            - Use GAAP/IFRS rounding rules: round to 2 decimal places
            - Every model must include a Assumptions tab / section

            ## Workflow
            1. Read the financial data or brief in `task/`
            2. Validate inputs before modelling
            3. Write outputs to `output/`

            ## Output types
            - Budget report: `output/budget_report.md` + `output/budget_report.csv`
            - Variance analysis: `output/variance_analysis.md`
            - Forecast: `output/forecast.csv` + `output/forecast_summary.md`
        """),
        "agents": {
            "variance_analysis.md": dedent("""\
                ---
                name: variance_analysis
                description: Perform budget vs. actual variance analysis
                ---
                1. Load budget and actuals from task/ CSV files
                2. Calculate absolute and percentage variance per line item
                3. Flag variances > 10% or > threshold specified in task/
                4. Write a commentary for each flagged line (likely cause)
                5. Output summary table + detailed CSV
            """),
            "forecast.md": dedent("""\
                ---
                name: forecast
                description: Build a rolling financial forecast
                ---
                1. Load historical actuals (minimum 12 months)
                2. Apply trend + seasonality decomposition
                3. Incorporate any management adjustments from task/
                4. Output: monthly forecast for next 12 months + 3 scenarios (base/bull/bear)
            """),
        },
    },
}

ALIASES = {
    "dev": "coding",
    "developer": "coding",
    "eng": "coding",
    "engineering": "coding",
    "quant": "trading",
    "finance-ceo": "ceo",
    "executive": "ceo",
    "tech-lead": "cto",
    "analyst": "data",
    "ds": "data",
    "ml": "data",
}

# ---------------------------------------------------------------------------
# Stack auto-detection
# ---------------------------------------------------------------------------

_STACK_SIGNALS = [
    ("package.json", "Node.js / JavaScript"),
    ("tsconfig.json", "TypeScript"),
    ("requirements.txt", "Python"),
    ("Pipfile", "Python (Pipenv)"),
    ("pyproject.toml", "Python (pyproject)"),
    ("Gemfile", "Ruby on Rails"),
    ("go.mod", "Go"),
    ("Cargo.toml", "Rust"),
    ("pom.xml", "Java / Maven"),
    ("build.gradle", "Java / Gradle"),
    ("composer.json", "PHP"),
]

_TEST_CMDS = {
    "package.json": "npm test",
    "requirements.txt": "pytest",
    "pyproject.toml": "pytest",
    "Gemfile": "bundle exec rspec",
    "go.mod": "go test ./...",
    "Cargo.toml": "cargo test",
    "pom.xml": "mvn test",
}


def detect_stack(project_dir: Path) -> tuple[str, str]:
    """Return (stack_description, test_command)."""
    found = []
    test_cmd = "run your test suite"
    for filename, label in _STACK_SIGNALS:
        if (project_dir / filename).exists():
            found.append(label)
            if filename in _TEST_CMDS and test_cmd == "run your test suite":
                test_cmd = _TEST_CMDS[filename]
    stack = ", ".join(found) if found else "(add your stack here)"
    return stack, test_cmd


# ---------------------------------------------------------------------------
# Scaffold helpers
# ---------------------------------------------------------------------------

_SETTINGS_JSON = {
    "permissions": {
        "allow": [
            "Bash(python3:*)",
            "Bash(ls:*)",
            "Bash(cat:*)",
            "Bash(find:*)",
            "Bash(grep:*)",
        ]
    },
    "hooks": {
        "PostToolUse": [
            {
                "matcher": "Write",
                "hooks": [{"type": "command", "command": "echo '[harness] file written'"}],
            }
        ]
    },
}


def scaffold(project_dir: Path, role_key: str, project_name: str, *, dry_run: bool) -> None:
    role = ROLES[role_key]
    stack, test_cmd = detect_stack(project_dir)

    claude_md_body = role["claude_md"].format(
        project_name=project_name,
        stack_hint=stack,
        test_cmd=test_cmd,
        currency="USD",
    )

    files: dict[Path, str] = {
        project_dir / "CLAUDE.md": claude_md_body,
        project_dir / ".claude" / "settings.json": json.dumps(_SETTINGS_JSON, indent=2) + "\n",
    }
    for agent_name, agent_body in role["agents"].items():
        files[project_dir / ".claude" / "agents" / agent_name] = agent_body
    (project_dir / "scripts").mkdir(parents=True, exist_ok=True) if not dry_run else None

    _width = 60
    print(f"\n  harness3-init — {role['label']}")
    print("  " + "─" * _width)

    for path, content in files.items():
        rel = path.relative_to(project_dir)
        status = "  (dry-run)" if dry_run else ""
        if path.exists() and not dry_run:
            print(f"  ~ skipped (exists) : {rel}{status}")
            continue
        print(f"  + {rel}{status}")
        if not dry_run:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")

    print("  " + "─" * _width)
    if dry_run:
        print("  Dry run — no files written.\n")
    else:
        print(f"  ✓ Harness surface ready in: {project_dir}")
        print(f"  → Edit CLAUDE.md to describe your project context.")
        print(f"  → Skills in .claude/agents/ — add or edit as needed.\n")
        print(f"  Try it:")
        print(f"    harness3-check --bench jb --substrate cl\n")


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main(argv=None):
    role_choices = sorted(ROLES) + sorted(ALIASES)
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=_role_list(),
    )
    p.add_argument(
        "role",
        choices=role_choices,
        metavar="ROLE",
        help=f"project role / domain: {', '.join(sorted(ROLES))}",
    )
    p.add_argument(
        "--project-dir",
        default=".",
        metavar="DIR",
        help="directory to scaffold into (default: current directory)",
    )
    p.add_argument(
        "--name",
        default=None,
        metavar="NAME",
        help="project name used in CLAUDE.md (default: directory name)",
    )
    p.add_argument("--dry-run", action="store_true", help="show what would be created, no writes")
    p.add_argument("--list", action="store_true", help="list available roles and exit")
    args = p.parse_args(argv)

    if args.list:
        print(_role_list())
        return 0

    role_key = ALIASES.get(args.role, args.role)
    project_dir = Path(args.project_dir).resolve()
    project_name = args.name or project_dir.name

    if not project_dir.exists():
        project_dir.mkdir(parents=True)

    scaffold(project_dir, role_key, project_name, dry_run=args.dry_run)
    return 0


def _role_list() -> str:
    lines = ["\nAvailable roles:\n"]
    for key, meta in sorted(ROLES.items()):
        lines.append(f"  {key:<12} {meta['label']:<28} {meta['description']}")
    aliases_by_target: dict[str, list[str]] = {}
    for alias, target in sorted(ALIASES.items()):
        aliases_by_target.setdefault(target, []).append(alias)
    lines.append("\nAliases:")
    for target, aliases in sorted(aliases_by_target.items()):
        lines.append(f"  {', '.join(aliases)} → {target}")
    return "\n".join(lines)
