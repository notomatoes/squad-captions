import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from app import Studio, read_team, rebind, validate_rows
from audio import Capture
from recognition import Voices


class BindingTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        devices = patch("app.list_devices", return_value={"mic": ["mic"], "yy": []})
        devices.start()
        self.addCleanup(devices.stop)
        self.path = Path(folder.name) / "settings.json"
        self.studio = Studio(self.path)

    def test_migrate_preserves_names_profiles_and_positions(self):
        original = dict(names=["1号", "二号", "小王", "四号"], profiles={"3": [0, 1]})
        self.assertEqual(read_team(original), (["", "", "小王", ""], [1, 0, 3, 0]))
        self.path.write_text(json.dumps(original), "utf-8")
        studio = Studio(self.path)
        studio.update_member(dict(slot=1, row=3, name="1号"))
        loaded = Studio(self.path)
        self.assertEqual(loaded.names, ["1号", "", "小王", ""])
        self.assertEqual(loaded.profiles, original["profiles"])
        self.assertEqual(loaded.bindings, [3, 0, 1, 0])

    def test_swap_keeps_scroll_and_layout(self):
        s = self.studio
        s.report("caption", dict(slot=1, source="mic", final=True, text="第一句"))
        s.report("caption", dict(slot=2, source="yy", final=True, text="架枪"))
        self.assertEqual(s.hud()["texts"], ["第一句", "", "", ""])
        s.update_member(dict(slot=2, row=4))
        s.update_member(dict(slot=1, row=4))
        s.report("caption", dict(slot=1, source="mic", final=False, text="第二句"))
        self.assertEqual(s.hud()["texts"], ["第一句　第二句", "架枪", "", ""])
        self.assertEqual(s.hud()["layout"][:2], [s.layout[3], s.layout[0]])
        self.assertEqual(s.hud(True)["layout"], s.layout)
        self.assertEqual(s.hud(True)["names"][3], "第 4 行 · 我")
        asyncio.run(s.control({"action": "output", "enabled": False}))
        s.report("caption", dict(slot=1, source="mic", final=True, text="测试"))
        self.assertEqual(s.hud()["texts"], [""] * 4)
        asyncio.run(s.control({"action": "output", "enabled": True}))
        self.assertEqual(s.hud()["texts"], [""] * 4)

    def test_detect_and_pin_two_people_independently(self):
        s = self.studio
        voices = Voices({}, lambda i, v: s.report("discovered", (i, v)))
        a, b, c = np.eye(3)
        self.assertEqual(voices.identify(a, learn=True), 2)
        self.assertEqual(voices.identify(b, learn=True), 3)
        s.update_member(dict(slot=3, row=2, name="B"))
        voices.update(s.profiles)
        self.assertEqual(voices.identify(a, learn=False), 2)
        self.assertEqual(voices.identify(c, learn=True), 4)
        s.update_member(dict(slot=2, row=3))
        loaded = Studio(self.path)
        self.assertEqual(loaded.bindings, [1, 3, 2, 0])
        self.assertEqual(set(loaded.profiles), {"2", "3"})
        loaded.forget([3])
        self.assertEqual(loaded.bindings, [1, 3, 0, 0])
        self.assertEqual(set(loaded.profiles), {"2"})

    def test_failed_save_restores_mapping(self):
        with patch.object(self.studio, "save", side_effect=OSError), self.assertRaises(OSError):
            self.studio.update_member(dict(slot=1, row=4, name="me"))
        self.assertEqual(self.studio.bindings, [1, 0, 0, 0])
        self.assertEqual(self.studio.names, [""] * 4)
        self.assertEqual(self.studio.name_history, [])

    def test_nickname_history_survives_reassigning_and_forgetting(self):
        self.path.write_text(json.dumps(dict(names=["", "小王", "", ""])), "utf-8")
        studio = Studio(self.path)
        self.assertEqual(studio.snapshot()["nameHistory"], ["小王"])
        studio.update_member(dict(slot=2, name="  阿杰  "))
        studio.update_member(dict(slot=3, name="小王"))
        studio.update_member(dict(slot=3, name=" "))
        studio.forget([2])
        loaded = Studio(self.path)
        self.assertEqual(loaded.names, [""] * 4)
        self.assertEqual(loaded.snapshot()["nameHistory"], ["小王", "阿杰"])
        self.assertNotIn("nameHistory", loaded.snapshot(overlay=True))
        self.assertNotIn("nameHistory", loaded.hud())

    def test_pausing_mid_name_saves_label_without_collecting_fragments(self):
        s = self.studio
        s.update_member(dict(slot=1, name="小", draft=True))
        self.assertEqual(Studio(self.path).names[0], "小")
        s.update_member(dict(slot=1, row=2))
        self.assertEqual(s.name_history, [])
        s.update_member(dict(slot=1, name="小王", draft=True))
        s.update_member(dict(slot=1, name="小王"))
        self.assertEqual(Studio(self.path).name_history, ["小王"])

    def test_idle_device_save_and_rollback(self):
        s = self.studio
        s.devices["yy"].append("speaker")
        asyncio.run(s.control(dict(action="devices", selected=dict(mic="mic", yy="speaker"))))
        self.assertEqual(json.loads(self.path.read_text("utf-8"))["devices"], s.selected)
        with patch.object(s, "save", side_effect=OSError), self.assertRaises(OSError):
            s.select_devices(dict(mic="mic", yy=""))
        self.assertEqual(s.selected["yy"], "speaker")

    def test_named_voice_returns_in_free_slot_after_restart(self):
        s = self.studio
        a, b, c = np.eye(3)
        s.report("discovered", (2, a))
        s.update_member(dict(slot=2, row=3, name="老马"))
        asyncio.run(s.control(dict(action="leave", slot=2)))
        self.assertEqual(s.bindings, [1, 0, 0, 0])
        self.assertEqual(s.snapshot()["reserve"], ["老马"])
        self.assertNotIn("reserve", s.snapshot(overlay=True))
        self.assertNotIn("reserve", s.hud())
        s.report("discovered", (2, b))
        s.update_member(dict(slot=2, row=4, name="阿杰"))
        s = Studio(self.path)
        s.selected["yy"] = "speaker"
        s.capture = Capture(None, s.selected, s.profiles, s.report, s.reserve)
        voices = s.capture.voices
        self.assertEqual(voices.identify(a, learn=False), 0)
        self.assertEqual(voices.identify(a, learn=True), 3)
        command, value = s.capture.commands.get_nowait()
        self.assertEqual(command, "profiles")
        voices.update(*value)
        self.assertEqual(voices.identify(a, learn=False), 3)
        self.assertEqual(voices.identify(b, learn=False), 2)
        self.assertEqual(voices.identify(c, learn=True), 4)
        loaded = Studio(self.path)
        self.assertEqual(loaded.names, ["", "阿杰", "老马", ""])
        self.assertEqual(loaded.bindings, [1, 4, 0, 0])
        self.assertEqual(loaded.profiles["3"], a.tolist())
        self.assertFalse(loaded.reserve)

    def test_move_voice_manually_delete_and_rollback(self):
        s = self.studio
        s.enrolling = 2
        s.report("profile", (2, np.array([1, 0])))
        s.update_member(dict(slot=2, name="小林"))
        with patch.object(s, "save", side_effect=OSError), self.assertRaises(OSError):
            s.forget([2], keep=True)
        self.assertEqual(s.profiles, {"2": [1, 0]})
        self.assertFalse(s.reserve)
        s.forget([2], keep=True)
        with patch.object(s, "save", side_effect=OSError), self.assertRaises(OSError):
            s.update_member(dict(slot=4, name="小林"))
        self.assertEqual(s.reserve, {"小林": [1, 0]})
        self.assertFalse(s.profiles)
        s.update_member(dict(slot=4, name="小林"))
        self.assertEqual(s.profiles, {"4": [1, 0]})
        s.forget([4], keep=True)
        asyncio.run(s.control(dict(action="deleteVoice", name="小林")))
        self.assertFalse(Studio(self.path).reserve)
        self.assertEqual(Studio(self.path).name_history, ["小林"])

    def test_width_migrates_and_follows_row_after_swap(self):
        old = [dict(x=240, y=840 + i * 40, scale=1.25) for i in range(4)]
        self.path.write_text(json.dumps({"layout": old}), "utf-8")
        s = Studio(self.path)
        self.assertEqual(s.layout[2], dict(old[2], width=360))
        s.layout[2]["width"] = 260
        s.update_member(dict(slot=2, row=3))
        s.update_member(dict(slot=1, row=3))
        loaded = Studio(self.path)
        self.assertEqual([pos["width"] for pos in loaded.hud()["layout"][:2]], [260, 360])
        self.assertEqual(validate_rows(old, loaded.layout), loaded.layout)
        for invalid in (159, 1921, 360.5, True, "300", None):
            with self.assertRaises(ValueError):
                validate_rows([dict(old[0], width=invalid), *old[1:]])

    def test_invalid_binding(self):
        for row in (-1, True, "1", 5):
            with self.assertRaises(ValueError):
                rebind([1, 0, 0, 0], 2, row)
