# -*- coding: utf-8 -*-
"""Flask 应用入口（视图层）。

分层约束（指导书 4.2 / A1）：
  视图层只负责：页面渲染、Cookie 下发与读取、表单校验提示。
  严禁在本文件中直接 import redis 或 pymysql——一切读写经由服务层。
"""
from flask import Flask, render_template, request, redirect, make_response
from .config import Config
from .services import realtime, persistent, archiver


def create_app():
    """应用工厂：创建 Flask 实例、注册路由、启动归档与清理后台线程。"""
    app = Flask(__name__)
    app.secret_key = Config.SECRET_KEY

    # 启动两个后台 daemon 线程：
    #   archiver：把 Redis 待归档队列批量落 MySQL（写后异步落库）
    #   sweeper：定时清理 10 分钟超时的在线成员
    archiver.start_worker()

    # ------------------------------------------------------------------
    # 路径 1：登录页（GET 展示表单 / POST 提交昵称）
    # ------------------------------------------------------------------
    @app.route("/", methods=["GET", "POST"])
    def index():
        # 已有有效令牌直接进聊天室（避免重复登录）
        token = request.cookies.get(Config.COOKIE_NAME)
        nick = realtime.auth(token)
        if nick:
            return redirect("/chat")

        error = None
        if request.method == "POST":
            try:
                ip = request.remote_addr or ""
                # 实时服务层完成昵称占位 + 令牌签发 + 落库
                token, nick = realtime.login(request.form.get("nick", ""), ip)
                # Cookie 只存令牌，HttpOnly 防 XSS 读取
                resp = make_response(redirect("/chat"))
                resp.set_cookie(Config.COOKIE_NAME, token,
                                 max_age=Config.TOKEN_TTL, httponly=True)
                return resp
            except realtime.LoginError as e:
                error = e.msg  # 昵称重复 / 长度不合规
        return render_template("login.html", error=error)

    # ------------------------------------------------------------------
    # 路径 3：聊天室主页（读热消息 + 在线列表）
    # ------------------------------------------------------------------
    @app.route("/chat")
    def chat():
        token = request.cookies.get(Config.COOKIE_NAME)
        nick = realtime.auth(token)
        if not nick:
            return redirect("/")  # F2：令牌失效跳回登录页
        # 读热窗口最近 20 条（旁路缓存：只走 Redis，不回源 MySQL）
        messages = realtime.recent_messages(Config.HOT_FETCH)
        online_count, online_list = realtime.online_snapshot()
        return render_template(
            "chat.html",
            nick=nick,
            messages=messages,
            online_count=online_count,
            online_list=online_list,
            hot_size=realtime.hot_size(),
        )

    # ------------------------------------------------------------------
    # 路径 2：发送消息（POST 表单 / AJAX）
    # ------------------------------------------------------------------
    @app.route("/send", methods=["POST"])
    def send():
        token = request.cookies.get(Config.COOKIE_NAME)
        nick = realtime.auth(token)
        if not nick:
            return {"ok": False, "error": "登录已过期"}, 401
        try:
            realtime.send_message(nick, request.form.get("content", ""))
            return {"ok": True}
        except realtime.FloodError as e:
            # F4：120s 内重复内容被拒，返回 429 + 剩余秒数
            return {"ok": False, "error": e.msg, "remain": e.remain}, 429
        except realtime.LoginError as e:
            return {"ok": False, "error": e.msg}, 400

    # ------------------------------------------------------------------
    # 路径 4：历史翻页（走 MySQL，不走缓存）
    # ------------------------------------------------------------------
    @app.route("/history")
    def history():
        token = request.cookies.get(Config.COOKIE_NAME)
        nick = realtime.auth(token)
        if not nick:
            return redirect("/")
        cursor_ts = request.args.get("ts")
        cursor_id = request.args.get("id")
        try:
            # 游标分页：按 (created_at, idempotency_key) 降序，每页 20 条
            rows, next_cursor = persistent.history_page(
                cursor_ts, cursor_id, Config.HISTORY_PAGE)
            db_error = None
        except Exception as e:
            # 路径 6 故障分支：MySQL 不可用时降级提示，而不是 500 报错
            rows, next_cursor = [], None
            db_error = (f"历史库暂不可用（MySQL 连接失败），实时聊天不受影响。"
                        f"可稍后重试。详情：{type(e).__name__}")
        return render_template(
            "history.html",
            nick=nick,
            rows=rows,
            next_cursor=next_cursor,
            is_first_page=(cursor_ts is None),
            db_error=db_error,
        )

    # ------------------------------------------------------------------
    # 路径 5：在线列表轮询接口（前端每 5s 调用一次）
    # ------------------------------------------------------------------
    @app.route("/online")
    def online():
        token = request.cookies.get(Config.COOKIE_NAME)
        nick = realtime.auth(token)
        if not nick:
            return {"ok": False}, 401
        count, members = realtime.online_snapshot()
        return {"ok": True, "count": count, "members": members}

    # ------------------------------------------------------------------
    # 路径 5：登出
    # ------------------------------------------------------------------
    @app.route("/logout", methods=["POST"])
    def logout():
        token = request.cookies.get(Config.COOKIE_NAME)
        nick = realtime.auth(token)
        if nick:
            realtime.logout(token, nick)          # 吊销令牌 + 清在线集合
            persistent.mark_offline(nick)           # MySQL 账号状态置为 offline
        resp = make_response(redirect("/"))
        resp.delete_cookie(Config.COOKIE_NAME)
        return resp

    # 健康检查（部署/调试用）
    @app.route("/healthz")
    def healthz():
        return {"ok": True}

    return app


# 模块级单例，供 flask run / python -m src.app 使用
app = create_app()


if __name__ == "__main__":
    # 开发模式启动；生产建议用 gunicorn（见 requirements.txt）
    app.run(host="127.0.0.1", port=5000, debug=False)
