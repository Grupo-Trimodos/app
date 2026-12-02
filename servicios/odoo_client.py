"""Cliente Odoo: lee cualquier modelo (solo métodos de lectura) y escribe SOLO lo de la lista cerrada ESCRITURAS.

Escritura: 4 campos de tms.package y nota en project.task (DECA), abrir y cerrar asistencias y crear ausencias (RRHH).
Impresión SOLO del informe tms_reporting.tms_transportation_order. Borrar, nunca.
"""
import json
import logging
import os
import re
from datetime import date, timedelta

import httpx

from .config import Settings
from .errors import AppError, OdooRechazo

log = logging.getLogger("conductores")

ORDER_MODEL = "sale.order"
TASK_MODEL = "project.task"
PACKAGE_MODEL = "tms.package"
GOODS_MODEL = "tms.goods"
ATTACHMENT_MODEL = "ir.attachment"
ATTENDANCE_MODEL = "hr.attendance"   # fichajes
LEAVE_MODEL = "hr.leave"             # ausencias
LEAVE_TYPE_MODEL = "hr.leave.type"   # tipos de ausencia (se eligen solos por su nombre)
EMPLOYEE_MODEL = "hr.employee"       # enlazar cada persona de la app con su ficha de empleado
FLEET_MODEL = "fleet.vehicle"        # flota: se importan los camiones
MODULE_MODEL = "ir.module.module"    # qué aplicaciones de Odoo están instaladas (decide a dónde va cada dato)
CRM_MODEL = "crm.lead"              # cuadro de mando: oportunidades (solo totales)
INVOICE_MODEL = "account.move"      # cuadro de mando: facturado y pendiente de cobro (solo totales)
ORDER_LINE_MODEL = "sale.order.line"                # cuadro de mando: importe de pedidos pendiente de facturar (solo totales)
MOVE_LINE_MODEL = "account.move.line"               # cuadro de mando: ingresos y gastos por centro (analítica, solo totales)
ANALYTIC_ACCOUNT_MODEL = "account.analytic.account"  # catálogo de cuentas analíticas (para asignarlas a cada centro)
ANALYTIC_TAG_MODEL = "account.analytic.tag"          # catálogo de etiquetas analíticas (v15; desaparecen en v16+)

TASK_FIELDS = ["name", "company_id", "stage_id", "is_transport_order", "tms_package_ids", "tms_transport_order_attachment_id"]
PACKAGE_FIELDS = [
    "name", "carrier_tracking_ref", "goods_id", "number_of_packages", "euro_pallet_qty", "shipping_weight",
    "shipping_origin_id", "shipping_destination_id", "pickup_date", "forecast_unload_date", "state", "write_date",
]
ATTACHMENT_FIELDS = ["res_model", "res_id", "access_token", "name"]
EDITABLE_FIELDS = frozenset({"goods_id", "number_of_packages", "euro_pallet_qty", "shipping_weight"})
CAMPOS_EMPLEADO_EDITABLES = frozenset({"name", "mobile_phone", "work_phone", "work_email", "work_location_id", "department_id", "job_id", "parent_id"})
REPORT_NAME = "tms_reporting.tms_transportation_order"

# ---- Qué se puede hacer en Odoo (AGENTS.md, base 4) ---------------------------------------------------------------
# LEER: cualquier modelo, pero solo con estos métodos. Leer no es enseñar: lo leído solo sale por rutas concretas de la
# API, cada una con su permiso; nunca hay una ruta que lea «el modelo que le pidan» (tests/test_odoo_escrituras.py).
METODOS_LECTURA = frozenset({"search_read", "read", "read_group", "search", "search_count", "name_search", "fields_get",
                             "check_access_rights"})

# ESCRIBIR: SOLO esta lista cerrada, cada entrada con lo que toca y la única función que la usa. Borrar (unlink), nunca.
# Ampliarla exige permiso expreso de Félix (procedimiento en docs/odoo.md); la prueba de escrituras falla si crece.
ESCRITURAS = {
    (EMPLOYEE_MODEL, "write"): "Autorizado Félix 17-11-2026: ocho campos de trabajo, vía editar_ficha_empleado y cola de sincronización",
    (PACKAGE_MODEL, "write"): "DECA: mercancía, bultos, euro palets y peso de un bulto (solo EDITABLE_FIELDS), vía write_package",
    (TASK_MODEL, "message_post"): "DECA: nota en la tarea de la orden de transporte, vía post_note",
    (ATTENDANCE_MODEL, "create"): "Fichaje: abrir la asistencia de un empleado (employee_id, check_in), vía abrir_asistencia",
    (ATTENDANCE_MODEL, "write"): "Fichaje: cerrar la asistencia abierta de ese empleado (solo check_out), vía cerrar_asistencia",
    (LEAVE_MODEL, "create"): "Ausencia aprobada en la app: crear su solicitud en Odoo (queda por validar allí), vía crear_ausencia",
    # Autorizado por Félix el 02-12-2026 (migración de la app antigua): Stock Burriana guarda su estado y sus fotos
    # como adjuntos «STOCK-…» de STINSA (res.company 1), igual que la app antigua, para que las dos vean lo mismo.
    (ATTACHMENT_MODEL, "create"): "Stock Burriana: nuevo adjunto STOCK-… de STINSA (estado o foto), vía adjunto_stock",
    (ATTACHMENT_MODEL, "write"): "Stock Burriana: cambiar el contenido de un adjunto STOCK-… de STINSA, vía adjunto_stock",
}

# Autorizado por Félix el 02-12-2026 (migración de la app antigua): PR de SAICA (Oficina y Almacén Sevilla y carga de PR
# de los chóferes). Solo por OdooClient.odoo_pr, en STINSA, con la misma lista que tenía la app antigua (PR_PERMITIDO).
ESCRITURAS.update({
    ("sale.order", "create"): "PR SAICA: crear el pedido del mes (PR o BOBINAS) en STINSA, vía odoo_pr",
    ("sale.order", "write"): "PR SAICA: añadir la línea del viaje al pedido del mes, vía odoo_pr",
    ("sale.order", "action_confirm"): "PR SAICA: confirmar el pedido del mes recién creado, vía odoo_pr",
    ("sale.order", "action_unlock"): "PR SAICA: desbloquear el pedido del mes para añadirle viajes, vía odoo_pr",
    ("sale.order.line", "write"): "PR SAICA: corregir la línea de un viaje (referencia, coste de compra), vía odoo_pr",
    ("project.task", "fill_checkpoints"): "PR SAICA: rellenar los puntos de carga y descarga de la orden, vía odoo_pr",
    (PACKAGE_MODEL, "create"): "PR SAICA: el bulto del viaje (balas, peso, mercancía, contenedor), vía odoo_pr",
    ("tms.equipment", "create"): "PR SAICA: dar de alta un contenedor que aún no existe, vía odoo_pr",
    ("ir.sequence", "next_by_code"): "PR SAICA: siguiente número de bulto (tms.package), vía odoo_pr",
})
PR_PERMITIDO = frozenset({
    ("sale.order", "search_read"), ("sale.order", "create"), ("sale.order", "write"), ("sale.order", "read"),
    ("sale.order", "action_confirm"), ("sale.order", "action_unlock"),
    ("sale.order.line", "search_read"), ("sale.order.line", "read"), ("sale.order.line", "write"),
    ("project.task", "search_read"), ("project.task", "fill_checkpoints"),
    (PACKAGE_MODEL, "search_read"), (PACKAGE_MODEL, "search_count"), (PACKAGE_MODEL, "create"), (PACKAGE_MODEL, "write"),
    ("tms.equipment", "search_read"), ("tms.equipment", "create"),
    ("fleet.vehicle", "search_read"), ("ir.sequence", "next_by_code"),
    (ATTACHMENT_MODEL, "search_read"), (ATTACHMENT_MODEL, "create"), (ATTACHMENT_MODEL, "write"),
})
PR_EMPRESA = 1                                                   # STINSA
PR_ADJUNTOS_EN = frozenset({"res.company", "project.task", "sale.order"})   # avisos y vagones, documentos, composición
PR_CAMPOS_ADJUNTO = frozenset({"name", "res_model", "res_id", "datas", "mimetype", "type"})

# Escrituras que SOLO pueden ir por su vía (stock = adjunto_stock, pr = odoo_pr): el resto del código no las puede usar.
VIA_OBLIGATORIA = {
    **{c: {"pr"} for c in ESCRITURAS if c[0] in ("sale.order", "sale.order.line", "tms.equipment", "ir.sequence")},
    ("project.task", "fill_checkpoints"): {"pr"}, (PACKAGE_MODEL, "create"): {"pr"},
    (ATTACHMENT_MODEL, "create"): {"stock", "pr"}, (ATTACHMENT_MODEL, "write"): {"stock", "pr"},
}

# Stock Burriana: los únicos adjuntos que la app puede crear o cambiar.
STOCK_PREFIJO, STOCK_RES_MODEL, STOCK_EMPRESA = "STOCK-", "res.company", 1
STOCK_CAMPOS_CREAR = frozenset({"name", "res_model", "res_id", "datas", "mimetype", "type"})
STOCK_CAMPOS_CAMBIAR = frozenset({"datas", "mimetype"})


def permitido(model: str, method: str) -> bool:
    """¿Se puede llamar a este método de Odoo? Lecturas, siempre; escrituras, solo las de la lista cerrada."""
    return method in METODOS_LECTURA or (model, method) in ESCRITURAS


# Permisos que se comprueban sin ejecutar nada: (modelo, operación, ¿debería tenerlo el usuario técnico?)
EXPECTED_PERMISSIONS = [
    (TASK_MODEL, "read", True), (TASK_MODEL, "write", True),       # write: necesario para publicar la nota (message_post)
    (TASK_MODEL, "unlink", False),
    (PACKAGE_MODEL, "read", True), (PACKAGE_MODEL, "write", True),
    (PACKAGE_MODEL, "create", False), (PACKAGE_MODEL, "unlink", False),
    (GOODS_MODEL, "read", True), (GOODS_MODEL, "write", False),
    (ATTACHMENT_MODEL, "read", True),
    (ORDER_MODEL, "read", True), (ORDER_MODEL, "write", False), (ORDER_MODEL, "unlink", False),
    (ATTENDANCE_MODEL, "read", True), (ATTENDANCE_MODEL, "create", True), (ATTENDANCE_MODEL, "write", True),
    (ATTENDANCE_MODEL, "unlink", False),
    (LEAVE_MODEL, "create", True), (LEAVE_MODEL, "unlink", False),
    (EMPLOYEE_MODEL, "read", True), (EMPLOYEE_MODEL, "write", True), (EMPLOYEE_MODEL, "unlink", False),
    (CRM_MODEL, "read", True), (INVOICE_MODEL, "read", True),   # cuadro de mando (solo lectura)
    (ORDER_LINE_MODEL, "read", True), (MOVE_LINE_MODEL, "read", True),                 # finanzas y centros (solo lectura)
    (ANALYTIC_ACCOUNT_MODEL, "read", True), (ANALYTIC_TAG_MODEL, "read", True),        # catálogo analítico (solo lectura)
]

# ---- cuadro de mando financiero: ayudas de dominio y lectura de grupos por fecha --------------------------------------
DIAS_DETALLE_VENCIMIENTO = 90   # los vencimientos de los últimos 90 días (y los futuros) llegan día a día; lo anterior, en total
_PEDIDO_CONFIRMADO = [["state", "in", ["sale", "done"]]]
_SIN_FACTURAR = _PEDIDO_CONFIRMADO + [["invoice_status", "=", "to invoice"]]
# tipo -> (modelo, dominio, campo de fecha, campo de importe, ¿la fecha es fecha y hora?)
_SERIES = {
    "facturacion": (INVOICE_MODEL, [["move_type", "in", ["out_invoice", "out_refund"]], ["state", "=", "posted"]],
                    "invoice_date", "amount_untaxed_signed", False),   # los abonos llegan en negativo: restan
    "ventas": (ORDER_MODEL, _PEDIDO_CONFIRMADO, "date_order", "amount_untaxed", True),
}
# Facturas publicadas sin cobrar/pagar del todo. amount_residual_signed es negativo en las de proveedor: se usa su valor absoluto.
_PENDIENTES = {
    "cobrar": [["move_type", "=", "out_invoice"], ["state", "=", "posted"], ["payment_state", "in", ["not_paid", "partial"]]],
    "pagar": [["move_type", "=", "in_invoice"], ["state", "=", "posted"], ["payment_state", "in", ["not_paid", "partial"]]],
}
# Para «principales»: la entidad comercial (la empresa) y no el contacto o la dirección de facturación concretos.
_PARTNER = "commercial_partner_id"


def _a_fecha(texto) -> date | None:
    """«AAAA-MM-DD» o «AAAA-MM-DD HH:MM:SS» → fecha. Si es una fecha y hora desplazada por la zona horaria (p. ej. el inicio
    de noviembre en Madrid llega como «2026-10-31 23:00:00» UTC), se redondea al día más cercano."""
    if not isinstance(texto, str) or len(texto) < 10:
        return None
    try:
        d = date.fromisoformat(texto[:10])
    except ValueError:
        return None
    if len(texto) >= 13 and texto[10] in " T" and texto[11:13].isdigit() and int(texto[11:13]) >= 12:
        d += timedelta(days=1)
    return d


def inicio_grupo(fila: dict, agrupar: str) -> date | None:
    """Primer día del grupo de un read_group por fecha («invoice_date:month», «date:day»…), SIN leer la etiqueta
    (viene traducida: «noviembre 2026»). v16+ trae «__range»; v15 solo «__domain», donde la primera condición «>=» sobre
    ese campo es la del grupo (Odoo pone primero el dominio del grupo). Además, los dominios de este cliente escriben
    «desde» como «> día anterior» (ver _desde), así que el único «>=» sobre el campo es siempre el del grupo."""
    campo = agrupar.split(":")[0]
    rango = fila.get("__range")
    if isinstance(rango, dict):
        r = rango.get(agrupar) or rango.get(campo)
        if isinstance(r, dict) and r.get("from"):
            return _a_fecha(r["from"])
    for hoja in fila.get("__domain") or []:
        if isinstance(hoja, (list, tuple)) and len(hoja) == 3 and hoja[0] == campo and hoja[1] == ">=":
            return _a_fecha(hoja[2])
    return None


def _desde(campo: str, d: date, fecha_hora: bool = False) -> list:
    """campo >= d, escrito como «> día anterior» (mismo resultado) para no confundirlo con el «>=» del grupo."""
    antes = d - timedelta(days=1)
    return [campo, ">", f"{antes.isoformat()} 23:59:59" if fecha_hora else antes.isoformat()]


def _hasta(campo: str, d: date, fecha_hora: bool = False) -> list:
    """campo < d (exclusivo). Las fechas y horas se comparan en UTC (el contexto no lleva zona horaria)."""
    return [campo, "<", f"{d.isoformat()} 00:00:00" if fecha_hora else d.isoformat()]


def _en_ventanas(campo: str, ventanas: list[tuple[date, date]], fecha_hora: bool = False) -> list:
    """Dominio «está en alguna de estas ventanas [desde, hasta)» en notación prefija de Odoo."""
    if not ventanas:
        raise ValueError("Hace falta al menos una ventana de fechas")
    dominio: list = ["|"] * (len(ventanas) - 1)
    for desde, hasta in ventanas:
        dominio += ["&", _desde(campo, desde, fecha_hora), _hasta(campo, hasta, fecha_hora)]
    return dominio


def dominio_analitico(cuentas: list[int], etiquetas: list[int]) -> list:
    """Apuntes de un centro: con alguna de sus cuentas analíticas O alguna de sus etiquetas (v15: analytic_account_id y
    analytic_tag_ids; en v16+ sería analytic_distribution). Vacío si el centro no tiene ninguna."""
    hojas = []
    if cuentas:
        hojas.append(["analytic_account_id", "in", sorted({int(i) for i in cuentas})])
    if etiquetas:
        hojas.append(["analytic_tag_ids", "in", sorted({int(i) for i in etiquetas})])
    return ["|", *hojas] if len(hojas) == 2 else hojas


# ---- «Mis viajes»: órdenes de transporte emitidas o aprobadas de un conductor (docs/viajes.md) -----------------------
VIAJES_DIAS_ATRAS = 3        # órdenes con inicio previsto desde hace 3 días…
VIAJES_DIAS_ADELANTE = 14    # …hasta dentro de 14 (medido el 17-11-2026: como mucho 7 órdenes por conductor)
CAMPOS_VIAJE = [
    "name", "company_id", "driver_id", "partner_id", "shipping_origin_id", "shipping_destination_id", "final_destination_id",
    "loading_port_id", "unloading_port_id", "planned_date_start", "planned_date_end", "date_deadline", "load_reference",
    "client_order_ref", "trailer_id", "unload_service", "sale_order_id", "stage_id", "state",
    "tms_transport_order_creation_date",
]


def dominio_viajes(conductores: list[int], empresas: list[int], hoy: date | None = None,
                   incluir: list[int] | None = None, tarea: int | None = None) -> list:
    """Órdenes de transporte de estos conductores que les han llegado: emitidas (Odoo generó la orden) o aprobadas, y
    sin terminar (ni hechas ni canceladas, ni en una etapa plegada: Realizado, Facturable, Finalizados, Cancelado…).
    Con `tarea`, solo esa orden (sin ventana de fechas). Si no, las de la ventana de fechas (inicio previsto, o fecha de
    emisión si no tiene) y además las de `incluir` (las que el chófer ha empezado en la app y aún no ha descargado)."""
    ids = sorted({int(c) for c in conductores})
    if not ids or any(i <= 0 for i in ids):
        raise ValueError("Hace falta el contacto conductor enlazado")
    base = [
        ["is_transport_order", "=", True],
        ["driver_id", "in", ids],
        ["company_id", "in", sorted({int(e) for e in empresas})],
        "|", ["tms_transport_order_creation_date", "!=", False], ["state", "=", "03_approved"],
        ["state", "not in", ["1_done", "1_canceled"]],
        ["stage_id.fold", "=", False],
    ]
    if tarea is not None:
        return base + [["id", "=", int(tarea)]]
    hoy = hoy or date.today()
    desde = f"{(hoy - timedelta(days=VIAJES_DIAS_ATRAS)).isoformat()} 00:00:00"
    hasta = f"{(hoy + timedelta(days=VIAJES_DIAS_ADELANTE + 1)).isoformat()} 00:00:00"
    ventana = ["|", "&", ["planned_date_start", ">=", desde], ["planned_date_start", "<", hasta],
               "&", ["planned_date_start", "=", False], ["tms_transport_order_creation_date", ">=", desde]]
    extra = sorted({int(i) for i in incluir or [] if int(i) > 0})
    return base + (["|", ["id", "in", extra], *ventana] if extra else ventana)


def _m2o(valor) -> tuple[int | None, str]:
    return (valor[0], valor[1]) if isinstance(valor, (list, tuple)) and len(valor) == 2 else (None, "Sin asignar")


def _es_remolque(clave: str, etiqueta: str) -> bool:
    """Tipo de vehículo de remolque o semirremolque (clave o nombre visible de `vehicle_type`)."""
    texto = f"{clave} {etiqueta}".lower()
    return "remolque" in texto or "trailer" in texto


# Enlace de cada persona con su ficha (servicios/organizacion.py y servicios/rrhh.py). Solo teléfonos de empresa: el
# privado de la ficha (`private_phone`) no se lee nunca.
CAMPOS_TELEFONO_EMPRESA = ("mobile_phone", "work_phone")


def campo_correo_extra() -> str | None:
    """ODOO_CAMPO_CORREO (p. ej. «x_correo_app», un campo propio de la ficha): otro campo donde buscar el correo con el
    que entra la persona, además del correo de trabajo. Solo un nombre de campo válido."""
    extra = (os.environ.get("ODOO_CAMPO_CORREO") or "").strip()
    return extra if re.fullmatch(r"x_[a-z0-9_]{1,60}|private_email", extra) else None


class OdooClient:
    def __init__(self, settings: Settings):
        self.s = settings
        self._uid: int | None = None
        self._http = httpx.Client(timeout=25)   # JSON-RPC y sesión web (informe)
        self._anon = httpx.Client(timeout=40)   # descarga por token, SIN cookies de sesión
        self._major_cache: int | None = None

    # ---- bajo nivel (privado) -------------------------------------------------
    def _rpc(self, service: str, method: str, args: list):
        payload = {"jsonrpc": "2.0", "method": "call", "params": {"service": service, "method": method, "args": args}, "id": 1}
        try:
            r = self._http.post(f"{self.s.odoo_url}/jsonrpc", json=payload)
            r.raise_for_status()
            data = r.json()
        except httpx.HTTPError:
            raise AppError("No hay conexión con el sistema. Inténtalo de nuevo.", 503, "sin_conexion")
        if "error" in data:
            raise OdooRechazo(str((data["error"].get("data") or {}).get("message") or data["error"].get("message") or ""))
        return data["result"]

    def _login(self) -> int:
        if self._uid is None:
            uid = self._rpc("common", "authenticate", [self.s.odoo_db, self.s.odoo_user, self.s.odoo_password, {}])
            if not uid:
                raise AppError("El sistema no ha aceptado el acceso. Avisa a la oficina.", 502, "login_odoo")
            self._uid = uid
        return self._uid

    def _call(self, model: str, method: str, args: list, kwargs: dict | None = None, _via: str | None = None):
        if not permitido(model, method) or _via not in VIA_OBLIGATORIA.get((model, method), {_via}):
            raise PermissionError(f"Operación no permitida: {model}.{method}")
        kwargs = dict(kwargs or {})
        empresas = [PR_EMPRESA] if _via == "pr" else self.s.company_ids
        kwargs["context"] = {"allowed_company_ids": empresas, "lang": "es_ES", **({"tz": "Europe/Madrid"} if _via == "pr" else {})}
        uid = self._login()
        return self._rpc("object", "execute_kw", [self.s.odoo_db, uid, self.s.odoo_password, model, method, args, kwargs])

    # ---- operaciones permitidas ----------------------------------------------
    def adjunto_stock(self, model: str, method: str, args: list, **kwargs):
        """Stock Burriana (servicios/stock/stock_store.py): lee y guarda sus adjuntos «STOCK-…» de STINSA. Crear o cambiar
        cualquier otro adjunto (otro nombre, otro registro, otros campos) se rechaza antes de llegar a Odoo."""
        if model != ATTACHMENT_MODEL or method not in {"search_read", "create", "write"}:
            raise PermissionError(f"Operación no permitida: {model}.{method}")
        if method == "create":
            v = args[0]
            if not (set(v) <= STOCK_CAMPOS_CREAR and str(v.get("name", "")).startswith(STOCK_PREFIJO)
                    and v.get("res_model") == STOCK_RES_MODEL and v.get("res_id") == STOCK_EMPRESA):
                raise PermissionError("Stock: solo se crean adjuntos STOCK-… de STINSA")
        elif method == "write":
            ids, v = args
            if not ids or not set(v) <= STOCK_CAMPOS_CAMBIAR:
                raise PermissionError("Stock: solo se cambia el contenido de sus adjuntos")
            previos = self._call(ATTACHMENT_MODEL, "read", [list(ids)], {"fields": ["name", "res_model", "res_id"]})
            if len(previos) != len(ids) or not all(
                    a["name"].startswith(STOCK_PREFIJO) and a["res_model"] == STOCK_RES_MODEL and a["res_id"] == STOCK_EMPRESA
                    for a in previos):
                raise PermissionError("Stock: ese adjunto no es suyo")
        return self._call(model, method, args, kwargs, _via="stock")

    def odoo_pr(self, model: str, method: str, args: list, **kwargs):
        """PR de SAICA (servicios/pr/pr_odoo.py): solo la lista PR_PERMITIDO, en STINSA. Sus adjuntos, solo en la
        empresa, en tareas o en pedidos, y sin tocar otros campos."""
        if (model, method) not in PR_PERMITIDO:
            raise PermissionError(f"Operación no permitida: {model}.{method}")
        if model == ATTACHMENT_MODEL and method == "create":
            v = args[0]
            if not (set(v) <= PR_CAMPOS_ADJUNTO and v.get("res_model") in PR_ADJUNTOS_EN):
                raise PermissionError("PR: adjunto fuera de su sitio")
        elif model == ATTACHMENT_MODEL and method == "write":
            if not set(args[1]) <= PR_CAMPOS_ADJUNTO - {"res_model", "res_id", "type"}:
                raise PermissionError("PR: solo se cambia el nombre o el contenido de un adjunto")
            previos = self._call(ATTACHMENT_MODEL, "read", [list(args[0])], {"fields": ["res_model"]})
            if len(previos) != len(args[0]) or not all(a["res_model"] in PR_ADJUNTOS_EN for a in previos):
                raise PermissionError("PR: ese adjunto no es de PR")
        return self._call(model, method, args, kwargs, _via="pr")

    def find_transport_tasks(self, order_name: str, company_id: int) -> list[dict]:
        orders = self._call(
            ORDER_MODEL, "search_read", [[["name", "=", order_name], ["company_id", "=", company_id]]],
            {"fields": ["tasks_ids"], "limit": 1},
        )
        if not orders or not orders[0]["tasks_ids"]:
            return []
        tasks = self._call(
            TASK_MODEL, "search_read",
            [[["id", "in", orders[0]["tasks_ids"]], "|", "|", ["is_transport_order", "=", True],
              ["tms_transport_order_attachment_id", "!=", False], ["tms_package_ids", "!=", False]]],
            {"fields": TASK_FIELDS, "order": "is_transport_order desc, id desc"},  # primero las marcadas, luego la más reciente
        )
        return tasks

    def read_task(self, task_id: int) -> dict | None:
        rows = self._call(TASK_MODEL, "read", [[task_id]], {"fields": TASK_FIELDS})
        return rows[0] if rows else None

    def read_packages(self, package_ids: list[int]) -> list[dict]:
        if not package_ids:
            return []
        return self._call(PACKAGE_MODEL, "read", [package_ids], {"fields": PACKAGE_FIELDS})

    def read_attachment(self, attachment_id: int) -> dict | None:
        rows = self._call(ATTACHMENT_MODEL, "read", [[attachment_id]], {"fields": ATTACHMENT_FIELDS})
        return rows[0] if rows else None

    def search_goods(self, query: str, limit: int = 10) -> list[dict]:
        limit = min(limit, 10)
        return [{"id": i, "name": n} for i, n in self._call(GOODS_MODEL, "name_search", [query], {"limit": limit})]

    # ---- escritura (solo lo imprescindible) ------------------------------------
    def write_package(self, package_id: int, values: dict) -> None:
        if not values or not set(values) <= EDITABLE_FIELDS:
            raise PermissionError("Campo no permitido")
        self._call(PACKAGE_MODEL, "write", [[int(package_id)], values])

    # ---- fichajes (hr.attendance) y ausencias (hr.leave) ------------------------
    # Fechas: Odoo guarda en UTC y por RPC las recibe como texto «AAAA-MM-DD HH:MM:SS».
    def asistencia_abierta(self, empleado_id: int) -> dict | None:
        rows = self._call(ATTENDANCE_MODEL, "search_read",
                          [[["employee_id", "=", int(empleado_id)], ["check_out", "=", False]]],
                          {"fields": ["id", "check_in"], "limit": 1, "order": "check_in desc"})
        return rows[0] if rows else None

    def abrir_asistencia(self, empleado_id: int, check_in: str) -> int:
        return self._call(ATTENDANCE_MODEL, "create", [{"employee_id": int(empleado_id), "check_in": check_in}])

    def asistencia_en(self, empleado_id: int, campo: str, momento: str) -> bool:
        """¿Ya hay una asistencia de ese empleado con esa entrada (check_in) o esa salida (check_out)? Pasa si un envío
        anterior llegó a Odoo pero no se llegó a anotar en la app: así no se repite."""
        if campo not in ("check_in", "check_out"):
            raise ValueError(campo)
        return bool(self._call(ATTENDANCE_MODEL, "search_count", [[["employee_id", "=", int(empleado_id)], [campo, "=", momento]]]))

    def ausencia_existente(self, empleado_id: int, desde: str, hasta: str) -> int | None:
        """Solicitud de ausencia de ese empleado con esas fechas que siga viva en Odoo (no rechazada ni cancelada)."""
        rows = self._call(LEAVE_MODEL, "search_read", [[["employee_id", "=", int(empleado_id)], ["request_date_from", "=", desde],
                                                        ["request_date_to", "=", hasta], ["state", "not in", ["refuse", "cancel"]]]],
                          {"fields": ["id"], "limit": 1})
        return rows[0]["id"] if rows else None

    def cerrar_asistencia(self, asistencia_id: int, check_out: str) -> None:
        self._call(ATTENDANCE_MODEL, "write", [[int(asistencia_id)], {"check_out": check_out}])

    def crear_ausencia(self, empleado_id: int, tipo_id: int, desde: str, hasta: str, nombre: str) -> int:
        """Solicitud de ausencia en Odoo (queda para validar allí según su flujo)."""
        return self._call(LEAVE_MODEL, "create", [{
            "employee_id": int(empleado_id), "holiday_status_id": int(tipo_id),
            "request_date_from": desde, "request_date_to": hasta, "name": nombre[:120],
        }])

    # ---- lecturas para la sincronización automática -----------------------------
    def modulos_instalados(self, nombres: list[str]) -> set[str] | None:
        """Cuáles de estas aplicaciones están instaladas. None si el usuario de Odoo no puede consultarlo."""
        try:
            rows = self._call(MODULE_MODEL, "search_read", [[["name", "in", list(nombres)], ["state", "=", "installed"]]],
                              {"fields": ["name"]})
        except Exception:
            return None
        return {r["name"] for r in rows}

    # ---- cuadro de mando: solo totales por grupo (read_group), de las empresas configuradas --------------------
    # Todos aceptan `empresas`: restringe (nunca amplía) las empresas configuradas (ODOO_COMPANY_IDS).
    def _ids_empresa(self, empresas: list[int] | None = None) -> list[int]:
        ids = [int(i) for i in self.s.company_ids]
        if empresas is None:
            return ids
        pedidas = {int(e) for e in empresas}
        return [i for i in ids if i in pedidas]

    def _dominio_empresa(self, empresas: list[int] | None = None, sin_empresa: bool = False) -> list:
        """Empresas configuradas (o las pedidas de entre ellas). `sin_empresa`: también los registros sin empresa, pero solo
        cuando no se ha pedido una empresa concreta."""
        ids = self._ids_empresa(empresas)
        if sin_empresa and empresas is None:
            return ["|", ["company_id", "=", False], ["company_id", "in", ids]]
        return [["company_id", "in", ids]]

    def _agrupar(self, model: str, domain: list, campo: str, agrupar: str, **kwargs) -> list[dict]:
        return self._call(model, "read_group", [domain, [f"{campo}:sum"], [agrupar]], {"lazy": False, **kwargs})

    def _totales(self, model: str, domain: list, campo: str, agrupar: str = "company_id", sin_empresa: bool = False,
                 empresas: list[int] | None = None) -> list[dict]:
        filas = self._agrupar(model, domain + self._dominio_empresa(empresas, sin_empresa), campo, agrupar)
        return [{"grupo": f[agrupar][1] if isinstance(f.get(agrupar), list) else "Sin asignar",
                 "n": int(f.get("__count") or 0), "importe": float(f.get(campo) or 0)} for f in filas]

    def crm_abiertas_por_etapa(self, empresas: list[int] | None = None) -> list[dict]:
        """Oportunidades abiertas (ni ganadas ni perdidas) y su ingreso esperado, por etapa del embudo."""
        return self._totales(CRM_MODEL, [["type", "=", "opportunity"], ["active", "=", True], ["probability", "<", 100]],
                             "expected_revenue", "stage_id", sin_empresa=True, empresas=empresas)

    def crm_ganadas(self, desde: str, hasta: str | None = None, empresas: list[int] | None = None) -> list[dict]:
        domain = [["type", "=", "opportunity"], ["probability", "=", 100], ["date_closed", ">=", desde]]
        if hasta:
            domain.append(["date_closed", "<", hasta])
        return self._totales(CRM_MODEL, domain, "expected_revenue", sin_empresa=True, empresas=empresas)

    def crm_nuevas(self, desde: str, hasta: str | None = None, empresas: list[int] | None = None) -> list[dict]:
        domain = [["type", "=", "opportunity"], ["create_date", ">=", desde]]
        if hasta:
            domain.append(["create_date", "<", hasta])
        return self._totales(CRM_MODEL, domain, "expected_revenue", sin_empresa=True, empresas=empresas)

    def ventas(self, desde: str, hasta: str, empresas: list[int] | None = None) -> list[dict]:
        """Pedidos de venta confirmados (base imponible) entre dos fechas, por empresa."""
        return self._totales(ORDER_MODEL, [["state", "in", ["sale", "done"]], ["date_order", ">=", desde], ["date_order", "<", hasta]],
                             "amount_untaxed", empresas=empresas)

    def facturado(self, desde: str, hasta: str, empresas: list[int] | None = None) -> list[dict]:
        """Facturas y abonos de cliente publicados (base imponible, los abonos restan), por empresa."""
        return self._totales(INVOICE_MODEL, [["move_type", "in", ["out_invoice", "out_refund"]], ["state", "=", "posted"],
                                             ["invoice_date", ">=", desde], ["invoice_date", "<", hasta]], "amount_untaxed_signed",
                             empresas=empresas)

    def por_cobrar(self, vencido_antes_de: str | None = None, empresas: list[int] | None = None) -> list[dict]:
        """Importe pendiente de cobro de facturas de cliente publicadas; con fecha, solo lo ya vencido."""
        domain = [["move_type", "=", "out_invoice"], ["state", "=", "posted"], ["payment_state", "in", ["not_paid", "partial"]]]
        if vencido_antes_de:
            domain.append(["invoice_date_due", "<", vencido_antes_de])
        return self._totales(INVOICE_MODEL, domain, "amount_residual_signed", empresas=empresas)

    # ---- finanzas: series por mes, vencimientos, principales y pendiente de facturar (todo read_group) -------------
    def _por_mes(self, model: str, domain: list, fecha: str, importe: str, ventanas: list[tuple[date, date]],
                 empresas: list[int] | None, fecha_hora: bool = False, signo: float = 1.0) -> list[dict]:
        """Total por mes dentro de las ventanas [desde, hasta): [{mes: «AAAA-MM», importe, n}]. Si una ventana no cubre el
        mes entero, el grupo de ese mes trae solo esa parte (así varias ventanas parciales caben en una sola llamada)."""
        agrupar = f"{fecha}:month"
        filas = self._agrupar(model, domain + _en_ventanas(fecha, ventanas, fecha_hora) + self._dominio_empresa(empresas),
                              importe, agrupar)
        out = []
        for f in filas:
            inicio = inicio_grupo(f, agrupar)
            if inicio is not None:
                out.append({"mes": inicio.strftime("%Y-%m"), "importe": signo * float(f.get(importe) or 0),
                            "n": int(f.get("__count") or 0)})
        return out

    def _serie_por_mes(self, tipo: str, ventanas: list[tuple[date, date]], empresas: list[int] | None) -> list[dict]:
        model, domain, fecha, importe, fecha_hora = _SERIES[tipo]
        return self._por_mes(model, domain, fecha, importe, ventanas, empresas, fecha_hora)

    def facturacion_por_mes(self, ventanas: list[tuple[date, date]], empresas: list[int] | None = None) -> list[dict]:
        """Facturas y abonos de cliente publicados (base imponible en moneda de la empresa; los abonos restan), por mes de
        la fecha de factura."""
        return self._serie_por_mes("facturacion", ventanas, empresas)

    def ventas_por_mes(self, ventanas: list[tuple[date, date]], empresas: list[int] | None = None) -> list[dict]:
        """Pedidos de venta confirmados (base imponible), por mes de la fecha del pedido (en UTC)."""
        return self._serie_por_mes("ventas", ventanas, empresas)

    def pendiente_por_vencimiento(self, tipo: str, hoy: date, empresas: list[int] | None = None) -> dict:
        """Pendiente de cobro («cobrar») o de pago («pagar»): día a día desde hace DIAS_DETALLE_VENCIMIENTO días en adelante
        y, lo vencido antes, en un único total. Dos read_group. {dias: [{dia, importe, n}], antes: {importe, n}}."""
        base = _PENDIENTES[tipo] + self._dominio_empresa(empresas)
        desde = hoy - timedelta(days=DIAS_DETALLE_VENCIMIENTO)
        agrupar = "invoice_date_due:day"
        dias = []
        for f in self._agrupar(INVOICE_MODEL, base + [_desde("invoice_date_due", desde)], "amount_residual_signed", agrupar):
            d = inicio_grupo(f, agrupar)
            if d is not None:
                dias.append({"dia": d.isoformat(), "importe": abs(float(f.get("amount_residual_signed") or 0)),
                             "n": int(f.get("__count") or 0)})
        antes = self._agrupar(INVOICE_MODEL, base + [_hasta("invoice_date_due", desde)], "amount_residual_signed", "company_id")
        return {"dias": dias, "antes": {"importe": sum(abs(float(f.get("amount_residual_signed") or 0)) for f in antes),
                                        "n": sum(int(f.get("__count") or 0) for f in antes)}}

    def principales_pendiente(self, tipo: str, hoy: date, limite: int = 8, empresas: list[int] | None = None) -> list[dict]:
        """Clientes («cobrar») o proveedores («pagar») con más pendiente, ya ordenados y limitados por Odoo, con lo vencido
        de cada uno. Dos read_group. [{nombre, importe, vencido, n}]"""
        base = _PENDIENTES[tipo] + self._dominio_empresa(empresas)
        orden = "amount_residual_signed desc" if tipo == "cobrar" else "amount_residual_signed asc"   # proveedores: negativo
        filas = self._agrupar(INVOICE_MODEL, base, "amount_residual_signed", _PARTNER,
                              orderby=orden, limit=max(1, min(int(limite), 20)))
        ids = [i for i in (_m2o(f.get(_PARTNER))[0] for f in filas) if i is not None]
        vencido: dict[int, float] = {}
        if ids:
            for f in self._agrupar(INVOICE_MODEL, base + [[_PARTNER, "in", ids], _hasta("invoice_date_due", hoy)],
                                   "amount_residual_signed", _PARTNER):
                pid, _ = _m2o(f.get(_PARTNER))
                vencido[pid] = vencido.get(pid, 0.0) + abs(float(f.get("amount_residual_signed") or 0))
        out = []
        for f in filas:
            pid, nombre = _m2o(f.get(_PARTNER))
            out.append({"nombre": nombre, "importe": abs(float(f.get("amount_residual_signed") or 0)),
                        "vencido": vencido.get(pid, 0.0), "n": int(f.get("__count") or 0)})
        return out

    def sin_facturar(self, antes_de: date, empresas: list[int] | None = None) -> dict:
        """Pedidos confirmados con algo por facturar: importe (líneas, untaxed_amount_to_invoice) y nº de pedidos, en total y
        de los pedidos anteriores a `antes_de`. Cuatro read_group pequeños (por empresa) en lugar de agrupar por pedido: con
        miles de órdenes de transporte al año, agrupar por pedido devolvería miles de filas."""
        importe = self._totales(ORDER_LINE_MODEL, _SIN_FACTURAR, "untaxed_amount_to_invoice", empresas=empresas)
        importe_ant = self._totales(ORDER_LINE_MODEL, _SIN_FACTURAR + [_hasta("order_id.date_order", antes_de, fecha_hora=True)],
                                    "untaxed_amount_to_invoice", empresas=empresas)
        pedidos = self._totales(ORDER_MODEL, _SIN_FACTURAR, "amount_untaxed", empresas=empresas)
        antiguos = self._totales(ORDER_MODEL, _SIN_FACTURAR + [_hasta("date_order", antes_de, fecha_hora=True)],
                                 "amount_untaxed", empresas=empresas)
        return {"importe": sum(f["importe"] for f in importe), "pedidos": sum(f["n"] for f in pedidos),
                "antiguos": sum(f["n"] for f in antiguos), "importe_antiguo": sum(f["importe"] for f in importe_ant)}

    # ---- centros: ingresos y gastos por analítica (apuntes contables publicados) ---------------------------------
    def analitica_por_mes(self, grupo: str, cuentas: list[int], etiquetas: list[int], ventanas: list[tuple[date, date]],
                          empresas: list[int] | None = None) -> list[dict]:
        """Ingresos («income») o gastos («expense») por mes de los apuntes publicados con esas cuentas o etiquetas
        analíticas. Importe en positivo: los ingresos son saldo acreedor (balance negativo) y se cambian de signo."""
        if grupo not in ("income", "expense"):
            raise PermissionError(grupo)
        centro = dominio_analitico(cuentas, etiquetas)
        if not centro:
            return []
        domain = [["parent_state", "=", "posted"], ["account_id.internal_group", "=", grupo]] + centro
        return self._por_mes(MOVE_LINE_MODEL, domain, "date", "balance", ventanas, empresas,
                             signo=-1.0 if grupo == "income" else 1.0)

    def cuentas_analiticas(self, empresas: list[int] | None = None) -> list[dict]:
        """Cuentas analíticas activas de las empresas configuradas o sin empresa (máx. 500)."""
        ids = self._ids_empresa(empresas)
        filas = self._call(ANALYTIC_ACCOUNT_MODEL, "search_read",
                           [[["active", "=", True], "|", ["company_id", "=", False], ["company_id", "in", ids]]],
                           {"fields": ["id", "name", "code", "company_id"], "limit": 500, "order": "name"})
        return [{"id": f["id"], "nombre": f.get("name") or "", "codigo": f.get("code") or None,
                 "empresa": f["company_id"][1] if isinstance(f.get("company_id"), list) else None} for f in filas]

    def etiquetas_analiticas(self, empresas: list[int] | None = None) -> list[dict]:
        """Etiquetas analíticas de las empresas configuradas o sin empresa (máx. 500). Solo existen hasta Odoo 15."""
        ids = self._ids_empresa(empresas)
        filas = self._call(ANALYTIC_TAG_MODEL, "search_read", [["|", ["company_id", "=", False], ["company_id", "in", ids]]],
                           {"fields": ["id", "name"], "limit": 500, "order": "name"})
        return [{"id": f["id"], "nombre": f.get("name") or ""} for f in filas]

    def empresas_configuradas(self) -> list[dict]:
        """Nombre de cada empresa configurada, en el orden de ODOO_COMPANY_IDS."""
        ids = self._ids_empresa()
        filas = self._call("res.company", "search_read", [[["id", "in", ids]]], {"fields": ["name"]})
        nombres = {f["id"]: f.get("name") or "" for f in filas}
        return [{"id": i, "nombre": nombres.get(i) or f"Empresa {i}"} for i in ids]

    def buscar_empleado(self, correo: str | None = None, credencial: str | None = None) -> list[dict]:
        """Empleados activos con ese correo de trabajo o ese código de credencial (campo «barcode»).
        Con ODOO_CAMPO_CORREO (p. ej. «x_correo_app», un campo propio de la ficha), el correo se busca también ahí:
        sirve para quien entra con Google sin tocar el correo de trabajo."""
        if correo:   # =ilike sin comodines: «_» y «%» del correo se escapan
            literal = correo.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            dominio = [["work_email", "=ilike", literal]]
            extra = campo_correo_extra()
            if extra:
                dominio = ["|", dominio[0], [extra, "=ilike", literal]]
        elif credencial:
            dominio = [["barcode", "=", credencial]]
        else:
            return []
        return self._call(EMPLOYEE_MODEL, "search_read", [dominio], {"fields": ["id", "name"], "limit": 2})

    def tipos_ausencia(self) -> list[dict]:
        return self._call(LEAVE_TYPE_MODEL, "search_read", [[]], {"fields": ["id", "name"]})

    def estructura_organizacion(self) -> dict:
        """Solo estructura y recuentos; nunca devuelve fichas personales."""
        dominio = [["active", "=", True], ["company_id", "in", self.s.company_ids]]
        grupos = {}
        for campo in ("company_id", "department_id", "work_location_id", "job_id"):
            filas = self._call("hr.employee", "read_group", [dominio, [campo], [campo]], {"lazy": False})
            grupos[campo] = [{"id": _m2o(f.get(campo))[0], "nombre": _m2o(f.get(campo))[1],
                              "personas": f.get("__count", f.get(f"{campo}_count", 0))} for f in filas]
        compartidos = ["|", ["company_id", "=", False], ["company_id", "in", self.s.company_ids]]
        catalogos = {}
        for nombre, modelo, campos in (
            ("ubicaciones", "hr.work.location", ["name", "company_id"]),
            ("departamentos", "hr.department", ["name", "company_id", "parent_id"]),
            ("puestos", "hr.job", ["name", "company_id", "department_id"]),
        ):
            catalogos[nombre] = self._call(modelo, "search_read", [compartidos], {"fields": campos, "order": "id", "limit": 2001})
            if len(catalogos[nombre]) > 2000:
                raise AppError("La estructura de Odoo supera el límite de consulta. Avisa a administración.", 503, "estructura_incompleta")
        return {**catalogos, "grupos": grupos,
                "plantilla": sum(g["personas"] for g in grupos["company_id"]),
                "sin_responsable": self._call("hr.employee", "search_count", [dominio + [["parent_id", "=", False]]])}

    def mapa_empleados(self) -> dict:
        """Lectura administrativa cerrada: datos de trabajo, nunca ficha privada completa."""
        empleados = self._call("hr.employee", "search_read", [[
            ["active", "=", True], ["company_id", "in", self.s.company_ids]]], {
            "fields": ["name", "company_id", "work_location_id", "department_id", "job_id",
                       "parent_id", "mobile_phone", "work_phone", "work_email"],
            "order": "name,id", "limit": 2001})
        zonas = self._call("hr.work.location", "search_read", [[
            "|", ["company_id", "=", False], ["company_id", "in", self.s.company_ids]]], {
            "fields": ["name", "company_id"], "order": "name,id", "limit": 2001})
        if len(empleados) > 2000 or len(zonas) > 2000:
            raise AppError("El mapa supera el límite de consulta. Avisa a administración para ampliarlo.", 503, "mapa_incompleto")
        personas = []
        for e in empleados:
            ficha = {"id": e["id"], "nombre": e.get("name") or "Sin nombre"}
            for destino, campo in (("empresa", "company_id"), ("zona", "work_location_id"),
                                   ("departamento", "department_id"), ("puesto", "job_id"),
                                   ("responsable", "parent_id")):
                ident, nombre = _m2o(e.get(campo))
                ficha[destino] = {"id": ident, "nombre": nombre} if ident else None
            for destino, campo in (("movil", "mobile_phone"), ("telefono", "work_phone"), ("correo", "work_email")):
                ficha[destino] = (e.get(campo) or "").strip()
            ficha["faltan"] = [etiqueta for etiqueta, presente in (
                ("Nombre", (e.get("name") or "").strip()), ("Empresa", e.get("company_id")),
                ("Ubicación de trabajo", e.get("work_location_id")),
                ("Teléfono de trabajo", ficha["movil"] or ficha["telefono"])) if not presente]
            ficha["completar"] = [etiqueta for etiqueta, campo in (
                ("Departamento", "department_id"), ("Puesto", "job_id"), ("Responsable", "parent_id")) if not e.get(campo)]
            personas.append(ficha)
        return {"personas": personas, "zonas": [{"id": z["id"], "nombre": z["name"],
            "empresa": _m2o(z.get("company_id"))[1]} for z in zonas], "odoo_url": self.s.odoo_url.rstrip("/")}

    def ficha_editable_empleado(self, empleado: int) -> dict:
        filas = self._call(EMPLOYEE_MODEL, "search_read", [[
            ["id", "=", empleado], ["active", "=", True], ["company_id", "in", self.s.company_ids]]],
            {"fields": sorted(CAMPOS_EMPLEADO_EDITABLES) + ["company_id", "write_date"], "limit": 1})
        if not filas:
            raise AppError("La ficha no está disponible en las empresas configuradas.", 404, "sin_ficha")
        f = filas[0]
        return {"id": f["id"], "version": f["write_date"], "empresa": _m2o(f.get("company_id"))[0],
                "valores": {k: (_m2o(f.get(k))[0] or False) if k.endswith("_id") else (f.get(k) or "")
                            for k in CAMPOS_EMPLEADO_EDITABLES}}

    def opciones_edicion_empleado(self, empresa: int) -> dict:
        resultado = {}
        for campo, modelo in (("work_location_id", "hr.work.location"), ("department_id", "hr.department"),
                              ("job_id", "hr.job"), ("parent_id", "hr.employee")):
            dominio = [["company_id", "=", empresa]] if campo == "parent_id" else ["|", ["company_id", "=", False], ["company_id", "=", empresa]]
            filas = self._call(modelo, "search_read", [dominio], {"fields": ["name"], "order": "name,id", "limit": 2001})
            if len(filas) > 2000:
                raise AppError("Hay demasiadas opciones para editar esta ficha con seguridad.", 503)
            resultado[campo] = [{"id": f["id"], "nombre": f["name"]} for f in filas]
        return resultado

    def editar_ficha_empleado(self, empleado: int, cambios: dict, antes: dict) -> dict:
        if not cambios or set(cambios) - CAMPOS_EMPLEADO_EDITABLES:
            raise AppError("Hay campos que no se pueden editar desde la app.", 400)
        actual = self.ficha_editable_empleado(empleado)
        if actual["version"] != antes["version"] or actual["valores"] != antes["valores"]:
            raise AppError("La ficha ha cambiado en Odoo. Recárgala y revisa los cambios.", 409, "conflicto")
        opciones = self.opciones_edicion_empleado(actual["empresa"])
        for k, v in cambios.items():
            if k.endswith("_id") and v and (v not in [f["id"] for f in opciones[k]] or (k == "parent_id" and v == empleado)):
                raise AppError("La selección no es válida para la empresa de esta persona.", 400)
        self._call(EMPLOYEE_MODEL, "write", [[empleado], {k: v or False for k, v in cambios.items()}])
        vuelta = self.ficha_editable_empleado(empleado)
        if any(vuelta["valores"][k] != v for k, v in cambios.items()):
            raise AppError("Odoo ha respondido, pero los datos leídos no coinciden. Revisa la ficha antes de volver a enviar.", 409, "lectura_distinta")
        return vuelta

    def organizacion_personal(self, empleado_id: int) -> dict | None:
        """El llamador obtiene el empleado del vínculo autenticado, nunca del navegador."""
        filas = self._call("hr.employee", "search_read", [[["id", "=", empleado_id],
            ["active", "=", True], ["company_id", "in", self.s.company_ids]]], {
            "fields": ["company_id", "department_id", "work_location_id", "job_id", "parent_id"], "limit": 1})
        if not filas:
            return None
        f = filas[0]
        return {etiqueta: (_m2o(f.get(campo))[1] if f.get(campo) else None) for etiqueta, campo in (
            ("empresa", "company_id"), ("area", "department_id"), ("ubicacion", "work_location_id"),
            ("puesto", "job_id"), ("responsable", "parent_id"))}

    def empleados_por_puesto(self, puestos: list[str]) -> list[dict]:
        """Fichas activas con esos puestos, para darlas de alta en la app (scripts/alta_almacen.py). Solo lectura y solo
        lo justo para crear la cuenta: id, nombre, empresa, departamento, puesto y credencial («barcode»). Nada personal."""
        filas = self._call(EMPLOYEE_MODEL, "search_read", [[["active", "=", True], ["job_id.name", "in", list(puestos)]]],
                           {"fields": ["name", "company_id", "department_id", "job_id", "barcode"], "order": "name", "limit": 500})
        return [{"empleado_id": e["id"], "nombre": (e.get("name") or "").strip(), "empresa": _m2o(e.get("company_id"))[1],
                 "departamento": _m2o(e.get("department_id"))[1], "puesto": _m2o(e.get("job_id"))[1],
                 "credencial": (e.get("barcode") or "").strip() or None} for e in filas]

    def organigrama(self, empresas: list[int]) -> list[dict]:
        """Organigrama para los perfiles y el alcance (solo lectura): una fila por ficha activa de esas empresas, con su
        empresa, departamento (nombre completo), puesto, gerente y ubicación. Nunca datos personales ni de nómina."""
        dominio = [["active", "=", True], ["company_id", "in", [int(e) for e in empresas]]]
        empleados = self._call("hr.employee", "search_read", [dominio], {
            "fields": ["name", "company_id", "department_id", "job_id", "parent_id", "work_location_id"],
            "order": "id", "limit": 5001})
        if len(empleados) > 5000:
            raise AppError("El organigrama supera el límite de consulta. Avisa a administración para ampliarlo.", 503, "organigrama_incompleto")
        ids_dep = sorted({_m2o(e.get("department_id"))[0] for e in empleados if e.get("department_id")})
        completos = {d["id"]: d.get("complete_name") or d.get("name") or "" for d in self._call(
            "hr.department", "read", [ids_dep], {"fields": ["name", "complete_name"]})} if ids_dep else {}
        filas = []
        for e in empleados:
            empresa = _m2o(e.get("company_id"))
            dep = _m2o(e.get("department_id"))
            puesto = _m2o(e.get("job_id"))
            ubic = _m2o(e.get("work_location_id"))
            filas.append({"empleado_id": e["id"], "nombre": (e.get("name") or "").strip() or f"Ficha {e['id']}",
                          "empresa_id": empresa[0], "empresa": empresa[1] if empresa[0] else None,
                          "departamento_id": dep[0], "departamento": completos.get(dep[0], dep[1]) if dep[0] else None,
                          "puesto_id": puesto[0], "puesto": puesto[1] if puesto[0] else None,
                          "gerente_id": _m2o(e.get("parent_id"))[0],
                          "ubicacion_id": ubic[0], "ubicacion": ubic[1] if ubic[0] else None})
        return filas

    def catalogo_transporte(self, buscar: str = "", incluir_externos: bool = False) -> dict:
        """Catálogo global de las empresas configuradas; solo datos operativos, sin copias."""
        dominio = [["active", "=", True], "|", ["company_id", "=", False],
                   ["company_id", "in", self.s.company_ids]]
        dominio_vehiculos = (dominio if incluir_externos else [
            ["active", "=", True], ["is_own_vehicle", "=", True],
            ["company_owner_id", "in", self.s.company_ids],
        ]) + ([["license_plate", "ilike", buscar]] if buscar else [])
        dominio_choferes = dominio + [["is_driver", "=", True]] + ([["name", "ilike", buscar]] if buscar else [])
        vehiculos = self._call("fleet.vehicle", "search_read", [dominio_vehiculos], {
            "fields": ["license_plate", "model_id", "company_id", "company_owner_id", "driver_id"],
            "order": "license_plate,id", "limit": 101})
        choferes = self._call("res.partner", "search_read", [dominio_choferes], {
            "fields": ["name", "company_id"], "order": "name,id", "limit": 101}) if incluir_externos else []
        return {
            "vehiculos": [{"id": v["id"], "matricula": v.get("license_plate") or "Sin matrícula",
                           "modelo": _m2o(v.get("model_id"))[1], "empresa": _m2o(v.get("company_owner_id") if not incluir_externos else v.get("company_id"))[1],
                           "conductor": _m2o(v.get("driver_id"))[1]} for v in vehiculos[:100]],
            "choferes": [{"id": c["id"], "nombre": c["name"],
                          "empresa": _m2o(c.get("company_id"))[1] if c.get("company_id") else "Sin empresa asignada"} for c in choferes[:100]],
            "limitado": len(vehiculos) > 100 or len(choferes) > 100,
            "incluye_externos": incluir_externos,
        }

    # ---- enlace de cada persona de la app con Odoo (solo lectura, dominios fijos) ------------------------------
    # Los teléfonos leídos solo sirven para comparar en servicios/organizacion.py: nunca salen enteros de la API.
    def empleados_para_vincular(self) -> list[dict]:
        """Fichas de empleado activas de las empresas configuradas, con lo justo para reconocer a la persona. Solo
        teléfonos de empresa (nunca `private_phone`) y los mismos correos que busca `buscar_empleado`."""
        extra = campo_correo_extra()
        filas = self._call(EMPLOYEE_MODEL, "search_read", [[["active", "=", True], ["company_id", "in", self.s.company_ids]]], {
            "fields": ["name", "company_id", "department_id", "job_id", *CAMPOS_TELEFONO_EMPRESA, "work_email",
                       *([extra] if extra else [])],
            "order": "name,id", "limit": 2001})
        if len(filas) > 2000:
            raise AppError("Hay demasiadas fichas de empleado para proponer enlaces. Avisa a administración.", 503, "vinculos_incompletos")
        return filas

    def conductores_para_vincular(self) -> list[dict]:
        """Contactos conductores del grupo: activos, con `is_driver`, que cuelgan (directamente o por un centro) del contacto
        de una empresa configurada o que tienen ficha de empleado en ellas. Mismo criterio que avisos_asignacion_flota."""
        ids = self._ids_empresa()
        empresas = self._call("res.company", "search_read", [[["id", "in", ids]]], {"fields": ["partner_id"]})
        contactos = sorted({_m2o(e.get("partner_id"))[0] for e in empresas if e.get("partner_id")})
        filas = self._call("res.partner", "search_read", [[
            ["active", "=", True], ["is_driver", "=", True], ["id", "not in", contactos],
            "|", ["parent_id", "child_of", contactos], ["employee_ids.company_id", "in", ids]]], {
            "fields": ["name", "parent_id", "company_id", "phone", "mobile", "email"], "order": "name,id", "limit": 2001})
        if len(filas) > 2000:
            raise AppError("Hay demasiados contactos conductores para proponer enlaces. Avisa a administración.", 503, "vinculos_incompletos")
        return filas

    # ---- «Mis viajes» (solo lectura, dominio fijo de dominio_viajes) --------------------------------------------
    # Los ids de conductor salen SIEMPRE del enlace confirmado guardado en Supabase (servicios/viajes.py), nunca de fuera.
    def ordenes_de_conductores(self, conductores: list[int], hoy: date | None = None, incluir: list[int] | None = None,
                               limite: int = 60) -> list[dict]:
        """Órdenes que les han llegado a estos conductores (hasta `limite` + 1, para saber si hay más)."""
        return self._call(TASK_MODEL, "search_read", [dominio_viajes(conductores, self._ids_empresa(), hoy, incluir)],
                          {"fields": CAMPOS_VIAJE, "order": "planned_date_start asc, id asc", "limit": max(1, min(int(limite), 1000)) + 1})

    def orden_de_conductor(self, conductor: int, tarea: int) -> dict | None:
        """Esa orden, solo si le ha llegado a ese conductor y sigue abierta."""
        filas = self._call(TASK_MODEL, "search_read", [dominio_viajes([conductor], self._ids_empresa(), tarea=tarea)],
                           {"fields": CAMPOS_VIAJE, "limit": 1})
        return filas[0] if filas else None

    def tareas_que_abre_deca(self, pedidos: list[int]) -> dict[int, int]:
        """Para cada pedido de venta, la orden que abre DECA al buscarlo por número (misma regla que find_transport_tasks:
        primero las marcadas como orden de transporte, luego la más reciente). Un pedido puede tener varias órdenes."""
        ids = sorted({int(p) for p in pedidos if int(p) > 0})
        if not ids:
            return {}
        filas = self._call(TASK_MODEL, "search_read", [[
            ["sale_order_id", "in", ids], "|", "|", ["is_transport_order", "=", True],
            ["tms_transport_order_attachment_id", "!=", False], ["tms_package_ids", "!=", False]]],
            {"fields": ["sale_order_id"], "order": "is_transport_order desc, id desc", "limit": 2000})
        abre: dict[int, int] = {}
        for f in filas:
            pedido = _m2o(f.get("sale_order_id"))[0]
            if pedido is not None:
                abre.setdefault(pedido, f["id"])
        return abre

    def vehiculos_flota(self) -> list[dict]:
        rows = self._call(FLEET_MODEL, "search_read", [[["active", "=", True]]],
                          {"fields": ["id", "license_plate", "model_id"], "limit": 2000})
        return [{"id": r["id"], "matricula": r.get("license_plate") or "",
                 "modelo": (r.get("model_id") or [None, None])[1]} for r in rows]

    def avisos_asignacion_flota(self) -> dict:
        """Camiones propios sin chófer y chóferes del grupo sin camión (solo lectura, dominios fijos, sin copias).

        Camión propio: activo, `is_own_vehicle` y `company_owner_id` de las empresas configuradas. Si su conductor es un
        contacto archivado, cuenta como sin chófer (con la nota `chofer_baja`). Chófer del grupo: contacto activo con
        `is_driver` que cuelga, directamente o a través de un centro (STINSA SEVILLA, BURRIANA…), del contacto de una
        empresa configurada, o que tiene ficha de empleado en ellas; los demás contactos conductores (casi todos de
        subcontratas) no cuentan. Un chófer dado de alta en Odoo fuera de ese árbol y sin ficha no aparece."""
        ids = self._ids_empresa()
        empresas = self._call("res.company", "search_read", [[["id", "in", ids]]], {"fields": ["name", "partner_id"]})
        contacto_empresa = {_m2o(e.get("partner_id"))[0]: e.get("name") or "" for e in empresas if e.get("partner_id")}
        tipos = self._call(FLEET_MODEL, "fields_get", [["vehicle_type"]], {"attributes": ["selection"]})
        etiqueta_tipo = {k: v for k, v in (tipos.get("vehicle_type") or {}).get("selection") or []}
        vehiculos = self._call(FLEET_MODEL, "search_read", [[
            ["active", "=", True], ["is_own_vehicle", "=", True], ["company_owner_id", "in", ids]]], {
            "fields": ["license_plate", "model_id", "company_owner_id", "driver_id", "vehicle_type"],
            "order": "license_plate,id", "limit": 2001})
        # «child_of» incluye los contactos de los centros y también el de la propia empresa, que se excluye.
        choferes = self._call("res.partner", "search_read", [[
            ["active", "=", True], ["is_driver", "=", True], ["id", "not in", sorted(contacto_empresa)],
            "|", ["parent_id", "child_of", sorted(contacto_empresa)], ["employee_ids.company_id", "in", ids]]], {
            "fields": ["name", "parent_id", "company_id", "employee_ids"], "order": "name,id", "limit": 2001})
        if len(vehiculos) > 2000 or len(choferes) > 2000:
            raise AppError("La flota supera el límite de consulta. Avisa a administración.", 503, "flota_incompleta")

        # `read` devuelve también los contactos archivados: así se sabe si el conductor asignado sigue de alta.
        asignados = sorted({c for c in (_m2o(v.get("driver_id"))[0] for v in vehiculos) if c is not None})
        fichas = {f["id"]: f for f in self._call("res.partner", "read", [asignados], {"fields": ["active", "employee_ids"]})
                  } if asignados else {}

        sin_chofer, remolques, por_conductor = [], [], {}
        for v in vehiculos:
            clave = v.get("vehicle_type") or ""
            tipo = etiqueta_tipo.get(clave) or clave or "Sin tipo"
            fila = {"id": v["id"], "matricula": v.get("license_plate") or "Sin matrícula",
                    "modelo": _m2o(v.get("model_id"))[1], "empresa": _m2o(v.get("company_owner_id"))[1], "tipo": tipo}
            conductor, nombre = _m2o(v.get("driver_id"))
            if conductor is not None and (fichas.get(conductor) or {}).get("active"):
                por_conductor.setdefault(conductor, {"nombre": nombre, "matriculas": []})["matriculas"].append(fila["matricula"])
                continue
            if conductor is not None:
                fila["chofer_baja"] = nombre if isinstance(nombre, str) else ""
            (remolques if _es_remolque(clave, tipo) else sin_chofer).append(fila)

        # Empresa de cada chófer: se sube por los contactos padre (centro → empresa) con lecturas sueltas.
        padre_de: dict[int, int | None] = {}
        pendientes = {p for p in (_m2o(c.get("parent_id"))[0] for c in choferes) if p is not None and p not in contacto_empresa}
        for _ in range(5):
            if not pendientes:
                break
            leidos = self._call("res.partner", "read", [sorted(pendientes)], {"fields": ["parent_id"]})
            padre_de.update({r["id"]: _m2o(r.get("parent_id"))[0] for r in leidos})
            pendientes = {p for p in padre_de.values() if p is not None and p not in contacto_empresa and p not in padre_de}

        def por_arbol(c: dict) -> str | None:
            padre, vistos = _m2o(c.get("parent_id"))[0], set()
            while padre is not None and padre not in contacto_empresa and padre not in vistos:
                vistos.add(padre)
                padre = padre_de.get(padre)
            return contacto_empresa.get(padre) if padre is not None else None

        # Los que no cuelgan de una empresa: la empresa de su ficha de empleado (solo las configuradas).
        empleados = sorted({e for c in choferes if por_arbol(c) is None for e in c.get("employee_ids") or []})
        empresa_empleado = {r["id"]: _m2o(r.get("company_id"))[0] for r in self._call(
            "hr.employee", "read", [empleados], {"fields": ["company_id"]})} if empleados else {}
        nombre_empresa = {e["id"]: e.get("name") or "" for e in empresas}

        def empresa_de(c: dict) -> str:
            if (nombre := por_arbol(c)) is not None:
                return nombre
            for e in c.get("employee_ids") or []:
                if empresa_empleado.get(e) in nombre_empresa:
                    return nombre_empresa[empresa_empleado[e]]
            return _m2o(c.get("company_id"))[1] if c.get("company_id") else "Sin indicar"

        sin_camion = [{"id": c["id"], "nombre": c.get("name") or "Sin nombre", "empresa": empresa_de(c)}
                      for c in choferes if c["id"] not in por_conductor]
        varios = sorted(({"id": i, "nombre": d["nombre"], "matriculas": d["matriculas"]}
                         for i, d in por_conductor.items() if len(d["matriculas"]) > 1), key=lambda d: d["nombre"])
        sin_ficha = sum(1 for i in por_conductor if not fichas[i].get("employee_ids"))
        return {"camiones": len(vehiculos), "camiones_sin_chofer": sin_chofer, "remolques_sin_chofer": remolques,
                "choferes_sin_camion": sin_camion, "choferes_varios_camiones": varios,
                "conductores": len(por_conductor), "conductores_sin_ficha": sin_ficha}

    def _major(self) -> int:
        if self._major_cache is None:
            self._major_cache = int(self._rpc("common", "version", [])["server_version_info"][0])
        return self._major_cache

    def post_note(self, task_id: int, html_body: str) -> None:
        """Nota interna (sin avisar a seguidores) en la tarea."""
        kwargs = {"body": html_body, "message_type": "comment", "subtype_xmlid": "mail.mt_note"}
        if self._major() >= 18:
            # Odoo 18 escapa el cuerpo que llega por RPC (se vería el HTML escrito); hay que declararlo como HTML.
            kwargs["body_is_html"] = True
        self._call(TASK_MODEL, "message_post", [[int(task_id)]], kwargs)

    def print_order(self, task_id: int, company_id: int) -> dict:
        """Imprime la orden de transporte (Odoo crea un adjunto nuevo en la tarea) y devuelve ese adjunto."""
        fail = AppError("No se ha podido generar la orden de transporte. Inténtalo de nuevo.", 502, "pdf_fallo")
        try:
            r = self._http.post(f"{self.s.odoo_url}/web/session/authenticate", json={
                "jsonrpc": "2.0", "method": "call",
                "params": {"db": self.s.odoo_db, "login": self.s.odoo_user, "password": self.s.odoo_web_password}})
            res = r.json().get("result") or {}
            if not res.get("uid"):
                log.warning("print_order tarea=%s: la sesión web no se abrió (¿contraseña web, 2FA o clave API en lugar de contraseña?)", task_id)
                raise fail
            r = self._http.get(f"{self.s.odoo_url}/report/pdf/{REPORT_NAME}/{int(task_id)}",
                               params={"context": json.dumps({"allowed_company_ids": [int(company_id)]})}, timeout=90)
        except httpx.HTTPError as e:
            log.warning("print_order tarea=%s: error de red (%s)", task_id, type(e).__name__)
            raise fail
        if r.status_code != 200 or not r.content.startswith(b"%PDF"):
            log.warning("print_order tarea=%s: el informe devolvió HTTP %s (%s); 403 = el usuario no tiene permiso para imprimirlo",
                        task_id, r.status_code, r.headers.get("content-type"))
            raise fail
        task = self.read_task(task_id)
        att_ref = task and task.get("tms_transport_order_attachment_id")
        att = att_ref and self.read_attachment(att_ref[0])
        if not att:
            log.warning("print_order tarea=%s: se imprimió pero la tarea no tiene orden de transporte nueva", task_id)
            raise fail
        return att

    def check_web_login(self) -> bool:
        """Solo comprueba si las credenciales sirven para abrir una sesión web (lo que hace falta para imprimir). No imprime nada."""
        try:
            r = self._http.post(f"{self.s.odoo_url}/web/session/authenticate", json={
                "jsonrpc": "2.0", "method": "call",
                "params": {"db": self.s.odoo_db, "login": self.s.odoo_user, "password": self.s.odoo_web_password}})
            return bool((r.json().get("result") or {}).get("uid"))
        except (httpx.HTTPError, ValueError):
            return False

    def get_pdf(self, attachment_id: int, token: str) -> bytes | None:
        """Descarga el PDF con el access_token del adjunto (sin sesión: si el token no vale, Odoo lo rechaza)."""
        if not token:
            return None
        try:
            r = self._anon.get(f"{self.s.odoo_url}/web/content/{int(attachment_id)}",
                               params={"access_token": token, "download": "true"})
        except httpx.HTTPError:
            raise AppError("No hay conexión. Inténtalo de nuevo.", 503, "sin_conexion")
        return r.content if r.status_code == 200 and r.content.startswith(b"%PDF") else None

    def goods_name(self, goods_id: int) -> str | None:
        rows = self._call(GOODS_MODEL, "read", [[goods_id]], {"fields": ["name"]})
        return rows[0]["name"] if rows else None

    def check_permissions(self) -> list[tuple[str, str, bool, bool]]:
        """(modelo, operación, esperado, real). Solo consulta los derechos del usuario; no modifica nada."""
        return [(m, op, expected, bool(self._call(m, "check_access_rights", [op], {"raise_exception": False})))
                for m, op, expected in EXPECTED_PERMISSIONS]

    def find_report(self) -> list[dict]:
        """Diagnóstico: comprueba que existe el informe de la orden de transporte."""
        return self._call("ir.actions.report", "search_read", [[["report_name", "=", REPORT_NAME]]], {"fields": ["report_name", "model", "report_type"]})

    def server_version(self) -> str:
        return self._rpc("common", "version", [])["server_version"]

    def list_companies(self) -> list[dict]:
        return self._call("res.company", "search_read", [[]], {"fields": ["name"]})

    def describe_fields(self, model: str, filters: list[str]) -> dict:
        """Solo diagnóstico: lista campos (nombre, tipo, etiqueta) cuyo nombre contenga alguno de los filtros."""
        if model not in (TASK_MODEL, PACKAGE_MODEL):
            raise PermissionError(model)
        info = self._call(model, "fields_get", [], {"attributes": ["type", "string", "selection"]})
        return {k: v for k, v in info.items() if any(f in k for f in filters)}
