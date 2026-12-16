"""Local panel. Only an explicit start opens a Skydive session, with one phone and one operator."""

import asyncio as aio
import base64
import contextlib
import io
import json
import logging
import secrets
import time

from aiohttp import WSMsgType, web
from PIL import Image, ImageChops

from actions import Decoder, label, manual, phone_gesture, swipe, valid
from calc_check import inspect as calc_layout
from control import ROOT, SOCK
from rtc import Halt, Session

logging.disable(logging.CRITICAL)
HOST = "127.0.0.1:8766"
ORIGIN = "http://" + HOST
current = None


class TargetLost(Halt):
    """Pointer validation failed before the button was pressed."""


class StaleFrame(Halt):
    """The target moved before input. Discard its gesture, not the WebRTC session."""


NAVIGATION = {"home", "apps", "back", "spotlight"}
DEVICE_CONTEXT = (
    "You are controlling an iPhone via Bluetooth. To open an app that is not visible, "
    "use the Spotlight hotkey (Command+Space) once, then click its suggested icon "
    "or type the app name in English in Spotlight. Do not repeat a shortcut while the screen is changing. "
    "Use Home to return to the Home Screen. "
)


async def adapter(op, **kwargs):
    async with aio.timeout(15 if op not in ("status", "frame", "stop") else 2):
        reader, writer = await aio.open_unix_connection(str(SOCK), limit=6 * 1024 * 1024)
        try:
            writer.write(json.dumps(dict(op=op, **kwargs)).encode() + b"\n")
            await writer.drain()
            res = json.loads(await reader.readline())
            if not res.get("ok"):
                if res.get("error") == "pointer":
                    raise TargetLost("Pointer not verified.")
                if res.get("error") == "changed":
                    raise StaleFrame("Screen moved before input.")
                raise Halt(
                    {
                        "link": "Check Bluetooth and AirPlay.",
                        "pointer": "Pointer not verified. Input cancelled.",
                        "cancel": "Cancelled.",
                        "size": "Screen rotated.",
                        "busy": "Device busy.",
                        "invalid": "Unsupported action.",
                        "clipboard": "Clipboard unavailable.",
                    }.get(res.get("error"), "Input not verified. Check your phone before retrying.")
                )
            return res
        finally:
            writer.close()


async def read_frame(epoch):
    f = await adapter("frame")
    if f.get("epoch") != epoch:
        raise Halt("Mirroring changed.")
    return base64.b64decode(f["image"], validate=True)


def verify(s):
    if not s["keyboard"] or not s["mirror"] or s.get("rejected"):
        raise Halt("Connect Bluetooth and AirPlay first.")


def thumb(b):
    im = Image.open(io.BytesIO(b))
    im.draft("L", (72, 156))
    return im.convert("L").resize((72, 156))


def changed(before, after):
    a = Image.open(io.BytesIO(before))
    b = Image.open(io.BytesIO(after))
    if a.size != b.size:
        return True
    histogram = ImageChops.difference(thumb(before), thumb(after)).histogram()
    return sum(histogram[28:]) > sum(histogram) * 0.022


def calculator_key(a, b, enabled=True):
    if not enabled:
        return False
    # A changing result does not move the keys on the basic calculator.
    im, rows = calc_layout(b)
    if im.size != (720, 1560) or len(rows) != 5:
        return False
    if any(
        abs(x - 153) > 3 or abs(y - 180.5 - i * 41) > 4 or not 29 <= n <= 40
        for i, (x, y, n) in enumerate(rows)
    ):
        return False
    if max(im.getpixel((355, 608))) > 50:
        return False
    return any(
        (a["x"] - x) ** 2 + (a["y"] - y) ** 2 < 44**2
        for x in (105, 274, 445, 614)
        for y in (723, 887, 1051, 1215, 1379)
    )


def automatic(a, b, enabled):
    if not enabled:
        return False
    return a["op"] in {
        "home",
        "apps",
        "back",
        "spotlight",
        "tap",
        "drag",
        "swipe",
        "hold",
        "type",
        "key",
        "double",
        "pointer",
        "combo",
        "paste",
    }


def matches(a, b, action):
    if a == b or not changed(a, b):
        return True
    if action["op"] == "tap" and calculator_key(action, a) and calculator_key(action, b):
        return True
    if action["op"] in ("type", "key", "combo") and difference(a, b) < 0.12:
        return True
    if action["op"] in ("tap", "hold", "drag", "pointer", "double"):
        x, y = action["path"][0] if action["op"] == "drag" else (action["x"], action["y"])
        im1 = Image.open(io.BytesIO(a))
        im2 = Image.open(io.BytesIO(b))
        if im1.size != im2.size:
            return False
        r = max(16, min(im1.size) // 16)
        box = (x - r, y - r, x + r, y + r)
        hist = ImageChops.difference(
            im1.crop(box).convert("L"), im2.crop(box).convert("L")
        ).histogram()
        return sum(hist[42:]) < sum(hist) * 0.12
    return False


def difference(before, after):
    return sum(ImageChops.difference(thumb(before), thumb(after)).histogram()[32:]) / (72 * 156)


async def observe(source, before):
    # Return on evidence of an effect. No idle/stability interval is required.
    # The remote video track continues independently while HID sends input.
    deadline = time.monotonic() + 0.78
    while True:
        latest = await source()
        if difference(before, latest) > 0.003:
            return latest, True
        if time.monotonic() >= deadline:
            return latest, False
        await aio.sleep(0.055)


class Controller:
    def __init__(self, ws):
        self.ws = ws
        self.pending = None
        self.task = None
        self.session = None
        self.alive = True
        self.epoch = None
        self.actions = 0
        self.dec = Decoder()
        self.cooldown = 0
        self.auto = False
        self.since = 0
        self.hover = None
        self.live = False
        self.voice = False
        self.followup_at = 0
        self.boundary = 0
        self.refresh_at = None
        self.refreshes = 0
        self.discarded_until = 0

    async def notify(self, kind, **data):
        if self.alive and not self.ws.closed:
            await self.ws.send_json({"kind": kind, **data})

    async def followup(self, text):
        if not self.voice or not self.session or not self.session.ready.is_set():
            return
        if not isinstance(text, str) or not text.strip() or len(text) > 600:
            return
        self.safe()
        self.followup_at = time.time()
        self.boundary = self.followup_at
        self.dec = Decoder()
        self.hover = None
        self.refresh_at = None
        self.refreshes = 0
        self.session.text(text.strip())
        await self.notify("accepted")

    async def stop(self):
        self.alive = False
        self.pending = None
        if self.session:
            self.session.fail("Stopped.")
        if self.task:
            self.task.cancel()
        with contextlib.suppress(Exception):
            await adapter("stop")
        if self.task:
            await aio.gather(self.task, return_exceptions=True)
        if self.session:
            await self.session.close()
        if not self.ws.closed:
            await self.ws.close()

    async def source(self):
        s = await adapter("status")
        verify(s)
        if s["epoch"] != self.epoch or not self.alive:
            raise Halt("AirPlay changed.")
        return await read_frame(self.epoch)

    def safe(self):
        valid(self.alive and not self.ws.closed, "Control stopped.")
        if self.session and self.session.ended.is_set():
            raise Halt(self.session.error or "Session closed.")

    async def confirm(self, action):
        token = secrets.token_hex(12)
        future = aio.get_running_loop().create_future()
        self.pending = (token, future)
        await self.notify("confirm", label=label(action), code=token, op=action["op"])
        until = time.monotonic() + 14
        try:
            while not future.done():
                self.safe()
                if time.monotonic() > until:
                    raise Halt("Confirmation expired.")
                await aio.wait([future], timeout=0.12)
            if action["op"] == "paste":
                action["allowClipboard"] = True
        finally:
            self.pending = None

    async def perform(self, action, frame, direct=False):
        op = action["op"]
        self.safe()
        w, h = Image.open(io.BytesIO(frame)).size
        needs = not direct and not automatic(action, frame, self.auto)
        if needs or (direct and op == "paste"):
            await self.confirm(action)
        elif op == "paste":
            action["allowClipboard"] = True
        self.safe()
        before = frame if direct and op != "paste" else await self.source()
        if not matches(frame, before, action):
            raise StaleFrame("The target moved. Please select it again.")
        self.safe()
        await self.notify("acting", label=label(action), step=self.actions + 1)
        self.safe()
        started = input_start = time.time()
        result = await adapter(**action, w=w, h=h, epoch=self.epoch)
        self.actions += 1
        self.safe()
        self.cooldown = time.time()
        if op not in NAVIGATION:
            # An AirPlay round trip often exceeds the input time. The video track
            # already fetches the next frame, so don't block a second tap on it.
            after = before if direct else await self.source()
            effect = None if direct else difference(before, after) > 0.003
        else:
            after, effect = await observe(self.source, before)
        if op == "spotlight" and not effect:
            after = await self.source()
            if difference(before, after) < 0.012:
                for _ in range(2):
                    self.safe()
                    await adapter("home", w=w, h=h, epoch=self.epoch)
                    await aio.sleep(0.45)
                base = await self.source()
                self.safe()
                started = time.time()
                await adapter(**swipe(0, h * 0.42, (w, h)), w=w, h=h, epoch=self.epoch)
                self.cooldown = time.time()
                after, effect = await observe(self.source, base)
            else:
                effect = True
        self.safe()
        if op in NAVIGATION or (after != before and difference(before, after) > 0.16):
            self.boundary = max(self.boundary, started)
        self.refresh_at = None
        self.refreshes = 0
        self.since = time.monotonic()
        await self.notify(
            "done",
            step=self.actions,
            op=op,
            landed=result.get("landed"),
            effect=effect,
            manual=direct,
            elapsed=round((time.time() - input_start) * 1000),
        )
        return after, effect

    async def refresh_target(self, ts):
        # A batch can contain many moves and a release with the same frame ID.
        # Keep complete gestures on newer frames, never replay partial ones.
        if ts < self.followup_at or ts <= self.discarded_until:
            return
        if self.dec.last and self.dec.last[1] / 1000 - 2208988800 > ts:
            return
        self.discarded_until = ts
        self.dec = Decoder()
        self.hover = None
        if self.refresh_at is None and self.refreshes < 2:
            self.refresh_at = time.monotonic()
            self.since = self.refresh_at
            await self.notify("refresh")

    async def check_progress(self, session):
        # Fresh commands are accepted immediately. Only nudge an idle model,
        # after it has received a new frame, without replaying the initial task.
        if self.refresh_at is None or time.monotonic() - self.refresh_at < 0.6:
            return
        if not session.frames or session.frames[-1][0] <= max(self.boundary, self.discarded_until):
            return
        self.safe()
        session.text(
            "The iPhone screen changed. An outdated input was skipped. Look at the current screen and continue only the unfinished part of the same request. Do not repeat completed steps. If the goal is already visible, stop."
        )
        self.refresh_at = None
        self.refreshes += 1
        self.since = time.monotonic()

    async def run(self, d):
        try:
            st = await adapter("status")
            verify(st)
            self.epoch = st["epoch"]
            if d.get("type") == "manual":
                frame = await self.source()
                size = Image.open(io.BytesIO(frame)).size
                valid(
                    self.epoch == d.get("epoch") and list(size) == d.get("size"), "Preview expired."
                )
                act = manual(d.get("action"), size)
                await self.perform(act, frame, True)
                return
            voice = d.get("voice") is True
            prompt = d.get("text", "")
            valid(isinstance(prompt, str) and len(prompt) <= 600 and (voice or prompt.strip()))
            self.auto = d.get("auto") is True
            self.voice = voice
            self.live = voice and d.get("one") is not True
            self.session = s = Session(self.source, voice)
            if voice:
                s.output = self.ws.send_bytes
            await s.open()
            self.safe()
            await self.notify("ready", voice=voice)
            if prompt:
                s.text(DEVICE_CONTEXT + prompt.strip())
            elif voice:
                s.text(DEVICE_CONTEXT + "Wait for my spoken instructions before taking any action.")
            self.since = time.monotonic()
            while self.alive:
                self.safe()
                now = time.monotonic()
                if not voice and now - self.since > (
                    8 if self.refreshes else 5 if self.actions else 18
                ):
                    await self.notify("idle", count=self.actions)
                    return
                try:
                    tag, c, ntp = await aio.wait_for(s.events.get(), 0.065 if self.hover else 0.10)
                except TimeoutError:
                    if (
                        self.hover
                        and not self.dec.drag
                        and time.monotonic() - self.hover[0] >= 0.06
                    ):
                        _, point, frame, target_time = self.hover
                        self.hover = None
                        if self.auto:
                            try:
                                await self.perform(
                                    {"op": "pointer", "x": point[0], "y": point[1]}, frame
                                )
                            except (StaleFrame, TargetLost):
                                await self.refresh_target(target_time)
                    await self.check_progress(s)
                    continue
                if tag == "accepted":
                    await self.notify("accepted")
                    continue
                if tag != "cmd":
                    continue
                if self.live and c.get("type") == "computer.finish":
                    self.dec = Decoder()
                    self.hover = None
                    self.refresh_at = None
                    self.refreshes = 0
                    self.boundary = time.time()
                    self.followup_at = self.boundary
                    await self.notify("listening")
                    continue
                if c.get("type") in ("computer.stop", "computer.hangup", "computer.finish"):
                    await self.notify("idle", count=self.actions)
                    return
                if (
                    not ntp
                    and s.frames
                    and c.get("type")
                    in (
                        "computer.wait",
                        "computer.sleep",
                        "computer.release",
                        "computer.inspect",
                        "computer.clear",
                    )
                ):
                    ntp = int((s.frames[-1][0] + 2208988800) * 1000)
                if type(ntp) is not int and self.live:
                    self.dec = Decoder()
                    self.hover = None
                    await self.notify(
                        "notice", text="Waiting for the latest frame. Still listening."
                    )
                    continue
                valid(type(ntp) is int, "Missing screen timestamp.")
                ts = ntp / 1000 - 2208988800
                kind = c.get("type")
                if kind in ("computer.confirm", "computer.cancel_confirmation"):
                    raise Halt("Check the confirmation on your iPhone.")
                if ts < self.boundary or ts <= self.discarded_until or ts < self.cooldown - 2.2:
                    await self.refresh_target(ts)
                    continue
                valid(s.frames, "No reference screen.")
                at, frame = min(s.frames, key=lambda item: abs(item[0] - ts))
                if abs(at - ts) >= 0.4 or not -0.5 <= time.time() - ts < 3.8:
                    await self.refresh_target(ts)
                    continue
                # A click or relative move after a discarded move has no reliable target.
                orphan = (
                    kind in ("computer.drag", "computer.click", "computer.double_click")
                    and self.dec.last is None
                    and "x" not in c
                )
                relative = (
                    kind == "computer.move"
                    and self.dec.cursor is None
                    and any(
                        isinstance(c.get(axis), dict) and "relative" in c[axis]
                        for axis in ("x", "y")
                    )
                )
                if (orphan or relative) and (self.boundary or self.discarded_until):
                    await self.refresh_target(ts)
                    continue
                self.hover = None
                try:
                    a = self.dec.decode(c, ntp, s.size, s.original)
                except Halt:
                    if not self.live:
                        raise
                    self.dec = Decoder()
                    self.hover = None
                    await self.notify("notice", text="Unsupported input skipped. Still listening.")
                    continue
                if self.dec.moved:
                    self.refresh_at = None
                    x, y = self.dec.moved
                    await self.notify("move", x=x, y=y, w=s.size[0], h=s.size[1])
                    if s.frames and not self.dec.drag and self.auto:
                        self.hover = (
                            time.monotonic(),
                            [
                                round(v * a / b)
                                for v, a, b in zip((x, y), s.original, s.size, strict=False)
                            ],
                            frame,
                            ts,
                        )
                if not a:
                    continue
                a = phone_gesture(a, s.original)
                if a["op"] == "pause":
                    await aio.sleep(a["ms"] / 1000)
                    self.since = time.monotonic()
                    continue
                if a["op"] == "end":
                    await self.notify("idle", count=self.actions)
                    return
                if a["op"] == "overlay":
                    await self.notify("overlay", drawing=a["drawing"])
                    continue
                if a["op"] == "system":
                    if a["name"] == "inspect":
                        await self.source()
                    elif a["name"] in ("confirm", "cancel_confirmation"):
                        raise Halt("Check the confirmation on your iPhone.")
                    else:
                        await self.notify(
                            "notice", text="Desktop app action unavailable on iPhone."
                        )
                    continue
                if a["op"] in ("drag", "swipe"):
                    await self.notify("path", points=a["path"], size=list(s.original))
                try:
                    _latest, effect = await self.perform(a, frame)
                except (StaleFrame, TargetLost):
                    await self.refresh_target(ts)
                    continue
                prev = self.dec
                self.dec = Decoder()
                if ts >= self.boundary:
                    self.dec.cursor = prev.cursor
                    if a["op"] in ("tap", "pointer"):
                        self.dec.last = prev.last
                if not effect and self.auto and a["op"] in NAVIGATION:
                    await self.notify(
                        "notice", text="Navigation sent. Checking the current screen…"
                    )
                if d.get("one") is True:
                    await self.notify("idle", count=self.actions)
                    return
        except Halt as e:
            await self.notify("error", text=str(e))
        except Exception:  # noqa: BLE001 - keep internal errors out of browser responses
            await self.notify(
                "error", text="Connection or device error. Check the screen before retrying."
            )
        finally:
            if self.alive and not self.ws.closed:
                await self.ws.close()


async def control(request):
    global current
    if current is not None:
        raise web.HTTPConflict()
    ws = web.WebSocketResponse(max_msg_size=65536, heartbeat=5, compress=False)
    obj = Controller(ws)
    current = obj
    try:
        await ws.prepare(request)
        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                if obj.session and obj.session.audio and len(msg.data) % 2 == 0:
                    obj.session.talk(msg.data)
                continue
            if msg.type != WSMsgType.TEXT:
                break
            d = msg.json()
            t = d.get("type")
            if t in ("start", "manual") and obj.task is None:
                obj.task = aio.create_task(obj.run(d))
            elif t == "followup" and obj.pending is None:
                await obj.followup(d.get("text"))
            elif t == "confirm":
                if obj.pending:
                    code, future = obj.pending
                    if d.get("code") == code and not future.done():
                        future.set_result(True)
            else:
                break
    finally:
        await obj.stop()
        current = None
    return ws


@web.middleware
async def guard(request, handler):
    if request.host != HOST or request.remote != "127.0.0.1":
        raise web.HTTPForbidden()
    if request.headers.get("Sec-Fetch-Site", "none") not in ("same-origin", "none"):
        raise web.HTTPForbidden()
    if request.path == "/live" and request.headers.get("Origin") != ORIGIN:
        raise web.HTTPForbidden()
    if (
        request.path in ("/status", "/preview", "/stop")
        and request.headers.get("X-Phone-Panel") != "1"
    ):
        raise web.HTTPForbidden()
    if request.method == "POST" and request.headers.get("Origin") != ORIGIN:
        raise web.HTTPForbidden()
    try:
        res = await handler(request)
    except web.HTTPException:
        raise
    except Exception:  # noqa: BLE001 - keep internal errors out of browser responses
        raise web.HTTPServiceUnavailable() from None
    if not res.prepared:
        res.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "Content-Security-Policy": "default-src 'none'; style-src 'self' 'unsafe-inline'; script-src 'self'; img-src blob:; connect-src 'self' ws://"
                + HOST
                + "; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
                "Permissions-Policy": "camera=(), microphone=(self), display-capture=()",
                "Referrer-Policy": "no-referrer",
            }
        )
    return res


async def files(req):
    name = {
        "/": "index.html",
        "/panel.css": "panel.css",
        "/panel.js": "panel.js",
        "/mic.js": "mic.js",
    }[req.path]
    return web.Response(
        text=(ROOT / name).read_text(),
        content_type="text/html"
        if name.endswith("html")
        else "text/css"
        if name.endswith("css")
        else "text/javascript",
    )


async def health(req):
    return web.json_response({"service": "skydive-phone"})


async def status(req):
    s = await adapter("status")
    s["active"] = current is not None
    return web.json_response(s)


async def preview(req):
    s = await adapter("status")
    if not s["mirror"]:
        raise web.HTTPNotFound()
    return web.Response(body=await read_frame(s["epoch"]), content_type="image/jpeg")


async def stop(req):
    if current:
        await current.ws.close()
    await adapter("stop")
    return web.json_response({"ok": True})


async def shutdown(app):
    if current:
        await current.stop()


def create():
    app = web.Application(middlewares=[guard], client_max_size=65536)
    for f in ("/", "/panel.css", "/panel.js", "/mic.js"):
        app.router.add_get(f, files)
    for f, fn in [
        ("/health", health),
        ("/status", status),
        ("/preview", preview),
        ("/live", control),
    ]:
        app.router.add_get(f, fn)
    app.router.add_post("/stop", stop)
    app.on_shutdown.append(shutdown)
    return app


if __name__ == "__main__":
    web.run_app(create(), host="127.0.0.1", port=8766, access_log=None, print=None)
