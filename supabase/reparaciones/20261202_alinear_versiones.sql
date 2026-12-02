-- Reparación del historial de migraciones (fase 0 de la auditoría, 2-12-2026).
-- Las 30 primeras migraciones se aplicaron con el conector de Supabase, que les puso la hora del momento como versión,
-- y en el repo tienen otra. Esto solo cambia la versión anotada en supabase_migrations.schema_migrations para que
-- coincida con el nombre del archivo; no toca ninguna tabla de la app. Se ejecuta una vez, en el editor SQL.
-- Comprobación: debe actualizar 30 filas. Si actualiza menos, algún nombre no coincide: revisarlo antes de seguir.
update supabase_migrations.schema_migrations m
set version = r.version
from (values
  ('20261102000000', 'base'),
  ('20261102000100', 'ajustes_seguridad'),
  ('20261102000200', 'fichaje_ausencias_choferes'),
  ('20261102000300', 'endurecer_fichaje_ausencias'),
  ('20261102000400', 'perfiles_y_permisos'),
  ('20261102000500', 'sincronizacion_odoo'),
  ('20261102000600', 'endurecer_permisos_y_envio'),
  ('20261103000000', 'seguridad'),
  ('20261103000100', 'calendario_outlook'),
  ('20261103000200', 'ropa_y_centros'),
  ('20261103000300', 'arreglar_proteccion_superadmin'),
  ('20261103000400', 'quien_me_aprueba'),
  ('20261103000500', 'pendientes_y_caducidades'),
  ('20261104000000', 'cuadro_de_mando'),
  ('20261105000000', 'perfiles_base_zonas_analitica'),
  ('20261105000100', 'ropa_por_temporada'),
  ('20261105000200', 'cuadro_de_mando_v2'),
  ('20261105000300', 'dotaciones_al_dia'),
  ('20261105000400', 'perfiles_piloto'),
  ('20261106000000', 'frenos_fichajes_ausencias'),
  ('20261110000000', 'jornadas_pendientes'),
  ('20261116000000', 'grupos_de_trabajo'),
  ('20261117000000', 'ediciones_empleados'),
  ('20261117100000', 'equipos'),
  ('20261117110000', 'vinculo_odoo_telefono'),
  ('20261117120000', 'viajes'),
  ('20261117130000', 'calendario'),
  ('20261125120000', 'perfiles_por_organigrama'),
  ('20261125130000', 'piloto_ocultar_funciones_nuevas'),
  ('20261125140000', 'perfiles_base_organigrama')
) as r(version, name)
where m.name = r.name and m.version <> r.version;
