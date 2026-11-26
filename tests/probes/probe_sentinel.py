"""B5 探针：资金流进入 STYLE_SHIFT 触发（违反 plan §1.2-2）。

复现（AUDIT §8.1）：只给资金背离（price_up_flow_out）就判定 style_shift=True，
而资金流只应做交叉验证，不应参与触发。
"""
from kagent.agents.sentinel import IntradaySentinel
from kagent.contracts.market import SectorAnomaly, FlowDivergence


def main() -> None:
    a = IntradaySentinel().run(
        date="d",
        sector_anomalies=[
            SectorAnomaly(board_symbol="881319", board_name="半导体", anomaly_count=4)
        ],
        size_bias_minutes=0,
        divergences=[
            FlowDivergence(
                code="板块半导体", name="半导体", type="price_up_flow_out", confirmed=True
            )
        ],
    )
    print("style_shift (只给资金背离，应为 False):", a.style_shift)
    if a.style_shift:
        print("B5 未修复：资金流参与了 STYLE_SHIFT 触发（违反 §1.2-2）")
    else:
        print("B5 OK")


if __name__ == "__main__":
    main()
