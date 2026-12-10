import os
import io
import html
import json
import time
import asyncio
import requests
import edge_tts
from PIL import Image, ImageOps
from google import genai
from supabase import create_client
from moviepy.editor import ImageClip, AudioFileClip, concatenate_videoclips

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_KEY = os.environ["SUPABASE_KEY"]
MAKE_PUBLISH_WEBHOOK_URL = os.environ["MAKE_PUBLISH_WEBHOOK_URL"]
MAKE_ANALYTICS_WEBHOOK_URL = os.environ["MAKE_ANALYTICS_WEBHOOK_URL"]
TG_BOT_TOKEN = os.environ["TG_BOT_TOKEN"]
TG_CHAT_ID = os.environ["TG_CHAT_ID"]

WORKER_IMAGE_URL = "https://ayenegar-panel.jacklony208080.workers.dev/api/image"
INSTAGRAM_PAGE_URL = "https://www.instagram.com/ayenegar.ai/"

supabase = create_client(SUPABASE_URL, SUPABASE_KEY)
client = genai.Client(api_key=GEMINI_API_KEY)

STYLE_PROMPTS = {
    "cinematic_gold": "hyper-realistic, volumetric golden divine light, deep emerald and midnight blue atmosphere, 8k, no text",
    "cosmic_epic": "epic cosmic scale, glowing nebulae, stars and divine light rays, ultra detailed cinematic, 8k, no text",
    "heavenly_nature": "breathtaking serene paradise nature, crystal rivers, lush valleys, soft morning sunbeams, 8k, no text",
    "islamic_art": "majestic ancient Islamic architecture, sacred geometry, golden lanterns, warm spiritual atmosphere, 8k, no text"
}

STYLE_NAMES = {
    "cinematic_gold": "سینمایی طلایی و سرمه‌ای",
    "cosmic_epic": "حماسی و کهکشانی",
    "heavenly_nature": "طبیعت بهشتی",
    "islamic_art": "هنر و معماری اسلامی"
}


class LiveProgressTracker:
    """مدیریت پیام زنده پیشرفت کار در تلگرام با نوار درصد و گزارش خطا"""

    def __init__(self):
        self.message_id = None
        self.percent = 0
        self.stage = "آماده‌سازی اولیه..."
        self.topic = ""
        self.retry_note = ""
        self.last_text = ""

    def _render_bar(self, percent):
        filled = max(0, min(10, round(percent / 10)))
        return "🟩" * filled + "⬜" * (10 - filled)

    def _build_text(self):
        bar = self._render_bar(self.percent)
        lines = [
            "🕌 <b>آیه‌نگار | مانیتورینگ زنده تولید ریلز</b>",
            "",
            f"📊 پیشرفت: <b>{self.percent}%</b>",
            f"{bar}",
            "",
            f"⚙️ <b>مرحله فعلی:</b> {html.escape(self.stage)}"
        ]
        if self.topic:
            lines.append(f"📌 <b>موضوع:</b> {html.escape(self.topic)}")
        if self.retry_note:
            lines.append("")
            lines.append(f"🚨 <b>خطای لحظه‌ای / تلاش مجدد:</b>\n<code>{html.escape(self.retry_note)}</code>")
        return "\n".join(lines)

    def start(self):
        self.percent = 5
        self.stage = "اتصال به سرور و خواندن تنظیمات..."
        text = self._build_text()
        try:
            r = requests.post(
                f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage",
                json={"chat_id": TG_CHAT_ID, "text": text, "parse_mode": "HTML"},
                timeout=15
            ).json()
            if r.get("ok"):
                self.message_id = r["result"]["message_id"]
                self.last_text = text
        except Exception as e:
            print("Telegram start message error:", e)

    def update(self, percent=None, stage=None, topic=None, retry_note=None):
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

        if not self.message_id:
            self.start()
            return

        try:
            requests.post(
                f"https://api.telegram.org/bot{TG_BOT_TOKEN}/editMessageText",
                json={
                    "chat_id": TG_CHAT_ID,
                    "message_id": self.message_id,
                    "text": text,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True
                },
                timeout=15
            )
        except Exception as e:
            print("Telegram edit message error:", e)

    def complete(self, topic, narration, video_url, post_url, cfg):
        voice_label = "فرید (مرد)" if "Farid" in cfg.get("voice_id", "") else "دلارا (زن)"
        style_label = STYLE_NAMES.get(cfg.get("visual_style", ""), "سینمایی")
        scenes = cfg.get("scene_count", 4)

        text = (
            "✅ <b>ریلز جدید آیه‌نگار با موفقیت ساخته و منتشر شد!</b>\n"
            "🟩🟩🟩🟩🟩🟩🟩🟩🟩🟩 <b>100%</b>\n\n"
            f"📌 <b>موضوع:</b> {html.escape(topic)}\n"
            f"🎙️ <b>گوینده:</b> {voice_label} | 🎨 <b>سبک:</b> {style_label} ({scenes} صحنه)\n\n"
            f"📝 <b>متن نریشن:</b>\n<i>«{html.escape(narration)}»</i>\n\n"
            f"🎬 <a href=\"{html.escape(video_url)}\">مشاهده و دانلود مستقیم فایل ویدیو</a>\n"
            f"📱 <a href=\"{html.escape(post_url)}\">مشاهده در اینستاگرام (@ayenegar.ai)</a>"
        )

        keyboard = {
            "inline_keyboard": [
                [
                    {"text": "🎬 دانلود ویدیو", "url": video_url},
                    {"text": "📱 پیج اینستاگرام", "url": post_url}
                ],
                [
                    {"text": "🚀 ساخت ریلز بعدی", "callback_data": "act:run_now"},
                    {"text": "🏠 منوی اصلی", "callback_data": "act:main"}
                ]
            ]
        }

        payload = {
            "chat_id": TG_CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
            "reply_markup": keyboard
        }

        try:
            if self.message_id:
                payload["message_id"] = self.message_id
                requests.post(f"https://api.telegram.org/bot{TG_BOT_TOKEN}/editMessageText", json=payload, timeout=15)
            else:
                requests.post(f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage", json=payload, timeout=15)
        except Exception as e:
            print("Telegram complete error:", e)

    def fail(self, error_msg):
        short_err = str(error_msg)[:650]
        text = (
            "❌ <b>عملیات تولید ریلز متوقف شد!</b>\n\n"
            f"📍 <b>مرحله توقف ({self.percent}%):</b> {html.escape(self.stage)}\n"
            f"🧨 <b>متن دقیق خطا:</b>\n<code>{html.escape(short_err)}</code>\n\n"
            "برای اجرای مجدد از دکمه زیر استفاده کنید:"
        )
        keyboard = {
            "inline_keyboard": [
                [
                    {"text": "🔄 تلاش مجدد فوری", "callback_data": "act:run_now"},
                    {"text": "🏠 منوی اصلی", "callback_data": "act:main"}
                ]
            ]
        }
        payload = {
            "chat_id": TG_CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "reply_markup": keyboard
        }
        try:
            if self.message_id:
                payload["message_id"] = self.message_id
                requests.post(f"https://api.telegram.org/bot{TG_BOT_TOKEN}/editMessageText", json=payload, timeout=15)
            else:
                requests.post(f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage", json=payload, timeout=15)
        except Exception as e:
            print("Telegram fail error:", e)


def load_settings():
    res = supabase.table("settings").select("*").eq("id", 1).execute()
    if res.data:
        return res.data[0]
    return {
        "auto_enabled": True,
        "voice_id": "fa-IR-FaridNeural",
        "voice_rate": "-6%",
        "scene_count": 4,
        "visual_style": "cinematic_gold",
        "extra_hashtags": "#آیه‌نگار #قرآن",
        "custom_topic": ""
    }


def fetch_instagram_analytics():
    try:
        r = requests.get(MAKE_ANALYTICS_WEBHOOK_URL, timeout=30)
        if r.status_code == 200 and r.text.strip():
            return r.text.strip()
    except Exception as e:
        print("Analytics fetch error:", e)
    return "هنوز آمار قبلی ثبت نشده است."


def get_past_topics():
    res = supabase.table("posts").select("topic").order("created_at", desc=True).limit(15).execute()
    topics = [row["topic"] for row in res.data if row.get("topic")]
    return "، ".join(topics) if topics else "ندارد"


def generate_concept(analytics_text, past_topics, cfg, tracker):
    """سوئیچ خودکار و بی‌صدا بین مدل‌ها؛ نمایش خطا فقط در صورت شکست تمام مدل‌ها"""
    scene_count = int(cfg.get("scene_count", 4))
    style_desc = STYLE_PROMPTS.get(cfg.get("visual_style", "cinematic_gold"), STYLE_PROMPTS["cinematic_gold"])
    custom_topic = (cfg.get("custom_topic") or "").strip()

    topic_instruction = (
        f"موضوع درخواستی مدیر پیج برای این ویدیو دقیقاً این است (حتماً همین موضوع و آیه مرتبط با آن را بساز): «{custom_topic}»"
        if custom_topic
        else "بر اساس آمار تعامل پست‌های قبلی، یک موضوع جدید، عمیق و جذاب از قرآن انتخاب کن (شامل نام سوره و شماره آیه) که در لیست موضوعات قبلی نباشد."
    )

    prompt = f"""
    تو مدیر محتوا و کارگردان هنری پیج اینستاگرام «آیه‌نگار (@ayenegar.ai)» هستی.

    آمار تعامل پست‌های اخیر پیج:
    {analytics_text}

    موضوعات قبلی (تکراری نشوند):
    {past_topics}

    {topic_instruction}

    نکته مهم برای پرامپت‌های تصویر: به هیچ وجه چهره پیامبران یا شخصیت‌های مقدس را توصیف نکن. دقیقاً {scene_count} پرامپت انگلیسی بساز که همگی با این سبک بصری هماهنگ باشند: {style_desc}

    خروجی را دقیقاً به صورت JSON با ساختار زیر تولید کن:
    {{
      "topic": "عنوان کوتاه موضوع + نام سوره و آیه",
      "narration": "متن نریشن فارسی بسیار ادبی، آرامش‌بخش و تاثیرگذار (بین ۴۵ تا ۶۵ کلمه)",
      "caption": "کپشن آماده انتشار شامل: 1) نام سوره و آیه با ایموجی 📖 2) متن عربی آیه و ترجمه روان 3) دو جمله کوتاه درباره پیام آیه 4) یک سوال برای افزایش کامنت مخاطبان 💬 5) دعوت به فالو کردن @ayenegar.ai",
      "image_prompts": [
        "Cinematic vertical 9:16 scene 1 in English, {style_desc}"
      ]
    }}
    """

    models_to_try = [
        "gemini-3.5-flash-lite",
        "gemini-3.5-flash-lite",
        "gemini-3-flash-preview",
        "gemini-2.5-flash-lite"
    ]
    errors_log = []

    for idx, model_name in enumerate(models_to_try):
        try:
            stage_label = (
                "نگارش سناریو و پرامپت‌ها با هوش مصنوعی..."
                if idx == 0
                else f"نگارش سناریو با مدل پشتیبان ({model_name})..."
            )
            tracker.update(percent=20 + idx * 2, stage=stage_label, retry_note="")

            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config={"response_mime_type": "application/json"}
            )
            data = json.loads(response.text)
            data["image_prompts"] = data["image_prompts"][:scene_count]
            return data

        except Exception as e:
            err_short = str(e)[:140]
            errors_log.append(f"{model_name}: {err_short}")
            print(f"Silent switch from {model_name} (attempt {idx+1}): {e}")
            if idx < len(models_to_try) - 1:
                time.sleep(5)

    # نمایش خطا فقط زمانی که همه مدل‌ها تست شده و متوقف شده‌اند
    tracker.update(stage="نگارش سناریو با مدل‌های هوش مصنوعی (پس از بررسی تمام مدل‌ها)")
    raise RuntimeError("تمام مدل‌های هوش مصنوعی تست شدند و خطا دادند:\n" + "\n".join(errors_log))


async def generate_voice(text, voice_id, voice_rate, output_path="voice.mp3"):
    communicate = edge_tts.Communicate(text, voice_id, rate=voice_rate)
    await communicate.save(output_path)


def download_images(prompts, tracker):
    """ساخت تصاویر با گزارش لحظه‌ای خطا در صورت بروز مشکل"""
    paths = []
    total = len(prompts)
    headers = {"x-auth": TG_BOT_TOKEN, "Content-Type": "application/json"}

    for i, p in enumerate(prompts):
        path = f"scene_{i}.jpg"
        progress = 45 + int(((i) / total) * 30)
        tracker.update(percent=progress, stage=f"تصویرسازی صحنه {i+1} از {total} با هوش مصنوعی...", retry_note="")

        for attempt in range(3):
            try:
                r = requests.post(
                    WORKER_IMAGE_URL,
                    headers=headers,
                    json={"prompt": p},
                    timeout=90
                )
                r.raise_for_status()
                img = Image.open(io.BytesIO(r.content)).convert("RGB")
                img = ImageOps.fit(img, (720, 1280), Image.Resampling.LANCZOS)
                img.save(path, "JPEG", quality=95)
                paths.append(path)
                tracker.update(retry_note="")
                break
            except Exception as e:
                err_short = str(e)[:180]
                print(f"Cloudflare AI error on image {i+1} (attempt {attempt+1}): {e}")
                if attempt < 2:
                    tracker.update(
                        retry_note=f"خطا در ساخت تصویر {i+1} (تلاش {attempt+1} از 3):\n{err_short}\n⏳ تلاش مجدد تا ۴ ثانیه دیگر..."
                    )
                    time.sleep(4)
                else:
                    raise RuntimeError(f"ساخت تصویر {i+1} ناموفق بود: {err_short}")

    return paths


def build_video(image_paths, audio_path, output_path="final_reel.mp4"):
    audio = AudioFileClip(audio_path)
    duration_per_img = audio.duration / len(image_paths)
    clips = []
    for img in image_paths:
        clip = (
            ImageClip(img)
            .set_duration(duration_per_img)
            .resize(lambda t: 1 + 0.04 * t)
            .set_position("center")
        )
        clips.append(clip)

    final = concatenate_videoclips(clips, method="compose").set_audio(audio)
    final.write_videofile(output_path, fps=24, codec="libx264", audio_codec="aac", logger=None)
    return output_path


def upload_to_supabase(file_path):
    file_name = f"ayenegar_{int(time.time())}.mp4"
    with open(file_path, "rb") as f:
        supabase.storage.from_("videos").upload(file_name, f, {"content-type": "video/mp4"})
    return supabase.storage.from_("videos").get_public_url(file_name)


def publish_via_make(video_url, caption, tracker):
    """انتشار در اینستاگرام با نمایش لحظه‌ای خطا در صورت اختلال"""
    for attempt in range(3):
        try:
            res = requests.post(
                MAKE_PUBLISH_WEBHOOK_URL,
                json={"video_url": video_url, "caption": caption},
                timeout=60
            )
            res.raise_for_status()
            tracker.update(retry_note="")
            body = res.text.strip()
            if body.startswith("http"):
                return body
            try:
                j = json.loads(body)
                if isinstance(j, dict) and j.get("url"):
                    return j["url"]
            except Exception:
                pass
            return INSTAGRAM_PAGE_URL
        except Exception as e:
            err_short = str(e)[:180]
            if attempt < 2:
                tracker.update(
                    retry_note=f"خطا در ارتباط با Make.com (تلاش {attempt+1} از 3):\n{err_short}\n⏳ تلاش مجدد تا ۵ ثانیه دیگر..."
                )
                time.sleep(5)
            else:
                raise RuntimeError(f"انتشار در اینستاگرام از طریق Make ناموفق بود: {err_short}")


def main():
    cfg = load_settings()
    event_name = os.environ.get("GITHUB_EVENT_NAME", "workflow_dispatch")

    if event_name == "schedule" and not cfg.get("auto_enabled", True):
        print("Auto schedule is paused from Telegram settings.")
        return

    tracker = LiveProgressTracker()
    tracker.start()

    try:
        tracker.update(percent=12, stage="تحلیل آمار پست‌های قبلی و بررسی موضوعات...")
        analytics = fetch_instagram_analytics()
        past_topics = get_past_topics()

        data = generate_concept(analytics, past_topics, cfg, tracker)

        if cfg.get("custom_topic"):
            supabase.table("settings").update({"custom_topic": ""}).eq("id", 1).execute()

        tracker.update(
            percent=35,
            topic=data["topic"],
            stage="تولید صدای نریشن فارسی با هوش مصنوعی..."
        )
        asyncio.run(generate_voice(
            data["narration"],
            cfg.get("voice_id", "fa-IR-FaridNeural"),
            cfg.get("voice_rate", "-6%")
        ))

        images = download_images(data["image_prompts"], tracker)

        tracker.update(percent=78, stage="تدوین سینمایی، اعمال افکت زوم و رندر ویدیو...")
        video_path = build_video(images, "voice.mp3")

        tracker.update(percent=88, stage="آپلود فایل ویدیو در فضای ابری (Supabase)...")
        video_url = upload_to_supabase(video_path)

        tracker.update(percent=95, stage="انتشار خودکار ریلز در اینستاگرام (@ayenegar.ai)...")
        full_caption = f"{data['caption']}\n\n{cfg.get('extra_hashtags', '')}".strip()
        post_url = publish_via_make(video_url, full_caption, tracker)

        supabase.table("posts").insert({
            "topic": data["topic"],
            "script": data["narration"],
            "caption": full_caption,
            "video_url": video_url,
            "status": "published"
        }).execute()

        tracker.complete(data["topic"], data["narration"], video_url, post_url, cfg)

    except Exception as e:
        tracker.fail(e)
        raise


if __name__ == "__main__":
    main()
