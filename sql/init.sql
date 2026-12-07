-- =====================================================================
-- 项目一：用 Redis 开发一个聊天室网站
-- 建库建表脚本（MySQL 8.0，InnoDB，utf8mb4）
-- 直接执行：mysql -uroot -proot < sql/init.sql
-- =====================================================================

CREATE DATABASE IF NOT EXISTS chatroom
  DEFAULT CHARACTER SET utf8mb4
  DEFAULT COLLATE utf8mb4_unicode_ci;

USE chatroom;

-- ---------------------------------------------------------------------
-- 1) 账号表：昵称唯一约束是"唯一性"的最终裁决（F1）
-- ---------------------------------------------------------------------
DROP TABLE IF EXISTS accounts;
CREATE TABLE accounts (
  id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  nick          VARCHAR(32)      NOT NULL COMMENT '昵称',
  created_at    DATETIME         NOT NULL COMMENT '账号创建时间',
  last_login_at DATETIME         NULL     COMMENT '最近登录时间',
  status        VARCHAR(16)      NOT NULL DEFAULT 'offline' COMMENT 'online/offline',
  PRIMARY KEY (id),
  UNIQUE KEY uk_nick (nick)                 -- 唯一约束：昵称不重复的最终裁决
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='账号表（权威）';

-- ---------------------------------------------------------------------
-- 2) 消息表：幂等键唯一约束 + 时间索引 + (昵称,序号) 复合索引
-- ---------------------------------------------------------------------
DROP TABLE IF EXISTS messages;
CREATE TABLE messages (
  id               BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  idempotency_key  VARCHAR(128)    NOT NULL COMMENT '幂等键（与 Redis 消息体共用同一值）',
  nick             VARCHAR(32)     NOT NULL COMMENT '发送者昵称（冗余，避免跨库 JOIN）',
  content          VARCHAR(500)    NOT NULL COMMENT '消息内容',
  created_at       DATETIME        NOT NULL COMMENT '发送时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_idem (idempotency_key),                 -- 幂等：重复归档被丢弃
  KEY idx_created (created_at),                         -- 时间索引：历史翻页
  KEY idx_nick_seq (nick, idempotency_key)              -- 昵称+序号复合索引
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='消息表（权威冷区）';

-- ---------------------------------------------------------------------
-- 3) 审计表：登录/登出流水
-- ---------------------------------------------------------------------
DROP TABLE IF EXISTS audit_logs;
CREATE TABLE audit_logs (
  id         BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  nick       VARCHAR(32)  NOT NULL COMMENT '昵称',
  action     VARCHAR(16)  NOT NULL COMMENT 'login / logout',
  source_ip  VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '来源 IP',
  created_at DATETIME     NOT NULL COMMENT '动作时间',
  PRIMARY KEY (id),
  KEY idx_nick_time (nick, created_at)               -- 昵称+时间复合索引
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='登录审计表';
