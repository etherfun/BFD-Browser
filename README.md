# BFD Browser

基于 Django 的 SponsorBlock 兼容 API Web 查询界面, 用于查询B站视频赞助片段, 用户统计与片段 UUID 详情. 纯 API 按需查询, 无本地数据库, 不依赖 PostgreSQL 或 Redis.

## 功能与技术栈

- **页面**: 首页 (概览统计与检索; 贡献排行榜支持按提交片段/跳过次数/节省时间排序, 按片段类型筛选与分页), 视频页 (播放器与实验性自动跳过, 锁定分类, 多条件筛选与分页), 片段 UUID 页, 用户 ID 页 (统计, 今日增量与好评统计, 分布, 贡献前 10 片段, 提交日历, 近 7 日分类贡献, 近 90 天收获趋势与最多 10 条最近提交), 用户名精确搜索页, API 设置页 (`/settings/api/`).
- **实验性自动跳过**: 视频页与片段 UUID 页通过 CORS 获取 B 站外链播放器页面, 注入桥接脚本后放入沙箱 iframe (opaque origin, 无法访问本站 DOM/存储), 按 `skipSegments` 中生效的跳过片段自动 `seek` 到片段结尾; 页面下方可关闭. 因 B 站播放器 API 只允许 `player.bilibili.com` 来源, 完整版通过 `/__bili_api__/<path>` 代理其 API 请求 (仅允许 `x/` 与 `bapis/` 路径, GET). 静态 Pages 无服务端代理, 仍使用普通跨域播放器.
- **用户贡献**: 用户 ID 页读取 `contributionStats`, 在用户统计中补充今日增量与好评/跳过片段使用情况, 并展示累计与近 7 日片段排行 (按跳过次数或节省时长排序, 支持 `?rankRange=lifetime|week&rankSort=bySkips|bySavedMs`), 年度提交日历 (悬停提示与点击查看每日提交/跳过/节省), 近期分类贡献与近 90 天收获趋势. `contributionStats` 不可用或仅返回基础字段时自动降级为旧版布局与 `lastSegment` 回退.
- **数据来源**: 首页平台概览、今日数据、分类分布与近 7 日趋势来自新上游 `overview` (对应 `/community`), 贡献排行榜来自 `leaderboard` (对应 `/rank`); 旧版 `getTotalStats`, `getDaysSavedFormatted` 与 `communityStats` 仅作兼容回退.
- **兼容接口**: 代理 `getTotalStats`, `getTopUsers`, `getTopCategoryUsers`, `getDaysSavedFormatted`.
- **技术栈**: Python 3.11+ (Docker 为 3.12), Django 5.1, Waitress / Gunicorn, WhiteNoise, 标准库 `urllib.request`, 进程内 `locmem` 缓存.

## 快速开始

### 本地开发

```sh
pip install -r requirements.txt
python manage.py runserver
```

无需执行 `migrate`. 默认使用 `SBtools.settings.development`.

### 局域网部署 (Windows)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.lan.example .env.lan   # 填写 SECRET_KEY, 可选 BSB_API_BASE_URL
.\scripts\start-lan.ps1              # 默认监听 0.0.0.0:8001, 日志在 logs\lan.log
```

如需其他设备访问, 在管理员 PowerShell 中放行同网段入站 TCP 8001:

```powershell
New-NetFirewallRule -DisplayName 'BFD Browser LAN (TCP 8001)' -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8001 -RemoteAddress LocalSubnet -Profile Any
```

相关文件: [`scripts/start-lan.ps1`](scripts/start-lan.ps1), [`scripts/serve_lan.py`](scripts/serve_lan.py), [`.env.lan.example`](.env.lan.example).

### Docker 部署

```sh
cp .env.docker.example .env.docker    # 填写 SECRET_KEY, 按需调整 API 与安全开关
docker compose up --build -d
```

镜像默认开启 `SECURE_SSL_REDIRECT` 与安全 Cookie; 若直接以 HTTP 访问映射端口 (`${WEB_PORT:-8000}`), 请按 [`.env.docker.example`](.env.docker.example) 说明将相关开关设为 `false`.

相关文件: [`.env.docker.example`](.env.docker.example), [`docker-compose.yml`](docker-compose.yml), [`Dockerfile`](Dockerfile), [`docker-entrypoint.sh`](docker-entrypoint.sh).

### 非 Docker 部署 (systemd + Nginx)

参考 [`docs/sbtools.service`](docs/sbtools.service) 与 [`docs/sbtools.nginx.conf`](docs/sbtools.nginx.conf): 执行 `python manage.py collectstatic --noinput` 后由 Gunicorn 监听 `127.0.0.1:5002`, Nginx 反向代理并托管 `/static/`.

## 环境变量

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `SECRET_KEY` | `docker` / `production` 必填 | Django 密钥 (开发模式可用 `DJANGO_SECRET_KEY` 覆盖) |
| `BSB_API_BASE_URL` | 空 | 站点默认 API 基址 (只写源站自动补 `/api`); 禁用自定义地址时必填 |
| `BSB_ALLOW_CUSTOM_API_BASE` | `true` | 是否允许访客通过 Cookie `bsb_api_base` 自定义 API; **公开部署建议设为 `false` 防 SSRF** |
| `BSB_API_ORIGIN` / `BSB_API_EXT_VERSION` | `BSBbrowser` / `0.1.0` | 请求头 `origin` 与 `x-ext-version` |
| `BSB_API_TIMEOUT_SECONDS` | `10` | 远程请求与播放器 API 代理超时秒数 |
| `BSB_USER_CACHE_SECONDS` / `BSB_STATS_CACHE_SECONDS` | `300` / `300` | `userInfo` 与兼容统计接口缓存秒数 (按 API 基址隔离) |
| `STATIC_ROOT` | `docker` 下 `/app/staticfiles` | `collectstatic` 输出目录 (`production` 必填) |
| `DJANGO_SETTINGS_MODULE` | `SBtools.settings.development` | 可选 `development` / `docker` / `production` |
| `SECURE_SSL_REDIRECT`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE` | `docker` 下 `true` | HTTP 访问时设为 `false` |

> `/settings/api/` 仅接受 `http://` 或 `https://`, 最长 2048 个 ASCII 安全字符, 禁止账号密码, 查询参数与片段. 保存仅写入当前浏览器 HttpOnly Cookie.

> 实验性播放器代理 `/__bili_api__/<path>` 仅允许 `x/` 与 `bapis/` 路径的 GET 请求, 上游固定为 `https://api.bilibili.com`; 不转发客户端 Cookie, 仅对沙箱 iframe 的 opaque origin (`Origin: null`) 返回 CORS 凭据头, 其他跨域来源不返回 `Access-Control-Allow-Origin`.

## 路由

- 页面: `/`, `/video/<videoid>/`, `/userid/<userid>/`, `/username/<username>/`, `/uuid/<uuid>/`, `/settings/api/`
- 兼容统计: `/api/getTotalStats`, `/api/getTopUsers`, `/api/getTopCategoryUsers`, `/api/getDaysSavedFormatted` (及 `/stats/api/*` 别名)
- 实验性播放器代理: `/__bili_api__/<path>` (仅 `x/` 与 `bapis/` GET, 供沙箱 iframe 内 B 站播放器调用其 API)

## 许可证

[AGPL-3.0-or-later](https://www.gnu.org/licenses/agpl-3.0.html)
