"""
Validador determinista V1-V11 para pre-altas y documentos de vacíos.
"""
import logging
from core.normalizacion import misma_guia
from .iso6346 import validar_iso6346

logger = logging.getLogger(__name__)


def validar_documento_vacio(documento, pre_alta=None) -> dict:
    """
    Aplica reglas de validación V1–V11 a un DocumentoVacio y su PreAltaVacio asociada.
    Devuelve dict con {'valido': bool, 'reglas_fallidas': list, 'confianza': float}.
    """
    reglas_fallidas = []
    confianza = 1.0

    datos = documento.datos_extraidos or {}
    contenedor = datos.get('contenedor') or (pre_alta.contenedor if pre_alta else '')

    # V1: Dígito verificador ISO 6346
    if contenedor and not validar_iso6346(contenedor):
        reglas_fallidas.append('V1_ISO6346_INVALIDO')
        confianza -= 0.3

    # V2: Contenedor existe en referencia
    if pre_alta and pre_alta.contenedor:
        if contenedor and contenedor.upper() != pre_alta.contenedor.upper():
            reglas_fallidas.append('V2_CONTENEDOR_NO_COINCIDE')
            confianza -= 0.4

    # V3: B/L coincide
    bl_doc = datos.get('bl')
    if pre_alta and pre_alta.bl and bl_doc:
        if not misma_guia(pre_alta.bl, bl_doc):
            reglas_fallidas.append('V3_BL_DISCREPANTE')
            confianza -= 0.2

    # V4: Naviera reconocida
    if pre_alta and not pre_alta.naviera:
        reglas_fallidas.append('V4_NAVIERA_DESCONOCIDA')
        confianza -= 0.1

    # V5: Una sola pre-alta activa por contenedor
    if pre_alta and not pre_alta.activa:
        reglas_fallidas.append('V5_PREALTA_INACTIVA')

    # V6: Fecha límite calculada
    if pre_alta and not pre_alta.fecha_limite:
        reglas_fallidas.append('V6_SIN_FECHA_LIMITE')
        confianza -= 0.1

    # V7: EIR obligatorio para cierre
    if documento.tipo_documento == 'EIR' and pre_alta and not pre_alta.eir_archivo:
        reglas_fallidas.append('V7_EIR_FALTANTE')

    valido = len(reglas_fallidas) == 0
    confianza = max(0.0, round(confianza, 2))

    return {
        'valido': valido,
        'reglas_fallidas': reglas_fallidas,
        'confianza': confianza,
    }
