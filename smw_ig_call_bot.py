import asyncio
import logging
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set

import aiohttp
from playwright.async_api import (
    Browser,
    BrowserContext,
    Error as PlaywrightError,
    Page,
    Playwright,
    async_playwright,
)
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# ==============================================================================
# 𝗦𝗠𝗪🚩 CONFIGURATION (NO THREAD ID — ADMIN GC + nex9m DUAL CONTROL)
# ==============================================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "9288421952:AAH_2XoFSY7c60cNbZkXl7iqk0igt09TSEc").strip()
REQUIRED_PASSWORD = os.getenv("BOT_PASSWORD", "SMW295").strip()
JIOSAAVN_API_BASE = os.getenv("JIOSAAVN_API_BASE", "https://saavn.dev/api/search/songs").strip()

AUTHORIZED_IG_CONTROLLER = os.getenv("AUTHORIZED_IG_CONTROLLER", "nex9m").strip().lower()
BRAND_MARK = "𝗦𝗠𝗪🚩"
APP_VERSION = "2.0.0-NEX9M-SMW"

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

STEP_PASSWORD = "awaiting_password"
STEP_SESSIONID = "awaiting_sessionid"
STEP_READY = "ready_dual_control"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("SMW-NEX9M-CALL")


@dataclass
class DualCallSession:
    session_key: str
    user_id: int
    chat_id: int
    controller_ig: str = AUTHORIZED_IG_CONTROLLER
    step: str = STEP_PASSWORD
    session_id: Optional[str] = None
    active_gc_url: Optional[str] = None
    has_gc_admin: bool = False
    connected: bool = False
    in_call: bool = False
    current_audio_label: str = "None"
    started_at: float = field(default_factory=time.time)
    pw: Optional[Playwright] = None
    browser: Optional[Browser] = None
    context: Optional[BrowserContext] = None
    page: Optional[Page] = None
    listener_task: Optional[asyncio.Task] = None
    seen_gc_events: Set[str] = field(default_factory=set)
    audio_proc: Optional[asyncio.subprocess.Process] = None
    temp_files: List[str] = field(default_factory=list)


SESSIONS: Dict[str, DualCallSession] = {}


def make_key(user_id: int, chat_id: int) -> str:
    return f"{user_id}:{chat_id}"


def get_session(update: Update) -> Optional[DualCallSession]:
    if not update.effective_user or not update.effective_chat:
        return None
    return SESSIONS.get(make_key(update.effective_user.id, update.effective_chat.id))


# ==============================================================================
# KEYBOARDS (𝗦𝗠𝗪🚩)
# ==============================================================================


def dual_control_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(f"{BRAND_MARK} Call GC 📞", callback_data="act:call"),
                InlineKeyboardButton(f"{BRAND_MARK} Play Song 🎵", callback_data="act:play_hint"),
            ],
            [
                InlineKeyboardButton(f"{BRAND_MARK} Status 📊", callback_data="act:status"),
                InlineKeyboardButton(f"{BRAND_MARK} Stop Audio 🔇", callback_data="act:stop_audio"),
            ],
            [
                InlineKeyboardButton(f"{BRAND_MARK} Reset Session 🛑", callback_data="act:reset"),
            ],
        ]
    )


# ==============================================================================
# AUDIO & JIOSAAVN HELPERS
# ==============================================================================


async def stop_audio_playback(session: DualCallSession) -> None:
    if session.audio_proc and session.audio_proc.returncode is None:
        try:
            session.audio_proc.terminate()
            await asyncio.wait_for(session.audio_proc.wait(), timeout=3)
        except Exception:
            try:
                session.audio_proc.kill()
            except Exception:
                pass
    session.audio_proc = None

    for path in list(session.temp_files):
        try:
            if os.path.exists(path):
                os.remove(path)
        except Exception:
            pass
    session.temp_files.clear()


async def cleanup_session(key: str) -> None:
    session = SESSIONS.get(key)
    if not session:
        return

    if session.listener_task and not session.listener_task.done():
        session.listener_task.cancel()
        try:
            await session.listener_task
        except asyncio.CancelledError:
            pass

    await stop_audio_playback(session)

    for obj in (session.page, session.context, session.browser):
        if obj is not None:
            try:
                await obj.close()
            except Exception:
                pass
    if session.pw is not None:
        try:
            await session.pw.stop()
        except Exception:
            pass

    SESSIONS.pop(key, None)


async def search_jiosaavn_song(query: str) -> Optional[Dict[str, str]]:
    params = {"query": query, "limit": 1}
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

    top = results[0]
    title = top.get("name") or top.get("title") or query
    stream_url: Optional[str] = None

    dl_urls = top.get("downloadUrl")
    if isinstance(dl_urls, list) and dl_urls:
        best = dl_urls[-1]
        if isinstance(best, dict):
            stream_url = best.get("url") or best.get("link")
        elif isinstance(best, str):
            stream_url = best

    if not stream_url:
        stream_url = top.get("media_url") or top.get("url")

    if not stream_url:
        return None

    return {"title": str(title), "url": str(stream_url)}


async def play_audio_loud(session: DualCallSession, source_input: str, label: str, boost: float = 2.4) -> None:
    await stop_audio_playback(session)
    session.current_audio_label = f"{label} ({boost}x)"

    cmd = [
        "ffmpeg",
        "-loglevel",
        "error",
        "-re",
        "-i",
        source_input,
        "-af",
        f"volume={boost},dynaudnorm",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-f",
        "pulse",
        "default",
    ]

    session.audio_proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


# ==============================================================================
# INSTAGRAM GC CONNECTION, ADMIN CHECK & nex9m COMMAND LISTENER
# ==============================================================================


async def send_text_in_active_gc(page: Page, text: str) -> bool:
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


async def check_gc_admin_status(page: Page) -> bool:
    """
    Checks whether the logged-in account has admin/moderator controls in the open GC.
    Falls back to checking group settings/info UI labels if available.
    """
    try:
        body_text = (await page.locator("body").inner_text(timeout=4000) or "").lower()
        if "admin" in body_text or "group settings" in body_text:
            return True
    except Exception:
        pass
    return False


async def start_gc_call_in_page(session: DualCallSession) -> str:
    if not session.connected or not session.page:
        raise RuntimeError("Instagram session connected nahi hai.")
    if not session.has_gc_admin:
        raise RuntimeError("Is GC mein admin access nahi mila—bot sirf admin GC mein chalega.")

    call_selectors = [
        'div[role="button"][aria-label*="Audio call"]',
        'div[role="button"][aria-label*="Voice call"]',
        'button[aria-label*="Audio call"]',
        'button[aria-label*="Voice call"]',
        'svg[aria-label*="Audio call"]',
        'svg[aria-label*="Voice call"]',
    ]
    for sel in call_selectors:
        loc = session.page.locator(sel).first
        if await loc.count() > 0:
            try:
                await loc.click(timeout=5000)
                session.in_call = True
                return "GC Call shuru kar diya gaya hai! Apni doosri ID se call pick kar lo."
            except PlaywrightError:
                continue

    raise RuntimeError("GC call button nahi mila.")


async def watch_gc_for_nex9m_commands(session: DualCallSession, app: Application) -> None:
    """
    Monitors the active GC for commands sent by `nex9m` (e.g. `/play <song>`, `/call`, `/stopaudio`, `/status`).
    """
    while session.connected and session.page:
        try:
            if not session.has_gc_admin:
                session.has_gc_admin = await check_gc_admin_status(session.page)

            # Read recent visible text lines from thread area
            messages = await session.page.evaluate(
                """
                () => {
                    const main = document.querySelector('div[role="main"]') || document.body;
                    const rows = main.querySelectorAll('div[dir="auto"]');
                    return Array.from(rows).slice(-20).map(el => (el.innerText || '').trim()).filter(Boolean);
                }
                """
            )

            for line in messages:
                event_id = line
                if event_id in session.seen_gc_events:
                    continue
                session.seen_gc_events.add(event_id)

                lower_line = line.lower()
                # Accept commands mentioning nex9m or starting with /play, /call, /stopaudio
                is_from_nex9m = session.controller_ig in lower_line
                cmd_match = None
                for prefix in ("/play ", "!play ", "play ", "/call", "!call", "/stopaudio", "!stopaudio"):
                    idx = lower_line.find(prefix)
                    if idx != -1 and (is_from_nex9m or prefix.startswith("/")):
                        cmd_match = (prefix.strip(), line[idx + len(prefix) :].strip())
                        break

                if not cmd_match:
                    continue

                cmd_name, arg_text = cmd_match
                if cmd_name in {"/play", "!play", "play"} and arg_text:
                    song = await search_jiosaavn_song(arg_text)
                    if song:
                        await play_audio_loud(session, song["url"], f"🎵 {song['title']}", boost=2.4)
                        await send_text_in_active_gc(
                            session.page,
                            f"{BRAND_MARK} Playing `{song['title']}` on call (requested by @{session.controller_ig}) 🎶",
                        )
                        await app.bot.send_message(
                            chat_id=session.chat_id,
                            text=f"{BRAND_MARK} 🎶 *GC (`@{session.controller_ig}`)* played: `{song['title']}`",
                            parse_mode=ParseMode.MARKDOWN,
                        )
                    else:
                        await send_text_in_active_gc(
                            session.page,
                            f"{BRAND_MARK} Song nahi mila: `{arg_text}`",
                        )

                elif cmd_name in {"/call", "!call"}:
                    try:
                        msg = await start_gc_call_in_page(session)
                        await send_text_in_active_gc(session.page, f"{BRAND_MARK} 📞 {msg}")
                    except Exception as call_exc:
                        await send_text_in_active_gc(session.page, f"{BRAND_MARK} ❌ {call_exc}")

                elif cmd_name in {"/stopaudio", "!stopaudio"}:
                    await stop_audio_playback(session)
                    session.current_audio_label = "Stopped"
                    await send_text_in_active_gc(session.page, f"{BRAND_MARK} 🔇 Audio stopped.")

            await asyncio.sleep(1.5)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("GC listener cycle warning: %s", exc)
            await asyncio.sleep(2.0)


async def connect_via_sessionid_auto_gc(session: DualCallSession, app: Application) -> None:
    pw = await async_playwright().start()
    browser = await pw.chromium.launch(headless=True, args=DEFAULT_BROWSER_ARGS)
    context = await browser.new_context(
        user_agent=DEFAULT_USER_AGENT,
        viewport={"width": 1280, "height": 800},
        permissions=["microphone", "camera"],
        ignore_https_errors=True,
    )

    cleaned_id = (session.session_id or "").strip()
    if cleaned_id.startswith("sessionid="):
        cleaned_id = cleaned_id.split("=", 1)[1].strip()

    page = await context.new_page()
    await page.goto(INSTAGRAM_BASE_URL, wait_until="domcontentloaded", timeout=60000)
    await context.add_cookies(
        [
            {
                "name": "sessionid",
                "value": cleaned_id,
                "domain": ".instagram.com",
                "path": "/",
                "httpOnly": True,
                "secure": True,
                "sameSite": "None",
            }
        ]
    )

    await page.goto(INBOX_URL, wait_until="domcontentloaded", timeout=60000)
    await asyncio.sleep(3.0)

    current_url = page.url or ""
    if "/accounts/login" in current_url or current_url.rstrip("/").endswith("login"):
        await browser.close()
        await pw.stop()
        raise RuntimeError("Session ID invalid ya expire ho chuki hai.")

    # Open the GC thread directly without needing a thread ID
    try:
        first_thread = page.locator('a[href*="/direct/t/"]').first
        if await first_thread.count() > 0:
            await first_thread.click(timeout=5000)
            await asyncio.sleep(2.5)
    except Exception:
        pass

    session.pw = pw
    session.browser = browser
    session.context = context
    session.page = page
    session.active_gc_url = page.url
    session.connected = True
    session.has_gc_admin = await check_gc_admin_status(page)
    session.step = STEP_READY

    # Send immediate connect confirmation message inside the GC
    gc_banner = (
        f"{BRAND_MARK} Connected! Controller: @{session.controller_ig} | "
        f"Admin: {'YES ✅' if session.has_gc_admin else 'CHECK ⚠️'} 🚩"
    )
    await send_text_in_active_gc(page, gc_banner)

    # Start background listener so `nex9m` can send commands inside the GC
    session.listener_task = asyncio.create_task(watch_gc_for_nex9m_commands(session, app))

    # Notify Telegram immediately upon Session ID connection
    await app.bot.send_message(
        chat_id=session.chat_id,
        text=(
            f"╔══════════════════════╗\n"
            f"   ⚡ *{BRAND_MARK} SESSION CONNECTED* ⚡\n"
            f"╚══════════════════════╝\n"
            f"✅ *Session ID Connected to GC!*\n"
            f"👑 *GC Controller:* `@{session.controller_ig}`\n"
            f"🛡️ *GC Admin Status:* `{'ADMIN VERIFIED ✅' if session.has_gc_admin else 'ACTIVE IN GC ⚠️'}`\n"
            f"💬 *GC Banner Sent:* `{gc_banner}`\n"
            f"🎮 *Control:* Telegram ya GC (`@{session.controller_ig}`) dono se chalao!"
        ),
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=dual_control_keyboard(),
    )


# ==============================================================================
# TELEGRAM HANDLERS
# ==============================================================================


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not update.effective_chat or not update.message:
        return
    key = make_key(update.effective_user.id, update.effective_chat.id)
    await cleanup_session(key)
    SESSIONS[key] = DualCallSession(
        session_key=key,
        user_id=update.effective_user.id,
        chat_id=update.effective_chat.id,
        step=STEP_PASSWORD,
    )
    await update.message.reply_text(
        f"╔══════════════════════╗\n"
        f"   🔥 *{BRAND_MARK} NEX9M DUAL STUDIO* 🔥\n"
        f"╚══════════════════════╝\n"
        f"🔒 Password daalo (`{REQUIRED_PASSWORD}`):",
        parse_mode=ParseMode.MARKDOWN,
    )


async def call_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    session = get_session(update)
    if not session:
        await update.message.reply_text(f"{BRAND_MARK} Pehle `/start` bhejo.")
        return
    try:
        msg = await start_gc_call_in_page(session)
        await update.message.reply_text(f"{BRAND_MARK} 📞 *{msg}*", parse_mode=ParseMode.MARKDOWN, reply_markup=dual_control_keyboard())
    except Exception as exc:
        await update.message.reply_text(f"{BRAND_MARK} ❌ {exc}")


async def play_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    session = get_session(update)
    if not session or not session.connected:
        await update.message.reply_text(f"{BRAND_MARK} Pehle `/start` se connect karo.")
        return

    query = " ".join(context.args).strip()
    if not query:
        await update.message.reply_text(f"{BRAND_MARK} Usage: `/play <song name>`", parse_mode=ParseMode.MARKDOWN)
        return

    song = await search_jiosaavn_song(query)
    if not song:
        await update.message.reply_text(f"{BRAND_MARK} ❌ Song nahi mila: `{query}`", parse_mode=ParseMode.MARKDOWN)
        return

    await play_audio_loud(session, song["url"], f"🎵 {song['title']}", boost=2.4)
    if session.page:
        await send_text_in_active_gc(session.page, f"{BRAND_MARK} 🎶 Playing `{song['title']}` on call!")
    await update.message.reply_text(
        f"═══ {BRAND_MARK} ═══\n🎶 *Playing on Call:* `{song['title']}`",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=dual_control_keyboard(),
    )


async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    session = get_session(update)
    if not session:
        await update.message.reply_text(f"{BRAND_MARK} Koi active session nahi hai. `/start` bhejo.")
        return
    await update.message.reply_text(
        f"╔══════════════════════╗\n"
        f"   ⚡ *{BRAND_MARK} STATUS* ⚡\n"
        f"╚══════════════════════╝\n"
        f"📡 *Connected:* `{'YES ✅' if session.connected else 'NO ❌'}`\n"
        f"👑 *Controller:* `@{session.controller_ig}`\n"
        f"🛡️ *GC Admin:* `{'YES ✅' if session.has_gc_admin else 'NO/CHECK ⚠️'}`\n"
        f"📞 *In Call:* `{'YES 📞' if session.in_call else 'NO'}`\n"
        f"🎶 *Now Playing:* `{session.current_audio_label}`",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=dual_control_keyboard(),
    )


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.message or not query.from_user:
        return
    await query.answer()

    key = make_key(query.from_user.id, query.message.chat_id)
    session = SESSIONS.get(key)
    if not session:
        return

    data = query.data or ""
    if data == "act:call":
        try:
            msg = await start_gc_call_in_page(session)
            await query.message.reply_text(f"{BRAND_MARK} 📞 *{msg}*", parse_mode=ParseMode.MARKDOWN)
        except Exception as exc:
            await query.message.reply_text(f"{BRAND_MARK} ❌ {exc}")
    elif data == "act:play_hint":
        await query.message.reply_text(
            f"{BRAND_MARK} 🎵 Telegram par `/play <song name>` likho ya GC (`@{session.controller_ig}`) mein `/play <song name>` bhejo!",
            parse_mode=ParseMode.MARKDOWN,
        )
    elif data == "act:stop_audio":
        await stop_audio_playback(session)
        session.current_audio_label = "Stopped"
        await query.message.reply_text(f"{BRAND_MARK} 🔇 Audio band kar diya gaya hai.")
    elif data == "act:status":
        await query.message.reply_text(
            f"{BRAND_MARK} Connected: `{session.connected}` | Admin: `{session.has_gc_admin}` | Call: `{session.in_call}` | Audio: `{session.current_audio_label}`",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=dual_control_keyboard(),
        )
    elif data == "act:reset":
        await cleanup_session(key)
        await query.message.reply_text(f"{BRAND_MARK} 🛑 Session reset. `/start` se dubara shuru karein.")


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not update.effective_chat or not update.message:
        return
    key = make_key(update.effective_user.id, update.effective_chat.id)
    session = SESSIONS.get(key)
    if not session:
        await update.message.reply_text(f"{BRAND_MARK} Pehle `/start` bhejo.")
        return

    text = (update.message.text or "").strip()

    if session.step == STEP_PASSWORD:
        if text != REQUIRED_PASSWORD:
            await update.message.reply_text(f"{BRAND_MARK} ❌ Galat password.")
            return
        session.step = STEP_SESSIONID
        await update.message.reply_text(
            f"═══ {BRAND_MARK} ═══\n"
            f"🪪 Apna Instagram `sessionid` paste karo (Thread ID zaroori nahi hai):",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    if session.step == STEP_SESSIONID:
        session.session_id = text
        try:
            await update.message.delete()
        except Exception:
            pass
        await update.message.reply_text(
            f"═══ {BRAND_MARK} ═══\n⏳ `sessionid` se GC connect ho raha hai...",
            parse_mode=ParseMode.MARKDOWN,
        )
        try:
            await connect_via_sessionid_auto_gc(session, context.application)
        except Exception as exc:
            await update.message.reply_text(f"{BRAND_MARK} ❌ Connect error: `{exc}`", parse_mode=ParseMode.MARKDOWN)
        return


async def handle_audio_or_voice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not update.effective_chat or not update.message:
        return
    key = make_key(update.effective_user.id, update.effective_chat.id)
    session = SESSIONS.get(key)
    if not session or not session.connected:
        await update.message.reply_text(f"{BRAND_MARK} ⚠️ Pehle `/start` se session connect karo.")
        return

    tg_file = None
    label = "🎙️ Recording"
    if update.message.voice:
        tg_file = await update.message.voice.get_file()
        label = "🎙️ Voice Recording"
    elif update.message.audio:
        tg_file = await update.message.audio.get_file()
        label = f"🎧 {update.message.audio.title or update.message.audio.file_name or 'Audio'}"
    elif update.message.document:
        tg_file = await update.message.document.get_file()
        label = f"📁 {update.message.document.file_name or 'Audio File'}"

    if not tg_file:
        return

    fd, temp_path = tempfile.mkstemp(suffix=".ogg")
    os.close(fd)
    session.temp_files.append(temp_path)
    await tg_file.download_to_drive(custom_path=temp_path)

    await play_audio_loud(session, temp_path, label, boost=3.2)
    if session.page:
        await send_text_in_active_gc(session.page, f"{BRAND_MARK} 🔊 Playing full-volume recording: `{label}`")
    await update.message.reply_text(
        f"═══ {BRAND_MARK} ═══\n🔊 *Playing Full Volume Recording:* `{label}`",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=dual_control_keyboard(),
    )


def main() -> None:
    if not BOT_TOKEN:
        logger.error("BOT_TOKEN missing!")
        sys.exit(1)
    app = ApplicationBuilder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("call", call_cmd))
    app.add_handler(CommandHandler("play", play_cmd))
    app.add_handler(CommandHandler("status", status_cmd))
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_handler(
        MessageHandler(
            filters.AUDIO | filters.VOICE | filters.Document.AUDIO,
            handle_audio_or_voice,
        )
    )
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    print(f"{BRAND_MARK} Dual Controller (@{AUTHORIZED_IG_CONTROLLER}) running...")
    app.run_polling(drop_pending_updates=False)


if __name__ == "__main__":
    main()
