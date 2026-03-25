"""
Agent configuration, constants, and shared dataclasses.
"""

import os
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Dict, Any


# ── API ────────────────────────────────────────────────────────────────────────
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")

# Two-tier model routing:
#   FAST   → classification, grouping, safety checks (cheap)
#   STRONG → root-cause analysis, patch generation (accurate)
MODEL_FAST   = "claude-haiku-4-5"
MODEL_STRONG = "claude-sonnet-4-5"

MAX_TOKENS_FAST   = 2048
MAX_TOKENS_STRONG = 8192

# Pricing per 1M tokens (input / output) — used for cost tracking
PRICING: Dict[str, Dict[str, float]] = {
    MODEL_FAST:   {"input": 0.80,  "output": 4.00},
    MODEL_STRONG: {"input": 3.00,  "output": 15.00},
}

# ── Agent behaviour ────────────────────────────────────────────────────────────
MAX_FIX_ATTEMPTS          = 4    # patch retries per bug before giving up
MAX_GLOBAL_LOOPS          = 25   # hard safety cap on total loop iterations
CONFIDENCE_APPLY_THRESHOLD = 0.55  # don't apply patch if confidence below this

# ── Paths (all relative to repo root, computed at import time) ─────────────────
REPO_ROOT  = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
TARGET_DIR = os.path.join(REPO_ROOT, "target_app")
TEST_DIR   = os.path.join(TARGET_DIR, "tests")
LOG_DIR    = os.path.join(REPO_ROOT, "logs")
BACKUP_DIR = os.path.join(LOG_DIR, "backups")


# ── Enums ─────────────────────────────────────────────────────────────────────
class BugDifficulty(str, Enum):
    EASY   = "easy"
    MEDIUM = "medium"
    HARD   = "hard"


class FixStatus(str, Enum):
    PENDING  = "pending"
    SUCCESS  = "success"
    FAILED   = "failed"
    SKIPPED  = "skipped"
    REVERTED = "reverted"


# ── Data classes ──────────────────────────────────────────────────────────────
@dataclass
class TestFailure:
    test_name:     str
    test_file:     str
    error_type:    str
    error_message: str
    traceback:     str


@dataclass
class BugReport:
    id:            str
    failing_tests: List[TestFailure] = field(default_factory=list)
    root_cause:    str               = ""
    affected_files: List[str]        = field(default_factory=list)
    difficulty:    BugDifficulty     = BugDifficulty.MEDIUM
    fix_attempts:  int               = 0
    status:        FixStatus         = FixStatus.PENDING
    applied_patch: str               = ""
    confidence:    float             = 0.0


@dataclass
class PatchProposal:
    bug_id:        str
    file_path:     str
    original_code: str
    patched_code:  str
    explanation:   str
    confidence:    float
    diff:          str = ""


@dataclass
class AgentState:
    repo_path:       str
    all_failures:    List[TestFailure]   = field(default_factory=list)
    bug_reports:     List[BugReport]     = field(default_factory=list)
    patches_applied: List[PatchProposal] = field(default_factory=list)
    iteration:       int                 = 0
    token_usage:     Dict[str, Any]      = field(default_factory=lambda: {
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
        "estimated_cost_usd": 0.0,
    })
