#!/usr/bin/env python3
"""Validate deterministic BUILDINFO metadata against a built package.

This check is intentionally stdlib-only and does not inspect or modify package
signatures.  It verifies the source identity/time, package version/release from
the repository Makefile, the artifact filename, and its content hash.
"""
from __future__ import annotations

import argparse
import hashlib
import pathlib
import re
import subprocess
import sys
from typing import Mapping


REQUIRED = (
    "format",
    "source_commit",
    "package_name",
    "package_version",
    "package_release",
    "package_file",
    "package_sha256",
    "clean",
    "source_date_epoch",
)


def parse_key_values(path: pathlib.Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise AssertionError(f"{path}: line {number} is not key=value")
        key, value = line.split("=", 1)
        key = key.strip()
        if not re.fullmatch(r"[A-Za-z0-9_]+", key):
            raise AssertionError(f"{path}: invalid key on line {number}: {key!r}")
        if key in values:
            raise AssertionError(f"{path}: duplicate key: {key}")
        values[key] = value
    return values


def makefile_values(path: pathlib.Path) -> Mapping[str, str]:
    text = path.read_text(encoding="utf-8")
    result: dict[str, str] = {}
    for key in ("PKG_NAME", "PKG_VERSION", "PKG_RELEASE"):
        match = re.search(rf"(?m)^{key}:=([^\\r\\n]+)$", text)
        if not match or not match.group(1).strip():
            raise AssertionError(f"{path}: missing {key}")
        result[key] = match.group(1).strip()
    return result


def git_output(repo: pathlib.Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(repo), *args], text=True, stderr=subprocess.STDOUT
    ).strip()


def sha256(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def package_filename_has_version(name: str, version: str, release: str) -> bool:
    # OpenWrt ipk uses VERSION-RELEASE; APK commonly renders the release as
    # VERSION-rRELEASE.  Keep this check strict to catch stale/misnamed output
    # while accepting both packaging conventions.
    return any(
        marker in name
        for marker in (
            f"{version}-{release}",
            f"{version}-r{release}",
        )
    )


def validate(
    buildinfo: pathlib.Path,
    package: pathlib.Path | None,
    makefile: pathlib.Path,
    source_commit: str | None,
    source_date_epoch: str | None,
) -> None:
    info = parse_key_values(buildinfo)
    missing = [key for key in REQUIRED if key not in info]
    assert not missing, f"{buildinfo}: missing keys: {', '.join(missing)}"
    assert info["format"] == "1", f"unsupported BUILDINFO format: {info['format']!r}"

    expected = makefile_values(makefile)
    assert info["package_name"] == expected["PKG_NAME"], (
        info["package_name"],
        expected["PKG_NAME"],
    )
    assert info["package_version"] == expected["PKG_VERSION"], (
        info["package_version"],
        expected["PKG_VERSION"],
    )
    assert info["package_release"] == expected["PKG_RELEASE"], (
        info["package_release"],
        expected["PKG_RELEASE"],
    )
    assert info["clean"] == "true", "BUILDINFO must only describe a clean source tree"

    commit = source_commit or git_output(makefile.parent, "rev-parse", "HEAD")
    assert re.fullmatch(r"[0-9a-f]{40}", commit), f"invalid expected commit: {commit!r}"
    assert info["source_commit"] == commit, (
        "source_commit",
        info["source_commit"],
        commit,
    )

    epoch = source_date_epoch or git_output(
        makefile.parent, "show", "-s", "--format=%ct", commit
    )
    assert re.fullmatch(r"[0-9]+", epoch), f"invalid expected source epoch: {epoch!r}"
    assert info["source_date_epoch"] == epoch, (
        "source_date_epoch",
        info["source_date_epoch"],
        epoch,
    )
    assert int(info["source_date_epoch"]) >= 0

    filename = info["package_file"]
    assert filename and pathlib.PurePath(filename).name == filename, (
        "package_file must be a basename",
        filename,
    )
    package_path = (package or buildinfo.parent / filename).resolve()
    assert package_path.is_file(), f"package artifact does not exist: {package_path}"
    assert package_path.name == filename, (package_path.name, filename)
    assert package_path.suffix in {".ipk", ".apk"}, package_path
    assert info["package_name"] in filename, (info["package_name"], filename)
    assert package_filename_has_version(
        filename, info["package_version"], info["package_release"]
    ), (filename, info["package_version"], info["package_release"])

    expected_hash = info["package_sha256"]
    assert re.fullmatch(r"[0-9a-f]{64}", expected_hash), (
        "invalid package_sha256",
        expected_hash,
    )
    actual_hash = sha256(package_path)
    assert actual_hash == expected_hash, ("package_sha256", actual_hash, expected_hash)
    print(
        "BUILDINFO OK: "
        f"{info['package_name']} {info['package_version']}-{info['package_release']} "
        f"commit={info['source_commit'][:12]} epoch={info['source_date_epoch']} "
        f"artifact={filename} sha256={actual_hash}"
    )


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("buildinfo", type=pathlib.Path)
    parser.add_argument("--package", type=pathlib.Path)
    parser.add_argument("--makefile", type=pathlib.Path, required=True)
    parser.add_argument("--source-commit")
    parser.add_argument("--source-date-epoch")
    args = parser.parse_args(argv)
    try:
        validate(
            args.buildinfo.resolve(),
            args.package,
            args.makefile.resolve(),
            args.source_commit,
            args.source_date_epoch,
        )
    except (AssertionError, OSError, subprocess.CalledProcessError) as exc:
        print(f"BUILDINFO CHECK FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
