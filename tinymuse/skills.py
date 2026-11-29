"""Skills are markdown playbooks with a one-line description on top.
The agent searches descriptions, then reads the full file it picks."""
import re
from pathlib import Path


def stems(text):
    # crude stemming: "tracking", "tracked", "track" all become "track"
    return {w[:5] for w in re.findall(r"[a-z]{3,}", text.lower())}


def search(folder: Path, query: str, k=3):
    words = stems(query)
    scored = []
    for f in sorted(folder.glob("*/SKILL.md")):
        text = f.read_text()
        desc = text.splitlines()[0] if text else ""
        score = len(words & stems(text))
        if score:
            scored.append((score, f.parent.name, desc, text))
    scored.sort(reverse=True)
    if not scored:
        return "no skill matched"
    best = scored[0]
    others = ", ".join(s[1] for s in scored[1:k])
    return f"Best match: {best[1]}\n\n{best[3]}\n\nOther candidates: {others or 'none'}"
