/* Webphone integrado (JsSIP + WebRTC): ligações internas, para fora pelos troncos e interfones com vídeo/abertura. */
"use strict";

const WP = { ua: null, cfg: null, session: null, error: "", muted: false, held: false, timer: null, ring: null };
const wp$ = (id) => document.getElementById(id);

function wpStatus(text, cls = "") {
  const el = wp$("wp-status");
  el.textContent = text;
  el.className = "badge " + cls;
  wp$("wp-fab").classList.toggle("online", cls === "ok");
  wp$("wp-fab").classList.toggle("away", cls === "away");
}

function wpIntercom(number) {
  return (WP.cfg?.intercoms || []).find((i) => i.number === number);
}

// Uma só instância registrada por navegador: a janela/app /webphone tem prioridade sobre o botão do painel
const WP_CHANNEL = window.BroadcastChannel ? new BroadcastChannel("pabx-webphone") : null;

async function wpStart() {
  if (WP.ua || WP.starting || !state.token || !window.JsSIP) return;
  if (!WP_ONLY && WP.standaloneOpen) return wpStatus("Em outra janela", "away");
  WP.starting = true;
  wp$("wp-fab").classList.remove("hidden");
  try {
    WP.cfg = await api("GET", "/webphone/config", undefined, { tenant: false });
  } catch (e) {
    WP.starting = false;
    WP.error = e.message;
    wpStatus("Indisponível", "bad");
    wp$("wp-me").textContent = e.message;
    return;
  }
  WP.error = "";
  const c = WP.cfg;
  wp$("wp-me").textContent = c.display_name === `Ramal ${c.number}` ? c.display_name : `Ramal ${c.number} · ${c.display_name}`;
  wp$("wp-intercoms").innerHTML = c.intercoms.map((i) => `<button class="btn small" data-wpcall="${esc(i.number)}">${ic("door", "sm")}${esc(i.name)}</button>`).join("");
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const socket = new JsSIP.WebSocketInterface(`${proto}://${location.host}${c.ws_path}?token=${encodeURIComponent(state.token)}`);
  WP.ua = new JsSIP.UA({
    sockets: [socket], uri: `sip:${c.username}@${c.domain}`, password: c.password, display_name: c.display_name,
    register: true, session_timers: false, user_agent: "UPDOWN Webphone",
  });
  WP.ua.on("connecting", () => wpStatus("Conectando…", "warn"));
  WP.ua.on("registered", () => wpStatus("Online", "ok"));
  WP.ua.on("unregistered", () => wpStatus("Offline", "bad"));
  WP.ua.on("disconnected", () => wpStatus("Sem conexão", "bad"));
  WP.ua.on("registrationFailed", (e) => wpStatus(`Falha: ${e.cause}`, "bad"));
  WP.ua.on("newRTCSession", ({ session, originator, request }) => {
    if (WP.session) { // já em ligação: recusa a segunda
      if (originator === "remote") session.terminate({ status_code: 486, reason_phrase: "Busy Here" });
      return;
    }
    wpAttach(session, originator === "remote", request);
  });
  WP.ua.start();
  if (!window.PabxNative) wpAppLinks(); // dentro do próprio app não oferece baixar o app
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
    } else {
      wp$("wp-audio").srcObject = stream;
    }
  });
}

function wpAttach(session, incoming, request) {
  WP.session = session; WP.muted = false; WP.held = false;
  // teclas que quem ligou digitou desde a URA (e ao vivo durante a chamada)
  const lid = incoming && request ? request.getHeader("X-PABX-Linkedid") : "";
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
  wp$("wp").classList.remove("hidden");
  wp$("wp").classList.add("in-call");
  wp$("wp-peer").innerHTML = `<b>${esc(who || number)}</b>${who ? `<span>${esc(number)}</span>` : ""}`;
  wp$("wp-door").classList.toggle("hidden", !icm);
  wp$("wp-door").dataset.code = icm?.door_code || "";
  wpState(incoming ? (icm ? "Interfone chamando…" : "Chamada recebida…") : "Chamando…");
  wp$("wp-answer").classList.toggle("hidden", !incoming);
  if (incoming) wpRing(true);
  if (incoming && window.PabxNative) PabxNative.incoming(String(who || number)); // app Windows/Android: notificação do sistema
  if (session.connection) wpBindMedia(session.connection);
  session.on("peerconnection", (e) => wpBindMedia(e.peerconnection));
  session.on("progress", () => !incoming && wpState("Tocando…"));
  session.on("accepted", () => {
    wpRing(false);
    wp$("wp-answer").classList.add("hidden");
    const t0 = Date.now();
    WP.timer = setInterval(() => wpState(`Em ligação · ${fmtDur(Math.round((Date.now() - t0) / 1000))}`, true), 1000);
    wpState("Em ligação · 0:00", true);
  });
  const end = (e) => {
    wpRing(false);
    if (window.PabxNative) PabxNative.ended();
    clearInterval(WP.timer);
    clearInterval(WP.digitsTimer);
    setTimeout(wpHistory, 1500); // o registro (CDR) chega logo após desligar
    const why = e?.cause && !["Terminated", "Canceled"].includes(e.cause) ? ` (${e.cause})` : "";
    wpState(`Encerrada${why}`);
    WP.session = null;
    setTimeout(() => {
      if (WP.session) return;
      wp$("wp").classList.remove("in-call");
      wp$("wp-video").classList.add("hidden");
      wp$("wp-video").srcObject = null;
      wp$("wp-door").classList.add("hidden");
      wp$("wp-answer").classList.add("hidden");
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

const WP_PC = { iceServers: [], rtcpMuxPolicy: "require" };

function wpDial(target) {
  target = String(target || wp$("wp-number").value).replace(/[^0-9*#+]/g, "");
  if (!target) return;
  if (!WP.ua || !WP.ua.isRegistered()) return toast(WP.error || "Webphone offline", true);
  if (WP.session) return toast("Já existe uma ligação em andamento", true);
  wp$("wp").classList.remove("hidden");
  WP.ua.call(`sip:${target}@${WP.cfg.domain}`, {
    mediaConstraints: { audio: true, video: false },
    rtcOfferConstraints: { offerToReceiveAudio: true, offerToReceiveVideo: !!wpIntercom(target) },
    pcConfig: WP_PC,
  });
}

function wpRing(on) {
  if (!on) { if (WP.ring) { clearInterval(WP.ring.loop); WP.ring.ctx.close(); WP.ring = null; } return; }
  if (WP.ring) return;
  try {
    const ctx = new AudioContext();
    const beep = () => {
      [0, 0.45].forEach((delay) => {
        const o = ctx.createOscillator(), g = ctx.createGain();
        o.frequency.value = 425; g.gain.value = 0.08;
        o.connect(g).connect(ctx.destination);
        o.start(ctx.currentTime + delay); o.stop(ctx.currentTime + delay + 0.35);
      });
    };
    beep();
    WP.ring = { ctx, loop: setInterval(beep, 2500) };
  } catch { /* sem áudio: só o aviso visual */ }
}

function wpKey(k) {
  if (WP.session && WP.session.isEstablished()) WP.session.sendDTMF(k, { transportType: "RFC2833" });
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

async function wpHistory() {
  if (!WP.cfg) return;
  let items = [];
  try { items = await api("GET", "/webphone/history", undefined, { tenant: false }); } catch { return; }
  wp$("wp-history").innerHTML = items.length ? items.map((h) => {
    const kind = h.missed ? ["Perdida", "missed", "in"] : h.direction === "in" ? ["Recebida", "in", "in"] : ["Feita", "out", "out"];
    const name = h.name && !h.name.includes(h.number) ? h.name : h.name.replace(/"/g, "").split("<")[0].trim();
    return `<button class="wp-hist ${kind[1]}" data-wpdial="${esc(h.number)}" title="Ligar para ${esc(h.number)}">
      <span class="wp-hist-ic">${ic(kind[2], "sm")}</span>
      <span class="wp-hist-main"><b>${esc(name && name !== h.number ? name : h.number)}</b><small>${kind[0]} · ${esc(h.start ? new Date(h.start).toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "")}</small></span>
      <span class="wp-hist-dur">${h.billsec ? fmtDur(h.billsec) : ""}</span></button>`;
  }).join("") : '<p class="muted" style="text-align:center">Nenhuma ligação ainda.</p>';
}

function wpTab(tab) {
  document.querySelectorAll("[data-wptab]").forEach((b) => b.classList.toggle("on", b.dataset.wptab === tab));
  wp$("wp-history").classList.toggle("hidden", tab !== "history");
  wp$("wp-keys").classList.toggle("hidden", tab === "history");
  if (tab === "history") wpHistory();
}

function wpInit() {
  if (WP_ONLY) wp$("wp").classList.remove("hidden");
  document.querySelectorAll("[data-wptab]").forEach((b) => (b.onclick = () => wpTab(b.dataset.wptab)));
  wp$("wp-popout").onclick = () => {
    const w = window.open("/webphone", "updown-webphone", "width=420,height=780");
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
  const keys = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "*", "0", "#"];
  wp$("wp-keys").innerHTML = keys.map((k) => `<button class="wp-key" data-key="${k}">${k}</button>`).join("");
  wp$("wp-keys").onclick = (e) => { const k = e.target.closest("[data-key]"); if (k) wpKey(k.dataset.key); };
  wp$("wp-fab").onclick = () => {
    if (WP.standaloneOpen) return window.open("/webphone", "updown-webphone", "width=420,height=780")?.focus();
    wp$("wp").classList.toggle("hidden");
    if (WP.error) toast(WP.error, true);
  };
  wp$("wp-close").onclick = () => wp$("wp").classList.add("hidden");
  wp$("wp-call").onclick = () => wpDial();
  wp$("wp-number").onkeydown = (e) => { if (e.key === "Enter") wpDial(); };
  wp$("wp-hangup").onclick = () => WP.session && WP.session.terminate();
  wp$("wp-answer").onclick = () => {
    if (!WP.session) return;
    const icm = wpIntercom(WP.session.remote_identity.uri.user);
    WP.session.answer({ mediaConstraints: { audio: true, video: false }, pcConfig: WP_PC });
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
  wp$("wp-door").onclick = () => {
    const code = wp$("wp-door").dataset.code;
    if (!code) return toast("Cadastre o código de abertura no interfone (Configuração › Interfones)", true);
    WP.session.sendDTMF(code, { transportType: "RFC2833", duration: 160, interToneGap: 120 });
    toast("Código de abertura enviado");
  };
  wp$("wp-intercoms").onclick = (e) => { const b = e.target.closest("[data-wpcall]"); if (b) wpDial(b.dataset.wpcall); };
  // números clicáveis em outras telas (ex.: registro de chamadas)
  document.addEventListener("click", (e) => { const b = e.target.closest("[data-wpdial]"); if (b) wpDial(b.dataset.wpdial); });
  addEventListener("beforeunload", () => WP.ua && WP.ua.stop());
}
wpInit();
if (state.token && state.user) wpStart();
