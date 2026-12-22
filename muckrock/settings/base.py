"""
Django settings for muckrock project
"""

# Django
from celery.concurrency import asynpool
from celery.schedules import crontab
from django.core.exceptions import ImproperlyConfigured
from django.urls import reverse

# Standard Library
import os
import urllib.parse
from collections import OrderedDict
from datetime import date

# pylint: disable=too-many-lines


def boolcheck(setting):
    """Turn env var into proper bool"""
    if isinstance(setting, str):
        return setting.lower() in ("yes", "true", "t", "1")
    else:
        return bool(setting)


# monkey patch celery to prevent Timed out waiting for UP message errors
asynpool.PROC_ALIVE_TIMEOUT = 60.0

DEBUG = False

SITE_ROOT = os.path.realpath(os.path.dirname(os.path.dirname(__file__)))

SESSION_COOKIE_HTTPONLY = True
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Heroku's router appends to whatever X-Forwarded-For the client sent. In strict
# mode one empty or invalid entry makes ipware fall back to the router's address.
IPWARE_STRICT = False

SESSION_ENGINE = "django.contrib.sessions.backends.cached_db"

DEFAULT_FROM_EMAIL = os.environ.get("FROM_EMAIL", "info@muckrock.com")
DIAGNOSTIC_EMAIL = os.environ.get("DIAGNOSTIC_EMAIL", "diagnostics@muckrock.com")
SCANS_EMAIL = os.environ.get("SCANS_EMAIL", "scans@muckrock.com")
SCANS_SLACK_EMAIL = os.environ.get("SCANS_SLACK_EMAIL", SCANS_EMAIL)
ASSIGNMENTS_EMAIL = os.environ.get("ASSIGNMENTS_EMAIL", "assignments@muckrock.com")

ADDRESS_NAME = os.environ.get("ADDRESS_NAME", "MuckRock News")
ADDRESS_DEPT = os.environ.get("ADDRESS_DEPT", "DEPT MR {pk}")
ADDRESS_STREET = os.environ.get("ADDRESS_STREET", "263 Huntington Ave")
ADDRESS_CITY = os.environ.get("ADDRESS_CITY", "Boston")
ADDRESS_STATE = os.environ.get("ADDRESS_STATE", "MA")
ADDRESS_ZIP = os.environ.get("ADDRESS_ZIP", "02115")

PHONE_NUMBER = os.environ.get("PHONE_NUMBER", "(617) 299-1832")
PHONE_NUMBER_LINK = os.environ.get(
    "PHONE_NUMBER_LINK", "+1" + PHONE_NUMBER.translate({ord(i): None for i in "()- "})
)


DATA_UPLOAD_MAX_NUMBER_FIELDS = None

ADMINS = (("Mitchell Kotler", "mitch@muckrock.com"),)

MANAGERS = ADMINS

# Local time zone for this installation. Choices can be found here:
# http://en.wikipedia.org/wiki/List_of_tz_zones_by_name
# although not all choices may be available on all operating systems.
# If running in a Windows environment this must be set to the same as your
# system time zone.
TIME_ZONE = "America/New_York"
USE_TZ = True

ENV = os.environ.get("DJANGO_ENV", "dev")

# Language code for this installation. All choices can be found here:
# http://www.i18nguy.com/unicode/language-identifiers.html
LANGUAGE_CODE = "en-us"

# If you set this to False, Django will make some optimizations so as not
# to load the internationalization machinery.
USE_I18N = False

# Absolute path to the directory that holds media.
# Example: "/home/media/media.lawrence.com/"
STATIC_ROOT = os.path.join(SITE_ROOT, "static")
MEDIA_ROOT = os.path.join(STATIC_ROOT, "media")
ASSETS_ROOT = os.path.join(SITE_ROOT, "assets")

STATICFILES_DIRS = (
    os.path.join(SITE_ROOT, "assets"),
    os.path.join(SITE_ROOT, "assets", "dist"),
)

# DJANGO_VITE configuration is defined in environment-specific settings
# (local.py, production.py, etc.) to properly reference DEBUG


THUMBNAIL_CACHE_DIMENSIONS = True

# Boto3S3Storage configuration
STORAGES = {
    "default": {
        "BACKEND": "muckrock.core.storage.MediaRootS3BotoStorage",
    },
    "staticfiles": {
        "BACKEND": "muckrock.core.storage.CachedS3Boto3Storage",
    },
}
THUMBNAIL_DEFAULT_STORAGE = STORAGES["default"]["BACKEND"]
THUMBNAIL_STORAGE = STORAGES["default"]["BACKEND"]
CLEAN_S3_ON_FOIA_DELETE = True

# Settings for static bucket storage
AWS_STORAGE_BUCKET_NAME = os.environ.get("AWS_STORAGE_BUCKET_NAME", "muckrock-devel2")
AWS_AUTOIMPORT_BUCKET_NAME = os.environ.get(
    "AWS_AUTOIMPORT_BUCKET_NAME", "muckrock-autoimprot-devel"
)
AWS_AUTOIMPORT_PATH = os.environ.get("AWS_AUTOIMPORT_PATH", "scans/")
AWS_S3_CUSTOM_DOMAIN = os.environ.get("CLOUDFRONT_DOMAIN")
STATIC_URL = (
    f"https://{AWS_S3_CUSTOM_DOMAIN}/"
    if AWS_S3_CUSTOM_DOMAIN
    else f"https://{AWS_STORAGE_BUCKET_NAME}.s3.amazonaws.com/"
)
AWS_QUERYSTRING_AUTH = False
AWS_HEADERS = {
    "Expires": "Thu, 31 Dec 2099 20:00:00 GMT",
    "Cache-Control": "max-age=94608000",
}
# Note: AWS_DEFAULT_ACL is kept for backwards compatibility with other storage classes
# but CachedS3Boto3Storage overrides this to None to work with modern S3 security
AWS_DEFAULT_ACL = os.environ.get("AWS_STORAGE_DEFAULT_ACL", "public-read")
# Modern way to set object parameters for S3
# Works with AWS S3 buckets that have "Block Public Access" enabled
AWS_S3_OBJECT_PARAMETERS = {
    "CacheControl": "max-age=94608000",
}
AWS_S3_MAX_MEMORY_SIZE = int(os.environ.get("AWS_S3_MAX_MEMORY_SIZE", 16 * 1024 * 1024))
AWS_S3_MIN_PART_SIZE = int(os.environ.get("AWS_S3_MIN_PART_SIZE", 16 * 1024 * 1024))

# Set these ENV vars for a separate user-data storage bucket
# (otherwise matches storage settings above)
AWS_MEDIA_BUCKET_NAME = os.environ.get("AWS_MEDIA_BUCKET_NAME", AWS_STORAGE_BUCKET_NAME)
AWS_MEDIA_QUERYSTRING_AUTH = os.environ.get(
    "AWS_MEDIA_QUERYSTRING_AUTH", AWS_QUERYSTRING_AUTH
)
AWS_MEDIA_CUSTOM_DOMAIN = os.environ.get("MEDIA_CLOUDFRONT_DOMAIN")
AWS_MEDIA_EXPIRATION_SECONDS = os.environ.get(
    "AWS_MEDIA_EXPIRATION_SECONDS", 432000
)  # Default is 5 days

if AWS_MEDIA_BUCKET_NAME == AWS_STORAGE_BUCKET_NAME:
    # Inherit bucket/cloudfront settings from static data if they match
    MEDIA_URL = ""
    AWS_MEDIA_CUSTOM_DOMAIN = AWS_S3_CUSTOM_DOMAIN
else:
    # Infer the media url from the custom domain or bucket name settings
    MEDIA_URL = (
        f"https://{AWS_MEDIA_CUSTOM_DOMAIN}/"
        if AWS_MEDIA_CUSTOM_DOMAIN
        else f"https://{AWS_MEDIA_BUCKET_NAME}.s3.amazonaws.com/"
    )

STATICFILES_FINDERS = (
    "django.contrib.staticfiles.finders.FileSystemFinder",
    "django.contrib.staticfiles.finders.AppDirectoriesFinder",
)

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [os.path.join(SITE_ROOT, "templates")],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.contrib.auth.context_processors.auth",
                "django.template.context_processors.debug",
                # 'django.template.context_processors.i18n',
                "django.template.context_processors.media",
                "django.template.context_processors.request",
                "django.contrib.messages.context_processors.messages",
                "muckrock.sidebar.context_processors.sidebar_info",
                "muckrock.core.context_processors.google_analytics",
                "muckrock.core.context_processors.mixpanel",
                "muckrock.core.context_processors.domain",
                "muckrock.core.context_processors.settings",
                "muckrock.core.context_processors.cache_timeout",
                "muckrock.core.context_processors.givebutter_campaign",
                "muckrock.core.context_processors.banner",
            ],
            "libraries": {"thumbnail": "easy_thumbnails.templatetags.thumbnail"},
            "debug": True,
        },
    }
]

FORM_RENDERER = "django.forms.renderers.TemplatesSetting"

MIDDLEWARE = (
    "corsheaders.middleware.CorsMiddleware",
    "django_hosts.middleware.HostsRequestMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "hijack.middleware.HijackUserMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "debug_toolbar.middleware.DebugToolbarMiddleware",
    "django.contrib.flatpages.middleware.FlatpageFallbackMiddleware",
    "social_django.middleware.SocialAuthExceptionMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "reversion.middleware.RevisionMiddleware",
    "django_hosts.middleware.HostsResponseMiddleware",
    "simple_history.middleware.HistoryRequestMiddleware",
    "daily_active_users.middleware.DailyActiveUserMiddleware",
    "muckrock.core.middleware.FlatpageRedirectMiddleware",
    "muckrock.core.middleware.LogHTTPMiddleware",
)

FLATPAGES_REDIRECTS = {
    "www.foiamachine.org": {
        "/about/": (
            "https://help.muckrock.com/FOIA-Machine-19ef8892696381929466c66acc213128"
        )
    },
    "www.muckrock.com": {
        "/about/how-we-work/": (
            "https://help.muckrock.com/19ef889269638140b169c8224a4c7c05"
        ),
        "/api/": "https://help.muckrock.com/19ef8892696381e88627c50e4ee90ed4",
        "/faq/": ("https://help.muckrock.com/19ef88926963814ea7e8e947b7fb6222"),
    },
}

INTERNAL_IPS = ("127.0.0.1",)

MESSAGE_STORAGE = "django.contrib.messages.storage.session.SessionStorage"

ROOT_URLCONF = "muckrock.core.urls"

INSTALLED_APPS = (
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.sites",
    "dal",
    "dal_select2",
    "django.contrib.admin",
    "django.contrib.sitemaps",
    "django.contrib.messages",
    "django.contrib.flatpages",
    "django.contrib.humanize",
    "django.contrib.staticfiles",
    "django.forms",
    "corsheaders",
    "debug_toolbar",
    "django_premailer",
    "djcelery_email",
    "easy_thumbnails",
    "sorl.thumbnail",
    "gunicorn",
    "localflavor",
    "rest_framework",
    "rest_framework.authtoken",
    "reversion",
    "robots",
    "rules.apps.AutodiscoverRulesConfig",
    "storages",
    "taggit",
    "watson",
    "django_vite",
    "django_hosts",
    "hijack",
    "django_filters",
    "constance",
    "constance.backends.database",
    "django_extensions",
    "social_django",
    "muckrock.accounts",
    "muckrock.accounts.stats_api",
    "muckrock.foia",
    "muckrock.news",
    "muckrock.core",
    "muckrock.tags",
    "muckrock.agency",
    "muckrock.jurisdiction",
    "muckrock.business_days",
    "muckrock.qanda",
    "muckrock.crowdfund",
    "muckrock.sidebar",
    "muckrock.task",
    "muckrock.message",
    "muckrock.organization",
    "muckrock.organization.stats_api",
    "muckrock.project",
    "muckrock.mailgun",
    "muckrock.foiamachine",
    "muckrock.fine_uploader",
    "muckrock.communication",
    "muckrock.portal",
    "muckrock.crowdsource",
    "muckrock.gethelp",
    "muckrock.mcp_server",
    "daily_active_users",
    "actstream",
    "simple_history",
    "anymail",
    "drf_spectacular",
)


def show_toolbar(request):
    """show toolbar on the site"""
    if (boolcheck(os.environ.get("SHOW_DDT", False))) or (
        request.user and request.user.username == "mitch"
    ):
        return True
    return False


DEBUG_TOOLBAR_CONFIG = {"SHOW_TOOLBAR_CALLBACK": show_toolbar, "JQUERY_URL": ""}

DEBUG_TOOLBAR_PATCH_SETTINGS = False

urllib.parse.uses_netloc.append("redis")

REDIS_URL = os.environ.get(
    "REDISTOGO_URL", os.environ.get("REDIS_URL", "redis://localhost:6379/0")
)
CELERY_BROKER_URL = REDIS_URL
CELERY_BROKER_TRANSPORT_OPTIONS = {"visibility_timeout": 25 * 60 * 60}

CELERY_BEAT_SCHEDULE = {
    "store_statistics": {
        "task": "muckrock.accounts.tasks.store_statistics",
        "schedule": crontab(hour=7, minute=30),
    },
    "db_cleanup": {
        "task": "muckrock.accounts.tasks.db_cleanup",
        "schedule": crontab(hour=1, minute=0),
        "options": {
            "time_limit": 1800,
            "soft_time_limit": 1740,
        },
    },
    "stale": {
        "task": "muckrock.agency.tasks.stale",
        "schedule": crontab(day_of_week="sunday", hour=4, minute=0),
    },
    "close_expired": {
        "task": "muckrock.crowdfund.tasks.close_expired",
        "schedule": crontab(hour=0, minute=0),
    },
    "retry_stuck_documents": {
        "task": "muckrock.foia.tasks.retry_stuck_documents",
        "schedule": crontab(hour=0, minute=20),
    },
    "followup_requests": {
        "task": "muckrock.foia.tasks.followup_requests",
        "schedule": crontab(hour=1, minute=0),
        "options": {
            "time_limit": 600,
            "soft_time_limit": 570,
        },
    },
    "followup_portal_requests": {
        "task": "muckrock.foia.tasks.followup_portal_requests",
        "schedule": crontab(hour=20, minute=30),
    },
    "embargo_warn": {
        "task": "muckrock.foia.tasks.embargo_warn",
        "schedule": crontab(hour=6, minute=0),
    },
    "embargo_expire": {
        "task": "muckrock.foia.tasks.embargo_expire",
        "schedule": crontab(hour=0, minute=0),
    },
    "autoimport": {
        "task": "muckrock.foia.tasks.autoimport",
        "schedule": crontab(hour=2, minute=0),
        "options": {
            "time_limit": 36000,
            "soft_time_limit": 35700,
        },
    },
    "hourly_digest": {
        "task": "muckrock.message.tasks.hourly_digest",
        "schedule": crontab(hour="*/1", minute=0),  # every hour
    },
    "daily_digest": {
        "task": "muckrock.message.tasks.daily_digest",
        "schedule": crontab(hour=10, minute=0),
    },
    "weekly_digest": {
        "task": "muckrock.message.tasks.weekly_digest",
        "schedule": crontab(day_of_week=1, hour=10, minute=0),
    },
    "monthly_digest": {
        "task": "muckrock.message.tasks.monthly_digest",
        "schedule": crontab(day_of_month=1, hour=10, minute=0),
    },
    "staff_digest": {
        "task": "muckrock.message.tasks.staff_digest",
        "schedule": crontab(hour=9, minute=30),
    },
    "cleanup_flags": {
        "task": "muckrock.task.tasks.cleanup_flags",
        "schedule": crontab(hour=4, minute=0),
    },
    "cleanup_status_change": {
        "task": "muckrock.task.tasks.cleanup_status_change",
        "schedule": crontab(hour=3, minute=0),
    },
    "grab_documentcloud_stats": {
        "task": "muckrock.stats.tasks.fetch_and_load_documentcloud_stats",
        "schedule": crontab(hour=3, minute=0),
    },
    "permission_digest": {
        "task": "muckrock.accounts.tasks.permission_digest",
        "schedule": crontab(day_of_week="mon", hour=7, minute=0),
    },
}

PERMISSIONS_DIGEST_EMAILS = os.environ.get(
    "PERMISSIONS_DIGEST_EMAILS", default=""
).split(",")

CELERY_SEND_EVENT = True
CELERY_TASK_IGNORE_RESULTS = True
CELERY_IMPORTS = (
    "muckrock.accounts.tasks",
    "muckrock.agency.tasks",
    "muckrock.crowdsource.tasks",
    "muckrock.foia.tasks",
    "muckrock.portal.tasks",
    "muckrock.squarelet.tasks",
    "muckrock.task.tasks",
)
CELERY_WORKER_MAX_TASKS_PER_CHILD = os.environ.get(
    "CELERY_WORKER_MAX_TASKS_PER_CHILD", 100
)
CELERY_TASK_TIME_LIMIT = os.environ.get("CELERY_TASK_TIME_LIMIT", 5 * 60)
CELERY_TASK_ROUTES = {"muckrock.foia.tasks.send_fax": {"queue": "phaxio"}}
CELERY_WORKER_CONCURRENCY = os.environ.get("CELERY_WORKER_CONCURRENCY")
CELERY_REDIS_MAX_CONNECTIONS = os.environ.get("CELERY_REDIS_MAX_CONNECTIONS")
if CELERY_REDIS_MAX_CONNECTIONS is not None:
    CELERY_REDIS_MAX_CONNECTIONS = int(CELERY_REDIS_MAX_CONNECTIONS)
CELERY_TIMEZONE = TIME_ZONE

AUTHENTICATION_BACKENDS = (
    "rules.permissions.ObjectPermissionBackend",
    "muckrock.accounts.backends.SquareletBackend",
    "django.contrib.auth.backends.ModelBackend",
    "sesame.backends.ModelBackend",
)
ABSOLUTE_URL_OVERRIDES = {
    "auth.user": lambda u: reverse("acct-profile", kwargs={"username": u.username})
}

DBSETTINGS_USE_SITES = False

SESAME_MAX_AGE = 60 * 10

ASSETS_DEBUG = False

LOGZIO_TOKEN = os.environ.get("LOGZIO_TOKEN", "")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": True,
    "root": {"level": "WARNING", "handlers": ["console"]},
    "formatters": {
        "verbose": {
            "format": "%(levelname)s %(asctime)s %(module)s %(process)d "
            "%(thread)d %(message)s"
        },
        "simple": {"format": "%(levelname)s %(message)s"},
    },
    "filters": {"require_debug_false": {"()": "django.utils.log.RequireDebugFalse"}},
    "handlers": {
        "null": {"level": "DEBUG", "class": "logging.NullHandler"},
        "console": {
            "level": "INFO",
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
        "mail_admins": {
            "level": "WARNING",
            "filters": ["require_debug_false"],
            "class": "django.utils.log.AdminEmailHandler",
        },
    },
    "loggers": {
        "django": {"handlers": ["null"], "propagate": True, "level": "INFO"},
        "django.request": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        },
        "muckrock": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
        "django.db.backends": {
            "level": "ERROR",
            "handlers": ["console"],
            "propagate": False,
        },
        "http_requests": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
    },
}

# Only register the logzio handler when a token is configured; otherwise
# LogzioHandler raises at startup and blocks the whole logging config.
if LOGZIO_TOKEN:
    LOGGING["handlers"]["logzio"] = {
        "class": "logzio.handler.LogzioHandler",
        "level": "INFO",
        "token": LOGZIO_TOKEN,
        "logzio_type": "muckrock",
        "logs_drain_timeout": 5,
        "url": "https://listener.logz.io:8071",
    }
    LOGGING["loggers"]["http_requests"]["handlers"] = ["logzio"]

# these will be set in local settings if not in env var

# Make this unique, and don't share it with anybody.
SECRET_KEY = os.environ.get("SECRET_KEY")

AWS_ACCESS_KEY_ID = os.environ.get("AWS_ACCESS_KEY_ID")
AWS_SECRET_ACCESS_KEY = os.environ.get("AWS_SECRET_ACCESS_KEY")

STRIPE_SECRET_KEY = os.environ.get("STRIPE_SECRET_KEY")
STRIPE_PUB_KEY = os.environ.get("STRIPE_PUB_KEY")
STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET")

MAILCHIMP_API_KEY = os.environ.get("MAILCHIMP_API_KEY", "")
MAILCHIMP_API_ROOT = "https://us2.api.mailchimp.com/3.0"
MAILCHIMP_LIST_DEFAULT = "20aa4a931d"

MAILGUN_ACCESS_KEY = os.environ.get("MAILGUN_ACCESS_KEY")
MAILGUN_SERVER_NAME = os.environ.get("MAILGUN_SERVER_NAME", "requests.muckrock.com")
MAILGUN_API_URL = os.environ.get(
    "MAILGUN_API_URL", f"https://api.mailgun.net/v3/{MAILGUN_SERVER_NAME}"
)


EMAIL_SUBJECT_PREFIX = "[Muckrock]"
EMAIL_BACKEND = os.environ.get(
    "EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend"
)

DOCUMENTCLOUD_BETA_USERNAME = os.environ.get("DOCUMENTCLOUD_BETA_USERNAME")
DOCUMENTCLOUD_BETA_PASSWORD = os.environ.get("DOCUMENTCLOUD_BETA_PASSWORD")

PHAXIO_KEY = os.environ.get("PHAXIO_KEY")
PHAXIO_SECRET = os.environ.get("PHAXIO_SECRET")
PHAXIO_BATCH_DELAY = os.environ.get("PHAXIO_BATCH_DELAY", 300)
PHAXIO_CALLBACK_TOKEN = os.environ.get("PHAXIO_CALLBACK_TOKEN")

LOB_SECRET_KEY = os.environ.get("LOB_SECRET_KEY")
LOB_WEBHOOK_KEY = os.environ.get("LOB_WEBHOOK_KEY", "secret")
LOB_BANK_ACCOUNT_ID = os.environ.get("LOB_BANK_ACCOUNT_ID")

SLACK_WEBHOOK_URL = os.environ.get("SLACK_WEBHOOK_URL", "")

url = urllib.parse.urlparse(
    os.environ.get("DATABASE_URL", "postgres://vagrant@localhost/muckrock")
)

# Update with environment configuration.
DATABASES = {
    "default": {
        "NAME": url.path[1:],
        "USER": url.username,
        "PASSWORD": url.password,
        "HOST": url.hostname,
        "PORT": url.port,
        "CONN_MAX_AGE": int(os.environ.get("CONN_MAX_AGE", 500)),
        "ENGINE": "django.db.backends.postgresql_psycopg2",
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.AutoField"

CACHES = {
    "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
    "lock": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": REDIS_URL,
        "OPTIONS": {"CLIENT_CLASS": "django_redis.client.DefaultClient"},
    },
}
if REDIS_URL.startswith("rediss:"):
    CACHES["lock"]["OPTIONS"]["CONNECTION_POOL_KWARGS"] = {"ssl_cert_reqs": None}
DEFAULT_CACHE_TIMEOUT = 15 * 60

REST_FRAMEWORK = {
    "DEFAULT_PAGINATION_CLASS": "muckrock.core.pagination.StandardPagination",
    "DEFAULT_FILTER_BACKENDS": (
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.OrderingFilter",
        "rest_framework.filters.SearchFilter",
    ),
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework.authentication.TokenAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": (
        "rest_framework.permissions.DjangoModelPermissionsOrAnonReadOnly",
    ),
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
}

# Pagination defaults, default for standard pagination was 50
# so this is what both standard and cursor fall back to
DEFAULT_PAGE_SIZE = int(os.environ.get("DEFAULT_PAGE_SIZE", 50))
MAX_PAGE_SIZE = int(os.environ.get("MAX_PAGE_SIZE", 100))
APIV2_MAX_PAGE_SIZE = int(os.environ.get("APIV2_MAX_PAGE_SIZE", 100))

# See muckrock/core/pagination.py to see what this does
API_PAGINATION_COUNT_MODE = int(os.environ.get("API_PAGINATION_COUNT_MODE", 1))
if API_PAGINATION_COUNT_MODE not in (0, 1, 2):
    raise ImproperlyConfigured("API_PAGINATION_COUNT_MODE must be 0, 1 or 2")

SPECTACULAR_SETTINGS = {
    "TITLE": "MuckRock API",
    # 'DESCRIPTION': 'Your project description',
    "VERSION": "2.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    # OTHER SETTINGS
    "PREPROCESSING_HOOKS": ["muckrock.core.utils.custom_preprocessing_hook"],
    "REDOC_DIST": "https://cdn.jsdelivr.net/npm/redoc@2",
}

SIMPLE_JWT = {
    "ALGORITHM": "RS256",
    "VERIFYING_KEY": os.environ["JWT_VERIFYING_KEY"].replace("\\n", "\n"),
    "AUDIENCE": ["muckrock"],
    "USER_ID_FIELD": "profile__uuid",
}

# MCP server (muckrock/asgi_mcp.py), which runs as its own Heroku app
MCP_RESOURCE_URL = os.environ.get("MCP_RESOURCE_URL", "http://localhost:8001/mcp")
MCP_ALLOWED_HOSTS = os.environ.get(
    "MCP_ALLOWED_HOSTS", "localhost:*,127.0.0.1:*"
).split(",")
MCP_ALLOWED_ORIGINS = [
    origin for origin in os.environ.get("MCP_ALLOWED_ORIGINS", "").split(",") if origin
]
# Each thread can hold a Postgres connection, per uvicorn worker
MCP_THREAD_LIMIT = int(os.environ.get("MCP_THREAD_LIMIT", 8))


# handle preview deploys
HEROKU_APP_NAME = os.environ.get("HEROKU_APP_NAME", "")

# Parent domain for review app hostnames, default is bare herokuapp.com
REVIEW_APP_BASE_DOMAIN = os.environ.get("REVIEW_APP_BASE_DOMAIN", "herokuapp.com")

if "ALLOWED_HOSTS" in os.environ:
    ALLOWED_HOSTS = os.environ["ALLOWED_HOSTS"].split(",")
else:
    ALLOWED_HOSTS = []

# Add the review app's host to allowed hosts
if ENV == "staging" and HEROKU_APP_NAME:
    ALLOWED_HOSTS.append(f"{HEROKU_APP_NAME}.{REVIEW_APP_BASE_DOMAIN}")


ACTSTREAM_SETTINGS = {"MANAGER": "muckrock.core.managers.MRActionManager"}

SOUTH_MIGRATION_MODULES = {
    "taggit": "taggit.south_migrations",
    "easy_thumbnails": "easy_thumbnails.south_migrations",
}

ROBOTS_CACHE_TIMEOUT = 60 * 60 * 24
ROBOTS_SITE_BY_REQUEST = True

PACKAGE_MONITOR_REQUIREMENTS_FILE = os.path.join(SITE_ROOT, "../requirements.txt")

TAGGIT_CASE_INSENSITIVE = True
TAGGIT_TAGS_FROM_STRING = "muckrock.tags.models.parse_tags"

ROOT_HOSTCONF = "muckrock.core.hosts"
DEFAULT_HOST = "default"

# Organization Settings

ORG_MIN_SEATS = 3
ORG_PRICE_PER_SEAT = 2000
ORG_REQUESTS_PER_SEAT = 10

# development urls
MUCKROCK_URL = os.environ.get("MUCKROCK_URL", "https://dev.muckrock.com")
FOIAMACHINE_URL = os.environ.get("FOIAMACHINE_URL", "https://dev.foiamachine.org")
SQUARELET_URL = os.environ.get("SQUARELET_URL", "https://dev.squarelet.com")
DOCCLOUD_URL = os.environ.get("DOCCLOUD_URL", "https://www.dev.documentcloud.org")
DOCCLOUD_EMBED_URL = os.environ.get("DOCCLOUD_EMBED_URL", DOCCLOUD_URL)
DOCCLOUD_API_URL = os.environ.get(
    "DOCCLOUD_API_URL", "https://api.dev.documentcloud.org"
)
DOCCLOUD_ASSET_URL = os.environ.get(
    "DOCCLOUD_ASSET_URL", "http://minio.documentcloud.org:9000/documents/"
)

# Fallback, used for development
DEFAULT_DOCCLOUD_OEMBED_REGEX = r"https?://(www\.)?dev\.documentcloud\.org/documents/.*"

DOCCLOUD_OEMBED_REGEX = os.environ.get(
    "DOCCLOUD_OEMBED_REGEX",
    DEFAULT_DOCCLOUD_OEMBED_REGEX,
)

DOCCLOUD_OEMBED_ENDPOINT = f"{DOCCLOUD_API_URL}/api/oembed/"

if ENV == "staging" and HEROKU_APP_NAME:
    MUCKROCK_URL = f"https://{HEROKU_APP_NAME}.{REVIEW_APP_BASE_DOMAIN}"

# Limit CORS support to just API endpoints
CORS_URLS_REGEX = r"^/api(_v\d)?/.*$"
# Limit CORS origin to just FOIA machine
CORS_ALLOWED_ORIGIN_REGEXES = (r"^(https?://)?(\w+\.)?foiamachine\.org(:\d+)?$",)
CORS_ALLOW_CREDENTIALS = True

# Django Filter settings
FILTERS_HELP_TEXT_EXCLUDE = False
FILTERS_HELP_TEXT_FILTER = False

# fine uploader
MAX_ATTACHMENT_SIZE = 5 * 1024 * 1024
MAX_ATTACHMENT_NUM = 3
# maximum for outgoing messages, including staff
MAX_ATTACHMENT_TOTAL_SIZE = 20 * 1024 * 1024
DEFAULT_UPLOAD_MIME_UNKNOWN = "application/octet-stream"
ALLOWED_FILE_MIMES = [
    "application/pdf",
    "image/jpeg",
    "image/png",
    "image/tiff",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.oasis.opendocument.text",
    "text/html",
    "text/plain",
    "text/csv",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
]
ALLOWED_FILE_EXTS = [
    "pdf",
    "jpg",
    "png",
    "tif",
    "doc",
    "docx",
    "odt",
    "html",
    "txt",
    "csv",
    "xls",
    "xlsx",
]

# for django-phonenumber-field
PHONENUMBER_DB_FORMAT = "INTERNATIONAL"
PHONENUMBER_DEFAULT_REGION = "US"
PHONENUMBER_DEFAULT_FORMAT = "NATIONAL"

# for generating pdfs using FPDF
FONT_PATH = "/usr/share/fonts/truetype/dejavu/"

CHECK_EMAIL = os.environ.get("CHECK_EMAIL", "")
CHECK_LIMIT = int(os.environ.get("CHECK_LIMIT", 200))
CHECK_NOTIFICATIONS = boolcheck(os.environ.get("CHECK_NOTIFICATIONS", False))

CONSTANCE_BACKEND = "constance.backends.database.DatabaseBackend"
CONSTANCE_SUPERUSER_ONLY = False
CONSTANCE_CONFIG = OrderedDict(
    [
        ("GIVEBUTTER_CAMPAIGN_ID", ("g6R32g", "Givebutter Campaign ID")),
        (
            "GIVEBUTTER_URL",
            ("https://www.givebutter.org/muckrock/", "Givebutter donation page URL"),
        ),
        ("ENABLE_FOLLOWUP", (True, "Enable automated followups")),
        (
            "ENABLE_WEEKEND_FOLLOWUP",
            (False, "Enable automated followups during weekends"),
        ),
        (
            "DISABLED_FOLLOWUP_MESSAGE",
            (
                "Automated followups are currently globally disabled.",
                "Message to show while automated followups are disabled",
            ),
        ),
        (
            "FOLLOWUP_DAYS_PORTAL",
            (90, "Number of days between auto followups for requests using a portal"),
        ),
        (
            "FOLLOWUP_DAYS_FEDERAL",
            (30, "Number of days between auto followups for federal requests"),
        ),
        (
            "FOLLOWUP_DAYS_OTHER",
            (15, "Number of days between auto followups for state and local requests"),
        ),
        (
            "FOLLOWUP_SPREAD_MINUTES",
            (120, "Minutes over which each night's auto followups are spread out"),
        ),
        (
            "MODERATION_KEYWORDS",
            ("!\n?", "Keywords to trigger manual moderation - one per line"),
        ),
        (
            "MODERATION_REGEX",
            (r"\d{3}-\d{2}-\d{4}", "Regex to trigger manual moderation - one per line"),
        ),
        (
            "NOREPLY_EMAILS",
            (
                "noreply\nno-reply\nno_reply\ndonotreply\ndo_not_reply\ndo-not-reply",
                "Do not use emails containing this string",
            ),
        ),
        ("AUTO_LOB", (False, "Automatically send snail mail via Lob")),
        ("AUTO_LOB_PAY", (False, "Automatically send checks via Lob")),
        ("AUTO_LOB_APPEAL", (False, "Automatically send appeal snail mail via Lob")),
        (
            "ENABLE_ML",
            (True, "Automatically resolve response tasks by machine learning"),
        ),
        (
            "CONFIDENCE_MIN",
            (70, "Minimum percent confidence level to automatically resolve"),
        ),
        (
            "ENABLE_GLOO",
            (False, "Run Gloo LLM to classify response tasks"),
        ),
        (
            "USE_GLOO",
            (
                False,
                "Automatically resolve response tasks with Gloo LLM classification",
            ),
        ),
        (
            "GLOO_RESOLVE_PAYMENTS",
            (
                False,
                "Allow Gloo to resolve payment status response tasks",
            ),
        ),
        ("NEW_USER_GOAL_INIT", (0, "Initial goal for monthly new user registration")),
        (
            "NEW_USER_GOAL_GROWTH",
            (1.07, "Expected monthly growth rate for new user registration"),
        ),
        (
            "NEW_USER_START_DATE",
            (
                date(2018, 1, 1),
                "Month that the initial new user registration goal applies to",
            ),
        ),
        ("PAGE_VIEWS_GOAL_INIT", (0, "Initial goal for monthly page views")),
        (
            "PAGE_VIEWS_GOAL_GROWTH",
            (1.07, "Expected monthly growth rate for page views"),
        ),
        (
            "PAGE_VIEWS_START_DATE",
            (date(2018, 1, 1), "Month that the initial page views goal applies to"),
        ),
    ]
)
CONSTANCE_CONFIG_FIELDSETS = {
    "General Options": ("GIVEBUTTER_CAMPAIGN_ID", "GIVEBUTTER_URL"),
    "FOIA Options": (
        "ENABLE_FOLLOWUP",
        "ENABLE_WEEKEND_FOLLOWUP",
        "DISABLED_FOLLOWUP_MESSAGE",
        "FOLLOWUP_DAYS_PORTAL",
        "FOLLOWUP_DAYS_FEDERAL",
        "FOLLOWUP_DAYS_OTHER",
        "FOLLOWUP_SPREAD_MINUTES",
        "MODERATION_KEYWORDS",
        "MODERATION_REGEX",
        "NOREPLY_EMAILS",
    ),
    "Lob Options": ("AUTO_LOB", "AUTO_LOB_PAY", "AUTO_LOB_APPEAL"),
    "Machine Learning Options": (
        "ENABLE_ML",
        "CONFIDENCE_MIN",
        "ENABLE_GLOO",
        "USE_GLOO",
        "GLOO_RESOLVE_PAYMENTS",
    ),
    "Dashboard Options": (
        "NEW_USER_GOAL_INIT",
        "NEW_USER_GOAL_GROWTH",
        "NEW_USER_START_DATE",
        "PAGE_VIEWS_GOAL_INIT",
        "PAGE_VIEWS_GOAL_GROWTH",
        "PAGE_VIEWS_START_DATE",
    ),
}

# for google analytics
VIEW_ID = os.environ.get("VIEW_ID", "")

HIJACK_PERMISSION_CHECK = "muckrock.accounts.permissions.can_hijack"

MULTI_REVIEW_AMOUNT = 2

MIXPANEL_TOKEN = os.environ.get("MIXPANEL_TOKEN", "f0342a5341ddad56dfa73505aa604c74")

ZOHO_TOKEN = os.environ.get("ZOHO_TOKEN")
ZOHO_URL = os.environ.get("ZOHO_URL", "https://desk.zoho.com/api/v1/")
ZOHO_ORG_ID = os.environ.get("ZOHO_ORG_ID", "669309916")
ZOHO_DEPT_IDS = {
    "muckrock": os.environ.get("ZOHO_DEPT_ID_MR", "280313000000006907"),
    "documentcloud": os.environ.get("ZOHO_DEPT_ID_DC", "280313000000190114"),
    "foiamachine": os.environ.get("ZOHO_DEPT_ID_FM", "280313000000194669"),
}

SOCIAL_AUTH_JSONFIELD_ENABLED = True
SOCIAL_AUTH_SQUARELET_KEY = os.environ.get("SQUARELET_KEY")
SOCIAL_AUTH_SQUARELET_SECRET = SQUARELET_SECRET = os.environ.get("SQUARELET_SECRET")
SOCIAL_AUTH_SQUARELET_SCOPE = ["uuid", "organizations", "preferences"]
SOCIAL_AUTH_SQUARELET_AUTH_EXTRA_ARGUMENTS = {"intent": "muckrock"}
SOCIAL_AUTH_TRAILING_SLASH = False

SOCIAL_AUTH_PIPELINE = (
    "social_core.pipeline.social_auth.social_details",
    "social_core.pipeline.social_auth.social_uid",
    "social_core.pipeline.social_auth.auth_allowed",
    "social_core.pipeline.social_auth.social_user",
    "social_core.pipeline.user.get_username",
    "muckrock.accounts.pipeline.associate_by_uuid",
    "social_core.pipeline.user.create_user",
    "muckrock.accounts.pipeline.save_profile",
    "muckrock.accounts.pipeline.save_session_data",
    "social_core.pipeline.social_auth.associate_user",
    "social_core.pipeline.social_auth.load_extra_data",
    "social_core.pipeline.user.user_details",
)
SOCIAL_AUTH_LOGIN_ERROR_URL = "/"

# this allows communication from muckrock to squarelet to bypass rate limiting
BYPASS_RATE_LIMIT_SECRET = os.environ.get("BYPASS_RATE_LIMIT_SECRET", "")

# for sorl-thumbnails to avoid error
# https://github.com/jazzband/sorl-thumbnail/issues/564
THUMBNAIL_PRESERVE_FORMAT = True
# For easy thumbnails
THUMBNAIL_PRESERVE_EXTENSIONS = ("png",)

# Minimum thefuzz partial_ratio score (0-100) for agency name matching
AGENCY_FUZZY_MATCH_CUTOFF = int(os.environ.get("AGENCY_FUZZY_MATCH_CUTOFF", 83))


# ZenDesk
USE_ZENDESK = boolcheck(os.environ.get("USE_ZENDESK", False))
ZENDESK_TOKEN = os.environ.get("ZENDESK_TOKEN", "")
ZENDESK_EMAIL = os.environ.get("ZENDESK_EMAIL", "")
ZENDESK_SUBDOMAIN = os.environ.get("ZENDESK_SUBDOMAIN", "muckrock")

X_FRAME_OPTIONS = "SAMEORIGIN"

USE_SCOUT = False

DOCCLOUD_EXTENSIONS = os.environ.get("DOCCLOUD_EXTENSIONS", ".pdf,.doc,.docx").split(
    ","
)
DOCCLOUD_PROCESSING_WAIT = int(os.environ.get("DOCCLOUD_PROCESSING_WAIT", 60))

AGENCY_SESSION_TIME = int(os.environ.get("AGENCY_SESSION_TIME", 7200))

FOIA_TASKS_STAFF_ONLY = boolcheck(os.environ.get("FOIA_TASKS_STAFF_ONLY", True))

SIMPLE_HISTORY_HISTORY_CHANGE_REASON_USE_TEXT_FIELD = True

USE_PLAUSIBLE = boolcheck(os.environ.get("USE_PLAUSIBLE", False))

SEND_STAFF_DIGEST = boolcheck(os.environ.get("SEND_STAFF_DIGEST", True))

SECURE_CROSS_ORIGIN_OPENER_POLICY = os.environ.get(
    "SECURE_CROSS_ORIGIN_OPENER_POLICY", "same-origin"
)

# Settings to auto-disable the GovQA automation
GOVQA_DISABLE_TIME_LIMIT = os.environ.get("GOVQA_DISABLE_TIME_LIMIT", 5)
GOVQA_DISABLE_AMOUNT = os.environ.get("GOVQA_DISABLE_AMOUNT", 3)

# File size download limit for fetching dropbox links
MAX_LINK_DOWNLOAD_SIZE = int(
    os.environ.get("MAX_LINK_DOWNLOAD_SIZE", 500 * 1024 * 1024)
)

# Automatically download files from Dropbox links in incoming mail
ENABLE_DOWNLOAD_LINKS = boolcheck(os.environ.get("ENABLE_DOWNLOAD_LINKS", True))

# APIv1 Killswitch
ENABLE_API_V1 = boolcheck(os.environ.get("ENABLE_API_V1", True))

# User agent to identify our service
SERVICE_USER_AGENT = os.environ.get("SERVICE_USER_AGENT", "muckrock requests")

# User agent for OIDC login calls from social-auth-core
SOCIAL_AUTH_SQUARELET_USER_AGENT = SERVICE_USER_AGENT

# API_v2 auth switch
API_V2_AUTH = boolcheck(os.environ.get("API_V2_AUTH", True))

# Allow verified orgs to bypass multi-request review
VERIFIED_REQUEST_CHECKS_BYPASS = boolcheck(
    os.environ.get("VERIFIED_REQUEST_CHECKS_BYPASS", True)
)


# Killswitch for unauthenticated access to files
HIDE_FILES_FROM_SCRAPERS = boolcheck(os.environ.get("HIDE_FILES_FROM_SCRAPERS", False))
# Number of days for windows on our stats api
REQUEST_WINDOW_DAYS = int(os.environ.get("REQUEST_WINDOW_DAYS", 90))

# Max length of requested docs in composer
REQUESTED_DOCS_MAX_LENGTH = int(os.environ.get("REQUESTED_DOCS_MAX_LENGTH", 20000))

# Most recent communications shown in a task's collapsed history
PREVIOUS_COMMUNICATIONS_LIMIT = int(os.environ.get("PREVIOUS_COMMUNICATIONS_LIMIT", 10))

# Max amount of requests that can be comped in a single transaction
MAX_REQUESTS_CHANGE = int(os.environ.get("MAX_REQUESTS_CHANGE", 250))
