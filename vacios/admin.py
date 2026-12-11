from django.contrib import admin
from .models import Naviera, Patio, PreAltaVacio, PreAltaEvento, Notificacion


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
