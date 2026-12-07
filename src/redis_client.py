# -*- coding: utf-8 -*-
"""Redis 客户端与六类 key 的原子操作封装。

核心约束（指导书 A2）：
  一切"判断 + 写入"的操作必须用单条命令完成（SADD / SET NX EX / LPUSH+LTRIM），
  严禁"先读后写"，否则并发下会出现竞态。

六类 key（统一 cr: 前缀，详见 docs/architecture.md）：
  1. cr:nicks       Set    昵称原子去重      不过期    可从 accounts 全量重建
  2. cr:token:*    String  会话令牌校验      必须带 EX  不可重建（需重新登录）
  3. cr:msg:hot    List    热消息顺序读写    LTRIM 控长 可从 messages 最近 200 条重建
  4. cr:online     Set     在线人数/成员      定时清理   易失状态，不可重建
  5. cr:active     Hash    昵称->活跃时间    定时清理   易失状态，不可重建
  6. cr:flood:*    String  刷屏限流标记      EX=120s    不需要重建
"""
import redis
import json
import time
from .config import Config

# 连接池全局单例：复用 TCP 连接，避免每次新建握手开销
_pool = None


def get_redis():
    """获取 Redis 客户端（基于连接池，线程安全）。"""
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


# ======================================================================
# 1. 昵称占用集合（Set）
# ======================================================================
def nick_claim(nick):
    """原子占位：SADD 单命令完成"存在性判定 + 写入"（A2 约束）。

    返回 True 表示抢到名额，False 表示已被占用。
    并发下 10 个线程同时 SADD 同一昵称，只会有 1 个返回 1。
    """
    r = get_redis()
    return r.sadd(Config.KEY_NICK_SET, nick) == 1


def nick_release(nick):
    """释放昵称占用（一般不主动调用，昵称集合靠重建脚本恢复）。"""
    get_redis().srem(Config.KEY_NICK_SET, nick)


# ======================================================================
# 2. 会话令牌（String + EX）
# ======================================================================
def token_issue(token, nick):
    """签发令牌并写入，必须带过期时间（TOKEN_TTL=30 分钟）。

    Cookie 中只存令牌 UUID，不存昵称——避免昵称泄露且便于随时吊销。
    """
    get_redis().set(Config.KEY_TOKEN + token, nick, ex=Config.TOKEN_TTL)


def token_validate(token):
    """校验令牌：命中即续期（滑动 30 分钟），返回昵称或 None。

    每次访问聊天室都调用一次，实现"活跃则续期、30 分钟不操作即过期"。
    """
    r = get_redis()
    key = Config.KEY_TOKEN + token
    nick = r.get(key)
    if nick:
        r.expire(key, Config.TOKEN_TTL)  # 滑动续期
    return nick


def token_revoke(token):
    """登出时吊销令牌（立即失效）。"""
    get_redis().delete(Config.KEY_TOKEN + token)


# ======================================================================
# 3. 热消息窗口（List）
# ======================================================================
def hot_push(msg_json):
    """LPUSH 写入热窗口头部（最新消息在列表头），再 LTRIM 控长到 200。

    用 pipeline 把两条命令打包执行，保证"写入 + 裁剪"原子完成，
    不会出现并发下窗口超过 200 条的中间状态。
    """
    r = get_redis()
    pipe = r.pipeline()
    pipe.lpush(Config.KEY_HOT_WINDOW, msg_json)
    pipe.ltrim(Config.KEY_HOT_WINDOW, 0, Config.HOT_WINDOW_MAX - 1)  # 只保留前 200 条
    pipe.execute()


def hot_recent(n):
    """取最近 n 条热消息（List 头部是最新），返回原始 JSON 字符串列表。"""
    return get_redis().lrange(Config.KEY_HOT_WINDOW, 0, n - 1)


def hot_len():
    """返回热窗口当前长度（用于 F7 验收：必须 ≤ 200）。"""
    return get_redis().llen(Config.KEY_HOT_WINDOW)


# ======================================================================
# 4. 在线集合（Set）+ 5. 活跃时间映射（Hash）
# ======================================================================
def online_join(nick):
    """用户进入在线集合，并写入当前活跃时间戳。"""
    r = get_redis()
    pipe = r.pipeline()
    pipe.sadd(Config.KEY_ONLINE_SET, nick)
    pipe.hset(Config.KEY_ACTIVE_HASH, nick, _now())
    pipe.execute()


def online_heartbeat(nick):
    """每次发消息/访问页面都刷新活跃时间（心跳）。"""
    get_redis().hset(Config.KEY_ACTIVE_HASH, nick, _now())


def online_leave(nick):
    """登出：从在线集合移除，并删除活跃时间映射。"""
    r = get_redis()
    pipe = r.pipeline()
    pipe.srem(Config.KEY_ONLINE_SET, nick)
    pipe.hdel(Config.KEY_ACTIVE_HASH, nick)
    pipe.execute()


def online_snapshot():
    """返回 (在线人数, 成员列表)，并顺带清理超时离线成员。

    判定规则：active 中时间戳 < now - 600s 的成员视为 10 分钟无活动，
    自动从在线集合移除（F5 验收）。
    """
    r = get_redis()
    online = set(r.smembers(Config.KEY_ONLINE_SET))
    active = r.hgetall(Config.KEY_ACTIVE_HASH)

    # 找出超时成员
    now = _now()
    stale = [n for n in online
             if n not in active or int(active[n]) < now - Config.ONLINE_TIMEOUT]

    if stale:
        pipe = r.pipeline()
        for n in stale:
            pipe.srem(Config.KEY_ONLINE_SET, n)
            pipe.hdel(Config.KEY_ACTIVE_HASH, n)
        pipe.execute()
        online -= set(stale)

    return len(online), sorted(online)


# ======================================================================
# 6. 刷屏限制（String + NX + EX）
# ======================================================================
def flood_try(nick, content):
    """同一昵称 + 同一内容在 FLOOD_WINDOW(120s) 内是否已发过。

    用 SET key value NX EX 120 单命令完成"判定 + 占位"：
      - key 不存在则写入成功，返回 (True, 0) 表示放行；
      - key 已存在则写入失败，返回 (False, ttl) 并给出剩余秒数。

    F4 验收：重复发送两次，第二次被拒且提示秒数正确。
    """
    r = get_redis()
    # key 含昵称 + 内容哈希，避免不同内容互相干扰
    key = Config.KEY_FLOOD + nick + ":" + str(hash(content) & 0xffffffff)
    ok = r.set(key, "1", nx=True, ex=Config.FLOOD_WINDOW)
    if ok:
        return True, 0
    ttl = r.ttl(key)
    return False, max(ttl, 1)


# ======================================================================
# 待归档队列（List）：可靠投递通道
# ======================================================================
def pending_push(msg_json):
    """发消息时入队（RPUSH 尾部），archiver 线程从头部取出落 MySQL。"""
    get_redis().rpush(Config.ARCHIVE_PENDING_KEY, msg_json)


def pending_pop_batch(n):
    """批量取走待归档消息（LPOP count 原子弹出，避免丢消息）。

    用 LPOP 的 count 形式而非 LRANGE+LTRIM，保证多线程下不重复、不丢失。
    """
    r = get_redis()
    items = r.lpop(Config.ARCHIVE_PENDING_KEY, n)
    return items or []


def pending_len():
    """返回待归档队列长度（对账时应为 0，表示全部已落库）。"""
    return get_redis().llen(Config.ARCHIVE_PENDING_KEY)


def _now():
    """当前 Unix 时间戳（秒）。"""
    return int(time.time())
