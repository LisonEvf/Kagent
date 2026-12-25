"""顾问（Advisor）：按市场风格挂载**预置**的参数包，让主 Agent 能改造判断体系。

## 为什么是"预置配置"而不是"LLM 自己造 Agent"

用户明确要求："顾问是预置配置而非自动生成代码"。

这条约束是对的，原因不是技术做不到，而是**可追责**：如果 LLM 能现场生成新 Agent
的逻辑，那么"今天为什么把仓位压到 20%"就无法回答——它可能来自一段昨天才被写出来、
没人读过的代码。反过来，从预置顾问里**选一个**、选错了可以归因、可以改回去。

## 三个顾问各自擅长什么

| 顾问 | 适合的市场 | 核心假设 | 主要看什么 |
|---|---|---|---|
| 题材接力型 | 情绪高潮 / 结构市，有梯队 | 龙头连板会延续，跟风盘会补涨 | 连板高度、封板时间、龙头 dominance |
| 趋势型 | 震荡 / 趋势，板块同步 | 顺着板块方向做，不追单票 | 持续度、板块同步性、量能 |
| 超跌反弹型 | 撤退 / 高位杀跌 | 恐慌盘出清后有技术性反抽 | 跌幅深度、偏离度、超跌反弹信号 |

## 顾问不是"新 Agent"，是一套参数包

每个顾问改的是：因子权重偏好、仓位上限系数、建仓阈值松紧。
它**不新增代码路径**，所以系统行为始终可解释——任何时候都能回答
"现在用的是哪套参数、为什么选它、什么时候换的"。
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from kagent.paths import data_root
DEFAULT_PATH = data_root() / "settings" / "advisor.json"
AUDIT_PATH = data_root() / "settings" / "advisor_audit.jsonl"

_LOCK = threading.RLock()


@dataclass(frozen=True)
class Advisor:
    """一个预置顾问（一套参数包，不是新代码）。"""

    id: str
    name: str
    summary: str                    # 一句话：它擅长什么
    regime_fit: tuple[str, ...]     # 适配的市场状态（strategy.regime 的 REGIME_*）
    weight_bias: dict[str, float]   # 因子权重**偏好**（相对基线的乘数，不是绝对值）
    position_factor: float = 1.0    # 仓位上限系数（<1 更保守）
    entry_tightness: float = 1.0    # 建仓阈值松紧（>1 更严）
    notes: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "summary": self.summary,
            "regime_fit": list(self.regime_fit),
            "weight_bias": dict(self.weight_bias),
            "position_factor": self.position_factor,
            "entry_tightness": self.entry_tightness,
            "notes": list(self.notes),
        }


# ---------------------------------------------------------------- 预置顾问

ADVISORS: dict[str, Advisor] = {
    "theme": Advisor(
        id="theme",
        name="题材接力型",
        summary="有主线、有梯队时，跟着龙头做接力；没梯队就不做",
        # STRUCTURE = 结构市 · 有主线；ROTATION 也可用但会更保守
        regime_fit=("STRUCTURE",),
        weight_bias={
            "streak_max": 1.8,        # 连板高度最重要
            "dominance": 1.5,         # 龙头强度次之
            "persist_ratio": 0.7,     # 持续度让位（题材型市场天天换）
            "concentration": 1.0,
        },
        position_factor=1.0,
        entry_tightness=1.1,          # 略严：接力票要么不做，要么做确认
        notes=("看连板梯队是否成型（≥3 才算有梯队）",
               "龙头封板不晚于昨日才做接力"),
    ),
    "trend": Advisor(
        id="trend",
        name="趋势型",
        summary="板块同步、方向明确时，顺板块做，不追单票",
        regime_fit=("TREND",),
        weight_bias={
            "persist_ratio": 1.8,     # 持续度最重要
            "concentration": 1.3,
            "streak_max": 0.6,        # 连板不重要（趋势票不靠连板）
            "dominance": 0.9,
        },
        position_factor=1.1,
        entry_tightness=0.95,         # 略松：趋势股回踩即可
        notes=("看板块连续多日是否强势，而不是单日涨幅",
               "量能要跟得上，缩量趋势不加仓"),
    ),
    "rebound": Advisor(
        id="rebound",
        name="超跌反弹型",
        summary="恐慌出清后的技术性反抽观察；只有规则解除 regime 禁令后才可小仓试错",
        regime_fit=("DEFENSE",),
        weight_bias={
            "concentration": 0.8,
            "persist_ratio": 0.9,
            "streak_max": 0.7,
            "dominance": 1.2,
        },
        position_factor=0.5,          # 小仓
        entry_tightness=1.3,          # 严：必须等止跌信号
        notes=("只做跌到位且有承接的，不接飞刀",
               "止损必须明确，反抽不过前高就走",
               "DEFENSE 下 can_open_new=false：本顾问只提供观察参数，不解除开仓禁令"),
    ),
    "neutral": Advisor(
        id="neutral",
        name="中性均衡型",
        summary="看不懂是什么市场时，用基线权重、最小仓位",
        regime_fit=("ROTATION", "DATA_MISSING"),
        weight_bias={},               # 空 = 全基线
        position_factor=0.6,
        entry_tightness=1.0,
        notes=("轮动/证据不足时以守为主",),
    ),
}

DEFAULT_ADVISOR = "neutral"


def get(advisor_id: str) -> Advisor | None:
    return ADVISORS.get(str(advisor_id or ""))


def list_all() -> list[dict[str, Any]]:
    return [a.to_dict() for a in ADVISORS.values()]


# ---------------------------------------------------------------- 挂载状态


def _path() -> Path:
    env = os.environ.get("KAGENT_ADVISOR_PATH")
    return Path(env) if env else DEFAULT_PATH


def _audit_path() -> Path:
    env = os.environ.get("KAGENT_ADVISOR_AUDIT")
    return Path(env) if env else AUDIT_PATH


def _read() -> dict:
    p = _path()
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def current_id() -> str:
    """当前挂载的顾问 id。"""
    data = _read()
    aid = str(data.get("advisor_id") or "")
    return aid if aid in ADVISORS else ""


def current() -> Advisor:
    aid = current_id() or DEFAULT_ADVISOR
    return ADVISORS.get(aid, ADVISORS[DEFAULT_ADVISOR])


def recommend(regime_state: str) -> Advisor:
    """按市场状态推荐顾问（**只推荐，不自动挂载**）。"""
    for a in ADVISORS.values():
        if regime_state in a.regime_fit:
            return a
    return ADVISORS[DEFAULT_ADVISOR]


def _audit(entry: dict) -> None:
    row = dict(entry)
    row.setdefault("at", datetime.now().isoformat(timespec="seconds"))
    try:
        p = _audit_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK, p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    except OSError as exc:
        from kagent.runtime import faults

        faults.record("agents.advisor.audit", exc, kind="persist_failed")


def mount(advisor_id: str, *, reason: str, by: str = "human") -> Advisor:
    """挂载一个顾问（**必须写原因**，进审计）。

    这是"主 Agent 改造副 Agent"的落点：主 Agent 决定用哪套参数包，
    但每次决定都要能回答"为什么"。
    """
    adv = ADVISORS.get(str(advisor_id))
    if adv is None:
        raise KeyError(f"未知顾问：{advisor_id}（可用：{list(ADVISORS)}）")
    before = current_id()
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(
        {"advisor_id": adv.id,
         "mounted_at": datetime.now().isoformat(timespec="seconds"),
         "reason": reason},
        ensure_ascii=False, indent=2), encoding="utf-8")
    _audit({"action": "mount", "by": by, "from": before, "to": adv.id,
            "reason": reason})
    return adv


def unmount(*, reason: str = "卸载，恢复默认", by: str = "human") -> None:
    """卸载顾问（回到默认配置）。"""
    before = current_id()
    p = _path()
    try:
        if p.exists():
            p.unlink()
    except OSError:
        pass
    _audit({"action": "unmount", "by": by, "from": before, "to": "",
            "reason": reason})


def history(limit: int = 100) -> list[dict]:
    p = _audit_path()
    if not p.exists():
        return []
    out: list[dict] = []
    try:
        with _LOCK, p.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(row, dict):
                    out.append(row)
    except OSError:
        return []
    return out[-limit:]


def apply_weight_bias(base: dict[str, float], advisor_id: str = "") -> dict[str, float]:
    """把顾问的**权重偏好**作用到一组权重上（归一化后返回）。

    偏好是**乘数**而不是绝对值：这样顾问不会覆盖掉
    复盘调权（factor_weights）已经学到的调整，而是在其之上再偏一点。
    """
    adv = get(advisor_id) if advisor_id else current()
    if adv is None or not adv.weight_bias:
        return dict(base)
    from kagent.strategy import factor_weights as fw

    biased = {k: float(v) * float(adv.weight_bias.get(k, 1.0))
              for k, v in base.items()}
    return fw._normalize(biased)  # noqa: SLF001 - 同项目内复用归一化


def resolve() -> dict[str, Any]:
    """解析"当前实际生效的参数"：顾问偏好叠加在可调权重之上。

    这是主 Agent 视角的单一入口——任何时候调用它，都能拿到
    "现在用谁、权重是多少、仓位系数多少、为什么"。
    """
    from kagent.strategy import factor_weights as fw

    adv = current()
    base = fw.current()
    effective = apply_weight_bias(base, adv.id)
    return {
        "advisor": adv.to_dict(),
        "mounted": bool(current_id()),
        "base_weights": base,
        "effective_weights": effective,
        "position_factor": adv.position_factor,
        "entry_tightness": adv.entry_tightness,
        "reason": str(_read().get("reason") or ""),
        "mounted_at": str(_read().get("mounted_at") or ""),
    }


__all__ = [
    "ADVISORS",
    "DEFAULT_ADVISOR",
    "Advisor",
    "apply_weight_bias",
    "current",
    "current_id",
    "get",
    "history",
    "list_all",
    "mount",
    "recommend",
    "resolve",
    "unmount",
]
