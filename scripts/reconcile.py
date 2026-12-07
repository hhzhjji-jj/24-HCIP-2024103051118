# -*- coding: utf-8 -*-
"""对账脚本：对比 Redis 热窗口 / 昵称集合 / 待归档队列 与 MySQL 的一致性。
验收判据（N4）：重建后差异为 0。
用法：python scripts/reconcile.py
"""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import db
from src import redis_client as rc
from src.config import Config


def reconcile():
    diff_total = 0

    # ---- 1) 昵称集合：Redis SISMEMBER vs MySQL exists ----
    mysql_nicks = {r["nick"] for r in db.query_all("SELECT nick FROM accounts")}
    redis_nicks = set(rc.get_redis().smembers(Config.KEY_NICK_SET))
    nick_diff = mysql_nicks ^ redis_nicks
    print(f"[对账] 昵称集合：MySQL {len(mysql_nicks)} / Redis {len(redis_nicks)} / 差异 {len(nick_diff)}")
    if nick_diff:
        print("       差异明细：", nick_diff)
        diff_total += len(nick_diff)

    # ---- 2) 热窗口 vs MySQL 最近 200 条 ----
    hot_raw = rc.hot_recent(Config.HOT_WINDOW_MAX)
    hot_ids = {json.loads(x)["id"] for x in hot_raw}
    mysql_recent = {r["idempotency_key"] for r in db.query_all(
        "SELECT idempotency_key FROM messages ORDER BY created_at DESC, idempotency_key DESC LIMIT %s",
        (Config.HOT_WINDOW_MAX,))}
    hot_diff = hot_ids ^ mysql_recent
    print(f"[对账] 热窗口：Redis {len(hot_ids)} / MySQL最近200条 {len(mysql_recent)} / 差异 {len(hot_diff)}")
    if hot_diff:
        print("       差异数：", len(hot_diff))
        diff_total += len(hot_diff)

    # ---- 3) 待归档队列：应当为 0（全部已落库）----
    pending = rc.pending_len()
    print(f"[对账] 待归档队列：{pending} 条")
    diff_total += pending

    # ---- 4) MySQL 消息总数 vs 已发送（通过审计无法直接得到，这里只输出）----
    total = db.total_messages()
    print(f"[对账] MySQL 消息总数：{total} 条")

    print("=" * 50)
    print(f"[对账] 总差异 = {diff_total}  →  {'✅ 通过（差异为 0）' if diff_total == 0 else '❌ 未通过'}")
    return diff_total


if __name__ == "__main__":
    sys.exit(0 if reconcile() == 0 else 1)
