"""应用配置：全部经环境变量覆盖，默认本地开发栈。

plan §0 硬边界在此落地：LLM 仅文本生成、不接券商下单 API、阈值变更需人工确认——
这些约束以默认值形式固化，不依赖运行时注入。
"""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from kagent.paths import data_root


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # ---- 运行时 ----
    app_name: str = "kagent"
    environment: str = "dev"

    # ---- 记忆层 ----
    database_url: str = "postgresql://postgres:postgres@localhost:5432/kagent"
    redis_url: str = "redis://localhost:6379/0"

    # ---- 工作记忆 TTL ----
    work_mem_ttl_seconds: int = 22 * 60 * 60  # 到次日 8:30 前过期

    # ---- opentdx（plan §1.2.3：锁版本 0.2.4，仅学习用途，控制轮询频率）----
    opentdx_poll_interval_seconds: int = 300
    # 上游会话池：每个会话一条独立 TdxClient(share_connection=False) → 本机 opentdxd 的 Socket。
    # 进程内按用途分池，不让全 A 快照、快层逐笔、个股页共用一条 socket 串行。
    opentdx_pool_size: int = 4
    # 磁盘缓存治理：启动预热时清理超过 max_age_days 的文件；剩余超过
    # max_cache_files 时按 mtime 最旧优先删（0 表示关闭该维度）。
    cache_max_age_days: int = 14
    cache_max_files: int = 1500

    # ---- 盘中快层 ----
    fast_tick_interval_s: float = 1.0          # 逐笔层（指数/龙头/持仓）刷新间隔
    fast_tick_slow_s: float = 5.0              # 非交易时段/午休降频
    analyst_daily_budget: int = 120            # 阶段分析 LLM 日预算

    # ---- LLM 层（plan §16 白盒化 + §16.7 成本预算）----
    # provider: auto | openai | gateway | offline
    #   openai  = 任何 OpenAI 兼容 /chat/completions（DeepSeek / OpenAI / 通义 / Kimi / vLLM / Ollama）
    #   gateway = 既有 pi-ai streamProxy（SSE）
    #   offline = 不调用模型，全部走规则模板（默认最安全）
    #   auto    = 有 api_key 用 openai，否则有网关用 gateway，否则 offline
    llm_provider: str = "offline"                # offline 最安全；换接口改成 openai / gateway / auto
    llm_base_url: str = ""                       # 例：https://api.deepseek.com/v1
    llm_api_key: str = ""                        # 例：sk-xxx（勿提交仓库）
    llm_model: str = "deepseek-chat"
    # 读超时（秒）。**这是单次 HTTP 请求的实际耗时上限**，不是重试次数上限。
    # 演进：20（太短，正常请求被误判超时）→ 120 → 300。
    # 调到 300 的原因：v2 单票分析的事实表涨到 ~2.9k 字符、输出 14 个字段，
    # deepseek-flash 实测 11~14s；推理型/本地大模型在长上下文下可能 1~3 分钟。
    # 20s/120s 都会把「本来能出结果」的请求误判为超时，再叠加重试就变成
    # 「配了 LLM 却总走模板」——这个坑在 D7-16 已经踩过一次。
    # 想更快失败请显式调小；前端轮询预算（api_stock_analysis.wait_budget_s）会自动跟随。
    llm_request_timeout_s: float = 300.0
    # 输出预算：叙述一次要写 5 张卡 × 5 个文本字段，实测约需 1.8~2.2k token。
    # 原值 900 必然截断（返回半截 JSON → "输出不是 JSON" → 降级模板），
    # 这是「配了 LLM 却总走模板」的最终根因（D7-16）。
    #
    # 4000 → 8000：v2 的单票分析输出字段从 7 个扩到 14 个
    # （structure/sentiment/money/pattern/bull_factors/bear_factors/judgement/
    #   plan/…），外加事实表输入涨到 ~2.8k 字符。实测 deepseek-flash 在这套
    # 提示下偶发「content 为空」（推理 token 抢占输出预算）——调大后消失。
    # 推理模型尤其需要，因为 reasoning_content 也计入 max_tokens。
    llm_max_output_tokens: int = 16000

    # 兼容旧配置（pi-ai 网关）
    llm_gateway_url: str = "http://localhost:8000"
    llm_gateway_auth_token: str = ""
    llm_default_model: str = "deepseek-chat"
    llm_temperature: float = 0.2
    # D11-28「硬核开关」：严格模式。True 时**禁止任何静默降级**——
    # 配置了模型就必须真的用上；provider 构建失败 / 调用失败 / 校验失败
    # 都会明确报错（红字 + 状态条），而不是安静地退回规则模板。
    # 默认 False 保持向后兼容；排查「配了 LLM 却总走模板」时务必打开。
    llm_strict: bool = False
    # 叙述超时的「真实」上限（秒）。旧实现无条件把它抬到 90s，导致
    # 配置形同虚设、慢模型静默超时。现在这里就是最终值。
    llm_narrative_timeout_s: float = 120.0
    # 模型是否推理型（会先产出 reasoning_content）。auto=按名字猜，
    # 也可以强制 True/False；推理模型需要更高输出预算，否则 content 为空。
    llm_reasoning_mode: str = "auto"          # auto | on | off
    llm_budget_tokens: int = 1_000_000          # 日预算
    llm_budget_warn_pct: float = 0.8            # 超 80% 告警
    llm_cache_ttl_seconds: int = 3600           # 复盘/预案调用缓存 1h

    # ---- LLM 叙述限流（D7-15：数据实时刷新与 LLM 频率解耦）----
    # 叙述每交易日只生成一次；失败按指数退避（api 层）。这里是调用侧兜底：
    # 任意两次真实调用最小间隔 + 每自然日调用预算，防止异常循环打爆接口。
    llm_narrator_min_interval_s: int = 60
    llm_narrator_daily_budget: int = 40

    # ---- 阈值（默认值；实际由规则引擎 R_* 使用，此处仅占位与人工确认入口）----
    limit_up_threshold: int = 5
    limit_up_ratio_warn: float = 0.3
    advance_decline_warn: float = -0.4
    sector_inflow_warn: float = 1e8

    # ---- 度量层（Area 3 校准器持久化路径）----
    # 默认按 data_root() 解析成绝对路径：冻结态是
    # %LOCALAPPDATA%/Kagent/data/calibration.json，不能是相对 CWD 的
    # "data/calibration.json"（从任意目录启动 exe 时会写到别处 / 只读目录）。
    calibration_store_path: str = Field(
        default_factory=lambda: str(data_root() / "calibration.json")
    )


settings = Settings()
