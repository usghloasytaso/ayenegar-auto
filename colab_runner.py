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


def get_admin_ids():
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
    return sorted(recipients)


def notify_admins(text):
    if not TG_BOT_TOKEN:
        return
    for cid in get_admin_ids():
        try:
            requests.post(
                f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage",
                json={"chat_id": cid, "text": text, "parse_mode": "HTML"},
                timeout=15,
            )
        except Exception:
            pass


def send_debug_screenshot(page, caption):
    if not TG_BOT_TOKEN:
        return
    shot_path = "colab_debug.png"
    try:
        page.screenshot(path=shot_path, full_page=False)
        for cid in get_admin_ids():
            with open(shot_path, "rb") as f:
                requests.post(
                    f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendPhoto",
                    data={"chat_id": cid, "caption": caption[:1000], "parse_mode": "HTML"},
                    files={"photo": f},
                    timeout=30,
                )
    except Exception as e:
        print(f"Screenshot send warning: {e}", flush=True)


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


def trigger_colab_run_all(page):
    """اجرای مطمئن تمام سلول‌ها هم از طریق منوی گرافیکی Runtime و هم کلید میانبر"""
    try:
        page.keyboard.press("Escape")
        time.sleep(1)
    except Exception:
        pass

    # روش ۱: باز کردن منوی Runtime و کلیک روی Run all
    clicked_menu = False
    for selector in ["#runtime-menu-button", "div[role='menubar'] >> text=Runtime", "text=Runtime"]:
        try:
            loc = page.locator(selector).first
            if loc.count() > 0:
                loc.click(timeout=5000)
                time.sleep(1.5)
                run_all = page.locator("text=Run all").first
                if run_all.count() > 0:
                    run_all.click(timeout=5000)
                    clicked_menu = True
                    print("Clicked Runtime -> Run all successfully.", flush=True)
                    break
        except Exception:
            continue

    # روش ۲: ارسال کلید میانبر Ctrl+F9 به عنوان پشتیبان
    if not clicked_menu:
        try:
            page.mouse.click(640, 400)
            time.sleep(0.5)
            page.keyboard.press("Control+F9")
            print("Sent Control+F9 shortcut.", flush=True)
        except Exception as e:
            print(f"Shortcut warning: {e}", flush=True)

    time.sleep(4)

    # تایید پنجره هشدار احتمالی "Run anyway" در نوت‌بوک‌های شخصی
    for btn_sel in ["text=Run anyway", "button:has-text('Run anyway')", "mwc-button:has-text('Run anyway')"]:
        try:
            btn = page.locator(btn_sel).first
            if btn.count() > 0:
                btn.click(timeout=4000)
                print("Clicked 'Run anyway' confirmation.", flush=True)
                break
        except Exception:
            continue


def run_remote_colab():
    pending = (
        supabase.table("story_jobs")
        .select("id,status,topic")
        .in_("status", ["pending_gpu", "processing_gpu"])
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    )
    if not pending.data:
        print("No pending GPU story jobs found.", flush=True)
        return

    if not COLAB_URL or not COLAB_COOKIES_RAW:
        notify_admins("⚠️ مقادیر <code>COLAB_NOTEBOOK_URL</code> یا <code>COLAB_COOKIES_JSON</code> در GitHub Secrets ثبت نشده‌اند.")
        return

    job = pending.data[0]
    job_id = job["id"]
    print(f"Launching headless runner for job {job_id} ({job.get('topic')})...", flush=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        context = browser.new_context(viewport={"width": 1366, "height": 850})
        context.add_cookies(normalize_cookies(COLAB_COOKIES_RAW))

        page = context.new_page()
        page.goto(COLAB_URL, wait_until="domcontentloaded", timeout=90000)
        time.sleep(12)

        # بررسی اینکه آیا گوگل درخواست لاگین مجدد کرده است یا خیر
        current_url = page.url
        body_head = ""
        try:
            body_head = page.inner_text("body")[:1500]
        except Exception:
            pass

        if "accounts.google.com" in current_url or "Sign in" in body_head:
            send_debug_screenshot(
                page,
                "🔐 <b>کوکی‌های Google Colab منقضی شده‌اند!</b>\n\n"
                "سرور گیت‌هاب به صفحه ورود گوگل هدایت شد. لطفاً در مرورگر خود وارد Colab شوید، با افزونه Cookie-Editor کوکی‌های جدید را کپی و در <code>COLAB_COOKIES_JSON</code> جایگزین کنید."
            )
            browser.close()
            return

        trigger_colab_run_all(page)

        max_wait_seconds = 18 * 60
        elapsed = 0
        sent_stuck_debug = False

        while elapsed < max_wait_seconds:
            time.sleep(10)
            elapsed += 10

            res = supabase.table("story_jobs").select("status").eq("id", job_id).limit(1).execute()
            if res.data:
                st = res.data[0]["status"]
                print(f"[{elapsed}s] Current job status: {st}", flush=True)
                if st in ("completed", "cancelled", "failed_gpu"):
                    print(f"Stopping runner with status: {st}", flush=True)
                    break

                # اگر بعد از ۸۰ ثانیه هنوز وضعیت از pending_gpu تغییر نکرد، اسکرین‌شات وضعیت Colab را بفرست
                if elapsed == 80 and st == "pending_gpu" and not sent_stuck_debug:
                    sent_stuck_debug = True
                    send_debug_screenshot(
                        page,
                        "⚠️ <b>تأخیر در شروع سلول Colab (۸۰ ثانیه گذشت)</b>\n\n"
                        "تصویر فعلی محیط Google Colab روی سرور گیت‌هاب در بالا ضمیمه شد تا وضعیت اتصال GPU یا پیام احتمالی آن را ببینید."
                    )

            try:
                body_text = page.inner_text("body")
                if "Cannot connect to GPU backend" in body_text or "usage limit" in body_text.lower():
                    send_debug_screenshot(
                        page,
                        "⚠️ <b>محدودیت سهمیه GPU در Google Colab</b>\n\nسهمیه کارت گرافیک رایگان در این اکانت جیمیل پر شده است."
                    )
                    break
            except Exception:
                pass

        browser.close()


if __name__ == "__main__":
    run_remote_colab()
