# SPDX-License-Identifier: AGPL-3.0-or-later
import inspect
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from . import stats_api
from .api_client import (
    SponsorBlockApiBadRequest,
    SponsorBlockApiError,
    SponsorBlockApiNotFound,
    SponsorBlockApiUnavailable,
)
from .api_config import API_COOKIE_NAME


TEST_CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
DEFAULT_API_BASE = "https://api.example/api"
CUSTOM_API_BASE = "https://custom.example/api"

TOTAL_STATS = {
    "totalSubmissions": 390_000,
    "viewCount": 20_000_000,
    "minutesSaved": 21_000_000.5,
}
TOTAL_STATS_WITH_USERS = {"userCount": 45_000, **TOTAL_STATS}
TOP_USERS = {
    "userNames": ["user-a", "user-b"],
    "viewCounts": [10, 20],
    "totalSubmissions": [2, 3],
    "minutesSaved": [1.5, 2.5],
}
TOP_CATEGORY_USERS = {
    "userNames": ["sponsor-user"],
    "viewCounts": [5],
    "totalSubmissions": [1],
    "minutesSaved": [2.0],
}
DAYS_SAVED = {"daysSaved": "1.13"}

ENDPOINTS = (
    ("/api/getTotalStats", "get_total_stats"),
    ("/api/getTopUsers?sortType=2", "get_top_users"),
    ("/api/getTopCategoryUsers?sortType=2&category=sponsor", "get_top_category_users"),
    ("/api/getDaysSavedFormatted", "get_days_saved_formatted"),
)


@override_settings(
    CACHES=TEST_CACHES,
    # Disable the cache middleware so cache assertions exercise the proxy's own cache.
    MIDDLEWARE=[],
    BSB_STATS_CACHE_SECONDS=300,
    BSB_API_BASE_URL=DEFAULT_API_BASE,
)
class StatsProxyApiTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    @staticmethod
    def _mock_client(client_factory, method, *, result=None, error=None):
        client = client_factory.return_value
        remote = getattr(client, method)
        remote.return_value = result
        remote.side_effect = error
        return client

    @patch("browser.stats_api._client")
    def test_namespaced_and_legacy_routes_call_the_same_remote_endpoint_and_share_cache(self, client_factory):
        cases = [
            (
                "/stats/api/total",
                "/api/getTotalStats",
                "?countContributingUsers=true",
                "get_total_stats",
                {"count_contributing_users": True},
                TOTAL_STATS_WITH_USERS,
            ),
            (
                "/stats/api/top-users",
                "/api/getTopUsers",
                "?sortType=2&categoryStats=true",
                "get_top_users",
                {"sort_type": 2},
                TOP_USERS,
            ),
            (
                "/stats/api/top-category-users",
                "/api/getTopCategoryUsers",
                "?sortType=2&category=sponsor",
                "get_top_category_users",
                {"sort_type": 2, "category": "sponsor"},
                TOP_CATEGORY_USERS,
            ),
            (
                "/stats/api/days-saved",
                "/api/getDaysSavedFormatted",
                "",
                "get_days_saved_formatted",
                {},
                DAYS_SAVED,
            ),
        ]
        for canonical, legacy, query, method, expected_kwargs, payload in cases:
            with self.subTest(path=canonical):
                cache.clear()
                client_factory.reset_mock()
                client = self._mock_client(client_factory, method, result=payload)
                legacy_response = self.client.get(legacy + query)
                canonical_response = self.client.get(canonical + query)
                self.assertEqual(legacy_response.status_code, 200)
                self.assertEqual(canonical_response.status_code, 200)
                self.assertEqual(legacy_response.json(), payload)
                self.assertEqual(canonical_response.json(), payload)
                self.assertTrue(legacy_response["Content-Type"].startswith("application/json"))
                getattr(client, method).assert_called_once_with(**expected_kwargs)

    @patch("browser.stats_api._client")
    def test_json_responses_keep_utf8_user_names(self, client_factory):
        payload = {**TOP_USERS, "userNames": ["小电视用户"]}
        self._mock_client(client_factory, "get_top_users", result=payload)

        response = self.client.get("/api/getTopUsers?sortType=2")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), payload)
        self.assertIn("小电视用户".encode("utf-8"), response.content)
        self.assertNotIn(b"\\u5c0f", response.content)

    @patch("browser.stats_api._client")
    def test_top_users_ignores_category_stats_and_returns_remote_shape(self, client_factory):
        client = self._mock_client(client_factory, "get_top_users", result=TOP_USERS)

        for query in ("?sortType=2&categoryStats=true", "?sortType=2", "?sortType=2&categoryStats=false"):
            with self.subTest(query=query):
                response = self.client.get("/api/getTopUsers" + query)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), TOP_USERS)
                self.assertNotIn("votes", response.json())
                self.assertNotIn("portVideo", response.json())
                self.assertNotIn("categoryStats", response.json())

        client.get_top_users.assert_called_once_with(sort_type=2)

    @patch("browser.stats_api._client")
    def test_sort_type_accepts_javascript_integer_prefixes_in_range(self, client_factory):
        cases = [
            ("0", 0),
            ("1", 1),
            ("2", 2),
            ("3", 3),
            ("4", 4),
            ("2legacy", 2),
            (" 3", 3),
            ("+2", 2),
            ("2.9", 2),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                cache.clear()
                client_factory.reset_mock()
                client = self._mock_client(client_factory, "get_top_users", result=TOP_USERS)
                response = self.client.get("/api/getTopUsers", {"sortType": raw})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), TOP_USERS)
                client.get_top_users.assert_called_once_with(sort_type=expected)

    @patch("browser.stats_api._client")
    def test_sort_type_rejects_missing_and_out_of_range_values(self, client_factory):
        cases = (
            {},
            {"sortType": ""},
            {"sortType": "legacy"},
            {"sortType": "-1"},
            {"sortType": "5"},
            {"sortType": "10"},
            {"sortType": "abc2"},
            {"sortType": "  "},
        )
        for params in cases:
            with self.subTest(params=params):
                response = self.client.get("/api/getTopUsers", params)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.content, b"Bad Request")
                self.assertTrue(response["Content-Type"].startswith("text/plain"))
        client_factory.assert_not_called()

    @patch("browser.stats_api._client")
    def test_category_leaderboard_accepts_known_categories(self, client_factory):
        for category in ("sponsor", "jumpscare", "aigc", "music_offtopic", "poi_highlight"):
            with self.subTest(category=category):
                cache.clear()
                client_factory.reset_mock()
                client = self._mock_client(client_factory, "get_top_category_users", result=TOP_CATEGORY_USERS)
                response = self.client.get(
                    "/api/getTopCategoryUsers", {"sortType": "2", "category": category}
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), TOP_CATEGORY_USERS)
                client.get_top_category_users.assert_called_once_with(sort_type=2, category=category)

    @patch("browser.stats_api._client")
    def test_category_leaderboard_rejects_missing_and_unknown_categories(self, client_factory):
        cases = (
            {"sortType": "2"},
            {"sortType": "2", "category": ""},
            {"sortType": "2", "category": "unknown"},
            {"sortType": "2", "category": "chapter"},
            {"sortType": "2", "category": "SPONSOR"},
            {"sortType": "2", "category": "sponsor "},
            {"sortType": "9", "category": "sponsor"},
            {"sortType": "legacy", "category": "sponsor"},
            {"category": "sponsor"},
        )
        for params in cases:
            with self.subTest(params=params):
                response = self.client.get("/api/getTopCategoryUsers", params)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.content, b"Bad Request")
                self.assertTrue(response["Content-Type"].startswith("text/plain"))
        client_factory.assert_not_called()

    @patch("browser.stats_api._client")
    def test_total_stats_forwards_count_contributing_users_flag(self, client_factory):
        cases = [
            ({"countContributingUsers": "true"}, True),
            ({"countContributingUsers": "false"}, False),
            ({"countContributingUsers": "True"}, False),
            ({"countContributingUsers": "1"}, False),
            ({}, False),
        ]
        for params, expected in cases:
            with self.subTest(params=params):
                cache.clear()
                client_factory.reset_mock()
                client = self._mock_client(client_factory, "get_total_stats", result=TOTAL_STATS)
                response = self.client.get("/api/getTotalStats", params)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), TOTAL_STATS)
                client.get_total_stats.assert_called_once_with(count_contributing_users=expected)

    @patch("browser.stats_api._client")
    def test_successful_response_is_cached(self, client_factory):
        client = self._mock_client(client_factory, "get_days_saved_formatted", result=DAYS_SAVED)

        first = self.client.get("/api/getDaysSavedFormatted")
        second = self.client.get("/stats/api/days-saved")

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json(), DAYS_SAVED)
        client.get_days_saved_formatted.assert_called_once_with()

    @patch("browser.stats_api._client")
    def test_seeded_cache_entry_skips_remote_call(self, client_factory):
        cache.set(stats_api._cache_key("days-saved", DEFAULT_API_BASE), DAYS_SAVED, timeout=300)

        response = self.client.get("/api/getDaysSavedFormatted")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), DAYS_SAVED)
        client_factory.assert_not_called()

    @patch("browser.stats_api._client")
    def test_equivalent_params_share_cache_entry(self, client_factory):
        client = self._mock_client(client_factory, "get_top_users", result=TOP_USERS)

        self.client.get("/api/getTopUsers?sortType=2legacy&categoryStats=true")
        self.client.get("/api/getTopUsers?sortType=2")
        self.client.get("/api/getTopUsers?sortType=%2B2")

        client.get_top_users.assert_called_once_with(sort_type=2)

    @patch("browser.stats_api._client")
    def test_distinct_params_use_separate_cache_entries(self, client_factory):
        client = client_factory.return_value
        client.get_top_users.return_value = TOP_USERS
        client.get_top_category_users.return_value = TOP_CATEGORY_USERS
        client.get_total_stats.side_effect = [TOTAL_STATS, TOTAL_STATS_WITH_USERS]

        self.client.get("/api/getTopUsers?sortType=0")
        self.client.get("/api/getTopUsers?sortType=1")
        self.client.get("/api/getTopCategoryUsers?sortType=0&category=sponsor")
        self.client.get("/api/getTopCategoryUsers?sortType=0&category=jumpscare")
        self.client.get("/api/getTotalStats")
        self.client.get("/api/getTotalStats?countContributingUsers=true")

        self.assertEqual(client.get_top_users.call_count, 2)
        self.assertEqual(client.get_top_category_users.call_count, 2)
        self.assertEqual(client.get_total_stats.call_count, 2)

    @override_settings(BSB_STATS_CACHE_SECONDS=123)
    @patch("browser.stats_api.cache")
    @patch("browser.stats_api._client")
    def test_cache_ttl_comes_from_settings(self, client_factory, cache_mock):
        cache_mock.get.return_value = None
        client_factory.return_value.get_total_stats.return_value = TOTAL_STATS

        response = self.client.get("/api/getTotalStats")

        self.assertEqual(response.status_code, 200)
        cache_mock.set.assert_called_once_with(
            stats_api._cache_key("total", DEFAULT_API_BASE, countContributingUsers=False),
            TOTAL_STATS,
            timeout=123,
        )

    @patch("browser.stats_api._client")
    def test_cookie_selects_client_base(self, client_factory):
        client = self._mock_client(client_factory, "get_days_saved_formatted", result=DAYS_SAVED)
        custom_cookie = f"{API_COOKIE_NAME}={CUSTOM_API_BASE}"

        default_response = self.client.get("/api/getDaysSavedFormatted")
        custom_response = self.client.get(
            "/api/getDaysSavedFormatted",
            HTTP_COOKIE=custom_cookie,
        )

        self.assertEqual(default_response.status_code, 200)
        self.assertEqual(custom_response.status_code, 200)
        self.assertEqual(default_response.json(), DAYS_SAVED)
        self.assertEqual(custom_response.json(), DAYS_SAVED)
        self.assertEqual(
            [invocation.args for invocation in client_factory.call_args_list],
            [(DEFAULT_API_BASE,), (CUSTOM_API_BASE,)],
        )
        self.assertEqual(client.get_days_saved_formatted.call_count, 2)

    @patch("browser.stats_api.SponsorBlockApiClient")
    def test_cookie_base_reaches_the_client_constructor(self, client_class):
        client_class.return_value.get_days_saved_formatted.return_value = DAYS_SAVED

        response = self.client.get(
            "/api/getDaysSavedFormatted",
            # A bare origin is normalized to its /api base by api_config.
            HTTP_COOKIE=f"{API_COOKIE_NAME}=https://custom.example",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), DAYS_SAVED)
        client_class.assert_called_once_with(base_url=CUSTOM_API_BASE)
        client_class.return_value.get_days_saved_formatted.assert_called_once_with()

    @patch("browser.stats_api._client")
    def test_cache_entries_are_isolated_per_api_base(self, client_factory):
        custom_cookie = f"{API_COOKIE_NAME}={CUSTOM_API_BASE}"
        client = self._mock_client(client_factory, "get_days_saved_formatted")
        client.get_days_saved_formatted.side_effect = [
            {"daysSaved": "1.00"},
            {"daysSaved": "2.00"},
        ]

        default_first = self.client.get("/api/getDaysSavedFormatted")
        custom_first = self.client.get(
            "/api/getDaysSavedFormatted", HTTP_COOKIE=custom_cookie
        )
        default_second = self.client.get("/api/getDaysSavedFormatted")
        custom_second = self.client.get(
            "/api/getDaysSavedFormatted", HTTP_COOKIE=custom_cookie
        )

        self.assertEqual(default_first.status_code, 200)
        self.assertEqual(custom_first.status_code, 200)
        self.assertEqual(default_first.json(), {"daysSaved": "1.00"})
        self.assertEqual(custom_first.json(), {"daysSaved": "2.00"})
        self.assertEqual(default_second.json(), {"daysSaved": "1.00"})
        self.assertEqual(custom_second.json(), {"daysSaved": "2.00"})
        self.assertEqual(
            [invocation.args for invocation in client_factory.call_args_list],
            [(DEFAULT_API_BASE,), (CUSTOM_API_BASE,)],
        )
        self.assertEqual(client.get_days_saved_formatted.call_count, 2)

    @patch("browser.stats_api._client")
    def test_equivalent_cookie_bases_share_cache_entry(self, client_factory):
        client = self._mock_client(client_factory, "get_days_saved_formatted", result=DAYS_SAVED)

        first = self.client.get(
            "/api/getDaysSavedFormatted",
            HTTP_COOKIE=f"{API_COOKIE_NAME}=https://custom.example",
        )
        second = self.client.get(
            "/api/getDaysSavedFormatted",
            HTTP_COOKIE=f"{API_COOKIE_NAME}=https://custom.example/",
        )

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json(), DAYS_SAVED)
        self.assertEqual(
            [invocation.args for invocation in client_factory.call_args_list],
            [(CUSTOM_API_BASE,)],
        )
        client.get_days_saved_formatted.assert_called_once_with()

    @patch("browser.stats_api._client")
    def test_invalid_cookie_falls_back_to_default_base(self, client_factory):
        client = self._mock_client(client_factory, "get_days_saved_formatted", result=DAYS_SAVED)

        invalid = self.client.get(
            "/api/getDaysSavedFormatted",
            HTTP_COOKIE=f"{API_COOKIE_NAME}=not-a-valid-url",
        )
        plain = self.client.get("/api/getDaysSavedFormatted")

        self.assertEqual(invalid.status_code, 200)
        self.assertEqual(plain.status_code, 200)
        self.assertEqual(plain.json(), DAYS_SAVED)
        self.assertEqual(
            [invocation.args for invocation in client_factory.call_args_list],
            [(DEFAULT_API_BASE,)],
        )
        client.get_days_saved_formatted.assert_called_once_with()

    @patch("browser.stats_api._client")
    def test_failed_remote_calls_are_not_cached(self, client_factory):
        cases = [
            ("/api/getTotalStats", "get_total_stats", SponsorBlockApiUnavailable("down"), 503),
            ("/api/getTopUsers?sortType=2", "get_top_users", SponsorBlockApiNotFound("gone"), 404),
            (
                "/api/getTopCategoryUsers?sortType=2&category=sponsor",
                "get_top_category_users",
                SponsorBlockApiBadRequest("bad"),
                400,
            ),
            ("/api/getDaysSavedFormatted", "get_days_saved_formatted", SponsorBlockApiUnavailable("timeout"), 503),
        ]
        for path, method, error, expected_status in cases:
            with self.subTest(path=path):
                cache.clear()
                client_factory.reset_mock()
                client = self._mock_client(client_factory, method)
                remote = getattr(client, method)
                remote.side_effect = [error, {"recovered": True}]
                failed = self.client.get(path)
                recovered = self.client.get(path)
                self.assertEqual(failed.status_code, expected_status)
                self.assertEqual(recovered.status_code, 200)
                self.assertEqual(recovered.json(), {"recovered": True})
                self.assertEqual(remote.call_count, 2)

    @patch("browser.stats_api._client")
    def test_remote_errors_map_to_legacy_statuses_for_every_endpoint(self, client_factory):
        error_cases = [
            (SponsorBlockApiNotFound("segment not found"), 404, "Not Found"),
            (SponsorBlockApiBadRequest("invalid videoID"), 400, "invalid videoID"),
            (SponsorBlockApiUnavailable("upstream timeout"), 503, "upstream timeout"),
        ]
        for path, method in ENDPOINTS:
            for error, expected_status, expected_message in error_cases:
                with self.subTest(path=path, status=expected_status):
                    cache.clear()
                    client_factory.reset_mock()
                    self._mock_client(client_factory, method, error=error)
                    response = self.client.get(path)
                    self.assertEqual(response.status_code, expected_status)
                    self.assertEqual(response.json(), {"error": expected_message})
                    self.assertTrue(response["Content-Type"].startswith("application/json"))

    @patch("browser.stats_api._client")
    def test_unexpected_client_error_falls_back_to_503(self, client_factory):
        self._mock_client(client_factory, "get_total_stats", error=SponsorBlockApiError("unexpected"))

        response = self.client.get("/api/getTotalStats")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"error": "unexpected"})

    def test_client_helper_builds_client(self):
        with patch("browser.stats_api.SponsorBlockApiClient") as client_class:
            self.assertIs(stats_api._client(), client_class.return_value)
            client_class.assert_called_once_with(base_url=None)

    def test_client_helper_passes_explicit_base_url(self):
        with patch("browser.stats_api.SponsorBlockApiClient") as client_class:
            self.assertIs(stats_api._client(CUSTOM_API_BASE), client_class.return_value)
            client_class.assert_called_once_with(base_url=CUSTOM_API_BASE)

    def test_overview_route_is_removed(self):
        response = self.client.get("/stats/api/overview")

        self.assertEqual(response.status_code, 404)

    def test_module_has_no_database_or_analytics_dependencies(self):
        source = inspect.getsource(stats_api)

        for forbidden in ("django.db", "from .models", "from .analytics", "read_statistics", "connection", "urllib"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)
        self.assertFalse(hasattr(stats_api, "get_stats_overview"))


class CacheKeyTests(SimpleTestCase):
    def test_cache_key_includes_base_url(self):
        key = stats_api._cache_key("days-saved", DEFAULT_API_BASE)

        self.assertIn(DEFAULT_API_BASE, key)
        self.assertNotEqual(key, stats_api._cache_key("days-saved", CUSTOM_API_BASE))

    def test_cache_key_includes_base_url_and_normalised_params(self):
        key = stats_api._cache_key("total", DEFAULT_API_BASE, countContributingUsers=False)

        self.assertIn("countContributingUsers=false", key)
        self.assertNotEqual(
            key,
            stats_api._cache_key("total", CUSTOM_API_BASE, countContributingUsers=False),
        )
        self.assertNotEqual(
            key,
            stats_api._cache_key("total", DEFAULT_API_BASE, countContributingUsers=True),
        )
        self.assertNotEqual(
            key,
            stats_api._cache_key("top-users", DEFAULT_API_BASE, sortType=0),
        )


class SortTypeParsingTests(SimpleTestCase):
    def test_parse_javascript_integer(self):
        cases = [
            (None, None),
            ("", None),
            ("  ", None),
            ("abc", None),
            ("0", 0),
            ("4", 4),
            (" 42", 42),
            ("-3", -3),
            ("+4", 4),
            ("2legacy", 2),
            ("2.9", 2),
            ("1e3", 1),
        ]
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(stats_api._parse_javascript_integer(value), expected)
