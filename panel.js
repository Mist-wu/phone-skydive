"use strict"
const by = (id) => document.getElementById(id),
  hdr = { "X-Phone-Panel": "1" }
let running = false,
  ready = false,
  activeElsewhere = false,
  preview = false,
  objURL = null,
  socket = null,
  microphone = null,
  context = null,
  capture = null,
  source = null,
  ack = null,
  seq = 0,
  banner = "",
  deadline = null,
  epoch = 0,
  shot = 0
let live = false,
  playAt = 0,
  viewSize = [0, 0],
  fastUntil = 0
const message = (s) => {
  by("msg").textContent = s
}
const screenEl = by("screen"),
  device = by("device"),
  trace = by("trace")
const log = (s) => {
  const li = document.createElement("li")
  li.textContent = new Date().toLocaleTimeString("en-GB") + "  " + s
  by("history").prepend(li)
  while (by("history").children.length > 5) by("history").lastChild.remove()
}
function draw(points = [], size = []) {
  const ctx = trace.getContext("2d")
  trace.width = size[0] || viewSize[0]
  trace.height = size[1] || viewSize[1]
  if (!points.length) return
  ctx.strokeStyle = "#ffbb00"
  ctx.lineWidth = Math.max(3, trace.width / 145)
  ctx.beginPath()
  points.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)))
  ctx.stroke()
  for (const [x, y] of [points[0], points.at(-1)]) {
    ctx.beginPath()
    ctx.arc(x, y, trace.width / 24, 0, Math.PI * 2)
    ctx.stroke()
  }
}
function annotate(d) {
  const [w, h] = d.size
  if (trace.width !== w || trace.height !== h) {
    trace.width = w
    trace.height = h
  }
  const ctx = trace.getContext("2d"),
    { shape, x, y, width: a, height: b, radius: r, points: p } = d
  if (["clear", "clear_annotations", "canvas"].includes(shape)) {
    ctx.clearRect(0, 0, w, h)
    return
  }
  ctx.strokeStyle = "#ffbd00"
  ctx.lineWidth = Math.max(3, w / 135)
  ctx.fillStyle = "#ffbd0055"
  ctx.beginPath()
  if (shape === "circle" || shape === "arc")
    ctx.arc(x, y, Math.max(0, r), (Math.PI * d.start) / 180, (Math.PI * d.end) / 180)
  else if (p.length) p.forEach(([sx, sy], i) => (i ? ctx.lineTo(sx, sy) : ctx.moveTo(sx, sy)))
  else if (shape === "line") {
    ctx.moveTo(x, y)
    ctx.lineTo(x + a, y + b)
  } else if (shape === "fill") ctx.fillRect(x, y, a, b)
  else ctx.rect(x, y, a, b)
  ctx.stroke()
  if (d.text) {
    ctx.font = "bold " + Math.round(w / 23) + "px system-ui"
    ctx.fillStyle = "#ffbd00"
    ctx.fillText(d.text, x, Math.max(20, y - 6), w - x)
  }
}
function buttons() {
  const blocked = running || !ready || activeElsewhere
  const follow = live && socket?.readyState === 1 && !ack
  const direct = by("direct").checked && !live
  const verb = live ? "Send" : direct ? "Type" : "Run"
  by("voice").disabled = blocked || !navigator.mediaDevices?.getUserMedia
  by("voice").hidden = running || activeElsewhere
  by("stop").hidden = !running && !activeElsewhere
  by("send").hidden = activeElsewhere || (running && !live)
  by("send").disabled = (blocked && !follow) || !by("goal").value.trim()
  by("verb").textContent = verb
  by("send").title = verb + " (⌘ Enter)"
  by("auto").disabled = by("step").disabled = by("direct").disabled = running || activeElsewhere
  by("goal").disabled = (running && !follow) || activeElsewhere
  by("goal").placeholder = live
    ? "Add an instruction…"
    : direct
      ? "Text to type on your iPhone…"
      : "What should your iPhone do?"
}
function connection(id, label, on) {
  const el = by(id)
  el.classList.toggle("on", !!on)
  el.title = label + (on ? " connected" : " disconnected")
  el.setAttribute("aria-label", el.title)
}
function clearScreen() {
  device.style.width = device.style.aspectRatio = ""
  by("empty").hidden = false
  screenEl.hidden = true
  screenEl.removeAttribute("src")
  shot = 0
  viewSize = [0, 0]
  finger = null
  if (objURL) URL.revokeObjectURL(objURL)
  objURL = null
  draw()
}
function end(reason, all = false) {
  const ws = socket
  socket = null
  seq++
  running = false
  live = false
  playAt = 0
  clearTimeout(deadline)
  if (microphone) microphone.getTracks().forEach((t) => t.stop())
  if (capture) {
    capture.port.onmessage = null
    capture.disconnect()
  }
  if (source) source.disconnect()
  if (context) context.close().catch(() => {})
  microphone = capture = source = context = null
  by("check").hidden = true
  ack = null
  draw()
  by("caption").textContent = "Click, hold, drag or scroll on the preview."
  by("level").hidden = true
  document.querySelector(".privacy").hidden = false
  buttons()
  if (ws) {
    if (ws.readyState === 1) ws.send(JSON.stringify({ type: "stop" }))
    ws.close()
  }
  if (all) fetch("/stop", { method: "POST", headers: hdr, keepalive: true }).catch(() => {})
  if (reason) {
    banner = reason
    message(reason)
  }
}
async function refresh() {
  if (document.hidden && !live) {
    setTimeout(refresh, 950)
    return
  }
  try {
    const res = await fetch("/status", { headers: hdr, cache: "no-store" })
    if (!res.ok) throw Error()
    const s = await res.json()
    if (s.epoch !== epoch) {
      epoch = s.epoch
      clearScreen()
    }
    connection("bluetooth", "Bluetooth", s.keyboard)
    connection("airplay", "AirPlay", s.mirror)
    ready = !!(s.keyboard && s.mirror)
    preview = s.mirror
    activeElsewhere = s.active && !running
    if (!ready && running) end("Phone disconnected.")
    if (!running)
      message(
        !s.mirror
          ? "Waiting for AirPlay…"
          : !s.keyboard
            ? "Waiting for Bluetooth…"
            : activeElsewhere
              ? "Another session is active."
              : banner || "Ready",
      )
  } catch {
    ready = preview = activeElsewhere = false
    connection("bluetooth", "Bluetooth", false)
    connection("airplay", "AirPlay", false)
    if (running) end("Disconnected.")
    message("Device service unavailable.")
  }
  buttons()
  setTimeout(refresh, 900)
}
function resize() {
  if (!viewSize[1]) return
  const r = viewSize[0] / viewSize[1]
  device.style.aspectRatio = String(r)
  const compact = innerWidth <= 700
  device.style.width =
    Math.min(
      innerWidth * (compact ? 0.87 : 0.43),
      innerHeight * r * (compact ? 0.42 : 0.85),
      r > 1 ? 660 : 404,
    ) + "px"
}
window.addEventListener("resize", resize)
async function paint() {
  if (!preview || document.hidden) {
    clearScreen()
    setTimeout(paint, 400)
    return
  }
  try {
    const e = epoch,
      res = await fetch("/preview", { headers: hdr, cache: "no-store" })
    if (!res.ok) throw Error()
    const url = URL.createObjectURL(await res.blob())
    const old = objURL
    objURL = url
    screenEl.src = url
    if (old) URL.revokeObjectURL(old)
    await screenEl.decode()
    if (e !== epoch || document.hidden) throw Error()
    const w = screenEl.naturalWidth,
      h = screenEl.naturalHeight
    if (!w || !h) throw Error()
    if (w !== viewSize[0] || h !== viewSize[1]) {
      finger = null
      viewSize = [w, h]
      resize()
      draw()
    }
    shot = performance.now()
    screenEl.hidden = false
    by("empty").hidden = true
  } catch {
    clearScreen()
  }
  setTimeout(paint, performance.now() < fastUntil ? 22 : running ? 42 : 95)
}
async function prepareMic(n) {
  if (!navigator.mediaDevices?.getUserMedia) throw new Error("unavailable")
  const ctx = (context = new AudioContext({ latencyHint: "interactive" }))
  await ctx.resume()
  if (n !== seq) return
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { sampleRate: 48000, channelCount: 1, echoCancellation: true, noiseSuppression: true },
    video: false,
  })
  if (n !== seq) {
    stream.getTracks().forEach((t) => t.stop())
    return
  }
  microphone = stream

  stream.getAudioTracks()[0].onended = () => {
    if (n === seq) end("Microphone disconnected.")
  }
  await ctx.audioWorklet.addModule("/mic.js")
  if (n !== seq) return
  source = ctx.createMediaStreamSource(stream)
  capture = new AudioWorkletNode(ctx, "mic", { numberOfOutputs: 1, outputChannelCount: [1] })
  let counter = 0
  capture.port.onmessage = (e) => {
    if (n !== seq || !socket || socket.readyState !== 1) return
    if (socket.bufferedAmount > 64000) {
      end("Audio connection too slow.")
      return
    }
    socket.send(e.data)
    if (++counter % 4 === 0) {
      let peak = 0
      for (const v of new Int16Array(e.data)) peak = Math.max(peak, Math.abs(v))
      by("level").value = Math.min(1, peak / 12000)
    }
  }
}
function playPCM(bytes) {
  if (!live || !context || !bytes.byteLength) return
  const pcm = new Int16Array(bytes),
    buffer = context.createBuffer(1, pcm.length, 48000),
    out = buffer.getChannelData(0)
  for (let i = 0; i < pcm.length; i++) out[i] = pcm[i] / 32768
  const player = context.createBufferSource()
  player.buffer = buffer
  player.connect(context.destination)
  const now = context.currentTime
  if (playAt < now || playAt > now + 0.32) playAt = now + 0.035
  player.start(playAt)
  playAt += buffer.duration
}
function receive(m, voice) {
  switch (m.kind) {
    case "ready":
      by("caption").textContent = voice
        ? "Sharing your screen and microphone. Press Esc to stop."
        : "Sharing your iPhone screen. Press Esc to stop."
      document.querySelector(".privacy").hidden = true
      if (voice) {
        live = true
        buttons()
        source.connect(capture)
        capture.connect(context.destination)
        by("level").hidden = false
      }
      message(voice ? "Listening…" : "Running…")
      break
    case "accepted":
      if (!ack) message(voice ? "Listening…" : "Working…")
      break
    case "refresh":
      draw()
      message("Reading the new screen…")
      break
    case "listening":
      draw()
      message("Listening…")
      break
    case "move":
      draw([[m.x, m.y]], [m.w, m.h])
      break
    case "overlay":
      annotate(m.drawing)
      break
    case "notice":
      message(m.text)
      break
    case "path":
      draw(m.points, m.size)
      break
    case "confirm":
      message("Review the next step or press Esc to stop.")
      ack = m.code
      buttons()
      by("check").hidden = false
      by("confirm").disabled = false
      by("confirm").textContent = "Confirm · " + m.label
      deadline = setTimeout(() => end("Confirmation expired."), 13900)
      break
    case "acting":
      fastUntil = performance.now() + 900
      message(m.label)
      break
    case "done":
      fastUntil = performance.now() + 750
      draw()
      log(m.op + " · " + m.elapsed + " ms")
      message(m.manual ? "Ready" : voice ? "Listening…" : "Waiting for the next step…")
      if (m.manual) end("Ready")
      break
    case "idle":
      end(m.count ? "Session ended · " + m.count + " steps" : "No action returned.")
      break
    case "paused":
      message("No visible change. Check the next action.")
      break
    case "error":
      end(m.text)
      break
  }
}
async function start(voice, action = null) {
  if (!ready || running || activeElsewhere) return
  if (action && (!shot || performance.now() - shot > 1700)) {
    message("Waiting for a fresh preview.")
    return
  }
  const request = action
    ? { type: "manual", action, epoch, size: viewSize }
    : {
        type: "start",
        voice,
        text: voice ? "" : by("goal").value.trim(),
        auto: by("auto").checked,
        one: by("step").checked,
      }
  const n = ++seq
  running = true
  banner = ""
  buttons()
  message(voice ? "Requesting microphone…" : action ? "Sending input…" : "Connecting…")
  try {
    if (voice) await prepareMic(n)
    if (n !== seq) return
    const ws = (socket = new WebSocket("ws://" + location.host + "/live"))
    ws.onopen = () => {
      if (n === seq) ws.send(JSON.stringify(request))
    }
    ws.binaryType = "arraybuffer"
    ws.onmessage = (e) => {
      if (n !== seq) return
      if (e.data instanceof ArrayBuffer) playPCM(e.data)
      else receive(JSON.parse(e.data), voice)
    }
    ws.onclose = () => {
      if (n === seq) end("Session ended.")
    }
    ws.onerror = () => {
      if (n === seq) end("Connection failed.")
    }
  } catch (error) {
    if (n !== seq) return
    if (!voice) end("Could not connect to the local service.")
    else if (error.name === "NotFoundError") end("No microphone available.")
    else if (error.name === "NotAllowedError")
      end("Allow microphone access in your browser and macOS, then select Voice.")
    else end("Voice unavailable here. Open this page in Chrome and allow microphone access.")
  }
}
by("confirm").onclick = () => {
  if (!ack || socket?.readyState !== 1) return
  clearTimeout(deadline)
  socket.send(JSON.stringify({ type: "confirm", code: ack }))
  ack = null
  buttons()
  by("check").hidden = true
  message("Executing…")
}
by("goal").oninput = by("direct").onchange = buttons
by("voice").onclick = () => start(true)
by("send").onclick = () => {
  if (!live)
    return start(false, by("direct").checked ? { op: "type", text: by("goal").value } : null)
  const field = by("goal")
  if (socket?.readyState === 1 && !ack && field.value.trim()) {
    socket.send(JSON.stringify({ type: "followup", text: field.value.trim() }))
    field.value = ""
    buttons()
  }
}
let finger = null
function pos(e) {
  const r = device.getBoundingClientRect()
  return [
    [e.clientX - r.x, r.width, viewSize[0]],
    [e.clientY - r.y, r.height, viewSize[1]],
  ].map(([x, w, n]) => Math.max(1, Math.min(n - 2, Math.round((x * n) / w))))
}
device.onpointerdown = (e) => {
  if (!ready || running || e.button !== 0 || !e.isPrimary || !shot) return
  fastUntil = performance.now() + 1000
  e.preventDefault()
  device.setPointerCapture(e.pointerId)
  finger = { path: [pos(e)], start: performance.now(), id: e.pointerId, move: 0 }
  draw(finger.path)
}
device.onpointermove = (e) => {
  if (finger?.id !== e.pointerId) return
  const p = pos(e),
    q = finger.path.at(-1)
  if (Math.hypot(p[0] - q[0], p[1] - q[1]) < 8) return
  if (!finger.move) finger.move = performance.now()
  if (finger.path.length >= 119) finger.path = finger.path.filter((_, i) => i % 2 === 0)
  finger.path.push(p)
  draw(finger.path)
}
device.onpointerup = (e) => {
  if (finger?.id !== e.pointerId) return
  device.onpointermove(e)
  const { path, start: t, move } = finger
  finger = null
  const ms = performance.now() - t
  start(
    false,
    path.length === 1
      ? { op: ms > 420 ? "hold" : "tap", path, ms: Math.min(3000, Math.round(ms)) }
      : {
          op: "drag",
          path,
          hold: Math.min(2000, Math.round(move - t)),
          duration: Math.round(Math.max(70, Math.min(3500, performance.now() - move))),
        },
  )
}
device.onpointercancel = () => {
  finger = null
  draw()
}
device.oncontextmenu = (e) => e.preventDefault()
device.addEventListener(
  "wheel",
  (e) => {
    e.preventDefault()
    if (running || Math.abs(e.deltaY) < 5) return
    start(false, { op: "swipe", dir: e.deltaY > 0 ? "up" : "down" })
  },
  { passive: false },
)
by("stop").onclick = () => {
  finger = null
  end("Stopped.", true)
}
const shortcuts = { h: "home", a: "apps", b: "back", s: "spotlight" }
window.addEventListener("keydown", (e) => {
  if (e.isComposing || e.repeat) return
  if (e.key === "Escape" && (running || activeElsewhere)) {
    e.preventDefault()
    by("stop").click()
    return
  }
  if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
    e.preventDefault()
    by("send").click()
    return
  }
  if (!e.ctrlKey || !e.shiftKey || e.metaKey || e.altKey) return
  const nav = shortcuts[e.key.toLowerCase()]
  const key = { Enter: "enter", Backspace: "backspace" }[e.key]
  if (nav || key) {
    e.preventDefault()
    start(false, nav ? { op: nav } : { op: "key", key })
  }
})
document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    finger = null
    if (running && !live) end("Tab hidden. Stopped.")
    clearScreen()
  } else if (live && context?.state === "suspended") context.resume().catch(() => {})
})
window.addEventListener("pagehide", () => {
  if (running) end("")
})
if (!navigator.mediaDevices?.getUserMedia) by("voice").textContent = "Voice needs Chrome"
buttons()
refresh()
paint()
