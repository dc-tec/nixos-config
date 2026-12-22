"""Run with GOCACHETRIM pointing at the Nix-built executable."""

import contextlib
import io
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import policy

GIB = policy.GIB


class Storage(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.root = self.home / "Library/Caches/go-build"
        self.root.mkdir(parents=True)
        self.state = self.home / "Library/build-storage"
        self.state.mkdir(mode=0o700)
        self.settings = {
            "go": shutil.which("go"),
            "trim": os.environ["GOCACHETRIM"],
            "highWatermarkGiB": 20,
            "targetSizeGiB": 16,
            "minimumAgeHours": 3,
            "dryRun": True,
        }
        self.enterContext(
            patch.dict(
                os.environ,
                HOME=str(self.home),
                GOENV="off",
                GOCACHE=str(self.root),
                GOMODCACHE=str(self.home / "go/pkg/mod"),
                GOCACHEPROG="",
            )
        )
        self.enterContext(patch.object(policy, "building", return_value=False))
        self.output = self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.errors = self.enterContext(contextlib.redirect_stderr(io.StringIO()))

    def cache(self, action="trim"):
        return policy.main(self.home, self.settings, "go-cache-policy", [action])

    def disk(self, *args):
        return policy.main(self.home, self.settings, "build-disk", list(args))

    def test_boundaries(self):
        for kind, threshold, below, equal in [
            ("light", 15, "stop", "constrained"),
            ("heavy", 15, "stop", "defer-heavy"),
            ("heavy", 25, "defer-heavy", "constrained"),
            ("heavy", 40, "constrained", "normal"),
        ]:
            with self.subTest(kind=kind, threshold=threshold):
                req = {"expected": 3 * GIB, "reserve": 0, "heavy": kind == "heavy"}
                free = (threshold + 3) * GIB
                self.assertEqual(policy.assess(free - 1, [], req)[0], below)
                self.assertEqual(policy.assess(free, [], req)[0], equal)
        req = {"expected": 3 * GIB, "reserve": 40 * GIB, "heavy": False}
        self.assertEqual(policy.assess(43 * GIB - 1, [], req)[0], "reserved")
        self.assertEqual(policy.assess(43 * GIB, [], req)[0], "normal")

    def test_command(self):
        with patch("os.statvfs") as fs:
            fs.return_value.f_frsize = 4096
            fs.return_value.f_bavail = 45 * GIB // 4096
            opts = ["--kind", "heavy", "--expected-gib", "5"]
            self.assertEqual(self.disk("check", *opts, "--reserve-gib", "40"), 0)
            self.assertEqual(
                self.disk(
                    "run",
                    *opts,
                    "--",
                    "/bin/sh",
                    "-c",
                    'test "$1" = "secret arg" && exit 42',
                    "sh",
                    "secret arg",
                ),
                42,
            )
            self.assertEqual(self.disk("run", *opts, "--", "nonexistent-program-secret"), 127)
            fs.return_value.f_bavail -= 1
            self.assertEqual(
                self.disk("run", *opts, "--reserve-gib", "40", "--", "/bin/sh", "-c", "exit 5"),
                policy.DEFER,
            )
            self.assertNotIn("secret", self.errors.getvalue())
            self.assertFalse((self.state / "cache.log").exists())
            with self.assertRaises(SystemExit):
                self.disk("check", *opts, "--reserve-gib", "-1")
            with self.assertRaises(SystemExit):
                self.disk("run", *opts)

    @contextlib.contextmanager
    def holder(self, free, reserve=0, cancel=None):
        # A separate Python process starts an actual managed job in another cwd.
        source = """
from pathlib import Path
import os, sys
from unittest.mock import patch
sys.path.insert(0,sys.argv[1])
import policy
with patch('os.statvfs') as fs:
    fs.return_value.f_frsize=1
    fs.return_value.f_bavail=int(sys.argv[2])*policy.GIB
    sys.exit(policy.main(Path.home(),{},'build-disk', [
        'run','--kind','heavy','--expected-gib','6','--reserve-gib',sys.argv[3],
        '--','/bin/sh','-c','echo ready; read finish']))
"""
        with subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-c",
                source,
                str(Path(__file__).resolve().parent),
                str(free),
                str(reserve),
            ],
            cwd=self.home,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        ) as proc:
            try:
                self.assertEqual(proc.stdout.readline(), "ready\n")
                yield proc
            finally:
                proc.communicate("done\n", timeout=5)
                self.assertEqual(proc.returncode, 0 if cancel is None else 128 + cancel)

    def test_cancel(self):
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            with self.subTest(sig=sig), self.holder(52, cancel=sig) as proc:
                proc.send_signal(sig)
                self.assertEqual(proc.wait(timeout=5), 128 + sig)
                self.assertFalse(policy.active_jobs(self.state))

    def test_contention(self):
        with patch("os.statvfs") as fs:
            fs.return_value.f_frsize = 1
            fs.return_value.f_bavail = 52 * GIB
            opts = ["check", "--kind", "heavy", "--expected-gib", "6"]
            with self.holder(52):
                self.assertEqual(self.disk(*opts), 0)
                fs.return_value.f_bavail -= 1
                self.assertEqual(self.disk(*opts), policy.DEFER)
                self.assertIn("heavy-busy", self.errors.getvalue())
                self.assertEqual(self.cache(), policy.DEFER)
                self.assertIn("managed-build", self.output.getvalue())
            self.assertEqual(self.disk(*opts), 0)
            with self.holder(37):
                self.assertEqual(self.disk(*opts), policy.DEFER)
            with self.holder(52, reserve=40):
                self.assertEqual(
                    self.disk("check", "--kind", "light", "--expected-gib", "6"), policy.DEFER
                )
                self.assertIn("reserved", self.errors.getvalue())
            with policy.admission(self.state):
                self.assertEqual(self.disk(*opts), policy.DEFER)
                self.assertEqual(self.cache(), policy.DEFER)

    def fixture(self):
        (self.root / "README").write_text(
            "This directory holds cached build artifacts from the Go build system.\n"
        )
        (self.root / "00").mkdir()
        old = self.root / "00" / ("0" * 64 + "-d")
        recent = self.root / "00" / ("0" * 64 + "-a")
        old.write_bytes(b"x" * 8192)
        recent.write_bytes(b"y" * 8192)
        os.utime(old, (time.time() - 14400,) * 2)
        for file in [
            self.root / "trim.txt",
            self.root / "fuzz/00" / old.name,
            self.home / "go/pkg/mod/00" / old.name,
        ]:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b"saved")
        return old, recent

    def test_real_trimmer(self):
        old, recent = self.fixture()
        self.assertEqual(self.cache(), 0)
        self.assertIn("below-trigger", self.output.getvalue())
        size = old.stat().st_blocks * 512 + recent.stat().st_blocks * 512
        self.assertEqual(policy.cache_size(self.home, self.settings)[1], size)
        # Scale the trigger and target down to exercise real eviction on two files.
        self.settings.update(highWatermarkGiB=size / GIB, targetSizeGiB="0.000001")
        self.assertEqual(self.cache(), 0)
        self.assertIn("would-evict=1", self.output.getvalue())
        self.assertTrue(old.exists())
        self.settings["dryRun"] = False
        self.assertEqual(self.cache("status"), 0)
        self.assertTrue(old.exists())
        self.assertEqual(self.cache(), 0)
        self.assertFalse(old.exists())
        self.assertTrue(recent.exists())
        for file in [
            self.root / "trim.txt",
            self.root / "fuzz/00" / old.name,
            self.home / "go/pkg/mod/00" / old.name,
        ]:
            self.assertEqual(file.read_bytes(), b"saved")

    def test_guards(self):
        self.assertEqual(self.cache(), 1)
        old, _ = self.fixture()
        self.settings.update(highWatermarkGiB=0, dryRun=False, targetSizeGiB="0.000001")
        with patch.object(policy, "building", return_value=True):
            self.assertEqual(self.cache(), policy.DEFER)
        with patch.object(policy, "building", side_effect=[False, True]):
            self.assertEqual(self.cache(), policy.DEFER)
        with patch.object(policy, "building", side_effect=OSError):
            self.assertEqual(self.cache(), 1)
        for key in ["GOCACHE", "GOCACHEPROG", "GOMODCACHE"]:
            with patch.dict(os.environ, {key: "off"}):
                self.assertEqual(self.cache(), 1)
        with patch.dict(self.settings, trim="/usr/bin/false"):
            self.assertEqual(self.cache(), 1)
        self.assertTrue(old.exists())
        (self.root / "01").symlink_to(self.root / "fuzz")
        self.assertEqual(self.cache(), 1)
        self.assertTrue(old.exists())
        backup = self.root.rename(self.root.with_name("backup"))
        self.root.symlink_to(backup)
        self.assertEqual(self.cache(), 1)

    def test_trimmer_lock_and_default_flags(self):
        old, _ = self.fixture()
        self.settings["highWatermarkGiB"] = 0
        with policy.admission(self.root) as held:
            self.assertIsNotNone(held)
            self.assertEqual(self.cache(), policy.DEFER)
            self.assertIn("trimmer-busy", self.output.getvalue())
        with patch.object(subprocess, "run", wraps=subprocess.run) as called:
            self.assertEqual(self.cache(), 0)
            self.assertEqual(
                called.call_args.args[0],
                [
                    self.settings["trim"],
                    "-cache",
                    str(self.root),
                    "-max-age",
                    "0",
                    "-max-size",
                    "16G",
                    "-min-age",
                    "3h",
                    "-workers",
                    "2",
                    "-dry-run",
                ],
            )
        self.assertTrue(old.exists())

    def test_wrong_state_and_probe_failure(self):
        self.state.chmod(0o755)
        with self.assertRaises(policy.Unsafe):
            self.disk("check", "--kind", "light", "--expected-gib", "1")
        self.state.chmod(0o700)
        with patch("os.statvfs", side_effect=OSError), patch.object(policy, "run_command") as run:
            with self.assertRaises(OSError):
                self.disk("run", "--kind", "heavy", "--expected-gib", "1", "--", "false")
            run.assert_not_called()
        backup = self.state.rename(self.state.with_name("backup"))
        self.state.symlink_to(backup)
        with self.assertRaises(policy.Unsafe):
            self.cache()

    def test_log(self):
        log = self.state / "cache.log"
        for i in range(680):
            policy.report(self.state, str(i))
        self.assertEqual(len(log.read_text().splitlines()), 672)
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        log.unlink()
        target = self.home / "protected"
        target.write_text("unchanged")
        log.symlink_to(target)
        with self.assertRaises(OSError):
            policy.report(self.state, "skip")
        self.assertEqual(target.read_text(), "unchanged")


if __name__ == "__main__":
    unittest.main()
