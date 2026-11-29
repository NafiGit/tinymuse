"""Build the system prompt from small files the agent and the user can edit.

AGENTS.md  how to work here (conventions, lessons)
SOUL.md    persona and tone
USER.md    who the user is
MEMORY.md  curated long-term facts
"""
from datetime import datetime
from pathlib import Path

FILES = ["AGENTS.md", "SOUL.md", "USER.md", "MEMORY.md"]
MAX_CHARS = 6000  # per file; long files get the middle cut, not the ends


def clip(text, limit=MAX_CHARS):
    if len(text) <= limit:
        return text
    half = limit // 2
    return text[:half] + f"\n[... {len(text) - limit} chars omitted ...]\n" + text[-half:]


def build_system_prompt(home: Path, base_rules: str, tz="Asia/Kolkata"):
    parts = [base_rules.strip()]
    for name in FILES:
        p = home / name
        if p.exists():
            parts.append(f"<file name=\"{name}\">\n{clip(p.read_text())}\n</file>")
    parts.append(f"Current time: {datetime.now():%a %Y-%m-%d %H:%M} ({tz})")
    return "\n\n".join(parts)
