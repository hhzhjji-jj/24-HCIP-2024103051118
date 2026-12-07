# -*- coding: utf-8 -*-
"""两个后台线程：
  1. archiver：把 Redis 待归档队列里的消息批量写进 MySQL（写后异步落库）。
  2. sweeper：每 60 秒清一次 10 分钟没动静的在线用户。
"""
import json
import time
import threading
from .. import redis_client as rc
from ..config import Config
from . import persistent


_stop = threading.Event()
_archiver = None
_sweeper = None


def _archive_loop():
    """不停从待归档队列取消息写 MySQL；失败的塞回队首，下一轮再试。"""
    while not _stop.is_set():
        try:
            batch = rc.pending_pop(Config.ARCHIVE_BATCH_SIZE)
        except Exception as e:
            print(f"[archiver] 取队列失败: {e}", flush=True)
            time.sleep(1.0)
            continue
        for item in batch:
            try:
                msg = json.loads(item)
                persistent.message_archive(msg)
            except Exception as e:
                print(f"[archiver] 落库失败，塞回队首: {e}", flush=True)
                try:
                    rc.r().lpush(Config.ARCHIVE_PENDING_KEY, item)
                except Exception:
                    pass
                time.sleep(0.2)
        time.sleep(Config.ARCHIVE_FLUSH_INTERVAL)


def _sweep_loop():
    """每 60 秒调一次在线列表，顺带把超时用户清掉。"""
    while not _stop.is_set():
        try:
            from . import realtime
            realtime.online_info()
        except Exception:
            pass
        # 分 10 段睡，方便随时退出
        for _ in range(10):
            if _stop.is_set():
                return
            time.sleep(6)


def start():
    """启动两个后台线程（已在跑就跳过）。"""
    global _archiver, _sweeper
    _stop.clear()
    if not (_archiver and _archiver.is_alive()):
        _archiver = threading.Thread(target=_archive_loop, daemon=True, name="archiver")
        _archiver.start()
    if not (_sweeper and _sweeper.is_alive()):
        _sweeper = threading.Thread(target=_sweep_loop, daemon=True, name="sweeper")
        _sweeper.start()


def stop():
    """停掉两个线程。"""
    _stop.set()
    if _archiver:
        _archiver.join(timeout=3)
    if _sweeper:
        _sweeper.join(timeout=3)
