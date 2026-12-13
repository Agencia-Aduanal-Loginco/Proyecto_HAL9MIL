"""
Esquemas y servicios de extracción con Claude para documentos de vacíos.
"""
import logging

logger = logging.getLogger(__name__)

ESQUEMAS_VACIOS = {
    'NOTIFICACION_PREALTA': {
        'descripcion': 'Notificación de pre-alta o asignación de contenedor vacío de naviera.',
        'propiedades': {
            'contenedor': {'type': ['string', 'null'], 'description': 'Número de contenedor (4 letras + 7 dígitos).'},
            'bl': {'type': ['string', 'null'], 'description': 'Bill of Lading / B/L número.'},
            'naviera': {'type': ['string', 'null'], 'description': 'Nombre o código de la naviera.'},
            'patio_devolucion': {'type': ['string', 'null'], 'description': 'Nombre o ubicación del patio de devolución.'},
            'fecha_arribo': {'type': ['string', 'null'], 'description': 'Fecha de arribo (YYYY-MM-DD).'},
            'dias_libres': {'type': ['integer', 'null'], 'description': 'Días libres de demoras.'},
            'folio': {'type': ['string', 'null'], 'description': 'Folio de pre-alta.'},
        }
    },
    'EIR': {
        'descripcion': 'Equipment Interchange Receipt (EIR) de entrega o devolución de contenedor.',
        'propiedades': {
            'contenedor': {'type': ['string', 'null'], 'description': 'Número de contenedor.'},
            'fecha_movimiento': {'type': ['string', 'null'], 'description': 'Fecha y hora del movimiento (YYYY-MM-DD HH:MM).'},
            'patio': {'type': ['string', 'null'], 'description': 'Patio de movimiento.'},
            'estado_contenedor': {'type': ['string', 'null'], 'description': 'Condición del contenedor.'},
            'folio_eir': {'type': ['string', 'null'], 'description': 'Folio del EIR.'},
        }
    },
    'FACTURA_NAVIERA': {
        'descripcion': 'Factura o nota de cobro de demoras o servicios.',
        'propiedades': {
            'folio_factura': {'type': ['string', 'null'], 'description': 'Folio de factura.'},
            'contenedor': {'type': ['string', 'null'], 'description': 'Contenedor asociado.'},
            'importe_total': {'type': ['number', 'null'], 'description': 'Importe total.'},
        }
    },
    'CITA_PATIO': {
        'descripcion': 'Cita de programación en patio.',
        'propiedades': {
            'contenedor': {'type': ['string', 'null'], 'description': 'Contenedor.'},
            'fecha_cita': {'type': ['string', 'null'], 'description': 'Fecha y hora de cita.'},
            'patio': {'type': ['string', 'null'], 'description': 'Patio.'},
            'folio_cita': {'type': ['string', 'null'], 'description': 'Folio de cita.'},
        }
    }
}
