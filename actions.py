"""Decode the wire actions without touching the phone."""

import itertools
import math
import re

from rtc import Halt

KEYS = {"enter", "esc", "tab", "space", "backspace", "up", "down", "left", "right"}
DIRECT = {"home": "Home", "back": "Back", "spotlight": "Spotlight", "apps": "App Switcher"}
DIRS = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}


def valid(test, why="Unsupported action. No input sent."):
    if not test:
        raise Halt(why)


def number(x, low, high):
    valid(type(x) in (float, int) and math.isfinite(x) and low <= x <= high)
    return x


def xy(c, size):
    def axis(key, n):
        z = c.get(key)
        if isinstance(z, dict):
            z = z.get("absolute")
        valid(type(z) is int, "Expected absolute coordinates.")
        return max(1, min(n - 2, number(z, 0, n - 1)))

    return [axis("x", size[0]), axis("y", size[1])]


def text_action(value):
    valid(
        isinstance(value, str) and 1 <= len(value) <= 256 and all(c.isprintable() for c in value),
        "Use a single line of up to 256 characters.",
    )
    return {"op": "type" if value.isascii() else "paste", "text": value}


def swipe(dx, dy, size, anchor=None):
    w, h = size
    # Screen content follows the finger. A downward wheel scroll has negative dy.
    if abs(dx) > abs(dy):
        dy = 0
    else:
        dx = 0
    valid(dx or dy)
    axis = 0 if dx else 1
    extent = size[axis]
    signed = dx or dy
    delta = math.copysign(min(0.53, max(0.18, abs(signed) / extent)), signed)
    p = [0.5, 0.50]
    if anchor:
        p = [max(0.19, min(0.81, a / b)) for a, b in zip(anchor, size, strict=False)]
    p[axis] = max(
        0.14 - min(0, delta), min(0.86 - max(0, delta), p[axis] if anchor else 0.5 - delta / 2)
    )
    end = p[:]
    end[axis] += delta
    path = [[round(x * w), round(y * h)] for x, y in [p, end]]
    return {"op": "swipe", "path": path, "hold": 22, "duration": round(105 + abs(delta) * 130)}


def phone_gesture(action, size):
    # The AssistiveTouch mouse cannot reliably swipe across the Home indicator.
    if action["op"] not in ("drag", "swipe"):
        return action
    (x, y), (end_x, end_y) = action["path"][0], action["path"][-1]
    w, h = size
    if (
        y >= h * 0.95
        and w * 0.25 < x < w * 0.75
        and y - end_y > h * 0.1
        and abs(x - end_x) < w * 0.18
    ):
        return {"op": "home"}
    return action


def manual(d, size):
    valid(isinstance(d, dict))
    op = d.get("op")
    w, h = size
    if op in DIRECT:
        return {"op": op}
    if op == "key" and d.get("key") in KEYS:
        return {"op": op, "key": d["key"]}
    if op == "type":
        return text_action(d.get("text"))
    if op == "combo" and d.get("name") in CHORDS:
        return combo(CHORDS[d["name"]].split("+"))
    if op == "swipe" and d.get("dir") in DIRS:
        dx, dy = DIRS[d["dir"]]
        return swipe(dx * w * 0.47, dy * h * 0.42, size)
    if op in ("tap", "hold", "drag"):
        pts = d.get("path")
        valid(isinstance(pts, list) and 1 <= len(pts) <= 120)
        for pt in pts:
            valid(isinstance(pt, list) and len(pt) == 2)
            for v, n in zip(pt, size, strict=False):
                valid(type(v) is int and 1 <= v < n - 1)
        if op == "drag":
            valid(len(pts) > 1)
            return {
                "op": op,
                "path": pts,
                "hold": round(number(d.get("hold", 0), 0, 2000)),
                "duration": round(number(d.get("duration"), 65, 3600)),
            }
        p = {"op": op, "x": pts[0][0], "y": pts[0][1]}
        if op == "hold":
            p["ms"] = round(number(d.get("ms", 650), 300, 3000))
        return p
    raise Halt("Unsupported control.")


def label(a):
    op = a["op"]
    if op in DIRECT:
        return DIRECT[op]
    if op in ("tap", "hold"):
        return ("Tap" if op == "tap" else f"Hold {a['ms']} ms at") + f" ({a['x']}, {a['y']})"
    if op in ("drag", "swipe"):
        p, q = a["path"][0], a["path"][-1]
        return f"{op.title()} ({p[0]}, {p[1]}) → ({q[0]}, {q[1]})"
    if op == "double":
        return "Double tap"
    if op == "pointer":
        return "Move pointer"
    if op == "combo":
        return "Press " + " + ".join(a["keys"])
    if op == "key":
        return "Press " + a["key"].title()
    if op == "type":
        return "Type “" + a["text"] + "”"
    if op == "paste":
        return "Replace Mac clipboard and paste “" + a["text"] + "”"
    raise Halt("Unsupported operation.")


DRAW = {
    "box",
    "rect",
    "line",
    "circle",
    "arc",
    "fill",
    "polyline",
    "canvas",
    "angle",
    "platter",
    "label",
    "clear",
    "clear_annotations",
    "canvas_list",
    "ink",
    "drawing",
    "annotation",
    "draw",
}
SYSTEM = {
    "finish",
    "stop",
    "hangup",
    "inspect",
    "confirm",
    "cancel_confirmation",
    "activate",
    "dismiss",
}
CHORDS = {
    "copy": "cmd+c",
    "paste": "cmd+v",
    "cut": "cmd+x",
    "undo": "cmd+z",
    "redo": "cmd+shift+z",
    "select_all": "cmd+a",
    "find": "cmd+f",
    "search": "cmd+space",
    "close": "esc",
    "switch_app": "cmd+tab",
    "app_switcher": "cmd+tab",
    "show_home": "cmd+h",
    "back": "cmd+[",
    "spotlight": "cmd+space",
    "home": "cmd+h",
}


def combo(keys, ms=40):
    keys = [
        {
            "command": "cmd",
            "control": "ctrl",
            "option": "alt",
            "escape": "esc",
            "return": "enter",
            " ": "space",
        }.get(k, k)
        for k in keys
    ]
    valid(1 <= len(keys) <= 5 and all(k in ("cmd", "ctrl", "shift", "alt") for k in keys[:-1]))
    key = keys[-1]
    valid(isinstance(key, str) and (key in KEYS or re.fullmatch(r"[a-z0-9.,;='\[\]/-]", key)))
    joined = "+".join(keys)
    if joined in ("cmd+[", "cmd+left"):
        return {"op": "back"}
    if joined == "cmd+h":
        return {"op": "home"}
    if joined == "cmd+space":
        return {"op": "spotlight"}
    if joined == "cmd+tab":
        return {"op": "apps"}
    return {"op": "combo", "keys": keys, "ms": round(number(ms, 30, 3000))}


def overlay(c, kind, size):
    def val(n):
        if isinstance(n, dict):
            n = n.get("absolute", 0)
        return number(n, -20000, 20000)

    def pos(d):
        if isinstance(d, (list, tuple)) and len(d) == 2:
            return [val(n) for n in d]
        if not isinstance(d, dict):
            return [0, 0]
        return [val(d.get("x", 0)), val(d.get("y", 0))]

    points = c.get("points") or c.get("path") or []
    valid(isinstance(points, list))
    rect = c.get("rect") if isinstance(c.get("rect"), dict) else c
    x, y = pos(c.get("origin") or c.get("from") or c.get("center") or rect)
    wh = c.get("size") if isinstance(c.get("size"), dict) else rect
    w, h = val(wh.get("width", 0)), val(wh.get("height", 0))
    if c.get("to") is not None:
        tx, ty = pos(c["to"])
        w, h = tx - x, ty - y
    return {
        "shape": kind,
        "x": x,
        "y": y,
        "width": w,
        "height": h,
        "radius": val(c.get("radius", 0)),
        "start": val(c.get("start_degrees", 0)),
        "end": val(c.get("end_degrees", 360)),
        "points": [pos(p) for p in points[:256]],
        "text": str(c.get("text") or c.get("title") or "")[:140],
        "size": list(size),
    }


class Decoder:
    def __init__(self):
        self.last = None
        self.drag = None
        self.cmd = None
        self.moved = None
        self.cursor = None

    def decode(self, c, ntp, size, original):
        k = c.get("type", "")
        self.moved = None
        valid(type(ntp) is int, "Missing frame time.")
        valid(isinstance(k, str) and k.startswith("computer."))
        k = k[9:]

        def scale(p):
            return [
                max(1, min(b - 2, round(a * b / s)))
                for a, b, s in zip(p, original, size, strict=False)
            ]

        def pos():
            valid(self.last and abs(ntp - self.last[1]) <= 3200, "No recent target.")
            return scale(self.last[0])

        kind = k.split(".")[-1]
        if kind in ("finish", "stop", "hangup"):
            return {"op": "end"}
        if kind in DRAW or k.startswith(("drawing.", "annotation.", "canvas.", "draw.")):
            return {"op": "overlay", "drawing": overlay(c, kind, size)}
        if kind in SYSTEM:
            if kind == "dismiss":
                return {"op": "key", "key": "esc"}
            # A macOS window identifier cannot address an iOS process. Expose the
            # visible app cards so the next frame can guide selection.
            if kind == "activate":
                return {"op": "apps"}
            return {"op": "system", "name": kind}
        if self.cmd is not None:
            if k in ("press", "hold") and not self.cmd["pressed"]:
                key = c.get("character") or c.get("key")
                valid(isinstance(key, str))
                self.cmd["keys"].append(key)
                self.cmd["pressed"] = k == "press"
                return
            if k == "sleep":
                self.cmd["ms"] += number(c.get("ms", 0), 0, 3000)
                return
            valid(k == "release", "Incomplete key combination.")
            q = self.cmd
            self.cmd = None
            return combo(q["keys"], max(40, q["ms"]))
        if k == "move":
            coord = {}
            for i, name in enumerate(("x", "y")):
                comp = c.get(name)
                if isinstance(comp, dict) and "relative" in comp:
                    valid(self.cursor, "Missing pointer position.")
                    comp = {
                        "absolute": round(
                            self.cursor[i] + number(comp["relative"], -size[i], size[i])
                        )
                    }
                coord[name] = comp
            p = xy(coord, size)
            self.cursor = p
            self.last = (p, ntp)
            self.moved = p
            if self.drag:
                path = self.drag["path"]
                if path[-1] != scale(p):
                    valid(len(path) < 120, "Path too long.")
                    path.append(scale(p))
            return
        if k in ("wait", "sleep"):
            if self.drag:
                ms = round(number(c.get("ms", 0), 0, 3000))
                self.drag["hold" if len(self.drag["path"]) == 1 else "extra"] += ms
            elif k == "sleep":
                return {"op": "pause", "ms": number(c.get("ms", 0), 0, 10000)}
            elif k == "wait":
                return {
                    "op": "pause",
                    "ms": round(
                        1000
                        * max(
                            0,
                            min(
                                8,
                                number(c.get("timestamp", 0), 0, 1e12)
                                - __import__("time").monotonic(),
                            ),
                        )
                    ),
                }
            return
        if self.drag:
            valid(k == "release", "Incomplete drag.")
            d = self.drag
            self.drag = None
            self.last = None
            path = d["path"]
            ms = d["hold"]
            valid(ms <= 3000)
            if max(math.dist(path[0], p) for p in path) < 12:
                valid(ms >= 300, "Unclear press duration.")
                return {"op": "hold", "x": path[0][0], "y": path[0][1], "ms": ms}
            length = sum(math.dist(a, b) for a, b in itertools.pairwise(path))
            return {
                "op": "drag",
                "path": path,
                "hold": min(ms, 2000),
                "duration": min(3600, max(125, round(length * 0.65) + d["extra"])),
            }
        if k == "drag" and c.get("button") == "left":
            self.drag = {"path": [pos()], "hold": 0, "extra": 0}
            return
        if k in ("click", "double_click", "tap", "double_tap", "long_press"):
            button = c.get("button", "left")
            valid(button in ("left", "right"))
            if "x" in c or "y" in c:
                self.cursor = xy(c, size)
                self.last = (self.cursor, ntp)
            x, y = pos()
            if k == "long_press":
                return {
                    "op": "hold",
                    "x": x,
                    "y": y,
                    "ms": round(number(c.get("ms", 680), 300, 3000)),
                }
            if button == "right":
                return {"op": "hold", "x": x, "y": y, "ms": 680}
            return {
                "op": "double"
                if k in ("double_click", "double_tap") or c.get("count") == 2
                else "tap",
                "x": x,
                "y": y,
            }
        if k == "swipe":
            if "from" in c and "to" in c:
                valid(all(isinstance(c[t], dict) for t in ("from", "to")))
                path = [scale(xy(c[t], size)) for t in ("from", "to")]
                return {
                    "op": "swipe",
                    "path": path,
                    "hold": 22,
                    "duration": round(number(c.get("ms", 200), 65, 3600)),
                }
            return manual({"op": "swipe", "dir": c.get("direction")}, original)
        if k == "scroll":
            dx, dy = (number(c.get(i, 0), -10000, 10000) for i in ("dx", "dy"))
            anchor = self.last[0] if self.last and abs(ntp - self.last[1]) < 3200 else None
            self.last = None
            a = swipe(dx, dy, size, anchor)
            a["path"] = [scale(p) for p in a["path"]]
            return a
        self.last = None
        if k in ("text", "type"):
            return text_action(c.get("text"))
        if k == "press":
            char = c.get("character")
            key = c.get("key")
            if char is not None:
                return text_action(char)
            if key in ("escape", "esc"):
                key = "esc"
            if key in KEYS:
                return {"op": "key", "key": key}
            if isinstance(key, str) and len(key) == 1:
                return text_action(key)
            if key in ("home", "back"):
                return {"op": key}
        if k == "hotkey" and isinstance(c.get("keys"), list):
            valid(all(isinstance(v, str) for v in c["keys"]))
            return combo(c["keys"])
        if k in CHORDS or k == "hotkey":
            name = c.get("name") if k == "hotkey" else k
            valid(isinstance(name, str))
            return combo(CHORDS.get(name, name).split("+"))
        if k == "hold":
            key = c.get("key") or c.get("character")
            valid(isinstance(key, str))
            self.cmd = {"keys": [key], "ms": 0, "pressed": False}
            return
        if k == "release":
            return {"op": "pause", "ms": 0}
        if k in DIRECT:
            return {"op": k}
        raise Halt("Unsupported input. Control paused.")
