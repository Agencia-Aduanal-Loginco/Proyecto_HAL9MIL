#!/usr/bin/env python3
"""
test_sync_agent.py — Pruebas standalone para sync_agent.py (sin Django, sin Firebird).

sync_agent.py corre fuera del proyecto Django (servidores Windows con solo Firebird
instalado), así que sus pruebas no pueden depender de `manage.py test` ni de una
conexión real a Firebird. Este archivo prueba en aislamiento la lógica que sí se
puede ejercitar con datos en memoria: la conversión de tipos de fetch_embar() y la
serializabilidad JSON del payload que arma build_payload().

Uso:
    python sync_agent/test_sync_agent.py
    python -m unittest sync_agent.test_sync_agent -v
"""
import decimal
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import sync_agent as sa  # noqa: E402


class _FakeCursor:
    """Cursor falso que imita el contrato mínimo usado por _fetch_rows: un solo
    execute() sin filtro (refs_filter=None) seguido de fetchall()."""

    def __init__(self, rows):
        self._rows = rows

    def execute(self, sql, params=None):
        self.last_sql = sql
        self.last_params = params

    def fetchall(self):
        return self._rows


class FetchContenedoresTipoMapeoTests(unittest.TestCase):
    """Bug real reproducido en producción: SAAIO_CONTEN.CVE_CONT es VARCHAR(2)
    en CASA.GDB (Firebird) — fdb siempre lo entrega como str. CVE_CONT_TIPO
    tenía claves int, así que CVE_CONT_TIPO.get(cve_cont, '') nunca
    matcheaba: el 100% de los contenedores en producción (28,772/28,772)
    quedaban con tipo=''. Este test fija el contrato: fetch_contenedores()
    debe mapear correctamente cuando CVE_CONT llega como string (el caso
    real), y debe seguir siendo tolerante a un valor no mapeado."""

    def test_cve_cont_como_string_mapea_tipo_correcto(self):
        cur = _FakeCursor([
            ('REF001', 'CONT001', '3'),   # 40HC
            ('REF001', 'CONT002', '1'),   # 20DC
        ])
        result = sa.fetch_contenedores(cur)
        tipos = {c['num_cont']: c['tipo'] for c in result['REF001']}
        self.assertEqual(tipos['CONT001'], '40HC')
        self.assertEqual(tipos['CONT002'], '20DC')

    def test_cve_cont_no_mapeado_cae_a_vacio_sin_reventar(self):
        cur = _FakeCursor([('REF001', 'CONT099', '77')])
        result = sa.fetch_contenedores(cur)
        self.assertEqual(result['REF001'][0]['tipo'], '')

    def test_cve_cont_none_cae_a_vacio(self):
        cur = _FakeCursor([('REF001', 'CONT099', None)])
        result = sa.fetch_contenedores(cur)
        self.assertEqual(result['REF001'][0]['tipo'], '')


class FetchPedimentosPesoBrutoTests(unittest.TestCase):
    """El driver fdb instalado devuelve decimal.Decimal para columnas NUMERIC/DECIMAL
    con escala (como SAAIO_PEDIME.PES_BRUT). fetch_pedimentos() debe castear a float, no pasar el
    Decimal crudo, porque json.dumps() no sabe serializar Decimal."""

    def test_peso_bruto_decimal_is_cast_to_float(self):
        cur = _FakeCursor([
            ('REF001', None, None, None, None, None, None, None, None, None, None, None, decimal.Decimal('12345.678')),
        ])
        result, _ = sa.fetch_pedimentos(cur)
        self.assertIn('REF001', result)
        peso = result['REF001']['peso_bruto']
        self.assertIsInstance(peso, float)
        self.assertNotIsInstance(peso, decimal.Decimal)
        self.assertAlmostEqual(peso, 12345.678)

    def test_peso_bruto_none_stays_none(self):
        cur = _FakeCursor([
            ('REF002', None, None, None, None, None, None, None, None, None, None, None, None),
        ])
        result, _ = sa.fetch_pedimentos(cur)
        self.assertIsNone(result['REF002']['peso_bruto'])


class BuildPayloadJsonSerializableTests(unittest.TestCase):
    """Reproduce el bug del hallazgo crítico: antes del fix, un peso_bruto Decimal
    sin castear hacía que json.dumps() (invocado por requests vía json=payload en
    send_payload()) reventara con TypeError para el envío COMPLETO, no solo para
    el campo peso_bruto."""

    def test_payload_with_peso_bruto_is_json_serializable(self):
        cur = _FakeCursor([
            ('REF001', None, None, None, None, None, None, None, None, None, None, None, decimal.Decimal('998.500')),
        ])
        pedimentos, all_refs = sa.fetch_pedimentos(cur)

        payload = sa.build_payload(
            clientes={}, capturistas={}, pedimentos=pedimentos,
            all_refs=all_refs, pedime2={}, contenedores={}, guias={},
            partidas_count={}, proces={}, regval={},
        )

        # Esto es exactamente lo que hace `requests` internamente cuando se le
        # pasa json=payload en send_payload().
        serialized = json.dumps(payload)
        self.assertIn('998.5', serialized)

        roundtrip = json.loads(serialized)
        self.assertEqual(roundtrip['referencias'][0]['peso_bruto'], 998.5)

    def test_payload_shape_still_json_serializable_directly(self):
        """Verificación adicional shaped como el hallazgo: un dict con la forma de
        una entrada de refs_list y un Decimal ya convertido a float debe serializar
        sin problema (documenta el contrato esperado de peso_bruto en el payload)."""
        entry = {
            'num_refe': 'REF001',
            'peso_bruto': float(decimal.Decimal('12345.678')),
        }
        json.dumps(entry)  # no debe lanzar TypeError


class DodasSurviveEmptyAllRefsTests(unittest.TestCase):
    """Hallazgo importante: build_payload() debe poder mandar un bloque 'dodas' no
    vacío incluso cuando all_refs está vacío (referencias/contenedores/guias vacíos),
    que es la forma de payload que main() ahora envía cuando no hay refs con
    pedimentos pero sí hay DODAs pendientes."""

    def test_build_payload_with_empty_all_refs_and_dodas(self):
        dodas = [{
            'id_doda': 1, 'num_doda': 'D-1', 'patente': '1627',
            'cve_caat': '3B74', 'cve_capt': 'USR', 'terminal_cve': 'T1',
            'terminal_nombre': 'Terminal 1', 'fecha_doda': '2026-08-01T00:00:00',
            'fecha_baja': None, 'referencias': [],
        }]
        payload = sa.build_payload(
            clientes={}, capturistas={}, pedimentos={},
            all_refs=set(), pedime2={}, contenedores={}, guias={},
            partidas_count={}, proces={}, regval={}, dodas=dodas,
        )
        self.assertEqual(payload['referencias'], [])
        self.assertEqual(payload['contenedores'], [])
        self.assertEqual(payload['guias'], [])
        self.assertEqual(payload['dodas'], dodas)
        # También debe ser serializable de punta a punta.
        json.dumps(payload)


class ChunkListTests(unittest.TestCase):
    """sa._chunk_list() es el helper genérico que usa enviar_dodas_en_lotes()
    para trocear la lista completa de DODAs en tandas propias."""

    def test_chunk_list_exact_multiple(self):
        items = list(range(6))
        self.assertEqual(sa._chunk_list(items, 2), [[0, 1], [2, 3], [4, 5]])

    def test_chunk_list_remainder(self):
        items = list(range(5))
        self.assertEqual(sa._chunk_list(items, 2), [[0, 1], [2, 3], [4]])

    def test_chunk_list_size_larger_than_list(self):
        items = [1, 2, 3]
        self.assertEqual(sa._chunk_list(items, 100), [[1, 2, 3]])

    def test_chunk_list_empty(self):
        self.assertEqual(sa._chunk_list([], 10), [])


class DodasEnviadasAparteDeLosLotesDeRefsTests(unittest.TestCase):
    """Hallazgo crítico (real, reproducido en producción): las DODAs se
    mandaban TODAS juntas en un solo payload dentro del último lote de refs
    (`chunk_dodas = dodas if idx == n_chunks else []`). En la primera
    sincronización de una patente esto significa miles de DODAs (7032 en el
    caso observado) en un solo POST — Django procesa cada DODA nueva de
    forma síncrona dentro de la misma petición HTTP (PDF + correo SendGrid +
    push por contenedor a BitacoraKasu), lo que agota el timeout (120s) y
    hace fallar el sync completo después de MAX_RETRIES.

    La arquitectura correcta es: los lotes de refs/contenedores/guías NO
    llevan 'dodas' (build_payload() sin el argumento dodas → lista vacía), y
    las DODAs se mandan en tandas propias, separadas, DESPUÉS de que todos
    los lotes de refs ya se enviaron — para que Django siempre tenga la
    Referencia/Contenedor de la DODA ya comprometida en la BD.

    Este test reproduce ese mismo orden con las funciones reales de
    producción (build_payload + _chunk_list), sin llamar a main() (requiere
    Firebird)."""

    def _payloads_de_refs(self, all_refs, chunk_size):
        refs_sorted = sorted(all_refs)
        chunks = [refs_sorted[i:i + chunk_size] for i in range(0, len(refs_sorted), chunk_size)]
        return [
            sa.build_payload(
                clientes={}, capturistas={}, pedimentos={},
                all_refs=set(chunk), pedime2={}, contenedores={}, guias={},
                partidas_count={}, proces={}, regval={},
            )
            for chunk in chunks
        ]

    def _payloads_de_dodas(self, dodas, doda_chunk_size, no_notificar=False):
        lotes = sa._chunk_list(dodas, doda_chunk_size)
        return [
            sa.build_payload(
                clientes={}, capturistas={}, pedimentos={},
                all_refs=set(), pedime2={}, contenedores={}, guias={},
                partidas_count={}, proces={}, regval={},
                dodas=lote, no_notificar=no_notificar,
            )
            for lote in lotes
        ]

    def test_lotes_de_refs_nunca_llevan_dodas(self):
        all_refs = {f'REF{i:04d}' for i in range(5)}
        payloads = self._payloads_de_refs(all_refs, chunk_size=2)

        self.assertEqual(len(payloads), 3)
        for payload in payloads:
            self.assertEqual(payload['dodas'], [])

    def test_dodas_se_troceen_en_tandas_propias(self):
        dodas = [{'id_doda': i, 'num_doda': f'D-{i}', 'referencias': []} for i in range(7)]
        payloads = self._payloads_de_dodas(dodas, doda_chunk_size=3)

        self.assertEqual(len(payloads), 3)
        self.assertEqual(len(payloads[0]['dodas']), 3)
        self.assertEqual(len(payloads[1]['dodas']), 3)
        self.assertEqual(len(payloads[2]['dodas']), 1)
        # ningún payload de DODAs debería mandar 7032 de golpe otra vez
        for payload in payloads:
            self.assertLessEqual(len(payload['dodas']), 3)

    def test_no_notificar_viaja_en_cada_payload_de_dodas(self):
        dodas = [{'id_doda': 1, 'num_doda': 'D-1', 'referencias': []}]
        payloads = self._payloads_de_dodas(dodas, doda_chunk_size=1, no_notificar=True)

        self.assertEqual(len(payloads), 1)
        self.assertTrue(payloads[0]['no_notificar'])

    def test_no_notificar_default_false(self):
        payload = sa.build_payload(
            clientes={}, capturistas={}, pedimentos={},
            all_refs=set(), pedime2={}, contenedores={}, guias={},
            partidas_count={}, proces={}, regval={},
        )
        self.assertFalse(payload['no_notificar'])


import datetime as _dt


class FetchDodasIncrementalTests(unittest.TestCase):
    """fetch_dodas(cur, since_dt) — filtro incremental por FEC_DODAE/FEC_BAJA/BAJ_DODA."""

    def _row(self, id_doda=5001, num_doda='DODA-5001', baj_doda=None,
             fec_dodae=None, fec_baja=None):
        # Orden de columnas del SELECT de fetch_dodas (11):
        # ID_DODA, NUM_DODA, CVE_CAAT, CVE_CAPT, FEC_DODAE, FEC_BAJA, BAJ_DODA,
        # NUM_REFE, CONS_ID, CVE_REFI, NOM_REFI
        return (id_doda, num_doda, '3B74', 'ANGELICA', fec_dodae, fec_baja,
                baj_doda, 'LCLF0001/26', 1, '257', 'Talma')

    def test_full_sync_usa_where_fec_baja_is_null_y_no_pasa_since(self):
        cur = _FakeCursor([self._row()])
        sa.fetch_dodas(cur, since_dt=None)
        self.assertIn('FEC_BAJA IS NULL', cur.last_sql)
        self.assertNotIn('FEC_DODAE >=', cur.last_sql)
        self.assertEqual(len(cur.last_params), 2)

    def test_incremental_arma_where_sin_subconsulta(self):
        cur = _FakeCursor([self._row()])
        since = _dt.datetime(2026, 8, 31, 16, 33, 46)
        sa.fetch_dodas(cur, since_dt=since)
        self.assertIn('FEC_DODAE >=', cur.last_sql)
        self.assertIn('FEC_BAJA  >=', cur.last_sql)
        self.assertNotIn('n.BAJ_DODA', cur.last_sql)
        self.assertEqual(
            cur.last_params,
            (sa.CVE_CAAT_KASU, '2026-08-31 16:33:46', '2026-08-31 16:33:46'),
        )

    def test_dict_resultante_incluye_baj_doda(self):
        cur = _FakeCursor([self._row(baj_doda='DODA-ORIG-1')])
        out = sa.fetch_dodas(cur, since_dt=_dt.datetime(2026, 8, 31))
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]['baj_doda'], 'DODA-ORIG-1')

    def test_baj_doda_none_queda_string_vacio(self):
        cur = _FakeCursor([self._row(baj_doda=None)])
        out = sa.fetch_dodas(cur, since_dt=_dt.datetime(2026, 8, 31))
        self.assertEqual(out[0]['baj_doda'], '')


class _MultiQueryFakeCursor:
    def __init__(self, responses):
        self.responses = list(responses)
        self.call_idx = 0
        self.executed_queries = []
        self.last_sql = ''
        self.last_params = None

    def execute(self, sql, params=None):
        self.last_sql = sql
        self.last_params = params
        self.executed_queries.append((sql, params))

    def fetchall(self):
        if self.call_idx < len(self.responses):
            rows = self.responses[self.call_idx]
            self.call_idx += 1
            return rows
        return []


class FetchAvisosCruceTests(unittest.TestCase):
    """Pruebas para fetch_avisos_cruce y normalización de contenedores en SAAIO_CRUCEDVE."""

    def test_fetch_avisos_cruce_full_sync_y_normalizacion(self):
        # 3 consultas: cruce, cruced, crucedve
        cur = _MultiQueryFakeCursor([
            # 1. SAAIO_CRUCE (ID_CRUCE, ACUSE_AVC, PAT_AGEN, FEC_EMIAVC, FEC_VIGAVC, FEC_BAJA, TAG_CRUCE, GAF_CRUCE, NUM_PLACA)
            [(56820, 'AVC510408202200000056820', '1627', None, None, None, 'TAG1', 'GAF1', 'PLACA1')],
            # 2. SAAIO_CRUCED
            [(56820, 1, 'LCLF0353/26', '6001234', 'ABC010101XYZ')],
            # 3. SAAIO_CRUCEDVE (con espacios y guiones en num_cont)
            [(56820, 1, 'mscu 1234-567', 'SL998877')],
        ])
        res = sa.fetch_avisos_cruce(cur, since_dt=None)
        self.assertEqual(len(res), 1)
        aviso = res[0]
        self.assertEqual(aviso['id_cruce'], 56820)
        self.assertEqual(aviso['acuse_avc'], 'AVC510408202200000056820')
        self.assertEqual(aviso['placa'], 'PLACA1')

        self.assertEqual(len(aviso['referencias']), 1)
        self.assertEqual(aviso['referencias'][0]['num_refe'], 'LCLF0353/26')
        self.assertEqual(aviso['referencias'][0]['rfc_importador'], 'ABC010101XYZ')

        self.assertEqual(len(aviso['contenedores']), 1)
        self.assertEqual(aviso['contenedores'][0]['num_cont'], 'MSCU1234567')  # Normalizado
        self.assertEqual(aviso['contenedores'][0]['candado'], 'SL998877')
        self.assertIn('FEC_VIGAVC >= ?', cur.executed_queries[0][0])
        self.assertEqual(len(cur.executed_queries[0][1]), 2)

    def test_fetch_avisos_cruce_incremental(self):
        cur = _MultiQueryFakeCursor([[], [], []])
        since = _dt.datetime(2026, 11, 24, 10, 0, 0)
        res = sa.fetch_avisos_cruce(cur, since_dt=since)
        self.assertEqual(res, [])
        self.assertIn('FEC_EMIAVC >= ?', cur.executed_queries[0][0])
        self.assertEqual(len(cur.executed_queries[0][1]), 2)

    def test_fetch_avisos_cruce_candados_multiples(self):
        cur = _MultiQueryFakeCursor([
            # 1. SAAIO_CRUCE (incluyendo FEC_BAJA)
            [(56821, 'AVC5104', '1627', None, None, None, 'TAG1', 'GAF1', 'PLACA1')],
            # 2. SAAIO_CRUCED
            [(56821, 1, 'LCLF0353/26', '6001234', 'ABC010101XYZ')],
            # 3. SAAIO_CRUCEDVE (NUM_CAN1 a NUM_CAN10)
            [(56821, 1, 'MSCU0000001', 'C1', None, 'C3', None, None, None, None, None, None, None)],
        ])
        res = sa.fetch_avisos_cruce(cur, since_dt=None)
        self.assertEqual(len(res), 1)
        cont = res[0]['contenedores'][0]
        self.assertEqual(cont['candado'], 'C1')
        self.assertEqual(cont['candados'], ['C1', 'C3'])


if __name__ == '__main__':
    unittest.main()
