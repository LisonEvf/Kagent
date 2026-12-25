# 80 个旧客户端消息号的快照/缓存价值分析

日期：2026-12-21。范围：`schema/protocol_coverage.csv` 的 80 个消息号；分类明细见
[`schema/snapshot_policy.csv`](../schema/snapshot_policy.csv)。

本分析回答两个问题：

1. 哪些请求值得存快照以快速响应，哪些不应存/不该按 3 秒 TTL 存；
2. TTL 从 15 秒降到 3 秒、下游客户端变多时，内存会不会不够。

沿用词义：数值时序协议存 `serve.snapshots` + `serve.points`（下称“点快照”），
其余 54 个数据协议存 `serve.documents.document_json`（下称“文档快照”）。
22 个控制/流式通道不走快照，每次新鲜透传。

## 1. 一句话结论

真正适合 **3 秒 TTL 热快照** 的是 **38 个盘中/实时语义查询**（32 个纯实时 +
6 个“带日期、今天按 TTL、过去按 finalized”的协议，另加 `0x1218` 的资金流变体）。
另有 3 个显式历史日期的协议适合**首次成功后 finalized 永久冻结**；
15 个准静态/低频参考协议 **并不适合 3 秒 TTL**（命中率低，现按协议拆成 300s/3600s 两层）。
22 个控制/流式通道**不应该存快照**；`0x124a` 是近似无内容的低价值请求（现为 no-cache 每次新鲜解析+重组）。
**本轮已经按这里的分层实现**：默认 `--realtime-ttl-sec 3`、`--reference-ttl-sec 300`、
`--reference-long-ttl-sec 3600`，分类函数在 `extra_codecs.cpp::extra_ttl_class`。

| snapshot_policy | 数量 | 消息号 |
|---|---:|---|
| `live_ttl_3s`（值得 3s 热快照） | 32 | 见下表 |
| `live_ttl_or_history_final`（今天 TTL，显式过去日期 finalize） | 6 | 0x0fb4、0x0feb、0x122d、0x122f、0x123e、0x248c |
| `history_final`（显式历史日期，首次成功后永久冻结） | 3 | 0x0fb5、0x0fc6、0x2412 |
| `reference_ttl_300s`（reference 层） | 11 | 见下表 |
| `reference_long_ttl_3600s`（准静态公司/F10） | 4 | 0x000f、0x0010、0x02cf、0x02d0 |
| `mixed_1218`（同号两变体，按变体分流） | 1 | 0x1218 |
| `no_cache_fresh`（没有快照价值，每次新鲜解析+重组） | 1 | 0x124a |
| `passthrough_no_snapshot`（不得缓存） | 22 | 见下表 |

`live_ttl_3s` 的 32 个：`0x0452 0x051a 0x051c 0x051d 0x0523 0x052d 0x0537 0x053e 0x053f
0x0547 0x054b 0x054c 0x0563 0x056a 0x0fc5 0x0fd1 0x122a 0x122b 0x122c 0x122e 0x1237
0x123d 0x23fa 0x23fb 0x23ff 0x2484 0x2487 0x2488 0x2489 0x248a 0x248b 0x254d`。

`reference_ttl_300s` 的 11 个：`0x044d 0x044e 0x0450 0x1231 0x23f0 0x23f4 0x23f5
0x23f6 0x2422 0x2423 0x2562`。`reference_long_ttl_3600s` 的 4 个：`0x000f 0x0010
0x02cf 0x02d0`。所有实际 TTL 值/层级在 `schema/snapshot_policy.csv` 的 `ttl_tier`、
`ttl_seconds` 列。

`passthrough_no_snapshot` 的 22 个：`0x0002 0x0004 0x000a 0x000b 0x000d 0x0015 0x02c5
0x06b9 0x0fdb 0x0fde 0x120f 0x1215 0x1217 0x2454 0x2455 0x2458 0x2459 0x264b 0x26ac
0x26ad 0x26ae 0x26b1`。

## 2. 判定标准

| 标准 | 问法 | 倾向 |
|---|---|---|
| 重复概率 | 同一语义请求（同一 code/params）会不会被同一或不同客户端反复发？ | 高 → 值得存 |
| 回源成本 | 远端一次请求的时延/带宽 vs 本地读 DuckDB + 重组 | 高 → 值得存 |
| 时效 | 数据几秒内会不会变？过期返回旧值是否可接受？ | 实时行情只有短 TTL 可用 |
| 过期语义 | 是否有显式历史日期，成功后数据不再变？ | 可以 finalized 永久冻结 |
| 体积 | 一次请求的快照/文档多大？唯一 key 是否无限？ | 大文档 + 高基数 → 谨慎 |

## 3. 分组理由（含“没有意义”的请求）

### 3.1 `live_ttl_3s` — 需要 3 秒热快照（32 个）

盘中实时行情、报价、实时分时/K 线、排行、异动、逐笔、竞价、资金流、指数动量、盘口等。
相同请求在盘中会被频繁轮询，命中的收益最大；代价是 TTL 内可能陈旧最多 3 秒。
这些也是“下游客户端很多”时最可能被重复请求的底座：**相同语义 key 由 single-flight
合并，一份快照供多客户端读**，客户端数本身不线性放大内存。
包括：`0x0523 K_Line`、`0x0537 TickChart`、`0x054c Quotes`、`0x054b QuotesList`、
`0x053e QuotesDetail`、`0x0547 QuotesEncrypt`、`0x122b SymbolQuotes`、`0x122c
BoardMembersQuotes`、`0x122e SymbolBar`、`0x248a/0x248b ex 实时行情/分时` 等。

### 3.2 `live_ttl_or_history_final` — 今日 3 秒 / 过去日期永久（6 个）

`0x0fb4 HistoryOrders`、`0x0feb HistoryTickChart`、`0x122d SymbolTickChart`、
`0x122f SymbolTransaction`、`0x123e TickCharts`、`0x248c ex.HistoryTickChart`。

- 请求**显式**带着过去交易日 → `historical=true`，首次成功写 `finalized=true`、无 TTL，
  后续不再回源（`0x0fb4` 还会先走 canonical `md.intraday_minute`，根本不写快照）。
- 请求不带日期或日期 ≥ 今天 → 仍是时效快照，3 秒 TTL。
- 这是收益最高的一组：同一个历史日只需回源一次。

### 3.3 `history_final` — 只有显式历史日期（3 个）

`0x0fb5 HistoryTransaction`、`0x0fc6 HistoryTransactionWithTrans`、`0x2412 ex.HistoryTransaction`。
请求一定带 date；过去日期首次成功后 finalized，无 TTL。值得存；无需 3 秒刷新。

### 3.4 `reference_ttl_300s` / `reference_long_ttl_3600s` — 不适合 3 秒 TTL（15 个）

`0x000f XDXR`、`0x0010 Finance`、`0x02cf Category`、`0x02d0 Content`（F10）、
`0x044d List`、`0x044e Count`、`0x0450 List2`、`0x23f0 ex.Count`、`0x23f4 ex.CategoryList`、
`0x23f5 ex.List`、`0x23f6 ex.F23F6`、`0x2422 ex.Table`、`0x2423 ex.TableDetail`、
`0x1231 BoardList`、`0x2562 F2562/GoodsList`。

理由是**准静态或低频**：公司资料、除权信息、证券/商品列表、板块列表、市场计数等，秒级
重复的概率低。用 3 秒 TTL 时，同一 key 通常 3 秒后才被再次请求，等于每次都回源；
快照没多少命中收益，却照常写 DuckDB、占 WAL/磁盘。已按协议把它们拆成 300s
（`List`/`Count`/`List2`/`BoardList`/`ex.*` 列表、表、GoodsList）和 3600s
（`XDXR`/`Finance`/`Category`/`Content`）两层；不要把这类当成 3 秒热缓存。
其中 `0x044d List` / `0x0450 List2` 是**分页大文档**（实测单页 document_json 可到
396KB，一次翻页扫描 35 页约 11.5MB），更不应靠 3 秒 TTL 留存。

### 3.5 `mixed_1218` — 同号两变体（1 个）

`0x1218` 的 `SymbolBelongBoard` 是归属板块（reference 300s），`SymbolCapitalFlow`
是实时资金流（live 3s）。已按请求 tag/head 分流：`extra_ttl_class` 识别
`Stock_GLHQ` / `Stock_ZJLX`，head byte 2 也按资金流处理。

### 3.6 `no_cache_fresh` — 没有意义，不存快照（1 个）

`0x124a KlineOffset`：响应只有 8 字节，旧解析器文档明确写着 `total` 是请求 count 的
大端回显、`returned=0`，没有可复用行情。现已实现 `ExtraTtlClass::NoCache`：每次新鲜
回源后仍走 codec 的 parse+build，但不写 `serve.documents`；离线时会 fail-closed。

### 3.7 `passthrough_no_snapshot` — 绝不能缓存（22 个）

登录、心跳、公告、服务器信息、文件列表/下载、升级提示、私有控制包等。每次都必须取
最新响应；旧响应回放会破坏登录/流式/文件语义。当前实现已按无 codec 的未知协议
新鲜透传（`main.cpp`），不要在“全量缓存”时把它们一起加进去。

### 3.8 对“高基数参数”的补充

`0x0523 K_Line` 的 `start/count/period/times/adjust`、`0x0537 TickChart` 的
`start/count`、`0x054c Quotes`/`0x053e QuotesDetail` 的任意股票列表、`0x122c
BoardMembersQuotes` 的字段位图等，都是**完整请求 key → 每条请求一个独立快照**。
同一个 key 被重复才有命中；如果客户端每次换 `start/count` 做“遍历全量”，每个
页面只出现一次，**短 TTL 命中率几乎为 0**，却会按 key 累加状态。它们仍可保留为
短 TTL 的“机会式缓存”，但不要做永久/长 TTL，且应定期清过期 key。

## 4. 内存：TTL 3 秒 + 下游客户端多，够不够用？

### 4.1 TTL 3 秒不会把内存放大 5 倍

TTL 只决定**过期判定**和**回源频率**，不决定一条快照占多少内存。同一个语义 key
在 3 秒/15 秒 TTL 下都只有一份快照（刷新是 `DELETE + INSERT` 覆盖同一 key）。
从 15 秒降到 3 秒，主要放大的是**上游请求量/写库次数**（热 key 最多约 5 倍），
内存的每 key 成本基本不变。

内存压力来自三件事，和客户端数**不是简单线性**：

1. **并发在途请求的瞬时内存**。每个请求会 `lookup` 把点读成 `std::vector<StoredPoint>`
   （`sizeof(StoredPoint)=152` 字节：240 点 ≈ 36KB，800 根 KLine ≈ 122KB），再 `build`
   出 body；`document_json` 读成字符串、解析成 `Json` 再 build，峰值通常是文档的几倍。
   实测 54 个文档快照的 `document_json` 共 1,205,338 字符，平均 22KB、最大 223KB；
   高层的 `get_count/get_kline/...` 一轮调用产生了 69 个文档、12.8MB（平均 185KB、
   最大 396KB，其中 `quotation.List` 的 35 页占 11.5MB）。**并发越大、单请求越大，
   瞬时内存越高**；相同 key 的并发由 single-flight 合并，不会重复分配上游请求。
2. **线程栈**。每个下游 TCP 连接一个 detached `std::thread`；**现已加 `--max-connections`
   （默认 256）**：accept 线程在达到上限时等待连接槽，新连接进 OS backlog/等待，不会
   无限创建线程。
   PE 头 `SizeOfStackReserve=0x100000`（每线程保留 1MB 虚拟栈）。即使空闲连接不占
   满栈，几千个长连接也会保留数 GB 虚拟地址；Windows 上线程数/调度也会先成为瓶颈。
   **这部分和 TTL 无关，是“客户端多”时最需要设上限的地方。**
3. **唯一 key 数 × 持久状态**。快照/文档存在 DuckDB 文件而不是进程内的常驻 map；
   客户端多但 key 相同 → 只有一份。新 key（不同股票、不同 start/count、不同字段位图、
   不同 date）越多，`serve.points`/`serve.documents` 越大。**现已加自动清理**：
   维护线程每 `--state-prune-interval-sec`（默认 60s）调用 `SemanticStore::prune_expired`
   删除已过期且非 finalized 的 points/snapshots/documents。DuckDB 自己的 buffer cache
   又有 memory_limit，**现已默认 `--duckdb-memory-limit 1GB`**（可覆盖或设空串不管）；
   会用多少取决于访问到的页，不是全库常驻内存。

### 4.2 粗略容量估算

- 一个 240 点时序快照：`240 × 152B ≈ 36KB` 的 `StoredPoint` 向量（再加 body 与中间
  结构，单个在途 KLine 也可能到数百 KB 峰值）。
- 一个文档快照：典型约 22KB JSON；大页面（`quotation.List`、`List2`、`ex.Table`、
  `mac.symbol_tick_charts`）可到 0.2–0.4MB JSON；解析后的 `Json` 树还会再放大。
- 单机上万级 id：若平均 50KB/条 → ≈500MB 磁盘状态；若一堆 0.4MB 大页 → 很快到 GB 级。
- 并发 1,000 个请求同时处理一个 0.4MB 的 `quotation.List`：仅 `document_json` 字符串
  就约 400MB，解析树还更高，**需要按峰值并发放大内存预算**；只按“缓存总大小”估会低估。
- 连接数 1,000 → 约 1GB 虚拟栈保留；5,000 → 5GB 虚拟，尚未计堆。**必须限制连接数**。

### 4.3 已落地的保护与剩余建议

- **已实现按协议 TTL 分层**：live 3s、reference 300s、reference_long 3600s、history finalized、
  0x124a no-cache；`0x1218` 按变体分流。相关 CLI 可调。
- **已实现 `--max-connections`（默认 256）**：超出时在 accept 端等待空闲槽，不再无限建线程。
- **已实现自动清理**：`--state-prune-interval-sec`（默认 60s）后台删除过期非 finalized 行；
  仍可在停机时手动 `semantic_state_admin.py prune-expired --apply` 并监控行数/行大小。
- **已实现 `--duckdb-memory-limit`（默认 1GB）**。
- 对极高频的同一语义 key，single-flight 已经能合并回源；再配合 3s TTL，**客户端多但
  查询种类集中时内存不会线性爆炸**；真正的风险是**唯一 key 多、并发大文档多、连接无限**。
- 剩余建议：对超大文档（>~100KB）继续单独限额/观测，关注 WAL/checkpoint；本轮没有做
  “按大小逐条拒绝缓存超大文档”的硬上限。

结论：**TTL=3 秒不是内存爆的唯一原因；下游多时，先防“无上限连接 + 并发大文档 +
无自动清理的唯一 key”。** 本轮已补上连接上限、自动清理与 DuckDB memory_limit；
剩余风险是个别 400KB 级大文档并发解析的瞬时峰值，需要按连接数/实测并发监控。
