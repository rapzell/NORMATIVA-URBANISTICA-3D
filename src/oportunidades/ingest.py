"""Ingesta de locales comerciales/oficinas desde OpenStreetMap.

Usa Overpass (mismo patrón que ``subzones_service``): una consulta por
municipio que trae nodos y vías con etiquetas de actividad comercial —
la unidad real de conversión a vivienda es el *local*, no el edificio,
así que los nodos ``shop=*``/``office=*`` dentro de un edificio también
son candidatos (con superficie por verificar).
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

_OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]

# Etiquetas OSM que identifican actividad de planta baja convertible.
_AMENITY_COMERCIAL = (
    "restaurant|cafe|bar|pub|fast_food|pharmacy|bank|dentist|clinic|"
    "doctors|veterinary|driving_school|music_school|language_school|"
    "studio|coworking_space|marketplace|internet_cafe|arts_centre"
)


def _fetch_overpass(query: str, retries: int = 3) -> dict:
    last_error: Exception | None = None
    for intento in range(retries):
        def _fetch(url: str):
            req = Request(
                url,
                data=urlencode({"data": query}).encode("utf-8"),
                headers={
                    "User-Agent": "NormativaGalicia/1.0",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                method="POST",
            )
            with urlopen(req, timeout=120) as resp:
                return json.loads(
                    resp.read().decode("utf-8", errors="replace"))

        pool = ThreadPoolExecutor(max_workers=len(_OVERPASS_URLS))
        futures = [pool.submit(_fetch, url) for url in _OVERPASS_URLS]
        try:
            for future in as_completed(futures):
                try:
                    return future.result()
                except (HTTPError, URLError, TimeoutError,
                        ValueError) as e:
                    last_error = e
        finally:
            for future in futures:
                future.cancel()
            pool.shutdown(wait=False, cancel_futures=True)
        import time as _time
        _time.sleep(3 * (intento + 1))
    raise RuntimeError(f"Overpass no disponible: {last_error}")


def fetch_locales_osm(south: float, west: float,
                      north: float, east: float) -> list[dict[str, Any]]:
    """Locales/oficinas en un bbox → elementos OSM con centro y tags.

    Devuelve elementos ``{osm_type, osm_id, lon, lat, tags, geometry?}``.
    Las vías llevan ``geometry`` (lista de nodos lon/lat) para el
    cálculo de superficie de huella.
    """
    bbox = f"({south},{west},{north},{east})"
    # Sub-consultas ligeras: una sola con regex + geom agota el
    # timeout de Overpass; cada parte corre con reintentos.
    partes = [
        f"node['shop']{bbox};way['shop']{bbox};"
        f"node['office']{bbox};way['office']{bbox};",
        f"node['amenity'~'^({_AMENITY_COMERCIAL})$']{bbox};"
        f"way['amenity'~'^({_AMENITY_COMERCIAL})$']{bbox};",
        f"way['building'~'^(commercial|retail|office)$']{bbox};",
    ]
    elementos: list[dict] = []
    for parte in partes:
        query = f"[out:json][timeout:60];({parte});out geom center;"
        raw = _fetch_overpass(query)
        elementos += raw.get("elements") or []
    out: list[dict[str, Any]] = []
    vistos: set[tuple] = set()
    for el in elementos:
        key = (el.get("type"), el.get("id"))
        if key in vistos:
            continue
        vistos.add(key)
        tags = el.get("tags") or {}
        if el.get("type") == "way":
            center = el.get("center") or {}
            lon, lat = center.get("lon"), center.get("lat")
            geom = [
                [g.get("lon"), g.get("lat")]
                for g in (el.get("geometry") or [])
                if g.get("lon") is not None
            ]
        else:
            lon, lat = el.get("lon"), el.get("lat")
            geom = None
        if lon is None or lat is None:
            continue
        out.append({
            "osm_type": el.get("type"),
            "osm_id": el.get("id"),
            "lon": lon, "lat": lat,
            "tags": tags,
            "geometry": geom,
        })
    return out


def fetch_viales_osm(south: float, west: float,
                     north: float, east: float) -> list[list[list[float]]]:
    """Trazas de viales urbanos en un bbox → listas de [lon, lat].

    Sirve para medir la distancia del local a la calle (proxy de
    fachada/ventilación — un local a >30 m del vial suele ser interior
    de manzana o patio).
    """
    bbox = f"({south},{west},{north},{east})"
    vias = (
        "primary|primary_link|secondary|secondary_link|tertiary|"
        "tertiary_link|residential|living_street|pedestrian|"
        "unclassified|service"
    )
    query = (
        "[out:json][timeout:60];"
        f"way['highway'~'^({vias})$']{bbox};"
        "out geom;"
    )
    raw = _fetch_overpass(query)
    out = []
    for el in raw.get("elements") or []:
        if el.get("type") != "way":
            continue
        pts = [
            [g.get("lon"), g.get("lat")]
            for g in (el.get("geometry") or [])
            if g.get("lon") is not None
        ]
        if len(pts) >= 2:
            out.append(pts)
    return out
