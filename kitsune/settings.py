"""Django settings for kitsune project."""

import base64
import datetime
import hashlib
import json
import logging
import os
import platform
import re

import dj_database_url
import django_cache_url
from csp.constants import NONCE, NONE, SELF, UNSAFE_EVAL, UNSAFE_INLINE
from decouple import Csv, config

from kitsune.celery_beat import PERIODIC_TASKS_ALL, PERIODIC_TASKS_PRODUCTION_ONLY
from kitsune.lib.sumo_locales import LOCALES

DEBUG = config("DEBUG", default=False, cast=bool)
DEV = config("DEV", default=False, cast=bool)
TEST = config("TEST", default=False, cast=bool)
STAGE = config("STAGE", default=False, cast=bool)

# TODO
# LOG_LEVEL = config('LOG_LEVEL', default='INFO', cast=labmda x: getattr(logging, x))
LOG_LEVEL = config("LOG_LEVEL", default=logging.INFO)
# Set to 'json' for MozLog format (https://wiki.mozilla.org/Firefox/Services/Logging)
LOG_FORMAT = config("LOG_FORMAT", default="")

ENABLE_REMOTE_ADDR_LOGGING = config("ENABLE_REMOTE_ADDR_LOGGING", default=False, cast=bool)

SYSLOG_TAG = "http_sumo_app"

# Repository directory.
ROOT = os.path.dirname(os.path.dirname(__file__))

# Dockerflow's `/__version__` view reads `version.json` from `settings.BASE_DIR`
# (see dockerflow.django.views.version). CI writes that file to the repo root,
# which is `ROOT`, so point BASE_DIR there. Without this the view raises
# AttributeError and `/__version__` returns a 500.
BASE_DIR = ROOT

# Django project directory.
PROJECT_ROOT = os.path.dirname(__file__)

PROJECT_MODULE = "kitsune"


# path bases things off of ROOT
def path(*parts):
    return os.path.abspath(os.path.join(ROOT, *parts))


# Read-only mode setup.
READ_ONLY = config("READ_ONLY", default=False, cast=bool)
ENABLE_VARY_NOCACHE_MIDDLEWARE = config(
    "ENABLE_VARY_NOCACHE_MIDDLEWARE", default=READ_ONLY, cast=bool
)

ADMINS = (
    # ('Your Name', 'your_email@domain.com'),
)

MANAGERS = ADMINS


DATABASES = {"default": config("DATABASE_URL", cast=dj_database_url.parse)}

if DATABASES["default"]["ENGINE"] == "django.db.backends.postgresql":
    # Django 5.1+ Native Connection Pooling with psycopg3
    # CRITICAL: CONN_MAX_AGE must be 0 when using pool
    DATABASES["default"]["CONN_MAX_AGE"] = 0
    DATABASES["default"]["CONN_HEALTH_CHECKS"] = config(
        "CONN_HEALTH_CHECKS", default=True, cast=bool
    )

    # Configure connection pooling to prevent exhaustion
    # Max connections capacity: 100 pods x 3 workers x 2 max + 16 celery x 2 = 632 connections
    # Database connection limit: 800 (leaves 168 connection headroom = 21% buffer)
    DATABASES["default"]["OPTIONS"] = {
        "connect_timeout": config("DB_CONNECT_TIMEOUT", default=10, cast=int),
        "pool": {
            # Minimum connections per worker (keep some warm)
            "min_size": config("DB_POOL_MIN_SIZE", default=1, cast=int),
            # Maximum connections per worker (prevents exhaustion)
            "max_size": config("DB_POOL_MAX_SIZE", default=2, cast=int),
            # How long idle connections stay in pool (seconds)
            "max_idle": config("DB_POOL_MAX_IDLE", default=300, cast=float),
            # Recycle connections after this time (seconds)
            "max_lifetime": config("DB_POOL_MAX_LIFETIME", default=3600, cast=float),
            # How long to wait for a connection from pool (seconds)
            "timeout": config("DB_POOL_TIMEOUT", default=30, cast=float),
        },
    }

# Cache Settings
CACHES = {
    "default": config("CACHE_URL", default="locmem://", cast=django_cache_url.parse),
    "product-details": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "product-details",
        "OPTIONS": {
            "MAX_ENTRIES": 200,  # currently 104 json files
            "CULL_FREQUENCY": 4,  # 1/4 entries deleted if max reached
        },
    },
}
CACHE_SHORT_TIMEOUT = config("CACHE_SHORT_TIMEOUT", cast=int, default=60 * 60)  # 1 hour
CACHE_MEDIUM_TIMEOUT = config("CACHE_MEDIUM_TIMEOUT", cast=int, default=60 * 60 * 3)  # 3 hours
CACHE_LONG_TIMEOUT = config("CACHE_LONG_TIMEOUT", cast=int, default=60 * 60 * 24)  # 24 hours

CACHE_MIDDLEWARE_SECONDS = config(
    "CACHE_MIDDLEWARE_SECONDS", default=(2 * 60 * 60) if READ_ONLY else 0, cast=int
)

# Setting this to the Waffle version.
WAFFLE_CACHE_PREFIX = "w2.1:"
# User agent cache settings
USER_AGENTS_CACHE = "default"
# Addresses email comes from
DEFAULT_FROM_EMAIL = config("DEFAULT_FROM_EMAIL", default="notifications@support.mozilla.org")
DEFAULT_REPLY_TO_EMAIL = config("DEFAULT_REPLY_TO_EMAIL", default="no-reply@mozilla.org")
SERVER_EMAIL = config("SERVER_EMAIL", default="server-error@support.mozilla.org")

PLATFORM_NAME = platform.node()
K8S_DOMAIN = config("K8S_DOMAIN", default="")

# Local time zone for this installation. Choices can be found here:
# http://en.wikipedia.org/wiki/List_of_tz_zones_by_name
# although not all choices may be available on all operating systems.
# If running in a Windows environment this must be set to the same as your
# system time zone.
TIME_ZONE = config("TIME_ZONE", default="US/Pacific")

# Enable timezone-aware datetimes (default changed to True in Django 5.0)
USE_TZ = config("USE_TZ", default=True, cast=bool)

# Language code for this installation. All choices can be found here:
# http://www.i18nguy.com/unicode/language-identifiers.html
LANGUAGE_CODE = "en-US"

# Supported languages
# Note: We periodically add locales to this list and it is easier to
# review with changes with one locale per line.
SUMO_LANGUAGES = (
    "af",
    "ar",
    "az",
    "bg",
    "bn",
    "bs",
    "ca",
    "cs",
    "da",
    "de",
    "el",
    "en-US",
    "es",
    "et",
    "eu",
    "fa",
    "fi",
    "fr",
    "fy-NL",
    "ga-IE",
    "gl",
    "gn",
    "gu-IN",
    "he",
    "hi-IN",
    "hr",
    "hu",
    "dsb",
    "hsb",
    "id",
    "it",
    "ja",
    "ka",
    "km",
    "kn",
    "ko",
    "lt",
    "mk",
    "ml",
    "ms",
    "ne-NP",
    "nl",
    "no",
    "pl",
    "pt-BR",
    "pt-PT",
    "ro",
    "ru",
    "si",
    "sk",
    "sl",
    "sq",
    "sr",
    "sw",
    "sv",
    "ta",
    "ta-LK",
    "te",
    "th",
    "tr",
    "uk",
    "ur",
    "vi",
    "wo",
    "xh",
    "xx",  # This is a test locale
    "zh-CN",
    "zh-TW",
)

# Modifies the locale to fallback to, for these locales.
# By default all locales (including the fallback locale)
# will fallback to en (unless it is also a key in this dict).
FALLBACK_LANGUAGES = {
    "fy-NL": "fy",
    "zh-CN": "zh-Hans",
    "zh-TW": "zh-Hant",
}

# These languages will get a wiki page instead of the product and topic pages.
SIMPLE_WIKI_LANGUAGES = [
    "az",
    "et",
    "ga-IE",
    "gl",
    "kn",
    "ml",
]

# Languages that should show up in language switcher.
LANGUAGE_CHOICES = tuple([(lang, LOCALES[lang].native) for lang in SUMO_LANGUAGES if lang != "xx"])
LANGUAGE_CHOICES_ENGLISH = tuple(
    [(lang, LOCALES[lang].english) for lang in SUMO_LANGUAGES if lang != "xx"]
)
LANGUAGES_DICT = {i.lower(): LOCALES[i].native for i in SUMO_LANGUAGES}
LANGUAGES = list(LANGUAGES_DICT.items())

LANGUAGE_URL_MAP = {i.lower(): i for i in SUMO_LANGUAGES}

# Locales that are known but unsupported. Keys are the locale, values
# are an optional fallback locale, or None, to use the LANGUAGE_CODE.
NON_SUPPORTED_LOCALES = {
    "ach": None,
    "ak": None,
    "an": "es",
    "as": None,
    "ast": "es",
    "be": "ru",
    "bm": "fr",
    "bn-BD": "bn",
    "bn-IN": "bn",
    "br": "fr",
    "cak": None,
    "csb": "pl",
    "co": None,
    "cy": None,
    "ee": None,
    "eo": None,
    "ff": None,
    "fur": "it",
    "gd": None,
    "ha": None,
    "hy-AM": None,
    "ig": None,
    "ilo": None,
    "ia": None,
    "in": "id",
    "is": None,
    "iw": "he",
    "iw-IL": "he",
    "kab": None,
    "kk": None,
    "lg": None,
    "lij": "it",
    "ln": "fr",
    "lo": None,
    "ltg": None,
    "lv": None,
    "mai": None,
    "mg": "fr",
    "mn": None,
    "mr": None,
    "my": None,
    "nb-NO": "no",
    "nn-NO": "no",
    "nso": None,
    "oc": "fr",
    "or": None,
    "pa-IN": None,
    "rm": None,
    "rw": None,
    "sc": "it",
    "sco": None,
    "sah": None,
    "son": None,
    "su": None,
    "sv-SE": "sv",
    "szl": "pl",
    "tl": None,
    "tn": None,
    "trs": "es",
    "uz": None,
    "yo": None,
    "zu": None,
}

# Locales we stopped supporting. The delete_locale_content command deletes their content.
REMOVED_LOCALES = (
    "bm",
    "ee",
    "ha",
    "ig",
    "ln",
    "mg",
    "tn",
    "yo",
    "zu",
)

ES_LOCALE_ANALYZERS = {
    "ar": "arabic",
    "bg": "bulgarian",
    "ca": "snowball-catalan",
    "cs": "czech",
    "da": "snowball-danish",
    "de": "snowball-german",
    "en-US": "snowball-english",
    "es": "snowball-spanish",
    "eu": "snowball-basque",
    "fa": "persian",
    "fi": "snowball-finnish",
    "fr": "snowball-french",
    "hi-IN": "hindi",
    "hu": "snowball-hungarian",
    "id": "indonesian",
    "it": "snowball-italian",
    "ja": "cjk",
    "nl": "snowball-dutch",
    "no": "snowball-norwegian",
    "pl": "polish",
    "pt-BR": "snowball-portuguese",
    "pt-PT": "snowball-portuguese",
    "ro": "snowball-romanian",
    "ru": "snowball-russian",
    "sv": "snowball-swedish",
    "th": "thai",
    "tr": "snowball-turkish",
    "zh-CN": "chinese",
    "zh-TW": "chinese",
}

ES_PLUGIN_ANALYZERS = ["polish"]

ES_USE_PLUGINS = config("ES_USE_PLUGINS", default=not DEBUG, cast=bool)

ES_BULK_DEFAULT_TIMEOUT = config("ES_BULK_DEFAULT_TIMEOUT", default=10, cast=float)
ES_BULK_MAX_RETRIES = config("ES_BULK_MAX_RETRIES", default=1, cast=int)

ES_DEFAULT_SQL_CHUNK_SIZE = config("ES_DEFAULT_SQL_CHUNK_SIZE", default=1000, cast=int)
ES_DEFAULT_ELASTIC_CHUNK_SIZE = config("ES_DEFAULT_ELASTIC_CHUNK_SIZE", default=50, cast=int)

# Retrieval (RAG) embeddings. No default backend: an unset value fails closed
# (ImproperlyConfigured) so dev/staging/prod can't silently embed with the fake backend.
# Local and CI set the backend explicitly (.env-dist / .env-test).
RETRIEVAL_EMBEDDING_BACKEND = config("RETRIEVAL_EMBEDDING_BACKEND", default="")
RETRIEVAL_EMBEDDING_MODEL = config("RETRIEVAL_EMBEDDING_MODEL", default="")
RETRIEVAL_EMBEDDING_DIMENSIONS = config("RETRIEVAL_EMBEDDING_DIMENSIONS", default=768, cast=int)
RETRIEVAL_EMBEDDING_BATCH_SIZE = config("RETRIEVAL_EMBEDDING_BATCH_SIZE", default=250, cast=int)
# Per-request deadline. Retrieval-specific Celery limits added with the ingestion tasks bound
# the complete operation across retries and batches.
RETRIEVAL_EMBEDDING_TIMEOUT_SECONDS = config(
    "RETRIEVAL_EMBEDDING_TIMEOUT_SECONDS", default=30, cast=float
)
# Interactive queries get one short attempt and fall back to lexical retrieval when the
# provider is unavailable. Successful exact-query vectors are cached independently.
RETRIEVAL_QUERY_EMBEDDING_TIMEOUT_SECONDS = config(
    "RETRIEVAL_QUERY_EMBEDDING_TIMEOUT_SECONDS", default=2, cast=float
)
RETRIEVAL_QUERY_VECTOR_CACHE_TTL_SECONDS = config(
    "RETRIEVAL_QUERY_VECTOR_CACHE_TTL_SECONDS", default=60 * 60, cast=int
)
# Calibrate these initial retrieval bounds in each serving environment before enabling
# hybrid search.
RETRIEVAL_SEMANTIC_K = config("RETRIEVAL_SEMANTIC_K", default=100, cast=int)
RETRIEVAL_KNN_NUM_CANDIDATES = config("RETRIEVAL_KNN_NUM_CANDIDATES", default=200, cast=int)
RETRIEVAL_RRF_RANK_WINDOW_SIZE = config("RETRIEVAL_RRF_RANK_WINDOW_SIZE", default=100, cast=int)
RETRIEVAL_AUTHORIZATION_OVERFETCH = config(
    "RETRIEVAL_AUTHORIZATION_OVERFETCH", default=5, cast=int
)
RETRIEVAL_MAX_PAGE_OFFSET = config("RETRIEVAL_MAX_PAGE_OFFSET", default=80, cast=int)
RETRIEVAL_LEXICAL_DEFAULT_OPERATOR = config("RETRIEVAL_LEXICAL_DEFAULT_OPERATOR", default="OR")
RETRIEVAL_LEXICAL_MINIMUM_SHOULD_MATCH = config(
    "RETRIEVAL_LEXICAL_MINIMUM_SHOULD_MATCH", default="2<75%"
)
RETRIEVAL_LOCALE_COMPOSITION = config("RETRIEVAL_LOCALE_COMPOSITION", default="combined")
# Fail safely to lexical retrieval until each deployment selects an allowance from its
# provider quota and observed search volume. Local and CI override this with the fake backend.
RETRIEVAL_QUERY_EMBEDDING_RATE = config("RETRIEVAL_QUERY_EMBEDDING_RATE", default="0/s")
RETRIEVAL_KNN_SIMILARITY_FLOORS = config(
    "RETRIEVAL_KNN_SIMILARITY_FLOORS", default="{}", cast=json.loads
)

# Keep deployed lease keys stable; test-worker overrides must retain the "retrieval:" namespace.
RETRIEVAL_LOCK_KEY_PREFIX = "retrieval:lease"
# Retrieval document leases have no background renewer. Keep each retrieval task's Celery
# time limit below this ttl so the lease cannot lapse while the task is running.
RETRIEVAL_LOCK_TTL_SECONDS = config("RETRIEVAL_LOCK_TTL_SECONDS", default=300, cast=float)
# Corpus-wide operator commands can run much longer than one bounded document task. Their
# separate lease keeps the task-safety invariant above independent from migration runtime.
RETRIEVAL_LIFECYCLE_LOCK_TTL_SECONDS = config(
    "RETRIEVAL_LIFECYCLE_LOCK_TTL_SECONDS", default=3600, cast=float
)

# Retrieval ingestion. Independent of ES_LIVE_INDEXING so lexical search and retrieval can be
# enabled separately. Task limits are retrieval-specific by design: a global Celery limit would
# truncate unrelated Kitsune tasks. checks.py enforces
# request deadline < soft < hard < lease ttl.
RETRIEVAL_INGESTION_ENABLED = config("RETRIEVAL_INGESTION_ENABLED", default=False, cast=bool)
RETRIEVAL_LIVE_INDEXING = config("RETRIEVAL_LIVE_INDEXING", default=False, cast=bool)
RETRIEVAL_TASK_SOFT_TIME_LIMIT_SECONDS = config(
    "RETRIEVAL_TASK_SOFT_TIME_LIMIT_SECONDS", default=210, cast=float
)
RETRIEVAL_TASK_TIME_LIMIT_SECONDS = config(
    "RETRIEVAL_TASK_TIME_LIMIT_SECONDS", default=240, cast=float
)

# Bounds on one bulk retrieval task. Documents past either bound move to a follow-up task;
# one document may exceed the input bound so an unusually long article cannot starve forever.
RETRIEVAL_BULK_MAX_DOCUMENTS = config("RETRIEVAL_BULK_MAX_DOCUMENTS", default=50, cast=int)
RETRIEVAL_BULK_MAX_EMBEDDING_INPUTS = config(
    "RETRIEVAL_BULK_MAX_EMBEDDING_INPUTS", default=500, cast=int
)

TEXT_DOMAIN = "messages"

SITE_ID = 1

USE_I18N = True

DB_LOCALIZE = {
    "karma": {
        "Title": {
            "attrs": ["name"],
            "comments": ["This is a karma title."],
        }
    },
    "products": {
        "Product": {
            "attrs": ["title", "description"],
        },
        "Topic": {
            "attrs": ["title", "description"],
        },
        "CuratedBlock": {
            "attrs": ["message"],
        },
        "ZendeskTopic": {
            "attrs": ["form_title"],
            "comments": ["L10n: A reason for contacting support, listed in the support form."],
        },
    },
    "kbadge": {
        "Badge": {
            "attrs": ["title", "description"],
        },
    },
}

# locale is in the kitsune git repo project directory, so that's
# up one directory from the PROJECT_ROOT
if config("SET_LOCALE_PATHS", default=True, cast=bool):
    LOCALE_PATHS = (path("locale"),)

# Use the real robots.txt?
ENGAGE_ROBOTS = config("ENGAGE_ROBOTS", default=not DEBUG, cast=bool)

# Absolute path to the directory that holds media.
# Example: "/home/media/media.lawrence.com/"
MEDIA_ROOT = path("media")
MEDIA_URL = config("MEDIA_URL", default="/media/")
PRIVATE_MEDIA_ROOT = path("media-private")

STATIC_ROOT = path("static")
STATIC_URL = config("STATIC_URL", default="/static/")
STATICFILES_DIRS = (
    path("jsi18n"),  # Collect jsi18n so that it is cache-busted
    path("dist"),
)
STATICFILES_FINDERS = (
    "django.contrib.staticfiles.finders.FileSystemFinder",
    "django.contrib.staticfiles.finders.AppDirectoriesFinder",
)

STORAGES = {
    "default": {
        # Default storage engine - ours does not preserve filenames
        "BACKEND": "kitsune.upload.storage.RenameFileStorage"
    },
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

# Set the TRUSTED_PROXY_COUNT to the number of trusted proxies (load balancers,
# CDN's, etc.) in place prior to the Django instance or Kubernetes service. Each
# of the proxies is assumed to append its IP to the "X-Forwarded-For" HTTP header
# after the real client IP. The real client IP can be preceded by untrusted IPs,
# so "X-Forwarded-For: untrusted-client-ip, ..., real-client-ip, proxy-ip, ...".
TRUSTED_PROXY_COUNT = config("TRUSTED_PROXY_COUNT", cast=int, default=2)


def immutable_file_test(path, url):
    return re.match(r"^.+\.[0-9a-f]{16}\..+$", url)


WHITENOISE_IMMUTABLE_FILE_TEST = immutable_file_test

WEBPACK_LRU_CACHE = 128
if DEV or TEST:
    WEBPACK_LRU_CACHE = 0

# Make this unique, and don't share it with anybody.
SECRET_KEY = config("SECRET_KEY")

_CONTEXT_PROCESSORS = [
    "django.contrib.auth.context_processors.auth",
    "django.template.context_processors.debug",
    "django.template.context_processors.media",
    "django.template.context_processors.static",
    "django.template.context_processors.request",
    "django.contrib.messages.context_processors.messages",
    "kitsune.sumo.context_processors.global_settings",
    "kitsune.sumo.context_processors.i18n",
    "kitsune.sumo.context_processors.aaq_languages",
    "kitsune.sumo.context_processors.current_year",
    "kitsune.sumo.context_processors.static_url_webpack",
    "kitsune.sumo.context_processors.dark_mode",
    "kitsune.messages.context_processors.unread_message_count",
]

TEMPLATES = [
    {
        "BACKEND": "django_jinja.backend.Jinja2",
        "NAME": "jinja2",
        "DIRS": [
            path("dist"),
        ],
        "APP_DIRS": True,
        "OPTIONS": {
            # Use jinja2/ for jinja templates
            "app_dirname": "jinja2",
            # Don't figure out which template loader to use based on
            # file extension
            "match_extension": "",
            "newstyle_gettext": True,
            "context_processors": _CONTEXT_PROCESSORS,
            "undefined": "jinja2.Undefined",
            "extensions": [
                "waffle.jinja.WaffleExtension",
                "jinja2.ext.do",
                "django_jinja.builtins.extensions.CsrfExtension",
                "django_jinja.builtins.extensions.StaticFilesExtension",
                "django_jinja.builtins.extensions.DjangoFiltersExtension",
                "jinja2.ext.i18n",
            ],
            "policies": {
                "ext.i18n.trimmed": True,
            },
        },
    },
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [
            path("dist"),
        ],
        "APP_DIRS": True,
        "OPTIONS": {
            "debug": DEBUG,
            "context_processors": _CONTEXT_PROCESSORS,
        },
    },
]


MIDDLEWARE: tuple[str, ...] = (
    # StripNulCharactersMiddleware must be first in the middleware chain, so
    # we prevent anything else reading request.GET before the cleaning happens.
    "kitsune.sumo.middleware.StripNulCharactersMiddleware",
    "kitsune.sumo.middleware.HostnameMiddleware",
    "allow_cidr.middleware.AllowCIDRMiddleware",
    "kitsune.sumo.middleware.FilterByUserAgentMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    # CSPMiddleware must be above any middleware that renders templates
    # using `request.csp_nonce` (e.g. Forbidden403Middleware), so that on
    # the response phase (which runs in reverse) it is the last to write
    # the CSP header. Otherwise `request.csp_nonce` raises CSPNonceError.
    "kitsune.sumo.middleware.SumoCSPMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "kitsune.sumo.middleware.SetRemoteAddr",
    "kitsune.sumo.middleware.EnforceHostIPMiddleware",
    # VaryNoCacheMiddleware must be above LocaleMiddleware
    # so that it can see the response has a vary on accept-language.
    "kitsune.sumo.middleware.VaryNoCacheMiddleware",
    # LocaleMiddleware requires access to request.user. These two must be
    # loaded before the LocaleMiddleware.
    "commonware.middleware.NoVarySessionMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # This has to come after NoVarySessionMiddleware.
    "django.contrib.messages.middleware.MessageMiddleware",
    # refresh middleware for Mozilla accounts
    "kitsune.sumo.middleware.ValidateAccessTokenMiddleware",
    # refresh middleware for the Admin interface - uses IAM
    "kitsune.sumo.middleware.SUMORefreshIDTokenAdminMiddleware",
    # LocaleMiddleware must be before any middleware that uses
    # sumo.urlresolvers.reverse() to add locale prefixes to URLs.
    "kitsune.sumo.middleware.LocaleMiddleware",
    "kitsune.sumo.middleware.Forbidden403Middleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "kitsune.sumo.middleware.RemoveSlashMiddleware",
    "kitsune.inproduct.middleware.EuBuildMiddleware",
    "kitsune.sumo.middleware.CacheHeadersMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "kitsune.sumo.anonymous.AnonymousIdentityMiddleware",
    "kitsune.sumo.middleware.ReadOnlyMiddleware",
    "kitsune.sumo.middleware.PlusToSpaceMiddleware",
    "kitsune.sumo.middleware.ClientHintsMiddleware",
    "kitsune.sumo.middleware.GeoIPCookieMiddleware",
    "commonware.middleware.ScrubRequestOnException",
    "waffle.middleware.WaffleMiddleware",
    "commonware.middleware.RobotsTagHeader",
    # 'axes.middleware.FailedLoginMiddleware'
    "kitsune.sumo.middleware.InAAQMiddleware",
    "kitsune.users.middleware.LogoutDeactivatedUsersMiddleware",
    "kitsune.users.middleware.LogoutInvalidatedSessionsMiddleware",
    "dockerflow.django.middleware.DockerflowMiddleware",
)

# SecurityMiddleware settings
SECURE_HSTS_SECONDS = config("SECURE_HSTS_SECONDS", default="0", cast=int)
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_BROWSER_XSS_FILTER = config("SECURE_BROWSER_XSS_FILTER", default=True, cast=bool)
SECURE_CONTENT_TYPE_NOSNIFF = config("SECURE_CONTENT_TYPE_NOSNIFF", default=True, cast=bool)
SECURE_SSL_REDIRECT = config("SECURE_SSL_REDIRECT", default=not DEBUG, cast=bool)
SECURE_REDIRECT_EXEMPT = [
    r"^healthz/$",
    r"^readiness/$",
]
SECURE_REFERRER_POLICY = config(
    "SECURE_REFERRER_POLICY", default="strict-origin-when-cross-origin"
)
USE_X_FORWARDED_HOST = config("USE_X_FORWARDED_HOST", default=False, cast=bool)
if config("USE_SECURE_PROXY_HEADER", default=SECURE_SSL_REDIRECT, cast=bool):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# watchman
WATCHMAN_DISABLE_APM = config("WATCHMAN_DISABLE_APM", default=False, cast=bool)
WATCHMAN_CHECKS = (
    "watchman.checks.caches",
    "watchman.checks.databases",
)

# Auth
AUTHENTICATION_BACKENDS: tuple[str, ...] = (
    # This backend is used for the /admin interface
    "kitsune.users.auth.SumoOIDCAuthBackend",
    "kitsune.users.auth.FXAAuthBackend",
    "django.contrib.auth.backends.ModelBackend",
    "guardian.backends.ObjectPermissionBackend",
)
if READ_ONLY:
    AUTHENTICATION_BACKENDS = ("kitsune.sumo.readonlyauth.ReadOnlyBackend",)
    OIDC_ENABLE = False
    ENABLE_ADMIN = False
else:
    OIDC_ENABLE = config("OIDC_ENABLE", default=True, cast=bool)
    ENABLE_ADMIN = config("ENABLE_ADMIN", default=OIDC_ENABLE, cast=bool)

    # Username algo for the oidc lib
    def _username_algo(email):
        """Provide a default username for the user."""
        from kitsune.users.utils import suggest_username

        return suggest_username(email)

    if OIDC_ENABLE:
        OIDC_OP_AUTHORIZATION_ENDPOINT = config("OIDC_OP_AUTHORIZATION_ENDPOINT", default="")
        OIDC_OP_TOKEN_ENDPOINT = config("OIDC_OP_TOKEN_ENDPOINT", default="")
        OIDC_OP_USER_ENDPOINT = config("OIDC_OP_USER_ENDPOINT", default="")
        OIDC_RP_CLIENT_ID = config("OIDC_RP_CLIENT_ID", default="")
        OIDC_RP_CLIENT_SECRET = config("OIDC_RP_CLIENT_SECRET", default="")
        OIDC_CREATE_USER = config("OIDC_CREATE_USER", default=False, cast=bool)
        # Exempt Mozilla accounts urls
        OIDC_EXEMPT_URLS = [
            "users.fxa_authentication_init",
            "users.fxa_authentication_callback",
            "users.fxa_logout_url",
            "users.fxa_webhook",
        ]
        # Mozilla accounts configuration
        FXA_OP_TOKEN_ENDPOINT = config("FXA_OP_TOKEN_ENDPOINT", default="")
        FXA_OP_AUTHORIZATION_ENDPOINT = config("FXA_OP_AUTHORIZATION_ENDPOINT", default="")
        FXA_OP_USER_ENDPOINT = config("FXA_OP_USER_ENDPOINT", default="")
        FXA_OP_SUBSCRIPTION_ENDPOINT = config("FXA_OP_SUBSCRIPTION_ENDPOINT", default="")
        FXA_OP_JWKS_ENDPOINT = config("FXA_OP_JWKS_ENDPOINT", default="")
        FXA_RP_CLIENT_ID = config("FXA_RP_CLIENT_ID", default="")
        FXA_RP_CLIENT_SECRET = config("FXA_RP_CLIENT_SECRET", default="")
        FXA_CREATE_USER = config("FXA_CREATE_USER", default=True, cast=bool)
        FXA_RP_SCOPES = config("FXA_RP_SCOPES", default="openid email profile")
        FXA_RP_SIGN_ALGO = config("FXA_RP_SIGN_ALGO", default="RS256")
        FXA_USE_NONCE = config("FXA_USE_NONCE", False)
        FXA_LOGOUT_REDIRECT_URL = config("FXA_LOGOUT_REDIRECT_URL", "/")
        FXA_USERNAME_ALGO = config("FXA_USERNAME_ALGO", default=_username_algo)
        FXA_STORE_ACCESS_TOKEN = config("FXA_STORE_ACCESS_TOKEN", default=True, cast=bool)
        FXA_STORE_ID_TOKEN = config("FXA_STORE_ID_TOKEN", default=False, cast=bool)
        FXA_SUBSCRIPTIONS = config(
            "FXA_SUBSCRIPTIONS", default="https://accounts.firefox.com/subscriptions"
        )
        FXA_SET_ISSUER = config("FXA_SET_ISSUER", default="https://accounts.firefox.com")
        FXA_VERIFY_URL = config(
            "FXA_VERIFY_URL", default="https://oauth.accounts.firefox.com/v1/verify"
        )
        # Defaults to 12 hours
        FXA_RENEW_ID_TOKEN_EXPIRY_SECONDS = config(
            "FXA_RENEW_ID_TOKEN_EXPIRY_SECONDS", default=43200, cast=int
        )

ADMIN_REDIRECT_URL = config("ADMIN_REDIRECT_URL", default=None)

# this allows logging in as any user, no password necessary
# never, ever, ever enable this on anything other than your local, firewalled, dev machine
ENABLE_DEV_LOGIN = config("ENABLE_DEV_LOGIN", default=False, cast=bool)
# Add endpoints for testing purposes
ENABLE_TESTING_ENDPOINTS = config("ENABLE_TESTING_ENDPOINTS", default=False, cast=bool)
# Run the question classifier task when a question is created
QUESTION_CLASSIFIER_ENABLED = config("QUESTION_CLASSIFIER_ENABLED", default=True, cast=bool)

AUTH_PROFILE_MODULE = "users.Profile"
USER_AVATAR_PATH = "uploads/avatars/"
DEFAULT_AVATAR = "sumo/img/avatar.png"
DEFAULT_GROUP_ICON = "sumo/img/group-icon.svg"
DEFAULT_USER_ICON = "sumo/img/user-icon.svg"
AVATAR_SIZE = 200  # in pixels
MAX_AVATAR_FILE_SIZE = 1310720  # 1MB, in bytes
GROUP_AVATAR_PATH = "uploads/groupavatars/"
ENTERPRISE_GROUP_SLUG = config("ENTERPRISE_GROUP_SLUG", default="professional-support")
FIREFOX_ENTERPRISE_PRODUCT_SLUG = "firefox-enterprise"
ENTERPRISE_ONBOARDING_LANDING_PATH = config("ENTERPRISE_ONBOARDING_LANDING_PATH", default="")
ENTERPRISE_INVITATION_MAX_AGE = config("ENTERPRISE_INVITATION_MAX_AGE", default=604800, cast=int)

# Informs django-guardian that we don't want to enable object-level
# permissions for anonymous users.
ANONYMOUS_USER_NAME = None

ACCOUNT_ACTIVATION_DAYS = 30

USERNAME_BLACKLIST = path("kitsune", "configs", "username-blacklist.txt")

ROOT_URLCONF = "{}.urls".format(PROJECT_MODULE)

# TODO: Figure out why changing the order of apps (for example, moving
# taggit higher in the list) breaks tests.
INSTALLED_APPS: tuple[str, ...] = (
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "django.contrib.sessions",
    "django.contrib.sites",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_celery_beat",
    "django_jinja",
    "graphene_django",
    "mozilla_django_oidc",
    "corsheaders",
    "csp",
    "kitsune.users",
    "guardian",
    "waffle",
    "storages",
    "treebeard",
    "kitsune.access",
    "kitsune.sumo",
    "kitsune.search",
    "kitsune.retrieval",
    "kitsune.forums",
    "rest_framework.authtoken",
    "kitsune.questions",
    "kitsune.kbadge",
    "taggit",
    "kitsune.flagit",
    "kitsune.upload",
    "product_details",
    "kitsune.wiki",
    "kitsune.kbforums",
    "kitsune.dashboards",
    "kitsune.gallery",
    "kitsune.customercare",
    "kitsune.inproduct",
    "kitsune.postcrash",
    "kitsune.landings",
    "kitsune.announcements",
    "kitsune.community",
    "kitsune.messages",
    "commonware.response.cookies",
    "kitsune.groups",
    "kitsune.karma",
    "kitsune.tags",
    "kitsune.kpi",
    "kitsune.products",
    "kitsune.notifications",
    "kitsune.journal",
    "kitsune.tidings",
    "kitsune.llm",
    "kitsune.watchdog",
    "rest_framework",
    "statici18n",
    "watchman",
    "post_office",
    "dockerflow.django",
    # 'axes',
    # Extra app for python migrations.
    "django_extensions",
    # In Django <= 1.6, this "must be placed somewhere after all the apps that
    # are going to be generating activities". Putting it at the end is the safest.
    "actstream",
    "django_user_agents",
    # Last so we can override admin templates.
    "django.contrib.admin",
)


def JINJA_CONFIG():
    config = {
        "extensions": [
            "jinja2.ext.i18n",
        ],
        "finalize": lambda x: x if x is not None else "",
        "autoescape": True,
    }

    return config


# These domains will not be merged into messages.pot and will use
# separate PO files. See the following URL for an example of how to
# set these domains in DOMAIN_METHODS.
# http://github.com/jbalogh/zamboni/blob/d4c64239c24aa2f1e91276909823d1d1b290f0ee/settings.py#L254 # nopep8
STANDALONE_DOMAINS = [
    TEXT_DOMAIN,
    "djangojs",
]

STATICI18N_DOMAIN = "djangojs"
STATICI18N_PACKAGES = ["kitsune.sumo"]
# Save jsi18n files outside of static so that collectstatic will pick
# them up and save it with hashed filenames in the static directory.
STATICI18N_ROOT = path("jsi18n")

#
# Sessions
SESSION_COOKIE_AGE = config(
    "SESSION_COOKIE_AGE", default=4 * 7 * 24 * 60 * 60, cast=int
)  # 4 weeks
SESSION_COOKIE_SECURE = config("SESSION_COOKIE_SECURE", default=not DEBUG, cast=bool)
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_NAME = "session_id"
SESSION_ENGINE = config("SESSION_ENGINE", default="django.contrib.sessions.backends.cache")
# JSONSerializer is now the default and recommended serializer
SESSION_SERIALIZER = config(
    "SESSION_SERIALIZER", default="django.contrib.sessions.serializers.JSONSerializer"
)


# Our group with the power to see hidden docs and message groups.
STAFF_GROUP = "Staff"

# CSRF
CSRF_COOKIE_SECURE = config("CSRF_COOKIE_SECURE", default=not DEBUG, cast=bool)
#
# Connection information for Elasticsearch 9
ES_TIMEOUT = 5  # Timeout for querying requests
ES_URLS = config("ES_URLS", cast=Csv(), default="http://elasticsearch:9200")
ES_CLOUD_ID = config("ES_CLOUD_ID", default="")
ES_USE_SSL = config("ES_USE_SSL", default=False, cast=bool)
ES_HTTP_AUTH = config("ES_HTTP_AUTH", default="", cast=Csv())
ES_ENABLE_CONSOLE_LOGGING = config("ES_ENABLE_CONSOLE_LOGGING", default=False, cast=bool)
# Pass parameters to the ES client
# like "search_type": "dfs_query_then_fetch"
ES_SEARCH_PARAMS = {"request_timeout": ES_TIMEOUT}

# This is prepended to index names to get the final read/write index
# names used by kitsune. This is so that you can have multiple
# environments pointed at the same ElasticSearch cluster and not have
# them bump into one another.
ES_INDEX_PREFIX = config("ES_INDEX_PREFIX", default="sumo")
# Keep indexes up to date as objects are made/deleted.
ES_LIVE_INDEXING = config("ES_LIVE_INDEXING", default=True, cast=bool)

SEARCH_MAX_RESULTS = 1000
SEARCH_RESULTS_PER_PAGE = 10
SEARCH_QUERY_MAX_LENGTH = 200

# Search default settings
SEARCH_DEFAULT_CATEGORIES = (
    10,
    20,
)
SEARCH_DEFAULT_MAX_QUESTION_AGE = 180 * 24 * 60 * 60  # seconds

# IA default settings
IA_DEFAULT_CATEGORIES = (
    10,
    20,
    30,
)

# The length for which we would like the user to cache search forms
# and results, in minutes.
SEARCH_CACHE_PERIOD = config("SEARCH_CACHE_PERIOD", default=15, cast=int)

# Maximum length of the filename. Forms should use this and raise
# ValidationError if the length is exceeded.
# @see http://code.djangoproject.com/ticket/9893
# Columns are 250 but this leaves 50 chars for the upload_to prefix
MAX_FILENAME_LENGTH = 200
MAX_FILEPATH_LENGTH = 250

# GCP storage settings
GS_BUCKET_NAME = config("GS_BUCKET_NAME", default="")
GS_PRIVATE_BUCKET_NAME = config("GS_PRIVATE_BUCKET_NAME", default="")
GS_CUSTOM_ENDPOINT = config("MEDIA_URL", default="").rstrip("/")
GS_LOCATION = config("GS_LOCATION", default="media")
GS_QUERYSTRING_AUTH = config("GS_QUERYSTRING_AUTH", default=False, cast=bool)

# AWS S3 Storage Settings
AWS_ACCESS_KEY_ID = config("AWS_ACCESS_KEY_ID", default="")
AWS_SECRET_ACCESS_KEY = config("AWS_SECRET_ACCESS_KEY", default="")
AWS_STORAGE_BUCKET_NAME = config("AWS_STORAGE_BUCKET_NAME", default="")
AWS_S3_CUSTOM_DOMAIN = config(
    "AWS_S3_CUSTOM_DOMAIN", default="user-media-prod-cdn.itsre-sumo.mozilla.net"
)
AWS_S3_HOST = config("AWS_S3_HOST", default="s3-us-west-2.amazonaws.com")
AWS_S3_OBJECT_PARAMETERS = {
    "CacheControl": "max-age=2592000",
}
AWS_DEFAULT_ACL = config("AWS_DEFAULT_ACL", default=None)

# Auth and permissions related constants
LOGIN_URL = "/users/login"
LOGOUT_URL = "/users/logout"
LOGIN_REDIRECT_URL = "/"
REGISTER_URL = "/users/register"

IMAGE_MAX_FILESIZE = 10485760  # 10 megabytes, in bytes
IMAGE_MAX_PIXELS = 20_000_000  # 20 megapixels
THUMBNAIL_SIZE = 120  # Thumbnail size, in pixels
THUMBNAIL_UPLOAD_PATH = "uploads/images/thumbnails/"
IMAGE_UPLOAD_PATH = "uploads/images/"
# A string listing image mime types to accept, comma separated.
# String must not contain double quotes!
IMAGE_ALLOWED_MIMETYPES = "image/jpeg,image/png,image/gif"

# Topics
TOPIC_IMAGE_PATH = "uploads/topics/"

# Products
PRODUCT_IMAGE_PATH = "uploads/products/"

# Badges (kbadge)
BADGE_IMAGE_PATH = "uploads/badges/"

# Email settings
EMAIL_BACKEND = config("EMAIL_BACKEND", default="post_office.EmailBackend")
POST_OFFICE_DEFAULT_EMAIL_BACKEND = config(
    "POST_OFFICE_DEFAULT_EMAIL_BACKEND", default="django_ses.SESBackend"
)
EMAIL_SUBJECT_PREFIX = config("EMAIL_SUBJECT_PREFIX", default="[support] ")
# What email backend is actually sending the emails?
REAL_EMAIL_BACKEND = (
    POST_OFFICE_DEFAULT_EMAIL_BACKEND
    if EMAIL_BACKEND == "post_office.EmailBackend"
    else EMAIL_BACKEND
)
# Settings for specific email backends.
if REAL_EMAIL_BACKEND in (
    "django.core.mail.backends.smtp.EmailBackend",
    "kitsune.lib.email.SMTPEmailBackendWithSentryCapture",
):
    # Settings for SMTP email backends.
    EMAIL_HOST = config("EMAIL_HOST")
    EMAIL_HOST_USER = config("EMAIL_HOST_USER")
    EMAIL_HOST_PASSWORD = config("EMAIL_HOST_PASSWORD")
    EMAIL_PORT = config("EMAIL_PORT", default=25, cast=int)
    EMAIL_USE_TLS = config("EMAIL_USE_TLS", default=False, cast=bool)
elif REAL_EMAIL_BACKEND == "django_ses.SESBackend":
    # Settings for the django_ses.SESBackend.
    AWS_SES_ACCESS_KEY_ID = config("AWS_SES_ACCESS_KEY_ID", default="")
    AWS_SES_SECRET_ACCESS_KEY = config("AWS_SES_SECRET_ACCESS_KEY", default="")
    AWS_SES_REGION_NAME = config("AWS_SES_REGION_NAME", default="us-west-2")
    AWS_SES_AUTO_THROTTLE = None
    USE_SES_V2 = config("USE_SES_V2", default=True, cast=bool)

# Settings for django-post-office.
POST_OFFICE = {
    "CELERY_ENABLED": True,
    "BACKENDS": {
        "default": POST_OFFICE_DEFAULT_EMAIL_BACKEND,
    },
    "THREADS_PER_PROCESS": 1,
    "BATCH_SIZE": 30,
    "BATCH_DELIVERY_TIMEOUT": 180,
    "MESSAGE_ID_ENABLED": True,
    "MESSAGE_ID_FQDN": "support.mozilla.org",
    "MAX_RETRIES": 4,
    "RETRY_INTERVAL": datetime.timedelta(minutes=15),
    "LOG_LEVEL": 2,
    "SENDING_ORDER": ["-priority", "created"],
    "OVERRIDE_RECIPIENTS": config(
        "POST_OFFICE_OVERRIDE_RECIPIENTS",
        default=None,
        cast=Csv(),
    ),
}

# Celery
CELERY_TASK_PROTOCOL = 2
CELERY_TASK_SERIALIZER = config("CELERY_TASK_SERIALIZER", default="json")
CELERY_RESULT_SERIALIZER = config("CELERY_RESULT_SERIALIZER", default="json")
CELERY_TASK_IGNORE_RESULT = config("CELERY_TASK_IGNORE_RESULT", default=True, cast=bool)
if not CELERY_TASK_IGNORE_RESULT:
    # E.g. redis://localhost:6479/1
    CELERY_RESULT_BACKEND = config("CELERY_RESULT_BACKEND")

CELERY_TASK_ALWAYS_EAGER = config(
    "CELERY_TASK_ALWAYS_EAGER", default=DEBUG, cast=bool
)  # For tests. Set to False for use.
if not CELERY_TASK_ALWAYS_EAGER:
    CELERY_BROKER_URL = config("CELERY_BROKER_URL", default="")

# TODO:PY3: Setting gone, use celery worker --loglevel flag.
# CELERYD_LOG_LEVEL = config('CELERYD_LOG_LEVEL', default='INFO', cast=lambda x: getattr(logging, x))
CELERY_WORKER_CONCURRENCY = config("CELERY_WORKER_CONCURRENCY", default=4, cast=int)
CELERY_TASK_EAGER_PROPAGATES = config(
    "CELERY_TASK_EAGER_PROPAGATES", default=True, cast=bool
)  # Explode loudly during tests.
CELERY_WORKER_HIJACK_ROOT_LOGGER = config(
    "CELERY_WORKER_HIJACK_ROOT_LOGGER", default=False, cast=bool
)

# Wiki rebuild settings
WIKI_REBUILD_TOKEN = "sumo:wiki:full-rebuild"

# Anonymous user cookie
ANONYMOUS_COOKIE_NAME = config("ANONYMOUS_COOKIE_NAME", default="SUMO_ANONID")
ANONYMOUS_COOKIE_MAX_AGE = config(
    "ANONYMOUS_COOKIE_MAX_AGE", default=30 * 86400, cast=int
)  # One month

# Do not change this without also deleting all wiki documents:
WIKI_DEFAULT_LANGUAGE = LANGUAGE_CODE

# Gallery settings
GALLERY_DEFAULT_LANGUAGE = WIKI_DEFAULT_LANGUAGE
GALLERY_IMAGE_PATH = "uploads/gallery/images/"
GALLERY_IMAGE_THUMBNAIL_PATH = "uploads/gallery/images/thumbnails/"
THUMBNAIL_PROGRESS_WIDTH = 32  # width of the above image
THUMBNAIL_PROGRESS_HEIGHT = 32  # height of the above image

BITLY_API_URL = config("BITLY_API_URL", default="https://api-ssl.bitly.com/v4/shorten")
BITLY_GUID = config("BITLY_GUID", default="")
BITLY_ACCESS_TOKEN = config("BITLY_ACCESS_TOKEN", default="")

TIDINGS_FROM_ADDRESS = config("TIDINGS_FROM_ADDRESS", default="notifications@support.mozilla.org")
# Anonymous watches must be confirmed.
TIDINGS_CONFIRM_ANONYMOUS_WATCHES = config(
    "TIDINGS_CONFIRM_ANONYMOUS_WATCHES", default=True, cast=bool
)
TIDINGS_MODEL_BASE = "kitsune.sumo.models.ModelBase"
TIDINGS_REVERSE = "kitsune.sumo.urlresolvers.reverse"


# Google Analytics settings.
GA_PROPERTY_ID = config("GA_PROPERTY_ID", default="123456789")
GTM_CONTAINER_ID = config("GTM_CONTAINER_ID", default="")  # Google container ID
GA_DEBUG_MODE = config("GA_DEBUG_MODE", default=False, cast=bool)
GA_CONSOLE_LOGGING = config("GA_CONSOLE_LOGGING", default=False, cast=bool)

# Matomo (MZLA / Thunderbird) analytics. Support pages for these product
# slugs report pageviews to MZLA's Matomo instance. Add future products
# (e.g. iOS) here.
MATOMO_MZLA_PRODUCT_SLUGS = ["thunderbird", "thunderbird-android"]
MATOMO_MZLA_TRACKER_HOST = "thunderbird.innocraft.cloud"
MATOMO_MZLA_CDN_HOST = "cdn.matomo.cloud"
MATOMO_MZLA_SITE_ID = "8"

REDIS_BACKENDS = {
    "default": config("REDIS_DEFAULT_URL"),
    "helpfulvotes": config("REDIS_HELPFULVOTES_URL"),
}

HELPFULVOTES_UNHELPFUL_KEY = "helpfulvotes_topunhelpful"

LAST_SEARCH_COOKIE = "last_search"

OPTIPNG_PATH = config("OPTIPNG_PATH", default="/usr/bin/optipng")

# Tasty Pie
API_LIMIT_PER_PAGE = 0

# Change the default for XFrameOptionsMiddleware.
X_FRAME_OPTIONS = "DENY"

# Django Rest Framework
REST_FRAMEWORK = {
    "DEFAULT_FILTER_BACKENDS": ("django_filters.rest_framework.DjangoFilterBackend",),
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework.authentication.TokenAuthentication",
        "kitsune.sumo.api_utils.InactiveSessionAuthentication",
    ),
    "DEFAULT_RENDERER_CLASSES": ("kitsune.sumo.api_utils.JSONRenderer",),
    "UNICODE_JSON": False,
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 20,
    "TEST_REQUEST_DEFAULT_FORMAT": "json",
}

# Django-axes settings.
AXES_LOGIN_FAILURE_LIMIT = config("AXES_LOGIN_FAILURE_LIMIT", default=10, cast=int)
AXES_LOCK_OUT_AT_FAILURE = config("AXES_LOCK_OUT_AT_FAILURE", default=True, cast=bool)
AXES_USE_USER_AGENT = config("AXES_USE_USER_AGENT", default=False, cast=bool)
AXES_COOLOFF_TIME = config("AXES_COOLOFF_TIME", default=1, cast=int)  # hour
AXES_BEHIND_REVERSE_PROXY = config("AXES_BEHIND_REVERSE_PROXY", default=not DEBUG, cast=bool)
AXES_REVERSE_PROXY_HEADER = config("AXES_REVERSE_PROXY_HEADER", default="HTTP_X_CLUSTER_CLIENT_IP")

USE_DJANGO_SILK = config("USE_DJANGO_SILK", default=False, cast=bool)


def show_debug_callback(*args):
    return DEBUG and USE_DJANGO_SILK


SHOW_DEBUG_INFO = show_debug_callback()

if SHOW_DEBUG_INFO:
    INSTALLED_APPS = (*INSTALLED_APPS, "silk")

    # As early as possible, for accurate timings, but after NUL stripping because
    # Silk reads request.GET.
    silk_position = MIDDLEWARE.index("kitsune.sumo.middleware.StripNulCharactersMiddleware") + 1
    MIDDLEWARE = (
        *MIDDLEWARE[:silk_position],
        "silk.middleware.SilkyMiddleware",
        *MIDDLEWARE[silk_position:],
    )

# Set this to True to wrap each HTTP request in a transaction on this database.
ATOMIC_REQUESTS = config("ATOMIC_REQUESTS", default=True, cast=bool)

# CORS Setup
CORS_ALLOW_ALL_ORIGINS = True
CORS_URLS_REGEX = re.compile(
    "|".join(
        "({})".format(r)
        for r in [
            r"^/api/1/gallery/.*$",
            r"^/api/1/kb/.*$",
            r"^/api/1/products/.*",
            r"^/api/1/users/get_token$",
            r"^/api/1/users/test_auth$",
            r"^/api/2/answer/.*$",
            r"^/api/2/pushnotification/.*$",
            r"^/api/2/notification/.*$",
            r"^/api/2/question/.*$",
            r"^/api/2/realtime/.*$",
            r"^/api/2/search/.*$",
            r"^/api/2/user/.*$",
            r"^/graphql/.*$",
        ]
    )
)

ACTSTREAM_SETTINGS = {
    "USE_JSONFIELD": True,
}

SILENCED_SYSTEM_CHECKS = [
    "fields.W340",  # null has no effect on ManyToManyField.
    "fields.W342",  # ForeignKey(unique=True) is usually better served by a OneToOneField
]

DOCKERFLOW_CHECKS = [
    "dockerflow.django.checks.check_database_connected",
    "dockerflow.django.checks.check_migrations_applied",
]

ALLOWED_HOSTS = config("ALLOWED_HOSTS", default="", cast=Csv())
ALLOWED_CIDR_NETS = config("ALLOWED_CIDR_NETS", default="", cast=Csv())
# in production set this to 'support.mozilla.org' and all other domains will redirect.
# can be a comma separated list of allowed domains.
# the first in the list will be the target of redirects.
# needs to be None if not set so that the middleware will
# be turned off. can't set default to None because of the Csv() cast.
ENFORCE_HOST = config("ENFORCE_HOST", default="", cast=Csv()) or None

# Allows you to specify waffle settings in the querystring.
WAFFLE_OVERRIDE = config("WAFFLE_OVERRIDE", default=DEBUG, cast=bool)


def filter_exceptions(event, hint):
    if event.get("logger") == "gunicorn.error" and event.get("exception"):
        exc_values = event["exception"]["values"]
        if any(exc["type"] == "GreenletExit" for exc in exc_values):
            return None
    # Provisioning payloads hold contact details and tax IDs: drop the body and frame locals.
    path = "/support/provision-contract"
    request = event.get("request") or {}
    if event.get("transaction") == path or request.get("url", "").endswith(path):
        request.pop("data", None)
        for container in ("exception", "threads"):
            for value in (event.get(container) or {}).get("values") or []:
                for frame in (value.get("stacktrace") or {}).get("frames") or []:
                    frame.pop("vars", None)
    return event


if config("SENTRY_DSN", None):
    import sentry_sdk
    from sentry_sdk.integrations.celery import CeleryIntegration
    from sentry_sdk.integrations.django import DjangoIntegration
    from sentry_sdk.integrations.logging import ignore_logger

    ignore_logger("request.summary")
    ignore_logger("django.security.DisallowedHost")

    sentry_sdk.init(
        dsn=config("SENTRY_DSN"),
        integrations=[
            DjangoIntegration(),
            CeleryIntegration(),
        ],
        release=config("GIT_SHA", default=None),
        server_name=PLATFORM_NAME,
        environment=config("SENTRY_ENVIRONMENT", default=""),
        before_send=filter_exceptions,
        sample_rate=config("SENTRY_SAMPLE_RATE", 0.25),
    )

PROD_DETAILS_CACHE_NAME = "product-details"
PROD_DETAILS_STORAGE = config(
    "PROD_DETAILS_STORAGE", default="product_details.storage.PDDatabaseStorage"
)

DISABLE_HOSTNAME_MIDDLEWARE = config("DISABLE_HOSTNAME_MIDDLEWARE", default=False, cast=bool)

DISABLE_FEEDS = config("DISABLE_FEEDS", default=False, cast=bool)
DISABLE_QUESTIONS_LIST_GLOBAL = config("DISABLE_QUESTIONS_LIST_GLOBAL", default=False, cast=bool)
DISABLE_QUESTIONS_LIST_ALL = config("DISABLE_QUESTIONS_LIST_ALL", default=False, cast=bool)
IMAGE_ATTACHMENT_USER_LIMIT = config("IMAGE_ATTACHMENT_USER_LIMIT", default=50, cast=int)

# Multi-window vote rate limits (see kitsune.questions.views.vote_is_ratelimited).
VOTE_RATELIMITS = config("VOTE_RATELIMITS", default="5/m,20/h,50/d", cast=Csv())
ANON_VOTE_RATELIMITS = config("ANON_VOTE_RATELIMITS", default="10/d", cast=Csv())

# list of strings to match against user agent to block
USER_AGENT_FILTERS = config("USER_AGENT_FILTERS", default="", cast=Csv())

BADGE_LIMIT_L10N_KB = config("BADGE_LIMIT_L10N_KB", default=10, cast=int)
BADGE_LIMIT_REVIEWER = config("BADGE_LIMIT_REVIEWER", default=25, cast=int)
BADGE_LIMIT_SUPPORT_FORUM = config("BADGE_LIMIT_SUPPORT_FORUM", default=30, cast=int)
BADGE_MAX_RECENT = config("BADGE_MAX_RECENT", default=15, cast=int)
BADGE_PAGE_SIZE = config("BADGE_PAGE_SIZE", default=50, cast=int)

# Spam cleanup configuration
SPAM_CLEANUP_CUTOFF_MONTHS = config("SPAM_CLEANUP_CUTOFF_MONTHS", default=3, cast=int)

# The canonical, production URL without a trailing slash
CANONICAL_URL = "https://support.mozilla.org"

# Products to exclude from featured articles under
# wiki/utils.py
EXCLUDE_PRODUCT_SLUGS_FEATURED_ARTICLES = [
    "firefox-amazon-devices",
    "firefox-fire-tv",
    "focus-firefox",
    "thunderbird",
    "thunderbird-android",
]

# Substring to match in slug in order to display the SUMO CTA banner
SUMO_BANNER_STRING = config("SUMO_BANNER_STRING", default="", cast=Csv())

# List of domains that links are allowed
MOZILLA_DOMAINS = [
    "mozilla.org",
    "mozilla.com",
    "mozilla.ai",
    "mozillafoundation.org",
    "firefox.com",
    "getpocket.com",
    "thunderbird.net",
]
ALLOW_LINKS_FROM = [
    *MOZILLA_DOMAINS,
    "webcompat.com",
    "mozillazine.org",
    "jeffersonscher.com",
    "support.google.com",
    "microsoft.com",
    "apple.com",
    "ubuntu.com",
    "debian.org",
    "fedoraproject.org",
    "archlinux.org",
    "linuxmint.com",
]

# Regexes
TOLL_FREE_REGEX = re.compile(r"^.*8(00|33|44|55|66|77|88)[2-9]\d{6,}$")
REGEX_TIMEOUT = config("REGEX_TIMEOUT", default=5, cast=int)
NANP_REGEX = re.compile(r"[0-9]{3}-?[a-zA-Z2-9][a-zA-Z0-9]{2}-?[a-zA-Z0-9]{4}")

if ES_ENABLE_CONSOLE_LOGGING and DEV:

    def setup_logger(name, formatter_str, level=logging.DEBUG):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.setLevel(level)
        handler = logging.StreamHandler()
        handler.setLevel(level)
        handler.setFormatter(logging.Formatter(formatter_str))
        logger.addHandler(handler)
        logger.propagate = False
        return logger

    # Main Elasticsearch logger
    setup_logger("elasticsearch", "ES: %(message)s", level=logging.DEBUG)

    """
    Transport loggers with per-logger levels:
        elastic_transport: General transport logging
        elastic_transport.transport: Transport-level logging
        elastic_transport.node: Node-level logging
        elastic_transport.node_pool: Node pool-level logging
    """
    transport_logger_levels = {
        "elastic_transport": logging.DEBUG,
        "elastic_transport.transport": logging.INFO,
        "elastic_transport.node": logging.WARNING,
        "elastic_transport.node_pool": logging.ERROR,
    }
    for logger_name, level in transport_logger_levels.items():
        setup_logger(logger_name, f"ES_TRANSPORT({logger_name}): %(message)s", level=level)

# Zendesk Section
ZENDESK_SUBDOMAIN = config("ZENDESK_SUBDOMAIN", default="")
ZENDESK_USER_EMAIL = config("ZENDESK_USER_EMAIL", default="")
ZENDESK_API_TOKEN = config("ZENDESK_API_TOKEN", default="")
ZENDESK_OAUTH_CLIENT_ID = config("ZENDESK_OAUTH_CLIENT_ID", default="")
ZENDESK_OAUTH_CLIENT_SECRET = config("ZENDESK_OAUTH_CLIENT_SECRET", default="")
ZENDESK_PRODUCT_FIELD_ID = config("ZENDESK_PRODUCT_FIELD_ID", default="360047198211", cast=int)
ZENDESK_CATEGORY_FIELD_ID = config("ZENDESK_CATEGORY_FIELD_ID", default="360047206172", cast=int)
ZENDESK_CONTACT_LABEL_ID = config("ZENDESK_CONTACT_LABEL_ID", default="1900002215047", cast=int)
ZENDESK_OS_FIELD_ID = config("ZENDESK_OS_FIELD_ID", default="360018604871", cast=int)
ZENDESK_OS_DETAILS_FIELD_ID = config(
    "ZENDESK_OS_DETAILS_FIELD_ID", default="360047272851", cast=int
)
ZENDESK_COUNTRY_FIELD_ID = config("ZENDESK_COUNTRY_FIELD_ID", default="360026463511", cast=int)
ZENDESK_UPDATE_CHANNEL_FIELD_ID = config(
    "ZENDESK_UPDATE_CHANNEL_FIELD_ID", default="45938835035156", cast=int
)
ZENDESK_POLICY_DISTRIBUTION_FIELD_ID = config(
    "ZENDESK_POLICY_DISTRIBUTION_FIELD_ID", default="45939778070036", cast=int
)
ZENDESK_URGENCY_FIELD_ID = config("ZENDESK_URGENCY_FIELD_ID", default="52638447283860", cast=int)
ZENDESK_WEBHOOK_SIGNING_SECRET = config("ZENDESK_WEBHOOK_SIGNING_SECRET", default="")
ZENDESK_WEBHOOK_API_KEY_HEADER_NAME = config(
    "ZENDESK_WEBHOOK_API_KEY_HEADER_NAME", default="zendesk-webhook-api-key"
)
ZENDESK_WEBHOOK_API_KEY = config("ZENDESK_WEBHOOK_API_KEY", default="")
ZENDESK_COMMENTS_SYNC_THRESHOLD = config("ZENDESK_COMMENTS_SYNC_THRESHOLD", default=3600, cast=int)
# (connect, read) seconds: fail fast on a dead host, tolerate a slow response.
ZENDESK_SYNC_TIMEOUT = config(
    "ZENDESK_SYNC_TIMEOUT", default="5,10", cast=Csv(int, post_process=tuple)
)
# Signing key for the Zendesk messaging widget, from Admin Center under
# Account > Security > End user authentication. The key id goes in the JWT header.
ZENDESK_CHAT_SIGNING_KEY_ID = config("ZENDESK_CHAT_SIGNING_KEY_ID", default="")
ZENDESK_CHAT_SIGNING_SECRET = config("ZENDESK_CHAT_SIGNING_SECRET", default="")
# Seconds. Zendesk asks the widget for a new token once this one expires.
ZENDESK_CHAT_JWT_LIFETIME = config("ZENDESK_CHAT_JWT_LIFETIME", default=900, cast=int)
# Multi-window limits (see kitsune.customercare.views.chat_jwt_is_ratelimited). The
# widget asks for a token on every page load, so these have to clear ordinary reading.
ZENDESK_CHAT_RATELIMITS = config(
    "ZENDESK_CHAT_RATELIMITS", default="60/m,600/h,2000/d", cast=Csv()
)
# Public key from the widget's installation snippet in Admin Center.
ZENDESK_CHAT_WIDGET_KEY = config("ZENDESK_CHAT_WIDGET_KEY", default="")
# Space-separated list of tags that will be added to all Zendesk live-chat conversations/tickets.
ZENDESK_CHAT_TAGS = config("ZENDESK_CHAT_TAGS", default="")
# Prefixes the tag recording which product a live chat is about, e.g. product-firefox.
ZENDESK_CHAT_PRODUCT_TAG_PREFIX = "product-"

# Salesforce contract provisioning (docs/enterprise-support.md); PEMs may write newlines as \n.
WORKATO_JWT_ISSUER = config("WORKATO_JWT_ISSUER", default="workato-sumo-integration")
WORKATO_JWT_AUDIENCE = config("WORKATO_JWT_AUDIENCE", default="")
WORKATO_JWT_PUBLIC_KEY = config(
    "WORKATO_JWT_PUBLIC_KEY", default="", cast=lambda value: value.replace("\\n", "\n")
)
# The incoming key during a rotation's overlap window.
WORKATO_JWT_PUBLIC_KEY_NEXT = config(
    "WORKATO_JWT_PUBLIC_KEY_NEXT", default="", cast=lambda value: value.replace("\\n", "\n")
)
# Seconds: the longest lifetime (exp - iat) a token may have.
WORKATO_JWT_MAX_AGE = config("WORKATO_JWT_MAX_AGE", default=300, cast=int)
WORKATO_PROVISIONING_MAX_BODY_BYTES = config(
    "WORKATO_PROVISIONING_MAX_BODY_BYTES", default=1024 * 1024, cast=int
)

# Products that allow un-authenticated users to submit support requests
LOGIN_EXCEPTIONS = frozenset(["mozilla-account"])

# Zendesk messaging widget. Wildcards because the widget lazy-loads chunks, and
# because the account subdomain differs per environment.
# The widget's code and its lazy-loaded chunks.
ZENDESK_CHAT_ASSET_HOSTS = ["https://*.zdassets.com"]
# The account's own API, websocket, and JSONP polling; subdomain differs per environment.
ZENDESK_CHAT_API_HOSTS = ["https://*.zendesk.com"]

# SumoCSPMiddleware adds these to the policy only for the pages that show the widget.
ZENDESK_CHAT_CSP_SOURCES = {
    "script-src": [
        *ZENDESK_CHAT_ASSET_HOSTS,
        # The account host serves scripts too, so this can't be narrowed to assets.
        *ZENDESK_CHAT_API_HOSTS,
    ],
    "img-src": [
        *ZENDESK_CHAT_ASSET_HOSTS,
        *ZENDESK_CHAT_API_HOSTS,
        # Attachments and avatars in chat conversations.
        "https://*.zdusercontent.com",
        # Default avatars for people without one.
        "https://www.gravatar.com",
    ],
    "media-src": [*ZENDESK_CHAT_ASSET_HOSTS],
    "frame-src": [
        *ZENDESK_CHAT_ASSET_HOSTS,
        *ZENDESK_CHAT_API_HOSTS,
        # The CSAT survey, served from the branded help-center domain.
        "https://enterprise-help.mozilla.com",
    ],
    "font-src": [*ZENDESK_CHAT_ASSET_HOSTS],
    "connect-src": [
        *ZENDESK_CHAT_ASSET_HOSTS,
        *ZENDESK_CHAT_API_HOSTS,
        # The widget holds a live connection for the conversation.
        "wss://*.zendesk.com",
    ],
    # The widget styles itself with styled-components, which can't take a nonce.
    "style-src": [UNSAFE_INLINE],
}

# Django CSP configuration
CONTENT_SECURITY_POLICY = {
    "DIRECTIVES": {
        "default-src": [NONE],
        "script-src": [
            # Host-allowlisted, not nonce-based: the nonce is unreliable behind caching.
            "https://*.webservices.mozgcp.net",
            "https://www.googletagmanager.com",
            "https://www.google-analytics.com",
            # cdn.matomo.cloud is multi-tenant; a bare host source would defeat NONCE.
            f"https://{MATOMO_MZLA_CDN_HOST}/{MATOMO_MZLA_TRACKER_HOST}/matomo.js",
            "https://pontoon.mozilla.org",
            NONCE,
        ],
        "img-src": [
            SELF,
            "blob:",
            "data:",
            "https://*.mozaws.net",
            "https://*.webservices.mozgcp.net",
            "https://*.google-analytics.com",
            f"https://{MATOMO_MZLA_TRACKER_HOST}",
            "https://profile.accounts.firefox.com",
            "https://firefoxusercontent.com",
            "https://secure.gravatar.com",
            "https://i1.wp.com",
            "https://mozillausercontent.com",
        ],
        "media-src": [
            SELF,
            "https://*.webservices.mozgcp.net",
        ],
        "frame-src": [
            SELF,
            "https://*.youtube.com",
        ],
        "font-src": [
            SELF,
            "https://*.webservices.mozgcp.net",
        ],
        "style-src": [
            SELF,
            "https://*.webservices.mozgcp.net",
            NONCE,
        ],
        # Style attributes stay blocked, which is what a sanitizer bypass would use.
        "style-src-attr": [NONE],
        "form-action": [
            SELF,
            "https://accounts.firefox.com",
            "https://accounts.stage.mozaws.net",
        ],
        "manifest-src": [
            "https://support.allizom.org",
            "https://support.mozilla.org",
        ],
        "connect-src": [
            SELF,
            "https://*.google-analytics.com",
            f"https://{MATOMO_MZLA_TRACKER_HOST}",
            "https://accounts.firefox.com/metrics-flow",
            "https://accounts.stage.mozaws.net/metrics-flow",
            "https://basket.mozilla.org",
        ],
    },
}

# Inlined only with the dark-mode flag on; always hashed because doc cache keys use it.
with open(path("kitsune", "sumo", "theme_head.js"), "rb") as head_script_file:
    _head_script_bytes = head_script_file.read()
HEAD_SCRIPT = _head_script_bytes.decode("utf-8")
HEAD_SCRIPT_CSP_SOURCE = (
    f"'sha256-{base64.b64encode(hashlib.sha256(_head_script_bytes).digest()).decode('ascii')}'"
)

if DEBUG:
    # The nonce has to go, or browsers ignore UNSAFE_INLINE in the same directive.
    CONTENT_SECURITY_POLICY["DIRECTIVES"]["style-src"].remove(NONCE)
    CONTENT_SECURITY_POLICY["DIRECTIVES"]["style-src"].append(UNSAFE_INLINE)
    CONTENT_SECURITY_POLICY["DIRECTIVES"]["script-src"].remove(NONCE)
    # Without the nonce, SELF is what lets our own scripts load from localhost.
    CONTENT_SECURITY_POLICY["DIRECTIVES"]["script-src"].extend([SELF, UNSAFE_INLINE, UNSAFE_EVAL])
    # GraphiQL (DEBUG-only) loads from jsDelivr; restrict to /npm/ so arbitrary
    # /gh/ repo scripts can't be loaded.
    CONTENT_SECURITY_POLICY["DIRECTIVES"]["script-src"].append("https://cdn.jsdelivr.net/npm/")
    CONTENT_SECURITY_POLICY["DIRECTIVES"]["style-src"].append("https://cdn.jsdelivr.net/npm/")
else:
    # Only here: a hash beside UNSAFE_INLINE would make browsers ignore UNSAFE_INLINE.
    CONTENT_SECURITY_POLICY["DIRECTIVES"]["script-src"].append(HEAD_SCRIPT_CSP_SOURCE)

# Trusted Contributor Groups
TRUSTED_GROUPS = [
    "Forum Moderators",
    "Administrators",
    "SUMO Locale Leaders",
    "Knowledge Base Reviewers",
    "Reviewers",
    "trusted contributors",
    "kb-contributors",
    "l10n-contributors",
    "forum-contributors",
    "social-contributors",
    "mobile-contributors",
]

# GraphQL configuration
GRAPHENE: dict[str, str | tuple[str, ...]] = {
    "SCHEMA": "kitsune.schema.schema",
}
if not DEV:
    GRAPHENE["MIDDLEWARE"] = ("kitsune.graphql.middleware.DisableIntrospectionMiddleware",)

# Contributor Groups
LEGACY_CONTRIBUTOR_GROUPS = [
    "Contributors",
    "Registered as contributor",
    "trusted contributors",
]


FIREFOX_SWITCHING_DEVICES_ARTICLES = config(
    "FIREFOX_SWITCHING_DEVICES_ARTICLES", default="switching-devices", cast=Csv()
)
FIREFOX_SWITCHING_DEVICES_TOPIC = config("FIREFOX_SWITCHING_DEVICES_TOPIC", default="backup-data")

# Slugs of articles that have a special CTA for Mozilla account
MOZILLA_ACCOUNT_ARTICLES = [
    "firefox-accounts-supportmozillaorg",
    "log-pocket-your-firefox-account",
    "how-do-i-delete-my-firefox-account",
    "how-reset-your-password-without-account-recovery-keys-access-data",
    "reset-your-firefox-account-password-recovery-keys",
    "what-if-im-locked-out-two-step-authentication",
    "im-having-problems-my-firefox-account",
    "accounts-blocked",
    "im-having-problems-confirming-my-firefox-account",
]

SUMO_BOT_USERNAME = config("SUMO_BOT_USERNAME", default="SumoBot")
SUMO_CONTENT_GROUP = config("SUMO_CONTENT_GROUP", default="Staff Content Team")

USER_INACTIVITY_DAYS = config("USER_INACTIVITY_DAYS", default=1095, cast=int)

# GOOGLE_CLOUD_PROJECT is required for making LLM calls.
GOOGLE_CLOUD_PROJECT = config("GOOGLE_CLOUD_PROJECT", default="")
# GOOGLE_APPLICATION_CREDENTIALS is necessary only for making LLM calls during local
# development. It should NEVER be defined for the dev, stage, and prod environments.
GOOGLE_APPLICATION_CREDENTIALS = config("GOOGLE_APPLICATION_CREDENTIALS", default="")

# shell_plus conf
SHELL_PLUS_DONT_LOAD = ["silk"]

# AI Translation
AI_ENABLED_LOCALES = config("AI_ENABLED_LOCALES", default="", cast=Csv())
HYBRID_ENABLED_LOCALES = config("HYBRID_ENABLED_LOCALES", default="", cast=Csv())
STALE_TRANSLATION_THRESHOLD_DAYS = config(
    "STALE_TRANSLATION_THRESHOLD_DAYS", default=180, cast=int
)
# Articles each periodic translation task may queue per run, per flow.
AI_TRANSLATION_BATCH_SIZE = config("AI_TRANSLATION_BATCH_SIZE", default=50, cast=int)
HYBRID_TRANSLATION_BATCH_SIZE = config("HYBRID_TRANSLATION_BATCH_SIZE", default=15, cast=int)
# Most HYBRID articles one locale gets per run, so its reviewers aren't flooded.
HYBRID_QUOTA_PER_LOCALE = config("HYBRID_QUOTA_PER_LOCALE", default=3, cast=int)
REVIEW_GRACE_PERIOD = config("REVIEW_GRACE_PERIOD", default=168, cast=int)  # Hours - 7 days

# Optional. Without a token, GitHub allows 60 API requests an hour per IP address,
# which the daily sync of UI strings shares with anything else using that address.
UI_LABELS_GITHUB_TOKEN = config("UI_LABELS_GITHUB_TOKEN", default="")
# (connect, read) seconds: fail fast on a dead host, tolerate a slow download.
UI_LABELS_GITHUB_TIMEOUT = config(
    "UI_LABELS_GITHUB_TIMEOUT", default="5,60", cast=Csv(int, post_process=tuple)
)

STALE_ANCHOR_RECORD_RETENTION_DAYS = config(
    "STALE_ANCHOR_RECORD_RETENTION_DAYS", default=90, cast=int
)
TRANSLATION_RECORD_RETENTION_DAYS = config(
    "TRANSLATION_RECORD_RETENTION_DAYS", default=180, cast=int
)

# Threshold for how long inactive users are allowed to remain in groups.
INACTIVE_GROUP_MEMBER_RETENTION_DAYS = config(
    "INACTIVE_GROUP_MEMBER_RETENTION_DAYS", default=180, cast=int
)

TEST_RUNNER = "kitsune.sumo.test_runner.SpawnParallelRunner"

# Celery beat configuration
DJANGO_CELERY_BEAT_TZ_AWARE = config("USE_TZ", default=True, cast=bool)
CELERY_BEAT_SCHEDULER = "django_celery_beat.schedulers:DatabaseScheduler"
if READ_ONLY:
    CELERY_BEAT_SCHEDULE = {}
else:
    CELERY_BEAT_SCHEDULE = dict(PERIODIC_TASKS_ALL)
    if not STAGE:
        CELERY_BEAT_SCHEDULE |= PERIODIC_TASKS_PRODUCTION_ONLY

# Reverse map for the watchdog's task_success signal handler, which receives
# the dotted-path Celery task name and needs the schedule's display name.
CELERY_BEAT_NAME_BY_TASK = {cfg["task"]: name for name, cfg in CELERY_BEAT_SCHEDULE.items()}

# Celery Beat Watchdog
WATCHDOG_EMAIL_RECIPIENTS = config("WATCHDOG_EMAIL_RECIPIENTS", default="", cast=Csv())
WATCHDOG_ALLOWED_MISSED_RUNS = config("WATCHDOG_ALLOWED_MISSED_RUNS", default=1, cast=int)
WATCHDOG_ALERT_THROTTLE = config(
    "WATCHDOG_ALERT_THROTTLE", default=24, cast=int
)  # hours between repeat alerts for the same task
WATCHDOG_EXCLUDED_TASKS = config("WATCHDOG_EXCLUDED_TASKS", default="watchdog", cast=Csv())
