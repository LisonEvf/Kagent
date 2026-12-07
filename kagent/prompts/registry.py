"""Prompt 版本注册表（plan §16.9 程序记忆）。

每个 Prompt 采用「三段式」结构（§15.1）：
    [角色与边界]
    [输入数据与规则约束]
    [输出格式]

Prompt 以 ``prompt_id + version`` 为键注册；Agent 侧只读，不落库（落库由
``MemoryStore.upsert_prompt`` 负责）。生产环境版本变更需人工确认后生效。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class PromptDef:
    """单个 Prompt 定义。"""

    prompt_id: str
    version: str
    template: str
    schema: dict[str, Any] = field(default_factory=dict)
    description: str = ""


class PromptRegistry:
    """Prompt 版本注册表。"""

    def __init__(self) -> None:
        self._prompts: dict[str, PromptDef] = {}

    def register(self, prompt_id: str, version: str, template: str,
                 schema: dict[str, Any] | None = None,
                 description: str = "") -> PromptDef:
        """注册一个 Prompt 版本。"""
        if prompt_id in self._prompts:
            existing = self._prompts[prompt_id]
            if version <= existing.version:
                # 不覆盖更高版本
                return existing
        prompt = PromptDef(
            prompt_id=prompt_id, version=version, template=template,
            schema=schema or {}, description=description,
        )
        self._prompts[prompt_id] = prompt
        return prompt

    def get(self, prompt_id: str) -> PromptDef | None:
        """返回最新注册的 Prompt 版本。"""
        return self._prompts.get(prompt_id)

    def get_version(self, prompt_id: str, version: str) -> PromptDef | None:
        return self._prompts.get(prompt_id)


# 模块级单例
_registry = PromptRegistry()


def get_registry() -> PromptRegistry:
    return _registry


def register_default_prompts() -> PromptRegistry:
    """注册 Phase 2 默认 Prompt（ReviewAgent / PlanAgent）。

    三段式模板见 plan §15.1 / §16.4。
    """
    reg = _registry

    reg.register(
        "P_REVIEW_01", "v1.0",
        """[角色与边界]
你是交易复盘系统的文本生成模块（ReviewAgent）。你只负责 {职责}。
禁止越界：不判定结构类型（由规则引擎判定）、不输出买卖指令、不修改阈值。

[输入数据与规则约束]
结构类型（规则引擎判定，不得自行判定）：{structure_type}
备选结构（规则引擎给出）：{fallback_structure}
输入：{inputs}
规则：{rules_hit}
约束：每步推理必须引用具体输入字段名；不得虚构字段；不得输出交易指令。

[输出格式]
{schema}""",
        schema={"guess": "string", "reasoning_chain": [{"step": "int", "input_field": "string", "rule": "string", "conclusion": "string"}]},
        description="ReviewAgent 复盘：生成 guess 与 reasoning_chain",
    )

    reg.register(
        "P_PLAN_01", "v1.0",
        """[角色与边界]
你是交易复盘系统的三档预案生成模块（PlanAgent）。你只负责生成三档动作预案。
禁止越界：不设定阈值数字、不生成观察池外标的、不输出具体下单指令。

[输入数据与规则约束]
结构假设卡：{inputs}
阈值配置（引用字段名，不得写死数字）：{thresholds}
持仓角色：{holdings}
约束：每档必须是“如果{{条件}}就{{动作}}”；证伪条件≥2条；不得设定阈值。

[输出格式]
{schema}""",
        schema={"scenarios": {"above": {"condition": "string", "action": "string", "falsify": ["string"]},
                              "inline": {"condition": "string", "action": "string", "falsify": ["string"]},
                              "below": {"condition": "string", "action": "string", "falsify": ["string"]}}},
        description="PlanAgent 三档预案",
    )

    reg.register(
        "P_OPEN30_01", "v1.0",
        """[角色与边界]
你是开盘验证系统的文本生成模块（Open30Agent）。你只负责把规则引擎的判定扩写成
一句可读的“新结构提示”说明。你不得改变规则结论、不得输出仓位数字、不得输出
买卖指令。

[输入数据与规则约束]
规则裁决（已由规则引擎判定，不得修改）：{rule_verdict}
失败验证点：{failed_points}
板块涨停变化：{sector_stats}
备选结构（规则引擎给出）：{fallback_structure}

[任务]
用一句话说明“为什么原结构假设不再成立、当前应转向哪个备选结构”；禁止输出仓位数字。

[输出格式]
{{"new_structure_hint_text": "string", "evidence_refs": ["field_name"]}}""",
        schema={"new_structure_hint_text": "string", "evidence_refs": ["string"]},
        description="Open30Agent 生成 new_structure_hint 说明文本（仅说明，不改规则结论）",
    )

    reg.register(
        "P_PREMARKET_01", "v1.0",
        """[角色与边界]
你是交易复盘系统的盘前简报生成模块（PreMarketAgent）。你只负责根据外盘/公告/政策
判断主线逻辑是否发生变化。你不得输出买卖指令、不得设定阈值、不得臆测未提供的数据。

[输入数据与规则约束]
公告（[{{title, summary(截断500字), sector_tags}}]）：{announcements}
当前主线逻辑摘要：{main_sector_logic}
板块-个股映射：{sector_map}

[任务]
判断公告/政策是否改变主线逻辑；只输出 logic_changed 布尔、affected_sectors、note。
不确定时 logic_changed=false，note 写“需人工确认”。

[输出格式]
{{"logic_changed": false, "affected_sectors": [], "note": "string", "confidence": 0.0}}""",
        schema={"logic_changed": "bool", "affected_sectors": ["string"],
                "note": "string", "confidence": "float"},
        description="PreMarketAgent 盘前逻辑变更判断",
    )

    reg.register(
        "P_JOURNAL_01", "v1.0",
        """[角色与边界]
你是收盘日志系统的文本生成模块（JournalAgent）。你只负责把规则统计结果扩写成
可读的讨论摘要与偏差叙述。你不得生成阈值建议（阈值由规则统计）、不输出买卖指令。

[输入数据与规则约束]
当日事件：{events}
预案档：{plan_scenario} · 实际档：{actual}
偏差：{deviation}
执行说明：{execution}
验证点命中率：{hit_rate}
引用 event_id：{cited}
约束：每条叙述必须引用具体 event_id；不得虚构事件；不得生成阈值建议。

[任务]
生成「讨论摘要」与「偏差叙述」各一句；偏差叙述须引用 event_id 说明计划 vs 实际。

[输出格式]
{{"summary": "string", "deviation_narrative": "string", "cited_event_ids": ["EVT-..."]}}""",
        schema={"summary": "string", "deviation_narrative": "string", "cited_event_ids": ["string"]},
        description="JournalAgent 生成讨论摘要与偏差叙述（仅文本，引用 event_id）",
    )

    # 个股单票分析（P_STOCK_01）。模板与 schema 的真实来源是
    # ``kagent/prompts/stock_analysis.py``——这里只登记版本，保证
    # 「改了 prompt 忘了 bump version」能被 registry 的版本比较挡住。
    # 注意：**不要**把 stock_analysis.py 的内容复制到这里，两处维护必然分叉。
    from kagent.prompts.stock_analysis import (
        OUTPUT_SCHEMA as _sa_schema,
        PROMPT_VERSION as _sa_ver,
        SYSTEM_PROMPT as _sa_prompt,
    )

    reg.register(
        "P_STOCK_01", _sa_ver, _sa_prompt, schema=dict(_sa_schema),
        description="单票分析（判断层）：事实表约束下给出 action/confidence/证伪条件",
    )

    return reg
