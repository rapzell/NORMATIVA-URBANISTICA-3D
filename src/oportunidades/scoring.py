"""Scoring de viabilidad local → vivienda (Decreto 128/2023 + contexto).

Criterios y pesos — todo transparente en ``score_desglose``:

- **Superficie útil estimada** (≤ 35 pts): el decreto exige 40 m²
  útiles; la huella OSM se usa como proxy estimado (coef. 0,85).
  <40 m² → descarte duro.
- **Planta baja** (≤ 20 pts): la conversión tipo es bajo comercial;
  nodos ``shop``/``office``/``amenity`` se asumen en rasante salvo
  tag ``level`` que diga otra cosa.
- **Fachada a vial** (≤ 20 pts): distancia al vial OSM más próximo —
  proxy de ventilación/iluminación natural exigida por la NHV.
  >30 m → interior de manzana, penalización.
- **Ordenanza permite uso residencial** (≤ 15 pts): resolución sobre
  la capa oficial municipal; dotacional/equipamiento penaliza.
- **Condicionantes** (negativos): PE-1 casco histórico, dotación
  oficial → aviso y resta.

La **altura libre interior NO se puntúa**: no es medible sin visita
(el LiDAR da altura de edificio, no de techo). Se lista en
``no_verificables`` como en el checker de habitabilidad.
"""
from __future__ import annotations

from typing import Any

SUPERFICIE_MIN_UTIL = 40.0      # m² — Decreto 128/2023 / NHV
_COEF_UTIL = 0.85               # construida → útil estimada
_DIST_VIAL_BUENA = 15.0
_DIST_VIAL_MAX = 30.0


def _tipo_local(tags: dict) -> str:
    if tags.get("shop"):
        return f"comercio ({tags['shop']})"
    if tags.get("office"):
        return f"oficina ({tags['office']})"
    if tags.get("amenity"):
        return f"{tags['amenity']}"
    if tags.get("building") in ("commercial", "retail", "office"):
        return f"edificio {tags['building']}"
    return "local"


def _en_planta_baja(tags: dict) -> tuple[bool, bool]:
    """(planta_baja, estimado) — level=0/-1 confirma; sin tag se
    asume rasante para shop/office/amenity (estimado)."""
    lvl = tags.get("level")
    if lvl is not None:
        try:
            if float(str(lvl).split(";")[0]) > 0.5:
                return False, False
        except ValueError:
            pass
        return True, False
    if tags.get("building") in ("commercial", "retail", "office"):
        return True, True
    return True, True


def score_local(el: dict[str, Any], *,
                superficie_huella_m2: float | None,
                distancia_vial_m: float | None,
                ordenanza: str | None = None,
                permite_residencial: bool | None = None,
                dotacion: str | None = None,
                pe1_califica: str | None = None,
                altura_edificio_m: float | None) -> dict[str, Any]:
    """Puntúa un candidato. Devuelve props GeoJSON listas."""
    tags = el.get("tags") or {}
    desglose: dict[str, int] = {}
    advertencias: list[str] = []
    no_verificables: list[str] = []
    viable = True

    sup_util = (superficie_huella_m2 * _COEF_UTIL
                if superficie_huella_m2 is not None else None)
    if sup_util is not None:
        if sup_util >= 60:
            desglose["superficie"] = 35
        elif sup_util >= 45:
            desglose["superficie"] = 25
        elif sup_util >= SUPERFICIE_MIN_UTIL:
            desglose["superficie"] = 15
            advertencias.append(
                "Superficie útil estimada muy justa (cerca del "
                "mínimo de 40 m² del Decreto 128/2023)")
        else:
            viable = False
            advertencias.append(
                f"Superficie útil estimada ~{sup_util:.0f} m² < "
                "40 m² mínimo (Decreto 128/2023)")
            desglose["superficie"] = 0
    else:
        desglose["superficie"] = 0
        advertencias.append(
            "Superficie no verificable desde OSM — confirmar en "
            "Catastro (el dato del punto aparece en el contexto oficial)")

    baja, baja_est = _en_planta_baja(tags)
    desglose["planta_baja"] = 20 if baja else 0
    if not baja:
        viable = False
        advertencias.append(
            "El tag OSM 'level' sitúa la actividad por encima de "
            "planta baja — no es el perfil de conversión típico")
    elif baja_est:
        no_verificables.append("planta baja asumida (sin tag 'level')")

    if distancia_vial_m is not None:
        if distancia_vial_m <= _DIST_VIAL_BUENA:
            desglose["fachada"] = 20
        elif distancia_vial_m <= _DIST_VIAL_MAX:
            desglose["fachada"] = 10
        else:
            desglose["fachada"] = 0
            advertencias.append(
                f"A ~{distancia_vial_m:.0f} m del vial — probable "
                "interior de manzana/patio: ventilación e iluminación "
                "natural comprometidas (requisito NHV)")
    else:
        desglose["fachada"] = 10
        no_verificables.append("distancia a vial no calculada")

    if permite_residencial is True:
        desglose["ordenanza"] = 15
    elif permite_residencial is False or dotacion:
        desglose["ordenanza"] = -10
        advertencias.append(
            "La ordenanza/afectación oficial no permite residencial "
            "o la parcela es dotacional — el cambio de uso exigiría "
            "reordenación")
    else:
        desglose["ordenanza"] = 5
        no_verificables.append("permiso de uso residencial sin resolver")

    if pe1_califica:
        desglose["pe1"] = -15
        advertencias.append(
            f"Dentro del PE-1 del casco histórico ({pe1_califica}) — "
            "régimen de protección: la obra exige autorización del "
            "instrumento especial y los alzados de ordenación")

    score = max(0, min(100, sum(desglose.values())))
    if not viable:
        semaforo = "descartado"
    elif score >= 70:
        semaforo = "viable"
    elif score >= 40:
        semaforo = "verificar"
    else:
        semaforo = "descartado"

    no_verificables.append(
        "altura libre interior (≥2,4 m exigidos) — no medible sin "
        "visita; el LiDAR mide el edificio, no el techo del local")
    no_verificables.append(
        "ventilación e iluminación naturales reales de las estancias")

    return {
        "osm_type": el.get("osm_type"),
        "osm_id": el.get("osm_id"),
        "nombre": tags.get("name") or tags.get("brand") or None,
        "tipo_local": _tipo_local(tags),
        "direccion": " ".join(filter(None, [
            tags.get("addr:street"), tags.get("addr:housenumber")])).strip()
            or None,
        "superficie_huella_m2": (round(superficie_huella_m2, 1)
                                 if superficie_huella_m2 else None),
        "superficie_util_est_m2": (round(sup_util, 1)
                                  if sup_util is not None else None),
        "superficie_quality": ("estimated"
                               if superficie_huella_m2 else "unavailable"),
        "distancia_vial_m": (round(distancia_vial_m, 1)
                             if distancia_vial_m is not None else None),
        "altura_edificio_m": altura_edificio_m,
        "altura_edificio_quality": ("measured"
                                    if altura_edificio_m else "unavailable"),
        "ordenanza": ordenanza,
        "pe1_califica": pe1_califica,
        "score": score,
        "semaforo": semaforo,
        "score_desglose": desglose,
        "advertencias": advertencias,
        "no_verificables": no_verificables,
        "decreto": "Decreto 128/2023 (NHV) — cambio de uso local a vivienda",
    }
