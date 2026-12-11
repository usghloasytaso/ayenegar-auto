import os
import requests
from supabase import create_client

SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_KEY = os.environ["SUPABASE_KEY"]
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


def trigger_colab_webhook():
    pending = (
        supabase.table("story_jobs")
        .select("id,topic")
        .eq("status", "pending_gpu")
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    )
    if not pending.data:
        print("No pending GPU story jobs found.", flush=True)
        return

    job = pending.data[0]
    cfg_res = supabase.table("system_settings").select("colab_webhook_url").eq("id", 1).limit(1).execute()
    webhook_url = (cfg_res.data[0].get("colab_webhook_url") or "").strip() if cfg_res.data else ""

    if not webhook_url.startswith("http"):
        notify_admins(
            "⚠️ <b>سرور گرافیکی (Colab) هنوز روشن نشده است!</b>\n\n"
            f"سفارش «<b>{job['topic']}</b>» در صف آماده است. لطفاً یک بار نوت‌بوک <code>Story-GPU-Engine.ipynb</code> را در Google Colab اجرا (Run) کنید تا وب‌هوک آن فعال شود."
        )
        return

    try:
        r = requests.post(
            f"{webhook_url}/trigger",
            headers={"x-auth": TG_BOT_TOKEN},
            timeout=20,
        )
        r.raise_for_status()
        print(f"Successfully triggered Colab webhook at {webhook_url}", flush=True)
    except Exception as e:
        print(f"Colab webhook unreachable: {e}", flush=True)
        notify_admins(
            "⚠️ <b>ارتباط با وب‌هوک Google Colab برقرار نشد!</b>\n\n"
            "احتمالاً نشست قبلی Colab بسته شده است. کافی است نوت‌بوک <code>Story-GPU-Engine.ipynb</code> را در Colab دوباره Run کنید تا لینک جدید خودکار ثبت و سفارش پردازش شود."
        )


if __name__ == "__main__":
    trigger_colab_webhook()
