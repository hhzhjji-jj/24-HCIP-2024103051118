# 项目一：用 Redis 开发一个聊天室网站

> 计算机学院《酒店卡口基于 NoSQL 数据库检索技术项目实践》整周实训 · 项目一
> 数据存储组合：**MySQL 8.0（权威持久层）+ Redis 5.0（实时缓存与状态层）**

## 一、项目简介

面向 50 人以内的内部聊天室。用户输入昵称即可进入，页面展示最近消息与在线人数；同一昵称短时间内不能重复发送相同内容；内存中数据量可控，更早的消息仍可翻查；服务或缓存重启后历史消息不丢。实时与持久两种需求压在同一条功能路径上，因此引入双库协作。

## 二、采用的架构类型

**分层单体架构（Layered Monolith）+ 旁路缓存（Cache-Aside）+ 热冷分层存储（Hot-Cold Tiering）**

```
浏览器 ──▶ 视图层（Flask 路由 / Jinja2 模板）
              │  仅渲染 + Cookie + 表单校验（不连存储）
              ▼
        实时服务层（realtime）          持久服务层（persistent）
        昵称占位 / 令牌 / 热窗口          账号落库 / 消息归档 / 审计 / 历史分页
        刷屏限流 / 在线集合 / 心跳            ▲
              │                              │
              ▼                              │
        Redis（热区，可重建）           MySQL（冷区，权威）
              │                              ▲
              └──── 归档机制（archiver 后台线程）┘
                   批量 + 幂等写后异步落库（Write-Behind）
```

## 三、数据架构说明

### 3.1 分层职责（严格遵守指导书 4.2）

| 层/组件 | 职责 | 禁止事项 |
|---|---|---|
| 视图层 | 页面渲染、Cookie 下发与读取、表单校验提示 | 不得直接连接 Redis 或 MySQL |
| 实时服务层 | 昵称占位、令牌签发校验、热消息读写、刷屏判定、在线集合与心跳 | 不落库，不做历史分页 |
| 持久服务层 | 账号落库、消息归档、登录审计、历史分页查询 | 不参与毫秒级限流判定 |
| 归档机制 | Redis 新增消息批量、幂等地写入 MySQL | 不修改热窗口内容 |
| Redis 热区 | 当前会话、最近 200 条消息、在线状态、限流标记 | 不作唯一数据源 |
| MySQL 冷区 | 历史消息、账号、审计日志 | 不承担实时判定 |

### 3.2 MySQL 三张核心表（sql/init.sql 可直接执行）

| 表 | 关键字段 | 约束 |
|---|---|---|
| `accounts` | nick, created_at, last_login_at, status | **nick 唯一**（唯一性的最终裁决） |
| `messages` | idempotency_key, nick, content, created_at | **幂等键唯一**、时间索引、(nick, idempotency_key) 复合索引 |
| `audit_logs` | nick, action, source_ip, created_at | (nick, created_at) 复合索引 |

### 3.3 Redis 六类 key（统一 `cr:` 前缀）

| key 语义 | 类型 | 用途 | 过期策略 | 能否重建 |
|---|---|---|---|---|
| `cr:nicks` | Set | 昵称原子去重 | 不过期 | ✅ 从 accounts 全量重建 |
| `cr:token:*` | String | 登录态校验 | **必须带 EX（30 分钟）** | ❌ 需重新登录 |
| `cr:msg:hot` | List | 最近消息顺序读写 | LTRIM 控长到 200 | ✅ 从 messages 最近 200 条重建 |
| `cr:online` | Set | 在线人数与成员 | 定时清理 | ❌ 易失状态 |
| `cr:active` | Hash | 昵称→最近活跃时间 | 定时清理 | ❌ 易失状态 |
| `cr:flood:*` | String | 重复内容判定 | EX=120s | 不需要 |

**为什么不能只用 Redis**（A4 报告结论）：
1. **唯一性约束**：Redis Set 占位在进程重启/被清空后无法兜底，MySQL 唯一索引才是最终裁决；
2. **历史翻查**：Redis 热窗口只保留 200 条，更早消息必须靠 MySQL 时间索引游标分页；
3. **内存成本**：全量消息放内存成本高且无法持久，MySQL 磁盘存储更便宜可靠。

### 3.4 六条数据流向（详见 docs/architecture.md）

1. **登录**：`SADD cr:nicks` 单命令原子占位 → 签发 `cr:token:*`（EX 30min）→ Cookie 只存令牌 → 账号 UPSERT 落 MySQL → 审计写流水。
2. **发送消息**：先 `SET flood:* NX EX 120` 限流判定 → `LPUSH cr:msg:hot` + `LTRIM 199` 控长 → `RPUSH cr:msg:pending` 入队 → 立即返回成功；后台 archiver 批量落库。
3. **读热消息**：`LRANGE cr:msg:hot 0 19`（20 条），为空不回源（实时层不回源，首屏即为热窗口）。
4. **读历史消息**：只走 MySQL，按 `(created_at, idempotency_key)` 游标分页，**不走缓存**（避免把全量历史灌回内存）。
5. **在线与登出**：`cr:online`(Set) + `cr:active`(Hash) 维护；10 分钟无活动视为离线；登出删令牌 + 清在线集合 + 标记账号 offline。
6. **故障分支**：见 docs/architecture.md 第 6 节（Redis 被清空→重建脚本；MySQL 不可用→降级放行 + 页面提示）。

### 3.5 一致性与恢复

| 场景 | 处理 | 验收判据 |
|---|---|---|
| Redis 被清空 | `scripts/rebuild_redis.py` 重建昵称集合 + 最近 200 条热消息 | `scripts/reconcile.py` 差异为 0 |
| 归档中断 | 待归档队列 `cr:msg:pending` 持久保存，worker 重启后追平 | 总条数 = 发送数 |
| 发送后进程被杀 | 丢失窗口 = 未被 worker 取走的队列消息（秒级） | 报告量化丢失条数与时间窗 |
| MySQL 不可用 | 实时路径仍可发消息（先写 Redis），页面提示"历史暂不可查" | 现场演示降级提示 |

## 四、运行步骤

### 1. 环境准备
- Python 3.8+、MySQL 8.0（本地 root 密码见 .env，默认 `123456`）、Redis 5.0+（localhost:6379）

### 2. 建库建表
```bash
mysql -uroot -proot < sql/init.sql
```

### 3. 安装依赖
```bash
pip install -r requirements.txt
```

### 4. 启动应用
```bash
python -m src.app
# 浏览器打开 http://127.0.0.1:5000
```

### 5. 验证与测试
```bash
# 并发/功能验收（先启动应用再跑）
python tests/test_features.py

# Redis 被清空后重建
python scripts/rebuild_redis.py

# 对账（验收：差异为 0）
python scripts/reconcile.py
```

## 五、Trae 使用说明
- 全程在 Trae 内置终端执行：创建虚拟环境、`pip install`、`python -m src.app` 启动、运行测试脚本；
- 编码在 Trae 编辑器内完成，可用 AI 对话辅助，但生成代码必须能本人解释（答辩抽查）；
- 版本管理在 Trae 源代码管理面板完成暂存/提交/推送，提交信息带 `feat:`/`fix:`/`docs:`/`refactor:` 前缀。

## 六、验收对照表

| 编号 | 需求 | 实现位置 | 验收方式 |
|---|---|---|---|
| F1 | 昵称登录，并发仅 1 次成功 | `realtime.login` + `SADD` 原子占位 + MySQL `uk_nick` | `tests/test_features.py` 的 `f1_concurrent_login` |
| F2 | 30 分钟无操作需重新登录 | `cr:token:*` EX=1800，删除令牌跳回登录页 | 删 Cookie 访问 `/chat` |
| F3 | 首屏显示最近 20 条 | `LRANGE cr:msg:hot 0 19` | 造 30 条看首屏 |
| F4 | 120s 内重复内容被拒并提示剩余秒数 | `SET flood:* NX EX 120` | `tests` 的 `f4_flood` |
| F5 | 在线人数与列表，10 分钟超时 | `cr:online`(Set) + `cr:active`(Hash) | 双窗口进出 + 超时清理 |
| F6 | 历史翻页每页 20 条，到最早页有提示 | MySQL 游标分页 `/history` | 连续翻 3 页不重不漏 |
| F7 | 热窗口 ≤200，更早从 MySQL 查 | `LPUSH`+`LTRIM 199` | 发 300 条后窗口≤200 |
| N1 | 并发唯一、限流准确 | `SADD`/`SET NX` | `tests` 并发脚本 |
| N2 | 发送 P95≤100ms | 实时路径只写 Redis | `tests` 的 `n2_latency` |
| N3 | 落地时延≤3s | archiver 后台批量 | `tests` 的 `n3_archive_latency` |
| N4 | 清空 Redis 可重建且差异为 0 | `rebuild_redis.py` + `reconcile.py` | 重建后对账输出差异 0 |

## 七、目录结构
```
chatroom/
├── README.md
├── requirements.txt
├── .gitignore
├── sql/
│   └── init.sql               # 建库建表脚本（accounts/messages/audit_logs）
├── src/
│   ├── app.py                 # Flask 入口 + 视图层（不连存储）
│   ├── config.py              # 全局配置与 key 前缀
│   ├── db.py                  # MySQL 连接
│   ├── redis_client.py        # Redis 六类 key 原子封装
│   ├── services/
│   │   ├── realtime.py        # 实时服务层
│   │   ├── persistent.py      # 持久服务层
│   │   └── archiver.py        # 归档后台线程
│   └── templates/             # login/chat/history 模板
├── scripts/
│   ├── rebuild_redis.py       # Redis 重建脚本
│   └── reconcile.py           # 对账脚本
├── tests/
│   └── test_features.py       # F1/F4/N1/N2/N3 验收脚本
└── docs/
    └── architecture.md        # 架构图 + 六条数据流向 + 表与 key 清单 + 一致性策略
```
