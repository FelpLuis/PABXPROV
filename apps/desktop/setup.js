const err = new URLSearchParams(location.search).get("erro");
window.PabxSetup.current().then((s) => {
  if (s) document.getElementById("server").value = s;
  if (!err || !s) return;
  // ao ligar o PC a rede costuma subir depois do app: tenta de novo sozinho até conectar (digitar cancela)
  let n = 15;
  const tick = () => {
    document.getElementById("err").textContent = `Não foi possível conectar: ${err}. Tentando de novo em ${n}s…`;
    if (n-- <= 0) { clearInterval(t); window.PabxSetup.save(s).catch(() => {}); }
  };
  const t = setInterval(tick, 1000); tick();
  document.getElementById("server").addEventListener("input", () => {
    clearInterval(t); document.getElementById("err").textContent = "Não foi possível conectar: " + err;
  }, { once: true });
});
document.getElementById("f").onsubmit = async (e) => {
  e.preventDefault();
  try { await window.PabxSetup.save(document.getElementById("server").value); }
  catch (x) { document.getElementById("err").textContent = "Endereço inválido"; }
};
document.getElementById("min").onclick = () => window.PabxNative.minimize();
document.getElementById("close").onclick = () => window.PabxNative.close();
