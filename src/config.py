# -*- coding: utf-8 -*-
"""全局配置：所有参数集中在这里。
敏感信息（密码、密钥）从 .env 文件或环境变量读，不硬编码。
"""
import os


def _load_env():
    """读项目根目录下的 .env 文件（如果有的话）。"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(root, ".env")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env()


def _env(key, default):
    return os.environ.get(key, default)


class Config:
    # ===== MySQL（冷区，权威）=====
    MYSQL_HOST = _env("MYSQL_HOST", "127.0.0.1")
    MYSQL_PORT = int(_env("MYSQL_PORT", "3306"))
    MYSQL_USER = _env("MYSQL_USER", "root")
    MYSQL_PASSWORD = _env("MYSQL_PASSWORD", "")
    MYSQL_DB = _env("MYSQL_DB", "chatroom")
    MYSQL_CHARSET = "utf8mb4"

    # ===== Redis（热区，可重建）=====
    REDIS_HOST = _env("REDIS_HOST", "127.0.0.1")
    REDIS_PORT = int(_env("REDIS_PORT", "6379"))
    REDIS_DB = int(_env("REDIS_DB", "0"))
    REDIS_PASSWORD = _env("REDIS_PASSWORD", None)

    # ===== Redis key 名字（统一 cr: 前缀）=====
    KEY_NICK_SET = "cr:nicks"          # 昵称集合（Set）
    KEY_TOKEN = "cr:token:"              # 会话令牌（String+EX）
    KEY_HOT_WINDOW = "cr:msg:hot"      # 热消息窗口（List）
    KEY_ONLINE_SET = "cr:online"      # 在线集合（Set）
    KEY_ACTIVE_HASH = "cr:active"      # 活跃时间（Hash）
    KEY_FLOOD = "cr:flood:"            # 刷屏限流（String+NX+EX）

    # ===== 业务参数 =====
    NICK_MIN, NICK_MAX = 1, 32        # 昵称长度
    MSG_MAX_LEN = 500                 # 单条消息最大字数
    TOKEN_TTL = 30 * 60              # 会话 30 分钟过期
    ONLINE_TIMEOUT = 10 * 60        # 10 分钟无操作视为离线
    FLOOD_WINDOW = 120              # 120 秒内不能重复发同样内容
    HOT_WINDOW_MAX = 200          # 热窗口最多 200 条
    HOT_FETCH = 20                # 首屏显示 20 条
    HISTORY_PAGE = 20            # 历史每页 20 条

    # ===== 归档 =====
    ARCHIVE_BATCH_SIZE = 50       # 每批最多落 50 条
    ARCHIVE_FLUSH_INTERVAL = 0.3  # 最多 0.3 秒刷一次，保证 N3 落地时延 ≤ 3s
    ARCHIVE_PENDING_KEY = "cr:msg:pending"  # 待归档队列

    COOKIE_NAME = "cr_token"
    SECRET_KEY = _env("SECRET_KEY", "dev-secret")
