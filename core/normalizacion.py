import re


def norm_guia(guia: str) -> str:
    """Normaliza un número de guía o B/L (elimina caracteres especiales, pasa a mayúsculas)."""
    return re.sub(r'[^A-Z0-9]', '', str(guia or '').upper())


def misma_guia(g1: str, g2: str) -> bool:
    """Compara dos números de guía: iguales, o una termina con la otra (omitiendo prefijo SCAC)."""
    if not g1 or not g2:
        return False
    a = norm_guia(g1)
    b = norm_guia(g2)
    if not a or not b:
        return False
    if a == b:
        return True
    corto, largo = sorted((a, b), key=len)
    return len(corto) >= 6 and largo.endswith(corto)


def norm_texto(texto: str) -> str:
    """Normaliza un texto genérico (strip y uppercase)."""
    if not texto:
        return ''
    return str(texto).strip().upper()
