#!/usr/bin/env python3
"""Run repository unittest suites and emit an honest CI summary.

The default unittest output is useful for failures but does not make the
pass/skip split easy to audit.  Keep discovery and execution in one place so
the summary always reflects the tests present in this checkout.
"""
from __future__ import annotations

import json
import sys
import unittest
from collections import Counter

PATTERNS = ("test_*.py", "review_*.py")

CAPABILITY_MARKERS = {
    "browser": ("browser", "playwright", "chromium"),
    "network_namespace": ("network namespaces", "netns"),
    "openwrt_rootfs": ("openwrt_rootfs", "rootfs"),
    "ubus": ("ubus", "af_unix"),
}


def capability_for(reason: str) -> str | None:
    lowered = reason.lower()
    for name, markers in CAPABILITY_MARKERS.items():
        if any(marker in lowered for marker in markers):
            return name
    return None


def run_pattern(pattern: str) -> unittest.TestResult:
    suite = unittest.defaultTestLoader.discover("tests", pattern=pattern)
    return unittest.TextTestRunner(verbosity=1).run(suite)


def count(result: unittest.TestResult) -> dict[str, int]:
    skipped = len(getattr(result, "skipped", ()))
    failures = len(result.failures)
    errors = len(result.errors)
    expected_failures = len(getattr(result, "expectedFailures", ()))
    unexpected_successes = len(getattr(result, "unexpectedSuccesses", ()))
    passed = (
        result.testsRun
        - skipped
        - failures
        - errors
        - expected_failures
        - unexpected_successes
    )
    return {
        "run": result.testsRun,
        "passed": max(passed, 0),
        "skipped": skipped,
        "failures": failures,
        "errors": errors,
        "expected_failures": expected_failures,
        "unexpected_successes": unexpected_successes,
    }


def main() -> int:
    totals = Counter()
    results: list[tuple[str, unittest.TestResult]] = []
    for pattern in PATTERNS:
        result = run_pattern(pattern)
        results.append((pattern, result))
        values = count(result)
        totals.update(values)
        print(
            "UNIT_TEST_SUITE "
            + " ".join(f"{name}={value}" for name, value in values.items())
            + f" pattern={pattern}"
        )

    optional_skips = Counter()
    for pattern, result in results:
        for test, reason in getattr(result, "skipped", ()):
            print(
                "UNIT_TEST_SKIP "
                + json.dumps(
                    {"pattern": pattern, "test": str(test), "reason": reason},
                    ensure_ascii=False,
                    sort_keys=True,
                )
            )
            capability = capability_for(reason)
            if capability:
                optional_skips[capability] += 1

    print(
        "UNIT_TEST_SUMMARY "
        + " ".join(f"{name}={totals[name]}" for name in (
            "run",
            "passed",
            "skipped",
            "failures",
            "errors",
            "expected_failures",
            "unexpected_successes",
        ))
    )
    if optional_skips:
        for name, skipped in sorted(optional_skips.items()):
            print(
                "UNIT_TEST_OPTIONAL_CAPABILITY "
                f"name={name} status=skipped tests={skipped}"
            )
    else:
        print("UNIT_TEST_OPTIONAL_CAPABILITIES status=none_skipped")

    return int(
        any(
            getattr(result, "failures", ())
            or getattr(result, "errors", ())
            or getattr(result, "unexpectedSuccesses", ())
            for _, result in results
        )
    )


if __name__ == "__main__":
    sys.exit(main())
