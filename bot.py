import logging
import asyncio
import json
import os
from datetime import datetime, timedelta
import pytz

from aiogram import Bot, Dispatcher, types, F
from aiogram.types import (
    ReplyKeyboardMarkup, KeyboardButton,
    InlineKeyboardMarkup, InlineKeyboardButton
)
from aiogram.filters import Command
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage

# -------------------------------
# Настройки
# -------------------------------
API_TOKEN = "8370797958:AAE5eXZOq66IhaK3D9Y5tU9ad-2AQQPuf3s"   # <-- токен бота
ADMINS = [7565250716, 8048631870, 7721203223]                 # <-- список айди админов

PAYMENT_DETAILS = """
💳 Реквизиты для перевода:
✅ Сбербанк: 
Имя получателя: Иван Иванов
❗ После перевода отправьте ФИО отправителя и способ оплаты.
"""

logging.basicConfig(level=logging.INFO)
bot = Bot(token=API_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

# -------------------------------
# Каталог (JSON)
# -------------------------------
CATALOG_FILE = "catalog.json"
if not os.path.exists(CATALOG_FILE):
    with open(CATALOG_FILE, "w", encoding="utf-8") as f:
        json.dump([], f, ensure_ascii=False, indent=2)

def load_catalog():
    with open(CATALOG_FILE, "r", encoding="utf-8") as f:
        return json.load(f)

def save_catalog():
    with open(CATALOG_FILE, "w", encoding="utf-8") as f:
        json.dump(catalog, f, ensure_ascii=False, indent=2)

catalog = load_catalog()

# -------------------------------
# Данные (в памяти)
# -------------------------------
carts: dict[int, list] = {}
orders: dict[int, dict] = {}
booked_slots: set[str] = set()

# -------------------------------
# FSM состояния
# -------------------------------
class EditProduct(StatesGroup):
    waiting_price = State()
    waiting_name = State()
    waiting_new_category = State()
    waiting_options = State()

class OrderProcess(StatesGroup):
    choosing_type = State()
    choosing_date = State()
    choosing_time = State()
    entering_name = State()
    entering_payment = State()

# -------------------------------
# Вспомогательные функции
# -------------------------------
def is_admin(user_id: int) -> bool:
    return user_id in ADMINS   # ✅ исправлено

def get_cart(user_id: int):
    return carts.setdefault(user_id, [])

def add_to_cart(user_id: int, item: dict):
    carts.setdefault(user_id, []).append(item)

def clear_cart(user_id: int):
    carts[user_id] = []

def format_cart(user_id: int) -> str:
    cart = get_cart(user_id)
    if not cart:
        return "Ваша корзина пуста."
    text = "🛒 Ваша корзина:\n\n"
    total = 0
    for i, item in enumerate(cart, start=1):
        line = f"{i}. {item['name']} - {item['price']}₽"
        if "option" in item:
            line += f" ({item['option']})"
        text += line + "\n"
        total += item["price"]
    text += f"\n💰 Итого: {total}₽"
    return text

MSK = pytz.timezone("Europe/Moscow")

def generate_time_slots() -> list[str]:
    slots = []
    start_time = datetime.strptime("12:00", "%H:%M")
    end_time = datetime.strptime("22:00", "%H:%M")
    while start_time <= end_time:
        slots.append(start_time.strftime("%H:%M"))
        start_time += timedelta(minutes=30)
    return slots

async def send_admin_catalog_menu(chat_id: int):
    kb = InlineKeyboardBuilder()
    if not catalog:
        kb.button(text="➕ Добавить категорию", callback_data="add_category")
        kb.button(text="⬅️ В админ-панель", callback_data="admin_root")
        kb.adjust(1)
        await bot.send_message(chat_id, "Категорий пока нет. Добавьте первую:", reply_markup=kb.as_markup())
        return

    for i, category in enumerate(catalog):
        kb.button(text=f"📦 {category['name']}", callback_data=f"admin_cat_{i}")
    kb.button(text="➕ Добавить категорию", callback_data="add_category")
    kb.button(text="⬅️ В админ-панель", callback_data="admin_root")
    kb.adjust(1)
    await bot.send_message(chat_id, "Категории:", reply_markup=kb.as_markup())

async def send_admin_category_menu(chat_id: int, cat_id: int):
    if not (0 <= cat_id < len(catalog)):
        await bot.send_message(chat_id, "Категория не найдена")
        return
    category = catalog[cat_id]
    kb = InlineKeyboardBuilder()
    if category["items"]:
        for idx, item in enumerate(category["items"]):
            kb.button(text=f"{item['name']} — {item['price']}₽", callback_data=f"admin_item_{cat_id}_{idx}")
    else:
        kb.button(text="(товаров нет)", callback_data="noop")
    kb.button(text="➕ Добавить товар", callback_data=f"admin_add_{cat_id}")
    kb.button(text="🗑 Удалить категорию", callback_data=f"del_cat_{cat_id}")
    kb.button(text="⬅️ Назад к категориям", callback_data="admin_catalog")
    kb.adjust(1)
    await bot.send_message(chat_id, f"Категория: {category['name']}", reply_markup=kb.as_markup())

async def send_item_card(chat_id: int, cat_id: int, idx: int):
    if not (0 <= cat_id < len(catalog)) or not (0 <= idx < len(catalog[cat_id]["items"])):
        await bot.send_message(chat_id, "❌ Товар не найден")
        return
    item = catalog[cat_id]["items"][idx]
    options_line = ""
    if "options" in item and item["options"]:
        options_line = "\n• Вкусы: " + ", ".join(item["options"])
    text = f"Товар:\n• Название: {item['name']}\n• Цена: {item['price']}₽{options_line}"
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Изменить название", callback_data=f"editname_{cat_id}_{idx}")],
        [InlineKeyboardButton(text="💵 Изменить цену", callback_data=f"editprice_{cat_id}_{idx}")],
        [InlineKeyboardButton(text="🎨 Изменить вкусы", callback_data=f"editopts_{cat_id}_{idx}")],
        [InlineKeyboardButton(text="🗑 Удалить товар", callback_data=f"del_item_{cat_id}_{idx}")],
        [InlineKeyboardButton(text="⬅️ Назад к категории", callback_data=f"admin_cat_{cat_id}")]
    ])
    await bot.send_message(chat_id, text, reply_markup=kb)

# -------------------------------
# Главное меню (клиент)
# -------------------------------
main_kb = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="Каталог")],
        [KeyboardButton(text="Корзина"), KeyboardButton(text="Очистить корзину")],
        [KeyboardButton(text="Оформить заказ")]
    ],
    resize_keyboard=True
)

@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    await message.answer("Привет! 👋 Выберите действие:", reply_markup=main_kb)

# -------------------------------
# Каталог (клиент)
# -------------------------------
@dp.message(F.text == "Каталог")
async def show_catalog(message: types.Message):
    if not catalog:
        await message.answer("Каталог пуст. Обратитесь к администратору.")
        return
    kb = InlineKeyboardBuilder()
    for i, category in enumerate(catalog):
        kb.button(text=category["name"], callback_data=f"cat_{i}")
    kb.adjust(1)
    await message.answer("📂 Выберите категорию:", reply_markup=kb.as_markup())

@dp.callback_query(F.data.startswith("cat_"))
async def show_items(callback: types.CallbackQuery):
    cat_id = int(callback.data.split("_")[1])
    if not (0 <= cat_id < len(catalog)):
        await callback.answer("Категория не найдена", show_alert=True)
        return
    category = catalog[cat_id]
    kb = InlineKeyboardBuilder()
    for idx, item in enumerate(category["items"]):
        kb.button(text=f"{item['name']} - {item['price']}₽", callback_data=f"item_{cat_id}_{idx}")
    kb.button(text="⬅️ Назад", callback_data="back_catalog")
    kb.adjust(1)
    await callback.message.edit_text(f"📦 {category['name']}:", reply_markup=kb.as_markup())

@dp.callback_query(F.data.startswith("item_"))
async def choose_item(callback: types.CallbackQuery):
    _, cat_id, idx = callback.data.split("_")
    cat_id, idx = int(cat_id), int(idx)
    if not (0 <= cat_id < len(catalog)) or not (0 <= idx < len(catalog[cat_id]["items"])):
        await callback.answer("Товар не найден", show_alert=True)
        return
    item = catalog[cat_id]["items"][idx]

    # Если у товара есть опции (вкусы) — предложим выбрать
    if "options" in item and item["options"]:
        kb = InlineKeyboardBuilder()
        for opt in item["options"]:
            kb.button(text=opt, callback_data=f"chooseopt_{cat_id}_{idx}_{opt}")
        kb.button(text="⬅️ Назад", callback_data=f"cat_{cat_id}")
        kb.adjust(1)
        await callback.message.edit_text(
            f"🍭 {item['name']} ({item['price']}₽)\n\nВыберите вкус:",
            reply_markup=kb.as_markup()
        )
    else:
        add_to_cart(callback.from_user.id, {"name": item["name"], "price": item["price"]})
        await callback.answer("Добавлено в корзину ✅")

@dp.callback_query(F.data.startswith("chooseopt_"))
async def choose_option(callback: types.CallbackQuery):
    _, cat_id, idx, opt = callback.data.split("_", 3)
    cat_id, idx = int(cat_id), int(idx)
    item = catalog[cat_id]["items"][idx]
    add_to_cart(callback.from_user.id, {"name": item["name"], "price": item["price"], "option": opt})
    await callback.answer(f"Добавлено в корзину ✅ ({opt})")

@dp.callback_query(F.data == "back_catalog")
async def back_to_catalog(callback: types.CallbackQuery):
    kb = InlineKeyboardBuilder()
    for i, category in enumerate(catalog):
        kb.button(text=category["name"], callback_data=f"cat_{i}")
    kb.adjust(1)
    await callback.message.edit_text("📂 Выберите категорию:", reply_markup=kb.as_markup())

@dp.message(F.text == "Корзина")
async def show_cart(message: types.Message):
    await message.answer(format_cart(message.from_user.id))

@dp.message(F.text == "Очистить корзину")
async def clear_user_cart(message: types.Message):
    clear_cart(message.from_user.id)
    await message.answer("Корзина очищена 🗑️")

# -------------------------------
# Оформление заказа (финальная версия)
# -------------------------------

# -------------------------------
# Оформление заказа
# -------------------------------
@dp.message(F.text == "Оформить заказ")
async def checkout(message: types.Message, state: FSMContext):
    cart = get_cart(message.from_user.id)
    if not cart:
        await message.answer("Ваша корзина пуста ❌")
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏃 Самовывоз сегодня", callback_data="order_pickup")],
        [InlineKeyboardButton(text="📅 Бронь самовывоза", callback_data="order_reserve")],
        [InlineKeyboardButton(text="🚚 Доставка", callback_data="order_delivery")]
    ])
    await message.answer("Выберите способ получения:", reply_markup=kb)
    await state.set_state(OrderProcess.choosing_type)


@dp.callback_query(F.data.startswith("order_"))
async def choose_order_type(callback: types.CallbackQuery, state: FSMContext):
    order_type = callback.data.split("_")[1]  # pickup | reserve | delivery
    await state.update_data(order_type=order_type)

    if order_type == "pickup":
        today = datetime.now(MSK).date()
        slots = generate_time_slots()
        now = datetime.now(MSK)

        available = []
        for slot in slots:
            slot_time = datetime.strptime(slot, "%H:%M").time()
            if slot_time <= now.time():
                continue
            key = f"{today} {slot}"
            if key not in booked_slots:
                available.append(slot)

        if not available:
            await callback.answer("Сегодня нет доступных слотов ❌", show_alert=True)
            return

        kb = InlineKeyboardBuilder()
        for slot in available:
            kb.button(text=slot, callback_data=f"pickup_time_{slot}")
        kb.adjust(4)

        await callback.message.edit_text("⏰ Выберите время для самовывоза:", reply_markup=kb.as_markup())
        return

    # Бронь и доставка — календарь на 30 дней
    kb = InlineKeyboardBuilder()
    today = datetime.now(MSK).date()
    for i in range(0, 30):
        date = today + timedelta(days=i)
        kb.button(text=date.strftime("%d.%m"), callback_data=f"date_{date}")
    kb.adjust(4)
    await callback.message.edit_text("📅 Выберите дату:", reply_markup=kb.as_markup())
    await state.set_state(OrderProcess.choosing_date)


@dp.callback_query(F.data.startswith("pickup_time_"))
async def pickup_time(callback: types.CallbackQuery, state: FSMContext):
    time_slot = callback.data.split("_")[2]
    today = datetime.now(MSK).date()
    key = f"{today} {time_slot}"

    if key in booked_slots:
        await callback.answer("Это время уже занято ❌", show_alert=True)
        return

    booked_slots.add(key)

    user_id = callback.from_user.id
    order_id = len(orders) + 1
    orders[order_id] = {
        "user_id": user_id,
        "items": get_cart(user_id),
        "type": "Самовывоз сегодня",
        "date": str(today),
        "time": time_slot,
        "status": "new"
    }
    clear_cart(user_id)

    await callback.message.edit_text(f"✅ Ваш заказ отправлен админу. Время: {time_slot}")
    user = callback.from_user
    text = f"Новый заказ #{order_id}\nТип: Самовывоз сегодня\nДата: {today}\nВремя: {time_slot}\n👤 Пользователь: @{user.username if user.username else user.full_name}\n\n📦 Состав заказа:\n"
    for i, item in enumerate(orders[order_id]["items"], start=1):
        line = f"{i}. {item['name']} - {item['price']}₽"
        if "option" in item:
            line += f" ({item['option']})"
        text += line + "\n"

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Принять", callback_data=f"accept_{order_id}"),
         InlineKeyboardButton(text="❌ Отклонить", callback_data=f"reject_{order_id}")]
    ])
    for admin_id in ADMINS:
      await bot.send_message(admin_id, text, reply_markup=kb)


@dp.callback_query(F.data.startswith("date_"))
async def choose_date(callback: types.CallbackQuery, state: FSMContext):
    date_str = callback.data.split("_")[1]
    await state.update_data(date=date_str)

    slots = generate_time_slots()
    now = datetime.now(MSK)
    selected_date = datetime.strptime(date_str, "%Y-%m-%d").date()

    available = []
    for slot in slots:
        if selected_date == now.date() and datetime.strptime(slot, "%H:%M").time() <= now.time():
            continue
        key = f"{date_str} {slot}"
        if key not in booked_slots:
            available.append(slot)

    if not available:
        await callback.answer("Нет доступных слотов ❌", show_alert=True)
        return

    kb = InlineKeyboardBuilder()
    for slot in available:
        kb.button(text=slot, callback_data=f"time_{slot}")
    kb.adjust(4)

    await callback.message.edit_text("⏰ Выберите время:", reply_markup=kb.as_markup())
    await state.set_state(OrderProcess.choosing_time)


@dp.callback_query(F.data.startswith("time_"))
async def choose_time(callback: types.CallbackQuery, state: FSMContext):
    time_slot = callback.data.split("_")[1]

    data = await state.get_data()
    date_str = data.get("date")
    order_type = data.get("order_type")

    if not date_str or not order_type:
        await callback.answer("Ошибка выбора даты. Начните заново.", show_alert=True)
        await state.clear()
        return

    key = f"{date_str} {time_slot}"
    if key in booked_slots:
        await callback.answer("Это время уже занято ❌", show_alert=True)
        return

    booked_slots.add(key)
    await state.update_data(time=time_slot)

    await callback.message.edit_text(PAYMENT_DETAILS)
    await asyncio.sleep(0.5)
    await bot.send_message(callback.from_user.id, "Введите ФИО отправителя платежа:")
    await state.set_state(OrderProcess.entering_name)

@dp.message(OrderProcess.entering_name)
async def get_name(message: types.Message, state: FSMContext):
    name = message.text.strip()
    await state.update_data(name=name)
    await message.answer("Введите адрес доставки (или напишите «0» для брони):")
    await state.set_state(OrderProcess.entering_payment)
@dp.message(OrderProcess.entering_payment)
async def get_payment_info(message: types.Message, state: FSMContext):
    payment = message.text.strip()
    data = await state.get_data()
    user_id = message.from_user.id

    order_id = len(orders) + 1
    orders[order_id] = {
        "user_id": user_id,
        "items": get_cart(user_id),
        "type": ("Бронь самовывоза" if data["order_type"] == "reserve" else "Доставка"),
        "date": data["date"],
        "time": data["time"],
        "name": data["name"],
        "payment": payment,
        "status": "new"
    }
    clear_cart(user_id)

    await message.answer("✅ Ваш заказ отправлен на проверку админу.")
    await state.clear()

    user = message.from_user
    text = (
        f"Новый заказ #{order_id}\n"
        f"Тип: {orders[order_id]['type']}\n"
        f"Дата: {data['date']}\n"
        f"Время: {data['time']}\n"
        f"ФИО: {data['name']}\n"
        f"Адрес/Примечание: {payment}\n"
        f"👤 Пользователь: @{user.username if user.username else user.full_name}\n\n"
        f"📦 Состав заказа:\n"
    )
    for i, item in enumerate(orders[order_id]["items"], start=1):
        line = f"{i}. {item['name']} - {item['price']}₽"
        if "option" in item:
            line += f" ({item['option']})"
        text += line + "\n"

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Принять", callback_data=f"accept_{order_id}"),
         InlineKeyboardButton(text="❌ Отклонить", callback_data=f"reject_{order_id}")]
    ])
    for admin_id in ADMINS:
        await bot.send_message(admin_id, text, reply_markup=kb)


# -------------------------------
# Управление заказами (админ)
# -------------------------------
@dp.callback_query(F.data == "admin_orders")
async def admin_orders_menu(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    if not orders:
        await callback.message.edit_text("❌ Заказов пока нет.")
        return

    kb = InlineKeyboardBuilder()
    for order_id, order in orders.items():
        status = order["status"]
        slot = f"{order.get('date','—')} {order.get('time','—')}".strip()
        kb.button(text=f"Заказ #{order_id} — {status} ({slot})", callback_data=f"view_order_{order_id}")
    kb.button(text="⬅️ В админ-панель", callback_data="admin_root")
    kb.adjust(1)
    await callback.message.edit_text("🛒 Все заказы:", reply_markup=kb.as_markup())

@dp.callback_query(F.data.startswith("view_order_"))
async def view_order(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    order_id = int(callback.data.split("_")[2])
    order = orders.get(order_id)
    if not order:
        await callback.answer("Заказ не найден", show_alert=True)
        return

    text = f"📦 Заказ #{order_id}\nСтатус: {order['status']}\nТип: {order['type']}\n"
    if "date" in order:
        text += f"Дата: {order['date']}\nВремя: {order['time']}\n"
    if "name" in order:
        text += f"ФИО: {order['name']}\nОплата: {order['payment']}\n"

    text += "\nСостав заказа:\n"
    for i, item in enumerate(order["items"], start=1):
        line = f"{i}. {item['name']} — {item['price']}₽"
        if "option" in item:
            line += f" ({item['option']})"
        text += line + "\n"

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Принять", callback_data=f"accept_{order_id}"),
         InlineKeyboardButton(text="❌ Отклонить", callback_data=f"reject_{order_id}")],
        [InlineKeyboardButton(text="⬅️ Назад к заказам", callback_data="admin_orders")]
    ])
    await callback.message.edit_text(text, reply_markup=kb)

@dp.callback_query(F.data.startswith("accept_"))
async def accept_order(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return
    order_id = int(callback.data.split("_")[1])
    order = orders.get(order_id)
    if not order or order["status"] != "new":
        await callback.answer("Заказ уже обработан ❌", show_alert=True)
        return
    order["status"] = "accepted"
    await callback.message.edit_text(f"Заказ #{order_id} принят ✅")
    await bot.send_message(order["user_id"], f"Ваш заказ #{order_id} принят ✅")

@dp.callback_query(F.data.startswith("reject_"))
async def reject_order(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return
    order_id = int(callback.data.split("_")[1])
    order = orders.get(order_id)
    if not order or order["status"] != "new":
        await callback.answer("Заказ уже обработан ❌", show_alert=True)
        return
    order["status"] = "rejected"
    # освободим слот, если был
    key = f"{order.get('date','')} {order.get('time','')}".strip()
    booked_slots.discard(key)
    await callback.message.edit_text(f"Заказ #{order_id} отклонён ❌")
    await bot.send_message(order["user_id"], f"Ваш заказ #{order_id} отклонён ❌")

# -------------------------------
# Админ-панель (вход)
# -------------------------------
@dp.message(Command("admin"))
async def admin_main(message: types.Message):
    if not is_admin(message.from_user.id):
        await message.answer("❌ У вас нет доступа")
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📦 Управление каталогом", callback_data="admin_catalog")],
        [InlineKeyboardButton(text="🛒 Управление заказами", callback_data="admin_orders")],
        [InlineKeyboardButton(text="➕ Добавить категорию", callback_data="add_category")]
    ])
    await message.answer("⚙️ Админ-панель:", reply_markup=kb)

# -------------------------------
# Управление каталогом (админ)
# -------------------------------
@dp.callback_query(F.data == "admin_catalog")
async def admin_catalog_menu(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    kb = InlineKeyboardBuilder()
    if not catalog:
        kb.button(text="➕ Добавить категорию", callback_data="add_category")
        kb.button(text="⬅️ В админ-панель", callback_data="admin_root")
        kb.adjust(1)
        await callback.message.edit_text("Категорий пока нет. Добавьте первую:", reply_markup=kb.as_markup())
        return

    for i, category in enumerate(catalog):
        kb.button(text=f"📦 {category['name']}", callback_data=f"admin_cat_{i}")
    kb.button(text="➕ Добавить категорию", callback_data="add_category")
    kb.button(text="⬅️ В админ-панель", callback_data="admin_root")
    kb.adjust(1)
    await callback.message.edit_text("Категории:", reply_markup=kb.as_markup())

@dp.callback_query(F.data == "admin_root")
async def admin_root(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📦 Управление каталогом", callback_data="admin_catalog")],
        [InlineKeyboardButton(text="🛒 Управление заказами", callback_data="admin_orders")],
        [InlineKeyboardButton(text="➕ Добавить категорию", callback_data="add_category")]
    ])
    await callback.message.edit_text("⚙️ Админ-панель:", reply_markup=kb)

# ---- Категория
@dp.callback_query(F.data == "add_category")
async def add_category(callback: types.CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return
    await state.set_state(EditProduct.waiting_new_category)
    await callback.message.answer("Введите название новой категории:")

@dp.message(EditProduct.waiting_new_category)
async def save_new_category(message: types.Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await message.answer("Нет доступа")
        return
    title = message.text.strip()
    if not title:
        await message.answer("❌ Пустое название. Введите ещё раз.")
        return
    catalog.append({"name": title, "items": []})
    save_catalog()
    await state.clear()
    await message.answer(f"✅ Категория «{title}» добавлена.")
    await send_admin_catalog_menu(message.chat.id)

@dp.callback_query(F.data.startswith("admin_cat_"))
async def admin_category(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return
    cat_id = int(callback.data.split("_")[2])
    if not (0 <= cat_id < len(catalog)):
        await callback.answer("Категория не найдена", show_alert=True)
        return

    category = catalog[cat_id]
    kb = InlineKeyboardBuilder()
    if category["items"]:
        for idx, item in enumerate(category["items"]):
            kb.button(text=f"{item['name']} — {item['price']}₽", callback_data=f"admin_item_{cat_id}_{idx}")
    else:
        kb.button(text="(товаров нет)", callback_data="noop")
    kb.button(text="➕ Добавить товар", callback_data=f"admin_add_{cat_id}")
    kb.button(text="🗑 Удалить категорию", callback_data=f"del_cat_{cat_id}")
    kb.button(text="⬅️ Назад к категориям", callback_data="admin_catalog")
    kb.adjust(1)
    await callback.message.edit_text(f"Категория: {category['name']}", reply_markup=kb.as_markup())

@dp.callback_query(F.data.startswith("del_cat_"))
async def delete_category(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return
    cat_id = int(callback.data.split("_")[2])
    if 0 <= cat_id < len(catalog):
        name = catalog[cat_id]["name"]
        del catalog[cat_id]
        save_catalog()
        await callback.message.edit_text(f"✅ Категория «{name}» удалена.")
        await send_admin_catalog_menu(callback.message.chat.id)
    else:
        await callback.answer("Категория не найдена", show_alert=True)

# ---- Товар: добавление
@dp.callback_query(F.data.startswith("admin_add_"))
async def admin_add_item(callback: types.CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return
    cat_id = int(callback.data.split("_")[2])
    if cat_id < 0 or cat_id >= len(catalog):
        await callback.answer("Категория не найдена", show_alert=True)
        return
    await state.update_data(mode="add_item", cat_id=cat_id)
    await state.set_state(EditProduct.waiting_name)
    await callback.message.answer("Введите название товара:")

@dp.message(EditProduct.waiting_name)
async def handle_item_name(message: types.Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await message.answer("Нет доступа")
        return
    data = await state.get_data()
    mode = data.get("mode")
    if mode not in ("add_item", "edit_name"):
        await message.answer("Неожиданный шаг. Попробуйте снова /admin")
        await state.clear()
        return

    name = message.text.strip()
    if not name:
        await message.answer("❌ Пустое название. Введите ещё раз.")
        return

    if mode == "add_item":
        await state.update_data(temp_name=name)
        await state.set_state(EditProduct.waiting_price)
        await message.answer("Введите цену (числом):")
    else:
        cat_id = int(data["cat_id"]); idx = int(data["idx"])
        catalog[cat_id]["items"][idx]["name"] = name
        save_catalog()
        await state.clear()
        await message.answer("✅ Название обновлено.")
        await send_item_card(message.chat.id, cat_id, idx)

@dp.message(EditProduct.waiting_price)
async def handle_item_price(message: types.Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await message.answer("Нет доступа")
        return
    data = await state.get_data()
    mode = data.get("mode")
    if mode not in ("add_item", "edit_price"):
        await message.answer("Неожиданный шаг. Попробуйте снова /admin")
        await state.clear()
        return

    try:
        price = int(message.text.strip())
        if price < 0:
            raise ValueError
    except Exception:
        await message.answer("❌ Неверная цена. Введите целое число, например 350.")
        return

    if mode == "add_item":
        await state.update_data(temp_price=price)
        await state.set_state(EditProduct.waiting_options)
        await message.answer("Введите варианты вкусов через запятую (или напишите «нет»):")
    else:
        cat_id = int(data["cat_id"]); idx = int(data["idx"])
        catalog[cat_id]["items"][idx]["price"] = price
        save_catalog()
        await state.clear()
        await message.answer("✅ Цена обновлена.")
        await send_item_card(message.chat.id, cat_id, idx)

@dp.message(EditProduct.waiting_options)
async def handle_item_options(message: types.Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await message.answer("Нет доступа")
        return

    options_text = message.text.strip()
    data = await state.get_data()
    mode = data.get("mode")

    # Режим добавления товара
    if mode == "add_item":
        cat_id = data["cat_id"]
        name = data["temp_name"]
        price = data["temp_price"]

        item = {"name": name, "price": price}
        if options_text.lower() != "нет":
            options = [opt.strip() for opt in options_text.split(",") if opt.strip()]
            if options:
                item["options"] = options

        catalog[cat_id]["items"].append(item)
        save_catalog()
        await state.clear()
        await message.answer(f"✅ Товар «{name}» добавлен за {price}₽.")
        await send_admin_category_menu(message.chat.id, cat_id)
        return

    # Режим редактирования вкусов
    if mode == "edit_options":
        cat_id = int(data["cat_id"])
        idx = int(data["idx"])
        if options_text.lower() == "нет":
            catalog[cat_id]["items"][idx].pop("options", None)
        else:
            options = [opt.strip() for opt in options_text.split(",") if opt.strip()]
            catalog[cat_id]["items"][idx]["options"] = options
        save_catalog()
        await state.clear()
        await message.answer("✅ Вкусы обновлены.")
        await send_item_card(message.chat.id, cat_id, idx)
        return

    # Если сюда попали — сброс
    await state.clear()
    await message.answer("Режим не распознан. Попробуйте снова /admin")

# ---- Товар: карточка + действия
@dp.callback_query(F.data.startswith("admin_item_"))
async def admin_item(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return
    _, _, cat_id, idx = callback.data.split("_")
    await send_item_card(callback.message.chat.id, int(cat_id), int(idx))

@dp.callback_query(F.data.startswith("editname_"))
async def edit_name(callback: types.CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return
    _, cat_id, idx = callback.data.split("_")
    await state.update_data(mode="edit_name", cat_id=int(cat_id), idx=int(idx))
    await state.set_state(EditProduct.waiting_name)
    await callback.message.answer("Введите новое название товара:")

@dp.callback_query(F.data.startswith("editprice_"))
async def edit_price(callback: types.CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return
    _, cat_id, idx = callback.data.split("_")
    await state.update_data(mode="edit_price", cat_id=int(cat_id), idx=int(idx))
    await state.set_state(EditProduct.waiting_price)
    await callback.message.answer("Введите новую цену (числом):")

@dp.callback_query(F.data.startswith("editopts_"))
async def edit_options(callback: types.CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return
    _, cat_id, idx = callback.data.split("_")
    await state.update_data(mode="edit_options", cat_id=int(cat_id), idx=int(idx))
    await state.set_state(EditProduct.waiting_options)
    await callback.message.answer("Введите новые варианты вкусов через запятую (или «нет», чтобы убрать):")

@dp.callback_query(F.data.startswith("del_item_"))
async def delete_item(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return
    _, cat_id, idx = callback.data.split("_")
    cat_id, idx = int(cat_id), int(idx)
    if 0 <= cat_id < len(catalog) and 0 <= idx < len(catalog[cat_id]["items"]):
        name = catalog[cat_id]["items"][idx]["name"]
        del catalog[cat_id]["items"][idx]
        save_catalog()
        await callback.message.edit_text(f"✅ Товар «{name}» удалён.")
        await send_admin_category_menu(callback.message.chat.id, cat_id)
    else:
        await callback.answer("Товар не найден", show_alert=True)

@dp.callback_query(F.data == "noop")
async def noop_handler(callback: types.CallbackQuery):
    await callback.answer("Недоступно", show_alert=True)

# -------------------------------
# Сброс слотов ежедневно
# -------------------------------
async def reset_booked_slots():
    while True:
        now = datetime.now(MSK)
        target = now.replace(hour=0, minute=1, second=0, microsecond=0)
        if now >= target:
            target += timedelta(days=1)
        wait_seconds = (target - now).total_seconds()
        await asyncio.sleep(wait_seconds)
        booked_slots.clear()
        logging.info("✅ Слоты сброшены (новый день)")

# -------------------------------
# Запуск бота
# -------------------------------
async def main():
    asyncio.create_task(reset_booked_slots())
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())


