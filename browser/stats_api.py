# SPDX-License-Identifier: AGPL-3.0-or-later
"""Compatibility statistics APIs backed by the remote SponsorBlock-compatible API.

These endpoints preserve the legacy URL surface (``/api/getTotalStats`` and the
``/stats/api/*`` aliases) while fetching data on demand through
``browser.api_client``. Successful responses are cached briefly; no database or
analytics store is involved.
"""

import re
from typing import Any, Callable

from django.conf import settings
from django.core.cache import cache
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.views.decorators.http import require_GET

from .api_client import (
    SponsorBlockApiBadRequest,
    SponsorBlockApiClient,
    SponsorBlockApiError,
    SponsorBlockApiNotFound,
    SponsorBlockApiUnavailable,
)
from .api_config import get_effective_api_base
from .categories import CATEGORY_LABELS


# Legacy sortType values, passed through to the API unchanged.
VALID_SORT_TYPES = frozenset(range(5))
CACHE_KEY_PREFIX = "stats-api:v3"


def _client(base_url: str | None = None) -> SponsorBlockApiClient:
    """Build the API client on demand so tests can patch this helper."""
    return SponsorBlockApiClient(base_url=base_url)


def _cache_ttl() -> int:
    return settings.BSB_STATS_CACHE_SECONDS


def _normalise_cache_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _cache_key(endpoint: str, base_url: str, **params: Any) -> str:
    parts = [f"{name}={_normalise_cache_value(value)}" for name, value in sorted(params.items())]
    return ":".join((CACHE_KEY_PREFIX, endpoint, base_url, *parts))


def _json_response(data: dict[str, Any], status: int = 200) -> JsonResponse:
    return JsonResponse(data, status=status, json_dumps_params={"ensure_ascii": False})


def _bad_request() -> HttpResponse:
    return HttpResponse("Bad Request", status=400, content_type="text/plain")


def _parse_javascript_integer(value: str | None) -> int | None:
    """Match the useful part of JavaScript's parseInt behaviour."""
    if value is None:
        return None
    match = re.match(r"^[\s]*([+-]?\d+)", value)
    if not match:
        return None
    return int(match.group(1))


def _proxy(
    request: HttpRequest,
    endpoint: str,
    params: dict[str, Any],
    fetch: Callable[[SponsorBlockApiClient], dict],
) -> JsonResponse:
    base_url = get_effective_api_base(request)
    if not base_url:
        return _json_response({"error": "API Not Configured"}, status=503)
    key = _cache_key(endpoint, base_url, **params)
    cached = cache.get(key)
    if cached is not None:
        return _json_response(cached)

    try:
        data = fetch(_client(base_url))
    except SponsorBlockApiNotFound:
        return _json_response({"error": "Not Found"}, status=404)
    except SponsorBlockApiBadRequest as error:
        return _json_response({"error": str(error) or "Bad Request"}, status=400)
    except SponsorBlockApiUnavailable as error:
        return _json_response({"error": str(error) or "Service Unavailable"}, status=503)
    except SponsorBlockApiError as error:
        # Defensive fallback: a remote failure must never surface as a 500.
        return _json_response({"error": str(error) or "Service Unavailable"}, status=503)

    cache.set(key, data, timeout=_cache_ttl())
    return _json_response(data)


@require_GET
def get_total_stats(request: HttpRequest) -> JsonResponse:
    count_contributing_users = request.GET.get("countContributingUsers") == "true"
    return _proxy(
        request,
        "total",
        {"countContributingUsers": count_contributing_users},
        lambda client: client.get_total_stats(count_contributing_users=count_contributing_users),
    )


@require_GET
def get_top_users(request: HttpRequest) -> JsonResponse:
    sort_type = _parse_javascript_integer(request.GET.get("sortType"))
    if sort_type not in VALID_SORT_TYPES:
        return _bad_request()
    return _proxy(
        request,
        "top-users",
        {"sortType": sort_type},
        lambda client: client.get_top_users(sort_type=sort_type),
    )


@require_GET
def get_top_category_users(request: HttpRequest) -> JsonResponse:
    sort_type = _parse_javascript_integer(request.GET.get("sortType"))
    category = request.GET.get("category")
    if sort_type not in VALID_SORT_TYPES or category not in CATEGORY_LABELS:
        return _bad_request()
    return _proxy(
        request,
        "top-category-users",
        {"sortType": sort_type, "category": category},
        lambda client: client.get_top_category_users(sort_type=sort_type, category=category),
    )


@require_GET
def get_days_saved_formatted(request: HttpRequest) -> JsonResponse:
    return _proxy(
        request,
        "days-saved",
        {},
        lambda client: client.get_days_saved_formatted(),
    )
