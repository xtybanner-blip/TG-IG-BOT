import asyncio
import json
import logging
import os
import subprocess
import sys
import tempfile
import urllib.parse
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

import aiohttp
from instagrapi import Client as IGClient
from instagrapi.exceptions import (
    BadPassword,
    ChallengeRequired,
    ClientThrottledError,
    LoginRequired,
    PleaseWaitFewMinutes,
)
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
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
# 𝗦𝗠𝗪🚩 CONFIGURATION (BOT (9) LOGIN FLOW + nex9m + FULL CLEAR AUDIO)
# ==============================================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "9288421952:AAH_2XoFSY7c60cNbZkXl7iqk0igt09TSEc").strip()
JIOSAAVN_API_BASE = os.getenv("JIOSAAVN_API_BASE", "https://saavn.dev/api/search/songs").strip()

IG_CONTROLLER_USERNAME = os.getenv("IG_CONTROLLER_USERNAME", "nex9m").strip().lstrip("@").lower()
DEFAULT_SESSION_ID = os.getenv(
    "IG_SESSION_ID",
    urllib.parse.unquote("80432858587%3AVJcagoWWLAEMML%3A28%3AAYkrKG0WrAeGg1VUUqPsASCK48oKHTRUB2wTl5yQLA"),
).strip()

BRAND_MARK = "𝗦𝗠𝗪🚩"
APP_VERSION = "7.0.0-BOT9-LOGIN-SMW"

IG_ANDROID_USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 11; SM-G998B Build/RP1A.200720.012; wv) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/115.0.5790.166 "
    "Mobile Safari/537.36 Instagram 290.0.0.13.76 Android"
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("SMW-GC-BOT")


@dataclass
class GCThreadItem:
    thread_id: str
    title: str
    is_admin: bool = False


@dataclass
class BotState:
    session_id: str = DEFAULT_SESSION_ID
    controller_ig: str = IG_CONTROLLER_USERNAME
    ig_client: Optional[IGClient] = None
    logged_in_user: Optional[str] = None
    is_logged_in: bool = False
    auth_hold: bool = False
    last_status_note: str = "Initializing"

    gcs: List[GCThreadItem] = field(default_factory=list)
    active_gc: Optional[GCThreadItem] = None

    audio_proc: Optional[asyncio.subprocess.Process] = None
    current_source: Optional[str] = None
    current_label: str = "None"
    current_boost: float = 2.2
    temp_files: List[str] = field(default_factory=list)

    listener_task: Optional[asyncio.Task] = None
    login_task: Optional[asyncio.Task] = None
    processed_msg_ids: Set[str] = field(default_factory=set)
    notified_chats: Set[int] = field(default_factory=set)


STATE = BotState()


def is_auth_rejection(exc: BaseException) -> bool:
    if isinstance(exc, (LoginRequired, ChallengeRequired, BadPassword)):
        return True
    msg = f"{type(exc).__name__}: {exc}".casefold()
    return any(
        marker in msg
        for marker in (
            "401 client error",
            "unauthorized for url",
            "login_required",
            "login required",
            "checkpoint_required",
            "challenge_required",
            "challenge required",
            "please log in",
            "session has expired",
        )
    )


def is_rate_limit(exc: BaseException) -> bool:
    if isinstance(exc, (PleaseWaitFewMinutes, ClientThrottledError)):
        return True
    msg = f"{type(exc).__name__}: {exc}".casefold()
    return any(marker in msg for marker in ("please wait a few minutes", "throttled", "429"))


# ==============================================================================
# TELEGRAM KEYBOARDS (𝗦𝗠𝗪🚩)
# ==============================================================================


def main_keyboard() -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    for idx, gc in enumerate(STATE.gcs):
        active_icon = "✅ " if (STATE.active_gc and STATE.active_gc.thread_id == gc.thread_id) else ""
        admin_icon = "👑" if gc.is_admin else "🔒"
        rows.append(
            [InlineKeyboardButton(f"{BRAND_MARK} {active_icon}{admin_icon} {gc.title[:28]}", callback_data=f"gc:sel:{idx}")]
        )

    rows.append(
        [
            InlineKeyboardButton(f"{BRAND_MARK} Ping 🏓", callback_data="act:ping"),
            InlineKeyboardButton(f"{BRAND_MARK} Status 📊", callback_data="act:status"),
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
        ]
    )
    return InlineKeyboardMarkup(rows)


# ==============================================================================
# BOT (9)-STYLE INSTAGRAPI SESSION LOGIN & ADMIN GC DISCOVERY
# ==============================================================================


def _sync_connect_and_list_gcs(session_id: str) -> Tuple[IGClient, str, List[GCThreadItem]]:
    cl = IGClient()
    cl.set_user_agent(IG_ANDROID_USER_AGENT)
    cl.login_by_sessionid(session_id)

    username = ""
    my_pk = 0
    try:
        acct = cl.account_info()
        my_pk = int(getattr(acct, "pk", 0) or 0)
        username = str(getattr(acct, "username", "") or "").strip().lstrip("@")
    except Exception as acct_err:
        logger.warning("[%s] account_info refresh warning: %s", BRAND_MARK, type(acct_err).__name__)

    if not username:
        username = str(getattr(cl, "username", "") or "instagram_user").strip().lstrip("@")
    if not my_pk:
        try:
            my_pk = int(getattr(cl, "user_id", 0) or 0)
        except Exception:
            my_pk = 0

    cl.username = username

    threads = list(cl.direct_threads(amount=20) or [])
    found: List[GCThreadItem] = []

    for th in threads:
        users = list(getattr(th, "users", []) or [])
        is_group = bool(getattr(th, "is_group", False)) or len(users) > 1
        if not is_group:
            continue

        title = str(
            getattr(th, "thread_title", None)
            or getattr(th, "title", None)
            or getattr(th, "name", None)
            or ""
        ).strip()
        if not title:
            names = [str(getattr(u, "username", "")) for u in users if getattr(u, "username", "")]
            title = ", ".join(names[:3]) if names else f"GC {th.id}"

        admin_ids = getattr(th, "admin_user_ids", None) or getattr(th, "admin_users", None) or []
        admin_set = set()
        for a in admin_ids:
            if isinstance(a, dict) and "pk" in a:
                admin_set.add(int(a["pk"]))
            elif hasattr(a, "pk"):
                admin_set.add(int(a.pk))
            else:
                try:
                    admin_set.add(int(a))
                except Exception:
                    pass

        is_admin = (my_pk in admin_set) if (my_pk and admin_set) else True
        found.append(GCThreadItem(thread_id=str(th.id), title=title, is_admin=is_admin))

    return cl, username, found


async def send_gc_message(thread_id: str, text: str) -> bool:
    if not STATE.ig_client or not STATE.is_logged_in:
        return False
    try:
        await asyncio.to_thread(STATE.ig_client.direct_send, text, thread_ids=[thread_id])
        return True
    except Exception as exc:
        logger.warning("[%s] GC send failed (%s): %s", BRAND_MARK, thread_id, type(exc).__name__)
        return False


async def login_loop(app: Application) -> None:
    while not STATE.is_logged_in and not STATE.auth_hold:
        try:
            logger.info("[%s] Connecting to Instagram via Session ID...", BRAND_MARK)
            cl, username, gcs = await asyncio.to_thread(_sync_connect_and_list_gcs, STATE.session_id)
            STATE.ig_client = cl
            STATE.logged_in_user = username
            STATE.gcs = gcs
            STATE.is_logged_in = True
            STATE.last_status_note = f"Connected as @{username}"

            admin_gcs = [g for g in gcs if g.is_admin]
            target_gc = admin_gcs[0] if admin_gcs else (gcs[0] if gcs else None)
            STATE.active_gc = target_gc

            if target_gc:
                await send_gc_message(
                    target_gc.thread_id,
                    f"{BRAND_MARK} Bot has been successfully started and connected via Session ID! Active GC: {target_gc.title} | Controller: @{STATE.controller_ig}",
                )

            if not STATE.listener_task or STATE.listener_task.done():
                STATE.listener_task = asyncio.create_task(gc_command_listener(app))

            logger.info("[%s] Successfully logged in as @%s | GCs: %d", BRAND_MARK, username, len(gcs))

            for chat_id in list(STATE.notified_chats):
                await app.bot.send_message(
                    chat_id=chat_id,
                    text=(
                        f"╔══════════════════════════════╗\n"
                        f"  ⚡ *{BRAND_MARK} BOT STARTED & CONNECTED* ⚡\n"
                        f"╚══════════════════════════════╝\n"
                        f"✅ *Bot has been successfully started and connected via Session ID!*\n"
                        f"👤 *Account:* `@{username}`\n"
                        f"👑 *Controller:* `@{STATE.controller_ig}`\n"
                        f"🛡️ *Active GC:* `{target_gc.title if target_gc else 'None'}`"
                    ),
                    parse_mode=ParseMode.MARKDOWN,
                    reply_markup=main_keyboard(),
                )
        except Exception as exc:
            STATE.is_logged_in = False
            if is_auth_rejection(exc):
                STATE.auth_hold = True
                STATE.last_status_note = f"AUTH_HOLD: {type(exc).__name__}"
                logger.error("[%s] AUTH HOLD: Session rejected (%s). No repeated login loop.", BRAND_MARK, type(exc).__name__)
                return
            if is_rate_limit(exc):
                STATE.last_status_note = f"RATE_LIMIT: {type(exc).__name__}"
                logger.warning("[%s] Rate limited (%s). Backing off for 90s...", BRAND_MARK, type(exc).__name__)
                await asyncio.sleep(90)
                continue
            STATE.last_status_note = f"RETRY: {type(exc).__name__}"
            logger.error("[%s] Login retry needed (%s): %s", BRAND_MARK, type(exc).__name__, exc)
            await asyncio.sleep(10)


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


async def stop_current_audio() -> None:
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


async def play_full_clear(source_input: str, label: str, boost: float = 2.2) -> None:
    await stop_current_audio()
    STATE.current_source = source_input
    STATE.current_label = label
    STATE.current_boost = boost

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


async def replay_full() -> str:
    if not STATE.current_source:
        raise RuntimeError("No audio track loaded to replay.")
    await play_full_clear(STATE.current_source, STATE.current_label, boost=STATE.current_boost)
    return f"Replaying full track from start: {STATE.current_label}"


def ping_text() -> str:
    streaming = bool(STATE.audio_proc and STATE.audio_proc.returncode is None)
    return (
        f"{BRAND_MARK} Pong! Bot is active and healthy | "
        f"Controller: @{STATE.controller_ig} | "
        f"GC: {STATE.active_gc.title if STATE.active_gc else 'None'} | "
        f"Streaming: {'YES' if streaming else 'NO'}"
    )


# ==============================================================================
# REALTIME GC COMMAND LISTENER FOR @nex9m
# ==============================================================================


def _sync_fetch_thread_messages(cl: IGClient, thread_id: str) -> List[Tuple[str, int, str]]:
    th = cl.direct_thread(thread_id, amount=10)
    msgs = list(getattr(th, "messages", []) or [])
    out: List[Tuple[str, int, str]] = []
    for m in msgs:
        mid = str(getattr(m, "id", ""))
        uid = int(getattr(m, "user_id", 0) or 0)
        txt = str(getattr(m, "text", "") or "").strip()
        if mid and txt:
            out.append((mid, uid, txt))
    return out


def _sync_lookup_username(cl: IGClient, user_id: int) -> str:
    info = cl.user_info(user_id)
    return str(getattr(info, "username", "") or "").lower()


async def gc_command_listener(app: Application) -> None:
    logger.info("[%s] GC Command Listener running for @%s...", BRAND_MARK, STATE.controller_ig)
    while True:
        try:
            if STATE.is_logged_in and STATE.ig_client and STATE.active_gc and STATE.active_gc.is_admin:
                tid = STATE.active_gc.thread_id
                msgs = await asyncio.to_thread(_sync_fetch_thread_messages, STATE.ig_client, tid)

                for mid, uid, txt in reversed(msgs):
                    if mid in STATE.processed_msg_ids:
                        continue
                    STATE.processed_msg_ids.add(mid)
                    if len(STATE.processed_msg_ids) > 400:
                        STATE.processed_msg_ids.pop()

                    if not txt.startswith("/"):
                        continue

                    sender = await asyncio.to_thread(_sync_lookup_username, STATE.ig_client, uid)
                    if sender != STATE.controller_ig:
                        continue

                    low = txt.lower()
                    if low.startswith("/ping"):
                        await send_gc_message(tid, ping_text())
                    elif low.startswith("/play "):
                        query = txt[6:].strip()
                        song = await search_jiosaavn_song(query)
                        if song:
                            await play_full_clear(song["url"], song["title"], boost=2.2)
                            await send_gc_message(tid, f"{BRAND_MARK} Playing full clear track: {song['title']}")
                        else:
                            await send_gc_message(tid, f"{BRAND_MARK} Song not found: {query}")
                    elif low.startswith("/stop"):
                        await stop_current_audio()
                        await send_gc_message(tid, f"{BRAND_MARK} Audio playback stopped.")
                    elif low.startswith("/replay"):
                        try:
                            msg = await replay_full()
                            await send_gc_message(tid, f"{BRAND_MARK} {msg}")
                        except Exception as exc:
                            await send_gc_message(tid, f"{BRAND_MARK} {exc}")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if is_auth_rejection(exc):
                STATE.is_logged_in = False
                STATE.auth_hold = True
                STATE.last_status_note = f"AUTH_HOLD: {type(exc).__name__}"
                return
            await asyncio.sleep(2.0)

        await asyncio.sleep(1.5)


# ==============================================================================
# TELEGRAM COMMANDS, CALLBACKS & AUDIO HANDLERS
# ==============================================================================


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat or not update.message:
        return
    STATE.notified_chats.add(update.effective_chat.id)

    if not STATE.is_logged_in and not STATE.auth_hold and (not STATE.login_task or STATE.login_task.done()):
        STATE.login_task = asyncio.create_task(login_loop(context.application))

    await update.message.reply_text(
        f"╔══════════════════════════════╗\n"
        f"  🔥 *{BRAND_MARK} CONTROL PANEL* 🔥\n"
        f"╚══════════════════════════════╝\n"
        f"✅ *Bot has been successfully started and connected via Session ID!*\n"
        f"👤 *Account:* `@{STATE.logged_in_user or 'Connecting...'}`\n"
        f"👑 *Controller:* `@{STATE.controller_ig}`\n"
        f"🛡️ *Active GC:* `{STATE.active_gc.title if STATE.active_gc else 'None'}`\n"
        f"🎵 *Commands:* `/play <song>`, `/stop`, `/replay`, `/ping`, `/status`",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=main_keyboard(),
    )


async def ping_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    await update.message.reply_text(
        f"═══ {BRAND_MARK} ═══\n🏓 *{ping_text()}*",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=main_keyboard(),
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

    await play_full_clear(song["url"], song["title"], boost=2.2)
    if STATE.active_gc and STATE.active_gc.is_admin:
        await send_gc_message(STATE.active_gc.thread_id, f"{BRAND_MARK} Playing full clear track: {song['title']}")

    await update.message.reply_text(
        f"═══ {BRAND_MARK} ═══\n🎶 *Playing Full Clear Track:* `{song['title']}`",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=main_keyboard(),
    )


async def stop_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    await stop_current_audio()
    await update.message.reply_text(
        f"{BRAND_MARK} ⏹️ *Audio playback stopped.*",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=main_keyboard(),
    )


async def replay_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    try:
        msg = await replay_full()
        await update.message.reply_text(
            f"{BRAND_MARK} 🔄 *{msg}*",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=main_keyboard(),
        )
    except Exception as exc:
        await update.message.reply_text(f"{BRAND_MARK} ❌ {exc}")


async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    streaming = bool(STATE.audio_proc and STATE.audio_proc.returncode is None)
    await update.message.reply_text(
        f"╔══════════════════════════════╗\n"
        f"  ⚡ *{BRAND_MARK} SYSTEM STATUS* ⚡\n"
        f"╚══════════════════════════════╝\n"
        f"📡 *Logged In:* `{STATE.is_logged_in}` (`@{STATE.logged_in_user or 'N/A'}`)\n"
        f"📌 *Note:* `{STATE.last_status_note}`\n"
        f"👑 *Controller:* `@{STATE.controller_ig}`\n"
        f"🛡️ *Active Admin GC:* `{STATE.active_gc.title if STATE.active_gc else 'None'}`\n"
        f"🎶 *Track:* `{STATE.current_label}`\n"
        f"🔊 *Streaming:* `{streaming}`",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=main_keyboard(),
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
            if not gc.is_admin:
                await query.message.reply_text(f"{BRAND_MARK} ❌ `{gc.title}` is not an admin GC.")
                return
            STATE.active_gc = gc
            await send_gc_message(
                gc.thread_id,
                f"{BRAND_MARK} Bot has been successfully started and connected via Session ID! Active GC: {gc.title}",
            )
            await query.message.reply_text(
                f"{BRAND_MARK} ✅ Active Admin GC set to *{gc.title}*",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=main_keyboard(),
            )
    elif data == "gc:refresh":
        if STATE.ig_client and STATE.is_logged_in:
            _, _, gcs = await asyncio.to_thread(_sync_connect_and_list_gcs, STATE.session_id)
            STATE.gcs = gcs
            await query.message.reply_text(
                f"{BRAND_MARK} 🔄 Refreshed! Found `{len(gcs)}` GCs.",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=main_keyboard(),
            )
    elif data == "act:ping":
        await query.message.reply_text(f"{BRAND_MARK} 🏓 *{ping_text()}*", parse_mode=ParseMode.MARKDOWN, reply_markup=main_keyboard())
    elif data == "act:stop":
        await stop_current_audio()
        await query.message.reply_text(f"{BRAND_MARK} ⏹️ *Audio playback stopped.*", parse_mode=ParseMode.MARKDOWN, reply_markup=main_keyboard())
    elif data == "act:replay":
        try:
            msg = await replay_full()
            await query.message.reply_text(f"{BRAND_MARK} 🔄 *{msg}*", parse_mode=ParseMode.MARKDOWN, reply_markup=main_keyboard())
        except Exception as exc:
            await query.message.reply_text(f"{BRAND_MARK} ❌ {exc}")
    elif data == "act:status":
        await query.message.reply_text(
            f"{BRAND_MARK} GC: `{STATE.active_gc.title if STATE.active_gc else 'None'}` | Track: `{STATE.current_label}`",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=main_keyboard(),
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

    await play_full_clear(temp_path, label, boost=2.6)
    if STATE.active_gc and STATE.active_gc.is_admin:
        await send_gc_message(STATE.active_gc.thread_id, f"{BRAND_MARK} Playing full clear recording: {label}")
    await update.message.reply_text(
        f"═══ {BRAND_MARK} ═══\n🔊 *Playing Full Clear Recording:* `{label}`",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=main_keyboard(),
    )


async def post_init(app: Application) -> None:
    STATE.login_task = asyncio.create_task(login_loop(app))


async def on_telegram_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error("Telegram update error: %s", context.error)


def main() -> None:
    if not BOT_TOKEN:
        logger.error("BOT_TOKEN missing.")
        sys.exit(1)

    app = ApplicationBuilder().token(BOT_TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("ping", ping_cmd))
    app.add_handler(CommandHandler("play", play_cmd))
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
    app.add_error_handler(on_telegram_error)
    print(f"{BRAND_MARK} Bot has been successfully started and connected via Session ID!")
    app.run_polling(drop_pending_updates=False)


if __name__ == "__main__":
    main()
