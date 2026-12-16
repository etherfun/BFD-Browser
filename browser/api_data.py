# SPDX-License-Identifier: AGPL-3.0-or-later
"""High-level data loading and view-model conversion on top of the API client."""
from __future__ import annotations

import logging
import math
from concurrent.futures import ThreadPoolExecutor
from typing import Iterable

from django.conf import settings
from django.core.cache import cache

from .api_client import (
    SponsorBlockApiBadRequest,
    SponsorBlockApiError,
    SponsorBlockApiNotFound,
    SponsorBlockApiUnavailable,
    get_client,
)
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
from .filters import SearchFilters, default_api_kwargs
from .records import Lock, Segment, SegmentPage, Submission, User, compute_total_pages

logger = logging.getLogger(__name__)

USER_CACHE_PREFIX = 'bsb:user-info:v2:'
CATEGORY_ORDER = {name: index for index, (name, _label) in enumerate(CATEGORY_CHOICES)}
ACTION_TYPE_ORDER = {name: index for index, (name, _label) in enumerate(ACTION_TYPE_CHOICES)}


def _client_base(client) -> str:
    """Return a cache scope for the client's API base."""
    return str(getattr(client, 'base_url', '') or '')


def _as_int(value, default: int = 0) -> int:
    if isinstance(value, float) and not math.isfinite(value):
        return default
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _as_float(value, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return number if math.isfinite(number) else default


def _as_text(value) -> str:
    if value is None:
        return ''
    return str(value)


def _friendly_detail(exc: SponsorBlockApiError) -> str:
    status = getattr(exc, 'status_code', None)
    if isinstance(exc, SponsorBlockApiNotFound):
        return '请求的数据不存在或当前不可用'
    if isinstance(exc, SponsorBlockApiBadRequest):
        return 'API 拒绝了请求, 请检查输入参数'
    if status:
        return f'API 暂时不可用 (HTTP {status})'
    return '无法连接 SponsorBlock API'


def friendly_api_error(exc: SponsorBlockApiError) -> str:
    """A short Chinese message for the error page and inline alerts."""
    return f'无法从 SponsorBlock API 获取数据: {_friendly_detail(exc)}.'


def parse_search_segment(raw: dict, video_id: str = '') -> Segment:
    return Segment(
        uuid=_as_text(raw.get('UUID')),
        video_id=_as_text(raw.get('videoID')) or video_id,
        cid=_as_text(raw.get('cid')),
        start_time=_as_float(raw.get('startTime')),
        end_time=_as_float(raw.get('endTime')),
        category=_as_text(raw.get('category')),
        action_type=_as_text(raw.get('actionType')),
        votes=_as_int(raw.get('votes')),
        views=_as_int(raw.get('views')),
        locked=_as_int(raw.get('locked')),
        hidden=_as_int(raw.get('hidden')),
        shadow_hidden=_as_int(raw.get('shadowHidden')),
        description=_as_text(raw.get('description')),
        time_submitted=_as_int(raw.get('timeSubmitted')),
        user_id=_as_text(raw.get('userID')),
    )


def parse_info_segment(raw: dict) -> Segment:
    return Segment(
        uuid=_as_text(raw.get('UUID')),
        video_id=_as_text(raw.get('videoID')),
        cid=_as_text(raw.get('cid')),
        start_time=_as_float(raw.get('startTime')),
        end_time=_as_float(raw.get('endTime')),
        category=_as_text(raw.get('category')),
        action_type=_as_text(raw.get('actionType')),
        votes=_as_int(raw.get('votes')),
        views=_as_int(raw.get('views')),
        locked=_as_int(raw.get('locked')),
        hidden=_as_int(raw.get('hidden')),
        shadow_hidden=_as_int(raw.get('shadowHidden')),
        description=_as_text(raw.get('description')),
        time_submitted=_as_int(raw.get('timeSubmitted')),
        video_duration=_as_float(raw.get('videoDuration')),
        user_id=_as_text(raw.get('userID')),
        user_agent=_as_text(raw.get('userAgent')),
        reputation=_as_int(raw.get('reputation')),
        hashed_video_id=_as_text(raw.get('hashedVideoID')),
    )


def _parse_warning_reasons(raw) -> list[str]:
    if isinstance(raw, str):
        value = raw.strip()
        return [value] if value else []
    if isinstance(raw, (list, tuple)):
        return [str(item).strip() for item in raw if item is not None and str(item).strip()]
    if raw:
        return [str(raw)]
    return []


def _build_breakdown(raw_counts, known_order: dict[str, int], label_for, key_for=None) -> list[dict]:
    if not isinstance(raw_counts, dict):
        return []
    totals: dict[str, int] = {}
    for key, value in raw_counts.items():
        count = _as_int(value)
        if count <= 0:
            continue
        normalized = str(key_for(key)) if key_for else str(key)
        totals[normalized] = totals.get(normalized, 0) + count
    rows = list(totals.items())
    rows.sort(key=lambda item: (known_order.get(item[0], len(known_order)), item[0]))
    return [
        {'key': key, 'label': label_for(key), 'count': count}
        for key, count in rows
    ]


def _parse_recent_submissions(raw_stats) -> list[Submission]:
    """Extract up to 10 recent submissions from a contributionStats payload."""
    if not isinstance(raw_stats, dict):
        return []
    raw_items = raw_stats.get('recentSubmissions')
    if not isinstance(raw_items, list):
        return []
    submissions: list[Submission] = []
    for raw in raw_items[:10]:
        if not isinstance(raw, dict):
            continue
        segment_uuid = _as_text(raw.get('uuid') or raw.get('UUID'))
        video_id = _as_text(raw.get('videoID'))
        if not segment_uuid or not video_id or '/' in video_id:
            continue
        submissions.append(Submission(
            uuid=segment_uuid,
            video_id=video_id,
            cid=_as_text(raw.get('cid')),
            part=_as_int(raw.get('part')) or None,
            title=_as_text(raw.get('title')),
            start_time=_as_float(raw.get('startTime')),
            end_time=_as_float(raw.get('endTime')),
            category=_as_text(raw.get('category')),
            action_type=_as_text(raw.get('actionType')),
            skips=_as_int(raw.get('skips')),
            time_submitted=_as_int(raw.get('timeSubmitted')),
            status=_as_text(raw.get('status')).lower(),
            positive=raw.get('positive') is True,
        ))
    return submissions


def user_from_info(
    info: dict,
    *,
    stats: dict | None = None,
    last_segment: Segment | None = None,
    recent_submissions: list[Submission] | None = None,
) -> User:
    info = info if isinstance(info, dict) else {}
    user_id = _as_text(info.get('userID'))
    user_name = _as_text(info.get('userName')) or user_id
    category_counts = stats.get('categoryCount') if isinstance(stats, dict) else None
    action_type_counts = stats.get('actionTypeCount') if isinstance(stats, dict) else None
    return User(
        user_id=user_id,
        user_name=user_name,
        vip=bool(_as_int(info.get('vip'))),
        minutes_saved=_as_float(info.get('minutesSaved')),
        segment_count=_as_int(info.get('segmentCount')),
        ignored_segment_count=_as_int(info.get('ignoredSegmentCount')),
        view_count=_as_int(info.get('viewCount')),
        ignored_view_count=_as_int(info.get('ignoredViewCount')),
        warnings=_as_int(info.get('warnings')),
        warning_reasons=_parse_warning_reasons(info.get('warningReason')),
        reputation=_as_float(info.get('reputation')),
        last_segment_id=_as_text(info.get('lastSegmentID') or info.get('lastSegmentId')) or None,
        permissions=info.get('permissions') if isinstance(info.get('permissions'), dict) else {},
        category_stats=_build_breakdown(category_counts, CATEGORY_ORDER, category_label, normalize_category_key),
        action_type_stats=_build_breakdown(action_type_counts, ACTION_TYPE_ORDER, action_type_label),
        last_segment=last_segment,
        recent_submissions=list(recent_submissions or []),
    )


def _user_cache_key(user_id: str, api_base: str = '') -> str:
    return f'{USER_CACHE_PREFIX}{api_base}:{user_id}'


def get_user_info_cached(public_user_id: str, client=None) -> dict:
    key = _user_cache_key(public_user_id, _client_base(client))
    cached = cache.get(key)
    if isinstance(cached, dict):
        return cached
    info = client.user_info(public_user_id)
    if not isinstance(info, dict) or not _as_text(info.get('userID')):
        raise SponsorBlockApiUnavailable(
            f'SponsorBlock API returned incomplete userInfo for {public_user_id!r}: missing userID'
        )
    cache.set(key, info, settings.BSB_USER_CACHE_SECONDS)
    return info


def resolve_user_summaries(user_ids: Iterable[str], *, client=None) -> dict[str, User]:
    """Resolve a page's submitter IDs to public names/VIP flags, tolerating failures."""
    ordered: list[str] = []
    for raw_id in user_ids:
        user_id = _as_text(raw_id)
        if user_id and user_id not in ordered:
            ordered.append(user_id)
    if not ordered:
        return {}

    api = client or get_client()
    api_base = _client_base(api)
    result: dict[str, User] = {}
    pending: list[str] = []
    for user_id in ordered:
        cached = cache.get(_user_cache_key(user_id, api_base))
        if isinstance(cached, dict):
            result[user_id] = user_from_info(cached)
        else:
            pending.append(user_id)

    if pending:
        def load(user_id: str) -> dict:
            return get_user_info_cached(user_id, api)

        worker_count = min(5, len(pending))
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            futures = {executor.submit(load, user_id): user_id for user_id in pending}
            for future, user_id in futures.items():
                try:
                    result[user_id] = user_from_info(future.result())
                except SponsorBlockApiError as exc:
                    logger.warning('Could not resolve submitter %s: %s', user_id, exc)
    return result


def _apply_user_summary(segment: Segment, user: User | None) -> None:
    if user is None:
        return
    segment.user_name = user.user_name if user.has_custom_username else None
    segment.user_is_vip = user.vip


def _search_segments(client, video_id: str, api_page: int, api_kwargs: dict) -> dict:
    """Query searchSegments. The API page is zero-based, unlike the browser pages."""
    try:
        return client.search_segments(video_id, page=api_page, **api_kwargs)
    except SponsorBlockApiNotFound:
        return {'segmentCount': 0, 'page': api_page, 'segments': []}


def fetch_segment_page(
    video_id: str,
    filters: SearchFilters,
    *,
    client=None,
) -> SegmentPage:
    api = client or get_client()
    page_size = settings.BSB_SEGMENT_PAGE_SIZE
    api_kwargs = filters.api_kwargs()
    api_page = filters.page - 1

    data = _search_segments(api, video_id, api_page, api_kwargs)
    raw_segments = data.get('segments') if isinstance(data.get('segments'), list) else []
    total_count = max(0, _as_int(data.get('segmentCount'), len(raw_segments)))
    total_pages = compute_total_pages(total_count, page_size)

    page = min(filters.page, total_pages)
    if api_page >= total_pages:
        if total_count > 0:
            api_page = total_pages - 1
            page = total_pages
            data = _search_segments(api, video_id, api_page, api_kwargs)
            raw_segments = data.get('segments') if isinstance(data.get('segments'), list) else []
            total_count = max(0, _as_int(data.get('segmentCount'), len(raw_segments)))
            total_pages = compute_total_pages(total_count, page_size)
            page = min(page, total_pages)
        else:
            api_page = 0
            page = 1
            raw_segments = []

    segments = [
        parse_search_segment(raw, video_id)
        for raw in raw_segments
        if isinstance(raw, dict)
    ]
    users = resolve_user_summaries((segment.user_id for segment in segments), client=api)
    for segment in segments:
        _apply_user_summary(segment, users.get(segment.user_id))

    return SegmentPage(
        segments=segments,
        total_count=total_count,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def fetch_total_segment_count(video_id: str, *, client=None) -> int:
    api = client or get_client()
    data = _search_segments(api, video_id, 0, default_api_kwargs())
    raw_segments = data.get('segments') if isinstance(data.get('segments'), list) else []
    return max(0, _as_int(data.get('segmentCount'), len(raw_segments)))


def fetch_active_segment_uuids(video_id: str, *, client=None) -> set[str] | None:
    """Return UUIDs of currently active (non-hidden) segments from ``skipSegments``.

    Returns ``set()`` when the API responds with 404 (no active segments), and
    ``None`` when ``skipSegments`` fails so callers do not falsely mark segments
    as hidden.
    """
    if not video_id:
        return None
    api = client or get_client()
    try:
        items = api.skip_segments(
            video_id,
            categories=category_api_values(CATEGORY_LABELS),
            action_types=list(ACTION_TYPE_LABELS),
        )
    except SponsorBlockApiNotFound:
        return set()
    except SponsorBlockApiError as exc:
        logger.warning('Could not load skipSegments for %s: %s', video_id, exc)
        return None
    if not isinstance(items, list):
        return None
    return {
        _as_text(item.get('UUID'))
        for item in items
        if isinstance(item, dict) and _as_text(item.get('UUID'))
    }


def apply_active_segment_uuids(segments: Iterable[Segment], active_uuids: set[str] | None) -> None:
    """Cross-reference segments against ``skipSegments`` UUIDs."""
    if active_uuids is None:
        return
    for segment in segments:
        if segment.uuid:
            segment.active_in_skip = segment.uuid in active_uuids


def fetch_lock_groups(video_id: str, *, client=None) -> dict[str, list[Lock] | None]:
    api = client or get_client()

    def load(action_type: str) -> list[Lock] | None:
        try:
            data = api.lock_categories(video_id, action_types=[action_type])
        except SponsorBlockApiError as exc:
            logger.warning('Could not load lockCategories for %s/%s: %s', video_id, action_type, exc)
            return None
        raw_categories = data.get('categories') if isinstance(data, dict) else None
        if not isinstance(raw_categories, list):
            return None
        reason = _as_text(data.get('reason'))
        locks = [Lock(category=_as_text(category), reason=reason) for category in raw_categories if category]
        return locks or None

    groups = {'skip': None, 'mute': None, 'full': None}
    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = {executor.submit(load, action_type): action_type for action_type in groups}
        for future, action_type in futures.items():
            groups[action_type] = future.result()

    return {
        'skip': groups['skip'],
        'mute': groups['mute'],
        'full': groups['full'],
    }


def fetch_segment(segment_uuid: str, *, client=None) -> Segment:
    api = client or get_client()
    raw = api.segment_info(segment_uuid)
    for field in ('UUID', 'videoID', 'userID'):
        if not _as_text(raw.get(field)):
            raise SponsorBlockApiUnavailable(
                f'SponsorBlock API returned incomplete segmentInfo: missing {field}'
            )
    return parse_info_segment(raw)


def fetch_user(
    user_id: str,
    *,
    include_stats: bool = False,
    include_last_segment: bool = False,
    client=None,
) -> User:
    api = client or get_client()
    info = get_user_info_cached(user_id, api)

    stats = None
    if include_stats:
        try:
            stats = api.user_stats(
                user_id,
                fetch_category_stats=True,
                fetch_action_type_stats=True,
            )
        except SponsorBlockApiError as exc:
            logger.warning('Could not load userStats for %s: %s', user_id, exc)

    last_segment = None
    recent_submissions: list[Submission] = []
    if include_last_segment:
        try:
            recent_submissions = _parse_recent_submissions(api.contribution_stats(user_id))
        except SponsorBlockApiError as exc:
            # Older compatible servers do not implement contributionStats;
            # fall back to the single lastSegmentID from userInfo.
            logger.warning('Could not load contributionStats for %s: %s', user_id, exc)
        if not recent_submissions:
            last_segment_id = _as_text(info.get('lastSegmentID') or info.get('lastSegmentId'))
            if last_segment_id:
                try:
                    last_segment = fetch_segment(last_segment_id, client=api)
                except SponsorBlockApiError as exc:
                    logger.warning('Could not load last segment %s for %s: %s', last_segment_id, user_id, exc)

    return user_from_info(
        info,
        stats=stats,
        last_segment=last_segment,
        recent_submissions=recent_submissions,
    )


def fetch_username_matches(username: str, *, client=None) -> list[User]:
    api = client or get_client()
    raw_matches = api.search_users(username, exact=True)
    if not isinstance(raw_matches, list):
        return []

    ordered: list[tuple[str, str]] = []
    for raw in raw_matches:
        if not isinstance(raw, dict):
            continue
        user_id = _as_text(raw.get('userID'))
        if not user_id:
            continue
        fallback_name = _as_text(raw.get('userName')) or user_id
        ordered.append((user_id, fallback_name))

    resolved = resolve_user_summaries((user_id for user_id, _name in ordered), client=api)
    matches: list[User] = []
    for user_id, fallback_name in ordered:
        user = resolved.get(user_id)
        matches.append(user if user is not None else User(user_id=user_id, user_name=fallback_name))
    return matches


def _format_number(value) -> str:
    return f'{_as_int(value):,}'


def _format_days_from_minutes(value) -> str:
    minutes = _as_float(value)
    return f'{minutes / 60 / 24:,.2f}'


def _community_overview_tiles(community) -> list[dict]:
    """Build homepage tiles from the extension API's communityStats payload."""
    if not isinstance(community, dict):
        return []
    totals = community.get('totals')
    if not isinstance(totals, dict):
        return []
    today = _as_text(community.get('today'))
    suffix = f' ({today})' if today else ''
    tiles: list[dict] = []
    if totals.get('savedMs') is not None:
        days = _as_float(totals.get('savedMs')) / 86_400_000
        tiles.append({
            'label': '今日共省',
            'value': f'{days:,.2f} 天',
            'hint': f'社区今日统计的节省时间{suffix}',
        })
    if totals.get('skips') is not None:
        tiles.append({
            'label': '今日跳过',
            'value': f'{_format_number(totals.get("skips"))} 次',
            'hint': f'社区今日统计的跳过次数{suffix}',
        })
    if totals.get('contributors') is not None:
        tiles.append({
            'label': '今日贡献者',
            'value': f'{_format_number(totals.get("contributors"))} 人',
            'hint': f'社区今日参与贡献的用户数{suffix}',
        })
    return tiles


VALID_LEADERBOARD_SORTS = ('submissions', 'skips', 'saved')


def _overview_tiles(overview) -> list[dict]:
    """Build homepage tiles from the community mirror's ``overview`` payload."""
    if not isinstance(overview, dict):
        return []
    totals = overview.get('totals')
    if not isinstance(totals, dict):
        return []
    tiles: list[dict] = []
    if totals.get('skips') is not None:
        tiles.append({
            'label': '累计跳过',
            'value': f'{_format_number(totals.get("skips"))} 次',
            'hint': '全站累计被跳过的次数',
        })
    if totals.get('segments') is not None:
        tiles.append({
            'label': '累计提交',
            'value': f'{_format_number(totals.get("segments"))} 个片段',
            'hint': '全站已标记片段总量',
        })
    if totals.get('contributors') is not None:
        tiles.append({
            'label': '贡献用户',
            'value': f'{_format_number(totals.get("contributors"))} 人',
            'hint': '参与贡献的用户数',
        })
    if totals.get('videos') is not None:
        tiles.append({
            'label': '覆盖视频',
            'value': f'{_format_number(totals.get("videos"))} 个',
            'hint': '已标记片段的视频数量',
        })
    if totals.get('savedMs') is not None:
        days = _as_float(totals.get('savedMs')) / 86_400_000
        tiles.append({
            'label': '累计节省',
            'value': f'{days:,.2f} 天',
            'hint': '全站累计节省时间',
        })
    return tiles


def _overview_categories(overview) -> list[dict]:
    """Aggregate ``overview.categories`` into sorted UI breakdown rows."""
    if not isinstance(overview, dict):
        return []
    raw_categories = overview.get('categories')
    if not isinstance(raw_categories, list):
        return []
    merged: dict[str, int] = {}
    for item in raw_categories:
        if not isinstance(item, dict):
            continue
        raw_key = _as_text(item.get('category'))
        if not raw_key:
            continue
        key = normalize_category_key(raw_key)
        merged[key] = merged.get(key, 0) + _as_int(item.get('segments'))
    rows = [
        {'key': key, 'label': category_label(key), 'count': count}
        for key, count in merged.items()
        if count > 0
    ]
    rows.sort(key=lambda item: item['count'], reverse=True)
    return rows


def _overview_history(overview, *, limit: int = 7) -> list[dict]:
    """Format the latest ``limit`` daily entries from ``overview.history``."""
    if not isinstance(overview, dict):
        return []
    raw_history = overview.get('history')
    if not isinstance(raw_history, list):
        return []
    valid = [
        item for item in raw_history
        if isinstance(item, dict) and _as_text(item.get('date'))
    ]
    valid.sort(key=lambda item: _as_text(item.get('date')), reverse=True)
    rows: list[dict] = []
    for item in valid[:limit]:
        submissions = item.get('submissions')
        skips = item.get('skips')
        saved_ms = item.get('savedMs')
        rows.append({
            'date': _as_text(item.get('date')),
            'submissions_display': _format_number(submissions) if submissions is not None else '—',
            'skips_display': _format_number(skips) if skips is not None else '—',
            'saved_days_display': f'{_as_float(saved_ms) / 86_400_000:,.2f} 天' if saved_ms is not None else '—',
        })
    return rows


def _leaderboard_rows(payload) -> list[dict]:
    """Format ``leaderboard.rows`` for the homepage Top 10 table."""
    if not isinstance(payload, dict):
        return []
    raw_rows = payload.get('rows')
    if not isinstance(raw_rows, list):
        return []
    rows: list[dict] = []
    for item in raw_rows:
        if not isinstance(item, dict):
            continue
        user_id = _as_text(item.get('publicUserID'))
        user_name = _as_text(item.get('userName'))
        display_name = user_name if user_name and user_name != user_id else user_id
        rows.append({
            'rank': _as_int(item.get('rank')),
            'user_id': user_id,
            'user_name': user_name,
            'display_name': display_name,
            'submissions': _as_int(item.get('submissions')),
            'skips': _as_int(item.get('skips')),
            'saved_days_display': f'{_as_float(item.get("savedMs")) / 86_400_000:,.2f} 天',
        })
    return rows


def _fetch_overview_bundle(api) -> tuple[list[dict], str | None, dict | None, bool]:
    """Fetch homepage overview tiles plus optional ``overview`` payload."""
    errors: list[str] = []
    total = None
    days = None

    with ThreadPoolExecutor(max_workers=2) as executor:
        total_future = executor.submit(api.get_total_stats, count_contributing_users=True)
        days_future = executor.submit(api.get_days_saved_formatted)
        try:
            total = total_future.result()
        except SponsorBlockApiError as exc:
            logger.warning('Could not load getTotalStats: %s', exc)
            errors.append('total')
        try:
            days = days_future.result()
        except SponsorBlockApiError as exc:
            logger.warning('Could not load getDaysSavedFormatted: %s', exc)
            errors.append('days')

    tiles: list[dict] = []
    days_text = ''
    if isinstance(days, dict):
        raw_days = days.get('daysSaved')
        if raw_days is not None and str(raw_days).strip():
            try:
                days_text = f'{float(raw_days):,.2f}'
            except (TypeError, ValueError):
                days_text = str(raw_days).strip()
    minutes_saved = None

    if isinstance(total, dict):
        if total.get('viewCount') is not None:
            tiles.append({
                'label': '累计跳过',
                'value': f'{_format_number(total.get("viewCount"))} 次',
                'hint': '所有片段累计被跳过的次数',
            })
        if total.get('totalSubmissions') is not None:
            tiles.append({
                'label': '累计提交',
                'value': f'{_format_number(total.get("totalSubmissions"))} 个片段',
                'hint': '公开片段提交总量',
            })
        minutes_saved = total.get('minutesSaved')
        if total.get('activeUsers') is not None and _as_int(total.get('activeUsers')) > 0:
            tiles.append({
                'label': '活跃用户',
                'value': f'{_format_number(total.get("activeUsers"))} 人',
                'hint': '扩展商店统计的公开安装量',
            })
        if total.get('userCount') is not None and _as_int(total.get('userCount')) > 0:
            tiles.append({
                'label': '贡献用户',
                'value': f'{_format_number(total.get("userCount"))} 人',
                'hint': '参与提交的用户数',
            })
        if not tiles:
            errors.append('total')

    if not days_text and minutes_saved is not None:
        days_text = _format_days_from_minutes(minutes_saved)
    if days_text:
        tiles.append({
            'label': '累计节省',
            'value': f'{days_text} 天',
            'hint': '按观看次数估算的节省时间',
        })

    overview_payload: dict | None = None
    if not tiles and not days_text:
        try:
            candidate = api.get_overview()
        except SponsorBlockApiError as exc:
            logger.warning('Could not load overview fallback: %s', exc)
        else:
            overview_tiles = _overview_tiles(candidate)
            if overview_tiles:
                tiles = overview_tiles
                overview_payload = candidate
                errors = []

    used_community_fallback = False
    if not tiles and not days_text:
        try:
            community_tiles = _community_overview_tiles(api.get_community_stats())
        except SponsorBlockApiError as exc:
            logger.warning('Could not load communityStats fallback: %s', exc)
        else:
            if community_tiles:
                tiles = community_tiles
                used_community_fallback = True
                errors = []

    error_message = None
    if errors:
        error_message = '部分平台统计暂时无法从 SponsorBlock API 获取.'
    return tiles, error_message, overview_payload, used_community_fallback


def fetch_overview_stats(*, client=None) -> tuple[list[dict], str | None]:
    """Return homepage tiles plus an optional non-blocking error message."""
    api = client or get_client()
    tiles, error_message, _, _ = _fetch_overview_bundle(api)
    return tiles, error_message


def fetch_home_dashboard(
    *,
    client=None,
    rank_sort: str = 'submissions',
    rank_page: int = 1,
    leaderboard_limit: int = 10,
) -> dict[str, Any]:
    """Return overview, today stats, category breakdown, 7-day history, and leaderboard."""
    api = client or get_client()
    normalized_sort = rank_sort if rank_sort in VALID_LEADERBOARD_SORTS else 'submissions'
    normalized_page = max(1, _as_int(rank_page, 1))
    tiles, error_message, overview_payload, used_community_fallback = _fetch_overview_bundle(api)

    today_stats: list[dict] = []
    if tiles and not used_community_fallback:
        try:
            today_stats = _community_overview_tiles(api.get_community_stats())
        except SponsorBlockApiError as exc:
            logger.warning('Could not load communityStats: %s', exc)

    leaderboard_rows: list[dict] = []
    leaderboard_page = normalized_page
    leaderboard_total = 0
    leaderboard_total_pages = 1
    try:
        leaderboard_payload = api.get_leaderboard(
            sort=normalized_sort,
            page=normalized_page,
            limit=leaderboard_limit,
        )
        leaderboard_rows = _leaderboard_rows(leaderboard_payload)
        pagination = leaderboard_payload.get('pagination') if isinstance(leaderboard_payload, dict) else None
        if isinstance(pagination, dict):
            leaderboard_page = max(1, _as_int(pagination.get('page'), normalized_page))
            leaderboard_total = max(0, _as_int(pagination.get('total'), len(leaderboard_rows)))
            leaderboard_total_pages = max(1, _as_int(pagination.get('totalPages'), 1))
        else:
            leaderboard_total = len(leaderboard_rows)
    except SponsorBlockApiError as exc:
        logger.warning('Could not load leaderboard: %s', exc)

    return {
        'overview_stats': tiles,
        'today_stats': today_stats,
        'stat_error': error_message,
        'overview_categories': _overview_categories(overview_payload),
        'overview_history': _overview_history(overview_payload, limit=7),
        'leaderboard_rows': leaderboard_rows,
        'leaderboard_sort': normalized_sort,
        'leaderboard_page': leaderboard_page,
        'leaderboard_total': leaderboard_total,
        'leaderboard_total_pages': leaderboard_total_pages,
        'leaderboard_has_previous': leaderboard_page > 1,
        'leaderboard_has_next': leaderboard_page < leaderboard_total_pages,
    }
