// UPDOWN Webphone para Windows: janela própria com o /webphone do servidor PABX.
// Traz o próprio motor de navegador (não depende do Chrome instalado).
const { app, BrowserWindow, Tray, Menu, Notification, dialog, ipcMain, session, nativeImage, protocol, net, screen } = require("electron");
const fs = require("fs");
const path = require("path");
const { pathToFileURL } = require("url");

// Webphone embutido (cópia do frontend em ./web) para usar com outros PABX, sem servidor UPDOWN: app://local/webphone
const WEB = path.join(__dirname, "web");
const LOCAL_URL = "app://local/webphone";
protocol.registerSchemesAsPrivileged([{ scheme: "app", privileges: { standard: true, secure: true, supportFetchAPI: true, corsEnabled: true } }]);

const ICON = path.join(__dirname, "icon.png");
const CONFIG = () => path.join(app.getPath("userData"), "config.json");
let win = null, tray = null, quitting = false;

function loadConfig() {
  try { return JSON.parse(fs.readFileSync(CONFIG(), "utf8")); } catch { return {}; }
}
function saveConfig(cfg) {
  fs.mkdirSync(path.dirname(CONFIG()), { recursive: true });
  fs.writeFileSync(CONFIG(), JSON.stringify(cfg, null, 2));
}

// Endereço digitado pelo usuário: só http(s), sem caminho
function normalizeServer(raw) {
  let s = String(raw || "").trim();
  if (!/^https?:\/\//i.test(s)) s = "https://" + s;
  const u = new URL(s);
  return `${u.protocol}//${u.host}`;
}

function openWebphone() {
  const cfg = loadConfig();
  if (cfg.local) return win.loadURL(LOCAL_URL).catch(() => {});
  if (!cfg.server) return win.loadFile(path.join(__dirname, "setup.html"));
  win.loadURL(`${cfg.server}/webphone`).catch(() => {});
}

function serveLocal(request) {
  let p = decodeURIComponent(new URL(request.url).pathname);
  if (p === "/" || p === "/webphone") p = "/index.html";
  else if (p.startsWith("/static/")) p = p.slice("/static".length);
  else if (p.startsWith("/api/")) return new Response("", { status: 404 }); // sem servidor UPDOWN no modo local
  const file = path.normalize(path.join(WEB, p));
  if (!file.startsWith(WEB + path.sep)) return new Response("", { status: 403 });
  return net.fetch(pathToFileURL(file).toString());
}

// compacto para discar/falar; maior só quando chega a imagem do porteiro
const SIZES = { compact: [300, 540], video: [420, 760] };

function createWindow() {
  const bounds = loadConfig().bounds || {};
  win = new BrowserWindow({
    width: SIZES.compact[0], height: SIZES.compact[1], x: bounds.x, y: bounds.y, title: "UPDOWN Webphone", icon: ICON,
    // formato de celular: sem moldura nem barra do Windows; cantos arredondados e botões desenhados pela página
    frame: false, transparent: true, backgroundColor: "#00000000", hasShadow: true,
    resizable: false, maximizable: false, fullscreenable: false, autoHideMenuBar: true,
    webPreferences: { preload: path.join(__dirname, "preload.js"), contextIsolation: true, nodeIntegration: false, backgroundThrottling: false,
      autoplayPolicy: "no-user-gesture-required", }, // toque de chamada recebida mesmo sem clique (janela na bandeja)
  });
  win.setMenu(null);
  // fechar a janela só esconde: o webphone continua registrado para receber ligações
  win.on("close", (e) => {
    saveConfig({ ...loadConfig(), bounds: win.getNormalBounds() }); // reabre no mesmo tamanho e lugar
    if (!quitting) { e.preventDefault(); win.hide(); }
  });
  win.webContents.on("did-fail-load", (_e, code, desc, url, isMain) => {
    if (isMain && code !== -3) win.loadFile(path.join(__dirname, "setup.html"), { query: { erro: `${desc} (${url})` } });
  });
  // links externos não abrem dentro do app
  win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  openWebphone();
}

ipcMain.on("win", (_e, action) => {
  if (action === "min") return win.minimize();
  if (action === "close") return win.close(); // fechar = esconder na bandeja
  const size = SIZES[action];
  if (!size) return;
  // cresce para cima/esquerda se não couber na tela (janela costuma ficar no canto inferior direito)
  const area = screen.getDisplayMatching(win.getBounds()).workArea;
  const b = win.getBounds();
  const x = Math.max(area.x, Math.min(b.x, area.x + area.width - size[0]));
  const y = Math.max(area.y, Math.min(b.y, area.y + area.height - size[1]));
  win.setResizable(true); // o Windows ignora setBounds em janela não redimensionável
  win.setBounds({ x, y, width: size[0], height: size[1] });
  win.setResizable(false);
});

function setAutostart(on) {
  app.setLoginItemSettings({ openAtLogin: on, args: ["--hidden"] }); // abre escondido na bandeja, já registrado
  trayMenu();
}

function trayMenu() {
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: "Abrir webphone", click: () => { win.show(); win.focus(); } },
    { label: "Trocar servidor / conta…", click: () => { win.show(); win.loadFile(path.join(__dirname, "setup.html")); } },
    { type: "separator" },
    { label: "Iniciar com o Windows", type: "checkbox", checked: app.getLoginItemSettings({ args: ["--hidden"] }).openAtLogin,
      click: (m) => setAutostart(m.checked) },
    { label: "Sair", click: () => { quitting = true; app.quit(); } },
  ]));
}

ipcMain.handle("autostart", (_e, on) => {
  if (typeof on === "boolean") setAutostart(on);
  return app.getLoginItemSettings({ args: ["--hidden"] }).openAtLogin;
});

function createTray() {
  tray = new Tray(nativeImage.createFromPath(ICON).resize({ width: 16, height: 16 }));
  tray.setToolTip(`UPDOWN Webphone ${app.getVersion()}`); // versão visível: confere se a atualização entrou
  trayMenu();
  tray.on("click", () => { win.isVisible() ? win.focus() : win.show(); });
}

// Certificado autoassinado do servidor: confirma a impressão digital uma vez e depois só aceita a mesma (fixação)
app.on("certificate-error", (event, _wc, url, _error, cert, callback) => {
  const cfg = loadConfig();
  const host = new URL(url).host;
  if (cfg.local) { // outro PABX: confirma por host na primeira conexão (WebSocket wss com certificado próprio)
    event.preventDefault();
    const known = (cfg.fingerprints || {})[host];
    if (known) return callback(known === cert.fingerprint);
    const ok = dialog.showMessageBoxSync(win, { type: "question", buttons: ["Confiar", "Cancelar"], defaultId: 1, cancelId: 1,
      title: "Confirmar certificado do PABX", message: `O PABX ${host} usa um certificado próprio.`,
      detail: `Impressão digital:\n\n${cert.fingerprint}\n\nEla será lembrada e qualquer mudança será bloqueada.` }) === 0;
    if (ok) saveConfig({ ...cfg, fingerprints: { ...(cfg.fingerprints || {}), [host]: cert.fingerprint } });
    return callback(ok);
  }
  if (!cfg.server || host !== new URL(cfg.server).host) return callback(false);
  event.preventDefault();
  if (cfg.fingerprint === cert.fingerprint) return callback(true);
  if (cfg.fingerprint) {
    dialog.showMessageBoxSync(win, { type: "error", title: "Certificado diferente",
      message: "O certificado do servidor mudou e a conexão foi bloqueada por segurança.",
      detail: `Esperado: ${cfg.fingerprint}\nRecebido: ${cert.fingerprint}\n\nSe o servidor foi reinstalado, use "Trocar servidor…" no ícone da bandeja.` });
    return callback(false);
  }
  const ok = dialog.showMessageBoxSync(win, { type: "question", buttons: ["Confiar", "Cancelar"], defaultId: 1, cancelId: 1,
    title: "Confirmar certificado do servidor",
    message: `O servidor ${new URL(url).host} usa um certificado próprio.`,
    detail: `Confira com o administrador se a impressão digital é esta:\n\n${cert.fingerprint}\n\nEla será lembrada e qualquer mudança será bloqueada.` }) === 0;
  if (ok) saveConfig({ ...cfg, fingerprint: cert.fingerprint });
  callback(ok);
});

ipcMain.handle("save-server", (_e, raw) => {
  const server = normalizeServer(raw);
  const cfg = loadConfig();
  saveConfig({ server, fingerprint: cfg.server === server ? cfg.fingerprint : undefined, fingerprints: cfg.fingerprints, local: false });
  openWebphone();
  return server;
});
ipcMain.handle("use-local", () => {
  saveConfig({ ...loadConfig(), local: true });
  openWebphone();
});
ipcMain.handle("current-server", () => loadConfig().server || "");

ipcMain.on("incoming", (_e, who) => {
  win.show(); win.flashFrame(true);
  if (Notification.isSupported()) {
    const n = new Notification({ title: "Chamada recebida", body: String(who || ""), icon: ICON, urgency: "critical" });
    n.on("click", () => { win.show(); win.focus(); });
    n.show();
  }
});
ipcMain.on("ended", () => win && win.flashFrame(false));

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", () => { if (win) { win.show(); win.focus(); } });
  app.whenReady().then(() => {
    protocol.handle("app", serveLocal);
    app.setAppUserModelId("br.com.updown.webphone");
    // microfone, câmera e notificações só para o servidor configurado
    session.defaultSession.setPermissionRequestHandler((wc, permission, cb) => {
      const server = loadConfig().server;
      const fromServer = (server && wc.getURL().startsWith(server)) || wc.getURL().startsWith("app://local/");
      cb(fromServer && ["media", "notifications", "audioCapture", "videoCapture"].includes(permission));
    });
    createWindow();
    createTray();
    if (process.argv.includes("--hidden")) win.hide();
  });
  app.on("before-quit", () => { quitting = true; });
}
