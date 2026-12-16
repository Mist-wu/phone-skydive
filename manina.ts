import { homedir } from "node:os"
import { join } from "node:path"

export const maninaRoot = process.env.MANINA_ROOT || join(homedir(), "Github", "manina")
export const driver = (name: "phone" | "pointing" | "hid") =>
  join(maninaRoot, "packages", "core", "src", "device", "iphone", name + ".ts")
