"""روی GitHub Actions اجرا می‌شود: فایل را از تلگرام می‌گیرد و در Release آپلود می‌کند."""
import asyncio
import math
import os
import re
import sys
import time

import requests
from telethon import TelegramClient, types
from telethon.sessions import StringSession

API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]
BOT_TOKEN = os.environ["BOT_TOKEN"]
GITHUB_TOKEN = os.environ["GITHUB_TOKEN"]
REPO = os.environ["GITHUB_REPOSITORY"]
TAG = os.getenv("RELEASE_TAG", "uploads")

FILE_NAME = os.environ["IN_FILE_NAME"]
SIZE = int(os.environ["IN_SIZE"])
DOC_ID = int(os.environ["IN_DOC_ID"])
ACCESS_HASH = int(os.environ["IN_ACCESS_HASH"])
FILE_REF = bytes.fromhex(os.environ["IN_FILE_REF"])
DC_ID = int(os.environ["IN_DC_ID"])
USER_ID = int(os.environ["IN_USER_ID"])
USER_HASH = int(os.environ["IN_USER_HASH"])
STATUS_ID = int(os.environ["IN_STATUS_ID"])

# هر فایل در Release باید کمتر از ۲ گیبیبایت باشد
PART_SIZE = 2_000_000_000
WORKDIR = "work"

GH = {
    "Authorization": f"Bearer {GITHUB_TOKEN}",
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
}


def safe_name(name: str) -> str:
    stem, ext = os.path.splitext(name)
    stem = re.sub(r"[^A-Za-z0-9._-]", "_", stem).strip("._") or "file"
    ext = re.sub(r"[^A-Za-z0-9.]", "", ext)
    return stem + ext


def fmt_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024


def get_release_id() -> int:
    base = f"https://api.github.com/repos/{REPO}/releases"
    for _ in range(3):
        r = requests.get(f"{base}/tags/{TAG}", headers=GH, timeout=60)
        if r.status_code == 200:
            return r.json()["id"]
        if r.status_code == 404:
            r = requests.post(
                base,
                headers=GH,
                json={"tag_name": TAG, "name": "Uploads", "body": "Files uploaded by Telegram bot"},
                timeout=60,
            )
            if r.status_code == 201:
                return r.json()["id"]
            # اگر هم‌زمان یک job دیگر ساخته باشد، دوباره می‌خوانیم
            time.sleep(2)
            continue
        raise RuntimeError(f"GitHub release {r.status_code}: {r.text[:300]}")
    raise RuntimeError("ساخت Release ناموفق بود")


def upload_asset(release_id: int, path: str, asset_name: str) -> str:
    url = f"https://uploads.github.com/repos/{REPO}/releases/{release_id}/assets"
    last_err = None
    for _ in range(3):
        try:
            with open(path, "rb") as fh:
                r = requests.post(
                    url,
                    params={"name": asset_name},
                    headers={**GH, "Content-Type": "application/octet-stream"},
                    data=fh,
                    timeout=(30, 7200),
                )
            if r.status_code == 201:
                return r.json()["browser_download_url"]
            last_err = f"GitHub {r.status_code}: {r.text[:300]}"
            if r.status_code in (401, 403, 404, 422):
                break
        except requests.RequestException as e:
            last_err = str(e)
        time.sleep(3)
    raise RuntimeError(last_err)


def write_part(src, dst_path: str, limit: int):
    written = 0
    with open(dst_path, "wb") as dst:
        while written < limit:
            chunk = src.read(min(8 * 1024 * 1024, limit - written))
            if not chunk:
                break
            dst.write(chunk)
            written += len(chunk)


async def main():
    client = TelegramClient(StringSession(), API_ID, API_HASH, receive_updates=False)
    await client.start(bot_token=BOT_TOKEN)
    peer = types.InputPeerUser(user_id=USER_ID, access_hash=USER_HASH)

    async def say(text):
        try:
            await client.edit_message(peer, STATUS_ID, text, link_preview=False)
        except Exception as e:
            print("edit failed:", e, file=sys.stderr)

    try:
        os.makedirs(WORKDIR, exist_ok=True)
        path = os.path.join(WORKDIR, safe_name(FILE_NAME))
        asset_name = f"{int(time.time())}_{safe_name(FILE_NAME)}"

        last = [0.0]

        async def progress(cur, total):
            now = time.time()
            if now - last[0] < 10:
                return
            last[0] = now
            await say(f"⬇️ دریافت از تلگرام روی گیت‌هاب: {cur * 100 // total}% ({fmt_size(cur)} / {fmt_size(total)})")

        await say("⬇️ شروع دریافت از تلگرام...")
        loc = types.InputDocumentFileLocation(
            id=DOC_ID, access_hash=ACCESS_HASH, file_reference=FILE_REF, thumb_size=""
        )
        await client.download_file(loc, file=path, file_size=SIZE, dc_id=DC_ID, progress_callback=progress)

        size = os.path.getsize(path)
        release_id = await asyncio.to_thread(get_release_id)
        links = []

        if size <= PART_SIZE:
            await say(f"⬆️ در حال آپلود در Release ({fmt_size(size)})...")
            links.append(await asyncio.to_thread(upload_asset, release_id, path, asset_name))
        else:
            n = math.ceil(size / PART_SIZE)
            with open(path, "rb") as src:
                for i in range(1, n + 1):
                    await say(f"⬆️ آپلود بخش {i} از {n}...")
                    part_path = f"{path}.{i:03d}"
                    await asyncio.to_thread(write_part, src, part_path, PART_SIZE)
                    try:
                        links.append(
                            await asyncio.to_thread(upload_asset, release_id, part_path, f"{asset_name}.{i:03d}")
                        )
                    finally:
                        os.remove(part_path)

        if len(links) == 1:
            text = f"✅ آپلود شد:\n{links[0]}"
        else:
            listing = "\n".join(f"{i}. {u}" for i, u in enumerate(links, 1))
            text = (
                f"✅ فایل ({fmt_size(size)}) به {len(links)} بخش تقسیم شد:\n{listing}\n\n"
                "چسباندن بخش‌ها:\n"
                "• ویندوز: با 7-Zip روی بخش .001 راست‌کلیک ← 7-Zip ← Combine files\n"
                "  یا در CMD: copy /b فایل.001+فایل.002 خروجی\n"
                "• لینوکس/مک: cat فایل.0* > خروجی"
            )
        await say(text)
    except Exception as e:
        await say(f"❌ خطا: {e}")
        raise SystemExit(1)
    finally:
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
