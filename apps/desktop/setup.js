const err = new URLSearchParams(location.search).get("erro");
if (err) document.getElementById("err").textContent = "Não foi possível conectar: " + err;
window.PabxSetup.current().then((s) => { if (s) document.getElementById("server").value = s; });
document.getElementById("local").onclick = () => window.PabxSetup.useLocal();
document.getElementById("f").onsubmit = async (e) => {
  e.preventDefault();
  try { await window.PabxSetup.save(document.getElementById("server").value); }
  catch (x) { document.getElementById("err").textContent = "Endereço inválido"; }
};
document.getElementById("min").onclick = () => window.PabxNative.minimize();
document.getElementById("close").onclick = () => window.PabxNative.close();
