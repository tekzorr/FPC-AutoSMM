"""
AutoSMM — плагин автоматизации SMM-заказов для FunPay Cardinal.
Редакция: @tekzorr (https://t.me/tekzorr)
"""

from __future__ import annotations
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple
if TYPE_CHECKING:
    from cardinal import Cardinal

from urllib.parse import urlparse, parse_qs
from types import SimpleNamespace
from pathlib import Path
import copy
import re
import os
import json
import logging
import threading
import requests
import shutil
import time
import html
import unicodedata

from datetime import datetime, timedelta

from FunPayAPI.updater.events import NewMessageEvent, NewOrderEvent
from FunPayAPI import enums
try:
    from FunPayAPI.types import LotFields as _FPLotFields
except Exception:
    _FPLotFields = None

from telebot import types
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton


# =========================================================
# META / CONSTANTS / GLOBALS
# =========================================================

NAME = "AutoSMM"
VERSION = "1.0.0"
DESCRIPTION = "AutoSMM (редакция @tekzorr): мгновенный hot-reload, умная проверка ссылок, авто-докрут Partial, бонус за отзыв и контроль витрины."
CREDITS = "@tekzorr"
UUID = "a6ccb3f1-3e7b-4984-9e4c-01d3ea7e0ad8"
SETTINGS_PAGE = False

LOGGER_PREFIX = "[AUTO autosmm @tekzorr]"
logger = logging.getLogger("FPC.autosmm")

STORAGE_LOCK = threading.RLock()
CONFIG_LOCK = threading.RLock()
ORDER_LOCKS_GUARD = threading.RLock()
ORDER_EXECUTION_LOCKS: Dict[str, threading.RLock] = {}

ZERO_WIDTH_INVISIBLE_CHARS = {
    ord("\u200b"): None,
    ord("\u200c"): None,
    ord("\u200d"): None,
    ord("\u2060"): None,
    ord("\ufeff"): None,
    ord("\u180e"): None,
    ord("\u200e"): None,
    ord("\u200f"): None,
    ord("\u202a"): None,
    ord("\u202b"): None,
    ord("\u202c"): None,
    ord("\u202d"): None,
    ord("\u202e"): None,
}

def normalize_incoming_text(text: Any) -> str:
    value = str(text or "")
    value = value.translate(ZERO_WIDTH_INVISIBLE_CHARS)
    return value.strip()


def h(value: Any) -> str:
    return html.escape(str(value or ""))


def clean_tg_text(text: Any) -> str:
    value = str(text or "").strip()
    value = re.sub(r"\n{3,}", "\n\n", value)
    return value


def _sanitize_secret_text(text: Any) -> str:
    """Маскирует API-ключи панелей в строках логов, исключений и алертов."""
    value = str(text or "")
    if not value:
        return ""
    value = re.sub(r"(?i)([?&](?:api_)?key=)[^&\s\'\"\)\]]+", r"\1***", value)
    try:
        services_cfg = config.get("services") if isinstance(config, dict) else None
        if isinstance(services_cfg, dict):
            for srv_data in services_cfg.values():
                if not isinstance(srv_data, dict):
                    continue
                secret = str(srv_data.get("api_key") or "").strip()
                if secret and secret != "YOUR_API_KEY" and len(secret) >= 8 and secret in value:
                    value = value.replace(secret, "***")
    except Exception:
        pass
    return value

waiting_for_lots_upload = set()
waiting_for_backup_restore_upload = set()
LOT_PAGE_CONTEXT: Dict[int, int] = {}
LOT_INPUT_STATES: Dict[int, Dict[str, Any]] = {}
LOT_CARD_CONTEXT: Dict[int, Dict[str, Any]] = {}
UI_INPUT_STATES: Dict[int, Dict[str, Any]] = {}
SEARCH_RESULT_CONTEXT: Dict[int, Dict[str, Any]] = {}
ANALYTICS_VIEW_MODES: Dict[Tuple[int, int], str] = {}
DELETE_CONFIRM_GRACE_UNTIL: Dict[int, float] = {}

PLUGIN_FILE_PATH = Path(__file__).resolve()
PLUGIN_DIR = PLUGIN_FILE_PATH.parent
CARDINAL_ROOT = PLUGIN_DIR.parent if PLUGIN_DIR.name.lower() == "plugins" else Path.cwd()

BASE_STORAGE_DIR = CARDINAL_ROOT / "storage" / "AutoSMM"
AUTOSMM_DATA_DIR = str(BASE_STORAGE_DIR)
CONFIG_PATH = str(BASE_STORAGE_DIR / "auto_lots.json")
VALID_LINKS_PATH = str(BASE_STORAGE_DIR / "valid_link.json")
ORDERS_PATH = str(BASE_STORAGE_DIR / "auto_smm_orders.json")
ORDERS_DATA_PATH = str(BASE_STORAGE_DIR / "orders_data.json")
ORDERS_RUNTIME_PATH = str(BASE_STORAGE_DIR / "orders_runtime.json")
AUTOSMM_STATE_PATH = str(BASE_STORAGE_DIR / "auto_smm_state.json")
LOGS_DIR = str(BASE_STORAGE_DIR / "logs")
BACKUPS_DIR = str(BASE_STORAGE_DIR / "backups")
LOG_DIR = LOGS_DIR
AUTOSMM_BACKUPS_DIR = BACKUPS_DIR
LOG_PATH = str(Path(LOGS_DIR) / "auto_smm.log")

LEGACY_CACHE_DIR = CARDINAL_ROOT / "storage" / "cache"
LEGACY_LOGS_DIR = CARDINAL_ROOT / "storage" / "logs"
LEGACY_CONFIG_PATH = str(LEGACY_CACHE_DIR / "auto_lots.json")
LEGACY_ORDERS_PATH = str(LEGACY_CACHE_DIR / "auto_smm_orders.json")
LEGACY_ORDERS_DATA_PATH = str(LEGACY_CACHE_DIR / "orders_data.json")
LEGACY_ORDERS_RUNTIME_PATH = str(LEGACY_CACHE_DIR / "orders_runtime.json")
LEGACY_VALID_LINKS_PATH = str(LEGACY_CACHE_DIR / "valid_link.json")
LEGACY_AUTOSMM_STATE_PATH = str(LEGACY_CACHE_DIR / "auto_smm_state.json")
LEGACY_AUTOSMM_BACKUPS_DIR = str(LEGACY_CACHE_DIR / "autosmm_backups")
LEGACY_LOG_PATH = str(LEGACY_LOGS_DIR / "auto_smm.log")

NESTED_STORAGE_FILE_MAP = {
    CONFIG_PATH: str(BASE_STORAGE_DIR / "config" / "auto_lots.json"),
    VALID_LINKS_PATH: str(BASE_STORAGE_DIR / "config" / "valid_link.json"),
    ORDERS_PATH: str(BASE_STORAGE_DIR / "orders" / "auto_smm_orders.json"),
    ORDERS_DATA_PATH: str(BASE_STORAGE_DIR / "orders" / "orders_data.json"),
    ORDERS_RUNTIME_PATH: str(BASE_STORAGE_DIR / "runtime" / "orders_runtime.json"),
    AUTOSMM_STATE_PATH: str(BASE_STORAGE_DIR / "runtime" / "auto_smm_state.json"),
}

AUTOSMM_LEGACY_FILE_MAP = {
    CONFIG_PATH: LEGACY_CONFIG_PATH,
    VALID_LINKS_PATH: LEGACY_VALID_LINKS_PATH,
    ORDERS_PATH: LEGACY_ORDERS_PATH,
    ORDERS_DATA_PATH: LEGACY_ORDERS_DATA_PATH,
    ORDERS_RUNTIME_PATH: LEGACY_ORDERS_RUNTIME_PATH,
    AUTOSMM_STATE_PATH: LEGACY_AUTOSMM_STATE_PATH,
}

for _autosmm_dir in (AUTOSMM_DATA_DIR, AUTOSMM_BACKUPS_DIR, LOG_DIR):
    os.makedirs(_autosmm_dir, exist_ok=True)

EXPECTED_API_KEY_LENGTH = 60  # стандарт SocPanel v2; AutoSMM рассчитан на панели SocPanel v2


def _atomic_write_json(path: str, data: Any) -> None:
    with STORAGE_LOCK:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        temp_path = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        try:
            with open(temp_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=4)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp_path, path)
            if os.name == "posix":
                fd = os.open(parent or ".", os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
        except Exception as e:
            logger.error(f"{LOGGER_PREFIX} Ошибка при атомарном сохранении {os.path.basename(path)}: {e}")
            if os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except Exception:
                    pass
            raise


def _path_has_content(path_value: str) -> bool:
    try:
        return os.path.exists(path_value) and os.path.getsize(path_value) > 0
    except Exception:
        return os.path.exists(path_value)


def _copy_storage_file_if_needed(new_path: str, old_path: str, copied: List[str], source_label: str) -> None:
    try:
        if _path_has_content(new_path) or not os.path.exists(old_path):
            return
        os.makedirs(os.path.dirname(new_path), exist_ok=True)
        shutil.copy2(old_path, new_path)
        copied.append(f"{os.path.basename(old_path)} -> {os.path.basename(new_path)} ({source_label})")
    except Exception as ex:
        logger.warning(f"{LOGGER_PREFIX} STORAGE MIGRATION: не удалось скопировать {old_path} -> {new_path}: {ex}")


def _migrate_nested_storage_layout_once() -> None:
    """Copy files from nested config/orders/runtime layout into storage/AutoSMM flat layout."""
    copied: List[str] = []
    for new_path, old_path in NESTED_STORAGE_FILE_MAP.items():
        _copy_storage_file_if_needed(new_path, old_path, copied, "nested")
    if copied:
        logger.info(f"{LOGGER_PREFIX} STORAGE MIGRATION: nested -> flat: {', '.join(copied)}")


def _migrate_autosmm_files_from_legacy_if_needed():
    """Copy old AutoSMM files into storage/AutoSMM flat layout once (copy-only)."""
    try:
        os.makedirs(AUTOSMM_DATA_DIR, exist_ok=True)
        os.makedirs(AUTOSMM_BACKUPS_DIR, exist_ok=True)
        os.makedirs(LOG_DIR, exist_ok=True)
        _migrate_nested_storage_layout_once()
        copied: List[str] = []
        storage_root = CARDINAL_ROOT / "storage"
        if storage_root.exists():
            for child in sorted(storage_root.iterdir()):
                if not child.is_dir():
                    continue
                candidate_dir = child / "AutoSMM"
                if candidate_dir.exists() and candidate_dir.resolve() != BASE_STORAGE_DIR.resolve():
                    for new_path in AUTOSMM_LEGACY_FILE_MAP.keys():
                        fname = os.path.basename(new_path)
                        _copy_storage_file_if_needed(new_path, str(candidate_dir / fname), copied, f"storage/{child.name}/AutoSMM")
        for new_path, legacy_path in AUTOSMM_LEGACY_FILE_MAP.items():
            _copy_storage_file_if_needed(new_path, legacy_path, copied, "storage/cache")
        if copied:
            state = {}
            try:
                if os.path.exists(AUTOSMM_STATE_PATH):
                    with open(AUTOSMM_STATE_PATH, "r", encoding="utf-8") as f:
                        loaded_state = json.load(f)
                        if isinstance(loaded_state, dict):
                            state = loaded_state
            except Exception:
                state = {}
            state["legacy_files_migrated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            state["legacy_files_migrated_from"] = "legacy_storage"
            try:
                _atomic_write_json(AUTOSMM_STATE_PATH, state)
            except Exception as ex:
                logger.warning(f"{LOGGER_PREFIX} LEGACY MIGRATION: не удалось записать состояние миграции: {ex}")
            logger.info(f"{LOGGER_PREFIX} LEGACY MIGRATION: скопированы файлы: {', '.join(copied)}")
    except Exception as ex:
        logger.warning(f"{LOGGER_PREFIX} LEGACY MIGRATION FAILED: {ex}")

_migrate_autosmm_files_from_legacy_if_needed()

logger.setLevel(logging.INFO)
if not any(isinstance(handler, logging.FileHandler) and getattr(handler, "baseFilename", None) == os.path.abspath(LOG_PATH) for handler in logger.handlers):
    file_handler = logging.FileHandler(LOG_PATH, encoding="utf-8")
    file_handler.setLevel(logging.ERROR)
    formatter = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

RUNNING = False
IS_STARTED = False
ORDER_CHECK_THREAD = None
AUTO_LOTS_SEND_THREAD = None

orders_info = {}
processed_users = {}
waiting_for_link: Dict[str, Dict] = {}
BUYER_ORDER_SELECTION: Dict[str, str] = {}

BUYER_STATE_WAITING_LINK = "waiting_link"
BUYER_STATE_LINK_PAUSED = "link_paused"
BUYER_STATE_WAITING_CONFIRM = "waiting_confirm"
BUYER_STATE_PANEL_CREATED = "panel_created"
BUYER_STATE_COMPLETED = "completed"
BUYER_STATE_FAILED = "failed"
BUYER_STATE_REFUNDED = "refunded"
BUYER_ACTIVE_PRE_PANEL_STATES = {
    BUYER_STATE_WAITING_LINK,
    BUYER_STATE_LINK_PAUSED,
    BUYER_STATE_WAITING_CONFIRM,
}
BUYER_REFUND_BLOCK_TEXT = "По этому заказу оформлен возврат.\nАвтоматическое выполнение недоступно."
BUYER_PANEL_CREATED_BLOCK_TEXT = "Заказ уже передан в работу.\nИзменить ссылку автоматически нельзя."

bot = None
config = {}
lot_mapping = {}
cardinal_instance = None

DEFAULT_VALID_LINKS = [
    "vk.com",
    "m.vk.com",
    "t.me",
    "telegram.me",
    "instagram.com",
    "tiktok.com",
    "vm.tiktok.com",
    "vt.tiktok.com",
    "youtube.com",
    "youtu.be",
    "twitch.tv",
    "kick.com",
    "twitter.com",
    "x.com",
    "threads.net",
    "facebook.com",
    "fb.com",
    "ok.ru",
    "rutube.ru",
    "dzen.ru",
    "discord.gg",
    "discord.com",
]
LEGACY_DEFAULT_VALID_LINKS = [
    "vk.com",
    "instagram.com",
    "tiktok.com",
    "youtube.com",
    "youtu.be",
    "t.me",
    "twitter.com",
]
VALID_LINKS_MIGRATION_STATE_KEY = "valid_links_defaults_migrated"

AUTOSMM_BACKUP_VERSION = 1
AUTOSMM_BACKUP_FILE_MAP = {
    "auto_lots.json": CONFIG_PATH,
    "auto_smm_orders.json": ORDERS_PATH,
    "orders_data.json": ORDERS_DATA_PATH,
    "orders_runtime.json": ORDERS_RUNTIME_PATH,
    "valid_link.json": VALID_LINKS_PATH,
    "auto_smm_state.json": AUTOSMM_STATE_PATH,
}
AUTOSMM_BACKUP_DEFAULTS = {
    "auto_lots.json": {},
    "auto_smm_orders.json": [],
    "orders_data.json": [],
    "orders_runtime.json": {},
    "valid_link.json": [],
    "auto_smm_state.json": {},
}

DEFAULT_AFTER_PAYMENT_TEMPLATE = """👾 Благодарю за оплату!

🧾 Заказ: #{order_id_funpay}
📦 Лот: {lot_title}

Чтобы запустить выполнение, отправьте ссылку на страницу, пост или профиль.

Ссылка должна начинаться с:
https://

Если пока не готовы отправить ссылку:
!ссылка

Ваши заказы:
!смм"""

DEFAULT_AFTER_CONFIRMATION_TEMPLATE = """🎉 Заказ запущен!

🧾 Заказ FunPay: #{order_id_funpay}
🔢 ID заказа в сервисе: {panel_order_id}
📦 Лот: {lot_title}

🔗 Ссылка:
{link}

Проверить статус:
чек {panel_order_id}

Ваши заказы:
!смм"""

DEFAULT_LINK_CONFIRM_TEMPLATE = """✅ Ссылка получена

🧾 Заказ: #{order_id_funpay}
📦 Лот: {lot_title}

🔗 Ссылка:
{link}

Подтвердите запуск:

+ — запустить
- — изменить ссылку"""

DEFAULT_AFTER_COMPLETED_TEMPLATE = """✅ Заказ выполнен!

🧾 Заказ FunPay: #{order_id_funpay}
🔢 ID заказа в сервисе: {panel_order_id}
📦 Лот: {lot_title}

Пожалуйста, подтвердите выполнение заказа:
https://funpay.com/orders/{order_id_funpay}/

Спасибо за покупку!"""

DEFAULT_BUYER_COMMANDS_TEMPLATE = """📋 Команды AutoSMM

!смм — ваши SMM-заказы
!ссылка — приостановить или продолжить ожидание ссылки
!ссылка НОМЕР — выбрать конкретный заказ

!отмена — запросить отмену заказа, если продавец разрешил автоотмену

чек НОМЕР — проверить статус заказа
рефилл НОМЕР — запросить рефилл, если услуга поддерживает гарантию

НОМЕР — это ID заказа в сервисе или номер заказа FunPay."""

DEFAULT_REVIEW_BONUS_TEMPLATE = """🎁 Спасибо за положительный отзыв!

🧾 Заказ: #{order_id_funpay}
📦 Бонус: +{bonus_quantity} ед.
🔢 ID бонусного заказа: {bonus_order_id}

Бонус уже запущен на вашу ссылку!"""

LEGACY_AFTER_CONFIRMATION_DEFAULTS = {
    """🎉 Ваш заказ успешно оформлен!

🔢 ID заказа в сервисе: {twiboost_id}
🔗 Для отслеживания переходите по ссылке: {link}

📋 Доступные команды:
🔍 чек {twiboost_id} — Проверить статус заказа
🔄 рефилл {twiboost_id} — Запросить рефилл

Если у вас возникнут вопросы, не стесняйтесь обращаться!""",
    """🎉 Ваш заказ успешно оформлен!

🔢 ID заказа в сервисе: {twiboost_id}
🔗 Для отслеживания переходите по ссылке: {link}

📋 Доступные команды:
🔍 чек {twiboost_id} — Проверить статус заказа (выводит информацию о заказе)
🔄 рефилл {twiboost_id} — Запросить рефилл (работает лишь с гарантией - восстанавливает отписанных подписчиков)

Если у вас возникнут вопросы, не стесняйтесь обращаться!""",
    """🎉 Ваш заказ успешно оформлен!

Лот: {lot_title}
🔢 ID заказа в сервисе: {panel_order_id}
🔗 Ссылка: {link}

📋 Доступные команды:
🔍 чек {panel_order_id} — проверить статус заказа
🔄 рефилл {panel_order_id} — запросить рефилл, если услуга поддерживает гарантию
📦 !смм — список заказов
❓ !команды — помощь

Если у вас возникнут вопросы, не стесняйтесь обращаться!""",

}

LEGACY_AFTER_PAYMENT_DEFAULTS = {
    """❤️ Благодарим за оплату!

Чтобы начать накрутку, отправьте корректную ссылку на вашу страницу или пост в социальных сетях. Ссылка должна начинаться с "https://", например:

Пример: https://telegra.ph/Primery-ssylok-11-11

Без правильной ссылки накрутка не будет запущена. Убедитесь, что она ведет на активную страницу, доступную для общего просмотра.""",
    """👾 Благодарю за оплату!

Чтобы начать накрутку, отправьте корректную ссылку на вашу страницу или пост в социальных сетях. Ссылка должна начинаться с "https://", например:

Пример: https://telegra.ph/Primery-ssylok-11-11

Без правильной ссылки накрутка не будет запущена. Убедитесь, что она ведет на активную страницу, доступную для общего просмотра.""",
    """👾 Благодарю за оплату!

Чтобы начать накрутку, отправьте корректную ссылку на вашу страницу или пост в социальных сетях. Ссылка должна начинаться с "https://", например:

Пример: https://telegra.ph/Primery-ssylok-11-11

Без правильной ссылки накрутка не будет запущена.

Команды:
!команды — помощь
!смм — ваши SMM-заказы""",

}

LEGACY_LINK_CONFIRM_DEFAULTS = {
    """✅ Ссылка получена:
{link}

Напишите + чтобы подтвердить, - чтобы изменить ссылку.""",
    """✅ Ссылка получена

Заказ: #{order_id_funpay}
Лот: {lot_title}
Ссылка: {link}

Подтвердите действие:
+ ━ да
- ━ нет""",
}

LEGACY_AFTER_COMPLETED_DEFAULTS = {
    """👾 Ваш заказ успешно завершён!

Лот: {lot_title}
🔢 Номер заказа: {panel_order_id}
🔗 Подтвердите заказ:
https://funpay.com/orders/{order_id_funpay}/

Спасибо за покупку!""",
    """✅ Ваш заказ завершён!

Лот: {lot_title}
🔢 ID заказа в сервисе: {panel_order_id}
📊 Выполнено: {done_quantity}/{total_quantity}

Если результат вас устраивает, пожалуйста, подтвердите выполнение заказа на FunPay.

📦 !смм — ваши SMM-заказы
❓ !команды — помощь""",
}

LEGACY_BUYER_COMMANDS_DEFAULTS = {
    """📋 Команды AutoSMM

!смм — показать ваши SMM-заказы
!ссылка — поставить ожидание ссылки на паузу или продолжить
!ссылка НОМЕР — выбрать конкретный заказ
!отмена — отменить заказ до запуска, если продавец разрешил
чек НОМЕР — проверить статус заказа
рефилл НОМЕР — запросить рефилл, если услуга поддерживает гарантию

Ссылку можно отправить обычным сообщением.
Ссылка должна начинаться с https://.""",
}

INVALID_LINK_SCHEME_TEXT = """❌ Ссылка должна начинаться с https://."""

INVALID_LINK_DOMAIN_TEXT = """❌ Ссылка не принята.

Домен этой ссылки не разрешён продавцом.

Проверьте ссылку и отправьте её ещё раз.
Если ссылка верная — напишите продавцу."""

CONFIRM_REMINDER_TEXT = """⏳ Ссылка ожидает подтверждения.

+ — запустить заказ
- — изменить ссылку

Если пока не готовы подтвердить:
!ссылка"""

ORDER_NOT_FOUND_TEXT = """Заказ не найден или недоступен.

Проверьте номер заказа или напишите:
!смм

Там будут ваши последние SMM-заказы."""

BUYER_CONFIRM_REMINDER_SECONDS = 600
BUYER_LINK_RE = re.compile(r"(https?://\S+)", re.IGNORECASE)
BUYER_CONFIRM_YES_WORDS = {"+", "да", "подтвердить", "подтверждаю", "ок", "окей", "го", "давай", "запускай", "верно", "правильно", "всё верно", "все верно"}
BUYER_CONFIRM_NO_WORDS = {"-", "нет", "изменить", "сменить", "другая ссылка"}
BUYER_AUTO_CANCEL_UNAVAILABLE_TEXT = "Автоматическая отмена недоступна.\nЕсли хотите отменить заказ, напишите продавцу."
BUYER_AUTO_CANCEL_FAILED_TEXT = "Автоматическая отмена недоступна.\nПожалуйста, напишите продавцу."
BUYER_ADD_TRANSPORT_MANUAL_TEXT = """Автоматическая обработка временно остановлена.

Ваш заказ не потерян.
Продавец уведомлён и проверит его вручную.

Пожалуйста, не отправляйте ссылку повторно, чтобы не создать дубль."""
BUYER_LOT_MATCH_MANUAL_TEXT = """Автоматическая обработка временно остановлена.

Ваш заказ не потерян.
Продавец уведомлён и проверит его вручную."""

ACTIVE_PLUGIN_FILENAME = PLUGIN_FILE_PATH.name
OLD_FILES_REMIND_CFG_KEY = "old_files_cleanup_remind_until"
FULL_AUTOSMM_FILE_RE = re.compile(r"(?i)^AutoSMM(?:_(\d+(?:\.\d+)*))?(?:\s*\(\d+\))?\.py(?:c|o)?$")
HELPER_AUTOSMM_FILE_RE = re.compile(r"(?i)^_autosmm_.*\.(?:py|pyc|pyo)$")

REFUND_SYNC_PATTERNS = [
    re.compile(r"вернул[аи]?\s+деньги.*?по\s+заказу\s+#?([A-Z0-9]+)", re.IGNORECASE | re.DOTALL),
    re.compile(r"возврат.*?по\s+заказу\s+#?([A-Z0-9]+)", re.IGNORECASE | re.DOTALL),
    re.compile(r"returned\s+money.*?order\s+#?([A-Z0-9]+)", re.IGNORECASE | re.DOTALL),
]
FUNPAY_STATUS_ALLOWED = {"open", "closed", "refunded", "partially_refunded"}
FUNPAY_STATUS_SYNC_INTERVAL_SECONDS = 1800
FUNPAY_STATUS_RECENT_CHECK_SECONDS = 1800
FUNPAY_STATUS_RECOVERY_CLOSED_SECONDS = 43200
FUNPAY_STATUS_RECOVERY_MAX_ORDERS = 120
PANEL_BALANCE_CACHE_TTL_SECONDS = 120
FUNPAY_LIVE_STATUS_PATTERNS = [
    (
        "partially_refunded",
        [
            re.compile(r"часть\s+средств.*?по\s+заказу\s+#?([A-Z0-9]+).*?возвращен[аоы]?\s+покупателю", re.IGNORECASE | re.DOTALL),
            re.compile(r"partial\s+refund.*?order\s+#?([A-Z0-9]+)", re.IGNORECASE | re.DOTALL),
        ],
    ),
    (
        "refunded",
        [
            re.compile(r"вернул[аи]?\s+деньги.*?по\s+заказу\s+#?([A-Z0-9]+)", re.IGNORECASE | re.DOTALL),
            re.compile(r"возврат.*?по\s+заказу\s+#?([A-Z0-9]+)", re.IGNORECASE | re.DOTALL),
            re.compile(r"returned\s+money.*?order\s+#?([A-Z0-9]+)", re.IGNORECASE | re.DOTALL),
        ],
    ),
    (
        "closed",
        [
            re.compile(r"покупатель.*?подтвердил[аи]?\s+успешное\s+выполнение\s+заказа\s+#?([A-Z0-9]+)", re.IGNORECASE | re.DOTALL),
            re.compile(r"администратор.*?подтвердил[аи]?\s+успешное\s+выполнение\s+заказа\s+#?([A-Z0-9]+)", re.IGNORECASE | re.DOTALL),
            re.compile(r"buyer.*?confirmed.*?order\s+#?([A-Z0-9]+)", re.IGNORECASE | re.DOTALL),
            re.compile(r"administrator.*?confirmed.*?order\s+#?([A-Z0-9]+)", re.IGNORECASE | re.DOTALL),
        ],
    ),
]
STATUS_BATCH_SIZE = 50
STATUS_BATCH_INTERVAL_SECONDS = 300
INCORRECT_ORDER_ID_MAX_ATTEMPTS = 3
_PANEL_BALANCE_CACHE = {"timestamp": 0.0, "text": "недоступно"}

# =========================================================
# STORAGE
# =========================================================

RUNTIME_FIELDS = {
    "status_last_checked_at",
    "status_last_error",
    "incorrect_order_id_attempts",
    "status_stop_reason",
    "manual_check_alert_sent",
    "funpay_status_checked_at",
    "refund_detected_at",
    "refund_source",
    "panel_refund_cancel_attempted_at",
    "panel_refund_cancel_result",
    "buyer_flow_state",
    "saved_link",
    "panel_order_id",
    "panel_status",
    "total_quantity",
    "done_quantity",
    "left_quantity",
    "progress_percent",
    "last_prompt_ts",
    "updated_at",
    "partial_retry_count",
    "is_partial_topup",
    "partial_topup_quantity",
    "partial_min_alert_sent",
    "review_bonus_sent",
    "review_bonus_skipped",
    "bonus_panel_order_id",
    "bonus_quantity",
    "review_bonus_checked_at",
    "panel_order_charges",
    "lot_key",
}

LEGACY_COMPLETED_NOTIFICATION_RUNTIME_FIELD = "completed_notification_sent"

def _normalize_allowed_domain(domain_value: Any) -> str:
    raw_value = str(domain_value or "").strip().lower()
    if not raw_value:
        return ""
    raw_value = raw_value.replace("\\", "/")
    if "://" in raw_value:
        parsed = urlparse(raw_value)
        raw_value = parsed.hostname or ""
    else:
        raw_value = raw_value.split("/", 1)[0]
        raw_value = raw_value.split("?", 1)[0]
        raw_value = raw_value.split("#", 1)[0]
    raw_value = raw_value.split(":", 1)[0].strip().strip(".")
    if raw_value.startswith("www."):
        raw_value = raw_value[4:]
    return raw_value


def _is_plausible_allowed_domain(domain_value: Any) -> bool:
    domain = str(domain_value or "").strip().lower()
    if not domain or " " in domain or ".." in domain:
        return False
    if len(domain) > 253 or "." not in domain:
        return False
    labels = domain.split(".")
    for label in labels:
        if not label or len(label) > 63:
            return False
        if label.startswith("-") or label.endswith("-"):
            return False
        if not re.fullmatch(r"[a-z0-9-]+", label):
            return False
    return True


def _normalize_valid_links_list(links: Any, include_defaults: bool = False) -> List[str]:
    normalized: List[str] = []
    seen = set()

    def add_domain(domain_value: Any):
        domain = _normalize_allowed_domain(domain_value)
        if not domain or domain in seen or not _is_plausible_allowed_domain(domain):
            return
        seen.add(domain)
        normalized.append(domain)

    if isinstance(links, list):
        for item in links:
            add_domain(item)
    elif isinstance(links, str):
        add_domain(links)

    if include_defaults:
        for item in DEFAULT_VALID_LINKS:
            add_domain(item)

    return normalized


def _load_autosmm_state() -> Dict:
    state = _safe_load_json(AUTOSMM_STATE_PATH, {})
    return state if isinstance(state, dict) else {}


def _set_valid_links_defaults_migrated() -> None:
    state = _load_autosmm_state()
    if state.get(VALID_LINKS_MIGRATION_STATE_KEY) is True:
        return
    state[VALID_LINKS_MIGRATION_STATE_KEY] = True
    _safe_write_json(AUTOSMM_STATE_PATH, state)


def _valid_links_defaults_migrated() -> bool:
    return bool(_load_autosmm_state().get(VALID_LINKS_MIGRATION_STATE_KEY, False))


def _looks_like_legacy_default_whitelist(links: List[str]) -> bool:
    if not links:
        return False
    normalized = set(_normalize_valid_links_list(links, include_defaults=False))
    legacy = set(_normalize_valid_links_list(LEGACY_DEFAULT_VALID_LINKS, include_defaults=False))
    defaults = set(_normalize_valid_links_list(DEFAULT_VALID_LINKS, include_defaults=False))
    if normalized == legacy:
        return True
    # Old installs sometimes had the narrow default list plus a couple of manual domains.
    # Do not treat an edited modern default list as legacy, otherwise removed defaults would return.
    if legacy.issubset(normalized) and not defaults.issubset(normalized) and len(normalized - legacy) <= 5:
        return True
    return False


def load_valid_links() -> List[str]:
    """Load trusted domains without forcing deleted defaults back into the user's list."""
    if not os.path.exists(VALID_LINKS_PATH):
        links = _normalize_valid_links_list(DEFAULT_VALID_LINKS, include_defaults=False)
        save_valid_links(links)
        _set_valid_links_defaults_migrated()
        return links

    raw_links = _safe_load_json(VALID_LINKS_PATH, [])
    links = _normalize_valid_links_list(raw_links, include_defaults=False)
    raw_needs_normalization = not isinstance(raw_links, list) or raw_links != links

    if not _valid_links_defaults_migrated():
        if _looks_like_legacy_default_whitelist(links):
            links = _normalize_valid_links_list(links + DEFAULT_VALID_LINKS, include_defaults=False)
            save_valid_links(links)
        else:
            # Existing custom/empty lists are treated as the user's choice.
            if raw_needs_normalization:
                save_valid_links(links)
        _set_valid_links_defaults_migrated()
        return links

    if raw_needs_normalization:
        save_valid_links(links)
    return links


def save_valid_links(links: List[str]):
    normalized_links = _normalize_valid_links_list(links, include_defaults=False)
    _atomic_write_json(VALID_LINKS_PATH, normalized_links)


def reset_valid_links_to_defaults() -> List[str]:
    links = _normalize_valid_links_list(DEFAULT_VALID_LINKS, include_defaults=False)
    save_valid_links(links)
    _set_valid_links_defaults_migrated()
    return links


def _normalize_template_for_compare(text_value: Any) -> str:
    return re.sub(r"\s+", " ", str(text_value or "").strip())


def _ensure_lot_defaults(lot_data: Dict) -> bool:
    if not isinstance(lot_data, dict):
        return False
    changed = False
    defaults = {
        "fallback_service_number": None,
        "fallback_service_id": None,
        "link_target_type": "auto",
        "review_bonus_enabled": False,
        "review_bonus_mode": "percent",
        "review_bonus_value": 10.0,
        "hide_reasons": [],
    }
    for key, val in defaults.items():
        if key not in lot_data:
            lot_data[key] = copy.deepcopy(val)
            changed = True
    if lot_data.get("link_target_type") not in ("auto", "post", "channel", "any"):
        lot_data["link_target_type"] = "auto"
        changed = True
    if lot_data.get("review_bonus_mode") not in ("percent", "fixed"):
        lot_data["review_bonus_mode"] = "percent"
        changed = True
    if not isinstance(lot_data.get("hide_reasons"), list):
        lot_data["hide_reasons"] = []
        changed = True
    return changed


def _ensure_config_defaults(cfg: Dict) -> bool:
    changed = False
    if not isinstance(cfg, dict):
        return False

    def ensure_key(key: str, default_value: Any):
        nonlocal changed
        if key not in cfg:
            cfg[key] = default_value
            changed = True

    ensure_key("services", {
        "1": {
            "api_url": "https://smmway.ru/api/v2",
            "api_key": "YOUR_API_KEY",
        }
    })
    ensure_key("auto_refunds", False)
    ensure_key("fallback_enabled", False)
    ensure_key("allow_buyer_cancel_before_panel_order", False)
    ensure_key("try_panel_cancel_after_funpay_refund", False)
    ensure_key("confirm_link", True)
    ensure_key("notification_chat_id", None)
    ensure_key("send_auto_lots", False)
    ensure_key("send_auto_lots_interval", 30)
    ensure_key("lot_mapping", {})
    ensure_key("new_order_notifications", False)
    ensure_key("usd_rub_rate", 95.0)
    ensure_key("autocreate_tpl", {
        "node_id": 0,
        "service_number": 1,
        "amount": 1000,
        "title_ru": "⚡ {name} | {qty} шт. | АВТОВЫДАЧА 24/7",
        "title_en": "⚡ {name} | {qty} pcs | INSTANT AUTO-DELIVERY 24/7",
        "desc_ru": (
            "🚀 Автоматическая выдача 24/7 — старт сразу после оплаты!\n\n"
            "• Услуга: {name}\n"
            "• Количество: {qty} шт.\n\n"
            "📌 После оплаты отправьте ссылку в чат заказа — бот автоматически запустит выполнение."
        ),
        "desc_en": (
            "🚀 24/7 Instant Auto-Delivery — starts right after payment!\n\n"
            "• Service: {name}\n"
            "• Quantity: {qty} pcs\n\n"
            "📌 Send your link in the order chat after payment and our bot will start automatically."
        ),
    })
    ensure_key("min_margin_percent", 0.0)
    ensure_key("auto_hide_zero_margin", False)
    ensure_key("auto_hide_balance", False)
    ensure_key("auto_hide_service", False)
    ensure_key("auto_hide_api_down", False)

    if not isinstance(cfg.get("services"), dict):
        cfg["services"] = {}
        changed = True
    if not isinstance(cfg.get("lot_mapping"), dict):
        cfg["lot_mapping"] = {}
        changed = True

    for _, ldata in cfg["lot_mapping"].items():
        if isinstance(ldata, dict) and _ensure_lot_defaults(ldata):
            changed = True

    messages = cfg.get("messages")
    if not isinstance(messages, dict):
        messages = {}
        cfg["messages"] = messages
        changed = True

    current_after_payment = messages.get("after_payment")
    legacy_norm = {_normalize_template_for_compare(item) for item in LEGACY_AFTER_PAYMENT_DEFAULTS}
    if not current_after_payment or _normalize_template_for_compare(current_after_payment) in legacy_norm:
        if messages.get("after_payment") != DEFAULT_AFTER_PAYMENT_TEMPLATE:
            messages["after_payment"] = DEFAULT_AFTER_PAYMENT_TEMPLATE
            changed = True

    current_after_confirmation = messages.get("after_confirmation")
    legacy_confirmation_norm = {_normalize_template_for_compare(item) for item in LEGACY_AFTER_CONFIRMATION_DEFAULTS}
    if not current_after_confirmation or _normalize_template_for_compare(current_after_confirmation) in legacy_confirmation_norm:
        if messages.get("after_confirmation") != DEFAULT_AFTER_CONFIRMATION_TEMPLATE:
            messages["after_confirmation"] = DEFAULT_AFTER_CONFIRMATION_TEMPLATE
            changed = True

    current_link_confirm = messages.get("buyer_link_received_confirm")
    legacy_link_norm = {_normalize_template_for_compare(item) for item in LEGACY_LINK_CONFIRM_DEFAULTS}
    if not current_link_confirm or _normalize_template_for_compare(current_link_confirm) in legacy_link_norm:
        if messages.get("buyer_link_received_confirm") != DEFAULT_LINK_CONFIRM_TEMPLATE:
            messages["buyer_link_received_confirm"] = DEFAULT_LINK_CONFIRM_TEMPLATE
            changed = True

    current_after_completed = messages.get("after_completed")
    legacy_completed_norm = {_normalize_template_for_compare(item) for item in LEGACY_AFTER_COMPLETED_DEFAULTS}
    if not current_after_completed or _normalize_template_for_compare(current_after_completed) in legacy_completed_norm:
        if messages.get("after_completed") != DEFAULT_AFTER_COMPLETED_TEMPLATE:
            messages["after_completed"] = DEFAULT_AFTER_COMPLETED_TEMPLATE
            changed = True

    current_buyer_commands = messages.get("buyer_commands")
    legacy_commands_norm = {_normalize_template_for_compare(item) for item in LEGACY_BUYER_COMMANDS_DEFAULTS}
    if not current_buyer_commands or _normalize_template_for_compare(current_buyer_commands) in legacy_commands_norm:
        if messages.get("buyer_commands") != DEFAULT_BUYER_COMMANDS_TEMPLATE:
            messages["buyer_commands"] = DEFAULT_BUYER_COMMANDS_TEMPLATE
            changed = True

    if not messages.get("after_review_bonus"):
        messages["after_review_bonus"] = DEFAULT_REVIEW_BONUS_TEMPLATE
        changed = True

    return changed


# Backward-compatible alias for older internal calls.
def _ensure_microfix_config_defaults(cfg: Dict) -> bool:
    return _ensure_config_defaults(cfg)


def _sync_memory_config_unlocked(cfg: Dict) -> None:
    config.clear()
    config.update(copy.deepcopy(cfg))
    lot_mapping.clear()
    lot_mapping.update(copy.deepcopy(cfg.get("lot_mapping", {}) or {}))


def _get_live_lot_mapping() -> Dict[str, Dict]:
    with CONFIG_LOCK:
        if not config and os.path.exists(CONFIG_PATH):
            load_config()
        return copy.deepcopy(lot_mapping)


def load_config() -> Dict:
    logger.debug(f"{LOGGER_PREFIX} Загрузка конфигурации (файл настроек)...")
    try:
        with CONFIG_LOCK:
            if os.path.exists(CONFIG_PATH):
                try:
                    with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
                        file_content = f.read()

                    if not file_content.strip():
                        logger.error(f"{LOGGER_PREFIX} Файл конфигурации {CONFIG_PATH} пуст. Создаем новый файл конфигурации.")
                        cfg = create_default_config()
                        save_config(cfg)
                        return cfg

                    try:
                        cfg = json.loads(file_content)
                    except json.JSONDecodeError as e:
                        logger.error(f"{LOGGER_PREFIX} Ошибка при чтении JSON: {e}. Создаем новый файл конфигурации.")
                        cfg = create_default_config()
                        save_config(cfg)
                        return cfg

                    if _ensure_config_defaults(cfg):
                        save_config(cfg)
                    else:
                        _sync_memory_config_unlocked(cfg)
                    return cfg
                except Exception as e:
                    logger.error(f"{LOGGER_PREFIX} Ошибка при чтении файла конфигурации: {e}. Создаем новый файл конфигурации.")
                    cfg = create_default_config()
                    save_config(cfg)
                    return cfg
            else:
                logger.debug(f"{LOGGER_PREFIX} Файл конфигурации {CONFIG_PATH} не найден. Создаем новый файл.")
                cfg = create_default_config()
                save_config(cfg)
                return cfg
    except Exception as e:
        logger.error(f"{LOGGER_PREFIX} Общая ошибка при загрузке конфигурации: {e}. Возвращаем конфигурацию по умолчанию.")
        cfg = create_default_config()
        try:
            save_config(cfg)
        except Exception:
            pass
        return cfg


def create_default_config() -> Dict:
    """Создает конфигурацию по умолчанию"""
    return {
        "services": {
            "1": {
                "api_url": "https://smmway.ru/api/v2",
                "api_key": "YOUR_API_KEY"
            }
        },
        "auto_refunds": False,
        "fallback_enabled": False,
        "allow_buyer_cancel_before_panel_order": False,
        "try_panel_cancel_after_funpay_refund": False,
        "confirm_link": True,
        "messages": {
            "after_payment": DEFAULT_AFTER_PAYMENT_TEMPLATE,
            "buyer_link_received_confirm": DEFAULT_LINK_CONFIRM_TEMPLATE,
            "after_confirmation": DEFAULT_AFTER_CONFIRMATION_TEMPLATE,
            "after_completed": DEFAULT_AFTER_COMPLETED_TEMPLATE,
            "buyer_commands": DEFAULT_BUYER_COMMANDS_TEMPLATE,
            "after_review_bonus": DEFAULT_REVIEW_BONUS_TEMPLATE,
        },
        "notification_chat_id": None,
        "send_auto_lots": False,
        "send_auto_lots_interval": 30,
        "lot_mapping": {},
        "new_order_notifications": False,
        "usd_rub_rate": 95.0,
        "min_margin_percent": 0.0,
        "auto_hide_zero_margin": False,
        "auto_hide_balance": False,
        "auto_hide_service": False,
        "auto_hide_api_down": False,
    }


def save_config(cfg: Dict):
    logger.debug(f"{LOGGER_PREFIX} Сохранение конфигурации (файл настроек)...")
    with CONFIG_LOCK:
        _atomic_write_json(CONFIG_PATH, cfg)
        _sync_memory_config_unlocked(cfg)
    logger.debug(f"{LOGGER_PREFIX} Конфигурация сохранена и мгновенно обновлена в памяти.")


def _parse_version_tuple(version_value: str) -> Tuple[int, ...]:
    parts = re.findall(r"\d+", str(version_value or ""))
    return tuple(int(part) for part in parts)


def _extract_autosmm_file_version(file_name: str) -> Optional[Tuple[int, ...]]:
    match = FULL_AUTOSMM_FILE_RE.match(file_name or "")
    if not match:
        return None
    raw_version = match.group(1)
    if not raw_version:
        return tuple()
    return _parse_version_tuple(raw_version)


def find_old_autosmm_files() -> List[Path]:
    current_path = PLUGIN_FILE_PATH.resolve()
    current_version = _parse_version_tuple(VERSION)
    outdated_files: List[Path] = []

    try:
        for item in PLUGIN_DIR.iterdir():
            try:
                if not item.is_file():
                    continue
            except Exception:
                continue

            try:
                resolved_item = item.resolve()
            except Exception:
                resolved_item = item

            if resolved_item == current_path:
                continue

            item_name = item.name

            if HELPER_AUTOSMM_FILE_RE.match(item_name):
                outdated_files.append(item)
                continue

            lower_name = item_name.lower()
            if lower_name in {"autosmm.py", "autosmm_old.py"} or lower_name.startswith("autosmm_old"):
                outdated_files.append(item)
                continue

            candidate_version = _extract_autosmm_file_version(item_name)
            if candidate_version is None:
                continue

            if not candidate_version:
                outdated_files.append(item)
                continue

            if candidate_version < current_version:
                outdated_files.append(item)
                continue

            if candidate_version[:len(current_version)] == current_version and len(candidate_version) > len(current_version):
                outdated_files.append(item)
                continue

            if (
                candidate_version == current_version
                and re.search(r"\(\d+\)", item_name)
                and ACTIVE_PLUGIN_FILENAME.lower() == f"autosmm_{VERSION}.py".lower()
            ):
                outdated_files.append(item)
    except Exception:
        logger.exception("Ошибка при поиске старых файлов AutoSMM")

    return sorted(outdated_files, key=lambda p: p.name.lower())


def _get_old_files_cleanup_remind_until(cfg: Optional[Dict] = None) -> Optional[datetime]:
    cfg = cfg or load_config()
    raw_value = cfg.get(OLD_FILES_REMIND_CFG_KEY)
    if raw_value in (None, "", 0):
        return None

    try:
        if isinstance(raw_value, (int, float)):
            return datetime.fromtimestamp(float(raw_value))
        return datetime.fromisoformat(str(raw_value))
    except Exception:
        logger.error("Некорректное значение cooldown очистки старых файлов AutoSMM: %r", raw_value)
        return None


def is_old_files_cleanup_cooldown_active(cfg: Optional[Dict] = None) -> bool:
    remind_until = _get_old_files_cleanup_remind_until(cfg)
    return bool(remind_until and remind_until > datetime.now())


def set_old_files_cleanup_cooldown(days: int = 1):
    cfg = load_config()
    cfg[OLD_FILES_REMIND_CFG_KEY] = (datetime.now() + timedelta(days=days)).isoformat()
    save_config(cfg)


def clear_old_files_cleanup_cooldown():
    cfg = load_config()
    if cfg.get(OLD_FILES_REMIND_CFG_KEY) is not None:
        cfg[OLD_FILES_REMIND_CFG_KEY] = None
        save_config(cfg)


def reindex_lots(cfg: Dict):
    lot_map = cfg.get("lot_mapping", {})
    sorted_lots = sorted(
        lot_map.items(),
        key=lambda x: int(x[0].split('_')[1]) if x[0].startswith('lot_') and x[0].split('_')[1].isdigit() else 0
    )
    new_lot_map = {}
    for idx, (lot_key, lot_data) in enumerate(sorted_lots, start=1):
        new_key = f"lot_{idx}"
        new_lot_map[new_key] = lot_data
    cfg["lot_mapping"] = new_lot_map
    save_config(cfg)
    logger.info("Лоты были переиндексированы после удаления.")


def save_order_info(order_id: int, order_summa: float, service_name: str, order_chistota: float):
    order_record = get_order_data(str(order_id)) or {}
    completed_notification_sent = bool(order_record.get("completed_notification_sent", False))

    data_ = {
        "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "order_id": order_id,
        "summa": order_summa,
        "service_name": service_name,
        "chistota": order_chistota,
        "completed_notification_sent": completed_notification_sent
    }

    try:
        with STORAGE_LOCK:
            orders_list = _safe_load_json(ORDERS_PATH, [])
            if not isinstance(orders_list, list):
                orders_list = []
            orders_list.append(data_)
            _atomic_write_json(ORDERS_PATH, orders_list)
            logger.info(f"{LOGGER_PREFIX} Данные заказа #{order_id} успешно сохранены")
    except Exception as e:
        logger.error(f"{LOGGER_PREFIX} Общая ошибка при сохранении информации о заказе #{order_id}: {e}")


def _safe_load_json(path: str, default):
    with STORAGE_LOCK:
        if not os.path.exists(path):
            return default
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except json.JSONDecodeError as e:
            logger.error(f"{LOGGER_PREFIX} Ошибка при чтении {os.path.basename(path)}: {e}")
            backup_path = f"{path}.bak.{int(time.time())}"
            try:
                shutil.copy2(path, backup_path)
                logger.info(f"{LOGGER_PREFIX} Создана резервная копия поврежденного файла: {backup_path}")
            except Exception as ex:
                logger.error(f"{LOGGER_PREFIX} Не удалось создать резервную копию {os.path.basename(path)}: {ex}")
            return default
        except Exception as e:
            logger.error(f"{LOGGER_PREFIX} Ошибка при чтении {os.path.basename(path)}: {e}")
            return default


def _safe_write_json(path: str, data) -> None:
    try:
        _atomic_write_json(path, data)
    except Exception:
        pass


def _load_orders_data_raw() -> List[Dict]:
    data = _safe_load_json(ORDERS_DATA_PATH, [])
    raw_orders = data if isinstance(data, list) else []
    raw_orders = _migrate_legacy_completed_notification_flags(raw_orders)
    return _migrate_legacy_funpay_statuses(raw_orders)


def _normalize_funpay_status(value: Any) -> Optional[str]:
    raw_value = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    mapping = {
        "": None,
        "paid": "open",
        "open": "open",
        "opened": "open",
        "closed": "closed",
        "close": "closed",
        "refunded": "refunded",
        "refund": "refunded",
        "partially_refunded": "partially_refunded",
        "partial_refund": "partially_refunded",
        "partial": "partially_refunded",
        "partiallyrefund": "partially_refunded",
    }
    normalized = mapping.get(raw_value, raw_value if raw_value in FUNPAY_STATUS_ALLOWED else None)
    return normalized if normalized in FUNPAY_STATUS_ALLOWED else None


def _is_refunded_funpay_status(funpay_status: Any) -> bool:
    return _normalize_funpay_status(funpay_status) in ("refunded", "partially_refunded")


def _get_effective_funpay_status(order_record: Optional[Dict]) -> Optional[str]:
    if not isinstance(order_record, dict):
        return None
    normalized = _normalize_funpay_status(order_record.get("funpay_status"))
    if normalized:
        return normalized
    if bool(order_record.get("is_refunded", False)):
        return "refunded"
    return None


def _is_order_refundedish(order_record: Optional[Dict]) -> bool:
    return _is_refunded_funpay_status(_get_effective_funpay_status(order_record))


def _migrate_legacy_funpay_statuses(raw_orders: List[Dict]) -> List[Dict]:
    with STORAGE_LOCK:
        updated = False
        runtime_data = load_orders_runtime()
        if not isinstance(runtime_data, dict):
            runtime_data = {}
        runtime_updated = False

        for order in raw_orders:
            if not isinstance(order, dict):
                continue

            order_id = str(order.get("order_id") or "")
            runtime_entry = dict(runtime_data.get(order_id, {})) if order_id else {}

            current_status = _normalize_funpay_status(order.get("funpay_status"))
            if current_status:
                if order.get("funpay_status") != current_status:
                    order["funpay_status"] = current_status
                    updated = True
            elif bool(order.get("is_refunded", False)):
                order["funpay_status"] = "refunded"
                current_status = "refunded"
                updated = True

            for field_name in ("refund_detected_at", "refund_source"):
                field_value = order.pop(field_name, None)
                if field_value not in (None, "") and runtime_entry.get(field_name) != field_value:
                    runtime_entry[field_name] = field_value
                    runtime_updated = True
                    updated = True

            if "is_refunded" in order:
                order.pop("is_refunded", None)
                updated = True

            if order_id:
                if runtime_entry:
                    runtime_data[order_id] = runtime_entry
                elif order_id in runtime_data:
                    runtime_data.pop(order_id, None)
                    runtime_updated = True

        if updated:
            _safe_write_json(ORDERS_DATA_PATH, raw_orders)
        if runtime_updated:
            save_orders_runtime(runtime_data)
        return raw_orders


def _migrate_legacy_completed_notification_flags(raw_orders: List[Dict]) -> List[Dict]:
    with STORAGE_LOCK:
        runtime_data = _safe_load_json(ORDERS_RUNTIME_PATH, {})
        if not isinstance(runtime_data, dict):
            return raw_orders

        legacy_order_ids = set()
        runtime_cleanup_needed = False

        for order_id, runtime_fields in runtime_data.items():
            if not isinstance(runtime_fields, dict):
                continue
            if runtime_fields.get(LEGACY_COMPLETED_NOTIFICATION_RUNTIME_FIELD) is True:
                legacy_order_ids.add(str(order_id))
            if LEGACY_COMPLETED_NOTIFICATION_RUNTIME_FIELD in runtime_fields:
                runtime_fields.pop(LEGACY_COMPLETED_NOTIFICATION_RUNTIME_FIELD, None)
                runtime_cleanup_needed = True

        orders_updated = False
        if legacy_order_ids:
            for order in raw_orders:
                if str(order.get("order_id")) not in legacy_order_ids:
                    continue
                if bool(order.get("completed_notification_sent", False)):
                    continue
                order["completed_notification_sent"] = True
                orders_updated = True

        if orders_updated:
            _safe_write_json(ORDERS_DATA_PATH, raw_orders)

        if runtime_cleanup_needed:
            save_orders_runtime(runtime_data)

        return raw_orders


def load_orders_runtime() -> Dict[str, Dict]:
    data = _safe_load_json(ORDERS_RUNTIME_PATH, {})
    if not isinstance(data, dict):
        return {}

    cleaned: Dict[str, Dict] = {}
    for order_id, runtime_fields in data.items():
        if not isinstance(runtime_fields, dict):
            continue
        filtered = {k: v for k, v in runtime_fields.items() if k in RUNTIME_FIELDS and v not in (None, "")}
        if filtered:
            cleaned[str(order_id)] = filtered
    return cleaned


def save_orders_runtime(runtime_data: Dict[str, Dict]):
    cleaned: Dict[str, Dict] = {}
    for order_id, runtime_fields in (runtime_data or {}).items():
        if not isinstance(runtime_fields, dict):
            continue
        filtered = {k: v for k, v in runtime_fields.items() if k in RUNTIME_FIELDS and v not in (None, "")}
        if filtered:
            cleaned[str(order_id)] = filtered
    _safe_write_json(ORDERS_RUNTIME_PATH, cleaned)


def _strip_runtime_and_empty_fallback(order: Dict) -> Dict:
    clean = dict(order or {})
    for key in list(clean.keys()):
        if key in RUNTIME_FIELDS:
            clean.pop(key, None)

    clean.pop("is_refunded", None)
    clean.pop("refund_detected_at", None)
    clean.pop("refund_source", None)

    fallback_used = clean.get("fallback_used")
    fallback_reason = clean.get("fallback_reason")
    if fallback_used is True:
        clean["fallback_used"] = True
        if fallback_reason in (None, ""):
            clean.pop("fallback_reason", None)
    elif fallback_reason not in (None, ""):
        clean["fallback_used"] = False
        clean["fallback_reason"] = fallback_reason
    else:
        clean.pop("fallback_used", None)
        clean.pop("fallback_reason", None)

    return clean


def _merge_runtime_fields(order: Dict, runtime_map: Dict[str, Dict]) -> Dict:
    merged = dict(order or {})
    order_id = str(merged.get("order_id", ""))
    if order_id and order_id in runtime_map:
        merged.update(runtime_map[order_id])
    return merged


def load_orders_data() -> List[Dict]:
    raw_orders = _load_orders_data_raw()
    runtime_map = load_orders_runtime()
    return [_merge_runtime_fields(order, runtime_map) for order in raw_orders]


def save_orders_data(orders: List[Dict]):
    cleaned_orders = [_strip_runtime_and_empty_fallback(order) for order in (orders or [])]
    _safe_write_json(ORDERS_DATA_PATH, cleaned_orders)


def get_order_data(order_id_funpay: str) -> Dict | None:
    runtime_map = load_orders_runtime()
    for order in _load_orders_data_raw():
        if str(order.get("order_id")) == str(order_id_funpay):
            return _merge_runtime_fields(order, runtime_map)
    return None


def _build_order_record(
    chat_id: int,
    order_id: str,
    twiboost_id: int,
    status: str,
    chistota: float,
    customer_url: str,
    quantity: int,
    service_number: int,
    is_refunded: bool = False,
    fallback_used: bool = False,
    fallback_reason: str | None = None,
    created_at: int | None = None,
    funpay_status: str | None = None,
) -> Dict:
    normalized_funpay_status = _normalize_funpay_status(funpay_status)
    if not normalized_funpay_status:
        normalized_funpay_status = "refunded" if is_refunded else "open"

    record = {
        "chat_id": chat_id,
        "order_id": order_id,
        "id_zakaz": twiboost_id,
        "status": status,
        "chistota": float(chistota),
        "customer_url": customer_url,
        "quantity": quantity,
        "service_number": service_number,
        "funpay_status": normalized_funpay_status,
        "spent": 0.0,
        "summa": float(chistota),
        "currency": "RUB",
        "created_at": int(created_at or time.time()),
        "completed_notification_sent": False,
    }
    if fallback_used is True:
        record["fallback_used"] = True
        if fallback_reason not in (None, ""):
            record["fallback_reason"] = fallback_reason
    elif fallback_reason not in (None, ""):
        record["fallback_used"] = False
        record["fallback_reason"] = fallback_reason
    return record


def upsert_order_data(
    chat_id: int,
    order_id: str,
    twiboost_id: int,
    status: str,
    chistota: float,
    customer_url: str,
    quantity: int,
    service_number: int,
    is_refunded: bool = False,
    fallback_used: bool = False,
    fallback_reason: str | None = None,
    funpay_status: str | None = None,
):
    with STORAGE_LOCK:
        orders = _load_orders_data_raw()
        updated = False

        for order in orders:
            if str(order.get("order_id")) == str(order_id):
                created_at = order.get("created_at")
                spent = order.get("spent", 0.0)
                currency = order.get("currency", "RUB")
                summa = order.get("summa", float(chistota))
                completed_notification_sent = bool(order.get("completed_notification_sent", False))
                current_funpay_status = _normalize_funpay_status(order.get("funpay_status"))
                normalized_funpay_status = _normalize_funpay_status(funpay_status) or current_funpay_status or ("refunded" if is_refunded else "open")
                order.update(
                    {
                        "chat_id": chat_id,
                        "order_id": order_id,
                        "id_zakaz": twiboost_id,
                        "status": status,
                        "customer_url": customer_url,
                        "quantity": quantity,
                        "service_number": service_number,
                        "funpay_status": normalized_funpay_status,
                        "summa": float(summa),
                        "spent": float(spent or 0.0),
                        "currency": str(currency or "RUB"),
                        "created_at": int(created_at or time.time()),
                        "completed_notification_sent": completed_notification_sent,
                    }
                )
                if fallback_used is True:
                    order["fallback_used"] = True
                    order["fallback_reason"] = fallback_reason
                elif fallback_reason not in (None, ""):
                    order["fallback_used"] = False
                    order["fallback_reason"] = fallback_reason
                else:
                    order.pop("fallback_used", None)
                    order.pop("fallback_reason", None)
                updated = True
                break

        if not updated:
            orders.append(
                _build_order_record(
                    chat_id=chat_id,
                    order_id=order_id,
                    twiboost_id=twiboost_id,
                    status=status,
                    chistota=chistota,
                    customer_url=customer_url,
                    quantity=quantity,
                    service_number=service_number,
                    is_refunded=is_refunded,
                    fallback_used=fallback_used,
                    fallback_reason=fallback_reason,
                    funpay_status=funpay_status,
                )
            )

        save_orders_data(orders)
        logger.info(
            f"Данные заказа #{order_id} (twiboost ID: {twiboost_id}) сохранены/обновлены. "
            f"fallback_used={bool(fallback_used) if (fallback_used or fallback_reason not in (None, '')) else 'not_set'}, "
            f"fallback_reason={fallback_reason}"
        )


def save_order_data(
    chat_id: int,
    order_id: str,
    twiboost_id: int,
    status: str,
    chistota: float,
    customer_url: str,
    quantity: int,
    service_number: int,
    is_refunded: bool = False,
    funpay_status: str | None = None,
):
    upsert_order_data(
        chat_id=chat_id,
        order_id=order_id,
        twiboost_id=twiboost_id,
        status=status,
        chistota=chistota,
        customer_url=customer_url,
        quantity=quantity,
        service_number=service_number,
        is_refunded=is_refunded,
        fallback_used=False,
        fallback_reason=None,
        funpay_status=funpay_status,
    )


def update_order_fields(order_id_funpay: str, **fields) -> bool:
    with STORAGE_LOCK:
        orders = _load_orders_data_raw()
        order_found = False
        business_fields = {k: v for k, v in fields.items() if k not in RUNTIME_FIELDS}
        runtime_fields = {k: v for k, v in fields.items() if k in RUNTIME_FIELDS}

        for order in orders:
            if str(order.get("order_id")) != str(order_id_funpay):
                continue
            order_found = True
            for key, value in business_fields.items():
                if key in ("fallback_used", "fallback_reason"):
                    continue
                if key == "funpay_status":
                    value = _normalize_funpay_status(value)
                if key in ("is_refunded",):
                    continue
                if value is None:
                    order.pop(key, None)
                else:
                    order[key] = value

            normalized_funpay_status = _normalize_funpay_status(order.get("funpay_status"))
            if normalized_funpay_status:
                order["funpay_status"] = normalized_funpay_status

            if "fallback_used" in business_fields or "fallback_reason" in business_fields:
                fallback_used = business_fields.get("fallback_used")
                fallback_reason = business_fields.get("fallback_reason")
                if fallback_used is True:
                    order["fallback_used"] = True
                    order["fallback_reason"] = fallback_reason
                elif fallback_reason not in (None, ""):
                    order["fallback_used"] = False
                    order["fallback_reason"] = fallback_reason
                else:
                    order.pop("fallback_used", None)
                    order.pop("fallback_reason", None)
            break

        if not order_found:
            logger.warning(f"Заказ #{order_id_funpay} не найден в orders_data.json.")
            return False

        if business_fields:
            save_orders_data(orders)

        if runtime_fields:
            runtime_data = load_orders_runtime()
            runtime_entry = dict(runtime_data.get(str(order_id_funpay), {}))
            for key, value in runtime_fields.items():
                if value in (None, ""):
                    runtime_entry.pop(key, None)
                else:
                    runtime_entry[key] = value
            if runtime_entry:
                runtime_data[str(order_id_funpay)] = runtime_entry
            else:
                runtime_data.pop(str(order_id_funpay), None)
            save_orders_runtime(runtime_data)

        return True


def mark_order_refunded(order_id_funpay: str, detected_at: str | None = None, source: str | None = None) -> bool:
    updated = False
    order_snapshot = None
    with STORAGE_LOCK:
        orders_list = _load_orders_data_raw()
        for order in orders_list:
            if str(order.get("order_id")) != str(order_id_funpay):
                continue
            if _is_refunded_funpay_status(order.get("funpay_status")):
                return False
            order["funpay_status"] = "refunded"
            updated = True
            break

        if updated:
            save_orders_data(orders_list)
            update_order_fields(
                order_id_funpay,
                buyer_flow_state=BUYER_STATE_REFUNDED,
                saved_link=None,
                refund_detected_at=detected_at or _now_str(),
                refund_source=source or "refund_mark",
                updated_at=_now_str(),
            )
            waiting_for_link.pop(str(order_id_funpay), None)
            order_snapshot = get_order_data(order_id_funpay)

    if updated:
        _attempt_panel_cancel_after_funpay_refund(order_snapshot, source=source or "refund_mark")
        return True

    logger.warning(f"Заказ #{order_id_funpay} не найден в orders_data.json.")
    return False


def update_order_status(order_id_funpay: str, new_status: str):
    update_order_fields(order_id_funpay, status=new_status)
    logger.info(f"Статус заказа #{order_id_funpay} обновлён на '{new_status}'.")


def update_order_refunded_status(order_id_funpay: str):
    updated = mark_order_refunded(order_id_funpay)
    if updated:
        logger.info(f"Статус заказа #{order_id_funpay} обновлён на 'funpay_status': refunded.")
    else:
        logger.warning(f"Заказ #{order_id_funpay} не найден или уже отмечен как refunded.")


orders = SimpleNamespace(
    ORDERS_PATH=ORDERS_PATH,
    ORDERS_DATA_PATH=ORDERS_DATA_PATH,
    ORDERS_RUNTIME_PATH=ORDERS_RUNTIME_PATH,
    RUNTIME_FIELDS=RUNTIME_FIELDS,
    load_orders_runtime=load_orders_runtime,
    save_orders_runtime=save_orders_runtime,
    load_orders_data=load_orders_data,
    save_orders_data=save_orders_data,
    get_order_data=get_order_data,
    upsert_order_data=upsert_order_data,
    save_order_data=save_order_data,
    update_order_fields=update_order_fields,
    mark_order_refunded=mark_order_refunded,
    update_order_status=update_order_status,
    update_order_refunded_status=update_order_refunded_status,
)

# =========================================================
# PANEL API
# =========================================================

def _normalize_api_key(api_key: Any) -> str:
    return str(api_key or "").strip()


def _build_invalid_api_key_payload(service_number: int, action: str, api_key: Any) -> Dict:
    key_len = len(_normalize_api_key(api_key))
    detail = (
        f"API-ключ не задан или использует значение по умолчанию для service_number={service_number} "
        f"перед action={action}."
    )
    logger.warning(f"{LOGGER_PREFIX} {detail}")
    return {
        "error": "invalid_api_key",
        "detail": detail,
        "actual_length": key_len,
    }


def _validate_api_key_for_action(service_number: int, action: str, api_key: Any) -> Optional[Dict]:
    normalized_key = _normalize_api_key(api_key)
    if normalized_key and normalized_key != "YOUR_API_KEY":
        return None
    return _build_invalid_api_key_payload(service_number, action, api_key)


def _stringify_for_matching(value: Any) -> str:
    try:
        if isinstance(value, (dict, list, tuple)):
            return json.dumps(value, ensure_ascii=False)
    except Exception:
        pass
    return str(value or "")


def _contains_any(haystack: str, needles: List[str]) -> bool:
    return any(needle in haystack for needle in needles)


def _map_panel_status_from_text(text: str) -> Optional[str]:
    haystack_raw = str(text or "").lower()
    if not haystack_raw:
        return None

    haystack = haystack_raw.replace("-", "_")
    haystack_spaces = haystack.replace("_", " ")

    def has_any(tokens: List[str]) -> bool:
        for token in tokens:
            token_norm = str(token or "").lower().replace("-", "_")
            if token_norm in haystack or token_norm.replace("_", " ") in haystack_spaces:
                return True
        return False

    if has_any([
        "unsupported_action",
        "unsupported action",
        "action not supported",
        "method not found",
        "invalid action",
        "unknown action",
        "endpoint not supported",
        "not supported",
    ]):
        return "unsupported_action"

    if has_any([
        "service_inactive",
        "service inactive",
        "inactive service",
        "service is inactive",
        "service disabled",
        "disabled service",
        "service not active",
        "service not found",
    ]):
        return "service_inactive"

    if has_any([
        "insufficient_funds",
        "insufficient funds",
        "not enough funds",
        "not enough balance",
        "insufficient balance",
        "balance too low",
        "low balance",
        "no balance",
    ]):
        return "insufficient_funds"

    if has_any([
        "user_inactive",
        "user inactive",
        "inactive user",
        "invalid api key",
        "api key invalid",
        "incorrect api key",
        "wrong api key",
        "api key not found",
        "bad api key",
        "account inactive",
        "inactive account",
        "user not found",
    ]):
        return "user_inactive"

    if has_any([
        "validation_error",
        "validation error",
        "invalid link",
        "invalid url",
        "invalid quantity",
        "invalid format",
        "required parameter",
        "parameter is required",
        "missing parameter",
    ]):
        return "validation_error"

    return None


def _classify_panel_api_result(
    action: str,
    response: Optional[requests.Response] = None,
    payload: Any = None,
    raw_text: str = "",
    exception: Optional[Exception] = None,
    invalid_json: bool = False,
    local_status: Optional[str] = None,
    local_detail: Optional[str] = None,
) -> Dict:
    http_status = response.status_code if response is not None else None

    if local_status:
        return {
            "error": local_status,
            "error_class": "PANEL_ERROR" if local_status in (
                "service_inactive",
                "insufficient_funds",
                "user_inactive",
                "unsupported_action",
                "validation_error",
            ) else "TRANSPORT_ERROR",
            "detail": local_detail or "Локальная ошибка конфигурации.",
            "response": payload,
            "http_status": http_status,
        }

    if exception is not None:
        error_code = "timeout" if isinstance(exception, requests.exceptions.Timeout) else "network_error"
        return {
            "error": error_code,
            "error_class": "TRANSPORT_ERROR",
            "detail": _sanitize_secret_text(exception),
            "response": payload,
            "http_status": http_status,
        }

    text_for_match = " ".join(part for part in [
        _stringify_for_matching(payload),
        _stringify_for_matching(raw_text),
    ] if part).strip()

    if action == "add" and isinstance(payload, dict) and "order" in payload and (http_status is None or http_status < 400):
        return {
            "error": "success",
            "error_class": None,
            "detail": "OK",
            "response": payload,
            "http_status": http_status,
        }

    mapped_status = _map_panel_status_from_text(text_for_match)
    if mapped_status:
        return {
            "error": mapped_status,
            "error_class": "PANEL_ERROR",
            "detail": text_for_match or mapped_status,
            "response": payload if payload is not None else raw_text,
            "http_status": http_status,
        }

    if invalid_json:
        return {
            "error": "invalid_json",
            "error_class": "TRANSPORT_ERROR",
            "detail": raw_text or "Не удалось разобрать JSON-ответ панели.",
            "response": raw_text,
            "http_status": http_status,
        }

    if http_status is not None and http_status >= 400:
        return {
            "error": "http_error",
            "error_class": "TRANSPORT_ERROR",
            "detail": f"HTTP {http_status}",
            "response": payload if payload is not None else raw_text,
            "http_status": http_status,
        }

    if action in ("status", "refill") and payload is not None:
        return {
            "error": "success",
            "error_class": None,
            "detail": "OK",
            "response": payload,
            "http_status": http_status,
        }

    return {
        "error": "unknown",
        "error_class": "UNKNOWN_ERROR",
        "detail": text_for_match or "Неизвестный ответ панели.",
        "response": payload if payload is not None else raw_text,
        "http_status": http_status,
    }


def send_order_to_service(
    c: Cardinal,
    service_number: int,
    service_id: int,
    link: str,
    quantity: int,
    api_timeout: int = 20
) -> Tuple[bool, int | None, Dict]:
    """
    Отправляет заказ в выбранный SMM-сервис.

    Возвращает:
    - ok: bool
    - twiboost_order_id: int | None
    - payload: dict с нормализованным результатом
    """
    cfg = load_config()
    service_cfg = cfg["services"].get(str(service_number))
    if not service_cfg:
        return False, None, {
            "error": "unknown",
            "error_class": "UNKNOWN_ERROR",
            "detail": f"Нет настроек для service_number={service_number}",
            "response": None,
            "http_status": None,
        }

    api_url = str(service_cfg.get("api_url") or "").strip()
    api_key = service_cfg.get("api_key")
    if not api_url:
        return False, None, {
            "error": "unknown",
            "error_class": "UNKNOWN_ERROR",
            "detail": f"Не указан api_url для service_number={service_number}",
            "response": None,
            "http_status": None,
        }

    invalid_key_payload = _validate_api_key_for_action(service_number, "add", api_key)
    if invalid_key_payload:
        classified = _classify_panel_api_result(
            action="add",
            payload=invalid_key_payload,
            local_status="user_inactive",
            local_detail=invalid_key_payload.get("detail"),
        )
        return False, None, classified

    req_params = {
        "action": "add",
        "service": service_id,
        "link": link,
        "quantity": quantity,
        "key": api_key,
    }

    try:
        resp_ = requests.get(api_url, params=req_params, timeout=api_timeout)
        raw_text = resp_.text
        try:
            j_ = resp_.json()
            invalid_json = False
        except Exception:
            j_ = None
            invalid_json = True

        classified = _classify_panel_api_result(
            action="add",
            response=resp_,
            payload=j_,
            raw_text=raw_text,
            invalid_json=invalid_json,
        )

        if classified["error"] == "success":
            try:
                return True, int(j_["order"]), {
                    "error": "success",
                    "error_class": None,
                    "detail": "OK",
                    "response": j_,
                    "http_status": resp_.status_code,
                }
            except Exception:
                return False, None, {
                    "error": "unknown",
                    "error_class": "UNKNOWN_ERROR",
                    "detail": f"Не удалось распарсить order из ответа панели: {j_}",
                    "response": j_,
                    "http_status": resp_.status_code,
                }

        return False, None, classified

    except requests.exceptions.Timeout as ex:
        return False, None, _classify_panel_api_result(action="add", exception=ex)
    except requests.exceptions.ConnectionError as ex:
        return False, None, _classify_panel_api_result(action="add", exception=ex)
    except requests.exceptions.RequestException as ex:
        return False, None, _classify_panel_api_result(action="add", exception=ex)
    except Exception as ex:
        return False, None, {
            "error": "unknown",
            "error_class": "UNKNOWN_ERROR",
            "detail": _sanitize_secret_text(ex),
            "response": None,
            "http_status": None,
        }


def _safe_int(value: Any) -> Optional[int]:
    try:
        if value is None or value == "":
            return None
        if isinstance(value, bool):
            return None
        return int(float(value))
    except Exception:
        return None


def _normalize_url(value: Any) -> str:
    return str(value or "").strip().rstrip("/")


def _extract_order_id_from_obj(obj: Any) -> Optional[int]:
    if isinstance(obj, dict):
        for key in ("order", "id", "order_id"):
            order_id = _safe_int(obj.get(key))
            if order_id is not None:
                return order_id
    return None


def _iter_dicts(payload: Any):
    if isinstance(payload, dict):
        yield payload
        for value in payload.values():
            yield from _iter_dicts(value)
    elif isinstance(payload, list):
        for item in payload:
            yield from _iter_dicts(item)


def _normalize_runtime_status(status_value: Any) -> str:
    haystack = str(status_value or "").strip().lower()
    if not haystack:
        return "unknown"
    if "completed" in haystack:
        return "completed"
    if "partial" in haystack:
        return "partial"
    if "canceled" in haystack or "cancelled" in haystack:
        return "canceled"
    if "failed" in haystack or haystack == "fail" or " error" in f" {haystack}" or haystack.startswith("error"):
        return "fail"
    if haystack in ("pending", "awaiting") or "in progress" in haystack or "processing" in haystack:
        return "pending"
    return "unknown"


def _is_incorrect_order_id_text(value: Any) -> bool:
    haystack = str(value or "").strip().lower()
    if not haystack:
        return False
    return any(token in haystack for token in [
        "incorrect order id",
        "incorrect order",
        "order id is incorrect",
        "order not found",
        "заказ не найден",
        "неверный id заказа",
        "не найден заказ",
    ])


def _build_status_result_from_entry(entry: Any) -> Dict:
    text_ = _stringify_for_matching(entry).strip()

    if _is_incorrect_order_id_text(text_):
        return {
            "ok": False,
            "error": "incorrect_order_id",
            "detail": text_ or "Incorrect order ID",
            "raw": entry,
        }

    mapped_error = _map_panel_status_from_text(text_)
    if mapped_error in ("unsupported_action", "service_inactive", "insufficient_funds", "user_inactive"):
        return {
            "ok": False,
            "error": mapped_error,
            "detail": text_ or mapped_error,
            "raw": entry,
        }

    if isinstance(entry, dict):
        status_value = entry.get("status")
        if status_value is not None:
            return {
                "ok": True,
                "status": _normalize_runtime_status(status_value),
                "charge": entry.get("charge", "0"),
                "currency": entry.get("currency", "USD"),
                "remains": entry.get("remains"),
                "start_count": entry.get("start_count"),
                "raw": entry,
            }

    if isinstance(entry, str):
        norm_status = _normalize_runtime_status(entry)
        if norm_status != "unknown":
            return {
                "ok": True,
                "status": norm_status,
                "charge": "0",
                "currency": "USD",
                "raw": entry,
            }

    return {
        "ok": False,
        "error": "unknown",
        "detail": text_ or "Не удалось подтвердить состояние заказа.",
        "raw": entry,
    }


def _fetch_single_order_status(service_number: int, twiboost_order_id: int, timeout: int = 15) -> Dict:
    cfg = load_config()
    service_cfg = cfg.get("services", {}).get(str(service_number))
    if not service_cfg:
        return {"ok": False, "error": "unknown", "detail": f"Нет настроек для service_number={service_number}"}

    api_url = str(service_cfg.get("api_url") or "").strip()
    api_key = service_cfg.get("api_key")
    if not api_url:
        return {"ok": False, "error": "unknown", "detail": f"Не указан api_url для service_number={service_number}"}

    invalid_key_payload = _validate_api_key_for_action(service_number, "status", api_key)
    if invalid_key_payload:
        return {
            "ok": False,
            "error": "user_inactive",
            "detail": invalid_key_payload.get("detail", "Некорректный API-ключ."),
        }

    req_params = {"action": "status", "order": twiboost_order_id, "key": api_key}

    try:
        response = requests.get(api_url, params=req_params, timeout=timeout)
        raw_text = response.text
        try:
            payload = response.json()
            invalid_json = False
        except Exception:
            payload = None
            invalid_json = True

        text_for_check = " ".join(part for part in [
            _stringify_for_matching(payload),
            _stringify_for_matching(raw_text),
        ] if part).strip()

        if _is_incorrect_order_id_text(text_for_check):
            return {
                "ok": False,
                "error": "incorrect_order_id",
                "detail": text_for_check or "Incorrect order ID",
                "raw": payload if payload is not None else raw_text,
            }

        classified = _classify_panel_api_result(
            action="status",
            response=response,
            payload=payload,
            raw_text=raw_text,
            invalid_json=invalid_json,
        )

        if classified.get("error") != "success":
            logger.error(
                f"STATUS CHECK ERROR: service=#{service_number}, order={twiboost_order_id}, "
                f"error={classified.get('error')}, detail={classified.get('detail')}"
            )
            return {
                "ok": False,
                "error": classified.get("error", "unknown"),
                "detail": classified.get("detail", "Не удалось подтвердить состояние заказа."),
                "raw": classified.get("response"),
            }

        return _build_status_result_from_entry(payload)
    except requests.exceptions.Timeout as ex:
        safe_ex = _sanitize_secret_text(ex)
        logger.error(f"STATUS CHECK TIMEOUT: service=#{service_number}, order={twiboost_order_id}, error={safe_ex}")
        return {"ok": False, "error": "timeout", "detail": safe_ex}
    except requests.exceptions.RequestException as ex:
        safe_ex = _sanitize_secret_text(ex)
        logger.error(f"STATUS CHECK NETWORK ERROR: service=#{service_number}, order={twiboost_order_id}, error={safe_ex}")
        return {"ok": False, "error": "network_error", "detail": safe_ex}
    except Exception as ex:
        safe_ex = _sanitize_secret_text(ex)
        logger.error(f"STATUS CHECK UNKNOWN ERROR: service=#{service_number}, order={twiboost_order_id}, error={safe_ex}")
        return {"ok": False, "error": "unknown", "detail": safe_ex}


def _extract_batch_status_entries(payload: Any, order_ids: List[int]) -> Dict[str, Any]:
    expected_ids = {str(order_id) for order_id in order_ids}

    if isinstance(payload, dict):
        nested = payload.get("orders")
        if isinstance(nested, dict):
            payload = nested

        direct = {str(k): v for k, v in payload.items() if str(k) in expected_ids}
        if direct:
            return direct

        mapped: Dict[str, Any] = {}
        for value in payload.values():
            if isinstance(value, dict):
                order_id = _extract_order_id_from_obj(value)
                if order_id is not None and str(order_id) in expected_ids:
                    mapped[str(order_id)] = value
        return mapped

    if isinstance(payload, list):
        mapped = {}
        for item in payload:
            if not isinstance(item, dict):
                continue
            order_id = _extract_order_id_from_obj(item)
            if order_id is not None and str(order_id) in expected_ids:
                mapped[str(order_id)] = item
        return mapped

    return {}


def _fetch_batch_order_status(service_number: int, order_ids: List[int], timeout: int = 20) -> Dict:
    cfg = load_config()
    service_cfg = cfg.get("services", {}).get(str(service_number))
    if not service_cfg:
        return {"ok": False, "error": "unknown", "detail": f"Нет настроек для service_number={service_number}"}

    api_url = str(service_cfg.get("api_url") or "").strip()
    api_key = service_cfg.get("api_key")
    if not api_url:
        return {"ok": False, "error": "unknown", "detail": f"Не указан api_url для service_number={service_number}"}

    invalid_key_payload = _validate_api_key_for_action(service_number, "status", api_key)
    if invalid_key_payload:
        return {
            "ok": False,
            "error": "user_inactive",
            "detail": invalid_key_payload.get("detail", "Некорректный API-ключ."),
        }

    orders_param = ",".join(str(order_id) for order_id in order_ids)
    req_params = {"action": "status", "orders": orders_param, "key": api_key}

    try:
        response = requests.get(api_url, params=req_params, timeout=timeout)
        raw_text = response.text
        try:
            payload = response.json()
            invalid_json = False
        except Exception:
            payload = None
            invalid_json = True

        text_for_check = " ".join(part for part in [
            _stringify_for_matching(payload),
            _stringify_for_matching(raw_text),
        ] if part).strip()

        if _is_incorrect_order_id_text(text_for_check):
            return {
                "ok": False,
                "error": "incorrect_order_id",
                "detail": text_for_check or "Incorrect order ID",
                "raw": payload if payload is not None else raw_text,
            }

        classified = _classify_panel_api_result(
            action="status",
            response=response,
            payload=payload,
            raw_text=raw_text,
            invalid_json=invalid_json,
        )

        if classified.get("error") != "success":
            logger.error(
                f"BATCH STATUS ERROR: service=#{service_number}, orders={orders_param}, "
                f"error={classified.get('error')}, detail={classified.get('detail')}"
            )
            return {
                "ok": False,
                "error": classified.get("error", "unknown"),
                "detail": classified.get("detail", "Не удалось обработать batch status ответ."),
                "raw": classified.get("response"),
            }

        entries = _extract_batch_status_entries(payload, order_ids)
        if entries:
            return {"ok": True, "entries": entries}

        fallback_result = _build_status_result_from_entry(payload)
        return {
            "ok": False,
            "error": fallback_result.get("error", "unknown"),
            "detail": fallback_result.get("detail", "Не удалось обработать batch status ответ."),
            "raw": payload,
        }
    except requests.exceptions.Timeout as ex:
        safe_ex = _sanitize_secret_text(ex)
        logger.error(f"BATCH STATUS TIMEOUT: service=#{service_number}, orders={orders_param}, error={safe_ex}")
        return {"ok": False, "error": "timeout", "detail": safe_ex}
    except requests.exceptions.RequestException as ex:
        safe_ex = _sanitize_secret_text(ex)
        logger.error(f"BATCH STATUS NETWORK ERROR: service=#{service_number}, orders={orders_param}, error={safe_ex}")
        return {"ok": False, "error": "network_error", "detail": safe_ex}
    except Exception as ex:
        safe_ex = _sanitize_secret_text(ex)
        logger.error(f"BATCH STATUS UNKNOWN ERROR: service=#{service_number}, orders={orders_param}, error={safe_ex}")
        return {"ok": False, "error": "unknown", "detail": safe_ex}


# =========================================================
# ORDER PROCESSING
# =========================================================

def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _parse_dt_or_none(value: Any) -> Optional[datetime]:
    raw_value = str(value or "").strip()
    if not raw_value:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f"):
        try:
            return datetime.strptime(raw_value, fmt)
        except Exception:
            continue
    try:
        return datetime.fromisoformat(raw_value)
    except Exception:
        return None


def _seconds_since_checked_at(value: Any) -> Optional[float]:
    dt_value = _parse_dt_or_none(value)
    if not dt_value:
        return None
    return max(0.0, (datetime.now() - dt_value).total_seconds())


def _extract_funpay_status_from_message(message_text: str) -> Tuple[Optional[str], Optional[str]]:
    text_ = normalize_incoming_text(message_text)
    if not text_:
        return None, None

    for funpay_status, patterns in FUNPAY_LIVE_STATUS_PATTERNS:
        for pattern in patterns:
            match = pattern.search(text_)
            if match:
                return funpay_status, match.group(1)
    return None, None


def _sync_funpay_status_from_message(message_text: str) -> bool:
    funpay_status, order_id = _extract_funpay_status_from_message(message_text)
    if not funpay_status or not order_id:
        return False

    order_data = orders.get_order_data(order_id)
    if not order_data:
        logger.info(f"FUNPAY STATUS LIVE: заказ #{order_id} не найден в orders_data.json (status={funpay_status})")
        return True

    previous_funpay_status = _get_effective_funpay_status(order_data)
    update_fields: Dict[str, Any] = {
        "funpay_status": funpay_status,
        "funpay_status_checked_at": _now_str(),
    }
    if funpay_status in ("refunded", "partially_refunded"):
        update_fields["refund_detected_at"] = _now_str()
        update_fields["refund_source"] = "funpay_message"

    if funpay_status in ("refunded", "partially_refunded"):
        update_fields["buyer_flow_state"] = BUYER_STATE_REFUNDED
        update_fields["saved_link"] = None
        update_fields["updated_at"] = _now_str()
        waiting_for_link.pop(str(order_id), None)
    orders.update_order_fields(order_id, **update_fields)
    updated_order = orders.get_order_data(order_id) or order_data
    if funpay_status == "refunded" and previous_funpay_status != "refunded":
        _attempt_panel_cancel_after_funpay_refund(updated_order, source="funpay_live")
    logger.info(f"FUNPAY STATUS LIVE: заказ #{order_id} обновлён до '{funpay_status}'")
    return True


def _map_cardinal_order_status_to_funpay_status(order_status: Any) -> Optional[str]:
    order_statuses = getattr(enums, "OrderStatuses", None)
    if order_statuses is not None:
        status_mapping = {
            getattr(order_statuses, "PAID", None): "open",
            getattr(order_statuses, "CLOSED", None): "closed",
            getattr(order_statuses, "REFUNDED", None): "refunded",
            getattr(order_statuses, "PARTIALLY_REFUNDED", None): "partially_refunded",
        }
        for candidate, normalized in status_mapping.items():
            if candidate is not None and order_status == candidate:
                return normalized

    raw_status = str(order_status or "").strip().lower().replace("-", "_").replace(" ", "_")
    if raw_status.endswith(".paid") or raw_status == "paid":
        return "open"
    if raw_status.endswith(".closed") or raw_status == "closed":
        return "closed"
    if raw_status.endswith(".refunded") or raw_status == "refunded":
        return "refunded"
    if "partially_refunded" in raw_status:
        return "partially_refunded"
    return None


def _fetch_funpay_status_via_cardinal(c: Cardinal, order_id_funpay: str) -> Dict[str, Any]:
    try:
        order_data = c.account.get_order(order_id_funpay)
        normalized_status = _map_cardinal_order_status_to_funpay_status(getattr(order_data, "status", None))
        if not normalized_status:
            return {
                "ok": False,
                "error": "unknown_funpay_status",
                "detail": f"Не удалось сопоставить order.status для заказа #{order_id_funpay}",
            }
        return {"ok": True, "funpay_status": normalized_status}
    except Exception as ex:
        return {"ok": False, "error": "cardinal_error", "detail": str(ex)}




def _refresh_funpay_status_for_order(
    c: Optional[Cardinal],
    order_record: Optional[Dict],
    force_check: bool = False,
) -> Dict:
    """Refreshes FunPay status for one stored order without breaking buyer-flow.

    This helper is intentionally conservative: if Cardinal/FunPay status check is
    unavailable, it returns the latest local record and does not invent a status.
    """
    if not isinstance(order_record, dict):
        return {}

    order_id_funpay = str(
        order_record.get("order_id")
        or order_record.get("order_id_funpay")
        or ""
    ).strip().lstrip("#")
    if not order_id_funpay:
        return dict(order_record)

    latest_order = dict(orders.get_order_data(order_id_funpay) or order_record)
    latest_order["_funpay_status_verified_now"] = False

    if not force_check and not _funpay_status_needs_recheck(latest_order, FUNPAY_STATUS_RECENT_CHECK_SECONDS):
        return latest_order

    if c is None:
        return latest_order

    previous_funpay_status = _get_effective_funpay_status(latest_order)
    result = _fetch_funpay_status_via_cardinal(c, order_id_funpay)
    checked_at = _now_str()

    if not result.get("ok"):
        # Never advance the successful-check timestamp on an error.
        logger.warning(f"FUNPAY STATUS REFRESH FAILED: order=#{order_id_funpay}, error={result.get('error')}")
        return latest_order

    new_funpay_status = _normalize_funpay_status(result.get("funpay_status"))
    if not new_funpay_status:
        return latest_order
    if previous_funpay_status in ("refunded", "partially_refunded") and new_funpay_status in ("open", "closed"):
        logger.warning(f"FUNPAY STATUS CONFLICT: order=#{order_id_funpay}; local refund retained")
        return latest_order

    update_fields: Dict[str, Any] = {
        "funpay_status": new_funpay_status,
        "funpay_status_checked_at": checked_at,
    }

    if new_funpay_status in ("refunded", "partially_refunded"):
        update_fields.update(
            {
                "buyer_flow_state": BUYER_STATE_REFUNDED,
                "saved_link": None,
                "refund_detected_at": checked_at,
                "refund_source": "refund_gate_refresh",
                "updated_at": checked_at,
            }
        )
        waiting_for_link.pop(order_id_funpay, None)

    try:
        orders.update_order_fields(order_id_funpay, **update_fields)
    except Exception as ex:
        logger.warning(f"FUNPAY STATUS REFRESH SAVE FAILED: order=#{order_id_funpay}, error={ex}")
        latest_order.update(update_fields)
        latest_order["_funpay_status_verified_now"] = True
        return latest_order

    refreshed_order = dict(orders.get_order_data(order_id_funpay) or latest_order)
    refreshed_order.update(update_fields)
    refreshed_order["_funpay_status_verified_now"] = True

    if new_funpay_status == "refunded" and previous_funpay_status != "refunded":
        try:
            _attempt_panel_cancel_after_funpay_refund(refreshed_order, source="refund_gate_refresh")
        except Exception as ex:
            logger.warning(f"PANEL CANCEL AFTER REFUND GATE FAILED: order=#{order_id_funpay}, error={ex}")

    return refreshed_order


def _apply_refund_gate(
    c: Optional[Cardinal],
    order_record: Optional[Dict],
    notify_chat_id: Optional[int] = None,
    force_check: bool = False,
) -> bool:
    """Blocks buyer actions when the related FunPay order is refunded.

    Returns True when the caller must stop further buyer-flow processing.
    """
    if not isinstance(order_record, dict):
        return force_check

    latest_order = _refresh_funpay_status_for_order(c, order_record, force_check=force_check)
    if not isinstance(latest_order, dict) or not latest_order:
        latest_order = order_record

    if not _is_order_refundedish(latest_order):
        if force_check and not latest_order.get("_funpay_status_verified_now"):
            if notify_chat_id is not None and c is not None:
                try:
                    _send_buyer_message(c, notify_chat_id,
                        "Не удалось проверить статус заказа FunPay. Повторите после восстановления связи.")
                except Exception:
                    logger.warning("Не удалось уведомить покупателя о недоступной проверке статуса")
            return True
        return False

    order_id_funpay = str(
        latest_order.get("order_id")
        or latest_order.get("order_id_funpay")
        or order_record.get("order_id")
        or order_record.get("order_id_funpay")
        or ""
    ).strip().lstrip("#")

    if order_id_funpay:
        try:
            orders.update_order_fields(
                order_id_funpay,
                buyer_flow_state=BUYER_STATE_REFUNDED,
                saved_link=None,
                updated_at=_now_str(),
            )
        except Exception as ex:
            logger.warning(f"REFUND GATE SAVE FAILED: order=#{order_id_funpay}, error={ex}")
        waiting_for_link.pop(order_id_funpay, None)

    if notify_chat_id is not None and c is not None:
        try:
            _send_buyer_message(c, notify_chat_id, BUYER_REFUND_BLOCK_TEXT)
        except Exception as ex:
            logger.warning(f"REFUND GATE NOTIFY FAILED: order=#{order_id_funpay}, error={ex}")

    return True


def _attempt_panel_cancel_after_funpay_refund(order_record: Optional[Dict], source: str = "funpay_refund") -> bool:
    if not isinstance(order_record, dict):
        return False

    order_id_funpay = str(order_record.get("order_id") or "")
    if not order_id_funpay:
        return False
    if _get_effective_funpay_status(order_record) != "refunded":
        return False

    cfg = load_config()
    if not bool(cfg.get("try_panel_cancel_after_funpay_refund", False)):
        logger.info(f"PANEL CANCEL SKIPPED: order=#{order_id_funpay}, source={source}, reason=disabled_by_config")
        return False

    if order_record.get("panel_refund_cancel_attempted_at"):
        return False

    twiboost_order_id = order_record.get("id_zakaz")
    service_number = order_record.get("service_number")
    if not twiboost_order_id or service_number in (None, ""):
        logger.info(
            f"PANEL CANCEL SKIPPED: order=#{order_id_funpay}, source={source}, reason=missing_order_or_service"
        )
        return False

    service_cfg = (cfg.get("services") or {}).get(str(service_number))
    if not isinstance(service_cfg, dict):
        logger.info(
            f"PANEL CANCEL SKIPPED: order=#{order_id_funpay}, source={source}, reason=service_not_found, service=#{service_number}"
        )
        return False

    api_url = str(service_cfg.get("api_url") or "").strip()
    api_key = str(service_cfg.get("api_key") or "").strip()
    if not api_url or not api_key:
        logger.info(
            f"PANEL CANCEL SKIPPED: order=#{order_id_funpay}, source={source}, reason=service_credentials_missing, service=#{service_number}"
        )
        return False

    attempted_at = _now_str()
    orders.update_order_fields(order_id_funpay, panel_refund_cancel_attempted_at=attempted_at)

    try:
        response = requests.get(
            api_url,
            params={"action": "cancel", "order": twiboost_order_id, "key": api_key},
            timeout=10,
        )
        response_text = (response.text or "").strip()
        if len(response_text) > 300:
            response_text = response_text[:300] + "…"
        try:
            payload = response.json()
        except Exception:
            payload = response_text or f"HTTP {response.status_code}"
        orders.update_order_fields(
            order_id_funpay,
            panel_refund_cancel_result=f"HTTP {response.status_code}: {payload}",
        )
        logger.info(
            f"PANEL CANCEL ATTEMPT: order=#{order_id_funpay}, source={source}, service=#{service_number}, "
            f"panel_order={twiboost_order_id}, http_status={response.status_code}, result={payload}"
        )
        return True
    except Exception as ex:
        safe_ex = _sanitize_secret_text(ex)
        orders.update_order_fields(order_id_funpay, panel_refund_cancel_result=f"error: {safe_ex}")
        logger.warning(
            f"PANEL CANCEL FAILED: order=#{order_id_funpay}, source={source}, service=#{service_number}, "
            f"panel_order={twiboost_order_id}, error={safe_ex}"
        )
        return False


def _record_plugin_start_state():
    state = _safe_load_json(AUTOSMM_STATE_PATH, {})
    if not isinstance(state, dict):
        state = {}
    state["last_plugin_start_at"] = _now_str()
    _safe_write_json(AUTOSMM_STATE_PATH, state)


def _funpay_status_needs_recheck(order_record: Dict, min_age_seconds: int) -> bool:
    checked_age = _seconds_since_checked_at(order_record.get("funpay_status_checked_at"))
    if checked_age is None:
        return True
    return checked_age >= int(min_age_seconds)


def _collect_funpay_status_candidates(all_orders: List[Dict], recovery: bool = False) -> List[Dict]:
    open_candidates: List[Dict] = []
    closed_candidates: List[Dict] = []

    for order_record in all_orders:
        order_id = str(order_record.get("order_id") or "")
        if not order_id:
            continue

        effective_funpay_status = _get_effective_funpay_status(order_record)
        if effective_funpay_status in ("refunded", "partially_refunded"):
            continue

        if effective_funpay_status in (None, "open"):
            if _funpay_status_needs_recheck(order_record, FUNPAY_STATUS_RECENT_CHECK_SECONDS):
                open_candidates.append(order_record)
            continue

        if recovery and effective_funpay_status == "closed":
            if _funpay_status_needs_recheck(order_record, FUNPAY_STATUS_RECOVERY_CLOSED_SECONDS):
                closed_candidates.append(order_record)

    def _sort_key(order_record: Dict):
        checked_dt = _parse_dt_or_none(order_record.get("funpay_status_checked_at"))
        created_at = int(order_record.get("created_at") or 0)
        return (checked_dt is not None, checked_dt or datetime.min, created_at)

    open_candidates = sorted(open_candidates, key=_sort_key)
    if not recovery:
        return open_candidates

    closed_candidates = sorted(closed_candidates, key=_sort_key)
    combined = open_candidates + closed_candidates
    return combined[:FUNPAY_STATUS_RECOVERY_MAX_ORDERS]


def _run_funpay_status_sync(c: Cardinal, recovery: bool = False):
    try:
        all_orders = orders.load_orders_data()
    except Exception as ex:
        logger.error(f"Ошибка при загрузке orders_data.json для funpay status sync: {ex}")
        return

    candidates = _collect_funpay_status_candidates(all_orders, recovery=recovery)
    if not candidates:
        return

    sync_type = "recovery-check" if recovery else "background funpay sync"
    logger.info(f"FUNPAY STATUS SYNC: {sync_type}, orders={len(candidates)}")

    for order_record in candidates:
        if not RUNNING:
            break

        order_id_funpay = str(order_record.get("order_id"))
        result = _fetch_funpay_status_via_cardinal(c, order_id_funpay)
        checked_at = _now_str()

        if result.get("ok"):
            new_funpay_status = result.get("funpay_status")
            previous_funpay_status = _get_effective_funpay_status(order_record)
            update_fields: Dict[str, Any] = {
                "funpay_status": new_funpay_status,
                "funpay_status_checked_at": checked_at,
            }
            if new_funpay_status in ("refunded", "partially_refunded"):
                update_fields["buyer_flow_state"] = BUYER_STATE_REFUNDED
                update_fields["saved_link"] = None
                update_fields["updated_at"] = _now_str()
                waiting_for_link.pop(str(order_id_funpay), None)
            orders.update_order_fields(order_id_funpay, **update_fields)
            updated_order = orders.get_order_data(order_id_funpay) or order_record
            if new_funpay_status == "refunded" and previous_funpay_status != "refunded":
                _attempt_panel_cancel_after_funpay_refund(updated_order, source=sync_type)
            logger.info(f"FUNPAY STATUS SYNC: order=#{order_id_funpay}, status={new_funpay_status}, source={sync_type}")
            continue

        orders.update_order_fields(order_id_funpay, funpay_status_checked_at=checked_at)
        logger.warning(
            f"FUNPAY STATUS SYNC FAILED: order=#{order_id_funpay}, source={sync_type}, "
            f"error={result.get('error')}, detail={result.get('detail')}"
        )


def _extract_refund_order_id_from_message(message_text: str) -> Optional[str]:
    text_ = normalize_incoming_text(message_text)
    if not text_:
        return None

    for pattern in REFUND_SYNC_PATTERNS:
        match = pattern.search(text_)
        if match:
            return match.group(1)
    return None


def _sync_refund_from_funpay_message(message_text: str) -> bool:
    return _sync_funpay_status_from_message(message_text)


def _mark_order_unknown(order_record: Dict, stop_reason: str, log_detail: str, alert_reason: str = "не удалось подтвердить состояние заказа"):
    order_id_funpay = str(order_record.get("order_id"))
    logger.error(f"ORDER STATUS UNKNOWN: order=#{order_id_funpay}, reason={stop_reason}, detail={log_detail}")
    fields = {
        "status": "unknown",
        "status_stop_reason": stop_reason,
        "status_last_error": stop_reason,
        "status_last_checked_at": _now_str(),
    }
    orders.update_order_fields(order_id_funpay, **fields)
    order_record.update(fields)
    _send_manual_check_alert_once(order_record, alert_reason)


PANEL_SERVICES_CACHE: Dict[int, Dict[str, Any]] = {}
PANEL_SERVICES_CACHE_TTL = 300
LOT_FIELDS_PRICE_CACHE: Dict[int, Dict[str, Any]] = {}
LOT_FIELDS_PRICE_CACHE_TTL = 300


def _get_usd_rub_rate(cfg: Optional[Dict] = None) -> float:
    cfg = cfg or load_config()
    try:
        rate = float(cfg.get("usd_rub_rate", 95.0) or 95.0)
        return rate if rate > 0 else 95.0
    except Exception:
        return 95.0


def _convert_amount_to_rub(amount: float, currency: str, cfg: Optional[Dict] = None) -> Tuple[float, bool]:
    curr = str(currency or "RUB").upper().strip()
    try:
        val = float(amount or 0.0)
    except Exception:
        val = 0.0
    if curr in ("RUB", "₽", ""):
        return round(val, 2), True
    if curr in ("USD", "$"):
        return round(val * _get_usd_rub_rate(cfg), 2), True
    return round(val, 2), False


def _get_panel_services_map(service_number: int, force_refresh: bool = False) -> Tuple[bool, Dict[int, Dict[str, Any]], str]:
    now_ts = time.time()
    cached = PANEL_SERVICES_CACHE.get(int(service_number))
    if not force_refresh and cached and (now_ts - float(cached.get("ts", 0))) < PANEL_SERVICES_CACHE_TTL:
        return True, cached.get("services", {}), "OK"

    cfg = load_config()
    service_cfg = (cfg.get("services") or {}).get(str(service_number))
    if not isinstance(service_cfg, dict):
        return False, {}, f"Нет настроек панели #{service_number}"

    api_url = str(service_cfg.get("api_url") or "").strip()
    api_key = _normalize_api_key(service_cfg.get("api_key"))
    invalid_key_payload = _validate_api_key_for_action(service_number, "services", api_key)
    if invalid_key_payload or not api_url:
        return False, {}, (invalid_key_payload or {}).get("detail", "Не задан URL/ключ панели")

    try:
        resp = requests.get(api_url, params={"action": "services", "key": api_key}, timeout=15)
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, list):
            return False, {}, f"Неожиданный ответ action=services: {str(payload)[:150]}"
        services_map: Dict[int, Dict[str, Any]] = {}
        for item in payload:
            if not isinstance(item, dict):
                continue
            sid = _safe_int(item.get("service"))
            if sid is not None:
                services_map[sid] = item
        PANEL_SERVICES_CACHE[int(service_number)] = {"ts": now_ts, "services": services_map}
        return True, services_map, "OK"
    except Exception as ex:
        safe_ex = _sanitize_secret_text(ex)
        logger.warning(f"{LOGGER_PREFIX} SERVICES FETCH FAILED: service=#{service_number}, error={safe_ex}")
        return False, {}, safe_ex


def _get_service_min_quantity(service_number: int, service_id: int) -> Optional[int]:
    ok, services_map, _ = _get_panel_services_map(service_number)
    if not ok:
        return None
    srv_item = services_map.get(int(service_id))
    if not isinstance(srv_item, dict):
        return None
    return _safe_int(srv_item.get("min"))


def _handle_partial_auto_topup(c: Cardinal, order_record: Dict, remains_value: int) -> bool:
    order_id_funpay = str(order_record.get("order_id") or "")
    if not order_id_funpay or remains_value <= 0:
        return False

    with _get_order_lock(order_id_funpay):
        latest = orders.get_order_data(order_id_funpay)
        if not latest or _get_panel_order_id(latest) != _get_panel_order_id(order_record):
            return False
        if _is_order_refundedish(latest):
            return False
        if str(latest.get("status") or "").strip().lower() != "partial":
            return False
        order_record.update(latest)

        retry_count = int(latest.get("partial_retry_count", 0) or 0)
        if retry_count >= 2:
            logger.warning(f"{LOGGER_PREFIX} PARTIAL TOP-UP LIMIT REACHED: order=#{order_id_funpay}, attempts={retry_count}")
            _send_manual_check_alert_once(order_record, f"заказ Partial (остаток {remains_value}), лимит авто-докрута (2 попытки) исчерпан")
            return False

        service_number = _safe_int(order_record.get("service_number")) or 1
        service_id = _safe_int(order_record.get("service_id"))
        if service_id is None:
            lot_res = resolve_lot_by_description(
                order_record.get("lot_title") or order_record.get("service_name") or "",
                1,
            )
            service_id = _safe_int(lot_res.get("service_id"))
            if service_id is not None:
                orders.update_order_fields(order_id_funpay, service_id=service_id)
                order_record["service_id"] = service_id

        saved_link = str(order_record.get("saved_link") or order_record.get("customer_url") or "").strip()
        if service_id is None or not saved_link:
            logger.warning(f"{LOGGER_PREFIX} PARTIAL TOP-UP SKIPPED: order=#{order_id_funpay}, missing service_id or link")
            _send_manual_check_alert_once(order_record, f"заказ Partial (остаток {remains_value}), не найден service_id или ссылка")
            return False

        service_min = _get_service_min_quantity(service_number, service_id)
        if service_min is not None and remains_value < service_min:
            logger.warning(
                f"{LOGGER_PREFIX} PARTIAL TOP-UP BELOW MIN: order=#{order_id_funpay}, remains={remains_value}, min={service_min}"
            )
            if not order_record.get("partial_min_alert_sent", False):
                _send_admin_order_alert(
                    order_id_funpay=order_id_funpay,
                    reason=f"статус Partial: остаток {remains_value} меньше минимума услуги ({service_min})",
                    bot_action="дозаказ не отправлен из-за ограничения min на панели",
                    action="докрутите остаток вручную или согласуйте с покупателем",
                    title="⚠️ Partial: остаток меньше min услуги",
                )
                orders.update_order_fields(order_id_funpay, partial_min_alert_sent=True)
                order_record["partial_min_alert_sent"] = True
            return False

        previous = latest.get("partial_add_claim")
        if previous and not (
            previous.get("state") == "rejected" or
            (previous.get("state") == "created" and previous.get("panel_id") == _get_panel_order_id(latest))
        ):
            _send_manual_check_alert_once(latest, "неясный результат предыдущего дозаказа; повтор заблокирован")
            return False
        fresh = _fetch_funpay_status_via_cardinal(c, order_id_funpay)
        if not fresh.get("ok") or fresh.get("funpay_status") != "open":
            return False
        new_attempt = max(retry_count, int((previous or {}).get("attempt") or 0)) + 1
        if new_attempt > 2:
            return False
        claim = {"state": "sending", "phase": "partial", "attempt": new_attempt,
                 "service_number": service_number, "source_panel_id": _get_panel_order_id(latest), "ts": time.time()}
        if not _persist_panel_claim(order_id_funpay, claim, previous, "partial_add_claim"):
            return False
        orders.update_order_fields(
            order_id_funpay,
            partial_retry_count=new_attempt,
            updated_at=_now_str(),
        )
        order_record["partial_retry_count"] = new_attempt

        ok, new_panel_id, payload = send_order_to_service(
            c=c,
            service_number=service_number,
            service_id=service_id,
            link=saved_link,
            quantity=remains_value,
        )
        result_claim = _panel_claim_result(order_id_funpay, claim, ok, new_panel_id, payload, "partial_add_claim")
        if ok and new_panel_id is not None:
            orders.update_order_fields(
                order_id_funpay,
                id_zakaz=new_panel_id,
                panel_order_id=new_panel_id,
                status="pending",
                panel_status="pending",
                buyer_flow_state=BUYER_STATE_PANEL_CREATED,
                is_partial_topup=True,
                partial_topup_quantity=remains_value,
                left_quantity=remains_value,
                status_last_error=None,
                status_stop_reason=None,
                updated_at=_now_str(),
            )
            order_record.update({
                "id_zakaz": new_panel_id,
                "panel_order_id": new_panel_id,
                "status": "pending",
                "panel_status": "pending",
                "buyer_flow_state": BUYER_STATE_PANEL_CREATED,
                "is_partial_topup": True,
                "partial_topup_quantity": remains_value,
                "left_quantity": remains_value,
            })
            logger.info(
                f"{LOGGER_PREFIX} PARTIAL AUTO-TOPUP CREATED: order=#{order_id_funpay}, new_panel_id={new_panel_id}, remains={remains_value}, attempt={new_attempt}/2"
            )
            _send_admin_order_alert(
                order_id_funpay=order_id_funpay,
                reason=f"статус Partial (остаток: {remains_value} ед.)",
                bot_action=f"автоматически создан дозаказ #{new_panel_id} на {remains_value} ед. (попытка {new_attempt}/2)",
                action="дополнительных действий не требуется",
                title="🔄 AutoSMM: авто-докрут Partial",
            )
            return True

        err_detail = payload.get("detail") or payload.get("error") or "unknown"
        logger.error(f"{LOGGER_PREFIX} PARTIAL AUTO-TOPUP FAILED: order=#{order_id_funpay}, remains={remains_value}, error={err_detail}")
        _send_admin_order_alert(
            order_id_funpay=order_id_funpay,
            reason=f"статус Partial (остаток {remains_value}), авто-докрут не удался: {err_detail}",
            bot_action=f"попытка дозаказа {new_attempt}/2 завершилась ошибкой",
            action="проверьте заказ на панели вручную",
            title="⚠️ AutoSMM: ошибка авто-докрута Partial",
        )
        return False


def _handle_canceled_order_relink(c: Cardinal, order_record: Dict, remains_from_panel: Optional[int] = None) -> bool:
    order_id_funpay = str(order_record.get("order_id") or "")
    buyer_chat_id = _safe_int(order_record.get("chat_id"))
    if not order_id_funpay or buyer_chat_id is None:
        return False
    if _is_order_refundedish(order_record):
        return False
    latest = orders.get_order_data(order_id_funpay)
    if not latest or _is_order_refundedish(latest) or str(latest.get("status", "")).lower() != "canceled":
        return False
    panel_id = _get_panel_order_id(order_record)
    if not panel_id or panel_id != _get_panel_order_id(latest):
        return False
    prior = latest.get("panel_add_claim")
    extra = latest.get("partial_add_claim")
    if extra or (latest.get("bonus_add_claim") or {}).get("state") in ("sending", "unknown"):
        _send_manual_check_alert_once(latest, "отменён дозаказ/есть неясная дополнительная закупка; требуется ручная сверка")
        return False
    if prior and (prior.get("state") != "created" or prior.get("panel_id") != panel_id):
        _send_manual_check_alert_once(latest, "отмена не соответствует сохранённой заявке; требуется ручная сверка")
        return False
    canceled_claim = {"state": "canceled", "panel_id": panel_id, "phase": "confirmed_relink"}
    if not _persist_panel_claim(order_id_funpay, canceled_claim, prior):
        return False

    is_partial_topup = bool(order_record.get("is_partial_topup", False)) or int(order_record.get("partial_retry_count", 0) or 0) > 0
    preserved_remains = (
        _safe_int(remains_from_panel)
        or _safe_int(order_record.get("partial_topup_quantity"))
        or _safe_int(order_record.get("left_quantity"))
        or _safe_int(order_record.get("quantity"))
        or 0
    )
    if preserved_remains <= 0:
        preserved_remains = _safe_int(order_record.get("quantity")) or 0

    orders.update_order_fields(
        order_id_funpay,
        id_zakaz=None,
        panel_order_id=None,
        status="pending",
        panel_status="canceled_relink",
        buyer_flow_state=BUYER_STATE_WAITING_LINK,
        saved_link=None,
        left_quantity=preserved_remains,
        partial_topup_quantity=preserved_remains if is_partial_topup else None,
        status_last_error="canceled",
        status_stop_reason=None,
        updated_at=_now_str(),
    )
    order_record.update({
        "id_zakaz": None,
        "panel_order_id": None,
        "status": "pending",
        "panel_status": "canceled_relink",
        "buyer_flow_state": BUYER_STATE_WAITING_LINK,
        "saved_link": None,
        "left_quantity": preserved_remains,
    })

    ctx = _build_waiting_context_from_order(order_record) or {}
    ctx.update({
        "order_id_funpay": order_id_funpay,
        "chat_id": buyer_chat_id,
        "buyer_id": order_record.get("buyer_id"),
        "real_amount": preserved_remains,
        "state": BUYER_STATE_WAITING_LINK,
        "step": "await_link",
        "link": "",
        "is_partial_topup": is_partial_topup,
    })
    waiting_for_link[order_id_funpay] = ctx
    _set_selected_order_for_buyer(order_record.get("buyer_id"), buyer_chat_id, order_id_funpay)

    lot_title = _format_buyer_lot_title(order_record)
    if is_partial_topup and preserved_remains > 0:
        buyer_msg = (
            f"⚠️ Дозаказ на остаток по заказу #{order_id_funpay} был отменён сервисом.\n\n"
            f"📦 Лот: {lot_title}\n"
            f"📊 Невыполненный остаток: {preserved_remains} ед.\n\n"
            "Возможные причины отмены:\n"
            "• профиль, группа или канал закрыты (приватный доступ);\n"
            "• пост/видео удалены или указана неверная ссылка.\n\n"
            f"Пожалуйста, откройте доступ и отправьте корректную ссылку (начиная с https://) для докрута остатка {preserved_remains} ед."
        )
    else:
        buyer_msg = (
            f"⚠️ Заказ #{order_id_funpay} был отменён сервисом.\n\n"
            f"📦 Лот: {lot_title}\n\n"
            "Возможные причины отмены:\n"
            "• профиль, группа или канал закрыты (приватный доступ);\n"
            "• пост/видео удалены или указана неверная ссылка.\n\n"
            "Пожалуйста, откройте доступ и отправьте корректную ссылку (начиная с https://), чтобы перезапустить выполнение."
        )

    _send_buyer_message(c, buyer_chat_id, buyer_msg)
    logger.info(
        f"{LOGGER_PREFIX} CANCELED -> RE-REQUEST LINK: order=#{order_id_funpay}, is_partial_topup={is_partial_topup}, remains={preserved_remains}"
    )
    return True


def _apply_status_result(c: Cardinal, order_record: Dict, result: Dict, background_sync: bool = False):
    order_id_funpay = str(order_record.get("order_id"))
    # Polling results belong to the exact panel ID that was queried. Serialize
    # against relink/add/cancel and discard any result for a superseded panel.
    with _get_order_lock(order_id_funpay):
        latest = orders.get_order_data(order_id_funpay)
        polled_id = _get_panel_order_id(order_record)
        if not latest or not polled_id or _get_panel_order_id(latest) != polled_id:
            return

        mapped_status = str(result.get("status", "unknown") or "unknown").lower()

        progress_fields: Dict[str, Any] = {"panel_status": mapped_status}
        remains_value = _safe_int(result.get("remains"))
        total_quantity = _safe_int(order_record.get("total_quantity") or order_record.get("quantity")) or 0
        if remains_value is not None:
            progress_fields["left_quantity"] = max(0, remains_value)
            if total_quantity:
                done_quantity = max(0, total_quantity - progress_fields["left_quantity"])
                progress_fields["done_quantity"] = done_quantity
                progress_fields["progress_percent"] = int(max(0, min(100, round((done_quantity / total_quantity) * 100))))
        elif mapped_status == "completed" and total_quantity:
            progress_fields["done_quantity"] = total_quantity
            progress_fields["left_quantity"] = 0
            progress_fields["progress_percent"] = 100

        if mapped_status == "completed":
            progress_fields["buyer_flow_state"] = BUYER_STATE_COMPLETED
        elif mapped_status in ("fail", "canceled", "unknown"):
            progress_fields["buyer_flow_state"] = BUYER_STATE_FAILED
        else:
            progress_fields["buyer_flow_state"] = BUYER_STATE_PANEL_CREATED

        update_fields = {
            "status": mapped_status,
            "status_last_checked_at": _now_str(),
            "status_last_error": None,
            "incorrect_order_id_attempts": 0,
            "updated_at": _now_str(),
            **progress_fields,
        }

        if mapped_status == "unknown":
            update_fields["status_stop_reason"] = "unknown_status"
        else:
            update_fields["status_stop_reason"] = None

        orders.update_order_fields(order_id_funpay, **update_fields)
        order_record.update(update_fields)

        charge_raw = result.get("charge", "0")
        currency = str(result.get("currency", "USD") or "USD").upper().strip()
        try:
            charge = float(charge_raw)
        except Exception:
            charge = 0.0

        panel_oid = _get_panel_order_id(order_record)
        try:
            analytics.update_order_charge_and_net(
                order_id_funpay,
                charge,
                currency=currency,
                panel_order_id=panel_oid,
            )
        except Exception as ex:
            logger.error(f"{LOGGER_PREFIX} Не удалось обновить затраты/профит для заказа #{order_id_funpay}: {ex}")

        if mapped_status == "completed":
            _send_completion_notification_if_needed(c, order_record)
            try:
                _check_and_process_review_bonus(c, order_record)
            except Exception as ex:
                logger.warning(f"{LOGGER_PREFIX} REVIEW BONUS CHECK ON COMPLETE ERROR: order=#{order_id_funpay}, error={ex}")
        elif mapped_status == "partial":
            if remains_value is not None and remains_value > 0:
                _handle_partial_auto_topup(c, order_record, remains_value)
        elif mapped_status == "canceled":
            _handle_canceled_order_relink(c, order_record, remains_from_panel=remains_value)
        elif mapped_status == "unknown":
            _send_manual_check_alert_once(order_record, "не удалось подтвердить состояние заказа")


def _try_rebind_order_panel(c: Cardinal, order_record: Dict, background_sync: bool = False) -> bool:
    order_id_funpay = str(order_record.get("order_id"))
    current_service_number = int(order_record.get("service_number") or 1)
    twiboost_order_id = order_record.get("id_zakaz")
    cfg = load_config()

    service_numbers = []
    for srv_num in cfg.get("services", {}).keys():
        try:
            service_numbers.append(int(srv_num))
        except Exception:
            continue

    for service_number in sorted(service_numbers):
        if service_number == current_service_number:
            continue

        result = _fetch_single_order_status(service_number, twiboost_order_id)
        if result.get("ok"):
            logger.warning(
                f"ORDER PANEL REBOUND: FunPay order #{order_id_funpay}, panel {current_service_number} -> {service_number}"
            )
            orders.update_order_fields(
                order_id_funpay,
                service_number=service_number,
                incorrect_order_id_attempts=0,
                status_last_error=None,
                status_last_checked_at=_now_str(),
                status_stop_reason=None,
            )
            order_record["service_number"] = service_number
            order_record["incorrect_order_id_attempts"] = 0
            _apply_status_result(c, order_record, result, background_sync=background_sync)
            return True

    attempts = int(order_record.get("incorrect_order_id_attempts", 0) or 0) + 1
    fields = {
        "incorrect_order_id_attempts": attempts,
        "status_last_error": "incorrect_order_id",
        "status_last_checked_at": _now_str(),
    }

    if attempts >= INCORRECT_ORDER_ID_MAX_ATTEMPTS:
        fields.update({
            "status": "unknown",
            "status_stop_reason": "incorrect_order_id",
        })
        orders.update_order_fields(order_id_funpay, **fields)
        order_record.update(fields)
        logger.warning(
            f"ORDER STATUS STOPPED: order #{order_id_funpay} переведён в unknown после {attempts} попыток lookup по incorrect order id"
        )
        _send_manual_check_alert_once(order_record, "не удалось подтвердить состояние заказа")
    else:
        orders.update_order_fields(order_id_funpay, **fields)
        order_record.update(fields)
        logger.warning(
            f"ORDER REBIND RETRY: order #{order_id_funpay}, попытка {attempts}/{INCORRECT_ORDER_ID_MAX_ATTEMPTS}"
        )

    return False


def _sync_single_order_status(c: Cardinal, order_record: Dict, background_sync: bool = False):
    if not order_record:
        return
    if _is_order_refundedish(order_record):
        return
    if str(order_record.get("status", "unknown") or "unknown").lower() != "pending":
        return

    twiboost_order_id = order_record.get("id_zakaz")
    service_number = int(order_record.get("service_number") or 1)
    order_id_funpay = str(order_record.get("order_id"))

    result = _fetch_single_order_status(service_number, twiboost_order_id)
    if result.get("ok"):
        _apply_status_result(c, order_record, result, background_sync=background_sync)
        return

    error_code = result.get("error", "unknown")
    detail = result.get("detail", "")
    logger.warning(f"STATUS CHECK RESULT: order=#{order_id_funpay}, service=#{service_number}, error={error_code}, detail={detail}")

    if error_code == "incorrect_order_id":
        _try_rebind_order_panel(c, order_record, background_sync=background_sync)
        return

    if error_code in ("network_error", "http_error", "invalid_json", "user_inactive", "service_inactive", "insufficient_funds", "unsupported_action"):
        orders.update_order_fields(
            order_id_funpay,
            status_last_error=error_code,
            status_last_checked_at=_now_str(),
        )
        return

    _mark_order_unknown(order_record, "status_unknown", detail)


def _is_batch_transport_error(error_code: Any) -> bool:
    return str(error_code or "").strip().lower() in ("timeout", "network_error", "invalid_json", "http_error", "unknown")


def _save_batch_failure_for_chunk(chunk: List[Dict], error_code: Any, detail: Any):
    batch_error = f"batch_{str(error_code or 'unknown').strip().lower() or 'unknown'}"
    checked_at = _now_str()
    for order_record in chunk:
        order_id_funpay = str(order_record.get("order_id") or "")
        if not order_id_funpay:
            continue
        orders.update_order_fields(
            order_id_funpay,
            status_last_error=batch_error,
            status_last_checked_at=checked_at,
        )
        order_record["status_last_error"] = batch_error
        order_record["status_last_checked_at"] = checked_at
    logger.warning(f"BATCH STATUS SOFT FAIL: error={batch_error}, detail={detail}")


def _check_pending_orders_batch(c: Cardinal):
    try:
        all_orders = orders.load_orders_data()
    except Exception as ex:
        logger.error(f"Ошибка при загрузке orders_data.json для batch status: {ex}")
        return

    pending_orders = []
    for order_record in all_orders:
        status_ = str(order_record.get("status", "unknown") or "unknown").lower()
        if _safe_int(order_record.get("id_zakaz")) is None:
            continue
        if status_ == "pending" and not _is_order_refundedish(order_record):
            pending_orders.append(order_record)

    if not pending_orders:
        return

    grouped: Dict[int, List[Dict]] = {}
    for order_record in pending_orders:
        service_number = int(order_record.get("service_number") or 1)
        grouped.setdefault(service_number, []).append(order_record)

    for service_number, orders_group in grouped.items():
        for start_idx in range(0, len(orders_group), STATUS_BATCH_SIZE):
            chunk = orders_group[start_idx:start_idx + STATUS_BATCH_SIZE]
            order_ids = [int(order_record.get("id_zakaz")) for order_record in chunk if _safe_int(order_record.get("id_zakaz")) is not None]
            if not order_ids:
                continue

            result = _fetch_batch_order_status(service_number, order_ids)
            if not result.get("ok"):
                error_code = result.get("error", "unknown")
                detail = result.get("detail", "")

                if _is_batch_transport_error(error_code):
                    logger.warning(
                        f"BATCH STATUS RETRY: service=#{service_number}, orders={order_ids}, error={error_code}, detail={detail}"
                    )
                    retry_result = _fetch_batch_order_status(service_number, order_ids)
                    if not retry_result.get("ok"):
                        _save_batch_failure_for_chunk(chunk, retry_result.get("error", error_code), retry_result.get("detail", detail))
                        continue
                    result = retry_result
                else:
                    _save_batch_failure_for_chunk(chunk, error_code, detail)
                    continue

            entries = result.get("entries", {}) or {}
            for order_record in chunk:
                order_key = str(order_record.get("id_zakaz"))
                entry = entries.get(order_key)
                if entry is None:
                    logger.warning(
                        f"BATCH STATUS MISSING ENTRY: service=#{service_number}, order={order_key}. Перехожу на single status."
                    )
                    _sync_single_order_status(c, order_record, background_sync=True)
                    continue

                entry_result = _build_status_result_from_entry(entry)
                if entry_result.get("ok"):
                    _apply_status_result(c, order_record, entry_result, background_sync=True)
                    continue

                entry_error = entry_result.get("error", "unknown")
                logger.warning(
                    f"BATCH STATUS ENTRY ERROR: order={order_record.get('order_id')}, service=#{service_number}, error={entry_error}, detail={entry_result.get('detail')}"
                )

                if entry_error == "incorrect_order_id":
                    _try_rebind_order_panel(c, order_record, background_sync=True)
                    continue

                if entry_error in ("network_error", "http_error", "invalid_json", "user_inactive", "service_inactive", "insufficient_funds", "unsupported_action"):
                    orders.update_order_fields(
                        str(order_record.get("order_id")),
                        status_last_error=entry_error,
                        status_last_checked_at=_now_str(),
                    )
                    continue

                _mark_order_unknown(order_record, "status_unknown", entry_result.get("detail", ""))


def refund_order(
    c: Cardinal,
    order_id_funpay: str,
    buyer_chat_id: int,
    reason: str,
    detailed_reason: str = None,
    bot_action: Optional[str] = None,
    admin_action: Optional[str] = None,
    success_title: str = "↩️ Выполнен возврат средств",
    failure_title: str = "⚠️ Заказ требует ручной проверки",
):
    """
    Обработка возврата средств с короткими admin alerts и полными техническими деталями только в логах.
    """
    cfg = load_config()
    auto_refunds = cfg.get("auto_refunds", True)

    if detailed_reason is None:
        detailed_reason = reason

    order_data = orders.get_order_data(order_id_funpay)
    if order_data and _is_order_refundedish(order_data):
        logger.info(f"Заказ #{order_id_funpay} уже был возвращен. Пропуск.")
        return

    if order_data and any((order_data.get(field) or {}).get("state") in ("sending", "unknown")
                          for field in ("panel_add_claim", "partial_add_claim", "bonus_add_claim")):
        logger.warning(f"REFUND BLOCKED: unknown panel state for #{order_id_funpay}")
        return
    success_bot_action = (
        f"{bot_action}; затем возврат выполнен автоматически" if bot_action else "возврат выполнен автоматически"
    )
    success_admin_action = "дополнительных действий не требуется"
    failure_bot_action = bot_action or "автоматический возврат не выполнен"
    failure_admin_action = admin_action or "выполните возврат вручную"

    if auto_refunds:
        fresh = _fetch_funpay_status_via_cardinal(c, str(order_id_funpay))
        if not fresh.get("ok") or fresh.get("funpay_status") != "open":
            logger.warning(f"REFUND BLOCKED: order=#{order_id_funpay}; live status not paid")
            return
        try:
            c.account.refund(order_id_funpay)
        except Exception as ex:
            logger.error(f"Результат возврата заказа #{order_id_funpay} не подтверждён: {_sanitize_secret_text(ex)}")
            orders.update_order_fields(order_id_funpay, buyer_flow_state=BUYER_STATE_FAILED, updated_at=_now_str())
            _send_admin_order_alert(order_id_funpay=order_id_funpay, reason=reason,
                                    bot_action="результат возврата не подтверждён",
                                    action="сверьте статус FunPay до любого повторного возврата", title=failure_title)
            return
        try:
            orders.update_order_fields(order_id_funpay, funpay_status="refunded", buyer_flow_state=BUYER_STATE_REFUNDED, saved_link=None, refund_detected_at=_now_str(), refund_source="auto_refund", updated_at=_now_str())
            saved = orders.get_order_data(order_id_funpay)
            if not saved or not _is_order_refundedish(saved):
                raise RuntimeError("Refund state not persisted")
            waiting_for_link.pop(str(order_id_funpay), None)
        except Exception:
            logger.error(f"Возврат #{order_id_funpay} принят, но локальное сохранение требует сверки")
            _send_admin_order_alert(order_id_funpay=order_id_funpay, reason=reason,
                                    bot_action="FunPay принял возврат; ошибка локальной записи",
                                    action="сверьте статус; не повторяйте автоматически", title=failure_title)
            return
        try:
            _send_buyer_message(c, buyer_chat_id, f"❌ Ваши средства возвращены по причине: {reason}")
            _send_admin_order_alert(
                order_id_funpay=order_id_funpay,
                reason=reason,
                bot_action=success_bot_action,
                action=success_admin_action,
                title=success_title,
            )
            logger.info(
                f"Заказ #{order_id_funpay} был отменён (refund) для покупателя {buyer_chat_id}. "
                f"Причина: {reason}. Технические детали: {detailed_reason}"
            )
        except Exception as ex:
            logger.warning(f"Возврат #{order_id_funpay} сохранён; уведомление не отправлено: {_sanitize_secret_text(ex)}")
    else:
        logger.warning(f"Для заказа #{order_id_funpay} требуется ручной возврат. Технические детали: {detailed_reason}")
        orders.update_order_fields(order_id_funpay, buyer_flow_state=BUYER_STATE_FAILED, updated_at=_now_str())
        _send_admin_order_alert(
            order_id_funpay=order_id_funpay,
            reason=reason,
            bot_action=bot_action or "автоматический возврат отключён",
            action=admin_action or "выполните возврат вручную",
            title=failure_title,
        )


def check_order_status(
    c: Cardinal,
    twiboost_order_id: int,
    buyer_chat_id: int,
    link: str,
    order_id_funpay: str,
    attempt: int = 1
):
    """
    Одноразовая синхронизация статуса заказа. Дальнейший мониторинг выполняется batch-потоком.
    """
    order_record = orders.get_order_data(order_id_funpay)
    if not order_record:
        logger.warning(f"Заказ {order_id_funpay} не найден при check_order_status.")
        return

    _sync_single_order_status(c, order_record)


def start_order_checking(c: Cardinal):
    logger.info("Запуск batch status мониторинга pending-заказов")
    _record_plugin_start_state()

    try:
        _run_funpay_status_sync(c, recovery=True)
    except Exception as ex:
        logger.error(f"Ошибка в recovery-check funpay status: {ex}")

    last_funpay_status_sync_ts = time.time()

    while RUNNING:
        try:
            _check_pending_orders_batch(c)
        except Exception as ex:
            logger.error(f"{LOGGER_PREFIX} Ошибка в batch status мониторинге: {ex}")

        try:
            _poll_pending_review_bonuses(c)
        except Exception as ex:
            logger.error(f"{LOGGER_PREFIX} Ошибка в проверке бонусов за отзыв: {ex}")

        try:
            if time.time() - last_funpay_status_sync_ts >= FUNPAY_STATUS_SYNC_INTERVAL_SECONDS:
                _run_funpay_status_sync(c, recovery=False)
                last_funpay_status_sync_ts = time.time()
        except Exception as ex:
            logger.error(f"Ошибка в background funpay status sync: {ex}")

        for _ in range(STATUS_BATCH_INTERVAL_SECONDS):
            if not RUNNING:
                break
            time.sleep(1)


def _find_lot_matches_by_description(description: Any) -> List[Tuple[str, Dict]]:
    description_text = str(description or "")
    live_lots = _get_live_lot_mapping()
    matches: List[Tuple[str, Dict]] = []
    for lot_key, lot_data in live_lots.items():
        if not isinstance(lot_data, dict):
            continue
        lot_name = str(lot_data.get("name") or "").strip()
        if not lot_name:
            continue
        try:
            if re.search(re.escape(lot_name), description_text, re.IGNORECASE):
                matches.append((str(lot_key), lot_data))
        except Exception:
            continue
    return matches


def _build_resolved_lot_result(lot_key: str, lot_data: Dict, description: str, order_amount: int) -> Dict[str, Any]:
    try:
        base_q = int(lot_data.get("quantity") or 0)
    except Exception:
        base_q = 0
    try:
        amount = int(order_amount or 1)
    except Exception:
        amount = 1
    real_q = base_q * amount
    return {
        "ok": True,
        "service_id": lot_data.get("service_id"),
        "real_amount": real_q,
        "service_number": lot_data.get("service_number", 1),
        "lot_key": lot_key,
        "lot_title": lot_data.get("name") or str(description or ""),
        "lot_data": lot_data,
    }


def _format_ambiguous_lot_matches(matches: List[Tuple[str, Dict]]) -> List[Dict[str, Any]]:
    return [
        {
            "lot_key": lot_key,
            "name": lot_data.get("name"),
            "service_id": lot_data.get("service_id"),
            "quantity": lot_data.get("quantity"),
            "service_number": lot_data.get("service_number", 1),
        }
        for lot_key, lot_data in matches
    ]


def resolve_lot_by_description(description: str, order_amount: int, lot_id: Optional[int] = None) -> Dict[str, Any]:
    live_lots = _get_live_lot_mapping()

    # 1) Точное совпадение по lot_id FunPay
    target_lot_id = _safe_int(lot_id)
    if target_lot_id is not None:
        id_matches: List[Tuple[str, Dict]] = []
        for lot_key, lot_data in live_lots.items():
            if not isinstance(lot_data, dict):
                continue
            if _safe_int(lot_data.get("lot_id")) == target_lot_id:
                id_matches.append((str(lot_key), lot_data))
        if len(id_matches) == 1:
            lot_key, lot_data = id_matches[0]
            return _build_resolved_lot_result(lot_key, lot_data, description, order_amount)
        if len(id_matches) > 1:
            logger.warning(
                f"{LOGGER_PREFIX} LOT MATCH AMBIGUOUS BY LOT_ID: found %s matches for lot_id=%s",
                len(id_matches),
                target_lot_id,
            )
            return {"ok": False, "error": "ambiguous_match", "matches": _format_ambiguous_lot_matches(id_matches)}

    # 2) Точное совпадение нормализованного названия
    norm_description = str(description or "").strip().lower()
    if norm_description:
        exact_matches: List[Tuple[str, Dict]] = []
        for lot_key, lot_data in live_lots.items():
            if not isinstance(lot_data, dict):
                continue
            lot_name = str(lot_data.get("name") or "").strip()
            if not lot_name:
                continue
            if lot_name.lower() == norm_description:
                exact_matches.append((str(lot_key), lot_data))
        if len(exact_matches) == 1:
            lot_key, lot_data = exact_matches[0]
            return _build_resolved_lot_result(lot_key, lot_data, description, order_amount)
        if len(exact_matches) > 1:
            logger.warning(
                f"{LOGGER_PREFIX} LOT MATCH AMBIGUOUS EXACT NAME: found %s matches for description=%r",
                len(exact_matches),
                str(description or "")[:300],
            )
            return {"ok": False, "error": "ambiguous_match", "matches": _format_ambiguous_lot_matches(exact_matches)}

    # 3) Поиск по подстроке с приоритетом самого длинного (специфичного) совпадения
    matches = _find_lot_matches_by_description(description)
    if not matches:
        logger.warning(f"{LOGGER_PREFIX} LOT MATCH FAILED: no matches for description=%r", str(description or "")[:300])
        return {"ok": False, "error": "no_match", "matches": []}

    if len(matches) > 1:
        max_len = max(len(str(ld.get("name") or "").strip()) for _, ld in matches)
        longest_matches = [
            (lk, ld)
            for lk, ld in matches
            if len(str(ld.get("name") or "").strip()) == max_len
        ]
        if len(longest_matches) == 1:
            lot_key, lot_data = longest_matches[0]
            return _build_resolved_lot_result(lot_key, lot_data, description, order_amount)

        logger.warning(
            f"{LOGGER_PREFIX} LOT MATCH AMBIGUOUS: found %s matches for description=%r",
            len(longest_matches),
            str(description or "")[:300],
        )
        return {"ok": False, "error": "ambiguous_match", "matches": _format_ambiguous_lot_matches(longest_matches)}

    lot_key, lot_data = matches[0]
    return _build_resolved_lot_result(lot_key, lot_data, description, order_amount)


def _is_lot_match_no_match(result: Dict[str, Any]) -> bool:
    return not bool(result.get("ok")) and str(result.get("error") or "") == "no_match"


def _is_lot_match_ambiguous(result: Dict[str, Any]) -> bool:
    return not bool(result.get("ok")) and str(result.get("error") or "") == "ambiguous_match"


def get_tg_id_by_description(description: str, order_amount: int) -> Tuple[int, int, int] | None:
    result = resolve_lot_by_description(description, order_amount)
    if not result.get("ok"):
        return None
    return result.get("service_id"), result.get("real_amount"), result.get("service_number", 1)


def _send_lot_match_manual_alert(order_id_funpay: Any, description: Any, resolve_result: Dict[str, Any]):
    cfg = load_config()
    notification_chat_id = cfg.get("notification_chat_id")
    if not notification_chat_id or bot is None:
        return

    error_code = str(resolve_result.get("error") or "unknown")
    if error_code == "ambiguous_match":
        lines = [
            "⚠️ AutoSMM: найдено несколько подходящих лотов",
            "",
            f"Заказ FunPay: #{order_id_funpay}",
            "Описание заказа:",
            str(description or "—"),
            "",
            "AutoSMM не может безопасно выбрать услугу панели.",
            "",
            "Совпадения:",
        ]
        for idx, item in enumerate(resolve_result.get("matches") or [], start=1):
            lines.append(
                f"{idx}. {item.get('lot_key')} — {item.get('name') or '—'} | "
                f"ID услуги: {item.get('service_id') or '—'} | "
                f"Кол-во: {item.get('quantity') or '—'} | "
                f"Панель: {item.get('service_number') or '—'}"
            )
        lines.extend(["", "Действие:", "проверьте привязку лота вручную."])
    else:
        lines = [
            "⚠️ AutoSMM: не удалось определить лот",
            "",
            f"Заказ FunPay: #{order_id_funpay}",
            "Описание заказа:",
            str(description or "—"),
            "",
            "AutoSMM не нашёл подходящий лот в настройках.",
            "",
            "Действие:",
            "проверьте привязки лотов вручную.",
        ]

    try:
        bot.send_message(notification_chat_id, "\n".join(lines))
    except Exception as ex:
        logger.error(f"Не удалось отправить alert по lot matching для заказа #{order_id_funpay}: {ex}")


def _extract_http_link(text_value: Any) -> Optional[str]:
    match = BUYER_LINK_RE.search(str(text_value or ""))
    return match.group(1).strip() if match else None


def _looks_like_link_without_https(text_value: Any) -> bool:
    text = str(text_value or "").strip()
    if not text or _extract_http_link(text):
        return False
    if re.search(r"(?i)\bwww\.[a-z0-9.-]+\.[a-z]{2,}\S*", text):
        return True
    if re.search(r"(?i)\b[a-z0-9-]+(?:\.[a-z0-9-]+)+/\S*", text):
        return True
    if re.fullmatch(r"@[A-Za-z0-9_.-]{3,}", text):
        return True
    return False


LINK_TARGET_LABELS = {
    "auto": "🤖 Авто (по услуге)",
    "post": "📝 Только пост / видео",
    "channel": "📢 Только канал / профиль",
    "any": "🌐 Любая ссылка",
}

PLATFORM_LINK_EXAMPLES = {
    "telegram": {
        "name": "Telegram",
        "post": "https://t.me/channelname/123",
        "channel": "https://t.me/channelname",
    },
    "vk": {
        "name": "VK",
        "post": "https://vk.com/wall-123456_789",
        "channel": "https://vk.com/groupname",
    },
    "instagram": {
        "name": "Instagram",
        "post": "https://www.instagram.com/p/C123456789/",
        "channel": "https://www.instagram.com/username/",
    },
    "tiktok": {
        "name": "TikTok",
        "post": "https://www.tiktok.com/@username/video/7123456789012345678",
        "channel": "https://www.tiktok.com/@username",
    },
    "youtube": {
        "name": "YouTube",
        "post": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "channel": "https://www.youtube.com/@channelname",
    },
    "twitter": {
        "name": "X (Twitter)",
        "post": "https://x.com/username/status/1234567890123456789",
        "channel": "https://x.com/username",
    },
    "rutube": {
        "name": "Rutube",
        "post": "https://rutube.ru/video/0123456789abcdef0123456789abcdef/",
        "channel": "https://rutube.ru/channel/12345678/",
    },
    "dzen": {
        "name": "Дзен",
        "post": "https://dzen.ru/a/Z123456789abcdef",
        "channel": "https://dzen.ru/channelname",
    },
    "ok": {
        "name": "Одноклассники (OK)",
        "post": "https://ok.ru/group/123456789/topic/987654321",
        "channel": "https://ok.ru/group/123456789",
    },
}


def _classify_social_link(link: str) -> Tuple[Optional[str], Optional[str], str]:
    """
    Определяет платформу и тип цели ссылки:
    - 'post': конкретный пост, видео, клип, рилс, шортс, статья
    - 'channel': канал, профиль, группа, сообщество
    - None: тип не определён
    """
    try:
        parsed = urlparse(str(link or "").strip())
    except Exception:
        return None, None, ""

    host = (parsed.hostname or "").strip().lower().strip(".")
    if host.startswith("www."):
        host = host[4:]
    path = (parsed.path or "").strip()
    segments = [seg for seg in path.split("/") if seg]
    query = parse_qs(parsed.query or "")

    # 1. Telegram
    if host in ("t.me", "telegram.me") or host.endswith(".t.me"):
        if not segments:
            return "telegram", None, "Telegram"
        first = segments[0].lower()
        if first.startswith("+") or first == "joinchat":
            return "telegram", "channel", "Telegram"
        if first == "c":
            if len(segments) >= 3 and segments[2].isdigit():
                return "telegram", "post", "Telegram"
            return "telegram", "channel", "Telegram"
        if first == "s":
            if len(segments) >= 3 and segments[2].isdigit():
                return "telegram", "post", "Telegram"
            if len(segments) >= 2:
                return "telegram", "channel", "Telegram"
            return "telegram", None, "Telegram"
        if len(segments) >= 2 and segments[1].isdigit():
            return "telegram", "post", "Telegram"
        if len(segments) == 1:
            return "telegram", "channel", "Telegram"
        return "telegram", None, "Telegram"

    # 2. VK
    if host in ("vk.com", "m.vk.com") or host.endswith(".vk.com"):
        w_param = ",".join(query.get("w", []))
        z_param = ",".join(query.get("z", []))
        if re.search(r"(?:^|/)(?:wall|video|clip|photo)-?\d+_\d+", path, re.I) or re.search(r"(?:wall|video|clip|photo)-?\d+_\d+", w_param + " " + z_param, re.I):
            return "vk", "post", "VK"
        if segments:
            first = segments[0].lower()
            if first in ("feed", "im", "friends", "groups", "settings", "apps"):
                return "vk", None, "VK"
            return "vk", "channel", "VK"
        return "vk", None, "VK"

    # 3. Instagram
    if host == "instagram.com" or host.endswith(".instagram.com"):
        if not segments:
            return "instagram", None, "Instagram"
        first = segments[0].lower()
        if first in ("p", "reel", "reels", "tv") and len(segments) >= 2:
            return "instagram", "post", "Instagram"
        if first in ("explore", "stories", "direct", "accounts"):
            return "instagram", None, "Instagram"
        return "instagram", "channel", "Instagram"

    # 4. TikTok
    if host in ("tiktok.com", "vm.tiktok.com", "vt.tiktok.com") or host.endswith(".tiktok.com"):
        if host in ("vm.tiktok.com", "vt.tiktok.com") and segments:
            return "tiktok", "post", "TikTok"
        if not segments:
            return "tiktok", None, "TikTok"
        first = segments[0].lower()
        if first == "t" and len(segments) >= 2:
            return "tiktok", "post", "TikTok"
        if first.startswith("@"):
            if len(segments) >= 3 and segments[1].lower() in ("video", "photo"):
                return "tiktok", "post", "TikTok"
            return "tiktok", "channel", "TikTok"
        return "tiktok", None, "TikTok"

    # 5. YouTube
    if host in ("youtube.com", "m.youtube.com", "youtu.be") or host.endswith(".youtube.com"):
        if host == "youtu.be":
            return ("youtube", "post", "YouTube") if segments else ("youtube", None, "YouTube")
        if not segments:
            return "youtube", None, "YouTube"
        first = segments[0].lower()
        if first == "watch" and query.get("v"):
            return "youtube", "post", "YouTube"
        if first in ("shorts", "live", "embed") and len(segments) >= 2:
            return "youtube", "post", "YouTube"
        if first.startswith("@") or (first in ("channel", "c", "user") and len(segments) >= 2):
            return "youtube", "channel", "YouTube"
        return "youtube", None, "YouTube"

    # 6. X / Twitter
    if host in ("x.com", "twitter.com", "mobile.twitter.com", "mobile.x.com"):
        if not segments:
            return "twitter", None, "X (Twitter)"
        if "status" in [s.lower() for s in segments[1:]]:
            return "twitter", "post", "X (Twitter)"
        first = segments[0].lower()
        if first not in ("home", "explore", "notifications", "messages", "i", "search", "settings"):
            return "twitter", "channel", "X (Twitter)"
        return "twitter", None, "X (Twitter)"

    # 7. Rutube
    if host == "rutube.ru" or host.endswith(".rutube.ru"):
        if not segments:
            return "rutube", None, "Rutube"
        first = segments[0].lower()
        if first in ("video", "shorts") and len(segments) >= 2:
            return "rutube", "post", "Rutube"
        if first == "play" and len(segments) >= 3 and segments[1].lower() == "embed":
            return "rutube", "post", "Rutube"
        if first in ("channel", "u") and len(segments) >= 2:
            return "rutube", "channel", "Rutube"
        return "rutube", None, "Rutube"

    # 8. Dzen
    if host == "dzen.ru" or host.endswith(".dzen.ru"):
        if not segments:
            return "dzen", None, "Дзен"
        first = segments[0].lower()
        if first in ("a", "media", "shorts", "b") and len(segments) >= 2:
            return "dzen", "post", "Дзен"
        if first == "video" and len(segments) >= 3 and segments[1].lower() == "watch":
            return "dzen", "post", "Дзен"
        if first == "id" and len(segments) >= 2:
            return "dzen", "channel", "Дзен"
        if len(segments) == 1 and first not in ("news", "video", "articles", "subscriptions"):
            return "dzen", "channel", "Дзен"
        return "dzen", None, "Дзен"

    # 9. OK (Одноклассники)
    if host == "ok.ru" or host.endswith(".ok.ru"):
        if not segments:
            return "ok", None, "Одноклассники (OK)"
        lower_segs = [s.lower() for s in segments]
        if lower_segs[0] in ("video", "live", "topic") and len(segments) >= 2:
            return "ok", "post", "Одноклассники (OK)"
        if "topic" in lower_segs or "statuses" in lower_segs:
            return "ok", "post", "Одноклассники (OK)"
        if lower_segs[0] in ("profile", "group") and len(segments) >= 2:
            return "ok", "channel", "Одноклассники (OK)"
        if len(segments) == 1 and lower_segs[0] not in ("feed", "messages", "guests", "marks", "settings"):
            return "ok", "channel", "Одноклассники (OK)"
        return "ok", None, "Одноклассники (OK)"

    return None, None, ""


def _infer_expected_link_type(lot_data: Optional[Dict]) -> str:
    if not isinstance(lot_data, dict):
        return "any"
    mode = str(lot_data.get("link_target_type") or "auto").strip().lower()
    if mode in ("post", "channel", "any"):
        return mode

    lot_name = str(lot_data.get("name") or "").lower()
    if not lot_name:
        return "any"

    channel_keywords = (
        "подписчик", "фолловер", "follower", "subscriber", "канал", "профиль",
        "групп", "сообществ", "аккаунт", "участник", "друз", "чата", "в чат",
    )
    post_keywords = (
        "просмотр", "лайк", "like", "view", "реакц", "репост", "коммент",
        "пост", "видео", "ролик", "клип", "рилс", "reel", "short", "шортс",
        "истори", "stor", "голос", "опрос", "буст", "boost", "прослуш",
    )
    has_channel = any(kw in lot_name for kw in channel_keywords)
    has_post = any(kw in lot_name for kw in post_keywords)
    if has_channel and not has_post:
        return "channel"
    if has_post and not has_channel:
        return "post"
    return "any"


def is_valid_link(link: str) -> Tuple[bool, str]:
    raw_link = str(link or "").strip()
    if not raw_link.startswith("https://"):
        return False, INVALID_LINK_SCHEME_TEXT

    try:
        parsed = urlparse(raw_link)
    except Exception:
        return False, "❌ Не удалось прочитать ссылку."

    hostname = (parsed.hostname or "").strip().lower().strip(".")
    if hostname.startswith("www."):
        hostname = hostname[4:]
    if not hostname:
        return False, "❌ Не удалось определить домен ссылки."

    for allowed_domain in load_valid_links():
        domain = _normalize_allowed_domain(allowed_domain)
        if not domain:
            continue
        if hostname == domain or hostname.endswith("." + domain):
            return True, f"✅ Ссылка корректна ({domain})."

    return False, INVALID_LINK_DOMAIN_TEXT


def validate_link_for_lot(link: str, lot_data: Optional[Dict] = None) -> Tuple[bool, str]:
    ok, domain_msg = is_valid_link(link)
    if not ok:
        return False, domain_msg

    expected_type = _infer_expected_link_type(lot_data)
    if expected_type not in ("post", "channel"):
        return True, domain_msg

    platform_key, detected_type, platform_name = _classify_social_link(link)
    if not platform_key or not detected_type:
        return True, domain_msg

    if expected_type == "post" and detected_type == "channel":
        example = (PLATFORM_LINK_EXAMPLES.get(platform_key) or {}).get("post") or "https://..."
        return False, (
            f"❌ Вы отправили ссылку на канал/профиль ({platform_name}), а для этой услуги нужна ссылка на конкретный пост или видео.\n\n"
            f"📌 Пример правильной ссылки:\n{example}\n\n"
            "Пожалуйста, пришлите ссылку на пост или видео."
        )

    if expected_type == "channel" and detected_type == "post":
        example = (PLATFORM_LINK_EXAMPLES.get(platform_key) or {}).get("channel") or "https://..."
        return False, (
            f"❌ Вы отправили ссылку на пост/видео ({platform_name}), а для этой услуги нужна ссылка на канал, группу или профиль.\n\n"
            f"📌 Пример правильной ссылки:\n{example}\n\n"
            "Пожалуйста, пришлите ссылку на канал или профиль."
        )

    return True, domain_msg



# =========================================================
# BUYER FLOW / RECOVERY
# =========================================================

class _SafeTemplateDict(dict):
    def __missing__(self, key):
        return ""


def split_message_by_lines(text, max_lines: int = 18) -> List[str]:
    max_lines = max(1, int(max_lines or 18))
    lines = str(text or "").splitlines()
    if not lines:
        return [""]
    chunks: List[str] = []
    current: List[str] = []
    for line in lines:
        if len(current) >= max_lines:
            chunks.append("\n".join(current).rstrip())
            current = []
        current.append(line)
    if current:
        chunks.append("\n".join(current).rstrip())
    return [chunk for chunk in chunks if chunk != ""] or [""]


def _collect_panel_scrub_tokens(cfg: Optional[Dict] = None) -> Tuple[set, List[str]]:
    cfg = cfg or load_config()
    domains = set()
    names = []
    generic_names = {"сервис", "service", "панель", "panel", "api", "smm", "смм"}
    for srv_num, srv_data in (cfg.get("services") or {}).items():
        if not isinstance(srv_data, dict):
            continue
        domain = _extract_service_domain(srv_data.get("api_url"))
        if domain:
            host_only = domain.split(":", 1)[0].lower()
            if host_only and host_only not in ("example.com", "funpay.com"):
                domains.add(host_only)
        raw_name = str(srv_data.get("name") or "").strip()
        cleaned_name = re.sub(r"\s*#\d+\s*$", "", raw_name).strip()
        if cleaned_name and len(cleaned_name) >= 3 and cleaned_name.lower() not in generic_names:
            names.append(cleaned_name)
    return domains, sorted(set(names), key=len, reverse=True)


def scrub_outgoing(text: Any, preserve_urls: Optional[List[str]] = None) -> str:
    raw_text = str(text or "")
    if not raw_text:
        return ""

    preserved_set = {str(u or "").strip() for u in (preserve_urls or []) if str(u or "").strip()}
    for found_url in BUYER_LINK_RE.findall(raw_text):
        u_clean = found_url.strip()
        try:
            host = (urlparse(u_clean).hostname or "").lower()
            if host == "funpay.com" or host.endswith(".funpay.com"):
                preserved_set.add(u_clean)
        except Exception:
            pass

    placeholders: Dict[str, str] = {}
    working = raw_text
    for idx, p_url in enumerate(sorted(preserved_set, key=len, reverse=True)):
        if p_url in working:
            token = f"__AUTOSMM_PRESERVE_URL_{idx}__"
            placeholders[token] = p_url
            working = working.replace(p_url, token)

    panel_domains, panel_names = _collect_panel_scrub_tokens()

    def _replace_url(match):
        url_str = match.group(0)
        try:
            host = (urlparse(url_str).hostname or "").lower()
            if host.startswith("www."):
                host = host[4:]
        except Exception:
            host = ""
        for p_dom in panel_domains:
            if host == p_dom or host.endswith("." + p_dom):
                return "[сервис]"
        return url_str

    working = BUYER_LINK_RE.sub(_replace_url, working)

    for p_dom in sorted(panel_domains, key=len, reverse=True):
        working = re.sub(r"(?i)(?<![A-Za-z0-9_.-])(?:www\.)?" + re.escape(p_dom) + r"(?:/\S*)?", "[сервис]", working)

    for p_name in panel_names:
        working = re.sub(r"(?i)(?<!\w)" + re.escape(p_name) + r"(?:\s*#\d+)?(?!\w)", "сервис", working)

    for token, orig_url in placeholders.items():
        working = working.replace(token, orig_url)

    return working


def _send_buyer_message(c: Cardinal, chat_id: int, text: str, max_lines: int = 18, preserve_urls: Optional[List[str]] = None):
    cleaned = scrub_outgoing(text, preserve_urls=preserve_urls)
    for chunk in split_message_by_lines(cleaned, max_lines=max_lines):
        c.send_message(chat_id, chunk)


def _order_ref_candidates(raw_ref: Any) -> List[str]:
    value = str(raw_ref or "").strip().lstrip("#")
    if not value:
        return []
    candidates = [value]
    if value.lower().startswith("fp") and len(value) > 2:
        candidates.append(value[2:])
    return [candidate.upper() for candidate in candidates if candidate]


def _matches_order_ref(order_id: Any, raw_ref: Any) -> bool:
    order_value = str(order_id or "").strip().lstrip("#").upper()
    return bool(order_value and order_value in _order_ref_candidates(raw_ref))


def _buyer_selection_key(buyer_id: Any, chat_id: Any) -> str:
    return f"buyer:{buyer_id}" if buyer_id not in (None, "") else f"chat:{chat_id}"


def _get_panel_order_id(order_record: Optional[Dict]) -> Optional[int]:
    if not isinstance(order_record, dict):
        return None
    for field_name in ("panel_order_id", "twiboost_id", "id_zakaz"):
        value = _safe_int(order_record.get(field_name))
        if value is not None:
            return value
    return None


def _has_panel_order(order_record: Optional[Dict]) -> bool:
    return _get_panel_order_id(order_record) is not None


def _state_from_step(step_value: Any) -> str:
    step = str(step_value or "").strip().lower()
    if step == "await_confirm":
        return BUYER_STATE_WAITING_CONFIRM
    if step in ("paused", "link_paused"):
        return BUYER_STATE_LINK_PAUSED
    return BUYER_STATE_WAITING_LINK


def _step_from_state(state_value: Any) -> str:
    state = str(state_value or "").strip().lower()
    if state == BUYER_STATE_WAITING_CONFIRM:
        return "await_confirm"
    if state == BUYER_STATE_LINK_PAUSED:
        return "paused"
    return "await_link"


def _get_buyer_flow_state(order_record: Optional[Dict]) -> str:
    if not isinstance(order_record, dict):
        return BUYER_STATE_WAITING_LINK
    if _is_order_refundedish(order_record):
        return BUYER_STATE_REFUNDED

    explicit_state = str(order_record.get("buyer_flow_state") or "").strip().lower()
    panel_status = str(order_record.get("status") or order_record.get("panel_status") or "").strip().lower()

    if _has_panel_order(order_record):
        if panel_status == "completed":
            return BUYER_STATE_COMPLETED
        if panel_status in ("fail", "failed", "canceled", "cancelled", "unknown"):
            return BUYER_STATE_FAILED
        return BUYER_STATE_PANEL_CREATED

    if explicit_state in {
        BUYER_STATE_WAITING_LINK,
        BUYER_STATE_LINK_PAUSED,
        BUYER_STATE_WAITING_CONFIRM,
        BUYER_STATE_PANEL_CREATED,
        BUYER_STATE_COMPLETED,
        BUYER_STATE_FAILED,
        BUYER_STATE_REFUNDED,
    }:
        return explicit_state
    return _state_from_step(order_record.get("step"))


def _extract_progress_values(order_record: Optional[Dict]) -> Dict[str, Any]:
    order_record = order_record or {}
    total = _safe_int(order_record.get("total_quantity") or order_record.get("quantity") or order_record.get("real_amount") or order_record.get("order_amount")) or 0
    done = _safe_int(order_record.get("done_quantity"))
    left = _safe_int(order_record.get("left_quantity"))
    if left is None:
        left = _safe_int(order_record.get("remains"))
    if done is None and total and left is not None:
        done = max(0, total - max(0, left))
    if left is None and total and done is not None:
        left = max(0, total - max(0, done))
    if done is None:
        done = 0
    if left is None:
        left = max(0, total - done) if total else 0
    progress_percent = int(max(0, min(100, round((done / total) * 100)))) if total > 0 else 0
    return {"total_quantity": total, "done_quantity": done, "left_quantity": left, "progress_percent": progress_percent}


def _build_template_context(order_record: Optional[Dict] = None, extra: Optional[Dict] = None) -> Dict[str, Any]:
    merged = {**dict(order_record or {}), **dict(extra or {})}
    progress = _extract_progress_values(merged)
    panel_order_id = merged.get("panel_order_id") or merged.get("twiboost_id") or merged.get("id_zakaz") or ""
    lot_title = merged.get("lot_title") or merged.get("service_name") or merged.get("orderDesc") or ""
    order_price = merged.get("order_price") or merged.get("summa") or merged.get("orderPrice") or ""
    order_amount = merged.get("order_amount") or merged.get("amount") or merged.get("orderAmount") or ""
    ctx = {
        "buyer_username": merged.get("buyer_username") or "",
        "lot_title": lot_title,
        "order_id_funpay": merged.get("order_id_funpay") or merged.get("order_id") or "",
        "order_price": order_price,
        "order_amount": order_amount,
        "currency": merged.get("currency") or "RUB",
        "link": merged.get("link") or merged.get("saved_link") or merged.get("customer_url") or "",
        "panel_order_id": panel_order_id,
        "panel_status": merged.get("panel_status") or merged.get("status") or "",
        "funpay_status": _get_effective_funpay_status(merged) or merged.get("funpay_status") or "",
        "bonus_quantity": merged.get("bonus_quantity") or "",
        "bonus_order_id": merged.get("bonus_order_id") or merged.get("bonus_panel_order_id") or "",
        **progress,
    }
    ctx["orderDesc"] = ctx["lot_title"]
    ctx["orderPrice"] = ctx["order_price"]
    ctx["orderAmount"] = ctx["order_amount"]
    ctx["twiboost_id"] = ctx["panel_order_id"]
    return {key: (0 if value is None and key in ("total_quantity", "done_quantity", "left_quantity", "progress_percent") else ("" if value is None else value)) for key, value in ctx.items()}


def _render_template(template_text: str, order_record: Optional[Dict] = None, extra: Optional[Dict] = None) -> str:
    try:
        return str(template_text or "").format_map(_SafeTemplateDict(_build_template_context(order_record, extra)))
    except Exception as ex:
        logger.error(f"Ошибка форматирования шаблона AutoSMM: {ex}")
        return str(template_text or "")


def _upsert_buyer_flow_order_record(chat_id: int, buyer_id: Any, buyer_username: Any, order_id_funpay: str, lot_title: str, order_price: Any, order_amount: Any, service_id: int, real_amount: int, service_number: int, funpay_status: str = "open", state: str = BUYER_STATE_WAITING_LINK, saved_link: Optional[str] = None):
    with STORAGE_LOCK:
        orders_list = _load_orders_data_raw()
        order_id_str = str(order_id_funpay)
        existing = next((order for order in orders_list if str(order.get("order_id")) == order_id_str), None)
        base = existing if isinstance(existing, dict) else {}
        created_at = int(base.get("created_at") or time.time())
        record_update = {
            "chat_id": chat_id,
            "buyer_id": buyer_id,
            "buyer_username": buyer_username or "",
            "order_id": order_id_str,
            "lot_title": lot_title or base.get("lot_title") or base.get("service_name") or "",
            "service_name": lot_title or base.get("service_name") or "—",
            "service_id": service_id,
            "quantity": int(real_amount or 0),
            "total_quantity": int(real_amount or 0),
            "order_amount": order_amount,
            "order_price": order_price,
            "service_number": service_number,
            "funpay_status": _normalize_funpay_status(funpay_status) or "open",
            "spent": float(base.get("spent", 0.0) or 0.0),
            "summa": float(order_price or base.get("summa", 0) or 0),
            "currency": str(base.get("currency", "RUB") or "RUB"),
            "created_at": created_at,
            "completed_notification_sent": bool(base.get("completed_notification_sent", False)),
        }
        if not _has_panel_order(base):
            record_update["id_zakaz"] = base.get("id_zakaz")
            record_update["status"] = base.get("status") or "pending"
            record_update["customer_url"] = saved_link or base.get("customer_url") or ""
        else:
            record_update["id_zakaz"] = base.get("id_zakaz")
            record_update["status"] = base.get("status", "pending")
            record_update["customer_url"] = base.get("customer_url", saved_link or "")
        if existing is None:
            orders_list.append(record_update)
        else:
            existing.update(record_update)
        save_orders_data(orders_list)
        orders.update_order_fields(order_id_str, buyer_flow_state=state, saved_link=saved_link, total_quantity=int(real_amount or 0), done_quantity=0, left_quantity=int(real_amount or 0), progress_percent=0, last_prompt_ts=_now_str(), updated_at=_now_str())


def _save_waiting_context(data: Dict, state: Optional[str] = None, saved_link_marker: Any = "__keep__"):
    if not isinstance(data, dict):
        return
    order_id = str(data.get("order_id_funpay") or data.get("order_id") or "")
    if not order_id:
        return
    if state:
        data["state"] = state
        data["step"] = _step_from_state(state)
    else:
        state = data.get("state") or _state_from_step(data.get("step"))
    fields: Dict[str, Any] = {"buyer_flow_state": state, "updated_at": _now_str()}
    if saved_link_marker != "__keep__":
        fields["saved_link"] = saved_link_marker
        if saved_link_marker in (None, ""):
            data.pop("link", None)
        else:
            data["link"] = saved_link_marker
    elif data.get("link"):
        fields["saved_link"] = data.get("link")
    orders.update_order_fields(order_id, **fields)


def _build_waiting_context_from_order(order_record: Dict) -> Optional[Dict[str, Any]]:
    if not isinstance(order_record, dict):
        return None
    order_id = str(order_record.get("order_id") or "")
    if not order_id:
        return None
    state = _get_buyer_flow_state(order_record)
    is_partial = bool(order_record.get("is_partial_topup", False))
    partial_qty = _safe_int(order_record.get("partial_topup_quantity"))
    effective_real_amount = (
        partial_qty
        if is_partial and partial_qty is not None and partial_qty > 0
        else int(order_record.get("quantity") or order_record.get("total_quantity") or 0)
    )
    return {
        "buyer_id": order_record.get("buyer_id"),
        "chat_id": order_record.get("chat_id"),
        "buyer_username": order_record.get("buyer_username") or "",
        "service_id": order_record.get("service_id"),
        "real_amount": effective_real_amount,
        "order_id_funpay": order_id,
        "price": order_record.get("summa") or order_record.get("order_price") or 0,
        "service_number": order_record.get("service_number", 1),
        "lot_title": order_record.get("lot_title") or order_record.get("service_name") or "",
        "state": state,
        "step": _step_from_state(state),
        "link": order_record.get("saved_link") or order_record.get("customer_url") or "",
    }


def _set_selected_order_for_buyer(buyer_id: Any, chat_id: Any, order_id: Any):
    if order_id not in (None, ""):
        BUYER_ORDER_SELECTION[_buyer_selection_key(buyer_id, chat_id)] = str(order_id)


def _clear_selected_order_for_buyer(buyer_id: Any, chat_id: Any):
    BUYER_ORDER_SELECTION.pop(_buyer_selection_key(buyer_id, chat_id), None)


def _get_buyer_orders(buyer_id: Any, chat_id: Any) -> List[Dict]:
    result: List[Dict] = []
    for order_record in orders.load_orders_data():
        if not isinstance(order_record, dict):
            continue
        buyer_match = buyer_id not in (None, "") and str(order_record.get("buyer_id")) == str(buyer_id)
        chat_match = chat_id not in (None, "") and str(order_record.get("chat_id")) == str(chat_id)
        if buyer_match or chat_match:
            result.append(order_record)
    result.sort(key=lambda item: int(item.get("created_at") or 0), reverse=True)
    return result


def _format_buyer_lot_title(order_record: Dict, max_len: int = 70) -> str:
    """Return a short, buyer-facing lot title without long FunPay sales noise."""
    if not isinstance(order_record, dict):
        return "SMM-заказ"
    raw_title = (
        order_record.get("lot_title")
        or order_record.get("service_name")
        or order_record.get("orderDesc")
        or "SMM-заказ"
    )
    raw_title = str(raw_title or "SMM-заказ").strip()
    normalized = unicodedata.normalize("NFKC", raw_title)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    low = normalized.lower()

    platform_patterns = [
        ("TikTok", ("tiktok", "tik tok", "t i k t o k", "тик ток")),
        ("Instagram", ("instagram", "инст")),
        ("Telegram", ("telegram", "телеграм", "тг")),
        ("YouTube", ("youtube", "ютуб")),
        ("VK", ("vk", "вк")),
        ("X", ("twitter", "x.com")),
        ("Facebook", ("facebook", "fb")),
        ("Twitch", ("twitch",)),
    ]
    platform = None
    for name, needles in platform_patterns:
        if any(needle in low for needle in needles):
            platform = name
            break

    tail = ""
    if "," in normalized:
        parts = [part.strip(" ,;:-") for part in normalized.split(",") if part.strip(" ,;:-")]
        if len(parts) >= 2:
            tail = ", ".join(parts[1:]).strip()

    def _clean(value: str) -> str:
        value = unicodedata.normalize("NFKC", str(value or ""))
        value = re.sub(r"[♻✅🤖💙❤️🔥⭐✨]+", " ", value)
        value = re.sub(r"\s+", " ", value).strip(" -—,;:")
        return value

    tail = _clean(tail)
    if platform and tail:
        result = f"{platform} — {tail}"
    elif platform:
        cleaned = _clean(normalized)
        # Remove a noisy platform token from the beginning when possible.
        cleaned = re.sub(r"(?i)^(t\s*i\s*k\s*t\s*o\s*k|tiktok|tik tok|instagram|telegram|youtube|twitter|facebook|twitch|vk|вк|ютуб|телеграм|тик ток)\s*[-—:,]*\s*", "", cleaned).strip()
        result = f"{platform} — {cleaned}" if cleaned else f"{platform} SMM-заказ"
    else:
        result = _clean(normalized) or "SMM-заказ"

    if len(result) > max_len:
        result = result[: max(1, max_len - 1)].rstrip() + "…"
    return result


def _buyer_status_label(order_record: Dict) -> str:
    state = _get_buyer_flow_state(order_record)
    if state == BUYER_STATE_WAITING_LINK:
        return "ожидает ссылку"
    if state == BUYER_STATE_LINK_PAUSED:
        return "ожидание ссылки приостановлено"
    if state == BUYER_STATE_WAITING_CONFIRM:
        return "ожидает подтверждение ссылки"
    if state == BUYER_STATE_COMPLETED:
        return "выполнен"
    if state == BUYER_STATE_FAILED:
        return "требует проверки"
    if state == BUYER_STATE_REFUNDED:
        return "недоступен после возврата"
    if _has_panel_order(order_record):
        return "в работе"
    return "ожидает ссылку"


def _buyer_action_label(order_record: Dict) -> str:
    state = _get_buyer_flow_state(order_record)
    order_id = str(order_record.get("order_id") or "").lstrip("#")
    panel_order_id = _get_panel_order_id(order_record)
    if state == BUYER_STATE_WAITING_LINK:
        return "отправьте ссылку"
    if state == BUYER_STATE_LINK_PAUSED:
        return f"напишите !ссылка {order_id}, когда будете готовы" if order_id else "напишите !ссылка, когда будете готовы"
    if state == BUYER_STATE_WAITING_CONFIRM:
        return "подтвердите ссылку: + или -"
    if state == BUYER_STATE_REFUNDED:
        return "недоступны после возврата"
    if state in (BUYER_STATE_PANEL_CREATED, BUYER_STATE_COMPLETED) or _has_panel_order(order_record):
        return f"чек {panel_order_id}" if panel_order_id else "ожидайте выполнение"
    if state == BUYER_STATE_FAILED:
        return "продавец проверит заказ вручную"
    return "отправьте ссылку"


def _format_short_order_list(records: List[Dict], command_name: str = "!ссылка") -> str:
    command_name = str(command_name or "!ссылка").strip() or "!ссылка"
    lines = ["📦 У вас несколько SMM-заказов", "", "Выберите нужный заказ командой:", ""]
    shown = 0
    for order_record in records[:5]:
        order_id = str(order_record.get("order_id") or "").strip().lstrip("#")
        if not order_id:
            continue
        shown += 1
        lines.append(f"• #{order_id} — {_format_buyer_lot_title(order_record)}")
        lines.append(f"  Команда: {command_name} {order_id}")
        lines.append(f"  Статус: {_buyer_status_label(order_record)}")
        lines.append("")
    if not shown:
        return "Заказ не найден."
    lines.extend(["Чтобы посмотреть все заказы:", "!смм"])
    return "\n".join(lines).strip()


def _format_order_not_found_for_buyer(raw_ref: Any = None, records: Optional[List[Dict]] = None, command_name: str = "!ссылка") -> str:
    ref = str(raw_ref or "").strip().lstrip("#")
    active = [
        r for r in (records or [])
        if _get_buyer_flow_state(r) in BUYER_ACTIVE_PRE_PANEL_STATES
        and not _has_panel_order(r)
        and not _is_order_refundedish(r)
    ]
    if ref and len(active) == 1 and command_name in ("!ссылка", "!отмена"):
        real_order_id = str(active[0].get("order_id") or "").strip().lstrip("#")
        if real_order_id:
            return (
                f"Заказ #{ref} не найден.\n\n"
                f"У вас есть активный заказ:\n"
                f"#{real_order_id} — {_format_buyer_lot_title(active[0])}\n\n"
                f"Чтобы продолжить:\n{command_name} {real_order_id}"
            )
    return ORDER_NOT_FOUND_TEXT

def _resolve_buyer_order_for_action(c: Cardinal, buyer_id: Any, chat_id: Any, raw_ref: Optional[str], command_name: str) -> Optional[Dict]:
    records = _get_buyer_orders(buyer_id, chat_id)
    if raw_ref:
        for order_record in records:
            if _matches_order_ref(order_record.get("order_id"), raw_ref):
                return order_record
        _send_buyer_message(c, chat_id, _format_order_not_found_for_buyer(raw_ref, records, command_name=command_name))
        return None

    active = [
        r for r in records
        if _get_buyer_flow_state(r) in BUYER_ACTIVE_PRE_PANEL_STATES
        and not _has_panel_order(r)
        and not _is_order_refundedish(r)
    ]
    if command_name in ("!ссылка", "!отмена"):
        if len(active) == 1:
            return active[0]
        if len(active) > 1:
            _send_buyer_message(c, chat_id, _format_short_order_list(active, command_name=command_name))
            return None
        _send_buyer_message(c, chat_id, ORDER_NOT_FOUND_TEXT)
        return None

    if len(records) == 1:
        return records[0]
    if records:
        _send_buyer_message(c, chat_id, _format_short_order_list(records, command_name=command_name))
        return None
    _send_buyer_message(c, chat_id, "У вас пока нет SMM-заказов.")
    return None



def _human_funpay_status(status_value: Any) -> str:
    return {"open": "оплачен", "closed": "закрыт", "refunded": "возврат", "partially_refunded": "частичный возврат"}.get(_normalize_funpay_status(status_value), "неизвестно")


def _human_panel_status(order_record: Dict) -> str:
    state = _get_buyer_flow_state(order_record)
    if state in (BUYER_STATE_WAITING_LINK, BUYER_STATE_LINK_PAUSED, BUYER_STATE_WAITING_CONFIRM, BUYER_STATE_FAILED, BUYER_STATE_REFUNDED, BUYER_STATE_COMPLETED):
        return _buyer_status_label(order_record)
    status = str(order_record.get("panel_status") or order_record.get("status") or "").strip().lower()
    return {"pending": "в работе", "completed": "выполнен", "partial": "частично", "canceled": "отменён", "cancelled": "отменён", "fail": "требует проверки", "failed": "требует проверки", "unknown": "требует проверки"}.get(status, "в работе" if _has_panel_order(order_record) else "ожидает ссылку")


def _format_created_at(order_record: Dict) -> str:
    created_at = _safe_int(order_record.get("created_at"))
    if created_at is not None:
        try:
            return datetime.fromtimestamp(created_at).strftime("%d.%m.%Y %H:%M")
        except Exception:
            pass
    return str(order_record.get("date") or order_record.get("date_str") or "—")


def _format_buyer_progress(order_record: Dict) -> str:
    progress = _extract_progress_values(order_record)
    total = _safe_int(progress.get("total_quantity")) or 0
    done = _safe_int(progress.get("done_quantity")) or 0
    if total > 0:
        return f"{done}/{total}"
    return "ожидается"


def _format_buyer_smm_orders(records: List[Dict]) -> str:
    if not records:
        return "У вас пока нет SMM-заказов."
    lines = ["📂 Ваши последние SMM-заказы", "━━━━━━━━━━━━━━━━━━━━━"]
    for idx, order_record in enumerate(records[:5]):
        if idx > 0:
            lines.extend(["", "────────────────────", ""])
        order_id = str(order_record.get("order_id") or "—").lstrip("#")
        panel_order_id = _get_panel_order_id(order_record)
        state = _get_buyer_flow_state(order_record)
        lines.append(f"🧾 Заказ: #{order_id}")
        lines.append(f"├ 📦 Лот: {_format_buyer_lot_title(order_record)}")
        lines.append(f"├ 📅 Дата: {_format_created_at(order_record)}")
        lines.append(f"├ ✅ FunPay: {_human_funpay_status(_get_effective_funpay_status(order_record))}")
        lines.append(f"├ 🏁 Статус: {_buyer_status_label(order_record)}")
        lines.append(f"├ 📊 Прогресс: {_format_buyer_progress(order_record)}")
        if state == BUYER_STATE_WAITING_LINK:
            lines.append("└ ✏️ Действие: отправьте ссылку")
        elif state == BUYER_STATE_LINK_PAUSED:
            lines.append(f"└ ✏️ Действие: напишите !ссылка {order_id}, когда будете готовы")
        elif state == BUYER_STATE_WAITING_CONFIRM:
            lines.append("└ ✏️ Действие: подтвердите ссылку: + или -")
        elif state == BUYER_STATE_REFUNDED:
            lines.append("└ 🔒 Действия: недоступны после возврата")
        elif state in (BUYER_STATE_PANEL_CREATED, BUYER_STATE_COMPLETED) or _has_panel_order(order_record):
            if panel_order_id:
                lines.append(f"├ 🔍 Проверить: чек {panel_order_id}")
                lines.append(f"└ 🔄 Рефилл: рефилл {panel_order_id}")
            else:
                lines.append("└ ✏️ Действие: ожидайте выполнение")
        else:
            lines.append("└ ⚠️ Действие: продавец проверит заказ вручную")
    return "\n".join(lines).strip()


def _handle_buyer_smm_command(c: Cardinal, msg_text: str, buyer_id: Any, chat_id: int) -> bool:
    if not re.match(r"^!(?:смм|smm)\s*$", msg_text.strip(), re.IGNORECASE):
        return False
    _send_buyer_message(c, chat_id, _format_buyer_smm_orders(_get_buyer_orders(buyer_id, chat_id)[:5]))
    return True


def _handle_buyer_commands_command(c: Cardinal, msg_text: str, buyer_id: Any, chat_id: int) -> bool:
    if not re.match(r"^!(?:команды|help|помощь)\s*$", msg_text.strip(), re.IGNORECASE):
        return False
    cfg = load_config()
    template_text = (cfg.get("messages") or {}).get("buyer_commands") or DEFAULT_BUYER_COMMANDS_TEMPLATE
    _send_buyer_message(c, chat_id, _render_template(template_text, {}, {}))
    return True

def _handle_buyer_link_command(c: Cardinal, msg_text: str, buyer_id: Any, chat_id: int) -> bool:
    match = re.match(r"^!ссылка(?:\s+(.+))?$", msg_text.strip(), re.IGNORECASE)
    if not match:
        return False
    raw_ref = (match.group(1) or "").strip() or None
    order_record = _resolve_buyer_order_for_action(c, buyer_id, chat_id, raw_ref, command_name="!ссылка")
    if not order_record:
        return True
    order_id = str(order_record.get("order_id"))
    if _apply_refund_gate(c, order_record, notify_chat_id=chat_id, force_check=True):
        return True
    state = _get_buyer_flow_state(order_record)
    if _has_panel_order(order_record) or state in (BUYER_STATE_PANEL_CREATED, BUYER_STATE_COMPLETED, BUYER_STATE_FAILED):
        _send_buyer_message(c, chat_id, BUYER_PANEL_CREATED_BLOCK_TEXT)
        return True
    ctx = waiting_for_link.get(order_id) or _build_waiting_context_from_order(order_record) or {}
    ctx.update({"order_id_funpay": order_id, "buyer_id": buyer_id, "chat_id": chat_id})
    if state == BUYER_STATE_WAITING_LINK:
        waiting_for_link[order_id] = ctx
        _save_waiting_context(ctx, state=BUYER_STATE_LINK_PAUSED, saved_link_marker=None)
        _clear_selected_order_for_buyer(buyer_id, chat_id)
        _send_buyer_message(c, chat_id, f"⏸ Ожидание ссылки приостановлено.\n\n🧾 Заказ: #{order_id}\n\nКогда будете готовы отправить ссылку:\n!ссылка {order_id}")
        return True
    if state == BUYER_STATE_LINK_PAUSED:
        waiting_for_link[order_id] = ctx
        _save_waiting_context(ctx, state=BUYER_STATE_WAITING_LINK, saved_link_marker=None)
        _set_selected_order_for_buyer(buyer_id, chat_id, order_id)
        _send_buyer_message(c, chat_id, f"▶️ Ожидание ссылки возобновлено.\n\n🧾 Заказ: #{order_id}\n\nОтправьте ссылку для запуска заказа.\nСсылка должна начинаться с:\nhttps://")
        return True
    if state == BUYER_STATE_WAITING_CONFIRM:
        waiting_for_link[order_id] = ctx
        _save_waiting_context(ctx, state=BUYER_STATE_WAITING_LINK, saved_link_marker=None)
        _set_selected_order_for_buyer(buyer_id, chat_id, order_id)
        _send_buyer_message(c, chat_id, f"Текущая ссылка сброшена.\n\n🧾 Заказ: #{order_id}\n\nОтправьте новую ссылку.\nСсылка должна начинаться с:\nhttps://")
        return True
    _send_buyer_message(c, chat_id, "Отправьте ссылку для запуска заказа.")
    return True

def _buyer_owns_order(order_record: Dict, buyer_id: Any, chat_id: Any) -> bool:
    if not isinstance(order_record, dict):
        return False
    buyer_match = buyer_id not in (None, "") and str(order_record.get("buyer_id")) == str(buyer_id)
    chat_match = chat_id not in (None, "") and str(order_record.get("chat_id")) == str(chat_id)
    return bool(buyer_match or chat_match)


def _can_buyer_refund_pre_panel(c: Cardinal, order_record: Dict, buyer_id: Any, chat_id: Any) -> Tuple[bool, Dict]:
    if not isinstance(order_record, dict):
        return False, {}

    order_id = str(order_record.get("order_id") or order_record.get("order_id_funpay") or "")
    if not order_id:
        return False, order_record

    latest = orders.get_order_data(order_id) or order_record
    if not _buyer_owns_order(latest, buyer_id, chat_id):
        return False, latest

    state = _get_buyer_flow_state(latest)
    if state in (BUYER_STATE_PANEL_CREATED, BUYER_STATE_COMPLETED, BUYER_STATE_FAILED, BUYER_STATE_REFUNDED):
        return False, latest
    if _has_panel_order(latest) or any((latest.get(field) or {}).get("state") in ("sending", "unknown", "created")
                                       for field in ("panel_add_claim", "partial_add_claim", "bonus_add_claim")):
        return False, latest

    # Force-check FunPay before any refund attempt. If the check is unavailable, do not refund.
    result = _fetch_funpay_status_via_cardinal(c, order_id) if c else {"ok": False, "error": "no_cardinal"}
    if not result.get("ok"):
        logger.warning(f"BUYER CANCEL SAFETY BLOCKED: order=#{order_id}, reason=funpay_force_check_failed, detail={result.get('detail') or result.get('error')}")
        return False, latest

    funpay_status = _normalize_funpay_status(result.get("funpay_status"))
    if funpay_status:
        update_fields: Dict[str, Any] = {"funpay_status": funpay_status, "funpay_status_checked_at": _now_str()}
        if funpay_status in ("refunded", "partially_refunded"):
            update_fields.update({"buyer_flow_state": BUYER_STATE_REFUNDED, "saved_link": None, "updated_at": _now_str()})
            waiting_for_link.pop(order_id, None)
        orders.update_order_fields(order_id, **update_fields)
        latest = orders.get_order_data(order_id) or latest

    if funpay_status != "open":
        logger.warning(f"BUYER CANCEL SAFETY BLOCKED: order=#{order_id}, reason=funpay_status_{funpay_status}")
        return False, latest

    state = _get_buyer_flow_state(latest)
    if state in (BUYER_STATE_PANEL_CREATED, BUYER_STATE_COMPLETED, BUYER_STATE_FAILED, BUYER_STATE_REFUNDED):
        return False, latest
    if _has_panel_order(latest) or any((latest.get(field) or {}).get("state") in ("sending", "unknown", "created")
                                       for field in ("panel_add_claim", "partial_add_claim", "bonus_add_claim")):
        return False, latest

    return True, latest


def _handle_buyer_cancel_command(c: Cardinal, msg_text: str, buyer_id: Any, chat_id: int) -> bool:
    match = re.match(r"^!отмена(?:\s+(.+))?$", msg_text.strip(), re.IGNORECASE)
    if not match:
        return False
    raw_ref = (match.group(1) or "").strip() or None
    order_record = _resolve_buyer_order_for_action(c, buyer_id, chat_id, raw_ref, command_name="!отмена")
    if not order_record:
        return True
    order_id = str(order_record.get("order_id"))
    with _get_order_lock(order_id):
        if _apply_refund_gate(c, order_record, notify_chat_id=chat_id, force_check=True):
            return True
        state = _get_buyer_flow_state(order_record)
        if _has_panel_order(order_record) or state in (BUYER_STATE_PANEL_CREATED, BUYER_STATE_COMPLETED, BUYER_STATE_FAILED):
            _send_buyer_message(c, chat_id, "Заказ уже передан в работу.\nАвтоматическая отмена недоступна.")
            return True
        ctx = waiting_for_link.get(order_id) or _build_waiting_context_from_order(order_record) or {}
        ctx.update({"order_id_funpay": order_id, "buyer_id": buyer_id, "chat_id": chat_id})

        if bool(load_config().get("allow_buyer_cancel_before_panel_order", False)):
            can_refund, fresh_order = _can_buyer_refund_pre_panel(c, order_record, buyer_id, chat_id)
            if not can_refund:
                _send_buyer_message(c, chat_id, BUYER_AUTO_CANCEL_UNAVAILABLE_TEXT)
                return True
            try:
                c.account.refund(order_id)
                orders.update_order_fields(order_id, funpay_status="refunded", buyer_flow_state=BUYER_STATE_REFUNDED, saved_link=None, refund_detected_at=_now_str(), refund_source="buyer_cancel_command", updated_at=_now_str())
                waiting_for_link.pop(order_id, None)
                _clear_selected_order_for_buyer(buyer_id, chat_id)
                _send_buyer_message(c, chat_id, "Ввод ссылки отменён.\n\nЗаказ FunPay отменён.")
                return True
            except Exception as ex:
                logger.error(f"BUYER CANCEL REFUND FAILED: order=#{order_id}, error={ex}")
                waiting_for_link[order_id] = ctx
                _save_waiting_context(ctx, state=BUYER_STATE_LINK_PAUSED, saved_link_marker=None)
                _clear_selected_order_for_buyer(buyer_id, chat_id)
                _send_admin_order_alert(
                    order_id_funpay=order_id,
                    reason=f"покупатель запросил !отмена, но автоматический refund не сработал: {ex}",
                    bot_action="refund не выполнен, ожидание ссылки приостановлено",
                    action="проверьте заказ и при необходимости отмените вручную",
                    title="⚠️ AutoSMM: не удалось выполнить buyer cancel",
                )
                _send_buyer_message(c, chat_id, BUYER_AUTO_CANCEL_FAILED_TEXT)
                return True

        waiting_for_link[order_id] = ctx
        _save_waiting_context(ctx, state=BUYER_STATE_LINK_PAUSED, saved_link_marker=None)
        _clear_selected_order_for_buyer(buyer_id, chat_id)
        _send_buyer_message(c, chat_id, "Ввод ссылки отменён.\n\nЗаказ FunPay не отменён.\nЕсли хотите отменить заказ, напишите продавцу.\nЧтобы снова отправить ссылку, напишите: !ссылка")
        return True


def _get_waiting_candidates_for_message(buyer_id: Any, chat_id: int) -> List[Dict]:
    return [r for r in _get_buyer_orders(buyer_id, chat_id) if _get_buyer_flow_state(r) in (BUYER_STATE_WAITING_LINK, BUYER_STATE_WAITING_CONFIRM) and not _has_panel_order(r)]


def _choose_waiting_candidate(buyer_id: Any, chat_id: int, candidates: List[Dict]) -> Optional[Dict]:
    selected = BUYER_ORDER_SELECTION.get(_buyer_selection_key(buyer_id, chat_id))
    if selected:
        for order_record in candidates:
            if str(order_record.get("order_id")) == str(selected):
                return order_record
    return candidates[0] if len(candidates) == 1 else None


def _send_link_confirmation_prompt(c: Cardinal, chat_id: int, order_id: str, link_value: str):
    orders.update_order_fields(order_id, last_prompt_ts=_now_str(), updated_at=_now_str())
    order_record = orders.get_order_data(order_id) or {}
    cfg = load_config()
    template_text = (cfg.get("messages") or {}).get("buyer_link_received_confirm") or DEFAULT_LINK_CONFIRM_TEMPLATE
    message_text = _render_template(
        template_text,
        order_record,
        {
            "order_id_funpay": order_id,
            "link": link_value,
            "lot_title": order_record.get("lot_title") or order_record.get("service_name") or "—",
        },
    )
    _send_buyer_message(c, chat_id, message_text, preserve_urls=[link_value])


def _maybe_send_confirm_reminder(c: Cardinal, chat_id: int, order_record: Dict) -> bool:
    order_id = str(order_record.get("order_id") or "")
    age = _seconds_since_checked_at(order_record.get("last_prompt_ts"))
    if age is not None and age < BUYER_CONFIRM_REMINDER_SECONDS:
        return False
    if order_id:
        orders.update_order_fields(order_id, last_prompt_ts=_now_str(), updated_at=_now_str())
    _send_buyer_message(c, chat_id, CONFIRM_REMINDER_TEXT)
    return True

def _normalize_buyer_confirm_action(text_value: Any) -> str:
    return re.sub(r"\s+", " ", str(text_value or "").strip().lower()).strip(".!?,;: ")


def _get_order_lock(order_id: Any) -> threading.RLock:
    # Fixed stripes preserve re-entrancy and bound retained locks in a busy process.
    key = str(hash(str(order_id or "default")) % 256)
    with ORDER_LOCKS_GUARD:
        lock = ORDER_EXECUTION_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            ORDER_EXECUTION_LOCKS[key] = lock
        return lock


def _resolve_lot_data_for_order(order_record: Optional[Dict]) -> Optional[Dict]:
    if not isinstance(order_record, dict):
        return None
    live_lots = _get_live_lot_mapping()
    lot_key = str(order_record.get("lot_key") or "").strip()
    if lot_key and isinstance(live_lots.get(lot_key), dict):
        return live_lots[lot_key]
    title = str(order_record.get("lot_title") or order_record.get("service_name") or "").strip()
    if title:
        res = resolve_lot_by_description(title, 1)
        if res.get("ok") and isinstance(res.get("lot_data"), dict):
            return res["lot_data"]
    sid = _safe_int(order_record.get("service_id"))
    snum = _safe_int(order_record.get("service_number"))
    for _, ldata in live_lots.items():
        if isinstance(ldata, dict) and _safe_int(ldata.get("service_id")) == sid and _safe_int(ldata.get("service_number", 1)) == snum:
            return ldata
    return None


def _launch_order_processing_async(c: Cardinal, data: Dict) -> None:
    payload_copy = copy.deepcopy(dict(data or {}))
    order_id = str(payload_copy.get("order_id_funpay") or "")

    def _worker():
        lock = _get_order_lock(order_id)
        with lock:
            try:
                process_link_without_confirmation(c, payload_copy)
            except Exception as ex:
                logger.exception(f"{LOGGER_PREFIX} Ошибка в фоновом потоке обработки заказа #{order_id}: {ex}")

    t = threading.Thread(target=_worker, name=f"AutoSMM-Order-{order_id}", daemon=True)
    t.start()


def _handle_waiting_link_message(c: Cardinal, order_record: Dict, msg_text: str, buyer_id: Any, chat_id: int) -> bool:
    order_id = str(order_record.get("order_id"))
    link_ = _extract_http_link(msg_text)
    if not link_:
        if _looks_like_link_without_https(msg_text):
            _send_buyer_message(c, chat_id, INVALID_LINK_SCHEME_TEXT)
            return True
        return False
    if _apply_refund_gate(c, order_record, notify_chat_id=chat_id, force_check=True):
        return True
    if _has_panel_order(order_record):
        _send_buyer_message(c, chat_id, BUYER_PANEL_CREATED_BLOCK_TEXT)
        return True
    lot_data = _resolve_lot_data_for_order(order_record)
    ok, reason = validate_link_for_lot(link_, lot_data)
    if not ok:
        _send_buyer_message(c, chat_id, reason, preserve_urls=[link_])
        return True
    ctx = waiting_for_link.get(order_id) or _build_waiting_context_from_order(order_record) or {}
    ctx.update({"buyer_id": buyer_id, "chat_id": chat_id, "order_id_funpay": order_id, "link": link_})
    if load_config().get("confirm_link", True):
        waiting_for_link[order_id] = ctx
        _save_waiting_context(ctx, state=BUYER_STATE_WAITING_CONFIRM, saved_link_marker=link_)
        _set_selected_order_for_buyer(buyer_id, chat_id, order_id)
        _send_link_confirmation_prompt(c, chat_id, order_id, link_)
        return True
    waiting_for_link[order_id] = ctx
    _save_waiting_context(ctx, state=BUYER_STATE_WAITING_LINK, saved_link_marker=link_)
    _launch_order_processing_async(c, ctx)
    _clear_selected_order_for_buyer(buyer_id, chat_id)
    return True


def _handle_waiting_confirm_message(c: Cardinal, order_record: Dict, msg_text: str, buyer_id: Any, chat_id: int) -> bool:
    order_id = str(order_record.get("order_id"))
    lowered = _normalize_buyer_confirm_action(msg_text)
    link_ = _extract_http_link(msg_text)

    if not link_ and lowered not in BUYER_CONFIRM_YES_WORDS and lowered not in BUYER_CONFIRM_NO_WORDS:
        if _looks_like_link_without_https(msg_text):
            _send_buyer_message(c, chat_id, INVALID_LINK_SCHEME_TEXT)
            return True
        return _maybe_send_confirm_reminder(c, chat_id, order_record)

    if _apply_refund_gate(c, order_record, notify_chat_id=chat_id, force_check=True):
        return True
    if _has_panel_order(order_record):
        _send_buyer_message(c, chat_id, BUYER_PANEL_CREATED_BLOCK_TEXT)
        return True
    ctx = waiting_for_link.get(order_id) or _build_waiting_context_from_order(order_record) or {}
    ctx.update({"buyer_id": buyer_id, "chat_id": chat_id, "order_id_funpay": order_id, "link": order_record.get("saved_link") or ctx.get("link") or order_record.get("customer_url") or ""})

    if lowered in BUYER_CONFIRM_YES_WORDS:
        if not ctx.get("link"):
            waiting_for_link[order_id] = ctx
            _save_waiting_context(ctx, state=BUYER_STATE_WAITING_LINK, saved_link_marker=None)
            _set_selected_order_for_buyer(buyer_id, chat_id, order_id)
            _send_buyer_message(c, chat_id, f"Ссылка не найдена.\n\n🧾 Заказ: #{order_id}\n\nОтправьте ссылку для запуска заказа.\nСсылка должна начинаться с:\nhttps://")
            return True
        lot_data = _resolve_lot_data_for_order(order_record)
        ok_v, reason_v = validate_link_for_lot(ctx["link"], lot_data)
        if not ok_v:
            waiting_for_link[order_id] = ctx
            _save_waiting_context(ctx, state=BUYER_STATE_WAITING_LINK, saved_link_marker=None)
            _set_selected_order_for_buyer(buyer_id, chat_id, order_id)
            _send_buyer_message(c, chat_id, reason_v, preserve_urls=[ctx["link"]])
            return True
        _launch_order_processing_async(c, ctx)
        _clear_selected_order_for_buyer(buyer_id, chat_id)
        return True

    if lowered in BUYER_CONFIRM_NO_WORDS:
        waiting_for_link[order_id] = ctx
        _save_waiting_context(ctx, state=BUYER_STATE_WAITING_LINK, saved_link_marker=None)
        _set_selected_order_for_buyer(buyer_id, chat_id, order_id)
        _send_buyer_message(c, chat_id, f"Текущая ссылка сброшена.\n\n🧾 Заказ: #{order_id}\n\nОтправьте новую ссылку.\nСсылка должна начинаться с:\nhttps://")
        return True

    if link_:
        lot_data = _resolve_lot_data_for_order(order_record)
        ok, reason = validate_link_for_lot(link_, lot_data)
        if not ok:
            _send_buyer_message(c, chat_id, reason, preserve_urls=[link_])
            return True
        ctx["link"] = link_
        waiting_for_link[order_id] = ctx
        _save_waiting_context(ctx, state=BUYER_STATE_WAITING_CONFIRM, saved_link_marker=link_)
        _set_selected_order_for_buyer(buyer_id, chat_id, order_id)
        _send_link_confirmation_prompt(c, chat_id, order_id, link_)
        return True

    return _maybe_send_confirm_reminder(c, chat_id, order_record)

def _handle_buyer_flow_message(c: Cardinal, msg_text: str, buyer_id: Any, chat_id: int) -> bool:
    candidates = _get_waiting_candidates_for_message(buyer_id, chat_id)
    if not candidates:
        if _extract_http_link(msg_text):
            recent_orders = _get_buyer_orders(buyer_id, chat_id)
            if recent_orders:
                latest_order = recent_orders[0]
                if _apply_refund_gate(c, latest_order, notify_chat_id=chat_id, force_check=True):
                    return True
                if _has_panel_order(latest_order) or _get_buyer_flow_state(latest_order) in (BUYER_STATE_PANEL_CREATED, BUYER_STATE_COMPLETED, BUYER_STATE_FAILED):
                    _send_buyer_message(c, chat_id, BUYER_PANEL_CREATED_BLOCK_TEXT)
                    return True
        return False

    order_record = _choose_waiting_candidate(buyer_id, chat_id, candidates)
    if not order_record:
        lowered = _normalize_buyer_confirm_action(msg_text)
        if not _extract_http_link(msg_text) and lowered not in BUYER_CONFIRM_YES_WORDS and lowered not in BUYER_CONFIRM_NO_WORDS:
            return False
        _send_buyer_message(c, chat_id, _format_short_order_list(candidates, command_name="!ссылка"))
        return True

    state = _get_buyer_flow_state(order_record)
    if state == BUYER_STATE_WAITING_LINK:
        return _handle_waiting_link_message(c, order_record, msg_text, buyer_id, chat_id)
    if state == BUYER_STATE_WAITING_CONFIRM:
        return _handle_waiting_confirm_message(c, order_record, msg_text, buyer_id, chat_id)
    return False


def _recover_buyer_flow_runtime(c: Optional[Cardinal] = None):
    waiting_for_link.clear()
    recovered = 0
    try:
        all_orders = orders.load_orders_data()
    except Exception as ex:
        logger.error(f"BUYER FLOW RECOVERY FAILED: cannot load orders_data: {ex}")
        return
    for order_record in all_orders:
        if not isinstance(order_record, dict):
            continue
        order_id = str(order_record.get("order_id") or "")
        if not order_id:
            continue
        state = _get_buyer_flow_state(order_record)
        if state not in BUYER_ACTIVE_PRE_PANEL_STATES:
            continue
        if _apply_refund_gate(c, order_record, notify_chat_id=None, force_check=True):
            continue
        if _has_panel_order(order_record):
            orders.update_order_fields(order_id, buyer_flow_state=BUYER_STATE_PANEL_CREATED, panel_order_id=_get_panel_order_id(order_record), updated_at=_now_str())
            continue
        ctx = _build_waiting_context_from_order(order_record)
        if ctx:
            waiting_for_link[order_id] = ctx
            recovered += 1
    if recovered:
        logger.info(f"BUYER FLOW RECOVERY: restored {recovered} active waiting orders")

def _get_lot_fallback_targets(cfg: Dict, service_id: int, service_number: int) -> Tuple[Optional[int], Optional[int]]:
    lot_mapping_local = cfg.get("lot_mapping", {})
    for _, lot_data in lot_mapping_local.items():
        if lot_data.get("service_id") == service_id and lot_data.get("service_number") == service_number:
            return lot_data.get("fallback_service_id"), lot_data.get("fallback_service_number")
    return None, None


def _detect_fallback_reason(primary_error: str, probe_state: Optional[str] = None) -> Optional[str]:
    primary_error = str(primary_error or "unknown")
    if primary_error in ("service_inactive", "insufficient_funds", "user_inactive"):
        return primary_error
    if primary_error == "validation_error":
        return "validation_error"
    if primary_error == "unsupported_action":
        return "unsupported_action"
    return probe_state or primary_error


def _store_fallback_decision(order_id_funpay: str, fallback_used: Optional[bool] = None, fallback_reason: Optional[str] = None):
    order_record = orders.get_order_data(order_id_funpay)
    if not order_record:
        return

    if fallback_used is True:
        orders.update_order_fields(order_id_funpay, fallback_used=True, fallback_reason=fallback_reason)
        order_record["fallback_used"] = True
        order_record["fallback_reason"] = fallback_reason
        return

    if fallback_reason:
        orders.update_order_fields(order_id_funpay, fallback_used=False, fallback_reason=fallback_reason)
        order_record["fallback_used"] = False
        order_record["fallback_reason"] = fallback_reason


def _finalize_created_order(
    c: Cardinal,
    cfg: Dict,
    buyer_chat_id: int,
    order_id_funpay: str,
    twiboost_id: int,
    link_: str,
    real_amount: int,
    service_number: int,
    lot_price: float,
    fallback_used: bool = False,
    fallback_reason: Optional[str] = None,
    notification_info_title: Optional[str] = None,
    notification_reason: Optional[str] = None,
    notification_action: Optional[str] = None,
):
    chistota = float(lot_price)

    orders.upsert_order_data(
        buyer_chat_id,
        order_id_funpay,
        twiboost_id,
        "pending",
        chistota,
        link_,
        real_amount,
        service_number,
        fallback_used=fallback_used,
        fallback_reason=fallback_reason,
        funpay_status="open",
    )
    orders.update_order_fields(
        order_id_funpay,
        buyer_flow_state=BUYER_STATE_PANEL_CREATED,
        panel_order_id=twiboost_id,
        panel_status="pending",
        saved_link=None,
        total_quantity=int(real_amount or 0),
        done_quantity=0,
        left_quantity=int(real_amount or 0),
        progress_percent=0,
        updated_at=_now_str(),
    )

    service_cfg = cfg["services"].get(str(service_number))
    if not service_cfg:
        raise ValueError(f"Не найден config.services[{service_number}]")

    api_url = str(service_cfg.get("api_url") or "").strip()
    api_key = str(service_cfg.get("api_key") or "")

    send_order_started_notification(
        c,
        order_id_funpay,
        twiboost_id,
        link_,
        api_url,
        api_key,
        lot_price,
        real_amount,
        service_number=service_number,
        info_title=notification_info_title,
        reason=notification_reason,
        action_text=notification_action,
    )

    check_order_status(c, twiboost_id, buyer_chat_id, link_, order_id_funpay)

    order_record = orders.get_order_data(order_id_funpay) or {}
    msg_confirmation = _render_template(
        cfg.get("messages", {}).get("after_confirmation", "🎉 Заказ успешно оформлен!\n\n🔢 ID заказа в сервисе: {panel_order_id}\n🔗 {link}"),
        order_record,
        {
            "panel_order_id": twiboost_id,
            "twiboost_id": twiboost_id,
            "link": link_,
            "order_id_funpay": order_id_funpay,
            "total_quantity": real_amount,
            "done_quantity": 0,
            "left_quantity": real_amount,
            "progress_percent": 0,
            "panel_status": "pending",
            "funpay_status": "open",
        },
    )

    _send_buyer_message(c, buyer_chat_id, msg_confirmation, preserve_urls=[link_])
    waiting_for_link.pop(str(order_id_funpay), None)


def _get_panel_balance_for_risk_check(service_number: Any) -> Dict[str, Any]:
    cfg = load_config()
    service_cfg = (cfg.get("services") or {}).get(str(service_number))
    if not isinstance(service_cfg, dict):
        return {"ok": False, "error": "service_not_found", "text": "недоступно"}

    api_url = str(service_cfg.get("api_url") or "").strip()
    api_key = _normalize_api_key(service_cfg.get("api_key"))
    if not api_url or not api_key:
        return {"ok": False, "error": "credentials_missing", "text": "недоступно"}

    try:
        response = requests.get(
            api_url,
            params={"action": "balance", "key": api_key},
            timeout=6,
        )
        response.raise_for_status()
        payload = response.json()
        balance_value = float(str(payload.get("balance", 0) or 0).replace(",", "."))
        currency = str(payload.get("currency") or "RUB").upper().strip() or "RUB"
        return {
            "ok": True,
            "balance": balance_value,
            "currency": currency,
            "text": f"{balance_value:.2f} {currency}",
        }
    except Exception as ex:
        safe_ex = _sanitize_secret_text(ex)
        logger.warning(f"BALANCE RISK CHECK FAILED: service=#{service_number}, error={safe_ex}")
        return {"ok": False, "error": safe_ex[:120], "text": "недоступно"}


def _format_balance_risk_value(balance_payload: Optional[Dict[str, Any]]) -> str:
    if not isinstance(balance_payload, dict) or not balance_payload.get("ok"):
        return "недоступно"
    return str(balance_payload.get("text") or "недоступно")


def _build_transport_error_balance_note(balance_before: Optional[Dict[str, Any]], balance_after: Optional[Dict[str, Any]]) -> Tuple[str, str]:
    before_ok = isinstance(balance_before, dict) and balance_before.get("ok")
    after_ok = isinstance(balance_after, dict) and balance_after.get("ok")
    before_text = _format_balance_risk_value(balance_before)
    after_text = _format_balance_risk_value(balance_after)

    if before_ok and after_ok and str(balance_before.get("currency")) == str(balance_after.get("currency")):
        try:
            delta = float(balance_after.get("balance") or 0) - float(balance_before.get("balance") or 0)
        except Exception:
            delta = 0.0
        delta_text = f"{delta:.2f} {str(balance_after.get('currency') or '').upper()}".strip()
        if float(balance_after.get("balance") or 0) < float(balance_before.get("balance") or 0):
            note = (
                f"Баланс до запроса: {before_text}\n"
                f"Баланс после ошибки: {after_text}\n"
                f"Разница: {delta_text}\n\n"
                "Возможно, заказ был создан на панели, но AutoSMM не получил ответ.\n"
                "Баланс — не доказательство создания заказа, а только признак риска."
            )
            return note, "high_risk_balance_decreased"
        note = (
            f"Баланс до запроса: {before_text}\n"
            f"Баланс после ошибки: {after_text}\n"
            "Разница: 0\n\n"
            "Баланс не изменился, но transport-error не позволяет безопасно продолжить автоматически.\n"
            "Баланс — не доказательство отсутствия заказа, а только признак риска."
        )
        return note, "manual_check_balance_unchanged"

    note = (
        "Баланс до/после проверить не удалось.\n"
        "Transport-error после add-запроса требует ручной проверки.\n"
        "Баланс — не источник правды, а только возможный признак риска."
    )
    return note, "manual_check_balance_unavailable"


def _send_transport_error_after_add_alert(
    order_id_funpay: Any,
    service_number: Any,
    service_id: Any,
    real_amount: Any,
    link_: str,
    primary_error: Any,
    primary_detail: Any,
    balance_before: Optional[Dict[str, Any]] = None,
    balance_after: Optional[Dict[str, Any]] = None,
):
    cfg = load_config()
    notification_chat_id = cfg.get("notification_chat_id")
    if not notification_chat_id or bot is None:
        return

    balance_note, _risk_code = _build_transport_error_balance_note(balance_before, balance_after)
    text_ = (
        "⚠️ Заказ требует ручной проверки\n\n"
        f"Заказ FunPay: #{order_id_funpay}\n"
        f"Панель: #{service_number}\n"
        f"Услуга: {service_id}\n"
        f"Итоговое количество: {real_amount}\n"
        f"Ссылка: {link_}\n\n"
        "Причина:\n"
        "панель не вернула ID заказа после add-запроса.\n"
        f"Ошибка: {primary_error}\n"
        f"Детали: {_sanitize_secret_text(primary_detail)[:300]}\n\n"
        f"{balance_note}\n\n"
        "Refund и резервная панель заблокированы.\n"
        "Проверьте панель вручную."
    )
    try:
        bot.send_message(notification_chat_id, text_)
    except Exception as ex:
        logger.error(f"Не удалось отправить transport-error alert по заказу #{order_id_funpay}: {ex}")


def _handle_transport_error_after_add(
    c: Cardinal,
    order_id_funpay: Any,
    buyer_chat_id: Any,
    service_number: Any,
    service_id: Any,
    real_amount: Any,
    link_: str,
    primary_error: Any,
    primary_detail: Any,
    balance_before: Optional[Dict[str, Any]] = None,
    balance_after: Optional[Dict[str, Any]] = None,
    lot_price: Any = 0,
    lot_title: str = "",
):
    order_id_str = str(order_id_funpay)
    order_record = orders.get_order_data(order_id_str)
    if not order_record:
        try:
            _upsert_buyer_flow_order_record(
                chat_id=int(buyer_chat_id),
                buyer_id=None,
                buyer_username="",
                order_id_funpay=order_id_str,
                lot_title=lot_title or "—",
                order_price=lot_price or 0,
                order_amount=1,
                service_id=int(service_id or 0),
                real_amount=int(real_amount or 0),
                service_number=int(service_number or 1),
                funpay_status="open",
                state=BUYER_STATE_FAILED,
                saved_link=link_,
            )
        except Exception as ex:
            logger.warning(f"Не удалось создать минимальную запись manual-check для заказа #{order_id_str}: {ex}")

    orders.update_order_fields(
        order_id_str,
        status="unknown",
        buyer_flow_state=BUYER_STATE_FAILED,
        saved_link=link_,
        customer_url=link_,
        status_last_error=str(primary_error or "unknown"),
        status_stop_reason="transport_error_after_add",
        panel_status="manual_check",
        updated_at=_now_str(),
    )
    waiting_for_link.pop(order_id_str, None)

    try:
        _send_buyer_message(c, int(buyer_chat_id), BUYER_ADD_TRANSPORT_MANUAL_TEXT)
    except Exception as ex:
        logger.warning(f"Не удалось отправить buyer manual text по transport-error #{order_id_str}: {ex}")

    _send_transport_error_after_add_alert(
        order_id_funpay=order_id_str,
        service_number=service_number,
        service_id=service_id,
        real_amount=real_amount,
        link_=link_,
        primary_error=primary_error,
        primary_detail=primary_detail,
        balance_before=balance_before,
        balance_after=balance_after,
    )

def _persist_panel_claim(order_id: Any, claim: dict, expected: Optional[dict], field: str = "panel_add_claim") -> bool:
    """Compare-and-set on the business record; failure is a hard stop, not a retry."""
    with STORAGE_LOCK:
        records = _load_orders_data_raw()
        for row in records:
            if str(row.get("order_id")) != str(order_id):
                continue
            if row.get(field) != expected:
                return False
            if claim.get("state") == "sending":
                if _is_order_refundedish(row):
                    return False
                if any((row.get(other) or {}).get("state") in ("sending", "unknown")
                       for other in ("panel_add_claim", "partial_add_claim", "bonus_add_claim") if other != field):
                    return False
            row[field] = dict(claim)
            try:
                # Read + strict fsync/write under one lock. Do not silently drop errors.
                _atomic_write_json(ORDERS_DATA_PATH, [_strip_runtime_and_empty_fallback(order) for order in records])
            except Exception:
                logger.error(f"PANEL CLAIM SAVE FAILED: order=#{order_id}; no automatic retry")
                return False
            stored = orders.get_order_data(order_id)
            return bool(stored and stored.get(field) == claim)
    return False


def _panel_claim_result(order_id: Any, claim: dict, ok: bool, panel_id: Any, payload: dict,
                        field: str = "panel_add_claim") -> Optional[dict]:
    updated = dict(claim)
    if ok and panel_id is not None:
        updated.update(state="created", panel_id=panel_id)
    elif payload.get("error") in (
        "validation_error", "unsupported_action", "service_inactive", "insufficient_funds", "user_inactive"
    ):
        updated["state"] = "rejected"
    else:
        updated["state"] = "unknown"
    if _persist_panel_claim(order_id, updated, claim, field):
        return updated
    return None


def process_link_without_confirmation(c: Cardinal, data: Dict):
    """
    Обрабатывает ссылку без подтверждения или после получения подтверждения.
    Только primary add + консервативный fallback.
    """
    link_ = data["link"]
    service_id = data["service_id"]
    real_amount = data["real_amount"]
    order_id_funpay = data["order_id_funpay"]
    buyer_chat_id = data["chat_id"]
    service_number = data["service_number"]
    lot_price = data["price"]

    cfg = load_config()
    fallback_enabled = bool(cfg.get("fallback_enabled", False))
    fallback_service_id, fallback_service_number = _get_lot_fallback_targets(cfg, service_id, service_number)
    existing_order = orders.get_order_data(order_id_funpay)

    if not existing_order:
        logger.error(f"PANEL ADD BLOCKED: no durable order record for #{order_id_funpay}")
        return
    if _apply_refund_gate(c, existing_order, notify_chat_id=buyer_chat_id, force_check=True):
        return
    existing_order = orders.get_order_data(order_id_funpay)
    if not existing_order:
        return
    if _has_panel_order(existing_order):
        _send_buyer_message(c, buyer_chat_id, BUYER_PANEL_CREATED_BLOCK_TEXT)
        return
    if existing_order and _get_buyer_flow_state(existing_order) in (BUYER_STATE_FAILED, BUYER_STATE_COMPLETED):
        _send_buyer_message(c, buyer_chat_id, BUYER_ADD_TRANSPORT_MANUAL_TEXT)
        return

    balance_before = _get_panel_balance_for_risk_check(service_number)

    # Re-check paid status after any slow balance lookup, immediately before
    # a new paid request. CLOSED is not a request to create a fresh order.
    result = _fetch_funpay_status_via_cardinal(c, str(order_id_funpay))
    if not result.get("ok") or result.get("funpay_status") != "open":
        return
    prior_claim = existing_order.get("panel_add_claim")
    if prior_claim and not (
        prior_claim.get("state") == "canceled"
    ):
        logger.warning(f"PANEL ADD BLOCKED: unresolved/previous claim for #{order_id_funpay}; reconcile manually")
        _send_buyer_message(c, buyer_chat_id, BUYER_ADD_TRANSPORT_MANUAL_TEXT)
        return
    claim = {"state": "sending", "phase": "primary", "service_number": service_number, "ts": time.time()}
    if not _persist_panel_claim(order_id_funpay, claim, prior_claim):
        return

    ok, twiboost_id, payload = send_order_to_service(
        c=c,
        service_number=service_number,
        service_id=service_id,
        link=link_,
        quantity=real_amount,
    )

    claim_result = _panel_claim_result(order_id_funpay, claim, ok, twiboost_id, payload)
    if claim_result is None and not (ok and twiboost_id is not None):
        # The request may already have reached the panel; do not refund or fall back.
        logger.error(f"PANEL RESULT NOT SAVED: order=#{order_id_funpay}; reconcile manually")
        return
    if ok and twiboost_id is not None:
        logger.info("PRIMARY ADD: SUCCESS")
        _finalize_created_order(
            c=c,
            cfg=cfg,
            buyer_chat_id=buyer_chat_id,
            order_id_funpay=order_id_funpay,
            twiboost_id=twiboost_id,
            link_=link_,
            real_amount=real_amount,
            service_number=service_number,
            lot_price=lot_price,
        )
        return

    primary_error = payload.get("error", "unknown")
    primary_detail = payload.get("detail", str(payload))
    logger.warning(f"PRIMARY ERROR: {primary_error}")

    if primary_error in ("timeout", "network_error", "invalid_json", "http_error", "unknown"):
        logger.error("MANUAL CHECK REQUIRED")
        logger.error("REFUND BLOCKED")
        logger.error("FALLBACK BLOCKED")
        try:
            time.sleep(3)
        except Exception:
            pass
        balance_after = _get_panel_balance_for_risk_check(service_number)
        _handle_transport_error_after_add(
            c=c,
            order_id_funpay=order_id_funpay,
            buyer_chat_id=buyer_chat_id,
            service_number=service_number,
            service_id=service_id,
            real_amount=real_amount,
            link_=link_,
            primary_error=primary_error,
            primary_detail=primary_detail,
            balance_before=balance_before,
            balance_after=balance_after,
            lot_price=lot_price,
            lot_title=(data.get("lot_title") or ""),
        )
        return

    if primary_error in ("validation_error", "unsupported_action"):
        logger.error("FALLBACK BLOCKED")
        _store_fallback_decision(order_id_funpay, fallback_used=False, fallback_reason=primary_error)
        refund_order(
            c,
            order_id_funpay,
            buyer_chat_id,
            reason=f"{primary_error} на панели #{service_number}",
            detailed_reason=(
                f"Primary ошибка: {primary_error}. Резервная панель заблокирована. Детали: {primary_detail}"
            ),
            bot_action="резервная панель заблокирована, заказ не создан автоматически",
            admin_action="проверьте заказ и при необходимости выполните возврат вручную",
            failure_title="⚠️ Заказ требует ручной проверки",
        )
        return

    if primary_error not in ("service_inactive", "insufficient_funds", "user_inactive"):
        logger.error("MANUAL CHECK REQUIRED")
        logger.error("REFUND BLOCKED")
        logger.error("FALLBACK BLOCKED")
        logger.error(
            f"Primary ошибка: {primary_error} на панели #{service_number}. "
            f"Резервная панель и автовозврат заблокированы. Детали: {primary_detail}"
        )
        order_id_str = str(order_id_funpay)
        if not orders.get_order_data(order_id_str):
            try:
                _upsert_buyer_flow_order_record(
                    chat_id=int(buyer_chat_id),
                    buyer_id=data.get("buyer_id"),
                    buyer_username=data.get("buyer_username") or "",
                    order_id_funpay=order_id_str,
                    lot_title=(data.get("lot_title") or "—"),
                    order_price=lot_price or 0,
                    order_amount=1,
                    service_id=int(service_id or 0),
                    real_amount=int(real_amount or 0),
                    service_number=int(service_number or 1),
                    funpay_status="open",
                    state=BUYER_STATE_FAILED,
                    saved_link=link_,
                )
            except Exception as ex:
                logger.warning(f"Не удалось создать минимальную запись manual-check для заказа #{order_id_str}: {ex}")

        orders.update_order_fields(
            order_id_str,
            status="unknown",
            buyer_flow_state=BUYER_STATE_FAILED,
            saved_link=link_,
            customer_url=link_,
            status_last_error=str(primary_error or "unknown"),
            status_stop_reason="panel_unknown_error_after_add",
            panel_status="manual_check",
            updated_at=_now_str(),
        )
        waiting_for_link.pop(order_id_str, None)

        try:
            _send_buyer_message(c, int(buyer_chat_id), BUYER_ADD_TRANSPORT_MANUAL_TEXT)
        except Exception as ex:
            logger.warning(f"Не удалось отправить buyer manual text по неизвестной ошибке #{order_id_str}: {ex}")

        _send_admin_order_alert(
            order_id_funpay=order_id_str,
            reason=f"{primary_error} на панели #{service_number}",
            bot_action="автоматическая обработка остановлена, автовозврат и резервная панель заблокированы",
            action="проверьте панель и заказ вручную",
            title="⚠️ Заказ требует ручной проверки",
        )
        return

    if not fallback_enabled:
        logger.error("FALLBACK BLOCKED")
        _store_fallback_decision(order_id_funpay, fallback_used=False, fallback_reason="fallback_disabled")
        refund_order(
            c,
            order_id_funpay,
            buyer_chat_id,
            reason=f"{primary_error} на панели #{service_number}",
            detailed_reason=f"Резервная панель отключена. Primary ошибка: {primary_error} | {primary_detail}",
            bot_action="резервная панель отключена, заказ не создан автоматически",
            admin_action="проверьте заказ и при необходимости выполните возврат вручную",
            failure_title="⚠️ Заказ требует ручной проверки",
        )
        return

    if existing_order and existing_order.get("fallback_used", False):
        logger.error("FALLBACK BLOCKED")
        _store_fallback_decision(order_id_funpay, fallback_used=False, fallback_reason="fallback_already_used")
        refund_order(
            c,
            order_id_funpay,
            buyer_chat_id,
            reason=f"{primary_error} на панели #{service_number}",
            detailed_reason=f"Повторная резервная панель запрещена. Primary ошибка: {primary_error} | {primary_detail}",
            bot_action="повторная резервная панель запрещена, заказ не создан автоматически",
            admin_action="проверьте заказ и при необходимости выполните возврат вручную",
            failure_title="⚠️ Заказ требует ручной проверки",
        )
        return

    if not fallback_service_id or not fallback_service_number:
        logger.error("FALLBACK BLOCKED")
        _store_fallback_decision(order_id_funpay, fallback_used=False, fallback_reason="fallback_not_configured")
        refund_order(
            c,
            order_id_funpay,
            buyer_chat_id,
            reason=f"{primary_error} на панели #{service_number}",
            detailed_reason=f"Резервная панель не настроена. Primary ошибка: {primary_error} | {primary_detail}",
            bot_action="резервная панель не настроена, заказ не создан автоматически",
            admin_action="проверьте заказ и при необходимости выполните возврат вручную",
            failure_title="⚠️ Заказ требует ручной проверки",
        )
        return

    fallback_service_number = int(fallback_service_number)
    fallback_reason = _detect_fallback_reason(primary_error)

    if primary_error == "user_inactive" and fallback_service_number == int(service_number):
        logger.error("FALLBACK BLOCKED")
        _store_fallback_decision(order_id_funpay, fallback_used=False, fallback_reason="same_panel_auth_failed")
        refund_order(
            c,
            order_id_funpay,
            buyer_chat_id,
            reason=f"{primary_error} на панели #{service_number}",
            detailed_reason=(
                f"Primary ошибка: {primary_error}. Резервная панель заблокирована: основная и резервная панели указывают на один и тот же сервис #{service_number}."
            ),
            bot_action="резервная панель заблокирована, потому что основная и резервная панели совпадают",
            admin_action="проверьте заказ и при необходимости выполните возврат вручную",
            failure_title="⚠️ Заказ требует ручной проверки",
        )
        return

    if fallback_service_number == int(service_number):
        logger.error("FALLBACK BLOCKED")
        _store_fallback_decision(order_id_funpay, fallback_used=False, fallback_reason="same_panel_fallback")
        refund_order(
            c,
            order_id_funpay,
            buyer_chat_id,
            reason=f"{primary_error} на панели #{service_number}",
            detailed_reason=(
                f"Резервная панель заблокирована: основная и резервная панели указывают на один и тот же сервис #{service_number}."
            ),
            bot_action="резервная панель заблокирована, потому что основная и резервная панели совпадают",
            admin_action="проверьте заказ и при необходимости выполните возврат вручную",
            failure_title="⚠️ Заказ требует ручной проверки",
        )
        return

    result = _fetch_funpay_status_via_cardinal(c, str(order_id_funpay))
    if not result.get("ok") or result.get("funpay_status") != "open":
        return
    if not claim_result or claim_result.get("state") != "rejected":
        return
    fallback_claim = {"state": "sending", "phase": "fallback", "service_number": fallback_service_number, "ts": time.time()}
    if not _persist_panel_claim(order_id_funpay, fallback_claim, claim_result):
        return
    logger.warning("FALLBACK STARTED")
    ok2, twiboost_id2, payload2 = send_order_to_service(
        c=c,
        service_number=fallback_service_number,
        service_id=fallback_service_id,
        link=link_,
        quantity=real_amount,
    )

    fallback_result = _panel_claim_result(order_id_funpay, fallback_claim, ok2, twiboost_id2, payload2)
    if ok2 and twiboost_id2 is not None:
        _finalize_created_order(
            c=c,
            cfg=cfg,
            buyer_chat_id=buyer_chat_id,
            order_id_funpay=order_id_funpay,
            twiboost_id=twiboost_id2,
            link_=link_,
            real_amount=real_amount,
            service_number=fallback_service_number,
            lot_price=lot_price,
            fallback_used=True,
            fallback_reason=fallback_reason,
            notification_info_title="ℹ️ Заказ переведён на резервную панель",
            notification_reason=f"{primary_error} на панели #{service_number}",
            notification_action=f"заказ отправлен через резервную панель #{fallback_service_number}",
        )
        return

    err2 = payload2.get("error", "unknown")
    detail2 = payload2.get("detail", str(payload2))
    if not fallback_result or fallback_result.get("state") != "rejected":
        # A lost fallback response is just as ambiguous as a lost primary response.
        _handle_transport_error_after_add(
            c=c, order_id_funpay=order_id_funpay, buyer_chat_id=buyer_chat_id,
            service_number=fallback_service_number, service_id=fallback_service_id,
            real_amount=real_amount, link_=link_, primary_error=err2, primary_detail=detail2,
            lot_price=lot_price, lot_title=data.get("lot_title") or "",
        )
        return
    logger.error(f"Резервная панель попытка тоже провалена ({err2}) | {detail2}")
    _store_fallback_decision(order_id_funpay, fallback_used=False, fallback_reason=fallback_reason)

    refund_order(
        c,
        order_id_funpay,
        buyer_chat_id,
        reason=f"{primary_error} на панели #{service_number}, резервная панель не смогла создать заказ на панели #{fallback_service_number}",
        detailed_reason=(
            f"Primary ошибка: {primary_error} | {primary_detail}. Ошибка резервной панели: {err2} | {detail2}."
        ),
        bot_action="автоматическое создание через резервную панель не удалось",
        admin_action="проверьте заказ и при необходимости выполните возврат вручную",
        failure_title="⚠️ Заказ требует ручной проверки",
    )


# =========================================================
# ANALYTICS
# =========================================================

_DATE_FMT = "%Y-%m-%d %H:%M:%S"

CB_STATS_24H = "autosmm_stats_24h"
CB_STATS_7D = "autosmm_stats_7d"
CB_STATS_30D = "autosmm_stats_30d"
CB_STATS_ALL = "autosmm_stats_all"
CB_BACK = "return_to_settings"

def _analytics_safe_load_json(path: str, default):
    return _safe_load_json(path, default)


def _analytics_safe_write_json(path: str, data) -> None:
    _atomic_write_json(path, data)


def _parse_dt(s: str) -> Optional[datetime]:
    try:
        return datetime.strptime(s, _DATE_FMT)
    except Exception:
        return None


def _load_orders_log() -> List[Dict]:
    # auto_smm_orders.json — лог заказов (date/summa/service_name/chistota/...) создаётся core'ом
    data = _analytics_safe_load_json(orders.ORDERS_PATH, [])
    return data if isinstance(data, list) else []


def _coerce_int(v) -> Optional[int]:
    try:
        if v is None:
            return None
        if isinstance(v, bool):
            return None
        # allow float-like timestamps
        return int(float(v))
    except Exception:
        return None


def _period_info(period: str) -> Tuple[str, Optional[int], str]:
    """Returns (normalized_period, seconds_window_or_None, title_label).

    Supports both new and legacy period names.
    """
    p = (period or "24h").strip().lower()

    # legacy aliases
    if p in ("day", "24", "24ч", "24h"):
        return "24h", 86400, "24ч"
    if p in ("week", "7", "7д", "7d"):
        return "7d", 604800, "7д"
    if p in ("month", "30", "30д", "30d"):
        return "30d", 2592000, "30д"
    if p in ("all", "all_time", "всё", "все", "∞", "infinity"):
        return "all", None, "∞ всё"

    # fallback
    return "24h", 86400, "24ч"


def _filter_by_period(items: List[Dict], period: str) -> Tuple[str, List[Dict]]:
    """Filters by created_at (unix timestamp) from orders_data.json.

    If created_at is missing for an order -> it is considered "old" and appears ONLY in period "all".
    """
    norm, window, label = _period_info(period)
    if window is None:
        return label, items

    now_ts = int(time.time())
    cutoff = now_ts - int(window)

    out: List[Dict] = []
    for it in items:
        ca = _coerce_int(it.get("created_at"))
        if ca is None:
            # show only in "all"
            continue
        if ca >= cutoff:
            out.append(it)
    return label, out


def _merged_orders() -> List[Dict]:
    """Сшивает orders_data.json (статусы/траты/created_at) и auto_smm_orders.json (дата/описание) по order_id."""
    od = orders.load_orders_data()
    od = od if isinstance(od, list) else []

    log_list = _load_orders_log()
    log_map = {}
    for rec in log_list:
        try:
            oid = str(rec.get("order_id"))
        except Exception:
            continue
        if oid:
            log_map[oid] = rec

    merged: List[Dict] = []
    seen = set()

    # сначала — из orders_data (главный источник created_at)
    for rec in od:
        try:
            oid = str(rec.get("order_id"))
        except Exception:
            continue
        if not oid:
            continue

        log_rec = log_map.get(oid, {})
        dt = _parse_dt(str(log_rec.get("date", "")))

        merged.append(
            {
                "order_id": oid,
                "created_at": _coerce_int(rec.get("created_at")),
                "date": dt,
                "date_str": log_rec.get("date"),
                "service_name": log_rec.get("service_name") or rec.get("service_name") or "—",
                "status": str(rec.get("status", "unknown")),
                "is_refunded": _is_refunded_funpay_status(_get_effective_funpay_status(rec)),
                "funpay_status": _get_effective_funpay_status(rec),
                "summa": float(rec.get("summa", log_rec.get("summa", 0)) or 0),
                "spent": float(rec.get("spent", log_rec.get("spent", 0)) or 0),
                "currency": str(rec.get("currency", log_rec.get("currency", "RUB")) or "RUB"),
                "chistota": float(rec.get("chistota", log_rec.get("chistota", 0)) or 0),
            }
        )
        seen.add(oid)

    # затем — те, что есть только в логе (created_at неизвестен -> показываем только в "all")
    for rec in log_list:
        oid = str(rec.get("order_id", ""))
        if not oid or oid in seen:
            continue
        dt = _parse_dt(str(rec.get("date", "")))
        merged.append(
            {
                "order_id": oid,
                "created_at": None,
                "date": dt,
                "date_str": rec.get("date"),
                "service_name": rec.get("service_name") or "—",
                "status": "unknown",
                "is_refunded": False,
                "funpay_status": None,
                "summa": float(rec.get("summa", 0) or 0),
                "spent": float(rec.get("spent", 0) or 0),
                "currency": str(rec.get("currency", "RUB") or "RUB"),
                "chistota": float(rec.get("chistota", 0) or 0),
            }
        )

    return merged


def get_statistics():
    """Совместимость: агрегаты 24ч/7д/30д/всё время.

    ВАЖНО: структура результата сохранена.
    """
    items = _merged_orders()

    def calc(p: str) -> Dict:
        _, lst = _filter_by_period(items, p)
        total = sum(float(o.get("summa", 0) or 0) for o in lst)
        ch = 0.0
        for o in lst:
            p_status = _normalize_analytics_status(o.get("status", "unknown"))
            fp_status = _get_effective_funpay_status(o)
            if not _is_refunded_funpay_status(fp_status) and _is_completed_for_profit(o, p_status, fp_status):
                ch += _calc_order_net_profit(o)
        return {"orders": len(lst), "total": total, "chistota": round(ch, 2)}

    day = calc("24h")
    week = calc("7d")
    month = calc("30d")
    all_ = calc("all")

    return {
        "day_orders": day["orders"],
        "day_total": day["total"],
        "day_chistota": day["chistota"],
        "week_orders": week["orders"],
        "week_total": week["total"],
        "week_chistota": week["chistota"],
        "month_orders": month["orders"],
        "month_total": month["total"],
        "month_chistota": month["chistota"],
        "all_time_orders": all_["orders"],
        "all_time_total": all_["total"],
        "all_time_chistota": all_["chistota"],
    }


def update_order_charge_and_net(
    order_id_funpay: str,
    spent: float,
    currency: str = "USD",
    net_profit: float = None,
    panel_order_id: Any = None,
):
    """Обновляет spent/currency/chistota в orders_data.json и auto_smm_orders.json.

    Суммирует затраты по разным panel_order_id (например, при авто-докруте Partial),
    не задваивая повторные проверки одного и того же заказа панели.
    """
    if isinstance(currency, (int, float)) and net_profit is None:
        net_profit = float(currency)
        currency = "USD"

    try:
        spent_f = float(spent)
    except Exception:
        spent_f = 0.0

    spent_rub, converted = _convert_amount_to_rub(spent_f, currency)
    effective_spent = spent_rub if converted else spent_f
    order_id_str = str(order_id_funpay)

    with STORAGE_LOCK:
        # 1) orders_data.json + runtime накопление затрат по panel_order_id
        raw_orders = _load_orders_data_raw()
        runtime_data = load_orders_runtime()
        runtime_entry = dict(runtime_data.get(order_id_str, {}))

        total_spent = effective_spent
        panel_oid_str = str(panel_order_id).strip() if panel_order_id not in (None, "") else ""
        if panel_oid_str and converted:
            charges_map = runtime_entry.get("panel_order_charges")
            if not isinstance(charges_map, dict):
                charges_map = {}
            charges_map = dict(charges_map)
            charges_map[panel_oid_str] = round(float(effective_spent), 2)
            runtime_entry["panel_order_charges"] = charges_map
            runtime_data[order_id_str] = runtime_entry
            save_orders_runtime(runtime_data)
            total_spent = round(sum(float(v or 0.0) for v in charges_map.values()), 2)

        computed_net = None
        found_od = False
        if isinstance(raw_orders, list):
            for o in raw_orders:
                if str(o.get("order_id")) == order_id_str:
                    o["spent"] = total_spent
                    o["currency"] = "RUB" if converted else str(currency or "USD")
                    if net_profit is not None and not panel_oid_str:
                        try:
                            computed_net = float(net_profit)
                        except Exception:
                            computed_net = round(float(o.get("summa", 0) or 0) - total_spent, 2)
                    else:
                        try:
                            computed_net = round(float(o.get("summa", 0) or 0) - total_spent, 2)
                        except Exception:
                            computed_net = round(0 - total_spent, 2)
                    o["chistota"] = computed_net
                    found_od = True
                    break

        if found_od:
            save_orders_data(raw_orders)

        # 2) auto_smm_orders.json (лог)
        try:
            orders_list = _load_orders_log()
            updated = False
            for rec in orders_list:
                if str(rec.get("order_id")) == order_id_str:
                    rec["spent"] = total_spent
                    rec["currency"] = "RUB" if converted else str(currency or "USD")
                    if computed_net is not None:
                        rec["chistota"] = computed_net
                    elif net_profit is not None and not panel_oid_str:
                        try:
                            rec["chistota"] = float(net_profit)
                        except Exception:
                            pass
                    else:
                        try:
                            rec["chistota"] = round(float(rec.get("summa", 0) or 0) - total_spent, 2)
                        except Exception:
                            rec["chistota"] = round(0 - total_spent, 2)
                    updated = True
                    break

            if updated:
                _analytics_safe_write_json(orders.ORDERS_PATH, orders_list)
        except Exception:
            pass


# --- Analytics v2 (required UX format) ---
_COMPLETED = ("completed", "done", "success")
_ACTIVE = ("pending", "processing", "inprogress", "in_progress", "in progress")
_FAILED = ("failed", "error", "canceled", "cancelled", "unknown", "fail")
_PARTIAL = ("partial",)


def _analytics_view_key(chat_id: Any, message_id: Any) -> Tuple[int, int]:
    try:
        return int(chat_id), int(message_id)
    except Exception:
        return 0, 0


def _set_analytics_view_mode(chat_id: Any, message_id: Any, mode: str):
    ANALYTICS_VIEW_MODES[_analytics_view_key(chat_id, message_id)] = "more" if str(mode or "").strip().lower() == "more" else "main"


def _get_analytics_view_mode(chat_id: Any, message_id: Any) -> str:
    return ANALYTICS_VIEW_MODES.get(_analytics_view_key(chat_id, message_id), "main")


def _normalize_analytics_status(status_value: Any) -> str:
    normalized = _normalize_runtime_status(status_value)
    if normalized in ("completed", "partial", "pending", "canceled", "fail", "unknown"):
        return normalized
    return "unknown"


def _is_completed_for_profit(order_record: Dict, panel_status: str, funpay_status: Optional[str]) -> bool:
    return panel_status == "completed" and funpay_status == "closed"


def _calc_order_net_profit(order_record: Dict) -> float:
    try:
        revenue = float(order_record.get("summa", 0) or 0)
    except Exception:
        revenue = 0.0
    try:
        spent = float(order_record.get("spent", 0) or 0)
    except Exception:
        spent = 0.0
    return round(revenue - spent, 2)


def get_period_analytics(period: str = "24h") -> Dict:
    """Returns analytics for selected period based on created_at.

    period: 24h | 7d | 30d | all
    """
    items = _merged_orders()
    label, lst = _filter_by_period(items, period)

    total = len(lst)
    active = 0
    completed = 0
    refunded = 0
    partial = 0
    errors = 0

    revenue = 0.0
    spent = 0.0
    profit = 0.0
    profit_pending = 0.0
    losses = 0.0

    for o in lst:
        panel_status = _normalize_analytics_status(o.get("status", "unknown"))
        funpay_status = _get_effective_funpay_status(o)
        refunded_like = funpay_status in ("refunded", "partially_refunded")

        try:
            revenue += float(o.get("summa", 0) or 0)
        except Exception:
            pass
        try:
            order_spent = float(o.get("spent", 0) or 0)
        except Exception:
            order_spent = 0.0
        spent += order_spent

        order_net_profit = _calc_order_net_profit(o)

        if refunded_like:
            refunded += 1
            if panel_status in ("completed", "partial") or order_spent > 0:
                losses += order_spent
            continue

        if panel_status == "partial":
            partial += 1
            continue

        if _is_completed_for_profit(o, panel_status, funpay_status):
            completed += 1
            profit += order_net_profit
            continue

        if panel_status == "completed" and funpay_status in (None, "open"):
            active += 1
            profit_pending += order_net_profit
            continue

        if panel_status in ("fail", "canceled", "unknown"):
            errors += 1
            continue

        active += 1

    return {
        "period_norm": _period_info(period)[0],
        "period_label": label,
        "revenue": round(revenue, 2),
        "spent": round(spent, 2),
        "profit": round(profit, 2),
        "profit_pending": round(profit_pending, 2),
        "losses": round(losses, 2),
        "total": int(total),
        "active": int(active),
        "completed": int(completed),
        "refunded": int(refunded),
        "partial": int(partial),
        "errors": int(errors),
    }


def _fmt_rub(x: float) -> str:
    try:
        v = float(x)
    except Exception:
        v = 0.0
    v = round(v, 2)
    if abs(v - int(v)) < 1e-9:
        return str(int(v))
    return f"{v:.2f}"


def _count_orders_awaiting_confirmation(period: str = "24h") -> int:
    label, lst = _filter_by_period(_merged_orders(), period)
    count = 0

    for o in lst:
        panel_status = _normalize_analytics_status(o.get("status", "unknown"))
        funpay_status = _get_effective_funpay_status(o)
        if panel_status == "completed" and funpay_status in (None, "open"):
            count += 1

    return int(count)


def format_analytics(period: str = "24h", top_n: int = 5, last_n: int = 8, mode: str = "main") -> str:
    """Main text formatter for analytics screen.

    NOTE: top_n / last_n kept for backward-compatibility (ignored).
    """
    d = get_period_analytics(period=period)
    period_title = d.get("period_label", "—")
    expanded = str(mode or "").strip().lower() == "more"

    if expanded:
        awaiting_confirmation = _count_orders_awaiting_confirmation(period=period)
        parts = [
            f"📊 AutoSMM — {period_title} (расширенная)",
            "",
            "💰 Финансы",
            f"Выручка: {_fmt_rub(d.get('revenue', 0))} ₽",
            f"Затраты: {_fmt_rub(d.get('spent', 0))} ₽",
            f"📈 Профит: {_fmt_rub(d.get('profit', 0))} ₽",
            f"📉 Потери: {_fmt_rub(d.get('losses', 0))} ₽",
            "",
            "📦 Заказы",
            f"Всего: {int(d.get('total', 0) or 0)}",
            f"⚙ В работе: {int(d.get('active', 0) or 0)}",
            f"✅ Завершено: {int(d.get('completed', 0) or 0)}",
            f"↩ Refunded: {int(d.get('refunded', 0) or 0)}",
            f"🧩 Partial: {int(d.get('partial', 0) or 0)}",
            f"❌ Ошибки: {int(d.get('errors', 0) or 0)}",
            "",
            "⏳ Ожидание",
            f"Профит в ожидании: {_fmt_rub(d.get('profit_pending', 0))} ₽",
            f"Ожидают подтверждения: {awaiting_confirmation}",
        ]
        return "\n".join(parts)

    parts = [
        f"📊 AutoSMM — {period_title}",
        "",
        "💰 Финансы",
        f"Выручка: {_fmt_rub(d.get('revenue', 0))} ₽",
        f"Затраты: {_fmt_rub(d.get('spent', 0))} ₽",
        f"📈 Профит: {_fmt_rub(d.get('profit', 0))} ₽",
        "",
        "📦 Заказы",
        f"Всего: {int(d.get('total', 0) or 0)}",
        f"⚙ В работе: {int(d.get('active', 0) or 0)}",
        f"✅ Завершено: {int(d.get('completed', 0) or 0)}",
        f"↩️ Refunded: {int(d.get('refunded', 0) or 0)}",
    ]

    return "\n".join(parts)


def _period_to_cb(period: str) -> str:
    norm, _, _ = _period_info(period)
    if norm == "7d":
        return CB_STATS_7D
    if norm == "30d":
        return CB_STATS_30D
    if norm == "all":
        return CB_STATS_ALL
    return CB_STATS_24H


def build_analytics_keyboard(period: str = "24h", mode: str = "main"):
    """Returns InlineKeyboardMarkup for the analytics screen."""
    try:
        from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton  # type: ignore
    except Exception:
        return None

    period_norm = _period_info(period)[0]
    if period_norm == "7d":
        period_callback_suffix = "week"
    elif period_norm == "30d":
        period_callback_suffix = "month"
    elif period_norm == "all":
        period_callback_suffix = "all"
    else:
        period_callback_suffix = "day"

    toggle_callback = f"analytics_less_{period_callback_suffix}" if str(mode or "").strip().lower() == "more" else f"analytics_more_{period_callback_suffix}"
    toggle_text = "◀️ Основное" if str(mode or "").strip().lower() == "more" else "Еще"

    kb = InlineKeyboardMarkup(row_width=4)
    kb.row(
        InlineKeyboardButton("🕒 24ч", callback_data="analytics_period_day"),
        InlineKeyboardButton("📅 7д", callback_data="analytics_period_week"),
        InlineKeyboardButton("🗓 30д", callback_data="analytics_period_month"),
        InlineKeyboardButton("♾ Всё", callback_data="analytics_period_all"),
    )
    kb.row(
        InlineKeyboardButton(toggle_text, callback_data=toggle_callback),
        InlineKeyboardButton("🔄 Обновить", callback_data=f"analytics_period_{period_callback_suffix}"),
    )
    kb.row(
        InlineKeyboardButton("◀️ Назад", callback_data="return_to_settings"),
    )
    return kb


def get_analytics_text_and_kb(period: str = "24h", mode: str = "main"):
    """Convenience: returns (text, keyboard) for the analytics screen."""
    return format_analytics(period=period, mode=mode), build_analytics_keyboard(period=period, mode=mode)


def parse_period_from_callback(callback_data: str) -> str:
    """Maps callback_data to period code."""
    cd = str(callback_data or "").strip()
    if cd == CB_STATS_7D:
        return "7d"
    if cd == CB_STATS_30D:
        return "30d"
    if cd == CB_STATS_ALL:
        return "all"
    return "24h"


analytics = SimpleNamespace(
    CB_STATS_24H=CB_STATS_24H,
    CB_STATS_7D=CB_STATS_7D,
    CB_STATS_30D=CB_STATS_30D,
    CB_STATS_ALL=CB_STATS_ALL,
    CB_BACK=CB_BACK,
    get_statistics=get_statistics,
    update_order_charge_and_net=update_order_charge_and_net,
    get_period_analytics=get_period_analytics,
    format_analytics=format_analytics,
    build_analytics_keyboard=build_analytics_keyboard,
    get_analytics_text_and_kb=get_analytics_text_and_kb,
    parse_period_from_callback=parse_period_from_callback,
)

def _render_analytics(call: types.CallbackQuery, period: str = "day", mode: Optional[str] = None):
    period_map = {
        "day": "24h",
        "week": "7d",
        "month": "30d",
        "all": "all",
        "24h": "24h",
        "7d": "7d",
        "30d": "30d",
    }
    period_norm = period_map.get(str(period or "day").strip().lower(), "24h")
    if mode is None:
        mode = _get_analytics_view_mode(call.message.chat.id, call.message.message_id)
    else:
        _set_analytics_view_mode(call.message.chat.id, call.message.message_id, mode)

    try:
        txt = analytics.format_analytics(period=period_norm, top_n=5, last_n=8, mode=mode)
    except Exception as e:
        logger.error(f"Ошибка формирования аналитики: {e}")
        txt = "❌ Ошибка формирования аналитики."

    kb = analytics.build_analytics_keyboard(period=period_norm, mode=mode)

    try:
        bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=kb)
    except Exception as e:
        logger.error(f"Ошибка при редактировании сообщения аналитики: {e}")
        try:
            sent = bot.send_message(call.message.chat.id, txt, parse_mode="HTML", reply_markup=kb)
            if sent is not None:
                _set_analytics_view_mode(call.message.chat.id, getattr(sent, "message_id", 0), mode)
        except Exception as e2:
            logger.error(f"Ошибка при отправке сообщения аналитики: {e2}")

    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass


def show_orders(call: types.CallbackQuery):
    _render_analytics(call, period="day", mode="main")


def analytics_period(call: types.CallbackQuery):
    try:
        period = call.data.split("analytics_period_", 1)[1].strip()
    except Exception:
        period = "day"
    if period not in ("day", "week", "month", "all"):
        period = "day"
    _render_analytics(call, period=period)


def analytics_more(call: types.CallbackQuery):
    try:
        period = call.data.split("analytics_more_", 1)[1].strip()
    except Exception:
        period = "day"
    if period not in ("day", "week", "month", "all"):
        period = "day"
    _render_analytics(call, period=period, mode="more")


def analytics_less(call: types.CallbackQuery):
    try:
        period = call.data.split("analytics_less_", 1)[1].strip()
    except Exception:
        period = "day"
    if period not in ("day", "week", "month", "all"):
        period = "day"
    _render_analytics(call, period=period, mode="main")


# =========================================================
# ALERTS / NOTIFICATIONS
# =========================================================

def _send_admin_order_alert(
    order_id_funpay: str,
    reason: str,
    action: str,
    title: str = "⚠️ Заказ требует ручной проверки",
    bot_action: Optional[str] = None,
):
    cfg = load_config()
    notification_chat_id = cfg.get("notification_chat_id")
    if not notification_chat_id or bot is None:
        return

    if bot_action is None:
        bot_action = "автоматическая обработка завершена без дополнительных действий"

    alert_text = (
        f"{title}\n"
        f"Заказ: #{order_id_funpay}\n"
        f"Причина: {reason}\n"
        f"Что сделал бот: {bot_action}\n"
        f"Действие: {action}\n"
        f"Ссылка: https://funpay.com/orders/{order_id_funpay}/"
    )

    try:
        bot.send_message(notification_chat_id, alert_text)
    except Exception as ex:
        logger.error(f"Не удалось отправить admin alert по заказу #{order_id_funpay}: {ex}")


def _send_manual_check_alert_once(order_record: Dict, reason: str = "не удалось подтвердить состояние заказа"):
    if not order_record:
        return
    if order_record.get("manual_check_alert_sent", False):
        return

    order_id_funpay = str(order_record.get("order_id"))
    _send_admin_order_alert(
        order_id_funpay=order_id_funpay,
        reason=reason,
        bot_action="автоматическая обработка остановлена",
        action="проверьте заказ вручную",
        title="⚠️ Заказ требует ручной проверки",
    )
    orders.update_order_fields(order_id_funpay, manual_check_alert_sent=True)
    order_record["manual_check_alert_sent"] = True


def _format_alert_money(value: Any) -> str:
    try:
        num = float(value)
    except Exception:
        return str(value)
    if num.is_integer():
        return str(int(num))
    return f"{num:.2f}".rstrip("0").rstrip(".")


def send_order_started_notification(
    c: Cardinal,
    order_id_funpay: str,
    twiboost_id: int,
    link: str,
    api_url: str,
    api_key: str,
    lot_price: float,
    real_amount: int,
    service_number: Optional[int] = None,
    title: str = "🚀 AUTOSMM | Старт заказа",
    info_title: Optional[str] = None,
    reason: Optional[str] = None,
    action_text: Optional[str] = None,
):
    """
    Отправляет уведомление о начале заказа с информацией о сумме, затратах и прибыли.
    """
    cfg = load_config()
    notification_chat_id = cfg.get("notification_chat_id")
    if not notification_chat_id:
        logger.warning("Notification chat_id не задан в конфигурации.")
        return

    charge: Optional[float] = None
    currency: Optional[str] = None

    try:
        if service_number is not None:
            invalid_key_payload = _validate_api_key_for_action(service_number, "status", api_key)
            if invalid_key_payload:
                logger.warning(
                    f"{LOGGER_PREFIX} Пропускаю action=status для уведомления о старте заказа #{order_id_funpay}: {invalid_key_payload['detail']}"
                )
            else:
                status_resp = requests.get(
                    api_url,
                    params={"action": "status", "order": twiboost_id, "key": api_key},
                    timeout=10,
                )
                status_resp.raise_for_status()
                status_data = status_resp.json()

                charge = float(status_data.get("charge", "0") or 0)
                currency = str(status_data.get("currency", "USD") or "USD").upper()

                try:
                    analytics.update_order_charge_and_net(
                        order_id_funpay,
                        charge,
                        currency=currency,
                        panel_order_id=twiboost_id,
                    )
                except Exception:
                    pass
    except Exception as ex:
        logger.error(f"{LOGGER_PREFIX} Ошибка при получении данных action=status для уведомления о начале заказа #{order_id_funpay}: {_sanitize_secret_text(ex)}")

    try:
        stored_order = orders.get_order_data(order_id_funpay) or {}
        if charge is None:
            try:
                charge = float(stored_order.get("spent", 0) or 0)
            except Exception:
                charge = 0.0
        if not currency:
            currency = str(stored_order.get("currency", "RUB") or "RUB").upper()

        spent_rub, converted = _convert_amount_to_rub(float(charge or 0), currency, cfg)
        net_profit = round(float(lot_price) - (spent_rub if converted else float(charge or 0)), 2)

        buyer_username = "—"
        try:
            order_data = c.account.get_order(order_id_funpay)
            buyer_username = getattr(order_data, "buyer_username", None) or "—"
        except Exception as ex:
            logger.warning(f"Не удалось получить buyer_username для заказа #{order_id_funpay}: {ex}")

        kb_ = InlineKeyboardMarkup()
        order_url = f"https://funpay.com/orders/{order_id_funpay}/"
        kb_.add(InlineKeyboardButton("Перейти к заказу", url=order_url))

        parts = [title, ""]
        if info_title:
            parts.extend([info_title, ""])

        parts.append(f"Заказ: #{order_id_funpay}")
        parts.append(f"Покупатель: {buyer_username}")
        parts.append("")

        if reason:
            parts.append(f"Причина: {reason}")
        if action_text:
            parts.append(f"Действие: {action_text}")
        if reason or action_text:
            parts.append("")

        parts.append(f"💰 FunPay: {_format_alert_money(lot_price)} ₽")
        if str(currency or "").upper() == "USD":
            parts.append(f"💸 Сайт: {_format_alert_money(charge)} USD (~{_format_alert_money(spent_rub)} ₽)")
            parts.append(f"📈 Профит: {_format_alert_money(net_profit)} ₽")
        elif str(currency or "").upper() == "RUB":
            parts.append(f"💸 Сайт: {_format_alert_money(charge)} ₽")
            parts.append(f"📈 Профит: {_format_alert_money(net_profit)} ₽")
        else:
            parts.append(f"💸 Сайт: {_format_alert_money(charge)} {currency}")
            parts.append(f"📈 Профит: недоступен (валюта панели: {currency})")
        parts.append("")
        parts.append(f"📦 Итоговое количество: {real_amount}")
        parts.append(f"🔗 {order_url}")

        notification_text = "\n".join(parts)
        c.telegram.bot.send_message(
            notification_chat_id,
            notification_text,
            reply_markup=kb_
        )

    except Exception as ex:
        logger.error(f"Ошибка при отправке уведомления о начале заказа: {ex}")


def _send_completion_notification_if_needed(c: Cardinal, order_record: Dict):
    if not order_record:
        return
    if str(order_record.get("status", "") or "").lower() != "completed":
        return
    if bool(order_record.get("completed_notification_sent", False)):
        return
    if _get_effective_funpay_status(order_record) != "open":
        logger.info(
            f"Completion-уведомление пропущено для заказа #{order_record.get('order_id')}: "
            f"funpay_status={_get_effective_funpay_status(order_record)}"
        )
        return

    buyer_chat_id = order_record.get("chat_id")
    order_id_funpay = str(order_record.get("order_id"))
    twiboost_order_id = order_record.get("id_zakaz")
    cfg = load_config()
    template_text = (cfg.get("messages") or {}).get("after_completed") or DEFAULT_AFTER_COMPLETED_TEMPLATE
    message = _render_template(
        template_text,
        order_record,
        {
            "order_id_funpay": order_id_funpay,
            "panel_order_id": twiboost_order_id,
            "twiboost_id": twiboost_order_id,
            "lot_title": order_record.get("lot_title") or order_record.get("service_name") or "—",
        },
    )

    try:
        _send_buyer_message(c, buyer_chat_id, message)
        orders.update_order_fields(order_id_funpay, completed_notification_sent=True, buyer_flow_state=BUYER_STATE_COMPLETED, panel_status="completed", updated_at=_now_str())
        order_record["completed_notification_sent"] = True
        logger.info(f"Уведомление о завершении отправлено покупателю {buyer_chat_id} (заказ #{twiboost_order_id}).")
    except Exception as ex:
        logger.error(f"Не удалось отправить уведомление о завершении для заказа #{order_id_funpay}: {ex}")


# =========================================================
# REVIEW BONUS & STOREFRONT CONTROL
# =========================================================

HIDE_REASON_LABELS = {
    "manual": "ручное скрытие",
    "zero_margin": "низкая/нулевая маржа",
    "balance": "недостаточно баланса панели",
    "service_down": "услуга пропала на панели",
    "api_down": "панель API недоступна >150с",
}

PANEL_API_DOWN_SINCE: Dict[int, float] = {}
STOREFRONT_MONITOR_THREAD = None


def _extract_review_from_message(message_text: str) -> Tuple[Optional[str], Optional[int]]:
    text_ = normalize_incoming_text(message_text)
    if not text_:
        return None, None
    m_order = re.search(
        r"(?:оставил[аи]?\s+отзыв|изменил[аи]?\s+отзыв|отзыв\s+к\s+заказу|left\s+feedback|review).*?#([A-Z0-9]+)",
        text_,
        re.IGNORECASE | re.DOTALL,
    )
    if not m_order:
        return None, None
    order_id = m_order.group(1).strip()
    star_rating: Optional[int] = None
    m_stars = re.search(r"([1-5])\s*(?:из\s*5|/\s*5|зв[её]зд|star|★|⭐)", text_, re.IGNORECASE)
    if m_stars:
        star_rating = _safe_int(m_stars.group(1))
    else:
        stars_count = text_.count("★") + text_.count("⭐")
        if 1 <= stars_count <= 5:
            star_rating = stars_count
    return order_id, star_rating


def _extract_order_review_rating(order_obj: Any) -> Optional[int]:
    if order_obj is None:
        return None
    review_obj = getattr(order_obj, "review", None)
    if review_obj is None:
        return None
    for attr in ("stars", "rating", "grade", "score", "value"):
        val = getattr(review_obj, attr, None)
        if val is None and isinstance(review_obj, dict):
            val = review_obj.get(attr)
        iv = _safe_int(val)
        if iv is not None and 1 <= iv <= 5:
            return iv
    return None


def _check_and_process_review_bonus(
    c: Optional[Cardinal],
    order_record: Optional[Dict],
    explicit_rating: Optional[int] = None,
) -> bool:
    if not isinstance(order_record, dict) or c is None:
        return False

    order_id_funpay = str(order_record.get("order_id") or "").strip().lstrip("#")
    if not order_id_funpay:
        return False

    with _get_order_lock(order_id_funpay):
        return _check_and_process_review_bonus_locked(c, order_record, order_id_funpay, explicit_rating=explicit_rating)


def _check_and_process_review_bonus_locked(
    c: Cardinal,
    order_record: Dict,
    order_id_funpay: str,
    explicit_rating: Optional[int] = None,
) -> bool:
    latest = orders.get_order_data(order_id_funpay)
    if not latest or _get_panel_order_id(latest) != _get_panel_order_id(order_record):
        return False
    if bool(latest.get("review_bonus_sent", False)) or bool(latest.get("review_bonus_skipped", False)):
        return False

    if str(latest.get("status") or "").strip().lower() != "completed":
        return False
    if _is_order_refundedish(latest):
        return False

    lot_data = _resolve_lot_data_for_order(latest)
    if not isinstance(lot_data, dict) or not bool(lot_data.get("review_bonus_enabled", False)):
        return False

    rating = None
    try:
        od_full = c.account.get_order(order_id_funpay)
        rating = _extract_order_review_rating(od_full)
    except Exception as ex:
        # Временный сбой get_order не должен блокировать повторную проверку
        logger.warning(f"{LOGGER_PREFIX} REVIEW BONUS: временная ошибка get_order(#{order_id_funpay}): {ex}")
        return False

    if rating is None and explicit_rating is not None:
        # Фолбэк только если сообщение было системным от FunPay, а FunPayAPI не распарсил поле review
        rating = _safe_int(explicit_rating)

    if rating is None:
        return False

    if rating < 4:
        logger.info(f"{LOGGER_PREFIX} REVIEW BONUS: отзыв {rating}★ по заказу #{order_id_funpay} (<4★), бонус не начисляется.")
        orders.update_order_fields(order_id_funpay, review_bonus_skipped=True, updated_at=_now_str())
        return False

    base_qty = _safe_int(latest.get("total_quantity") or latest.get("quantity")) or 0
    if base_qty <= 0:
        return False

    mode = str(lot_data.get("review_bonus_mode") or "percent").strip().lower()
    try:
        bonus_val = float(lot_data.get("review_bonus_value", 10.0) or 0.0)
    except Exception:
        bonus_val = 0.0

    if bonus_val <= 0:
        return False

    if mode == "fixed":
        bonus_qty = int(round(bonus_val))
    else:
        bonus_qty = int(round(base_qty * (bonus_val / 100.0)))

    if bonus_qty <= 0:
        return False

    saved_link = str(latest.get("saved_link") or latest.get("customer_url") or "").strip()
    if not saved_link:
        logger.warning(f"{LOGGER_PREFIX} REVIEW BONUS: отсутствует ссылка для заказа #{order_id_funpay}")
        return False

    service_number = _safe_int(lot_data.get("service_number") or latest.get("service_number")) or 1
    service_id = _safe_int(lot_data.get("service_id") or latest.get("service_id"))
    if service_id is None:
        return False

    service_min = _get_service_min_quantity(service_number, service_id)
    if service_min is None:
        # Временная недоступность action=services — не блокируем повторную проверку
        logger.warning(f"{LOGGER_PREFIX} REVIEW BONUS: не удалось получить min услуги #{service_id} для #{order_id_funpay}")
        return False

    if bonus_qty < service_min:
        logger.info(
            f"{LOGGER_PREFIX} REVIEW BONUS SKIPPED: order=#{order_id_funpay}, bonus_qty={bonus_qty} < service_min={service_min}"
        )
        orders.update_order_fields(order_id_funpay, review_bonus_skipped=True, updated_at=_now_str())
        return False

    previous = latest.get("bonus_add_claim")
    if previous and previous.get("state") != "rejected":
        return False
    fresh = _fetch_funpay_status_via_cardinal(c, order_id_funpay)
    if not fresh.get("ok") or fresh.get("funpay_status") not in ("open", "closed"):
        return False
    claim = {"state": "sending", "phase": "bonus", "service_number": service_number, "ts": time.time()}
    if not _persist_panel_claim(order_id_funpay, claim, previous, "bonus_add_claim"):
        return False
    ok, bonus_panel_id, payload = send_order_to_service(
        c=c,
        service_number=service_number,
        service_id=service_id,
        link=saved_link,
        quantity=bonus_qty,
    )
    _panel_claim_result(order_id_funpay, claim, ok, bonus_panel_id, payload, "bonus_add_claim")
    if not ok or bonus_panel_id is None:
        logger.warning(
            f"{LOGGER_PREFIX} REVIEW BONUS ADD FAILED: order=#{order_id_funpay}, error={payload.get('error')}, detail={payload.get('detail')}"
        )
        return False

    orders.update_order_fields(
        order_id_funpay,
        review_bonus_sent=True,
        bonus_panel_order_id=bonus_panel_id,
        bonus_quantity=bonus_qty,
        updated_at=_now_str(),
    )

    buyer_chat_id = _safe_int(latest.get("chat_id"))
    if buyer_chat_id is not None:
        cfg = load_config()
        tpl = (cfg.get("messages") or {}).get("after_review_bonus") or DEFAULT_REVIEW_BONUS_TEMPLATE
        msg_text = _render_template(
            tpl,
            latest,
            {
                "order_id_funpay": order_id_funpay,
                "bonus_quantity": bonus_qty,
                "bonus_order_id": bonus_panel_id,
                "link": saved_link,
            },
        )
        _send_buyer_message(c, buyer_chat_id, msg_text, preserve_urls=[saved_link])

    logger.info(
        f"{LOGGER_PREFIX} REVIEW BONUS SENT: order=#{order_id_funpay}, rating={rating}★, bonus_qty={bonus_qty}, bonus_panel_id={bonus_panel_id}"
    )
    return True


REVIEW_BONUS_POLL_MAX_AGE_DAYS = 7
REVIEW_BONUS_RECHECK_COOLDOWN_SECONDS = 3600
REVIEW_BONUS_MAX_PER_CYCLE = 15
REVIEW_BONUS_DELAY_SECONDS = 1.2


def _poll_pending_review_bonuses(c: Optional[Cardinal]) -> None:
    if c is None:
        return
    try:
        all_orders = orders.load_orders_data()
    except Exception:
        return
    now_ts = int(time.time())
    checked_in_cycle = 0
    for order_record in all_orders:
        if not RUNNING or checked_in_cycle >= REVIEW_BONUS_MAX_PER_CYCLE:
            break
        if not isinstance(order_record, dict):
            continue
        if str(order_record.get("status") or "").strip().lower() != "completed":
            continue
        if bool(order_record.get("review_bonus_sent", False)) or bool(order_record.get("review_bonus_skipped", False)):
            continue
        if _is_order_refundedish(order_record):
            continue
        created_at = _safe_int(order_record.get("created_at"))
        if created_at is not None and (now_ts - created_at) > REVIEW_BONUS_POLL_MAX_AGE_DAYS * 86400:
            continue
        checked_age = _seconds_since_checked_at(order_record.get("review_bonus_checked_at"))
        if checked_age is not None and checked_age < REVIEW_BONUS_RECHECK_COOLDOWN_SECONDS:
            continue
        lot_data = _resolve_lot_data_for_order(order_record)
        if not isinstance(lot_data, dict) or not bool(lot_data.get("review_bonus_enabled", False)):
            continue
        order_id_funpay = str(order_record.get("order_id") or "").strip().lstrip("#")
        if order_id_funpay:
            orders.update_order_fields(order_id_funpay, review_bonus_checked_at=_now_str())
        checked_in_cycle += 1
        try:
            _check_and_process_review_bonus(c, order_record, explicit_rating=None)
        except Exception as ex:
            logger.warning(f"{LOGGER_PREFIX} REVIEW BONUS POLL ERROR: order=#{order_record.get('order_id')}, error={ex}")
        if RUNNING and checked_in_cycle < REVIEW_BONUS_MAX_PER_CYCLE:
            time.sleep(REVIEW_BONUS_DELAY_SECONDS)


def _apply_lot_funpay_visibility(c: Optional[Cardinal], lot_key: str, lot_data: Dict) -> Tuple[bool, str]:
    if c is None or not getattr(c, "account", None):
        return False, "cardinal_unavailable"
    lot_id = _safe_int(lot_data.get("lot_id"))
    if lot_id is None:
        return False, "no_lot_id"

    reasons = [r for r in (lot_data.get("hide_reasons") or []) if r]
    should_be_active = len(reasons) == 0

    try:
        lot_fields = c.account.get_lot_fields(lot_id)
        try:
            lot_fields.active = should_be_active
        except Exception:
            pass
        if isinstance(getattr(lot_fields, "fields", None), dict):
            if should_be_active:
                lot_fields.fields["active"] = "on"
            else:
                lot_fields.fields["active"] = ""
        if hasattr(c.account, "save_lot"):
            c.account.save_lot(lot_fields)
        else:
            c.account.save_lot_fields(lot_fields)
        lot_data["is_hidden"] = not should_be_active
        logger.info(
            f"{LOGGER_PREFIX} STOREFRONT VISIBILITY: {lot_key} (lot_id={lot_id}) -> active={should_be_active}, reasons={reasons}"
        )
        return True, "OK"
    except Exception as ex:
        logger.warning(f"{LOGGER_PREFIX} STOREFRONT VISIBILITY ERROR: {lot_key} (lot_id={lot_id}): {ex}")
        return False, str(ex)


def _set_lot_hide_reason(
    c: Optional[Cardinal],
    cfg: Dict,
    lot_key: str,
    reason: str,
    should_hide: bool,
    save_after: bool = True,
    apply_visibility: bool = True,
) -> Tuple[bool, str]:
    lot_map = cfg.get("lot_mapping") or {}
    lot_data = lot_map.get(lot_key)
    if not isinstance(lot_data, dict):
        return False, "lot_not_found"

    _ensure_lot_defaults(lot_data)
    reasons: List[str] = list(lot_data.get("hide_reasons") or [])
    changed = False

    if should_hide and reason not in reasons:
        reasons.append(reason)
        changed = True
    elif not should_hide and reason in reasons:
        reasons = [r for r in reasons if r != reason]
        changed = True

    lot_data["hide_reasons"] = reasons

    if _safe_int(lot_data.get("lot_id")) is None:
        if save_after and changed:
            save_config(cfg)
        return False, "no_lot_id"

    if apply_visibility and (changed or bool(lot_data.get("is_hidden", False)) != (len(reasons) > 0)):
        ok, err = _apply_lot_funpay_visibility(c, lot_key, lot_data)
        if save_after and (changed or ok):
            save_config(cfg)
        return ok, err

    if save_after and changed:
        save_config(cfg)
    return True, "changed" if changed else "unchanged"


def _get_cached_lot_price_fp(c: Cardinal, lot_id: int, force_refresh: bool = False) -> float:
    now_ts = time.time()
    cached = LOT_FIELDS_PRICE_CACHE.get(int(lot_id))
    if not force_refresh and cached and (now_ts - float(cached.get("ts", 0))) < LOT_FIELDS_PRICE_CACHE_TTL:
        return float(cached.get("price", 0.0) or 0.0)
    try:
        lf = c.account.get_lot_fields(lot_id)
        price_val = float(getattr(lf, "price", 0) or (getattr(lf, "fields", {}) or {}).get("price", 0) or 0)
        LOT_FIELDS_PRICE_CACHE[int(lot_id)] = {"ts": now_ts, "price": price_val}
        return price_val
    except Exception:
        return float(cached.get("price", 0.0) or 0.0) if cached else 0.0


def _run_storefront_control_cycle(c: Optional[Cardinal], force_manual: bool = False) -> Dict[str, int]:
    summary = {"checked": 0, "hidden": 0, "shown": 0, "skipped_no_id": 0}
    if c is None or not getattr(c, "account", None):
        return summary

    cfg = load_config()
    chk_zero_margin = bool(cfg.get("auto_hide_zero_margin", False))
    chk_balance = bool(cfg.get("auto_hide_balance", False))
    chk_service = bool(cfg.get("auto_hide_service", False))
    chk_api_down = bool(cfg.get("auto_hide_api_down", False))

    lot_map = cfg.get("lot_mapping") or {}
    if not lot_map:
        return summary

    has_stale_auto_reasons = any(
        isinstance(ld, dict) and any(r in ("zero_margin", "balance", "service_down", "api_down") for r in (ld.get("hide_reasons") or []))
        for ld in lot_map.values()
    )
    if not force_manual and not (chk_zero_margin or chk_balance or chk_service or chk_api_down) and not has_stale_auto_reasons:
        return summary

    services_cfg = cfg.get("services") or {}
    panel_health: Dict[int, Dict[str, Any]] = {}
    now_ts = time.time()
    need_services_list = bool(chk_service or chk_balance or chk_zero_margin or force_manual)
    need_panel_check = bool(chk_zero_margin or chk_balance or chk_service or chk_api_down or force_manual)

    needed_panels = set()
    if need_panel_check:
        for _, ldata in lot_map.items():
            if not isinstance(ldata, dict) or _safe_int(ldata.get("lot_id")) is None:
                continue
            snum = _safe_int(ldata.get("service_number")) or 1
            needed_panels.add(snum)
            fb_snum_val = _safe_int(ldata.get("fallback_service_number"))
            if bool(cfg.get("fallback_enabled", False)) and fb_snum_val:
                needed_panels.add(fb_snum_val)

    for snum in needed_panels:
        srv_cfg = services_cfg.get(str(snum))
        if not isinstance(srv_cfg, dict):
            PANEL_API_DOWN_SINCE.setdefault(snum, now_ts)
            panel_health[snum] = {"ok": False, "balance": None, "currency": "RUB", "services": {}}
            continue

        bal_payload = _get_service_balance_payload(snum, srv_cfg, timeout=8)
        srv_ok, srv_map = False, None
        if need_services_list:
            srv_ok, srv_map_loaded, _ = _get_panel_services_map(snum, force_refresh=force_manual)
            srv_map = srv_map_loaded if srv_ok else None
        is_alive = bool(bal_payload.get("ok")) or bool(srv_ok)
        if is_alive:
            PANEL_API_DOWN_SINCE.pop(snum, None)
        else:
            PANEL_API_DOWN_SINCE.setdefault(snum, now_ts)

        panel_health[snum] = {
            "ok": is_alive,
            "balance": bal_payload.get("balance_value"),
            "currency": bal_payload.get("currency") or "RUB",
            "services": srv_map,
        }

    usd_rate = _get_usd_rub_rate(cfg)
    min_margin_pct = float(cfg.get("min_margin_percent", 0.0) or 0.0)
    config_changed = False

    for lot_key, lot_data in lot_map.items():
        if not isinstance(lot_data, dict):
            continue
        _ensure_lot_defaults(lot_data)
        lot_id = _safe_int(lot_data.get("lot_id"))
        if lot_id is None:
            summary["skipped_no_id"] += 1
            continue

        summary["checked"] += 1
        snum = _safe_int(lot_data.get("service_number")) or 1
        sid = _safe_int(lot_data.get("service_id"))
        lot_qty = max(1, _safe_int(lot_data.get("quantity")) or 1)
        pinfo = panel_health.get(snum) or {"ok": False, "balance": None, "currency": "RUB", "services": None}

        prev_reasons = list(lot_data.get("hide_reasons") or [])
        prev_is_hidden = bool(lot_data.get("is_hidden", False))

        # 1. Dead Man's Switch (API down > 150s)
        if chk_api_down:
            down_since = PANEL_API_DOWN_SINCE.get(snum)
            api_down_triggered = bool(down_since is not None and (now_ts - down_since) > 150.0)
            _set_lot_hide_reason(c, cfg, lot_key, "api_down", api_down_triggered, save_after=False, apply_visibility=False)
        else:
            _set_lot_hide_reason(c, cfg, lot_key, "api_down", False, save_after=False, apply_visibility=False)

        # 2. Service disappeared from action=services
        srv_item = None
        if isinstance(pinfo.get("services"), dict) and sid is not None:
            srv_item = pinfo["services"].get(sid)
        if chk_service:
            if isinstance(pinfo.get("services"), dict) and sid is not None:
                _set_lot_hide_reason(c, cfg, lot_key, "service_down", srv_item is None, save_after=False, apply_visibility=False)
        else:
            _set_lot_hide_reason(c, cfg, lot_key, "service_down", False, save_after=False, apply_visibility=False)

        # 3. Balance check vs max(service min, lot_qty) (considering fallback panel)
        if chk_balance:
            if srv_item is not None and pinfo.get("balance") is not None:
                srv_min = max(1, _safe_int(srv_item.get("min")) or 1)
                required_qty = max(srv_min, lot_qty)
                try:
                    rate_per_1k = float(str(srv_item.get("rate") or 0).replace(",", "."))
                except Exception:
                    rate_per_1k = 0.0
                min_cost = (required_qty / 1000.0) * rate_per_1k
                primary_has_funds = float(pinfo["balance"]) >= min_cost

                fallback_has_funds = False
                if not primary_has_funds and bool(cfg.get("fallback_enabled", False)):
                    fb_snum = _safe_int(lot_data.get("fallback_service_number"))
                    fb_sid = _safe_int(lot_data.get("fallback_service_id"))
                    if fb_snum and fb_sid and fb_snum in panel_health:
                        fb_info = panel_health[fb_snum]
                        fb_srvs = fb_info.get("services")
                        if isinstance(fb_srvs, dict) and fb_sid in fb_srvs and fb_info.get("balance") is not None:
                            fb_item = fb_srvs[fb_sid]
                            fb_min = max(1, _safe_int(fb_item.get("min")) or 1)
                            fb_req_qty = max(fb_min, lot_qty)
                            try:
                                fb_rate = float(str(fb_item.get("rate") or 0).replace(",", "."))
                            except Exception:
                                fb_rate = 0.0
                            fallback_has_funds = float(fb_info["balance"]) >= ((fb_req_qty / 1000.0) * fb_rate)

                _set_lot_hide_reason(c, cfg, lot_key, "balance", not (primary_has_funds or fallback_has_funds), save_after=False, apply_visibility=False)
        else:
            _set_lot_hide_reason(c, cfg, lot_key, "balance", False, save_after=False, apply_visibility=False)

        # 4. Zero/Low margin check
        if chk_zero_margin:
            if srv_item is not None:
                try:
                    rate_per_1k = float(str(srv_item.get("rate") or 0).replace(",", "."))
                except Exception:
                    rate_per_1k = 0.0
                panel_curr = str(pinfo.get("currency") or "RUB").upper().strip()
                cost_per_1k_rub = rate_per_1k * usd_rate if panel_curr == "USD" else rate_per_1k
                lot_price_fp = _get_cached_lot_price_fp(c, lot_id, force_refresh=force_manual)
                if lot_price_fp > 0 and cost_per_1k_rub > 0:
                    rev_per_1k_rub = (lot_price_fp / float(lot_qty)) * 1000.0
                    required_rev = cost_per_1k_rub * (1.0 + (min_margin_pct / 100.0))
                    _set_lot_hide_reason(c, cfg, lot_key, "zero_margin", rev_per_1k_rub < required_rev, save_after=False, apply_visibility=False)
        else:
            _set_lot_hide_reason(c, cfg, lot_key, "zero_margin", False, save_after=False, apply_visibility=False)

        new_reasons = list(lot_data.get("hide_reasons") or [])
        should_be_hidden = len(new_reasons) > 0
        if prev_reasons != new_reasons or prev_is_hidden != should_be_hidden:
            ok_vis, _ = _apply_lot_funpay_visibility(c, lot_key, lot_data)
            if prev_reasons != new_reasons or ok_vis:
                config_changed = True
            if ok_vis:
                if should_be_hidden and not prev_is_hidden:
                    summary["hidden"] += 1
                elif not should_be_hidden and prev_is_hidden:
                    summary["shown"] += 1

    if config_changed:
        save_config(cfg)

    return summary


def _start_storefront_monitor(c: Cardinal):
    logger.info(f"{LOGGER_PREFIX} Запуск фонового мониторинга витрины")
    while RUNNING:
        try:
            _run_storefront_control_cycle(c, force_manual=False)
        except Exception as ex:
            logger.error(f"{LOGGER_PREFIX} Ошибка в мониторинге витрины: {ex}")
        for _ in range(60):
            if not RUNNING:
                break
            time.sleep(1)


# =========================================================
# LOTS UI
# =========================================================

def _is_delete_confirm_grace_active(chat_id: Any) -> bool:
    try:
        return time.time() < float(DELETE_CONFIRM_GRACE_UNTIL.get(int(chat_id), 0) or 0)
    except Exception:
        return False


def _set_delete_confirm_grace(chat_id: Any, seconds: int = 30):
    try:
        DELETE_CONFIRM_GRACE_UNTIL[int(chat_id)] = time.time() + int(seconds or 30)
    except Exception:
        pass


def _truncate_button_text(value: Any, limit: int = 48) -> str:
    text_value = re.sub(r"\s+", " ", str(value or "Без названия")).strip() or "Без названия"
    if len(text_value) <= limit:
        return text_value
    return text_value[: max(1, limit - 1)].rstrip() + "…"


def _not_configured(value: Any) -> str:
    raw_value = str(value or "").strip()
    if not raw_value or raw_value.lower() in ("none", "null"):
        return "не настроена"
    return raw_value

def _set_lot_page_context(chat_id: int, page: int) -> int:
    page = max(0, int(page or 0))
    LOT_PAGE_CONTEXT[int(chat_id)] = page
    return page


def _get_lot_page_context(chat_id: int) -> int:
    return max(0, int(LOT_PAGE_CONTEXT.get(int(chat_id), 0) or 0))


def _clear_step_handler(chat_id: int):
    try:
        bot.clear_step_handler_by_chat_id(chat_id)
    except Exception:
        pass


def _clear_navigation_states(chat_id: int):
    _clear_lot_input_state(chat_id)
    _clear_ui_input_state(chat_id)
    LOT_CARD_CONTEXT.pop(int(chat_id), None)


def _set_lot_card_context(chat_id: int, lot_key: str, back_callback: str, back_label: str):
    LOT_CARD_CONTEXT[int(chat_id)] = {
        "lot_key": lot_key,
        "back_callback": back_callback,
        "back_label": back_label,
    }


def _get_lot_card_context(chat_id: int) -> Optional[Dict[str, Any]]:
    return LOT_CARD_CONTEXT.get(int(chat_id))


def _set_ui_input_state(
    chat_id: int,
    prompt_text: str,
    next_handler,
    *handler_args,
    back_target: str = "return_to_settings",
    cancel_target: Optional[str] = None,
):
    UI_INPUT_STATES[int(chat_id)] = {
        "prompt_text": prompt_text,
        "next_handler": next_handler,
        "handler_args": tuple(handler_args),
        "back_target": back_target,
        "cancel_target": cancel_target,
    }


def _get_ui_input_state(chat_id: int) -> Optional[Dict[str, Any]]:
    return UI_INPUT_STATES.get(int(chat_id))


def _clear_ui_input_state(chat_id: int):
    UI_INPUT_STATES.pop(int(chat_id), None)


def _build_ui_input_keyboard(chat_id: int) -> InlineKeyboardMarkup:
    state = _get_ui_input_state(chat_id) or {}
    back_target = state.get("back_target", "return_to_settings")
    cancel_target = state.get("cancel_target")

    kb_ = InlineKeyboardMarkup(row_width=2)
    if cancel_target and cancel_target != back_target:
        kb_.row(
            InlineKeyboardButton("◀️ Назад", callback_data="ui_input_back"),
            InlineKeyboardButton("✖️ Отмена", callback_data="ui_input_cancel"),
        )
    else:
        kb_.add(InlineKeyboardButton("◀️ Назад", callback_data="ui_input_back"))
    return kb_


def _open_lots_page(chat_id: int, message_id: int, page: int):
    page = max(0, int(page or 0))
    _set_lot_page_context(chat_id, page)
    _clear_step_handler(chat_id)
    _clear_navigation_states(chat_id)
    bot.edit_message_text(
        "Выберите лот:",
        chat_id,
        message_id,
        reply_markup=generate_lots_keyboard(page),
    )


def _dispatch_navigation_callback(call: types.CallbackQuery, target: str):
    target = str(target or "return_to_settings")
    if target.startswith("return_to_lots"):
        try:
            page = int(target.rsplit("_", 1)[1])
        except Exception:
            page = _get_lot_page_context(call.message.chat.id)
        _open_lots_page(call.message.chat.id, call.message.message_id, page)
        return

    if target == "return_to_settings":
        return_to_settings(call)
    elif target == "lot_settings":
        lot_settings(call)
    elif target == "api_settings":
        api_settings_menu(call)
    elif target.startswith("api_service_"):
        try:
            service_idx = int(target.split("_")[-1])
        except Exception:
            api_settings_menu(call)
            return
        _open_api_service_card(call.message.chat.id, service_idx, message_id=call.message.message_id)
    elif target == "edit_messages":
        edit_messages_menu(call)
    elif target == "manage_websites":
        manage_websites(call)
    elif target == "files_menu":
        files_menu(call)
    elif target == "misc_settings":
        misc_settings(call)
    elif target == "storefront_control_menu":
        storefront_control_menu(call)
    elif target == "links_menu":
        links_menu(call)
    elif target == "seller_notifications_settings":
        seller_notifications_settings(call)
    elif target == "add_new_lot":
        add_new_lot(call)
    elif target == "search_lot":
        search_lot_prompt(call)
    elif target == "search_results_back":
        search_results_back(call)
    else:
        return_to_settings(call)


def ui_input_back_callback(call: types.CallbackQuery):
    state = _get_ui_input_state(call.message.chat.id)
    _clear_step_handler(call.message.chat.id)
    _clear_ui_input_state(call.message.chat.id)
    _dispatch_navigation_callback(call, state.get("back_target") if state else "return_to_settings")


def ui_input_cancel_callback(call: types.CallbackQuery):
    state = _get_ui_input_state(call.message.chat.id)
    _clear_step_handler(call.message.chat.id)
    _clear_ui_input_state(call.message.chat.id)
    _dispatch_navigation_callback(
        call,
        state.get("cancel_target") if state and state.get("cancel_target") else (state.get("back_target") if state else "return_to_settings"),
    )


def _start_ui_input_flow(
    call: types.CallbackQuery,
    prompt_text: str,
    next_handler,
    *handler_args,
    back_target: str = "return_to_settings",
    cancel_target: Optional[str] = None,
):
    _clear_step_handler(call.message.chat.id)
    _clear_lot_input_state(call.message.chat.id)
    _set_ui_input_state(
        call.message.chat.id,
        prompt_text,
        next_handler,
        *handler_args,
        back_target=back_target,
        cancel_target=cancel_target,
    )
    msg_ = bot.edit_message_text(
        prompt_text,
        call.message.chat.id,
        call.message.message_id,
        reply_markup=_build_ui_input_keyboard(call.message.chat.id),
    )
    bot.register_next_step_handler(msg_, next_handler, *handler_args)


def _repeat_ui_input_flow(chat_id: int, error_text: str = ""):
    state = _get_ui_input_state(chat_id)
    if not state:
        return
    text_ = state["prompt_text"]
    if error_text:
        text_ = f"{error_text}\n\n{state['prompt_text']}"
    msg_ = bot.send_message(chat_id, text_, reply_markup=_build_ui_input_keyboard(chat_id))
    bot.register_next_step_handler(msg_, state["next_handler"], *state.get("handler_args", ()))


def _render_search_results(chat_id: int, search_term: str, message_id: Optional[int] = None):
    cfg = load_config()
    lot_map = cfg.get("lot_mapping", {})
    term = str(search_term or "").strip().lower()
    SEARCH_RESULT_CONTEXT[int(chat_id)] = {"term": term}

    found_lots = []
    for lot_key, lot_data in lot_map.items():
        lot_name = str(lot_data.get("name", "")).lower()
        service_id = str(lot_data.get("service_id", "")).lower()
        lot_key_l = str(lot_key or "").lower()
        if term and (term in lot_name or term in service_id or term in lot_key_l):
            found_lots.append((lot_key, lot_data))

    kb = InlineKeyboardMarkup(row_width=1)
    if found_lots:
        for lot_key, lot_data in found_lots:
            name_ = lot_data.get("name", "Без названия")
            sid_ = lot_data.get("service_id")
            qty_ = lot_data.get("quantity")
            snum_ = lot_data.get("service_number", 1)
            btn_text = f"{name_} [ID={sid_}, Q={qty_}, панель={snum_}]"
            kb.add(InlineKeyboardButton(btn_text, callback_data=f"edit_lot_search_{lot_key}"))
        kb.add(InlineKeyboardButton("🔍 Новый поиск", callback_data="search_lot"))
        kb.add(InlineKeyboardButton("◀️ Назад", callback_data="lot_settings"))
        text_ = f"🔍 Результаты поиска для '{term}':"
    else:
        kb.add(InlineKeyboardButton("🔍 Новый поиск", callback_data="search_lot"))
        kb.add(InlineKeyboardButton("◀️ Назад", callback_data="lot_settings"))
        text_ = f"❌ Лоты по запросу '{term}' не найдены."

    if message_id is not None:
        bot.edit_message_text(text_, chat_id, message_id, reply_markup=kb)
    else:
        bot.send_message(chat_id, text_, reply_markup=kb)


def search_results_back(call: types.CallbackQuery):
    ctx = SEARCH_RESULT_CONTEXT.get(int(call.message.chat.id))
    if not ctx or not ctx.get("term"):
        lot_settings(call)
        return
    _clear_step_handler(call.message.chat.id)
    _clear_lot_input_state(call.message.chat.id)
    _clear_ui_input_state(call.message.chat.id)
    _render_search_results(call.message.chat.id, ctx["term"], call.message.message_id)


def edit_lot_from_search(call: types.CallbackQuery):
    lot_key = call.data.split("edit_lot_search_", 1)[1]
    _clear_step_handler(call.message.chat.id)
    _clear_lot_input_state(call.message.chat.id)
    _clear_ui_input_state(call.message.chat.id)
    _show_lot_card(
        call.message.chat.id,
        lot_key,
        call.message.message_id,
        back_callback="search_results_back",
        back_label="◀️ Назад",
    )


def header_no_action_callback(call: types.CallbackQuery):
    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass


def _set_lot_input_state(chat_id: int, lot_key: str, mode: str, prompt_text: str, next_handler):
    card_ctx = _get_lot_card_context(chat_id) or {}
    LOT_INPUT_STATES[int(chat_id)] = {
        "mode": mode,
        "lot_key": lot_key,
        "from": "lot_card",
        "back_target": card_ctx.get("back_callback") or "lot_settings",
        "back_label": card_ctx.get("back_label") or "◀️ Назад",
        "page": _get_lot_page_context(chat_id),
        "prompt_text": prompt_text,
        "next_handler": next_handler,
    }


def _get_lot_input_state(chat_id: int) -> Optional[Dict[str, Any]]:
    return LOT_INPUT_STATES.get(int(chat_id))


def _clear_lot_input_state(chat_id: int):
    LOT_INPUT_STATES.pop(int(chat_id), None)


def _build_return_to_lots_callback(chat_id: int) -> str:
    return f"return_to_lots_{_get_lot_page_context(chat_id)}"


def _build_lot_input_keyboard() -> InlineKeyboardMarkup:
    kb_ = InlineKeyboardMarkup(row_width=1)
    kb_.add(InlineKeyboardButton("◀️ Назад", callback_data="lot_input_back"))
    return kb_


def _parse_funpay_lot_id_input(raw_text: Any) -> Optional[int]:
    val = str(raw_text or "").strip()
    if not val:
        return None
    if val.startswith("#"):
        val = val[1:].strip()
    if val.isdigit():
        return int(val)

    url_candidate = val
    if "://" not in url_candidate and not url_candidate.startswith("/"):
        if "." in url_candidate.split("/", 1)[0] or "?" in url_candidate:
            url_candidate = f"https://{url_candidate}"

    try:
        parsed = urlparse(url_candidate)
    except Exception:
        return None

    query_params = parse_qs(parsed.query or "")
    normalized_params = {str(k).lower(): v for k, v in query_params.items()}

    # Строгий приоритет: offer -> id (игнорируя node и любые другие параметры)
    for param_name in ("offer", "id"):
        for candidate in normalized_params.get(param_name, []):
            candidate_str = str(candidate or "").strip()
            if candidate_str.isdigit():
                return int(candidate_str)

    path_str = parsed.path or ""
    m_path = re.search(r"/lots/(?:offer|offerEdit)/(\d+)(?:/|$)", path_str, re.IGNORECASE)
    if m_path:
        return int(m_path.group(1))

    return None


def _show_lot_card(
    chat_id: int,
    lot_key: str,
    message_id: Optional[int] = None,
    back_callback: Optional[str] = None,
    back_label: Optional[str] = None,
):
    cfg = load_config()
    lot_map = cfg.get("lot_mapping", {})
    if lot_key not in lot_map:
        text_ = f"❌ Лот {lot_key} не найден."
        if message_id is not None:
            bot.edit_message_text(text_, chat_id, message_id)
        else:
            bot.send_message(chat_id, text_)
        return

    if not back_callback:
        back_callback = _build_return_to_lots_callback(chat_id)
    if not back_label:
        back_label = "◀️ К списку" if str(back_callback).startswith("return_to_lots") else "◀️ Назад"

    _set_lot_card_context(chat_id, lot_key, back_callback, back_label)

    ld_ = lot_map[lot_key]
    _ensure_lot_defaults(ld_)
    fallback_number = _not_configured(ld_.get("fallback_service_number"))
    fallback_id = _not_configured(ld_.get("fallback_service_id"))
    lot_id_val = _safe_int(ld_.get("lot_id"))
    lot_id_text = str(lot_id_val) if lot_id_val is not None else "не указан"

    link_mode = str(ld_.get("link_target_type") or "auto")
    link_mode_label = LINK_TARGET_LABELS.get(link_mode, LINK_TARGET_LABELS["auto"])

    bonus_enabled = bool(ld_.get("review_bonus_enabled", False))
    bonus_mode = str(ld_.get("review_bonus_mode") or "percent")
    bonus_val = ld_.get("review_bonus_value", 10.0)
    if bonus_enabled:
        bonus_desc = f"✅ ({bonus_val}% от кол-ва)" if bonus_mode == "percent" else f"✅ (+{int(float(bonus_val or 0))} ед.)"
    else:
        bonus_desc = "❌ выкл"

    reasons = [r for r in (ld_.get("hide_reasons") or []) if r]
    if reasons:
        reasons_human = ", ".join(HIDE_REASON_LABELS.get(r, r) for r in reasons)
        visibility_desc = f"🙈 Скрыт ({reasons_human})"
    else:
        visibility_desc = "👁 Активен на витрине"

    txt_ = "\n".join([
        f"<b>{html.escape(str(lot_key))}</b>",
        "",
        "<b>Название:</b>",
        html.escape(str(ld_.get("name") or "Без названия")),
        "",
        f"ID лота FunPay: <code>{html.escape(lot_id_text)}</code>",
        f"Витрина: {html.escape(visibility_desc)}",
        f"Номер панели: <code>{html.escape(str(ld_.get('service_number', 1)))}</code>",
        f"ID услуги: <code>{html.escape(str(ld_.get('service_id', '—')))}</code>",
        f"Кол-во: <code>{html.escape(str(ld_.get('quantity', '—')))}</code>",
        f"Формат ссылки: {html.escape(link_mode_label)}",
        f"Бонус за отзыв: {html.escape(bonus_desc)}",
        "",
        "━━━━━━━━━━━━━━",
        "<b>Резервная панель</b>",
        "",
        f"Номер панели: <code>{html.escape(fallback_number)}</code>",
        f"ID услуги: <code>{html.escape(fallback_id)}</code>",
    ]).strip()

    is_manually_hidden = "manual" in reasons
    manual_hide_btn_text = "👁 Показать лот на витрине" if is_manually_hidden else "🙈 Скрыть лот на витрине"

    kb_ = InlineKeyboardMarkup(row_width=1)
    card_buttons = [
        InlineKeyboardButton("Изменить название", callback_data=f"change_name_{lot_key}"),
        InlineKeyboardButton("Изменить ID услуги", callback_data=f"change_id_{lot_key}"),
        InlineKeyboardButton("Изменить количество", callback_data=f"change_quantity_{lot_key}"),
        InlineKeyboardButton("Изменить номер панели", callback_data=f"change_snum_{lot_key}"),
        InlineKeyboardButton(f"🔗 Формат ссылки: {link_mode_label}", callback_data=f"cycle_link_target_{lot_key}"),
        InlineKeyboardButton(f"🎁 Бонус за отзыв: {'✅' if bonus_enabled else '❌'}", callback_data=f"lot_bonus_menu_{lot_key}"),
        InlineKeyboardButton(manual_hide_btn_text, callback_data=f"toggle_lot_manual_hide_{lot_key}"),
        InlineKeyboardButton("🆔 Указать / изменить ID лота FunPay", callback_data=f"change_lot_id_{lot_key}"),
        InlineKeyboardButton("Изменить номер резервной панели", callback_data=f"change_fallback_snum_{lot_key}"),
        InlineKeyboardButton("Изменить ID резервной услуги", callback_data=f"change_fallback_id_{lot_key}"),
    ]
    kb_.add(*card_buttons)
    kb_.add(InlineKeyboardButton("❌ Удалить лот", callback_data=f"delete_one_lot_{lot_key}"))
    kb_.add(InlineKeyboardButton(back_label, callback_data=back_callback))

    if message_id is not None:
        bot.edit_message_text(txt_, chat_id, message_id, parse_mode="HTML", reply_markup=kb_)
    else:
        bot.send_message(chat_id, txt_, parse_mode="HTML", reply_markup=kb_)


def cycle_link_target_callback(call: types.CallbackQuery):
    lot_key = call.data.split("cycle_link_target_", 1)[1]
    cfg = load_config()
    lot_map = cfg.get("lot_mapping", {})
    if lot_key not in lot_map:
        bot.answer_callback_query(call.id, "Лот не найден")
        return
    ld_ = lot_map[lot_key]
    _ensure_lot_defaults(ld_)
    order_modes = ["auto", "post", "channel", "any"]
    cur = str(ld_.get("link_target_type") or "auto")
    next_mode = order_modes[(order_modes.index(cur) + 1) % len(order_modes)] if cur in order_modes else "auto"
    ld_["link_target_type"] = next_mode
    save_config(cfg)
    try:
        bot.answer_callback_query(call.id, LINK_TARGET_LABELS.get(next_mode, next_mode))
    except Exception:
        pass
    card_ctx = _get_lot_card_context(call.message.chat.id) or {}
    _show_lot_card(
        call.message.chat.id,
        lot_key,
        call.message.message_id,
        back_callback=card_ctx.get("back_callback"),
        back_label=card_ctx.get("back_label"),
    )


def _show_lot_bonus_menu(chat_id: int, lot_key: str, message_id: Optional[int] = None):
    cfg = load_config()
    lot_map = cfg.get("lot_mapping", {})
    if lot_key not in lot_map:
        bot.send_message(chat_id, f"❌ Лот {lot_key} не найден.")
        return
    ld_ = lot_map[lot_key]
    _ensure_lot_defaults(ld_)
    enabled = bool(ld_.get("review_bonus_enabled", False))
    mode = str(ld_.get("review_bonus_mode") or "percent")
    val = ld_.get("review_bonus_value", 10.0)
    mode_label = "📊 Процент от купленного количества (%)" if mode == "percent" else "🔢 Фиксированное количество единиц"
    val_str = f"{val}%" if mode == "percent" else f"{int(float(val or 0))} ед."

    txt_ = "\n".join([
        f"🎁 <b>Бонус за отзыв — {html.escape(str(lot_key))}</b>",
        "",
        f"Лот: {html.escape(str(ld_.get('name') or 'Без названия'))}",
        f"Статус: {'✅ Включён' if enabled else '❌ Выключен (по умолчанию)'}",
        f"Режим начисления: {mode_label}",
        f"Значение бонуса: <code>{html.escape(val_str)}</code>",
        "",
        "<i>Бонус начисляется автоматически 1 раз за заказ при положительном отзыве (4–5 звёзд) на завершённый заказ с проверкой лимита min на панели.</i>",
    ])
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton(f"Статус: {'✅ Включён' if enabled else '❌ Выключен'}", callback_data=f"toggle_lot_bonus_{lot_key}"))
    kb.add(InlineKeyboardButton(f"Режим: {'% от кол-ва' if mode == 'percent' else 'Фиксированное число'}", callback_data=f"toggle_lot_bonus_mode_{lot_key}"))
    kb.add(InlineKeyboardButton("✏️ Изменить значение бонуса", callback_data=f"change_lot_bonus_val_{lot_key}"))
    kb.add(InlineKeyboardButton("◀️ Назад к лоту", callback_data=f"edit_lot_{lot_key}"))

    if message_id is not None:
        bot.edit_message_text(txt_, chat_id, message_id, parse_mode="HTML", reply_markup=kb)
    else:
        bot.send_message(chat_id, txt_, parse_mode="HTML", reply_markup=kb)


def lot_bonus_menu_callback(call: types.CallbackQuery):
    lot_key = call.data.split("lot_bonus_menu_", 1)[1]
    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass
    _show_lot_bonus_menu(call.message.chat.id, lot_key, call.message.message_id)


def toggle_lot_bonus_callback(call: types.CallbackQuery):
    lot_key = call.data.split("toggle_lot_bonus_", 1)[1]
    cfg = load_config()
    lot_map = cfg.get("lot_mapping", {})
    if lot_key not in lot_map:
        bot.answer_callback_query(call.id, "Лот не найден")
        return
    ld_ = lot_map[lot_key]
    _ensure_lot_defaults(ld_)
    ld_["review_bonus_enabled"] = not bool(ld_.get("review_bonus_enabled", False))
    save_config(cfg)
    try:
        bot.answer_callback_query(call.id, "Включено" if ld_["review_bonus_enabled"] else "Выключено")
    except Exception:
        pass
    _show_lot_bonus_menu(call.message.chat.id, lot_key, call.message.message_id)


def toggle_lot_bonus_mode_callback(call: types.CallbackQuery):
    lot_key = call.data.split("toggle_lot_bonus_mode_", 1)[1]
    cfg = load_config()
    lot_map = cfg.get("lot_mapping", {})
    if lot_key not in lot_map:
        bot.answer_callback_query(call.id, "Лот не найден")
        return
    ld_ = lot_map[lot_key]
    _ensure_lot_defaults(ld_)
    cur_mode = str(ld_.get("review_bonus_mode") or "percent")
    ld_["review_bonus_mode"] = "fixed" if cur_mode == "percent" else "percent"
    save_config(cfg)
    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass
    _show_lot_bonus_menu(call.message.chat.id, lot_key, call.message.message_id)


def process_lot_bonus_value_change(message: types.Message, lot_key: str):
    raw_val = str(message.text or "").strip().replace(",", ".").rstrip("%").strip()
    try:
        new_val = float(raw_val)
        if new_val <= 0:
            raise ValueError
    except ValueError:
        _repeat_lot_edit_flow(message.chat.id, "❌ Ошибка: введите положительное число.")
        return

    cfg = load_config()
    lot_map = cfg.get("lot_mapping", {})
    if lot_key not in lot_map:
        _clear_lot_input_state(message.chat.id)
        bot.send_message(message.chat.id, f"❌ Лот {lot_key} не найден.")
        return

    ld_ = lot_map[lot_key]
    _ensure_lot_defaults(ld_)
    ld_["review_bonus_value"] = int(round(new_val)) if ld_.get("review_bonus_mode") == "fixed" else round(new_val, 2)
    save_config(cfg)
    _clear_lot_input_state(message.chat.id)
    bot.send_message(message.chat.id, f"✅ Значение бонуса для {lot_key} обновлено.")
    _show_lot_bonus_menu(message.chat.id, lot_key)


def change_lot_bonus_val_callback(call: types.CallbackQuery):
    lot_key = call.data.split("change_lot_bonus_val_", 1)[1]
    cfg = load_config()
    ld_ = (cfg.get("lot_mapping") or {}).get(lot_key) or {}
    mode = str(ld_.get("review_bonus_mode") or "percent")
    hint = "Введите процент бонуса (например, 10):" if mode == "percent" else "Введите фиксированное количество единиц бонуса (например, 50):"
    _start_lot_edit_flow(call, lot_key, "change_lot_bonus_val", hint, process_lot_bonus_value_change)


def process_lot_funpay_id_change(message: types.Message, lot_key: str):
    parsed_id = _parse_funpay_lot_id_input(message.text)
    if parsed_id is None:
        _repeat_lot_edit_flow(message.chat.id, "❌ Ошибка: отправьте числовой ID лота FunPay или ссылку на лот.")
        return

    cfg = load_config()
    lot_map = cfg.get("lot_mapping", {})
    if lot_key not in lot_map:
        _clear_lot_input_state(message.chat.id)
        bot.send_message(message.chat.id, f"❌ Лот {lot_key} не найден.")
        return

    lot_map[lot_key]["lot_id"] = int(parsed_id)
    save_config(cfg)
    _finish_lot_edit(message, lot_key, f"✅ ID лота FunPay для {lot_key} установлен: {parsed_id}.")


def change_lot_id_callback(call: types.CallbackQuery):
    lot_key = call.data.split("change_lot_id_", 1)[1]
    _start_lot_edit_flow(
        call,
        lot_key,
        "change_lot_id",
        f"Введите числовой ID лота FunPay (или ссылку на лот) для {lot_key}:",
        process_lot_funpay_id_change,
    )


def toggle_lot_manual_hide_callback(call: types.CallbackQuery):
    lot_key = call.data.split("toggle_lot_manual_hide_", 1)[1]
    cfg = load_config()
    lot_map = cfg.get("lot_mapping", {})
    if lot_key not in lot_map:
        bot.answer_callback_query(call.id, "Лот не найден")
        return
    ld_ = lot_map[lot_key]
    _ensure_lot_defaults(ld_)
    if _safe_int(ld_.get("lot_id")) is None:
        bot.answer_callback_query(call.id, "Сначала укажите ID лота FunPay")
        _start_lot_edit_flow(
            call,
            lot_key,
            "change_lot_id",
            f"Для управления видимостью на витрине сначала укажите ID лота FunPay (или ссылку) для {lot_key}:",
            process_lot_funpay_id_change,
        )
        return

    reasons = list(ld_.get("hide_reasons") or [])
    currently_manual_hidden = "manual" in reasons
    ok, err = _set_lot_hide_reason(cardinal_instance, cfg, lot_key, "manual", not currently_manual_hidden, save_after=True)
    if not ok:
        bot.answer_callback_query(call.id, f"Ошибка FunPay: {err[:60]}")
    else:
        bot.answer_callback_query(call.id, "Лот скрыт" if not currently_manual_hidden else "Ручное скрытие снято")

    card_ctx = _get_lot_card_context(call.message.chat.id) or {}
    _show_lot_card(
        call.message.chat.id,
        lot_key,
        call.message.message_id,
        back_callback=card_ctx.get("back_callback"),
        back_label=card_ctx.get("back_label"),
    )


def hide_all_bound_lots_callback(call: types.CallbackQuery):
    cfg = load_config()
    lot_map = cfg.get("lot_mapping", {})
    hidden_count = 0
    skipped_no_id = 0
    errors = 0

    for lot_key, ld_ in lot_map.items():
        if not isinstance(ld_, dict):
            continue
        _ensure_lot_defaults(ld_)
        if _safe_int(ld_.get("lot_id")) is None:
            skipped_no_id += 1
            continue
        ok, status = _set_lot_hide_reason(cardinal_instance, cfg, lot_key, "manual", True, save_after=False)
        if ok:
            hidden_count += 1
        else:
            errors += 1

    save_config(cfg)
    try:
        bot.answer_callback_query(call.id, f"Скрыто: {hidden_count}, без ID: {skipped_no_id}")
    except Exception:
        pass
    lot_settings(call)


def show_all_bound_lots_callback(call: types.CallbackQuery):
    cfg = load_config()
    lot_map = cfg.get("lot_mapping", {})
    shown_count = 0
    kept_hidden_auto = 0
    skipped_no_id = 0

    for lot_key, ld_ in lot_map.items():
        if not isinstance(ld_, dict):
            continue
        _ensure_lot_defaults(ld_)
        if _safe_int(ld_.get("lot_id")) is None:
            skipped_no_id += 1
            continue
        _set_lot_hide_reason(cardinal_instance, cfg, lot_key, "manual", False, save_after=False)
        if len(ld_.get("hide_reasons") or []) == 0:
            shown_count += 1
        else:
            kept_hidden_auto += 1

    save_config(cfg)
    try:
        bot.answer_callback_query(call.id, f"Включено: {shown_count}, осталось скрыто по авто-причинам: {kept_hidden_auto}")
    except Exception:
        pass
    lot_settings(call)



def _start_lot_edit_flow(call: types.CallbackQuery, lot_key: str, mode: str, prompt_text: str, next_handler):
    _clear_step_handler(call.message.chat.id)
    _clear_ui_input_state(call.message.chat.id)
    _set_lot_input_state(call.message.chat.id, lot_key, mode, prompt_text, next_handler)
    msg_ = bot.edit_message_text(
        prompt_text,
        call.message.chat.id,
        call.message.message_id,
        reply_markup=_build_lot_input_keyboard(),
    )
    bot.register_next_step_handler(msg_, next_handler, lot_key)


def lot_input_back_callback(call: types.CallbackQuery):
    state = _get_lot_input_state(call.message.chat.id)
    _clear_step_handler(call.message.chat.id)
    _clear_lot_input_state(call.message.chat.id)
    if state and state.get("lot_key"):
        _show_lot_card(
            call.message.chat.id,
            state["lot_key"],
            call.message.message_id,
            back_callback=state.get("back_target"),
            back_label=state.get("back_label"),
        )
    else:
        lot_settings(call)


def lot_input_cancel_callback(call: types.CallbackQuery):
    lot_input_back_callback(call)


def generate_lots_keyboard(page: int = 0) -> InlineKeyboardMarkup:
    cfg = load_config()
    lot_map = cfg.get("lot_mapping", {})
    items = list(lot_map.items())

    per_page = 10
    total_pages = max(1, ((len(items) - 1) // per_page) + 1) if items else 1
    page = max(0, min(int(page or 0), total_pages - 1))

    start_ = page * per_page
    end_ = start_ + per_page
    chunk = items[start_:end_]

    kb_ = InlineKeyboardMarkup(row_width=1)
    for lot_key, lot_data in chunk:
        name_ = lot_data.get("name", "Без названия")
        btn_text = _truncate_button_text(name_)
        cd_ = f"edit_lot_{lot_key}"
        kb_.add(InlineKeyboardButton(btn_text, callback_data=cd_))

    nav_buttons = []
    if page > 0:
        nav_buttons.append(InlineKeyboardButton("⬅️", callback_data=f"prev_page_{page-1}"))
    if end_ < len(items):
        nav_buttons.append(InlineKeyboardButton("➡️", callback_data=f"next_page_{page+1}"))
    if nav_buttons:
        kb_.row(*nav_buttons)

    kb_.add(InlineKeyboardButton("◀️ Назад", callback_data="return_to_settings"))
    return kb_


def edit_lot(call: types.CallbackQuery, lot_key: str):
    _clear_lot_input_state(call.message.chat.id)
    _show_lot_card(call.message.chat.id, lot_key, call.message.message_id)


def delete_one_lot(call: types.CallbackQuery, lot_key: str):
    cfg = load_config()
    lot_map = cfg.get("lot_mapping", {})
    if lot_key in lot_map:
        del lot_map[lot_key]
        cfg["lot_mapping"] = lot_map
        reindex_lots(cfg)
        total_lots = len(cfg.get("lot_mapping", {}))
        max_page = max(0, ((total_lots - 1) // 10)) if total_lots else 0
        page_ = min(_get_lot_page_context(call.message.chat.id), max_page)
        _set_lot_page_context(call.message.chat.id, page_)
        bot.edit_message_text(
            f"✅ Лот {lot_key} удалён и лоты переиндексированы.",
            call.message.chat.id,
            call.message.message_id,
            reply_markup=generate_lots_keyboard(page_),
        )
    else:
        bot.edit_message_text(f"❌ Лот {lot_key} не найден.", call.message.chat.id, call.message.message_id)


def delete_all_lots_func(call: types.CallbackQuery):
    cfg = load_config()
    cfg["lot_mapping"] = {}
    save_config(cfg)
    _set_lot_page_context(call.message.chat.id, 0)
    bot.edit_message_text(
        "✅ Все лоты успешно удалены. Настройки сохранены.",
        call.message.chat.id,
        call.message.message_id,
    )


def _finish_lot_edit(message: types.Message, lot_key: str, success_text: str):
    state = _get_lot_input_state(message.chat.id) or {}
    _clear_lot_input_state(message.chat.id)
    bot.send_message(message.chat.id, success_text)
    _show_lot_card(
        message.chat.id,
        lot_key,
        back_callback=state.get("back_target"),
        back_label=state.get("back_label"),
    )


def _repeat_lot_edit_flow(chat_id: int, error_text: str = ""):
    state = _get_lot_input_state(chat_id)
    if not state:
        return
    text_ = state["prompt_text"]
    if error_text:
        text_ = f"{error_text}\n\n{state['prompt_text']}"
    msg_ = bot.send_message(chat_id, text_, reply_markup=_build_lot_input_keyboard())
    bot.register_next_step_handler(msg_, state["next_handler"], state["lot_key"])


def process_name_change(message: types.Message, lot_key: str):
    new_name = (message.text or "").strip()
    if not new_name:
        _repeat_lot_edit_flow(message.chat.id, "❌ Ошибка: Название не может быть пустым.")
        return
    cfg = load_config()
    lot_map = cfg.get("lot_mapping", {})
    if lot_key not in lot_map:
        _clear_lot_input_state(message.chat.id)
        bot.send_message(message.chat.id, f"❌ Лот {lot_key} не найден.")
        return
    lot_map[lot_key]["name"] = new_name
    cfg["lot_mapping"] = lot_map
    save_config(cfg)
    _finish_lot_edit(message, lot_key, f"✅ Название лота {lot_key} изменено на {new_name}.")


def process_id_change(message: types.Message, lot_key: str):
    try:
        new_id = int((message.text or "").strip())
    except ValueError:
        _repeat_lot_edit_flow(message.chat.id, "❌ Ошибка: ID услуги должно быть числом.")
        return
    cfg = load_config()
    lot_map = cfg.get("lot_mapping", {})
    if lot_key not in lot_map:
        _clear_lot_input_state(message.chat.id)
        bot.send_message(message.chat.id, f"❌ Лот {lot_key} не найден.")
        return
    lot_map[lot_key]["service_id"] = new_id
    cfg["lot_mapping"] = lot_map
    save_config(cfg)
    _finish_lot_edit(message, lot_key, f"✅ ID услуги для {lot_key} изменён на {new_id}.")


def process_quantity_change(message: types.Message, lot_key: str):
    try:
        new_q = int((message.text or "").strip())
    except ValueError:
        _repeat_lot_edit_flow(message.chat.id, "❌ Ошибка: Количество должно быть числом.")
        return
    cfg = load_config()
    lot_map = cfg.get("lot_mapping", {})
    if lot_key not in lot_map:
        _clear_lot_input_state(message.chat.id)
        bot.send_message(message.chat.id, f"❌ Лот {lot_key} не найден.")
        return
    lot_map[lot_key]["quantity"] = new_q
    cfg["lot_mapping"] = lot_map
    save_config(cfg)
    _finish_lot_edit(message, lot_key, f"✅ Количество для {lot_key} изменено на {new_q}.")


def process_service_num_change(message: types.Message, lot_key: str):
    try:
        new_snum = int((message.text or "").strip())
    except ValueError:
        _repeat_lot_edit_flow(message.chat.id, "❌ Ошибка: Введите номер сервиса (число).")
        return

    cfg = load_config()
    if str(new_snum) not in cfg.get("services", {}):
        _repeat_lot_edit_flow(message.chat.id, f"❌ Ошибка: панель #{new_snum} не существует.")
        return

    lot_map = cfg.get("lot_mapping", {})
    if lot_key not in lot_map:
        _clear_lot_input_state(message.chat.id)
        bot.send_message(message.chat.id, f"❌ Лот {lot_key} не найден.")
        return

    lot_map[lot_key]["service_number"] = new_snum
    cfg["lot_mapping"] = lot_map
    save_config(cfg)
    _finish_lot_edit(message, lot_key, f"✅ Номер сервиса для {lot_key} изменён на {new_snum}.")


def process_new_lot_id_step(message: types.Message):
    lot_id = _parse_funpay_lot_id_input(message.text)
    if lot_id is None:
        _repeat_ui_input_flow(message.chat.id, "❌ Ошибка: введите числовой ID лота FunPay или ссылку на лот.")
        return

    cfg = load_config()
    lot_map = cfg.get("lot_mapping", {})
    for existing_key, existing_data in lot_map.items():
        if isinstance(existing_data, dict) and _safe_int(existing_data.get("lot_id")) == int(lot_id):
            existing_name = str(existing_data.get("name") or "Без названия")
            _repeat_ui_input_flow(
                message.chat.id,
                f"⚠️ Лот с ID FunPay {lot_id} уже привязан к {existing_key} ({existing_name}).",
            )
            return

    try:
        lot_fields = cardinal_instance.account.get_lot_fields(lot_id)
        fields = lot_fields.fields or {}
        name = (
            str(fields.get("fields[summary][ru]") or "").strip()
            or str(fields.get("fields[summary][en]") or "").strip()
            or "Без названия"
        )
    except Exception as e:
        _repeat_ui_input_flow(message.chat.id, f"❌ Не удалось получить данные лота: {e}")
        return

    cfg = load_config()
    lot_map = cfg.get("lot_mapping", {})
    for existing_key, existing_data in lot_map.items():
        if isinstance(existing_data, dict) and _safe_int(existing_data.get("lot_id")) == int(lot_id):
            existing_name = str(existing_data.get("name") or "Без названия")
            _repeat_ui_input_flow(
                message.chat.id,
                f"⚠️ Лот с ID FunPay {lot_id} уже привязан к {existing_key} ({existing_name}).",
            )
            return

    lot_indices = []
    for lot_key in lot_map.keys():
        if str(lot_key).startswith("lot_"):
            try:
                lot_indices.append(int(str(lot_key).split("_", 1)[1]))
            except Exception:
                continue
    new_lot_key = f"lot_{max(lot_indices, default=0) + 1}"

    lot_map[new_lot_key] = {
        "lot_id": int(lot_id),
        "name": name,
        "service_id": 1,
        "quantity": 1,
        "service_number": 1,
        "fallback_service_number": None,
        "fallback_service_id": None,
        "link_target_type": "auto",
        "review_bonus_enabled": False,
        "review_bonus_mode": "percent",
        "review_bonus_value": 10.0,
        "hide_reasons": [],
    }

    cfg["lot_mapping"] = lot_map
    save_config(cfg)
    _clear_ui_input_state(message.chat.id)

    page_ = max(0, ((len(lot_map) - 1) // 10))
    _set_lot_page_context(message.chat.id, page_)
    bot.send_message(message.chat.id, f"✅ Добавлен новый лот {new_lot_key} (ID FunPay: {lot_id}) с названием: {name}")
    _show_lot_card(
        message.chat.id,
        new_lot_key,
        back_callback=f"return_to_lots_{page_}",
        back_label="◀️ К списку",
    )


def process_fallback_snum_change(message: types.Message, lot_key: str):
    try:
        new_snum = int((message.text or "").strip())
    except ValueError:
        _repeat_lot_edit_flow(message.chat.id, "❌ Ошибка: введите номер резервной панели числом.")
        return

    cfg = load_config()
    if str(new_snum) not in cfg.get("services", {}):
        _repeat_lot_edit_flow(message.chat.id, f"❌ Ошибка: панель #{new_snum} не существует.")
        return

    lot_map = cfg.get("lot_mapping", {})
    if lot_key not in lot_map:
        _clear_lot_input_state(message.chat.id)
        bot.send_message(message.chat.id, f"❌ Лот {lot_key} не найден.")
        return

    lot_map[lot_key]["fallback_service_number"] = new_snum
    cfg["lot_mapping"] = lot_map
    save_config(cfg)
    _finish_lot_edit(message, lot_key, f"✅ Номер резервной панели для {lot_key} изменён на {new_snum}.")


def process_fallback_id_change(message: types.Message, lot_key: str):
    try:
        new_id = int((message.text or "").strip())
    except ValueError:
        _repeat_lot_edit_flow(message.chat.id, "❌ Ошибка: ID резервной услуги должен быть числом.")
        return

    cfg = load_config()
    lot_map = cfg.get("lot_mapping", {})
    if lot_key not in lot_map:
        _clear_lot_input_state(message.chat.id)
        bot.send_message(message.chat.id, f"❌ Лот {lot_key} не найден.")
        return

    lot_map[lot_key]["fallback_service_id"] = new_id
    cfg["lot_mapping"] = lot_map
    save_config(cfg)
    _finish_lot_edit(message, lot_key, f"✅ ID резервной услуги для {lot_key} изменён на {new_id}.")


def lot_settings(call: types.CallbackQuery):
    _clear_step_handler(call.message.chat.id)
    _clear_navigation_states(call.message.chat.id)
    SEARCH_RESULT_CONTEXT.pop(int(call.message.chat.id), None)

    cfg = load_config()
    lot_map = cfg.get("lot_mapping", {}) or {}
    bound_count = sum(1 for ld in lot_map.values() if isinstance(ld, dict) and _safe_int(ld.get("lot_id")) is not None)
    hidden_count = sum(1 for ld in lot_map.values() if isinstance(ld, dict) and len(ld.get("hide_reasons") or []) > 0)

    txt_ = (
        "🛍️ <b>Управление лотами</b>\n\n"
        f"Всего лотов: <code>{len(lot_map)}</code>\n"
        f"Привязано по ID FunPay: <code>{bound_count}</code>\n"
        f"Скрыто на витрине: <code>{hidden_count}</code>"
    )

    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton("🔍 Поиск лота", callback_data="search_lot"))
    kb.add(InlineKeyboardButton("📋 Список лотов", callback_data="show_lots_list"))
    kb.add(InlineKeyboardButton("🙈 Скрыть все привязанные лоты", callback_data="hide_all_bound_lots"))
    kb.add(InlineKeyboardButton("👁 Включить все привязанные лоты", callback_data="show_all_bound_lots"))
    kb.add(InlineKeyboardButton("◀️ Назад", callback_data="return_to_settings"))
    bot.edit_message_text(txt_, call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=kb)


def show_lots_list(call: types.CallbackQuery):
    SEARCH_RESULT_CONTEXT.pop(int(call.message.chat.id), None)
    _open_lots_page(call.message.chat.id, call.message.message_id, 0)


def search_lot_prompt(call: types.CallbackQuery):
    _start_ui_input_flow(
        call,
        "Введите название или часть названия лота для поиска:",
        process_lot_search,
        back_target="lot_settings",
    )


def process_lot_search(message: types.Message):
    search_term = (message.text or "").strip()
    if not search_term:
        _repeat_ui_input_flow(message.chat.id, "❌ Поисковый запрос не может быть пустым.")
        return

    _clear_ui_input_state(message.chat.id)
    _render_search_results(message.chat.id, search_term)


def edit_lot_callback(call: types.CallbackQuery):
    lot_key = call.data.split("_", 2)[2]
    edit_lot(call, lot_key)


def page_navigation(call: types.CallbackQuery):
    try:
        page_ = int(call.data.split("_")[-1])
    except ValueError:
        page_ = 0
    _open_lots_page(call.message.chat.id, call.message.message_id, page_)


def return_to_lots(call: types.CallbackQuery):
    try:
        page_ = int(call.data.rsplit("_", 1)[1]) if call.data.startswith("return_to_lots_") else _get_lot_page_context(call.message.chat.id)
    except ValueError:
        page_ = _get_lot_page_context(call.message.chat.id)
    _open_lots_page(call.message.chat.id, call.message.message_id, page_)


def change_name(call: types.CallbackQuery):
    lot_key = call.data.split("_", 2)[2]
    _start_lot_edit_flow(call, lot_key, "change_name", f"Введите новое название для {lot_key}:", process_name_change)


def change_id(call: types.CallbackQuery):
    lot_key = call.data.split("_", 2)[2]
    _start_lot_edit_flow(call, lot_key, "change_id", f"Введите новый ID услуги для {lot_key}:", process_id_change)


def change_quantity(call: types.CallbackQuery):
    lot_key = call.data.split("_", 2)[2]
    _start_lot_edit_flow(call, lot_key, "change_quantity", f"Введите новое количество для {lot_key}:", process_quantity_change)


def change_snum(call: types.CallbackQuery):
    lot_key = call.data.split("_", 2)[2]
    _start_lot_edit_flow(call, lot_key, "change_snum", f"Введите номер панели для {lot_key}:", process_service_num_change)


def delete_one_lot_callback(call: types.CallbackQuery):
    lot_key = call.data.split("_", 3)[3]
    if _is_delete_confirm_grace_active(call.message.chat.id):
        delete_one_lot(call, lot_key)
        return
    cfg = load_config()
    lot_map = cfg.get("lot_mapping", {}) or {}
    lot_data = lot_map.get(lot_key) or {}
    lot_title = str(lot_data.get("name") or lot_key)
    kb_ = InlineKeyboardMarkup(row_width=1)
    kb_.add(InlineKeyboardButton("✅ Удалить", callback_data=f"confirm_delete_one_lot_{lot_key}"))
    kb_.add(InlineKeyboardButton("◀️ Назад", callback_data=f"edit_lot_{lot_key}"))
    txt_ = f"""⚠️ <b>Удалить лот?</b>

Лот:
{html.escape(lot_title)}

Будет удалена только связка AutoSMM.
FunPay-лот на сайте не удаляется.

После подтверждения следующие удаления в течение 30 секунд будут выполняться без повторного подтверждения."""
    bot.edit_message_text(txt_, call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=kb_)


def confirm_delete_one_lot_callback(call: types.CallbackQuery):
    lot_key = call.data.split("confirm_delete_one_lot_", 1)[1]
    _set_delete_confirm_grace(call.message.chat.id, 30)
    delete_one_lot(call, lot_key)


def add_new_lot(call: types.CallbackQuery):
    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass
    _start_ui_input_flow(
        call,
        "Введите ID лота FunPay или ссылку на лот для добавления:",
        process_new_lot_id_step,
        back_target="return_to_settings",
    )


def update_lot_ids(call: types.CallbackQuery):
    cfg = load_config()
    reindex_lots(cfg)
    bot.answer_callback_query(call.id)
    misc_settings(call)



# =========================================================
# BACKUP HELPERS
# =========================================================

def _parse_autosmm_dt(value: Any) -> Optional[datetime]:
    raw_value = str(value or "").strip()
    if not raw_value:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f"):
        try:
            return datetime.strptime(raw_value, fmt)
        except Exception:
            continue
    try:
        return datetime.fromisoformat(raw_value)
    except Exception:
        return None


def _save_autosmm_state(state: Dict) -> None:
    _safe_write_json(AUTOSMM_STATE_PATH, state if isinstance(state, dict) else {})


def _backup_default_for_file(file_name: str):
    default_value = AUTOSMM_BACKUP_DEFAULTS.get(file_name, {})
    if isinstance(default_value, (dict, list)):
        return json.loads(json.dumps(default_value, ensure_ascii=False))
    return default_value


def _read_backup_file_payload(file_name: str, path: str):
    if not os.path.exists(path):
        return _backup_default_for_file(file_name)
    return _safe_load_json(path, _backup_default_for_file(file_name))


def _build_full_backup_payload(reason: str = "manual_export") -> Dict[str, Any]:
    return {
        "autosmm_backup_version": AUTOSMM_BACKUP_VERSION,
        "plugin": {
            "name": NAME,
            "version": VERSION,
            "created_at": _now_str(),
            "reason": reason,
        },
        "files": {
            file_name: _read_backup_file_payload(file_name, file_path)
            for file_name, file_path in AUTOSMM_BACKUP_FILE_MAP.items()
        },
    }


def _backup_filename(prefix: str = "autosmm_backup") -> str:
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    return f"{prefix}_{VERSION}_{stamp}.json"


def _create_full_backup(reason: str = "manual_export") -> Optional[str]:
    try:
        os.makedirs(AUTOSMM_BACKUPS_DIR, exist_ok=True)
        prefix = "autosmm_emergency_backup" if str(reason or "").startswith("before_") else "autosmm_backup"
        backup_path = os.path.join(AUTOSMM_BACKUPS_DIR, _backup_filename(prefix))
        payload = _build_full_backup_payload(reason=reason)
        _safe_write_json(backup_path, payload)
        return backup_path
    except Exception as ex:
        logger.error(f"Не удалось создать полный бэкап AutoSMM: {ex}")
        return None


def _clear_autosmm_memory_contexts():
    try:
        waiting_for_link.clear()
        BUYER_ORDER_SELECTION.clear()
        LOT_INPUT_STATES.clear()
        LOT_CARD_CONTEXT.clear()
        UI_INPUT_STATES.clear()
        SEARCH_RESULT_CONTEXT.clear()
        ANALYTICS_VIEW_MODES.clear()
        waiting_for_lots_upload.clear()
        waiting_for_backup_restore_upload.clear()
    except Exception:
        logger.exception("Не удалось полностью очистить in-memory состояния AutoSMM")


def _validate_backup_wrapper(payload: Any) -> Tuple[bool, str]:
    if not isinstance(payload, dict):
        return False, "Файл не похож на полный бэкап AutoSMM."
    if payload.get("autosmm_backup_version") != AUTOSMM_BACKUP_VERSION:
        return False, "Неподдерживаемая версия бэкапа AutoSMM."
    files = payload.get("files")
    if not isinstance(files, dict):
        return False, "В бэкапе нет раздела files."
    unknown_files = sorted(set(files.keys()) - set(AUTOSMM_BACKUP_FILE_MAP.keys()))
    if unknown_files:
        return False, "Бэкап содержит неизвестные файлы. Восстановление отменено."
    return True, "OK"


def _restore_backup_wrapper(payload: Dict[str, Any]) -> Tuple[bool, str]:
    ok, error = _validate_backup_wrapper(payload)
    if not ok:
        return False, error
    emergency_backup = _create_full_backup(reason="before_restore")
    if not emergency_backup:
        return False, "Не удалось создать аварийный бэкап. Восстановление отменено."
    files = payload.get("files") or {}
    try:
        for file_name, file_path in AUTOSMM_BACKUP_FILE_MAP.items():
            value = files.get(file_name, _backup_default_for_file(file_name))
            os.makedirs(os.path.dirname(file_path), exist_ok=True)
            _safe_write_json(file_path, value)
        _clear_autosmm_memory_contexts()
        try:
            load_config()
        except Exception:
            pass
        return True, "✅ Бэкап AutoSMM восстановлен.\n\nРекомендуется перезапустить Cardinal, чтобы все состояния точно перечитались."
    except Exception as ex:
        logger.error(f"Ошибка восстановления бэкапа AutoSMM: {ex}")
        return False, f"❌ Не удалось восстановить бэкап: {ex}"

# =========================================================
# SETTINGS UI
# =========================================================

def add_website(message: types.Message, new_site: str):
    normalized_site = _normalize_allowed_domain(new_site)
    if not normalized_site or not _is_plausible_allowed_domain(normalized_site):
        bot.send_message(message.chat.id, "❌ Не удалось определить корректный домен сайта.")
        return
    valid_links = load_valid_links()
    if normalized_site not in valid_links:
        valid_links.append(normalized_site)
        save_valid_links(valid_links)
        bot.send_message(message.chat.id, f"✅ Сайт {normalized_site} успешно добавлен в список.")
    else:
        bot.send_message(message.chat.id, f"❌ Сайт {normalized_site} уже есть в списке.")


def remove_website(message: types.Message, site_to_remove: str):
    normalized_site = _normalize_allowed_domain(site_to_remove)
    valid_links = load_valid_links()
    if normalized_site in valid_links:
        valid_links.remove(normalized_site)
        save_valid_links(valid_links)
        bot.send_message(message.chat.id, f"✅ Сайт {normalized_site} успешно удалён из списка.")
    else:
        bot.send_message(message.chat.id, f"❌ Сайт {normalized_site or site_to_remove} не найден в списке.")


def _send_or_edit_text(chat_id: int, text_value: str, kb: InlineKeyboardMarkup, message_id: Optional[int] = None):
    text_value = clean_tg_text(text_value)
    if message_id is None:
        bot.send_message(chat_id, text_value, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
        return
    try:
        bot.edit_message_text(text_value, chat_id, message_id, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
    except Exception as ex:
        if "message is not modified" in str(ex).lower():
            return
        bot.send_message(chat_id, text_value, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)


def _open_main_settings_menu(chat_id: int, message_id: Optional[int] = None):
    cfg = load_config()
    txt_, kb = build_main_menu_text_and_kb(cfg)
    _send_or_edit_text(chat_id, txt_, kb, message_id=message_id)


def _should_show_old_files_warning(ignore_cooldown: bool = False) -> bool:
    old_files = find_old_autosmm_files()
    if not old_files:
        return False
    if ignore_cooldown:
        return True
    cfg = load_config()
    return not is_old_files_cleanup_cooldown_active(cfg)


def build_old_files_warning_text_and_kb() -> Tuple[str, InlineKeyboardMarkup]:
    txt_ = """
⚠️ <b>Обнаружены старые файлы AutoSMM</b>

В папке плагина найдены устаревшие файлы AutoSMM.
Они могут вызывать конфликты, дубли обработчиков и загрузку старой версии плагина.

Рекомендуется удалить их перед использованием текущей версии.

Если хотите вернуться к этому позже, очистка будет доступна в разделе:
📁 Файлы и бэкап
    """.strip()

    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(
        InlineKeyboardButton("🗑 Удалить старые файлы", callback_data="cleanup_old_files_prompt"),
        InlineKeyboardButton("🕒 Напомнить позже", callback_data="cleanup_old_files_later"),
    )
    return txt_, kb


def build_old_files_confirm_text_and_kb() -> Tuple[str, InlineKeyboardMarkup]:
    txt_ = """
⚠️ <b>Очистка старых файлов AutoSMM</b>

Будут удалены только старые файлы плагина AutoSMM из папки plugins.

Текущая сборка затронута не будет.
    """.strip()

    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(
        InlineKeyboardButton("✅ Удалить старые файлы", callback_data="cleanup_old_files_confirm"),
        InlineKeyboardButton("◀️ Назад", callback_data="autosmm_cleanup_menu"),
    )
    return txt_, kb

def build_old_files_removed_text_and_kb() -> Tuple[str, InlineKeyboardMarkup]:
    txt_ = """
✅ <b>Старые файлы AutoSMM удалены</b>

Устаревшие файлы очищены.
Теперь используется только текущая версия плагина.
    """.strip()

    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton("◀️ Назад", callback_data="autosmm_cleanup_menu"))
    return txt_, kb


def build_old_files_not_found_text_and_kb() -> Tuple[str, InlineKeyboardMarkup]:
    txt_ = """
✅ <b>Старые файлы AutoSMM не найдены</b>

В папке текущего плагина не обнаружено устаревших файлов AutoSMM.
    """.strip()

    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton("◀️ Назад", callback_data="files_menu"))
    return txt_, kb


def open_old_files_warning_screen(chat_id: int, message_id: Optional[int] = None, ignore_cooldown: bool = False):
    if not _should_show_old_files_warning(ignore_cooldown=ignore_cooldown):
        if ignore_cooldown and not find_old_autosmm_files():
            txt_, kb = build_old_files_not_found_text_and_kb()
            _send_or_edit_text(chat_id, txt_, kb, message_id=message_id)
            return
        _open_main_settings_menu(chat_id, message_id=message_id)
        return

    txt_, kb = build_old_files_warning_text_and_kb()
    _send_or_edit_text(chat_id, txt_, kb, message_id=message_id)


def _format_currency_for_main_menu(currency: str) -> str:
    currency_upper = str(currency or "").upper()
    if currency_upper == "RUB":
        return "₽"
    return currency_upper or ""


def _get_total_panel_balance_text(cfg: Dict) -> str:
    global _PANEL_BALANCE_CACHE

    now_ts = time.time()
    if now_ts - float(_PANEL_BALANCE_CACHE.get("timestamp", 0.0) or 0.0) < PANEL_BALANCE_CACHE_TTL_SECONDS:
        return str(_PANEL_BALANCE_CACHE.get("text", "недоступно"))

    services_cfg = cfg.get("services", {}) or {}
    if not services_cfg:
        _PANEL_BALANCE_CACHE = {"timestamp": now_ts, "text": "недоступно"}
        return "недоступно"

    totals_by_currency: Dict[str, float] = {}
    successful_services = 0
    failed_services = 0

    for srv_num, srv_data in services_cfg.items():
        api_url = str((srv_data or {}).get("api_url", "") or "").strip()
        api_key = str((srv_data or {}).get("api_key", "") or "").strip()
        try:
            service_number = int(srv_num)
        except Exception:
            service_number = 0

        invalid_key_payload = _validate_api_key_for_action(service_number, "balance", api_key)
        if invalid_key_payload or not api_url:
            failed_services += 1
            continue

        try:
            rr = requests.get(api_url, params={"action": "balance", "key": api_key}, timeout=6)
            rr.raise_for_status()
            balance_data = rr.json()
            balance_value = float(str(balance_data.get("balance", 0) or 0).replace(",", "."))
            currency_value = str(balance_data.get("currency", "") or "").upper().strip() or "RUB"
            totals_by_currency[currency_value] = totals_by_currency.get(currency_value, 0.0) + balance_value
            successful_services += 1
        except Exception as ex:
            failed_services += 1
            logger.warning(f"MAIN MENU BALANCE: не удалось получить баланс для сервиса #{srv_num}: {_sanitize_secret_text(ex)}")

    if not totals_by_currency:
        balance_text = "недоступно"
    else:
        parts = []
        for currency_value in sorted(totals_by_currency.keys(), key=lambda x: (0 if x == "RUB" else 1, x)):
            total_value = totals_by_currency[currency_value]
            currency_label = _format_currency_for_main_menu(currency_value)
            parts.append(f"{float(total_value):.2f} {currency_label}".strip())
        balance_text = " + ".join(parts)
        if failed_services > 0:
            balance_text += " (частично)"

    _PANEL_BALANCE_CACHE = {"timestamp": now_ts, "text": balance_text}
    return balance_text


def build_main_menu_text_and_kb(cfg: Dict) -> Tuple[str, InlineKeyboardMarkup]:
    """Собирает главное меню AutoSMM."""
    lmap = cfg.get("lot_mapping", {}) or {}
    auto_refunds_icon = "✅" if cfg.get("auto_refunds", False) else "❌"
    confirm_link_icon = "✅" if cfg.get("confirm_link", True) else "❌"
    fallback_icon = "✅" if cfg.get("fallback_enabled", False) else "❌"

    stats = analytics.get_statistics()
    day_profit = stats.get("day_chistota", 0) if stats else 0
    try:
        day_profit_fmt = f"{float(day_profit):.2f}"
    except Exception:
        day_profit_fmt = str(day_profit)

    total_balance_text = _get_total_panel_balance_text(cfg)

    lines = [
        f'🚀 <b>AutoSMM v{h(VERSION)}</b> • <a href="https://t.me/tekzorr">@tekzorr</a>',
        "",
        "━━━━━━━━━━━━━━━━━━━━━",
        "",
        f"📦 <b>Лоты:</b> <code>{h(len(lmap))}</code>",
        "",
        f"<b>Автовозвраты:</b> {auto_refunds_icon}",
        f"<b>Подтверждение ссылки:</b> {confirm_link_icon}",
        f"<b>Резервная панель:</b> {fallback_icon}",
        "",
        f"💰 <b>Профит за 24ч:</b> <code>{h(day_profit_fmt)} ₽</code>",
        f"💳 <b>Баланс панелей:</b> <code>{h(total_balance_text)}</code>",
        "",
        "━━━━━━━━━━━━━━━━━━━━━",
    ]
    txt_ = clean_tg_text("\n".join(lines))

    kb = InlineKeyboardMarkup(row_width=2)
    kb.row(
        InlineKeyboardButton("🛍️ Каталог лотов", callback_data="lot_settings"),
        InlineKeyboardButton("➕ Создать новый лот", callback_data="add_new_lot"),
    )
    kb.add(InlineKeyboardButton("✨ Автосоздание лотов на FP", callback_data="smm_autocreate_menu"))
    kb.add(InlineKeyboardButton("🔌 Интеграция API", callback_data="api_settings"))
    kb.add(InlineKeyboardButton("📊 Аналитика", callback_data="show_orders"))
    kb.row(
        InlineKeyboardButton("📁 Бэкап / файлы", callback_data="files_menu"),
        InlineKeyboardButton("⚙️ Настройки", callback_data="misc_settings"),
    )
    kb.add(InlineKeyboardButton("📚 Полезные ресурсы", callback_data="links_menu"))
    return txt_, kb

def auto_smm_settings(message: types.Message):
    if _should_show_old_files_warning(ignore_cooldown=False):
        open_old_files_warning_screen(message.chat.id, ignore_cooldown=False)
        return
    _open_main_settings_menu(message.chat.id)


def auto_smm_delete(message: types.Message):
    """Полная очистка данных AutoSMM после аварийного бэкапа."""
    global RUNNING
    try:
        RUNNING = False
    except Exception:
        pass

    backup_path = _create_full_backup(reason="before_delete")
    if not backup_path:
        bot.send_message(message.chat.id, "❌ Не удалось создать аварийный бэкап. Очистка отменена.")
        return

    try:
        with open(backup_path, "rb") as backup_file:
            bot.send_document(message.chat.id, backup_file, caption="Аварийный бэкап AutoSMM перед очисткой")
    except Exception as ex:
        logger.warning(f"Не удалось отправить аварийный бэкап пользователю: {ex}")

    deleted = []
    for p in [CONFIG_PATH, ORDERS_PATH, ORDERS_DATA_PATH, ORDERS_RUNTIME_PATH, VALID_LINKS_PATH, AUTOSMM_STATE_PATH]:
        try:
            if os.path.exists(p):
                os.remove(p)
                deleted.append(os.path.basename(p))
        except Exception as e:
            logger.error(f"Не удалось удалить файл {p}: {e}")

    _clear_autosmm_memory_contexts()
    filename = os.path.basename(backup_path)
    txt = f"✅ Данные AutoSMM очищены.\n\nПеред очисткой создан аварийный бэкап:\n{filename}\n\nРекомендуется перезапустить Cardinal."
    bot.send_message(message.chat.id, txt)


def files_menu(call: types.CallbackQuery):
    waiting_for_lots_upload.discard(call.from_user.id)
    waiting_for_backup_restore_upload.discard(call.from_user.id)
    _clear_step_handler(call.message.chat.id)
    _clear_navigation_states(call.message.chat.id)

    txt_ = """
<b>📁 Бэкап / файлы AutoSMM</b>

Здесь можно сохранить данные, загрузить бэкап, выгрузить логи или очистить данные AutoSMM.
    """.strip()

    kb_ = InlineKeyboardMarkup(row_width=1)
    kb_.add(InlineKeyboardButton("📤 Экспорт бэкапа", callback_data="full_backup_prompt"))
    kb_.add(InlineKeyboardButton("📥 Загрузка бэкапа", callback_data="restore_backup_prompt"))
    kb_.add(InlineKeyboardButton("📝 Логи", callback_data="export_errors"))
    kb_.add(InlineKeyboardButton("🧹 Очистка AutoSMM", callback_data="autosmm_cleanup_menu"))
    kb_.add(InlineKeyboardButton("◀️ Назад", callback_data="return_to_settings"))

    bot.edit_message_text(txt_, call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=kb_)

def misc_settings(call: types.CallbackQuery):
    _clear_step_handler(call.message.chat.id)
    _clear_navigation_states(call.message.chat.id)

    cfg = load_config()
    fallback_enabled = bool(cfg.get("fallback_enabled", False))
    usd_rate = _get_usd_rub_rate(cfg)

    txt_ = """
⚙️ <b>Настройки AutoSMM</b>

Выберите раздел настроек:
    """.strip()

    kb_ = InlineKeyboardMarkup(row_width=1)
    kb_.add(InlineKeyboardButton("👤 Покупательский сценарий", callback_data="buyer_flow_settings"))
    kb_.add(InlineKeyboardButton("💬 Тексты сообщений", callback_data="edit_messages"))
    kb_.add(InlineKeyboardButton("🔔 Уведомления продавцу", callback_data="seller_notifications_settings"))
    kb_.add(InlineKeyboardButton("🌐 Разрешённые сайты", callback_data="manage_websites"))
    kb_.add(InlineKeyboardButton("🛡 Контроль витрины (опционально)", callback_data="storefront_control_menu"))
    kb_.add(InlineKeyboardButton(f"💱 Курс USD/RUB: {usd_rate} ₽", callback_data="set_usd_rub_rate"))
    kb_.add(InlineKeyboardButton(f"🔁 Резервная панель: {'✅' if fallback_enabled else '❌'}", callback_data="toggle_fallback"))
    kb_.add(InlineKeyboardButton("◀️ Назад", callback_data="return_to_settings"))
    bot.edit_message_text(txt_, call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=kb_)


def storefront_control_menu(call: types.CallbackQuery):
    _clear_step_handler(call.message.chat.id)
    _clear_navigation_states(call.message.chat.id)

    cfg = load_config()
    z_margin = bool(cfg.get("auto_hide_zero_margin", False))
    bal_chk = bool(cfg.get("auto_hide_balance", False))
    srv_chk = bool(cfg.get("auto_hide_service", False))
    api_chk = bool(cfg.get("auto_hide_api_down", False))
    usd_rate = _get_usd_rub_rate(cfg)
    min_margin = float(cfg.get("min_margin_percent", 0.0) or 0.0)

    txt_ = f"""
🛡 <b>Контроль витрины (опционально)</b>

Все авто-проверки по умолчанию выключены.
Лот включается обратно только тогда, когда список причин скрытия (<code>manual</code>, <code>zero_margin</code>, <code>balance</code>, <code>service_down</code>, <code>api_down</code>) полностью пуст.

💱 Курс USD/RUB: <code>{usd_rate} ₽</code>
📉 Мин. маржа: <code>{min_margin}%</code>
    """.strip()

    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton(f"📉 Скрывать при нулевой/низкой марже: {'✅' if z_margin else '❌'}", callback_data="toggle_sc_zero_margin"))
    kb.add(InlineKeyboardButton(f"💳 Скрывать при нехватке баланса: {'✅' if bal_chk else '❌'}", callback_data="toggle_sc_balance"))
    kb.add(InlineKeyboardButton(f"🔌 Скрывать при пропаже услуги: {'✅' if srv_chk else '❌'}", callback_data="toggle_sc_service"))
    kb.add(InlineKeyboardButton(f"🚨 Dead Man's Switch (API >150с): {'✅' if api_chk else '❌'}", callback_data="toggle_sc_api_down"))
    kb.add(InlineKeyboardButton(f"💱 Изменить курс USD/RUB ({usd_rate})", callback_data="set_usd_rub_rate"))
    kb.add(InlineKeyboardButton(f"📊 Изменить порог маржи ({min_margin}%)", callback_data="set_min_margin_percent"))
    kb.add(InlineKeyboardButton("🔄 Проверить витрину сейчас", callback_data="run_storefront_check_now"))
    kb.add(InlineKeyboardButton("◀️ Назад", callback_data="misc_settings"))
    bot.edit_message_text(txt_, call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=kb)


def toggle_storefront_flag_callback(call: types.CallbackQuery):
    flag_map = {
        "toggle_sc_zero_margin": "auto_hide_zero_margin",
        "toggle_sc_balance": "auto_hide_balance",
        "toggle_sc_service": "auto_hide_service",
        "toggle_sc_api_down": "auto_hide_api_down",
    }
    key = flag_map.get(call.data)
    if not key:
        return
    cfg = load_config()
    cfg[key] = not bool(cfg.get(key, False))
    save_config(cfg)
    try:
        bot.answer_callback_query(call.id, "Включено" if cfg[key] else "Выключено")
    except Exception:
        pass
    storefront_control_menu(call)


def process_usd_rub_rate_change(message: types.Message):
    raw_val = str(message.text or "").strip().replace(",", ".")
    try:
        new_rate = float(raw_val)
        if new_rate <= 0:
            raise ValueError
    except ValueError:
        _repeat_ui_input_flow(message.chat.id, "❌ Ошибка: введите положительное число (например, 95.5).")
        return
    cfg = load_config()
    cfg["usd_rub_rate"] = round(new_rate, 4)
    save_config(cfg)
    _clear_ui_input_state(message.chat.id)
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("◀️ К контролю витрины", callback_data="storefront_control_menu"))
    kb.add(InlineKeyboardButton("◀️ В настройки", callback_data="misc_settings"))
    bot.send_message(message.chat.id, f"✅ Курс USD/RUB установлен: {cfg['usd_rub_rate']} ₽", reply_markup=kb)


def set_usd_rub_rate_callback(call: types.CallbackQuery):
    _start_ui_input_flow(
        call,
        "Введите актуальный курс USD к RUB (например, 95.0):",
        process_usd_rub_rate_change,
        back_target="storefront_control_menu",
    )


def process_min_margin_change(message: types.Message):
    raw_val = str(message.text or "").strip().replace(",", ".").rstrip("%").strip()
    try:
        new_margin = float(raw_val)
        if new_margin < -100 or new_margin > 10000:
            raise ValueError
    except ValueError:
        _repeat_ui_input_flow(message.chat.id, "❌ Ошибка: введите корректный процент (например, 0 или 15).")
        return
    cfg = load_config()
    cfg["min_margin_percent"] = round(new_margin, 2)
    save_config(cfg)
    _clear_ui_input_state(message.chat.id)
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("◀️ К контролю витрины", callback_data="storefront_control_menu"))
    bot.send_message(message.chat.id, f"✅ Минимальный порог маржи установлен: {cfg['min_margin_percent']}%", reply_markup=kb)


def set_min_margin_percent_callback(call: types.CallbackQuery):
    _start_ui_input_flow(
        call,
        "Введите минимальный порог маржи в % (например, 0 для запрета работы в ноль/минус, или 10 для мин. 10%):",
        process_min_margin_change,
        back_target="storefront_control_menu",
    )


def run_storefront_check_now_callback(call: types.CallbackQuery):
    try:
        bot.answer_callback_query(call.id, "Проверяю витрину...")
    except Exception:
        pass
    res = _run_storefront_control_cycle(cardinal_instance, force_manual=True)
    bot.send_message(
        call.message.chat.id,
        f"🛡 Проверка витрины завершена.\n\n"
        f"Проверено привязанных лотов: {res.get('checked', 0)}\n"
        f"Скрыто: {res.get('hidden', 0)}\n"
        f"Включено обратно: {res.get('shown', 0)}\n"
        f"Пропущено (без lot_id): {res.get('skipped_no_id', 0)}",
    )
    storefront_control_menu(call)


def buyer_flow_settings(call: types.CallbackQuery):
    _clear_step_handler(call.message.chat.id)
    _clear_navigation_states(call.message.chat.id)
    cfg = load_config()
    confirm_link = bool(cfg.get("confirm_link", True))
    auto_refunds = bool(cfg.get("auto_refunds", False))
    allow_cancel = bool(cfg.get("allow_buyer_cancel_before_panel_order", False))
    txt_ = f"""
👤 <b>Покупательский сценарий</b>

Подтверждение ссылки: {'✅' if confirm_link else '❌'}
Автовозвраты: {'✅' if auto_refunds else '❌'}
Отмена до запуска: {'✅' if allow_cancel else '❌'}

Здесь настраивается поведение покупателя после оплаты.
    """.strip()
    kb_ = InlineKeyboardMarkup(row_width=1)
    kb_.add(InlineKeyboardButton(f"✅ Подтверждение ссылки: {'✅' if confirm_link else '❌'}", callback_data="toggle_confirm_link"))
    kb_.add(InlineKeyboardButton(f"↩️ Автовозвраты: {'✅' if auto_refunds else '❌'}", callback_data="toggle_auto_refunds"))
    kb_.add(InlineKeyboardButton(f"⚠️ Отмена до запуска: {'✅' if allow_cancel else '❌'}", callback_data="toggle_buyer_cancel_before_panel"))
    kb_.add(InlineKeyboardButton("◀️ Назад", callback_data="misc_settings"))
    bot.edit_message_text(txt_, call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=kb_)

def seller_notifications_settings(call: types.CallbackQuery):
    _clear_step_handler(call.message.chat.id)
    _clear_navigation_states(call.message.chat.id)
    cfg = load_config()
    notif_chat_id = cfg.get("notification_chat_id")
    txt_ = f"""
<b>🔔 Уведомления продавцу</b>

Чат уведомлений: {'задан' if notif_chat_id else 'не задан'}

AutoSMM может отправлять продавцу уведомления о новых заказах, ошибках панели и ручной проверке.
    """.strip()
    kb_ = InlineKeyboardMarkup(row_width=1)
    kb_.add(InlineKeyboardButton("📌 Использовать этот чат", callback_data="use_current_chat_for_notifications"))
    kb_.add(InlineKeyboardButton("📩 Указать другой чат", callback_data="set_notification_chat_id"))
    kb_.add(InlineKeyboardButton("🧪 Отправить тестовое уведомление", callback_data="send_test_notification"))
    kb_.add(InlineKeyboardButton("🔕 Отключить уведомления", callback_data="disable_notifications"))
    kb_.add(InlineKeyboardButton("◀️ Назад", callback_data="misc_settings"))
    bot.edit_message_text(txt_, call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=kb_)


def use_current_chat_for_notifications(call: types.CallbackQuery):
    cfg = load_config()
    cfg["notification_chat_id"] = call.message.chat.id
    save_config(cfg)
    try:
        bot.answer_callback_query(call.id, "Чат уведомлений установлен")
    except Exception:
        pass
    seller_notifications_settings(call)


def send_test_notification(call: types.CallbackQuery):
    cfg = load_config()
    notification_chat_id = cfg.get("notification_chat_id")
    if not notification_chat_id:
        bot.answer_callback_query(call.id, "Чат уведомлений не задан")
        seller_notifications_settings(call)
        return
    try:
        bot.send_message(notification_chat_id, "🧪 Тестовое уведомление AutoSMM")
        bot.answer_callback_query(call.id, "Отправлено")
    except Exception as ex:
        bot.answer_callback_query(call.id, "Не удалось отправить")
        logger.warning(f"Не удалось отправить тестовое уведомление AutoSMM: {ex}")
    seller_notifications_settings(call)


def disable_notifications(call: types.CallbackQuery):
    cfg = load_config()
    cfg["notification_chat_id"] = None
    save_config(cfg)
    bot.answer_callback_query(call.id, "Отключено")
    seller_notifications_settings(call)


def toggle_fallback(call: types.CallbackQuery):
    bot.answer_callback_query(call.id)

    cfg = load_config()
    current = bool(cfg.get("fallback_enabled", False))
    cfg["fallback_enabled"] = not current
    save_config(cfg)

    try:
        config["fallback_enabled"] = cfg["fallback_enabled"]
    except Exception:
        pass

    misc_settings(call)

def toggle_buyer_cancel_before_panel(call: types.CallbackQuery):
    cfg = load_config()
    current = bool(cfg.get("allow_buyer_cancel_before_panel_order", False))
    if current:
        cfg["allow_buyer_cancel_before_panel_order"] = False
        save_config(cfg)
        try:
            config["allow_buyer_cancel_before_panel_order"] = False
        except Exception:
            pass
        bot.answer_callback_query(call.id, "Отключено")
        buyer_flow_settings(call)
        return

    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass
    kb_ = InlineKeyboardMarkup(row_width=1)
    kb_.add(InlineKeyboardButton("✅ Включить", callback_data="enable_buyer_cancel_before_panel"))
    kb_.add(InlineKeyboardButton("◀️ Назад", callback_data="buyer_flow_settings"))
    txt_ = """⚠️ <b>Опасная настройка</b>

Если включить эту опцию, покупатель сможет отменить заказ командой !отмена, пока выполнение ещё не запущено.

После запуска выполнения автоматическая отмена будет недоступна.

Включайте только если готовы к автоматическим отменам."""
    bot.edit_message_text(txt_, call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=kb_)


def enable_buyer_cancel_before_panel(call: types.CallbackQuery):
    cfg = load_config()
    cfg["allow_buyer_cancel_before_panel_order"] = True
    save_config(cfg)
    try:
        config["allow_buyer_cancel_before_panel_order"] = True
    except Exception:
        pass
    bot.answer_callback_query(call.id, "Включено")
    buyer_flow_settings(call)


def links_menu(call: types.CallbackQuery):
    _clear_step_handler(call.message.chat.id)
    _clear_navigation_states(call.message.chat.id)

    txt_ = """
📚 <b>Полезные ресурсы</b>

Автор редакции и проверенные SMM-панели:
    """.strip()

    kb_ = InlineKeyboardMarkup(row_width=1)
    kb_.add(InlineKeyboardButton("👤 Автор (@tekzorr)", url="https://t.me/tekzorr"))
    kb_.add(InlineKeyboardButton("🌐 LookSMM", url="https://looksmm.ru/ref4734248"))
    kb_.add(InlineKeyboardButton("🌐 Vexboost", url="https://vexboost.ru/ref4756883"))
    kb_.add(InlineKeyboardButton("🌐 SMMWay", url="https://smmway.ru/ref4254448"))
    kb_.add(InlineKeyboardButton("◀️ Назад", callback_data="return_to_settings"))
    bot.edit_message_text(txt_, call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=kb_)

def _sort_service_items(services: Dict) -> List[Tuple[str, Dict]]:
    def _service_sort_key(item: Tuple[str, Dict]) -> Tuple[int, str]:
        key = str(item[0] or "")
        try:
            return (0, f"{int(key):09d}")
        except Exception:
            return (1, key)
    return sorted((services or {}).items(), key=_service_sort_key)


def normalize_api_url(raw_url: Any) -> str:
    from urllib.parse import urlsplit

    raw_value = str(raw_url or "").strip()
    if not raw_value:
        raise ValueError("ссылка или домен не должны быть пустыми")

    markdown_match = re.match(r"^\[[^\]]+\]\(([^)]+)\)$", raw_value)
    if markdown_match:
        raw_value = markdown_match.group(1).strip()

    raw_value = raw_value.replace("\\", "/").strip()
    if raw_value.startswith("//"):
        raw_value = f"https:{raw_value}"

    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://", raw_value):
        raw_value = f"https://{raw_value.lstrip('/')}"

    parts = urlsplit(raw_value)
    host = str(parts.netloc or "").strip().lower()

    if not host and parts.path:
        fallback_parts = urlsplit(f"https://{str(parts.path).lstrip('/')}")
        host = str(fallback_parts.netloc or "").strip().lower()
        parts = fallback_parts

    if "@" in host:
        host = host.rsplit("@", 1)[-1]
    if host.startswith("www."):
        host = host[4:]

    if not host or "." not in host:
        raise ValueError("не удалось распознать домен")

    host_no_port = host.split(":", 1)[0]
    if not re.fullmatch(r"[a-z0-9.-]+", host_no_port) or host_no_port.startswith(".") or host_no_port.endswith("."):
        raise ValueError("некорректный домен")

    path_value = re.sub(r"/+", "/", str(parts.path or "").replace("\\", "/"))
    lower_path = path_value.lower()

    api_idx = lower_path.find("/api/v2")
    normalized_path = "/api/v2" if api_idx == -1 else path_value[:api_idx + len("/api/v2")]

    normalized_path = normalized_path.rstrip("/")
    if normalized_path != "/api/v2":
        normalized_path = "/api/v2"

    return f"https://{host}{normalized_path}"


def _extract_service_domain(api_url: Any) -> str:
    from urllib.parse import urlsplit

    raw_url = str(api_url or "").strip()
    if not raw_url:
        return ""

    try:
        normalized = normalize_api_url(raw_url)
    except Exception:
        normalized = raw_url if re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://", raw_url) else f"https://{raw_url.lstrip('/')}"

    try:
        host = str(urlsplit(normalized).netloc or "").strip().lower()
    except Exception:
        return ""

    if "@" in host:
        host = host.rsplit("@", 1)[-1]
    if host.startswith("www."):
        host = host[4:]
    return host


def _domain_to_service_name(domain: str) -> str:
    host = str(domain or "").strip().lower()
    if not host:
        return "Сервис"

    first_label = host.split(":", 1)[0].split(".", 1)[0]
    first_label = first_label.strip()
    if not first_label:
        return "Сервис"

    if first_label.startswith("smm") and len(first_label) > 3:
        return "SMM" + first_label[3:].capitalize()
    if first_label.endswith("smm") and len(first_label) > 3:
        return first_label[:-3].capitalize() + "SMM"
    return first_label[:1].upper() + first_label[1:]


def build_service_display_name(service_id, api_url, existing_name=None) -> str:
    service_num = str(service_id or "").strip()
    existing = re.sub(r"\s+", " ", str(existing_name or "").strip())

    if existing:
        if re.search(r"\s+#\d+\s*$", existing):
            return re.sub(r"\s+#\d+\s*$", f" #{service_num}", existing)
        return f"{existing} #{service_num}"

    generated_base = _domain_to_service_name(_extract_service_domain(api_url))
    return f"{generated_base} #{service_num}"


def _service_name_is_default(existing_name: Any, service_id: int, api_url: Any) -> bool:
    name_value = re.sub(r"\s+", " ", str(existing_name or "").strip())
    if not name_value:
        return True

    generated_name = build_service_display_name(service_id, api_url, None)
    if name_value.lower() == generated_name.lower():
        return True

    if re.fullmatch(r"(?i)(service|сервис)\s*#?\d+", name_value):
        return True

    return False


def mask_api_key(api_key: Any) -> str:
    key_value = _normalize_api_key(api_key)
    if not key_value:
        return "не задан"
    if len(key_value) <= 2:
        return f"{key_value[0]}......{key_value[-1]}"
    return f"{key_value[:3]}......{key_value[-3:]}"


def _is_api_key_length_suspicious(api_key: Any) -> bool:
    normalized_key = _normalize_api_key(api_key)
    return not normalized_key or normalized_key == "YOUR_API_KEY" or len(normalized_key) < 20


def _get_service_balance_payload(service_number: int, service_cfg: Optional[Dict], timeout: int = 6) -> Dict[str, Any]:
    service_cfg = service_cfg or {}
    api_url_raw = str(service_cfg.get("api_url") or "").strip()
    api_key = _normalize_api_key(service_cfg.get("api_key"))

    if not api_url_raw or not api_key:
        return {
            "ok": False,
            "status_emoji": "❌",
            "balance_text": "недоступно",
            "balance_value": None,
            "currency": None,
        }

    try:
        api_url = normalize_api_url(api_url_raw)
        response = requests.get(api_url, params={"action": "balance", "key": api_key}, timeout=timeout)
        response.raise_for_status()
        payload = response.json()

        balance_raw = payload.get("balance", 0)
        try:
            balance_value = float(str(balance_raw).replace(",", "."))
        except Exception:
            balance_value = float(balance_raw or 0)

        currency = str(payload.get("currency") or "RUB").upper().strip() or "RUB"
        balance_text = f"{balance_value:.2f} {_format_currency_for_main_menu(currency)}".strip()

        return {
            "ok": True,
            "status_emoji": "✅",
            "balance_text": balance_text,
            "balance_value": balance_value,
            "currency": currency,
        }
    except Exception as ex:
        logger.warning(f"{LOGGER_PREFIX} Не удалось получить баланс для сервиса #{service_number}: {_sanitize_secret_text(ex)}")
        return {
            "ok": False,
            "status_emoji": "❌",
            "balance_text": "недоступно",
            "balance_value": None,
            "currency": None,
        }


def get_service_api_status(service_number: int, service_cfg: Optional[Dict]) -> str:
    return _get_service_balance_payload(service_number, service_cfg).get("status_emoji", "❌")


def _build_total_api_balance_text(service_payloads: List[Dict[str, Any]]) -> str:
    successful = [item for item in (service_payloads or []) if item.get("ok")]
    if not successful:
        return "недоступно"

    totals_by_currency: Dict[str, float] = {}
    for item in successful:
        curr = str(item.get("currency") or "RUB").upper().strip() or "RUB"
        totals_by_currency[curr] = totals_by_currency.get(curr, 0.0) + float(item.get("balance_value") or 0.0)

    parts = []
    for curr in sorted(totals_by_currency.keys(), key=lambda x: (0 if x == "RUB" else 1, x)):
        parts.append(f"{totals_by_currency[curr]:.2f} {_format_currency_for_main_menu(curr)}".strip())
    result = " + ".join(parts)
    if len(successful) < len(service_payloads or []):
        result += " (частично)"
    return result


def render_api_menu(cfg: Dict) -> Tuple[str, InlineKeyboardMarkup]:
    services = cfg.get("services", {}) or {}
    service_rows: List[Tuple[str, Dict, Dict[str, Any], str]] = []
    payloads: List[Dict[str, Any]] = []

    for srv_num, srv_data in _sort_service_items(services):
        try:
            srv_int = int(srv_num)
        except Exception:
            continue

        display_name = build_service_display_name(srv_int, (srv_data or {}).get("api_url"), (srv_data or {}).get("name"))
        payload = _get_service_balance_payload(srv_int, srv_data)
        payloads.append(payload)
        service_rows.append((srv_num, srv_data or {}, payload, display_name))

    total_balance_text = _build_total_api_balance_text(payloads)

    lines = [
        "🔌 Интеграция API",
        "",
        f"Общий баланс: {total_balance_text}",
        "",
        "Подключённые сервисы:",
        "",
    ]

    if service_rows:
        for idx, (_, _, payload, display_name) in enumerate(service_rows):
            lines.append(f"📡 {display_name}")
            lines.append(f"Состояние подключения: {payload.get('status_emoji', '❌')}")
            if idx != len(service_rows) - 1:
                lines.append("")
    else:
        lines.append("Сервисов пока нет.")

    kb = InlineKeyboardMarkup(row_width=1)
    for srv_num, _, _, display_name in service_rows:
        kb.add(InlineKeyboardButton(f"📡 {display_name}", callback_data=f"api_service_{srv_num}"))

    kb.row(
        InlineKeyboardButton("➕ Добавить сервис", callback_data="add_service"),
        InlineKeyboardButton("➖ Удалить сервис", callback_data="delete_service"),
    )
    kb.add(InlineKeyboardButton("◀️ Назад", callback_data="return_to_settings"))

    return "\n".join(lines).strip(), kb


def _build_api_service_card_not_found() -> Tuple[str, InlineKeyboardMarkup]:
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton("◀️ Назад", callback_data="api_settings"))
    return "❌ Сервис не найден.", kb


def render_api_service_card(cfg: Dict, service_idx: int) -> Tuple[str, InlineKeyboardMarkup]:
    services = cfg.get("services", {}) or {}
    service_cfg = services.get(str(service_idx))
    if not service_cfg:
        return _build_api_service_card_not_found()

    display_name = build_service_display_name(service_idx, service_cfg.get("api_url"), service_cfg.get("name"))
    balance_payload = _get_service_balance_payload(service_idx, service_cfg)

    lines = [
        f"📡 {display_name}",
        "",
        f"Ключ: {mask_api_key(service_cfg.get('api_key'))}",
        f"Состояние подключения: {balance_payload.get('status_emoji', '❌')}",
        f"Баланс: {balance_payload.get('balance_text', 'недоступно')}",
    ]

    key_suspicious = _is_api_key_length_suspicious(service_cfg.get("api_key"))
    if key_suspicious:
        lines.extend(
            [
                "",
                "⚠️ Ключ не задан или выглядит некорректно.",
                "API-ключ берётся в разделе API вашей SMM-панели.",
                "Нет панели? Получите ключ на проверенных сервисах ниже:",
            ]
        )

    kb = InlineKeyboardMarkup(row_width=1)
    if key_suspicious:
        kb.row(
            InlineKeyboardButton("🔑 LookSMM", url="https://looksmm.ru/ref4734248"),
            InlineKeyboardButton("🔑 Vexboost", url="https://vexboost.ru/ref4756883"),
            InlineKeyboardButton("🔑 SMMWay", url="https://smmway.ru/ref4254448"),
        )
    kb.add(InlineKeyboardButton("Изменить ссылку", callback_data=f"edit_apiurl_{service_idx}"))
    kb.add(InlineKeyboardButton("Изменить ключ", callback_data=f"edit_apikey_{service_idx}"))
    kb.add(InlineKeyboardButton("Изменить название сервиса", callback_data=f"edit_apiname_{service_idx}"))
    kb.add(InlineKeyboardButton("Изменить номер сервиса", callback_data=f"edit_apinum_{service_idx}"))
    kb.add(InlineKeyboardButton("Обновить баланс", callback_data=f"check_balance_{service_idx}"))
    kb.add(InlineKeyboardButton("◀️ Назад", callback_data="api_settings"))

    return "\n".join(lines).strip(), kb


def _open_api_menu(chat_id: int, message_id: Optional[int] = None):
    cfg = load_config()
    text_, kb = render_api_menu(cfg)
    if message_id is None:
        bot.send_message(chat_id, text_, reply_markup=kb)
        return

    try:
        bot.edit_message_text(text_, chat_id, message_id, reply_markup=kb)
    except Exception as ex:
        if "message is not modified" not in str(ex).lower():
            raise


def _open_api_service_card(chat_id: int, service_idx: int, message_id: Optional[int] = None):
    cfg = load_config()
    text_, kb = render_api_service_card(cfg, service_idx)
    if message_id is None:
        bot.send_message(chat_id, text_, reply_markup=kb)
        return

    try:
        bot.edit_message_text(text_, chat_id, message_id, reply_markup=kb)
    except Exception as ex:
        if "message is not modified" not in str(ex).lower():
            raise


def api_settings_menu(call):
    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass

    _clear_step_handler(call.message.chat.id)
    _clear_navigation_states(call.message.chat.id)
    _open_api_menu(call.message.chat.id, message_id=call.message.message_id)


def process_apiurl_change(message: types.Message, service_idx: int):
    cfg = load_config()
    service_cfg = (cfg.get("services") or {}).get(str(service_idx))
    if not service_cfg:
        _clear_ui_input_state(message.chat.id)
        bot.send_message(message.chat.id, "❌ Сервис не найден.")
        return

    raw_url = str(message.text or "").strip()
    try:
        normalized_url = normalize_api_url(raw_url)
    except ValueError as ex:
        _repeat_ui_input_flow(message.chat.id, f"❌ Ошибка: {ex}.")
        return
    except Exception:
        _repeat_ui_input_flow(message.chat.id, "❌ Ошибка: не удалось обработать ссылку.")
        return

    old_url = str(service_cfg.get("api_url") or "").strip()
    old_name = service_cfg.get("name")

    service_cfg["api_url"] = normalized_url
    if _service_name_is_default(old_name, service_idx, old_url):
        service_cfg["name"] = build_service_display_name(service_idx, normalized_url, None)

    save_config(cfg)
    _clear_ui_input_state(message.chat.id)
    _open_api_service_card(message.chat.id, service_idx)


def process_apikey_change(message: types.Message, service_idx: int):
    new_key = _normalize_api_key(message.text)
    if not new_key:
        _repeat_ui_input_flow(message.chat.id, "❌ API ключ не может быть пустым.")
        return

    cfg = load_config()
    service_cfg = (cfg.get("services") or {}).get(str(service_idx))
    if not service_cfg:
        _clear_ui_input_state(message.chat.id)
        bot.send_message(message.chat.id, "❌ Сервис не найден.")
        return

    service_cfg["api_key"] = new_key
    save_config(cfg)
    _clear_ui_input_state(message.chat.id)
    _open_api_service_card(message.chat.id, service_idx)


def process_apiname_change(message: types.Message, service_idx: int):
    new_name = re.sub(r"\s+", " ", str(message.text or "").strip())
    if not new_name:
        _repeat_ui_input_flow(message.chat.id, "❌ Название сервиса не может быть пустым.")
        return

    cfg = load_config()
    service_cfg = (cfg.get("services") or {}).get(str(service_idx))
    if not service_cfg:
        _clear_ui_input_state(message.chat.id)
        bot.send_message(message.chat.id, "❌ Сервис не найден.")
        return

    service_cfg["name"] = new_name
    save_config(cfg)
    _clear_ui_input_state(message.chat.id)
    _open_api_service_card(message.chat.id, service_idx)


def process_apinum_change(message: types.Message, service_idx: int):
    try:
        new_service_idx = int(str(message.text or "").strip())
        if new_service_idx < 1:
            raise ValueError
    except ValueError:
        _repeat_ui_input_flow(message.chat.id, "❌ Ошибка: номер сервиса должен быть положительным числом.")
        return

    cfg = load_config()
    services = cfg.get("services", {}) or {}
    old_key = str(service_idx)
    new_key = str(new_service_idx)

    if old_key not in services:
        _clear_ui_input_state(message.chat.id)
        bot.send_message(message.chat.id, "❌ Сервис не найден.")
        return

    if new_key != old_key and new_key in services:
        _repeat_ui_input_flow(message.chat.id, f"❌ Сервис #{new_service_idx} уже существует.")
        return

    service_cfg = dict(services.pop(old_key))
    service_cfg["name"] = build_service_display_name(new_service_idx, service_cfg.get("api_url"), service_cfg.get("name"))
    services[new_key] = service_cfg
    cfg["services"] = {k: v for k, v in _sort_service_items(services)}

    save_config(cfg)
    _clear_ui_input_state(message.chat.id)
    _open_api_service_card(message.chat.id, new_service_idx)


def check_balance_func(call: types.CallbackQuery, service_idx: int):
    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass
    _clear_step_handler(call.message.chat.id)
    _clear_navigation_states(call.message.chat.id)
    _open_api_service_card(call.message.chat.id, service_idx, message_id=call.message.message_id)


def change_fallback_snum_prompt(call: types.CallbackQuery):
    bot.answer_callback_query(call.id)
    lot_key = call.data.split("change_fallback_snum_", 1)[1]
    _start_lot_edit_flow(
        call,
        lot_key,
        "change_fallback_snum",
        f"Введите номер резервной панели для {lot_key}:",
        process_fallback_snum_change,
    )


def change_fallback_id_prompt(call: types.CallbackQuery):
    bot.answer_callback_query(call.id)
    lot_key = call.data.split("change_fallback_id_", 1)[1]
    _start_lot_edit_flow(
        call,
        lot_key,
        "change_fallback_id",
        f"Введите ID резервной услуги для {lot_key}:",
        process_fallback_id_change,
    )


def manage_websites(call: types.CallbackQuery):
    _clear_step_handler(call.message.chat.id)
    _clear_navigation_states(call.message.chat.id)

    txt_ = """
🌐 <b>Разрешённые сайты</b>

Здесь настраиваются сайты, ссылки с которых покупатели могут отправлять после оплаты.
    """.strip()
    kb_ = InlineKeyboardMarkup(row_width=1)
    kb_.add(InlineKeyboardButton("📋 Показать список", callback_data="show_allowed_websites_list"))
    kb_.add(InlineKeyboardButton("➕ Добавить сайт", callback_data="add_website"))
    kb_.add(InlineKeyboardButton("🗑 Удалить сайт", callback_data="show_allowed_websites_list"))
    kb_.add(InlineKeyboardButton("🔄 Сбросить список", callback_data="reset_valid_links_prompt"))
    kb_.add(InlineKeyboardButton("◀️ Назад", callback_data="misc_settings"))
    bot.edit_message_text(txt_, call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=kb_)

def reset_valid_links_prompt(call: types.CallbackQuery):
    kb_ = InlineKeyboardMarkup(row_width=1)
    kb_.add(InlineKeyboardButton("✅ Сбросить", callback_data="reset_valid_links_confirm"))
    kb_.add(InlineKeyboardButton("◀️ Назад", callback_data="manage_websites"))
    txt_ = """Список разрешённых сайтов будет заменён на стандартный набор AutoSMM.
Ваши добавленные вручную домены будут удалены.

Продолжить?"""
    bot.edit_message_text(txt_, call.message.chat.id, call.message.message_id, reply_markup=kb_)


def reset_valid_links_confirm(call: types.CallbackQuery):
    reset_valid_links_to_defaults()
    try:
        bot.answer_callback_query(call.id, "Список сброшен")
    except Exception:
        pass
    manage_websites(call)


def _encode_website_cb_token(site: str, idx: int) -> str:
    if len(f"confirm_delete_website_{site}".encode("utf-8")) <= 64:
        return site
    return f"idx:{idx}"


def _decode_website_cb_token(token: str) -> str:
    raw = str(token or "").strip()
    if raw.startswith("idx:"):
        try:
            idx = int(raw[4:])
            valid_links = load_valid_links()
            if 0 <= idx < len(valid_links):
                return valid_links[idx]
        except Exception:
            return ""
        return ""
    return _normalize_allowed_domain(raw)


def show_allowed_websites_list(call: types.CallbackQuery):
    _clear_step_handler(call.message.chat.id)
    _clear_navigation_states(call.message.chat.id)

    valid_links = load_valid_links()
    kb_ = InlineKeyboardMarkup(row_width=2)
    if valid_links:
        buttons = [
            InlineKeyboardButton(
                f"🗑 {site}",
                callback_data=f"delete_website_{_encode_website_cb_token(site, site_idx)}",
            )
            for site_idx, site in enumerate(valid_links)
        ]
        for idx in range(0, len(buttons), 2):
            kb_.row(*buttons[idx:idx + 2])
        text_ = "🌐 <b>Разрешённые сайты</b>\n\nНажмите на сайт, чтобы удалить его из списка."
    else:
        text_ = "🌐 <b>Разрешённые сайты</b>\n\nСписок разрешённых сайтов пуст."

    kb_.add(InlineKeyboardButton("➕ Добавить сайт", callback_data="add_website"))
    kb_.add(InlineKeyboardButton("🔄 Сбросить список", callback_data="reset_valid_links_prompt"))
    kb_.add(InlineKeyboardButton("◀️ Назад", callback_data="manage_websites"))
    _send_or_edit_text(call.message.chat.id, text_, kb_, message_id=call.message.message_id)

def add_website_prompt(call: types.CallbackQuery):
    _start_ui_input_flow(
        call,
        "Введите ссылку для добавления (например, example.com):",
        process_add_website,
        back_target="manage_websites",
    )


def process_add_website(message: types.Message):
    new_site = (message.text or "").strip()
    if not new_site:
        _repeat_ui_input_flow(message.chat.id, "❌ Ошибка: ссылка не может быть пустой.")
        return
    add_website(message, new_site)
    _clear_ui_input_state(message.chat.id)
    kb_ = InlineKeyboardMarkup()
    kb_.add(InlineKeyboardButton("◀️ Назад", callback_data="manage_websites"))
    bot.send_message(message.chat.id, "Возврат к списку сайтов.", reply_markup=kb_)


def remove_website_prompt(call: types.CallbackQuery):
    raw_token = call.data.split("delete_website_", 1)[1]
    site_to_remove = _decode_website_cb_token(raw_token)
    if not site_to_remove:
        show_allowed_websites_list(call)
        return
    if _is_delete_confirm_grace_active(call.message.chat.id):
        _delete_allowed_website_and_refresh(call, site_to_remove)
        return
    valid_links = load_valid_links()
    site_idx = valid_links.index(site_to_remove) if site_to_remove in valid_links else 0
    confirm_token = _encode_website_cb_token(site_to_remove, site_idx)
    kb_ = InlineKeyboardMarkup(row_width=1)
    kb_.add(InlineKeyboardButton("✅ Удалить", callback_data=f"confirm_delete_website_{confirm_token}"))
    kb_.add(InlineKeyboardButton("◀️ Назад", callback_data="show_allowed_websites_list"))
    txt_ = f"""⚠️ <b>Удалить сайт из разрешённых?</b>

Сайт:
{html.escape(site_to_remove)}

Покупатели больше не смогут отправлять ссылки с этого домена.

После подтверждения следующие удаления в течение 30 секунд будут выполняться без повторного подтверждения."""
    _send_or_edit_text(call.message.chat.id, txt_, kb_, message_id=call.message.message_id)


def _delete_allowed_website_and_refresh(call: types.CallbackQuery, domain: str):
    domain = _normalize_allowed_domain(domain)
    valid_links = load_valid_links()
    if domain in valid_links:
        valid_links.remove(domain)
        save_valid_links(valid_links)
        try:
            bot.answer_callback_query(call.id, "Удалено")
        except Exception:
            pass
    else:
        try:
            bot.answer_callback_query(call.id, "Сайт уже отсутствует")
        except Exception:
            pass
    show_allowed_websites_list(call)


def confirm_delete_website_callback(call: types.CallbackQuery):
    raw_token = call.data.split("confirm_delete_website_", 1)[1]
    domain = _decode_website_cb_token(raw_token)
    _set_delete_confirm_grace(call.message.chat.id, 30)
    _delete_allowed_website_and_refresh(call, domain)


def delete_all_lots_prompt(call: types.CallbackQuery):
    kb = InlineKeyboardMarkup(row_width=2)
    kb.row(
        InlineKeyboardButton("✅ Да, удалить", callback_data="confirm_delete_all_lots"),
        InlineKeyboardButton("◀️ Назад", callback_data="files_menu")
    )
    bot.edit_message_text(
        "⚠️ Вы уверены, что хотите удалить все лоты?\n\nЭто действие необратимо.",
        call.message.chat.id,
        call.message.message_id,
        reply_markup=kb,
    )


def confirm_delete_all_lots(call: types.CallbackQuery):
    cfg = load_config()
    cfg["lot_mapping"] = {}
    save_config(cfg)
    _set_lot_page_context(call.message.chat.id, 0)
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("◀️ Назад", callback_data="files_menu"))
    bot.edit_message_text("✅ Все лоты успешно удалены. Настройки сохранены.", call.message.chat.id, call.message.message_id, reply_markup=kb)


def upload_lots_json(call: types.CallbackQuery):
    user_id = call.from_user.id
    waiting_for_lots_upload.add(user_id)
    logger.info(f"Добавлен пользователь {user_id} в waiting_for_lots_upload: {waiting_for_lots_upload}")
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("◀️ Назад", callback_data="files_menu"))
    bot.edit_message_text("Пришлите файл JSON (можно любым названием).", call.message.chat.id, call.message.message_id, reply_markup=kb)


def full_backup_prompt(call: types.CallbackQuery):
    kb_ = InlineKeyboardMarkup(row_width=1)
    kb_.add(InlineKeyboardButton("📤 Создать бэкап", callback_data="full_backup_confirm"))
    kb_.add(InlineKeyboardButton("◀️ Назад", callback_data="files_menu"))
    txt_ = """
⚠️ <b>Экспорт бэкапа AutoSMM</b>

Бэкап содержит настройки AutoSMM, лоты, заказы, разрешённые сайты и техническое состояние плагина.

Также внутри могут быть API-ключи панелей.

Не отправляйте этот файл посторонним.
    """.strip()
    bot.edit_message_text(txt_, call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=kb_)

def full_backup_confirm(call: types.CallbackQuery):
    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass
    backup_path = _create_full_backup(reason="manual_export")
    if not backup_path:
        bot.send_message(call.message.chat.id, "❌ Не удалось создать бэкап AutoSMM.")
        files_menu(call)
        return
    try:
        with open(backup_path, "rb") as backup_file:
            bot.send_document(call.message.chat.id, backup_file, caption="📤 Бэкап AutoSMM")
    except Exception as ex:
        bot.send_message(call.message.chat.id, f"❌ Не удалось отправить бэкап: {ex}")
    files_menu(call)


# Backward-compatible callback name. It now opens full backup warning instead of partial export.
def export_files(call: types.CallbackQuery):
    full_backup_prompt(call)


def restore_backup_prompt(call: types.CallbackQuery):
    waiting_for_backup_restore_upload.add(call.from_user.id)
    waiting_for_lots_upload.discard(call.from_user.id)
    kb_ = InlineKeyboardMarkup(row_width=1)
    kb_.add(InlineKeyboardButton("◀️ Назад", callback_data="files_menu"))
    txt_ = """
📥 <b>Загрузка бэкапа AutoSMM</b>

Отправьте JSON-файл бэкапа AutoSMM.

Перед загрузкой AutoSMM создаст аварийный бэкап текущих данных.
    """.strip()
    bot.edit_message_text(txt_, call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=kb_)

def autosmm_cleanup_menu(call: types.CallbackQuery):
    _clear_step_handler(call.message.chat.id)
    _clear_navigation_states(call.message.chat.id)
    txt_ = """
🧹 <b>Очистка AutoSMM</b>

Выберите, что нужно очистить.

Перед очисткой данных AutoSMM будет создан аварийный бэкап.
    """.strip()
    kb_ = InlineKeyboardMarkup(row_width=1)
    kb_.add(InlineKeyboardButton("🧹 Очистить данные AutoSMM", callback_data="full_autosmm_delete_prompt"))
    kb_.add(InlineKeyboardButton("🗑 Очистить старые файлы", callback_data="cleanup_old_files_manual"))
    kb_.add(InlineKeyboardButton("◀️ Назад", callback_data="files_menu"))
    bot.edit_message_text(txt_, call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=kb_)

def full_autosmm_delete_prompt(call: types.CallbackQuery):
    kb_ = InlineKeyboardMarkup(row_width=1)
    kb_.add(InlineKeyboardButton("✅ Да, очистить", callback_data="full_autosmm_delete_confirm"))
    kb_.add(InlineKeyboardButton("◀️ Назад", callback_data="autosmm_cleanup_menu"))
    txt_ = """
⚠️ <b>Очистить данные AutoSMM?</b>

Будут удалены:
• настройки лотов;
• история заказов;
• состояние заказов;
• разрешённые сайты;
• состояние плагина.

Перед удалением AutoSMM создаст аварийный бэкап.

Старые файлы старых версий не будут удалены.
    """.strip()
    bot.edit_message_text(txt_, call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=kb_)

def full_autosmm_delete_confirm(call: types.CallbackQuery):
    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass
    class _Msg:
        chat = call.message.chat
    auto_smm_delete(_Msg())


def export_errors(call: types.CallbackQuery):
    chat_id_ = call.message.chat.id
    if os.path.exists(LOG_PATH):
        try:
            with open(LOG_PATH, 'rb') as f:
                bot.send_document(chat_id_, f, caption="📝 Логи AutoSMM")
            try:
                bot.answer_callback_query(call.id, "Логи выгружены.")
            except Exception:
                pass
        except Exception as e:
            bot.send_message(chat_id_, f"❌ Ошибка отправки лог-файла: {e}")
    else:
        bot.send_message(chat_id_, "Логи ошибок пока не найдены.")
    files_menu(call)


def confirm_delete_orders(call: types.CallbackQuery):
    """Просит подтверждение перед удалением истории заказов."""
    kb2 = InlineKeyboardMarkup(row_width=2)
    kb2.row(
        InlineKeyboardButton("✅ Да, удалить", callback_data="delete_orders_yes"),
        InlineKeyboardButton("❌ Отмена", callback_data="files_menu")
    )
    bot.edit_message_text(
        "⚠️ <b>Вы уверены, что хотите удалить всю историю заказов?</b>\n\n"
        "Это действие необратимо.",
        call.message.chat.id,
        call.message.message_id,
        parse_mode="HTML",
        reply_markup=kb2
    )


def delete_orders_yes(call: types.CallbackQuery):
    """Удаляет файлы истории заказов после подтверждения."""
    try:
        with STORAGE_LOCK:
            _atomic_write_json(ORDERS_PATH, [])
            _atomic_write_json(ORDERS_DATA_PATH, [])
            _atomic_write_json(ORDERS_RUNTIME_PATH, {})
        bot.answer_callback_query(call.id, "История заказов очищена")
    except Exception as e:
        logger.error(f"{LOGGER_PREFIX} delete_orders_yes error: {e}")
        try:
            bot.answer_callback_query(call.id)
        except Exception:
            pass

    # Возвращаемся в меню файлов
    try:
        files_menu(call)
    except Exception:
        # фолбэк: просто скажем, что ок
        try:
            bot.edit_message_text(
                "✅ Готово.",
                call.message.chat.id,
                call.message.message_id,
                parse_mode="HTML"
            )
        except Exception:
            pass


def toggle_auto_refunds(call: types.CallbackQuery):
    cfg = load_config()
    current = bool(cfg.get("auto_refunds", False))
    if current:
        cfg["auto_refunds"] = False
        save_config(cfg)
        try:
            bot.answer_callback_query(call.id, "Автовозвраты выключены")
        except Exception:
            pass
        buyer_flow_settings(call)
        return

    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton("✅ Включить автовозвраты", callback_data="enable_auto_refunds"))
    kb.add(InlineKeyboardButton("◀️ Назад", callback_data="buyer_flow_settings"))
    txt = """
⚠️ <b>Автовозвраты</b>

Если включить эту настройку, AutoSMM сможет автоматически вернуть деньги покупателю, если заказ не удалось безопасно запустить.

Не включайте автовозвраты, пока не проверили свои панели и лоты.
    """.strip()
    bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=kb)

def enable_auto_refunds(call: types.CallbackQuery):
    cfg = load_config()
    cfg["auto_refunds"] = True
    save_config(cfg)
    try:
        bot.answer_callback_query(call.id, "Автовозвраты включены")
    except Exception:
        pass
    buyer_flow_settings(call)

def toggle_confirm_link(call: types.CallbackQuery):
    cfg = load_config()
    confirm_link = cfg.get("confirm_link", True)
    cfg["confirm_link"] = not confirm_link
    save_config(cfg)
    bot.answer_callback_query(call.id)
    buyer_flow_settings(call)


def toggle_send_auto_lots(call: types.CallbackQuery):
    global AUTO_LOTS_SEND_THREAD
    cfg = load_config()
    current_value = bool(cfg.get("send_auto_lots", False))
    new_value = not current_value
    cfg["send_auto_lots"] = new_value
    save_config(cfg)
    if new_value and RUNNING and cardinal_instance is not None:
        try:
            if not AUTO_LOTS_SEND_THREAD or not AUTO_LOTS_SEND_THREAD.is_alive():
                AUTO_LOTS_SEND_THREAD = threading.Thread(
                    target=start_auto_lots_sender,
                    args=(cardinal_instance,),
                    daemon=True,
                )
                AUTO_LOTS_SEND_THREAD.start()
        except Exception as ex:
            logger.warning(f"{LOGGER_PREFIX} AUTO LOTS THREAD START FAILED: {ex}")
    bot.answer_callback_query(call.id)
    misc_settings(call)



def change_send_interval(call: types.CallbackQuery):
    cfg = load_config()
    current_interval = cfg.get("send_auto_lots_interval", 30)
    _start_ui_input_flow(
        call,
        f"Текущий интервал отправки: {current_interval} минут\n\nВведите новый интервал отправки файла настроек в минутах (от 5 до 1440):",
        process_send_interval_change,
        back_target="misc_settings",
    )


def cancel_interval_change(call: types.CallbackQuery):
    ui_input_back_callback(call)


def process_send_interval_change(message: types.Message):
    try:
        new_interval = int((message.text or "").strip())
        if new_interval < 5:
            _repeat_ui_input_flow(message.chat.id, "❌ Интервал не может быть меньше 5 минут.")
            return
        if new_interval > 1440:
            _repeat_ui_input_flow(message.chat.id, "❌ Интервал не может быть больше 1440 минут (24 часа).")
            return

        cfg = load_config()
        cfg["send_auto_lots_interval"] = new_interval
        save_config(cfg)
        _clear_ui_input_state(message.chat.id)

        kb_ = InlineKeyboardMarkup()
        kb_.add(InlineKeyboardButton("◀️ Назад", callback_data="misc_settings"))
        bot.send_message(message.chat.id, f"✅ Интервал отправки файла настроек установлен: {new_interval} минут", reply_markup=kb_)
    except ValueError:
        _repeat_ui_input_flow(message.chat.id, "❌ Ошибка: Введите корректное число минут.")


def return_to_settings(call: types.CallbackQuery):
    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass
    waiting_for_lots_upload.discard(call.from_user.id)
    waiting_for_backup_restore_upload.discard(call.from_user.id)
    SEARCH_RESULT_CONTEXT.pop(int(call.message.chat.id), None)
    _clear_step_handler(call.message.chat.id)
    _clear_navigation_states(call.message.chat.id)

    _open_main_settings_menu(call.message.chat.id, message_id=call.message.message_id)


def api_settings_callback(call: types.CallbackQuery):
    api_settings_menu(call)


def api_service_callback(call: types.CallbackQuery):
    idx_ = int(call.data.split("_")[-1])
    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass
    _clear_step_handler(call.message.chat.id)
    _clear_navigation_states(call.message.chat.id)
    _open_api_service_card(call.message.chat.id, idx_, message_id=call.message.message_id)


def edit_apiurl(call: types.CallbackQuery):
    idx_ = int(call.data.split("_")[-1])
    cfg = load_config()
    service_cfg = (cfg.get("services") or {}).get(str(idx_)) or {}
    current_url = str(service_cfg.get("api_url") or "").strip() or "не задан"
    _start_ui_input_flow(
        call,
        f"Введите ссылку или домен для сервиса #{idx_}:\n\nТекущий URL: {current_url}",
        process_apiurl_change,
        idx_,
        back_target=f"api_service_{idx_}",
    )


def edit_apikey(call: types.CallbackQuery):
    idx_ = int(call.data.split("_")[-1])
    _start_ui_input_flow(
        call,
        f"Введите новый ключ для сервиса #{idx_}:",
        process_apikey_change,
        idx_,
        back_target=f"api_service_{idx_}",
    )


def edit_apiname(call: types.CallbackQuery):
    idx_ = int(call.data.split("_")[-1])
    cfg = load_config()
    service_cfg = (cfg.get("services") or {}).get(str(idx_)) or {}
    current_name = build_service_display_name(idx_, service_cfg.get("api_url"), service_cfg.get("name"))
    _start_ui_input_flow(
        call,
        f"Введите новое название сервиса #{idx_}:\n\nТекущее название: {current_name}",
        process_apiname_change,
        idx_,
        back_target=f"api_service_{idx_}",
    )


def edit_apinum(call: types.CallbackQuery):
    idx_ = int(call.data.split("_")[-1])
    _start_ui_input_flow(
        call,
        f"Введите новый номер для сервиса #{idx_}:",
        process_apinum_change,
        idx_,
        back_target=f"api_service_{idx_}",
    )


def check_balance(call: types.CallbackQuery):
    idx_ = int(call.data.split("_")[-1])
    check_balance_func(call, idx_)


TEMPLATE_EDITOR_DEFS = {
    "after_payment": {
        "title": "💸 Текст после оплаты",
        "button": "💸 После оплаты",
        "default": DEFAULT_AFTER_PAYMENT_TEMPLATE,
        "variables": [
            "• {buyer_username} — покупатель",
            "• {lot_title} — название лота",
            "• {order_id_funpay} — ID заказа FunPay",
            "• {order_price} — цена",
            "• {order_amount} — количество FunPay",
            "• {total_quantity} — итоговое количество услуги",
            "• {done_quantity} — выполнено",
            "• {left_quantity} — осталось",
            "• {progress_percent} — прогресс в процентах",
            "• {currency} — валюта",
        ],
    },
    "buyer_link_received_confirm": {
        "title": "✅ Подтверждение ссылки",
        "button": "✅ Подтверждение ссылки",
        "default": DEFAULT_LINK_CONFIRM_TEMPLATE,
        "variables": [
            "• {order_id_funpay} — ID заказа FunPay",
            "• {lot_title} — название лота",
            "• {link} — ссылка покупателя",
            "• {buyer_username} — покупатель",
            "• {order_amount} — количество FunPay",
            "• {order_price} — цена",
            "• {total_quantity} — итоговое количество услуги",
            "• {done_quantity} — выполнено",
            "• {left_quantity} — осталось",
            "• {progress_percent} — прогресс в процентах",
            "• {currency} — валюта",
        ],
    },
    "after_confirmation": {
        "title": "🚀 Текст после запуска заказа",
        "button": "🚀 После запуска заказа",
        "default": DEFAULT_AFTER_CONFIRMATION_TEMPLATE,
        "variables": [
            "• {lot_title} — название лота",
            "• {panel_order_id} — ID заказа в панели",
            "• {twiboost_id} — ID заказа в панели",
            "• {link} — ссылка покупателя",
            "• {order_id_funpay} — ID заказа FunPay",
            "• {total_quantity} — итоговое количество услуги",
            "• {done_quantity} — выполнено",
            "• {left_quantity} — осталось",
            "• {progress_percent} — прогресс в процентах",
        ],
    },
    "after_completed": {
        "title": "🎉 Текст после завершения",
        "button": "🎉 После завершения",
        "default": DEFAULT_AFTER_COMPLETED_TEMPLATE,
        "variables": [
            "• {lot_title} — название лота",
            "• {panel_order_id} — ID заказа в панели",
            "• {twiboost_id} — ID заказа в панели",
            "• {order_id_funpay} — ID заказа FunPay",
            "• {total_quantity} — итоговое количество услуги",
            "• {done_quantity} — выполнено",
            "• {left_quantity} — осталось",
            "• {progress_percent} — прогресс в процентах",
        ],
    },
    "after_review_bonus": {
        "title": "🎁 Текст благодарности за отзыв (бонус)",
        "button": "🎁 Бонус за отзыв",
        "default": DEFAULT_REVIEW_BONUS_TEMPLATE,
        "variables": [
            "• {order_id_funpay} — ID заказа FunPay",
            "• {bonus_quantity} — количество начисленного бонуса",
            "• {bonus_order_id} — ID бонусного заказа в панели",
            "• {lot_title} — название лота",
            "• {link} — ссылка покупателя",
        ],
    },
}


def edit_messages_menu(call: types.CallbackQuery):
    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass
    _clear_step_handler(call.message.chat.id)
    _clear_navigation_states(call.message.chat.id)
    text_ = """
💬 <b>Тексты сообщений</b>

Здесь настраиваются сообщения, которые видит покупатель.
    """.strip()
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton("💸 После оплаты", callback_data="edit_msg_payment"))
    kb.add(InlineKeyboardButton("✅ Подтверждение ссылки", callback_data="edit_msg_link_confirm"))
    kb.add(InlineKeyboardButton("🚀 После запуска заказа", callback_data="edit_msg_confirmation"))
    kb.add(InlineKeyboardButton("🎉 После завершения", callback_data="edit_msg_completion"))
    kb.add(InlineKeyboardButton("🎁 Бонус за отзыв", callback_data="edit_msg_review_bonus"))
    kb.add(InlineKeyboardButton("🔄 Сбросить тексты", callback_data="reset_message_texts_prompt"))
    kb.add(InlineKeyboardButton("◀️ Назад", callback_data="misc_settings"))
    bot.edit_message_text(text_, call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=kb)


def edit_msg_review_bonus(call: types.CallbackQuery):
    _show_template_editor_screen(call.message.chat.id, call.message.message_id, "after_review_bonus")


def _get_template_editor_def(template_key: str) -> Optional[Dict[str, Any]]:
    return TEMPLATE_EDITOR_DEFS.get(str(template_key or ""))


def _get_current_template_text(template_key: str) -> str:
    cfg = load_config()
    messages = cfg.get("messages") or {}
    meta = _get_template_editor_def(template_key) or {}
    return str(messages.get(template_key) or meta.get("default") or "")


def _render_template_view_text(template_key: str) -> str:
    meta = _get_template_editor_def(template_key) or {}
    title = meta.get("title", "Текст сообщения")
    template_text = _get_current_template_text(template_key)
    template_for_view = template_text
    warning = ""
    if len(template_for_view) > 3500:
        template_for_view = template_for_view[:3500].rstrip()
        warning = "\n\n⚠️ Текст очень длинный, показаны первые 3500 символов."
    variables = "\n".join(meta.get("variables") or [])
    return f"""{html.escape(title)}

Текущий текст:

<pre>{html.escape(template_for_view)}</pre>{warning}

Доступные переменные:
{html.escape(variables)}""".strip()


def _show_template_editor_screen(chat_id: int, message_id: Optional[int], template_key: str):
    if template_key not in TEMPLATE_EDITOR_DEFS:
        return
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton("✏️ Изменить текст", callback_data=f"template_edit_{template_key}"))
    kb.add(InlineKeyboardButton("🔄 Сбросить этот текст", callback_data=f"template_reset_prompt_{template_key}"))
    kb.add(InlineKeyboardButton("◀️ Назад", callback_data="edit_messages"))
    text_ = _render_template_view_text(template_key)
    if message_id is None:
        bot.send_message(chat_id, text_, parse_mode="HTML", reply_markup=kb)
    else:
        bot.edit_message_text(text_, chat_id, message_id, parse_mode="HTML", reply_markup=kb)


def template_view_callback(call: types.CallbackQuery):
    template_key = call.data.split("template_view_", 1)[1]
    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass
    _show_template_editor_screen(call.message.chat.id, call.message.message_id, template_key)


def template_edit_callback(call: types.CallbackQuery):
    template_key = call.data.split("template_edit_", 1)[1]
    meta = _get_template_editor_def(template_key)
    if not meta:
        edit_messages_menu(call)
        return
    _start_ui_input_flow(
        call,
        f"Отправьте новый текст для:\n{meta.get('title')}\n\nТекущий текст можно скопировать с прошлого экрана.",
        process_template_text_change,
        template_key,
        back_target="edit_messages",
    )


def template_reset_prompt_callback(call: types.CallbackQuery):
    template_key = call.data.split("template_reset_prompt_", 1)[1]
    meta = _get_template_editor_def(template_key)
    if not meta:
        edit_messages_menu(call)
        return
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton("✅ Сбросить этот текст", callback_data=f"template_reset_confirm_{template_key}"))
    kb.add(InlineKeyboardButton("◀️ Назад", callback_data=f"template_view_{template_key}"))
    bot.edit_message_text(f"Сбросить стандартный текст?\n\n{meta.get('title')}", call.message.chat.id, call.message.message_id, reply_markup=kb)


def template_reset_confirm_callback(call: types.CallbackQuery):
    template_key = call.data.split("template_reset_confirm_", 1)[1]
    meta = _get_template_editor_def(template_key)
    if not meta:
        edit_messages_menu(call)
        return
    cfg = load_config()
    messages = cfg.setdefault("messages", {})
    messages[template_key] = meta.get("default") or ""
    save_config(cfg)
    try:
        bot.answer_callback_query(call.id, "Текст сброшен")
    except Exception:
        pass
    _show_template_editor_screen(call.message.chat.id, call.message.message_id, template_key)


def process_template_text_change(message: types.Message, template_key: str):
    new_text = str(message.text or "").strip()
    if not new_text:
        _repeat_ui_input_flow(message.chat.id, "❌ Текст не может быть пустым.")
        return
    if template_key not in TEMPLATE_EDITOR_DEFS:
        _clear_ui_input_state(message.chat.id)
        bot.send_message(message.chat.id, "❌ Неизвестный текст сообщения.")
        return
    cfg = load_config()
    cfg.setdefault("messages", {})[template_key] = new_text
    save_config(cfg)
    _clear_ui_input_state(message.chat.id)
    bot.send_message(message.chat.id, "✅ Текст обновлён.")
    _show_template_editor_screen(message.chat.id, None, template_key)


def edit_msg_payment(call: types.CallbackQuery):
    _show_template_editor_screen(call.message.chat.id, call.message.message_id, "after_payment")


def edit_msg_confirmation(call: types.CallbackQuery):
    _show_template_editor_screen(call.message.chat.id, call.message.message_id, "after_confirmation")


def edit_msg_link_confirm(call: types.CallbackQuery):
    _show_template_editor_screen(call.message.chat.id, call.message.message_id, "buyer_link_received_confirm")


def edit_msg_completion(call: types.CallbackQuery):
    _show_template_editor_screen(call.message.chat.id, call.message.message_id, "after_completed")


def reset_message_texts_prompt(call: types.CallbackQuery):
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton("✅ Сбросить тексты", callback_data="reset_message_texts_confirm"))
    kb.add(InlineKeyboardButton("◀️ Назад", callback_data="edit_messages"))
    bot.edit_message_text("Сбросить стандартные тексты AutoSMM?", call.message.chat.id, call.message.message_id, reply_markup=kb)


def reset_message_texts_confirm(call: types.CallbackQuery):
    cfg = load_config()
    cfg.setdefault("messages", {})
    for key, meta in TEMPLATE_EDITOR_DEFS.items():
        cfg["messages"][key] = meta.get("default") or ""
    _ensure_config_defaults(cfg)
    save_config(cfg)
    try:
        bot.answer_callback_query(call.id, "Тексты сброшены")
    except Exception:
        pass
    edit_messages_menu(call)


def _build_template_preview(text_value: str, limit: int = 450) -> str:
    raw = str(text_value or "").strip()
    if len(raw) > limit:
        raw = raw[:limit].rstrip() + "…"
    return html.escape(raw) if raw else "—"


def add_service(call: types.CallbackQuery):
    _start_ui_input_flow(
        call,
        "Введите номер нового сервиса (число):",
        process_add_service,
        back_target="api_settings",
    )


def delete_service(call: types.CallbackQuery):
    _start_ui_input_flow(
        call,
        "Введите номер панели для удаления:",
        process_delete_service,
        back_target="api_settings",
    )


def process_add_service(message: types.Message):
    try:
        srv_num = int(str(message.text or "").strip())
        if srv_num < 1:
            raise ValueError
    except ValueError:
        _repeat_ui_input_flow(message.chat.id, "❌ Ошибка: Номер сервиса должен быть положительным числом.")
        return

    cfg = load_config()
    services = cfg.get("services", {}) or {}
    service_key = str(srv_num)
    if service_key in services:
        _repeat_ui_input_flow(message.chat.id, f"❌ Сервис #{srv_num} уже существует.")
        return

    services[service_key] = {
        "name": build_service_display_name(srv_num, "https://example.com/api/v2", None),
        "api_url": "https://example.com/api/v2",
        "api_key": "YOUR_API_KEY",
    }
    cfg["services"] = {k: v for k, v in _sort_service_items(services)}
    save_config(cfg)
    _clear_ui_input_state(message.chat.id)
    _open_api_service_card(message.chat.id, srv_num)


def process_delete_service(message: types.Message):
    try:
        srv_num = int(str(message.text or "").strip())
    except ValueError:
        _repeat_ui_input_flow(message.chat.id, "❌ Ошибка: Номер сервиса должен быть числом.")
        return

    cfg = load_config()
    services = cfg.get("services", {}) or {}
    service_key = str(srv_num)
    if service_key not in services:
        _repeat_ui_input_flow(message.chat.id, f"❌ Сервис #{srv_num} не существует.")
        return

    del services[service_key]
    cfg["services"] = {k: v for k, v in _sort_service_items(services)}
    save_config(cfg)
    _clear_ui_input_state(message.chat.id)
    _open_api_menu(message.chat.id)


def set_notification_chat_id(call: types.CallbackQuery):
    _start_ui_input_flow(
        call,
        "Отправьте ID Telegram-чата для уведомлений.\n\nМожно нажать «Использовать этот чат» в предыдущем меню.",
        process_notification_chat_id,
        back_target="seller_notifications_settings",
    )


def process_notification_chat_id(message: types.Message):
    raw_text = str(message.text or "").strip()
    if raw_text.lower() == "/chatid":
        bot.send_message(
            message.chat.id,
            f"ID этого чата: {message.chat.id}\n\nОтправьте ID чата числом или нажмите «Использовать этот чат» в меню уведомлений.",
            reply_markup=_build_ui_input_keyboard(message.chat.id),
        )
        state = _get_ui_input_state(message.chat.id)
        if state:
            try:
                bot.register_next_step_handler(message, state["next_handler"], *state.get("handler_args", ()))
            except Exception:
                pass
        return
    try:
        new_chat_id = int(raw_text)
        cfg = load_config()
        cfg["notification_chat_id"] = new_chat_id
        save_config(cfg)
        _clear_ui_input_state(message.chat.id)
        kb_ = InlineKeyboardMarkup()
        kb_.add(InlineKeyboardButton("◀️ Назад", callback_data="seller_notifications_settings"))
        bot.send_message(message.chat.id, f"✅ Чат уведомлений установлен: {new_chat_id}", reply_markup=kb_)
    except ValueError:
        _repeat_ui_input_flow(message.chat.id, "❌ Ошибка: отправьте ID чата числом.")


def cleanup_old_files_manual(call: types.CallbackQuery):
    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass

    waiting_for_lots_upload.discard(call.from_user.id)
    _clear_step_handler(call.message.chat.id)
    _clear_navigation_states(call.message.chat.id)
    txt_, kb = build_old_files_confirm_text_and_kb()
    _send_or_edit_text(call.message.chat.id, txt_, kb, message_id=call.message.message_id)

def cleanup_old_files_later(call: types.CallbackQuery):
    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass

    set_old_files_cleanup_cooldown(days=1)
    _open_main_settings_menu(call.message.chat.id, message_id=call.message.message_id)


def cleanup_old_files_prompt(call: types.CallbackQuery):
    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass

    txt_, kb = build_old_files_confirm_text_and_kb()
    _send_or_edit_text(call.message.chat.id, txt_, kb, message_id=call.message.message_id)


def cleanup_old_files_cancel(call: types.CallbackQuery):
    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass

    autosmm_cleanup_menu(call)

def cleanup_old_files_confirm(call: types.CallbackQuery):
    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass

    old_files = find_old_autosmm_files()
    if not old_files:
        txt_, kb = build_old_files_not_found_text_and_kb()
        _send_or_edit_text(call.message.chat.id, txt_, kb, message_id=call.message.message_id)
        return

    failed_files: List[str] = []
    for old_file in old_files:
        try:
            old_file.unlink()
        except Exception:
            failed_files.append(old_file.name)
            logger.exception("Не удалось удалить старый файл AutoSMM: %s", old_file)

    if failed_files:
        txt_ = "❌ <b>Не удалось удалить часть старых файлов AutoSMM</b>\n\n" + "\n".join(f"• {html.escape(name)}" for name in failed_files)
        kb = InlineKeyboardMarkup(row_width=1)
        kb.add(InlineKeyboardButton("◀️ Назад", callback_data="cleanup_old_files_cancel"))
        _send_or_edit_text(call.message.chat.id, txt_, kb, message_id=call.message.message_id)
        return

    clear_old_files_cleanup_cooldown()
    txt_, kb = build_old_files_removed_text_and_kb()
    _send_or_edit_text(call.message.chat.id, txt_, kb, message_id=call.message.message_id)


def files_menu_callback(call: types.CallbackQuery):
    files_menu(call)


def misc_settings_callback(call: types.CallbackQuery):
    misc_settings(call)


def links_menu_callback(call: types.CallbackQuery):
    links_menu(call)


def _find_order_by_panel_order_id(panel_order_id: Any) -> Optional[Dict]:
    target = str(panel_order_id or "").strip()
    if not target:
        return None
    matches = []
    for order_record in orders.load_orders_data():
        if str(order_record.get("panel_order_id") or order_record.get("twiboost_id") or order_record.get("id_zakaz") or "").strip() == target:
            matches.append(order_record)
    if len(matches) > 1:
        logger.warning("ORDER REF AMBIGUOUS: panel_order_id=%s matched %s local records", target, len(matches))
        return None
    return matches[0] if matches else None


def _normalize_order_ref_for_lookup(raw_ref: Any) -> str:
    return str(raw_ref or "").strip().lstrip("#").upper()


def _find_order_by_any_order_ref(raw_ref: Any) -> Optional[Dict]:
    ref = _normalize_order_ref_for_lookup(raw_ref)
    if not ref:
        return None
    all_orders = [order for order in orders.load_orders_data() if isinstance(order, dict)]

    def _funpay_matches() -> List[Dict]:
        result = []
        for order_record in all_orders:
            for field_name in ("order_id", "order_id_funpay"):
                value = _normalize_order_ref_for_lookup(order_record.get(field_name))
                if value and value == ref:
                    result.append(order_record)
                    break
        return result

    def _panel_matches() -> List[Dict]:
        result = []
        for order_record in all_orders:
            for field_name in ("panel_order_id", "twiboost_id", "id_zakaz"):
                value = str(order_record.get(field_name) or "").strip()
                if value and value == ref:
                    result.append(order_record)
                    break
        return result

    ordered_matchers = (_panel_matches, _funpay_matches) if ref.isdigit() else (_funpay_matches, _panel_matches)
    for matcher in ordered_matchers:
        matches = matcher()
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            logger.warning("ORDER REF AMBIGUOUS: ref=%s matched %s local records", ref, len(matches))
            return None
    return None

def _buyer_can_access_order(order_record: Dict, buyer_id: Any, chat_id: Any) -> bool:
    if not isinstance(order_record, dict):
        return False
    if buyer_id not in (None, "") and str(order_record.get("buyer_id")) == str(buyer_id):
        return True
    if chat_id not in (None, "") and str(order_record.get("chat_id")) == str(chat_id):
        return True
    return False


# =========================================================
# EVENT HANDLERS / INIT
# =========================================================

def _is_funpay_system_message(msg_obj: Any) -> bool:
    """Проверяет, что сообщение является системным уведомлением FunPay, а не текстом от покупателя."""
    if msg_obj is None:
        return False
    author_id = getattr(msg_obj, "author_id", None)
    if author_id == 0:
        return True
    msg_type = getattr(msg_obj, "type", None)
    non_sys = getattr(getattr(enums, "MessageTypes", None), "NON_SYSTEM", None)
    if msg_type is not None and non_sys is not None and msg_type != non_sys:
        return True
    return False


def auto_smm_handler(c: Cardinal, e, *args):
    if not RUNNING:
        return

    my_id = c.account.id

    if isinstance(e, NewMessageEvent):
        if e.message.author_id == my_id:
            return

        msg_text_raw = e.message.text or ""
        msg_text = normalize_incoming_text(msg_text_raw)
        msg_author_id = e.message.author_id
        msg_chat_id = e.message.chat_id
        is_system_msg = _is_funpay_system_message(e.message)

        logger.info(f"Новое сообщение от {e.message.author}: {msg_text}")

        if is_system_msg:
            if _sync_funpay_status_from_message(msg_text):
                return

            rev_order_id, rev_stars = _extract_review_from_message(msg_text)
            if rev_order_id:
                rev_order = orders.get_order_data(rev_order_id)
                if rev_order:
                    threading.Thread(
                        target=_check_and_process_review_bonus,
                        args=(c, rev_order, rev_stars),
                        daemon=True,
                    ).start()
                return
            return

        if _handle_buyer_commands_command(c, msg_text, msg_author_id, msg_chat_id):
            return

        if _handle_buyer_smm_command(c, msg_text, msg_author_id, msg_chat_id):
            return

        if _handle_buyer_link_command(c, msg_text, msg_author_id, msg_chat_id):
            return

        if _handle_buyer_cancel_command(c, msg_text, msg_author_id, msg_chat_id):
            return

        m_check = re.match(r'^чек\s+(.+?)\s*$', msg_text, re.IGNORECASE)
        if m_check:
            raw_ref = m_check.group(1).strip()
            found = _find_order_by_any_order_ref(raw_ref)
            if not found:
                _send_buyer_message(c, msg_chat_id, ORDER_NOT_FOUND_TEXT)
                return
            if not _buyer_can_access_order(found, msg_author_id, msg_chat_id):
                _send_buyer_message(c, msg_chat_id, ORDER_NOT_FOUND_TEXT)
                return

            if _is_order_refundedish(found):
                progress_text = _format_buyer_progress(found)
                _send_buyer_message(c, msg_chat_id, f"📦 {_format_buyer_lot_title(found)}\n\nСтатус: недоступен после возврата\nПрогресс: {progress_text}")
                return

            panel_order_id = _get_panel_order_id(found)
            if panel_order_id is None:
                state = _get_buyer_flow_state(found)
                if state == BUYER_STATE_WAITING_CONFIRM:
                    _send_buyer_message(c, msg_chat_id, "Ссылка ожидает подтверждения. Напишите + или -.")
                else:
                    _send_buyer_message(c, msg_chat_id, "Заказ ещё не запущен. Отправьте ссылку для запуска.")
                return

            service_number = _safe_int(found.get("service_number")) or 1
            result = _fetch_single_order_status(service_number, panel_order_id)
            order_id_funpay = str(found.get("order_id") or found.get("order_id_funpay") or "")
            if result.get("ok"):
                _apply_status_result(c, found, result)
                found = orders.get_order_data(order_id_funpay) or found
                status_text = _human_panel_status(found)
                quantity_text = _format_buyer_progress(found)
                _send_buyer_message(
                    c,
                    msg_chat_id,
                    f"📦 {_format_buyer_lot_title(found)}\n\nСтатус: {status_text}\nПрогресс: {quantity_text}\n\nПожалуйста, не злоупотребляйте командой.\nМы уведомим вас, когда заказ будет завершён.",
                )
            else:
                if order_id_funpay:
                    orders.update_order_fields(order_id_funpay, status_last_error=result.get("error") or "status_error", status_last_checked_at=_now_str(), updated_at=_now_str())
                _send_buyer_message(c, msg_chat_id, "Не удалось проверить статус. Попробуйте позже или напишите продавцу.")
            return

        m_refill = re.match(r'^рефилл\s+(.+?)\s*$', msg_text, re.IGNORECASE)
        if m_refill:
            raw_ref = m_refill.group(1).strip()
            found = _find_order_by_any_order_ref(raw_ref)
            if not found:
                _send_buyer_message(c, msg_chat_id, ORDER_NOT_FOUND_TEXT)
                return
            if not _buyer_can_access_order(found, msg_author_id, msg_chat_id):
                _send_buyer_message(c, msg_chat_id, ORDER_NOT_FOUND_TEXT)
                return
            if _apply_refund_gate(c, found, notify_chat_id=msg_chat_id, force_check=True):
                return

            panel_order_id = _get_panel_order_id(found)
            if panel_order_id is None:
                _send_buyer_message(c, msg_chat_id, "Заказ ещё не запущен. Рефилл будет доступен только после запуска заказа.")
                return

            cfg = load_config()
            service_cfg = cfg.get("services", {}).get(str(found.get("service_number")))
            if not service_cfg:
                _send_buyer_message(c, msg_chat_id, "Рефилл недоступен для этого заказа.\n\nВозможные причины:\nуслуга не поддерживает гарантию, заказ ещё выполняется или срок гарантии истёк.")
                return
            api_url = service_cfg.get("api_url")
            api_key = service_cfg.get("api_key")
            invalid_key_payload = _validate_api_key_for_action(found.get("service_number"), "refill", api_key)
            if invalid_key_payload:
                _send_buyer_message(c, msg_chat_id, "Рефилл недоступен для этого заказа.\n\nВозможные причины:\nуслуга не поддерживает гарантию, заказ ещё выполняется или срок гарантии истёк.")
                return
            try:
                rr = requests.get(
                    api_url,
                    params={"action": "refill", "order": panel_order_id, "key": api_key},
                    timeout=15,
                )
                rr.raise_for_status()
                rdata = rr.json()
                st_ = rdata.get("status", 0)
                if str(st_).lower() in ("1", "true", "success"):
                    _send_buyer_message(
                        c,
                        msg_chat_id,
                        f"🔄 Рефилл запрошен.\n\nID заказа в сервисе: {panel_order_id}\n\nЕсли услуга поддерживает гарантию, панель обработает запрос автоматически.",
                    )
                else:
                    _send_buyer_message(c, msg_chat_id, "Рефилл недоступен для этого заказа.\n\nВозможные причины:\nуслуга не поддерживает гарантию, заказ ещё выполняется или срок гарантии истёк.")
            except Exception:
                _send_buyer_message(c, msg_chat_id, "Не удалось запросить рефилл. Попробуйте позже или напишите продавцу.")
            return

        if _handle_buyer_flow_message(c, msg_text, msg_author_id, msg_chat_id):
            return

    elif isinstance(e, NewOrderEvent):
        order_ = e.order
        orderID = order_.id
        orderDesc = order_.description
        orderAmount = order_.amount
        orderPrice = order_.price

        logger.info(f"Новый заказ #{orderID}: {orderDesc}, x{orderAmount}")

        if orders.get_order_data(str(orderID)):
            logger.info(f"{LOGGER_PREFIX} Заказ #{orderID} уже обработан ранее. Пропуск дубликата.")
            return

        cfg = load_config()

        od_full = None
        try:
            od_full = c.account.get_order(orderID)
        except Exception as ex:
            logger.warning(f"{LOGGER_PREFIX} Не удалось получить детали заказа #{orderID} через get_order: {ex}")
        buyer_chat_id = getattr(od_full, "chat_id", None) if od_full is not None else getattr(order_, "chat_id", None)
        buyer_id = getattr(od_full, "buyer_id", None) if od_full is not None else getattr(order_, "buyer_id", None)
        buyer_username = getattr(od_full, "buyer_username", None) if od_full is not None else getattr(order_, "buyer_username", "")
        if buyer_chat_id is None:
            logger.error(f"{LOGGER_PREFIX} Не удалось определить chat_id покупателя для заказа #{orderID}")
            return

        order_lot_id = _safe_int(getattr(order_, "lot_id", None))
        if order_lot_id is None:
            order_lot_id = _safe_int(getattr(od_full, "lot_id", None))
        lot_result = resolve_lot_by_description(orderDesc, orderAmount, lot_id=order_lot_id)
        if not lot_result.get("ok"):
            error_code = str(lot_result.get("error") or "no_match")

            if _is_lot_match_no_match(lot_result):
                logger.info(
                    "AUTO SMM SKIP NON-AUTOSMM ORDER: order=%s, description=%r",
                    orderID,
                    str(orderDesc or "")[:300],
                )
                return

            stop_reason = "lot_match_ambiguous" if _is_lot_match_ambiguous(lot_result) else "lot_match_failed"
            logger.warning(
                "LOT MATCH MANUAL CHECK: order=%s, error=%s",
                orderID,
                error_code,
            )
            _upsert_buyer_flow_order_record(
                chat_id=buyer_chat_id,
                buyer_id=buyer_id,
                buyer_username=buyer_username,
                order_id_funpay=str(orderID),
                lot_title=str(orderDesc or "SMM-заказ"),
                order_price=orderPrice,
                order_amount=orderAmount,
                service_id=0,
                real_amount=0,
                service_number=0,
                funpay_status="open",
                state=BUYER_STATE_FAILED,
                saved_link=None,
            )
            orders.update_order_fields(
                str(orderID),
                status="unknown",
                buyer_flow_state=BUYER_STATE_FAILED,
                status_stop_reason=stop_reason,
                updated_at=_now_str(),
            )
            _send_lot_match_manual_alert(orderID, orderDesc, lot_result)
            _send_buyer_message(c, buyer_chat_id, BUYER_LOT_MATCH_MANUAL_TEXT)
            return

        service_id = lot_result.get("service_id")
        real_amount = lot_result.get("real_amount")
        srv_number = lot_result.get("service_number", 1)
        matched_lot_title = lot_result.get("lot_title") or orderDesc
        orders_info[orderID] = {
            "buyer_id": buyer_id,
            "chat_id": buyer_chat_id,
            "summa": orderPrice
        }

        save_order_info(orderID, orderPrice, orderDesc, 0)
        _upsert_buyer_flow_order_record(
            chat_id=buyer_chat_id,
            buyer_id=buyer_id,
            buyer_username=buyer_username,
            order_id_funpay=str(orderID),
            lot_title=matched_lot_title,
            order_price=orderPrice,
            order_amount=orderAmount,
            service_id=service_id,
            real_amount=real_amount,
            service_number=srv_number,
            funpay_status="open",
            state=BUYER_STATE_WAITING_LINK,
        )
        if lot_result.get("lot_key"):
            orders.update_order_fields(str(orderID), lot_key=str(lot_result.get("lot_key")))

        order_record = orders.get_order_data(str(orderID)) or {}
        msg_payment = _render_template(
            cfg.get("messages", {}).get("after_payment", "❤️ Спасибо за оплату! Укажите ссылку для запуска заказа."),
            order_record,
            {
                "buyer_username": buyer_username,
                "lot_title": matched_lot_title,
                "orderDesc": matched_lot_title,
                "order_id_funpay": orderID,
                "order_price": orderPrice,
                "orderPrice": orderPrice,
                "order_amount": orderAmount,
                "orderAmount": orderAmount,
                "currency": "RUB",
                "total_quantity": real_amount,
                "done_quantity": 0,
                "left_quantity": real_amount,
                "progress_percent": 0,
                "funpay_status": "open",
                "panel_status": "",
            },
        )
        _send_buyer_message(c, buyer_chat_id, msg_payment)

        waiting_for_link[str(orderID)] = {
            "buyer_id": buyer_id,
            "chat_id": buyer_chat_id,
            "buyer_username": buyer_username,
            "service_id": service_id,
            "real_amount": real_amount,
            "order_id_funpay": str(orderID),
            "price": orderPrice,
            "service_number": srv_number,
            "lot_title": matched_lot_title,
            "state": BUYER_STATE_WAITING_LINK,
            "step": "await_link"
        }





def send_chat_id(message: types.Message):
    try:
        bot.send_message(
            message.chat.id,
            f"🆔 <b>Chat ID</b>\n\n"
            f"Текущий chat_id:\n"
            f"<code>{h(message.chat.id)}</code>\n\n"
            f"<i>Используйте его в настройках уведомлений AutoSMM.</i>",
            parse_mode="HTML"
        )
    except Exception as ex:
        logger.warning(f"CHATID COMMAND FAILED: {ex}")


# =========================================================
# AUTO-CREATE FUNPAY LOTS BY TEMPLATE (v0.0.11 · @tekzorr)
# =========================================================

def _smm_get_ac_tpl(cfg: Dict) -> Dict[str, Any]:
    _ensure_config_defaults(cfg)
    tpl = cfg.get("autocreate_tpl")
    if not isinstance(tpl, dict):
        tpl = {}
        cfg["autocreate_tpl"] = tpl
    tpl.setdefault("node_id", 0)
    tpl.setdefault("service_number", 1)
    tpl.setdefault("amount", 1000)
    tpl.setdefault("title_ru", "⚡ {name} | {qty} шт. | АВТОВЫДАЧА 24/7")
    tpl.setdefault("title_en", "⚡ {name} | {qty} pcs | INSTANT AUTO-DELIVERY 24/7")
    tpl.setdefault(
        "desc_ru",
        "🚀 Автоматическая выдача 24/7 — старт сразу после оплаты!\n\n• Услуга: {name}\n• Количество: {qty} шт.\n\n📌 После оплаты отправьте ссылку в чат заказа.",
    )
    tpl.setdefault(
        "desc_en",
        "🚀 24/7 Instant Auto-Delivery!\n\n• Service: {name}\n• Quantity: {qty} pcs\n\n📌 Send your link in the order chat after payment.",
    )
    return tpl


def _smm_render_tpl_str(template: str, name: str, qty: int, price: float) -> str:
    price_str = f"{price:g}"
    out = str(template or "")
    out = out.replace("{name}", str(name)).replace("{qty}", str(qty)).replace("{price}", price_str)
    return out.strip()


def _smm_parse_batch_lines(raw_text: str) -> Tuple[List[Dict[str, Any]], List[str]]:
    parsed: List[Dict[str, Any]] = []
    errors: List[str] = []
    for idx, line in enumerate((raw_text or "").splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        parts = [p.strip() for p in s.split("|")]
        if len(parts) < 4:
            errors.append(f"Строка {idx}: нужно 4 поля через | (Название | service_id | кол-во | цена)")
            continue
        name_raw, sid_raw, qty_raw, price_raw = parts[0], parts[1], parts[2], parts[3]
        try:
            sid = int(sid_raw)
            qty = int(qty_raw)
            price = float(price_raw.replace(",", "."))
            if not name_raw or sid <= 0 or qty <= 0 or price <= 0:
                raise ValueError("значения должны быть > 0")
            parsed.append({"name": name_raw, "service_id": sid, "quantity": qty, "price": price})
        except Exception as ex:
            errors.append(f"Строка {idx} ({s[:40]}): ошибка формата ({ex})")
    return parsed, errors


def _smm_create_funpay_lot(c: Optional[Cardinal], tpl: Dict[str, Any], item: Dict[str, Any]) -> Tuple[bool, Optional[int], str]:
    if c is None or not getattr(c, "account", None):
        return False, None, "Cardinal account недоступен"
    if _FPLotFields is None:
        return False, None, "FunPayAPI.types.LotFields недоступен в текущей версии Cardinal"
    node_id = int(tpl.get("node_id") or 0)
    if node_id <= 0:
        return False, None, "Не указан node_id категории FunPay"

    acc = c.account
    title_ru = _smm_render_tpl_str(tpl["title_ru"], item["name"], item["quantity"], item["price"])[:100]
    title_en = _smm_render_tpl_str(tpl["title_en"], item["name"], item["quantity"], item["price"])[:100]
    desc_ru = _smm_render_tpl_str(tpl["desc_ru"], item["name"], item["quantity"], item["price"])
    desc_en = _smm_render_tpl_str(tpl["desc_en"], item["name"], item["quantity"], item["price"])

    before_ids = set()
    try:
        for l_obj in (acc.get_my_subcategory_lots(node_id) or []):
            lid = getattr(l_obj, "id", None)
            if lid is not None:
                before_ids.add(int(lid))
    except Exception:
        pass

    fields = {
        "csrf_token": str(getattr(acc, "csrf_token", "") or ""),
        "offer_id": "0",
        "node_id": str(node_id),
        "location": "trade",
        "deleted": "",
        "fields[summary][ru]": title_ru,
        "fields[summary][en]": title_en,
        "fields[desc][ru]": desc_ru,
        "fields[desc][en]": desc_en,
        "fields[payment_msg][ru]": "",
        "fields[payment_msg][en]": "",
        "price": f"{float(item['price']):.2f}",
        "amount": str(int(tpl.get("amount") or 1000)),
        "active": "on",
    }

    subcat = None
    try:
        subcat = acc.get_subcategory(enums.SubCategoryTypes.COMMON, node_id)
    except Exception:
        subcat = None
    currency = getattr(acc, "currency", None)

    try:
        try:
            lf = _FPLotFields(0, fields, subcategory=subcat, currency=currency)
        except TypeError:
            lf = _FPLotFields(0, fields)
        if hasattr(acc, "save_lot"):
            acc.save_lot(lf)
        else:
            acc.save_lot_fields(lf)
    except Exception as ex:
        return False, None, f"Ошибка FunPay при сохранении лота: {ex}"

    created_id: Optional[int] = None
    try:
        after_lots = acc.get_my_subcategory_lots(node_id) or []
        new_lots = [l_obj for l_obj in after_lots if getattr(l_obj, "id", None) is not None and int(l_obj.id) not in before_ids]
        for l_obj in new_lots:
            if title_ru.lower() in str(getattr(l_obj, "description", "") or getattr(l_obj, "title", "") or "").lower():
                created_id = int(l_obj.id)
                break
        if created_id is None and new_lots:
            created_id = max(int(l_obj.id) for l_obj in new_lots)
    except Exception:
        pass

    return True, created_id, title_ru


def _smm_bind_created_lot(cfg: Dict, lot_id: int, item: Dict[str, Any], service_number: int) -> str:
    lot_map = cfg.setdefault("lot_mapping", {})
    indices = []
    for lk in lot_map.keys():
        if str(lk).startswith("lot_"):
            try:
                indices.append(int(str(lk).split("_", 1)[1]))
            except Exception:
                continue
    new_key = f"lot_{max(indices, default=0) + 1}"
    lot_map[new_key] = {
        "lot_id": int(lot_id),
        "name": f"{item['name']} ({item['quantity']} шт.)",
        "service_id": int(item["service_id"]),
        "quantity": int(item["quantity"]),
        "service_number": int(service_number),
        "fallback_service_number": None,
        "fallback_service_id": None,
        "link_target_type": "auto",
        "review_bonus_enabled": False,
        "review_bonus_mode": "percent",
        "review_bonus_value": 10.0,
        "hide_reasons": [],
    }
    _ensure_lot_defaults(lot_map[new_key])
    save_config(cfg)
    return new_key


def _render_smm_autocreate_menu(cfg: Dict) -> Tuple[str, InlineKeyboardMarkup]:
    tpl = _smm_get_ac_tpl(cfg)
    node_id = int(tpl.get("node_id") or 0)
    snum = int(tpl.get("service_number") or 1)
    txt = (
        "<b>✨ Автосоздание лотов на FunPay по шаблону</b>\n\n"
        f"🎯 Категория (node_id): <code>{node_id if node_id else 'не задана'}</code>\n"
        f"🔌 SMM-панель по умолчанию: <b>№{snum}</b>\n"
        f"📦 Кол-во в наличии: <b>{tpl.get('amount', 1000)}</b>\n\n"
        f"<b>Шаблон названия RU:</b>\n<code>{h(tpl['title_ru'])}</code>\n"
        f"<b>Шаблон названия EN:</b>\n<code>{h(tpl['title_en'])}</code>\n\n"
        "<i>Доступные переменные: <code>{name}</code>, <code>{qty}</code>, <code>{price}</code>.\n"
        "После создания каждый лот автоматически привязывается в AutoSMM для автовыдачи!</i>"
    )
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(InlineKeyboardButton("🚀 Создать лоты по списку", callback_data="smm_ac_run_batch"))
    kb.row(
        InlineKeyboardButton("🎯 Задать категорию FP", callback_data="smm_ac_set_node"),
        InlineKeyboardButton(f"🔌 Панель №{snum}", callback_data="smm_ac_toggle_panel"),
    )
    kb.row(
        InlineKeyboardButton("✏️ Шаблон названия", callback_data="smm_ac_set_title"),
        InlineKeyboardButton("📝 Шаблон описания", callback_data="smm_ac_set_desc"),
    )
    kb.add(InlineKeyboardButton("◀️ Назад в AutoSMM", callback_data="return_to_settings"))
    return txt, kb


def smm_autocreate_menu(call: types.CallbackQuery):
    _clear_step_handler(call.message.chat.id)
    cfg = load_config()
    txt, kb = _render_smm_autocreate_menu(cfg)
    _send_or_edit_text(call.message.chat.id, txt, kb, message_id=call.message.message_id)


def smm_ac_toggle_panel(call: types.CallbackQuery):
    cfg = load_config()
    tpl = _smm_get_ac_tpl(cfg)
    services = cfg.get("services") or {"1": {}}
    keys = sorted([int(k) for k in services.keys() if str(k).isdigit()]) or [1]
    cur = int(tpl.get("service_number") or 1)
    nxt = keys[(keys.index(cur) + 1) % len(keys)] if cur in keys else keys[0]
    tpl["service_number"] = nxt
    save_config(cfg)
    txt, kb = _render_smm_autocreate_menu(cfg)
    _send_or_edit_text(call.message.chat.id, txt, kb, message_id=call.message.message_id)


def smm_ac_set_node(call: types.CallbackQuery):
    _clear_step_handler(call.message.chat.id)
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("❌ Отмена", callback_data="smm_autocreate_menu"))
    msg = bot.send_message(
        call.message.chat.id,
        "🎯 Отправь <b>node_id</b> раздела FunPay (число) или ссылку на раздел (например: <code>https://funpay.com/lots/1234/</code>):",
        parse_mode="HTML",
        reply_markup=kb,
    )
    bot.register_next_step_handler(msg, _smm_ac_process_node)


def _smm_ac_process_node(message: types.Message):
    raw = str(message.text or "").strip()
    m = re.search(r"(\d{2,7})", raw)
    if not m:
        bot.send_message(message.chat.id, "❌ Не найдено число node_id. Попробуй снова через меню.")
        return
    cfg = load_config()
    tpl = _smm_get_ac_tpl(cfg)
    tpl["node_id"] = int(m.group(1))
    save_config(cfg)
    txt, kb = _render_smm_autocreate_menu(cfg)
    _send_or_edit_text(message.chat.id, f"✅ Категория FP установлена: <code>{tpl['node_id']}</code>\n\n" + txt, kb)


def smm_ac_set_title(call: types.CallbackQuery):
    _clear_step_handler(call.message.chat.id)
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("❌ Отмена", callback_data="smm_autocreate_menu"))
    msg = bot.send_message(
        call.message.chat.id,
        "✏️ Отправь шаблон названия в формате (RU и EN с новой строки):\n"
        "<code>⚡ {name} | {qty} шт. | АВТОВЫДАЧА</code>\n"
        "<code>⚡ {name} | {qty} pcs | AUTO-DELIVERY</code>\n\n"
        "<i>Если отправишь 1 строку — она применится к RU.</i>",
        parse_mode="HTML",
        reply_markup=kb,
    )
    bot.register_next_step_handler(msg, _smm_ac_process_title)


def _smm_ac_process_title(message: types.Message):
    lines = [l.strip() for l in str(message.text or "").splitlines() if l.strip()]
    if not lines:
        return
    cfg = load_config()
    tpl = _smm_get_ac_tpl(cfg)
    tpl["title_ru"] = lines[0]
    if len(lines) >= 2:
        tpl["title_en"] = lines[1]
    save_config(cfg)
    txt, kb = _render_smm_autocreate_menu(cfg)
    _send_or_edit_text(message.chat.id, "✅ Шаблон названия обновлён!\n\n" + txt, kb)


def smm_ac_set_desc(call: types.CallbackQuery):
    _clear_step_handler(call.message.chat.id)
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("❌ Отмена", callback_data="smm_autocreate_menu"))
    msg = bot.send_message(
        call.message.chat.id,
        "📝 Отправь новый шаблон описания RU (можно использовать <code>{name}</code>, <code>{qty}</code>, <code>{price}</code>).\n"
        "Чтобы задать и EN-описание, отдели его строкой <code>---</code>:",
        parse_mode="HTML",
        reply_markup=kb,
    )
    bot.register_next_step_handler(msg, _smm_ac_process_desc)


def _smm_ac_process_desc(message: types.Message):
    raw = str(message.text or "").strip()
    if not raw:
        return
    cfg = load_config()
    tpl = _smm_get_ac_tpl(cfg)
    if "\n---\n" in raw:
        ru_part, en_part = raw.split("\n---\n", 1)
        tpl["desc_ru"] = ru_part.strip()
        tpl["desc_en"] = en_part.strip()
    else:
        tpl["desc_ru"] = raw
    save_config(cfg)
    txt, kb = _render_smm_autocreate_menu(cfg)
    _send_or_edit_text(message.chat.id, "✅ Шаблон описания обновлён!\n\n" + txt, kb)


def smm_ac_run_batch(call: types.CallbackQuery):
    _clear_step_handler(call.message.chat.id)
    cfg = load_config()
    tpl = _smm_get_ac_tpl(cfg)
    if not int(tpl.get("node_id") or 0):
        bot.answer_callback_query(call.id, "Сначала задай категорию FunPay (node_id)!", show_alert=True)
        return
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("❌ Отмена", callback_data="smm_autocreate_menu"))
    msg = bot.send_message(
        call.message.chat.id,
        "🚀 <b>Массовое создание лотов на FunPay</b>\n\n"
        "Отправь список услуг (по 1 лоту на строку) в формате:\n"
        "<code>Название | ID_услуги_панели | Количество | Цена_руб</code>\n\n"
        "<b>Пример:</b>\n"
        "<code>Подписчики Telegram | 145 | 100 | 35</code>\n"
        "<code>Подписчики Telegram | 145 | 500 | 149</code>\n"
        "<code>Просмотры TikTok | 212 | 1000 | 19</code>\n\n"
        "Каждый созданный лот сразу привяжется к AutoSMM!",
        parse_mode="HTML",
        reply_markup=kb,
    )
    bot.register_next_step_handler(msg, _smm_ac_process_batch)


def _smm_ac_process_batch(message: types.Message):
    items, errors = _smm_parse_batch_lines(str(message.text or ""))
    if not items:
        err_txt = "\n".join(errors[:5]) if errors else "Список пуст."
        bot.send_message(message.chat.id, f"❌ Не удалось разобрать список:\n{err_txt}")
        return
    cfg = load_config()
    tpl = _smm_get_ac_tpl(cfg)
    snum = int(tpl.get("service_number") or 1)
    bot.send_message(message.chat.id, f"⏳ Создаю {len(items)} лот(ов) на FunPay (категория {tpl['node_id']})...")

    ok_lines = []
    fail_lines = list(errors)
    for idx, item in enumerate(items, 1):
        ok, new_lot_id, info = _smm_create_funpay_lot(cardinal_instance, tpl, item)
        if ok:
            if new_lot_id:
                lkey = _smm_bind_created_lot(cfg, new_lot_id, item, snum)
                ok_lines.append(f"✅ {h(info)} → FP #{new_lot_id} (привязан как {h(lkey)})")
            else:
                ok_lines.append(f"⚠️ {h(info)} — создан на FP, но ID не определился (привяжи вручную)")
        else:
            fail_lines.append(f"❌ {h(item['name'])} ({item['quantity']}): {h(info)}")
        if idx < len(items):
            time.sleep(1.5)

    report = [f"<b>🏁 Готово! Создано: {len(ok_lines)}/{len(items)}</b>"]
    if ok_lines:
        report.append("\n" + "\n".join(ok_lines[:20]))
    if fail_lines:
        report.append("\n<b>Ошибки:</b>\n" + "\n".join(h(line) if not line.startswith("❌ ") else line for line in fail_lines[:10]))
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("🛍️ Каталог лотов", callback_data="lot_settings"))
    kb.add(InlineKeyboardButton("✨ Автосоздание лотов", callback_data="smm_autocreate_menu"))
    _send_or_edit_text(message.chat.id, "\n".join(report), kb)


def post_init_autosmm(c_: Cardinal):
    global RUNNING, IS_STARTED, ORDER_CHECK_THREAD, AUTO_LOTS_SEND_THREAD, STOREFRONT_MONITOR_THREAD, cardinal_instance
    cardinal_instance = c_
    RUNNING = True
    IS_STARTED = True
    cfg = load_config()
    _recover_buyer_flow_runtime(c_)
    if not ORDER_CHECK_THREAD or not ORDER_CHECK_THREAD.is_alive():
        ORDER_CHECK_THREAD = threading.Thread(target=start_order_checking, args=(c_,), daemon=True)
        ORDER_CHECK_THREAD.start()
    if not STOREFRONT_MONITOR_THREAD or not STOREFRONT_MONITOR_THREAD.is_alive():
        STOREFRONT_MONITOR_THREAD = threading.Thread(target=_start_storefront_monitor, args=(c_,), daemon=True)
        STOREFRONT_MONITOR_THREAD.start()
    try:
        if bool(cfg.get("send_auto_lots", False)) and (not AUTO_LOTS_SEND_THREAD or not AUTO_LOTS_SEND_THREAD.is_alive()):
            AUTO_LOTS_SEND_THREAD = threading.Thread(target=start_auto_lots_sender, args=(c_,), daemon=True)
            AUTO_LOTS_SEND_THREAD.start()
    except Exception as ex:
        logger.warning(f"{LOGGER_PREFIX} AUTO LOTS THREAD START FAILED: {ex}")


def init_commands(c_: Cardinal):
    global bot, cardinal_instance, RUNNING, IS_STARTED
    logger.info("=== init_commands() from auto_smm (2 services) ===")
    cardinal_instance = c_
    cfg = load_config()
    config.update(cfg)
    lot_mapping.clear()
    lot_mapping.update(cfg.get("lot_mapping", {}))
    RUNNING = True
    IS_STARTED = True

    if not getattr(c_, "telegram", None) or not getattr(c_.telegram, "bot", None):
        logger.warning(f"{LOGGER_PREFIX} Telegram-бот отключён или не инициализирован, UI AutoSMM пропущен.")
        return

    bot = c_.telegram.bot

    def handle_document_upload(message: types.Message):
        user_id = message.from_user.id
        logger.info(f"Получен документ от {user_id}. Проверка ожидания...")
        file_id = message.document.file_id
        file_info = bot.get_file(file_id)
        downloaded_file = bot.download_file(file_info.file_path)

        if user_id in waiting_for_backup_restore_upload:
            waiting_for_backup_restore_upload.discard(user_id)
            try:
                data = json.loads(downloaded_file.decode('utf-8'))
                ok, result_text = _restore_backup_wrapper(data)
                kb_ = InlineKeyboardMarkup()
                kb_.add(InlineKeyboardButton("◀️ Назад", callback_data="files_menu"))
                bot.send_message(message.chat.id, result_text, reply_markup=kb_)
            except json.JSONDecodeError as e:
                bot.send_message(message.chat.id, f"❌ Не удалось считать файл бэкапа. Проверьте JSON. ({e})")
            except Exception as e:
                bot.send_message(message.chat.id, f"❌ Произошла ошибка при восстановлении бэкапа: {e}")
                logger.error(f"Неизвестная ошибка при восстановлении бэкапа: {e}")
            return

        if user_id not in waiting_for_lots_upload:
            logger.info(f"Пользователь {user_id} не ожидает загрузки файла")
            bot.send_message(message.chat.id, "❌ Вы не активировали загрузку файла. Используйте меню настроек.")
            return
        waiting_for_lots_upload.remove(user_id)
        logger.info(f"Пользователь {user_id} удалён из ожидания. Обрабатываю файл настроек...")
        try:
            data = json.loads(downloaded_file.decode('utf-8'))
            if "lot_mapping" not in data:
                bot.send_message(message.chat.id, "❌ Ошибка: в файле нет раздела с лотами.")
                logger.error("JSON не содержит 'lot_mapping'")
                return
            _ensure_config_defaults(data)
            save_config(data)
            kb_ = InlineKeyboardMarkup()
            kb_.add(InlineKeyboardButton("◀️ Назад", callback_data="files_menu"))
            bot.send_message(message.chat.id, "✅ Файл настроек успешно загружен и сохранён!", reply_markup=kb_)
            logger.info("JSON успешно загружен и сохранён")
        except json.JSONDecodeError as e:
            bot.send_message(message.chat.id, f"❌ Ошибка: Не удалось считать JSON. Проверьте синтаксис. ({e})")
            logger.error(f"Ошибка декодирования JSON: {e}")
        except Exception as e:
            bot.send_message(message.chat.id, f"❌ Произошла ошибка при загрузке файла: {e}")
            logger.error(f"Неизвестная ошибка при загрузке: {e}")

    c_.add_telegram_commands(UUID, [
        ("autosmm", "Открыть AutoSMM", True),
        ("chatid", "Показать chat_id", True),
    ])

    # --- Telegram handlers registration (Cardinal-safe with authorization check) ---
    def _is_tg_authorized(obj: Any) -> bool:
        try:
            auth_users = getattr(getattr(c_, "telegram", None), "authorized_users", None)
            if not auth_users:
                return True
            uid = getattr(getattr(obj, "from_user", None), "id", None)
            msg_obj = getattr(obj, "message", obj)
            cid = getattr(getattr(msg_obj, "chat", None), "id", None)
            return (uid in auth_users) or (cid in auth_users)
        except Exception:
            return True

    def _wrap_auth_func(orig_func):
        if orig_func is None:
            return lambda obj: _is_tg_authorized(obj)

        def _wrapped(obj):
            if not _is_tg_authorized(obj):
                return False
            try:
                return bool(orig_func(obj))
            except Exception:
                return False

        return _wrapped

    def _add_cb(_fn, **_kw):
        kw = dict(_kw)
        kw["func"] = _wrap_auth_func(kw.get("func"))
        try:
            bot.register_callback_query_handler(_fn, **kw)
        except Exception:
            try:
                c_.telegram.cbq_handler(_fn, kw["func"])
            except Exception:
                pass

    def _add_msg(_fn, **_kw):
        kw = dict(_kw)
        kw["func"] = _wrap_auth_func(kw.get("func"))
        try:
            bot.register_message_handler(_fn, **kw)
        except Exception:
            try:
                c_.telegram.msg_handler(_fn, **kw)
            except Exception:
                pass

    _add_msg(
        handle_document_upload,
        content_types=['document'],
        func=lambda m: bool(
            getattr(m, "from_user", None)
            and (
                m.from_user.id in waiting_for_backup_restore_upload
                or m.from_user.id in waiting_for_lots_upload
            )
        ),
    )

    _add_cb(change_fallback_snum_prompt, func=lambda call: call.data.startswith("change_fallback_snum_"))
    _add_cb(change_fallback_id_prompt, func=lambda call: call.data.startswith("change_fallback_id_"))
    _add_cb(manage_websites, func=lambda call: call.data == "manage_websites")
    _add_cb(show_allowed_websites_list, func=lambda call: call.data == "show_allowed_websites_list")
    _add_cb(add_website_prompt, func=lambda call: call.data == "add_website")
    _add_cb(reset_valid_links_prompt, func=lambda call: call.data == "reset_valid_links_prompt")
    _add_cb(reset_valid_links_confirm, func=lambda call: call.data == "reset_valid_links_confirm")
    _add_cb(remove_website_prompt, func=lambda call: call.data.startswith("delete_website_"))
    _add_cb(confirm_delete_website_callback, func=lambda call: call.data.startswith("confirm_delete_website_"))
    _add_cb(delete_all_lots_prompt, func=lambda call: call.data == "delete_all_lots")
    _add_cb(confirm_delete_all_lots, func=lambda call: call.data == "confirm_delete_all_lots")
    _add_cb(lot_settings, func=lambda call: call.data == "lot_settings")
    _add_cb(show_lots_list, func=lambda call: call.data == "show_lots_list")
    _add_cb(search_lot_prompt, func=lambda call: call.data == "search_lot")
    _add_cb(edit_lot_from_search, func=lambda call: call.data.startswith("edit_lot_search_"))
    _add_cb(edit_lot_callback, func=lambda call: call.data.startswith("edit_lot_") and not call.data.startswith("edit_lot_search_"))
    _add_cb(search_results_back, func=lambda call: call.data == "search_results_back")
    _add_cb(lot_input_back_callback, func=lambda call: call.data == "lot_input_back")
    _add_cb(lot_input_cancel_callback, func=lambda call: call.data == "lot_input_cancel")
    _add_cb(ui_input_back_callback, func=lambda call: call.data == "ui_input_back")
    _add_cb(ui_input_cancel_callback, func=lambda call: call.data == "ui_input_cancel")
    _add_cb(page_navigation, func=lambda call: call.data.startswith("prev_page_") or call.data.startswith("next_page_"))
    _add_cb(show_orders, func=lambda call: call.data == "show_orders")
    _add_cb(analytics_period, func=lambda call: call.data.startswith("analytics_period_"))
    _add_cb(analytics_more, func=lambda call: call.data.startswith("analytics_more_"))
    _add_cb(analytics_less, func=lambda call: call.data.startswith("analytics_less_"))
    _add_cb(upload_lots_json, func=lambda call: call.data == "upload_lots_json")
    _add_cb(export_files, func=lambda call: call.data == "export_files")
    _add_cb(export_errors, func=lambda call: call.data == "export_errors")
    _add_cb(cleanup_old_files_manual, func=lambda call: call.data == "cleanup_old_files_manual")
    _add_cb(cleanup_old_files_later, func=lambda call: call.data == "cleanup_old_files_later")
    _add_cb(cleanup_old_files_prompt, func=lambda call: call.data == "cleanup_old_files_prompt")
    _add_cb(cleanup_old_files_cancel, func=lambda call: call.data == "cleanup_old_files_cancel")
    _add_cb(cleanup_old_files_confirm, func=lambda call: call.data == "cleanup_old_files_confirm")
    _add_cb(confirm_delete_orders, func=lambda call: call.data == "delete_orders")
    _add_cb(delete_orders_yes, func=lambda call: call.data == "delete_orders_yes")
    _add_cb(toggle_auto_refunds, func=lambda call: call.data == "toggle_auto_refunds")
    _add_cb(enable_auto_refunds, func=lambda call: call.data == "enable_auto_refunds")
    _add_cb(toggle_confirm_link, func=lambda call: call.data == "toggle_confirm_link")
    _add_cb(toggle_send_auto_lots, func=lambda call: call.data == "toggle_send_auto_lots")
    _add_cb(toggle_buyer_cancel_before_panel, func=lambda call: call.data == "toggle_buyer_cancel_before_panel")
    _add_cb(enable_buyer_cancel_before_panel, func=lambda call: call.data == "enable_buyer_cancel_before_panel")
    _add_cb(change_send_interval, func=lambda call: call.data == "change_send_interval")
    _add_cb(cancel_interval_change, func=lambda call: call.data == "cancel_interval_change")
    _add_cb(return_to_settings, func=lambda call: call.data == "return_to_settings")
    _add_cb(return_to_lots, func=lambda call: call.data.startswith("return_to_lots"))
    _add_cb(change_name, func=lambda call: call.data.startswith("change_name_"))
    _add_cb(change_id, func=lambda call: call.data.startswith("change_id_"))
    _add_cb(change_quantity, func=lambda call: call.data.startswith("change_quantity_"))
    _add_cb(change_snum, func=lambda call: call.data.startswith("change_snum_"))
    _add_cb(delete_one_lot_callback, func=lambda call: call.data.startswith("delete_one_lot_"))
    _add_cb(confirm_delete_one_lot_callback, func=lambda call: call.data.startswith("confirm_delete_one_lot_"))
    _add_cb(api_settings_callback, func=lambda call: call.data == "api_settings")
    _add_cb(api_service_callback, func=lambda call: call.data.startswith("api_service_"))
    _add_cb(header_no_action_callback, func=lambda call: call.data == "header_no_action")
    _add_cb(edit_apiurl, func=lambda call: call.data.startswith("edit_apiurl_"))
    _add_cb(edit_apikey, func=lambda call: call.data.startswith("edit_apikey_"))
    _add_cb(edit_apiname, func=lambda call: call.data.startswith("edit_apiname_"))
    _add_cb(edit_apinum, func=lambda call: call.data.startswith("edit_apinum_"))
    _add_cb(check_balance, func=lambda call: call.data.startswith("check_balance_"))
    _add_cb(add_new_lot, func=lambda call: call.data == "add_new_lot")
    _add_cb(edit_messages_menu, func=lambda call: call.data == "edit_messages")
    _add_cb(edit_msg_payment, func=lambda call: call.data == "edit_msg_payment")
    _add_cb(edit_msg_confirmation, func=lambda call: call.data == "edit_msg_confirmation")
    _add_cb(add_service, func=lambda call: call.data == "add_service")
    _add_cb(delete_service, func=lambda call: call.data == "delete_service")
    _add_cb(set_notification_chat_id, func=lambda call: call.data == "set_notification_chat_id")
    _add_cb(files_menu_callback, func=lambda call: call.data == "files_menu")
    _add_cb(misc_settings_callback, func=lambda call: call.data == "misc_settings")
    _add_cb(toggle_fallback, func=lambda call: call.data == "toggle_fallback")
    _add_cb(links_menu_callback, func=lambda call: call.data == "links_menu")
    _add_cb(cycle_link_target_callback, func=lambda call: call.data.startswith("cycle_link_target_"))
    _add_cb(lot_bonus_menu_callback, func=lambda call: call.data.startswith("lot_bonus_menu_"))
    _add_cb(toggle_lot_bonus_callback, func=lambda call: call.data.startswith("toggle_lot_bonus_") and not call.data.startswith("toggle_lot_bonus_mode_"))
    _add_cb(toggle_lot_bonus_mode_callback, func=lambda call: call.data.startswith("toggle_lot_bonus_mode_"))
    _add_cb(change_lot_bonus_val_callback, func=lambda call: call.data.startswith("change_lot_bonus_val_"))
    _add_cb(toggle_lot_manual_hide_callback, func=lambda call: call.data.startswith("toggle_lot_manual_hide_"))
    _add_cb(change_lot_id_callback, func=lambda call: call.data.startswith("change_lot_id_"))
    _add_cb(hide_all_bound_lots_callback, func=lambda call: call.data == "hide_all_bound_lots")
    _add_cb(show_all_bound_lots_callback, func=lambda call: call.data == "show_all_bound_lots")
    _add_cb(storefront_control_menu, func=lambda call: call.data == "storefront_control_menu")
    _add_cb(toggle_storefront_flag_callback, func=lambda call: call.data in ("toggle_sc_zero_margin", "toggle_sc_balance", "toggle_sc_service", "toggle_sc_api_down"))
    _add_cb(set_usd_rub_rate_callback, func=lambda call: call.data == "set_usd_rub_rate")
    _add_cb(set_min_margin_percent_callback, func=lambda call: call.data == "set_min_margin_percent")
    _add_cb(run_storefront_check_now_callback, func=lambda call: call.data == "run_storefront_check_now")
    _add_cb(edit_msg_review_bonus, func=lambda call: call.data == "edit_msg_review_bonus")
    _add_cb(buyer_flow_settings, func=lambda call: call.data == "buyer_flow_settings")
    _add_cb(seller_notifications_settings, func=lambda call: call.data == "seller_notifications_settings")
    _add_cb(use_current_chat_for_notifications, func=lambda call: call.data == "use_current_chat_for_notifications")
    _add_cb(send_test_notification, func=lambda call: call.data == "send_test_notification")
    _add_cb(disable_notifications, func=lambda call: call.data == "disable_notifications")
    _add_cb(full_backup_prompt, func=lambda call: call.data == "full_backup_prompt")
    _add_cb(full_backup_confirm, func=lambda call: call.data == "full_backup_confirm")
    _add_cb(restore_backup_prompt, func=lambda call: call.data == "restore_backup_prompt")
    _add_cb(autosmm_cleanup_menu, func=lambda call: call.data == "autosmm_cleanup_menu")
    _add_cb(full_autosmm_delete_prompt, func=lambda call: call.data == "full_autosmm_delete_prompt")
    _add_cb(full_autosmm_delete_confirm, func=lambda call: call.data == "full_autosmm_delete_confirm")
    _add_cb(edit_msg_link_confirm, func=lambda call: call.data == "edit_msg_link_confirm")
    _add_cb(edit_msg_completion, func=lambda call: call.data == "edit_msg_completion")
    _add_cb(template_view_callback, func=lambda call: call.data.startswith("template_view_"))
    _add_cb(template_edit_callback, func=lambda call: call.data.startswith("template_edit_"))
    _add_cb(template_reset_prompt_callback, func=lambda call: call.data.startswith("template_reset_prompt_"))
    _add_cb(template_reset_confirm_callback, func=lambda call: call.data.startswith("template_reset_confirm_"))
    _add_cb(reset_message_texts_prompt, func=lambda call: call.data == "reset_message_texts_prompt")
    _add_cb(reset_message_texts_confirm, func=lambda call: call.data == "reset_message_texts_confirm")
    _add_cb(smm_autocreate_menu, func=lambda call: call.data == "smm_autocreate_menu")
    _add_cb(smm_ac_toggle_panel, func=lambda call: call.data == "smm_ac_toggle_panel")
    _add_cb(smm_ac_set_node, func=lambda call: call.data == "smm_ac_set_node")
    _add_cb(smm_ac_set_title, func=lambda call: call.data == "smm_ac_set_title")
    _add_cb(smm_ac_set_desc, func=lambda call: call.data == "smm_ac_set_desc")
    _add_cb(smm_ac_run_batch, func=lambda call: call.data == "smm_ac_run_batch")

    # Telegram commands (Cardinal)
    c_.telegram.msg_handler(auto_smm_settings, commands=["autosmm"])
    c_.telegram.msg_handler(send_chat_id, commands=["chatid"])


def start_order_checking_if_needed(c: Cardinal):
    if RUNNING:  
        start_order_checking(c)


def start_auto_lots_sender(c: Cardinal):
    """
    Отправляет файл настроек на заданный chat_id с заданной периодичностью
    """
    logger.info("Запуск потока отправки файла настроек")
    
    while RUNNING:
        try:
            cfg = load_config()
            chat_id = cfg.get("notification_chat_id")
            send_auto_lots = cfg.get("send_auto_lots", False)
            interval_minutes = cfg.get("send_auto_lots_interval", 30)
            
            if chat_id and send_auto_lots and os.path.exists(CONFIG_PATH):
                if c.telegram and c.telegram.bot:
                    try:
                        with open(CONFIG_PATH, 'rb') as file:
                            c.telegram.bot.send_document(
                                chat_id, 
                                file, 
                                caption=f"📄 Автоматическая отправка файла настроек\n\n⏱️ Следующая отправка через {interval_minutes} минут"
                            )
                            logger.info(f"Файл настроек отправлен на chat_id {chat_id}")
                    except Exception as e:
                        logger.error(f"Ошибка при отправке файла настроек: {e}")
            
            wait_time = interval_minutes * 60
            sleep_interval = 1
            
            for _ in range(wait_time):
                if not RUNNING:
                    break
                time.sleep(sleep_interval)
                
        except Exception as e:
            logger.error(f"Ошибка в потоке отправки файла настроек: {e}")
            time.sleep(60)



def on_plugin_delete(c: Cardinal, *args):
    global RUNNING, IS_STARTED
    RUNNING = False
    IS_STARTED = False
    logger.info(f"{LOGGER_PREFIX} Плагин остановлен (BIND_TO_DELETE).")


BIND_TO_PRE_INIT = [init_commands]
BIND_TO_POST_INIT = [post_init_autosmm]
BIND_TO_NEW_MESSAGE = [auto_smm_handler]
BIND_TO_NEW_ORDER = [auto_smm_handler]
BIND_TO_DELETE = on_plugin_delete