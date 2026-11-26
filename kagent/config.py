"""应用配置：全部经环境变量覆盖，默认本地开发栈。

plan §0 硬边界在此落地：LLM 仅文本生成、不接券商下单 API、阈值变更需人工确认——
这些约束以默认值形式固化，不依赖运行时注入。
"""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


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

    # ---- LLM 层（plan §16 白盒化 + §16.7 成本预算）----
    # 经 pi-ai HTTP 网关调用（网关管理 auth 并代理到各 LLM provider）
    llm_gateway_url: str = "http://localhost:8000"
    llm_gateway_auth_token: str = ""
    llm_default_model: str = "deepseek-chat"
    llm_temperature: float = 0.2
    llm_budget_tokens: int = 1_000_000          # 日预算
    llm_budget_warn_pct: float = 0.8            # 超 80% 告警
    llm_cache_ttl_seconds: int = 3600           # 复盘/预案调用缓存 1h

    # ---- 阈值（默认值；实际由规则引擎 R_* 使用，此处仅占位与人工确认入口）----
    limit_up_threshold: int = 5
    limit_up_ratio_warn: float = 0.3
    advance_decline_warn: float = -0.4
    sector_inflow_warn: float = 1e8


settings = Settings()
