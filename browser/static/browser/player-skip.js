// ---------------------------------------------------------------------------
// Experimental embedded Bilibili player skip hook
//
// Fetches the Bilibili embedded player HTML (it is served with CORS `*`),
// injects a small bridge script, and loads it into a sandboxed `srcdoc`
// iframe. The iframe has an opaque origin, so Bilibili scripts cannot touch
// this page's DOM or storage; the bridge talks to the parent via postMessage
// and drives `window.player` (getCurrentTime / isPaused / seek) inside.
// ---------------------------------------------------------------------------

(function () {
    'use strict';

    var PLAYER_URL = 'https://player.bilibili.com/player.html';
    var STORAGE_KEY = 'bfd_player_skip';
    var FETCH_TIMEOUT_MS = 12000;
    var READY_TIMEOUT_MS = 20000;
    var DESKTOP_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36';
    var SANDBOX_TOKENS = 'allow-scripts allow-forms allow-popups allow-presentation';

    function playerUrl(videoId) {
        return PLAYER_URL + '?isOutside=true&bvid=' + encodeURIComponent(videoId);
    }

    // Runs inside the sandboxed iframe. Keep it self-contained: it is
    // serialized with Function#toString and injected into the player page.
    function bridgeMain() {
        var segments = [];
        var enabled = true;
        var lastSkipUuid = '';
        var lastSkipAt = 0;
        var lastStatusAt = 0;
        var lastErrorAt = 0;
        var readySent = false;

        function post(message) {
            try { parent.postMessage(message, '*'); } catch (error) {}
        }

        window.addEventListener('message', function (event) {
            if (event.source !== parent) return;
            var data = event.data;
            if (!data || typeof data !== 'object' || data.type !== 'bfd-player-config') return;
            enabled = data.enabled !== false;
            var next = [];
            if (Array.isArray(data.segments)) {
                for (var i = 0; i < data.segments.length; i++) {
                    var item = data.segments[i];
                    if (!item || typeof item !== 'object') continue;
                    var start = Number(item.s);
                    var end = Number(item.e);
                    if (!isFinite(start) || !isFinite(end) || end <= start) continue;
                    next.push({
                        u: String(item.u || ('seg-' + i)),
                        s: Math.max(0, start),
                        e: end,
                    });
                }
            }
            segments = next;
        });

        function tick() {
            var player = window.player;
            if (!player || typeof player.getCurrentTime !== 'function') return;
            if (!readySent) {
                readySent = true;
                post({ type: 'bfd-player-ready' });
            }
            var now = Date.now();
            if (now - lastStatusAt < 400) return;
            lastStatusAt = now;
            try {
                var time = Number(player.getCurrentTime());
                var duration = Number(player.getDuration());
                var paused = Boolean(player.isPaused && player.isPaused());
                if (!isFinite(time)) time = 0;
                if (!isFinite(duration)) duration = 0;
                var skipped = null;
                if (enabled && !paused) {
                    var best = null;
                    for (var i = 0; i < segments.length; i++) {
                        var segment = segments[i];
                        if (time >= segment.s - 0.15 && time < segment.e - 0.1) {
                            if (!best || segment.e > best.e) best = segment;
                        }
                    }
                    if (best && !(lastSkipUuid === best.u && now - lastSkipAt < 2500)) {
                        var latest = duration > 0 ? Math.max(0, duration - 0.05) : best.e + 0.05;
                        var target = Math.min(best.e + 0.05, latest);
                        if (target > time + 0.05) {
                            player.seek(target);
                            lastSkipUuid = best.u;
                            lastSkipAt = now;
                            skipped = { uuid: best.u, from: time, to: target };
                        }
                    }
                }
                post({
                    type: 'bfd-player-status',
                    time: time,
                    duration: duration,
                    paused: paused,
                    enabled: enabled,
                    count: segments.length,
                });
                if (skipped) {
                    post({ type: 'bfd-player-skip', uuid: skipped.uuid, from: skipped.from, to: skipped.to });
                }
            } catch (error) {
                if (now - lastErrorAt > 3000) {
                    lastErrorAt = now;
                    post({ type: 'bfd-player-error', message: String(error && error.message || error) });
                }
            }
        }

        setInterval(tick, 150);
        tick();
    }

    function resolveProxyBase(shell) {
        var raw = (shell.getAttribute('data-player-proxy') || '').trim();
        if (!raw) return '';
        try {
            var absolute = new URL(raw, window.location.href).href;
            if (/\/x$/.test(absolute)) return absolute.slice(0, -1);
            return absolute.replace(/\/?$/, '/');
        } catch (error) {
            return '';
        }
    }

    function inlineJson(value) {
        return JSON.stringify(value)
            .replace(/</g, '\\u003c')
            .replace(/\u2028/g, '\\u2028')
            .replace(/\u2029/g, '\\u2029');
    }

    function buildStubScript(videoId, proxyBase) {
        return [
            '<script>',
            '(function () {',
            'try { Object.defineProperty(document, "cookie", { get: function () { return ""; }, set: function () {}, configurable: true }); } catch (e) {}',
            'var safeStorage = { getItem: function () { return null; }, setItem: function () {}, removeItem: function () {}, clear: function () {}, key: function () { return null; }, length: 0 };',
            'try { Object.defineProperty(window, "localStorage", { get: function () { return safeStorage; }, configurable: true }); } catch (e) {}',
            'try { Object.defineProperty(window, "sessionStorage", { get: function () { return safeStorage; }, configurable: true }); } catch (e) {}',
            'try { Object.defineProperty(navigator, "userAgent", { get: function () { return ' + JSON.stringify(DESKTOP_UA) + '; }, configurable: true }); } catch (e) {}',
            '(function () { var forced = { bvid: ' + inlineJson(videoId) + ' }; var current = null; try { Object.defineProperty(window, "SEARCH_PARAM", { configurable: true, get: function () { return current; }, set: function (value) { current = Object.assign({}, value || {}, forced); } }); } catch (e) {} })();',
            'var BFD_API_PROXY = ' + inlineJson(proxyBase) + ';',
            'function bfdRewriteUrl(url) {',
            'if (!BFD_API_PROXY || typeof url !== "string") return url;',
            'var match = url.match(/^(?:[a-z][a-z0-9+.-]*:)?\\/\\/api\\.bilibili\\.com(\\/.*)?$/i);',
            'if (!match) return url;',
            'return BFD_API_PROXY.replace(/\\/$/, "") + (match[1] || "/");',
            '}',
            'var bfdOpen = XMLHttpRequest.prototype.open;',
            'XMLHttpRequest.prototype.open = function () { var args = Array.prototype.slice.call(arguments); args[1] = bfdRewriteUrl(args[1]); return bfdOpen.apply(this, args); };',
            'if (window.fetch) { var bfdFetch = window.fetch; window.fetch = function (input, init) { if (typeof input === "string") { input = bfdRewriteUrl(input); } else if (input && input.url) { var rewritten = bfdRewriteUrl(input.url); if (rewritten !== input.url) { input = new Request(rewritten, input); } } return bfdFetch.call(this, input, init); }; }',
            '})();',
            '</script>',
        ].join('');
    }

    function buildHookedHtml(html, videoId, proxyBase) {
        var output = html
            .replace(/(src|href)=(["'])\/\//g, '$1=$2https://')
            .replace(/(["'])\/\/player\.bilibili\.com/g, '$1https://player.bilibili.com');
        var headInjection = '<base href="https://player.bilibili.com/">' + buildStubScript(videoId, proxyBase);
        var headMatch = output.match(/<head[^>]*>/i);
        if (headMatch && typeof headMatch.index === 'number') {
            var at = headMatch.index + headMatch[0].length;
            output = output.slice(0, at) + headInjection + output.slice(at);
        } else {
            output = headInjection + output;
        }
        var bridgeScript = '<script>(' + bridgeMain.toString() + ')();</script>';
        var bodyClose = output.toLowerCase().lastIndexOf('</body>');
        if (bodyClose >= 0) {
            output = output.slice(0, bodyClose) + bridgeScript + output.slice(bodyClose);
        } else {
            output += bridgeScript;
        }
        return output;
    }

    function fetchPlayerHtml(videoId, setController) {
        var controller = typeof AbortController === 'function' ? new AbortController() : null;
        if (controller && setController) setController(controller);
        var timer = setTimeout(function () {
            if (controller) controller.abort();
        }, FETCH_TIMEOUT_MS);
        var options = { credentials: 'omit' };
        if (controller) options.signal = controller.signal;
        return fetch(playerUrl(videoId), options)
            .then(function (response) {
                if (!response.ok) throw new Error('HTTP ' + response.status);
                return response.text();
            })
            .then(function (html) {
                if (!html || html.indexOf('nano.createPlayer') < 0) {
                    throw new Error('unexpected Bilibili player page');
                }
                return html;
            })
            .finally(function () { clearTimeout(timer); });
    }

    function normalizeSegments(raw) {
        var list = Array.isArray(raw) ? raw : [];
        var output = [];
        for (var i = 0; i < list.length; i++) {
            var item = list[i];
            if (!item || typeof item !== 'object') continue;
            var start = Number(item.s);
            var end = Number(item.e);
            if (!isFinite(start) || !isFinite(end) || end <= start) continue;
            output.push({
                u: String(item.u || ('seg-' + i)),
                s: Math.max(0, start),
                e: end,
            });
        }
        return output;
    }

    function readEnabled() {
        try { return localStorage.getItem(STORAGE_KEY) !== '0'; } catch (error) { return true; }
    }

    function writeEnabled(enabled) {
        try { localStorage.setItem(STORAGE_KEY, enabled ? '1' : '0'); } catch (error) {}
    }

    function initPlayerSkip(shell, rawSegments) {
        if (!shell || shell.getAttribute('data-player-bound') === '1') return null;
        shell.setAttribute('data-player-bound', '1');
        var frame = shell.querySelector('[data-player-frame]');
        var toggle = shell.querySelector('[data-player-skip-toggle]');
        var statusEl = shell.querySelector('[data-player-skip-status]');
        var videoId = shell.getAttribute('data-video-id') || '';
        var proxyBase = resolveProxyBase(shell);
        var segments = normalizeSegments(rawSegments);
        var enabled = readEnabled();
        var state = 'loading';
        var ready = false;
        var skippedCount = 0;
        var disposed = false;
        var fetchController = null;
        var readyTimer = null;

        shell.setAttribute('data-player-state', state);
        shell.setAttribute('data-player-segments', String(segments.length));
        shell.setAttribute('data-player-ready', '0');
        shell.setAttribute('data-skipped', '0');
        shell.setAttribute('data-skip-enabled', enabled ? '1' : '0');

        function setStatus(text) {
            if (statusEl) statusEl.textContent = text;
        }

        function setState(next) {
            state = next;
            shell.setAttribute('data-player-state', next);
        }

        function applyToggleState() {
            if (!toggle) return;
            toggle.disabled = state === 'no-segments' || state === 'fallback';
            toggle.checked = enabled && !toggle.disabled;
            shell.setAttribute('data-skip-enabled', enabled ? '1' : '0');
        }

        function sendConfig() {
            if (state !== 'hooked' || !frame || !frame.contentWindow) return;
            try {
                frame.contentWindow.postMessage({
                    type: 'bfd-player-config',
                    enabled: enabled,
                    segments: segments,
                }, '*');
            } catch (error) {}
        }

        function refreshHookedStatus() {
            if (state !== 'hooked') return;
            if (!ready) {
                setStatus(enabled ? '播放器加载中, 跳过脚本准备就绪后生效...' : '播放器加载中...');
                return;
            }
            if (enabled) {
                setStatus(skippedCount
                    ? '自动跳过已开启 · 已跳过 ' + skippedCount + ' 个片段'
                    : '自动跳过已开启');
            } else {
                setStatus('自动跳过已关闭 · 视频有 ' + segments.length + ' 个可跳过片段');
            }
        }

        function fallback(message) {
            if (disposed || state === 'fallback') return;
            clearTimeout(readyTimer);
            if (fetchController) {
                try { fetchController.abort(); } catch (error) {}
            }
            setState('fallback');
            applyToggleState();
            setStatus(message || '跳过脚本加载失败, 已回退为普通 B 站播放器');
            if (frame) {
                frame.removeAttribute('sandbox');
                frame.removeAttribute('srcdoc');
                frame.src = playerUrl(videoId);
            }
        }

        function onMessage(event) {
            if (disposed || !frame || event.source !== frame.contentWindow) return;
            var data = event.data;
            if (!data || typeof data !== 'object') return;
            if (data.type === 'bfd-player-ready') {
                ready = true;
                shell.setAttribute('data-player-ready', '1');
                clearTimeout(readyTimer);
                sendConfig();
                refreshHookedStatus();
            } else if (data.type === 'bfd-player-status') {
                if (state !== 'hooked') return;
                if (typeof data.time === 'number' && isFinite(data.time)) {
                    shell.setAttribute('data-player-time', data.time.toFixed(2));
                }
                shell.setAttribute('data-player-paused', data.paused ? '1' : '0');
                if (!ready) {
                    ready = true;
                    shell.setAttribute('data-player-ready', '1');
                    clearTimeout(readyTimer);
                    sendConfig();
                    refreshHookedStatus();
                }
            } else if (data.type === 'bfd-player-skip') {
                if (state !== 'hooked') return;
                skippedCount += 1;
                shell.setAttribute('data-skipped', String(skippedCount));
                refreshHookedStatus();
            } else if (data.type === 'bfd-player-error') {
                if (data.message) shell.setAttribute('data-player-error', String(data.message).slice(0, 200));
            }
        }

        applyToggleState();
        window.addEventListener('message', onMessage);

        if (toggle) {
            toggle.addEventListener('change', function () {
                enabled = Boolean(toggle.checked);
                writeEnabled(enabled);
                shell.setAttribute('data-skip-enabled', enabled ? '1' : '0');
                sendConfig();
                refreshHookedStatus();
            });
        }

        function dispose() {
            disposed = true;
            clearTimeout(readyTimer);
            if (fetchController) {
                try { fetchController.abort(); } catch (error) {}
            }
            window.removeEventListener('message', onMessage);
        }

        if (!videoId || !frame) {
            fallback('视频 ID 无效, 无法加载播放器');
            return dispose;
        }
        if (!proxyBase) {
            fallback('当前环境不支持自动跳过, 已使用普通 B 站播放器');
            return dispose;
        }
        if (!segments.length) {
            setState('no-segments');
            applyToggleState();
            setStatus('当前视频没有可跳过的片段');
            frame.src = playerUrl(videoId);
            return dispose;
        }

        frame.setAttribute('sandbox', SANDBOX_TOKENS);
        frame.setAttribute('allow', 'autoplay; fullscreen; picture-in-picture');
        setStatus('正在加载播放器与跳过脚本...');
        fetchPlayerHtml(videoId, function (controller) {
            fetchController = controller;
        }).then(function (html) {
            if (disposed) return;
            setState('hooked');
            applyToggleState();
            frame.srcdoc = buildHookedHtml(html, videoId, proxyBase);
            readyTimer = setTimeout(function () {
                if (!disposed && state === 'hooked' && !ready) {
                    setStatus('播放器加载超时, 跳过脚本可能未生效');
                }
            }, READY_TIMEOUT_MS);
            frame.addEventListener('load', function () {
                sendConfig();
            });
            refreshHookedStatus();
        }).catch(function () {
            if (disposed) return;
            fallback('跳过脚本加载失败, 已回退为普通 B 站播放器');
        });

        return dispose;
    }

    function initAll() {
        if (typeof document === 'undefined') return;
        var shells = document.querySelectorAll('[data-player-shell]');
        for (var i = 0; i < shells.length; i++) {
            var shell = shells[i];
            if (shell.getAttribute('data-player-bound') === '1') continue;
            var segments = [];
            var dataEl = document.getElementById('playerSegments');
            if (dataEl) {
                try { segments = JSON.parse(dataEl.textContent || '[]'); } catch (error) { segments = []; }
            }
            initPlayerSkip(shell, segments);
        }
    }

    window.BFDPlayerSkip = { init: initPlayerSkip };

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initAll);
    } else {
        initAll();
    }
})();
