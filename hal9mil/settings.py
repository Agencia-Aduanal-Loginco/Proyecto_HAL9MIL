from pathlib import Path
from dotenv import load_dotenv
import os
import sys
import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / '.env')

SECRET_KEY = os.getenv('SECRET_KEY', 'django-insecure-hal9mil-change-in-production-xoyoc-loginco-2026')

DEBUG = os.getenv('DEBUG', 'True').lower() in ('true', '1', 'yes')

ALLOWED_HOSTS = os.getenv('ALLOWED_HOSTS', '*').split(',')

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django_apscheduler',
    'core',
    'referencias',
    'glosa',
    'reportes',
    'whatsapp',
    'clientes',
    'finanzas',
    'vacios',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'hal9mil.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'hal9mil.wsgi.application'

# ── Base de datos ─────────────────────────────────────────────────────────────
# En producción se usa DBURL (PostgreSQL en DigitalOcean).
# En desarrollo local, si no hay DBURL, cae a SQLite.
db_url = os.getenv('DBURL') or f'sqlite:///{BASE_DIR / "db.sqlite3"}'
DATABASES = {
    'default': dj_database_url.parse(db_url, conn_max_age=600)
}

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
]

LANGUAGE_CODE = 'es-mx'
TIME_ZONE = 'America/Mexico_City'
USE_I18N = True
USE_TZ = True

# ── Archivos estáticos ────────────────────────────────────────────────────────
STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_STORAGE = 'whitenoise.storage.CompressedManifestStaticFilesStorage'

# ── Archivos de usuario (XMLs CFDI de proveedores) ───────────────────────────
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

# ── DigitalOcean Spaces (solo si USE_SPACES=True; si no, disco local) ────────
USE_SPACES = os.getenv('USE_SPACES', 'False').lower() in ('true', '1', 'yes')

if USE_SPACES:
    AWS_ACCESS_KEY_ID = os.getenv('DO_SPACES_ACCESS_KEY', '')
    AWS_SECRET_ACCESS_KEY = os.getenv('DO_SPACES_SECRET_KEY', '')
    AWS_STORAGE_BUCKET_NAME = os.getenv('DO_SPACES_BUCKET_NAME', '')
    AWS_S3_ENDPOINT_URL = os.getenv('DO_SPACES_ENDPOINT_URL', '')
    AWS_S3_REGION_NAME = os.getenv('DO_SPACES_REGION', '')
    AWS_S3_CUSTOM_DOMAIN = os.getenv('DO_SPACES_CDN_ENDPOINT', '') or None

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

LOGIN_URL = '/login/'
LOGIN_REDIRECT_URL = '/'
LOGOUT_REDIRECT_URL = '/login/'

# ── Identidad de la agencia (usada en asuntos y plantillas de correo) ────────
NOMBRE_AGENCIA = os.getenv('NOMBRE_AGENCIA', 'Loginco Corporativo')
GLOSA_NOMBRE_AGENCIA = os.getenv('GLOSA_NOMBRE_AGENCIA', 'Loginco')

# ── Glosa IA (app glosa) ─────────────────────────────────────────────────────
# Jev (clasificación) lee JEV_AI_API_KEY / TYPESAFE_API_KEY, JEV_API_URL y
# JEV_MODEL directo del entorno. Claude (extracción) usa ANTHROPIC_API_KEY,
# IA_HABILITADA e IA_MODELO_EXTRACCION. Costos opcionales por millón de tokens:
# IA_COSTO_ENTRADA_USD_MTOK / IA_COSTO_SALIDA_USD_MTOK.
GLOSA_PROCESAMIENTO_ASINCRONO = os.getenv('GLOSA_PROCESAMIENTO_ASINCRONO', 'True').lower() in ('true', '1', 'yes')
GLOSA_MAX_MB = int(os.getenv('GLOSA_MAX_MB', '25'))
GLOSA_MINUTOS_ATORADO = int(os.getenv('GLOSA_MINUTOS_ATORADO', '10'))
# Las pruebas procesan en línea (sin hilos) para verificar el resultado.
if len(sys.argv) > 1 and sys.argv[1] == 'test':
    GLOSA_PROCESAMIENTO_ASINCRONO = False

# ── Vacíos / pre-altas (app vacios) ───────────────────────────────────────────
VACIOS_DIAS_LIBRES_DEFAULT = int(os.getenv('VACIOS_DIAS_LIBRES_DEFAULT', '7'))
VACIOS_DIAS_VENTANA_DETECCION = int(os.getenv('VACIOS_DIAS_VENTANA_DETECCION', '30'))
# Modo de verificación B/L: SOMBRA (solo calcula, no cambia estados), CANDADO (bloquea LISTA), ACTIVO (completo).
VACIOS_VERIFICACION_BL_MODO = os.getenv('VACIOS_VERIFICACION_BL_MODO', 'SOMBRA')
# Solo en modo ACTIVO: las pre-altas creadas antes de esta fecha (AAAA-MM-DD) no cambian de estado.
VACIOS_VERIFICACION_BL_DESDE = os.getenv('VACIOS_VERIFICACION_BL_DESDE', '')
# Destinatarios de alertas (E.164 separados por coma) y del resumen diario (correos).
VACIOS_WHATSAPP_COORDINADORES = os.getenv('VACIOS_WHATSAPP_COORDINADORES', '')
VACIOS_EMAILS_RESUMEN = os.getenv('VACIOS_EMAILS_RESUMEN', '')
# Plantilla de WhatsApp aprobada por Meta para alertas de vencimiento.
TWILIO_CONTENT_SID_VACIO_VENCE = os.getenv('TWILIO_CONTENT_SID_VACIO_VENCE', '')
# Basic Auth del webhook SendGrid Inbound Parse (/vacios/inbound/).
VACIOS_INBOUND_USER = os.getenv('VACIOS_INBOUND_USER', '')
VACIOS_INBOUND_PASS = os.getenv('VACIOS_INBOUND_PASS', '')
# API de Loginco; sin ambas variables el gateway no envía nada (folio manual).
LOGINCO_API_URL = os.getenv('LOGINCO_API_URL', '')
LOGINCO_API_KEY = os.getenv('LOGINCO_API_KEY', '')

# ── Email (SendGrid SMTP) ─────────────────────────────────────────────────────
EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
EMAIL_HOST = 'smtp.sendgrid.net'
EMAIL_PORT = 587
EMAIL_USE_TLS = True
EMAIL_HOST_USER = 'apikey'
EMAIL_HOST_PASSWORD = os.getenv('SENDGRID_KEY', '')
DEFAULT_FROM_EMAIL = os.getenv('FROM_EMAIL', 'noreply@loginco.com.mx')

# API key para envíos vía SendGrid Web API (cuenta de gastos); mismo secreto
# que usa el SMTP de arriba.
SENDGRID_API_KEY = os.getenv('SENDGRID_API_KEY', '')

# Llave pública del Signed Event Webhook de SendGrid (tracking de entregas)
SENDGRID_WEBHOOK_PUBLIC_KEY = os.getenv('SENDGRID_WEBHOOK_PUBLIC_KEY', '')

# ── Inteligencia Artificial (Anthropic Claude) ────────────────────────────────
ANTHROPIC_API_KEY = os.getenv('ANTHROPIC_API_KEY', '')
IA_HABILITADA = os.getenv('IA_HABILITADA', 'False').lower() in ('true', '1', 'yes')
IA_SCORE_MINIMO_CLAUDE = os.getenv('IA_SCORE_MINIMO_CLAUDE', 'ALTO')

# ── APScheduler ───────────────────────────────────────────────────────────────
APSCHEDULER_DATETIME_FORMAT = 'N j, Y, f:s a'
APSCHEDULER_RUN_NOW_TIMEOUT = 25

# ── Sync Agent ────────────────────────────────────────────────────────────────
# Token compartido con el agente local en Windows (sync_agent/.env)
SYNC_SECRET_KEY = os.getenv('SYNC_SECRET_KEY', '')

# ── WhatsApp (Twilio) ─────────────────────────────────────────────────────────
TWILIO_ACCOUNT_SID        = os.getenv('TWILIO_ACCOUNT_SID', '')
TWILIO_AUTH_TOKEN         = os.getenv('TWILIO_AUTH_TOKEN', '')
# Número Twilio remitente: whatsapp:+14155238886 (sandbox) o número aprobado
TWILIO_WHATSAPP_FROM      = os.getenv('TWILIO_WHATSAPP_FROM', '')
# Número administrador que recibe notificaciones proactivas
TWILIO_WHATSAPP_TO_ADMIN  = os.getenv('TWILIO_WHATSAPP_TO_ADMIN', '')
# Números autorizados para usar el bot (vacío = todos)
TWILIO_WHATSAPP_ALLOWED_NUMBERS = [
    n.strip() for n in os.getenv('TWILIO_WHATSAPP_ALLOWED_NUMBERS', '').split(',') if n.strip()
]
# Content SIDs de las plantillas aprobadas por Meta
TWILIO_CONTENT_SID_SEMANAL = os.getenv('TWILIO_CONTENT_SID_SEMANAL', 'HX536693221fc86f35f02546763eb81888')
TWILIO_CONTENT_SID_MENSUAL    = os.getenv('TWILIO_CONTENT_SID_MENSUAL',    'HX1607f5f787da17354ce04e7f8f9528af')
TWILIO_CONTENT_SID_IA_HAL9MIL = os.getenv('TWILIO_CONTENT_SID_IA_HAL9MIL', 'HX1495d5e097d913edca34109f4336e012')

# ── Modulación Bitácora Kasu (Capturistas) ───────────────────────────────────
# Emails fallback para resolver_destinatario cuando no hay PerfilUsuario vinculado
MODULACION_FALLBACK_EMAILS = [
    email.strip() for email in os.getenv('MODULACION_FALLBACK_EMAILS', '').split(',')
    if email.strip()
]

# URL y token para envíos de modulación a BitacoraKasu
BITACORAKASU_MODULACION_URL = os.getenv('BITACORAKASU_MODULACION_URL', '')
BITACORAKASU_API_TOKEN      = os.getenv('BITACORAKASU_API_TOKEN', '')

# CVE_CAAT (clave de agente aduanal/terminal) que identifica a Transportes
# Kasu en SAAIO_DODA.CVE_CAAT — filtra qué DODAs se sincronizan.
CVE_CAAT_KASU = '3B74'

# ── Seguridad HTTPS (solo en producción) ──────────────────────────────────────
# App Platform termina SSL en el load balancer y pasa HTTP internamente.
if not DEBUG:
    SECURE_PROXY_SSL_HEADER    = ('HTTP_X_FORWARDED_PROTO', 'https')
    SESSION_COOKIE_SECURE      = True
    CSRF_COOKIE_SECURE         = True
    SECURE_HSTS_SECONDS        = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
# Seguridad
SECURE_BROWSER_XSS_FILTER = True
SECURE_CONTENT_TYPE_NOSNIFF = True
_csrf_raw = os.getenv('CSRF_TRUSTED_ORIGINS')
CSRF_TRUSTED_ORIGINS = _csrf_raw.split(',') if _csrf_raw else ['https://*.ondigitalocean.app']