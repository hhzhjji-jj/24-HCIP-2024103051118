# -*- coding: utf-8 -*-
"""Flask 应用入口。视图层职责：页面渲染、Cookie 下发/读取、表单校验提示。
A1 硬性约束：视图层不得出现任何存储客户端调用，一切读写经由服务层。"""
from flask import Flask, render_template, request, redirect, make_response, session
from .config import Config
from .services import realtime, persistent, archiver


def create_app():
    app = Flask(__name__)
    app.secret_key = Config.SECRET_KEY

    # 启动归档后台线程
    archiver.start_worker()

    # ---------- 登录页 ----------
    @app.route("/", methods=["GET", "POST"])
    def index():
        # 已有有效令牌直接进聊天室
        token = request.cookies.get(Config.COOKIE_NAME)
        nick = realtime.auth(token)
        if nick:
            return redirect("/chat")

        error = None
        if request.method == "POST":
            try:
                ip = request.remote_addr or ""
                token, nick = realtime.login(request.form.get("nick", ""), ip)
                resp = make_response(redirect("/chat"))
                resp.set_cookie(Config.COOKIE_NAME, token, max_age=Config.TOKEN_TTL, httponly=True)
                return resp
            except realtime.LoginError as e:
                error = e.msg
        return render_template("login.html", error=error)

    # ---------- 聊天室 ----------
    @app.route("/chat")
    def chat():
        token = request.cookies.get(Config.COOKIE_NAME)
        nick = realtime.auth(token)
        if not nick:
            return redirect("/")  # F2：令牌失效跳回登录页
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

    # ---------- 发送消息 ----------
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
            return {"ok": False, "error": e.msg, "remain": e.remain}, 429
        except realtime.LoginError as e:
            return {"ok": False, "error": e.msg}, 400

    # ---------- 历史翻页（走 MySQL）----------
    @app.route("/history")
    def history():
        token = request.cookies.get(Config.COOKIE_NAME)
        nick = realtime.auth(token)
        if not nick:
            return redirect("/")
        cursor_ts = request.args.get("ts")
        cursor_id = request.args.get("id")
        try:
            rows, next_cursor = persistent.history_page(cursor_ts, cursor_id, Config.HISTORY_PAGE)
            db_error = None
        except Exception as e:
            # 路径 6 故障分支：MySQL 不可用时降级提示，而不是 500 报错
            rows, next_cursor = [], None
            db_error = f"历史库暂不可用（MySQL 连接失败），实时聊天不受影响。可稍后重试。详情：{type(e).__name__}"
        return render_template(
            "history.html",
            nick=nick,
            rows=rows,
            next_cursor=next_cursor,
            is_first_page=(cursor_ts is None),
            db_error=db_error,
        )

    # ---------- 在线列表（轮询接口）----------
    @app.route("/online")
    def online():
        token = request.cookies.get(Config.COOKIE_NAME)
        nick = realtime.auth(token)
        if not nick:
            return {"ok": False}, 401
        count, members = realtime.online_snapshot()
        return {"ok": True, "count": count, "members": members}

    # ---------- 登出 ----------
    @app.route("/logout", methods=["POST"])
    def logout():
        token = request.cookies.get(Config.COOKIE_NAME)
        nick = realtime.auth(token)
        if nick:
            realtime.logout(token, nick)
            persistent.mark_offline(nick)
        resp = make_response(redirect("/"))
        resp.delete_cookie(Config.COOKIE_NAME)
        return resp

    # ---------- 健康检查 ----------
    @app.route("/healthz")
    def healthz():
        return {"ok": True}

    return app


app = create_app()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
