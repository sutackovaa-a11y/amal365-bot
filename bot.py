import os
import asyncio
import logging
from datetime import datetime, timedelta, date
import zoneinfo
import aiohttp
from aiohttp import web

from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart, Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage

import database as db

# Настройка журнала работы бота
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

# Берем токен бота из настроек сервера
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
if not BOT_TOKEN:
    raise RuntimeError("Не задана переменная окружения BOT_TOKEN!")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

# Память отправленных уведомлений, чтобы бот не повторялся
SENT_CACHE = set()

# Память расписания намазов на сегодня
PRAYER_TIMES_CACHE = {}

# Порядок всех 6 молитв за день
PRAYER_ORDER = ["tahajjud", "fajr", "dhuhr", "asr", "maghrib", "isha"]

# Названия намазов на русском
PRAYER_NAMES = {
    "tahajjud": "Тахаджуд",
    "fajr": "Фаджр",
    "dhuhr": "Зухр",
    "asr": "Аср",
    "maghrib": "Магриб",
    "isha": "Иша",
}

# Готовые координаты популярных городов
PRESET_CITIES = {
    "Якутск": {"lat": 62.0355, "lon": 129.6755, "tz": "Asia/Yakutsk"},
    "Нерюнгри": {"lat": 56.6581, "lon": 124.7250, "tz": "Asia/Yakutsk"},
    "Мирный": {"lat": 62.5353, "lon": 113.9611, "tz": "Asia/Yakutsk"},
    "Алдан": {"lat": 58.6094, "lon": 125.3889, "tz": "Asia/Yakutsk"},
    "Москва": {"lat": 55.7558, "lon": 37.6173, "tz": "Europe/Moscow"},
    "Казань": {"lat": 55.7961, "lon": 49.1064, "tz": "Europe/Moscow"},
    "Уфа": {"lat": 54.7388, "lon": 55.9721, "tz": "Asia/Yekaterinburg"},
    "Грозный": {"lat": 43.3178, "lon": 45.6981, "tz": "Europe/Moscow"},
    "Махачкала": {"lat": 42.9849, "lon": 47.5047, "tz": "Europe/Moscow"},
}

# Состояние ожидания ввода названия города
class CityState(StatesGroup):
    waiting_for_city_name = State()

# Подписи тем для напоминаний за 5 минут
THEME_LABELS = [
    "📖 Хадис",
    "🕌 Аят из Корана",
    "🌿 История пророка",
    "✨ История сподвижника",
    "📖 Хадис",
    "🕌 Аят из Корана",
]

# Тексты за 5 минут до каждого намаза
PRE_PRAYER_LIBRARY = {
    "tahajjud": [
        "Посланник Аллаха ﷺ сказал: «Лучший намаз после обязательного — это ночной намаз» (Муслим). До времени Тахаджуд осталось 5 минут — самое благодатное время для искреннего дуа.",
        "Всевышний сказал в Коране: «И бодрствуй часть ночи, читая Коран в качестве дополнительного поклонения для себя — быть может, Господь твой возведёт тебя на место достохвальное» (сура Аль-Исра, 79). Через 5 минут наступит время Тахаджуд.",
        "Пророк Дауд (мир ему) проводил лучшую часть ночи в молитве и поминании Всевышнего, обретая в этом спокойствие сердца. Через 5 минут наступит время ночного намаза Тахаджуд.",
        "Сподвижники говорили о Биляле ибн Рабахе (да будет доволен им Аллах), что он никогда не оставлял ночное стояние в молитве перед рассветом. До времени Тахаджуд осталось 5 минут.",
        "Пророк ﷺ сообщил, что в последнюю треть ночи Господь отвечает на мольбы просящих и прощает кающихся (аль-Бухари). Через 5 минут наступит время Тахаджуд.",
        "В суре Аз-Зарият (аяты 17–18) Всевышний хвалит верующих: «Они спали лишь малую часть ночи, а перед рассветом просили прощения». До времени Тахаджуд осталось 5 минут.",
    ],
    "fajr": [
        "Посланник Аллаха ﷺ сказал: «Два ракаата утреннего намаза Фаджр лучше этого мира и всего, что в нём есть» (Муслим). Через 5 минут наступит время Фаджр.",
        "Всевышний сказал в Коране: «Совершай намаз при склонении солнца до наступления ночного мрака и читай Коран на рассвете. Воистину, на рассвете Коран читают при свидетелях» (сура Аль-Исра, 78). До Фаджр осталось 5 минут.",
        "Пророк Юсуф (мир ему) встречал каждое утро с упованием на Всевышнего даже в самые трудные дни испытаний. Через 5 минут наступит время утреннего намаза Фаджр.",
        "Умар ибн аль-Хаттаб (да будет доволен им Аллах) особенно оберегал утренний намаз и говорил, что в нём заключается свет всего дня. До Фаджр осталось 5 минут.",
        "Пророк ﷺ сказал: «Кто совершит утренний намаз, тот находится под защитой Аллаха» (Муслим). Через 5 минут наступит время Фаджр.",
        "Всевышний поклялся в Коране: «Клянусь зарёй и десятью ночами!» (сура Аль-Фаджр, 1–2). До утреннего намаза Фаджр осталось 5 минут.",
    ],
    "dhuhr": [
        "Посланник Аллаха ﷺ сказал: «В полдень открываются врата небес, и я люблю, чтобы в этот час возносилось моё благое дело» (ат-Тирмизи). До намаза Зухр осталось 5 минут.",
        "Всевышний повелел в Коране: «Оберегайте намазы, и особенно средний намаз, и стойте перед Аллахом смиренно» (сура Аль-Бакара, 238). Через 5 минут наступит время Зухр.",
        "Пророк Ибрахим (мир ему) посреди дневных забот всегда останавливался, чтобы обратиться к Господу миров с благодарностью. До намаза Зухр осталось 5 минут.",
        "Абдуллах ибн Масуд (да будет доволен им Аллах) отмечал, что своевременный полуденный намаз возвращает сердцу ясность посреди суеты дня. Через 5 минут наступит время Зухр.",
        "Пророк ﷺ советовал совершать полуденный намаз, когда спадает сильный зной, напоминая, что молитва охлаждает тревоги сердца (аль-Бухари). До Зухр осталось 5 минут.",
        "В суре Ар-Рум (аяты 17–18) сказано: «Славьте же Аллаха, когда для вас наступает вечер и когда наступает утро! Ему хвала на небесах и на земле, и после полудня, и в полдень». Через 5 минут наступит время Зухр.",
    ],
    "asr": [
        "Посланник Аллаха ﷺ сказал: «Кто совершит два прохладных намаза — Фаджр и Аср, тот войдёт в Рай» (аль-Бухари, Муслим). До намаза Аср осталось 5 минут.",
        "Всевышний сказал в Коране: «Клянусь предвечерним временем! Воистину, каждый человек в убытке, кроме тех, которые уверовали и совершали праведные деяния» (сура Аль-Аср, 1–3). Через 5 минут наступит время Аср.",
        "Пророк Сулейман (мир ему) однажды так увлёкся осмотром коней, что едва не упустил послеполуденное время поминания Аллаха, после чего сразу вернулся к поклонению (сура Сад, 31–33). До Аср осталось 5 минут.",
        "Абу Бакр ас-Сиддик (да будет доволен им Аллах) всегда завершал торговые дела заранее перед послеполуденным намазом, чтобы встретить его со спокойным сердцем. Через 5 минут наступит время Аср.",
        "Пророк ﷺ сказал: «Ангелы ночи и ангелы дня сменяют друг друга во время намаза Фаджр и намаза Аср» (аль-Бухари). До намаза Аср осталось 5 минут.",
        "В суре Та Ха (аят 130) Всевышний напоминает: «Прославляй хвалой Господа твоего перед восходом солнца и перед его закатом». Через 5 минут наступит время Аср.",
    ],
    "maghrib": [
        "Посланник Аллаха ﷺ сказал: «Моя община не перестанет пребывать на правильном пути, пока не будет откладывать намаз Магриб до появления звёзд» (Абу Дауд). До намаза Магриб осталось 5 минут.",
        "Всевышний сказал в Коране: «И совершай намаз в начале и в конце дня и в некоторые часы ночи. Воистину, добрые деяния удаляют злодеяния» (сура Худ, 114). Через 5 минут наступит время Магриб.",
        "Пророк Муса (мир ему) на закате дня обратился к Господу с мольбой о благом уделе и поддержке, и Всевышний даровал ему пристанище и покой (сура Аль-Касас, 24). До Магриб осталось 5 минут.",
        "Анас ибн Малик (да будет доволен им Аллах) рассказывал, что сподвижники спешили к намазу Магриб сразу с заходом солнца, не откладывая его ни на минуту. Через 5 минут наступит время Магриб.",
        "Пророк ﷺ учил при наступлении вечера благодарить Всевышнего за прожитый день и просить блага наступающей ночи (Муслим). До намаза Магриб осталось 5 минут.",
        "В суре Каф (аят 39) сказано: «Терпи же то, что они говорят, и прославляй хвалой Господа твоего перед восходом солнца и перед закатом». Через 5 минут наступит время Магриб.",
    ],
    "isha": [
        "Посланник Аллаха ﷺ сказал: «Если бы люди знали, какая награда заключена в намазах Иша и Фаджр, они приходили бы на них, даже если бы им пришлось ползти» (аль-Бухари, Муслим). До намаза Иша осталось 5 минут.",
        "Всевышний сказал в Коране: «Воистину, молитва в ночные часы тяжелее и яснее по изложению» (сура Аль-Муззаммиль, 6). Через 5 минут наступит время ночного намаза Иша.",
        "Пророк Юнус (мир ему) в глубокой темноте ночи воззвал к Всевышнему со словами покаяния, и Господь ответил на его мольбу и спас его (сура Аль-Анбия, 87–88). До Иша осталось 5 минут.",
        "Усман ибн Аффан (да будет доволен им Аллах) говорил, что совершённый вовремя ночной намаз Иша приравнивается по награде к половине ночи, проведённой в поклонении. Через 5 минут наступит время Иша.",
        "Пророк ﷺ сказал: «Тот, кто совершил ночной намаз Иша в джамаате, подобен тому, кто провёл половину ночи в молитве» (Муслим). До намаза Иша осталось 5 минут.",
        "В суре Аль-Иншикак (аяты 16–18) Всевышний клянётся вечерней зарёй и ночью, напоминая о приближении встречи с Ним. Через 5 минут наступит время ночного намаза Иша.",
    ],
}

# Тексты напоминания через 20 минут после намаза (нейтральные, для братьев и сестер)
REMINDER_20M_TEXTS = {
    "tahajjud": "🌙 Прошло 20 минут с наступления времени Тахаджуд. Если вы уже совершили ночную молитву, отметьте это кнопкой ниже — или уделите сейчас пару спокойных минут обращению к Всевышнему.",
    "fajr": "🌅 Прошло 20 минут с наступления времени намаза Фаджр. Если вы уже совершили утренний намаз, нажмите кнопку ниже — а если ещё нет, сейчас самое благодатное время встать на молитву.",
    "dhuhr": "☀️ Прошло 20 минут с наступления времени намаза Зухр. Если вы уже выполнили полуденный намаз, отметьте это кнопкой ниже — или сделайте небольшую паузу среди дневных дел ради молитвы.",
    "asr": "🌤 Прошло 20 минут с наступления времени намаза Аср. Если вы уже совершили послеполуденный намаз, нажмите кнопку ниже — или найдите несколько минут для молитвы до заката.",
    "maghrib": "🌇 Прошло 20 минут с наступления времени намаза Магриб. Время вечернего намаза недолгое: если вы уже помолились, отметьте это ниже — а если ещё нет, поспешите совершить Магриб.",
    "isha": "🌌 Прошло 20 минут с наступления времени намаза Иша. Если вы уже совершили ночной намаз, отметьте это кнопкой ниже — чтобы завершить день со спокойным сердцем.",
}

# текст уведомления за 5 минут до намаза
def get_pre_prayer_message(prayer_key: str, local_date: date) -> str:
    day_index = local_date.toordinal() % 30
    prayer_idx = PRAYER_ORDER.index(prayer_key)
    pool = PRE_PRAYER_LIBRARY[prayer_key]
    text_body = pool[(day_index + prayer_idx) % len(pool)]
    theme_label = THEME_LABELS[(day_index + prayer_idx) % len(THEME_LABELS)]
    return f"⏳ <b>Через 5 минут — {PRAYER_NAMES[prayer_key]}</b>\n<i>{theme_label}</i>\n\n{text_body}"

# Считаем время Тахаджуд (последняя треть ночи между Магриб и Фаджр)
def calculate_tahajjud_time(maghrib_hhmm: str, fajr_hhmm: str) -> str:
    base_day = datetime(2026, 1, 1)
    m_h, m_m = map(int, maghrib_hhmm.split(":"))
    f_h, f_m = map(int, fajr_hhmm.split(":"))

    maghrib_dt = base_day.replace(hour=m_h, minute=m_m)
    fajr_dt = base_day.replace(hour=f_h, minute=f_m)
    if fajr_dt <= maghrib_dt:
        fajr_dt += timedelta(days=1)

    night_duration = fajr_dt - maghrib_dt
    last_third_start = fajr_dt - (night_duration / 3)
    return last_third_start.strftime("%H:%M")

# Получаем расписание намазов на нужную дату
async def get_prayer_times(city: str, lat: float, lon: float, tz_name: str, target_date: date) -> dict:
    date_str = target_date.strftime("%Y-%m-%d")
    cache_key = (city, round(lat, 4), round(lon, 4), tz_name, date_str)
    if cache_key in PRAYER_TIMES_CACHE:
        return PRAYER_TIMES_CACHE[cache_key]

        api_date = target_date.strftime("%d-%m-%Y")
    domain = "api.aladhan" + ".com"
    url = (
        f"https://{domain}/v1/timings/{api_date}"
        f"?latitude={lat}&longitude={lon}&method=14&school=1&timezonestring={tz_name}"
    )
    
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=15) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    timings = data["data"]["timings"]

                    def clean_hhmm(raw: str) -> str:
                        parts = raw.split(" ")
                        return parts[0][:5]

                    fajr_str = clean_hhmm(timings["Fajr"])
                    dhuhr_str = clean_hhmm(timings["Dhuhr"])
                    asr_str = clean_hhmm(timings["Asr"])
                    maghrib_str = clean_hhmm(timings["Maghrib"])
                    isha_str = clean_hhmm(timings["Isha"])
                    tahajjud_str = calculate_tahajjud_time(maghrib_str, fajr_str)

                    result = {
                        "tahajjud": tahajjud_str,
                        "fajr": fajr_str,
                        "dhuhr": dhuhr_str,
                        "asr": asr_str,
                        "maghrib": maghrib_str,
                        "isha": isha_str,
                    }
                    PRAYER_TIMES_CACHE[cache_key] = result
                    return result
    except Exception as e:
        logger.error(f"Ошибка загрузки расписания для {city}: {e}")

    # Запасное расписание, если сервер временно недоступен
    return {
        "tahajjud": "03:30",
        "fajr": "05:10",
        "dhuhr": "12:30",
        "asr": "15:15",
        "maghrib": "17:45",
        "isha": "19:30",
    }

# Ищем координаты и часовой пояс города по его названию
async def search_city_coordinates(city_name: str):
    clean_name = city_name.strip()
    for preset_name, info in PRESET_CITIES.items():
        if preset_name.lower() == clean_name.lower():
            return preset_name, info["lat"], info["lon"], info["tz"]

    geo_base = "https" + "://nominatim.openstreetmap.org/search"
    geo_url = f"{geo_base}?q={clean_name}&format=json&limit=1&accept-language=ru"
    headers = {"User-Agent": "NamazCareTelegramBot/1.0"}

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(geo_url, headers=headers, timeout=15) as resp:
                if resp.status == 200:
                    places = await resp.json()
                    if places:
                        first_place = places[0]
                        lat = float(first_place["lat"])
                        lon = float(first_place["lon"])
                        raw_display = first_place.get("display_name", clean_name)
                        display_name = raw_display.split(",")[0].strip()

                        tz_name = "Europe/Moscow"
                        tz_base = "https" + "://timeapi.io/api/TimeZone/coordinate"
                        tz_url = f"{tz_base}?latitude={lat}&longitude={lon}"
                        async with session.get(tz_url, timeout=10) as tz_resp:
                            if tz_resp.status == 200:
                                tz_data = await tz_resp.json()
                                if tz_data.get("timeZone"):
                                    tz_name = tz_data["timeZone"]

                        return display_name, lat, lon, tz_name
    except Exception as e:
        logger.error(f"Ошибка поиска города '{city_name}': {e}")

    return None

# Удаляем старое меню и отправляем новое сообщение вниз чата
async def send_fresh_message(chat_id: int, text: str, reply_markup=None, old_message: types.Message = None):
    if old_message:
        try:
            await old_message.delete()
        except Exception:
            pass
    return await bot.send_message(
        chat_id=chat_id,
        text=text,
        parse_mode="HTML",
        reply_markup=reply_markup,
    )

# Кнопки главного меню
def get_main_menu_keyboard(user: dict) -> InlineKeyboardMarkup:
    notif_text = "🔔 Уведомления: ВКЛ" if user["notifications_enabled"] else "🔕 Уведомления: ВЫКЛ"
    pause_text = "🌸 Деликатная пауза (активна)" if user["delicate_pause"] else "🌸 Деликатная пауза"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🕌 Расписание на сегодня", callback_data="menu_schedule")],
        [InlineKeyboardButton(text="📊 Трекер и календарь", callback_data="menu_tracker")],
        [
            InlineKeyboardButton(text=f"🏙 Город: {user['city']}", callback_data="menu_city"),
            InlineKeyboardButton(text=notif_text, callback_data="toggle_notif"),
        ],
        [InlineKeyboardButton(text=pause_text, callback_data="menu_pause")],
    ])

# Кнопка отметки намаза под уведомлением
def get_prayer_action_keyboard(prayer_date: str, prayer_key: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="🤍 АльхамдулилЛях, выполнил(а)",
                callback_data=f"done:{prayer_date}:{prayer_key}",
            )
        ]
    ])

# Команда /start
@dp.message(CommandStart())
async def cmd_start(message: types.Message, state: FSMContext):
    await state.clear()
    db.ensure_user(message.from_user.id, message.from_user.username, message.from_user.full_name)
    user = db.get_user(message.from_user.id)

    welcome_text = (
        f"Ассаляму алейкум ва рахматуллахи ва баракатух! 🌙\n\n"
        f"Добро пожаловать в ваш бережный помощник по намазу.\n"
        f"📍 Текущий город: <b>{user['city']}</b>\n"
        f"🔥 Серия дней подряд: <b>{user['streak_days']}</b>\n\n"
        f"Бот заранее напомнит о каждом из 6 намазов (включая Тахаджуд), "
        f"поможет отмечать выполненные молитвы и вести личный календарь."
    )
    await send_fresh_message(message.chat.id, welcome_text, get_main_menu_keyboard(user))

# Команда /menu
@dp.message(Command("menu"))
async def cmd_menu(message: types.Message, state: FSMContext):
    await state.clear()
    db.ensure_user(message.from_user.id, message.from_user.username, message.from_user.full_name)
    user = db.get_user(message.from_user.id)
    await send_fresh_message(message.chat.id, "Выберите нужный раздел меню:", get_main_menu_keyboard(user))

# Возврат в главное меню
@dp.callback_query(F.data == "back_to_current_mode")
async def cb_back_to_menu(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    user = db.get_user(callback.from_user.id)
    text = (
        f"Главное меню 🌙\n"
        f"📍 Город: <b>{user['city']}</b> | 🔥 Серия: <b>{user['streak_days']} дн.</b>"
    )
    await send_fresh_message(callback.message.chat.id, text, get_main_menu_keyboard(user), callback.message)

# Расписание намазов на сегодня
@dp.callback_query(F.data == "menu_schedule")
async def cb_schedule(callback: types.CallbackQuery):
    await callback.answer()
    user = db.get_user(callback.from_user.id)
    tz = zoneinfo.ZoneInfo(user["timezone"])
    now_local = datetime.now(tz)
    today_date = now_local.date()
    today_str = today_date.strftime("%Y-%m-%d")

    times = await get_prayer_times(user["city"], user["lat"], user["lon"], user["timezone"], today_date)
    completed = set(db.get_completed_prayers_for_date(user["user_id"], today_str))

    lines = [
        f"🕌 <b>Расписание намазов на {today_date.strftime('%d.%m.%Y')}</b>",
        f"📍 Город: <b>{user['city']}</b>\n",
    ]
    buttons = []

    for key in PRAYER_ORDER:
        mark = "✅" if key in completed else "▫️"
        lines.append(f"{mark} <b>{PRAYER_NAMES[key]}</b> — {times[key]}")
        if key not in completed:
            buttons.append([
                InlineKeyboardButton(
                    text=f"🤍 АльхамдулилЛях, выполнил(а) ({PRAYER_NAMES[key]})",
                    callback_data=f"done:{today_str}:{key}",
                )
            ])

    buttons.append([InlineKeyboardButton(text="⬅️ В главное меню", callback_data="back_to_current_mode")])
    kb = InlineKeyboardMarkup(inline_keyboard=buttons)
    await send_fresh_message(callback.message.chat.id, "\n".join(lines), kb, callback.message)

# Нажатие на кнопку отметки намаза
@dp.callback_query(F.data.startswith("done:"))
async def cb_mark_prayer_done(callback: types.CallbackQuery):
    parts = callback.data.split(":")
    prayer_date = parts[1]
    prayer_key = parts[2]
    user_id = callback.from_user.id
    db.ensure_user(user_id, callback.from_user.username, callback.from_user.full_name)

    newly_marked = db.mark_prayer_completed(user_id, prayer_date, prayer_key)
    user = db.get_user(user_id)
    prayer_title = PRAYER_NAMES.get(prayer_key, prayer_key)

    if newly_marked:
        await callback.answer("АльхамдулилЛях! Отметка сохранена 🤍")
    else:
        await callback.answer("Этот намаз уже отмечен сегодня 🤍")

    text = (
        f"🤍 <b>АльхамдулилЛях! Намаз {prayer_title} ({prayer_date}) отмечен.</b>\n\n"
        f"Пусть Всевышний примет ваше поклонение и наполнит сердце спокойствием.\n"
        f"🔥 Текущая серия: <b>{user['streak_days']} дн.</b> (лучшая: <b>{user['best_streak']} дн.</b>)"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🕌 Посмотреть расписание на сегодня", callback_data="menu_schedule")],
        [InlineKeyboardButton(text="⬅️ В главное меню", callback_data="back_to_current_mode")],
    ])
    await send_fresh_message(callback.message.chat.id, text, kb, callback.message)

# Трекер и календарь за месяц
@dp.callback_query(F.data == "menu_tracker")
async def cb_tracker(callback: types.CallbackQuery):
    await callback.answer()
    user = db.get_user(callback.from_user.id)
    tz = zoneinfo.ZoneInfo(user["timezone"])
    now_local = datetime.now(tz)
    ym = now_local.strftime("%Y-%m")
    stats = db.get_monthly_stats(user["user_id"], ym)

    total_prayers_month = sum(stats.values())
    perfect_days = sum(1 for cnt in stats.values() if cnt >= 5)

    year, month = now_local.year, now_local.month
    first_day = date(year, month, 1)
    if month == 12:
        next_month = date(year + 1, 1, 1)
    else:
        next_month = date(year, month + 1, 1)
    days_in_month = (next_month - first_day).days

    cal_cells = []
    for d in range(1, days_in_month + 1):
        d_str = f"{ym}-{d:02d}"
        cnt = stats.get(d_str, 0)
        if cnt >= 5:
            cal_cells.append(f"🟩{d:02d}")
        elif cnt > 0:
            cal_cells.append(f"🟨{d:02d}")
        else:
            cal_cells.append(f"⬜️{d:02d}")

    rows = [" ".join(cal_cells[i:i + 7]) for i in range(0, len(cal_cells), 7)]
    calendar_block = "\n".join(rows)

    text = (
        f"📊 <b>Трекер и календарь за {now_local.strftime('%m.%Y')}</b>\n\n"
        f"🔥 Текущая серия: <b>{user['streak_days']} дн.</b>\n"
        f"🏆 Лучшая серия: <b>{user['best_streak']} дн.</b>\n"
        f"🕌 Выполнено молитв за месяц: <b>{total_prayers_month}</b>\n"
        f"✨ Дней со всеми 5 обязательными намазами: <b>{perfect_days}</b>\n\n"
        f"{calendar_block}\n\n"
        f"🟩 — все 5 намазов  |  🟨 — часть намазов  |  ⬜️ — нет отметок"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ В главное меню", callback_data="back_to_current_mode")]
    ])
    await send_fresh_message(callback.message.chat.id, text, kb, callback.message)

# Включение и выключение уведомлений
@dp.callback_query(F.data == "toggle_notif")
async def cb_toggle_notif(callback: types.CallbackQuery):
    new_val = db.toggle_notifications(callback.from_user.id)
    user = db.get_user(callback.from_user.id)
    status = "включены 🔔" if new_val == 1 else "выключены 🔕"
    await callback.answer(f"Уведомления {status}")
    await send_fresh_message(
        callback.message.chat.id,
        f"Настройки обновлены: уведомления о намазах <b>{status}</b>.",
        get_main_menu_keyboard(user),
        callback.message,
    )

# Меню выбора города
@dp.callback_query(F.data == "menu_city")
async def cb_city_menu(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.set_state(CityState.waiting_for_city_name)

    preset_buttons = []
    city_names = list(PRESET_CITIES.keys())
    for i in range(0, len(city_names), 3):
        row = [
            InlineKeyboardButton(text=c, callback_data=f"set_city:{c}")
            for c in city_names[i:i + 3]
        ]
        preset_buttons.append(row)
    preset_buttons.append([InlineKeyboardButton(text="⬅️ В главное меню", callback_data="back_to_current_mode")])

    text = (
        "🏙 <b>Выбор города</b>\n\n"
        "Выберите город из списка ниже или просто напишите название любого населённого пункта в чат "
        "(например: <i>Якутск</i>, <i>Нерюнгри</i>, <i>Алматы</i>, <i>Стамбул</i>):"
    )
    await send_fresh_message(
        callback.message.chat.id,
        text,
        InlineKeyboardMarkup(inline_keyboard=preset_buttons),
        callback.message,
    )

# Выбор города из готовых кнопок
@dp.callback_query(F.data.startswith("set_city:"))
async def cb_set_preset_city(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    city_name = callback.data.split(":", 1)[1]
    info = PRESET_CITIES[city_name]
    db.update_user_city(callback.from_user.id, city_name, info["lat"], info["lon"], info["tz"])
    user = db.get_user(callback.from_user.id)
    await callback.answer(f"Город изменён на {city_name}")
    await send_fresh_message(
        callback.message.chat.id,
        f"✅ Город успешно обновлён: <b>{city_name}</b> (часовой пояс: {info['tz']}).",
        get_main_menu_keyboard(user),
        callback.message,
    )

# Ввод своего города текстом
@dp.message(CityState.waiting_for_city_name)
async def msg_custom_city(message: types.Message, state: FSMContext):
    found = await search_city_coordinates(message.text)
    if not found:
        await send_fresh_message(
            message.chat.id,
            "Не удалось найти такой город. Проверьте написание и попробуйте ещё раз:",
        )
        return

    city_name, lat, lon, tz_name = found
    db.update_user_city(message.from_user.id, city_name, lat, lon, tz_name)
    await state.clear()
    user = db.get_user(message.from_user.id)
    await send_fresh_message(
        message.chat.id,
        f"✅ Город установлен: <b>{city_name}</b> (часовой пояс: {tz_name}).",
        get_main_menu_keyboard(user),
    )

# Раздел «Деликатная пауза» (для сестер)
@dp.callback_query(F.data == "menu_pause")
async def cb_delicate_pause(callback: types.CallbackQuery):
    await callback.answer()
    user = db.get_user(callback.from_user.id)

    if user["delicate_pause"] == 1:
        text = (
            "🌸 <b>Деликатная пауза сейчас включена</b>\n\n"
            "Дорогая сестра, в эти дни напоминания о намазах приостановлены, "
            "а твоя серия дней бережно сохраняется.\n\n"
            "Когда будешь готова вернуться к обычному расписанию, нажми кнопку ниже:"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🤍 Завершить деликатную паузу", callback_data="pause_off")],
            [InlineKeyboardButton(text="⬅️ В главное меню", callback_data="back_to_current_mode")],
        ])
    else:
        text = (
            "🌸 <b>Деликатная пауза</b>\n\n"
            "Этот режим создан специально для сестёр на период, когда намаз временно не совершается.\n"
            "На время паузы бот мягко отключит уведомления о молитвах, чтобы не беспокоить тебя.\n\n"
            "Включить деликатную паузу?"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🌸 Включить деликатную паузу", callback_data="pause_on")],
            [InlineKeyboardButton(text="⬅️ В главное меню", callback_data="back_to_current_mode")],
        ])

    await send_fresh_message(callback.message.chat.id, text, kb, callback.message)

# Включить деликатную паузу
@dp.callback_query(F.data == "pause_on")
async def cb_pause_on(callback: types.CallbackQuery):
    db.set_delicate_pause(callback.from_user.id, True)
    user = db.get_user(callback.from_user.id)
    await callback.answer("Деликатная пауза включена")
    text = (
        "🌸 <b>Деликатная пауза включена.</b>\n\n"
        "Береги себя, сестра. Уведомления о намазах поставлены на паузу до твоего возвращения."
    )
    await send_fresh_message(callback.message.chat.id, text, get_main_menu_keyboard(user), callback.message)

# Выключить деликатную паузу
@dp.callback_query(F.data == "pause_off")
async def cb_pause_off(callback: types.CallbackQuery):
    db.set_delicate_pause(callback.from_user.id, False)
    user = db.get_user(callback.from_user.id)
    await callback.answer("С возвращением!")
    text = (
        "🤍 <b>С возвращением, сестра!</b>\n\n"
        "Деликатная пауза завершена, уведомления о намазах снова активны."
    )
    await send_fresh_message(callback.message.chat.id, text, get_main_menu_keyboard(user), callback.message)

# Отправка уведомления один раз без дублей
async def try_send_once(user_id: int, date_str: str, prayer_key: str, stage: str, text: str, kb=None):
    cache_id = (user_id, date_str, prayer_key, stage)
    if cache_id in SENT_CACHE:
        return
    if db.was_notification_sent(user_id, date_str, prayer_key, stage):
        SENT_CACHE.add(cache_id)
        return

    try:
        await bot.send_message(
            chat_id=user_id,
            text=text,
            parse_mode="HTML",
            reply_markup=kb,
        )
        SENT_CACHE.add(cache_id)
        db.log_notification_sent(user_id, date_str, prayer_key, stage)
    except Exception as e:
        logger.warning(f"Не удалось отправить сообщение пользователю {user_id}: {e}")

# Фоновая проверка времени каждые 20 секунд
async def scheduler_loop():
    while True:
        try:
            users = db.get_all_active_users()
            for user in users:
                if user.get("delicate_pause") == 1:
                    continue

                tz = zoneinfo.ZoneInfo(user["timezone"])
                now_local = datetime.now(tz)
                today_date = now_local.date()
                today_str = today_date.strftime("%Y-%m-%d")
                now_hhmm = now_local.strftime("%H:%M")

                times = await get_prayer_times(
                    user["city"], user["lat"], user["lon"], user["timezone"], today_date
                )

                for prayer_key in PRAYER_ORDER:
                    p_hhmm = times[prayer_key]
                    p_h, p_m = map(int, p_hhmm.split(":"))
                    prayer_dt = now_local.replace(hour=p_h, minute=p_m, second=0, microsecond=0)

                    pre5_hhmm = (prayer_dt - timedelta(minutes=5)).strftime("%H:%M")
                    after20_hhmm = (prayer_dt + timedelta(minutes=20)).strftime("%H:%M")

                    # За 5 минут до намаза
                    if now_hhmm == pre5_hhmm:
                        msg_text = get_pre_prayer_message(prayer_key, today_date)
                        await try_send_once(user["user_id"], today_str, prayer_key, "pre5", msg_text)

                    # В точное время намаза
                    elif now_hhmm == p_hhmm:
                        msg_text = (
                            f"🕌 <b>Наступило время намаза {PRAYER_NAMES[prayer_key]}</b> ({p_hhmm})\n\n"
                            f"Пусть Всевышний примет ваш намаз и дарует баракят в каждом деле."
                        )
                        kb = get_prayer_action_keyboard(today_str, prayer_key)
                        await try_send_once(user["user_id"], today_str, prayer_key, "exact", msg_text, kb)

                    # Через 20 минут, если кнопка отметки не нажата
                    elif now_hhmm == after20_hhmm:
                        if not db.is_prayer_completed(user["user_id"], today_str, prayer_key):
                            msg_text = REMINDER_20M_TEXTS[prayer_key]
                            kb = get_prayer_action_keyboard(today_str, prayer_key)
                            await try_send_once(user["user_id"], today_str, prayer_key, "after20", msg_text, kb)

        except Exception as e:
            logger.error(f"Ошибка в планировщике: {e}")

        await asyncio.sleep(20)


# Простой веб-сервер для Render, чтобы сервис не засыпал
async def health_check(request):
    return web.Response(text="Namaz Bot is running!")


async def start_web_server():
    port = int(os.getenv("PORT", 10000))
    app = web.Application()
    app.router.add_get("/", health_check)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    logger.info(f"Веб-сервер запущен на порту {port}")


# Главная функция запуска бота
async def main():
    db.init_db()
    await start_web_server()
    asyncio.create_task(scheduler_loop())
    logger.info("Бот запущен и готов к работе.")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
