"""
Code reader tool — file I/O, patch application, backup/restore, diff generation.
"""

import ast
import difflib
import os
import re
import shutil
import time
from typing import List, Optional, Tuple

from agent.config import TARGET_DIR, BACKUP_DIR


# ── File I/O ─────────────────────────────────────────────────────────────────

def read_file(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except (FileNotFoundError, IOError):
        return ""


def write_file(path: str, content: str) -> bool:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        return True
    except IOError:
        return False


def list_python_files(directory: str) -> List[str]:
    """Recursively list .py files, excluding __pycache__ / test files."""
    result = []
    skip = {"__pycache__", ".git", "venv", ".venv", "env"}
    for root, dirs, files in os.walk(directory):
        dirs[:] = [d for d in dirs if d not in skip]
        for fname in files:
            if fname.endswith(".py"):
                result.append(os.path.join(root, fname))
    return sorted(result)


# ── Codebase snapshot ─────────────────────────────────────────────────────────

def get_codebase_snapshot(directory: str = None) -> str:
    """Return all non-test source files concatenated with headers."""
    directory = directory or TARGET_DIR
    parts = []
    for fpath in list_python_files(directory):
        if "test" in os.path.basename(fpath).lower():
            continue
        rel     = os.path.relpath(fpath, directory)
        content = read_file(fpath)
        parts.append(f"# ═══ FILE: {rel} ═══\n{content}")
    return "\n\n".join(parts)


# ── Relevant-code extraction ──────────────────────────────────────────────────

def extract_relevant_code(traceback_text: str, source_dir: str = None) -> str:
    """
    Parse a traceback and extract ±20-line windows around each referenced
    file+line, plus any named functions found in source.
    """
    source_dir = source_dir or TARGET_DIR
    snippets: List[str] = []
    seen: set = set()

    # Pattern: File "path/to/file.py", line N
    for fpath, lineno_str in re.findall(r'File "([^"]+)", line (\d+)', traceback_text):
        lineno = int(lineno_str)

        # Resolve to an existing file
        abs_path = _resolve(fpath, source_dir)
        if not abs_path or abs_path in seen:
            continue
        seen.add(abs_path)

        if "test" in os.path.basename(abs_path).lower():
            continue

        content = read_file(abs_path)
        if not content:
            continue

        lines = content.splitlines()
        start = max(0, lineno - 20)
        end   = min(len(lines), lineno + 20)
        rel   = os.path.relpath(abs_path, source_dir)
        snippets.append(
            f"# {rel}  lines {start+1}–{end}\n"
            f"```python\n" + "\n".join(lines[start:end]) + "\n```"
        )

    # Also extract named functions from traceback
    for func_name in re.findall(r"in (\w+)\n", traceback_text):
        if func_name in ("<module>", "main", "wrapper", "test"):
            continue
        for fpath in list_python_files(source_dir):
            if "test" in os.path.basename(fpath).lower() or fpath in seen:
                continue
            content = read_file(fpath)
            snippet = _extract_function(content, func_name)
            if snippet:
                rel = os.path.relpath(fpath, source_dir)
                snippets.append(f"# {rel}  def {func_name}\n```python\n{snippet}\n```")
                seen.add(fpath)

    return "\n\n".join(snippets) if snippets else get_codebase_snapshot(source_dir)


# ── Patch application ─────────────────────────────────────────────────────────

def apply_patch(file_path: str, original: str, replacement: str) -> Tuple[bool, str]:
    """
    Replace `original` with `replacement` in file_path (verbatim, first occurrence).
    Returns (success, error_message).
    """
    content = read_file(file_path)
    if not content:
        return False, f"File not found or empty: {file_path}"
    if original not in content:
        return False, "Original snippet not found verbatim in file."
    new_content = content.replace(original, replacement, 1)
    if write_file(file_path, new_content):
        return True, ""
    return False, "File write failed."


def backup_file(file_path: str) -> str:
    """Back up file_path → BACKUP_DIR/<basename>.<timestamp>.bak. Returns backup path."""
    os.makedirs(BACKUP_DIR, exist_ok=True)
    base   = os.path.basename(file_path)
    stamp  = int(time.time() * 1000)
    dest   = os.path.join(BACKUP_DIR, f"{base}.{stamp}.bak")
    shutil.copy2(file_path, dest)
    return dest


def restore_file(backup_path: str, original_path: str) -> bool:
    try:
        shutil.copy2(backup_path, original_path)
        return True
    except IOError:
        return False


def generate_diff(original_content: str, patched_content: str, label: str = "file.py") -> str:
    orig   = original_content.splitlines(keepends=True)
    patched = patched_content.splitlines(keepends=True)
    return "".join(difflib.unified_diff(orig, patched, fromfile=f"a/{label}", tofile=f"b/{label}"))


# ── Helpers ───────────────────────────────────────────────────────────────────

def _resolve(path: str, source_dir: str) -> Optional[str]:
    candidates = [
        path,
        os.path.join(source_dir, path),
        os.path.join(source_dir, os.path.basename(path)),
    ]
    return next((p for p in candidates if os.path.isfile(p)), None)


def _extract_function(source: str, func_name: str) -> Optional[str]:
    try:
        tree  = ast.parse(source)
        lines = source.splitlines()
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name == func_name:
                    start = node.lineno - 1
                    end   = getattr(node, "end_lineno", start + 40)
                    return "\n".join(lines[start:end])
    except SyntaxError:
        pass
    return None
