import asyncio
import logging
import re
from datetime import datetime, timedelta
from typing import List, Tuple

import aiosqlite
from aiogram import Bot, Dispatcher, types
from aiogram.contrib.fsm_storage.memory import MemoryStorage
from aiogram.dispatcher import FSMContext
from aiogram.dispatcher.filters.state import State, StatesGroup
from aiogram.dispatcher.filters import Command
from aiogram.utils import executor

#конфигурация
API_TOKEN = ""
ADMIN_ID = 0
DB_PATH = "booking_system.db"
PRICE_PER_HOUR = 400
WORK_START = 8.0
WORK_END = 23.0
EXPIRY_MINS = 15
PAGE_SIZE = 8

logging.basicConfig(level=logging.INFO)
bot = Bot(token=API_TOKEN, parse_mode="HTML")
dp = Dispatcher(bot, storage=MemoryStorage())


def fmt_t(h: float) -> str:
    return f"{int(h):02d}:{'30' if h % 1 else '00'}"


def fmt_date(d: str) -> str:
    try:
        return datetime.strptime(d, '%Y-%m-%d').strftime('%d.%m')
    except:
        return d

async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('''CREATE TABLE IF NOT EXISTS bookings
                            (
                                id INTEGER PRIMARY KEY AUTOINCREMENT,
                                hall_name TEXT,
                                date TEXT,
                                start_time REAL,
                                end_time REAL,
                                user_id INTEGER,
                                user_full_name TEXT,
                                username TEXT,
                                status TEXT,
                                created_at DATETIME
                            )''')
        # Добавляем колонку если её нет (для существующих БД)
        try:
            await db.execute("ALTER TABLE bookings ADD COLUMN username TEXT")
        except:
            pass
        await db.commit()


async def cleanup_expired_bookings():
    async with aiosqlite.connect(DB_PATH) as db:
        limit = (datetime.now() - timedelta(minutes=EXPIRY_MINS)).strftime('%Y-%m-%d %H:%M:%S')
        await db.execute("DELETE FROM bookings WHERE status = 'pending' AND created_at < ?", (limit,))
        limit_paid = (datetime.now() - timedelta(minutes=EXPIRY_MINS * 2)).strftime('%Y-%m-%d %H:%M:%S')
        await db.execute("DELETE FROM bookings WHERE status = 'paid_waiting' AND created_at < ?", (limit_paid,))
        await db.commit()


# --- СОСТОЯНИЯ ---
class BookingStates(StatesGroup):
    choosing_hall = State()
    choosing_date = State()
    choosing_interval = State()
    choosing_start_hour = State()
    input_duration = State()
    input_fullname = State()
    waiting_payment = State()


class AdminStates(StatesGroup):
    choosing_hall = State()
    choosing_action = State()
    choosing_date = State()
    input_range = State()
    input_name = State()

def get_halls_kb(prefix="hall", include_all=False):
    kb = types.InlineKeyboardMarkup(row_width=1)
    halls = [("🖤 Черный зал", "Черный"), ("❤️ Красный зал", "Красный"), ("🩶 Серый зал", "Серый")]
    for text, val in halls:
        kb.add(types.InlineKeyboardButton(text, callback_data=f"{prefix}_{val}"))
    if include_all:
        kb.add(types.InlineKeyboardButton("💥 СБРОСИТЬ ВЕСЬ ДЕНЬ", callback_data=f"{prefix}_ALL"))
    return kb


def get_date_kb(prefix="date"):
    kb = types.InlineKeyboardMarkup(row_width=2)
    for i in range(7):
        d = datetime.now() + timedelta(days=i)
        iso = d.strftime('%Y-%m-%d')
        label = d.strftime('%d.%m')
        kb.insert(types.InlineKeyboardButton(label, callback_data=f"{prefix}_{iso}"))
    kb.row(types.InlineKeyboardButton("Я передумал(а) ✨", callback_data="cancel_booking"))
    return kb


def get_time_pages(start_limit: float, end_limit: float, page: int = 0): #СУКА МРАЗИ КТО БЛЯТЬ ТРОНЕТ ЭТУ ФУНКЦИЮ НА КУСКИ ПОРЕЖУ БЛЯДИ, ОНА НА МОЛИТВАХ СТОИТ И ТАК
    slots = []
    curr = start_limit
    while curr < end_limit:
        slots.append(curr)
        curr += 0.5
    total_pages = (len(slots) - 1) // PAGE_SIZE + 1
    page = max(0, min(page, total_pages - 1))
    current_slots = slots[page * PAGE_SIZE: (page + 1) * PAGE_SIZE]
    kb = types.InlineKeyboardMarkup(row_width=2)
    for s in current_slots:
        kb.insert(types.InlineKeyboardButton(fmt_t(s), callback_data=f"st_{s}"))
    nav = [
        types.InlineKeyboardButton("⬅️", callback_data=f"pg_{page - 1}") if page > 0 else types.InlineKeyboardButton(
            "▪️", callback_data="none"),
        types.InlineKeyboardButton(f"{page + 1} из {total_pages}", callback_data="none"),
        types.InlineKeyboardButton("➡️",
                                   callback_data=f"pg_{page + 1}") if page < total_pages - 1 else types.InlineKeyboardButton(
            "▪️", callback_data="none")
    ]
    return kb.row(*nav).row(types.InlineKeyboardButton("🔄 Начать сначала", callback_data="cancel_booking"))


#пользователь

@dp.message_handler(Command("start"), state="*")
async def cmd_start(message: types.Message, state: FSMContext):
    await state.finish()
    await message.answer(
        "<b>Добро пожаловать в Paradise ✨ </b>\nМы очень рады, что вы выбрали нашу студию 🤍")
    await message.answer("\n\n<b>🖤❤️🩶 Описание залов Paradise</b>\nВсе залы одинаково оснащены и отличаются только цветом:\n\n• Площадь — 50 м²\n• Напольные лампы с возможностью выбрать цвет освещения \n• Большое зеркало\n• Музыкальная колонка\n\n<b>Пожалуйста, выберите зал для бронирования 👇</b>", reply_markup=get_halls_kb())
    await BookingStates.choosing_hall.set()


@dp.callback_query_handler(lambda c: c.data.startswith('hall_'), state=BookingStates.choosing_hall)
async def proc_hall(callback: types.CallbackQuery, state: FSMContext):
    hall = callback.data.split("_")[1]
    await state.update_data(hall=hall)
    await callback.message.edit_text(
        f"Отличный вкус! <b>{hall} зал</b> — прекрасный выбор. ✨\nНа какое число планируем ваш визит?",
        reply_markup=get_date_kb())
    await BookingStates.choosing_date.set()


@dp.callback_query_handler(lambda c: c.data.startswith('date_'), state=BookingStates.choosing_date)
async def proc_date(callback: types.CallbackQuery, state: FSMContext):
    date_str = callback.data.split("_")[1]
    d = await state.get_data()
    await cleanup_expired_bookings()
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
                "SELECT start_time, end_time FROM bookings WHERE hall_name=? AND date=? AND status!='rejected'",
                (d['hall'], date_str)) as cursor:
            booked = await cursor.fetchall()

    booked = sorted(booked, key=lambda x: x[0])
    free = []
    curr = WORK_START
    for b_s, b_e in booked:
        if b_s > curr: free.append((curr, b_s))
        curr = max(curr, b_e)
    if curr < WORK_END: free.append((curr, WORK_END))

    if not free:
        return await callback.answer("Ой, кажется, на этот день все окошки уже заняты! ✨ Попробуйте другую дату.",
                                     show_alert=True)

    kb = types.InlineKeyboardMarkup(row_width=1)
    for s, e in free: kb.add(types.InlineKeyboardButton(f"{fmt_t(s)} - {fmt_t(e)}", callback_data=f"int_{s}_{e}"))
    await state.update_data(date=date_str)
    await callback.message.edit_text(
        f"Так, смотрю наше расписание на <b>{fmt_date(date_str)}</b>... 📋\nВот свободные блоки времени. Какой вам подходит?",
        reply_markup=kb.add(types.InlineKeyboardButton("🔄 Назад", callback_data="cancel_booking")))
    await BookingStates.choosing_interval.set()


@dp.callback_query_handler(lambda c: c.data.startswith('int_'), state=BookingStates.choosing_interval)
async def proc_int(callback: types.CallbackQuery, state: FSMContext):
    _, s, e = callback.data.split("_")
    await state.update_data(c_interval=(float(s), float(e)))
    await callback.message.edit_text("Идеально. Во сколько именно вас ждать? ✨\nВыберите время начала записи:",
                                     reply_markup=get_time_pages(float(s), float(e), 0))
    await BookingStates.choosing_start_hour.set()


@dp.callback_query_handler(lambda c: c.data.startswith('pg_'), state=BookingStates.choosing_start_hour)
async def proc_page(callback: types.CallbackQuery, state: FSMContext):
    page = int(callback.data.split("_")[1])
    d = await state.get_data()
    await callback.message.edit_reply_markup(get_time_pages(d['c_interval'][0], d['c_interval'][1], page))


@dp.callback_query_handler(lambda c: c.data.startswith('st_'), state=BookingStates.choosing_start_hour)
async def proc_st(callback: types.CallbackQuery, state: FSMContext):
    start_h = float(callback.data.split("_")[1])
    d = await state.get_data()
    max_dur = d['c_interval'][1] - start_h
    await state.update_data(start_hour=start_h)
    await callback.message.edit_text(
        f"Принято! Начало в <b>{fmt_t(start_h)}</b>. 👌\n\nНа сколько часов вам нужно пространство?\n(Введите число, например: <b>1</b> или <b>1.5</b>)\n<i>Максимум для этого блока: {max_dur} ч.</i>\n\nНапоминаю: вход и выход — строго по времени бронирования, а минимальная аренда — 1 час 💜")
    await BookingStates.input_duration.set()


@dp.message_handler(state=BookingStates.input_duration)
async def proc_dur(message: types.Message, state: FSMContext):
    try:
        dur = float(message.text.replace(',', '.'))
        d = await state.get_data()
        max_dur = d['c_interval'][1] - d['start_hour']

        if dur % 0.5 != 0:
            return await message.answer(
                "Мы бронируем кратно <b>30 минутам</b> (1, 1.5, 2 часа). Пожалуйста, введи ровное значение!")

        if 0.5 <= dur <= max_dur:
            await state.update_data(duration=dur, end_hour=d['start_hour'] + dur)
            await message.answer("Напишите, пожалуйста, как к вам обращаться? 🥰")
            await BookingStates.input_fullname.set()
        else:
            await message.answer(f"Вот это настрой! Но в этом блоке осталось всего <b>{max_dur} ч.</b> ⏳\nПожалуйста, введите число поменьше, чтобы мы смогли вас записать!")
    except:
        await message.answer("Ой, не могу распознать время... 🤔\nНапишите длительность <b>только цифрами</b>.\n\n<i>Пример: 1 или 1.5</i>")


@dp.message_handler(state=BookingStates.input_fullname)
async def proc_name(message: types.Message, state: FSMContext):
    uname = f"@{message.from_user.username}" if message.from_user.username else f"tg://user?id={message.from_user.id}"
    await state.update_data(fullname=message.text, username=uname)
    d = await state.get_data()
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
                "SELECT id FROM bookings WHERE hall_name=? AND date=? AND status!='rejected' AND NOT (end_time <= ? OR start_time >= ?)",
                (d['hall'], d['date'], d['start_hour'], d['start_hour'] + d['duration'])) as cur:
            if await cur.fetchone():
                await message.answer("<b>Минутку!</b> Это время уже успели перехватить. 🏃‍♀️\nПопробуйте другое окошко или другой зал: /start")
                return await state.finish()
        await db.execute(
            "INSERT INTO bookings (hall_name, date, start_time, end_time, user_id, user_full_name, username, status, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (d['hall'], d['date'], d['start_hour'], d['end_hour'], message.from_user.id, message.text, uname, 'pending',
             datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
        await db.commit()
    hall_emoji = {"Черный": "🖤", "Красный": "❤️", "Серый": "🩶"}.get(d['hall'], "🏠")
    await message.answer(
        f"📋 <b>Проверьте вашу заявку:</b>\n\n"
        f"{hall_emoji} <b>Зал:</b> {d['hall']}\n"
        f"📅 <b>Дата:</b> {fmt_date(d['date'])}\n"
        f"⏰ <b>Время:</b> {fmt_t(d['start_hour'])} — {fmt_t(d['end_hour'])}\n"
        f"👤 <b>Имя:</b> {message.text}\n"
        f"💰 <b>Сумма:</b> {int(d['duration'] * PRICE_PER_HOUR)}₽\n\n"
        f"⏳ Резерв держим <b>{EXPIRY_MINS} минут</b>.\n"
        f"❗️ Отмена и перенос — только за 24 часа. Менее чем за 24 часа оплата не возвращается.\n\n"
        f"💳 <b>Реквизиты для оплаты:</b> +7 960 856-84-54\n\n"
        f"Пожалуйста, отправьте фото чека в этот чат 💜")
    await BookingStates.waiting_payment.set()


@dp.message_handler(state=BookingStates.waiting_payment, content_types=['photo'])
async def proc_pay(message: types.Message, state: FSMContext):
    d = await state.get_data()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE bookings SET status='paid_waiting' WHERE user_id=? AND status='pending'",
                         (message.from_user.id,))
        await db.commit()

    kb = types.InlineKeyboardMarkup().add(
        types.InlineKeyboardButton("Одобрить ✅", callback_data=f"adm_ok_{message.from_user.id}_{d['start_hour']}"))
    kb.add(types.InlineKeyboardButton("Отказ ❌", callback_data=f"adm_no_{message.from_user.id}"))

    try:
        await bot.send_photo(ADMIN_ID, message.photo[-1].file_id,
                             caption=f"🔔 ЧЕК: {d['hall']}\n{fmt_date(d['date'])} | {fmt_t(d['start_hour'])}-{fmt_t(d['end_hour'])}\nИмя: {d.get('fullname')}\nКонтакт: {d.get('username')}",
                             reply_markup=kb)
    except Exception as e:
        logging.error(f"Не удалось отправить чек администратору: {e}")
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("UPDATE bookings SET status='pending' WHERE user_id=? AND status='paid_waiting'",
                             (message.from_user.id,))
            await db.commit()
        await message.answer(
            "⚠️ Произошла техническая ошибка при отправке чека администратору.\n"
            "Пожалуйста, напишите напрямую: @vsparadise и укажите ваше имя и время бронирования.")
        await state.finish()
        return

    await message.answer("Спасибо! Чек получили. ✨\nПередаю заявку администратору, ожидайте подтверждения в ближайшее время! 💜")
    await state.finish()


@dp.callback_query_handler(lambda c: c.data.startswith('adm_'), state="*")
async def adm_decision(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    p = callback.data.split("_")
    uid = int(p[2])
    async with aiosqlite.connect(DB_PATH) as db:
        if p[1] == "ok":
            await db.execute("UPDATE bookings SET status='confirmed' WHERE user_id=? AND start_time=?",
                             (uid, float(p[3])))
            await bot.send_message(uid, "Ваша тренировка подтверждена! 🎉\n\n• Оставляйте зал чистым и аккуратным\n• Бережно относитесь к оборудованию и имуществу\n• Сменная обувь <b>обязательна</b>\n• Если имеются какие-то вопросы - напишите нам: @vsparadise\n\nДо встречи в Paradise! 💜")
            res = "✅ ОДОБРЕНО"
        else:
            await db.execute("DELETE FROM bookings WHERE user_id=? AND (status='paid_waiting' OR status='pending')",
                             (uid,))
            await bot.send_message(uid, "Бронь отклонена... 😔 Проверьте актуальность или достоверность чека. Если уверены, что произошла ошибка - напишите нам: @vsparadise")
            res = "❌ ОТКЛОНЕНО"
        await db.commit()
    await callback.message.edit_caption(callback.message.caption + f"\n\n{res}")


@dp.message_handler(Command("check"), user_id=ADMIN_ID, state="*")
async def adm_check(message: types.Message):
    from collections import defaultdict
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
                "SELECT user_full_name, date, start_time, end_time, hall_name, status, username FROM bookings ORDER BY date, start_time") as cur:
            rows = await cur.fetchall()

    if not rows:
        return await message.answer("📋 Бронирований нет.")

    STATUS_LABEL = {
        "pending":      "⏳ ждёт оплаты",
        "paid_waiting": "💳 чек на проверке",
        "confirmed":    "✅ подтверждено",
        "rejected":     "❌ отклонено",
    }
    HALL_EMOJI = {"Черный": "🖤", "Красный": "❤️", "Серый": "🩶"}

    by_date = defaultdict(list)
    for row in rows:
        by_date[row[1]].append(row)

    blocks = []
    for date_iso in sorted(by_date.keys()):
        day_lines = [f"📅 <b>{fmt_date(date_iso)}</b>"]
        for name, date, s, e, hall, status, uname in sorted(by_date[date_iso], key=lambda x: x[2]):
            emoji = HALL_EMOJI.get(hall, "🏠")
            status_str = STATUS_LABEL.get(status, status)
            contact = uname if uname else "—"
            day_lines.append(
                f"{emoji} <b>{fmt_t(s)}–{fmt_t(e)}</b>  {hall}\n"
                f"    👤 {name}  ·  {contact}\n"
                f"    {status_str}"
            )
        blocks.append("\n".join(day_lines))

    full_text = f"📋 <b>Все бронирования</b>\n\n" + "\n\n─────────────\n\n".join(blocks)

    if len(full_text) <= 4096:
        await message.answer(full_text)
    else:
        header_sent = False
        for block in blocks:
            chunk = ("📋 <b>Все бронирования</b>\n\n" + block) if not header_sent else block
            header_sent = True
            await message.answer(chunk)


#контрол

@dp.message_handler(Command("control"), user_id=ADMIN_ID, state="*")
async def adm_control(message: types.Message, state: FSMContext):
    await state.finish()
    await message.answer("🕹 <b>Управление</b>\n\nВыберите зал:", reply_markup=get_halls_kb("act", True))
    await AdminStates.choosing_hall.set()


@dp.callback_query_handler(lambda c: c.data.startswith('act_'), state=AdminStates.choosing_hall)
async def adm_act_hall(callback: types.CallbackQuery, state: FSMContext):
    hall = callback.data.split("_")[1]
    await state.update_data(ahall=hall)

    if hall == "ALL":
        await state.update_data(aaction="clear")
        await callback.message.edit_text("💥 <b>Сброс всего дня</b>\nВыберите дату:", reply_markup=get_date_kb("adate"))
        await AdminStates.choosing_date.set()
        return

    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(types.InlineKeyboardButton("🗑 Очистить (снять бронь)", callback_data="aaction_clear"))
    kb.add(types.InlineKeyboardButton("📌 Занять (заблокировать)", callback_data="aaction_occupy"))
    await callback.message.edit_text(f"Зал: <b>{hall}</b>\n\nЧто делаем?", reply_markup=kb)
    await AdminStates.choosing_action.set()


@dp.callback_query_handler(lambda c: c.data.startswith('aaction_'), state=AdminStates.choosing_action)
async def adm_act_action(callback: types.CallbackQuery, state: FSMContext):
    action = callback.data.split("_")[1]
    await state.update_data(aaction=action)
    d = await state.get_data()
    label = "🗑 Очистить" if action == "clear" else "📌 Занять"
    await callback.message.edit_text(
        f"Зал: <b>{d['ahall']}</b> | {label}\n\nВыберите дату:",
        reply_markup=get_date_kb("adate"))
    await AdminStates.choosing_date.set()


@dp.callback_query_handler(lambda c: c.data.startswith('adate_'), state=AdminStates.choosing_date)
async def adm_act_date(callback: types.CallbackQuery, state: FSMContext):
    date_val = callback.data.split("_")[1]
    d = await state.get_data()

    if d['ahall'] == "ALL":
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("DELETE FROM bookings WHERE date=?", (date_val,))
            await db.commit()
        await callback.message.edit_text(f"💥 Весь день <b>{fmt_date(date_val)}</b> очищен.")
        await state.finish()
        return

    await state.update_data(adate=date_val)
    action = d.get('aaction', 'clear')
    label = "🗑 Очистить" if action == "clear" else "📌 Занять"
    await callback.message.edit_text(
        f"Зал: <b>{d['ahall']}</b> | {label} | <b>{fmt_date(date_val)}</b>\n\n"
        f"Введите диапазон часов (например: <b>10-13</b> или <b>10-13.5</b>):")
    await AdminStates.input_range.set()


@dp.message_handler(state=AdminStates.input_range, user_id=ADMIN_ID)
async def adm_act_range(message: types.Message, state: FSMContext):
    nums = re.findall(r"\d+\.?\d*", message.text.replace(',', '.'))
    if len(nums) != 2:
        return await message.answer("Ошибка формата. Пример: <b>10-13</b> или <b>10-13.5</b>")
    s, e = float(nums[0]), float(nums[1])
    if s >= e:
        return await message.answer("Начало должно быть меньше конца.")
    await state.update_data(astart=s, aend=e)
    d = await state.get_data()

    if d['aaction'] == "clear":
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                "DELETE FROM bookings WHERE hall_name=? AND date=? AND start_time >= ? AND start_time < ?",
                (d['ahall'], d['adate'], s, e))
            await db.commit()
        await message.answer(
            f"🗑 Готово! Брони с <b>{fmt_t(s)}</b> до <b>{fmt_t(e)}</b> в зале <b>{d['ahall']}</b> на <b>{fmt_date(d['adate'])}</b> удалены.")
        await state.finish()
    else:
        await message.answer("На чьё имя бронируем? ✍️")
        await AdminStates.input_name.set()


@dp.message_handler(state=AdminStates.input_name, user_id=ADMIN_ID)
async def adm_act_name(message: types.Message, state: FSMContext):
    name = message.text
    d = await state.get_data()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO bookings (hall_name, date, start_time, end_time, user_id, user_full_name, username, status, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (d['ahall'], d['adate'], d['astart'], d['aend'], ADMIN_ID, name, '@vsparadise', 'confirmed',
             datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
        await db.commit()
    await message.answer(
        f"📌 Готово! Зал <b>{d['ahall']}</b> на <b>{fmt_date(d['adate'])}</b> с <b>{fmt_t(d['astart'])}</b> до <b>{fmt_t(d['aend'])}</b> занят на имя <b>{name}</b>.")
    await state.finish()


@dp.callback_query_handler(lambda c: c.data == "cancel_booking", state="*")
async def cancel(callback: types.CallbackQuery, state: FSMContext):
    await state.finish()
    await callback.message.edit_text("💜 Отменено. Жми /start")


async def on_startup(_):
    await init_db()
    asyncio.create_task(shadow_cleanup())


async def shadow_cleanup():
    while True:
        await cleanup_expired_bookings()
        await asyncio.sleep(60)


if __name__ == "__main__":
    executor.start_polling(dp, on_startup=on_startup, skip_updates=True)