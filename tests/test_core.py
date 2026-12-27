"""Public CLI runs against fake netifd, fw4 and mwan3; never touches a real router."""
import os
import pathlib
import shlex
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
   firewall.zwan.network) echo 'campus f50 c6 f6';; firewall.zwan.masq) echo 1;;
   firewall.zwan.masq6) readv masq6;; firewall.zwan.name|firewall.fw.dest) echo wan;;
   mwan3.*.family|mwan3.*.enabled) sec=${k#mwan3.}; key=${sec#*.}; sec=${sec%%.*}
      awk -v sec="$sec" -v key="$key" '/^config /{ok=$3=="\047"sec"\047"} ok && $1=="option" && $2==key {gsub(/\047/,"",$3);print $3}' "$T/etc/config/mwan3";;
   *) exit 1;; esac;;
 show) if [ "$2" = firewall ]; then printf '%s\n' 'firewall.zlan=zone' 'firewall.zwan=zone' 'firewall.fw=forwarding'; else sed -n "s/^config interface '\([^']*\)'/mwan3.\1=interface/p" "$T/etc/config/mwan3"; fi;;
 changes) readv pending_uci;;
 esac;;
ubus) case "$2" in
 network.interface.lan) echo br-lan;;
 network.interface.campus|network.interface.c6) echo wan;;
 network.interface.f50|network.interface.f6) echo eth1;;
 esac;;
jsonfilter) case "$2" in '@.up') read x; if [ -f "$T/down-$x" ]; then echo false; else echo true; fi;;
 '@.l3_device') cat;; *ipv6-prefix-assignment*) read x; [ -f "$T/no-lan-pd" ] || echo 2001:db8:1::; readv foreign_pd;;
 *assigned.lan.address*) read x; [ -f "$T/pd-$x" ] && echo 2001:db8:1::;; esac;;
ip)
 case "$*" in
 *'rule list') if [ -f "$T/running" ]; then
 case "$1" in -N) echo '2061: from all fwmark 0x3d00/0x3f00 6'; echo '2062: from all fwmark 0x3e00/0x3f00 7';; *) echo '2062: from all fwmark 0x3e00/0x3f00 unreachable';; esac; fi
 readv foreign_rules; exit 0;;
 *'route show table all') readv foreign_tables; exit 0;;
 '-4 route show table main default dev eth1') echo 'default via 192.168.0.1 dev eth1 metric 20';;
 '-4 route get 192.168.0.1 oif eth1') echo '192.168.0.1 dev eth1 src 192.168.0.2';;
 *'route show table main default dev '*) [ -f "$T/down-${*##* }" ] || echo "default via fe80::1 dev ${*##* }";;
 *'addr show dev br-lan scope global') echo 'inet6 fd00:1::1/64';;
 esac;;
nft)
 case "$*" in
 'list table inet fw4') exit 0;;
 'list table inet campus_dualwan'|'list chain inet campus_dualwan cdw_forward') [ -s "$T/nft" ];;
 '-f '*) if grep -q '^table inet campus_dualwan' "$2"; then cp "$2" "$T/nft"; else : > "$T/nft"; fi;;
 esac;;
iptables|ip6tables)
 fam=4; [ "$name" != ip6tables ] || fam=6
 case "$*" in
 -V) echo 'iptables v1.8.10 (nf_tables)';;
 *'-S mwan3_rules') grep -q 'Managed by campus-dualwan' "$T/etc/config/mwan3" && [ -f "$T/running" ] || exit 1
 [ ! -f "$T/postfail" ] || exit 1
 if [ "$fam" = 6 ] && grep -q "use_policy 'unreachable'" "$T/etc/config/mwan3"; then policy='MARK --set-xmark 0x3e00/0x3f00'; else policy=mwan3_policy_cdw$fam; fi
 printf '%s\n' "-A mwan3_rules -i br-lan -m mark --mark 0x0/0x3f00 -j $policy";;
 *'-C PREROUTING -j mwan3_hook') [ -f "$T/running" ];;
 *'-S mwan3_policy_cdw'*) echo '-A test -m comment --comment "campus 1 1" -j MARK';;
 esac;;
mwaninit) case "$1" in running) [ -f "$T/running" ];; start) touch "$T/running";; stop) rm -f "$T/running";; esac;;
owninit) exit 0;;
auth) case "$1" in check) exit "$(readv check_rc || echo 11)";; login) exit "$(readv login_rc || echo 12)";; esac;;
esac
'''

class Core(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.t=pathlib.Path(self.temp.name); self.bin=self.t/'bin'; self.bin.mkdir()
        (self.t/'etc/config').mkdir(parents=True)
        self.c=self.t/'etc/config/campus_dualwan'; self.c.write_text(BASE)
        self.stock=self.t/'etc/config/mwan3'; self.stock.write_text("config globals 'globals'\n option mmx_mask '0x3F00'\n")
        import hashlib
        code=SCRIPT.read_text().replace('391fce13910b62ebfdecd4be1230ea06f5d1ede250c24f4aeaecfd7e4d355905',hashlib.sha256(self.stock.read_bytes()).hexdigest())
        for key,value in dict(ETC='etc',RUN='run',STATE='state',MW='bin/mwaninit',SELF='bin/owninit',AUTH='bin/auth',HOOK='hook',MWRUN='mwrun',RPCLOCK='rpclock',RPCGUARD='rpcguard').items():
            import re
            code=re.sub(r'^'+key+r'=.*$',key+'='+shlex.quote(str(self.t/value)),code,flags=re.M)
        helper=self.t/'jshn'; helper.write_text('json_init() { : >"$T/json"; }; json_add_string() { printf "%s=%s\\n" "$1" "$2" >>"$T/json"; }; json_dump() { cat "$T/json"; }')
        code=code.replace('/usr/share/libubox/jshn.sh', str(helper))
        self.scr=self.t/'cdw'; self.scr.write_text(code); self.scr.chmod(0o755)
        (self.t/'hook').write_text('echo "$ACTION $INTERFACE" >> "$T/hooks"')
        mock=self.bin/'mock'; mock.write_text(MOCK); mock.chmod(0o755)
        for k in ('mwan3','nft','ip','iptables','ip6tables','ubus','jsonfilter','uci','mwaninit','owninit','auth'):
            (self.bin/k).symlink_to(mock)
        (self.t/'mwrun/iface_state').mkdir(parents=True)
        self.env=dict(os.environ,T=str(self.t),PATH=str(self.bin)+':'+os.environ['PATH'])
        self.change(enabled='1', mode4='campus_first',mode6='disabled',campus_iface='campus',f50_iface='f50',campus_v6='c6',f50_v6='f6')
    def change(self,**changes):
        import re
        s=self.c.read_text()
        for k,v in changes.items(): s=re.sub(r"(option "+k+r" )'[^']*'",r"\g<1>'"+v+"'",s)
        self.c.write_text(s)
    def cli(self,arg,ok=True):
        p=subprocess.run([self.scr,arg],env=self.env,text=True,capture_output=True,timeout=10)
        if ok:self.assertEqual(p.returncode,0,p.stderr)
        else:self.assertNotEqual(p.returncode,0,p.stdout)
        return p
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
        self.assertIn('v4=校园网',status); self.assertIn('v6=已阻止',status); self.assertNotIn('规则异常',status)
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
    def test_foreign_rule(self):
        (self.t/'foreign_rules').write_text("2001: from all fwmark 0x5 lookup 100\n")
        self.cli('apply',False); self.assertFalse((self.t/'running').exists())
    def test_foreign_table(self):
        (self.t/'foreign_tables').write_text("100.64.0.0/10 dev tailscale0 table 52\n")
        self.cli('apply',False); self.assertFalse((self.t/'running').exists())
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
    def test_healthy_network_no_login_and_campus_online(self):
        self.cli('apply'); (self.t/'check_rc').write_text('0'); (self.t/'mwrun/iface_state/campus').write_text('offline')
        self.cli('tick'); self.assertNotIn('auth login',(self.t/'log').read_text()); self.assertEqual((self.t/'hooks').read_text().strip(),'connected campus')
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
        self.cli('apply'); (self.t/'log').write_text(''); self.cli('apply'); self.assertNotIn('mwaninit stop',(self.t/'log').read_text())
    def test_no_secrets_in_mwan_or_status_files(self):
        self.change(username='FAKE_ACCOUNT',password='FAKE_SECRET'); self.cli('apply'); self.cli('tick')
        for f in [self.t/'log',self.stock,*[f for f in (self.t/'run').iterdir() if f.is_file()]]:
            self.assertNotIn('FAKE_SECRET',f.read_text())
if __name__ == '__main__': unittest.main()
