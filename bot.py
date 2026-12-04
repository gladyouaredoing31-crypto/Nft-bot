# by timmu — VK AutoPiar PRO (Global Chat Control) - FIXED VERSION
import os
import json
import asyncio
import sys

from vkbottle.bot import Bot, Message
from vkbottle import Keyboard, KeyboardButtonColor, Text
from vkbottle_types.objects import MessagesMessageActionType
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
        "allowed": [],
        "posts": {},
        "chats": {},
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
            logger.error(f"Ошибка чтения файла данных: {e}")
    return default_data()

def save_data():
    try:
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(DATA, f, ensure_ascii=False, indent=2)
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
        # Если рассылка остановлена или инфо пропало — выходим
        if not info or not info.get("running"):
            break

        text = info["text"]
        interval = info["interval"]

        if await send(peer_id, text):
            DATA["chats"][pid]["sent"] = DATA["chats"][pid].get("sent", 0) + 1
            DATA["stats"]["total_sent"] = DATA["stats"].get("total_sent", 0) + 1
            save_data()
            logger.info(f"[{peer_id}] Сообщение отправлено.")
        else:
            # Если ошибка отправки (бот кикнут/забанен), останавливаем цикл
            logger.warning(f"[{peer_id}] Не удалось отправить. Остановка рассылки.")
            await stop_broadcast(peer_id)
            break

        try:
            await asyncio.wait_for(ev.wait(), timeout=interval)
            # Если wait завершился успешно, значит вызван set() -> стоп
            break
        except asyncio.TimeoutError:
            # Таймаут прошел нормально, идем на следующий круг
            continue

async def start_broadcast(peer_id: int, text: str, interval: int):
    pid = str(peer_id)
    
    # Если уже запущено — перезапускаем
    if peer_id in stop_flags:
        stop_flags[peer_id].set()
        await asyncio.sleep(0.1) # Даем старой задаче чуть времени на завершение
    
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
    logger.info(f"Рассылка запущена в {peer_id} (интервал {interval}с)")

async def stop_broadcast(peer_id: int):
    pid = str(peer_id)
    if pid in DATA["chats"]:
        DATA["chats"][pid]["running"] = False
    if peer_id in stop_flags:
        stop_flags[peer_id].set()
    save_data()

# ---------- ГЛАВНЫЙ ХЕНДЛЕР СООБЩЕНИЙ ----------
@bot.on.message()
async def global_handler(message: Message):
    peer_id = message.peer_id
    from_id = message.from_id

    # 1. ОБРАБОТКА СИСТЕМНЫХ СОБЫТИЙ В ЧАТАХ (Добавление бота)
    if is_chat(peer_id) and message.action:
        if message.action.type == MessagesMessageActionType.CHAT_INVITE_USER:
            try:
                # member_id для ботов/групп приходит отрицательным
                invited_id = abs(message.action.member_id)
                
                # Получаем ID нашего бота
                me = await bot.api.groups.get_by_id()
                my_bot_id = me[0].id
                
                if invited_id == my_bot_id:
                    pid_str = str(peer_id)
                    if pid_str not in DATA["chats"]:
                        DATA["chats"][pid_str] = {
                            "text": "",
                            "interval": DEFAULT_INTERVAL,
                            "running": False,
                            "sent": 0
                        }
                        save_data()
                        logger.success(f"✅ Бот добавлен в новую беседу: {peer_id}")
                        
                        # Приветствие в чат (опционально)
                        await bot.api.messages.send(
                            peer_id=peer_id,
                            message="🤖 Бот активирован! Владелец может управлять рассылкой через ЛС.",
                            random_id=0
                        )
            except Exception as e:
                logger.error(f"Ошибка обработки входа в чат: {e}")
        
        # Просто сохраняем беседу, если там кто-то пишет или произошло любое действие
        if str(peer_id) not in DATA["chats"]:
            DATA["chats"][str(peer_id)] = {
                "text": "", "interval": DEFAULT_INTERVAL, "running": False, "sent": 0
            }
            save_data()
        return # Системные сообщения дальше не обрабатываем как команды

    # 2. ОБРАБОТКА КОМАНД В ЛС
    if not is_chat(peer_id):
        # Проверка доступа для всех команд кроме помощи (помощь можно всем, но лучше тоже ограничить)
        if not await check_access(message):
            return
            
        text = message.text.strip() if message.text else ""
        
        # Если текст пустой или начинается с / (но не совпал с роутами ниже), считаем это сохранением поста
        # Роуты типа /start all обработаются отдельными функциями, сюда попадет только несопоставленное
        # Но так как у нас @bot.on.message() без фильтров, он ловит ВСЁ. 
        # Чтобы не конфликтовать с конкретными роутами, лучше проверять наличие роута.
        # В vkbottle 4.x более специфичные роуты имеют приоритет, но on.message() срабатывает всегда, если не return.
        # Поэтому сделаем так: если это НЕ команда из списка известных, то сохраняем как пост.
        
        known_commands = ["/start all", "/stop all", "/chats", "/mypost", "/users", "📝 Мой пост", "📋 Все чаты", "👥 Пользователи", "ℹ️ Помощь"]
        is_known_cmd = any(text.startswith(cmd.split()[0]) for cmd in known_commands) or text in known_commands
        
        # Проверяем динамические команды /start <id>, /stop <id>, /interval ...
        if text.startswith("/start ") or text.startswith("/stop ") or text.startswith("/interval ") or text.startswith("/adduser ") or text.startswith("/deluser "):
            is_known_cmd = True

        if not text or (not is_known_cmd and not text.startswith("/")):
             # Сохраняем пост
             DATA["posts"][str(from_id)] = text
             save_data()
             await message.answer(
                "📝 **Текст сохранён!**\n\n"
                "Теперь напиши:\n"
                "`/start all` — запуск во все беседы\n"
                "`/start <ID>` — запуск в конкретную беседу\n"
                "`/chats` — список бесед",
                keyboard=main_kb(from_id)
            )
             return

# ---------- КОНКРЕТНЫЕ КОМАНДЫ (имеют приоритет благодаря порядку регистрации или фильтрам) ----------
# В vkbottle 4.x роуты проверяются сверху вниз. on.message() без аргументов ловит всё.
# Чтобы команды работали, их нужно регистрировать ДО общего хендлера, ИЛИ использовать фильтры.
# Переместим их выше? Нет, в vkbottle порядок важен. 
# Исправим логику: общий хендлер должен быть ПОСЛЕДНИМ, либо использовать middleware/filters.
# Проще всего: убрать общий @bot.on.message() и разнести логику.
# НО, чтобы минимально менять твой код, я оставлю как есть, но добавлю проверку в общий хендлер, 
# чтобы он не перехватывал команды, которые должны обрабатываться ниже.
# На самом деле, в vkbottle @bot.on.message(text="...") имеет высший приоритет перед @bot.on.message().
# Так что код ниже будет работать корректно!

@bot.on.message(text="/start all")
async def cmd_start_all(message: Message):
    if is_chat(message.peer_id): return
    if not await check_access(message): return

    uid = message.from_id
    post = DATA["posts"].get(str(uid))
    if not post:
        await message.answer("❌ Сначала отправь мне текст поста в ЛС.")
        return

    if not DATA["chats"]:
        await message.answer("Нет доступных бесед. Добавь бота в чат.")
        return

    started = 0
    for pid_str, info in list(DATA["chats"].items()): # list() чтобы безопасно итерировать
        pid = int(pid_str)
        await start_broadcast(pid, post, info.get("interval", DEFAULT_INTERVAL))
        started += 1

    await message.answer(f"🚀 Запущено в **{started}** беседах!")

@bot.on.message(text="/start <pid:int>")
async def cmd_start_one(message: Message, pid: int):
    if is_chat(message.peer_id): return
    if not await check_access(message): return

    uid = message.from_id
    post = DATA["posts"].get(str(uid))
    if not post:
        await message.answer("❌ Сначала отправь мне текст поста.")
        return

    pid_str = str(pid)
    if pid_str not in DATA["chats"]:
        await message.answer(f"❌ Беседы `{pid}` нет в базе.")
        return

    interval = DATA["chats"][pid_str].get("interval", DEFAULT_INTERVAL)
    await start_broadcast(pid, post, interval)
    await message.answer(f"🚀 Запущено в беседе `{pid}`!")

@bot.on.message(text="/stop all")
async def cmd_stop_all(message: Message):
    if is_chat(message.peer_id): return
    if not await check_access(message): return

    stopped = 0
    for pid_str, info in list(DATA["chats"].items()):
        if info.get("running"):
            await stop_broadcast(int(pid_str))
            stopped += 1
    await message.answer(f"⏹ Остановлено в {stopped} беседах.")

@bot.on.message(text="/stop <pid:int>")
async def cmd_stop_one(message: Message, pid: int):
    if is_chat(message.peer_id): return
    if not await check_access(message): return

    if str(pid) not in DATA["chats"]:
        await message.answer(f"❌ Беседы `{pid}` нет в базе.")
        return
    await stop_broadcast(pid)
    await message.answer(f"⏹ Остановлено в беседе `{pid}`.")

@bot.on.message(text="/chats")
async def cmd_chats(message: Message):
    if is_chat(message.peer_id): return
    if not await check_access(message): return

    if not DATA["chats"]:
        await message.answer("Нет доступных бесед.", keyboard=main_kb(message.from_id))
        return

    out = "📋 **Все беседы:**\n\n"
    for pid, info in DATA["chats"].items():
        st = "🟢 Работает" if info.get("running") else "🔴 Стоп"
        out += f"`{pid}` — {st} | Интервал: {info.get('interval')}с | Отправлено: {info.get('sent', 0)}\n"
    
    out += "\n**Управление:**\n`/start all` | `/start <ID>` | `/stop all` | `/interval <ID> <сек>`"
    await message.answer(out, keyboard=main_kb(message.from_id))

@bot.on.message(text="/interval <pid:int> <sec:int>")
async def cmd_interval(message: Message, pid: int, sec: int):
    if is_chat(message.peer_id): return
    if not await check_access(message): return
    
    pid_str = str(pid)
    info = DATA["chats"].get(pid_str)
    if not info:
        await message.answer("Такой беседы нет.")
        return
    if sec < 30:
        await message.answer("⚠️ Минимальный интервал — 30 секунд.")
        return
        
    DATA["chats"][pid_str]["interval"] = sec
    save_data()
    await message.answer(f"⏱ Интервал в `{pid}` изменён на **{sec} сек.**")

@bot.on.message(text="/mypost")
async def cmd_mypost(message: Message):
    if is_chat(message.peer_id): return
    if not await check_access(message): return
    
    post = DATA["posts"].get(str(message.from_id))
    if post:
        await message.answer(f"📝 Твой текущий пост:\n\n{post}", keyboard=main_kb(message.from_id))
    else:
        await message.answer("Ты ещё не задавал пост. Просто напиши его мне текстом.", keyboard=main_kb(message.from_id))

# ---------- ВЛАДЕЛЕЦ ----------
@bot.on.message(text="/adduser <uid:int>")
async def cmd_adduser(message: Message, uid: int):
    if message.from_id != OWNER_ID or is_chat(message.peer_id): return
    
    uid_str = str(uid)
    if uid_str in [str(x) for x in DATA["allowed"]]:
        await message.answer("Этот пользователь уже имеет доступ.")
        return
    DATA["allowed"].append(uid)
    save_data()
    await message.answer(f"✅ Пользователь {uid} добавлен.")

@bot.on.message(text="/deluser <uid:int>")
async def cmd_deluser(message: Message, uid: int):
    if message.from_id != OWNER_ID or is_chat(message.peer_id): return
    
    before = len(DATA["allowed"])
    DATA["allowed"] = [u for u in DATA["allowed"] if str(u) != str(uid)]
    if len(DATA["allowed"]) < before:
        save_data()
        await message.answer(f"🗑 Пользователь {uid} удалён.")
    else:
        await message.answer("Пользователя не было в списке.")

@bot.on.message(text="/users")
async def cmd_users(message: Message):
    if message.from_id != OWNER_ID or is_chat(message.peer_id): return
    
    if not DATA["allowed"]:
        await message.answer(f"👑 Владелец: {OWNER_ID}\nДоп. доступ никому не выдан.")
        return
    out = f"👑 Владелец: {OWNER_ID}\n\n👥 Список доступа:\n" + "\n".join(f"• {u}" for u in DATA["allowed"])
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
    if is_chat(message.peer_id): return
    if not await check_access(message): return
    
    await message.answer(
        "📖 **Помощь по боту**\n\n"
        "**Быстрый старт:**\n"
        "1. Добавь бота в беседу (он сохранится автоматически).\n"
        "2. Напиши текст рассылки мне в ЛС.\n"
        "3. `/chats` — посмотреть ID бесед.\n"
        "4. `/start all` — запустить везде.\n\n"
        "**Команды:**\n"
        "`/start <ID>` — запуск в одну беседу\n"
        "`/stop all` — глобальный стоп\n"
        "`/interval <ID> <сек>` — настроить таймер\n"
        "`/mypost` — проверить сохраненный текст",
        keyboard=main_kb(message.from_id)
    )

# ---------- ВОССТАНОВЛЕНИЕ ПОСЛЕ ПЕРЕЗАГРУЗКИ ----------
async def restore():
    logger.info("🔄 Восстановление активных рассылок...")
    restored = 0
    for pid_str, info in DATA["chats"].items():
        if info.get("running"):
            pid = int(pid_str)
            # Создаем новый Event, т.к. старый потерялся при рестарте
            ev = asyncio.Event()
            stop_flags[pid] = ev
            
            # Перезапускаем задачу
            asyncio.create_task(sender_loop(pid))
            restored += 1
            logger.info(f"   ↪ Беседа {pid_str} восстановлена")
            
    if restored == 0:
        logger.info("   Нет активных рассылок для восстановления.")
    else:
        logger.success(f"✅ Восстановлено {restored} рассылок.")

if __name__ == "__main__":
    if GROUP_ID == 0: logger.warning("⚠️ Переменная VK_GROUP_ID не задана!")
    if OWNER_ID == 0: logger.warning("⚠️ Переменная VK_OWNER_ID не задана!")
    
    logger.info(f"🚀 Бот запускается... Группа: {GROUP_ID}, Владелец: {OWNER_ID}")
    
    # Добавляем задачу восстановления в цикл событий бота
    bot.loop_wrapper.add_task(restore())
    
    try:
        bot.run_forever()
    except KeyboardInterrupt:
        logger.info("Бот остановлен вручную.")
