// Private per-user Unix socket adapter. Loads the device library only, never the Manina CLI or server.
import { homedir } from "node:os"
import { join } from "node:path"
import { readFileSync, mkdirSync, writeFileSync, existsSync, renameSync } from "node:fs"
import { randomBytes } from "node:crypto"
import { createInterface } from "node:readline"
import { createServer } from "node:net"
import { maninaRoot as src, driver } from "./manina"
process.umask(0o077)
const base = join(homedir(), "Library/Application Support")
const profile = join(base, "SkydivePhone")
const main = JSON.parse(readFileSync(join(base, "Manina/iphone.json"), "utf8"))
if ((main.name ?? "main") !== "main" || !main.owner || main.pending || !main.mirrors?.length)
  throw Error("Main iPhone has no confirmed pairing")
if (
  main.phones?.some(
    (p: any) => p.owner === main.owner || p.mirrors?.some((m: string) => main.mirrors.includes(m)),
  )
)
  throw Error("Phone identity ambiguous")
mkdirSync(profile, { recursive: true, mode: 0o700 })
const conf = join(profile, "iphone.json")
const identity = existsSync(conf)
  ? JSON.parse(readFileSync(conf, "utf8")).identity
  : "02:" + randomBytes(5).toString("hex").match(/../g)!.join(":")
if (identity === main.identity || !/^02(:[a-f0-9]{2}){5}$/.test(identity))
  throw Error("Independent AirPlay profile required")
const { owner, phoneIp, mirrors, measured, pointer, denied } = main
writeFileSync(
  conf + ".new",
  JSON.stringify({
    identity,
    receiver: "Skydive Phone",
    owner,
    phoneIp,
    mirrors,
    measured,
    pointer,
    denied,
  }),
  { mode: 0o600 },
)
renameSync(conf + ".new", conf)
Object.assign(process.env, {
  MANINA_CONFIG_DIR: profile,
  MANINA_TELEMETRY: "0",
  DO_NOT_TRACK: "1",
  MANINA_NO_UPDATE_CHECK: "1",
  MANINA_AIRPLAY: "480 1040 30",
  MANINA_NATIVE: join(src, ".build/native"),
})
const { IPhone } = await import(driver("phone"))
let gestures = await import("./gestures.ts")
let revision = Bun.file(join(import.meta.dir, "gestures.ts")).lastModified
const phone = new IPhone("main")
const status = () => {
  const s = phone.status()
  const known =
    !!s.mirroring && mirrors.includes(phone.sender) && (!s.model || s.model.startsWith("iPhone"))
  return {
    version: 3,
    phone: "main",
    receiver: "Skydive Phone",
    bluetooth: s.bluetooth === "powered on",
    keyboard: s.keyboard,
    mirror: known,
    rejected: s.mirroring && !known,
    epoch: phone.session,
    paired: s.paired,
    stage: !s.keyboard && s.stage === "reached the iPhone" ? "waiting" : undefined,
    hardware: ["permission denied", "powered off", "the Bluetooth helper stopped"].includes(
      s.bluetooth,
    )
      ? s.bluetooth
      : undefined,
  }
}
let active: AbortController | undefined,
  closing = false
async function close() {
  if (closing) return
  closing = true
  active?.abort()
  await phone.stop(false).catch(() => {})
  process.exit(0)
}
process.on("SIGTERM", close)
process.on("SIGINT", close)
function requireLink(epoch: number) {
  const s = status()
  if (
    !s.keyboard ||
    !s.mirror ||
    s.epoch !== epoch ||
    phone.saved.owner !== owner ||
    phone.saved.pending
  )
    throw Error("link")
}
async function handle(d: any, reply: (o: any) => void) {
  const { id, op, epoch } = d
  if (op === "stop") {
    active?.abort()
    return reply({ id, ok: true })
  }
  if (op === "status") return reply({ id, ok: true, ...status() })
  if (op === "frame") {
    const s = status()
    if (!s.mirror) throw Error("link")
    const data = await phone.mirroredFrame()
    if (!data || !status().mirror || s.epoch !== phone.session) throw Error("link")
    return reply({ id, ok: true, epoch: s.epoch, image: Buffer.from(data).toString("base64") })
  }
  if (active) throw Error("busy")
  requireLink(epoch)
  const control = (active = new AbortController())
  const timer = setTimeout(() => control.abort(), 13500)
  try {
    const current = Bun.file(join(import.meta.dir, "gestures.ts")).lastModified
    if (current !== revision) {
      gestures = await import("./gestures.ts?revision=" + current)
      revision = current
    }
    const result = await gestures.perform(phone, d, control.signal, () => requireLink(epoch))
    return reply({ id, ok: true, ...result })
  } finally {
    clearTimeout(timer)
    active = undefined
  }
}
const listener = createServer((sock) => {
  sock.on("error", () => {})
  const lines = createInterface({ input: sock })
  const reply = (obj: any) => {
    if (!sock.destroyed) sock.end(JSON.stringify(obj) + "\n")
  }
  lines.once("line", (line) => {
    let d
    try {
      d = JSON.parse(line)
    } catch {
      return sock.destroy()
    }
    handle(d, reply).catch((e: any) =>
      reply({
        ok: false,
        error: ["link", "pointer", "size", "busy", "bounds", "changed", "invalid"].includes(
          e.message,
        )
          ? e.message
          : e.name === "AbortError"
            ? "cancel"
            : "driver",
      }),
    )
  })
})
listener.listen(join(profile, "phone.sock"))
