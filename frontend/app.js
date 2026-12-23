/* PABX Cloud - painel de gerência (SPA sem dependências) */
"use strict";

const state = {
  token: localStorage.getItem("pabx_token"),
  user: JSON.parse(localStorage.getItem("pabx_user") || "null"),
  tenantId: localStorage.getItem("pabx_tenant") ? Number(localStorage.getItem("pabx_tenant")) : null,
  tenants: [],
  refreshTimer: null,
};

const $ = (sel, el = document) => el.querySelector(sel);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const isSuper = () => state.user?.role === "superadmin";
const isAdmin = () => ["superadmin", "admin"].includes(state.user?.role);
const isSupervisor = () => ["superadmin", "admin", "supervisor"].includes(state.user?.role);
const WP_ONLY = location.pathname.replace(/\/$/, "") === "/webphone"; // webphone em janela própria / app
// webphone embutido nos apps Windows/Android para usar com outros PABX (sem servidor UPDOWN)
const ic = (name, cls = "") => `<svg class="icon ${cls}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
const ROLE_LABEL = { superadmin: "Revendedor", admin: "Administrador", supervisor: "Supervisor", agent: "Agente" };

// ---------------------------------------------------------------- identidade visual
const BRAND_DEFAULT = {
  company_name: "UPDOWN INTERNET", product_name: "PABX em Nuvem", tagline: "Telefonia em nuvem para o seu negócio",
  primary_color: "#2100cf", accent_color: "#00bff2", sidebar_color: "#1b0688",
  logo: "/static/brand/logo.png", logo_dark: "/static/brand/logo-dark.png", favicon: "/static/brand/favicon.png",
  support_phone: "", support_email: "", website: "",
};
state.branding = { ...BRAND_DEFAULT, ...(JSON.parse(localStorage.getItem("pabx_branding") || "null") || {}) };

function brandMark(variant) {
  const b = state.branding;
  const logo = variant === "dark" ? (b.logo_dark || b.logo) : (b.logo || b.logo_dark);
  if (logo) return `<span class="brand-mark"><img src="${esc(logo)}" alt="${esc(b.company_name)}"></span>`;
  const symbol = b.favicon ? `<img class="brand-icon" src="${esc(b.favicon)}" alt="">` : `<span class="brand-logo-fallback"><svg viewBox="0 0 24 24"><use href="#i-logo"/></svg></span>`;
  return `<span class="brand-mark">${symbol}
    <span class="brand-text"><b>${esc(b.company_name)}</b><span>${esc(b.product_name)}</span></span></span>`;
}

function applyBranding(b) {
  state.branding = { ...BRAND_DEFAULT, ...b };
  b = state.branding;
  localStorage.setItem("pabx_branding", JSON.stringify({ primary_color: b.primary_color, accent_color: b.accent_color, sidebar_color: b.sidebar_color,
    company_name: b.company_name, product_name: b.product_name }));
  const root = document.documentElement.style;
  root.setProperty("--brand", b.primary_color);
  root.setProperty("--accent", b.accent_color);
  root.setProperty("--sidebar-bg", b.sidebar_color);
  document.title = `${b.company_name} · ${b.product_name || "PABX"}`;
  $('meta[name="theme-color"]').setAttribute("content", b.sidebar_color);
  document.querySelectorAll(".brand-slot").forEach((el) => (el.innerHTML = brandMark(el.dataset.variant)));
  $("#login-headline").textContent = b.tagline || BRAND_DEFAULT.tagline;
  const contact = [b.support_phone, b.support_email].filter(Boolean).join(" · ");
  $("#login-support").textContent = contact ? `Suporte: ${contact}` : "";
  $("#login-foot").textContent = `© ${new Date().getFullYear()} ${b.company_name}`;
  $("#sidebar-foot").innerHTML = `${esc(b.company_name)}${contact ? `<br>${esc(contact)}` : ""}${b.website ? `<br><a href="${esc(b.website)}" target="_blank" rel="noopener">${esc(b.website.replace(/^https?:\/\//, ""))}</a>` : ""}`;
  // favicon: ícone da marca; sem ele, o símbolo padrão nas cores da marca (o logo horizontal distorce)
  const fav = b.favicon || `data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><rect width="24" height="24" rx="6" fill="${b.primary_color}"/><path d="M7 15V5M7 5 3.5 8.5M7 5l3.5 3.5M17 9v10m0 0-3.5-3.5M17 19l3.5-3.5" stroke="#fff" stroke-width="2.2" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>`)}`;
  $("#favicon").setAttribute("href", fav);
  $("#apple-icon").setAttribute("href", fav);
}

async function loadBranding() {
  try {
    const res = await fetch("/api/branding");
    if (res.ok) applyBranding(await res.json());
  } catch { /* usa o cache */ }
}

function setTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  localStorage.setItem("pabx_theme", theme);
  $("#theme-btn").innerHTML = ic(theme === "dark" ? "sun" : "moon");
}

// ---------------------------------------------------------------- API
function withTenant(path) {
  if (!isSuper() || !state.tenantId) return path;
  return path + (path.includes("?") ? "&" : "?") + "tenant_id=" + state.tenantId;
}

async function api(method, path, body, { tenant = true, raw = false } = {}) {
  const opts = { method, headers: { Authorization: "Bearer " + state.token } };
  if (body instanceof FormData) opts.body = body;
  else if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const res = await fetch("/api" + (tenant ? withTenant(path) : path), opts);
  if (res.status === 401) { logout(); throw new Error("Sessão expirada"); }
  if (raw) return res;
  if (res.status === 204) return null;
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    let msg = data?.detail ?? res.statusText;
    if (Array.isArray(msg)) msg = msg.map((d) => `${(d.loc || []).slice(1).join(".")}: ${d.msg}`).join("\n");
    throw new Error(msg);
  }
  return data;
}

function toast(msg, err = false) {
  const t = $("#toast");
  t.innerHTML = `${ic(err ? "alert" : "check")}<div>${esc(msg)}</div>`;
  t.className = "toast" + (err ? " err" : "");
  clearTimeout(t._timer);
  t._timer = setTimeout(() => t.classList.add("hidden"), err ? 6000 : 3000);
}

async function guard(fn) {
  try { return await fn(); } catch (e) { toast(e.message, true); }
}

// ---------------------------------------------------------------- auth
async function login(ev) {
  ev.preventDefault();
  const form = new FormData(ev.target);
  // app do Windows: login sem prazo, só sai quando o administrador clica em "Revogar acesso" (Usuários)
  const res = await fetch(`/api/auth/login${window.PabxNative?.frameless ? "?persist=true" : ""}`, { method: "POST", body: new URLSearchParams(form) });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) { $("#login-error").textContent = data.detail || "Falha no login"; return; }
  state.token = data.access_token;
  state.user = data.user;
  localStorage.setItem("pabx_token", state.token);
  localStorage.setItem("pabx_user", JSON.stringify(state.user));
  boot();
}

function logout() {
  localStorage.removeItem("pabx_token");
  localStorage.removeItem("pabx_user");
  if (window.wpStop) wpStop();
  clearInterval(state.revokeTimer);
  state.token = null; state.user = null;
  closeTour();
  $("#app-view").classList.add("hidden");
  $("#login-view").classList.remove("hidden");
}

// ---------------------------------------------------------------- formatação
const fmtDate = (v) => (v ? new Date(v).toLocaleString("pt-BR") : "");
const fmtDur = (s) => { s = Number(s) || 0; const m = Math.floor(s / 60); return `${m}:${String(s % 60).padStart(2, "0")}`; };
const money = (v) => Number(v || 0).toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
const yesNo = (v) => (v ? `<span class="badge ok">${ic("check", "sm")}Sim</span>` : '<span class="badge">Não</span>');
const DEST_TYPES = [["", "—"], ["extension", "Ramal"], ["queue", "Fila"], ["ivr", "URA"], ["external", "Número externo"], ["hangup", "Desligar"]];
const DAYS = [[1, "Seg"], [2, "Ter"], [3, "Qua"], [4, "Qui"], [5, "Sex"], [6, "Sáb"], [7, "Dom"]];
const DISPOSITION = { ANSWERED: ["Atendida", "ok"], "NO ANSWER": ["Não atendida", "warn"], BUSY: ["Ocupado", "warn"], FAILED: ["Falha", "bad"], CONGESTION: ["Congestionado", "bad"] };
const DIRECTION = { inbound: "Entrada", outbound: "Saída", internal: "Interna", dialer: "Discador" };
const CONTACT_STATUS = {
  pending: "Pendente", dialing: "Discando", answered: "Atendeu", transferred: "Transferido", promise: "Promessa de pagamento",
  optout: "Não ligar", callback: "Retornar", completed: "Concluído", paid: "Pago (IXC)", paid_claimed: "Diz que pagou",
  no_answer: "Não atendeu", busy: "Ocupado", failed: "Falha", congestion: "Congestionado", no_input: "Sem resposta", machine: "Caixa postal",
};
const dialLink = (n) => (/^[0-9*#+]{2,20}$/.test(n || "") ? `<button class="link-btn" data-wpdial="${esc(n)}" title="Ligar pelo webphone">${esc(n)}</button>` : esc(n));
const destLabel = (t, v) => (t ? `${Object.fromEntries(DEST_TYPES)[t] || t}${v ? " " + v : ""}` : "—");

// ---------------------------------------------------------------- formulários genéricos
// campo: {name, label, type, options, default, help, full, placeholder}
function fieldHtml(f, value) {
  const v = value ?? f.default ?? (f.type === "checkbox" ? false : "");
  const help = f.help ? `<span class="help">${esc(f.help)}</span>` : "";
  const cls = f.full ? ' class="full"' : "";
  switch (f.type) {
    case "checkbox":
      return `<label class="check${f.full ? " full" : ""}"><input type="checkbox" name="${f.name}" ${v ? "checked" : ""}> ${esc(f.label)} ${help}</label>`;
    case "select": {
      const opts = (typeof f.options === "function" ? f.options() : f.options) || [];
      return `<label${cls}>${esc(f.label)}<select name="${f.name}">${opts.map(([k, l]) => `<option value="${esc(k)}" ${String(k) === String(v ?? "") ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>${help}</label>`;
    }
    case "multiselect": {
      const opts = (typeof f.options === "function" ? f.options() : f.options) || [];
      const sel = new Set((v || []).map(String));
      return `<label${cls}>${esc(f.label)}<select name="${f.name}" multiple>${opts.map(([k, l]) => `<option value="${esc(k)}" ${sel.has(String(k)) ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>${help}</label>`;
    }
    case "days": {
      const sel = new Set(v || []);
      return `<div class="full" style="display:flex;flex-direction:column;gap:6px"><span style="font-weight:550;font-size:13px;color:var(--text-2)">${esc(f.label)}</span><div class="days">${DAYS.map(([d, l]) => `<label><input type="checkbox" data-day="${f.name}" value="${d}" ${sel.has(d) ? "checked" : ""}>${l}</label>`).join("")}</div>${help}</div>`;
    }
    case "list":
      return fieldHtml({ ...f, type: "text" }, Array.isArray(v) ? v.join(" ") : v);
    case "textarea":
      return `<label${cls}>${esc(f.label)}<textarea name="${f.name}" placeholder="${esc(f.placeholder || "")}">${esc(v)}</textarea>${help}</label>`;
    default:
      return `<label${cls}>${esc(f.label)}<input name="${f.name}" type="${f.type || "text"}" value="${esc(v)}" placeholder="${esc(f.placeholder || "")}" ${f.required ? "required" : ""} ${f.step ? `step="${f.step}"` : ""}>${help}</label>`;
  }
}

function readForm(form, fields) {
  const out = {};
  for (const f of fields) {
    if (f.type === "days") {
      out[f.name] = [...form.querySelectorAll(`[data-day="${f.name}"]:checked`)].map((i) => Number(i.value));
      continue;
    }
    const el = form.elements[f.name];
    if (!el) continue;
    if (f.type === "checkbox") out[f.name] = el.checked;
    else if (f.type === "number") out[f.name] = el.value === "" ? null : Number(el.value);
    else if (f.type === "multiselect") out[f.name] = [...el.selectedOptions].map((o) => (f.numeric ? Number(o.value) : o.value));
    else if (f.type === "list") out[f.name] = el.value.split(/[\s,]+/).filter(Boolean);
    else if (f.type === "select" && f.numeric) out[f.name] = el.value === "" ? null : Number(el.value);
    else out[f.name] = el.value === "" ? null : el.value;
  }
  return out;
}

function openModal(title, html, onMount) {
  $("#modal-title").textContent = title;
  $("#modal-body").innerHTML = html;
  $("#modal").classList.remove("hidden");
  onMount && onMount($("#modal-body"));
}
const closeModal = () => $("#modal").classList.add("hidden");

function formModal(title, fields, values, onSubmit, extraHtml = "") {
  const html = `<form class="modal-form"><div class="form-grid">${fields.map((f) => fieldHtml(f, values?.[f.name])).join("")}</div>${extraHtml}<div class="form-actions"><button type="button" class="btn" data-close>Cancelar</button><button class="btn primary">Salvar</button></div></form>`;
  openModal(title, html, (body) => {
    const form = $("form", body);
    $("[data-close]", form).onclick = closeModal;
    form.onsubmit = async (ev) => {
      ev.preventDefault();
      await guard(async () => { await onSubmit(readForm(form, fields), form); closeModal(); });
    };
  });
}

function emptyState(title = "Nenhum registro", text = "") {
  return `<div class="card empty">${ic("inbox")}<b>${esc(title)}</b>${text ? `<span>${esc(text)}</span>` : ""}</div>`;
}

function table(columns, rows, actions, empty) {
  if (!rows.length) return emptyState(...(empty || []));
  const cls = (c) => (c.num ? ' class="num"' : "");
  return `<div class="table-wrap"><table><thead><tr>${columns.map((c) => `<th${cls(c)}>${esc(c.label)}</th>`).join("")}${actions ? "<th></th>" : ""}</tr></thead><tbody>${rows
    .map((r, i) => {
      const act = actions ? actions(r, i) : "";
      return `<tr>${columns.map((c) => `<td data-label="${esc(c.label)}"${cls(c)}><div class="td-v">${c.render ? c.render(r) : esc(r[c.key] ?? "")}</div></td>`).join("")}${actions ? `<td class="actions">${act}</td>` : ""}</tr>`;
    })
    .join("")}</tbody></table></div>`;
}

const editBtns = (id) => `<button class="btn small" data-edit="${id}">${ic("edit", "sm")}Editar</button><button class="btn small danger" data-del="${id}" aria-label="Excluir">${ic("trash", "sm")}</button>`;
const pageHead = (title, sub = "", actions = "") => `<div class="page-head"><div><h2>${title}</h2>${sub ? `<div class="sub">${sub}</div>` : ""}</div><div class="actions">${actions}</div></div>`;

// ---------------------------------------------------------------- cache de opções
const cache = {};
async function loadOptions() {
  if (!needTenant()) return;
  const [exts, trunks, queues, ivrs, audios] = await Promise.all([
    api("GET", "/extensions"), api("GET", "/trunks"), api("GET", "/queues"), api("GET", "/ivrs"), api("GET", "/audios"),
  ]);
  Object.assign(cache, { exts, trunks, queues, ivrs, audios });
}
const extOptions = () => (cache.exts || []).map((e) => [e.id, `${e.number} - ${e.name}`]);
const trunkOptions = (blank = true) => [...(blank ? [["", "—"]] : []), ...(cache.trunks || []).map((t) => [t.id, t.name])];
const audioOptions = () => [["", "—"], ...(cache.audios || []).map((a) => [a.id, a.name])];

function needTenant() {
  return !isSuper() || !!state.tenantId;
}

// ---------------------------------------------------------------- CRUD genérico
function crudPage({ title, sub = "", path, columns, fields, defaults = {}, beforeSave, canEdit = isAdmin, extraActions, headerExtra, empty }) {
  return async (el) => {
    await loadOptions();
    const rows = await api("GET", path);
    const f = typeof fields === "function" ? fields() : fields;
    el.innerHTML = pageHead(title, sub || `${rows.length} registro(s)`, `${headerExtra ? headerExtra() : ""}${canEdit() ? `<button class="btn primary" data-new>${ic("plus")}Novo</button>` : ""}`) +
      table(columns, rows, (r) => `${extraActions ? extraActions(r) : ""}${canEdit() ? editBtns(r.id) : ""}`, empty);
    const reload = () => render();
    const save = async (data, id) => {
      if (beforeSave) data = beforeSave(data, rows.find((r) => r.id === id));
      await api(id ? "PUT" : "POST", id ? `${path}/${id}` : path, data);
      toast("Salvo. Configuração aplicada no PABX.");
      reload();
    };
    $("[data-new]", el) && ($("[data-new]", el).onclick = () => formModal(`Novo - ${title}`, f, defaults, (d) => save(d)));
    el.querySelectorAll("[data-edit]").forEach((b) => (b.onclick = () => {
      const row = rows.find((r) => r.id === Number(b.dataset.edit));
      formModal(`Editar - ${title}`, f, row, (d) => save(d, row.id));
    }));
    el.querySelectorAll("[data-del]").forEach((b) => (b.onclick = () => guard(async () => {
      if (!confirm("Excluir este registro?")) return;
      await api("DELETE", `${path}/${b.dataset.del}`);
      toast("Excluído.");
      reload();
    })));
    return { rows, el };
  };
}

const destFields = (prefix, label) => [
  { name: `${prefix}_type`, label: `${label} - tipo`, type: "select", options: DEST_TYPES },
  { name: `${prefix}_value`, label: `${label} - número`, placeholder: "ramal / fila / URA / telefone" },
];

// ---------------------------------------------------------------- páginas
const pages = {};

pages.dashboard = async (el) => {
  if (isSuper() && !state.tenantId) return pages.reseller(el);
  const d = await api("GET", "/dashboard");
  const t = d.today;
  const max = Math.max(1, ...t.by_hour);
  const nowH = new Date().getHours();
  const dirs = [["inbound", "Entrada"], ["outbound", "Saída"], ["internal", "Internas"], ["dialer", "Discador"]];
  const dirMax = Math.max(1, ...dirs.map(([k]) => t.by_direction[k] || 0));
  const disp = [["ANSWERED", "Atendidas", "ok", "check"], ["NO ANSWER", "Não atendidas", "warn", "clock"], ["BUSY", "Ocupado", "serious", "alert"], ["FAILED", "Falhas", "bad", "x"]];
  const answeredPct = t.total ? Math.round((t.answered / t.total) * 100) : 0;
  const eps = d.live.endpoints || [];
  const online = eps.filter((e) => e.type === "ramal" && e.state && !["UNAVAILABLE", "INVALID"].includes(e.state)).length;
  el.innerHTML = `
    ${pageHead("Visão geral", `Hoje, ${new Date().toLocaleDateString("pt-BR", { weekday: "long", day: "numeric", month: "long" })} · atualiza a cada 10s`,
      `<a class="btn" href="#/calls">${ic("list")}Ver chamadas</a><a class="btn primary" href="#/live">${ic("pulse")}Ao vivo</a>`)}
    <div class="stats">
      ${stat("Chamadas hoje", t.total, "phone")}
      ${stat(`Atendidas (${answeredPct}%)`, t.answered, "check", "good")}
      ${stat("Em curso agora", d.live.channels.length, "pulse", "accent")}
      ${stat("Ramais online", `${online}/${eps.filter((e) => e.type === "ramal").length}`, "users")}
      ${stat("Tempo falado", fmtDur(t.talk_seconds), "clock")}
      ${stat("TMA", fmtDur(t.avg_talk_seconds), "headset", "accent")}
    </div>
    <div class="grid-2">
      <div class="card">
        <div class="card-head"><div><h3>Chamadas por hora</h3><div class="sub">Total de ligações iniciadas em cada hora do dia</div></div></div>
        <div class="chart" role="img" aria-label="Chamadas por hora">
          <div class="bars">${t.by_hour.map((n, h) => `<div class="col" data-tip="${h}h · ${n} chamada(s)"><span style="height:${(n / max) * 100}%;${h > nowH ? "opacity:.35" : ""}"></span></div>`).join("")}</div>
          <div class="bars-axis">${t.by_hour.map((_, h) => `<span>${h % 3 === 0 ? h + "h" : ""}</span>`).join("")}</div>
        </div>
      </div>
      <div class="card">
        <div class="card-head"><h3>Por tipo</h3></div>
        <div class="hbars">${dirs.map(([k, l]) => { const v = t.by_direction[k] || 0; return `<div class="hbar"><span>${l}</span><div class="track"><div class="fill" style="width:${(v / dirMax) * 100}%"></div></div><span class="val">${v}</span></div>`; }).join("")}</div>
        <h4>Resultado</h4>
        <div class="status-list">${disp.map(([k, l, c, i]) => `<div class="status-row"><span class="badge ${c}">${ic(i, "sm")}${l}</span><b>${t.by_disposition[k] || 0}</b></div>`).join("")}</div>
      </div>
    </div>
    <div class="grid-2" style="margin-top:16px">
      <div class="card">
        <div class="card-head"><div><h3>Chamadas em curso</h3><div class="sub">${d.live.channels.length} canal(is) ativo(s)</div></div></div>
        ${liveTable(d.live.channels)}
      </div>
      <div class="card">
        <div class="card-head"><h3>Ramais e troncos</h3>${d.live.connected ? "" : `<span class="badge bad">${ic("alert", "sm")}Central offline</span>`}</div>
        ${eps.length ? `<div class="ext-grid">${eps.map(extTile).join("")}</div>${presenceLegend()}` : emptyState("Nenhum ramal", "Cadastre ramais em Configuração › Ramais")}
        ${d.running_campaigns.length ? `<h4>Campanhas em execução</h4><div class="status-list">${d.running_campaigns.map((c) => `<div class="status-row"><span>${ic("target", "sm")} ${esc(c.name)}</span><b>${c.active_calls} ativa(s)</b></div>`).join("")}</div>` : ""}
      </div>
    </div>`;
  bindLive(el);
  scheduleRefresh(10000);
};

const EXT_STATE = { NOT_INUSE: "Livre", INUSE: "Em uso", BUSY: "Ocupado", RINGING: "Tocando", RINGINUSE: "Tocando", ONHOLD: "Em espera", UNAVAILABLE: "Offline", INVALID: "Offline" };
function extTile(e) {
  return `<div class="ext ${esc(e.state)}" title="${esc(e.endpoint)}"><span class="led"></span><span style="min-width:0"><span class="name">${e.type === "tronco" ? "Tronco " + esc(e.name.split("_").pop()) : esc(e.name)}</span><span class="st">${esc(EXT_STATE[e.state] || e.state || "")}</span></span></div>`;
}
const presenceLegend = () => `<div class="legend"><span><i style="background:var(--good)"></i>Livre</span><span><i style="background:var(--warn)"></i>Em uso / tocando</span><span><i style="background:var(--muted)"></i>Offline</span></div>`;

function stat(label, value, icon = "chart", tone = "") {
  return `<div class="card stat"><div class="chip ${tone}">${ic(icon)}</div><div><div class="value">${esc(value)}</div><div class="label">${esc(label)}</div></div></div>`;
}

const CHAN_STATE = { Up: ["Em conversa", "ok"], Ring: ["Chamando", "warn"], Ringing: ["Tocando", "warn"], Down: ["Encerrando", ""], Busy: ["Ocupado", "serious"] };
const APP_LABEL = { Dial: "Ligação", Queue: "Na fila", BackGround: "Na URA", WaitExten: "Na URA", Playback: "Ouvindo mensagem", MixMonitor: "Gravando", AppDial: "Ligação", ChanSpy: "Monitoria", Echo: "Teste de eco" };
function liveTable(channels) {
  return table(
    [
      { label: "De", render: (c) => `<div class="cell-title">${esc(c.callerid || "—")}</div><div class="cell-sub">${esc((c.channel || "").replace(/^PJSIP\//, "").replace(/-[0-9a-f]+$/, ""))}</div>` },
      { label: "Para", render: (c) => esc(c.connected || c.exten) },
      { label: "Situação", render: (c) => { const [l, k] = CHAN_STATE[c.state] || [c.state, ""]; return `<span class="badge ${k}"><span class="dot"></span>${esc(l)}</span>`; } },
      { label: "Etapa", render: (c) => esc(APP_LABEL[c.application] || c.application) },
      { label: "Duração", num: true, render: (c) => esc(c.duration) },
    ],
    channels,
    isSupervisor() ? (c) => `<button class="btn small" data-spy="${esc(c.channel)}">${ic("ear", "sm")}Escutar</button><button class="btn small danger" data-hangup="${esc(c.channel)}">${ic("hangup", "sm")}Desligar</button>` : null,
    ["Nenhuma chamada em curso", "As ligações ativas aparecem aqui em tempo real."],
  );
}

function bindLive(el) {
  el.querySelectorAll("[data-hangup]").forEach((b) => (b.onclick = () => guard(async () => {
    if (!confirm("Desligar esta chamada?")) return;
    await api("POST", "/live/hangup", { channel: b.dataset.hangup });
    toast("Chamada desligada");
    render();
  })));
  el.querySelectorAll("[data-spy]").forEach((b) => (b.onclick = () => {
    formModal("Monitorar chamada", [
      { name: "supervisor_extension", label: "Ramal que vai tocar (em branco = o seu)", placeholder: "o ramal vinculado ao seu usuário" },
      { name: "mode", label: "Modo", type: "select", options: [["listen", "Só escutar"], ["whisper", "Sussurrar ao agente"], ["barge", "Entrar na conversa"]],
        help: "Atalho pelo seu telefone ou webphone: *5 + ramal escuta, *6 + ramal sussurra, *7 + ramal entra na conversa." },
    ], {}, async (d) => {
      await api("POST", "/live/spy", { ...d, channel: b.dataset.spy });
      toast("Seu ramal vai tocar");
    });
  }));
}

pages.live = async (el) => {
  const d = await api("GET", "/live");
  el.innerHTML = `${pageHead("Ao vivo", "Atualiza a cada 5 segundos", `<button class="btn primary" data-c2c>${ic("phone")}Ligar (click-to-call)</button>`)}
    ${d.connected ? "" : `<div class="card" style="margin-bottom:16px"><span class="badge bad">${ic("alert", "sm")}Central telefônica desconectada</span></div>`}
    <div class="card" style="margin-bottom:16px"><div class="card-head"><h3>Chamadas em curso</h3><span class="badge brand">${d.channels.length} ativa(s)</span></div>${liveTable(d.channels)}</div>
    <div class="card"><div class="card-head"><h3>Ramais e troncos</h3></div>${d.endpoints.length ? `<div class="ext-grid">${d.endpoints.map(extTile).join("")}</div>${presenceLegend()}` : emptyState("Nenhum ramal cadastrado")}</div>`;
  bindLive(el);
  $("[data-c2c]", el).onclick = () => formModal("Click-to-call", [
    { name: "extension", label: "Ramal de origem", required: true },
    { name: "number", label: "Número de destino", required: true },
  ], {}, async (data) => { await api("POST", "/live/originate", data); toast("Ligando... atenda o seu ramal"); });
  scheduleRefresh(5000);
};

pages.reseller = async (el) => {
  const d = await api("GET", "/reseller/summary", undefined, { tenant: false });
  el.innerHTML = `${pageHead("Painel da revenda", "Selecione uma empresa em “Gerenciar” ou no topo para administrar ramais, troncos e discador.",
      `<a class="btn primary" href="#/tenants">${ic("plus")}Nova empresa</a>`)}
    <div class="stats">${stat("Empresas", d.total_tenants, "building")}${stat("Empresas ativas", d.active_tenants, "check", "good")}${stat("Ramais vendidos", d.total_extensions, "phone", "accent")}${stat("Receita mensal", money(d.monthly_revenue), "money")}</div>
    ${table([
      { label: "Empresa", render: (r) => `<div class="cell-title">${esc(r.name)}</div><div class="cell-sub">${esc(r.slug)}</div>` },
      { label: "Status", render: tenantBadge },
      { label: "Ramais", render: (r) => `${r.extensions}/${r.max_extensions}` },
      { label: "Troncos", key: "trunks", num: true }, { label: "Chamadas", key: "calls", num: true }, { label: "Campanhas", key: "campaigns", num: true },
      { label: "Mensalidade", num: true, render: (r) => money(r.monthly_price) },
    ], d.tenants, (r) => `<button class="btn small primary" data-open="${r.id}">Gerenciar</button>`, ["Nenhuma empresa ainda", "Cadastre o primeiro cliente da revenda em Empresas."])}`;
  el.querySelectorAll("[data-open]").forEach((b) => (b.onclick = () => selectTenant(Number(b.dataset.open))));
};

const tenantFields = (creating) => [
  { name: "name", label: "Razão social / nome", required: true },
  { name: "slug", label: "Identificador (único, minúsculas)", required: true, help: "Usado no usuário SIP: identificador_ramal" },
  { name: "document", label: "CNPJ/CPF" },
  { name: "monthly_price", label: "Mensalidade (R$)", type: "number", step: "0.01", default: 0 },
  { name: "max_extensions", label: "Máx. ramais", type: "number", default: 10 },
  { name: "max_trunks", label: "Máx. troncos", type: "number", default: 2 },
  { name: "max_channels", label: "Máx. canais simultâneos", type: "number", default: 10 },
  { name: "max_dialer_channels", label: "Máx. canais do discador", type: "number", default: 5 },
  { name: "record_calls", label: "Gravar chamadas", type: "checkbox", default: true },
  { name: "active", label: "Ativa", type: "checkbox", default: true },
  { name: "notes", label: "Observações", type: "textarea", full: true },
  ...(creating ? [
    { name: "admin_name", label: "Nome do administrador" },
    { name: "admin_email", label: "E-mail do administrador", type: "email" },
    { name: "admin_password", label: "Senha do administrador", type: "password" },
  ] : []),
];

const tenantBadge = (r) => (r.active ? `<span class="badge ok"><span class="dot"></span>Ativa</span>` : `<span class="badge bad"><span class="dot"></span>Suspensa</span>`);

pages.tenants = async (el) => {
  const rows = await api("GET", "/tenants", undefined, { tenant: false });
  el.innerHTML = `${pageHead("Empresas", `${rows.length} cliente(s) da revenda`, `<button class="btn primary" data-new>${ic("plus")}Nova empresa</button>`)}
    ${table([
      { label: "Empresa", render: (r) => `<div class="cell-title">${esc(r.name)}</div><div class="cell-sub">${esc(r.document || "")}</div>` }, { label: "Identificador", render: (r) => `<code>${esc(r.slug)}</code>` },
      { label: "Plano", render: (r) => `${r.max_extensions} ramais · ${r.max_channels} canais · ${r.max_dialer_channels} discador` },
      { label: "Mensalidade", num: true, render: (r) => money(r.monthly_price) },
      { label: "Status", render: tenantBadge },
    ], rows, (r) => `<button class="btn small primary" data-open="${r.id}">Gerenciar</button>${editBtns(r.id)}`, ["Nenhuma empresa cadastrada", "Clique em “Nova empresa” para começar."])}`;
  $("[data-new]", el).onclick = () => formModal("Nova empresa", tenantFields(true), {}, async (d) => {
    await api("POST", "/tenants", d, { tenant: false });
    toast("Empresa criada");
    await loadTenants();
    render();
  });
  el.querySelectorAll("[data-edit]").forEach((b) => (b.onclick = () => {
    const row = rows.find((r) => r.id === Number(b.dataset.edit));
    formModal("Editar empresa", tenantFields(false), row, async (d) => {
      await api("PUT", `/tenants/${row.id}`, d, { tenant: false });
      toast("Empresa atualizada");
      render();
    });
  }));
  el.querySelectorAll("[data-del]").forEach((b) => (b.onclick = () => guard(async () => {
    if (!confirm("Excluir a empresa e TODOS os seus ramais, troncos, campanhas e registros?")) return;
    await api("DELETE", `/tenants/${b.dataset.del}`, undefined, { tenant: false });
    if (state.tenantId === Number(b.dataset.del)) selectTenant(null, false);
    await loadTenants();
    render();
  })));
  el.querySelectorAll("[data-open]").forEach((b) => (b.onclick = () => selectTenant(Number(b.dataset.open))));
};

pages.extensions = async (el) => {
  const page = crudPage({
    title: "Ramais", sub: "Telefones IP, softphones e WebRTC da empresa",
    path: "/extensions",
    columns: [
      { label: "Ramal", render: (r) => `<div class="cell-title">${esc(r.number)}</div><div class="cell-sub">${esc(r.name)}</div>` },
      { label: "Usuário SIP", render: (r) => `<code>${esc(r.sip_username)}</code>` },
      { label: "Grava", render: (r) => yesNo(r.record_calls) }, { label: "Externas", render: (r) => yesNo(r.allow_external) },
      { label: "Ativo", render: (r) => yesNo(r.active) },
    ],
    fields: [
      { name: "number", label: "Número do ramal", required: true }, { name: "name", label: "Nome", required: true },
      { name: "secret", label: "Senha SIP", help: "Vazio = gerar automaticamente / manter atual" },
      { name: "callerid_external", label: "Bina externa", help: "Número exibido em ligações externas" },
      { name: "ring_timeout", label: "Tempo de toque (s)", type: "number", default: 30 },
      { name: "max_contacts", label: "Aparelhos simultâneos", type: "number", default: 2 },
      ...destFields("noanswer_dest", "Se não atender"),
      { name: "record_calls", label: "Gravar chamadas", type: "checkbox", default: true },
      { name: "allow_external", label: "Pode ligar para fora", type: "checkbox", default: true },
      { name: "active", label: "Ativo", type: "checkbox", default: true },
    ],
    beforeSave: (d) => { if (!d.secret) delete d.secret; return d; },
    extraActions: (r) => `<button class="btn small" data-prov="${r.id}">${ic("key", "sm")}Dados SIP</button>`,
    headerExtra: () => (isAdmin() ? `<button class="btn" data-bulk>${ic("grid")}Criar em lote</button>` : ""),
  });
  await page(el);
  el.querySelectorAll("[data-prov]").forEach((b) => (b.onclick = () => guard(async () => {
    const p = await api("GET", `/extensions/${b.dataset.prov}/provisioning`);
    openModal(`Ramal ${p.ramal} · ${p.nome}`, `<p class="muted" style="margin-top:0">Use estes dados no telefone IP ou softphone (Zoiper, MicroSIP, Linphone…):</p>
      <dl class="kv"><dt>Servidor / domínio</dt><dd>${esc(p.servidor)}</dd><dt>Porta</dt><dd>${p.porta} (${p.transporte})</dd><dt>Usuário</dt><dd>${esc(p.usuario)}</dd><dt>Usuário de autenticação</dt><dd>${esc(p.usuario)}</dd><dt>Senha</dt><dd>${esc(p.senha)}</dd></dl>
      <div class="form-actions"><button class="btn primary" data-copy>${ic("check")}Copiar dados</button></div>`, (body) => {
      $("[data-copy]", body).onclick = () => navigator.clipboard?.writeText(`Servidor: ${p.servidor}\nPorta: ${p.porta}\nUsuário: ${p.usuario}\nSenha: ${p.senha}`).then(() => toast("Dados copiados"));
    });
  })));
  const bulk = $("[data-bulk]", el);
  if (bulk) bulk.onclick = () => formModal("Criar ramais em lote", [
    { name: "start", label: "Primeiro ramal", type: "number", default: 1001 },
    { name: "count", label: "Quantidade", type: "number", default: 10 },
  ], {}, async (d) => {
    await api("POST", `/extensions/bulk?start=${d.start}&count=${d.count}`);
    toast("Ramais criados");
    render();
  });
};

pages.trunks = crudPage({
  title: "Troncos SIP", sub: "Linhas das operadoras (registro ou por IP), com failover nas rotas de saída",
  path: "/trunks",
  columns: [
    { label: "Nome", render: (r) => `<b>${esc(r.name)}</b>` }, { label: "Host", render: (r) => `${esc(r.host)}:${r.port}` },
    { label: "Usuário", key: "username" }, { label: "Registro", render: (r) => yesNo(r.registration) },
    { label: "Canais", key: "max_channels" }, { label: "Ativo", render: (r) => yesNo(r.active) },
  ],
  fields: [
    { name: "name", label: "Nome", required: true }, { name: "host", label: "Host / IP da operadora", required: true },
    { name: "port", label: "Porta", type: "number", default: 5060 },
    { name: "transport", label: "Transporte", type: "select", options: [["udp", "UDP"], ["tcp", "TCP"], ["tls", "TLS"]] },
    { name: "username", label: "Usuário" }, { name: "secret", label: "Senha", type: "password", help: "Vazio = manter atual" },
    { name: "auth_username", label: "Usuário de autenticação", help: "Se diferente do usuário" },
    { name: "from_user", label: "From user" }, { name: "from_domain", label: "From domain" },
    { name: "match_ips", label: "IPs da operadora", help: "Separados por vírgula (troncos por IP)" },
    { name: "codecs", label: "Codecs", default: "alaw,ulaw,g729" },
    { name: "max_channels", label: "Máx. canais", type: "number", default: 30 },
    { name: "dial_prefix", label: "Prefixo de discagem", help: "Ex.: 0, 0XX15, 55 — adicionado antes do número" },
    { name: "callerid", label: "Bina (número do tronco)" },
    ...destFields("default_dest", "Chamadas recebidas (padrão)"),
    { name: "registration", label: "Registrar na operadora", type: "checkbox", default: true },
    { name: "active", label: "Ativo", type: "checkbox", default: true },
  ],
  beforeSave: (d, old) => { if (!d.secret && old) d.secret = null; return d; },
});

pages.inbound = crudPage({
  title: "Rotas de entrada", sub: "Para onde vai cada número (DID) recebido, com horário de atendimento",
  path: "/inbound-routes",
  columns: [
    { label: "Nome", key: "name" }, { label: "DID", render: (r) => `<b>${esc(r.did)}</b>` },
    { label: "Destino", render: (r) => destLabel(r.dest_type, r.dest_value) },
    { label: "Horário", render: (r) => (r.business_hours ? `${r.business_hours.start}-${r.business_hours.end}` : "24h") },
    { label: "Ativa", render: (r) => yesNo(r.active) },
  ],
  fields: () => [
    { name: "name", label: "Nome", required: true }, { name: "did", label: "Número (DID)", required: true },
    { name: "trunk_id", label: "Tronco", type: "select", numeric: true, options: () => [["", "Todos"], ...trunkOptions(false)] },
    ...destFields("dest", "Destino"),
    { name: "bh_enabled", label: "Usar horário de atendimento", type: "checkbox" },
    { name: "bh_days", label: "Dias", type: "days", default: [1, 2, 3, 4, 5] },
    { name: "bh_start", label: "Abre às", type: "time", default: "08:00" },
    { name: "bh_end", label: "Fecha às", type: "time", default: "18:00" },
    ...destFields("closed_dest", "Fora do horário"),
    { name: "active", label: "Ativa", type: "checkbox", default: true },
  ],
  beforeSave: (d) => {
    d.business_hours = d.bh_enabled ? { days: d.bh_days, start: d.bh_start, end: d.bh_end } : null;
    ["bh_enabled", "bh_days", "bh_start", "bh_end"].forEach((k) => delete d[k]);
    return d;
  },
});

pages.outbound = crudPage({
  title: "Rotas de saída", sub: "Padrões de discagem e a ordem dos troncos (failover)",
  path: "/outbound-routes",
  columns: [
    { label: "Nome", key: "name" }, { label: "Padrões", render: (r) => r.patterns.map((p) => `<code>${esc(p)}</code>`).join(" ") },
    { label: "Troncos", render: (r) => r.trunk_ids.map((id) => esc((cache.trunks || []).find((t) => t.id === id)?.name || id)).join(" → ") },
    { label: "Prioridade", key: "priority" }, { label: "Ativa", render: (r) => yesNo(r.active) },
  ],
  fields: () => [
    { name: "name", label: "Nome", required: true },
    { name: "patterns", label: "Padrões de discagem", type: "list", full: true, help: "Separados por espaço. X=0-9, Z=1-9, N=2-9, .=qualquer. Ex.: _0XX. _9XXXXXXXX _XXXXXXXXXX." },
    { name: "strip_digits", label: "Remover dígitos do início", type: "number", default: 0 },
    { name: "prepend", label: "Adicionar no início" },
    { name: "trunk_ids", label: "Troncos (ordem = failover)", type: "multiselect", numeric: true, options: () => trunkOptions(false) },
    { name: "priority", label: "Prioridade", type: "number", default: 10 },
    { name: "active", label: "Ativa", type: "checkbox", default: true },
  ],
  defaults: { patterns: ["_0XXXXXXXXX.", "_XXXXXXXXXX."] },
});
pages.intercoms = async (el) => {
  const page = crudPage({
    title: "Interfones e portarias",
    sub: "Tronco SIP virtual para porteiros IP (ex.: Intelbras XPE): chamam qualquer ramal, fila ou URA da empresa",
    path: "/intercoms",
    columns: [
      { label: "Interfone", render: (r) => `<div class="cell-title">${esc(r.number)}</div><div class="cell-sub">${esc(r.name)}</div>` },
      { label: "Conexão", render: (r) => (r.auth_mode === "ip" ? `<span class="badge">Por IP · ${esc(r.ip_address)}</span>` : `<span class="badge brand">Registro SIP</span>`) },
      { label: "Sem número chama", render: (r) => destLabel(r.dest_type, r.dest_value) },
      { label: "Abertura", render: (r) => (r.door_code ? `<code>${esc(r.door_code)}</code>` : "—") },
      { label: "Vídeo", render: (r) => yesNo(r.video) },
      { label: "Ativo", render: (r) => yesNo(r.active) },
    ],
    fields: [
      { name: "number", label: "Número do interfone", required: true, help: "Ramais ligam para este número para atender/ver a câmera" },
      { name: "name", label: "Nome", required: true, placeholder: "Portão social" },
      { name: "auth_mode", label: "Conexão", type: "select", options: [["register", "Registro SIP (usuário e senha)"], ["ip", "Por IP fixo (sem registro)"]] },
      { name: "ip_address", label: "IP do porteiro (modo por IP)", placeholder: "192.168.0.50" },
      { name: "secret", label: "Senha SIP", help: "Vazio = gerar automaticamente / manter atual" },
      { name: "dtmf_mode", label: "DTMF (abertura da porta)", type: "select", options: [["info", "SIP INFO (padrão Intelbras SS)"], ["rfc4733", "RFC2833"], ["inband", "Inband"], ["auto", "Automático"]] },
      { name: "door_code", label: "Código de abertura", placeholder: "Ex.: *1", help: "Mesmo código do campo “Desbloquear por DTMF” do porteiro; o botão Abrir porta do webphone envia este código" },
      ...destFields("dest", "Se o porteiro chamar sem número"),
      { name: "video", label: "Vídeo (H.264)", type: "checkbox", default: true },
      { name: "active", label: "Ativo", type: "checkbox", default: true },
    ],
    defaults: { auth_mode: "register", dtmf_mode: "info", video: true },
    beforeSave: (d) => { if (!d.secret) delete d.secret; return d; },
    extraActions: (r) => `<button class="btn small" data-icsip="${r.id}">${ic("key", "sm")}Configurar porteiro</button><button class="btn small" data-ichttp="${r.id}" title="Abrir a porta pela API HTTP do porteiro (ex.: Hikvision)">${ic("door", "sm")}Abertura HTTP</button>`,
    empty: ["Nenhum interfone", "Cadastre os porteiros IP das portarias para chamarem os ramais."],
  });
  const { rows } = await page(el);
  // Abertura pela API HTTP do porteiro (Hikvision ISAPI): o servidor faz o pedido, então o endereço tem que ser
  // alcançável pela nuvem (redirecionamento de porta só para o IP do servidor, ou VPN)
  el.querySelectorAll("[data-ichttp]").forEach((b) => (b.onclick = () => guard(async () => {
    const r = rows.find((x) => x.id === Number(b.dataset.ichttp));
    const cur = await api("GET", `/intercoms/${r.id}/http`);
    formModal(`Abertura HTTP · ${r.number} ${r.name}`, [
      { name: "url", label: "Endereço de abertura (vazio = desativar)", placeholder: "http://IP-externo:porta/ISAPI/AccessControl/RemoteControl/door/1",
        help: "Hikvision: /ISAPI/AccessControl/RemoteControl/door/1 (porta 1). O servidor do PABX precisa alcançar este endereço." },
      { name: "username", label: "Usuário do porteiro", placeholder: "admin" },
      { name: "password", label: "Senha do porteiro", type: "password", help: cur ? "Vazio = manter a atual" : "" },
    ], cur || {}, async (d) => {
      const url = (d.url || "").trim();
      if (!url) { if (cur) await api("DELETE", `/intercoms/${r.id}/http`); toast("Abertura HTTP desativada"); return; }
      await api("PUT", `/intercoms/${r.id}/http`, { url, username: (d.username || "").trim(), password: d.password || "" });
      toast("Abertura HTTP salva: o botão Abrir porta do webphone passa a usar a API do porteiro");
    });
  })));
  el.querySelectorAll("[data-icsip]").forEach((b) => (b.onclick = () => guard(async () => {
    const r = { ...rows.find((x) => x.id === Number(b.dataset.icsip)) };
    const s = await api("GET", "/system/status", undefined, { tenant: false });
    if (r.auth_mode !== "ip") r.secret = (await api("GET", `/intercoms/${r.id}/provisioning`)).senha; // senha só para administradores
    // mesma ordem e nomes da tela "Configurações SIP" dos porteiros Intelbras (ex.: SS 1520 W)
    const row = (label, value, copy = true) => `<dt>${esc(label)}</dt><dd>${copy
      ? `<span class="copy-val">${esc(value)}</span><button class="btn ghost small" data-copy="${esc(value)}" aria-label="Copiar ${esc(label)}">${ic("check", "sm")}Copiar</button>`
      : esc(value)}</dd>`;
    const button = r.dest_value ? r.dest_value : "o ramal ou fila que deve atender (ex.: 1001)";
    openModal(`Porteiro ${r.number} · ${r.name}`, (r.auth_mode === "ip"
      ? `<p class="muted" style="margin-top:0">Modo por IP: o porteiro chama o PABX direto, sem conta SIP.</p>
        <dl class="kv">${row("IP do PABX", s.sip_host)}${row("Porta", String(s.sip_port))}${row("IP do porteiro cadastrado", r.ip_address, false)}</dl>`
      : `<p class="muted" style="margin-top:0">No porteiro Intelbras: <b>Intercomunicação › Configurações SIP</b>. Preencha assim e clique em <b>Aplicar</b>:</p>
        <dl class="kv">
          ${row("Tipo de Conta", "Conta SIP1", false)}
          ${row("Conta SIP", "Ativar", false)}
          ${row("Modo Intercom", "Desligado", false)}
          ${row("Tipo de Servidor", "a opção de servidor SIP padrão/Asterisk, se houver (senão mantenha SS/PVIP)", false)}
          ${row("IP ou Domínio", s.sip_host)}
          ${row("Porta", String(s.sip_port))}
          ${row("Usuário", r.sip_user)}
          ${row("Senha", r.secret)}
          ${row("Porta Cliente", "5063 (padrão do aparelho, pode manter)", false)}
        </dl>
        <h4>Depois, em <b>Configuração do botão</b></h4>
        <dl class="kv">${row("Número a chamar", button, !!r.dest_value)}${row("Código de abertura (DTMF)", r.door_code || "o configurado no aparelho", !!r.door_code)}</dl>`) +
      `<p class="muted" style="margin-bottom:0">O status da conta no porteiro deve ficar verde (registrado). Quem atende digita o código de abertura para liberar a porta; o porteiro só chama números internos.</p>`, (body) => {
      body.querySelectorAll("[data-copy]").forEach((c) => (c.onclick = () => navigator.clipboard?.writeText(c.dataset.copy).then(() => toast("Copiado"))));
    });
  })));
};

pages.queues = crudPage({
  title: "Filas de atendimento", sub: "Distribuição de chamadas entre os agentes",
  path: "/queues",
  columns: [
    { label: "Número", render: (r) => `<b>${esc(r.number)}</b>` }, { label: "Nome", key: "name" }, { label: "Estratégia", key: "strategy" },
    { label: "Agentes", render: (r) => r.member_extension_ids.map((id) => esc((cache.exts || []).find((e) => e.id === id)?.number || id)).join(", ") },
  ],
  fields: () => [
    { name: "number", label: "Número", required: true }, { name: "name", label: "Nome", required: true },
    { name: "strategy", label: "Estratégia", type: "select", options: [["rrmemory", "Rodízio"], ["ringall", "Tocar todos"], ["leastrecent", "Menos recente"], ["fewestcalls", "Menos chamadas"], ["random", "Aleatório"], ["linear", "Ordem fixa"]] },
    { name: "timeout", label: "Toque por agente (s)", type: "number", default: 20 },
    { name: "max_wait", label: "Espera máxima (s)", type: "number", default: 300 },
    { name: "wrapup_time", label: "Pausa pós-atendimento (s)", type: "number", default: 5 },
    { name: "announce_audio_id", label: "Áudio de boas-vindas", type: "select", numeric: true, options: audioOptions },
    { name: "member_extension_ids", label: "Agentes (ramais)", type: "multiselect", numeric: true, options: extOptions, full: true },
    ...destFields("failover_dest", "Se ninguém atender"),
    { name: "active", label: "Ativa", type: "checkbox", default: true },
  ],
});

pages.ivrs = async (el) => {
  const ivrOptionsHtml = (opts) => `<fieldset class="full" style="margin-top:12px"><legend>Opções (tecla → destino)</legend><div data-opts>${(opts || []).map(optRow).join("")}</div><button type="button" class="btn small" data-addopt>+ opção</button></fieldset>`;
  const optRow = (o = {}) => `<div class="option-row ivr"><input data-k="digit" placeholder="tecla" value="${esc(o.digit || "")}"><select data-k="dest_type">${DEST_TYPES.slice(1).map(([k, l]) => `<option value="${k}" ${o.dest_type === k ? "selected" : ""}>${l}</option>`).join("")}</select><input data-k="dest_value" placeholder="número" value="${esc(o.dest_value || "")}"><button type="button" class="btn small danger" data-rm>✕</button></div>`;
  await loadOptions();
  const rows = await api("GET", "/ivrs");
  const fields = [
    { name: "number", label: "Número", required: true }, { name: "name", label: "Nome", required: true },
    { name: "audio_id", label: "Áudio do menu", type: "select", numeric: true, options: audioOptions },
    { name: "timeout", label: "Aguardar tecla (s)", type: "number", default: 5 },
    { name: "max_retries", label: "Repetições", type: "number", default: 2 },
    ...destFields("timeout_dest", "Sem resposta"),
    { name: "active", label: "Ativa", type: "checkbox", default: true },
  ];
  el.innerHTML = `${pageHead("URAs", "Atendimento automático com menu de teclas", isAdmin() ? `<button class="btn primary" data-new>${ic("plus")}Nova URA</button>` : "")}
    ${table([
      { label: "Número", render: (r) => `<b>${esc(r.number)}</b>` }, { label: "Nome", key: "name" },
      { label: "Opções", render: (r) => r.options.map((o) => `${esc(o.digit)}→${destLabel(o.dest_type, o.dest_value)}`).join(" · ") },
    ], rows, (r) => (isAdmin() ? editBtns(r.id) : ""))}`;
  const open = (row) => {
    formModal(row ? "Editar URA" : "Nova URA", fields, row || {}, async (d, form) => {
      d.options = [...form.querySelectorAll(".option-row")].map((r) => Object.fromEntries([...r.querySelectorAll("[data-k]")].map((i) => [i.dataset.k, i.value || null]))).filter((o) => o.digit);
      await api(row ? "PUT" : "POST", row ? `/ivrs/${row.id}` : "/ivrs", d);
      toast("URA salva");
      render();
    }, ivrOptionsHtml(row?.options));
    const body = $("#modal-body");
    const bindRm = () => body.querySelectorAll("[data-rm]").forEach((b) => (b.onclick = () => b.parentElement.remove()));
    $("[data-addopt]", body).onclick = () => { $("[data-opts]", body).insertAdjacentHTML("beforeend", optRow()); bindRm(); };
    bindRm();
  };
  $("[data-new]", el) && ($("[data-new]", el).onclick = () => open(null));
  el.querySelectorAll("[data-edit]").forEach((b) => (b.onclick = () => open(rows.find((r) => r.id === Number(b.dataset.edit)))));
  el.querySelectorAll("[data-del]").forEach((b) => (b.onclick = () => guard(async () => {
    if (!confirm("Excluir URA?")) return;
    await api("DELETE", `/ivrs/${b.dataset.del}`);
    render();
  })));
};

pages.audios = async (el) => {
  const rows = await api("GET", "/audios");
  const q = isSuper() ? `&tenant_id=${state.tenantId}` : "";
  el.innerHTML = `${pageHead("Áudios", "Mensagens usadas nas URAs, filas e no discador (convertidas automaticamente)")}
    ${isAdmin() ? `<form class="card filters" data-upload><label>Nome<input name="name" required></label><label>Arquivo (wav, mp3, ogg, gsm)<input name="file" type="file" accept=".wav,.mp3,.ogg,.gsm" required></label><button class="btn primary">${ic("upload")}Enviar</button></form>` : ""}
    ${table([
      { label: "Nome", key: "name" }, { label: "Enviado em", render: (r) => fmtDate(r.created_at) },
      { label: "Ouvir", render: (r) => `<audio controls preload="none" src="/api/audios/${r.id}/file?token=${encodeURIComponent(state.token)}${q}"></audio>` },
    ], rows, (r) => (isAdmin() ? `<button class="btn small danger" data-del="${r.id}">${ic("trash", "sm")}Excluir</button>` : ""))}`;
  const form = $("[data-upload]", el);
  if (form) form.onsubmit = (ev) => guard(async () => {
    ev.preventDefault();
    await api("POST", "/audios", new FormData(form));
    toast("Áudio enviado e convertido");
    render();
  });
  el.querySelectorAll("[data-del]").forEach((b) => (b.onclick = () => guard(async () => {
    if (!confirm("Excluir áudio?")) return;
    await api("DELETE", `/audios/${b.dataset.del}`);
    render();
  })));
};

// ---------------------------------------------------------------- CDR
const cdrState = { page: 1, filters: {} };
pages.calls = async (el) => {
  const today = new Date().toISOString().slice(0, 10);
  const f = { start_date: today, end_date: today, ...cdrState.filters };
  const qs = new URLSearchParams(Object.entries(f).filter(([, v]) => v));
  const data = await api("GET", `/calls?${qs}&page=${cdrState.page}&page_size=50`);
  const tq = isSuper() ? `&tenant_id=${state.tenantId}` : "";
  const pages_ = Math.max(1, Math.ceil(data.total / 50));
  el.innerHTML = `${pageHead("Registro de chamadas", `${data.total} chamada(s) no período`, `<button class="btn" data-export>${ic("download")}Exportar CSV</button>`)}
    <form class="filters card" data-filters>
      <label>De<input type="date" name="start_date" value="${esc(f.start_date || "")}"></label>
      <label>Até<input type="date" name="end_date" value="${esc(f.end_date || "")}"></label>
      <label>Número<input name="number" value="${esc(f.number || "")}" placeholder="origem ou destino"></label>
      <label>Tipo<select name="direction"><option value="">Todos</option>${Object.entries(DIRECTION).map(([k, l]) => `<option value="${k}" ${f.direction === k ? "selected" : ""}>${l}</option>`).join("")}</select></label>
      <label>Status<select name="disposition"><option value="">Todos</option>${Object.entries(DISPOSITION).map(([k, [l]]) => `<option value="${k}" ${f.disposition === k ? "selected" : ""}>${l}</option>`).join("")}</select></label>
      <button class="btn primary">${ic("search")}Filtrar</button>
    </form>
    ${table([
      { label: "Data", render: (r) => fmtDate(r.start) },
      { label: "Tipo", render: (r) => esc(DIRECTION[r.direction] || r.direction) },
      { label: "Origem", render: (r) => dialLink(r.src) }, { label: "Destino", render: (r) => dialLink(r.dst) },
      { label: "Status", render: (r) => { const [l, c] = DISPOSITION[r.disposition] || [r.disposition, ""]; return `<span class="badge ${c}">${esc(l)}</span>`; } },
      { label: "Duração", render: (r) => fmtDur(r.duration) }, { label: "Falado", render: (r) => fmtDur(r.billsec) },
      { label: "Gravação", render: (r) => (r.recording && r.billsec ? `<audio controls preload="none" src="/api/calls/${r.id}/recording?token=${encodeURIComponent(state.token)}${tq}"></audio>` : "") },
    ], data.items)}
    <div class="pager"><button class="btn small" data-prev ${cdrState.page <= 1 ? "disabled" : ""}>‹</button> ${cdrState.page}/${pages_} <button class="btn small" data-next ${cdrState.page >= pages_ ? "disabled" : ""}>›</button></div>`;
  $("[data-filters]", el).onsubmit = (ev) => {
    ev.preventDefault();
    cdrState.filters = Object.fromEntries(new FormData(ev.target));
    cdrState.page = 1;
    render();
  };
  $("[data-prev]", el).onclick = () => { cdrState.page--; render(); };
  $("[data-next]", el).onclick = () => { cdrState.page++; render(); };
  $("[data-export]", el).onclick = () => guard(async () => {
    const res = await api("GET", `/calls/export.csv?${qs}`, undefined, { raw: true });
    const blob = await res.blob();
    const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(blob), download: "chamadas.csv" });
    a.click();
  });
};

// ---------------------------------------------------------------- discador
const RESULTS = [["transferred", "Transferido"], ["promise", "Promessa de pagamento"], ["paid_claimed", "Diz que já pagou"], ["callback", "Retornar depois"], ["optout", "Não ligar mais"], ["completed", "Concluído"]];

function flowEditorHtml(flow) {
  flow = flow || {};
  const aud = (name, val) => `<select data-flow="${name}">${audioOptions().map(([k, l]) => `<option value="${k}" ${String(k) === String(val ?? "") ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>`;
  const optRow = (o = {}) => `<div class="option-row">
      <input data-k="digit" placeholder="tecla" value="${esc(o.digit || "")}">
      <select data-k="action">${[["transfer", "Transferir"], ["hangup", "Encerrar"], ["repeat", "Repetir menu"]].map(([k, l]) => `<option value="${k}" ${o.action === k ? "selected" : ""}>${l}</option>`).join("")}</select>
      <input data-k="dest_value" placeholder="fila/ramal (se transferir)" value="${esc(o.dest_value || "")}">
      <select data-k="audio_id">${audioOptions().map(([k, l]) => `<option value="${k}" ${String(k) === String(o.audio_id ?? "") ? "selected" : ""}>${esc(l === "—" ? "sem áudio" : l)}</option>`).join("")}</select>
      <select data-k="result">${RESULTS.map(([k, l]) => `<option value="${k}" ${o.result === k ? "selected" : ""}>${l}</option>`).join("")}</select>
      <button type="button" class="btn small danger" data-rm>✕</button></div>`;
  window.__flowOptRow = optRow;
  return `<fieldset style="margin-top:14px"><legend>Call flow (o que acontece quando o cliente atende)</legend>
    <div class="form-grid">
      <label>Modo<select data-flow="mode"><option value="ivr" ${flow.mode !== "queue" ? "selected" : ""}>URA de cobrança (mensagem + teclas)</option><option value="queue" ${flow.mode === "queue" ? "selected" : ""}>Transferir direto para fila de cobradores</option><option value="trunk_queue" ${flow.mode === "trunk_queue" ? "selected" : ""}>Transferir para fila do PABX externo (Erasoft), pelo tronco</option></select></label>
      <label>Fila (modo transferência)<input data-flow="queue" value="${esc(flow.queue || "")}" placeholder="ex.: 600 ou 7014 (Erasoft)"></label>
      <label>Áudio inicial (modo fila)${aud("intro_audio_id", flow.intro_audio_id)}</label>
      <label>Mensagem principal${aud("audio_1", (flow.audio_ids || [])[0])}<span class="help">Ex.: "Olá, aqui é do provedor X, consta em aberto o valor de..."</span></label>
      <label>Mensagem do menu${aud("audio_2", (flow.audio_ids || [])[1])}<span class="help">Ex.: "Tecle 1 para falar com atendente, 2 se já pagou..."</span></label>
      <label class="check"><input type="checkbox" data-flow="say_amount" ${flow.say_amount ? "checked" : ""}> Falar o valor em aberto após a 1ª mensagem</label>
      <label>Aguardar tecla (s)<input type="number" data-flow="timeout" value="${flow.timeout ?? 6}"></label>
      <label>Repetir menu (vezes)<input type="number" data-flow="max_retries" value="${flow.max_retries ?? 2}"></label>
      <label>Áudio p/ caixa postal (AMD)${aud("machine_audio_id", flow.machine_audio_id)}</label>
    </div>
    <h4>Teclas</h4>
    <div class="option-row head"><span>Tecla</span><span>Ação</span><span>Destino</span><span>Áudio</span><span>Resultado</span><span></span></div>
    <div data-flowopts>${(flow.options || [
      { digit: "1", action: "transfer", dest_value: "600", result: "transferred" },
      { digit: "2", action: "hangup", result: "paid_claimed" },
      { digit: "3", action: "hangup", result: "promise" },
    ]).map(optRow).join("")}</div>
    <button type="button" class="btn small" data-addflowopt>+ tecla</button>
  </fieldset>`;
}

function readFlow(form) {
  const v = (n) => form.querySelector(`[data-flow="${n}"]`);
  const num = (n) => (v(n).value === "" ? null : Number(v(n).value));
  const audio_ids = [num("audio_1"), num("audio_2")].filter((x) => x);
  const options = [...form.querySelectorAll("[data-flowopts] .option-row")].map((r) => {
    const g = (k) => r.querySelector(`[data-k="${k}"]`).value;
    const destVal = g("dest_value");
    const destType = (cache.queues || []).some((q) => q.number === destVal) ? "queue" : "extension";
    return { digit: g("digit"), action: g("action"), dest_type: g("action") === "transfer" ? destType : null, dest_value: destVal || null, audio_id: g("audio_id") ? Number(g("audio_id")) : null, result: g("result") };
  }).filter((o) => o.digit);
  return {
    mode: v("mode").value, queue: v("queue").value || null, intro_audio_id: num("intro_audio_id"), audio_ids,
    say_amount: v("say_amount").checked, timeout: num("timeout") || 6, max_retries: num("max_retries") ?? 2,
    machine_audio_id: num("machine_audio_id"), options,
  };
}

const campaignFields = () => [
  { name: "name", label: "Nome da campanha", required: true },
  { name: "trunk_id", label: "Tronco de saída", type: "select", numeric: true, options: () => trunkOptions(true) },
  { name: "callerid", label: "Bina (número exibido)" },
  { name: "max_channels", label: "Ligações simultâneas", type: "number", default: 3 },
  { name: "max_attempts", label: "Tentativas por cliente", type: "number", default: 3 },
  { name: "retry_interval_min", label: "Intervalo entre tentativas (min)", type: "number", default: 60 },
  { name: "ring_timeout", label: "Tempo de toque (s)", type: "number", default: 30 },
  { name: "schedule_days", label: "Dias de discagem", type: "days", default: [1, 2, 3, 4, 5, 6] },
  { name: "schedule_start", label: "Início", type: "time", default: "08:00" },
  { name: "schedule_end", label: "Fim", type: "time", default: "20:00" },
  { name: "amd_enabled", label: "Detectar caixa postal (AMD)", type: "checkbox" },
  { name: "source", label: "Origem dos contatos", type: "select", options: [["ixc", "IXC Provedor (inadimplentes)"], ["manual", "Manual / CSV"]] },
  { name: "min_days_overdue", label: "IXC: dias de atraso mín.", type: "number", default: 5 },
  { name: "max_days_overdue", label: "IXC: dias de atraso máx.", type: "number", default: 180 },
  { name: "min_amount", label: "IXC: valor mínimo (R$)", type: "number", step: "0.01", default: 0 },
  { name: "filial_id", label: "IXC: filial (opcional)" },
];

function openCampaign(row) {
  const values = row ? { ...row, ...row.ixc_filters } : {};
  formModal(row ? "Editar campanha" : "Nova campanha", campaignFields(), values, async (d, form) => {
    const body = {
      ...d,
      flow: readFlow(form),
      ixc_filters: { min_days_overdue: d.min_days_overdue ?? 5, max_days_overdue: d.max_days_overdue ?? 180, min_amount: d.min_amount ?? 0, filial_id: d.filial_id },
    };
    ["min_days_overdue", "max_days_overdue", "min_amount", "filial_id"].forEach((k) => delete body[k]);
    await api(row ? "PUT" : "POST", row ? `/campaigns/${row.id}` : "/campaigns", body);
    toast("Campanha salva");
    render();
  }, flowEditorHtml(row?.flow));
  const body = $("#modal-body");
  const bindRm = () => body.querySelectorAll("[data-flowopts] [data-rm]").forEach((b) => (b.onclick = () => b.parentElement.remove()));
  $("[data-addflowopt]", body).onclick = () => { $("[data-flowopts]", body).insertAdjacentHTML("beforeend", window.__flowOptRow()); bindRm(); };
  bindRm();
}

pages.campaigns = async (el) => {
  await loadOptions();
  const rows = await api("GET", "/campaigns");
  const statusBadge = (s) => ({ running: '<span class="badge ok"><span class="dot"></span>Em execução</span>', paused: '<span class="badge warn"><span class="dot"></span>Pausada</span>', finished: '<span class="badge"><span class="dot"></span>Finalizada</span>', draft: '<span class="badge"><span class="dot"></span>Rascunho</span>' }[s] || s);
  el.innerHTML = `${pageHead("Discador de cobrança", "Campanhas automáticas para clientes inadimplentes (IXC Provedor)", isSupervisor() ? `<button class="btn primary" data-new>${ic("plus")}Nova campanha</button>` : "")}
    ${table([
      { label: "Campanha", render: (r) => `<b>${esc(r.name)}</b><br><span class="muted">${r.source === "ixc" ? "IXC" : "manual"} · ${r.schedule_start}-${r.schedule_end}</span>` },
      { label: "Status", render: (r) => statusBadge(r.status) },
      { label: "Contatos", render: (r) => r.stats.total },
      { label: "Pendentes", render: (r) => (r.stats.pending || 0) + (r.stats.no_answer || 0) + (r.stats.busy || 0) + (r.stats.failed || 0) + (r.stats.no_input || 0) },
      { label: "Transferidos", render: (r) => r.stats.transferred || 0 },
      { label: "Promessas", render: (r) => r.stats.promise || 0 },
      { label: "Pagos", render: (r) => r.stats.paid || 0 },
      { label: "Ativas", render: (r) => r.stats.active_calls },
    ], rows, (r) => (isSupervisor() ? `
      ${r.status === "running" ? `<button class="btn small" data-act="pause" data-id="${r.id}">${ic("pause", "sm")}Pausar</button>` : `<button class="btn small primary" data-act="start" data-id="${r.id}">${ic("play", "sm")}Iniciar</button>`}
      ${r.source === "ixc" ? `<button class="btn small" data-sync="${r.id}">${ic("refresh", "sm")}Importar IXC</button>` : ""}
      <button class="btn small" data-contacts="${r.id}">${ic("users", "sm")}Contatos</button>
      <button class="btn small" data-act="reset" data-id="${r.id}" title="Reabrir contatos não finalizados">${ic("refresh", "sm")}Reiniciar</button>
      ${editBtns(r.id)}` : `<button class="btn small" data-contacts="${r.id}">Contatos</button>`))}`;
  $("[data-new]", el) && ($("[data-new]", el).onclick = () => openCampaign(null));
  el.querySelectorAll("[data-edit]").forEach((b) => (b.onclick = () => openCampaign(rows.find((r) => r.id === Number(b.dataset.edit)))));
  el.querySelectorAll("[data-act]").forEach((b) => (b.onclick = () => guard(async () => {
    await api("POST", `/campaigns/${b.dataset.id}/${b.dataset.act}`);
    render();
  })));
  el.querySelectorAll("[data-sync]").forEach((b) => (b.onclick = () => guard(async () => {
    b.disabled = true; b.textContent = "Importando...";
    const r = await api("POST", `/campaigns/${b.dataset.sync}/sync-ixc`);
    toast(`IXC: ${r.importados} novos, ${r.atualizados} atualizados, ${r.baixados_como_pagos} pagos`);
    render();
  })));
  el.querySelectorAll("[data-del]").forEach((b) => (b.onclick = () => guard(async () => {
    if (!confirm("Excluir campanha e seus contatos?")) return;
    await api("DELETE", `/campaigns/${b.dataset.del}`);
    render();
  })));
  el.querySelectorAll("[data-contacts]").forEach((b) => (b.onclick = () => showContacts(Number(b.dataset.contacts))));
  scheduleRefresh(15000);
};

async function showContacts(cid, status = "") {
  const data = await api("GET", `/campaigns/${cid}/contacts?page_size=200${status ? "&status=" + status : ""}`);
  openModal(`Contatos da campanha #${cid}`, `
    <div class="filters">
      <label>Status<select data-status><option value="">Todos</option>${Object.entries(CONTACT_STATUS).map(([k, l]) => `<option value="${k}" ${status === k ? "selected" : ""}>${l}</option>`).join("")}</select></label>
      ${isSupervisor() ? `<label>Importar CSV (nome;telefone;telefone2;documento;valor ou relatório de boletos do IXC)<input type="file" accept=".csv" data-csv></label>
        <button class="btn" data-mailing title="Sem acentos, pontos e traços; telefones e CPF só com números">${ic("download")}Exportar mailing (Erasoft)</button>` : ""}
    </div>
    <p class="muted">${data.total} contato(s) — mostrando até 200</p>
    ${table([
      { label: "Cliente", render: (c) => `${esc(c.name)}<br><span class="muted">${esc(c.document || "")} ${c.external_id ? "· IXC #" + esc(c.external_id) : ""}</span>` },
      { label: "Telefones", render: (c) => c.phones.map(esc).join("<br>") },
      { label: "Em aberto", render: (c) => `${money(c.amount_due)}<br><span class="muted">${esc(c.oldest_due_date || "")}</span>` },
      { label: "Status", render: (c) => `<span class="badge">${esc(CONTACT_STATUS[c.status] || c.status)}</span>` },
      { label: "Tentativas", key: "attempts" },
      { label: "Tecla", key: "last_dtmf" },
      { label: "Última ligação", render: (c) => fmtDate(c.last_call_at) },
    ], data.items)}`, (body) => {
    $("[data-status]", body).onchange = (ev) => showContacts(cid, ev.target.value);
    const mail = $("[data-mailing]", body);
    if (mail) mail.onclick = () => guard(async () => {
      const res = await api("GET", `/campaigns/${cid}/contacts/mailing.csv`, undefined, { raw: true });
      const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(await res.blob()), download: `mailing-${cid}.csv` });
      a.click();
    });
    const csv = $("[data-csv]", body);
    if (csv) csv.onchange = () => guard(async () => {
      const fd = new FormData();
      fd.append("file", csv.files[0]);
      const r = await api("POST", `/campaigns/${cid}/contacts/import-csv`, fd);
      toast(`${r.importados} importados, ${r.ignorados} ignorados`);
      showContacts(cid, status);
    });
  });
}

pages.ixc = async (el) => {
  const integ = await api("GET", "/ixc");
  const fields = [
    { name: "base_url", label: "URL do IXC", required: true, placeholder: "https://ixc.seuprovedor.com.br", full: true },
    { name: "user_id", label: "ID do usuário (token)", required: true, help: "Configurações > Usuários > Token" },
    { name: "token", label: "Token", type: "password", help: integ ? "Vazio = manter o atual" : "" },
    { name: "client_url", label: "Link do cadastro do cliente (softphone)", full: true, placeholder: "https://ixc.seuprovedor.com.br/...{id}...",
      help: "Opcional. Vazio = o card do softphone abre o IXC e copia o ID do cliente para colar na busca. Preencha só se o seu IXC abrir um cliente pelo endereço (troque o número do cliente por {id})." },
    { name: "verify_ssl", label: "Verificar certificado SSL", type: "checkbox", default: true },
    { name: "active", label: "Ativa", type: "checkbox", default: true },
  ];
  el.innerHTML = `${pageHead("Integração IXC Provedor", "Fonte dos clientes inadimplentes para o discador")}
    <div class="card"><p class="muted">O discador busca no IXC os títulos em aberto (fn_areceber) vencidos e os telefones dos clientes para montar as campanhas de cobrança. Crie um usuário de API no IXC com permissão de leitura em <b>Clientes</b> e <b>Contas a receber</b>.</p>
    <form data-ixc><div class="form-grid">${fields.map((f) => fieldHtml(f, integ?.[f.name])).join("")}</div>
    <div class="form-actions"><button type="button" class="btn" data-test ${integ ? "" : "disabled"}>Testar conexão</button><button type="button" class="btn" data-preview ${integ ? "" : "disabled"}>Ver inadimplentes</button><button class="btn primary">Salvar</button></div></form>
    ${integ?.last_sync_at ? `<p class="muted">Última importação: ${fmtDate(integ.last_sync_at)}</p>` : ""}</div>
    <div data-result style="margin-top:16px"></div>`;
  const form = $("[data-ixc]", el);
  form.onsubmit = (ev) => guard(async () => {
    ev.preventDefault();
    const d = readForm(form, fields);
    if (!d.token) d.token = "";
    d.client_url = (d.client_url || "").trim() || null;
    await api("PUT", "/ixc", d);
    toast("Integração salva");
    render();
  });
  $("[data-test]", el).onclick = () => guard(async () => {
    const r = await api("POST", "/ixc/test");
    toast(`Conectado! ${r.total_clientes} clientes no IXC`);
  });
  $("[data-preview]", el).onclick = () => guard(async () => {
    $("[data-result]", el).innerHTML = '<p class="muted">Consultando IXC...</p>';
    const rows = await api("POST", "/ixc/preview?limit=50", { min_days_overdue: 5, max_days_overdue: 180 });
    $("[data-result]", el).innerHTML = `<h3>Inadimplentes (5 a 180 dias, até 50)</h3>` + table([
      { label: "Cliente", render: (d) => `${esc(d.name)} <span class="muted">#${esc(d.client_id)}</span>` },
      { label: "Telefones", render: (d) => d.phones.map(esc).join(", ") },
      { label: "Em aberto", render: (d) => money(d.amount_due) },
      { label: "Vencimento mais antigo", key: "oldest_due_date" },
      { label: "Títulos", render: (d) => d.invoices.length },
    ], rows);
  });
};

pages.users = async (el) => {
  await loadOptions().catch(() => {});
  const path = isSuper() && state.tenantId ? `/users?tenant_id=${state.tenantId}` : "/users";
  const rows = await api("GET", path, undefined, { tenant: false });
  const roles = [["admin", "Administrador"], ["supervisor", "Supervisor"], ["agent", "Agente"], ...(isSuper() ? [["superadmin", "Revendedor (superadmin)"]] : [])];
  const fields = [
    { name: "name", label: "Nome", required: true }, { name: "email", label: "E-mail", type: "email", required: true },
    { name: "password", label: "Senha", type: "password", help: "Vazio = manter (ao editar)" },
    { name: "role", label: "Perfil", type: "select", options: roles },
    { name: "extension_id", label: "Ramal do usuário", type: "select", numeric: true, options: () => [["", "—"], ...extOptions()] },
    { name: "active", label: "Ativo", type: "checkbox", default: true },
    // conta do usuário em outro PABX (ex.: Erasoft): o app só faz login e já entra nela, sem configurar nada
    { name: "gw_domain", label: "PABX externo: domínio SIP (opcional)", placeholder: "pabx.empresa.com.br ou pabx.empresa.com.br:5060",
      help: "Preencha só se o webphone deste usuário deve usar outro PABX (ex.: Erasoft) em vez do ramal UPDOWN. Vazio = sem PABX externo." },
    { name: "gw_username", label: "PABX externo: usuário/ramal" },
    { name: "gw_auth_username", label: "PABX externo: usuário de autenticação", help: "Só se for diferente do usuário" },
    { name: "gw_password", label: "PABX externo: senha", type: "password", help: "Vazio = manter (ao editar)" },
  ];
  el.innerHTML = `${pageHead("Usuários do painel", "Quem acessa o painel e com qual perfil", `<button class="btn primary" data-new>${ic("plus")}Novo usuário</button>`)}
    ${table([
      { label: "Nome", key: "name" }, { label: "E-mail", key: "email" },
      { label: "Perfil", render: (r) => esc(Object.fromEntries(roles)[r.role] || r.role) },
      { label: "Ativo", render: (r) => yesNo(r.active) },
    ], rows, (r) => `<button class="btn small" data-revoke="${r.id}" title="Desloga o usuário do webphone do Windows">${ic("logout", "sm")}Revogar acesso</button>${editBtns(r.id)}`)}`;
  el.querySelectorAll("[data-revoke]").forEach((b) => (b.onclick = () => guard(async () => {
    if (!confirm("Revogar o acesso deste usuário? O webphone do Windows dele volta para a tela de login.")) return;
    const r = await api("POST", `/users/${b.dataset.revoke}/revoke`, undefined, { tenant: false });
    toast(r.revoked ? `Acesso revogado (${r.revoked} login${r.revoked > 1 ? "s" : ""} encerrado${r.revoked > 1 ? "s" : ""})` : "Nenhum login ativo no app do Windows");
  })));
  const save = async (d, id, hadGw) => {
    const t = (k) => (d[k] || "").trim();
    const gw = { domain: t("gw_domain"), username: t("gw_username"), auth_username: t("gw_auth_username") || null, password: d.gw_password || "" };
    ["gw_domain", "gw_username", "gw_auth_username", "gw_password"].forEach((k) => delete d[k]);
    const [, host, port] = gw.domain.match(/^([A-Za-z0-9.-]+)(?::(\d+))?$/) || [];
    if (gw.domain && (!host || !gw.username)) throw new Error("PABX externo: informe o domínio (servidor ou servidor:porta) e o usuário");
    d.tenant_id = d.role === "superadmin" ? null : (isSuper() ? state.tenantId : state.user.tenant_id);
    if (!d.password) delete d.password;
    const u = await api(id ? "PUT" : "POST", id ? `/users/${id}` : "/users", d, { tenant: false });
    if (host) await api("PUT", `/users/${u.id}/gateway`, { host, port: Number(port || 5060), username: gw.username, auth_username: gw.auth_username, password: gw.password }, { tenant: false });
    else if (hadGw) await api("DELETE", `/users/${u.id}/gateway`, undefined, { tenant: false });
    toast("Usuário salvo");
    render();
  };
  $("[data-new]", el).onclick = () => formModal("Novo usuário", fields, {}, (d) => save(d));
  el.querySelectorAll("[data-edit]").forEach((b) => (b.onclick = () => guard(async () => {
    const row = rows.find((r) => r.id === Number(b.dataset.edit));
    const g = await api("GET", `/users/${row.id}/gateway`, undefined, { tenant: false });
    const vals = { ...row, gw_domain: g ? (g.port === 5060 ? g.host : `${g.host}:${g.port}`) : "", gw_username: g?.username || "", gw_auth_username: g?.auth_username || "" };
    formModal("Editar usuário", fields, vals, (d) => save(d, row.id, !!g),
      g ? `<p class="help">PABX externo: registro ${esc(g.status)}</p>` : "");
  })));
  el.querySelectorAll("[data-del]").forEach((b) => (b.onclick = () => guard(async () => {
    if (!confirm("Excluir usuário?")) return;
    await api("DELETE", `/users/${b.dataset.del}`, undefined, { tenant: false });
    render();
  })));
};

pages.system = async (el) => {
  const s = await api("GET", "/system/status", undefined, { tenant: false });
  el.innerHTML = `${pageHead("Sistema", "Diagnóstico da central telefônica", `<button class="btn primary" data-apply>${ic("refresh")}Reaplicar configuração</button>`)}
    <div class="stats">${stat("Central telefônica", s.asterisk_connected ? "Online" : "Offline", s.asterisk_connected ? "check" : "alert", s.asterisk_connected ? "good" : "warn")}${stat("Discador · chamadas ativas", s.dialer_active_calls, "target", "accent")}${stat("Servidor SIP", `${s.sip_host}:${s.sip_port}`, "server")}</div>
    <div class="filters">${[["registrations", "Registros nas operadoras"], ["contacts", "Aparelhos conectados"], ["channels", "Canais ativos"], ["version", "Versão"]].map(([w, l]) => `<button class="btn" data-info="${w}">${l}</button>`).join("")}</div>
    <pre data-out>Selecione um diagnóstico acima.</pre>`;
  $("[data-apply]", el).onclick = () => guard(async () => {
    const r = await api("POST", "/system/apply", undefined, { tenant: false });
    toast(r.reloaded ? "Configuração aplicada e recarregada" : "Arquivos gerados (Asterisk não recarregado)");
  });
  el.querySelectorAll("[data-info]").forEach((b) => (b.onclick = () => guard(async () => {
    $("[data-out]", el).textContent = (await api("GET", `/system/asterisk/${b.dataset.info}`, undefined, { tenant: false })).output;
  })));
};

// ---------------------------------------------------------------- fundo dinâmico (rede de conexões)
(function backgroundNetwork() {
  const canvas = $("#bg-net");
  const ctx = canvas.getContext("2d");
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const mouse = { x: -1e4, y: -1e4 };
  let w = 0, h = 0, pts = [], colors = ["#00bff2", "#c16ffd"], tick = 0;
  const readColors = () => {
    const cs = getComputedStyle(document.documentElement);
    colors = [cs.getPropertyValue("--accent").trim() || colors[0], cs.getPropertyValue("--brand-3").trim() || colors[1]];
  };
  function resize() {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    w = innerWidth; h = innerHeight;
    canvas.width = w * dpr; canvas.height = h * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const n = Math.round(Math.min(70, (w * h) / 24000));
    pts = Array.from({ length: n }, (_, i) => ({ x: Math.random() * w, y: Math.random() * h, vx: (Math.random() - .5) * .35, vy: (Math.random() - .5) * .35, c: i % 3 === 0 ? 1 : 0 }));
    readColors();
  }
  function frame() {
    if (++tick % 90 === 0) readColors(); // acompanha troca de tema/cores da marca
    ctx.clearRect(0, 0, w, h);
    ctx.lineWidth = 1;
    for (let i = 0; i < pts.length; i++) {
      const p = pts[i];
      for (let j = i + 1; j < pts.length; j++) {
        const q = pts[j], d = Math.hypot(p.x - q.x, p.y - q.y);
        if (d < 140) { ctx.globalAlpha = (1 - d / 140) * .35; ctx.strokeStyle = colors[0]; ctx.beginPath(); ctx.moveTo(p.x, p.y); ctx.lineTo(q.x, q.y); ctx.stroke(); }
      }
      const dm = Math.hypot(p.x - mouse.x, p.y - mouse.y);
      if (dm < 190) { ctx.globalAlpha = (1 - dm / 190) * .6; ctx.strokeStyle = colors[1]; ctx.beginPath(); ctx.moveTo(p.x, p.y); ctx.lineTo(mouse.x, mouse.y); ctx.stroke(); }
      ctx.globalAlpha = .9; ctx.fillStyle = colors[p.c];
      ctx.beginPath(); ctx.arc(p.x, p.y, p.c ? 2.2 : 1.6, 0, Math.PI * 2); ctx.fill();
      if (!still) {
        p.x += p.vx; p.y += p.vy;
        if (p.x < 0 || p.x > w) p.vx *= -1;
        if (p.y < 0 || p.y > h) p.vy *= -1;
      }
    }
    if (!still) requestAnimationFrame(frame); // o navegador pausa sozinho com a aba oculta
  }
  addEventListener("resize", resize);
  addEventListener("pointermove", (e) => { mouse.x = e.clientX; mouse.y = e.clientY; });
  resize();
  frame();
})();

// ---------------------------------------------------------------- tutoriais (primeira visita de cada página)
const TOURS = {
  reseller: [
    [".page-head", "Painel da revenda", "Aqui você acompanha todas as empresas clientes, os ramais vendidos e a receita mensal."],
    [".stats", "Indicadores da revenda", "Empresas ativas, ramais e receita atualizados a cada acesso."],
    [".table-wrap, .empty", "Suas empresas", "Clique em “Gerenciar” para entrar em uma empresa e configurar ramais, troncos e discador."],
    ["#tenant-picker", "Troca rápida de empresa", "Use este seletor para alternar entre as empresas a qualquer momento."],
    ["#menu", "Menu principal", "Revenda, operação, cobrança e configuração ficam organizados aqui."],
    ["#tour-btn", "Precisa rever?", "Clique no “?” a qualquer momento para assistir de novo ao tutorial da página."],
  ],
  dashboard: [
    [".stats", "Indicadores do dia", "Chamadas, atendidas, em curso, ramais online, tempo falado e tempo médio — atualizados a cada 10 segundos."],
    [".bars", "Chamadas por hora", "Passe o mouse sobre as barras para ver o total de cada hora."],
    [".hbars", "Por tipo e resultado", "Entrada, saída, internas e discador, e quantas foram atendidas, não atendidas ou falharam."],
    [".ext-grid, .grid-2:last-of-type .card:last-child", "Ramais e troncos", "Verde = livre, amarelo = em uso ou tocando, cinza = offline."],
    ["#menu", "Navegação", "Acesse chamadas, discador, ramais, filas, URAs e interfones pelo menu."],
    ["#wp-fab", "Webphone", "Ligue e atenda pelo navegador: ramais, números externos pelos troncos e interfones com abertura de porta."],
    ["#theme-btn", "Tema", "Alterne entre o modo escuro e o claro."],
    ["#tour-btn", "Ajuda sempre à mão", "O “?” mostra o tutorial da página em que você estiver."],
  ],
  live: [
    ["[data-c2c]", "Ligar pelo painel", "Click-to-call: o seu ramal toca e, ao atender, o número é discado."],
    [".page .card", "Chamadas em curso", "Supervisores podem escutar, sussurrar, entrar na ligação ou desligar. Pelo telefone/webphone: *5 + ramal escuta, *6 sussurra, *7 entra."],
    [".ext-grid", "Presença dos ramais", "Veja em tempo real quem está livre, em ligação ou offline."],
  ],
  calls: [
    ["[data-filters]", "Filtros", "Filtre por período, número, tipo (entrada, saída, discador) e resultado."],
    [".table-wrap, .empty", "Todas as ligações", "Cada chamada fica registrada com duração e gravação para ouvir direto aqui."],
    ["[data-export]", "Exportar", "Baixe o relatório em CSV para abrir no Excel."],
  ],
  campaigns: [
    ["[data-new]", "Nova campanha de cobrança", "Defina tronco, horário, tentativas e o roteiro da ligação (mensagem + teclas)."],
    [".table-wrap, .empty", "Campanhas", "Importe inadimplentes do IXC, inicie, pause e acompanhe transferidos, promessas e pagos."],
  ],
  ixc: [
    ["[data-ixc]", "Conexão com o IXC", "Informe a URL, o ID do usuário e o token de API do IXC Provedor."],
    ["[data-test]", "Teste", "Confirme que o painel consegue acessar o IXC."],
    ["[data-preview]", "Inadimplentes", "Veja quem seria importado para o discador antes de criar a campanha."],
  ],
  extensions: [
    ["[data-new]", "Novo ramal", "Crie ramais um a um — a senha SIP é gerada automaticamente."],
    ["[data-bulk]", "Criar em lote", "Crie dezenas de ramais de uma vez (ex.: 1001 a 1050)."],
    ["[data-prov], .table-wrap, .empty", "Dados do aparelho", "Em “Dados SIP” estão servidor, usuário e senha para o telefone ou softphone."],
  ],
  trunks: [
    ["[data-new]", "Operadoras", "Cadastre a linha SIP da operadora (com registro ou por IP)."],
    [".table-wrap, .empty", "Troncos", "Use vários troncos e defina a ordem de uso nas rotas de saída."],
  ],
  inbound: [["[data-new]", "Números recebidos", "Direcione cada DID para um ramal, fila ou URA, com horário de atendimento."]],
  outbound: [["[data-new]", "Rotas de saída", "Defina quais números saem por qual operadora, com reserva (failover)."]],
  queues: [["[data-new]", "Filas", "Distribua as ligações entre os atendentes (rodízio, tocar todos...)."]],
  ivrs: [["[data-new]", "URAs", "Monte o atendimento automático: “tecle 1 para financeiro, 2 para suporte”."]],
  audios: [["[data-upload]", "Áudios", "Envie mensagens em WAV ou MP3 — o painel converte para o formato da central."]],
  intercoms: [
    ["[data-new]", "Porteiros IP", "Cadastre os porteiros Intelbras: eles chamam qualquer ramal, fila ou URA."],
    ["[data-icsip], .table-wrap, .empty", "Configurar porteiro", "Mostra servidor, usuário, senha e DTMF para digitar no equipamento."],
  ],
  users: [["[data-new]", "Usuários", "Crie acessos de administrador, supervisor ou agente (o agente vê só as próprias ligações)."]],
  tenants: [
    ["[data-new]", "Nova empresa", "Defina o plano (ramais, canais, discador), a mensalidade e o administrador do cliente."],
    [".table-wrap, .empty", "Clientes", "“Gerenciar” entra na empresa; “Editar” ajusta o plano ou suspende o acesso."],
  ],
  branding: [
    ["[data-brand]", "Marca e cores", "Nome, cores e contatos — as cores mudam ao vivo enquanto você edita."],
    [".preview-logo", "Logos e favicon", "Envie as versões para fundo claro, escuro e o ícone da aba."],
  ],
  system: [
    [".stats", "Saúde da central", "Status da central telefônica, do discador e o endereço SIP."],
    ["[data-apply]", "Reaplicar", "Regenera e recarrega toda a configuração da central."],
  ],
};

const tourKey = (id) => `pabx_tour_${state.user?.id}_${id}`;
const isVisible = (el) => {
  if (!el) return false;
  const r = el.getBoundingClientRect();
  return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== "hidden";
};

function closeTour(id) {
  document.querySelectorAll(".tour-spot, .tour-pop, .tour-backdrop").forEach((n) => n.remove());
  if (id) localStorage.setItem(tourKey(id), "1");
  state.tour = null;
}

function offerTour(id, force = false) {
  const steps = (TOURS[id] || []).filter(([sel]) => isVisible(document.querySelector(sel)));
  if (!steps.length || (!force && localStorage.getItem(tourKey(id)))) return;
  if (WP_ONLY || (!force && window.WP && WP.session)) return; // não interrompe ligação em andamento
  closeTour();
  const label = MENU.find((m) => m.id === id)?.label || "esta página";
  state.tour = { id, steps, i: -1 };
  document.body.insertAdjacentHTML("beforeend", `<div class="tour-backdrop"></div><div class="tour-pop center" role="dialog" aria-modal="true" aria-labelledby="tour-title">
    <h3 id="tour-title" style="justify-content:center">${ic("spark")}Primeira vez em ${esc(label)}?</h3>
    <p>Faça um tour rápido de ${steps.length} passo(s) e descubra o que dá para fazer aqui.</p>
    <div class="tour-foot"><button class="btn" data-tour="skip">Pular</button><button class="btn primary" data-tour="next">${ic("play", "sm")}Seguir tutorial</button></div></div>`);
  bindTourButtons();
  $(".tour-pop [data-tour=next]").focus();
}

function bindTourButtons() {
  document.querySelectorAll("[data-tour]").forEach((b) => (b.onclick = () => {
    const t = state.tour;
    if (!t) return;
    if (b.dataset.tour === "skip" || (b.dataset.tour === "next" && t.i >= t.steps.length - 1)) return closeTour(t.id);
    showTourStep(t.i + (b.dataset.tour === "next" ? 1 : -1));
  }));
}

function showTourStep(i) {
  const t = state.tour;
  t.i = i;
  const [sel, title, text] = t.steps[i];
  const target = document.querySelector(sel);
  document.querySelectorAll(".tour-pop, .tour-backdrop").forEach((n) => n.remove());
  if (!$(".tour-spot")) document.body.insertAdjacentHTML("beforeend", '<div class="tour-spot"></div>');
  const last = i === t.steps.length - 1;
  document.body.insertAdjacentHTML("beforeend", `<div class="tour-pop" role="dialog" aria-modal="true" aria-labelledby="tour-title">
    <h3 id="tour-title">${ic("spark")}${esc(title)}</h3><p>${esc(text)}</p>
    <div class="tour-foot"><div class="tour-dots">${t.steps.map((_, k) => `<i class="${k === i ? "on" : ""}"></i>`).join("")}</div>
    <div><button class="btn ghost small" data-tour="skip">Pular</button>${i > 0 ? '<button class="btn small" data-tour="prev">Voltar</button>' : ""}<button class="btn primary small" data-tour="next">${last ? "Concluir" : "Próximo"}</button></div></div></div>`);
  bindTourButtons();
  target.scrollIntoView({ block: "center", behavior: "smooth" });
  setTimeout(placeTour, 320);
  $(".tour-pop [data-tour=next]").focus({ preventScroll: true });
}

function placeTour() {
  const t = state.tour;
  if (!t || t.i < 0) return;
  const target = document.querySelector(t.steps[t.i][0]);
  const spot = $(".tour-spot"), pop = $(".tour-pop");
  if (!target || !spot || !pop) return;
  const r = target.getBoundingClientRect(), pad = 6;
  Object.assign(spot.style, { left: `${r.left - pad}px`, top: `${r.top - pad}px`, width: `${r.width + pad * 2}px`, height: `${r.height + pad * 2}px` });
  const ph = pop.offsetHeight, pw = pop.offsetWidth;
  const below = r.bottom + pad + 12 + ph < innerHeight;
  const top = below ? r.bottom + pad + 12 : Math.max(12, r.top - pad - 12 - ph);
  const left = Math.min(Math.max(12, r.left), innerWidth - pw - 12);
  Object.assign(pop.style, { top: `${top}px`, left: `${left}px` });
}
addEventListener("resize", placeTour);
addEventListener("scroll", placeTour, true);

// ---------------------------------------------------------------- navegação
// ---------------------------------------------------------------- identidade visual (revendedor)
pages.branding = async (el) => {
  const b = await (await fetch("/api/branding")).json();
  const fields = [
    { name: "company_name", label: "Nome da empresa", required: true },
    { name: "product_name", label: "Nome do produto", help: "Ex.: PABX em Nuvem" },
    { name: "tagline", label: "Frase da tela de login", full: true },
    { name: "primary_color", label: "Cor principal", type: "color", help: "Botões, links e destaques" },
    { name: "accent_color", label: "Cor de destaque", type: "color", help: "Ícones e degradês" },
    { name: "sidebar_color", label: "Cor do menu lateral", type: "color", help: "Use uma cor escura" },
    { name: "support_phone", label: "Telefone de suporte" },
    { name: "support_email", label: "E-mail de suporte" },
    { name: "website", label: "Site", placeholder: "https://www.suaempresa.com.br" },
  ];
  const logoBox = (variant, label, bg) => {
    const src = { light: b.logo, dark: b.logo_dark, icon: b.favicon }[variant];
    return `<div style="background:${bg}"><div style="display:grid;gap:10px;justify-items:center;text-align:center">
      ${src ? `<img src="${esc(src)}" alt="logo ${variant}">` : `<span class="muted" style="${variant === "dark" ? "color:#c8d0e0" : ""}">${variant === "icon" ? "Sem ícone — usando o símbolo padrão" : "Sem logo — usando o símbolo padrão"}</span>`}
      <span style="font-size:12px;${variant === "dark" ? "color:#c8d0e0" : ""}">${label}</span>
      <span style="display:flex;gap:6px;flex-wrap:wrap;justify-content:center">
        <label class="btn small" style="flex-direction:row">${ic("upload", "sm")}Enviar<input type="file" accept="image/png,image/svg+xml,image/jpeg,image/webp,image/x-icon,.ico" data-logo="${variant}" hidden></label>
        ${src && src.startsWith("data:") ? `<button class="btn small danger" data-rmlogo="${variant}" aria-label="Remover">${ic("trash", "sm")}</button>` : ""}
      </span></div></div>`;
  };
  el.innerHTML = `${pageHead("Identidade visual", "Logo, cores e contatos exibidos no painel e na tela de login de todos os clientes")}
    <div class="grid-2">
      <form class="card" data-brand>
        <div class="card-head"><h3>Marca e cores</h3><span class="swatches"><i style="background:${esc(b.primary_color)}"></i><i style="background:${esc(b.accent_color)}"></i><i style="background:${esc(b.sidebar_color)}"></i></span></div>
        <div class="form-grid">${fields.map((f) => fieldHtml(f, b[f.name])).join("")}</div>
        <div class="form-actions"><button type="button" class="btn" data-reset>Restaurar padrão</button><button class="btn primary">${ic("check")}Salvar identidade</button></div>
      </form>
      <div class="stack">
        <div class="card"><div class="card-head"><div><h3>Logotipo</h3><div class="sub">SVG ou PNG transparente até 512 KB · logos horizontais e um ícone quadrado (mín. 256×256) para o favicon</div></div></div>
          <div class="preview-logo">${logoBox("light", "Logo para fundo claro", "var(--surface)")}${logoBox("dark", "Logo para fundo escuro (menu e login)", "var(--sidebar-bg)")}${logoBox("icon", "Ícone quadrado (favicon da aba)", "var(--surface-2)")}</div>
        </div>
        <div class="card"><h3>Pré-visualização</h3><p class="muted" style="margin:6px 0 14px">As cores são aplicadas ao vivo enquanto você edita.</p>
          <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center"><button class="btn primary" type="button">Botão principal</button><button class="btn" type="button">Secundário</button><span class="badge brand">Destaque</span><span class="badge ok"><span class="dot"></span>Online</span></div>
        </div>
      </div>
    </div>`;
  const form = $("[data-brand]", el);
  form.oninput = () => {
    const d = readForm(form, fields);
    const r = document.documentElement.style;
    r.setProperty("--brand", d.primary_color); r.setProperty("--accent", d.accent_color); r.setProperty("--sidebar-bg", d.sidebar_color);
  };
  form.onsubmit = (ev) => guard(async () => {
    ev.preventDefault();
    const d = readForm(form, fields);
    Object.keys(d).forEach((k) => (d[k] = d[k] ?? ""));
    applyBranding(await api("PUT", "/branding", d, { tenant: false }));
    toast("Identidade visual salva");
    render();
  });
  $("[data-reset]", el).onclick = () => {
    fields.forEach((f) => { if (form.elements[f.name]) form.elements[f.name].value = BRAND_DEFAULT[f.name] ?? ""; });
    form.oninput();
  };
  el.querySelectorAll("[data-logo]").forEach((inp) => (inp.onchange = () => guard(async () => {
    const fd = new FormData();
    fd.append("file", inp.files[0]);
    applyBranding(await api("POST", `/branding/logo?variant=${inp.dataset.logo}`, fd, { tenant: false }));
    toast("Logo atualizado");
    render();
  })));
  el.querySelectorAll("[data-rmlogo]").forEach((btn) => (btn.onclick = () => guard(async () => {
    applyBranding(await api("DELETE", `/branding/logo?variant=${btn.dataset.rmlogo}`, undefined, { tenant: false }));
    render();
  })));
};

// ---------------------------------------------------------------- navegação
const MENU = [
  { group: "Revenda", super: true },
  { id: "reseller", label: "Painel da revenda", icon: "store", super: true, noTenant: true },
  { id: "tenants", label: "Empresas", icon: "building", super: true, noTenant: true },
  { id: "branding", label: "Identidade visual", icon: "palette", super: true, noTenant: true },
  { id: "system", label: "Sistema", icon: "settings", super: true, noTenant: true },
  { group: "Operação" },
  { id: "dashboard", label: "Visão geral", icon: "grid" },
  { id: "live", label: "Ao vivo", icon: "pulse" },
  { id: "calls", label: "Chamadas", icon: "list" },
  { group: "Cobrança", role: isSupervisor },
  { id: "campaigns", label: "Discador", icon: "target", role: isSupervisor },
  { id: "ixc", label: "Integração IXC", icon: "link", role: isAdmin },
  { group: "Configuração", role: isAdmin },
  { id: "extensions", label: "Ramais", icon: "phone", role: isAdmin },
  { id: "trunks", label: "Troncos SIP", icon: "server", role: isAdmin },
  { id: "inbound", label: "Rotas de entrada", icon: "in", role: isAdmin },
  { id: "outbound", label: "Rotas de saída", icon: "out", role: isAdmin },
  { id: "queues", label: "Filas", icon: "users", role: isAdmin },
  { id: "ivrs", label: "URAs", icon: "tree", role: isAdmin },
  { id: "intercoms", label: "Interfones", icon: "door", role: isAdmin },
  { id: "audios", label: "Áudios", icon: "music", role: isAdmin },
  { id: "users", label: "Usuários", icon: "user", role: isAdmin },
];

function currentPage() {
  return location.hash.replace("#/", "") || (isSuper() ? "reseller" : "dashboard");
}

function renderMenu() {
  const cur = currentPage();
  $("#menu").innerHTML = MENU.filter((m) => (!m.super || isSuper()) && (!m.role || m.role()))
    .map((m) => (m.group ? `<div class="group">${m.group}</div>` : `<a href="#/${m.id}" class="${m.id === cur ? "active" : ""}" ${m.id === cur ? 'aria-current="page"' : ""}>${ic(m.icon)}<span>${m.label}</span></a>`))
    .join("");
  const item = MENU.find((m) => m.id === cur);
  $("#topbar-title").textContent = item?.label || "";
}

function setNav(open) {
  document.body.classList.toggle("nav-open", open);
  $("#backdrop").classList.toggle("hidden", !open);
}

async function loadTenants() {
  state.tenants = await api("GET", "/tenants", undefined, { tenant: false });
  if (isSuper()) {
    $("#tenant-picker").innerHTML = `<label class="tenant-select check">${ic("building")}<span class="label">Empresa</span><select id="tenant-select" aria-label="Empresa"><option value="">Todas (revenda)</option>${state.tenants.map((t) => `<option value="${t.id}" ${t.id === state.tenantId ? "selected" : ""}>${esc(t.name)}</option>`).join("")}</select></label>`;
    $("#tenant-select").onchange = (ev) => selectTenant(ev.target.value ? Number(ev.target.value) : null);
  } else {
    $("#tenant-picker").innerHTML = `<span class="badge brand">${ic("building", "sm")}${esc(state.tenants[0]?.name || "")}</span>`;
  }
}

function selectTenant(id, go = true) {
  state.tenantId = id;
  if (id) localStorage.setItem("pabx_tenant", id); else localStorage.removeItem("pabx_tenant");
  if ($("#tenant-select")) $("#tenant-select").value = id || "";
  if (go) location.hash = id ? "#/dashboard" : "#/reseller";
  render();
}

function scheduleRefresh(ms) {
  clearTimeout(state.refreshTimer);
  const page = currentPage();
  state.refreshTimer = setTimeout(() => {
    if (currentPage() === page && $("#modal").classList.contains("hidden") && !document.hidden && !state.tour) render(true);
    else scheduleRefresh(ms);
  }, ms);
}

async function render(silent = false) {
  clearTimeout(state.refreshTimer);
  if (!silent && state.tour) closeTour(state.tour.id);
  renderMenu();
  setNav(false);
  const id = currentPage();
  const el = $("#page");
  const item = MENU.find((m) => m.id === id);
  if (!pages[id] || !item || (item.super && !isSuper()) || (item.role && !item.role())) {
    el.innerHTML = emptyState("Página não encontrada", "Use o menu para navegar.");
    return;
  }
  if (isSuper() && !item.noTenant && !state.tenantId && id !== "dashboard") {
    el.innerHTML = `${pageHead(item.label)}${emptyState("Selecione uma empresa", "Escolha a empresa no seletor do topo para ver esta página.")}`;
    return;
  }
  if (!silent) el.innerHTML = '<div class="loading"><div class="skeleton" style="height:48px;width:40%"></div><div class="stats"><div class="skeleton"></div><div class="skeleton"></div><div class="skeleton"></div><div class="skeleton"></div></div><div class="skeleton" style="height:260px"></div></div>';
  try {
    await pages[id](el);
    // superadmin sem empresa no "dashboard" vê o painel da revenda
    if (!silent) setTimeout(() => offerTour(id === "dashboard" && isSuper() && !state.tenantId ? "reseller" : id), 600);
  } catch (e) { el.innerHTML = `<div class="card empty">${ic("alert")}<b>Não foi possível carregar</b><span>${esc(e.message)}</span></div>`; }
}

async function refreshStatus() {
  if (!state.token) return;
  try {
    const s = await api("GET", "/system/status", undefined, { tenant: false });
    const b = $("#ast-status");
    b.innerHTML = `<span class="dot"></span><span class="label">${s.asterisk_connected ? "Central online" : "Central offline"}</span>`;
    b.className = "badge " + (s.asterisk_connected ? "ok" : "bad");
  } catch { /* ignora */ }
}

async function boot() {
  if (!state.token || !state.user) {
    logout();
    return;
  }
  $("#login-view").classList.add("hidden");
  $("#app-view").classList.remove("hidden");
  $("#user-name").textContent = state.user.name;
  $("#user-role").textContent = ROLE_LABEL[state.user.role] || state.user.role;
  $("#avatar").textContent = state.user.name.split(/\s+/).map((p) => p[0]).slice(0, 2).join("").toUpperCase();
  if (WP_ONLY) {
    document.body.classList.add("wp-only");
    document.title = `Webphone · ${state.branding.company_name}`;
    if (window.wpStart) wpStart();
    // app do Windows fica logado: confere a cada minuto se o administrador revogou o acesso (401 -> tela de login)
    clearInterval(state.revokeTimer);
    if (window.PabxNative?.frameless) state.revokeTimer = setInterval(() => api("GET", "/auth/me", undefined, { tenant: false }).catch(() => {}), 60000);
    return;
  }
  await guard(loadTenants);
  render();
  if (window.wpStart) wpStart(); // na 1ª carga o webphone.js ainda não carregou; ele mesmo inicia
  refreshStatus();
  clearInterval(state.statusTimer);
  state.statusTimer = setInterval(refreshStatus, 30000);
}

$("#login-form").onsubmit = login;
$("#logout").onclick = logout;
$("#modal-close").onclick = closeModal;
$("#modal").addEventListener("click", (ev) => { if (ev.target.id === "modal") closeModal(); });
document.addEventListener("keydown", (ev) => {
  if (state.tour) {
    if (ev.key === "Escape") closeTour(state.tour.id);
    else if (ev.key === "ArrowRight" && state.tour.i >= 0) $(".tour-pop [data-tour=next]").click();
    else if (ev.key === "ArrowLeft" && state.tour.i > 0) showTourStep(state.tour.i - 1);
    return;
  }
  if (ev.key === "Escape") { closeModal(); setNav(false); }
});
$("#tour-btn").onclick = () => {
  const id = currentPage();
  offerTour(id === "dashboard" && isSuper() && !state.tenantId ? "reseller" : id, true);
};
$("#menu-btn").onclick = () => setNav(!document.body.classList.contains("nav-open"));
$("#backdrop").onclick = () => setNav(false);
$("#theme-btn").onclick = () => setTheme(document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark");
window.addEventListener("hashchange", () => render());
setTheme(document.documentElement.getAttribute("data-theme") || "dark");
applyBranding(state.branding);
loadBranding();
boot();

// app instalável (PWA); com certificado autoassinado o navegador recusa o service worker e segue como site
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
