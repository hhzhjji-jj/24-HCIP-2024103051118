# -*- coding: utf-8 -*-
"""全局配置模块。

职责：
  - 集中管理所有可调参数（MySQL / Redis / 业务常量 / key 前缀）。
  - 敏感信息（口令、密钥）一律从环境变量或 .env 文件读取，禁止硬编码（满足指导书 D1）。
  - 轻量加载 .env（不依赖 python-dotenv）：项目根目录下的 .env 若存在则自动注入环境变量。
"""
import os


def _load_dotenv():
    """轻量加载项目根目录下的 .env 文件。

    约定：
      - 每行格式为 KEY=VALUE，# 开头为注释，空行忽略。
      - 已存在的系统环境变量不被覆盖（os.environ.setdefault）。
      - .env 本身已被 .gitignore 忽略，不会提交到 GitHub。
    """
    # __file__ 指向 src/config.py，根目录即上两级
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env_path = os.path.join(root, ".env")
    if not os.path.exists(env_path):
        return
    with open(env_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            os.environ.setdefault(k, v)


# 模块导入时即加载一次，后续 Config 类读取环境变量时已就绪
_load_dotenv()


def _env(key, default):
    """读取环境变量，缺失时返回默认值。"""
    return os.environ.get(key, default)


class Config:
    """全局配置单例。所有参数集中在此，便于答辩时一句话讲清边界。"""

    # ============ MySQL（权威持久层 / 冷区）============
    # 职责：账号唯一约束、消息冷存储、审计日志；不承担毫秒级实时判定
    MYSQL_HOST = _env("MYSQL_HOST", "127.0.0.1")
    MYSQL_PORT = int(_env("MYSQL_PORT", "3306"))
    MYSQL_USER = _env("MYSQL_USER", "root")
    MYSQL_PASSWORD = _env("MYSQL_PASSWORD", "")  # 必须由 .env 或环境变量提供，不硬编码
    MYSQL_DB = _env("MYSQL_DB", "chatroom")
    MYSQL_CHARSET = "utf8mb4"  # 支持 emoji 与生僻字

    # ============ Redis（实时缓存与状态层 / 热区）============
    # 职责：会话令牌、热消息窗口、在线集合、限流标记；可从 MySQL 重建，不作唯一数据源
    REDIS_HOST = _env("REDIS_HOST", "127.0.0.1")
    REDIS_PORT = int(_env("REDIS_PORT", "6379"))
    REDIS_DB = int(_env("REDIS_DB", "0"))
    REDIS_PASSWORD = _env("REDIS_PASSWORD", None)

    # ============ Redis key 命名（统一 cr: 前缀，docs 中有清单）============
    # 六类 key：昵称集合 / 会话令牌 / 热消息窗口 / 在线集合 / 活跃映射 / 刷屏限制
    KEY_NICK_SET = "cr:nicks"              # 昵称占用集合（Set）：SADD 原子去重，不过期，可重建
    KEY_TOKEN = "cr:token:"               # 会话令牌前缀（String + EX）：登录态校验，必须带过期，不可重建
    KEY_HOT_WINDOW = "cr:msg:hot"         # 热消息窗口（List）：最近消息顺序读写，LTRIM 控长，可重建
    KEY_ONLINE_SET = "cr:online"          # 在线集合（Set）：在线人数与成员判断，定时清理，易失
    KEY_ACTIVE_HASH = "cr:active"          # 昵称->最近活跃时间（Hash）：配合在线集合做超时清理，易失
    KEY_FLOOD = "cr:flood:"                # 刷屏限制前缀（String + NX + EX）：重复内容判定，120s

    # ============ 业务常量（对应功能需求 F1-F7）============
    NICK_MIN, NICK_MAX = 1, 32            # F1：昵称长度 1-32 位
    MSG_MAX_LEN = 500                     # F4：单条消息不超过 500 字
    TOKEN_TTL = 30 * 60                   # F2：会话保持 30 分钟无操作需重新登录（1800s）
    ONLINE_TIMEOUT = 10 * 60             # F5：10 分钟无活动视为离线（600s）
    FLOOD_WINDOW = 120                    # F4：同一昵称 120s 内重复内容被拒
    HOT_WINDOW_MAX = 200                # F7：内存热窗口最多 200 条，更早只能从 MySQL 查
    HOT_FETCH = 20                       # F3：首屏显示最近 20 条
    HISTORY_PAGE = 20                    # F6：历史分页每页 20 条

    # ============ 归档（写后异步落库 Write-Behind）============
    # 请求只写 Redis，archiver 后台线程批量把待归档队列写入 MySQL
    ARCHIVE_BATCH_SIZE = 50              # 每批最多归档条数
    ARCHIVE_FLUSH_INTERVAL = 1.0         # 最多 1s 刷一次，保证 N3 落地时延 ≤ 3s
    ARCHIVE_PENDING_KEY = "cr:msg:pending"  # 待归档队列（List，可靠投递，重启不丢）

    # Cookie 名：只存令牌，不存昵称（安全性考虑）
    COOKIE_NAME = "cr_token"
    SECRET_KEY = _env("SECRET_KEY", "dev-secret-change-me")
