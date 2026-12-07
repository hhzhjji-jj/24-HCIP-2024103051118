# -*- coding: utf-8 -*-
"""全局配置。所有可调参数集中在此，敏感信息从环境变量读取（本地回退到默认值）。"""
import os


def _env(key, default):
    return os.environ.get(key, default)


class Config:
    # ---- MySQL（权威持久层）----
    MYSQL_HOST = _env("MYSQL_HOST", "127.0.0.1")
    MYSQL_PORT = int(_env("MYSQL_PORT", "3306"))
    MYSQL_USER = _env("MYSQL_USER", "root")
    MYSQL_PASSWORD = _env("MYSQL_PASSWORD", "123456")
    MYSQL_DB = _env("MYSQL_DB", "chatroom")
    MYSQL_CHARSET = "utf8mb4"

    # ---- Redis（实时缓存与状态层）----
    REDIS_HOST = _env("REDIS_HOST", "127.0.0.1")
    REDIS_PORT = int(_env("REDIS_PORT", "6379"))
    REDIS_DB = int(_env("REDIS_DB", "0"))
    REDIS_PASSWORD = _env("REDIS_PASSWORD", None)

    # ---- key 命名前缀（统一登记，docs 中有清单）----
    KEY_NICK_SET = "cr:nicks"            # 昵称占用集合（Set）
    KEY_TOKEN = "cr:token:"              # 会话令牌前缀（String，EX）
    KEY_HOT_WINDOW = "cr:msg:hot"         # 热消息窗口（List）
    KEY_ONLINE_SET = "cr:online"         # 在线集合（Set）
    KEY_ACTIVE_HASH = "cr:active"         # 昵称->最近活跃时间（Hash）
    KEY_FLOOD = "cr:flood:"               # 刷屏限制前缀（String，EX=120s）

    # ---- 业务常量 ----
    NICK_MIN, NICK_MAX = 1, 32           # F1
    MSG_MAX_LEN = 500                    # F4
    TOKEN_TTL = 30 * 60                   # F2：会话保持 30 分钟
    ONLINE_TIMEOUT = 10 * 60             # F5：10 分钟无活动视为离线
    FLOOD_WINDOW = 120                   # F4：同一昵称 120s 内重复内容被拒
    HOT_WINDOW_MAX = 200                 # F7：内存热窗口不超过 200 条
    HOT_FETCH = 20                       # F3：首屏显示最近 20 条
    HISTORY_PAGE = 20                    # F6：历史分页每页 20 条

    # ---- 归档（写后异步落库 Write-Behind）----
    ARCHIVE_BATCH_SIZE = 50              # 每批最多归档条数
    ARCHIVE_FLUSH_INTERVAL = 1.0         # 最多 1s 刷一次，保证 N3 落地时延
    ARCHIVE_PENDING_KEY = "cr:msg:pending"  # 待归档队列（List，可靠投递）

    COOKIE_NAME = "cr_token"
    SECRET_KEY = _env("SECRET_KEY", "dev-secret-change-me")
