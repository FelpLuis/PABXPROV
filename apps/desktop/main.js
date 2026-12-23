// UPDOWN Webphone para Windows: janela própria com o /webphone do servidor PABX.
// Traz o próprio motor de navegador (não depende do Chrome instalado).
const { app, BrowserWindow, Tray, Menu, Notification, dialog, ipcMain, session, nativeImage, screen, net, shell } = require("electron");
const { spawn } = require("child_process");
const fs = require("fs");
const path = require("path");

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
  // o antigo modo "outro PABX" sem servidor saiu: a conta vem do login no servidor UPDOWN
  if (!cfg.server || cfg.local) return win.loadFile(path.join(__dirname, "setup.html"));
  win.loadURL(`${cfg.server}/webphone`).catch(() => {});
}

// compacto para discar/falar; maior só quando chega a imagem do porteiro
const SIZES = { compact: [280, 460], video: [420, 760], xfer: [510, 460] }; // xfer: lista de colegas ao lado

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
  // links externos (ex.: cadastro do cliente no IXC) abrem no navegador do PC, nunca dentro do app
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//i.test(url)) shell.openExternal(url);
    return { action: "deny" };
  });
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
    { label: "Trocar servidor…", click: () => { win.show(); win.loadFile(path.join(__dirname, "setup.html")); } },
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

// Abrir porta de porteiro só alcançável na rede local (ex.: Hikvision 192.168.x): o app faz o PUT,
// o servidor assina o digest (a senha do porteiro nunca chega ao PC). Só aceita IP privado.
function privateHost(h) {
  const m = /^(\d+)\.(\d+)\.\d+\.\d+$/.exec(h || "");
  return !!m && (m[1] === "10" || (m[1] === "172" && m[2] >= 16 && m[2] <= 31) || (m[1] === "192" && m[2] === "168"));
}
ipcMain.handle("door", (_e, url, body, auth) => new Promise((resolve) => {
  let u;
  try { u = new URL(String(url)); } catch { return resolve({ error: "URL inválida" }); }
  if (!/^https?:$/.test(u.protocol) || !privateHost(u.hostname)) return resolve({ error: "Só porteiros na rede local" });
  const headers = { "Content-Type": "application/xml" };
  if (auth) headers.Authorization = String(auth);
  // porteiros usam certificado próprio no HTTPS
  const req = require(u.protocol === "https:" ? "https" : "http").request(u, { method: "PUT", headers, timeout: 4000, rejectUnauthorized: false }, (res) => {
    res.resume();
    resolve({ status: res.statusCode, challenge: res.headers["www-authenticate"] || "" });
  });
  req.on("timeout", () => req.destroy(new Error("timeout")));
  req.on("error", (err) => resolve({ error: err.message }));
  req.end(String(body || ""));
}));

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

// Atualização automática: o servidor publica a versão nova (install/build-apps.sh -> /downloads/versions.json);
// o app baixa o instalador e instala em silêncio fora de ligação, reabrindo em seguida.
const newer = (a, b) => { const x = a.split(".").map(Number), y = b.split(".").map(Number);
  for (let i = 0; i < 3; i++) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0);
  return false; };
let updateFile = null;
async function checkUpdate() {
  const { server } = loadConfig();
  if (!server || !app.isPackaged || updateFile) return;
  try {
    const r = await net.fetch(`${server}/downloads/versions.json`, { cache: "no-store" });
    const v = r.ok ? String((await r.json()).windows || "") : "";
    if (!/^\d+\.\d+\.\d+$/.test(v) || !newer(v, app.getVersion())) return;
    const exe = await net.fetch(`${server}/downloads/UPDOWN-Webphone-Setup.exe`, { cache: "no-store" });
    if (!exe.ok) return;
    const file = path.join(app.getPath("temp"), `UPDOWN-Webphone-Setup-${v}.exe`);
    fs.writeFileSync(file, Buffer.from(await exe.arrayBuffer()));
    updateFile = file;
    installWhenIdle();
  } catch { /* sem servidor agora: tenta na próxima */ }
}
async function installWhenIdle() {
  const wc = win.webContents; // sem página carregada não há ligação; página travada conta como ocupada e tenta depois
  const busy = wc.getURL() && await Promise.race([wc.executeJavaScript("typeof WP !== 'undefined' && !!WP.session").catch(() => false),
    new Promise((r) => setTimeout(() => r(true), 5000))]);
  if (busy) return setTimeout(installWhenIdle, 30000); // nunca derruba uma ligação
  spawn(updateFile, ["/S"], { detached: true, stdio: "ignore" }).unref(); // o instalador fecha e reabre o app
  quitting = true;
  app.quit();
}

ipcMain.handle("save-server", (_e, raw) => {
  const server = normalizeServer(raw);
  const cfg = loadConfig();
  saveConfig({ server, fingerprint: cfg.server === server ? cfg.fingerprint : undefined, fingerprints: cfg.fingerprints, local: false });
  openWebphone();
  return server;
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
    app.setAppUserModelId("br.com.updown.webphone");
    // microfone, câmera e notificações só para o servidor configurado
    session.defaultSession.setPermissionRequestHandler((wc, permission, cb) => {
      const server = loadConfig().server;
      const fromServer = (server && wc.getURL().startsWith(server));
      cb(fromServer && ["media", "notifications", "audioCapture", "videoCapture", "clipboard-sanitized-write"].includes(permission));
    });
    // a impressão digital confirmada do servidor vale também para baixar a atualização (fora da janela)
    session.defaultSession.setCertificateVerifyProc((req, cb) => {
      const { server, fingerprint } = loadConfig();
      const ok = server && fingerprint && req.hostname === new URL(server).hostname && req.certificate.fingerprint === fingerprint;
      cb(ok ? 0 : -3); // -3: segue a verificação normal (e o aviso de certificado da janela)
    });
    createWindow();
    createTray();
    setTimeout(checkUpdate, 60 * 1000);
    setInterval(checkUpdate, 4 * 60 * 60 * 1000);
    if (process.argv.includes("--hidden")) win.hide();
  });
  app.on("before-quit", () => { quitting = true; });
}
