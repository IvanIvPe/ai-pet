"""The world: clock, places, needs and activities. No LLM in here.

The world ticks on its own. The mind only proposes moves; the world
decides whether they are possible and how long they take.
"""
import json
import math
import os
from dataclasses import asdict, dataclass, field

PLACES = {
    "home":    {"pos": (0, 0),   "desc": "your little burrow under the oak, with a soft bed and a pantry", "tags": {"bed", "food"}},
    "bakery":  {"pos": (6, 2),   "desc": "a warm bakery run by old Vesna, smells of plum pies", "tags": {"food"}, "open": (7, 20)},
    "square":  {"pos": (4, 6),   "desc": "the town square with a fountain and benches", "tags": {"bench"}},
    "studio":  {"pos": (-3, 5),  "desc": "a tiny studio with paper, crayons and a crooked easel", "tags": {"paper"}},
    "pond":    {"pos": (-5, -3), "desc": "a quiet pond with reeds and grumpy ducks", "tags": {"bench"}},
    "library": {"pos": (8, 8),   "desc": "a small library full of old picture books", "tags": {"books"}, "open": (9, 18)},
}

MOVES = {
    "walk_to": "walk_to(place): go somewhere. Places: " + ", ".join(PLACES),
    "eat":     "eat(): eat something. Only at home or at the bakery while it is open (07-20).",
    "sleep":   "sleep(): sleep until rested. Only at home (or anywhere if exhausted).",
    "draw":    "draw(subject): draw something. Only at the studio.",
    "read":    "read(topic): read a picture book. Only at the library while it is open (09-18).",
    "talk":    "talk(person): talk with a visitor who is here. Put your words in 'say'.",
    "rest":    "rest(): sit down and rest for a while. Anywhere.",
    "continue": "continue(): go back to what you were doing before you were interrupted.",
}

WALK_SPEED = 0.25          # map units per game minute
VISITOR_STAYS = 20         # game minutes a visitor counts as "here" after speaking
START_MINUTE = 8 * 60      # day 1, 08:00


def clock(minutes: float) -> str:
    m = int(minutes)
    return f"Day {m // 1440 + 1}, {(m % 1440) // 60:02d}:{m % 60:02d}"


def period(minutes: float) -> str:
    h = (int(minutes) % 1440) // 60
    if 5 <= h < 11:
        return "morning"
    if 11 <= h < 17:
        return "afternoon"
    if 17 <= h < 21:
        return "evening"
    return "night"


def clamp(v: float) -> float:
    return max(0.0, min(100.0, v))


@dataclass
class World:
    minutes: float = START_MINUTE
    place: str = "home"
    hunger: float = 30.0
    energy: float = 80.0
    joy: float = 55.0
    activity: dict | None = None            # {"move", "target", "left", "reason"}
    queue: list = field(default_factory=list)
    visitors: dict = field(default_factory=dict)   # name -> minute last spoke
    drawings: list = field(default_factory=list)
    flags: dict = field(default_factory=dict)      # need alarms already raised
    paused: dict | None = None                     # activity interrupted by a new plan

    # ---------- queries ----------
    @property
    def hour(self) -> int:
        return (int(self.minutes) % 1440) // 60

    def is_open(self, place: str) -> bool:
        hours = PLACES[place].get("open")
        return hours is None or hours[0] <= self.hour < hours[1]

    def here(self) -> list[str]:
        return [n for n, t in self.visitors.items() if self.minutes - t <= VISITOR_STAYS]

    @property
    def asleep(self) -> bool:
        return bool(self.activity and self.activity["move"] == "sleep")

    def feeling(self) -> str:
        def word(v, low, high):
            return low if v < 35 else high if v > 70 else "okay"
        return (f"hunger {self.hunger:.0f}/100 ({word(100 - self.hunger, 'very hungry', 'full')}), "
                f"energy {self.energy:.0f}/100 ({word(self.energy, 'tired', 'lively')}), "
                f"joy {self.joy:.0f}/100 ({word(self.joy, 'gloomy', 'happy')})")

    # ---------- acting ----------
    def check(self, move: str, target: str) -> str | None:
        """Return why a move is impossible right now, or None if it is fine."""
        tags = PLACES[self.place]["tags"]
        if move not in MOVES:
            return f"there is no move called {move}"
        if move == "walk_to":
            if target not in PLACES:
                return f"there is no place called '{target}'"
            if target == self.place:
                return f"you are already at the {target}"
        if move == "eat":
            if "food" not in tags or not self.is_open(self.place):
                return "there is no food here right now"
            if self.hunger < 15:
                return "you are too full to eat"
        if move == "sleep" and "bed" not in tags and self.energy > 10:
            return "your bed is at home"
        if move == "draw" and "paper" not in tags:
            return "your paper and crayons are at the studio"
        if move == "read" and ("books" not in tags or not self.is_open(self.place)):
            return "there are no books to read here right now"
        if move == "talk" and target not in self.here():
            return f"{target or 'nobody'} is not here"
        if move == "continue":
            if not self.paused:
                return "you were not interrupted in anything"
            p = self.paused
            if p["move"] != "walk_to" and p.get("at") != self.place:
                return f"you left the {p.get('at')}, so you cannot go back to {p['move']}() here"
        return None

    def start(self, move: str, target: str = "", reason: str = "") -> tuple[bool, str]:
        problem = self.check(move, target)
        if problem:
            return False, f"could not {move}({target}): {problem}"
        if move == "continue":
            a, self.paused = self.paused, None
            self.queue += a.pop("then", [])
            self.activity = a
            return True, f"went back to {a['move']}({a['target']}), ~{a['left']:.0f} min left"
        if move == "walk_to":
            (x1, y1), (x2, y2) = PLACES[self.place]["pos"], PLACES[target]["pos"]
            left = math.dist((x1, y1), (x2, y2)) / WALK_SPEED
        elif move == "sleep":
            left = max(60.0, (100 - self.energy) / 0.25)
            if self.hour >= 21 or self.hour < 6:          # at night, sleep until 07:00
                left = max(left, (7 * 60 - self.minutes % 1440) % 1440)
        else:
            left = {"eat": 15, "draw": 45, "read": 30, "talk": 3, "rest": 20}[move]
        self.activity = {"move": move, "target": target, "left": left, "total": left, "reason": reason}
        if move == "walk_to":
            self.activity["from"] = self.place
        return True, f"started {move}({target}) for ~{left:.0f} min"

    def plan(self, moves: list[dict]) -> list[str]:
        """Replace the queue with new moves and start the first one."""
        if self.activity:
            # remember where it happened and the rest of the old plan too
            self.paused = dict(self.activity, then=self.queue, at=self.place)
        self.queue = [m for m in moves]
        self.activity = None
        return self._next()

    def interrupt(self) -> None:
        self.activity, self.queue = None, []

    def _next(self) -> list[str]:
        events = []
        while self.queue and not self.activity:
            m = self.queue.pop(0)
            ok, msg = self.start(m.get("move", ""), m.get("target", ""), m.get("reason", ""))
            events.append(msg if ok else "REFUSED " + msg)
        return events

    def _finish(self, a: dict) -> str:
        move, target = a["move"], a["target"]
        if move == "walk_to":
            self.place = target
            return f"arrived at the {target}"
        if move == "eat":
            self.hunger = clamp(self.hunger - 55)
            self.joy = clamp(self.joy + 5)
            return f"finished eating at the {self.place}"
        if move == "draw":
            self.drawings.append({"subject": target or "something", "when": clock(self.minutes)})
            self.joy = clamp(self.joy + 12)
            self.energy = clamp(self.energy - 4)
            return f"finished a drawing of {target or 'something'} (drawing #{len(self.drawings)})"
        if move == "read":
            self.joy = clamp(self.joy + 8)
            return f"finished reading about {target or 'something'}"
        if move == "talk":
            self.joy = clamp(self.joy + 6)
            return f"finished talking with {target}"
        if move == "rest":
            return "finished resting"
        if move == "sleep":
            return "woke up"
        return f"finished {move}"

    # ---------- time ----------
    def step(self, dt: float, hold: bool = False) -> list[str]:
        """Advance the world by dt game minutes. Returns events that happened.

        hold=True: Otto has stopped to think. Time and needs move on, but his
        current activity makes no progress, so his plan still fits when it arrives.
        """
        events: list[str] = []
        self.minutes += dt
        a = self.activity
        if a and a["move"] == "sleep":
            self.hunger = clamp(self.hunger + 0.04 * dt)
            self.energy = clamp(self.energy + 0.25 * dt)
        else:
            self.hunger = clamp(self.hunger + 0.11 * dt)
            resting = bool(a and a["move"] == "rest")
            self.energy = clamp(self.energy + (0.05 if resting else -0.08) * dt)
            self.joy = clamp(self.joy + (50 - self.joy) * 0.005 * dt - (0.05 * dt if self.hunger > 85 else 0))

        if a and not hold:
            a["left"] -= dt
            if a["left"] <= 0:
                self.activity = None
                events.append(self._finish(a))
                events += self._next()

        for name, cond in (("hungry", self.hunger >= 80), ("exhausted", self.energy <= 15)):
            if cond and not self.flags.get(name):
                self.flags[name] = True
                events.append(f"NEED you feel {name}")
            elif not cond:
                self.flags[name] = False
        return events

    def position(self) -> tuple[float, float]:
        """Where Otto is on the map right now (between places while walking)."""
        a = self.activity
        if self.paused and self.paused["move"] == "walk_to" and (not a or a["move"] == "talk"):
            a = self.paused                      # stopped on the road to chat
        if a and a["move"] == "walk_to" and "from" in a:
            (x1, y1), (x2, y2) = PLACES[a["from"]]["pos"], PLACES[a["target"]]["pos"]
            t = 1 - max(0.0, a["left"]) / max(a.get("total", 1), 1e-6)
            return x1 + (x2 - x1) * t, y1 + (y2 - y1) * t
        return PLACES[self.place]["pos"]

    def snapshot(self) -> dict:
        a = self.activity
        return {
            "minutes": self.minutes, "clock": clock(self.minutes), "period": period(self.minutes),
            "hour": (self.minutes % 1440) / 60, "place": self.place, "pos": self.position(),
            "hunger": round(self.hunger), "energy": round(self.energy), "joy": round(self.joy),
            "activity": {"move": a["move"], "target": a["target"], "left": round(a["left"])} if a else None,
            "here": self.here(), "drawings": self.drawings[-6:], "n_drawings": len(self.drawings),
            "open": {p: self.is_open(p) for p in PLACES},
        }

    # ---------- persistence ----------
    def save(self, path: str) -> None:
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(asdict(self), f, indent=1)
        os.replace(tmp, path)

    @classmethod
    def load(cls, path: str) -> "World":
        if not os.path.exists(path):
            return cls()
        with open(path) as f:
            return cls(**json.load(f))
