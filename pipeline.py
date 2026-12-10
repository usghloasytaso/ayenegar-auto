import os
import io
import json
import time
import asyncio
import urllib.parse
import requests
import edge_tts
from PIL import Image
from google import genai
from supabase import create_client
from moviepy.editor import ImageClip, AudioFileClip, concatenate_videoclips

# خواندن متغیرهای محیطی
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_KEY = os.environ["SUPABASE_KEY"]
MAKE_PUBLISH_WEBHOOK_URL = os.environ["MAKE_PUBLISH_WEBHOOK_URL"]
MAKE_ANALYTICS_WEBHOOK_URL = os.environ["MAKE_ANALYTICS_WEBHOOK_URL"]
TG_BOT_TOKEN = os.environ["TG_BOT_TOKEN"]
TG_CHAT_ID = os.environ["TG_CHAT_ID"]

supabase = create_client(SUPABASE_URL, SUPABASE_KEY)
client = genai.Client(api_key=GEMINI_API_KEY)


def send_telegram(msg):
    url = f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage"
    try:
        requests.post(url, json={"chat_id": TG_CHAT_ID, "text": msg}, timeout=15)
    except Exception as e:
        print("Telegram error:", e)


def fetch_instagram_analytics():
    """دریافت آمار لایک و کامنت ۵ پست آخر از Make.com"""
    try:
        r = requests.get(MAKE_ANALYTICS_WEBHOOK_URL, timeout=30)
        if r.status_code == 200 and r.text.strip():
            return r.text.strip()
    except Exception as e:
        print("Analytics fetch error:", e)
    return "هنوز آمار قبلی ثبت نشده است."


def get_past_topics():
    """گرفتن لیست موضوعات قبلی از سوپابیس برای جلوگیری از تکرار"""
    res = supabase.table("posts").select("topic").order("created_at", desc=True).limit(15).execute()
    topics = [row["topic"] for row in res.data if row.get("topic")]
    return "، ".join(topics) if topics else "ندارد"


def generate_concept(analytics_text, past_topics):
    """انتخاب موضوع جدید قرآنی و تولید سناریو با Gemini"""
    prompt = f"""
    تو مدیر محتوا و کارگردان هنری پیج اینستاگرام «آیه‌نگار (@ayenegar.ai)» هستی که مفاهیم، قصص و شگفتی‌های قرآن کریم را به صورت ویدیوهای سینمایی با هوش مصنوعی به تصویر می‌کشد.

    آمار تعامل پست‌های اخیر پیج (لایک و کامنت):
    {analytics_text}

    موضوعاتی که قبلاً کار شده‌اند (نباید تکراری باشند):
    {past_topics}

    بر اساس واکنش مخاطبان در پست‌های قبلی، یک موضوع جدید، عمیق و بسیار جذاب از قرآن انتخاب کن (شامل نام سوره و شماره آیه).
    نکته مهم برای پرامپت‌های تصویر: به هیچ وجه چهره پیامبران یا شخصیت‌های مقدس را توصیف نکن؛ تمرکز را روی طبیعت باشکوه، نور الهی، کهکشان‌ها، معماری باستانی، دریاها و نشانه‌های خلقت بگذار.

    خروجی را دقیقاً به صورت JSON با ساختار زیر تولید کن:
    {{
      "topic": "عنوان کوتاه موضوع + نام سوره و آیه",
      "narration": "متن نریشن فارسی بسیار ادبی، آرامش‌بخش و تاثیرگذار (بین ۴۵ تا ۶۰ کلمه، مناسب ویدیوی ۳۰ ثانیه‌ای)",
      "caption": "کپشن آماده انتشار شامل: 1) نام سوره و آیه با ایموجی 📖 2) متن عربی آیه و ترجمه روان 3) دو جمله کوتاه درباره پیام آیه 4) یک سوال برای افزایش کامنت مخاطبان 💬 5) دعوت به فالو کردن @ayenegar.ai 6) هشتگ‌های مرتبط مثل #آیه‌نگار #قرآن #تدبر_در_قرآن #هوش_مصنوعی",
      "image_prompts": [
        "Cinematic vertical 9:16 scene 1 in English, hyper-realistic, volumetric golden light, deep emerald and midnight blue atmosphere, 8k, no text, no watermark",
        "Cinematic vertical 9:16 scene 2 in English, hyper-realistic, volumetric golden light, epic scale, 8k, no text, no watermark",
        "Cinematic vertical 9:16 scene 3 in English, hyper-realistic, volumetric golden light, spiritual and peaceful mood, 8k, no text, no watermark",
        "Cinematic vertical 9:16 scene 4 in English, hyper-realistic, volumetric golden light, breathtaking divine nature, 8k, no text, no watermark"
      ]
    }}
    """
    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
        config={"response_mime_type": "application/json"}
    )
    return json.loads(response.text)


async def generate_voice(text, output_path="voice.mp3"):
    """تولید صدای نریشن فارسی با Edge-TTS"""
    communicate = edge_tts.Communicate(text, "fa-IR-FaridNeural", rate="-6%")
    await communicate.save(output_path)


def download_images(prompts):
    """تولید و دانلود ۴ تصویر سینمایی از Pollinations با مدل Flux"""
    paths = []
    for i, p in enumerate(prompts):
        encoded = urllib.parse.quote(p)
        seed = int(time.time()) + i * 17
        url = f"https://image.pollinations.ai/prompt/{encoded}?width=720&height=1280&model=flux&seed={seed}&nologo=true"
        for attempt in range(3):
            try:
                r = requests.get(url, timeout=90)
                r.raise_for_status()
                img = Image.open(io.BytesIO(r.content)).convert("RGB")
                path = f"scene_{i}.jpg"
                img.save(path, "JPEG", quality=95)
                paths.append(path)
                break
            except Exception as e:
                print(f"Retry {attempt+1} for image {i}: {e}")
                time.sleep(5)
        else:
            raise RuntimeError(f"Failed to download image {i}")
    return paths


def build_video(image_paths, audio_path, output_path="final_reel.mp4"):
    """تدوین ویدیو عمودی با افکت زوم نرم سینمایی"""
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
    """آپلود ویدیو در سوپابیس برای دریافت لینک مستقیم"""
    file_name = f"ayenegar_{int(time.time())}.mp4"
    with open(file_path, "rb") as f:
        supabase.storage.from_("videos").upload(file_name, f, {"content-type": "video/mp4"})
    return supabase.storage.from_("videos").get_public_url(file_name)


def publish_via_make(video_url, caption):
    """ارسال لینک ویدیو و کپشن به Make.com برای انتشار در اینستاگرام"""
    res = requests.post(
        MAKE_PUBLISH_WEBHOOK_URL,
        json={"video_url": video_url, "caption": caption},
        timeout=60
    )
    res.raise_for_status()


def main():
    send_telegram("🕌 آیه‌نگار: شروع چرخه تحلیل پیج و ساخت ریلز جدید...")
    analytics = fetch_instagram_analytics()
    past_topics = get_past_topics()

    data = generate_concept(analytics, past_topics)
    send_telegram(f"✍️ موضوع انتخاب شد:\n📌 {data['topic']}")

    asyncio.run(generate_voice(data["narration"]))
    images = download_images(data["image_prompts"])
    video_path = build_video(images, "voice.mp3")
    video_url = upload_to_supabase(video_path)

    publish_via_make(video_url, data["caption"])

    supabase.table("posts").insert({
        "topic": data["topic"],
        "script": data["narration"],
        "caption": data["caption"],
        "video_url": video_url,
        "status": "published"
    }).execute()

    send_telegram(
        f"✅ ریلز جدید آیه‌نگار در اینستاگرام منتشر شد!\n\n"
        f"📌 موضوع: {data['topic']}\n"
        f"🎬 لینک دانلود ویدیو:\n{video_url}"
    )


if __name__ == "__main__":
    main()
