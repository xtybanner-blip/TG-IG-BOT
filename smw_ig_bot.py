import asyncio
import json
import logging
import os
import random
import re
import sys
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from playwright.async_api import (
    Browser,
    BrowserContext,
    Error as PlaywrightError,
    Page,
    Playwright,
    TimeoutError as PlaywrightTimeoutError,
    async_playwright,
)

try:
    from playwright_stealth import stealth_async as _external_stealth_async
except Exception:
    _external_stealth_async = None


async def stealth_async(page: Page) -> None:
    if _external_stealth_async is not None:
        try:
            await _external_stealth_async(page)
            return
        except Exception:
            pass
    try:
        await page.add_init_script(
            """
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
            window.chrome = window.chrome || { runtime: {} };
            Object.defineProperty(navigator, 'languages', { get: () => ['en-US', 'en'] });
            Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
            """
        )
    except Exception:
        pass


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
# 𝗦𝗠𝗪🚩 CONFIGURATION & CONSTANTS
# ==============================================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "9288421952:AAH_2XoFSY7c60cNbZkXl7iqk0igt09TSEc").strip()
REQUIRED_PASSWORD = os.getenv("BOT_PASSWORD", "SMW295").strip()

BRAND_MARK = "𝗦𝗠𝗪🚩"
APP_NAME = f"{BRAND_MARK} TURBO"
APP_VERSION = "3.2.1-SMW"
OWNER_TAG = BRAND_MARK
FLAG_ICON = "🚩"

INSTAGRAM_BASE_URL = "https://www.instagram.com/"
LOGIN_URL = "https://www.instagram.com/accounts/login/"
INBOX_URL = "https://www.instagram.com/direct/inbox/"
DIRECT_THREAD_PREFIX = "https://www.instagram.com/direct/t/"

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/122.0.0.0 Safari/537.36"
)

MOBILE_USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 13; Pixel 7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/122.0.0.0 Mobile Safari/537.36"
)

DEFAULT_BROWSER_ARGS: List[str] = [
    "--no-sandbox",
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--disable-extensions",
    "--disable-background-networking",
    "--disable-background-timer-throttling",
    "--disable-backgrounding-occluded-windows",
    "--disable-breakpad",
    "--disable-component-extensions-with-background-pages",
    "--disable-features=TranslateUI,BlinkGenPropertyTrees",
    "--disable-hang-monitor",
    "--disable-ipc-flooding-protection",
    "--disable-popup-blocking",
    "--disable-prompt-on-repost",
    "--disable-renderer-backgrounding",
    "--disable-sync",
    "--enable-automation",
    "--metrics-recording-only",
    "--mute-audio",
    "--no-first-run",
    "--safebrowsing-disable-auto-update",
]

BLOCKED_RESOURCE_TYPES = {
    "image",
    "media",
    "font",
    "stylesheet",
    "manifest",
    "other",
}

POPUP_DISMISS_LABELS: List[str] = [
    "Allow all cookies",
    "Allow essential and optional cookies",
    "Only allow essential cookies",
    "Decline optional cookies",
    "Accept All",
    "Accept all",
    "Not now",
    "Not Now",
    "Turn On",
    "Save Info",
    "Save info",
    "Cancel",
]

EMOJI_POOL: List[str] = [
    "🚩",
    "🔥",
    "⚡",
    "✨",
    "💀",
    "🚀",
    "💥",
    "💎",
    "👑",
    "👾",
    "🎯",
    "🖤",
    "🌪️",
    "⚔️",
    "🔱",
    "🔋",
]

DEFAULT_MIN_DELAY = 0.25
DEFAULT_MAX_DELAY = 0.55
DEFAULT_NAV_TIMEOUT_MS = 60000
DEFAULT_ACTION_TIMEOUT_MS = 20000
DEFAULT_PAGE_TIMEOUT_MS = 25000
REPORT_EVERY_N_MESSAGES = 25

# Conversation / Session Steps
STEP_AWAITING_PASSWORD = "awaiting_password"
STEP_CHOOSING_LOGIN_MODE = "choosing_login_mode"
STEP_AWAITING_SESSIONID = "awaiting_sessionid"
STEP_AWAITING_USERNAME = "awaiting_username"
STEP_AWAITING_PASSWORD_INPUT = "awaiting_password_input"
STEP_AWAITING_TARGET_GC = "awaiting_target_gc"
STEP_AWAITING_USER_MSG = "awaiting_user_msg"
STEP_AWAITING_THREADS = "awaiting_threads"
STEP_AWAITING_HEADLESS = "awaiting_headless"
STEP_LOGGING_IN = "logging_in"
STEP_RUNNING = "running"

# ==============================================================================
# LOGGING SETUP
# ==============================================================================


def configure_logging() -> logging.Logger:
    logger = logging.getLogger("SMW-IG-TURBO")
    if logger.handlers:
        return logger

    logger.setLevel(logging.INFO)
    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setLevel(logging.INFO)
    stream_handler.setFormatter(formatter)
    logger.addHandler(stream_handler)

    try:
        log_dir = os.environ.get("SMW_BOT_LOG_DIR", "").strip()
        if log_dir:
            os.makedirs(log_dir, exist_ok=True)
            log_path = os.path.join(log_dir, "smw_botig.log")
            file_handler = logging.FileHandler(log_path, encoding="utf-8")
            file_handler.setLevel(logging.INFO)
            file_handler.setFormatter(formatter)
            logger.addHandler(file_handler)
    except Exception as exc:
        logger.warning("Could not initialize file logger: %s", exc)

    return logger


logger = configure_logging()

# ==============================================================================
# DATA MODELS & ISOLATED USER SESSIONS
# ==============================================================================


@dataclass
class ThreadStats:
    thread_id: int
    sent_count: int = 0
    error_count: int = 0
    reconnect_count: int = 0
    connected: bool = False
    last_payload: str = ""
    last_error: str = ""
    started_at: float = field(default_factory=time.time)
    last_sent_at: Optional[float] = None


@dataclass
class BotSession:
    session_key: str
    user_id: int
    chat_id: int
    step: str = STEP_AWAITING_PASSWORD
    login_mode: Optional[str] = None
    session_id: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None
    target_url: Optional[str] = None
    user_msg: str = ""
    threads: int = 1
    headless: bool = True
    running: bool = False
    gc_connected: bool = False
    created_at: float = field(default_factory=time.time)
    started_at: Optional[float] = None
    pw: Optional[Playwright] = None
    browser: Optional[Browser] = None
    context: Optional[BrowserContext] = None
    page: Optional[Page] = None
    storage_state: Optional[Dict[str, Any]] = None
    tasks: List[asyncio.Task] = field(default_factory=list)
    thread_stats: Dict[int, ThreadStats] = field(default_factory=dict)
    failed_attempts: int = 0

    def total_sent(self) -> int:
        return sum(st.sent_count for st in self.thread_stats.values())

    def total_errors(self) -> int:
        return sum(st.error_count for st in self.thread_stats.values())

    def uptime_seconds(self) -> float:
        anchor = self.started_at if self.started_at else self.created_at
        return max(0.0, time.time() - anchor)


SESSIONS: Dict[str, BotSession] = {}


def make_session_key(user_id: int, chat_id: int) -> str:
    return f"{user_id}:{chat_id}"


def get_session(update: Update) -> Optional[BotSession]:
    user = update.effective_user
    chat = update.effective_chat
    if not user or not chat:
        return None
    return SESSIONS.get(make_session_key(user.id, chat.id))


# ==============================================================================
# TEXT & URL UTILITIES
# ==============================================================================


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def format_duration(seconds: float) -> str:
    total = int(max(0, seconds))
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0:
        return f"{hrs}h {mins}m {secs}s"
    if mins > 0:
        return f"{mins}m {secs}s"
    return f"{secs}s"


def escape_markdown_inline(text: str) -> str:
    return text.replace("`", "'")


def pick_emoji(pool: Optional[List[str]] = None) -> str:
    candidates = pool if pool else EMOJI_POOL
    if not candidates:
        return FLAG_ICON
    return random.choice(candidates)


def format_user_msg(user_text: str, emoji_pool: Optional[List[str]] = None) -> str:
    clean_text = user_text.strip()
    if not clean_text:
        return ""
    edge_emoji = pick_emoji(emoji_pool)
    mid_emoji = pick_emoji(emoji_pool)
    if len(clean_text) >= 4 and " " in clean_text:
        parts = clean_text.split(" ")
        pivot = max(1, len(parts) // 2)
        left = " ".join(parts[:pivot])
        right = " ".join(parts[pivot:])
        return f"{BRAND_MARK} {edge_emoji} {left} {mid_emoji} {right} {edge_emoji} {BRAND_MARK}"
    return f"{BRAND_MARK} {edge_emoji} {clean_text} {mid_emoji} {BRAND_MARK}"


def build_gc_connected_msg(user_id: int, threads: int) -> str:
    return f"{BRAND_MARK} Instagram GC Connected ⚡ | User: {user_id} | Threads: {threads} {BRAND_MARK}"


def extract_thread_id(raw: str) -> Optional[str]:
    match = re.search(r"/direct/t/(\d+)", raw)
    if match:
        return match.group(1)
    stripped = raw.strip().strip("/")
    if stripped.isdigit():
        return stripped
    return None


def normalize_gc_target(raw_input: str) -> str:
    val = (raw_input or "").strip()
    if not val:
        return ""
    if val.startswith("http://") or val.startswith("https://"):
        if not val.endswith("/"):
            return f"{val}/"
        return val
    if val.startswith("/direct/t/"):
        full = f"https://www.instagram.com{val}"
        return full if full.endswith("/") else f"{full}/"
    if val.startswith("direct/t/"):
        full = f"https://www.instagram.com/{val}"
        return full if full.endswith("/") else f"{full}/"
    if val.isdigit():
        return f"{DIRECT_THREAD_PREFIX}{val}/"
    thread_id = extract_thread_id(val)
    if thread_id:
        return f"{DIRECT_THREAD_PREFIX}{thread_id}/"
    return val


def is_valid_target_url(url: str) -> bool:
    if not url:
        return False
    return url.startswith("https://www.instagram.com/") or url.startswith(
        "http://www.instagram.com/"
    )


def parse_boolean_choice(raw: str, default: bool = True) -> bool:
    normalized = (raw or "").strip().lower()
    if not normalized or normalized == "skip":
        return default
    if normalized in {"no", "n", "false", "0", "off", "disable", "disabled"}:
        return False
    if normalized in {"yes", "y", "true", "1", "on", "enable", "enabled"}:
        return True
    return default


def parse_thread_count(raw: str, default: int = 1, max_threads: int = 16) -> Optional[int]:
    normalized = (raw or "").strip().lower()
    if not normalized or normalized == "skip":
        return default
    if not normalized.isdigit():
        return None
    value = int(normalized)
    if value < 1 or value > max_threads:
        return None
    return value


def safe_json_dumps(data: Dict[str, Any]) -> str:
    try:
        return json.dumps(data, indent=2, ensure_ascii=False, default=str)
    except Exception:
        return str(data)


# ==============================================================================
# PLAYWRIGHT BROWSER & INSTAGRAM AUTOMATION HELPERS
# ==============================================================================


async def safe_sleep(seconds: float) -> None:
    if seconds > 0:
        await asyncio.sleep(seconds)


async def dismiss_optional_popups(page: Page, max_passes: int = 2) -> int:
    dismissed = 0
    for _ in range(max_passes):
        pass_clicks = 0
        for label in POPUP_DISMISS_LABELS:
            try:
                btn = page.get_by_role("button", name=label)
                count = await btn.count()
                if count > 0:
                    await btn.first.click(timeout=1200)
                    dismissed += 1
                    pass_clicks += 1
                    await safe_sleep(0.25)
            except PlaywrightError:
                continue
            except Exception:
                continue
        if pass_clicks == 0:
            break
    return dismissed


async def apply_turbo_routing(page: Page) -> None:
    async def _route_handler(route) -> None:
        try:
            req = route.request
            res_type = req.resource_type
            url = req.url or ""
            if res_type in BLOCKED_RESOURCE_TYPES:
                await route.abort()
                return
            if any(
                tracker in url
                for tracker in (
                    "google-analytics.com",
                    "googletagmanager.com",
                    "doubleclick.net",
                    "fbevents.js",
                )
            ):
                await route.abort()
                return
            await route.continue_()
        except PlaywrightError:
            pass
        except Exception:
            pass

    try:
        await page.route("**/*", _route_handler)
    except PlaywrightError as exc:
        logger.warning("Failed to attach turbo route handler: %s", exc)


async def configure_page_defaults(page: Page, apply_stealth: bool = True) -> None:
    page.set_default_timeout(DEFAULT_PAGE_TIMEOUT_MS)
    page.set_default_navigation_timeout(DEFAULT_NAV_TIMEOUT_MS)
    if apply_stealth:
        try:
            await stealth_async(page)
        except Exception as exc:
            logger.warning("Stealth setup warning: %s", exc)
    await apply_turbo_routing(page)


async def create_browser_stack(
    headless: bool,
    storage_state: Optional[Dict[str, Any]] = None,
    user_agent: str = DEFAULT_USER_AGENT,
) -> Tuple[Playwright, Browser, BrowserContext, Page]:
    pw = await async_playwright().start()
    try:
        browser = await pw.chromium.launch(
            headless=headless,
            args=DEFAULT_BROWSER_ARGS,
        )
        context_kwargs: Dict[str, Any] = {
            "user_agent": user_agent,
            "viewport": {"width": 1280, "height": 800},
            "ignore_https_errors": True,
        }
        if storage_state:
            context_kwargs["storage_state"] = storage_state

        context = await browser.new_context(**context_kwargs)
        page = await context.new_page()
        await configure_page_defaults(page, apply_stealth=True)
        return pw, browser, context, page
    except Exception:
        try:
            await pw.stop()
        except Exception:
            pass
        raise


async def inject_sessionid_cookie(context: BrowserContext, session_id: str) -> None:
    cleaned_id = session_id.strip()
    if cleaned_id.startswith("sessionid="):
        cleaned_id = cleaned_id.split("=", 1)[1].strip()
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


async def perform_credentials_login(
    page: Page,
    username: str,
    password: str,
    update: Update,
) -> None:
    await page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=DEFAULT_NAV_TIMEOUT_MS)
    await safe_sleep(2.5)
    await dismiss_optional_popups(page)

    user_input = page.locator(
        'input[name="username"], input[autocomplete="username"], input[type="text"]'
    ).first
    pass_input = page.locator(
        'input[name="password"], input[autocomplete="current-password"], input[type="password"]'
    ).first

    await user_input.wait_for(state="visible", timeout=25000)
    await user_input.click()
    await user_input.fill(username)
    await safe_sleep(0.35)

    await pass_input.wait_for(state="visible", timeout=25000)
    await pass_input.click()
    await pass_input.fill(password)
    await safe_sleep(0.35)

    submit_btn = page.locator(
        'button[type="submit"], div[role="button"]:has-text("Log in")'
    ).first
    await submit_btn.click()

    await safe_sleep(5.0)
    await dismiss_optional_popups(page)

    current_url = page.url or ""
    if "challenge" in current_url or "two_factor" in current_url:
        try:
            await update.effective_message.reply_text(
                f"═══ {BRAND_MARK} ═══\n"
                f"🔐 *{BRAND_MARK} Security Alert:* 2FA / Challenge detected:\n`{current_url}`\n"
                f"═══════════════════",
                parse_mode=ParseMode.MARKDOWN,
            )
        except Exception:
            pass

    if await user_input.count() > 0:
        try:
            if await user_input.is_visible():
                raise RuntimeError(
                    "Login did not complete. Please verify credentials or security check."
                )
        except PlaywrightError:
            pass


async def perform_sessionid_login(page: Page, context: BrowserContext, session_id: str) -> None:
    await page.goto(
        INSTAGRAM_BASE_URL,
        wait_until="domcontentloaded",
        timeout=DEFAULT_NAV_TIMEOUT_MS,
    )
    await inject_sessionid_cookie(context, session_id)
    await page.goto(
        INSTAGRAM_BASE_URL,
        wait_until="domcontentloaded",
        timeout=DEFAULT_NAV_TIMEOUT_MS,
    )
    await safe_sleep(2.5)
    await dismiss_optional_popups(page)

    current_url = page.url or ""
    if "/accounts/login" in current_url or current_url.rstrip("/").endswith("login"):
        raise RuntimeError("Session ID is invalid or expired.")


async def login_and_prepare_session(session: BotSession, update: Update) -> None:
    mode = session.login_mode
    headless = session.headless

    pw, browser, context, page = await create_browser_stack(
        headless=headless,
        storage_state=None,
        user_agent=DEFAULT_USER_AGENT,
    )

    session.pw = pw
    session.browser = browser
    session.context = context
    session.page = page

    if mode == "sessionid":
        if not session.session_id:
            raise RuntimeError("Session ID is missing.")
        await perform_sessionid_login(page, context, session.session_id)
    else:
        if not session.username or not session.password:
            raise RuntimeError("Username or password is missing.")
        await perform_credentials_login(page, session.username, session.password, update)

    try:
        session.storage_state = await context.storage_state()
    except PlaywrightError as exc:
        logger.warning("Could not capture storage_state: %s", exc)
        session.storage_state = None

    try:
        await page.close()
    except Exception:
        pass
    session.page = None


async def locate_message_textbox(page: Page):
    selectors = [
        'div[role="textbox"][contenteditable="true"]',
        'div[role="textbox"]',
        'textarea[placeholder*="Message"]',
        'div[aria-label*="Message"][contenteditable="true"]',
    ]
    for sel in selectors:
        loc = page.locator(sel)
        if await loc.count() > 0:
            return loc.last
    return page.locator('div[role="textbox"]').last


async def ensure_on_target_thread(page: Page, target_url: str) -> None:
    current = page.url or ""
    normalized_current = current.rstrip("/")
    normalized_target = target_url.rstrip("/")
    if normalized_current != normalized_target:
        await page.goto(
            target_url,
            wait_until="domcontentloaded",
            timeout=DEFAULT_NAV_TIMEOUT_MS,
        )
        await safe_sleep(2.0)
        await dismiss_optional_popups(page)


async def send_single_ig_message(page: Page, msg_box, payload: str) -> None:
    await msg_box.click()
    await msg_box.fill(payload)
    await page.keyboard.press("Enter")


# ==============================================================================
# MESSAGE LOOP WORKER & SESSION LIFECYCLE
# ==============================================================================


async def send_loop_worker(
    session: BotSession,
    stats: ThreadStats,
    target_url: str,
    chat_id: int,
    app: Application,
) -> None:
    context: Optional[BrowserContext] = None
    page: Optional[Page] = None

    logger.info(
        "Starting %s worker thread=%d key=%s target=%s",
        BRAND_MARK,
        stats.thread_id,
        session.session_key,
        target_url,
    )

    try:
        if not session.browser:
            raise RuntimeError("Browser instance unavailable.")

        if stats.thread_id > 1:
            await safe_sleep(min(4.0, (stats.thread_id - 1) * 0.35))

        context = await session.browser.new_context(
            storage_state=session.storage_state,
            user_agent=DEFAULT_USER_AGENT,
            viewport={"width": 1280, "height": 800},
            ignore_https_errors=True,
        )
        page = await context.new_page()
        await configure_page_defaults(page, apply_stealth=True)

        while session.running:
            try:
                await ensure_on_target_thread(page, target_url)
                msg_box = await locate_message_textbox(page)
                await msg_box.wait_for(state="visible", timeout=DEFAULT_ACTION_TIMEOUT_MS)
                await msg_box.click()

                if not stats.connected:
                    stats.connected = True
                    if stats.thread_id == 1 and not session.gc_connected:
                        session.gc_connected = True
                        connect_text = build_gc_connected_msg(session.user_id, session.threads)
                        try:
                            await send_single_ig_message(page, msg_box, connect_text)
                            stats.sent_count += 1
                            stats.last_payload = connect_text
                            stats.last_sent_at = time.time()
                            await safe_sleep(0.4)
                        except Exception as conn_exc:
                            logger.warning("Could not send GC connect banner: %s", conn_exc)
                        try:
                            await app.bot.send_message(
                                chat_id=chat_id,
                                text=(
                                    f"═══ {BRAND_MARK} ═══\n"
                                    f"✅ *{BRAND_MARK} Instagram GC Connected!*\n"
                                    f"🎯 *Target:* `{target_url}`\n"
                                    f"💬 *Connect Notice Sent:* `{escape_markdown_inline(connect_text)}`\n"
                                    f"═══════════════════"
                                ),
                                parse_mode=ParseMode.MARKDOWN,
                            )
                        except Exception:
                            pass

                while session.running:
                    user_text = session.user_msg
                    if not user_text:
                        await safe_sleep(0.3)
                        continue

                    msg_box = await locate_message_textbox(page)
                    payload = format_user_msg(user_text)
                    await send_single_ig_message(page, msg_box, payload)

                    stats.sent_count += 1
                    stats.last_payload = payload
                    stats.last_sent_at = time.time()

                    if stats.thread_id == 1 and stats.sent_count % REPORT_EVERY_N_MESSAGES == 0:
                        try:
                            await app.bot.send_message(
                                chat_id=chat_id,
                                text=(
                                    f"═══ {BRAND_MARK} LIVE PULSE ═══\n"
                                    f"⚡ *Thread #{stats.thread_id} Sent:* `{stats.sent_count}`\n"
                                    f"🔥 *Total Sent:* `{session.total_sent()}`\n"
                                    f"💬 *Latest:* {payload}\n"
                                    f"══════════════════════"
                                ),
                                parse_mode=ParseMode.MARKDOWN,
                            )
                        except Exception as notify_exc:
                            logger.debug("Progress notification skipped: %s", notify_exc)

                    delay = random.uniform(DEFAULT_MIN_DELAY, DEFAULT_MAX_DELAY)
                    await safe_sleep(delay)

            except asyncio.CancelledError:
                raise
            except (PlaywrightTimeoutError, PlaywrightError) as pw_exc:
                stats.error_count += 1
                stats.reconnect_count += 1
                stats.last_error = str(pw_exc)[:120]
                logger.warning(
                    "%s worker thread=%d transient browser issue: %s",
                    BRAND_MARK,
                    stats.thread_id,
                    stats.last_error,
                )
                await safe_sleep(1.5)
            except Exception as exc:
                stats.error_count += 1
                stats.last_error = str(exc)[:120]
                logger.error(
                    "%s worker thread=%d unexpected error: %s",
                    BRAND_MARK,
                    stats.thread_id,
                    stats.last_error,
                )
                await safe_sleep(1.5)

    except asyncio.CancelledError:
        logger.info("%s worker thread=%d cancelled.", BRAND_MARK, stats.thread_id)
    finally:
        if page:
            try:
                await page.close()
            except Exception:
                pass
        if context:
            try:
                await context.close()
            except Exception:
                pass
        logger.info(
            "%s worker thread=%d stopped (sent=%d, errors=%d).",
            BRAND_MARK,
            stats.thread_id,
            stats.sent_count,
            stats.error_count,
        )


async def cleanup_session(session_key: str) -> None:
    session = SESSIONS.get(session_key)
    if not session:
        return

    logger.info("Cleaning up %s session key=%s", BRAND_MARK, session_key)
    session.running = False
    session.gc_connected = False

    for task in session.tasks:
        if not task.done():
            task.cancel()

    if session.tasks:
        await asyncio.gather(*session.tasks, return_exceptions=True)
    session.tasks.clear()

    for obj in (session.page, session.context, session.browser):
        if obj is not None:
            try:
                await obj.close()
            except Exception as exc:
                logger.debug("Error closing browser object: %s", exc)

    session.page = None
    session.context = None
    session.browser = None

    if session.pw is not None:
        try:
            await session.pw.stop()
        except Exception as exc:
            logger.debug("Error stopping playwright: %s", exc)
        session.pw = None

    SESSIONS.pop(session_key, None)


# ==============================================================================
# KEYBOARD & MESSAGE BUILDERS
# ==============================================================================


def build_login_mode_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(f"{BRAND_MARK} Username + Pass", callback_data="mode:creds"),
                InlineKeyboardButton(f"{BRAND_MARK} Session ID", callback_data="mode:sessionid"),
            ],
            [
                InlineKeyboardButton(f"{BRAND_MARK} Reset Session", callback_data="action:cancel"),
            ],
        ]
    )


def build_running_control_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(f"{BRAND_MARK} Live Stats", callback_data="action:stats"),
                InlineKeyboardButton(f"{BRAND_MARK} Stop Loop", callback_data="action:stop"),
            ]
        ]
    )


def build_session_status_text(session: BotSession) -> str:
    state_label = "RUNNING 🔥" if session.running else f"STEP ({session.step})"
    ig_conn_label = "CONNECTED ✅" if session.gc_connected else "CONNECTING ⏳"
    target_display = session.target_url or "Not set"
    msg_display = escape_markdown_inline(session.user_msg or "Not set")
    sample_display = format_user_msg(session.user_msg) if session.user_msg else "N/A"
    return (
        f"╔══════════════════════╗\n"
        f"   ⚡ *{BRAND_MARK} STATUS PANEL* ⚡\n"
        f"╚══════════════════════╝\n"
        f"👤 *User ID:* `{session.user_id}`\n"
        f"🚦 *State:* `{state_label}`\n"
        f"📡 *IG GC:* `{ig_conn_label}`\n"
        f"🔑 *Login Mode:* `{session.login_mode or 'N/A'}`\n"
        f"🎯 *Target:* `{target_display}`\n"
        f"📝 *Base Text:* `{msg_display}`\n"
        f"✨ *Sample:* {sample_display}\n"
        f"🧵 *Threads:* `{session.threads}`\n"
        f"👻 *Headless:* `{'yes' if session.headless else 'no'}`\n"
        f"🚀 *Total Sent:* `{session.total_sent()}`\n"
        f"⚠️ *Errors:* `{session.total_errors()}`\n"
        f"⏱️ *Uptime:* `{format_duration(session.uptime_seconds())}`\n"
        f"════════════════════════"
    )


# ==============================================================================
# TELEGRAM COMMAND HANDLERS
# ==============================================================================


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not update.effective_chat or not update.message:
        return
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    key = make_session_key(user_id, chat_id)

    await cleanup_session(key)
    SESSIONS[key] = BotSession(
        session_key=key,
        user_id=user_id,
        chat_id=chat_id,
        step=STEP_AWAITING_PASSWORD,
    )
    await update.message.reply_text(
        f"╔══════════════════════╗\n"
        f"   🔥 *{BRAND_MARK} COMMAND DECK* 🔥\n"
        f"╚══════════════════════╝\n"
        f"🔒 *{BRAND_MARK} Vault Locked*\n"
        f"Enter your access password to launch your isolated session:\n"
        f"Use `/help` anytime to view all *{BRAND_MARK}* commands.",
        parse_mode=ParseMode.MARKDOWN,
    )


async def msg_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat or not update.message:
        return
    session = get_session(update)
    if not session or not session.running:
        await update.message.reply_text(
            f"═══ {BRAND_MARK} ═══\n"
            f"⚠️ No active *{BRAND_MARK}* loop is running.\n"
            f"Send `/start` to begin.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    new_text = " ".join(context.args).strip()
    if not new_text:
        await update.message.reply_text(
            f"═══ {BRAND_MARK} ═══\n"
            f"💬 *Command:* `/msg <text>`\n"
            f"Example: `/msg hello`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    session.user_msg = new_text
    await update.message.reply_text(
        f"═══ {BRAND_MARK} ═══\n"
        f"⚡ *Live Text Updated:* `{escape_markdown_inline(new_text)}`\n"
        f"✨ *Preview:* {format_user_msg(new_text)}\n"
        f"═══════════════════",
        parse_mode=ParseMode.MARKDOWN,
    )


async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat or not update.message:
        return
    session = get_session(update)
    if not session:
        await update.message.reply_text(
            f"═══ {BRAND_MARK} ═══\n"
            f"ℹ️ No active *{BRAND_MARK}* session found.\n"
            f"Send `/start` to launch a session.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return
    await update.message.reply_text(
        build_session_status_text(session),
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=build_running_control_keyboard() if session.running else None,
    )


async def stop_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not update.effective_chat or not update.message:
        return
    key = make_session_key(update.effective_user.id, update.effective_chat.id)
    await cleanup_session(key)
    await update.message.reply_text(
        f"═══ {BRAND_MARK} ═══\n"
        f"🛑 *{BRAND_MARK} Loop & Browser Stopped*\n"
        f"Your isolated session is cleanly closed.",
        parse_mode=ParseMode.MARKDOWN,
    )


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    help_text = (
        f"╔══════════════════════╗\n"
        f"   ⚡ *{BRAND_MARK} COMMANDS* (`{APP_VERSION}`) ⚡\n"
        f"╚══════════════════════╝\n"
        f"• `/start` — Unlock *{BRAND_MARK}* & start a new session\n"
        f"• `/msg <text>` — Change active loop text live\n"
        f"• `/status` — View *{BRAND_MARK}* status, IG GC link & stats\n"
        f"• `/stop` — Stop your active loop & browser\n"
        f"• `/help` — Show this *{BRAND_MARK}* command guide\n"
        f"════════════════════════"
    )
    await update.message.reply_text(help_text, parse_mode=ParseMode.MARKDOWN)


# ==============================================================================
# CALLBACK & TEXT CONVERSATION HANDLERS
# ==============================================================================


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.message or not query.from_user:
        return

    await query.answer()
    user_id = query.from_user.id
    chat_id = query.message.chat_id
    key = make_session_key(user_id, chat_id)
    session = SESSIONS.get(key)
    if not session:
        return

    data = query.data or ""

    if data == "action:cancel":
        await cleanup_session(key)
        await query.message.reply_text(
            f"═══ {BRAND_MARK} ═══\n"
            f"🧹 *{BRAND_MARK} Session Reset*\n"
            f"Send `/start` whenever you are ready.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    if data == "action:stats":
        await query.message.reply_text(
            build_session_status_text(session),
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    if data == "action:stop":
        await cleanup_session(key)
        await query.message.reply_text(
            f"═══ {BRAND_MARK} ═══\n"
            f"🛑 *{BRAND_MARK} Loop & Browser Stopped*",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    if data.startswith("mode:") and session.step == STEP_CHOOSING_LOGIN_MODE:
        mode = data.split(":", 1)[1]
        session.login_mode = mode
        if mode == "sessionid":
            session.step = STEP_AWAITING_SESSIONID
            await query.message.reply_text(
                f"═══ {BRAND_MARK} ═══\n"
                f"🪪 Paste your Instagram `sessionid` below\n"
                f"_(Auto-deleted after capture for your safety)_",
                parse_mode=ParseMode.MARKDOWN,
            )
        else:
            session.step = STEP_AWAITING_USERNAME
            await query.message.reply_text(
                f"═══ {BRAND_MARK} ═══\n"
                f"🔐 Enter your Instagram *Username*:",
                parse_mode=ParseMode.MARKDOWN,
            )


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not update.effective_chat or not update.message:
        return

    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    key = make_session_key(user_id, chat_id)
    session = SESSIONS.get(key)
    if not session:
        await update.message.reply_text(
            f"═══ {BRAND_MARK} ═══\n"
            f"⚡ Send `/start` to initialize *{BRAND_MARK}*.\n"
            f"Send `/help` to view all commands.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    text = (update.message.text or "").strip()
    step = session.step

    # 1. Password gate
    if step == STEP_AWAITING_PASSWORD:
        if text != REQUIRED_PASSWORD:
            session.failed_attempts += 1
            await update.message.reply_text(
                f"═══ {BRAND_MARK} ═══\n"
                f"❌ Invalid password. *{BRAND_MARK}* access denied.",
                parse_mode=ParseMode.MARKDOWN,
            )
            return
        session.step = STEP_CHOOSING_LOGIN_MODE
        await update.message.reply_text(
            f"═══ {BRAND_MARK} ═══\n"
            f"✅ *{BRAND_MARK} Access Granted!*\n"
            f"Choose your Instagram login mode:",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=build_login_mode_keyboard(),
        )
        return

    # 2. SessionID input
    if step == STEP_AWAITING_SESSIONID:
        if not text:
            await update.message.reply_text(
                f"{BRAND_MARK} Please send a valid `sessionid`:",
                parse_mode=ParseMode.MARKDOWN,
            )
            return
        session.session_id = text
        try:
            await update.message.delete()
        except Exception:
            pass
        session.step = STEP_AWAITING_TARGET_GC
        await update.message.reply_text(
            f"═══ {BRAND_MARK} ═══\n"
            f"🎯 Send target GC/chat URL or numeric thread ID:\n"
            f"`https://www.instagram.com/direct/t/123456789/` or `123456789`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    # 3. Username input
    if step == STEP_AWAITING_USERNAME:
        if not text:
            await update.message.reply_text(f"{BRAND_MARK} Username cannot be empty:")
            return
        session.username = text
        session.step = STEP_AWAITING_PASSWORD_INPUT
        await update.message.reply_text(
            f"═══ {BRAND_MARK} ═══\n"
            f"🔑 Enter your Instagram *Password*:",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    # 4. Password input
    if step == STEP_AWAITING_PASSWORD_INPUT:
        if not text:
            await update.message.reply_text(f"{BRAND_MARK} Password cannot be empty:")
            return
        session.password = text
        try:
            await update.message.delete()
        except Exception:
            pass
        session.step = STEP_AWAITING_TARGET_GC
        await update.message.reply_text(
            f"═══ {BRAND_MARK} ═══\n"
            f"🎯 Send target GC/chat URL or numeric thread ID:\n"
            f"`https://www.instagram.com/direct/t/123456789/` or `123456789`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    # 5. Direct target GC / chat URL or ID
    if step == STEP_AWAITING_TARGET_GC:
        normalized = normalize_gc_target(text)
        if not normalized or not is_valid_target_url(normalized):
            await update.message.reply_text(
                f"═══ {BRAND_MARK} ═══\n"
                f"⚠️ Send a valid GC/chat URL or numeric thread ID:\n"
                f"`https://www.instagram.com/direct/t/123456789/` or `123456789`",
                parse_mode=ParseMode.MARKDOWN,
            )
            return
        session.target_url = normalized
        session.step = STEP_AWAITING_USER_MSG
        await update.message.reply_text(
            f"═══ {BRAND_MARK} ═══\n"
            f"💬 Enter message text to send (Example: `hello`):",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    # 6. Message text input
    if step == STEP_AWAITING_USER_MSG:
        if not text:
            await update.message.reply_text(f"{BRAND_MARK} Message text cannot be empty:")
            return
        session.user_msg = text
        session.step = STEP_AWAITING_THREADS
        await update.message.reply_text(
            f"═══ {BRAND_MARK} ═══\n"
            f"🧵 Enter thread count (`1-16`, default `1`):",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    # 7. Threads count input
    if step == STEP_AWAITING_THREADS:
        parsed_threads = parse_thread_count(text, default=1, max_threads=16)
        if parsed_threads is None:
            await update.message.reply_text(
                f"{BRAND_MARK} Enter a valid number (`1-16`) or `skip`:",
                parse_mode=ParseMode.MARKDOWN,
            )
            return
        session.threads = parsed_threads
        session.step = STEP_AWAITING_HEADLESS
        await update.message.reply_text(
            f"═══ {BRAND_MARK} ═══\n"
            f"👻 Headless mode? (`yes`/`no`, default `yes`):",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    # 8. Headless mode input -> Login & Start Loop
    if step == STEP_AWAITING_HEADLESS:
        session.headless = parse_boolean_choice(text, default=True)
        session.step = STEP_LOGGING_IN
        await update.message.reply_text(
            f"═══ {BRAND_MARK} ═══\n"
            f"⚡ Igniting *{BRAND_MARK}* login & turbo engine...",
            parse_mode=ParseMode.MARKDOWN,
        )

        try:
            await login_and_prepare_session(session, update)
            target_url = session.target_url or ""
            thread_count = session.threads
            user_msg = session.user_msg

            session.step = STEP_RUNNING
            session.running = True
            session.gc_connected = False
            session.started_at = time.time()
            session.thread_stats = {}

            tasks: List[asyncio.Task] = []
            for thread_id in range(1, thread_count + 1):
                st = ThreadStats(thread_id=thread_id)
                session.thread_stats[thread_id] = st
                task = asyncio.create_task(
                    send_loop_worker(
                        session=session,
                        stats=st,
                        target_url=target_url,
                        chat_id=chat_id,
                        app=context.application,
                    )
                )
                tasks.append(task)

            session.tasks = tasks

            await update.message.reply_text(
                f"╔══════════════════════╗\n"
                f"   🚀 *{BRAND_MARK} LOOP ENGAGED* 🚀\n"
                f"╚══════════════════════╝\n"
                f"👤 *User ID:* `{user_id}`\n"
                f"🎯 *Target:* `{target_url}`\n"
                f"✨ *Sample:* {format_user_msg(user_msg)}\n"
                f"🧵 *Threads:* `{thread_count}`\n"
                f"════════════════════════\n"
                f"• Use `/msg <text>` or send any text to update live\n"
                f"• Use `/status` to check live stats\n"
                f"• Use `/stop` to terminate your loop",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=build_running_control_keyboard(),
            )
        except Exception as exc:
            logger.error("%s session launch failed for key=%s: %s", BRAND_MARK, key, exc)
            await update.message.reply_text(
                f"═══ {BRAND_MARK} ═══\n"
                f"❌ *Error:* `{escape_markdown_inline(str(exc))}`",
                parse_mode=ParseMode.MARKDOWN,
            )
            await cleanup_session(key)
        return

    # 9. Live message text update while running
    if step == STEP_RUNNING:
        if not text:
            return
        session.user_msg = text
        await update.message.reply_text(
            f"═══ {BRAND_MARK} ═══\n"
            f"⚡ *Live Text Updated:* `{escape_markdown_inline(text)}`\n"
            f"✨ *Preview:* {format_user_msg(text)}\n"
            f"═══════════════════",
            parse_mode=ParseMode.MARKDOWN,
        )
        return


# ==============================================================================
# GLOBAL ERROR & LIFECYCLE HANDLERS
# ==============================================================================


async def global_error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    err = context.error
    logger.error("Unhandled Telegram exception: %s", err)
    if err:
        logger.debug(
            "Traceback:\n%s",
            "".join(traceback.format_exception(type(err), err, err.__traceback__)),
        )
    if isinstance(update, Update) and update.effective_message:
        try:
            await update.effective_message.reply_text(
                f"═══ {BRAND_MARK} ═══\n"
                f"⚠️ A technical error occurred. Use `/stop` or `/start`.",
                parse_mode=ParseMode.MARKDOWN,
            )
        except Exception:
            pass


def register_handlers(app: Application) -> None:
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("msg", msg_cmd))
    app.add_handler(CommandHandler("status", status_cmd))
    app.add_handler(CommandHandler("stop", stop_cmd))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_error_handler(global_error_handler)


def build_application(token: str) -> Application:
    app = ApplicationBuilder().token(token).build()
    register_handlers(app)
    return app


def main() -> None:
    if not BOT_TOKEN:
        logger.error("BOT_TOKEN is missing!")
        sys.exit(1)
    logger.info("Booting %s v%s at %s", APP_NAME, APP_VERSION, now_str())
    app = build_application(BOT_TOKEN)
    print(f"{BRAND_MARK} running (password='{REQUIRED_PASSWORD}', isolated multi-user sessions)...")
    app.run_polling(drop_pending_updates=False)


if __name__ == "__main__":
    main()
