"""A tiny web server for the 3D view (stdlib only).

GET  /             -> web/index.html (and other files from web/)
GET  /events       -> Server-Sent Events: world state every tick + log lines
POST /say          -> {"name": "...", "text": "..."}: a visitor talks to Otto
POST /speed        -> {"scale": 5}: how fast game time runs
POST /laptop       -> {"on": false}: may Otto think on the laptop (the first of OTTO_BRAINS)?
POST /give         -> {"name": "..."}: give Otto an acorn (once per visitor per game day)
GET  /api/mind     -> character sheet, diary, memories (read only)
GET  /api/gallery  -> every drawing Otto made (read only)

Listens on 127.0.0.1 by default. With --host 0.0.0.0 it is reachable from your
home network (or Tailscale); keep it off the open internet unless you put a
proxy with HTTPS and rate limits in front of it.
"""
import asyncio
import json
import mimetypes
import os
import time

from .world import PLACES, clock

WEB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
MAX_BUFFER = 1 << 20
SAY_COOLDOWN = 3.0   # seconds between messages from one browser


class Web:
    def __init__(self, runner, port: int, host: str = "127.0.0.1"):
        self.r = runner
        self.port = port
        self.host = host
        self.clients: set[asyncio.StreamWriter] = set()
        self.last_say: dict[str, float] = {}
        runner.listeners.append(self.broadcast)

    async def start(self) -> None:
        await asyncio.start_server(self.handle, self.host, self.port)

    # ---- push ----
    def broadcast(self, item: dict) -> None:
        if not self.clients:
            return
        data = f"data: {json.dumps(item, ensure_ascii=False)}\n\n".encode()
        for w in list(self.clients):
            if w.is_closing() or w.transport.get_write_buffer_size() > MAX_BUFFER:
                self.clients.discard(w)
                w.close()
                continue
            w.write(data)

    # ---- http ----
    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
            lines = head.decode("latin-1").split("\r\n")
            method, path, _ = lines[0].split(" ", 2)
            headers = {k.strip().lower(): v.strip() for k, v in
                       (l.split(":", 1) for l in lines[1:] if ":" in l)}
            body = b""
            n = min(int(headers.get("content-length", "0") or 0), 4096)
            if n:
                body = await asyncio.wait_for(reader.readexactly(n), 10)
            path = path.split("?", 1)[0]

            if method == "GET" and path == "/events":
                await self.events(reader, writer)
                return
            if method == "POST" and path == "/say":
                peer = writer.get_extra_info("peername", ("?",))[0]
                await self.say(writer, body, peer)
            elif method == "POST" and path == "/give":
                await self.give(writer, body)
            elif method == "POST" and path == "/speed":
                await self.speed(writer, body)
            elif method == "POST" and path == "/laptop":
                await self.laptop(writer, body)
            elif method == "GET" and path == "/api/mind":
                await self.mind(writer)
            elif method == "GET" and path == "/api/gallery":
                await self.gallery(writer)
            elif method == "GET":
                await self.static(writer, path)
            else:
                await self.send(writer, 405, b"method not allowed")
        except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError, ValueError):
            pass
        finally:
            if writer not in self.clients:
                writer.close()

    async def send(self, writer, status: int, body: bytes, ctype: str = "text/plain; charset=utf-8") -> None:
        reason = {200: "OK", 204: "No Content", 400: "Bad Request", 404: "Not Found",
                  405: "Method Not Allowed", 429: "Too Many Requests"}.get(status, "OK")
        writer.write(f"HTTP/1.1 {status} {reason}\r\nContent-Type: {ctype}\r\n"
                     f"Content-Length: {len(body)}\r\nCache-Control: no-cache\r\n"
                     f"Connection: close\r\n\r\n".encode() + body)
        await writer.drain()

    async def events(self, reader, writer) -> None:
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
                     b"Cache-Control: no-cache\r\nConnection: keep-alive\r\n\r\n")
        hello = {"type": "hello", "places": {k: {"pos": v["pos"], "desc": v["desc"], "open": v.get("open")}
                                             for k, v in PLACES.items()},
                 "feed": list(self.r.feed)}
        writer.write(f"data: {json.dumps(hello, ensure_ascii=False)}\n\n".encode())
        await writer.drain()
        self.clients.add(writer)
        try:
            while await reader.read(1024):   # wait until the browser goes away
                pass
        finally:
            self.clients.discard(writer)
            writer.close()

    async def say(self, writer, body: bytes, peer: str) -> None:
        try:
            msg = json.loads(body or b"{}")
            name = " ".join(str(msg.get("name", "")).split())[:24]
            text = " ".join(str(msg.get("text", "")).split())[:280]
        except (ValueError, AttributeError):
            name = text = ""
        if not name or not text or ":" in name:
            await self.send(writer, 400, b"need a name and a message")
            return
        now = time.monotonic()
        if now - self.last_say.get(peer, 0) < SAY_COOLDOWN:
            await self.send(writer, 429, b"slow down a little")
            return
        self.last_say[peer] = now
        self.r.visitor_says(name, text)
        await self.send(writer, 204, b"")

    async def give(self, writer, body: bytes) -> None:
        try:
            name = " ".join(str(json.loads(body or b"{}").get("name", "")).split())[:24]
        except (ValueError, AttributeError):
            name = ""
        if not name or ":" in name:
            await self.send(writer, 400, b"need a name")
            return
        if not self.r.give_acorn(name):
            await self.send(writer, 429, "You already gave Otto an acorn today.".encode())
            return
        await self.send(writer, 204, b"")

    async def speed(self, writer, body: bytes) -> None:
        try:
            scale = float(json.loads(body or b"{}").get("scale"))
        except (ValueError, TypeError, AttributeError):
            await self.send(writer, 400, b"need a number")
            return
        self.r.set_speed(scale)
        await self.send(writer, 204, b"")

    async def laptop(self, writer, body: bytes) -> None:
        try:
            on = json.loads(body or b"{}").get("on")
        except (ValueError, AttributeError):
            on = None
        if not isinstance(on, bool):
            await self.send(writer, 400, b"need on: true or false")
            return
        if not self.r.use_laptop(on):
            await self.send(writer, 404, b"Otto has only one computer to think on")
            return
        await self.send(writer, 204, b"")

    async def mind(self, writer) -> None:
        from . import mind as m
        mem, now = self.r.mem, self.r.w.minutes
        data = {
            "character": m.character(),
            "diary": [{"when": clock(t), "text": x} for t, x in mem.diary(5)],
            "memories": [{"text": x["text"], "importance": x["importance"],
                          "strength": round(mem.strength(x, now), 1)}
                         for x in sorted(mem.all_memories(), key=lambda x: -mem.strength(x, now))],
        }
        await self.send(writer, 200, json.dumps(data, ensure_ascii=False).encode(), "application/json")

    async def gallery(self, writer) -> None:
        drawings = [{"n": i + 1, "subject": d.get("subject", "something"), "when": d.get("when", ""),
                     "sold": bool(d.get("sold"))} for i, d in enumerate(self.r.w.drawings)]
        await self.send(writer, 200, json.dumps({"drawings": drawings}, ensure_ascii=False).encode(),
                        "application/json")

    async def static(self, writer, path: str) -> None:
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        full = os.path.realpath(os.path.join(WEB_DIR, rel))
        if not full.startswith(os.path.realpath(WEB_DIR) + os.sep) or not os.path.isfile(full):
            await self.send(writer, 404, b"not found")
            return
        with open(full, "rb") as f:
            body = f.read()
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        await self.send(writer, 200, body, ctype)
