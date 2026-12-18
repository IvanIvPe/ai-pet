# What we learned making Otto

Read this before changing Otto or starting a similar project. Each lesson comes
from something that really happened here. Add to it when something new bites.

## The short version

**Do**
- Measure before optimizing.
- Let the world enforce the rules; let the model only choose.
- Give every model call a timeout, a check on its answer and a fallback.
- Test on a copy of `data/`, on another port.
- Look at visual changes from several angles before calling them done.

**Don't**
- Don't run model tests in parallel with the live Otto on a CPU-only PC.
- Don't trust a prompt rule alone: check the answer in code too.
- Don't edit the live `data/` files while Otto runs.
- Don't put examples in a prompt that you would not want copied word for word.

## The model (small, local, on a CPU)

- **Ollama looks for the GPU only once, when it starts.** On the laptop it
  started a second before the graphics driver was ready and ran on the CPU all
  day, three times slower, without any error. Check `ollama ps` after a boot;
  `deploy/linux/ollama-wait-gpu.conf` makes it wait for the GPU.
- **Measure whole decisions, not only tokens per second.** On the laptop the GPU
  writes slower than the CPU (9 vs 14 tok/s) but reads four times faster, so a
  real decision took 9 s on the GPU and 26 s on the CPU.
- **The NPU is not faster here.** FastFlowLM ran qwen3:8b on the laptop's NPU
  with a working JSON schema, but a decision took 13 s against 9 s on the GPU:
  it reads slower (about 170 vs 290 tok/s) and writes about as fast, because
  all three share the same memory.
- **A model loaded with `num_gpu: 0` stays on the CPU** for every later request
  until it is unloaded (`keep_alive: 0`). Unload it after such a test.

- **Output length is what costs time.** Our decisions were about 150 tokens,
  mostly a "reason" for every move. Removing the reasons and limiting the
  thought to 12 words gave about 50 tokens, and writing took 14-20 s instead of
  77-99 s in the same kind of test.
- **Keep the fixed part of the prompt first** (character, then rules). Ollama
  reuses it. The same prompt took 56-77 s to read the first time and under 1 s
  when cached.
- **Ollama answered one request at a time in our setup.** A test and the live
  Otto wait for each other. Our tests once made his nightly review time out and
  cost him a diary entry. Run one test at a time and expect him to be slower.
- **It copies examples.** With the boat as the example of a goal, it chose the
  boat again. Describe the shape of a good answer instead.
- **It picks chores as goals** ("draw the fountain and sell it") unless told
  what does not count. `goal_problem()` also rejects chores and repeats, and
  `FALLBACK_GOALS` makes sure he always gets a real goal.
- **A refusal must say what to do instead.** "You can't do that" made him repeat
  the move. "Walk to the studio first, then draw()" fixed it.
- **It sometimes says nothing to a visitor.** The code now adds a greeting.
- **`keep_alive` must be a number (`-1`), not the text `"-1"`,** or Ollama
  answers HTTP 400.

- **A thought takes minutes of his time, so check the world again when it ends.**
  Otto once fell asleep during a thought, and the finished plan made him walk
  in his sleep. `think()` now drops a plan that arrives while he is asleep.
- **A new plan must not undo progress.** Replanning restarted his walk home from
  the beginning each time, so he never reached his food.

- **Say when something is ready, with the exact moves, at the end of the prompt.**
  He had the paint, but went to the library to read about painting.
- **Use one check for repeats everywhere.** The model's goals went through
  `goal_problem()`, but the ready-made ones were compared by exact title, so he
  built the same bench twice.

- **A move that is always allowed becomes a habit.** He rested up to seven times a
  day with plenty of energy, because "I should rest a bit" is an easy answer, and
  his diary's "I am tired" fed it. The world now refuses rest() above 60 energy and
  an early bedtime, and names other moves. The energy drain itself was fine.
- **Check that the ready-made goals have not run out.** He had finished all six and
  his own ideas were repeats, so he had 91 acorns, no goal and nothing to buy.

## Running 24/7 on Windows

- **Stopping the scheduled task does not stop Python.** It only ends `cmd.exe`;
  the old `python.exe` keeps the port. `Stop-Otto` in `common.ps1` ends both.
- **Admin prompts cannot be approved from a phone.** Anything needed remotely
  must work without admin. That is why Otto restarts himself when
  `data/restart.request` appears (exit code 75), and switches himself off when
  `data/stop.request` appears (exit code 0).
- **Don't count on Task Scheduler to restart a crashed program.** The launcher
  loops by itself: 75 = restart now, 0 = stop, anything else = wait 30 s and retry.
- **`cmd.exe` reads a running `.cmd` file by position.** Never insert or remove
  text above the line it is on. Append, or replace with text of the same length.
- **Windows will not replace a file that another thread has open.** Reading
  `state.json` for a backup could make Otto's own save fail, so the backup takes
  the state from memory.
- **A blocked socket read cannot be woken reliably from another thread.** Wait
  with `select()` in short steps and check for a cancel in between.
- **PowerShell 5.1 writes a BOM with `-Encoding utf8`,** and Python's `json`
  then refuses the file. Write JSON with Python.
- **Use Python from python.org,** not the Microsoft Store version, and open a
  new terminal after installing so it sees the new PATH.
- **Reach another computer by its short Tailscale name, not its home address.**
  The two computers were on different networks, where no firewall rule helps,
  and home addresses change. Ollama answers 403 to the full `.ts.net` name.
- **If Tailscale says "starting" forever on Windows, check its tray app.** The
  service was running, but it connected only once the app was started.

## Keeping his life safe

- `data/` is his whole life and is not in git. `sim/backup.py` copies it daily.
- **A backup on the same disk is not a real backup.** A OneDrive folder exists even
  when nobody is signed in, and then nothing leaves the PC. Check that it does.
- Use SQLite's own backup function for `memory.db`, not a plain file copy.
- Write to a `.partial` folder and rename it, so half a backup never counts.
- Hold the memory lock only for the quick local copy, never for a cloud folder.
- New fields in `World` need a default, so old `state.json` files still load.

## How Otto looks

- **Cute means simple.** The first redesign had about 250 thin two-tone spines
  and a long snout, and looked like a pincushion. What worked: round body, big
  face, big eyes with a highlight, small nose, pink cheeks, chunky soft spines.
- **Check the default camera first.** It looks down from far away, so the face
  must not hide behind the spines, and small details disappear.
- **Use a preview page** that shows him from several sides and in every outfit
  at once. It found the scarf that looked like a swimming ring.
- **Clothes are fitted to his shape.** Change the head or body and every item
  has to be checked again.
- Use an `InstancedMesh` for repeated parts (spines, grass, stones) so phones cope.

- **Watching him on his own PC costs him thinking time.** The first new map drew
  240,000 triangles a frame and kept the graphics chip busy. Keep far scenery
  simple and without shadows, cap the frame rate, and measure before and after.
- **Never give two elements on the page the same `id`.** The status line and the
  diary window were both called `mind`, so the diary button did nothing.
- **"Off" must also free the memory.** The first laptop switch stopped the thinking
  but left 7 GB of models loaded for half an hour. Check `/api/ps` on that computer.
- **A status on the page needs its own refresh.** The laptop's state was updated
  only after a thought, so while Otto slept the page went on saying "on laptop"
  after the owner had switched it off there. `watch_laptop()` now asks every 10 s.

## Adding a new move

1. `sim/world.py`: `MOVES` (what the model reads), `check()` with a helpful
   refusal, the duration in `start()`, the result in `_finish()`.
2. `snapshot()` if the page needs to know about it.
3. `sim/mind.py`: mention it in `perceive()` if it depends on his situation.
4. `web/index.html`: a line in `VERB`, and the 3D part.
5. Test with a hand-written plan first, then with the model.

## Testing and releasing

```powershell
# a copy of Otto, without the model, that cannot touch the real one
$env:OTTO_DATA = "$env:TEMP\otto-test"
python -m sim.run --no-llm --port 8766

# simulate 3000 game minutes as fast as possible
python -m sim.run --no-llm --test 3000 --port 0
```

- `--no-llm` tests the world, not the model. Prompt changes need a real model run.
- One good model answer is not proof. Run it a few times.
- Restart with `deploy\windows\restart.ps1`, then read `data\otto.log`.
- Commits carry only the owner's name, with no AI co-author line.
- The repository is public: no addresses, emails, keys or `data/` in commits.

## Working with several agents

- Give each agent its own part of a file, its own port and its own data copy.
- Two agents in one file works only with small edits. Never write back an old
  copy of the whole file.
- A second agent as reviewer was worth it: it found a backup error we had missed.
