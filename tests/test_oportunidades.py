"""Tests del buscador de oportunidades local→vivienda."""
import json
import os

from src.oportunidades.scoring import score_local
from src.oportunidades import service
from src.agent.intent_classifier import _detectar_intencion_regex


def _el(tags=None):
    return {'osm_type': 'way', 'osm_id': 1, 'lon': -8.72, 'lat': 42.23,
            'tags': tags or {'shop': 'bakery'}}


def test_score_viable_claro():
    props = score_local(_el(), superficie_huella_m2=100,
                        distancia_vial_m=5, ordenanza='U6.1',
                        permite_residencial=True, dotacion=None,
                        pe1_califica=None, altura_edificio_m=12.0)
    # 35 sup + 20 baja + 20 fachada + 15 ordenanza = 90
    assert props['score'] == 90
    assert props['semaforo'] == 'viable'
    assert props['superficie_util_est_m2'] == 85.0
    assert props['superficie_quality'] == 'estimated'


def test_score_descarta_superficie_insuficiente():
    props = score_local(_el(), superficie_huella_m2=40,  # 34 m² útiles
                        distancia_vial_m=5, ordenanza='U6.1',
                        permite_residencial=True, dotacion=None,
                        pe1_califica=None, altura_edificio_m=9.0)
    assert props['semaforo'] == 'descartado'
    assert any('40 m²' in a for a in props['advertencias'])


def test_score_sin_superficie_es_verificar_no_viable():
    props = score_local(_el(), superficie_huella_m2=None,
                        distancia_vial_m=5, ordenanza='U6.1',
                        permite_residencial=True, dotacion=None,
                        pe1_califica=None, altura_edificio_m=None)
    # sin superficie el techo es 55 → nunca viable (honesto)
    assert props['semaforo'] == 'verificar'
    assert props['superficie_quality'] == 'unavailable'
    assert any('Catastro' in a for a in props['advertencias'])


def test_score_pe1_penaliza_y_avisa():
    props = score_local(_el(), superficie_huella_m2=120,
                        distancia_vial_m=8, ordenanza='ORD1',
                        permite_residencial=True, dotacion=None,
                        pe1_califica='RI', altura_edificio_m=14.0)
    assert props['score_desglose']['pe1'] == -15
    assert any('PE-1' in a for a in props['advertencias'])


def test_altura_libre_nunca_marcada_como_medida():
    props = score_local(_el(), superficie_huella_m2=100,
                        distancia_vial_m=5, ordenanza=None,
                        permite_residencial=None, dotacion=None,
                        pe1_califica=None, altura_edificio_m=12.0)
    assert any('altura libre' in n for n in props['no_verificables'])
    # la altura es del EDIFICIO, no del local
    assert props['altura_edificio_quality'] == 'measured'


def test_intencion_oportunidad():
    assert _detectar_intencion_regex(
        'busca locales comerciales para convertir en vivienda') == 'oportunidad'
    assert _detectar_intencion_regex(
        'dónde puedo hacer viviendas en el centro') == 'oportunidad'
    assert _detectar_intencion_regex(
        'cuántas plantas tiene el edificio seleccionado') == 'edificio'


def test_service_buscar_filtra_y_ordena(tmp_path, monkeypatch):
    gj = {
        'type': 'FeatureCollection', 'meta': {'municipio': 'Test'},
        'features': [
            {'type': 'Feature',
             'geometry': {'type': 'Point', 'coordinates': [0, 0]},
             'properties': {'score': 30, 'semaforo': 'descartado'}},
            {'type': 'Feature',
             'geometry': {'type': 'Point', 'coordinates': [0, 0]},
             'properties': {'score': 90, 'semaforo': 'viable',
                            'superficie_util_est_m2': 80}},
            {'type': 'Feature',
             'geometry': {'type': 'Point', 'coordinates': [0, 0]},
             'properties': {'score': 55, 'semaforo': 'verificar',
                            'superficie_util_est_m2': 50}},
        ],
    }
    d = tmp_path / 'oportunidades'
    d.mkdir()
    (d / 'vigo_candidatos.geojson').write_text(
        json.dumps(gj), encoding='utf-8')
    monkeypatch.setattr(service, '_DIR', str(d))
    service._CACHE.clear()

    res = service.buscar_candidatos('Vigo')
    assert res['available'] and res['total'] == 2  # score>=40
    scores = [f['properties']['score']
              for f in res['geojson']['features']]
    assert scores == [90, 55]

    res2 = service.buscar_candidatos('Vigo', min_superficie=60)
    assert res2['total'] == 1

    nok = service.buscar_candidatos('Málaga')
    assert not nok['available']
    assert nok['municipios_disponibles'] == ['vigo']
