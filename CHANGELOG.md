# CHANGELOG — v0.1

> 版本号统一为 **0.1**（本地 / GitHub / Docker 镜像保持一致）
> 内容以最新代码为准

## 架构

```
旧架构（废弃）:
  /volume1/Video/Download/          ← qB 下载
  /volume1/Video/已归档/未完结/      ← 在播
  /volume1/Video/已归档/已完结/      ← 已归档

新架构:
  /volume1/Temp/                     ← 临时下载（可清理）
  /volume1/Video/已归档/Anime/       ← 最终存储（唯一目录）
```

## 流程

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

## 环境变量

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

## API 接口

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

## 模块清单

| 文件 | 说明 |
|------|------|
| `src/main.py` | 入口：加载配置、初始化数据库、启动 FastAPI + 调度器 |
| `src/api_server.py` | REST API，14 个接口 |
| `src/scheduler.py` | 定时任务 + 下载→复制→刮削流程 |
| `src/bangumi.py` | Bangumi API 封装 |
| `src/dmhy_search.py` | 动漫花园搜索与种子解析 |
| `src/qb_manager.py` | qBittorrent WebUI API |
| `src/tmm_trigger.py` | TMM HTTP API 触发 |
| `src/seed_manager.py` | 做种检查与清理 |
| `src/archive_manager.py` | 归档（仅更新 DB 状态，不移动文件） |
| `src/multi_season.py` | 多季目录处理 |
| `src/db.py` | SQLite 数据库 |
| `src/init_scanner.py` | 初始扫描 |
| `src/notifier.py` | Server酱 通知 |
| `src/config.py` | 配置加载 + 环境变量覆盖 |

## 部署说明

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
