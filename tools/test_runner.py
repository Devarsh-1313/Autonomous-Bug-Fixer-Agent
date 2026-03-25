"""
Test runner tool — subprocess pytest wrapper + structured failure parser.
"""

import re
import subprocess
from typing import List, Tuple

from agent.config import REPO_ROOT, TestFailure


def run_tests(
    test_dir: str = None,
    specific_tests: List[str] = None,
) -> Tuple[str, List[TestFailure], bool]:
    """
    Run pytest and return (raw_output, failures, all_passed).

    Args:
        test_dir:       directory to discover tests from (default: target_app/tests)
        specific_tests: optional list of node IDs, e.g. ["target_app/tests/test_x.py::test_foo"]
    """
    if test_dir is None:
        import os
        test_dir = str(
            __import__("pathlib").Path(REPO_ROOT) / "target_app" / "tests"
        )

    cmd = [
        "python", "-m", "pytest",
        "-v", "--tb=long", "--no-header", "-p", "no:cacheprovider",
    ]
    if specific_tests:
        cmd += specific_tests
    else:
        cmd += [test_dir]

    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )

    raw      = result.stdout + result.stderr
    failures = _parse(raw)
    passed   = result.returncode == 0
    return raw, failures, passed


def format_summary(failures: List[TestFailure]) -> str:
    if not failures:
        return "✅ All tests pass."
    lines = [f"❌ {len(failures)} failing test(s):\n"]
    for f in failures:
        lines.append(f"  • {f.test_name}  [{f.error_type}]")
        lines.append(f"    {f.error_message[:120]}")
    return "\n".join(lines)


# ── Parser ────────────────────────────────────────────────────────────────────

def _parse(output: str) -> List[TestFailure]:
    failures: List[TestFailure] = []

    # Collect every FAILED / ERROR node-id + short reason
    node_ids: dict = {}
    for line in output.splitlines():
        m = re.search(r"(?:FAILED|ERROR)\s+(.+?)\s+-\s+(.+)", line)
        if m:
            node_ids[m.group(1).strip()] = m.group(2).strip()

    if not node_ids:
        return []

    # Split raw output into per-test blocks (separated by underscores or equals)
    blocks = re.split(r"\n[_=]{10,}", output)

    # Build a map: short-test-name → traceback block
    tb_map: dict = {}
    for block in blocks:
        for node_id in node_ids:
            short = node_id.split("::")[-1]
            if short in block or node_id in block:
                tb_map[node_id] = block.strip()

    for node_id, reason in node_ids.items():
        parts     = node_id.rsplit("::", 1)
        test_file = parts[0] if len(parts) == 2 else node_id
        test_name = parts[1] if len(parts) == 2 else node_id
        tb_text   = tb_map.get(node_id, reason)

        failures.append(TestFailure(
            test_name     = test_name,
            test_file     = test_file,
            error_type    = _classify(tb_text),
            error_message = _extract_msg(tb_text),
            traceback     = tb_text,
        ))

    return failures


def _classify(tb: str) -> str:
    t = tb.lower()
    if "assertionerror" in t: return "AssertionError"
    if "sqlexception"   in t: return "DatabaseError"
    if "operationalerror" in t: return "DatabaseError"
    if "attributeerror" in t: return "AttributeError"
    if "typeerror"      in t: return "TypeError"
    if "valueerror"     in t: return "ValueError"
    if "keyerror"       in t: return "KeyError"
    if "indexerror"     in t: return "IndexError"
    if "status_code"    in t: return "HTTPError"
    if "timeout"        in t: return "TimeoutError"
    return "UnknownError"


def _extract_msg(tb: str) -> str:
    """Pull the most meaningful error line from a traceback."""
    keywords = ("Error", "assert", "Assert", "Exception", "expected", "Expected",
                "got", "status", "inject", "bypass")
    for line in reversed(tb.splitlines()):
        line = line.strip()
        if line and not line.startswith(("_", "=", "-", ">")):
            if any(k in line for k in keywords):
                return line
    for line in reversed(tb.splitlines()):
        if line.strip():
            return line.strip()
    return tb[:200]
