# 🤖 Autonomous Bug Fixer Agent

An autonomous agent that reads failing pytest output, diagnoses root causes,
generates code patches, verifies fixes, and retries until all tests pass —
with no human intervention required.

---

## Quick Start

```bash
# 1. Clone the repo
git clone <your-repo-url>
cd bug-fixer-agent

# 2. Set your Anthropic API key
export ANTHROPIC_API_KEY=sk-ant-your-key-here

# 3. Install dependencies
pip install -r requirements.txt

# 4. Run the agent  ← single command
python main.py
```

The agent will:
1. Run the pytest suite → find failing tests
2. Cluster failures into distinct bugs
3. Perform deep root-cause analysis per bug
4. Generate and apply patches (easy → medium → hard)
5. Run targeted tests + full regression after every patch
6. Revert and retry with a different strategy on failure
7. Write a full Markdown report + JSONL trace to `logs/`

---

## Repository Structure

```
bug-fixer-agent/
├── main.py                         ← single entry point
├── requirements.txt
├── pytest.ini
│
├── agent/
│   ├── config.py                   ← constants, dataclasses, model names
│   ├── llm_client.py               ← Anthropic API wrapper + cost tracking
│   ├── logger.py                   ← coloured terminal + JSONL trace + Markdown report
│   ├── coordinator.py              ← orchestration loop (the "brain")
│   ├── diagnosis_agent.py          ← clusters failures → root-cause analysis
│   ├── patch_agent.py              ← generates patches with confidence scores
│   └── verification_agent.py       ← apply → test → accept or revert
│
├── tools/
│   ├── test_runner.py              ← subprocess pytest + output parser
│   └── code_reader.py              ← file I/O, patch apply, backup, diff
│
├── target_app/                     ← the buggy FastAPI app (agent's target)
│   ├── main.py                     ← 6 planted bugs
│   └── tests/
│       ├── conftest.py             ← isolated per-test SQLite DB fixture
│       └── test_bookstore.py       ← 24 tests, ~8 currently failing
│
└── logs/                           ← created at runtime
    ├── run_<id>.jsonl              ← full machine-readable event trace
    ├── run_<id>_summary.md         ← human-readable Markdown report
    ├── backups/                    ← file snapshots before every patch
    └── SAMPLE_RUN_LOG.md           ← example of a successful run
```

---

## Multi-Agent Architecture

```
Coordinator
├── DiagnosisAgent
│     haiku  → cluster related failures into bug groups
│     sonnet → deep root-cause analysis per bug
│
├── PatchAgent
│     haiku  → patch easy bugs (attempt 1–2)
│     sonnet → patch medium/hard bugs (all attempts)
│     Rotates strategy hint on each retry:
│       attempt 1 — direct minimal fix
│       attempt 2 — boundary / edge-case focus
│       attempt 3 — security / resource safety focus
│       attempt 4 — re-derive from test assertions
│
└── VerificationAgent
      haiku  → safety review before applying
      pytest → ground truth (targeted + full regression)
      Backup → apply → targeted tests → regression → accept/revert
```

---

## The 6 Planted Bugs

The agent discovers these from test output — it has **no hardcoded knowledge**:

| # | Type | Difficulty | Location |
|---|------|-----------|---------|
| 1 | Off-by-one | Easy | `top_books()` loop: `range(len(rows)-1)` |
| 2 | Missing validation | Easy | `UserCreate` model: no `min_length` |
| 3 | Async misuse | Medium | `stats_summary()`: unawaited future |
| 4 | Data transform | Medium | `_row_to_book()`: hardcoded `""` for category |
| 5 | SQL injection | Hard | `get_current_user()`: f-string in query |
| 6 | Resource leak | Hard | `get_db()`: connection never closed |

---

## CLI Options

```
python main.py [--repo PATH] [--dry-run]

  --repo PATH   path to repo to fix (default: ./target_app)
  --dry-run     diagnose only, do not apply patches
```

---

## Output

After a run you will find in `logs/`:

| File | Contents |
|------|---------|
| `run_<id>.jsonl` | Every agent event as JSON-newline (machine-readable) |
| `run_<id>_summary.md` | Bug table, diffs, token usage, cost |
| `backups/*.bak` | Timestamped snapshots of files before patching |

Token cost is printed at the end of every run. A full 6-bug run
typically costs **$0.10 – $0.50**, well within the $5 budget.

---

## LLM Choice — Why Anthropic Claude?

| Reason | Detail |
|--------|--------|
| SWE-bench | Sonnet leads real-world software engineering benchmarks |
| 200k context | Entire codebase + tracebacks fit in one call — no RAG needed |
| Reliable JSON | Follows JSON-only instructions consistently; fewer parse errors |
| Two-tier cost | Haiku handles cheap tasks; Sonnet handles complex reasoning |

---

## Extending to Another Codebase

```bash
python main.py --repo /path/to/any/python/project
```

The agent finds tests automatically via pytest discovery and requires
no hardcoded knowledge of the target repo.
