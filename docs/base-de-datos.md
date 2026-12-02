# Base de datos (Supabase): lo que no se usa

Revisión del 6-11-2026. No se borra nada: una columna fuera exige una migración nueva y el permiso de Félix
(`AGENTS.md`). Antes de volver a usar una de estas, mira si el dato ya está en Odoo (base 3).

## Columnas que nadie escribe ni lee

| Columna | Por qué está así |
|---|---|
| `usuarios.movildata_driver_id`, `usuarios.tarjeta_tacografo` | De cuando se pensó guardar el conductor de Movildata. Movildata se consulta en directo y la tarjeta está en Odoo. |
| `vehiculos.id_movildata` | Igual: la flota se lee en directo. |
| `documentos.nota` | El formulario de documentación nunca la pidió. |
| `incidencias.equipo_id` | El formulario de incidencias no tiene el campo «equipo»: siempre vacía. |
| `vehiculos.odoo_id` | Solo la usaba la copia de la flota de Odoo, que está en pausa (`docs/odoo.md`). |

## Columnas que se escriben y solo sirven de registro

Quién y cuándo, para saber qué pasó, aunque ninguna pantalla los enseñe: `documentos.actualizado` y `actualizado_por`,
`equipo_revisiones.creado_por`, `inspecciones.realizada_por`, `incidencias.cerrada_por`, `solicitudes_ropa.resuelto_por` y
`entregado_por`, `ropa_dotaciones.entregado_por` y `tallas` (tallas con las que se entregó), `fichajes.creado_por` (quién
corrigió), `chofer_zona.asignado_por` y `asignado_en`, `tallas_ropa.actualizado`, `microsoft_tokens.actualizado`,
`odoo_sincronizacion.fin`, `outlook_eventos.usuario_id` y `asignaciones.origen`.

## Otras cosas

- **`centros.activo`:** no se puede cambiar desde la app; el cuadro de mando y la API de finanzas solo cuentan los
  activos, y el resto de pantallas los enseña todos. Si un día se desactiva un centro a mano, revisa esas listas.
- **`public.resumen_direccion()`** calcula algunas cifras que el cuadro de mando no enseña (en pausa, trabajando por
  centro, chóferes por centro, ropa por entregar). No molestan; se quitarían en una migración nueva si estorban.
- **Variables de la API Python** `SUPABASE_URL` y `SUPABASE_ANON_KEY`: si existen, la API las usa en lugar de las
  `NEXT_PUBLIC_SUPABASE_*` de la web (las pruebas las usan). En producción no deben ponerse, para que web y API usen
  el mismo Supabase.

## Auditoría del 2-12-2026 (fase 0: higiene)

Diagnóstico completo y plan por fases en el documento «Auditoría del backend y modelo de datos». La fase 0 no cambia
cómo funciona nada:

- **`20261202120000_higiene_base_datos.sql`:** política explícita de «solo el servidor» en `microsoft_tokens` y
  `outlook_eventos` (ya no tenían permisos para nadie con sesión), 5 índices de claves foráneas y una nota en las 16
  funciones con permisos elevados que se llaman con sesión. Se revisaron una a una: todas comprueban por dentro quién
  llama y la web las usa con la sesión de la persona, así que no se les quita el acceso. El aviso de Supabase sobre
  ellas seguirá saliendo; es esperado.
- **`20261125150000_color_logo.sql`** se aplica a la vez (estaba en el repo y no en la base).
- **Historial de migraciones:** las 30 primeras se aplicaron con el conector de Supabase, que anotó como versión la hora
  del momento y no la del archivo. `supabase/reparaciones/20261202_alinear_versiones.sql` lo corrige una vez.
- **Desde ahora, al aplicar una migración** con el conector de Supabase, usar como nombre la parte del archivo sin la
  fecha y, si la versión anotada no coincide con la del archivo, renombrar el archivo con la versión anotada (no se
  cambia su contenido). Así el repo y la base dicen lo mismo.
- **A mano en Supabase** (no se hace con SQL): Authentication → Attack Protection → activar la protección de contraseñas
  filtradas.
