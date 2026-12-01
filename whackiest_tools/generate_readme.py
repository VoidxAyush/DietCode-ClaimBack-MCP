#!/usr/bin/env python3
"""
Personalized README Generator for GitHub Actions.
Understands repository purpose from PROBLEM_STATEMENT.md + codebase inspection,
detects project category, adapts README structure accordingly, and preserves
human-authored sections.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.request
from pathlib import Path
from typing import List, Set

ROOT = Path(__file__).resolve().parent.parent
README_PATH = ROOT / "README.md"
PROBLEM_PATH = ROOT / "PROBLEM_STATEMENT.md"

START_MARKER = "<!-- WHACKIEST-README:START -->"
END_MARKER = "<!-- WHACKIEST-README:END -->"

IGNORE_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", "uploads", "voice_clips", ".pytest_cache"}


def scan_repo() -> dict:
    """Inspect repo files, languages, dependencies, endpoints, MCP tools, and commits."""
    files: List[str] = []
    exts: Set[str] = set()
    code_blob_parts: List[str] = []

    for path in sorted(ROOT.rglob("*")):
        if any(part in IGNORE_DIRS for part in path.parts):
            continue
        if path.is_file():
            rel = str(path.relative_to(ROOT))
            files.append(rel)
            exts.add(path.suffix.lower())
            if path.suffix.lower() in {".py", ".js", ".ts", ".html", ".json", ".yml", ".yaml", ".toml"} and path.stat().st_size < 120_000:
                try:
                    code_blob_parts.append(path.read_text(encoding="utf-8", errors="ignore"))
                except OSError:
                    pass

    code_blob = "\n".join(code_blob_parts)

    deps: List[str] = []
    req_file = ROOT / "requirements.txt"
    if req_file.exists():
        for line in req_file.read_text(encoding="utf-8").splitlines():
            pkg = re.split(r"[><=~!\s]", line.strip())[0]
            if pkg and not pkg.startswith("#"):
                deps.append(pkg)

    pkg_json = ROOT / "package.json"
    if pkg_json.exists():
        try:
            pj = json.loads(pkg_json.read_text(encoding="utf-8"))
            deps.extend(list(pj.get("dependencies", {}).keys()))
        except Exception:
            pass

    api_routes = sorted(set(re.findall(r'@app\.(get|post|put|delete)\("([^"]+)"\)', code_blob)))
    mcp_tools = sorted(set(re.findall(r'@mcp\.tool\(\)\s*\ndef\s+([a-zA-Z0-9_]+)', code_blob)))

    git_log = subprocess.run(
        ["git", "log", "-n", "12", "--pretty=format:%s"],
        capture_output=True,
        text=True,
        cwd=ROOT,
    ).stdout.strip().splitlines()

    problem_text = PROBLEM_PATH.read_text(encoding="utf-8").strip() if PROBLEM_PATH.exists() else ""

    return {
        "repo_name": ROOT.name,
        "files": files,
        "extensions": sorted(exts),
        "dependencies": sorted(set(deps)),
        "api_routes": api_routes,
        "mcp_tools": mcp_tools,
        "recent_commits": git_log,
        "problem_statement": problem_text,
        "code_blob_lower": code_blob.lower(),
    }


def detect_categories(meta: dict) -> List[str]:
    """Identify one or more tailored project categories from code + problem statement."""
    text = meta["code_blob_lower"] + "\n" + meta["problem_statement"].lower()
    deps = {d.lower() for d in meta["dependencies"]}
    categories: List[str] = []

    if any(k in text for k in ("irdai", "insurance", "claim", "invoice", "payment", "transaction", "fintech", "billing")):
        categories.append("Fintech / InsurTech")
    if deps & {"torch", "scikit-learn", "tensorflow", "spacy", "presidio-analyzer", "transformers"} or ("model" in text and "predict" in text):
        categories.append("AI / NLP")
    if meta["mcp_tools"] or "fastmcp" in deps or "cli" in text or "hook" in text:
        categories.append("Developer Tool / MCP Server")
    if "fastapi" in deps or "react" in deps or "next" in deps or any(f.endswith("index.html") for f in meta["files"]):
        categories.append("Web Application")

    return categories or ["Software Project"]


def build_category_sections(categories: List[str], meta: dict) -> str:
    """Adapt README sections specifically to the detected project categories."""
    sections: List[str] = []

    if "Fintech / InsurTech" in categories:
        sections.append(
            "## Financial & Regulatory Workflow\n"
            "- **Deterministic Auditing:** Executes verifiable rule and duplicate-charge checks in code rather than relying on LLM arithmetic.\n"
            "- **Compliance & Data Protection:** Separates sensitive financial/medical records from external calls, applies local PII redaction, and enforces explicit Human-in-the-Loop (HITL) approval before any outbound escalation.\n"
            "- **Auditability & Erasure:** Maintains traceable audit records with instant deletion support for user data control."
        )

    if "AI / NLP" in categories:
        ai_pkgs = [d for d in meta["dependencies"] if d.lower() in {"spacy", "presidio-analyzer", "presidio-anonymizer", "torch", "scikit-learn", "transformers", "rapidfuzz"}]
        sections.append(
            "## AI, NLP & Privacy Pipeline\n"
            f"- **Detected Intelligence & Matching Libraries:** {', '.join(f'`{p}`' for p in ai_pkgs) or 'Custom Python pipeline'}\n"
            "- **Privacy Boundary:** Personal identifiers are scrubbed locally prior to external voice or language API invocations.\n"
            "- **Validation Strategy:** Combines deterministic rule verification with automated unit test checks (`tests/`)."
        )

    if "Developer Tool / MCP Server" in categories:
        tool_bullets = "\n".join(f"- `{t}()`" for t in meta["mcp_tools"]) or "- CLI / automation utilities under `whackiest_tools/`"
        sections.append(
            "## MCP Tools & Developer Integrations\n"
            "Exposed tool endpoints discovered directly from source code:\n"
            f"{tool_bullets}\n\n"
            "### Git Commit Classification Hook\n"
            "```bash\npython3 whackiest_tools/install_hooks.py\n```"
        )

    if "Web Application" in categories:
        route_lines = "\n".join(f"- `{m.upper()} {path}`" for m, path in meta["api_routes"][:10])
        route_block = f"\n### Discovered API Endpoints\n{route_lines}\n" if route_lines else ""
        sections.append(
            "## Web Application & API Usage\n"
            "```bash\n"
            "pip install -r requirements.txt\n"
            "uvicorn api:app --reload\n"
            "```\n"
            "Open `http://127.0.0.1:8000` in your browser.\n"
            f"{route_block}"
        )

    return "\n\n".join(sections)


def try_llm_overview(meta: dict, categories: List[str]) -> str | None:
    """Optional Gemini summary for richer narrative when GEMINI_API_KEY secret is set."""
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return None
    prompt = (
        f"Write a sharp, non-generic 2-paragraph project overview for GitHub README of '{meta['repo_name']}'. "
        f"Categories: {', '.join(categories)}. Dependencies: {', '.join(meta['dependencies'])}. "
        f"MCP Tools: {', '.join(meta['mcp_tools'])}. Problem Statement:\n{meta['problem_statement'][:2000]}\n"
        "Only mention technologies actually present in the dependencies/files."
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
    payload = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        return body["candidates"][0]["content"]["parts"][0]["text"].strip()
    except Exception:
        return None


def generate_markdown(meta: dict) -> str:
    categories = detect_categories(meta)
    llm_intro = try_llm_overview(meta, categories)

    if llm_intro:
        overview = llm_intro
    elif meta["problem_statement"]:
        lines = [l for l in meta["problem_statement"].splitlines() if not l.startswith("# ")]
        overview = "\n".join(lines).strip()
    else:
        overview = f"`{meta['repo_name']}` is a {', '.join(categories)} project built with {', '.join(meta['dependencies'][:8])}."

    top_files = [
        f for f in meta["files"]
        if f.endswith((".py", ".html", ".yml")) and not f.startswith("tests/")
    ][:12]
    structure_block = "\n".join(f"- `{f}`" for f in top_files)

    commit_lines = "\n".join(f"- `{c}`" for c in meta["recent_commits"][:8]) or "- Initial repository setup"
    deps_badges = " · ".join(f"`{d}`" for d in meta["dependencies"][:14]) or "`Python 3`"
    cat_badges = " | ".join(f"**{c}**" for c in categories)
    category_sections = build_category_sections(categories, meta)

    return (
        f"# {meta['repo_name']}\n\n"
        f"> **Detected Project Profile:** {cat_badges}\n\n"
        f"## What This Project Does\n\n{overview}\n\n"
        f"## Verified Technology Stack\n\n{deps_badges}\n\n"
        f"{category_sections}\n\n"
        f"## Repository Modules\n\n{structure_block}\n\n"
        f"## Recent Engineering Activity\n\n{commit_lines}\n"
    )


def merge_preserving_existing(generated: str) -> str:
    """Update only the managed block while preserving human-written documentation."""
    managed_block = f"{START_MARKER}\n{generated.strip()}\n{END_MARKER}"

    if not README_PATH.exists():
        return managed_block + "\n"

    existing = README_PATH.read_text(encoding="utf-8")
    if START_MARKER in existing and END_MARKER in existing:
        pattern = re.compile(re.escape(START_MARKER) + r".*?" + re.escape(END_MARKER), re.S)
        return pattern.sub(lambda _: managed_block, existing)

    preserved = existing.strip()
    if preserved:
        return (
            managed_block
            + "\n\n---\n\n## Preserved Project Notes\n\n"
            + preserved
            + "\n"
        )
    return managed_block + "\n"


def main() -> None:
    meta = scan_repo()
    generated = generate_markdown(meta)
    final_readme = merge_preserving_existing(generated)
    README_PATH.write_text(final_readme, encoding="utf-8")
    print(f"Updated {README_PATH} for categories: {', '.join(detect_categories(meta))}")


if __name__ == "__main__":
    main()
