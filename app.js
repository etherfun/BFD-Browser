/* SPDX-License-Identifier: AGPL-3.0-or-later */
/* BFD Browser static edition: browser-side SponsorBlock API viewer. */
(function () {
    'use strict';

    const API_KEY = 'bfd_api_base';
    const THEME_KEY = 'bfd_theme';
    const PAGE_SIZE = 10;
    const DEFAULT_TITLE = 'BFD Browser | 我将闪电般空降 · 片段查看器';

    const CATEGORIES = [
        ['sponsor', '赞助/恰饭'],
        ['intro', '过场/开场动画'],
        ['outro', '鸣谢/结束画面'],
        ['interaction', '三连/互动提醒'],
        ['selfpromo', '无偿/自我推广'],
        ['music_offtopic', '音乐:非音乐部分'],
        ['preview', '回顾/概要'],
        ['poi_highlight', '精彩时刻/重点'],
        ['filler', '离题闲聊/玩笑'],
        ['exclusive_access', '独家访问/抢先体验'],
        ['padding', '填充内容/前黑/后黑'],
        ['jumpscare', '惊吓片段'],
        ['aigc', 'AIGC内容'],
    ];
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
    const STATUS_OPTIONS = [['', '全部'], ['true', '包含'], ['false', '排除']];
    const SUBMISSION_STATUS = { visible: '正常生效', hidden: '已隐藏' };

    const appEl = document.getElementById('app');
    const footerApiEl = document.getElementById('footerApi');
    const themeToggle = document.getElementById('themeToggle');
    const themeIcon = document.getElementById('themeIcon');
    const themeLabel = document.getElementById('themeLabel');

    let currentToken = 0;
    let videoState = null;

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

    function fmtOneDecimal(value) {
        return asFloat(value).toFixed(1);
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
        throw new Error('无法从输入中识别视频 ID, 请使用 BV 号或小电视视频链接.');
    }

    function shortId(value) {
        const text = asText(value);
        return text.length > 10 ? text.slice(0, 8) + '…' : text;
    }

    function categoryLabel(value) {
        return CATEGORY_LABELS[value] || asText(value) || '—';
    }

    function actionLabel(value) {
        return ACTION_LABELS[value] || asText(value) || '—';
    }

    function actionIcon(value) {
        return ACTION_ICONS[value] || '—';
    }

    function breakdownRows(counts, order, labelFor) {
        if (!counts || typeof counts !== 'object') return [];
        const rows = Object.keys(counts)
            .map(function (key) { return [key, Math.max(0, asInt(counts[key], 0))]; })
            .filter(function (item) { return item[1] > 0; });
        rows.sort(function (a, b) {
            const ia = order.indexOf(a[0]);
            const ib = order.indexOf(b[0]);
            return (ia < 0 ? 999 : ia) - (ib < 0 ? 999 : ib) || a[0].localeCompare(b[0]);
        });
        return rows.map(function (item) { return { key: item[0], label: labelFor(item[0]), count: item[1] }; });
    }

    /* ------------------------------------------------------------------ */
    /* API base configuration                                              */
    /* ------------------------------------------------------------------ */

    function validateApiBase(rawValue) {
        const text = asText(rawValue).trim();
        if (!text) return { ok: false, error: '请填写 API 地址.' };
        if (text.length > 2048) return { ok: false, error: 'API 地址过长, 最多 2048 个字符.' };
        if (/\s/.test(text)) return { ok: false, error: 'API 地址不能包含空白字符.' };
        let candidate = text;
        if (!/^[a-zA-Z][a-zA-Z0-9+.-]*:\/\//.test(candidate)) candidate = 'https://' + candidate;
        let url;
        try {
            url = new URL(candidate);
        } catch (error) {
            return { ok: false, error: 'API 地址格式无效, 请填写 http:// 或 https:// 开头的服务器源站或完整 API 地址.' };
        }
        if (url.protocol !== 'http:' && url.protocol !== 'https:') {
            return { ok: false, error: 'API 地址只支持 http:// 或 https://.' };
        }
        if (!url.hostname) {
            return { ok: false, error: 'API 地址缺少主机名.' };
        }
        if (url.username || url.password || url.search || url.hash) {
            return { ok: false, error: 'API 地址不能包含账号密码, 查询参数或片段.' };
        }
        let path = (url.pathname || '').replace(/\/+$/, '');
        if (!path) path = '/api';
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
            if (window.location.protocol === 'https:' && result.value.startsWith('http://')) return '';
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
            this.status = opts.status || 0;
            this.code = opts.code || '';
            this.title = opts.title || '';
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
        if (!base) throw new ApiError('尚未配置 API 地址.', { code: 'NO_API', title: '尚未配置 API 接口' });
        let url;
        try {
            url = buildApiUrl(base, endpoint, params);
        } catch (error) {
            throw new ApiError('API 地址无效, 请检查后重新保存.', { title: 'API 地址无效' });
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
            throw new ApiError(
                '无法连接 API 服务. 请检查 API 地址是否正确, 网络是否可用, 以及该 API 是否允许跨域 (CORS) 和 HTTPS 访问.',
                { code: 'NETWORK', title: '无法连接 API' }
            );
        }
        let raw = '';
        try {
            raw = await response.text();
        } catch (error) {}
        let data = null;
        if (raw) {
            try {
                data = JSON.parse(raw);
            } catch (error) {
                if (response.ok) {
                    throw new ApiError('API 返回了非 JSON 响应, 请检查 API 地址是否正确.', { status: response.status, title: 'API 响应无效' });
                }
            }
        }
        if (!response.ok) {
            const snippet = raw && raw.length < 300 && data === null ? raw.trim() : '';
            let message;
            if (response.status === 404) {
                message = 'API 返回 404: 未找到对应数据.';
            } else if (response.status === 400) {
                message = 'API 拒绝了请求参数 (HTTP 400).' + (snippet ? ' ' + snippet.slice(0, 160) : '');
            } else if (response.status === 401 || response.status === 403) {
                message = 'API 拒绝访问 (HTTP ' + response.status + ').';
            } else if (response.status === 429) {
                message = 'API 请求过于频繁 (HTTP 429), 请稍后再试.';
            } else {
                message = 'API 请求失败 (HTTP ' + response.status + ').';
            }
            throw new ApiError(message, { status: response.status, title: response.status === 404 ? '未找到内容' : 'API 请求失败' });
        }
        return data;
    }

    function friendlyError(error) {
        if (error instanceof ApiError) return error.message;
        return '发生未知错误, 请稍后重试.';
    }

    function errorTitle(error) {
        if (error instanceof ApiError && error.title) return error.title;
        if (error instanceof ApiError && error.status === 404) return '未找到内容';
        if (error instanceof ApiError && error.code === 'NO_API') return '尚未配置 API 接口';
        return '加载失败';
    }

    /* ------------------------------------------------------------------ */
    /* Theme                                                               */
    /* ------------------------------------------------------------------ */

    function currentTheme() {
        return document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
    }

    function paintTheme(theme) {
        document.documentElement.dataset.theme = theme;
        if (themeIcon) themeIcon.textContent = theme === 'light' ? '☀' : '☾';
        if (themeLabel) themeLabel.textContent = theme === 'light' ? '亮色' : '暗色';
    }

    function toggleTheme() {
        const next = currentTheme() === 'dark' ? 'light' : 'dark';
        paintTheme(next);
        try { localStorage.setItem(THEME_KEY, next); } catch (error) {}
    }

    /* ------------------------------------------------------------------ */
    /* Routing                                                             */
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
        return {
            name: segments[0] || 'home',
            arg: segments[1] || '',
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
                if (value !== undefined && value !== null && value !== '') params.set(key, value);
            });
            const text = params.toString();
            if (text) hash += '?' + text;
        }
        return hash;
    }

    function navigate(hash) {
        if (location.hash === hash) {
            renderRoute();
        } else {
            location.hash = hash;
        }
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

    function updateChrome(routeName) {
        document.querySelectorAll('[data-nav]').forEach(function (link) {
            const active = link.getAttribute('data-nav') === routeName;
            link.classList.toggle('is-active', active);
            if (active) link.setAttribute('aria-current', 'page');
            else link.removeAttribute('aria-current');
        });
        const api = getStoredApi();
        if (footerApiEl) footerApiEl.textContent = api ? 'API: ' + api : '尚未配置 API';
    }

    function setApp(html) {
        if (appEl) appEl.innerHTML = html;
    }

    function stateBox(text) {
        return '<div class="state-box" role="status"><span class="spinner" aria-hidden="true"></span><span>' + esc(text) + '</span></div>';
    }

    function errorBoxHtml(error, options) {
        const opts = options || {};
        const status = opts.code !== undefined ? opts.code : (error instanceof ApiError && error.status ? String(error.status) : '!');
        const title = opts.title || errorTitle(error);
        const message = opts.message || friendlyError(error);
        const retry = opts.retry === false ? '' : '<button type="button" class="btn btn-primary btn-small" data-retry>重试</button>';
        const settingsLink = opts.settings === false ? '' : '<a class="btn btn-secondary btn-small" href="#/settings">API 设置</a>';
        return '<div class="error-box" role="alert">' +
            '<div class="error-glyph" aria-hidden="true">' + esc(status) + '</div>' +
            '<div class="error-body">' +
            '<h1 class="error-title">' + esc(title) + '</h1>' +
            '<p class="error-text">' + esc(message) + '</p>' +
            '<div class="error-actions">' + retry +
            '<a class="btn btn-secondary btn-small" href="#/">返回首页</a>' +
            settingsLink +
            '</div></div></div>';
    }

    function showErrorPage(error, options) {
        setApp('<div class="page">' + errorBoxHtml(error, options) + '</div>');
    }

    async function renderRoute() {
        const token = ++currentToken;
        const route = parseRoute();
        updateChrome(route.name);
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
            renderHome();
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
        if (route.name === 'user') {
            await renderUserRoute(route, token);
            return;
        }
        if (route.name === 'uuid') {
            await renderUuidRoute(route, token);
            return;
        }
        document.title = '页面未找到 | BFD Browser';
        setApp('<div class="page">' + errorBoxHtml(
            new ApiError('没有找到这个页面, 请返回首页重新开始.', { status: 404 }),
            { code: '404', title: '页面未找到', retry: false }
        ) + '</div>');
    }

    /* ------------------------------------------------------------------ */
    /* Home                                                                */
    /* ------------------------------------------------------------------ */

    function searchCard(kind, icon, label, placeholder, inputMode) {
        const id = 'search-' + kind;
        const extra = inputMode ? ' inputmode="' + esc(inputMode) + '"' : '';
        return '<form class="search-card" data-kind="' + esc(kind) + '" novalidate>' +
            '<div class="search-card-head"><span class="search-icon" aria-hidden="true">' + esc(icon) + '</span>' +
            '<label for="' + id + '">' + esc(label) + '</label></div>' +
            '<input class="form-control" id="' + id + '" name="query" type="text" placeholder="' + esc(placeholder) + '"' +
            ' autocomplete="off" spellcheck="false"' + extra + '>' +
            '<button class="btn btn-primary" type="submit">查看 →</button>' +
            '</form>';
    }

    function renderHome() {
        setApp(
            '<div class="page">' +
                '<section class="card" aria-labelledby="home-search-title">' +
                    '<div class="section-head"><h1 class="section-title" id="home-search-title">快速检索</h1><span class="section-sub">按视频, 用户或片段 UUID 查找</span></div>' +
                    '<div class="search-grid">' +
                        searchCard('video', '▶', '视频 ID', '视频 ID / 小电视链接', '') +
                        searchCard('username', '☺', '用户名', '用户名', '') +
                        searchCard('userid', '#', '用户 ID', '用户公开 ID', '') +
                        searchCard('uuid', '⌘', '片段 UUID', '片段 UUID', '') +
                    '</div>' +
                    '<div class="search-msg" id="searchMsg" role="status" aria-live="polite"></div>' +
                    '<p class="note">本站通过 SponsorBlock 兼容 API 按需获取数据, 支持按视频 ID, 用户名, 用户 ID 或片段 UUID 检索. 受 API 能力限制, 本站不提供全站片段列表.</p>' +
                '</section>' +
                '<section class="card" aria-labelledby="home-guide-title">' +
                    '<div class="section-head"><h2 class="section-title" id="home-guide-title">使用指南</h2><span class="section-sub">三步找到想要的片段</span></div>' +
                    '<div class="guide-grid">' +
                        '<div class="guide-step"><div class="guide-step-top"><span class="guide-num">01</span><h3>输入检索条件</h3></div><p>粘贴视频 ID 或小电视视频链接, 也可以输入用户名, 公开用户 ID 或片段 UUID.</p></div>' +
                        '<div class="guide-step"><div class="guide-step-top"><span class="guide-num">02</span><h3>浏览并筛选片段</h3></div><p>在视频页按类型, 操作, 票数与观看范围筛选; 类型与操作使用复选框, 单击即可多选.</p></div>' +
                        '<div class="guide-step"><div class="guide-step-top"><span class="guide-num">03</span><h3>查看用户与详情</h3></div><p>进入用户页查看统计和最近提交, 或打开片段详情与 UUID 页面精确定位.</p></div>' +
                    '</div>' +
                '</section>' +
                '<section class="card" aria-labelledby="home-about-title">' +
                    '<div class="section-head"><h2 class="section-title" id="home-about-title">关于这个静态简易版</h2><span class="section-sub">GitHub Pages</span></div>' +
                    '<p class="note" style="margin-top:0">这是 BFD Browser 的独立静态简易版, 不属于原项目的 fork 网络, 没有 Django 后端. 页面由浏览器直接请求你填写的 SponsorBlock 兼容 API; API 地址只保存在当前浏览器, 本站不代理请求, 也不内置默认 API 或预设服务器. 请使用支持 CORS 的 API; 在 HTTPS 页面下 API 也必须使用 HTTPS. 受此限制, 静态版不包含站点默认 API, 服务端缓存, 片段锁定信息和首页站点统计等需要后端的特性.</p>' +
                '</section>' +
            '</div>'
        );
        bindHomeEvents();
    }

    function bindHomeEvents() {
        const messageEl = document.getElementById('searchMsg');
        if (!messageEl) return;

        function showError(text) {
            messageEl.innerHTML = '<div class="alert alert-danger" role="alert">' + esc(text) + '</div>';
        }

        function showSettingsHint() {
            const link = document.createElement('a');
            link.href = '#/settings';
            link.textContent = ' 前往 API 设置';
            const alert = messageEl.querySelector('.alert');
            if (alert) alert.appendChild(link);
        }

        appEl.querySelectorAll('form.search-card').forEach(function (form) {
            form.addEventListener('submit', async function (event) {
                event.preventDefault();
                const kind = form.getAttribute('data-kind');
                const input = form.querySelector('input');
                const button = form.querySelector('button');
                const value = input ? input.value.trim() : '';
                messageEl.innerHTML = '';
                if (button) button.disabled = true;
                try {
                    if (kind === 'video') {
                        let videoId;
                        try {
                            videoId = extractVideoId(value);
                        } catch (error) {
                            showError(error.message);
                            return;
                        }
                        navigate(buildHash('video/' + encodeURIComponent(videoId)));
                    } else if (kind === 'userid') {
                        if (!value) {
                            showError('请输入用户 ID.');
                            return;
                        }
                        navigate(buildHash('user/' + encodeURIComponent(value)));
                    } else if (kind === 'uuid') {
                        if (!value) {
                            showError('请输入片段 UUID.');
                            return;
                        }
                        navigate(buildHash('uuid/' + encodeURIComponent(value)));
                    } else if (kind === 'username') {
                        if (!value) {
                            showError('请输入用户名.');
                            return;
                        }
                        let matches;
                        try {
                            matches = await apiGet('userID', { username: value, exact: true });
                        } catch (error) {
                            if (error instanceof ApiError && error.status === 404) {
                                matches = [];
                            } else {
                                throw error;
                            }
                        }
                        if (!Array.isArray(matches) || !matches.length) {
                            showError('未找到该用户名对应的用户.');
                            return;
                        }
                        const seen = new Set();
                        const users = [];
                        matches.forEach(function (item) {
                            if (!item || typeof item !== 'object') return;
                            const id = asText(item.userID);
                            if (!id || seen.has(id)) return;
                            seen.add(id);
                            const name = asText(item.userName);
                            users.push({ id: id, name: name && name !== id ? name : '' });
                        });
                        if (!users.length) {
                            showError('未找到该用户名对应的用户.');
                            return;
                        }
                        if (users.length === 1) {
                            navigate(buildHash('user/' + encodeURIComponent(users[0].id)));
                            return;
                        }
                        messageEl.innerHTML = '<div class="alert alert-info">找到 ' + users.length + ' 个同名用户, 请选择:</div>' +
                            '<div class="match-list">' + users.map(function (user) {
                                const label = user.name || shortId(user.id);
                                return '<a class="match-item" href="' + esc(buildHash('user/' + encodeURIComponent(user.id))) + '" title="' + esc(user.id) + '">' +
                                    '<span>' + esc(label) + '</span><span class="muted mono">' + esc(shortId(user.id)) + '</span></a>';
                            }).join('') + '</div>';
                    }
                } catch (error) {
                    showError(friendlyError(error));
                    if (error instanceof ApiError && (error.code === 'NETWORK' || error.code === 'NO_API')) showSettingsHint();
                } finally {
                    if (button) button.disabled = false;
                }
            });
        });
    }

    /* ------------------------------------------------------------------ */
    /* Settings                                                            */
    /* ------------------------------------------------------------------ */

    function renderSettings(route) {
        const api = getStoredApi();
        const saved = route.query.get('saved') || '';
        let message = '';
        if (saved === 'reset') message = '已清除当前 API 地址, 请重新填写.';
        if (saved === '1') message = 'API 地址已保存.';
        const setupAlert = !api
            ? '<div class="alert alert-warning" role="status"><strong>首次使用需要先填写 API 接口.</strong> 本站没有内置默认 API, 也不提供预设服务器; 请在下方手动输入一个 SponsorBlock 兼容的 API 服务器地址 (可以是服务器源站或完整 API 地址), 然后点击"保存". 保存前不会发起任何 API 请求.</div>'
            : '';
        const messageAlert = message ? '<div class="alert alert-success" role="status">' + esc(message) + '</div>' : '';
        const statusBadge = api
            ? '<span class="badge badge-brand">自定义</span>'
            : '<span class="badge">未配置</span>';
        const notes = [
            ['仅保存在此浏览器', '保存的 API 地址会写入当前浏览器的 localStorage, 不会保存到服务器, 也不会影响其他浏览器或用户. 清除站点数据或点击"清除地址"后需要重新填写 API 地址.'],
            ['只使用你信任的服务器', '静态版由你的浏览器直接请求 API, 而不是由本站服务器代为发出. 对方可能收到你浏览器发出的请求内容; 请只填写你信任的服务器.'],
            ['需要自己提供 API 地址', '本站不内置默认 API, 也不提供预设服务器, 与扩展的服务器设置方式一致: 请自行填写一个你信任的 SponsorBlock 兼容 API 服务器地址. 该 API 必须支持 CORS; 在 HTTPS 页面下必须使用 HTTPS 地址. 可以从扩展的服务器设置中复制地址, 或使用自建的兼容服务器.'],
        ];
        setApp(
            '<div class="page">' +
                setupAlert + messageAlert +
                '<section class="card" aria-labelledby="settings-current-title">' +
                    '<div class="section-head"><h2 class="section-title" id="settings-current-title">当前 API 地址</h2></div>' +
                    '<div class="current-panel"><div class="current-label">当前生效地址</div>' +
                        (api
                            ? '<div class="current-url" title="' + esc(api) + '">' + esc(api) + '</div>'
                            : '<div class="current-url current-url--empty">尚未配置 API 接口</div>') +
                    '</div>' +
                    '<div class="stat-grid" style="margin-top:12px">' +
                        '<div class="stat-tile"><div class="stat-label">默认地址</div><div class="stat-value"><span class="muted">未设置</span></div><div class="stat-hint">静态版没有内置默认 API, 首次使用需自行填写.</div></div>' +
                        '<div class="stat-tile"><div class="stat-label">存储位置</div><div class="stat-value">当前浏览器</div><div class="stat-hint">localStorage, 不会上传到服务器.</div></div>' +
                        '<div class="stat-tile"><div class="stat-label">自定义状态</div><div class="stat-value">' + statusBadge + '</div><div class="stat-hint">' + (api ? '正在使用保存在当前浏览器的地址.' : '填写并保存 API 地址后生效.') + '</div></div>' +
                    '</div>' +
                '</section>' +
                '<section class="card" aria-labelledby="settings-form-title">' +
                    '<div class="section-head"><h2 class="section-title" id="settings-form-title">' + (api ? '修改 API 地址' : '填写 API 地址') + '</h2></div>' +
                    '<div id="settingsMsg" role="alert"></div>' +
                    '<form class="settings-form" id="settingsForm" novalidate>' +
                        '<label class="form-label" for="apiBase">服务器地址或完整 API 地址</label>' +
                        '<input type="text" id="apiBase" name="api_base" class="form-control settings-input" value="' + esc(api) + '" placeholder="https://example.com/api" autocomplete="url" inputmode="url" spellcheck="false" maxlength="2048" aria-describedby="apiHelp">' +
                        '<div class="form-text settings-help" id="apiHelp"><span class="settings-help-icon" aria-hidden="true">ⓘ</span><span>输入服务器源站 (例如 https://example.com) 时会自动补上 /api; 带路径的地址会作为完整 API 地址使用 (例如 https://example.com/api). 仅支持 http:// 或 https://, 不能包含账号密码, 查询参数或片段. 地址最多 2048 个字符.</span></div>' +
                        '<div class="settings-actions">' +
                            '<button type="submit" class="btn btn-primary">保存</button>' +
                            '<button type="button" class="btn btn-secondary" id="clearApiBtn"' + (api ? '' : ' disabled') + '>清除地址</button>' +
                        '</div>' +
                    '</form>' +
                '</section>' +
                '<section class="card" aria-labelledby="settings-notes-title">' +
                    '<div class="section-head"><h2 class="section-title" id="settings-notes-title">说明与安全提示</h2></div>' +
                    '<div class="notes-grid">' + notes.map(function (item) {
                        return '<div class="note-card"><span class="note-icon" aria-hidden="true">i</span><div><div class="note-title">' + esc(item[0]) + '</div><p>' + esc(item[1]) + '</p></div></div>';
                    }).join('') + '</div>' +
                '</section>' +
            '</div>'
        );
        bindSettingsEvents(route);
    }

    function bindSettingsEvents(route) {
        const form = document.getElementById('settingsForm');
        const input = document.getElementById('apiBase');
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
            const next = safeNext(route.query.get('next'));
            if (next) navigate(next);
            else navigate(buildHash('settings', { saved: '1' }));
        });

        if (clearBtn) {
            clearBtn.addEventListener('click', function () {
                clearStoredApi();
                navigate(buildHash('settings', { saved: 'reset' }));
            });
        }
    }

    /* ------------------------------------------------------------------ */
    /* Video page                                                          */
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
        };
    }

    function filterOptionsHtml(name, options, selected) {
        return options.map(function (item) {
            const checked = selected.indexOf(item[0]) >= 0 ? ' checked' : '';
            return '<label class="filter-option"><input type="checkbox" name="' + esc(name) + '" value="' + esc(item[0]) + '"' + checked + '><span>' + esc(item[1]) + '</span></label>';
        }).join('');
    }

    function statusOptionsHtml(name, selected) {
        return STATUS_OPTIONS.map(function (item) {
            const sel = selected === item[0] ? ' selected' : '';
            return '<option value="' + esc(item[0]) + '"' + sel + '>' + esc(item[1]) + '</option>';
        }).join('');
    }

    function numberInputHtml(id, name, label, placeholder, value) {
        return '<div class="filter-field"><label class="form-label" for="' + id + '">' + esc(label) + '</label>' +
            '<input type="number" step="1" name="' + esc(name) + '" id="' + id + '" class="form-control" placeholder="' + esc(placeholder) + '" value="' + esc(value) + '"></div>';
    }

    function videoRowHtml(raw) {
        const uuid = asText(raw.UUID);
        const userId = asText(raw.userID);
        const start = asFloat(raw.startTime);
        const end = asFloat(raw.endTime);
        const category = asText(raw.category);
        const action = asText(raw.actionType);
        const description = asText(raw.description);
        const hidden = asInt(raw.hidden, 0);
        const shadow = asInt(raw.shadowHidden, 0);
        const locked = asInt(raw.locked, 0);
        const hiddenText = hidden || shadow ? '❌' : '—';
        let hiddenTitle = '';
        if (hidden === 2) hiddenTitle = '该片段被自动审核机制隐藏';
        else if (hidden) hiddenTitle = '该片段因视频时长变化被隐藏';
        else if (shadow) hiddenTitle = '该片段已被伪隐藏';
        const votes = asInt(raw.votes, 0) + (locked ? ' <span title="该片段被 VIP 锁定">🔒</span>' : '');
        const uuidCell = uuid
            ? '<a class="uuid-link" href="' + esc(buildHash('uuid/' + encodeURIComponent(uuid))) + '" title="' + esc(uuid) + '">' + esc(shortId(uuid)) + '</a> ' +
              '<button type="button" class="copy-btn" data-copy="' + esc(uuid) + '" title="复制完整 UUID">复制</button>'
            : '<span class="cell-muted">—</span>';
        const userCell = userId
            ? '<a class="truncate-id" href="' + esc(buildHash('user/' + encodeURIComponent(userId))) + '" title="' + esc(userId) + '">' + esc(shortId(userId)) + '</a>'
            : '<span class="cell-muted">—</span>';
        const categoryTitle = description ? ' title="' + esc(description) + '"' : '';
        return '<tr>' +
            '<td class="nowrap">' + esc(fmtSubmitted(raw.timeSubmitted)) + '</td>' +
            '<td class="nowrap mono">' + esc(fmtTimecode(start)) + '–' + esc(fmtTimecode(end)) + '<div class="muted" style="font-size:.72rem">' + esc(fmtDuration(end - start)) + '</div></td>' +
            '<td class="nowrap">' + votes + '</td>' +
            '<td class="nowrap">' + esc(fmtNumber(raw.views)) + '</td>' +
            '<td class="wrap"><span' + categoryTitle + '>' + esc(categoryLabel(category)) + '</span></td>' +
            '<td class="nowrap"><span title="' + esc(action) + '">' + esc(actionIcon(action)) + ' ' + esc(actionLabel(action)) + '</span></td>' +
            '<td class="nowrap"><span title="' + esc(hiddenTitle) + '">' + esc(hiddenText) + '</span></td>' +
            '<td class="nowrap">' + uuidCell + '</td>' +
            '<td class="nowrap">' + userCell + '</td>' +
            '</tr>';
    }

    function segmentTableHtml(data, page, totalPages, totalCount) {
        const segments = Array.isArray(data.segments) ? data.segments : [];
        const rows = segments.length
            ? segments.map(videoRowHtml).join('')
            : '<tr><td colspan="9" class="empty-row">没有符合条件的片段</td></tr>';
        const pagination = totalPages > 1
            ? '<div class="pager"><div class="pager-info">第 ' + page + ' / ' + totalPages + ' 页 · 共 ' + fmtNumber(totalCount) + ' 条结果</div>' +
              '<div class="pager-buttons">' +
              '<button type="button" class="page-btn" data-page="' + (page - 1) + '"' + (page <= 1 ? ' disabled' : '') + '>← 上一页</button>' +
              '<span class="page-pos">' + page + ' / ' + totalPages + '</span>' +
              '<button type="button" class="page-btn" data-page="' + (page + 1) + '"' + (page >= totalPages ? ' disabled' : '') + '>下一页 →</button>' +
              '</div></div>'
            : '<div class="pager"><div class="pager-info">第 ' + page + ' / ' + totalPages + ' 页 · 共 ' + fmtNumber(totalCount) + ' 条结果</div></div>';
        return '<div class="table-wrap"><table class="data-table">' +
            '<thead><tr><th>提交时间</th><th>片段时间</th><th>票数</th><th>观看</th><th>类型</th><th>操作</th><th>隐藏</th><th>UUID</th><th>提交者</th></tr></thead>' +
            '<tbody>' + rows + '</tbody></table></div>' + pagination;
    }

    function parseFilterInteger(rawValue, label, errors) {
        const text = asText(rawValue).trim();
        if (!text) return null;
        if (!/^-?\d+$/.test(text)) {
            errors.push(label + '必须是整数');
            return null;
        }
        return parseInt(text, 10);
    }

    async function renderVideoRoute(route, token) {
        const videoId = route.arg;
        if (!isBvid(videoId)) {
            document.title = '视频 ID 无效 | BFD Browser';
            setApp('<div class="page">' + errorBoxHtml(
                new ApiError('视频 ID 格式无效, 请使用 12 位 BV 号, 例如 BV1xx411c7mD.', { status: 400 }),
                { code: '400', title: '视频 ID 无效', retry: false }
            ) + '</div>');
            return;
        }
        document.title = videoId + ' | BFD Browser';
        if (!videoState || videoState.videoId !== videoId) {
            videoState = { videoId: videoId, filters: defaultVideoFilters(), page: 1, loadSeq: 0 };
        }
        const apiHost = (function () {
            try { return new URL(getStoredApi()).host; } catch (error) { return '当前 API'; }
        })();
        const f = videoState.filters;
        const player = '<div class="player"><iframe src="https://player.bilibili.com/player.html?isOutside=true&bvid=' +
            encodeURIComponent(videoId) + '" title="小电视视频播放器" scrolling="no" frameborder="0" allowfullscreen="true" loading="lazy"></iframe></div>';
        setApp(
            '<div class="page">' +
                '<div class="page-head"><div><div class="page-head-label">视频</div><h1 class="page-head-title mono">' + esc(videoId) + '</h1></div>' +
                    '<div class="page-head-meta"><a href="https://www.bilibili.com/video/' + encodeURIComponent(videoId) + '" target="_blank" rel="noopener noreferrer">在小电视打开 ↗</a></div></div>' +
                '<div class="video-top">' +
                    '<section class="card player-card" aria-label="视频播放器">' + player + '</section>' +
                    '<section class="card" aria-labelledby="video-info-title">' +
                        '<div class="section-head"><h2 class="section-title" id="video-info-title">视频信息</h2><span class="section-sub">浏览器直接请求 API</span></div>' +
                        '<div class="stat-grid">' +
                            '<div class="stat-tile"><div class="stat-label">视频 ID</div><div class="stat-value mono">' + esc(videoId) + '</div></div>' +
                            '<div class="stat-tile"><div class="stat-label">数据来源</div><div class="stat-value mono">' + esc(apiHost) + '</div></div>' +
                            '<div class="stat-tile"><div class="stat-label">每页条数</div><div class="stat-value">' + PAGE_SIZE + '</div></div>' +
                        '</div>' +
                        '<p class="note">播放器由小电视提供, 片段数据来自当前 API. 下方筛选与翻页会直接请求该 API; 若无法加载, 请检查 API 是否支持 CORS 以及网络是否可用.</p>' +
                    '</section>' +
                '</div>' +
                '<section class="card" aria-labelledby="filter-title">' +
                    '<div class="section-head"><h2 class="section-title" id="filter-title">条件筛选</h2><span class="section-sub">类型与操作可单击多选</span></div>' +
                    '<div id="filterError" role="alert"></div>' +
                    '<form id="videoFilterForm" class="filter-form" novalidate>' +
                        '<div class="filter-grid">' +
                            numberInputHtml('filter-minVotes', 'minVotes', '票数下限', '默认 (-3)', f.minVotes) +
                            numberInputHtml('filter-maxVotes', 'maxVotes', '票数上限', '不限', f.maxVotes) +
                            numberInputHtml('filter-minViews', 'minViews', '观看下限', '不限', f.minViews) +
                            numberInputHtml('filter-maxViews', 'maxViews', '观看上限', '不限', f.maxViews) +
                        '</div>' +
                        '<div class="filter-grid filter-grid--options">' +
                            '<div class="filter-field filter-field--category"><div class="form-label" id="filter-category-label">类型 (可多选)</div>' +
                                '<div class="filter-option-grid" role="group" aria-labelledby="filter-category-label">' + filterOptionsHtml('category', CATEGORIES, f.categories) + '</div></div>' +
                            '<div class="filter-field filter-field--action"><div class="form-label" id="filter-actionType-label">操作类型 (可多选)</div>' +
                                '<div class="filter-option-grid" role="group" aria-labelledby="filter-actionType-label">' + filterOptionsHtml('actionType', ACTIONS, f.actionTypes) + '</div></div>' +
                            '<div class="filter-field"><label class="form-label" for="filter-locked">锁定</label><select name="locked" id="filter-locked" class="form-select">' + statusOptionsHtml('locked', f.locked) + '</select></div>' +
                            '<div class="filter-field"><label class="form-label" for="filter-hidden">隐藏</label><select name="hidden" id="filter-hidden" class="form-select">' + statusOptionsHtml('hidden', f.hidden) + '</select></div>' +
                            '<div class="filter-field"><label class="form-label" for="filter-ignored">被忽略</label><select name="ignored" id="filter-ignored" class="form-select">' + statusOptionsHtml('ignored', f.ignored) + '</select></div>' +
                        '</div>' +
                        '<div class="filter-actions">' +
                            '<button type="submit" class="btn btn-primary">筛选</button>' +
                            '<button type="button" class="btn btn-secondary" id="filterReset">清除</button>' +
                        '</div>' +
                    '</form>' +
                '</section>' +
                '<section class="card" aria-label="片段列表">' +
                    '<div id="segmentArea">' + stateBox('正在加载片段...') + '</div>' +
                '</section>' +
            '</div>'
        );

        const form = document.getElementById('videoFilterForm');
        const filterErrorEl = document.getElementById('filterError');
        const resetBtn = document.getElementById('filterReset');
        const area = document.getElementById('segmentArea');
        const state = videoState;

        function setFilterError(errors) {
            if (!filterErrorEl) return;
            filterErrorEl.innerHTML = errors && errors.length
                ? '<div class="alert alert-warning" role="alert">筛选参数无效: ' + esc(errors.join('; ')) + '.</div>'
                : '';
        }

        function readFilterForm() {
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
            };
        }

        async function loadPage(page) {
            const seq = ++state.loadSeq;
            const filters = state.filters;
            const errors = [];
            const minVotes = parseFilterInteger(filters.minVotes, '投票下限', errors);
            const maxVotes = parseFilterInteger(filters.maxVotes, '投票上限', errors);
            const minViews = parseFilterInteger(filters.minViews, '观看下限', errors);
            const maxViews = parseFilterInteger(filters.maxViews, '观看上限', errors);
            if (errors.length) {
                setFilterError(errors);
                area.innerHTML = stateBox('请修正筛选参数后重试.');
                return;
            }
            setFilterError([]);
            const params = {
                videoID: videoId,
                page: Math.max(0, page - 1),
                actionTypes: filters.actionTypes.length ? filters.actionTypes : ACTION_KEYS,
            };
            if (filters.categories.length) params.categories = filters.categories;
            if (minVotes !== null) params.minVotes = minVotes;
            if (maxVotes !== null) params.maxVotes = maxVotes;
            if (minViews !== null) params.minViews = minViews;
            if (maxViews !== null) params.maxViews = maxViews;
            if (filters.locked === 'true') params.locked = true;
            else if (filters.locked === 'false') params.locked = false;
            if (filters.hidden === 'true') params.hidden = true;
            else if (filters.hidden === 'false') params.hidden = false;
            if (filters.ignored === 'true') params.ignored = true;
            else if (filters.ignored === 'false') params.ignored = false;
            area.innerHTML = stateBox('正在加载片段...');
            try {
                let data;
                try {
                    data = await apiGet('searchSegments', params);
                } catch (error) {
                    if (error instanceof ApiError && error.status === 404) data = { segmentCount: 0, segments: [] };
                    else throw error;
                }
                if (token !== currentToken || seq !== state.loadSeq) return;
                if (!data || typeof data !== 'object') {
                    throw new ApiError('API 返回的片段数据格式无效.', { title: '响应无效' });
                }
                const segments = Array.isArray(data.segments) ? data.segments : [];
                const totalCount = Math.max(0, asInt(data.segmentCount, segments.length));
                const totalPages = Math.max(1, Math.ceil(totalCount / PAGE_SIZE));
                if (totalCount > 0 && page > totalPages) {
                    state.page = totalPages;
                    loadPage(totalPages);
                    return;
                }
                state.page = totalCount > 0 ? Math.min(page, totalPages) : 1;
                area.innerHTML = segmentTableHtml({ segments: segments }, state.page, totalPages, totalCount);
                area.querySelectorAll('[data-page]').forEach(function (button) {
                    button.addEventListener('click', function () {
                        const target = parseInt(button.getAttribute('data-page'), 10);
                        if (Number.isFinite(target) && target >= 1 && target <= totalPages) {
                            loadPage(target);
                        }
                    });
                });
            } catch (error) {
                if (token !== currentToken || seq !== state.loadSeq) return;
                area.innerHTML = errorBoxHtml(error, {
                    code: error instanceof ApiError && error.status ? error.status : '!',
                    title: errorTitle(error),
                });
            }
        }

        if (form) {
            form.addEventListener('submit', function (event) {
                event.preventDefault();
                state.filters = readFilterForm();
                state.page = 1;
                loadPage(1);
            });
        }
        if (resetBtn) {
            resetBtn.addEventListener('click', function () {
                if (form) form.reset();
                state.filters = defaultVideoFilters();
                state.page = 1;
                setFilterError([]);
                loadPage(1);
            });
        }
        await loadPage(state.page || 1);
    }

    /* ------------------------------------------------------------------ */
    /* User page                                                           */
    /* ------------------------------------------------------------------ */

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
            const status = asText(raw.status).toLowerCase();
            const statusText = SUBMISSION_STATUS[status] || '—';
            const videoCell = isBvid(videoId)
                ? '<a class="mono" href="' + esc(buildHash('video/' + encodeURIComponent(videoId))) + '">' + esc(videoId) + '</a>'
                : '<span class="mono">' + esc(videoId) + '</span>';
            return '<tr>' +
                '<td class="nowrap">' + esc(fmtSubmitted(raw.timeSubmitted)) + '</td>' +
                '<td class="wrap">' + videoCell + (title ? '<div class="sub-title" title="' + esc(title) + '">' + esc(title) + '</div>' : '') + '</td>' +
                '<td class="nowrap"><span title="' + esc(asText(raw.category)) + '">' + esc(categoryLabel(asText(raw.category))) + '</span> <span class="muted" title="' + esc(action) + '">' + esc(actionIcon(action)) + ' ' + esc(actionLabel(action)) + '</span></td>' +
                '<td class="nowrap mono">' + (action === 'full' ? '—' : esc(fmtTimecode(start)) + '–' + esc(fmtTimecode(end))) + '</td>' +
                '<td class="nowrap text-end">' + esc(fmtNumber(raw.skips)) + '</td>' +
                '<td class="nowrap">' + esc(statusText) + (raw.positive === true ? ' <span class="badge badge-success">获得好评</span>' : '') + '</td>' +
                '<td class="nowrap"><a class="uuid-link" href="' + esc(buildHash('uuid/' + encodeURIComponent(uuid))) + '" title="' + esc(uuid) + '">' + esc(shortId(uuid)) + '</a> ' +
                    '<button type="button" class="copy-btn" data-copy="' + esc(uuid) + '">复制</button></td>' +
                '</tr>';
        }).join('');
        return '<section class="card" aria-labelledby="recent-title">' +
            '<div class="section-head"><h2 class="section-title" id="recent-title">最近提交的片段</h2><span class="section-sub">共 ' + items.length + ' 条</span></div>' +
            '<div class="table-wrap"><table class="data-table">' +
            '<thead><tr><th>提交时间</th><th>视频</th><th>分类 / 操作</th><th>片段时间</th><th class="text-end">被跳过</th><th>状态</th><th>操作</th></tr></thead>' +
            '<tbody>' + rows + '</tbody></table></div>' +
            '<p class="note">最多显示 API 返回的最近 10 条提交记录, 不是完整历史.</p>' +
            '</section>';
    }

    function warningsHtml(info) {
        const warnings = asInt(info.warnings, 0);
        if (warnings <= 0) return '';
        let raw = info.warningReason;
        let reasons = [];
        if (typeof raw === 'string' && raw.trim()) reasons = [raw.trim()];
        else if (Array.isArray(raw)) reasons = raw.map(asText).filter(Boolean);
        if (!reasons.length) return '';
        return '<section class="card" aria-labelledby="warnings-title"><div class="section-head"><h2 class="section-title" id="warnings-title">生效中的警告</h2><span class="section-sub">' + warnings + ' 条</span></div>' +
            reasons.map(function (reason) { return '<pre class="code-block" style="margin-bottom:8px">' + esc(reason) + '</pre>'; }).join('') + '</section>';
    }

    async function renderUserRoute(route, token) {
        const userId = route.arg;
        if (!userId) {
            document.title = '用户不存在 | BFD Browser';
            setApp('<div class="page">' + errorBoxHtml(new ApiError('缺少用户 ID.', { status: 404 }), { code: '404', title: '用户不存在', retry: false }) + '</div>');
            return;
        }
        document.title = userId + ' | BFD Browser';
        setApp('<div class="page">' + stateBox('正在加载用户信息...') + '</div>');
        try {
            let info;
            try {
                info = await apiGet('userInfo', { publicUserID: userId });
            } catch (error) {
                if (error instanceof ApiError && error.status === 404) {
                    if (token !== currentToken) return;
                    throw new ApiError('未找到该用户, 请确认用户 ID 是否正确.', { status: 404, title: '用户不存在' });
                }
                throw error;
            }
            if (token !== currentToken) return;
            if (!info || typeof info !== 'object' || !asText(info.userID)) {
                throw new ApiError('API 返回的用户信息不完整.', { title: '响应无效' });
            }
            const results = await Promise.allSettled([
                apiGet('userStats', { publicUserID: userId, fetchCategoryStats: true, fetchActionTypeStats: true }),
                apiGet('contributionStats', { publicUserID: userId }),
            ]);
            if (token !== currentToken) return;
            const stats = results[0].status === 'fulfilled' && results[0].value && typeof results[0].value === 'object' ? results[0].value : null;
            const contrib = results[1].status === 'fulfilled' && results[1].value && typeof results[1].value === 'object' ? results[1].value : null;
            const infoId = asText(info.userID);
            const rawName = asText(info.userName);
            const hasCustomName = Boolean(rawName) && rawName !== infoId;
            const displayName = hasCustomName ? rawName : infoId;
            const isVip = asInt(info.vip, 0) !== 0;
            const categoryRows = breakdownRows(stats && stats.categoryCount, CATEGORY_KEYS, categoryLabel);
            const actionRows = breakdownRows(stats && stats.actionTypeCount, ACTION_KEYS, actionLabel);
            const breakdown = (categoryRows.length || actionRows.length)
                ? '<div class="two-col">' +
                    (categoryRows.length ? '<section class="card" aria-labelledby="cat-stats-title"><div class="section-head"><h2 class="section-title" id="cat-stats-title">分类统计</h2></div><div class="breakdown-list">' + categoryRows.map(function (row) { return '<div class="breakdown-row"><span>' + esc(row.label) + '</span><span class="breakdown-count">' + esc(fmtNumber(row.count)) + '</span></div>'; }).join('') + '</div></section>' : '') +
                    (actionRows.length ? '<section class="card" aria-labelledby="act-stats-title"><div class="section-head"><h2 class="section-title" id="act-stats-title">操作类型统计</h2></div><div class="breakdown-list">' + actionRows.map(function (row) { return '<div class="breakdown-row"><span>' + esc(row.label) + '</span><span class="breakdown-count">' + esc(fmtNumber(row.count)) + '</span></div>'; }).join('') + '</div></section>' : '') +
                  '</div>'
                : '';
            const recent = recentSubmissionsHtml(contrib);
            const recentFallback = !recent && contrib === null
                ? '<div class="alert alert-info" role="status">未能加载最近提交记录; 当前 API 可能不支持 contributionStats 或请求失败.</div>'
                : '';
            setApp(
                '<div class="page">' +
                    '<div class="page-head"><div><div class="page-head-label">用户</div><h1 class="page-head-title">' + esc(displayName) + '</h1>' +
                        '<div class="entity-id"><span>用户 ID:</span><span class="mono">' + esc(infoId) + '</span><button type="button" class="copy-btn" data-copy="' + esc(infoId) + '">复制</button>' +
                        (hasCustomName ? '<span class="badge">已设置用户名</span>' : '') + (isVip ? '<span class="badge badge-brand">👑 VIP</span>' : '') + '</div></div>' +
                        '<div class="page-head-meta"><a href="https://github.com/BilibiliSponsorBlock/plugin" target="_blank" rel="noopener noreferrer">BiliFlashDrop 扩展</a></div></div>' +
                    '<section class="card" aria-labelledby="user-stats-title">' +
                        '<div class="section-head"><h2 class="section-title" id="user-stats-title">用户统计</h2><span class="section-sub">来自 userInfo / userStats</span></div>' +
                        '<div class="stat-grid">' +
                            '<div class="stat-tile"><div class="stat-label">有效提交</div><div class="stat-value">' + esc(fmtNumber(info.segmentCount)) + '</div></div>' +
                            '<div class="stat-tile"><div class="stat-label">被忽略/隐藏</div><div class="stat-value">' + esc(fmtNumber(info.ignoredSegmentCount)) + '</div></div>' +
                            '<div class="stat-tile"><div class="stat-label">有效观看</div><div class="stat-value">' + esc(fmtNumber(info.viewCount)) + '</div></div>' +
                            '<div class="stat-tile"><div class="stat-label">被忽略观看</div><div class="stat-value">' + esc(fmtNumber(info.ignoredViewCount)) + '</div></div>' +
                            '<div class="stat-tile"><div class="stat-label">节省时间</div><div class="stat-value">' + esc(fmtOneDecimal(info.minutesSaved)) + ' 分钟</div></div>' +
                            '<div class="stat-tile"><div class="stat-label">声誉</div><div class="stat-value">' + esc(fmtOneDecimal(info.reputation)) + '</div></div>' +
                            '<div class="stat-tile"><div class="stat-label">生效警告</div><div class="stat-value">' + esc(fmtNumber(info.warnings)) + '</div></div>' +
                            '<div class="stat-tile"><div class="stat-label">VIP</div><div class="stat-value">' + (isVip ? '👑 是' : '否') + '</div></div>' +
                        '</div>' +
                    '</section>' +
                    breakdown +
                    warningsHtml(info) +
                    recent +
                    recentFallback +
                '</div>'
            );
        } catch (error) {
            if (token !== currentToken) return;
            setApp('<div class="page">' + errorBoxHtml(error) + '</div>');
        }
    }

    /* ------------------------------------------------------------------ */
    /* UUID page                                                           */
    /* ------------------------------------------------------------------ */

    async function renderUuidRoute(route, token) {
        const uuid = route.arg;
        if (!uuid) {
            document.title = '片段不存在 | BFD Browser';
            setApp('<div class="page">' + errorBoxHtml(new ApiError('缺少片段 UUID.', { status: 404 }), { code: '404', title: '片段不存在', retry: false }) + '</div>');
            return;
        }
        document.title = '片段 ' + shortId(uuid) + ' | BFD Browser';
        setApp('<div class="page">' + stateBox('正在加载片段详情...') + '</div>');
        try {
            let data;
            try {
                data = await apiGet('segmentInfo', { UUID: uuid });
            } catch (error) {
                if (error instanceof ApiError && error.status === 404) {
                    if (token !== currentToken) return;
                    throw new ApiError('未找到该片段, 请确认 UUID 是否正确.', { status: 404, title: '片段不存在' });
                }
                throw error;
            }
            if (token !== currentToken) return;
            let segment = null;
            if (Array.isArray(data)) {
                if (data.length && data[0] && typeof data[0] === 'object') segment = data[0];
            } else if (data && typeof data === 'object') {
                segment = data;
            }
            if (!segment || !asText(segment.UUID)) {
                throw new ApiError('未找到该片段, 请确认 UUID 是否正确.', { status: 404, title: '片段不存在' });
            }
            const segmentUuid = asText(segment.UUID);
            const videoId = asText(segment.videoID);
            const userId = asText(segment.userID);
            let submitter = null;
            if (userId) {
                try {
                    submitter = await apiGet('userInfo', { publicUserID: userId });
                } catch (error) {
                    if (!(error instanceof ApiError)) throw error;
                }
                if (token !== currentToken) return;
                if (!submitter || typeof submitter !== 'object') submitter = null;
            }
            const start = asFloat(segment.startTime);
            const end = asFloat(segment.endTime);
            const category = asText(segment.category);
            const action = asText(segment.actionType);
            const hidden = asInt(segment.hidden, 0);
            const shadow = asInt(segment.shadowHidden, 0);
            const locked = asInt(segment.locked, 0);
            const linkable = isBvid(videoId);
            const player = linkable
                ? '<div class="player"><iframe src="https://player.bilibili.com/player.html?isOutside=true&bvid=' + encodeURIComponent(videoId) +
                  '" title="小电视视频播放器" scrolling="no" frameborder="0" allowfullscreen="true" loading="lazy"></iframe></div>'
                : '<div class="state-box">该片段不属于可嵌入的小电视视频.</div>';
            const submitterHtml = submitter
                ? (function () {
                    const submitterId = asText(submitter.userID) || userId;
                    const rawName = asText(submitter.userName);
                    const customName = rawName && rawName !== submitterId ? rawName : '';
                    const display = customName || submitterId;
                    const vip = asInt(submitter.vip, 0) !== 0;
                    return '<div class="entity-head"><h3 class="entity-name" style="font-size:1.05rem">' + esc(display) + '</h3>' +
                        (vip ? '<span class="badge badge-brand">👑 VIP</span>' : '') + '</div>' +
                        '<div class="entity-id"><span>用户 ID:</span><span class="mono">' + esc(submitterId) + '</span><button type="button" class="copy-btn" data-copy="' + esc(submitterId) + '">复制</button></div>' +
                        '<div class="stat-grid" style="margin-top:10px">' +
                            '<div class="stat-tile"><div class="stat-label">有效提交</div><div class="stat-value">' + esc(fmtNumber(submitter.segmentCount)) + '</div></div>' +
                            '<div class="stat-tile"><div class="stat-label">有效观看</div><div class="stat-value">' + esc(fmtNumber(submitter.viewCount)) + '</div></div>' +
                            '<div class="stat-tile"><div class="stat-label">节省时间</div><div class="stat-value">' + esc(fmtOneDecimal(submitter.minutesSaved)) + ' 分钟</div></div>' +
                            '<div class="stat-tile"><div class="stat-label">声誉</div><div class="stat-value">' + esc(fmtOneDecimal(submitter.reputation)) + '</div></div>' +
                        '</div>' +
                        '<div class="link-row"><a href="' + esc(buildHash('user/' + encodeURIComponent(submitterId))) + '">查看用户详情 →</a></div>';
                })()
                : '<p class="note" style="margin-top:0">未获取到该用户的详细资料, 可点击用户 ID 查看.</p>' +
                  '<div class="entity-id"><span class="mono">' + esc(userId || '—') + '</span>' +
                  (userId ? '<button type="button" class="copy-btn" data-copy="' + esc(userId) + '">复制</button>' : '') + '</div>' +
                  (userId ? '<div class="link-row"><a href="' + esc(buildHash('user/' + encodeURIComponent(userId))) + '">查看用户详情 →</a></div>' : '');
            const hiddenText = hidden || shadow ? '❌' : '—';
            const hiddenTitle = hidden === 2 ? '该片段被自动审核机制隐藏' : (hidden ? '该片段因视频时长变化被隐藏' : (shadow ? '该片段已被伪隐藏' : ''));
            const videoLink = linkable
                ? '<a href="' + esc(buildHash('video/' + encodeURIComponent(videoId))) + '">在同站查看视频片段列表 →</a>'
                : '';
            const bilibiliLink = linkable
                ? '<a href="https://www.bilibili.com/video/' + encodeURIComponent(videoId) + '?t=' + Math.max(0, Math.floor(start)) + '#requiredSegment=' + encodeURIComponent(segmentUuid) + '" target="_blank" rel="noopener noreferrer">在小电视打开 (从片段开始) ↗</a>'
                : '';
            setApp(
                '<div class="page">' +
                    '<div class="page-head"><div><div class="page-head-label">片段</div><h1 class="page-head-title mono" style="font-size:clamp(1rem,2vw,1.3rem);word-break:break-all">' + esc(segmentUuid) + '</h1>' +
                        '<div class="entity-id"><span>提交时间: ' + esc(fmtSubmitted(segment.timeSubmitted)) + '</span><button type="button" class="copy-btn" data-copy="' + esc(segmentUuid) + '">复制 UUID</button></div></div>' +
                        '<div class="page-head-meta">' + videoLink + '</div></div>' +
                    '<div class="video-top">' +
                        '<section class="card player-card" aria-label="视频播放器">' + player + '</section>' +
                        '<section class="card" aria-labelledby="segment-info-title">' +
                            '<div class="section-head"><h2 class="section-title" id="segment-info-title">片段信息</h2><span class="section-sub">来自 segmentInfo</span></div>' +
                            '<div class="stat-grid">' +
                                '<div class="stat-tile"><div class="stat-label">类型</div><div class="stat-value" title="' + esc(category) + '">' + esc(categoryLabel(category)) + '</div></div>' +
                                '<div class="stat-tile"><div class="stat-label">操作</div><div class="stat-value" title="' + esc(action) + '">' + esc(actionIcon(action)) + ' ' + esc(actionLabel(action)) + '</div></div>' +
                                '<div class="stat-tile"><div class="stat-label">片段时间</div><div class="stat-value mono">' + esc(fmtTimecode(start)) + '–' + esc(fmtTimecode(end)) + '</div><div class="stat-hint">时长 ' + esc(fmtDuration(end - start)) + '</div></div>' +
                                '<div class="stat-tile"><div class="stat-label">票数</div><div class="stat-value">' + esc(fmtNumber(segment.votes)) + (locked ? ' <span title="该片段被 VIP 锁定">🔒</span>' : '') + '</div></div>' +
                                '<div class="stat-tile"><div class="stat-label">观看</div><div class="stat-value">' + esc(fmtNumber(segment.views)) + '</div></div>' +
                                '<div class="stat-tile"><div class="stat-label">隐藏 / 伪隐藏</div><div class="stat-value"><span title="' + esc(hiddenTitle) + '">' + esc(hiddenText) + '</span></div></div>' +
                                '<div class="stat-tile"><div class="stat-label">视频时长</div><div class="stat-value">' + (asFloat(segment.videoDuration) > 0 ? esc(fmtDuration(segment.videoDuration)) : '—') + '</div></div>' +
                                '<div class="stat-tile"><div class="stat-label">声誉</div><div class="stat-value">' + esc(fmtNumber(segment.reputation)) + '</div></div>' +
                            '</div>' +
                            (asText(segment.description)
                                ? '<div style="margin-top:12px"><div class="detail-label">描述</div><pre class="code-block">' + esc(segment.description) + '</pre></div>'
                                : '') +
                            '<div class="detail-grid" style="margin-top:12px">' +
                                '<div class="detail-row"><div class="detail-label">视频 ID</div><div class="detail-value mono">' + esc(videoId || '—') + '</div></div>' +
                                '<div class="detail-row"><div class="detail-label">User Agent</div><div class="detail-value mono" style="font-size:.76rem">' + esc(asText(segment.userAgent) || '—') + '</div></div>' +
                            '</div>' +
                            (videoLink || bilibiliLink ? '<div class="link-row">' + videoLink + bilibiliLink + '</div>' : '') +
                        '</section>' +
                    '</div>' +
                    '<div class="two-col">' +
                        '<section class="card" aria-labelledby="submitter-title"><div class="section-head"><h2 class="section-title" id="submitter-title">提交者</h2><span class="section-sub">来自 userInfo</span></div>' + submitterHtml + '</section>' +
                        '<section class="card" aria-labelledby="uuid-extra-title"><div class="section-head"><h2 class="section-title" id="uuid-extra-title">UUID 与链接</h2></div>' +
                            '<pre class="code-block">' + esc(segmentUuid) + '</pre>' +
                            '<div class="link-row"><a href="#/">返回首页</a>' + (linkable ? '<a href="' + esc(buildHash('video/' + encodeURIComponent(videoId))) + '">视频页</a>' : '') + (userId ? '<a href="' + esc(buildHash('user/' + encodeURIComponent(userId))) + '">用户页</a>' : '') + '</div>' +
                        '</section>' +
                    '</div>' +
                '</div>'
            );
        } catch (error) {
            if (token !== currentToken) return;
            setApp('<div class="page">' + errorBoxHtml(error) + '</div>');
        }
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
        const copyButton = event.target.closest('[data-copy]');
        if (copyButton) {
            const value = copyButton.getAttribute('data-copy') || '';
            const original = copyButton.textContent;
            copyText(value).then(function (ok) {
                copyButton.textContent = ok ? '已复制' : '复制失败';
                setTimeout(function () {
                    if (copyButton.isConnected) copyButton.textContent = original;
                }, 1200);
            });
            return;
        }
        const retryButton = event.target.closest('[data-retry]');
        if (retryButton) {
            renderRoute();
        }
    });

    window.addEventListener('hashchange', function () {
        renderRoute();
    });

    function init() {
        paintTheme(currentTheme());
        if (themeToggle) themeToggle.addEventListener('click', toggleTheme);
        renderRoute();
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
})();
