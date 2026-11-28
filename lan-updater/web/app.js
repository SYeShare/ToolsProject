/* LAN Updater · 前端逻辑 */
(() => {
'use strict';

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));

const state = {
  sys: null,
  config: null,
  devices: [],
  scan: null,
  scanPolling: false,
  manifest: null,
  session: null,
  selectedFiles: new Set(),
  expanded: new Set(),
  collapsed: new Set(),
  devChecked: new Set(),
  probeResult: new Map(),
  pick: new Set(),
  channel: 'smb',
  job: null,
  jobPolling: false,
  logLines: [],
  browsePath: '',
  remote: null,
  newDevId: null,
};

const TITLES = {
  devices: ['设备', '扫描局域网，把要更新的机器加入清单'],
  content: ['更新内容', '扫描源目录并勾选这次要下发的文件'],
  run: ['执行', '选择设备与通道，开始下发并观察进度'],
  history: ['记录', '查看历史任务的执行结果与日志'],
};

/* ---------------- 基础工具 ---------------- */
async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  let data = null;
  try { data = await res.json(); } catch (e) { data = { ok: false, error: 'HTTP ' + res.status }; }
  if (!res.ok || data.ok === false) throw new Error(data.error || ('HTTP ' + res.status));
  return data.data !== undefined ? data.data : data;
}

function toast(msg, kind = '') {
  const el = document.createElement('div');
  el.className = 'toast ' + kind;
  el.textContent = msg;
  $('#toastWrap').appendChild(el);
  setTimeout(() => { el.style.opacity = '0'; el.style.transition = 'opacity .25s'; }, 3200);
  setTimeout(() => el.remove(), 3600);
}

function fmtSize(n) {
  if (!n && n !== 0) return '-';
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  let v = n, i = 0;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return (i === 0 ? v.toFixed(0) : v.toFixed(1)) + ' ' + u[i];
}

function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[c]));
}

/* ---------------- 导航 ---------------- */
function go(step) {
  $$('.nav-item').forEach(b => b.classList.toggle('active', b.dataset.step === step));
  $$('.view').forEach(v => v.classList.toggle('active', v.id === 'view-' + step));
  const [t, h] = TITLES[step] || ['', ''];
  $('#viewTitle').textContent = t;
  $('#viewHint').textContent = h;
  if (step === 'run') renderRun();
  if (step === 'history') loadJobs();
}

$$('.nav-item').forEach(b => b.onclick = () => go(b.dataset.step));

/* ---------------- 初始化 ---------------- */
async function boot() {
  if (localStorage.getItem('theme') === 'dark') document.body.classList.add('dark');
  try {
    const [sys, cfg, devs, mf, sess] = await Promise.all([
      api('/api/sys'), api('/api/config'), api('/api/devices'),
      api('/api/manifest'), api('/api/session').catch(() => null),
    ]);
    state.sys = sys;
    state.config = cfg;
    state.devices = devs;
    state.manifest = mf;
    state.session = sess || null;
    $('#pillNet').textContent = (sys.ips && sys.ips[0] ? sys.ips[0] : '-') + ':' + sys.port;
    $('#brandAddr').textContent = (sys.ips && sys.ips[0] ? sys.ips[0] : '127.0.0.1') + ':' + sys.port;
    $('#verText').textContent = 'v' + sys.version;
    $('#verText').title = [
      sys.displayName || '',
      sys.builtAt ? '构建 ' + sys.builtAt.replace('T', ' ').slice(0, 16) : '开发模式',
      sys.treeHash ? '指纹 ' + sys.treeHash : '',
    ].filter(Boolean).join(' · ');
    $('#scanCidr').value = cfg.scan_cidr || sys.guess_cidr;
    $('#sourceDir').value = (sess && sess.source_dir) || cfg.source_dir || '';
    $('#excludeInput').value = (cfg.exclude || []).join(', ');
    $('#targetOverride').placeholder = cfg.default_target || 'D:\\App';
    restoreSession(sess);
    updateRunHint();
    renderDevices();
    if (mf) { adoptManifest(mf); }
    bindEvents();
    // 刷新页面后恢复最近任务（10 分钟内，或仍在执行中）
    try {
      const jobs = await api('/api/jobs');
      if (jobs.length) {
        const j = jobs[0];
        const active = ['running', 'awaiting', 'pending'].includes(j.status);
        const fresh = (Date.now() / 1000 - (j.created_ts || 0)) < 600;
        if (active || fresh) {
          state.job = await api('/api/jobs/' + j.id);
          (state.job.items || []).forEach(i => state.pick.add(i.device_id));
          if (active) startJobPolling();
          const log = await api('/api/jobs/' + j.id + '/log?n=200');
          renderLog(log.lines || []);
        }
      }
    } catch (e) { /* 无历史任务 */ }
    const h = (location.hash || '').replace('#', '');
    if (TITLES[h]) go(h);
    // 深链接：?open=remote[&device=<id>] 直接打开目标机目录浏览
    const qs = new URLSearchParams(location.search);
    if (qs.get('open') === 'remote') setTimeout(() => openRemote(qs.get('device') || ''), 500);
    window.addEventListener('hashchange', () => {
      const s = (location.hash || '').replace('#', '');
      if (TITLES[s]) go(s);
    });
  } catch (e) {
    toast('初始化失败：' + e.message, 'err');
  }
}

/* ---------------- 步骤 1：设备 ---------------- */
async function doScan() {
  const cidr = $('#scanCidr').value.trim();
  if (!cidr) return toast('请填写网段', 'warn');
  try {
    await api('/api/scan', { method: 'POST', body: { cidr } });
    $('#scanBar').classList.remove('hidden');
    $('#scanResult').classList.add('hidden');
    $('#scanEmpty').classList.add('hidden');
    state.scanPolling = true;
    pollScan();
  } catch (e) {
    toast('扫描失败：' + e.message, 'err');
  }
}

async function pollScan() {
  if (!state.scanPolling) return;
  try {
    const st = await api('/api/scan/status');
    state.scan = st;
    $('#scanFill').style.width = (st.percent || 0) + '%';
    $('#scanText').textContent = st.running
      ? `扫描中 ${st.done}/${st.total}　已发现 ${st.found.length} 台　${st.elapsed || 0}s`
      : `完成 ${st.done}/${st.total}　在线 ${st.found.length} 台　用时 ${st.elapsed || 0}s`;
    if (st.found && st.found.length) {
      $('#scanResult').classList.remove('hidden');
      $('#scanEmpty').classList.add('hidden');
      renderScanTable(st.found);
    }
    if (st.running) {
      setTimeout(pollScan, 600);
    } else {
      state.scanPolling = false;
      if (st.error) toast('扫描出错：' + st.error, 'err');
    }
  } catch (e) {
    state.scanPolling = false;
  }
}

function renderScanTable(found) {
  const known = new Set(state.devices.map(d => d.ip));
  const arpOnly = found.filter(f => f.via === 'arp').length;
  $('#scanSummary').textContent = `在线 ${found.length} 台`
    + (arpOnly ? `（其中 ${arpOnly} 台仅 ARP 发现，端口未响应）` : '')
    + `，${found.filter(f => !known.has(f.ip) && !f.in_list).length} 台未加入清单`;
  const rows = found.map(f => {
    const inList = known.has(f.ip);
    const viaArp = f.via === 'arp';
    const ports = (f.ports || []).join(', ') || (viaArp ? '仅 ARP' : '-');
    const stateTag = inList
      ? '<span class="tag ok">已加入</span>'
      : (viaArp ? '<span class="tag warn">待确认</span>' : '<span class="tag blue">可加入</span>');
    return `<tr>
      <td><input type="checkbox" data-scan-ip="${esc(f.ip)}" ${inList ? 'disabled' : ''}></td>
      <td class="mono">${esc(f.ip)}</td>
      <td>${esc(f.hostname || '-')}</td>
      <td class="mono" style="color:var(--text-3)">${esc(ports)}</td>
      <td>${stateTag}</td>
    </tr>`;
  }).join('');
  $('#scanTable tbody').innerHTML = rows || '<tr><td colspan="5" class="muted" style="padding:16px;text-align:center">没有发现在线设备</td></tr>';
}

async function importScan() {
  const picks = $$('#scanTable tbody input[data-scan-ip]:checked').map(i => i.dataset.scanIp);
  if (!picks.length) return toast('先勾选要加入的设备', 'warn');
  const found = (state.scan && state.scan.found) || [];
  const devices = picks.map(ip => {
    const f = found.find(x => x.ip === ip) || {};
    return { ip, name: f.hostname || ip, group: '' };
  });
  try {
    const r = await api('/api/devices/bulk', { method: 'POST', body: { devices } });
    toast(`已加入 ${r.added.length} 台`, 'ok');
    await loadDevices();
    renderScanTable(found);
  } catch (e) { toast('加入失败：' + e.message, 'err'); }
}

async function loadDevices() {
  state.devices = await api('/api/devices');
  renderDevices();
}

function renderDevices() {
  const devs = state.devices;
  $('#devCount').textContent = devs.length;
  $('#badgeDevices').textContent = devs.length;
  $('#devEmpty').classList.toggle('hidden', devs.length > 0);
  $('#btnRefreshOnline').disabled = devs.length === 0;

  const rows = devs.map(d => {
    const online = d.online === true;
    const known = d.checked_at ? (online ? 'online' : 'offline') : 'unknown';
    let stTag = known === 'online' ? '<span class="dot on">在线</span>'
      : known === 'offline' ? '<span class="dot off">离线</span>'
      : '<span class="dot off">未知</span>';
    const pr = state.probeResult.get(d.id);
    if (pr) stTag = pr.ok
      ? `<span class="tag ok" title="${esc(pr.msg)}">可写</span>`
      : `<span class="tag err" title="${esc(pr.msg)}">不可写</span>`;
    return `<tr data-id="${esc(d.id)}" class="${known === 'offline' ? 'offline' : ''}">
      <td><input type="checkbox" data-dev-chk="${esc(d.id)}" ${state.devChecked.has(d.id) ? 'checked' : ''}></td>
      <td><input type="checkbox" data-dev-en="${esc(d.id)}" ${d.enabled !== false ? 'checked' : ''}></td>
      <td><input class="cell-input" data-field="name" value="${esc(d.name || '')}" placeholder="未命名"></td>
      <td><input class="cell-input mono" data-field="ip" value="${esc(d.ip || '')}"></td>
      <td><input class="cell-input" data-field="group" value="${esc(d.group || '')}" placeholder="—"></td>
      <td><input class="cell-input mono" data-field="target_root" value="${esc(d.target_root || '')}" placeholder="D:\\App"></td>
      <td><input class="cell-input mono" data-field="smb_share" value="${esc(d.smb_share || '')}" placeholder="自动"></td>
      <td>${stTag}</td>
      <td class="nowrap">
        <button class="icon-btn" data-probe="${esc(d.id)}" title="测试目标目录是否可写">测</button>
        <button class="icon-btn" data-del="${esc(d.id)}" title="删除">✕</button>
      </td>
    </tr>`;
  }).join('');
  $('#devTable tbody').innerHTML = rows;
  updatePickSummary();
}

async function saveDevice(id, field, value) {
  const d = state.devices.find(x => x.id === id);
  if (!d) return;
  try {
    const upd = await api('/api/devices', { method: 'POST', body: { id, ip: d.ip, [field]: value } });
    Object.assign(d, upd);
    if (field === 'ip') renderDevices();
  } catch (e) { toast('保存失败：' + e.message, 'err'); }
}

async function deleteDevice(id) {
  if (!confirm('确定从清单中删除这台设备？')) return;
  try {
    await api('/api/devices/' + id, { method: 'DELETE' });
    state.devChecked.delete(id);
    await loadDevices();
    toast('已删除', 'ok');
  } catch (e) { toast('删除失败：' + e.message, 'err'); }
}

async function probeDevice(id) {
  const d = state.devices.find(x => x.id === id);
  if (!d) return;
  toast(`正在测试 ${d.ip} 的目标目录…`);
  try {
    const r = await api(`/api/devices/${id}/probe`);
    const msg = r.writable
      ? `${r.unc} 可写（${r.elapsed_ms} ms）`
      : `${r.unc} 不可写：${r.error}`;
    state.probeResult.set(id, { ok: !!r.writable, msg });
    renderDevices();
    toast(msg, r.writable ? 'ok' : 'err');
  } catch (e) {
    state.probeResult.set(id, { ok: false, msg: e.message });
    renderDevices();
    toast('测试失败：' + e.message, 'err');
  }
}

async function refreshOnline() {
  const btn = $('#btnRefreshOnline');
  btn.disabled = true;
  btn.innerHTML = '<span class="spin"></span> 检测中';
  try {
    state.devices = await api('/api/devices/refresh', { method: 'POST', body: {} });
    renderDevices();
    const on = state.devices.filter(d => d.online).length;
    toast(`在线 ${on} / ${state.devices.length}`, 'ok');
  } catch (e) { toast('刷新失败：' + e.message, 'err'); }
  btn.disabled = false;
  btn.textContent = '刷新状态';
}

/* ---------------- 步骤 2：更新内容 ---------------- */
function selKey(mf) {
  return 'sel:' + ((mf && mf.source_dir) || '');
}

/* ---- 会话：记住上次的源目录/勾选/通道/选项 ---- */
function restoreSession(sess) {
  if (!sess) return;
  if (sess.target) $('#targetOverride').value = sess.target;
  if (typeof sess.skip_same === 'boolean') $('#optSkipSame').checked = sess.skip_same;
  if (typeof sess.backup === 'boolean') $('#optBackup').checked = sess.backup;
  if (sess.channel === 'smb' || sess.channel === 'http') {
    state.channel = sess.channel;
    $$('#channelSeg .seg-item').forEach(x => x.classList.toggle('active', x.dataset.ch === sess.channel));
    updateRunHint();
  }
  const exist = new Set(state.devices.map(d => d.id));
  (sess.device_ids || []).forEach(id => { if (exist.has(id)) state.pick.add(id); });
}

function collectSession() {
  return {
    source_dir: (state.manifest && state.manifest.source_dir) || $('#sourceDir').value.trim() || '',
    files: Array.from(state.selectedFiles),
    device_ids: Array.from(state.pick),
    channel: state.channel,
    target: $('#targetOverride').value.trim(),
    skip_same: $('#optSkipSame').checked,
    backup: $('#optBackup').checked,
  };
}

/* 执行页提示：把「当前用哪个身份连」说清楚，凭据留空是最容易踩的地方 */
function updateRunHint() {
  const el = $('#runHint');
  if (!el) return;
  if (state.channel === 'smb') {
    const user = (state.config && state.config.smb_user) || '';
    el.textContent = 'SMB 直写：把文件写到 \\\\目标IP\\盘符$\\目录。'
      + (user
        ? `当前使用凭据「${user}」连接。`
        : '当前使用中心机登录账号「' + (state.sys.hostname || '本机') + '」的身份连接，目标机上必须有同名且同密码的账号。')
      + ' 需要目标机开启管理共享、该账号有密码并在 Administrators 组；凭据在右上角「设置」里填。';
  } else {
    el.textContent = 'HTTP 拉取：中心机只提供下载，需在目标设备上运行 pull.ps1 完成下载与校验。空密码目标机也能用这条通道。';
  }
}

function saveSessionSoon() {
  clearTimeout(saveSessionSoon._t);
  saveSessionSoon._t = setTimeout(() => {
    api('/api/session', { method: 'POST', body: collectSession() }).catch(() => {});
  }, 900);
}

async function saveSessionNow() {
  clearTimeout(saveSessionSoon._t);
  try { await api('/api/session', { method: 'POST', body: collectSession() }); } catch (e) { /* 忽略 */ }
}

function saveSelection() {
  const mf = state.manifest;
  if (!mf) return;
  try {
    const arr = Array.from(state.selectedFiles);
    localStorage.setItem(selKey(mf), JSON.stringify(arr.slice(0, 20000)));
  } catch (e) { /* 超出配额忽略 */ }
}

function loadSelection(mf) {
  try {
    const raw = localStorage.getItem(selKey(mf));
    if (!raw) return null;
    const arr = JSON.parse(raw);
    return Array.isArray(arr) ? arr : null;
  } catch (e) { return null; }
}

function adoptManifest(mf) {
  state.manifest = mf;
  const files = mf.files || [];
  $('#fileCount').textContent = files.length;
  $('#badgeFiles').textContent = files.length;
  $('#treeSummary').textContent = `${files.length} 个文件 · ${fmtSize(mf.total_size)} · 扫描于 ${mf.built_at}`;
  const exist = new Set(files.map(f => f.rel));
  // 清掉已不存在的选择
  Array.from(state.selectedFiles).forEach(r => { if (!exist.has(r)) state.selectedFiles.delete(r); });
  if (!state.selectedFiles.size) {
    // 优先用服务端记住的上次选择（同一源目录），其次浏览器本地，最后全选
    const s = state.session;
    let saved = null;
    if (s && s.source_dir && s.source_dir === mf.source_dir && Array.isArray(s.files) && s.files.length) {
      saved = s.files;
    } else {
      saved = loadSelection(mf);
    }
    if (saved && saved.length) {
      saved.forEach(r => { if (exist.has(r)) state.selectedFiles.add(r); });
    }
    if (!state.selectedFiles.size) files.forEach(f => state.selectedFiles.add(f.rel));
  }
  renderTree();
}

async function buildManifest() {
  const dir = $('#sourceDir').value.trim();
  if (!dir) return toast('先填源目录', 'warn');
  const exclude = $('#excludeInput').value.split(',').map(s => s.trim()).filter(Boolean);
  $('#buildBar').classList.remove('hidden');
  $('#buildFill').style.width = '2%';
  $('#buildText').textContent = '正在枚举…';
  $('#btnBuild').disabled = true;
  pollBuild();
  try {
    const mf = await api('/api/manifest/build', { method: 'POST', body: { source_dir: dir, exclude } });
    state.selectedFiles.clear();
    state.session = null;   // 换了源目录，不再沿用上次的文件勾选
    adoptManifest(mf);
    saveSessionSoon();
    toast(`清单已生成：${mf.count} 个文件`, 'ok');
  } catch (e) {
    toast('生成失败：' + e.message, 'err');
  }
  $('#btnBuild').disabled = false;
  $('#buildBar').classList.add('hidden');
}

async function pollBuild() {
  try {
    const p = await api('/api/manifest/progress');
    if (!p.building) return;
    const pct = p.total ? Math.round(p.done * 100 / p.total) : 5;
    $('#buildFill').style.width = Math.max(2, pct) + '%';
    $('#buildText').textContent = `${p.message} ${p.done}/${p.total}`;
    setTimeout(pollBuild, 400);
  } catch (e) { /* 忽略 */ }
}

function buildTree(files) {
  const root = { name: '', dirs: new Map(), files: [], size: 0, count: 0 };
  for (const f of files) {
    const parts = f.rel.split('/');
    let node = root;
    for (let i = 0; i < parts.length - 1; i++) {
      const key = parts[i];
      if (!node.dirs.has(key)) node.dirs.set(key, { name: key, dirs: new Map(), files: [], size: 0, count: 0 });
      node = node.dirs.get(key);
    }
    node.files.push(f);
  }
  const calc = (node) => {
    let size = node.files.reduce((a, f) => a + (f.size || 0), 0);
    let count = node.files.length;
    node.dirs.forEach(c => { calc(c); size += c.size; count += c.count; });
    node.size = size; node.count = count;
    return node;
  };
  calc(root);
  return root;
}

function renderTree() {
  const wrap = $('#treeWrap');
  const mf = state.manifest;
  if (!mf || !mf.files || !mf.files.length) {
    wrap.innerHTML = '<div class="empty">点「扫描生成清单」后这里会列出源目录下的所有文件</div>';
    updateSelSummary();
    return;
  }
  const keyword = ($('#fileSearch').value || '').trim().toLowerCase();
  const files = keyword ? mf.files.filter(f => f.rel.toLowerCase().includes(keyword)) : mf.files;
  const root = buildTree(files);

  const html = [];
  html.push('<div class="tree">');
  const walk = (node, depth, path) => {
    const pad = 14 + depth * 14;
    const dirs = Array.from(node.dirs.values()).sort((a, b) => a.name.localeCompare(b.name));
    const fs = node.files.slice().sort((a, b) => a.rel.localeCompare(b.rel));
    for (const d of dirs) {
      const p = path ? path + '/' + d.name : d.name;
      const open = keyword ? true
        : (state.expanded.has(p) ? true : (state.collapsed.has(p) ? false : depth <= 1));
      const selCount = countSelected(d);
      html.push(`<div class="tnode">
        <div class="trow" style="padding-left:${pad}px" data-dir="${esc(p)}">
          <span class="twist ${open ? 'open' : ''}">▶</span>
          <input type="checkbox" data-dir-check="${esc(p)}" ${selCount === d.count && d.count ? 'checked' : ''}>
          <span class="tname"><span class="dname">${esc(d.name)}</span><span class="muted" style="margin-left:6px">${d.count}</span></span>
          <span class="tsize">${fmtSize(d.size)}</span>
          <span class="tkind"></span>
        </div>
        <div class="tkids ${open ? 'open' : ''}" data-kids="${esc(p)}">`);
      walk(d, depth + 1, p);
      html.push('</div></div>');
    }
    for (const f of fs) {
      const checked = state.selectedFiles.has(f.rel);
      const ext = (f.ext || '').replace('.', '') || 'file';
      html.push(`<div class="trow" style="padding-left:${pad}px" data-file="${esc(f.rel)}">
        <span class="twist"></span>
        <input type="checkbox" data-file-check="${esc(f.rel)}" ${checked ? 'checked' : ''}>
        <span class="tname"><span class="fname">${esc(f.rel.split('/').pop())}</span></span>
        <span class="tsize">${fmtSize(f.size)}</span>
        <span class="tkind"><span class="tag">${esc(ext)}</span></span>
      </div>`);
    }
  };
  walk(root, 0, '');
  html.push('</div>');
  wrap.innerHTML = html.join('');

  // 恢复半选状态
  $$('input[data-dir-check]', wrap).forEach(cb => {
    const p = cb.dataset.dirCheck;
    const node = findNode(root, p);
    if (!node) return;
    const sel = countSelected(node);
    cb.indeterminate = sel > 0 && sel < node.count;
  });
  updateSelSummary();
}

function findNode(root, path) {
  let node = root;
  for (const part of path.split('/')) {
    if (!node.dirs.has(part)) return null;
    node = node.dirs.get(part);
  }
  return node;
}

function collectFiles(node, out = []) {
  node.files.forEach(f => out.push(f.rel));
  node.dirs.forEach(d => collectFiles(d, out));
  return out;
}

function countSelected(node) {
  let n = 0;
  node.files.forEach(f => { if (state.selectedFiles.has(f.rel)) n++; });
  node.dirs.forEach(d => { n += countSelected(d); });
  return n;
}

function updateSelSummary() {
  const mf = state.manifest;
  if (!mf) return;
  const map = new Map((mf.files || []).map(f => [f.rel, f]));
  let size = 0, n = 0;
  state.selectedFiles.forEach(r => { const f = map.get(r); if (f) { size += f.size || 0; n++; } });
  $('#selSummary').textContent = `已选 ${n} 个 · ${fmtSize(size)}`;
  $('#badgeFiles').textContent = n;
  clearTimeout(updateSelSummary._t);
  updateSelSummary._t = setTimeout(() => { saveSelection(); saveSessionSoon(); }, 600);
}

/* ---------------- 步骤 3：执行 ---------------- */
function renderRun() {
  const box = $('#devPicker');
  if (!state.devices.length) {
    box.innerHTML = '<div class="empty sm">设备清单为空</div>';
  } else {
    box.innerHTML = state.devices.map(d => `
      <label class="dev-pick-row ${d.online === false ? 'offline' : ''}">
        <input type="checkbox" data-pick="${esc(d.id)}" ${state.pick.has(d.id) ? 'checked' : ''}>
        <span>${esc(d.name || d.ip)}</span>
        <span class="ip">${esc(d.ip)}</span>
      </label>`).join('');
  }
  updatePickSummary();
  renderJob();
}

function updatePickSummary() {
  const n = state.pick.size;
  const total = Array.from(state.pick).reduce((a, id) => {
    const d = state.devices.find(x => x.id === id);
    return a + 0;
  }, 0);
  const sel = $('#pickSummary');
  if (sel) sel.textContent = `已选 ${n} 台`;
  const sum = $('#selSummary');
  if (sum) updateSelSummary();
  $('#badgeDevices').textContent = state.devices.length;
}

function renderJob() {
  const job = state.job;
  const fill = $('#jobFill');
  const statText = $('#jobStatText');
  const byteText = $('#jobByteText');
  const devBox = $('#devProgress');
  if (!job) {
    fill.style.width = '0%';
    fill.className = 'progress-fill';
    statText.textContent = '等待开始';
    byteText.textContent = '';
    devBox.innerHTML = '<div class="empty sm">还没有进行中的任务</div>';
    $('#jobIdText').textContent = '—';
    $('#pillJob').textContent = '空闲';
    $('#pillJob').classList.remove('live');
    $('#btnCancelJob').disabled = true;
    return;
  }
  const st = job.stats || {};
  const pct = st.percent || 0;
  fill.style.width = pct + '%';
  fill.className = 'progress-fill' + (job.status === 'done' ? ' ok' : (st.failed ? ' err' : ''));
  const statusMap = {
    pending: '等待中', running: '执行中', done: '已完成', partial: '部分失败',
    failed: '失败', cancelled: '已取消', awaiting: '等待设备拉取', aborted: '中断',
  };
  statText.textContent = `${statusMap[job.status] || job.status}　成功 ${st.done || 0} · 跳过 ${st.skipped || 0} · 失败 ${st.failed || 0} / 共 ${st.total || 0}`;
  byteText.textContent = `${fmtSize(st.bytes_done || 0)} / ${fmtSize(st.bytes_total || 0)}`;
  $('#jobIdText').textContent = '#' + job.id;
  $('#pillJob').textContent = statusMap[job.status] || job.status;
  $('#pillJob').classList.toggle('live', job.status === 'running' || job.status === 'awaiting');
  $('#btnCancelJob').disabled = !(job.status === 'running' || job.status === 'awaiting' || job.status === 'pending');

  // 按设备聚合
  const groups = new Map();
  (job.items || []).forEach(it => {
    if (!groups.has(it.device_id)) groups.set(it.device_id, {
      name: it.device_name, ip: it.ip, total: 0, done: 0, skipped: 0, failed: 0, size: 0, sent: 0, errors: [],
    });
    const g = groups.get(it.device_id);
    g.total++;
    g.size += it.size || 0;
    g.sent += it.sent || 0;
    if (it.status === 'done') g.done++;
    else if (it.status === 'skipped') g.skipped++;
    else if (it.status === 'failed') { g.failed++; if (it.error) g.errors.push(it.rel + ': ' + it.error); }
  });
  const html = Array.from(groups.values()).map(g => {
    const fin = g.done + g.skipped + g.failed;
    const p = g.total ? Math.round(fin * 100 / g.total) : 0;
    const cls = g.failed ? 'err' : (fin === g.total ? 'ok' : '');
    const errTip = g.errors.length ? ` title="${esc(g.errors.slice(0, 3).join('\n'))}"` : '';
    return `<div class="devp"${errTip}>
      <div class="devp-head">
        <span class="name">${esc(g.name)}</span>
        <span class="ip">${esc(g.ip)}</span>
        ${g.failed ? `<span class="tag err">${g.failed} 失败</span>` : ''}
        <span class="stat">${fin}/${g.total} · ${fmtSize(g.sent)}</span>
      </div>
      <div class="progress"><div class="progress-fill ${cls}" style="width:${p}%"></div></div>
    </div>`;
  }).join('');
  devBox.innerHTML = html || '<div class="empty sm">任务没有内容</div>';
}

async function startJob() {
  const files = Array.from(state.selectedFiles);
  const devs = Array.from(state.pick);
  if (!files.length) return toast('先在「更新内容」勾选文件', 'warn');
  if (!devs.length) return toast('先选择目标设备', 'warn');
  const btn = $('#btnStart');
  btn.disabled = true;
  saveSessionNow();
  try {
    const job = await api('/api/jobs', {
      method: 'POST',
      body: {
        files, device_ids: devs, channel: state.channel,
        target: $('#targetOverride').value.trim(),
        skip_same: $('#optSkipSame').checked,
        backup: $('#optBackup').checked,
        auto_start: true,
      },
    });
    state.job = job;
    state.logLines = [];
    renderJob();
    startJobPolling();
    if (state.channel === 'http') {
      showAgentCmd(job);
      toast('任务已就绪，在设备端执行命令即可拉取', 'ok');
    } else {
      toast('开始下发', 'ok');
    }
  } catch (e) {
    toast('创建任务失败：' + e.message, 'err');
  }
  btn.disabled = false;
}

function startJobPolling() {
  if (state.jobPolling) return;
  state.jobPolling = true;
  const tick = async () => {
    if (!state.job) { state.jobPolling = false; return; }
    try {
      const job = await api('/api/jobs/' + state.job.id);
      state.job = job;
      renderJob();
      const log = await api('/api/jobs/' + job.id + '/log?n=400');
      renderLog(log.lines || []);
      const active = ['running', 'awaiting', 'pending'].includes(job.status);
      if (active) { setTimeout(tick, 700); }
      else { state.jobPolling = false; }
    } catch (e) {
      state.jobPolling = false;
    }
  };
  tick();
}

function renderLog(lines) {
  const box = $('#logBox');
  const atBottom = box.scrollTop + box.clientHeight >= box.scrollHeight - 40;
  box.innerHTML = lines.map(l => {
    const cls = /\[ERROR\]/.test(l) ? 'l-err' : (/\[WARN\]/.test(l) ? 'l-warn' : '');
    return `<div class="${cls}">${esc(l)}</div>`;
  }).join('');
  if (atBottom) box.scrollTop = box.scrollHeight;
}

function showAgentCmd(job) {
  const base = location.origin;
  const devs = Array.from(new Set((job.items || []).map(i => JSON.stringify({ ip: i.ip, target: i.target_root }))))
    .map(s => JSON.parse(s));
  const lines = devs.map(d =>
    `powershell -ExecutionPolicy Bypass -File .\\pull.ps1 -Server ${base} -Job ${job.id} -Token ${job.token} -Ip ${d.ip} -Target "${d.target}"`
  );
  $('#agentCmd').textContent = lines.join('\n\n');
  openModal('#modalAgent');
}

async function cancelJob() {
  if (!state.job) return;
  try {
    state.job = await api('/api/jobs/' + state.job.id + '/cancel', { method: 'POST', body: {} });
    renderJob();
    toast('已发送停止指令', 'warn');
  } catch (e) { toast('取消失败：' + e.message, 'err'); }
}

/* ---------------- 步骤 4：记录 ---------------- */
async function loadJobs() {
  try {
    const jobs = await api('/api/jobs');
    $('#jobEmpty').classList.toggle('hidden', jobs.length > 0);
    const statusMap = {
      pending: ['等待中', ''], running: ['执行中', 'blue'], done: ['已完成', 'ok'],
      partial: ['部分失败', 'warn'], failed: ['失败', 'err'], cancelled: ['已取消', ''],
      awaiting: ['待拉取', 'blue'], aborted: ['中断', 'err'],
    };
    $('#jobTable tbody').innerHTML = jobs.map(j => {
      const [label, cls] = statusMap[j.status] || [j.status, ''];
      const st = j.stats || {};
      return `<tr data-job="${esc(j.id)}">
        <td class="mono">#${esc(j.id)}</td>
        <td>${j.channel === 'smb' ? 'SMB 直写' : 'HTTP 拉取'}</td>
        <td><span class="tag ${cls}">${esc(label)}</span></td>
        <td>
          <div class="progress thin" style="margin-bottom:4px"><div class="progress-fill" style="width:${st.percent || 0}%"></div></div>
          <span class="muted">${st.done || 0} 成功 · ${st.skipped || 0} 跳过 · ${st.failed || 0} 失败 / ${st.total || 0} 项</span>
        </td>
        <td class="muted">${esc(j.created || '')}</td>
        <td><button class="btn xs" data-view-job="${esc(j.id)}">查看</button></td>
      </tr>`;
    }).join('');
  } catch (e) { toast('加载失败：' + e.message, 'err'); }
}

async function viewJob(id) {
  try {
    const job = await api('/api/jobs/' + id);
    state.job = job;
    state.logLines = [];
    go('run');
    renderRun();
    const log = await api('/api/jobs/' + id + '/log?n=400');
    renderLog(log.lines || []);
    if (['running', 'awaiting', 'pending'].includes(job.status)) startJobPolling();
  } catch (e) { toast('加载失败：' + e.message, 'err'); }
}

/* ---------------- 浏览目标机目录 ---------------- */
async function openRemote(deviceId) {
  if (!state.devices.length) return toast('设备清单为空，先扫描或添加设备', 'warn');
  const devId = deviceId || (Array.from(state.pick)[0]) || state.devices[0].id;
  const sel = $('#remoteDevice');
  sel.innerHTML = state.devices.map(d =>
    `<option value="${esc(d.id)}">${esc(d.name || d.ip)} · ${esc(d.ip)}</option>`).join('');
  sel.value = devId;
  try {
    const r = await api('/api/remote/shares?device_id=' + encodeURIComponent(devId));
    const sh = $('#remoteShare');
    sh.innerHTML = (r.shares || []).map(s => `<option value="${esc(s.name)}">${esc(s.label)}</option>`).join('');
    sh.value = r.default || (r.shares[0] && r.shares[0].name) || 'C$';
  } catch (e) { toast('读取共享列表失败：' + e.message, 'err'); }
  openModal('#modalRemote');
  const dev = state.devices.find(d => d.id === devId);
  const share = $('#remoteShare').value;
  await loadRemoteDir(share, guessStartPath(dev, share));
}

/* 设备目标目录落在当前盘符内时，直接从那个目录开始浏览 */
function guessStartPath(dev, share) {
  if (!dev || !dev.target_root) return '';
  const m = /^([A-Za-z]):[\\/]?(.*)$/.exec(String(dev.target_root).trim());
  if (m && /^[A-Za-z]\$$/.test(share) && m[1].toUpperCase() === share[0].toUpperCase()) {
    return m[2].replace(/\\/g, '/');
  }
  return '';
}

async function loadRemoteDir(share, path) {
  const devId = $('#remoteDevice').value;
  const box = $('#remoteList');
  box.innerHTML = '<div class="empty sm">读取中…</div>';
  $('#remotePath').value = '\\\\' + (state.devices.find(d => d.id === devId) || {}).ip + '\\' + share
    + (path ? '\\' + path.replace(/\//g, '\\') : '');
  try {
    const r = await api(`/api/remote/dir?device_id=${encodeURIComponent(devId)}&share=${encodeURIComponent(share)}&path=${encodeURIComponent(path || '')}`);
    state.remote = { deviceId: devId, share, path: r.path, data: r };
    renderRemote();
  } catch (e) {
    state.remote = { deviceId: devId, share, path: path || '', error: e.message };
    box.innerHTML = `<div class="remote-err">${esc(e.message)}</div>`;
    $('#remoteInfo').textContent = '访问失败';
  }
}

function renderRemote() {
  const st = state.remote;
  if (!st || st.error) return;
  const r = st.data;
  const rows = [];
  if (r.parent !== undefined && r.path) {
    rows.push(`<div class="rrow dir" data-rpath="${esc(r.parent)}">
      <span class="ico up">↑</span><span class="nm up">.. 上级目录</span>
      <span class="sz"></span><span class="tm"></span></div>`);
  }
  (r.dirs || []).forEach(d => {
    rows.push(`<div class="rrow dir" data-rpath="${esc(d.path)}">
      <span class="ico">▣</span><span class="nm">${esc(d.name)}</span>
      <span class="sz muted">—</span><span class="tm"></span></div>`);
  });
  (r.files || []).forEach(f => {
    rows.push(`<div class="rrow">
      <span class="ico file">▪</span><span class="nm">${esc(f.name)}</span>
      <span class="sz">${fmtSize(f.size)}</span><span class="tm">${esc(f.mtime_str || '')}</span></div>`);
  });
  $('#remoteList').innerHTML = rows.join('') || '<div class="empty sm">空目录</div>';
  const total = (r.dirs || []).length + (r.files || []).length;
  $('#remoteInfo').textContent = `${r.dirs.length} 个目录 · ${r.files.length} 个文件`
    + (r.truncated ? '（已截断）' : '') + ` · ${r.elapsed_ms} ms`;
}

async function pickRemoteTarget(mode) {
  const st = state.remote;
  if (!st || st.error) return toast('当前目录不可用', 'warn');
  const dev = state.devices.find(d => d.id === st.deviceId);
  const share = st.share;
  // 盘符共享 → 还原成 D:\path；普通共享 → 保留共享名，目录用盘符推导
  let target;
  if (/^[A-Za-z]\$$/.test(share)) {
    target = share[0].toUpperCase() + ':\\' + st.path.replace(/\//g, '\\');
  } else {
    target = (dev && dev.target_root) || ('\\\\' + (dev ? dev.ip : '') + '\\' + share
      + (st.path ? '\\' + st.path.replace(/\//g, '\\') : ''));
  }
  target = target.replace(/\\+$/, '');
  if (mode === 'run') {
    $('#targetOverride').value = target;
    closeModal($('#modalRemote'));
    toast('已设为本次下发目标：' + target, 'ok');
  } else {
    await saveDevice(st.deviceId, 'target_root', target);
    await loadDevices();
    closeModal($('#modalRemote'));
    toast('已设为该设备目标目录：' + target, 'ok');
  }
}

/* ---------------- 弹窗 ---------------- */
function openModal(sel) { $(sel).classList.remove('hidden'); }
function closeModal(el) { el.classList.add('hidden'); }

function bindModalClose() {
  $$('[data-close]').forEach(b => {
    b.onclick = () => closeModal(b.closest('.modal'));
  });
  $$('.modal').forEach(m => {
    m.addEventListener('mousedown', e => { if (e.target === m) closeModal(m); });
  });
}

async function openBrowse(path) {
  try {
    const r = await api('/api/dir?path=' + encodeURIComponent(path || ''));
    state.browsePath = r.path || '';
    $('#browsePath').value = r.path || '（选择磁盘）';
    $('#browseList').innerHTML = (r.dirs || []).map(d =>
      `<div class="browse-item" data-dir-path="${esc(d)}"><span class="ico">▣</span>${esc(d)}</div>`
    ).join('') || '<div class="empty sm">没有子目录</div>';
    openModal('#modalBrowse');
  } catch (e) { toast('打不开：' + e.message, 'err'); }
}

async function openConfig() {
  const cfg = await api('/api/config');
  state.config = cfg;
  $$('#modalConfig [data-cfg]').forEach(el => {
    const k = el.dataset.cfg;
    if (el.type === 'checkbox') el.checked = !!cfg[k];
    else el.value = cfg[k] == null ? '' : cfg[k];
  });
  openModal('#modalConfig');
}

async function saveConfig() {
  const patch = {};
  $$('#modalConfig [data-cfg]').forEach(el => {
    const k = el.dataset.cfg;
    if (el.type === 'checkbox') patch[k] = el.checked;
    else if (el.type === 'number') patch[k] = Number(el.value) || 0;
    else patch[k] = el.value;
  });
  try {
    state.config = await api('/api/config', { method: 'POST', body: patch });
    toast('设置已保存', 'ok');
    closeModal($('#modalConfig'));
  } catch (e) { toast('保存失败：' + e.message, 'err'); }
}

/* ---------------- 事件绑定 ---------------- */
function bindEvents() {
  bindModalClose();

  $('#btnScan').onclick = doScan;
  $('#btnRefreshOnline').onclick = refreshOnline;
  $('#btnImport').onclick = importScan;
  $('#scanCheckAll').onchange = (e) => {
    $$('#scanTable tbody input[data-scan-ip]:not(:disabled)').forEach(cb => cb.checked = e.target.checked);
  };
  $('#btnScanAll').onclick = () => {
    $$('#scanTable tbody input[data-scan-ip]:not(:disabled)').forEach(cb => cb.checked = true);
  };

  // 设备表事件委托
  const devBody = $('#devTable tbody');
  devBody.addEventListener('change', async (e) => {
    const t = e.target;
    if (t.dataset.devChk) {
      t.checked ? state.devChecked.add(t.dataset.devChk) : state.devChecked.delete(t.dataset.devChk);
    } else if (t.dataset.devEn) {
      await saveDevice(t.dataset.devEn, 'enabled', t.checked);
    } else if (t.dataset.selOnly !== undefined) { /* noop */ }
  });
  devBody.addEventListener('change', (e) => {
    const t = e.target;
    if (t.dataset && t.dataset.scanIp) return;
  });
  devBody.addEventListener('blur', (e) => {
    const t = e.target;
    if (t.dataset && t.dataset.field) saveDevice(t.closest('tr').dataset.id, t.dataset.field, t.value.trim());
  }, true);
  devBody.addEventListener('click', (e) => {
    const del = e.target.closest('[data-del]');
    if (del) { deleteDevice(del.dataset.del); return; }
    const pb = e.target.closest('[data-probe]');
    if (pb) probeDevice(pb.dataset.probe);
  });
  $('#devCheckAll').onchange = (e) => {
    $$('#devTable tbody input[data-dev-chk]').forEach(cb => {
      cb.checked = e.target.checked;
      e.target.checked ? state.devChecked.add(cb.dataset.devChk) : state.devChecked.delete(cb.dataset.devChk);
    });
  };
  $('#btnBulkTarget').onclick = async () => {
    const v = $('#bulkTarget').value.trim();
    if (!v) return toast('先填目标目录', 'warn');
    if (!state.devChecked.size) return toast('先在表格里勾选设备', 'warn');
    for (const id of state.devChecked) {
      const d = state.devices.find(x => x.id === id);
      if (d) await saveDevice(id, 'target_root', v);
    }
    renderDevices();
    toast(`已更新 ${state.devChecked.size} 台`, 'ok');
  };
  $('#btnAddDevice').onclick = () => {
    ['ndIp', 'ndName', 'ndGroup', 'ndShare', 'ndTarget'].forEach(id => $('#' + id).value = '');
    openModal('#modalDevice');
  };
  $('#ndSave').onclick = async () => {
    const ip = $('#ndIp').value.trim();
    if (!ip) return toast('IP 不能为空', 'warn');
    try {
      await api('/api/devices', {
        method: 'POST',
        body: {
          ip, name: $('#ndName').value.trim() || ip,
          group: $('#ndGroup').value.trim(),
          smb_share: $('#ndShare').value.trim(),
          target_root: $('#ndTarget').value.trim(),
        },
      });
      closeModal($('#modalDevice'));
      await loadDevices();
      toast('已添加', 'ok');
    } catch (e) { toast('添加失败：' + e.message, 'err'); }
  };

  // 更新内容
  $('#btnBuild').onclick = buildManifest;
  $('#btnBrowse').onclick = () => openBrowse($('#sourceDir').value.trim() || '');
  $('#fileSearch').oninput = () => renderTree();
  $('#btnSelectAll').onclick = () => {
    (state.manifest && state.manifest.files || []).forEach(f => state.selectedFiles.add(f.rel));
    renderTree();
  };
  $('#btnSelectNone').onclick = () => { state.selectedFiles.clear(); renderTree(); };
  $('#btnSelectChanged').onclick = () => {
    state.selectedFiles.clear();
    (state.manifest && state.manifest.files || []).forEach(f => {
      if (/\.(exe|dll|py|pyd|so|bat|ps1|cmd|json|yaml|yml|ini|cfg)$/i.test(f.rel)) state.selectedFiles.add(f.rel);
    });
    renderTree();
    toast(`已选 ${state.selectedFiles.size} 个程序与配置文件`, 'ok');
  };

  // 文件树事件委托
  const tree = $('#treeWrap');
  tree.addEventListener('click', (e) => {
    const row = e.target.closest('.trow');
    if (!row) return;
    if (e.target.classList.contains('twist')) {
      const dir = row.dataset.dir;
      if (dir) {
        const kids = tree.querySelector(`[data-kids="${CSS.escape(dir)}"]`);
        const willOpen = kids ? !kids.classList.contains('open') : true;
        if (kids) kids.classList.toggle('open', willOpen);
        e.target.classList.toggle('open', willOpen);
        if (willOpen) { state.collapsed.delete(dir); state.expanded.add(dir); }
        else { state.expanded.delete(dir); state.collapsed.add(dir); }
      }
      return;
    }
    if (e.target.tagName === 'INPUT') return;
    const cb = row.querySelector('input[type=checkbox]');
    if (cb && !cb.disabled) { cb.checked = !cb.checked; cb.dispatchEvent(new Event('change', { bubbles: true })); }
  });
  tree.addEventListener('change', (e) => {
    const t = e.target;
    if (t.dataset.fileCheck) {
      t.checked ? state.selectedFiles.add(t.dataset.fileCheck) : state.selectedFiles.delete(t.dataset.fileCheck);
      refreshDirChecks();
      updateSelSummary();
    } else if (t.dataset.dirCheck) {
      const p = t.dataset.dirCheck;
      const mf = state.manifest;
      if (!mf) return;
      const keyword = ($('#fileSearch').value || '').trim().toLowerCase();
      const files = keyword ? mf.files.filter(f => f.rel.toLowerCase().includes(keyword)) : mf.files;
      const root = buildTree(files);
      const node = findNode(root, p);
      if (!node) return;
      const all = collectFiles(node);
      all.forEach(r => t.checked ? state.selectedFiles.add(r) : state.selectedFiles.delete(r));
      renderTree();
    }
  });

  // 执行页
  $('#channelSeg').addEventListener('click', (e) => {
    const b = e.target.closest('.seg-item');
    if (!b) return;
    state.channel = b.dataset.ch;
    $$('#channelSeg .seg-item').forEach(x => x.classList.toggle('active', x === b));
    updateRunHint();
    saveSessionSoon();
  });
  $('#devPicker').addEventListener('change', (e) => {
    const t = e.target;
    if (t.dataset.pick) {
      t.checked ? state.pick.add(t.dataset.pick) : state.pick.delete(t.dataset.pick);
      updatePickSummary();
      saveSessionSoon();
    }
  });
  $('#btnPickAll').onclick = () => {
    state.devices.forEach(d => state.pick.add(d.id));
    renderRun();
  };
  $('#btnPickNone').onclick = () => { state.pick.clear(); renderRun(); };
  $('#btnStart').onclick = startJob;
  $('#btnCancelJob').onclick = cancelJob;
  $('#btnClearLog').onclick = () => { $('#logBox').innerHTML = ''; };
  $('#targetOverride').addEventListener('input', saveSessionSoon);
  $('#optSkipSame').addEventListener('change', saveSessionSoon);
  $('#optBackup').addEventListener('change', saveSessionSoon);

  // 记录页
  $('#btnReloadJobs').onclick = loadJobs;
  $('#jobTable').addEventListener('click', (e) => {
    const b = e.target.closest('[data-view-job]');
    if (b) viewJob(b.dataset.viewJob);
  });

  // 浏览弹窗
  $('#browseList').addEventListener('click', (e) => {
    const it = e.target.closest('[data-dir-path]');
    if (it) openBrowse(it.dataset.dirPath);
  });
  $('#browseUp').onclick = () => {
    if (!state.browsePath) return;
    const p = state.browsePath.replace(/[\\/]+$/, '');
    const parent = p.replace(/[\\/][^\\/]+$/, '');
    openBrowse(parent === p ? '' : parent);
  };
  $('#browsePick').onclick = () => {
    if (!state.browsePath) return toast('请先进入一个目录', 'warn');
    $('#sourceDir').value = state.browsePath;
    closeModal($('#modalBrowse'));
  };

  // 浏览目标机
  $('#btnBrowseRemote').onclick = () => openRemote();
  $('#btnBrowseRemoteDev').onclick = () => openRemote(Array.from(state.devChecked)[0] || '');
  $('#remoteDevice').onchange = (e) => openRemote(e.target.value);
  $('#remoteShare').onchange = (e) => {
    const dev = state.devices.find(d => d.id === $('#remoteDevice').value);
    loadRemoteDir(e.target.value, guessStartPath(dev, e.target.value));
  };
  $('#remoteUp').onclick = () => {
    if (!state.remote || state.remote.error) return;
    loadRemoteDir(state.remote.share, state.remote.data.parent || '');
  };
  $('#remoteReload').onclick = () => {
    if (!state.remote) return;
    loadRemoteDir(state.remote.share, state.remote.path || '');
  };
  $('#remoteList').addEventListener('click', (e) => {
    const row = e.target.closest('.rrow.dir');
    if (row && state.remote) loadRemoteDir(state.remote.share, row.dataset.rpath || '');
  });
  $('#remotePickDev').onclick = () => pickRemoteTarget('dev');
  $('#remotePickRun').onclick = () => pickRemoteTarget('run');

  // 设置
  $('#btnConfig').onclick = openConfig;
  $('#cfgSave').onclick = saveConfig;

  // 主题
  $('#btnTheme').onclick = () => {
    const dark = document.body.classList.toggle('dark');
    localStorage.setItem('theme', dark ? 'dark' : 'light');
  };

  // HTTP 命令复制
  $('#agentCopy').onclick = async () => {
    try {
      await navigator.clipboard.writeText($('#agentCmd').textContent);
      toast('已复制', 'ok');
    } catch (e) {
      const r = document.createRange();
      r.selectNodeContents($('#agentCmd'));
      const s = getSelection(); s.removeAllRanges(); s.addRange(r);
      document.execCommand('copy');
      toast('已复制', 'ok');
    }
  };
}

boot();
})();
