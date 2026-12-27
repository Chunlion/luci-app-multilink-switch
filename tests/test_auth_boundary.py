"""Deterministic auth boundary coverage for hostile HTTP and hotplug races.

These tests exercise the existing fail-closed contract without changing the
authentication implementation or its request policy.
"""
import http.server
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.parse

from test_auth import FORM, HELPER, MOCK, PASSWORD, USER


class CookieRedirectHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.paths.append(self.path)
        host = self.headers.get("Host")
        if host == "1.1.1.1":
            self.send_response(302)
            self.send_header("Location", "http://172.18.3.3/")
            self.end_headers()
            return
        if host != "172.18.3.3":
            self.send_error(400)
            return
        if self.path == "/":
            self.send_response(302)
            self.send_header("Location", "http://172.18.3.3/a30.htm")
            self.send_header("Set-Cookie", "fixture=first; Path=/")
            self.send_header("Set-Cookie", "chain=second; Path=/")
            self.end_headers()
            return
        if self.path == "/a30.htm":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=UTF-8")
            self.send_header("Set-Cookie", "page=third; Path=/")
            self.end_headers()
            self.wfile.write(FORM.encode())
            return
        self.send_error(404)

    def do_POST(self):
        self.server.paths.append(self.path)
        self.server.post_cookie = self.headers.get("Cookie")
        self.server.post_body = self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(302)
        self.send_header("Location", "http://unauthorized.invalid/")
        self.end_headers()


class AuthBoundaryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)
        mock = self.d / "mock.py"
        mock.write_text(MOCK)
        mock.chmod(0o755)
        for name in ("uci", "ubus", "jsonfilter", "ip", "mwan3", "curl", "ls", "sleep"):
            (self.d / name).symlink_to(mock)

    def run_auth(self, mode="login", iface="campus", **kwargs):
        config = dict(
            campus_iface="campus",
            f50_iface="mobile",
            portal_ip="172.18.3.3",
            username=USER,
            password=PASSWORD,
            auto_login="0",
            enabled="1",
            form=FORM,
        )
        config.update(kwargs)
        (self.d / "s.json").write_text(json.dumps(config))
        proc = subprocess.run(
            ["sh", str(HELPER), mode, iface],
            env={
                **os.environ,
                "CDW_TEST": str(self.d),
                "PATH": str(self.d) + os.pathsep + os.environ["PATH"],
            },
            capture_output=True,
            timeout=12,
        )
        self.assertNotIn(PASSWORD.encode(), proc.stdout + proc.stderr)
        self.assertNotIn(USER.encode(), proc.stdout + proc.stderr)
        return proc.returncode

    def got(self, name):
        path = self.d / name
        return path.read_text().splitlines() if path.exists() else []

    def patch_mock(self, old, new):
        path = self.d / "mock.py"
        source = path.read_text()
        self.assertIn(old, source)
        path.write_text(source.replace(old, new, 1))

    def test_post_204_is_accepted_then_verified(self):
        # A successful no-content POST is only success after the independent
        # external-TLS check (the fixture marks the POST as delivered).
        self.assertEqual(self.run_auth(post_code=204), 0)
        self.assertEqual(len(self.got("posts")), 1)

    def test_post_5xx_is_unverified_and_never_retried(self):
        self.assertEqual(self.run_auth(post_code=503), 14)
        self.assertEqual(len(self.got("posts")), 1)
        self.assertEqual(len(self.got("requests")), 3)

    def test_duplicate_location_header_fails_closed(self):
        self.assertEqual(
            self.run_auth(
                redir="http://172.18.3.3/0.htm\r\n"
                "Location: http://172.18.3.3/a30.htm"
            ),
            11,
        )
        self.assertFalse(self.got("posts"))

    def test_oversize_location_header_fails_closed(self):
        oversized = "http://172.18.3.3/" + ("A" * 65536)
        self.assertEqual(self.run_auth(redir=oversized), 11)
        self.assertFalse(self.got("posts"))

    def test_l3_device_hotplug_race_fails_closed_before_post(self):
        # The first bind observes eth1.  The second bind, immediately before
        # credential construction, observes usb0 and must abort instead of
        # sending credentials over the stale device.
        old = '''    dev={"campus":S.get("dev","wan"),"mobile":S.get("mobile_dev","eth1"),"lan":S.get("lan_dev","br-lan")}.get(name,"?")
'''
        new = '''    dev={"campus":S.get("dev","wan"),"mobile":S.get("mobile_dev","eth1"),"lan":S.get("lan_dev","br-lan")}.get(name,"?")
    if name=="campus" and S.get("race_device"):
        counter=D/"campus-status-count"
        count=int(counter.read_text()) if counter.exists() else 0
        counter.write_text(str(count+1))
        if count >= 1: dev=S["race_device"]
'''
        self.patch_mock(old, new)
        self.assertEqual(
            self.run_auth(dev="eth1", mobile_dev="wwan0", race_device="usb0"),
            14,
        )
        self.assertFalse(self.got("posts"))

    def test_credentials_never_appear_in_curl_argv_or_fixture_log(self):
        old = '    assert S["password"] not in str(args) and S["username"] not in str(args)\n'
        new = (
            '    with open(D/"argv.log","a") as f:f.write(repr(args)+"\\n")\n'
            '    assert S["password"] not in str(args) and S["username"] not in str(args)\n'
        )
        self.patch_mock(old, new)
        self.assertEqual(self.run_auth(post_code=500), 14)
        logged = "\n".join(self.got("argv.log"))
        self.assertNotIn(USER, logged)
        self.assertNotIn(PASSWORD, logged)

    def test_cookie_jar_survives_manual_same_origin_redirect_without_following_post(self):
        with http.server.HTTPServer(("127.0.0.1", 0), CookieRedirectHandler) as server:
            server.paths = []
            server.post_cookie = None
            server.post_body = None
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                self.assertEqual(
                    self.run_auth(
                        real_port=server.server_port,
                        curl_path=shutil.which("curl"),
                    ),
                    0,
                )
                self.assertEqual(server.paths[:3], ["/cdn-cgi/trace", "/", "/a30.htm"])
                self.assertEqual(server.paths[-1], "/a30.htm")
                self.assertNotIn("unauthorized.invalid", server.paths)
                self.assertIn("fixture=first", server.post_cookie or "")
                self.assertIn("chain=second", server.post_cookie or "")
                self.assertIn("page=third", server.post_cookie or "")
                self.assertEqual(
                    urllib.parse.parse_qs(server.post_body.decode()),
                    {"DDDDD": [USER], "upass": [PASSWORD], "0MKKey": ["宣州Login"]},
                )
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
