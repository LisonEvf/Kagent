"""截图脚本：打开前端并截取三处关键界面（主舞台决策卡 / 历史记忆 / 纸面账户）。

用法: python scripts/shot_ui.py [outdir]
"""

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "docs/ui-shots")
OUT.mkdir(parents=True, exist_ok=True)
URL = "http://localhost:5173/"


def main() -> None:
    with sync_playwright() as p:
        # 本机没有下载 playwright 自带 chromium，直接用系统 Chrome
        browser = p.chromium.launch(
            executable_path=r"C:\Program Files\Google\Chrome\Application\chrome.exe")
        page = browser.new_page(viewport={"width": 1680, "height": 1050})
        errors: list[str] = []
        page.on("console", lambda m: errors.append(f"[{m.type}] {m.text}") if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(f"[pageerror] {e}"))

        page.goto(URL, wait_until="networkidle", timeout=90_000)
        page.wait_for_timeout(6000)

        # 首屏 1.4s 会自动弹「关注弹窗」，会挡住后续点击 —— 先关掉
        for _ in range(2):
            if page.locator(".am-close, [aria-label='关闭']").count():
                page.locator(".am-close, [aria-label='关闭']").first.click(force=True)
                page.wait_for_timeout(600)

        # ① 主舞台：今日决策卡 + 行动台（滚到决策卡位置）
        page.locator(".playbook").first.scroll_into_view_if_needed()
        page.wait_for_timeout(800)
        page.screenshot(path=str(OUT / "30-playbook.png"), full_page=False)

        # ② 历史记忆页
        page.get_by_role("button", name="历史记忆").first.click(force=True)
        page.wait_for_timeout(3500)
        page.screenshot(path=str(OUT / "31-history.png"))

        # ③ 纸面账户与教训
        page.get_by_role("button", name="纸面账户与教训").first.click(force=True)
        page.wait_for_timeout(3500)
        page.screenshot(path=str(OUT / "32-paper.png"))

        print("console errors:", len(errors))
        for e in errors[:15]:
            print(" ", e)
        browser.close()


if __name__ == "__main__":
    main()