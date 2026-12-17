"""Benchmark: speed + structured "choose moves" output from a local Ollama model."""
import json, sys, time, urllib.request

MODEL = sys.argv[1] if len(sys.argv) > 1 else "qwen3:8b"
RUNS = int(sys.argv[2]) if len(sys.argv) > 2 else 5

SCHEMA = {
    "type": "object",
    "properties": {
        "moves": {
            "type": "array", "minItems": 1, "maxItems": 3,
            "items": {"type": "object", "properties": {
                "move": {"type": "string", "enum": ["walk_to", "eat", "sleep", "draw", "talk", "rest", "read_note"]},
                "target": {"type": "string"},
                "reason": {"type": "string"}},
                "required": ["move", "target", "reason"]}},
        "say": {"type": "string"},
    },
    "required": ["moves", "say"],
}

SYSTEM = ("You are Otto, a small curious creature living in a tiny town. "
          "Each turn you see your situation and the moves available. "
          "Pick 1-3 moves and say one short sentence out loud.")
USER = """Time: 18:40, sunset. Location: town square.
Needs: hunger 72/100 (high), energy 35/100, joy 50/100.
Nearby: bakery (open), bench, a visitor named Ana who just said "Hi Otto, what are you drawing today?"
Current activity: idle.
Available moves: walk_to(place), eat(food), sleep(place), draw(subject), talk(person), rest(place), read_note(id)."""


def call():
    body = json.dumps({
        "model": MODEL, "stream": False, "think": False, "format": SCHEMA,
        "options": {"temperature": 0.8, "num_ctx": 4096},
        "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": USER}],
    }).encode()
    req = urllib.request.Request("http://127.0.0.1:11434/api/chat", body, {"Content-Type": "application/json"})
    t = time.time()
    r = json.load(urllib.request.urlopen(req, timeout=300))
    return r, time.time() - t


ok = 0
for i in range(RUNS):
    r, wall = call()
    gen_tps = r["eval_count"] / (r["eval_duration"] / 1e9)
    pp_tps = r["prompt_eval_count"] / max(r["prompt_eval_duration"] / 1e9, 1e-9)
    try:
        out = json.loads(r["message"]["content"]); ok += 1; valid = "OK"
    except Exception:
        out, valid = r["message"]["content"], "BAD JSON"
    print(f"[{i+1}] {wall:5.1f}s total | gen {gen_tps:5.1f} tok/s | prompt {pp_tps:6.1f} tok/s | {valid}")
    if i == 0:
        print(json.dumps(out, ensure_ascii=False, indent=2))
print(f"valid JSON: {ok}/{RUNS}")
