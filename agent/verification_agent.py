"""
Verification Agent — applies patches safely, runs tests, and accepts or reverts.
"""

import os
from typing import List, Tuple

from agent.config import (
    AgentState, BugReport, CONFIDENCE_APPLY_THRESHOLD,
    FixStatus, MODEL_FAST, PatchProposal,
)
from agent.llm_client import LLMClient
from agent.logger import AgentLogger
from tools.code_reader import apply_patch, backup_file, restore_file
from tools.test_runner import run_tests

AGENT = "VerificationAgent"


class VerificationAgent:
    def __init__(self, llm: LLMClient, log: AgentLogger, state: AgentState) -> None:
        self.llm   = llm
        self.log   = log
        self.state = state

    # ── Public ────────────────────────────────────────────────────────────────

    def verify_and_apply(
        self,
        bug: BugReport,
        proposal: PatchProposal,
    ) -> Tuple[FixStatus, str]:
        """
        Pipeline:
        1. Confidence gate
        2. LLM safety review
        3. Backup
        4. Apply patch
        5. Run targeted tests  → revert on failure
        6. Run full regression → revert on new failures
        7. Accept
        """

        # 1 ── Confidence gate ─────────────────────────────────────────────────
        if proposal.confidence < CONFIDENCE_APPLY_THRESHOLD:
            msg = (f"Confidence {proposal.confidence:.0%} < threshold "
                   f"{CONFIDENCE_APPLY_THRESHOLD:.0%} — skipping")
            self.log.warning(msg)
            return FixStatus.SKIPPED, msg

        # 2 ── Safety review ───────────────────────────────────────────────────
        if not self._safety_ok(proposal):
            msg = "Patch failed safety review — skipping"
            self.log.warning(msg)
            return FixStatus.SKIPPED, msg

        # 3 ── Backup ──────────────────────────────────────────────────────────
        backup = backup_file(proposal.file_path)
        self.log.step(AGENT, "Backed up file", os.path.basename(backup))

        # 4 ── Apply ───────────────────────────────────────────────────────────
        ok, err = apply_patch(proposal.file_path, proposal.original_code, proposal.patched_code)
        if not ok:
            restore_file(backup, proposal.file_path)
            msg = f"Patch application failed: {err}"
            self.log.failure(msg)
            return FixStatus.FAILED, msg
        self.log.step(AGENT, "Patch applied", proposal.file_path)

        # 5 ── Targeted tests ──────────────────────────────────────────────────
        targeted_ids = [
            f"target_app/tests/test_bookstore.py::{ft.test_name}"
            for ft in bug.failing_tests
        ]
        self.log.step(AGENT, "Running targeted tests")
        _, tgt_failures, tgt_ok = run_tests(specific_tests=targeted_ids)

        if not tgt_ok:
            restore_file(backup, proposal.file_path)
            msg = f"Targeted tests still failing: {[f.test_name for f in tgt_failures]}"
            self.log.failure(msg)
            self.log.step(AGENT, "Reverted — targeted tests did not pass")
            return FixStatus.REVERTED, msg

        self.log.success("Targeted tests pass — running full regression suite")

        # 6 ── Full regression ─────────────────────────────────────────────────
        _, all_failures, all_ok = run_tests()

        if all_ok:
            self._accept(bug, proposal)
            self.log.success("ALL tests pass ✅")
            return FixStatus.SUCCESS, "All tests pass"

        # Check for regressions (failures in tests that were passing before)
        known_failing = {
            ft.test_name
            for b in self.state.bug_reports
            for ft in b.failing_tests
        }
        regressions = [f for f in all_failures if f.test_name not in known_failing]

        if regressions:
            restore_file(backup, proposal.file_path)
            msg = f"Regressions introduced: {[f.test_name for f in regressions]}"
            self.log.failure(msg)
            self.log.step(AGENT, "Reverted — regressions detected")
            return FixStatus.REVERTED, msg

        # Targeted tests pass; remaining failures are other bugs
        self._accept(bug, proposal)
        self.log.success(
            f"Patch accepted — {len(bug.failing_tests)} test(s) fixed, "
            f"{len(all_failures)} other bug(s) still pending"
        )
        return FixStatus.SUCCESS, "Targeted tests fixed"

    def run_suite(self) -> Tuple[str, list, bool]:
        """Run the full test suite and return raw output, failures, passed."""
        self.log.step(AGENT, "Running full test suite")
        return run_tests()

    # ── Private ───────────────────────────────────────────────────────────────

    def _accept(self, bug: BugReport, proposal: PatchProposal) -> None:
        bug.status        = FixStatus.SUCCESS
        bug.applied_patch = proposal.diff
        bug.confidence    = proposal.confidence
        self.state.patches_applied.append(proposal)

    def _safety_ok(self, proposal: PatchProposal) -> bool:
        """Quick LLM sanity-check that the patch is not obviously broken."""
        self.log.llm_call(AGENT, MODEL_FAST, "Safety check")
        try:
            resp = self.llm.call_json(
                system="You are a code safety reviewer. Answer with raw JSON only.",
                messages=[{"role": "user", "content": (
                    f"Review this patch:\n\nEXPLANATION: {proposal.explanation}\n\n"
                    f"DIFF:\n{proposal.diff[:1500]}\n\n"
                    'Is it minimal, safe, and fixing the stated problem? '
                    'Return {"safe": true/false, "reason": "..."}'
                )}],
                use_strong=False,
            )
            ok = bool(resp.get("safe", True))
            if not ok:
                self.log.warning(f"Safety: {resp.get('reason','')}")
            return ok
        except Exception:
            # If safety check fails to parse, allow the patch through
            return True
