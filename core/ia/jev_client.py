"""Cliente Jev (TypeSafe System One) — extraído de glosa/services_jev_ia.py.

Este módulo se extrae sin cambiar su comportamiento para que glosa siga
funcionando idéntico. Las pruebas de glosa/services_jev_ia.py deben seguir pasando.
"""
import base64
import io
import logging
import os
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, List, Optional

import pymupdf as fitz
import requests

logger = logging.getLogger(__name__)

JEV_API_URL_DEFAULT = 'https://api.typesafe.ai/v1/systemone'
JEV_MODEL_DEFAULT = 'jev-latest'
JEV_TIMEOUT = 30

MIN_CARACTERES_TEXTO = 200
MAX_CARACTERES_TEXTO = 12000

IMG_LADO_MAX = 1568
IMG_LADO_MIN = 280
IMG_PIXELES_MAX = 2_458_624

NOUL_SI = 0.7
NOUL_NO = 0.3
PROB_MIN = 0.6
CONFIANZA_MIN = 0.4

ESTADO_OK = 'OK'
ESTADO_REVISION = 'REVISION'
ESTADO_SIN_IA = 'SIN_IA'
ESTADO_ERROR = 'ERROR'
ESTADO_MANUAL = 'MANUAL'

CRITERIOS_TIPO = {
    'FACTURA': {
        'que_es': 'Factura comercial del proveedor / Commercial invoice.',
        'senales': 'Número de factura, vendedor y comprador, descripción de '
                   'mercancía, importes, IVA, total, moneda, condiciones de pago.',
    },
    'ORDEN_COMPRA': {
        'que_es': 'Orden de compra / Purchase Order.',
        'senales': 'Número de orden, comprador, vendedor, líneas de producto, '
                   'cantidades, precios unitarios, fechas de entrega.',
    },
    'PREFORMA': {
        'que_es': 'Pre-factura / Proforma invoice.',
        'senales': 'Número de pre-factura, vendedor, comprador, descripción de '
                   'mercancía, precios estimados, incoterms, validez.',
    },
    'COMPLEMENTO_PAGO': {
        'que_es': 'Complemento de pago (CFDI 4.0) / Payment complement.',
        'senales': 'UUID del pago, monto, moneda, forma de pago, fecha, '
                   'documentos relacionados, tipo de relación.',
    },
    'CARTA_PORTE': {
        'que_es': 'Carta porte / Bill of Lading complement (CFDI 4.0).',
        'senales': 'Ubicaciones, mercancías, figuras de transporte, '
                   'permisos, configuración vehicular.',
    },
}

CRITERIOS_LISTA = ', '.join(f"{k}: {v['que_es']}" for k, v in CRITERIOS_TIPO.items())

PREGUNTAS_BASE = {
    'tipo': {
        'id': 'tipo',
        'question': f'¿Qué tipo de documento es? Opciones: {CRITERIOS_LISTA}. '
                    f'Si ninguna encaja, responde OTROS.',
        'type': 'choice',
        'options': list(CRITERIOS_TIPO.keys()) + ['OTROS'],
    },
    'noul': {
        'id': 'noul',
        'question': '¿El documento corresponde a alguna de las opciones listadas? '
                    'Responde SI si encaja en una, NO si no encaja en ninguna.',
        'type': 'yes_no',
    },
}


@dataclass
class ResultadoClasificacion:
    tipo: str
    estado: str
    probabilidad: float
    confianza: float
    noul: str
    raw: Dict[str, Any] = field(default_factory=dict)


def _leer_bytes(ruta_o_bytes) -> bytes:
    if isinstance(ruta_o_bytes, (bytes, bytearray)):
        return bytes(ruta_o_bytes)
    with open(ruta_o_bytes, 'rb') as f:
        return f.read()


def _imagen_a_png(imagen_bytes: bytes) -> bytes:
    """Convierte imagen a PNG ajustando límites de la API."""
    doc = fitz.open(stream=imagen_bytes, filetype='')
    if doc.page_count == 0:
        doc.close()
        raise ValueError('Imagen sin páginas')
    page = doc[0]
    zoom = 1.0
    while True:
        pix = page.get_pixmap(dpi=150 * zoom, alpha=False)
        w, h = pix.width, pix.height
        if (w <= IMG_LADO_MAX and h <= IMG_LADO_MAX
                and w * h <= IMG_PIXELES_MAX
                and w >= IMG_LADO_MIN and h >= IMG_LADO_MIN):
            break
        zoom *= 0.9
        if zoom < 0.2:
            break
    png_bytes = pix.tobytes('png')
    doc.close()
    return png_bytes


def _extraer_texto_pdf(pdf_bytes: bytes) -> str:
    """Extrae texto del PDF con PyMuPDF."""
    doc = fitz.open(stream=pdf_bytes, filetype='pdf')
    textos = []
    for page in doc:
        t = page.get_text()
        if t.strip():
            textos.append(t)
    doc.close()
    return '\n\n'.join(textos)


def _construir_asset(pdf_bytes: bytes) -> Dict[str, Any]:
    """Genera el asset para la API (texto o PNG de primera página)."""
    texto = _extraer_texto_pdf(pdf_bytes)
    if len(texto) >= MIN_CARACTERES_TEXTO:
        return {'type': 'text', 'text': texto[:MAX_CARACTERES_TEXTO]}
    png = _imagen_a_png(pdf_bytes)
    b64 = base64.b64encode(png).decode()
    return {
        'type': 'image',
        'image': {'format': 'png', 'data': b64},
        'media_type': 'image/png',
    }


def _construir_payload(model: str, state: str, questions: Dict, assets: List[Dict]) -> Dict:
    return {
        'model': model,
        'state': state[:MAX_CARACTERES_TEXTO],
        'questions': questions,
        'assets': assets,
    }


def _llamar_jev(api_key: str, payload: Dict) -> Dict:
    url = os.getenv('JEV_API_URL', JEV_API_URL_DEFAULT)
    headers = {'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json'}
    resp = requests.post(url, json=payload, headers=headers, timeout=JEV_TIMEOUT)
    resp.raise_for_status()
    return resp.json()


def _interpretar_respuesta(respuesta: Dict) -> ResultadoClasificacion:
    answers = respuesta.get('answers', {})
    tipo_data = answers.get('tipo', {})
    noul_data = answers.get('noul', {})
    tipo = tipo_data.get('choice', 'OTROS')
    prob = float(tipo_data.get('probability', 0.0))
    noul = noul_data.get('choice', 'NO')
    conf = float(noul_data.get('confidence', 0.0))

    if noul == 'NO' or conf < CONFIANZA_MIN or prob < PROB_MIN:
        estado = ESTADO_REVISION
    else:
        estado = ESTADO_OK

    return ResultadoClasificacion(
        tipo=tipo,
        estado=estado,
        probabilidad=prob,
        confianza=conf,
        noul=noul,
        raw=respuesta,
    )


def clasificar_documento(
    archivo_bytes: bytes,
    api_key: Optional[str] = None,
    model: Optional[str] = None,
) -> ResultadoClasificacion:
    """Clasifica un documento (PDF o imagen) usando Jev."""
    api_key = api_key or os.getenv('JEV_AI_API_KEY') or os.getenv('TYPESAFE_API_KEY')
    if not api_key:
        return ResultadoClasificacion(
            tipo='OTROS', estado=ESTADO_SIN_IA, probabilidad=0.0, confianza=0.0,
            noul='NO', raw={'error': 'JEV_AI_API_KEY no configurada'}
        )

    model = model or os.getenv('JEV_MODEL', JEV_MODEL_DEFAULT)
    asset = _construir_asset(archivo_bytes)
    payload = _construir_payload(model, '', PREGUNTAS_BASE, [asset])
    respuesta = _llamar_jev(api_key, payload)
    return _interpretar_respuesta(respuesta)


def clasificar_por_palabras_clave(texto: str) -> Optional[str]:
    """Clasificación de respaldo sin IA basada en palabras clave."""
    t = texto.upper()
    if any(k in t for k in ['FACTURA', 'INVOICE', 'COMPLEMENTO', 'PAGO', 'CFDI']):
        if 'COMPLEMENTO' in t and 'PAGO' in t:
            return 'COMPLEMENTO_PAGO'
        if 'PRE' in t and 'FORMA' in t:
            return 'PREFORMA'
        return 'FACTURA'
    if any(k in t for k in ['ORDEN', 'COMPRA', 'PURCHASE', 'ORDER']):
        return 'ORDEN_COMPRA'
    if any(k in t for k in ['CARTA', 'PORTE', 'BILL', 'LADING', 'WAYBILL']):
        return 'CARTA_PORTE'
    return None


def jev_habilitado() -> bool:
    return bool(os.getenv('JEV_AI_API_KEY') or os.getenv('TYPESAFE_API_KEY'))
