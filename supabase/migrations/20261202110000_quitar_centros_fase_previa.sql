-- Quitar los centros de la fase previa (pedido por Félix el 02-12-2026: «elimina los centros, eso es de una fase
-- previa de la app»). Los centros saldrán de las ubicaciones de trabajo de Odoo (docs/acceso-y-perfiles.md).
--
-- Para no quitarle a nadie sus perfiles (usuario_perfil.centro_id borra en cascada), antes se deja su centro en blanco:
-- las asignaciones siguen igual, sin alcance por centro. Responsable mantiene su alcance por organigrama.
-- Se pierde la analítica de dos centros (centro_analitica, borra en cascada).
--
-- Copia de lo que había, por si hay que recuperarlo:
--   centros (todos tipo centro, origen manual, sin responsable ni ubicación de Odoo):
--     1 Oficina Grao de Castellón · 2 Oficina Castellón de la Plana · 3 Oficina Burriana · 4 Oficina Sevilla
--     5 Montaje Castellón · 6 Montaje Burriana · 7 Montaje Sevilla
--   centro_analitica: (1, cuenta, odoo 104 «Sevilla», centro 4) · (2, cuenta, odoo 101 «Grao de Castellón», centro 1)
--   usuario_perfil.centro_id: 13→5, 17→1, 18→6, 19→6, 20→3, 21→3, 24→3

update public.usuario_perfil set centro_id = null where centro_id is not null;
update public.vehiculos set centro_id = null where centro_id is not null;
update public.equipos set centro_id = null where centro_id is not null;
update public.inspecciones set centro_id = null where centro_id is not null;
delete from public.centros;
