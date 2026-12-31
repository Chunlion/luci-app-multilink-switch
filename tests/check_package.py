#!/usr/bin/env python3
"""Compare a real SDK-built ipk/apk with the checked-out install tree."""
import io
import pathlib
import re
import stat
import subprocess
import sys
import tarfile
import tempfile

PKG = "luci-app-campus-dualwan"
ROOT = pathlib.Path(__file__).resolve().parents[1] / "root"
MAKEFILE = ROOT.parent / "Makefile"
CFG = "etc/config/campus_dualwan"
LIBDIR = ROOT / "usr/lib/campus-dualwan"
MODULES = tuple(f"usr/lib/campus-dualwan/{name}.sh" for name in
                ("common", "quota", "mwan3", "guard", "network", "probe"))


def scan_text(path):
    """Return whether a file should be inspected as text."""
    return "__pycache__" not in path.parts and path.suffix not in {".pyc", ".pyo"}


def package_versions():
    text = MAKEFILE.read_text()
    version = re.search(r"(?m)^PKG_VERSION:=([^\n]+)$", text)
    release = re.search(r"(?m)^PKG_RELEASE:=([^\n]+)$", text)
    assert version and release, "Makefile package version/release is missing"
    version = version.group(1).strip()
    release = release.group(1).strip()
    return {f"{version}-{release}", f"{version}-r{release}"}


def check(files, modes, conffiles, deps):
    expected = {p.relative_to(ROOT).as_posix(): p for p in ROOT.rglob("*") if p.is_file()}
    assert len(expected) >= 6, "incomplete source tree"
    assert "$(CP) ./root/. $(1)/" in MAKEFILE.read_text(), "package install must copy the complete root tree"
    assert tuple(sorted(p.relative_to(ROOT).as_posix() for p in LIBDIR.glob("*.sh"))) == tuple(sorted(MODULES))
    for module in MODULES:
        path = ROOT / module
        assert path.stat().st_mode & 0o777 == 0o644, module
        assert b"\r" not in path.read_bytes(), module
    text_sources = [MAKEFILE, *((ROOT.parent / "scripts").rglob("*"))]
    for path in text_sources:
        if path.is_file() and scan_text(path):
            assert b"\r" not in path.read_bytes(), f"CRLF is not allowed: {path.relative_to(ROOT.parent)}"
    for path, obj in expected.items():
        assert not obj.is_symlink(), path
        if path.startswith(("etc/", "usr/", "www/", "scripts/")) and scan_text(obj):
            assert b"\r" not in obj.read_bytes(), f"CRLF is not allowed: {path}"
        if path.startswith(("etc/init.d/", "usr/libexec/")):
            assert obj.stat().st_mode & 0o111, f"source not executable: {path}"
        assert files[path] == obj.read_bytes(), path
        mode = 0o600 if path == CFG else (0o755 if obj.stat().st_mode & 0o111 else 0o644)
        assert modes[path] == mode, (path, modes[path], mode)
    unexpected = {p for p in files if p not in expected and not p.startswith("lib/apk/packages/")}
    assert not unexpected, unexpected
    assert ("/" + CFG) in conffiles.splitlines(), conffiles
    assert b"option enabled '0'" in files[CFG], "enabled by default"
    for _field, value in re.findall(rb"(?m)^\s*option[ \t]+(username|password)[ \t]+([^\n]+)", files[CFG]):
        assert value.strip() in (b"''", b'""'), "nonempty credential in package"
    # Runtime prerequisites are intentionally not built as SDK target packages.
    required = re.search(r"^  DEPENDS:=(.*)$", (ROOT.parent / "Makefile").read_text(), re.M)[1].split()
    assert {v.removeprefix("+") for v in required} <= deps, deps
    assert "mwan3" not in deps, "installing this UI must not auto-install/start mwan3"
    print(f"{len(expected)} packaged files matched, conffiles, permissions and dependencies OK")


def ipk(p):
    def flat(t):
        result = {}
        for m in t:
            if m.isfile():
                name = m.name.removeprefix("./")
                assert not name.startswith("/") and ".." not in name.split("/")
                assert name not in result, name
                result[name] = (t.extractfile(m).read(), m.mode)
        return result

    with tarfile.open(p) as t:
        outer = flat(t)
    with tarfile.open(fileobj=io.BytesIO(outer["control.tar.gz"][0])) as t:
        ctrl = flat(t)
    with tarfile.open(fileobj=io.BytesIO(outer["data.tar.gz"][0])) as t:
        content = flat(t)
    assert b"default_postinst" in ctrl["postinst"][0]
    assert b"/etc/init.d/rpcd reload" in ctrl["postinst-pkg"][0], "RPC plugin not refreshed"
    prerm = ctrl["prerm-pkg"][0]
    assert b"/etc/init.d/campus-dualwan stop" in prerm, "IPK prerm must restore before deletion"
    assert b"IPKG_INSTROOT" in prerm and b"exit 1" in prerm, "IPK prerm must abort on failed restore"
    data = ctrl["control"][0].decode()
    assert f"Package: {PKG}\n" in data and "Architecture: all\n" in data, data
    version = re.search(r"^Version: (\S+)$", data, re.M)
    assert version and version.group(1) in package_versions(), (
        "unexpected IPK package version",
        version.group(1) if version else None,
        package_versions(),
    )
    deps = set(re.search(r"^Depends: (.+)$", data, re.M)[1].split(", "))
    check({n: x[0] for n, x in content.items()}, {n: x[1] for n, x in content.items()},
          ctrl["conffiles"][0].decode(), deps)


def apk(p, binpath, keys):
    cmd = [binpath, "--keys-dir", str(pathlib.Path(keys).resolve())]
    subprocess.run([*cmd, "verify", p], check=True)
    data = subprocess.check_output([*cmd, "adbdump", p], text=True)
    assert f"  name: {PKG}\n" in data and "  arch: noarch\n" in data, data[:500]
    version = re.search(r"^  version: (\S+)$", data, re.M)
    assert version and version.group(1) in package_versions(), (
        "unexpected APK package version",
        version.group(1) if version else None,
        package_versions(),
    )
    for hook in ("post-install", "post-upgrade"):
        body = re.search(rf"^  {hook}: \|\n((?:    [^\n]*\n)+)", data, re.M)
        assert body and "/etc/init.d/rpcd reload" in body[1], f"{hook}: RPC plugin not refreshed"
    pre = re.search(r"^  pre-deinstall: \|\n((?:    [^\n]*\n)+)", data, re.M)
    assert pre and "/etc/init.d/campus-dualwan stop" in pre[1], "APK pre-deinstall must restore before deletion"
    assert "IPKG_INSTROOT" in pre[1] and "exit 1" in pre[1], "APK pre-deinstall must abort on failed restore"
    deps = set(re.findall(r"^    - (\S+)$", data.split("  depends:", 1)[1].split("  provides:", 1)[0], re.M))
    with tempfile.TemporaryDirectory() as d:
        subprocess.run([*cmd, "extract", "--no-chown", "--destination", d, p], check=True)
        dst = pathlib.Path(d)
        content = {a.relative_to(dst).as_posix(): a for a in dst.rglob("*") if a.is_file()}
        check({n: a.read_bytes() for n, a in content.items()},
              {n: stat.S_IMODE(a.stat().st_mode) for n, a in content.items()},
              content[f"lib/apk/packages/{PKG}.conffiles"].read_text(), deps)


if __name__ == "__main__":
    pkg = pathlib.Path(sys.argv[1]).resolve()
    if pkg.suffix == ".ipk":
        ipk(pkg)
    elif pkg.suffix == ".apk":
        apk(pkg, sys.argv[2], sys.argv[3])
    else:
        sys.exit("expected .apk or .ipk")
