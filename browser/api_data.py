# SPDX-License-Identifier: AGPL-3.0-or-later
"""High-level data loading and view-model conversion on top of the API client."""
from __future__ import annotations

import datetime
import logging
import math
import re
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
    leaderboard_category_api_value,
    normalize_category_key,
)
from .filters import SearchFilters, default_api_kwargs
from .records import (
    CHINA_TZ,
    CalendarDay,
    ContributionStats,
    Lock,
    Segment,
    SegmentPage,
    Submission,
    TopSegment,
    User,
    compute_total_pages,
    format_saved_ms,
)

logger = logging.getLogger(__name__)

USER_CACHE_PREFIX = 'bsb:user-info:v2:'
CATEGORY_ORDER = {name: index for index, (name, _label) in enumerate(CATEGORY_CHOICES)}
ACTION_TYPE_ORDER = {name: index for index, (name, _label) in enumerate(ACTION_TYPE_CHOICES)}
ISO_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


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


def _parse_iso_date(value) -> datetime.date | None:
    text = _as_text(value)
    if not ISO_DATE_RE.match(text):
        return None
    try:
        return datetime.date.fromisoformat(text)
    except ValueError:
        return None


def _format_generated_at(value) -> str:
    text = _as_text(value)
    if not text:
        return ''
    try:
        parsed = datetime.datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        return ''
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed.astimezone(CHINA_TZ).strftime('%Y-%m-%d %H:%M')


def _parse_top_segments(raw_segments) -> dict[str, list[TopSegment]]:
    """Parse ``topSegments`` / ``historicalTopSegments`` payloads."""
    if not isinstance(raw_segments, dict):
        return {}
    parsed: dict[str, list[TopSegment]] = {}
    for key in ('bySkips', 'bySavedMs'):
        raw_items = raw_segments.get(key)
        if not isinstance(raw_items, list):
            continue
        items: list[TopSegment] = []
        for raw in raw_items[:10]:
            if not isinstance(raw, dict):
                continue
            segment_uuid = _as_text(raw.get('uuid') or raw.get('UUID'))
            video_id = _as_text(raw.get('videoID'))
            if not segment_uuid or not video_id or '/' in video_id:
                continue
            part = _as_int(raw.get('part'))
            items.append(TopSegment(
                uuid=segment_uuid,
                video_id=video_id,
                cid=_as_text(raw.get('cid')),
                part=part if part > 0 else None,
                title=_as_text(raw.get('title')),
                start_time=_as_float(raw.get('startTime')),
                end_time=_as_float(raw.get('endTime')),
                category=_as_text(raw.get('category')),
                skips=max(0, _as_int(raw.get('skips'))),
                saved_ms=max(0, _as_int(raw.get('savedMs'))),
            ))
        parsed[key] = items
    return parsed


def _parse_impact(raw_impact) -> tuple[dict[str, dict], list[tuple[str, dict]]]:
    """Parse daily impact entries keyed by date, preserving their order."""
    if not isinstance(raw_impact, list):
        return {}, []
    by_date: dict[str, dict] = {}
    ordered: list[tuple[str, dict]] = []
    for raw in raw_impact:
        if not isinstance(raw, dict):
            continue
        date_text = _as_text(raw.get('date'))
        parsed_date = _parse_iso_date(date_text)
        if parsed_date is None:
            continue
        status = _as_text(raw.get('status')).lower()
        if status not in ('complete', 'partial', 'unavailable'):
            continue
        entry: dict = {'status': status, 'skips': None, 'saved_ms': None}
        if status in ('complete', 'partial'):
            if raw.get('skips') is not None:
                entry['skips'] = max(0, _as_int(raw.get('skips')))
            if raw.get('savedMs') is not None:
                entry['saved_ms'] = max(0, _as_int(raw.get('savedMs')))
            if entry['skips'] is None and entry['saved_ms'] is None:
                entry['status'] = 'unavailable'
        entry['date'] = date_text
        by_date[date_text] = entry
        ordered.append((date_text, entry))
    ordered.sort(key=lambda item: item[0])
    return by_date, ordered


def _impact_text(entry: dict | None) -> str:
    """Describe one day's impact values, or an empty string when unavailable."""
    if not isinstance(entry, dict) or entry.get('status') not in ('complete', 'partial'):
        return ''
    parts: list[str] = []
    if entry.get('skips') is not None:
        parts.append(f'当天全部片段被跳过 {entry["skips"]:,} 次')
    if entry.get('saved_ms') is not None:
        parts.append(f'节省 {format_saved_ms(entry["saved_ms"])}')
    if not parts:
        return ''
    text = ' · '.join(parts)
    if entry.get('status') == 'partial':
        text += ' (今日截至当前)'
    return text


def _day_level(count: int, max_count: int) -> int:
    """Scale a day's submission count into 0..4 relative to the year's peak."""
    if count <= 0 or max_count <= 0:
        return 0
    ratio = count / max_count
    if ratio <= 0.25:
        return 1
    if ratio <= 0.5:
        return 2
    if ratio <= 0.75:
        return 3
    return 4


def _build_calendar(
    raw: dict,
    *,
    year: int,
    today_text: str,
    today_date: datetime.date | None,
    impact_by_date: dict[str, dict],
) -> tuple[list[list[CalendarDay | None]], list[str], int, int, str]:
    """Build a Monday-first yearly calendar heatmap and its default detail."""
    raw_submissions = raw.get('submissions')
    if not isinstance(raw_submissions, list) or not 2000 <= year <= 2100:
        return [], [], 0, 0, ''
    counts: dict[str, int] = {}
    for item in raw_submissions:
        if not isinstance(item, dict):
            continue
        date_text = _as_text(item.get('date'))
        if _parse_iso_date(date_text) is None:
            continue
        counts[date_text] = counts.get(date_text, 0) + max(0, _as_int(item.get('count')))

    if today_date is None:
        today_date = max((_parse_iso_date(date_text) for date_text in counts), default=None)
    if today_date is None:
        today_date = datetime.date(year, 12, 31)
    if not today_text:
        today_text = today_date.isoformat()

    first_day = datetime.date(year, 1, 1)
    last_day = datetime.date(year, 12, 31)
    year_prefix = f'{year:04d}-'
    max_count = max(
        (value for date_text, value in counts.items() if date_text.startswith(year_prefix)),
        default=0,
    )
    cells: list[CalendarDay | None] = [None] * first_day.weekday()
    total = 0
    active_days = 0
    day = first_day
    selected_detail = ''
    while day <= last_day:
        date_text = day.isoformat()
        count = counts.get(date_text, 0)
        if count:
            total += count
            active_days += 1
        is_future = day > today_date
        is_today = day == today_date
        impact_text = _impact_text(impact_by_date.get(date_text))
        if is_future:
            tooltip = f'{date_text}: 未来日期'
            detail = f'{date_text} · 尚未到来'
        else:
            base = f'{date_text}: 提交 {count:,} 个片段'
            detail_base = f'{date_text} · 提交 {count:,} 个片段'
            if impact_text:
                tooltip = f'{base} · {impact_text}'
                detail = f'{detail_base} · {impact_text}'
            else:
                tooltip = base
                detail = detail_base
        cells.append(CalendarDay(
            date=date_text,
            count=count,
            level=_day_level(count, max_count),
            is_future=is_future,
            is_today=is_today,
            tooltip=tooltip,
            detail=detail,
        ))
        if is_today or (day == last_day and not selected_detail and year < today_date.year):
            selected_detail = detail
        day += datetime.timedelta(days=1)
    while len(cells) % 7:
        cells.append(None)

    weeks = [cells[index:index + 7] for index in range(0, len(cells), 7)]
    month_labels: list[str] = []
    for week in weeks:
        label = ''
        for cell in week:
            if cell is not None and cell.date.endswith('-01'):
                label = f'{int(cell.date[5:7])}月'
                break
        month_labels.append(label)
    if not selected_detail:
        for week in reversed(weeks):
            for cell in reversed(week):
                if cell is not None and not cell.is_future:
                    selected_detail = cell.detail
                    break
            if selected_detail:
                break
    return weeks, month_labels, total, active_days, selected_detail


def _build_categories(
    raw_categories,
    *,
    detail_start: str,
    today: str,
) -> tuple[str, str, list[dict]]:
    if not isinstance(raw_categories, list):
        return '', '', []
    merged: dict[str, dict[str, int]] = {}
    for item in raw_categories:
        if not isinstance(item, dict):
            continue
        raw_key = _as_text(item.get('category'))
        if not raw_key:
            continue
        key = normalize_category_key(raw_key)
        saved_ms = max(0, _as_int(item.get('savedMs')))
        skips = max(0, _as_int(item.get('skips')))
        if saved_ms == 0 and skips == 0:
            continue
        row = merged.setdefault(key, {'saved_ms': 0, 'skips': 0})
        row['saved_ms'] += saved_ms
        row['skips'] += skips
    if not merged:
        return '', '', []
    max_saved = max(row['saved_ms'] for row in merged.values())
    rows = []
    for key, row in merged.items():
        saved_ms = row['saved_ms']
        width = 0
        if max_saved > 0 and saved_ms > 0:
            width = max(4, round(saved_ms / max_saved * 100))
        rows.append({
            'key': key,
            'label': category_label(key),
            'saved_ms': saved_ms,
            'saved_display': format_saved_ms(saved_ms),
            'skips': row['skips'],
            'skips_display': f'{row["skips"]:,}',
            'width_pct': width,
        })
    rows.sort(key=lambda item: (item['saved_ms'], item['skips'], item['label']), reverse=True)
    start_date = _parse_iso_date(detail_start)
    end_date = _parse_iso_date(today)
    title = '近期分类贡献'
    range_label = ''
    if start_date and end_date and start_date <= end_date:
        range_label = detail_start if start_date == end_date else f'{detail_start} 至 {today}'
        if (end_date - start_date).days + 1 == 7:
            title = '近 7 日分类贡献'
    return title, range_label, rows


def _build_trend(raw_impact, today: str) -> tuple[list[dict], str, str, str, int, bool]:
    _, ordered = _parse_impact(raw_impact)
    if not ordered:
        return [], '', '', '', 0, False
    max_saved = max(
        (entry['saved_ms'] for _, entry in ordered
         if entry['status'] in ('complete', 'partial') and entry.get('saved_ms') is not None),
        default=0,
    )
    bars: list[dict] = []
    total_saved = 0
    total_skips = 0
    has_data = False
    for date_text, entry in ordered:
        status = entry.get('status')
        saved_ms = entry.get('saved_ms') if status in ('complete', 'partial') else None
        skips = entry.get('skips') if status in ('complete', 'partial') else None
        if saved_ms is not None:
            total_saved += saved_ms
            has_data = True
        if skips is not None:
            total_skips += skips
        if saved_ms is not None:
            height = 5
            if saved_ms > 0 and max_saved > 0:
                height = max(8, round(saved_ms / max_saved * 100))
            parts = []
            if saved_ms is not None:
                parts.append(f'节省 {format_saved_ms(saved_ms)}')
            if skips is not None:
                parts.append(f'被跳过 {skips:,} 次')
            tooltip = f'{date_text}: ' + ' · '.join(parts)
            if status == 'partial':
                tooltip += ' (今日截至当前)'
            is_available = True
        else:
            height = 5
            tooltip = f'{date_text}: 暂无数据'
            is_available = False
        bars.append({
            'date': date_text,
            'height_pct': height,
            'has_data': is_available,
            'tooltip': tooltip,
            'is_today': date_text == today,
        })
    return (
        bars,
        bars[0]['date'],
        bars[-1]['date'],
        format_saved_ms(total_saved) if has_data else '',
        total_skips,
        has_data,
    )


def _build_contribution_stats(raw) -> ContributionStats | None:
    """Convert a full ``contributionStats`` payload into a view model.

    Older compatible servers may only return ``recentSubmissions``; in that
    case ``None`` is returned so the user page keeps its previous layout.
    """
    if not isinstance(raw, dict):
        return None
    today = _as_text(raw.get('today'))
    today_date = _parse_iso_date(today)
    detail_start = _as_text(raw.get('detailStart'))
    generated_display = _format_generated_at(raw.get('generatedAt'))
    today_submissions = max(0, _as_int(raw.get('todaySubmissions')))
    impact_by_date, _ordered_impact = _parse_impact(raw.get('impact'))
    today_impact = impact_by_date.get(today) if today else None
    if today_impact and today_impact.get('status') not in ('complete', 'partial'):
        today_impact = None

    today_submissions_hint = f'今日 +{today_submissions:,} 个片段' if today_submissions > 0 else ''
    today_saved_hint = ''
    if today_impact and today_impact.get('saved_ms') is not None and today_impact['saved_ms'] > 0:
        today_saved_hint = f'今日 +{format_saved_ms(today_impact["saved_ms"])}'
    today_skips_hint = ''
    if today_impact and today_impact.get('skips') is not None and today_impact['skips'] > 0:
        today_skips_hint = f'今日 +{today_impact["skips"]:,} 次'

    extra_stat_tiles: list[dict] = []
    lifetime_raw = raw.get('lifetime')
    if isinstance(lifetime_raw, dict):
        lifetime = {
            key: max(0, _as_int(lifetime_raw.get(key)))
            for key in ('skipSegments', 'usedSegments', 'positiveSegments')
        }
        positive_hint = ''
        if lifetime['skipSegments'] > 0:
            positive_hint = f'{lifetime["usedSegments"]:,} / {lifetime["skipSegments"]:,} 个跳过片段被使用'
        extra_stat_tiles.append({
            'label': '获得好评',
            'value': f'{lifetime["positiveSegments"]:,} 个片段',
            'hint': positive_hint,
        })

    top_segments = _parse_top_segments(raw.get('topSegments'))
    historical_top_segments = _parse_top_segments(raw.get('historicalTopSegments'))

    year = _as_int(raw.get('year'))
    if not 2000 <= year <= 2100:
        raw_submissions = raw.get('submissions')
        years = []
        if isinstance(raw_submissions, list):
            for item in raw_submissions:
                if isinstance(item, dict):
                    parsed = _parse_iso_date(item.get('date'))
                    if parsed is not None:
                        years.append(parsed.year)
        if not years and today_date is not None:
            years.append(today_date.year)
        year = max(years) if years else 0
    (
        calendar_weeks,
        calendar_month_labels,
        calendar_total,
        calendar_active_days,
        calendar_today_detail,
    ) = _build_calendar(
        raw,
        year=year,
        today_text=today,
        today_date=today_date,
        impact_by_date=impact_by_date,
    )

    category_title, category_range, category_contributions = _build_categories(
        raw.get('categories'),
        detail_start=detail_start,
        today=today,
    )
    (
        trend_bars,
        trend_start,
        trend_end,
        trend_total_saved,
        trend_total_skips,
        trend_has_data,
    ) = _build_trend(raw.get('impact'), today)

    stats = ContributionStats(
        year=year,
        today=today,
        detail_start=detail_start,
        today_submissions_hint=today_submissions_hint,
        today_saved_hint=today_saved_hint,
        today_skips_hint=today_skips_hint,
        extra_stat_tiles=extra_stat_tiles,
        top_segments=top_segments,
        historical_top_segments=historical_top_segments,
        calendar_weeks=calendar_weeks,
        calendar_month_labels=calendar_month_labels,
        calendar_total=calendar_total,
        calendar_active_days=calendar_active_days,
        calendar_today_detail=calendar_today_detail,
        category_title=category_title,
        category_range=category_range,
        category_contributions=category_contributions,
        trend_bars=trend_bars,
        trend_start=trend_start,
        trend_end=trend_end,
        trend_total_saved=trend_total_saved,
        trend_total_skips=trend_total_skips,
        trend_has_data=trend_has_data,
    )
    if not stats.has_any_data:
        return None
    notes: list[str] = []
    if detail_start and today:
        notes.append(f'近期排行与分类统计自 {detail_start}.')
    if _as_text(raw.get('submissionBasis')) == 'existing_segments':
        notes.append('提交按现有片段统计.')
    if generated_display:
        notes.append(f'数据更新于 {generated_display} (Asia/Shanghai).')
    stats.footnote = '贡献数据来自 contributionStats. ' + ' '.join(notes) if notes else '贡献数据来自 contributionStats.'
    return stats


def user_from_info(
    info: dict,
    *,
    stats: dict | None = None,
    last_segment: Segment | None = None,
    recent_submissions: list[Submission] | None = None,
    contribution: ContributionStats | None = None,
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
        contribution=contribution,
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


MAX_SEGMENT_PAGES = 50


def _search_segments(client, video_id: str, api_page: int, api_kwargs: dict) -> dict:
    """Query searchSegments. The API page is zero-based, unlike the browser pages."""
    try:
        return client.search_segments(video_id, page=api_page, **api_kwargs)
    except SponsorBlockApiNotFound:
        return {'segmentCount': 0, 'page': api_page, 'segments': []}


def _segment_sort_key(segment: Segment) -> tuple[float, float, int]:
    return (segment.start_time, segment.end_time, segment.time_submitted)


def fetch_all_segments(
    video_id: str,
    api_kwargs: dict | None = None,
    *,
    client=None,
) -> list[Segment]:
    """Fetch all pages from ``searchSegments``, resolve users, and sort by start time."""
    api = client or get_client()
    kwargs = api_kwargs if api_kwargs is not None else default_api_kwargs()
    all_raw: list[dict] = []
    seen_uuids: set[str] = set()
    total_count = 0

    for api_page in range(MAX_SEGMENT_PAGES):
        data = _search_segments(api, video_id, api_page, kwargs)
        raw_segments = data.get('segments') if isinstance(data.get('segments'), list) else []
        if api_page == 0:
            total_count = max(0, _as_int(data.get('segmentCount'), len(raw_segments)))
        if not raw_segments:
            break
        added = 0
        for raw in raw_segments:
            if not isinstance(raw, dict):
                continue
            uuid = _as_text(raw.get('UUID'))
            if uuid:
                if uuid in seen_uuids:
                    continue
                seen_uuids.add(uuid)
            all_raw.append(raw)
            added += 1
        if added == 0:
            break
        if total_count and len(all_raw) >= total_count:
            break
        if api_page == 0 and total_count == 0:
            break
        if len(raw_segments) < settings.BSB_SEGMENT_PAGE_SIZE and len(all_raw) >= total_count:
            break

    segments = [parse_search_segment(raw, video_id) for raw in all_raw]
    users = resolve_user_summaries((segment.user_id for segment in segments), client=api)
    for segment in segments:
        _apply_user_summary(segment, users.get(segment.user_id))
    segments.sort(key=_segment_sort_key)
    return segments


def _filter_segments_by_user(segments: list[Segment], query: str) -> list[Segment]:
    needle = (query or '').strip().lower()
    if not needle:
        return segments
    return [
        segment for segment in segments
        if needle in (segment.user_id or '').lower()
        or (segment.user_name and needle in segment.user_name.lower())
    ]


def build_user_choices(segments: Iterable[Segment]) -> list[tuple[str, str]]:
    """Return sorted ``(user_id, display_label)`` choices for the submitter dropdown."""
    users: dict[str, str] = {}
    for segment in segments:
        if not segment.user_id:
            continue
        label = segment.user_name or segment.user_id
        if segment.user_id not in users or (users[segment.user_id] == segment.user_id and segment.user_name):
            users[segment.user_id] = label
    choices = list(users.items())
    choices.sort(key=lambda item: (item[1].lower(), item[0]))
    return choices


def fetch_segment_page(
    video_id: str,
    filters: SearchFilters,
    *,
    client=None,
) -> SegmentPage:
    api = client or get_client()
    page_size = settings.BSB_SEGMENT_PAGE_SIZE
    all_segments = fetch_all_segments(video_id, filters.api_kwargs(), client=api)
    filtered = _filter_segments_by_user(all_segments, filters.user)
    total_count = len(filtered)
    total_pages = compute_total_pages(total_count, page_size)
    page = min(max(1, filters.page), total_pages)
    start = (page - 1) * page_size
    page_segments = filtered[start:start + page_size]

    return SegmentPage(
        segments=page_segments,
        total_count=total_count,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
        all_segments=all_segments,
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


def summarize_segment_states(segments: Iterable[Segment]) -> dict[str, int]:
    """Count hidden, locked (pinned), and contributor stats across a segment iterable."""
    items = list(segments)
    hidden_flag_count = sum(1 for segment in items if segment.hidden)
    missing_from_skip_count = sum(
        1 for segment in items if not segment.hidden and segment.active_in_skip is False
    )
    locked_count = sum(1 for segment in items if segment.locked)
    contributor_count = len({segment.user_id for segment in items if segment.user_id})
    return {
        'hidden_count': hidden_flag_count + missing_from_skip_count,
        'hidden_flag_count': hidden_flag_count,
        'missing_from_skip_count': missing_from_skip_count,
        'locked_count': locked_count,
        'contributor_count': contributor_count,
    }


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
    raw_contribution = None
    if include_last_segment:
        try:
            raw_contribution = api.contribution_stats(user_id)
            recent_submissions = _parse_recent_submissions(raw_contribution)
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

    contribution = _build_contribution_stats(raw_contribution)
    return user_from_info(
        info,
        stats=stats,
        last_segment=last_segment,
        recent_submissions=recent_submissions,
        contribution=contribution,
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


def _overview_today_tiles(overview) -> list[dict]:
    """Build today's tiles from the latest ``overview.history`` entry."""
    if not isinstance(overview, dict):
        return []
    raw_history = overview.get('history')
    if not isinstance(raw_history, list):
        return []
    valid = [
        item for item in raw_history
        if isinstance(item, dict) and _as_text(item.get('date'))
    ]
    if not valid:
        return []
    latest = max(valid, key=lambda item: _as_text(item.get('date')))
    today = _as_text(latest.get('date'))
    suffix = f' ({today})' if today else ''
    tiles: list[dict] = []
    if latest.get('savedMs') is not None:
        days = _as_float(latest.get('savedMs')) / 86_400_000
        tiles.append({
            'label': '今日共省',
            'value': f'{days:,.2f} 天',
            'hint': f'社区今日统计的节省时间{suffix}',
        })
    if latest.get('skips') is not None:
        tiles.append({
            'label': '今日跳过',
            'value': f'{_format_number(latest.get("skips"))} 次',
            'hint': f'社区今日统计的跳过次数{suffix}',
        })
    if latest.get('submissions') is not None:
        tiles.append({
            'label': '今日提交',
            'value': f'{_format_number(latest.get("submissions"))} 个片段',
            'hint': f'社区今日统计的提交片段{suffix}',
        })
    return tiles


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
            'submissions_display': _format_number(item.get('submissions')),
            'skips_display': _format_number(item.get('skips')),
            'saved_days_display': f'{_as_float(item.get("savedMs")) / 86_400_000:,.2f} 天',
        })
    return rows


def build_player_segments(segments: Iterable[Segment]) -> list[dict]:
    """Return compact active skip segments for the embedded player skip hook.

    Only segments that should be skipped (actionType ``skip`` or empty legacy
    value) and that are present in ``skipSegments`` (``active_in_skip`` not
    False) are included. ``active_in_skip`` is None when ``skipSegments`` was
    unavailable, in which case the segment is kept.
    """
    items: list[dict] = []
    seen: set[str] = set()
    for segment in segments:
        if segment.hidden or segment.active_in_skip is False:
            continue
        action_type = (segment.action_type or '').strip()
        if action_type and action_type != 'skip':
            continue
        start = segment.start_time
        end = segment.end_time
        if not (math.isfinite(start) and math.isfinite(end)):
            continue
        start = round(max(0.0, start), 3)
        end = round(end, 3)
        if end <= start:
            continue
        uuid = (segment.uuid or '').strip()
        if uuid:
            if uuid in seen:
                continue
            seen.add(uuid)
        items.append({
            'u': uuid or f'seg-{len(items)}',
            's': start,
            'e': end,
        })
    items.sort(key=lambda item: (item['s'], item['e']))
    return items


def _fetch_overview_bundle(api) -> tuple[list[dict], str | None, dict | None, bool]:
    """Fetch homepage overview tiles plus optional ``overview`` payload.

    The upstream API exposes ``overview`` (the source of the ``/community``
    page) and no longer serves the legacy ``getTotalStats`` /
    ``getDaysSavedFormatted`` endpoints. Older SponsorBlock-compatible servers
    are still supported as a fallback when ``overview`` is unavailable.
    """
    tiles: list[dict] = []
    overview_payload: dict | None = None
    try:
        candidate = api.get_overview()
    except SponsorBlockApiError as exc:
        logger.warning('Could not load overview: %s', exc)
    else:
        overview_tiles = _overview_tiles(candidate)
        if overview_tiles:
            tiles = overview_tiles
            overview_payload = candidate

    errors: list[str] = []
    used_community_fallback = False
    if not tiles:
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
    rank_category: str = '',
    rank_page: int = 1,
    leaderboard_limit: int = 10,
) -> dict[str, Any]:
    """Return overview, today stats, category breakdown, 7-day history, and leaderboard."""
    api = client or get_client()
    normalized_sort = rank_sort if rank_sort in VALID_LEADERBOARD_SORTS else 'submissions'
    normalized_category = rank_category if rank_category in CATEGORY_LABELS else ''
    api_category = (
        leaderboard_category_api_value(normalized_category)
        if normalized_category
        else None
    )
    normalized_page = max(1, _as_int(rank_page, 1))
    tiles, error_message, overview_payload, used_community_fallback = _fetch_overview_bundle(api)

    today_stats: list[dict] = []
    if tiles and not used_community_fallback:
        if overview_payload is not None:
            today_stats = _overview_today_tiles(overview_payload)
        if not today_stats:
            try:
                today_stats = _community_overview_tiles(api.get_community_stats())
            except SponsorBlockApiError as exc:
                logger.warning('Could not load communityStats: %s', exc)

    leaderboard_rows: list[dict] = []
    leaderboard_page = normalized_page
    leaderboard_total = 0
    leaderboard_total_pages = 1
    try:
        try:
            leaderboard_payload = api.get_leaderboard(
                sort=normalized_sort,
                page=normalized_page,
                limit=leaderboard_limit,
                category=api_category,
            )
        except SponsorBlockApiBadRequest:
            if normalized_page <= 1:
                raise
            first_payload = api.get_leaderboard(
                sort=normalized_sort,
                page=1,
                limit=leaderboard_limit,
                category=api_category,
            )
            first_pagination = first_payload.get('pagination') if isinstance(first_payload, dict) else None
            first_total_pages = (
                max(1, _as_int(first_pagination.get('totalPages'), 1))
                if isinstance(first_pagination, dict)
                else 1
            )
            clamped_page = min(normalized_page, first_total_pages)
            if clamped_page == normalized_page:
                raise
            leaderboard_payload = api.get_leaderboard(
                sort=normalized_sort,
                page=clamped_page,
                limit=leaderboard_limit,
                category=api_category,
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
        'leaderboard_category': normalized_category,
        'leaderboard_category_choices': CATEGORY_CHOICES,
        'leaderboard_page': leaderboard_page,
        'leaderboard_total': leaderboard_total,
        'leaderboard_total_display': f'{leaderboard_total:,}',
        'leaderboard_total_pages': leaderboard_total_pages,
        'leaderboard_has_previous': leaderboard_page > 1,
        'leaderboard_has_next': leaderboard_page < leaderboard_total_pages,
    }
