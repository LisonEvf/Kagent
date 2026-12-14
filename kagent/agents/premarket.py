"""PreMarketAgent 盘前逻辑变更判断 Agent（plan §5.2 / §7.8 / §16.4.4）。

职责：在盘前（8:30—9:15）对外盘 / 公告 / 政策归类，判断主线逻辑是否发生变化，
输出 :class:`PreMarketBrief`。
- LLM（``P_PREMARKET_01``）生成逻辑变更判断；失败走规则模板（§16.12）
- 不确定时 ``logic_changed=false``，note 写“需人工确认”
- 只读，不触发

硬边界：建议性质，人工确认后生效；不输出具体下单指令。
"""

from __future__ import annotations

import threading
from typing import Any

from kagent.contracts.premarket import PreMarketBrief
from kagent.llm.client import LLMClient
from kagent.prompts import get_registry


class PreMarketAgent:
    """盘前逻辑变更判断。"""

    def __init__(self, llm: LLMClient | None = None) -> None:
        # 惰性创建：``LLMClient()`` 会构建 provider（网关路径要探测 ``/health``），
        # 走规则回退路径时（无公告 / 无 prompt / 只读）根本用不到它。
        # 旧实现无条件 ``self.llm = llm or LLMClient()``，状态机每跑一个节点就 new
        # 一次 —— 实测单次 invoke 被 4 次网关探测拖到 17.7s（图本身只有约 1.1s）。
        self._llm = llm
        self._llm_lock = threading.Lock()

    @property
    def llm(self) -> LLMClient:
        """按需构建的 LLM 客户端（首次访问才建；注入的实例原样返回）。"""
        if self._llm is None:
            with self._llm_lock:
                if self._llm is None:
                    self._llm = LLMClient()
        return self._llm

    @llm.setter
    def llm(self, value: LLMClient | None) -> None:
        """允许外部替换（测试注入替身）。"""
        self._llm = value

    def run(
        self,
        *,
        date: str,
        announcements: list[dict[str, Any]] | None = None,
        main_sector_logic: str = "",
        sector_map: dict[str, Any] | None = None,
    ) -> PreMarketBrief:
        """判断主线逻辑是否发生变化。

        :param date: 交易日 YYYY-MM-DD。
        :param announcements: 公告列表 ``[{title, summary, sector_tags}]``。
        :param main_sector_logic: 当前主线逻辑摘要。
        :param sector_map: 板块-个股映射。
        :returns: :class:`PreMarketBrief`。
        """
        announcements = announcements or []
        sector_map = sector_map or {}
        prompt = get_registry().get("P_PREMARKET_01")
        if prompt is None:
            return self._fallback(date, announcements, main_sector_logic)

        context = [{
            "role": "user",
            "content": prompt.template.format(
                announcements=announcements,
                main_sector_logic=main_sector_logic,
                sector_map=sector_map,
                schema="{'logic_changed':bool,'affected_sectors':[str],'note':str,'confidence':float}",
            ),
        }]

        rec = self.llm.invoke(
            prompt_id="P_PREMARKET_01",
            prompt_version=prompt.version,
            context=context,
            allowed_inputs=["announcements", "main_sector_logic", "sector_map"],
        )
        parsed = rec.parsed_output
        if isinstance(parsed, dict):
            built = self._build_from_parsed(date, parsed)
            if built is not None:
                return built
        return self._fallback(date, announcements, main_sector_logic)

    @staticmethod
    def _build_from_parsed(date: str, data: dict) -> PreMarketBrief | None:
        """从 LLM 输出构建；logic_changed 缺或 affected_sectors 非 list[str] 则失败回退。"""
        logic_changed = data.get("logic_changed")
        affected = data.get("affected_sectors")
        if not isinstance(logic_changed, bool):
            return None
        if not (isinstance(affected, list) and all(isinstance(s, str) for s in affected)):
            return None
        return PreMarketBrief(
            date=date,
            logic_changed=logic_changed,
            affected_sectors=list(affected),
            note=str(data.get("note") or ""),
            requires_human_confirm=bool(data.get("requires_human_confirm", False)),
        )

    @staticmethod
    def _fallback(
        date: str, announcements: list[dict[str, Any]], main_sector_logic: str
    ) -> PreMarketBrief:
        """LLM 不可用时的降级：logic_changed=false，需人工确认。"""
        note = "盘前逻辑判断降级（LLM 不可用）：logic_changed=false，需人工确认。"
        if announcements:
            titles = "、".join(str(a.get("title", "")) for a in announcements if a.get("title"))
            if titles:
                note += f" 涉及公告：{titles}。"
        if main_sector_logic:
            note += f" 当前主线逻辑：{main_sector_logic}。"
        return PreMarketBrief(
            date=date,
            logic_changed=False,
            affected_sectors=[],
            note=note,
            requires_human_confirm=True,
        )
