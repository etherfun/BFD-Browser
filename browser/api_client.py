# SPDX-License-Identifier: AGPL-3.0-or-later
"""Client for the SponsorBlock-compatible HTTP API.

BSBbrowser is a read-only API consumer: every request here is a GET and no
local database is used. Only the standard library's urllib is used for HTTP;
callers see SponsorBlockApiError subclasses instead of raw urllib or JSON
exceptions.
"""

from __future__ import annotations

import json
from http.client import HTTPException
from typing import Any, Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from django.conf import settings

__all__ = [
    "MAX_SEGMENT_INFO_UUIDS",
    "SponsorBlockApiBadRequest",
    "SponsorBlockApiClient",
    "SponsorBlockApiError",
    "SponsorBlockApiNotFound",
    "SponsorBlockApiUnavailable",
    "get_client",
]

DEFAULT_ORIGIN = "BSBbrowser"
DEFAULT_EXTENSION_VERSION = "0.1.0"
DEFAULT_TIMEOUT_SECONDS = 10.0
USER_AGENT = "BSBbrowser/0.1.0"
MAX_SEGMENT_INFO_UUIDS = 10


class SponsorBlockApiError(Exception):
    """Base class for every error raised by the API client."""

    def __init__(self, message: str = "", status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class SponsorBlockApiNotFound(SponsorBlockApiError):
    """The API has no data for the request (HTTP 404 or an empty result)."""


class SponsorBlockApiBadRequest(SponsorBlockApiError):
    """The API rejected the request parameters (HTTP 400)."""


class SponsorBlockApiUnavailable(SponsorBlockApiError):
    """The API could not be reached or returned an unusable response."""


def _encode_params(params: dict[str, Any]) -> list[tuple[str, str]]:
    """Turn method parameters into urlencode pairs following the API rules."""
    encoded: list[tuple[str, str]] = []
    for key, value in params.items():
        if value is None:
            continue
        if isinstance(value, (list, tuple)):
            if not value:
                continue
            encoded.append(
                (key, json.dumps(list(value), separators=(",", ":"), ensure_ascii=False))
            )
        elif isinstance(value, bool):
            encoded.append((key, "true" if value else "false"))
        else:
            encoded.append((key, str(value)))
    return encoded


class SponsorBlockApiClient:
    """GET-only client for the SponsorBlock-compatible API.

    Configuration comes from the BSB_API_* Django settings and can be
    overridden per instance through the constructor.
    """

    def __init__(
        self,
        base_url: str | None = None,
        origin: str | None = None,
        extension_version: str | None = None,
        timeout: float | None = None,
    ) -> None:
        configured_base_url = (
            base_url
            if base_url is not None
            else getattr(settings, "BSB_API_BASE_URL", "")
        )
        configured_origin = (
            origin
            if origin is not None
            else getattr(settings, "BSB_API_ORIGIN", DEFAULT_ORIGIN)
        )
        configured_version = (
            extension_version
            if extension_version is not None
            else getattr(settings, "BSB_API_EXT_VERSION", DEFAULT_EXTENSION_VERSION)
        )
        configured_timeout = (
            timeout
            if timeout is not None
            else getattr(settings, "BSB_API_TIMEOUT_SECONDS", DEFAULT_TIMEOUT_SECONDS)
        )

        # No built-in default API: the base is empty until the site or the
        # visitor configures one. Requests made without a base fail fast below.
        self.base_url = str(configured_base_url or "").strip().rstrip("/")
        self.origin = str(
            configured_origin if configured_origin is not None else DEFAULT_ORIGIN
        )
        self.extension_version = str(
            configured_version
            if configured_version is not None
            else DEFAULT_EXTENSION_VERSION
        )
        self.timeout = float(
            configured_timeout
            if configured_timeout is not None
            else DEFAULT_TIMEOUT_SECONDS
        )

    # -- public API -----------------------------------------------------

    def skip_segments(
        self,
        video_id: str,
        *,
        cid: str | None = None,
        categories: Iterable[str] | None = None,
        required_segments: Iterable[str] | None = None,
        action_types: Iterable[str] | None = None,
    ) -> list:
        """Return the segments to skip for a video (``GET skipSegments``)."""
        return self._request(
            "skipSegments",
            {
                "videoID": video_id,
                "cid": cid,
                "categories": categories,
                "requiredSegments": required_segments,
                "actionTypes": action_types,
            },
            expect=list,
        )

    def search_segments(
        self,
        video_id: str,
        *,
        page: int = 0,
        categories: Iterable[str] | None = None,
        action_types: Iterable[str] | None = None,
        min_votes: int | None = None,
        max_votes: int | None = None,
        min_views: int | None = None,
        max_views: int | None = None,
        locked: bool | None = None,
        hidden: bool | None = None,
        ignored: bool | None = None,
    ) -> dict:
        """Search a video's segments with server-side pagination (``GET searchSegments``).

        ``page`` is zero-based on SponsorBlock-compatible servers: 0 is the first page.
        """
        return self._request(
            "searchSegments",
            {
                "videoID": video_id,
                "page": page,
                "categories": categories,
                "actionTypes": action_types,
                "minVotes": min_votes,
                "maxVotes": max_votes,
                "minViews": min_views,
                "maxViews": max_views,
                "locked": locked,
                "hidden": hidden,
                "ignored": ignored,
            },
            expect=dict,
        )

    def segment_info(self, uuid: str) -> dict:
        """Return one segment's details (``GET segmentInfo?UUID=...``).

        The API responds with a list. The first item is returned; an empty
        list raises SponsorBlockApiNotFound.
        """
        data = self._request("segmentInfo", {"UUID": uuid}, expect=list)
        if not data:
            raise SponsorBlockApiNotFound(
                f"SponsorBlock API returned no segmentInfo for UUID {uuid!r}"
            )
        segment = data[0]
        if not isinstance(segment, dict):
            raise SponsorBlockApiUnavailable(
                "SponsorBlock API returned an unexpected response for segmentInfo: "
                f"expected a JSON object as the first item, got {type(segment).__name__}"
            )
        return segment

    def segment_infos(self, uuids: Iterable[str]) -> list:
        """Return details for several segments (``GET segmentInfo?UUIDs=[...]``).

        The API accepts at most 10 UUIDs per request, so callers must pass no
        more than MAX_SEGMENT_INFO_UUIDS. An empty input returns [] without
        sending a request.
        """
        if isinstance(uuids, (str, bytes)):
            raise TypeError("uuids must be an iterable of UUID strings")
        values = [str(uuid) for uuid in uuids]
        if not values:
            return []
        if len(values) > MAX_SEGMENT_INFO_UUIDS:
            raise ValueError(
                f"segmentInfo accepts at most {MAX_SEGMENT_INFO_UUIDS} UUIDs per request"
            )
        return self._request("segmentInfo", {"UUIDs": values}, expect=list)

    def lock_categories(
        self,
        video_id: str,
        *,
        action_types: Iterable[str] | None = None,
    ) -> dict:
        """Return the locked categories for a video (``GET lockCategories``)."""
        return self._request(
            "lockCategories",
            {"videoID": video_id, "actionTypes": action_types},
            expect=dict,
        )

    def user_info(
        self,
        public_user_id: str,
        *,
        values: Iterable[str] | None = None,
    ) -> dict:
        """Return a user's public information (``GET userInfo``)."""
        return self._request(
            "userInfo",
            {"publicUserID": public_user_id, "values": values},
            expect=dict,
        )

    def user_stats(
        self,
        public_user_id: str,
        *,
        fetch_category_stats: bool = False,
        fetch_action_type_stats: bool = False,
    ) -> dict:
        """Return a user's statistics (``GET userStats``)."""
        return self._request(
            "userStats",
            {
                "publicUserID": public_user_id,
                "fetchCategoryStats": bool(fetch_category_stats),
                "fetchActionTypeStats": bool(fetch_action_type_stats),
            },
            expect=dict,
        )

    def contribution_stats(
        self, public_user_id: str, *, year: int | None = None
    ) -> dict:
        """Return a user's contribution summary (``GET contributionStats``).

        Without ``year`` the server returns the current year's dashboard,
        including ``recentSubmissions`` (at most 10 entries).
        """
        params: dict[str, Any] = {"publicUserID": public_user_id}
        if year is not None:
            params["year"] = year
        return self._request("contributionStats", params, expect=dict)

    def search_users(self, username: str, *, exact: bool = True) -> list:
        """Search public user IDs by username (``GET userID``)."""
        return self._request(
            "userID",
            {"username": username, "exact": bool(exact)},
            expect=list,
        )

    def get_total_stats(self, *, count_contributing_users: bool = False) -> dict:
        """Return site-wide totals (``GET getTotalStats``).

        ``countContributingUsers`` defaults to false on the server, so the
        parameter is only sent when it is true.
        """
        params: dict[str, Any] = {}
        if count_contributing_users:
            params["countContributingUsers"] = True
        return self._request("getTotalStats", params, expect=dict)

    def get_community_stats(self) -> dict:
        """Return community statistics (``GET communityStats``)."""
        return self._request("communityStats", {}, expect=dict)

    def get_overview(self) -> dict:
        """Return site-wide overview, history, and category totals (``GET overview``)."""
        return self._request("overview", {}, expect=dict)

    def get_leaderboard(
        self,
        *,
        sort: str = "submissions",
        page: int = 1,
        limit: int = 10,
        category: str | None = None,
    ) -> dict:
        """Return the contribution leaderboard (``GET leaderboard``)."""
        return self._request(
            "leaderboard",
            {
                "sort": sort,
                "page": page,
                "limit": limit,
                "category": category,
            },
            expect=dict,
        )

    def get_top_users(self, *, sort_type: int) -> dict:
        """Return the global leaderboard (``GET getTopUsers``)."""
        return self._request("getTopUsers", {"sortType": sort_type}, expect=dict)

    def get_top_category_users(self, *, sort_type: int, category: str) -> dict:
        """Return a category leaderboard (``GET getTopCategoryUsers``)."""
        return self._request(
            "getTopCategoryUsers",
            {"sortType": sort_type, "category": category},
            expect=dict,
        )

    def get_days_saved_formatted(self) -> dict:
        """Return the total time saved as a formatted value (``GET getDaysSavedFormatted``)."""
        return self._request("getDaysSavedFormatted", {}, expect=dict)

    def get_status(self, value: str | None = None) -> dict:
        """Return server status (``GET status`` or ``GET status/<value>``)."""
        if value is None or value == "":
            endpoint = "status"
        else:
            endpoint = f"status/{quote(str(value), safe='')}"
        return self._request(endpoint, {}, expect=dict)

    # -- internals ------------------------------------------------------

    def _headers(self) -> dict[str, str]:
        return {
            "Accept": "application/json",
            "Origin": self.origin,
            "x-ext-version": self.extension_version,
            "User-Agent": USER_AGENT,
        }

    def _build_url(self, endpoint: str, params: dict[str, Any] | None) -> str:
        url = f"{self.base_url}/{endpoint.lstrip('/')}"
        query = urlencode(_encode_params(params or {}))
        return f"{url}?{query}" if query else url

    @staticmethod
    def _response_status(response: Any) -> int | None:
        status = getattr(response, "status", None)
        if isinstance(status, int):
            return status
        getcode = getattr(response, "getcode", None)
        if callable(getcode):
            code = getcode()
            if isinstance(code, int):
                return code
        return None

    @staticmethod
    def _error_for_status(status_code: int, endpoint: str) -> SponsorBlockApiError:
        message = f"SponsorBlock API request to {endpoint} failed with HTTP {status_code}"
        if status_code == 404:
            return SponsorBlockApiNotFound(message, status_code=status_code)
        if status_code == 400:
            return SponsorBlockApiBadRequest(message, status_code=status_code)
        return SponsorBlockApiUnavailable(message, status_code=status_code)

    def _request(
        self,
        endpoint: str,
        params: dict[str, Any] | None,
        *,
        expect: type,
    ) -> Any:
        if not self.base_url:
            raise SponsorBlockApiUnavailable("API base URL is not configured")
        url = self._build_url(endpoint, params)
        request = Request(url, headers=self._headers(), method="GET")
        try:
            with urlopen(request, timeout=self.timeout) as response:
                status = self._response_status(response)
                raw_body = response.read()
        except HTTPError as exc:
            raise self._error_for_status(exc.code, endpoint) from exc
        except (URLError, TimeoutError, OSError, HTTPException, ValueError) as exc:
            raise SponsorBlockApiUnavailable(
                f"SponsorBlock API request to {endpoint} failed: {exc}"
            ) from exc

        if status is not None and not 200 <= status < 300:
            raise self._error_for_status(status, endpoint)

        try:
            data = json.loads(raw_body)
        except (ValueError, TypeError) as exc:
            raise SponsorBlockApiUnavailable(
                f"SponsorBlock API returned invalid JSON for {endpoint}"
            ) from exc

        if expect is dict and not isinstance(data, dict):
            raise SponsorBlockApiUnavailable(
                f"SponsorBlock API returned an unexpected response for {endpoint}: "
                f"expected a JSON object, got {type(data).__name__}"
            )
        if expect is list and not isinstance(data, list):
            raise SponsorBlockApiUnavailable(
                f"SponsorBlock API returned an unexpected response for {endpoint}: "
                f"expected a JSON array, got {type(data).__name__}"
            )
        return data


def get_client(base_url: str | None = None) -> SponsorBlockApiClient:
    """Return a client configured from current Django settings.

    ``base_url`` optionally overrides the configured API base (for example a
    per-browser server choice); ``None`` keeps the site default, which may be
    empty when the site has no default API.
    """
    return SponsorBlockApiClient(base_url=base_url)
