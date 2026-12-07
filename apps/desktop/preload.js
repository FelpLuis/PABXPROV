// Ponte mínima entre a página do webphone e o Windows (notificação de chamada / configuração do servidor)
const { contextBridge, ipcRenderer } = require("electron");
contextBridge.exposeInMainWorld("PabxNative", {
  incoming: (who) => ipcRenderer.send("incoming", String(who || "")),
  ended: () => ipcRenderer.send("ended"),
  glass: process.argv.includes("--pabx-glass"), // janela com vidro do Windows 11
});
contextBridge.exposeInMainWorld("PabxSetup", {
  save: (server) => ipcRenderer.invoke("save-server", server),
  current: () => ipcRenderer.invoke("current-server"),
  useLocal: () => ipcRenderer.invoke("use-local"),
});
