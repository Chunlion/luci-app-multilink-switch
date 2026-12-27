'use strict';
'require view';
'require rpc';
'require poll';

const api = (method, params) => rpc.declare({
	object: 'campus-dualwan', method: method, params: params || [], reject: true
});
const getConfig = api('get'), getStatus = api('status');
const applyConfig = api('apply', ['config', 'password_action', 'password']), login = api('login');

const modes = [
	['campus', '只走校园网'], ['f50', '只走 F50'],
	['campus_first', '校园网优先，断网切 F50'], ['f50_first', 'F50 优先，断网切校园网'],
	['balance', '按权重均衡分配新连接']
];

function el(tag, attrs, ...children) {
	const n = document.createElement(tag);
	Object.keys(attrs || {}).forEach(k => n.setAttribute(k, attrs[k]));
	children.forEach(c => {
		if (c != null) n.appendChild(c.nodeType ? c : document.createTextNode(String(c)));
	});
	return n;
}
function sel(id, choices, value) {
	const n = el('select', { id: 'cdw-' + id });
	for (const c of choices) n.appendChild(el('option', {value: c[0]}, c[1]));
	n.value = value || '';
	return n;
}
function field(name, n, hint) {
	const hintId = hint ? n.id + '-hint' : null;
	if (hintId) n.setAttribute('aria-describedby', hintId);
	return el('div', {class:'cdw-field'}, el('label', {for:n.id}, name), n,
		hint ? el('small', {id:hintId}, hint) : null);
}
function input(id, type, value, attrs) {
	const n = el('input', Object.assign({type: type, id:'cdw-' + id}, attrs || {}));
	if (type === 'checkbox') n.checked = value === true || value === '1' || value === 1;
	else n.value = value == null ? '' : String(value);
	return n;
}
function block(title, ...children) {
	return el('section', {class:'cdw-block'}, el('h3', {}, title), ...children);
}

return view.extend({
	load() {
		const config = L.hasViewPermission() === true ? getConfig().catch(() => null) : Promise.resolve(null);
		return Promise.all([config, getStatus().catch(() => null)]);
	},
	handleSaveApply: null, handleSave: null, handleReset: null,

	render(data) {
		const loaded = data[0];
		const ro = L.hasViewPermission() !== true;
		if (!ro && (!loaded || !loaded.config || !Array.isArray(loaded.interfaces)))
			return el('p', {class:'alert-message error'}, '未能读取双线路设置。请确认插件和 rpcd 已加载。');
		const c = ro ? {} : loaded.config, names = ro ? [] : loaded.interfaces.filter(s => typeof s === 'string');
		const controls = {}, states = {};
		let busy = false, dirty = false, revision = 0;
		const root = el('div', {class:'cdw'},
			el('link', {rel:'stylesheet', href:L.resource('view/campus-dualwan.css')}),
			el('h1', {}, '校园网与 F50'),
			el('p', {}, '设备始终连同一个 Wi-Fi。这里切换的是上网出口，不会修改 Wi-Fi 名称和密码。'));
		const statusLine = el('p', {class:'cdw-note'});
		const note = el('p', {id:'cdw-message', role:'status', 'aria-live':'polite', tabindex:'-1', class:'cdw-msg'});
		const grid = el('div', {class:'cdw-grid'});
		for (const [k,label] of [['v4','IPv4 策略状态'],['v6','IPv6 策略状态'],['auth','校园网认证']]) {
			states[k] = el('strong', {}, '待查询');
			grid.appendChild(el('div', {class:'cdw-stat'}, el('small', {}, label), states[k]));
		}
		function show(s) {
			const failed = !s || s.ok === false;
			Object.keys(states).forEach(k => {
				states[k].textContent = failed ? '未知' : ((typeof s[k] === 'string' && s[k]) || '未知');
			});
			statusLine.textContent = failed ?
				(s && s.error ? '状态读取失败：' + s.error + '（不代表线路断网）' : '状态读取失败，不代表线路断网。') :
				[s.detail,s.updated].filter(v => typeof v === 'string' && v).join(' · ') || '已读取状态；实际单连接出口请以线路诊断为准。';
		}
		let refreshPending = false;
		function refresh() {
			if (busy || refreshPending || (typeof document !== 'undefined' && document.hidden)) return Promise.resolve();
			const n = ++revision;
			refreshPending = true;
			return getStatus().then(s => { if (n === revision) show(s); })
				.catch(() => { if (n === revision) show(null); })
				.finally(() => { refreshPending = false; });
		}
		show(data[1]);
		root.appendChild(block('当前状态', grid, statusLine));
		if (ro) { root.appendChild(el('p',{},'当前账号仅可查看状态。')); poll.add(refresh, 10); return root; }
		const form = el('form', {autocomplete:'off'});
		const box = el('fieldset', {class:'cdw-box'});
		['enabled','auto_login'].forEach(k => { controls[k] = input(k,'checkbox',c[k]); });
		controls.mode4 = sel('mode4',modes,c.mode4);
		controls.mode6 = sel('mode6',[['disabled','阻止受管 LAN 使用 IPv6 外网']].concat(modes),c.mode6);
		const mkIf = (k, empty) => {
			let list = names.map(name => [name,name]);
			if (c[k] && names.indexOf(c[k]) < 0) list.push([c[k], c[k] + '（当前不可选）']);
			return (controls[k] = sel(k,[['',empty]].concat(list),c[k]));
		};
		controls.campus_weight = input('campus_weight','number', c.campus_weight || 1, {min:'1',max:'100',step:'1'});
		controls.f50_weight = input('f50_weight','number', c.f50_weight || 1, {min:'1',max:'100',step:'1'});
		const weights = el('div',{class:'cdw-grid'},
			field('校园网权重', controls.campus_weight), field('F50 权重', controls.f50_weight));
		const toggleRow = (n,title) => el('label',{class:'cdw-toggle', for:n.id},n,title);
		box.appendChild(block('出口策略', toggleRow(controls.enabled,'启用双线路管理'),
			el('div',{class:'cdw-grid'},field('IPv4 出口',controls.mode4),field('IPv6 出口',controls.mode6)),
			weights, el('p',{class:'cdw-note'},'按连接分配，不会叠加单次下载的带宽。切换公网 IP 后，已有连接可能需要重连；选用 F50 会消耗其流量。')));
		box.appendChild(block('线路接口', el('p',{class:'cdw-note'},'选网络 → 接口里已有的上联网口，不要选 LAN。IPv6 单线需要可用的 LAN 委派前缀或已配置 NAT66；IPv6 主备与均衡要求两条上联已有 NAT66 及各自默认路由。插件不会替你打开 NAT66。'),
			el('div',{class:'cdw-grid'},field('校园网 IPv4 接口',mkIf('campus_iface','选择校园网接口')),
				field('F50 IPv4 接口',mkIf('f50_iface','选择 USB 上联接口')),
				field('校园网 IPv6 接口',mkIf('campus_v6','未指定')),
				field('F50 IPv6 接口',mkIf('f50_v6','未指定')))));
		controls.portal_ip = input('portal_ip','text',c.portal_ip || '172.18.3.3',{maxlength:'15',inputmode:'decimal'});
		controls.username = input('username','text',c.username,{maxlength:'128',autocomplete:'off'});
		controls.interval = input('interval','number',c.interval || 30,{min:'30',max:'3600',step:'1'});
		const pw = input('password','password','',{maxlength:'256',autocomplete:'new-password',
			placeholder:c.has_password ? '已保存；留空不修改' : '未设置'});
		const forget = input('forget','checkbox',false);
		const loginButton = el('button', {class:'cbi-button cbi-button-action',type:'button'},'立即检查并认证');
		loginButton.setAttribute('aria-describedby', 'cdw-message');
		box.appendChild(block('校园网认证', toggleRow(controls.auto_login,'确认会话过期时，使用保存的账号重新登录'),
			el('div',{class:'cdw-grid'}, field('认证服务器 IPv4',controls.portal_ip),
				field('检查间隔（秒）',controls.interval), field('校园网账号',controls.username),field('密码',pw)),
			toggleRow(forget,'清除已保存的密码'), el('p',{class:'cdw-note'},
				'密码只保存在路由器上，不会回显。请在可信网络或 HTTPS 下管理路由器；校园网现有 HTTP 认证会在校园网段明文传输密码。'),loginButton));
		const save = el('button',{class:'cbi-button cbi-button-positive',type:'submit'},'保存并应用');
		box.appendChild(el('div',{class:'cdw-footer'}, save));
		form.appendChild(box); root.appendChild(form); root.appendChild(note);
		function notify(t, failed) {
			note.textContent = t;
			note.className = failed ? 'cdw-msg alert-message warning' : 'cdw-msg';
			if (failed) note.focus();
		}
		function sync() {
			box.disabled = busy || ro;
			root.setAttribute('aria-busy', busy ? 'true' : 'false');
			const balancing = [controls.mode4.value, controls.mode6.value].includes('balance');
			weights.hidden = !balancing;
			weights.setAttribute('aria-hidden', balancing ? 'false' : 'true');
			pw.disabled = forget.checked;
			if (forget.checked) pw.value = '';
			loginButton.disabled = dirty || !controls.enabled.checked || !controls.campus_iface.value ||
				!controls.f50_iface.value || controls.campus_iface.value === controls.f50_iface.value;
			save.disabled = !dirty;
		}

		const changed = () => { dirty = true; sync(); };
		form.addEventListener('change', changed); form.addEventListener('input', changed);
		loginButton.addEventListener('click', async () => {
			if (ro || busy || dirty || loginButton.disabled) return;
			busy = true; loginButton.textContent = '认证请求中…'; sync();
			try { const res = await login(); notify(res.message || '请查看认证状态。', !res.ok); await refresh(); }
			catch (_) { notify('未收到认证请求的结果，请先核对状态。', true); }
			finally { loginButton.textContent = '立即检查并认证'; busy = false; sync(); }
		});
		form.addEventListener('submit', async e => {
			e.preventDefault(); if (busy || ro || !dirty) return;
			const cfg = {};
			for (const k of Object.keys(controls)) {
				const n = controls[k];
				cfg[k] = n.type === 'checkbox' ? n.checked : n.type === 'number' ? Number(n.value) : n.value;
			}
			const action = forget.checked ? 'clear' : pw.value ? 'set' : 'keep';
			busy = true; save.textContent = '应用中…'; sync();
			try {
				const res = await applyConfig(cfg, action, pw.value);
				if (!res || !res.ok) { notify((res && res.message) || '保存失败，未确认应用。',true); return; }
				if (action !== 'keep') c.has_password = action === 'set';
				c.enabled = cfg.enabled; pw.value = ''; forget.checked = false; dirty = false;
				pw.placeholder = c.has_password ? '已保存；留空不修改' : '未设置';
				notify(res.message || '已应用。',false); await refresh();
			} catch (_) { notify('未收到路由器确认；请刷新页面，核对已保存的设置后再试。', true); }
			finally { save.textContent = '保存并应用'; busy = false; sync(); }
		});
		sync();
		poll.add(refresh, 10);
		return root;
	}
});
