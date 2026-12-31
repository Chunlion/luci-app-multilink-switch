"""Characterization contract for the fixed putconfig staging path.

The controller currently publishes mwan3 through a fixed
/etc/config/.campus-dualwan-new pathname.  A pre-existing symlink, hardlink,
FIFO, or directory at that pathname must never be followed or overwritten.
The source-level contract runs in every CI job; the native fixture is optional
because it needs an OpenWrt rootfs and bubblewrap.

This PR intentionally contains tests only.  It must remain red until
putconfig uses the no-follow private artifact helpers before publishing.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "root/usr/libexec/campus-dualwan"
LIBDIR = ROOT / "root/usr/lib/campus-dualwan"
ROOTFS = os.environ.get("OPENWRT_ROOTFS")


def controller_source() -> str:
    return "\n".join(
        [SCRIPT.read_text(encoding="utf-8")]
        + [path.read_text(encoding="utf-8") for path in sorted(LIBDIR.glob("*.sh"))]
    )


def _shell_function(source: str, name: str) -> str:
    """Return one shell function body without matching on its implementation."""
    marker = re.search(
        rf"(?m)^[ \t]*{re.escape(name)}[ \t]*\(\)[ \t]*\{{",
        source,
    )
    if marker is None:
        raise AssertionError(f"missing shell function {name}()")

    depth = 1
    quote: str | None = None
    escaped = False
    index = marker.end()
    while index < len(source):
        char = source[index]
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif quote is not None:
            if char == quote:
                quote = None
        elif char in ("'", '"'):
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[marker.end():index]
        index += 1
    raise AssertionError(f"unterminated shell function {name}()")


class PutconfigContract(unittest.TestCase):
    def test_putconfig_publishes_through_no_follow_helpers(self):
        source = controller_source()
        body = _shell_function(source, "putconfig")
        tokens = shlex.split(body, comments=False, posix=True)

        self.assertIn(
            ".campus-dualwan-new",
            body,
            "the fixed staging pathname must remain explicit",
        )
        self.assertFalse(
            {"cp", "mv", "install"} & set(tokens),
            "putconfig must not directly copy or rename through a hostile path",
        )
        self.assertIn(
            "safe_replace",
            tokens,
            "the published target must use the checked replacement helper",
        )
        self.assertTrue(
            {"private_copy", "private_write"} & set(tokens),
            "the fixed staging file must use private no-follow creation",
        )

    def test_putconfig_validates_stage_before_publish(self):
        source = controller_source()
        body = _shell_function(source, "putconfig")
        tokens = shlex.split(body, comments=False, posix=True)
        helpers = {"private_copy", "private_write", "safe_replace", "safe_remove"}
        private_positions = [
            i for i, token in enumerate(tokens)
            if token in {"private_copy", "private_write", "safe_remove"}
        ]
        publish_positions = [i for i, token in enumerate(tokens) if token == "safe_replace"]
        self.assertTrue(private_positions, "putconfig must delegate stage validation")
        self.assertTrue(publish_positions, "putconfig must delegate safe publication")
        self.assertLess(
            min(private_positions),
            min(publish_positions),
            "stage validation must precede publication",
        )
        self.assertTrue(helpers & set(tokens))


@unittest.skipUnless(
    ROOTFS and shutil.which("bwrap"),
    "set OPENWRT_ROOTFS to enable native putconfig characterization",
)
class NativePutconfig(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.t = Path(self.temp.name)
        self.config = self.t / "config"
        self.outside = self.t / "outside"
        self.config.mkdir()
        self.outside.mkdir()
        self.source = self.t / "source"
        self.source.write_bytes(b"managed-config\n")
        self.target = self.config / "mwan3"
        self.new = self.config / ".campus-dualwan-new"
        self.sentinel = self.outside / "sentinel"
        self.script = self.t / "putconfig.sh"
        source = SCRIPT.read_text(encoding="utf-8")
        prefix = source.split('case "' + '$' + '{1-}" in', 1)[0]
        self.script.write_text(
            prefix + '\nputconfig "$1"\n',
            encoding="utf-8",
        )
        self.script.chmod(0o755)

    def tearDown(self):
        self.temp.cleanup()

    def _remove_stage(self):
        if self.new.is_symlink() or self.new.exists():
            if self.new.is_dir() and not self.new.is_symlink():
                shutil.rmtree(self.new)
            else:
                self.new.unlink()

    def _run(self):
        command = [
            "bwrap", "--unshare-user", "--uid", "0", "--gid", "0",
            "--ro-bind", ROOTFS, "/",
            "--proc", "/proc", "--dev", "/dev",
            "--bind", str(self.t), "/tmp",
            "--bind", str(self.config), "/etc/config",
            "/bin/sh", "/tmp/putconfig.sh", "/tmp/source",
        ]
        try:
            return subprocess.run(
                command,
                capture_output=True,
                timeout=3,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            self.fail(f"putconfig hung on a hostile fixed path: {error}")

    def test_hostile_fixed_stage_fails_without_external_mutation(self):
        cases = ("symlink", "hardlink", "fifo", "directory")
        for case in cases:
            with self.subTest(case=case):
                self._remove_stage()
                old_target = b"existing-target\n"
                sentinel_bytes = b"external-sentinel\n"
                self.target.write_bytes(old_target)
                self.sentinel.write_bytes(sentinel_bytes)

                if case == "symlink":
                    self.new.symlink_to(Path("/tmp/outside/sentinel"))
                elif case == "hardlink":
                    os.link(self.sentinel, self.new)
                elif case == "fifo":
                    os.mkfifo(self.new)
                else:
                    self.new.mkdir()

                result = self._run()
                self.assertNotEqual(
                    result.returncode,
                    0,
                    f"putconfig unexpectedly succeeded for {case}: "
                    f"{result.stdout!r} {result.stderr!r}",
                )
                self.assertEqual(self.sentinel.read_bytes(), sentinel_bytes)
                self.assertEqual(self.target.read_bytes(), old_target)
                self.assertTrue(
                    self.new.is_symlink() or self.new.exists(),
                    f"hostile {case} stage was removed or replaced",
                )


if __name__ == "__main__":
    unittest.main()
