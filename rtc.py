"""Single session. The caller supplies all media. This module cannot drive a device."""

import asyncio as aio
import fractions
import io
import ipaddress
import json
import os
import socket
import struct
import time
import uuid
from collections import deque
from pathlib import Path

import aiohttp
import aioice.ice
import av
from aiortc import (
    AudioStreamTrack,
    RTCBundlePolicy,
    RTCConfiguration,
    RTCPeerConnection,
    RTCRtpSender,
    RTCSessionDescription,
    VideoStreamTrack,
)
from aiortc.codecs.h264 import PACKET_MAX, H264Encoder
from PIL import Image

FPS = 12
URL = "https://chatgpt.com/realtime/sd"
CONFIG = {
    "type": "skydive",
    "computer": {
        "platform": "macos",
        "timing": {
            "sleep_mode": "relative",
            "client_monotonic": True,
            "client_action_freshness": True,
        },
    },
    "frame_telemetry": True,
}


class Halt(Exception):
    pass


# Use the normal outbound interface for WebRTC on a multi-homed Mac. No packet is sent by connect().
get_local = aioice.ice.get_host_addresses


def routed(use_ipv4, use_ipv6):
    addrs = get_local(use_ipv4, use_ipv6)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            local = s.getsockname()[0]
            if local in addrs:
                return [local]
    except OSError:
        pass
    return addrs


aioice.ice.get_host_addresses = routed


def timing_sei():
    ntp = ((2208988800 << 32) + (time.time_ns() << 32) // 10**9) & ((1 << 64) - 1)
    payload = (
        bytes.fromhex("0528768bb58b6d65473fa68d5354494d4503")
        + struct.pack(">QQq", ntp, (time.monotonic_ns() + 500) // 1000, -(1 << 63))
        + b"\x80"
    )
    nal = bytearray([6])
    for b in payload:
        if b < 4 and nal[-2:] == b"\0\0":
            nal.append(3)
        nal.append(b)
    return bytes(nal)


normal_encode = H264Encoder._encode_frame


def single_slice(self, frame, force_keyframe):
    if not self.codec:
        c = self.codec = av.CodecContext.create("libx264", "w")
        c.width, c.height = frame.width, frame.height
        c.bit_rate = self.target_bitrate
        c.pix_fmt = "yuv420p"
        c.framerate = fractions.Fraction(FPS, 1)
        c.time_base = fractions.Fraction(1, 8)
        c.thread_count = 1
        c.profile = "Baseline"
        c.options = {
            "level": "31",
            "tune": "zerolatency",
            "x264-params": "sliced-threads=0:repeat-headers=1:keyint=24",
        }
    sei = timing_sei()
    for nal in normal_encode(self, frame, force_keyframe):
        if nal[0] & 31 in (1, 5) and sei:
            yield sei
            sei = None
        if nal[0] & 31 != 6:
            yield nal


def packetize(cls, parts):
    out = []
    for n in parts:
        if len(n) > PACKET_MAX:
            out.extend(cls._packetize_fu_a(n))
        else:
            out.append(n)
    return out


H264Encoder._encode_frame = single_slice
H264Encoder._packetize = classmethod(packetize)


def video_size(w, h):
    scale = min(1, (480 * 1040 / (w * h)) ** 0.5) if w * h > 921600 else 1
    return (round(w * scale / 2) * 2, round(h * scale / 2) * 2)


class Screen(VideoStreamTrack):
    def __init__(self, session):
        super().__init__()
        self.s = session
        self.count = 0
        self.tick = None
        self.sent = aio.Event()

    async def recv(self):
        await self.s.ready.wait()
        if self.tick is None:
            self.tick = time.monotonic()
        await aio.sleep(max(0, self.tick - time.monotonic()))
        self.tick = max(time.monotonic(), self.tick) + 1 / FPS
        try:
            jpg = await self.s.source()
            img = Image.open(io.BytesIO(jpg))
            if self.s.original and img.size != self.s.original:
                raise Halt("Screen size changed.")
            self.s.original = img.size
            size = video_size(*img.size)
            if img.size != size:
                img = img.resize(size)
            self.s.size = size
            f = av.VideoFrame.from_image(img.convert("RGB")).reformat(format="yuv420p")
            f.time_base = fractions.Fraction(1, 90000)
            f.pts = self.count * (90000 // FPS)
            self.count += 1
            self.sent.set()
            self.s.frames.append((time.time(), jpg))
            return f
        except Exception:
            self.s.fail("Screen disconnected or rotated.")
            raise


class Voice(AudioStreamTrack):
    def __init__(self, session):
        super().__init__()
        self.s = session
        self.buf = bytearray()
        self.count = 0
        self.tick = None

    async def recv(self):
        await self.s.ready.wait()
        if self.tick is None:
            self.tick = time.monotonic()
        await aio.sleep(max(0, self.tick - time.monotonic()))
        self.tick = max(self.tick + 0.02, time.monotonic())
        f = av.AudioFrame(format="s16", layout="mono", samples=960)
        data = bytes(self.buf[:1920])
        del self.buf[:1920]
        f.planes[0].update(data.ljust(1920, b"\0"))
        f.sample_rate = 48000
        f.time_base = fractions.Fraction(1, 48000)
        f.pts = self.count * 960
        self.count += 1
        return f


class Session:
    def __init__(self, source, voice=False):
        self.source = source
        self.ready = aio.Event()
        self.ended = aio.Event()
        self.error = None
        self.size = None
        self.original = None
        self.frames = deque(maxlen=FPS * 4)
        self.events = aio.Queue(96)
        self.video = Screen(self)
        self.audio = Voice(self) if voice else None
        self.pc = RTCPeerConnection(
            RTCConfiguration(iceServers=[], bundlePolicy=RTCBundlePolicy.MAX_BUNDLE)
        )
        self.expected = None
        self.dc = None
        self.seqs = deque(maxlen=512)
        self.last_signal = None
        self.output = None
        self.speaker = None
        pc = self.pc

        @pc.on("track")
        def remote(track):
            if track.kind == "audio":
                if self.speaker:
                    self.speaker.cancel()
                self.speaker = aio.create_task(self.play(track))

        @pc.on("connectionstatechange")
        def connection():
            if pc.connectionState in ("failed", "closed", "disconnected"):
                self.fail("Connection ended.")

        @pc.on("datachannel")
        def inbound(ch):
            self.watch(ch)

        a = pc.addTransceiver("audio", direction="sendrecv")
        if self.audio:
            a.sender.replaceTrack(self.audio)
        v = pc.addTransceiver("video", direction="sendonly")
        v.sender.replaceTrack(self.video)
        v.setCodecPreferences(
            [c for c in RTCRtpSender.getCapabilities("video").codecs if c.mimeType == "video/H264"]
        )
        self.watch(pc.createDataChannel("oai-events"))

    async def play(self, track):
        # Consume negotiated audio even on silent sessions. Do not retain it.
        resampler = av.AudioResampler(format="s16", layout="mono", rate=48000)
        while not self.ended.is_set():
            try:
                frame = await track.recv()
                if self.audio and self.output:
                    for part in resampler.resample(frame):
                        await self.output(bytes(part.planes[0])[: part.samples * 2])
            except (aio.CancelledError, Exception):  # noqa: BLE001 - audio playback is optional
                return

    def fail(self, what):
        if not self.ended.is_set():
            self.error = what
            self.ended.set()

    def watch(self, dc):
        @dc.on("message")
        def msg(raw):
            if self.ended.is_set():
                return
            try:
                o = json.loads(raw)
                tag = o.get("type")
                if tag == "session.created":
                    if not self.expected or (o.get("session") or {}).get("id") != self.expected:
                        self.fail("Session mismatch.")
                        return
                    self.dc = dc
                    self.ready.set()
                    return
                if tag in ("error", "session.closed"):
                    code = (o.get("error") or {}).get("code")
                    self.fail(
                        "Skydive service error."
                        if code != "internal_error"
                        else "Skydive internal_error"
                    )
                    return
                if not self.ready.is_set() or dc != self.dc:
                    return
                if tag == "computer.commands":
                    seq = o.get("batch_seq")
                    if isinstance(seq, int):
                        if seq in self.seqs:
                            return
                        self.seqs.append(seq)
                    for u in o.get("updates", []):
                        if u.get("op") == "ready" and isinstance(u.get("command"), dict):
                            self.events.put_nowait(
                                ("cmd", u["command"], u.get("input_video_capture_ntp_ms"))
                            )
                elif tag == "input.accepted":
                    self.events.put_nowait(("accepted", {}, None))
                elif isinstance(tag, str) and ("safety" in tag or "guardian" in tag):
                    self.fail("Review the safety prompt on your phone.")
            except (ValueError, AttributeError, TypeError, aio.QueueFull):
                self.fail("Unexpected event. Paused.")

    async def wait(self, event, timeout):
        tasks = [aio.create_task(q.wait()) for q in (event, self.ended)]
        try:
            await aio.wait(tasks, timeout=timeout, return_when=aio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
        if self.ended.is_set():
            raise Halt(self.error)
        if not event.is_set():
            raise Halt("Connection timed out.")

    async def open(self):
        offer = await self.pc.createOffer()
        if "a=candidate:" in offer.sdp:
            raise Halt("Local media check failed.")
        await self.pc.setLocalDescription(offer)
        try:
            auth = json.loads(
                (Path(os.getenv("CODEX_HOME", Path.home() / ".codex")) / "auth.json").read_text()
            )
            if auth.get("auth_mode") != "chatgpt":
                raise ValueError()
            t = auth["tokens"]
            headers = {
                "Authorization": "Bearer " + t["access_token"],
                "ChatGPT-Account-ID": t["account_id"],
                "Accept": "application/json",
            }
        except (OSError, ValueError, KeyError, AttributeError, TypeError):
            raise Halt("Check your Codex sign-in.") from None
        async with (
            aiohttp.ClientSession(trust_env=False, timeout=aiohttp.ClientTimeout(total=15)) as http,
            http.post(
                URL,
                headers=headers,
                allow_redirects=False,
                json={"session": CONFIG, "transport": {"type": "webrtc", "sdp": offer.sdp}},
            ) as r,
        ):
            self.last_signal = r.status
            if r.status not in (200, 201):
                raise Halt("Skydive HTTP " + str(r.status))
            obj = await r.json(content_type=None)
        self.expected = obj["session"]["id"]
        desc = obj["transport"]["sdp"]
        for l in desc.splitlines():
            if l.startswith("a=candidate:"):
                ip = ipaddress.ip_address(l.split()[4])
                if not ip.is_global or ip.is_multicast:
                    raise Halt("Remote media check failed.")
        await self.pc.setRemoteDescription(RTCSessionDescription(sdp=desc, type="answer"))
        await self.wait(self.ready, 11)
        await self.wait(self.video.sent, 4)

    def talk(self, pcm):
        if self.audio and self.ready.is_set() and not self.ended.is_set():
            self.audio.buf.extend(pcm)
            if len(self.audio.buf) > 48000:
                del self.audio.buf[:-24000]

    def text(self, s):
        self.dc.send(
            json.dumps(
                {
                    "type": "input.text.append",
                    "event_id": "evt_" + uuid.uuid4().hex,
                    "source": "typed",
                    "text": s,
                },
                ensure_ascii=False,
            )
        )

    async def close(self):
        self.ended.set()
        self.ready.set()
        self.video.stop()
        if self.audio:
            self.audio.stop()
            self.audio.buf.clear()
        if self.speaker:
            self.speaker.cancel()
            await aio.gather(self.speaker, return_exceptions=True)
            self.speaker = None
        self.output = None
        await self.pc.close()
        self.frames.clear()
        self.expected = None
