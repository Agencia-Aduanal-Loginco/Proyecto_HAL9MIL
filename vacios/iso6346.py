import re
from datetime import timedelta


# Tabla de valores ISO 6346 para letras (se saltan los multiplos de 11).
ISO_6346_VALORES = {
    'A': 10, 'B': 12, 'C': 13, 'D': 14, 'E': 15, 'F': 16, 'G': 17, 'H': 18, 'I': 19,
    'J': 20, 'K': 21, 'L': 23, 'M': 24, 'N': 25, 'O': 26, 'P': 27, 'Q': 28, 'R': 29,
    'S': 30, 'T': 31, 'U': 32, 'V': 34, 'W': 35, 'X': 36, 'Y': 37, 'Z': 38
}

# 3 letras de propietario + categoria (U, J o Z) + 6 digitos de serie + digito verificador.
_PATRON_CONTENEDOR = re.compile(r'^[A-Z]{3}[UJZ]\d{7}$')
_SEPARADORES = re.compile(r'[\s\-./]')


def normalizar_contenedor(contenedor: str) -> str:
    """Mayusculas y sin espacios, guiones, puntos ni diagonales: 'msku 123456-7' -> 'MSKU1234567'."""
    if not contenedor or not isinstance(contenedor, str):
        return ''
    return _SEPARADORES.sub('', contenedor).upper()


def digito_verificador(contenedor: str) -> int:
    """Digito verificador ISO 6346 de los primeros 10 caracteres (ya normalizados)."""
    suma = 0
    for i, char in enumerate(contenedor[:10]):
        valor = ISO_6346_VALORES[char] if i < 4 else int(char)
        suma += valor * (2 ** i)
    return suma % 11 % 10


def validar_iso6346(contenedor: str) -> bool:
    """
    Valida formato y digito verificador ISO 6346. Acepta separadores
    (espacios, guiones) porque normaliza antes de validar.
    """
    limpio = normalizar_contenedor(contenedor)
    if not _PATRON_CONTENEDOR.match(limpio):
        return False
    return digito_verificador(limpio) == int(limpio[10])


def owner_code(contenedor: str) -> str:
    """Primeras 4 letras del contenedor (propietario + categoria), p. ej. 'MSCU'."""
    return normalizar_contenedor(contenedor)[:4]


def normalizar_bl(bl: str) -> str:
    """
    Normaliza un B/L para compararlo: mayusculas, sin espacios ni guiones.
    'msc u-12 345' -> 'MSCU12345'.
    """
    if not bl or not isinstance(bl, str):
        return ''
    return re.sub(r'[\s\-]', '', bl).upper()


def calcular_fecha_limite(fecha_inicio, dias_libres: int = 7):
    """
    Ultimo dia para devolver el vacio sin cargo de demoras.

    Convencion: el dia de inicio cuenta como dia libre 1, asi que
    limite = inicio + dias_libres - 1. Con arribo el 01/12 y 7 dias libres,
    el limite es el 07/12. Es la lectura conservadora (avisa un dia antes
    que contar desde el dia siguiente); ajustar aqui si alguna naviera
    cuenta distinto.
    """
    if not fecha_inicio or not dias_libres or dias_libres < 1:
        return None

    if hasattr(fecha_inicio, 'date') and callable(fecha_inicio.date):
        f_base = fecha_inicio.date()
    else:
        f_base = fecha_inicio

    return f_base + timedelta(days=dias_libres - 1)
