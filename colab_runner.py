import os
import json
import time
from supabase import create_client
from playwright.sync_api import sync_playwright

SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_KEY = os.environ["SUPABASE_KEY"]
COLAB_URL = os.environ.get("COLAB_NOTEBOOK_URL", "").strip()
COLAB_COOKIES_RAW = os.environ.get("COLAB_COOKIES_JSON", "").strip()

supabase = create_client(SUPABASE_URL, SUPABASE_KEY)


def normalize_cookies(raw_json):
    cookies = json.loads(raw_json)
    cleaned = []
    for c in cookies:
        item = {
            "name": c["name"],
            "value": c["value"],
            "domain": c.get("domain", ".google.com"),
            "path": c.get("path", "/"),
            "secure": bool(c.get("secure", True)),
            "httpOnly": bool(c.get("httpOnly", False)),
        }
        ss = str(c.get("sameSite", "")).lower()
        if ss in ("strict", "lax", "none"):
            item["sameSite"] = ss.capitalize()
        cleaned.append(item)
    return cleaned


def run_remote_colab():
    pending = supabase.table("story_jobs").select("id,status").in_("status", ["pending_gpu", "processing_gpu"]).limit(1).execute()
    if not pending.data:
        print("No pending GPU story jobs found.")
        return

    if not COLAB_URL or not COLAB_COOKIES_RAW:
        print("COLAB_NOTEBOOK_URL or COLAB_COOKIES_JSON is missing in GitHub Secrets.")
        return

    job_id = pending.data[0]["id"]
    print(f"Launching headless international runner for job {job_id}...")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        context = browser.new_context(viewport={"width": 1280, "height": 800})
        context.add_cookies(normalize_cookies(COLAB_COOKIES_RAW))

        page = context.new_page()
        page.goto(COLAB_URL, wait_until="domcontentloaded", timeout=90000)
        time.sleep(10)

        # اجرای تمام سلول‌ها با میانبر استاندارد Colab (Ctrl + F9)
        page.keyboard.press("Control+F9")
        time.sleep(4)

        # تایید پنجره هشدار احتمالی "Run anyway" در نوت‌بوک‌های شخصی
        try:
            run_anyway = page.locator("text=Run anyway")
            if run_anyway.count() > 0:
                run_anyway.first.click()
        except Exception:
            pass

        # نگه داشتن نشست فعال روی سرور بین‌المللی گیت‌هاب تا اتمام رندر (حداکثر ۱۸ دقیقه)
        max_wait_seconds = 18 * 60
        elapsed = 0
        while elapsed < max_wait_seconds:
            time.sleep(15)
            elapsed += 15
            res = supabase.table("story_jobs").select("status").eq("id", job_id).limit(1).execute()
            if res.data:
                st = res.data[0]["status"]
                print(f"[{elapsed}s] Current job status: {st}")
                if st == "completed":
                    print("Colab finished successfully!")
                    break

        browser.close()


if __name__ == "__main__":
    run_remote_colab()
