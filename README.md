# BFD Browser 简易静态版

BFD Browser 的静态简易版: 输入一个 SponsorBlock 兼容 API 地址后, 直接在浏览器中查看视频片段, 用户和片段 UUID 信息. 使用纯静态 HTML/CSS/JS, 无需构建, 可直接部署到 GitHub Pages.

在线访问: <https://etherfun.github.io/BFD-Browser/>

## 独立仓库说明

本仓库是 BFD Browser 的**独立仓库**, 不是原项目的 GitHub fork, 不加入原项目的 fork 网络, 也不依赖原项目的 GitHub Actions 或后端. 它基于 [BSBbrowser](https://github.com/hanydd/BSBbrowser) (移植自 [SBbrowser](https://github.com/Lartza/SBbrowser)) 的界面风格, 数据与标签约定重新实现为一个仅供浏览器运行的静态页面.

完整后端版 (Django) 依赖服务器代理, 服务端默认 API, HttpOnly Cookie, 缓存和锁定分类等能力, 无法直接部署到 GitHub Pages. 本仓库只保留适合静态托管的核心浏览功能.

## 功能

- 首次使用 API 设置: 没有内置默认 API, 也没有预设服务器; 必须手动填写一个 SponsorBlock 兼容 API 地址后才会发起请求.
- 首页快速检索:
  - 视频 ID 或小电视视频链接 (自动识别 BV 号)
  - 用户名 (通过 `userID` 接口解析; 多个同名用户时显示选择列表)
  - 用户 ID
  - 片段 UUID
- 视频页:
  - 嵌入小电视播放器与视频链接
  - 按类型, 操作类型筛选 (复选框, 单击即可多选)
  - 按票数上下限, 观看上下限, 锁定/隐藏/被忽略状态筛选
  - 片段列表与上一页/下一页分页 (每页 10 条)
- 用户页: 用户统计, 分类/操作类型统计, 生效警告, 最近提交的片段列表
- 片段 UUID 页: 片段详情, 描述, User Agent, 提交者资料与视频/用户跳转
- 暗色/亮色主题切换 (默认暗色, 保存在浏览器 `localStorage`)
- 完整的加载中, 空数据, 404 和 API/网络错误提示
- 响应式布局, 适配桌面和移动端

## 首次使用

1. 打开 <https://etherfun.github.io/BFD-Browser/>. 如果尚未配置 API, 页面会跳到 API 设置页.
2. 在"服务器地址或完整 API 地址"中填写一个你信任的 SponsorBlock 兼容 API, 例如:
   - 服务器源站: `https://example.com` (会自动补上 `/api`)
   - 完整地址: `https://example.com/api` 或 `https://example.com/custom/api`
3. 点击"保存". 地址只保存在当前浏览器的 `localStorage` (`bfd_api_base`), 之后首页和检索页会直接请求这个 API.

设置页没有站点默认地址, 也不提供预设服务器; 清除浏览器站点数据或点击"清除地址"后需要重新填写.

## 静态版的限制与注意事项

- **浏览器直接请求 API**: 本站没有服务器代理. 你填写的 API 必须允许跨域请求 (返回 `Access-Control-Allow-Origin`), 否则浏览器会拦截响应并显示"无法连接 API".
- **HTTPS 页面限制**: GitHub Pages 使用 HTTPS, 因此 API 也必须是 `https://` 地址 (localhost 除外), 否则会被浏览器当作混合内容拦截.
- **仅限当前浏览器**: API 地址保存在 `localStorage`, 不是 HttpOnly Cookie; 不会在设备或用户之间同步, 也不会由服务器读取.
- **没有服务端默认 API**: 静态版没有 `BSB_API_BASE_URL` 之类的站点默认配置; 每个访客需要自行填写 API. 若希望由站点统一提供默认 API, 需要使用完整后端版或自行添加一个代理/配置注入层.
- **功能精简**: 不包含服务端 API 代理, 服务端缓存, 首页站点概览统计, 片段锁定分类 (`lockCategories`), 全量片段总数 (带筛选时) 和 `lastSegmentID` 回退等需要后端或额外请求的能力. 用户名检索直接调用 `userID`; 如果 API 不支持该接口, 可以改用用户 ID 或 UUID 检索.
- **数据与可用性**: 所有片段, 用户和统计信息来自你填写的第三方 API, 本站不保证数据的完整性, 实时性或可用性. 不同兼容服务器实现的接口范围可能不同 (例如部分服务器不支持 `userID` 或 `contributionStats`), 页面会在对应区域提示或省略.
- **不记录或上传 API 地址**: 本站代码不会把 API 地址发送到 GitHub Pages 之外的任何自有服务器; 唯一的跨域请求就是你填写的 API 本身.

## 本地预览

仓库无需构建, 也不依赖 npm 包. 在仓库根目录运行任意静态文件服务器即可:

```powershell
python -m http.server 8000
```

然后打开 <http://127.0.0.1:8000/>. 不要直接双击 `index.html` 以 `file://` 打开, 某些浏览器会拦截跨域 `fetch` 请求; 请使用本地 HTTP 服务.

## 项目结构

| 文件 | 说明 |
| --- | --- |
| `index.html` | 页面外壳, 顶部导航, 页脚, 主题初始化 |
| `styles.css` | 自包含的亮色/暗色主题与响应式样式 |
| `app.js` | 原生 JavaScript: 哈希路由, API 客户端, 所有页面渲染 |
| `logo.png` | 站点图标 |
| `404.html` | GitHub Pages 404 回退页 |
| `COPYING` | AGPL-3.0-or-later 许可证原文 |
| `.nojekyll` | 告诉 GitHub Pages 跳过 Jekyll 处理 |

## 技术说明

- 使用哈希路由 (`#/`, `#/video/<BV>`, `#/user/<id>`, `#/uuid/<uuid>`, `#/settings`), 因此不需要服务器重写规则, 也适合部署在仓库子路径下.
- API 参数规则与完整版一致:
  - 数组参数序列化为 JSON 字符串, 例如 `actionTypes=["skip","mute","full","poi"]`
  - 布尔值使用 `true` / `false`
  - 空值省略
  - `searchSegments` 的 `page` 从 0 开始
- 未筛选时显式发送四种操作类型, 因为服务端默认只返回 `skip`.
- 不设置自定义 `Origin` / `User-Agent` 等浏览器禁止脚本设置的请求头; 请求只带 `Accept: application/json`.
- 所有 API 返回内容在插入页面前都会进行 HTML 转义.
- 不收集访问统计, 不加载第三方字体或 CDN 脚本.

## 致谢与许可证

- 本项目基于 [BSBbrowser](https://github.com/hanydd/BSBbrowser) (移植自 [SBbrowser](https://github.com/Lartza/SBbrowser)), 遵循 AGPL-3.0-or-later 许可证, 见 [COPYING](COPYING).
- 数据来自 [我将闪电般空降 (BiliFlashDrop) / BilibiliSponsorBlock](https://github.com/BilibiliSponsorBlock/plugin), 使用 [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) 协议.
- BFD Browser 简易静态版是非官方项目, 与上述项目的维护者没有隶属或背书关系.
