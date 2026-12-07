# -*- coding: utf-8 -*-
"""归档机制 + 定时清理线程（写后异步落库 Write-Behind）。

两个 daemon 后台线程：
  1. archiver：把 Redis 待归档队列（cr:msg:pending）批量、幂等地写入 MySQL。
     - 不修改热窗口内容
     - 落地时延目标 < 3s（N3）
     - 单条失败塞回队列头部，等待下一轮重试（不丢消息）

  2. sweeper：每 60s 扫描一次在线集合，把 10 分钟无活动的成员清掉（F5）。
"""
import json
import time
import threading
from .. import redis_client as rc
from ..config import Config
from . import persistent


# 全局停止信号：所有后台线程循环都检查这个 Event
_stop = threading.Event()
_worker = None     # archiver 线程句柄
_sweeper = None    # sweeper 线程句柄


# ======================================================================
# archiver：归档主循环
# ======================================================================
def _archive_loop():
    """archiver 主循环：批量取待归档消息 → 逐条落 MySQL → 失败重试。"""
    while not _stop.is_set():
        # 从队列头部批量弹出（LPOP count 原子操作）
        try:
            batch = rc.pending_pop_batch(Config.ARCHIVE_BATCH_SIZE)
        except Exception:
            # Redis 暂时不可用，退避后重试（不丢消息）
            time.sleep(1.0)
            continue

        for item in batch:
            try:
                msg = json.loads(item)
                persistent.archive_message(msg)   # 幂等写 MySQL
            except Exception:
                # 单条归档失败：塞回队列头部，下一轮重试（保证不丢）
                try:
                    r = rc.get_redis()
                    r.lpush(Config.ARCHIVE_PENDING_KEY, item)
                except Exception:
                    pass
                time.sleep(0.2)

        # 每批最多 1s 刷一次，保证 N3 落地时延 ≤ 3s
        time.sleep(Config.ARCHIVE_FLUSH_INTERVAL)


# ======================================================================
# sweeper：定时清理超时在线成员
# ======================================================================
def _sweep_loop():
    """sweeper 主循环：每 60s 调一次 online_snapshot，顺带清理 10 分钟超时成员。"""
    while not _stop.is_set():
        try:
            from . import realtime
            realtime.online_snapshot()   # 该函数内部会清理超时成员
        except Exception:
            pass
        # 分 10 段等待，每段 6s，便于快速响应 stop 信号（最长 60s 扫一次）
        for _ in range(10):
            if _stop.is_set():
                return
            time.sleep(6)


# ======================================================================
# 生命周期管理
# ======================================================================
def start_worker():
    """启动 archiver 与 sweeper 两个后台线程（幂等：已在跑则跳过）。"""
    global _worker, _sweeper
    _stop.clear()
    if not (_worker and _worker.is_alive()):
        _worker = threading.Thread(target=_archive_loop, daemon=True, name="archiver")
        _worker.start()
    if not (_sweeper and _sweeper.is_alive()):
        _sweeper = threading.Thread(target=_sweep_loop, daemon=True, name="sweeper")
        _sweeper.start()


def stop_worker():
    """停止所有后台线程（优雅退出，最多等 3s）。"""
    _stop.set()
    if _worker:
        _worker.join(timeout=3)
    if _sweeper:
        _sweeper.join(timeout=3)
