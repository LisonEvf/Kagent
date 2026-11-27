"""B1 探针：LangGraph 状态通道不匹配 → 整条状态机"空转"。

复现（AUDIT §8.1）：输入含 holdings/anomalies 等键，但 AgentState 只声明 17 键，
LangGraph 静默丢弃未声明键，返回只有 3 个键且 signal_events=[]、无 journal_entry。

修复目标：invoke 输出应含 journal_entry/deviation_records（node_close 产出）、
declared 输入键（size_bias_minutes/market_snapshot） survives、输入未知键抛 ValueError。
"""
from kagent.agents.orchestrator import invoke_orchestrator
from kagent.contracts.market import SectorAnomaly


def main() -> None:
    out = invoke_orchestrator(
        {
            "phase": "IDLE",
            "trade_date": "2026-11-25",
            # A-07：需人工确认预案才进入盘前（否则阻塞于 PLAN_READY）
            "human_confirm": True,
            "holdings": [{"code": "600588", "avg_price": 40, "position_pct": 0.3}],
            "intraday": {"600588": [{"price": 40, "avg": 40, "vol": 1000}] * 5},
            # 必须传对象（Sentinel.run 按 .anomaly_count 判），不能传 dict
            "sector_anomalies": [SectorAnomaly(board_symbol="881319", board_name="半导体", anomaly_count=4)],
            "size_bias_minutes": 35,
            "market_snapshot": {"x": 1},
        }
    )
    print("phase:", out.get("phase"))
    print("returned keys:", sorted(out))
    assert out["phase"] == "CLOSE"
    assert out["size_bias_minutes"] == 35, "declared 输入键被丢（B1 未修复）"
    assert out["market_snapshot"] == {"x": 1}, "declared 输入键被丢（B1 未修复）"
    assert "journal_entry" in out, "node_close 的 journal_entry 被丢（B1 未修复）"
    assert "deviation_records" in out, "deviation_records 被丢（B1 未修复）"
    print("B1 OK")


if __name__ == "__main__":
    main()
