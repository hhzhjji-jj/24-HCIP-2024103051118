# -*- coding: utf-8 -*-
"""对账脚本：对比 Redis 和 MySQL 两边的数据是否一致。
验收标准（N4）：重建后差异为 0。
用法：python scripts/reconcile.py
"""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import db
from src import redis_client as rc
from src.config import Config


def reconcile():
    diff = 0

    # 1) 昵称集合：Redis 和 MySQL 两边对一下
    mysql_nicks = {r["nick"] for r in db.query_all("SELECT nick FROM accounts")}
    redis_nicks = set(rc.r().smembers(Config.KEY_NICK_SET))
    d = mysql_nicks ^ redis_nicks
    print(f"[对账] 昵称集合：MySQL {len(mysql_nicks)} / Redis {len(redis_nicks)} / 差异 {len(d)}")
    diff += len(d)

    # 2) 热窗口：Redis 里的 id 和 MySQL 最近 200 条的 id 对一下
    hot_ids = {json.loads(x)["id"] for x in rc.hot_top(Config.HOT_WINDOW_MAX)}
    mysql_ids = {r["idempotency_key"] for r in db.query_all(
        "SELECT idempotency_key FROM messages "
        "ORDER BY created_at DESC, idempotency_key DESC LIMIT %s",
        (Config.HOT_WINDOW_MAX,))}
    d = hot_ids ^ mysql_ids
    print(f"[对账] 热窗口：Redis {len(hot_ids)} / MySQL {len(mysql_ids)} / 差异 {len(d)}")
    diff += len(d)

    # 3) 待归档队列应该是 0（都落库了）
    pending = rc.pending_count()
    print(f"[对账] 待归档队列：{pending} 条")
    diff += pending

    # 4) MySQL 消息总数
    total = db.query_one("SELECT COUNT(*) AS c FROM messages")["c"]
    print(f"[对账] MySQL 消息总数：{total} 条")

    print("=" * 50)
    print(f"[对账] 总差异 = {diff}  →  {'✅ 通过' if diff == 0 else '❌ 未通过'}")
    return diff


if __name__ == "__main__":
    sys.exit(0 if reconcile() == 0 else 1)
