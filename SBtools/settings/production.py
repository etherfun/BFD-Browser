# SPDX-License-Identifier: AGPL-3.0-or-later
"""Django settings for a non-Docker production deployment."""
from os import environ

from SBtools.settings.common import *  # noqa: F401,F403

SECRET_KEY = environ['SECRET_KEY']

DEBUG = False

SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_SSL_REDIRECT = True

# Nginx terminates TLS and forwards X-Forwarded-Proto; without this header
# Django would redirect every proxied request again.
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

STATIC_ROOT = environ['STATIC_ROOT']
