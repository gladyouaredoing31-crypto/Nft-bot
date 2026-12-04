# by timmu — VK AutoPiar PRO (v2: auto-add chats)
import os
import json
import re
import asyncio
import sys

from vkbottle.bot import Bot, Message
from vkbottle import Keyboard, KeyboardButtonColor, Text
from loguru import logger

# ---------- ЛОГИ ----------
logger.remove()
logger.add(sys.stdout, level="INFO", format="<green>{time:HH:mm:ss}</green> | <level>{level: <8}</level> | {message}")
logger.add("bot.log", rotation="10 MB", retention="7 days", level="INFO")

# ---------- КОНФИГ ----------
TOKEN = os.getenv("VK_TOKEN", "ТОКЕН_ГРУППЫ")
GROUP_ID = int(os.getenv("VK_GROUP_ID", "0"))
OWNER_ID = int(os.getenv("VK_OWNER_ID", "0"))
def _pick_data_file() -> str:
    env = os.getenv("VK_DATA_FILE")
    if env:
        return env
    here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vk_data.json")
    cwd = os.path.join(os.getcwd(), "vk_data.json")
    # если старый файл лежит в папке запуска, а рядом со скриптом его нет — берём старый
    if not os.path.exists(here) and os.path.exists(cwd):
        return cwd
    return here


DATA_FILE = _pick_data_file()
DEFAULT_INTERVAL = 180
MIN_INTERVAL = 30

bot = Bot(token=TOKEN)
MY_ID = GROUP_ID  # заполнится автоматически, если не задан


# ---------- ХРАНИЛИЩЕ ----------
def default_data():
    return {
        "allowed": [],
        "posts": {},
        "chats": {},
        "stats": {"total_sent": 0},
        "settings": {"auto_start": False},
    }


def load_data():
    base = default_data()
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                d = json.load(f)
            base.update(d)
            # дозаполняем вложенные настройки, если файл старый
            for k, v in default_data()["settings"].items():
                base["settings"].setdefault(k, v)
            base["stats"].setdefault("total_sent", 0)
            logger.info(f"Загружено бесед: {len(base['chats'])}")
        except Exception as e:
            logger.error(f"Ошибка чтения файла данных: {e}")
            # бэкап битого файла, чтобы ничего не потерять
            try:
                os.replace(DATA_FILE, DATA_FILE + ".broken")
            except Exception:
                pass
    return base


def save_data():
    try:
        tmp = DATA_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(DATA, f, ensure_ascii=False, indent=2)
        os.replace(tmp, DATA_FILE)
    except Exception as e:
        logger.error(f"Ошибка сохранения файла данных: {e}")


DATA = load_data()


# ---------- ХЕЛПЕРЫ ----------
def is_owner(uid):
    return uid == OWNER_ID


def has_access(uid):
    return is_owner(uid) or str(uid) in [str(x) for x in DATA["allowed"]]


def is_chat(pid):
    return pid >= 2_000_000_000


async def check_access(message: Message) -> bool:
    if not has_access(message.from_id):
        await message.answer("⛔ У тебя нет доступа к управлению ботом.")
        return False
    return True


async def get_my_id() -> int:
    global MY_ID
    if MY_ID:
        return MY_ID
    res = await bot.api.groups.get_by_id()
    groups = getattr(res, "groups", None) or res
    MY_ID = groups[0].id
    return MY_ID


async def get_chat_title(peer_id: int) -> str:
    try:
        res = await bot.api.messages.get_conversations_by_id(peer_ids=[peer_id])
        return res.items[0].chat_settings.title or ""
    except Exception:
        return ""


async def answer_long(message: Message, text: str, **kw):
    """VK режет сообщения >4096 символов — режем по строкам."""
    chunks, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > 3800:
            chunks.append(cur)
            cur = ""
        cur += line + "\n"
    if cur:
        chunks.append(cur)
    for i, c in enumerate(chunks):
        await message.answer(c, **(kw if i == len(chunks) - 1 else {}))


# ---------- КЛАВИАТУРА ----------
BTN_POST = "✏️ Пост"
BTN_CHATS = "📋 Все чаты"
BTN_HELP = "ℹ️ Помощь"
BTN_USERS = "👥 Пользователи"
BTN_CANCEL = "❌ Отмена"

awaiting_post: set = set()   # кто сейчас вводит новый текст поста


def main_kb(uid: int) -> str:
    kb = Keyboard(one_time=False, inline=False)
    kb.add(Text(BTN_POST), color=KeyboardButtonColor.PRIMARY)
    kb.add(Text(BTN_CHATS), color=KeyboardButtonColor.POSITIVE)
    kb.row()
    kb.add(Text(BTN_HELP), color=KeyboardButtonColor.SECONDARY)
    if is_owner(uid):
        kb.add(Text(BTN_USERS), color=KeyboardButtonColor.POSITIVE)
    return kb.get_json()


def cancel_kb() -> str:
    kb = Keyboard(one_time=False, inline=False)
    kb.add(Text(BTN_CANCEL), color=KeyboardButtonColor.NEGATIVE)
    return kb.get_json()


def parse_targets(raw: str, allow_all: bool = True):
    """Разбирает: all | 5 | 1-10 | 1,4,7 | полный peer_id. Возвращает (список peer_id, число ошибок)."""
    raw = (raw or "").strip().lower().replace(" ", "")
    keys = list(DATA["chats"].keys())
    if raw == "all":
        return ([int(k) for k in keys], 0) if allow_all else ([], 1)

    result, bad = [], 0

    def add_index(n):
        nonlocal bad
        if 1 <= n <= len(keys):
            pid = int(keys[n - 1])
            if pid not in result:
                result.append(pid)
        else:
            bad += 1

    for part in raw.split(","):
        if not part:
            continue
        if "-" in part:
            a, _, b = part.partition("-")
            if a.isdigit() and b.isdigit() and int(a) <= int(b):
                for n in range(int(a), int(b) + 1):
                    add_index(n)
            else:
                bad += 1
        elif part.isdigit():
            n = int(part)
            if n >= 2_000_000_000:
                if str(n) in DATA["chats"]:
                    if n not in result:
                        result.append(n)
                else:
                    bad += 1
            else:
                add_index(n)
        else:
            bad += 1
    return result, bad


def set_post(uid: int, text: str) -> int:
    """Сохраняет пост и сразу обновляет текст в уже запущенных рассылках этого пользователя."""
    DATA["posts"][str(uid)] = text
    updated = 0
    for info in DATA["chats"].values():
        if info.get("running") and str(info.get("by", uid)) == str(uid):
            info["text"] = text
            updated += 1
    save_data()
    return updated


# ---------- ОТПРАВКА ----------
async def send(peer_id: int, text: str) -> bool:
    try:
        await bot.api.messages.send(peer_id=peer_id, message=text, random_id=0)
        return True
    except Exception as e:
        logger.error(f"Ошибка отправки в {peer_id}: {e}")
        return False


# ---------- РАССЫЛКА ----------
stop_flags: dict[int, asyncio.Event] = {}


async def sender_loop(peer_id: int):
    pid = str(peer_id)
    ev = stop_flags.get(peer_id)
    if not ev:
        return

    while not ev.is_set():
        info = DATA["chats"].get(pid)
        if not info or not info.get("running"):
            break

        text = info.get("text", "")
        interval = max(info.get("interval", DEFAULT_INTERVAL), MIN_INTERVAL)

        if not text:
            logger.warning(f"[{peer_id}] Пустой текст, остановка.")
            await stop_broadcast(peer_id)
            break

        if await send(peer_id, text):
            info["sent"] = info.get("sent", 0) + 1
            DATA["stats"]["total_sent"] = DATA["stats"].get("total_sent", 0) + 1
            save_data()
            logger.info(f"[{peer_id}] Сообщение отправлено.")
        else:
            logger.warning(f"[{peer_id}] Не удалось отправить. Остановка рассылки.")
            await stop_broadcast(peer_id)
            break

        try:
            await asyncio.wait_for(ev.wait(), timeout=interval)
            break
        except asyncio.TimeoutError:
            continue


async def start_broadcast(peer_id: int, text: str, interval: int, by=None):
    pid = str(peer_id)

    if peer_id in stop_flags:
        stop_flags[peer_id].set()
        await asyncio.sleep(0.1)

    ev = asyncio.Event()
    stop_flags[peer_id] = ev

    old = DATA["chats"].get(pid, {})
    DATA["chats"][pid] = {
        "title": old.get("title", ""),
        "text": text,
        "interval": interval,
        "running": True,
        "sent": old.get("sent", 0),
        "by": by if by is not None else old.get("by"),
    }
    save_data()
    asyncio.create_task(sender_loop(peer_id))
    logger.info(f"Рассылка запущена в {peer_id} (интервал {interval}с)")


async def stop_broadcast(peer_id: int):
    pid = str(peer_id)
    if pid in DATA["chats"]:
        DATA["chats"][pid]["running"] = False
    if peer_id in stop_flags:
        stop_flags[peer_id].set()
    save_data()


# ---------- РЕГИСТРАЦИЯ БЕСЕД ----------
async def register_chat(peer_id: int, announce: bool = True) -> bool:
    """Добавляет беседу в базу. True — если беседа новая."""
    pid = str(peer_id)
    if pid in DATA["chats"]:
        # обновим название, если его не было
        if not DATA["chats"][pid].get("title"):
            DATA["chats"][pid]["title"] = await get_chat_title(peer_id)
            save_data()
        return False

    title = await get_chat_title(peer_id)
    DATA["chats"][pid] = {
        "title": title,
        "text": "",
        "interval": DEFAULT_INTERVAL,
        "running": False,
        "sent": 0,
    }
    save_data()
    logger.success(f"✅ Новая беседа: {peer_id} ({title})")

    if announce:
        await send(OWNER_ID, f"➕ Бота добавили в новую беседу!\n«{title or 'без названия'}»\nID: {peer_id}\nВсего бесед: {len(DATA['chats'])}")

    # авто-запуск, если включён и у владельца есть пост
    if DATA["settings"].get("auto_start"):
        post = DATA["posts"].get(str(OWNER_ID))
        if post:
            await start_broadcast(peer_id, post, DEFAULT_INTERVAL, by=OWNER_ID)
            await send(OWNER_ID, f"🚀 Авто-запуск рассылки в {peer_id}")
    return True


# ---------- АВТО-СИНХРОНИЗАЦИЯ БЕСЕД С VK ----------
_sync_lock = asyncio.Lock()


def _val(x):
    return str(getattr(x, "value", x)).lower()


async def fetch_vk_chats() -> dict:
    """Все беседы, где сейчас состоит бот: {peer_id: (title, state)}."""
    found, offset = {}, 0
    while True:
        res = await bot.api.messages.get_conversations(offset=offset, count=200)
        items = res.items or []
        for it in items:
            conv = it.conversation
            if _val(conv.peer.type) != "chat":
                continue
            cs = getattr(conv, "chat_settings", None)
            title = (getattr(cs, "title", "") or "") if cs else ""
            state = _val(getattr(cs, "state", "in")) if cs else "in"
            found[conv.peer.id] = (title, state)
        offset += len(items)
        if not items or offset >= res.count:
            break
        await asyncio.sleep(0.3)
    return found


async def sync_chats(announce: bool = True) -> tuple:
    """Подтягивает все беседы из VK. Возвращает (добавлено, удалено)."""
    async with _sync_lock:
        try:
            found = await fetch_vk_chats()
        except Exception as e:
            logger.error(f"Синхронизация бесед не удалась: {e}")
            return [], []

        new, removed = [], []
        for peer_id, (title, state) in found.items():
            pid = str(peer_id)
            if state in ("kicked", "left"):
                if pid in DATA["chats"]:
                    await stop_broadcast(peer_id)
                    DATA["chats"].pop(pid, None)
                    stop_flags.pop(peer_id, None)
                    removed.append(peer_id)
                continue
            if pid not in DATA["chats"]:
                DATA["chats"][pid] = {
                    "title": title, "text": "", "interval": DEFAULT_INTERVAL,
                    "running": False, "sent": 0,
                }
                new.append(peer_id)
            elif title and DATA["chats"][pid].get("title") != title:
                DATA["chats"][pid]["title"] = title

        if new or removed:
            save_data()

        if new and DATA["settings"].get("auto_start"):
            post = DATA["posts"].get(str(OWNER_ID))
            if post:
                for peer_id in new:
                    await start_broadcast(peer_id, post, DEFAULT_INTERVAL, by=OWNER_ID)

        if announce and (new or removed):
            if len(new) > 5:
                await send(OWNER_ID, f"➕ Найдено новых бесед: {len(new)}. Всего: {len(DATA['chats'])}")
            else:
                for peer_id in new:
                    t = DATA["chats"][str(peer_id)].get("title") or "без названия"
                    await send(OWNER_ID, f"➕ Новая беседа: «{t}»\nВсего бесед: {len(DATA['chats'])}")
            for peer_id in removed:
                await send(OWNER_ID, f"➖ Бота убрали из беседы {peer_id}, она удалена из списка.")
        if new:
            logger.success(f"Синхронизация: добавлено бесед {len(new)}")
        return new, removed


async def sync_loop():
    await asyncio.sleep(3)
    while True:
        await sync_chats(announce=True)
        await asyncio.sleep(45)


# ---------- СОБЫТИЯ В БЕСЕДАХ (регистрируем первым!) ----------
@bot.on.chat_message()
async def chat_handler(message: Message):
    peer_id = message.peer_id
    action = message.action

    if action:
        atype = str(getattr(action.type, "value", action.type)).lower()
        member = getattr(action, "member_id", None)

        try:
            my_id = await get_my_id()
        except Exception as e:
            logger.error(f"Не удалось получить ID группы: {e}")
            my_id = GROUP_ID

        # Бота пригласили
        if atype == "chat_invite_user" and member is not None and abs(member) == my_id:
            is_new = await register_chat(peer_id)
            if is_new:
                await send(peer_id, "🤖 Бот активирован!")
            return

        # Бота кикнули — чистим беседу
        if atype == "chat_kick_user" and member is not None and abs(member) == my_id:
            await stop_broadcast(peer_id)
            DATA["chats"].pop(str(peer_id), None)
            stop_flags.pop(peer_id, None)
            save_data()
            logger.warning(f"Бота удалили из беседы {peer_id}")
            await send(OWNER_ID, f"➖ Бота удалили из беседы {peer_id}, она убрана из списка.")
            return

        # Смена названия беседы
        if atype == "chat_title_update" and str(peer_id) in DATA["chats"]:
            DATA["chats"][str(peer_id)]["title"] = getattr(action, "text", "") or ""
            save_data()
        return

    # Любое обычное сообщение в беседе — подстраховка для старых чатов
    await register_chat(peer_id, announce=True)


# ---------- КОМАНДЫ (ТОЛЬКО ЛС) ----------
@bot.on.private_message(text="/start all")
async def cmd_start_all(message: Message):
    if not await check_access(message):
        return

    post = DATA["posts"].get(str(message.from_id))
    if not post:
        await message.answer("❌ Сначала отправь мне текст поста в ЛС.")
        return
    if not DATA["chats"]:
        await message.answer("Нет доступных бесед. Добавь бота в чат.")
        return

    started = 0
    for pid_str, info in list(DATA["chats"].items()):
        await start_broadcast(int(pid_str), post, info.get("interval", DEFAULT_INTERVAL), by=message.from_id)
        started += 1
    await message.answer(f"🚀 Запущено в {started} беседах!")


@bot.on.private_message(text="/start <target>")
async def cmd_start_many(message: Message, target: str):
    if not await check_access(message):
        return

    post = DATA["posts"].get(str(message.from_id))
    if not post:
        await message.answer("❌ Сначала отправь мне текст поста (кнопка «✏️ Пост»).")
        return

    ids, bad = parse_targets(target)
    if not ids:
        await message.answer("❌ Не нашёл такие беседы. Номера смотри в /chats.\nПримеры: /start 5 | /start 1-10 | /start 1,4,7")
        return

    for pid in ids:
        await start_broadcast(pid, post, DATA["chats"][str(pid)].get("interval", DEFAULT_INTERVAL), by=message.from_id)
    extra = f"\n⚠️ Не найдено номеров: {bad}" if bad else ""
    await message.answer(f"🚀 Запущено в {len(ids)} беседах!{extra}")


@bot.on.private_message(text="/stop all")
async def cmd_stop_all(message: Message):
    if not await check_access(message):
        return
    stopped = 0
    for pid_str, info in list(DATA["chats"].items()):
        if info.get("running"):
            await stop_broadcast(int(pid_str))
            stopped += 1
    await message.answer(f"⏹ Остановлено в {stopped} беседах.")


@bot.on.private_message(text="/stop <target>")
async def cmd_stop_many(message: Message, target: str):
    if not await check_access(message):
        return
    ids, bad = parse_targets(target)
    if not ids:
        await message.answer("❌ Не нашёл такие беседы. Примеры: /stop 5 | /stop 1-10 | /stop 1,4,7")
        return
    for pid in ids:
        await stop_broadcast(pid)
    extra = f"\n⚠️ Не найдено номеров: {bad}" if bad else ""
    await message.answer(f"⏹ Остановлено в {len(ids)} беседах.{extra}")


async def show_chats(message: Message):
    await sync_chats(announce=False)
    if not DATA["chats"]:
        await message.answer("Нет доступных бесед.", keyboard=main_kb(message.from_id))
        return

    total = len(DATA["chats"])
    running = sum(1 for i in DATA["chats"].values() if i.get("running"))
    width = len(str(total))
    out = f"📋 Беседы: {total} (🟢 работает: {running}, 🔴 стоп: {total - running})\n\n"
    for n, (pid, info) in enumerate(DATA["chats"].items(), 1):
        st = "🟢" if info.get("running") else "🔴"
        title = (info.get("title") or "без названия")[:28]
        out += f"{str(n).rjust(width)}. {st} {title} | {info.get('interval')}с | {info.get('sent', 0)} шт\n"

    out += (
        "\nНомера из списка работают в командах:\n"
        "/start 5 | /start 1-10 | /start 1,4,7\n"
        "/stop 5 | /stop 1-10 | /stop all\n"
        "/interval 5 60 | /interval 1-10 60 | /interval all 60\n"
        "/delchat 5 | /auto on|off\n"
        "Номера меняются, если беседу удалили, смотри актуальный список."
    )
    await answer_long(message, out, keyboard=main_kb(message.from_id))


@bot.on.private_message(text="/chats")
async def cmd_chats(message: Message):
    if not await check_access(message):
        return
    await show_chats(message)


@bot.on.private_message(text="/sync")
async def cmd_sync(message: Message):
    if not await check_access(message):
        return
    new, removed = await sync_chats(announce=False)
    await message.answer(f"🔄 Синхронизация готова. Новых: {len(new)}, убрано: {len(removed)}. Всего бесед: {len(DATA['chats'])}.")


@bot.on.private_message(text="/interval <target> <sec:int>")
async def cmd_interval(message: Message, target: str, sec: int):
    if not await check_access(message):
        return
    if sec < MIN_INTERVAL:
        await message.answer(f"⚠️ Минимальный интервал — {MIN_INTERVAL} секунд.")
        return
    ids, bad = parse_targets(target)
    if not ids:
        await message.answer("❌ Не нашёл такие беседы. Примеры: /interval 5 60 | /interval 1-10 60 | /interval all 60")
        return
    for pid in ids:
        DATA["chats"][str(pid)]["interval"] = sec
    save_data()
    extra = f"\n⚠️ Не найдено номеров: {bad}" if bad else ""
    await message.answer(f"⏱ Интервал {sec} сек. выставлен в {len(ids)} беседах.{extra}")


@bot.on.private_message(text="/delchat <target>")
async def cmd_delchat(message: Message, target: str):
    if not await check_access(message):
        return
    ids, bad = parse_targets(target, allow_all=False)
    if not ids:
        await message.answer("❌ Не нашёл такие беседы. Примеры: /delchat 5 | /delchat 3-7")
        return
    for pid in ids:
        await stop_broadcast(pid)
        DATA["chats"].pop(str(pid), None)
        stop_flags.pop(pid, None)
    save_data()
    extra = f"\n⚠️ Не найдено номеров: {bad}" if bad else ""
    await message.answer(f"🗑 Удалено из списка: {len(ids)}.{extra}")


@bot.on.private_message(text="/auto <mode>")
async def cmd_auto(message: Message, mode: str):
    if message.from_id != OWNER_ID:
        return
    mode = mode.lower()
    if mode not in ("on", "off"):
        await message.answer("Используй: /auto on или /auto off")
        return
    DATA["settings"]["auto_start"] = mode == "on"
    save_data()
    if mode == "on":
        await message.answer("✅ Авто-запуск включён: новые беседы сразу получат твой текущий пост.")
    else:
        await message.answer("⏸ Авто-запуск выключен: новые беседы только добавляются в список.")


async def start_post_edit(message: Message):
    uid = message.from_id
    awaiting_post.add(uid)
    cur = DATA["posts"].get(str(uid))
    running = sum(1 for i in DATA["chats"].values()
                  if i.get("running") and str(i.get("by", uid)) == str(uid))
    out = "✏️ Смена текста рассылки\n\n"
    out += f"Сейчас:\n{cur}\n\n" if cur else "Сейчас пост не задан.\n\n"
    out += "Отправь новый текст следующим сообщением."
    if running:
        out += f"\nОн сразу подставится в {running} работающих беседах."
    await message.answer(out, keyboard=cancel_kb())


@bot.on.private_message(text="/post")
async def cmd_post(message: Message):
    if not await check_access(message):
        return
    await start_post_edit(message)


@bot.on.private_message(text="/mypost")
async def cmd_mypost(message: Message):
    if not await check_access(message):
        return
    post = DATA["posts"].get(str(message.from_id))
    await message.answer(f"📝 Твой текущий пост:\n\n{post}" if post else "Пост ещё не задан. Нажми «✏️ Пост».",
                         keyboard=main_kb(message.from_id))


# ---------- ВЛАДЕЛЕЦ ----------
async def resolve_user(raw: str):
    """Принимает @username, vk.com/username, id123, 123, [id123|Имя]. Возвращает (id, 'Имя Фамилия') или None."""
    raw = (raw or "").strip()
    m = re.match(r"^\[(?:id)?(\d+)\|.*\]$", raw)
    if m:
        raw = m.group(1)
    raw = re.sub(r"^(https?://)?(m\.)?vk\.(com|ru)/", "", raw)
    raw = raw.lstrip("@*").strip().split("?")[0].strip("/")
    if not raw:
        return None
    if raw.isdigit():
        ident = raw
    elif re.fullmatch(r"id\d+", raw):
        ident = raw[2:]
    else:
        ident = raw
    try:
        res = await bot.api.users.get(user_ids=[ident])
        u = res[0]
        return u.id, f"{u.first_name} {u.last_name}"
    except Exception as e:
        logger.error(f"Не удалось найти пользователя {raw}: {e}")
        return None


@bot.on.private_message(text="/adduser <target>")
async def cmd_adduser(message: Message, target: str):
    if message.from_id != OWNER_ID:
        return
    found = await resolve_user(target)
    if not found:
        await message.answer("❌ Не нашёл такого пользователя. Пример: /adduser @username или /adduser id123")
        return
    uid, name = found
    if uid == OWNER_ID or str(uid) in [str(x) for x in DATA["allowed"]]:
        await message.answer(f"{name} ({uid}) уже имеет доступ.")
        return
    DATA["allowed"].append(uid)
    save_data()
    await message.answer(f"✅ Доступ выдан: {name} (id{uid})")


@bot.on.private_message(text="/deluser <target>")
async def cmd_deluser(message: Message, target: str):
    if message.from_id != OWNER_ID:
        return
    found = await resolve_user(target)
    if not found:
        await message.answer("❌ Не нашёл такого пользователя.")
        return
    uid, name = found
    before = len(DATA["allowed"])
    DATA["allowed"] = [u for u in DATA["allowed"] if str(u) != str(uid)]
    if len(DATA["allowed"]) < before:
        save_data()
        await message.answer(f"🗑 Доступ забран: {name} (id{uid})")
    else:
        await message.answer(f"{name} ({uid}) не было в списке.")


async def show_users(message: Message):
    if not DATA["allowed"]:
        await message.answer(f"👑 Владелец: {OWNER_ID}\nДоп. доступ никому не выдан.")
        return
    names = {}
    try:
        res = await bot.api.users.get(user_ids=[str(u) for u in DATA["allowed"]])
        names = {u.id: f"{u.first_name} {u.last_name}" for u in res}
    except Exception:
        pass
    lines = [f"• {names.get(int(u), '')} (id{u})".strip() for u in DATA["allowed"]]
    out = f"👑 Владелец: {OWNER_ID}\n\n👥 Список доступа:\n" + "\n".join(lines)
    await message.answer(out)


@bot.on.private_message(text="/users")
async def cmd_users(message: Message):
    if message.from_id != OWNER_ID:
        return
    await show_users(message)


# ---------- КНОПКИ ----------
@bot.on.private_message(text=BTN_POST)
async def btn_post(m: Message):
    if await check_access(m):
        await start_post_edit(m)


@bot.on.private_message(text=BTN_CANCEL)
async def btn_cancel(m: Message):
    awaiting_post.discard(m.from_id)
    await m.answer("Отменено.", keyboard=main_kb(m.from_id))


@bot.on.private_message(text=BTN_CHATS)
async def btn_chats(m: Message):
    if await check_access(m):
        await show_chats(m)


@bot.on.private_message(text="👥 Пользователи")
async def btn_users(m: Message):
    if m.from_id == OWNER_ID:
        await show_users(m)


@bot.on.private_message(text=BTN_HELP)
async def btn_help(message: Message):
    if not await check_access(message):
        return
    await message.answer(
        "📖 Помощь по боту\n\n"
        "Быстрый старт:\n"
        "1. Добавь бота в беседу — она сама попадёт в список.\n"
        "2. Нажми «✏️ Пост» и отправь текст рассылки.\n"
        "3. «📋 Все чаты» — нумерованный список бесед.\n"
        "4. /start all — запустить везде.\n\n"
        "По номерам из списка:\n"
        "/start 5 | /start 1-10 | /start 1,4,7\n"
        "/stop 5 | /stop 1-10 | /stop all\n"
        "/interval 5 60 | /interval all 60\n"
        "/delchat 5 — убрать беседу\n"
        "/sync — подтянуть беседы из VK вручную\n"
        "/mypost — показать текущий пост\n\n"
        "Смена поста обновляет текст в уже запущенных беседах сама.\n\n"
        "Владелец:\n"
        "/auto on|off — авто-запуск в новых беседах\n"
        "/adduser @username — выдать доступ\n"
        "/deluser @username — забрать доступ\n"
        "/users — список доступа",
        keyboard=main_kb(message.from_id),
    )


# ---------- СОХРАНЕНИЕ ПОСТА (ПОСЛЕДНИЙ ХЕНДЛЕР, ЛОВИТ ВСЁ ОСТАЛЬНОЕ) ----------
@bot.on.private_message()
async def fallback_handler(message: Message):
    if not await check_access(message):
        return

    text = message.text.strip() if message.text else ""
    if not text:
        return

    if text.startswith("/"):
        await message.answer("❓ Неизвестная команда. Нажми «ℹ️ Помощь».", keyboard=main_kb(message.from_id))
        return

    uid = message.from_id
    updated = set_post(uid, text)
    awaiting_post.discard(uid)
    extra = f"\n🔄 Текст обновлён в {updated} работающих беседах." if updated else ""
    await message.answer(
        "✅ Пост сохранён!" + extra + "\n\n"
        "/start all — запуск во все беседы\n"
        "/start 5 | /start 1-10 — по номерам\n"
        "/chats — список бесед",
        keyboard=main_kb(uid),
    )


# ---------- ВОССТАНОВЛЕНИЕ ----------
async def restore():
    logger.info("🔄 Восстановление активных рассылок...")
    restored = 0
    for pid_str, info in DATA["chats"].items():
        if info.get("running"):
            pid = int(pid_str)
            stop_flags[pid] = asyncio.Event()
            asyncio.create_task(sender_loop(pid))
            restored += 1
            logger.info(f"   ↪ Беседа {pid_str} восстановлена")

    if restored == 0:
        logger.info("   Нет активных рассылок для восстановления.")
    else:
        logger.success(f"✅ Восстановлено {restored} рассылок.")


if __name__ == "__main__":
    if GROUP_ID == 0:
        logger.warning("⚠️ VK_GROUP_ID не задан — ID группы определится автоматически.")
    if OWNER_ID == 0:
        logger.warning("⚠️ Переменная VK_OWNER_ID не задана!")

    logger.info(f"🚀 Бот запускается... Группа: {GROUP_ID}, Владелец: {OWNER_ID}")
    logger.info(f"📁 Файл данных: {DATA_FILE} | бесед в нём: {len(DATA['chats'])}")
    bot.loop_wrapper.add_task(restore())
    bot.loop_wrapper.add_task(sync_loop())

    try:
        bot.run_forever()
    except KeyboardInterrupt:
        logger.info("Бот остановлен вручную.")
