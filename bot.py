# by timmu — VK AutoPiar PRO (Global Chat Control)
import os
import json
import asyncio
import sys

from vkbottle.bot import Bot, Message, MessageEvent
from vkbottle import Keyboard, KeyboardButtonColor, Text, GroupEventType
from loguru import logger

# ---------- НАСТРОЙКА ЛОГОВ ----------
logger.remove()
logger.add(sys.stdout, level="INFO", format="<green>{time:HH:mm:ss}</green> | <level>{level: <8}</level> | {message}")
logger.add("bot.log", rotation="10 MB", retention="7 days", level="INFO")

# ---------- КОНФИГ ----------
TOKEN = os.getenv("VK_TOKEN", "ТОКЕН_ГРУППЫ")
GROUP_ID = int(os.getenv("VK_GROUP_ID", "0"))
OWNER_ID = int(os.getenv("VK_OWNER_ID", "0"))
DATA_FILE = "vk_data.json"
DEFAULT_INTERVAL = 180

bot = Bot(token=TOKEN)

# ---------- ХРАНИЛИЩЕ ----------
def default_data():
    return {
        "allowed": [],      # кто имеет доступ к управлению
        "posts": {},        # тексты постов
        "chats": {},        # ВСЕ беседы, куда добавлен бот: peer_id -> {text, interval, running, sent}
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

# ---------- ХЕЛПЕРЫ ----------
def is_owner(uid): return uid == OWNER_ID
def has_access(uid): return is_owner(uid) or str(uid) in [str(x) for x in DATA["allowed"]]
def is_chat(pid): return pid >= 2_000_000_000

async def check_access(message: Message) -> bool:
    if not has_access(message.from_id):
        await message.answer("⛔ У тебя нет доступа.")
        return False
    return True

# ---------- КЛАВИАТУРА (ТОЛЬКО ЛС) ----------
def main_kb(uid: int) -> str:
    kb = Keyboard(one_time=False, inline=False)
    kb.add(Text("📝 Мой пост"), color=KeyboardButtonColor.PRIMARY)
    kb.add(Text("📋 Все чаты"), color=KeyboardButtonColor.POSITIVE)
    kb.row()
    kb.add(Text("ℹ️ Помощь"), color=KeyboardButtonColor.SECONDARY)
    if is_owner(uid):
        kb.add(Text("👥 Пользователи"), color=KeyboardButtonColor.POSITIVE)
    return kb.get_json()

# ---------- ОТПРАВКА ----------
async def send(peer_id: int, text: str):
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
            return

        text = info["text"]
        interval = info["interval"]

        if await send(peer_id, text):
            DATA["chats"][pid]["sent"] = DATA["chats"][pid].get("sent", 0) + 1
            DATA["stats"]["total_sent"] = DATA["stats"].get("total_sent", 0) + 1
            save_data()
            logger.info(f"[{peer_id}] Отправлено.")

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
    
    DATA["chats"][pid] = {
        "text": text,
        "interval": interval,
        "running": True,
        "sent": DATA["chats"].get(pid, {}).get("sent", 0)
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

# ---------- АВТОСОХРАНЕНИЕ БЕСЕД ----------
@bot.on.raw_event(GroupEventType.CHAT_INVITE_USER, dataclass=MessageEvent)
async def on_bot_added(event: MessageEvent):
    try:
        obj = event.object
        added_uid = obj.message.action.member_id
        me = await bot.api.groups.get_by_id()
        my_id = -me[0].id
        
        if added_uid == my_id:
            pid = obj.message.peer_id
            if str(pid) not in DATA["chats"]:
                DATA["chats"][str(pid)] = {
                    "text": "",
                    "interval": DEFAULT_INTERVAL,
                    "running": False,
                    "sent": 0
                }
                save_data()
                logger.info(f"Бот добавлен в беседу {pid}. Доступна для запуска.")
    except Exception as e:
        logger.error(f"Ошибка добавления: {e}")

# Ловим любое сообщение в беседе, чтобы сохранить её
@bot.on.message()
async def catch_all(message: Message):
    pid = message.peer_id
    
    # Если это беседа и её нет в базе — сохраняем
    if is_chat(pid):
        if str(pid) not in DATA["chats"]:
            DATA["chats"][str(pid)] = {
                "text": "",
                "interval": DEFAULT_INTERVAL,
                "running": False,
                "sent": 0
            }
            save_data()
            logger.info(f"Беседа {pid} сохранена через сообщение.")
        return

    # ЛС (сохранение поста)
    if not await check_access(message):
        return
    text = message.text.strip() if message.text else ""
    if not text or text.startswith("/"):
        return
    DATA["posts"][str(message.from_id)] = text
    save_data()
    await message.answer(
        "📝 **Текст сохранён!**\n\n"
        "Теперь напиши:\n"
        "`/start all` — запуск во все беседы\n"
        "`/start <ID>` — запуск в конкретную беседу\n"
        "`/chats` — список бесед",
        keyboard=main_kb(message.from_id)
    )

# ---------- КОМАНДЫ УПРАВЛЕНИЯ ----------
@bot.on.message(text="/start all")
async def cmd_start_all(message: Message):
    if is_chat(message.peer_id):
        return
    if not await check_access(message):
        return

    uid = message.from_id
    post = DATA["posts"].get(str(uid))
    if not post:
        await message.answer("Сначала отправь мне текст поста.")
        return

    if not DATA["chats"]:
        await message.answer("Нет доступных бесед. Добавь бота в чат.")
        return

    started = 0
    for pid_str in DATA["chats"].keys():
        pid = int(pid_str)
        await start_broadcast(pid, post, DEFAULT_INTERVAL)
        started += 1

    await message.answer(f"🚀 Запущено во **{started}** беседах!\nИнтервал: {DEFAULT_INTERVAL} сек.")

@bot.on.message(text="/start <pid:int>")
async def cmd_start_one(message: Message, pid: int):
    if is_chat(message.peer_id):
        return
    if not await check_access(message):
        return

    uid = message.from_id
    post = DATA["posts"].get(str(uid))
    if not post:
        await message.answer("Сначала отправь мне текст поста.")
        return

    if str(pid) not in DATA["chats"]:
        await message.answer(f"Беседы `{pid}` нет в базе. Добавь бота туда.")
        return

    await start_broadcast(pid, post, DEFAULT_INTERVAL)
    await message.answer(f"🚀 Запущено в беседе `{pid}`!")

@bot.on.message(text="/stop all")
async def cmd_stop_all(message: Message):
    if is_chat(message.peer_id):
        return
    if not await check_access(message):
        return

    stopped = 0
    for pid_str, info in DATA["chats"].items():
        if info.get("running"):
            await stop_broadcast(int(pid_str))
            stopped += 1
    await message.answer(f"⏹ Остановлено в {stopped} беседах.")

@bot.on.message(text="/stop <pid:int>")
async def cmd_stop_one(message: Message, pid: int):
    if is_chat(message.peer_id):
        return
    if not await check_access(message):
        return

    if str(pid) not in DATA["chats"]:
        await message.answer(f"Беседы `{pid}` нет в базе.")
        return
    await stop_broadcast(pid)
    await message.answer(f"⏹ Остановлено в беседе `{pid}`.")

@bot.on.message(text="/chats")
async def cmd_chats(message: Message):
    if is_chat(message.peer_id):
        return
    if not await check_access(message):
        return

    if not DATA["chats"]:
        await message.answer("Нет доступных бесед. Добавь бота в чат.", keyboard=main_kb(message.from_id))
        return

    out = "📋 **Все беседы:**\n\n"
    for pid, info in DATA["chats"].items():
        st = "🟢" if info.get("running") else "🔴"
        out += f"{st} `{pid}` — {info.get('interval')} сек, отправлено {info.get('sent', 0)}\n"
    
    out += "\n**Управление:**\n`/start all` — запустить везде\n`/start <ID>` — в одну\n`/stop all` — стоп везде\n`/interval <ID> <сек>` — интервал"
    
    await message.answer(out, keyboard=main_kb(message.from_id))

@bot.on.message(text="/interval <pid:int> <sec:int>")
async def cmd_interval(message: Message, pid: int, sec: int):
    if is_chat(message.peer_id):
        return
    if not await check_access(message):
        return
    info = DATA["chats"].get(str(pid))
    if not info:
        await message.answer("Такой беседы нет.")
        return
    if sec < 30:
        await message.answer("Минимум 30 сек.")
        return
    DATA["chats"][str(pid)]["interval"] = sec
    save_data()
    await message.answer(f"⏱ Интервал в `{pid}`: **{sec} сек.**")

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

# ---------- ВЛАДЕЛЕЦ ----------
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

# ---------- КНОПКИ ЛС ----------
@bot.on.message(text="📝 Мой пост")
async def btn_mypost(m: Message): await cmd_mypost(m)

@bot.on.message(text="📋 Все чаты")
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
        "**Как запустить:**\n"
        "1. Добавь бота в беседу.\n"
        "2. Отправь текст поста в ЛС.\n"
        "3. Напиши `/chats` — увидишь список бесед и их ID.\n"
        "4. `/start all` — запуск везде, или `/start <ID>` — в конкретную.\n\n"
        "**Команды:**\n"
        "`/chats` — список бесед\n"
        "`/start all` — запустить везде\n"
        "`/stop all` — остановить везде\n"
        "`/interval <ID> <сек>` — сменить интервал\n\n"
        "**Владелец:** `/adduser`, `/deluser`, `/users`",
        keyboard=main_kb(message.from_id)
    )

# ---------- ВОССТАНОВЛЕНИЕ ----------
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
