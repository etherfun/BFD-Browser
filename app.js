/* SPDX-License-Identifier: AGPL-3.0-or-later */
/* BFD Browser: browser-side SponsorBlock API viewer. */
(function () {
    'use strict';

    const API_KEY = 'bfd_api_base';
    const PAGE_SIZE = 10;
    const DEFAULT_TITLE = 'BFD Browser | 我将闪电般空降 · 片段查看器';
    const NOT_FOUND_MESSAGE = '未找到你要查找的内容, 请检查输入的 ID 或链接是否正确.';
    const API_BASE_ERROR = 'API 地址无效. 请输入以 http:// 或 https:// 开头的服务器地址, 不能包含账号密码, 查询参数或片段; 只支持 ASCII 字母, 数字以及 . _ ~ : / % [ ] - 等安全字符.';
    const STATS_ERROR_MESSAGE = '部分平台统计暂时无法从 SponsorBlock API 获取.';

    const CATEGORIES = [
        ['sponsor', '赞助/恰饭'],
        ['intro', '过场/开场动画'],
        ['outro', '鸣谢/结束画面'],
        ['interaction', '三连/互动提醒'],
        ['selfpromo', '无偿/自我推广'],
        ['music_offtopic', '音乐: 非音乐部分'],
        ['preview', '回顾/概要'],
        ['poi_highlight', '精彩时刻/重点'],
        ['filler', '离题闲聊/玩笑'],
        ['exclusive_access', '独家访问/抢先体验'],
        ['padding', '填充内容/前黑/后黑'],
        ['jumpscare', '惊吓片段'],
        ['aigc', 'AIGC 内容'],
    ];
    /* Group keys are UI/display entries only. The BiliFlashDrop API rejects the
       group key `aigc` and expects the subcategory IDs below instead. */
    const CATEGORY_GROUPS = {
        aigc: ['aigc_voiceover', 'aigc_script', 'aigc_video', 'aigc_overall'],
    };
    /* The leaderboard API accepts one category per request and rejects the
       `aigc` group key; use its overall subcategory for that filter. */
    const LEADERBOARD_CATEGORY_API = {
        aigc: 'aigc_overall',
    };
    const ACTIONS = [
        ['skip', '跳过'],
        ['mute', '静音'],
        ['full', '全视频标签'],
        ['poi', '高亮'],
    ];
    const ACTION_KEYS = ACTIONS.map(function (item) { return item[0]; });
    const CATEGORY_KEYS = CATEGORIES.map(function (item) { return item[0]; });
    const CATEGORY_LABELS = Object.fromEntries(CATEGORIES);
    const ACTION_LABELS = Object.fromEntries(ACTIONS);
    const ACTION_ICONS = { skip: '⏭️', mute: '🔇', full: '♾️', poi: '✨️' };
    const SUBMISSION_STATUS = { visible: '正常生效', hidden: '已隐藏' };

    const appEl = document.getElementById('app');
    const footerBadge = document.getElementById('footerBadge');
    const footerApi = document.getElementById('footerApi');
    const footerApiLink = document.getElementById('footerApiLink');

    let currentToken = 0;
    const userInfoCache = new Map();

    /* ------------------------------------------------------------------ */
    /* Basic helpers                                                       */
    /* ------------------------------------------------------------------ */

    function esc(value) {
        return String(value === null || value === undefined ? '' : value).replace(/[&<>"']/g, function (ch) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
        });
    }

    function asText(value) {
        return value === null || value === undefined ? '' : String(value);
    }

    function asInt(value, fallback) {
        const n = Number(value);
        if (!Number.isFinite(n)) return fallback === undefined ? 0 : fallback;
        return Math.trunc(n);
    }

    function asFloat(value) {
        const n = Number(value);
        return Number.isFinite(n) ? n : 0;
    }

    function fmtNumber(value) {
        return asInt(value, 0).toLocaleString('en-US');
    }

    function fmtFixed(value, digits) {
        return asFloat(value).toFixed(digits);
    }

    function fmtTimecode(value) {
        const number = asFloat(value);
        const totalMs = Math.round(Math.abs(number) * 1000);
        const minutes = Math.floor(totalMs / 60000);
        const seconds = Math.floor(totalMs / 1000) % 60;
        const text = String(minutes).padStart(2, '0') + ':' + String(seconds).padStart(2, '0') + '.' + String(totalMs % 1000).padStart(3, '0');
        return number < 0 ? '-' + text : text;
    }

    function fmtDuration(value) {
        const seconds = Math.max(0, Math.round(asFloat(value)));
        const hours = Math.floor(seconds / 3600);
        const minutes = Math.floor((seconds % 3600) / 60);
        const secs = seconds % 60;
        if (hours) return hours + ':' + String(minutes).padStart(2, '0') + ':' + String(secs).padStart(2, '0');
        return String(minutes).padStart(2, '0') + ':' + String(secs).padStart(2, '0');
    }

    function fmtSubmitted(value) {
        const ms = Number(value);
        if (!Number.isFinite(ms) || ms <= 0) return '—';
        const d = new Date(ms + 8 * 3600 * 1000);
        const pad = function (n) { return String(n).padStart(2, '0'); };
        return d.getUTCFullYear() + '-' + pad(d.getUTCMonth() + 1) + '-' + pad(d.getUTCDate()) + ' ' +
            pad(d.getUTCHours()) + ':' + pad(d.getUTCMinutes()) + ':' + pad(d.getUTCSeconds());
    }

    function isBvid(value) {
        return /^BV[0-9A-Za-z]{10}$/.test(asText(value));
    }

    function isLinkableVideoId(value) {
        const text = asText(value);
        return Boolean(text) && text.indexOf('/') < 0;
    }

    function extractVideoId(rawValue) {
        const text = asText(rawValue).trim();
        if (!text) throw new Error('请输入视频 ID 或视频链接.');
        if (isBvid(text)) return text;
        let candidate = text;
        if (!/^https?:\/\//i.test(candidate)) candidate = 'https://' + candidate;
        let url;
        try {
            url = new URL(candidate);
        } catch (error) {
            throw new Error('无法解析视频链接.');
        }
        const host = (url.hostname || '').toLowerCase();
        if (host === 'bilibili.com' || host.endsWith('.bilibili.com')) {
            const match = /^\/video\/(BV[0-9A-Za-z]{10})(?:\/|$)/.exec(url.pathname || '');
            if (match) return match[1];
        }
        throw new Error('无法从输入中识别视频 ID, 请使用 BV 号或B站视频链接.');
    }

    function shortId(value) {
        const text = asText(value);
        return text.length > 10 ? text.slice(0, 8) + '…' : text;
    }

    function normalizeCategoryKey(value) {
        const text = asText(value);
        if (!text) return '';
        if (Object.prototype.hasOwnProperty.call(CATEGORY_LABELS, text)) return text;
        const groupKeys = Object.keys(CATEGORY_GROUPS);
        for (let i = 0; i < groupKeys.length; i++) {
            if (text.indexOf(groupKeys[i] + '_') === 0) return groupKeys[i];
        }
        return text;
    }

    function categoryLabel(value) {
        return CATEGORY_LABELS[normalizeCategoryKey(value)] || asText(value) || '—';
    }

    function expandCategoryKeys(keys) {
        const result = [];
        (keys || []).forEach(function (value) {
            const groupKey = normalizeCategoryKey(value);
            const values = CATEGORY_GROUPS[groupKey] || [groupKey];
            values.forEach(function (item) {
                if (item && result.indexOf(item) < 0) result.push(item);
            });
        });
        return result;
    }

    function leaderboardCategoryApiValue(value) {
        const key = asText(value);
        if (CATEGORY_KEYS.indexOf(key) < 0) return '';
        return LEADERBOARD_CATEGORY_API[key] || key;
    }

    function actionLabel(value) {
        return ACTION_LABELS[value] || asText(value) || '—';
    }

    function actionIcon(value) {
        return ACTION_ICONS[value] || '—';
    }

    function breakdownRows(counts, order, labelFor, keyFor) {
        if (!counts || typeof counts !== 'object') return [];
        const totals = new Map();
        Object.keys(counts).forEach(function (rawKey) {
            const count = Math.max(0, asInt(counts[rawKey], 0));
            if (count <= 0) return;
            const key = keyFor ? keyFor(rawKey) : rawKey;
            totals.set(key, (totals.get(key) || 0) + count);
        });
        const rows = Array.from(totals.entries());
        rows.sort(function (a, b) {
            const ia = order.indexOf(a[0]);
            const ib = order.indexOf(b[0]);
            return (ia < 0 ? 999 : ia) - (ib < 0 ? 999 : ib) || a[0].localeCompare(b[0]);
        });
        return rows.map(function (item) { return { key: item[0], label: labelFor(item[0]), count: item[1] }; });
    }

    function parseWarningReasons(raw) {
        if (typeof raw === 'string') {
            const value = raw.trim();
            return value ? [value] : [];
        }
        if (Array.isArray(raw)) {
            return raw.map(function (item) { return asText(item).trim(); }).filter(Boolean);
        }
        if (raw) return [asText(raw)];
        return [];
    }

    function icon(name) {
        return '<svg class="icon" aria-hidden="true"><use href="#i-' + name + '"></use></svg>';
    }

    /* ------------------------------------------------------------------ */
    /* API base configuration                                              */
    /* ------------------------------------------------------------------ */

    function validateApiBase(rawValue) {
        const text = asText(rawValue).trim();
        if (text.length > 2048) return { ok: false, error: 'API 地址过长, 最多 2048 个字符.' };
        if (!text) return { ok: false, error: API_BASE_ERROR };
        if (/[\s\u0000-\u001f\u007f]/.test(text)) return { ok: false, error: API_BASE_ERROR };
        if (!/^[A-Za-z0-9._~:/%\[\]-]+$/.test(text)) return { ok: false, error: API_BASE_ERROR };
        let url;
        try {
            url = new URL(text);
        } catch (error) {
            return { ok: false, error: API_BASE_ERROR };
        }
        if (url.protocol !== 'http:' && url.protocol !== 'https:') return { ok: false, error: API_BASE_ERROR };
        if (!url.hostname) return { ok: false, error: API_BASE_ERROR };
        if (url.username || url.password || url.search || url.hash) return { ok: false, error: API_BASE_ERROR };
        let path = (url.pathname || '').replace(/\/+$/, '');
        if (!path) path = '/api';
        if (!path.startsWith('/')) return { ok: false, error: API_BASE_ERROR };
        const value = url.protocol.toLowerCase() + '//' + url.host.toLowerCase() + path;
        if (value.length > 2048) return { ok: false, error: 'API 地址过长, 最多 2048 个字符.' };
        if (window.location.protocol === 'https:' && url.protocol === 'http:' &&
            !['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)) {
            return { ok: false, error: '当前页面使用 HTTPS, 不能请求 http:// API; 请填写 https:// 地址.' };
        }
        return { ok: true, value: value };
    }

    function getStoredApi() {
        try {
            const raw = localStorage.getItem(API_KEY);
            if (!raw) return '';
            const result = validateApiBase(raw);
            if (!result.ok) return '';
            return result.value;
        } catch (error) {
            return '';
        }
    }

    function setStoredApi(value) {
        try {
            localStorage.setItem(API_KEY, value);
            return true;
        } catch (error) {
            return false;
        }
    }

    function clearStoredApi() {
        try {
            localStorage.removeItem(API_KEY);
        } catch (error) {}
    }

    class ApiError extends Error {
        constructor(message, options) {
            super(message);
            const opts = options || {};
            this.name = 'ApiError';
            this.upstreamStatus = opts.upstreamStatus || 0;
            this.pageStatus = opts.pageStatus || 503;
        }
    }

    function buildApiUrl(base, endpoint, params) {
        const url = new URL(base + '/' + String(endpoint).replace(/^\/+/, ''));
        if (params) {
            Object.keys(params).forEach(function (key) {
                const value = params[key];
                if (value === undefined || value === null || value === '') return;
                if (Array.isArray(value)) {
                    if (!value.length) return;
                    url.searchParams.set(key, JSON.stringify(value));
                } else if (typeof value === 'boolean') {
                    url.searchParams.set(key, value ? 'true' : 'false');
                } else {
                    url.searchParams.set(key, String(value));
                }
            });
        }
        return url.toString();
    }

    async function apiGet(endpoint, params) {
        const base = getStoredApi();
        if (!base) throw new ApiError('无法从 SponsorBlock API 获取数据: 无法连接 SponsorBlock API.', { pageStatus: 503 });
        let url;
        try {
            url = buildApiUrl(base, endpoint, params);
        } catch (error) {
            throw new ApiError('无法从 SponsorBlock API 获取数据: 无法连接 SponsorBlock API.', { pageStatus: 503 });
        }
        let response;
        try {
            response = await fetch(url, {
                method: 'GET',
                headers: { Accept: 'application/json' },
                cache: 'no-store',
                credentials: 'omit',
            });
        } catch (error) {
            throw new ApiError('无法从 SponsorBlock API 获取数据: 无法连接 SponsorBlock API.', { pageStatus: 503 });
        }
        let raw = '';
        try {
            raw = await response.text();
        } catch (error) {}
        if (!response.ok) {
            if (response.status === 404) {
                throw new ApiError('无法从 SponsorBlock API 获取数据: 请求的数据不存在或当前不可用.', { upstreamStatus: 404, pageStatus: 404 });
            }
            if (response.status === 400) {
                throw new ApiError('无法从 SponsorBlock API 获取数据: API 拒绝了请求, 请检查输入参数.', { upstreamStatus: 400, pageStatus: 400 });
            }
            throw new ApiError('无法从 SponsorBlock API 获取数据: API 暂时不可用 (HTTP ' + response.status + ').', { upstreamStatus: response.status, pageStatus: 503 });
        }
        if (!raw) return null;
        try {
            return JSON.parse(raw);
        } catch (error) {
            throw new ApiError('无法从 SponsorBlock API 获取数据: 无法连接 SponsorBlock API.', { pageStatus: 503 });
        }
    }

    async function fetchUserInfo(userId) {
        const key = asText(userId);
        if (!key) return null;
        if (!userInfoCache.has(key)) {
            const promise = apiGet('userInfo', { publicUserID: key }).then(function (info) {
                return info && typeof info === 'object' ? info : null;
            }).catch(function () {
                return null;
            });
            userInfoCache.set(key, promise);
        }
        return userInfoCache.get(key);
    }

    async function resolveUserSummaries(userIds) {
        const unique = [];
        userIds.forEach(function (id) {
            const text = asText(id);
            if (text && unique.indexOf(text) < 0) unique.push(text);
        });
        const result = {};
        await Promise.all(unique.map(async function (id) {
            const info = await fetchUserInfo(id);
            if (!info) {
                result[id] = { customName: '', vip: false };
                return;
            }
            const infoId = asText(info.userID) || id;
            const rawName = asText(info.userName);
            result[id] = {
                customName: rawName && rawName !== infoId ? rawName : '',
                vip: asInt(info.vip, 0) !== 0,
            };
        }));
        return result;
    }

    /* ------------------------------------------------------------------ */
    /* Routing and page chrome                                             */
    /* ------------------------------------------------------------------ */

    function parseRoute() {
        const raw = (location.hash || '').replace(/^#\/?/, '');
        const parts = raw.split('?');
        const pathPart = parts[0] || '';
        const queryPart = parts.slice(1).join('?');
        let segments;
        try {
            segments = pathPart.split('/').filter(Boolean).map(decodeURIComponent);
        } catch (error) {
            segments = [];
        }
        const name = segments[0] || 'home';
        const arg = name === 'username' ? segments.slice(1).join('/') : (segments[1] || '');
        return {
            name: name,
            arg: arg,
            query: new URLSearchParams(queryPart),
            raw: raw,
        };
    }

    function buildHash(path, query) {
        let hash = '#/' + String(path || '').replace(/^\/+/, '');
        if (query) {
            const params = new URLSearchParams();
            Object.keys(query).forEach(function (key) {
                const value = query[key];
                if (value === undefined || value === null || value === '') return;
                if (Array.isArray(value)) value.forEach(function (item) { params.append(key, item); });
                else params.set(key, value);
            });
            const text = params.toString();
            if (text) hash += '?' + text;
        }
        return hash;
    }

    function navigate(hash) {
        if (location.hash === hash) renderRoute();
        else location.hash = hash;
    }

    function safeNext(value) {
        const text = asText(value || '').trim();
        if (!text || text.length > 2048) return '';
        if (!text.startsWith('#/')) return '';
        if (text.startsWith('#/settings')) return '';
        return text;
    }

    function setupHashFor(nextHash) {
        const query = { setup: '1' };
        if (nextHash) query.next = nextHash;
        return buildHash('settings', query);
    }

    function setApp(html) {
        if (appEl) appEl.innerHTML = html;
    }

    function updateFooter() {
        const api = getStoredApi();
        if (footerBadge) footerBadge.hidden = !api;
        if (footerApi) footerApi.hidden = !api;
        if (footerApiLink) {
            if (api) {
                footerApiLink.textContent = api;
                footerApiLink.href = api;
            } else {
                footerApiLink.textContent = '';
                footerApiLink.removeAttribute('href');
            }
        }
    }

    function loadingHtml(text) {
        return '<div class="page-section glass glow-border"><div class="empty-state">' + esc(text) + '</div></div>';
    }

    function errorCardHtml(options) {
        const opts = options || {};
        return '<div class="page-section glass glow-border error-card">' +
            '<div class="error-glyph" aria-hidden="true">' + esc(opts.glyph || '!') + '</div>' +
            '<div class="error-copy">' +
                '<div class="hero-label">' + esc(opts.label || '请求未完成') + '</div>' +
                '<h1 class="error-title">' + esc(opts.title || '请求出错') + '</h1>' +
                '<p class="error-message">' + esc(opts.message || '请求未能完成, 请稍后再试.') + '</p>' +
                '<a href="#/" class="btn btn-primary">返回首页' + icon('arrow-right') + '</a>' +
            '</div>' +
        '</div>';
    }

    function showNotFoundPage(options) {
        const opts = options && typeof options === 'object' ? options : {};
        const label = opts.label || '页面未找到';
        const title = opts.title || '404 · 页面未找到';
        const message = opts.message || NOT_FOUND_MESSAGE;
        document.title = (opts.title || '页面未找到') + ' | BFD Browser';
        setApp(errorCardHtml({
            glyph: '404',
            label: label,
            title: title,
            message: message,
        }));
        updateFooter();
    }

    function showApiErrorPage(error, notFoundOptions) {
        if (error instanceof ApiError && error.pageStatus === 404) {
            showNotFoundPage(notFoundOptions);
            return;
        }
        const status = error instanceof ApiError && error.pageStatus ? String(error.pageStatus) : '503';
        const message = error instanceof ApiError ? error.message : '无法从 SponsorBlock API 获取数据: 无法连接 SponsorBlock API.';
        document.title = '请求出错 | BFD Browser';
        setApp(errorCardHtml({
            glyph: status,
            label: '请求未完成',
            title: '请求出错 (' + status + ')',
            message: message,
        }));
        updateFooter();
    }

    async function renderRoute() {
        const token = ++currentToken;
        const route = parseRoute();
        updateFooter();
        const api = getStoredApi();
        if (!api && route.name !== 'settings') {
            const nextHash = location.hash && location.hash.startsWith('#/') && !location.hash.startsWith('#/settings')
                ? location.hash
                : '#/';
            location.replace(setupHashFor(nextHash));
            return;
        }
        window.scrollTo(0, 0);

        if (route.name === 'home') {
            document.title = DEFAULT_TITLE;
            await renderHome(token);
            return;
        }
        if (route.name === 'settings') {
            document.title = 'API 设置 | BFD Browser';
            renderSettings(route);
            return;
        }
        if (route.name === 'video') {
            await renderVideoRoute(route, token);
            return;
        }
        if (route.name === 'userid') {
            await renderUserRoute(route, token);
            return;
        }
        if (route.name === 'username') {
            await renderUsernameRoute(route, token);
            return;
        }
        if (route.name === 'uuid') {
            await renderUuidRoute(route, token);
            return;
        }
        showNotFoundPage();
    }

    /* ------------------------------------------------------------------ */
    /* Home                                                                */
    /* ------------------------------------------------------------------ */

    function searchCardHtml(kind, iconName, label, id, placeholder, maxlength) {
        return '<div class="search-card">' +
            '<form action="#/" method="get" data-kind="' + esc(kind) + '">' +
                '<div class="search-card-head">' +
                    '<span class="search-icon">' + icon(iconName) + '</span>' +
                    '<label class="form-label" for="' + esc(id) + '">' + esc(label) + '</label>' +
                '</div>' +
                '<input type="text" name="' + esc(kind === 'video' ? 'videoid' : kind) + '" maxlength="' + maxlength + '" class="form-control" placeholder="' + esc(placeholder) + '" required id="' + esc(id) + '">' +
                '<button type="submit" class="btn btn-primary"><span>查看</span>' + icon('arrow-right') + '</button>' +
            '</form>' +
        '</div>';
    }

    function communityOverviewTiles(community) {
        if (!community || typeof community !== 'object' || !community.totals || typeof community.totals !== 'object') return [];
        const totals = community.totals;
        const today = asText(community.today);
        const suffix = today ? ' (' + today + ')' : '';
        const communityTiles = [];
        if (totals.savedMs !== undefined && totals.savedMs !== null) {
            const days2 = asFloat(totals.savedMs) / 86400000;
            communityTiles.push({ label: '今日共省', value: days2.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + ' 天', hint: '社区今日统计的节省时间' + suffix });
        }
        if (totals.skips !== undefined && totals.skips !== null) {
            communityTiles.push({ label: '今日跳过', value: fmtNumber(totals.skips) + ' 次', hint: '社区今日统计的跳过次数' + suffix });
        }
        if (totals.contributors !== undefined && totals.contributors !== null) {
            communityTiles.push({ label: '今日贡献者', value: fmtNumber(totals.contributors) + ' 人', hint: '社区今日参与贡献的用户数' + suffix });
        }
        return communityTiles;
    }

    function overviewTotalsTiles(overview) {
        if (!overview || typeof overview !== 'object' || !overview.totals || typeof overview.totals !== 'object') return [];
        const totals = overview.totals;
        const overviewTiles = [];
        if (totals.skips !== undefined && totals.skips !== null) {
            overviewTiles.push({ label: '累计跳过', value: fmtNumber(totals.skips) + ' 次', hint: '全站累计被跳过的次数' });
        }
        if (totals.segments !== undefined && totals.segments !== null) {
            overviewTiles.push({ label: '累计提交', value: fmtNumber(totals.segments) + ' 个片段', hint: '全站已标记片段总量' });
        }
        if (totals.contributors !== undefined && totals.contributors !== null) {
            overviewTiles.push({ label: '贡献用户', value: fmtNumber(totals.contributors) + ' 人', hint: '参与贡献的用户数' });
        }
        if (totals.videos !== undefined && totals.videos !== null) {
            overviewTiles.push({ label: '覆盖视频', value: fmtNumber(totals.videos) + ' 个', hint: '已标记片段的视频数量' });
        }
        if (totals.savedMs !== undefined && totals.savedMs !== null) {
            const days = asFloat(totals.savedMs) / 86400000;
            overviewTiles.push({ label: '累计节省', value: days.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + ' 天', hint: '全站累计节省时间' });
        }
        return overviewTiles;
    }

    function overviewTodayTiles(overview) {
        if (!overview || typeof overview !== 'object' || !Array.isArray(overview.history)) return [];
        const items = overview.history.filter(function (item) {
            return item && typeof item === 'object' && asText(item.date);
        });
        if (!items.length) return [];
        items.sort(function (a, b) { return asText(b.date).localeCompare(asText(a.date)); });
        const latest = items[0];
        const today = asText(latest.date);
        const suffix = today ? ' (' + today + ')' : '';
        const todayTiles = [];
        if (latest.savedMs !== undefined && latest.savedMs !== null) {
            const days = asFloat(latest.savedMs) / 86400000;
            todayTiles.push({ label: '今日共省', value: days.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + ' 天', hint: '社区今日统计的节省时间' + suffix });
        }
        if (latest.skips !== undefined && latest.skips !== null) {
            todayTiles.push({ label: '今日跳过', value: fmtNumber(latest.skips) + ' 次', hint: '社区今日统计的跳过次数' + suffix });
        }
        if (latest.submissions !== undefined && latest.submissions !== null) {
            todayTiles.push({ label: '今日提交', value: fmtNumber(latest.submissions) + ' 个片段', hint: '社区今日统计的提交片段' + suffix });
        }
        return todayTiles;
    }

    function todayStatsSectionHtml(todayTiles) {
        if (!todayTiles.length) return '';
        const cards = '<div class="overview-grid">' + todayTiles.map(function (stat) {
            let iconName = 'users';
            if (stat.label.indexOf('省') >= 0) iconName = 'clock';
            else if (stat.label.indexOf('跳过') >= 0 || stat.label.indexOf('提交') >= 0) iconName = 'skip';
            return '<div class="overview-card"' + (stat.hint ? ' title="' + esc(stat.hint) + '"' : '') + '>' +
                '<div class="overview-head"><span class="overview-icon">' + icon(iconName) + '</span><span>' + esc(stat.label) + '</span></div>' +
                '<div class="overview-value">' + esc(stat.value) + '</div>' +
                (stat.hint ? '<div class="overview-hint">' + esc(stat.hint) + '</div>' : '') +
            '</div>';
        }).join('') + '</div>';
        return '<section class="page-section glass glow-border" id="todaySection">' +
            '<div class="section-head"><h2 class="section-title">今日数据</h2><span class="section-sub">社区今日实时统计</span></div>' +
            cards +
        '</section>';
    }

    function overviewSectionHtml(tiles, errorMessage) {
        if (!tiles.length && !errorMessage) return '';
        let cards = '';
        if (tiles.length) {
            cards = '<div class="overview-grid">' + tiles.map(function (stat) {
                let iconName = 'users';
                if (stat.label.indexOf('省') >= 0) iconName = 'clock';
                else if (stat.label.indexOf('视频') >= 0) iconName = 'video';
                else if (stat.label.indexOf('跳过') >= 0 || stat.label.indexOf('提交') >= 0) iconName = 'skip';
                return '<div class="overview-card"' + (stat.hint ? ' title="' + esc(stat.hint) + '"' : '') + '>' +
                    '<div class="overview-head"><span class="overview-icon">' + icon(iconName) + '</span><span>' + esc(stat.label) + '</span></div>' +
                    '<div class="overview-value">' + esc(stat.value) + '</div>' +
                    (stat.hint ? '<div class="overview-hint">' + esc(stat.hint) + '</div>' : '') +
                '</div>';
            }).join('') + '</div>';
        }
        return '<section class="page-section glass glow-border" id="overviewSection">' +
            '<div class="section-head"><h2 class="section-title">平台概览</h2><span class="section-sub">来自当前生效 API 的社区统计</span></div>' +
            (errorMessage ? '<div class="alert alert-warning" role="alert">' + esc(errorMessage) + '</div>' : '') +
            cards +
        '</section>';
    }

    async function fetchOverviewStats() {
        const errors = [];
        let tiles = [];
        let overviewPayload = null;
        let usedCommunityFallback = false;

        try {
            const overview = await apiGet('overview', {});
            const overviewTiles = overviewTotalsTiles(overview);
            if (overviewTiles.length) {
                tiles = overviewTiles;
                overviewPayload = overview;
            }
        } catch (error) {
            /* fall back to legacy SponsorBlock stats APIs */
        }

        if (!tiles.length) {
            let total = null;
            let days = null;
            const results = await Promise.allSettled([
                apiGet('getTotalStats', { countContributingUsers: true }),
                apiGet('getDaysSavedFormatted', {}),
            ]);
            if (results[0].status === 'fulfilled') total = results[0].value;
            else errors.push('total');
            if (results[1].status === 'fulfilled') days = results[1].value;
            else errors.push('days');

            let daysText = '';
            if (days && typeof days === 'object' && days.daysSaved !== undefined && days.daysSaved !== null && String(days.daysSaved).trim() !== '') {
                const parsed = Number(days.daysSaved);
                daysText = Number.isFinite(parsed) ? parsed.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : String(days.daysSaved).trim();
            }
            let minutesSaved = null;
            if (total && typeof total === 'object') {
                if (total.viewCount !== undefined && total.viewCount !== null) {
                    tiles.push({ label: '累计跳过', value: fmtNumber(total.viewCount) + ' 次', hint: '所有片段累计被跳过的次数' });
                }
                if (total.totalSubmissions !== undefined && total.totalSubmissions !== null) {
                    tiles.push({ label: '累计提交', value: fmtNumber(total.totalSubmissions) + ' 个片段', hint: '公开片段提交总量' });
                }
                minutesSaved = total.minutesSaved;
                if (total.activeUsers !== undefined && total.activeUsers !== null && asInt(total.activeUsers, 0) > 0) {
                    tiles.push({ label: '活跃用户', value: fmtNumber(total.activeUsers) + ' 人', hint: '扩展商店统计的公开安装量' });
                }
                if (total.userCount !== undefined && total.userCount !== null && asInt(total.userCount, 0) > 0) {
                    tiles.push({ label: '贡献用户', value: fmtNumber(total.userCount) + ' 人', hint: '参与提交的用户数' });
                }
                if (!tiles.length) errors.push('total');
            }
            if (!daysText && minutesSaved !== null && minutesSaved !== undefined) {
                daysText = (asFloat(minutesSaved) / 60 / 24).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
            }
            if (daysText) {
                tiles.push({ label: '累计节省', value: daysText + ' 天', hint: '按观看次数估算的节省时间' });
            }
        }

        if (!tiles.length) {
            try {
                const community = await apiGet('communityStats', {});
                const communityTiles = communityOverviewTiles(community);
                if (communityTiles.length) {
                    tiles.push.apply(tiles, communityTiles);
                    usedCommunityFallback = true;
                    errors.length = 0;
                }
            } catch (error) {
                /* keep the upstream statistics warning */
            }
        }

        let todayTiles = [];
        if (tiles.length && !usedCommunityFallback) {
            if (overviewPayload) todayTiles = overviewTodayTiles(overviewPayload);
            if (!todayTiles.length) {
                try {
                    todayTiles = communityOverviewTiles(await apiGet('communityStats', {}));
                } catch (error) {
                    /* today stats are optional */
                }
            }
        }

        const categories = [];
        if (overviewPayload && Array.isArray(overviewPayload.categories)) {
            const merged = new Map();
            overviewPayload.categories.forEach(function (item) {
                if (!item || typeof item !== 'object') return;
                const rawKey = asText(item.category);
                if (!rawKey) return;
                const key = normalizeCategoryKey(rawKey);
                merged.set(key, (merged.get(key) || 0) + asInt(item.segments, 0));
            });
            merged.forEach(function (count, key) {
                if (count > 0) categories.push({ key: key, label: categoryLabel(key), count: count });
            });
            categories.sort(function (a, b) { return b.count - a.count; });
        }

        const history = [];
        if (overviewPayload && Array.isArray(overviewPayload.history)) {
            overviewPayload.history
                .filter(function (item) { return item && typeof item === 'object' && asText(item.date); })
                .sort(function (a, b) { return asText(b.date).localeCompare(asText(a.date)); })
                .slice(0, 7)
                .forEach(function (item) {
                    history.push({
                        date: asText(item.date),
                        submissions: item.submissions !== undefined && item.submissions !== null ? fmtNumber(item.submissions) : '—',
                        skips: item.skips !== undefined && item.skips !== null ? fmtNumber(item.skips) : '—',
                        savedDays: item.savedMs !== undefined && item.savedMs !== null ? (asFloat(item.savedMs) / 86400000).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + ' 天' : '—',
                    });
                });
        }

        return { tiles: tiles, todayTiles: todayTiles, errorMessage: errors.length ? STATS_ERROR_MESSAGE : '', categories: categories, history: history };
    }

    function parseLeaderboardPayload(payload, targetPage) {
        if (!payload || !Array.isArray(payload.rows)) return null;
        const rows = payload.rows.map(function (row) {
            const userId = asText(row.publicUserID);
            const userName = asText(row.userName);
            return {
                rank: asInt(row.rank, 0),
                userId: userId,
                displayName: userName && userName !== userId ? userName : userId,
                submissions: asInt(row.submissions, 0),
                skips: asInt(row.skips, 0),
                savedDays: (asFloat(row.savedMs) / 86400000).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + ' 天',
            };
        });
        const p = payload.pagination && typeof payload.pagination === 'object' ? payload.pagination : {};
        const curPage = Math.max(1, asInt(p.page, targetPage));
        const total = Math.max(0, asInt(p.total, rows.length));
        const totalPages = Math.max(1, asInt(p.totalPages, 1));
        return { rows: rows, page: curPage, total: total, totalPages: totalPages };
    }

    async function fetchLeaderboard(sort, page, category) {
        const targetPage = Math.max(1, asInt(page, 1));
        const apiCategory = leaderboardCategoryApiValue(category);
        function requestParams(pageNumber) {
            const params = { sort: sort, page: pageNumber, limit: 10 };
            if (apiCategory) params.category = apiCategory;
            return params;
        }
        try {
            const payload = await apiGet('leaderboard', requestParams(targetPage));
            return parseLeaderboardPayload(payload, targetPage);
        } catch (error) {
            if (targetPage > 1 && error instanceof ApiError && error.pageStatus === 400) {
                try {
                    const first = await apiGet('leaderboard', requestParams(1));
                    const p = first && first.pagination && typeof first.pagination === 'object' ? first.pagination : {};
                    const totalPages = Math.max(1, asInt(p.totalPages, 1));
                    const clamped = Math.min(targetPage, totalPages);
                    if (clamped !== targetPage) {
                        const clampedPayload = await apiGet('leaderboard', requestParams(clamped));
                        return parseLeaderboardPayload(clampedPayload, clamped);
                    }
                } catch (retryError) {
                    return null;
                }
            }
            return null;
        }
    }

    function leaderboardSectionHtml(state, activeSort, loading, activeCategory) {
        const rows = state && Array.isArray(state.rows) ? state.rows : [];
        if (!rows.length && !loading) return '';
        const curPage = state ? Math.max(1, state.page) : 1;
        const total = state ? Math.max(0, state.total) : rows.length;
        const totalPages = state ? Math.max(1, state.totalPages) : 1;
        const selectedCategory = CATEGORY_KEYS.indexOf(activeCategory) >= 0 ? activeCategory : '';
        const sorts = [
            ['submissions', '提交片段'],
            ['skips', '跳过次数'],
            ['saved', '节省时间'],
        ];
        const buttons = sorts.map(function (pair) {
            const cls = pair[0] === activeSort ? 'btn-primary' : 'btn-secondary';
            return '<button type="button" class="btn btn-sm ' + cls + '" data-rank-sort="' + esc(pair[0]) + '"' + (loading ? ' disabled' : '') + '>' + esc(pair[1]) + '</button>';
        }).join('');
        const categoryChips = '<div class="rank-category-filter" role="group" aria-label="片段类型筛选">' +
            '<button type="button" class="rank-category-chip' + (!selectedCategory ? ' is-active' : '') + '" data-rank-category="" aria-pressed="' + (!selectedCategory ? 'true' : 'false') + '"' + (loading ? ' disabled' : '') + '>全部类别</button>' +
            CATEGORIES.map(function (pair) {
                const key = pair[0];
                const label = pair[1];
                return '<button type="button" class="rank-category-chip' + (selectedCategory === key ? ' is-active' : '') + '" data-rank-category="' + esc(key) + '" aria-pressed="' + (selectedCategory === key ? 'true' : 'false') + '"' + (key === 'aigc' ? ' title="AIGC 内容按整体类别 (aigc_overall) 统计"' : '') + (loading ? ' disabled' : '') + '>' + esc(label) + '</button>';
            }).join('') +
        '</div>';
        const body = rows.map(function (row) {
            return '<tr>' +
                '<td class="text-nowrap">#' + esc(row.rank) + '</td>' +
                '<td><a href="' + esc(buildHash('userid/' + encodeURIComponent(row.userId))) + '">' + esc(row.displayName) + '</a></td>' +
                '<td class="text-nowrap text-end">' + esc(fmtNumber(row.submissions)) + '</td>' +
                '<td class="text-nowrap text-end">' + esc(fmtNumber(row.skips)) + '</td>' +
                '<td class="text-nowrap text-end">' + esc(row.savedDays) + '</td>' +
            '</tr>';
        }).join('');
        const pageInput = '<li class="page-item page-item--page-input">' +
                '<form class="page-jump-form" data-rank-jump novalidate>' +
                    '<label class="page-link page-jump-control" for="leaderboardPageInput" title="点击页码输入, 按回车跳转">' +
                        '<input class="page-input" id="leaderboardPageInput" name="rank_page" type="text" inputmode="numeric" pattern="[0-9]*" maxlength="9" autocomplete="off" data-max-pages="' + esc(totalPages) + '" data-current-page="' + esc(curPage) + '" value="' + esc(curPage) + '" aria-label="页码, 输入后按回车跳转"' + (loading ? ' disabled' : '') + '>' +
                        '<span class="page-total">/ ' + esc(totalPages) + '</span>' +
                    '</label>' +
                '</form>' +
            '</li>';
        const pager = totalPages > 1
            ? '<div class="table-pagination-inner mt-3">' +
                '<div class="table-summary">第 ' + esc(curPage) + ' / ' + esc(totalPages) + ' 页 · 共 ' + esc(fmtNumber(total)) + ' 位</div>' +
                '<nav aria-label="排行榜分页"><ul class="pagination mb-0">' +
                    '<li class="page-item' + (curPage <= 1 || loading ? ' disabled' : '') + '">' +
                        (curPage > 1 && !loading
                            ? '<button type="button" class="page-link" data-rank-page="' + (curPage - 1) + '">上一页</button>'
                            : '<span class="page-link">上一页</span>') +
                    '</li>' +
                    pageInput +
                    '<li class="page-item' + (curPage >= totalPages || loading ? ' disabled' : '') + '">' +
                        (curPage < totalPages && !loading
                            ? '<button type="button" class="page-link" data-rank-page="' + (curPage + 1) + '">下一页</button>'
                            : '<span class="page-link">下一页</span>') +
                    '</li>' +
                '</ul></nav>' +
              '</div>'
            : '';
        return '<section class="page-section glass glow-border" id="leaderboardSection">' +
            '<div class="section-head"><h2 class="section-title">贡献排行榜</h2><div class="d-flex flex-wrap align-items-center gap-2">' + (total ? '<span class="section-sub">共 ' + esc(fmtNumber(total)) + ' 位贡献者</span>' : '') + buttons + '</div></div>' +
            categoryChips +
            '<div class="table-container"><div class="table-responsive"><table class="table table-hover modern-table align-middle">' +
                '<thead><tr><th scope="col">排名</th><th scope="col">贡献者</th><th scope="col" class="text-end">提交片段</th><th scope="col" class="text-end">跳过次数</th><th scope="col" class="text-end">节省时间</th></tr></thead>' +
                '<tbody>' + body + '</tbody>' +
            '</table></div></div>' +
            pager +
        '</section>';
    }

    function communityDetailsSectionHtml(categories, history) {
        if (!categories.length && !history.length) return '';
        const colClass = categories.length && history.length ? 'col-12 col-lg-6 min-w-0' : 'col-12 min-w-0';
        const catHtml = categories.length ? (
            '<div class="' + colClass + '"><div class="page-section glass glow-border h-100">' +
                '<div class="section-head"><h2 class="section-title">累计片段分类</h2></div>' +
                '<div class="breakdown-list">' + categories.map(function (item) {
                    return '<div class="breakdown-row"><span>' + esc(item.label) + '</span><span class="breakdown-count">' + esc(fmtNumber(item.count)) + '</span></div>';
                }).join('') + '</div>' +
            '</div></div>'
        ) : '';
        const histHtml = history.length ? (
            '<div class="' + colClass + '"><div class="page-section glass glow-border h-100">' +
                '<div class="section-head"><h2 class="section-title">近 7 日趋势</h2></div>' +
                '<div class="table-container"><div class="table-responsive"><table class="table table-hover modern-table align-middle">' +
                    '<thead><tr><th scope="col">日期</th><th scope="col" class="text-end">新增片段</th><th scope="col" class="text-end">跳过次数</th><th scope="col" class="text-end">节省时间</th></tr></thead>' +
                    '<tbody>' + history.map(function (day) {
                        return '<tr><td class="text-nowrap">' + esc(day.date) + '</td><td class="text-nowrap text-end">' + esc(day.submissions) + '</td><td class="text-nowrap text-end">' + esc(day.skips) + '</td><td class="text-nowrap text-end">' + esc(day.savedDays) + '</td></tr>';
                    }).join('') + '</tbody>' +
                '</table></div></div>' +
            '</div></div>'
        ) : '';
        return '<div class="row layout-row" id="communityDetailsSection">' + catHtml + histHtml + '</div>';
    }

    async function renderHome(token) {
        setApp(
            '<section class="page-section glass glow-border" aria-labelledby="home-search-title">' +
                '<div class="section-head"><h2 class="section-title" id="home-search-title">快速检索</h2><span class="section-sub">按视频, 用户或片段 UUID 查找</span></div>' +
                '<div id="searchMsg" role="alert"></div>' +
                '<div class="search-toolbar">' +
                    searchCardHtml('video', 'play', '视频 ID', 'videoid', 'BV 号或B站视频链接', 512) +
                    searchCardHtml('username', 'user', '用户名', 'username', '用户名', 64) +
                    searchCardHtml('userid', 'hash', '用户 ID', 'userid', '用户公开 ID', 128) +
                    searchCardHtml('uuid', 'tag', '片段 UUID', 'uuid', '片段 UUID', 128) +
                '</div>' +
                '<p class="search-note">本站通过 SponsorBlock 兼容 API 按需获取数据, 支持按视频 ID, 用户名, 用户 ID 或片段 UUID 检索. 受 API 限制, 不提供全站最近片段列表.</p>' +
            '</section>' +
            '<div id="overviewSlot"></div>' +
            '<div id="todaySlot"></div>' +
            '<div id="leaderboardSlot"></div>' +
            '<div id="communitySlot"></div>' +
            '<section class="page-section glass glow-border home-guide">' +
                '<div class="section-head"><h2 class="section-title">使用指南</h2><span class="section-sub">三步找到想要的片段</span></div>' +
                '<div class="guide-grid">' +
                    '<div class="guide-step"><div class="guide-step-top"><span class="guide-num">01</span><h3>输入检索条件</h3></div><p>粘贴视频 ID 或B站链接, 也可以输入用户名, 公开用户 ID 或片段 UUID.</p></div>' +
                    '<div class="guide-step"><div class="guide-step-top"><span class="guide-num">02</span><h3>浏览并筛选片段</h3></div><p>在视频页按类型, 操作, 票数与观看范围筛选, 查看每个片段的起止时间和状态.</p></div>' +
                    '<div class="guide-step"><div class="guide-step-top"><span class="guide-num">03</span><h3>查看用户与详情</h3></div><p>进入用户页查看统计和最近提交, 或打开片段 UUID 页查看详情.</p></div>' +
                '</div>' +
            '</section>'
        );
        bindHomeEvents();
        let activeSort = 'submissions';
        let activeCategory = '';
        let activePage = 1;
        let currentLeaderboard = { rows: [], page: 1, total: 0, totalPages: 1 };

        async function loadLeaderboard(nextSort, nextPage, nextCategory) {
            const targetSort = nextSort;
            const targetCategory = nextCategory === undefined ? activeCategory : nextCategory;
            const targetPage = Math.max(1, asInt(nextPage, 1));
            renderLeaderboard(currentLeaderboard, targetSort, true, targetCategory);
            const nextData = await fetchLeaderboard(targetSort, targetPage, targetCategory);
            if (token !== currentToken) return;
            if (nextData && nextData.rows.length) {
                currentLeaderboard = nextData;
                activeSort = targetSort;
                activeCategory = targetCategory;
                activePage = nextData.page;
            }
            renderLeaderboard(currentLeaderboard, activeSort, false, activeCategory);
        }

        function renderLeaderboard(state, sort, loading, category) {
            const container = document.getElementById('leaderboardSection') || document.getElementById('leaderboardSlot');
            if (!container) return;
            const selectedCategory = category === undefined ? activeCategory : category;
            const html = leaderboardSectionHtml(state, sort, loading, selectedCategory);
            if (!html) {
                container.outerHTML = '<div id="leaderboardSlot"></div>';
                return;
            }
            container.outerHTML = html;
            const section = document.getElementById('leaderboardSection');
            if (!section) return;
            section.querySelectorAll('[data-rank-sort]').forEach(function (btn) {
                btn.addEventListener('click', function () {
                    const nextSort = btn.getAttribute('data-rank-sort');
                    if (!nextSort || nextSort === activeSort) return;
                    loadLeaderboard(nextSort, 1, activeCategory);
                });
            });
            section.querySelectorAll('[data-rank-category]').forEach(function (btn) {
                btn.addEventListener('click', function () {
                    const nextCategory = btn.getAttribute('data-rank-category') || '';
                    if (nextCategory === activeCategory) return;
                    loadLeaderboard(activeSort, 1, nextCategory);
                });
            });
            section.querySelectorAll('[data-rank-page]').forEach(function (btn) {
                btn.addEventListener('click', function () {
                    const nextPage = asInt(btn.getAttribute('data-rank-page'), 1);
                    if (nextPage < 1 || nextPage === activePage) return;
                    loadLeaderboard(activeSort, nextPage, activeCategory);
                });
            });
            const jumpForm = section.querySelector('[data-rank-jump]');
            const jumpInput = section.querySelector('#leaderboardPageInput');
            if (jumpForm && jumpInput) {
                let committing = false;
                jumpInput.addEventListener('focus', function () {
                    try { jumpInput.select(); } catch (error) {}
                });
                jumpInput.addEventListener('click', function () {
                    try { jumpInput.select(); } catch (error) {}
                });
                jumpInput.addEventListener('blur', function () {
                    if (!committing) jumpInput.value = String(activePage);
                });
                jumpInput.addEventListener('keydown', function (event) {
                    if (event.key === 'Escape') {
                        event.preventDefault();
                        committing = false;
                        jumpInput.value = String(activePage);
                        jumpInput.blur();
                    }
                });
                jumpForm.addEventListener('submit', function (event) {
                    event.preventDefault();
                    const totalPages = Math.max(1, asInt(currentLeaderboard.totalPages, 1));
                    const raw = String(jumpInput.value || '').trim();
                    if (!/^\d+$/.test(raw)) {
                        jumpInput.value = String(activePage);
                        try { jumpInput.select(); } catch (error) {}
                        return;
                    }
                    let target = parseInt(raw, 10);
                    target = Math.min(totalPages, Math.max(1, target));
                    jumpInput.value = String(target);
                    if (target === activePage) {
                        jumpInput.blur();
                        return;
                    }
                    committing = true;
                    loadLeaderboard(activeSort, target, activeCategory);
                });
            }
        }

        try {
            const results = await Promise.all([
                fetchOverviewStats(),
                fetchLeaderboard(activeSort, activePage, activeCategory),
            ]);
            if (token !== currentToken) return;
            const overview = results[0];
            if (results[1] && results[1].rows.length) {
                currentLeaderboard = results[1];
                activePage = results[1].page;
            }
            const slot = document.getElementById('overviewSlot');
            if (slot) slot.outerHTML = overviewSectionHtml(overview.tiles, overview.errorMessage);
            const todaySlot = document.getElementById('todaySlot');
            if (todaySlot) todaySlot.outerHTML = todayStatsSectionHtml(overview.todayTiles);
            renderLeaderboard(currentLeaderboard, activeSort, false);
            const communitySlot = document.getElementById('communitySlot');
            if (communitySlot) communitySlot.outerHTML = communityDetailsSectionHtml(overview.categories, overview.history);
        } catch (error) {
            if (token !== currentToken) return;
            const slot = document.getElementById('overviewSlot');
            if (slot) slot.outerHTML = overviewSectionHtml([], STATS_ERROR_MESSAGE);
        }
    }

    function bindHomeEvents() {
        const messageEl = document.getElementById('searchMsg');
        if (!messageEl) return;

        function showError(text) {
            messageEl.innerHTML = '<div class="alert alert-warning" role="alert">' + esc(text) + '</div>';
        }

        appEl.querySelectorAll('.search-card form[data-kind]').forEach(function (form) {
            form.addEventListener('submit', function (event) {
                event.preventDefault();
                messageEl.innerHTML = '';
                const kind = form.getAttribute('data-kind');
                const input = form.querySelector('input');
                const value = input ? input.value.trim() : '';
                if (!value) {
                    showError(kind === 'video' ? '请输入视频 ID 或B站视频链接.' : '请填写检索内容.');
                    if (input) input.focus();
                    return;
                }
                if (kind === 'video') {
                    let videoId;
                    try {
                        videoId = extractVideoId(value);
                    } catch (error) {
                        showError(error.message);
                        return;
                    }
                    navigate(buildHash('video/' + encodeURIComponent(videoId)));
                } else if (kind === 'username') {
                    navigate(buildHash('username/' + encodeURIComponent(value)));
                } else if (kind === 'userid') {
                    navigate(buildHash('userid/' + encodeURIComponent(value)));
                } else if (kind === 'uuid') {
                    navigate(buildHash('uuid/' + encodeURIComponent(value)));
                }
            });
        });

        appEl.querySelectorAll('.search-card .btn-primary').forEach(function (button) {
            button.addEventListener('mousemove', function (event) {
                const rect = button.getBoundingClientRect();
                button.style.setProperty('--glow-x', (event.clientX - rect.left) + 'px');
                button.style.setProperty('--glow-y', (event.clientY - rect.top) + 'px');
            });
        });
    }

    /* ------------------------------------------------------------------ */
    /* Settings                                                            */
    /* ------------------------------------------------------------------ */

    function settingsNoteHtml(iconName, title, body) {
        return '<li class="settings-note">' +
            '<span class="settings-note-icon" aria-hidden="true">' + icon(iconName) + '</span>' +
            '<div class="settings-note-body">' +
                '<div class="settings-note-title">' + esc(title) + '</div>' +
                '<p>' + body + '</p>' +
            '</div>' +
        '</li>';
    }

    function renderSettings(route) {
        const api = getStoredApi();
        const saved = route.query.get('saved') || '';
        let savedMessage = '';
        if (saved === 'reset') savedMessage = '已清除当前 API 地址, 请重新填写.';
        else if (saved === '1') savedMessage = 'API 地址已保存.';

        const setupAlert = !api
            ? '<div class="alert alert-warning settings-setup-alert" role="status"><strong>首次使用需要先填写 API 接口.</strong> 本站没有内置默认 API, 也不提供预设服务器; 请在下方手动输入一个 SponsorBlock 兼容的 API 服务器地址 (可以是服务器源站或完整 API 地址), 然后点击"保存". 保存前不会发起任何 API 请求.</div>'
            : '';

        const customStatus = api
            ? '<span class="badge settings-pill settings-pill--custom"><span class="settings-pill-dot" aria-hidden="true"></span>自定义</span><div class="stat-hint">正在使用保存在当前浏览器的地址.</div>'
            : '<span class="badge settings-pill settings-pill--default"><span class="settings-pill-dot" aria-hidden="true"></span>未配置</span><div class="stat-hint">填写并保存 API 地址后生效.</div>';

        const notes = [
            settingsNoteHtml('info', '仅保存在此浏览器',
                '保存的 API 地址会写入当前浏览器的 localStorage, 不会保存到服务器, 也不会影响其他浏览器或用户. 清除浏览器站点数据或点击"清除地址"后需要重新填写 API 地址.'),
            settingsNoteHtml('shield', '只使用你信任的服务器',
                'API 请求由你的浏览器直接发起, 而不是由本站服务器代为发出. 请只填写你信任的服务器; 对方可能收到你浏览器发出的请求内容.'),
            settingsNoteHtml('link', '需要自己提供 API 地址',
                '本站不内置默认 API, 也不提供预设服务器, 与扩展的服务器设置方式一致: 请自行填写一个你信任的 SponsorBlock 兼容 API 服务器地址. 该 API 必须允许跨域访问 (CORS); 在 HTTPS 页面下必须使用 HTTPS 地址. 可以从扩展的服务器设置中复制地址, 或使用自建的兼容服务器.'),
        ].join('');

        setApp(
            '<div class="settings-page">' +
                setupAlert +
                '<section class="page-section glass glow-border settings-status-card" aria-labelledby="settings-status-title">' +
                    '<div class="section-head"><h2 class="section-title" id="settings-status-title">当前 API 地址</h2></div>' +
                    '<div class="settings-current-panel">' +
                        '<div class="settings-current-label">当前生效地址</div>' +
                        (api
                            ? '<div class="settings-current-url" title="' + esc(api) + '">' + esc(api) + '</div>'
                            : '<div class="settings-current-url settings-current-url--empty">尚未配置 API 接口</div>') +
                    '</div>' +
                    '<div class="user-stats user-stats--zh settings-facts">' +
                        '<div class="user-stat-tile"><div class="user-stat-label">默认地址</div><div class="user-stat-value"><span class="settings-url settings-url--empty">未设置</span></div><div class="stat-hint">站点没有内置默认 API, 首次使用需自行填写.</div></div>' +
                        '<div class="user-stat-tile"><div class="user-stat-label">自定义状态</div><div class="user-stat-value">' + customStatus + '</div></div>' +
                        '<div class="user-stat-tile"><div class="user-stat-label">自定义地址</div><div class="user-stat-value"><span class="badge settings-pill settings-pill--enabled"><span class="settings-pill-dot" aria-hidden="true"></span>已启用</span><div class="stat-hint">可以在下方填写并保存自定义地址.</div></div></div>' +
                    '</div>' +
                '</section>' +
                '<section class="page-section glass glow-border settings-form-card" aria-labelledby="settings-form-title">' +
                    '<div class="section-head"><h2 class="section-title" id="settings-form-title">' + (api ? '修改 API 地址' : '填写 API 地址') + '</h2></div>' +
                    '<div id="settingsMsg" role="alert">' + (savedMessage ? '<div class="alert alert-success" role="status">' + esc(savedMessage) + '</div>' : '') + '</div>' +
                    '<form method="get" action="#/settings" class="settings-form" id="settingsForm" novalidate>' +
                        '<label class="form-label" for="api_base">服务器地址或完整 API 地址</label>' +
                        '<input type="text" name="api_base" id="api_base" class="form-control settings-input" value="' + esc(api) + '" placeholder="https://example.com/api" autocomplete="url" inputmode="url" spellcheck="false" maxlength="2048" aria-describedby="api_base_help">' +
                        '<div class="form-text settings-help" id="api_base_help">' +
                            icon('info') +
                            '<span class="settings-help-text">输入服务器源站 (例如 https://example.com) 时会自动补上 /api; 带路径的地址会作为完整 API 地址使用 (例如 https://example.com/api). 仅支持 http:// 或 https://, 不能包含账号密码, 查询参数或片段; 只支持 ASCII 字母, 数字以及 . _ ~ : / % [ ] - 等安全字符 (路径中的其他字符请使用百分号编码); 地址最多 2048 个字符.</span>' +
                        '</div>' +
                        '<div class="settings-actions">' +
                            '<button type="submit" class="btn btn-primary">保存</button>' +
                            '<button type="button" class="btn btn-secondary" id="clearApiBtn"' + (api ? '' : ' disabled') + '>清除地址</button>' +
                        '</div>' +
                    '</form>' +
                '</section>' +
                '<section class="page-section glass glow-border settings-notes-card" aria-labelledby="settings-notes-title">' +
                    '<div class="section-head"><h2 class="section-title" id="settings-notes-title">说明与安全提示</h2></div>' +
                    '<ul class="settings-notes">' + notes + '</ul>' +
                '</section>' +
            '</div>'
        );
        bindSettingsEvents(route);
    }

    function bindSettingsEvents(route) {
        const form = document.getElementById('settingsForm');
        const input = document.getElementById('api_base');
        const messageEl = document.getElementById('settingsMsg');
        const clearBtn = document.getElementById('clearApiBtn');
        if (!form || !input || !messageEl) return;

        form.addEventListener('submit', function (event) {
            event.preventDefault();
            messageEl.innerHTML = '';
            const result = validateApiBase(input.value);
            if (!result.ok) {
                messageEl.innerHTML = '<div class="alert alert-danger" role="alert">' + esc(result.error) + '</div>';
                input.focus();
                return;
            }
            if (!setStoredApi(result.value)) {
                messageEl.innerHTML = '<div class="alert alert-danger" role="alert">无法保存到浏览器存储, 请检查浏览器隐私设置后重试.</div>';
                return;
            }
            updateFooter();
            const next = safeNext(route.query.get('next'));
            if (next) navigate(next);
            else navigate(buildHash('settings', { saved: '1' }));
        });

        if (clearBtn) {
            clearBtn.addEventListener('click', function () {
                clearStoredApi();
                updateFooter();
                navigate(buildHash('settings', { saved: 'reset' }));
            });
        }
    }

    /* ------------------------------------------------------------------ */
    /* Segment filters, table and pagination                               */
    /* ------------------------------------------------------------------ */

    function defaultVideoFilters() {
        return {
            categories: [],
            actionTypes: [],
            minVotes: '',
            maxVotes: '',
            minViews: '',
            maxViews: '',
            locked: '',
            hidden: '',
            ignored: '',
            user: '',
        };
    }

    function parseFiltersFromRoute(query) {
        const filters = defaultVideoFilters();
        const seenCats = new Set();
        query.getAll('category').forEach(function (value) {
            const key = normalizeCategoryKey(value);
            if (CATEGORY_KEYS.indexOf(key) >= 0 && !seenCats.has(key)) {
                seenCats.add(key);
                filters.categories.push(key);
            }
        });
        const seenActions = new Set();
        query.getAll('actionType').forEach(function (value) {
            if (ACTION_KEYS.indexOf(value) >= 0 && !seenActions.has(value)) {
                seenActions.add(value);
                filters.actionTypes.push(value);
            }
        });
        ['minVotes', 'maxVotes', 'minViews', 'maxViews'].forEach(function (key) {
            const raw = asText(query.get(key) || '').trim();
            if (raw) filters[key] = raw;
        });
        ['locked', 'hidden', 'ignored'].forEach(function (key) {
            const raw = asText(query.get(key) || '').trim();
            if (raw === 'true' || raw === 'false') filters[key] = raw;
        });
        filters.user = asText(query.get('user') || '').trim();
        return filters;
    }

    function parsePageFromRoute(query) {
        const raw = asText(query.get('page') || '').trim();
        if (!raw || !/^\d+$/.test(raw)) return 1;
        const page = parseInt(raw, 10);
        return page >= 1 ? page : 1;
    }

    function filtersActive(filters) {
        return Boolean(
            filters.categories.length ||
            filters.actionTypes.length ||
            filters.minVotes.trim() ||
            filters.maxVotes.trim() ||
            filters.minViews.trim() ||
            filters.maxViews.trim() ||
            filters.locked === 'true' || filters.locked === 'false' ||
            filters.hidden === 'true' || filters.hidden === 'false' ||
            filters.ignored === 'true' || filters.ignored === 'false' ||
            Boolean(asText(filters.user).trim())
        );
    }

    function buildFilterHash(basePath, filters, page) {
        const params = new URLSearchParams();
        ['minVotes', 'maxVotes', 'minViews', 'maxViews'].forEach(function (key) {
            const raw = asText(filters[key]).trim();
            if (raw) params.append(key, raw);
        });
        filters.categories.forEach(function (value) { params.append('category', value); });
        filters.actionTypes.forEach(function (value) { params.append('actionType', value); });
        ['locked', 'hidden', 'ignored'].forEach(function (key) {
            if (filters[key] === 'true' || filters[key] === 'false') params.append(key, filters[key]);
        });
        if (asText(filters.user).trim()) params.append('user', asText(filters.user).trim());
        if (page > 1) params.append('page', String(page));
        const query = params.toString();
        return '#/' + String(basePath).replace(/^\/+/, '') + (query ? '?' + query : '');
    }

    function filterOptionsHtml(name, options, selected) {
        return options.map(function (item) {
            const checked = selected.indexOf(item[0]) >= 0 ? ' checked' : '';
            return '<label class="filter-option"><input type="checkbox" name="' + esc(name) + '" value="' + esc(item[0]) + '"' + checked + '><span>' + esc(item[1]) + '</span></label>';
        }).join('');
    }

    function statusOptionsHtml(name, selected) {
        return [['', '全部'], ['true', '包含'], ['false', '排除']].map(function (item) {
            return '<option value="' + esc(item[0]) + '"' + (selected === item[0] ? ' selected' : '') + '>' + esc(item[1]) + '</option>';
        }).join('');
    }

    function buildUserChoices(segments, summaries) {
        const users = new Map();
        (Array.isArray(segments) ? segments : []).forEach(function (raw) {
            const userId = asText(raw && raw.userID);
            if (!userId) return;
            const summary = summaries ? summaries[userId] : null;
            const customName = summary && summary.customName ? summary.customName : '';
            const label = customName || userId;
            if (!users.has(userId) || (users.get(userId) === userId && customName)) {
                users.set(userId, label);
            }
        });
        return Array.from(users.entries()).sort(function (a, b) {
            const cmp = a[1].toLowerCase().localeCompare(b[1].toLowerCase());
            return cmp !== 0 ? cmp : a[0].localeCompare(b[0]);
        });
    }

    function userOptionsHtml(choices, selected) {
        const opts = [['', '全部']].concat(Array.isArray(choices) ? choices : []);
        return opts.map(function (item) {
            return '<option value="' + esc(item[0]) + '"' + (selected === item[0] ? ' selected' : '') + '>' + esc(item[1]) + '</option>';
        }).join('');
    }

    function filterCardHtml(filters, userChoices) {
        return '<div class="page-section glass glow-border">' +
            '<div class="section-head"><h2 class="section-title">条件筛选</h2></div>' +
            '<div id="filterError" role="alert"></div>' +
            '<form action="" method="get" id="filterForm" class="filter-form" novalidate>' +
                '<div class="filter-grid">' +
                    '<div class="filter-field"><label class="form-label" for="filter-minVotes">票数下限</label><input type="number" step="1" name="minVotes" id="filter-minVotes" class="form-control" placeholder="默认 (-9999)" title="留空时默认传入 -9999 以获取全部数据" value="' + esc(filters.minVotes) + '"></div>' +
                    '<div class="filter-field"><label class="form-label" for="filter-maxVotes">票数上限</label><input type="number" step="1" name="maxVotes" id="filter-maxVotes" class="form-control" placeholder="不限" value="' + esc(filters.maxVotes) + '"></div>' +
                    '<div class="filter-field"><label class="form-label" for="filter-minViews">观看下限</label><input type="number" step="1" name="minViews" id="filter-minViews" class="form-control" placeholder="不限" value="' + esc(filters.minViews) + '"></div>' +
                    '<div class="filter-field"><label class="form-label" for="filter-maxViews">观看上限</label><input type="number" step="1" name="maxViews" id="filter-maxViews" class="form-control" placeholder="不限" value="' + esc(filters.maxViews) + '"></div>' +
                '</div>' +
                '<div class="filter-grid filter-grid--options">' +
                    '<div class="filter-field filter-field--category"><div class="form-label" id="filter-category-label">类型 (可多选)</div><div class="filter-option-grid" role="group" aria-labelledby="filter-category-label">' + filterOptionsHtml('category', CATEGORIES, filters.categories) + '</div></div>' +
                    '<div class="filter-field filter-field--action"><div class="form-label" id="filter-actionType-label">操作类型 (可多选)</div><div class="filter-option-grid" role="group" aria-labelledby="filter-actionType-label">' + filterOptionsHtml('actionType', ACTIONS, filters.actionTypes) + '</div></div>' +
                    '<div class="filter-field"><label class="form-label" for="filter-locked">固定</label><select name="locked" id="filter-locked" class="form-select">' + statusOptionsHtml('locked', filters.locked) + '</select></div>' +
                    '<div class="filter-field"><label class="form-label" for="filter-hidden">隐藏</label><select name="hidden" id="filter-hidden" class="form-select">' + statusOptionsHtml('hidden', filters.hidden) + '</select></div>' +
                    '<div class="filter-field"><label class="form-label" for="filter-ignored">被忽略</label><select name="ignored" id="filter-ignored" class="form-select">' + statusOptionsHtml('ignored', filters.ignored) + '</select></div>' +
                    '<div class="filter-field"><label class="form-label" for="filter-user">提交用户</label><select name="user" id="filter-user" class="form-select">' + userOptionsHtml(userChoices, filters.user) + '</select></div>' +
                '</div>' +
                '<div class="filter-actions">' +
                    '<button type="submit" class="btn btn-primary">筛选</button>' +
                    '<button type="button" class="formreset btn btn-secondary">清除</button>' +
                '</div>' +
            '</form>' +
        '</div>';
    }

    function readFilterForm(form) {
        const data = new FormData(form);
        return {
            categories: data.getAll('category').map(String),
            actionTypes: data.getAll('actionType').map(String),
            minVotes: asText(data.get('minVotes')).trim(),
            maxVotes: asText(data.get('maxVotes')).trim(),
            minViews: asText(data.get('minViews')).trim(),
            maxViews: asText(data.get('maxViews')).trim(),
            locked: asText(data.get('locked')),
            hidden: asText(data.get('hidden')),
            ignored: asText(data.get('ignored')),
            user: asText(data.get('user')).trim(),
        };
    }

    const MAX_SEGMENT_PAGES = 50;

    function sortSegmentsByStartTime(segments) {
        return segments.slice().sort(function (a, b) {
            const startDiff = asFloat(a && a.startTime) - asFloat(b && b.startTime);
            if (startDiff !== 0) return startDiff;
            const endDiff = asFloat(a && a.endTime) - asFloat(b && b.endTime);
            if (endDiff !== 0) return endDiff;
            return asInt(a && a.timeSubmitted, 0) - asInt(b && b.timeSubmitted, 0);
        });
    }

    async function fetchAllSegments(videoId, baseParams) {
        const allRaw = [];
        const seenUuids = new Set();
        let totalCount = 0;
        for (let apiPage = 0; apiPage < MAX_SEGMENT_PAGES; apiPage += 1) {
            const params = Object.assign({}, baseParams, { page: apiPage });
            let data;
            try {
                data = await apiGet('searchSegments', params);
            } catch (error) {
                if (error instanceof ApiError && error.pageStatus === 404) {
                    data = { segmentCount: 0, segments: [] };
                } else {
                    throw error;
                }
            }
            if (!data || typeof data !== 'object') break;
            const rawSegments = Array.isArray(data.segments) ? data.segments : [];
            if (apiPage === 0) {
                totalCount = Math.max(0, asInt(data.segmentCount, rawSegments.length));
            }
            if (!rawSegments.length) break;
            let added = 0;
            rawSegments.forEach(function (raw) {
                if (!raw || typeof raw !== 'object') return;
                const uuid = asText(raw.UUID);
                if (uuid) {
                    if (seenUuids.has(uuid)) return;
                    seenUuids.add(uuid);
                }
                allRaw.push(raw);
                added += 1;
            });
            if (added === 0) break;
            if (totalCount && allRaw.length >= totalCount) break;
            if (apiPage === 0 && totalCount === 0) break;
            if (rawSegments.length < PAGE_SIZE && allRaw.length >= totalCount) break;
        }
        return sortSegmentsByStartTime(allRaw);
    }

    function filterSegmentsByUser(segments, query, summaries) {
        const needle = asText(query).trim().toLowerCase();
        if (!needle) return segments;
        return segments.filter(function (raw) {
            const userId = asText(raw && raw.userID);
            if (userId.toLowerCase().indexOf(needle) >= 0) return true;
            const summary = summaries ? summaries[userId] : null;
            const customName = summary && summary.customName ? summary.customName : '';
            return Boolean(customName && customName.toLowerCase().indexOf(needle) >= 0);
        });
    }

    async function fetchSegmentPage(videoId, filters, page) {
        const errors = [];
        const ints = {};
        [['minVotes', '票数下限'], ['maxVotes', '票数上限'], ['minViews', '观看下限'], ['maxViews', '观看上限']].forEach(function (pair) {
            const text = asText(filters[pair[0]]).trim();
            if (!text) {
                ints[pair[0]] = null;
                return;
            }
            if (!/^-?\d+$/.test(text)) {
                errors.push(pair[1] + '必须是整数');
                ints[pair[0]] = null;
                return;
            }
            ints[pair[0]] = parseInt(text, 10);
        });
        const params = {
            videoID: videoId,
            actionTypes: filters.actionTypes.length ? filters.actionTypes : ACTION_KEYS,
            minVotes: -9999,
        };
        if (filters.categories.length) params.categories = expandCategoryKeys(filters.categories);
        ['minVotes', 'maxVotes', 'minViews', 'maxViews'].forEach(function (key) {
            if (ints[key] !== null) params[key] = ints[key];
        });
        ['locked', 'hidden', 'ignored'].forEach(function (key) {
            if (filters[key] === 'true') params[key] = true;
            else if (filters[key] === 'false') params[key] = false;
        });
        const allSegments = await fetchAllSegments(videoId, params);
        const summaries = await resolveUserSummaries(allSegments.map(function (raw) { return raw.userID; }));
        const filtered = filterSegmentsByUser(allSegments, filters.user, summaries);
        const totalCount = filtered.length;
        const totalPages = Math.max(1, Math.ceil(totalCount / PAGE_SIZE));
        const safePage = Math.min(Math.max(1, page), totalPages);
        const start = (safePage - 1) * PAGE_SIZE;
        return {
            segments: filtered.slice(start, start + PAGE_SIZE),
            allSegments: allSegments,
            summaries: summaries,
            totalCount: totalCount,
            page: safePage,
            filterError: errors.length ? '筛选参数无效: ' + errors.join('; ') + '.' : '',
        };
    }

    async function fetchTotalCount(videoId) {
        const allSegments = await fetchAllSegments(videoId, { videoID: videoId, actionTypes: ACTION_KEYS, minVotes: -9999 });
        return allSegments.length;
    }

    async function fetchLockGroups(videoId) {
        const actionTypes = ['skip', 'mute', 'full'];
        const results = await Promise.all(actionTypes.map(async function (action) {
            try {
                const data = await apiGet('lockCategories', { videoID: videoId, actionTypes: [action] });
                if (!data || typeof data !== 'object') return null;
                const rawCategories = Array.isArray(data.categories) ? data.categories : [];
                const reason = asText(data.reason);
                const locks = rawCategories.filter(Boolean).map(function (category) {
                    return { category: asText(category), reason: reason };
                });
                return locks.length ? locks : null;
            } catch (error) {
                return null;
            }
        }));
        return { skip: results[0], mute: results[1], full: results[2] };
    }

    function lockValueHtml(locks) {
        if (!locks || !locks.length) return '<span>—</span>';
        return locks.map(function (lock, index) {
            return '<span title="' + esc(lock.reason) + '">' + esc(categoryLabel(lock.category)) + '</span>' + (index < locks.length - 1 ? ' · ' : '');
        }).join('');
    }

    function summarizeSegmentStates(segments, activeUuids) {
        const items = Array.isArray(segments) ? segments : [];
        let hiddenFlagCount = 0;
        let missingFromSkipCount = 0;
        let lockedCount = 0;
        const contributors = new Set();
        items.forEach(function (raw) {
            const hidden = asInt(raw && raw.hidden, 0);
            const uuid = asText(raw && raw.UUID);
            const userId = asText(raw && raw.userID);
            if (userId) contributors.add(userId);
            if (hidden) {
                hiddenFlagCount += 1;
            } else if (activeUuids && uuid && !activeUuids.has(uuid)) {
                missingFromSkipCount += 1;
            }
            if (asInt(raw && raw.locked, 0)) {
                lockedCount += 1;
            }
        });
        return {
            hiddenCount: hiddenFlagCount + missingFromSkipCount,
            hiddenFlagCount: hiddenFlagCount,
            missingFromSkipCount: missingFromSkipCount,
            lockedCount: lockedCount,
            contributorCount: contributors.size,
        };
    }

    function updateVideoSummaryTiles(summary) {
        const hiddenEl = document.getElementById('video-hidden-count');
        if (hiddenEl) hiddenEl.textContent = String(summary.hiddenCount);
        const lockedEl = document.getElementById('video-locked-count');
        if (lockedEl) lockedEl.textContent = String(summary.lockedCount);
        const contributorEl = document.getElementById('video-contributor-count');
        if (contributorEl) contributorEl.textContent = String(summary.contributorCount);
    }

    function videoInfoHtml(totalSubmissions, currentFilterCount, lockGroups, summary, showZeroAlert) {
        const stats = summary || { hiddenCount: 0, hiddenFlagCount: 0, missingFromSkipCount: 0, lockedCount: 0, contributorCount: 0 };
        return (showZeroAlert && totalSubmissions === 0
                ? '<div class="alert alert-info mb-2" role="alert">当前视频还没有片段数据. 请确认视频 ID 是否正确, 或稍后再试.</div>'
                : '') +
            '<div class="section-head"><h2 class="section-title">视频信息</h2></div>' +
            '<div class="user-stats video-stats">' +
                '<div class="user-stat-tile user-stat-tile--span-2"><div class="user-stat-label">提交数量</div><div class="user-stat-value">' + esc(totalSubmissions) + '</div></div>' +
                '<div class="user-stat-tile"><div class="user-stat-label">当前筛选</div><div class="user-stat-value" id="video-current-count">' + esc(currentFilterCount) + '</div></div>' +
                '<div class="user-stat-tile"><div class="user-stat-label">提交用户数</div><div class="user-stat-value" id="video-contributor-count">' + esc(stats.contributorCount) + '</div></div>' +
                '<div class="user-stat-tile"><div class="user-stat-label">被隐藏的片段</div><div class="user-stat-value" id="video-hidden-count">' + esc(stats.hiddenCount) + '</div></div>' +
                '<div class="user-stat-tile"><div class="user-stat-label">被固定的片段</div><div class="user-stat-value" id="video-locked-count">' + esc(stats.lockedCount) + '</div></div>' +
            '</div>';
    }

    async function fetchActiveSegmentUuids(videoId) {
        if (!videoId) return null;
        try {
            const items = await apiGet('skipSegments', {
                videoID: videoId,
                categories: expandCategoryKeys(CATEGORY_KEYS),
                actionTypes: ACTION_KEYS,
            });
            if (!Array.isArray(items)) return null;
            const set = new Set();
            items.forEach(function (item) {
                if (item && typeof item === 'object' && asText(item.UUID)) {
                    set.add(asText(item.UUID));
                }
            });
            return set;
        } catch (error) {
            if (error instanceof ApiError && error.pageStatus === 404) return new Set();
            return null;
        }
    }

    function segmentHiddenInfo(raw, activeUuids) {
        const hidden = asInt(raw && raw.hidden, 0);
        const uuid = asText(raw && raw.UUID);
        if (hidden === 2) return { text: '❌', title: '该片段被自动审核机制隐藏' };
        if (hidden) return { text: '❌', title: '该片段因视频时长变化被隐藏' };
        if (activeUuids && uuid && !activeUuids.has(uuid)) {
            return { text: '✅', title: '未在 skipSegments 中返回 (已隐藏或未生效)' };
        }
        return { text: '—', title: '' };
    }

    function segmentRowHtml(raw, summary, activeUuids) {
        const uuid = asText(raw.UUID);
        const userId = asText(raw.userID);
        const start = asFloat(raw.startTime);
        const end = asFloat(raw.endTime);
        const category = asText(raw.category);
        const action = asText(raw.actionType);
        const description = asText(raw.description);
        const hiddenInfo = segmentHiddenInfo(raw, activeUuids);
        const shadow = asInt(raw.shadowHidden, 0);
        const locked = asInt(raw.locked, 0);
        const customName = summary && summary.customName ? summary.customName : '';
        const vip = Boolean(summary && summary.vip);
        const votes = esc(asInt(raw.votes, 0)) +
            (locked ? ' <span title="该片段被 VIP 固定">🔒</span>' : '') +
            (vip ? ' <span title="该用户为 VIP">👑</span>' : '');
        const uuidCell = uuid
            ? '<div class="cell-grid">' +
                '<textarea class="form-control uuid" name="UUID" readonly aria-label="片段 UUID">' + esc(uuid) + '</textarea>' +
                '<div class="cell-actions">' +
                    '<button type="button" class="clip" data-value="' + esc(uuid) + '" title="复制" aria-label="复制片段 UUID">' + icon('copy') + '</button>' +
                    '<a href="' + esc(buildHash('uuid/' + encodeURIComponent(uuid))) + '" class="cell-link" title="查看片段详情" aria-label="查看片段详情">' + icon('external') + '</a>' +
                '</div>' +
              '</div>'
            : '<span class="text-muted">—</span>';
        const usernameCell = customName
            ? '<div class="cell-grid">' +
                '<textarea class="form-control" name="Username" readonly aria-label="用户名">' + esc(customName) + '</textarea>' +
                '<div class="cell-actions">' +
                    '<button type="button" class="clip" data-value="' + esc(customName) + '" title="复制" aria-label="复制用户名">' + icon('copy') + '</button>' +
                    '<a href="' + esc(buildHash('username/' + encodeURIComponent(customName))) + '" class="cell-link" title="查看同名用户" aria-label="查看同名用户">' + icon('external') + '</a>' +
                '</div>' +
              '</div>'
            : (userId
                ? '<div class="cell-grid">' +
                    '<textarea class="form-control userid" name="UserID" readonly aria-label="用户 ID">' + esc(userId) + '</textarea>' +
                    '<div class="cell-actions">' +
                        '<button type="button" class="clip" data-value="' + esc(userId) + '" title="复制" aria-label="复制用户 ID">' + icon('copy') + '</button>' +
                        '<a href="' + esc(buildHash('userid/' + encodeURIComponent(userId))) + '" class="cell-link" title="查看用户详情" aria-label="查看用户详情">' + icon('external') + '</a>' +
                    '</div>' +
                  '</div>'
                : '<span class="text-muted">—</span>');
        return '<tr>' +
            '<td class="text-nowrap">' + esc(fmtSubmitted(raw.timeSubmitted)) + '</td>' +
            '<td class="text-nowrap">' + esc(fmtTimecode(start)) + '</td>' +
            '<td class="text-nowrap">' + esc(fmtTimecode(end)) + '</td>' +
            '<td class="text-nowrap">' + esc(fmtTimecode(end - start)) + '</td>' +
            '<td class="text-nowrap">' + votes + '</td>' +
            '<td class="text-nowrap">' + esc(asInt(raw.views, 0)) + '</td>' +
            '<td><span' + (description ? ' title="' + esc(description) + '"' : '') + '>' + esc(categoryLabel(category)) + '</span></td>' +
            '<td class="text-nowrap"><span' + (action ? ' title="' + esc(action) + '"' : '') + '>' + esc(actionIcon(action)) + '</span></td>' +
            '<td class="text-nowrap"><span' + (hiddenInfo.title ? ' title="' + esc(hiddenInfo.title) + '"' : '') + '>' + hiddenInfo.text + '</span></td>' +
            '<td class="text-nowrap"><span' + (shadow ? ' title="该片段已被伪隐藏"' : '') + '>' + (shadow ? '❌' : '—') + '</span></td>' +
            '<td>' + uuidCell + '</td>' +
            '<td>' + usernameCell + '</td>' +
        '</tr>';
    }

    function segmentAreaHtml(data, page, totalPages, totalCount, basePath, filters, summaries, activeUuids) {
        const segments = Array.isArray(data.segments) ? data.segments : [];
        const rows = segments.length
            ? segments.map(function (raw) {
                const summary = summaries ? summaries[asText(raw.userID)] : null;
                return segmentRowHtml(raw, summary, activeUuids);
            }).join('')
            : '<tr><td colspan="12" class="empty-state">没有符合条件的片段</td></tr>';
        let nav = '';
        if (totalPages > 1) {
            const prevHtml = page > 1
                ? '<a class="page-link" href="' + esc(buildFilterHash(basePath, filters, page - 1)) + '" rel="prev" data-page="' + (page - 1) + '">上一页</a>'
                : '<span class="page-link">上一页</span>';
            const nextHtml = page < totalPages
                ? '<a class="page-link" href="' + esc(buildFilterHash(basePath, filters, page + 1)) + '" rel="next" data-page="' + (page + 1) + '">下一页</a>'
                : '<span class="page-link">下一页</span>';
            nav = '<nav aria-label="片段列表分页"><ul class="pagination mb-0">' +
                '<li class="page-item' + (page > 1 ? '' : ' disabled') + '">' + prevHtml + '</li>' +
                '<li class="page-item disabled"><span class="page-link">' + page + ' / ' + totalPages + '</span></li>' +
                '<li class="page-item' + (page < totalPages ? '' : ' disabled') + '">' + nextHtml + '</li>' +
            '</ul></nav>';
        }
        return '<div class="table-container"><div class="table-responsive">' +
                '<table class="table table-hover modern-table align-middle">' +
                    '<thead><tr>' +
                        '<th scope="col">提交时间</th><th scope="col">开始</th><th scope="col">结束</th><th scope="col">时长</th>' +
                        '<th scope="col">票数</th><th scope="col">观看</th><th scope="col">类型</th><th scope="col">操作</th>' +
                        '<th scope="col">隐藏</th><th scope="col">伪隐藏</th><th scope="col">UUID</th><th scope="col">用户名/ID</th>' +
                    '</tr></thead>' +
                    '<tbody>' + rows + '</tbody>' +
                '</table>' +
            '</div></div>' +
            '<div class="page-section glass glow-border table-pagination"><div class="table-pagination-inner">' +
                '<div class="table-summary">第 ' + page + ' / ' + totalPages + ' 页 · 共 ' + totalCount + ' 条结果</div>' +
                nav +
            '</div></div>';
    }

    function bindPagination(area, state, loadPage) {
        if (!area) return;
        area.querySelectorAll('a.page-link[data-page]').forEach(function (link) {
            link.addEventListener('click', function (event) {
                event.preventDefault();
                const target = parseInt(link.getAttribute('data-page'), 10);
                if (Number.isFinite(target) && target >= 1) loadPage(target);
            });
        });
    }

    function setFilterError(text) {
        const el = document.getElementById('filterError');
        if (!el) return;
        el.innerHTML = text ? '<div class="alert alert-warning" role="alert">' + esc(text) + '</div>' : '';
    }

    async function loadSegmentTable(options) {
        const { state, area, token, basePath, loadPage } = options;
        const seq = ++state.loadSeq;
        area.innerHTML = '<div class="table-container"><div class="table-responsive"><div class="empty-state">正在加载片段...</div></div></div>';
        let data;
        try {
            data = await fetchSegmentPage(state.videoId, state.filters, state.page);
        } catch (error) {
            if (token !== currentToken || seq !== state.loadSeq) return;
            showApiErrorPage(error);
            return;
        }
        if (token !== currentToken || seq !== state.loadSeq) return;
        let totalPages = Math.max(1, Math.ceil(data.totalCount / PAGE_SIZE));
        if (data.totalCount > 0 && state.page > totalPages) {
            state.page = totalPages;
            history.replaceState(null, '', buildFilterHash(basePath, state.filters, state.page));
            loadPage(totalPages);
            return;
        }
        state.page = data.totalCount > 0 ? Math.min(state.page, totalPages) : 1;
        setFilterError(data.filterError);
        const summaries = data.summaries || await resolveUserSummaries((data.segments || []).map(function (raw) { return raw.userID; }));
        if (token !== currentToken || seq !== state.loadSeq) return;
        area.innerHTML = segmentAreaHtml(data, state.page, totalPages, data.totalCount, basePath, state.filters, summaries, state.activeUuids);
        const currentCountEl = document.getElementById('video-current-count');
        if (currentCountEl) currentCountEl.textContent = String(data.totalCount);
        bindPagination(area, state, loadPage);
    }

    function bindFilterEvents(options) {
        const { state, basePath, area, loadPage } = options;
        const form = document.getElementById('filterForm');
        const resetBtn = document.querySelector('#filterForm .formreset');
        if (form) {
            form.addEventListener('submit', function (event) {
                event.preventDefault();
                state.filters = readFilterForm(form);
                state.page = 1;
                loadPage(1);
            });
        }
        if (resetBtn) {
            resetBtn.addEventListener('click', function () {
                if (form) form.reset();
                state.filters = defaultVideoFilters();
                state.page = 1;
                setFilterError('');
                loadPage(1);
            });
        }
    }

    /* ------------------------------------------------------------------ */
    /* Video page                                                          */
    /* ------------------------------------------------------------------ */

    function playerHtml(videoId) {
        return '<div class="player-shell" data-player-shell data-video-id="' + esc(videoId) + '" data-player-state="fallback">' +
            '<div class="ratio ratio-16x9"><iframe src="https://player.bilibili.com/player.html?isOutside=true&bvid=' + encodeURIComponent(videoId) +
            '" title="B站视频播放器" allow="autoplay; fullscreen; picture-in-picture" scrolling="no" border="0" frameborder="no" framespacing="0" allowfullscreen="true"></iframe></div>' +
            '<div class="player-skip-bar">' +
                '<label class="player-skip-toggle">' +
                    '<input type="checkbox" class="form-check-input" data-player-skip-toggle disabled>' +
                    '<span>自动跳过片段</span>' +
                    '<span class="player-skip-badge" title="自动跳过需要完整版 Django 服务端的 B 站 API 代理, 静态 Pages 暂不可用">实验性</span>' +
                '</label>' +
                '<span class="player-skip-status" data-player-skip-status role="status" aria-live="polite">静态页暂不支持自动跳过, 当前使用普通 B 站播放器</span>' +
            '</div>' +
        '</div>';
    }

    async function renderVideoRoute(route, token) {
        const videoId = route.arg;
        if (!isBvid(videoId)) {
            showNotFoundPage({
                label: '未找到',
                title: '未找到该视频',
                message: '视频 ID 格式无效, 请检查输入的 BV 号或B站视频链接是否正确.',
            });
            return;
        }
        document.title = videoId + ' | BFD Browser';
        const filters = parseFiltersFromRoute(route.query);
        const state = { videoId: videoId, filters: filters, page: parsePageFromRoute(route.query), loadSeq: 0, activeUuids: null };
        const basePath = 'video/' + encodeURIComponent(videoId);
        setApp(loadingHtml('正在加载视频片段...'));

        let pageData;
        let lockGroups;
        let allPromise = null;
        let statsSegments;
        let totalSubmissions;
        try {
            const pagePromise = fetchSegmentPage(videoId, filters, state.page);
            const lockPromise = fetchLockGroups(videoId);
            const activePromise = fetchActiveSegmentUuids(videoId);
            allPromise = filtersActive(filters)
                ? fetchAllSegments(videoId, { videoID: videoId, actionTypes: ACTION_KEYS, minVotes: -9999 })
                : null;
            pageData = await pagePromise;
            lockGroups = await lockPromise;
            state.activeUuids = await activePromise;
            statsSegments = allPromise ? await allPromise : (pageData.allSegments || pageData.segments);
            totalSubmissions = statsSegments.length;
        } catch (error) {
            if (token !== currentToken) return;
            showApiErrorPage(error);
            return;
        }
        if (token !== currentToken) return;
        let totalPages = Math.max(1, Math.ceil(pageData.totalCount / PAGE_SIZE));
        if (pageData.totalCount > 0 && state.page > totalPages) {
            state.page = totalPages;
            history.replaceState(null, '', buildFilterHash(basePath, state.filters, state.page));
        }
        if (pageData.totalCount === 0) state.page = 1;

        const summaries = pageData.summaries || await resolveUserSummaries((pageData.segments || []).map(function (raw) { return raw.userID; }));
        if (token !== currentToken) return;

        const statsSummaries = allPromise
            ? await resolveUserSummaries(statsSegments.map(function (raw) { return raw.userID; }))
            : summaries;
        if (token !== currentToken) return;
        const userChoices = buildUserChoices(statsSegments, statsSummaries);

        setApp(
            '<div class="page-section glass glow-border hero-section video-hero">' +
                '<div class="hero-label">视频</div>' +
                '<h1 class="hero-title"><span>' + esc(videoId) + '</span>' +
                    '<a class="hero-external-link" href="https://www.bilibili.com/video/' + encodeURIComponent(videoId) + '" target="_blank" rel="noopener noreferrer">B站' + icon('external') + '</a>' +
                '</h1>' +
            '</div>' +
            '<div class="row layout-row">' +
                '<div class="col-12 col-md-6 col-lg-5"><div class="page-section glass glow-border h-100 video-player-card">' + playerHtml(videoId) + '</div></div>' +
                '<div class="col-12 col-md-6 col-lg-7 min-w-0"><div class="page-section glass glow-border h-100">' +
                    videoInfoHtml(totalSubmissions, pageData.totalCount, lockGroups, summarizeSegmentStates(statsSegments, state.activeUuids), true) +
                '</div></div>' +
            '</div>' +
            filterCardHtml(filters, userChoices) +
            '<div id="segmentArea">' + segmentAreaHtml(pageData, state.page, totalPages, pageData.totalCount, basePath, filters, summaries, state.activeUuids) + '</div>'
        );

        const area = document.getElementById('segmentArea');
        setFilterError(pageData.filterError);
        bindPagination(area, state, loadPage);
        bindFilterEvents({ state: state, basePath: basePath, area: area, loadPage: loadPage });
        if (totalPages > 1 || (pageData.totalCount > 0 && state.page > 1)) {
            history.replaceState(null, '', buildFilterHash(basePath, state.filters, state.page));
        }

        async function loadPage(page) {
            state.page = Math.max(1, page);
            history.pushState(null, '', buildFilterHash(basePath, state.filters, state.page));
            await loadSegmentTable({ state: state, area: area, token: token, basePath: basePath, loadPage: loadPage });
        }
    }

    /* ------------------------------------------------------------------ */
    /* User page                                                           */
    /* ------------------------------------------------------------------ */

    function trimFixed(value, digits) {
        return value.toFixed(digits).replace(/\.?0+$/, '');
    }

    function fmtSavedMs(value) {
        const ms = Math.max(0, asInt(value, 0));
        if (ms < 1000) return '0 秒';
        if (ms < 60000) return Math.round(ms / 1000) + ' 秒';
        if (ms < 3600000) return trimFixed(ms / 60000, 1) + ' 分钟';
        if (ms < 86400000) return trimFixed(ms / 3600000, 1) + ' 小时';
        return trimFixed(ms / 86400000, 2) + ' 天';
    }

    function pad2(value) {
        return String(value).padStart(2, '0');
    }

    function parseDateOnly(value) {
        const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(asText(value));
        if (!match) return null;
        const year = Number(match[1]);
        const month = Number(match[2]);
        const day = Number(match[3]);
        const date = new Date(Date.UTC(year, month - 1, day));
        if (date.getUTCFullYear() !== year || date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day) return null;
        return date;
    }

    function isoDateUtc(date) {
        return date.getUTCFullYear() + '-' + pad2(date.getUTCMonth() + 1) + '-' + pad2(date.getUTCDate());
    }

    function fmtGeneratedAt(value) {
        const ms = Date.parse(asText(value));
        if (!Number.isFinite(ms)) return '';
        const date = new Date(ms + 8 * 3600 * 1000);
        return date.getUTCFullYear() + '-' + pad2(date.getUTCMonth() + 1) + '-' + pad2(date.getUTCDate()) + ' ' +
            pad2(date.getUTCHours()) + ':' + pad2(date.getUTCMinutes());
    }

    function parseContributionImpact(rawImpact) {
        const byDate = {};
        const ordered = [];
        if (!Array.isArray(rawImpact)) return { byDate: byDate, ordered: ordered };
        rawImpact.forEach(function (raw) {
            if (!raw || typeof raw !== 'object') return;
            const date = asText(raw.date);
            if (!parseDateOnly(date)) return;
            const status = asText(raw.status).toLowerCase();
            if (['complete', 'partial', 'unavailable'].indexOf(status) < 0) return;
            const entry = { date: date, status: status, skips: null, savedMs: null };
            if (status === 'complete' || status === 'partial') {
                if (raw.skips !== null && raw.skips !== undefined) entry.skips = Math.max(0, asInt(raw.skips, 0));
                if (raw.savedMs !== null && raw.savedMs !== undefined) entry.savedMs = Math.max(0, asInt(raw.savedMs, 0));
                if (entry.skips === null && entry.savedMs === null) entry.status = 'unavailable';
            }
            byDate[date] = entry;
            ordered.push(entry);
        });
        ordered.sort(function (a, b) { return a.date < b.date ? -1 : a.date > b.date ? 1 : 0; });
        return { byDate: byDate, ordered: ordered };
    }

    function contributionImpactText(entry) {
        if (!entry || (entry.status !== 'complete' && entry.status !== 'partial')) return '';
        const parts = [];
        if (entry.skips !== null && entry.skips !== undefined) parts.push('当天全部片段被跳过 ' + fmtNumber(entry.skips) + ' 次');
        if (entry.savedMs !== null && entry.savedMs !== undefined) parts.push('节省 ' + fmtSavedMs(entry.savedMs));
        if (!parts.length) return '';
        return parts.join(' · ') + (entry.status === 'partial' ? ' (今日截至当前)' : '');
    }

    function parseTopSegments(raw) {
        const result = { bySkips: [], bySavedMs: [] };
        if (!raw || typeof raw !== 'object') return result;
        ['bySkips', 'bySavedMs'].forEach(function (key) {
            if (!Array.isArray(raw[key])) return;
            raw[key].slice(0, 10).forEach(function (item) {
                if (!item || typeof item !== 'object') return;
                const uuid = asText(item.uuid || item.UUID);
                const videoId = asText(item.videoID);
                if (!uuid || !videoId || videoId.indexOf('/') >= 0) return;
                const part = asInt(item.part, 0);
                result[key].push({
                    uuid: uuid,
                    videoID: videoId,
                    title: asText(item.title),
                    part: part > 0 ? part : null,
                    startTime: asFloat(item.startTime),
                    endTime: asFloat(item.endTime),
                    category: asText(item.category),
                    skips: Math.max(0, asInt(item.skips, 0)),
                    savedMs: Math.max(0, asInt(item.savedMs, 0)),
                });
            });
        });
        return result;
    }

    function contributionTopHasData(raw) {
        return Boolean(raw && typeof raw === 'object' &&
            (Array.isArray(raw.bySkips) || Array.isArray(raw.bySavedMs)));
    }

    function parseContributionView(raw) {
        if (!raw || typeof raw !== 'object') return null;
        const today = asText(raw.today);
        let todayDate = parseDateOnly(today);
        const detailStart = asText(raw.detailStart);
        const generatedDisplay = fmtGeneratedAt(raw.generatedAt);
        const todaySubmissions = Math.max(0, asInt(raw.todaySubmissions, 0));
        const impact = parseContributionImpact(raw.impact);
        const todayImpactRaw = today ? impact.byDate[today] : null;
        const todayImpact = todayImpactRaw && (todayImpactRaw.status === 'complete' || todayImpactRaw.status === 'partial') ? todayImpactRaw : null;

        const todaySubmissionsHint = todaySubmissions > 0 ? '今日 +' + fmtNumber(todaySubmissions) + ' 个片段' : '';
        const todaySavedHint = todayImpact && todayImpact.savedMs !== null && todayImpact.savedMs > 0
            ? '今日 +' + fmtSavedMs(todayImpact.savedMs)
            : '';
        const todaySkipsHint = todayImpact && todayImpact.skips !== null && todayImpact.skips > 0
            ? '今日 +' + fmtNumber(todayImpact.skips) + ' 次'
            : '';

        const extraStatTiles = [];
        if (raw.lifetime && typeof raw.lifetime === 'object') {
            const lifetime = {
                skipSegments: Math.max(0, asInt(raw.lifetime.skipSegments, 0)),
                usedSegments: Math.max(0, asInt(raw.lifetime.usedSegments, 0)),
                positiveSegments: Math.max(0, asInt(raw.lifetime.positiveSegments, 0)),
            };
            extraStatTiles.push({
                label: '获得好评',
                value: fmtNumber(lifetime.positiveSegments) + ' 个片段',
                hint: lifetime.skipSegments > 0 ? fmtNumber(lifetime.usedSegments) + ' / ' + fmtNumber(lifetime.skipSegments) + ' 个跳过片段被使用' : '',
            });
        }

        const top = parseTopSegments(raw.topSegments);
        const historicalTop = parseTopSegments(raw.historicalTopSegments);
        const hasTop = contributionTopHasData(raw.topSegments) || contributionTopHasData(raw.historicalTopSegments);

        let year = asInt(raw.year, 0);
        if (!(year >= 2000 && year <= 2100)) {
            const years = [];
            if (Array.isArray(raw.submissions)) {
                raw.submissions.forEach(function (item) {
                    const parsed = item && typeof item === 'object' ? parseDateOnly(item.date) : null;
                    if (parsed) years.push(parsed.getUTCFullYear());
                });
            }
            if (!years.length && todayDate) years.push(todayDate.getUTCFullYear());
            year = years.length ? Math.max.apply(null, years) : 0;
        }
        let calendar = null;
        if (Array.isArray(raw.submissions) && year >= 2000 && year <= 2100) {
            const countMap = {};
            raw.submissions.forEach(function (item) {
                if (!item || typeof item !== 'object') return;
                const date = asText(item.date);
                if (!parseDateOnly(date)) return;
                countMap[date] = (countMap[date] || 0) + Math.max(0, asInt(item.count, 0));
            });
            if (!todayDate) {
                const knownDates = Object.keys(countMap).sort();
                todayDate = knownDates.length ? parseDateOnly(knownDates[knownDates.length - 1]) : null;
            }
            if (!todayDate) todayDate = new Date(Date.UTC(year, 11, 31));
            const todayText = today || isoDateUtc(todayDate);
            const firstDay = new Date(Date.UTC(year, 0, 1));
            const lastDay = new Date(Date.UTC(year, 11, 31));
            const yearPrefix = String(year).padStart(4, '0') + '-';
            let maxCount = 0;
            Object.keys(countMap).forEach(function (dateKey) {
                if (dateKey.indexOf(yearPrefix) === 0 && countMap[dateKey] > maxCount) {
                    maxCount = countMap[dateKey];
                }
            });
            const offset = (firstDay.getUTCDay() + 6) % 7;
            const cells = [];
            for (let i = 0; i < offset; i += 1) cells.push(null);
            let total = 0;
            let activeDays = 0;
            let selectedDate = '';
            let selectedDetail = '';
            for (let time = firstDay.getTime(); time <= lastDay.getTime(); time += 86400000) {
                const day = new Date(time);
                const date = isoDateUtc(day);
                const count = countMap[date] || 0;
                if (count > 0) {
                    total += count;
                    activeDays += 1;
                }
                const isFuture = time > todayDate.getTime();
                const isToday = time === todayDate.getTime();
                let level = 0;
                if (count > 0 && maxCount > 0) {
                    const ratio = count / maxCount;
                    level = ratio <= 0.25 ? 1 : ratio <= 0.5 ? 2 : ratio <= 0.75 ? 3 : 4;
                }
                const impactText = contributionImpactText(impact.byDate[date]);
                let tooltip;
                let detail;
                if (isFuture) {
                    tooltip = date + ': 未来日期';
                    detail = date + ' · 尚未到来';
                } else {
                    const base = date + ': 提交 ' + fmtNumber(count) + ' 个片段';
                    const detailBase = date + ' · 提交 ' + fmtNumber(count) + ' 个片段';
                    tooltip = impactText ? base + ' · ' + impactText : base;
                    detail = impactText ? detailBase + ' · ' + impactText : detailBase;
                }
                cells.push({
                    date: date,
                    count: count,
                    level: level,
                    isFuture: isFuture,
                    isToday: isToday,
                    tooltip: tooltip,
                    detail: detail,
                });
                if (isToday || (time === lastDay.getTime() && !selectedDetail && year < todayDate.getUTCFullYear())) {
                    selectedDate = date;
                    selectedDetail = detail;
                }
            }
            while (cells.length % 7) cells.push(null);
            const weeks = [];
            for (let i = 0; i < cells.length; i += 7) weeks.push(cells.slice(i, i + 7));
            const monthLabels = weeks.map(function (week) {
                for (let i = 0; i < week.length; i += 1) {
                    if (week[i] && week[i].date.slice(8) === '01') return String(Number(week[i].date.slice(5, 7))) + '月';
                }
                return '';
            });
            if (!selectedDetail) {
                for (let w = weeks.length - 1; w >= 0 && !selectedDetail; w -= 1) {
                    for (let i = weeks[w].length - 1; i >= 0; i -= 1) {
                        const cell = weeks[w][i];
                        if (cell && !cell.isFuture) {
                            selectedDate = cell.date;
                            selectedDetail = cell.detail;
                            break;
                        }
                    }
                }
            }
            calendar = {
                year: year,
                weeks: weeks,
                monthLabels: monthLabels,
                total: total,
                activeDays: activeDays,
                selectedDate: selectedDate,
                selectedDetail: selectedDetail,
            };
        }

        let categoryTitle = '';
        let categoryRange = '';
        const categories = [];
        if (Array.isArray(raw.categories)) {
            const merged = {};
            raw.categories.forEach(function (item) {
                if (!item || typeof item !== 'object') return;
                const rawKey = asText(item.category);
                if (!rawKey) return;
                const key = normalizeCategoryKey(rawKey);
                const savedMs = Math.max(0, asInt(item.savedMs, 0));
                const skips = Math.max(0, asInt(item.skips, 0));
                if (!savedMs && !skips) return;
                if (!merged[key]) merged[key] = { savedMs: 0, skips: 0 };
                merged[key].savedMs += savedMs;
                merged[key].skips += skips;
            });
            const keys = Object.keys(merged);
            if (keys.length) {
                const maxSaved = Math.max.apply(null, keys.map(function (key) { return merged[key].savedMs; }));
                keys.forEach(function (key) {
                    const row = merged[key];
                    let widthPct = 0;
                    if (maxSaved > 0 && row.savedMs > 0) widthPct = Math.max(4, Math.round(row.savedMs / maxSaved * 100));
                    categories.push({
                        key: key,
                        label: categoryLabel(key),
                        savedMs: row.savedMs,
                        savedDisplay: fmtSavedMs(row.savedMs),
                        skips: row.skips,
                        skipsDisplay: fmtNumber(row.skips),
                        widthPct: widthPct,
                    });
                });
                categories.sort(function (a, b) {
                    return (b.savedMs - a.savedMs) || (b.skips - a.skips) || a.label.localeCompare(b.label);
                });
                categoryTitle = '近期分类贡献';
                const startDate = parseDateOnly(detailStart);
                const endDate = parseDateOnly(today);
                if (startDate && endDate && startDate.getTime() <= endDate.getTime()) {
                    categoryRange = detailStart === today ? detailStart : detailStart + ' 至 ' + today;
                    if (Math.round((endDate.getTime() - startDate.getTime()) / 86400000) + 1 === 7) categoryTitle = '近 7 日分类贡献';
                }
            }
        }

        const trendBars = [];
        let trendStart = '';
        let trendEnd = '';
        let trendTotalSaved = '';
        let trendTotalSkips = 0;
        let trendHasData = false;
        if (impact.ordered.length) {
            let maxSaved = 0;
            impact.ordered.forEach(function (entry) {
                if ((entry.status === 'complete' || entry.status === 'partial') && entry.savedMs !== null && entry.savedMs > maxSaved) {
                    maxSaved = entry.savedMs;
                }
            });
            let totalSaved = 0;
            impact.ordered.forEach(function (entry) {
                const available = entry.status === 'complete' || entry.status === 'partial';
                const savedMs = available ? entry.savedMs : null;
                const skips = available ? entry.skips : null;
                let heightPct = 5;
                let tooltip;
                if (savedMs !== null) {
                    totalSaved += savedMs;
                    if (savedMs > 0 && maxSaved > 0) heightPct = Math.max(8, Math.round(savedMs / maxSaved * 100));
                    trendHasData = true;
                    const parts = ['节省 ' + fmtSavedMs(savedMs)];
                    if (skips !== null) parts.push('被跳过 ' + fmtNumber(skips) + ' 次');
                    tooltip = entry.date + ': ' + parts.join(' · ') + (entry.status === 'partial' ? ' (今日截至当前)' : '');
                } else {
                    tooltip = entry.date + ': 暂无数据';
                }
                if (skips !== null) trendTotalSkips += skips;
                trendBars.push({
                    date: entry.date,
                    heightPct: heightPct,
                    hasData: savedMs !== null,
                    tooltip: tooltip,
                    isToday: entry.date === today,
                });
            });
            trendStart = trendBars[0].date;
            trendEnd = trendBars[trendBars.length - 1].date;
            trendTotalSaved = trendHasData ? fmtSavedMs(totalSaved) : '';
        }

        const hasSections = hasTop || Boolean(calendar) || categories.length > 0 || trendBars.length > 0;
        const hasAnyData = hasSections || extraStatTiles.length > 0 || Boolean(todaySubmissionsHint || todaySavedHint || todaySkipsHint);
        if (!hasAnyData) return null;
        const notes = [];
        if (detailStart && today) notes.push('近期排行与分类统计自 ' + detailStart + '.');
        if (asText(raw.submissionBasis) === 'existing_segments') notes.push('提交按现有片段统计.');
        if (generatedDisplay) notes.push('数据更新于 ' + generatedDisplay + ' (Asia/Shanghai).');
        return {
            todaySubmissionsHint: todaySubmissionsHint,
            todaySavedHint: todaySavedHint,
            todaySkipsHint: todaySkipsHint,
            extraStatTiles: extraStatTiles,
            hasSections: hasSections,
            top: top,
            historicalTop: historicalTop,
            hasTop: hasTop,
            calendar: calendar,
            categoryTitle: categoryTitle,
            categoryRange: categoryRange,
            categories: categories,
            trend: {
                bars: trendBars,
                start: trendStart,
                end: trendEnd,
                totalSaved: trendTotalSaved,
                totalSkips: trendTotalSkips,
                hasData: trendHasData,
            },
            footnote: '贡献数据来自 contributionStats.' + (notes.length ? ' ' + notes.join(' ') : ''),
        };
    }

    function topSegmentsContentHtml(view, range, sort) {
        const source = range === 'lifetime' ? view.historicalTop : view.top;
        const list = source && Array.isArray(source[sort]) ? source[sort] : [];
        if (!list.length) {
            return '<div class="empty-state">' + (range === 'lifetime' ? '还没有片段收获.' : '近 7 日暂无片段收获.') + '</div>';
        }
        const rows = list.map(function (segment, index) {
            const title = asText(segment.title);
            const videoCell = isLinkableVideoId(segment.videoID)
                ? '<a href="' + esc(buildHash('video/' + encodeURIComponent(segment.videoID))) + '">' + esc(segment.videoID) + '</a>'
                : '<span>' + esc(segment.videoID) + '</span>';
            const meta = (segment.part ? 'P' + segment.part + ' · ' : '') +
                fmtTimecode(segment.startTime) + '–' + fmtTimecode(segment.endTime) + ' · ' + categoryLabel(segment.category);
            return '<tr>' +
                '<td class="text-nowrap top-rank">#' + (index + 1) + '</td>' +
                '<td class="submission-video">' + videoCell +
                    (title ? '<div class="submission-title" title="' + esc(title) + '">' + esc(title) + '</div>' : '') +
                    '<div class="top-segment-meta">' + esc(meta) + '</div></td>' +
                '<td class="text-nowrap top-num">' + esc(fmtNumber(segment.skips)) + '</td>' +
                '<td class="text-nowrap top-num">' + esc(fmtSavedMs(segment.savedMs)) + '</td>' +
                '<td class="text-nowrap"><div class="submission-actions">' +
                    '<button type="button" class="clip" data-value="' + esc(segment.uuid) + '" title="复制片段 UUID" aria-label="复制片段 UUID">' + icon('copy') + '</button>' +
                    '<a href="' + esc(buildHash('uuid/' + encodeURIComponent(segment.uuid))) + '" class="cell-link" title="查看片段详情" aria-label="查看片段详情">' + icon('external') + '</a>' +
                '</div></td></tr>';
        }).join('');
        return '<div class="table-container"><div class="table-responsive" tabindex="0"><table class="table table-hover modern-table align-middle top-segments-table">' +
            '<thead><tr><th scope="col">排名</th><th scope="col">片段</th><th scope="col">被跳过</th><th scope="col">节省时长</th><th scope="col">操作</th></tr></thead>' +
            '<tbody>' + rows + '</tbody></table></div></div>';
    }

    function contributionTopHtml(view) {
        if (!view.hasTop) return '';
        return '<div class="row layout-row"><div class="col-12 min-w-0"><div class="page-section glass glow-border" id="topSegmentsSection">' +
            '<div class="section-head"><div><h2 class="section-title">贡献前 10 片段</h2><div class="section-sub" id="topSegmentsMeta">累计 · 按跳过次数排序</div></div>' +
            '<div class="top-segment-controls">' +
                '<span class="top-segment-control-label">范围</span>' +
                '<button type="button" class="btn btn-sm btn-primary" data-top-range="lifetime" aria-pressed="true">累计</button>' +
                '<button type="button" class="btn btn-sm btn-secondary" data-top-range="week" aria-pressed="false">近 7 日</button>' +
                '<span class="top-segment-control-label">排序</span>' +
                '<button type="button" class="btn btn-sm btn-primary" data-top-sort="bySkips" aria-pressed="true">跳过次数</button>' +
                '<button type="button" class="btn btn-sm btn-secondary" data-top-sort="bySavedMs" aria-pressed="false">节省时长</button>' +
            '</div></div>' +
            '<div id="topSegmentsArea">' + topSegmentsContentHtml(view, 'lifetime', 'bySkips') + '</div>' +
        '</div></div></div>';
    }

    function bindTopSegments(view) {
        const section = document.getElementById('topSegmentsSection');
        if (!section) return;
        const meta = document.getElementById('topSegmentsMeta');
        const area = document.getElementById('topSegmentsArea');
        const state = { range: 'lifetime', sort: 'bySkips' };
        function paint() {
            section.querySelectorAll('[data-top-range]').forEach(function (button) {
                const active = button.getAttribute('data-top-range') === state.range;
                button.classList.toggle('btn-primary', active);
                button.classList.toggle('btn-secondary', !active);
                button.setAttribute('aria-pressed', active ? 'true' : 'false');
            });
            section.querySelectorAll('[data-top-sort]').forEach(function (button) {
                const active = button.getAttribute('data-top-sort') === state.sort;
                button.classList.toggle('btn-primary', active);
                button.classList.toggle('btn-secondary', !active);
                button.setAttribute('aria-pressed', active ? 'true' : 'false');
            });
            if (meta) meta.textContent = (state.range === 'lifetime' ? '累计' : '近 7 日') + ' · 按' + (state.sort === 'bySkips' ? '跳过次数' : '节省时长') + '排序';
            if (area) area.innerHTML = topSegmentsContentHtml(view, state.range, state.sort);
        }
        section.querySelectorAll('[data-top-range]').forEach(function (button) {
            button.addEventListener('click', function () {
                state.range = button.getAttribute('data-top-range');
                paint();
            });
        });
        section.querySelectorAll('[data-top-sort]').forEach(function (button) {
            button.addEventListener('click', function () {
                state.sort = button.getAttribute('data-top-sort');
                paint();
            });
        });
    }

    function contributionCalendarHtml(calendar, fullHeight) {
        if (!calendar || !calendar.weeks.length) return '';
        const monthSpans = calendar.monthLabels.map(function (label) { return '<span>' + esc(label) + '</span>'; }).join('');
        const weekdays = '<span>一</span><span>二</span><span>三</span><span>四</span><span>五</span><span>六</span><span>日</span>';
        const cells = calendar.weeks.map(function (week) {
            return week.map(function (day) {
                if (!day) return '<span class="calendar-day calendar-day--blank" aria-hidden="true"></span>';
                let cls = 'calendar-day level-' + day.level;
                if (day.isToday) cls += ' is-today';
                if (day.isFuture) cls += ' is-future';
                if (day.date === calendar.selectedDate) cls += ' is-selected';
                return '<button type="button" class="' + cls + '"' + (day.isFuture ? ' disabled' : '') +
                    ' data-calendar-day data-date="' + esc(day.date) + '" data-detail="' + esc(day.detail) + '"' +
                    ' title="' + esc(day.tooltip) + '" aria-label="' + esc(day.tooltip) + '" aria-pressed="' + (day.date === calendar.selectedDate ? 'true' : 'false') + '"></button>';
            }).join('');
        }).join('');
        return '<div class="page-section glass glow-border' + (fullHeight ? ' h-100' : '') + '" id="contributionCalendarSection">' +
            '<div class="section-head"><div><h2 class="section-title">提交日历</h2><div class="section-sub">' + esc(calendar.year) + ' 年 · 共 ' + esc(calendar.total) + ' 个片段 · 活跃 ' + esc(calendar.activeDays) + ' 天</div></div></div>' +
            '<div class="calendar-scroll"><div class="calendar-inner" style="--calendar-weeks: ' + calendar.weeks.length + ';"><div class="calendar-months" aria-hidden="true">' + monthSpans + '</div>' +
            '<div class="calendar-body"><div class="calendar-weekdays" aria-hidden="true">' + weekdays + '</div>' +
            '<div class="calendar-grid" role="group" aria-label="' + esc(calendar.year) + ' 年提交日历">' + cells + '</div></div></div></div>' +
            '<div class="calendar-footer"><div class="calendar-detail" id="calendarDetail" aria-live="polite" title="' + esc(calendar.selectedDetail) + '">' + esc(calendar.selectedDetail) + '</div>' +
            '<div class="calendar-legend" aria-hidden="true"><span>少</span><i class="calendar-swatch level-0"></i><i class="calendar-swatch level-1"></i><i class="calendar-swatch level-2"></i><i class="calendar-swatch level-3"></i><i class="calendar-swatch level-4"></i><span>多</span></div></div>' +
        '</div>';
    }

    function bindCalendarEvents() {
        const detail = document.getElementById('calendarDetail');
        if (!detail) return;
        const days = Array.prototype.slice.call(document.querySelectorAll('.calendar-day[data-calendar-day]'));
        function select(day) {
            if (day.classList.contains('is-selected')) return;
            days.forEach(function (item) {
                item.classList.remove('is-selected');
                item.setAttribute('aria-pressed', 'false');
            });
            day.classList.add('is-selected');
            day.setAttribute('aria-pressed', 'true');
            const nextDetail = day.getAttribute('data-detail') || '';
            detail.textContent = nextDetail;
            detail.title = nextDetail;
        }
        days.forEach(function (day) {
            day.addEventListener('click', function () { select(day); });
            day.addEventListener('focus', function () { select(day); });
        });
    }

    function contributionCategoriesHtml(view, hasRightColumn) {
        if (!view.categories.length) return '';
        const rows = view.categories.map(function (row) {
            return '<div class="contribution-category-row"><div class="contribution-category-head"><span>' + esc(row.label) + '</span>' +
                '<span class="contribution-category-values">' + esc(row.savedDisplay) + ' · 被跳过 ' + esc(row.skipsDisplay) + ' 次</span></div>' +
                '<div class="contribution-category-bar" aria-hidden="true"><i style="width: ' + row.widthPct + '%"></i></div></div>';
        }).join('');
        return '<div class="col-12 ' + (hasRightColumn ? 'col-lg-5' : '') + ' min-w-0"><div class="page-section glass glow-border h-100">' +
            '<div class="section-head"><div><h2 class="section-title">' + esc(view.categoryTitle) + '</h2>' +
            (view.categoryRange ? '<div class="section-sub">' + esc(view.categoryRange) + ' · 按节省时长</div>' : '') +
            '</div></div><div class="contribution-category-list">' + rows + '</div></div></div>';
    }

    function contributionTrendHtml(view, fullHeight) {
        const trend = view.trend;
        if (!trend.bars.length) return '';
        const bars = trend.bars.map(function (bar) {
            return '<i class="trend-bar' + (!bar.hasData ? ' is-empty' : '') + (bar.isToday ? ' is-today' : '') +
                '" style="height: ' + bar.heightPct + '%" title="' + esc(bar.tooltip) + '"></i>';
        }).join('');
        const body = trend.hasData
            ? '<div class="trend-chart"><div class="trend-bars" role="img" aria-label="近 90 天每日节省时长趋势, 合计节省 ' + esc(trend.totalSaved) + ', 被跳过 ' + esc(fmtNumber(trend.totalSkips)) + ' 次">' + bars + '</div>' +
                '<div class="trend-axis"><span>' + esc(trend.start) + '</span><span>' + esc(trend.end) + '</span></div></div>'
            : '<div class="empty-state">近 90 天暂无收获数据.</div>';
        return '<div class="page-section glass glow-border' + (fullHeight ? ' h-100' : '') + '">' +
            '<div class="section-head"><div><h2 class="section-title">近 90 天收获趋势</h2>' +
            (trend.hasData ? '<div class="section-sub">' + esc(trend.start) + ' 至 ' + esc(trend.end) + ' · 合计节省 ' + esc(trend.totalSaved) + ' · 被跳过 ' + esc(fmtNumber(trend.totalSkips)) + ' 次</div>' : '') +
            '</div></div>' + body + '</div>';
    }

    function contributionSectionsHtml(view) {
        if (!view) return '';
        const parts = [];
        if (view.hasSections) {
            const top = contributionTopHtml(view);
            if (top) parts.push(top);
            const hasTrend = Boolean(view.trend && view.trend.bars.length);
            const hasCalendar = Boolean(view.calendar && view.calendar.weeks.length);
            const hasRight = hasTrend || hasCalendar;
            const categories = contributionCategoriesHtml(view, hasRight);
            const trend = hasTrend ? contributionTrendHtml(view, !hasCalendar) : '';
            const calendar = hasCalendar ? contributionCalendarHtml(view.calendar, !hasTrend) : '';
            const rightCol = hasRight
                ? '<div class="col-12 ' + (categories ? 'col-lg-7' : '') + ' min-w-0"><div class="contribution-right-stack">' + trend + calendar + '</div></div>'
                : '';
            if (categories || rightCol) parts.push('<div class="row layout-row">' + categories + rightCol + '</div>');
        }
        return parts.join('');
    }

    function bindContributionEvents(view) {
        if (!view) return;
        bindTopSegments(view);
        bindCalendarEvents();
    }

    function userStatsHtml(info, contribution) {
        const subHint = contribution && contribution.todaySubmissionsHint ? '<div class="user-stat-hint">' + esc(contribution.todaySubmissionsHint) + '</div>' : '';
        const skipsHint = contribution && contribution.todaySkipsHint ? '<div class="user-stat-hint">' + esc(contribution.todaySkipsHint) + '</div>' : '';
        const savedHint = contribution && contribution.todaySavedHint ? '<div class="user-stat-hint">' + esc(contribution.todaySavedHint) + '</div>' : '';
        const extraTiles = contribution && Array.isArray(contribution.extraStatTiles)
            ? contribution.extraStatTiles.map(function (tile) {
                return '<div class="user-stat-tile"><div class="user-stat-label">' + esc(tile.label) + '</div>' +
                    '<div class="user-stat-value">' + esc(tile.value) + '</div>' +
                    (tile.hint ? '<div class="user-stat-hint">' + esc(tile.hint) + '</div>' : '') + '</div>';
            }).join('')
            : '';
        return '<div class="row layout-row"><div class="col-12 min-w-0"><div class="page-section glass glow-border">' +
            '<div class="section-head"><h2 class="section-title">用户统计</h2></div>' +
            '<div class="user-stats user-stats--zh">' +
                '<div class="user-stat-tile"><div class="user-stat-label">总提交</div><div class="user-stat-value">' + esc(asInt(info.segmentCount, 0)) + '</div>' + subHint + '</div>' +
                '<div class="user-stat-tile"><div class="user-stat-label">被隐藏</div><div class="user-stat-value">' + esc(asInt(info.ignoredSegmentCount, 0)) + '</div></div>' +
                '<div class="user-stat-tile"><div class="user-stat-label">总跳过数</div><div class="user-stat-value">' + esc(asInt(info.viewCount, 0)) + '</div>' + skipsHint + '</div>' +
                '<div class="user-stat-tile"><div class="user-stat-label">被隐藏跳过数</div><div class="user-stat-value">' + esc(asInt(info.ignoredViewCount, 0)) + '</div></div>' +
                '<div class="user-stat-tile"><div class="user-stat-label">节省时间</div><div class="user-stat-value">' + esc(fmtFixed(info.minutesSaved, 1)) + ' 分钟</div>' + savedHint + '</div>' +
                '<div class="user-stat-tile"><div class="user-stat-label">声誉</div><div class="user-stat-value">' + esc(fmtFixed(info.reputation, 1)) + '</div></div>' +
                '<div class="user-stat-tile"><div class="user-stat-label">生效警告</div><div class="user-stat-value">' + esc(asInt(info.warnings, 0)) + '</div></div>' +
                '<div class="user-stat-tile"><div class="user-stat-label">VIP</div><div class="user-stat-value">' + (asInt(info.vip, 0) !== 0 ? '👑 是' : '否') + '</div></div>' +
                extraTiles +
            '</div>' +
        '</div></div></div>';
    }

    function breakdownHtml(categoryRows, actionRows) {
        if (!categoryRows.length && !actionRows.length) return '';
        const catCol = actionRows.length ? 'col-lg-6' : '';
        const actCol = categoryRows.length ? 'col-lg-6' : '';
        return '<div class="row layout-row">' +
            (categoryRows.length
                ? '<div class="col-12 ' + catCol + ' min-w-0"><div class="page-section glass glow-border h-100"><div class="section-head"><h2 class="section-title">分类统计</h2></div><div class="breakdown-list">' +
                    categoryRows.map(function (row) { return '<div class="breakdown-row"><span>' + esc(row.label) + '</span><span class="breakdown-count">' + esc(row.count) + '</span></div>'; }).join('') +
                  '</div></div></div>'
                : '') +
            (actionRows.length
                ? '<div class="col-12 ' + actCol + ' min-w-0"><div class="page-section glass glow-border h-100"><div class="section-head"><h2 class="section-title">操作类型统计</h2></div><div class="breakdown-list">' +
                    actionRows.map(function (row) { return '<div class="breakdown-row"><span>' + esc(row.label) + '</span><span class="breakdown-count">' + esc(row.count) + '</span></div>'; }).join('') +
                  '</div></div></div>'
                : '') +
        '</div>';
    }

    function warningsSectionHtml(info) {
        const warnings = asInt(info.warnings, 0);
        const reasons = parseWarningReasons(info.warningReason);
        if (warnings <= 0 || !reasons.length) return '';
        return '<div class="row layout-row"><div class="col-12 min-w-0"><div class="page-section glass glow-border">' +
            '<div class="section-head"><h2 class="section-title">生效中的警告</h2></div>' +
            '<div class="detail-stack">' +
                reasons.map(function (reason) { return '<textarea class="form-control warning-textarea" readonly aria-label="警告原因">' + esc(reason) + '</textarea>'; }).join('') +
            '</div>' +
        '</div></div></div>';
    }

    function recentSubmissionsHtml(contrib) {
        const rawItems = contrib && Array.isArray(contrib.recentSubmissions) ? contrib.recentSubmissions : [];
        const items = rawItems.slice(0, 10).filter(function (raw) {
            return raw && typeof raw === 'object' && asText(raw.videoID) && asText(raw.uuid || raw.UUID) && !asText(raw.videoID).includes('/');
        });
        if (!items.length) return '';
        const rows = items.map(function (raw) {
            const uuid = asText(raw.uuid || raw.UUID);
            const videoId = asText(raw.videoID);
            const title = asText(raw.title);
            const start = asFloat(raw.startTime);
            const end = asFloat(raw.endTime);
            const action = asText(raw.actionType);
            const category = asText(raw.category);
            const status = asText(raw.status).toLowerCase();
            const statusText = SUBMISSION_STATUS[status] || '—';
            const videoCell = isLinkableVideoId(videoId)
                ? '<a href="' + esc(buildHash('video/' + encodeURIComponent(videoId))) + '">' + esc(videoId) + '</a>'
                : '<span>' + esc(videoId) + '</span>';
            return '<tr>' +
                '<td class="text-nowrap">' + esc(fmtSubmitted(raw.timeSubmitted)) + '</td>' +
                '<td class="submission-video">' + videoCell + (title ? '<div class="submission-title" title="' + esc(title) + '">' + esc(title) + '</div>' : '') + '</td>' +
                '<td class="text-nowrap"><span class="submission-category">' + esc(categoryLabel(category)) + '</span> <span class="submission-action" title="' + esc(action) + '">' + esc(actionIcon(action)) + ' ' + esc(actionLabel(action)) + '</span></td>' +
                '<td class="text-nowrap">' + (action === 'full' ? '—' : esc(fmtTimecode(start)) + '–' + esc(fmtTimecode(end))) + '</td>' +
                '<td class="text-nowrap text-end">' + esc(asInt(raw.skips, 0)) + '</td>' +
                '<td class="text-nowrap">' + esc(statusText) + (raw.positive === true ? ' <span class="submission-positive">获得好评</span>' : '') + '</td>' +
                '<td class="text-nowrap"><div class="submission-actions">' +
                    '<button type="button" class="clip" data-value="' + esc(uuid) + '" title="复制片段 UUID" aria-label="复制片段 UUID">' + icon('copy') + '</button>' +
                    '<a href="' + esc(buildHash('uuid/' + encodeURIComponent(uuid))) + '" class="cell-link" title="查看片段详情" aria-label="查看片段详情">' + icon('external') + '</a>' +
                '</div></td>' +
            '</tr>';
        }).join('');
        return '<div class="row layout-row"><div class="col-12 min-w-0"><div class="page-section glass glow-border">' +
            '<div class="section-head"><h2 class="section-title">最近提交的片段</h2><span class="section-sub">共 ' + items.length + ' 条</span></div>' +
            '<div class="table-container"><table class="table table-hover modern-table align-middle">' +
                '<thead><tr><th scope="col">提交时间</th><th scope="col">视频</th><th scope="col">分类 / 操作</th><th scope="col">片段时间</th><th scope="col" class="text-end">跳过次数</th><th scope="col">状态</th><th scope="col">操作</th></tr></thead>' +
                '<tbody>' + rows + '</tbody>' +
            '</table></div>' +
            '<div class="small text-muted mt-2">最多显示 API 返回的最近 10 条提交记录, 非完整历史.</div>' +
        '</div></div></div>';
    }

    function lastSegmentHtml(segment) {
        if (!segment) return '';
        const uuid = asText(segment.UUID);
        const videoId = asText(segment.videoID);
        const start = asFloat(segment.startTime);
        const end = asFloat(segment.endTime);
        const action = asText(segment.actionType);
        const category = asText(segment.category);
        return '<div class="row layout-row"><div class="col-12 min-w-0"><div class="page-section glass glow-border">' +
            '<div class="section-head"><h2 class="section-title">最近提交的片段</h2></div>' +
            '<div class="user-stats user-stats--zh">' +
                '<div class="user-stat-tile"><div class="user-stat-label">片段 UUID</div><div class="user-stat-value"><a href="' + esc(buildHash('uuid/' + encodeURIComponent(uuid))) + '">' + esc(uuid) + '</a></div></div>' +
                '<div class="user-stat-tile"><div class="user-stat-label">视频</div><div class="user-stat-value">' + (isLinkableVideoId(videoId) ? '<a href="' + esc(buildHash('video/' + encodeURIComponent(videoId))) + '">' + esc(videoId) + '</a>' : '<span>' + esc(videoId) + '</span>') + '</div></div>' +
                '<div class="user-stat-tile"><div class="user-stat-label">类型</div><div class="user-stat-value">' + esc(actionIcon(action)) + ' ' + esc(categoryLabel(category)) + '</div></div>' +
                '<div class="user-stat-tile"><div class="user-stat-label">片段时间</div><div class="user-stat-value">' + esc(fmtTimecode(start)) + '–' + esc(fmtTimecode(end)) + ' (' + esc(fmtTimecode(end - start)) + ')</div></div>' +
                '<div class="user-stat-tile"><div class="user-stat-label">提交时间</div><div class="user-stat-value">' + esc(fmtSubmitted(segment.timeSubmitted)) + '</div></div>' +
                '<div class="user-stat-tile"><div class="user-stat-label">票数 / 观看</div><div class="user-stat-value">' + esc(asInt(segment.votes, 0)) + ' / ' + esc(asInt(segment.views, 0)) + '</div></div>' +
            '</div>' +
        '</div></div></div>';
    }

    async function renderUserRoute(route, token) {
        const userId = route.arg;
        if (!userId) {
            showNotFoundPage({
                label: '未找到',
                title: '未找到该用户',
                message: '请输入有效用户公开 ID.',
            });
            return;
        }
        document.title = userId + ' | BFD Browser';
        setApp(loadingHtml('正在加载用户信息...'));
        let info;
        try {
            info = await apiGet('userInfo', { publicUserID: userId });
        } catch (error) {
            if (token !== currentToken) return;
            showApiErrorPage(error, {
                label: '未找到',
                title: '未找到该用户',
                message: '没有找到用户 ID 为「' + userId + '」的用户, 请检查输入是否正确.',
            });
            return;
        }
        if (token !== currentToken) return;
        if (!info || typeof info !== 'object' || !asText(info.userID)) {
            if (token !== currentToken) return;
            showApiErrorPage(new ApiError('无法从 SponsorBlock API 获取数据: 无法连接 SponsorBlock API.', { pageStatus: 503 }));
            return;
        }
        const infoId = asText(info.userID);
        const rawName = asText(info.userName);
        const hasCustomName = Boolean(rawName) && rawName !== infoId;
        const isVip = asInt(info.vip, 0) !== 0;

        const results = await Promise.allSettled([
            apiGet('userStats', { publicUserID: userId, fetchCategoryStats: true, fetchActionTypeStats: true }),
            apiGet('contributionStats', { publicUserID: userId }),
        ]);
        if (token !== currentToken) return;
        const stats = results[0].status === 'fulfilled' && results[0].value && typeof results[0].value === 'object' ? results[0].value : null;
        const contrib = results[1].status === 'fulfilled' && results[1].value && typeof results[1].value === 'object' ? results[1].value : null;
        const categoryRows = breakdownRows(stats && stats.categoryCount, CATEGORY_KEYS, categoryLabel, normalizeCategoryKey);
        const actionRows = breakdownRows(stats && stats.actionTypeCount, ACTION_KEYS, actionLabel);
        const contribution = parseContributionView(contrib);
        const contributionHtml = contributionSectionsHtml(contribution);

        let recentHtml = recentSubmissionsHtml(contrib);
        if (!recentHtml) {
            const lastId = asText(info.lastSegmentID || info.lastSegmentId);
            if (lastId) {
                try {
                    const data = await apiGet('segmentInfo', { UUID: lastId });
                    if (token !== currentToken) return;
                    let segment = null;
                    if (Array.isArray(data)) {
                        if (data.length && data[0] && typeof data[0] === 'object') segment = data[0];
                    } else if (data && typeof data === 'object') segment = data;
                    if (segment && asText(segment.UUID)) recentHtml = lastSegmentHtml(segment);
                } catch (error) {
                    /* tolerate a missing last segment */
                }
            }
        }
        if (token !== currentToken) return;

        const heroSection = hasCustomName
            ? '<div class="page-section glass glow-border hero-section">' +
                '<div class="hero-label">用户名</div>' +
                '<h1 class="hero-title">' + esc(rawName) + (isVip ? '<span class="ms-1" title="VIP">👑</span>' : '') + '</h1>' +
                '<div class="hero-meta"><div class="hero-meta-item"><span class="hero-icon">' + icon('user') + '</span><span>用户 ID</span><span>' + esc(infoId) + '</span></div></div>' +
              '</div>'
            : '<div class="page-section glass glow-border hero-section">' +
                '<div class="hero-label">用户 ID</div>' +
                '<h1 class="hero-title">' + esc(infoId) + (isVip ? '<span class="ms-1" title="VIP">👑</span>' : '') + '</h1>' +
              '</div>';

        setApp(
            heroSection +
            userStatsHtml(info, contribution) +
            breakdownHtml(categoryRows, actionRows) +
            warningsSectionHtml(info) +
            contributionHtml +
            recentHtml
        );
        bindContributionEvents(contribution);
    }

    /* ------------------------------------------------------------------ */
    /* Username page                                                       */
    /* ------------------------------------------------------------------ */

    async function renderUsernameRoute(route, token) {
        const username = route.arg;
        const userNotFound = {
            label: '未找到',
            title: '未找到该用户',
            message: '没有找到名为「' + username + '」的用户, 请检查输入是否正确.',
        };
        if (!username) {
            showNotFoundPage({
                label: '未找到',
                title: '未找到该用户',
                message: '请输入有效用户名.',
            });
            return;
        }
        document.title = username + ' | BFD Browser';
        setApp(loadingHtml('正在查找用户...'));
        let rawMatches;
        try {
            rawMatches = await apiGet('userID', { username: username, exact: true });
        } catch (error) {
            if (token !== currentToken) return;
            if (error instanceof ApiError && error.pageStatus === 404) showNotFoundPage(userNotFound);
            else showApiErrorPage(error, userNotFound);
            return;
        }
        if (token !== currentToken) return;
        if (!Array.isArray(rawMatches) || !rawMatches.length) {
            showNotFoundPage(userNotFound);
            return;
        }
        const ordered = [];
        const seen = new Set();
        rawMatches.forEach(function (raw) {
            if (!raw || typeof raw !== 'object') return;
            const id = asText(raw.userID);
            if (!id || seen.has(id)) return;
            seen.add(id);
            ordered.push({ id: id, fallbackName: asText(raw.userName) || id });
        });
        if (!ordered.length) {
            showNotFoundPage();
            return;
        }
        const resolved = await Promise.all(ordered.map(function (item) { return fetchUserInfo(item.id); }));
        if (token !== currentToken) return;
        const matches = ordered.map(function (item, index) {
            const info = resolved[index] && typeof resolved[index] === 'object' ? resolved[index] : null;
            const id = info ? (asText(info.userID) || item.id) : item.id;
            const rawName = info ? asText(info.userName) : item.fallbackName;
            const customName = rawName && rawName !== id ? rawName : '';
            return {
                id: id,
                customName: customName,
                vip: info ? asInt(info.vip, 0) !== 0 : false,
                segmentCount: info ? asInt(info.segmentCount, 0) : 0,
                viewCount: info ? asInt(info.viewCount, 0) : 0,
                minutesSaved: info ? asFloat(info.minutesSaved) : 0,
            };
        });
        const cards = matches.map(function (user) {
            return '<a class="entity-link-card match-card" href="' + esc(buildHash('userid/' + encodeURIComponent(user.id))) + '">' +
                '<span class="match-head"><span>' + esc(user.id) + '</span>' +
                    (user.vip ? '<span title="该用户为 VIP">👑</span>' : '') +
                    (user.customName ? '<span class="match-name">' + esc(user.customName) + '</span>' : '') +
                '</span>' +
                '<span class="match-meta">总提交 ' + esc(user.segmentCount) + ' · 总跳过数 ' + esc(user.viewCount) + ' · 节省时间 ' + esc(fmtFixed(user.minutesSaved, 1)) + ' 分钟</span>' +
            '</a>';
        }).join('');
        setApp(
            '<div class="page-section glass glow-border hero-section">' +
                '<div class="hero-label">用户名</div>' +
                '<h1 class="hero-title">' + esc(username) + '</h1>' +
                '<div class="hero-meta"><div class="hero-meta-item"><span class="hero-icon">' + icon('users') + '</span><span>匹配用户数</span><span>' + matches.length + '</span></div></div>' +
            '</div>' +
            '<div class="row layout-row"><div class="col-12 min-w-0"><div class="page-section glass glow-border">' +
                '<div class="section-head"><h2 class="section-title">匹配的用户</h2></div>' +
                '<div class="entity-links-grid">' + cards + '</div>' +
            '</div></div></div>'
        );
    }

    /* ------------------------------------------------------------------ */
    /* UUID page                                                           */
    /* ------------------------------------------------------------------ */

    function useridDetailsHtml(info) {
        const id = asText(info.userID);
        const rawName = asText(info.userName);
        const customName = rawName && rawName !== id ? rawName : '';
        const vip = asInt(info.vip, 0) !== 0;
        return '<div class="user-stats user-stats--zh">' +
            '<div class="user-stat-tile"><div class="user-stat-label">用户名</div><div class="user-stat-value">' +
                (customName ? '<a href="' + esc(buildHash('username/' + encodeURIComponent(customName))) + '">' + esc(customName) + '</a>' : '—') +
                (vip ? '<span title="该用户为 VIP" class="ms-1">👑</span>' : '') +
            '</div></div>' +
            '<div class="user-stat-tile"><div class="user-stat-label">总提交</div><div class="user-stat-value">' + esc(asInt(info.segmentCount, 0)) + '</div></div>' +
            '<div class="user-stat-tile"><div class="user-stat-label">总跳过数</div><div class="user-stat-value">' + esc(asInt(info.viewCount, 0)) + '</div></div>' +
            '<div class="user-stat-tile"><div class="user-stat-label">节省时间</div><div class="user-stat-value">' + esc(fmtFixed(info.minutesSaved, 1)) + ' 分钟</div></div>' +
            '<div class="user-stat-tile"><div class="user-stat-label">用户 ID</div><div class="user-stat-value"><a href="' + esc(buildHash('userid/' + encodeURIComponent(id))) + '">' + esc(id) + '</a></div></div>' +
        '</div>';
    }

    function submitterFallbackHtml(userId) {
        return '<div class="user-stats user-stats--zh">' +
            '<div class="user-stat-tile"><div class="user-stat-label">用户名</div><div class="user-stat-value">—</div></div>' +
            '<div class="user-stat-tile"><div class="user-stat-label">用户 ID</div><div class="user-stat-value"><a href="' + esc(buildHash('userid/' + encodeURIComponent(userId))) + '">' + esc(userId) + '</a></div></div>' +
            '<div class="user-stat-tile"><div class="user-stat-label">VIP</div><div class="user-stat-value">否</div></div>' +
        '</div>' +
        '<p class="search-note">未获取到该用户的详细资料, 可点击用户 ID 查看.</p>';
    }

    function uuidSegmentInfoHtml(segment, submitter, activeUuids) {
        const start = asFloat(segment.startTime);
        const end = asFloat(segment.endTime);
        const category = asText(segment.category);
        const action = asText(segment.actionType);
        const hiddenInfo = segmentHiddenInfo(segment, activeUuids);
        const shadow = asInt(segment.shadowHidden, 0);
        const locked = asInt(segment.locked, 0);
        const vip = Boolean(submitter && asInt(submitter.vip, 0) !== 0);
        const videoDuration = asFloat(segment.videoDuration);
        return '<div class="section-head"><h2 class="section-title">片段信息</h2></div>' +
            '<div class="user-stats user-stats--zh uuid-segment-stats">' +
                '<div class="user-stat-tile"><div class="user-stat-label">提交时间</div><div class="user-stat-value">' + esc(fmtSubmitted(segment.timeSubmitted)) + '</div></div>' +
                '<div class="user-stat-tile"><div class="user-stat-label">视频时长</div><div class="user-stat-value">' + (videoDuration > 0 ? esc(fmtDuration(videoDuration)) : '—') + '</div></div>' +
                '<div class="user-stat-tile user-stat-tile--span-2"><div class="user-stat-label">片段时间</div><div class="user-stat-value">' +
                    esc(fmtTimecode(start)) + '–' + esc(fmtTimecode(end)) + ' (' + esc(fmtTimecode(end - start)) + ') ' + esc(actionIcon(action)) + ' ' + esc(categoryLabel(category)) +
                '</div></div>' +
                '<div class="user-stat-tile user-stat-tile--span-2"><div class="uuid-segment-numeric-row">' +
                    '<div><div class="user-stat-label">票数</div><div class="user-stat-value">' + esc(asInt(segment.votes, 0)) +
                        (locked ? '<span title="该片段被 VIP 固定">🔒</span>' : '') + (vip ? '<span title="该用户为 VIP">👑</span>' : '') + '</div></div>' +
                    '<div><div class="user-stat-label">观看</div><div class="user-stat-value">' + esc(asInt(segment.views, 0)) + '</div></div>' +
                    '<div><div class="user-stat-label">隐藏</div><div class="user-stat-value"><span' + (hiddenInfo.title ? ' title="' + esc(hiddenInfo.title) + '"' : '') + '>' + hiddenInfo.text + '</span></div></div>' +
                    '<div><div class="user-stat-label">伪隐藏</div><div class="user-stat-value"><span' + (shadow ? ' title="该片段已被伪隐藏"' : '') + '>' + (shadow ? '❌' : '—') + '</span></div></div>' +
                '</div></div>' +
                '<div class="user-stat-tile user-stat-tile--span-2"><div class="user-stat-label">User Agent</div><div class="user-stat-value">' + (esc(asText(segment.userAgent)) || '—') + '</div></div>' +
            '</div>';
    }

    async function renderUuidRoute(route, token) {
        const uuid = route.arg;
        const segmentNotFound = {
            label: '未找到',
            title: '未找到该片段',
            message: '没有找到 UUID 为「' + uuid + '」的片段, 请检查输入是否正确.',
        };
        if (!uuid) {
            showNotFoundPage({
                label: '未找到',
                title: '未找到该片段',
                message: '请输入有效片段 UUID.',
            });
            return;
        }
        document.title = uuid + ' | BFD Browser';
        const filters = parseFiltersFromRoute(route.query);
        const state = { videoId: '', filters: filters, page: parsePageFromRoute(route.query), loadSeq: 0, activeUuids: null };
        const basePath = 'uuid/' + encodeURIComponent(uuid);
        setApp(loadingHtml('正在加载片段详情...'));

        let data;
        try {
            data = await apiGet('segmentInfo', { UUID: uuid });
        } catch (error) {
            if (token !== currentToken) return;
            showApiErrorPage(error, segmentNotFound);
            return;
        }
        if (token !== currentToken) return;
        let segment = null;
        if (Array.isArray(data)) {
            if (data.length && data[0] && typeof data[0] === 'object') segment = data[0];
        } else if (data && typeof data === 'object') {
            segment = data;
        }
        if (!segment || !asText(segment.UUID)) {
            showNotFoundPage(segmentNotFound);
            return;
        }
        const segmentUuid = asText(segment.UUID);
        const videoId = asText(segment.videoID);
        const userId = asText(segment.userID);
        const linkable = isLinkableVideoId(videoId);
        state.videoId = videoId;

        let submitter = null;
        let pageData = { segments: [], totalCount: 0, filterError: '' };
        let lockGroups = { skip: null, mute: null, full: null };
        let totalSubmissions = 0;
        let totalPages = 1;
        try {
            const submitterPromise = userId ? fetchUserInfo(userId) : Promise.resolve(null);
            const lockPromise = linkable ? fetchLockGroups(videoId) : Promise.resolve(lockGroups);
            const activePromise = linkable ? fetchActiveSegmentUuids(videoId) : Promise.resolve(null);
            let pagePromise = Promise.resolve(pageData);
            let totalPromise = Promise.resolve(0);
            if (linkable) {
                pagePromise = fetchSegmentPage(videoId, filters, state.page);
                totalPromise = filtersActive(filters) ? fetchTotalCount(videoId) : null;
            }
            const results = await Promise.all([submitterPromise, lockPromise, activePromise, pagePromise, totalPromise]);
            submitter = results[0] && typeof results[0] === 'object' ? results[0] : null;
            lockGroups = results[1] || lockGroups;
            state.activeUuids = results[2];
            pageData = results[3] || pageData;
            totalSubmissions = filtersActive(filters) ? (results[4] || 0) : pageData.totalCount;
        } catch (error) {
            if (token !== currentToken) return;
            showApiErrorPage(error);
            return;
        }
        if (token !== currentToken) return;
        totalPages = Math.max(1, Math.ceil(pageData.totalCount / PAGE_SIZE));
        if (pageData.totalCount > 0 && state.page > totalPages) {
            state.page = totalPages;
            history.replaceState(null, '', buildFilterHash(basePath, state.filters, state.page));
            if (linkable) {
                try {
                    pageData = await fetchSegmentPage(videoId, state.filters, state.page);
                } catch (error) {
                    if (token !== currentToken) return;
                    showApiErrorPage(error);
                    return;
                }
                if (token !== currentToken) return;
                totalPages = Math.max(1, Math.ceil(pageData.totalCount / PAGE_SIZE));
            }
        }
        if (pageData.totalCount === 0) state.page = 1;

        const summaries = await resolveUserSummaries((pageData.segments || []).map(function (raw) { return raw.userID; }));
        if (token !== currentToken) return;

        const submitterVip = Boolean(submitter && asInt(submitter.vip, 0) !== 0);
        const submitterRawName = submitter ? asText(submitter.userName) : '';
        const submitterDisplayName = submitterRawName && submitterRawName !== userId ? submitterRawName : userId;
        const player = isBvid(videoId)
            ? playerHtml(videoId)
            : '<div class="empty-state">该片段所属视频无法嵌入播放.</div>';
        const videoDetails = linkable
            ? videoInfoHtml(totalSubmissions, pageData.totalCount, lockGroups, summarizeSegmentStates(pageData.allSegments || pageData.segments, state.activeUuids), false) +
              '<div class="video-section-links"><a href="https://www.bilibili.com/video/' + encodeURIComponent(videoId) +
              (asFloat(segment.startTime) > 0 ? '?t=' + Math.floor(asFloat(segment.startTime)) + 's' : '') +
              '#requiredSegment=' + encodeURIComponent(segmentUuid) +
              '" target="_blank" rel="noopener noreferrer">B站视频页 (从片段开始播放)' + icon('external') + '</a></div>'
            : '';
        const submitterCard = submitter
            ? '<div class="section-head"><h2 class="section-title">提交者</h2></div>' + useridDetailsHtml(submitter)
            : '<div class="section-head"><h2 class="section-title">提交者</h2></div>' + submitterFallbackHtml(userId);
        setApp(
            '<div class="page-section glass glow-border hero-section uuid-hero">' +
                '<div class="hero-label">片段</div>' +
                '<h1 class="hero-title">' + esc(segmentUuid) + '</h1>' +
                '<div class="hero-meta">' +
                    '<div class="hero-meta-item"><span class="hero-icon">' + icon('video') + '</span><span>视频</span>' +
                        (linkable ? '<a href="' + esc(buildHash('video/' + encodeURIComponent(videoId))) + '">' + esc(videoId) + '</a>' : '<span>' + esc(videoId) + '</span>') +
                    '</div>' +
                    '<div class="hero-divider"></div>' +
                    '<div class="hero-meta-item"><span class="hero-icon">' + icon('user') + '</span><span>用户</span>' +
                        '<a href="' + esc(buildHash('userid/' + encodeURIComponent(userId))) + '">' + esc(submitterDisplayName) + '</a>' +
                        (submitterVip ? '<span title="该用户为 VIP">👑</span>' : '') +
                    '</div>' +
                '</div>' +
            '</div>' +
            '<div class="row layout-row">' +
                '<div class="col-12 col-md-6 col-lg-5"><div class="page-section glass glow-border h-100 video-player-card">' + player + '</div></div>' +
                '<div class="col-12 col-md-6 col-lg-7 min-w-0"><div class="page-section glass glow-border h-100">' + uuidSegmentInfoHtml(segment, submitter, state.activeUuids) + '</div></div>' +
            '</div>' +
            '<div class="row layout-row">' +
                '<div class="col-12 col-lg-6"><div class="page-section glass glow-border h-100">' + videoDetails + '</div></div>' +
                '<div class="col-12 col-lg-6"><div class="page-section glass glow-border h-100">' + submitterCard + '</div></div>' +
            '</div>'
        );
    }

    /* ------------------------------------------------------------------ */
    /* Copy helper and global events                                       */
    /* ------------------------------------------------------------------ */

    async function copyText(value) {
        const text = asText(value);
        if (!text) return false;
        try {
            if (navigator.clipboard && window.isSecureContext) {
                await navigator.clipboard.writeText(text);
                return true;
            }
        } catch (error) {}
        try {
            const area = document.createElement('textarea');
            area.value = text;
            area.setAttribute('readonly', '');
            area.style.position = 'fixed';
            area.style.left = '-9999px';
            document.body.appendChild(area);
            area.select();
            const ok = document.execCommand('copy');
            document.body.removeChild(area);
            return ok;
        } catch (error) {
            return false;
        }
    }

    document.addEventListener('click', function (event) {
        const clip = event.target.closest('.clip[data-value]');
        if (clip) {
            copyText(clip.getAttribute('data-value') || '');
            return;
        }
        const copyButton = event.target.closest('[data-copy]');
        if (copyButton) {
            copyText(copyButton.getAttribute('data-copy') || '');
            return;
        }
        const tableLink = event.target.closest('a.page-link[data-page]');
        if (tableLink) {
            event.preventDefault();
        }
    });

    window.addEventListener('hashchange', function () {
        renderRoute();
    });

    function init() {
        const themeButton = document.getElementById('darkmode');
        if (themeButton) {
            themeButton.addEventListener('click', function () {
                if (typeof darkmode !== 'undefined') darkmode.toggleDarkMode();
                else document.documentElement.classList.toggle('dark');
            });
        }
        renderRoute();
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
})();
