# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the API-backed browser: filters, view models, views, and data loading."""
import copy
import html
import io
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, unquote, urlsplit

from django.conf import settings
from django.core.cache import cache
from django.http import QueryDict
from django.test import Client, RequestFactory, SimpleTestCase, override_settings
from django.urls import reverse

from .api_client import (
    SponsorBlockApiBadRequest,
    SponsorBlockApiNotFound,
    SponsorBlockApiUnavailable,
)
from .api_config import (
    API_COOKIE_NAME,
    get_api_base_state,
    normalize_api_base,
    validate_api_base,
)
from .bili_player import (
    BiliProxyError,
    MAX_BODY_BYTES,
    build_bili_api_url,
    fetch_bili_api,
    normalize_bili_api_path,
)
from .api_data import (
    build_player_segments,
    fetch_overview_stats,
    fetch_segment,
    fetch_segment_page,
    fetch_user,
    friendly_api_error,
    get_user_info_cached,
    parse_search_segment,
    resolve_user_summaries,
)
from .categories import ACTION_TYPE_CHOICES, CATEGORY_CHOICES
from .filters import parse_search_filters

from .records import (
    Segment,
    Submission,
    TopSegment,
    User,
    compute_total_pages,
    format_duration,
    format_saved_ms,
    format_submitted,
    format_timecode,
)
from .views import extract_video_id, is_bvid, view_500

BVID = 'BV1xx411c7mD'
UUID1 = '11111111-1111-4111-8111-111111111111'
UUID2 = '22222222-2222-4222-8222-222222222222'
USER1 = 'a' * 64
USER2 = 'b' * 64
ALL_ACTION_TYPES = ['skip', 'mute', 'full', 'poi']
DEFAULT_SEARCH_KWARGS = {'action_types': ALL_ACTION_TYPES, 'min_votes': -9999}

TEST_CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'LOCATION': 'bsb-browser-tests',
    }
}


def make_user_info(user_id=USER1, user_name='测试用户', **overrides):
    data = {
        'userID': user_id,
        'userName': user_name,
        'minutesSaved': 12.5,
        'segmentCount': 10,
        'ignoredSegmentCount': 2,
        'viewCount': 300,
        'ignoredViewCount': 5,
        'warnings': 1,
        'warningReason': ['警告原因'],
        'reputation': 3.5,
        'vip': 1,
        'lastSegmentID': UUID1,
        'permissions': {},
    }
    data.update(overrides)
    return data


def make_search_segment(segment_uuid=UUID1, user_id=USER1, **overrides):
    data = {
        'UUID': segment_uuid,
        'cid': '100',
        'timeSubmitted': 1700000000000,
        'startTime': 12.5,
        'endTime': 25.0,
        'category': 'sponsor',
        'actionType': 'skip',
        'votes': 5,
        'views': 100,
        'locked': 0,
        'hidden': 0,
        'shadowHidden': 0,
        'userID': user_id,
        'description': '',
    }
    data.update(overrides)
    return data


def make_info_segment(segment_uuid=UUID1, **overrides):
    data = {
        'UUID': segment_uuid,
        'videoID': BVID,
        'cid': '100',
        'startTime': 12.5,
        'endTime': 25.0,
        'votes': 8,
        'locked': 1,
        'userID': USER1,
        'timeSubmitted': 1700000000000,
        'views': 123,
        'category': 'sponsor',
        'actionType': 'skip',
        'videoDuration': 600,
        'hidden': 0,
        'reputation': 42,
        'shadowHidden': 0,
        'hashedVideoID': 'hashed-bvid',
        'userAgent': 'Chrome/1.0',
        'description': '',
    }
    data.update(overrides)
    return data


def make_search_payload(segments=None, count=None, page=1):
    if segments is None:
        segments = [
            make_search_segment(),
            make_search_segment(
                UUID2,
                USER2,
                category='intro',
                actionType='mute',
                votes=-2,
                views=20,
                locked=1,
                hidden=1,
                shadowHidden=1,
                startTime=30.0,
                endTime=40.0,
                timeSubmitted=1700000100000,
            ),
        ]
    if count is None:
        count = len(segments)
    return {'segmentCount': count, 'page': page, 'segments': segments}


def make_user_stats():
    return {
        'userID': USER1,
        'userName': '测试用户',
        'overallStats': {'minutesSaved': 12.5, 'segmentCount': 10},
        'categoryCount': {
            'sponsor': 10,
            'intro': 2,
            'aigc': 0,
            'unknown_key': 1,
        },
        'actionTypeCount': {'skip': 8, 'mute': 2},
    }


def make_submission(segment_uuid=UUID1, video_id=BVID, **overrides):
    data = {
        'uuid': segment_uuid,
        'videoID': video_id,
        'cid': '100',
        'part': 1,
        'title': '测试视频',
        'startTime': 12.5,
        'endTime': 25.0,
        'category': 'sponsor',
        'actionType': 'skip',
        'skips': 6,
        'timeSubmitted': 1700000000000,
        'status': 'visible',
        'positive': False,
    }
    data.update(overrides)
    return data


def make_contribution_stats(recent_submissions=None):
    if recent_submissions is None:
        recent_submissions = [make_submission()]
    return {
        'apiVersion': 1,
        'publicUserID': USER1,
        'userName': '测试用户',
        'year': 2026,
        'today': '2026-12-15',
        'recentSubmissions': recent_submissions,
    }


def make_top_segment(segment_uuid=UUID1, video_id=BVID, **overrides):
    data = {
        'uuid': segment_uuid,
        'videoID': video_id,
        'cid': '100',
        'part': None,
        'title': '',
        'startTime': 10.0,
        'endTime': 20.0,
        'category': 'sponsor',
        'skips': 5,
        'savedMs': 60000,
    }
    data.update(overrides)
    return data


def make_extended_contribution_stats():
    return {
        'apiVersion': 1,
        'publicUserID': USER1,
        'userName': '测试用户',
        'year': 2026,
        'today': '2026-12-15',
        'detailStart': '2026-12-09',
        'generatedAt': '2026-12-15T05:00:00.000Z',
        'timezone': 'Asia/Shanghai',
        'submissionBasis': 'existing_segments',
        'todaySubmissions': 2,
        'lifetime': {
            'submissions': 100,
            'skipSegments': 80,
            'usedSegments': 40,
            'skips': 1234,
            'savedMs': 90061000,
            'positiveSegments': 3,
        },
        'recentSubmissions': [make_submission()],
        'topSegments': {
            'bySkips': [make_top_segment(
                '33333333-3333-4333-8333-333333333333',
                'BV1weekSkips1',
                title='近 7 日跳过第一',
                skips=9,
                savedMs=60000,
                category='aigc_voiceover',
            )],
            'bySavedMs': [make_top_segment(
                '44444444-4444-4444-8444-444444444444',
                'BV1weekSaved1',
                title='近 7 日节省第一',
                skips=2,
                savedMs=3600000,
                category='preview',
            )],
        },
        'historicalTopSegments': {
            'bySkips': [make_top_segment(
                '55555555-5555-4555-8555-555555555555',
                'BV1lifeSkips1',
                title='累计跳过第一',
                skips=814,
                savedMs=9080573,
                category='sponsor',
                part=2,
            )],
            'bySavedMs': [make_top_segment(
                '66666666-6666-4666-8666-666666666666',
                'BV1lifeSaved1',
                title='累计节省第一',
                skips=32,
                savedMs=18078465,
                category='intro',
            )],
        },
        'submissions': [
            {'date': '2026-12-01', 'count': 1},
            {'date': '2026-12-14', 'count': 3},
            {'date': '2026-12-15', 'count': 2},
        ],
        'impact': [
            {'date': '2026-12-13', 'savedMs': None, 'skips': None, 'status': 'unavailable'},
            {'date': '2026-12-14', 'savedMs': 3600000, 'skips': 10, 'status': 'complete'},
            {'date': '2026-12-15', 'savedMs': 179319, 'skips': 20, 'status': 'partial'},
        ],
        'categories': [
            {'category': 'aigc_overall', 'date': '2026-12-14', 'savedMs': 120000, 'skips': 2},
            {'category': 'aigc_video', 'date': '2026-12-15', 'savedMs': 60000, 'skips': 1},
            {'category': 'sponsor', 'date': '2026-12-14', 'savedMs': 300000, 'skips': 4},
            {'category': 'outro', 'date': '2026-12-15', 'savedMs': 0, 'skips': 0},
        ],
    }


class FakeApiClient:
    """In-memory stand-in for SponsorBlockApiClient used by view/data tests."""

    def __init__(self):
        self.base_url = 'https://api.example.test/api'
        self.search_calls = []
        self.search_segments_handler = None
        self.search_result = make_search_payload(count=25)
        self.search_error = None

        self.lock_calls = []
        self.lock_results = {'skip': ['sponsor'], 'mute': ['music_offtopic'], 'full': []}
        self.lock_reason = 'VIP 锁定'
        self.lock_error = None

        self.user_info_calls = []
        self.user_infos = {
            USER1: make_user_info(),
            USER2: make_user_info(USER2, '第二用户', vip=0, warningReason=[], lastSegmentID=None),
        }
        self.user_info_error = None
        self.user_info_errors = {}

        self.user_stats_calls = []
        self.user_stats_result = make_user_stats()
        self.user_stats_error = None

        self.contribution_stats_calls = []
        self.contribution_stats_result = make_contribution_stats()
        self.contribution_stats_error = SponsorBlockApiNotFound(
            'contributionStats unavailable', status_code=404
        )

        self.segment_info_calls = []
        self.segment_infos = {
            UUID1: make_info_segment(),
            UUID2: make_info_segment(
                UUID2,
                userID=USER2,
                startTime=30.0,
                endTime=40.0,
                category='intro',
                actionType='mute',
            ),
        }
        self.segment_info_error = None
        self.segment_info_errors = {}

        self.search_users_calls = []
        self.search_users_result = [{'userName': '测试用户', 'userID': USER1}]
        self.search_users_error = None

        self.total_stats_result = {
            'userCount': 1_000,
            'activeUsers': 12_345,
            'viewCount': 2_000_000,
            'totalSubmissions': 3_000,
            'minutesSaved': 50_000,
        }
        self.total_stats_error = SponsorBlockApiNotFound(
            'getTotalStats unavailable', status_code=404
        )
        self.total_stats_calls = []
        self.days_saved_result = {'daysSaved': '12345.67'}
        self.days_saved_error = SponsorBlockApiNotFound(
            'getDaysSavedFormatted unavailable', status_code=404
        )
        self.days_saved_calls = []

        self.community_stats_calls = []
        self.community_stats_result = {
            'today': '2026-12-15',
            'totals': {'savedMs': 86_400_000, 'skips': 12_345, 'contributors': 678},
        }
        self.community_stats_error = SponsorBlockApiNotFound(
            'communityStats unavailable', status_code=404
        )

        self.overview_calls = []
        self.overview_result = {
            'totals': {
                'contributors': 5432,
                'segments': 123456,
                'skips': 654321,
                'savedMs': 172_800_000,
                'videos': 9876,
            },
            'categories': [
                {'category': 'sponsor', 'segments': 100},
                {'category': 'aigc_overall', 'segments': 25},
                {'category': 'aigc_video', 'segments': 15},
            ],
            'history': [
                {'date': '2026-12-15', 'submissions': 200, 'skips': None, 'savedMs': None},
                {'date': '2026-12-14', 'submissions': 150, 'skips': 3000, 'savedMs': 86_400_000},
            ],
        }
        self.overview_error = None

        self.leaderboard_calls = []
        self.leaderboard_max_page = None
        self.leaderboard_result = {
            'pagination': {
                'page': 1,
                'limit': 10,
                'total': 25,
                'totalPages': 3,
            },
            'rows': [
                {
                    'rank': 1,
                    'publicUserID': USER1,
                    'userName': '榜一大佬',
                    'submissions': 500,
                    'skips': 12000,
                    'savedMs': 86_400_000,
                },
            ],
        }
        self.leaderboard_error = SponsorBlockApiNotFound(
            'leaderboard unavailable', status_code=404
        )

        self.skip_segments_calls = []
        self.skip_segments_result = []
        self.skip_segments_error = SponsorBlockApiUnavailable(
            'skipSegments unavailable', status_code=503
        )

    def search_segments(self, video_id, *, page=0, **kwargs):
        self.search_calls.append({'video_id': video_id, 'page': page, 'kwargs': kwargs})
        if self.search_error is not None:
            raise self.search_error
        if self.search_segments_handler is not None:
            return self.search_segments_handler(video_id, page, kwargs)
        result = copy.deepcopy(self.search_result)
        result['page'] = page
        return result

    def lock_categories(self, video_id, *, action_types=None):
        actions = list(action_types) if action_types else []
        self.lock_calls.append({'video_id': video_id, 'action_types': actions})
        if self.lock_error is not None:
            raise self.lock_error
        action = actions[0] if actions else None
        return {
            'categories': list(self.lock_results.get(action, [])),
            'reason': self.lock_reason,
            'actionTypes': actions,
        }

    def user_info(self, public_user_id, *, values=None):
        self.user_info_calls.append(public_user_id)
        error = self.user_info_errors.get(public_user_id) or self.user_info_error
        if error is not None:
            raise error
        if public_user_id in self.user_infos:
            return copy.deepcopy(self.user_infos[public_user_id])
        return make_user_info(public_user_id, public_user_id, warningReason=[], lastSegmentID=None)

    def user_stats(
        self,
        public_user_id,
        *,
        fetch_category_stats=False,
        fetch_action_type_stats=False,
    ):
        self.user_stats_calls.append({
            'public_user_id': public_user_id,
            'fetch_category_stats': fetch_category_stats,
            'fetch_action_type_stats': fetch_action_type_stats,
        })
        if self.user_stats_error is not None:
            raise self.user_stats_error
        return copy.deepcopy(self.user_stats_result)

    def contribution_stats(self, public_user_id, *, year=None):
        self.contribution_stats_calls.append({
            'public_user_id': public_user_id,
            'year': year,
        })
        if self.contribution_stats_error is not None:
            raise self.contribution_stats_error
        return copy.deepcopy(self.contribution_stats_result)

    def segment_info(self, segment_uuid):
        self.segment_info_calls.append(segment_uuid)
        error = self.segment_info_errors.get(segment_uuid) or self.segment_info_error
        if error is not None:
            raise error
        if segment_uuid in self.segment_infos:
            return copy.deepcopy(self.segment_infos[segment_uuid])
        return make_info_segment(segment_uuid)

    def search_users(self, username, *, exact=True):
        self.search_users_calls.append({'username': username, 'exact': exact})
        if self.search_users_error is not None:
            raise self.search_users_error
        return copy.deepcopy(self.search_users_result)

    def get_total_stats(self, *, count_contributing_users=False):
        self.total_stats_calls.append(count_contributing_users)
        if self.total_stats_error is not None:
            raise self.total_stats_error
        return copy.deepcopy(self.total_stats_result)

    def get_days_saved_formatted(self):
        self.days_saved_calls.append(True)
        if self.days_saved_error is not None:
            raise self.days_saved_error
        return copy.deepcopy(self.days_saved_result)

    def get_community_stats(self):
        self.community_stats_calls.append(True)
        if self.community_stats_error is not None:
            raise self.community_stats_error
        return copy.deepcopy(self.community_stats_result)

    def get_overview(self):
        self.overview_calls.append(True)
        if self.overview_error is not None:
            raise self.overview_error
        return copy.deepcopy(self.overview_result)

    def get_leaderboard(self, *, sort='submissions', page=1, limit=10, category=None):
        self.leaderboard_calls.append({
            'sort': sort,
            'page': page,
            'limit': limit,
            'category': category,
        })
        if self.leaderboard_error is not None:
            raise self.leaderboard_error
        result = copy.deepcopy(self.leaderboard_result)
        if self.leaderboard_max_page is not None:
            if page > self.leaderboard_max_page:
                raise SponsorBlockApiBadRequest(
                    'leaderboard page out of range', status_code=400
                )
            pagination = result.get('pagination')
            if isinstance(pagination, dict):
                pagination['page'] = page
        return result

    def skip_segments(
        self,
        video_id,
        *,
        cid=None,
        categories=None,
        required_segments=None,
        action_types=None,
    ):
        self.skip_segments_calls.append({
            'video_id': video_id,
            'cid': cid,
            'categories': list(categories) if categories is not None else None,
            'required_segments': list(required_segments) if required_segments is not None else None,
            'action_types': list(action_types) if action_types is not None else None,
        })
        if self.skip_segments_error is not None:
            raise self.skip_segments_error
        return copy.deepcopy(self.skip_segments_result)


class SearchFilterTests(SimpleTestCase):
    def test_empty_query_defaults(self):
        filters = parse_search_filters(QueryDict(''))

        self.assertEqual(filters.categories, ())
        self.assertEqual(filters.action_types, ())
        self.assertIsNone(filters.min_votes)
        self.assertIsNone(filters.max_votes)
        self.assertIsNone(filters.min_views)
        self.assertIsNone(filters.max_views)
        self.assertIsNone(filters.locked)
        self.assertIsNone(filters.hidden)
        self.assertIsNone(filters.ignored)
        self.assertEqual(filters.page, 1)
        self.assertIsNone(filters.error)
        self.assertEqual(filters.api_kwargs(), DEFAULT_SEARCH_KWARGS)
        self.assertFalse(filters.has_active_filters())
        self.assertEqual(filters.page_url(2), '?page=2')
        self.assertEqual(filters.values, {
            'minVotes': '', 'maxVotes': '', 'minViews': '', 'maxViews': '',
            'category': [], 'actionType': [], 'locked': '', 'hidden': '', 'ignored': '',
            'user': '',
        })

    def test_complete_query_is_parsed_and_forwarded(self):
        query = QueryDict(
            'minVotes=5&maxVotes=20&minViews=10&maxViews=100'
            '&category=sponsor&category=intro&category=unknown'
            '&actionType=skip&actionType=bogus'
            '&locked=true&hidden=false&ignored=true&page=2'
        )
        filters = parse_search_filters(query)

        self.assertIsNone(filters.error)
        self.assertEqual(filters.api_kwargs(), {
            'categories': ['sponsor', 'intro'],
            'action_types': ['skip'],
            'min_votes': 5,
            'max_votes': 20,
            'min_views': 10,
            'max_views': 100,
            'locked': True,
            'hidden': False,
            'ignored': True,
        })
        self.assertEqual(filters.page, 2)
        self.assertEqual(filters.values['category'], ['sponsor', 'intro'])
        self.assertEqual(filters.values['actionType'], ['skip'])
        self.assertEqual(filters.values['locked'], 'true')
        self.assertEqual(filters.values['hidden'], 'false')
        self.assertEqual(filters.values['ignored'], 'true')
        self.assertTrue(filters.has_active_filters())
        self.assertEqual(
            filters.page_url(3),
            '?minVotes=5&maxVotes=20&minViews=10&maxViews=100'
            '&category=sponsor&category=intro&actionType=skip'
            '&locked=true&hidden=false&ignored=true&page=3',
        )

    def test_invalid_numbers_become_an_error_and_are_not_forwarded(self):
        filters = parse_search_filters(QueryDict(
            'minVotes=abc&maxViews=1.5&page=nope&category=unknown&locked=maybe'
        ))

        self.assertEqual(filters.error, '筛选参数无效: 票数下限必须是整数; 观看上限必须是整数.')
        self.assertEqual(filters.values['minVotes'], 'abc')
        self.assertEqual(filters.values['maxViews'], '1.5')
        self.assertEqual(filters.values['locked'], '')
        self.assertEqual(filters.categories, ())
        self.assertEqual(filters.page, 1)
        self.assertEqual(filters.api_kwargs(), DEFAULT_SEARCH_KWARGS)
        self.assertFalse(filters.has_active_filters())
        self.assertEqual(filters.page_url(2), '?page=2')

    def test_negative_or_zero_page_is_clamped_to_one(self):
        self.assertEqual(parse_search_filters(QueryDict('page=-3')).page, 1)
        self.assertEqual(parse_search_filters(QueryDict('page=0')).page, 1)

    def test_aigc_group_is_normalized_in_query_and_expanded_for_api(self):
        filters = parse_search_filters(QueryDict(
            'category=aigc&category=aigc_overall&category=aigc_voiceover'
        ))

        self.assertEqual(filters.categories, ('aigc',))
        self.assertEqual(filters.values['category'], ['aigc'])
        self.assertEqual(
            filters.api_kwargs()['categories'],
            ['aigc_voiceover', 'aigc_script', 'aigc_video', 'aigc_overall'],
        )
        self.assertEqual(filters.page_url(2), '?category=aigc&page=2')


class VideoIdExtractionTests(SimpleTestCase):
    def test_accepts_bvid_and_bilibili_urls(self):
        for value in (
            BVID,
            f'https://www.bilibili.com/video/{BVID}/',
            f'https://www.bilibili.com/video/{BVID}/?p=2&spm=abc',
            f'https://m.bilibili.com/video/{BVID}',
            f'www.bilibili.com/video/{BVID}/',
        ):
            with self.subTest(value=value):
                self.assertEqual(extract_video_id(value), BVID)

    def test_rejects_unknown_values(self):
        for value in ('', 'not-a-video', 'BV123', f'https://example.com/video/{BVID}', 'b23.tv/abc'):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    extract_video_id(value)

    def test_bvid_validation_is_strict(self):
        self.assertTrue(is_bvid(BVID))
        self.assertFalse(is_bvid('bv1xx411c7mD'))
        self.assertFalse(is_bvid(BVID + 'x'))


class RecordFormattingTests(SimpleTestCase):
    def test_timecodes_and_durations(self):
        self.assertEqual(format_timecode(12.5), '00:12.500')
        self.assertEqual(format_timecode(3723.456), '62:03.456')
        self.assertEqual(format_timecode(-1.0), '-00:01.000')
        self.assertEqual(format_duration(600), '10:00')
        self.assertEqual(format_duration(3661), '1:01:01')
        self.assertEqual(format_duration(0), '00:00')
        self.assertEqual(format_duration(-5), '00:00')

    def test_submitted_time_uses_china_time(self):
        self.assertEqual(format_submitted(1700000000000), '2023-11-15 06:13:20')
        self.assertEqual(format_submitted(0), '—')
        self.assertEqual(format_submitted(None), '—')
        self.assertEqual(format_submitted(float('nan')), '—')
        self.assertEqual(format_submitted(10 ** 30), '—')
        self.assertEqual(format_submitted(10 ** 400), '—')

    def test_non_finite_numbers_use_safe_defaults(self):
        self.assertEqual(format_timecode(float('nan')), '00:00.000')
        self.assertEqual(format_timecode(float('inf')), '00:00.000')
        self.assertEqual(format_duration(float('nan')), '00:00')
        self.assertEqual(format_duration(float('inf')), '00:00')
        self.assertEqual(format_timecode(10 ** 400), '00:00.000')
        self.assertEqual(format_duration(10 ** 400), '00:00')

    def test_segment_display_properties(self):
        segment = Segment(
            uuid=UUID1,
            video_id=BVID,
            start_time=12.5,
            end_time=25.0,
            category='sponsor',
            action_type='skip',
            hidden=1,
            shadow_hidden=1,
            time_submitted=1700000000000,
            video_duration=600,
        )

        self.assertEqual(segment.length, 12.5)
        self.assertEqual(segment.start_display, '00:12.500')
        self.assertEqual(segment.end_display, '00:25.000')
        self.assertEqual(segment.length_display, '00:12.500')
        self.assertEqual(segment.submitted_display, '2023-11-15 06:13:20')
        self.assertEqual(segment.video_duration_display, '10:00')
        self.assertEqual(segment.category_display, '赞助/恰饭')
        self.assertEqual(segment.action_icon, '⏭️')
        self.assertEqual(segment.hidden_display, '❌')
        self.assertEqual(segment.shadow_hidden_display, '❌')

    def test_empty_segment_fallbacks(self):
        segment = Segment(uuid=UUID1, video_id=BVID)

        self.assertEqual(segment.submitted_display, '—')
        self.assertEqual(segment.video_duration_display, '—')
        self.assertEqual(segment.category_display, '')
        self.assertEqual(segment.action_icon, '—')
        self.assertEqual(segment.hidden_display, '—')
        self.assertEqual(segment.shadow_hidden_display, '—')

    def test_video_ids_containing_slash_are_not_linkable(self):
        for video_id in ('BV1/evil', '/BV1xx411c7mD', ''):
            with self.subTest(video_id=video_id):
                self.assertFalse(Segment(uuid=UUID1, video_id=video_id).video_linkable)
                self.assertFalse(Submission(uuid=UUID1, video_id=video_id).video_linkable)
        self.assertTrue(Segment(uuid=UUID1, video_id=BVID).video_linkable)
        self.assertTrue(Submission(uuid=UUID1, video_id=BVID).video_linkable)

    def test_user_username_fallback(self):
        self.assertFalse(User(user_id=USER1, user_name=USER1).has_custom_username)
        self.assertEqual(User(user_id=USER1, user_name=USER1).display_name, USER1)
        self.assertTrue(User(user_id=USER1, user_name='Alice').has_custom_username)
        self.assertEqual(compute_total_pages(0, 10), 1)
        self.assertEqual(compute_total_pages(25, 10), 3)
        self.assertEqual(compute_total_pages(20, 10), 2)

    def test_saved_durations_and_top_segment_display(self):
        self.assertEqual(format_saved_ms(0), '0 秒')
        self.assertEqual(format_saved_ms(None), '0 秒')
        self.assertEqual(format_saved_ms(3908), '4 秒')
        self.assertEqual(format_saved_ms(144040), '2.4 分钟')
        self.assertEqual(format_saved_ms(179319), '3 分钟')
        self.assertEqual(format_saved_ms(3600000), '1 小时')
        self.assertEqual(format_saved_ms(9080573), '2.5 小时')
        self.assertEqual(format_saved_ms(90061000), '1.04 天')
        self.assertEqual(format_saved_ms(620894847), '7.19 天')

        segment = TopSegment(
            uuid=UUID1,
            video_id=BVID,
            part=2,
            title='',
            start_time=10.0,
            end_time=20.0,
            category='aigc_overall',
            skips=1234,
            saved_ms=9080573,
        )
        self.assertEqual(segment.title_display, BVID)
        self.assertEqual(segment.category_display, 'AIGC 内容')
        self.assertEqual(segment.saved_display, '2.5 小时')
        self.assertEqual(segment.skips_display, '1,234')
        self.assertTrue(segment.video_linkable)
        self.assertFalse(TopSegment(uuid=UUID1, video_id='BV1/evil').video_linkable)


@override_settings(CACHES=TEST_CACHES)
class ApiDataLayerTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.api = FakeApiClient()

    def test_user_info_is_cached_between_lookups(self):
        first = get_user_info_cached(USER1, self.api)
        second = get_user_info_cached(USER1, self.api)

        self.assertEqual(first['userName'], '测试用户')
        self.assertEqual(second['userName'], '测试用户')
        self.assertEqual(self.api.user_info_calls, [USER1])

    def test_resolve_user_summaries_tolerates_one_failed_user(self):
        self.api.user_info_errors[USER2] = SponsorBlockApiUnavailable('down')

        users = resolve_user_summaries([USER1, USER2], client=self.api)

        self.assertIn(USER1, users)
        self.assertNotIn(USER2, users)
        self.assertEqual(users[USER1].user_name, '测试用户')
        self.assertTrue(users[USER1].vip)

    def test_fetch_segment_page_clamps_out_of_range_page_and_resolves_users(self):
        items = [
            make_search_segment(f'00000000-0000-4000-8000-{index:012d}', USER1, startTime=float(100 - index))
            for index in range(25)
        ]

        def handler(video_id, page, kwargs):
            start = page * 10
            return make_search_payload(segments=items[start:start + 10], count=25, page=page)

        self.api.search_segments_handler = handler
        filters = parse_search_filters(QueryDict('page=9'))

        page = fetch_segment_page(BVID, filters, client=self.api)

        self.assertEqual(page.page, 3)
        self.assertEqual(page.total_pages, 3)
        self.assertEqual(page.total_count, 25)
        self.assertEqual([call['page'] for call in self.api.search_calls], [0, 1, 2])
        self.assertEqual([s.start_time for s in page.segments], [96.0, 97.0, 98.0, 99.0, 100.0])
        self.assertEqual(page.segments[0].user_name, '测试用户')
        self.assertEqual(page.segments[0].user_is_vip, True)

    def test_fetch_segment_page_filters_by_user_name_or_id(self):
        self.api.search_result = make_search_payload(segments=[
            make_search_segment(UUID1, USER1, startTime=20.0),
            make_search_segment(UUID2, USER2, startTime=10.0),
        ], count=2)

        by_name = fetch_segment_page(BVID, parse_search_filters(QueryDict('user=第二')), client=self.api)
        self.assertEqual([s.uuid for s in by_name.segments], [UUID2])

        by_id = fetch_segment_page(BVID, parse_search_filters(QueryDict(f'user={USER1[:8]}')), client=self.api)
        self.assertEqual([s.uuid for s in by_id.segments], [UUID1])

    def test_fetch_segment_page_treats_not_found_as_empty(self):
        self.api.search_error = SponsorBlockApiNotFound('missing', status_code=404)

        page = fetch_segment_page(BVID, parse_search_filters(QueryDict('')), client=self.api)

        self.assertEqual(page.segments, [])
        self.assertEqual(page.total_count, 0)
        self.assertEqual(page.page, 1)
        self.assertEqual(page.total_pages, 1)

    def test_fetch_user_aggregates_aigc_subcategories_in_category_stats(self):
        stats = make_user_stats()
        stats['categoryCount'] = {
            'aigc_overall': 3,
            'aigc_voiceover': 2,
            'aigc_script': 1,
            'aigc_video': 4,
            'sponsor': 2,
        }
        self.api.user_stats_result = stats

        user = fetch_user(USER1, include_stats=True, client=self.api)

        self.assertEqual(user.category_stats, [
            {'key': 'sponsor', 'label': '赞助/恰饭', 'count': 2},
            {'key': 'aigc', 'label': 'AIGC 内容', 'count': 10},
        ])

    def test_fetch_segment_page_keeps_rows_without_uuid(self):
        self.api.search_segments_handler = lambda video_id, page, kwargs: make_search_payload(
            segments=[{}, make_search_segment()],
            count=2,
            page=page,
        )

        page = fetch_segment_page(BVID, parse_search_filters(QueryDict('')), client=self.api)

        self.assertEqual([segment.uuid for segment in page.segments], ['', UUID1])
        self.assertEqual(self.api.user_info_calls, [USER1])

    def test_get_user_info_cached_rejects_info_missing_user_id(self):
        incomplete = make_user_info()
        incomplete.pop('userID')
        self.api.user_infos[USER1] = incomplete

        with self.assertRaises(SponsorBlockApiUnavailable):
            get_user_info_cached(USER1, client=self.api)

        self.api.user_infos[USER1] = make_user_info()
        info = get_user_info_cached(USER1, client=self.api)
        self.assertEqual(info['userID'], USER1)
        self.assertEqual(self.api.user_info_calls, [USER1, USER1])

    def test_fetch_segment_rejects_incomplete_info(self):
        self.api.segment_infos[UUID1] = {'UUID': UUID1, 'videoID': BVID}

        with self.assertRaises(SponsorBlockApiUnavailable):
            fetch_segment(UUID1, client=self.api)

    def test_fetch_user_tolerates_optional_stats_and_last_segment_failures(self):
        self.api.user_stats_error = SponsorBlockApiUnavailable('stats down')
        self.api.segment_info_error = SponsorBlockApiNotFound('segment missing', status_code=404)

        user = fetch_user(USER1, include_stats=True, include_last_segment=True, client=self.api)

        self.assertEqual(user.user_name, '测试用户')
        self.assertEqual(user.segment_count, 10)
        self.assertEqual(user.category_stats, [])
        self.assertEqual(user.action_type_stats, [])
        self.assertIsNone(user.last_segment)

    def test_fetch_user_prefers_recent_submissions_from_contribution_stats(self):
        self.api.contribution_stats_error = None
        self.api.contribution_stats_result = make_contribution_stats([
            make_submission(UUID1, BVID, title='第一个视频', positive='false'),
            make_submission(
                UUID2,
                'BV1yy411c7mD',
                title='第二个视频',
                category='intro',
                actionType='mute',
                startTime=30.0,
                endTime=40.0,
                skips=0,
                status='hidden',
                positive=True,
                timeSubmitted=1700000100000,
            ),
        ])

        user = fetch_user(USER1, include_stats=True, include_last_segment=True, client=self.api)

        self.assertEqual([item.uuid for item in user.recent_submissions], [UUID1, UUID2])
        first = user.recent_submissions[0]
        self.assertEqual(first.video_id, BVID)
        self.assertEqual(first.title, '第一个视频')
        self.assertEqual(first.skips, 6)
        self.assertEqual(first.status_display, '正常生效')
        self.assertFalse(first.is_full_video)
        self.assertFalse(first.positive)
        second = user.recent_submissions[1]
        self.assertEqual(second.video_id, 'BV1yy411c7mD')
        self.assertEqual(second.category_display, '过场/开场动画')
        self.assertEqual(second.action_label, '静音')
        self.assertEqual(second.status_display, '已隐藏')
        self.assertTrue(second.positive)
        self.assertEqual(second.start_display, '00:30.000')
        self.assertEqual(second.end_display, '00:40.000')
        self.assertEqual(self.api.contribution_stats_calls, [
            {'public_user_id': USER1, 'year': None},
        ])
        self.assertEqual(self.api.segment_info_calls, [])
        self.assertIsNone(user.last_segment)

    def test_fetch_user_falls_back_to_last_segment_when_contribution_stats_is_unavailable(self):
        user = fetch_user(USER1, include_last_segment=True, client=self.api)

        self.assertEqual(user.recent_submissions, [])
        self.assertIsNotNone(user.last_segment)
        self.assertEqual(user.last_segment.uuid, UUID1)
        self.assertEqual(self.api.contribution_stats_calls, [
            {'public_user_id': USER1, 'year': None},
        ])
        self.assertEqual(self.api.segment_info_calls, [UUID1])

    def test_fetch_user_caps_recent_submissions_at_ten(self):
        self.api.contribution_stats_error = None
        items = [
            make_submission(f'{index:08d}-1111-4111-8111-111111111111')
            for index in range(12)
        ]
        self.api.contribution_stats_result = make_contribution_stats(items)

        user = fetch_user(USER1, include_last_segment=True, client=self.api)

        self.assertEqual(len(user.recent_submissions), 10)
        self.assertEqual(self.api.segment_info_calls, [])

    def test_fetch_user_skips_empty_or_invalid_recent_submissions(self):
        self.api.contribution_stats_error = None
        self.api.contribution_stats_result = make_contribution_stats([
            None,
            {'uuid': 'missing-video'},
            {'videoID': 'missing-uuid'},
            make_submission('33333333-3333-4333-8333-333333333333', 'BV1/evil'),
            make_submission(UUID1, BVID),
        ])

        user = fetch_user(USER1, include_last_segment=True, client=self.api)

        self.assertEqual([item.uuid for item in user.recent_submissions], [UUID1])
        self.assertEqual(self.api.segment_info_calls, [])

    def test_fetch_user_builds_extended_contribution_sections(self):
        self.api.contribution_stats_error = None
        self.api.contribution_stats_result = make_extended_contribution_stats()

        user = fetch_user(USER1, include_last_segment=True, client=self.api)

        contribution = user.contribution
        self.assertIsNotNone(contribution)
        self.assertEqual(contribution.year, 2026)
        self.assertEqual(contribution.today, '2026-12-15')
        self.assertEqual(contribution.today_submissions_hint, '今日 +2 个片段')
        self.assertEqual(contribution.today_saved_hint, '今日 +3 分钟')
        self.assertEqual(contribution.today_skips_hint, '今日 +20 次')
        self.assertEqual(contribution.extra_stat_tiles, [
            {'label': '获得好评', 'value': '3 个片段', 'hint': '40 / 80 个跳过片段被使用'},
        ])
        self.assertTrue(contribution.has_top_segments)
        self.assertEqual(
            [segment.video_id for segment in contribution.historical_top_segments['bySkips']],
            ['BV1lifeSkips1'],
        )
        self.assertEqual(
            [segment.video_id for segment in contribution.top_segments['bySavedMs']],
            ['BV1weekSaved1'],
        )
        self.assertEqual(len(contribution.calendar_weeks), 53)
        self.assertEqual(contribution.calendar_total, 6)
        self.assertEqual(contribution.calendar_active_days, 3)
        self.assertIn('2026-12-15 · 提交 2 个片段', contribution.calendar_today_detail)
        self.assertIn('当天全部片段被跳过 20 次', contribution.calendar_today_detail)
        self.assertIn('(今日截至当前)', contribution.calendar_today_detail)
        self.assertEqual(contribution.category_title, '近 7 日分类贡献')
        self.assertEqual(contribution.category_range, '2026-12-09 至 2026-12-15')
        self.assertEqual(
            [(row['label'], row['saved_ms'], row['skips']) for row in contribution.category_contributions],
            [('赞助/恰饭', 300000, 4), ('AIGC 内容', 180000, 3)],
        )
        self.assertEqual(len(contribution.trend_bars), 3)
        self.assertEqual(contribution.trend_bars[0]['tooltip'], '2026-12-13: 暂无数据')
        self.assertFalse(contribution.trend_bars[0]['has_data'])
        self.assertIn('节省 3 分钟', contribution.trend_bars[-1]['tooltip'])
        self.assertIn('(今日截至当前)', contribution.trend_bars[-1]['tooltip'])
        self.assertEqual(contribution.trend_total_saved, '1 小时')
        self.assertEqual(contribution.trend_total_skips, 30)
        self.assertTrue(contribution.trend_has_data)
        self.assertIn('贡献数据来自 contributionStats.', contribution.footnote)
        self.assertIn('近期排行与分类统计自 2026-12-09.', contribution.footnote)
        self.assertIn('提交按现有片段统计.', contribution.footnote)
        self.assertIn('数据更新于 2026-12-15 13:00 (Asia/Shanghai).', contribution.footnote)

    def test_fetch_user_leaves_contribution_absent_for_basic_payload(self):
        self.api.contribution_stats_error = None
        self.api.contribution_stats_result = make_contribution_stats([make_submission()])

        user = fetch_user(USER1, include_last_segment=True, client=self.api)

        self.assertEqual(len(user.recent_submissions), 1)
        self.assertIsNone(user.contribution)

    def test_fetch_user_filters_and_caps_extended_contribution_rows(self):
        self.api.contribution_stats_error = None
        raw = make_extended_contribution_stats()
        raw['topSegments'] = {
            'bySkips': [
                make_top_segment(
                    f'{index:08d}-1111-4111-8111-111111111111',
                    f'BV1cap{index:06d}',
                    skips=index,
                )
                for index in range(12)
            ] + [
                make_top_segment('bad-1', 'BV1/evil'),
                {'uuid': 'missing-video'},
            ],
            'bySavedMs': 'invalid',
        }
        raw['categories'] = [
            {'category': 'sponsor', 'date': '2026-12-14', 'savedMs': 60000, 'skips': 1},
            {'category': 'aigc_overall', 'date': 'bad', 'savedMs': 90000, 'skips': 2},
            {'category': '', 'date': '2026-12-14', 'savedMs': 90000, 'skips': 2},
            {'category': 'intro', 'date': '2026-12-14', 'savedMs': 0, 'skips': 0},
        ]
        raw['impact'] = [
            {'date': '2026-12-14', 'savedMs': 0, 'skips': 1, 'status': 'complete'},
            {'date': '2026-12-15', 'savedMs': None, 'skips': None, 'status': 'partial'},
            {'date': 'bad-date', 'savedMs': 1, 'skips': 1, 'status': 'complete'},
        ]
        self.api.contribution_stats_result = raw

        user = fetch_user(USER1, include_last_segment=True, client=self.api)

        contribution = user.contribution
        self.assertEqual(len(contribution.top_segments['bySkips']), 10)
        self.assertNotIn('bySavedMs', contribution.top_segments)
        labels = {row['label'] for row in contribution.category_contributions}
        self.assertEqual(labels, {'赞助/恰饭', 'AIGC 内容'})
        self.assertEqual(contribution.category_contributions[0]['saved_ms'], 90000)
        self.assertEqual(len(contribution.trend_bars), 2)
        self.assertEqual(contribution.trend_bars[0]['height_pct'], 5)
        self.assertFalse(contribution.trend_bars[1]['has_data'])
        self.assertTrue(contribution.trend_has_data)

    def test_fetch_user_without_last_segment_does_not_call_contribution_stats(self):
        fetch_user(USER1, client=self.api)

        self.assertEqual(self.api.contribution_stats_calls, [])
        self.assertEqual(self.api.segment_info_calls, [])

    def test_overview_stats_use_overview_api_first(self):
        tiles, error = fetch_overview_stats(client=self.api)

        self.assertIsNone(error)
        self.assertEqual([tile['label'] for tile in tiles], [
            '累计跳过', '累计提交', '贡献用户', '覆盖视频', '累计节省',
        ])
        self.assertEqual(tiles[0]['value'], '654,321 次')
        self.assertEqual(tiles[-1]['value'], '2.00 天')
        self.assertEqual(self.api.overview_calls, [True])
        self.assertEqual(self.api.total_stats_calls, [])
        self.assertEqual(self.api.days_saved_calls, [])
        self.assertEqual(self.api.community_stats_calls, [])

    def test_overview_stats_fall_back_to_minutes_when_days_endpoint_fails(self):
        self.api.overview_error = SponsorBlockApiNotFound('overview missing', status_code=404)
        self.api.total_stats_error = None
        self.api.total_stats_result['minutesSaved'] = 2880
        self.api.days_saved_error = SponsorBlockApiUnavailable('days down')

        tiles, error = fetch_overview_stats(client=self.api)

        self.assertEqual(error, '部分平台统计暂时无法从 SponsorBlock API 获取.')
        by_label = {tile['label']: tile['value'] for tile in tiles}
        self.assertEqual(by_label['累计节省'], '2.00 天')
        self.assertEqual(self.api.total_stats_calls, [True])

    def test_overview_stats_ignore_missing_values(self):
        self.api.overview_error = SponsorBlockApiNotFound('overview missing', status_code=404)
        self.api.total_stats_error = None
        self.api.total_stats_result = {'viewCount': 5}
        self.api.days_saved_error = SponsorBlockApiUnavailable('days down')

        tiles, error = fetch_overview_stats(client=self.api)

        self.assertEqual(error, '部分平台统计暂时无法从 SponsorBlock API 获取.')
        self.assertEqual([tile['label'] for tile in tiles], ['累计跳过'])
        self.assertEqual(tiles[0]['value'], '5 次')

    def test_overview_stats_fall_back_to_community_stats(self):
        self.api.overview_error = SponsorBlockApiNotFound('overview missing', status_code=404)
        self.api.total_stats_error = SponsorBlockApiNotFound('legacy total missing', status_code=404)
        self.api.days_saved_error = SponsorBlockApiNotFound('legacy days missing', status_code=404)
        self.api.community_stats_error = None

        tiles, error = fetch_overview_stats(client=self.api)

        self.assertIsNone(error)
        by_label = {tile['label']: tile['value'] for tile in tiles}
        self.assertEqual(by_label, {
            '今日共省': '1.00 天',
            '今日跳过': '12,345 次',
            '今日贡献者': '678 人',
        })
        self.assertEqual(self.api.community_stats_calls, [True])

    def test_overview_stats_do_not_call_community_stats_when_legacy_works(self):
        self.api.overview_error = SponsorBlockApiNotFound('overview missing', status_code=404)
        self.api.total_stats_error = None
        self.api.days_saved_error = None

        tiles, error = fetch_overview_stats(client=self.api)

        self.assertIsNone(error)
        self.assertEqual(self.api.community_stats_calls, [])
        self.assertEqual(self.api.overview_calls, [True])
        self.assertEqual(self.api.total_stats_calls, [True])
        self.assertEqual(self.api.days_saved_calls, [True])

    def test_friendly_api_error_mentions_status(self):
        self.assertIn('HTTP 429', friendly_api_error(
            SponsorBlockApiUnavailable('rate limited', status_code=429)
        ))
        self.assertIn('无法连接', friendly_api_error(SponsorBlockApiUnavailable('offline')))


class PlayerSegmentTests(SimpleTestCase):
    def _segment(self, uuid, start=10.0, end=20.0, **overrides):
        return parse_search_segment(make_search_segment(uuid, startTime=start, endTime=end, **overrides))

    def test_build_player_segments_keeps_only_active_skippable_segments(self):
        active_unknown = self._segment(UUID1, 20.0, 25.5)
        active_skip = self._segment(UUID2, 5.0, 9.25)
        active_skip.active_in_skip = True
        muted = self._segment('3' * 8 + '-3333-4333-8333-' + '3' * 12, 1.0, 2.0, actionType='mute')
        muted.active_in_skip = True
        full = self._segment('4' * 8 + '-4444-4444-8444-' + '4' * 12, 1.0, 2.0, actionType='full')
        full.active_in_skip = True
        inactive = self._segment('5' * 8 + '-5555-4555-8555-' + '5' * 12, 1.0, 2.0)
        inactive.active_in_skip = False
        hidden = self._segment('6' * 8 + '-6666-4666-8666-' + '6' * 12, 1.0, 2.0, hidden=1)
        hidden.active_in_skip = True
        empty = self._segment('7' * 8 + '-7777-4777-8777-' + '7' * 12, 1.0, 1.0)
        empty.active_in_skip = True
        legacy = self._segment('8' * 8 + '-8888-4888-8888-' + '8' * 12, -1.0, 2.0, actionType='')
        legacy.active_in_skip = True
        duplicate = self._segment(UUID2, 6.0, 7.0)
        duplicate.active_in_skip = True

        result = build_player_segments([
            active_unknown, muted, active_skip, full, inactive,
            hidden, empty, legacy, duplicate,
        ])

        self.assertEqual(result, [
            {'u': '8' * 8 + '-8888-4888-8888-' + '8' * 12, 's': 0.0, 'e': 2.0},
            {'u': UUID2, 's': 5.0, 'e': 9.25},
            {'u': UUID1, 's': 20.0, 'e': 25.5},
        ])

    def test_build_player_segments_handles_missing_fields_safely(self):
        segment = self._segment('', 12.5, 25.0)
        segment.uuid = ''
        result = build_player_segments([segment])
        self.assertEqual(result, [{'u': 'seg-0', 's': 12.5, 'e': 25.0}])


class _FakeBiliResponse:
    def __init__(self, body=b'{"code":0}', status=200, content_type='application/json; charset=utf-8'):
        self._body = body
        self.status = status
        self.headers = {'Content-Type': content_type}

    def read(self, size=-1):
        if size is None or size < 0:
            data, self._body = self._body, b''
            return data
        data, self._body = self._body[:size], self._body[size:]
        return data

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


class BiliPlayerProxyTests(SimpleTestCase):
    def test_normalize_bili_api_path_accepts_only_player_api_prefixes(self):
        self.assertEqual(normalize_bili_api_path('x/player/wbi/playurl'), 'x/player/wbi/playurl')
        self.assertEqual(
            normalize_bili_api_path('bapis/bilibili.api.ticket.v1.Ticket/GenWebTicket'),
            'bapis/bilibili.api.ticket.v1.Ticket/GenWebTicket',
        )
        for value in [
            '', 'favicon.ico', 'x/../secret', 'x//secret', 'x/a\\b', 'x/a b',
            'https://api.bilibili.com/x/player/wbi/playurl', 'x/%2e%2e/y',
            'x/' + 'a' * 600, '/x/player/wbi/playurl', 'api.bilibili.com/x/y',
        ]:
            with self.subTest(value=value):
                self.assertIsNone(normalize_bili_api_path(value))

    def test_build_bili_api_url_forwards_query_and_rejects_bad_input(self):
        self.assertEqual(
            build_bili_api_url('x/player/wbi/playurl', '?bvid=BV1e9mSzKEzY&cid=1'),
            'https://api.bilibili.com/x/player/wbi/playurl?bvid=BV1e9mSzKEzY&cid=1',
        )
        self.assertEqual(
            build_bili_api_url('x/player/wbi/playurl', ''),
            'https://api.bilibili.com/x/player/wbi/playurl',
        )
        self.assertIsNone(build_bili_api_url('favicon.ico', 'a=1'))
        self.assertIsNone(build_bili_api_url('x/player/wbi/playurl', 'a=' + 'b' * 9000))

    def test_fetch_bili_api_sets_player_origin_headers(self):
        fake = _FakeBiliResponse(b'{"code":0}', status=200)
        with patch('browser.bili_player.urlopen', return_value=fake) as mocked:
            result = fetch_bili_api('x/player/wbi/playurl', 'bvid=BV1e9mSzKEzY', timeout=7)

        self.assertEqual(result, (200, 'application/json; charset=utf-8', b'{"code":0}'))
        request = mocked.call_args.args[0]
        headers = {key.lower(): value for key, value in request.header_items()}
        self.assertEqual(request.full_url, 'https://api.bilibili.com/x/player/wbi/playurl?bvid=BV1e9mSzKEzY')
        self.assertEqual(headers['origin'], 'https://player.bilibili.com')
        self.assertEqual(headers['referer'], 'https://player.bilibili.com/')
        self.assertEqual(headers['sec-fetch-site'], 'same-site')
        self.assertIn('Chrome/', headers['user-agent'])
        self.assertEqual(mocked.call_args.kwargs['timeout'], 7.0)

    def test_fetch_bili_api_passes_through_http_error(self):
        error = HTTPError(
            'https://api.bilibili.com/x/player/wbi/playurl',
            412,
            'Precondition Failed',
            {'Content-Type': 'text/html'},
            io.BytesIO(b'blocked'),
        )
        with patch('browser.bili_player.urlopen', side_effect=error):
            status, content_type, body = fetch_bili_api('x/player/wbi/playurl', 'bvid=x')
        self.assertEqual((status, content_type, body), (412, 'text/html', b'blocked'))

    def test_fetch_bili_api_wraps_transport_error(self):
        with patch('browser.bili_player.urlopen', side_effect=URLError('offline')):
            with self.assertRaises(BiliProxyError):
                fetch_bili_api('x/player/wbi/playurl', 'bvid=x')

    def test_fetch_bili_api_rejects_oversized_body(self):
        fake = _FakeBiliResponse(b'x' * (MAX_BODY_BYTES + 1))
        with patch('browser.bili_player.urlopen', return_value=fake):
            with self.assertRaises(BiliProxyError):
                fetch_bili_api('x/player/wbi/playurl', 'bvid=x')


class BiliPlayerProxyViewTests(SimpleTestCase):
    def test_proxy_forwards_query_and_sets_sandbox_cors_headers(self):
        fake = _FakeBiliResponse(b'{"code":0,"data":{}}')
        with patch('browser.bili_player.urlopen', return_value=fake) as mocked:
            response = self.client.get(
                '/__bili_api__/x/player/wbi/playurl?bvid=BV1e9mSzKEzY&cid=1',
                HTTP_ORIGIN='null',
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b'{"code":0,"data":{}}')
        self.assertTrue(response['Content-Type'].startswith('application/json'))
        self.assertEqual(response['Access-Control-Allow-Origin'], 'null')
        self.assertEqual(response['Access-Control-Allow-Credentials'], 'true')
        self.assertEqual(response['Cache-Control'], 'no-store, private, max-age=0')
        self.assertEqual(response['X-Content-Type-Options'], 'nosniff')
        request = mocked.call_args.args[0]
        self.assertEqual(
            request.full_url,
            'https://api.bilibili.com/x/player/wbi/playurl?bvid=BV1e9mSzKEzY&cid=1',
        )

    def test_proxy_allows_sandboxed_null_origin_and_rejects_other_origins(self):
        fake = _FakeBiliResponse()
        with patch('browser.bili_player.urlopen', return_value=fake):
            sandboxed = self.client.get(
                '/__bili_api__/x/player/wbi/v2?aid=1',
                HTTP_ORIGIN='null',
            )
            foreign = self.client.get(
                '/__bili_api__/x/player/wbi/v2?aid=1',
                HTTP_ORIGIN='https://example.test',
            )
            direct = self.client.get('/__bili_api__/x/player/wbi/v2?aid=1')
        self.assertEqual(sandboxed['Access-Control-Allow-Origin'], 'null')
        self.assertEqual(sandboxed['Access-Control-Allow-Credentials'], 'true')
        self.assertNotIn('Access-Control-Allow-Origin', foreign)
        self.assertNotIn('Access-Control-Allow-Credentials', foreign)
        self.assertEqual(direct['Access-Control-Allow-Origin'], '*')

    def test_proxy_rejects_invalid_paths_without_calling_upstream(self):
        with patch('browser.bili_player.urlopen') as mocked:
            response = self.client.get('/__bili_api__/favicon.ico', HTTP_ORIGIN='null')
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response['Access-Control-Allow-Origin'], 'null')
        self.assertEqual(response.json()['code'], -404)
        mocked.assert_not_called()

    def test_proxy_passes_through_upstream_http_errors(self):
        error = HTTPError(
            'https://api.bilibili.com/x/player/wbi/playurl',
            412,
            'Precondition Failed',
            {'Content-Type': 'text/html'},
            io.BytesIO(b'blocked'),
        )
        with patch('browser.bili_player.urlopen', side_effect=error):
            response = self.client.get('/__bili_api__/x/player/wbi/playurl?bvid=x', HTTP_ORIGIN='null')
        self.assertEqual(response.status_code, 412)
        self.assertEqual(response.content, b'blocked')
        self.assertEqual(response['Access-Control-Allow-Origin'], 'null')

    def test_proxy_returns_502_when_upstream_is_unreachable(self):
        with patch('browser.bili_player.urlopen', side_effect=URLError('offline')):
            response = self.client.get('/__bili_api__/x/player/wbi/playurl?bvid=x', HTTP_ORIGIN='null')
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response['Access-Control-Allow-Origin'], 'null')
        self.assertEqual(response.json()['code'], -502)

    def test_proxy_is_get_only(self):
        with patch('browser.bili_player.urlopen') as mocked:
            response = self.client.post('/__bili_api__/x/player/wbi/playurl', {'a': '1'})
        self.assertEqual(response.status_code, 405)
        mocked.assert_not_called()


@override_settings(CACHES=TEST_CACHES, BSB_API_BASE_URL='https://api.example.test/api')
class BrowserViewTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.api = FakeApiClient()
        self.get_client_patcher = patch('browser.views.get_client', return_value=self.api)
        self.get_client_mock = self.get_client_patcher.start()
        self.addCleanup(self.get_client_patcher.stop)
        self.video_url = f'/video/{BVID}/'
        self.uuid_url = f'/uuid/{UUID1}/'
        self.user_url = f'/userid/{USER1}/'

    # -- home ---------------------------------------------------------

    def test_home_renders_search_and_overview_stats(self):
        response = self.client.get('/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '快速检索')
        self.assertContains(response, '平台概览')
        self.assertContains(response, '累计跳过')
        self.assertContains(response, '654,321 次')
        self.assertContains(response, '123,456 个片段')
        self.assertContains(response, '5,432 人')
        self.assertContains(response, '9,876 个')
        self.assertContains(response, '2.00 天')
        self.assertContains(response, '今日提交')
        self.assertContains(response, '200 个片段')
        self.assertContains(response, 'https://api.example.test/api')
        self.assertContains(response, '数据通过 SponsorBlock 兼容 API 按需获取')
        self.assertNotContains(response, '数据更新时间')
        self.assertEqual(self.api.overview_calls, [True])
        self.assertEqual(self.api.total_stats_calls, [])
        self.assertEqual(self.api.days_saved_calls, [])
        self.assertEqual(self.api.community_stats_calls, [])

    def test_home_has_no_top_hero_and_uses_new_brand(self):
        response = self.client.get('/')

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'home-hero')
        self.assertNotContains(response, '查片段')
        self.assertNotContains(response, 'BSB Browser')
        self.assertNotContains(response, '网页版')
        self.assertContains(response, '快速检索')
        self.assertContains(response, 'BFD Browser')
        self.assertContains(response, '我将闪电般空降')
        self.assertContains(response, '我将闪电般空降 · 片段查看器')

    def test_home_stats_failure_still_renders(self):
        self.api.overview_error = SponsorBlockApiUnavailable('down', status_code=503)
        self.api.total_stats_error = SponsorBlockApiUnavailable('down', status_code=503)
        self.api.days_saved_error = SponsorBlockApiUnavailable('down', status_code=503)

        response = self.client.get('/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '快速检索')
        self.assertContains(response, '部分平台统计暂时无法从 SponsorBlock API 获取.')
        self.assertNotContains(response, '累计跳过')
        self.assertEqual(self.api.overview_calls, [True])
        self.assertEqual(self.api.total_stats_calls, [True])
        self.assertEqual(self.api.days_saved_calls, [True])
        self.assertEqual(self.api.community_stats_calls, [True])

    def test_home_stats_fall_back_to_community_stats(self):
        self.api.overview_error = SponsorBlockApiNotFound('gone', status_code=404)
        self.api.total_stats_error = SponsorBlockApiNotFound('gone', status_code=404)
        self.api.days_saved_error = SponsorBlockApiNotFound('gone', status_code=404)
        self.api.community_stats_error = None

        response = self.client.get('/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '今日共省')
        self.assertContains(response, '1.00 天')
        self.assertContains(response, '12,345 次')
        self.assertContains(response, '678 人')
        self.assertNotContains(response, '部分平台统计暂时无法从 SponsorBlock API 获取.')
        self.assertEqual(self.api.community_stats_calls, [True])

    def test_home_stats_fall_back_to_legacy_when_overview_unavailable(self):
        self.api.overview_error = SponsorBlockApiNotFound('gone', status_code=404)
        self.api.total_stats_error = None
        self.api.days_saved_error = None
        self.api.community_stats_error = None
        self.api.leaderboard_error = None

        response = self.client.get('/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '2,000,000 次')
        self.assertContains(response, '12,345 人')
        self.assertContains(response, '1,000 人')
        self.assertContains(response, '12,345.67 天')
        self.assertContains(response, '今日共省')
        self.assertContains(response, '1.00 天')
        self.assertContains(response, '今日跳过')
        self.assertContains(response, '今日贡献者')
        self.assertNotContains(response, '部分平台统计暂时无法从 SponsorBlock API 获取.')
        self.assertEqual(self.api.overview_calls, [True])
        self.assertEqual(self.api.total_stats_calls, [True])
        self.assertEqual(self.api.days_saved_calls, [True])
        self.assertEqual(self.api.community_stats_calls, [True])

    def test_home_prefers_overview_api_and_renders_leaderboard(self):
        self.api.overview_error = None
        self.api.community_stats_error = None
        self.api.leaderboard_error = None

        response = self.client.get('/?rank_sort=skips')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '654,321 次')
        self.assertContains(response, '9,876 个')
        self.assertContains(response, '2.00 天')
        self.assertContains(response, '今日数据')
        self.assertContains(response, '今日提交')
        self.assertContains(response, '200 个片段')
        self.assertContains(response, '累计片段分类')
        self.assertContains(response, 'AIGC 内容')
        self.assertContains(response, '近 7 日趋势')
        self.assertContains(response, '2026-12-15')
        self.assertContains(response, '贡献排行榜')
        self.assertContains(response, '榜一大佬')
        self.assertContains(response, f'/userid/{USER1}/')
        self.assertEqual(self.api.overview_calls, [True])
        self.assertEqual(self.api.total_stats_calls, [])
        self.assertEqual(self.api.days_saved_calls, [])
        self.assertEqual(self.api.community_stats_calls, [])
        self.assertEqual(self.api.leaderboard_calls, [
            {'sort': 'skips', 'page': 1, 'limit': 10, 'category': None},
        ])

    def test_home_invalid_rank_sort_defaults_to_submissions(self):
        self.api.leaderboard_error = None

        response = self.client.get('/?rank_sort=invalid&rank_page=2')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '第 1 / 3 页')
        self.assertContains(response, '共 25 位')
        self.assertContains(response, '?rank_sort=submissions&rank_page=2')
        self.assertEqual(self.api.leaderboard_calls, [
            {'sort': 'submissions', 'page': 2, 'limit': 10, 'category': None},
        ])

    def test_home_leaderboard_pagination_has_page_input_and_formatted_summary(self):
        self.api.leaderboard_error = None
        self.api.leaderboard_result['pagination'].update({
            'page': 2,
            'total': 12345,
            'totalPages': 1235,
        })

        response = self.client.get('/?rank_sort=skips&rank_page=2')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '共 12,345 位贡献者')
        self.assertContains(response, '第 2 / 1235 页 · 共 12,345 位')
        self.assertContains(response, 'id="leaderboardPageInput"')
        self.assertContains(response, 'name="rank_page"')
        self.assertContains(response, 'type="text" inputmode="numeric" pattern="[0-9]*"')
        self.assertContains(response, 'data-max-pages="1235" data-current-page="2" value="2"')
        self.assertContains(response, 'name="rank_sort" value="skips"')
        self.assertContains(response, 'href="?rank_sort=skips&rank_page=1"')
        self.assertContains(response, 'href="?rank_sort=skips&rank_page=3"')
        self.assertContains(response, 'page-jump-control')
        self.assertNotContains(response, 'pagination-jump')
        self.assertNotContains(response, 'page-jump-btn')
        self.assertNotContains(response, '跳至')

    def test_home_leaderboard_out_of_range_page_clamps_to_last_page(self):
        self.api.leaderboard_error = None
        self.api.leaderboard_max_page = 3

        response = self.client.get('/?rank_sort=submissions&rank_page=999')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '第 3 / 3 页 · 共 25 位')
        self.assertContains(response, 'data-max-pages="3" data-current-page="3" value="3"')
        self.assertEqual(self.api.leaderboard_calls, [
            {'sort': 'submissions', 'page': 999, 'limit': 10, 'category': None},
            {'sort': 'submissions', 'page': 1, 'limit': 10, 'category': None},
            {'sort': 'submissions', 'page': 3, 'limit': 10, 'category': None},
        ])

    def test_home_leaderboard_invalid_page_defaults_to_first_page(self):
        self.api.leaderboard_error = None

        response = self.client.get('/?rank_page=abc')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '第 1 / 3 页 · 共 25 位')
        self.assertEqual(self.api.leaderboard_calls, [
            {'sort': 'submissions', 'page': 1, 'limit': 10, 'category': None},
        ])

    def test_home_leaderboard_category_filter_passes_category_and_renders_chips(self):
        self.api.leaderboard_error = None

        response = self.client.get('/?rank_sort=skips&rank_category=sponsor')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-rank-category="sponsor"')
        self.assertContains(response, 'class="rank-category-chip is-active" data-rank-category="sponsor"')
        self.assertContains(response, 'href="?rank_sort=submissions&rank_category=sponsor"')
        self.assertContains(response, 'href="?rank_sort=skips"')
        self.assertContains(response, 'href="?rank_sort=skips&rank_category=sponsor&rank_page=2"')
        self.assertContains(response, 'name="rank_category" value="sponsor"')
        self.assertContains(response, '全部类别')
        self.assertEqual(self.api.leaderboard_calls, [
            {'sort': 'skips', 'page': 1, 'limit': 10, 'category': 'sponsor'},
        ])

    def test_home_leaderboard_category_preserved_across_pages(self):
        self.api.leaderboard_error = None
        self.api.leaderboard_result['pagination'].update({
            'page': 2,
            'total': 25,
            'totalPages': 3,
        })

        response = self.client.get('/?rank_sort=skips&rank_category=sponsor&rank_page=2')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '第 2 / 3 页 · 共 25 位')
        self.assertContains(response, 'href="?rank_sort=skips&rank_category=sponsor&rank_page=1"')
        self.assertContains(response, 'href="?rank_sort=skips&rank_category=sponsor&rank_page=3"')
        self.assertContains(response, 'href="?rank_sort=saved&rank_category=sponsor"')
        self.assertContains(response, 'name="rank_category" value="sponsor"')
        self.assertContains(response, "categoryInput && categoryInput.value) params.set('rank_category', categoryInput.value)")
        self.assertEqual(self.api.leaderboard_calls, [
            {'sort': 'skips', 'page': 2, 'limit': 10, 'category': 'sponsor'},
        ])

    def test_home_leaderboard_aigc_filter_uses_overall_api_category(self):
        self.api.leaderboard_error = None

        response = self.client.get('/?rank_sort=submissions&rank_category=aigc')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="rank-category-chip is-active" data-rank-category="aigc"')
        self.assertContains(response, 'title="AIGC 内容按整体类别 (aigc_overall) 统计"')
        self.assertContains(response, 'href="?rank_sort=submissions&rank_category=aigc"')
        self.assertEqual(self.api.leaderboard_calls, [
            {'sort': 'submissions', 'page': 1, 'limit': 10, 'category': 'aigc_overall'},
        ])

    def test_home_leaderboard_invalid_category_defaults_to_all(self):
        self.api.leaderboard_error = None

        response = self.client.get('/?rank_sort=skips&rank_category=bogus')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="rank-category-chip is-active" data-rank-category=""')
        self.assertNotContains(response, 'rank_category=bogus')
        self.assertNotContains(response, 'type="hidden" name="rank_category"')
        self.assertEqual(self.api.leaderboard_calls, [
            {'sort': 'skips', 'page': 1, 'limit': 10, 'category': None},
        ])

    def test_home_leaderboard_out_of_range_page_retries_keep_category(self):
        self.api.leaderboard_error = None
        self.api.leaderboard_max_page = 3

        response = self.client.get('/?rank_sort=skips&rank_category=intro&rank_page=999')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '第 3 / 3 页 · 共 25 位')
        self.assertContains(response, 'href="?rank_sort=skips&rank_category=intro&rank_page=2"')
        self.assertEqual(self.api.leaderboard_calls, [
            {'sort': 'skips', 'page': 999, 'limit': 10, 'category': 'intro'},
            {'sort': 'skips', 'page': 1, 'limit': 10, 'category': 'intro'},
            {'sort': 'skips', 'page': 3, 'limit': 10, 'category': 'intro'},
        ])

    def test_home_redirects_video_ids_and_urls(self):
        for value in (BVID, f'https://www.bilibili.com/video/{BVID}/?p=2'):
            with self.subTest(value=value):
                response = self.client.get('/', {'videoid': value})
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response['Location'], self.video_url)
        self.assertEqual(self.api.search_calls, [])

    def test_home_redirects_other_search_types(self):
        cases = (
            ({'username': 'tester'}, '/username/tester/'),
            ({'userid': USER1}, self.user_url),
            ({'uuid': UUID1}, self.uuid_url),
        )
        for params, expected in cases:
            with self.subTest(expected=expected):
                response = self.client.get('/', params)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(unquote(response['Location']), expected)

    def test_home_redirects_unicode_username_with_slashes(self):
        username = '测试 用户/abc'

        response = self.client.get('/', {'username': username})

        self.assertEqual(response.status_code, 302)
        self.assertEqual(unquote(urlsplit(response['Location']).path), f'/username/{username}/')

    def test_home_redirects_ids_with_slashes_locally(self):
        cases = (
            ({'userid': '//evil.com'}, '/userid///evil.com/'),
            ({'userid': 'a/b'}, '/userid/a/b/'),
            ({'uuid': 'a/b'}, '/uuid/a/b/'),
        )
        for params, expected in cases:
            with self.subTest(expected=expected):
                response = self.client.get('/', params)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(unquote(urlsplit(response['Location']).path), expected)
                self.assertTrue(response['Location'].startswith('/'))

    def test_search_segment_non_finite_numbers_use_defaults(self):
        segment = parse_search_segment(
            {
                'UUID': UUID1,
                'votes': float('inf'),
                'views': float('nan'),
                'startTime': float('inf'),
                'endTime': float('-inf'),
            },
            BVID,
        )

        self.assertEqual(segment.votes, 0)
        self.assertEqual(segment.views, 0)
        self.assertEqual(segment.start_time, 0.0)
        self.assertEqual(segment.end_time, 0.0)

    def test_home_invalid_video_link_shows_error(self):
        response = self.client.get('/', {'videoid': 'not-a-video'})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '无法从输入中识别视频 ID')
        self.assertEqual(self.api.search_calls, [])

    # -- video --------------------------------------------------------

    def test_video_page_renders_segment_table_and_locks(self):
        self.api.search_result = make_search_payload(count=2)
        response = self.client.get(self.video_url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, BVID)
        self.assertContains(response, UUID1)
        self.assertContains(response, '测试用户')
        self.assertContains(response, '赞助/恰饭')
        self.assertContains(response, '⏭️')
        self.assertContains(response, '00:12.500')
        self.assertContains(response, '00:25.000')
        self.assertContains(response, '2023-11-15 06:13:20')
        self.assertContains(response, '第 1 / 1 页')
        self.assertContains(response, '共 2 条结果')
        self.assertContains(response, '提交用户数')
        self.assertContains(response, '被隐藏的片段')
        self.assertContains(response, '被固定的片段')
        self.assertNotContains(response, '隐藏详情')
        self.assertNotContains(response, '固定详情')
        self.assertEqual(response.context['contributor_count'], 2)
        self.assertEqual(response.context['hidden_count'], 1)
        self.assertEqual(response.context['locked_count'], 1)
        self.assertNotContains(response, '当前视频还没有片段数据')

        self.assertEqual(self.api.search_calls, [
            {'video_id': BVID, 'page': 0, 'kwargs': DEFAULT_SEARCH_KWARGS},
        ])
        lock_actions = sorted(tuple(call['action_types']) for call in self.api.lock_calls)
        self.assertEqual(lock_actions, [('full',), ('mute',), ('skip',)])
        self.assertEqual(set(self.api.user_info_calls), {USER1, USER2})

    def test_video_page_falls_back_to_user_id_when_no_custom_username(self):
        self.api.user_infos[USER2] = make_user_info(USER2, user_name=USER2, vip=0)

        response = self.client.get(self.video_url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '<th scope="col">用户名/ID</th>', html=True)
        self.assertContains(response, f'<textarea class="form-control userid" name="UserID" readonly aria-label="用户 ID">{USER2}</textarea>', html=True)
        self.assertContains(response, f'href="{reverse("userid", args=[USER2])}"')
        self.assertContains(response, f'data-value="{USER2}"')

    def test_video_page_marks_segments_missing_from_skip_segments_as_hidden(self):
        self.api.skip_segments_error = None
        self.api.skip_segments_result = [{'UUID': UUID1}]
        self.api.search_result['segments'][1]['hidden'] = 0

        response = self.client.get(self.video_url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '未在 skipSegments 中返回 (已隐藏或未生效)')
        segments = response.context['segments']
        self.assertTrue(segments[0].active_in_skip)
        self.assertFalse(segments[1].active_in_skip)
        self.assertEqual(segments[0].hidden_display, '—')
        self.assertEqual(segments[1].hidden_display, '✅')
        self.assertEqual(response.context['hidden_count'], 1)
        self.assertEqual(response.context['hidden_flag_count'], 0)
        self.assertEqual(response.context['missing_from_skip_count'], 1)

    def test_video_page_configures_player_skip_segments(self):
        self.api.skip_segments_error = None
        self.api.skip_segments_result = [{'UUID': UUID1}, {'UUID': UUID2}]
        self.api.search_result = make_search_payload(segments=[
            make_search_segment(UUID1, startTime=12.5, endTime=25.0),
            make_search_segment(UUID2, startTime=50.0, endTime=60.0, actionType='mute'),
            make_search_segment('3' * 8 + '-3333-4333-8333-' + '3' * 12, startTime=30.0, endTime=40.0),
        ], count=3)

        response = self.client.get(self.video_url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['player_segments'], [{'u': UUID1, 's': 12.5, 'e': 25.0}])
        self.assertContains(response, 'data-player-shell')
        self.assertContains(response, f'data-video-id="{BVID}"')
        self.assertContains(response, 'data-player-proxy="/__bili_api__/x"')
        self.assertContains(response, 'player-skip.js')
        self.assertContains(response, 'playerSegments')
        self.assertContains(response, '自动跳过片段')
        self.assertContains(response, '实验性')

    def test_video_page_player_segments_use_all_segments_when_filters_active(self):
        skip_item = make_search_segment(UUID1, startTime=12.5, endTime=25.0, actionType='skip')
        mute_item = make_search_segment(UUID2, startTime=30.0, endTime=40.0, actionType='mute')

        def handler(video_id, page, kwargs):
            source = [mute_item] if kwargs.get('action_types') == ['mute'] else [skip_item, mute_item]
            return make_search_payload(segments=source if page == 0 else [], count=len(source), page=page)

        self.api.search_segments_handler = handler
        response = self.client.get(self.video_url + '?actionType=mute')

        self.assertEqual(response.status_code, 200)
        self.assertEqual([seg.uuid for seg in response.context['segments']], [UUID2])
        self.assertEqual(response.context['player_segments'], [{'u': UUID1, 's': 12.5, 'e': 25.0}])

    def test_uuid_page_configures_player_skip_segments(self):
        self.api.skip_segments_error = None
        self.api.skip_segments_result = [{'UUID': UUID1}]

        response = self.client.get(self.uuid_url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['player_segments'], [{'u': UUID1, 's': 12.5, 'e': 25.0}])
        self.assertContains(response, 'data-player-shell')
        self.assertContains(response, f'data-video-id="{BVID}"')
        self.assertContains(response, 'playerSegments')

    def test_video_unfiltered_page_two_reuses_page_count(self):
        items = [
            make_search_segment(f'00000000-0000-4000-8000-{index:012d}', USER1, startTime=float(index))
            for index in range(25)
        ]

        def handler(video_id, page, kwargs):
            start = page * 10
            return make_search_payload(segments=items[start:start + 10], count=25, page=page)

        self.api.search_segments_handler = handler
        response = self.client.get(self.video_url + '?page=2')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_submissions'], 25)
        self.assertContains(response, '第 2 / 3 页')
        self.assertContains(response, '共 25 条结果')
        self.assertEqual([call['page'] for call in self.api.search_calls], [0, 1, 2])

    def test_video_filters_and_pagination_are_forwarded_and_preserved(self):
        filtered_items = [
            make_search_segment(f'11111111-0000-4000-8000-{index:012d}', USER2, startTime=float(index))
            for index in range(11)
        ]
        all_items = [
            make_search_segment(f'22222222-0000-4000-8000-{index:012d}', USER1, startTime=float(index))
            for index in range(30)
        ]

        def handler(video_id, page, kwargs):
            source = filtered_items if kwargs.get('categories') else all_items
            start = page * 10
            return make_search_payload(segments=source[start:start + 10], count=len(source), page=page)

        self.api.search_segments_handler = handler
        response = self.client.get(
            self.video_url
            + '?minVotes=2&category=sponsor&category=intro&actionType=skip&locked=true&page=2'
        )
        self.assertEqual(response.status_code, 200)

        self.assertEqual(self.api.search_calls[0]['page'], 0)
        self.assertEqual(self.api.search_calls[0]['kwargs'], {
            'categories': ['sponsor', 'intro'],
            'action_types': ['skip'],
            'min_votes': 2,
            'locked': True,
        })
        self.assertEqual(self.api.search_calls[-1]['kwargs'], DEFAULT_SEARCH_KWARGS)
        self.assertContains(response, '第 2 / 2 页')
        self.assertContains(response, '共 11 条结果')
        self.assertContains(response, '<input type="checkbox" name="category" value="sponsor" checked>', html=True)
        self.assertContains(response, '<input type="checkbox" name="category" value="intro" checked>', html=True)
        self.assertContains(response, '<input type="checkbox" name="actionType" value="skip" checked>', html=True)
        self.assertEqual(response.content.decode().count('name="category"'), len(CATEGORY_CHOICES))
        self.assertEqual(response.content.decode().count('name="actionType"'), len(ACTION_TYPE_CHOICES))
        self.assertNotContains(response, '<select name="category"')
        self.assertNotContains(response, '<select name="actionType"')
        self.assertContains(response, '<option value="true" selected>包含</option>', count=1)
        content = html.unescape(response.content.decode())
        self.assertIn(
            'href="?minVotes=2&category=sponsor&category=intro&actionType=skip'
            '&locked=true&page=1"',
            content,
        )
        self.assertIn('30', content)

    def test_video_invalid_filter_value_is_reported(self):
        response = self.client.get(self.video_url + '?minVotes=abc')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '筛选参数无效: 票数下限必须是整数.')
        self.assertEqual(self.api.search_calls[0]['page'], 0)
        self.assertEqual(self.api.search_calls[0]['kwargs'], DEFAULT_SEARCH_KWARGS)

    def test_video_without_segments_renders_empty_state(self):
        self.api.search_error = SponsorBlockApiNotFound('missing', status_code=404)
        self.api.lock_error = SponsorBlockApiNotFound('no locks', status_code=404)

        response = self.client.get(self.video_url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '当前视频还没有片段数据')
        self.assertContains(response, '没有符合条件的片段')
        self.assertContains(response, '第 1 / 1 页')
        self.assertContains(response, '共 0 条结果')
        self.assertEqual(self.api.search_calls[0]['page'], 0)

    def test_video_page_renders_incomplete_row_without_crashing(self):
        self.api.search_segments_handler = lambda video_id, page, kwargs: make_search_payload(
            segments=[{}, make_search_segment()],
            count=2,
            page=page,
        )

        response = self.client.get(self.video_url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, UUID1)
        self.assertContains(response, '共 2 条结果')
        self.assertContains(response, '没有符合条件的片段', count=0)
        self.assertEqual(response.content.decode().count('class="form-control uuid"'), 1)

    def test_video_api_unavailable_returns_503_page(self):
        self.api.search_error = SponsorBlockApiUnavailable('down', status_code=503)

        response = self.client.get(self.video_url)

        self.assertEqual(response.status_code, 503)
        self.assertContains(response, '请求出错 (503)', status_code=503)
        self.assertContains(response, '无法从 SponsorBlock API 获取数据: API 暂时不可用 (HTTP 503).', status_code=503)

    @override_settings(DEBUG=False)
    def test_invalid_video_id_returns_404_without_api_call(self):
        response = self.client.get('/video/not-a-bvid/')

        self.assertEqual(response.status_code, 404)
        self.assertContains(
            response,
            '视频 ID 格式无效, 请检查输入的 BV 号或B站视频链接是否正确.',
            status_code=404,
        )
        self.assertContains(response, '未找到该视频', status_code=404)
        self.get_client_mock.assert_not_called()

    # -- uuid ---------------------------------------------------------

    def test_uuid_page_renders_segment_submitter_and_sibling_table(self):
        response = self.client.get(self.uuid_url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, UUID1)
        self.assertContains(response, BVID)
        self.assertContains(response, '片段信息')
        self.assertContains(response, '提交者')
        self.assertContains(response, 'Chrome/1.0')
        self.assertContains(response, '测试用户')
        self.assertContains(response, '00:12.500')
        self.assertContains(response, '10:00')
        self.assertNotContains(response, '条件筛选')
        self.assertNotContains(response, 'id="tableContainer"')
        self.assertEqual(self.api.segment_info_calls, [UUID1])
        self.assertIn(USER1, self.api.user_info_calls)

    def test_uuid_page_renders_when_submitter_lookup_fails(self):
        self.api.user_info_error = SponsorBlockApiUnavailable('down')

        response = self.client.get(self.uuid_url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '未获取到该用户的详细资料')
        self.assertContains(response, UUID1)
        self.assertContains(response, '提交者')

    @override_settings(DEBUG=False)
    def test_missing_segment_returns_404(self):
        self.api.segment_info_error = SponsorBlockApiNotFound('missing', status_code=404)

        response = self.client.get(self.uuid_url)

        self.assertEqual(response.status_code, 404)
        self.assertContains(response, '未找到该片段', status_code=404)
        self.assertContains(response, f'没有找到 UUID 为「{UUID1}」的片段', status_code=404)

    def test_uuid_page_incomplete_segment_info_returns_error_page(self):
        self.api.segment_infos[UUID1] = {'UUID': UUID1, 'videoID': BVID}

        response = self.client.get(self.uuid_url)

        self.assertEqual(response.status_code, 503)
        self.assertContains(response, '请求出错 (503)', status_code=503)

    def test_uuid_sibling_search_failure_returns_error_page(self):
        self.api.search_error = SponsorBlockApiUnavailable('down', status_code=503)

        response = self.client.get(self.uuid_url)

        self.assertEqual(response.status_code, 503)
        self.assertContains(response, '请求出错 (503)', status_code=503)

    # -- user id ------------------------------------------------------

    def test_user_page_renders_stats_breakdowns_warnings_and_last_segment(self):
        response = self.client.get(self.user_url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, USER1)
        self.assertContains(response, '测试用户')
        self.assertContains(response, '总提交')
        self.assertContains(response, '被隐藏')
        self.assertContains(response, '12.5 分钟')
        self.assertContains(response, '生效警告')
        self.assertContains(response, '警告原因')
        self.assertContains(response, '分类统计')
        self.assertContains(response, '赞助/恰饭')
        self.assertContains(response, '过场/开场动画')
        self.assertContains(response, 'unknown_key')
        self.assertContains(response, '操作类型统计')
        self.assertContains(response, '跳过')
        self.assertContains(response, '静音')
        self.assertContains(response, '最近提交的片段')
        self.assertContains(response, UUID1)
        self.assertEqual(len(self.api.user_stats_calls), 1)
        self.assertEqual(self.api.user_stats_calls[0]['public_user_id'], USER1)
        self.assertTrue(self.api.user_stats_calls[0]['fetch_category_stats'])
        self.assertTrue(self.api.user_stats_calls[0]['fetch_action_type_stats'])
        self.assertIn(UUID1, self.api.segment_info_calls)

    def test_user_page_renders_recent_submissions_from_contribution_stats(self):
        self.api.contribution_stats_error = None
        self.api.contribution_stats_result = make_contribution_stats([
            make_submission(UUID1, BVID, title='第一个视频', positive='false'),
            make_submission(
                UUID2,
                'BV1yy411c7mD',
                title='第二个视频',
                category='intro',
                actionType='mute',
                startTime=30.0,
                endTime=40.0,
                status='hidden',
                positive=True,
            ),
        ])

        response = self.client.get(self.user_url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '最近提交的片段')
        self.assertContains(response, '共 2 条')
        self.assertContains(response, '第一个视频')
        self.assertContains(response, '第二个视频')
        self.assertContains(response, UUID1)
        self.assertContains(response, UUID2)
        self.assertContains(response, '已隐藏')
        self.assertContains(response, '获得好评')
        self.assertContains(response, '非完整历史')
        self.assertNotContains(response, '票数 / 观看')
        self.assertEqual(self.api.contribution_stats_calls, [
            {'public_user_id': USER1, 'year': None},
        ])
        self.assertEqual(self.api.segment_info_calls, [])

    def test_user_page_falls_back_to_last_segment_when_recent_list_is_empty(self):
        self.api.contribution_stats_error = None
        self.api.contribution_stats_result = make_contribution_stats([])

        response = self.client.get(self.user_url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '最近提交的片段')
        self.assertContains(response, UUID1)
        self.assertContains(response, '票数 / 观看')
        self.assertNotContains(response, '非完整历史')
        self.assertEqual(self.api.segment_info_calls, [UUID1])

    def test_user_page_renders_extended_contribution_sections(self):
        self.api.contribution_stats_error = None
        self.api.contribution_stats_result = make_extended_contribution_stats()

        response = self.client.get(self.user_url)

        self.assertEqual(response.status_code, 200)
        for text in (
            '今日 +2 个片段',
            '今日 +3 分钟',
            '今日 +20 次',
            '获得好评',
            '3 个片段',
            '40 / 80 个跳过片段被使用',
            '贡献前 10 片段',
            '累计 · 按跳过次数排序',
            '累计跳过第一',
            'BV1lifeSkips1',
            'P2 · 00:10.000–00:20.000 · 赞助/恰饭',
            '提交日历',
            '2026 年 · 共 6 个片段 · 活跃 3 天',
            'data-date="2026-12-15"',
            '2026-12-15 · 提交 2 个片段',
            '当天全部片段被跳过 20 次',
            '节省 3 分钟',
            '今日截至当前',
            '近 7 日分类贡献',
            '2026-12-09 至 2026-12-15',
            'AIGC 内容',
            '赞助/恰饭',
            '近 90 天收获趋势',
            '2026-12-13 至 2026-12-15',
            '合计节省 1 小时',
            '被跳过 30 次',
            '2026-12-13: 暂无数据',
        ):
            self.assertContains(response, text)
        self.assertNotContains(response, '贡献概览')
        self.assertNotContains(response, '累计提交')
        self.assertNotContains(response, '累计节省')
        self.assertNotContains(response, '累计被跳过')
        self.assertNotContains(response, '贡献数据来自 contributionStats.')
        self.assertNotContains(response, '柱高表示每日节省时长')
        self.assertNotContains(response, '左右滑动日历查看全年')
        self.assertContains(response, '?rankRange=week&amp;rankSort=bySkips')
        self.assertContains(response, '?rankRange=lifetime&amp;rankSort=bySavedMs')
        self.assertContains(response, 'href="/video/BV1lifeSkips1/"')
        self.assertContains(response, f'href="/uuid/{"5" * 8}-5555-4555-8555-555555555555/"')
        self.assertContains(response, 'data-date=', count=365)
        self.assertContains(response, 'calendar-day level-4" data-calendar-day data-date="2026-12-14"')
        self.assertContains(response, 'calendar-day level-3 is-today is-selected')
        self.assertContains(response, 'calendar-day level-2" data-calendar-day data-date="2026-12-01"')
        self.assertContains(response, 'class="trend-bar is-empty"')
        self.assertContains(response, 'class="trend-bar is-today"')
        self.assertEqual(self.api.contribution_stats_calls, [
            {'public_user_id': USER1, 'year': None},
        ])
        self.assertEqual(self.api.segment_info_calls, [])

    def test_user_page_top_segments_controls_select_range_and_sort(self):
        self.api.contribution_stats_error = None
        self.api.contribution_stats_result = make_extended_contribution_stats()

        response = self.client.get(self.user_url + '?rankRange=week&rankSort=bySkips')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '近 7 日 · 按跳过次数排序')
        self.assertContains(response, '近 7 日跳过第一')
        self.assertContains(response, 'BV1weekSkips1')
        self.assertContains(response, 'AIGC 内容')
        self.assertNotContains(response, 'BV1lifeSkips1')
        self.assertContains(response, '?rankRange=week&amp;rankSort=bySavedMs')

        response = self.client.get(self.user_url + '?rankRange=week&rankSort=bySavedMs')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '近 7 日 · 按节省时长排序')
        self.assertContains(response, '近 7 日节省第一')
        self.assertContains(response, 'BV1weekSaved1')
        self.assertContains(response, '1 小时')
        self.assertNotContains(response, 'BV1weekSkips1')

    def test_user_page_top_segments_invalid_controls_fall_back_to_default(self):
        self.api.contribution_stats_error = None
        self.api.contribution_stats_result = make_extended_contribution_stats()

        response = self.client.get(self.user_url + '?rankRange=year&rankSort=bad')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '累计 · 按跳过次数排序')
        self.assertContains(response, 'BV1lifeSkips1')

    def test_user_page_extended_sections_allow_empty_rankings(self):
        self.api.contribution_stats_error = None
        raw = make_extended_contribution_stats()
        raw['topSegments'] = {'bySkips': [], 'bySavedMs': []}
        raw['historicalTopSegments'] = {'bySkips': [], 'bySavedMs': []}
        self.api.contribution_stats_result = raw

        response = self.client.get(self.user_url + '?rankRange=week&rankSort=bySkips')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '贡献前 10 片段')
        self.assertContains(response, '近 7 日暂无片段收获.')
        self.assertNotContains(response, 'class="table table-hover modern-table align-middle top-segments-table"')

    def test_user_page_renders_malformed_last_segment_video_id_as_text(self):
        self.api.segment_infos[UUID1] = make_info_segment(videoID='BV1/evil')

        response = self.client.get(self.user_url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'BV1/evil')
        self.assertNotContains(response, 'href="/video/BV1/evil/"')
        self.assertNotContains(response, 'href="/video/BV1/evil"')

    def test_uuid_page_renders_malformed_video_id_as_text(self):
        self.api.segment_infos[UUID1] = make_info_segment(videoID='BV1/evil')

        response = self.client.get(self.uuid_url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'BV1/evil')
        self.assertNotContains(response, 'href="/video/BV1/evil/"')

    def test_user_page_survives_user_stats_failure(self):
        self.api.user_stats_error = SponsorBlockApiUnavailable('stats down')

        response = self.client.get(self.user_url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, USER1)
        self.assertContains(response, '最近提交的片段')
        self.assertNotContains(response, '分类统计')

    @override_settings(DEBUG=False)
    def test_missing_user_returns_404(self):
        self.api.user_info_error = SponsorBlockApiNotFound('missing', status_code=404)

        response = self.client.get(self.user_url)

        self.assertEqual(response.status_code, 404)
        self.assertContains(response, '未找到该用户', status_code=404)
        self.assertContains(response, f'没有找到用户 ID 为「{USER1}」的用户', status_code=404)

    # -- username -----------------------------------------------------

    def test_username_page_lists_matching_users(self):
        self.api.search_users_result = [
            {'userName': '测试用户', 'userID': USER1},
            {'userName': '测试用户', 'userID': USER2},
        ]
        response = self.client.get(reverse('username', args=['tester']))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '匹配用户数')
        self.assertContains(response, USER1)
        self.assertContains(response, USER2)
        self.assertContains(response, '总提交 10')
        self.assertContains(response, '总跳过数 300')
        self.assertEqual(self.api.search_users_calls, [{'username': 'tester', 'exact': True}])

    def test_username_search_with_unicode_path_is_forwarded(self):
        response = self.client.get(reverse('username', args=['测试用户']))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.api.search_users_calls, [{'username': '测试用户', 'exact': True}])

    @override_settings(DEBUG=False)
    def test_username_no_matches_returns_404(self):
        self.api.search_users_result = []

        response = self.client.get(reverse('username', args=['nobody']))

        self.assertEqual(response.status_code, 404)
        self.assertContains(response, '未找到该用户', status_code=404)
        self.assertContains(response, '没有找到名为「nobody」的用户', status_code=404)

    @override_settings(DEBUG=False)
    def test_username_search_not_found_returns_404(self):
        self.api.search_users_error = SponsorBlockApiNotFound('missing', status_code=404)

        response = self.client.get(reverse('username', args=['nobody']))

        self.assertEqual(response.status_code, 404)

    def test_username_search_bad_request_returns_400_page(self):
        self.api.search_users_error = SponsorBlockApiBadRequest('bad username', status_code=400)

        response = self.client.get(reverse('username', args=['ab']))

        self.assertEqual(response.status_code, 400)
        self.assertContains(response, '请求出错 (400)', status_code=400)
        self.assertContains(response, 'API 拒绝了请求', status_code=400)

    # -- error pages --------------------------------------------------

    @override_settings(DEBUG=False)
    def test_missing_route_uses_404_handler(self):
        response = self.client.get('/definitely-missing/')

        self.assertEqual(response.status_code, 404)
        self.assertContains(
            response,
            '未找到你要查找的内容, 请检查输入的 ID 或链接是否正确.',
            status_code=404,
        )
        self.assertContains(response, '404 · 页面未找到', status_code=404)

    def test_500_page_renders(self):
        request = RequestFactory().get('/')
        response = view_500(request)

        self.assertEqual(response.status_code, 500)
        self.assertContains(response, '页面暂时无法处理该请求', status_code=500)
        self.assertContains(response, '请求出错 (500)', status_code=500)

    def test_project_runs_without_a_database(self):
        # Django swaps the empty DATABASES dict for its dummy backend during tests.
        self.assertEqual(settings.DATABASES['default']['ENGINE'], 'django.db.backends.dummy')
        self.assertEqual(settings.DATABASES['default']['NAME'], '')


class ApiBaseUrlTests(SimpleTestCase):
    def test_accepts_origin_and_explicit_api_base(self):
        cases = {
            'https://bsb.prts.cc': 'https://bsb.prts.cc/api',
            'https://bsb.prts.cc/': 'https://bsb.prts.cc/api',
            '  https://BSB.prts.cc/  ': 'https://bsb.prts.cc/api',
            'https://bsb.prts.cc/api': 'https://bsb.prts.cc/api',
            'https://bsb.prts.cc/api/': 'https://bsb.prts.cc/api',
            'http://127.0.0.1:8796': 'http://127.0.0.1:8796/api',
            'https://example.test/custom/api': 'https://example.test/custom/api',
            'https://example.test/custom/api/': 'https://example.test/custom/api',
            'http://[::1]:8796': 'http://[::1]:8796/api',
            'https://example.test/a%20b/api': 'https://example.test/a%20b/api',
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(normalize_api_base(raw), expected)
                self.assertEqual(validate_api_base(raw), '')

    def test_rejects_unsafe_or_malformed_addresses(self):
        invalid = (
            '',
            '  ',
            'bsb.prts.cc',
            'ftp://bsb.prts.cc/api',
            'javascript:alert(1)',
            'https://user:pass@example.test/api',
            'https://example.test/api?x=1',
            'https://example.test/api#frag',
            'https://example.test/a b/api',
            'https://example.test:bad/api',
            'https:///api',
            'https://例子.测试/api',
            'http://127.0.0.1:8796/中文/api',
            'https://example.test/a;b/api',
            'https://example.test/a,b/api',
            'https://example.test/a"b/api',
            r'https://example.test/a\b/api',
            'https://example.test/a=b/api',
            'https://example.test/a+b/api',
            None,
            123,
            'https://example.test/' + 'a' * 2050,
            # Exactly 2048 characters, but appending /api would exceed the limit.
            'https://' + 'a' * 2035 + '.test',
        )
        for raw in invalid:
            with self.subTest(raw=raw):
                self.assertIsNone(normalize_api_base(raw))
                self.assertNotEqual(validate_api_base(raw), '')
        self.assertEqual(
            validate_api_base('https://example.test'),
            '',
        )

    def test_state_uses_valid_cookie_and_reports_custom(self):
        request = RequestFactory().get('/')
        request.COOKIES = {API_COOKIE_NAME: 'https://custom.example.test'}
        with self.settings(BSB_API_BASE_URL='https://default.example.test/api'):
            state = get_api_base_state(request)

        self.assertEqual(state['api_base_url'], 'https://custom.example.test/api')
        self.assertEqual(state['default_api_base_url'], 'https://default.example.test/api')
        self.assertTrue(state['api_base_is_custom'])
        self.assertTrue(state['api_base_custom_allowed'])
        self.assertFalse(state['api_base_cookie_invalid'])

    def test_invalid_cookie_falls_back_to_default(self):
        request = RequestFactory().get('/')
        request.COOKIES = {API_COOKIE_NAME: 'javascript:alert(1)'}
        with self.settings(BSB_API_BASE_URL='https://default.example.test/api'):
            state = get_api_base_state(request)

        self.assertEqual(state['api_base_url'], 'https://default.example.test/api')
        self.assertFalse(state['api_base_is_custom'])
        self.assertTrue(state['api_base_cookie_invalid'])

    def test_cookie_matching_default_is_not_marked_custom(self):
        request = RequestFactory().get('/')
        request.COOKIES = {API_COOKIE_NAME: 'https://default.example.test/api'}
        with self.settings(BSB_API_BASE_URL='https://default.example.test/api'):
            state = get_api_base_state(request)

        self.assertEqual(state['api_base_url'], 'https://default.example.test/api')
        self.assertFalse(state['api_base_is_custom'])
        self.assertFalse(state['api_base_cookie_invalid'])

    def test_disabled_override_ignores_cookie(self):
        request = RequestFactory().get('/')
        request.COOKIES = {API_COOKIE_NAME: 'https://custom.example.test'}
        with self.settings(
            BSB_API_BASE_URL='https://default.example.test/api',
            BSB_ALLOW_CUSTOM_API_BASE=False,
        ):
            state = get_api_base_state(request)

        self.assertEqual(state['api_base_url'], 'https://default.example.test/api')
        self.assertFalse(state['api_base_is_custom'])
        self.assertFalse(state['api_base_custom_allowed'])

    def test_no_default_without_cookie_needs_first_use_setup(self):
        request = RequestFactory().get('/')
        with self.settings(BSB_API_BASE_URL=''):
            state = get_api_base_state(request)

        self.assertEqual(state['api_base_url'], '')
        self.assertEqual(state['default_api_base_url'], '')
        self.assertFalse(state['api_base_is_custom'])
        self.assertFalse(state['api_base_cookie_invalid'])
        self.assertFalse(state['api_base_configured'])
        self.assertTrue(state['api_base_setup_required'])
        self.assertFalse(state['api_base_unavailable'])

    def test_no_default_uses_valid_cookie_as_custom(self):
        request = RequestFactory().get('/')
        request.COOKIES = {API_COOKIE_NAME: 'https://custom.example.test'}
        with self.settings(BSB_API_BASE_URL=''):
            state = get_api_base_state(request)

        self.assertEqual(state['api_base_url'], 'https://custom.example.test/api')
        self.assertEqual(state['default_api_base_url'], '')
        self.assertTrue(state['api_base_is_custom'])
        self.assertFalse(state['api_base_cookie_invalid'])
        self.assertTrue(state['api_base_configured'])
        self.assertFalse(state['api_base_setup_required'])
        self.assertFalse(state['api_base_unavailable'])

    def test_no_default_invalid_cookie_needs_setup(self):
        request = RequestFactory().get('/')
        request.COOKIES = {API_COOKIE_NAME: 'javascript:alert(1)'}
        with self.settings(BSB_API_BASE_URL=''):
            state = get_api_base_state(request)

        self.assertEqual(state['api_base_url'], '')
        self.assertFalse(state['api_base_is_custom'])
        self.assertTrue(state['api_base_cookie_invalid'])
        self.assertFalse(state['api_base_configured'])
        self.assertTrue(state['api_base_setup_required'])

    def test_no_default_with_disabled_override_is_unavailable(self):
        request = RequestFactory().get('/')
        request.COOKIES = {API_COOKIE_NAME: 'https://custom.example.test'}
        with self.settings(BSB_API_BASE_URL='', BSB_ALLOW_CUSTOM_API_BASE=False):
            state = get_api_base_state(request)

        self.assertEqual(state['api_base_url'], '')
        self.assertFalse(state['api_base_is_custom'])
        self.assertFalse(state['api_base_custom_allowed'])
        self.assertFalse(state['api_base_configured'])
        self.assertFalse(state['api_base_setup_required'])
        self.assertTrue(state['api_base_unavailable'])


@override_settings(CACHES=TEST_CACHES, BSB_API_BASE_URL='https://api.example.test/api')
class ApiSettingsViewTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.api = FakeApiClient()
        self.get_client_patcher = patch('browser.views.get_client', return_value=self.api)
        self.get_client = self.get_client_patcher.start()
        self.addCleanup(self.get_client_patcher.stop)

    def test_settings_page_renders_with_effective_and_default_base(self):
        response = self.client.get(reverse('api_settings'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['api_base_input'], 'https://api.example.test/api')
        self.assertEqual(response.context['default_api_base_url'], 'https://api.example.test/api')
        self.assertFalse(response.context['api_base_is_custom'])
        self.assertTrue(response.context['api_base_custom_allowed'])
        self.assertEqual(response.context['api_base_error'], '')
        self.assertContains(response, 'API')
        self.assertNotContains(response, 'settings-hero')
        self.assertNotContains(response, 'page-section glass glow-border hero-section')
        self.assertNotContains(response, 'settings-page-title')
        self.assertNotContains(response, '本浏览器设置')
        self.assertNotContains(response, 'preset-item')
        self.assertNotContains(response, '填入地址')

    def test_preset_query_is_ignored_and_no_presets_are_offered(self):
        response = self.client.get(reverse('api_settings'), {'preset': 'https://bsb.prts.cc/api'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['api_base_input'], 'https://api.example.test/api')
        self.assertNotIn(API_COOKIE_NAME, response.cookies)
        self.assertEqual(self.api.search_calls, [])
        self.assertNotContains(response, 'preset-item')
        self.assertNotContains(response, '填入地址')
        self.assertNotContains(response, 'https://bsb.prts.cc/api')

    def test_save_origin_sets_http_only_cookie_and_uses_it(self):
        response = self.client.post(
            reverse('api_settings'),
            {'action': 'save', 'api_base': 'https://custom.example.test'},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], reverse('api_settings') + '?saved=1')
        cookie = response.cookies[API_COOKIE_NAME]
        self.assertEqual(cookie.value, 'https://custom.example.test/api')
        self.assertTrue(cookie['httponly'])
        self.assertEqual(cookie['samesite'], 'Lax')
        self.assertEqual(cookie['path'], '/')

        page = self.client.get(reverse('api_settings'), {'saved': '1'})
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.context['api_base_url'], 'https://custom.example.test/api')
        self.assertTrue(page.context['api_base_is_custom'])
        self.assertEqual(page.context['api_base_input'], 'https://custom.example.test/api')
        self.assertEqual(page.context['api_base_saved_message'], 'API 地址已保存.')

    def test_cookie_is_secure_on_https(self):
        response = self.client.post(
            reverse('api_settings'),
            {'action': 'save', 'api_base': 'https://custom.example.test'},
            secure=True,
        )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.cookies[API_COOKIE_NAME]['secure'])
        self.assertTrue(response.cookies[API_COOKIE_NAME]['httponly'])

    def test_saved_cookie_is_used_for_requests_and_footer(self):
        self.client.cookies[API_COOKIE_NAME] = 'https://custom.example.test/api'
        response = self.client.get('/')

        self.assertEqual(response.status_code, 200)
        self.get_client.assert_called_with(base_url='https://custom.example.test/api')
        self.assertEqual(response.context['api_base_url'], 'https://custom.example.test/api')
        self.assertTrue(response.context['api_base_is_custom'])
        self.assertContains(response, 'https://custom.example.test/api')

    def test_page_cache_varies_by_cookie_and_base(self):
        first = self.client.get('/')
        self.assertEqual(first.status_code, 200)
        self.get_client.assert_called_with(base_url='https://api.example.test/api')
        self.assertIn('Cookie', first['Vary'])
        self.assertNotIn('https://custom.example.test/api', first.content.decode())

        self.get_client.reset_mock()
        self.client.cookies[API_COOKIE_NAME] = 'https://custom.example.test/api'
        second = self.client.get('/')

        self.assertEqual(second.status_code, 200)
        self.get_client.assert_called_with(base_url='https://custom.example.test/api')
        self.assertContains(second, 'https://custom.example.test/api')
        self.assertEqual(second.context['api_base_url'], 'https://custom.example.test/api')

    def test_saving_default_url_clears_override(self):
        self.client.cookies[API_COOKIE_NAME] = 'https://custom.example.test/api'

        response = self.client.post(
            reverse('api_settings'),
            {'action': 'save', 'api_base': 'https://api.example.test/api'},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.cookies[API_COOKIE_NAME].value, '')
        self.client.get('/')
        self.get_client.assert_called_with(base_url='https://api.example.test/api')

    def test_invalid_input_renders_error_without_setting_cookie(self):
        for raw in (
            '',
            'ftp://bad.example.test',
            'https://user:pass@example.test',
            'https://example.test?x=1',
            'http://127.0.0.1:8796/中文/api',
            'https://example.test/a;b/api',
        ):
            with self.subTest(raw=raw):
                cache.clear()
                response = self.client.post(
                    reverse('api_settings'),
                    {'action': 'save', 'api_base': raw},
                )
                self.assertEqual(response.status_code, 200)
                self.assertNotEqual(response.context['api_base_error'], '')
                self.assertEqual(response.context['api_base_input'], raw.strip())
                self.assertNotIn(API_COOKIE_NAME, response.cookies)
        self.get_client.assert_not_called()

    def test_reset_removes_cookie(self):
        self.client.cookies[API_COOKIE_NAME] = 'https://custom.example.test/api'

        response = self.client.post(reverse('api_settings'), {'action': 'reset'})

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], reverse('api_settings') + '?saved=reset')
        self.assertEqual(response.cookies[API_COOKIE_NAME].value, '')
        self.client.get('/')
        self.get_client.assert_called_with(base_url='https://api.example.test/api')

    @override_settings(BSB_ALLOW_CUSTOM_API_BASE=False)
    def test_disabled_override_rejects_save_and_ignores_cookie(self):
        page = self.client.get(reverse('api_settings'))
        self.assertEqual(page.status_code, 200)
        self.assertFalse(page.context['api_base_custom_allowed'])

        response = self.client.post(
            reverse('api_settings'),
            {'action': 'save', 'api_base': 'https://custom.example.test'},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn('已禁用', response.context['api_base_error'])
        self.assertNotIn(API_COOKIE_NAME, response.cookies)

        self.client.cookies[API_COOKIE_NAME] = 'https://custom.example.test/api'
        self.client.get('/')
        self.get_client.assert_called_with(base_url='https://api.example.test/api')

    @override_settings(BSB_ALLOW_CUSTOM_API_BASE=False)
    def test_reset_still_works_when_override_is_disabled(self):
        response = self.client.post(reverse('api_settings'), {'action': 'reset'})

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.cookies[API_COOKIE_NAME].value, '')

    def test_post_requires_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        page = client.get(reverse('api_settings'))
        self.assertEqual(page.status_code, 200)
        token = page.context['csrf_token']

        rejected = client.post(
            reverse('api_settings'),
            {'action': 'save', 'api_base': 'https://custom.example.test'},
        )
        self.assertEqual(rejected.status_code, 403)

        accepted = client.post(
            reverse('api_settings'),
            {'action': 'save', 'api_base': 'https://custom.example.test', 'csrfmiddlewaretoken': token},
        )
        self.assertEqual(accepted.status_code, 302)
        self.assertEqual(accepted.cookies[API_COOKIE_NAME].value, 'https://custom.example.test/api')


@override_settings(CACHES=TEST_CACHES, BSB_API_BASE_URL='')
class FirstUseSetupTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.api = FakeApiClient()
        self.get_client_patcher = patch('browser.views.get_client', return_value=self.api)
        self.get_client = self.get_client_patcher.start()
        self.addCleanup(self.get_client_patcher.stop)

    def _redirect_params(self, response):
        self.assertEqual(response.status_code, 302)
        location = urlsplit(response['Location'])
        self.assertEqual(location.path, reverse('api_settings'))
        return parse_qs(location.query)

    def test_pages_redirect_to_setup_and_remember_next(self):
        cases = (
            ('/', '/'),
            (f'/video/{BVID}/', f'/video/{BVID}/'),
            (f'/uuid/{UUID1}/', f'/uuid/{UUID1}/'),
            (f'/userid/{USER1}/', f'/userid/{USER1}/'),
            ('/username/tester/', '/username/tester/'),
        )
        for path, next_path in cases:
            with self.subTest(path=path):
                cache.clear()
                response = self.client.get(path)
                params = self._redirect_params(response)
                self.assertEqual(params.get('setup'), ['1'])
                self.assertEqual(params.get('next'), [next_path])
        self.get_client.assert_not_called()

    def test_home_search_keeps_query_in_next(self):
        response = self.client.get('/', {'videoid': BVID})
        params = self._redirect_params(response)

        self.assertEqual(params.get('setup'), ['1'])
        self.assertEqual(params.get('next'), [f'/?videoid={BVID}'])
        self.get_client.assert_not_called()

    def test_first_use_settings_page_is_empty_and_requires_entry(self):
        response = self.client.get(reverse('api_settings'), {'setup': '1', 'next': '/'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['api_base_url'], '')
        self.assertEqual(response.context['default_api_base_url'], '')
        self.assertEqual(response.context['api_base_input'], '')
        self.assertEqual(response.context['api_base_next'], '/')
        self.assertFalse(response.context['api_base_configured'])
        self.assertTrue(response.context['api_base_setup_required'])
        self.assertContains(response, '首次使用需要先填写 API 接口')
        self.assertContains(response, '本站没有内置默认 API')
        self.assertContains(response, '尚未配置 API 接口')
        self.assertContains(response, '填写 API 地址')
        self.assertContains(response, 'name="next" value="/"')
        self.assertContains(response, '需要自己提供 API 地址')
        self.assertNotContains(response, 'preset-item')
        self.assertNotContains(response, '填入地址')
        self.assertNotContains(response, 'https://bsb.prts.cc/api')
        self.assertNotContains(response, 'https://bsb.mugendaimewtype.com/api')
        self.assertNotContains(response, 'settings-hero')
        self.assertNotContains(response, 'page-section glass glow-border hero-section')
        self.assertNotContains(response, 'settings-page-title')
        self.assertNotContains(response, '首次使用设置')
        self.get_client.assert_not_called()

    def test_save_from_first_use_redirects_to_next_and_unlocks_site(self):
        page = self.client.get(reverse('api_settings'), {'setup': '1', 'next': '/'})
        self.assertEqual(page.status_code, 200)

        response = self.client.post(
            reverse('api_settings'),
            {'action': 'save', 'api_base': 'https://first.example.test', 'next': '/'},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/')
        self.assertEqual(response.cookies[API_COOKIE_NAME].value, 'https://first.example.test/api')
        self.assertIn('Vary', response)

        cache.clear()
        home = self.client.get('/')
        self.assertEqual(home.status_code, 200)
        self.get_client.assert_called_with(base_url='https://first.example.test/api')
        self.assertEqual(home.context['api_base_url'], 'https://first.example.test/api')
        self.assertTrue(home.context['api_base_is_custom'])
        self.assertContains(home, '快速检索')
        self.assertContains(home, 'https://first.example.test/api')

    def test_save_ignores_unsafe_next_values(self):
        for next_value in (
            'https://evil.example.test/',
            '//evil.example.test/',
            '/settings/api/',
            '/settings/api/?x=1',
            '/\\evil',
        ):
            with self.subTest(next_value=next_value):
                cache.clear()
                self.client.cookies.clear()
                response = self.client.post(
                    reverse('api_settings'),
                    {
                        'action': 'save',
                        'api_base': 'https://first.example.test',
                        'next': next_value,
                    },
                )
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response['Location'], reverse('api_settings') + '?saved=1')

    def test_invalid_save_preserves_next_and_shows_error(self):
        response = self.client.post(
            reverse('api_settings'),
            {'action': 'save', 'api_base': 'ftp://bad.example.test', 'next': f'/video/{BVID}/'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['api_base_next'], f'/video/{BVID}/')
        self.assertEqual(response.context['api_base_input'], 'ftp://bad.example.test')
        self.assertNotEqual(response.context['api_base_error'], '')
        self.assertNotIn(API_COOKIE_NAME, response.cookies)
        self.assertContains(response, f'name="next" value="/video/{BVID}/"')
        self.get_client.assert_not_called()

    def test_reset_without_default_clears_cookie_and_returns_to_setup(self):
        self.client.cookies[API_COOKIE_NAME] = 'https://custom.example.test/api'

        response = self.client.post(reverse('api_settings'), {'action': 'reset'})

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], reverse('api_settings') + '?saved=reset')
        self.assertEqual(response.cookies[API_COOKIE_NAME].value, '')

        page = self.client.get(reverse('api_settings'), {'saved': 'reset'})
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.context['api_base_url'], '')
        self.assertEqual(page.context['api_base_saved_message'], '已清除当前 API 地址, 请重新填写.')
        self.assertContains(page, '首次使用需要先填写 API 接口')
        self.assertNotContains(page, '恢复默认')
        self.assertContains(page, '清除地址')

    def test_invalid_cookie_without_default_prompts_setup(self):
        self.client.cookies[API_COOKIE_NAME] = 'javascript:alert(1)'

        home = self.client.get('/')
        params = self._redirect_params(home)
        self.assertEqual(params.get('next'), ['/'])

        page = self.client.get(reverse('api_settings'))
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.context['api_base_error'], '保存的 API 地址无效, 请重新填写.')
        self.assertTrue(page.context['api_base_cookie_invalid'])
        self.assertEqual(page.context['api_base_url'], '')
        self.assertContains(page, '首次使用需要先填写 API 接口')

    def test_cookie_allows_access_without_site_default(self):
        self.client.cookies[API_COOKIE_NAME] = 'https://saved.example.test/api'

        response = self.client.get('/')

        self.assertEqual(response.status_code, 200)
        self.get_client.assert_called_with(base_url='https://saved.example.test/api')
        self.assertEqual(response.context['api_base_url'], 'https://saved.example.test/api')
        self.assertEqual(response.context['default_api_base_url'], '')
        self.assertTrue(response.context['api_base_is_custom'])

    @override_settings(BSB_ALLOW_CUSTOM_API_BASE=False)
    def test_custom_disabled_without_default_shows_unavailable_settings(self):
        home = self.client.get('/')
        params = self._redirect_params(home)
        self.assertEqual(params.get('setup'), ['1'])
        self.assertEqual(params.get('next'), ['/'])

        page = self.client.get(reverse('api_settings'), {'setup': '1', 'next': '/'})
        self.assertEqual(page.status_code, 200)
        self.assertFalse(page.context['api_base_custom_allowed'])
        self.assertTrue(page.context['api_base_unavailable'])
        self.assertFalse(page.context['api_base_setup_required'])
        self.assertContains(page, '站点暂时无法使用')
        self.assertContains(page, '未设置默认 API 地址')
        self.assertNotContains(page, '首次使用需要先填写 API 接口')
        self.assertContains(page, 'disabled')
        self.get_client.assert_not_called()

    def test_stats_api_without_api_returns_503(self):
        response = self.client.get('/api/getTotalStats')

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {'error': 'API Not Configured'})
        self.get_client.assert_not_called()
