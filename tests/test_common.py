"""Common helper regression coverage."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
COMMON = ROOT / 'root/usr/lib/campus-dualwan/common.sh'


class LeaseIpv4Fallback(unittest.TestCase):
    def run_static_host(self, lines):
        with tempfile.TemporaryDirectory() as temp:
            t = Path(temp)
            lease = t / 'dhcp.leases'
            lease.write_text('')
            common = t / 'common.sh'
            common.write_text(COMMON.read_text().replace('/tmp/dhcp.leases', str(lease)))
            bindir = t / 'bin'
            bindir.mkdir()
            fixture = t / 'uci-fixture'
            fixture.write_text('\n'.join(lines) + '\n')
            uci = bindir / 'uci'
            uci.write_text('#!/bin/sh\n[ "$1" = -q ] && shift\n[ "$1" = show ] && { cat "$UCI_FIXTURE"; exit 0; }\nexit 1\n')
            uci.chmod(0o755)
            wrapper = t / 'lookup.sh'
            wrapper.write_text(f'#!/bin/sh\n. "{common}"\nlease_ipv4_for_mac aa:bb:cc:dd:ee:ff\n')
            wrapper.chmod(0o755)
            env = dict(os.environ, PATH=f'{bindir}:{os.environ["PATH"]}', UCI_FIXTURE=str(fixture))
            result = subprocess.run([str(wrapper)], env=env, text=True, capture_output=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), '192.168.6.142')

    def test_static_mac_before_ip(self):
        self.run_static_host([
            "dhcp.host.mac='AA:BB:CC:DD:EE:FF'",
            "dhcp.host.ip='192.168.6.142'",
        ])

    def test_static_ip_before_mac(self):
        self.run_static_host([
            "dhcp.host.ip='192.168.6.142'",
            "dhcp.host.mac='AA:BB:CC:DD:EE:FF'",
        ])


if __name__ == '__main__':
    unittest.main()
