# Anime Tracker — Python 后端服务

> 自动化追番系统 | v0.3.1 | Raana (Dev)

## 项目结构

```
anime-tracker/
├── docker-compose.yml          # Docker Compose 编排
├── Dockerfile                  # 镜像构建
├── .env.example                # 环境变量模板
├── requirements.txt            # Python 依赖
├── CHANGELOG.md                # 更新日志
├── config/
│   ├── config.yaml             # 主配置（由 config.yaml.example 复制）
│   └── logging.yaml            # 日志配置
├── scripts/
│   └── api_check.py            # API 可用性检测工具
└── src/
    ├── main.py                 # 入口
    ├── api_server.py           # REST API (FastAPI, 14 个接口)
    ├── scheduler.py            # 定时调度 (APScheduler)
    ├── bangumi.py              # Bangumi API
    ├── dmhy_search.py          # 动漫花园搜索
    ├── qb_manager.py           # qBittorrent 管理
    ├── tmm_trigger.py          # TMM HTTP API 触发
    ├── seed_manager.py         # 做种管理
    ├── archive_manager.py      # 归档管理
    ├── multi_season.py         # 多季处理
    ├── db.py                   # SQLite 数据库
    ├── init_scanner.py         # 初始扫描
    ├── notifier.py             # Server酱 通知
    └── config.py               # 配置加载
```

## 快速部署

```bash
# 1. 复制到 NAS
scp -r anime-tracker/ user@nas:/volume1/docker/anime-tracker/

# 2. 配置环境变量
cd /volume1/docker/anime-tracker/
cp .env.example .env
nano .env  # 填入 QB_PASSWORD / TMM_API_KEY / SERVERCHAN_SENDKEY

# 3. 配置主配置
cp config/config.yaml.example config/config.yaml
nano config/config.yaml  # 修改 qBittorrent / TMM 地址等

# 4. 创建数据目录（日志依赖，缺失会导致容器启动失败）
mkdir -p data/logs

# 5. 启动
docker compose up -d

# 6. 验证
curl http://localhost:8765/api/health
```

## API 可用性检测

部署后可用内置工具一键检测内部 REST API 与外部集成 API（qB / Plex / Bangumi / 动漫花园 / TMM / Server酱）：

```bash
python scripts/api_check.py                    # 全量检测
python scripts/api_check.py --category external # 只测外部集成
python scripts/api_check.py --json             # JSON 输出
python scripts/api_check.py --send-notify      # 额外发送一条真实 Server酱 测试通知
```

工具为只读检测（不触发下载 / 清理），配置从环境变量或 `.env` 读取：

| 变量 | 说明 | 默认 |
|------|------|------|
| `QB_API_KEY` | qB 5.x API Key（推荐，与 QB_PASSWORD 二选一） | 无 |
| `PLEX_URL` / `PLEX_TOKEN` | Plex 地址与 Token（可选） | localhost:32400 / 无 |
| `BANGUMI_API_KEY` | Bangumi Access Token（可选） | 无 |
| `TMM_URL` / `TMM_API_KEY` | TMM 地址与 Key | localhost:7878 / 无 |
| `SERVERCHAN_SENDKEY` | Server酱 SendKey | 无 |

退出码：0 = 无失败项；1 = 存在失败项。Bangumi 检测默认使用 `https://api.bgm.tv`，若失败请确认代理规则已放行 `bgm.tv` 域名。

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
| POST | `/api/diagnostic/run` | 执行系统诊断（network / filesystem / database / api / config） |
| GET | `/api/diagnostic/result` | 最近一次诊断结果 |
| GET | `/api/config` | 读取 Web 设置（脱敏） |
| POST | `/api/config` | 保存 Web 设置（保存前自动测试连接） |
| GET | `/api/plex/libraries` | 列出 Plex 媒体库 |
| POST | `/api/plex/sync` | 手动触发 Plex 媒体库同步（生成缺集清单） |
| POST | `/api/tracking/{id}/backfill` | 设置 / 触发补档（季中部署） |
| POST | `/api/tracking/{id}/restore` | 归档状态回退（archived → ongoing） |
| POST | `/api/seed/ignore` | 维护做种「忽略清理」白名单 |

## Web 页面

访问 `http://<host>:8765/` 打开内置 Web 界面：Dashboard / 选番（支持季中部署）/ 追番与缺集确认 / 手动搜索 / 做种监控 / 设置 / 系统诊断。

## 环境变量

| 变量 | 说明 | 必需 |
|------|------|------|
| `QB_PASSWORD` | qBittorrent 密码 | ✅ |
| `TMM_API_KEY` | TMM HTTP API Key | ✅ |
| `SERVERCHAN_SENDKEY` | Server酱 SendKey | ✅ |
| `DOWNLOAD_TEMP_PATH` | 临时下载目录（默认 /volume1/Temp） | 可选 |
| `ANIME_ARCHIVE_PATH` | 最终存储目录（默认 /volume1/Video/已归档/Anime） | 可选 |
| `SEEDING_MIN_RATIO` | 做种最小比率（默认 2.0） | 可选 |
| `SEEDING_MIN_HOURS` | 做种最小时长（小时，默认 24） | 可选 |
| `LOG_CONFIG` | 日志配置文件路径（默认 config/logging.yaml） | 可选 |

## 定时任务

| 任务 | 频率 |
|------|------|
| 🔍 搜索新集 | 每小时 |
| 📊 日报 | 每晚 20:00 |
| 🌱 做种检查 | 每12小时 |
| 📦 归档检查 | 每周日 03:00 |
| 📥 下载监控 | 每10分钟 |
