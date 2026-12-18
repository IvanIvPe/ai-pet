"""The world: clock, places, needs and activities. No LLM in here.

The world ticks on its own. The mind only proposes moves; the world
decides whether they are possible and how long they take.
"""
import json
import math
import os
import random
import re
from dataclasses import asdict, dataclass, field

PLACES = {
    "home":    {"pos": (0, 0),   "desc": "your little burrow under the oak, with a soft bed and a pantry", "tags": {"bed", "food"}},
    "bakery":  {"pos": (6, 2),   "desc": "a warm bakery run by old Vesna, smells of plum pies", "tags": {"food"}, "open": (7, 20)},
    "square":  {"pos": (4, 6),   "desc": "the town square with a fountain and benches", "tags": {"bench"}},
    "studio":  {"pos": (-3, 5),  "desc": "a tiny studio with paper, crayons and a crooked easel", "tags": {"paper"}},
    "pond":    {"pos": (-5, -3), "desc": "a quiet pond with reeds and grumpy ducks", "tags": {"bench"}},
    "library": {"pos": (8, 8),   "desc": "a small library full of old picture books", "tags": {"books"}, "open": (9, 18)},
}

HUNGRY = 80          # hunger from here on: he notices it, and food comes before every other plan
RESTED = 60          # above this energy he is not tired, and rest() is refused
WORN_OUT = 25        # below this he may go to bed at any hour
BEDTIME = 19         # otherwise the bed waits until this hour

MOVES = {
    "walk_to": "walk_to(place): go somewhere. Places: " + ", ".join(PLACES),
    "eat":     "eat(): eat something. Only at home or at the bakery while it is open (07-20).",
    "sleep":   "sleep(): sleep until rested. Only at home, and only from 19:00 on "
               "(earlier only if your energy is below 25).",
    "draw":    "draw(subject): draw something. Only at the studio.",
    "read":    "read(topic): read a picture book. Only at the library while it is open (09-18).",
    "talk":    "talk(person): talk with a visitor who is here (only names under 'Visitors here'; not Vesna). Put your words in 'say'.",
    "rest":    "rest(): sit down for 20 minutes and get some energy back. Anywhere, but only when "
               "your energy is 60 or less.",
    "sell":    "sell(): sell your newest unsold drawing to Vesna at the bakery while it is open (3 acorns, she buys at most 2 a day).",
    "forage":  "forage(): look for acorns under the oak at home or in the reeds by the pond (you may find 0-2).",
    "work_on_goal": "work_on_goal(): do the next step of your goal. Needs the acorns for that step, at the right place.",
    "continue": "continue(): go back to what you were doing before you were interrupted.",
    "dress":   "dress(clothes): put on or take off clothes from your wardrobe. Only at home. "
               "Name one or more things, e.g. 'straw hat, red scarf'; naming something you already "
               "wear takes it off; 'nothing' takes everything off.",
    "buy":     "buy(thing): buy something for yourself at Vesna's shop in the bakery while it is open (07-20). "
               "Only things she has today.",
}

# Otto's wardrobe at home: item -> slot. One item per slot; the web view draws each one.
WARDROBE = {
    "beret": "head", "straw hat": "head", "knitted beanie": "head", "flower crown": "head", "top hat": "head",
    "red scarf": "neck", "blue scarf": "neck", "bow tie": "neck",
    "round glasses": "face",
    "painter's apron": "body",
}

# What Vesna sells besides food. Clothes join his wardrobe and things stand in his yard for
# good (the web view draws each one); treats are gone once he has had them.
SHOP_CLOTHES = {                      # item -> (price, slot)
    "wizard hat": (12, "head"), "golden crown": (25, "head"), "green scarf": (7, "neck"),
    "sunglasses": (9, "face"), "yellow vest": (15, "body"),
}
SHOP_THINGS = {                       # item -> price
    "garden gnome": 8, "flower pots": 6, "toy windmill": 12, "stone birdbath": 10,
    "string lights": 14, "stone hedgehog statue": 20,
}
SHOP_TREATS = {                       # item -> (price, hunger it takes away, joy)
    "cinnamon bun": (2, 20, 8), "hot chocolate": (2, 8, 10), "acorn cake": (4, 35, 14),
    "bag of duck food": (2, 0, 12),
}
PRICES = {**{i: p for i, (p, _) in SHOP_CLOTHES.items()}, **SHOP_THINGS,
          **{i: t[0] for i, t in SHOP_TREATS.items()}}
BUYS_PER_DAY = 2                      # so that savings last and every day can bring something


def named_in(target: str, items) -> str | None:
    """The item a target names: "the gnome" is the garden gnome. None if it names none."""
    t = target.lower().replace("\u2019", "'")
    words = set(re.findall(r"[a-z']+", t))
    return (next((i for i in items if i in t), None)
            or next((i for i in items if i.split()[-1] in words), None))


def clothes_named(target: str, wardrobe=WARDROBE) -> list[str] | None:
    """The wardrobe items a dress() target names. [] means 'nothing'; None means none matched."""
    t = target.lower().replace("’", "'")
    if re.search(r"\b(nothing|undress|everything off|take (it all|everything) off)\b", t):
        return []
    found = [item for item in wardrobe if item in t]
    if not found:          # "my scarf", "a hat": the first item whose last word is named
        words = set(re.findall(r"[a-z']+", t))
        found = [next(i for i in wardrobe if i.split()[-1] == w)
                 for w in words if any(i.split()[-1] == w for i in wardrobe)]
    return found or None

SALES_PER_DAY = 2
SALE_PRICE = 3

BOAT_GOAL = {
    "key": "boat",
    "title": "build a little boat and sail to the tiny islet in the middle of the pond",
    "why": "you have always wondered what is on the islet",
    "steps": [
        {"name": "buy planks from Vesna's woodshed", "place": "bakery", "cost": 6, "minutes": 30},
        {"name": "build the hull", "place": "studio", "cost": 3, "minutes": 90},
        {"name": "sew a little sail", "place": "studio", "cost": 4, "minutes": 60},
        {"name": "launch the boat and sail to the islet", "place": "pond", "cost": 0, "minutes": 40},
    ],
    "step": 0,
}

# Used when the goal Otto picks at night is not a real project (see goal_problem).
FALLBACK_GOALS = [
    {"key": "garden", "title": "plant a little vegetable garden behind your house",
     "why": "you would love to grow your own carrots", "steps": [
         {"name": "buy seeds and a small spade at the bakery's market stall", "place": "bakery", "cost": 4},
         {"name": "dig the beds behind the house", "place": "home", "cost": 0},
         {"name": "build a little fence around the beds", "place": "home", "cost": 5},
         {"name": "plant the seeds and water them", "place": "home", "cost": 0}]},
    {"key": "bench", "title": "build a bench by the pond to watch the ducks from",
     "why": "your legs get tired watching the ducks", "steps": [
         {"name": "sketch plans for the bench", "place": "studio", "cost": 0},
         {"name": "buy wood from Vesna's woodshed", "place": "bakery", "cost": 6},
         {"name": "build the bench by the pond", "place": "pond", "cost": 2}]},
    {"key": "kite", "title": "make a kite and fly it over the square",
     "why": "the wind on the square looks perfect for it", "steps": [
         {"name": "buy paper and string", "place": "bakery", "cost": 3},
         {"name": "build the kite frame and paint it", "place": "studio", "cost": 2},
         {"name": "fly the kite over the square", "place": "square", "cost": 0}]},
    {"key": "birdhouse", "title": "build a birdhouse for the old oak",
     "why": "the robins have nowhere warm to stay", "steps": [
         {"name": "buy thin boards from Vesna's woodshed", "place": "bakery", "cost": 4},
         {"name": "saw and paint the birdhouse", "place": "studio", "cost": 2},
         {"name": "hang the birdhouse in the oak", "place": "home", "cost": 0}]},
    {"key": "storybook", "title": "make a picture book about Lindenhollow",
     "why": "the library has no book about your own town", "steps": [
         {"name": "study how picture books are made", "place": "library", "cost": 0},
         {"name": "buy thick paper and thread", "place": "bakery", "cost": 4},
         {"name": "paint the pages and sew the book", "place": "studio", "cost": 2},
         {"name": "put the book on the library shelf", "place": "library", "cost": 0}]},
    {"key": "swing", "title": "hang a swing from the big oak branch",
     "why": "you want to feel like you are flying", "steps": [
         {"name": "buy strong rope and a plank", "place": "bakery", "cost": 5},
         {"name": "sand and paint the seat", "place": "studio", "cost": 1},
         {"name": "tie the swing to the oak", "place": "home", "cost": 0}]},
    # bigger projects, for when he has savings
    {"key": "treehouse", "title": "build a treehouse in the old oak",
     "why": "you want to see the whole town from above", "steps": [
         {"name": "buy a stack of boards from Vesna's woodshed", "place": "bakery", "cost": 15},
         {"name": "cut the walls and the round window", "place": "studio", "cost": 5},
         {"name": "build the treehouse in the oak", "place": "home", "cost": 5},
         {"name": "hang a rope ladder and move in some cushions", "place": "home", "cost": 5}]},
    {"key": "telescope", "title": "make a telescope to look at the stars",
     "why": "you wonder what the stars look like up close", "steps": [
         {"name": "study the stars in an old picture book", "place": "library", "cost": 0},
         {"name": "buy two glass lenses", "place": "bakery", "cost": 14},
         {"name": "make the tube and the stand", "place": "studio", "cost": 6}]},
    {"key": "theatre", "title": "make a puppet theatre for the square",
     "why": "Lindenhollow has never had a show", "steps": [
         {"name": "buy cloth, buttons and wood", "place": "bakery", "cost": 12},
         {"name": "sew the puppets", "place": "studio", "cost": 4},
         {"name": "paint the stage", "place": "studio", "cost": 4},
         {"name": "open the curtain for the first time", "place": "square", "cost": 0}]},
    {"key": "weathervane", "title": "make a weathervane shaped like a duck",
     "why": "you want to know where the wind comes from", "steps": [
         {"name": "buy a sheet of copper", "place": "bakery", "cost": 10},
         {"name": "cut and polish the copper duck", "place": "studio", "cost": 3},
         {"name": "fix it to your roof", "place": "home", "cost": 0}]},
]

# What finished goal steps can add to his boat; the web view draws each one.
BOAT_UPGRADES = {"paint": r"paint|colou?r", "lights": r"light|lamp|lantern", "windows": r"window|porthole",
                 "name": r"\bname|letter", "flag": r"flag|banner"}
GETTING = re.compile(r"^\s*(get|buy|find|fetch|collect|gather|choose|pick|plan|sketch|design)\b", re.I)

# A goal step must be a piece of a project, not something Otto already does with his
# everyday moves: the model tends to turn "draw, sell to Vesna, wait" into a goal, and
# those steps never get done because he simply uses draw()/sell() instead.
CHORE_STEP = re.compile(
    r"\b(sell\w*|sold|forag\w*|acorns?|money|earn\w*|eat\w*|sleep\w*|nap|rest|talk\w*|chat\w*|"
    r"wait\w*|walk\w*|go to|bring\w*|show\w*|give|visit\w*)\b|^\s*(draw|read)\b", re.I)


_SMALL_WORDS = {"a", "an", "the", "and", "to", "of", "in", "on", "at", "by", "for", "with", "my", "your",
                "little", "small", "new", "again", "it", "some",
                # verbs any project shares: compare what is made, not how
                "build", "make", "get", "go", "do", "plant", "grow", "fix", "sail", "fly", "paint",
                "create", "hang", "put", "set", "up", "decorate", "improve", "repair",
                # and adjectives that say nothing about what it is
                "wooden", "wood", "big", "tiny", "cozy", "nice", "beautiful", "pretty", "special", "colorful"}
_SAME_THING = {"seat": "bench", "chair": "bench", "lamp": "light", "lantern": "light", "signpost": "sign",
               "sailboat": "boat", "raft": "boat", "birdhouse": "birdhouse", "nestbox": "birdhouse"}
_IMPROVES = re.compile(r"\b(fix|decorat|improv|repair|paint|add|upgrad)", re.I)


def _things(text: str) -> list[str]:
    found = (w.rstrip("s") for w in re.findall(r"[a-z]+", text.lower()) if w not in _SMALL_WORDS)
    return [_SAME_THING.get(w, w) for w in found]


def goal_problem(title: str, steps: list[dict], done: list[str] = ()) -> str | None:
    """Why a proposed goal is not a real project, or None if it is fine."""
    if not title.strip():
        return "it has no title"
    things = _things(title)
    new = set(things)
    for old in done:
        old_things = _things(old)
        old_w = set(old_things)
        same = len(new & old_w)
        # The first thing named is what gets made: a second bench is a repeat wherever it
        # stands. Working on something he already has ("decorate my boat") is not.
        again = bool(things and old_things) and things[0] == old_things[0] and not _IMPROVES.search(title)
        if again or (new and new == old_w) or (same >= 2 and same / min(len(new), len(old_w)) >= 0.6):
            return f"it is the same as a goal already reached ({old})"
    if len(steps) < 2:
        return "it needs at least 2 steps"
    chores = [s["name"] for s in steps if CHORE_STEP.search(s.get("name", ""))]
    if chores:
        return "these steps are everyday moves, not project work: " + "; ".join(chores)
    return None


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
    boredom: float = 20.0
    acorns: int = 2
    goal: dict | None = field(default_factory=lambda: json.loads(json.dumps(BOAT_GOAL)))
    done_goals: list = field(default_factory=list)  # titles of finished goals
    built: list = field(default_factory=list)       # things that now exist in the world ("boat")
    sales: dict = field(default_factory=dict)       # day -> drawings sold to Vesna
    gifts: dict = field(default_factory=dict)       # visitor -> last day they gave an acorn
    upgrades: list = field(default_factory=list)    # what he added to his boat ("paint", "lights")
    outfit: dict = field(default_factory=lambda: {"head": "beret"})   # slot -> item he wears
    owned: list = field(default_factory=list)       # clothes and things he bought, oldest first
    bought: dict = field(default_factory=dict)      # today -> what he bought today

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
    def day(self) -> int:
        return int(self.minutes) // 1440 + 1

    def goal_step(self) -> dict | None:
        if not self.goal or self.goal["step"] >= len(self.goal["steps"]):
            return None
        return self.goal["steps"][self.goal["step"]]

    def goal_text(self) -> str:
        step = self.goal_step()
        if not step:
            return "You have no goal right now."
        g = self.goal
        cost = f"needs {step['cost']} acorns" if step["cost"] else "costs nothing"
        # Small models misjudge "3 >= 4", so say the conclusion outright.
        missing = step["cost"] - self.acorns
        if missing > 0:
            can = (f"You have {self.acorns} acorns, so you CANNOT do this step yet: you need "
                   f"{missing} more. Earn them first (sell a drawing to Vesna, forage) "
                   "before you walk there to work_on_goal.")
        else:
            can = (f"You have {self.acorns} acorns, so you can do this step now. "
                   "You have everything you need for it.")
        ready = [s["name"] for s in g["steps"][:g["step"]]]
        if ready:
            can += f" Already done, do not do it again: {'; '.join(ready)}."
        return (f"Your goal: {g['title']} ({g.get('why', '')}). Step {g['step'] + 1} of {len(g['steps'])}: "
                f"{step['name']} at the {step['place']}, {cost}, about {step['minutes']} min. {can}")

    def goal_hint(self) -> str:
        """The exact moves for a goal step he can do right now, or '' if he cannot."""
        step = self.goal_step()
        if not step or self.acorns < step["cost"] or not self.is_open(step["place"]):
            return ""
        walk = "" if self.place == step["place"] else f"walk_to({step['place']}), then "
        return f"Your next goal step is ready: '{step['name']}'. To do it: {walk}work_on_goal()."

    def set_goal(self, title: str, why: str, steps: list[dict]) -> bool:
        good = [s for s in steps if s.get("name") and s.get("place") in PLACES][:4]
        if goal_problem(title or "", good, self.done_goals):
            return False

        def cost(s):
            try:
                return max(0, min(int(s.get("cost", 4)), 6))
            except (TypeError, ValueError):
                return 4

        self.goal = {"key": "own", "title": title.strip(), "why": why.strip(), "step": 0,
                     "steps": [{"name": s["name"].strip(), "place": s["place"], "cost": cost(s), "minutes": 60}
                               for s in good]}
        return True

    def drop_bad_goal(self) -> str | None:
        """Older versions accepted chore-like goals Otto could never finish. Drop one if
        it is there, so he picks a real project at night. Returns its title if dropped."""
        g = self.goal
        if not g or g.get("key") != "own" or not goal_problem(g["title"], g["steps"]):
            return None
        self.goal = None
        return g["title"]

    def set_fallback_goal(self) -> bool:
        """A ready-made project, for when the goal Otto picked at night is not usable."""
        for g in FALLBACK_GOALS:
            if not goal_problem(g["title"], g["steps"], self.done_goals):
                self.goal = {**json.loads(json.dumps(g)), "step": 0}
                for s in self.goal["steps"]:
                    s.setdefault("minutes", 60)
                return True
        return False

    def unsold(self) -> list[dict]:
        return [d for d in self.drawings if not d.get("sold")]

    def give_acorn(self, name: str) -> bool:
        """A visitor gives Otto an acorn: once per visitor per game day."""
        if self.gifts.get(name) == self.day:
            return False
        self.gifts[name] = self.day
        self.acorns += 1
        return True

    @property
    def asleep(self) -> bool:
        return bool(self.activity and self.activity["move"] == "sleep")

    def feeling(self) -> str:
        def word(v, low, high):
            return low if v < 35 else high if v > 70 else "okay"
        return (f"hunger {self.hunger:.0f}/100 ({word(100 - self.hunger, 'very hungry', 'full')}), "
                f"energy {self.energy:.0f}/100 ({word(self.energy, 'tired', 'lively')}), "
                f"joy {self.joy:.0f}/100 ({word(self.joy, 'gloomy', 'happy')}), "
                f"boredom {self.boredom:.0f}/100 ({word(self.boredom, 'curious', 'very bored')})")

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
                return (f"you are already at the {target}; no need to walk, "
                        "just do what you came for here")
        if move == "eat":
            if "food" not in tags or not self.is_open(self.place):
                return ("there is no food here right now; your pantry at home always has food, "
                        "and the bakery has some while it is open")
            if self.hunger < 15:
                return "you are too full to eat"
        if move == "sleep" and 6 <= self.hour < BEDTIME and self.energy >= WORN_OUT:
            why = f"it is too early to sleep (bedtime is from {BEDTIME}:00) and you are not worn out"
            return why + ("; rest() a little instead" if self.energy <= RESTED and self.boredom < 80 else
                          "; " + self._something_to_do())
        if move == "sleep" and "bed" not in tags and self.energy > 10:
            return "your bed is at home: walk_to(home) first, then sleep()"
        if move == "draw" and "paper" not in tags:
            return "your paper and crayons are at the studio: walk_to(studio) first, then draw()"
        if move == "read" and ("books" not in tags or not self.is_open(self.place)):
            return "there are no books to read here right now"
        if move == "rest" and self.boredom >= 80:
            return "you are far too restless to sit still; go and do something"
        if move == "rest" and self.energy > RESTED:
            return f"you are not tired (energy {self.energy:.0f}/100); " + self._something_to_do()
        if move == "sell":
            if self.place != "bakery" or not self.is_open("bakery"):
                return "Vesna only buys drawings at the bakery while it is open"
            if not self.unsold():
                return "you have no unsold drawings; draw something at the studio first"
            if self.sales.get(str(self.day), 0) >= SALES_PER_DAY:
                return "Vesna already bought two drawings today; come back tomorrow"
        if move == "forage" and self.place not in ("home", "pond"):
            return "acorns are only found under the oak at home or by the pond"
        if move == "work_on_goal":
            step = self.goal_step()
            if not step:
                return "you have no goal right now"
            if self.place != step["place"]:
                return f"the next step ({step['name']}) happens at the {step['place']}"
            if not self.is_open(self.place):
                return f"the {self.place} is closed now"
            if self.acorns < step["cost"]:
                return f"you need {step['cost']} acorns for this step but have only {self.acorns}"
        if move == "dress":
            if self.place != "home":
                return "your wardrobe is at home: walk_to(home) first, then dress()"
            if clothes_named(target, self.wardrobe()) is None:
                return f"you have no '{target}'; your wardrobe has: {', '.join(self.wardrobe())}"
        if move == "buy":
            return self._buy_problem(target)
        if move == "talk" and target not in self.here():
            return self._talk_hint(target)
        if move == "continue":
            if not self.paused:
                return ("you were not interrupted in anything, so there is nothing to continue; "
                        "choose the move itself instead")
            p = self.paused
            if p["move"] != "walk_to" and p.get("at") != self.place:
                return f"you left the {p.get('at')}, so you cannot go back to {p['move']}() here"
        return None

    def _something_to_do(self) -> str:
        """For refusals: moves that would really work now, so the model does not just try again."""
        ideas = ["walk_to(studio) and draw()" if self.place != "studio" else "draw()"]
        if self.is_open("library"):
            ideas.append("walk_to(library) and read()" if self.place != "library" else "read()")
        ideas.append("forage()" if self.place in ("home", "pond") else "walk_to(pond) and forage()")
        return "do something instead, for example " + ", or ".join(ideas)

    def _talk_hint(self, target: str) -> str:
        """talk() only works with visitors. Say what to do instead, or the model keeps trying."""
        if target.strip().lower() == "vesna":
            hint = ("Vesna is not someone you can talk() to; you only deal with her through moves. "
                    "To give her a drawing for acorns, use sell() at the bakery while it is open")
            step = self.goal_step()
            if step and "vesna" in step["name"].lower():
                hint += f"; for your goal step '{step['name']}', use work_on_goal() at the {step['place']}"
            return hint
        here = self.here()
        who = ", ".join(here) if here else "nobody"
        return f"{target or 'nobody'} is not here; you can only talk() to visitors who are here ({who})"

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
            if self.hour >= 19 or self.hour < 6:          # in the evening or at night, sleep until 07:00
                left = max(left, (7 * 60 - self.minutes % 1440) % 1440)
        elif move == "work_on_goal":
            left = self.goal_step()["minutes"]
        else:
            left = {"eat": 15, "draw": 45, "read": 30, "talk": 3, "rest": 20, "sell": 10, "forage": 40,
                    "dress": 5, "buy": 10}[move]
        self.activity = {"move": move, "target": target, "left": left, "total": left, "reason": reason}
        if move == "walk_to":
            self.activity["from"] = self.place
        return True, f"started {move}({target}) for ~{left:.0f} min"

    def food_first(self, moves: list[dict]) -> list[dict]:
        """A very hungry Otto eats before anything else; the rest of his plan follows after it."""
        if self.hunger < HUNGRY:
            return moves
        def has_food(place):
            return "food" in PLACES.get(place, {}).get("tags", ()) and self.is_open(place)
        talks = 0
        while talks < len(moves) and moves[talks].get("move") == "talk":
            talks += 1                                   # a word to a visitor can come first
        first, rest = moves[:talks], moves[talks:]
        at = self.place
        for m in rest:                                   # does he already go straight to food?
            if m.get("move") == "walk_to":
                at = m.get("target", "")
            elif m.get("move") == "eat" and has_food(at):
                return moves
            else:
                break
        rest = [m for m in rest if m.get("move") != "eat"]
        a = self.activity
        walking_to = a["target"] if a and a["move"] == "walk_to" else ""
        spot = walking_to if has_food(walking_to) else self.place if has_food(self.place) else "home"
        why = "you are very hungry"
        if spot != self.place or walking_to == spot:
            first.append({"move": "walk_to", "target": spot, "reason": why})
        first.append({"move": "eat", "target": "", "reason": why})
        if rest and rest[0].get("move") == "walk_to":
            if rest[0].get("target") == spot:
                rest = rest[1:]
        elif rest and spot != self.place and rest[0].get("move") not in ("sleep", "talk"):
            first.append({"move": "walk_to", "target": self.place, "reason": "back to what you planned"})
        return first + rest

    def plan(self, moves: list[dict]) -> list[str]:
        """Replace the queue with new moves and start the first one."""
        a = self.activity
        if (a and a["move"] == "walk_to" and moves and moves[0].get("move") == "walk_to"
                and moves[0].get("target") == a["target"]):
            self.queue = list(moves[1:])                 # same way: walk on, do not start over
            return [f"started walk_to({a['target']}): already on the way, ~{a['left']:.0f} min left"]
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
        if move == "sell":
            d = self.unsold()[-1]
            d["sold"] = True
            self.acorns += SALE_PRICE
            self.sales[str(self.day)] = self.sales.get(str(self.day), 0) + 1
            self.joy = clamp(self.joy + 6)
            return f"Vesna bought your drawing of {d['subject']} for {SALE_PRICE} acorns (you have {self.acorns})"
        if move == "forage":
            found = random.choice([0, 1, 1, 2])
            self.acorns += found
            self.joy = clamp(self.joy + 2)
            return f"found {found} acorn{'s' if found != 1 else ''} (you have {self.acorns})"
        if move == "work_on_goal":
            return self._goal_progress()
        if move == "dress":
            return self._dress(target)
        if move == "buy":
            return self._buy(target)
        if move == "sleep":
            return "woke up"
        return f"finished {move}"

    # ---------- shopping ----------
    def wardrobe(self) -> dict:
        """item -> slot for everything he can wear, with the clothes he bought."""
        return {**WARDROBE, **{i: SHOP_CLOTHES[i][1] for i in self.owned if i in SHOP_CLOTHES}}

    def stock(self) -> dict:
        """What Vesna has today (item -> price): two things he does not own yet and two treats."""
        dice = random.Random(self.day)               # the same all day, also after a restart
        lasting, treats = [*SHOP_CLOTHES, *SHOP_THINGS], list(SHOP_TREATS)
        dice.shuffle(lasting)
        dice.shuffle(treats)
        new = [i for i in lasting if i not in self.owned][:2]
        return {i: PRICES[i] for i in new + treats[:2]}

    def spare(self) -> int:
        """Acorns he can spend without taking them from the rest of his goal."""
        steps = self.goal["steps"][self.goal["step"]:] if self.goal else []
        return self.acorns - sum(s["cost"] for s in steps)

    def bought_today(self) -> list[str]:
        return self.bought.get(str(self.day), [])

    def can_buy(self) -> dict:
        """Today's things he can afford and may still buy."""
        if len(self.bought_today()) >= BUYS_PER_DAY:
            return {}
        return {i: p for i, p in self.stock().items() if p <= self.spare()}

    def shop_text(self) -> str:
        sells = ", ".join(f"{i} ({p} acorns)" for i, p in self.stock().items())
        things = [i for i in self.owned if i in SHOP_THINGS]
        return (f"You have {self.acorns} acorns. Vesna's shop in the bakery has today: {sells}."
                + (f" In your yard stand things you bought: {', '.join(things)}." if things else ""))

    def shop_hint(self) -> str:
        """The exact moves for buying something today, or '' if there is nothing for him."""
        had = self.bought_today()
        if not self.is_open("bakery") or any(i not in SHOP_TREATS for i in had):
            return ""
        can = self.can_buy()                         # things to keep first: a treat he finds by himself
        can = [i for i in can if i not in SHOP_TREATS] or ([] if had else list(can))
        if not can:
            return ""
        walk = "" if self.place == "bakery" else "walk_to(bakery), then "
        return (f"You have acorns to spare, and they are for enjoying. You could buy: {', '.join(can)}. "
                f"If you would like one: {walk}buy() with its name.")

    def _buy_problem(self, target: str) -> str | None:
        if self.place != "bakery":
            return "Vesna's shop is in the bakery: walk_to(bakery) first, then buy()"
        if not self.is_open("bakery"):
            return "the shop is closed now; it opens at 07:00"
        if len(self.bought_today()) >= BUYS_PER_DAY:
            return f"you already bought {BUYS_PER_DAY} things today; come back tomorrow"
        stock = self.stock()
        item = named_in(target, stock)
        if not item:
            have = named_in(target, self.owned)
            return ((f"you already have the {have}" if have else f"Vesna does not have '{target}' today")
                    + f"; today she has: {', '.join(stock)}")
        if self.acorns < stock[item]:
            return (f"the {item} costs {stock[item]} acorns and you have only {self.acorns}; "
                    "sell a drawing or forage first")
        return None

    def _buy(self, target: str) -> str:
        item = named_in(target, self.stock())
        if not item or self.acorns < PRICES[item]:   # midnight or a goal came in between
            return "left the shop without buying anything"
        self.acorns -= PRICES[item]
        self.bought = {str(self.day): [*self.bought_today(), item]}
        paid = f"bought the {item} from Vesna for {PRICES[item]} acorns (you have {self.acorns})"
        if item in SHOP_TREATS:
            _, food, joy = SHOP_TREATS[item]
            self.hunger, self.joy = clamp(self.hunger - food), clamp(self.joy + joy)
            return paid + (" and fed the ducks with it" if "duck" in item else " and enjoyed it")
        self.owned.append(item)
        self.joy = clamp(self.joy + 15)
        if item in SHOP_CLOTHES:
            self.outfit[SHOP_CLOTHES[item][1]] = item
            return paid + f" and put it on. You are now wearing: {self.wearing()}"
        return paid + "; it stands in your yard at home now"

    def wearing(self) -> str:
        return ", ".join(self.outfit.values()) or "nothing but your spines"

    def _dress(self, target: str) -> str:
        items = clothes_named(target, self.wardrobe()) or []
        on, off = [], []
        if not items:
            off, self.outfit = list(self.outfit.values()), {}
        for item in items:
            slot = self.wardrobe()[item]
            if self.outfit.get(slot) == item:
                del self.outfit[slot]
                off.append(item)
            else:
                if slot in self.outfit:
                    off.append(self.outfit[slot])
                self.outfit[slot] = item
                on.append(item)
        self.joy = clamp(self.joy + 3)
        did = "; ".join(x for x in (f"put on {', '.join(on)}" if on else "",
                                    f"took off {', '.join(off)}" if off else "") if x) or "changed nothing"
        return f"{did}. You are now wearing: {self.wearing()}"

    def upgrade_boat(self, step_name: str, title: str = "") -> None:
        about_boat = "boat" in f"{title} {step_name}".lower()
        if "boat" not in self.built or not about_boat or GETTING.search(step_name):
            return
        for what, words in BOAT_UPGRADES.items():
            if what not in self.upgrades and re.search(words, step_name, re.I):
                self.upgrades.append(what)

    def _goal_progress(self) -> str:
        step = self.goal_step()
        if not step:
            return "there was nothing left to do for your goal"
        if self.acorns < step["cost"]:
            return f"could not finish '{step['name']}': not enough acorns"
        self.acorns -= step["cost"]
        self.goal["step"] += 1
        self.upgrade_boat(step["name"], self.goal["title"])
        self.joy = clamp(self.joy + 10)
        if self.goal_step():
            nxt = self.goal_step()
            return (f"GOAL step done: {step['name']}. Next: {nxt['name']} at the {nxt['place']} "
                    f"({nxt['cost']} acorns). You have {self.acorns} acorns.")
        title, key = self.goal["title"], self.goal.get("key")
        self.done_goals.append(title)
        if key:
            self.built.append(key)
        self.goal = None
        self.joy = clamp(self.joy + 30)
        return f"GOAL COMPLETE: you did it, you managed to {title}!"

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
            night = self.hour >= 22 or self.hour < 6
            drain = 0.16 if night else 0.08               # staying up at night wears him out
            self.energy = clamp(self.energy + (0.5 if resting and not night else -drain) * dt)
            self.joy = clamp(self.joy + (50 - self.joy) * 0.005 * dt - (0.05 * dt if self.hunger > 85 else 0))

        move = a["move"] if a else None
        if move == "sleep":
            self.boredom += (20 - self.boredom) * min(1.0, 0.01 * dt)
        elif not hold:
            rate = {None: 0.12, "rest": 0.25, "eat": 0.0, "walk_to": -0.1}.get(move, -0.4)
            self.boredom = clamp(self.boredom + rate * dt)

        if a and not hold:
            a["left"] -= dt
            if a["left"] <= 0:
                self.activity = None
                events.append(self._finish(a))
                events += self._next()

        if not self.asleep and self.energy <= 3:
            self.activity, self.queue, self.paused = None, [], None
            left = max(60.0, (7 * 60 - self.minutes % 1440) % 1440) if (self.hour >= 19 or self.hour < 6) else 240.0
            self.activity = {"move": "sleep", "target": "", "left": left, "total": left, "reason": "exhausted"}
            events.append(f"started sleep() for ~{left:.0f} min: you were so tired you fell asleep at the {self.place}")

        night_awake = (self.hour >= 22 or self.hour < 5) and not self.asleep
        for name, cond in (("hungry", self.hunger >= HUNGRY), ("exhausted", self.energy <= 15),
                           ("bored", self.boredom >= 75), ("sleepy: it is the middle of the night", night_awake)):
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
            "boredom": round(self.boredom), "acorns": self.acorns, "built": self.built,
            "upgrades": self.upgrades,
            "goal": ({"key": self.goal.get("key"), "title": self.goal["title"], "step": self.goal["step"],
                      "steps": [s["name"] for s in self.goal["steps"]],
                      "next": self.goal_step()} if self.goal else None),
            "done_goals": self.done_goals[-3:],
            "outfit": list(self.outfit.values()),
            "things": [i for i in self.owned if i in SHOP_THINGS],
        }

    # ---------- persistence ----------
    def save(self, path: str) -> None:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(asdict(self), f, indent=1)
        os.replace(tmp, path)

    @classmethod
    def load(cls, path: str) -> "World":
        if not os.path.exists(path):
            return cls()
        with open(path, encoding="utf-8") as f:
            return cls(**json.load(f))
