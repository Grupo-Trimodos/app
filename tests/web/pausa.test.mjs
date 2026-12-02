// Áreas en pausa en esta fase (decisión de Félix, 02-12-2026): no cuentan para nadie, tampoco para el superadministrador.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

// Igual que src/lib/permisos.ts (EN_PAUSA), leído del catálogo.
const AREAS = JSON.parse(readFileSync(new URL("../../src/lib/permisos.json", import.meta.url), "utf8")).areas;
const EN_PAUSA = new Set(AREAS.filter((a) => a.en_pausa).flatMap((a) => a.permisos.map((p) => p.id)));

const PAUSADAS = ["transporte", "flota", "viajes", "equipos", "calendario", "incidencias", "seguridad", "ropa"];

test("las áreas fuera del piloto están en pausa y las del piloto no", () => {
  assert.deepEqual(AREAS.filter((a) => a.en_pausa).map((a) => a.id).sort(), [...PAUSADAS].sort());
  for (const p of ["fichaje.fichar", "ausencias.pedir", "ausencias.aprobar", "admin.usuarios", "automatizaciones.stock_burriana", "deca.usar"])
    assert.ok(!EN_PAUSA.has(p), p);
  for (const p of ["flota.ver", "transporte.ver", "seguridad.gestionar", "ropa.pedir", "calendario.publicar"])
    assert.ok(EN_PAUSA.has(p), p);
});
