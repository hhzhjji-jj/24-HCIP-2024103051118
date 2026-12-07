# -*- coding: utf-8 -*-
"""Redis 重建脚本：Redis 被清空后，从 MySQL 全量重建可重建的 key。
- 昵称占用集合（可重建：从 accounts 全量灌入）
- 热消息窗口（可重建：取 messages 最近 200 条灌入）
不可重建的 key（会话令牌、在线集合、活跃映射、刷屏标记）不做重建——它们属易失状态/需重新登录。
用法：python scripts/rebuild_redis.py
"""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import db
from src import redis_client as rc
from src.config import Config


def rebuild():
    r = rc.get_redis()

    # 1) 清空（避免脏数据）
    for key in [Config.KEY_NICK_SET, Config.KEY_HOT_WINDOW]:
        r.delete(key)

    # 2) 重建昵称占用集合
    rows = db.query_all("SELECT nick FROM accounts")
    if rows:
        r.sadd(Config.KEY_NICK_SET, *[row["nick"] for row in rows])
    print(f"[rebuild] 昵称集合重建完成：{len(rows)} 个")

    # 3) 重建热消息窗口：最近 200 条（DESC 取出后反转为"最新在头部"）
    msgs = db.query_all(
        "SELECT idempotency_key, nick, content, created_at FROM messages "
        "ORDER BY created_at DESC, idempotency_key DESC LIMIT %s",
        (Config.HOT_WINDOW_MAX,),
    )
    msgs = list(reversed(msgs))
    pipe = r.pipeline()
    pipe.delete(Config.KEY_HOT_WINDOW)
    for m in msgs:
        pipe.rpush(Config.KEY_HOT_WINDOW, json.dumps({
            "id": m["idempotency_key"],
            "nick": m["nick"],
            "content": m["content"],
            "ts": int(m["created_at"].timestamp()),
        }, ensure_ascii=False))
    pipe.ltrim(Config.KEY_HOT_WINDOW, -Config.HOT_WINDOW_MAX, -1)
    pipe.execute()
    print(f"[rebuild] 热窗口重建完成：{len(msgs)} 条")


if __name__ == "__main__":
    rebuild()
