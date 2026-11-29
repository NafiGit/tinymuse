"""Markdown memory with a full-text index.

Facts are appended to a dated log (memory/2026-11-28.md). Search uses
SQLite FTS5 with BM25 ranking over every memory file, re-indexed on write.
"""
import re
import sqlite3
import time
from datetime import date
from pathlib import Path


class Memory:
    def __init__(self, home: Path):
        self.dir = home / "memory"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(home / "memory.db", check_same_thread=False)
        self.db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS mem USING fts5(path, line, text, tokenize='porter')")
        self.reindex()

    def files(self):
        return sorted(self.dir.rglob("*.md")) + [p for p in [self.dir.parent / "MEMORY.md"] if p.exists()]

    def reindex(self):
        self.db.execute("DELETE FROM mem")
        for f in self.files():
            self.index_file(f, commit=False)
        self.db.commit()

    def index_file(self, f: Path, commit=True):
        """Re-index one file only. Writes touch one dated log, so this stays fast."""
        rel = str(f.relative_to(self.dir.parent))
        self.db.execute("DELETE FROM mem WHERE path = ?", (rel,))
        self.db.executemany("INSERT INTO mem VALUES (?,?,?)",
                            [(rel, i, line) for i, line in enumerate(f.read_text().splitlines(), 1) if line.strip()])
        if commit:
            self.db.commit()

    def write(self, fact: str, kind="fact"):
        fact = " ".join(fact.split())
        if not fact:
            return "nothing to save"
        log = self.dir / f"{date.today():%Y-%m-%d}.md"
        if not log.exists():
            log.write_text(f"# {date.today():%Y-%m-%d}\n\n")
        if f"] {fact}\n" in log.read_text():
            return f"already saved in {log.relative_to(self.dir.parent)}"
        with log.open("a") as fh:
            fh.write(f"- [{kind}] {fact}\n")
        self.index_file(log)
        return f"saved to {log.relative_to(self.dir.parent)}"

    def search(self, query: str, k=5):
        t0 = time.perf_counter()
        terms = [t for t in re.findall(r"\w+", query.lower()) if len(t) > 2]
        if not terms:
            return [], 0.0
        q = " OR ".join(f'"{t}"' for t in terms)
        rows = self.db.execute(
            "SELECT path, line, text FROM mem WHERE mem MATCH ? ORDER BY bm25(mem) LIMIT ?", (q, k)).fetchall()
        ms = (time.perf_counter() - t0) * 1000
        return [{"cite": f"{p}#L{l}", "text": t} for p, l, t in rows], ms
