import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import ts from 'typescript';
import * as jsx from 'react/jsx-runtime';
import { renderToStaticMarkup } from 'react-dom/server';

function cargar(ruta, deps) {
  const { outputText } = ts.transpileModule(readFileSync(new URL('../../' + ruta, import.meta.url), 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
  });
  const m = { exports: {} };
  new Function('require', 'module', 'exports', outputText)(n => {
    if (!(n in deps)) throw Error('Dependencia sin simular: ' + n);
    return deps[n];
  }, m, m.exports);
  return m.exports;
}
function consulta(resultado) {
  const q = new Proxy({}, { get: (_, k) => k === 'then'
    ? (ok, mal) => Promise.resolve(resultado).then(ok, mal) : () => q });
  return q;
}
const fallo = { data: null, count: null, error: { message: 'Error simulado' } };
async function pendientes(permisos, resultado) {
  return cargar('src/lib/pendientes.ts', {
    react: { cache: f => f }, '@/lib/jornadas-servidor': {}, '@/lib/documentos': {}, '@/lib/jornada': {},
    '@/lib/ropa': { temporadaActual: () => 2026 }, '@/lib/seguridad': {},
    '@/lib/usuario': { usuarioActual: async () => ({ uid: 'persona-ficticia', perfil: { activo: true },
      puede: p => permisos.includes(p), esDeSuPuesto: () => false,
      supabase: { from: () => consulta(resultado) } }) },
  }).misPendientes();
}
async function pantalla(resultado) {
  const Pagina = cargar('src/app/pendientes/page.tsx', {
    'react/jsx-runtime': jsx, 'next/link': { default: ({ children }) => jsx.jsx('a', { children }) },
    'next/navigation': { redirect: () => { throw Error('No debe redirigir'); } },
    '../Cabecera': { default: () => null }, '../Icono': { default: () => null },
    '@/lib/jornada': {}, '@/lib/pendientes': { misPendientes: async () => resultado },
    '@/lib/usuario': { usuarioActual: async () => ({ perfil: { activo: true, nombre: 'Prueba' } }) },
  }).default;
  return renderToStaticMarkup(await Pagina());
}
test('consulta fallida: conserva la tarea y no presenta al usuario como al día', async () => {
  const r = await pendientes(['ausencias.aprobar'], fallo);
  assert.equal(r.incompleto, true);
  assert.equal(r.tareas[0].cantidad, null);
  const html = await pantalla(r);
  assert.match(html, /No se ha podido consultar/);
  assert.doesNotMatch(html, /No tienes nada pendiente/);
});
test('cero confirmado: muestra que no hay pendientes sin alarma de error', async () => {
  const r = await pendientes(['ausencias.aprobar'], { data: [], count: 0, error: null });
  assert.equal(r.incompleto, false);
  assert.match(await pantalla(r), /No tienes nada pendiente/);
});
test('fallo de novedades no se presenta como Nada nuevo esta semana', async () => {
  const r = await pendientes(['ausencias.pedir'], fallo);
  assert.equal(r.errorNovedades, true);
  const html = await pantalla(r);
  assert.match(html, /No se han podido consultar todas las novedades/);
  assert.doesNotMatch(html, /Nada nuevo esta semana/);
});
test('ropa por entregar: un contador desconocido no desaparece', async () => {
  const r = await pendientes(['ropa.gestionar'], fallo);
  assert.ok(r.tareas.some(t => t.id === 'ropa-entregar' && t.cantidad === null));
});
function admin({ lectura, retirada }) {
  const operaciones = [], mensajes = [];
  const f = cargar('src/app/admin/acciones.ts', {
    'next/cache': { revalidatePath() {} }, '@/lib/volver': { volverA: (...x) => mensajes.push(x) },
    '@/lib/supabase/admin': {}, '@/lib/permisos': {}, '@/lib/seguridad': {}, '@/lib/pin': {},
    '@/lib/usuario': { usuarioActual: async () => ({ perfil: { activo: true }, puede: () => true,
      supabase: { from: () => ({ select: () => consulta(lectura),
        insert: () => { operaciones.push('insertar'); return consulta({ error: null }); },
        delete: () => { operaciones.push('retirar'); return consulta(retirada); } }) } }) },
  });
  const form = new FormData(); form.set('id', 'persona-ficticia'); form.set('perfil', '2'); form.set('centro', '2');
  return { ejecutar: () => f.cambiarPuesto(form), operaciones, mensajes };
}
const lectura = { data: [{ id: 1, perfil_id: 1, centro_id: 1, perfiles: { pantalla: 'campo' } }], error: null };
test('no cambia perfiles cuando falla la lectura previa', async () => {
  const a = admin({ lectura: fallo }); await a.ejecutar();
  assert.deepEqual(a.operaciones, []); assert.equal(a.mensajes[0][2], 'error');
});
for (const retirada of [fallo, { data: [], error: null }]) {
  test('retirada fallida o sin filas: avisa de permisos anteriores sin anunciar éxito', async () => {
    const a = admin({ lectura, retirada }); await a.ejecutar();
    assert.equal(a.mensajes[0][2], 'error');
    assert.match(a.mensajes[0][1], /Puede conservar sus permisos/);
  });
}
test('puesto cambiado solo después de confirmar la retirada', async () => {
  const a = admin({ lectura, retirada: { data: [{ id: 1 }], error: null } }); await a.ejecutar();
  assert.deepEqual(a.operaciones, ['insertar', 'retirar']);
  assert.match(a.mensajes[0][1], /Puesto cambiado/);
});
test('equipo creado con alta de miembro fallida: advierte y evita pedir que se duplique', async () => {
  let mensaje;
  const acciones = cargar('src/app/equipos/acciones.ts', {
    'next/cache': { revalidatePath() {} }, '@/lib/volver': { volverA: (...x) => { mensaje = x; } },
    '@/lib/usuario': { conPermiso: async () => ({ uid: 'creador-ficticio', supabase: {
      from: tabla => consulta(tabla === 'equipos_trabajo' ? { data: { id: 1 }, error: null } : fallo),
    } }) },
  });
  const f = new FormData(); f.set('nombre', 'Equipo ficticio'); await acciones.crearEquipo(f);
  assert.equal(mensaje[2], 'error'); assert.match(mensaje[1], /no hace falta crearlo otra vez/);
});
