# 单元测试流程（v2026-12-14）

> 本文是**当前版本**的测试规程。目标不是「测试多」，而是「改坏了能被立刻抓住，
> 没改坏不要浪费大家时间」。

## 一、分层，各层各管一件事

| 层 | 命令 | 耗时 | 什么时候跑 |
|---|---|---|---|
| **L1 快速门禁** | `python -m pytest -q`（默认排除 slow/live/integration） | ~50s | 每次改动、每次提交前 |
| **L2 完整离线回归** | `python -m pytest -q -m "not live and not integration"` | ~55s | 合入前、发版前 |
| **L3 真实数据** | `pytest -m slow` | ~75s | 涉及历史数据集 / regime 标定 / 回测时 |
| **L4 联网冒烟** | `pytest -m live` | ~10s | 改数据源、改取数路径时 |
| **L5 端到端** | `python scripts/verify_e2e.py` | ~5s | 改 API 出口 / 新增对外字段时（需先起后端） |

L1 与 L2 的差别是是否包含 `slow`；两者都排除 `live/integration`。`pyproject.toml`
的默认 addopts 已排除三类，日常用 L1 即可。

## 二、硬性纪律（这几条都是踩过坑才立的）

### 1. 测试**绝不**能写生产数据目录

已由 `tests/conftest.py` 的 `_isolate_pool_store`（**session 作用域**）兜住。

**为什么必须 session 级**：`module` 级 fixture 会绕过 `function` 级 autouse。
`test_fail_limit_breadth.py` 的 `breadth` 是 `scope="module"`，它在 function 级
隔离建立之前就调了 `_build_snapshot()` → 夹具数据写进 `data/settings/pool/`
→ 真实的 `prev_pool_n` 从 61 掉到 10、`promotion_rate` 从 24.59% 变成 0。

**测试全绿，用户看到的数是错的。**

自检：
```powershell
# 跑完测试后，生产数据目录应零变化
git status --short data/settings/pool/   # 应无输出（该目录已 gitignore，用时间戳代替）
```

### 2. 测试**不**等待重试退避

`tests/conftest.py` 的 `_disable_retry_backoff` 把 `LiveMarketService.retry_backoff`
设为 0。生产默认仍为 1.0（退避 0.7/1.4/2.1/2.8s）。

**收益实测**：全量 **212s → 53s**。
「stub 返回空 → 走 4 次重试」的用例从 36.6s 降到 0.02s。

### 3. 走真实网络的用例必须标 `@pytest.mark.live`

默认 `addopts` 会跳过 `live` / `integration` / `slow`。

**判断标准**：这个用例**失败**的原因，是「代码错了」还是「今天没网/服务器不给数据」？
后者 → 标 `live`，并另写一条**不取数的纯逻辑用例**守住同样的契约。

例：`test_chart_period_validation`（走 5 次真实取数，9s）标 `live`；
配套的 `test_chart_period_validation_rejects_bad_period`（只验 400）留在默认回归。

### 4. 断言必须能失败

- 禁止 `assert x is not None` 这种「只要不崩就算过」的断言去替代业务断言；
- 禁止在测试里吞异常（`except: pass`），失败要冒泡；
- 新增的「防退化」用例，**必须先看到它红**，再让它绿（否则它可能从来不会失败）。

### 5. 单位与缺失必须显式

历史教训：`fail_rate` 在快照里是 0-1 小数，`sentiment_cycle` 按 `%` 判，
直接接进去 → 三条判据全失效 → **永远兜底 cooling**（不报错、有输出、结论恒定）。

所以：
- 跨模块传值时，**在接入层归一**，并写一条断言单位换算的用例；
- `None`（没样本）与 `0`（真是 0）**必须分开测**，两者语义不同。

## 三、新增测试的落位规则

| 测什么 | 放哪 | 例子 |
|---|---|---|
| 纯函数 / 算法口径 | `test_<module>.py` | `test_seal_stats.py` |
| 装配是否正确（算了但没接线） | `test_<module>_wiring.py` | `test_sentiment_wiring.py`、`test_theme_lines_wiring.py` |
| API 出口字段 | `test_<area>_api*.py` | `test_api_sse_d1_d2.py` |
| 端到端一天闭环 | `test_e2e_day.py` | |
| 需要真实数据的 | 加 `@pytest.mark.slow` | `test_history_dataset.py` |

**「算法对了但没接线」是最常见的退化方式**，所以每个新增能力至少要有一条
**装配层**用例：断言它真的出现在对外输出里，而不只是函数算得对。

## 四、常用命令

```powershell
# 门禁（推荐：一次性检查全绿 + 污染 + 耗时）
python scripts/test_gate.py

# 日常（改完就敲这个）
python -m pytest -q -p no:faulthandler

# 只看最慢的 20 个，防止劣化
python -m pytest -q -p no:faulthandler --durations=20

# 某个文件
python -m pytest tests/test_sentiment_wiring.py -q -p no:faulthandler

# 真实数据 / 联网
python -m pytest -m slow -q -p no:faulthandler
python -m pytest -m live -q -p no:faulthandler

# 端到端（需先起后端）
python scripts/verify_e2e.py
```

### 门禁脚本 `scripts/test_gate.py`

把本文的纪律变成可执行检查，**退出码非 0 即未通过**：

| 检查 | 失败条件 |
|---|---|
| 默认回归全绿 | 有任何 failed / error |
| 生产数据未被污染 | `data/settings/pool/` 任意文件 MD5 变化 |
| 耗时未劣化 | 超过基线 90s（基线约 43s，留 2 倍余量） |
| 未静默 skip | 出现 skipped |

耗时劣化时脚本会提示用 `--durations=20` 查根因——这是**防退化**的关键：
一次无意的真实网络请求就能把 43s 变成 200s，而没人会发现。

### 关于 `-p no:faulthandler`

Windows 上不加会**间歇性** `0xC0000005` 进程崩溃（Pytest faulthandler 交互），
与测试断言无关。这是环境问题，但会让「全绿」结论失真，所以**固定加上**。

## 五、当前基线（2026-12-26）

```
2690 collected / 13 deselected（live / slow / integration）→ 2677 selected
```

2026-12-26 清理后全量：**2676 passed / 1 skipped / 13 deselected**（默认排除
live / slow / integration）。比上一版少 2 条：旧 `discussion.py` 模板测试随模块删除。

`--co` 可自查：

```powershell
python -m pytest --co -q -p no:faulthandler                    # 2677 selected / 2690 collected
python -m pytest -m "live or slow or integration" --co -q      # 13 deselected
```

改动后请对照这个数字。**总数下降**要说明原因（删了什么、为什么），
**耗时明显上升**要看 `--durations` 找根因，不要默默接受。

## 六、仍需注意的已知边界

| 项 | 说明 |
|---|---|
| 后端在跑时会干扰部分用例 | `test_strategy` 的 stub 读仓库 `data/cache/live/`，与后端写同一目录。**跑全量前先停后端** |
| `slow` 层依赖本地数据集 | `data/history` 不存在时会 skip，不是失败 |
