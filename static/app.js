"use strict";
// ============================================================ tiện ích
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const fmtSize = n => { n = +n || 0; if (n >= 1073741824) return (n / 1073741824).toFixed(1) + " GB"; if (n >= 1048576) return (n / 1048576).toFixed(0) + " MB"; if (n >= 1024) return (n / 1024).toFixed(0) + " KB"; return n + " B"; };
const fmtTime = t => t ? new Date(t * 1000).toLocaleString("vi-VN") : "";
const fmtDur = s => { s = Math.floor(s); const d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60); return (d ? d + " ngày " : "") + (h ? h + " giờ " : "") + m + " phút"; };
const WEEK = ["T2", "T3", "T4", "T5", "T6", "T7", "CN"];

let S = {servers: [], lan_ip: "", host: {}, types: {}, auth: false, sel: null, tab: "overview", detail: null, java: []};
let logOffset = -1, logFor = null, cmdHist = [], cmdIdx = -1, filesPath = "", dirty = false;

async function api(path, opts = {}) {
  opts.headers = Object.assign({}, opts.headers || {});
  if ((opts.method || "GET") !== "GET") opts.headers["X-MCHost"] = "1";
  const r = await fetch(path, opts);
  if (r.status === 401 && !path.startsWith("/api/auth")) { showLogin(); throw new Error("Cần đăng nhập."); }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || ("Lỗi " + r.status));
  return j;
}
const post = (path, body) => api(path, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body || {})});
const sendFile = (path, file) => api(path, {method: "POST", headers: {"X-Filename": encodeURIComponent(file.name)}, body: file});

function toast(msg, err) {
  const t = $("#toast"); t.textContent = msg; t.className = "toast" + (err ? " err" : ""); t.style.display = "block";
  clearTimeout(toast._t); toast._t = setTimeout(() => t.style.display = "none", err ? 7000 : 2600);
}
const guard = fn => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message, true); } };

// ------------------------------------------------------------ modal
function openModal(html, small) {
  const id = small ? "#modal2" : "#modal";
  $(id + "Box").innerHTML = html; $(id).classList.add("open");
  return $(id + "Box");
}
function closeModal(small) { $(small ? "#modal2" : "#modal").classList.remove("open"); }
$("#modal").addEventListener("mousedown", e => { if (e.target.id === "modal") closeModal(); });
$("#modal2").addEventListener("mousedown", e => { if (e.target.id === "modal2") closeModal(true); });

function confirmBox(title, text, okText = "Đồng ý", danger) {
  return new Promise(res => {
    const b = openModal(`<h2>${esc(title)}</h2><p class="muted" style="white-space:pre-line">${esc(text)}</p>
      <div class="row" style="justify-content:flex-end;margin-top:16px"><button class="btn" data-x="0">Huỷ</button>
      <button class="btn ${danger ? "danger" : "primary"}" data-x="1">${esc(okText)}</button></div>`, true);
    $$("[data-x]", b).forEach(x => x.onclick = () => { closeModal(true); res(x.dataset.x === "1"); });
  });
}
// Tắt server: nếu bật đồng bộ Drive thì hỏi có sao lưu không. Trả về false nếu huỷ.
function stopServer(s) {
  const pl = s.players ? s.players.online : 0;
  const warn = pl ? `Đang có ${pl} người chơi, họ sẽ bị văng ra.` : "World sẽ được lưu trước khi tắt.";
  return new Promise(res => {
    const cloudOn = s.cloud && s.cloud.enabled;
    const b = openModal(`<h2>Tắt ${esc(s.name)}?</h2><p class="muted">${esc(warn)}</p>
      ${cloudOn ? '<p class="muted" style="font-size:13px">Có đồng bộ server lên Google Drive sau khi tắt không? Chỉ những file đã thay đổi được tải lên; server sẽ hiện "Đang xử lý" tới khi xong.</p>' : ""}
      <div class="row" style="justify-content:flex-end;margin-top:16px;flex-wrap:wrap"><button class="btn" data-x="cancel">Huỷ</button>
      ${cloudOn ? '<button class="btn" data-x="no">Tắt, không sao lưu</button><button class="btn primary" data-x="yes">☁ Tắt + sao lưu lên Drive</button>'
                : '<button class="btn primary" data-x="plain">Tắt</button>'}</div>`, true);
    $$("[data-x]", b).forEach(x => x.onclick = guard(async () => {
      closeModal(true);
      const v = x.dataset.x;
      if (v === "cancel") return res(false);
      await post(`/api/servers/${s.id}/stop`, v === "plain" ? {} : {cloud: v === "yes"});
      toast(v === "yes" ? "Đang tắt, sau đó đồng bộ lên Drive…" : "Đang tắt server…"); tickSoon(); res(true);
    }));
  });
}
function promptBox(title, label, value = "") {
  return new Promise(res => {
    const b = openModal(`<h2>${esc(title)}</h2><form><label class="f" style="margin-top:12px">${esc(label)}<input class="in" id="pIn" value="${esc(value)}"></label>
      <div class="row" style="justify-content:flex-end;margin-top:16px"><button type="button" class="btn" id="pNo">Huỷ</button><button class="btn primary">OK</button></div></form>`, true);
    $("#pIn", b).focus(); $("#pIn", b).select();
    $("#pNo", b).onclick = () => { closeModal(true); res(null); };
    $("form", b).onsubmit = e => { e.preventDefault(); closeModal(true); res($("#pIn", b).value); };
  });
}
function ynDialog(title, intro, items, okText) {
  return new Promise(resolve => {
    const pick = {}; items.forEach(i => pick[i.id] = !!i.required);
    const b = openModal(`<h2>${esc(title)}</h2><div class="muted" style="font-size:13px;margin:6px 0 12px">${esc(intro)}</div>
      <div>${items.length ? items.map(i => `<div class="yni"><span class="lb">${esc(i.label)}</span><span class="muted mono" style="font-size:12px">${fmtSize(i.size)}</span>
        ${i.required ? '<span class="muted" style="font-size:12px">luôn xoá</span>' : `<div class="seg" data-id="${esc(i.id)}"><button class="y">Có</button><button class="n on">Không</button></div>`}</div>`).join("")
        : '<div class="muted" style="padding:10px 0">Không có gì cần dọn.</div>'}</div>
      <div class="row" style="justify-content:space-between;margin-top:16px"><span class="muted" style="font-size:12.5px" id="ynT"></span>
      <div class="row"><button class="btn" id="ynNo">Huỷ</button><button class="btn primary" id="ynOk" ${items.length ? "" : "disabled"}>${esc(okText)}</button></div></div>`, true);
    const total = () => $("#ynT", b).textContent = "Sẽ giải phóng: " + fmtSize(items.filter(i => pick[i.id]).reduce((s, i) => s + (i.size || 0), 0));
    $$(".seg", b).forEach(seg => { const [y, n] = $$("button", seg);
      const set = v => { pick[seg.dataset.id] = v; y.className = "y" + (v ? " on" : ""); n.className = "n" + (v ? "" : " on"); total(); };
      y.onclick = () => set(true); n.onclick = () => set(false); });
    total();
    $("#ynNo", b).onclick = () => { closeModal(true); resolve(null); };
    $("#ynOk", b).onclick = () => { closeModal(true); resolve(Object.keys(pick).filter(k => pick[k])); };
  });
}

// ------------------------------------------------------------ đăng nhập
function showLogin() { $("#app").classList.add("hidden"); $("#login").classList.remove("hidden"); $("#loginPw").focus(); }
$("#loginForm").onsubmit = async e => {
  e.preventDefault();
  try { await post("/api/auth/login", {password: $("#loginPw").value}); $("#login").classList.add("hidden"); boot(); }
  catch (er) { const m = $("#loginErr"); m.textContent = er.message; m.classList.remove("hidden"); }
};
$("#logoutBtn").onclick = guard(async () => { await post("/api/auth/logout"); location.reload(); });

// ------------------------------------------------------------ trạng thái chung
const cur = () => S.servers.find(s => s.id === S.sel);
const tinfo = t => S.types[t] || {};
const addrOf = s => { const p = String(s.port); const def = s.type === "bedrock" ? "19132" : "25565"; return S.lan_ip + (p === def ? "" : ":" + p); };
const statusText = s => s.status === "running" ? "Đang chạy" : s.status === "busy" ? ((s.job && s.job.msg) ? "Đang xử lý" : "Đang xử lý") : (s.last_exit === "crash" ? "Đã crash" : "Đã tắt");

async function refreshState() {
  try { const st = await api("/api/state"); Object.assign(S, {servers: st.servers, lan_ip: st.lan_ip, host: st.host, auth: st.auth}); }
  catch (e) { return; }
  $("#logoutBtn").classList.toggle("hidden", !S.auth);
  renderHost(); renderList();
}

function renderHost() {
  const h = S.host || {};
  const used = (h.mem_total - h.mem_avail) || 0;
  $("#hostbar").innerHTML = `<span>IP LAN: <b>${esc(S.lan_ip)}</b></span>
    <span>RAM máy: <b>${fmtSize(used)}</b> / ${fmtSize(h.mem_total)}</span>
    <span>Ổ trống: <b>${fmtSize(h.disk_free)}</b></span><span>Tải CPU: <b>${(h.load || 0).toFixed(2)}</b> / ${h.cpus || "?"} nhân</span>`;
}

function iconHtml(s, cls = "sicon") {
  const letter = esc((s.name || "?").trim().charAt(0).toUpperCase());
  return `<div class="${cls}">${s.has_icon ? `<img src="/api/servers/${s.id}/icon?v=${s.icon_v || 0}" alt="">` : letter}</div>`;
}

function renderList() {
  const el = $("#list");
  const q = ($("#sideQ")?.value || "").trim().toLowerCase();
  const list = S.servers.filter(s => !q || (s.name + " " + s.type_label + " " + (s.version || "")).toLowerCase().includes(q));
  $("#homeBtn").classList.toggle("sel", !S.sel);
  if (!S.servers.length) { el.innerHTML = '<div class="empty">Chưa có server nào.<br>Bấm <b>+ Tạo server</b>.</div>'; return; }
  el.innerHTML = list.map(s => `<button class="item ${s.id === S.sel ? "sel" : ""}" data-id="${s.id}">
      <div class="n"><i class="dot ${s.status}"></i><span>${esc(s.name)}</span></div>
      <div class="s"><span class="tag t-${s.type}">${esc(s.type_label)}</span><span>${esc(s.version || "")}</span>
        <span class="grow"></span><span>${s.status === "running" && s.players ? s.players.online + "/" + s.players.max : esc(statusText(s))}</span></div>
    </button>`).join("") || '<div class="empty">Không có server khớp.</div>';
  $$(".item[data-id]", el).forEach(b => b.onclick = () => go(b.dataset.id, S.sel === b.dataset.id ? S.tab : "overview"));
}
$("#sideQ").oninput = () => renderList();
$("#homeBtn").onclick = () => { location.hash = "#/"; };

function go(id, tab = "overview") { location.hash = `#/s/${id}/${tab}`; }
function route() {
  const m = location.hash.match(/^#\/s\/([a-z0-9-]+)(?:\/(\w+))?/);
  const id = m ? m[1] : null, tab = (m && m[2]) || "overview";
  const changed = id !== S.sel || tab !== S.tab || !$("#main").innerHTML;
  S.sel = id; S.tab = tab;
  if (changed) { dirty = false; S.detail = null; renderList(); renderServer(); }
}
window.addEventListener("hashchange", route);

// ------------------------------------------------------------ trang chủ: tất cả server
function renderDashboard() {
  const main = $("#main");
  if (!S.servers.length) { main.innerHTML = welcomeHtml(); $("#welcomeCreate").onclick = () => openCreate(); return; }
  const run = S.servers.filter(s => s.status === "running");
  const players = run.reduce((n, s) => n + (s.players ? s.players.online : 0), 0);
  const ram = run.reduce((n, s) => n + ((s.stats && s.stats.mem) || 0), 0);
  main.innerHTML = `<div class="dash-head"><h2>Tất cả server</h2><span class="muted">${S.servers.length} server · ${run.length} đang chạy · ${players} người online · RAM server dùng ${fmtSize(ram)}</span>
      <span class="grow"></span><button class="btn primary" id="dashCreate">+ Tạo server</button></div>
    <div class="dash" id="dash"></div>`;
  $("#dashCreate").onclick = () => openCreate();
  updateDashboard();
}
function updateDashboard() {
  const el = $("#dash"); if (!el) return;
  el.innerHTML = S.servers.map(s => {
    const run = s.status === "running", st = s.stats || {};
    return `<div class="scard" data-id="${s.id}"><div class="top">${iconHtml(s)}<div style="min-width:0;flex:1">
        <div class="nm">${esc(s.name)}</div><div class="meta"><span class="tag t-${s.type}">${esc(s.type_label)}</span><span class="muted" style="font-size:12px">${esc(s.version || "")}</span></div></div>
        <span class="pill ${s.status === "stopped" && s.last_exit === "crash" ? "crash" : s.status}">${esc(statusText(s))}</span></div>
      ${s.cloud && s.cloud.pending ? '<div class="muted" style="font-size:12px;margin:-4px 0 6px">☁ Chưa sao lưu lên Drive lần tắt này</div>' : ""}
      <div class="nums"><div>Người chơi<b>${run && s.players ? s.players.online + "/" + s.players.max : "—"}</b></div>
        <div>CPU<b>${run ? (st.cpu || 0).toFixed(0) + "%" : "—"}</b></div><div>RAM<b>${run ? fmtSize(st.mem) : "—"}</b></div></div>
      <div class="row"><code class="addr" style="font-size:12px">${esc(addrOf(s))}</code><span class="grow"></span>
        ${run ? `<button class="btn small" data-act="stop">■ Tắt</button>` : `<button class="btn small primary" data-act="start" ${s.status === "busy" ? "disabled" : ""}>▶ Bật</button>`}</div></div>`;
  }).join("");
  $$(".scard", el).forEach(c => c.onclick = e => { if (!e.target.closest("[data-act]")) go(c.dataset.id); });
  $$("[data-act]", el).forEach(b => b.onclick = guard(async () => {
    const id = b.closest(".scard").dataset.id, s = S.servers.find(x => x.id === id);
    if (b.dataset.act === "stop") { if (await stopServer(s)) b.disabled = true; return; }
    b.disabled = true; await post(`/api/servers/${id}/${b.dataset.act}`); toast(b.dataset.act === "stop" ? "Đang tắt…" : "Đang bật…"); tickSoon();
  }));
}

// ------------------------------------------------------------ trang server
function tabsFor(s) {
  const ti = tinfo(s.type);
  const t = [["overview", "Tổng quan"], ["console", "Console"]];
  if (!ti.proxy) t.push(["settings", "Cài đặt game"]);
  if (!ti.proxy && s.type !== "bedrock") t.push(["gamerules", "Gamerule"]);
  t.push(["startup", "Khởi động"]);
  if (!ti.proxy) t.push(["world", "World"]);
  t.push(["files", "Tệp"]);
  if (ti.content) t.push(["content", {plugin: "Plugin", mod: "Mod", datapack: "Datapack"}[ti.content]]);
  if (!ti.proxy) t.push(["players", "Người chơi"]);
  t.push(["backups", "Sao lưu"], ["schedules", "Lịch"]);
  return t;
}

function renderServer() {
  const main = $("#main");
  const s = cur();
  if (!s) { renderDashboard(); return; }
  const tabs = tabsFor(s);
  if (!tabs.some(t => t[0] === S.tab)) S.tab = "overview";
  main.innerHTML = `<div class="shead"><div id="sIcon"></div><div class="grow"><div class="title"><h2 id="sName">${esc(s.name)}</h2><span class="tag t-${s.type}">${esc(s.type_label)}</span>
      <span class="tag" id="sVer"></span><span class="pill" id="sPill"></span><span id="sUpd"></span></div><div class="share" id="sShare"></div></div>
      <div class="row"><span id="sMainBtn"></span><div class="menu-wrap"><button class="btn" id="sMenuBtn" title="Quản lý server">⋯</button>
        <div class="menu hidden" id="sMenu">
          <button data-m="rename">✎ Đổi tên</button><button data-m="duplicate">⧉ Nhân bản server</button>
          <button data-m="icon">🖼 Đổi icon</button><button data-m="openfolder">📁 Đường dẫn thư mục</button><hr>
          ${tinfo(s.type).proxy ? "" : '<button data-m="reset" class="danger">↺ Reset world</button>'}
          <button data-m="delete" class="danger">🗑 Xoá server…</button></div></div></div></div>
    <div class="tabs">${tabs.map(([k, l]) => `<button data-t="${k}" class="${k === S.tab ? "on" : ""}">${l}</button>`).join("")}</div>
    <div id="sJob"></div><div id="tabBody"></div>`;
  $$(".tabs button", main).forEach(b => b.onclick = () => { if (dirty && !confirm("Có thay đổi chưa lưu. Bỏ qua?")) return; go(s.id, b.dataset.t); });
  $("#sMenuBtn").onclick = e => { e.stopPropagation(); $("#sMenu").classList.toggle("hidden"); };
  $$("#sMenu [data-m]").forEach(b => b.onclick = () => { $("#sMenu").classList.add("hidden"); serverMenu(b.dataset.m); });
  updateHeader();
  (TABS[S.tab] || TABS.overview).init(s);
  api(`/api/servers/${s.id}/update`).then(u => { if (u.available && $("#sUpd")) $("#sUpd").innerHTML = `<span class="badge-new" title="Bản đang cài #${esc(u.current)}">Có bản mới #${esc(u.latest)}</span>`; }).catch(() => {});
}
document.addEventListener("click", () => { const m = $("#sMenu"); if (m) m.classList.add("hidden"); });

async function serverMenu(action) {
  const s = cur(); if (!s) return;
  try {
    if (action === "rename") {
      const n = await promptBox("Đổi tên server", "Tên mới", s.name); if (!n) return;
      await post(`/api/servers/${s.id}/config`, {name: n}); toast("Đã đổi tên"); await refreshState(); updateHeader();
    } else if (action === "duplicate") {
      const n = await promptBox("Nhân bản server", "Tên bản sao (chép world, cấu hình, plugin/mod; tự chọn cổng khác)", s.name + " (bản sao)"); if (n === null) return;
      toast("Đang nhân bản…"); const r = await post(`/api/servers/${s.id}/duplicate`, {name: n}); toast("Đã nhân bản"); await refreshState(); go(r.id);
    } else if (action === "icon") {
      pickIcon(s);
    } else if (action === "openfolder") {
      await confirmBox("Thư mục server", `~/mc-host/data/maps/${s.id}/server`, "Đóng");
    } else if (action === "reset") {
      if (s.status === "running") return toast("Tắt server trước rồi mới reset world.", true);
      if (!await confirmBox("Reset world?", (s.meta_source === "map" ? "World sẽ được giải nén lại từ map gốc ở lần bật sau." : "World hiện tại bị xoá, lần bật sau server tạo world mới.") + "\nMọi tiến trình trong world sẽ mất. Nên sao lưu trước.", "Reset world", true)) return;
      await post(`/api/servers/${s.id}/reset`); toast("Đã reset world"); renderServer();
    } else if (action === "delete") {
      if (s.status !== "stopped") return toast("Tắt server trước rồi mới xoá.", true);
      const plan = await api(`/api/servers/${s.id}/delete_plan`);
      const chosen = await ynDialog(`Xoá server "${plan.name}"`, "Chọn Có/Không cho từng thứ còn sót lại. Mục bắt buộc luôn bị xoá. Không khôi phục được.", plan.items, "Xoá server");
      if (!chosen) return;
      await post(`/api/servers/${s.id}/delete`, {items: chosen});
      toast("Đã xoá server"); location.hash = "#/"; await refreshState(); renderServer();
    }
  } catch (e) { toast(e.message, true); }
}

function pickIcon(s) {
  const i = document.createElement("input"); i.type = "file"; i.accept = "image/*";
  i.onchange = () => { const f = i.files[0]; if (!f) return;
    const img = new Image(); img.onload = () => {
      const c = document.createElement("canvas"); c.width = c.height = 64; const g = c.getContext("2d");
      const side = Math.min(img.width, img.height); g.imageSmoothingEnabled = img.width > 128;
      g.drawImage(img, (img.width - side) / 2, (img.height - side) / 2, side, side, 0, 0, 64, 64);
      c.toBlob(guard(async b => { await api(`/api/servers/${s.id}/icon`, {method: "POST", body: b}); toast("Đã đổi icon (hiện trong danh sách server từ lần bật sau)"); S.iconV = Date.now(); await refreshState(); updateHeader(); if (TABS[S.tab].icon) TABS[S.tab].icon(); }), "image/png");
    }; img.src = URL.createObjectURL(f); };
  i.click();
}

function welcomeHtml() {
  return `<div style="max-width:620px;margin:8vh auto;text-align:center"><h2 style="font-size:24px">Chào mừng đến MC Host</h2>
    <p class="muted">Dựng server Minecraft mọi loại ngay trên máy: Vanilla, Paper, Purpur, Fabric, Forge, NeoForge, Quilt,
    Velocity, BungeeCord, Bedrock, modpack Modrinth, hoặc từ một map .zip.</p>
    <button class="btn primary" id="welcomeCreate">+ Tạo server đầu tiên</button></div>`;
}

function updateHeader() {
  const s = cur(); if (!s || !$("#sPill")) return;
  const pill = $("#sPill");
  pill.className = "pill " + (s.status === "stopped" && s.last_exit === "crash" ? "crash" : s.status);
  pill.textContent = statusText(s) + (s.status === "running" && s.players ? ` · ${s.players.online}/${s.players.max} người` : "");
  $("#sName").textContent = s.name; $("#sVer").textContent = s.version || "chưa chọn bản";
  $("#sIcon").innerHTML = iconHtml(Object.assign({}, s, {icon_v: S.iconV}));
  const proto = s.type === "bedrock" ? "TCP+UDP (thêm UDP 7551 để hiện trong mục LAN)" : "TCP";
  $("#sShare").innerHTML = (s.status === "running" ? "Bạn bè vào bằng:" : "Địa chỉ khi bật:") +
    ` <code class="addr">${esc(addrOf(s))}</code> <button class="btn small" id="copyAddr">Copy</button>
    <span class="dim">cổng ${s.port}/${proto}${s.type === "bedrock" ? " · người chơi Bedrock bấm Servers → Add Server" : ""}</span>`;
  $("#copyAddr").onclick = () => { navigator.clipboard.writeText(addrOf(s)); toast("Đã copy địa chỉ"); };
  const run = s.status === "running", busy = s.status === "busy";
  const cOn = !!(s.cloud && s.cloud.enabled);
  $("#sMainBtn").innerHTML = `<button class="btn" id="hCloud" title="Bật/tắt đồng bộ Google Drive cho server này">☁ Drive: ${cOn ? "Bật" : "Tắt"}</button> ` +
    (run ? `<button class="btn" id="hStop">■ Tắt</button>` : `<button class="btn primary" id="hStart" ${busy ? "disabled" : ""}>▶ Bật</button>`);
  $("#hCloud").onclick = guard(async () => {
    if (cOn && !await confirmBox("Tắt đồng bộ Drive?", "Khi tắt server sẽ không hỏi sao lưu lên Drive nữa. Bản đã có trên Drive vẫn giữ nguyên.", "Tắt đồng bộ")) return;
    s.config = await post(`/api/servers/${s.id}/config`, {cloud_enabled: !cOn});
    s.cloud = Object.assign({}, s.cloud, {enabled: !cOn, pending: cOn ? false : s.cloud?.pending});
    toast(cOn ? "Đã tắt đồng bộ Drive" : "Đã bật đồng bộ Drive"); updateHeader(); });
  if ($("#hStart")) $("#hStart").onclick = guard(async () => { if (dirty) await saveCurrent(); await post(`/api/servers/${s.id}/start`); toast("Đang bật server…"); tickSoon(); });
  if ($("#hStop")) $("#hStop").onclick = guard(() => stopServer(s));
  let job = "";
  if (s.job && s.job.busy) job = `<div class="msg info row" style="align-items:center">⏳ ${esc(s.job.msg)}${s.job.kind === "cloud" ? '<span class="grow"></span><button class="btn small" id="cCancel">Dừng đồng bộ</button>' : ""}</div>`;
  else if (s.job && s.job.error) job = `<div class="msg err">${esc(s.job.error)}</div>`;
  if (s.status === "stopped" && s.cloud && s.cloud.pending)
    job += `<div class="msg note row" style="align-items:center">☁ Server vừa tắt. Đồng bộ lên Google Drive không?<span class="grow"></span>
      <button class="btn small" id="cSkip">Bỏ qua</button><button class="btn small primary" id="cSync">Sao lưu lên Drive</button></div>`;
  $("#sJob").innerHTML = job;
  if ($("#cSync")) $("#cSync").onclick = guard(async () => { await post(`/api/servers/${s.id}/cloud/sync`); toast("Đang đồng bộ lên Drive…"); tickSoon(); });
  if ($("#cCancel")) $("#cCancel").onclick = guard(async () => {
    if (!await confirmBox("Dừng đồng bộ?", "Bản trên Drive sẽ chưa đầy đủ. Lần đồng bộ sau sẽ tải tiếp phần còn thiếu.", "Dừng")) return;
    await post(`/api/servers/${s.id}/cloud/cancel`); toast("Đang dừng…"); tickSoon(); });
  if ($("#cSkip")) $("#cSkip").onclick = guard(async () => { await post(`/api/servers/${s.id}/cloud/skip`); s.cloud.pending = false; updateHeader(); });
}
async function saveCurrent() { const t = TABS[S.tab]; if (t && t.save) await t.save(); }

// ============================================================ các tab
const TABS = {};

// ------------------------------------------------------------ Tổng quan
function spark(points, max, color) {
  if (!points.length) return '<svg></svg>';
  const w = 200, h = 36, n = points.length;
  const pts = points.map((v, i) => `${(i / Math.max(1, n - 1) * w).toFixed(1)},${(h - 2 - (Math.min(v, max) / (max || 1)) * (h - 4)).toFixed(1)}`).join(" ");
  return `<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none"><polyline fill="none" stroke="${color}" stroke-width="1.6" points="${pts}" vector-effect="non-scaling-stroke"/></svg>`;
}
TABS.overview = {
  init(s) {
    $("#tabBody").innerHTML = `<div class="actions" style="margin:0 0 16px">
        <button class="btn primary" id="aStart">▶ Bật</button><button class="btn" id="aRestart">⟳ Khởi động lại</button>
        <button class="btn" id="aStop">■ Tắt</button><button class="btn danger" id="aKill" title="Tắt ngay, không lưu world">✕ Buộc tắt</button></div>
      <div class="stats" id="ovStats"></div><div id="ovMsgs"></div>
      <section class="card"><h3>Hoạt động gần đây</h3><div id="ovEvents" class="muted" style="font-size:13px"></div></section>`;
    $("#aStart").onclick = guard(async () => { if (dirty) await saveCurrent(); await post(`/api/servers/${s.id}/start`); toast("Đang bật server…"); tickSoon(); });
    $("#aStop").onclick = guard(() => stopServer(cur() || s));
    $("#aRestart").onclick = guard(async () => {
      const pl = cur()?.players?.online || 0;
      if (!await confirmBox("Khởi động lại?", pl ? `Đang có ${pl} người chơi, họ sẽ bị văng ra trong lúc khởi động lại.` : "Server sẽ tắt rồi bật lại.", "Khởi động lại")) return;
      await post(`/api/servers/${s.id}/restart`); toast("Đang khởi động lại…"); tickSoon(); });
    $("#aKill").onclick = guard(async () => {
      if (!await confirmBox("Buộc tắt?", "Tắt ngay lập tức, không lưu world. Chỉ dùng khi server bị treo.", "Buộc tắt", true)) return;
      await post(`/api/servers/${s.id}/kill`); tickSoon(); });
    this.tick();
  },
  async tick() {
    const s = cur(); if (!s || !$("#ovStats")) return;
    let d; try { d = await api(`/api/servers/${s.id}`); } catch (e) { return; }
    S.detail = d;
    const run = d.status === "running", busy = d.status === "busy";
    $("#aStart").disabled = run || busy; $("#aStop").disabled = !run || busy; $("#aRestart").disabled = !run || busy; $("#aKill").disabled = !run;
    const st = d.stats || {}, hist = st.hist || [], ram = (d.config.ram_mb || 0) * 1048576;
    const up = d.started ? fmtDur(Date.now() / 1000 - d.started) : "—";
    $("#ovStats").innerHTML = `
      <div class="stat"><div class="k">Trạng thái</div><div class="v">${esc(statusText(d))}</div><div class="muted" style="font-size:12px">${run ? "Đã chạy " + up : (d.last_exit === "crash" ? "Lần tắt gần nhất: crash" : "&nbsp;")}</div></div>
      <div class="stat"><div class="k">Người chơi</div><div class="v">${run && d.players ? `${d.players.online}<small> / ${d.players.max}</small>` : "—"}</div>
        <div class="muted" style="font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${run && d.players && d.players.names.length ? esc(d.players.names.join(", ")) : "&nbsp;"}</div></div>
      <div class="stat"><div class="k">CPU</div><div class="v">${run ? (st.cpu || 0).toFixed(0) + "<small> %</small>" : "—"}</div>${spark(hist.map(h => h[1]), Math.max(100, ...hist.map(h => h[1])), "#5b9bd5")}</div>
      <div class="stat"><div class="k">RAM</div><div class="v">${run ? fmtSize(st.mem) : "—"}<small> / ${fmtSize(ram)}</small></div>${spark(hist.map(h => h[2]), ram, "#5fb35f")}</div>
      <div class="stat"><div class="k">Dung lượng</div><div class="v">${st.disk != null ? fmtSize(st.disk) : "…"}</div><div class="muted" style="font-size:12px">${d.backups_count} bản sao lưu</div></div>`;
    let msgs = "";
    const m = d.meta || {};
    if (d.ip_changed) msgs += `<div class="msg err">IP máy đã đổi từ <b>${esc(d.ip_changed.old)}</b> sang <b>${esc(d.ip_changed.now)}</b> sau khi bật server. Link tải resource pack trong server vẫn trỏ về IP cũ nên người chơi mới vào sẽ không tải được pack${d.config.rp_force ? " và bị chặn vào server" : ""}. Khởi động lại server để cập nhật link (nên đặt IP cố định cho máy trong router).</div>`;
    if (d.needs_install) msgs += `<div class="msg note">Đã đổi loại/phiên bản server. Lần bật tới app sẽ tự cài lại, hoặc vào tab Cấu hình bấm <b>Cài lại</b>.</div>`;
    if (!d.version && !["bungeecord", "bedrock", "custom"].includes(d.type)) msgs += `<div class="msg note">Server chưa có phiên bản Minecraft. Chọn trong tab Cấu hình.</div>`;
    if (!run && d.last_exit === "crash") msgs += `<div class="msg err">Server bị tắt đột ngột (crash). Xem tab Console để biết lý do.${d.config.restart_on_crash ? "" : " Có thể bật <b>Tự bật lại khi crash</b> trong Cấu hình."}</div>`;
    if (m.source === "map") {
      msgs += `<div class="msg info">Map gốc: <b>${esc(m.zip_name || "")}</b>${m.detected_version ? " · lưu ở bản " + esc(m.detected_version) : ""}${(m.datapacks || []).length ? " · datapack: " + esc(m.datapacks.join(", ")) : ""}</div>`;
      (m.warnings || []).forEach(w => msgs += `<div class="msg note">${esc(w)}</div>`);
      if (m.detected_version && d.version && m.detected_version !== d.version) msgs += `<div class="msg note">Map lưu ở bản ${esc(m.detected_version)} nhưng server chạy ${esc(d.version)}. Chạy bản mới hơn sẽ nâng cấp world (một chiều).</div>`;
    }
    if (m.source === "modpack" && m.modpack) msgs += `<div class="msg info">Modpack: <b>${esc(m.modpack.name)}</b> ${esc(m.modpack.version || "")}. Người chơi cần cài đúng modpack này trên máy (Prism → Thêm → Modrinth).</div>`;
    if (run && d.java) msgs += `<div class="muted" style="font-size:12.5px;margin:6px 0">Đang chạy bằng ${esc(d.java)}. Người chơi phải mở đúng bản ${esc(d.version || "")}${["fabric", "quilt", "forge", "neoforge"].includes(d.type) ? " và có cùng bộ mod bắt buộc" : ""}.</div>`;
    $("#ovMsgs").innerHTML = msgs;
    $("#ovEvents").innerHTML = (d.events || []).length ? d.events.map(e => `<div>${esc(fmtTime(e.t))} · ${esc(e.msg)}</div>`).join("") : "Chưa có sự kiện.";
  },
};

// ------------------------------------------------------------ Console
TABS.console = {
  init(s) {
    $("#tabBody").innerHTML = `<div class="toolbar"><div class="search"><input class="in" id="logQ" placeholder="Lọc dòng log… (vd: ERROR, tên người chơi)"></div>
        <label class="chk"><input type="checkbox" id="logAuto" checked>Tự cuộn</label><button class="btn small" id="logClr">Xoá màn hình</button>
        <a class="btn small" href="/api/servers/${s.id}/download?path=console.log">⤓ Tải log</a></div><pre class="log" id="log"></pre>
      <form class="cmd" id="cmdForm"><input class="in" id="cmdIn" placeholder="Gõ lệnh server (không cần dấu /), ↑↓ để xem lệnh cũ" autocomplete="off">
      <button class="btn">Gửi</button></form>
      <div class="row" style="margin-top:8px">${(s.type === "bedrock" ? ["list", "save hold", "save resume"] : tinfo(s.type).proxy ? ["glist", "plugins"] : ["list", "save-all", "tps", "time set day", "weather clear"])
        .map(c => `<button class="btn small" data-c="${esc(c)}">${esc(c)}</button>`).join("")}</div>`;
    logOffset = -1; logFor = s.id;
    const send = guard(async cmd => { await post(`/api/servers/${s.id}/command`, {cmd}); cmdHist.unshift(cmd); cmdIdx = -1; });
    $("#cmdForm").onsubmit = e => { e.preventDefault(); const v = $("#cmdIn").value.trim(); if (!v) return; $("#cmdIn").value = ""; send(v); };
    $("#cmdIn").onkeydown = e => {
      if (e.key === "ArrowUp" && cmdIdx < cmdHist.length - 1) { cmdIdx++; $("#cmdIn").value = cmdHist[cmdIdx]; e.preventDefault(); }
      if (e.key === "ArrowDown") { cmdIdx = Math.max(-1, cmdIdx - 1); $("#cmdIn").value = cmdIdx < 0 ? "" : cmdHist[cmdIdx]; e.preventDefault(); }
    };
    $$("[data-c]").forEach(b => b.onclick = () => send(b.dataset.c));
    $("#logClr").onclick = () => { $("#log").innerHTML = ""; };
    $("#logQ").oninput = () => { const q = $("#logQ").value.toLowerCase(); $$("#log > div").forEach(x => x.classList.toggle("hidden", !!q && !x.textContent.toLowerCase().includes(q))); };
    this.tick();
  },
  async tick() {
    const s = cur(); const el = $("#log"); if (!s || !el || logFor !== s.id) return;
    let r; try { r = await api(`/api/servers/${s.id}/log?offset=${logOffset}`); } catch (e) { return; }
    if (r.text) {
      const atBottom = ($("#logAuto") ? $("#logAuto").checked : true) && (el.scrollHeight - el.scrollTop - el.clientHeight < 80 || logOffset < 0);
      const q = ($("#logQ")?.value || "").toLowerCase();
      const lines = r.text.replace(/\x1b\[[0-9;]*m/g, "").split("\n"); if (lines[lines.length - 1] === "") lines.pop();
      const html = lines.map(l => { const cls = /ERROR|FATAL|Exception|SEVERE/.test(l) ? "le" : /WARN/.test(l) ? "lw" : /joined the game|logged in|Done \(/.test(l) ? "lj" : "";
        return `<div class="${cls}${q && !l.toLowerCase().includes(q) ? " hidden" : ""}">${esc(l) || "&nbsp;"}</div>`; }).join("");
      el.insertAdjacentHTML("beforeend", html);
      while (el.childElementCount > 5000) el.firstElementChild.remove();
      if (atBottom) el.scrollTop = el.scrollHeight;
    }
    logOffset = r.offset;
  },
};

// ------------------------------------------------------------ ô cài đặt dùng chung
function optRow({key, label, desc, type, opts, value, changed, placeholder}) {
  let ctl;
  if (type === "bool") ctl = `<label class="switch"><input type="checkbox" data-key="${esc(key)}" ${value === true || value === "true" ? "checked" : ""}><span></span></label>`;
  else if (type === "select") {
    const list = (opts || []).slice(); if (value && !list.includes(String(value))) list.unshift(String(value));
    ctl = `<select class="in" data-key="${esc(key)}">${value === "" || value == null ? '<option value="">(mặc định)</option>' : ""}${list.map(o => `<option ${String(value) === o ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`;
  } else ctl = `<input class="in" data-key="${esc(key)}" type="${type === "int" ? "number" : type === "password" ? "password" : "text"}" value="${esc(value ?? "")}"
      ${type === "int" && opts ? `min="${opts[0]}" max="${opts[1]}"` : ""} placeholder="${esc(placeholder || "")}">`;
  return `<div class="opt ${changed ? "changed" : ""}" data-search="${esc((label + " " + key + " " + (desc || "")).toLowerCase())}">
    <div class="l"><b>${esc(label || key)} <code>${esc(key)}</code></b>${desc ? `<small>${esc(desc)}</small>` : ""}</div><div class="c">${ctl}</div></div>`;
}
function bindSearch(input, root) {
  input.oninput = () => { const q = input.value.trim().toLowerCase();
    $$(".opt", root).forEach(o => o.classList.toggle("hidden", !!q && !o.dataset.search.includes(q)));
    $$("section.card", root).forEach(sec => { const any = $$(".opt", sec).some(o => !o.classList.contains("hidden")); if ($$(".opt", sec).length) sec.classList.toggle("hidden", !any); }); };
}
const readCtl = el => el.type === "checkbox" ? (el.checked ? "true" : "false") : el.value;

// MOTD: & hoặc § -> màu
const MC_COLORS = {0: "#000", 1: "#00a", 2: "#0a0", 3: "#0aa", 4: "#a00", 5: "#a0a", 6: "#fa0", 7: "#aaa", 8: "#555", 9: "#55f", a: "#5f5", b: "#5ff", c: "#f55", d: "#f5f", e: "#ff5", f: "#fff"};
const motdDecode = s => String(s || "").replace(/\\u00a7/gi, "§").replace(/\\n/g, "\n");
const motdToEdit = s => motdDecode(s).replace(/§/g, "&");
const motdToFile = s => String(s || "").replace(/&([0-9a-fk-or])/gi, "\\u00A7$1").replace(/§/g, "\\u00A7").replace(/\n/g, "\\n");
function motdHtml(text) {
  let out = "", style = {color: "#aaa"}, buf = "";
  const flush = () => { if (buf) out += `<span style="color:${style.color};${style.b ? "font-weight:700;" : ""}${style.i ? "font-style:italic;" : ""}${style.u || style.s ? `text-decoration:${style.u ? "underline " : ""}${style.s ? "line-through" : ""};` : ""}">${esc(buf)}</span>`; buf = ""; };
  const t = motdDecode(text).replace(/&([0-9a-fk-or])/gi, "§$1");
  for (let i = 0; i < t.length; i++) {
    if (t[i] === "§" && i + 1 < t.length) { flush(); const c = t[++i].toLowerCase();
      if (MC_COLORS[c]) style = {color: MC_COLORS[c]}; else if (c === "l") style.b = 1; else if (c === "o") style.i = 1;
      else if (c === "n") style.u = 1; else if (c === "m") style.s = 1; else if (c === "r") style = {color: "#aaa"}; continue; }
    if (t[i] === "\n") { flush(); out += "<br>"; continue; }
    buf += t[i];
  }
  flush(); return out || '<span style="color:#666">A Minecraft Server</span>';
}

// ------------------------------------------------------------ Cài đặt game (server.properties)
TABS.settings = {
  async init(s) {
    let p, d; try { [p, d] = await Promise.all([api(`/api/servers/${s.id}/properties`), api(`/api/servers/${s.id}`)]); } catch (e) { return toast(e.message, true); }
    this.s = s; this.d = d;
    const v = p.values, changed = new Set(Object.keys(d.config.props || {}));
    const groups = {};
    p.schema.forEach(f => { if (p.file_exists && !(f.key in v) && !changed.has(f.key)) return; (groups[f.group] = groups[f.group] || []).push(f); });
    const bed = s.type === "bedrock";
    $("#tabBody").innerHTML = `
      ${d.status === "running" ? '<div class="msg note">Server đang chạy: thay đổi lưu vào file ngay nhưng chỉ có tác dụng từ lần bật sau. App không tự khởi động lại server.</div>' : ""}
      ${p.file_exists ? "" : '<div class="msg info">Server chưa bật lần nào nên chưa có đủ các khoá. Bật một lần, app sẽ hiện toàn bộ khoá mà phiên bản này hỗ trợ.</div>'}
      ${bed ? "" : `<section class="card"><h3>Hiển thị trong danh sách server</h3>
        <div class="motd-prev"><div class="ic" id="mIcon"></div><div><div class="nm">${esc(d.name)}</div><div id="mPrev"></div></div></div>
        <div class="row" style="margin-top:10px;align-items:flex-start"><textarea class="in mono grow" id="motdIn" rows="2" style="resize:vertical" placeholder="Dùng &a, &l ... để tô màu, Enter để xuống dòng">${esc(motdToEdit(v.motd || ""))}</textarea>
          <button class="btn" id="mIconBtn">Đổi icon…</button></div>
        <div class="row" style="margin-top:8px;gap:4px">${Object.entries(MC_COLORS).map(([k, c]) => `<button class="btn small" data-mc="${k}" title="&${k}" style="padding:2px 7px"><span style="color:${c};text-shadow:0 0 1px #000">■</span>${k}</button>`).join("")}
          <button class="btn small" data-mc="l"><b>B</b></button><button class="btn small" data-mc="o"><i>I</i></button><button class="btn small" data-mc="n"><u>U</u></button><button class="btn small" data-mc="r">reset</button></div></section>`}
      <div class="toolbar"><div class="search"><input class="in" id="pQ" placeholder="Tìm cài đặt… (vd: pvp, tầm nhìn, whitelist)"></div></div>
      <div id="pGroups">${Object.entries(groups).map(([g, fs]) => `<section class="card"><h3>${esc(g)}</h3>${fs.filter(f => !(bed === false && f.key === "motd")).map(f =>
        optRow(Object.assign({}, f, {value: v[f.key] ?? "", changed: changed.has(f.key)}))).join("")}</section>`).join("")}
        ${p.extra.length ? `<section class="card"><h3>Khoá khác của phiên bản này <span class="hint">giữ nguyên nếu không rõ</span></h3>${p.extra.map(k => optRow({key: k, label: k, type: ["true", "false"].includes(v[k]) ? "bool" : /^-?\d+$/.test(v[k]) ? "int" : "text", value: v[k], changed: changed.has(k)})).join("")}</section>` : ""}
        <section class="card"><h3>Thêm khoá tuỳ ý</h3><div class="row"><input class="in" id="nkK" placeholder="khoá" style="max-width:260px"><input class="in" id="nkV" placeholder="giá trị" style="max-width:260px"><button class="btn small" id="nkAdd">Thêm</button></div></section>
        ${!bed ? rpSection(d) : ""}</div>
      <div class="row" style="position:sticky;bottom:0;background:var(--bg);padding:10px 0;z-index:2"><button class="btn primary" id="pSave">Lưu cài đặt</button><span class="muted" id="pSt"></span></div>`;
    this.values = Object.assign({}, v);
    const mark = () => { dirty = true; $("#pSt").textContent = "Có thay đổi chưa lưu"; };
    $$("#pGroups [data-key]").forEach(el => { el.addEventListener("change", mark); el.addEventListener("input", mark); });
    bindSearch($("#pQ"), $("#pGroups"));
    if ($("#motdIn")) {
      const upd = () => $("#mPrev").innerHTML = motdHtml($("#motdIn").value);
      $("#motdIn").oninput = () => { upd(); mark(); }; upd(); this.icon();
      $("#mIconBtn").onclick = () => pickIcon(s);
      $$("[data-mc]").forEach(b => b.onclick = () => { const ta = $("#motdIn"), a = ta.selectionStart; ta.setRangeText("&" + b.dataset.mc, a, ta.selectionEnd, "end"); ta.focus(); upd(); mark(); });
    }
    $("#nkAdd").onclick = () => { const k = $("#nkK").value.trim(); if (!k) return;
      $("#nkK").closest("section").insertAdjacentHTML("beforebegin", `<section class="card"><h3>Khoá mới</h3>${optRow({key: k, label: k, type: "text", value: $("#nkV").value, changed: true})}</section>`);
      $("#nkK").value = $("#nkV").value = ""; mark(); };
    bindRp(s, d, mark);
    $("#pSave").onclick = guard(() => this.save());
    dirty = false;
  },
  icon() { const s = cur(); if ($("#mIcon") && s) $("#mIcon").innerHTML = s.has_icon ? `<img src="/api/servers/${s.id}/icon?v=${S.iconV || 0}">` : ""; },
  async save() {
    const s = cur(); if (!s || !$("#pSave")) return;
    const vals = Object.assign({}, this.values);
    $$("#pGroups [data-key]").forEach(el => vals[el.dataset.key] = readCtl(el));
    if ($("#motdIn")) vals.motd = motdToFile($("#motdIn").value);
    const r = await post(`/api/servers/${s.id}/properties`, {values: vals});
    if ($("#rpOn")) await post(`/api/servers/${s.id}/config`, {rp_enabled: $("#rpOn").checked, rp_force: $("#rpForce").checked, rp_port: +$("#rpPort").value || 8088});
    dirty = false; $("#pSt").textContent = r.running ? "Đã lưu, có tác dụng từ lần bật sau" : "Đã lưu";
    toast("Đã lưu cài đặt"); await refreshState(); updateHeader();
  },
};
function rpSection(d) {
  const c = d.config;
  return `<section class="card"><h3>Resource pack <span class="hint">${d.rp_file ? "đã có pack" : "chưa có pack"}</span></h3>
    <div class="opt"><div class="l"><b>Gửi pack cho người chơi</b><small>App phát pack qua web nội bộ, người chơi được hỏi tải khi vào.</small></div><div class="c"><label class="switch"><input type="checkbox" id="rpOn" ${c.rp_enabled ? "checked" : ""} ${d.rp_file ? "" : "disabled"}><span></span></label></div></div>
    <div class="opt"><div class="l"><b>Bắt buộc tải</b><small>Từ chối tải là không vào được server.</small></div><div class="c"><label class="switch"><input type="checkbox" id="rpForce" ${c.rp_force ? "checked" : ""} ${d.rp_file ? "" : "disabled"}><span></span></label></div></div>
    <div class="opt"><div class="l"><b>Cổng phát pack</b><small>TCP, nhớ mở trên tường lửa nếu có.</small></div><div class="c"><input class="in" type="number" id="rpPort" value="${esc(c.rp_port)}"></div></div>
    <div class="row" style="margin-top:8px"><button class="btn small" id="rpUp">${d.rp_file ? "Thay pack khác…" : "Tải pack lên…"}</button></div></section>`;
}
function bindRp(s, d, mark) {
  ["rpOn", "rpForce", "rpPort"].forEach(id => { if ($("#" + id)) $("#" + id).addEventListener("change", mark); });
  if ($("#rpUp")) $("#rpUp").onclick = () => { const i = document.createElement("input"); i.type = "file"; i.accept = ".zip";
    i.onchange = guard(async () => { const f = i.files[0]; if (!f) return; toast("Đang tải pack lên…"); await sendFile(`/api/servers/${s.id}/rp`, f); toast("Đã cập nhật resource pack"); renderServer(); }); i.click(); };
}

// ------------------------------------------------------------ Gamerule
TABS.gamerules = {
  async init(s) {
    let g; try { g = await api(`/api/servers/${s.id}/gamerules`); } catch (e) { return toast(e.message, true); }
    if (!g.supported) { $("#tabBody").innerHTML = `<div class="msg info">${esc(g.reason)}</div>`; return; }
    if (!g.rules.length) { $("#tabBody").innerHTML = `<div class="msg info">${esc(g.empty_reason)}</div>`; return; }
    const named = g.rules.filter(r => r.label).sort((a, b) => a.label.localeCompare(b.label, "vi"));
    const raw = g.rules.filter(r => !r.label);
    const row = r => optRow({key: r.name, label: r.label || r.name, desc: r.desc, type: r.type === "bool" ? "bool" : r.type === "int" ? "int" : "text", value: r.value, changed: r.changed});
    $("#tabBody").innerHTML = `<div class="msg ${g.running ? "ok" : "info"}">${g.running ? "Server đang chạy: đổi gamerule có tác dụng <b>ngay lập tức</b>, không cần khởi động lại." : "Server đang tắt: thay đổi được lưu lại và app tự áp dụng ngay khi server bật xong."}</div>
      <div class="toolbar"><div class="search"><input class="in" id="gQ" placeholder="Tìm gamerule… (vd: giữ đồ, lửa, keep_inventory)"></div></div>
      <div id="gList"><section class="card"><h3>Thường dùng</h3>${named.map(row).join("")}</section>
      ${raw.length ? `<section class="card"><h3>Khác <span class="hint">tên gốc của game</span></h3>${raw.map(row).join("")}</section>` : ""}</div>`;
    bindSearch($("#gQ"), $("#gList"));
    $$("#gList [data-key]").forEach(el => el.addEventListener("change", guard(async () => {
      const value = el.type === "checkbox" ? el.checked : el.value;
      const r = await post(`/api/servers/${s.id}/gamerules/set`, {name: el.dataset.key, value});
      el.closest(".opt").classList.add("changed");
      toast(r.result === "applied" ? `Đã áp dụng ${el.dataset.key} ngay` : `Đã lưu ${el.dataset.key}, áp dụng khi bật server`);
    })));
  },
};

// ------------------------------------------------------------ Khởi động
const RAM_MAX = () => Math.max(2048, Math.floor((S.host.mem_total || 8 * 1073741824) / 1048576 / 256) * 256);
TABS.startup = {
  async init(s) {
    let d, st; try { [d, st] = await Promise.all([api(`/api/servers/${s.id}`), api(`/api/servers/${s.id}/startup`)]); } catch (e) { return toast(e.message, true); }
    if (!S.java.length) S.java = await api("/api/java").catch(() => []);
    const c = d.config, ti = tinfo(c.type), bed = c.type === "bedrock";
    const inst = d.installed;
    $("#tabBody").innerHTML = `
      ${d.status === "running" ? '<div class="msg note">Server đang chạy: thay đổi áp dụng ở lần bật sau. App không tự khởi động lại server.</div>' : ""}
      <section class="card"><h3>Phần mềm server <span id="upd"></span></h3>
        <div class="grid">
          <label class="f">Loại<select class="in" id="cType">${Object.entries(S.types).map(([k, t]) => `<option value="${k}" ${k === c.type ? "selected" : ""}>${esc(t.label)} · ${esc(t.group)}</option>`).join("")}</select></label>
          <label class="f">Phiên bản Minecraft<select class="in" id="cVer"><option>${esc(c.version || "")}</option></select></label>
          <label class="f" id="cBuildWrap">Build / loader<select class="in" id="cBuild"><option value="">Mới nhất (tự cập nhật khi cài lại)</option></select></label>
        </div>
        <div class="row" style="margin-top:10px"><label class="chk"><input type="checkbox" id="cSnap">Hiện cả bản snapshot/beta</label></div>
        <div class="row" style="margin-top:12px"><button class="btn" id="cInstall">⤓ Cài lại / cập nhật file server</button>
          <span class="muted" style="font-size:12.5px">${inst ? `Đang cài: <b>${esc(tinfo(inst.type).label || inst.type)} ${esc(inst.version || "")}${inst.build ? " · build " + esc(inst.build) : ""}</b>` : c.type === "vanilla" ? "Vanilla dùng server jar gốc của Mojang, app tự tải và kiểm tra mỗi lần bật." : "Chưa cài, lần bật đầu sẽ tự cài."}
          · World, plugin, mod và cấu hình được giữ nguyên khi cài lại.</span></div></section>
      ${bed ? "" : `<section class="card"><h3>Bộ nhớ</h3>
        <div class="row"><input type="range" id="cRam" min="512" max="${RAM_MAX()}" step="256" value="${c.ram_mb}" style="flex:1"><b id="cRamV" style="width:80px;text-align:right"></b></div>
        <div class="muted" style="font-size:12.5px;margin-top:6px">Máy có ${fmtSize(S.host.mem_total)} RAM, còn trống ${fmtSize(S.host.mem_avail)}. Vanilla/Paper 2–4 GB là đủ cho nhóm nhỏ, modpack thường cần 6–8 GB.</div></section>
      <section class="card"><h3>Java</h3>
        <div class="opt"><div class="l"><b>Bản Java</b><small>Để "Tự chọn" thì app dùng đúng bản phiên bản Minecraft yêu cầu.</small></div><div class="c"><select class="in" id="cJava"><option value="auto">Tự chọn theo phiên bản</option>${S.java.map(j => `<option value="${esc(j.path)}" ${c.java === j.path ? "selected" : ""}>${esc(j.label)}</option>`).join("")}</select></div></div>
        <div class="opt"><div class="l"><b>Cờ tối ưu GC của Aikar</b><small>Bộ cờ PaperMC khuyên dùng, giảm giật lag do dọn bộ nhớ. Hợp với hầu hết server.</small></div><div class="c"><label class="switch"><input type="checkbox" id="cAikar" ${c.aikar ? "checked" : ""}><span></span></label></div></div>
        <div class="opt"><div class="l"><b>Tham số JVM thêm</b><small>Ví dụ <code>-Dfile.encoding=UTF-8</code>. Cách nhau bằng dấu cách.</small></div><div class="c" style="width:340px"><input class="in mono" id="cJvm" value="${esc(c.jvm_args || "")}"></div></div></section>`}
      ${ti.proxy ? `<section class="card"><h3>Mạng</h3><div class="opt"><div class="l"><b>Cổng proxy</b><small>Người chơi vào bằng cổng này. Danh sách server con sửa trong file <code>${c.type === "velocity" ? "velocity.toml" : "config.yml"}</code> ở tab Tệp.</small></div><div class="c"><input class="in" type="number" id="cPort" value="${esc(c.port)}"></div></div></section>` : ""}
      <section class="card"><h3>Tự động</h3>
        <div class="opt"><div class="l"><b>Tự bật khi mở app</b><small>Hợp với server muốn chạy thường trực.</small></div><div class="c"><label class="switch"><input type="checkbox" id="cAuto" ${c.autostart ? "checked" : ""}><span></span></label></div></div>
        <div class="opt"><div class="l"><b>Tự bật lại khi crash</b><small>Tối đa 3 lần trong 10 phút để tránh vòng lặp crash.</small></div><div class="c"><label class="switch"><input type="checkbox" id="cCrash" ${c.restart_on_crash ? "checked" : ""}><span></span></label></div></div>
        <div class="opt"><div class="l"><b>Số bản sao lưu giữ lại</b><small>Áp dụng cho sao lưu thủ công và theo lịch. 0 = giữ tất cả. Bản tự lưu khi tắt được giữ riêng.</small></div><div class="c"><input class="in" type="number" min="0" id="cKeep" value="${esc(c.backup_keep)}"></div></div></section>
      <section class="card"><h3>Lệnh khởi chạy <span class="hint">xem trước, cập nhật sau khi lưu</span></h3>
        ${st.cmd ? `<div class="cmdbox">${esc(st.cmd.map(a => /\s/.test(a) ? `"${a}"` : a).join(" "))}</div><div class="muted" style="font-size:12.5px;margin-top:6px">${esc(st.java || "")}</div>` : `<div class="muted">${esc(st.note || "")}</div>`}</section>
      <div class="row" style="position:sticky;bottom:0;background:var(--bg);padding:10px 0;z-index:2"><button class="btn primary" id="cSave">Lưu</button><span class="muted" id="cSt"></span></div>`;
    const mark = () => { dirty = true; $("#cSt").textContent = "Có thay đổi chưa lưu"; };
    $$("#tabBody input, #tabBody select").forEach(i => { if (i.id !== "cSnap") { i.addEventListener("input", mark); i.addEventListener("change", mark); } });
    if ($("#cRam")) { const r = () => $("#cRamV").textContent = (+$("#cRam").value / 1024).toFixed(2).replace(/\.?0+$/, "") + " GB"; $("#cRam").addEventListener("input", r); r(); }
    const loadBuilds = async keep => {
      const t = $("#cType").value; $("#cBuildWrap").style.display = tinfo(t).builds ? "" : "none";
      if (!tinfo(t).builds) return;
      $("#cBuild").innerHTML = '<option value="">Đang tải…</option>';
      try { const bs = await api(`/api/builds?type=${t}&version=${encodeURIComponent($("#cVer").value)}`);
        $("#cBuild").innerHTML = '<option value="">Mới nhất (tự cập nhật khi cài lại)</option>' + bs.map(b => `<option value="${esc(b.id)}" ${keep && b.id === c.build ? "selected" : ""}>${esc(b.label)}</option>`).join(""); }
      catch (e) { $("#cBuild").innerHTML = '<option value="">Mới nhất (tự cập nhật khi cài lại)</option>'; }
    };
    const loadVersions = async keep => {
      const t = $("#cType").value;
      try { const vs = await api(`/api/versions?type=${t}&snapshots=${$("#cSnap").checked ? 1 : 0}`);
        const want = keep ? c.version : (vs[0] || ""); const list = vs.includes(want) || !want ? vs : [want, ...vs];
        $("#cVer").innerHTML = (t === "custom" ? '<option value="">(không rõ)</option>' : "") + list.map(x => `<option ${x === want ? "selected" : ""}>${esc(x)}</option>`).join(""); }
      catch (e) { toast(e.message, true); }
      await loadBuilds(keep);
    };
    $("#cType").onchange = () => { mark(); loadVersions(false); };
    $("#cSnap").onchange = () => loadVersions(true);
    $("#cVer").onchange = () => { mark(); loadBuilds(false); };
    loadVersions(true);
    api(`/api/servers/${s.id}/update`).then(u => { if (u.available) $("#upd").innerHTML = `<span class="badge-new">Có build mới #${esc(u.latest)} (đang dùng #${esc(u.current)})</span>`; }).catch(() => {});
    $("#cInstall").onclick = guard(async () => {
      if (dirty) await this.save();
      if (cur()?.status === "running") return toast("Tắt server trước rồi mới cài lại.", true);
      if (!await confirmBox("Cài lại file server?", "Tải lại file server theo loại/phiên bản/build đang chọn. World, plugin, mod và cấu hình được giữ nguyên.", "Cài lại")) return;
      await post(`/api/servers/${s.id}/install`); toast("Đang cài…"); tickSoon(); });
    $("#cSave").onclick = guard(() => this.save());
    dirty = false;
  },
  async save() {
    const s = cur(); if (!s || !$("#cSave")) return;
    const body = {type: $("#cType").value, version: $("#cVer").value, build: tinfo($("#cType").value).builds ? $("#cBuild").value : "",
      autostart: $("#cAuto").checked, restart_on_crash: $("#cCrash").checked, backup_keep: +$("#cKeep").value};
    if ($("#cRam")) Object.assign(body, {ram_mb: +$("#cRam").value, java: $("#cJava").value, aikar: $("#cAikar").checked, jvm_args: $("#cJvm").value});
    if ($("#cPort")) body.port = +$("#cPort").value;
    const typeChanged = body.type !== s.type;
    await post(`/api/servers/${s.id}/config`, body);
    dirty = false; toast("Đã lưu"); await refreshState();
    if (typeChanged) renderServer(); else { updateHeader(); this.init(cur()); }
  },
};

// ------------------------------------------------------------ World
TABS.world = {
  async init(s) {
    let w; try { w = await api(`/api/servers/${s.id}/world`); } catch (e) { return toast(e.message, true); }
    const run = cur()?.status === "running";
    const max = Math.max(1, ...w.dims.map(x => x.size));
    $("#tabBody").innerHTML = `
      <div class="stats"><div class="stat"><div class="k">Thư mục world</div><div class="v" style="font-size:16px">${esc(w.level)}</div></div>
        <div class="stat"><div class="k">Tổng dung lượng</div><div class="v">${fmtSize(w.total)}</div></div>
        <div class="stat"><div class="k">Seed</div><div class="v mono" style="font-size:14px;word-break:break-all">${esc(w.seed || "ngẫu nhiên")}</div></div>
        <div class="stat"><div class="k">Datapack</div><div class="v">${w.datapacks.length}</div></div></div>
      ${w.exists ? `<section class="card"><h3>Các chiều</h3>${w.dims.map(x => `<div class="dimrow"><div style="width:230px"><b>${esc(x.label)}</b><div class="dim mono" style="font-size:11.5px">${esc(x.path)}</div></div>
          <div class="bar"><i style="width:${Math.max(1, x.size / max * 100)}%"></i></div><span class="mono muted" style="width:80px;text-align:right">${fmtSize(x.size)}</span>
          ${x.deletable ? `<button class="btn small danger" data-dim="${esc(x.id)}" ${run ? "disabled" : ""}>Xoá</button>` : '<span style="width:52px"></span>'}</div>`).join("")}
        <div class="muted" style="font-size:12.5px;margin-top:8px">Xoá Nether/End thì lần sau có người vào, game tự tạo lại chiều đó từ đầu. Hay dùng khi muốn làm mới Nether mà giữ thế giới chính.</div></section>`
        : `<div class="msg info">Chưa có world. Bật server một lần để tạo, hoặc tải world có sẵn lên bên dưới.</div>`}
      <section class="card"><h3>Sao chép world</h3><div class="row">
        <a class="btn ${w.exists ? "" : "hidden"}" href="/api/servers/${s.id}/world/download">⤓ Tải world về (.zip)</a>
        <button class="btn" id="wUp" ${run ? "disabled" : ""}>⤒ Thay bằng world khác (.zip)…</button>
        <button class="btn danger" id="wReset" ${run ? "disabled" : ""}>↺ Reset world</button></div>
        <div class="muted" style="font-size:12.5px;margin-top:8px">${run ? "Tắt server để thay hoặc reset world. " : ""}Thay world sẽ xoá world hiện tại, nên sao lưu trước. File zip có thể là world chơi đơn hoặc map tải trên mạng.</div></section>
      ${w.datapacks.length ? `<section class="card"><h3>Datapack trong world</h3><div class="mono" style="font-size:12.5px">${w.datapacks.map(esc).join("<br>")}</div></section>` : ""}`;
    $$("[data-dim]").forEach(b => b.onclick = guard(async () => {
      if (!await confirmBox("Xoá chiều này?", `${b.closest(".dimrow").querySelector("b").textContent} sẽ bị xoá và được tạo lại từ đầu khi có người vào.`, "Xoá", true)) return;
      await post(`/api/servers/${s.id}/world/delete_dim`, {id: b.dataset.dim}); toast("Đã xoá"); this.init(s); }));
    $("#wReset").onclick = () => serverMenu("reset");
    $("#wUp").onclick = () => { const i = document.createElement("input"); i.type = "file"; i.accept = ".zip";
      i.onchange = guard(async () => { const f = i.files[0]; if (!f) return;
        if (!await confirmBox("Thay world?", `World hiện tại sẽ bị thay bằng "${f.name}". Không khôi phục được nếu chưa sao lưu.`, "Thay world", true)) return;
        toast("Đang tải world lên…"); const r = await sendFile(`/api/servers/${s.id}/world/upload`, f);
        toast(`Đã thay world: ${r.info.name || f.name}${r.info.version ? " (bản " + r.info.version + ")" : ""}`); this.init(s); }); i.click(); };
  },
};

// ------------------------------------------------------------ Tệp
TABS.files = {
  init(s) { filesPath = ""; this.load(s, ""); },
  async load(s, path) {
    let r; try { r = await api(`/api/servers/${s.id}/files?path=${encodeURIComponent(path)}`); } catch (e) { return toast(e.message, true); }
    filesPath = r.path;
    const parts = r.path ? r.path.split("/") : [];
    const crumbs = [`<button data-p="">server</button>`].concat(parts.map((x, i) => `/<button data-p="${esc(parts.slice(0, i + 1).join("/"))}">${esc(x)}</button>`)).join("");
    $("#tabBody").innerHTML = `<section class="card">
      <div class="row" style="margin-bottom:10px"><div class="crumbs">${crumbs}</div><span class="grow"></span>
        <button class="btn small" id="fMk">+ Thư mục</button><button class="btn small" id="fNew">+ File</button><button class="btn small" id="fUp">⤒ Tải lên</button>
        <input type="file" id="fFile" multiple hidden><button class="btn small" id="fZip">Nén mục đã chọn</button><button class="btn small danger" id="fDel">Xoá mục đã chọn</button></div>
      <table class="t"><thead><tr><th style="width:28px"><input type="checkbox" id="fAll"></th><th>Tên</th><th>Dung lượng</th><th>Sửa lúc</th><th></th></tr></thead><tbody>
      ${r.path ? `<tr><td></td><td colspan="4"><span class="fname" data-up="1">⬑ ..</span></td></tr>` : ""}
      ${r.entries.map(e => `<tr><td><input type="checkbox" class="fsel" data-n="${esc(e.name)}"></td>
        <td><span class="fname" data-n="${esc(e.name)}" data-d="${e.dir ? 1 : 0}" data-e="${e.editable ? 1 : 0}">${e.dir ? "📁" : e.zip ? "🗜" : "📄"} ${esc(e.name)}</span></td>
        <td class="num">${e.dir ? "" : fmtSize(e.size)}</td><td class="num">${esc(fmtTime(e.mtime))}</td>
        <td style="text-align:right;white-space:nowrap">${e.zip ? `<button class="icon-btn" data-x="${esc(e.name)}" title="Giải nén">⇲</button>` : ""}
          ${e.dir ? "" : `<button class="icon-btn" data-dl="${esc(e.name)}" title="Tải về">⤓</button>`}
          <button class="icon-btn" data-rn="${esc(e.name)}" title="Đổi tên">✎</button><button class="icon-btn" data-rm="${esc(e.name)}" title="Xoá">✕</button></td></tr>`).join("")}
      </tbody></table>${r.entries.length ? "" : '<div class="muted" style="padding:14px">Thư mục trống.</div>'}</section>`;
    const j = n => (filesPath ? filesPath + "/" : "") + n;
    $$(".crumbs button").forEach(b => b.onclick = () => this.load(s, b.dataset.p));
    $$("[data-up]").forEach(b => b.onclick = () => this.load(s, parts.slice(0, -1).join("/")));
    $$(".fname[data-n]").forEach(b => b.onclick = () => {
      if (b.dataset.d === "1") return this.load(s, j(b.dataset.n));
      if (b.dataset.e === "1") return this.edit(s, j(b.dataset.n));
      location.href = `/api/servers/${s.id}/download?path=${encodeURIComponent(j(b.dataset.n))}`;
    });
    $$("[data-dl]").forEach(b => b.onclick = () => location.href = `/api/servers/${s.id}/download?path=${encodeURIComponent(j(b.dataset.dl))}`);
    $$("[data-x]").forEach(b => b.onclick = guard(async () => { await post(`/api/servers/${s.id}/files/extract`, {path: j(b.dataset.x)}); toast("Đã giải nén"); this.load(s, filesPath); }));
    $$("[data-rn]").forEach(b => b.onclick = guard(async () => { const n = await promptBox("Đổi tên", "Tên mới", b.dataset.rn); if (!n) return;
      await post(`/api/servers/${s.id}/files/rename`, {path: j(b.dataset.rn), name: n}); this.load(s, filesPath); }));
    $$("[data-rm]").forEach(b => b.onclick = guard(async () => { if (!await confirmBox("Xoá?", `Xoá "${b.dataset.rm}"? Không khôi phục được (trừ khi có bản sao lưu).`, "Xoá", true)) return;
      await post(`/api/servers/${s.id}/files/delete`, {paths: [j(b.dataset.rm)]}); this.load(s, filesPath); }));
    $("#fAll").onchange = e => $$(".fsel").forEach(c => c.checked = e.target.checked);
    const chosen = () => $$(".fsel").filter(c => c.checked).map(c => j(c.dataset.n));
    $("#fDel").onclick = guard(async () => { const c = chosen(); if (!c.length) return toast("Chưa chọn mục nào");
      if (!await confirmBox("Xoá các mục đã chọn?", c.join("\n"), "Xoá", true)) return;
      await post(`/api/servers/${s.id}/files/delete`, {paths: c}); this.load(s, filesPath); });
    $("#fZip").onclick = guard(async () => { const c = chosen(); if (!c.length) return toast("Chưa chọn mục nào");
      const n = await promptBox("Nén thành file zip", "Tên file", "archive.zip"); if (!n) return;
      await post(`/api/servers/${s.id}/files/compress`, {paths: c, name: n}); toast("Đã nén"); this.load(s, filesPath); });
    $("#fMk").onclick = guard(async () => { const n = await promptBox("Thư mục mới", "Tên thư mục"); if (!n) return; await post(`/api/servers/${s.id}/files/mkdir`, {path: j(n)}); this.load(s, filesPath); });
    $("#fNew").onclick = guard(async () => { const n = await promptBox("File mới", "Tên file", "new.txt"); if (!n) return; await post(`/api/servers/${s.id}/files/write`, {path: j(n), content: ""}); this.edit(s, j(n)); });
    $("#fUp").onclick = () => $("#fFile").click();
    $("#fFile").onchange = guard(async e => {
      for (const f of e.target.files) { toast("Đang tải lên " + f.name + "…");
        await api(`/api/servers/${s.id}/files/upload?dir=${encodeURIComponent(filesPath)}&name=${encodeURIComponent(f.name)}`, {method: "POST", body: f}); }
      toast("Đã tải lên"); this.load(s, filesPath); });
  },
  async edit(s, path) {
    let r; try { r = await api(`/api/servers/${s.id}/file?path=${encodeURIComponent(path)}`); } catch (e) { return toast(e.message, true); }
    $("#tabBody").innerHTML = `<div class="row" style="margin-bottom:10px"><button class="btn small" id="eBack">← Quay lại</button>
      <span class="mono">${esc(path)}</span><span class="grow"></span><span class="muted" id="eSt"></span><button class="btn primary" id="eSave">Lưu (Ctrl+S)</button></div>
      <textarea class="editor" id="eTa" spellcheck="false"></textarea>
      ${path === "server.properties" ? '<div class="msg note">Một vài khoá do app quản lý (ở tab Cấu hình) sẽ được ghi đè mỗi lần bật server.</div>' : ""}`;
    $("#eTa").value = r.content;
    const save = guard(async () => { await post(`/api/servers/${s.id}/files/write`, {path, content: $("#eTa").value}); $("#eSt").textContent = "Đã lưu " + new Date().toLocaleTimeString("vi-VN"); });
    $("#eSave").onclick = save;
    $("#eTa").onkeydown = e => {
      if ((e.ctrlKey || e.metaKey) && e.key === "s") { e.preventDefault(); save(); }
      if (e.key === "Tab") { e.preventDefault(); const t = e.target, a = t.selectionStart; t.setRangeText("  ", a, t.selectionEnd, "end"); }
    };
    $("#eBack").onclick = () => this.load(s, path.split("/").slice(0, -1).join("/"));
  },
};

// ------------------------------------------------------------ Plugin / Mod / Datapack
TABS.content = {
  async init(s) {
    const label = {plugin: "plugin", mod: "mod", datapack: "datapack"}[tinfo(s.type).content];
    $("#tabBody").innerHTML = `<section class="card"><h3>Đã cài <span class="hint" id="ctHint"></span><span class="grow"></span>
        <button class="btn small" id="ctUpd">Kiểm tra cập nhật</button><button class="btn small" id="ctUp">⤒ Tải file lên</button><input type="file" id="ctFile" multiple hidden accept=".jar,.zip"></h3>
        <div id="ctUpdates"></div><div id="ctList" class="muted">Đang tải…</div></section>
      <section class="card"><h3>Tìm ${label} trên Modrinth <span class="hint">chỉ hiện bản hợp với ${esc(s.type_label)} ${esc(s.version || "")}, tự cài thư viện phụ thuộc</span></h3>
        <form class="row" id="ctSearch"><input class="in grow" id="ctQ" placeholder="Tên ${label}… (để trống để xem phổ biến nhất)"><button class="btn">Tìm</button></form>
        <div id="ctHits"></div></section>
      ${s.status === "running" ? `<div class="msg note">Cài/gỡ ${label} xong cần khởi động lại server mới có tác dụng${label === "datapack" ? " (hoặc gõ lệnh reload)" : ""}.</div>` : ""}`;
    $("#ctUp").onclick = () => $("#ctFile").click();
    $("#ctFile").onchange = guard(async e => { for (const f of e.target.files) await api(`/api/servers/${s.id}/content/upload?name=${encodeURIComponent(f.name)}`, {method: "POST", body: f}); toast("Đã tải lên"); this.list(s); });
    $("#ctSearch").onsubmit = e => { e.preventDefault(); this.search(s, $("#ctQ").value, 0); };
    $("#ctUpd").onclick = guard(async () => {
      $("#ctUpdates").innerHTML = '<div class="muted">Đang kiểm tra…</div>';
      const ups = await api(`/api/servers/${s.id}/content/updates`);
      $("#ctUpdates").innerHTML = ups.length ? `<div class="msg info">${ups.length} bản cập nhật: ${ups.map(u => `<div class="row" style="margin-top:4px">${esc(u.title)} <span class="mono dim">${esc(u.from)} → ${esc(u.to)}</span>
        <button class="btn small" data-uv="${esc(u.version_id)}" data-up="${esc(u.project_id)}">Cập nhật</button></div>`).join("")}</div>` : '<div class="msg ok">Tất cả đã là bản mới nhất.</div>';
      $$("[data-uv]").forEach(b => b.onclick = guard(async () => { b.disabled = true; await post(`/api/servers/${s.id}/content/install`, {project_id: b.dataset.up, version_id: b.dataset.uv}); toast("Đã cập nhật"); b.closest(".row").remove(); this.list(s); }));
    });
    this.list(s); this.search(s, "", 0);
  },
  async list(s) {
    let r; try { r = await api(`/api/servers/${s.id}/content`); } catch (e) { return; }
    $("#ctHint").textContent = `${r.items.length} mục`;
    $("#ctList").innerHTML = r.items.length ? `<table class="t"><thead><tr><th>Tên</th><th>Phiên bản</th><th>Dung lượng</th><th></th></tr></thead><tbody>
      ${r.items.map(i => `<tr style="${i.enabled ? "" : "opacity:.5"}"><td>${esc(i.title)}<div class="dim mono" style="font-size:11.5px">${esc(i.file)}</div></td>
        <td class="num">${esc(i.version || "")}</td><td class="num">${i.dir ? "thư mục" : fmtSize(i.size)}</td>
        <td style="text-align:right;white-space:nowrap"><button class="btn small" data-tg="${esc(i.file)}">${i.enabled ? "Tắt" : "Bật"}</button>
        <button class="btn small danger" data-rm="${esc(i.file)}">Gỡ</button></td></tr>`).join("")}</tbody></table>` : '<div class="muted">Chưa cài gì.</div>';
    $$("[data-tg]", $("#ctList")).forEach(b => b.onclick = guard(async () => { await post(`/api/servers/${s.id}/content/toggle`, {file: b.dataset.tg}); this.list(s); }));
    $$("[data-rm]", $("#ctList")).forEach(b => b.onclick = guard(async () => { if (!await confirmBox("Gỡ?", `Gỡ ${b.dataset.rm}?`, "Gỡ", true)) return; await post(`/api/servers/${s.id}/content/remove`, {file: b.dataset.rm}); this.list(s); }));
  },
  async search(s, q, offset) {
    $("#ctHits").innerHTML = '<div class="muted" style="margin-top:10px">Đang tìm…</div>';
    let r; try { r = await api(`/api/servers/${s.id}/content/search?q=${encodeURIComponent(q)}&offset=${offset}`); } catch (e) { $("#ctHits").innerHTML = `<div class="msg err">${esc(e.message)}</div>`; return; }
    $("#ctHits").innerHTML = `<div class="hits">${r.hits.map(h => `<div class="hit">${h.icon ? `<img src="${esc(h.icon)}" alt="" loading="lazy">` : '<div class="noimg"></div>'}
      <div class="b"><div class="ti">${esc(h.title)}</div><div class="de">${esc(h.desc)}</div>
      <div class="me row">⤓ ${h.downloads.toLocaleString("vi-VN")} · ${esc(h.author || "")}<span class="grow"></span>
      ${h.installed ? '<span class="tag">đã cài</span>' : `<button class="btn small primary" data-ins="${esc(h.id)}">Cài</button>`}</div></div></div>`).join("")}</div>
      ${r.total > offset + 20 ? `<div class="row" style="margin-top:10px">${offset ? '<button class="btn small" id="ctPrev">← Trước</button>' : ""}<button class="btn small" id="ctNext">Tiếp →</button><span class="muted">${r.total.toLocaleString("vi-VN")} kết quả</span></div>` : ""}`;
    $$("[data-ins]").forEach(b => b.onclick = guard(async () => { b.disabled = true; b.textContent = "Đang cài…";
      try { const res = await post(`/api/servers/${s.id}/content/install`, {project_id: b.dataset.ins}); toast("Đã cài: " + res.installed.join(", ")); b.outerHTML = '<span class="tag">đã cài</span>'; this.list(s); }
      catch (e) { b.disabled = false; b.textContent = "Cài"; throw e; } }));
    if ($("#ctNext")) $("#ctNext").onclick = () => this.search(s, q, offset + 20);
    if ($("#ctPrev")) $("#ctPrev").onclick = () => this.search(s, q, Math.max(0, offset - 20));
  },
};

// ------------------------------------------------------------ Người chơi
TABS.players = {
  async init(s) { this.load(s); },
  async load(s) {
    let p; try { p = await api(`/api/servers/${s.id}/players`); } catch (e) { return toast(e.message, true); }
    const bed = p.bedrock;
    const row = (name, acts) => `<tr><td>${bed ? "" : `<img class="avatar" src="https://mc-heads.net/avatar/${encodeURIComponent(name)}/22" alt="" loading="lazy" onerror="this.style.visibility='hidden'">`}${esc(name)}</td><td style="text-align:right;white-space:nowrap">${acts.map(([a, l, d]) => `<button class="btn small ${d ? "danger" : ""}" data-a="${a}" data-n="${esc(name)}">${l}</button>`).join(" ")}</td></tr>`;
    const tbl = (title, list, acts, empty) => `<section class="card"><h3>${title} <span class="hint">${list.length}</span></h3>${list.length ? `<table class="t"><tbody>${list.map(n => row(n, acts)).join("")}</tbody></table>` : `<div class="muted">${empty}</div>`}</section>`;
    $("#tabBody").innerHTML = `
      ${p.running ? "" : `<div class="msg note">Server đang tắt. ${bed ? "Bật server để thao tác." : "Vẫn thêm/bỏ OP, whitelist, ban được: app sửa thẳng file (tra UUID theo online mode)."}</div>`}
      <section class="card"><h3>Thêm thao tác</h3><form class="row" id="plForm"><input class="in" id="plName" placeholder="Tên người chơi" style="max-width:240px">
        <button class="btn" data-f="op">Cho OP</button><button class="btn" data-f="whitelist_add">${bed ? "Thêm allowlist" : "Thêm whitelist"}</button>
        ${bed ? "" : '<button class="btn danger" data-f="ban">Cấm (ban)</button>'}<button class="btn" data-f="kick">Đuổi (kick)</button></form>
        ${bed ? "" : `<div class="muted" style="font-size:12.5px;margin-top:8px">Whitelist hiện ${p.whitelist_on ? "<b>đang bật</b>" : "đang tắt"} (bật/tắt ở tab Cấu hình).</div>`}</section>
      ${tbl("Đang online", p.online, [["kick", "Kick"], ["op", "OP"], ...(bed ? [] : [["ban", "Ban", 1]])], p.running ? (p.count ? `${p.count} người (server không cho xem tên)` : "Không có ai.") : "Server đang tắt.")}
      ${tbl("OP (quản trị)", p.ops.map(o => o.name || o.xuid), [["deop", "Bỏ OP"]], "Chưa có ai.")}
      ${tbl(bed ? "Allowlist" : "Whitelist", (bed ? p.allowlist : p.whitelist).map(o => o.name), [["whitelist_remove", "Bỏ"]], "Trống.")}
      ${bed ? "" : tbl("Bị cấm", p.banned.map(o => o.name), [["pardon", "Bỏ cấm"]], "Không có ai.")}`;
    const act = guard(async (action, name) => { const r = await post(`/api/servers/${s.id}/players/action`, {action, name}); toast(r.result === "sent" ? "Đã gửi lệnh" : "Đã lưu"); setTimeout(() => this.load(s), 800); });
    $$("[data-a]").forEach(b => b.onclick = () => act(b.dataset.a, b.dataset.n));
    $$("[data-f]").forEach(b => b.onclick = e => { e.preventDefault(); const n = $("#plName").value.trim(); if (!n) return toast("Nhập tên người chơi", true); act(b.dataset.f, n); });
  },
};

// ------------------------------------------------------------ Sao lưu
TABS.backups = {
  async init(s) {
    $("#tabBody").innerHTML = `<section class="card"><h3>Tự lưu khi tắt server</h3>
      <label class="chk"><input type="checkbox" id="bkAutoStop" ${s.config.backup_on_stop ? "checked" : ""}> Bật tự lưu sau mỗi lần tắt bình thường</label>
      <div class="muted" style="font-size:12.5px;margin-top:8px">Khi tắt bằng app hoặc lệnh /stop, app cập nhật một bản <b>autosave.zip</b>. Bản tự lưu cũ chỉ được thay sau khi bản mới nén và kiểm tra xong. Cần giữ app MC Host đang chạy.</div></section>
      <section class="card"><h3>☁ Đồng bộ lên Google Drive</h3>
      <label class="chk"><input type="checkbox" id="cOn" ${s.config.cloud_enabled ? "checked" : ""}> Mỗi lần tắt server thì hỏi có đồng bộ lên Drive không</label>
      <div class="row" style="margin-top:8px"><span class="muted" style="font-size:13px">Giữ lại bản cũ của</span>
        <input class="in" type="number" min="0" id="cKeep" value="${esc(s.config.cloud_keep ?? 3)}" style="width:70px">
        <span class="muted" style="font-size:13px">lần đồng bộ gần nhất (0 = giữ hết)</span><button class="btn small" id="cKeepSave">Lưu</button></div>
      <div class="muted" style="font-size:12.5px;margin-top:8px">Đồng bộ <b>tăng dần</b> bằng rclone: lần đầu tải lên cả server, các lần sau chỉ tải file đã thay đổi. Bản mới nhất nằm ở <code id="cDest">…/current</code>, file bị thay/xoá được giữ ở <code>…/old/&lt;thời gian&gt;</code>. Chỉ đồng bộ khi server đã tắt nên world luôn nhất quán. Không lưu gì thêm trên máy.</div>
      <div id="cLast" class="muted" style="font-size:13px;margin-top:8px"></div>
      <div class="row" style="margin-top:10px"><button class="btn" id="cSyncNow">☁ Đồng bộ ngay</button><button class="btn danger" id="cRestore">Khôi phục từ Drive</button></div></section>
      <section class="card"><h3>Tạo bản sao lưu</h3><form class="row" id="bkForm"><input class="in" id="bkNote" placeholder="Ghi chú (tuỳ chọn)" style="max-width:320px"><button class="btn primary">Sao lưu ngay</button></form>
      <div class="muted" style="font-size:12.5px;margin-top:8px">Sao lưu được cả khi server đang chạy: app tạm dừng ghi world trong lúc nén. Không gồm thư viện tải lại được (libraries, versions, logs). Giữ tối đa ${esc(s.config.backup_keep)} bản thủ công/theo lịch (0 = giữ tất cả; đổi ở tab Cấu hình). Bản tự lưu khi tắt được giữ riêng.</div></section>
      <section class="card"><h3>Các bản sao lưu</h3><div id="bkList" class="muted">Đang tải…</div></section>`;
    $("#bkForm").onsubmit = guard(async e => { e.preventDefault(); await post(`/api/servers/${s.id}/backups/create`, {note: $("#bkNote").value}); $("#bkNote").value = ""; toast("Đang sao lưu…"); tickSoon(); setTimeout(() => this.list(s), 3000); });
    $("#bkAutoStop").onchange = guard(async () => {
      const input = $("#bkAutoStop"), enabled = input.checked;
      input.disabled = true;
      try {
        s.config = await post(`/api/servers/${s.id}/config`, {backup_on_stop: enabled});
        toast(enabled ? "Đã bật tự lưu khi tắt server" : "Đã tắt tự lưu khi tắt server");
      } catch (e) { input.checked = !enabled; throw e; }
      finally { input.disabled = false; }
    });
    $("#cOn").onchange = guard(async () => {
      const input = $("#cOn"), enabled = input.checked; input.disabled = true;
      try { s.config = await post(`/api/servers/${s.id}/config`, {cloud_enabled: enabled}); toast(enabled ? "Đã bật đồng bộ Drive" : "Đã tắt đồng bộ Drive"); }
      catch (e) { input.checked = !enabled; throw e; } finally { input.disabled = false; }
    });
    $("#cKeepSave").onclick = guard(async () => { s.config = await post(`/api/servers/${s.id}/config`, {cloud_keep: +$("#cKeep").value}); toast("Đã lưu"); });
    $("#cSyncNow").onclick = guard(async () => {
      if (cur()?.status !== "stopped") return toast("Tắt server trước rồi mới đồng bộ.", true);
      await post(`/api/servers/${s.id}/cloud/sync`); toast("Đang đồng bộ lên Drive…"); tickSoon(); });
    $("#cRestore").onclick = guard(async () => {
      if (cur()?.status !== "stopped") return toast("Tắt server trước rồi mới khôi phục.", true);
      if (!await confirmBox("Khôi phục từ Drive?", "Dữ liệu server trên máy (world, cấu hình) sẽ bị thay bằng bản mới nhất trên Drive. Thay đổi chưa đồng bộ sẽ mất.", "Khôi phục", true)) return;
      await post(`/api/servers/${s.id}/cloud/restore`); toast("Đang tải bản trên Drive về…"); tickSoon(); });
    this.cloudInfo(s);
    this.list(s);
  },
  async cloudInfo(s) {
    let d; try { d = await api(`/api/servers/${s.id}`); } catch (e) { return; }
    const ci = d.cloud_info; if (!ci || !$("#cDest")) return;
    $("#cDest").textContent = ci.dest + "/current";
    $("#cLast").innerHTML = ci.last ? `Lần gần nhất: ${esc(fmtTime(ci.last.t))} · ${ci.last.ok ? "✓ thành công" : `<span style="color:var(--bad,#e55)">✕ ${esc(ci.last.msg)}</span>`}` : "Chưa đồng bộ lần nào.";
  },
  async tick() {
    const s = cur(); if (!s || !$("#bkList")) return;
    const state = `${s.id}:${s.status}:${s.job?.t || ""}`;
    if (state !== this.lastState) { this.lastState = state; await this.list(s); this.cloudInfo(s); }
  },
  async list(s) {
    let r; try { r = await api(`/api/servers/${s.id}/backups`); } catch (e) { return; }
    const list = $("#bkList"); if (!list || cur()?.id !== s.id) return;
    list.innerHTML = r.length ? `<table class="t"><thead><tr><th>Thời gian</th><th>Ghi chú</th><th>Dung lượng</th><th></th></tr></thead><tbody>
      ${r.map(b => `<tr><td>${esc(fmtTime(b.time))}</td><td>${esc(b.note)}</td><td class="num">${fmtSize(b.size)}</td><td style="text-align:right;white-space:nowrap">
        <button class="btn small" data-rs="${esc(b.name)}">Khôi phục</button><a class="btn small" href="/api/servers/${s.id}/backups/download?name=${encodeURIComponent(b.name)}">Tải về</a>
        <button class="btn small danger" data-dl="${esc(b.name)}">Xoá</button></td></tr>`).join("")}</tbody></table>` : '<div class="muted">Chưa có bản nào.</div>';
    $$("[data-rs]").forEach(b => b.onclick = guard(async () => {
      if (cur()?.status === "running") return toast("Tắt server trước rồi mới khôi phục.", true);
      if (!await confirmBox("Khôi phục bản sao lưu?", "World và các file trong bản sao lưu sẽ thay thế dữ liệu hiện tại. Nên sao lưu bản hiện tại trước nếu cần.", "Khôi phục", true)) return;
      await post(`/api/servers/${s.id}/backups/restore`, {name: b.dataset.rs}); toast("Đang khôi phục…"); tickSoon(); }));
    $$("[data-dl]").forEach(b => b.onclick = guard(async () => { if (!await confirmBox("Xoá bản sao lưu?", b.dataset.dl, "Xoá", true)) return; await post(`/api/servers/${s.id}/backups/delete`, {name: b.dataset.dl}); this.list(s); }));
  },
};

// ------------------------------------------------------------ Lịch
const ACTIONS = {backup: "Sao lưu", restart: "Khởi động lại", stop: "Tắt server", start: "Bật server", command: "Chạy lệnh", say: "Gửi thông báo"};
TABS.schedules = {
  async init(s) {
    let d; try { d = await api(`/api/servers/${s.id}`); } catch (e) { return; }
    const list = d.config.schedules || [], st = d.schedule_state || {};
    const when = x => x.kind === "interval" ? `Mỗi ${x.minutes} phút` : `Lúc ${x.time} ${x.days && x.days.length ? x.days.map(i => WEEK[i]).join(", ") : "hằng ngày"}`;
    $("#tabBody").innerHTML = `<section class="card"><h3>Lịch đang có</h3>${list.length ? `<table class="t"><thead><tr><th>Tên</th><th>Khi nào</th><th>Làm gì</th><th>Lần chạy gần nhất</th><th></th></tr></thead><tbody>
      ${list.map(x => `<tr style="${x.enabled ? "" : "opacity:.5"}"><td>${esc(x.name || ACTIONS[x.action])}</td><td>${esc(when(x))}</td>
        <td>${esc(ACTIONS[x.action])}${x.payload ? `: <span class="mono">${esc(x.payload)}</span>` : ""}${x.warn ? ` <span class="dim">(báo trước ${x.warn}s)</span>` : ""}</td>
        <td class="num">${st[x.id] ? esc(fmtTime(st[x.id])) : "chưa"}</td>
        <td style="text-align:right;white-space:nowrap"><button class="btn small" data-run="${x.id}">Chạy ngay</button>
        <button class="btn small" data-tog="${x.id}" data-en="${x.enabled ? 1 : 0}">${x.enabled ? "Tạm dừng" : "Bật"}</button><button class="btn small danger" data-del="${x.id}">Xoá</button></td></tr>`).join("")}</tbody></table>` : '<div class="muted">Chưa có lịch nào.</div>'}</section>
      <section class="card"><h3>Thêm lịch</h3><form id="scForm"><div class="grid">
        <label class="f">Tên<input id="scName" placeholder="vd: Sao lưu đêm"></label>
        <label class="f">Làm gì<select id="scAct">${Object.entries(ACTIONS).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select></label>
        <label class="f">Lặp kiểu<select id="scKind"><option value="daily">Theo giờ trong ngày</option><option value="interval">Mỗi N phút</option></select></label>
        <label class="f" id="scTimeW">Giờ<input id="scTime" type="time" value="04:00"></label>
        <label class="f hidden" id="scMinW">Mỗi bao nhiêu phút<input id="scMin" type="number" min="1" value="60"></label>
        <label class="f hidden" id="scPayW">Nội dung<input id="scPay" placeholder="vd: say Chào mọi người"></label>
        <label class="f hidden" id="scWarnW">Báo trước người chơi (giây)<input id="scWarn" type="number" min="0" value="60"></label></div>
        <div class="row" id="scDays" style="margin-top:10px"><span class="muted" style="font-size:12.5px">Ngày (bỏ trống = mọi ngày):</span>${WEEK.map((w, i) => `<label class="chk"><input type="checkbox" value="${i}">${w}</label>`).join("")}</div>
        <div class="row" style="margin-top:12px"><button class="btn primary">Thêm lịch</button></div></form></section>`;
    const sync = () => { const k = $("#scKind").value, a = $("#scAct").value;
      $("#scTimeW").classList.toggle("hidden", k !== "daily"); $("#scDays").classList.toggle("hidden", k !== "daily"); $("#scMinW").classList.toggle("hidden", k !== "interval");
      $("#scPayW").classList.toggle("hidden", !["command", "say"].includes(a)); $("#scWarnW").classList.toggle("hidden", !["restart", "stop"].includes(a)); };
    $("#scKind").onchange = sync; $("#scAct").onchange = sync; sync();
    $("#scForm").onsubmit = guard(async e => { e.preventDefault();
      await post(`/api/servers/${s.id}/schedules`, {name: $("#scName").value, action: $("#scAct").value, kind: $("#scKind").value, time: $("#scTime").value,
        minutes: +$("#scMin").value, payload: $("#scPay").value, warn: ["restart", "stop"].includes($("#scAct").value) ? +$("#scWarn").value : 0,
        days: $$("#scDays input:checked").map(c => +c.value)});
      toast("Đã thêm lịch"); this.init(s); });
    $$("[data-run]").forEach(b => b.onclick = guard(async () => { await post(`/api/servers/${s.id}/schedules/${b.dataset.run}/run`); toast("Đã chạy"); this.init(s); }));
    $$("[data-tog]").forEach(b => b.onclick = guard(async () => { await post(`/api/servers/${s.id}/schedules/${b.dataset.tog}/update`, {enabled: b.dataset.en !== "1"}); this.init(s); }));
    $$("[data-del]").forEach(b => b.onclick = guard(async () => { if (!await confirmBox("Xoá lịch?", "", "Xoá", true)) return; await post(`/api/servers/${s.id}/schedules/${b.dataset.del}/delete`); this.init(s); }));
  },
};

// ============================================================ tạo server
function nextPort(def, udp) {
  const used = new Set(S.servers.filter(s => !!s.udp === !!udp).map(s => +s.port));
  let p = def; while (used.has(p)) p++; return p;
}
function openCreate(tab = "new") {
  const b = openModal(`<div class="row"><h2>Tạo server</h2><span class="grow"></span><button class="btn small" id="crClose">Đóng</button></div>
    <div class="mtabs"><button data-ct="new">Server mới</button><button data-ct="map">Từ map (.zip)</button><button data-ct="modpack">Modpack</button><button data-ct="folder">Thư mục server có sẵn</button></div>
    <div id="crBody"></div>`);
  $("#crClose", b).onclick = () => closeModal();
  $$("[data-ct]", b).forEach(x => x.onclick = () => showCreate(x.dataset.ct));
  showCreate(tab);
}
function showCreate(tab) {
  $$("[data-ct]").forEach(x => x.classList.toggle("on", x.dataset.ct === tab));
  ({new: crNew, map: crMap, modpack: crModpack, folder: crFolder})[tab]();
}
const ramSelect = (id, def) => `<select id="${id}" class="in">${[1024, 2048, 3072, 4096, 6144, 8192, 10240].map(v => `<option value="${v}" ${v === def ? "selected" : ""}>${v / 1024} GB</option>`).join("")}</select>`;
function created(id, msg) { closeModal(); toast(msg || "Đã tạo server"); refreshState().then(() => go(id, "overview")); }

function crNew() {
  const groups = {};
  Object.entries(S.types).forEach(([k, t]) => (groups[t.group] = groups[t.group] || []).push([k, t]));
  $("#crBody").innerHTML = `${Object.entries(groups).map(([g, ts]) => `<div class="group-label">${esc(g)}</div><div class="types">${ts.map(([k, t]) =>
      `<button type="button" class="tcard" data-ty="${k}"><b>${esc(t.label)}</b><span>${esc(t.desc)}</span></button>`).join("")}</div>`).join("")}
    <form id="nwForm" class="hidden" style="margin-top:16px"><div class="grid">
      <label class="f">Tên server<input class="in" id="nwName" placeholder="vd: Server sinh tồn"></label>
      <label class="f">Phiên bản<select class="in" id="nwVer"></select></label>
      <label class="f" id="nwBuildW">Build / loader<select class="in" id="nwBuild"><option value="">Mới nhất (tự chọn)</option></select></label>
      <label class="f">RAM tối đa${ramSelect("nwRam", 3072)}</label>
      <label class="f">Cổng<input class="in" id="nwPort" type="number"></label></div>
      <div class="row" style="margin-top:12px"><label class="chk"><input type="checkbox" id="nwSnap">Hiện snapshot/beta</label>
        <label class="chk" id="nwOnW"><input type="checkbox" id="nwOnline" checked>Online mode (bắt tài khoản chính hãng)</label></div>
      <div class="muted" style="font-size:12.5px;margin-top:10px" id="nwNote"></div>
      <div class="row" style="margin-top:14px"><button class="btn primary">Tạo và cài đặt</button></div></form>`;
  let type = null;
  const loadV = async () => {
    $("#nwVer").innerHTML = "<option>Đang tải…</option>";
    try { const vs = await api(`/api/versions?type=${type}&snapshots=${$("#nwSnap").checked ? 1 : 0}`);
      $("#nwVer").innerHTML = (type === "custom" ? '<option value="">(không rõ)</option>' : "") + vs.map(v => `<option>${esc(v)}</option>`).join(""); }
    catch (e) { $("#nwVer").innerHTML = ""; toast(e.message, true); }
    loadB();
  };
  const loadB = async () => {
    $("#nwBuildW").classList.toggle("hidden", !tinfo(type).builds);
    if (!tinfo(type).builds) return;
    $("#nwBuild").innerHTML = '<option value="">Đang tải…</option>';
    try { const bs = await api(`/api/builds?type=${type}&version=${encodeURIComponent($("#nwVer").value)}`);
      $("#nwBuild").innerHTML = '<option value="">Mới nhất (tự chọn)</option>' + bs.map(x => `<option value="${esc(x.id)}">${esc(x.label)}</option>`).join(""); }
    catch (e) { $("#nwBuild").innerHTML = '<option value="">Mới nhất (tự chọn)</option>'; }
  };
  $$("[data-ty]").forEach(c => c.onclick = () => {
    type = c.dataset.ty; const t = tinfo(type);
    $$("[data-ty]").forEach(x => x.classList.toggle("on", x === c));
    $("#nwForm").classList.remove("hidden");
    $("#nwPort").value = nextPort(t.port, t.udp);
    $("#nwOnW").classList.toggle("hidden", !!t.proxy);
    $("#nwNote").innerHTML = type === "custom" ? "Tạo xong vào tab <b>Tệp</b> tải file jar server lên, rồi bấm Bật."
      : type === "spigot" ? "Spigot được build ngay trên máy bằng BuildTools, lần đầu mất 5–10 phút."
      : t.proxy ? "Proxy chỉ chuyển người chơi tới các server con. Sau khi bật lần đầu, sửa danh sách server con ở tab Tệp."
      : type === "bedrock" ? "Bedrock dùng cổng UDP. Người chơi Bedrock (điện thoại, Win10, console) vào bằng IP này." : "";
    loadV();
  });
  $("#crBody").onchange = e => { if (e.target.id === "nwSnap") loadV(); if (e.target.id === "nwVer") loadB(); };
  $("#nwForm").onsubmit = guard(async e => { e.preventDefault();
    const btn = $("#nwForm button.primary"); btn.disabled = true;
    try { const r = await post("/api/servers", {type, name: $("#nwName").value, version: $("#nwVer").value, build: $("#nwBuild").value,
      ram: +$("#nwRam").value, port: +$("#nwPort").value, online: $("#nwOnline").checked});
      created(r.id, "Đã tạo server, đang cài đặt…"); } finally { btn.disabled = false; } });
}

function candList(kind, onPick) {
  return api("/api/candidates").then(cs => { cs = cs.filter(c => c.kind === kind);
    $("#cands").innerHTML = cs.length ? cs.map((c, i) => `<div class="cand"><span class="nm" title="${esc(c.path)}">${esc(c.name)}</span>
      <span class="muted mono" style="font-size:12px">${fmtSize(c.size)}</span>${c.imported ? '<span class="muted" style="font-size:12px">đã thêm</span>' : ""}
      <button class="btn small" data-i="${i}">Thêm</button></div>`).join("") : `<div class="muted" style="padding:8px 0">Không thấy file ${kind === "map" ? "map .zip" : "modpack .mrpack"} nào trong thư mục tải về.</div>`;
    $$("#cands [data-i]").forEach(b => b.onclick = () => onPick(cs[b.dataset.i], b)); });
}
function dropzone(el, accept, onFile) {
  el.onclick = () => { const i = document.createElement("input"); i.type = "file"; i.accept = accept; i.onchange = () => i.files[0] && onFile(i.files[0]); i.click(); };
  el.ondragover = e => { e.preventDefault(); el.classList.add("over"); };
  el.ondragleave = () => el.classList.remove("over");
  el.ondrop = e => { e.preventDefault(); el.classList.remove("over"); e.dataTransfer.files[0] && onFile(e.dataTransfer.files[0]); };
}
function crMap() {
  $("#crBody").innerHTML = `<div class="drop" id="mpDrop">Kéo thả file <b>.zip</b> của map vào đây, hoặc bấm để chọn</div>
    <div class="row"><label class="chk"><input type="checkbox" id="mpOnline" checked>Online mode (bắt tài khoản chính hãng)</label>
    <label class="chk"><input type="checkbox" id="mpDel" checked>Xoá file zip gốc trong thư mục tải về sau khi thêm</label></div>
    <div class="muted" style="font-size:12.5px;margin:10px 0 4px">App soi kỹ map trước khi thêm: phiên bản, datapack, resource pack, file lạ. Map trong thư mục tải về:</div><div id="cands" class="muted">Đang quét…</div>`;
  dropzone($("#mpDrop"), ".zip", guard(async f => { toast("Đang tải lên " + f.name + "…");
    const r = await sendFile(`/api/upload/map?online=${$("#mpOnline").checked ? 1 : 0}`, f); created(r.id, "Đã thêm map"); }));
  candList("map", guard(async (c, b) => { b.disabled = true; b.textContent = "Đang thêm…";
    try { const r = await post("/api/import/map", {path: c.path, online: $("#mpOnline").checked, delete_original: $("#mpDel").checked});
      created(r.id, "Đã thêm map" + ($("#mpDel").checked ? " và xoá file zip gốc" : "")); }
    catch (e) { b.disabled = false; b.textContent = "Thêm"; throw e; } }));
}
function crModpack() {
  $("#crBody").innerHTML = `<form class="row" id="mkForm"><input class="in grow" id="mkQ" placeholder="Tìm modpack trên Modrinth… (để trống xem phổ biến)"><button class="btn">Tìm</button></form>
    <div class="row" style="margin-top:10px"><label class="f" style="flex-direction:row;align-items:center;gap:8px">RAM ${ramSelect("mkRam", 6144)}</label>
      <label class="chk"><input type="checkbox" id="mkOnline" checked>Online mode</label></div>
    <div id="mkHits"></div>
    <div class="group-label">Hoặc dùng file .mrpack</div><div class="drop" id="mkDrop" style="padding:14px">Kéo thả file <b>.mrpack</b> vào đây</div><div id="cands" class="muted"></div>
    <div class="muted" style="font-size:12.5px;margin-top:8px">CurseForge chưa hỗ trợ vì cần khoá API riêng. Người chơi phải cài đúng modpack đó trên máy (Prism làm được).</div>`;
  const search = guard(async (q, offset = 0) => {
    $("#mkHits").innerHTML = '<div class="muted" style="margin-top:10px">Đang tìm…</div>';
    const r = await api(`/api/modpacks/search?q=${encodeURIComponent(q)}&offset=${offset}`);
    $("#mkHits").innerHTML = `<div class="hits">${r.hits.map(h => `<div class="hit">${h.icon ? `<img src="${esc(h.icon)}" alt="" loading="lazy">` : '<div class="noimg"></div>'}
      <div class="b"><div class="ti">${esc(h.title)}</div><div class="de">${esc(h.desc)}</div><div class="me row">${esc(h.loaders.join(", "))} · ${esc(h.versions.slice(-1)[0] || "")} · ⤓ ${h.downloads.toLocaleString("vi-VN")}<span class="grow"></span>
      <button type="button" class="btn small primary" data-pk="${esc(h.id)}" data-nm="${esc(h.title)}">Chọn</button></div></div></div>`).join("")}</div>`;
    $$("[data-pk]").forEach(b => b.onclick = guard(async () => {
      const vs = await api(`/api/modpacks/${b.dataset.pk}/versions`);
      const box = b.closest(".hit");
      box.insertAdjacentHTML("afterend", `<div class="hit" style="grid-column:1/-1;display:block"><b>${esc(b.dataset.nm)}</b> — chọn bản:
        <div class="row" style="margin-top:8px"><select class="in" id="mkVer" style="max-width:420px">${vs.map(v => `<option value="${v.id}">${esc(v.name)} · MC ${esc(v.game_versions.join(", "))} · ${esc(v.loaders.join(", "))}${v.type !== "release" ? " (" + v.type + ")" : ""}</option>`).join("")}</select>
        <button type="button" class="btn primary" id="mkGo">Tạo server</button></div></div>`);
      $("#mkGo").onclick = guard(async () => { $("#mkGo").disabled = true; $("#mkGo").textContent = "Đang tải modpack…";
        try { const r = await post("/api/modpacks/install", {version_id: $("#mkVer").value, name: b.dataset.nm, ram: +$("#mkRam").value, online: $("#mkOnline").checked});
          created(r.id, "Đã tạo server modpack, đang cài…"); } catch (e) { $("#mkGo").disabled = false; $("#mkGo").textContent = "Tạo server"; throw e; } });
    }));
  });
  $("#mkForm").onsubmit = e => { e.preventDefault(); search($("#mkQ").value); };
  dropzone($("#mkDrop"), ".mrpack", guard(async f => { toast("Đang tải lên " + f.name + "…"); const r = await sendFile(`/api/upload/mrpack?online=${$("#mkOnline").checked ? 1 : 0}`, f); created(r.id, "Đang cài modpack…"); }));
  candList("modpack", guard(async (c, b) => { b.disabled = true; const r = await post("/api/import/mrpack", {path: c.path, ram: +$("#mkRam").value, online: $("#mkOnline").checked}); created(r.id, "Đang cài modpack…"); }));
  search("");
}
function crFolder() {
  $("#crBody").innerHTML = `<p class="muted" style="margin-top:0">Đưa một thư mục server có sẵn trên máy (ví dụ server tự dựng trước đây) vào app. App tự nhận loại server, phiên bản và cách chạy.</p>
    <form id="fdForm"><div class="row"><input class="in grow" id="fdPath" placeholder="Đường dẫn, vd: ~/mc-server-wargames"><button type="button" class="btn" id="fdCheck">Kiểm tra</button></div>
    <div id="fdInfo"></div><div class="grid" style="margin-top:12px"><label class="f">Tên server<input class="in" id="fdName"></label></div>
    <div class="row" style="margin-top:12px"><label class="chk"><input type="radio" name="fdm" value="copy" checked>Sao chép (giữ thư mục gốc)</label>
      <label class="chk"><input type="radio" name="fdm" value="move">Chuyển hẳn vào app (tiết kiệm dung lượng)</label></div>
    <div class="row" style="margin-top:14px"><button class="btn primary">Nhập server</button></div></form>`;
  $("#fdCheck").onclick = guard(async () => {
    const d = await api(`/api/detect/folder?path=${encodeURIComponent($("#fdPath").value)}`);
    $("#fdInfo").innerHTML = `<div class="msg info">Nhận ra: <b>${esc(tinfo(d.type).label || d.type)}</b> ${esc(d.version || "(chưa rõ bản)")}${d.launch && d.launch.jar ? " · chạy bằng " + esc(d.launch.jar) : ""}</div>`;
    if (!$("#fdName").value) $("#fdName").value = $("#fdPath").value.replace(/\/+$/, "").split("/").pop();
  });
  $("#fdForm").onsubmit = guard(async e => { e.preventDefault();
    const move = $("input[name=fdm]:checked").value === "move";
    if (move && !await confirmBox("Chuyển hẳn thư mục?", "Thư mục gốc sẽ được chuyển vào app và không còn ở chỗ cũ.", "Chuyển")) return;
    const btn = $("#fdForm button.primary"); btn.disabled = true; btn.textContent = "Đang nhập…";
    try { const r = await post("/api/import/folder", {path: $("#fdPath").value, name: $("#fdName").value, move}); created(r.id, "Đã nhập server"); }
    finally { btn.disabled = false; btn.textContent = "Nhập server"; } });
}

// ============================================================ cài đặt & dọn dẹp
$("#createBtn").onclick = () => openCreate();
$("#cleanBtn").onclick = guard(async () => {
  const items = await api("/api/cleanup");
  const chosen = await ynDialog("Dọn dẹp", "File app tạo ra mà không còn server nào dùng. Chọn Có để xoá mục đó.", items, "Dọn");
  if (!chosen) return; if (!chosen.length) return toast("Không chọn mục nào, không xoá gì");
  const r = await post("/api/cleanup", {items: chosen}); toast(`Đã dọn ${r.done.length} mục`); refreshState();
});
$("#settingsBtn").onclick = guard(async () => {
  const st = await api("/api/settings"); S.java = await api("/api/java?refresh=1");
  const b = openModal(`<div class="row"><h2>Cài đặt</h2><span class="grow"></span><button class="btn small" id="stClose">Đóng</button></div>
    <section class="card" style="margin-top:14px"><h3>Mật khẩu</h3>
      <div class="muted" style="font-size:13px;margin-bottom:10px">${st.password ? "Đã đặt mật khẩu." : "Chưa đặt mật khẩu. Ai mở được máy này là vào được app."}</div>
      <form class="grid" id="pwForm">${st.password ? '<label class="f">Mật khẩu hiện tại<input class="in" type="password" id="pwCur" autocomplete="current-password"></label>' : ""}
        <label class="f">Mật khẩu mới (để trống = bỏ mật khẩu)<input class="in" type="password" id="pwNew" autocomplete="new-password"></label>
        <div style="align-self:end"><button class="btn primary">Lưu mật khẩu</button></div></form></section>
    <section class="card"><h3>Truy cập từ máy khác</h3>
      <label class="chk"><input type="checkbox" id="stLan" ${st.lan ? "checked" : ""}>Cho máy khác trong mạng nhà mở app (http://${esc(st.lan_ip)}:${st.port})</label>
      <div class="muted" style="font-size:12.5px;margin:8px 0">Bắt buộc có mật khẩu. Áp dụng sau khi khởi động lại app (server game không bị ảnh hưởng).</div>
      <div class="row"><label class="f" style="flex-direction:row;align-items:center;gap:8px">Cổng app <input class="in" id="stPort" type="number" value="${st.port}" style="width:100px"></label>
      <button class="btn" id="stSave">Lưu</button><button class="btn" id="stRestart">Khởi động lại app</button></div></section>
    <section class="card"><h3>Java trên máy</h3>${S.java.map(j => `<div class="mono" style="font-size:12.5px">${esc(j.label)} — ${esc(j.path)}</div>`).join("") || '<div class="muted">Không thấy Java nào.</div>'}
      <div class="muted" style="font-size:12.5px;margin-top:8px">App tự chọn Java hợp với từng phiên bản. Thiếu bản nào thì mở Prism chạy một instance dùng bản đó để Prism tải về.</div></section>`);
  $("#stClose", b).onclick = () => closeModal();
  $("#pwForm", b).onsubmit = guard(async e => { e.preventDefault(); await post("/api/settings", {password_current: $("#pwCur") ? $("#pwCur").value : "", password_new: $("#pwNew").value}); toast("Đã lưu mật khẩu"); closeModal(); });
  $("#stSave", b).onclick = guard(async () => { await post("/api/settings", {lan: $("#stLan").checked, port: +$("#stPort").value}); toast("Đã lưu. Khởi động lại app để áp dụng."); });
  $("#stRestart", b).onclick = guard(async () => { await post("/api/settings/restart_app"); toast("Đang khởi động lại app…"); setTimeout(() => location.reload(), 2500); });
});

// ============================================================ vòng cập nhật
let tickTimer = null;
function tickSoon() { clearTimeout(tickTimer); tickTimer = setTimeout(tick, 400); }
async function tick() {
  clearTimeout(tickTimer);
  await refreshState();
  const s = cur();
  if (s) { updateHeader(); const t = TABS[S.tab]; if (t && t.tick) await t.tick(); }
  else if (!S.sel) { if ($("#dash")) updateDashboard(); else renderServer(); }
  tickTimer = setTimeout(tick, S.tab === "console" ? 1200 : 2500);
}

async function boot() {
  const a = await api("/api/auth");
  if (a.required && !a.ok) return showLogin();
  $("#app").classList.remove("hidden");
  S.types = await api("/api/types");
  await refreshState();
  if (!location.hash && S.servers.length) go(S.servers[0].id);
  route(); tick();
}
boot().catch(e => toast(e.message, true));
