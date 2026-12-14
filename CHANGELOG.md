# CHANGELOG

## v0.3.1（2026-12-14）

- 兼容 qBittorrent EE 5.3 添加下载任务时返回的 JSON 计数。
- TMM 使用空命令检查连接，HTTP 500 不再判为正常。
- 将指定目录扫描、新增条目刮削和重命名合并为一次请求。两个容器挂载路径不同时，请把 `anime_tracker.tmm.anime_root` 设置为 TMM 容器内的番剧根目录。
- 下载监控通过对应集数的 NFO 和视频大小复核刮削结果。若 TMM 不生成分集 NFO，记录会保持待确认状态。

## v0.3（2026-12-14）

- 兼容 qBittorrent EE 5.3 登录成功返回 HTTP 204 的情况。
- 修复 Bangumi 图片字段为空时整个季度列表为空的问题。
- 首次启动自动创建日志目录，容器健康检查读取追番列表，避免反复登录 qBittorrent。
- 默认关闭做种达标后的自动删除。仅显式设置 anime_tracker.seeding.auto_cleanup 为 true 时开启。旧的目录检查无法保证对应剧集已归档。

## v0.2（2026-08-04）

> 版本号统一为 **0.2**（本地 / GitHub / Docker 镜像保持一致）
> 内容以最新代码为准

### 新增功能（对齐 User / Tech / Frontend Design）

- 数据库：anime_tracking 新增 `start_episode` / `backfill_done` / `rss_url` / `plex_key`（自动迁移）；新增 `settings`（Web 设置）与 `diagnostic_log`（诊断记录）表
- 季中部署补档：`POST /api/tracking/{id}/backfill` + 每小时搜索自动按 `start_episode` 补齐缺失集，完成后自动标记
- Plex 集成：`src/plex_client.py`（身份 / 媒体库 / 条目 / 刷新 / 每日同步缺集检测），接口 `/api/plex/libraries`、`/api/plex/sync`，每日 03:30 定时同步
- RSS 下载：`src/dmhy_rss.py` 拉取解析，每小时搜索改为 RSS 优先、网页搜索兜底
- 系统诊断：`src/diagnostic.py` 五类测试（网络 / 文件 / 数据库 / 接口 / 配置），接口 `/api/diagnostic/run`、`/api/diagnostic/result`，每日 03:30 自检
- Web 设置：`/api/config` 读写（下载路径 / Plex / RSS / 做种阈值 / 磁盘阈值 / 字幕组 / 分辨率），保存前自动测试连接
- 做种管理：支持「忽略清理」白名单（`/api/seed/ignore`），删除前校验 Anime 目录已有副本（防误删）
- 磁盘空间检测：低于阈值（默认 20GB）暂停下载并预警
- 归档回退：`POST /api/tracking/{id}/restore`（archived → ongoing）
- Web 前端：`web/` 静态页面（Dashboard / 选番 / 追番 / 缺集确认 / 手动搜索 / 做种 / 设置 / 诊断），FastAPI 自动挂载
- qBittorrent：支持 qB 5.x Bearer API Key 认证（`QB_API_KEY`）
- 工具：`scripts/api_check.py` API 可用性检测（只读，读取 `.env`），测试 compose：`docker-compose.test.yml`

### 修复

- 动漫花园搜索解析兼容改版（`id="topic_list"` 移到 table、标题 / 磁力 / 大小列结构变化）
- Bangumi API 地址：`api.bangumi.tv` → `api.bgm.tv`
- `api.bgm.tv` 301 重定向：httpx 客户端开启 `follow_redirects=True`
- 模块级 `config.resolution` 属性访问异常
- Plex 条目枚举类型参数改为数字（show=2）
- 做种清理默认时长统一为 24 小时（移除硬编码 72h）

### 测试

- 42 个测试用例（部署 / 配置 / 数据库 / API / 选番补档 / Plex / 扫描 / 归档 / 做种 / 诊断 / 前端 / 安全），本地容器执行：39 通过 / 3 跳过（集成类）/ 0 失败；详见 `System Design/Test.md`（本地，不上传）

## v0.1（2026-08-03）

> 版本号统一为 **0.1**（本地 / GitHub / Docker 镜像保持一致）

### 架构

```
旧架构（废弃）:
  /volume1/Video/Download/          ← qB 下载
  /volume1/Video/已归档/未完结/      ← 在播
  /volume1/Video/已归档/已完结/      ← 已归档

新架构:
  /volume1/Temp/                     ← 临时下载（可清理）
  /volume1/Video/已归档/Anime/       ← 最终存储（唯一目录）
```

### 流程

```
① 下载链接 → qBittorrent → 保存到 /volume1/Temp/
      ↕ 下载完成
② job_download_monitor 检测完成
      ↕
③ 复制文件到 /volume1/Video/已归档/Anime/{番剧名}/
      ↕
④ 触发 TMM 刮削 (update → scrape → rename)
      ↕ 做种达标（默认 24h / 比率 2.0）
⑤ 删除 qB 任务 + 清理 Temp 文件
```

### 环境变量

| 变量 | 说明 |
|------|------|
| `QB_PASSWORD` | qBittorrent 密码 |
| `TMM_API_KEY` | TMM HTTP API Key |
| `SERVERCHAN_SENDKEY` | Server酱 SendKey |
| `DOWNLOAD_TEMP_PATH` | 临时下载目录（默认 /volume1/Temp） |
| `ANIME_ARCHIVE_PATH` | 最终存储目录（默认 /volume1/Video/已归档/Anime） |
| `SEEDING_MIN_RATIO` | 做种最小比率（默认 2.0） |
| `SEEDING_MIN_HOURS` | 做种最小时长（小时，默认 24） |
| `LOG_CONFIG` | 日志配置文件路径（默认 config/logging.yaml） |

### API 接口

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/health` | 健康检查 |
| GET | `/api/season/current` | 当季新番 |
| POST | `/api/tracking/save` | 保存追番 |
| GET | `/api/tracking/list` | 追番列表 |
| POST | `/api/search` | 搜索种子 |
| POST | `/api/download` | 下载种子 |
| GET | `/api/status/daily` | 今日摘要 |
| GET | `/api/status/seed` | 做种状态 |
| POST | `/api/archive/trigger` | 触发归档 |
| POST | `/api/notify/test` | 通知测试 |
| POST | `/api/scan/trigger` | 触发已有动漫扫描 |
| POST | `/api/search/trigger` | 手动触发搜索 |
| POST | `/api/report/trigger` | 手动触发日报 |
| POST | `/api/retry/unscraped` | 重试未刮削文件 |

### 部署说明

1. 备份现有 config.yaml（特别是 QB_PASSWORD / TMM_API_KEY）
2. 复制新代码到 NAS
3. 创建目录：
   ```bash
   mkdir -p /volume1/Temp
   mkdir -p /volume1/Video/已归档/Anime
   mkdir -p data/logs
   ```
4. 重启容器：
   ```bash
   docker compose down
   docker compose up -d
   ```
5. 运行初始扫描（可选）：
   ```bash
   curl -X POST http://localhost:8765/api/scan/trigger -H 'Content-Type: application/json' -d '{"full": true}'
   ```
