# -*- coding: utf-8 -*-
"""MySQL 连接工具：短连接，每次用完就关。"""
import pymysql
from pymysql.cursors import DictCursor
from .config import Config


def get_conn():
    return pymysql.connect(
        host=Config.MYSQL_HOST, port=Config.MYSQL_PORT,
        user=Config.MYSQL_USER, password=Config.MYSQL_PASSWORD,
        database=Config.MYSQL_DB, charset=Config.MYSQL_CHARSET,
        autocommit=False, cursorclass=DictCursor,
    )


def query_one(sql, args=None):
    """查一行。"""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args or ())
            return cur.fetchone()
    finally:
        conn.close()


def query_all(sql, args=None):
    """查多行。"""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args or ())
            return cur.fetchall()
    finally:
        conn.close()


def execute(sql, args=None):
    """写操作（增删改），自动提交，失败回滚。"""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            n = cur.execute(sql, args or ())
        conn.commit()
        return n
    except Exception:
        conn.rollback()
        raise
