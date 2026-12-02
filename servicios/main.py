import logging
import mimetypes
from pathlib import Path

from fastapi import Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import service
from .auth import Usuario, requiere_permiso, supabase_configurado
from .config import get_settings
from .errors import AppError
from .mock_odoo import MockOdoo
from .odoo_client import OdooClient

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # sus logs incluyen las URL con access_token
log = logging.getLogger("conductores")

app = FastAPI(title="App de conductores", docs_url=None, redoc_url=None)
_odoo = None


def get_odoo():
    global _odoo
    if _odoo is None:
        s = get_settings()
        _odoo = OdooClient(s) if s.mode == "real" else MockOdoo()
    return _odoo


# Todas las rutas de DECA (salvo /health) exigen la sesión de la app general con el permiso «deca.usar».
require_usuario = requiere_permiso("deca.usar")
access = [Depends(require_usuario)]
Usuario_ = Depends(require_usuario)


class ResolveBody(BaseModel):
    qr_text: str | None = None
    order_name: str | None = None
    company: str | None = None  # "stinsa" o "transargi" (obligatoria con order_name)


class Cambio(BaseModel):
    package_id: int
    goods_id: int | None = None
    number_of_packages: int | None = None
    euro_pallet_qty: int | None = None
    shipping_weight: float | None = None


class UpdateBody(BaseModel):
    task_id: int
    sesion: str
    cambios: list[Cambio]


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    return JSONResponse({"error": "Revisa los datos introducidos.", "codigo": "dato_invalido"}, status_code=400)


@app.exception_handler(AppError)
async def app_error_handler(request: Request, exc: AppError):
    return JSONResponse({"error": exc.message, "codigo": exc.code}, status_code=exc.status)


@app.exception_handler(Exception)
async def unexpected_handler(request: Request, exc: Exception):
    log.exception("Error inesperado")  # sin datos del usuario en el mensaje
    return JSONResponse({"error": "Algo ha fallado. Inténtalo de nuevo.", "codigo": "interno"}, status_code=500)


@app.post("/api/deca/login")
def login(usuario: Usuario = Usuario_):
    return {"ok": True, "nombre": usuario.nombre}


@app.get("/api/deca/health")
def health():
    s = get_settings()
    info = {"ok": True, "modo": s.mode, "dry_run": s.dry_run, "requiere_sesion": supabase_configurado() or s.mode == "real"}
    if s.mode != "real":  # ayuda para probar sin QR físico
        info["qr_prueba"] = "https://www.stinsa.com/web/content/900002?access_token=11111111-aaaa-bbbb-cccc-000000000001&download=true"
    return info


@app.post("/api/deca/resolve-qr", dependencies=access)
def resolve_qr(body: ResolveBody):
    result = service.resolve(get_odoo(), get_settings(), qr_text=body.qr_text, order_name=body.order_name, company=body.company)
    log.info("resolve tarea=%s via=%s", result["tarea"]["id"], "qr" if body.qr_text else "pedido")
    return result


@app.post("/api/deca/update")
def update(body: UpdateBody, usuario: Usuario = Usuario_):
    result = service.update(get_odoo(), get_settings(), body.sesion, body.task_id, [c.model_dump() for c in body.cambios], usuario.nombre)
    log.info("update tarea=%s bultos=%s", body.task_id, result["bultos_modificados"])
    return result


class ReprintBody(BaseModel):
    task_id: int
    sesion: str


@app.post("/api/deca/reprint", dependencies=access)
def reprint(body: ReprintBody):
    result = service.reprint(get_odoo(), get_settings(), body.sesion, body.task_id)
    log.info("reprint tarea=%s", body.task_id)
    return result


@app.get("/api/deca/pdf/{attachment_id}", dependencies=access)
def pdf(attachment_id: int, token: str = Query("", max_length=80)):
    data = get_odoo().get_pdf(attachment_id, token)
    if not data:
        raise AppError("No encontramos el documento. Vuelve a generarlo.", 404, "pdf_no_encontrado")
    return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="orden-{attachment_id}.pdf"'})


@app.get("/api/deca/goods", dependencies=access)
def goods(q: str = Query("", max_length=60)):
    return {"resultados": get_odoo().search_goods(q.strip(), 10)}


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Permissions-Policy"] = "camera=(self), microphone=(), geolocation=()"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"  # nunca guardar datos de órdenes en cachés
    elif request.url.path == "/sw.js":
        response.headers["Cache-Control"] = "no-cache"
    return response


# Fichaje y ausencias (envío a Odoo) y datos de Movildata para chóferes.
from . import chofer, direccion, flota, gasoleo, organizacion, rrhh, sincronizacion  # noqa: E402
from .stock import stock_api  # noqa: E402
from .pr import pr_api  # noqa: E402

rrhh._odoo_factory = get_odoo
app.include_router(rrhh.router)
app.include_router(chofer.router)
app.include_router(flota.router)
app.include_router(organizacion.router)
app.include_router(sincronizacion.router)
app.include_router(direccion.router)
app.include_router(gasoleo.router)   # Automatizaciones: precios del gasóleo del Ministerio
app.include_router(stock_api.router)  # Automatizaciones: Stock del almacén de Burriana (permiso automatizaciones.stock_burriana)
app.include_router(stock_api.correo)  # sus correos entrantes, que manda n8n con su clave (STOCK_CORREO_CLAVE)
app.include_router(pr_api.router)     # Automatizaciones: carga de PR de SAICA (chóferes y oficina)
app.include_router(pr_api.oficina)    # Oficina y Almacén Sevilla (permiso automatizaciones.pr_oficina)
app.include_router(pr_api.n8n)        # resumen de la mañana y resultado de SharePoint: n8n con su clave (PR_AVISOS_CLAVE)


@app.middleware("http")
async def lote_pr(request, call_next):
    """PR: todo lo que una petición sube a SharePoint sin correo sale en UNA llamada a n8n, al terminar la petición."""
    if not request.url.path.startswith("/api/automatizaciones/pr/"):
        return await call_next(request)
    from starlette.concurrency import run_in_threadpool
    pendiente: list[dict] = []
    marca = pr_api._LOTE.set(pendiente)
    try:
        return await call_next(request)
    finally:
        pr_api._LOTE.reset(marca)
        await run_in_threadpool(pr_api.vaciar_lote, pendiente)

# Proceso ARGON (Excel de Carburos → pedidos en Odoo 18). Protegido por su propia clave (ARGON_CLAVE).
from .argon import argon_api  # noqa: E402

app.include_router(argon_api.router)

mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("text/javascript", ".js")
_public = Path(__file__).resolve().parent.parent / "public"
if _public.is_dir():  # en Vercel los estáticos los sirve la plataforma; en local, FastAPI
    app.mount("/", StaticFiles(directory=_public, html=True), name="public")
