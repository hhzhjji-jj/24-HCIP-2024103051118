# -*- coding: utf-8 -*-
"""实时服务层：昵称占位、令牌签发校验、热窗口读写、刷屏判定、在线集合与心跳。
本层不落库、不做历史分页（严格遵守 4.2 的分层职责）。"""
import uuid
import time
from .. import redis_client as rc
from ..config import Config


class LoginError(Exception):
    def __init__(self, msg):
        self.msg = msg


class FloodError(Exception):
    def __init__(self, msg, remain):
        self.msg = msg
        self.remain = remain


# ---------- 登录 ----------
def login(nick, ip):
    nick = (nick or "").strip()
    if not (Config.NICK_MIN <= len(nick) <= Config.NICK_MAX):
        raise LoginError(f"昵称长度须为 {Config.NICK_MIN}-{Config.NICK_MAX} 位")

    # A2：用 SADD 单命令完成"存在性判定 + 占位"，绝不先查后写
    if not rc.nick_claim(nick):
        raise LoginError(f"昵称「{nick}」已被占用，请更换")

    # 令牌签发（String + EX），Cookie 中只存令牌，不存昵称
    token = uuid.uuid4().hex
    rc.token_issue(token, nick)

    # 进入在线集合 + 写活跃时间
    rc.online_join(nick)

    # 登录审计 + 账号落库交给持久服务层；MySQL 不可用时降级放行（实时路径仍可用）
    try:
        from .persistent import audit_login, upsert_account
        upsert_account(nick)
        audit_login(nick, ip)
    except Exception:
        # 路径 6 故障分支：MySQL 挂了，Redis 会话照常建立，账号/审计稍后由恢复流程补
        pass

    return token, nick


def auth(token):
    """校验令牌。返回昵称或 None。"""
    if not token:
        return None
    return rc.token_validate(token)


def logout(token, nick):
    rc.token_revoke(token)
    rc.online_leave(nick)
    from .persistent import audit_logout
    audit_logout(nick, ip="")


# ---------- 发消息（实时路径）----------
def send_message(nick, content):
    content = (content or "").strip()
    if not content:
        raise LoginError("消息内容不能为空")
    if len(content) > Config.MSG_MAX_LEN:
        raise LoginError(f"消息不能超过 {Config.MSG_MAX_LEN} 字")

    # F4 限流：SET NX EX 单命令完成
    ok, remain = rc.flood_try(nick, content)
    if not ok:
        raise FloodError(f"120 秒内不能重复发送相同内容，请 {remain} 秒后再试", remain)

    # 幂等键：昵称 + 时间戳 + 随机后缀，保证 Redis 消息体与 MySQL 唯一索引共用同一值
    msg_id = f"{nick}:{int(time.time()*1000)}:{uuid.uuid4().hex[:6]}"
    msg = {
        "id": msg_id,
        "nick": nick,
        "content": content,
        "ts": int(time.time()),
    }
    import json
    msg_json = json.dumps(msg, ensure_ascii=False)

    # 写热窗口（List，自动 LTRIM 控长）
    rc.hot_push(msg_json)
    # 入待归档队列（可靠投递，重启不丢）
    rc.pending_push(msg_json)
    # 刷新心跳
    rc.online_heartbeat(nick)
    return msg


# ---------- 读热消息 ----------
def recent_messages(n=None):
    n = n or Config.HOT_FETCH
    import json
    raw = rc.hot_recent(n)
    return [json.loads(x) for x in raw]


# ---------- 在线 ----------
def online_snapshot():
    return rc.online_snapshot()


def hot_size():
    return rc.hot_len()
