# DESIGN.md — Autonomous Bug Fixer Agent

## Architecture Overview

The system follows a **multi-agent coordinator pattern**.  Three specialised
agents each own one concern; a central coordinator owns the loop, state, and
retry logic.  All agents are pure Python classes — no third-party agentic
framework is used, which keeps the code readable and debuggable.

```
┌─────────────────────────────────────────────────────────────────┐
│                         COORDINATOR                             │
│   Owns: AgentState, loop control, prioritisation, retries       │
└────────────────┬───────────────┬──────────────────┬─────────────┘
                 │               │                  │
        ┌────────▼──────┐ ┌──────▼──────┐  ┌───────▼──────────┐
        │  DIAGNOSIS    │ │   PATCH     │  │  VERIFICATION    │
        │  AGENT        │ │   AGENT     │  │  AGENT           │
        │               │ │             │  │                  │
        │ • Cluster     │ │ • Generate  │  │ • Safety review  │
        │   failures    │ │   patches   │  │ • Backup file    │
        │ • Root-cause  │ │ • Confidence│  │ • Apply patch    │
        │   analysis    │ │   scoring   │  │ • Targeted tests │
        │ • Difficulty  │ │ • Strategy  │  │ • Regression     │
        │   rating      │ │   rotation  │  │   suite          │
        └───────────────┘ └─────────────┘  │ • Accept/revert  │
                                            └──────────────────┘

Supporting (non-LLM) tools
  tools/test_runner.py  — subprocess pytest + structured output parser
  tools/code_reader.py  — file I/O, verbatim patch, backup, unified diff
  agent/llm_client.py   — Anthropic wrapper, model routing, cost tracking
  agent/logger.py       — coloured terminal + JSONL trace + Markdown report
```

---

## Agent Loop and Control Flow

```
main.py → Coordinator.run()
  │
  ├─ PHASE 1  Run full suite
  │             All pass? → done.
  │
  ├─ PHASE 2  DiagnosisAgent
  │             group_failures()    haiku  → cluster related failures
  │             deep_analyse()      sonnet → root cause per bug
  │
  ├─ PHASE 3  Prioritised loop  (easy → medium → hard)
  │   while pending_bugs and iterations < MAX_GLOBAL_LOOPS:
  │     bug = next pending
  │     │
  │     ├─ PatchAgent.generate_patch(bug, attempt)
  │     │     model = haiku if easy+attempt<2 else sonnet
  │     │     strategy = STRATEGIES[attempt]   # rotates each retry
  │     │     → PatchProposal(confidence, diff, …)
  │     │
  │     └─ VerificationAgent.verify_and_apply(bug, proposal)
  │           confidence < 0.55?  → SKIPPED
  │           LLM safety check?   → SKIPPED if unsafe
  │           backup file
  │           apply patch
  │           run targeted tests  → REVERT on failure
  │           run full regression → REVERT on new failures
  │           → SUCCESS / REVERTED / FAILED
  │
  │     on SUCCESS → refresh remaining failures, check if all done
  │     on REVERTED/FAILED → retry with next strategy (up to 4×)
  │
  └─ PHASE 4  Write report, print cost
```

---

## Tool / Function Design

**`tools/test_runner.py`**
Runs `python -m pytest -v --tb=long` as a subprocess; never imports the app
directly, so it works on any codebase.  Output is parsed with regex into
`TestFailure` dataclasses (test name, error type, message, full traceback).
Supports running a targeted subset of tests by node ID for fast verification.

**`tools/code_reader.py`**
`apply_patch()` replaces the first occurrence of `original_code` verbatim —
no AST manipulation, fully deterministic.  `backup_file()` writes a
timestamped `.bak` copy to `logs/backups/` before every apply.
`restore_file()` is called immediately on any failure.
`generate_diff()` uses `difflib.unified_diff` for clean, git-style output.

**`agent/llm_client.py`**
Thin wrapper around `anthropic.Anthropic`.  `call_json()` strips any
accidental markdown fences before `json.loads()`.  Every call records
`input_tokens`, `output_tokens`, and `estimated_cost_usd` against
`AgentState.token_usage` using the published per-model pricing table.

---

## Retry and Recovery Strategy

Each bug gets up to `MAX_FIX_ATTEMPTS = 4` patch attempts.
On each retry the strategy hint changes:

| Attempt | Strategy |
|---------|---------|
| 1 | Minimal direct fix — focus on the exact wrong line |
| 2 | Boundary / edge-case focus — check ranges, indices |
| 3 | Security / resource safety — parameterised queries, context managers |
| 4 | Fresh read — derive fix only from test assertions |

If a patch introduces regressions, the file is restored from backup before
the next attempt.  If all 4 attempts fail, the bug is marked `FAILED` and
the agent moves on to the next one.

---

## LLM Selection Rationale

**Provider: Anthropic Claude**

| Factor | Detail |
|--------|--------|
| SWE-bench accuracy | Sonnet 4.5 tops real-world software-engineering benchmarks |
| 200k context window | Full codebase + tracebacks fit in a single call |
| JSON reliability | Follows JSON-only instructions; very few parse failures |
| Dual-tier cost | Haiku for cheap tasks (≈$0.80/Mtok in); Sonnet for reasoning |

A full 6-bug run costs roughly **$0.10 – $0.50** — far inside the $5 limit.

---

## Observability and Logging

Three layers of output are written on every run:

1. **Coloured terminal** — real-time steps, patches, diffs, costs with ANSI colours.
2. **`logs/run_<id>.jsonl`** — every event (section, step, llm_call, patch_proposed,
   success, failure, cost) as a JSON-newline record with elapsed timestamp.
   Machine-readable; supports replay and audit.
3. **`logs/run_<id>_summary.md`** — end-of-run Markdown with bug table,
   applied diffs, root causes, and token/cost breakdown.

---

## What I Would Improve With More Time

**1. Semantic code search (RAG)**
Embed code chunks in a vector store (ChromaDB / FAISS) and retrieve only the
most relevant functions.  Would cut token usage by ~60% and allow the agent
to scale to much larger codebases (10 000+ lines).

**2. AST-based patch validation**
Parse both original and patched code with Python's `ast` module before
applying: verify syntax is valid, no imports were removed, function
signatures are preserved.

**3. Conversation-style retries**
Instead of starting fresh each attempt, pass the previous failed patch and
the new test output back to the LLM in a multi-turn conversation:
*"Your last patch didn't work because X — try Y."*

**4. Parallel bug fixing**
Independent bugs (different files) can be patched in parallel with
`asyncio.gather()`, reducing wall-clock time significantly.

**5. CI integration**
A GitHub Actions workflow that triggers the agent on a `bugfix/auto` branch,
opens a PR with the applied diffs, and posts token cost as a PR comment.

**6. Confidence calibration**
After each run, compare predicted confidence scores with actual pass/fail
outcomes to calibrate the threshold (currently fixed at 0.55).
