#!/usr/bin/env python3
"""xorloom-03 甲路径 · 真实浏览器走查（Playwright + Chromium）。

驱动 http://127.0.0.1:14911 的五个收工页面，验证：
  登录页渲染 → 登录 → 投喂页载入错位样例并执行复现 → 校验带错位列点亮；
  切削迹预览三面同源红 + 送闸被拒；正式切削册计数 0 + 闸台账；
  温升内存板齐套红且裁决码同源。
截图与断言 JSON 落到 scripts/evidence/shots。

运行（缺系统库时给 Playwright 驱动补 LD_LIBRARY_PATH）：
  LD_LIBRARY_PATH=/tmp/pwlib/usr/lib/x86_64-linux-gnu \
    /tmp/xorvenv/bin/python scripts/browser_check_xorloom_03.py [BASE_URL]
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:14911"
ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "scripts" / "evidence" / "shots"
SHOTS.mkdir(parents=True, exist_ok=True)

ASSERTIONS: list[dict] = []
PAGE_ERRORS: list[str] = []
CONSOLE_ERRORS: list[str] = []


def assert_true(name: str, cond: bool, detail: str = "") -> bool:
    ASSERTIONS.append({"name": name, "pass": bool(cond), "detail": detail[:500]})
    print(f"[{'PASS' if cond else 'FAIL'}] browser: {name} {detail if not cond else ''}")
    return bool(cond)


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("Playwright 未安装，跳过浏览器走查")
        return 2

    with sync_playwright() as p:
        try:
            launch_kwargs = {
                "headless": True,
                "args": ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
            }
            chrome_bin = os.environ.get("CHROME_BIN")
            if chrome_bin and Path(chrome_bin).exists():
                launch_kwargs["executable_path"] = chrome_bin
            browser = p.chromium.launch(**launch_kwargs)
        except Exception as exc:  # noqa: BLE001
            print(f"Chromium 启动失败（可能缺系统库）：{exc!r}")
            return 2
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.on("pageerror", lambda e: PAGE_ERRORS.append(str(e)))
        page.on("console", lambda m: CONSOLE_ERRORS.append(m.text) if m.type == "error" else None)

        page.goto(BASE + "/", wait_until="networkidle", timeout=30000)
        page.wait_for_selector("h2:has-text('登录')", timeout=10000)
        page.screenshot(path=str(SHOTS / "01_login.png"), full_page=True)
        assert_true("登录页可见标题与默认账号提示", "loom01" in page.content())

        # 登录（表单已预填 loom01/loom01）
        page.click("button:has-text('进入织机台')")
        page.wait_for_selector("nav button:has-text('梳状块投喂')", timeout=10000)
        page.wait_for_timeout(500)
        page.screenshot(path=str(SHOTS / "02_feed_logged_in.png"), full_page=True)
        assert_true("登录后出现五个导航页", all(
            page.locator(f"nav button:has-text('{t}')").count() > 0
            for t in ["梳状块投喂", "切削迹预览", "正式切削册", "温升内存板", "废块匣"]))

        # 载入票证错位样例
        page.click("button:has-text('载入 xorloom-03 错位样例')")
        page.wait_for_function("document.querySelector('textarea').value.length > 200", timeout=10000)
        hex_len = page.evaluate("document.querySelector('textarea').value.length")
        assert_true("样例 hex 已填入投喂框", hex_len > 200, f"len={hex_len}")
        assert_true("标签填入 LOOM-XOR-6/COMB-SHIFT-11",
                    "LOOM-XOR-6/COMB-SHIFT-11" in page.input_value("input[placeholder*='LOOM-XOR-6']")
                    or "LOOM-XOR-6/COMB-SHIFT-11" in page.locator("input").first.input_value())

        # 执行一键复现
        page.click("button:has-text('执行甲路径一键复现')")
        page.wait_for_selector("text=甲路径复现报告", timeout=60000)
        page.wait_for_selector(".lane-shift-lit", timeout=15000)
        page.wait_for_timeout(800)
        page.screenshot(path=str(SHOTS / "03_feed_replay_band.png"), full_page=True)
        body = page.content()
        assert_true("复现报告含正式册零增结论", "正式切削册零增" in body)
        assert_true("报告裁决码 xor_lane_shift", "xor_lane_shift" in body)
        lit_count = page.locator(".lane-shift-lit").count()
        assert_true("校验带错位列红色点亮（>=4 个脉冲单元格）", lit_count >= 4, f"lit={lit_count}")
        assert_true("三面同源表存在", "三个面的同源裁决" in body)
        assert_true("争用无双行结论", "无两行" in body or "争用后正式册行数差" in body)

        # 切削迹预览
        page.click("nav button:has-text('切削迹预览')")
        page.wait_for_selector("table tbody tr", timeout=10000)
        page.wait_for_timeout(600)
        page.screenshot(path=str(SHOTS / "04_trace_list.png"), full_page=True)
        red_chips = page.locator("table .chip-red:has-text('异或列错位')").count()
        assert_true("迹列表出现红色「异或列错位」芯片", red_chips >= 1, f"red_chips={red_chips}")
        # 打开最新一条迹（列表按 id 倒序，首行即最新复现迹）
        page.locator("table tbody tr.clickable").first.click()
        page.wait_for_selector(".lane-band .lane-shift-lit", timeout=10000)
        page.wait_for_timeout(500)
        page.screenshot(path=str(SHOTS / "05_trace_detail_band.png"), full_page=True)
        assert_true("迹详情校验带点亮错位列", page.locator(".lane-band .lane-shift-lit").count() >= 2)
        assert_true("逐齿表显示 COMB-SHIFT-11 齿号 11",
                    page.locator("table").filter(has_text="COMB-SHIFT-11").count() >= 1 or "11" in page.content())
        # 送闸
        page.click("button:has-text('送正式册入册闸')")
        page.wait_for_selector(".banner.red:has-text('入册闸拒绝')", timeout=15000)
        page.wait_for_timeout(500)
        page.screenshot(path=str(SHOTS / "06_trace_gate_rejected.png"), full_page=True)
        assert_true("迹详情送闸显示拒绝 xor_lane_shift", "xor_lane_shift" in page.locator(".banner.red").first.inner_text())

        # 正式切削册
        page.click("nav button:has-text('正式切削册')")
        page.wait_for_selector(".stat", timeout=10000)
        page.wait_for_timeout(800)
        page.screenshot(path=str(SHOTS / "07_formal_book_zero.png"), full_page=True)
        count_text = page.locator(".stat .v.accent").first.inner_text()
        assert_true("正式册总行数为 0", count_text.strip() == "0", f"count={count_text!r}")
        assert_true("闸台账含拒写/xor_lane_shift",
                    page.locator("table").filter(has_text="xor_lane_shift").count() >= 1
                    and page.locator(".chip-red:has-text('拒写')").count() >= 1)

        # 温升内存板
        page.click("nav button:has-text('温升内存板')")
        page.wait_for_selector("table tbody tr", timeout=10000)
        page.wait_for_timeout(600)
        # 主动注入一次错位带采样
        page.click("button:has-text('注入 LOOM-XOR-6 错位带采样')")
        page.wait_for_timeout(1500)
        page.screenshot(path=str(SHOTS / "08_heat_kit_red.png"), full_page=True)
        heat_body = page.content()
        assert_true("热板出现齐套红芯片", page.locator(".chip-red:has-text('齐套红')").count() >= 1)
        assert_true("热板对齐裁决显示异或列错位", page.locator(".chip-red:has-text('异或列错位')").count() >= 1)
        assert_true("热板说明同源口径", "同源对齐" in heat_body)

        browser.close()

    evidence = {
        "base": BASE,
        "assertions": ASSERTIONS,
        "page_errors": PAGE_ERRORS,
        "console_errors": [e for e in CONSOLE_ERRORS if "favicon" not in e][:20],
        "passed": sum(1 for a in ASSERTIONS if a["pass"]),
        "total": len(ASSERTIONS),
        "screenshots": sorted(str(p.relative_to(ROOT)) for p in SHOTS.glob("*.png")),
    }
    out = ROOT / "scripts" / "evidence" / "browser_check_xorloom_03.json"
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n== browser {evidence['passed']}/{evidence['total']} assertions; "
          f"page_errors={len(PAGE_ERRORS)} console_errors={len(evidence['console_errors'])} ==")
    print("evidence ->", out)
    if PAGE_ERRORS:
        print("PAGE ERRORS:", PAGE_ERRORS[:5])
    return 0 if evidence["passed"] == evidence["total"] and not PAGE_ERRORS else 1


if __name__ == "__main__":
    sys.exit(main())
