import unittest

from actions import Decoder, Halt, combo, manual, text_action
from rtc import video_size


class Mapping(unittest.TestCase):
    def setUp(self):
        self.d = Decoder()

    def cmd(self, kind, **fields):
        return self.d.decode(
            {"type": "computer." + kind, **fields}, 4006336386268, (480, 1040), (720, 1560)
        )

    def move(self, x, y):
        self.cmd("move", x={"absolute": x}, y={"absolute": y})

    def test_tap(self):
        self.move(410, 920)
        self.assertEqual(self.cmd("click", button="left"), {"op": "tap", "x": 615, "y": 1380})

    def test_wheel_and_anchor(self):
        self.move(240, 520)
        a = self.cmd("scroll", dy=-520, dx=0)
        self.assertGreater(a["path"][0][1], a["path"][1][1])
        for direction, axis, sign in [
            ("up", 1, -1),
            ("down", 1, 1),
            ("left", 0, -1),
            ("right", 0, 1),
        ]:
            a = manual({"op": "swipe", "dir": direction}, (720, 1560))
            self.assertGreater((a["path"][1][axis] - a["path"][0][axis]) * sign, 0)

    def test_long(self):
        self.move(200, 355)
        self.cmd("drag", button="left")
        self.cmd("sleep", ms=1000.0)
        self.assertEqual(self.cmd("release")["ms"], 1000)

    def test_drag(self):
        self.move(398, 153)
        self.cmd("drag", button="left")
        for y in (175, 205, 235, 265, 295, 325, 355, 385, 405):
            self.move(398, y)
        a = self.cmd("release")
        self.assertEqual(a["op"], "drag")
        self.assertEqual(len(a["path"]), 10)

    def test_keyboard(self):
        self.assertEqual(self.cmd("text", text="Hello World")["text"], "Hello World")
        self.assertEqual(self.cmd("press", key="enter")["key"], "enter")
        self.assertEqual(self.cmd("hotkey", name="spotlight")["op"], "spotlight")
        self.cmd("hold", key="cmd")
        self.cmd("press", character="[")
        self.assertEqual(self.cmd("release")["op"], "back")
        self.assertEqual(text_action("天气")["op"], "paste")
        self.assertEqual(combo(["cmd", "a"])["keys"], ["cmd", "a"])
        self.assertRaises(Halt, text_action, "abc\n")

    def test_relative(self):
        self.move(200, 355)
        self.cmd("move", x={"relative": 20}, y={"relative": -15})
        self.assertEqual(
            self.cmd("click", button="right"), {"op": "hold", "x": 330, "y": 510, "ms": 680}
        )

    def test_control(self):
        for k in [
            "box",
            "rect",
            "line",
            "circle",
            "fill",
            "arc",
            "polyline",
            "canvas",
            "angle",
            "platter",
            "clear_annotations",
        ]:
            self.assertEqual(self.cmd(k)["op"], "overlay")
        for k in ["finish", "stop", "hangup"]:
            self.assertEqual(self.cmd(k)["op"], "end")
        self.assertEqual(self.cmd("sleep", ms=50)["ms"], 50)
        self.assertEqual(video_size(720, 1560), (480, 1040))

    def test_app_switching(self):
        for name in ("activate", "app_switcher", "switch_app", "apps"):
            self.assertEqual(self.cmd(name), {"op": "apps"})
        self.assertEqual(self.cmd("hotkey", keys=["command", "tab"]), {"op": "apps"})
        self.assertEqual(self.cmd("hotkey", name="copy")["keys"], ["cmd", "c"])
        self.assertEqual(self.cmd("dismiss")["key"], "esc")

    def test_direct_gestures(self):
        self.assertEqual(self.cmd("tap", x=200, y=200), {"op": "tap", "x": 300, "y": 300})
        self.assertEqual(self.cmd("double_tap", x=0, y=0)["op"], "double")
        self.assertEqual(self.cmd("long_press", x=150, y=340, ms=820)["ms"], 820)
        self.assertEqual(self.cmd("swipe", direction="up")["op"], "swipe")
        self.assertEqual(
            self.cmd("swipe", **{"from": {"x": 30, "y": 40}, "to": {"x": 220, "y": 80}})["path"],
            [[45, 60], [330, 120]],
        )
        self.assertRaises(Halt, self.cmd, "click", x=200)

    def test_bounds(self):
        self.assertRaises(Halt, self.move, 480, 1000)
        self.assertRaises(Halt, self.cmd, "click", button="left")
        self.assertRaises(Halt, manual, {"op": "drag", "path": [[3, 3], [-1, 5]]}, (720, 1560))


if __name__ == "__main__":
    unittest.main()
