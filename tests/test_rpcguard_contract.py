"""Always-on source contracts for RPCGUARD no-follow locking.

RPCGUARD is shared by rpcd and the controller.  It is a lock artifact, not an
ordinary append-only log: following a symlink, hardlink, FIFO, or directory can
leak a lock operation outside the private lock path or hang a request.  These
contracts reject raw redirections/fs.open calls unless a shared helper proves a
regular, single-link, non-directory path first.

The optional native fixture is enabled only by an external OpenWrt harness via
CDW_RPCGUARD_FIXTURE.  It exercises symlink, hardlink, FIFO, and directory
collisions and requires the request to fail while an external sentinel remains
byte-identical.  No fixture is assumed on the ordinary CI runner.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
RPCD = ROOT / "root/usr/libexec/rpcd/campus-dualwan"
CONTROLLER = ROOT / "root/usr/libexec/campus-dualwan"
LIBDIR = ROOT / "root/usr/lib/campus-dualwan"


def controller_source() -> str:
    return "\n".join(
        [CONTROLLER.read_text(encoding="utf-8")]
        + [path.read_text(encoding="utf-8") for path in sorted(LIBDIR.glob("*.sh"))]
    )


def _shell_function(source: str, name: str) -> str:
    """Return a shell function body, including subshell-style definitions."""
    marker = re.search(
        rf"(?m)^[ \t]*{re.escape(name)}[ \t]*\(\)[ \t]*(?P<open>[\{{\(])",
        source,
    )
    if marker is None:
        raise AssertionError(f"missing shell function {name}()")

    opening = marker.group("open")
    closing = "}" if opening == "{" else ")"
    depth = 1
    quote: str | None = None
    escaped = False
    index = marker.end()
    next_function = re.search(
        r"(?m)^[A-Za-z_][A-Za-z0-9_]*\(\)[ \t]*(?:\{|\()",
        source[index:],
    )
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
        elif char == opening:
            depth += 1
        elif char == closing:
            depth -= 1
            if depth == 0:
                return source[marker.end():index]
        index += 1
    # Library files are concatenated for source contracts. If a body contains
    # shell/awk brace syntax the lightweight balancer can miss its closing
    # brace, so fall back to the next top-level function boundary.
    next_match = re.search(
        r"(?m)^[ \t]*[A-Za-z_][A-Za-z0-9_]*[ \t]*\(\)[ \t]*(?:\{|\()",
        source[marker.end():],
    )
    if next_match:
        return source[marker.end():marker.end() + next_match.start()]
    if next_function:
        return source[marker.end():marker.end() + next_function.start()]
    return source[marker.end():]


def _shell_function_names(source: str) -> list[str]:
    return [
        match.group(1)
        for match in re.finditer(
            r"(?m)^[ \t]*([A-Za-z_][A-Za-z0-9_]*)[ \t]*\(\)[ \t]*(?:\{|\()",
            source,
        )
    ]


def _ucode_functions(source: str) -> dict[str, str]:
    """Collect ucode function bodies with balanced braces."""
    matches = list(re.finditer(r"(?m)^function ([A-Za-z_][A-Za-z0-9_]*)\s*\(", source))
    out: dict[str, str] = {}
    for number, match in enumerate(matches):
        start = source.find("{", match.end())
        if start < 0:
            continue
        end_limit = matches[number + 1].start() if number + 1 < len(matches) else len(source)
        depth = 1
        quote: str | None = None
        escaped = False
        index = start + 1
        while index < end_limit:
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
                    out[match.group(1)] = source[start + 1:index]
                    break
            index += 1
    return out


def _verified_ucode_helpers(source: str) -> set[str]:
    """Find helpers that lstat, reject non-files, and enforce one link."""
    functions = _ucode_functions(source)
    feature_cache: dict[str, set[str]] = {}

    def features(name: str, stack: set[str] | None = None) -> set[str]:
        if name in feature_cache:
            return feature_cache[name]
        stack = set() if stack is None else stack
        if name in stack:
            return set()
        stack.add(name)
        body = functions[name]
        found: set[str] = set()
        if "fs.lstat" in body:
            found.add("lstat")
        if re.search(r"\btype\s*(?:==|!=|=)\s*['\"](?:file|dir)['\"]", body):
            found.add("type")
        if re.search(r"\b(?:nlink|links)\b", body):
            found.add("nlink")
        if re.search(r"return\s+(?:false|null)|\bdie\s*\(", body):
            found.add("fail")
        for callee in functions:
            if callee != name and re.search(rf"\b{re.escape(callee)}\s*\(", body):
                found |= features(callee, stack)
        feature_cache[name] = found
        return found

    return {
        name
        for name in functions
        if {"lstat", "type", "nlink", "fail"} <= features(name)
    }


def _verified_shell_helpers(source: str) -> set[str]:
    """Find shell helpers that prove regular, non-symlink, single-link files."""
    helpers: set[str] = set()
    for name in _shell_function_names(source):
        try:
            body = _shell_function(source, name)
        except AssertionError:
            continue
        if (
            "regular_artifact" in body
            or (
                re.search(r"stat\s+-c", body)
                and re.search(r"-L|lstat", body)
                and re.search(r"\b(?:links|nlink)\b", body)
            )
        ):
            helpers.add(name)
    return helpers


def _rpcguard_helpers(source: str, proof_helpers: set[str]) -> set[str]:
    """Find helpers that own RPCGUARD and delegate its artifact proof."""
    helpers: set[str] = set()
    for name in _shell_function_names(source):
        try:
            body = _shell_function(source, name)
        except AssertionError:
            continue
        if "RPCGUARD" not in body:
            continue
        if (
            any(re.search(rf"(?:^|\s){re.escape(helper)}(?:\s|$)", body) for helper in proof_helpers)
            or re.search(r"regular_artifact|stat\s+-c|lstat", body)
        ):
            helpers.add(name)
    return helpers


class RpcdRpcGuardContract(unittest.TestCase):
    def test_guard_open_has_no_follow_single_link_preflight(self):
        source = RPCD.read_text(encoding="utf-8")
        functions = _ucode_functions(source)
        proof_helpers = _verified_ucode_helpers(source)
        open_helpers = {
            name
            for name, body in functions.items()
            if re.search(r"fs\.open\s*\(\s*GUARD\b", body)
        }

        self.assertTrue(
            proof_helpers,
            "rpcd needs a shared lstat/type/nlink guard-artifact helper",
        )
        self.assertTrue(open_helpers, "rpcd must centralize GUARD opening")
        for name in ("get", "apply"):
            body = functions.get(name, "")
            self.assertTrue(body, f"missing rpcd {name}()")
            delegated = any(
                re.search(rf"\b{re.escape(helper)}\s*\(", body)
                for helper in open_helpers
            )
            self.assertTrue(
                delegated,
                f"{name}() must delegate GUARD opening to the shared helper",
            )

        for name in open_helpers:
            body = functions[name]
            offsets = [m.start() for m in re.finditer(r"fs\.open\s*\(\s*GUARD\b", body)]
            for offset in offsets:
                before = body[:offset]
                delegated = any(
                    re.search(rf"\b{re.escape(helper)}\s*\(", before)
                    for helper in proof_helpers
                    if helper != name
                )
                direct = re.search(
                    r"fs\.lstat\s*\(\s*GUARD\b",
                    before,
                )
                self.assertTrue(
                    direct or delegated,
                    f"{name}() opens GUARD without a no-follow preflight",
                )


    def test_guard_open_rejects_non_regular_and_multi_link_paths(self):
        source = RPCD.read_text(encoding="utf-8")
        proof_helpers = _verified_ucode_helpers(source)
        self.assertTrue(
            proof_helpers,
            "GUARD proof must reject non-files and nlink != 1 before fs.open",
        )
        # The helper may delegate lstat, type, and link-count checks to
        # separate primitives. Keep the contract semantic rather than binding
        # it to one helper name or one ordering.
        self.assertRegex(source, r"\btype\s*(?:==|!=|=)\s*['\"](?:file|dir)['\"]")
        self.assertRegex(source, r"\b(?:nlink|links)\b")



class ControllerRpcGuardContract(unittest.TestCase):
    def test_controller_has_no_raw_rpcguard_append(self):
        source = controller_source()
        self.assertIn("RPCGUARD", source, "RPCGUARD path disappeared from controller")
        proof_helpers = _verified_shell_helpers(source)
        rpcguard_helpers = _rpcguard_helpers(source, proof_helpers)
        raw_helpers = []
        for name in _shell_function_names(source):
            body = _shell_function(source, name)
            if "RPCGUARD" in body and ">>" in body:
                raw_helpers.append(name)

        self.assertTrue(
            rpcguard_helpers,
            "RPCGUARD must have a shared no-follow helper",
        )
        self.assertTrue(
            raw_helpers,
            "the shared helper must own the only RPCGUARD descriptor open",
        )
        self.assertTrue(
            set(raw_helpers) <= rpcguard_helpers,
            "raw RPCGUARD descriptor opens must stay inside the checked helper",
        )


    def test_controller_delegates_every_rpcguard_lock_site(self):
        source = controller_source()
        proof_helpers = _verified_shell_helpers(source)
        rpcguard_helpers = _rpcguard_helpers(source, proof_helpers)
        self.assertTrue(
            rpcguard_helpers,
            "controller needs one shared helper that owns RPCGUARD and proves its artifact",
        )
        lock_sites = (
            "guarded_login",
            "rpc_idle",
            "publish_health",
            "tick",
            "queue_login",
            "reconcile",
        )
        for name in lock_sites:
            body = _shell_function(source, name)
            delegated = any(
                re.search(rf"(?:^|\s){re.escape(helper)}(?:\s|$)", body)
                for helper in rpcguard_helpers
            )
            self.assertTrue(
                delegated,
                f"{name}() must delegate its RPCGUARD lock to the shared helper",
            )


@unittest.skipUnless(
    os.environ.get("CDW_RPCGUARD_FIXTURE"),
    "set CDW_RPCGUARD_FIXTURE to enable the optional hostile-path harness",
)
class NativeRpcGuardFixture(unittest.TestCase):
    """Run an external fixture with the protocol: <kind> <sandbox>."""

    def test_hostile_lock_artifacts_fail_without_external_mutation(self):
        fixture = os.environ["CDW_RPCGUARD_FIXTURE"]
        for kind in ("symlink", "hardlink", "fifo", "directory"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as temp:
                sandbox = Path(temp)
                sentinel = sandbox / "sentinel"
                sentinel_bytes = b"external-rpcguard-sentinel\n"
                sentinel.write_bytes(sentinel_bytes)
                result = subprocess.run(
                    [fixture, kind, str(sandbox)],
                    capture_output=True,
                    timeout=5,
                    check=False,
                )
                self.assertNotEqual(
                    result.returncode,
                    0,
                    f"hostile {kind} RPCGUARD request unexpectedly succeeded",
                )
                self.assertEqual(
                    sentinel.read_bytes(),
                    sentinel_bytes,
                    f"hostile {kind} RPCGUARD changed external sentinel",
                )


if __name__ == "__main__":
    unittest.main()
