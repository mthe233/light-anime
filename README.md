# light-anime

从 [open-ani/animeko](https://github.com/open-ani/animeko) 的设计目标精简而来的轻量追番客户端。只保留**搜索**与**观看**两个功能，观看历史持久化到本地文件。

零第三方依赖、零构建步骤、零账号体系。Python 3 标准库 + 原生 HTML/CSS/JS。

## 运行

```bash
python app.py          # 默认 http://127.0.0.1:8765
python app.py 9000     # 指定端口
```

Windows 也可以双击 `run.bat`。浏览器打开提示的地址即可。Python 3.9+ 可用。

环境变量：`PORT`、`HOST`、`VERBOSE=1`（输出请求日志）。

## 保留与移除

| 项 | 处理 |
| --- | --- |
| 账号登录 / 注册 / 用户中心 / OAuth / Token / Session | 全部移除，无 cookie、无鉴权、无用户表 |
| Kotlin Multiplatform / Compose / Gradle 90 个模块 | 全部移除，无构建系统 |
| 第三方依赖（Ktor、Koin、Room、KSP、JCEF、ExoPlayer、libtorrent…） | 全部移除，仅用 Python 标准库 |
| 界面动效 | 全部移除，CSS 无 `transition`/`animation`，JS 无动画循环、无骨架屏、无 loading 转圈 |
| 元数据搜索 | 启动时把 `data/catalog.json` 载入内存建检索串，搜索纯内存计算 |
| 观看 | 原生 `<video>` + HTTP Range 分片，拖动进度条不重新下载 |
| 观看历史 | `data/history.json`，启动时读入内存，写入用临时文件 + 原子替换 |

## 使用

1. 搜索框输入番剧名、日文原名、标签或年份，结果点击进详情。
2. 详情里选集数，再选播放源。
3. 播放源两种来源：
   - 把视频文件放进 `media/` 目录（支持 mp4/mkv/webm/m4v/mov/avi/ts/m3u8），刷新页面即可出现；
   - 或粘贴 http(s) 视频直链。
4. 播放进度每 5 秒上报一次，暂停、播完、离开页面时立即上报。历史页可续播或删除。

应用不内置、不索引、不提供任何视频资源，也不存储视频数据。元数据为本地公开描述性信息。

## 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 启动耗时、条目数、历史数、媒体数 |
| GET | `/api/search?q=&limit=` | 搜索，返回服务端耗时 |
| GET | `/api/subjects/<id>?offset=&limit=` | 详情与分页剧集 |
| GET | `/api/media` | `media/` 下视频文件名 |
| GET | `/media/<name>` | 视频流，支持 `Range` |
| GET | `/api/history` | 全部历史，按更新时间倒序 |
| POST | `/api/history` | 新增/更新一条观看记录 |
| DELETE | `/api/history/<key>` | 删除一条 |

历史记录字段：

```json
{
  "key": "8:7:https://example.com/v.mp4",
  "subject_id": 8,
  "title": "命运石之门",
  "ep": 7,
  "source": "https://example.com/v.mp4",
  "source_label": "https://example.com/v.mp4",
  "position": 612.25,
  "duration": 1440.0,
  "updated_at": 1798616249.79
}
```

## 实测性能

在本机 Python 3.13 / Windows 上：

| 指标 | 结果 |
| --- | --- |
| 冷启动（载入 70 条目 + 历史 + 建索引） | 2.2 – 17.7 ms |
| 单次搜索 | 0.10 – 0.40 ms |
| 首页 + JS + CSS 总量 | 15.5 KB |
| 运行时依赖 | 0 个第三方包 |
| Range 请求 | 206 + `Content-Range`，支持任意偏移 |

历史文件损坏时不会阻塞启动（跳过并继续），写入用 `os.replace` 保证不会写出半截文件。

## 已验证项

- 后端：`api/health`、搜索（含耗时）、详情分页、媒体列表、静态资源、历史增删改查。
- 播放：`Range: bytes=100-199` 返回 `206` 与 `Content-Range: bytes 100-199/2048`。
- 持久化：写入历史 → 停进程 → 重启 → 历史记录完整保留。
- 前端：真实执行 `app.js`，跑通搜索渲染 → 详情 → 选集选源 → 播放地址 → 历史上报 → 历史列表渲染。
- 安全：路径穿越、非法 JSON、非法集数、未知路由分别返回 400/400/400/404；用户输入统一 HTML 转义。
- 精简：全仓无 `animation`/`transition`/`requestAnimationFrame`，无 `login`/`register`/`password`/`token`/`session`/`oauth` 相关代码。

## 目录

```
light-anime/
├── app.py              # HTTP 服务、路由、历史持久化、Range 视频流
├── data/
│   ├── catalog.json    # 本地元数据（70 部）
│   └── history.json    # 运行时生成，已 gitignore
├── web/
│   ├── index.html
│   ├── app.js
│   └── style.css
├── media/              # 放自己的视频文件
├── run.bat
└── README.md
```
