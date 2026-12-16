import { test, expect } from "bun:test"
import { perform, relativeReports } from "./gestures"
// A synthetic frame keeps phone screenshots out of the test data.
const seed = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
  "base64",
)
const bytes = await new Bun.Image(seed).resize(1280, 720, { fit: "fill" }).jpeg().bytes()
const sent: string[] = []
const fake = {
  input: async (s: string) => {
    sent.push(s)
  },
  mirroredFrame: async () => bytes,
  frame: async () => bytes,
  gray: async () => ({ data: [1, 2] }),
  point: async (x: number, y: number) => ({ at: [x, y], frame: bytes }),
  travel: () => [0, 960, 540],
}
async function run(d: any, signal = new AbortController().signal) {
  sent.length = 0
  return perform(fake, { w: 1280, h: 720, ...d }, signal, () => {})
}
test("drag follows path and releases", async () => {
  await run({
    op: "drag",
    path: [
      [100, 100],
      [200, 200],
      [620, 290],
    ],
    duration: 120,
    hold: 20,
  })
  expect(sent[0]).toBe("press")
  expect(sent.at(-1)).toBe("release")
  expect(sent.filter((s) => s.startsWith("move ")).length).toBeGreaterThan(3)
})
test("cancel while held", async () => {
  const abort = new AbortController()
  setTimeout(() => abort.abort(), 100)
  await expect(run({ op: "hold", x: 220, y: 400, ms: 450 }, abort.signal)).rejects.toThrow()
  expect(sent).toEqual(["press", "release"])
})
test("typing and keys", async () => {
  await run({ op: "type", text: "AB 9" })
  expect(sent.join("|")).toBe("type A|type B|type  |type 9")
  await expect(run({ op: "type", text: "abc\n" })).rejects.toThrow()
  expect(sent).toEqual([])
  await expect(run({ op: "key", key: "cmd+v" })).rejects.toThrow()
})
test("bounds before touching", async () => {
  await expect(
    run({
      op: "swipe",
      path: [
        [220, 222],
        [120, 800],
      ],
      duration: 200,
      hold: 0,
    }),
  ).rejects.toThrow()
  expect(sent).toEqual([])
})
test("key chords are held then released", async () => {
  const reports: number[][] = []
  const driver = {
    ...fake,
    radio: { report: async (id: number, v: Uint8Array) => reports.push([...v]) },
  }
  await perform(
    driver,
    { op: "combo", keys: ["cmd", "a"], w: 1280, h: 720 },
    new AbortController().signal,
    () => {},
  )
  expect(reports[0].slice(0, 3)).toEqual([8, 0, 4])
  expect(reports[1]).toEqual(Array(8).fill(0))
})
test("app switcher and double tap", async () => {
  await run({ op: "apps" })
  expect(sent).toEqual(["consumer 64", "consumer 64"])
  await run({ op: "double", x: 200, y: 250 })
  expect(sent).toEqual(["click", "click"])
})
test("taps reuse the calibrated cursor and only click once", async () => {
  const calls: string[] = []
  const calibrated = {
    ...fake,
    homeFrame: async () => {
      calls.push("origin")
      return bytes
    },
    tapConfirmed: async (
      x: number,
      y: number,
      size: number[],
      sig: AbortSignal,
      check: (b: Uint8Array, p: number[]) => Promise<void>,
    ) => {
      await check(bytes, [x, y])
      calls.push("click")
    },
  }
  const result = await perform(
    calibrated,
    { op: "tap", x: 101, y: 123, w: 1280, h: 720 },
    new AbortController().signal,
    () => {},
  )
  expect(result.landed).toEqual([101, 123])
  expect(calls).toEqual(["origin", "click"])
})
test("accelerated cursor movement preserves signs and packet bounds", () => {
  expect(relativeReports(0, 0)).toEqual([])
  for (const [x, y] of [
    [1, 1],
    [13, -9],
    [-129, 124],
    [480, -1100],
    [552, 1189],
    [0, 1189],
  ]) {
    const steps = relativeReports(x, y)
    expect(steps.length).toBeLessThanOrEqual(29)
    for (const [dx, dy] of steps) {
      expect(Number.isInteger(dx) && Number.isInteger(dy)).toBe(true)
      expect(Math.hypot(dx, dy)).toBeLessThan(36)
      expect(dx * x >= 0 && dy * y >= 0).toBe(true)
    }
  }
})
const portrait = await new Bun.Image(bytes).resize(720, 1560, { fit: "fill" }).jpeg().bytes()
function calibrated(reports: number[][]) {
  return {
    ...fake,
    mirroredFrame: async () => portrait,
    travel: () => [-71, 552, 1189],
    session: 2,
    moves: 10,
    lastAt: { at: [500, 500], moves: 10, time: Date.now() },
    radio: {
      report: async (id: number, v: Uint8Array) => {
        expect(id).toBe(2)
        reports.push([...v])
      },
    },
  }
}
test("split move and click reuse one cursor move and release the button", async () => {
  const reports: number[][] = []
  const dev = calibrated(reports),
    signal = new AbortController().signal
  const request = { w: 720, h: 1560, epoch: 2, x: 385, y: 780 }
  sent.length = 0
  const a = await perform(dev, { ...request, op: "pointer" }, signal, () => {})
  expect(a.mode).toBe("relative")
  expect(a.packets).toBeGreaterThan(0)
  expect(sent).toEqual([])
  const b = await perform(dev, { ...request, op: "tap" }, signal, () => {})
  expect(b.packets).toBe(0)
  expect(reports.length).toBe(a.packets)
  expect(sent).toEqual(["press", "release"])
})
test("interrupted burst cannot click or publish a completed move", async () => {
  const abort = new AbortController(),
    dev = calibrated([])
  dev.radio.report = async () => {
    abort.abort()
  }
  sent.length = 0
  await expect(
    perform(dev, { w: 720, h: 1560, epoch: 2, x: 45, y: 190, op: "tap" }, abort.signal, () => {}),
  ).rejects.toThrow()
  expect(dev.moves).not.toBe(dev.lastAt.moves)
  expect(sent).toEqual([])
})
