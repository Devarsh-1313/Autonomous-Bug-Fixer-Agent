"""
Coordinator — orchestrates DiagnosisAgent, PatchAgent, VerificationAgent
in a prioritised fix loop with retry logic and clean exit conditions.
"""

from agent.config import (
    AgentState, BugDifficulty, BugReport, FixStatus,
    MAX_FIX_ATTEMPTS, MAX_GLOBAL_LOOPS, TARGET_DIR,
)
from agent.llm_client   import LLMClient
from agent.logger       import AgentLogger
from agent.diagnosis_agent    import DiagnosisAgent
from agent.patch_agent        import PatchAgent
from agent.verification_agent import VerificationAgent
from tools.test_runner import format_summary, run_tests


class Coordinator:
    """
    Top-level controller.

    Loop:
      Phase 1 — Run full suite → find failures.
      Phase 2 — DiagnosisAgent groups failures into bugs + deep analysis.
      Phase 3 — For each bug (easy→medium→hard):
                   PatchAgent   → generate proposal (+ retry strategies)
                   VerifyAgent  → apply, test, accept or revert
      Phase 4 — Final report.
    """

    def __init__(self, repo_path: str = TARGET_DIR) -> None:
        self.state   = AgentState(repo_path=repo_path)
        self.log     = AgentLogger()
        self.llm     = LLMClient(self.state)
        self.diagnose = DiagnosisAgent(self.llm, self.log, self.state)
        self.patcher  = PatchAgent(self.llm, self.log, self.state)
        self.verifier = VerificationAgent(self.llm, self.log, self.state)

    def run(self) -> AgentState:
        # ── Phase 1 ───────────────────────────────────────────────────────────
        self.log.section("PHASE 1 — Initial Test Run")
        _, failures, all_ok = self.verifier.run_suite()

        if all_ok:
            self.log.success("🎉 All tests already pass — nothing to fix.")
            self.log.write_report(self.state)
            return self.state

        self.log.failure(format_summary(failures))
        self.state.all_failures = failures

        # ── Phase 2 ───────────────────────────────────────────────────────────
        self.log.section("PHASE 2 — Bug Diagnosis")
        bugs = self.diagnose.group_failures(failures)

        if not bugs:
            self.log.failure("Could not identify any bugs — aborting.")
            return self.state

        for bug in bugs:
            self.diagnose.deep_analyse(bug)

        self.state.bug_reports = bugs
        self._prioritise()

        # ── Phase 3 ───────────────────────────────────────────────────────────
        self.log.section("PHASE 3 — Patch & Verify Loop")
        iteration = 0

        while iteration < MAX_GLOBAL_LOOPS:
            self.state.iteration = iteration + 1

            pending = [
                b for b in self.state.bug_reports
                if b.status == FixStatus.PENDING and b.fix_attempts < MAX_FIX_ATTEMPTS
            ]
            if not pending:
                break

            bug = pending[0]
            self.log.section(
                f"Fixing {bug.id}  [{bug.difficulty.value.upper()}]"
                f"  attempt {bug.fix_attempts + 1}/{MAX_FIX_ATTEMPTS}"
            )

            # Generate patch
            proposal = self.patcher.generate_patch(bug, attempt=bug.fix_attempts)
            bug.fix_attempts += 1

            if proposal is None:
                self.log.failure(f"No patch generated for {bug.id}")
                if bug.fix_attempts >= MAX_FIX_ATTEMPTS:
                    bug.status = FixStatus.FAILED
                iteration += 1
                continue

            bug.confidence = proposal.confidence

            # Apply & verify
            status, reason = self.verifier.verify_and_apply(bug, proposal)

            if status == FixStatus.SUCCESS:
                self.log.success(f"{bug.id} fixed ✅")
                bug.status = FixStatus.SUCCESS
                # Refresh remaining failures
                _, remaining, all_done = run_tests()
                if all_done:
                    self.log.success("🎉 ALL TESTS PASS — mission complete!")
                    break
                self._refresh_pending(remaining)

            elif status in (FixStatus.REVERTED, FixStatus.FAILED):
                self.log.failure(f"{bug.id} attempt {bug.fix_attempts} failed: {reason}")
                if bug.fix_attempts >= MAX_FIX_ATTEMPTS:
                    self.log.failure(f"{bug.id} exhausted all attempts → FAILED")
                    bug.status = FixStatus.FAILED

            elif status == FixStatus.SKIPPED:
                self.log.warning(f"{bug.id} skipped: {reason}")
                if bug.fix_attempts >= MAX_FIX_ATTEMPTS:
                    bug.status = FixStatus.FAILED

            iteration += 1

        # ── Phase 4 ───────────────────────────────────────────────────────────
        self.log.section("PHASE 4 — Final Report")
        self._print_summary()
        self.log.cost(self.llm.cost_summary())
        self.log.write_report(self.state)
        return self.state

    # ── Private ───────────────────────────────────────────────────────────────

    def _prioritise(self) -> None:
        order = {BugDifficulty.EASY: 0, BugDifficulty.MEDIUM: 1, BugDifficulty.HARD: 2}
        self.state.bug_reports.sort(key=lambda b: order.get(b.difficulty, 1))
        seq = " → ".join(f"{b.id}[{b.difficulty.value}]" for b in self.state.bug_reports)
        self.log.info(f"Fix order: {seq}")

    def _refresh_pending(self, remaining_failures: list) -> None:
        """After a successful fix, update pending bugs with fresh test results."""
        still_failing = {f.test_name for f in remaining_failures}
        for bug in self.state.bug_reports:
            if bug.status == FixStatus.PENDING:
                bug.failing_tests = [
                    ft for ft in bug.failing_tests if ft.test_name in still_failing
                ]
                if not bug.failing_tests:
                    bug.status = FixStatus.SUCCESS
                    self.log.success(f"{bug.id} auto-resolved by earlier fix!")

    def _print_summary(self) -> None:
        fixed   = [b for b in self.state.bug_reports if b.status == FixStatus.SUCCESS]
        failed  = [b for b in self.state.bug_reports if b.status == FixStatus.FAILED]
        pending = [b for b in self.state.bug_reports if b.status == FixStatus.PENDING]

        print("\n" + "═" * 58)
        print(f"  BUGS FIXED   : {len(fixed)}")
        print(f"  BUGS FAILED  : {len(failed)}")
        print(f"  BUGS PENDING : {len(pending)}")
        print(f"  ITERATIONS   : {self.state.iteration}")
        print("═" * 58)
        if fixed:
            print("\n  ✅ Fixed:")
            for b in fixed:
                print(f"     {b.id} [{b.difficulty.value}]  — {b.root_cause[:60]}")
        if failed:
            print("\n  ❌ Could not fix:")
            for b in failed:
                print(f"     {b.id} [{b.difficulty.value}]  — {b.root_cause[:60]}")
        print()
