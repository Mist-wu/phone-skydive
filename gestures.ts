import { driver } from "./manina"
// A gesture is validated in full before the first Bluetooth report.
const named = new Set(["enter", "esc", "tab", "space", "backspace", "left", "up", "right", "down"])
const check = (ok: boolean, why = "invalid") => {
  if (!ok) throw Error(why)
}
const n = (x: any, min: number, max: number) => Number.isInteger(x) && x >= min && x <= max
// The active iPhone uses relative HID motion. These measurements are for the
// linked phone's portrait calibration, in travel units per Bluetooth report.
// Keep the original visual driver for other calibrations or orientations.
type Point = [number, number]
type Anchor = {
  epoch: number
  moves: number
  x: number
  y: number
  time: number
  drift: number
  settles: number
}
const anchors = new WeakMap<object, Anchor>()
const pixels = (at: Point, w: number, h: number): Point => [
  Math.round((at[0] * w) / 1000),
  Math.round((at[1] * h) / 1000),
]

export function relativeReports(ux: number, uy: number): Point[] {
  const length = Math.hypot(ux, uy)
  if (length < 0.5) return []
  // On this phone the acceleration curve is nearly linear around 31 counts.
  // Invert it per packet. A short tail of tiny reports would have a different gain.
  let count = Math.max(1, Math.round(length / 46.8))
  let gain = 1
  if (length < 119) {
    count = Math.ceil(length / 10)
    gain = length < 8 ? 1 : 0.992
  } else {
    const stride = (Math.sqrt(0.045 * 0.045 + (0.188 * length) / count) - 0.045) / 0.094
    gain = 0.045 + 0.047 * stride
  }
  const reports: Point[] = []
  let x = 0,
    y = 0
  for (let i = 1; i <= count; i++) {
    const nx = Math.round((ux * i) / (gain * count)),
      ny = Math.round((uy * i) / (gain * count))
    if (nx !== x || ny !== y) reports.push([nx - x, ny - y])
    x = nx
    y = ny
  }
  return reports
}

async function refine(
  phone: any,
  origin: Uint8Array,
  a: Anchor,
  old: Anchor | undefined,
  packets: number,
  w: number,
  h: number,
) {
  // A later move or a new AirPlay session invalidates this observation.
  const current = () =>
    anchors.get(phone) === a && a.moves === phone.moves && a.epoch === phone.session
  const { pointerAt } = await import(driver("pointing"))
  const from: Point | undefined = old ? [(old.x * 1000) / w, (old.y * 1000) / h] : undefined
  if (old && Math.hypot(a.x - old.x, a.y - old.y) < 46) return
  await Bun.sleep(95 + Math.min(230, packets * 4))
  if (!current()) return
  const before = await phone.gray(origin)
  for (let i = 0; i < (old ? 10 : 8); i++) {
    if (i) await Bun.sleep(i >= 8 ? 115 : 33)
    if (!current()) return
    const next = await phone.mirroredFrame()
    if (!next || !current()) return
    const after = await phone.gray(next)
    const at = pointerAt(before, after, (a.x * 1000) / w, (a.y * 1000) / h, from)
    if (!at || !current()) continue
    const [x, y] = pixels(at, w, h)
    if (Math.hypot(x - a.x, y - a.y) > (old ? 32 : 19)) continue
    a.x = x
    a.y = y
    a.drift = 0
    phone.lastAt = { at, moves: a.moves, time: Date.now() }
    return
  }
}

async function burst(phone: any, d: any, origin: Uint8Array, guard: () => void) {
  if (d.w !== 720 || d.h !== 1560 || !phone.radio?.report || typeof phone.moves !== "number") return
  const [left, mx, my] = phone.travel()
  if (left !== -71 || mx !== 552 || my !== 1189) return
  const { w, h, x, y, epoch } = d
  let prev = anchors.get(phone)
  const confirmed = phone.lastAt
  if (!prev && confirmed?.moves === phone.moves && confirmed.at) {
    const [px, py] = pixels(confirmed.at, w, h)
    prev = { epoch, moves: phone.moves, x: px, y: py, time: confirmed.time, drift: 0, settles: 0 }
  }
  const old =
    prev && prev.moves === phone.moves && prev.epoch === epoch && Date.now() - prev.time < 60000
      ? prev
      : undefined
  const reports: Point[] = []
  if (!old) {
    // Establish the rounded top-left origin without 35 serialized sleep calls.
    for (let j = 0; j < 7; j++) reports.push([-127, 0])
    for (let j = 0; j < 11; j++) reports.push([0, -127])
  }
  const ux = old ? ((x - old.x) * mx) / w : (x * mx) / w + left
  const uy = old ? ((y - old.y) * my) / h : (y * my) / h
  if (!old || Math.hypot(x - old.x, y - old.y) > 3) reports.push(...relativeReports(ux, uy))
  // Never publish a partial move. Invalidate both origin caches on failure.
  if (reports.length) {
    anchors.delete(phone)
    phone.atHome = undefined
    phone.moves++
    phone.lastInput = Date.now()
    for (const [dx, dy] of reports) {
      guard()
      await phone.radio.report(2, Uint8Array.of(0, dx & 255, dy & 255, 0, 0))
    }
    guard()
    // HID acknowledgement only means queued. Budget for iOS to apply the
    // movement before pressing, including when move and click arrive separately.
    const settles = performance.now() + Math.min(32, reports.length) * 6 + 39
    const a: Anchor = {
      epoch,
      moves: phone.moves,
      x,
      y,
      time: Date.now(),
      drift: (old?.drift ?? 0) + 1,
      settles,
    }
    anchors.set(phone, a)
    if (!old) {
      await refine(phone, origin, a, old, reports.length, w, h)
      guard()
      if (a.drift) {
        anchors.delete(phone)
        return
      }
    } else if (a.drift >= 12 && Math.hypot(a.x - old.x, a.y - old.y) >= 46) {
      // Re-check in place during sustained, unobserved rapid input. Re-homing
      // mid-sequence would replace an accurate short hop with a full-screen move.
      await refine(phone, origin, a, old, reports.length, w, h)
      guard()
      if (a.drift) {
        anchors.delete(phone)
        return
      }
    } else void refine(phone, origin, a, old, reports.length, w, h).catch(() => {})
  }
  const at = anchors.get(phone) ?? old!
  return {
    mode: old ? "relative" : "origin",
    packets: reports.length,
    settles: at.settles,
    observed: at.drift === 0,
  }
}

export async function perform(phone: any, d: any, signal: AbortSignal, link: () => void) {
  const { op, w, h } = d
  const guard = () => {
    signal.throwIfAborted()
    link()
  }
  const send = async (line: string) => {
    guard()
    await phone.input(line)
  }
  const pause = async (ms: number) => {
    for (let left = ms; left > 0; left -= 30) {
      guard()
      await Bun.sleep(Math.min(30, left))
    }
    guard()
  }
  guard()
  const initial = await phone.mirroredFrame()
  check(!!initial, "link")
  const size = await new Bun.Image(initial).metadata()
  check(size.width === w && size.height === h, "size")
  const point = (p: any) =>
    Array.isArray(p) && p.length === 2 && n(p[0], 1, w - 2) && n(p[1], 1, h - 2)
  const stable = async (frame: Uint8Array) => {
    guard()
    const [a, b] = await Promise.all(
      [initial, frame].map(async (x) => (await phone.gray(x, true)).data),
    )
    let changes = 0
    for (let i = 0; i < a.length; i++) if (Math.abs(a[i] - b[i]) > 36) changes++
    check(a.length > 0 && a.length === b.length && changes < a.length * 0.06, "changed")
    guard()
  }
  const held = async (fn: () => Promise<void>) => {
    await send("press")
    try {
      await fn()
    } finally {
      await phone.input("release")
    }
  }
  const place = async (x: number, y: number, strict: boolean) => {
    guard()
    const p = await phone.point((x * 1000) / w, (y * 1000) / h, {
      correct: strict,
      confirm: strict,
      size: [w, h],
      signal,
    })
    guard()
    if (!strict) {
      await pause(115)
      await stable(await phone.frame())
      return [x, y]
    }
    check(!!p, "pointer")
    const at = [Math.round((p.at[0] * w) / 1000), Math.round((p.at[1] * h) / 1000)]
    check(Math.hypot(at[0] - x, at[1] - y) <= Math.max(13, Math.min(w, h) * 0.035), "pointer")
    await stable(p.frame)
    return at
  }
  if (op === "combo") {
    const parts = d.keys
    check(Array.isArray(parts) && parts.length > 0 && parts.length <= 5)
    const modifiers = ["cmd", "shift", "ctrl", "alt"]
    check(parts.slice(0, -1).every((k: any) => modifiers.includes(k)))
    const k = parts.at(-1)
    check(typeof k === "string" && (named.has(k) || /^[a-z0-9.,;='[\]\/-]$/.test(k)))
    const { keyboardReport } = await import(driver("hid"))
    const report = keyboardReport(parts.join("+"))
    guard()
    try {
      await phone.radio.report(1, report)
      await pause(n(d.ms, 30, 3000) ? d.ms : 45)
    } finally {
      await phone.radio.report(1, new Uint8Array(8))
    }
    return {}
  }
  if (["tap", "double", "pointer", "hold"].includes(op)) {
    check(point([d.x, d.y]), "bounds")
    if (op === "hold") check(n(d.ms, 300, 3000))
    const movement = await burst(phone, d, initial, guard)
    if (movement) {
      if (op !== "pointer") {
        if (!movement.observed) await pause(movement.settles - performance.now())
        await held(() => pause(op === "hold" ? d.ms : 60))
        if (op === "double") {
          await pause(58)
          await held(() => pause(60))
        }
      }
      return { mode: movement.mode, packets: movement.packets, observed: movement.observed }
    }
  }
  if (op === "pointer") {
    return { landed: await place(d.x, d.y, true) }
  }
  if (op === "tap" || op === "double") {
    // These paired device APIs reuse the last verified cursor as the origin.
    // Sending every click from the top-left would waste a full homing cycle.
    let landed: number[] | undefined
    if (phone.homeFrame && phone.tapConfirmed) {
      await phone.homeFrame(signal)
      guard()
      try {
        await phone.tapConfirmed(
          d.x,
          d.y,
          [w, h],
          signal,
          async (frame: Uint8Array, p: number[]) => {
            check(
              Math.hypot(p[0] - d.x, p[1] - d.y) <= Math.max(13, Math.min(w, h) * 0.035),
              "pointer",
            )
            await stable(frame)
            landed = p.map(Math.round)
          },
        )
      } catch (e: any) {
        if (!landed && /pointer/i.test(e.message)) throw Error("pointer")
        throw e
      }
    } else {
      landed = await place(d.x, d.y, true)
      await send("click")
    }
    if (op === "double") {
      await pause(58)
      await send("click")
    }
    return { landed }
  }
  if (op === "apps") {
    await send("consumer 64")
    await pause(85)
    await send("consumer 64")
    return {}
  }
  if (op === "home") {
    await send("consumer 64")
    return {}
  }
  if (op === "spotlight") {
    await send("key cmd+space")
    return {}
  }
  if (op === "key" && named.has(d.key)) {
    await send("key " + d.key)
    return {}
  }
  if (op === "type") {
    check(typeof d.text === "string" && /^[ -~]{1,256}$/.test(d.text) && !/[\r\n]/.test(d.text))
    for (const c of d.text) await send("type " + c)
    return {}
  }
  if (op === "paste") {
    check(
      d.allowClipboard === true &&
        typeof d.text === "string" &&
        d.text.length > 0 &&
        d.text.length <= 256 &&
        !/[\p{C}\p{Zl}\p{Zp}]/u.test(d.text),
    )
    const copy = Bun.spawnSync(["/usr/bin/pbcopy"], {
      stdin: Buffer.from(d.text),
      env: { ...process.env, LC_ALL: "en_US.UTF-8" },
    })
    check(copy.exitCode === 0, "clipboard")
    await pause(950)
    await stable(await phone.frame())
    await send("key cmd+v")
    return {}
  }
  if (op === "back") {
    await place(0, Math.round(h / 2), false)
    await held(async () => {
      await send("move " + Math.round(phone.travel()[1] * 0.53) + " 0 18")
    })
    return {}
  }
  if (op === "hold") {
    const landed = await place(d.x, d.y, true)
    await held(() => pause(d.ms))
    return { landed }
  }
  if (op === "swipe" || op === "drag") {
    const path = d.path
    check(
      Array.isArray(path) && path.length >= 2 && path.length <= 120 && path.every(point),
      "bounds",
    )
    check(n(d.hold, 0, 2000) && n(d.duration, 65, 3600))
    const [, ax, ay] = phone.travel()
    const [sx, sy] = path[0]
    const nodes = path.map(([x, y]: number[]) => [
      Math.round(((x - sx) * ax) / w),
      Math.round(((y - sy) * ay) / h),
    ])
    let length = 0
    for (let j = 1; j < nodes.length; j++)
      length += Math.hypot(nodes[j][0] - nodes[j - 1][0], nodes[j][1] - nodes[j - 1][1])
    check(length > 8 && length < 4 * Math.hypot(ax, ay), "bounds")
    const move = await burst(phone, { ...d, x: sx, y: sy }, initial, guard)
    if (move && !move.observed) await pause(move.settles - performance.now())
    const landed = move ? undefined : await place(sx, sy, op === "drag")
    await held(async () => {
      await pause(d.hold)
      const start = performance.now()
      let total = 0
      for (let i = 1; i < nodes.length; i++) {
        const [dx, dy] = [nodes[i][0] - nodes[i - 1][0], nodes[i][1] - nodes[i - 1][1]]
        const dist = Math.hypot(dx, dy)
        const steps = Math.max(1, Math.ceil(dist / 26))
        let px = 0,
          py = 0
        for (let j = 1; j <= steps; j++) {
          const x = Math.round((dx * j) / steps),
            y = Math.round((dy * j) / steps)
          if (x !== px || y !== py) await send("move " + (x - px) + " " + (y - py) + " 40")
          px = x
          py = y
          const wait =
            start + ((total + (dist * j) / steps) * d.duration) / length - performance.now()
          if (wait > 1) await pause(wait)
        }
        total += dist
      }
      if (op === "drag") await pause(90)
    })
    return { landed }
  }
  throw Error("invalid")
}
