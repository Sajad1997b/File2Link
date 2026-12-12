"""ربات سبک: فایل را دانلود نمی‌کند، فقط به GitHub Actions می‌گوید از تلگرام بگیرد و آپلود کند."""
import asyncio
import os
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv
from telethon import TelegramClient, events

load_dotenv()

API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]
BOT_TOKEN = os.environ["BOT_TOKEN"]
GITHUB_TOKEN = os.environ["GITHUB_TOKEN"]  # نیاز به دسترسی Actions: Read and write
GITHUB_REPO = os.environ["GITHUB_REPO"]  # مثال: myuser/my-files
GITHUB_BRANCH = os.getenv("GITHUB_BRANCH", "main")
WORKFLOW_FILE = os.getenv("WORKFLOW_FILE", "upload.yml")
PROXY = os.getenv("PROXY") or None  # مثال: socks5://127.0.0.1:1080
ALLOWED_USERS = {int(x) for x in os.getenv("ALLOWED_USERS", "").split(",") if x.strip()}

tg_proxy = None
req_proxies = None
if PROXY:
    u = urlparse(PROXY)
    tg_proxy = (u.scheme.replace("socks5h", "socks5"), u.hostname, u.port)
    req_proxies = {"http": PROXY, "https": PROXY}

GH_HEADERS = {
    "Authorization": f"Bearer {GITHUB_TOKEN}",
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
}

client = TelegramClient("bot_session", API_ID, API_HASH, proxy=tg_proxy)


def dispatch(inputs: dict) -> requests.Response:
    url = f"https://api.github.com/repos/{GITHUB_REPO}/actions/workflows/{WORKFLOW_FILE}/dispatches"
    return requests.post(
        url,
        headers=GH_HEADERS,
        json={"ref": GITHUB_BRANCH, "inputs": {k: str(v) for k, v in inputs.items()}},
        proxies=req_proxies,
        timeout=60,
    )


@client.on(events.NewMessage(incoming=True, func=lambda e: e.is_private))
async def on_message(event):
    if (event.raw_text or "").startswith("/start"):
        await event.reply(f"سلام! فایل بفرست تا لینک مستقیم بدم.\nآیدی عددی تو: {event.sender_id}")
        return
    if ALLOWED_USERS and event.sender_id not in ALLOWED_USERS:
        return

    doc = event.message.document
    if not doc:
        if event.photo:
            await event.reply("عکس را به‌صورت فایل (Send as File) بفرست.")
        return

    name = event.file.name or f"file_{event.id}{event.file.ext or ''}"
    status = await event.reply("⏳ در حال ارسال درخواست به گیت‌هاب...")
    peer = await event.get_input_chat()

    inputs = {
        "file_name": name,
        "size": doc.size,
        "doc_id": doc.id,
        "access_hash": doc.access_hash,
        "file_ref": doc.file_reference.hex(),
        "dc_id": doc.dc_id,
        "user_id": peer.user_id,
        "user_hash": peer.access_hash,
        "status_id": status.id,
    }
    try:
        r = await asyncio.to_thread(dispatch, inputs)
    except requests.RequestException as e:
        await status.edit(f"❌ اتصال به گیت‌هاب ناموفق بود: {e}")
        return

    if r.status_code == 204:
        await status.edit(
            "📨 درخواست به گیت‌هاب رسید.\n"
            "ماشین گیت‌هاب بعد از چند ثانیه شروع می‌کند و همین پیام را با پیشرفت و لینک به‌روز می‌کند."
        )
    else:
        await status.edit(f"❌ گیت‌هاب درخواست را نپذیرفت ({r.status_code}):\n{r.text[:300]}")


if __name__ == "__main__":
    client.start(bot_token=BOT_TOKEN)
    print("Bot is running...")
    client.run_until_disconnected()
