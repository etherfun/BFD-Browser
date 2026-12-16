# SPDX-License-Identifier: AGPL-3.0-or-later
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from .categories import (
    ACTION_TYPE_CHOICES,
    ACTION_TYPE_LABELS,
    CATEGORY_CHOICES,
    CATEGORY_LABELS,
    action_type_label,
    category_api_values,
    category_label,
    normalize_category_key,
)


TEST_CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}


class CategoryTests(SimpleTestCase):
    def test_filter_options_include_jumpscare_and_aigc(self):
        self.assertIn(("jumpscare", "惊吓片段"), CATEGORY_CHOICES)
        self.assertIn(("aigc", "AIGC 内容"), CATEGORY_CHOICES)
        self.assertNotIn("chapter", CATEGORY_LABELS)
        self.assertEqual(dict(CATEGORY_CHOICES), CATEGORY_LABELS)

    def test_category_label_lookups(self):
        self.assertEqual(category_label("jumpscare"), "惊吓片段")
        self.assertEqual(category_label("aigc"), "AIGC 内容")
        self.assertEqual(category_label("sponsor"), "赞助/恰饭")
        self.assertEqual(category_label("chapter"), "chapter")
        self.assertEqual(category_label("unknown_category"), "unknown_category")

    def test_aigc_subcategory_keys_are_normalized_and_expanded(self):
        for key in ("aigc_voiceover", "aigc_script", "aigc_video", "aigc_overall"):
            self.assertEqual(category_label(key), "AIGC 内容")
            self.assertEqual(normalize_category_key(key), "aigc")
        self.assertEqual(normalize_category_key("sponsor"), "sponsor")
        self.assertEqual(
            category_api_values(("aigc", "sponsor")),
            ["aigc_voiceover", "aigc_script", "aigc_video", "aigc_overall", "sponsor"],
        )

    def test_action_type_filter_options_and_labels(self):
        self.assertEqual(
            set(dict(ACTION_TYPE_CHOICES)),
            {"skip", "mute", "full", "poi"},
        )
        self.assertNotIn("chapter", ACTION_TYPE_LABELS)
        self.assertEqual(dict(ACTION_TYPE_CHOICES), ACTION_TYPE_LABELS)
        self.assertEqual(action_type_label("skip"), "跳过")
        self.assertEqual(action_type_label("mute"), "静音")
        self.assertEqual(action_type_label("full"), "全视频标签")
        self.assertEqual(action_type_label("poi"), "高亮")
        self.assertEqual(action_type_label("chapter"), "chapter")
        self.assertEqual(action_type_label("unknown"), "unknown")


@override_settings(
    CACHES=TEST_CACHES,
    MIDDLEWARE=[],
    BSB_STATS_CACHE_SECONDS=300,
    BSB_API_BASE_URL="https://api.example.test/api",
)
class CategoryLeaderboardTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    @patch("browser.stats_api._client")
    def test_category_leaderboard_accepts_filter_options_including_jumpscare_and_aigc(self, client_factory):
        payload = {
            "userNames": ["category-user"],
            "viewCounts": [10],
            "totalSubmissions": [2],
            "minutesSaved": [4.0],
        }
        client = client_factory.return_value
        client.get_top_category_users.return_value = payload

        for category, _label in CATEGORY_CHOICES:
            with self.subTest(category=category):
                cache.clear()
                response = self.client.get(
                    "/stats/api/top-category-users", {"sortType": "2", "category": category}
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), payload)

        self.assertEqual(client.get_top_category_users.call_count, len(CATEGORY_CHOICES))
        client.get_top_category_users.assert_any_call(sort_type=2, category="jumpscare")
        client.get_top_category_users.assert_any_call(sort_type=2, category="aigc")

    @patch("browser.stats_api._client")
    def test_category_leaderboard_rejects_unknown_and_removed_categories(self, client_factory):
        for category in ("unknown", "chapter"):
            for path in ("/stats/api/top-category-users", "/api/getTopCategoryUsers"):
                with self.subTest(category=category, path=path):
                    response = self.client.get(path, {"sortType": "2", "category": category})
                    self.assertEqual(response.status_code, 400)
                    self.assertEqual(response.content, b"Bad Request")
        client_factory.assert_not_called()
