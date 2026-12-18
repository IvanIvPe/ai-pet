"""Run Lindenhollow.

    python -m sim.run                  # live: 1 game minute per real second, web view on :8765
    python -m sim.run --scale 5        # live, 5 game minutes per real second (change live with /speed)
    python -m sim.run --no-llm         # instincts only, no model
    python -m sim.run --test 1440      # simulate one game day as fast as possible
    python -m sim.run --reset          # start the world (and Otto's memory) from scratch

While live, type in the terminal to talk to Otto:   Ana: hi Otto!
Commands: /state  /speed N  /give NAME  /quit          Or open http://127.0.0.1:8765
"""
import argparse
import asyncio
import collections
import os
import shutil
import sys
import threading
import time

from . import backup as backups
from . import mind
from .memory import Memory
from .mind import consolidate, decide, fallback, perceive
from .world import World, clock, goal_problem, period

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.environ.get("OTTO_DATA") or os.path.join(ROOT, "data")
TEMPLATE = os.path.join(ROOT, "sim", "character.md")

COLOR = bool(getattr(sys.stdout, "isatty", lambda: False)())   # no escape codes in log files
LAPTOP_CHECK = 10         # s between looks at whether the laptop is there, for the page
NIGHT_BOOST = 6      # nights pass this much faster once he is asleep
MAX_SCALE = 30
# Restart without administrator rights (e.g. from a phone): create data/restart.request.
# Otto saves and exits with RESTART_CODE, and run-otto.cmd starts him again with the new code.
RESTART_FILE = os.path.join(DATA, "restart.request")
RESTART_CODE = 75
RESTART_WAIT = 180   # real seconds to let a thought or the nightly review finish first
# The same way to switch him off: data/stop.request makes him save and exit with 0, and
# run-otto.cmd then ends too. He stays off until his task is started (or the PC boots).
STOP_FILE = os.path.join(DATA, "stop.request")
PORT_BUSY = 3        # exit code: the launcher tries again in 30 s (it may be free by then)
STUCK_AFTER = 180    # real seconds without a tick: the main loop is stuck, so restart

C = {"time": "\033[90m", "event": "\033[36m", "say": "\033[1;33m", "thought": "\033[35m",
     "plan": "\033[35m", "visitor": "\033[1;32m", "warn": "\033[31m", "night": "\033[34m", "goal": "\033[1;34m", "end": "\033[0m"}


async def in_daemon_thread(fn, *args):
    """Like asyncio.to_thread, but the thread never blocks the program from exiting."""
    loop = asyncio.get_running_loop()
    fut = loop.create_future()

    def run():
        try:
            res, err = fn(*args), None
        except Exception as e:
            res, err = None, e
        try:
            loop.call_soon_threadsafe(
                lambda: fut.done() or (fut.set_exception(err) if err else fut.set_result(res)))
        except RuntimeError:
            pass  # loop already closed: program is quitting

    threading.Thread(target=run, daemon=True).start()
    return await fut


class Runner:
    def __init__(self, args):
        os.makedirs(DATA, exist_ok=True)
        mind.CHARACTER = os.path.join(DATA, "character.md")   # Otto's own, editable copy
        if not os.path.exists(mind.CHARACTER):
            shutil.copy(TEMPLATE, mind.CHARACTER)
        self.state_path = os.path.join(DATA, "state.json")
        self.w = World.load(self.state_path)
        self.mem = Memory(os.path.join(DATA, "memory.db"))
        for step in self.mem.finished_steps():       # boat work from before upgrades were recorded
            self.w.upgrade_boat(step)
        self.dropped_goal = self.w.drop_bad_goal()   # reported once the log is set up
        self.no_llm = args.no_llm
        self.background = False       # live mode: think without stopping the clock
        self.thinking = False
        self.call: mind.Call | None = None   # the model call of the current thought
        self.answering = False        # the current thought answers visitors
        self.waiting: list[tuple[str, str]] = []     # what those visitors said
        self.reviewing = False        # nightly look back on the day
        self.backing_up = False
        self.backup_pause_until = 0.0
        self.beat = time.monotonic()  # last tick, for the watchdog
        self.want_review = False
        self.inbox: list[tuple[str, str]] = []
        self.refusals = 0
        # Shown on the page, so a broken model is not hidden in the log.
        # ok: None = not asked yet, True = last call worked, False = it failed.
        self.mind_status = {"model": mind.BRAINS[0].model, "ok": None, "error": "", "since": "",
                            "no_llm": bool(args.no_llm), "brain": "", "brains": []}
        if len(mind.BRAINS) > 1 and self.mem.get_meta("laptop_off") == "1":
            mind.BRAINS[0].switch(False)         # the choice on the page survives a restart
        self.show_brains()
        self.feed = collections.deque(maxlen=80)
        self.listeners: list = []     # callables(dict): the web view
        self.tasks: set[asyncio.Task] = set()
        self.scale = args.scale       # game minutes per real second while Otto is busy

    def game_minutes(self, real_seconds: float) -> float:
        """Smart time: full speed while busy, slow while thinking, fast through the night."""
        if self.thinking:
            rate = min(self.scale, 1.0)          # don't lose hours waiting for the model
        elif self.reviewing:
            rate = min(self.scale, 2.0)          # let him finish looking back on his day
        elif self.w.asleep:
            rate = self.scale * NIGHT_BOOST
        else:
            rate = self.scale
        return rate * real_seconds

    def set_speed(self, scale: float) -> None:
        self.scale = max(0.5, min(float(scale), MAX_SCALE))
        self.emit("event", f"Speed set to {self.scale:g} game min / real s")

    # ---- output ----
    def emit(self, kind: str, text: str) -> None:
        w = self.w
        if COLOR:
            print(f"{C['time']}[{clock(w.minutes)}]{C['end']} {C.get(kind, '')}{text}{C['end']}", flush=True)
        else:
            print(f"[{clock(w.minutes)}] {text}", flush=True)
        item = {"type": "log", "kind": kind, "text": text, "clock": clock(w.minutes)}
        self.feed.append(item)
        for fn in self.listeners:
            fn(item)

    def broadcast_state(self) -> None:
        if not self.listeners:
            return
        snap = dict(self.w.snapshot(), type="state", thinking=self.thinking,
                    dreaming=self.reviewing, scale=self.scale, mind=self.mind_status)
        for fn in self.listeners:
            fn(snap)

    def record(self, event: str) -> None:
        kind = ("goal" if event.startswith("GOAL") else
                "warn" if event.startswith(("REFUSED", "NEED")) else "event")
        self.emit(kind, event)
        if event.startswith("started sleep") and period(self.w.minutes) in ("night", "evening"):
            self.want_review = True
        if not event.startswith("started"):
            self.mem.log(self.w.minutes, "event", event)

    def spawn(self, coro) -> None:
        t = asyncio.create_task(coro)
        self.tasks.add(t)
        t.add_done_callback(self._task_done)

    def _task_done(self, t: asyncio.Task) -> None:
        self.tasks.discard(t)
        if not t.cancelled() and t.exception():
            self.emit("warn", f"background task crashed: {t.exception()!r}")

    # ---- mind ----
    async def think(self, trigger: str, speakers: list[str] = ()) -> None:
        w, mem = self.w, self.mem
        self.thinking = True
        self.answering = bool(speakers)
        try:
            if self.no_llm or self.refusals >= 2:
                plan = fallback(w, speakers)
            else:
                prompt = perceive(w, mem, trigger)           # reads the live world: main thread
                query = f"{trigger} At the {w.place}. {' '.join(w.here())}"
                self.call = mind.Call()
                plan = await in_daemon_thread(decide, prompt, mem, w.minutes, query, 180, self.call)
                if w.asleep:                     # too late: a sleeping Otto does not get up and walk
                    self.emit("event", "(Otto fell asleep in the middle of his thought.)")
                    self.inbox = self.waiting + self.inbox       # answered when he wakes up
                    return
                if plan.get("_cancelled"):
                    self.emit("event", "(Otto stops his thought to listen.)")
                    return                       # a visitor spoke: the next tick answers them
                if "_error" in plan:
                    self.emit("warn", f"mind unavailable ({plan['_error']}), using instinct")
                    self.set_mind(False, plan["_error"])
                    plan = fallback(w, speakers)
                else:
                    self.set_mind(True, brain=plan.get("_brain"))
            for name in speakers:               # visitors wait for the answer, however long it took
                w.visitors[name] = w.minutes
            if speakers and not plan.get("say", "").strip():
                # The model sometimes stays silent (e.g. when it decides to go to bed).
                # Someone who spoke to Otto always gets at least a word back.
                names = " and ".join(speakers[:2])
                sleepy = any(m.get("move") == "sleep" for m in plan["moves"])
                plan["say"] = (f"Hello {names}! I'm very sleepy, I'm off to bed now." if sleepy
                               else f"Oh, hello {names}!")
            if plan.get("thought") and plan["thought"] != "(instinct)":
                self.emit("thought", f"💭 {plan['thought']}  ({plan.get('_stats', '')})")
            if plan.get("say"):
                self.emit("say", f'Otto: "{plan["say"]}"')
                mem.log(w.minutes, "said", f'you said: "{plan["say"]}"')
            plan["moves"] = w.food_first(plan["moves"])
            for m in plan["moves"]:
                why = f" because {m['reason']}" if m.get("reason") else ""
                self.emit("plan", f"→ {m['move']}({m.get('target', '')}){why}")
            for e in w.plan(plan["moves"]):
                self.record(e)
            self.refusals = self.refusals + 1 if not w.activity else 0
        finally:
            self.thinking = False
            self.answering = False
            self.waiting = []
            self.call = None

    def listen(self, name: str) -> None:
        """Someone spoke: stop an ordinary thought so Otto answers now, not after it."""
        if self.thinking and not self.answering and self.call and not self.call.cancelled:
            self.call.cancel()           # think() says so in the log once the call has stopped

    def set_mind(self, ok: bool, error: str = "", brain: dict | None = None) -> None:
        s = self.mind_status
        if s["ok"] is not ok:
            s["since"] = clock(self.w.minutes)
        s["ok"], s["error"] = ok, error[:200]
        if brain:
            if s["brain"] and s["brain"] != brain["name"]:
                self.emit("event", f"🧠 Otto now thinks on {brain['name']} ({brain['model']})")
            s["brain"], s["model"] = brain["name"], brain["model"]
        self.show_brains()

    def show_brains(self) -> None:
        if len(mind.BRAINS) > 1:
            self.mind_status["brains"] = [b.info() for b in mind.BRAINS]

    async def watch_laptop(self) -> None:
        """Keep the page right between thoughts: he may sleep or work for a long time, while
        the laptop is closed or lending is switched off there."""
        while len(mind.BRAINS) > 1 and not self.no_llm:
            await in_daemon_thread(mind.BRAINS[0].check)
            self.show_brains()
            await asyncio.sleep(LAPTOP_CHECK)

    def use_laptop(self, on: bool) -> bool:
        """The switch on the page: may Otto think on the first brain in OTTO_BRAINS?"""
        if len(mind.BRAINS) < 2:
            return False
        first, second = mind.BRAINS[:2]
        shut = "switched off" in first.error     # by the laptop's own switch: "Yes" turns that on too
        if first.off == on or (on and shut):     # a real change, not a second click
            first.switch(on)
            self.mem.set_meta("laptop_off", "" if on else "1")
            self.emit("event", f"Otto may think on {first.name} again" if on
                      else f"Otto leaves {first.name} alone and thinks on {second.name}")
            self.show_brains()
        return True

    async def start_thinking(self, trigger: str, speakers: list[str] = ()) -> None:
        if not self.background:
            await self.think(trigger, speakers)
            return
        self.thinking = True                    # set now, so the next tick doesn't start a second one
        self.spawn(self.think(trigger, speakers))

    # ---- sleep: look back on the day ----
    async def review_day(self) -> None:
        self.reviewing = True
        try:
            self.emit("night", "🌙 Otto drifts off and looks back on his day...")
            if self.no_llm:
                self.mem.set_meta("consolidated_to", str(self.mem.events_since_last_sleep()[0]))
                if self.w.goal is None and self.w.set_fallback_goal():
                    self.emit("goal", f"⭐ New goal: {self.w.goal['title']}")
                return
            try:
                r = await in_daemon_thread(consolidate, self.mem, self.w.minutes, self.w)
            except Exception as e:
                self.emit("warn", f"could not review the day ({type(e).__name__}: {e})")
                return
            if r.get("diary"):
                self.emit("night", f"📔 Diary: {r['diary']}")
            for k in r.get("kept", []):
                self.emit("night", f"🧠 keeps ({k.get('importance')}): {k['text']}")
            for f in r.get("forgot", []):
                self.emit("night", f"🍂 forgets: {f}")
            if r.get("change"):
                self.emit("night", f"🌱 changed: {r['change']}")
            g = r.get("new_goal")
            if self.w.goal is None:
                picked = bool(g) and self.w.set_goal(g.get("title", ""), g.get("why", ""), g.get("steps", []))
                if not picked:
                    if g:
                        steps = [s for s in g.get("steps", []) if isinstance(s, dict)]
                        why = (goal_problem(g.get("title", ""), steps, self.w.done_goals)
                               or "its steps were not usable")
                        self.emit("warn", f"his own goal idea '{g.get('title', '')}' was not a real project ({why})")
                    picked = self.w.set_fallback_goal()
                if picked:
                    steps = ", then ".join(f"{s['name']} ({s['place']}, {s['cost']} acorns)"
                                           for s in self.w.goal["steps"])
                    self.emit("goal", f"⭐ New goal: {self.w.goal['title']}. Steps: {steps}")
                    self.mem.log(self.w.minutes, "goal", f"you decided on a new goal: {self.w.goal['title']}")
        finally:
            self.reviewing = False

    # ---- one tick ----
    async def tick(self, dt: float) -> None:
        w = self.w
        events = w.step(dt, hold=self.thinking)
        for e in events:
            self.record(e)
        self.broadcast_state()
        if w.asleep and self.thinking and self.call and not self.call.cancelled:
            self.call.cancel()           # he dropped off: free the processor for the night's review

        if self.want_review and not self.reviewing and w.asleep:
            self.want_review = False
            if self.background:
                self.reviewing = True
                self.spawn(self.review_day())
            else:
                await self.review_day()

        if not self.thinking:
            if self.inbox and not w.asleep:
                msgs, self.inbox = self.inbox, []
                trigger = "; ".join(f'{n} said to you: "{t}"' for n, t in msgs)
                here = w.here()
                if all(n in here for n, _ in msgs):
                    trigger += "\nThey are standing in front of you, waiting. "
                else:
                    trigger += "\nThat was before you fell asleep; you have not answered yet. "
                trigger += "Answer them in 'say', in your own words, then decide what to do."
                self.waiting = msgs
                await self.start_thinking(trigger, [n for n, _ in msgs])
            elif any(e.startswith("NEED") for e in events) and not w.asleep:
                await self.start_thinking(" / ".join(events))
            elif not w.activity and not w.queue:
                await self.start_thinking(" / ".join(events) or "You have nothing to do right now.")
        w.save(self.state_path)

    def give_acorn(self, name: str) -> bool:
        w = self.w
        if not w.give_acorn(name):
            return False
        self.emit("visitor", f"🌰 {name} gave Otto an acorn (he has {w.acorns})")
        self.mem.log(w.minutes, "gift", f"{name} gave you an acorn")
        w.visitors[name] = w.minutes
        if not w.asleep:
            self.inbox.append((name, "(hands you an acorn as a gift)"))
            self.listen(name)
        return True

    def visitor_says(self, name: str, text: str) -> None:
        w = self.w
        w.visitors[name] = w.minutes
        self.mem.visitor_spoke(name, w.minutes, text)
        self.emit("visitor", f'{name}: "{text}"')
        if w.asleep:
            self.mem.log(w.minutes, "note", f'{name} came by while you were asleep and said: "{text}"')
            self.emit("event", "(Otto is asleep. The message is left as a note.)")
        else:
            self.mem.log(w.minutes, "heard", f'{name} said to you: "{text}"')
            self.inbox.append((name, text))
            self.listen(name)

    # ---- once a day: copy his life somewhere safe ----
    async def backup(self) -> None:
        self.backing_up = True
        try:
            files = backups.snapshot(self.w, mind.CHARACTER)     # main thread: see snapshot()
            where = await in_daemon_thread(backups.write, DATA, files, self.mem)
            ok = [x for x in where if not x.startswith("FAILED")]
            self.emit("event", "💾 Daily backup: " + "; ".join(ok))
            for x in where:
                if x.startswith("FAILED"):
                    self.emit("warn", f"backup copy failed: {x[7:]}")
                    self.backup_pause_until = time.monotonic() + 3600
        except Exception as e:
            self.emit("warn", f"daily backup failed ({type(e).__name__}: {e}); trying again in an hour")
            self.backup_pause_until = time.monotonic() + 3600
        finally:
            self.backing_up = False


def watchdog(r: Runner) -> None:
    """If the main loop stops ticking (a hang), exit so run-otto.cmd starts Otto again.

    His state was saved on the last good tick. A gap seen by this thread too means the
    PC was asleep, not that Otto hung.
    """
    last = time.monotonic()
    while True:
        time.sleep(15)
        now = time.monotonic()
        if now - last > 60:
            r.beat = now                     # the whole PC slept
        elif now - r.beat > STUCK_AFTER:
            print(f"[watchdog] no tick for {now - r.beat:.0f}s: Otto is stuck, restarting him", flush=True)
            os._exit(RESTART_CODE)
        last = now


def take_request(path: str) -> bool:
    """True if this request file was there; it is removed, so it counts once."""
    if not os.path.exists(path):
        return False
    try:
        os.remove(path)
    except OSError:
        pass
    return True


async def live(r: Runner, port: int | None, host: str = "127.0.0.1") -> int | None:
    loop = asyncio.get_running_loop()
    lines: asyncio.Queue[str] = asyncio.Queue()

    def reader():
        if sys.stdin is None:          # started without a console (e.g. Task Scheduler)
            return
        for line in sys.stdin:
            loop.call_soon_threadsafe(lines.put_nowait, line.strip())

    threading.Thread(target=reader, daemon=True).start()
    threading.Thread(target=watchdog, args=(r,), daemon=True).start()
    r.background = True
    if port:
        from .web import Web
        try:
            await Web(r, port, host).start()
        except OSError:
            r.emit("warn", f"Port {port} is already in use: is Otto already running in another terminal? "
                           f"Stop that one with /quit, or start this one with --port {port + 1}.")
            return PORT_BUSY
        shown = "127.0.0.1" if host in ("0.0.0.0", "::") else host
        extra = " (also reachable from other devices on your network)" if host in ("0.0.0.0", "::") else ""
        r.emit("event", f"Web view: http://{shown}:{port}{extra}")
    r.emit("event", f"Lindenhollow wakes up. Mind: {'instinct only' if r.no_llm else mind.describe()}. "
                    f"Speed: {r.scale:g} game min / real s. Type 'Name: message' to talk.")
    if r.dropped_goal:
        r.emit("goal", f"Otto lets go of '{r.dropped_goal}': it was everyday chores, not a project. "
                       "He will pick a real goal tonight.")
        r.mem.log(r.w.minutes, "goal", f"you let go of your goal '{r.dropped_goal}'; tonight you will choose "
                                       "a real project to work on")
    r.spawn(r.watch_laptop())
    step = 0.5
    restart_at = None        # loop.time() when a restart was asked for
    stop_at = None           # the same for switching him off, which wins over a restart
    take_request(STOP_FILE)  # one left from before this start must not switch him off now
    next_backup_check = 0.0
    while True:
        r.beat = time.monotonic()
        if (loop.time() >= next_backup_check and not r.backing_up
                and time.monotonic() >= r.backup_pause_until):
            next_backup_check = loop.time() + 60
            if backups.due(DATA):
                r.spawn(r.backup())
        if stop_at is None and take_request(STOP_FILE):
            stop_at = loop.time()
            r.emit("event", "Stop requested; Otto will stop as soon as he is not in the middle of a thought.")
        if stop_at is not None and (
                not (r.thinking or r.reviewing) or loop.time() - stop_at > RESTART_WAIT):
            r.emit("event", "Otto is switched off.")
            r.w.save(r.state_path)
            return
        if restart_at is None and take_request(RESTART_FILE):
            restart_at = loop.time()
            r.emit("event", "Restart requested; Otto will restart as soon as he is not in the middle of a thought.")
        if stop_at is None and restart_at is not None and (
                not (r.thinking or r.reviewing) or loop.time() - restart_at > RESTART_WAIT):
            r.emit("event", "Restarting Otto...")
            r.w.save(r.state_path)
            return RESTART_CODE
        while not lines.empty():
            line = lines.get_nowait()
            if line == "/quit":
                r.w.save(r.state_path)
                return
            if line.startswith("/speed"):
                try:
                    r.set_speed(float(line.split()[1]))
                except (IndexError, ValueError):
                    r.emit("warn", "usage: /speed 5")
                continue
            if line.startswith("/give"):
                who = line[5:].strip() or "someone"
                if not r.give_acorn(who):
                    r.emit("warn", f"{who} already gave an acorn today")
                continue
            if line == "/state":
                w = r.w
                r.emit("event", f"at {w.place} | {w.feeling()} | doing {w.activity} | "
                                f"acorns {w.acorns} | drawings {len(w.drawings)} | {w.goal_text()}")
            elif ":" in line:
                name, text = line.split(":", 1)
                if name.strip() and text.strip():
                    r.visitor_says(name.strip(), text.strip())
        await r.tick(r.game_minutes(step))
        await asyncio.sleep(step)


async def test(r: Runner, minutes: int, visits: dict[int, tuple[str, str]]) -> None:
    r.emit("event", f"Test run: {minutes} game minutes, mind: {'instinct' if r.no_llm else mind.describe()}")
    for i in range(minutes):
        if i in visits:
            r.visitor_says(*visits[i])
        await r.tick(1)
    w = r.w
    r.emit("event", f"END at {w.place} | {w.feeling()} | drawings: {len(w.drawings)}")


def main() -> None:
    # Windows consoles and log files default to a legacy code page: keep emoji and accents working
    for stream in (sys.stdout, sys.stderr):
        if stream and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser()
    p.add_argument("--scale", type=float, default=5.0, help="game minutes per real second while Otto is busy")
    p.add_argument("--port", type=int, default=8765, help="web view port (0 = off)")
    p.add_argument("--host", default="127.0.0.1",
                   help="address the web view listens on; 0.0.0.0 = home network / Tailscale too")
    p.add_argument("--no-llm", action="store_true")
    p.add_argument("--test", type=int, metavar="MINUTES")
    p.add_argument("--reset", action="store_true", help="start the world from scratch")
    args = p.parse_args()
    if args.reset:
        for f in ("state.json", "memory.db", "character.md"):
            path = os.path.join(DATA, f)
            if os.path.exists(path):
                os.remove(path)
    r = Runner(args)
    try:
        if args.test:
            visits = {30: ("Ana", "Hi Otto! What are you drawing today?"),
                      1440 + 120: ("Ana", "Hello again Otto! Do you remember me?")}
            asyncio.run(test(r, args.test, visits))
        else:
            code = asyncio.run(live(r, args.port or None, args.host))
            if code:
                sys.exit(code)
    except KeyboardInterrupt:
        r.w.save(r.state_path)


if __name__ == "__main__":
    main()
