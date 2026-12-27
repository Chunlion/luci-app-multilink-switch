"""Public CLI crash recovery in isolated fixtures; no host services are touched.

Run: python3 -m unittest discover -s tests -p 'review_*.py'
"""
import os
import signal
import subprocess
import time
import unittest

import test_core


class InterruptedApply(unittest.TestCase):
    def setUp(self):
        self.fixture = c = test_core.Core()
        self.addCleanup(c.doCleanups)
        c.setUp()
        # A barrier inside the stubbed *service*, after controller config swap
        # and before its final verification. Kill only the isolated test group.
        p = c.bin / 'mwaninit'
        p.unlink()
        p.write_text("""#!/bin/sh
case "$1" in
  running) [ -f "$T/running" ];;
  stop) rm -f "$T/running";;
  start)
    if [ -f "$T/interrupt" ]; then : > "$T/barrier"; sleep 20; fi
    touch "$T/running";;
esac
""")
        p.chmod(0o755)
        self.original = c.stock.read_bytes()

    def interrupt(self, verb):
        c = self.fixture
        (c.t / 'interrupt').touch()
        child = subprocess.Popen([c.scr, verb], env=c.env, start_new_session=True,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            end = time.monotonic() + 8
            while not (c.t / 'barrier').is_file():
                self.assertIsNone(child.poll(), "service start barrier was not reached")
                self.assertLess(time.monotonic(), end, "service start barrier timed out")
                time.sleep(0.01)
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
            child.wait()
            (c.t / 'interrupt').unlink()

    def test_interrupted_first_apply_resumes_without_overwriting_unknown_config(self):
        c = self.fixture
        self.interrupt('apply')
        self.assertNotEqual(c.stock.read_bytes(), self.original)
        c.cli('apply')
        c.cli('stop')
        self.assertEqual(self.original, c.stock.read_bytes())

    def test_interrupted_apply_does_not_claim_unrecognised_edit(self):
        c = self.fixture
        self.interrupt('apply')
        external = b"# configuration changed by the owner\n"
        c.stock.write_bytes(external)
        c.cli('stop', False)
        c.cli('apply', False)
        self.assertEqual(c.stock.read_bytes(), external)
        self.assertEqual((c.t / 'state/original').read_bytes(), self.original)

    def test_interrupted_restore_resumes_without_guessing(self):
        c = self.fixture
        # Ensure restoration starts the original service, so both sides of the
        # restoration transaction can be observed through the public CLI.
        (c.t / 'running').touch()
        c.cli('apply')
        self.interrupt('stop')
        self.assertEqual(c.stock.read_bytes(), self.original)
        c.cli('stop')
        self.assertTrue((c.t / 'running').is_file())
        self.assertFalse((c.t / 'state').exists())


if __name__ == '__main__':
    unittest.main()
