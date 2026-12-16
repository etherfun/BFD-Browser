# BFD Browser (GitHub Pages 站点)

本分支 (`gh-pages`) 是 BFD Browser 的 GitHub Pages 站点源码: 使用纯静态 HTML/CSS/JS 实现, 无需构建, 界面, 文案与交互与完整版保持一致.

在线访问: <https://etherfun.github.io/BFD-Browser/>

## 仓库与分支结构

- `main`: 完整 BFD Browser (Django) 应用源码.
- `gh-pages`: 本分支, GitHub Pages 站点源码 (纯静态文件, 位于分支根目录).

[etherfun/BFD-Browser](https://github.com/etherfun/BFD-Browser) 是 [hanydd/BSBbrowser](https://github.com/hanydd/BSBbrowser) 的 GitHub fork. 完整后端版依赖服务器代理, 服务端默认 API, HttpOnly Cookie 和缓存等能力, 无法直接部署到 GitHub Pages; `gh-pages` 分支把页面与数据请求整体搬到浏览器中运行, 使站点可以托管在 GitHub Pages 上. 站点基于原版 [BSBbrowser](https://github.com/hanydd/BSBbrowser) (移植自 [SBbrowser](https://github.com/Lartza/SBbrowser)) 的界面风格与页面结构, 使用原版的 Bootstrap Nightshade 主题, BFD 主题样式和页面模板样式, 以浏览器端 JavaScript 重新实现数据获取与页面渲染.

## 功能

- 首次使用 API 设置: 没有内置默认 API, 也没有预设服务器; 必须手动填写一个 SponsorBlock 兼容 API 地址后才会发起请求.
- 首页:
  - 快速检索: 视频 ID 或小电视视频链接 (自动识别 BV 号), 用户名, 用户 ID, 片段 UUID.
  - 平台概览: 读取 `getTotalStats` 与 `getDaysSavedFormatted`; 两者不可用时回退到 `communityStats` (今日共省 / 今日跳过 / 今日贡献者).
  - 使用指南.
- 视频页:
  - 嵌入小电视播放器, 视频信息与锁定分类信息 (`lockCategories`).
  - 按类型, 操作类型筛选 (复选框, 单击即可多选).
  - 按票数上下限, 观看上下限, 锁定/隐藏/被忽略状态筛选.
  - 片段列表 (12 列, 含 UUID 复制与用户名复制) 与上一页/下一页分页 (每页 10 条).
  - 筛选条件与页码保存在地址哈希查询中, 可以直接分享或刷新恢复.
- 用户名页: 通过 `userID` 接口解析同名用户, 展示匹配用户卡片 (总提交, 总跳过数, 节省时间).
- 用户页: 用户统计, 分类/操作类型统计, 生效警告, 最近提交的片段列表; 无最近提交时回退到 `lastSegmentID`.
- 片段 UUID 页: 片段信息, 描述, User Agent, 视频信息, 提交者资料, 同视频片段列表.
- 设置页: 当前 API 地址, 默认地址/自定义状态/自定义地址, 地址输入与保存/清除, 说明与安全提示; 首次使用提示.
- 暗色/亮色主题切换 (默认暗色, 与原版一致使用 `bs.prefers-color-scheme` 持久化).
- 完整的加载中, 空数据, 404 和 API/网络错误页面, 文案与错误卡片样式与原版一致.
- 响应式布局, 适配桌面和移动端.

## 首次使用

1. 打开 <https://etherfun.github.io/BFD-Browser/>. 如果尚未配置 API, 页面会跳到 API 设置页.
2. 在"服务器地址或完整 API 地址"中填写一个你信任的 SponsorBlock 兼容 API, 例如:
   - 服务器源站: `https://example.com` (会自动补上 `/api`)
   - 完整地址: `https://example.com/api` 或 `https://example.com/custom/api`
3. 点击"保存". 地址只保存在当前浏览器的 `localStorage` (`bfd_api_base`), 之后首页和检索页会直接请求这个 API.

设置页没有站点默认地址, 也不提供预设服务器; 清除浏览器站点数据或点击"清除地址"后需要重新填写.

## 与完整后端版的差异

界面与主要浏览功能保持一致, 数据请求方式有所不同:

- **浏览器直接请求 API**: 本站没有服务器代理. 你填写的 API 必须允许跨域请求 (返回 `Access-Control-Allow-Origin`), 否则浏览器会拦截响应并显示错误页 (`请求出错 (503)`).
- **HTTPS 页面限制**: GitHub Pages 使用 HTTPS, 因此 API 也必须是 `https://` 地址 (localhost 除外), 否则会被浏览器当作混合内容拦截.
- **仅限当前浏览器**: API 地址保存在 `localStorage`, 不是 HttpOnly Cookie; 不会在设备或用户之间同步, 也不会由服务器读取.
- **没有服务端默认 API**: 没有 `BSB_API_BASE_URL` 之类的站点默认配置; 每个访客需要自行填写 API. 若希望由站点统一提供默认 API, 需要使用完整后端版或自行添加一个代理/配置注入层.
- **无服务端缓存**: 用户名, 用户资料和片段数据直接来自 API; 页面内只在本次会话缓存 `userInfo` 结果, 用于表格用户名解析与用户卡片.
- **数据与可用性**: 所有片段, 用户和统计信息来自你填写的第三方 API, 本站不保证数据的完整性, 实时性或可用性. 不同兼容服务器实现的接口范围可能不同 (例如部分服务器不支持 `userID`, `contributionStats` 或 `lockCategories`), 页面会在对应区域提示, 回退或省略.
- **不记录或上传 API 地址**: 本站代码不会把 API 地址发送到 GitHub Pages 之外的任何自有服务器; 唯一的跨域请求就是你填写的 API 本身, 播放器由小电视提供.

## 本地预览

站点无需构建, 也不依赖 npm 包. 检出 `gh-pages` 分支后, 在根目录运行任意静态文件服务器即可:

```powershell
python -m http.server 8000
```

然后打开 <http://127.0.0.1:8000/>. 不要直接双击 `index.html` 以 `file://` 打开, 某些浏览器会拦截跨域 `fetch` 请求; 请使用本地 HTTP 服务.

## 部署

- GitHub Pages 的发布源设置为 `gh-pages` 分支的根目录 (`/`), 站点地址为 <https://etherfun.github.io/BFD-Browser/>.
- 修改 `gh-pages` 分支并推送后, GitHub Pages 会自动重新构建. `main` 分支是完整 Django 应用, 不会触发 Pages 构建.
- 站点使用哈希路由, 不需要额外的服务器重写规则.

## 项目结构

| 文件 | 说明 |
| --- | --- |
| `index.html` | 页面外壳, 顶部导航, SVG 图标, 页脚 |
| `styles.css` | 来自原版的共享主题, 页面样式与少量路由辅助样式 |
| `app.js` | 原生 JavaScript: 哈希路由, API 客户端, 所有页面渲染 |
| `vendor/bootstrap-nightshade.min.css` | Bootstrap Nightshade 主题 (原版使用的样式表) |
| `vendor/darkmode.min.js` | Bootstrap Dark 5 的暗色/亮色模式脚本 (原版使用) |
| `vendor/bootstrap-dark-5.LICENSE.md` | Bootstrap Dark 5 的 MIT 许可证 |
| `logo.png` | 站点图标 |
| `404.html` | GitHub Pages 404 回退页 (原版风格错误卡片) |
| `COPYING` | AGPL-3.0-or-later 许可证原文 |
| `.nojekyll` | 告诉 GitHub Pages 跳过 Jekyll 处理 |

`404.html` 使用 `/BFD-Browser/` 绝对路径引用资源; 如果仓库改名或绑定自定义域名, 需要同步修改 `404.html` 中的路径.

## 技术说明

- 使用哈希路由 (`#/`, `#/video/<BV>`, `#/user/<id>`, `#/username/<name>`, `#/uuid/<uuid>`, `#/settings`), 因此不需要服务器重写规则, 也适合部署在仓库子路径下.
- 筛选与分页参数同步到哈希查询, 例如 `#/video/BV1xx411c7mD?category=sponsor&actionType=skip&page=2`; 只使用 `pushState`/`replaceState` 更新, 不整页刷新.
- API 参数规则与完整版一致:
  - 数组参数序列化为 JSON 字符串, 例如 `actionTypes=["skip","mute","full","poi"]`
  - 布尔值使用 `true` / `false`
  - 空值省略
  - `searchSegments` 的 `page` 从 0 开始
- 未筛选时显式发送四种操作类型, 因为服务端默认只返回 `skip`.
- 未筛选时使用 `searchSegments` 返回的总数作为"提交数量"; 有筛选时额外请求一次未筛选查询, 以保持"提交数量"和"当前筛选"两个统计口径与原版一致.
- AIGC 分类按服务端实际键名处理: 服务端使用 `aigc_voiceover`, `aigc_script`, `aigc_video`, `aigc_overall` 四个子类别, 不接受组键 `aigc`. 界面中这些键统一显示为"AIGC 内容", 用户分类统计会合并为一行; 筛选"AIGC 内容"时向 API 发送全部四个子类别.
- 表格中的用户名来自并行的 `userInfo` 查询: 只有自定义用户名才会显示, 否则显示 `—`, 与原版一致; 查询失败时降级为空.
- 不设置自定义 `Origin` / `User-Agent` 等浏览器禁止脚本设置的请求头; 请求只带 `Accept: application/json`.
- 所有 API 返回内容在插入页面前都会进行 HTML 转义.
- 不收集访问统计, 不加载第三方字体或 CDN 脚本; 主题样式与脚本均随仓库本地提供; 外部请求只有你填写的 API, 小电视播放器以及页面上的外链.

## 致谢与许可证

- 本项目基于 [BSBbrowser](https://github.com/hanydd/BSBbrowser) (移植自 [SBbrowser](https://github.com/Lartza/SBbrowser)), 遵循 AGPL-3.0-or-later 许可证, 见 [COPYING](COPYING).
- 数据来自 [我将闪电般空降 (BiliFlashDrop) / BilibiliSponsorBlock](https://github.com/BilibiliSponsorBlock/plugin), 使用 [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) 协议.
- 主题样式与暗色模式脚本来自 [Bootstrap Dark 5](https://github.com/vinorodrigues/bootstrap-dark-5) (MIT) 与 Bootstrap (MIT), 许可证见 `vendor/`.
- BFD Browser GitHub Pages 版本是非官方项目, 与上述项目的维护者没有隶属或背书关系.
