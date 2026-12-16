# SPDX-License-Identifier: AGPL-3.0-or-later
import os

from SBtools.settings.common import *  # noqa: F401,F403

SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', 'dev-insecure-secret-key-change-me')

DEBUG = True

DEBUG_PROPAGATE_EXCEPTIONS = True

INTERNAL_IPS = [
    '127.0.0.1',
]
