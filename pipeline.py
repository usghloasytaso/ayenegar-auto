import os
import io
import glob
import html
import json
import time
import asyncio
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
    AudioFileClip,
    AudioClip,
    CompositeVideoClip,
    CompositeAudioClip,
    concatenate_videoclips,
    concatenate_audioclips,
)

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
            "✅ <b>ریلز جدید آیه‌نگار با تلاوت قرآن ساخته و منتشر شد!</b>\n"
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
        "voice_rate": "-10%",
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
    """اولویت با قوی‌ترین مدل‌های هوش مصنوعی برای کیفیت بالا + سوئیچ خودکار و بی‌صدا"""
    scene_count = int(cfg.get("scene_count", 4))
    style_desc = STYLE_PROMPTS.get(cfg.get("visual_style", "cinematic_gold"), STYLE_PROMPTS["cinematic_gold"])
    custom_topic = (cfg.get("custom_topic") or "").strip()

    topic_instruction = (
        f"موضوع درخواستی مدیر پیج برای این ویدیو دقیقاً این است (حتماً یک آیه مشخص و مرتبط با همین موضوع انتخاب کن): «{custom_topic}»"
        if custom_topic
        else "بر اساس آمار تعامل پست‌های قبلی، یک موضوع جدید، عمیق و بسیار تاثیرگذار از قرآن انتخاب کن که در لیست موضوعات قبلی نباشد."
    )

    prompt = f"""
    تو مدیر محتوا، پژوهشگر قرآنی و کارگردان هنری پیج اینستاگرام «آیه‌نگار (@ayenegar.ai)» هستی.

    آمار تعامل پست‌های اخیر پیج:
    {analytics_text}

    موضوعات قبلی (تکراری نشوند):
    {past_topics}

    {topic_instruction}

    قوانین بسیار مهم خروجی:
    1. حتماً یک آیه واحد و کوتاه تا متوسط (حداکثر ۲۰ کلمه عربی) انتخاب کن تا تلاوت و نمایش آن روی تصویر کاملاً خوانا و سینمایی باشد.
    2. شماره سوره (surah_number بین 1 تا 114) و شماره دقیق آیه (ayah_number) را صحیح وارد کن.
    3. در فیلد "persian_translation"، یک ترجمه بسیار روان، شاعرانه، دقیق و دلنشین از آیه بنویس (حداکثر ۲۵ کلمه).
    4. در فیلد "narration_vocalized"، متن نریشن فارسی (۴۰ تا ۵۵ کلمه) را طوری بنویس که موتور تبدیل متن به صدا آن را کاملاً طبیعی و بدون اشتباه بخواند:
       - حتماً برای کلمات ادبی، ترکیب‌های وصفی و اضافه، **اعراب‌گذاری کامل فارسی** (کسره اضافه ـِ، فتحه ـَ، ضمه ـُ، تشدید ـّ) بگذار (مثلاً: «نورِ بی‌کرانِ الهی»، «آرامشِ دل‌هایِ خسته»، «در عمقِ تاریکیِ شب»).
       - از ویرگول (،) و سه‌نقطه (...) برای ایجاد مکث‌های احساسی و طبیعی بین جملات استفاده کن.
    5. در فیلد "narration_clean"، همان متن نریشن را بدون اعراب‌گذاری (برای نمایش زیبا در کپشن و تلگرام) بنویس.
    6. برای پرامپت‌های تصویر: به هیچ وجه چهره پیامبران یا شخصیت‌های مقدس را توصیف نکن. دقیقاً {scene_count} پرامپت انگلیسی با سبک زیر بساز: {style_desc}

    خروجی را دقیقاً به صورت JSON با این ساختار تولید کن:
    {{
      "surah_number": 13,
      "ayah_number": 28,
      "surah_ayah_label": "سوره مبارکه رعد • آیه ۲۸",
      "topic": "آرامش دل‌ها با یاد خدا (سوره رعد، آیه ۲۸)",
      "arabic_text": "أَلَا بِذِكْرِ اللَّهِ تَطْمَئِنُّ الْقُلُوبُ",
      "persian_translation": "آگاه باش که تنها با یاد خدا، دل‌ها آرام می‌گیرد...",
      "narration_vocalized": "وقتی طوفانِ نگرانی‌ها، آرامشِ قلبت را می‌گیرد... تنها یک پناهگاهِ امن وجود دارد. یادِ خدایی که از رگِ گردن به تو نزدیک‌تر است.",
      "narration_clean": "وقتی طوفان نگرانی‌ها، آرامش قلبت را می‌گیرد... تنها یک پناهگاه امن وجود دارد. یاد خدایی که از رگ گردن به تو نزدیک‌تر است.",
      "caption": "کپشن جذاب اینستاگرام شامل: 1) نام سوره و آیه با ایموجی 📖 2) متن عربی آیه و ترجمه روان 3) دو جمله کوتاه درباره پیام آیه 4) یک سوال برای کامنت 💬 5) دعوت به فالو کردن @ayenegar.ai",
      "image_prompts": [
        "Cinematic vertical 9:16 scene 1 in English, {style_desc}"
      ]
    }}
    """

    # اولویت با قوی‌ترین مدل‌ها برای کیفیت بالا (مناسب روزی ۱ پست)
    models_to_try = [
        "gemini-3.1-pro-preview",
        "gemini-3-pro-preview",
        "gemini-3-flash-preview",
        "gemini-3.5-flash-lite",
        "gemini-2.5-flash-lite"
    ]
    errors_log = []

    for idx, model_name in enumerate(models_to_try):
        try:
            stage_label = (
                "نگارش سناریو، ترجمه ادبی و اعراب‌گذاری با مدل پیشرفته..."
                if idx == 0
                else f"نگارش سناریو با مدل پشتیبان ({model_name})..."
            )
            tracker.update(percent=18 + idx * 2, stage=stage_label, retry_note="")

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

    tracker.update(stage="نگارش سناریو با مدل‌های هوش مصنوعی (پس از بررسی تمام مدل‌ها)")
    raise RuntimeError("تمام مدل‌های هوش مصنوعی تست شدند و خطا دادند:\n" + "\n".join(errors_log))


def fetch_quran_recitation(surah_num, ayah_num, fallback_arabic, tracker):
    """دانلود صوت تلاوت واقعی آیه قرآن + دریافت متن عثمانی دقیق"""
    url = f"https://api.alquran.cloud/v1/ayah/{surah_num}:{ayah_num}/ar.alafasy"
    for attempt in range(3):
        try:
            r = requests.get(url, timeout=30)
            r.raise_for_status()
            payload = r.json()
            if payload.get("code") == 200 and payload.get("data"):
                audio_url = payload["data"]["audio"]
                verified_arabic = payload["data"].get("text", fallback_arabic)
                audio_res = requests.get(audio_url, timeout=45)
                audio_res.raise_for_status()
                with open("ayah.mp3", "wb") as f:
                    f.write(audio_res.content)
                tracker.update(retry_note="")
                return "ayah.mp3", verified_arabic
        except Exception as e:
            err_short = str(e)[:160]
            if attempt < 2:
                tracker.update(
                    retry_note=f"خطا در دریافت تلاوت آیه ({surah_num}:{ayah_num}): {err_short}\n⏳ تلاش مجدد..."
                )
                time.sleep(3)
            else:
                print("Recitation download failed, proceeding with narration only:", e)
                tracker.update(retry_note="")
    return None, fallback_arabic


async def generate_voice(text, voice_id, voice_rate, output_path="voice.mp3"):
    """تولید نریشن فارسی با لحن گرم‌تر و مکث‌های طبیعی"""
    # تنظیم لحن بم‌تر و آرام‌تر برای کاهش حالت رباتی
    rate = "-10%" if voice_rate == "-6%" else voice_rate
    communicate = edge_tts.Communicate(text, voice_id, rate=rate, pitch="-5Hz")
    await communicate.save(output_path)


def download_images(prompts, tracker):
    """ساخت تصاویر با گزارش لحظه‌ای خطا در صورت بروز مشکل"""
    paths = []
    total = len(prompts)
    headers = {"x-auth": TG_BOT_TOKEN, "Content-Type": "application/json"}

    for i, p in enumerate(prompts):
        path = f"scene_{i}.jpg"
        progress = 48 + int(((i) / total) * 28)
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
                if attempt < 2:
                    tracker.update(
                        retry_note=f"خطا در ساخت تصویر {i+1} (تلاش {attempt+1} از 3):\n{err_short}\n⏳ تلاش مجدد تا ۴ ثانیه دیگر..."
                    )
                    time.sleep(4)
                else:
                    raise RuntimeError(f"ساخت تصویر {i+1} ناموفق بود: {err_short}")

    return paths


def _find_font(patterns, size):
    for pat in patterns:
        matches = glob.glob(pat, recursive=True)
        if matches:
            try:
                return ImageFont.truetype(matches[0], size=size, layout_engine=ImageFont.Layout.BASIC)
            except TypeError:
                return ImageFont.truetype(matches[0], size=size)
    return ImageFont.load_default()


def _shape_rtl(text):
    reshaped = arabic_reshaper.reshape(text)
    return get_display(reshaped)


def _wrap_rtl_lines(text, font, max_width, draw):
    words = text.split()
    lines = []
    current = []
    for w in words:
        trial = " ".join(current + [w])
        shaped = _shape_rtl(trial)
        bbox = draw.textbbox((0, 0), shaped, font=font)
        if (bbox[2] - bbox[0]) <= max_width or not current:
            current.append(w)
        else:
            lines.append(" ".join(current))
            current = [w]
    if current:
        lines.append(" ".join(current))
    return lines


def create_overlay_image(surah_label, arabic_text, persian_translation, show_arabic=True):
    """طراحی لایه گرافیکی شیشه‌ای روی ویدیو (نام سوره، آیه عربی، ترجمه و برند پیج)"""
    W, H = 720, 1280
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    fa_font_sm = _find_font(["/usr/share/fonts/**/*Vazirmatn*Bold*.ttf", "/usr/share/fonts/**/*Vazirmatn*.ttf"], 22)
    fa_font_md = _find_font(["/usr/share/fonts/**/*Vazirmatn*Bold*.ttf", "/usr/share/fonts/**/*Vazirmatn*.ttf"], 27)
    ar_font_lg = _find_font(["/usr/share/fonts/**/*Amiri*Bold*.ttf", "/usr/share/fonts/**/*Amiri*.ttf", "/usr/share/fonts/**/*Vazirmatn*Bold*.ttf"], 36)

    # ۱. کادر بالای صفحه: نام سوره و شماره آیه
    badge_text = _shape_rtl(f"📖 {surah_label}")
    b_box = draw.textbbox((0, 0), badge_text, font=fa_font_sm)
    bw = (b_box[2] - b_box[0]) + 48
    bh = 48
    bx = (W - bw) // 2
    by = 95
    draw.rounded_rectangle([bx, by, bx + bw, by + bh], radius=24, fill=(9, 19, 31, 185), outline=(212, 175, 55, 210), width=2)
    draw.text((W // 2, by + bh // 2), badge_text, font=fa_font_sm, fill=(243, 229, 171, 255), anchor="mm")

    # ۲. کادر شیشه‌ای مرکزی/پایینی برای متن آیه و ترجمه
    card_margin = 44
    card_w = W - (card_margin * 2)
    text_max_w = card_w - 56

    ar_lines = _wrap_rtl_lines(arabic_text, ar_font_lg, text_max_w, draw) if show_arabic else []
    fa_lines = _wrap_rtl_lines(persian_translation, fa_font_md, text_max_w, draw)

    ar_line_h = 56
    fa_line_h = 44
    padding_v = 32
    divider_h = 26 if (show_arabic and ar_lines) else 0

    total_h = padding_v * 2 + len(ar_lines) * ar_line_h + divider_h + len(fa_lines) * fa_line_h
    card_y = 740 if show_arabic else 860
    if card_y + total_h > H - 120:
        card_y = H - 120 - total_h

    draw.rounded_rectangle(
        [card_margin, card_y, card_margin + card_w, card_y + total_h],
        radius=26,
        fill=(9, 19, 31, 195),
        outline=(212, 175, 55, 220),
        width=2
    )

    cur_y = card_y + padding_v
    if show_arabic and ar_lines:
        for line in ar_lines:
            shaped_line = _shape_rtl(line)
            draw.text((W // 2, cur_y + ar_line_h // 2), shaped_line, font=ar_font_lg, fill=(243, 229, 171, 255), anchor="mm")
            cur_y += ar_line_h
        # خط جداکننده طلایی ظریف
        line_y = cur_y + divider_h // 2
        draw.line([(W // 2 - 110, line_y), (W // 2 + 110, line_y)], fill=(212, 175, 55, 160), width=2)
        cur_y += divider_h

    for line in fa_lines:
        shaped_line = _shape_rtl(line)
        draw.text((W // 2, cur_y + fa_line_h // 2), shaped_line, font=fa_font_md, fill=(255, 255, 255, 255), anchor="mm")
        cur_y += fa_line_h

    # ۳. امضای پیج در پایین ویدیو
    brand_font = ImageFont.load_default()
    draw.text((W // 2, H - 65), "@ayenegar.ai", font=fa_font_sm, fill=(212, 175, 55, 215), anchor="mm")

    return np.array(overlay)


def _make_ambient_pad(duration, fps=44100):
    """تولید نوای پس‌زمینه بسیار ملایم و عرفانی بدون وابستگی خارجی"""
    def make_frame(t):
        val = (
            0.45 * np.sin(2 * np.pi * 110.0 * t)
            + 0.30 * np.sin(2 * np.pi * 164.81 * t)
            + 0.25 * np.sin(2 * np.pi * 220.0 * t)
        ) * 0.016
        if isinstance(t, np.ndarray):
            return np.column_stack([val, val])
        return [val, val]

    return AudioClip(make_frame, duration=duration, fps=fps).audio_fadein(1.2).audio_fadeout(1.8)


def build_video(image_paths, narration_path, ayah_path, meta, output_path="final_reel.mp4"):
    """تدوین سینمایی: تلاوت قرآن + نریشن فارسی + کادر آیه و ترجمه + نوای پس‌زمینه"""
    narration_audio = AudioFileClip(narration_path)
    audio_segments = []
    recitation_duration = 0.0

    if ayah_path and os.path.exists(ayah_path):
        ayah_audio = AudioFileClip(ayah_path)
        if ayah_audio.duration > 24:
            ayah_audio = ayah_audio.subclip(0, 24).audio_fadeout(1.2)
        pause_clip = AudioClip(lambda t: [0.0, 0.0] if not isinstance(t, np.ndarray) else np.zeros((len(t), 2)), duration=0.6, fps=44100)
        audio_segments.extend([ayah_audio, pause_clip])
        recitation_duration = ayah_audio.duration + 0.6

    audio_segments.append(narration_audio)
    outro_pause = AudioClip(lambda t: [0.0, 0.0] if not isinstance(t, np.ndarray) else np.zeros((len(t), 2)), duration=0.7, fps=44100)
    audio_segments.append(outro_pause)

    voice_track = concatenate_audioclips(audio_segments)
    total_duration = voice_track.duration

    ambient_pad = _make_ambient_pad(total_duration)
    final_audio = CompositeAudioClip([voice_track, ambient_pad])

    # ساخت اسلایدهای متحرک
    duration_per_img = total_duration / len(image_paths)
    bg_clips = []
    for img in image_paths:
        clip = (
            ImageClip(img)
            .set_duration(duration_per_img)
            .resize(lambda t: 1 + 0.04 * t)
            .set_position("center")
        )
        bg_clips.append(clip)
    base_video = concatenate_videoclips(bg_clips, method="compose")

    layers = [base_video]
    surah_label = meta.get("surah_ayah_label", meta.get("topic", ""))
    arabic_text = meta.get("arabic_text", "")
    persian_trans = meta.get("persian_translation", "")

    if recitation_duration > 0:
        rec_overlay_arr = create_overlay_image(surah_label, arabic_text, persian_trans, show_arabic=True)
        rec_layer = ImageClip(rec_overlay_arr).set_start(0).set_duration(recitation_duration).crossfadeout(0.4)
        layers.append(rec_layer)

        nar_dur = max(0.5, total_duration - recitation_duration)
        nar_overlay_arr = create_overlay_image(surah_label, arabic_text, persian_trans, show_arabic=False)
        nar_layer = ImageClip(nar_overlay_arr).set_start(recitation_duration).set_duration(nar_dur).crossfadein(0.4)
        layers.append(nar_layer)
    else:
        full_overlay_arr = create_overlay_image(surah_label, arabic_text, persian_trans, show_arabic=True)
        layers.append(ImageClip(full_overlay_arr).set_start(0).set_duration(total_duration))

    final_video = CompositeVideoClip(layers, size=(720, 1280)).set_audio(final_audio)
    final_video.write_videofile(output_path, fps=24, codec="libx264", audio_codec="aac", logger=None)
    return output_path


def upload_to_supabase(file_path):
    file_name = f"ayenegar_{int(time.time())}.mp4"
    with open(file_path, "rb") as f:
        supabase.storage.from_("videos").upload(file_name, f, {"content-type": "video/mp4"})
    return supabase.storage.from_("videos").get_public_url(file_name)


def publish_via_make(video_url, caption, tracker):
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
        tracker.update(percent=10, stage="تحلیل آمار پست‌های قبلی و بررسی موضوعات...")
        analytics = fetch_instagram_analytics()
        past_topics = get_past_topics()

        data = generate_concept(analytics, past_topics, cfg, tracker)

        if cfg.get("custom_topic"):
            supabase.table("settings").update({"custom_topic": ""}).eq("id", 1).execute()

        surah_num = int(data.get("surah_number", 13))
        ayah_num = int(data.get("ayah_number", 28))

        tracker.update(
            percent=30,
            topic=data["topic"],
            stage=f"دریافت صوت تلاوت قرآن ({data.get('surah_ayah_label', '')})..."
        )
        ayah_audio_path, verified_arabic = fetch_quran_recitation(
            surah_num, ayah_num, data.get("arabic_text", ""), tracker
        )
        data["arabic_text"] = verified_arabic

        tracker.update(
            percent=40,
            stage="تولید صدای نریشن فارسی با اعراب‌گذاری..."
        )
        narration_for_tts = data.get("narration_vocalized") or data.get("narration_clean", "")
        narration_display = data.get("narration_clean") or narration_for_tts

        asyncio.run(generate_voice(
            narration_for_tts,
            cfg.get("voice_id", "fa-IR-FaridNeural"),
            cfg.get("voice_rate", "-10%")
        ))

        images = download_images(data["image_prompts"], tracker)

        tracker.update(percent=78, stage="تدوین سینمایی، ترکیب تلاوت قرآن و درج متن آیه...")
        video_path = build_video(images, "voice.mp3", ayah_audio_path, data)

        tracker.update(percent=88, stage="آپلود فایل ویدیو در فضای ابری (Supabase)...")
        video_url = upload_to_supabase(video_path)

        tracker.update(percent=95, stage="انتشار خودکار ریلز در اینستاگرام (@ayenegar.ai)...")
        full_caption = f"{data['caption']}\n\n{cfg.get('extra_hashtags', '')}".strip()
        post_url = publish_via_make(video_url, full_caption, tracker)

        supabase.table("posts").insert({
            "topic": data["topic"],
            "script": narration_display,
            "caption": full_caption,
            "video_url": video_url,
            "status": "published"
        }).execute()

        tracker.complete(data["topic"], narration_display, video_url, post_url, cfg)

    except Exception as e:
        tracker.fail(e)
        raise


if __name__ == "__main__":
    main()
