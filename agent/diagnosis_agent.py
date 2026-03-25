"""
Diagnosis Agent — groups test failures into distinct bugs and performs
deep root-cause analysis using the LLM.
"""

from typing import List

from agent.config import (
    AgentState, BugDifficulty, BugReport, MODEL_FAST, MODEL_STRONG, TestFailure,
)
from agent.llm_client import LLMClient
from agent.logger import AgentLogger
from tools.code_reader import extract_relevant_code, get_codebase_snapshot

AGENT = "DiagnosisAgent"

_SYSTEM = """\
You are an expert software debugging agent for Python / FastAPI applications.
Tasks you perform:
1. Cluster related test failures that share the same root cause into one bug.
2. Identify the exact file, function, and line(s) responsible.
3. Estimate difficulty: easy (logic/validation), medium (async/serialisation), hard (security/resource).
Be concise and technically precise. No waffle."""


class DiagnosisAgent:
    def __init__(self, llm: LLMClient, log: AgentLogger, state: AgentState) -> None:
        self.llm   = llm
        self.log   = log
        self.state = state

    # ── Public ────────────────────────────────────────────────────────────────

    def group_failures(self, failures: List[TestFailure]) -> List[BugReport]:
        """Cluster failures → preliminary BugReport list (fast model)."""
        if not failures:
            return []

        self.log.step(AGENT, "Clustering failures into distinct bugs")
        self.log.llm_call(AGENT, MODEL_FAST, "Cluster failures")

        failure_txt = "\n\n".join(
            f"TEST: {f.test_name}\n"
            f"ERROR_TYPE: {f.error_type}\n"
            f"MESSAGE: {f.error_message}\n"
            f"TRACEBACK:\n{f.traceback[:600]}"
            for f in failures
        )
        codebase = get_codebase_snapshot()

        resp = self.llm.call_json(
            system=_SYSTEM,
            messages=[{"role": "user", "content": (
                f"Failing tests:\n\n{failure_txt}\n\n"
                f"Codebase:\n\n{codebase}\n\n"
                "Group these failures into distinct bugs. Return JSON:\n"
                '{"bugs": [{"bug_id": "bug_001", "test_names": [...], '
                '"description": "...", "difficulty": "easy|medium|hard", '
                '"affected_files": ["main.py"]}]}'
            )}],
            use_strong=False,
        )

        test_map = {f.test_name: f for f in failures}
        reports: List[BugReport] = []

        for b in resp.get("bugs", []):
            related = [test_map[n] for n in b.get("test_names", []) if n in test_map]
            if not related:
                continue
            diff = BugDifficulty(b.get("difficulty", "medium"))
            report = BugReport(
                id            = b["bug_id"],
                failing_tests = related,
                root_cause    = b.get("description", ""),
                affected_files= b.get("affected_files", []),
                difficulty    = diff,
            )
            reports.append(report)
            self.log.info(
                f"{report.id} [{diff.value}] — {len(related)} test(s) — "
                f"{b.get('description','')[:80]}"
            )

        self.log.success(f"Identified {len(reports)} distinct bug(s)")
        return reports

    def deep_analyse(self, bug: BugReport) -> BugReport:
        """Deep root-cause analysis for a single bug (strong model)."""
        self.log.step(AGENT, f"Deep analysis of {bug.id}", bug.root_cause[:80])
        self.log.llm_call(AGENT, MODEL_STRONG, f"Root-cause: {bug.id}")

        fail_txt = "\n\n".join(
            f"TEST: {ft.test_name}\n"
            f"ERROR: {ft.error_type}: {ft.error_message}\n"
            f"TRACEBACK:\n{ft.traceback[:800]}"
            for ft in bug.failing_tests[:2]
        )
        code_ctx = "\n\n".join(
            extract_relevant_code(ft.traceback) for ft in bug.failing_tests[:2]
        )
        full_src = get_codebase_snapshot()

        resp = self.llm.call_json(
            system=_SYSTEM,
            messages=[{"role": "user", "content": (
                f"## Failing tests\n{fail_txt}\n\n"
                f"## Relevant code\n{code_ctx}\n\n"
                f"## Full codebase\n{full_src}\n\n"
                "Provide deep root-cause analysis. Return JSON:\n"
                '{"root_cause": "...", "affected_files": ["..."], '
                '"difficulty": "easy|medium|hard", "fix_strategy": "..."}'
            )}],
            use_strong=True,
        )

        bug.root_cause     = resp.get("root_cause", bug.root_cause)
        bug.affected_files = resp.get("affected_files", bug.affected_files)
        bug.difficulty     = BugDifficulty(resp.get("difficulty", bug.difficulty.value))

        self.log.info(f"Root cause: {bug.root_cause[:120]}")
        self.log.info(f"Strategy  : {resp.get('fix_strategy','')[:100]}")
        return bug
