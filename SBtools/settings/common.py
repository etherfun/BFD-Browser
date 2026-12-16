# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared Django settings for the API-backed BSBbrowser."""
import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ALLOWED_HOSTS = ['*']

INSTALLED_APPS = [
    'browser.apps.BrowserConfig',
    'django_bootstrap5',
    'django.contrib.staticfiles',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.middleware.cache.UpdateCacheMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'browser.middleware.ApiBaseVaryMiddleware',
    'django.middleware.cache.FetchFromCacheMiddleware',
]

ROOT_URLCONF = 'SBtools.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [os.path.join(BASE_DIR, 'browser', 'templates')],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'browser.context_processors.api_settings',
            ],
        },
    },
]

WSGI_APPLICATION = 'SBtools.wsgi.application'

# The browser is a read-only API client: no local database is configured.
DATABASES = {}

LANGUAGE_CODE = 'en-us'

TIME_ZONE = 'UTC'

USE_I18N = True

USE_TZ = True

STATIC_URL = '/static/'

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
        },
    },
    'root': {
        'handlers': ['console'],
        'level': 'WARNING',
    },
}

CACHE_MIDDLEWARE_SECONDS = 30

CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'LOCATION': 'bsb-browser',
    }
}

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# SponsorBlock-compatible API client. All remote lookups go through these settings.
# There is no built-in default API server: when BSB_API_BASE_URL is empty,
# first-time visitors are redirected to /settings/api/ and must enter a working
# API base before using the site. Set BSB_API_BASE_URL to give the whole site a
# default API (this is required when BSB_ALLOW_CUSTOM_API_BASE is false).
BSB_API_BASE_URL = os.environ.get('BSB_API_BASE_URL', '').strip()
# When true, each browser may override the base URL at /settings/api/ with an
# HTTP-only cookie. Set to false on a shared deployment to pin the configured API.
BSB_ALLOW_CUSTOM_API_BASE = os.environ.get('BSB_ALLOW_CUSTOM_API_BASE', 'true').lower() in (
    '1', 'true', 'yes', 'on',
)
BSB_API_ORIGIN = os.environ.get('BSB_API_ORIGIN', 'BSBbrowser')
BSB_API_EXT_VERSION = os.environ.get('BSB_API_EXT_VERSION', '0.1.0')
BSB_API_TIMEOUT_SECONDS = float(os.environ.get('BSB_API_TIMEOUT_SECONDS', '10'))
BSB_USER_CACHE_SECONDS = int(os.environ.get('BSB_USER_CACHE_SECONDS', '300'))
BSB_STATS_CACHE_SECONDS = int(os.environ.get('BSB_STATS_CACHE_SECONDS', '300'))
BSB_SEGMENT_PAGE_SIZE = 10
