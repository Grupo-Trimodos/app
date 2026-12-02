"""Da de alta en la app, con código y PIN, al personal de almacén que está en Odoo y aún no tiene cuenta.

Uso (en tu ordenador, con el .env.local de producción; Odoo solo se LEE):
    .venv/bin/python -X utf8 -m scripts.alta_almacen            # solo enseña qué haría, no crea nada
    .venv/bin/python -X utf8 -m scripts.alta_almacen --crear    # crea las cuentas

Para cada ficha activa de Odoo con puesto «Operario de Almacén» o «Encargado de Almacén» (o los de --puesto):
  · si ya hay una persona en la app enlazada a esa ficha, se salta;
  · código de acceso = su «Credencial» de Odoo; si no tiene, «A» + el número de la ficha (p. ej. A394);
  · PIN de 6 cifras al azar;
  · la cuenta queda activa, enlazada a su ficha de Odoo (así sus fichajes van a su ficha) y con el perfil que da su
    puesto en Administración → Perfiles por organigrama (Operario, Almacén…).
Los códigos y PIN se guardan SOLO en tu ordenador, en «altas-almacen-<fecha>.csv» (no se sube a git: .gitignore), para
imprimirlos y dárselos a cada uno. No se enseñan en pantalla.
"""
import argparse
import csv
from datetime import datetime
import os
import re
import secrets
import sys

import httpx

from servicios import auth
from servicios.config import get_settings
from servicios.odoo_client import OdooClient

PUESTOS = ["Operario de Almacén", "Encargado de Almacén"]
DOMINIO_PIN = "pin.grupotrimodos.com"          # el mismo que src/lib/pin.ts
CODIGO_RE = re.compile(r"^[A-Za-z0-9]{3,20}$")   # el mismo que src/lib/pin.ts


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--crear", action="store_true", help="crear de verdad (sin esto solo enseña qué haría)")
    parser.add_argument("--puesto", action="append", help="puesto de Odoo (se puede repetir); por defecto, los de almacén")
    args = parser.parse_args()

    s = get_settings()
    if s.mode != "real":
        sys.exit("Pon ODOO_MODE=real en el .env para leer las fichas de Odoo.")
    url, _ = auth._supabase()
    clave = (os.environ.get("SUPABASE_SECRET_KEY") or "").strip()
    if not url or not clave:
        sys.exit("Faltan NEXT_PUBLIC_SUPABASE_URL y SUPABASE_SECRET_KEY en el .env.local.")
    cab = {"apikey": clave, "Content-Type": "application/json"}
    http = httpx.Client(timeout=20, headers=cab)

    def rest(metodo, ruta, **kw):
        r = http.request(metodo, f"{url}/rest/v1/{ruta}", **kw)
        if r.status_code >= 300:
            raise SystemExit(f"Supabase ha rechazado {metodo} {ruta.split('?')[0]}: {r.status_code} {r.text[:200]}")
        return r.json() if r.text else None

    fichas = OdooClient(s).empleados_por_puesto(args.puesto or PUESTOS)
    usuarios = rest("GET", "usuarios?select=id,nombre,codigo,odoo_employee_id")
    enlazadas = {u["odoo_employee_id"] for u in usuarios if u["odoo_employee_id"]}
    codigos = {(u["codigo"] or "").upper() for u in usuarios}
    perfiles = {p["nombre"]: p["id"] for p in rest("GET", "perfiles?select=id,nombre")}
    puesto_perfil = {p["puesto"]: p["perfil_id"] for p in rest("GET", "puestos_perfil?select=puesto,perfil_id")}

    altas, saltadas = [], []
    for f in fichas:
        codigo = (f["credencial"] or f"A{f['empleado_id']}").upper()
        perfil = puesto_perfil.get((f["puesto"] or "").strip().lower()) or perfiles.get("Operario")
        if f["empleado_id"] in enlazadas:
            saltadas.append((f, "ya tiene cuenta en la app"))
        elif not CODIGO_RE.match(codigo):
            saltadas.append((f, f"su credencial «{codigo}» no vale como código (3 a 20 letras o números)"))
        elif codigo in codigos:
            saltadas.append((f, f"el código {codigo} ya lo usa otra cuenta"))
        else:
            altas.append({**f, "codigo": codigo, "perfil_id": perfil})
            codigos.add(codigo)

    nombre_perfil = {v: k for k, v in perfiles.items()}
    print(f"Fichas de Odoo: {len(fichas)} · para dar de alta: {len(altas)} · se saltan: {len(saltadas)}\n")
    for a in altas:
        origen = "credencial de Odoo" if a["credencial"] else "sin credencial: A + n.º de ficha"
        print(f"  ALTA   {a['nombre'][:40]:40} código {a['codigo']:10} ({origen}) · perfil {nombre_perfil.get(a['perfil_id'], '?')}")
    for f, motivo in saltadas:
        print(f"  SALTA  {f['nombre'][:40]:40} {motivo}")
    if not args.crear:
        print("\nNo se ha creado nada. Para crearlas: añade --crear.")
        return

    archivo = f"altas-almacen-{datetime.now():%Y%m%d-%H%M}.csv"
    hechas = 0
    with open(archivo, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(["nombre", "código", "PIN", "perfil", "departamento"])
        for a in altas:
            pin = f"{secrets.randbelow(10**6):06d}"
            r = http.post(f"{url}/auth/v1/admin/users", json={
                "email": f"{a['codigo'].lower()}@{DOMINIO_PIN}", "password": pin, "email_confirm": True,
                "user_metadata": {"full_name": a["nombre"]}})
            if r.status_code >= 300:
                print(f"  ERROR  {a['nombre']}: no se ha podido crear la cuenta ({r.status_code}). Sigue con las demás.")
                continue
            uid = r.json()["id"]
            try:
                rest("PATCH", f"usuarios?id=eq.{uid}", json={"nombre": a["nombre"], "codigo": a["codigo"], "activo": True,
                                                            "odoo_employee_id": a["empleado_id"]})
                rest("POST", "usuario_perfil", json={"usuario_id": uid, "perfil_id": a["perfil_id"], "centro_id": None})
            except SystemExit as e:
                # Nunca una cuenta a medias: se borra la de acceso y se puede volver a lanzar.
                http.delete(f"{url}/auth/v1/admin/users/{uid}")
                print(f"  ERROR  {a['nombre']}: {e}. No se ha guardado nada de esta persona.")
                continue
            w.writerow([a["nombre"], a["codigo"], pin, nombre_perfil.get(a["perfil_id"], ""), a["departamento"]])
            hechas += 1
            print(f"  CREADA {a['nombre']}")
    print(f"\n{hechas} cuentas creadas. Códigos y PIN en {archivo} (solo en este ordenador: imprímelo y bórralo).")


if __name__ == "__main__":
    main()
