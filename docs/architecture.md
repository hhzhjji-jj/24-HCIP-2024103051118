# 架构与数据架构说明（项目一：聊天室网站）

## 一、架构图

```
┌──────────────────────────────────────────────────────────────────┐
│                            浏览器（视图层）                          │
│   login.html / chat.html / history.html  +  JS 轮询 /online         │
│   职责：页面渲染、Cookie 下发读取、表单校验提示（不连存储）            │
└───────────────┬──────────────────────────────────────────────────┘
                 │ HTTP
                 ▼
┌──────────────────────────── Flask（app.py）────────────────────────┐
│  实时服务层 services/realtime.py                                   │
│   昵称占位 / 令牌签发校验 / 热窗口读写 / 刷屏判定 / 在线集合 / 心跳    │
│  持久服务层 services/persistent.py                                   │
│   账号落库 / 消息归档 / 登录审计 / 历史分页查询                      │
│  归档机制 services/archiver.py（后台 daemon 线程）                    │
│   从 cr:msg:pending 批量取消息 → 幂等写 MySQL                        │
└──────┬──────────────────────────────────┬───────────────────────────┘
       │ 读写实时状态                     │ 读写持久事实
       ▼                                  ▼
┌──────────────────┐              ┌────────────────────────────────┐
│  Redis（热区）   │              │  MySQL 8.0（冷区，权威）        │
│  cr:nicks        │              │  accounts  (nick 唯一)          │
│  cr:token:*      │   重建/对账   │  messages  (幂等键唯一)         │
│  cr:msg:hot      │◄────────────►│  audit_logs (nick+time 索引)    │
│  cr:online      │  rebuild +   │                                │
│  cr:active       │  reconcile    │                                │
│  cr:flood:*      │              │                                │
│  cr:msg:pending  │              │                                │
└──────────────────┘              └────────────────────────────────┘
```

**核心分工**：Redis 是可从 MySQL 重建的加速层；MySQL 是不可替代的持久层。

## 二、六条数据流向

### 路径 1：登录
- **触发动作**：用户在登录页提交昵称。
- **经过组件**：视图层 → 实时服务层 `login()`。
- **写入**：
  1. `SADD cr:nicks <nick>`（Set，单命令原子占位，已存在则返回 0 → 拒绝）；
  2. `SET cr:token:<uuid> <nick> EX 1800`（String，必须带过期时间）；
  3. `SADD cr:online <nick>` + `HSET cr:active <nick> <ts>`（进入在线集合）；
  4. MySQL：`INSERT ... ON DUPLICATE KEY UPDATE` 落 accounts + INSERT audit_logs。
- **Cookie**：只存 `cr_token=<uuid>`，不存昵称（实时服务层用令牌反查昵称）。
- **失败分支**：昵称被占 → 提示并拒绝；MySQL 不可用 → 实时路径仍放行（登录态可建立），审计写库失败仅记日志不阻塞。

### 路径 2：发送消息
- **触发动作**：用户在聊天室点发送。
- **经过组件**：视图层 → 实时服务层 `send_message()`。
- **限流判定顺序**：先 `SET cr:flood:<nick>:<hash(content)> 1 NX EX 120`，失败则取 `TTL` 返回剩余秒数。
- **热窗口写入**：`LPUSH cr:msg:hot <json>` + `LTRIM cr:msg:hot 0 199`（控长到 200，流水线原子完成）。
- **归档时机**：`RPUSH cr:msg:pending <json>` 入队后立即返回成功；后台 archiver 每 ≤1s 批量取 `LPOP cr:msg:pending 50` 写 MySQL。
- **失败分支**：Redis 限流异常 → 降级放行（保证可用性）；MySQL 归档失败 → 消息塞回队列头部重试（不丢）。

### 路径 3：读热消息
- **触发动作**：进入聊天室 `/chat`。
- **读取**：`LRANGE cr:msg:hot 0 19`（List，头部最新）。
- **为空处理**：实时层不回源 MySQL（首屏即热窗口），页面提示"暂无消息"。
- **为什么首屏 20 条而非 200 条**：F3 要求首屏 20 条；热窗口保留 200 条是为 F7 容量控制与重建做准备。

### 路径 4：读历史消息
- **触发动作**：访问 `/history`。
- **读取**：只走 MySQL `messages`，按 `(created_at DESC, idempotency_key DESC)` 游标分页，每页 20 条。
- **为什么不能走缓存**：历史是全量冷数据，灌回内存会让热窗口膨胀，违背"内存数据量可控"；MySQL 时间索引保证分页效率。
- **失败分支**：MySQL 不可用 → 页面提示"历史暂不可查"。

### 路径 5：在线用户与登出
- **在线状态存储**：`cr:online`(Set) 存成员，`cr:active`(Hash) 存昵称→最近活跃时间。
- **超时判定**：读取在线快照时，`active` 中时间戳 < now-600s 的成员自动从 Set 移除（10 分钟无活动视为离线）。
- **登出清理**：`DEL cr:token:*` + `SREM cr:online` + `HDEL cr:active` + MySQL `UPDATE accounts SET status='offline'` + INSERT audit_logs。

### 路径 6：故障分支
- **停掉 MySQL**：实时路径（登录、发消息、看热消息、在线）仍可用；历史页降级提示；归档队列在 Redis 中积压，MySQL 恢复后 archiver 自动追平。
- **清空 Redis**：执行 `scripts/rebuild_redis.py` 从 MySQL 重建 `cr:nicks` 与 `cr:msg:hot`；会话令牌/在线集合/刷屏标记不重建（属易失状态，用户重新登录即可）。
- **重建后**：`scripts/reconcile.py` 对账，昵称集合差异、热窗口差异、待归档队列长度三项合计应为 0。

## 三、表与 key 清单

### MySQL（冷区权威）

| 表 | 字段 | 约束 | 用途 |
|---|---|---|---|
| `accounts` | id, nick, created_at, last_login_at, status | `uk_nick` 唯一 | 账号权威 + 唯一性最终裁决 |
| `messages` | id, idempotency_key, nick, content, created_at | `uk_idem` 唯一、`idx_created`、`idx_nick_seq` | 历史消息冷存储 |
| `audit_logs` | id, nick, action, source_ip, created_at | `idx_nick_time` | 登录/登出审计 |

### Redis（热区加速）

| key | 类型 | 用途 | 过期 | 能否重建 |
|---|---|---|---|---|
| `cr:nicks` | Set | 昵称原子去重 | 不过期 | ✅ accounts |
| `cr:token:*` | String | 登录态校验 | EX=1800 | ❌ |
| `cr:msg:hot` | List | 最近消息顺序读写 | LTRIM≤200 | ✅ messages 最近 200 |
| `cr:online` | Set | 在线人数/成员 | 定时清理 | ❌ |
| `cr:active` | Hash | 昵称→活跃时间 | 定时清理 | ❌ |
| `cr:flood:*` | String | 刷屏限流 | EX=120 | 不需要 |
| `cr:msg:pending` | List | 待归档可靠队列 | 不过期 | 消费完即空 |

## 四、一致性策略

1. **读用旁路缓存（Cache-Aside）**：实时状态读 Redis，不命中时不回源（首屏即热窗口）；历史冷数据只读 MySQL。
2. **写用写后异步落库（Write-Behind）**：请求只写 Redis，archiver 批量落 MySQL。
   - 收益：发送接口只走内存，P95 ≤ 100ms；
   - 允许丢失时间窗：进程被杀时未被 archiver 取走的队列消息（秒级，因 flush interval=1s）。
3. **关联方式**：两库用昵称做逻辑关联，不建外键、不跨库 JOIN；messages 冗余存 nick。
4. **幂等**：消息幂等键在 Redis 消息体与 MySQL `uk_idem` 唯一索引共用同一值，重复归档被静默丢弃。

## 五、为什么不能只用 Redis（A4）

| 维度 | 只用 Redis 的问题 | MySQL 的价值 |
|---|---|---|
| 唯一性约束 | Set 占位在进程重启/被清空后无法兜底，无法防"重启后同名再次登录" | `uk_nick` 唯一约束是持久化的最终裁决 |
| 历史翻查 | 热窗口只 200 条，LTRIM 会丢历史；要翻全量只能加大内存 | 时间索引游标分页，磁盘成本低 |
| 内存成本 | 全量消息放内存，50 人长期使用内存不可控 | 磁盘存储便宜且可持久 |
