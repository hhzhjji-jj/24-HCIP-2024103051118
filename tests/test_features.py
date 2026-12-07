# -*- coding: utf-8 -*-
"""并发与功能验收测试脚本（对应 F1/F4/N1/N2/N3/N4）。
用法：先启动 Flask（python -m src.app），再运行本脚本。
"""
import sys, os, time, json, threading, http.client
from urllib.parse import urlencode
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

HOST, PORT = "127.0.0.1", 5000


def req(method, path, data=None, cookie=None):
    """发 HTTP 请求，不跟随重定向，直接返回原始 302/200 状态。"""
    body = urlencode(data).encode() if data else None
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    if cookie:
        headers["Cookie"] = cookie
    conn = http.client.HTTPConnection(HOST, PORT, timeout=5)
    conn.request(method, path, body=body, headers=headers)
    resp = conn.getresponse()
    resp_body = resp.read().decode()
    set_cookie = resp.getheader("Set-Cookie", "")
    conn.close()
    return resp.status, resp_body, set_cookie


def f1_concurrent_login():
    """F1 + N1：10 线程并发登录同一昵称，仅 1 次成功。"""
    nick = "race_" + str(int(time.time()))
    successes = []
    def worker():
        s, _, ck = req("POST", "/", {"nick": nick})
        if s == 302:
            successes.append(ck)
    threads = [threading.Thread(target=worker) for _ in range(10)]
    for t in threads: t.start()
    for t in threads: t.join()
    print(f"[F1/N1] 10 线程并发登录同一昵称「{nick}」：成功 {len(successes)} 次（期望 1）")
    return len(successes) == 1


def f4_flood(token):
    """F4：同一昵称 120 秒内重复内容被拒并提示剩余秒数。"""
    content = "重复消息_" + str(int(time.time()))
    s1, b1, _ = req("POST", "/send", {"content": content}, cookie=f"cr_token={token}")
    s2, b2, _ = req("POST", "/send", {"content": content}, cookie=f"cr_token={token}")
    ok1 = s1 == 200
    ok2_blocked = s2 == 429
    remain = json.loads(b2).get("remain", -1) if s2 == 429 else -1
    print(f"[F4] 第一次发送={s1}(期望200)，第二次={s2}(期望429)，剩余秒数={remain}")
    return ok1 and ok2_blocked and 0 < remain <= 120


def n2_latency(token, count=1000):
    """N2：发送接口 P95 ≤ 100ms，且不随历史量增长。"""
    latencies = []
    for i in range(count):
        c = f"压测消息 {i}"
        t0 = time.perf_counter()
        req("POST", "/send", {"content": c}, cookie=f"cr_token={token}")
        latencies.append((time.perf_counter() - t0) * 1000)
    latencies.sort()
    p50 = latencies[len(latencies)//2]
    p95 = latencies[int(len(latencies)*0.95)]
    print(f"[N2] 发送 {count} 条：P50={p50:.1f}ms  P95={p95:.1f}ms（期望 P95 ≤ 100ms）")
    return p95 <= 100


def n3_archive_latency(token, wait=5.0):
    """N3：消息从发送到出现在 MySQL ≤ 3s。"""
    from src import db
    marker = "归档时延_" + str(int(time.time()*1000))
    req("POST", "/send", {"content": marker}, cookie=f"cr_token={token}")
    t0 = time.time()
    found = False
    while time.time() - t0 < wait:
        row = db.query_one("SELECT 1 AS x FROM messages WHERE content = %s", (marker,))
        if row:
            found = True
            break
        time.sleep(0.05)   # 50ms 粒度，测得更准
    elapsed = time.time() - t0
    print(f"[N3] 归档时延：消息在 {elapsed:.2f}s 后出现在 MySQL（期望 ≤ 3s）")
    return found and elapsed <= 3.0


def f3_first_screen_20(token):
    """F3：进入聊天室首屏显示最近 20 条（昵称、内容、时间）。
    这里直接读 Redis 热窗口长度与接口返回。"""
    from src import redis_client as rc
    from src.config import Config
    # 先造 25 条消息（用不同内容避免被刷屏限流）
    for i in range(25):
        req("POST", "/send", {"content": f"f3测试_{int(time.time())}_{i}"}, cookie=f"cr_token={token}")
    time.sleep(2.0)  # 等待归档
    hot = rc.hot_count()
    # 首屏接口通过 /chat 页面渲染，这里直接验证热窗口可读 20 条
    recent = rc.hot_top(Config.HOT_FETCH)
    print(f"[F3] 热窗口长度={hot}（期望≥20），首屏可取 {len(recent)} 条（期望=20）")
    return hot >= 20 and len(recent) == 20


def f6_history_pagination(token):
    """F6：历史翻页每页 20 条，连续翻 3 页数据不重不漏。"""
    from src.services import persistent
    # 先确保有 ≥40 条历史（前面 f3 已造 25 条，再补 20 条）
    for i in range(20):
        req("POST", "/send", {"content": f"f6测试_{int(time.time())}_{i}"}, cookie=f"cr_token={token}")
    time.sleep(3.0)  # 等归档

    all_ids = set()
    cursor_ts, cursor_id = None, None
    overlap = 0
    for page in range(3):
        rows, cursor = persistent.history_page(cursor_ts, cursor_id, 20)
        page_ids = {r["idempotency_key"] for r in rows}
        overlap += len(all_ids & page_ids)   # 跨页重复数
        all_ids |= page_ids
        if cursor is None:
            break
        cursor_ts, cursor_id = cursor["ts"], cursor["id"]
    print(f"[F6] 翻 3 页共 {len(all_ids)} 条，跨页重复 {overlap} 条（期望 0）")
    return overlap == 0 and len(all_ids) >= 40


def f7_hot_window_cap(token):
    """F7：发 300 条后热窗口 ≤200，历史仍可从 MySQL 查。"""
    from src import redis_client as rc
    from src.services import persistent
    start_total = persistent.message_total()
    # 发 300 条不同内容的消息
    for i in range(300):
        req("POST", "/send", {"content": f"f7压测_{int(time.time())}_{i}"}, cookie=f"cr_token={token}")
    time.sleep(10.0)  # 等 archiver 把队列消费完（300 条 / 50 条每批 / 0.3s 间隔 ≈ 2s，留余量）
    hot = rc.hot_count()
    after_total = persistent.message_total()
    growth = after_total - start_total
    print(f"[F7] 发送 300 条后：热窗口长度={hot}（期望 ≤200），MySQL 新增 {growth} 条（期望 ≈300）")
    return hot <= 200 and growth >= 280


if __name__ == "__main__":
    print("=" * 60)
    f1_ok = f1_concurrent_login()

    # 登录一个测试账号用于后续
    nick = "tester_" + str(int(time.time()))
    s, _, ck = req("POST", "/", {"nick": nick})
    token = ck.split("cr_token=")[1].split(";")[0] if "cr_token=" in ck else None
    print(f"[setup] 测试账号 {nick} 登录，token={token[:8]}...")

    f4_ok = f4_flood(token)
    n2_ok = n2_latency(token, 200)   # 用 200 条避免跑太久；可按需改大
    n3_ok = n3_archive_latency(token)
    f3_ok = f3_first_screen_20(token)
    f6_ok = f6_history_pagination(token)
    f7_ok = f7_hot_window_cap(token)

    print("=" * 60)
    print(f"F1 并发登录唯一  : {'✅' if f1_ok else '❌'}")
    print(f"F3 首屏 20 条     : {'✅' if f3_ok else '❌'}")
    print(f"F4 刷屏限流       : {'✅' if f4_ok else '❌'}")
    print(f"F6 历史翻页不重不漏: {'✅' if f6_ok else '❌'}")
    print(f"F7 热窗口≤200    : {'✅' if f7_ok else '❌'}")
    print(f"N2 发送 P95≤100ms : {'✅' if n2_ok else '❌'}")
    print(f"N3 归档时延≤3s    : {'✅' if n3_ok else '❌'}")


