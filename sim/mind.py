"""The mind: what Otto perceives, how he decides, and what he keeps at night.

- perceive():    builds the situation from the world (main thread)
- decide():      recalls fitting memories and asks the model for 1-3 moves (worker thread)
- consolidate(): while he sleeps, he looks back on his day: diary, what to keep,
                 what he thinks of visitors, and small changes to his own character
- fallback():    simple instincts when the model is unavailable
"""
import http.client
import json
import os
import random
import re
import select
import socket
import threading
import time
import urllib.parse
import urllib.request

from .memory import Memory
from .world import HUNGRY, MOVES, PLACES, RESTED, WORN_OUT, World, clock, period

def _ollama_url(raw: str) -> str:
    """OLLAMA_HOST may be '0.0.0.0:11434' (a listen address) or a full URL."""
    raw = raw.strip() or "127.0.0.1:11434"
    if "://" not in raw:
        raw = "http://" + raw
    return raw.replace("//0.0.0.0", "//127.0.0.1").rstrip("/")


OLLAMA = _ollama_url(os.environ.get("OLLAMA_HOST", ""))
def _keep_alive(raw):
    # Ollama wants a number of seconds (-1 = forever) or a duration like "30m";
    # a bare number sent as a string ("-1") is rejected with 400.
    raw = raw.strip() or "30m"
    try:
        return int(raw)
    except ValueError:
        return raw


KEEP_ALIVE = _keep_alive(os.environ.get("OTTO_KEEP_ALIVE", "30m"))   # -1 keeps the model loaded forever (24/7 server)
MODEL = os.environ.get("OTTO_MODEL", "qwen3:8b")
EMBED_MODEL = os.environ.get("OTTO_EMBED_MODEL", "nomic-embed-text")
NUM_CTX = 6144       # the same everywhere, or Ollama loads the model again
REVIEW_WAIT = float(os.environ.get("OTTO_REVIEW_WAIT", "300"))   # s the nightly review waits for the first brain
HERE = os.path.dirname(__file__)
CHARACTER = os.environ.get("OTTO_CHARACTER") or os.path.join(HERE, "character.md")
RECALL_SLOT = "{{RECALL}}"

SCHEMA = {
    "type": "object",
    "properties": {
        "thought": {"type": "string"},
        "moves": {
            "type": "array", "minItems": 1, "maxItems": 3,
            "items": {
                "type": "object",
                "properties": {
                    "move": {"type": "string", "enum": list(MOVES)},
                    "target": {"type": "string"},
                },
                "required": ["move", "target"],
            },
        },
        "say": {"type": "string"},
    },
    "required": ["thought", "moves", "say"],
}

NIGHT_SCHEMA = {
    "type": "object",
    "properties": {
        "diary": {"type": "string"},
        "remember": {
            "type": "array", "maxItems": 5,
            "items": {"type": "object", "properties": {
                "text": {"type": "string"},
                "importance": {"type": "integer", "minimum": 1, "maximum": 5}},
                "required": ["text", "importance"]}},
        "visitor_notes": {
            "type": "array",
            "items": {"type": "object", "properties": {
                "name": {"type": "string"}, "note": {"type": "string"}},
                "required": ["name", "note"]}},
        "likes": {"type": "array", "maxItems": 6, "items": {"type": "string"}},
        "unsure": {"type": "array", "maxItems": 4, "items": {"type": "string"}},
        "change": {"type": "string"},
        "next_goal": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "why": {"type": "string"},
                "steps": {"type": "array", "minItems": 2, "maxItems": 4, "items": {
                    "type": "object",
                    "properties": {"name": {"type": "string"},
                                   "place": {"type": "string", "enum": list(PLACES)},
                                   "cost": {"type": "integer", "minimum": 0, "maximum": 6}},
                    "required": ["name", "place", "cost"]}},
            },
            "required": ["title", "why", "steps"],
        },
    },
    "required": ["diary", "remember", "visitor_notes", "likes", "unsure", "change", "next_goal"],
}


# ---------------------------------------------------------------- brains
class Brain:
    """One Ollama server Otto can think with.

    OTTO_BRAINS lists them in order of preference, separated by commas:
        laptop=http://my-laptop:11435, this PC=http://127.0.0.1:11434
    Each entry is [name=]url[#model]. Without OTTO_BRAINS there is one brain: OLLAMA_HOST.
    Otto uses the first brain that answers, so a laptop can do the thinking while it is
    open and the always-on PC takes over when it is closed or away.
    """
    CONNECT = 4        # s to open a connection: a closed or sleeping laptop must not stall him
    UP_FOR = 30        # s a good check is trusted
    DOWN_FOR = 60      # s before a brain that failed is asked again

    def __init__(self, spec: str):
        spec = spec.strip()
        m = re.match(r"^([^=/:]+)=(.+)$", spec)
        name, spec = (m.group(1).strip(), m.group(2).strip()) if m else (None, spec)
        spec, _, model = spec.partition("#")
        self.url = _ollama_url(spec)
        self.model = model.strip() or MODEL
        host = urllib.parse.urlsplit(self.url).hostname or ""
        self.local = host in ("127.0.0.1", "localhost", "::1")
        self.name = name or ("this computer" if self.local else host)
        # A remote machine (your laptop) gets its memory back when Otto stops using it.
        self.keep_alive = KEEP_ALIVE if self.local else "30m"
        self.off = False               # switched off from the page: leave this computer alone
        self.up: bool | None = None
        self.checked = 0.0
        self.hold = 0.0                # until then a good check does not bring it back (a thought failed)
        self.error = ""
        self.lock = threading.Lock()

    def switch(self, on: bool) -> None:
        """A call that is waiting on this brain notices within half a second (_request)."""
        with self.lock:
            self.off = not on
            self.up, self.error, self.hold = None, "", 0.0    # when switched on again, ask it at once
        threading.Thread(target=self._load, args=(on,), daemon=True).start()

    def _load(self, on: bool) -> None:
        """Put Otto's models in that computer's memory, or take them out (about 7 GB)."""
        if on and not self.local:
            self._ask_to_lend()
        for path, payload in (
                ("/api/generate", {"model": self.model, "options": {"num_ctx": NUM_CTX}}),
                ("/api/generate", {"model": EMBED_MODEL}) if not on else
                ("/api/embed", {"model": EMBED_MODEL, "input": "hello"})):
            if self.off == on:                   # switched back in the meantime
                return
            payload["keep_alive"] = self.keep_alive if on else 0
            try:
                req = urllib.request.Request(self.url + path, json.dumps(payload).encode(),
                                             {"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=120) as r:
                    r.read()
            except (OSError, http.client.HTTPException):
                pass                             # away or not lending: nothing to load or free

    def _ask_to_lend(self) -> None:
        """The page's "Yes" also switches on the laptop's own switch (sim.lend)."""
        try:
            req = urllib.request.Request(self.url + "/lend/on", b"", {"X-Otto": "1"})
            with urllib.request.urlopen(req, timeout=self.CONNECT) as r:
                r.read()
        except (OSError, http.client.HTTPException):
            pass                                 # away, or plain Ollama without the gate
        self.check()

    def available(self) -> bool:
        if self.off:
            return False
        with self.lock:
            age = time.monotonic() - self.checked
            if self.up is True and age < self.UP_FOR:
                return True
            if self.up is False and age < self.DOWN_FOR:
                return False
        return self.check()

    def check(self) -> bool:
        """Ask the computer now. Also runs every few seconds for the page (Runner.watch_laptop)."""
        if self.off:
            return False
        try:
            u = urllib.parse.urlsplit(self.url)
            conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=self.CONNECT)
            try:
                conn.request("GET", "/api/tags")
                resp = conn.getresponse()
                body = resp.read()
            finally:
                conn.close()
            if resp.status != 200:         # e.g. 503 from sim.lend: lending is switched off
                try:
                    why = json.loads(body).get("error", "")
                except ValueError:
                    why = ""
                raise RuntimeError(why or f"HTTP {resp.status}")
            tags = json.loads(body)
            names = {t.get("name", "") for t in tags.get("models", [])}
            want = self.model if ":" in self.model else self.model + ":latest"
            if want not in names:
                raise RuntimeError(f"{self.model} is not downloaded there (ollama pull {self.model})")
            if time.monotonic() >= self.hold:
                self.mark(True)
        except Exception as e:
            self.mark(False, e)
        return bool(self.up)

    def mark(self, up: bool, error=None) -> None:
        with self.lock:
            self.up, self.checked = up, time.monotonic()
            self.error = "" if up else (f"{type(error).__name__}: {error}" if error else "")

    def info(self) -> dict:
        return {"name": self.name, "model": self.model, "up": self.up, "off": self.off,
                "error": self.error[:200]}


def _brains() -> list[Brain]:
    raw = os.environ.get("OTTO_BRAINS", "").strip()
    specs = [p for p in raw.split(",") if p.strip()] if raw else [OLLAMA]
    return [Brain(p) for p in specs]


BRAINS = _brains()


def describe() -> str:
    return ", then ".join(f"{b.model} on {b.name}" for b in BRAINS)


def wait_for_first(seconds: float, call: "Call | None" = None) -> bool:
    """Give the preferred brain a while to come back (used before the nightly review)."""
    if len(BRAINS) < 2:
        return True
    deadline = time.monotonic() + seconds
    while True:
        if BRAINS[0].available():
            return True
        if BRAINS[0].off or time.monotonic() >= deadline or (call and call.cancelled):
            return False
        time.sleep(min(15, max(0.0, deadline - time.monotonic())))


# ---------------------------------------------------------------- model calls
class Cancelled(Exception):
    pass


class BrainDown(Exception):
    """The server could not be reached or did not answer: try the next brain."""


class Call:
    """Lets the main thread stop a model call that a worker thread is waiting on.

    The worker checks `cancelled` every half second while it waits for the answer, then
    closes the connection, which makes Ollama stop generating and frees the CPU at once
    (used when a visitor speaks while Otto is busy with an ordinary thought).
    """
    def __init__(self):
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


def _request(brain: Brain, path: str, payload: dict, timeout: float, call: Call | None) -> dict:
    if call and call.cancelled:
        raise Cancelled()
    u = urllib.parse.urlsplit(brain.url)
    conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=Brain.CONNECT)
    try:
        try:
            conn.connect()
            conn.sock.settimeout(timeout)
            conn.request("POST", path, json.dumps(payload).encode(), {"Content-Type": "application/json"})
            # Ollama sends nothing until the answer is done, so wait for the first byte in short
            # steps (a blocking read cannot be woken from another thread on Windows).
            deadline = time.monotonic() + timeout
            while not select.select([conn.sock], [], [], 0.5)[0]:
                if call and call.cancelled:
                    raise Cancelled()
                if brain.off:
                    raise BrainDown("switched off from the page")      # _ask goes on to the next one
                if time.monotonic() > deadline:
                    raise TimeoutError(f"no answer from {brain.name} in {timeout:.0f}s")
            resp = conn.getresponse()
            body = resp.read()
        except (OSError, http.client.HTTPException) as e:     # refused, unreachable, timed out
            raise BrainDown(f"{type(e).__name__}: {e}") from e
        if resp.status == 404 or resp.status >= 500:          # model gone, server trouble
            raise BrainDown(f"HTTP {resp.status}: {body[:200]!r}")
        if resp.status != 200:
            raise RuntimeError(f"HTTP {resp.status}: {body[:200]!r}")
        return json.loads(body)
    finally:
        conn.close()        # on Cancelled this is what tells Ollama to stop


def _ask(path: str, make_payload, timeout: float, call: Call | None) -> tuple[dict, Brain]:
    """Send to the first brain that is up; if it fails on the way, go on to the next one."""
    errors = []
    for brain in BRAINS:
        if not brain.available():
            why = "switched off from the page" if brain.off else brain.error or "not reachable"
            errors.append(f"{brain.name}: {why}")
            continue
        try:
            return _request(brain, path, make_payload(brain), timeout, call), brain
        except BrainDown as e:
            brain.mark(False, e)
            brain.hold = time.monotonic() + brain.DOWN_FOR
            errors.append(f"{brain.name}: {e}")
    raise BrainDown("no brain answered (" + "; ".join(errors) + ")")


def chat(system: str, user: str, schema: dict, timeout: float = 180, temperature: float = 0.8,
         call: Call | None = None) -> tuple[dict, str]:
    def payload(brain: Brain) -> dict:
        return {
            "model": brain.model, "stream": False, "think": False, "keep_alive": brain.keep_alive,
            "format": schema, "options": {"temperature": temperature, "num_ctx": NUM_CTX},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
    out, brain = _ask("/api/chat", payload, timeout, call)
    stats = f"{out.get('eval_count', 0)} tok in {out.get('total_duration', 0) / 1e9:.1f}s"
    if len(BRAINS) > 1:
        stats += f" on {brain.name}"
    result = json.loads(out["message"]["content"])
    result["_brain"] = brain.info()
    return result, stats


def embed(texts: list[str]) -> list[list[float]] | None:
    # Every brain must use the same EMBED_MODEL, so memories compare across machines.
    try:
        out, _ = _ask("/api/embed",
                      lambda b: {"model": EMBED_MODEL, "input": texts, "keep_alive": b.keep_alive},
                      60, None)
        return out["embeddings"]
    except Exception:
        return None


# ---------------------------------------------------------------- character
def character() -> str:
    with open(CHARACTER, encoding="utf-8") as f:
        return f.read()


def rewrite_character(likes: list[str], unsure: list[str], change: str) -> None:
    """Replace only the EDITABLE part. The locked core is never touched."""
    text = character()
    marker = "<!-- EDITABLE"
    core = text[:text.index(marker)] if marker in text else text
    old_changes = re.findall(r"^- (.+)$", text.split("## How I have changed")[1], re.M) \
        if "## How I have changed" in text else []
    if change.strip():
        old_changes = (old_changes + [change.strip()])[-8:]

    def bullets(items):
        return "\n".join(f"- {i.strip()}" for i in items if i.strip()) or "- (nothing yet)"

    editable = (f"{marker}: Otto may change this part himself while he sleeps. -->\n"
                f"## Things I like\n{bullets(likes)}\n\n"
                f"## Things I am unsure about\n{bullets(unsure)}\n\n"
                f"## How I have changed\n{bullets(old_changes)}\n")
    tmp = CHARACTER + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(core + editable)
    os.replace(tmp, CHARACTER)


# ---------------------------------------------------------------- deciding
def perceive(w: World, mem: Memory, trigger: str) -> str:
    """Runs on the main thread (reads the live world). Memories are filled in later."""
    lines = [
        f"It is {clock(w.minutes)} ({period(w.minutes)}).",
        f"You are at the {w.place}: {PLACES[w.place]['desc']}.",
        f"You feel: {w.feeling()}." + (" You are not tired, so rest() is not possible now."
                                       if w.energy > RESTED else ""),
        "Open right now: " + (", ".join(p for p in PLACES if w.is_open(p) and PLACES[p].get("open")) or "no shops")
        + ". Your pantry at home always has food.",
    ]
    if period(w.minutes) == "night" or w.hour >= 21:
        lines.append("It is late. Hedgehogs sleep at night: go home and sleep() unless something important keeps you up.")
    if w.activity:
        a = w.activity
        lines.append(f"You are in the middle of: {a['move']}({a['target']}), ~{a['left']:.0f} min left.")
        lines.append("If you choose new moves, this stops. To finish it after talking, add continue().")
    else:
        lines.append("You are not doing anything right now.")
    if w.queue:
        nxt = ", ".join(f"{m.get('move')}({m.get('target', '')})" for m in w.queue)
        lines.append(f"After that you had planned: {nxt}. Your new moves will replace this plan, "
                     "so include these again if you still want to do them.")
    lines.append(w.goal_text())
    lines.append(f"You are wearing: {w.wearing()}. Your wardrobe at home: {', '.join(w.wardrobe())}.")
    lines.append(w.shop_text())
    if w.drawings:
        last = ", ".join(d["subject"] for d in w.drawings[-3:])
        lines.append(f"You have made {len(w.drawings)} drawings so far (latest: {last}); "
                     f"{len(w.unsold())} not sold yet.")
    if w.done_goals:
        lines.append("Goals you already reached: " + "; ".join(w.done_goals[-3:]) + ".")

    here = w.here()
    if here:
        lines.append("Visitors here:")
        for name in here:
            v = mem.visitor(name)
            if v and v["times"] > 1:
                note = f" You remember: {v['notes']}" if v["notes"] else ""
                lines.append(f"- {name} (you have met {v['times']} times).{note}")
            else:
                lines.append(f"- {name} (new to you)")
    else:
        lines.append("No visitors are here.")

    diary = mem.diary(1)
    if diary:
        lines.append(f"\nYour diary from last night: {diary[-1][1]}")
    lines.append(f"\nThings you remember:\n{RECALL_SLOT}")
    lines.append("\nWhat happened today so far (most recent last):")
    for minute, kind, text in mem.recent(10):
        lines.append(f"- [{clock(minute)}] {text}")

    lines.append(f"\nWHAT JUST HAPPENED: {trigger}")
    late = period(w.minutes) == "night" or w.hour >= 21
    if w.hunger < HUNGRY and w.energy > 25 and not late:
        hint = w.goal_hint() or w.shop_hint()       # last, where a small model notices it
        if hint:
            lines.append(f"\n{hint}")
    lines.append("\nNow choose your next 1-3 moves.")
    return "\n".join(lines)


# The rules never change between calls. They go in the system message right after the
# character, so the model server can reuse its cache for this whole prefix and only has
# to read the short, changing situation each time (a big win on a CPU-only machine).
RULES = "\n".join([
    "",
    "# How you live",
    "Each time something happens you see your situation and decide what to do next.",
    "",
    "Moves you know:",
    *[f"- {d}" for d in MOVES.values()],
    "",
    "Choose 1-3 moves to do in order. Moves are checked when they start, so plan "
    "them in a sensible order (walk somewhere first, then do the thing there). "
    "Use an empty target when a move needs none. "
    "'thought' is one short sentence (at most 12 words) about why you do this. "
    "'say' is what you say out loud now; use an empty string if you stay quiet. "
    "If someone just spoke to you, 'say' must answer them, even if you are about to sleep or leave "
    "(then tell them so); never leave them without a word. "
    "If a move was REFUSED, read why and do what it suggests instead of trying the same move again. "
    "Only talk about things you really did or remember; do not make things up. "
    "Resting too much makes you bored; when you feel bored, do something that matters to you, "
    "like working towards your goal. "
    "You dress however you like, now and then, for the weather, the time of day, your mood, "
    "your work or a visitor; nobody tells you what to wear.",
])


def decide(prompt: str, mem: Memory, now: float, query: str, timeout: float = 180,
           call: Call | None = None) -> dict:
    """Recall memories that fit the moment, then ask the model. Runs in a worker thread."""
    try:
        q = embed([query])
        recalled = mem.recall(q[0] if q else None, now, k=5)
        memories = "\n".join(f"- {m['text']}" for m in recalled) or "- (nothing yet)"
        plan, stats = chat(character() + RULES, prompt.replace(RECALL_SLOT, memories), SCHEMA, timeout,
                           call=call)
        plan["moves"] = [m for m in plan.get("moves", []) if isinstance(m, dict)][:3]
        if not plan["moves"]:
            return {"_error": "model chose no moves"}
        plan["_stats"] = stats
        plan["_recalled"] = [m["text"] for m in recalled]
        return plan
    except Cancelled:
        return {"_cancelled": True}
    except Exception as e:  # model missing, timeout, bad JSON...
        return {"_error": f"{type(e).__name__}: {e}"}


# ---------------------------------------------------------------- sleeping
def consolidate(mem: Memory, now: float, w: World | None = None) -> dict:
    """Look back on the day. Runs in a worker thread while Otto sleeps.

    If Otto has no goal (he reached the last one), he also picks a new one.
    """
    top, events = mem.events_since_last_sleep()
    if not events:
        return {"diary": "", "kept": [], "forgot": [], "change": ""}
    day_start = events[0][0]
    visitors = [v for v in mem.visitors_seen_since(day_start) if v]
    old = mem.recall(None, now, k=8)

    lines = ["You are falling asleep in your bed. You look back on your day.", "", "What happened:"]
    lines += [f"- [{clock(m)}] {t}" for m, _, t in events]
    if visitors:
        lines.append("\nVisitors you saw:")
        for v in visitors:
            lines.append(f"- {v['name']} (met {v['times']} times). What you thought before: {v['notes'] or 'nothing yet'}")
    if old:
        lines.append("\nOlder memories you still have:")
        lines += [f"- {m['text']}" for m in old]
    lines.append("""
Now, in your own voice:
- diary: 2-4 short sentences about your day, like a diary entry.
- remember: up to 5 things worth keeping (short, specific, first person), with importance
  1 (small detail) to 5 (something you never want to forget). Do not repeat older memories.
- visitor_notes: for each visitor above, one sentence of what you now think about them.
- likes / unsure: your updated lists of things you like and things you are unsure about.
  Keep what is still true, add what today taught you.
- change: one short sentence if today changed you a little, otherwise an empty string.
Only use what really happened above.""")
    needs_goal = w is not None and w.goal is None
    if needs_goal:
        done = "; ".join(w.done_goals[-12:])
        lines.append(
            "\nYou have no goal right now" + (f" (goals you already reached: {done})" if done else "") + ".\n"
            "next_goal: choose a NEW project you would love to finish in the next few days: making, "
            "building, growing or fixing something in Lindenhollow that is not there yet. Think of "
            "what you noticed today, what you like, or what a visitor talked about.\n"
            "A good project has steps like: get the materials at one place, make or build the parts "
            "at another, then finish it or use it where it belongs.\n"
            f"- 2-4 steps, each a piece of real work on the project, done at one of: {', '.join(PLACES)}.\n"
            "- cost: acorns for the materials that step needs (0-6); 0 when it needs none.\n"
            "- NOT a step: things you already do every day with your normal moves: drawing for Vesna, "
            "selling, foraging, earning or buying acorns, eating, sleeping, resting, talking, walking "
            "somewhere, bringing or showing something to someone, or waiting.\n"
            "- It must be something different from every goal you already reached.")
    else:
        lines.append("\nnext_goal: you already have a goal, so repeat its title and leave steps as they are.")

    # The diary is worth the better brain: give it a few minutes to come back (a laptop
    # being opened), then use whichever brain is there.
    wait_for_first(REVIEW_WAIT)
    # Long timeout: on a CPU this answer is long (diary, memories, a goal) and can take minutes.
    result, stats = chat(character(), "\n".join(lines), NIGHT_SCHEMA, timeout=600, temperature=0.6)

    kept = [r for r in result.get("remember", []) if r.get("text", "").strip()][:5]
    vecs = embed([r["text"] for r in kept]) if kept else None
    for i, r in enumerate(kept):
        mem.remember(now, r["text"].strip(), r.get("importance", 2), vecs[i] if vecs else None)
    known = {v["name"] for v in visitors}
    for vn in result.get("visitor_notes", []):
        if vn.get("name") in known and vn.get("note", "").strip():
            mem.set_visitor_note(vn["name"], vn["note"].strip())
    if result.get("diary", "").strip():
        mem.write_diary(now, result["diary"].strip())
    rewrite_character(result.get("likes", []), result.get("unsure", []), result.get("change", ""))
    forgot = mem.forget(now)
    mem.set_meta("consolidated_to", str(top))
    new_goal = result.get("next_goal") if needs_goal else None
    return {"diary": result.get("diary", ""), "kept": kept, "forgot": forgot,
            "change": result.get("change", ""), "stats": stats, "new_goal": new_goal}


# ---------------------------------------------------------------- instincts
def fallback(w: World, speakers: list[str] = ()) -> dict:
    """Simple instincts, used when the model is unavailable."""
    def go(place, then):
        if w.place == place:
            return [{"move": then, "target": "", "reason": "instinct"}]
        return [{"move": "walk_to", "target": place, "reason": "instinct"},
                {"move": then, "target": "", "reason": "instinct"}]

    here = [n for n in speakers if n in w.here()]                     # someone just spoke to him
    if here and not w.asleep:
        return {"thought": "(instinct)", "say": f"Oh, hello {here[0]}!",
                "moves": [{"move": "talk", "target": here[0], "reason": "instinct"}]}
    step = w.goal_step()
    if w.energy < WORN_OUT or (period(w.minutes) == "night" and w.energy < 95):
        moves = go("home", "sleep")
    elif w.hunger > 60:
        moves = go("bakery" if w.is_open("bakery") else "home", "eat")
    elif step and w.acorns >= step["cost"] and w.is_open(step["place"]):
        moves = go(step["place"], "work_on_goal")
    elif step and w.unsold() and w.is_open("bakery") and w.sales.get(str(w.day), 0) < 2:
        moves = go("bakery", "sell")
    elif w.shop_hint() and random.random() < 0.3:
        moves = go("bakery", "buy")
        moves[-1]["target"] = random.choice(list(w.can_buy()))
    elif step and random.random() < 0.4:
        moves = go(random.choice(["home", "pond"]), "forage")
    else:
        choice = random.choice(["draw", "pond", "read", "rest"])
        if choice == "draw":
            subject = random.choice(["the ducks", "the fountain", "a plum pie", "the oak tree"])
            moves = ([] if w.place == "studio" else
                     [{"move": "walk_to", "target": "studio", "reason": "instinct"}]) + \
                    [{"move": "draw", "target": subject, "reason": "instinct"}]
        elif choice == "read" and w.is_open("library"):
            moves = go("library", "read")
        elif choice == "pond" and w.place != "pond":
            moves = [{"move": "walk_to", "target": "pond", "reason": "instinct"},
                     {"move": "rest" if w.energy <= RESTED else "forage", "target": "", "reason": "instinct"}]
        elif w.boredom < 60 and w.energy <= RESTED:
            moves = [{"move": "rest", "target": "", "reason": "instinct"}]
        else:
            moves = go("pond", "forage")
    return {"thought": "(instinct)", "moves": moves, "say": ""}
