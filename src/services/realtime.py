# -*- coding: utf-8 -*-
"""实时服务层：只管 Redis 上的实时状态（登录令牌、热消息、在线、限流）。

注意：本层不写 MySQL，落库由 archiver 后台线程完成。
"""
import uuid
import time
import json
from .. import redis_client as rc
from ..config import Config


class LoginError(Exception):
    """登录/发消息失败，带一句话提示。"""
    def __init__(self, msg):
        self.msg = msg


class FloodError(Exception):
    """刷屏限流失败，带剩余秒数。"""
    def __init__(self, msg, remain):
        self.msg = msg
        self.remain = remain


def login(nick, ip):
    """登录：校验昵称 → 占位 → 发令牌 → 上线 → 落库。"""
    nick = (nick or "").strip()
    if not (Config.NICK_MIN <= len(nick) <= Config.NICK_MAX):
        raise LoginError(f"昵称长度要 {Config.NICK_MIN}-{Config.NICK_MAX} 位")

    # SADD 单命令占位，并发下只有 1 个人能抢到
    if not rc.nick_try_claim(nick):
        raise LoginError(f"昵称「{nick}」已被占用")

    # 发个随机令牌，Cookie 里只存令牌
    token = uuid.uuid4().hex
    rc.token_save(token, nick)
    rc.online_join(nick)

    # 落库失败不影响登录（MySQL 挂了也能聊）
    try:
        from .persistent import account_save, audit_save
        account_save(nick)
        audit_save(nick, ip, "login")
    except Exception:
        pass

    return token, nick


def auth(token):
    """检查令牌还有效吗。返回昵称或 None。"""
    if not token:
        return None
    return rc.token_check(token)


def logout(token, nick):
    """登出：删令牌 + 下线 + 记审计。"""
    rc.token_del(token)
    rc.online_leave(nick)
    from .persistent import audit_save
    audit_save(nick, "", "logout")


def send_message(nick, content):
    """发消息：校验 → 限流 → 写热窗口 → 入待归档队列。整个过程只碰 Redis。"""
    content = (content or "").strip()
    if not content:
        raise LoginError("消息不能为空")
    if len(content) > Config.MSG_MAX_LEN:
        raise LoginError(f"消息不能超过 {Config.MSG_MAX_LEN} 字")

    # 120 秒内同内容不能再发
    ok, remain = rc.flood_pass(nick, content)
    if not ok:
        raise FloodError(f"120 秒内不能重复发同样内容，{remain} 秒后再试", remain)

    # 幂等键：昵称+时间戳+随机后缀，Redis 和 MySQL 共用同一个值
    msg = {
        "id": f"{nick}:{int(time.time()*1000)}:{uuid.uuid4().hex[:6]}",
        "nick": nick,
        "content": content,
        "ts": int(time.time()),
    }
    msg_json = json.dumps(msg, ensure_ascii=False)

    rc.hot_add(msg_json)       # 写热窗口（自动裁剪到 200 条）
    rc.pending_push(msg_json)  # 入队等 archiver 落 MySQL
    rc.online_heartbeat(nick)
    return msg


def recent_messages(n=None):
    """读热窗口最近 n 条，转成 dict 列表给模板用。"""
    n = n or Config.HOT_FETCH
    return [json.loads(x) for x in rc.hot_top(n)]


def online_info():
    """返回 (人数, 昵称列表)。"""
    return rc.online_list()


def hot_size():
    return rc.hot_count()
