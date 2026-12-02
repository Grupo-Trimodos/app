-- Quién ve el dinero de Odoo (decisión de Félix, 02-12-2026):
-- · Oficina, Tráfico, Administración y Prevención y Calidad dejan de ver el cuadro de mando de dirección
--   (direccion.ver), que incluye los totales comerciales de Odoo: pedidos, pendiente de facturar y oportunidades.
--   Su pantalla de inicio (oficina) no cambia.
-- · Dirección pasa a ver las finanzas de Odoo (direccion.finanzas): facturación, cobros y pagos, ingresos y gastos.
-- Se puede deshacer desde Administración → Perfiles.

update public.perfiles set permisos = array_remove(permisos, 'direccion.ver')
where nombre in ('Oficina', 'Tráfico', 'Administración', 'Prevención y Calidad');

update public.perfiles set permisos = array_append(permisos, 'direccion.finanzas')
where nombre = 'Dirección' and not ('direccion.finanzas' = any (permisos));
