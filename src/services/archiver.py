# -*- coding: utf-8 -*-
"""归档机制：后台线程把 Redis 待归档队列批量、幂等地写入 MySQL（Write-Behind）。
- 不修改热窗口内容
- 靠幂等键唯一索引去重
- 落地时延目标 < 3s（N3）"""
import json
import time
import threading
from .. import redis_client as rc
from ..config import Config
from . import persistent


_worker = None
_stop = threading.Event()


def _archive_loop():
    while not _stop.is_set():
        try:
            batch = rc.pending_pop_batch(Config.ARCHIVE_BATCH_SIZE)
        except Exception:
            # Redis 暂时不可用，退避后重试
            time.sleep(1.0)
            continue

        for item in batch:
            try:
                msg = json.loads(item)
                persistent.archive_message(msg)
            except Exception:
                # 单条失败：塞回队列头部，等待下一轮重试（不丢消息）
                try:
                    r = rc.get_redis()
                    r.lpush(Config.ARCHIVE_PENDING_KEY, item)
                except Exception:
                    pass
                time.sleep(0.2)
        time.sleep(Config.ARCHIVE_FLUSH_INTERVAL)


def _sweep_loop():
    """F5 定时清理线程：每 60s 扫描一次在线集合，把 10 分钟无活动的成员清掉。"""
    while not _stop.is_set():
        try:
            from . import realtime
            realtime.online_snapshot()   # 该函数内部会顺带清理超时成员
        except Exception:
            pass
        # 分 10 段等待，便于快速响应 stop
        for _ in range(10):
            if _stop.is_set():
                return
            time.sleep(6)


_sweeper = None


def start_worker():
    global _worker, _sweeper
    _stop.clear()
    if not (_worker and _worker.is_alive()):
        _worker = threading.Thread(target=_archive_loop, daemon=True, name="archiver")
        _worker.start()
    if not (_sweeper and _sweeper.is_alive()):
        _sweeper = threading.Thread(target=_sweep_loop, daemon=True, name="sweeper")
        _sweeper.start()


def stop_worker():
    _stop.set()
    if _worker:
        _worker.join(timeout=3)
    if _sweeper:
        _sweeper.join(timeout=3)
