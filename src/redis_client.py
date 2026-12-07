# -*- coding: utf-8 -*-
"""Redis 操作封装：六类 key 的读写。

设计原则：
  - 所有"判断+写入"都用单条命令完成（SADD / SET NX EX / LPUSH+LTRIM），不先读后写。
  - 六类 key 统一用 cr: 前缀，名字见下方函数注释。
"""
import time
import redis
from .config import Config

_pool = None


def r():
    """拿到一个 Redis 客户端（带连接池，全局复用）。"""
    global _pool
    if _pool is None:
        _pool = redis.ConnectionPool(
            host=Config.REDIS_HOST, port=Config.REDIS_PORT,
            db=Config.REDIS_DB, password=Config.REDIS_PASSWORD,
            decode_responses=True, max_connections=32,
        )
    return redis.Redis(connection_pool=_pool)


# ---- 1. 昵称集合 cr:nicks (Set) ----
def nick_try_claim(nick):
    """SADD 单命令占位：返回 True 表示抢到，False 表示已被占用。"""
    return r().sadd(Config.KEY_NICK_SET, nick) == 1


# ---- 2. 会话令牌 cr:token:* (String+EX) ----
def token_save(token, nick):
    """登录成功后存令牌，30 分钟过期。"""
    r().set(Config.KEY_TOKEN + token, nick, ex=Config.TOKEN_TTL)


def token_check(token):
    """校验令牌，命中则续期 30 分钟。返回昵称或 None。"""
    key = Config.KEY_TOKEN + token
    nick = r().get(key)
    if nick:
        r().expire(key, Config.TOKEN_TTL)
    return nick


def token_del(token):
    r().delete(Config.KEY_TOKEN + token)


# ---- 3. 热消息窗口 cr:msg:hot (List) ----
def hot_add(msg_json):
    """新消息插到队首，然后裁剪只留前 200 条。"""
    pipe = r().pipeline()
    pipe.lpush(Config.KEY_HOT_WINDOW, msg_json)
    pipe.ltrim(Config.KEY_HOT_WINDOW, 0, Config.HOT_WINDOW_MAX - 1)
    pipe.execute()


def hot_top(n):
    """取队首 n 条（最新的 n 条）。"""
    return r().lrange(Config.KEY_HOT_WINDOW, 0, n - 1)


def hot_count():
    return r().llen(Config.KEY_HOT_WINDOW)


# ---- 4&5. 在线集合 cr:online (Set) + 活跃时间 cr:active (Hash) ----
def online_join(nick):
    """上线：加进在线集合 + 记下当前时间。"""
    pipe = r().pipeline()
    pipe.sadd(Config.KEY_ONLINE_SET, nick)
    pipe.hset(Config.KEY_ACTIVE_HASH, nick, int(time.time()))
    pipe.execute()


def online_leave(nick):
    """下线：从集合删除 + 删时间戳。"""
    pipe = r().pipeline()
    pipe.srem(Config.KEY_ONLINE_SET, nick)
    pipe.hdel(Config.KEY_ACTIVE_HASH, nick)
    pipe.execute()


def online_heartbeat(nick):
    """每次发消息/访问页面都刷新一下活跃时间。"""
    r().hset(Config.KEY_ACTIVE_HASH, nick, int(time.time()))


def online_list():
    """返回 (在线人数, 昵称列表)，顺便清掉超过 10 分钟没动静的人。"""
    online = set(r().smembers(Config.KEY_ONLINE_SET))
    active = r().hgetall(Config.KEY_ACTIVE_HASH)
    now = int(time.time())
    # 找出超时的人
    stale = [n for n in online
             if n not in active or int(active[n]) < now - Config.ONLINE_TIMEOUT]
    if stale:
        pipe = r().pipeline()
        for n in stale:
            pipe.srem(Config.KEY_ONLINE_SET, n)
            pipe.hdel(Config.KEY_ACTIVE_HASH, n)
        pipe.execute()
        online -= set(stale)
    return len(online), sorted(online)


# ---- 6. 刷屏限流 cr:flood:* (String+NX+EX) ----
def flood_pass(nick, content):
    """同一昵称 120 秒内发过同样的内容就拒绝。返回 (是否放行, 剩余秒数)。"""
    key = Config.KEY_FLOOD + nick + ":" + str(hash(content) & 0xffffffff)
    if r().set(key, "1", nx=True, ex=Config.FLOOD_WINDOW):
        return True, 0
    return False, max(r().ttl(key), 1)


# ---- 待归档队列 cr:msg:pending (List) ----
def pending_push(msg_json):
    """发消息时入队尾部，archiver 从头部取出去写 MySQL。"""
    r().rpush(Config.ARCHIVE_PENDING_KEY, msg_json)


def pending_pop(n):
    """一次弹出最多 n 条待归档消息（兼容旧版 Redis，不用 LPOP count）。"""
    items = []
    for _ in range(n):
        item = r().lpop(Config.ARCHIVE_PENDING_KEY)
        if item is None:
            break
        items.append(item)
    return items


def pending_count():
    return r().llen(Config.ARCHIVE_PENDING_KEY)
