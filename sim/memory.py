"""Memory (SQLite).

- events:    everything that happened, raw (short-term)
- memories:  what Otto chose to keep while sleeping, with importance; they fade
- diary:     one entry per night
- visitors:  who he has met and what he thinks of them

Safe to use from the worker thread too: one connection guarded by a lock.
"""
import json
import math
import sqlite3
import threading

DAY = 1440


class Memory:
    def __init__(self, path: str):
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        with self.lock:
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY, minute REAL, kind TEXT, text TEXT);
                CREATE TABLE IF NOT EXISTS visitors (
                    name TEXT PRIMARY KEY, first_seen REAL, last_seen REAL,
                    times INTEGER DEFAULT 0, last_said TEXT, notes TEXT DEFAULT '');
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY, minute REAL, text TEXT,
                    importance INTEGER, emb TEXT);
                CREATE TABLE IF NOT EXISTS diary (minute REAL, text TEXT);
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
            """)

    def _q(self, sql: str, args=()) -> list:
        with self.lock:
            cur = self.db.execute(sql, args)
            rows = cur.fetchall()
            self.db.commit()
            return rows

    # ---------- raw events ----------
    def log(self, minute: float, kind: str, text: str) -> None:
        self._q("INSERT INTO events (minute, kind, text) VALUES (?,?,?)", (minute, kind, text))

    def finished_steps(self) -> list[str]:
        """Names of all goal steps he ever finished, from his event log."""
        with self.lock:
            rows = self.db.execute("select text from events where text like 'GOAL step done: %' order by id").fetchall()
        return [t[len("GOAL step done: "):].split(". Next: ")[0] for (t,) in rows]

    def recent(self, n: int = 10) -> list[tuple[float, str, str]]:
        return self._q("SELECT minute, kind, text FROM events ORDER BY id DESC LIMIT ?", (n,))[::-1]

    def events_since_last_sleep(self, limit: int = 150) -> tuple[int, list]:
        last = int(self.get_meta("consolidated_to", "0"))
        rows = self._q("SELECT id, minute, kind, text FROM events WHERE id > ? ORDER BY id", (last,))
        top = rows[-1][0] if rows else last
        return top, [r[1:] for r in rows[-limit:]]

    # ---------- meta ----------
    def get_meta(self, key: str, default: str = "") -> str:
        rows = self._q("SELECT value FROM meta WHERE key = ?", (key,))
        return rows[0][0] if rows else default

    def set_meta(self, key: str, value: str) -> None:
        self._q("INSERT INTO meta (key, value) VALUES (?,?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    # ---------- visitors ----------
    def visitor_spoke(self, name: str, minute: float, text: str) -> None:
        self._q("""
            INSERT INTO visitors (name, first_seen, last_seen, times, last_said) VALUES (?,?,?,1,?)
            ON CONFLICT(name) DO UPDATE SET
                times = times + CASE WHEN ? - last_seen > 120 THEN 1 ELSE 0 END,
                last_seen = excluded.last_seen, last_said = excluded.last_said
        """, (name, minute, minute, text, minute))

    def visitor(self, name: str) -> dict | None:
        rows = self._q("SELECT name, first_seen, last_seen, times, last_said, notes "
                       "FROM visitors WHERE name = ?", (name,))
        if not rows:
            return None
        return dict(zip(("name", "first_seen", "last_seen", "times", "last_said", "notes"), rows[0]))

    def visitors_seen_since(self, minute: float) -> list[dict]:
        rows = self._q("SELECT name FROM visitors WHERE last_seen >= ?", (minute,))
        return [self.visitor(r[0]) for r in rows]

    def set_visitor_note(self, name: str, note: str) -> None:
        self._q("UPDATE visitors SET notes = ? WHERE name = ?", (note[:300], name))

    # ---------- long-term memories ----------
    def remember(self, minute: float, text: str, importance: int, emb: list[float] | None) -> None:
        self._q("INSERT INTO memories (minute, text, importance, emb) VALUES (?,?,?,?)",
                (minute, text, max(1, min(5, int(importance))), json.dumps(emb) if emb else None))

    def all_memories(self) -> list[dict]:
        rows = self._q("SELECT id, minute, text, importance, emb FROM memories ORDER BY minute")
        return [{"id": i, "minute": m, "text": t, "importance": imp,
                 "emb": json.loads(e) if e else None} for i, m, t, imp, e in rows]

    def strength(self, mem: dict, now: float) -> float:
        """Importance 5 lasts ~10 days, importance 1 about 2 days."""
        return mem["importance"] * 2 - (now - mem["minute"]) / DAY

    def forget(self, now: float) -> list[str]:
        gone = [m for m in self.all_memories() if self.strength(m, now) <= 0]
        for m in gone:
            self._q("DELETE FROM memories WHERE id = ?", (m["id"],))
        return [m["text"] for m in gone]

    def recall(self, query_emb: list[float] | None, now: float, k: int = 5) -> list[dict]:
        mems = self.all_memories()
        if not mems:
            return []

        def score(m):
            fresh = max(0.0, self.strength(m, now)) / 10
            if query_emb and m["emb"]:
                return cosine(query_emb, m["emb"]) + 0.3 * fresh
            return fresh
        return sorted(mems, key=score, reverse=True)[:k]

    # ---------- diary ----------
    def write_diary(self, minute: float, text: str) -> None:
        self._q("INSERT INTO diary (minute, text) VALUES (?,?)", (minute, text))

    def diary(self, n: int = 3) -> list[tuple[float, str]]:
        return self._q("SELECT minute, text FROM diary ORDER BY minute DESC LIMIT ?", (n,))[::-1]


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0
