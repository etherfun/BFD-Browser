# SPDX-License-Identifier: AGPL-3.0-or-later
"""Read-only, API-backed views for the SponsorBlock browser."""
from __future__ import annotations

import logging
import re
from urllib.parse import urlencode, urlparse, urlsplit

from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods

from .api_client import (
    SponsorBlockApiBadRequest,
    SponsorBlockApiError,
    SponsorBlockApiNotFound,
    get_client,
)
from .api_config import (
    API_COOKIE_MAX_AGE,
    API_COOKIE_NAME,
    get_api_base_state,
    get_effective_api_base,
    normalize_api_base,
    validate_api_base,
)
from .api_data import (
    apply_active_segment_uuids,
    build_player_segments,
    build_user_choices,
    fetch_active_segment_uuids,
    fetch_all_segments,
    fetch_home_dashboard,
    fetch_lock_groups,
    fetch_overview_stats,
    fetch_segment,
    fetch_segment_page,
    fetch_total_segment_count,
    fetch_user,
    fetch_username_matches,
    friendly_api_error,
    summarize_segment_states,
)
from .bili_player import BiliProxyError, fetch_bili_api, normalize_bili_api_path
from .categories import ACTION_TYPE_CHOICES, CATEGORY_CHOICES
from .filters import parse_search_filters

logger = logging.getLogger(__name__)

BVID_PATTERN = re.compile(r'^BV[0-9A-Za-z]{10}$')
VIDEO_PATH_PATTERN = re.compile(r'^/video/(BV[0-9A-Za-z]{10})(?:/|$)')
NOT_FOUND_MESSAGE = '未找到你要查找的内容, 请检查输入的 ID 或链接是否正确.'


def is_bvid(value: str) -> bool:
    return bool(BVID_PATTERN.fullmatch(value or ''))


def extract_video_id(value: str) -> str:
    """Accept a BVID or a B站 video URL and return the BVID."""
    raw = (value or '').strip()
    if is_bvid(raw):
        return raw

    candidate = raw
    if not candidate.startswith(('http://', 'https://')):
        candidate = 'https://' + candidate
    try:
        parsed = urlparse(candidate)
    except ValueError as exc:
        raise ValueError('无法解析视频链接') from exc
    host = (parsed.hostname or '').lower()
    if host == 'bilibili.com' or host.endswith('.bilibili.com'):
        match = VIDEO_PATH_PATTERN.match(parsed.path)
        if match:
            return match.group(1)
    raise ValueError('无法从输入中识别视频 ID')


def _api_client(request):
    return get_client(base_url=get_effective_api_base(request))


def _safe_next_url(value) -> str:
    """Return a safe local path to redirect to after saving, or ``''``."""
    raw = (value or '').strip()
    if not raw or len(raw) > 2048:
        return ''
    if not raw.startswith('/') or raw.startswith('//'):
        return ''
    if '\\' in raw or any(ord(char) < 0x20 or ord(char) == 0x7F for char in raw):
        return ''
    try:
        parts = urlsplit(raw)
    except ValueError:
        return ''
    if parts.scheme or parts.netloc:
        return ''
    settings_path = reverse('api_settings')
    if parts.path == settings_path or parts.path.startswith(settings_path):
        return ''
    return raw


def _setup_redirect(request):
    """Send first-time visitors to the API settings page when no API is set."""
    if get_api_base_state(request)['api_base_url']:
        return None
    query = {'setup': '1'}
    next_url = request.get_full_path()
    if next_url:
        query['next'] = next_url
    return redirect(reverse('api_settings') + '?' + urlencode(query))


def _search_error_context(request, search_error: str | None = None) -> dict:
    client = _api_client(request)
    rank_sort = (request.GET.get('rank_sort') or '').strip()
    rank_category = (request.GET.get('rank_category') or '').strip()
    raw_page = (request.GET.get('rank_page') or '').strip()
    try:
        rank_page = max(1, int(raw_page)) if raw_page else 1
    except ValueError:
        rank_page = 1
    context = fetch_home_dashboard(
        client=client,
        rank_sort=rank_sort,
        rank_category=rank_category,
        rank_page=rank_page,
    )
    context['search_error'] = search_error or ''
    return context


def _not_found_response(request, *, title: str, message: str, label: str = '未找到'):
    return render(
        request,
        'browser/404.html',
        {'label': label, 'title': title, 'message': message},
        status=404,
    )


def _error_response(request, exc: SponsorBlockApiError, *, message: str | None = None):
    if isinstance(exc, SponsorBlockApiNotFound):
        status = 404
    elif isinstance(exc, SponsorBlockApiBadRequest):
        status = 400
    else:
        status = 503
    context = {
        'message': message or friendly_api_error(exc),
        'status_code': status,
    }
    return render(request, 'browser/error.html', context, status=status)


def _table_context(filters, page) -> dict:
    return {
        'segments': page.segments,
        'segment_count': page.total_count,
        'filter_values': filters.values,
        'filter_error': filters.error,
        'category_choices': CATEGORY_CHOICES,
        'action_type_choices': ACTION_TYPE_CHOICES,
        'page_number': page.page,
        'total_pages': page.total_pages,
        'page_has_previous': page.page_has_previous,
        'page_has_next': page.page_has_next,
        'page_previous_url': filters.page_url(page.page_previous) if page.page_has_previous else '',
        'page_next_url': filters.page_url(page.page_next) if page.page_has_next else '',
    }


@require_GET
def index(request):
    setup = _setup_redirect(request)
    if setup is not None:
        return setup

    videoid = (request.GET.get('videoid') or '').strip()
    username = (request.GET.get('username') or '').strip()
    userid = (request.GET.get('userid') or '').strip()
    uuid = (request.GET.get('uuid') or '').strip()

    if videoid:
        try:
            return redirect('video', videoid=extract_video_id(videoid))
        except ValueError:
            return render(
                request,
                'browser/index.html',
                _search_error_context(request, '无法从输入中识别视频 ID, 请使用 BV 号或B站视频链接.'),
            )
    if username:
        return redirect('username', username=username)
    if userid:
        return redirect('userid', userid=userid)
    if uuid:
        return redirect('uuid', uuid=uuid)

    return render(request, 'browser/index.html', _search_error_context(request))


@require_GET
def video_detail(request, videoid):
    setup = _setup_redirect(request)
    if setup is not None:
        return setup

    if not is_bvid(videoid):
        return _not_found_response(
            request,
            title='未找到该视频',
            message='视频 ID 格式无效, 请检查输入的 BV 号或B站视频链接是否正确.',
        )
    filters = parse_search_filters(request.GET)
    client = _api_client(request)
    try:
        page = fetch_segment_page(videoid, filters, client=client)
        if not filters.has_active_filters():
            stats_segments = page.all_segments if page.all_segments is not None else page.segments
        else:
            stats_segments = fetch_all_segments(videoid, client=client)
        total_submissions = len(stats_segments)
        lock_groups = fetch_lock_groups(videoid, client=client)
        active_uuids = fetch_active_segment_uuids(videoid, client=client)
        apply_active_segment_uuids(stats_segments, active_uuids)
        apply_active_segment_uuids(page.segments, active_uuids)
        segment_summary = summarize_segment_states(stats_segments)
        user_choices = build_user_choices(stats_segments)
    except SponsorBlockApiError as exc:
        return _error_response(request, exc)

    context = {
        'videoid': videoid,
        'total_submissions': total_submissions,
        'player_segments': build_player_segments(stats_segments),
        'lockcategories_skip': lock_groups['skip'],
        'lockcategories_mute': lock_groups['mute'],
        'lockcategories_full': lock_groups['full'],
        'user_choices': user_choices,
        **segment_summary,
    }
    context.update(_table_context(filters, page))
    return render(request, 'browser/video.html', context)


@require_GET
def uuid_detail(request, uuid):
    setup = _setup_redirect(request)
    if setup is not None:
        return setup

    filters = parse_search_filters(request.GET)
    client = _api_client(request)
    try:
        segment = fetch_segment(uuid, client=client)
    except SponsorBlockApiNotFound:
        return _not_found_response(
            request,
            title='未找到该片段',
            message=f'没有找到 UUID 为「{uuid}」的片段, 请检查输入是否正确.',
        )
    except SponsorBlockApiError as exc:
        return _error_response(request, exc)

    try:
        page = fetch_segment_page(segment.video_id, filters, client=client)
        if not filters.has_active_filters():
            stats_segments = page.all_segments if page.all_segments is not None else page.segments
        else:
            stats_segments = fetch_all_segments(segment.video_id, client=client)
        total_submissions = len(stats_segments)
        lock_groups = fetch_lock_groups(segment.video_id, client=client)
        active_uuids = fetch_active_segment_uuids(segment.video_id, client=client)
        apply_active_segment_uuids([segment, *stats_segments, *page.segments], active_uuids)
        segment_summary = summarize_segment_states(stats_segments)
        user_choices = build_user_choices(stats_segments)
    except SponsorBlockApiError as exc:
        return _error_response(request, exc)

    submitter = None
    try:
        submitter = fetch_user(segment.user_id, client=client)
    except SponsorBlockApiError as exc:
        logger.warning('Could not load submitter %s for segment %s: %s', segment.user_id, segment.uuid, exc)
    if submitter is not None:
        segment.user_name = submitter.user_name if submitter.has_custom_username else None
        segment.user_is_vip = submitter.vip

    context = {
        'segment': segment,
        'videoid': segment.video_id,
        'player_segments': build_player_segments(stats_segments),
        'submitter': submitter,
        'username': segment.user_name,
        'vip': segment.user_is_vip,
        'total_submissions': total_submissions,
        'lockcategories_skip': lock_groups['skip'],
        'lockcategories_mute': lock_groups['mute'],
        'lockcategories_full': lock_groups['full'],
        'user_choices': user_choices,
        **segment_summary,
    }
    context.update(_table_context(filters, page))
    return render(request, 'browser/uuid.html', context)


@require_GET
def userid_detail(request, userid):
    setup = _setup_redirect(request)
    if setup is not None:
        return setup

    client = _api_client(request)
    try:
        user = fetch_user(
            userid,
            include_stats=True,
            include_last_segment=True,
            client=client,
        )
    except SponsorBlockApiNotFound:
        return _not_found_response(
            request,
            title='未找到该用户',
            message=f'没有找到用户 ID 为「{userid}」的用户, 请检查输入是否正确.',
        )
    except SponsorBlockApiError as exc:
        return _error_response(request, exc)

    top_range = request.GET.get('rankRange', 'lifetime')
    if top_range not in ('lifetime', 'week'):
        top_range = 'lifetime'
    top_sort = request.GET.get('rankSort', 'bySkips')
    if top_sort not in ('bySkips', 'bySavedMs'):
        top_sort = 'bySkips'
    top_segments = []
    contribution = user.contribution
    if contribution is not None:
        source = (
            contribution.historical_top_segments
            if top_range == 'lifetime'
            else contribution.top_segments
        )
        top_segments = source.get(top_sort, []) if source else []
    return render(request, 'browser/userid.html', {
        'user': user,
        'top_segments': top_segments,
        'top_range': top_range,
        'top_sort': top_sort,
        'top_range_label': '累计' if top_range == 'lifetime' else '近 7 日',
        'top_sort_label': '跳过次数' if top_sort == 'bySkips' else '节省时长',
        'top_empty_text': (
            '还没有片段收获.' if top_range == 'lifetime' else '近 7 日暂无片段收获.'
        ),
    })


@require_GET
def username_detail(request, username):
    setup = _setup_redirect(request)
    if setup is not None:
        return setup

    client = _api_client(request)
    try:
        matches = fetch_username_matches(username, client=client)
    except SponsorBlockApiNotFound:
        return _not_found_response(
            request,
            title='未找到该用户',
            message=f'没有找到名为「{username}」的用户, 请检查输入是否正确.',
        )
    except SponsorBlockApiError as exc:
        return _error_response(request, exc)

    if not matches:
        return _not_found_response(
            request,
            title='未找到该用户',
            message=f'没有找到名为「{username}」的用户, 请检查输入是否正确.',
        )
    context = {
        'username': username,
        'matches': matches,
        'matches_count': len(matches),
    }
    return render(request, 'browser/username.html', context)


def _settings_context(
    request,
    *,
    input_value: str | None = None,
    error: str = '',
    saved_message: str = '',
    next_value: str = '',
) -> dict:
    state = get_api_base_state(request)
    context = {**state}
    context.update({
        'api_base_input': input_value if input_value is not None else state['api_base_url'],
        'api_base_next': _safe_next_url(next_value),
        'api_base_error': error or (
            '保存的 API 地址无效, 请重新填写.'
            if state['api_base_cookie_invalid'] else ''
        ),
        'api_base_saved_message': saved_message,
    })
    return context


@require_http_methods(['GET', 'POST'])
def api_settings(request):
    """View and change this browser's API base URL (stored in a cookie)."""
    if request.method == 'POST':
        action = request.POST.get('action', 'save')
        if action == 'reset':
            next_url = _safe_next_url(request.POST.get('next'))
            target = reverse('api_settings') + '?saved=reset'
            if next_url:
                target += '&' + urlencode({'next': next_url})
            response = redirect(target)
            response.delete_cookie(API_COOKIE_NAME, path='/')
            return response

        state = get_api_base_state(request)
        next_url = _safe_next_url(request.POST.get('next'))
        raw_value = request.POST.get('api_base', '')
        if not state['api_base_custom_allowed']:
            context = _settings_context(
                request,
                input_value=raw_value.strip(),
                error='当前站点已禁用自定义 API 地址.',
                next_value=next_url,
            )
            return render(request, 'browser/settings.html', context)

        error = validate_api_base(raw_value)
        if error:
            context = _settings_context(
                request,
                input_value=raw_value.strip(),
                error=error,
                next_value=next_url,
            )
            return render(request, 'browser/settings.html', context)

        base_url = normalize_api_base(raw_value)
        response = redirect(next_url or (reverse('api_settings') + '?saved=1'))
        if base_url == state['default_api_base_url']:
            response.delete_cookie(API_COOKIE_NAME, path='/')
        else:
            response.set_cookie(
                API_COOKIE_NAME,
                base_url,
                max_age=API_COOKIE_MAX_AGE,
                path='/',
                httponly=True,
                samesite='Lax',
                secure=request.is_secure(),
            )
        return response

    state = get_api_base_state(request)
    input_value = None
    next_url = _safe_next_url(request.GET.get('next'))

    saved = request.GET.get('saved', '')
    saved_message = ''
    if saved == '1':
        saved_message = 'API 地址已保存.'
    elif saved == 'reset':
        saved_message = (
            '已恢复为默认 API 地址.'
            if state['default_api_base_url']
            else '已清除当前 API 地址, 请重新填写.'
        )
    context = _settings_context(
        request,
        input_value=input_value,
        saved_message=saved_message,
        next_value=next_url,
    )
    return render(request, 'browser/settings.html', context)


@require_GET
def bili_api_proxy(request, api_path):
    """Proxy a restricted Bilibili player API request (experimental skip hook)."""
    if normalize_bili_api_path(api_path) is None:
        status, content_type, body = (
            404,
            'application/json',
            b'{"code":-404,"message":"not found"}',
        )
    else:
        try:
            status, content_type, body = fetch_bili_api(
                api_path,
                request.META.get('QUERY_STRING', ''),
            )
        except BiliProxyError as exc:
            logger.warning('Bilibili player API proxy failed for %s: %s', api_path, exc)
            status, content_type, body = (
                502,
                'application/json',
                b'{"code":-502,"message":"Bilibili API proxy unavailable"}',
            )
    response = HttpResponse(body, status=status, content_type=content_type)
    origin = request.headers.get('Origin')
    if origin == 'null':
        response['Access-Control-Allow-Origin'] = 'null'
        response['Access-Control-Allow-Credentials'] = 'true'
    elif not origin:
        response['Access-Control-Allow-Origin'] = '*'
    response['Cache-Control'] = 'no-store, private, max-age=0'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


def view_404(request, exception=None):
    context = {'message': NOT_FOUND_MESSAGE}
    return render(request, 'browser/404.html', context, status=404)


def view_500(request):
    context = {
        'message': '页面暂时无法处理该请求, 请稍后重试.',
        'status_code': 500,
    }
    return render(request, 'browser/error.html', context, status=500)
