# SPDX-License-Identifier: AGPL-3.0-or-later
"""Django settings for the API-only Docker image."""
from os import environ

from SBtools.settings.common import *  # noqa: F401,F403

SECRET_KEY = environ['SECRET_KEY']

DEBUG = False

SESSION_COOKIE_SECURE = environ.get('SESSION_COOKIE_SECURE', 'true').lower() in ('1', 'true', 'yes')
CSRF_COOKIE_SECURE = environ.get('CSRF_COOKIE_SECURE', 'true').lower() in ('1', 'true', 'yes')
SECURE_SSL_REDIRECT = environ.get('SECURE_SSL_REDIRECT', 'true').lower() in ('1', 'true', 'yes')

SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
USE_X_FORWARDED_HOST = True

STATIC_ROOT = environ.get('STATIC_ROOT', '/app/staticfiles')

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.middleware.cache.UpdateCacheMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'browser.middleware.ApiBaseVaryMiddleware',
    'django.middleware.cache.FetchFromCacheMiddleware',
]

STORAGES = {
    'default': {
        'BACKEND': 'django.core.files.storage.FileSystemStorage',
    },
    'staticfiles': {
        'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage',
    },
}
