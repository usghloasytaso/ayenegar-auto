import json
import time
import requests
from patchright.sync_api import sync_playwright

FLOW_URL = "https://labs.google/fx/tools/flow"


class FlowAuthRequiredError(Exception):
    def __init__(self, message, screenshot_path=""):
        super().__init__(message)
        self.screenshot_path = screenshot_path


def _load_storage_state(supabase):
    res = supabase.table("system_settings").select("flow_storage_state").eq("id", 1).limit(1).execute()
    raw = (res.data[0].get("flow_storage_state") or "").strip() if res.data else ""
    if not raw:
        return None
    return json.loads(raw)


def _save_storage_state(supabase, state_dict):
    try:
        supabase.table("system_settings").update({
            "flow_storage_state": json.dumps(state_dict, ensure_ascii=False),
            "flow_session_updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }).eq("id", 1).execute()
    except Exception as e:
        print("Refresh session save warning:", e, flush=True)


def _is_auth_or_captcha_screen(page):
    url = (page.url or "").lower()
    if "accounts.google.com" in url or "servicelogin" in url or "challenge" in url:
        return "نشست گوگل منقضی شده و صفحه ورود نمایش داده شد."
    try:
        body = (page.inner_text("body") or "").lower()[:2500]
        if any(k in body for k in ["sign in with google", "verify it's you", "unusual traffic", "i'm not a robot"]):
            return "گوگل درخواست تایید هویت یا کپچا داده است."
    except Exception:
        pass
    return None


def _click_first_visible(page, selectors, timeout=5000):
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=timeout):
                loc.click(timeout=timeout)
                return True
        except Exception:
            continue
    return False


def _fill_prompt_box(page, text):
    selectors = [
        "textarea[placeholder*='video' i]",
        "textarea[placeholder*='describe' i]",
        "textarea[placeholder*='prompt' i]",
        "textarea",
        "div[contenteditable='true'][role='textbox']",
        "div[contenteditable='true']",
    ]
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=4000):
                loc.click()
                page.keyboard.press("Control+A")
                page.keyboard.press("Backspace")
                loc.fill(text)
                return True
        except Exception:
            continue
    return False


def render_scenes_with_flow(supabase, scenes, anchor, start_index, tracker, on_scene_ready):
    """
    اجرای سکانس‌های باقی‌مانده در Google Flow با نشست ذخیره‌شده.
    پس از آماده شدن هر سکانس، تابع on_scene_ready(idx, local_mp4_path) را صدا می‌زند
    تا پیشرفت در Supabase ذخیره شود.
    """
    storage_state = _load_storage_state(supabase)
    if not storage_state:
        raise FlowAuthRequiredError(
            "هنوز هیچ نشستی از Google Flow ذخیره نشده است. لطفاً فایل flow_connect.bat را روی کامپیوتر اجرا کنید."
        )

    total_scenes = len(scenes)

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        context = browser.new_context(
            storage_state=storage_state,
            viewport={"width": 1366, "height": 860},
            locale="en-US",
        )
        page = context.new_page()

        tracker.update(percent=30, stage="اتصال به Google Flow با نشست ذخیره‌شده...")
        page.goto(FLOW_URL, wait_until="domcontentloaded", timeout=90000)
        time.sleep(8)

        auth_issue = _is_auth_or_captcha_screen(page)
        if auth_issue:
            shot = "flow_auth_needed.png"
            page.screenshot(path=shot, full_page=False)
            browser.close()
            raise FlowAuthRequiredError(auth_issue, screenshot_path=shot)

        # اگر صفحه اصلی لیست پروژه‌ها بود، روی دکمه New Project کلیک کن
        _click_first_visible(
            page,
            [
                "button:has-text('New project')",
                "button:has-text('Create with Flow')",
                "a:has-text('New project')",
                "button:has-text('Get started')",
            ],
            timeout=4000,
        )
        time.sleep(4)

        auth_issue = _is_auth_or_captcha_screen(page)
        if auth_issue:
            shot = "flow_auth_needed.png"
            page.screenshot(path=shot, full_page=False)
            browser.close()
            raise FlowAuthRequiredError(auth_issue, screenshot_path=shot)

        # انتخاب حالت عمودی 9:16 در صورت وجود دکمه تنظیمات نسبت تصویر
        _click_first_visible(page, ["button:has-text('Portrait')", "button:has-text('9:16')"], timeout=2000)

        seen_video_urls = set()
        captured_urls = []

        def handle_response(resp):
            try:
                ct = (resp.headers.get("content-type") or "").lower()
                u = resp.url
                if ("video/mp4" in ct or ".mp4" in u.lower()) and u not in seen_video_urls:
                    if not any(skip in u.lower() for skip in ["promo", "intro", "landing", "static"]):
                        captured_urls.append(u)
            except Exception:
                pass

        page.on("response", handle_response)

        # ثبت ویدیوهای موجود قبل از شروع تا اشتباهی دانلود نشوند
        try:
            for el in page.locator("video").all():
                src = el.get_attribute("src")
                if src:
                    seen_video_urls.add(src)
        except Exception:
            pass

        for idx in range(start_index, total_scenes):
            tracker.check_cancelled()
            sc = scenes[idx]
            base_pct = 32 + int((idx / total_scenes) * 48)
            tracker.update(percent=base_pct, stage=f"ارسال پرامپت سکانس {idx + 1} از {total_scenes} به Google Flow...")

            full_prompt = f"{anchor}. {sc['video_prompt']}" if anchor else sc["video_prompt"]
            full_prompt += " Vertical 9:16 portrait cinematic shot, no text, no watermark."

            if not _fill_prompt_box(page, full_prompt):
                shot = "flow_ui_changed.png"
                page.screenshot(path=shot, full_page=False)
                browser.close()
                raise FlowAuthRequiredError(
                    "کادر وارد کردن پرامپت در صفحه Flow پیدا نشد (ممکن است نیاز به تایید صفحه خوش‌آمدگویی یا ورود مجدد باشد).",
                    screenshot_path=shot,
                )

            captured_urls.clear()
            clicked_gen = _click_first_visible(
                page,
                [
                    "button[aria-label*='Generate' i]",
                    "button[aria-label*='Create' i]",
                    "button[aria-label*='Submit' i]",
                    "button:has-text('Generate')",
                    "button:has-text('Create')",
                ],
                timeout=4000,
            )
            if not clicked_gen:
                page.keyboard.press("Enter")

            # انتظار تا آماده شدن ویدیوی سکانس فعلی (حداکثر ۳ دقیقه برای هر سکانس)
            new_video_url = None
            for tick in range(45):
                tracker.check_cancelled()
                time.sleep(4)
                cur_pct = min(80, base_pct + int((tick / 45) * (48 / total_scenes)))
                tracker.update(
                    percent=cur_pct,
                    stage=f"در حال ساخت سکانس {idx + 1} از {total_scenes} در Google Flow...",
                )

                # بررسی خطای تمام شدن اعتبار یا کپچا وسط کار
                auth_issue = _is_auth_or_captcha_screen(page)
                if auth_issue:
                    shot = "flow_mid_auth.png"
                    page.screenshot(path=shot, full_page=False)
                    browser.close()
                    raise FlowAuthRequiredError(auth_issue, screenshot_path=shot)

                # روش ۱: گرفتن لینک MP4 از ترافیک شبکه
                if captured_urls:
                    new_video_url = captured_urls[-1]
                    seen_video_urls.add(new_video_url)
                    break

                # روش ۲: بررسی تگ <video> جدید در صفحه
                try:
                    for el in page.locator("video").all():
                        src = el.get_attribute("src")
                        if src and src.startswith("http") and src not in seen_video_urls:
                            new_video_url = src
                            seen_video_urls.add(src)
                            break
                    if new_video_url:
                        break
                except Exception:
                    pass

            if not new_video_url:
                shot = f"flow_timeout_scene_{idx + 1}.png"
                page.screenshot(path=shot, full_page=False)
                browser.close()
                raise FlowAuthRequiredError(
                    f"سکانس {idx + 1} در زمان مقرر آماده نشد (اسکرین‌شات وضعیت صفحه Flow ارسال شد).",
                    screenshot_path=shot,
                )

            # دانلود فایل ویدیو با کوکی‌های همین نشست
            out_mp4 = f"story_raw_{idx}.mp4"
            dl_resp = context.request.get(new_video_url, timeout=120000)
            if dl_resp.status != 200:
                vid_bytes = requests.get(new_video_url, timeout=120).content
            else:
                vid_bytes = dl_resp.body()

            with open(out_mp4, "wb") as f:
                f.write(vid_bytes)

            on_scene_ready(idx, out_mp4)

        # ذخیره نشست تازه‌شده در Supabase برای تمدید خودکار
        refreshed_state = context.storage_state()
        _save_storage_state(supabase, refreshed_state)
        browser.close()
