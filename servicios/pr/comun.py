"""Piezas comunes de las automatizaciones de almacén y oficina (traídas de la app antigua, pr_api): archivos que manda el
móvil en base64 y tablas HTML de los correos."""
from __future__ import annotations

import base64
import binascii
import html

from pydantic import BaseModel, Field

from ..errors import AppError

MAX_BYTES = 4_000_000  # Vercel admite cuerpos de 4,5 MB: el móvil reduce la foto antes de enviarla


class Archivo(BaseModel):
    archivo_b64: str = Field(max_length=6_000_000)
    tipo: str = Field(max_length=100)   # el Excel (.xlsx) tiene un tipo largo


def _bytes(a: Archivo) -> tuple[bytes, str]:
    try:
        datos = base64.b64decode(a.archivo_b64.split(",")[-1], validate=True)
    except (binascii.Error, ValueError):
        raise AppError("El archivo no ha llegado bien. Vuelve a intentarlo.", 400, "archivo_invalido")
    if not datos or len(datos) > MAX_BYTES:
        raise AppError("El archivo es demasiado grande. Haz la foto de nuevo.", 400, "archivo_grande")
    return datos, a.tipo


LETRA = "font:11pt Calibri,Arial"


class Enlace(tuple):
    """Celda con enlace: Enlace((texto, url))."""


def _celda(v) -> str:
    if isinstance(v, Enlace):
        texto, url = v
        texto = html.escape(str(texto if texto not in (None, "") else "ver"))
        return f"<a href='{html.escape(url)}' style='color:#1F4E79'>{texto}</a>" if url else texto
    return html.escape(str(v if v is not None else ""))


def tabla_html(cab: list[str], filas: list[list]) -> str:
    th = "".join(f"<th style='padding:4px 8px;background:#1F4E79;color:#fff;text-align:left'>{html.escape(c)}</th>" for c in cab)
    tr = "".join("<tr>" + "".join(f"<td style='padding:3px 8px;border-bottom:1px solid #ddd'>{_celda(v)}</td>"
                                  for v in f) + "</tr>" for f in filas)
    return f"<table style='border-collapse:collapse;font:10pt Calibri,Arial'><tr>{th}</tr>{tr}</table>" if filas else f"<p style='{LETRA}'>Ninguno.</p>"


def boton(texto: str, url: str) -> str:
    if not url:
        return ""
    return (f"<a href='{html.escape(url)}' style='display:inline-block;margin:0 8px 8px 0;padding:8px 16px;background:#1F4E79;"
            f"color:#fff;text-decoration:none;border-radius:4px;font:bold 10pt Calibri,Arial'>{html.escape(texto)}</a>")

