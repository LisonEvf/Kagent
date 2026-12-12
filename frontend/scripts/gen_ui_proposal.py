from __future__ import annotations

import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.patches as mpatches
from matplotlib import pyplot as plt

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

BG = "#0b0f15"; PANEL = "#141a24"; HEAD = "#1b2431"; CARD = "#101620"
ACC = "#3fa9ff"; TXT = "#e8eef7"; DIM = "#93a1b5"; FAINT = "#64748b"; LINE = "#2a3648"
H = 562.0


def canvas():
    fig = plt.figure(figsize=(16, 16 * H / 1000), dpi=150)
    fig.patch.set_facecolor(BG)
    ax = fig.add_axes([0, 0, 1, 1]); ax.set_xlim(0, 1000); ax.set_ylim(0, H)
    ax.axis("off"); ax.set_facecolor(BG)
    return fig, ax


def box(ax, x, top, w, h, fc=PANEL, ec=LINE, lw=1.0, r=6):
    ax.add_patch(mpatches.FancyBboxPatch((x, H - top - h), w, h,
        boxstyle=f"round,pad=0,rounding_size={r}", linewidth=lw, edgecolor=ec, facecolor=fc, zorder=2))


def txt(ax, x, top_mid, s, size=11, color=TXT, weight="normal", ha="left", z=5):
    ax.text(x, H - top_mid, s, fontsize=size, color=color, fontweight=weight, ha=ha, va="center", zorder=z)


def wide_layout(out):
    fig, ax = canvas()
    box(ax, 8, 6, 984, 44, fc=HEAD, r=8)
    txt(ax, 24, 28, "KAGENT", size=13, weight="bold")
    txt(ax, 92, 28, "1 阶段 / 数据日", size=11, color=DIM)
    txt(ax, 228, 28, "2 市场事实 涨停60 涨占84% 量能1.02x", size=11, color=DIM)
    txt(ax, 520, 28, "3 门控 仓位0/60% 风控OK", size=11, color=DIM)
    txt(ax, 712, 28, "4 数据健康", size=11, color=DIM)
    txt(ax, 800, 28, "5 时钟 取数 告警", size=11, color=ACC)

    box(ax, 8, 56, 984, 38, fc="#0e141d", r=8)
    x = 24
    for name, on in [("今日决策", True), ("观察池", False), ("团队讨论", False),
                     ("市场脉冲", False), ("验证清单", False)]:
        w = 20 + len(name) * 13
        box(ax, x, 62, w, 26, fc="#1b3a57" if on else "#121a25", ec=ACC if on else LINE, r=6)
        txt(ax, x + w / 2, 75, name, size=11, color="#cfe6ff" if on else DIM,
            ha="center", weight="bold" if on else "normal")
        x += w + 8
    txt(ax, 978, 75, "更多 (历史/复盘/档案/调权/顾问)  >  模型", size=11, color=FAINT, ha="right")

    top, bot = 102, 486
    bh = bot - top
    box(ax, 8, top, 600, bh, fc="#0d1219", r=8)
    txt(ax, 22, top + 16, "A 主舞台  当前看的那件事(一次只放一个对象)", size=12, weight="bold")
    txt(ax, 22, top + 36, "今日决策: 结论条(做什么 / 开多大 / 能不能买到)", size=11, color=ACC)
    y = top + 50
    for label, h in [("1 结论条: 只做确认 总仓<=7% 单票<=5% 可开新仓: 是", 54),
                     ("2 为什么: 市场状态(无主线轮动) + 判断门控(只做确认)", 58),
                     ("3 明天做什么: 可执行标的(买点/止损/凯利仓位)", 86),
                     ("4 买不到的标的 + 同主线可购买候选", 56),
                     ("5 开盘前自检(四项)", 40)]:
        box(ax, 20, y, 576, h, fc=CARD, ec="#222c3a", r=5)
        txt(ax, 32, y + h / 2, label, size=11, color=DIM)
        y += h + 8

    box(ax, 616, top, 224, bh, r=8)
    txt(ax, 628, top + 16, "B 判断挂起台", size=12, weight="bold")
    txt(ax, 628, top + 34, "5 条 挂起 3 按置信排序", size=10, color=FAINT)
    y = top + 46
    for i, h in enumerate([88, 88, 88, 36, 36]):
        box(ax, 624, y, 208, h, fc=CARD, ec="#222c3a", r=5)
        txt(ax, 634, y + 16, f"J-{i + 1} 挂起 置信 0.35", size=10, color=DIM)
        if h > 60:
            txt(ax, 634, y + 40, "结论一句话...", size=11)
            txt(ax, 634, y + 78, "证据 5 验证 2 采纳/存疑", size=10, color=FAINT)
        y += h + 8

    box(ax, 848, top, 144, bh, r=8)
    txt(ax, 858, top + 16, "C 团队讨论", size=11, weight="bold")
    txt(ax, 858, top + 34, "仅分歧 3 风控 OK", size=10, color=FAINT)
    y = top + 44
    for name in ["ReviewAgent", "FlowAgent", "RiskAgent", "PlanAgent", "@Review"]:
        box(ax, 855, y, 130, 62, fc=CARD, ec="#222c3a", r=5)
        txt(ax, 863, y + 16, name, size=9.5, color=DIM)
        txt(ax, 863, y + 34, "要点一句话", size=10)
        txt(ax, 863, y + 50, "证据 chips", size=9, color=FAINT)
        y += 68

    box(ax, 8, 514, 984, 34, fc="#0e141d", r=8)
    txt(ax, 22, 531, "时间轴 08:30/09:15/10:00/10:00/14:00/15:00", size=11, color=DIM)
    txt(ax, 978, 531, "下一验证 2026-12-11 09:15 还有 11h16m", size=11, color=ACC, ha="right")

    fig.savefig(out, facecolor=BG, dpi=150); plt.close(fig)


def narrow_layout(out):
    fig, ax = canvas()
    box(ax, 8, 6, 984, 44, fc=HEAD, r=8)
    txt(ax, 24, 28, "KAGENT", size=13, weight="bold")
    txt(ax, 92, 28, "1 阶段 数据日", size=11, color=DIM)
    txt(ax, 228, 28, "2 市场事实(折叠一行)", size=11, color=DIM)
    txt(ax, 470, 28, "3 门控", size=11, color=DIM)
    txt(ax, 700, 28, "4 健康", size=11, color=DIM)
    txt(ax, 800, 28, "5 时钟 取数", size=11, color=ACC)
    txt(ax, 978, 28, "侧栏 >", size=11, color=ACC, ha="right")

    box(ax, 8, 56, 984, 38, fc="#0e141d", r=8)
    txt(ax, 24, 75, "今日决策 | 判断 5 | 观察池 | 讨论 3 | 市场 | 验证", size=11, color=DIM)

    top, bot = 102, 498
    bh = bot - top
    box(ax, 8, top, 600, bh, fc="#0d1219", r=8)
    txt(ax, 22, top + 16, "A 主舞台(窄屏也只有一个对象)", size=12, weight="bold", color=ACC)
    y = top + 32
    for label, h in [("1 结论条: 只做确认 总仓<=7% 单票<=5%", 46),
                     ("2 为什么: 市场状态 + 判断门控", 54),
                     ("3 明天做什么: 可执行标的", 80),
                     ("4 买不到 + 同主线替代", 54),
                     ("5 开盘前自检", 40),
                     ("6 判断挂起台(页内折叠段)", 56)]:
        box(ax, 20, y, 576, h, fc=CARD, ec="#222c3a", r=5)
        txt(ax, 32, y + h / 2, label, size=11, color=DIM)
        y += h + 8

    box(ax, 420, top - 6, 572, bh + 12, fc="#0f1520", ec=ACC, lw=1.6, r=10)
    txt(ax, 436, top + 14, "B/C 侧栏抽屉(窄屏默认收起)", size=12, weight="bold", color=ACC)
    txt(ax, 436, top + 34, "判断挂起台 团队讨论 市场脉冲 观察池", size=10, color=DIM)
    y = top + 46
    for label, h in [("判断挂起台(5 条)", 86), ("团队讨论(仅分歧 3)", 78),
                     ("市场脉冲", 40), ("观察池 L1/L2/L3", 40)]:
        box(ax, 432, y, 548, h, fc=CARD, ec="#222c3a", r=5)
        txt(ax, 444, y + 16, label, size=10, color=DIM)
        y += h + 8
    txt(ax, 978, top + 14, "x", size=13, color=DIM, ha="right")

    box(ax, 8, 506, 984, 34, fc="#0e141d", r=8)
    txt(ax, 22, 523, "时间轴(固定 34px,不随内容滚动)", size=11, color=DIM)
    txt(ax, 978, 523, "下一验证 09:15 还有 11h16m", size=11, color=ACC, ha="right")

    fig.savefig(out, facecolor=BG, dpi=150); plt.close(fig)


def main():
    out_dir = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "..", "docs", "ui-proposal")
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    wide_layout(os.path.join(out_dir, "layout-wide.png"))
    narrow_layout(os.path.join(out_dir, "layout-narrow.png"))
    print("written to", out_dir)


if __name__ == "__main__":
    main()