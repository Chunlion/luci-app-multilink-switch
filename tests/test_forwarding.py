"""Optional kernel test of the actual nft guard. Never modifies host networking.

CDW_NETNS_TESTS=1 OPENWRT_ROOTFS=/path/to/x86-64/rootfs \
    python3 -m unittest discover -s tests -p test_forwarding.py

The controller uses the usual netifd, UCI, iptables and service fixtures.
The kernel routes, forwarding, nftables and TCP clients/servers are real.
"""
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time
import unittest

import test_core

PEER = """
import socket
s = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
s.bind(('::', 8080))
s.listen()
print('ready', flush=True)
while True:
    c, _ = s.accept()
    with c:
        c.sendall(b'ok')
"""
CLIENT = """
import socket, sys
try:
    with socket.create_connection((sys.argv[1], 8080), timeout=0.6) as s:
        assert s.recv(2) == b'ok'
except TimeoutError:
    sys.exit(42)
"""


def run(*args):
    subprocess.run(args, check=True, timeout=5)


def peer(case):
    proc = subprocess.Popen(['unshare', '-n', sys.executable, '-c', PEER],
                            stdout=subprocess.PIPE, text=True)
    case.addCleanup(proc.stdout.close)
    case.addCleanup(proc.wait, timeout=3)
    case.addCleanup(proc.terminate)
    case.assertEqual(proc.stdout.readline().strip(), 'ready')
    return ['nsenter', '-t', str(proc.pid), '-n']


def connect(ns, dev, network, subnet, metric=None):
    run('ip', 'link', 'add', dev, 'type', 'veth', 'peer', 'name', 'peer')
    run('ip', 'link', 'set', 'peer', 'netns', ns[2])
    run('ip', 'link', 'set', dev, 'up')
    run(*ns, 'ip', 'link', 'set', 'peer', 'up')
    for family, prefix, mask in [('-4', network, '/24'), ('-6', '2001:db8:'+subnet+'::', '/64')]:
        flags = ['nodad'] if family == '-6' else []
        run('ip', family, 'addr', 'add', prefix+'2'+mask, 'dev', dev, *flags)
        run(*ns, 'ip', family, 'addr', 'add', prefix+'1'+mask, 'dev', 'peer', *flags)
        run(*ns, 'ip', family, 'route', 'add', 'default', 'via', prefix+'2')
        if metric:
            run('ip', family, 'route', 'add', 'default', 'via', prefix+'1', 'metric', metric)


def exercise(parent_ns):
    # Even manual invocation of this helper requires a fresh, empty network.
    os.unshare(os.CLONE_NEWNET)
    if os.readlink('/proc/self/ns/net') == parent_ns:
        raise RuntimeError('missing isolated network')
    if subprocess.check_output(['ip', '-o', 'link']).count(b'\n') != 1:
        raise RuntimeError('expected only loopback')
    root = Path(os.environ.pop('OPENWRT_ROOTFS')).resolve()
    c = test_core.Core()
    try:
        c.setUp()
        # Real ip and the firmware's own nft userspace. Keep other stubs.
        (c.bin/'ip').unlink()
        nft = c.bin/'nft'
        nft.unlink()
        argv = [root/'lib/ld-musl-x86_64.so.1', '--library-path',
                f'{root}/lib:{root}/usr/lib', root/'usr/sbin/nft']
        nft.write_text('#!/bin/sh\nexec '+shlex.join(list(map(str, argv)))+' "$@"\n')
        nft.chmod(0o755)
        run(nft, 'add', 'table', 'inet', 'fw4')
        init = c.bin/'mwaninit'
        init.unlink()
        init.write_text("""#!/bin/sh
set -e
case "$1" in
 running) test -f "$T/running";;
 start)
   for f in -4 -6; do ip "$f" rule add pref 2030 fwmark 0x1e00/0x1f00 unreachable; done
   touch "$T/running";;
 stop)
   for f in -4 -6; do ip "$f" rule del pref 2030; done
   rm -f "$T/running";;
esac
""")
        init.chmod(0o755)
        Path('/proc/sys/net/ipv4/ip_forward').write_text('1')
        Path('/proc/sys/net/ipv6/conf/all/forwarding').write_text('1')
        client, campus, mobile = peer(c), peer(c), peer(c)
        connect(client, 'br-lan', '192.168.6.', '6')
        connect(campus, 'wan', '10.23.0.', '1', '10')
        connect(mobile, 'eth1', '192.168.0.', '2', '20')
        run(*mobile, 'ip', 'addr', 'add', '192.168.0.9/24', 'dev', 'peer')
        run(*campus, 'ip', 'addr', 'add', '10.23.0.9/24', 'dev', 'peer')
        # Allow IPv6 duplicate address detection on all link-local addresses.
        limit = time.monotonic() + 5
        for ns in [[], client, campus, mobile]:
            while subprocess.check_output([*ns, 'ip', '-6', 'addr', 'show', 'tentative']):
                c.assertLess(time.monotonic(),limit)
                time.sleep(0.1)
        targets = ['10.23.0.9', '192.168.0.1', '192.168.0.9', '2001:db8:1::1', '2001:db8:2::1']

        def check(*expected):
            for addr, allowed in zip(targets, expected, strict=True):
                probe = subprocess.run([*client, sys.executable, '-c', CLIENT, addr], timeout=3)
                c.assertEqual(probe.returncode, 0 if allowed else 42, addr)

        check(True, True, True, True, True)
        c.change(mode4='campus')
        c.cli('apply')
        check(True, True, False, False, False)
        (c.t/'masq6').write_text('1')
        c.change(mode4='f50', mode6='campus')
        c.cli('apply')
        c.cli('apply')
        check(False, True, True, True, False)
        for mode in ('f50', 'campus', 'f50'):
            c.change(mode4=mode, mode6='f50')
            c.cli('apply')
            check(mode == 'campus', True, mode == 'f50', False, True)
        c.change(enabled='0')
        c.cli('apply')
        check(True, True, True, True, True)
    finally:
        c.doCleanups()


@unittest.skipUnless(os.environ.get('CDW_NETNS_TESTS') == '1', 'requires unprivileged user/network namespaces')
class Forwarding(unittest.TestCase):
    def test_isolated_kernel_guard(self):
        subprocess.run(['unshare', '-Urn', sys.executable, '-c',
                        'import test_forwarding as t, sys; t.exercise(sys.argv[1])',
                        os.readlink('/proc/self/ns/net')], cwd=Path(__file__).parent, check=True, timeout=45)
