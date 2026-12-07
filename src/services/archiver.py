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


def start_worker():
    global _worker
    if _worker and _worker.is_alive():
        return
    _stop.clear()
    _worker = threading.Thread(target=_archive_loop, daemon=True, name="archiver")
    _worker.start()


def stop_worker():
    _stop.set()
    if _worker:
        _worker.join(timeout=3)
