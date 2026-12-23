#!/usr/bin/env python3
"""scripts/lib/wine_sync.sh: the NT sync method comes from what the runner supports, not from /dev/ntsync alone."""
import os
import subprocess
import tempfile
import unittest

LIB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "lib", "wine_sync.sh")


def sh(code, *args):
    return subprocess.run(["bash", "-c", f'source "{LIB}"; {code}', "_", *args],
                          capture_output=True, text=True, check=True).stdout.strip()


class TestCaps(unittest.TestCase):
    def runner(self, wineserver: bytes, ntdll: bytes):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        os.makedirs(os.path.join(tmp.name, "bin"))
        os.makedirs(os.path.join(tmp.name, "lib", "wine", "x86_64-unix"))
        for rel, data in (("bin/wineserver", wineserver), ("bin/wine", b"#!/bin/sh\n"),
                          ("lib/wine/x86_64-unix/ntdll.so", ntdll)):
            with open(os.path.join(tmp.name, rel), "wb") as f:
                f.write(data)
        return os.path.join(tmp.name, "bin", "wine")

    def test_upstream_staging_has_only_ntsync(self):
        self.assertEqual(sh('wine_sync_caps "$1"', self.runner(b"\x00ntsync\x00", b"\x00nothing\x00")), "ntsync")

    def test_ge_proton8_has_esync_and_fsync(self):
        wine = self.runner(b"\x00server\x00", b"\x00WINEESYNC\x00WINEFSYNC\x00")
        self.assertEqual(sh('wine_sync_caps "$1"', wine), "esync fsync")


class TestChoose(unittest.TestCase):
    def choose(self, caps, dev, esync, fsync):
        return sh('wine_sync_choose "$1" "$2" "$3" "$4"', caps, dev, esync, fsync)

    def test_ntsync_when_device_and_runner_support_it(self):
        self.assertEqual(self.choose("ntsync", "1", "1", "1"), "ntsync")

    def test_ge_runner_keeps_fsync_even_with_the_device(self):
        self.assertEqual(self.choose("esync fsync", "1", "1", "1"), "fsync")
        self.assertEqual(self.choose("esync fsync", "1", "1", "0"), "esync")

    def test_staging_without_the_device_is_server_side_not_esync(self):
        # WINEESYNC=1 is a no-op on wine-11.22-staging: the log must not claim it
        self.assertEqual(self.choose("ntsync", "0", "1", "1"), "server")


if __name__ == "__main__":
    unittest.main()
