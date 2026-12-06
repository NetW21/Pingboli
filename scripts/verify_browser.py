import os
import shutil
from playwright.sync_api import sync_playwright

os.makedirs("docs/screenshots", exist_ok=True)
VIDEO_TMP_DIR = "docs/screenshots/_tmp_video"


def assert_no_horizontal_overflow(page, label: str):
    dims = page.evaluate(
        "() => ({ scrollW: document.documentElement.scrollWidth, innerW: window.innerWidth })"
    )
    if dims["scrollW"] > dims["innerW"]:
        raise AssertionError(
            f"Horizontal overflow at {label}: scrollWidth={dims['scrollW']} > innerWidth={dims['innerW']}"
        )


def assert_phone_chrome_budget(page):
    heights = page.evaluate(
        """() => {
            const header = document.querySelector('header');
            const nav = document.querySelector('nav[aria-label="Bottom Navigation"]');
            const hRect = header ? header.getBoundingClientRect().height : 0;
            const nRect = nav ? nav.getBoundingClientRect().height : 0;
            return { headerH: hRect, navH: nRect, totalH: hRect + nRect, viewportH: window.innerHeight };
        }"""
    )
    if heights["totalH"] / heights["viewportH"] > 0.15:
        raise AssertionError(f"Chrome exceeds 15% phone budget: {heights}")


def assert_touch_target(locator, label: str, min_h: int = 48):
    box = locator.bounding_box()
    if not box or box["height"] < min_h:
        raise AssertionError(f"Touch target too small for {label}: {box}")


def run_verification():
    console_errors = []
    page_errors = []

    if os.path.exists(VIDEO_TMP_DIR):
        shutil.rmtree(VIDEO_TMP_DIR)
    os.makedirs(VIDEO_TMP_DIR, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        # 1. Desktop E2E + ~10s Video Recording + 3 Motion/Icon Screenshots
        d_ctx = browser.new_context(
            viewport={"width": 1440, "height": 900},
            record_video_dir=VIDEO_TMP_DIR,
            record_video_size={"width": 1280, "height": 800},
        )
        page = d_ctx.new_page()
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
        page.on("pageerror", lambda err: page_errors.append(str(err)))

        page.goto("http://127.0.0.1:3000", wait_until="networkidle")
        page.get_by_role("link", name="PingBoli").wait_for(state="visible", timeout=10000)
        assert_no_horizontal_overflow(page, "desktop-initial")

        # Reset demo cleanly
        page.get_by_role("button", name="Settings").click()
        page.get_by_role("button", name="Reset Demo").click()
        page.wait_for_timeout(450)

        # Measure canvas-to-reply gap before action runs (verify zero layout shift from data-flow slot)
        canvas_y_before = page.get_by_label("Voice waveform").bounding_box()["y"]
        reply_y_before = page.get_by_label("Assistant Reply").bounding_box()["y"]
        gap_before = reply_y_before - canvas_y_before

        # Trigger fault (toast slides in from top) & open Log -> Sites to verify DeviceIcons + port dots
        page.get_by_role("button", name="Settings").click()
        page.get_by_role("button", name="Inject Fault").click()
        page.wait_for_selector("text=Fault injected on Fortigate-01 port2", timeout=5000)
        page.wait_for_timeout(800)

        page.get_by_role("button", name="Log").click()
        page.get_by_role("button", name="Sites").click()
        page.wait_for_selector("text=Fortigate-01", timeout=5000)
        page.wait_for_selector("text=4,342", timeout=5000)
        tile_count = page.get_by_test_id("device-icon-tile").count()
        assert tile_count >= 3, f"Expected >=3 device icon tiles in Sites, got {tile_count}"
        page.wait_for_timeout(1200)
        page.screenshot(path="docs/screenshots/motion_01_sites_icons.png", full_page=False)
        page.get_by_role("button", name="Close").click()

        # Run voice/text command -> check data-flow line causes zero layout shift
        input_box = page.get_by_label("Command text input")
        input_box.fill("Fortigate-01 port2 par CRC errors kitne hain?")
        page.get_by_role("button", name="Send").click()
        page.wait_for_selector("text=4342 CRC errors", timeout=8000)
        canvas_y_after = page.get_by_label("Voice waveform").bounding_box()["y"]
        reply_y_after = page.get_by_label("Assistant Reply").bounding_box()["y"]
        gap_after = reply_y_after - canvas_y_after
        assert abs(gap_after - gap_before) < 2.0, (
            f"Layout shift detected in data-flow slot! gap_before={gap_before}, gap_after={gap_after}"
        )
        page.wait_for_timeout(1200)

        # Stage P2 -> barge-in interrupt to P1 (ripple + P2->P1 flip + confirmation banner)
        input_box.fill("Fortigate-01 port2 ke liye P2 ticket banao")
        page.get_by_role("button", name="Send").click()
        page.wait_for_selector("text=Open P2 ticket for Fortigate-01?", timeout=8000)
        page.wait_for_timeout(1100)

        input_box.fill("Ruko, isko P1 kar de")
        page.get_by_role("button", name="Send").click()
        page.wait_for_selector("text=Open P1 ticket for Fortigate-01?", timeout=8000)
        page.wait_for_timeout(1100)
        page.screenshot(path="docs/screenshots/motion_02_confirm_flow.png", full_page=False)

        # Confirm P1 ticket -> wait for toast + open Tickets drawer
        page.get_by_role("button", name="Confirm").click()
        page.wait_for_selector("text=INC-103", timeout=8000)
        page.wait_for_timeout(1000)
        page.get_by_role("button", name="Tickets").click()
        page.wait_for_selector("text=INC-103", timeout=5000)
        assert page.get_by_test_id("device-icon-tile").count() >= 3
        page.wait_for_timeout(1200)
        page.screenshot(path="docs/screenshots/motion_03_tickets_icons.png", full_page=False)
        page.get_by_role("button", name="Close").click()

        # Check Animations toggle in Settings -> Off & verify data-animations attribute
        page.get_by_role("button", name="Settings").click()
        anim_btn = page.get_by_role("button", name="Toggle Animations")
        assert_touch_target(anim_btn, "animations-toggle")
        anim_btn.click()
        page.wait_for_timeout(200)
        assert page.evaluate("document.documentElement.getAttribute('data-animations')") == "off"
        # Turn back On
        anim_btn.click()
        assert page.evaluate("document.documentElement.getAttribute('data-animations')") == "on"
        page.get_by_role("button", name="Close").click()

        # Check Metrics page skeleton + loaded state
        page.get_by_label("Open Debug and Metrics").click()
        page.wait_for_selector("text=Debug & Metrics", timeout=8000)
        page.wait_for_selector("text=Recent Turns", timeout=8000)
        assert_no_horizontal_overflow(page, "desktop-metrics")
        page.wait_for_timeout(800)

        video_path = page.video.path()
        d_ctx.close()

        # Move captured video to docs/screenshots/pingboli_motion_demo.webm
        final_video = "docs/screenshots/pingboli_motion_demo.webm"
        if os.path.exists(final_video):
            os.remove(final_video)
        shutil.move(video_path, final_video)
        shutil.rmtree(VIDEO_TMP_DIR, ignore_errors=True)

        # 2. Reduced-Motion + Mobile (390x844) Verification
        rm_ctx = browser.new_context(
            viewport={"width": 390, "height": 844},
            reduced_motion="reduce",
        )
        rm_page = rm_ctx.new_page()
        rm_page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
        rm_page.on("pageerror", lambda err: page_errors.append(str(err)))

        rm_page.goto("http://127.0.0.1:3000", wait_until="networkidle")
        rm_page.get_by_role("link", name="PingBoli").wait_for(state="visible", timeout=10000)
        assert_no_horizontal_overflow(rm_page, "phone-reduced-motion")
        assert_phone_chrome_budget(rm_page)

        # Open Log -> Sites under prefers-reduced-motion: verify tile pulse animation is disabled
        rm_page.get_by_role("button", name="Log").click()
        rm_page.get_by_role("button", name="Sites").click()
        rm_page.wait_for_selector("text=Fortigate-01", timeout=5000)
        tile_anim = rm_page.evaluate(
            """() => {
                const el = document.querySelector('[data-testid="device-icon-tile"]');
                return el ? getComputedStyle(el).animationName : '';
            }"""
        )
        assert tile_anim == "none", f"Expected tile animationName==='none' under reduced motion, got {tile_anim!r}"
        assert_no_horizontal_overflow(rm_page, "phone-sites-drawer")
        rm_ctx.close()

        browser.close()

    if console_errors or page_errors:
        raise RuntimeError(f"Browser errors detected! console={console_errors} page={page_errors}")
    print("ALL MOTION, DEVICE ICON, VIDEO, REDUCED-MOTION & ZERO-SHIFT CHECKS PASSED WITH 0 ERRORS.")


if __name__ == "__main__":
    run_verification()
