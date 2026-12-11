import os
import json
import time
import shutil
import tempfile
import requests
from patchright.sync_api import sync_playwright

FLOW_URL = "https://labs.google/fx/tools/flow"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
EXTENSION_DIR = os.path.join(BASE_DIR, "extension")

# باید دقیقاً با SHARED_USER_AGENT داخل flow_connect.py روی کامپیوتر شما یکسان باشد
SHARED_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36"
)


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


def _inject_storage_state(context, storage_state):
    """تزریق پاک‌سازی‌شده کوکی‌ها و localStorage به پروفایل دارای اکستنشن"""
    cookies = storage_state.get("cookies") or []
    allowed = {"name", "value", "domain", "path", "expires", "httpOnly", "secure", "sameSite"}
    clean_cookies = []

    for c in cookies:
        if not c.get("name") or not c.get("domain"):
            continue
        item = {k: v for k, v in c.items() if k in allowed and v is not None}
        if item.get("sameSite") not in ("Strict", "Lax", "None"):
            item.pop("sameSite", None)
        clean_cookies.append(item)

    if clean_cookies:
        try:
            context.add_cookies(clean_cookies)
        except Exception:
            for c in clean_cookies:
                try:
                    context.add_cookies([c])
                except Exception:
                    continue

    origins = storage_state.get("origins") or []
    origins_map = {}
    for item in origins:
        org = item.get("origin")
        ls = item.get("localStorage") or []
        if org and ls:
            origins_map[org] = ls

    if origins_map:
        js = f"""
        (() => {{
          const map = {json.dumps(origins_map, ensure_ascii=False)};
          const items = map[window.location.origin];
          if (!items) return;
          for (const entry of items) {{
            try {{ window.localStorage.setItem(entry.name, entry.value); }} catch (e) {{}}
          }}
        }})();
        """
        context.add_init_script(js)


def _is_auth_or_region_screen(page):
    url = (page.url or "").lower()
    if any(k in url for k in ["accounts.google.com", "servicelogin", "challenge"]):
        return "نشست گوگل منقضی شده و صفحه ورود نمایش داده شد."
    try:
        body = (page.inner_text("body") or "").lower()[:2500]
        if any(k in body for k in [
            "در کشور شما در دسترس نیست",
            "not available in your country",
            "isn't available in your country",
        ]):
            return "صفحه محدودیت کشور در Flow نمایش داده شد (مطمئن شوید پوشه extension در ریشه ریپازیتوری گیت‌هاب آپلود شده است)."
        if any(k in body for k in [
            "choose an account",
            "sign in with google",
            "verify it's you",
            "unusual traffic",
            "i'm not a robot",
        ]):
            return "گوگل درخواست ورود مجدد، تایید هویت یا کپچا داده است."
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
    اجرای سکانس‌های باقی‌مانده در Google Flow با نشست ذخیره‌شده و اکستنشن.
    پس از آماده شدن هر سکانس، تابع on_scene_ready(idx, local_mp4_path) را صدا می‌زند
    تا پیشرفت در Supabase ذخیره شود.
    """
    storage_state = _load_storage_state(supabase)
    if not storage_state:
        raise FlowAuthRequiredError(
            "هنوز هیچ نشستی از Google Flow ذخیره نشده است. لطفاً فایل flow_connect.bat را روی کامپیوتر اجرا کنید."
        )

    total_scenes = len(scenes)
    has_ext = os.path.isfile(os.path.join(EXTENSION_DIR, "manifest.json"))
    has_display = bool(os.environ.get("DISPLAY"))

    args = [
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--lang=en-US",
        "--disable-features=BoundSessionCredentials,DeviceBoundSessionCredentials,StandardBoundSessionCredentials",
    ]
    if has_ext:
        print(f"Loading Flow extension from: {EXTENSION_DIR}", flush=True)
        args.extend([
            f"--disable-extensions-except={EXTENSION_DIR}",
            f"--load-extension={EXTENSION_DIR}",
        ])
    if has_ext and not has_display:
        args.append("--headless=new")

    headless_mode = (not has_display) and (not has_ext)
    profile_dir = tempfile.mkdtemp(prefix="flow_run_")

    try:
        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                user_data_dir=profile_dir,
                headless=headless_mode,
                args=args,
                user_agent=SHARED_USER_AGENT,
                viewport={"width": 1366, "height": 860},
                locale="en-US",
            )
            _inject_storage_state(context, storage_state)
            page = context.pages[0] if context.pages else context.new_page()

            tracker.update(percent=30, stage="اتصال به Google Flow همراه با اکستنشن و نشست ذخیره‌شده...")
            page.goto(FLOW_URL, wait_until="domcontentloaded", timeout=90000)
            time.sleep(10)

            issue = _is_auth_or_region_screen(page)
            if issue:
                shot = "flow_auth_needed.png"
                page.screenshot(path=shot, full_page=False)
                context.close()
                raise FlowAuthRequiredError(issue, screenshot_path=shot)

            # ورود به صفحه ساخت پروژه جدید در صورت نمایش صفحه ابتدایی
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
            time.sleep(5)

            issue = _is_auth_or_region_screen(page)
            if issue:
                shot = "flow_auth_needed.png"
                page.screenshot(path=shot, full_page=False)
                context.close()
                raise FlowAuthRequiredError(issue, screenshot_path=shot)

            # انتخاب نسبت تصویر عمودی 9:16 در صورت مشاهده دکمه آن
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
                    context.close()
                    raise FlowAuthRequiredError(
                        "کادر وارد کردن پرامپت در صفحه Flow پیدا نشد.",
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

                new_video_url = None
                for tick in range(45):
                    tracker.check_cancelled()
                    time.sleep(4)
                    cur_pct = min(80, base_pct + int((tick / 45) * (48 / total_scenes)))
                    tracker.update(
                        percent=cur_pct,
                        stage=f"در حال ساخت سکانس {idx + 1} از {total_scenes} در Google Flow...",
                    )

                    issue = _is_auth_or_region_screen(page)
                    if issue:
                        shot = "flow_mid_auth.png"
                        page.screenshot(path=shot, full_page=False)
                        context.close()
                        raise FlowAuthRequiredError(issue, screenshot_path=shot)

                    if captured_urls:
                        new_video_url = captured_urls[-1]
                        seen_video_urls.add(new_video_url)
                        break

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
                    context.close()
                    raise FlowAuthRequiredError(
                        f"سکانس {idx + 1} در زمان مقرر آماده نشد.",
                        screenshot_path=shot,
                    )

                out_mp4 = f"story_raw_{idx}.mp4"
                dl_resp = context.request.get(new_video_url, timeout=120000)
                vid_bytes = dl_resp.body() if dl_resp.status == 200 else requests.get(new_video_url, timeout=120).content
                with open(out_mp4, "wb") as f:
                    f.write(vid_bytes)

                on_scene_ready(idx, out_mp4)

            # ذخیره نشست تازه‌شده در Supabase برای تمدید خودکار
            _save_storage_state(supabase, context.storage_state())
            context.close()
    finally:
        shutil.rmtree(profile_dir, ignore_errors=True)
