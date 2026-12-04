# by timmu — VK AutoPiar PRO (invite-логика)
import os
import json
import asyncio

from vkbottle.bot import Bot, Message
from vkbottle import Keyboard, KeyboardButtonColor, Text
from loguru import logger

TOKEN = os.getenv("VK_TOKEN", "ТОКЕН_ГРУППЫ")
GROUP_ID = int(os.getenv("VK_GROUP_ID", "0"))
OWNER_ID = int(os.getenv("VK_OWNER_ID", "0"))
DATA_FILE = "vk_data.json"
DEFAULT_INTERVAL = 180

logger.add("bot.log", rotation="10 MB", retention="7 days", level="INFO")
bot = Bot(token=TOKEN)

# ---------- Хранилище ----------
def default_data():
    return {
        "allowed": [],
        "posts": {},      # user_id(str) -> текст
        "chats": {},      # peer_id(str) -> {owner, text, interval, running, sent}
        "stats": {"total_sent": 0}
    }

def load_data():
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                d = json.load(f)
                base = default_data()
                base.update(d)
                return base
        except Exception as e:
            logger.error(f"Ошибка чтения: {e}")
    return default_data()

def save_data():
    try:
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(DATA, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error(f"Ошибка сохранения: {e}")

DATA = load_data()

def is_owner(uid): return uid == OWNER_ID
def has_access(uid): return is_owner(uid) or str(uid) in [str(x) for x in DATA["allowed"]]
def is_chat(pid): return pid >= 2_000_000_000

# ---------- Клавиатура (только ЛС) ----------
def main_kb(uid: int) -> str:
    kb = Keyboard(one_time=False, inline=False)
    kb.add(Text("📝 Мой пост"), color=KeyboardButtonColor.PRIMARY)
    kb.add(Text("ℹ️ Помощь"), color=KeyboardButtonColor.SECONDARY)
    kb.row()
    kb.add(Text("📋 Мои чаты"), color=KeyboardButtonColor.POSITIVE)
    if is_owner(uid):
        kb.row()
        kb.add(Text("👥 Пользователи"), color=KeyboardButtonColor.POSITIVE)
    return kb.get_json()

# ---------- Отправка ----------
async def send(peer_id: int, text: str, kb: str = None):
    try:
        await bot.api.messages.send(peer_id=peer_id, message=text, random_id=0, keyboard=kb)
        return True
    except Exception as e:
        logger.error(f"Ошибка отправки в {peer_id}: {e}")
        return False

# ---------- Рассылка ----------
stop_flags: dict[int, asyncio.Event] = {}

async def sender_loop(peer_id: int):
    pid = str(peer_id)
    ev = stop_flags.get(peer_id)
    if not ev:
        return
    while not ev.is_set():
        info = DATA["chats"].get(pid)
        if not info or not info.get("running"):
            return
        text = info["text"]
        interval = info["interval"]
        if await send(peer_id, text):
            DATA["chats"][pid]["sent"] = DATA["chats"][pid].get("sent", 0) + 1
            DATA["stats"]["total_sent"] = DATA["stats"].get("total_sent", 0) + 1
            save_data()
            logger.info(f"[{peer_id}] отправлено")
        try:
            await asyncio.wait_for(ev.wait(), timeout=interval)
            return
        except asyncio.TimeoutError:
            pass

async def start_broadcast(peer_id: int, text: str, interval: int):
    pid = str(peer_id)
    if peer_id in stop_flags:
        stop_flags[peer_id].set()
    ev = asyncio.Event()
    stop_flags[peer_id] = ev
    old = DATA["chats"].get(pid, {})
    DATA["chats"][pid] = {
        "text": text,
        "interval": interval,
        "running": True,
        "owner": old.get("owner"),
        "sent": old.get("sent", 0)
    }
    save_data()
    asyncio.create_task(sender_loop(peer_id))

async def stop_broadcast(peer_id: int):
    pid = str(peer_id)
    if pid in DATA["chats"]:
        DATA["chats"][pid]["running"] = False
    if peer_id in stop_flags:
        stop_flags[peer_id].set()
    save_data()

async def check_access(message: Message) -> bool:
    if not has_access(message.from_id):
        await message.answer("⛔ У тебя нет доступа.")
        return False
    return True

# ---------- /invite (в беседе) ----------
@bot.on.message(text="/invite")
async def cmd_invite(message: Message):
    pid = message.peer_id
    uid = message.from_id
    if not is_chat(pid):
        await message.answer("Эта команда работает только в беседах.")
        return
    if not await check_access(message):
        return

    existing = DATA["chats"].get(str(pid))
    if existing:
        if str(existing.get("owner")) == str(uid):
            await message.answer("✅ Эта беседа уже сохранена у тебя.")
        else:
            await message.answer("⚠️ Эта беседа уже привязана к другому пользователю.")
        return

    DATA["chats"][str(pid)] = {
        "owner": uid,
        "text": "",
        "interval": DEFAULT_INTERVAL,
        "running": False,
        "sent": 0
    }
    save_data()
    await message.answer(
        "✅ Беседа сохранена!\n\n"
        "Теперь напиши мне в ЛС `/start` — запущу рассылку.\n"
        "Текст поста тоже отправь в ЛС."
    )
    # уведомим владельца в ЛС
    try:
        await bot.api.messages.send(
            peer_id=uid,
            message=f"📥 Беседа `{pid}` сохранена.\nНапиши `/start` для запуска.",
            random_id=0
        )
    except Exception as e:
        logger.error(f"Не смог уведомить в ЛС: {e}")

# ---------- /start (в ЛС) ----------
@bot.on.message(text="/start")
async def cmd_start(message: Message):
    if is_chat(message.peer_id):
        return
    if not await check_access(message):
        return

    uid = message.from_id
    post = DATA["posts"].get(str(uid))
    if not post:
        await message.answer(
            "Сначала отправь мне текст поста в ЛС.",
            keyboard=main_kb(uid)
        )
        return

    my_chats = [pid for pid, info in DATA["chats"].items() if str(info.get("owner")) == str(uid)]
    if not my_chats:
        await message.answer(
            "У тебя нет сохранённых бесед.\n"
            "Добавь меня в беседу и напиши там `/invite`.",
            keyboard=main_kb(uid)
        )
        return

    started = 0
    already = 0
    for pid_str in my_chats:
        pid = int(pid_str)
        if DATA["chats"][pid_str].get("running"):
            already += 1
            continue
        await start_broadcast(pid, post, DEFAULT_INTERVAL)
        started += 1

    await message.answer(
        f"🚀 **Запущено!**\n"
        f"Новых: {started}\n"
        f"Уже работали: {already}\n"
        f"Интервал: {DEFAULT_INTERVAL} сек.\n\n"
        f"Остановить: /stop",
        keyboard=main_kb(uid)
    )

# ---------- /stop (в ЛС и в беседе) ----------
@bot.on.message(text="/stop")
async def cmd_stop(message: Message):
    uid = message.from_id
    pid = message.peer_id

    if is_chat(pid):
        if not await check_access(message):
            return
        info = DATA["chats"].get(str(pid))
        if not info:
            return
        if str(info.get("owner")) != str(uid):
            await message.answer("⚠️ Эта беседа не твоя.")
            return
        if not info.get("running"):
            await message.answer("Тут ничего не запущено.")
            return
        await stop_broadcast(pid)
        await message.answer("⏹ Остановлено в этой беседе.")
        return

    # ЛС — стоп во всех своих беседах
    if not await check_access(message):
        return
    my_chats = [p for p, info in DATA["chats"].items() if str(info.get("owner")) == str(uid) and info.get("running")]
    if not my_chats:
        await message.answer("У тебя нет активных рассылок.", keyboard=main_kb(uid))
        return
    for pid_str in my_chats:
        await stop_broadcast(int(pid_str))
    await message.answer(f"⏹ Остановлено в {len(my_chats)} беседах.", keyboard=main_kb(uid))

# ---------- /chats ----------
@bot.on.message(text="/chats")
async def cmd_chats(message: Message):
    if is_chat(message.peer_id):
        return
    if not await check_access(message):
        return
    uid = message.from_id
    my = {p: i for p, i in DATA["chats"].items() if str(i.get("owner")) == str(uid)}
    if not my:
        await message.answer("У тебя нет сохранённых бесед.\nНапиши `/invite` в беседе.", keyboard=main_kb(uid))
        return
    out = "📋 **Твои беседы:**\n\n"
    for pid, info in my.items():
        st = "🟢" if info.get("running") else "🔴"
        out += f"{st} `{pid}` — {info.get('interval')} сек, отправлено {info.get('sent', 0)}\n"
    await message.answer(out, keyboard=main_kb(uid))

# ---------- /interval <pid> <sec> ----------
@bot.on.message(text="/interval <pid:int> <sec:int>")
async def cmd_interval(message: Message, pid: int, sec: int):
    if is_chat(message.peer_id):
        return
    if not await check_access(message):
        return
    info = DATA["chats"].get(str(pid))
    if not info or str(info.get("owner")) != str(message.from_id):
        await message.answer("Это не твоя беседа.")
        return
    if sec < 30:
        await message.answer("Минимум 30 сек.")
        return
    DATA["chats"][str(pid)]["interval"] = sec
    save_data()
    await message.answer(f"⏱ Интервал в `{pid}`: **{sec} сек.**")

# ---------- /mypost ----------
@bot.on.message(text="/mypost")
async def cmd_mypost(message: Message):
    if is_chat(message.peer_id):
        return
    if not await check_access(message):
        return
    post = DATA["posts"].get(str(message.from_id))
    if post:
        await message.answer(f"📝 Твой пост:\n\n{post}", keyboard=main_kb(message.from_id))
    else:
        await message.answer("Ты ещё не задал пост.", keyboard=main_kb(message.from_id))

# ---------- Владелец ----------
@bot.on.message(text="/adduser <uid:int>")
async def cmd_adduser(message: Message, uid: int):
    if message.from_id != OWNER_ID or is_chat(message.peer_id):
        return
    if str(uid) in [str(x) for x in DATA["allowed"]]:
        await message.answer("Уже есть доступ.")
        return
    DATA["allowed"].append(uid)
    save_data()
    await message.answer(f"✅ {uid} добавлен.")

@bot.on.message(text="/deluser <uid:int>")
async def cmd_deluser(message: Message, uid: int):
    if message.from_id != OWNER_ID or is_chat(message.peer_id):
        return
    before = len(DATA["allowed"])
    DATA["allowed"] = [u for u in DATA["allowed"] if str(u) != str(uid)]
    if len(DATA["allowed"]) < before:
        save_data()
        await message.answer(f"🗑 {uid} удалён.")
    else:
        await message.answer("Такого нет.")

@bot.on.message(text="/users")
async def cmd_users(message: Message):
    if message.from_id != OWNER_ID or is_chat(message.peer_id):
        return
    if not DATA["allowed"]:
        await message.answer(f"👑 Владелец: {OWNER_ID}\nДоступ никому не выдан.")
        return
    out = f"👑 Владелец: {OWNER_ID}\n\n👥 Доступ:\n" + "\n".join(f"• {u}" for u in DATA["allowed"])
    await message.answer(out)

# ---------- Кнопки ЛС ----------
@bot.on.message(text="📝 Мой пост")
async def btn_mypost(m: Message): await cmd_mypost(m)

@bot.on.message(text="📋 Мои чаты")
async def btn_chats(m: Message): await cmd_chats(m)

@bot.on.message(text="👥 Пользователи")
async def btn_users(m: Message): await cmd_users(m)

@bot.on.message(text="ℹ️ Помощь")
async def btn_help(message: Message):
    if is_chat(message.peer_id):
        return
    if not await check_access(message):
        return
    await message.answer(
        "📖 **Помощь**\n\n"
        "**В беседе:**\n"
        "• `/invite` — сохранить беседу\n"
        "• `/stop` — остановить в этой беседе\n\n"
        "**В ЛС:**\n"
        "• Отправь текст — сохраню как пост\n"
        "• `/start` — запуск во всех твоих беседах\n"
        "• `/stop` — стоп во всех твоих беседах\n"
        "• `/chats` — список бесед\n"
        "• `/interval <pid> <сек>` — интервал\n"
        "• `/mypost` — показать пост\n\n"
        "**Владелец:** `/adduser`, `/deluser`, `/users`",
        keyboard=main_kb(message.from_id)
    )

# ---------- Сохранение поста из ЛС ----------
@bot.on.message()
async def save_post(message: Message):
    if is_chat(message.peer_id):
        return
    if not await check_access(message):
        return
    text = message.text.strip()
    if not text or text.startswith("/"):
        return
    DATA["posts"][str(message.from_id)] = text
    save_data()
    await message.answer(
        "📝 **Текст сохранён!**\n\n"
        "Теперь напиши `/start` — запущу во всех твоих беседах.",
        keyboard=main_kb(message.from_id)
    )

# ---------- Восстановление ----------
async def restore():
    logger.info("Восстановление рассылок...")
    for pid_str, info in DATA["chats"].items():
        if info.get("running"):
            pid = int(pid_str)
            ev = asyncio.Event()
            stop_flags[pid] = ev
            asyncio.create_task(sender_loop(pid))
            logger.info(f"Восстановлено: {pid_str}")

if __name__ == "__main__":
    if GROUP_ID == 0: logger.warning("VK_GROUP_ID не задан!")
    if OWNER_ID == 0: logger.warning("VK_OWNER_ID не задан!")
    logger.info(f"Бот запускается. Группа: {GROUP_ID}, Владелец: {OWNER_ID}")
    bot.loop_wrapper.add_task(restore())
    bot.run_forever()
