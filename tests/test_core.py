"""Public CLI runs against fake netifd, fw4 and mwan3; never touches a real router."""
import os
import pathlib
import shlex
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'root/usr/libexec/campus-dualwan'
BASE = (ROOT / 'root/etc/config/campus_dualwan').read_text()
# Path redirection exists only in this test file (not packaged/root code).
MOCK = r'''#!/bin/sh
set -f
name=${0##*/}
printf '%s %s\n' "$name" "$*" >>"$T/log"
readv() { [ -f "$T/$1" ] && cat "$T/$1"; }
case "$name" in
uci)
 [ "$1" != -q ] || shift
 case "$1" in
 get) k=$2
   case "$k" in
   campus_dualwan.main.*) k=${k#campus_dualwan.main.}; sed -n "s/.*option $k '\([^']*\)'.*/\1/p" "$T/etc/config/campus_dualwan";;
   network.lan) echo interface;; network.campus|network.f50|network.c6|network.f6) echo interface;;
   network.campus.metric) echo 10;; network.f50.metric) readv same && exit; echo 20;;
   network.campus.device|network.c6.device) echo wan;; network.f50.device|network.f6.device) echo eth1;;
   firewall.zlan.network|firewall.zlan.name|firewall.fw.src) echo lan;;
   firewall.@defaults*) readv offload;; firewall.fw.enabled) readv forwarding;; firewall.fw.family) readv family;;
   firewall.zwan.network) echo 'campus f50 c6 f6';; firewall.zwan.masq) echo 1;;
   firewall.zwan.masq6) readv masq6;; firewall.zwan.name|firewall.fw.dest) echo wan;;
   mwan3.globals.rt_table_lookup) grep -q "rt_table_lookup '52'" "$T/etc/config/mwan3" && echo 52;;
   mwan3.*.family|mwan3.*.enabled) sec=${k#mwan3.}; key=${sec#*.}; sec=${sec%%.*}
      awk -v sec="$sec" -v key="$key" '/^config /{ok=$3=="\047"sec"\047"} ok && $1=="option" && $2==key {gsub(/\047/,"",$3);print $3}' "$T/etc/config/mwan3";;
   *) exit 1;; esac;;
 show) if [ "$2" = firewall ]; then printf '%s\n' 'firewall.zlan=zone' 'firewall.zwan=zone' 'firewall.fw=forwarding'; else sed -n "s/^config interface '\([^']*\)'/mwan3.\1=interface/p" "$T/etc/config/mwan3"; fi;;
 changes) readv "pending_$2"; exit 0;;
 esac;;
ubus) case "$2" in
 network.interface.lan) echo br-lan;;
 network.interface.campus|network.interface.c6) echo wan;;
 network.interface.f50|network.interface.f6) echo eth1;;
 network.device) readv carrier;;
 esac;;
jsonfilter) case "$2" in '@.up') read x; if [ -f "$T/down-$x" ]; then echo false; else echo true; fi;;
 '@.l3_device'|'@.carrier') cat;;
 *ipv4-address*) read x; [ -f "$T/no-ip-$x" ] || echo 192.0.2.3;;
 *ipv6-prefix-assignment*) read x; [ -f "$T/no-lan-pd" ] || echo 2001:db8:1::; readv foreign_pd;;
 *assigned.lan.address*) read x; [ -f "$T/pd-$x" ] && echo 2001:db8:1::;; esac;;
ip)
 case "$*" in
 '-4 -o addr show scope global') readv addresses; exit 0;;
 *'rule list') if [ -f "$T/running" ]; then
 if grep -q "mmx_mask '0x3F00'" "$T/etc/config/mwan3"; then
   echo '2061: from all fwmark 0x3d00/0x3f00 6'
   echo '2062: from all fwmark 0x3e00/0x3f00 7'
 else
   case "$1" in -N) echo '2029: from all fwmark 0x1d00/0x1f00 6'; echo '2030: from all fwmark 0x1e00/0x1f00 7';; *) echo '2030: from all fwmark 0x1e00/0x1f00 unreachable';; esac
 fi; fi
 readv foreign_rules; exit 0;;
 *'-4 route show table all') readv foreign_tables4; exit 0;;
 *'route show table all') readv foreign_tables; exit 0;;
 '-4 route show table main default dev eth1') [ ! -f "$T/no-route" ] || exit 0; echo 'default via 192.168.0.1 dev eth1 metric 20';;
 '-4 route get 192.168.0.1 oif eth1') echo '192.168.0.1 dev eth1 src 192.168.0.2';;
 *'route show table main default dev '*) [ -f "$T/down-${*##* }" ] || echo "default via fe80::1 dev ${*##* }";;
 *'addr show dev br-lan scope global') echo 'inet6 fd00:1::1/64';;
 esac;;
nft)
 case "$*" in
 'list table inet fw4') exit 0;;
 '-s list table inet campus_dualwan') sed '/^delete table/d' "$T/nft";;
 'list table inet campus_dualwan'|'list chain inet campus_dualwan cdw_forward') [ -s "$T/nft" ];;
 '-f '*) if grep -q '^table inet campus_dualwan' "$2"; then cp "$2" "$T/nft"; else : > "$T/nft"; fi;;
 esac;;
iptables|ip6tables)
 fam=4; [ "$name" != ip6tables ] || fam=6
 case "$*" in
 -V) echo 'iptables v1.8.10 (nf_tables)';;
 *'-S mwan3_rules') grep -q 'Managed by campus-dualwan' "$T/etc/config/mwan3" && [ -f "$T/running" ] || exit 1
 [ ! -f "$T/postfail" ] || exit 1
 if [ "$fam" = 6 ] && grep -q "use_policy 'unreachable'" "$T/etc/config/mwan3"; then policy='MARK --set-xmark 0x1e00/0x1f00'; else policy=mwan3_policy_cdw$fam; fi
 printf '%s\n' "-A mwan3_rules -i br-lan -m mark --mark 0x0/0x1f00 -j $policy";;
 *'-C PREROUTING -j mwan3_hook') [ -f "$T/running" ];;
 *'-S mwan3_policy_cdw'*) readv weights && exit; echo '-A test -m comment --comment "campus 1 1" -j MARK';;
 esac;;
mwaninit) case "$1" in running) [ -f "$T/running" ];; start) touch "$T/running";; stop) rm -f "$T/running"; [ ! -f "$T/edit" ] || cp "$T/edit" "$T/etc/config/mwan3";; esac;;
owninit) case "$1" in
 enabled) [ -f "$T/autostart" ];;
 enable) [ ! -f "$T/fail-enable" ] && touch "$T/autostart";;
 disable) rm -f "$T/autostart";;
 running) [ -f "$T/service" ];;
 start) [ ! -f "$T/fail-start" ] && touch "$T/service";;
 stop) rm -f "$T/service";;
 esac;;
auth) case "$1" in check) exit "$(readv check_rc || echo 11)";; login) exit "$(readv login_rc || echo 12)";; esac;;
 conntrack) echo "$*" >>"$T/conntrack"; exit 0;;
esac
'''

class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.t=pathlib.Path(self.temp.name); self.bin=self.t/'bin'; self.bin.mkdir()
        (self.t/'etc/config').mkdir(parents=True)
        self.c=self.t/'etc/config/campus_dualwan'; self.c.write_text(BASE)
        self.stock=self.t/'etc/config/mwan3'; self.stock.write_text("config globals 'globals'\n option mmx_mask '0x3F00'\n")
        import hashlib
        code=SCRIPT.read_text().replace('391fce13910b62ebfdecd4be1230ea06f5d1ede250c24f4aeaecfd7e4d355905',hashlib.sha256(self.stock.read_bytes()).hexdigest())
        code=code.replace('/tmp/dhcp.leases', str(self.t/'dhcp.leases'))
        code=code.replace('/sys/class/net/', str(self.t/'sys/class/net/') + '/')
        for key,value in dict(ETC='etc',RUN='run',STATE='state',QUOTA='quota',QUOTA_TMP='quota.new',QUOTA_RUNTIME='quota-runtime',QUOTA_RUNTIME_TMP='quota-runtime.new',MW='bin/mwaninit',SELF='bin/owninit',AUTH='bin/auth',HOOK='hook',MWRUN='mwrun',RPCLOCK='rpclock',RPCGUARD='rpcguard').items():
            import re
            replacement = lambda _match: key + '=' + shlex.quote(str(self.t / value))
            code=re.sub(r'^'+key+r'=.*$',replacement,code,flags=re.M)
        helper=self.t/'jshn'; helper.write_text('json_init() { : >"$T/json"; }; json_add_string() { printf "%s=%s\n" "$1" "$2" >>"$T/json"; }; json_dump() { cat "$T/json"; }')
        code=code.replace('/usr/share/libubox/jshn.sh', str(helper))
        self.scr=self.t/'cdw'; self.scr.write_text(code); self.scr.chmod(0o755)
        self.libdir=self.t/'lib/campus-dualwan'; self.libdir.mkdir(parents=True)
        for module in (ROOT/'root/usr/lib/campus-dualwan').glob('*.sh'):
            module_code=module.read_text().replace('/tmp/dhcp.leases', str(self.t/'dhcp.leases'))
            module_code=module_code.replace('/sys/class/net/', str(self.t/'sys/class/net/') + '/')
            module_code=module_code.replace('/usr/share/libubox/jshn.sh', str(helper))
            (self.libdir/module.name).write_text(module_code)
        (self.t/'hook').write_text('echo "$ACTION $INTERFACE" >> "$T/hooks"')
        mock=self.bin/'mock'; mock.write_text(MOCK); mock.chmod(0o755)
        for k in ('mwan3','nft','ip','iptables','ip6tables','ubus','jsonfilter','uci','mwaninit','owninit','auth','ifup','ifdown','conntrack'):
            (self.bin/k).symlink_to(mock)
        (self.t/'mwrun/iface_state').mkdir(parents=True)
        for dev in ('wan','eth1'):
            path=self.t/'sys/class/net'/dev/'statistics'; path.mkdir(parents=True)
            (path/'rx_bytes').write_text('0'); (path/'tx_bytes').write_text('0')
        self.env=dict(os.environ,T=str(self.t),PATH=str(self.bin)+':'+os.environ['PATH'],
                      CAMPUS_DUALWAN_LIBDIR=str(self.libdir))
        self.change(enabled='1', mode4='campus_first',mode6='disabled',campus_iface='campus',f50_iface='f50',campus_v6='c6',f50_v6='f6')
    def change(self,**changes):
        import re
        s=self.c.read_text()
        for k,v in changes.items(): s=re.sub(r"(option "+k+r" )'[^']*'",r"\g<1>'"+v+"'",s)
        self.c.write_text(s)
    def command(self, arg):
        # Exercise the actual firmware ash, awk, cmp and BusyBox flock when
        # available. All network and service commands still use the stubs.
        rootfs = os.environ.get('OPENWRT_ROOTFS')
        if rootfs and shutil.which('bwrap'):
            return ['bwrap', '--unshare-user', '--uid', '0', '--gid', '0',
                    '--ro-bind', rootfs, '/', '--proc', '/proc', '--dev', '/dev',
                    '--tmpfs', '/tmp', '--bind', self.t, self.t, '--setenv', 'PATH',
                    f'{self.bin}:/usr/sbin:/usr/bin:/sbin:/bin', self.scr, arg]
        return [self.scr, arg]

    def cli(self,arg,ok=True):
        p=subprocess.run(self.command(arg),env=self.env,text=True,capture_output=True,timeout=10)
        if ok:self.assertEqual(p.returncode,0,p.stderr)
        else:self.assertNotEqual(p.returncode,0,p.stdout)
        return p


class Core(Fixture):
    def test_start_stop_restores_stock(self):
        start=self.stock.read_bytes(); self.cli('apply'); after=self.stock.read_text()
        self.assertIn("option src_iface 'lan'",after); self.assertIn("option last_resort 'unreachable'",after)
        self.assertIn("option use_policy 'unreachable'",after); self.assertNotIn("option dest_port",after)
        self.assertIn('meta nfproto ipv6 counter drop',(self.t/'nft').read_text())
        self.cli('stop'); self.assertEqual(self.stock.read_bytes(),start); self.assertFalse((self.t/'running').exists())
    def test_preexisting_stock_service_restored(self):
        (self.t/'running').touch(); self.cli('apply'); self.cli('stop'); self.assertTrue((self.t/'running').exists())
    def test_unmanaged_config_refused(self):
        self.stock.write_text('custom'); self.cli('apply',False); self.assertEqual(self.stock.read_text(),'custom'); self.assertFalse((self.t/'running').exists())
    def test_external_change_not_clobbered(self):
        self.cli('apply'); self.stock.write_text('user edit'); self.cli('apply',False); self.cli('stop',False); self.assertEqual(self.stock.read_text(),'user edit')
    def test_manual_split_pd(self):
        (self.t/'pd-wan').touch(); self.change(mode4='f50',mode6='campus')
        self.cli('apply'); s=self.stock.read_text(); self.assertIn("use_member 'c4_f50'",s); self.assertNotIn("use_member 'c4_campus'",s)
        self.assertIn("use_member 'c6_campus'",s); self.assertNotIn("use_member 'c6_f50'",s); self.assertNotIn("masq6",s)
    def test_device_ipv4_rule_precedes_global_rule(self):
        self.change(device_rules='192.168.6.142|f50')
        self.cli('apply')
        rendered = self.stock.read_text()
        self.assertIn("option src_ip '192.168.6.142'", rendered)
        self.assertIn("option use_policy 'cdw4d0'", rendered)
        self.assertLess(rendered.index("config rule 'cdw4r0'"), rendered.index("config rule 'cdw_lan4'"))
        self.assertIn("config member 'c4_f50'", rendered)

    def test_fake_ip_rules_force_f50_before_global_policy(self):
        self.cli('apply')
        rendered = self.stock.read_text()
        self.assertIn("option dest_ip '198.18.0.0/16'", rendered)
        self.assertIn("option use_policy 'cdw_fake4'", rendered)
        self.assertLess(rendered.index("config rule 'cdw_fake_r4'"), rendered.index("config rule 'cdw_lan4'"))
        self.assertIn("list use_member 'c4_f50'", rendered)

        (self.t/'masq6').write_text('1')
        self.change(mode6='balance')
        self.cli('apply')
        rendered = self.stock.read_text()
        self.assertIn("option dest_ip '2001:2::/64'", rendered)
        self.assertIn("option use_policy 'cdw_fake6'", rendered)
        self.assertLess(rendered.index("config rule 'cdw_fake_r6'"), rendered.index("config rule 'cdw_lan6'"))
        self.assertIn("list use_member 'c6_f50'", rendered)

    def test_device_rule_enables_other_ipv4_uplink_and_keeps_ipv6_global(self):
        self.change(mode4='f50', device_rules='192.168.6.142|campus')
        self.cli('apply')
        rendered = self.stock.read_text()
        campus = rendered[rendered.index("config interface 'campus'"):rendered.index("config interface 'f50'")]
        self.assertIn("option enabled '1'", campus)
        self.assertIn("config rule 'cdw4r0'", rendered)
        self.assertIn("option use_policy 'cdw4'", rendered)
    def test_device_mac_rule_follows_dhcp_lease(self):
        mac='aa:bb:cc:dd:ee:ff'
        self.change(device_rules=mac+'|f50')
        (self.t/'dhcp.leases').write_text('100 '+mac+' 192.168.6.142 iphone *\n')
        self.cli('apply')
        self.assertIn("option src_ip '192.168.6.142'", self.stock.read_text())
        (self.t/'dhcp.leases').write_text('200 '+mac+' 192.168.6.215 iphone *\n')
        self.cli('boot')
        rendered=self.stock.read_text()
        self.assertIn("option src_ip '192.168.6.215'", rendered)
        self.assertNotIn("option src_ip '192.168.6.142'", rendered)
    def test_exclude_foreign_lan_pd(self):
        (self.t/'pd-wan').touch(); (self.t/'foreign_pd').write_text('2001:db8:222::\n'); self.change(mode6='campus')
        self.cli('apply',False); self.assertFalse((self.t/'running').exists())
    def test_existing_dual_stack_recovers_while_v6_uplink_unplugged(self):
        (self.t/'masq6').write_text('1'); self.change(mode6='balance'); self.cli('apply')
        (self.t/'running').unlink(); (self.t/'down-eth1').touch(); self.cli('boot')
        self.assertTrue((self.t/'running').exists())
        self.change(mode6='f50_first'); self.cli('apply',False)
        (self.t/'masq6').unlink(); self.change(mode6='balance'); self.cli('apply',False)
    def test_initial_dual_stack_requires_both_v6_links(self):
        (self.t/'masq6').write_text('1'); (self.t/'down-eth1').touch(); self.change(mode6='balance')
        self.cli('apply',False); self.assertFalse((self.t/'running').exists())
    def test_status_checks_healthy_kernel_not_old_ui_state(self):
        self.cli('apply'); status=self.cli('status').stdout
        self.assertIn('v4=线路 A',status); self.assertIn('v6=已阻止',status); self.assertNotIn('规则异常',status)
        (self.t/'postfail').touch(); self.assertIn('v4=规则异常', self.cli('status').stdout)
    def test_unselected_f50_management_is_only_gateway(self):
        self.change(mode4='campus'); self.cli('apply'); guard=(self.t/'nft').read_text()
        self.assertIn('ip daddr != 192.168.0.1 counter drop',guard); self.assertNotIn('192.168.0.0/16',guard)
    def test_dual_v6_requires_existing_translation(self):
        self.change(mode6='balance'); self.cli('apply',False)
        (self.t/'masq6').write_text('1'); self.change(mode4='balance',campus_weight='3',f50_weight='2')
        self.cli('apply'); s=self.stock.read_text(); self.assertIn("option weight '3'",s)
        for fam in (4,6):
            for role in ('campus','f50'): self.assertIn(f"use_member 'c{fam}_{role}'",s)
    def test_refuse_v6_without_pd(self):
        self.change(mode6='campus'); self.cli('apply',False); self.assertFalse((self.t/'running').exists())
    def test_mixed_foreign_priority_table_mark_refuses_without_mutation(self):
        """Mixed foreign routing state must stay fail-closed and byte-identical."""
        foreign_rules = self.t / 'foreign_rules'
        foreign_tables = self.t / 'foreign_tables'
        foreign_rules.write_text(
            "1350: from all lookup 90\n"
            "2029: from all fwmark 0x1d00/0x1f00 6\n"
            "2030: from all fwmark 0x1e00/0x1f00 7\n"
            "4500: from all fwmark 0x1100/0xff00 lookup 101\n"
        )
        foreign_tables.write_text("100.64.0.0/10 dev tailscale0 table 52\n")
        before_stock = self.stock.read_bytes()
        before_rules = foreign_rules.read_bytes()
        before_tables = foreign_tables.read_bytes()

        self.cli('apply', False)

        self.assertEqual(self.stock.read_bytes(), before_stock)
        self.assertEqual(foreign_rules.read_bytes(), before_rules)
        self.assertEqual(foreign_tables.read_bytes(), before_tables)
        self.assertFalse((self.t / 'state').exists())
        self.assertFalse((self.t / 'nft').exists())

    def test_foreign_rule(self):
        (self.t/'foreign_rules').write_text("2001: from all fwmark 0x5 lookup 100\n")
        self.cli('apply',False); self.assertFalse((self.t/'running').exists())
    def test_foreign_table(self):
        (self.t/'foreign_tables').write_text("100.64.0.0/10 dev other0 table 28\n")
        self.cli('apply',False); self.assertFalse((self.t/'running').exists())
    def test_tailscale_table_survives_managed_apply_and_restore(self):
        (self.t/'etc/init.d').mkdir()
        service=self.t/'etc/init.d/tailscale'
        service.touch()
        service.chmod(0o755)
        (self.t/'foreign_rules').write_text("5270: from all lookup 52\n")
        (self.t/'foreign_tables').write_text("100.64.0.1 dev tailscale0 table 52\n")
        original=self.stock.read_bytes()
        (self.t/'running').touch()
        self.cli('apply',False)
        self.assertEqual(self.stock.read_bytes(),original)
        (self.t/'running').unlink()
        self.cli('apply')
        self.assertIn("mmx_mask '0x1F00'",self.stock.read_text())
        self.assertIn("rt_table_lookup '52'",self.stock.read_text())
        (self.t/'foreign_tables4').write_text(
            "100.64.0.1 dev tailscale0 table 52\n"
            "100.64.0.1 dev tailscale0 table 2 scope 253\n"
        )
        self.cli('apply')
        self.cli('stop')
        self.assertEqual(self.stock.read_bytes(),original)
    def test_foreign_mark(self):
        (self.t/'foreign_rules').write_text("4500: from all fwmark 0x1100/0xff00 lookup 101\n")
        self.cli('apply',False)
    def test_config_rollback_on_missing_rule(self):
        start=self.stock.read_bytes(); (self.t/'postfail').touch(); self.cli('apply',False)
        self.assertEqual(self.stock.read_bytes(),start); self.assertFalse((self.t/'state').exists())
    def test_distinct_ports_and_metrics(self):
        self.change(f50_iface='campus'); self.cli('apply',False); self.change(f50_iface='f50')
        (self.t/'same').write_text('10'); self.cli('apply',False)
    def test_f50_only_never_attempts_campus_login(self):
        self.change(mode4='f50'); self.cli('apply'); self.cli('login',False); self.cli('tick')
        self.assertNotIn('auth check',(self.t/'log').read_text())
    def test_captive_login_backoff(self):
        self.cli('apply'); (self.t/'check_rc').write_text('10'); (self.t/'login_rc').write_text('12'); self.cli('tick'); self.cli('tick')
        self.assertEqual((self.t/'log').read_text().count('auth login campus'),1)
        self.cli('login'); self.cli('tick'); self.assertEqual((self.t/'log').read_text().count('auth login campus'),2)
    def test_unverified_login_retries_without_thirty_minute_backoff(self):
        self.cli('apply'); (self.t/'check_rc').write_text('10'); (self.t/'login_rc').write_text('14'); self.cli('tick')
        self.assertEqual((self.t/'run/backoff').read_text(), '30\n')
    def test_healthy_network_no_login_and_campus_online(self):
        self.change(min_hold_sec='0')
        self.cli('apply'); (self.t/'check_rc').write_text('0'); (self.t/'mwrun/iface_state/campus').write_text('offline')
        self.cli('tick'); self.assertNotIn('auth login',(self.t/'log').read_text())
        self.cli('tick'); self.assertEqual((self.t/'hooks').read_text().strip(),'connected campus')
    def test_generic_outage_does_not_send_credentials(self):
        self.cli('apply'); (self.t/'check_rc').write_text('11'); self.cli('tick')
        self.assertNotIn('auth login',(self.t/'log').read_text())
    def test_disabled_no_mutation(self):
        self.change(enabled='0'); start=self.stock.read_bytes(); self.cli('apply'); self.assertEqual(self.stock.read_bytes(),start)
        self.assertFalse((self.t/'nft').exists()); self.assertFalse((self.t/'running').exists())
    def test_f50_first_policy(self):
        self.change(mode4='f50_first'); self.cli('apply'); s=self.stock.read_text()
        self.assertRegex(s,r"(?s)member 'c4_campus'.*?metric '2'.*?member 'c4_f50'.*?metric '1'")
    def test_idempotent_no_mwan_restart(self):
        self.cli('apply'); (self.t/'log').write_text(''); self.cli('apply')
        log=(self.t/'log').read_text()
        self.assertNotIn('mwaninit stop',log)
        self.assertNotIn('nft -f',log)
    def test_no_secrets_in_mwan_or_status_files(self):
        self.change(username='FAKE_ACCOUNT',password='FAKE_SECRET'); self.cli('apply'); self.cli('tick')
        for f in [self.t/'log',self.stock,*[f for f in (self.t/'run').iterdir() if f.is_file()]]:
            self.assertNotIn('FAKE_SECRET',f.read_text())
    def test_reapply_preserves_backoff_and_explains_unconfirmed_post(self):
        self.cli('apply')
        (self.t/'check_rc').write_text('10')
        (self.t/'login_rc').write_text('14')
        self.cli('tick')
        self.assertIn('已提交认证', self.cli('status').stdout)
        self.cli('apply')
        self.cli('tick')
        self.assertEqual((self.t/'log').read_text().count('auth login campus'),1)
        self.assertIn('等待重试', self.cli('status').stdout)

    def test_stale_probe_cannot_publish_after_new_apply(self):
        self.cli('apply')
        (self.t/'mwrun/iface_state/campus').write_text('offline')
        auth=self.bin/'auth'
        auth.unlink()
        auth.write_text('#!/bin/sh\n: >"$T/run/recheck"\nexit 0\n')
        auth.chmod(0o755)
        self.cli('tick')
        self.assertFalse((self.t/'hooks').exists())
        self.assertNotIn('HTTPS',self.cli('status').stdout)

    def test_controller_start_failure_rolls_back_takeover(self):
        original = self.stock.read_bytes()
        for failure in ('fail-enable', 'fail-start'):
            with self.subTest(failure=failure):
                (self.t/failure).touch()
                self.cli('apply', False)
                self.assertEqual(self.stock.read_bytes(), original)
                for name in ('running', 'service', 'autostart', 'state'):
                    self.assertFalse((self.t/name).exists(), name)
                self.assertFalse((self.t/'nft').read_text())
                (self.t/failure).unlink()

    def test_disable_stops_monitor_and_clears_old_auth(self):
        self.cli('apply')
        (self.t/'check_rc').write_text('0')
        self.cli('tick')
        self.assertIn('HTTPS', self.cli('status').stdout)
        self.change(enabled='0')
        self.cli('apply')
        self.assertFalse((self.t/'service').exists())
        self.assertNotIn('HTTPS', self.cli('status').stdout)
        self.cli('apply')

    def test_saved_policy_requests_fresh_probe_without_forcing_login(self):
        self.change(interval='3600', mode4='f50', auto_login='0')
        self.cli('apply')
        self.cli('tick')
        self.change(mode4='campus')
        self.cli('apply')
        self.assertTrue((self.t/'run/recheck').exists())
        (self.t/'check_rc').write_text('10')
        self.cli('tick')
        self.assertFalse((self.t/'run/recheck').exists())
        self.assertNotIn('auth login', (self.t/'log').read_text())

    def test_no_login_while_monitor_stopped_or_config_has_deltas(self):
        self.cli('apply')
        (self.t/'service').unlink()
        self.cli('login', False)
        self.cli('apply')
        (self.t/'pending_campus_dualwan').write_text('uncommitted')
        self.cli('login', False)
        self.cli('tick')
        self.assertNotIn('auth check', (self.t/'log').read_text())

    def test_overlapping_live_lan_and_wan_prefixes(self):
        addresses = self.t/'addresses'
        addresses.write_text('1: br-lan inet 192.168.6.1/24 scope global\n'
                             '2: eth1@usb inet 192.168.0.2/16 scope global\n')
        self.cli('apply',False)
        self.assertFalse((self.t/'state').exists())
        addresses.write_text(addresses.read_text().replace('/16','/24'))
        self.cli('apply')

    def test_keep_foreign_nft_edits_and_mwan_state(self):
        self.cli('apply')
        live = self.t/'nft'
        live.write_text(live.read_text()+'# external edit\n')
        before = live.read_bytes(), self.stock.read_bytes()
        self.cli('tick')
        self.assertIn('规则异常', self.cli('status').stdout)
        self.cli('apply', False)
        self.cli('stop', False)
        self.assertEqual((live.read_bytes(), self.stock.read_bytes()),before)

    def test_gateway_refresh_after_usb_hotplug_and_missing_table(self):
        self.change(mode4='campus')
        (self.t/'no-route').touch()
        self.cli('apply')
        guard = (self.t/'nft').read_text()
        self.assertNotIn('oifname ""', guard)
        self.assertIn('policy accept', guard)
        (self.t/'no-route').unlink()
        self.cli('tick')
        self.assertIn('ip daddr != 192.168.0.1', (self.t/'nft').read_text())
        (self.t/'nft').unlink()
        self.cli('tick')
        self.assertIn('ip daddr != 192.168.0.1', (self.t/'nft').read_text())
        (self.t/'no-route').touch()
        self.cli('tick')
        guard = (self.t/'nft').read_text()
        self.assertNotIn('oifname ""', guard)
        self.assertIn('policy accept', guard)

    def test_ipv4_forwarding_does_not_authorise_ipv6(self):
        (self.t/'family').write_text('ipv4')
        (self.t/'pd-wan').touch()
        self.change(mode6='campus')
        self.cli('apply',False)
        self.change(mode6='disabled')
        self.cli('apply')

    def test_dormant_weight_change_does_not_restart_priority_mode(self):
        self.cli('apply')
        (self.t/'log').write_text('')
        self.change(campus_weight='50',f50_weight='25')
        self.cli('apply')
        self.assertNotIn('mwaninit stop',(self.t/'log').read_text())

    def test_external_change_during_stop_preserved(self):
        (self.t/'running').touch()
        (self.t/'edit').write_text('external change')
        self.cli('apply', False)
        self.assertEqual(self.stock.read_text(), 'external change')
        self.assertTrue((self.t/'state/original').exists())

    def test_restore_refuses_symlink_or_uncommitted_mwan(self):
        self.cli('apply')
        (self.t/'pending_mwan3').write_text('uncommitted')
        self.cli('stop', False)
        (self.t/'pending_mwan3').unlink()
        real = self.stock.rename(self.t/'moved')
        self.stock.symlink_to(real)
        self.cli('stop', False)
        self.assertTrue(self.stock.is_symlink())

    def test_reapply_refuses_new_conflicts(self):
        self.cli('apply')
        guard = (self.t/'nft').read_bytes()
        (self.t/'foreign_rules').write_text('1350: from all lookup 90\n')
        self.cli('apply', False)
        self.assertEqual(guard, (self.t/'nft').read_bytes())

    def test_network_checks_before_takeover(self):
        for name, value in [('pending_network','edit'), ('pending_firewall','edit'),
                            ('offload','true'), ('forwarding','off')]:
            with self.subTest(name=name):
                (self.t/name).write_text(value)
                self.cli('apply', False)
                (self.t/name).unlink()
        self.assertFalse((self.t/'state').exists())

    def test_status_distinguishes_device_address_route_tracking_and_weight(self):
        self.change(mode4='balance')
        self.cli('apply')
        (self.t/'down-eth1').touch()
        (self.t/'carrier').write_text('false')
        self.assertIn('未连接', self.cli('status').stdout)
        (self.t/'down-eth1').unlink()
        (self.t/'no-ip-eth1').touch()
        self.assertIn('未获取 IPv4', self.cli('status').stdout)
        (self.t/'no-ip-eth1').unlink()
        (self.t/'no-route').touch()
        self.assertIn('缺少默认路由', self.cli('status').stdout)
        (self.t/'no-route').unlink()
        (self.t/'mwrun/iface_state/f50').write_text('offline')
        (self.t/'weights').write_text('--comment "campus 3 3"\n--comment "f50 2 5"\n')
        status = self.cli('status').stdout
        self.assertIn('外网检测未通过', status)
        self.assertIn('线路 A 60% / 线路 B 40%', status)

    def test_ipv6_only_checks_selected_names(self):
        (self.t/'pd-wan').touch()
        self.change(mode6='campus', f50_v6='c6')
        self.cli('apply')
        self.assertEqual(self.stock.read_text().count("config interface 'c6'"), 1)

class RouteAttributeContracts(unittest.TestCase):
    """Focused route-attribute contracts without inheriting Core's test matrix."""

    def setUp(self):
        self.fixture = Core()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def _tree_bytes(self, path):
        if not path.exists():
            return None
        return {
            str(item.relative_to(path)): item.read_bytes()
            for item in sorted(path.rglob('*'))
            if item.is_file()
        }

    def _assert_route_attribute_variant_refused(self, table_route):
        """A managed table clone with altered route attributes must stay fail-closed."""
        core = self.fixture
        # Establish the owned mwan3 generation so table 2 is an interface table,
        # not an unrelated-table preflight failure. Each caller then installs one
        # independent main/table-2 route pair with the same dst/dev/via.
        core.cli('apply')
        main_route = (
            'default via 192.168.0.1 dev eth1 metric 20 '
            'proto dhcp scope global src 192.168.0.2\n'
        )
        foreign = core.t / 'foreign_tables4'
        foreign.write_text(main_route + table_route + '\n')
        before = (
            core.stock.read_bytes(),
            (core.t / 'nft').read_bytes(),
            self._tree_bytes(core.t / 'state'),
            foreign.read_bytes(),
        )

        for command in ('boot', 'apply'):
            core.cli(command, False)

        after = (
            core.stock.read_bytes(),
            (core.t / 'nft').read_bytes(),
            self._tree_bytes(core.t / 'state'),
            foreign.read_bytes(),
        )
        self.assertEqual(after, before)

    def test_route_metric_variant_in_managed_table_refused(self):
        self._assert_route_attribute_variant_refused(
            'default via 192.168.0.1 dev eth1 metric 999 '
            'proto dhcp scope global src 192.168.0.2 table 2'
        )

    def test_route_proto_variant_in_managed_table_refused(self):
        self._assert_route_attribute_variant_refused(
            'default via 192.168.0.1 dev eth1 metric 20 '
            'proto static scope global src 192.168.0.2 table 2'
        )

    def test_route_scope_variant_in_managed_table_refused(self):
        self._assert_route_attribute_variant_refused(
            'default via 192.168.0.1 dev eth1 metric 20 '
            'proto dhcp scope link src 192.168.0.2 table 2'
        )

    def test_route_onlink_variant_in_managed_table_refused(self):
        self._assert_route_attribute_variant_refused(
            'default via 192.168.0.1 dev eth1 metric 20 '
            'proto dhcp scope global onlink src 192.168.0.2 table 2'
        )

    def test_route_src_variant_in_managed_table_refused(self):
        self._assert_route_attribute_variant_refused(
            'default via 192.168.0.1 dev eth1 metric 20 '
            'proto dhcp scope global src 192.168.0.99 table 2'
        )

    def test_duplicate_route_in_managed_table_refused(self):
        self._assert_route_attribute_variant_refused(
            'default via 192.168.0.1 dev eth1 metric 20 '
            'proto dhcp scope global src 192.168.0.2 table 2\n'
            'default via 192.168.0.1 dev eth1 metric 20 '
            'proto dhcp scope global src 192.168.0.2 table 2'
        )

    def test_symbolic_local_table_is_not_main_baseline(self):
        self._assert_route_attribute_variant_refused(
            'default via 192.168.0.1 dev eth1 metric 999 '
            'proto dhcp scope global src 192.168.0.2 table 2\n'
            'default via 192.168.0.1 dev eth1 metric 999 '
            'proto dhcp scope global src 192.168.0.2 table local'
        )

if __name__ == '__main__': unittest.main()
