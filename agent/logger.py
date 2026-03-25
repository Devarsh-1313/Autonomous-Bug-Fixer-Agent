"""
AgentLogger — coloured terminal output, JSONL event trace, and Markdown report.
"""

import json
import os
import time
from datetime import datetime
from typing import Any, Dict, List

from agent.config import LOG_DIR, FixStatus


# ANSI colours
R = "\033[0m"       # reset
BOLD = "\033[1m"
DIM  = "\033[2m"
RED  = "\033[91m"
GRN  = "\033[92m"
YLW  = "\033[93m"
BLU  = "\033[94m"
MAG  = "\033[95m"
CYN  = "\033[96m"


class AgentLogger:
    def __init__(self) -> None:
        self.run_id      = datetime.now().strftime("%Y%m%d_%H%M%S")
        self._t0         = time.time()
        self._events: List[Dict[str, Any]] = []

        os.makedirs(LOG_DIR, exist_ok=True)
        self.trace_path   = os.path.join(LOG_DIR, f"run_{self.run_id}.jsonl")
        self.summary_path = os.path.join(LOG_DIR, f"run_{self.run_id}_summary.md")

        self._banner()

    # ── Public interface ──────────────────────────────────────────────────────

    def section(self, title: str) -> None:
        bar = "═" * (len(title) + 4)
        print(f"\n{BOLD}{BLU}╔{bar}╗{R}")
        print(f"{BOLD}{BLU}║  {title}  ║{R}")
        print(f"{BOLD}{BLU}╚{bar}╝{R}\n")
        self._emit("section", {"title": title})

    def step(self, agent: str, action: str, detail: str = "") -> None:
        ts = self._ts()
        print(f"{DIM}[{ts:>7}]{R} {CYN}{BOLD}{agent}{R} → {action}")
        if detail:
            for line in detail.splitlines()[:6]:
                print(f"           {DIM}{line}{R}")
        self._emit("step", {"agent": agent, "action": action, "detail": detail})

    def success(self, msg: str) -> None:
        print(f"           {GRN}✅ {msg}{R}")
        self._emit("success", {"msg": msg})

    def failure(self, msg: str) -> None:
        print(f"           {RED}❌ {msg}{R}")
        self._emit("failure", {"msg": msg})

    def warning(self, msg: str) -> None:
        print(f"           {YLW}⚠  {msg}{R}")
        self._emit("warning", {"msg": msg})

    def info(self, msg: str) -> None:
        print(f"           {DIM}{msg}{R}")
        self._emit("info", {"msg": msg})

    def llm_call(self, agent: str, model: str, purpose: str) -> None:
        print(f"           {MAG}🤖 [{model}] {purpose}{R}")
        self._emit("llm_call", {"agent": agent, "model": model, "purpose": purpose})

    def patch_box(self, bug_id: str, filepath: str, confidence: float, explanation: str) -> None:
        fname = os.path.basename(filepath)
        bar   = "─" * 52
        print(f"\n           {YLW}┌{bar}┐{R}")
        print(f"           {YLW}│ PATCH › {bug_id:<43}│{R}")
        print(f"           {YLW}│ File  › {fname:<43}│{R}")
        print(f"           {YLW}│ Conf  › {confidence:.0%}{' '*44}│{R}")
        print(f"           {YLW}└{bar}┘{R}")
        for line in explanation.splitlines()[:4]:
            print(f"           {DIM}  {line}{R}")
        self._emit("patch_proposed", {
            "bug_id": bug_id, "file": filepath,
            "confidence": confidence, "explanation": explanation,
        })

    def diff(self, diff_text: str) -> None:
        for line in diff_text.splitlines()[:40]:
            if line.startswith("+") and not line.startswith("+++"):
                print(f"           {GRN}{line}{R}")
            elif line.startswith("-") and not line.startswith("---"):
                print(f"           {RED}{line}{R}")
            elif line.startswith("@@"):
                print(f"           {CYN}{line}{R}")
            else:
                print(f"           {DIM}{line}{R}")

    def cost(self, summary: str) -> None:
        print(f"\n{DIM}💰 Tokens — {summary}{R}")
        self._emit("cost", {"summary": summary})

    def write_report(self, state: Any) -> None:
        """Write the Markdown summary report to disk."""
        elapsed = time.time() - self._t0
        fixed   = [b for b in state.bug_reports if b.status == FixStatus.SUCCESS]
        failed  = [b for b in state.bug_reports if b.status == FixStatus.FAILED]
        pending = [b for b in state.bug_reports if b.status == FixStatus.PENDING]

        lines = [
            "# 🤖 Autonomous Bug Fixer — Run Report",
            "",
            f"**Run ID:** `{self.run_id}`  ",
            f"**Duration:** {elapsed:.1f}s  ",
            f"**Iterations:** {state.iteration}  ",
            "",
            "## Summary",
            "",
            "| Metric | Value |",
            "|--------|-------|",
            f"| Bugs fixed | {len(fixed)} |",
            f"| Bugs failed | {len(failed)} |",
            f"| Bugs pending | {len(pending)} |",
            f"| Failing tests found | {len(state.all_failures)} |",
            "",
            "## Token Usage",
            "",
            "| Metric | Value |",
            "|--------|-------|",
            f"| Input tokens | {state.token_usage['input_tokens']:,} |",
            f"| Output tokens | {state.token_usage['output_tokens']:,} |",
            f"| Total tokens | {state.token_usage['total_tokens']:,} |",
            f"| Estimated cost | ${state.token_usage['estimated_cost_usd']:.4f} |",
            "",
            "## Bug Reports",
        ]

        icons = {
            "success": "✅", "failed": "❌",
            "skipped": "⏭", "pending": "⏳", "reverted": "↩",
        }
        for bug in state.bug_reports:
            icon = icons.get(bug.status.value, "?")
            lines += [
                "",
                f"### {icon} {bug.id} [{bug.difficulty.value}]",
                "",
                f"**Status:** {bug.status.value}  ",
                f"**Attempts:** {bug.fix_attempts}  ",
                f"**Confidence:** {bug.confidence:.0%}  ",
                "",
                f"**Root cause:** {bug.root_cause}",
            ]
            if bug.applied_patch:
                lines += ["", "**Patch applied:**", "", f"```diff\n{bug.applied_patch}\n```"]
            lines += ["", "**Failing tests:**"]
            for ft in bug.failing_tests:
                lines.append(f"- `{ft.test_name}` — {ft.error_type}: {ft.error_message[:80]}")

        report = "\n".join(lines)
        with open(self.summary_path, "w", encoding="utf-8") as f:
            f.write(report)
        print(f"\n{GRN}📄 Report → {self.summary_path}{R}")

    # ── Private ───────────────────────────────────────────────────────────────

    def _emit(self, kind: str, data: Dict[str, Any]) -> None:
        event = {"ts": self._ts(), "type": kind, "data": data}
        self._events.append(event)
        with open(self.trace_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(event) + "\n")

    def _ts(self) -> str:
        return f"{time.time() - self._t0:.2f}s"

    def _banner(self) -> None:
        print(f"\n{BOLD}{MAG}")
        print("  ┌─────────────────────────────────────────────────┐")
        print("  │      🤖  AUTONOMOUS  BUG  FIXER  AGENT          │")
        print("  │      Powered by Anthropic Claude                 │")
        print(f"  │      Run ID: {self.run_id:<36}│")
        print(f"  └─────────────────────────────────────────────────┘{R}\n")
