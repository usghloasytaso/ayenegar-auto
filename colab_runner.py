import os
import json
import time
import requests
from supabase import create_client
from playwright.sync_api import sync_playwright

SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_KEY = os.environ["SUPABASE_KEY"]
COLAB_URL = os.environ.get("COLAB_NOTEBOOK_URL", "").strip()
COLAB_COOKIES_RAW = os.environ.get("COLAB_COOKIES_JSON", "").strip()
TG_BOT_TOKEN = os.environ.get("TG_BOT_TOKEN", "").strip()
SUPER_ADMIN_CHAT_ID = os.environ.get("TG_CHAT_ID", "").strip()

supabase = create_client(SUPABASE_URL, SUPABASE_KEY)


def notify_admins(text):
    if not TG_BOT_TOKEN:
        return
    recipients = set()
    if SUPER_ADMIN_CHAT_ID:
        recipients.add(int(SUPER_ADMIN_CHAT_ID))
    try:
        admins = supabase.table("users").select("chat_id").in_("role", ["super_admin", "admin"]).execute()
        for r in (admins.data or []):
            if r.get("chat_id"):
                recipients.add(int(r["chat_id"]))
    except Exception:
        pass
    for cid in recipients:
        try:
            requests.post(
                f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage",
                json={"chat_id": cid, "text": text, "parse_mode": "HTML"},
                timeout=15,
            )
        except Exception:
            pass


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
        print("COLAB_NOTEBOOK_URL or COLAB_COOKIES_JSON is missing.")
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

        page.keyboard.press("Control+F9")
        time.sleep(4)

        try:
            run_anyway = page.locator("text=Run anyway")
            if run_anyway.count() > 0:
                run_anyway.first.click()
        except Exception:
            pass

        max_wait_seconds = 18 * 60
        elapsed = 0
        while elapsed < max_wait_seconds:
            time.sleep(15)
            elapsed += 15

            # بررسی خطاهای احتمالی محیط Colab (کمبود رم یا محدودیت GPU)
            try:
                body_text = page.inner_text("body")
                if "Cannot connect to GPU backend" in body_text or "usage limit" in body_text.lower():
                    notify_admins("⚠️ <b>هشدار Google Colab:</b> سهمیه استفاده از کارت گرافیک رایگان در اکانت فعلی به پایان رسیده است.")
                    break
                if "session crashed after using all available RAM" in body_text:
                    notify_admins("⚠️ <b>هشدار Google Colab:</b> نشست به دلیل کمبود رم ریست شد. لطفاً مجدداً تست کنید.")
                    break
            except Exception:
                pass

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
