# -*- coding: utf-8 -*-
"""持久服务层。

职责（指导书 4.2）：
  - 账号落库（upsert）
  - 消息归档（幂等写 MySQL）
  - 登录/登出审计
  - 历史分页查询（走 MySQL，不走缓存）

禁止事项：
  - 本层不参与毫秒级限流判定（限流在实时服务层完成）
"""
from .. import db


# ======================================================================
# 账号落库
# ======================================================================
def upsert_account(nick):
    """登录时账号落库。MySQL 昵称唯一约束（uk_nick）是唯一性的最终裁决。

    用 INSERT ... ON DUPLICATE KEY UPDATE 一条 SQL 完成：
      - 新昵称：插入一行；
      - 已存在：只更新 last_login_at 与 status。
    避免"先 SELECT 再 INSERT"的并发竞态。
    """
    db.execute(
        """INSERT INTO accounts (nick, created_at, last_login_at, status)
           VALUES (%s, NOW(), NOW(), 'online')
           ON DUPLICATE KEY UPDATE last_login_at = NOW(), status = 'online'""",
        (nick,),
    )


def account_exists(nick):
    """查询昵称是否已存在于账号表（重建/对账时用）。"""
    row = db.query_one("SELECT 1 FROM accounts WHERE nick = %s", (nick,))
    return row is not None


def mark_offline(nick):
    """登出时把账号状态置为 offline。"""
    db.execute("UPDATE accounts SET status = 'offline' WHERE nick = %s", (nick,))


# ======================================================================
# 审计日志
# ======================================================================
def audit_login(nick, ip):
    """写登录审计流水。"""
    db.execute(
        "INSERT INTO audit_logs (nick, action, source_ip, created_at) "
        "VALUES (%s, 'login', %s, NOW())",
        (nick, ip or ""),
    )


def audit_logout(nick, ip):
    """写登出审计流水。"""
    db.execute(
        "INSERT INTO audit_logs (nick, action, source_ip, created_at) "
        "VALUES (%s, 'logout', %s, NOW())",
        (nick, ip or ""),
    )


# ======================================================================
# 消息归档（幂等）
# ======================================================================
def archive_message(msg):
    """把单条消息写入 MySQL。

    幂等保证（5.3 要求）：
      消息的 idempotency_key 在 Redis 消息体与 MySQL uk_idem 唯一索引中共用同一值，
      重复归档会触发 1062 唯一索引冲突，被静默丢弃，返回 False。

    返回 True 表示新写入，False 表示重复被丢弃。
    """
    try:
        db.execute(
            """INSERT INTO messages (idempotency_key, nick, content, created_at)
               VALUES (%s, %s, %s, FROM_UNIXTIME(%s))""",
            (msg["id"], msg["nick"], msg["content"], msg["ts"]),
        )
        return True
    except Exception as e:
        # 唯一索引冲突 → 重复归档，幂等丢弃
        if "Duplicate" in str(e) or "1062" in str(e):
            return False
        raise


# ======================================================================
# 历史分页（走 MySQL，不走缓存）
# ======================================================================
def history_page(cursor_ts=None, cursor_id=None, size=20):
    """游标分页：取"早于"当前游标 的 size 条消息。

    为什么不走缓存：
      历史是全量冷数据，灌回内存会让热窗口膨胀，违背"内存数据量可控"（F7）。

    为什么用游标而不是 OFFSET：
      大 OFFSET 性能差且翻页期间新消息插入会导致重漏；
      按 (created_at DESC, idempotency_key DESC) 做游标，翻页稳定不重不漏（F6）。

    返回 (rows, next_cursor)：
      - rows：当前页消息列表
      - next_cursor：下一页游标 dict {ts, id}；None 表示已到最早页
    """
    if cursor_ts is None:
        # 第一页：直接取最新 size 条
        rows = db.query_all(
            "SELECT idempotency_key, nick, content, created_at "
            "FROM messages ORDER BY created_at DESC, idempotency_key DESC LIMIT %s",
            (size,),
        )
    else:
        # 后续页：取 created_at < cursor_ts，或 created_at = cursor_ts 且 id < cursor_id
        rows = db.query_all(
            "SELECT idempotency_key, nick, content, created_at "
            "FROM messages "
            "WHERE (created_at < %s) OR (created_at = %s AND idempotency_key < %s) "
            "ORDER BY created_at DESC, idempotency_key DESC LIMIT %s",
            (cursor_ts, cursor_ts, cursor_id or "", size),
        )

    if not rows:
        return rows, None

    # 用当前页最后一条构造下一页游标
    last = rows[-1]
    next_cursor = {
        "ts": last["created_at"].strftime("%Y-%m-%d %H:%M:%S"),
        "id": last["idempotency_key"],
    }
    return rows, next_cursor


def total_messages():
    """返回 messages 表总条数（对账/统计用）。"""
    row = db.query_one("SELECT COUNT(*) AS c FROM messages")
    return row["c"]
