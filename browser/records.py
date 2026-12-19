# SPDX-License-Identifier: AGPL-3.0-or-later
"""View models and presentation helpers for data returned by the SponsorBlock API."""
from __future__ import annotations

import datetime
import math
from dataclasses import dataclass, field
from typing import Any

from .categories import action_type_label, category_label

CHINA_TZ = datetime.timezone(datetime.timedelta(hours=8))

ACTION_ICONS = {
    'skip': '⏭️',
    'mute': '🔇',
    'full': '♾️',
    'poi': '✨️',
}


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return number if math.isfinite(number) else default


def format_timecode(value: float, *, milliseconds: bool = True) -> str:
    """Format seconds as mm:ss.SSS (minutes can exceed 59)."""
    total_ms = int(round(abs(_as_float(value)) * 1000))
    minutes = total_ms // 60_000
    seconds = (total_ms // 1000) % 60
    if milliseconds:
        text = f'{minutes:02d}:{seconds:02d}.{total_ms % 1000:03d}'
    else:
        text = f'{minutes:02d}:{seconds:02d}'
    return f'-{text}' if value < 0 else text


def format_duration(value: float) -> str:
    """Format a video duration compactly as H:MM:SS or MM:SS."""
    seconds = max(0, int(round(_as_float(value))))
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f'{hours}:{minutes:02d}:{secs:02d}'
    return f'{minutes:02d}:{secs:02d}'


def format_submitted(timestamp_ms: Any) -> str:
    try:
        value = float(timestamp_ms)
    except (TypeError, ValueError, OverflowError):
        return '—'
    if not math.isfinite(value) or value <= 0:
        return '—'
    try:
        return datetime.datetime.fromtimestamp(value / 1000, tz=CHINA_TZ).strftime('%Y-%m-%d %H:%M:%S')
    except (OverflowError, OSError, ValueError):
        return '—'


def format_saved_ms(value: Any) -> str:
    """Format a saved-time duration in milliseconds for contribution views."""
    ms = max(0, _as_int(value))
    if ms < 1_000:
        return '0 秒'
    if ms < 60_000:
        return f'{round(ms / 1000)} 秒'
    if ms < 3_600_000:
        minutes = f'{ms / 60_000:.1f}'.rstrip('0').rstrip('.')
        return f'{minutes} 分钟'
    if ms < 86_400_000:
        hours = f'{ms / 3_600_000:.1f}'.rstrip('0').rstrip('.')
        return f'{hours} 小时'
    days = f'{ms / 86_400_000:.2f}'.rstrip('0').rstrip('.')
    return f'{days} 天'


@dataclass
class Segment:
    uuid: str
    video_id: str
    cid: str = ''
    start_time: float = 0.0
    end_time: float = 0.0
    category: str = ''
    action_type: str = ''
    votes: int = 0
    views: int = 0
    locked: int = 0
    hidden: int = 0
    shadow_hidden: int = 0
    description: str = ''
    time_submitted: int = 0
    video_duration: float = 0.0
    user_id: str = ''
    user_name: str | None = None
    user_is_vip: bool = False
    user_agent: str = ''
    reputation: int = 0
    hashed_video_id: str = ''
    active_in_skip: bool | None = None

    @property
    def video_linkable(self) -> bool:
        """Whether ``video_id`` can be reversed into the app's video route.

        The URL pattern uses a ``str`` converter, which rejects ``/``. Upstream
        data with a malformed video ID is rendered as plain text instead.
        """
        return bool(self.video_id) and '/' not in self.video_id

    @property
    def length(self) -> float:
        return self.end_time - self.start_time

    @property
    def length_display(self) -> str:
        return format_timecode(self.length)

    @property
    def start_display(self) -> str:
        return format_timecode(self.start_time)

    @property
    def end_display(self) -> str:
        return format_timecode(self.end_time)

    @property
    def submitted_display(self) -> str:
        return format_submitted(self.time_submitted)

    @property
    def video_duration_display(self) -> str:
        if self.video_duration <= 0:
            return '—'
        return format_duration(self.video_duration)

    @property
    def category_display(self) -> str:
        return category_label(self.category)

    @property
    def action_icon(self) -> str:
        return ACTION_ICONS.get(self.action_type, '—')

    @property
    def action_label(self) -> str:
        return action_type_label(self.action_type)

    @property
    def hidden_display(self) -> str:
        if self.hidden:
            return '❌'
        if self.active_in_skip is False:
            return '✅'
        return '—'

    @property
    def hidden_title(self) -> str:
        if self.hidden == 2:
            return '该片段被自动审核机制隐藏'
        if self.hidden:
            return '该片段因视频时长变化被隐藏'
        if self.active_in_skip is False:
            return '未在 skipSegments 中返回 (已隐藏或未生效)'
        return ''

    @property
    def shadow_hidden_display(self) -> str:
        return '❌' if self.shadow_hidden else '—'


@dataclass
class Lock:
    category: str
    reason: str = ''

    @property
    def category_display(self) -> str:
        return category_label(self.category)


@dataclass
class User:
    user_id: str
    user_name: str = ''
    vip: bool = False
    minutes_saved: float = 0.0
    segment_count: int = 0
    ignored_segment_count: int = 0
    view_count: int = 0
    ignored_view_count: int = 0
    warnings: int = 0
    warning_reasons: list[str] = field(default_factory=list)
    reputation: float = 0.0
    last_segment_id: str | None = None
    permissions: dict[str, Any] = field(default_factory=dict)
    category_stats: list[dict[str, Any]] = field(default_factory=list)
    action_type_stats: list[dict[str, Any]] = field(default_factory=list)
    last_segment: Segment | None = None
    recent_submissions: list[Submission] = field(default_factory=list)
    contribution: ContributionStats | None = None

    @property
    def has_custom_username(self) -> bool:
        return bool(self.user_name) and self.user_name != self.user_id

    @property
    def display_name(self) -> str:
        return self.user_name or self.user_id


@dataclass
class Submission:
    """One entry from ``contributionStats.recentSubmissions``."""

    uuid: str
    video_id: str
    cid: str = ''
    part: int | None = None
    title: str = ''
    start_time: float = 0.0
    end_time: float = 0.0
    category: str = ''
    action_type: str = ''
    skips: int = 0
    time_submitted: int = 0
    status: str = ''
    positive: bool = False

    @property
    def length(self) -> float:
        return self.end_time - self.start_time

    @property
    def length_display(self) -> str:
        return format_timecode(self.length)

    @property
    def start_display(self) -> str:
        return format_timecode(self.start_time)

    @property
    def end_display(self) -> str:
        return format_timecode(self.end_time)

    @property
    def submitted_display(self) -> str:
        return format_submitted(self.time_submitted)

    @property
    def category_display(self) -> str:
        return category_label(self.category)

    @property
    def action_icon(self) -> str:
        return ACTION_ICONS.get(self.action_type, '—')

    @property
    def action_label(self) -> str:
        return action_type_label(self.action_type)

    @property
    def is_full_video(self) -> bool:
        return self.action_type == 'full'

    @property
    def status_display(self) -> str:
        return {
            'visible': '正常生效',
            'hidden': '已隐藏',
        }.get(self.status, '—')

    @property
    def video_linkable(self) -> bool:
        """Whether ``video_id`` can be reversed into the app's video route."""
        return bool(self.video_id) and '/' not in self.video_id


@dataclass
class TopSegment:
    """One ranked segment from ``contributionStats.topSegments``."""

    uuid: str
    video_id: str
    cid: str = ''
    part: int | None = None
    title: str = ''
    start_time: float = 0.0
    end_time: float = 0.0
    category: str = ''
    skips: int = 0
    saved_ms: int = 0

    @property
    def video_linkable(self) -> bool:
        return bool(self.video_id) and '/' not in self.video_id

    @property
    def title_display(self) -> str:
        return self.title or self.video_id

    @property
    def start_display(self) -> str:
        return format_timecode(self.start_time)

    @property
    def end_display(self) -> str:
        return format_timecode(self.end_time)

    @property
    def category_display(self) -> str:
        return category_label(self.category)

    @property
    def saved_display(self) -> str:
        return format_saved_ms(self.saved_ms)

    @property
    def skips_display(self) -> str:
        return f'{self.skips:,}'


@dataclass
class CalendarDay:
    """One day cell in the contribution submission calendar."""

    date: str
    count: int = 0
    level: int = 0
    is_future: bool = False
    is_today: bool = False
    tooltip: str = ''
    detail: str = ''


@dataclass
class ContributionStats:
    """Presentation model built from the extended ``contributionStats`` payload."""

    year: int = 0
    today: str = ''
    detail_start: str = ''
    today_submissions_hint: str = ''
    today_saved_hint: str = ''
    today_skips_hint: str = ''
    extra_stat_tiles: list[dict[str, Any]] = field(default_factory=list)
    top_segments: dict[str, list[TopSegment]] = field(default_factory=dict)
    historical_top_segments: dict[str, list[TopSegment]] = field(default_factory=dict)
    calendar_weeks: list[list[CalendarDay | None]] = field(default_factory=list)
    calendar_month_labels: list[str] = field(default_factory=list)
    calendar_total: int = 0
    calendar_active_days: int = 0
    calendar_today_detail: str = ''
    category_title: str = ''
    category_range: str = ''
    category_contributions: list[dict[str, Any]] = field(default_factory=list)
    trend_bars: list[dict[str, Any]] = field(default_factory=list)
    trend_start: str = ''
    trend_end: str = ''
    trend_total_saved: str = ''
    trend_total_skips: int = 0
    trend_has_data: bool = False
    footnote: str = ''

    @property
    def has_top_segments(self) -> bool:
        return bool(self.top_segments or self.historical_top_segments)

    @property
    def has_sections(self) -> bool:
        return bool(
            self.has_top_segments
            or self.calendar_weeks
            or self.category_contributions
            or self.trend_bars
        )

    @property
    def has_any_data(self) -> bool:
        return bool(
            self.has_sections
            or self.extra_stat_tiles
            or self.today_submissions_hint
            or self.today_saved_hint
            or self.today_skips_hint
        )


@dataclass
class SegmentPage:
    segments: list[Segment]
    total_count: int
    page: int
    page_size: int
    total_pages: int = 1
    all_segments: list[Segment] | None = None

    @property
    def page_number(self) -> int:
        return self.page

    @property
    def page_has_previous(self) -> bool:
        return self.page > 1

    @property
    def page_has_next(self) -> bool:
        return self.page < self.total_pages

    @property
    def page_previous(self) -> int:
        return max(1, self.page - 1)

    @property
    def page_next(self) -> int:
        return min(self.total_pages, self.page + 1)

    @property
    def has_previous(self) -> bool:
        return self.page_has_previous

    @property
    def has_next(self) -> bool:
        return self.page_has_next


def compute_total_pages(total_count: int, page_size: int) -> int:
    if page_size <= 0:
        return 1
    return max(1, math.ceil(max(0, total_count) / page_size))
