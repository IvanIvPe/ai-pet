# ai-pet: Otto of Lindenhollow

Otto is a small hedgehog who lives his own life in a tiny 3D town in your
browser. Nobody tells him what to do. He gets hungry, tired and happy, walks
between the bakery, the pond and his studio, draws what he saw, talks to
visitors, and every night he looks back on his day: he writes a diary entry,
decides what to remember, and slowly rewrites part of his own character.

Everything runs locally: the mind is a small language model served by
[Ollama](https://ollama.com), the rest is plain Python (no dependencies) and
a [three.js](https://threejs.org) page.

## How it works

```
 world.py  ──tick every second──▶  needs, clock, opening hours, activities
    ▲                                   │ something happens
    │ moves (checked, may be refused)   ▼
 mind.py   ◀── perception + recalled memories ── memory.py (SQLite)
    │          ask the model for 1-3 moves
    └── while asleep: diary, memories to keep, notes about visitors,
        small edits to the EDITABLE part of character.md; old memories fade
```

- **The world does not need the model.** Needs change every tick, the world
  decides how long things take and refuses impossible moves
  ("your paper and crayons are at the studio").
- **The model is only asked when something happens:** a visitor speaks, an
  activity ends, or a need becomes urgent. It answers with strict JSON.
- **Visitors come first.** If someone speaks while Otto is busy with an
  ordinary thought, that thought is dropped (the model stops at once) and he
  answers them right away.
- **The clock never stops.** Otto pauses his activity while he thinks, but
  time, hunger and the town keep going.
- **Instincts** take over when the model is missing or slow, so the town
  never stalls.
- **Boredom:** resting or doing nothing makes Otto restless; past a point the
  world will not let him sit still, so he goes and does something.
- **A goal of his own:** he starts out wanting to build a little boat and sail
  to the islet in the pond. Each step costs acorns and happens at a certain
  place. He earns acorns by selling drawings to Vesna at the bakery (2 a day),
  foraging under the oak or by the pond, and from visitors (one gift per
  visitor per day). In 3D the boat grows at the studio and finally sails on
  the pond. Once a goal is reached, he picks a new one while he sleeps.
- **Nights:** he sleeps from the evening until 07:00. Staying up at night
  wears him out, and if he gets exhausted he falls asleep wherever he is.
  Someone he had not answered yet gets an answer when he wakes up.
- **Food:** when he is very hungry, he eats before anything else he planned.
- **His boat:** paint, lights, windows, a name or a flag that he adds as a goal
  step show up on the boat on the map.
- **Clothes:** his wardrobe at home has hats, scarves, a bow tie, round
  glasses and a painter's apron. He decides himself what to wear with the
  `dress()` move, and the 3D Otto wears it.
- **Vesna's shop:** with `buy()` he spends spare acorns at the bakery. Each day she
  has two lasting things he does not own (new clothes, or things for his yard such
  as a garden gnome or string lights) and two treats. He buys at most two a day,
  and the page shows what he owns.
- **Drawings:** everything he draws hangs in a gallery on the page ("See his
  drawings"), drawn in crayon from what he chose to draw.
- **Memory:** raw events during the day; at night the model picks what to
  keep, with an importance from 1 to 5. Memories fade over days and are
  recalled by meaning (embeddings) when they fit the moment.

## Run it

Requirements: Python 3.11+, Ollama.

```bash
ollama pull qwen3:8b
ollama pull nomic-embed-text
python3 -m sim.run            # time runs at 5x; change it with the buttons or /speed N
```

Open <http://127.0.0.1:8765>, watch Otto and talk to him. You can also type
`Ana: hi Otto!` in the terminal. `/give Ana` gives him an acorn, `/state`
shows his state, `/quit` exits.

| Option | What it does |
|---|---|
| `--scale N` | game minutes per real second while Otto is busy (default 5). While he thinks, time slows to 1x so he does not lose hours; asleep, the night runs 6x faster. Change it live with the buttons or `/speed N` |
| `--no-llm` | instincts only, no model needed |
| `--test MINUTES` | simulate as fast as possible, with a scripted visitor |
| `--reset` | start over: new world, empty memory, fresh character |
| `--port N` | web view port, `0` turns it off |
| `--host ADDR` | where the web view listens: `127.0.0.1` (default, this PC only) or `0.0.0.0` (home network / Tailscale) |

Environment variables: `OTTO_MODEL` (default `qwen3:8b`), `OTTO_EMBED_MODEL`
(default `nomic-embed-text`), `OTTO_DATA` (where state and memory live,
default `data/`), `OTTO_KEEP_ALIVE` (how long Ollama keeps the model loaded,
default `30m`; `-1` = always), `OLLAMA_HOST`, `OTTO_BRAINS` (several model
servers in order of preference, see below) and `OTTO_REVIEW_WAIT` (seconds the
nightly review waits for the first of them, default `300`).

`bench.py` measures how fast your machine runs the model and whether it
returns valid JSON: `python3 bench.py qwen3:8b 5`.

## Keep Otto alive 24/7 on a Windows PC

Any always-on PC works, even without a graphics card: the model then runs on
the processor, so Otto thinks more slowly (expect tens of seconds per decision
on a 6-core desktop CPU). Time slows down while he thinks, so he does not lose
hours. The fixed part of his prompt is sent first so Ollama can keep it cached
and only read the short, changing situation each time.

1. Install [Python 3.12](https://www.python.org/downloads/) (tick *Add
   python.exe to PATH*; not the Microsoft Store version), [Ollama](https://ollama.com/download)
   and [Git](https://git-scm.com/download/win).
2. Get the code:
   ```powershell
   git clone https://github.com/IvanIvPe/ai-pet.git
   cd ai-pet
   ```
3. Find the right model for that machine. Try a few and keep the one that is
   fast enough for you:
   ```powershell
   ollama pull qwen3:8b
   python bench.py qwen3:8b 3
   ollama pull qwen3:30b-a3b
   python bench.py qwen3:30b-a3b 3
   ```
   `qwen3:30b-a3b` is larger (about 19 GB of RAM) but only uses about 3B
   parameters per step, so on a CPU it is often as fast as a small model and
   clearly smarter. `qwen3:4b` is the light option.
4. In PowerShell started with **Run as administrator**, from the `ai-pet` folder:
   ```powershell
   powershell -ExecutionPolicy Bypass -File deploy\windows\install.ps1 -Model qwen3:8b
   ```
   This adds two tasks that start when Windows boots, even before anyone logs
   in (Ollama, and Otto who restarts himself if he crashes), opens the port
   only for your home network and Tailscale, and keeps the PC from sleeping on
   mains power. Run it again to change the model or speed;
   `deploy\windows\uninstall.ps1` undoes it.
5. Open `http://<that-pc's-ip>:8765` from your laptop or phone at home. To
   reach Otto from anywhere, install [Tailscale](https://tailscale.com) on that
   PC and on your devices, then open `http://<pc-name>:8765`.

Log: `data\otto.log`. After pulling new code, restart Otto with
`powershell -ExecutionPolicy Bypass -File deploy\windows\restart.ps1` (no
administrator rights needed: Otto saves and restarts himself).
`deploy\windows\stop.ps1` switches him off the same way, and `restart.ps1`
starts him again. He also starts by himself when the PC boots.

**Looking after himself:** if Otto crashes, the launcher starts him again
after 30 seconds; if his main loop ever hangs, a watchdog restarts him. Once a
day he backs up `state.json`, `memory.db` and `character.md` to
`data\backups\<date>\` and, if OneDrive is signed in, to `OneDrive\Otto backups\`
(the last 7 days are kept). Set `OTTO_BACKUP_DIR` to use another second folder,
or `off` for the local copy only. If
`data\backup-repo\` is a git clone of a **private** repository, he also commits
and pushes the day's files there (it needs a key that works without a login,
such as a deploy key). To restore, stop Otto, copy one day's three
files into `data\` and start him again. To bring a world you already have, copy your `data\`
folder over before running the installer.

Otto's page is meant for you and people you trust. Before putting it on the
open internet, add HTTPS and rate limits in front of it, and expect visitors
to try to talk him into things.

## Think on your laptop, live on the PC

A laptop with a graphics chip thinks several times faster than a desktop CPU.
Otto can live on the always-on PC and use the laptop's model whenever the
laptop is on, and the PC's own model when it is closed or away:

```
OTTO_BRAINS=laptop=http://my-laptop:11435#qwen3:8b,this PC=http://127.0.0.1:11434#qwen3:4b
```

Each entry is `[name=]url[#model]`, best first. Otto checks a brain with a
4-second timeout, so a sleeping laptop costs him a few seconds, not minutes,
and he asks it again every minute. When the brain changes he says so in the
log, and the page shows which one he thinks with. The nightly review (diary,
memories, a new goal) waits up to `OTTO_REVIEW_WAIT` seconds for the first
brain before it uses another. Every brain needs the same `OTTO_EMBED_MODEL`
downloaded (`ollama pull nomic-embed-text`), so his memories stay comparable.

**On the laptop (Linux)**, start the gate that lends its model to Otto. Ollama
itself stays private; the gate passes Otto's requests to it on port 11435, only
from private addresses, and only while lending is switched on:

```bash
sh deploy/linux/install-lend.sh
sudo ufw allow from 192.168.0.0/16 to any port 11435 proto tcp
```

**The off switch.** The easiest one is on Otto's page: "Use the laptop: Yes / No".
It works from your phone too. "No" moves a thought in progress to the PC and takes
Otto's models out of the laptop's memory; "Yes" loads them again. The choice
survives a restart. Anyone who can open the page can press it.

The laptop has its own switch as well. Switch lending off there and the page
shows "No"; pressing "Yes" on the page switches it back on, also on the laptop.
Otto's thought in progress is cut off at once, the graphics chip is free, and he
thinks on the PC until you switch it back on (he notices within a minute):

```bash
python3 -m sim.lend off
python3 -m sim.lend on
```

The app menu has the same two switches ("Otto: leave my laptop alone", "Otto:
use my laptop"). `install-lend.sh --only-on-power` also stops lending while the
laptop runs on battery. The switch survives restarts. `install-lend.sh --remove`
undoes it all.

Ollama looks for the graphics chip only once, when it starts, and at boot it
can be too early and stay on the CPU. Check `ollama ps` (it should say
`100% GPU`), and let it wait for the GPU:

```bash
sudo install -m 644 deploy/linux/ollama-wait-gpu.conf /etc/systemd/system/ollama.service.d/wait-gpu.conf
sudo systemctl daemon-reload
```

**On the PC**, run the installer again with the laptop's address (its
Tailscale name, or its IP at home):

```powershell
powershell -ExecutionPolicy Bypass -File deploy\windows\install.ps1 -Model qwen3:8b -ThinkOn http://my-laptop:11435
```

Run it again without `-ThinkOn` to go back to the PC alone.

## Files

| Path | Role |
|---|---|
| `sim/world.py` | clock, places, needs, activities, move checks |
| `sim/mind.py` | perception, decisions, nightly review, instincts |
| `sim/memory.py` | events, memories with fading, diary, visitors |
| `sim/character.md` | Otto's starting character; a copy in `data/` evolves |
| `sim/run.py` | main loop, live and test modes |
| `sim/web.py` | tiny HTTP server: live events (SSE), talking, diary, gallery |
| `sim/backup.py` | daily backups of Otto's data |
| `web/index.html` | the 3D town and Otto's journal |
| `LESSONS.md` | what we learned: what to do and what not to do |
| `deploy/windows/` | install and uninstall scripts for a 24/7 Windows PC |
| `sim/lend.py`, `deploy/linux/` | lend a laptop's model to Otto, with an off switch |
