# BFD Browser

基于 Django 的 SponsorBlock 兼容 API Web 查询界面, 用于查询小电视视频赞助片段, 用户统计与片段 UUID 详情. 纯 API 按需查询, 无本地数据库, 不依赖 PostgreSQL 或 Redis.

> **提示**: 本站不内置默认 API, 首次访问会跳转 `/settings/api/` 要求填写兼容 API 地址 (或通过 `BSB_API_BASE_URL` 统一配置). 社区扩展 [BilibiliSponsorBlock/plugin](https://github.com/BilibiliSponsorBlock/plugin) 文档曾列出 `https://bsb.prts.cc/api` 与镜像 `https://bsb.mugendaimewtype.com/api` (仅供参考, 站点不会自动使用); 旧实例 `bsbsb.top` 已于 2026-12-04 停止服务.

## 功能与技术栈

- **页面**: 首页 (概览统计与检索), 视频页 (播放器, 锁定分类, 多条件筛选与分页), 片段 UUID 页, 用户 ID 页 (统计, 分布与最多 10 条最近提交), 用户名精确搜索页, API 设置页 (`/settings/api/`).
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
| `BSB_API_TIMEOUT_SECONDS` | `10` | 远程请求超时秒数 |
| `BSB_USER_CACHE_SECONDS` / `BSB_STATS_CACHE_SECONDS` | `300` / `300` | `userInfo` 与兼容统计接口缓存秒数 (按 API 基址隔离) |
| `STATIC_ROOT` | `docker` 下 `/app/staticfiles` | `collectstatic` 输出目录 (`production` 必填) |
| `DJANGO_SETTINGS_MODULE` | `SBtools.settings.development` | 可选 `development` / `docker` / `production` |
| `SECURE_SSL_REDIRECT`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE` | `docker` 下 `true` | HTTP 访问时设为 `false` |

> `/settings/api/` 仅接受 `http://` 或 `https://`, 最长 2048 个 ASCII 安全字符, 禁止账号密码, 查询参数与片段. 保存仅写入当前浏览器 HttpOnly Cookie.

## 测试

```sh
python manage.py test browser -v 2
```

基于 Django `SimpleTestCase` 与 mock HTTP, 不访问真实网络, 不依赖数据库.

## API 兼容性与已知限制

以下为 2026-12-15 对社区镜像 `https://bsb.mugendaimewtype.com/api` 的一次探测记录 (仅供参考):

| 接口 | 结果 | 说明 |
| --- | --- | --- |
| `searchSegments`, `segmentInfo`, `userInfo`, `userStats`, `communityStats`, `contributionStats` | 可用 | 支撑视频, UUID, 用户页与首页概览回退 |
| `userID`, `lockCategories`, `getTotalStats`, `getDaysSavedFormatted`, `getTopUsers`, `getTopCategoryUsers` | 404 | 用户名搜索不可用; 锁定分组为空; 兼容统计接口返回远程 404 |

- `searchSegments` 服务端页码从 0 开始 (界面从 1 开始自动换算); 未选动作类型时显式请求 `skip` / `mute` / `full` / `poi` (不含已被拒绝的 `chapter`); 分类新增 `aigc` (`AIGC 内容`).
- 无全局最近片段接口; 用户 ID 页展示 `contributionStats.recentSubmissions` (最多 10 条, 不可用时回退单条 `lastSegmentID`).

## 路由

- 页面: `/`, `/video/<videoid>/`, `/userid/<userid>/`, `/username/<username>/`, `/uuid/<uuid>/`, `/settings/api/`
- 兼容统计: `/api/getTotalStats`, `/api/getTopUsers`, `/api/getTopCategoryUsers`, `/api/getDaysSavedFormatted` (及 `/stats/api/*` 别名)

## 许可证

[AGPL-3.0-or-later](https://www.gnu.org/licenses/agpl-3.0.html)
