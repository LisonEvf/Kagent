-- kagent 记忆层 DDL（plan §13.10 / §13.11）
-- 记忆分四层：episodic（情景，只追加）、working（工作，Redis）、
-- semantic（语义，版本化）、procedural（程序，版本化）。
--
-- 硬边界（plan §0 协议 4）：情景记忆表只追加，禁止 UPDATE/DELETE。
-- 徽章只能由验证 Agent 写入 —— 由写入方（验证 Agent）保证，DDL 加 NOT NULL 约束。

-- ============================================================
-- 情景记忆（Episodic）：只追加。每表 INSERT-only，无 UPDATE/DELETE。
-- ============================================================

-- 复盘卡（plan §7.1）
CREATE TABLE IF NOT EXISTS review_cards (
    id            TEXT PRIMARY KEY,
    session_id    TEXT NOT NULL,
    as_of         DATE NOT NULL,
    verdict       TEXT NOT NULL,          -- confirmed / falsified / pending
    structure_type TEXT NOT NULL,
    reasoning_chain JSONB NOT NULL,       -- 每步 step 从 1 连续递增
    rules_hit     JSONB DEFAULT '[]'::jsonb,
    prompt_id     TEXT,
    prompt_version TEXT,
    parsed_output JSONB NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_review_cards_as_of ON review_cards (as_of);

-- 结构假设卡（plan §7.2）
CREATE TABLE IF NOT EXISTS structure_hypotheses (
    id              TEXT PRIMARY KEY,
    session_id      TEXT NOT NULL,
    as_of           DATE NOT NULL,
    guess           TEXT NOT NULL,        -- 若{条件}则{结构}延续，否则{备选}
    trigger_types   TEXT[] NOT NULL,
    verify_points   TEXT[] NOT NULL,      -- >=3
    falsify_conditions TEXT[] NOT NULL,   -- >=1
    structure_type  TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_struct_hyp_as_of ON structure_hypotheses (as_of);

-- 三档预案（plan §7.4）
CREATE TABLE IF NOT EXISTS scenario_plans (
    id                  TEXT PRIMARY KEY,
    session_id          TEXT NOT NULL,
    as_of               DATE NOT NULL,
    scenarios           JSONB NOT NULL,   -- above/inline/below
    structure_hypothesis_ref TEXT NOT NULL,
    threshold_refs      TEXT[] DEFAULT '{}'::text[],
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 三段验证裁决（plan §7.5）
-- C11/O-05：补 hypothesis_id/stage/event_id 写元数据；written_by 白名单 CHECK
-- （B4/002 硬边界：徽章只能由验证 Agent 写入）。
CREATE TABLE IF NOT EXISTS verification_verdicts (
    id              TEXT PRIMARY KEY,
    session_id      TEXT NOT NULL,
    as_of           DATE NOT NULL,
    hypothesis_id   TEXT NOT NULL,
    stage           TEXT NOT NULL CHECK (stage IN ('auction', 'open30', 'intraday')),
    structure_type  TEXT NOT NULL,
    verdict         TEXT NOT NULL,        -- confirmed / falsified / pending（验证 Agent 写入）
    written_by      TEXT NOT NULL CHECK (written_by IN ('AuctionAgent', 'Open30Agent', 'IntradaySentinel')),
    confirmed       INTEGER NOT NULL DEFAULT 0,
    falsified       INTEGER NOT NULL DEFAULT 0,
    pending         INTEGER NOT NULL DEFAULT 0,
    matched_points  TEXT[] DEFAULT '{}'::text[],
    failed_points   TEXT[] DEFAULT '{}'::text[],
    evidence_refs   TEXT[] DEFAULT '{}'::text[],
    event_id        TEXT DEFAULT '',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 风控裁决（plan §7.7，否决权）
CREATE TABLE IF NOT EXISTS risk_verdicts (
    id          TEXT PRIMARY KEY,
    session_id  TEXT NOT NULL,
    as_of       DATE NOT NULL,
    passed      BOOLEAN NOT NULL,         -- 否决权：false = 拦截
    blocks      JSONB DEFAULT '[]'::jsonb,
    reasons     JSONB DEFAULT '[]'::jsonb,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 计划 vs 实际偏差（plan §7.8，只追加）
CREATE TABLE IF NOT EXISTS deviation_records (
    id              TEXT PRIMARY KEY,
    session_id      TEXT NOT NULL,
    plan_scenario   TEXT NOT NULL,
    actual_scenario TEXT,
    deviation       TEXT NOT NULL,
    cause           TEXT,
    expected_verify TEXT,
    actual_verify   TEXT,
    approved_by     TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 阈值/规则偏差告解（plan §7.9）
CREATE TABLE IF NOT EXISTS divergence_flags (
    id          TEXT PRIMARY KEY,
    target      TEXT NOT NULL,
    observed    DOUBLE PRECISION NOT NULL,
    configured  DOUBLE PRECISION NOT NULL,
    gap_pct     DOUBLE PRECISION NOT NULL,
    direction   TEXT NOT NULL,
    suggestion  TEXT NOT NULL,
    confirmed   BOOLEAN NOT NULL DEFAULT false,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 信号事件（plan §7.6）
CREATE TABLE IF NOT EXISTS signal_events (
    id             TEXT PRIMARY KEY,
    agent_id       TEXT NOT NULL,
    kind           TEXT NOT NULL,
    conclusion     TEXT NOT NULL,
    structure_type TEXT,
    verdict        TEXT,
    code           TEXT,
    sector         TEXT,
    evidence       JSONB DEFAULT '[]'::jsonb,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_signal_events_created ON signal_events (created_at);

-- LLM 调用记录（plan §16.6 白盒）
CREATE TABLE IF NOT EXISTS llm_calls (
    id             TEXT PRIMARY KEY,
    agent_id       TEXT NOT NULL,
    prompt_id      TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    model          TEXT NOT NULL,
    temperature    DOUBLE PRECISION NOT NULL,
    input_refs     JSONB DEFAULT '[]'::jsonb,
    input_tokens   INTEGER NOT NULL DEFAULT 0,
    output_tokens  INTEGER NOT NULL DEFAULT 0,
    latency_ms     INTEGER NOT NULL DEFAULT 0,
    raw_response   TEXT NOT NULL,
    parsed_output  JSONB NOT NULL,
    validation     JSONB NOT NULL,
    fallback_used  BOOLEAN NOT NULL DEFAULT false,
    cached         BOOLEAN NOT NULL DEFAULT false,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 复盘摘要（plan §7.8）
CREATE TABLE IF NOT EXISTS journal_entries (
    id               TEXT PRIMARY KEY,
    session_id       TEXT NOT NULL,
    summary          TEXT NOT NULL,
    deviation_narrative TEXT NOT NULL,
    cited_event_ids  JSONB DEFAULT '[]'::jsonb,
    verify_hit_rate  DOUBLE PRECISION,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ============================================================
-- 语义记忆（Semantic）：版本化。取 effective_from 最新有效版本。
-- ============================================================
CREATE TABLE IF NOT EXISTS threshold_config (
    key             TEXT NOT NULL,
    value           JSONB NOT NULL,
    version         TEXT NOT NULL,
    effective_from  TIMESTAMPTZ NOT NULL DEFAULT now(),
    approved_by     TEXT,
    PRIMARY KEY (key, version)
);
CREATE INDEX IF NOT EXISTS idx_threshold_key_effective ON threshold_config (key, effective_from);

-- ============================================================
-- 程序记忆（Procedural）：prompt / rule 版本表。
-- ============================================================
CREATE TABLE IF NOT EXISTS agent_prompts (
    prompt_id   TEXT NOT NULL,
    version     TEXT NOT NULL,
    template    TEXT NOT NULL,
    schema      JSONB NOT NULL,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (prompt_id, version)
);

CREATE TABLE IF NOT EXISTS rule_versions (
    rule_id     TEXT NOT NULL,
    version     TEXT NOT NULL,
    body        JSONB NOT NULL,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (rule_id, version)
);

CREATE TABLE IF NOT EXISTS model_config (
    id          SERIAL PRIMARY KEY,
    agent_id    TEXT NOT NULL,
    model       TEXT NOT NULL,
    temperature DOUBLE PRECISION NOT NULL,
    enabled     BOOLEAN NOT NULL DEFAULT true,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ============================================================
-- Phase 0 其余建表（plan §9 验收清单）
-- ============================================================

-- 人工决策/确认（plan §16.9 人工确认生效；只追加）
CREATE TABLE IF NOT EXISTS human_decisions (
    id            TEXT PRIMARY KEY,
    session_id    TEXT NOT NULL,
    decision_type TEXT NOT NULL,   -- threshold_confirm / plan_approve / review_approve
    target_id     TEXT NOT NULL,   -- 被确认对象 id（阈值 key / 预案 id / 复盘卡 id）
    action        TEXT NOT NULL,   -- approve / reject
    reason        TEXT,
    human_id      TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_human_decisions_created ON human_decisions (created_at);

-- 涨停池（plan §3.3 自建任务：每日生成）
CREATE TABLE IF NOT EXISTS limit_up_pool (
    id            TEXT PRIMARY KEY,
    trade_date    DATE NOT NULL,
    code          TEXT NOT NULL,
    name          TEXT,
    market        TEXT,
    limit_time    TEXT,              -- 首次封板时间
    seal_count    INTEGER,           -- 封板次数
    break_count   INTEGER,           -- 炸板次数
    sector        TEXT,              -- 所属板块
    reason        TEXT,              -- 涨停原因（LLM 归类）
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (trade_date, code)
);
CREATE INDEX IF NOT EXISTS idx_limit_up_pool_date ON limit_up_pool (trade_date);

-- 板块日统计（plan §3.3 自建任务）
CREATE TABLE IF NOT EXISTS sector_daily_stats (
    id            TEXT PRIMARY KEY,
    trade_date    DATE NOT NULL,
    sector        TEXT NOT NULL,
    member_count  INTEGER,
    limit_up_cnt  INTEGER,           -- 板块内涨停家数
    net_inflow    DOUBLE PRECISION,  -- 板块净流入
    avg_change    DOUBLE PRECISION,  -- 平均涨跌
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (trade_date, sector)
);
CREATE INDEX IF NOT EXISTS idx_sector_daily_date ON sector_daily_stats (trade_date);

-- 待人工确认阈值变更（plan §0 阈值变更需人工确认；§7.9）
CREATE TABLE IF NOT EXISTS pending_threshold_changes (
    id            TEXT PRIMARY KEY,
    key           TEXT NOT NULL,
    old_value     JSONB,
    new_value     JSONB NOT NULL,
    reason        TEXT,
    proposed_by   TEXT,              -- agent_id 或 divergence id
    status        TEXT NOT NULL DEFAULT 'pending',  -- pending / approved / rejected
    human_id      TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
