-- Fase 0 de la auditoría del backend (2-12-2026, aprobada por Félix): higiene sin cambios de funcionamiento.
-- · No cambia datos, ni permisos de nadie, ni lo que hace ninguna pantalla.
-- · Detalle y motivos: docs/base-de-datos.md, «Auditoría del 2-12-2026».

-- 1. Tablas solo de servidor. Ya no tenían permisos para anon ni authenticated (solo service_role); se deja escrito con
--    una política que no deja pasar a nadie, para que se entienda al leerla y el aviso de Supabase no lo confunda con un
--    olvido.
create policy "microsoft_tokens: solo el servidor" on public.microsoft_tokens
  as restrictive for all to anon, authenticated using (false) with check (false);
create policy "outlook_eventos: solo el servidor" on public.outlook_eventos
  as restrictive for all to anon, authenticated using (false) with check (false);

comment on table public.microsoft_tokens is
  'Tokens de Microsoft cifrados. Solo la clave de servidor (src/lib/supabase/admin.ts); nadie con sesión la lee.';
comment on table public.outlook_eventos is
  'Ausencia de la app ↔ evento de Outlook. Solo la clave de servidor; nadie con sesión la lee.';

-- 2. Índices de claves foráneas que no tenían (aviso de rendimiento de Supabase). Borrar o cambiar la persona o el
--    perfil enlazado ya no recorre la tabla entera.
create index if not exists equipos_trabajo_miembros_anadido_por_idx on public.equipos_trabajo_miembros (anadido_por);
create index if not exists odoo_ediciones_empleados_autor_idx on public.odoo_ediciones_empleados (autor);
create index if not exists organigrama_ajustes_autor_idx on public.organigrama_ajustes (autor);
create index if not exists puestos_perfil_perfil_idx on public.puestos_perfil (perfil_id);
create index if not exists usuario_fichas_extra_autor_idx on public.usuario_fichas_extra (autor);

-- 3. Funciones con permisos elevados que se llaman con sesión. Revisadas una a una el 2-12-2026: todas comprueban por
--    dentro quién llama (permiso, su propia fila o su alcance) y la web las usa con la sesión de la persona, así que
--    quitarles el acceso rompería la app. Se deja constancia en cada una.
do $$
declare
  f text;
begin
  foreach f in array array[
    'aplicar_perfiles_organigrama()', 'buscar_personas_equipo(text)', 'confirmar_dotacion(bigint)',
    'entregar_dotacion(bigint, boolean)', 'fechas_senaladas_entre(timestamptz, timestamptz, boolean)',
    'fichas_odoo_enlazadas()', 'guardar_mi_telefono(text)', 'mi_gente_odoo()', 'mi_telefono()',
    'miembros_equipo(bigint)', 'personas_para_vincular()', 'preparar_dotaciones()', 'quien_me_aprueba(text)',
    'resumen_direccion()', 'viajes_conductores_a_mi_cargo()', 'vista_previa_organigrama()'
  ] loop
    execute format('comment on function public.%s is %L', f,
      'Security definer revisada (auditoría 2-12-2026): comprueba por dentro quién llama. Si se cambia, mantener esa comprobación.');
  end loop;
end;
$$;
