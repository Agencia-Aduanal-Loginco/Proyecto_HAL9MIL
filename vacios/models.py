from django.contrib.auth.models import User
from django.db import models
from django.db.models import Q
from django.utils import timezone

from hal9mil.storage_backends import media_storage
from referencias.models import Contenedor, Referencia


ESTADOS_TERMINALES = ('CERRADA', 'CANCELADA')


class Naviera(models.Model):
    nombre = models.CharField(max_length=100)
    code = models.CharField(max_length=20, unique=True)
    owner_codes = models.CharField(
        max_length=200, blank=True,
        help_text='Prefijos de contenedor propios de la naviera, separados por coma (ej. MSCU,MEDU).',
    )
    alias = models.CharField(
        max_length=255, blank=True,
        help_text='Nombres alternativos de la naviera para matching, separados por coma (ej. MAERSK, MAERSK LINE, MAERSK A/S).',
    )
    dominio_correo = models.CharField(max_length=100, blank=True)
    dias_libres_default = models.IntegerField(default=7)
    canal_prealta = models.CharField(
        max_length=20,
        choices=[
            ('MANUAL', 'Manual'),
            ('API', 'API Loginco'),
            ('CORREO', 'Correo'),
        ],
        default='MANUAL',
    )
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ['nombre']
        verbose_name = 'Naviera'
        verbose_name_plural = 'Navieras'

    def __str__(self):
        return f'{self.nombre} ({self.code})'

    def lista_owner_codes(self):
        return [c.strip().upper() for c in self.owner_codes.split(',') if c.strip()]

    def lista_alias(self):
        return [a.strip().upper() for a in self.alias.split(',') if a.strip()]


class Patio(models.Model):
    nombre = models.CharField(max_length=100)
    ubicacion = models.CharField(max_length=255, blank=True)
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ['nombre']
        verbose_name = 'Patio'
        verbose_name_plural = 'Patios'

    def __str__(self):
        return self.nombre


class PreAltaVacio(models.Model):
    ESTADOS = [
        ('SIN_AVISO', 'Sin Aviso'),
        ('LISTA', 'Lista para Pre-alta'),
        ('PREALTA_ENVIADA', 'Pre-alta Enviada'),
        ('PREALTA_CONFIRMADA', 'Pre-alta Confirmada'),
        ('REVISION_REQUERIDA', 'Revisión Requerida'),
        ('TRASLADO_PROGRAMADO', 'Traslado Programado'),
        ('ENTREGADA', 'Entregada'),
        ('CERRADA', 'Cerrada'),
        ('CANCELADA', 'Cancelada'),
    ]

    FUENTES_FECHA_INICIO = [
        ('CASA_ARRIBO', 'CASA: fecha de arribo'),
        ('NAVIERA', 'Documento de naviera'),
        ('MANUAL', 'Captura manual'),
    ]

    FUENTES_DIAS_LIBRES = [
        ('NAVIERA_CATALOGO', 'Catálogo de naviera'),
        ('DEFAULT', 'Valor por defecto (sin naviera)'),
        ('DOCUMENTO', 'Documento de naviera'),
        ('MANUAL', 'Captura manual'),
    ]

    ESTADOS_VERIFICACION_BL = [
        ('PENDIENTE', 'Pendiente'),
        ('BL_EN_PROCESO', 'B/L en Proceso'),
        ('SIN_BL', 'Sin B/L'),
        ('DISCREPANCIA', 'Discrepancia'),
        ('ADVERTENCIA', 'Advertencia'),
        ('OK', 'OK'),
    ]

    referencia = models.ForeignKey(
        Referencia, on_delete=models.CASCADE, related_name='prealtas_vacios'
    )
    contenedor = models.CharField(max_length=20, db_index=True)
    contenedor_casa = models.ForeignKey(
        Contenedor, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='prealtas_vacios',
    )
    naviera = models.ForeignKey(
        Naviera, on_delete=models.SET_NULL, null=True, blank=True
    )
    patio = models.ForeignKey(
        Patio, on_delete=models.SET_NULL, null=True, blank=True
    )
    bl = models.CharField(max_length=60, blank=True, db_index=True)
    estado = models.CharField(max_length=30, choices=ESTADOS, default='SIN_AVISO', db_index=True)
    verificacion_bl_estado = models.CharField(
        max_length=30, choices=ESTADOS_VERIFICACION_BL, default='PENDIENTE', db_index=True
    )
    verificacion_bl = models.JSONField(default=dict, blank=True)
    verificacion_bl_en = models.DateTimeField(null=True, blank=True)
    verificacion_bl_huella = models.CharField(max_length=64, blank=True)
    folio = models.CharField(max_length=50, blank=True)
    fecha_arribo = models.DateField(null=True, blank=True)
    fuente_fecha_inicio = models.CharField(
        max_length=20, choices=FUENTES_FECHA_INICIO, blank=True
    )
    dias_libres = models.IntegerField(null=True, blank=True)
    fuente_dias_libres = models.CharField(
        max_length=20, choices=FUENTES_DIAS_LIBRES, blank=True
    )
    fecha_limite = models.DateField(null=True, blank=True, db_index=True)
    eir_archivo = models.FileField(
        upload_to='eir_vacios/%Y/%m/', storage=media_storage, null=True, blank=True
    )
    requiere_revision = models.BooleanField(default=False, db_index=True)
    motivos_revision = models.JSONField(default=list, blank=True)
    confianza_match = models.FloatField(default=1.0)
    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-creado_en']
        verbose_name = 'Pre-alta de Vacío'
        verbose_name_plural = 'Pre-altas de Vacíos'
        constraints = [
            # Un contenedor solo puede tener un ciclo de devolucion abierto,
            # sin importar en cuantas referencias aparezca.
            models.UniqueConstraint(
                fields=['contenedor'],
                condition=~Q(estado__in=ESTADOS_TERMINALES),
                name='una_prealta_activa_por_contenedor',
            ),
        ]

    def __str__(self):
        return f'{self.contenedor} - Ref: {self.referencia.num_refe} [{self.get_estado_display()}]'

    @property
    def activa(self):
        return self.estado not in ESTADOS_TERMINALES

    @property
    def dias_restantes(self):
        """Días que faltan para la fecha límite (negativo = vencido); None si no hay fecha."""
        if not self.fecha_limite:
            return None
        return (self.fecha_limite - timezone.localdate()).days


class PreAltaEvento(models.Model):
    pre_alta = models.ForeignKey(
        PreAltaVacio, on_delete=models.CASCADE, related_name='eventos'
    )
    estado_anterior = models.CharField(max_length=30, blank=True)
    estado_nuevo = models.CharField(max_length=30)
    usuario = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True
    )
    fuente = models.CharField(max_length=50, default='sistema')
    detalles = models.TextField(blank=True)
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['creado_en']
        verbose_name = 'Evento de Pre-alta'
        verbose_name_plural = 'Eventos de Pre-altas'

    def __str__(self):
        return f'{self.pre_alta.contenedor}: {self.estado_anterior} -> {self.estado_nuevo} ({self.fuente})'


class Notificacion(models.Model):
    pre_alta = models.ForeignKey(
        PreAltaVacio, on_delete=models.CASCADE, related_name='notificaciones', null=True, blank=True
    )
    tipo = models.CharField(max_length=30)
    canal = models.CharField(max_length=20)
    destinatario = models.CharField(max_length=255)
    mensaje = models.TextField()
    clave_dedupe = models.CharField(max_length=100, unique=True)
    estado = models.CharField(max_length=20, default='PENDIENTE')
    error_msg = models.TextField(blank=True)
    creado_en = models.DateTimeField(auto_now_add=True)
    enviado_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-creado_en']
        verbose_name = 'Notificación de Vacíos'
        verbose_name_plural = 'Notificaciones de Vacíos'

    def __str__(self):
        return f'[{self.canal}] {self.tipo} -> {self.destinatario} ({self.estado})'


class CorreoEntrante(models.Model):
    message_id = models.CharField(max_length=255, unique=True, db_index=True)
    remitente = models.CharField(max_length=255)
    destinatario = models.CharField(max_length=255)
    asunto = models.CharField(max_length=255, blank=True)
    cuerpo_texto = models.TextField(blank=True)
    cuerpo_html = models.TextField(blank=True)
    procesado = models.BooleanField(default=False)
    error_procesamiento = models.TextField(blank=True)
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-creado_en']
        verbose_name = 'Correo Entrante de Vacíos'
        verbose_name_plural = 'Correos Entrantes de Vacíos'

    def __str__(self):
        return f'{self.asunto} ({self.remitente})'


class DocumentoVacio(models.Model):
    correo = models.ForeignKey(
        CorreoEntrante, on_delete=models.CASCADE, related_name='documentos', null=True, blank=True
    )
    pre_alta = models.ForeignKey(
        PreAltaVacio, on_delete=models.SET_NULL, null=True, blank=True, related_name='documentos'
    )
    tipo_documento = models.CharField(max_length=50, blank=True)
    archivo = models.FileField(upload_to='vacios_documentos/%Y/%m/', storage=media_storage)
    hash_archivo = models.CharField(max_length=64, blank=True, db_index=True)
    clasificacion_jev = models.JSONField(default=dict, blank=True)
    datos_extraidos = models.JSONField(default=dict, blank=True)
    estado_procesamiento = models.CharField(max_length=30, default='PENDIENTE')
    confianza_match = models.FloatField(default=0.0)
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-creado_en']
        verbose_name = 'Documento de Vacío'
        verbose_name_plural = 'Documentos de Vacíos'

    def __str__(self):
        return f'Doc {self.tipo_documento} ({self.estado_procesamiento})'
