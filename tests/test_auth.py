"""Portal entry-point fixtures: no campus credentials, external sockets or root required."""
import hashlib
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

HELPER = Path(__file__).resolve().parents[1] / "root/usr/libexec/campus-dualwan-auth"
FORM = """<html><form name="login" method='post' action="/a30.htm">
<input NAME=DDDDD type="text"><INPUT type=password name=upass>
<input type=submit name=0MKKey></form></html>"""
USER, PASSWORD = "test-student", "TEST-NotReal&+%='@:"
MOCK = r'''#!/usr/bin/env python3
import hashlib,json,os,sys,subprocess
from pathlib import Path
D=Path(os.environ["CDW_TEST"]); S=json.loads((D/"s.json").read_text())
cmd=Path(sys.argv[0]).name; args=sys.argv[1:]
def app(name,line):
    with open(D/name,'a') as f:f.write(line+'\n')
def lookup(opt,default=None):
    return args[args.index(opt)+1] if opt in args else default
if cmd=="uci":
    if args[:2]==["-q","changes"]:
        if S.get("pending")==args[2]: print("pending edit")
        sys.exit(0)
    assert args[:2]==["-q","get"]
    name=args[2].split('.')[-1]
    app('reads',name)
    if name not in S:sys.exit(1)
    print(S[name])
elif cmd=="ubus":
    assert args[0]=="call" and args[2]=="status"
    name=args[1].split('.')[-1]
    dev={"campus":S.get("dev","wan"),"mobile":S.get("mobile_dev","eth1"),"lan":S.get("lan_dev","br-lan")}.get(name,"?")
    print(json.dumps({"l3_device":dev,"up":not S.get("down",False)}))
elif cmd=="jsonfilter":
    print(str(json.load(sys.stdin)[lookup('-e')[2:]]).lower())
elif cmd=="ip":
    assert args[:3]==["-4","route","get"] and args[4]=="oif"
    ip=args[3]
    print(ip+" dev "+(S.get('wrong_route',{}).get(ip) or args[5])+" src 100.64.1.55")
elif cmd=="ls":
    assert args==['-ldn','/etc/config/campus_dualwan']
    print(S.get("perms","-rw------- 1 0 0 42 Dec 25 12:00 /etc/config/campus_dualwan"))
elif cmd=="mwan3":
    assert args[:3]==["use","campus","curl"]
    if S.get("mwan_early"):
        print("could not find src_ip for campus");sys.exit(0)
    print("Running '"+' '.join(args[2:])+"'",flush=True)
    env={**os.environ,"CDW_MWAN":"1"}
    os.execvpe("curl",args[2:],env)
elif cmd=="curl":
    assert os.environ.get("CDW_MWAN")=="1"
    assert args[0]=="-q" and lookup("--interface")=="if!wan"
    assert lookup("--noproxy")=="*" and lookup("--max-redirs")=="0" and '--location' not in args
    assert "--insecure" not in args and '-k' not in args
    assert S["password"] not in str(args) and S["username"] not in str(args)
    url=args[-1]
    app("requests",url)
    if url.startswith("https:"):
        assert '--head' in args and '--resolve' in args
        if S.get("online") or (D/"delivered").exists() and not S.get("post_offline"):
            print("\nCDW:200",end="");sys.exit(0)
        sys.exit(7)
    assert "--resolve" not in args
    if S.get("real_port"):
        # Interpose loopback ONLY in this test shim. Production does not expose
        # --connect-to, proxy, CA, or endpoint override knobs.
        opts=args.copy();opts[opts.index('--interface')+1]='if!lo'
        opts=opts[:-1]+['--connect-to',url.split('/')[2]+':80:127.0.0.1:'+str(S["real_port"]),url]
        r=subprocess.run([S["curl_path"],*opts],input=sys.stdin.buffer.read(),stdout=subprocess.PIPE)
        sys.stdout.buffer.write(r.stdout)
        if url.endswith("/a30.htm") and '--data-binary' in args:(D/"delivered").touch()
        sys.exit(r.returncode)
    if url=="http://1.1.1.1/cdn-cgi/trace":
        if S.get("dead_probe"):sys.exit(28)
        Path(lookup('--dump-header')).write_text('HTTP/1.1 302 Found\r\nLocation: '+S.get("redir","http://172.18.3.3/")+'\r\n')
        Path(lookup('--output')).write_text("safe")
        code=S.get("probe_code",302)
    elif url=="http://172.18.3.3/a41.js":
        Path(lookup('--output')).write_text(S['client'])
        code=200
    elif "--data-binary" in args:
        assert url in ('http://172.18.3.3/0.htm','http://172.18.3.3/a30.htm')
        body=sys.stdin.buffer.read()
        app("posts",body.decode())
        (D/"delivered").touch()
        code=S.get("post_code",200)
    else:
        assert url in ('http://172.18.3.3/','http://172.18.3.3/a30.htm','http://172.18.3.3/0.htm')
        Path(lookup('--output')).write_text(S.get('entry',S['form']) if url.endswith('/') else S['form'])
        Path(lookup('--dump-header')).write_text('Content-Type: text/html; charset='+S.get("charset","UTF-8")+'\r\n')
        code=200
    print("\nCDW:"+str(code),end="")
elif cmd=="sleep":
    pass
else:
    raise Exception(cmd)
'''

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass
    def do_GET(self):
        if self.headers.get("Host") == "1.1.1.1":
            self.send_response(302)
            self.send_header("Location","http://172.18.3.3/")
            self.end_headers(); return
        assert self.headers.get("Host") == "172.18.3.3"
        self.send_response(200); self.send_header("Content-Type","text/html; charset=UTF-8")
        self.send_header("Set-Cookie", "fixture=local-only; Path=/")
        self.end_headers(); self.wfile.write(FORM.encode())
    def do_POST(self):
        self.server.captured = (self.path, self.headers.get("Host"), self.headers.get("Cookie"),
                                self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(302); self.send_header("Location","http://unauthorized.invalid/"); self.end_headers()

class PortalTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)
        mock = self.d/"mock.py"; mock.write_text(MOCK); mock.chmod(0o755)
        for name in ('uci','ubus','jsonfilter','ip','mwan3','curl','ls','sleep'):
            (self.d/name).symlink_to(mock)
    def run_auth(self, mode="login", iface="campus", **kwargs):
        config = dict(campus_iface="campus",f50_iface="mobile",portal_ip="172.18.3.3",
                      username=USER,password=PASSWORD,auto_login="0",enabled="1",form=FORM)
        config.update(kwargs)
        (self.d/"s.json").write_text(json.dumps(config))
        p=subprocess.run(["sh",str(HELPER),mode,iface], env={**os.environ,"CDW_TEST":str(self.d),
                         "PATH":str(self.d)+os.pathsep+os.environ["PATH"]},
                         capture_output=True,timeout=12)
        self.assertNotIn(PASSWORD.encode(), p.stdout+p.stderr)
        self.assertNotIn(USER.encode(), p.stdout+p.stderr)
        return p.returncode
    def got(self,name):
        p=self.d/name
        return p.read_text().splitlines() if p.exists() else []
    def test_existing_auth_no_login_or_secret_read(self):
        self.assertEqual(self.run_auth(online=True),0)
        self.assertFalse(self.got("posts")); self.assertNotIn("password",self.got("reads"))
        self.assertEqual(len(self.got("requests")),1)
    def test_check_does_not_fetch_secret(self):
        self.assertEqual(self.run_auth(mode='check'),10)
        self.assertFalse(self.got("posts")); self.assertNotIn("password",self.got("reads"))
    def test_one_post_encoded(self):
        self.assertEqual(self.run_auth(),0)
        posts=self.got("posts"); self.assertEqual(len(posts),1)
        self.assertEqual(urllib.parse.parse_qs(posts[0]),{'DDDDD':[USER],'upass':[PASSWORD],'0MKKey':['宣州Login']})
    def test_drcom_desktop_login(self):
        entry='<!--Dr.COMWebLoginID_0.htm--><a href="0.htm">PC</a>'
        form=('<script src="a41.js"></script><form name="form1" method="post" action="" onSubmit="return ee()">'
              '<input name="DDDDD"><input type="password" name="upass"><input name="0MKKey"></form>'
              '<form name="f0" method="post" action=""><input name="0MKKey" value="123456"></form>')
        options=dict(entry=entry,form=form,charset='gbk')
        self.assertEqual(self.run_auth(client="ps=0;",**options),11)
        self.assertNotIn("password",self.got("reads"))
        self.assertFalse(self.got("posts"))
        self.assertEqual(self.run_auth(client="ps=1;pid='4';calg='09123456';\r\n",**options),0)
        digest=hashlib.md5(('4'+PASSWORD+'09123456').encode()).hexdigest()
        self.assertEqual(len(self.got("posts")),1)
        self.assertEqual(urllib.parse.parse_qs(self.got("posts")[0],keep_blank_values=True),{
            'DDDDD':[USER],'upass':[digest+'091234564'],'0MKKey':['123456'],
            'R1':['0'],'R2':['1'],'para':['00'],'v6ip':['']})
    def test_probe_timeout_is_not_auth(self):
        self.assertEqual(self.run_auth(dead_probe=True),11);self.assertFalse(self.got("posts"))
    def test_generic_ok_is_not_auth(self):
        self.assertEqual(self.run_auth(probe_code=200),11);self.assertFalse(self.got("posts"))
    def test_ignore_commented_or_inactive_forms(self):
        for wrapper in ('<!-- %s -->', '<textarea>%s</textarea>', '<template>%s</template>'):
            self.assertEqual(self.run_auth(form=wrapper % FORM), 11)
        self.assertFalse(self.got("posts"))
    def test_duplicate_action_cannot_use_page_as_fallback(self):
        form=FORM.replace('action=', 'action="/other" action=')
        self.assertEqual(self.run_auth(redir="http://172.18.3.3/0.htm",form=form),11)
        self.assertFalse(self.got("posts"))
    def test_no_secret_read_with_pending_config(self):
        for cfg in ("campus_dualwan","network"):
            self.assertEqual(self.run_auth(pending=cfg),13)
        self.assertNotIn("password",self.got("reads"))
        self.assertFalse(self.got("posts"))
    def test_no_probe_when_lan_device_unknown(self):
        self.assertEqual(self.run_auth(lan_dev=""),11)
        self.assertFalse(self.got("requests"))
    def test_false_redirect_ignored(self):
        self.assertEqual(self.run_auth(redir='http://172.18.3.3.evil.invalid/'),11)
        self.assertTrue(all('evil' not in u for u in self.got("requests")))
        self.assertFalse(self.got("posts"))
    def test_captive_query_discarded(self):
        self.assertEqual(self.run_auth(redir='http://172.18.3.3/0.htm?wlanuserip=10.4.0.6&next=http://invalid.local/'),0)
        self.assertTrue(all('wlanuserip' not in u for u in self.got("requests")))
        self.assertEqual(len(self.got("posts")),1)
    def test_multiple_locations_not_followed(self):
        self.assertEqual(self.run_auth(redir='http://172.18.3.3/?x=1\r\nLocation: http://invalid.local/'),11)
        self.assertFalse(self.got("posts"))
    def test_injected_form_action_never_posts(self):
        self.assertEqual(self.run_auth(form=FORM.replace('/a30.htm','//192.168.0.1/a30.htm')),11)
        self.assertFalse(self.got('posts'))
    def test_fields_on_different_form_do_not_count(self):
        self.assertEqual(self.run_auth(form=FORM.replace('<INPUT type=password','</form><form method=post action="/a30.htm"><INPUT type=password')),11)
        self.assertFalse(self.got('posts'))
    def test_script_markup_is_not_a_form(self):
        self.assertEqual(self.run_auth(form='<script>let s=\''+FORM+"';</script>"),11)
        self.assertFalse(self.got('posts'))
    def test_utf8_credentials_and_legacy_refusal(self):
        self.assertEqual(self.run_auth(password='测试+%'),0)
        self.assertEqual(urllib.parse.parse_qs(self.got("posts")[0])['upass'],['测试+%'])
    def test_gbk_refuses_unsupported_nonascii_credential(self):
        self.assertEqual(self.run_auth(password='测试+%',charset='gbk'),13)
        self.assertFalse(self.got("posts"))
    def test_one_matching_form_only(self):
        self.assertEqual(self.run_auth(form=FORM+FORM),11);self.assertFalse(self.got('posts'))
    def test_legacy_gbk_form(self):
        self.assertEqual(self.run_auth(charset="GB2312"),0)
        self.assertEqual(urllib.parse.parse_qs(self.got("posts")[0],encoding='gbk')['0MKKey'],['宣州Login'])
    def test_reject_insecure_credential_storage(self):
        self.assertEqual(self.run_auth(perms="-rw-r--r-- 1 0 0 42 Dec 25 12:00 /etc/config/campus_dualwan"),13)
        self.assertNotIn("password",self.got("reads"));self.assertFalse(self.got('posts'))
    def test_binding_fails_closed(self):
        self.assertEqual(self.run_auth(wrong_route={"172.18.3.3":"eth1"}),11)
        self.assertFalse(self.got("posts"))
    def test_interface_alias(self):
        self.assertEqual(self.run_auth(mobile_dev='wan'),11); self.assertFalse(self.got('requests'))
    def test_mwan_wrapper_zero_exit_without_curl(self):
        self.assertEqual(self.run_auth(mwan_early=True),11);self.assertFalse(self.got('posts'))
    def test_forbidden_iface(self):
        self.assertEqual(self.run_auth(iface='lan'),13);self.assertFalse(self.got('requests'))
    def test_no_public_portal(self):
        self.assertEqual(self.run_auth(portal_ip='8.8.8.8'),13);self.assertFalse(self.got('requests'))
    def test_no_post_when_disabled(self):
        self.assertEqual(self.run_auth(enabled='0'),13);self.assertFalse(self.got('posts'))
    def test_rejected_post_not_retried(self):
        self.assertEqual(self.run_auth(post_code=403),12);self.assertEqual(len(self.got('posts')),1)
    def test_post_response_not_online_evidence(self):
        self.assertEqual(self.run_auth(post_offline=True),14);self.assertEqual(len(self.got('posts')),1)
    @unittest.skipUnless(shutil.which("curl"), "real curl binary not installed")
    def test_real_curl_local_form_cookie_body_and_no_redirect_follow(self):
        with http.server.HTTPServer(('127.0.0.1',0),Handler) as server:
            th=threading.Thread(target=server.serve_forever,daemon=True); th.start()
            try:
                self.assertEqual(self.run_auth(real_port=server.server_port,curl_path=shutil.which("curl")),0)
                path,host,cookie,body=server.captured
                self.assertEqual((path,host,cookie),('/a30.htm','172.18.3.3','fixture=local-only'))
                self.assertEqual(urllib.parse.parse_qs(body.decode()),{'DDDDD':[USER],'upass':[PASSWORD],'0MKKey':['宣州Login']})
            finally:
                server.shutdown();th.join()
if __name__=="__main__":
    unittest.main()
