# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for browser.api_client.

Every HTTP call is replaced by a fake urlopen result, so these tests use no
network and no database.
"""

import json
import socket
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from django.test import SimpleTestCase, override_settings

from .api_client import (
    DEFAULT_EXTENSION_VERSION,
    DEFAULT_ORIGIN,
    DEFAULT_TIMEOUT_SECONDS,
    MAX_SEGMENT_INFO_UUIDS,
    SponsorBlockApiBadRequest,
    SponsorBlockApiClient,
    SponsorBlockApiError,
    SponsorBlockApiNotFound,
    SponsorBlockApiUnavailable,
    get_client,
)


API_BASE = "https://api.example.test/api"
ORIGIN = "chrome-extension://eaoelafamejbnggahofapllmfhlhajdd"
EXT_VERSION = "9.9.9"
TIMEOUT = 3.5

DICT_CALLS = [
    ("search_segments", lambda client: client.search_segments("BV1xx")),
    ("lock_categories", lambda client: client.lock_categories("BV1xx")),
    ("user_info", lambda client: client.user_info("public-user")),
    ("user_stats", lambda client: client.user_stats("public-user")),
    ("contribution_stats", lambda client: client.contribution_stats("public-user")),
    ("get_total_stats", lambda client: client.get_total_stats()),
    ("get_community_stats", lambda client: client.get_community_stats()),
    ("get_overview", lambda client: client.get_overview()),
    ("get_leaderboard", lambda client: client.get_leaderboard()),
    ("get_top_users", lambda client: client.get_top_users(sort_type=1)),
    (
        "get_top_category_users",
        lambda client: client.get_top_category_users(sort_type=1, category="sponsor"),
    ),
    ("get_days_saved_formatted", lambda client: client.get_days_saved_formatted()),
    ("get_status", lambda client: client.get_status()),
    ("get_status_value", lambda client: client.get_status("uptime")),
]
LIST_CALLS = [
    ("skip_segments", lambda client: client.skip_segments("BV1xx")),
    ("segment_infos", lambda client: client.segment_infos(["uuid-1"])),
    ("search_users", lambda client: client.search_users("alice")),
]
ALL_CALLS = DICT_CALLS + LIST_CALLS + [
    ("segment_info", lambda client: client.segment_info("uuid-1")),
]


class FakeResponse:
    """Minimal stand-in for the object returned by urllib's urlopen."""

    def __init__(self, body, status=200):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self._body = body
        self.status = status

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class ApiClientTestCase(SimpleTestCase):
    def setUp(self):
        super().setUp()
        self.api = SponsorBlockApiClient(
            base_url=API_BASE + "/",
            origin=ORIGIN,
            extension_version=EXT_VERSION,
            timeout=TIMEOUT,
        )

    def invoke(self, method_name, *args, body="{}", status=200, **kwargs):
        """Call one client method with urlopen patched and return (result, request, mock)."""
        with patch(
            "browser.api_client.urlopen",
            return_value=FakeResponse(body, status=status),
        ) as mocked:
            result = getattr(self.api, method_name)(*args, **kwargs)
        self.assertEqual(mocked.call_count, 1)
        request = mocked.call_args.args[0]
        return result, request, mocked

    def query(self, request):
        return parse_qs(urlsplit(request.full_url).query, keep_blank_values=True)

    def query_values(self, request):
        return {key: values[0] for key, values in self.query(request).items()}

    def assert_url(self, request, path, expected_query=None):
        parts = urlsplit(request.full_url)
        self.assertEqual(parts.scheme, "https")
        self.assertEqual(parts.netloc, "api.example.test")
        self.assertEqual(parts.path, path)
        if expected_query is None:
            self.assertEqual(parts.query, "")
        else:
            self.assertEqual(self.query_values(request), expected_query)


class SettingsAndConstructionTests(SimpleTestCase):
    @override_settings(
        BSB_API_BASE_URL="https://settings.example.test/api/",
        BSB_API_ORIGIN="chrome-extension://from-settings",
        BSB_API_EXT_VERSION="1.2.3",
        BSB_API_TIMEOUT_SECONDS=7.5,
    )
    def test_constructor_reads_settings(self):
        client = SponsorBlockApiClient()
        self.assertEqual(client.base_url, "https://settings.example.test/api")
        self.assertEqual(client.origin, "chrome-extension://from-settings")
        self.assertEqual(client.extension_version, "1.2.3")
        self.assertEqual(client.timeout, 7.5)

    @override_settings(
        BSB_API_BASE_URL="https://settings.example.test/api",
        BSB_API_ORIGIN="settings-origin",
        BSB_API_EXT_VERSION="settings-version",
        BSB_API_TIMEOUT_SECONDS=99,
    )
    def test_constructor_arguments_override_settings(self):
        client = SponsorBlockApiClient(
            base_url="https://override.example.test/api///",
            origin="override-origin",
            extension_version="override-version",
            timeout=1.25,
        )
        self.assertEqual(client.base_url, "https://override.example.test/api")
        self.assertEqual(client.origin, "override-origin")
        self.assertEqual(client.extension_version, "override-version")
        self.assertEqual(client.timeout, 1.25)

    @override_settings(BSB_API_BASE_URL="")
    def test_no_builtin_default_base_url(self):
        self.assertEqual(SponsorBlockApiClient().base_url, "")

    @override_settings(
        BSB_API_BASE_URL=None,
        BSB_API_ORIGIN=None,
        BSB_API_EXT_VERSION=None,
        BSB_API_TIMEOUT_SECONDS=None,
    )
    def test_defaults_are_used_when_settings_are_none(self):
        client = SponsorBlockApiClient()
        self.assertEqual(client.base_url, "")
        self.assertEqual(client.origin, DEFAULT_ORIGIN)
        self.assertEqual(client.extension_version, DEFAULT_EXTENSION_VERSION)
        self.assertEqual(client.timeout, float(DEFAULT_TIMEOUT_SECONDS))
        self.assertEqual(get_client().base_url, "")

    @override_settings(BSB_API_BASE_URL="")
    def test_request_without_base_url_fails_without_network(self):
        client = SponsorBlockApiClient()
        with patch("browser.api_client.urlopen") as mocked:
            with self.assertRaises(SponsorBlockApiUnavailable) as caught:
                client.get_days_saved_formatted()
        self.assertIn("not configured", str(caught.exception))
        mocked.assert_not_called()

    def test_trailing_slashes_are_normalized_in_the_request(self):
        client = SponsorBlockApiClient(
            base_url="https://normalize.example.test/api///",
            origin="o",
            extension_version="v",
            timeout=1,
        )
        self.assertEqual(client.base_url, "https://normalize.example.test/api")
        with patch(
            "browser.api_client.urlopen", return_value=FakeResponse("{}")
        ) as mocked:
            client.get_days_saved_formatted()
        request = mocked.call_args.args[0]
        self.assertEqual(
            request.full_url,
            "https://normalize.example.test/api/getDaysSavedFormatted",
        )

    @override_settings(
        BSB_API_BASE_URL="https://settings.example.test/api/",
        BSB_API_ORIGIN="settings-origin",
        BSB_API_EXT_VERSION="settings-version",
        BSB_API_TIMEOUT_SECONDS=6,
    )
    def test_get_client_reads_current_settings(self):
        client = get_client()
        self.assertIsInstance(client, SponsorBlockApiClient)
        self.assertEqual(client.base_url, "https://settings.example.test/api")
        self.assertEqual(client.origin, "settings-origin")
        self.assertEqual(client.extension_version, "settings-version")
        self.assertEqual(client.timeout, 6.0)

    def test_get_client_returns_a_new_instance(self):
        with override_settings(
            BSB_API_BASE_URL="https://a.test/api",
            BSB_API_ORIGIN="o",
            BSB_API_EXT_VERSION="v",
            BSB_API_TIMEOUT_SECONDS=1,
        ):
            first = get_client()
            second = get_client()
        self.assertIsInstance(first, SponsorBlockApiClient)
        self.assertIsNot(first, second)

    @override_settings(
        BSB_API_BASE_URL="https://settings.example.test/api",
        BSB_API_ORIGIN="settings-origin",
        BSB_API_EXT_VERSION="settings-version",
        BSB_API_TIMEOUT_SECONDS=6,
    )
    def test_get_client_base_url_override_keeps_other_settings(self):
        client = get_client(base_url="https://override.example.test/custom/api/")
        self.assertIsInstance(client, SponsorBlockApiClient)
        self.assertEqual(
            client.base_url, "https://override.example.test/custom/api"
        )
        self.assertEqual(client.origin, "settings-origin")
        self.assertEqual(client.extension_version, "settings-version")
        self.assertEqual(client.timeout, 6.0)

        with patch(
            "browser.api_client.urlopen",
            return_value=FakeResponse(json.dumps({"totalSubmissions": 12})),
        ) as mocked:
            result = client.get_community_stats()
        self.assertEqual(result, {"totalSubmissions": 12})
        request = mocked.call_args.args[0]
        self.assertEqual(
            request.full_url,
            "https://override.example.test/custom/api/communityStats",
        )
        headers = {key.lower(): value for key, value in request.headers.items()}
        self.assertEqual(headers["origin"], "settings-origin")
        self.assertEqual(headers["x-ext-version"], "settings-version")
        self.assertEqual(headers["accept"], "application/json")

    @patch("browser.api_client.SponsorBlockApiClient")
    def test_get_client_passes_base_url_through_to_constructor(self, client_class):
        get_client("https://override.example.test/api")
        client_class.assert_called_once_with(
            base_url="https://override.example.test/api"
        )

    def test_get_overview_and_leaderboard_requests(self):
        client = SponsorBlockApiClient(base_url="https://api.example.test/api")
        with patch(
            "browser.api_client.urlopen",
            return_value=FakeResponse(json.dumps({"totals": {}})),
        ) as mocked:
            client.get_overview()
        self.assertEqual(
            mocked.call_args.args[0].full_url,
            "https://api.example.test/api/overview",
        )

        with patch(
            "browser.api_client.urlopen",
            return_value=FakeResponse(json.dumps({"rows": []})),
        ) as mocked:
            client.get_leaderboard(sort="skips", page=2, limit=15, category="sponsor")
        self.assertEqual(
            mocked.call_args.args[0].full_url,
            "https://api.example.test/api/leaderboard?sort=skips&page=2&limit=15&category=sponsor",
        )

    @patch("browser.api_client.SponsorBlockApiClient")
    def test_get_client_without_override_passes_none_to_constructor(
        self, client_class
    ):
        for args in ((), (None,)):
            with self.subTest(args=args):
                client_class.reset_mock()
                get_client(*args)
                client_class.assert_called_once_with(base_url=None)


class RequestConstructionTests(ApiClientTestCase):
    def test_get_request_headers_timeout_and_url(self):
        payload = [{"UUID": "u1"}]
        result, request, mocked = self.invoke(
            "skip_segments", "BV1xx411c7mD", body=json.dumps(payload)
        )
        self.assertEqual(result, payload)
        self.assertEqual(request.get_method(), "GET")
        self.assertIsNone(request.data)
        self.assertEqual(
            request.full_url, API_BASE + "/skipSegments?videoID=BV1xx411c7mD"
        )
        headers = {key.lower(): value for key, value in request.headers.items()}
        self.assertEqual(headers["accept"], "application/json")
        self.assertEqual(headers["origin"], ORIGIN)
        self.assertEqual(headers["x-ext-version"], EXT_VERSION)
        self.assertIn("BSBbrowser", headers["user-agent"])
        self.assertEqual(mocked.call_args.kwargs, {"timeout": TIMEOUT})
        self.assertEqual(len(mocked.call_args.args), 1)

    def test_skip_segments_omits_absent_parameters(self):
        result, request, _ = self.invoke("skip_segments", "BV1xx", body="[]")
        self.assertEqual(result, [])
        self.assert_url(request, "/api/skipSegments", {"videoID": "BV1xx"})

    def test_skip_segments_encodes_lists_and_cid(self):
        _, request, _ = self.invoke(
            "skip_segments",
            "BV1xx",
            cid="9001",
            categories=["sponsor", "poi_highlight"],
            required_segments=["uuid-1", "uuid-2"],
            action_types=["skip", "mute"],
            body="[]",
        )
        params = self.query_values(request)
        self.assertEqual(params["videoID"], "BV1xx")
        self.assertEqual(params["cid"], "9001")
        self.assertEqual(params["categories"], '["sponsor","poi_highlight"]')
        self.assertEqual(params["requiredSegments"], '["uuid-1","uuid-2"]')
        self.assertEqual(params["actionTypes"], '["skip","mute"]')
        self.assertEqual(json.loads(params["categories"]), ["sponsor", "poi_highlight"])

    def test_skip_segments_omits_empty_lists(self):
        _, request, _ = self.invoke(
            "skip_segments",
            "BV1xx",
            categories=[],
            required_segments=(),
            action_types=[],
            body="[]",
        )
        self.assert_url(request, "/api/skipSegments", {"videoID": "BV1xx"})

    def test_search_segments_defaults(self):
        payload = {"segmentCount": 0, "page": 0, "segments": []}
        result, request, _ = self.invoke(
            "search_segments", "BV1xx", body=json.dumps(payload)
        )
        self.assertEqual(result, payload)
        self.assert_url(
            request,
            "/api/searchSegments",
            {"videoID": "BV1xx", "page": "0"},
        )

    def test_search_segments_forwards_every_filter(self):
        _, request, _ = self.invoke(
            "search_segments",
            "BV1xx",
            page=3,
            categories=["sponsor", "chapter"],
            action_types=["skip", "mute"],
            min_votes=0,
            max_votes=12,
            min_views=1,
            max_views=900,
            locked=False,
            hidden=True,
            ignored=False,
            body=json.dumps({"segments": []}),
        )
        self.assertEqual(
            self.query_values(request),
            {
                "videoID": "BV1xx",
                "page": "3",
                "categories": '["sponsor","chapter"]',
                "actionTypes": '["skip","mute"]',
                "minVotes": "0",
                "maxVotes": "12",
                "minViews": "1",
                "maxViews": "900",
                "locked": "false",
                "hidden": "true",
                "ignored": "false",
            },
        )

    def test_lock_categories_omits_absent_action_types(self):
        payload = {"categories": ["sponsor"], "reason": "", "actionTypes": ["skip"]}
        result, request, _ = self.invoke(
            "lock_categories", "BV1xx", body=json.dumps(payload)
        )
        self.assertEqual(result, payload)
        self.assert_url(request, "/api/lockCategories", {"videoID": "BV1xx"})

    def test_lock_categories_encodes_action_types(self):
        _, request, _ = self.invoke(
            "lock_categories",
            "BV1xx",
            action_types=["skip", "mute"],
            body='{"categories": []}',
        )
        params = self.query_values(request)
        self.assertEqual(json.loads(params["actionTypes"]), ["skip", "mute"])

    def test_user_info_encodes_values(self):
        payload = {"userID": "public-user", "userName": "name"}
        result, request, _ = self.invoke(
            "user_info",
            "public-user",
            values=["userName", "vip", "lastSegmentID"],
            body=json.dumps(payload),
        )
        self.assertEqual(result, payload)
        self.assertEqual(
            self.query_values(request),
            {
                "publicUserID": "public-user",
                "values": '["userName","vip","lastSegmentID"]',
            },
        )

    def test_user_info_omits_absent_or_empty_values(self):
        for values in (None, []):
            with self.subTest(values=values):
                _, request, _ = self.invoke(
                    "user_info", "public-user", values=values, body="{}"
                )
                self.assert_url(
                    request, "/api/userInfo", {"publicUserID": "public-user"}
                )

    def test_user_stats_sends_false_flags_by_default(self):
        payload = {
            "userID": "public-user",
            "userName": "name",
            "overallStats": {"minutesSaved": 0, "segmentCount": 0},
        }
        result, request, _ = self.invoke(
            "user_stats", "public-user", body=json.dumps(payload)
        )
        self.assertEqual(result, payload)
        self.assert_url(
            request,
            "/api/userStats",
            {
                "publicUserID": "public-user",
                "fetchCategoryStats": "false",
                "fetchActionTypeStats": "false",
            },
        )

    def test_user_stats_sends_true_flags(self):
        _, request, _ = self.invoke(
            "user_stats",
            "public-user",
            fetch_category_stats=True,
            fetch_action_type_stats=True,
            body='{"overallStats": {}}',
        )
        params = self.query_values(request)
        self.assertEqual(params["fetchCategoryStats"], "true")
        self.assertEqual(params["fetchActionTypeStats"], "true")

    def test_contribution_stats_sends_public_user_id(self):
        payload = {"publicUserID": "public-user", "recentSubmissions": []}
        result, request, _ = self.invoke(
            "contribution_stats", "public-user", body=json.dumps(payload)
        )
        self.assertEqual(result, payload)
        self.assert_url(
            request,
            "/api/contributionStats",
            {"publicUserID": "public-user"},
        )

    def test_contribution_stats_sends_optional_year(self):
        _, request, _ = self.invoke(
            "contribution_stats", "public-user", year=2026, body="{}"
        )
        self.assert_url(
            request,
            "/api/contributionStats",
            {"publicUserID": "public-user", "year": "2026"},
        )

    def test_search_users_sends_exact_true_by_default(self):
        payload = [{"userName": "alice", "userID": "a" * 64}]
        result, request, _ = self.invoke(
            "search_users", "alice", body=json.dumps(payload)
        )
        self.assertEqual(result, payload)
        self.assert_url(
            request, "/api/userID", {"username": "alice", "exact": "true"}
        )

    def test_search_users_sends_exact_false(self):
        _, request, _ = self.invoke(
            "search_users", "alice", exact=False, body="[]"
        )
        self.assertEqual(
            self.query_values(request),
            {"username": "alice", "exact": "false"},
        )

    def test_search_users_encodes_special_characters(self):
        _, request, _ = self.invoke("search_users", "a b&c=中文", body="[]")
        self.assertEqual(
            self.query_values(request),
            {"username": "a b&c=中文", "exact": "true"},
        )
        self.assertNotIn(" ", request.full_url)

    def test_total_stats_omits_count_flag_by_default_and_when_false(self):
        payload = {
            "viewCount": 10,
            "totalSubmissions": 2,
            "minutesSaved": 3.5,
        }
        for kwargs in ({}, {"count_contributing_users": False}):
            with self.subTest(kwargs=kwargs):
                result, request, _ = self.invoke(
                    "get_total_stats", body=json.dumps(payload), **kwargs
                )
                self.assertEqual(result, payload)
                self.assert_url(request, "/api/getTotalStats")

    def test_total_stats_sends_count_flag_when_true(self):
        _, request, _ = self.invoke(
            "get_total_stats", count_contributing_users=True, body="{}"
        )
        self.assert_url(request, "/api/getTotalStats", {"countContributingUsers": "true"})

    def test_top_users_sends_sort_type_including_zero(self):
        payload = {
            "userNames": ["alice"],
            "viewCounts": [1],
            "totalSubmissions": [2],
            "minutesSaved": [3.0],
        }
        result, request, _ = self.invoke(
            "get_top_users", sort_type=0, body=json.dumps(payload)
        )
        self.assertEqual(result, payload)
        self.assert_url(request, "/api/getTopUsers", {"sortType": "0"})

    def test_top_category_users_sends_sort_type_and_category(self):
        payload = {"userNames": ["alice"]}
        result, request, _ = self.invoke(
            "get_top_category_users",
            sort_type=2,
            category="sponsor",
            body=json.dumps(payload),
        )
        self.assertEqual(result, payload)
        self.assert_url(
            request,
            "/api/getTopCategoryUsers",
            {"sortType": "2", "category": "sponsor"},
        )

    def test_days_saved_formatted_has_no_query(self):
        payload = {"daysSaved": "12.34"}
        result, request, _ = self.invoke(
            "get_days_saved_formatted", body=json.dumps(payload)
        )
        self.assertEqual(result, payload)
        self.assert_url(request, "/api/getDaysSavedFormatted")

    def test_days_saved_formatted_rejects_list_response(self):
        with patch(
            "browser.api_client.urlopen", return_value=FakeResponse("[]")
        ):
            with self.assertRaises(SponsorBlockApiUnavailable) as ctx:
                self.api.get_days_saved_formatted()
        self.assertIn("expected a JSON object", str(ctx.exception))

    def test_status_without_value_uses_base_path(self):
        payload = {"uptime": 5, "hostname": "host"}
        result, request, _ = self.invoke("get_status", body=json.dumps(payload))
        self.assertEqual(result, payload)
        self.assert_url(request, "/api/status")

    def test_status_value_is_url_encoded(self):
        _, request, _ = self.invoke(
            "get_status", value="up time/x?y", body='{"uptime": 1}'
        )
        self.assert_url(request, "/api/status/up%20time%2Fx%3Fy")

    def test_status_simple_value(self):
        _, request, _ = self.invoke(
            "get_status", value="uptime", body='{"uptime": 1}'
        )
        self.assert_url(request, "/api/status/uptime")

    def test_status_empty_value_requests_all_values(self):
        _, request, _ = self.invoke("get_status", value="", body="{}")
        self.assert_url(request, "/api/status")

    def test_json_lists_use_compact_separators_and_keep_unicode(self):
        _, request, _ = self.invoke(
            "user_info", "public-user", values=["userName", "中文"], body="{}"
        )
        raw_query = urlsplit(request.full_url).query
        self.assertEqual(
            self.query_values(request)["values"], '["userName","中文"]'
        )
        self.assertNotIn("+", raw_query)
        self.assertNotIn("%5C", raw_query)
        self.assertIn("%E4%B8%AD", raw_query)


class CommunityStatsTests(ApiClientTestCase):
    def test_requests_endpoint_with_get_headers_and_timeout(self):
        payload = {"totalSubmissions": 12, "totalUsers": 3}
        result, request, mocked = self.invoke(
            "get_community_stats", body=json.dumps(payload)
        )
        self.assertEqual(result, payload)
        self.assertEqual(request.get_method(), "GET")
        self.assertIsNone(request.data)
        self.assertEqual(request.full_url, API_BASE + "/communityStats")
        self.assertEqual(urlsplit(request.full_url).query, "")
        headers = {key.lower(): value for key, value in request.headers.items()}
        self.assertEqual(headers["accept"], "application/json")
        self.assertEqual(headers["origin"], ORIGIN)
        self.assertEqual(headers["x-ext-version"], EXT_VERSION)
        self.assertIn("BSBbrowser", headers["user-agent"])
        self.assertEqual(mocked.call_args.kwargs, {"timeout": TIMEOUT})

    def test_non_object_response_raises_unavailable(self):
        with patch(
            "browser.api_client.urlopen", return_value=FakeResponse("[]")
        ):
            with self.assertRaises(SponsorBlockApiUnavailable) as ctx:
                self.api.get_community_stats()
        self.assertIn("expected a JSON object", str(ctx.exception))

    def test_invalid_json_raises_unavailable(self):
        for body in (b"", b"<html>gateway</html>"):
            with self.subTest(body=body):
                with patch(
                    "browser.api_client.urlopen",
                    return_value=FakeResponse(body),
                ):
                    with self.assertRaises(SponsorBlockApiUnavailable) as ctx:
                        self.api.get_community_stats()
                self.assertIn("invalid JSON", str(ctx.exception))

    def test_http_errors_map_to_api_exceptions(self):
        cases = [
            (404, SponsorBlockApiNotFound),
            (400, SponsorBlockApiBadRequest),
            (429, SponsorBlockApiUnavailable),
            (500, SponsorBlockApiUnavailable),
            (503, SponsorBlockApiUnavailable),
        ]
        for status_code, expected_class in cases:
            with self.subTest(status_code=status_code):
                error = HTTPError(
                    f"{API_BASE}/communityStats", status_code, "error", {}, None
                )
                with patch("browser.api_client.urlopen", side_effect=error):
                    with self.assertRaises(expected_class) as ctx:
                        self.api.get_community_stats()
                self.assertEqual(ctx.exception.status_code, status_code)

    def test_network_error_maps_to_unavailable(self):
        with patch(
            "browser.api_client.urlopen",
            side_effect=URLError("connection refused"),
        ):
            with self.assertRaises(SponsorBlockApiUnavailable) as ctx:
                self.api.get_community_stats()
        self.assertIsNone(ctx.exception.status_code)


class SegmentInfoTests(ApiClientTestCase):
    def test_returns_first_segment_from_list(self):
        payload = [{"UUID": "u1", "votes": 2}, {"UUID": "u2", "votes": 9}]
        result, request, _ = self.invoke(
            "segment_info", "u1", body=json.dumps(payload)
        )
        self.assertEqual(result, payload[0])
        self.assert_url(request, "/api/segmentInfo", {"UUID": "u1"})

    def test_empty_list_raises_not_found(self):
        with patch(
            "browser.api_client.urlopen", return_value=FakeResponse("[]")
        ) as mocked:
            with self.assertRaises(SponsorBlockApiNotFound) as ctx:
                self.api.segment_info("missing-uuid")
        self.assertEqual(mocked.call_count, 1)
        self.assertIsNone(ctx.exception.status_code)
        self.assertIn("missing-uuid", str(ctx.exception))

    def test_non_list_response_raises_unavailable(self):
        with patch(
            "browser.api_client.urlopen",
            return_value=FakeResponse('{"UUID": "u1"}'),
        ):
            with self.assertRaises(SponsorBlockApiUnavailable) as ctx:
                self.api.segment_info("u1")
        self.assertIn("expected a JSON array", str(ctx.exception))

    def test_non_object_first_item_raises_unavailable(self):
        with patch(
            "browser.api_client.urlopen", return_value=FakeResponse('["u1"]')
        ):
            with self.assertRaises(SponsorBlockApiUnavailable) as ctx:
                self.api.segment_info("u1")
        self.assertIn("JSON object", str(ctx.exception))


class SegmentInfosTests(ApiClientTestCase):
    def test_encodes_uuids_as_json_array(self):
        uuids = [f"uuid-{index}" for index in range(MAX_SEGMENT_INFO_UUIDS)]
        payload = [{"UUID": uuids[0]}]
        result, request, _ = self.invoke(
            "segment_infos", uuids, body=json.dumps(payload)
        )
        self.assertEqual(result, payload)
        params = self.query_values(request)
        self.assertEqual(
            params, {"UUIDs": json.dumps(uuids, separators=(",", ":"))}
        )
        self.assertEqual(json.loads(params["UUIDs"]), uuids)
        self.assertEqual(urlsplit(request.full_url).path, "/api/segmentInfo")

    def test_more_than_ten_uuids_rejected_without_http(self):
        with patch("browser.api_client.urlopen") as mocked:
            with self.assertRaises(ValueError):
                self.api.segment_infos(
                    [f"uuid-{index}" for index in range(MAX_SEGMENT_INFO_UUIDS + 1)]
                )
        mocked.assert_not_called()

    def test_empty_input_returns_empty_list_without_http(self):
        with patch("browser.api_client.urlopen") as mocked:
            self.assertEqual(self.api.segment_infos([]), [])
        mocked.assert_not_called()

    def test_single_string_is_rejected(self):
        with patch("browser.api_client.urlopen") as mocked:
            with self.assertRaises(TypeError):
                self.api.segment_infos("uuid-1")
        mocked.assert_not_called()

    def test_non_list_response_raises_unavailable(self):
        with patch(
            "browser.api_client.urlopen", return_value=FakeResponse("{}")
        ):
            with self.assertRaises(SponsorBlockApiUnavailable):
                self.api.segment_infos(["uuid-1"])


class HttpErrorMappingTests(ApiClientTestCase):
    def assert_http_error(self, status_code, expected_class):
        error = HTTPError(
            f"{API_BASE}/skipSegments", status_code, "API error", {}, None
        )
        with patch("browser.api_client.urlopen", side_effect=error) as mocked:
            with self.assertRaises(expected_class) as ctx:
                self.api.skip_segments("BV1xx")
        self.assertEqual(mocked.call_count, 1)
        self.assertIsInstance(ctx.exception, SponsorBlockApiError)
        self.assertEqual(ctx.exception.status_code, status_code)
        self.assertIn("HTTP", str(ctx.exception))
        self.assertIn(str(status_code), str(ctx.exception))

    def test_404_maps_to_not_found(self):
        self.assert_http_error(404, SponsorBlockApiNotFound)

    def test_400_maps_to_bad_request(self):
        self.assert_http_error(400, SponsorBlockApiBadRequest)

    def test_other_statuses_map_to_unavailable(self):
        for status_code in (401, 403, 409, 418, 429, 500, 502, 503):
            with self.subTest(status_code=status_code):
                self.assert_http_error(status_code, SponsorBlockApiUnavailable)

    def test_every_public_method_maps_404_to_not_found(self):
        for name, call in ALL_CALLS:
            with self.subTest(method=name):
                error = HTTPError(
                    f"{API_BASE}/endpoint", 404, "Not Found", {}, None
                )
                with patch("browser.api_client.urlopen", side_effect=error):
                    with self.assertRaises(SponsorBlockApiNotFound) as ctx:
                        call(self.api)
                self.assertEqual(ctx.exception.status_code, 404)

    def test_every_public_method_maps_400_to_bad_request(self):
        for name, call in ALL_CALLS:
            with self.subTest(method=name):
                error = HTTPError(
                    f"{API_BASE}/endpoint", 400, "Bad Request", {}, None
                )
                with patch("browser.api_client.urlopen", side_effect=error):
                    with self.assertRaises(SponsorBlockApiBadRequest) as ctx:
                        call(self.api)
                self.assertEqual(ctx.exception.status_code, 400)

    def test_every_public_method_maps_500_to_unavailable(self):
        for name, call in ALL_CALLS:
            with self.subTest(method=name):
                error = HTTPError(
                    f"{API_BASE}/endpoint", 500, "Server Error", {}, None
                )
                with patch("browser.api_client.urlopen", side_effect=error):
                    with self.assertRaises(SponsorBlockApiUnavailable) as ctx:
                        call(self.api)
                self.assertEqual(ctx.exception.status_code, 500)

    def test_non_success_response_status_is_mapped(self):
        cases = [
            (400, SponsorBlockApiBadRequest),
            (404, SponsorBlockApiNotFound),
            (503, SponsorBlockApiUnavailable),
        ]
        for status_code, expected_class in cases:
            with self.subTest(status_code=status_code):
                with patch(
                    "browser.api_client.urlopen",
                    return_value=FakeResponse("{}", status=status_code),
                ):
                    with self.assertRaises(expected_class) as ctx:
                        self.api.get_days_saved_formatted()
                self.assertEqual(ctx.exception.status_code, status_code)


class NetworkErrorMappingTests(ApiClientTestCase):
    def test_urlerror_maps_to_unavailable(self):
        with patch(
            "browser.api_client.urlopen",
            side_effect=URLError("connection refused"),
        ):
            with self.assertRaises(SponsorBlockApiUnavailable) as ctx:
                self.api.skip_segments("BV1xx")
        self.assertIsNone(ctx.exception.status_code)
        self.assertIn("connection refused", str(ctx.exception))

    def test_timeout_errors_map_to_unavailable(self):
        errors = [
            TimeoutError("timed out"),
            socket.timeout("timed out"),
            URLError(TimeoutError("timed out")),
        ]
        for error in errors:
            with self.subTest(error=repr(error)):
                with patch("browser.api_client.urlopen", side_effect=error):
                    with self.assertRaises(SponsorBlockApiUnavailable) as ctx:
                        self.api.skip_segments("BV1xx")
                self.assertIsNone(ctx.exception.status_code)

    def test_os_and_value_errors_from_urlopen_map_to_unavailable(self):
        errors = [
            ConnectionResetError("connection reset"),
            OSError("network is unreachable"),
            ValueError("unknown url type"),
        ]
        for error in errors:
            with self.subTest(error=repr(error)):
                with patch("browser.api_client.urlopen", side_effect=error):
                    with self.assertRaises(SponsorBlockApiUnavailable):
                        self.api.get_total_stats()

    def test_read_errors_map_to_unavailable(self):
        class BrokenResponse:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def read(self):
                raise ConnectionResetError("connection reset while reading")

        with patch(
            "browser.api_client.urlopen", return_value=BrokenResponse()
        ):
            with self.assertRaises(SponsorBlockApiUnavailable) as ctx:
                self.api.get_days_saved_formatted()
        self.assertIsNone(ctx.exception.status_code)
        self.assertIn("connection reset", str(ctx.exception))


class ResponseValidationTests(ApiClientTestCase):
    def test_invalid_json_maps_to_unavailable(self):
        bodies = [
            b"",
            b"not json",
            b"<html><body>Gateway error</body></html>",
            b'{"unterminated": ',
            b"\xff\xff\xff",
        ]
        for body in bodies:
            with self.subTest(body=body):
                with patch(
                    "browser.api_client.urlopen",
                    return_value=FakeResponse(body),
                ):
                    with self.assertRaises(SponsorBlockApiUnavailable) as ctx:
                        self.api.skip_segments("BV1xx")
                self.assertIsNone(ctx.exception.status_code)
                self.assertIn("invalid JSON", str(ctx.exception))

    def test_dict_endpoints_require_json_object(self):
        for name, call in DICT_CALLS:
            with self.subTest(method=name):
                with patch(
                    "browser.api_client.urlopen",
                    return_value=FakeResponse("[]"),
                ):
                    with self.assertRaises(SponsorBlockApiUnavailable) as ctx:
                        call(self.api)
                self.assertIn("expected a JSON object", str(ctx.exception))

    def test_list_endpoints_require_json_array(self):
        for name, call in LIST_CALLS:
            with self.subTest(method=name):
                with patch(
                    "browser.api_client.urlopen",
                    return_value=FakeResponse("{}"),
                ):
                    with self.assertRaises(SponsorBlockApiUnavailable) as ctx:
                        call(self.api)
                self.assertIn("expected a JSON array", str(ctx.exception))

    def test_scalar_json_is_rejected_by_both_endpoint_kinds(self):
        for body in ("12", "null", '"text"', "true"):
            with self.subTest(body=body):
                with patch(
                    "browser.api_client.urlopen",
                    return_value=FakeResponse(body),
                ):
                    with self.assertRaises(SponsorBlockApiUnavailable):
                        self.api.get_days_saved_formatted()
                with patch(
                    "browser.api_client.urlopen",
                    return_value=FakeResponse(body),
                ):
                    with self.assertRaises(SponsorBlockApiUnavailable):
                        self.api.skip_segments("BV1xx")

    def test_returned_payload_is_not_modified(self):
        payload = {
            "segmentCount": 2,
            "page": 1,
            "segments": [
                {"UUID": "u1", "votes": -1, "locked": 0, "hidden": 2},
                {"UUID": "u2", "votes": 5, "locked": 1, "hidden": 0},
            ],
        }
        result, _, _ = self.invoke(
            "search_segments", "BV1xx", body=json.dumps(payload)
        )
        self.assertEqual(result, payload)
        self.assertEqual(result["segments"][0]["votes"], -1)


class ExceptionContractTests(SimpleTestCase):
    def test_exception_hierarchy(self):
        self.assertTrue(issubclass(SponsorBlockApiNotFound, SponsorBlockApiError))
        self.assertTrue(issubclass(SponsorBlockApiBadRequest, SponsorBlockApiError))
        self.assertTrue(issubclass(SponsorBlockApiUnavailable, SponsorBlockApiError))
        self.assertTrue(issubclass(SponsorBlockApiError, Exception))

    def test_status_code_is_optional(self):
        self.assertIsNone(SponsorBlockApiError("boom").status_code)
        self.assertEqual(
            SponsorBlockApiError("boom", status_code=503).status_code, 503
        )
        self.assertIsNone(SponsorBlockApiNotFound("missing").status_code)
        self.assertIsNone(SponsorBlockApiUnavailable("down").status_code)

    def test_message_is_preserved(self):
        error = SponsorBlockApiUnavailable("service unavailable", status_code=503)
        self.assertEqual(str(error), "service unavailable")
        self.assertEqual(error.status_code, 503)
