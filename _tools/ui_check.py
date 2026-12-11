"""UI verification of the merged settings page (needs Chrome installed + live server).

usage: python _tools/ui_check.py [base_url] [screenshot_path]
"""
import os
import sys

from playwright.sync_api import sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8099").rstrip("/")
OUT = sys.argv[2] if len(sys.argv) > 2 else "docs/settings-check.png"
ERRORS: list[str] = []


def main():
    os.makedirs(os.path.dirname(OUT) or ".", exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1200})

        page.on("console", lambda m: ERRORS.append(f"console.{m.type}: {m.text}")
                if m.type == "error" else None)
        page.on("pageerror", lambda e: ERRORS.append(f"pageerror: {e}"))
        page.on("response", lambda r: ERRORS.append(f"HTTP {r.status} {r.request.method} {r.url}")
                if r.status >= 400 else None)

        # login ผ่าน UI เพื่อให้ได้ token ใน localStorage เหมือนผู้ใช้จริง
        # (admin ต้องเข้าหน้า /admin — หน้า /login สำหรับพนักงานเท่านั้น)
        # ใช้ domcontentloaded แทน networkidle/load เพราะหน้า dashboard มีสคริปต์จาก CDN
        # (SheetJS) ซึ่งจะค้างถ้าเครื่องไม่มีอินเทอร์เน็ต — ไม่ควรทำให้การทดสอบล้ม
        page.goto(f"{BASE}/admin", wait_until="domcontentloaded")
        page.fill("#username", "admin")
        page.fill("#password", "admin123")
        page.click("button[type=submit]")
        page.wait_for_url(f"{BASE}/", timeout=20000, wait_until="domcontentloaded")
        page.wait_for_timeout(2000)
        print("logged in:", page.url)

        page.goto(f"{BASE}/settings", wait_until="domcontentloaded")
        page.wait_for_timeout(1500)   # ให้ bootstrap() ยิง API ครบ

        vendor_opts = page.eval_on_selector_all("#dev-vendor option", "els => els.map(e => e.textContent)")
        print("vendor options:", vendor_opts)
        assert len(vendor_opts) == 3, vendor_opts

        def caps():
            return page.evaluate("() => ({...deviceCaps})")

        c = caps()
        print("active vendor:", c["vendor"], "| has_led:", c["has_led"])
        led_visible = page.eval_on_selector("#led-section", "el => el.style.display !== 'none'")
        print("LED section visible:", led_visible)
        assert led_visible == c["has_led"], (led_visible, c["has_led"])

        push_urls = page.eval_on_selector_all("input[id$='-push-url']", "els => els.map(e => e.value)")
        print("push urls:", push_urls)
        assert all(c["push_url_suffix"] in u for u in push_urls), (push_urls, c["push_url_suffix"])

        # สลับยี่ห้อเป็น Dahua แล้วดูว่า UI ปรับตาม (badge/LED/URL) โดยไม่ reload
        page.select_option("#dev-vendor", "dahua")
        page.click("#dev-save-btn")
        page.wait_for_timeout(1800)
        c = caps()
        print("after switch -> vendor:", c["vendor"], "| has_led:", c["has_led"])
        assert c["vendor"] == "dahua"
        led_visible = page.eval_on_selector("#led-section", "el => el.style.display !== 'none'")
        assert led_visible is False, "LED section must hide for Dahua"
        push_urls = page.eval_on_selector_all("input[id$='-push-url']", "els => els.map(e => e.value)")
        print("push urls (dahua):", push_urls[:2])
        assert all("/NotificationInfo/TollgateInfo" in u for u in push_urls), push_urls
        badge = page.eval_on_selector("#cam-car_entry-mode-badge", "el => el.textContent.trim()")
        print("camera badge:", badge)
        assert "Dahua" in badge, badge
        page.screenshot(path=OUT, full_page=False)
        print("screenshot:", OUT)

        # สลับกลับเป็น Hikvision ผ่าน dropdown (ค่าเริ่มต้นของโปรเจ็คนี้)
        page.select_option("#dev-vendor", "hikvision")
        page.click("#dev-save-btn")
        page.wait_for_timeout(1500)
        assert caps()["vendor"] == "hikvision"
        led_visible = page.eval_on_selector("#led-section", "el => el.style.display !== 'none'")
        assert led_visible is True

        # ปิดสวิตช์ไม้กั้น/IPC แล้วบันทึกได้
        page.select_option("#dev-barrier", "0")
        page.select_option("#dev-trust", "0")
        page.click("#dev-save-btn")
        page.wait_for_timeout(1500)
        c = caps()
        print("switches:", c["barrier_enabled"], c["trust_list_enabled"])
        assert c["barrier_enabled"] is False and c["trust_list_enabled"] is False

        # คืนค่าเดิม
        page.select_option("#dev-barrier", "1")
        page.select_option("#dev-trust", "1")
        page.click("#dev-save-btn")
        page.wait_for_timeout(1200)

        browser.close()

    print("\nJS errors:", ERRORS if ERRORS else "none")
    assert not ERRORS, ERRORS
    print("=== UI CHECK PASSED ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
