import asyncio
import json
import os
import random
import subprocess
from datetime import datetime, date
from pathlib import Path
from maxpyin import AsyncMaxBot, CallbackButton, InlineKeyboard

# ---------- Настройки для Bothost ----------
BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise ValueError("Не найдена переменная окружения BOT_TOKEN")

# ---------- Постоянное хранилище Bothost ----------
DATA_DIR = os.getenv("DATA_DIR", "/app/data")
os.makedirs(DATA_DIR, exist_ok=True)

SCHEDULE_FILE = os.path.join(DATA_DIR, "schedule.json")
STATS_FILE = os.path.join(DATA_DIR, "stats.json")
USERS_FILE = os.path.join(DATA_DIR, "users.json")

DAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
WEEKDAY_MAP = {"Mon": "Пн", "Tue": "Вт", "Wed": "Ср", "Thu": "Чт",
               "Fri": "Пт", "Sat": "Сб", "Sun": "Вс"}

# ---------- Конвертация сертификата Минцифры ----------

def ensure_pem_cert():
    """Конвертирует .cer (DER) в .pem, если это необходимо"""
    cer_path = "Russian_Trusted_Root_CA.cer"
    pem_path = "/app/certs/russian_trusted_root.pem"

    Path("/app/certs").mkdir(parents=True, exist_ok=True)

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
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return default

def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

# ---------- Данные ----------

schedule_data = load_json(SCHEDULE_FILE, {day: [] for day in DAYS})

users = load_json(USERS_FILE, {
    "parent": None,
    "children": {},
    "child_to_code": {}
})

pending_photo = {}
user_state = {}
parent_chat_id = users.get("parent")

# ---------- Клавиатуры ----------

def days_keyboard():
    return InlineKeyboard().add(*[CallbackButton(d, f"day_{d}") for d in DAYS])

def day_menu_keyboard(day):
    buttons = []
    for i, (time, subject) in enumerate(schedule_data[day]):
        buttons.append(CallbackButton(f"❌ {time}", f"del_{day}_{i}"))
    buttons.append(CallbackButton("➕ Добавить", f"add_{day}"))
    buttons.append(CallbackButton("⬅️ Назад", "back_days"))
    return InlineKeyboard().add(*buttons)

# ---------- Расписание ----------

async def schedule_task(bot):
    sent = set()
    while True:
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
                        CallbackButton("🤷‍♂️ Не задали", "no_hw"),
                    )
                    await bot.send_message(
                        text=f"📚 {child['name']}, пришло время для: {subject}\n\nТы сделал домашнее задание?",
                        chat_id=child_chat,
                        attachments=[kb],
                    )
                    print(f"Напоминание {child['name']}: {day_ru} {time} {subject}")

        if time_now == "00:00":
            sent.clear()

        await asyncio.sleep(30)

# ---------- Основной цикл ----------

async def main():
    global parent_chat_id

    print("Бот запущен...")
    async with AsyncMaxBot(BOT_TOKEN, verify=CERT_PATH) as bot:
        me = await bot.get_me()
        print(f"Успешное подключение: {me.username}")

        asyncio.create_task(schedule_task(bot))

        async for update in bot.poll(types=["message_created", "message_callback"]):

            if update.update_type == "message_callback":
                cb = update.callback
                payload = cb.payload
                chat_id = update.message.recipient.chat_id
                print(f"Callback: {payload}")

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
                    await bot.send_message(text=f"📅 {day}. Уроки:", chat_id=chat_id, attachments=[day_menu_keyboard(day)])

                elif payload and payload.startswith("del_"):
                    if chat_id != parent_chat_id:
                        await bot.answer_callback(cb.callback_id, notification="Только для родителя")
                        continue
                    parts = payload.split("_")
                    day, idx = parts[1], int(parts[2])
                    if 0 <= idx < len(schedule_data[day]):
                        removed = schedule_data[day].pop(idx)
                        save_json(SCHEDULE_FILE, schedule_data)
                        await bot.answer_callback(cb.callback_id, notification=f"Удалено: {removed[1]}")
                    await bot.send_message(text=f"📅 {day}. Уроки:", chat_id=chat_id, attachments=[day_menu_keyboard(day)])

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
                    await bot.send_message(text=f"📸 Пришли фото решения по {subject}.", chat_id=chat_id)

                elif payload == "no_hw":
                    pending_photo.pop(chat_id, None)
                    await bot.answer_callback(cb.callback_id, notification="Принято!")
                    await bot.send_message(text="👌 Хорошо, отдыхай!", chat_id=chat_id)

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
                            text=f"🎉 {child['name']} получил +5 ⭐\n💰 Всего звёзд: {child['stars']}",
                            chat_id=child["chat_id"],
                        )
                    await bot.send_message(text=f"✅ Вы подтвердили задание для {child['name']}.", chat_id=chat_id)

                elif payload and payload.startswith("reject_"):
                    code = payload.split("_", 1)[1]
                    child = users["children"].get(code)
                    await bot.answer_callback(cb.callback_id, notification="Отклонено.")
                    if child and child.get("chat_id"):
                        await bot.send_message(text="❌ Родитель не подтвердил решение. Попробуй ещё раз.", chat_id=child["chat_id"])
                    await bot.send_message(text=f"❌ Вы отклонили задание.", chat_id=chat_id)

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
                        await bot.send_message(text=f"✅ Привязка успешна! Ты {name}. Будем присылать напоминания.", chat_id=chat_id)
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
                        await bot.send_message(text=f"📅 {day}. Уроки:", chat_id=chat_id, attachments=[day_menu_keyboard(day)])
                        continue

                if message.body and message.body.attachments:
                    for att in message.body.attachments:
                        if att.get("type") in ("image", "photo"):
                            code = users["child_to_code"].get(str(chat_id))
                            if code:
                                if chat_id not in pending_photo:
                                    await bot.send_message(text="Сначала нажми «✅ Сделал», затем пришли фото.", chat_id=chat_id)
                                    break
                                subject = pending_photo[chat_id]
                                kb = InlineKeyboard().add(
                                    CallbackButton("✅ Подтвердить", f"confirm_{code}"),
                                    CallbackButton("❌ Отклонить", f"reject_{code}"),
                                )
                                await bot.send_message(
                                    text=f"📸 {users['children'][code]['name']} прислал фото по {subject}. Проверьте:",
                                    chat_id=parent_chat_id,
                                    attachments=[kb],
                                )
                                await bot.send_message(text="📤 Фото отправлено родителю.", chat_id=chat_id)
                            else:
                                await bot.send_message(text="Фото принимаются только от привязанного ребёнка.", chat_id=chat_id)
                            break

if __name__ == "__main__":
    asyncio.run(main())
