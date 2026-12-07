# -*- coding: utf-8 -*-
"""MySQL 连接：基于 DB-API 的上下文连接，统一从 config 读取。"""
import pymysql
from pymysql.cursors import DictCursor
from .config import Config


def get_conn():
    return pymysql.connect(
        host=Config.MYSQL_HOST,
        port=Config.MYSQL_PORT,
        user=Config.MYSQL_USER,
        password=Config.MYSQL_PASSWORD,
        database=Config.MYSQL_DB,
        charset=Config.MYSQL_CHARSET,
        autocommit=False,
        cursorclass=DictCursor,
    )


def query_one(sql, args=None):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args or ())
            return cur.fetchone()
    finally:
        conn.close()


def query_all(sql, args=None):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args or ())
            return cur.fetchall()
    finally:
        conn.close()


def execute(sql, args=None):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            row = cur.execute(sql, args or ())
        conn.commit()
        return row
    except Exception:
        conn.rollback()
        raise
