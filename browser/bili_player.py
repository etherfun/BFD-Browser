# SPDX-License-Identifier: AGPL-3.0-or-later
"""Server-side API proxy for the experimental Bilibili player skip hook.

The embedded player page is fetched from ``player.bilibili.com`` and injected
into a sandboxed ``srcdoc`` iframe (see ``player-skip.js``). Its own API calls
must go to ``api.bilibili.com``, whose CORS policy only allows the
``https://player.bilibili.com`` origin. The full Django app therefore proxies
those requests (restricted to the player API prefixes) and adds the CORS
headers the sandboxed iframe needs.
"""
from __future__ import annotations

import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings

API_ORIGIN = 'https://api.bilibili.com'
ALLOWED_PATH_PATTERN = re.compile(r'^(?:x|bapis)/[A-Za-z0-9._~/-]+$')
MAX_PATH_LENGTH = 512
MAX_QUERY_LENGTH = 8192
MAX_BODY_BYTES = 2 * 1024 * 1024
DESKTOP_UA = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
    'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
)
UPSTREAM_HEADERS = {
    'User-Agent': DESKTOP_UA,
    'Accept': '*/*',
    'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
    'Referer': 'https://player.bilibili.com/',
    'Origin': 'https://player.bilibili.com',
    'Sec-Fetch-Site': 'same-site',
    'Sec-Fetch-Mode': 'cors',
    'Sec-Fetch-Dest': 'empty',
}


class BiliProxyError(Exception):
    """Raised when a proxied Bilibili API request cannot be completed."""


def normalize_bili_api_path(value: object) -> str | None:
    """Return a safe path below ``api.bilibili.com`` or ``None`` when rejected."""
    path = str(value or '').strip()
    if not path or len(path) > MAX_PATH_LENGTH:
        return None
    if '..' in path or '//' in path or '\\' in path:
        return None
    if not ALLOWED_PATH_PATTERN.fullmatch(path):
        return None
    if not path.startswith(('x/', 'bapis/')):
        return None
    return path


def build_bili_api_url(api_path: str, query: str = '') -> str | None:
    """Build the upstream URL for a validated player API path and raw query."""
    path = normalize_bili_api_path(api_path)
    if path is None:
        return None
    raw_query = str(query or '').lstrip('?')
    if len(raw_query) > MAX_QUERY_LENGTH:
        return None
    return f'{API_ORIGIN}/{path}' + (f'?{raw_query}' if raw_query else '')


def _read_body(response, limit: int = MAX_BODY_BYTES) -> bytes:
    body = response.read(limit + 1)
    if len(body) > limit:
        raise BiliProxyError('upstream response too large')
    return body


def fetch_bili_api(
    api_path: str,
    query: str = '',
    *,
    timeout: float | None = None,
) -> tuple[int, str, bytes]:
    """Fetch one player API request from ``api.bilibili.com``.

    Returns ``(status, content_type, body)``. HTTP error responses are passed
    through so the player can handle them; transport failures raise
    :class:`BiliProxyError`.
    """
    url = build_bili_api_url(api_path, query)
    if url is None:
        raise BiliProxyError('invalid Bilibili API path')
    request = Request(url, headers=dict(UPSTREAM_HEADERS), method='GET')
    effective_timeout = (
        timeout if timeout is not None else float(getattr(settings, 'BSB_API_TIMEOUT_SECONDS', 10))
    )
    try:
        with urlopen(request, timeout=effective_timeout) as response:
            content_type = response.headers.get('Content-Type') or 'application/octet-stream'
            return int(getattr(response, 'status', 200)), content_type, _read_body(response)
    except HTTPError as exc:
        content_type = (
            (exc.headers.get('Content-Type') if exc.headers is not None else None)
            or 'application/json'
        )
        try:
            body = _read_body(exc)
        except BiliProxyError:
            body = b''
        except OSError:
            body = b''
        return int(exc.code), content_type, body
    except (URLError, TimeoutError, OSError) as exc:
        raise BiliProxyError(str(exc)) from exc
