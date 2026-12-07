# -*- coding: utf-8 -*-
"""MySQL 连接与轻量查询封装（持久服务层使用）。

设计说明：
  - 每次操作新建连接、用完即关（短连接），避免线程间共享连接的并发问题。
  - 查询统一返回 DictCursor，方便按字段名取值。
  - 写操作自动 commit；异常时 rollback，保证事务边界清晰。
"""
import pymysql
from pymysql.cursors import DictCursor
from .config import Config


def get_conn():
    """创建一个 MySQL 连接（短连接，调用方负责关闭）。"""
    return pymysql.connect(
        host=Config.MYSQL_HOST,
        port=Config.MYSQL_PORT,
        user=Config.MYSQL_USER,
        password=Config.MYSQL_PASSWORD,
        database=Config.MYSQL_DB,
        charset=Config.MYSQL_CHARSET,
        autocommit=False,          # 显式控制事务
        cursorclass=DictCursor,    # 返回字典形式的行
    )


def query_one(sql, args=None):
    """查询单行，返回 dict 或 None。"""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args or ())
            return cur.fetchone()
    finally:
        conn.close()


def query_all(sql, args=None):
    """查询多行，返回 dict 列表。"""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args or ())
            return cur.fetchall()
    finally:
        conn.close()


def execute(sql, args=None):
    """执行写操作（INSERT/UPDATE/DELETE），自动提交；失败回滚。返回受影响行数。"""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            row = cur.execute(sql, args or ())
        conn.commit()
        return row
    except Exception:
        conn.rollback()
        raise
