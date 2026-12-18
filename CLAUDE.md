# Otto (ai-pet): notes for Claude

Otto is a hedgehog who lives on his own in Lindenhollow, a small 3D town. A local
model (Ollama) chooses his moves; the world, his needs and his memory are plain
Python. See README.md for how it works and LESSONS.md for what went wrong before.
Read LESSONS.md before changing anything.

The owner works on this repo from two computers, each with its own Claude
conversation. This file and LESSONS.md are what those conversations share, so
keep both up to date when something important changes.

## Rules

- **Commits:** the owner, IvanIvPe, is the only author, committer and
  contributor. No `Co-Authored-By` lines and no mention of Claude or AI in
  commit messages or PR descriptions. Check `git config user.name` before the
  first commit on a machine. Split work into logical commits with plain
  messages, and push to `main` on origin.
- **The repository is public:** no `data/`, IP addresses, emails, keys,
  machine names or visitors' words in commits.
- **Language:** the owner writes in Serbian; answer in Serbian (Latin script).
  Code, comments, commit messages and docs are in English.
- **Otto's life is `data/`.** It is not in git. Never edit it while Otto runs,
  never delete it, and never run a second live Otto with a copy of it.

## Where things run

- **The Windows PC** runs Otto 24/7: Task Scheduler tasks "Otto" and
  "Otto - Ollama", set up by `deploy\windows\install.ps1`. His real `data\`
  is there, with daily backups (`sim/backup.py`). After pulling new code,
  restart him with `deploy\windows\restart.ps1`; the log is `data\otto.log`.
  `deploy\windows\stop.ps1` switches him off without administrator rights;
  `restart.ps1` starts him again.
- **The Linux laptop** (Radeon 880M iGPU through ROCm; qwen3:8b reads about
  290 tok/s and writes about 9 tok/s there, a decision takes about 9 s) lends its model
  to Otto through the gate `sim/lend.py` (user service `otto-lend`, port
  11435). The owner switches it with `python3 -m sim.lend off` / `on` or from
  the app menu. Ollama on the laptop stays on 127.0.0.1.
- Otto uses the laptop while it answers and the PC's own model otherwise
  (`OTTO_BRAINS`, set by `install.ps1 -ThinkOn`).

## Working

- Pull before you start, push when you are done, so the other computer's
  conversation sees the same code.
- Test on a copy and another port, never on the live Otto:
  `OTTO_DATA=<temp dir> python3 -m sim.run --no-llm --port 8766`, or
  `--test 3000 --port 0` to simulate quickly. `--no-llm` tests only the world;
  prompt changes need a run with the real model, more than once.
- On the CPU-only PC, do not run model tests while the live Otto thinks:
  Ollama answers one request at a time.
- Stop only the test processes you started.

## Current state

Update this section when it changes.

- Running: Otto on the PC, thinking on the laptop (since 2026-12-18); the first
  thoughts took 15-22 s there because Ollama had started on the CPU (fixed, see
  below). The PC's own model takes over when the laptop
  does not answer (tested with a separate process and an address that refuses).
- The PC reaches the laptop over Tailscale, by its short name: the full
  `.ts.net` name gets a 403. The laptop's firewall allows port 11435 on
  `tailscale0`.
- Tailscale on the PC starts only when the owner logs in to Windows, so after a
  reboot Otto thinks on the PC until then.
- There are two switches: "Use the laptop" on the page (kept on the PC) and
  `sim.lend off` on the laptop. Both must be on for Otto to think there. The page
  checks the laptop every 10 s and shows "No" when it is switched off there;
  "Yes" on the page turns the laptop's switch on too (`POST /lend/on` to the gate).
  After changing `sim/lend.py`, run `systemctl --user restart otto-lend` there.
- The first nightly review since then took about a minute.
- Since 2026-12-18 the laptop's Ollama waits for the GPU at boot
  (`deploy/linux/ollama-wait-gpu.conf` in `/etc/systemd/system/ollama.service.d/`).
  Check with `ollama ps`: PROCESSOR should say 100% GPU. Measured with real
  decisions: GPU median 9 s, CPU 26 s; the nightly review was faster on the CPU
  (21 s vs 35 s), but it runs once a night.
- The laptop's NPU was tried on 2026-12-18 with FastFlowLM 1.0.16 (qwen3:8b,
  JSON schema works): a decision took a median of 13 s against 9 s on the GPU
  (NPU reading about 170 tok/s, writing about 8-9 tok/s), so Otto stays on the
  GPU through Ollama. The NPU would only be worth it to keep the GPU free.
- Known weakness: the 8B model sometimes says things he did not do.
