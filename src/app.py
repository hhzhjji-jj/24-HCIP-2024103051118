# -*- coding: utf-8 -*-
"""Flask 路由（视图层）。只负责：渲染页面、读写 Cookie、表单提示。
本文件不直接连 Redis 或 MySQL，全部调用服务层。
"""
from flask import Flask, render_template, request, redirect, make_response
from .config import Config
from .services import realtime, persistent, archiver


def create_app():
    app = Flask(__name__)
    app.secret_key = Config.SECRET_KEY
    archiver.start()   # 启动归档 + 清理两个后台线程

    # ---- 登录页 ----
    @app.route("/", methods=["GET", "POST"])
    def index():
        # 有有效令牌就直接进聊天室
        nick = realtime.auth(request.cookies.get(Config.COOKIE_NAME))
        if nick:
            return redirect("/chat")

        error = None
        if request.method == "POST":
            try:
                token, nick = realtime.login(
                    request.form.get("nick", ""), request.remote_addr or "")
                resp = make_response(redirect("/chat"))
                resp.set_cookie(Config.COOKIE_NAME, token,
                                 max_age=Config.TOKEN_TTL, httponly=True)
                return resp
            except realtime.LoginError as e:
                error = e.msg
        return render_template("login.html", error=error)

    # ---- 聊天室主页 ----
    @app.route("/chat")
    def chat():
        nick = realtime.auth(request.cookies.get(Config.COOKIE_NAME))
        if not nick:
            return redirect("/")   # 令牌过期，回登录页
        messages = realtime.recent_messages(Config.HOT_FETCH)
        count, members = realtime.online_info()
        return render_template("chat.html",
                               nick=nick, messages=messages,
                               online_count=count, online_list=members,
                               hot_size=realtime.hot_size())

    # ---- 发消息 ----
    @app.route("/send", methods=["POST"])
    def send():
        nick = realtime.auth(request.cookies.get(Config.COOKIE_NAME))
        if not nick:
            return {"ok": False, "error": "登录过期"}, 401
        try:
            realtime.send_message(nick, request.form.get("content", ""))
            return {"ok": True}
        except realtime.FloodError as e:
            return {"ok": False, "error": e.msg, "remain": e.remain}, 429
        except realtime.LoginError as e:
            return {"ok": False, "error": e.msg}, 400

    # ---- 历史消息（走 MySQL）----
    @app.route("/history")
    def history():
        nick = realtime.auth(request.cookies.get(Config.COOKIE_NAME))
        if not nick:
            return redirect("/")
        ts = request.args.get("ts")
        idx = request.args.get("id")
        try:
            rows, cursor = persistent.history_page(ts, idx, Config.HISTORY_PAGE)
            db_error = None
        except Exception as e:
            # MySQL 挂了：降级提示，不报错
            rows, cursor = [], None
            db_error = f"历史库暂时连不上（实时聊天不受影响）：{type(e).__name__}"
        return render_template("history.html", nick=nick, rows=rows,
                               next_cursor=cursor, is_first_page=(ts is None),
                               db_error=db_error)

    # ---- 在线列表（前端轮询）----
    @app.route("/online")
    def online():
        nick = realtime.auth(request.cookies.get(Config.COOKIE_NAME))
        if not nick:
            return {"ok": False}, 401
        count, members = realtime.online_info()
        return {"ok": True, "count": count, "members": members}

    # ---- 登出 ----
    @app.route("/logout", methods=["POST"])
    def logout():
        token = request.cookies.get(Config.COOKIE_NAME)
        nick = realtime.auth(token)
        if nick:
            realtime.logout(token, nick)
            persistent.account_offline(nick)
        resp = make_response(redirect("/"))
        resp.delete_cookie(Config.COOKIE_NAME)
        return resp

    @app.route("/healthz")
    def healthz():
        return {"ok": True}

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
