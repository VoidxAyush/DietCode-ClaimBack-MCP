#!/usr/bin/env python3
"""
Intelligent Commit Classifier for the wHACKiest commit convention.
Inspects staged git changes, classifies into wHACKiest prefixes, handles
multi-category/ambiguous diffs, and allows interactive review/edit/approval.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Dict, List, Tuple

PREFIXES: Dict[str, str] = {
    "whack": "New features",
    "unbreak": "Bug fixes",
    "polish": "UI/UX improvements",
    "brainwave": "AI/ML implementations",
    "experiment": "Experiments and prototypes",
    "blueprint": "Architecture and refactoring",
    "scribble": "Documentation",
    "tune": "Performance improvements",
    "checkpoint": "Testing and validation",
}

SUGGESTION_FILE = Path(".git") / "WHACKIEST_SUGGESTED_MSG"


def _run_git(args: List[str]) -> str:
    res = subprocess.run(["git", *args], capture_output=True, text=True)
    return res.stdout


def get_staged_summary() -> Tuple[List[Tuple[str, str]], str]:
    """Return list of (status, filepath) and the unified staged diff."""
    raw_status = _run_git(["diff", "--cached", "--name-status"]).strip()
    files: List[Tuple[str, str]] = []
    for line in raw_status.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            files.append((parts[0], parts[-1]))
    diff_text = _run_git(["diff", "--cached", "--unified=1"])
    return files, diff_text


def score_categories(files: List[Tuple[str, str]], diff_text: str) -> List[Tuple[str, int, List[str]]]:
    """Score staged changes across all 9 wHACKiest categories."""
    scores: Dict[str, int] = {k: 0 for k in PREFIXES}
    reasons: Dict[str, List[str]] = {k: [] for k in PREFIXES}

    added_lines = "\n".join(
        line[1:] for line in diff_text.splitlines() if line.startswith("+") and not line.startswith("+++")
    )
    lower_added = added_lines.lower()

    for status, path in files:
        p = path.lower()

        if p.endswith((".md", ".rst", ".txt")) or "docs/" in p or "license" in p:
            scores["scribble"] += 5
            reasons["scribble"].append(f"docs file: {path}")

        fname = Path(p).name
        if p.startswith("tests/") or "/tests/" in p or fname.startswith("test_") or fname.endswith(("_test.py", ".test.js", ".test.ts", ".spec.js", ".spec.ts")):
         scores["checkpoint"] += 6
         reasons["checkpoint"].append(f"test file: {path}")

        if p.endswith((".html", ".css", ".scss", ".tsx", ".jsx", ".svg")) or "frontend/" in p:
            scores["polish"] += 5
            reasons["polish"].append(f"UI asset: {path}")

        if any(k in p for k in ("model", "ml", "train", "predict", "nlp", "presidio", "voice", "ai", "llm", "privacy_mask")):
            scores["brainwave"] += 5
            reasons["brainwave"].append(f"AI/NLP module: {path}")

        if any(k in p for k in ("experiment", "proto", "sandbox", "notebook", "demo", "spike")) or p.endswith(".ipynb"):
            scores["experiment"] += 5
            reasons["experiment"].append(f"prototype file: {path}")

        if any(k in p for k in ("workflow", "docker", "config", "hook", "server.py", "schema", "requirements.txt")):
            scores["blueprint"] += 3
            reasons["blueprint"].append(f"architecture/config: {path}")

        if status.startswith("A") and not p.endswith((".md", ".txt")) and "test" not in p:
            scores["whack"] += 4
            reasons["whack"].append(f"new file added: {path}")
        elif status.startswith("R"):
            scores["blueprint"] += 4
            reasons["blueprint"].append(f"renamed/refactored: {path}")

    # Content-level signals from added diff lines
    content_rules = [
        ("unbreak", r"\b(fix|bug|error|exception|fallback|guard|crash|patch|null|none check|hotfix)\b", 4, "bug-fix / error-handling logic"),
        ("tune", r"\b(cache|lru_cache|async|batch|optimize|index|fast|perf|latency|memoize|pool)\b", 4, "performance/caching keywords"),
        ("brainwave", r"\b(presidio|spacy|torch|sklearn|transformers|openai|gemini|embedding|elevenlabs|predict|prompt)\b", 4, "AI/ML library or pipeline"),
        ("checkpoint", r"(?m)^\s*(?:def test_|import pytest|from pytest|assert\s+\w)", 4, "test functions/assertions"),
        ("blueprint", r"\b(refactor|abstract|interface|protocol|router|middleware|blueprint|migrate)\b", 3, "structural refactoring"),
        ("whack", r"\b(@app\.(get|post|put|delete)|@mcp\.tool|def [a-z_]+\(|class [A-Z])\b", 3, "new endpoint/tool/function"),
        ("polish", r"\b(tailwind|hover:|rounded-|flex |grid |aria-|animation|css|label)\b", 3, "UI styling/accessibility"),
    ]
    for cat, pattern, weight, note in content_rules:
        if re.search(pattern, lower_added):
            scores[cat] += weight
            reasons[cat].append(note)

    ranked = sorted(
        [(cat, sc, reasons[cat]) for cat, sc in scores.items() if sc > 0],
        key=lambda x: x[1],
        reverse=True,
    )
    if not ranked:
        ranked = [("whack", 1, ["general code update"])]
    return ranked


def build_heuristic_description(prefix: str, files: List[Tuple[str, str]], diff_text: str) -> str:
    """Generate a concise, meaningful commit description from actual staged changes."""
    # Extract newly defined functions/classes for specificity
    defs = re.findall(r"^\+\s*(?:async\s+)?(?:def|class)\s+([A-Za-z_][A-Za-z0-9_]*)", diff_text, re.M)
    file_names = [Path(p).name for _, p in files]
    primary_files = ", ".join(file_names[:2]) + (f" (+{len(file_names) - 2} more)" if len(file_names) > 2 else "")

    verbs = {
        "whack": "add",
        "unbreak": "fix",
        "polish": "improve UI in",
        "brainwave": "implement AI/NLP logic in",
        "experiment": "prototype",
        "blueprint": "restructure",
        "scribble": "update documentation in",
        "tune": "optimize",
        "checkpoint": "add tests for",
    }
    verb = verbs.get(prefix, "update")

    if defs and prefix in {"whack", "brainwave", "checkpoint", "tune", "unbreak"}:
        symbol_list = ", ".join(defs[:2])
        return f"{verb} {symbol_list} in {primary_files}"
    return f"{verb} {primary_files}"


def try_llm_suggestion(files: List[Tuple[str, str]], diff_text: str) -> Tuple[str, str] | None:
    """Optional Gemini API enhancement if GEMINI_API_KEY is configured."""
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return None
    prompt = (
        "Classify this git diff using EXACTLY ONE prefix from: "
        + ", ".join(f"{k} ({v})" for k, v in PREFIXES.items())
        + ".\nReturn ONLY valid JSON: {\"prefix\": \"...\", \"description\": \"short imperative phrase under 65 chars\"}.\n\n"
        f"Files: {files}\nDiff:\n{diff_text[:3500]}"
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
    payload = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        text = body["candidates"][0]["content"]["parts"][0]["text"]
        match = re.search(r"\{.*\}", text, re.S)
        if not match:
            return None
        parsed = json.loads(match.group(0))
        prefix = parsed.get("prefix", "").strip().lower()
        desc = parsed.get("description", "").strip()
        if prefix in PREFIXES and desc:
            return prefix, desc
    except Exception:
        return None
    return None


def interactive_review(ranked: List[Tuple[str, int, List[str]]], files: List[Tuple[str, str]], diff_text: str) -> str | None:
    """Allow developer to review, resolve ambiguity, edit, or approve via /dev/tty."""
    llm_res = try_llm_suggestion(files, diff_text)
    if llm_res:
        top_prefix, suggested_desc = llm_res
        engine_note = "Gemini + Diff Analysis"
    else:
        top_prefix = ranked[0][0]
        suggested_desc = build_heuristic_description(top_prefix, files, diff_text)
        engine_note = "Deterministic Diff Classifier"

    is_ambiguous = len(ranked) >= 2 and (ranked[0][1] - ranked[1][1]) <= 2
    suggestion = f"{top_prefix}: {suggested_desc}"

    print("\n" + "=" * 62)
    print(f" wHACKiest Commit Classifier ({engine_note})")
    print("=" * 62)
    print(f" Staged files : {', '.join(p for _, p in files[:5])}" + (" ..." if len(files) > 5 else ""))

    if is_ambiguous:
        print(" Note         : Multi-category / ambiguous diff detected!")
        for idx, (cat, sc, rsn) in enumerate(ranked[:3], 1):
            print(f"   [{idx}] {cat:<10} ({PREFIXES[cat]}) — score {sc} ({', '.join(rsn[:2])})")
    else:
        print(f" Category     : {top_prefix} ({PREFIXES[top_prefix]})")
        print(f" Evidence     : {', '.join(ranked[0][2][:3])}")

    print(f"\n Suggested    : {suggestion}")
    print("-" * 62)

    # Non-interactive environments (CI / automated scripts) accept suggestion directly
    try:
        tty = open("/dev/tty", "r")
    except OSError:
        return suggestion

    with tty:
        if is_ambiguous:
            print(" Choose [1-3] to switch prefix, [Enter] to approve, [e] to edit, [q] to abort: ", end="", flush=True)
        else:
            print(" Press [Enter] to approve, [e] to edit, [c] to change prefix, [q] to abort: ", end="", flush=True)

        choice = tty.readline().strip().lower()

        if choice == "q":
            print(" Commit aborted by developer.")
            return None

        if is_ambiguous and choice in {"1", "2", "3"}:
            idx = int(choice) - 1
            if idx < len(ranked):
                top_prefix = ranked[idx][0]
                suggested_desc = build_heuristic_description(top_prefix, files, diff_text)
                suggestion = f"{top_prefix}: {suggested_desc}"
                print(f" Updated      : {suggestion}")
                print(" Press [Enter] to confirm or [e] to edit description: ", end="", flush=True)
                choice = tty.readline().strip().lower()

        if choice == "c":
            print(" Available prefixes:", ", ".join(PREFIXES.keys()))
            print(" Enter prefix: ", end="", flush=True)
            new_p = tty.readline().strip().lower()
            if new_p in PREFIXES:
                top_prefix = new_p
                suggestion = f"{top_prefix}: {suggested_desc}"
            print(f" Updated      : {suggestion}")
            print(" Press [Enter] to confirm or [e] to edit: ", end="", flush=True)
            choice = tty.readline().strip().lower()

        if choice == "e":
            print(f" Enter description (prefix '{top_prefix}: ' is kept, or type full '<prefix>: <desc>'): ", end="", flush=True)
            custom = tty.readline().strip()
            if custom:
                if ":" in custom and custom.split(":", 1)[0].strip().lower() in PREFIXES:
                    suggestion = custom
                else:
                    suggestion = f"{top_prefix}: {custom}"

    print(f" Approved     : {suggestion}\n")
    return suggestion


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "pre-commit"

    if mode == "prepare-commit-msg":
        msg_file = Path(sys.argv[2])
        source = sys.argv[3] if len(sys.argv) > 3 else ""
        if source in {"merge", "squash"}:
            return 0

        existing = msg_file.read_text(encoding="utf-8").strip()
        first_line = existing.splitlines()[0] if existing else ""
        has_valid_prefix = any(first_line.startswith(f"{p}: ") for p in PREFIXES)

        if SUGGESTION_FILE.exists():
            approved_msg = SUGGESTION_FILE.read_text(encoding="utf-8").strip()
            SUGGESTION_FILE.unlink(missing_ok=True)
            if approved_msg and not has_valid_prefix:
                msg_file.write_text(approved_msg + "\n", encoding="utf-8")
        return 0

    # Default: pre-commit mode
    files, diff_text = get_staged_summary()
    if not files:
        return 0

    ranked = score_categories(files, diff_text)
    approved = interactive_review(ranked, files, diff_text)
    if approved is None:
        return 1

    SUGGESTION_FILE.write_text(approved + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())