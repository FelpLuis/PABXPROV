/* Webphone (JsSIP + WebRTC). Conta "UPDOWN" (automática, pelo painel) ou conta SIP de outro PABX via WebSocket (WSS),
   como num softphone (3CX/MicroSIP): servidor, usuário, senha, STUN/TURN, DTMF, microfone/alto-falante, não perturbe,
   atendimento automático, transferência e histórico. */
"use strict";

const WP = { ua: null, cfg: null, session: null, error: "", muted: false, held: false, timer: null, ring: null };
const wp$ = (id) => document.getElementById(id);
const WP_ACC_KEY = "pabx_wp_account";   // conta SIP (fica só neste dispositivo)
const WP_PREFS_KEY = "pabx_wp_prefs";   // microfone, alto-falante, não perturbe, atendimento automático
const WP_HIST_KEY = "pabx_wp_history";  // histórico local (contas de outros PABX)

const wpLoad = (k, d) => { try { return { ...d, ...JSON.parse(localStorage.getItem(k) || "{}") }; } catch { return d; } };
const wpAccount = () => wpLoad(WP_ACC_KEY, { mode: "updown" });
const wpPrefs = () => wpLoad(WP_PREFS_KEY, {});
// sem WebSocket = conta de PABX sem WSS (ex.: Erasoft): o servidor UPDOWN registra nela e faz a ponte
const wpCustom = () => { const a = wpAccount(); return a.mode === "custom" && a.user && (a.ws || a.domain) ? a : null; };

function wpStatus(text, cls = "") {
  wp$("wp-status").textContent = text;
  wp$("wp-dot").className = "wp-dot " + cls;
  wp$("wp-fab").classList.toggle("online", cls === "ok");
  wp$("wp-fab").classList.toggle("away", cls === "away");
}

function wpIntercom(number) {
  return (WP.cfg?.intercoms || []).find((i) => i.number === number);
}

// Uma só instância registrada por navegador: a janela/app /webphone tem prioridade sobre o botão do painel
const WP_CHANNEL = window.BroadcastChannel ? new BroadcastChannel("pabx-webphone") : null;

function wpPc() {
  const ice = (WP.cfg?.ice || "").split(/[\s,]+/).filter(Boolean).map((u) => ({ urls: u }));
  return { iceServers: ice, rtcpMuxPolicy: "require" };
}

// Microfone escolhido → padrão → sem microfone (só ouvir). Sem isso a falha do getUserMedia recusa a chamada
// e quem ligou (ex.: porteiro) recebe "ocupado".
async function wpMedia() {
  const mic = wpPrefs().mic;
  for (const audio of mic ? [{ deviceId: { exact: mic } }, true] : [true]) {
    try { return await navigator.mediaDevices.getUserMedia({ audio, video: false }); } catch (e) { WP.micError = e; }
  }
  toast(`Sem microfone (${WP.micError?.name || "indisponível"}): atendendo só para ouvir`, true);
  const ctx = wpAudio();
  return ctx ? ctx.createMediaStreamDestination().stream : new MediaStream(); // trilha de áudio muda: mantém a negociação de áudio
}

async function wpStart() {
  const custom = wpCustom();
  if (WP.ua || WP.starting || !window.JsSIP) return;
  if (!custom && !state.token) { if (WP_ONLY) logout(); return; } // conta UPDOWN exige login no painel
  if (!WP_ONLY && WP.standaloneOpen) return wpStatus("Em outra janela", "away");
  WP.starting = true;
  wp$("wp-fab").classList.remove("hidden");
  let socketUrl;
  if (custom && !custom.ws) {
    try {
      if (!state.token) throw new Error("Para PABX sem WebSocket, entre com sua conta UPDOWN");
      const g = await api("GET", "/webphone/gateway", undefined, { tenant: false });
      if (!g) throw new Error("Abra Ajustes e salve a conta SIP novamente");
      WP.cfg = { custom: true, gateway: true, domain: g.domain, number: custom.user, display_name: custom.display || custom.user,
        password: g.sip_password, username: g.sip_username, ice: custom.ice, dtmf: custom.dtmf || "RFC2833", intercoms: g.intercoms || [] };
    } catch (e) {
      WP.starting = false;
      WP.error = e.message;
      return wpStatus("Indisponível", "bad");
    }
    socketUrl = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/webphone/ws?token=${encodeURIComponent(state.token)}`;
  } else if (custom) {
    WP.cfg = { custom: true, domain: custom.domain || new URL(custom.ws).hostname, number: custom.user, display_name: custom.display || custom.user,
      password: custom.password, username: custom.user, authUser: custom.authUser, ice: custom.ice, dtmf: custom.dtmf || "RFC2833", intercoms: [] };
    socketUrl = custom.ws;
  } else {
    try {
      WP.cfg = await api("GET", "/webphone/config", undefined, { tenant: false });
    } catch (e) {
      WP.starting = false;
      WP.error = e.message;
      wpStatus("Indisponível", "bad");
      wp$("wp-me").textContent = "Webphone";
      wp$("wp-status").title = e.message;
      return;
    }
    WP.cfg.dtmf = "RFC2833";
    socketUrl = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}${WP.cfg.ws_path}?token=${encodeURIComponent(state.token)}`;
  }
  WP.error = "";
  const c = WP.cfg;
  wp$("wp-me").textContent = c.display_name === `Ramal ${c.number}` || c.display_name === c.number ? `Ramal ${c.number}` : `${c.display_name} · ${c.number}`;
  wp$("wp-intercoms").innerHTML = c.intercoms.map((i) => `<button class="btn small" data-wpcall="${esc(i.number)}">${ic("door", "sm")}${esc(i.name)}</button>`).join("");
  try {
    WP.ua = new JsSIP.UA({
      sockets: [new JsSIP.WebSocketInterface(socketUrl)], uri: `sip:${c.username}@${c.domain}`, password: c.password,
      authorization_user: c.authUser || undefined, display_name: c.display_name,
      register: true, session_timers: false, user_agent: "UPDOWN Webphone",
    });
  } catch (e) {
    WP.starting = false;
    WP.error = `Configuração inválida: ${e.message}`;
    return wpStatus("Configuração inválida", "bad");
  }
  WP.ua.on("connecting", () => wpStatus("Conectando…", "warn"));
  WP.ua.on("registered", () => {
    wpStatus(wpPrefs().dnd ? "Não perturbe" : "Online", wpPrefs().dnd ? "away" : "ok");
    if (WP.cfg?.gateway) setTimeout(wpGatewayCheck, 4000); // o webphone entrou no servidor; confere o registro no PABX externo
  });
  WP.ua.on("unregistered", () => wpStatus("Offline", "bad"));
  WP.ua.on("disconnected", () => wpStatus("Sem conexão", "bad"));
  WP.ua.on("registrationFailed", (e) => wpStatus(`Falha: ${e.cause}`, "bad"));
  WP.ua.on("newRTCSession", ({ session, originator, request }) => {
    const incoming = originator === "remote";
    // não perturbe só recusa ligação externa: porteiro, ramais e monitoria sempre tocam
    const external = incoming && !wpIntercom(session.remote_identity.uri.user)
      && (request.getHeader("X-PABX-Origin") === "external" || (WP.cfg?.custom && !WP.cfg.gateway));
    if (incoming && (WP.session || (external && wpPrefs().dnd))) { // ocupado ou não perturbe
      session.terminate({ status_code: 486, reason_phrase: "Busy Here" });
      if (WP.cfg?.custom) wpLocalHistory({ direction: "in", missed: true, number: session.remote_identity.uri.user, name: session.remote_identity.display_name });
      return;
    }
    if (WP.session) return;
    wpAttach(session, incoming, request);
  });
  WP.ua.start();
  if (!window.PabxNative && !c.custom) wpAppLinks(); // dentro do próprio app não oferece baixar o app
  WP.starting = false;
  if (WP_ONLY && WP_CHANNEL) WP_CHANNEL.postMessage("standalone-on");
}

function wpStop() {
  if (WP.session) try { WP.session.terminate(); } catch { /* já encerrada */ }
  if (WP.ua) { WP.ua.removeAllListeners(); WP.ua.stop(); } // sem eventos tardios sobrescrevendo o status
  WP.ua = null; WP.cfg = null;
  wp$("wp-fab").classList.add("hidden");
  if (!WP_ONLY) wp$("wp").classList.add("hidden");
}

function wpBindMedia(pc) {
  pc.addEventListener("track", (ev) => {
    const stream = ev.streams[0] || new MediaStream([ev.track]);
    if (ev.track.kind === "video") {
      wp$("wp-video").srcObject = stream;
      wp$("wp-video").classList.remove("hidden");
      window.PabxNative?.resize?.("video"); // app Windows: abre espaço para a imagem do porteiro
    } else {
      const audio = wp$("wp-audio");
      audio.srcObject = stream;
      const spk = wpPrefs().speaker;
      if (spk && audio.setSinkId) audio.setSinkId(spk).catch(() => {});
    }
  });
}

function wpAttach(session, incoming, request) {
  WP.session = session; WP.muted = false; WP.held = false;
  // ligação que está de fato no PABX externo (Erasoft): transfere pelos códigos dele; porteiro/ramais UPDOWN, por REFER
  const peer = session.remote_identity.uri.user;
  WP.viaGw = !!WP.cfg.gateway && (incoming ? request?.getHeader("X-PABX-Gateway") === "1" : !wpIntercom(peer) && !/^\*[567]/.test(peer));
  const started = Date.now();
  let answeredAt = 0;
  // teclas que quem ligou digitou desde a URA (só no PABX UPDOWN)
  const lid = incoming && request && !WP.cfg.custom ? request.getHeader("X-PABX-Linkedid") : "";
  const showDigits = async () => {
    try {
      const { digits } = await api("GET", `/webphone/digits/${encodeURIComponent(lid)}`, undefined, { tenant: false });
      wp$("wp-digits").classList.toggle("hidden", !digits.length);
      wp$("wp-digits").innerHTML = digits.length ? `${ic("key", "sm")}Digitou: ${digits.map((d) => `<kbd>${esc(d)}</kbd>`).join("")}` : "";
    } catch { /* sem dígitos */ }
  };
  if (lid) { showDigits(); WP.digitsTimer = setInterval(showDigits, 1500); }
  const remote = session.remote_identity;
  const number = remote.uri.user;
  const icm = wpIntercom(number);
  const who = icm ? icm.name : (remote.display_name && remote.display_name !== number ? remote.display_name : "");
  wp$("wp-avatar").innerHTML = icm ? ic("door", "lg") : esc((who || number).split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase());
  wp$("wp").classList.remove("hidden");
  wp$("wp").classList.add("in-call");
  wp$("wp-peer").innerHTML = `<b>${esc(who || number)}</b>${who ? `<span>${esc(number)}</span>` : ""}`;
  wp$("wp-door").classList.toggle("hidden", !icm);
  wp$("wp-door").dataset.code = icm?.door_code || "";
  wpState(incoming ? (icm ? "Interfone chamando…" : "Chamada recebida…") : "Chamando…");
  wp$("wp-answer").classList.toggle("hidden", !incoming);
  if (incoming) wpRing(true);
  if (incoming && window.PabxNative) PabxNative.incoming(String(who || number)); // app Windows/Android: notificação do sistema
  if (incoming && wpPrefs().autoAnswer) setTimeout(() => WP.session === session && wp$("wp-answer").click(), 800);
  // não espera a coleta de rede (ICE) terminar: em algumas redes ela trava e a ligação nunca sai
  let iceTimer;
  session.on("icecandidate", (e) => { clearTimeout(iceTimer); iceTimer = setTimeout(e.ready, 1000); });
  if (session.connection) wpBindMedia(session.connection);
  session.on("peerconnection", (e) => wpBindMedia(e.peerconnection));
  session.on("progress", (e) => {
    if (incoming) return;
    wpState("Tocando…");
    const earlyMedia = e && e.response && e.response.body; // 183 com áudio: o tom vem do outro lado
    if (earlyMedia) wpToneStop(); else if (!WPTONE.loop) wpTone("ringback");
  });
  session.on("accepted", () => {
    answeredAt = Date.now();
    wpRing(false);
    wp$("wp-answer").classList.add("hidden");
    WP.timer = setInterval(() => wpState(`Em ligação · ${fmtDur(Math.round((Date.now() - answeredAt) / 1000))}`, true), 1000);
    wpState("Em ligação · 0:00", true);
  });
  const end = (e) => {
    wpRing(false);
    session.connection?.getSenders().forEach((s) => s.track && s.track.stop()); // libera o microfone (stream é nosso)
    if (window.PabxNative) PabxNative.ended();
    clearInterval(WP.timer);
    clearInterval(WP.digitsTimer);
    if (WP.cfg?.custom) {
      wpLocalHistory({ direction: incoming ? "in" : "out", missed: incoming && !answeredAt, number, name: who,
        billsec: answeredAt ? Math.round((Date.now() - answeredAt) / 1000) : 0, start: new Date(started).toISOString() });
    }
    setTimeout(wpHistory, 1500); // no PABX UPDOWN o registro (CDR) chega logo após desligar
    const why = e?.cause && !["Terminated", "Canceled"].includes(e.cause) ? ` (${e.cause})` : "";
    const C = JsSIP.C.causes;
    if (!incoming && !answeredAt && [C.BUSY, C.REJECTED, C.UNAVAILABLE, C.NOT_FOUND, C.ADDRESS_INCOMPLETE, C.SIP_FAILURE_CODE].includes(e?.cause)) {
      wpTone("busy"); // ocupado / não atende / número inexistente
    } else if (answeredAt) {
      [0, 0.22, 0.44].forEach((d) => wpBeep([425], 0.15, 0.14, d)); // fim de ligação
    }
    wpState(`Encerrada${why}`);
    WP.session = null;
    setTimeout(() => {
      if (WP.session) return;
      wp$("wp").classList.remove("in-call", "kp", "xfer");
      wp$("wp-video").classList.add("hidden");
      window.PabxNative?.resize?.("compact");
      wp$("wp-video").srcObject = null;
      wp$("wp-door").classList.add("hidden");
      wp$("wp-answer").classList.add("hidden");
      ["wp-mute", "wp-hold"].forEach((id) => wp$(id).classList.remove("on"));
      wp$("wp-peer").innerHTML = "";
      wp$("wp-digits").classList.add("hidden");
      wpState("");
    }, 1800);
  };
  session.on("ended", end);
  session.on("failed", end);
}

function wpState(text, live = false) {
  wp$("wp-state").textContent = text;
  wp$("wp-state").classList.toggle("live", live);
}

async function wpDial(target) {
  target = String(target || wp$("wp-number").value).replace(/[^0-9A-Za-z*#+._-]/g, "");
  if (!target) return;
  if (!WP.ua || !WP.ua.isRegistered()) return toast(WP.error || "Webphone offline", true);
  if (WP.session || WP.dialing) return toast("Já existe uma ligação em andamento", true);
  wp$("wp").classList.remove("hidden");
  WP.dialing = true;
  const mediaStream = await wpMedia();
  WP.dialing = false;
  if (WP.session) return mediaStream.getTracks().forEach((t) => t.stop());
  WP.ua.call(`sip:${target}@${WP.cfg.domain}`, {
    mediaStream,
    rtcOfferConstraints: { offerToReceiveAudio: true, offerToReceiveVideo: !!wpIntercom(target) },
    pcConfig: wpPc(),
  });
}

// ---------------------------------------------------------------- sons de telefone (padrão brasileiro)
// Um único AudioContext, destravado no primeiro clique: sem isso o navegador/app bloqueia o toque de chamada recebida.
const WPTONE = { ctx: null, loop: null, stopAt: 0 };
const DTMF_HZ = { 1: [697, 1209], 2: [697, 1336], 3: [697, 1477], 4: [770, 1209], 5: [770, 1336], 6: [770, 1477],
  7: [852, 1209], 8: [852, 1336], 9: [852, 1477], "*": [941, 1209], 0: [941, 1336], "#": [941, 1477] };

function wpAudio() {
  if (!WPTONE.ctx) {
    try { WPTONE.ctx = new AudioContext(); } catch { return null; }
  }
  const spk = wpPrefs().speaker; // toques no alto-falante escolhido, quando o navegador permite
  if (spk && WPTONE.ctx.setSinkId && WPTONE.ctx.sinkId !== spk) WPTONE.ctx.setSinkId(spk).catch(() => {});
  if (WPTONE.ctx.state === "suspended") WPTONE.ctx.resume().catch(() => {});
  return WPTONE.ctx;
}
["pointerdown", "keydown"].forEach((ev) => addEventListener(ev, () => wpAudio(), { once: true, capture: true }));

function wpBeep(freqs, dur, vol, at = 0) {
  const c = wpAudio();
  if (!c) return;
  const t = c.currentTime + at, g = c.createGain();
  g.gain.setValueAtTime(0, t);
  g.gain.linearRampToValueAtTime(vol, t + 0.015); // rampa curta: sem estalo
  g.gain.setValueAtTime(vol, t + dur - 0.03);
  g.gain.linearRampToValueAtTime(0, t + dur);
  g.connect(c.destination);
  freqs.forEach((f) => { const o = c.createOscillator(); o.frequency.value = f; o.connect(g); o.start(t); o.stop(t + dur); });
}

// tipo -> [desenho de um ciclo, duração do ciclo em s, tocar no máximo por N s (0 = até parar)]
const WP_TONES = {
  ringback: [() => wpBeep([425], 1.0, 0.16), 5, 0],                                        // chamando: 1 s ligado, 4 s desligado
  busy: [() => wpBeep([425], 0.25, 0.18), 0.5, 4],                                         // ocupado
  ring: [() => { [0, 0.45].forEach((d) => wpBeep([440, 480], 0.38, 0.28, d)); }, 3, 0],      // campainha "trim-trim"
};

function wpTone(kind) {
  wpToneStop();
  const [draw, period, maxSec] = WP_TONES[kind];
  draw();
  WPTONE.kind = kind;
  WPTONE.stopAt = maxSec ? Date.now() + maxSec * 1000 : 0;
  WPTONE.loop = setInterval(() => (WPTONE.stopAt && Date.now() >= WPTONE.stopAt ? wpToneStop() : draw()), period * 1000);
  if (kind === "ring" && navigator.vibrate) navigator.vibrate([400, 200, 400]);
}

function wpToneStop() {
  clearInterval(WPTONE.loop);
  WPTONE.loop = null;
  WPTONE.kind = "";
}

function wpRing(on) { // toque de chamada recebida
  on ? wpTone("ring") : wpToneStop();
}

function wpKey(k) {
  if (DTMF_HZ[k]) wpBeep(DTMF_HZ[k], 0.12, 0.12); // tom de tecla, como no telefone
  if (WP_ONLY && navigator.vibrate) navigator.vibrate(8); // toque leve no celular
  // no modo transferir o teclado digita o destino em vez de mandar tom
  if (WP.session && WP.session.isEstablished() && !wp$("wp").classList.contains("xfer")) WP.session.sendDTMF(k, { transportType: WP.cfg.dtmf });
  else wp$("wp-number").value += k;
}

async function wpAppLinks() {
  let any = false;
  for (const id of ["wp-app-win", "wp-app-android"]) {
    const a = wp$(id);
    const ok = await fetch(a.getAttribute("href"), { method: "HEAD" }).then((r) => r.ok).catch(() => false);
    a.classList.toggle("hidden", !ok);
    any = any || ok;
  }
  wp$("wp-apps").classList.toggle("hidden", !any);
}

function wpLocalHistory(entry) {
  let list = [];
  try { list = JSON.parse(localStorage.getItem(WP_HIST_KEY) || "[]"); } catch { /* vazio */ }
  list.unshift({ start: new Date().toISOString(), billsec: 0, name: "", ...entry });
  localStorage.setItem(WP_HIST_KEY, JSON.stringify(list.slice(0, 100)));
}

async function wpHistory() {
  if (!WP.cfg) return;
  let items = [];
  if (WP.cfg.custom) {
    try { items = JSON.parse(localStorage.getItem(WP_HIST_KEY) || "[]"); } catch { /* vazio */ }
  } else {
    try { items = await api("GET", "/webphone/history", undefined, { tenant: false }); } catch { return; }
  }
  wp$("wp-history").innerHTML = items.length ? items.map((h) => {
    const kind = h.missed ? ["Perdida", "missed", "in"] : h.direction === "in" ? ["Recebida", "in", "in"] : ["Feita", "out", "out"];
    const raw = (h.name || "").replace(/"/g, "").split("<")[0].trim();
    const name = raw && raw !== h.number ? raw : h.number;
    return `<button class="wp-hist ${kind[1]}" data-wpdial="${esc(h.number)}" title="Ligar para ${esc(h.number)}">
      <span class="wp-hist-ic">${ic(kind[2], "sm")}</span>
      <span class="wp-hist-main"><b>${esc(name)}</b><small>${kind[0]} · ${esc(h.start ? new Date(h.start).toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "")}</small></span>
      <span class="wp-hist-dur">${h.billsec ? fmtDur(h.billsec) : ""}</span></button>`;
  }).join("") : '<p class="muted" style="text-align:center;margin:8px 0">Nenhuma ligação ainda.</p>';
}

async function wpGatewayCheck() {
  const g = await api("GET", "/webphone/gateway", undefined, { tenant: false }).catch(() => null);
  if (g && g.status !== "registrado" && WP.cfg?.gateway) wpStatus(`PABX externo: ${g.status}`, "warn");
  return g;
}

async function wpFillSettings() {
  const f = wp$("wp-settings");
  const acc = wpAccount(), prefs = wpPrefs();
  ["mode", "ws", "domain", "user", "authUser", "password", "display", "ice", "dtmf"].forEach((k) => { if (f.elements[k]) f.elements[k].value = acc[k] || (k === "mode" ? "updown" : k === "dtmf" ? "RFC2833" : ""); });
  if (WP_LOCAL || !state.token) f.elements.mode.value = "custom"; // sem login UPDOWN só existe a conta de outro PABX
  f.elements.dnd.checked = !!prefs.dnd;
  f.elements.autoAnswer.checked = !!prefs.autoAnswer;
  if (window.PabxNative?.autostart) { // só no app do Windows
    wp$("wp-autostart").classList.remove("hidden");
    PabxNative.autostart().then((on) => { f.elements.autostart.checked = on; }).catch(() => {});
  }
  f.classList.toggle("is-custom", f.elements.mode.value === "custom");
  wp$("wp-gw-status").textContent = "";
  f.elements.password.placeholder = "";
  if (acc.mode === "custom" && !acc.ws && state.token) {
    wpGatewayCheck().then((g) => {
      if (!g) return;
      wp$("wp-gw-status").textContent = `Conexão pelo servidor UPDOWN · registro no PABX: ${g.status}`;
      f.elements.password.placeholder = "(mantida)";
    });
  }
  let devices = [];
  try { devices = await navigator.mediaDevices.enumerateDevices(); } catch { /* sem permissão */ }
  const opts = (kind, sel) => `<option value="">Padrão do sistema</option>` + devices.filter((d) => d.kind === kind && d.deviceId && d.deviceId !== "default")
    .map((d, i) => `<option value="${esc(d.deviceId)}" ${d.deviceId === sel ? "selected" : ""}>${esc(d.label || `${kind === "audioinput" ? "Microfone" : "Alto-falante"} ${i + 1}`)}</option>`).join("");
  f.elements.mic.innerHTML = opts("audioinput", prefs.mic);
  f.elements.speaker.innerHTML = opts("audiooutput", prefs.speaker);
  f.elements.speaker.disabled = !("setSinkId" in HTMLMediaElement.prototype);
}

async function wpSaveSettings(ev) {
  ev.preventDefault();
  const f = wp$("wp-settings"), v = (k) => f.elements[k].value.trim();
  const acc = { mode: v("mode") };
  if (acc.mode === "custom") {
    Object.assign(acc, { ws: v("ws"), domain: v("domain"), user: v("user"), authUser: v("authUser"), password: f.elements.password.value, display: v("display"), ice: v("ice"), dtmf: v("dtmf") });
    if (!acc.user) return toast("Informe o usuário SIP", true);
    if (acc.ws && !/^wss?:\/\/.+/i.test(acc.ws)) return toast("WebSocket deve começar com wss:// (ou deixe vazio)", true);
    if (!acc.ws) { // PABX sem WebSocket: o servidor UPDOWN guarda a conta e registra nela
      if (!state.token) return toast("Para PABX sem WebSocket, entre com sua conta UPDOWN (o servidor faz a ponte)", true);
      const [, host, port] = acc.domain.match(/^([^:\s]+)(?::(\d+))?$/) || [];
      if (!host) return toast("Informe o domínio SIP (ex.: pabx.empresa.com.br ou pabx.empresa.com.br:5060)", true);
      try {
        await api("PUT", "/webphone/gateway", { host, port: Number(port || 5060), username: acc.user, auth_username: acc.authUser || null,
          password: acc.password, display_name: acc.display || null }, { tenant: false });
      } catch (e) { return toast(e.message, true); }
      acc.password = ""; // a senha fica só no servidor
    }
  }
  if (state.token && !(acc.mode === "custom" && !acc.ws)) api("DELETE", "/webphone/gateway", undefined, { tenant: false }).catch(() => {});
  localStorage.setItem(WP_ACC_KEY, JSON.stringify(acc));
  if (window.PabxNative?.autostart) PabxNative.autostart(f.elements.autostart.checked).catch(() => {});
  localStorage.setItem(WP_PREFS_KEY, JSON.stringify({ mic: v("mic"), speaker: v("speaker"), dnd: f.elements.dnd.checked, autoAnswer: f.elements.autoAnswer.checked }));
  toast("Configurações salvas");
  wpStop();
  if (WP_ONLY) wp$("wp").classList.remove("hidden");
  wpStart();
  wpTab("keys");
}

function wpTab(tab) {
  wp$("wp").dataset.tab = tab;
  document.querySelectorAll("[data-wptab]").forEach((b) => b.classList.toggle("on", b.dataset.wptab === tab));
  wp$("wp-history").classList.toggle("hidden", tab !== "history");
  wp$("wp-keys").classList.toggle("hidden", tab !== "keys");
  wp$("wp-settings").classList.toggle("hidden", tab !== "settings");
  if (tab === "history") wpHistory();
  if (tab === "settings") wpFillSettings();
}

function wpInit() {
  if (window.PabxNative?.frameless) { wp$("win-min").onclick = () => PabxNative.minimize(); wp$("win-close").onclick = () => PabxNative.close(); }
  if (WP_ONLY) wp$("wp").classList.remove("hidden");
  wp$("wp").dataset.tab = "keys";
  document.querySelectorAll("[data-wptab]").forEach((b) => (b.onclick = () => wpTab(b.dataset.wptab)));
  wp$("wp-settings").onsubmit = wpSaveSettings;
  wp$("wp-settings").elements.mode.onchange = (e) => wp$("wp-settings").classList.toggle("is-custom", e.target.value === "custom");
  wp$("wp-popout").onclick = () => {
    const w = window.open("/webphone", "updown-webphone", "width=340,height=600");
    if (w) w.focus();
  };
  if (WP_CHANNEL) {
    WP_CHANNEL.onmessage = ({ data }) => {
      if (WP_ONLY) { if (data === "who") WP_CHANNEL.postMessage("standalone-on"); return; }
      if (data === "standalone-on" && !WP.standaloneOpen) { WP.standaloneOpen = true; wpStop(); wp$("wp-fab").classList.remove("hidden"); wpStatus("Em outra janela", "away"); }
      if (data === "standalone-off") { WP.standaloneOpen = false; wpStart(); }
    };
    if (WP_ONLY) addEventListener("pagehide", () => WP_CHANNEL.postMessage("standalone-off"));
    else WP_CHANNEL.postMessage("who");
  }
  const keys = [["1", ""], ["2", "ABC"], ["3", "DEF"], ["4", "GHI"], ["5", "JKL"], ["6", "MNO"], ["7", "PQRS"], ["8", "TUV"], ["9", "WXYZ"], ["*", ""], ["0", "+"], ["#", ""]];
  wp$("wp-keys").innerHTML = keys.map(([k, l]) => `<button class="wp-key" data-key="${k}">${k}<small>${l}</small></button>`).join("");
  wp$("wp-keys").onclick = (e) => { const k = e.target.closest("[data-key]"); if (k) wpKey(k.dataset.key); };
  wp$("wp-fab").onclick = () => {
    if (WP.standaloneOpen) return window.open("/webphone", "updown-webphone", "width=340,height=600")?.focus();
    wp$("wp").classList.toggle("hidden");
    if (WP.error) toast(WP.error, true);
  };
  wp$("wp-close").onclick = () => wp$("wp").classList.add("hidden");
  wp$("wp-call").onclick = () => wpDial();
  wp$("wp-call-big").onclick = () => wpDial();
  wp$("wp-kp").onclick = () => { wp$("wp").classList.toggle("kp"); wp$("wp").classList.remove("xfer"); };
  const num = wp$("wp-number");
  wp$("wp-del").onclick = () => { num.value = num.value.slice(0, -1); };
  wp$("wp-del").ondblclick = () => { num.value = ""; };
  // no app, digitar no teclado do computador funciona como no telefone
  if (WP_ONLY) document.addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.altKey || e.metaKey || e.target.closest("input, select, textarea") || wp$("wp").dataset.tab !== "keys" && !WP.session) return;
    if (/^[0-9*#]$/.test(e.key)) { e.preventDefault(); wpKey(e.key); }
    else if (e.key === "Backspace" && !WP.session) wp$("wp-del").click();
    else if (e.key === "Enter" && !WP.session) wpDial();
  });
  wp$("wp-number").onkeydown = (e) => { if (e.key === "Enter") wpDial(); };
  wp$("wp-hangup").onclick = () => WP.session && WP.session.terminate();
  wp$("wp-answer").onclick = async () => {
    const session = WP.session;
    if (!session || session.isEstablished() || WP.answering) return;
    WP.answering = true;
    wpRing(false);
    const mediaStream = await wpMedia().finally(() => { WP.answering = false; });
    if (WP.session !== session || session.isEnded()) return mediaStream.getTracks().forEach((t) => t.stop());
    const icm = wpIntercom(session.remote_identity.uri.user);
    session.answer({ mediaStream, pcConfig: wpPc() });
    if (icm) toast(`Interfone ${icm.name}: use “Abrir porta” para liberar`);
  };
  wp$("wp-mute").onclick = () => {
    if (!WP.session) return;
    WP.muted = !WP.muted;
    WP.muted ? WP.session.mute() : WP.session.unmute();
    wp$("wp-mute").classList.toggle("on", WP.muted);
  };
  wp$("wp-hold").onclick = () => {
    if (!WP.session || !WP.session.isEstablished()) return;
    WP.held = !WP.held;
    WP.held ? WP.session.hold() : WP.session.unhold();
    wp$("wp-hold").classList.toggle("on", WP.held);
  };
  wp$("wp-transfer").onclick = () => { // abre o modo transferir: teclado digita o ramal de destino
    if (!WP.session || !WP.session.isEstablished()) return;
    const on = !wp$("wp").classList.contains("xfer");
    wp$("wp").classList.toggle("xfer", on);
    wp$("wp").classList.toggle("kp", on);
    wp$("wp-xfer").querySelector("[data-xfer=attended]").classList.toggle("hidden", !WP.viaGw);
    wp$("wp-number").value = "";
    if (on) wp$("wp-number").focus();
  };
  wp$("wp-xfer").onclick = (e) => {
    const b = e.target.closest("[data-xfer]");
    const target = wp$("wp-number").value.replace(/[^0-9A-Za-z*#+._-]/g, "");
    if (!b || !WP.session || !WP.session.isEstablished()) return;
    if (!target) return toast("Digite o ramal de destino", true);
    const attended = b.dataset.xfer === "attended";
    if (attended) { // consultada no outro PABX (Erasoft): código *4 + ramal do próprio PABX
      try { WP.session.sendDTMF("*4" + target.replace(/[^0-9*#]/g, ""), { transportType: WP.cfg.dtmf, duration: 160, interToneGap: 120 }); }
      catch { return toast("O áudio ainda está conectando, tente de novo em instantes", true); }
    } else { // direta: REFER; o servidor repassa ao PABX externo quando a ligação está nele
      const session = WP.session;
      session.refer(`sip:${target}@${WP.cfg.domain}`, { eventHandlers: {
        // aceita (202): a ligação já é do destino, este lado sai como num telefone comum
        requestSucceeded: () => { try { session.terminate(); } catch { /* já encerrada */ } },
        requestFailed: () => toast(`A transferência para ${target} foi recusada`, true),
      } });
    }
    toast(attended ? `Chamando ${target}: fale com ele e desligue para completar a transferência` : `Transferindo para ${target}`);
    wp$("wp").classList.remove("xfer", "kp");
    wp$("wp-number").value = "";
  };
  wp$("wp-door").onclick = () => {
    const code = wp$("wp-door").dataset.code;
    if (!code) return toast("Cadastre o código de abertura no interfone (Configuração › Interfones)", true);
    WP.session.sendDTMF(code, { transportType: WP.cfg.dtmf, duration: 160, interToneGap: 120 });
    toast("Código de abertura enviado");
  };
  wp$("wp-intercoms").onclick = (e) => { const b = e.target.closest("[data-wpcall]"); if (b) wpDial(b.dataset.wpcall); };
  // números clicáveis em outras telas (ex.: registro de chamadas)
  document.addEventListener("click", (e) => { const b = e.target.closest("[data-wpdial]"); if (b) wpDial(b.dataset.wpdial); });
  addEventListener("beforeunload", () => WP.ua && WP.ua.stop());
}
wpInit();
if (WP_LOCAL) wp$("wp-settings").elements.mode.querySelector('[value="updown"]').remove(); // app sem servidor UPDOWN
if (document.body.classList.contains("wp-guest") && !wpCustom()) { // primeira vez com outro PABX: abre a configuração
  wp$("wp-settings").elements.mode.value = "custom";
  wpTab("settings");
}
if ((state.token && state.user) || (WP_ONLY && wpCustom())) wpStart();
