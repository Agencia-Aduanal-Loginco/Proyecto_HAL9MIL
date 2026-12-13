from django.contrib import admin
from .models import CorreoEntrante, DocumentoVacio, Naviera, Notificacion, Patio, PreAltaEvento, PreAltaVacio


class PreAltaEventoInline(admin.TabularInline):
    model = PreAltaEvento
    extra = 0
    can_delete = False
    readonly_fields = ['estado_anterior', 'estado_nuevo', 'usuario', 'fuente', 'detalles', 'creado_en']

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Naviera)
class NavieraAdmin(admin.ModelAdmin):
    list_display = ['nombre', 'code', 'owner_codes', 'dominio_correo', 'dias_libres_default', 'canal_prealta', 'activo']
    list_filter = ['canal_prealta', 'activo']
    search_fields = ['nombre', 'code', 'owner_codes', 'dominio_correo']


@admin.register(Patio)
class PatioAdmin(admin.ModelAdmin):
    list_display = ['nombre', 'ubicacion', 'activo']
    list_filter = ['activo']
    search_fields = ['nombre', 'ubicacion']


@admin.register(PreAltaVacio)
class PreAltaVacioAdmin(admin.ModelAdmin):
    list_display = ['contenedor', 'referencia', 'naviera', 'estado', 'requiere_revision', 'folio', 'fecha_limite', 'creado_en']
    list_filter = ['estado', 'requiere_revision', 'naviera', 'patio']
    search_fields = ['contenedor', 'referencia__num_refe', 'folio', 'bl']
    # El estado solo cambia con vacios.estados.transicionar (valida y deja bitacora).
    readonly_fields = ['estado', 'requiere_revision', 'motivos_revision', 'creado_en', 'actualizado_en']
    raw_id_fields = ['referencia', 'contenedor_casa']
    inlines = [PreAltaEventoInline]


@admin.register(PreAltaEvento)
class PreAltaEventoAdmin(admin.ModelAdmin):
    """Bitacora inmutable: solo lectura."""
    list_display = ['pre_alta', 'estado_anterior', 'estado_nuevo', 'fuente', 'usuario', 'creado_en']
    list_filter = ['fuente', 'estado_nuevo']
    search_fields = ['pre_alta__contenedor', 'detalles']

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Notificacion)
class NotificacionAdmin(admin.ModelAdmin):
    list_display = ['tipo', 'canal', 'destinatario', 'estado', 'creado_en', 'enviado_en']
    list_filter = ['estado', 'canal', 'tipo']
    search_fields = ['destinatario', 'clave_dedupe', 'mensaje']


class DocumentoVacioInline(admin.TabularInline):
    model = DocumentoVacio
    extra = 0
    can_delete = False
    fields = ['archivo', 'tipo_documento', 'estado_procesamiento', 'hash_archivo', 'creado_en']
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(CorreoEntrante)
class CorreoEntranteAdmin(admin.ModelAdmin):
    list_display = ['asunto', 'remitente', 'procesado', 'creado_en']
    list_filter = ['procesado']
    search_fields = ['asunto', 'remitente', 'message_id', 'cuerpo_texto']
    readonly_fields = ['message_id', 'remitente', 'destinatario', 'asunto', 'cuerpo_texto', 'cuerpo_html', 'creado_en']
    inlines = [DocumentoVacioInline]

    def has_add_permission(self, request):
        return False


@admin.register(DocumentoVacio)
class DocumentoVacioAdmin(admin.ModelAdmin):
    list_display = ['id', 'tipo_documento', 'estado_procesamiento', 'pre_alta', 'correo', 'creado_en']
    list_filter = ['estado_procesamiento', 'tipo_documento']
    search_fields = ['hash_archivo', 'pre_alta__contenedor']
    raw_id_fields = ['correo', 'pre_alta']

    def has_add_permission(self, request):
        return False
