# -*- coding: utf-8 -*-
"""持久服务层：账号落库、消息归档、登录审计、历史分页查询。
本层不参与毫秒级限流判定（严格遵守 4.2）。"""
from .. import db


# ---------- 账号 ----------
def upsert_account(nick):
    """登录时账号落库。MySQL 昵称唯一约束是唯一性的最终裁决（F1）。
    已存在则只更新最近登录时间，不存在则插入。"""
    db.execute(
        """INSERT INTO accounts (nick, created_at, last_login_at, status)
           VALUES (%s, NOW(), NOW(), 'online')
           ON DUPLICATE KEY UPDATE last_login_at = NOW(), status = 'online'""",
        (nick,),
    )


def account_exists(nick):
    row = db.query_one("SELECT 1 FROM accounts WHERE nick = %s", (nick,))
    return row is not None


def mark_offline(nick):
    db.execute("UPDATE accounts SET status = 'offline' WHERE nick = %s", (nick,))


# ---------- 审计 ----------
def audit_login(nick, ip):
    db.execute(
        "INSERT INTO audit_logs (nick, action, source_ip, created_at) VALUES (%s, 'login', %s, NOW())",
        (nick, ip or ""),
    )


def audit_logout(nick, ip):
    db.execute(
        "INSERT INTO audit_logs (nick, action, source_ip, created_at) VALUES (%s, 'logout', %s, NOW())",
        (nick, ip or ""),
    )


# ---------- 消息归档（幂等）----------
def archive_message(msg):
    """把单条消息写入 MySQL。幂等键 = msg['id']，靠唯一索引兜底，重复归档被丢弃。
    返回 True 表示新写入，False 表示重复被丢弃。"""
    try:
        db.execute(
            """INSERT INTO messages (idempotency_key, nick, content, created_at)
               VALUES (%s, %s, %s, FROM_UNIXTIME(%s))""",
            (msg["id"], msg["nick"], msg["content"], msg["ts"]),
        )
        return True
    except Exception as e:
        # 唯一索引冲突 → 重复归档，静默丢弃（幂等）
        if "Duplicate" in str(e) or "1062" in str(e):
            return False
        raise


# ---------- 历史分页（走 MySQL，不走缓存；游标分页按时间+序号）----------
def history_page(cursor_ts=None, cursor_id=None, size=20):
    """向前翻页：取 created_at < cursor_ts（且同时间按 id < cursor_id）的 size 条。
    第一页不传 cursor。返回 (rows, next_cursor)。"""
    if cursor_ts is None:
        rows = db.query_all(
            "SELECT idempotency_key, nick, content, created_at "
            "FROM messages ORDER BY created_at DESC, idempotency_key DESC LIMIT %s",
            (size,),
        )
    else:
        # 游标：先按时间降序，同一时间按幂等键降序，避免翻页重漏
        rows = db.query_all(
            "SELECT idempotency_key, nick, content, created_at "
            "FROM messages "
            "WHERE (created_at < %s) OR (created_at = %s AND idempotency_key < %s) "
            "ORDER BY created_at DESC, idempotency_key DESC LIMIT %s",
            (cursor_ts, cursor_ts, cursor_id or "", size),
        )
    if not rows:
        return rows, None
    last = rows[-1]
    next_cursor = {
        "ts": last["created_at"].strftime("%Y-%m-%d %H:%M:%S"),
        "id": last["idempotency_key"],
    }
    return rows, next_cursor


def total_messages():
    row = db.query_one("SELECT COUNT(*) AS c FROM messages")
    return row["c"]
