#!/usr/bin/env python3
"""
Autonomous Bug Fixer Agent
==========================
Single command to run:

    python main.py

Options:
    --repo PATH   repository to fix (default: ./target_app)
    --dry-run     diagnose only, apply no patches
"""

import argparse
import os
import sys


def _check_env() -> None:
    """Verify prerequisites before starting."""
    errors = []

    use_mock = os.getenv("USE_MOCK_LLM", "true").lower() == "true"

    # ✅ Only require API key if NOT using mock
    if not use_mock and not os.environ.get("ANTHROPIC_API_KEY"):
        errors.append(
            "ANTHROPIC_API_KEY is not set.\n"
            "  Get a key at https://console.anthropic.com\n"
            "  Then:  export ANTHROPIC_API_KEY=sk-ant-..."
        )

    # ✅ Check required packages
    missing = []
    for pkg in ("anthropic", "fastapi", "pytest", "pydantic"):
        try:
            __import__(pkg)
        except ImportError:
            missing.append(pkg)

    if missing:
        errors.append(
            f"Missing packages: {', '.join(missing)}\n"
            "  Run:  pip install -r requirements.txt"
        )

    # ❌ Show errors if any
    if errors:
        print("\n❌  Cannot start — fix the following:\n")
        for e in errors:
            print(f"  • {e}\n")
        sys.exit(1)

    # ✅ Show mode clearly
    if use_mock:
        print("⚠️  Running in MOCK mode — no API key required")
    else:
        print("🚀  Using REAL LLM (Anthropic API key detected)")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Autonomous Bug Fixer Agent — diagnoses and patches bugs from test failures."
    )
    parser.add_argument(
        "--repo",
        default=None,
        help="Path to the repository to fix (default: ./target_app)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run diagnosis only — do not apply any patches",
    )
    args = parser.parse_args()

    print("\n🔍  Checking environment …")
    _check_env()
    print("✅  Environment OK\n")

    # Resolve repo path
    if args.repo:
        repo_path = os.path.abspath(args.repo)
    else:
        repo_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "target_app")

    if not os.path.isdir(repo_path):
        print(f"❌  Repository path not found: {repo_path}")
        sys.exit(1)

    if args.dry_run:
        print("🔬  DRY-RUN mode — diagnosis only, no patches will be applied\n")
        os.environ["AGENT_DRY_RUN"] = "1"

    # Import here so missing-package errors are caught above first
    from agent.coordinator import Coordinator

    coordinator  = Coordinator(repo_path=repo_path)
    final_state  = coordinator.run()

    # Exit 0 if every identified bug was fixed, else 1
    all_fixed = all(b.status.value == "success" for b in final_state.bug_reports)
    sys.exit(0 if all_fixed else 1)


if __name__ == "__main__":
    main()
