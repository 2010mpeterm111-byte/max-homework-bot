import asyncio
import json
import os
import random
import subprocess
from datetime import datetime
from pathlib import Path
from maxpyin import AsyncMaxBot, CallbackButton, InlineKeyboard

print("START", flush=True)

# ---------- Настройки ----------
BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise ValueError("Не найдена переменная окружения BOT_TOKEN")

DATA_DIR = os.getenv("DATA_DIR", "/app/data")
os.makedirs(DATA_DIR, exist_ok=True)

SCHEDULE_FILE = os.path.join(DATA_DIR, "schedule.json")
USERS_FILE = os.path.join(DATA_DIR, "users.json")

DAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
WEEKDAY_MAP = {"Mon": "Пн", "Tue": "Вт", "Wed": "Ср", "Thu": "Чт",
               "Fri": "Пт", "Sat": "Сб", "Sun": "Вс"}

# ---------- Сертификат Минцифры ----------
def ensure_pem_cert():
    cer_path = "Russian_Trusted_Root_CA.cer"
    pem_path = "/app/certs/russian_trusted_root.pem"
    Path("/app/certs").mkdir(parents=True, exist_ok=True)
    if not os.path.exists(cer_path):
        raise FileNotFoundError(f"Сертификат не найден: {cer_path}")
    with open(cer_path, "rb") as f:
        first_line = f.readline()
    if b"BEGIN CERTIFICATE" in first_line:
        with open(cer_path, "rb") as src, open(pem_path, "wb") as dst:
            dst.write(src.read())
    else:
        subprocess.run(
            ["openssl", "x509", "-inform", "DER", "-in", cer_path, "-out", pem_path],
            check=True
        )
    return pem_path

CERT_PATH = ensure_pem_cert()

# ---------- JSON ----------
def load_json(path, default):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            print(f"Ошибка чтения {path}: {e}", flush=True)
    return default

def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

schedule_data = load_json(SCHEDULE_FILE, {day: [] for day in DAYS})
users = load_json(USERS_FILE, {
    "parent": None,
    "children": {},
    "child_to_code": {}
})

# ---------- Состояния ----------
pending_photo = {}           # child_chat -> subject
pending_parent_request = {}  # parent_chat -> {"child_chat": ..., "subject": ..., "type": ...}
pending_no_hw = {}           # child_chat -> {"subject": ..., "day": ...}
user_state = {}              # parent_chat -> {"step": ..., "day": ...}
parent_chat_id = users.get("parent")

# ---------- Клавиатуры ----------
def days_keyboard():
    return InlineKeyboard().add(*[CallbackButton(d, f"day_{d}") for d in DAYS])

def day_menu_keyboard(day):
    buttons = []
    for i, (time, subject) in enumerate(schedule_data.get(day, [])):
        buttons.append(CallbackButton(f"❌ {time}", f"del_{day}_{i}"))
    buttons.append(CallbackButton("➕ Добавить", f"add_{day}"))
    buttons.append(CallbackButton("⬅️ Назад", "back_days"))
    return InlineKeyboard().add(*buttons)

# ---------- Уведомление о следующем уроке ----------
async def notify_next_lesson(bot, child_chat, child_name, day_ru, current_time):
    lessons = schedule_data.get(day_ru, [])
    next_lessons = [(t, s) for t, s in lessons if t > current_time]
    if not next_lessons:
        await bot.send_message(
            text=f"📅 {child_name}, на сегодня по расписанию уроков больше нет. Отдыхай!",
            chat_id=child_chat,
        )
        return
    next_time, next_subject = sorted(next_lessons, key=lambda x: x[0])[0]
    await bot.send_message(
        text=f"➡️ Следующий урок сегодня: {next_time} — {next_subject}.",
        chat_id=child_chat,
    )

# ---------- Расписание ----------
async def schedule_task(bot):
    sent = set()
    while True:
        try:
            now = datetime.now()
            day_ru = WEEKDAY_MAP.get(now.strftime("%a"), "Пн")
            time_now = now.strftime("%H:%M")

            for code, child in users.get("children", {}).items():
                child_chat = child.get("chat_id")
                if not child_chat:
                    continue
                for time, subject in schedule_data.get(day_ru, []):
                    key = (child_chat, day_ru, time, subject)
                    if time == time_now and key not in sent:
                        sent.add(key)
                        kb = InlineKeyboard().add(
                            CallbackButton("✅ Сделал", f"done_{subject}"),
                            CallbackButton("🤷‍♂️ Не задали", f"no_hw_{subject}"),
                            CallbackButton("📝 Не записал", f"not_written_{subject}"),
                        )
                        await bot.send_message(
                            text=f"📚 {child['name']}, пришло время для: {subject}\n\nТы сделал домашнее задание?",
                            chat_id=child_chat,
                            attachments=[kb],
                        )
                        print(f"Напоминание {child['name']}: {day_ru} {time} {subject}", flush=True)

            if time_now == "00:00":
                sent.clear()
        except Exception as e:
            print(f"Ошибка schedule_task: {e}", flush=True)

        await asyncio.sleep(30)

# ---------- Основной цикл ----------
async def main():
    global parent_chat_id

    print("Бот запущен...", flush=True)
    async with AsyncMaxBot(BOT_TOKEN, verify=CERT_PATH) as bot:
        me = await bot.get_me()
        print(f"Успешное подключение: {me.username}", flush=True)

        asyncio.create_task(schedule_task(bot))

        async for update in bot.poll(types=["message_created", "message_callback"]):
            try:
                # ================= CALLBACK =================
                if update.update_type == "message_callback":
                    cb = update.callback
                    payload = cb.payload
                    chat_id = update.message.recipient.chat_id
                    print(f"Callback: {payload}", flush=True)

                    if payload == "schedule_menu":
                        if chat_id != parent_chat_id:
                            await bot.answer_callback(cb.callback_id, notification="Только для родителя")
                            continue
                        await bot.answer_callback(cb.callback_id, notification="Расписание")
                        await bot.send_message(text="Выбери день:", chat_id=chat_id, attachments=[days_keyboard()])

                    elif payload and payload.startswith("day_"):
                        if chat_id != parent_chat_id:
                            await bot.answer_callback(cb.callback_id, notification="Только для родителя")
                            continue
                        day = payload.split("_", 1)[1]
                        await bot.answer_callback(cb.callback_id, notification=day)
                        await bot.send_message(
                            text=f"📅 {day}. Уроки:",
                            chat_id=chat_id,
                            attachments=[day_menu_keyboard(day)],
                        )

                    elif payload and payload.startswith("del_"):
                        if chat_id != parent_chat_id:
                            await bot.answer_callback(cb.callback_id, notification="Только для родителя")
                            continue
                        parts = payload.split("_")
                        day, idx = parts[1], int(parts[2])
                        if 0 <= idx < len(schedule_data.get(day, [])):
                            removed = schedule_data[day].pop(idx)
                            save_json(SCHEDULE_FILE, schedule_data)
                            await bot.answer_callback(cb.callback_id, notification=f"Удалено: {removed[1]}")
                        await bot.send_message(
                            text=f"📅 {day}. Уроки:",
                            chat_id=chat_id,
                            attachments=[day_menu_keyboard(day)],
                        )

                    elif payload and payload.startswith("add_"):
                        if chat_id != parent_chat_id:
                            await bot.answer_callback(cb.callback_id, notification="Только для родителя")
                            continue
                        day = payload.split("_", 1)[1]
                        user_state[chat_id] = {"step": "time", "day": day}
                        await bot.answer_callback(cb.callback_id, notification="Введите время")
                        await bot.send_message(text=f"Введите время урока для {day} (ЧЧ:ММ):", chat_id=chat_id)

                    elif payload == "back_days":
                        if chat_id != parent_chat_id:
                            await bot.answer_callback(cb.callback_id, notification="Только для родителя")
                            continue
                        await bot.answer_callback(cb.callback_id, notification="Назад")
                        await bot.send_message(text="Выбери день:", chat_id=chat_id, attachments=[days_keyboard()])

                    elif payload and payload.startswith("done_"):
                        subject = payload.split("_", 1)[1]
                        pending_photo[chat_id] = subject
                        await bot.answer_callback(cb.callback_id, notification="Отлично! Пришли фото.")
                        await bot.send_message(
                            text=f"📸 Пришли фото решения по {subject}. Жду!",
                            chat_id=chat_id,
                        )

                    elif payload and payload.startswith("not_written_"):
                        subject = payload.split("_", 2)[2]
                        child_code = users["child_to_code"].get(str(chat_id))
                        name = users["children"][child_code]["name"] if child_code else "Ребёнок"
                        if parent_chat_id:
                            pending_parent_request[parent_chat_id] = {
                                "child_chat": chat_id,
                                "subject": subject,
                                "type": "not_written"
                            }
                            await bot.send_message(
                                text=f"📩 {name} не записал ДЗ по {subject}. Пришлите фото задания.",
                                chat_id=parent_chat_id,
                            )
                        await bot.answer_callback(cb.callback_id, notification="Запрос отправлен родителю")
                        await bot.send_message(
                            text=f"⏳ Отправил запрос родителю по {subject}. Жди фото.",
                            chat_id=chat_id,
                        )

                    elif payload and payload.startswith("no_hw_"):
                        subject = payload.split("_", 2)[2]
                        day_ru = WEEKDAY_MAP.get(datetime.now().strftime("%a"), "Пн")
                        pending_no_hw[chat_id] = {"subject": subject, "day": day_ru}
                        await bot.answer_callback(cb.callback_id, notification="Уточняющий вопрос")
                        kb = InlineKeyboard().add(
                            CallbackButton("✅ Точно не задано", f"exact_no_{subject}"),
                            CallbackButton("📸 Пришли, пожалуйста", f"please_send_{subject}"),
                        )
                        await bot.send_message(
                            text=f"🤔 Уверен, что по {subject} ничего не задали?\nМожет, прислать тебе задание?",
                            chat_id=chat_id,
                            attachments=[kb],
                        )

                    elif payload and payload.startswith("exact_no_"):
                        subject = payload.split("_", 3)[3]
                        info = pending_no_hw.pop(chat_id, {"day": WEEKDAY_MAP.get(datetime.now().strftime("%a"), "Пн")})
                        day_ru = info.get("day", WEEKDAY_MAP.get(datetime.now().strftime("%a"), "Пн"))
                        current_time = datetime.now().strftime("%H:%M")
                        child_code = users["child_to_code"].get(str(chat_id))
                        name = users["children"][child_code]["name"] if child_code else "Ребёнок"
                        await bot.answer_callback(cb.callback_id, notification="Принято")
                        await bot.send_message(text="👌 Хорошо, отдыхай!", chat_id=chat_id)
                        await notify_next_lesson(bot, chat_id, name, day_ru, current_time)

                    elif payload and payload.startswith("please_send_"):
                        subject = payload.split("_", 3)[3]
                        pending_no_hw.pop(chat_id, None)
                        child_code = users["child_to_code"].get(str(chat_id))
                        name = users["children"][child_code]["name"] if child_code else "Ребёнок"
                        await bot.answer_callback(cb.callback_id, notification="Запрос отправлен родителю")
                        await bot.send_message(text="⏳ Отправил запрос родителю. Жди фото задания.", chat_id=chat_id)
                        if parent_chat_id:
                            pending_parent_request[parent_chat_id] = {
                                "child_chat": chat_id,
                                "subject": subject,
                                "type": "please_send"
                            }
                            await bot.send_message(
                                text=f"📩 {name} просит прислать задание по {subject}. Отправьте фото.",
                                chat_id=parent_chat_id,
                            )

                    elif payload and payload.startswith("confirm_"):
                        code = payload.split("_", 1)[1]
                        child = users["children"].get(code)
                        if not child:
                            await bot.answer_callback(cb.callback_id, notification="Ребёнок не найден")
                            continue
                        child["stars"] += 5
                        save_json(USERS_FILE, users)
                        await bot.answer_callback(cb.callback_id, notification="Подтверждено! +5 ⭐")
                        if child.get("chat_id"):
                            await bot.send_message(
                                text=f"🎉 Молодец, {child['name']}! Ты получил +5 ⭐\n💰 Всего звёзд: {child['stars']}",
                                chat_id=child["chat_id"],
                            )
                        await bot.send_message(text=f"✅ Вы подтвердили задание для {child['name']}.", chat_id=chat_id)

                    elif payload and payload.startswith("reject_"):
                        code = payload.split("_", 1)[1]
                        child = users["children"].get(code)
                        await bot.answer_callback(cb.callback_id, notification="Отклонено.")
                        if child and child.get("chat_id"):
                            await bot.send_message(
                                text="❌ Родитель не подтвердил решение. Попробуй ещё раз.",
                                chat_id=child["chat_id"],
                            )
                        await bot.send_message(text="❌ Вы отклонили задание.", chat_id=chat_id)

                # ================= MESSAGE_CREATED =================
                elif update.update_type == "message_created":
                    message = update.message
                    chat_id = message.recipient.chat_id
                    text = message.body.text.strip() if message.body and message.body.text else ""

                    if text == "/start":
                        await bot.send_message(
                            text="Привет! Это бот для домашних заданий.\n\n"
                                 "👨‍👩‍👧 Родитель: /iam_parent\n"
                                 "👦 Ребёнок: /link КОД",
                            chat_id=chat_id,
                        )
                        continue

                    if text == "/iam_parent":
                        parent_chat_id = chat_id
                        users["parent"] = chat_id
                        save_json(USERS_FILE, users)
                        await bot.send_message(
                            text="Вы родитель. Теперь добавьте детей:\n"
                                 "/add_child Имя\n"
                                 "Бот выдаст код для ребёнка.",
                            chat_id=chat_id,
                        )
                        continue

                    if text.startswith("/add_child"):
                        if chat_id != parent_chat_id:
                            await bot.send_message(text="Только родитель может добавлять детей.", chat_id=chat_id)
                            continue
                        parts = text.split(maxsplit=1)
                        if len(parts) < 2:
                            await bot.send_message(text="Используйте: /add_child Имя", chat_id=chat_id)
                            continue
                        name = parts[1].strip()
                        code = str(random.randint(1000, 9999))
                        users["children"][code] = {"name": name, "chat_id": None, "stars": 0}
                        save_json(USERS_FILE, users)
                        await bot.send_message(
                            text=f"👶 Ребёнок {name} добавлен.\nКод для привязки: {code}\n\n"
                                 f"Пусть {name} напишет боту: /link {code}",
                            chat_id=chat_id,
                        )
                        continue

                    if text.startswith("/link"):
                        parts = text.split()
                        if len(parts) < 2:
                            await bot.send_message(text="Используйте: /link КОД", chat_id=chat_id)
                            continue
                        code = parts[1]
                        if code in users.get("children", {}):
                            if users["children"][code].get("chat_id"):
                                await bot.send_message(text="Этот код уже использован.", chat_id=chat_id)
                                continue
                            users["children"][code]["chat_id"] = chat_id
                            users["child_to_code"][str(chat_id)] = code
                            save_json(USERS_FILE, users)
                            name = users["children"][code]["name"]
                            await bot.send_message(
                                text=f"✅ Привязка успешна! Ты {name}. Будем присылать напоминания.",
                                chat_id=chat_id,
                            )
                            if parent_chat_id:
                                await bot.send_message(text=f"✅ {name} привязан (chat_id {chat_id}).", chat_id=parent_chat_id)
                        else:
                            await bot.send_message(text="❌ Неверный код.", chat_id=chat_id)
                        continue

                    if text == "/schedule":
                        if chat_id != parent_chat_id:
                            await bot.send_message(text="Расписание доступно только родителю.", chat_id=chat_id)
                            continue
                        await bot.send_message(text="Выбери день:", chat_id=chat_id, attachments=[days_keyboard()])
                        continue

                    if text == "/stats":
                        if chat_id == parent_chat_id:
                            lines = ["📊 Статистика детей:"]
                            for code, ch in users.get("children", {}).items():
                                lines.append(f"• {ch['name']}: {ch['stars']} ⭐")
                            await bot.send_message(text="\n".join(lines), chat_id=chat_id)
                        else:
                            code = users["child_to_code"].get(str(chat_id))
                            if code and code in users["children"]:
                                ch = users["children"][code]
                                await bot.send_message(text=f"📊 {ch['name']}: {ch['stars']} ⭐", chat_id=chat_id)
                            else:
                                await bot.send_message(text="Ты ещё не привязан. Напиши /link КОД.", chat_id=chat_id)
                        continue

                    # Пошаговое добавление урока
                    state = user_state.get(chat_id)
                    if state and chat_id == parent_chat_id:
                        if state["step"] == "time":
                            try:
                                datetime.strptime(text, "%H:%M")
                            except ValueError:
                                await bot.send_message(text="Неверный формат. Введите ЧЧ:ММ:", chat_id=chat_id)
                                continue
                            state["time"] = text
                            state["step"] = "subject"
                            await bot.send_message(text="Введите название предмета:", chat_id=chat_id)
                            continue
                        elif state["step"] == "subject":
                            day = state["day"]
                            schedule_data[day].append([state["time"], text])
                            save_json(SCHEDULE_FILE, schedule_data)
                            user_state.pop(chat_id, None)
                            await bot.send_message(text=f"✅ Добавлено: {day} {state['time']} {text}", chat_id=chat_id)
                            await bot.send_message(
                                text=f"📅 {day}. Уроки:",
                                chat_id=chat_id,
                                attachments=[day_menu_keyboard(day)],
                            )
                            continue

                    # ---- Обработка фото ----
                    if message.body and message.body.attachments:
                        for att in message.body.attachments:
                            if att.get("type") in ("image", "photo"):
                                image_payload = att.get("payload", {})
                                image_url = image_payload.get("url")

                                # 1. Фото от ребёнка (ответ на "Сделал")
                                if chat_id in pending_photo:
                                    subject = pending_photo.pop(chat_id)
                                    code = users["child_to_code"].get(str(chat_id))
                                    child_name = users["children"][code]["name"] if code else "Ребёнок"
                                    await bot.send_message(
                                        text="👍 Отлично! Фото отправлено родителю на проверку. Ты молодец!",
                                        chat_id=chat_id,
                                    )
                                    if parent_chat_id:
                                        kb = InlineKeyboard().add(
                                            CallbackButton("✅ Подтвердить", f"confirm_{code}"),
                                            CallbackButton("❌ Отклонить", f"reject_{code}"),
                                        )
                                        if image_url:
                                            await bot.send_message(
                                                text=f"📸 {child_name} прислал фото по {subject}. Проверьте:",
                                                chat_id=parent_chat_id,
                                                attachments=[{"type": "image", "payload": {"url": image_url}}],
                                            )
                                        else:
                                            await bot.send_message(
                                                text=f"📸 {child_name} прислал фото по {subject} (URL недоступен).",
                                                chat_id=parent_chat_id,
                                            )
                                        await bot.send_message(
                                            text="Подтвердите или отклоните:",
                                            chat_id=parent_chat_id,
                                            attachments=[kb],
                                        )
                                    break

                                # 2. Фото от родителя (ответ на запрос ребёнка)
                                if chat_id == parent_chat_id and chat_id in pending_parent_request:
                                    req = pending_parent_request.pop(chat_id)
                                    target_child = req["child_chat"]
                                    subject = req["subject"]
                                    if image_url:
                                        await bot.send_message(
                                            text=f"📸 Родитель прислал задание по {subject}:",
                                            chat_id=target_child,
                                            attachments=[{"type": "image", "payload": {"url": image_url}}],
                                        )
                                    else:
                                        await bot.send_message(
                                            text=f"📸 Родитель прислал задание по {subject} (фото недоступно).",
                                            chat_id=target_child,
                                        )
                                    await bot.send_message(text="✅ Фото задания отправлено ребёнку.", chat_id=chat_id)
                                    break
            except Exception as e:
                print(f"Ошибка обработки update: {e}", flush=True)

if __name__ == "__main__":
    asyncio.run(main())
