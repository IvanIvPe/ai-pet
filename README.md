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

Environment variables: `OTTO_MODEL` (default `qwen3:8b`), `OTTO_EMBED_MODEL`
(default `nomic-embed-text`), `OTTO_DATA` (where state and memory live,
default `data/`), `OLLAMA_HOST`.

`bench.py` measures how fast your machine runs the model and whether it
returns valid JSON: `python3 bench.py qwen3:8b 5`.

## Files

| Path | Role |
|---|---|
| `sim/world.py` | clock, places, needs, activities, move checks |
| `sim/mind.py` | perception, decisions, nightly review, instincts |
| `sim/memory.py` | events, memories with fading, diary, visitors |
| `sim/character.md` | Otto's starting character; a copy in `data/` evolves |
| `sim/run.py` | main loop, live and test modes |
| `sim/web.py` | tiny HTTP server: live events (SSE), talking, diary |
| `web/index.html` | the 3D town and Otto's journal |
