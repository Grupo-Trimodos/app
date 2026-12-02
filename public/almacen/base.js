"use strict";
// Utilidades de las herramientas de almacén y oficina (traídas de app.js y pr.js de la app antigua). La sesión es la de
// la app general: el token se pide a la propia web (/api/sesion/token), como en DECA; ya no hay códigos de acceso.

const $ = (id) => document.getElementById(id);
const state = { onConfirm: null };
const MAX_LADO = 1600;   // la foto se reduce en el móvil: se lee bien, sube en un momento y cuesta menos leerla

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
const fechaEs = (f) => (f || "").split("-").reverse().join("-");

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
const INICIO = document.body.dataset.inicio || "stock";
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

// ---------- archivos ----------
function leerArchivo(file) {
  return new Promise((ok, mal) => {
    const r = new FileReader();
    r.onload = () => ok(String(r.result).split(",")[1]);
    r.onerror = () => mal(new Error("No se ha podido leer el archivo."));
    r.readAsDataURL(file);
  });
}
async function reducir(file) {
  if (file.type === "application/pdf") return { archivo_b64: await leerArchivo(file), tipo: "application/pdf" };
  try {
    const bmp = await createImageBitmap(file, { imageOrientation: "from-image" });
    const k = Math.min(1, MAX_LADO / Math.max(bmp.width, bmp.height));
    const c = document.createElement("canvas");
    c.width = Math.round(bmp.width * k); c.height = Math.round(bmp.height * k);
    c.getContext("2d").drawImage(bmp, 0, 0, c.width, c.height);
    const blob = await new Promise((ok) => c.toBlob(ok, "image/jpeg", 0.8));
    return { archivo_b64: await leerArchivo(blob), tipo: "image/jpeg" };
  } catch {   // formato que el navegador no sabe redibujar: se manda tal cual
    if (file.size > 4_000_000) throw new Error("La foto es demasiado grande. Hazla de nuevo con la cámara.");
    return { archivo_b64: await leerArchivo(file), tipo: file.type || "image/jpeg" };
  }
}
const descargarXlsx = (a) => {
  const bytes = Uint8Array.from(atob(a.b64), (ch) => ch.charCodeAt(0));
  const url = URL.createObjectURL(new Blob([bytes], { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" }));
  const link = h("a", { href: url, download: a.nombre });
  document.body.append(link); link.click(); link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
};
