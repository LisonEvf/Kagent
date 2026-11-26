"""B2 探针：结构判定在错误输入上跑（快照量级失真 + 结构误判）。

复现（AUDIT §8.1）：build_snapshot 只覆盖 2 个板块且量级失真，
ReviewAgent 在 limit_up=0 时仍判"reversal"（撤退），违反 R_STRUCT。
"""
from kagent.data.adapter import DataAdapter
from kagent.agents.review import ReviewAgent


def main() -> None:
    da = DataAdapter(fixture_dir="data/fixtures")
    s = da.build_snapshot()
    print("advance/decline/limit_up/limit_down:", s.advance_count, s.decline_count, s.limit_up, s.limit_down)
    print("sector_stats 数量:", len(getattr(s, "sector_stats", [])))
    card = ReviewAgent().run(s)
    print("structure_type:", card[1].structure_type)


if __name__ == "__main__":
    main()
