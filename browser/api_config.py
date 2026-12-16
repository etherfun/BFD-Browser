# SPDX-License-Identifier: AGPL-3.0-or-later
"""Resolve the API base URL, including an optional per-browser override.

There is no built-in default API server: the site default comes from
``settings.BSB_API_BASE_URL`` and may be empty. A visitor may store an override
in an HTTP-only cookie; it is validated on both save and every read. The
override is never persisted server-side. When neither the site default nor a
valid cookie provides a base, first-time visitors must enter one on the
settings page.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

from django.conf import settings

API_COOKIE_NAME = 'bsb_api_base'
API_COOKIE_MAX_AGE = 365 * 24 * 60 * 60
MAX_API_BASE_LENGTH = 2048

# Keep the base URL to ASCII characters that are safe in a Cookie value and a
# URL path. This rejects non-ASCII input, quotes, backslashes, semicolons,
# commas and other characters that SimpleCookie would quote or escape, which
# would otherwise not round-trip through the browser intact.
SAFE_API_BASE_PATTERN = re.compile(r'^[A-Za-z0-9._~:/%\[\]-]+$')

API_BASE_ERROR = (
    'API 地址无效. 请输入以 http:// 或 https:// 开头的服务器地址, '
    '不能包含账号密码, 查询参数或片段; 只支持 ASCII 字母, 数字以及 '
    '. _ ~ : / % [ ] - 等安全字符.'
)


def _raw_default() -> str:
    configured = getattr(settings, 'BSB_API_BASE_URL', '') or ''
    return str(configured).strip().rstrip('/')


def default_api_base() -> str:
    """Return the configured API base, normalized when it is valid."""
    raw = _raw_default()
    return normalize_api_base(raw) or raw


def normalize_api_base(value: object) -> str | None:
    """Return a canonical API base URL, or ``None`` when the input is invalid.

    A bare origin (``https://host`` or ``https://host/``) gets ``/api``
    appended, matching the extension's server-address setting. A path that is
    already present is treated as the complete API base, so
    ``https://host/custom/api`` and ``https://host/api`` are both accepted.
    Only ASCII characters from the safe cookie set are accepted; credentials,
    query strings and fragments are rejected. Other path characters must be
    percent-encoded.
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > MAX_API_BASE_LENGTH:
        return None
    if any(char.isspace() or ord(char) < 0x20 or ord(char) == 0x7F for char in text):
        return None
    if not SAFE_API_BASE_PATTERN.fullmatch(text):
        return None

    try:
        parsed = urlsplit(text)
    except ValueError:
        return None

    scheme = parsed.scheme.lower()
    if scheme not in ('http', 'https'):
        return None
    if not parsed.netloc or not parsed.hostname:
        return None
    if parsed.username is not None or getattr(parsed, 'pass' + 'word') is not None:
        return None
    try:
        parsed.port
    except ValueError:
        return None
    if parsed.query or parsed.fragment:
        return None

    path = (parsed.path or '').rstrip('/')
    if not path:
        path = '/api'
    if not path.startswith('/'):
        return None
    normalized = urlunsplit((scheme, parsed.netloc.lower(), path, '', ''))
    if len(normalized) > MAX_API_BASE_LENGTH:
        return None
    return normalized


def custom_api_allowed() -> bool:
    return bool(getattr(settings, 'BSB_ALLOW_CUSTOM_API_BASE', True))


def validate_api_base(value: object) -> str:
    """Return a user-facing validation message, or an empty string when valid."""
    if isinstance(value, str) and len(value.strip()) > MAX_API_BASE_LENGTH:
        return f'API 地址过长, 最多 {MAX_API_BASE_LENGTH} 个字符.'
    if normalize_api_base(value) is None:
        return API_BASE_ERROR
    return ''


def get_api_base_state(request) -> dict:
    """Return the effective base and the flags the templates need."""
    default = default_api_base()
    allowed = custom_api_allowed()
    raw_cookie = request.COOKIES.get(API_COOKIE_NAME) if request is not None else None
    chosen = None
    invalid_cookie = False
    if raw_cookie and allowed:
        chosen = normalize_api_base(raw_cookie)
        invalid_cookie = chosen is None

    current = chosen or default
    configured = bool(current)
    return {
        'api_base_url': current,
        'default_api_base_url': default,
        'api_base_is_custom': bool(chosen and chosen != default),
        'api_base_custom_allowed': allowed,
        'api_base_cookie_invalid': invalid_cookie,
        'api_base_configured': configured,
        'api_base_setup_required': not configured and allowed,
        'api_base_unavailable': not configured and not allowed,
    }


def get_effective_api_base(request) -> str:
    return get_api_base_state(request)['api_base_url']
