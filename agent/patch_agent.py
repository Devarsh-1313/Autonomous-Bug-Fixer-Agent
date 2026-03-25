"""
Patch Agent — generates code patches for diagnosed bugs.
Uses smart model routing and rotates strategy on each retry.
"""

import os
from typing import Optional

from agent.config import (
    AgentState, BugDifficulty, BugReport, MODEL_FAST, MODEL_STRONG,
    PatchProposal, TARGET_DIR,
)
from agent.llm_client import LLMClient
from agent.logger import AgentLogger
from tools.code_reader import generate_diff, get_codebase_snapshot, read_file

AGENT = "PatchAgent"

_SYSTEM = """\
You are an expert Python developer who writes precise, minimal code patches.
Rules:
- Make the SMALLEST change that fixes the bug — do not refactor anything else.
- The "original_code" field must be an EXACT verbatim copy of the text in the file,
  including all whitespace and newlines. Copy it character-for-character.
- For SQL bugs: always use parameterised queries (? placeholders), never f-strings.
- For resource leaks: use context managers (with open / with conn).
- For async bugs: ensure every coroutine is properly awaited.
- For validation bugs: use Pydantic Field(min_length=...) constraints.
- Provide a confidence score 0.0–1.0 for how sure you are the patch is correct."""

_STRATEGIES = [
    "Make the most direct, minimal fix. Focus on exactly the line that is wrong.",
    "Think about boundary conditions and off-by-one errors. Verify loop ranges and slice indices.",
    "Focus on security and resource safety. Use parameterised queries and context managers.",
    "Ignore previous context. Re-read what the test asserts and work backwards to the simplest fix.",
]


class PatchAgent:
    def __init__(self, llm: LLMClient, log: AgentLogger, state: AgentState) -> None:
        self.llm   = llm
        self.log   = log
        self.state = state

    def generate_patch(self, bug: BugReport, attempt: int = 0) -> Optional[PatchProposal]:
        """
        Generate a PatchProposal for `bug`.
        `attempt` (0-indexed) selects the strategy hint and the model tier.
        """
        use_strong = bug.difficulty in (BugDifficulty.MEDIUM, BugDifficulty.HARD) or attempt >= 2
        model_lbl  = MODEL_STRONG if use_strong else MODEL_FAST

        self.log.step(AGENT, f"Generating patch for {bug.id}  (attempt {attempt+1})", bug.root_cause[:80])
        self.log.llm_call(AGENT, model_lbl, f"Patch [{bug.difficulty.value}]")

        src_ctx    = self._source_ctx(bug)
        fail_ctx   = self._failure_ctx(bug)
        strategy   = _STRATEGIES[min(attempt, len(_STRATEGIES) - 1)]

        prompt = (
            f"## Bug report\n"
            f"ID: {bug.id}\n"
            f"Root cause: {bug.root_cause}\n"
            f"Affected files: {bug.affected_files}\n\n"
            f"## Failing tests\n{fail_ctx}\n\n"
            f"## Source files\n{src_ctx}\n\n"
            f"## Strategy (attempt {attempt+1})\n{strategy}\n\n"
            "Return JSON with EXACTLY these keys:\n"
            '{\n'
            '  "file_path": "relative/path/to/file.py",\n'
            '  "original_code": "<exact verbatim text from file>",\n'
            '  "patched_code":  "<replacement text>",\n'
            '  "explanation":   "what was wrong and what you changed",\n'
            '  "confidence":    0.0\n'
            '}'
        )

        try:
            resp = self.llm.call_json(
                system=_SYSTEM,
                messages=[{"role": "user", "content": prompt}],
                use_strong=use_strong,
                max_tokens=4096,
            )
        except Exception as exc:
            self.log.failure(f"LLM call failed: {exc}")
            return None

        for key in ("file_path", "original_code", "patched_code", "explanation", "confidence"):
            if key not in resp:
                self.log.failure(f"LLM response missing key '{key}'")
                return None

        abs_path = self._resolve(resp["file_path"])
        if not abs_path:
            self.log.failure(f"Cannot resolve file: {resp['file_path']}")
            return None

        original = resp["original_code"]
        patched  = resp["patched_code"]
        conf     = float(resp.get("confidence", 0.5))

        # Verify the original snippet actually exists in the file
        file_content = read_file(abs_path)
        if original not in file_content:
            self.log.warning("Original snippet not found verbatim — trying whitespace-normalised match")
            original = self._fuzzy_find(original, file_content)
            if original is None:
                self.log.failure("Could not locate patch target in file")
                return None

        diff_text = generate_diff(
            file_content,
            file_content.replace(original, patched, 1),
            os.path.relpath(abs_path, TARGET_DIR),
        )

        proposal = PatchProposal(
            bug_id=bug.id,
            file_path=abs_path,
            original_code=original,
            patched_code=patched,
            explanation=resp["explanation"],
            confidence=conf,
            diff=diff_text,
        )

        self.log.patch_box(bug.id, abs_path, conf, resp["explanation"])
        self.log.diff(diff_text)
        return proposal

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _source_ctx(self, bug: BugReport) -> str:
        parts = []
        for rel in bug.affected_files:
            abs_p = self._resolve(rel)
            if abs_p:
                content = read_file(abs_p)
                parts.append(f"# FILE: {rel}\n```python\n{content}\n```")
        return "\n\n".join(parts) if parts else get_codebase_snapshot()

    def _failure_ctx(self, bug: BugReport) -> str:
        return "\n\n".join(
            f"TEST: {ft.test_name}\n"
            f"ERROR: {ft.error_type}: {ft.error_message}\n"
            f"TRACEBACK:\n{ft.traceback[:500]}"
            for ft in bug.failing_tests
        )

    def _resolve(self, rel: str) -> Optional[str]:
        candidates = [
            os.path.join(TARGET_DIR, rel),
            os.path.join(TARGET_DIR, os.path.basename(rel)),
            os.path.abspath(rel),
        ]
        return next((p for p in candidates if os.path.isfile(p)), None)

    def _fuzzy_find(self, target: str, source: str) -> Optional[str]:
        """Try to match `target` in `source` after stripping trailing whitespace per line."""
        def norm(s: str) -> str:
            return "\n".join(line.rstrip() for line in s.splitlines())

        n_target = norm(target)
        n_source = norm(source)
        if n_target not in n_source:
            return None
        # Walk back to the verbatim slice in the original source
        idx = n_source.find(n_target)
        return source[idx: idx + len(n_target)]
