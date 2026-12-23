# BFD Browser (GitHub Pages 站点)

本分支 (`gh-pages`) 是 [BFD Browser](https://github.com/etherfun/BFD-Browser) 的纯静态 GitHub Pages 版本, 无需构建, 界面与交互和 `main` 分支 (完整 Django 版) 保持一致.

在线访问: <https://etherfun.github.io/BFD-Browser/>

## 首次使用与限制

1. 打开站点后若未配置 API, 会自动跳转 `#/settings` 设置页.
2. 填写你信任的 SponsorBlock 兼容 API 地址 (如 `https://example.com` 会自动补 `/api`, 或填写完整基址 `https://example.com/api`) 并保存.
3. 地址仅保存在当前浏览器的 `localStorage` (`bfd_api_base`), 不上传到任何自有服务器.

与完整后端版的差异:

- **纯浏览器直连 (CORS & HTTPS)**: 无服务器代理, 所填 API 必须支持跨域 (`Access-Control-Allow-Origin`) 且为 `https://` 地址 (`localhost` 除外).
- **无服务端默认 API**: 无内置或预设服务器, 每位访客需自行填写.
- **无持久服务端缓存**: 仅在当前会话内存中缓存 `userInfo` 用于用户名解析; 兼容接口可用性取决于所选第三方 API.
- **播放器自动跳过不可用**: 视频页与 UUID 页的播放器下方保留"实验性自动跳过"状态栏, 但开关为禁用状态. B 站播放器 API 只允许 `https://player.bilibili.com` 来源的跨域请求, 自动跳过需要完整版 Django 服务端的 `/__bili_api__/` 代理转发这些 API 请求; 静态页没有服务端代理, 因此仍使用普通的跨域 B 站播放器.

## 本地预览与部署

本地预览 (需通过 HTTP 服务访问, 勿直接用 `file://` 打开):

```sh
python -m http.server 8000
```

GitHub Pages 发布源为 `gh-pages` 分支根目录 (`/`), 推送本分支即可自动重新构建. 站点使用哈希路由 (`#/`, `#/video/<BV>`, `#/user/<id>`, `#/username/<name>`, `#/uuid/<uuid>`, `#/settings`), 无需服务器重写规则.

## 文件说明

- `index.html`, `styles.css`, `app.js`, `logo.png`: 页面外壳, 样式与原生 JS 应用 (含路由, API 请求与渲染; `aigc` 组键自动映射为 4 个 API 子类别; 用户页消费 `contributionStats` 展示贡献概览, 贡献前 10 片段, 提交日历, 近期分类贡献与近 90 天收获趋势, 接口不可用时降级为旧版布局)
- `404.html`: GitHub Pages 404 回退页 (使用 `/BFD-Browser/` 路径前缀, 改名或绑定自定义域名时需同步调整)
- `vendor/`: 本地托管的 Bootstrap Dark 5 样式与主题脚本
- `.nojekyll`, `COPYING`: 跳过 Jekyll 处理与 AGPL-3.0-or-later 许可证

## 致谢与许可证

基于 [BSBbrowser](https://github.com/hanydd/BSBbrowser) (移植自 [SBbrowser](https://github.com/Lartza/SBbrowser)), 采用 [AGPL-3.0-or-later](COPYING) 协议; 数据来自 [BiliFlashDrop](https://github.com/BilibiliSponsorBlock/plugin) ([CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/)).
