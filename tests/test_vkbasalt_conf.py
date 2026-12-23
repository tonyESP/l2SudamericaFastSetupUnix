#!/usr/bin/env python3
"""scripts/vkbasalt_conf.py: one reader of vkBasalt.conf for every tool, aware of the A/B chains (effectsN)."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import vkbasalt_conf as vc  # noqa: E402


class TestChains(unittest.TestCase):
    def parse(self, text):
        with tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False) as f:
            f.write(text)
        self.addCleanup(os.remove, f.name)
        return vc.read(f.name)

    def test_values_and_comments(self):
        kv = self.parse('# c\neffects = a : b\nlutFile = "/x y.cube"\nbad line\n')
        self.assertEqual(kv["lutFile"], "/x y.cube")
        self.assertEqual(vc.chains(kv), {"effects": ["a", "b"]})

    def test_variant_chains_in_order(self):
        kv = self.parse("effects3 = c\neffects = a\neffects2 = b:a\neffectsX = no\n")
        self.assertEqual(list(vc.chains(kv)), ["effects", "effects2", "effects3"])
        self.assertEqual(vc.all_effects(kv), {"a", "b", "c"})


if __name__ == "__main__":
    unittest.main()
