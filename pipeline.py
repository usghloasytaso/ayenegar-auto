import os
import io
import json
import time
import asyncio
import urllib.parse
import requests
import edge_tts
from PIL import Image, ImageOps
from google import genai
from supabase import create_client
from huggingface_hub import InferenceClient
from moviepy.editor import ImageClip, AudioFileClip, concatenate_videoclips

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_KEY = os.environ["SUPABASE_KEY"]
MAKE_PUBLISH_WEBHOOK_URL = os.environ["MAKE_PUBLISH_WEBHOOK_URL"]
MAKE_ANALYTICS_WEBHOOK_URL = os.environ["MAKE_ANALYTICS_WEBHOOK_URL"]
TG_BOT_TOKEN = os.environ["TG_BOT_TOKEN"]
TG_CHAT_ID = os.environ["TG_CHAT_ID"]
HF_TOKEN = os.environ.get("HF_TOKEN", "")

supabase = create_client(SUPABASE_URL, SUPABASE_KEY)
client = genai.Client(api_key=GEMINI_API_KEY)

STYLE_PROMPTS = {
    "cinematic_gold": "hyper-realistic, volumetric golden divine light, deep emerald and midnight blue atmosphere, 8k, no text",
    "cosmic_epic": "epic cosmic scale, glowing nebulae, stars and divine light rays, ultra detailed cinematic, 8k, no text",
    "heavenly_nature": "breathtaking serene paradise nature, crystal rivers, lush valleys, soft morning sunbeams, 8k, no text",
    "islamic_art": "majestic ancient Islamic architecture, sacred geometry, golden lanterns, warm spiritual atmosphere, 8k, no text"
}


def send_telegram(msg):
    url = f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage"
    try:
        requests.post(url, json={"chat_id": TG_CHAT_ID, "text": msg}, timeout=15)
    except Exception as e:
        print("Telegram error:", e)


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


def generate_concept(analytics_text, past_topics, cfg):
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
    response = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
        config={"response_mime_type": "application/json"}
    )
    data = json.loads(response.text)
    data["image_prompts"] = data["image_prompts"][:scene_count]
    return data


async def generate_voice(text, voice_id, voice_rate, output_path="voice.mp3"):
    communicate = edge_tts.Communicate(text, voice_id, rate=voice_rate)
    await communicate.save(output_path)


def download_images(prompts):
    paths = []
    hf_client = InferenceClient(token=HF_TOKEN) if HF_TOKEN else None

    for i, p in enumerate(prompts):
        path = f"scene_{i}.jpg"
        saved = False

        # تولید تصویر با سهمیه رایگان Hugging Face (مدل FLUX.1-schnell)
        if hf_client:
            for attempt in range(3):
                try:
                    img = hf_client.text_to_image(
                        p,
                        model="black-forest-labs/FLUX.1-schnell"
                    )
                    img = ImageOps.fit(img.convert("RGB"), (720, 1280), Image.Resampling.LANCZOS)
                    img.save(path, "JPEG", quality=95)
                    paths.append(path)
                    saved = True
                    break
                except Exception as e:
                    print(f"HF retry {attempt+1} for image {i}: {e}")
                    time.sleep(5)

        # روش پشتیبان (Pollinations با مدل سبک‌تر)
        if not saved:
            encoded = urllib.parse.quote(p)
            seed = int(time.time()) + i * 19
            url = f"https://image.pollinations.ai/prompt/{encoded}?width=720&height=1280&model=turbo&seed={seed}&nologo=true"
            headers = {"User-Agent": "Mozilla/5.0"}
            for attempt in range(3):
                try:
                    r = requests.get(url, headers=headers, timeout=90)
                    r.raise_for_status()
                    img = Image.open(io.BytesIO(r.content)).convert("RGB")
                    img.save(path, "JPEG", quality=95)
                    paths.append(path)
                    saved = True
                    break
                except Exception as e:
                    print(f"Pollinations retry {attempt+1} for image {i}: {e}")
                    time.sleep(6)

        if not saved:
            raise RuntimeError(f"Failed to download image {i}")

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


def publish_via_make(video_url, caption):
    res = requests.post(
        MAKE_PUBLISH_WEBHOOK_URL,
        json={"video_url": video_url, "caption": caption},
        timeout=60
    )
    res.raise_for_status()


def main():
    cfg = load_settings()
    event_name = os.environ.get("GITHUB_EVENT_NAME", "workflow_dispatch")

    if event_name == "schedule" and not cfg.get("auto_enabled", True):
        print("Auto schedule is paused from Telegram settings.")
        return

    send_telegram("🕌 آیه‌نگار: شروع چرخه تحلیل پیج و ساخت ریلز جدید...")
    analytics = fetch_instagram_analytics()
    past_topics = get_past_topics()

    data = generate_concept(analytics, past_topics, cfg)

    if cfg.get("custom_topic"):
        supabase.table("settings").update({"custom_topic": ""}).eq("id", 1).execute()

    send_telegram(f"✍️ موضوع انتخاب شد:\n📌 {data['topic']}")

    asyncio.run(generate_voice(
        data["narration"],
        cfg.get("voice_id", "fa-IR-FaridNeural"),
        cfg.get("voice_rate", "-6%")
    ))
    images = download_images(data["image_prompts"])
    video_path = build_video(images, "voice.mp3")
    video_url = upload_to_supabase(video_path)

    full_caption = f"{data['caption']}\n\n{cfg.get('extra_hashtags', '')}".strip()
    publish_via_make(video_url, full_caption)

    supabase.table("posts").insert({
        "topic": data["topic"],
        "script": data["narration"],
        "caption": full_caption,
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
