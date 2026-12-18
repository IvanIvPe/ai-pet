"""Lend this computer's model to Otto, with an off switch.

Run this on the laptop. It passes Otto's requests from your home network (or
Tailscale) to the Ollama on this computer, which itself stays private on 127.0.0.1.
While lending is off, it refuses them and Otto thinks on his own PC instead.

    python3 -m sim.lend              serve (port 11435); usually a user service does this
    python3 -m sim.lend off          stop lending now; a thought in progress is cut off
    python3 -m sim.lend on           lend again (Otto notices within a minute)
    python3 -m sim.lend toggle       switch between the two
    python3 -m sim.lend status

    --only-on-power   also refuse while the laptop runs on battery

The switch is a file (~/.config/otto/lend-off), so it survives restarts.
"Use the laptop: Yes" on Otto's page switches it on too (POST /lend/on with the
header X-Otto, which a web page from elsewhere cannot send).
Only private addresses may connect: 10.x, 172.16-31.x, 192.168.x, Tailscale 100.64/10.
"""
import argparse
import asyncio
import glob
import ipaddress
import os
import sys
import time

CONFIG = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "otto")
OFF_FILE = os.path.join(CONFIG, "lend-off")
OLLAMA = ("127.0.0.1", 11434)
ALLOWED = [ipaddress.ip_network(n) for n in
           ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10",
            "::1/128", "fd00::/8")]


def is_off() -> bool:
    return os.path.exists(OFF_FILE)


def on_battery() -> bool:
    mains = [p for p in glob.glob("/sys/class/power_supply/*")
             if _read(os.path.join(p, "type")) == "Mains"]
    return bool(mains) and not any(_read(os.path.join(p, "online")) == "1" for p in mains)


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def why_closed(only_on_power: bool) -> str:
    if is_off():
        return "lending is switched off on this computer"
    if only_on_power and on_battery():
        return "this computer is on battery"
    return ""


def set_off(off: bool) -> None:
    os.makedirs(CONFIG, exist_ok=True)
    if off:
        with open(OFF_FILE, "w", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M\n"))
    elif os.path.exists(OFF_FILE):
        os.remove(OFF_FILE)


def notify(text: str) -> None:
    """A desktop bubble when switched from the menu; harmless without a desktop."""
    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        os.system(f"notify-send -i computer 'Otto' '{text}' >/dev/null 2>&1")


class Gate:
    def __init__(self, only_on_power: bool):
        self.only_on_power = only_on_power
        self.open: set[asyncio.StreamWriter] = set()     # connections being passed through

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peername")[0]
        try:
            if not any(ipaddress.ip_address(peer.split("%")[0]) in n for n in ALLOWED):
                writer.close()
                return
            try:
                head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
            except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
                return
            if head.startswith(b"POST /lend/on ") and b"\r\nx-otto:" in head.lower():
                if is_off():
                    set_off(False)
                    print(f"[{time.strftime('%H:%M:%S')}] switched on from Otto's page", flush=True)
                    asyncio.get_running_loop().run_in_executor(
                        None, notify, "Switched on from his page: Otto may think on this laptop again.")
                await self.reply(writer, b"200 OK", '{"ok": true}')
                return
            closed = why_closed(self.only_on_power)
            if closed:
                await self.refuse(writer, closed)
                return
            try:
                up_r, up_w = await asyncio.open_connection(*OLLAMA)
            except OSError:
                await self.refuse(writer, "Ollama is not running on this computer")
                return
            self.open.add(writer)
            try:
                up_w.write(head)
                await asyncio.gather(self.pipe(reader, up_w), self.pipe(up_r, writer))
            finally:
                self.open.discard(writer)
                up_w.close()
        except Exception:
            pass
        finally:
            writer.close()

    async def pipe(self, src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
        try:
            while data := await src.read(65536):
                dst.write(data)
                await dst.drain()
        except (OSError, asyncio.IncompleteReadError):
            pass
        finally:
            if dst.can_write_eof():
                try:
                    dst.write_eof()
                except OSError:
                    pass

    async def refuse(self, writer, why: str) -> None:
        await self.reply(writer, b"503 Service Unavailable", f'{{"error": "{why}"}}')

    async def reply(self, writer, status: bytes, text: str) -> None:
        body = text.encode()
        writer.write(b"HTTP/1.1 %s\r\nContent-Type: application/json\r\n"
                     b"Content-Length: %d\r\nConnection: close\r\n\r\n%s" % (status, len(body), body))
        try:
            await writer.drain()
        except OSError:
            pass

    async def watch(self) -> None:
        """When lending is switched off, cut off what is running so the GPU is free at once."""
        was = ""
        while True:
            closed = why_closed(self.only_on_power)
            if closed != was:
                print(f"[{time.strftime('%H:%M:%S')}] {'closed: ' + closed if closed else 'lending'}", flush=True)
                was = closed
            if closed:
                for w in list(self.open):
                    w.transport.abort()
            await asyncio.sleep(0.5)


async def serve(host: str, port: int, only_on_power: bool) -> None:
    gate = Gate(only_on_power)
    server = await asyncio.start_server(gate.handle, host, port)
    print(f"Lending this computer's model to Otto on port {port}. "
          f"Switch: python3 -m sim.lend off / on", flush=True)
    async with server:
        await asyncio.gather(server.serve_forever(), gate.watch())


def main() -> None:
    p = argparse.ArgumentParser(description="Lend this computer's model to Otto.")
    p.add_argument("command", nargs="?", default="serve", choices=["serve", "on", "off", "toggle", "status"])
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=11435)
    p.add_argument("--only-on-power", action="store_true")
    a = p.parse_args()
    if a.command == "serve":
        try:
            asyncio.run(serve(a.host, a.port, a.only_on_power))
        except KeyboardInterrupt:
            pass
        return
    if a.command == "toggle":
        a.command = "on" if is_off() else "off"
    if a.command in ("on", "off"):
        set_off(a.command == "off")
        msg = ("Otto thinks on his own PC now. Your laptop is yours." if a.command == "off"
               else "Otto may think on this laptop again.")
        print(msg)
        notify(msg)
        return
    closed = why_closed(a.only_on_power)
    print(f"off ({closed})" if closed else "on: Otto may think on this computer")
    sys.exit(1 if closed else 0)


if __name__ == "__main__":
    main()
