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
  t.textContent = msg;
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
  const res = await fetch("/api/auth/login", { method: "POST", body: new URLSearchParams(form) });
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
  state.token = null; state.user = null;
  $("#app-view").classList.add("hidden");
  $("#login-view").classList.remove("hidden");
}

// ---------------------------------------------------------------- formatação
const fmtDate = (v) => (v ? new Date(v).toLocaleString("pt-BR") : "");
const fmtDur = (s) => { s = Number(s) || 0; const m = Math.floor(s / 60); return `${m}:${String(s % 60).padStart(2, "0")}`; };
const money = (v) => Number(v || 0).toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
const yesNo = (v) => (v ? '<span class="badge ok">sim</span>' : '<span class="badge">não</span>');
const DEST_TYPES = [["", "—"], ["extension", "Ramal"], ["queue", "Fila"], ["ivr", "URA"], ["external", "Número externo"], ["hangup", "Desligar"]];
const DAYS = [[1, "Seg"], [2, "Ter"], [3, "Qua"], [4, "Qui"], [5, "Sex"], [6, "Sáb"], [7, "Dom"]];
const DISPOSITION = { ANSWERED: ["Atendida", "ok"], "NO ANSWER": ["Não atendida", "warn"], BUSY: ["Ocupado", "warn"], FAILED: ["Falha", "bad"], CONGESTION: ["Congestionado", "bad"] };
const DIRECTION = { inbound: "Entrada", outbound: "Saída", internal: "Interna", dialer: "Discador" };
const CONTACT_STATUS = {
  pending: "Pendente", dialing: "Discando", answered: "Atendeu", transferred: "Transferido", promise: "Promessa de pagamento",
  optout: "Não ligar", callback: "Retornar", completed: "Concluído", paid: "Pago (IXC)", paid_claimed: "Diz que pagou",
  no_answer: "Não atendeu", busy: "Ocupado", failed: "Falha", congestion: "Congestionado", no_input: "Sem resposta", machine: "Caixa postal",
};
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
      return `<label${cls}>${esc(f.label)}<span>${DAYS.map(([d, l]) => `<label class="check" style="display:inline-flex;margin-right:8px"><input type="checkbox" data-day="${f.name}" value="${d}" ${sel.has(d) ? "checked" : ""}>${l}</label>`).join("")}</span>${help}</label>`;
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

function table(columns, rows, actions) {
  if (!rows.length) return '<div class="card muted">Nenhum registro.</div>';
  return `<div class="table-wrap"><table><thead><tr>${columns.map((c) => `<th>${esc(c.label)}</th>`).join("")}${actions ? "<th></th>" : ""}</tr></thead><tbody>${rows
    .map((r, i) => `<tr>${columns.map((c) => `<td>${c.render ? c.render(r) : esc(r[c.key])}</td>`).join("")}${actions ? `<td class="actions">${actions(r, i)}</td>` : ""}</tr>`)
    .join("")}</tbody></table></div>`;
}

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
function crudPage({ title, path, columns, fields, defaults = {}, beforeSave, canEdit = isAdmin, extraActions, headerExtra }) {
  return async (el) => {
    await loadOptions();
    const rows = await api("GET", path);
    const f = typeof fields === "function" ? fields() : fields;
    el.innerHTML = `<div class="page-head"><h2>${title}</h2><div>${headerExtra ? headerExtra() : ""}${canEdit() ? '<button class="btn primary" data-new>+ Novo</button>' : ""}</div></div>${table(columns, rows, (r) =>
      `${extraActions ? extraActions(r) : ""}${canEdit() ? `<button class="btn small" data-edit="${r.id}">Editar</button><button class="btn small danger" data-del="${r.id}">Excluir</button>` : ""}`)}`;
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
  el.innerHTML = `
    <div class="page-head"><h2>Visão geral - hoje</h2><span class="muted">atualiza a cada 10s</span></div>
    <div class="stats">
      ${stat("Chamadas", t.total)}${stat("Atendidas", t.answered)}${stat("Entrada", t.by_direction.inbound || 0)}
      ${stat("Saída", t.by_direction.outbound || 0)}${stat("Discador", t.by_direction.dialer || 0)}
      ${stat("Tempo falado", fmtDur(t.talk_seconds))}${stat("TMA", fmtDur(t.avg_talk_seconds))}
      ${stat("Em curso agora", d.live.channels.length)}
    </div>
    <div class="grid-2">
      <div class="card"><h3>Chamadas por hora</h3>
        <div class="bars">${t.by_hour.map((n, h) => `<div style="height:${(n / max) * 100}%" data-tip="${h}h: ${n}"></div>`).join("")}</div>
        <div class="bars-axis">${t.by_hour.map((_, h) => `<span>${h % 3 === 0 ? h : ""}</span>`).join("")}</div>
      </div>
      <div class="card"><h3>Ramais e troncos</h3>
        ${d.live.connected ? `<div class="ext-grid">${d.live.endpoints.map((e) => `<div class="ext ${esc(e.state)}" title="${esc(e.state)}">${e.type === "tronco" ? "☎ " : ""}${esc(e.name)}</div>`).join("") || '<span class="muted">Nenhum</span>'}</div>` : '<span class="badge bad">Asterisk desconectado</span>'}
        ${d.running_campaigns.length ? `<h3 style="margin-top:16px">Campanhas em execução</h3>${d.running_campaigns.map((c) => `<div>${esc(c.name)} — <b>${c.active_calls}</b> chamadas ativas</div>`).join("")}` : ""}
      </div>
    </div>
    <div class="card" style="margin-top:16px"><h3>Chamadas em curso</h3>${liveTable(d.live.channels)}</div>`;
  bindLive(el);
  scheduleRefresh(10000);
};

function stat(label, value) {
  return `<div class="card stat"><div class="value">${esc(value)}</div><div class="label">${esc(label)}</div></div>`;
}

function liveTable(channels) {
  return table(
    [
      { label: "Canal", render: (c) => esc(c.channel) },
      { label: "De", render: (c) => esc(c.callerid) },
      { label: "Para", render: (c) => esc(c.connected || c.exten) },
      { label: "Estado", render: (c) => `<span class="badge">${esc(c.state)}</span>` },
      { label: "Aplicação", render: (c) => esc(c.application) },
      { label: "Duração", render: (c) => esc(c.duration) },
    ],
    channels,
    isSupervisor() ? (c) => `<button class="btn small" data-spy="${esc(c.channel)}">Escutar</button><button class="btn small danger" data-hangup="${esc(c.channel)}">Desligar</button>` : null,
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
      { name: "supervisor_extension", label: "Seu ramal (vai tocar)", required: true },
      { name: "mode", label: "Modo", type: "select", options: [["listen", "Só escutar"], ["whisper", "Sussurrar ao agente"], ["barge", "Entrar na conversa"]] },
    ], {}, async (d) => {
      await api("POST", "/live/spy", { ...d, channel: b.dataset.spy });
      toast("Seu ramal vai tocar");
    });
  }));
}

pages.live = async (el) => {
  const d = await api("GET", "/live");
  el.innerHTML = `<div class="page-head"><h2>Ao vivo</h2><button class="btn primary" data-c2c>Click-to-call</button></div>
    ${d.connected ? "" : '<p class="badge bad">Asterisk desconectado</p>'}
    <div class="card" style="margin-bottom:16px"><h3>Status dos ramais</h3><div class="ext-grid">${d.endpoints.map((e) => `<div class="ext ${esc(e.state)}" title="${esc(e.state)}">${e.type === "tronco" ? "☎ " : ""}${esc(e.name)} <span class="muted">${esc(e.state)}</span></div>`).join("")}</div></div>
    <div class="card"><h3>Chamadas em curso</h3>${liveTable(d.channels)}</div>`;
  bindLive(el);
  $("[data-c2c]", el).onclick = () => formModal("Click-to-call", [
    { name: "extension", label: "Ramal de origem", required: true },
    { name: "number", label: "Número de destino", required: true },
  ], {}, async (data) => { await api("POST", "/live/originate", data); toast("Ligando... atenda o seu ramal"); });
  scheduleRefresh(5000);
};

pages.reseller = async (el) => {
  const d = await api("GET", "/reseller/summary", undefined, { tenant: false });
  el.innerHTML = `<div class="page-head"><h2>Revenda - visão geral</h2></div>
    <div class="stats">${stat("Empresas", d.total_tenants)}${stat("Ativas", d.active_tenants)}${stat("Ramais", d.total_extensions)}${stat("Receita mensal", money(d.monthly_revenue))}</div>
    ${table([
      { label: "Empresa", render: (r) => `<b>${esc(r.name)}</b> <span class="muted">${esc(r.slug)}</span>` },
      { label: "Status", render: (r) => (r.active ? '<span class="badge ok">ativa</span>' : '<span class="badge bad">suspensa</span>') },
      { label: "Ramais", render: (r) => `${r.extensions}/${r.max_extensions}` },
      { label: "Troncos", key: "trunks" }, { label: "Chamadas", key: "calls" }, { label: "Campanhas", key: "campaigns" },
      { label: "Mensalidade", render: (r) => money(r.monthly_price) },
    ], d.tenants, (r) => `<button class="btn small" data-open="${r.id}">Gerenciar</button>`)}
    <p class="muted">Selecione uma empresa no topo (ou em "Gerenciar") para administrar ramais, troncos e discador.</p>`;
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

pages.tenants = async (el) => {
  const rows = await api("GET", "/tenants", undefined, { tenant: false });
  el.innerHTML = `<div class="page-head"><h2>Empresas (clientes da revenda)</h2><button class="btn primary" data-new>+ Nova empresa</button></div>
    ${table([
      { label: "Empresa", render: (r) => `<b>${esc(r.name)}</b>` }, { label: "Identificador", key: "slug" },
      { label: "Plano", render: (r) => `${r.max_extensions} ramais · ${r.max_channels} canais · ${r.max_dialer_channels} discador` },
      { label: "Mensalidade", render: (r) => money(r.monthly_price) },
      { label: "Status", render: (r) => (r.active ? '<span class="badge ok">ativa</span>' : '<span class="badge bad">suspensa</span>') },
    ], rows, (r) => `<button class="btn small" data-open="${r.id}">Gerenciar</button><button class="btn small" data-edit="${r.id}">Editar</button><button class="btn small danger" data-del="${r.id}">Excluir</button>`)}`;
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
    title: "Ramais",
    path: "/extensions",
    columns: [
      { label: "Ramal", render: (r) => `<b>${esc(r.number)}</b>` }, { label: "Nome", key: "name" },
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
      { name: "webrtc", label: "WebRTC (navegador)", type: "checkbox" },
      { name: "active", label: "Ativo", type: "checkbox", default: true },
    ],
    beforeSave: (d) => { if (!d.secret) delete d.secret; return d; },
    extraActions: (r) => `<button class="btn small" data-prov="${r.id}">Configurar aparelho</button>`,
    headerExtra: () => (isAdmin() ? '<button class="btn" data-bulk>Criar em lote</button> ' : ""),
  });
  await page(el);
  el.querySelectorAll("[data-prov]").forEach((b) => (b.onclick = () => guard(async () => {
    const p = await api("GET", `/extensions/${b.dataset.prov}/provisioning`);
    openModal(`Ramal ${p.ramal} - ${p.nome}`, `<p>Use estes dados no telefone IP ou softphone (Zoiper, MicroSIP, Linphone...):</p>
      <pre>Servidor / domínio: ${esc(p.servidor)}\nPorta: ${p.porta} (${p.transporte})\nUsuário: ${esc(p.usuario)}\nUsuário de autenticação: ${esc(p.usuario)}\nSenha: ${esc(p.senha)}</pre>`);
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
  title: "Troncos SIP (operadoras)",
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
  title: "Rotas de entrada (DIDs)",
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
  title: "Rotas de saída",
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
pages.queues = crudPage({
  title: "Filas de atendimento",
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
  el.innerHTML = `<div class="page-head"><h2>URAs (atendimento automático)</h2>${isAdmin() ? '<button class="btn primary" data-new>+ Nova</button>' : ""}</div>
    ${table([
      { label: "Número", render: (r) => `<b>${esc(r.number)}</b>` }, { label: "Nome", key: "name" },
      { label: "Opções", render: (r) => r.options.map((o) => `${esc(o.digit)}→${destLabel(o.dest_type, o.dest_value)}`).join(" · ") },
    ], rows, (r) => (isAdmin() ? `<button class="btn small" data-edit="${r.id}">Editar</button><button class="btn small danger" data-del="${r.id}">Excluir</button>` : ""))}`;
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
  el.innerHTML = `<div class="page-head"><h2>Áudios (URA, filas, discador)</h2></div>
    ${isAdmin() ? `<form class="card filters" data-upload><label>Nome<input name="name" required></label><label>Arquivo (wav, mp3, ogg, gsm)<input name="file" type="file" accept=".wav,.mp3,.ogg,.gsm" required></label><button class="btn primary">Enviar</button></form>` : ""}
    ${table([
      { label: "Nome", key: "name" }, { label: "Enviado em", render: (r) => fmtDate(r.created_at) },
      { label: "Ouvir", render: (r) => `<audio controls preload="none" src="/api/audios/${r.id}/file?token=${encodeURIComponent(state.token)}${q}"></audio>` },
    ], rows, (r) => (isAdmin() ? `<button class="btn small danger" data-del="${r.id}">Excluir</button>` : ""))}`;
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
  el.innerHTML = `<div class="page-head"><h2>Registro de chamadas</h2><button class="btn" data-export>Exportar CSV</button></div>
    <form class="filters card" data-filters>
      <label>De<input type="date" name="start_date" value="${esc(f.start_date || "")}"></label>
      <label>Até<input type="date" name="end_date" value="${esc(f.end_date || "")}"></label>
      <label>Número<input name="number" value="${esc(f.number || "")}" placeholder="origem ou destino"></label>
      <label>Tipo<select name="direction"><option value="">Todos</option>${Object.entries(DIRECTION).map(([k, l]) => `<option value="${k}" ${f.direction === k ? "selected" : ""}>${l}</option>`).join("")}</select></label>
      <label>Status<select name="disposition"><option value="">Todos</option>${Object.entries(DISPOSITION).map(([k, [l]]) => `<option value="${k}" ${f.disposition === k ? "selected" : ""}>${l}</option>`).join("")}</select></label>
      <button class="btn primary">Filtrar</button>
    </form>
    <p class="muted">${data.total} chamada(s)</p>
    ${table([
      { label: "Data", render: (r) => fmtDate(r.start) },
      { label: "Tipo", render: (r) => esc(DIRECTION[r.direction] || r.direction) },
      { label: "Origem", render: (r) => esc(r.src) }, { label: "Destino", render: (r) => esc(r.dst) },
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
      <label>Modo<select data-flow="mode"><option value="ivr" ${flow.mode !== "queue" ? "selected" : ""}>URA de cobrança (mensagem + teclas)</option><option value="queue" ${flow.mode === "queue" ? "selected" : ""}>Transferir direto para fila de cobradores</option></select></label>
      <label>Fila (modo transferência)<input data-flow="queue" value="${esc(flow.queue || "")}" placeholder="ex.: 600"></label>
      <label>Áudio inicial (modo fila)${aud("intro_audio_id", flow.intro_audio_id)}</label>
      <label>Mensagem principal${aud("audio_1", (flow.audio_ids || [])[0])}<span class="help">Ex.: "Olá, aqui é do provedor X, consta em aberto o valor de..."</span></label>
      <label>Mensagem do menu${aud("audio_2", (flow.audio_ids || [])[1])}<span class="help">Ex.: "Tecle 1 para falar com atendente, 2 se já pagou..."</span></label>
      <label class="check"><input type="checkbox" data-flow="say_amount" ${flow.say_amount ? "checked" : ""}> Falar o valor em aberto após a 1ª mensagem</label>
      <label>Aguardar tecla (s)<input type="number" data-flow="timeout" value="${flow.timeout ?? 6}"></label>
      <label>Repetir menu (vezes)<input type="number" data-flow="max_retries" value="${flow.max_retries ?? 2}"></label>
      <label>Áudio p/ caixa postal (AMD)${aud("machine_audio_id", flow.machine_audio_id)}</label>
    </div>
    <h4>Teclas</h4>
    <div class="option-row muted"><span>Tecla</span><span>Ação</span><span>Destino</span><span>Áudio</span><span>Resultado</span><span></span></div>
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
  const statusBadge = (s) => ({ running: '<span class="badge ok">em execução</span>', paused: '<span class="badge warn">pausada</span>', finished: '<span class="badge">finalizada</span>', draft: '<span class="badge">rascunho</span>' }[s] || s);
  el.innerHTML = `<div class="page-head"><h2>Discador - campanhas de cobrança</h2>${isSupervisor() ? '<button class="btn primary" data-new>+ Nova campanha</button>' : ""}</div>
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
      ${r.status === "running" ? `<button class="btn small" data-act="pause" data-id="${r.id}">Pausar</button>` : `<button class="btn small primary" data-act="start" data-id="${r.id}">Iniciar</button>`}
      ${r.source === "ixc" ? `<button class="btn small" data-sync="${r.id}">Importar do IXC</button>` : ""}
      <button class="btn small" data-contacts="${r.id}">Contatos</button>
      <button class="btn small" data-edit="${r.id}">Editar</button>
      <button class="btn small" data-act="reset" data-id="${r.id}">Reiniciar</button>
      <button class="btn small danger" data-del="${r.id}">Excluir</button>` : `<button class="btn small" data-contacts="${r.id}">Contatos</button>`))}`;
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
      ${isSupervisor() ? `<label>Importar CSV (nome;telefone;telefone2;documento;valor)<input type="file" accept=".csv" data-csv></label>` : ""}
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
    { name: "verify_ssl", label: "Verificar certificado SSL", type: "checkbox", default: true },
    { name: "active", label: "Ativa", type: "checkbox", default: true },
  ];
  el.innerHTML = `<div class="page-head"><h2>Integração IXC Provedor</h2></div>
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
  ];
  el.innerHTML = `<div class="page-head"><h2>Usuários do painel</h2><button class="btn primary" data-new>+ Novo</button></div>
    ${table([
      { label: "Nome", key: "name" }, { label: "E-mail", key: "email" },
      { label: "Perfil", render: (r) => esc(Object.fromEntries(roles)[r.role] || r.role) },
      { label: "Ativo", render: (r) => yesNo(r.active) },
    ], rows, (r) => `<button class="btn small" data-edit="${r.id}">Editar</button><button class="btn small danger" data-del="${r.id}">Excluir</button>`)}`;
  const save = async (d, id) => {
    d.tenant_id = d.role === "superadmin" ? null : (isSuper() ? state.tenantId : state.user.tenant_id);
    if (!d.password) delete d.password;
    await api(id ? "PUT" : "POST", id ? `/users/${id}` : "/users", d, { tenant: false });
    toast("Usuário salvo");
    render();
  };
  $("[data-new]", el).onclick = () => formModal("Novo usuário", fields, {}, (d) => save(d));
  el.querySelectorAll("[data-edit]").forEach((b) => (b.onclick = () => {
    const row = rows.find((r) => r.id === Number(b.dataset.edit));
    formModal("Editar usuário", fields, row, (d) => save(d, row.id));
  }));
  el.querySelectorAll("[data-del]").forEach((b) => (b.onclick = () => guard(async () => {
    if (!confirm("Excluir usuário?")) return;
    await api("DELETE", `/users/${b.dataset.del}`, undefined, { tenant: false });
    render();
  })));
};

pages.system = async (el) => {
  const s = await api("GET", "/system/status", undefined, { tenant: false });
  el.innerHTML = `<div class="page-head"><h2>Sistema</h2><button class="btn primary" data-apply>Reaplicar configuração</button></div>
    <div class="stats">${stat("Asterisk", s.asterisk_connected ? "conectado" : "desconectado")}${stat("Discador - chamadas ativas", s.dialer_active_calls)}${stat("Servidor SIP", `${s.sip_host}:${s.sip_port}`)}</div>
    <div class="filters">${["registrations", "contacts", "channels", "version"].map((w) => `<button class="btn" data-info="${w}">${w}</button>`).join("")}</div>
    <pre data-out>Selecione um diagnóstico acima.</pre>`;
  $("[data-apply]", el).onclick = () => guard(async () => {
    const r = await api("POST", "/system/apply", undefined, { tenant: false });
    toast(r.reloaded ? "Configuração aplicada e recarregada" : "Arquivos gerados (Asterisk não recarregado)");
  });
  el.querySelectorAll("[data-info]").forEach((b) => (b.onclick = () => guard(async () => {
    $("[data-out]", el).textContent = (await api("GET", `/system/asterisk/${b.dataset.info}`, undefined, { tenant: false })).output;
  })));
};

// ---------------------------------------------------------------- navegação
const MENU = [
  { group: "Revenda", super: true },
  { id: "reseller", label: "Visão da revenda", super: true, noTenant: true },
  { id: "tenants", label: "Empresas", super: true, noTenant: true },
  { id: "system", label: "Sistema", super: true, noTenant: true },
  { group: "Operação" },
  { id: "dashboard", label: "Dashboard" },
  { id: "live", label: "Ao vivo" },
  { id: "calls", label: "Chamadas" },
  { group: "Cobrança" },
  { id: "campaigns", label: "Discador", role: isSupervisor },
  { id: "ixc", label: "Integração IXC", role: isAdmin },
  { group: "Configuração", role: isAdmin },
  { id: "extensions", label: "Ramais", role: isAdmin },
  { id: "trunks", label: "Troncos SIP", role: isAdmin },
  { id: "inbound", label: "Rotas de entrada", role: isAdmin },
  { id: "outbound", label: "Rotas de saída", role: isAdmin },
  { id: "queues", label: "Filas", role: isAdmin },
  { id: "ivrs", label: "URAs", role: isAdmin },
  { id: "audios", label: "Áudios", role: isAdmin },
  { id: "users", label: "Usuários", role: isAdmin },
];

function currentPage() {
  return location.hash.replace("#/", "") || (isSuper() ? "reseller" : "dashboard");
}

function renderMenu() {
  const cur = currentPage();
  $("#menu").innerHTML = MENU.filter((m) => (!m.super || isSuper()) && (!m.role || m.role()))
    .map((m) => (m.group ? `<div class="group">${m.group}</div>` : `<a href="#/${m.id}" class="${m.id === cur ? "active" : ""}">${m.label}</a>`))
    .join("");
}

async function loadTenants() {
  state.tenants = await api("GET", "/tenants", undefined, { tenant: false });
  if (isSuper()) {
    $("#tenant-picker").innerHTML = `<label class="check">Empresa: <select id="tenant-select"><option value="">— selecione —</option>${state.tenants.map((t) => `<option value="${t.id}" ${t.id === state.tenantId ? "selected" : ""}>${esc(t.name)}</option>`).join("")}</select></label>`;
    $("#tenant-select").onchange = (ev) => selectTenant(ev.target.value ? Number(ev.target.value) : null);
  } else {
    $("#tenant-picker").innerHTML = `<b>${esc(state.tenants[0]?.name || "")}</b>`;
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
    if (currentPage() === page && $("#modal").classList.contains("hidden")) render(true);
  }, ms);
}

async function render(silent = false) {
  clearTimeout(state.refreshTimer);
  renderMenu();
  const id = currentPage();
  const el = $("#page");
  const item = MENU.find((m) => m.id === id);
  if (!pages[id] || !item) { el.innerHTML = "<p>Página não encontrada</p>"; return; }
  if (isSuper() && !item.noTenant && !state.tenantId && id !== "dashboard") {
    el.innerHTML = '<div class="card">Selecione uma empresa no topo da página.</div>';
    return;
  }
  if (!silent) el.innerHTML = '<p class="muted">Carregando...</p>';
  try { await pages[id](el); } catch (e) { el.innerHTML = `<div class="card error">${esc(e.message)}</div>`; }
}

async function refreshStatus() {
  if (!state.token) return;
  try {
    const s = await api("GET", "/system/status", undefined, { tenant: false });
    const b = $("#ast-status");
    b.textContent = s.asterisk_connected ? "Asterisk online" : "Asterisk offline";
    b.className = "badge " + (s.asterisk_connected ? "ok" : "bad");
  } catch { /* ignora */ }
}

async function boot() {
  if (!state.token || !state.user) { logout(); return; }
  $("#login-view").classList.add("hidden");
  $("#app-view").classList.remove("hidden");
  $("#user-name").textContent = `${state.user.name} (${state.user.role})`;
  await guard(loadTenants);
  render();
  refreshStatus();
  setInterval(refreshStatus, 30000);
}

$("#login-form").onsubmit = login;
$("#logout").onclick = logout;
$("#modal-close").onclick = closeModal;
window.addEventListener("hashchange", () => render());
boot();
