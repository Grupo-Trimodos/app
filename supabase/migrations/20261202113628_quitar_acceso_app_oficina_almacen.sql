-- Félix (02-12-2026): sin puente a la app antigua; las automatizaciones se migran directamente a esta app.
-- Deshace 20261202113555_acceso_app_oficina_almacen.sql.
update public.perfiles set permisos = array_remove(permisos, 'automatizaciones.oficina_almacen')
where 'automatizaciones.oficina_almacen' = any (permisos);
