"""Servicio de lectura de candidatos precalculados.

Los GeoJSON se generan en local con
``scripts/build_oportunidades.py`` y viajan en el dataset HF — el
servidor solo los carga, filtra y sirve (sin geopandas ni ETL en
Render free).
"""
from __future__ import annotations

import json
import os
from typing import Any

_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "..", "datos", "cache", "oportunidades",
)
_DIR = os.path.normpath(_DIR)

# Alias municipio → nombre canónico de fichero (misma convención que
# la caché de edificios: 'Santiago' y 'Santiago de Compostela' deben
# resolver al mismo fichero).
_ALIASES = {
    "coruna": "a coruna",
    "a coruña": "a coruna",
    "santiago": "santiago de compostela",
    "vigo": "vigo",
    "pontevedra": "pontevedra",
    "ourense": "ourense",
    "lugo": "lugo",
    "ferrol": "ferrol",
}

_CACHE: dict[str, dict[str, Any]] = {}


def _canon(municipio: str) -> str:
    m = (municipio or "").strip().lower()
    for a, d in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"),
                 ("ú", "u"), ("ñ", "n"), ("ü", "u")):
        m = m.replace(a, d)
    return _ALIASES.get(m, m)


def _path(muni_key: str) -> str:
    safe = "".join(c if c.isalnum() or c in "-_" else "_"
                   for c in _canon(muni_key))
    return os.path.join(_DIR, f"{safe}_candidatos.geojson")


def _load(muni_key: str) -> dict[str, Any] | None:
    path = _path(muni_key)
    if path in _CACHE:
        return _CACHE[path]
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("type") == "FeatureCollection":
            _CACHE[path] = data
            return data
    except Exception:
        pass
    _CACHE[path] = None
    return None


def municipios_disponibles() -> list[str]:
    try:
        return sorted(
            f.replace("_candidatos.geojson", "")
            for f in os.listdir(_DIR)
            if f.endswith("_candidatos.geojson"))
    except OSError:
        return []


def buscar_candidatos(municipio: str, *,
                      min_score: int = 40,
                      min_superficie: float | None = None,
                      max_resultados: int = 200) -> dict[str, Any]:
    """Candidatos del municipio filtrados y ordenados por score."""
    data = _load(municipio)
    if data is None:
        return {"available": False,
                "error": "No hay datos de oportunidades precalculados "
                         "para este municipio.",
                "municipios_disponibles": municipios_disponibles()}
    feats = []
    for f in data.get("features") or []:
        p = f.get("properties") or {}
        if (p.get("score") or 0) < min_score:
            continue
        if min_superficie is not None:
            sup = p.get("superficie_util_est_m2")
            if sup is not None and sup < min_superficie:
                continue
        feats.append(f)
    feats.sort(key=lambda f: (f.get("properties") or {}).get("score", 0),
               reverse=True)
    total = len(feats)
    return {
        "available": True,
        "municipio": municipio,
        "total": total,
        "devueltos": min(total, max_resultados),
        "geojson": {
            "type": "FeatureCollection",
            "features": feats[:max_resultados],
        },
        "meta": data.get("meta") or {},
    }
