"use strict";
// Utilidades de las herramientas de almacén y oficina (traídas de app.js y pr.js de la app antigua). La sesión es la de
// la app general: el token se pide a la propia web (/api/sesion/token), como en DECA; ya no hay códigos de acceso.

const $ = (id) => document.getElementById(id);
const state = { onConfirm: null, pdfUrl: null, pdfBlob: null, pdfLoading: null, pdfName: null };
const CHECK_SVG = '<svg viewBox="0 0 48 48" aria-hidden="true"><path d="M11 25 l9 9 l18 -19" fill="none" stroke="currentColor" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/></svg>';

function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) if (c != null) el.append(c.nodeType ? c : document.createTextNode(c));
  return el;
}
const group = (s) => s.replace(/\B(?=(\d{3})+(?!\d))/g, ".");
function fmtNum(n) {
  const [int, dec] = String(Math.round(n * 100) / 100).split(".");
  return group(int) + (dec ? "," + dec : "");
}
function parseNum(text) {
  const t = String(text).trim().replace(/\s/g, "").replace(/\./g, "").replace(",", ".");
  return t === "" || !/^\d*\.?\d+$/.test(t) ? NaN : Number(t);
}

function showError(msg) {
  const e = $("err");
  e.textContent = msg;
  e.hidden = false;
  window.scrollTo({ top: 0 });
}
function clearError() { $("err").hidden = true; }
function busy(msg) { $("busy-msg").textContent = msg || "Un momento…"; $("busy").hidden = !msg; }

// ---------- sesión y llamadas a la API ----------
let sesion = null;   // { token, exp }
function irALogin() { location.href = "/login?next=" + encodeURIComponent(location.pathname); }
async function getToken(forzar = false) {
  if (!forzar && sesion && sesion.exp - 60 > Date.now() / 1000) return sesion.token;
  let res;
  try { res = await fetch("/api/sesion/token", { cache: "no-store", credentials: "same-origin" }); }
  catch { throw new Error("No hay conexión. Inténtalo de nuevo."); }
  if (res.status === 401) { irALogin(); throw new Error("Tienes que iniciar sesión."); }
  if (!res.ok) throw new Error("No se ha podido comprobar tu sesión. Inténtalo de nuevo.");
  sesion = await res.json();
  return sesion.token;
}

async function api(path, options = {}, reintento = false) {
  const cab = { Authorization: "Bearer " + await getToken(reintento) };
  let res;
  try { res = await fetch(path, { ...options, headers: { ...(options.headers || {}), ...cab } }); }
  catch { throw new Error("No hay conexión. Inténtalo de nuevo."); }
  if (res.status === 401 && !reintento) return api(path, options, true);   // token caducado: se pide otro una vez
  let body = null;
  try { body = await res.json(); } catch { /* sin cuerpo */ }
  if (!res.ok) {
    if (res.status === 401) irALogin();
    const e = new Error((body && body.error) || "Algo ha fallado. Inténtalo de nuevo.");
    e.code = body && body.codigo;
    throw e;
  }
  return body;
}
const post = (path, data) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });

// ---------- navegación ----------
// Cada pantalla es una entrada del historial: el botón Atrás del móvil vuelve a la pantalla anterior.
// Cada herramienta tiene su dirección (las tarjetas de Herramientas); sin ella se abre el menú de todas.
const ENTRADAS = { "/automatizaciones/stock-burriana": "btn-stock", "/automatizaciones/oficina-sevilla": "btn-pr-oficina",
  "/automatizaciones/almacen-sevilla": "btn-pr-almacen", "/automatizaciones/carga-pr": "btn-pr" };
const INICIO = "menu";
let currentScreen = INICIO;
function show(name) {
  clearError();
  currentScreen = name;
  for (const s of document.querySelectorAll(".screen")) s.hidden = s.id !== "s-" + name;
  window.scrollTo({ top: 0 });
}
function go(name) {
  if (name === currentScreen) return show(name);
  if (name === INICIO) { state.onConfirm = null; history.replaceState({ s: INICIO }, ""); return show(INICIO); }
  history.pushState({ s: name }, "");
  show(name);
}
window.addEventListener("popstate", (e) => {
  if (!$("confirm").hidden) $("confirm").hidden = true;
  show((e.state && e.state.s) || INICIO);
});
history.replaceState({ s: INICIO }, "");
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-go]");
  if (b) go(b.dataset.go);
});
$("btn-no").addEventListener("click", () => { $("confirm").hidden = true; $("confirm-q").textContent = "¿Seguro?"; state.onConfirm = null; });
$("btn-yes").addEventListener("click", () => { $("confirm-q").textContent = "¿Seguro?"; if (state.onConfirm) state.onConfirm(); });
// En el ordenador, «Esc» responde «No» en los avisos (nunca guarda nada).
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("confirm").hidden) $("btn-no").click(); });

$("btn-stock").addEventListener("click", () => go("stock"));
window.addEventListener("DOMContentLoaded", () => {
  const boton = ENTRADAS[location.pathname.replace(/\/$/, "")];
  if (boton) $(boton).click(); else show(INICIO);
});

// ---------- PDF de la orden de transporte (carga de PR) ----------
function loadPdf() {
  if (!state.pdfLoading) {
    const url = state.pdfUrl;
    state.pdfLoading = getToken()
      .then((tk) => fetch(url, { headers: { Authorization: "Bearer " + tk } }))
      .catch(() => { throw new Error("No hay conexión. Inténtalo de nuevo."); })
      .then((res) => { if (!res.ok) throw new Error("No se ha podido descargar el PDF. Inténtalo de nuevo."); return res.blob(); })
      .then((b) => { if (state.pdfUrl === url) state.pdfBlob = b; return b; })
      .catch((e) => { if (state.pdfUrl === url) state.pdfLoading = null; throw e; });
  }
  return state.pdfLoading;
}
const pdfName = () => state.pdfName || "orden.pdf";
function pdfAction(fn) {
  clearError();
  const run = (b) => {   // se llama sin esperas intermedias: abrir y compartir ocurren dentro del toque
    try { const r = fn(b); if (r && r.catch) r.catch((e) => showError(e.message)); } catch (e) { showError(e.message); }
  };
  if (state.pdfBlob) { run(state.pdfBlob); return; }
  busy("Preparando el PDF…");
  loadPdf().finally(() => busy(null)).then(run, (e) => showError(e.message));
}
function pdfObjectUrl(b) {
  const u = URL.createObjectURL(b);
  setTimeout(() => URL.revokeObjectURL(u), 60000);
  return u;
}
const abrirPdf = () => pdfAction((b) => {
  const w = window.open(pdfObjectUrl(b), "_blank");
  if (!w) showError("El navegador ha bloqueado la ventana. Usa «Descargar PDF».");
});
const descargarPdf = () => pdfAction((b) => {
  const a = h("a", { href: pdfObjectUrl(b), download: pdfName() });
  document.body.append(a); a.click(); a.remove();
});
const compartirPdf = () => pdfAction(async (b) => {
  const file = new File([b], pdfName(), { type: "application/pdf" });
  if (!navigator.canShare || !navigator.canShare({ files: [file] })) throw new Error("Este móvil no permite compartir el PDF. Usa «Descargar PDF».");
  try { await navigator.share({ files: [file], title: "Orden de transporte" }); } catch (e) { if (e.name !== "AbortError") throw new Error("No se ha podido compartir. Inténtalo de nuevo."); }
});

// Las fotos (leerArchivo, reducir), fechaEs y descargarXlsx están en pr.js, como en la app antigua.
