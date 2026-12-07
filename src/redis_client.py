# -*- coding: utf-8 -*-
"""Redis 客户端：连接池 + 六类 key 的原子操作封装。
所有"判断加写入"都用单条命令完成（SADD/SET NX/SET EX/LPUSH+LTRIM），禁止先读后写（满足 A2）。"""
import redis
import json
from .config import Config

_pool = None


def get_redis():
    global _pool
    if _pool is None:
        _pool = redis.ConnectionPool(
            host=Config.REDIS_HOST,
            port=Config.REDIS_PORT,
            db=Config.REDIS_DB,
            password=Config.REDIS_PASSWORD,
            decode_responses=True,   # 统一返回 str，省去手动 decode
            max_connections=32,
        )
    return redis.Redis(connection_pool=_pool)


# ---------------- 昵称占用集合（Set）----------------
def nick_claim(nick):
    """原子占位：SADD 单命令完成"存在性判定 + 写入"。
    返回 True 表示抢到名额，False 表示已被占用。"""
    r = get_redis()
    return r.sadd(Config.KEY_NICK_SET, nick) == 1


def nick_release(nick):
    get_redis().srem(Config.KEY_NICK_SET, nick)


# ---------------- 会话令牌（String + EX）----------------
def token_issue(token, nick):
    """签发令牌并写入，必须带过期时间（满足 TOKEN_TTL 约束）。"""
    get_redis().set(Config.KEY_TOKEN + token, nick, ex=Config.TOKEN_TTL)


def token_validate(token):
    """校验令牌，命中即续期（滑动 30 分钟）。返回昵称或 None。"""
    r = get_redis()
    key = Config.KEY_TOKEN + token
    nick = r.get(key)
    if nick:
        r.expire(key, Config.TOKEN_TTL)
    return nick


def token_revoke(token):
    get_redis().delete(Config.KEY_TOKEN + token)


# ---------------- 热消息窗口（List）----------------
def hot_push(msg_json):
    """LPUSH 写入热窗口，再 LTRIM 控长到 HOT_WINDOW_MAX（单流水线完成）。"""
    r = get_redis()
    pipe = r.pipeline()
    pipe.lpush(Config.KEY_HOT_WINDOW, msg_json)
    pipe.ltrim(Config.KEY_HOT_WINDOW, 0, Config.HOT_WINDOW_MAX - 1)
    pipe.execute()


def hot_recent(n):
    """取最近 n 条（List 头部是最新）。"""
    return get_redis().lrange(Config.KEY_HOT_WINDOW, 0, n - 1)


def hot_len():
    return get_redis().llen(Config.KEY_HOT_WINDOW)


# ---------------- 在线集合（Set）+ 活跃时间映射（Hash）----------------
def online_join(nick):
    r = get_redis()
    pipe = r.pipeline()
    pipe.sadd(Config.KEY_ONLINE_SET, nick)
    pipe.hset(Config.KEY_ACTIVE_HASH, nick, _now())
    pipe.execute()


def online_heartbeat(nick):
    """每次发消息/访问页面都刷新活跃时间。"""
    get_redis().hset(Config.KEY_ACTIVE_HASH, nick, _now())


def online_leave(nick):
    r = get_redis()
    pipe = r.pipeline()
    pipe.srem(Config.KEY_ONLINE_SET, nick)
    pipe.hdel(Config.KEY_ACTIVE_HASH, nick)
    pipe.execute()


def online_snapshot():
    """返回 (人数, 成员列表)，并顺带清理超时离线成员。"""
    r = get_redis()
    online = set(r.smembers(Config.KEY_ONLINE_SET))
    active = r.hgetall(Config.KEY_ACTIVE_HASH)
    stale = [n for n in online if n not in active or int(active[n]) < _now() - Config.ONLINE_TIMEOUT]
    if stale:
        pipe = r.pipeline()
        for n in stale:
            pipe.srem(Config.KEY_ONLINE_SET, n)
            pipe.hdel(Config.KEY_ACTIVE_HASH, n)
        pipe.execute()
        online -= set(stale)
    return len(online), sorted(online)


# ---------------- 刷屏限制（String + NX + EX）----------------
def flood_try(nick, content):
    """同一昵称+同一内容在 FLOOD_WINDOW 秒内是否已发过。
    用 SET NX EX 单命令完成判定与占位。
    返回 (是否放行, 剩余秒数)。"""
    r = get_redis()
    key = Config.KEY_FLOOD + nick + ":" + str(hash(content) & 0xffffffff)
    ok = r.set(key, "1", nx=True, ex=Config.FLOOD_WINDOW)
    if ok:
        return True, 0
    ttl = r.ttl(key)
    return False, max(ttl, 1)


# ---------------- 待归档队列（List）----------------
def pending_push(msg_json):
    get_redis().rpush(Config.ARCHIVE_PENDING_KEY, msg_json)


def pending_pop_batch(n):
    """批量取走待归档消息（用 LPOP count 原子弹出，避免丢消息）。"""
    r = get_redis()
    items = r.lpop(Config.ARCHIVE_PENDING_KEY, n)
    return items or []


def pending_len():
    return get_redis().llen(Config.ARCHIVE_PENDING_KEY)


def _now():
    import time
    return int(time.time())
