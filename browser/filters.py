# SPDX-License-Identifier: AGPL-3.0-or-later
"""Query-string parsing for the API-backed segment search filters."""
from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlencode

from .categories import (
    ACTION_TYPE_CHOICES,
    ACTION_TYPE_LABELS,
    CATEGORY_LABELS,
    category_api_values,
    normalize_category_key,
)

STATUS_VALUES = ('', 'true', 'false')
# searchSegments defaults actionTypes to ["skip"] on the server. The browser
# treats an empty action-type selection as "all", so send all four explicitly.
# (The extension API rejects the legacy "chapter" action type with HTTP 400.)
DEFAULT_ACTION_TYPES = tuple(value for value, _label in ACTION_TYPE_CHOICES)
DEFAULT_MIN_VOTES = -9999


def default_api_kwargs() -> dict:
    """Parameters needed on every unfiltered searchSegments request."""
    return {
        'action_types': list(DEFAULT_ACTION_TYPES),
        'min_votes': DEFAULT_MIN_VOTES,
    }


def _getlist(query, key: str) -> list[str]:
    if hasattr(query, 'getlist'):
        return [str(value) for value in query.getlist(key)]
    value = query.get(key)
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value]
    return [str(value)]


@dataclass
class SearchFilters:
    categories: tuple[str, ...] = ()
    action_types: tuple[str, ...] = ()
    min_votes: int | None = None
    max_votes: int | None = None
    min_views: int | None = None
    max_views: int | None = None
    locked: bool | None = None
    hidden: bool | None = None
    ignored: bool | None = None
    user: str = ''
    page: int = 1
    values: dict = field(default_factory=dict)
    error: str | None = None

    def api_kwargs(self) -> dict:
        """Keyword arguments for SponsorBlockApiClient.search_segments (without page)."""
        kwargs = default_api_kwargs()
        if self.action_types:
            kwargs['action_types'] = list(self.action_types)
        if self.categories:
            kwargs['categories'] = category_api_values(self.categories)
        if self.min_votes is not None:
            kwargs['min_votes'] = self.min_votes
        if self.max_votes is not None:
            kwargs['max_votes'] = self.max_votes
        if self.min_views is not None:
            kwargs['min_views'] = self.min_views
        if self.max_views is not None:
            kwargs['max_views'] = self.max_views
        if self.locked is not None:
            kwargs['locked'] = self.locked
        if self.hidden is not None:
            kwargs['hidden'] = self.hidden
        if self.ignored is not None:
            kwargs['ignored'] = self.ignored
        return kwargs

    def has_active_filters(self) -> bool:
        return any((
            self.categories,
            self.action_types,
            self.min_votes is not None,
            self.max_votes is not None,
            self.min_views is not None,
            self.max_views is not None,
            self.locked is not None,
            self.hidden is not None,
            self.ignored is not None,
            bool(self.user),
        ))

    def _canonical_params(self) -> list[tuple[str, str]]:
        params: list[tuple[str, str]] = []
        for key, value in (
            ('minVotes', self.min_votes),
            ('maxVotes', self.max_votes),
            ('minViews', self.min_views),
            ('maxViews', self.max_views),
        ):
            if value is not None:
                params.append((key, str(value)))
        for value in self.categories:
            params.append(('category', value))
        for value in self.action_types:
            params.append(('actionType', value))
        for key, value in (('locked', self.locked), ('hidden', self.hidden), ('ignored', self.ignored)):
            if value is not None:
                params.append((key, 'true' if value else 'false'))
        if self.user:
            params.append(('user', self.user))
        return params

    def page_url(self, page: int) -> str:
        params = self._canonical_params()
        params.append(('page', str(page)))
        return '?' + urlencode(params)


def _parse_int(raw: str, label: str, errors: list[str]) -> int | None:
    text = raw.strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        errors.append(f'{label}必须是整数')
        return None


def _parse_status(raw: str) -> bool | None:
    if raw == 'true':
        return True
    if raw == 'false':
        return False
    return None


def parse_search_filters(query) -> SearchFilters:
    errors: list[str] = []

    raw_min_votes = (query.get('minVotes') or '').strip()
    raw_max_votes = (query.get('maxVotes') or '').strip()
    raw_min_views = (query.get('minViews') or '').strip()
    raw_max_views = (query.get('maxViews') or '').strip()

    min_votes = _parse_int(raw_min_votes, '票数下限', errors)
    max_votes = _parse_int(raw_max_votes, '票数上限', errors)
    min_views = _parse_int(raw_min_views, '观看下限', errors)
    max_views = _parse_int(raw_max_views, '观看上限', errors)

    categories: list[str] = []
    for value in _getlist(query, 'category'):
        key = normalize_category_key(value)
        if key in CATEGORY_LABELS and key not in categories:
            categories.append(key)

    action_types: list[str] = []
    for value in _getlist(query, 'actionType'):
        if value in ACTION_TYPE_LABELS and value not in action_types:
            action_types.append(value)

    locked_raw = (query.get('locked') or '').strip()
    hidden_raw = (query.get('hidden') or '').strip()
    ignored_raw = (query.get('ignored') or '').strip()
    user_raw = (query.get('user') or '').strip()
    if locked_raw not in STATUS_VALUES:
        locked_raw = ''
    if hidden_raw not in STATUS_VALUES:
        hidden_raw = ''
    if ignored_raw not in STATUS_VALUES:
        ignored_raw = ''

    try:
        page = int((query.get('page') or '1').strip())
    except ValueError:
        page = 1
    if page < 1:
        page = 1

    values = {
        'minVotes': raw_min_votes,
        'maxVotes': raw_max_votes,
        'minViews': raw_min_views,
        'maxViews': raw_max_views,
        'category': categories,
        'actionType': action_types,
        'locked': locked_raw,
        'hidden': hidden_raw,
        'ignored': ignored_raw,
        'user': user_raw,
    }
    error = None
    if errors:
        error = '筛选参数无效: ' + '; '.join(errors) + '.'

    return SearchFilters(
        categories=tuple(categories),
        action_types=tuple(action_types),
        min_votes=min_votes,
        max_votes=max_votes,
        min_views=min_views,
        max_views=max_views,
        locked=_parse_status(locked_raw),
        hidden=_parse_status(hidden_raw),
        ignored=_parse_status(ignored_raw),
        user=user_raw,
        page=page,
        values=values,
        error=error,
    )
