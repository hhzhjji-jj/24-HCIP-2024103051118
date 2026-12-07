# -*- coding: utf-8 -*-
"""持久服务层：只跟 MySQL 打交道（账号、消息、审计、历史翻页）。"""
from .. import db


def account_save(nick):
    """登录时存账号：有就更新登录时间，没有就插入。靠 nick 唯一索引防重。"""
    db.execute(
        """INSERT INTO accounts (nick, created_at, last_login_at, status)
           VALUES (%s, NOW(), NOW(), 'online')
           ON DUPLICATE KEY UPDATE last_login_at = NOW(), status = 'online'""",
        (nick,),
    )


def account_offline(nick):
    """登出时把账号状态改成 offline。"""
    db.execute("UPDATE accounts SET status = 'offline' WHERE nick = %s", (nick,))


def audit_save(nick, ip, action):
    """写审计流水（login / logout）。"""
    db.execute(
        "INSERT INTO audit_logs (nick, action, source_ip, created_at) "
        "VALUES (%s, %s, %s, NOW())",
        (nick, action, ip or ""),
    )


def message_archive(msg):
    """把一条消息写进 MySQL。靠幂等键唯一索引去重：重复写入返回 False。"""
    try:
        db.execute(
            """INSERT INTO messages (idempotency_key, nick, content, created_at)
               VALUES (%s, %s, %s, FROM_UNIXTIME(%s))""",
            (msg["id"], msg["nick"], msg["content"], msg["ts"]),
        )
        return True
    except Exception as e:
        if "Duplicate" in str(e) or "1062" in str(e):
            return False   # 重复归档，丢掉
        raise


def history_page(cursor_ts=None, cursor_id=None, size=20):
    """历史翻页：每页 20 条，按 (时间, 幂等键) 降序。

    第一页不传 cursor；之后用当前页最后一条的时间和 id 当下一页的起点。
    返回 (本页数据, 下一页游标)；游标为 None 表示翻到最早了。
    """
    if cursor_ts is None:
        rows = db.query_all(
            "SELECT idempotency_key, nick, content, created_at "
            "FROM messages ORDER BY created_at DESC, idempotency_key DESC LIMIT %s",
            (size,),
        )
    else:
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
    cursor = {
        "ts": last["created_at"].strftime("%Y-%m-%d %H:%M:%S"),
        "id": last["idempotency_key"],
    }
    return rows, cursor


def message_total():
    """消息总条数（对账用）。"""
    return db.query_one("SELECT COUNT(*) AS c FROM messages")["c"]
