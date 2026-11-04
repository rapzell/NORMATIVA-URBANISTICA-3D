"""Precalcula los candidatos local→vivienda por municipio.

Uso:
    venv\\Scripts\\python.exe scripts\\build_oportunidades.py [municipio ...]

Descarga locales OSM + viales, cruza con la capa oficial de ordenanzas
(STRtree local, como el mapa), con la caché de edificios (altura
contexto) y con el PE-1/dotaciones; escribe
``datos/cache/oportunidades/{muni}_candidatos.geojson`` para subirlo al
dataset HF. Nada de esto corre en Render — allí solo se lee el fichero.
"""
from __future__ import annotations

import json
import os
import sys
import time
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pyproj import Transformer
from shapely.geometry import LineString, Point, Polygon, mapping, shape
from shapely.ops import transform as shp_transform
from shapely.strtree import STRtree

from src.oportunidades.ingest import fetch_locales_osm, fetch_viales_osm
from src.oportunidades.scoring import score_local
from src.subzones_service import MUNICIPIO_CENTERS, find_subzone_for_point, _normalize

_TO_25829 = Transformer.from_crs("EPSG:4326", "EPSG:25829", always_xy=True).transform
_OUT = os.path.join("datos", "cache", "oportunidades")

# Ordenanzas cuyo uso típico admite residencial (convención transparente;
# no es una interpretación normativa — marca el contexto del local).
_RESI_PREFIJOS = ("U", "SRP", "NZ_", "ORD", "U_")


def _area_m2(geom: list[list[float]] | None) -> float | None:
    if not geom or len(geom) < 3:
        return None
    try:
        poly = Polygon(geom)
        if not poly.is_valid:
            poly = poly.buffer(0)
        return shp_transform(_TO_25829, poly).area
    except Exception:
        return None


def _permite_residencial(muni_norm: str, sub: dict | None) -> bool | None:
    """Convención: ordenanza urbana residencial/mixta → True;
    dotacional/equipamiento → False; sin resolver → None."""
    if not sub or sub.get("normative_status") != "official":
        return None
    cod = str(sub.get("subzona") or sub.get("ordenanza") or "").upper()
    if not cod:
        return None
    if cod.startswith(("DOT", "EQUIP", "SGE", "SGP", "SSPP")):
        return False
    return cod.startswith(_RESI_PREFIJOS) or "U" in cod[:3]


def _huella_contenedora(build_tree, build_geoms, lon: float,
                        lat: float):
    """(superficie_m2, altura) del edificio cacheado que contiene el
    punto — para nodos shop/office sin geometría propia: la huella
    del edificio es la mejor aproximación del local (estimada)."""
    if build_tree is None:
        return None, None
    p = Point(lon, lat)
    try:
        for idx in build_tree.query(p, predicate="intersects"):
            g = build_geoms[idx]
            if g.contains(p):
                try:
                    area = shp_transform(_TO_25829, g).area
                except Exception:
                    area = None
                return area, None
    except Exception:
        pass
    return None, None


def _altura_edificio_cercana(build_tree, build_props,
                             lon: float, lat: float,
                             max_m: float = 15.0) -> float | None:
    """Altura medida del edificio cacheado más próximo (contexto)."""
    if build_tree is None:
        return None
    p = Point(lon, lat)
    try:
        idx = build_tree.nearest(p)
        dist_deg = float(p.distance(build_tree.geometries[idx]))
        # ~111 km/º lat; aproximación suficiente a estas escalas
        if dist_deg * 111_000 <= max_m:
            return build_props[idx].get("altura_medida_m") \
                or build_props[idx].get("height")
    except Exception:
        return None
    return None


def _load_build_tree(muni_file: str):
    """(STRtree, geoms, props) de la caché de edificios."""
    path = os.path.join("datos", "cache", "osm_buildings",
                        f"{muni_file}_500_v16.json")
    if not os.path.exists(path):
        return None, [], []
    try:
        gj = json.load(open(path, encoding="utf-8"))
        geoms, props = [], []
        for f in gj.get("features") or []:
            try:
                geoms.append(shape(f["geometry"]))
                props.append(f.get("properties") or {})
            except Exception:
                continue
        return (STRtree(geoms) if geoms else None), geoms, props
    except Exception:
        return None, [], []


def build_municipio(muni: str) -> dict[str, Any]:
    muni_norm = _normalize(muni)
    cfg = MUNICIPIO_CENTERS.get(muni_norm)
    if not cfg:
        print(f"[oportunidades] sin centro conocido para {muni}")
        return {}
    lon, lat = cfg["center"]
    qd = float(cfg.get("delta") or 0.02) * 0.22
    s, w, n, e = lat - qd, lon - qd, lat + qd, lon + qd
    print(f"[oportunidades] {muni}: bbox {s:.4f},{w:.4f}..{n:.4f},{e:.4f}")

    locales = fetch_locales_osm(s, w, n, e)
    print(f"[oportunidades] {muni}: {len(locales)} candidatos OSM")
    if not locales:
        return {}

    viales = fetch_viales_osm(s, w, n, e)
    via_geoms = []
    for pts in viales:
        try:
            via_geoms.append(shp_transform(_TO_25829, LineString(pts)))
        except Exception:
            continue
    via_tree = STRtree(via_geoms) if via_geoms else None

    muni_file = _normalize(muni).replace(" ", "_")
    if muni_file == "santiago":
        muni_file = "santiago_de_compostela"
    if muni_file == "coruna":
        muni_file = "a_coruna"
    build_tree, build_geoms, build_props = _load_build_tree(muni_file)

    pe1_fn = None
    if "santiago" in muni_norm:
        try:
            from src.ambitos_service import pe1_en_punto
            pe1_fn = pe1_en_punto
        except Exception:
            pass
    dot_fn = None
    try:
        from src.ambitos_service import dotacion_en_punto
        dot_fn = dotacion_en_punto
    except Exception:
        pass

    features = []
    t0 = time.time()
    for i, el in enumerate(locales):
        elon, elat = el["lon"], el["lat"]
        sup = _area_m2(el.get("geometry"))
        if sup is None:
            # Nodo shop/office sin geometría: la huella del edificio
            # contenedor es la mejor aproximación del local.
            sup, _ = _huella_contenedora(build_tree, build_geoms,
                                         elon, elat)
        dist_vial = None
        if via_tree is not None:
            try:
                p_m = shp_transform(_TO_25829, Point(elon, elat))
                dist_vial = float(p_m.distance(
                    via_tree.geometries[via_tree.nearest(p_m)]))
            except Exception:
                pass
        sub = None
        try:
            sub = find_subzone_for_point(elon, elat, muni)
        except Exception:
            pass
        pe1 = None
        if pe1_fn:
            try:
                r = pe1_fn(elon, elat)
                pe1 = (r or {}).get("califica")
            except Exception:
                pass
        dot = None
        if dot_fn:
            try:
                r = dot_fn(elon, elat)
                dot = (r or {}).get("dotacion") if isinstance(r, dict) \
                    else (r if isinstance(r, str) else None)
            except Exception:
                pass

        props = score_local(
            el,
            superficie_huella_m2=sup,
            distancia_vial_m=dist_vial,
            ordenanza=(sub or {}).get("subzona") or (sub or {}).get("ordenanza"),
            permite_residencial=_permite_residencial(muni_norm, sub),
            dotacion=dot,
            pe1_califica=pe1,
            altura_edificio_m=_altura_edificio_cercana(
                build_tree, build_props, elon, elat),
        )
        if el.get("geometry") and len(el["geometry"]) >= 3:
            geom = {"type": "Polygon", "coordinates": [el["geometry"]]}
        else:
            geom = {"type": "Point", "coordinates": [elon, elat]}
        features.append({"type": "Feature", "geometry": geom,
                         "properties": props})
        if (i + 1) % 100 == 0:
            print(f"  {i + 1}/{len(locales)} ({time.time() - t0:.0f}s)")

    viables = sum(1 for f in features
                  if f["properties"]["semaforo"] == "viable")
    verificar = sum(1 for f in features
                    if f["properties"]["semaforo"] == "verificar")
    meta = {
        "municipio": muni,
        "generado": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "total_candidatos": len(features),
        "viables": viables, "verificar": verificar,
        "fuentes": "OpenStreetMap (locales/viales) + capa oficial de "
                   "ordenanzas + caché edificios + PE-1/dotaciones",
        "aviso": "La superficie es huella OSM estimada (coef. 0,85); "
                 "la altura libre interior requiere visita — no es "
                 "medible con LiDAR. Verificar siempre en Catastro.",
    }
    return {"type": "FeatureCollection", "meta": meta,
            "features": features}


def main() -> int:
    muns = sys.argv[1:] or ["Vigo", "A Coruña", "Santiago de Compostela"]
    os.makedirs(_OUT, exist_ok=True)
    for m in muns:
        try:
            data = build_municipio(m)
        except Exception as exc:
            print(f"[oportunidades] {m}: ERROR {exc}")
            continue
        if not data:
            continue
        muni_file = _normalize(m).replace(" ", "_")
        if muni_file == "santiago":
            muni_file = "santiago_de_compostela"
        if muni_file == "coruna":
            muni_file = "a_coruna"
        path = os.path.join(_OUT, f"{muni_file}_candidatos.geojson")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        m = data["meta"]
        print(f"[oportunidades] {m['municipio']}: {m['total_candidatos']} "
              f"candidatos ({m['viables']} viables, "
              f"{m['verificar']} por verificar) → {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
