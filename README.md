# BFD Browser

BFD Browser (BiliFlashDrop Browser) 是一个基于 Django 的 Web 界面, 通过 SponsorBlock 兼容 API 按需查询小电视视频的赞助片段, 提供视频, 用户与片段 UUID 详情页. 本项目仅负责 API 查询与展示, 不维护本地数据库镜像, 运行时不需要 PostgreSQL, Redis 或统计归档服务. 页面品牌名称为"我将闪电般空降", 副标题为"我将闪电般空降 · 片段查看器".

> **服务说明**
>
> - **无内置默认 API**: 与扩展的服务器设置一致, 本站不内置默认 API, 也不提供预设服务器. 未配置 `BSB_API_BASE_URL` 时, 首次访问会先跳转到 `/settings/api/` 填写 API 地址.
> - **参考地址**: 社区维护的 BiliFlashDrop 扩展 ([BilibiliSponsorBlock/plugin](https://github.com/BilibiliSponsorBlock/plugin)) 配置中列出过主服务器 `https://bsb.prts.cc/api` 与镜像服务器 `https://bsb.mugendaimewtype.com/api`, 仅作文档参考, 站点不会自动使用或展示在设置页. 旧公开实例 `bsbsb.top` 已于 2026-12-04 停止服务.
> - **接口说明**: 团队于 2026-12-15 对社区镜像做过一次接口探测, 结果见 [API 兼容性与已知限制](#api-兼容性与已知限制); 这不是完整的线上验收, 远程接口的可用性与数据质量可能随时变化. 自动化测试仅使用 mock HTTP, 不访问真实网络.

## 目录

- [项目功能](#项目功能)
- [技术栈](#技术栈)
- [API 配置与安全说明](#api-配置与安全说明)
- [本地开发与部署](#本地开发与部署)
- [测试](#测试)
- [API 兼容性与已知限制](#api-兼容性与已知限制)
- [路由与设置模块](#路由与设置模块)
- [许可证](#许可证)

## 项目功能

- **首页**: 展示平台概览统计与快速检索入口. 概览优先尝试旧统计接口, 不可用时回退到 `communityStats`. 因 API 没有全局"最近提交片段"流, 首页不展示最近片段列表.
- **视频页**: 展示视频信息, 嵌入播放器, 分类锁定信息 (`lockCategories`) 及 `searchSegments` 分页片段表格. 支持按票数, 观看量, 类型, 操作类型, 锁定, 隐藏, 被忽略筛选; 类型与操作类型使用复选框, 单击即可多选或取消; 远程分页每页最多 10 条.
- **片段 UUID 页**: 通过 `segmentInfo` 展示片段详情, 提交者信息与所属视频的片段列表.
- **用户 ID 页**: 展示 `userInfo` / `userStats` 用户统计, 分类与操作类型分布, 以及最近提交表格 (来自 `contributionStats.recentSubmissions`, 最多 10 条, 不可用时回退到 `userInfo.lastSegmentID` + `segmentInfo` 的单条记录).
- **用户名页**: 通过 `userID` 按完整用户名精确搜索匹配的用户 (社区镜像上该接口不可用, 见下文).
- **API 设置页 (`/settings/api/`)**: 允许访客在当前浏览器中独立填写或切换 API 服务器, 无需修改服务端配置.
- **兼容统计接口**: 代理远程 `getTotalStats`, `getTopUsers`, `getTopCategoryUsers`, `getDaysSavedFormatted` (仅当远程服务器支持这些旧接口时可用).
- **主题与跳转**: 界面主题与图标跟随 [BilibiliSponsorBlock/plugin](https://github.com/BilibiliSponsorBlock/plugin) 的粉色系风格 (`#fb7299`, 浅色主题 `#e55381`), 支持一键从详情页跳转小电视视频页或播放器.

## 技术栈

- **语言与框架**: Python 3.11+ (Docker 镜像使用 Python 3.12), Django 5.1
- **WSGI 与静态文件**: Gunicorn (Linux/Docker) 或 Waitress (Windows 局域网), WhiteNoise
- **HTTP 客户端**: Python 标准库 `urllib.request` (不依赖 `requests`)
- **缓存与存储**: Django 进程内缓存 (`locmem`, 每个 worker 独立), 不使用 PostgreSQL 或 Redis

## API 配置与安全说明

所有片段, 用户与统计信息均通过当前生效的 API 基址按需发起 GET 请求获取 (附带 `Accept: application/json`, `origin` 与 `x-ext-version` 请求头). 远程返回的 404, 400, 超时或非 JSON 响应等错误在页面上会转为简短的中文提示, 不暴露 traceback.

### API 基址解析顺序

1. 浏览器 Cookie `bsb_api_base` 中保存的地址 (需站点开启 `BSB_ALLOW_CUSTOM_API_BASE` 且通过校验)
2. 站点默认地址 `BSB_API_BASE_URL` (未设置时为空)

若两者均无可用地址:

- **页面请求** (首页, 视频, UUID, 用户, 用户名) 会重定向至 `/settings/api/?setup=1&next=<原路径>`, 提示先填写 API 接口; 保存前不会发起任何远程请求.
- **兼容统计接口** (`/api/*`, `/stats/api/*`) 返回 HTTP 503 与 `{"error": "API Not Configured"}`.
- 若同时禁用了自定义地址 (`BSB_ALLOW_CUSTOM_API_BASE=false`), 设置页会提示"站点暂时无法使用", 需管理员配置 `BSB_API_BASE_URL` 或开启自定义地址.

### 环境变量

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `SECRET_KEY` | `docker` / `production` 必填; `development` 有内置开发密钥 | Django 密钥, 生产环境请使用随机长字符串 |
| `DJANGO_SECRET_KEY` | `dev-insecure-secret-key-change-me` | 仅 `development` 使用, 覆盖内置开发密钥 |
| `BSB_API_BASE_URL` | 空 | 站点默认 API 基址; 留空时首次访问需在设置页填写; 只写源站会自动补上 `/api`. 当 `BSB_ALLOW_CUSTOM_API_BASE=false` 时必填 |
| `BSB_ALLOW_CUSTOM_API_BASE` | `true` | 是否允许访客在 `/settings/api/` 自定义 API 地址; 设为 `false` 后忽略 Cookie 并禁用设置页表单. 面向不可信访客的公开部署请设为 `false` |
| `BSB_API_ORIGIN` | `BSBbrowser` | 请求头 `origin` |
| `BSB_API_EXT_VERSION` | `0.1.0` | 请求头 `x-ext-version` |
| `BSB_API_TIMEOUT_SECONDS` | `10` | 单次远程请求超时秒数 |
| `BSB_USER_CACHE_SECONDS` | `300` | `userInfo` 用户信息缓存秒数 |
| `BSB_STATS_CACHE_SECONDS` | `300` | 兼容统计接口成功响应缓存秒数 |
| `STATIC_ROOT` | `docker` 下为 `/app/staticfiles`; `production` 必填 | `collectstatic` 输出目录 |
| `DJANGO_SETTINGS_MODULE` | `SBtools.settings.development` | 可选 `development` / `docker` / `production` |
| `SECURE_SSL_REDIRECT`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE` | `docker` 下默认 `true` | 直接以 HTTP 访问容器时设为 `false` |
| `GUNICORN_BIND_PORT`, `GUNICORN_WORKERS`, `GUNICORN_THREADS`, `GUNICORN_TIMEOUT` | `8000`, `3`, `1`, `120` | 仅 `docker-entrypoint.sh` 使用 |

### 自定义 API 地址 (`/settings/api/`)

- **格式规则**:
  - 支持服务器源站 (如 `https://example.com`, 自动补全为 `https://example.com/api`) 或完整 API 基址 (如 `https://example.com/custom/api`).
  - 仅接受 `http://` 或 `https://`, 最长 2048 个字符, 自动去除首尾空白和末尾斜杠, 主机名转为小写.
  - 只允许 ASCII 字母, 数字以及 `. _ ~ : / % [ ] -`, 禁止账号密码, 查询参数, 片段标识符以及中文或 `;` `,` `"` `\` `=` 等字符 (路径中的其他字符需先百分号编码).
- **Cookie 存储**:
  - 保存后写入当前浏览器的 Cookie `bsb_api_base` (`HttpOnly`, `SameSite=Lax`, `Path=/`, 有效期一年; 仅 HTTPS 下启用 `Secure`), 不写入服务器数据库.
  - 有站点默认地址时, 点击"恢复默认"或保存相同地址会清除 Cookie; 无默认地址时按钮显示为"清除地址", 点击后清除 Cookie 并返回首次使用引导.
- **安全提示 (SSRF)**:
  - API 请求由本站服务器代为发出, 开启自定义地址后访客可指定任意目标地址 (含内网或本机地址).
  - 默认 `BSB_ALLOW_CUSTOM_API_BASE=true` 仅适合可信访客或自托管场景; **面向不可信访客的公开部署请设为 `false`** 并配置 `BSB_API_BASE_URL`, 或在网络出口增加 egress/白名单策略.
- **缓存隔离**: 页面响应携带 `Vary: Cookie`; `userInfo` 与兼容统计缓存均以生效 API 基址作为键的一部分, 不同 API 基址之间不共享缓存.

## 本地开发与部署

### 本地开发

1. 创建并激活虚拟环境 (Python 3.11+):
   ```sh
   pip install -r requirements.txt
   ```
2. 按需设置 `BSB_API_BASE_URL`, `BSB_ALLOW_CUSTOM_API_BASE` 等环境变量 (不设置时无默认 API).
3. 启动开发服务器 (无需执行 `migrate`, 也无需 PostgreSQL 或 Redis):
   ```sh
   python manage.py runserver
   ```

[`manage.py`](manage.py) 默认使用 `SBtools.settings.development`.

### 局域网部署 (Windows)

Windows 上推荐使用 Waitress 提供 WSGI 服务 (纯 Python, 无需编译), 由 WhiteNoise 托管静态文件.

1. 在仓库根目录创建虚拟环境并安装依赖 (`.venv` 已被 `.gitignore` 忽略; 如使用 `R:\bsb-venv` 可在启动时通过 `-Python` 指定):
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
2. 复制配置并填写 `SECRET_KEY` (`.env.lan` 已被 `.gitignore` 忽略, 不要提交):
   ```powershell
   Copy-Item .env.lan.example .env.lan
   ```
   `BSB_API_BASE_URL` 留空时, 每台设备首次访问需在设置页填写 API; 若希望局域网设备共用同一默认 API, 可在 `.env.lan` 中填写. `STATIC_ROOT` 留空时默认使用 `<仓库>\staticfiles`.
3. 启动服务 (支持 `-Port`, `-BindHost`, `-Python`, `-SkipCollectStatic`, 日志写入 `logs\lan.log`):
   ```powershell
   .\scripts\start-lan.ps1
   ```
4. 查看本机局域网 IP 并访问 (`http://<IP>:8001/` 或 `http://127.0.0.1:8001/`):
   ```powershell
   Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -like '192.168.*' }
   ```
5. 如其他设备无法访问, 请在**管理员** PowerShell 中放行同网段入站 TCP 8001 (若路由器开启了客户端隔离需先关闭):
   ```powershell
   New-NetFirewallRule -DisplayName 'BFD Browser LAN (TCP 8001)' `
     -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8001 `
     -RemoteAddress LocalSubnet -Profile Any
   ```

**运行提示**:

- 局域网访问为明文 HTTP, `.env.lan.example` 默认关闭 `SECURE_SSL_REDIRECT`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`; 若跨网段或暴露在不可信网络, 请在前方配置 HTTPS 反向代理并开启这三项.
- 若仅允许可信设备访问预设接口, 建议设置 `BSB_API_BASE_URL` 并设 `BSB_ALLOW_CUSTOM_API_BASE=false`.
- 启动脚本以前台方式运行; 如需开机自启, 可自行将 `scripts\start-lan.ps1` 加入 Windows 任务计划程序. 静态文件修改后重新运行脚本即可刷新 `staticfiles`.

相关文件: [`scripts/start-lan.ps1`](scripts/start-lan.ps1), [`scripts/serve_lan.py`](scripts/serve_lan.py), [`.env.lan.example`](.env.lan.example).

### Docker 部署

1. 复制 `.env.docker.example` 为 `.env.docker`, 填写 `SECRET_KEY`, 并按需调整 `BSB_API_BASE_URL` 与 `BSB_ALLOW_CUSTOM_API_BASE`.
2. 启动容器:
   ```sh
   docker compose up --build -d
   ```

**镜像说明**:

- 基于 `python:3.12-slim-bookworm`, 纯 Python 依赖, 默认使用 `SBtools.settings.docker`.
- 静态文件在构建阶段收集至 `/app/staticfiles` 并由 WhiteNoise 托管; [`docker-entrypoint.sh`](docker-entrypoint.sh) 仅启动 Gunicorn, 不执行 `migrate`.
- 仅包含单个 `web` 服务, 无数据卷, 默认将宿主机 `${WEB_PORT:-8000}` 映射到容器 `8000` 端口.
- 默认启用 HTTPS 重定向与安全 Cookie; 若直接通过 HTTP 访问映射端口, 请按 [`.env.docker.example`](.env.docker.example) 说明将 `SECURE_SSL_REDIRECT` 等开关设为 `false`.

相关文件: [`.env.docker.example`](.env.docker.example), [`docker-compose.yml`](docker-compose.yml), [`Dockerfile`](Dockerfile), [`docker-entrypoint.sh`](docker-entrypoint.sh).

### 非 Docker 部署 (systemd + Nginx)

可参考 [`docs/sbtools.service`](docs/sbtools.service) 与 [`docs/sbtools.nginx.conf`](docs/sbtools.nginx.conf):

1. 执行 `python manage.py collectstatic --noinput` 收集静态文件.
2. 由 Gunicorn 在 `127.0.0.1:5002` 提供服务, Nginx 负责 80 -> 443 跳转, 反向代理 (传递 `X-Forwarded-Proto`) 并托管 `/static/`.
3. 示例 unit 默认设置 `BSB_ALLOW_CUSTOM_API_BASE=false` 并显式配置 `BSB_API_BASE_URL` (以防公开部署引发 SSRF); 如需允许访客切换, 可在评估风险后改为 `true`. 部署前请按实际环境修改用户名, 路径, 端口, `SECRET_KEY` 与 API 配置.

## 测试

```sh
python manage.py test browser -v 2
```

测试基于 Django `SimpleTestCase`, 通过 mock HTTP 覆盖 API 客户端, 统计代理, 筛选, 分类, API 地址校验, Cookie 覆盖, 缓存隔离和页面视图, 不访问真实网络, 也不依赖数据库.

## API 兼容性与已知限制

### 社区镜像探测结果 (2026-12-15)

以下为对社区镜像 `https://bsb.mugendaimewtype.com/api` 的一次人工接口探测记录, 仅作历史参考 (主服务器 `https://bsb.prts.cc/api` 未逐一验证):

| 接口 | 社区镜像结果 | 本站用途与表现 |
| --- | --- | --- |
| `searchSegments` | 可用; 支持 `skip`, `mute`, `full`, `poi`; 传入 `chapter` 返回 400 (`Unknown actionType provided.`) | 视频页和 UUID 页的片段表格 |
| `segmentInfo` | 可用 | UUID 页片段详情 |
| `userInfo`, `userStats` | 可用 | 用户 ID 页, 片段表提交者名称与摘要 |
| `communityStats` | 可用 | 首页概览在旧统计接口不可用时的回退数据源 ("今日共省 / 今日跳过 / 今日贡献者") |
| `contributionStats` | 可用; `recentSubmissions` 返回近期提交 (最多 10 条), 另含 `topSegments` / `historicalTopSegments` 等未展示字段 | 用户 ID 页"最近提交的片段"表格 (不可用或为空时回退到 `userInfo.lastSegmentID` + `segmentInfo`) |
| `capabilities` | 可用 | 本站目前未调用 |
| `userID` | 404 | 用户名搜索页依赖它; 社区镜像上用户名搜索不可用 |
| `lockCategories` | 404 | 视频页和 UUID 页的分类锁定分组; 失败时显示 `—`, 不影响片段表格 |
| `getTotalStats`, `getDaysSavedFormatted` | 404 | 首页概览优先尝试它们, 不可用时回退 `communityStats`; 兼容统计接口返回远程 404 |
| `getTopUsers`, `getTopCategoryUsers` | 404 | 兼容统计接口返回远程 404 |

### 站点行为与接口约定

- **分页与参数映射**:
  - `searchSegments` 的 `page` 从 0 开始, 界面页码从 1 开始并在请求时自动换算; 超出范围时回退至最后一页.
  - 未选择动作类型时, 本站显式请求全部四种类型 (`skip` / `mute` / `full` / `poi`), 避免服务端默认仅返回 `skip`.
  - 动作类型不包含已被扩展 API 拒绝的 `chapter`; 分类新增 `aigc` (显示为 `AIGC 内容`).
  - 票数/观看量上下限留空或 `locked` / `hidden` / `ignored` 未选择时不发送对应参数.
- **用户与历史**:
  - 用户名搜索为精确匹配 (`userID` 的 `exact=true`).
  - 无全局最近片段接口; 用户 ID 页的 `contributionStats` 默认不传 `year` (返回当前年份), 最多显示 10 条 `recentSubmissions` 并注明非完整历史.
- **统计与错误处理**:
  - 首页概览在所有统计接口均失败时显示非阻塞提示, 搜索仍可使用.
  - 兼容统计接口仅作远程代理 (带短时缓存, 按 API 基址隔离), 失败时返回 JSON 错误 (404 -> `{"error": "Not Found"}`, 400/503 -> 简短错误摘要).
  - `getTotalStats` 支持 `countContributingUsers=true`; `getTopUsers` / `getTopCategoryUsers` 的 `sortType` 范围为 `0` 到 `4` (缺失或非法返回 400 纯文本 `Bad Request`, 未知 `category` 同理).
  - 已移除 `/stats/api/overview`, `analytics_store`, `export/`, PgBouncer 快照及数据库/Redis 依赖.

相关 API 文档参考: [SponsorBlock API Docs](https://wiki.sponsor.ajay.app/w/API_Docs), [BilibiliSponsorBlock/plugin Wiki](https://github.com/BilibiliSponsorBlock/plugin/wiki/API).

## 路由与设置模块

### 页面路由

- `/`: 首页, 平台概览与搜索入口
- `/video/<videoid>/`: 视频详情页
- `/userid/<userid>/`: 用户详情页
- `/username/<username>/`: 用户名精确搜索页
- `/uuid/<uuid>/`: 片段详情页
- `/settings/api/`: API 设置页

### 兼容统计接口

- `/api/getTotalStats`, `/stats/api/total`
- `/api/getTopUsers`, `/stats/api/top-users`
- `/api/getTopCategoryUsers`, `/stats/api/top-category-users`
- `/api/getDaysSavedFormatted`, `/stats/api/days-saved`

### 设置模块

- [`SBtools/settings/development.py`](SBtools/settings/development.py): 本地开发环境 (无数据库, 无 Redis)
- [`SBtools/settings/docker.py`](SBtools/settings/docker.py): Docker 环境 (静态文件由 WhiteNoise 提供)
- [`SBtools/settings/production.py`](SBtools/settings/production.py): 非 Docker 生产环境

## 许可证

[AGPL-3.0-or-later](https://www.gnu.org/licenses/agpl-3.0.html)
