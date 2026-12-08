"""Cliente de la API REST de AppFlowy Cloud usado por el Portal Unico."""
import hashlib
import uuid
import json
import os
import time

import httpx

AF_INTERNAL = os.environ.get("AF_INTERNAL", "http://localhost:8080").rstrip("/")
AF_PUBLIC = os.environ.get("AF_PUBLIC", "http://localhost:8080").rstrip("/")
AF_EMAIL = os.environ.get("AF_EMAIL", "despacho@tribunal.lucern")
AF_PASSWORD = os.environ.get("AF_PASSWORD", "Lucern2026!")

ESPACIO = "Juzgado Tercero Civil"
COLORES = ["Purple", "Blue", "Green", "Yellow", "Orange", "Pink", "Aqua", "Lime"]


class AppFlowyError(Exception):
    pass


class AppFlowy:
    def __init__(self):
        self._sesion = None  # respuesta completa de GoTrue (access_token, refresh_token, ...)
        self._exp = 0
        self.http = httpx.Client(base_url=AF_INTERNAL, timeout=90)

    # ---------------- autenticacion ----------------
    def sesion(self):
        """Devuelve la sesion de GoTrue del despacho (se usa tambien para el SSO del navegador)."""
        if self._sesion and time.time() < self._exp - 120:
            return self._sesion
        r = self.http.post("/gotrue/token", params={"grant_type": "password"},
                           json={"email": AF_EMAIL, "password": AF_PASSWORD})
        if r.status_code == 400 and "Invalid login" in r.text:
            # Primera ejecucion: se crea la cuenta del despacho en GoTrue
            self.http.post("/gotrue/signup", json={"email": AF_EMAIL, "password": AF_PASSWORD,
                                                    "data": {"name": "Juzgado Tercero Civil"}})
            r = self.http.post("/gotrue/token", params={"grant_type": "password"},
                               json={"email": AF_EMAIL, "password": AF_PASSWORD})
        if r.status_code != 200:
            raise AppFlowyError(f"No se pudo iniciar sesión en AppFlowy: {r.text[:200]}")
        s = r.json()
        self.http.get(f"/api/user/verify/{s['access_token']}")  # crea el usuario/espacio si es nuevo
        self._sesion = s
        self._exp = s.get("expires_at") or (time.time() + s.get("expires_in", 3600))
        return s

    def _h(self):
        return {"Authorization": "Bearer " + self.sesion()["access_token"]}

    def _req(self, metodo, ruta, **kw):
        r = self.http.request(metodo, ruta, headers=self._h(), **kw)
        try:
            data = r.json()
        except ValueError:
            raise AppFlowyError(f"{metodo} {ruta}: HTTP {r.status_code} {r.text[:200]}")
        if r.status_code >= 400 or data.get("code", 0) != 0:
            raise AppFlowyError(f"{metodo} {ruta}: {data.get('message', r.text[:200])}")
        return data.get("data")

    def salud(self):
        r = self.http.get("/api/health", timeout=5)
        return r.status_code == 200

    # ---------------- espacio de trabajo y carpetas ----------------
    def workspace_id(self):
        return self._req("GET", "/api/workspace")[0]["workspace_id"]

    def carpeta(self, ws, root=None, depth=4):
        params = {"depth": depth}
        if root:
            params["root_view_id"] = root
        return self._req("GET", f"/api/workspace/{ws}/folder", params=params)

    def buscar_hijo(self, nodo, nombre):
        for c in nodo.get("children", []):
            if c.get("name") == nombre:
                return c
        return None

    def crear_espacio(self, ws, nombre, color="0xFF3B6EF0"):
        return self._req("POST", f"/api/workspace/{ws}/space", json={
            "space_permission": 0, "name": nombre, "space_icon": "interface_essential/home-3",
            "space_icon_color": color})["view_id"]

    def crear_pagina(self, ws, padre, layout, nombre, page_data=None):
        cuerpo = {"parent_view_id": padre, "layout": layout, "name": nombre}
        if page_data:
            cuerpo["page_data"] = page_data
        return self._req("POST", f"/api/workspace/{ws}/page-view", json=cuerpo)

    def agregar_vista(self, ws, view_id, layout, nombre, database_id):
        return self._req("POST", f"/api/workspace/{ws}/page-view/{view_id}/database-view",
                         json={"layout": layout, "name": nombre, "parent_view_id": view_id,
                               "database_id": database_id, "embedded": False})

    def renombrar(self, ws, view_id, nombre):
        return self._req("POST", f"/api/workspace/{ws}/page-view/{view_id}/update-name", json={"name": nombre})

    def mover(self, ws, view_id, nuevo_padre):
        return self._req("POST", f"/api/workspace/{ws}/page-view/{view_id}/move",
                         json={"new_parent_view_id": nuevo_padre, "prev_view_id": None})

    def a_papelera(self, ws, view_id):
        return self._req("POST", f"/api/workspace/{ws}/page-view/{view_id}/move-to-trash", json={})

    def duplicar(self, ws, view_id, sufijo):
        return self._req("POST", f"/api/workspace/{ws}/page-view/{view_id}/duplicate", json={"suffix": sufijo})

    def agregar_bloques(self, ws, view_id, bloques):
        return self._req("POST", f"/api/workspace/{ws}/page-view/{view_id}/append-block", json={"blocks": bloques})

    # ---------------- bases de datos ----------------
    def campos(self, ws, db):
        return self._req("GET", f"/api/workspace/{ws}/database/{db}/fields")

    def agregar_campo(self, ws, db, nombre, tipo, opciones=None, type_option=None):
        cuerpo = {"name": nombre, "field_type": tipo}
        if opciones is not None:
            cuerpo["type_option_data"] = {"content": json.dumps({
                "options": [{"id": f"o{i}", "name": o, "color": COLORES[i % len(COLORES)]} for i, o in enumerate(opciones)],
                "disable_color": False})}
        elif type_option is not None:
            cuerpo["type_option_data"] = type_option
        return self._req("POST", f"/api/workspace/{ws}/database/{db}/fields", json=cuerpo)

    @staticmethod
    def clave_valida(ws, db, clave):
        """AppFlowy deriva el ID de la fila con SHA-256(ws+db+clave). La app web solo abre filas cuyo ID es un
        UUID valido (version 1-8, variante RFC 4122), asi que se busca el primer sufijo que lo cumpla."""
        for n in range(200):
            k = clave if n == 0 else f"{clave}#{n}"
            h = hashlib.sha256(uuid.UUID(str(ws)).bytes + uuid.UUID(str(db)).bytes + k.encode()).digest()
            if 1 <= (h[6] >> 4) <= 8 and (h[8] >> 6) == 2:
                return k
        return clave

    def upsert_fila(self, ws, db, clave, celdas, documento=None):
        """Crea o actualiza una fila. 'clave' genera siempre el mismo ID de fila (idempotente)."""
        cuerpo = {"pre_hash": self.clave_valida(ws, db, clave), "cells": celdas}
        if documento:
            cuerpo["document"] = documento
        return self._req("PUT", f"/api/workspace/{ws}/database/{db}/row", json=cuerpo)

    def ids_filas(self, ws, db):
        return [f["id"] for f in self._req("GET", f"/api/workspace/{ws}/database/{db}/row")]

    def filas(self, ws, db, ids=None):
        ids = ids or self.ids_filas(ws, db)
        res = []
        for i in range(0, len(ids), 50):
            res += self._req("GET", f"/api/workspace/{ws}/database/{db}/row/detail",
                             params={"ids": ",".join(ids[i:i + 50])})
        return res

    # ---------------- enlaces publicos ----------------
    @staticmethod
    def url_vista(ws, view_id, fila=None):
        url = f"{AF_PUBLIC}/app/{ws}/{view_id}"
        return url + (f"?r={fila}" if fila else "")


def doc(*bloques):
    """Arma el JSON de un documento de AppFlowy a partir de tuplas (tipo, texto)."""
    hijos = []
    for tipo, texto in bloques:
        if tipo.startswith("h"):
            hijos.append({"type": "heading", "data": {"level": int(tipo[1]), "delta": [{"insert": texto}]}})
        elif tipo == "li":
            hijos.append({"type": "bulleted_list", "data": {"delta": [{"insert": texto}]}})
        elif tipo == "todo":
            hijos.append({"type": "todo_list", "data": {"checked": False, "delta": [{"insert": texto}]}})
        elif tipo == "quote":
            hijos.append({"type": "quote", "data": {"delta": [{"insert": texto}]}})
        else:
            hijos.append({"type": "paragraph", "data": {"delta": [{"insert": texto}]}})
    return {"type": "page", "children": hijos}
