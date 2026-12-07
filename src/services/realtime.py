# -*- coding: utf-8 -*-
"""实时服务层。

职责（指导书 4.2）：
  - 昵称占位、令牌签发与校验
  - 热消息窗口读写
  - 刷屏判定（限流）
  - 在线集合与心跳

禁止事项：
  - 本层不落库、不做历史分页（历史翻页走持久服务层）
"""
import uuid
import time
import json
from .. import redis_client as rc
from ..config import Config


class LoginError(Exception):
    """登录/发送相关的业务错误，携带可读中文消息。"""
    def __init__(self, msg):
        self.msg = msg


class FloodError(Exception):
    """刷屏限流错误：携带错误消息与剩余秒数（F4 验收）。"""
    def __init__(self, msg, remain):
        self.msg = msg
        self.remain = remain


# ======================================================================
# 路径 1：登录
# ======================================================================
def login(nick, ip):
    """登录主流程：昵称校验 → 原子占位 → 签发令牌 → 入在线集合 → 落库。

    并发正确性（F1/N1）：
      昵称占位用 SADD 单命令完成"存在性判定 + 写入"，10 个线程并发
      SADD 同一昵称只会有 1 个返回 1，其余返回 0 被拒绝。
    """
    nick = (nick or "").strip()
    if not (Config.NICK_MIN <= len(nick) <= Config.NICK_MAX):
        raise LoginError(f"昵称长度须为 {Config.NICK_MIN}-{Config.NICK_MAX} 位")

    # A2：SADD 原子占位，绝不先查后写
    if not rc.nick_claim(nick):
        raise LoginError(f"昵称「{nick}」已被占用，请更换")

    # 签发令牌：UUID hex 作为 key，Cookie 中只存令牌不存昵称
    token = uuid.uuid4().hex
    rc.token_issue(token, nick)

    # 进入在线集合 + 写活跃时间
    rc.online_join(nick)

    # 账号落库 + 登录审计交给持久服务层；
    # MySQL 不可用时降级放行（路径 6 故障分支），实时路径仍可用
    try:
        from .persistent import audit_login, upsert_account
        upsert_account(nick)
        audit_login(nick, ip)
    except Exception:
        pass  # MySQL 挂了，Redis 会话照常建立，恢复后由补写流程兜底

    return token, nick


def auth(token):
    """校验令牌。返回昵称或 None（None 表示未登录/已过期，需跳回登录页）。"""
    if not token:
        return None
    return rc.token_validate(token)


def logout(token, nick):
    """登出：吊销令牌 + 清在线集合 + 写登出审计。"""
    rc.token_revoke(token)
    rc.online_leave(nick)
    from .persistent import audit_logout
    audit_logout(nick, ip="")


# ======================================================================
# 路径 2：发送消息
# ======================================================================
def send_message(nick, content):
    """发消息主流程：内容校验 → 限流判定 → 写热窗口 → 入待归档队列。

    性能（N2）：整个实时路径只操作 Redis，不碰 MySQL，因此 P95 ≤ 100ms
    且不随历史量增长。
    """
    content = (content or "").strip()
    if not content:
        raise LoginError("消息内容不能为空")
    if len(content) > Config.MSG_MAX_LEN:
        raise LoginError(f"消息不能超过 {Config.MSG_MAX_LEN} 字")

    # F4 限流：SET NX EX 120 单命令完成判定与占位
    ok, remain = rc.flood_try(nick, content)
    if not ok:
        raise FloodError(f"120 秒内不能重复发送相同内容，请 {remain} 秒后再试", remain)

    # 幂等键：昵称 + 毫秒时间戳 + 随机后缀
    # 该值同时作为 Redis 消息体 id 与 MySQL messages.idempotency_key，
    # 重复归档被 MySQL 唯一索引丢弃（满足 5.3 幂等要求）
    msg_id = f"{nick}:{int(time.time()*1000)}:{uuid.uuid4().hex[:6]}"
    msg = {
        "id": msg_id,
        "nick": nick,
        "content": content,
        "ts": int(time.time()),
    }
    msg_json = json.dumps(msg, ensure_ascii=False)

    # 写热窗口（LPUSH + LTRIM 自动控长到 200）
    rc.hot_push(msg_json)
    # 入待归档队列（RPUSH 尾部，archiver 从头部取出）
    rc.pending_push(msg_json)
    # 刷新心跳
    rc.online_heartbeat(nick)
    return msg


# ======================================================================
# 路径 3：读热消息
# ======================================================================
def recent_messages(n=None):
    """读取热窗口最近 n 条，返回 dict 列表（供模板渲染）。"""
    n = n or Config.HOT_FETCH
    raw = rc.hot_recent(n)
    return [json.loads(x) for x in raw]


# ======================================================================
# 路径 5：在线快照
# ======================================================================
def online_snapshot():
    """返回 (在线人数, 成员列表)，内部顺带清理超时成员。"""
    return rc.online_snapshot()


def hot_size():
    """返回热窗口当前长度（模板底部展示用，F7 验收）。"""
    return rc.hot_len()
