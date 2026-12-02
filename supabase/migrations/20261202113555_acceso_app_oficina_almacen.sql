-- Puente a la app antigua de oficina y almacén mientras se migra (Félix, 02-12-2026: «dale con todo»).
-- Da el permiso de la tarjeta «Oficina y almacén» de Automatizaciones (src/lib/automatizaciones.ts).
update public.perfiles set permisos = array_append(permisos, 'automatizaciones.oficina_almacen')
where nombre in ('Operario', 'Almacén', 'Oficina', 'Tráfico', 'Administración')
  and not ('automatizaciones.oficina_almacen' = any (permisos));
