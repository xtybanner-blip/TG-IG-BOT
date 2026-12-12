import asyncio
import logging
import os
import subprocess
import sys
import tempfile
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

import aiohttp
from playwright.async_api import (
    Browser,
    BrowserContext,
    Error as PlaywrightError,
    Page,
    Playwright,
    async_playwright,
)
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# ==============================================================================
# 𝗦𝗠𝗪🚩 CONFIGURATION (nex9m CONTROLLER + STRICT ENGLISH UI + FULL AUDIO)
# ==============================================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "9288421952:AAH_2XoFSY7c60cNbZkXl7iqk0igt09TSEc").strip()
REQUIRED_PASSWORD = os.getenv("BOT_PASSWORD", "SMW295").strip()
JIOSAAVN_API_BASE = os.getenv("JIOSAAVN_API_BASE", "https://saavn.dev/api/search/songs").strip()

# Designated Instagram controller handle
IG_CONTROLLER_USERNAME = os.getenv("IG_CONTROLLER_USERNAME", "nex9m").strip().lstrip("@").lower()

DEFAULT_SESSION_ID = os.getenv(
    "IG_SESSION_ID",
    urllib.parse.unquote("80432858587%3AVJcagoWWLAEMML%3A28%3AAYkrKG0WrAeGg1VUUqPsASCK48oKHTRUB2wTl5yQLA"),
).strip()

BRAND_MARK = "𝗦𝗠𝗪🚩"
APP_VERSION = "4.0.0-NEX9M-CLEAN-FULL"

INSTAGRAM_BASE_URL = "https://www.instagram.com/"
INBOX_URL = "https://www.instagram.com/direct/inbox/"

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/122.0.0.0 Safari/537.36"
)

DEFAULT_BROWSER_ARGS: List[str] = [
    "--no-sandbox",
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--use-fake-ui-for-media-stream",
    "--autoplay-policy=no-user-gesture-required",
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("SMW-IG-CALL")


@dataclass
class GCEntry:
    gc_id: str
    name: str
    url: str
    is_admin: bool = False


@dataclass
class BotState:
    session_id: str = DEFAULT_SESSION_ID
    controller_ig: str = IG_CONTROLLER_USERNAME
    connected: bool = False
    in_call: bool = False
    gcs: List[GCEntry] = field(default_factory=list)
    active_gc: Optional[GCEntry] = None

    # Full-length audio playback state (no cutting)
    audio_proc: Optional[asyncio.subprocess.Process] = None
    current_source: Optional[str] = None
    current_label: str = "None"
    current_boost: float = 2.2
    is_stopped: bool = False
    temp_files: List[str] = field(default_factory=list)

    # Browser & GC listener
    pw: Optional[Playwright] = None
    browser: Optional[Browser] = None
    context: Optional[BrowserContext] = None
    page: Optional[Page] = None
    listener_task: Optional[asyncio.Task] = None
    seen_events: Set[str] = field(default_factory=set)
    notified_chats: Set[int] = field(default_factory=set)


STATE = BotState()


# ==============================================================================
# TELEGRAM KEYBOARDS (𝗦𝗠𝗪🚩)
# ==============================================================================


def control_keyboard() -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    for idx, gc in enumerate(STATE.gcs):
        active_mark = "✅ " if (STATE.active_gc and STATE.active_gc.gc_id == gc.gc_id) else ""
        admin_mark = "👑" if gc.is_admin else "🔒"
        rows.append(
            [InlineKeyboardButton(f"{BRAND_MARK} {active_mark}{admin_mark} {gc.name[:28]}", callback_data=f"gc:sel:{idx}")]
        )

    rows.append(
        [
            InlineKeyboardButton(f"{BRAND_MARK} Call GC 📞", callback_data="act:call"),
            InlineKeyboardButton(f"{BRAND_MARK} Ping 🏓", callback_data="act:ping"),
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(f"{BRAND_MARK} Stop ⏹️", callback_data="act:stop"),
            InlineKeyboardButton(f"{BRAND_MARK} Replay Full 🔄", callback_data="act:replay"),
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(f"{BRAND_MARK} Refresh GCs 🔄", callback_data="gc:refresh"),
            InlineKeyboardButton(f"{BRAND_MARK} Status 📊", callback_data="act:status"),
        ]
    )
    return InlineKeyboardMarkup(rows)


# ==============================================================================
# JIOSAAVN SEARCH & FULL-LENGTH CLEAR AUDIO ENGINE
# ==============================================================================


async def search_jiosaavn_song(query: str) -> Optional[Dict[str, str]]:
    params = {"query": query, "limit": 3}
    async with aiohttp.ClientSession() as client:
        async with client.get(JIOSAAVN_API_BASE, params=params, timeout=15) as resp:
            if resp.status != 200:
                return None
            data = await resp.json()

    results = (
        data.get("data", {}).get("results")
        if isinstance(data.get("data"), dict)
        else data.get("results")
    )
    if not results or not isinstance(results, list):
        return None

    for item in results:
        if not isinstance(item, dict):
            continue
        title = item.get("name") or item.get("title") or query
        stream_url: Optional[str] = None

        dl_urls = item.get("downloadUrl")
        if isinstance(dl_urls, list) and dl_urls:
            best = dl_urls[-1]
            if isinstance(best, dict):
                stream_url = best.get("url") or best.get("link")
            elif isinstance(best, str):
                stream_url = best

        if not stream_url:
            stream_url = item.get("media_url") or item.get("url")

        if stream_url:
            return {"title": str(title), "url": str(stream_url)}

    return None


async def stop_audio_stream() -> None:
    if STATE.audio_proc and STATE.audio_proc.returncode is None:
        try:
            STATE.audio_proc.terminate()
            await asyncio.wait_for(STATE.audio_proc.wait(), timeout=3)
        except Exception:
            try:
                STATE.audio_proc.kill()
            except Exception:
                pass
    STATE.audio_proc = None
    STATE.is_stopped = True


async def stream_full_clear_audio(source_input: str, label: str, boost: float = 2.2) -> None:
    """Streams the entire track from start to finish with clean, loud voice/audio filtering."""
    await stop_audio_stream()

    STATE.current_source = source_input
    STATE.current_label = label
    STATE.current_boost = boost
    STATE.is_stopped = False

    # Clean, non-clipping loudness & clarity chain streamed at 48kHz stereo into PulseAudio
    audio_filter = (
        f"highpass=f=60,lowpass=f=15000,volume={boost},"
        f"acompressor=threshold=-16dB:ratio=3:attack=10:release=150,dynaudnorm=f=150:g=7"
    )

    cmd = [
        "ffmpeg",
        "-loglevel",
        "error",
        "-re",
        "-i",
        source_input,
        "-af",
        audio_filter,
        "-ar",
        "48000",
        "-ac",
        "2",
        "-f",
        "pulse",
        "default",
    ]

    STATE.audio_proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


async def replay_full_current_audio() -> str:
    if not STATE.current_source:
        raise RuntimeError("No audio track loaded to replay.")
    await stream_full_clear_audio(STATE.current_source, STATE.current_label, boost=STATE.current_boost)
    return f"Replaying full track from start: {STATE.current_label}"


# ==============================================================================
# INSTAGRAM GC CONNECTION, ADMIN CHECK & nex9m COMMAND LISTENER
# ==============================================================================


async def send_gc_message(page: Page, text: str) -> bool:
    selectors = [
        'div[role="textbox"][contenteditable="true"]',
        'div[role="textbox"]',
        'textarea[placeholder*="Message"]',
    ]
    for sel in selectors:
        loc = page.locator(sel).last
        if await loc.count() > 0:
            try:
                await loc.click(timeout=4000)
                await loc.fill(text)
                await page.keyboard.press("Enter")
                return True
            except PlaywrightError:
                continue
    return False


async def discover_gcs(page: Page) -> List[GCEntry]:
    await page.goto(INBOX_URL, wait_until="domcontentloaded", timeout=60000)
    await asyncio.sleep(3.0)

    raw_items: List[Dict[str, str]] = await page.evaluate(
        """
        () => {
            const anchors = Array.from(document.querySelectorAll('a[href*="/direct/t/"]'));
            const seen = new Set();
            const out = [];
            for (const a of anchors) {
                const href = a.getAttribute('href') || '';
                const m = href.match(/\\/direct\\/t\\/(\\d+)/);
                if (!m) continue;
                const gcId = m[1];
                if (seen.has(gcId)) continue;
                seen.add(gcId);
                const rawText = (a.innerText || '').trim();
                const lines = rawText.split('\\n').map(s => s.trim()).filter(Boolean);
                const title = lines[0] || `GC ${gcId}`;
                const fullUrl = href.startsWith('http') ? href : `https://www.instagram.com${href}`;
                out.push({ gc_id: gcId, name: title, url: fullUrl, context_text: rawText });
            }
            return out;
        }
        """
    )

    gcs: List[GCEntry] = []
    for item in raw_items:
        gc_id = item["gc_id"]
        name = item["name"]
        url = item["url"]
        is_admin = "admin" in (item.get("context_text") or "").lower()

        if not is_admin:
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=45000)
                await asyncio.sleep(1.5)
                body_low = (await page.locator("body").inner_text(timeout=3000) or "").lower()
                if "admin" in body_low or "group settings" in body_low:
                    is_admin = True
            except Exception:
                pass

        gcs.append(GCEntry(gc_id=gc_id, name=name, url=url, is_admin=is_admin))

    return gcs


async def switch_to_gc(gc: GCEntry, announce: bool = True) -> None:
    if not STATE.page:
        raise RuntimeError("Browser page is not ready.")
    if not gc.is_admin:
        raise RuntimeError(f"Bot is restricted to admin GCs only. `{gc.name}` does not have admin access.")

    await STATE.page.goto(gc.url, wait_until="domcontentloaded", timeout=60000)
    await asyncio.sleep(2.5)
    STATE.active_gc = gc
    STATE.in_call = False

    if announce:
        await send_gc_message(
            STATE.page,
            f"{BRAND_MARK} Bot has been successfully started and connected via Session ID! Active GC: {gc.name} | Controller: @{STATE.controller_ig}",
        )


async def trigger_call_in_gc() -> str:
    if not STATE.connected or not STATE.page or not STATE.active_gc:
        raise RuntimeError("No active admin GC connected.")
    if not STATE.active_gc.is_admin:
        raise RuntimeError("Active GC does not have admin permission.")

    call_selectors = [
        'div[role="button"][aria-label*="Audio call"]',
        'div[role="button"][aria-label*="Voice call"]',
        'button[aria-label*="Audio call"]',
        'button[aria-label*="Voice call"]',
        'svg[aria-label*="Audio call"]',
        'svg[aria-label*="Voice call"]',
    ]
    for sel in call_selectors:
        loc = STATE.page.locator(sel).first
        if await loc.count() > 0:
            try:
                await loc.click(timeout=5000)
                STATE.in_call = True
                return f"Call started in `{STATE.active_gc.name}`. Answer from your other account."
            except PlaywrightError:
                continue

    raise RuntimeError("Call button not found in active GC.")


def build_ping_text() -> str:
    audio_running = bool(STATE.audio_proc and STATE.audio_proc.returncode is None)
    return (
        f"{BRAND_MARK} Pong! Bot is active and healthy | "
        f"Controller: @{STATE.controller_ig} | "
        f"GC: {STATE.active_gc.name if STATE.active_gc else 'None'} | "
        f"Audio Streaming: {'YES' if audio_running else 'NO'}"
    )


async def listen_gc_commands(app: Application) -> None:
    """Listens for commands in the active admin GC from controller `@nex9m`."""
    while STATE.connected and STATE.page:
        try:
            if not STATE.active_gc or not STATE.active_gc.is_admin:
                await asyncio.sleep(2.0)
                continue

            lines: List[str] = await STATE.page.evaluate(
                """
                () => {
                    const main = document.querySelector('div[role="main"]') || document.body;
                    const nodes = main.querySelectorAll('div[dir="auto"]');
                    return Array.from(nodes).slice(-20).map(n => (n.innerText || '').trim()).filter(Boolean);
                }
                """
            )

            for line in lines:
                if line in STATE.seen_events:
                    continue
                STATE.seen_events.add(line)
                low = line.lower()

                # Only process commands associated with controller handle @nex9m
                if STATE.controller_ig not in low:
                    continue

                for prefix in ("/play ", "!play ", "/call", "!call", "/stop", "!stop", "/replay", "!replay", "/ping", "!ping"):
                    idx = low.find(prefix)
                    if idx == -1:
                        continue
                    cmd = prefix.strip()
                    arg = line[idx + len(prefix) :].strip()

                    if cmd in {"/play", "!play"} and arg:
                        song = await search_jiosaavn_song(arg)
                        if song:
                            await stream_full_clear_audio(song["url"], song["title"], boost=2.2)
                            await send_gc_message(
                                STATE.page,
                                f"{BRAND_MARK} Playing full clear track: {song['title']} (by @{STATE.controller_ig})",
                            )
                        else:
                            await send_gc_message(STATE.page, f"{BRAND_MARK} Song not found on JioSaavn: {arg}")

                    elif cmd in {"/call", "!call"}:
                        try:
                            msg = await trigger_call_in_gc()
                            await send_gc_message(STATE.page, f"{BRAND_MARK} {msg}")
                        except Exception as exc:
                            await send_gc_message(STATE.page, f"{BRAND_MARK} Call error: {exc}")

                    elif cmd in {"/stop", "!stop"}:
                        await stop_audio_stream()
                        await send_gc_message(STATE.page, f"{BRAND_MARK} Audio playback stopped.")

                    elif cmd in {"/replay", "!replay"}:
                        try:
                            msg = await replay_full_current_audio()
                            await send_gc_message(STATE.page, f"{BRAND_MARK} {msg}")
                        except Exception as exc:
                            await send_gc_message(STATE.page, f"{BRAND_MARK} Replay error: {exc}")

                    elif cmd in {"/ping", "!ping"}:
                        await send_gc_message(STATE.page, build_ping_text())
                    break

            await asyncio.sleep(1.5)
        except asyncio.CancelledError:
            raise
        except Exception:
            await asyncio.sleep(2.0)


async def startup_connect(app: Application) -> None:
    if not STATE.session_id:
        logger.warning("Session ID is empty.")
        return

    try:
        pw = await async_playwright().start()
        browser = await pw.chromium.launch(headless=True, args=DEFAULT_BROWSER_ARGS)
        context = await browser.new_context(
            user_agent=DEFAULT_USER_AGENT,
            viewport={"width": 1280, "height": 800},
            permissions=["microphone", "camera"],
            ignore_https_errors=True,
        )

        page = await context.new_page()
        await page.goto(INSTAGRAM_BASE_URL, wait_until="domcontentloaded", timeout=60000)
        await context.add_cookies(
            [
                {
                    "name": "sessionid",
                    "value": STATE.session_id,
                    "domain": ".instagram.com",
                    "path": "/",
                    "httpOnly": True,
                    "secure": True,
                    "sameSite": "None",
                }
            ]
        )

        STATE.pw = pw
        STATE.browser = browser
        STATE.context = context
        STATE.page = page

        gcs = await discover_gcs(page)
        STATE.gcs = gcs
        STATE.connected = True

        admin_gcs = [g for g in gcs if g.is_admin]
        if admin_gcs:
            await switch_to_gc(admin_gcs[0], announce=True)
        elif gcs:
            await page.goto(gcs[0].url, wait_until="domcontentloaded", timeout=45000)

        STATE.listener_task = asyncio.create_task(listen_gc_commands(app))

        for chat_id in list(STATE.notified_chats):
            await app.bot.send_message(
                chat_id=chat_id,
                text=(
                    f"╔══════════════════════════════╗\n"
                    f"  ⚡ *{BRAND_MARK} BOT STARTED & CONNECTED* ⚡\n"
                    f"╚══════════════════════════════╝\n"
                    f"✅ *Bot has been successfully started and connected via Session ID!*\n"
                    f"👑 *GC Controller:* `@{STATE.controller_ig}`\n"
                    f"🛡️ *Active Admin GC:* `{STATE.active_gc.name if STATE.active_gc else 'None'}`\n"
                    f"📋 *Total GCs Detected:* `{len(STATE.gcs)}`"
                ),
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=control_keyboard(),
            )
    except Exception as exc:
        logger.error("Startup connection error: %s", exc)


# ==============================================================================
# TELEGRAM COMMANDS, CALLBACKS & AUDIO HANDLER
# ==============================================================================


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat or not update.message:
        return
    STATE.notified_chats.add(update.effective_chat.id)

    if not STATE.connected:
        await update.message.reply_text(
            f"═══ {BRAND_MARK} ═══\n⏳ Connecting via Session ID and loading GCs...",
            parse_mode=ParseMode.MARKDOWN,
        )
        await startup_connect(context.application)

    await update.message.reply_text(
        f"╔══════════════════════════════╗\n"
        f"  🔥 *{BRAND_MARK} CALL & AUDIO STUDIO* 🔥\n"
        f"╚══════════════════════════════╝\n"
        f"✅ *Bot has been successfully started and connected via Session ID!*\n"
        f"👑 *IG Controller:* `@{STATE.controller_ig}`\n"
        f"🛡️ *Active Admin GC:* `{STATE.active_gc.name if STATE.active_gc else 'None'}`\n"
        f"🎵 *Commands:* `/play <song>`, `/call`, `/stop`, `/replay`, `/ping`, `/status`",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=control_keyboard(),
    )


async def ping_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    await update.message.reply_text(
        f"═══ {BRAND_MARK} ═══\n🏓 *{build_ping_text()}*",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=control_keyboard(),
    )


async def play_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    query = " ".join(context.args).strip()
    if not query:
        await update.message.reply_text(f"{BRAND_MARK} Usage: `/play <song name>`", parse_mode=ParseMode.MARKDOWN)
        return

    song = await search_jiosaavn_song(query)
    if not song:
        await update.message.reply_text(f"{BRAND_MARK} ❌ Song not found: `{query}`", parse_mode=ParseMode.MARKDOWN)
        return

    await stream_full_clear_audio(song["url"], song["title"], boost=2.2)
    if STATE.page and STATE.active_gc and STATE.active_gc.is_admin:
        await send_gc_message(STATE.page, f"{BRAND_MARK} Playing full clear track: {song['title']}")

    await update.message.reply_text(
        f"═══ {BRAND_MARK} ═══\n🎶 *Playing Full Clear Audio:* `{song['title']}`",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=control_keyboard(),
    )


async def call_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    try:
        msg = await trigger_call_in_gc()
        await update.message.reply_text(
            f"{BRAND_MARK} 📞 *{msg}*",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=control_keyboard(),
        )
    except Exception as exc:
        await update.message.reply_text(f"{BRAND_MARK} ❌ {exc}")


async def stop_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    await stop_audio_stream()
    await update.message.reply_text(
        f"{BRAND_MARK} ⏹️ *Audio playback stopped.*",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=control_keyboard(),
    )


async def replay_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    try:
        msg = await replay_full_current_audio()
        await update.message.reply_text(
            f"{BRAND_MARK} 🔄 *{msg}*",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=control_keyboard(),
        )
    except Exception as exc:
        await update.message.reply_text(f"{BRAND_MARK} ❌ {exc}")


async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    audio_active = bool(STATE.audio_proc and STATE.audio_proc.returncode is None)
    await update.message.reply_text(
        f"╔══════════════════════════════╗\n"
        f"  ⚡ *{BRAND_MARK} SYSTEM STATUS* ⚡\n"
        f"╚══════════════════════════════╝\n"
        f"📡 *Connected:* `{STATE.connected}`\n"
        f"👑 *IG Controller:* `@{STATE.controller_ig}`\n"
        f"🛡️ *Active Admin GC:* `{STATE.active_gc.name if STATE.active_gc else 'None'}`\n"
        f"📞 *In Call:* `{STATE.in_call}`\n"
        f"🎶 *Track:* `{STATE.current_label}`\n"
        f"🔊 *Streaming:* `{audio_active}`",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=control_keyboard(),
    )


async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.message:
        return
    await query.answer()
    data = query.data or ""

    if data.startswith("gc:sel:"):
        idx = int(data.split(":", 2)[2])
        if 0 <= idx < len(STATE.gcs):
            gc = STATE.gcs[idx]
            try:
                await switch_to_gc(gc, announce=True)
                await query.message.reply_text(
                    f"{BRAND_MARK} ✅ Switched to Admin GC: *{gc.name}*",
                    parse_mode=ParseMode.MARKDOWN,
                    reply_markup=control_keyboard(),
                )
            except Exception as exc:
                await query.message.reply_text(f"{BRAND_MARK} ❌ {exc}")
    elif data == "gc:refresh":
        if STATE.page:
            STATE.gcs = await discover_gcs(STATE.page)
            await query.message.reply_text(
                f"{BRAND_MARK} 🔄 Refreshed! Found `{len(STATE.gcs)}` GCs.",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=control_keyboard(),
            )
    elif data == "act:call":
        try:
            msg = await trigger_call_in_gc()
            await query.message.reply_text(f"{BRAND_MARK} 📞 *{msg}*", parse_mode=ParseMode.MARKDOWN, reply_markup=control_keyboard())
        except Exception as exc:
            await query.message.reply_text(f"{BRAND_MARK} ❌ {exc}")
    elif data == "act:ping":
        await query.message.reply_text(f"{BRAND_MARK} 🏓 *{build_ping_text()}*", parse_mode=ParseMode.MARKDOWN, reply_markup=control_keyboard())
    elif data == "act:stop":
        await stop_audio_stream()
        await query.message.reply_text(f"{BRAND_MARK} ⏹️ *Audio playback stopped.*", parse_mode=ParseMode.MARKDOWN, reply_markup=control_keyboard())
    elif data == "act:replay":
        try:
            msg = await replay_full_current_audio()
            await query.message.reply_text(f"{BRAND_MARK} 🔄 *{msg}*", parse_mode=ParseMode.MARKDOWN, reply_markup=control_keyboard())
        except Exception as exc:
            await query.message.reply_text(f"{BRAND_MARK} ❌ {exc}")
    elif data == "act:status":
        await query.message.reply_text(
            f"{BRAND_MARK} GC: `{STATE.active_gc.name if STATE.active_gc else 'None'}` | Track: `{STATE.current_label}`",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=control_keyboard(),
        )


async def audio_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    tg_file = None
    label = "Audio Recording"
    if update.message.voice:
        tg_file = await update.message.voice.get_file()
        label = "Voice Recording"
    elif update.message.audio:
        tg_file = await update.message.audio.get_file()
        label = update.message.audio.title or update.message.audio.file_name or "Audio Track"
    elif update.message.document:
        tg_file = await update.message.document.get_file()
        label = update.message.document.file_name or "Audio File"

    if not tg_file:
        return

    fd, temp_path = tempfile.mkstemp(suffix=".ogg")
    os.close(fd)
    STATE.temp_files.append(temp_path)
    await tg_file.download_to_drive(custom_path=temp_path)

    await stream_full_clear_audio(temp_path, label, boost=2.6)
    if STATE.page and STATE.active_gc and STATE.active_gc.is_admin:
        await send_gc_message(STATE.page, f"{BRAND_MARK} Playing full clear recording: {label}")
    await update.message.reply_text(
        f"═══ {BRAND_MARK} ═══\n🔊 *Playing Full Clear Recording:* `{label}`",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=control_keyboard(),
    )


async def post_init(app) -> None:
    asyncio.create_task(startup_connect(app))


def main() -> None:
    if not BOT_TOKEN:
        logger.error("BOT_TOKEN missing.")
        sys.exit(1)

    app = ApplicationBuilder().token(BOT_TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("ping", ping_cmd))
    app.add_handler(CommandHandler("play", play_cmd))
    app.add_handler(CommandHandler("call", call_cmd))
    app.add_handler(CommandHandler("stop", stop_cmd))
    app.add_handler(CommandHandler("replay", replay_cmd))
    app.add_handler(CommandHandler("status", status_cmd))
    app.add_handler(CallbackQueryHandler(callback_handler))
    app.add_handler(
        MessageHandler(
            filters.AUDIO | filters.VOICE | filters.Document.AUDIO,
            audio_handler,
        )
    )
    print(f"{BRAND_MARK} Bot has been successfully started and connected via Session ID!")
    app.run_polling(drop_pending_updates=False)


if __name__ == "__main__":
    main()
