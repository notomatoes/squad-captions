import unittest

import numpy as np

from recognition import Voices


class VoiceTests(unittest.TestCase):
    def test_three_visitors_and_an_unknown(self):
        voices = Voices({})
        a, b, c, other = np.eye(4)
        self.assertEqual([voices.identify(v, learn=True) for v in [a, b, c, b, other]], [2, 3, 4, 3, 0])

    def test_previews_do_not_create_profiles(self):
        voices = Voices({})
        self.assertEqual(voices.identify(np.ones(1), learn=False), 0)
        self.assertFalse(voices.temporary)

    def test_reserve_never_steals_an_active_slot_or_wins_a_tie(self):
        a, b, c, d = np.eye(4)
        profiles = {"2": a, "3": b, "4": c}
        voices = Voices(profiles, reserve={"小王": d}, on_return=lambda *args: self.fail())
        self.assertEqual(voices.identify(d, learn=True), 0)
        voices.update({"2": a}, {"老马": b})
        self.assertEqual(voices.identify((a + b) / np.sqrt(2), learn=True), 0)
        self.assertEqual(voices.identify(a, learn=True), 2)

    def test_ambiguous_or_unregistered_voices_stay_anonymous(self):
        voices = Voices({"2": [1, 0, 0], "4": [0, 1, 0]})
        self.assertEqual(voices.identify(np.array([.71, .70, 0]), learn=True), 0)
        self.assertEqual(voices.identify(np.array([0, 0, 1]), learn=True), 0)
        self.assertEqual(voices.identify(np.array([0, 1, 0]), learn=False), 4)
        self.assertFalse(voices.temporary)


if __name__ == "__main__":
    unittest.main()
