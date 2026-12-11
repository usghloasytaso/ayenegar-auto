import os
import io
import glob
import html
import json
import time
import asyncio
from datetime import datetime, timezone
import numpy as np
import requests
import edge_tts
import arabic_reshaper
from bidi.algorithm import get_display
from PIL import Image, ImageOps, ImageDraw, ImageFont
from google import genai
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
from flow_browser import render_scenes_with_flow, FlowAuthRequiredError

if not hasattr(Image, "ANTIALIAS"):
    Image.ANTIALIAS = Image.LANCZOS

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

WORKER_IMAGE_URL = "https://ayenegar-panel.jacklony208080.workers.dev/api/image"

supabase = create_client(SUPABASE_URL, SUPABASE_KEY)
client = genai.Client(api_key=GEMINI_API_KEY, http_options={"api_version": "v1beta"})

STYLE_PROMPTS = {
    "cinematic_gold": "hyper-realistic, volumetric golden divine light, deep emerald and midnight blue atmosphere, 8k, no text",
    "cosmic_epic": "epic cosmic scale, glowing nebulae, stars and divine light rays, ultra detailed cinematic, 8k, no text",
    "heavenly_nature": "breathtaking serene paradise nature, crystal rivers, lush valleys, soft morning sunbeams, 8k, no text",
    "islamic_art": "majestic ancient Islamic architecture, sacred geometry, golden lanterns, warm spiritual atmosphere, 8k, no text",
    "noir_thriller": "moody teal and amber cinematic lighting, 35mm anamorphic lens, shallow depth of field, photorealistic film grain, 24fps",
}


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
        self.last_text = ""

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

    def _build_text(self):
        lines = [
            f"🎛️ <b>{html.escape(self.page_handle)} | مانیتورینگ زنده</b>",
            "",
            f"📊 پیشرفت: <b>{self.percent}%</b>",
            self._render_bar(self.percent),
            "",
            f"⚙️ <b>مرحله:</b> {html.escape(self.stage)}",
        ]
        if self.topic:
            lines.append(f"📌 <b>موضوع:</b> {html.escape(self.topic)}")
        if self.retry_note:
            lines.append(f"\n🚨 <b>هشدار / تلاش مجدد:</b>\n<code>{html.escape(self.retry_note)}</code>")
        return "\n".join(lines)

    def start(self, stage="اتصال و بررسی تنظیمات پیج..."):
        self.percent = 5
        self.stage = stage
        text = self._build_text()
        self.last_text = text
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

    def update(self, percent=None, stage=None, topic=None, retry_note=None):
        self.check_cancelled()
        if percent is not None:
            self.percent = percent
        if stage is not None:
            self.stage = stage
        if topic is not None:
            self.topic = topic
        if retry_note is not None:
            self.retry_note = retry_note

        text = self._build_text()
        if text == self.last_text:
            return
        self.last_text = text

        for cid in self.chat_ids:
            try:
                if cid in self.message_ids:
                    requests.post(
                        f"https://api.telegram.org/bot{TG_BOT_TOKEN}/editMessageText",
                        json={
                            "chat_id": cid,
                            "message_id": self.message_ids[cid],
                            "text": text,
                            "parse_mode": "HTML",
                            "disable_web_page_preview": True,
                            "reply_markup": self._cancel_kb(),
                        },
                        timeout=15,
                    )
            except Exception:
                pass

    def request_auth(self, job_id, reason, screenshot_path=""):
        caption = (
            f"🔐 <b>نیاز به تایید نشست Google Flow</b>\n\n"
            f"📌 <b>داستان ذخیره‌شده:</b> {html.escape(self.topic)}\n"
            f"⚠️ <b>علت توقف:</b> {html.escape(reason)}\n\n"
            "۱) فایل <code>flow_connect.bat</code> را روی کامپیوتر اجرا کنید و لاگین شوید، سپس دکمه «ادامه ساخت» را بزنید.\n"
            "۲) یا اگر می‌خواهید بدون معطلی همین الان با موتور جایگزین ساخته شود، دکمه دوم را بزنید:"
        )
        kb = {
            "inline_keyboard": [
                [{"text": "▶️ ادامه ساخت همین داستان (Flow)", "callback_data": f"act:resume_flow:{job_id}"}],
                [{"text": "⚡ ادامه با موتور جایگزین (Cloudflare AI)", "callback_data": f"act:fallback_cf:{job_id}"}],
                [{"text": "🛑 لغو این سفارش", "callback_data": f"act:cancel_job:{job_id}"}],
            ]
        }

        for cid in self.chat_ids:
            try:
                if screenshot_path and os.path.exists(screenshot_path):
                    with open(screenshot_path, "rb") as img:
                        requests.post(
                            f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendPhoto",
                            data={
                                "chat_id": cid,
                                "caption": caption[:1000],
                                "parse_mode": "HTML",
                                "reply_markup": json.dumps(kb),
                            },
                            files={"photo": img},
                            timeout=30,
                        )
                else:
                    requests.post(
                        f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage",
                        json={"chat_id": cid, "text": caption, "parse_mode": "HTML", "reply_markup": kb},
                        timeout=15,
                    )
            except Exception as e:
                print(f"Telegram auth prompt error ({cid}):", e, flush=True)

    def complete(self, summary_html, video_url=None, video_file_path=None):
        handle_clean = self.page_handle.replace("@", "")
        ig_url = f"https://www.instagram.com/{handle_clean}/"
        buttons = [[{"text": f"📱 باز کردن {self.page_handle}", "url": ig_url}]]
        if video_url:
            buttons[0].insert(0, {"text": "🎬 دانلود ویدیو", "url": video_url})
        buttons.append([{"text": "🏠 منوی اصلی ربات", "callback_data": "act:main"}])

        for cid in self.chat_ids:
            try:
                if cid in self.message_ids:
                    requests.post(
                        f"https://api.telegram.org/bot{TG_BOT_TOKEN}/editMessageText",
                        json={
                            "chat_id": cid,
                            "message_id": self.message_ids[cid],
                            "text": summary_html,
                            "parse_mode": "HTML",
                            "disable_web_page_preview": True,
                            "reply_markup": {"inline_keyboard": buttons},
                        },
                        timeout=15,
                    )
                if video_file_path and os.path.exists(video_file_path):
                    with open(video_file_path, "rb") as vf:
                        requests.post(
                            f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendVideo",
                            data={"chat_id": cid, "caption": f"🎬 <b>{html.escape(self.topic)}</b>", "parse_mode": "HTML"},
                            files={"video": vf},
                            timeout=120,
                        )
            except Exception as e:
                print(f"Telegram complete error ({cid}):", e, flush=True)

    def fail(self, error_msg):
        short_err = str(error_msg)[:600]
        is_cancel = "لغو شد" in short_err
        title = "🛑 <b>عملیات متوقف شد</b>" if is_cancel else f"❌ <b>خطا در اجرای پیج {html.escape(self.page_handle)}</b>"
        text = f"{title}\n\n📍 <b>مرحله ({self.percent}%):</b> {html.escape(self.stage)}\n📝 <code>{html.escape(short_err)}</code>"
        for cid in self.chat_ids:
            try:
                if cid in self.message_ids:
                    requests.post(
                        f"https://api.telegram.org/bot{TG_BOT_TOKEN}/editMessageText",
                        json={
                            "chat_id": cid,
                            "message_id": self.message_ids[cid],
                            "text": text,
                            "parse_mode": "HTML",
                            "reply_markup": {"inline_keyboard": [[{"text": "🏠 منوی اصلی", "callback_data": "act:main"}]]},
                        },
                        timeout=15,
                    )
            except Exception:
                pass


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


def call_gemini_with_fallback(prompt, tracker=None, stage_base_percent=15, json_mode=True):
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
                        "نگارش سناریو با هوش مصنوعی..."
                        if idx == 0 and attempt == 0
                        else f"نگارش سناریو با {model_name} (تلاش {attempt + 1})..."
                    )
                    tracker.update(percent=min(28, stage_base_percent + idx * 2), stage=label, retry_note="")
                res = client.models.generate_content(model=model_name, contents=prompt, config=cfg)
                return _parse_json_response(res.text) if json_mode else (res.text or "").strip()
            except InterruptedError:
                raise
            except Exception as e:
                err_str = str(e)
                errors_log.append(f"{model_name}: {err_str[:110]}")
                if "404" in err_str or "NOT_FOUND" in err_str:
                    break
                if attempt == 0:
                    time.sleep(8)

    try:
        for m in client.models.list():
            m_name = getattr(m, "name", "").replace("models/", "")
            if "gemini" in m_name and not any(x in m_name for x in ["embedding", "imagen", "veo", "tts", "aqa"]):
                try:
                    res = client.models.generate_content(model=m_name, contents=prompt, config=cfg)
                    return _parse_json_response(res.text) if json_mode else (res.text or "").strip()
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


def run_daily_analytics_for_page(page, recipients):
    anl_url = (page.get("make_analytics_url") or (DEFAULT_MAKE_ANALYTICS_URL if page["handle"] == "@ayenegar.ai" else "")).strip()
    live_stats = "وب‌هوک آمار Make ثبت نشده است."
    if anl_url.startswith("http"):
        try:
            r = requests.get(anl_url, timeout=25)
            if r.ok and r.text.strip():
                live_stats = r.text.strip()
        except Exception:
            pass
    posts_res = supabase.table("posts").select("topic").eq("page_id", page["id"]).order("created_at", desc=True).limit(10).execute()
    topics = "\n".join([f"- {r['topic']}" for r in (posts_res.data or []) if r.get("topic")]) or "ندارد"
    prompt = f"""
    تو تحلیلگر رشد اینستاگرام هستی. یک گزارش تحلیل روزانه کوتاه و کاربردی (حداکثر ۱۵۰۰ کاراکتر، بدون # یا *) برای پیج «{page['handle']}» بنویس:
    آمار تعامل Make.com: {live_stats}
    آخرین پست‌ها: {topics}
    """
    try:
        report = call_gemini_with_fallback(prompt, tracker=None, json_mode=False)
        supabase.table("pages").update({
            "last_analytics_report": report,
            "last_analyzed_at": datetime.now(timezone.utc).isoformat(),
        }).eq("id", page["id"]).execute()
        msg = f"📊 <b>گزارش تحلیل روزانه پیج {html.escape(page['handle'])}</b>\n\n{html.escape(report[:3200])}"
        for cid in recipients:
            requests.post(f"[https://api.telegram.org/bot](https://api.telegram.org/bot){TG_BOT_TOKEN}/sendMessage", json={"chat_id": cid, "text": msg, "parse_mode": "HTML"}, timeout=15)
    except Exception:
        pass


def _find_font(patterns, size):
    for pat in patterns:
        matches = glob.glob(pat, recursive=True)
        if matches:
            return ImageFont.truetype(matches[0], size=size)
    return ImageFont.load_default()


def _shape_rtl(text):
    return get_display(arabic_reshaper.reshape(text))


def _wrap_rtl(text, font, max_w, draw):
    words, lines, cur = text.split(), [], []
    for w in words:
        trial = " ".join(cur + [w])
        bbox = draw.textbbox((0, 0), _shape_rtl(trial), font=font)
        if (bbox[2] - bbox[0]) <= max_w or not cur:
            cur.append(w)
        else:
            lines.append(" ".join(cur))
            cur = [w]
    if cur:
        lines.append(" ".join(cur))
    return lines


async def generate_voice(text, voice_id, out_path, rate="-9%", pitch="-5Hz"):
    await edge_tts.Communicate(text, voice_id, rate=rate, pitch=pitch).save(out_path)


def create_story_subtitle_overlay(text, width=720, height=1280):
    ov = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(ov)
    font = _find_font(["/usr/share/fonts/**/*Vazirmatn*.ttf"], 29)
    lines = _wrap_rtl(text, font, width - 90, draw)
    line_h = 44
    box_h = len(lines) * line_h + 30
    box_y = height - 210 - box_h
    draw.rounded_rectangle([34, box_y, width - 34, box_y + box_h], radius=20, fill=(10, 14, 22, 180))
    y = box_y + 15
    for ln in lines:
        draw.text((width // 2, y + line_h // 2), _shape_rtl(ln), font=font, fill=(255, 255, 255, 255), anchor="mm")
        y += line_h
    return np.array(ov)


def _render_scene_cloudflare_fallback(prompt, out_mp4, duration):
    """موتور جایگزین ۱۰۰٪ رایگان: ساخت تصویر سینمایی با Cloudflare AI و اعمال حرکت نرم دوربین"""
    headers = {"x-auth": TG_BOT_TOKEN, "Content-Type": "application/json"}
    r = requests.post(WORKER_IMAGE_URL, headers=headers, json={"prompt": prompt}, timeout=90)
    r.raise_for_status()
    im = ImageOps.fit(Image.open(io.BytesIO(r.content)).convert("RGB"), (720, 1280), Image.Resampling.LANCZOS)
    img_path = out_mp4.replace(".mp4", ".jpg")
    im.save(img_path, "JPEG", quality=95)
    clip = ImageClip(img_path).set_duration(duration).resize(lambda t: 1.0 + 0.06 * (t / max(1.0, duration))).set_position("center")
    CompositeVideoClip([clip], size=(720, 1280)).write_videofile(out_mp4, fps=24, codec="libx264", audio=False, logger=None)


# ================= بخش A: پیج داستانی ۶ سکانسی (Google Flow + قابلیت ادامه + پشتیبان Cloudflare) =================

def run_story_page(page, tracker, existing_job=None, engine="flow"):
    voice_id = page.get("voice_id", "fa-IR-FaridNeural")

    if existing_job:
        job_id = existing_job["id"]
        topic = existing_job["topic"]
        anchor = existing_job.get("visual_anchor", "")
        scenes = existing_job["scenes"][:6]
        full_caption = existing_job.get("caption", "")
        completed_urls = list(existing_job.get("completed_scene_urls") or [])
        tracker.job_id = job_id
        tracker.update(percent=28, topic=topic, stage=f"ادامه ساخت داستان از سکانس {len(completed_urls) + 1}...")
    else:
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
            else f"یک ایده داستان کوتاه، رازآلود و بسیار جذاب بنویس که در این لیست نباشد: {past_topics}"
        )

        prompt = f"""
        تو کارگردان فیلم‌های کوتاه سینمایی اینستاگرام برای پیج «{page['handle']}» هستی.
        {topic_rule}
        قوانین خروجی:
        1. یک "visual_anchor" به انگلیسی بنویس که ظاهر دقیق شخصیت اصلی و سبک فیلم‌برداری ({STYLE_PROMPTS.get(page.get('visual_style'), STYLE_PROMPTS['noir_thriller'])}) را قفل کند.
        2. دقیقاً ۶ سکانس بساز. در "video_prompt" حرکت دوربین و صحنه را به انگلیسی بنویس (بدون متن).
        3. در "narration_vocalized" متن گویندگی هر سکانس را به فارسی (۱۰ تا ۱۴ کلمه) با **اعراب‌گذاری کامل فارسی** بنویس و در "subtitle" همان جمله را بدون اعراب سنگین بنویس.

        فرمت دقیق JSON:
        {{
          "topic": "عنوان جذاب داستان",
          "visual_anchor": "English character and camera lock description",
          "caption": "کپشن آماده اینستاگرام با سوال درگیرکننده",
          "scenes": [
            {{
              "scene_number": 1,
              "video_prompt": "Cinematic camera movement and action in English",
              "narration_vocalized": "متنِ با اعراب‌گذاریِ کامل",
              "subtitle": "متن خوانا برای زیرنویس"
            }}
          ]
        }}
        """
        data = call_gemini_with_fallback(prompt, tracker, stage_base_percent=12, json_mode=True)
        topic = data["topic"]
        anchor = data.get("visual_anchor", "")
        scenes = data["scenes"][:6]
        full_caption = f"{data.get('caption', '')}\n\n{page.get('extra_hashtags', '')}".strip()
        completed_urls = []

        inserted = supabase.table("story_jobs").insert({
            "page_id": page["id"],
            "topic": topic,
            "visual_anchor": anchor,
            "scenes": scenes,
            "caption": full_caption,
            "status": "processing_flow",
            "engine_mode": engine,
            "completed_scene_urls": [],
        }).execute()
        job_id = inserted.data[0]["id"]
        tracker.job_id = job_id
        tracker.update(percent=28, topic=topic, stage="سناریو آماده شد؛ شروع ساخت سکانس‌ها...")

    supabase.table("story_jobs").update({"status": "processing_flow", "engine_mode": engine}).eq("id", job_id).execute()

    try:
        # دانلود سکانس‌هایی که قبلاً ساخته و ذخیره شده‌اند
        local_raw_files = {}
        for idx, url in enumerate(completed_urls):
            raw_path = f"story_raw_{idx}.mp4"
            with open(raw_path, "wb") as f:
                f.write(requests.get(url, timeout=90).content)
            local_raw_files[idx] = raw_path

        start_idx = len(completed_urls)

        def save_finished_scene(idx, local_mp4):
            storage_key = f"story_clips/{job_id}_sc_{idx}_{int(time.time())}.mp4"
            with open(local_mp4, "rb") as f:
                supabase.storage.from_("videos").upload(storage_key, f, {"content-type": "video/mp4"})
            pub_u = supabase.storage.from_("videos").get_public_url(storage_key)
            completed_urls.append(pub_u)
            local_raw_files[idx] = local_mp4
            supabase.table("story_jobs").update({"completed_scene_urls": completed_urls}).eq("id", job_id).execute()

        if start_idx < len(scenes):
            if engine == "cloudflare":
                for idx in range(start_idx, len(scenes)):
                    tracker.check_cancelled()
                    pct = 32 + int((idx / len(scenes)) * 48)
                    tracker.update(percent=pct, stage=f"ساخت سکانس {idx + 1} از {len(scenes)} (موتور جایگزین Cloudflare AI)...")
                    raw_mp4 = f"story_raw_{idx}.mp4"
                    full_p = f"{anchor}. {scenes[idx]['video_prompt']}" if anchor else scenes[idx]["video_prompt"]
                    _render_scene_cloudflare_fallback(full_p, raw_mp4, duration=4.5)
                    save_finished_scene(idx, raw_mp4)
            else:
                render_scenes_with_flow(
                    supabase=supabase,
                    scenes=scenes,
                    anchor=anchor,
                    start_index=start_idx,
                    tracker=tracker,
                    on_scene_ready=save_finished_scene,
                )

        # ترکیب نریشن اعراب‌گذاری‌شده، زیرنویس و ۶ سکانس
        tracker.update(percent=82, stage="تولید نریشن فارسی و همگام‌سازی ۶ سکانس...")
        assembled_clips = []
        for idx, sc in enumerate(scenes):
            tracker.check_cancelled()
            v_file = f"story_v_{idx}.mp3"
            asyncio.run(generate_voice(sc["narration_vocalized"], voice_id, v_file, rate="-8%", pitch="-5Hz"))
            v_aud = AudioFileClip(v_file)
            target_dur = max(3.0, v_aud.duration + 0.3)

            vc = VideoFileClip(local_raw_files[idx]).resize((720, 1280))
            if vc.duration > 0:
                vc = vc.fx(vfx.speedx, factor=vc.duration / target_dur).set_duration(target_dur)
            sub = ImageClip(create_story_subtitle_overlay(sc.get("subtitle", ""))).set_duration(target_dur)
            assembled_clips.append(CompositeVideoClip([vc, sub], size=(720, 1280)).set_audio(v_aud))

        tracker.update(percent=87, stage="مونتاژ نهایی و میکس موسیقی پس‌زمینه...")
        final_timeline = concatenate_videoclips(assembled_clips, method="compose")
        amb_fn = (
            lambda t: np.column_stack([0.02 * np.sin(2 * np.pi * 65.4 * t)] * 2)
            if isinstance(t, np.ndarray)
            else [0.02 * np.sin(2 * np.pi * 65.4 * t)] * 2
        )
        amb = AudioClip(amb_fn, duration=final_timeline.duration, fps=44100).audio_fadein(1.0).audio_fadeout(1.5)
        final_reel = final_timeline.set_audio(CompositeAudioClip([final_timeline.audio, amb]))

        out_file = f"story_{int(time.time())}.mp4"
        final_reel.write_videofile(out_file, fps=24, codec="libx264", audio_codec="aac", logger=None)

        tracker.update(percent=92, stage="آپلود ویدیوی نهایی در فضای ابری Supabase...")
        with open(out_file, "rb") as f:
            supabase.storage.from_("videos").upload(f"stories/{out_file}", f, {"content-type": "video/mp4"})
        video_url = supabase.storage.from_("videos").get_public_url(f"stories/{out_file}")

        tracker.update(percent=96, stage="انتشار خودکار در اینستاگرام از طریق Make.com...")
        pub_url = (page.get("make_publish_url") or (DEFAULT_MAKE_PUBLISH_URL if page["handle"] == "@ayenegar.ai" else "")).strip()
        pub_status = "⚠️ وب‌هوک Make ثبت نشده بود"
        if pub_url.startswith("http"):
            r = requests.post(pub_url, json={"video_url": video_url, "caption": full_caption}, timeout=60)
            r.raise_for_status()
            pub_status = "✅ در اینستاگرام منتشر شد"

        clean_script = " ".join([s.get("subtitle", "") for s in scenes])
        supabase.table("story_jobs").update({"video_url": video_url, "status": "completed"}).eq("id", job_id).execute()
        supabase.table("posts").insert({
            "page_id": page["id"],
            "topic": topic,
            "script": clean_script,
            "caption": full_caption,
            "video_url": video_url,
            "status": "published",
        }).execute()

        summary = (
            f"✅ <b>ویدیوی داستانی ۶ سکانسی در {html.escape(page['handle'])} آماده شد!</b>\n"
            "🟩🟩🟩🟩🟩🟩🟩🟩🟩🟩 <b>100%</b>\n\n"
            f"📌 <b>عنوان:</b> {html.escape(topic)}\n"
            f"📡 <b>وضعیت انتشار:</b> {pub_status}"
        )
        tracker.complete(summary, video_url=video_url, video_file_path=out_file)

    except FlowAuthRequiredError as auth_err:
        supabase.table("story_jobs").update({"status": "waiting_auth"}).eq("id", job_id).execute()
        tracker.request_auth(job_id, str(auth_err), screenshot_path=auth_err.screenshot_path)
    except InterruptedError:
        supabase.table("story_jobs").update({"status": "cancelled"}).eq("id", job_id).execute()
        raise
    except Exception:
        supabase.table("story_jobs").update({"status": "failed"}).eq("id", job_id).execute()
        raise


# ================= بخش B: پیج‌های قرآنی =================

def create_quran_overlay(surah_label, arabic_text, persian_trans, handle, show_arabic=True):
    W, H = 720, 1280
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    fa_sm = _find_font(["/usr/share/fonts/**/*Vazirmatn*.ttf"], 22)
    fa_md = _find_font(["/usr/share/fonts/**/*Vazirmatn*.ttf"], 27)
    ar_lg = _find_font(["/usr/share/fonts/**/*Amiri*.ttf", "/usr/share/fonts/**/*Vazirmatn*.ttf"], 36)

    badge = _shape_rtl(f"📖 {surah_label}")
    bb = draw.textbbox((0, 0), badge, font=fa_sm)
    bw, bh = (bb[2] - bb[0]) + 48, 48
    draw.rounded_rectangle([(W - bw) // 2, 95, (W + bw) // 2, 95 + bh], radius=24, fill=(9, 19, 31, 185), outline=(212, 175, 55, 210), width=2)
    draw.text((W // 2, 95 + bh // 2), badge, font=fa_sm, fill=(243, 229, 171, 255), anchor="mm")

    card_w = W - 88
    ar_lines = _wrap_rtl(arabic_text, ar_lg, card_w - 56, draw) if show_arabic else []
    fa_lines = _wrap_rtl(persian_trans, fa_md, card_w - 56, draw)
    total_h = 64 + len(ar_lines) * 56 + (26 if ar_lines else 0) + len(fa_lines) * 44
    card_y = min(740 if show_arabic else 860, H - 120 - total_h)

    draw.rounded_rectangle([44, card_y, 44 + card_w, card_y + total_h], radius=26, fill=(9, 19, 31, 195), outline=(212, 175, 55, 220), width=2)
    cy = card_y + 32
    for line in ar_lines:
        draw.text((W // 2, cy + 28), _shape_rtl(line), font=ar_lg, fill=(243, 229, 171, 255), anchor="mm")
        cy += 56
    if ar_lines:
        draw.line([(W // 2 - 110, cy + 13), (W // 2 + 110, cy + 13)], fill=(212, 175, 55, 160), width=2)
        cy += 26
    for line in fa_lines:
        draw.text((W // 2, cy + 22), _shape_rtl(line), font=fa_md, fill=(255, 255, 255, 255), anchor="mm")
        cy += 44
    draw.text((W // 2, H - 65), handle, font=fa_sm, fill=(212, 175, 55, 215), anchor="mm")
    return np.array(overlay)


def run_quran_page(page, tracker):
    scene_count = int(page.get("scene_count", 4))
    style_desc = STYLE_PROMPTS.get(page.get("visual_style", "cinematic_gold"), STYLE_PROMPTS["cinematic_gold"])
    custom_topic = (page.get("custom_topic") or "").strip()
    if custom_topic == "__CANCEL__":
        supabase.table("pages").update({"custom_topic": ""}).eq("id", page["id"]).execute()
        raise InterruptedError("عملیات توسط مدیر لغو شد.")
    if custom_topic:
        supabase.table("pages").update({"custom_topic": ""}).eq("id", page["id"]).execute()

    past_res = supabase.table("posts").select("topic").eq("page_id", page["id"]).order("created_at", desc=True).limit(15).execute()
    past_topics = "، ".join([r["topic"] for r in (past_res.data or []) if r.get("topic")]) or "ندارد"
    topic_rule = f"موضوع درخواستی مدیر پیج: «{custom_topic}»" if custom_topic else f"یک موضوع جدید از قرآن انتخاب کن که در این لیست نباشد: {past_topics}"

    prompt = f"""
    تو مدیر محتوای پیج «{page['handle']}» هستی. {topic_rule}
    قوانین: یک آیه واحد (حداکثر ۲۰ کلمه عربی)، نریشن فارسی با اعراب‌گذاری کامل در narration_vocalized و ساده در narration_clean، و {scene_count} پرامپت انگلیسی با سبک {style_desc}.
    خروجی دقیق JSON:
    {{
      "surah_number": 13, "ayah_number": 28, "surah_ayah_label": "سوره مبارکه رعد • آیه ۲۸",
      "topic": "عنوان + نام سوره و آیه", "arabic_text": "متن عربی آیه", "persian_translation": "ترجمه روان فارسی آیه",
      "narration_vocalized": "متنِ با اعراب‌گذاریِ کامل...", "narration_clean": "متن ساده",
      "caption": "کپشن کامل اینستاگرام", "image_prompts": ["Cinematic vertical 9:16 scene 1, {style_desc}"]
    }}
    """
    data = call_gemini_with_fallback(prompt, tracker, stage_base_percent=18, json_mode=True)
    data["image_prompts"] = data["image_prompts"][:scene_count]
    tracker.update(percent=30, topic=data["topic"], stage="دریافت صوت تلاوت قرآن...")

    ayah_path = None
    try:
        q_res = requests.get(f"[https://api.alquran.cloud/v1/ayah/](https://api.alquran.cloud/v1/ayah/){data['surah_number']}:{data['ayah_number']}/ar.alafasy", timeout=25).json()
        if q_res.get("code") == 200:
            data["arabic_text"] = q_res["data"].get("text", data["arabic_text"])
            with open("ayah.mp3", "wb") as f:
                f.write(requests.get(q_res["data"]["audio"], timeout=40).content)
            ayah_path = "ayah.mp3"
    except Exception:
        pass

    tracker.update(percent=40, stage="تولید صدای نریشن فارسی...")
    nar_tts = data.get("narration_vocalized") or data.get("narration_clean", "")
    nar_clean = data.get("narration_clean") or nar_tts
    asyncio.run(generate_voice(nar_tts, page.get("voice_id", "fa-IR-FaridNeural"), "voice.mp3", rate="-10%", pitch="-5Hz"))

    img_paths = []
    headers = {"x-auth": TG_BOT_TOKEN, "Content-Type": "application/json"}
    for i, p in enumerate(data["image_prompts"]):
        tracker.update(percent=48 + int((i / scene_count) * 28), stage=f"تصویرسازی صحنه {i + 1} از {scene_count}...")
        r = requests.post(WORKER_IMAGE_URL, headers=headers, json={"prompt": p}, timeout=90)
        r.raise_for_status()
        im = ImageOps.fit(Image.open(io.BytesIO(r.content)).convert("RGB"), (720, 1280), Image.Resampling.LANCZOS)
        path = f"scene_{i}.jpg"
        im.save(path, "JPEG", quality=95)
        img_paths.append(path)

    tracker.update(percent=78, stage="تدوین نهایی ریلز قرآنی...")
    nar_audio = AudioFileClip("voice.mp3")
    segs, rec_dur = [], 0.0
    if ayah_path:
        ay_audio = AudioFileClip(ayah_path)
        if ay_audio.duration > 24:
            ay_audio = ay_audio.subclip(0, 24).audio_fadeout(1.2)
        silence = AudioClip(lambda t: [0.0, 0.0] if not isinstance(t, np.ndarray) else np.zeros((len(t), 2)), duration=0.6, fps=44100)
        segs.extend([ay_audio, silence])
        rec_dur = ay_audio.duration + 0.6
    segs.append(nar_audio)
    voice_track = concatenate_audioclips(segs)
    total_dur = voice_track.duration
    amb_fn = lambda t: np.column_stack([0.015 * np.sin(2 * np.pi * 110 * t)] * 2) if isinstance(t, np.ndarray) else [0.015 * np.sin(2 * np.pi * 110 * t)] * 2
    ambient = AudioClip(amb_fn, duration=total_dur, fps=44100).audio_fadein(1.0).audio_fadeout(1.5)
    final_audio = CompositeAudioClip([voice_track, ambient])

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
    CompositeVideoClip(layers, size=(720, 1280)).set_audio(final_audio).write_videofile(out_file, fps=24, codec="libx264", audio_codec="aac", logger=None)

    tracker.update(percent=88, stage="آپلود ویدیو در Supabase...")
    with open(out_file, "rb") as f:
        supabase.storage.from_("videos").upload(out_file, f, {"content-type": "video/mp4"})
    video_url = supabase.storage.from_("videos").get_public_url(out_file)

    tracker.update(percent=95, stage="انتشار در اینستاگرام...")
    full_caption = f"{data['caption']}\n\n{page.get('extra_hashtags', '')}".strip()
    pub_url = (page.get("make_publish_url") or (DEFAULT_MAKE_PUBLISH_URL if page["handle"] == "@ayenegar.ai" else "")).strip()
    if pub_url.startswith("http"):
        r = requests.post(pub_url, json={"video_url": video_url, "caption": full_caption}, timeout=60)
        r.raise_for_status()

    supabase.table("posts").insert({
        "page_id": page["id"], "topic": data["topic"], "script": nar_clean,
        "caption": full_caption, "video_url": video_url, "status": "published",
    }).execute()

    summary = (
        f"✅ <b>ریلز جدید در {html.escape(page['handle'])} منتشر شد!</b>\n"
        "🟩🟩🟩🟩🟩🟩🟩🟩🟩🟩 <b>100%</b>\n\n"
        f"📌 <b>موضوع:</b> {html.escape(data['topic'])}\n"
        f"📝 <b>نریشن:</b> <i>«{html.escape(nar_clean)}»</i>"
    )
    tracker.complete(summary, video_url=video_url)


# ================= نقطه شروع اصلی =================

def main():
    # حالت ۱: ادامه یک داستان متوقف‌شده پس از کلیک روی دکمه تلگرام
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
        engine = STORY_ENGINE or job.get("engine_mode") or "flow"
        tracker = LiveProgressTracker(page["id"], page["handle"], recipients, job_id=job["id"])
        tracker.start(stage="بازیابی پروژه و ادامه ساخت...")
        try:
            run_story_page(page, tracker, existing_job=job, engine=engine)
        except Exception as e:
            tracker.fail(e)
            if not isinstance(e, InterruptedError):
                raise
        return

    # حالت ۲: اجرای عادی (دستی از تلگرام یا زمان‌بندی روزانه)
    event_name = os.environ.get("GITHUB_EVENT_NAME", "workflow_dispatch")
    if TARGET_PAGE_ID:
        pages_to_run = supabase.table("pages").select("*").eq("id", TARGET_PAGE_ID).execute().data or []
    else:
        pages_to_run = supabase.table("pages").select("*").eq("auto_enabled", True).execute().data or []

    for page in pages_to_run:
        if not is_page_owner_active(page):
            continue
        recipients = get_page_recipients(page)
        if event_name == "schedule":
            run_daily_analytics_for_page(page, recipients)

        tracker = LiveProgressTracker(page["id"], page["handle"], recipients)
        tracker.start()
        try:
            if page.get("page_type") == "story":
                run_story_page(page, tracker, existing_job=None, engine=STORY_ENGINE)
            else:
                run_quran_page(page, tracker)
        except Exception as e:
            tracker.fail(e)
            if TARGET_PAGE_ID and not isinstance(e, InterruptedError):
                raise


if __name__ == "__main__":
    main()
