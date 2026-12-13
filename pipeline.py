import os
import io
import re
import glob
import html
import json
import time
import wave
import base64
import asyncio
import subprocess
from datetime import datetime, timezone
import numpy as np
import requests
import edge_tts
import arabic_reshaper
from bidi.algorithm import get_display
from PIL import Image, ImageOps, ImageDraw, ImageFont, features as pil_features
from google import genai
from google.genai import types
from supabase import create_client
from moviepy.editor import (
    ImageClip,
    VideoFileClip,
    AudioFileClip,
    AudioClip,
    CompositeVideoClip,
    CompositeAudioClip,
    concatenate_videoclips,
    concatenate_audioclips,
    vfx,
)

try:
    from proglog import ProgressBarLogger
except Exception:
    ProgressBarLogger = None

if not hasattr(Image, "ANTIALIAS"):
    Image.ANTIALIAS = Image.LANCZOS

HAS_RAQM = pil_features.check("raqm")
print(f"Pillow native RTL (raqm/HarfBuzz) available: {HAS_RAQM}", flush=True)

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_KEY = os.environ["SUPABASE_KEY"]
DEFAULT_MAKE_PUBLISH_URL = os.environ.get("MAKE_PUBLISH_WEBHOOK_URL", "")
DEFAULT_MAKE_ANALYTICS_URL = os.environ.get("MAKE_ANALYTICS_WEBHOOK_URL", "")
TG_BOT_TOKEN = os.environ["TG_BOT_TOKEN"]
SUPER_ADMIN_CHAT_ID = int(os.environ["TG_CHAT_ID"])
TARGET_PAGE_ID = os.environ.get("TARGET_PAGE_ID", "").strip()
TARGET_JOB_ID = os.environ.get("TARGET_JOB_ID", "").strip()
STORY_ENGINE = (os.environ.get("STORY_ENGINE") or "flow").strip().lower()

# بازه به‌روزرسانی خودکار تحلیل پیج (به ساعت)؛ برای تحلیل زنده در هر بار کلیک، این عدد را 0 بگذارید
ANALYTICS_REFRESH_HOURS = 24

WORKER_IMAGE_URL = "https://ayenegar-panel.jacklony208080.workers.dev/api/image"

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36"
    ),
    "Accept": "audio/mpeg,audio/*;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

SURAH_AYAH_COUNTS = [
    7, 286, 200, 176, 120, 165, 206, 75, 129, 109,
    123, 111, 43, 52, 99, 128, 111, 110, 98, 135,
    112, 78, 118, 64, 77, 227, 93, 88, 69, 60,
    34, 30, 73, 54, 45, 83, 182, 88, 75, 85,
    54, 53, 89, 59, 37, 35, 38, 29, 18, 45,
    60, 49, 62, 55, 78, 96, 29, 22, 24, 13,
    14, 11, 11, 18, 12, 12, 30, 52, 52, 44,
    28, 28, 20, 56, 40, 31, 50, 40, 46, 42,
    29, 19, 36, 25, 22, 17, 19, 26, 30, 20,
    15, 21, 11, 8, 8, 19, 5, 8, 8, 11,
    11, 8, 3, 9, 5, 4, 7, 3, 6, 3,
    5, 4, 5, 6,
]

supabase = create_client(SUPABASE_URL, SUPABASE_KEY)
client = genai.Client(api_key=GEMINI_API_KEY, http_options={"api_version": "v1beta"})

STYLE_PROMPTS = {
    "cinematic_gold": "hyper-realistic, volumetric golden divine light, deep emerald and midnight blue atmosphere, 8k, no text",
    "cosmic_epic": "epic cosmic scale, glowing nebulae, stars and divine light rays, ultra detailed cinematic, 8k, no text",
    "heavenly_nature": "breathtaking serene paradise nature, crystal rivers, lush valleys, soft morning sunbeams, 8k, no text",
    "islamic_art": "majestic ancient Islamic architecture, sacred geometry, golden lanterns, warm spiritual atmosphere, 8k, no text",
    "noir_thriller": "moody teal and amber cinematic lighting, 35mm anamorphic lens, shallow depth of field, photorealistic film grain, 24fps",
}

_RESHAPER_FA = arabic_reshaper.ArabicReshaper({
    "delete_harakat": True,
    "support_ligatures": True,
})
_RESHAPER_AR = arabic_reshaper.ArabicReshaper({
    "delete_harakat": False,
    "support_ligatures": True,
})


def get_page_recipients(page):
    recipients = {SUPER_ADMIN_CHAT_ID}
    if page.get("owner_chat_id"):
        recipients.add(int(page["owner_chat_id"]))
    try:
        admins = supabase.table("users").select("chat_id").in_("role", ["super_admin", "admin"]).execute()
        for row in (admins.data or []):
            if row.get("chat_id"):
                recipients.add(int(row["chat_id"]))
    except Exception:
        pass
    try:
        mgrs = supabase.table("page_managers").select("manager_chat_id").eq("page_id", page["id"]).execute()
        for row in (mgrs.data or []):
            if row.get("manager_chat_id"):
                recipients.add(int(row["manager_chat_id"]))
    except Exception:
        pass
    return sorted(recipients)


class LiveProgressTracker:
    def __init__(self, page_id, page_handle, recipient_chat_ids, job_id=""):
        self.page_id = page_id
        self.page_handle = page_handle
        self.job_id = job_id
        self.chat_ids = recipient_chat_ids if isinstance(recipient_chat_ids, list) else [recipient_chat_ids]
        self.message_ids = {}
        self.percent = 0
        self.stage = "آماده‌سازی..."
        self.topic = ""
        self.retry_note = ""
        self.completed_steps = []
        self.last_text = ""
        self.last_edit_ts = 0.0
        self.rate_limited_until = 0.0

    def _render_bar(self, percent):
        filled = max(0, min(10, round(percent / 10)))
        return "🟩" * filled + "⬜" * (10 - filled)

    def _cancel_kb(self):
        cb = f"act:cancel_job:{self.job_id}" if self.job_id else f"act:cancel_page:{self.page_id}"
        return {"inline_keyboard": [[{"text": "🛑 لغو عملیات", "callback_data": cb}]]}

    def check_cancelled(self):
        if self.job_id:
            j_res = supabase.table("story_jobs").select("status").eq("id", self.job_id).limit(1).execute()
            if j_res.data and j_res.data[0].get("status") == "cancelled":
                raise InterruptedError("عملیات توسط مدیر لغو شد.")
        res = supabase.table("pages").select("custom_topic").eq("id", self.page_id).limit(1).execute()
        if res.data and res.data[0].get("custom_topic") == "__CANCEL__":
            supabase.table("pages").update({"custom_topic": ""}).eq("id", self.page_id).execute()
            raise InterruptedError("عملیات توسط مدیر لغو شد.")

    def _add_done(self, note):
        clean = str(note or "").strip()
        if clean and (not self.completed_steps or self.completed_steps[-1] != clean):
            self.completed_steps.append(clean)

    def _build_text(self):
        lines = [
            f"🎛️ <b>{html.escape(self.page_handle)} | مانیتورینگ زنده</b>",
            "",
            f"📊 پیشرفت: <b>{self.percent}%</b>",
            self._render_bar(self.percent),
            "",
        ]
        if self.topic:
            lines.append(f"📌 <b>موضوع:</b> {html.escape(self.topic)}")
        lines.append(f"⏳ <b>مرحله فعلی:</b> {html.escape(self.stage)}")

        if self.completed_steps:
            visible_steps = self.completed_steps[-10:]
            lines.append("\n📋 <b>مراحل انجام‌شده:</b>")
            if len(self.completed_steps) > 10:
                lines.append(f"<i>(... و {len(self.completed_steps) - 10} مرحله قبلی)</i>")
            for st in visible_steps:
                lines.append(f"✅ {html.escape(st)}")

        if self.retry_note:
            lines.append(f"\n🚨 <b>هشدار / تلاش مجدد:</b>\n<code>{html.escape(self.retry_note)}</code>")
        return "\n".join(lines)

    def _edit_all(self, text, reply_markup=None, force=False):
        now = time.time()
        if now < self.rate_limited_until:
            if not force:
                return
            time.sleep(min(5.0, max(0.0, self.rate_limited_until - now)))

        if not force and (now - self.last_edit_ts) < 1.2:
            time.sleep(1.2 - (now - self.last_edit_ts))

        self.last_edit_ts = time.time()
        for cid in self.chat_ids:
            if cid not in self.message_ids:
                continue
            payload = {
                "chat_id": cid,
                "message_id": self.message_ids[cid],
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }
            if reply_markup is not None:
                payload["reply_markup"] = reply_markup
            try:
                resp = requests.post(
                    f"https://api.telegram.org/bot{TG_BOT_TOKEN}/editMessageText",
                    json=payload,
                    timeout=15,
                ).json()
                if not resp.get("ok"):
                    if resp.get("error_code") == 429:
                        wait_s = int((resp.get("parameters") or {}).get("retry_after", 3))
                        self.rate_limited_until = time.time() + wait_s + 0.5
                    elif "message is not modified" not in str(resp.get("description", "")).lower():
                        print(f"Telegram edit warning ({cid}): {resp.get('description')}", flush=True)
            except Exception as e:
                print(f"Telegram edit exception ({cid}): {e}", flush=True)

    def start(self, stage="اتصال و بررسی تنظیمات پیج...", percent=5):
        self.percent = percent
        self.stage = stage
        text = self._build_text()
        self.last_text = text
        print(f"[{self.percent}%] {self.stage}", flush=True)
        for cid in self.chat_ids:
            try:
                r = requests.post(
                    f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage",
                    json={"chat_id": cid, "text": text, "parse_mode": "HTML", "reply_markup": self._cancel_kb()},
                    timeout=15,
                ).json()
                if r.get("ok"):
                    self.message_ids[cid] = r["result"]["message_id"]
            except Exception as e:
                print(f"Telegram start error ({cid}):", e, flush=True)

    def update(self, percent=None, stage=None, topic=None, retry_note=None, done_note=None, force=False):
        self.check_cancelled()
        if done_note:
            self._add_done(done_note)
        if percent is not None:
            self.percent = percent
        if stage is not None:
            self.stage = stage
        if topic is not None:
            self.topic = topic
        if retry_note is not None:
            self.retry_note = retry_note

        print(f"[{self.percent}%] {self.stage}", flush=True)
        text = self._build_text()
        if text == self.last_text:
            return
        self.last_text = text
        self._edit_all(text, reply_markup=self._cancel_kb(), force=force)

    def handoff_to_local_flow(self, job_id, story_poll=None):
        self._add_done("سناریوی ۶ سکانسی (با اعمال تحلیل رشد) ذخیره شد")
        poll_block = ""
        if isinstance(story_poll, dict) and story_poll.get("question"):
            opts = story_poll.get("options") or []
            opt_line = f"\n   گزینه‌ها: {' | '.join(opts[:2])}" if opts else ""
            poll_block = (
                f"\n\n💡 <b>پیشنهاد استوری پیش‌تولید (قبل از انتشار پست بگذارید):</b>\n"
                f"❓ {html.escape(str(story_poll['question']))}{html.escape(opt_line)}"
            )
        text = (
            f"📝 <b>سناریوی ۶ سکانسی «{html.escape(self.topic)}» آماده شد!</b>\n"
            f"🟩🟩🟩⬜⬜⬜⬜⬜⬜⬜ <b>30%</b>\n\n"
            "🖥 سفارش به صف <b>ایجنت محلی Google Flow</b> روی سیستم شما ارسال شد.\n"
            f"اگر فایل <code>start_flow_agent.bat</code> باز است، تا چند ثانیه دیگر رندر خودکار شروع می‌شود.{poll_block}"
        )
        kb = {
            "inline_keyboard": [
                [{"text": "⚡ لغو و ساخت با Cloudflare AI", "callback_data": f"act:fallback_cf:{job_id}"}],
                [{"text": "🛑 لغو عملیات", "callback_data": f"act:cancel_job:{job_id}"}],
            ]
        }
        self._edit_all(text, reply_markup=kb, force=True)

    def complete(self, summary_html, video_url=None, video_file_path=None):
        handle_clean = self.page_handle.replace("@", "")
        ig_url = f"https://www.instagram.com/{handle_clean}/"
        buttons = [[{"text": f"📱 باز کردن {self.page_handle}", "url": ig_url}]]
        if video_url:
            buttons[0].insert(0, {"text": "🎬 دانلود ویدیو", "url": video_url})
        buttons.append([{"text": "🏠 منوی اصلی ربات", "callback_data": "act:main"}])

        self._edit_all(summary_html, reply_markup={"inline_keyboard": buttons}, force=True)
        if video_file_path and os.path.exists(video_file_path):
            for cid in self.chat_ids:
                try:
                    with open(video_file_path, "rb") as vf:
                        requests.post(
                            f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendVideo",
                            data={"chat_id": cid, "caption": f"🎬 <b>{html.escape(self.topic)}</b>", "parse_mode": "HTML"},
                            files={"video": vf},
                            timeout=120,
                        )
                except Exception as e:
                    print(f"Telegram sendVideo error ({cid}):", e, flush=True)

    def fail(self, error_msg):
        short_err = str(error_msg)[:600]
        is_cancel = "لغو شد" in short_err
        title = "🛑 <b>عملیات متوقف شد</b>" if is_cancel else f"❌ <b>خطا در اجرای پیج {html.escape(self.page_handle)}</b>"
        text = f"{title}\n\n📍 <b>مرحله ({self.percent}%):</b> {html.escape(self.stage)}\n📝 <code>{html.escape(short_err)}</code>"
        self._edit_all(
            text,
            reply_markup={"inline_keyboard": [[{"text": "🏠 منوی اصلی", "callback_data": "act:main"}]]},
            force=True,
        )


def make_render_logger(tracker, start_pct=94, end_pct=96):
    if ProgressBarLogger is None or tracker is None:
        return None

    class MoviePyTelegramLogger(ProgressBarLogger):
        def __init__(self):
            super().__init__()
            self.last_reported = -1
            self.last_ts = 0.0

        def bars_callback(self, bar, attr, value, old_value=None):
            if bar != "t" or attr != "index":
                return
            total = (self.bars.get("t") or {}).get("total") or 0
            if total <= 0:
                return
            frac = min(1.0, max(0.0, value / total))
            pct_int = int(frac * 100)
            now = time.time()
            if (pct_int >= self.last_reported + 20 and (now - self.last_ts) >= 3.5) or (pct_int == 100 and self.last_reported < 100):
                self.last_reported = pct_int
                self.last_ts = now
                mapped = start_pct + int(frac * (end_pct - start_pct))
                try:
                    tracker.update(
                        percent=mapped,
                        stage=f"رندر و کدگذاری نهایی ویدیو MP4 ({pct_int}%)...",
                    )
                except InterruptedError:
                    raise
                except Exception:
                    pass

    return MoviePyTelegramLogger()


def _parse_json_response(raw_text):
    cleaned = (raw_text or "").strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    return json.loads(cleaned)


def call_gemini_with_fallback(prompt, tracker=None, stage_base_percent=15, json_mode=True, stage_label="نگارش سناریو و انتخاب آیه مرتبط"):
    models = [
        "gemini-2.5-pro",
        "gemini-3.1-pro-preview",
        "gemini-2.5-flash",
        "gemini-3-flash-preview",
        "gemini-3.5-flash-lite",
        "gemini-2.5-flash-lite",
    ]
    errors_log = []
    cfg = {"response_mime_type": "application/json"} if json_mode else None

    for idx, model_name in enumerate(models):
        for attempt in range(2):
            try:
                if tracker:
                    label = (
                        f"{stage_label} ({model_name})..."
                        if attempt == 0
                        else f"{stage_label} با {model_name} (تلاش {attempt + 1})..."
                    )
                    pct = min(stage_base_percent + 8, stage_base_percent + idx)
                    tracker.update(percent=pct, stage=label)
                res = client.models.generate_content(model=model_name, contents=prompt, config=cfg)
                parsed = _parse_json_response(res.text) if json_mode else (res.text or "").strip()
                if tracker and tracker.retry_note:
                    tracker.update(retry_note="")
                return parsed
            except InterruptedError:
                raise
            except Exception as e:
                err_str = str(e)
                errors_log.append(f"{model_name}: {err_str[:110]}")
                if tracker:
                    next_hint = "تلاش مجدد..." if attempt == 0 and "404" not in err_str else "سوییچ به مدل جایگزین..."
                    tracker.update(retry_note=f"خطا در {model_name}: {err_str[:90]} | {next_hint}")
                if "404" in err_str or "NOT_FOUND" in err_str:
                    break
                if attempt == 0:
                    time.sleep(8)

    try:
        for m in client.models.list():
            m_name = getattr(m, "name", "").replace("models/", "")
            if "gemini" in m_name and not any(x in m_name for x in ["embedding", "imagen", "veo", "tts", "aqa"]):
                try:
                    if tracker:
                        tracker.update(stage=f"{stage_label} با مدل کشف‌شده ({m_name})...")
                    res = client.models.generate_content(model=m_name, contents=prompt, config=cfg)
                    parsed = _parse_json_response(res.text) if json_mode else (res.text or "").strip()
                    if tracker:
                        tracker.update(retry_note="")
                    return parsed
                except Exception as e:
                    errors_log.append(f"auto-{m_name}: {str(e)[:90]}")
    except Exception:
        pass

    raise RuntimeError("تمام مدل‌های Gemini خطا دادند:\n" + "\n".join(errors_log[-4:]))


def is_page_owner_active(page):
    owner_id = page.get("owner_chat_id") or SUPER_ADMIN_CHAT_ID
    if int(owner_id) == SUPER_ADMIN_CHAT_ID:
        return True
    u_res = supabase.table("users").select("*").eq("chat_id", owner_id).execute()
    if not u_res.data:
        return False
    u = u_res.data[0]
    if u.get("role") in ("super_admin", "admin"):
        return True
    exp = u.get("plan_expires_at")
    if not exp:
        return False
    return datetime.fromisoformat(exp.replace("Z", "+00:00")) > datetime.now(timezone.utc)


# ================= سیستم تحلیلگر هوشمند ۲۴ ساعته متصل به پرامپت تولید =================

def _analytics_age_hours(page):
    raw = (page.get("last_analyzed_at") or "").strip()
    if not raw:
        return 9999.0
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 3600.0)
    except Exception:
        return 9999.0


def ensure_fresh_analytics(page, recipients, tracker=None, force=False, max_age_hours=ANALYTICS_REFRESH_HOURS, notify_telegram=True):
    """
    بررسی تازگی تحلیل رشد پیج:
    - اگر بیش از max_age_hours گذشته باشد (یا force=True باشد)، آمار زنده Make.com را می‌گیرد،
      تحلیل عملیاتی جدید می‌سازد، در Supabase ذخیره می‌کند و در تلگرام گزارش می‌دهد.
    - در هر دو حالت، متن آخرین تحلیل را برمی‌گرداند تا مستقیماً به پرامپت اصلی Gemini تزریق شود.
    """
    existing_report = (page.get("last_analytics_report") or "").strip()
    age_h = _analytics_age_hours(page)
    needs_refresh = force or (not existing_report) or (max_age_hours <= 0) or (age_h >= max_age_hours)

    if not needs_refresh:
        print(f"Using fresh analytics for {page['handle']} (age={age_h:.1f}h < {max_age_hours}h)", flush=True)
        if tracker:
            tracker.update(
                percent=11,
                stage="تزریق آخرین تحلیل ۲۴ ساعته پیج به پرامپت سناریونویسی...",
                done_note=f"آخرین تحلیل رشد پیج ({age_h:.0f} ساعت پیش) بارگذاری شد",
            )
        return existing_report

    if tracker:
        tracker.update(percent=8, stage="دریافت آمار زنده پیج از Make.com و تحلیل عملکرد ۲۴ ساعته...")

    anl_url = (page.get("make_analytics_url") or (DEFAULT_MAKE_ANALYTICS_URL if page["handle"] == "@ayenegar.ai" else "")).strip()
    live_stats = "وب‌هوک آمار Make ثبت نشده یا پاسخی برنگرداند."
    if anl_url.startswith("http"):
        try:
            r = requests.get(anl_url, timeout=25)
            if r.ok and r.text.strip():
                live_stats = r.text.strip()[:4000]
        except Exception as e:
            print(f"Make analytics fetch warning: {e}", flush=True)

    posts_res = (
        supabase.table("posts")
        .select("topic, caption, created_at")
        .eq("page_id", page["id"])
        .order("created_at", desc=True)
        .limit(12)
        .execute()
    )
    posts_lines = []
    for row in (posts_res.data or []):
        t = (row.get("topic") or "").strip()
        c = (row.get("caption") or "").strip().replace("\n", " ")[:120]
        if t:
            posts_lines.append(f"- موضوع: {t} | بخشی از کپشن: {c}")
    topics_block = "\n".join(posts_lines) or "پستی ثبت نشده است."

    prev_note = f"\nآخرین تحلیل قبلی (برای مقایسه روند پیشرفت):\n{existing_report[:900]}" if existing_report else ""

    prompt = f"""
    تو استراتژیست ارشد رشد اینستاگرام برای پیج «{page['handle']}» هستی.
    داده‌های زیر را تحلیل کن و یک گزارش تمیز، دقیق و عملیاتی به فارسی (حداکثر ۱۷۰۰ کاراکتر، بدون علامت # یا *) بنویس.

    آمار زنده تعامل از Make.com:
    {live_stats}

    آخرین پست‌های منتشرشده در پیج:
    {topics_block}
    {prev_note}

    گزارش حتماً این ۴ بخش مشخص را داشته باشد:
    ۱. وضعیت عملکرد محتوایی (مقایسه دقیق پست‌های پربازده و کم‌بازده و علت تفاوت آن‌ها)
    ۲. تحلیل تعامل و کامنت‌ها (چرا مخاطب کامنت گذاشته یا نگذاشته است)
    ۳. دستورالعمل‌های اجباری برای ویدیوی بعدی (این بخش مستقیماً به پرامپت هوش مصنوعی تولید محتوا داده می‌شود، پس دقیق و صریح بنویس: چه تم موضوعی بسازد، قلاب ۳ ثانیه اول چطور باشد، از چه الگویی دوری کند، و چه مدل سوال کوتاه و ملموسی در پایان کپشن بپرسد)
    ۴. پیشنهاد استوری پیش‌تولید (چطور قبل از پست، مخاطب را در استوری درگیر کنیم)
    """

    try:
        report = call_gemini_with_fallback(
            prompt,
            tracker=tracker,
            stage_base_percent=9,
            json_mode=False,
            stage_label="تحلیل هوشمند آمار پیج",
        )
        now_iso = datetime.now(timezone.utc).isoformat()
        supabase.table("pages").update({
            "last_analytics_report": report,
            "last_analyzed_at": now_iso,
        }).eq("id", page["id"]).execute()
        page["last_analytics_report"] = report
        page["last_analyzed_at"] = now_iso

        if notify_telegram:
            msg = f"📊 <b>گزارش تحلیل ۲۴ ساعته پیج {html.escape(page['handle'])}</b>\n<i>(به‌طور خودکار روی پرامپت ساخت محتوا اعمال شد)</i>\n\n{html.escape(report[:3200])}"
            for cid in recipients:
                try:
                    requests.post(
                        f"[https://api.telegram.org/bot](https://api.telegram.org/bot){TG_BOT_TOKEN}/sendMessage",
                        json={"chat_id": cid, "text": msg, "parse_mode": "HTML"},
                        timeout=15,
                    )
                except Exception:
                    pass

        if tracker:
            tracker.update(
                percent=12,
                stage="تزریق نتایج تحلیل جدید به پرامپت سناریونویسی...",
                done_note="تحلیل زنده ۲۴ ساعته پیج انجام و ذخیره شد",
            )
        return report
    except Exception as e:
        print(f"Analytics refresh error (using cached report): {e}", flush=True)
        if tracker:
            tracker.update(
                retry_note=f"خطا در به‌روزرسانی تحلیل زنده ({str(e)[:80]})؛ ادامه با آخرین تحلیل ذخیره‌شده..."
            )
        return existing_report


def build_analytics_prompt_block(analytics_report, has_custom_topic=False):
    """تبدیل گزارش تحلیل پیج به دستورالعمل اجباری داخل پرامپت اصلی Gemini"""
    clean_rep = (analytics_report or "").strip()
    if not clean_rep:
        return ""
    topic_note = (
        "کاربر موضوع سفارشی داده، پس موضوع اصلی را حفظ کن ولی زاویه روایت، قلاب ۳ ثانیه اول و کپشن را دقیقاً مطابق این تحلیل بساز."
        if has_custom_topic
        else "موضوع داستان/آیه را حتماً هم‌راستا با تم‌های برنده ذکرشده در تحلیل انتخاب کن و از الگوهای کم‌بازده دوری کن."
    )
    return f"""
    ==================== تحلیل واقعی رشد پیج (اجباری برای اعمال در این ویدیو) ====================
    {clean_rep[:2200]}
    =============================================================================================
    الزامات قطعی بر اساس تحلیل بالا:
    - {topic_note}
    - قلاب ۳ ثانیه اول (سکانس ۱): مقدمه کند و کلیشه‌ای ممنوع! در سکانس ۱ با یک تصویر کنتراست‌دار و یک جمله کوتاه و تکان‌دهنده ذهن مخاطب را قفل کن.
    - کامنت‌گیری واقعی در کپشن (CTA): از سوالات طولانی و فلسفی دوری کن. پایان کپشن دقیقاً یک سوال کوتاه، صمیمی، شخصی و ملموس بپرس که مخاطب ظرف ۲ ثانیه میل به پاسخگویی در کامنت داشته باشد (مثل خاطره شخصی یا انتخاب کوتاه).
    - در فیلد "story_poll" یک ایده نظرسنجی استوری پیش‌تولید (یک سوال کنجکاوکننده + ۲ گزینه کوتاه) برای گرم کردن مخاطب قبل از انتشار همین پست بنویس.
    """


# ================= موتور تایپوگرافی دقیق فارسی و عربی =================

def _parse_int_safe(val, default=1):
    s = str(val or "").strip()
    s = s.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
    m = re.search(r"\d+", s)
    return int(m.group(0)) if m else default


def _normalize_surah_ayah(surah_num, ayah_num):
    s_num = max(1, min(114, _parse_int_safe(surah_num, 13)))
    max_a = SURAH_AYAH_COUNTS[s_num - 1]
    a_num = max(1, min(max_a, _parse_int_safe(ayah_num, 1)))
    global_num = sum(SURAH_AYAH_COUNTS[: s_num - 1]) + a_num
    return s_num, a_num, global_num


def _find_font(patterns, size):
    for pat in patterns:
        matches = sorted(glob.glob(pat, recursive=True))
        if matches:
            return ImageFont.truetype(matches[0], size=size)
    return ImageFont.load_default()


def _get_fa_font(size):
    return _find_font(
        [
            "/usr/share/fonts/truetype/custom/Vazirmatn-Bold.ttf",
            "/usr/share/fonts/**/*Vazirmatn*Bold*.ttf",
            "/usr/share/fonts/**/*vazirmatn*bold*.ttf",
            "/usr/share/fonts/**/*Vazirmatn*.ttf",
            "/usr/share/fonts/**/*vazirmatn*.ttf",
        ],
        size,
    )


def _get_ar_font(size):
    return _find_font(
        [
            "/usr/share/fonts/truetype/custom/Amiri-Bold.ttf",
            "/usr/share/fonts/**/*Amiri*Bold*.ttf",
            "/usr/share/fonts/**/*Amiri*.ttf",
            "/usr/share/fonts/**/*Vazirmatn*Bold*.ttf",
        ],
        size,
    )


def _clean_persian_display(text):
    t = re.sub(r"[\u064B-\u065F\u0670\u06D6-\u06ED]", "", str(text or ""))
    t = t.replace("ي", "ی").replace("ك", "ک").replace("ة", "ه")
    return re.sub(r"\s+", " ", t).strip()


def _prep_rtl(text, is_arabic=False):
    if HAS_RAQM:
        return text
    reshaper = _RESHAPER_AR if is_arabic else _RESHAPER_FA
    return get_display(reshaper.reshape(text))


def _rtl_kwargs(is_arabic=False):
    if HAS_RAQM:
        return {"direction": "rtl", "language": "ar" if is_arabic else "fa"}
    return {}


def _measure_rtl(draw, text, font, is_arabic=False):
    rendered = _prep_rtl(text, is_arabic=is_arabic)
    bb = draw.textbbox((0, 0), rendered, font=font, **_rtl_kwargs(is_arabic))
    return (bb[2] - bb[0]), (bb[3] - bb[1])


def _draw_rtl(draw, xy, text, font, fill, anchor="mm", is_arabic=False, stroke_width=0, stroke_fill=None):
    rendered = _prep_rtl(text, is_arabic=is_arabic)
    kwargs = _rtl_kwargs(is_arabic)
    if stroke_width > 0 and stroke_fill is not None:
        kwargs["stroke_width"] = stroke_width
        kwargs["stroke_fill"] = stroke_fill
    draw.text(xy, rendered, font=font, fill=fill, anchor=anchor, **kwargs)


def _wrap_rtl(text, font, max_w, draw, is_arabic=False):
    words = text.split()
    lines, cur = [], []
    for w in words:
        trial = " ".join(cur + [w])
        tw, _ = _measure_rtl(draw, trial, font, is_arabic=is_arabic)
        if tw <= max_w or not cur:
            cur.append(w)
        else:
            lines.append(" ".join(cur))
            cur = [w]
    if cur:
        lines.append(" ".join(cur))
    return lines


def _split_subtitle_beats(text, max_words=8):
    clean = _clean_persian_display(text)
    if not clean:
        return []
    words = clean.split()
    if len(words) <= max_words:
        return [clean]

    beats, cur = [], []
    for w in words:
        cur.append(w)
        ends_clause = w.endswith((".", "!", "؟", "؛", ":", "،"))
        if (ends_clause and len(cur) >= 4) or len(cur) >= max_words:
            beats.append(" ".join(cur))
            cur = []
    if cur:
        if beats and len(cur) <= 2:
            beats[-1] = beats[-1] + " " + " ".join(cur)
        else:
            beats.append(" ".join(cur))
    return beats


# ================= پردازش صوتی استاندارد WAV برای سینک ۱۰۰٪ بدون دریفت =================

def _prepare_audio_wav(in_path, out_wav, trim_silence=True, polish=True):
    filters = []
    if trim_silence:
        filters.append("silenceremove=start_periods=1:start_duration=0.05:start_threshold=-45dB")
        filters.append("areverse")
        filters.append("silenceremove=start_periods=1:start_duration=0.05:start_threshold=-45dB")
        filters.append("areverse")
    if polish:
        filters.append("highpass=f=75")
        filters.append("acompressor=threshold=-18dB:ratio=2.5:attack=10:release=120")
        filters.append("loudnorm=I=-16:TP=-1.5:LRA=11")

    if filters:
        cmd = [
            "ffmpeg", "-y", "-i", in_path,
            "-af", ",".join(filters),
            "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le",
            out_wav,
        ]
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        if res.returncode == 0 and os.path.exists(out_wav) and os.path.getsize(out_wav) > 44000:
            return True
        print(f"ffmpeg polished pass fallback: {(res.stderr or '')[-160:]}", flush=True)

    cmd_simple = [
        "ffmpeg", "-y", "-i", in_path,
        "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le",
        out_wav,
    ]
    res2 = subprocess.run(cmd_simple, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if res2.returncode == 0 and os.path.exists(out_wav) and os.path.getsize(out_wav) > 16000:
        return True
    print(f"ffmpeg simple decode failed: {(res2.stderr or '')[-160:]}", flush=True)
    return False


# ================= موتور تولید صدای طبیعی (Gemini TTS + پشتیبان Edge-TTS) =================

def _generate_voice_gemini_tts(text, voice_id, out_wav, style="story"):
    gemini_voice = "Aoede" if "Dilara" in str(voice_id) else "Charon"
    if style == "tafsir":
        director_note = (
            "تو یک راوی آرام، معنوی و تاثیرگذار فارسی هستی. "
            "متن زیر را با لحن گرم، شمرده، بدون مکث‌های مصنوعی و با حس عمیق دلی و معنوی بخوان:"
        )
    else:
        director_note = (
            "تو یک راوی حرفه‌ای فیلم‌های کوتاه و سینمایی فارسی هستی. "
            "متن زیر را با لحن گرم، مرموز، طبیعی و ریتم سینمایی (نه رباتی و نه بیش از حد کند) بخوان:"
        )

    res = client.models.generate_content(
        model="gemini-2.5-flash-preview-tts",
        contents=f"{director_note}\n\n{text}",
        config=types.GenerateContentConfig(
            response_modalities=["AUDIO"],
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=gemini_voice)
                )
            ),
        ),
    )

    audio_bytes = None
    mime_type = "audio/L16;codec=pcm;rate=24000"
    for cand in (res.candidates or []):
        for part in (cand.content.parts or []):
            inline = getattr(part, "inline_data", None)
            if inline and getattr(inline, "data", None):
                raw = inline.data
                audio_bytes = base64.b64decode(raw) if isinstance(raw, str) else bytes(raw)
                mime_type = getattr(inline, "mime_type", mime_type) or mime_type
                break
        if audio_bytes:
            break

    if not audio_bytes or len(audio_bytes) < 1000:
        raise RuntimeError("خروجی صوتی Gemini TTS خالی بود.")

    raw_wav = out_wav + ".raw.wav"
    if "wav" in mime_type.lower() or audio_bytes[:4] == b"RIFF":
        with open(raw_wav, "wb") as f:
            f.write(audio_bytes)
    else:
        m = re.search(r"rate=(\d+)", mime_type)
        sample_rate = int(m.group(1)) if m else 24000
        with wave.open(raw_wav, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(audio_bytes)

    ok = _prepare_audio_wav(raw_wav, out_wav, trim_silence=True, polish=True)
    try:
        os.remove(raw_wav)
    except Exception:
        pass
    if not ok:
        raise RuntimeError("تبدیل خروجی صوتی Gemini TTS ناموفق بود.")


async def _generate_voice_edge(text, voice_id, out_path, rate="-3%", pitch="-2Hz"):
    await edge_tts.Communicate(text, voice_id, rate=rate, pitch=pitch).save(out_path)


def generate_voice_smart(text, voice_id, out_wav, style="story", allow_gemini_tts=True, tracker=None):
    if allow_gemini_tts:
        try:
            _generate_voice_gemini_tts(text, voice_id, out_wav, style=style)
            return "gemini_tts"
        except Exception as e:
            err_short = str(e)[:110]
            print(f"Gemini TTS fallback to Edge-TTS: {err_short}", flush=True)
            if tracker:
                tracker.update(retry_note=f"Gemini TTS در دسترس نبود ({err_short})؛ ادامه با Edge-TTS بهینه‌شده...")

    raw_edge = out_wav + ".edge.mp3"
    asyncio.run(_generate_voice_edge(text, voice_id, raw_edge, rate="-3%", pitch="-2Hz"))
    ok = _prepare_audio_wav(raw_edge, out_wav, trim_silence=True, polish=True)
    if ok:
        try:
            os.remove(raw_edge)
        except Exception:
            pass
    else:
        os.replace(raw_edge, out_wav)
    return "edge_tts"


# ================= دانلود قطعی تلاوت قرآن از ۵ منبع مستقیم و مستقل =================

def _download_and_prepare_recitation(url, raw_path, out_wav):
    r = requests.get(url, headers=BROWSER_HEADERS, timeout=35, allow_redirects=True)
    if r.status_code != 200 or len(r.content) < 2500:
        raise RuntimeError(f"HTTP {r.status_code}, size={len(r.content)}")
    ct = (r.headers.get("content-type") or "").lower()
    head = r.content[:256].lower()
    if "text/html" in ct or b"<html" in head or b"<!doctype" in head:
        raise RuntimeError(f"HTML response ({ct})")

    with open(raw_path, "wb") as f:
        f.write(r.content)

    if not _prepare_audio_wav(raw_path, out_wav, trim_silence=True, polish=True):
        raise RuntimeError("ffmpeg decode failed")
    return out_wav


def _fetch_verified_arabic_text(s_num, a_num, fallback_arabic):
    json_headers = {"User-Agent": BROWSER_HEADERS["User-Agent"], "Accept": "application/json"}
    try:
        r = requests.get(
            f"[https://api.quran.com/api/v4/quran/verses/uthmani?verse_key=](https://api.quran.com/api/v4/quran/verses/uthmani?verse_key=){s_num}:{a_num}",
            headers=json_headers,
            timeout=15,
        )
        if r.ok:
            verses = r.json().get("verses") or []
            if verses and verses[0].get("text_uthmani"):
                return verses[0]["text_uthmani"]
    except Exception:
        pass
    try:
        r = requests.get(
            f"[https://api.alquran.cloud/v1/ayah/](https://api.alquran.cloud/v1/ayah/){s_num}:{a_num}",
            headers=json_headers,
            timeout=15,
        )
        if r.ok and r.json().get("code") == 200:
            txt = r.json().get("data", {}).get("text")
            if txt:
                return txt
    except Exception:
        pass
    return fallback_arabic


def fetch_quran_recitation(surah_num, ayah_num, fallback_arabic, prefix="story_ayah", tracker=None):
    s_num, a_num, global_num = _normalize_surah_ayah(surah_num, ayah_num)
    print(f"Fetching Quran recitation for {s_num}:{a_num} (global #{global_num})...", flush=True)

    verified_ar = _fetch_verified_arabic_text(s_num, a_num, fallback_arabic)
    raw_mp3 = f"{prefix}_raw.mp3"
    out_wav = f"{prefix}.wav"

    direct_candidates = [
        ("QuranCDN (Alafasy)", f"[https://audio.qurancdn.com/Alafasy/mp3/](https://audio.qurancdn.com/Alafasy/mp3/){s_num:03d}{a_num:03d}.mp3"),
        ("QuranCDN (Minshawi)", f"[https://audio.qurancdn.com/Minshawi/Murattal/mp3/](https://audio.qurancdn.com/Minshawi/Murattal/mp3/){s_num:03d}{a_num:03d}.mp3"),
        ("QuranCDN (AbdulBaset)", f"[https://audio.qurancdn.com/AbdulBaset/Murattal/mp3/](https://audio.qurancdn.com/AbdulBaset/Murattal/mp3/){s_num:03d}{a_num:03d}.mp3"),
        ("IslamicNetwork (Alafasy 128k)", f"[https://cdn.islamic.network/quran/audio/128/ar.alafasy/](https://cdn.islamic.network/quran/audio/128/ar.alafasy/){global_num}.mp3"),
        ("IslamicNetwork (Alafasy 64k)", f"[https://cdn.islamic.network/quran/audio/64/ar.alafasy/](https://cdn.islamic.network/quran/audio/64/ar.alafasy/){global_num}.mp3"),
        ("IslamicNetwork (Husary)", f"[https://cdn.islamic.network/quran/audio/128/ar.husary/](https://cdn.islamic.network/quran/audio/128/ar.husary/){global_num}.mp3"),
        ("EveryAyah (Alafasy)", f"[https://everyayah.com/data/Alafasy_128kbps/](https://everyayah.com/data/Alafasy_128kbps/){s_num:03d}{a_num:03d}.mp3"),
        ("EveryAyah (Husary)", f"[https://everyayah.com/data/Husary_128kbps/](https://everyayah.com/data/Husary_128kbps/){s_num:03d}{a_num:03d}.mp3"),
        ("QuranFoundation (Alafasy)", f"[https://verses.quran.foundation/Alafasy/mp3/](https://verses.quran.foundation/Alafasy/mp3/){s_num:03d}{a_num:03d}.mp3"),
        ("Verses.Quran.com (Alafasy)", f"[https://verses.quran.com/Alafasy/mp3/](https://verses.quran.com/Alafasy/mp3/){s_num:03d}{a_num:03d}.mp3"),
    ]

    last_err = ""
    for label, url in direct_candidates:
        try:
            _download_and_prepare_recitation(url, raw_mp3, out_wav)
            print(f"Recitation OK from {label}: {url}", flush=True)
            if tracker and tracker.retry_note:
                tracker.update(retry_note="")
            return out_wav, verified_ar, label
        except Exception as e:
            last_err = f"{label}: {e}"
            print(f"Recitation source failed -> {last_err} | URL={url}", flush=True)
            if tracker:
                tracker.update(retry_note=f"خطا در {label}؛ تست منبع بعدی...")

    for edition in ("ar.alafasy", "ar.husary"):
        try:
            r = requests.get(
                f"[https://api.alquran.cloud/v1/ayah/](https://api.alquran.cloud/v1/ayah/){s_num}:{a_num}/{edition}",
                headers={"User-Agent": BROWSER_HEADERS["User-Agent"], "Accept": "application/json"},
                timeout=20,
            )
            q_res = r.json()
            if q_res.get("code") == 200 and q_res.get("data", {}).get("audio"):
                ar_t = q_res["data"].get("text") or verified_ar
                _download_and_prepare_recitation(q_res["data"]["audio"], raw_mp3, out_wav)
                print(f"Recitation OK from AlQuran.cloud API ({edition})", flush=True)
                if tracker:
                    tracker.update(retry_note="")
                return out_wav, ar_t, f"AlQuran.cloud ({edition})"
        except Exception as e:
            last_err = f"AlQuran.cloud ({edition}): {e}"
            print(f"Recitation API failed -> {last_err}", flush=True)

    print(f"WARNING: All Quran recitation sources failed! Last error: {last_err}", flush=True)
    return None, verified_ar, f"ناموفق ({last_err[:50]})"


# ================= موسیقی پس‌زمینه هارمونیک و گرافیک تدوین =================

def make_cinematic_pad(duration, volume=0.014):
    def frame(t):
        arr = np.asarray(t, dtype=np.float64)
        breath = 0.65 + 0.35 * np.sin(2 * np.pi * 0.08 * arr)
        sig = (
            0.38 * np.sin(2 * np.pi * 73.42 * arr)
            + 0.28 * np.sin(2 * np.pi * 110.00 * arr)
            + 0.18 * np.sin(2 * np.pi * 146.83 * arr)
            + 0.10 * np.sin(2 * np.pi * 174.61 * arr)
            + 0.06 * np.sin(2 * np.pi * 220.00 * arr)
        ) * breath * volume
        if np.ndim(t) == 0:
            return [float(sig), float(sig)]
        return np.column_stack([sig, sig])

    return AudioClip(frame, duration=duration, fps=44100).audio_fadein(1.4).audio_fadeout(2.0)


def make_silent_audio(duration):
    return AudioClip(
        lambda t: [0.0, 0.0] if np.ndim(t) == 0 else np.zeros((len(t), 2)),
        duration=duration,
        fps=44100,
    )


def create_vignette_gradient_overlay(width=720, height=1280):
    arr = np.zeros((height, width, 4), dtype=np.uint8)
    top_h = 230
    top_alpha = np.linspace(155, 0, top_h, dtype=np.uint8)[:, None]
    arr[:top_h, :, 0] = 6
    arr[:top_h, :, 1] = 10
    arr[:top_h, :, 2] = 18
    arr[:top_h, :, 3] = top_alpha

    bot_h = 460
    bot_alpha = np.linspace(0, 210, bot_h, dtype=np.uint8)[:, None]
    arr[height - bot_h:, :, 0] = 6
    arr[height - bot_h:, :, 1] = 10
    arr[height - bot_h:, :, 2] = 18
    arr[height - bot_h:, :, 3] = bot_alpha
    return arr


def fit_clip_9_16(clip, target_w=720, target_h=1280):
    scale = max(target_w / clip.w, target_h / clip.h)
    resized = clip.resize(scale)
    return resized.crop(
        x_center=resized.w / 2,
        y_center=resized.h / 2,
        width=target_w,
        height=target_h,
    )


def match_clip_duration(clip, target_dur):
    raw_d = clip.duration or 0.0
    if raw_d <= 0.1:
        return clip.set_duration(target_dur)
    if raw_d >= target_dur:
        if raw_d <= target_dur * 1.18:
            return clip.fx(vfx.speedx, factor=raw_d / target_dur).set_duration(target_dur)
        return clip.subclip(0, target_dur)
    ratio = target_dur / raw_d
    if ratio <= 1.28:
        return clip.fx(vfx.speedx, factor=raw_d / target_dur).set_duration(target_dur)
    slowed = clip.fx(vfx.speedx, factor=0.82)
    return slowed.fx(vfx.loop, duration=target_dur).set_duration(target_dur)


def create_title_card_overlay(topic, handle, width=720, height=1280):
    ov = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(ov)
    title_font = _get_fa_font(34)
    handle_font = _get_fa_font(20)
    clean_topic = _clean_persian_display(topic)
    lines = _wrap_rtl(clean_topic, title_font, width - 140, draw, is_arabic=False)[:2]

    line_h = 52
    box_h = len(lines) * line_h + 34
    box_y = 120
    draw.rounded_rectangle(
        [68, box_y, width - 68, box_y + box_h],
        radius=22,
        fill=(10, 16, 28, 175),
        outline=(212, 175, 55, 210),
        width=2,
    )
    y = box_y + 18
    for ln in lines:
        _draw_rtl(draw, (width // 2, y + line_h // 2), ln, title_font, (248, 232, 176, 255), anchor="mm")
        y += line_h
    draw.text((width // 2, box_y + box_h + 24), handle, font=handle_font, fill=(212, 175, 55, 210), anchor="mm")
    return np.array(ov)


def create_story_subtitle_overlay(text, width=720, height=1280, top_badge=None):
    ov = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(ov)
    fa_sm = _get_fa_font(22)
    fa_sub = _get_fa_font(31)

    if top_badge:
        clean_badge = _clean_persian_display(top_badge)
        bw_txt, _ = _measure_rtl(draw, clean_badge, fa_sm, is_arabic=False)
        bw, bh = min(width - 90, bw_txt + 56), 50
        draw.rounded_rectangle(
            [(width - bw) // 2, 105, (width + bw) // 2, 105 + bh],
            radius=25,
            fill=(10, 18, 30, 195),
            outline=(212, 175, 55, 220),
            width=2,
        )
        _draw_rtl(draw, (width // 2, 105 + bh // 2), clean_badge, fa_sm, (245, 229, 172, 255), anchor="mm")

    clean = _clean_persian_display(text)
    if not clean:
        return np.array(ov)

    lines = _wrap_rtl(clean, fa_sub, width - 160, draw, is_arabic=False)
    line_h = 50
    pad_y = 18
    box_h = len(lines) * line_h + pad_y * 2

    max_line_w = max(_measure_rtl(draw, ln, fa_sub, is_arabic=False)[0] for ln in lines)
    box_w = min(width - 96, max(280, max_line_w + 64))
    box_x1 = (width - box_w) // 2
    box_x2 = box_x1 + box_w
    box_y2 = height - 275
    box_y1 = box_y2 - box_h

    draw.rounded_rectangle(
        [box_x1, box_y1, box_x2, box_y2],
        radius=22,
        fill=(8, 12, 22, 185),
        outline=(212, 175, 55, 130),
        width=2,
    )
    y = box_y1 + pad_y
    for ln in lines:
        _draw_rtl(
            draw,
            (width // 2, y + line_h // 2),
            ln,
            fa_sub,
            (255, 255, 255, 255),
            anchor="mm",
            stroke_width=2,
            stroke_fill=(0, 0, 0, 220),
        )
        y += line_h
    return np.array(ov)


def create_quran_overlay(surah_label, arabic_text, persian_trans, handle, show_arabic=True):
    W, H = 720, 1280
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    fa_sm = _get_fa_font(23)
    fa_md = _get_fa_font(28)
    ar_lg = _get_ar_font(38)

    badge_text = _clean_persian_display(f"📖 {surah_label}")
    bw_txt, _ = _measure_rtl(draw, badge_text, fa_sm, is_arabic=False)
    bw, bh = min(W - 80, bw_txt + 56), 52
    draw.rounded_rectangle(
        [(W - bw) // 2, 110, (W + bw) // 2, 110 + bh],
        radius=26,
        fill=(9, 19, 31, 205),
        outline=(212, 175, 55, 225),
        width=2,
    )
    _draw_rtl(draw, (W // 2, 110 + bh // 2), badge_text, fa_sm, (245, 229, 172, 255), anchor="mm")

    card_w = W - 92
    ar_lines = _wrap_rtl(arabic_text, ar_lg, card_w - 60, draw, is_arabic=True) if show_arabic and arabic_text else []
    fa_lines = _wrap_rtl(_clean_persian_display(persian_trans), fa_md, card_w - 60, draw, is_arabic=False)
    total_h = 72 + len(ar_lines) * 62 + (30 if ar_lines else 0) + len(fa_lines) * 48
    card_y = max(190, (H - total_h) // 2 - 20) if show_arabic else min(790, H - 250 - total_h)

    draw.rounded_rectangle(
        [46, card_y, 46 + card_w, card_y + total_h],
        radius=28,
        fill=(9, 17, 30, 215),
        outline=(212, 175, 55, 225),
        width=2,
    )
    cy = card_y + 36
    for line in ar_lines:
        _draw_rtl(draw, (W // 2, cy + 31), line, ar_lg, (247, 232, 175, 255), anchor="mm", is_arabic=True)
        cy += 62
    if ar_lines:
        draw.line([(W // 2 - 120, cy + 15), (W // 2 + 120, cy + 15)], fill=(212, 175, 55, 175), width=2)
        cy += 30
    for line in fa_lines:
        _draw_rtl(draw, (W // 2, cy + 24), line, fa_md, (255, 255, 255, 255), anchor="mm", is_arabic=False)
        cy += 48
    draw.text((W // 2, H - 150), handle, font=fa_sm, fill=(212, 175, 55, 220), anchor="mm")
    return np.array(overlay)


def get_or_generate_quran_connection(topic, scenes, tracker):
    if scenes and isinstance(scenes[0], dict) and isinstance(scenes[0].get("quran_connection"), dict):
        qc = scenes[0]["quran_connection"]
        if qc.get("surah_number") and qc.get("ayah_number") and qc.get("persian_translation"):
            return qc

    story_summary = " ".join([s.get("subtitle", "") for s in scenes])
    prompt = f"""
    برای این داستان کوتاه سینمایی، یک آیه دقیق، کوتاه و کاملاً مرتبط از قرآن کریم (حداکثر ۱۸ کلمه عربی) انتخاب کن که پیام اصلی داستان را عمیق‌تر کند:
    عنوان داستان: «{topic}»
    متن داستان: «{story_summary}»

    قانون مهم: surah_number و ayah_number حتماً عدد صحیح انگلیسی و دقیق مطابق مصحف عثمانی (مثل 13 و 28) باشند.
    خروجی دقیق JSON:
    {{
      "surah_number": 13,
      "ayah_number": 28,
      "surah_ayah_label": "سوره مبارکه رعد • آیه ۲۸",
      "arabic_text": "متن عربی دقیق آیه",
      "persian_translation": "ترجمه روان و کوتاه فارسی آیه",
      "tafsir_vocalized": "تفسیر کوتاه و بسیار تاثیرگذار (۱۶ تا ۲۴ کلمه) که پیام این داستان را به آیه گره می‌زند با اعراب‌گذاری فارسی",
      "tafsir_subtitle": "همان متن تفسیر به فارسی تمیز و بدون اعراب برای زیرنویس"
    }}
    """
    return call_gemini_with_fallback(
        prompt,
        tracker=tracker,
        stage_base_percent=84,
        json_mode=True,
        stage_label="انتخاب آیه مرتبط و تفسیر",
    )


def _render_scene_cloudflare_fallback(prompt, out_mp4, duration):
    headers = {"x-auth": TG_BOT_TOKEN, "Content-Type": "application/json"}
    r = requests.post(WORKER_IMAGE_URL, headers=headers, json={"prompt": prompt}, timeout=90)
    r.raise_for_status()
    im = ImageOps.fit(Image.open(io.BytesIO(r.content)).convert("RGB"), (720, 1280), Image.Resampling.LANCZOS)
    img_path = out_mp4.replace(".mp4", ".jpg")
    im.save(img_path, "JPEG", quality=95)
    clip = ImageClip(img_path).set_duration(duration).resize(lambda t: 1.0 + 0.06 * (t / max(1.0, duration))).set_position("center")
    CompositeVideoClip([clip], size=(720, 1280)).write_videofile(out_mp4, fps=24, codec="libx264", audio=False, logger=None)


# ================= بخش A: پیج داستانی ۶ سکانسی + تحلیل هوشمند + تلاوت سینک‌شده =================

def run_story_page(page, tracker, existing_job=None, engine="flow", analytics_report=""):
    voice_id = page.get("voice_id", "fa-IR-FaridNeural")

    if existing_job:
        job_id = existing_job["id"]
        topic = existing_job["topic"]
        anchor = existing_job.get("visual_anchor", "")
        scenes = existing_job["scenes"][:6]
        full_caption = existing_job.get("caption", "")
        completed_urls = list(existing_job.get("completed_scene_urls") or [])
        story_poll = scenes[0].get("story_poll") if (scenes and isinstance(scenes[0], dict)) else None
        tracker.job_id = job_id
        tracker.topic = topic
    else:
        analytics_text = analytics_report or ensure_fresh_analytics(
            page, tracker.chat_ids, tracker=tracker, force=False, max_age_hours=ANALYTICS_REFRESH_HOURS
        )
        tracker.update(percent=13, stage="بررسی موضوع و تاریخچه داستان‌های قبلی پیج...")
        custom_topic = (page.get("custom_topic") or "").strip()
        if custom_topic == "__CANCEL__":
            supabase.table("pages").update({"custom_topic": ""}).eq("id", page["id"]).execute()
            raise InterruptedError("عملیات توسط مدیر لغو شد.")
        if custom_topic:
            supabase.table("pages").update({"custom_topic": ""}).eq("id", page["id"]).execute()

        past_res = supabase.table("story_jobs").select("topic").eq("page_id", page["id"]).order("created_at", desc=True).limit(12).execute()
        past_topics = "، ".join([r["topic"] for r in (past_res.data or []) if r.get("topic")]) or "ندارد"
        topic_rule = (
            f"موضوع دقیق داستان: «{custom_topic}»"
            if custom_topic
            else f"یک ایده داستان کوتاه، عمیق، انسانی و بسیار تاثیرگذار بنویس که در این لیست نباشد: {past_topics}"
        )
        analytics_block = build_analytics_prompt_block(analytics_text, has_custom_topic=bool(custom_topic))

        prompt = f"""
        تو کارگردان فیلم‌های کوتاه سینمایی و معنوی اینستاگرام برای پیج «{page['handle']}» هستی.
        {topic_rule}
        {analytics_block}

        قوانین خروجی:
        1. یک "visual_anchor" به انگلیسی بنویس که ظاهر دقیق شخصیت اصلی و سبک فیلم‌برداری ({STYLE_PROMPTS.get(page.get('visual_style'), STYLE_PROMPTS['noir_thriller'])}) را قفل کند.
        2. دقیقاً ۶ سکانس بساز. سکانس ۱ باید قلاب ۳ ثانیه اول (بصری و کلامی شوکه‌کننده/درگیرکننده) باشد. در "video_prompt" حرکت دوربین و صحنه را به انگلیسی بنویس (بدون متن).
        3. در "narration_vocalized" متن گویندگی هر سکانس را به فارسی روان و تاثیرگذار (۱۰ تا ۱۴ کلمه) با اعراب‌گذاری دقیق بنویس و در "subtitle" همان جمله را بدون اعراب و با نیم‌فاصله استاندارد بنویس.
        4. در "quran_connection" یک آیه دقیق، کوتاه (حداکثر ۱۸ کلمه عربی) و کاملاً مرتبط با پیام این داستان از قرآن کریم، همراه با شماره صحیح انگلیسی سوره و آیه مطابق مصحف عثمانی، ترجمه روان و تفسیر کوتاه پیونددهنده داستان به آیه (۱۶ تا ۲۴ کلمه) قرار بده.
        5. در "caption" یک کپشن صمیمی و کوتاه بنویس که با یک سوال ساده، شخصی و ملموس برای گرفتن کامنت (مطابق تحلیل پیج) تمام شود.
        6. در "story_poll" یک نظرسنجی استوری ۲گزینه‌ای برای پیش‌تولید قبل از انتشار این پست پیشنهاد بده.

        فرمت دقیق JSON:
        {{
          "topic": "عنوان جذاب داستان (بدون اعراب)",
          "visual_anchor": "English character and camera lock description",
          "caption": "کپشن آماده اینستاگرام با سوال کوتاه، صمیمی و کامنت‌گیر",
          "story_poll": {{
            "question": "سوال کوتاه و جذاب برای استوری پیش‌تولید",
            "options": ["گزینه ۱", "گزینه ۲"]
          }},
          "quran_connection": {{
            "surah_number": 13,
            "ayah_number": 28,
            "surah_ayah_label": "سوره مبارکه رعد • آیه ۲۸",
            "arabic_text": "متن عربی دقیق آیه",
            "persian_translation": "ترجمه روان فارسی آیه",
            "tafsir_vocalized": "تفسیر کوتاه و عمیق با اعراب‌گذاری فارسی",
            "tafsir_subtitle": "تفسیر کوتاه بدون اعراب برای زیرنویس"
          }},
          "scenes": [
            {{
              "scene_number": 1,
              "video_prompt": "Cinematic camera movement and action in English",
              "narration_vocalized": "متنِ با اعراب‌گذاریِ کامل",
              "subtitle": "متن خوانا و بدون اعراب برای زیرنویس"
            }}
          ]
        }}
        """
        data = call_gemini_with_fallback(
            prompt,
            tracker,
            stage_base_percent=15,
            json_mode=True,
            stage_label="نگارش سناریوی ۶ سکانسی با اعمال تحلیل پیج",
        )
        topic = _clean_persian_display(data["topic"])
        anchor = data.get("visual_anchor", "")
        scenes = data["scenes"][:6]
        story_poll = data.get("story_poll")
        if scenes and isinstance(scenes[0], dict):
            if data.get("quran_connection"):
                scenes[0]["quran_connection"] = data["quran_connection"]
            if story_poll:
                scenes[0]["story_poll"] = story_poll
        full_caption = f"{data.get('caption', '')}\n\n{page.get('extra_hashtags', '')}".strip()
        completed_urls = []

        tracker.update(
            percent=27,
            topic=topic,
            stage="ثبت سناریو و پرامپت‌ها در دیتابیس Supabase...",
            done_note="سناریو، قلاب سکانس ۱ و آیه مرتبط بر اساس تحلیل پیج آماده شد",
        )
        initial_status = "waiting_local_flow" if engine == "flow" else "processing_cf"
        inserted = supabase.table("story_jobs").insert({
            "page_id": page["id"],
            "topic": topic,
            "visual_anchor": anchor,
            "scenes": scenes,
            "caption": full_caption,
            "status": initial_status,
            "engine_mode": engine,
            "completed_scene_urls": [],
        }).execute()
        job_id = inserted.data[0]["id"]
        tracker.job_id = job_id

    if engine == "flow" and len(completed_urls) < len(scenes):
        supabase.table("story_jobs").update({"status": "waiting_local_flow", "engine_mode": "flow"}).eq("id", job_id).execute()
        tracker.handoff_to_local_flow(job_id, story_poll=story_poll)
        return

    try:
        total_scenes = len(scenes)
        local_raw_files = {}

        if completed_urls:
            dl_list = completed_urls[:total_scenes]
            tracker.update(
                percent=81,
                stage=f"دانلود سکانس ۱ از {len(dl_list)} از Supabase...",
                done_note="پروژه از دیتابیس بازیابی شد",
            )
            for idx, url in enumerate(dl_list):
                tracker.check_cancelled()
                dl_pct = 81 + int(((idx + 1) / max(1, len(dl_list))) * 2)
                tracker.update(percent=dl_pct, stage=f"دانلود سکانس {idx + 1} از {len(dl_list)} از فضای ابری...")
                raw_path = f"story_raw_{idx}.mp4"
                with open(raw_path, "wb") as f:
                    f.write(requests.get(url, timeout=120).content)
                local_raw_files[idx] = raw_path
            tracker.update(percent=83, stage="بررسی آیه مرتبط قرآن...", done_note=f"دانلود کامل {len(dl_list)} سکانس انجام شد")

        start_idx = len(local_raw_files)
        if engine == "cloudflare" and start_idx < total_scenes:
            for idx in range(start_idx, total_scenes):
                tracker.check_cancelled()
                pct = 32 + int((idx / total_scenes) * 48)
                tracker.update(percent=pct, stage=f"تصویرسازی و ساخت کلیپ سکانس {idx + 1} از {total_scenes} (Cloudflare AI)...")
                raw_mp4 = f"story_raw_{idx}.mp4"
                full_p = f"{anchor}. {scenes[idx]['video_prompt']}" if anchor else scenes[idx]["video_prompt"]
                _render_scene_cloudflare_fallback(full_p, raw_mp4, duration=5.0)
                local_raw_files[idx] = raw_mp4
                tracker.update(
                    percent=min(80, pct + 7),
                    stage="آماده‌سازی سکانس بعدی...",
                    done_note=f"سکانس {idx + 1} از {total_scenes} با Cloudflare AI ساخته شد",
                )

        if len(local_raw_files) < total_scenes:
            raise RuntimeError(f"تعداد سکانس‌های دریافت‌شده ({len(local_raw_files)}) کمتر از {total_scenes} است.")

        tracker.update(percent=84, stage="استخراج آیه مرتبط و ترجمه فارسی...")
        q_conn = get_or_generate_quran_connection(topic, scenes, tracker)
        surah_label = _clean_persian_display(q_conn.get("surah_ayah_label") or "آیه مرتبط قرآن کریم")
        persian_trans = _clean_persian_display(q_conn.get("persian_translation") or "")
        tafsir_tts_text = (q_conn.get("tafsir_vocalized") or q_conn.get("tafsir_subtitle") or "").strip()
        tafsir_sub_text = _clean_persian_display(q_conn.get("tafsir_subtitle") or tafsir_tts_text)

        tracker.update(
            percent=85,
            stage=f"دریافت متن عثمانی و دانلود تلاوت ({surah_label})...",
            done_note=f"آیه مرتبط انتخاب شد: {surah_label}",
        )
        ayah_audio_path, verified_arabic, rec_source = fetch_quran_recitation(
            q_conn.get("surah_number", 13),
            q_conn.get("ayah_number", 28),
            q_conn.get("arabic_text", ""),
            prefix="story_ayah",
            tracker=tracker,
        )
        print(f"Quran finale ready: {surah_label} | rec_source={rec_source}", flush=True)
        tracker.update(
            percent=86,
            stage="شروع تولید صدای WAV و تدوین سینک‌شده سکانس‌ها...",
            done_note=f"تلاوت قرآن: {rec_source}",
        )

        vignette_arr = create_vignette_gradient_overlay(720, 1280)
        visual_segments = []
        audio_tracks = []
        timeline_cursor = 0.0
        crossfade_sec = 0.35
        tts_engine_used = "gemini_tts"
        allow_gemini_tts = True

        for idx, sc in enumerate(scenes):
            tracker.check_cancelled()
            sc_pct = 86 + int((idx / max(1, total_scenes)) * 5)
            tracker.update(
                percent=sc_pct,
                stage=f"سکانس {idx + 1} از {total_scenes}: تولید صدای نریشن فارسی...",
            )
            v_file = f"story_v_{idx}.wav"
            used = generate_voice_smart(
                sc["narration_vocalized"],
                voice_id,
                v_file,
                style="story",
                allow_gemini_tts=allow_gemini_tts,
                tracker=tracker,
            )
            tts_engine_used = used
            if used == "edge_tts":
                allow_gemini_tts = False

            v_aud = AudioFileClip(v_file)
            lead_in = 0.15 if idx == 0 else 0.35
            tail_pad = 0.50
            target_dur = max(3.4, lead_in + v_aud.duration + tail_pad)
            seg_start = timeline_cursor
            audio_tracks.append(v_aud.set_start(seg_start + lead_in))

            tracker.update(
                percent=sc_pct,
                stage=f"سکانس {idx + 1} از {total_scenes}: تنظیم کادر 9:16 و سینک زیرنویس...",
            )
            raw_vc = VideoFileClip(local_raw_files[idx]).without_audio()
            vc = match_clip_duration(fit_clip_9_16(raw_vc, 720, 1280), target_dur)
            layers = [vc, ImageClip(vignette_arr).set_duration(target_dur)]

            if idx == 0:
                t_dur = min(2.6, target_dur - 0.3)
                title_clip = ImageClip(create_title_card_overlay(topic, page["handle"])).set_duration(t_dur).crossfadein(0.3).crossfadeout(0.4)
                layers.append(title_clip)

            beats = _split_subtitle_beats(sc.get("subtitle", ""), max_words=8)
            if beats:
                speak_span = max(1.2, v_aud.duration)
                total_chars = sum(len(b) for b in beats) or 1
                cur_t = lead_in
                for b_idx, beat in enumerate(beats):
                    if b_idx < len(beats) - 1:
                        b_dur = max(0.75, speak_span * (len(beat) / total_chars))
                    else:
                        b_dur = max(0.85, (lead_in + speak_span + 0.22) - cur_t)
                    sub_img = create_story_subtitle_overlay(beat, 720, 1280)
                    layers.append(ImageClip(sub_img).set_start(cur_t).set_duration(b_dur).crossfadein(0.10))
                    cur_t += b_dur

            scene_comp = CompositeVideoClip(layers, size=(720, 1280)).set_duration(target_dur)
            if idx > 0:
                scene_comp = scene_comp.crossfadein(crossfade_sec)
            visual_segments.append(scene_comp)
            timeline_cursor += (target_dur - crossfade_sec)

            tracker.update(
                percent=min(91, sc_pct + 1),
                stage="آماده‌سازی مرحله بعدی...",
                done_note=f"سکانس {idx + 1} از {total_scenes} تدوین شد ({target_dur:.1f} ثانیه)",
            )

        tracker.update(percent=91, stage=f"طراحی کارت آیه و سینک تلاوت ({surah_label})...")
        bg_indices = [total_scenes - 1, max(0, total_scenes - 2)]
        rec_start = timeline_cursor
        rec_lead_in = 0.40

        if ayah_audio_path and os.path.exists(ayah_audio_path):
            ay_aud = AudioFileClip(ayah_audio_path)
            if ay_aud.duration > 24:
                ay_aud = ay_aud.subclip(0, 24).audio_fadeout(1.2)
            rec_dur = max(4.5, rec_lead_in + ay_aud.duration + 0.70)
            audio_tracks.append(ay_aud.set_start(rec_start + rec_lead_in))
        else:
            rec_dur = 5.5

        bg_rec = match_clip_duration(
            fit_clip_9_16(VideoFileClip(local_raw_files[bg_indices[0]]).without_audio(), 720, 1280).fx(vfx.colorx, 0.38),
            rec_dur,
        )
        q_card = create_quran_overlay(surah_label, verified_arabic, persian_trans, page["handle"], show_arabic=True)
        rec_comp = CompositeVideoClip(
            [bg_rec, ImageClip(q_card).set_duration(rec_dur).crossfadein(0.35)],
            size=(720, 1280),
        ).set_duration(rec_dur).crossfadein(crossfade_sec)
        visual_segments.append(rec_comp)
        timeline_cursor += (rec_dur - crossfade_sec)

        spoken_parts, sub_parts = [], []
        if persian_trans:
            spoken_parts.append(f"خداوند در {surah_label} می‌فرماید: {persian_trans}.")
            sub_parts.append(persian_trans)
        if tafsir_tts_text:
            spoken_parts.append(tafsir_tts_text)
        if tafsir_sub_text:
            sub_parts.append(tafsir_sub_text)

        finale_narration_tts = " ".join(spoken_parts).strip()
        finale_narration_sub = " ".join(sub_parts).strip()

        if finale_narration_tts:
            tracker.update(
                percent=92,
                stage="تولید صدای ترجمه فارسی آیه و تفسیر پایانی...",
                done_note=f"بخش تلاوت و کارت آیه سینک شد ({rec_dur:.1f} ثانیه)",
            )
            taf_file = "story_tafsir.wav"
            generate_voice_smart(
                finale_narration_tts,
                voice_id,
                taf_file,
                style="tafsir",
                allow_gemini_tts=allow_gemini_tts,
                tracker=tracker,
            )
            taf_aud = AudioFileClip(taf_file)
            taf_start = timeline_cursor
            taf_lead_in = 0.40
            taf_dur = max(4.2, taf_lead_in + taf_aud.duration + 0.90)
            audio_tracks.append(taf_aud.set_start(taf_start + taf_lead_in))

            tracker.update(percent=93, stage="تدوین و سینک زیرنویس ترجمه فارسی و تفسیر...")
            bg_taf = match_clip_duration(
                fit_clip_9_16(VideoFileClip(local_raw_files[bg_indices[1]]).without_audio(), 720, 1280).fx(vfx.colorx, 0.45),
                taf_dur,
            )
            taf_layers = [bg_taf, ImageClip(vignette_arr).set_duration(taf_dur)]
            taf_beats = _split_subtitle_beats(finale_narration_sub, max_words=8)
            if taf_beats:
                speak_span = max(1.8, taf_aud.duration)
                total_chars = sum(len(b) for b in taf_beats) or 1
                cur_t = taf_lead_in
                for b_idx, beat in enumerate(taf_beats):
                    if b_idx < len(taf_beats) - 1:
                        b_dur = max(0.80, speak_span * (len(beat) / total_chars))
                    else:
                        b_dur = max(0.90, (taf_lead_in + speak_span + 0.35) - cur_t)
                    sub_img = create_story_subtitle_overlay(beat, 720, 1280, top_badge=f"📖 {surah_label}")
                    taf_layers.append(ImageClip(sub_img).set_start(cur_t).set_duration(b_dur).crossfadein(0.12))
                    cur_t += b_dur
            taf_comp = CompositeVideoClip(taf_layers, size=(720, 1280)).set_duration(taf_dur).crossfadein(crossfade_sec)
            visual_segments.append(taf_comp)
            tracker.update(
                percent=94,
                stage="مونتاژ نهایی، اعمال ترنزیشن‌ها و میکس مستر صوتی...",
                done_note=f"بخش ترجمه فارسی و تفسیر سینک شد ({taf_dur:.1f} ثانیه)",
            )
        else:
            tracker.update(
                percent=94,
                stage="مونتاژ نهایی، اعمال ترنزیشن‌ها و میکس مستر صوتی...",
                done_note=f"بخش تلاوت و کارت آیه سینک شد ({rec_dur:.1f} ثانیه)",
            )

        final_timeline = concatenate_videoclips(visual_segments, padding=-crossfade_sec, method="compose")
        amb = make_cinematic_pad(final_timeline.duration, volume=0.013)
        master_audio = CompositeAudioClip(audio_tracks + [amb]).set_duration(final_timeline.duration)
        final_reel = final_timeline.set_audio(master_audio)

        out_file = f"story_{int(time.time())}.mp4"
        tracker.update(percent=94, stage="شروع رندر و کدگذاری نهایی فایل MP4 (0%)...")
        final_reel.write_videofile(
            out_file,
            fps=24,
            codec="libx264",
            audio_codec="aac",
            audio_fps=44100,
            audio_bitrate="192k",
            preset="medium",
            logger=make_render_logger(tracker, start_pct=94, end_pct=96),
        )

        ayah_caption_block = f"\n\n📖 {surah_label}\n«{persian_trans}»"
        if surah_label not in full_caption:
            full_caption = f"{full_caption}{ayah_caption_block}".strip()

        tracker.update(
            percent=97,
            stage="آپلود ویدیوی نهایی در فضای ابری Supabase...",
            done_note=f"رندر نهایی MP4 کامل شد ({final_timeline.duration:.0f} ثانیه)",
        )
        with open(out_file, "rb") as f:
            supabase.storage.from_("videos").upload(f"stories/{out_file}", f, {"content-type": "video/mp4"})
        video_url = supabase.storage.from_("videos").get_public_url(f"stories/{out_file}")

        tracker.update(
            percent=98,
            stage="ارسال ویدیو و کپشن به Make.com برای انتشار در اینستاگرام...",
            done_note="ویدیوی نهایی در Supabase آپلود شد",
        )
        pub_url = (page.get("make_publish_url") or (DEFAULT_MAKE_PUBLISH_URL if page["handle"] == "@ayenegar.ai" else "")).strip()
        pub_status = "⚠️ وب‌هوک Make ثبت نشده بود"
        if pub_url.startswith("http"):
            r = requests.post(pub_url, json={"video_url": video_url, "caption": full_caption}, timeout=60)
            r.raise_for_status()
            pub_status = "✅ در اینستاگرام منتشر شد"

        tracker.update(
            percent=99,
            stage="ثبت گزارش در دیتابیس و ارسال نسخه ویدیو در تلگرام...",
            done_note=f"وضعیت انتشار: {pub_status}",
        )
        clean_script = " ".join([s.get("subtitle", "") for s in scenes]) + f" | {surah_label}: {finale_narration_sub}"
        supabase.table("story_jobs").update({"video_url": video_url, "caption": full_caption, "status": "completed"}).eq("id", job_id).execute()
        supabase.table("posts").insert({
            "page_id": page["id"],
            "topic": topic,
            "script": clean_script,
            "caption": full_caption,
            "video_url": video_url,
            "status": "published",
        }).execute()

        poll_summary = ""
        if isinstance(story_poll, dict) and story_poll.get("question"):
            opts = story_poll.get("options") or []
            opt_line = f" ({' / '.join(opts[:2])})" if opts else ""
            poll_summary = f"\n💡 <b>استوری نظرسنجی پیشنهادی:</b> {html.escape(str(story_poll['question']))}{html.escape(opt_line)}"

        voice_label = "Gemini 2.5 TTS" if tts_engine_used == "gemini_tts" else "Edge-TTS (بهینه‌شده)"
        summary = (
            f"✅ <b>ویدیوی داستانی ۶ سکانسی + آیه مرتبط در {html.escape(page['handle'])} آماده شد!</b>\n"
            "🟩🟩🟩🟩🟩🟩🟩🟩🟩🟩 <b>100%</b>\n\n"
            f"📌 <b>عنوان:</b> {html.escape(topic)}\n"
            f"📖 <b>آیه مرتبط:</b> {html.escape(surah_label)}\n"
            f"🔊 <b>تلاوت قرآن:</b> {html.escape(rec_source)}\n"
            f"🎙 <b>موتور صدا:</b> {voice_label}\n"
            f"📡 <b>وضعیت انتشار:</b> {pub_status}{poll_summary}"
        )
        tracker.complete(summary, video_url=video_url, video_file_path=out_file)

    except InterruptedError:
        supabase.table("story_jobs").update({"status": "cancelled"}).eq("id", job_id).execute()
        raise
    except Exception:
        supabase.table("story_jobs").update({"status": "failed"}).eq("id", job_id).execute()
        raise


# ================= بخش B: پیج‌های قرآنی + اعمال تحلیل رشد =================

def run_quran_page(page, tracker, analytics_report=""):
    scene_count = int(page.get("scene_count", 4))
    style_desc = STYLE_PROMPTS.get(page.get("visual_style", "cinematic_gold"), STYLE_PROMPTS["cinematic_gold"])
    analytics_text = analytics_report or ensure_fresh_analytics(
        page, tracker.chat_ids, tracker=tracker, force=False, max_age_hours=ANALYTICS_REFRESH_HOURS
    )
    tracker.update(percent=13, stage="بررسی موضوع و تاریخچه پست‌های قبلی...")

    custom_topic = (page.get("custom_topic") or "").strip()
    if custom_topic == "__CANCEL__":
        supabase.table("pages").update({"custom_topic": ""}).eq("id", page["id"]).execute()
        raise InterruptedError("عملیات توسط مدیر لغو شد.")
    if custom_topic:
        supabase.table("pages").update({"custom_topic": ""}).eq("id", page["id"]).execute()

    past_res = supabase.table("posts").select("topic").eq("page_id", page["id"]).order("created_at", desc=True).limit(15).execute()
    past_topics = "، ".join([r["topic"] for r in (past_res.data or []) if r.get("topic")]) or "ندارد"
    topic_rule = f"موضوع درخواستی مدیر پیج: «{custom_topic}»" if custom_topic else f"یک موضوع جدید از قرآن انتخاب کن که در این لیست نباشد: {past_topics}"
    analytics_block = build_analytics_prompt_block(analytics_text, has_custom_topic=bool(custom_topic))

    prompt = f"""
    تو مدیر محتوای پیج «{page['handle']}» هستی. {topic_rule}
    {analytics_block}
    قوانین: یک آیه واحد (حداکثر ۲۰ کلمه عربی)، نریشن فارسی با اعراب‌گذاری کامل در narration_vocalized و ساده در narration_clean، و {scene_count} پرامپت انگلیسی با سبک {style_desc}.
    در "caption" یک کپشن صمیمی با سوال کوتاه و ملموس برای کامنت‌گیری بنویس و در "story_poll" یک نظرسنجی استوری ۲گزینه‌ای پیشنهاد بده.
    خروجی دقیق JSON:
    {{
      "surah_number": 13, "ayah_number": 28, "surah_ayah_label": "سوره مبارکه رعد • آیه ۲۸",
      "topic": "عنوان + نام سوره و آیه", "arabic_text": "متن عربی آیه", "persian_translation": "ترجمه روان فارسی آیه",
      "narration_vocalized": "متنِ با اعراب‌گذاریِ کامل...", "narration_clean": "متن ساده",
      "caption": "کپشن کامل اینستاگرام با سوال کوتاه کامنت‌گیر",
      "story_poll": {{"question": "سوال استوری", "options": ["گزینه ۱", "گزینه ۲"]}},
      "image_prompts": ["Cinematic vertical 9:16 scene 1, {style_desc}"]
    }}
    """
    data = call_gemini_with_fallback(
        prompt,
        tracker,
        stage_base_percent=16,
        json_mode=True,
        stage_label="انتخاب آیه و نگارش سناریو با اعمال تحلیل پیج",
    )
    data["image_prompts"] = data["image_prompts"][:scene_count]
    story_poll = data.get("story_poll")
    tracker.update(
        percent=30,
        topic=data["topic"],
        stage=f"دریافت صوت تلاوت قرآن ({data['surah_ayah_label']})...",
        done_note="آیه و سناریو بر اساس تحلیل پیج آماده شد",
    )

    ayah_path, verified_ar, rec_source = fetch_quran_recitation(
        data["surah_number"], data["ayah_number"], data["arabic_text"], prefix="quran_ayah", tracker=tracker
    )
    data["arabic_text"] = verified_ar

    tracker.update(
        percent=40,
        stage="تولید صدای نریشن فارسی...",
        done_note=f"تلاوت قرآن: {rec_source}",
    )
    nar_tts = data.get("narration_vocalized") or data.get("narration_clean", "")
    nar_clean = _clean_persian_display(data.get("narration_clean") or nar_tts)
    generate_voice_smart(nar_tts, page.get("voice_id", "fa-IR-FaridNeural"), "voice.wav", style="tafsir", tracker=tracker)

    img_paths = []
    headers = {"x-auth": TG_BOT_TOKEN, "Content-Type": "application/json"}
    tracker.update(percent=46, stage="شروع تصویرسازی صحنه‌ها...", done_note="صدای نریشن فارسی تولید شد")
    for i, p in enumerate(data["image_prompts"]):
        tracker.update(percent=48 + int((i / scene_count) * 28), stage=f"تصویرسازی صحنه {i + 1} از {scene_count} با Cloudflare AI...")
        r = requests.post(WORKER_IMAGE_URL, headers=headers, json={"prompt": p}, timeout=90)
        r.raise_for_status()
        im = ImageOps.fit(Image.open(io.BytesIO(r.content)).convert("RGB"), (720, 1280), Image.Resampling.LANCZOS)
        path = f"scene_{i}.jpg"
        im.save(path, "JPEG", quality=95)
        img_paths.append(path)

    tracker.update(
        percent=78,
        stage="ترکیب صدا، کارت آیه و تصاویر ریلز قرآنی...",
        done_note=f"تصویرسازی {scene_count} صحنه کامل شد",
    )
    nar_audio = AudioFileClip("voice.wav")
    segs, rec_dur = [], 0.0
    if ayah_path:
        ay_audio = AudioFileClip(ayah_path)
        if ay_audio.duration > 24:
            ay_audio = ay_audio.subclip(0, 24).audio_fadeout(1.2)
        silence = make_silent_audio(0.6)
        segs.extend([ay_audio, silence])
        rec_dur = ay_audio.duration + 0.6
    segs.append(nar_audio)
    voice_track = concatenate_audioclips(segs)
    total_dur = voice_track.duration
    ambient = make_cinematic_pad(total_dur, volume=0.013)
    final_audio = CompositeAudioClip([voice_track, ambient]).set_duration(total_dur)

    dur_per_img = total_dur / len(img_paths)
    base_vid = concatenate_videoclips([ImageClip(p).set_duration(dur_per_img).resize(lambda t: 1 + 0.04 * t).set_position("center") for p in img_paths], method="compose")
    layers = [base_vid]
    if rec_dur > 0:
        ov1 = create_quran_overlay(data["surah_ayah_label"], data["arabic_text"], data["persian_translation"], page["handle"], True)
        ov2 = create_quran_overlay(data["surah_ayah_label"], data["arabic_text"], data["persian_translation"], page["handle"], False)
        layers.append(ImageClip(ov1).set_start(0).set_duration(rec_dur))
        layers.append(ImageClip(ov2).set_start(rec_dur).set_duration(max(0.5, total_dur - rec_dur)))
    else:
        ov = create_quran_overlay(data["surah_ayah_label"], data["arabic_text"], data["persian_translation"], page["handle"], True)
        layers.append(ImageClip(ov).set_start(0).set_duration(total_dur))

    out_file = f"reel_{int(time.time())}.mp4"
    tracker.update(percent=80, stage="رندر نهایی فایل ویدیو MP4 (0%)...")
    CompositeVideoClip(layers, size=(720, 1280)).set_audio(final_audio).write_videofile(
        out_file,
        fps=24,
        codec="libx264",
        audio_codec="aac",
        audio_fps=44100,
        logger=make_render_logger(tracker, start_pct=80, end_pct=87),
    )

    tracker.update(percent=89, stage="آپلود ویدیو در فضای ابری Supabase...", done_note="رندر نهایی MP4 کامل شد")
    with open(out_file, "rb") as f:
        supabase.storage.from_("videos").upload(out_file, f, {"content-type": "video/mp4"})
    video_url = supabase.storage.from_("videos").get_public_url(out_file)

    tracker.update(percent=95, stage="انتشار در اینستاگرام از طریق Make.com...", done_note="ویدیو در Supabase آپلود شد")
    full_caption = f"{data['caption']}\n\n{page.get('extra_hashtags', '')}".strip()
    pub_url = (page.get("make_publish_url") or (DEFAULT_MAKE_PUBLISH_URL if page["handle"] == "@ayenegar.ai" else "")).strip()
    if pub_url.startswith("http"):
        r = requests.post(pub_url, json={"video_url": video_url, "caption": full_caption}, timeout=60)
        r.raise_for_status()

    supabase.table("posts").insert({
        "page_id": page["id"], "topic": data["topic"], "script": nar_clean,
        "caption": full_caption, "video_url": video_url, "status": "published",
    }).execute()

    poll_summary = ""
    if isinstance(story_poll, dict) and story_poll.get("question"):
        opts = story_poll.get("options") or []
        opt_line = f" ({' / '.join(opts[:2])})" if opts else ""
        poll_summary = f"\n💡 <b>استوری نظرسنجی پیشنهادی:</b> {html.escape(str(story_poll['question']))}{html.escape(opt_line)}"

    summary = (
        f"✅ <b>ریلز جدید در {html.escape(page['handle'])} منتشر شد!</b>\n"
        "🟩🟩🟩🟩🟩🟩🟩🟩🟩🟩 <b>100%</b>\n\n"
        f"📌 <b>موضوع:</b> {html.escape(data['topic'])}\n"
        f"🔊 <b>تلاوت قرآن:</b> {html.escape(rec_source)}\n"
        f"📝 <b>نریشن:</b> <i>«{html.escape(nar_clean)}»</i>{poll_summary}"
    )
    tracker.complete(summary, video_url=video_url)


def main():
    if TARGET_JOB_ID:
        j_res = supabase.table("story_jobs").select("*").eq("id", TARGET_JOB_ID).limit(1).execute()
        if not j_res.data:
            print("Target job not found:", TARGET_JOB_ID, flush=True)
            return
        job = j_res.data[0]
        p_res = supabase.table("pages").select("*").eq("id", job["page_id"]).limit(1).execute()
        if not p_res.data:
            return
        page = p_res.data[0]
        recipients = get_page_recipients(page)
        engine = STORY_ENGINE or job.get("engine_mode") or "assemble"
        tracker = LiveProgressTracker(page["id"], page["handle"], recipients, job_id=job["id"])
        tracker.topic = job.get("topic", "")
        tracker.start(stage="بازیابی پروژه و شروع تدوین سینمایی...", percent=80 if engine == "assemble" else 30)
        try:
            run_story_page(page, tracker, existing_job=job, engine=engine)
        except Exception as e:
            tracker.fail(e)
            if not isinstance(e, InterruptedError):
                raise
        return

    event_name = os.environ.get("GITHUB_EVENT_NAME", "workflow_dispatch")
    if TARGET_PAGE_ID:
        pages_to_run = supabase.table("pages").select("*").eq("id", TARGET_PAGE_ID).execute().data or []
    else:
        pages_to_run = supabase.table("pages").select("*").eq("auto_enabled", True).execute().data or []

    # حالت اجرای تحلیل زنده مستقل از دکمه تلگرام (engine == "analyze")
    if STORY_ENGINE == "analyze":
        for page in pages_to_run:
            recipients = get_page_recipients(page)
            ensure_fresh_analytics(page, recipients, tracker=None, force=True, notify_telegram=True)
        return

    for page in pages_to_run:
        if not is_page_owner_active(page):
            continue
        recipients = get_page_recipients(page)
        tracker = LiveProgressTracker(page["id"], page["handle"], recipients)
        tracker.start()
        try:
            # در زمان‌بندی ۲۴ ساعته حتماً تحلیل تازه بگیر؛ در اجرای دستی اگر >24 ساعت گذشته بود تازه بگیر
            refresh_hours = 20 if event_name == "schedule" else ANALYTICS_REFRESH_HOURS
            analytics_report = ensure_fresh_analytics(
                page,
                recipients,
                tracker=tracker,
                force=False,
                max_age_hours=refresh_hours,
                notify_telegram=True,
            )
            if page.get("page_type") == "story":
                run_story_page(page, tracker, existing_job=None, engine=STORY_ENGINE, analytics_report=analytics_report)
            else:
                run_quran_page(page, tracker, analytics_report=analytics_report)
        except Exception as e:
            tracker.fail(e)
            if TARGET_PAGE_ID and not isinstance(e, InterruptedError):
                raise


if __name__ == "__main__":
    main()
