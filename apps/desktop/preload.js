// Ponte mínima entre a página do webphone e o Windows (notificação de chamada / configuração do servidor)
const { contextBridge, ipcRenderer } = require("electron");
contextBridge.exposeInMainWorld("PabxNative", {
  incoming: (who) => ipcRenderer.send("incoming", String(who || "")),
  ended: () => ipcRenderer.send("ended"),
  frameless: true, // janela sem moldura: a página desenha minimizar/fechar
  minimize: () => ipcRenderer.send("win", "min"),
  close: () => ipcRenderer.send("win", "close"),
  resize: (mode) => ipcRenderer.send("win", mode), // "video" | "compact" | "xfer"
  sideBySide: true, // a janela alarga para a lista de transferência (app 1.6.4+)
  door: (url, body, auth) => ipcRenderer.invoke("door", url, body, auth), // PUT na rede local; devolve {status, challenge} ou {error}
  autostart: (on) => ipcRenderer.invoke("autostart", on), // sem argumento só consulta; devolve true/false
});
contextBridge.exposeInMainWorld("PabxSetup", {
  save: (server) => ipcRenderer.invoke("save-server", server),
  current: () => ipcRenderer.invoke("current-server"),
});
