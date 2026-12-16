"""Run the screen stream and command queue without touching a phone or account."""

import asyncio as aio
import io
import time
import unittest
from unittest.mock import patch

from PIL import Image

import server
from actions import phone_gesture


def picture(color):
    out = io.BytesIO()
    Image.new("RGB", (240, 520), color).save(out, "JPEG")
    return out.getvalue()


OLD = picture("black")
NEW = picture("white")


def stamp(seconds):
    return round((seconds + 2208988800) * 1000)


class Panel:
    def __init__(self):
        self.closed = False
        self.notifications = []

    async def send_json(self, d):
        self.notifications.append(d)

    async def send_bytes(self, b):
        pass

    async def close(self):
        self.closed = True


class Media:
    def __init__(self, source, voice):
        self.ended = aio.Event()
        self.ready = aio.Event()
        self.frames = []
        self.events = aio.Queue()
        self.size = self.original = (240, 520)
        self.prompts = []

    async def open(self):
        self.ready.set()

    def text(self, msg):
        self.prompts.append(msg)

    def command(self, kind, t, **fields):
        self.events.put_nowait(("cmd", dict(type="computer." + kind, **fields), stamp(t)))

    def fail(self, msg):
        self.ended.set()

    async def close(self):
        self.ended.set()


class Live(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.log = []
        self.panel = Panel()
        self.control = server.Controller(self.panel)

        async def adapter(op, **kw):
            if op == "status":
                return {"epoch": 2, "keyboard": True, "mirror": True}
            if op == "stop":
                return {}
            self.log.append((op, kw))
            return {}

        async def frame():
            return NEW

        self.control.source = frame
        self.enterContext(patch.object(server, "adapter", adapter))
        self.enterContext(patch.object(server, "Session", Media))
        self.control.task = aio.create_task(self.control.run({"voice": True, "auto": True}))
        await aio.sleep(0)
        self.session = self.control.session
        self.now = time.time()
        self.session.frames = [(self.now - 0.9, OLD), (self.now, NEW)]

    async def asyncTearDown(self):
        await self.control.stop()

    async def end(self):
        self.session.command("hangup", self.now)
        await aio.wait_for(self.control.task, 2)
        self.assertFalse([e for e in self.panel.notifications if e["kind"] == "error"])

    async def test_old_coordinates_then_fresh_tap(self):
        s = self.session
        s.command("move", self.now - 0.9, x=33, y=45)
        s.command("click", self.now - 0.9)
        s.command("move", self.now, x=125, y=200)
        s.command("click", self.now)
        await self.end()
        self.assertEqual([(op, d["x"]) for op, d in self.log], [("tap", 125)])
        self.assertIn("refresh", [n["kind"] for n in self.panel.notifications])

    async def test_old_drag_and_orphan_release(self):
        self.control.boundary = self.now - 0.2
        for k in ["move", "drag", "move", "release"]:
            self.session.command(k, self.now - 3.88, x=100, y=150)
        self.session.command("click", self.now - 0.09)
        self.session.command("tap", self.now, x=44, y=250)
        await self.end()
        self.assertEqual([(op, d["x"]) for op, d in self.log], [("tap", 44)])

    async def test_finish_keeps_mic_and_screen_running(self):
        self.session.command("finish", self.now)
        await aio.sleep(0.02)
        self.assertFalse(self.panel.closed)
        t = time.time() + 0.003
        self.session.frames.append((t, NEW))
        for _ in range(15):
            self.session.command("press", t, key="down")
        await self.end()
        self.assertEqual(len(self.log), 15)
        self.assertEqual(sum(e["kind"] == "listening" for e in self.panel.notifications), 1)

    async def test_followup_suppresses_superseded_action(self):
        await self.control.followup("Use the other icon")
        self.session.command("click", self.now - 0.9, x=64, y=124)
        await self.end()
        self.assertEqual(self.log, [])
        self.assertEqual(self.session.prompts[-1], "Use the other icon")

    async def test_stale_batch_nudges_once(self):
        for _ in range(9):
            await self.control.refresh_target(self.now - 0.9)
        self.control.refresh_at -= 1
        await self.control.check_progress(self.session)
        await self.control.check_progress(self.session)
        self.assertEqual(len(self.session.prompts), 2)
        self.assertEqual(self.log, [])

    async def test_bottom_swipe_and_normal_drag(self):
        for y, op in [(518, "home"), (340, "drag")]:
            a = phone_gesture({"op": "drag", "path": [[120, y], [121, 110]]}, (240, 520))
            self.assertEqual(a["op"], op)


if __name__ == "__main__":
    unittest.main()
