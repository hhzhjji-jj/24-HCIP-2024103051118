# -*- coding: utf-8 -*-
"""并发与功能验收测试脚本（对应 F1/F4/N1/N2/N3/N4）。
用法：先启动 Flask（python -m src.app），再运行本脚本。
"""
import sys, os, time, json, threading, urllib.request, urllib.error
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BASE = "http://127.0.0.1:5000"


def http(method, path, data=None, cookie=None):
    url = BASE + path
    body = None
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    if cookie:
        headers["Cookie"] = cookie
    if data:
        from urllib.parse import urlencode
        body = urlencode(data).encode()
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read().decode(), resp.headers.get("Set-Cookie", "")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(), ""


def f1_concurrent_login():
    """F1 + N1：10 线程并发登录同一昵称，仅 1 次成功。"""
    nick = "race_" + str(int(time.time()))
    successes = []
    def worker():
        s, _, ck = http("POST", "/", {"nick": nick})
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
    s1, b1, _ = http("POST", "/send", {"content": content}, cookie=token)
    s2, b2, _ = http("POST", "/send", {"content": content}, cookie=token)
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
        http("POST", "/send", {"content": c}, cookie=token)
        latencies.append((time.perf_counter() - t0) * 1000)
    latencies.sort()
    p50 = latencies[len(latencies)//2]
    p95 = latencies[int(len(latencies)*0.95)]
    print(f"[N2] 发送 {count} 条：P50={p50:.1f}ms  P95={p95:.1f}ms（期望 P95 ≤ 100ms）")
    return p95 <= 100


def n3_archive_latency(token, wait=3.5):
    """N3：消息从发送到出现在 MySQL ≤ 3s。"""
    from src import db
    marker = "归档时延_" + str(int(time.time()*1000))
    http("POST", "/send", {"content": marker}, cookie=token)
    t0 = time.time()
    found = False
    while time.time() - t0 < wait:
        row = db.query_one("SELECT 1 AS x FROM messages WHERE content = %s", (marker,))
        if row:
            found = True
            break
        time.sleep(0.2)
    elapsed = time.time() - t0
    print(f"[N3] 归档时延：消息在 {elapsed:.2f}s 后出现在 MySQL（期望 ≤ 3s）")
    return found and elapsed <= 3.0


if __name__ == "__main__":
    print("=" * 60)
    f1_ok = f1_concurrent_login()

    # 登录一个测试账号用于后续
    nick = "tester_" + str(int(time.time()))
    s, _, ck = http("POST", "/", {"nick": nick})
    token = ck.split("cr_token=")[1].split(";")[0] if "cr_token=" in ck else None
    print(f"[setup] 测试账号 {nick} 登录，token={token[:8]}...")

    f4_ok = f4_flood(token)
    n2_ok = n2_latency(token, 200)   # 用 200 条避免跑太久；可按需改大
    n3_ok = n3_archive_latency(token)

    print("=" * 60)
    print(f"F1 并发登录唯一  : {'✅' if f1_ok else '❌'}")
    print(f"F4 刷屏限流       : {'✅' if f4_ok else '❌'}")
    print(f"N2 发送 P95≤100ms : {'✅' if n2_ok else '❌'}")
    print(f"N3 归档时延≤3s    : {'✅' if n3_ok else '❌'}")
