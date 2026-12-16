"""
Django settings
"""
import os
from pathlib import Path
from datetime import timedelta

from django.core.exceptions import ImproperlyConfigured
from django.utils.csp import CSP

BASE_DIR = Path(__file__).resolve().parent.parent


def env_list(name, default=""):
    return [x.strip() for x in os.environ.get(name, default).split(",") if x.strip()]


# --- Podstawy / bezpieczeństwo ---------------------------------------------
DEBUG = os.environ.get("DJANGO_DEBUG", "0") == "1"

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY")
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = "dev-only-insecure-key"
    else:
        raise ImproperlyConfigured("Ustaw zmienną środowiskową DJANGO_SECRET_KEY.")

# Publiczna domena + FQDN Container App (potrzebny dla probe Application Gateway)
PROD_HOSTS = "absolutecinema.cloud,www.absolutecinema.cloud"
PROD_ORIGINS = "https://absolutecinema.cloud,https://www.absolutecinema.cloud"
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1" if DEBUG else PROD_HOSTS)
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS", "" if DEBUG else PROD_ORIGINS)

# Za Application Gateway (TLS kończy się na bramie)
BEHIND_PROXY = os.environ.get("DJANGO_BEHIND_PROXY", "0" if DEBUG else "1") == "1"
if BEHIND_PROXY:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_SCHEME", "https")
    USE_X_FORWARDED_HOST = True  # wymaga reguły rewrite X-Forwarded-Host na bramie

# Adres panelu admina (na produkcji ustaw własny, np. "panel-x7k2/"; musi kończyć się "/")
ADMIN_URL = os.environ.get("DJANGO_ADMIN_URL", "admin/")

# --- Ciasteczka ------------------------------------------------------------
_secure_cookies = os.environ.get("DJANGO_SECURE_COOKIES", "0" if DEBUG else "1") == "1"
SESSION_COOKIE_SECURE = _secure_cookies      # tylko przez HTTPS
CSRF_COOKIE_SECURE = _secure_cookies
SESSION_COOKIE_HTTPONLY = True               # JavaScript nie odczyta ciasteczka sesji
CSRF_COOKIE_HTTPONLY = True                  # aplikacja nie czyta CSRF z JS (tylko {% csrf_token %})
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_FAILURE_VIEW = "kino.views.csrf_failure"   # loguje próby ataku CSRF i pokazuje czytelny komunikat
if _secure_cookies:
    # Prefiks __Host-: przeglądarka przyjmie ciasteczko tylko z flagą Secure, Path=/ i bez Domain
    SESSION_COOKIE_NAME = "__Host-sessionid"
    CSRF_COOKIE_NAME = "__Host-csrftoken"

# --- Sesje -----------------------------------------------------------------
SESSION_COOKIE_AGE = int(os.environ.get("SESSION_IDLE_SECONDS", 15 * 60))  # wygasa po bezczynności
SESSION_SAVE_EVERY_REQUEST = True            # każda aktywność przesuwa wygaśnięcie
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_ABSOLUTE_TIMEOUT = int(os.environ.get("SESSION_ABSOLUTE_SECONDS", 8 * 3600))  # twardy limit
SESSION_ROTATE_EVERY = int(os.environ.get("SESSION_ROTATE_SECONDS", 15 * 60))  # nowy token co N s

# --- Reset hasła -----------------------------------------------------------
PASSWORD_RESET_TIMEOUT = int(os.environ.get("PASSWORD_RESET_TIMEOUT", 10 * 60))  # 10 minut

# --- Nagłówki i HTTPS ------------------------------------------------------
# SECURE_SSL_REDIRECT celowo wyłączone: przekierowanie HTTP->HTTPS robi Application Gateway,
# a probe działa po HTTP. HSTS Django wysyła tylko w odpowiedziach HTTPS.
SECURE_HSTS_SECONDS = int(os.environ.get("DJANGO_HSTS_SECONDS", "0" if DEBUG else "31536000"))  # 1 rok
SECURE_HSTS_INCLUDE_SUBDOMAINS = SECURE_HSTS_SECONDS > 0
SECURE_HSTS_PRELOAD = os.environ.get("DJANGO_HSTS_PRELOAD", "0") == "1"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
# Świadome decyzje (patrz komentarze wyżej), więc `check --deploy` ich nie zgłasza:
#  W008 - przekierowanie HTTP->HTTPS robi Application Gateway,
#  W021 - HSTS preload jest nieodwracalny, włączamy go ręcznie (DJANGO_HSTS_PRELOAD=1).
SILENCED_SYSTEM_CHECKS = ["security.W008", "security.W021"]

_csp_policy = {
    "default-src": [CSP.SELF],
    "script-src": [CSP.SELF],
    "style-src": [CSP.SELF],
    "img-src": [CSP.SELF],
    "font-src": [CSP.SELF],
    "connect-src": [CSP.SELF],
    "object-src": [CSP.NONE],
    "base-uri": [CSP.SELF],
    "form-action": [CSP.SELF],
    "frame-ancestors": [CSP.NONE],
}
if os.environ.get("DJANGO_CSP_REPORT_ONLY", "0") == "1":
    SECURE_CSP_REPORT_ONLY = _csp_policy   # tryb awaryjny: tylko raportuje, nie blokuje
else:
    SECURE_CSP = _csp_policy

# --- Limity danych od użytkownika ------------------------------------------
DATA_UPLOAD_MAX_MEMORY_SIZE = 1_000_000      # treść żądania bez plików (1 MB)
DATA_UPLOAD_MAX_NUMBER_FIELDS = 200
FILE_UPLOAD_MAX_MEMORY_SIZE = 2_621_440

# --- Aplikacje i middleware ------------------------------------------------
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'kino',
    'axes',
    'auditlog',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.middleware.csp.ContentSecurityPolicyMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',  # pliki statyczne bez NGINX
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    # Muszą być PO SessionMiddleware, AuthenticationMiddleware i MessageMiddleware (używają ich)
    'kino.middleware.SessionSecurityMiddleware',   # limit sesji, rotacja tokenu, monitoring
    'kino.middleware.SecurityHeadersMiddleware',   # Permissions-Policy, no-store dla zalogowanych
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'axes.middleware.AxesMiddleware',
    'auditlog.middleware.AuditlogMiddleware',
]

ROOT_URLCONF = 'config.urls'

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

WSGI_APPLICATION = 'config.wsgi.application'

# --- Baza danych (Azure Database for PostgreSQL) ---------------------------
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.environ.get('DB_NAME', 'Aplikacja_Web'),
        'USER': os.environ.get('DB_USER', 'postgres'),
        'PASSWORD': os.environ.get('DB_PASSWORD', 'test123' if DEBUG else ''),
        'HOST': os.environ.get('DB_HOST', 'localhost'),
        'PORT': os.environ.get('DB_PORT', '5432'),
        'CONN_MAX_AGE': 60,
        'CONN_HEALTH_CHECKS': True,
        # W Azure ustaw DB_SSLMODE=require
        'OPTIONS': {'sslmode': os.environ.get('DB_SSLMODE', 'prefer')},
    }
}

# Maksymalna długość hasła: jeden limit dla rejestracji, zmiany, resetu i logowania.
# Za długie hasło jest odrzucane z komunikatem, nigdy obcinane (OWASP ASVS 5.0 V6.2.8).
PASSWORD_MAX_LENGTH = 128

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
     'OPTIONS': {'min_length': 10}},
    {'NAME': 'kino.validators.MaximumLengthValidator',
     'OPTIONS': {'max_length': PASSWORD_MAX_LENGTH}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

# --- Pliki statyczne (WhiteNoise) ------------------------------------------
STATIC_URL = 'static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'  # tu ląduje collectstatic (w obrazie Dockera)

# --- Media: Azure Blob Storage (prywatny) albo dysk lokalnie ----------------
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

AZURE_ACCOUNT = os.environ.get("AZURE_STORAGE_ACCOUNT")
AZURE_CONN_STR = os.environ.get("AZURE_STORAGE_CONNECTION_STRING")  # tylko np. do Azurite

if AZURE_ACCOUNT or AZURE_CONN_STR:
    _azure_options = {
        "azure_container": os.environ.get("AZURE_STORAGE_CONTAINER", "media"),
        "overwrite_files": False,
    }
    if AZURE_CONN_STR:
        _azure_options["connection_string"] = AZURE_CONN_STR
    else:
        # Managed Identity - bez kluczy i haseł. Przy user-assigned ustaw też AZURE_CLIENT_ID.
        from azure.identity import DefaultAzureCredential
        _azure_options["account_name"] = AZURE_ACCOUNT
        _azure_options["token_credential"] = DefaultAzureCredential()
    _default_storage = {
        "BACKEND": "storages.backends.azure_storage.AzureStorage",
        "OPTIONS": _azure_options,
    }
else:
    _default_storage = {"BACKEND": "django.core.files.storage.FileSystemStorage"}

STORAGES = {
    "default": _default_storage,
    "staticfiles": {
        "BACKEND": (
            "django.contrib.staticfiles.storage.StaticFilesStorage" if DEBUG
            else "whitenoise.storage.CompressedManifestStaticFilesStorage"
        ),
    },
}

# --- E-mail ----------------------------------------------------------------
# --- E-mail ----------------------------------------------------------------
# W Azure: EMAIL_HOST=smtp.gmail.com (+ EMAIL_HOST_USER, EMAIL_HOST_PASSWORD z sekretu).
# Bez EMAIL_HOST maile trafiają na konsolę (lokalnie i w testach).
if os.environ.get("EMAIL_HOST"):
    MAILERS = {
        "default": {
            "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
            "OPTIONS": {
                "host": os.environ["EMAIL_HOST"],
                "port": int(os.environ.get("EMAIL_PORT", "587")),
                "username": os.environ.get("EMAIL_HOST_USER", ""),
                "password": os.environ.get("EMAIL_HOST_PASSWORD", ""),
                "use_tls": True,
                "timeout": 10,
            },
        }
    }
else:
    MAILERS = {"default": {"BACKEND": "django.core.mail.backends.console.EmailBackend"}}

DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "noreply@absolutecinema.cloud")

# --- Logowanie / axes ------------------------------------------------------
AUTHENTICATION_BACKENDS = [
    'axes.backends.AxesStandaloneBackend',
    'django.contrib.auth.backends.ModelBackend',
]

AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = timedelta(minutes=5)
# Blokada pary login + IP: atakujący z zewnątrz nie zablokuje cudzego konta dla wszystkich
AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]
AXES_CLIENT_IP_CALLABLE = "kino.utils.client_ip"   # prawdziwy IP zza Application Gateway
AXES_RESET_ON_SUCCESS = True
AXES_LOCKOUT_CALLABLE = 'kino.views.custom_lockout_response'

LOGIN_URL = 'login'
LOGIN_REDIRECT_URL = 'index'
LOGOUT_REDIRECT_URL = 'index'

# --- Logi: stdout -> Container Apps -> Log Analytics -----------------------
LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "std": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "std"},
    },
    "root": {"handlers": ["console"], "level": "WARNING"},
    "loggers": {
        "kino": {"handlers": ["console"], "level": LOG_LEVEL, "propagate": False},
        # Zdarzenia bezpieczeństwa (logowania, sesje, reset hasła, odmowy dostępu)
        "kino.security": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "axes": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "django.request": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "django.security": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        # SDK Azure na INFO loguje każde żądanie HTTP do Bloba - za dużo szumu
        "azure": {"handlers": ["console"], "level": "WARNING", "propagate": False},
    },
}
