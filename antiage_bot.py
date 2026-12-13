# -*- coding: utf-8 -*-
"""AntiAge Cosmetics бот (@AntiAgeCosmetics_Bot) — квіз-підбір догляду, перенесений із SendPulse.
Тільки stdlib. ENV: BOT_TOKEN, ADMIN_IDS, ADMIN_KEY, PEER_ADMIN (URL кабінету Mamulya), DB, PORT
"""
import json, os, sqlite3, threading, time, urllib.request, urllib.error
os.environ["TZ"] = "Europe/Kyiv"
try: time.tzset()
except Exception: pass
from http.server import BaseHTTPRequestHandler, HTTPServer

TOKEN = os.environ["BOT_TOKEN"]
API = f"https://api.telegram.org/bot{TOKEN}/"
ADMINS = {int(x) for x in os.environ.get("ADMIN_IDS", "").split(",") if x}
DB = sqlite3.connect(os.environ.get("DB", "antiage.db"), check_same_thread=False)
DB.executescript("""
create table if not exists users(chat_id integer primary key, src text default '', cat text default '', concern text default '', priority text default '', created real);
create table if not exists sent(chat_id int, key text, ts real, primary key(chat_id,key));
create table if not exists posts(id integer primary key autoincrement, ts real, text text);
create table if not exists orders(order_id text primary key, chat_id int, phone text, amount real, ts real, status int, replenish real);
create table if not exists gifts(chat_id int primary key, gift text, ts real);
create table if not exists msgs(id integer primary key autoincrement, chat_id int, dir text, text text, ts real);
create table if not exists shelf(id integer primary key autoincrement, chat_id int, order_id text, product text, category text, days int, opened real default 0, remind real default 0, reminded int default 0, ts real);
create table if not exists noreply(order_id text primary key, ts real);
create table if not exists recovered(order_id text primary key, ts real, amount real);
""")
if "phone" not in [r[1] for r in DB.execute("pragma table_info(users)")]:
    DB.execute("alter table users add column phone text default ''"); DB.commit()
if "blocked" not in [r[1] for r in DB.execute("pragma table_info(users)")]:
    DB.execute("alter table users add column blocked int default 0"); DB.commit()
DAY = 86400
SITE = "https://antiagecosmetics.com.ua"
SD_KEY = os.environ.get("SALESDRIVE_KEY", "")
REPLENISH_DAYS = 50  # крем/сироватка ~1,5-2 міс — нагадування про поповнення
SHELF_KW = [("сироватк", 45), ("ампул", 30), ("маск", 90), ("скраб", 120), ("пілінг", 90), ("вмива", 90), ("пінк", 90), ("міцеляр", 60), ("гель для душу", 30), ("тонік", 60), ("тонер", 60), ("крем", 60), ("spf", 60), ("сонцезахис", 60), ("олі", 90), ("шампун", 60), ("кондиціонер", 75), ("бальзам", 75), ("інтим", 60)]
SHELF_LEAD = 10  # нагадати за N днів до кінця; # ponytail: груба евристика терміну по назві, уточнимо по обʼєму товару пізніше
def shelf_days(name):
    n = (name or "").lower()
    for kw, dd in SHELF_KW:
        if kw in n: return kw, dd
    return "", REPLENISH_DAYS
def short_prod(name):
    name = (name or "").strip()
    return name if len(name) <= 44 else name[:43] + "…"
LVL = [(25000, 10, "Діамант"), (15000, 7, "VIP"), (9000, 5, "Смарт"), (4500, 3, "Базовий")]

def norm_phone(p):
    d = "".join(c for c in str(p) if c.isdigit())
    return "380" + d[-9:] if len(d) >= 9 else d

def sd_order(order_id):
    if not SD_KEY: return None
    try:
        req = urllib.request.Request(f"https://aleyana.salesdrive.me/api/order/list/?filter[id][from]={order_id}&filter[id][to]={order_id}", headers={"Form-Api-Key": SD_KEY})
        data = json.load(urllib.request.urlopen(req, timeout=20)).get("data", [])
        for o in data:
            if str(o.get("id")) == str(order_id): return o
        return None  # never fall back to data[0]: that is someone else's order
    except Exception as e: print("sd_order", e); return None

# Спільний баланс лояльності (умови програми): лише ОТРИМАНІ замовлення з 5 магазинів (Mamulya.lviv, Modnamama,
# Znana Mama, Lipoland, AntiAge). Рахує mamulya-bot по своїй базі (/loyal) — SalesDrive не вміє фільтрувати за телефоном
# (filter[phone] ігнорується й віддає всю CRM). None = не вдалося порахувати (НЕ 0).
SD_TOTAL_TTL = 3600
_sd_cache = {}  # phone -> (ts, total)

def _loyal_url(phone):
    u = os.environ.get("LOYAL_URL", "")  # напр. https://mamulya-bot.memoram.com.ua/loyal?key=...
    if not u:
        from urllib.parse import urlparse, parse_qs
        peer = os.environ.get("PEER_ADMIN", "")
        pu = urlparse(peer); key = (parse_qs(pu.query).get("key") or [""])[0]
        if not (pu.scheme and pu.netloc and key): return ""
        u = f"{pu.scheme}://{pu.netloc}/loyal?key={key}"
    return u + ("&" if "?" in u else "?") + "phone=" + phone

def sd_total(phone, fresh=False):
    if not phone: return 0
    phone = norm_phone(phone)
    hit = _sd_cache.get(phone)
    if hit and not fresh and time.time() - hit[0] < SD_TOTAL_TTL: return hit[1]
    url = _loyal_url(phone)
    if not url: return hit[1] if hit else None
    try:
        r = json.load(urllib.request.urlopen(url, timeout=15))
        total = float(r["total"])
    except Exception as e:
        print("sd_total", e)
        return hit[1] if hit else None
    _sd_cache[phone] = (time.time(), total)
    return total

def level_visible(chat_id):
    # кнопки рівня/номера: поки лише адміни; всім — ANTIAGE_LEVEL=all у .env
    return chat_id in ADMINS or os.environ.get("ANTIAGE_LEVEL", "").strip().lower() == "all"

def confirmed_phone(chat_id):
    r = DB.execute("select coalesce(phone,'') from users where chat_id=?", (chat_id,)).fetchone()
    return r[0] if r and r[0] else ""

def user_phone(chat_id):
    r = DB.execute("select coalesce(phone,'') from users where chat_id=?", (chat_id,)).fetchone()
    if r and r[0]: return r[0]
    r = DB.execute("select phone from orders where chat_id=? and coalesce(phone,'')!='' order by ts desc limit 1", (chat_id,)).fetchone()
    return r[0] if r else ""

CONTACT_KB = {"keyboard": [[{"text": "📱 Підтвердити номер", "request_contact": True}]], "resize_keyboard": True, "one_time_keyboard": True}

def my_level(chat_id):
    phone = user_phone(chat_id)
    if not phone:
        return tg("sendMessage", chat_id=chat_id, parse_mode="HTML", reply_markup=CONTACT_KB,
                  text="💎 Щоб показати ваш рівень, підтвердіть номер телефону — кнопка «📱 Підтвердити номер» нижче 👇")
    total = sd_total(phone)
    if total is None:
        return send(chat_id, "💎 Не вдалося порахувати ваш рівень саме зараз 🙏 Спробуйте, будь ласка, трохи пізніше.")
    cur = next(((t, p, nm) for t, p, nm in LVL if total >= t), None)
    nxt = ([l for l in reversed(LVL) if total < l[0]] or [None])[0]
    f = lambda x: f"{x:,.0f}".replace(",", " ")
    msg = f"💎 Ваші отримані замовлення в наших магазинах разом: <b>{f(total)} грн</b>\n"
    msg += f"Рівень: <b>{cur[2]}</b> — постійна знижка <b>{cur[1]}%</b>\n" if cur else "Рівень: на старті програми 🚀\n"
    if nxt: msg += f"До рівня «{nxt[2]}» ({nxt[1]}%) лишилось <b>{f(nxt[0] - total)} грн</b>\n"
    msg += "\n<i>Рахуються отримані замовлення з Mamulya.lviv, Modnamama, Znana Mama, Lipoland та AntiAge. Оновлюється щогодини.</i>"
    r = send(chat_id, msg)
    if not confirmed_phone(chat_id):  # номер узято із замовлення за посиланням — даємо підтвердити свій
        tg("sendMessage", chat_id=chat_id, parse_mode="HTML", reply_markup=CONTACT_KB,
           text=f"Рахую за номером …{phone[-4:]}. Це не ваш номер? Натисніть «📱 Підтвердити номер» нижче 👇")
    return r

def on_contact(m):
    chat_id = m["chat"]["id"]; c = m["contact"]
    if c.get("user_id") != (m.get("from") or {}).get("id"):
        return send(chat_id, "Будь ласка, надішліть саме свій номер — кнопкою «📱 Підтвердити номер» 🙏")
    phone = norm_phone(c.get("phone_number", ""))
    DB.execute("insert or ignore into users(chat_id, src, created) values(?,?,?)", (chat_id, "direct", time.time()))
    DB.execute("update users set phone=? where chat_id=?", (phone, chat_id)); DB.commit()
    send(chat_id, "✅ Номер підтверджено, дякуємо!")
    return my_level(chat_id)

DILA_CODE = os.environ.get("ANTIAGE_DILA_CODE", "667562")
FREESHIP_CODE = os.environ.get("ANTIAGE_FREESHIP_CODE", "")

def gift_menu(chat_id):
    if DB.execute("select 1 from gifts where chat_id=?", (chat_id,)).fetchone():
        return  # вже обрано
    btns = [[("🧪 −20% на аналізи в Dila", "gift:dila")]]
    if FREESHIP_CODE: btns.append([("📦 Безкоштовна доставка", "gift:ship")])
    if os.environ.get("ANTIAGE_REPEAT_CODE"): btns.append([("🎁 −10% на наступне замовлення", "gift:repeat")])
    send(chat_id, "🎁 Дякуємо за довіру! Оберіть подарунок, який вам зараз корисний:", btns)

def give_gift(chat_id, gift):
    DB.execute("insert or replace into gifts values(?,?,?)", (chat_id, gift, time.time())); DB.commit()
    if gift == "dila":
        send(chat_id, f"🧪 <b>−20% на аналізи в лабораторії Dila</b> — краса починається зсередини 💛\nКод: <code>{DILA_CODE}</code> — назвіть на рецепції або в кабінеті Dila.\nЗнижка не сумується з іншими.")
    elif gift == "ship":
        send(chat_id, f"📦 <b>Безкоштовна доставка</b> на наступне замовлення в AntiAge.\nКод: <code>{FREESHIP_CODE}</code> — введіть у полі «Маєте купон на знижку?».")
    elif gift == "repeat":
        code = os.environ.get("ANTIAGE_REPEAT_CODE", ""); desc = os.environ.get("ANTIAGE_REPEAT_DESC", "−10%")
        send(chat_id, f"🎁 Знижка <b>{desc}</b> на наступне замовлення.\nКод: <code>{code}</code> — у полі «Маєте купон на знижку?».")
    send(chat_id, "Збережено 💛 Промокод завжди під рукою — кнопка «🎁 Мій промокод» унизу.")

def level_line(phone):
    total = sd_total(phone)
    if total is None: return None
    cur = next(((t, p, n) for t, p, n in LVL if total >= t), None)
    if not cur: return None
    return f"💎 Ваші покупки: <b>{total:,.0f} грн</b> — постійна знижка <b>{cur[1]}%</b> (рівень «{cur[2]}») діє на всі замовлення!".replace(",", " ")

TIER_UP = {
    "Базовий": "🎉 Вітаємо — ви відкрили рівень «Базовий»! Тепер діє постійна знижка <b>3%</b> на всі замовлення в AntiAge 💛",
    "Смарт": "🎉 Новий рівень — «Смарт»! Ваша постійна знижка тепер <b>5%</b> + ранній доступ до новинок ✨",
    "VIP": "⭐ Вітаємо, ви тепер <b>VIP</b>! Постійна знижка <b>7%</b>, безкоштовна доставка й пріоритетна підтримка — завжди 💛",
    "Діамант": "💎 Найвищий рівень — «Діамант»! <b>10%</b> на все, подарунок у кожне замовлення й особистий підбір. Дякуємо, що ви з нами ✨",
}
def tier_up(chat_id, phone):
    total = sd_total(phone)
    if total is None: return False
    cur = next(((t, p, nm) for t, p, nm in LVL if total >= t), None)
    if not cur: return False
    nm = cur[2]
    if DB.execute("select 1 from sent where chat_id=? and key=?", (chat_id, f"tier:{nm}")).fetchone(): return False
    send(chat_id, TIER_UP.get(nm, f"🎉 Новий рівень лояльності: «{nm}» 💛"))
    DB.execute("insert or ignore into sent values(?,?,?)", (chat_id, f"tier:{nm}", time.time())); DB.commit()
    return True
PROMO = ("\n\nВаш промокод: <code>ANTIAGE10</code>\n"
         "🎯 10% знижки на перше замовлення\n⏰ Діє 7 днів\n"
         "📝 Поле «Маєте купон на знижку?» при оформленні\n"
         "❗ Не сумується з товарами зі знижками")

GREET = ("Привіт! 👋 Це AntiAge Cosmetics — ваш експерт у професійному догляді.\n\n"
         "У нас є засоби для обличчя, волосся, тіла та інтимного догляду. Щоб підібрати найкращі рекомендації "
         "та надсилати тільки корисну інформацію, поставимо кілька коротких питань про ваші потреби.\n\n"
         "Займе 2 хвилини, а ви отримаєте персональну знижку 10%! 😊")

Q1 = ("Яка категорія догляду вас зараз найбільше цікавить?", [
    ("Догляд за обличчям", "face"), ("Догляд за тілом", "body"), ("Догляд за волоссям", "hair"),
    ("Інтимний догляд", "intimate"), ("Комплексний догляд", "complex")])

Q2 = {
 "face": ("Що найбільше турбує в догляді за обличчям?", [
    ("Перші зморшки", "early"), ("Сухість", "dry"), ("Пігментація", "pigment"),
    ("Чутливість", "sens"), ("Глибокі зморшки", "mature"), ("Все добре — підтримка", "good")]),
 "body": ("Що найбільше турбує в догляді за тілом?", [
    ("Сухість", "dry"), ("Втрата пружності", "firm"), ("Целюліт", "cellu"),
    ("Розтяжки", "stretch"), ("Чутливість", "sens"), ("Загальний догляд", "good")]),
 "hair": ("Що найбільше турбує щодо волосся?", [
    ("Сухість і ламкість", "dry"), ("Жирність", "oily"), ("Лупа", "dandruff"),
    ("Випадіння", "loss"), ("Все добре — підтримка", "good")]),
}

Q3 = ("Що найважливіше при виборі засобів?", [
    ("Швидкий результат", "speed"), ("Відгуки", "reviews"), ("Безпечний склад", "safety"),
    ("Бренд", "brand"), ("Ціна/якість", "value")])

def rec(title, bullets, promise):
    return ("Дякуємо за відповіді! 💛 " + title + "\n\n" +
            "\n".join("🔸 " + b for b in bullets) + "\n\n" + promise + PROMO)

RECS = {
 ("face","early"):  rec("Чудово, що думаєте про профілактику! 👏", ["Сироватки з вітаміном C та пептидами", "М'які креми з ретинолом", "Якісний SPF щодня — це основа!"], "⚡ Результат помітний через 2–3 тижні!"),
 ("face","dry"):    rec("Розуміємо, як турбує сухість шкіри 💧", ["Креми з гіалуроновою кислотою", "Сироватки з церамідами", "Живильні нічні маски"], "🌿 Комфорт з першого застосування!"),
 ("face","pigment"):rec("Пігментація — це вирішувано! ✨", ["Сироватки з вітаміном C та арбутином", "М'які кислотні пілінги", "Освітлюючі креми з ніацинамідом"], "🌟 Рівний тон через 4–6 тижнів!"),
 ("face","sens"):   rec("Розуміємо важливість м'якого догляду 🌸", ["Гіпоалергенні креми без парабенів", "Заспокійливі сироватки з алое", "М'які очищувальні засоби"], "✅ Комфорт без подразнень!"),
 ("face","mature"): rec("Що потрібно для інтенсивної боротьби з віковими змінами:", ["Концентровані сироватки з пептидами", "Ліфтинг-креми з колагеном", "Відновлюючі нічні засоби"], "🚀 Помітне підтягування через місяць!"),
 ("face","good"):   rec("Чудово, що шкіра в хорошому стані! 😊", ["Якісні зволожувальні креми", "Антиоксидантні сироватки", "Професійні маски для сяйва"], "✨ Збережіть красу та молодість!"),
 ("body","dry"):    rec("Повернемо шкірі тіла комфорт 💧", ["Живильні батери й лосьйони", "Олійки для тіла після душу", "М'які кремові гелі для душу"], "🌿 Оксамитова шкіра щодня!"),
 ("body","firm"):   rec("Попрацюємо над пружністю 💪", ["Зміцнювальні креми з колагеном", "Моделюючі сироватки для тіла", "Сухі олійки з ліфтинг-ефектом"], "✨ Тонус помітний через 3–4 тижні!"),
 ("body","cellu"):  rec("Візьмемо целюліт під контроль 🍊", ["Антицелюлітні креми й гелі", "Розігріваючі засоби для масажу", "Скраби для стимуляції"], "⚡ У парі з масажем — результат швидше!"),
 ("body","stretch"):rec("Подбаємо про еластичність шкіри 🌸", ["Олійки проти розтяжок", "Креми з центелою і пептидами", "Живильні батери"], "💛 Регулярність — ключ до результату!"),
 ("body","sens"):   rec("М'який догляд для чутливої шкіри тіла 🌿", ["Гіпоалергенні лосьйони", "Засоби без віддушок", "Заспокійливі креми з пантенолом"], "✅ Комфорт без подразнень!"),
 ("body","good"):   rec("Підтримаємо шкіру в чудовій формі 😊", ["Зволожувальні лосьйони щодня", "Скраб раз на тиждень", "Олійка для сяйва"], "✨ Догляд, який приємно повторювати!"),
 ("hair","dry"):    rec("Повернемо волоссю м'якість і блиск 💛", ["Живильні маски з оліями", "Незмивні кондиціонери", "М'які безсульфатні шампуні"], "✨ Слухняне волосся через 2 тижні!"),
 ("hair","oily"):   rec("Контролюємо жирність волосся 🌿", ["Регулюючі шампуні з глиною", "Себорегулюючі тоніки", "Легкі кондиціонери тільки по довжині"], "✅ Свіжість на довше!"),
 ("hair","dandruff"):rec("Позбудемося лупи назавжди! ✨", ["Лікувальні шампуні з цинком", "Заспокійливі тоніки для шкіри голови", "М'які пілінги для очищення"], "🌿 Чиста шкіра голови через тиждень!"),
 ("hair","loss"):   rec("Зміцнимо волосся від коренів 💪", ["Стимулюючі сироватки для шкіри голови", "Зміцнювальні шампуні з кофеїном", "Вітамінні комплекси для волосся"], "🌱 Менше випадіння вже через місяць!"),
 ("hair","good"):   rec("Створимо ідеальну рутину для волосся! ✨", ["Якісні шампуні та кондиціонери", "Живильні маски раз на тиждень", "Термозахист перед укладкою"], "💛 Здорове волосся — щодня!"),
 ("intimate",""):   rec("Делікатна тема — делікатний догляд 🌸", ["М'які гелі для інтимної гігієни", "Засоби з молочною кислотою", "Гіпоалергенні формули без мила"], "✅ Комфорт і впевненість щодня!"),
 ("complex",""):    rec("Комплексний догляд — найкраща інвестиція 💛", ["Базовий набір для обличчя: очищення + крем + SPF", "Догляд за тілом: лосьйон і скраб", "Волосся: шампунь + маска"], "✨ Підберемо все в одному замовленні!"),
}

DRIPS = [(2, "d2", "Ваш промокод <code>ANTIAGE10</code> (−10% на перше замовлення) ще діє 💛 Якщо сумніваєтесь у виборі — напишіть нам, підкажемо під ваш тип шкіри."),
         (5, "d5", "Нагадуємо востаннє: промокод <code>ANTIAGE10</code> діє ще 2 дні ⏰ Після цього більше не турбуватимемо 😊")]

class BlockedChat(Exception):
    pass

SEND_METHODS = ("sendMessage", "sendPhoto", "sendDocument", "sendMediaGroup", "copyMessage", "forwardMessage")

def _blocked(chat_id):
    try:
        r = DB.execute("select blocked from users where chat_id=?", (chat_id,)).fetchone()
        return bool(r and r[0])
    except Exception: return False

def set_blocked(chat_id, v):
    try:
        DB.execute("update users set blocked=? where chat_id=?", (1 if v else 0, chat_id)); DB.commit()
    except Exception as e: print("set_blocked", e)

def tg(method, **kw):
    cid = kw.get("chat_id")
    if method in SEND_METHODS and cid and _blocked(cid):
        raise BlockedChat(f"chat {cid} blocked the bot")
    req = urllib.request.Request(API + method, json.dumps(kw).encode(), {"Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=30))
    except urllib.error.HTTPError as e:
        if e.code == 403 and method in SEND_METHODS and cid:
            set_blocked(cid, True)  # бот заблокований або акаунт видалено — більше не пишемо
        raise

def log_msg(chat_id, direction, text):
    try:
        DB.execute("insert into msgs(chat_id,dir,text,ts) values(?,?,?,?)", (chat_id, direction, text, time.time())); DB.commit()
    except Exception as e: print("log_msg", e)

def send(chat_id, text, buttons=None):
    log_msg(chat_id, "out", text)
    kw = dict(chat_id=chat_id, text=text, parse_mode="HTML", disable_web_page_preview=True)
    if buttons:
        kw["reply_markup"] = {"inline_keyboard": [[
            {"text": t, **({"url": d} if d.startswith("http") else {"callback_data": d})} for t, d in row] for row in buttons]}
    else:
        kb = [[{"text": "🎁 Мій промокод"}, {"text": "🛍 Каталог"}], [{"text": "🧴 Моя полиця"}, {"text": "🔄 Пройти підбір заново"}], [{"text": "💬 Підтримка"}]]
        if level_visible(chat_id):
            kb[-1].append({"text": "💎 Мій рівень"})
            if not user_phone(chat_id): kb.append([{"text": "📱 Підтвердити номер", "request_contact": True}])
        kw["reply_markup"] = {"keyboard": kb, "resize_keyboard": True, "is_persistent": True}
    return tg("sendMessage", **kw)

def ask(chat_id, q, options, prefix):
    send(chat_id, q, [[(label, f"{prefix}:{val}")] for label, val in options])

def start_quiz(chat_id):
    send(chat_id, GREET)
    ask(chat_id, Q1[0], Q1[1], "q1")

def on_start(chat_id, arg):
    DB.execute("insert or ignore into users(chat_id, src, created) values(?,?,?)", (chat_id, arg or "direct", time.time()))
    DB.execute("update users set src=? where chat_id=? and coalesce(src,'')=''", (arg or "direct", chat_id)); DB.commit()
    if arg and arg.isdigit():
        return after_purchase(chat_id, arg)
    start_quiz(chat_id)

def seed_shelf(chat_id, order_id, order):
    added = []; now = time.time(); i = 0
    for p in ((order or {}).get("products") or []):
        name = (p.get("text") or "").strip()
        if not name or not (p.get("sku") or "").strip() or name.upper() == "КУПОН":
            continue
        if DB.execute("select 1 from shelf where chat_id=? and order_id=? and product=?", (chat_id, order_id, name)).fetchone():
            continue
        cat, dd = shelf_days(name)
        remind = now + max(dd - SHELF_LEAD, 7) * DAY + i * 2 * DAY  # авто-старт від доставки; +2дн/товар щоб нагадування не падали разом
        DB.execute("insert into shelf(chat_id,order_id,product,category,days,opened,remind,reminded,ts) values(?,?,?,?,?,?,?,0,?)",
                   (chat_id, order_id, name, cat, dd, now, remind, now))
        added.append(name); i += 1
    DB.commit()
    return added

def shelf_prompt(chat_id, added):
    if added:
        send(chat_id, "🧴 Додав на вашу полицю догляду: <b>" + ", ".join(short_prod(a) for a in added) + "</b>.\n"
             "Я сам нагадаю, коли кожен засіб добігатиме кінця — щоб ви встигли докупити без паузи в догляді 💛")

def shelf_view(chat_id):
    rows = DB.execute("select id, product, opened, days from shelf where chat_id=? order by ts desc limit 15", (chat_id,)).fetchall()
    if not rows:
        return send(chat_id, "🧴 Ваша полиця догляду поки порожня.\nЗасоби зʼявляться тут після замовлення — і я нагадаю, коли час докупити 💛")
    now = time.time(); lines = ["🧴 <b>Ваша полиця догляду</b>\nНагадаю про кожен засіб, коли добігатиме кінця 💛\n"]; btns = []
    for rid, prod, opened, days in rows:
        left = int(((opened or now) + (days or REPLENISH_DAYS) * DAY - now) / DAY)
        lines.append(f"• {short_prod(prod)}\n   нагадаю ~через {max(left - SHELF_LEAD, 0)} дн.")
        btns.append([(f"✔ Закінчився: {prod[:14]}", f"sh:d:{rid}")])
    return send(chat_id, "\n".join(lines), btns)

def after_purchase(chat_id, order_id):
    o = sd_order(order_id)
    phone = norm_phone((o.get("contacts") or [{}])[0].get("phone", [""])[0]) if o and isinstance(o.get("contacts"), list) else ""
    amount = float(o.get("paymentAmount") or 0) if o else 0
    status = int(o.get("statusId") or 0) if o else 0
    DB.execute("insert or replace into orders values(?,?,?,?,?,?,?)", (order_id, chat_id, phone, amount, time.time(), status,
               time.time() + REPLENISH_DAYS * DAY if status == 5 else 0)); DB.commit()
    send(chat_id, "Дякуємо за замовлення в AntiAge Cosmetics 💛 Ми вже готуємо вашу посилку.")
    if not tier_up(chat_id, phone):
        ll = level_line(phone)
        if ll: send(chat_id, ll)
    if status == 5:
        DB.execute("insert or ignore into sent values(?,?,?)", (chat_id, f"sold:{order_id}", time.time())); DB.commit()
        gift_menu(chat_id)
        shelf_prompt(chat_id, seed_shelf(chat_id, order_id, o))
    else:
        send(chat_id, "А поки — підкажу, як доглядати за шкірою правильно 💧 Щойно отримаєте посилку, на вас чекатиме подарунок 🎁")

def finish(chat_id):
    row = DB.execute("select cat, concern from users where chat_id=?", (chat_id,)).fetchone()
    cat, concern = row or ("complex", "")
    text = RECS.get((cat, concern)) or RECS.get((cat, "")) or RECS[("complex", "")]
    send(chat_id, text, [[("🛍 Обрати на сайті", SITE)]])
    DB.execute("insert or ignore into sent values(?,?,?)", (chat_id, "quiz_done", time.time())); DB.commit()
    send(chat_id, "Рекомендації збережено 💛 Кнопки внизу — промокод, каталог і підтримка завжди під рукою.")

def on_callback(cb):
    chat_id, data = cb["message"]["chat"]["id"], cb["data"]
    tg("answerCallbackQuery", callback_query_id=cb["id"])
    if data.startswith("gift:"):
        return give_gift(chat_id, data[5:])
    if data.startswith("sh:l:"):
        DB.execute("update shelf set remind=?, reminded=0 where id=? and chat_id=?", (time.time() + 18 * DAY, data[5:], chat_id)); DB.commit()
        return send(chat_id, "Добре 💛 Нагадаю ще раз приблизно за 2,5 тижні.")
    if data.startswith("sh:d:"):
        DB.execute("delete from shelf where id=? and chat_id=?", (data[5:], chat_id)); DB.commit()
        return send(chat_id, "Прибрав із полиці ✅ Докупите — додам знову автоматично.")
    if data.startswith("q1:"):
        cat = data[3:]
        DB.execute("update users set cat=? where chat_id=?", (cat, chat_id)); DB.commit()
        if cat in Q2: ask(chat_id, Q2[cat][0], Q2[cat][1], "q2")
        else: ask(chat_id, Q3[0], Q3[1], "q3")
    elif data.startswith("q2:"):
        DB.execute("update users set concern=? where chat_id=?", (data[3:], chat_id)); DB.commit()
        ask(chat_id, Q3[0], Q3[1], "q3")
    elif data.startswith("q3:"):
        DB.execute("update users set priority=? where chat_id=?", (data[3:], chat_id)); DB.commit()
        finish(chat_id)

def on_text(chat_id, t):
    t = t.strip()
    if chat_id in ADMINS and t == "/stats":
        n = lambda q: DB.execute(q).fetchone()[0]
        done = n("select count(*) from sent where key='quiz_done'")
        total = n("select count(*) from users")
        return send(chat_id, f"👥 У боті: {total}\n✅ Пройшли квіз: {done}")
    if chat_id in ADMINS and t.startswith("/post"):
        body = t[5:].strip()
        if not body: return send(chat_id, "Формат: /post текст")
        cur = DB.execute("insert into posts(ts,text) values(?,?)", (time.time(), body)); pid = cur.lastrowid; DB.commit()
        ok = 0
        for (cid,) in DB.execute("select chat_id from users"):
            try:
                send(cid, body); ok += 1
                DB.execute("insert or ignore into sent values(?,?,?)", (cid, f"post:{pid}", time.time()))
            except Exception as e: print("post", e)
        DB.commit()
        return send(chat_id, f"Надіслано {ok}")
    if t == "🎁 Мій промокод":
        return send(chat_id, "Ваш промокод на першу покупку: <code>ANTIAGE10</code> (−10%)\nВведіть у полі «Маєте купон на знижку?» при оформленні. Не сумується з товарами зі знижками.", [[("🛍 На сайт", SITE)]])
    if t == "🛍 Каталог":
        return send(chat_id, "Обирайте: обличчя, тіло, волосся, інтимний догляд 💛", [[("Відкрити каталог", SITE)]])
    if t == "🔄 Пройти підбір заново":
        return start_quiz(chat_id)
    if t == "🧴 Моя полиця":
        return shelf_view(chat_id)
    if t == "💎 Мій рівень" and level_visible(chat_id):
        return my_level(chat_id)
    if t == "💬 Підтримка":
        return send(chat_id, "Напишіть нам — підкажемо із засобом і складом 💛\n📩 Instagram/сайт: antiagecosmetics.com.ua\n🕐 Пн–Пт 10:00–17:00")
    send(chat_id, "Натисніть кнопку внизу — або «🔄 Пройти підбір заново», щоб отримати рекомендації 😊")

def poll():
    offset = 0
    while True:
        try:
            for u in tg("getUpdates", offset=offset, timeout=50)["result"]:
                offset = u["update_id"] + 1
                if "my_chat_member" in u:
                    mc = u["my_chat_member"]; st = mc.get("new_chat_member", {}).get("status")
                    if st in ("kicked", "member"): set_blocked(mc["chat"]["id"], st == "kicked")
                    continue
                src = u.get("message") or (u.get("callback_query") or {}).get("message")
                if src and _blocked(src["chat"]["id"]): set_blocked(src["chat"]["id"], False)
                if "callback_query" in u:
                    cb = u["callback_query"]; log_msg(cb["message"]["chat"]["id"], "in", "[кнопка] " + cb.get("data", "")); on_callback(cb)
                elif "message" in u and "contact" in u["message"]:
                    m = u["message"]; log_msg(m["chat"]["id"], "in", "[контакт]")
                    if level_visible(m["chat"]["id"]): on_contact(m)
                elif "message" in u and "text" in u["message"]:
                    m = u["message"]; txt = m["text"]; log_msg(m["chat"]["id"], "in", txt)
                    if txt.startswith("/start"): on_start(m["chat"]["id"], txt.split(" ", 1)[1] if " " in txt else "")
                    else: on_text(m["chat"]["id"], txt)
        except Exception as e:
            print("poll", e); time.sleep(5)

def replenish_text(phone):
    total = sd_total(phone) or 0
    cur = next(((t, p, n) for t, p, n in LVL if total >= t), None)
    base = "Ваш догляд, мабуть, добігає кінця 💧 Час поповнити запас, щоб не переривати рутину."
    code = os.environ.get("ANTIAGE_REPEAT_CODE", "")
    if code:
        desc = os.environ.get("ANTIAGE_REPEAT_DESC", "−10%")
        return base + f"\n\n🎁 Тільки для вас — знижка <b>{desc}</b> на це замовлення. Промокод: <code>{code}</code> у полі «Маєте купон на знижку?» 👇"
    if cur:
        return base + f"\n\n💎 Ваша постійна знижка <b>{cur[1]}%</b> (рівень «{cur[2]}») чекає — просто оберіть улюблене 👇"
    nxt = ([l for l in reversed(LVL) if total < l[0]] or [None])[0]
    if nxt and total > 0:
        need = f"{nxt[0]-total:,.0f}".replace(",", " ")
        return base + f"\n\nА цим замовленням ви наблизитесь до постійної знижки {nxt[1]}% — лишилось лише {need} грн 👇"
    return base + "\n\nОберіть улюблене — і почніть накопичувати на постійну знижку до 10% 👇"
CROSS_TEXT = ("Як ваша шкіра? 🌿 Якщо результат тішить — саме час підсилити догляд: сироватка + крем працюють у парі краще, ніж окремо.\n\n"
    "Загляньте в каталог — підберемо наступний крок 💛")
NUDGES = [(3, "nudge1", "Дякуємо за замовлення в AntiAge Cosmetics 💛\nЯкщо лишились питання — щодо передплати, оплати чи доставки — просто напишіть нам (кнопка «💬 Підтримка» внизу), і ми допоможемо все завершити 🤍"),
          (24, "nudge2", "Ваше замовлення в AntiAge ще чекає завершення ✨\nМожливо, виникло питання з передплатою (200 грн) чи вибором доставки? Напишіть — підкажемо за хвилину, щоб обрані засоби не розібрали 💛")]

CARE_TIPS = {
    "крем": "Крем наносьте на вологу шкіру вранці та ввечері — так він краще утримує вологу. Зволоження відчувається одразу, доглядовий ефект — через 2–3 тижні регулярності.",
    "сироватк": "Сироватку — на очищену шкіру ПІД крем, 2–3 краплі. Активи працюють накопичувально: помітний результат зазвичай через 3–4 тижні.",
    "тонік": "Тонік — одразу після вмивання, щоб відновити pH і підготувати шкіру до крему/сироватки. Не витирайте — дайте всотатись.",
    "тонер": "Тонер — після очищення, перед сироваткою. Готує шкіру краще приймати наступні засоби.",
    "маск": "Маску — 1–2 рази на тиждень на очищену шкіру, 15–20 хв. Частіше не варто, щоб не перевантажити шкіру.",
    "вмива": "Вмивайтеся теплою (не гарячою) водою вранці та ввечері. Гарячу воду й агресивне тертя уникайте — вони руйнують захисний бар'єр.",
    "пінк": "Пінку/гель для вмивання — на вологу шкіру м'якими рухами, тоді змийте теплою водою.",
    "spf": "SPF — фінальний крок ранку, за 15 хв до виходу. Оновлюйте кожні 2–3 год на активному сонці. Це головний анти-ейдж крок.",
    "сонцезахис": "Сонцезахист наносьте щедро й щодня — навіть узимку й у хмарну погоду UVA проходить крізь хмари.",
    "олі": "Олію для тіла — на вологу шкіру після душу, щоб 'запечатати' вологу.",
    "шампун": "Шампунь — на шкіру голови, а не на довжину; бальзам/маску навпаки — на довжину, уникаючи коренів.",
    "інтим": "Засіб для інтимної гігієни — зовнішньо, 1 раз на день. М'який pH-збалансований догляд, без мила.",
}
def cron():
    while True:
        now = time.time()
        try: auto_cancel_noreply()
        except Exception as e: print("auto_cancel", e)
        for chat_id, ts0 in DB.execute("select chat_id, ts from sent where key='quiz_done'"):
            for days, key, text in DRIPS:
                if now - ts0 >= days * DAY and not DB.execute("select 1 from sent where chat_id=? and key=?", (chat_id, key)).fetchone():
                    try:
                        send(chat_id, text, [[("🛍 На сайт", SITE)]])
                        DB.execute("insert into sent values(?,?,?)", (chat_id, key, now))
                    except Exception as e: print("drip", e)
        # пост-покупка онбординг D+2 — поради по категоріях купленого (з полиці)
        for chat_id, k, ts0 in DB.execute("select chat_id, key, ts from sent where key like 'sold:%'"):
            oid = k[5:]
            if now - ts0 >= 2 * DAY and not DB.execute("select 1 from sent where chat_id=? and key=?", (chat_id, f"onb:{oid}")).fetchone():
                cats = [r[0] for r in DB.execute("select distinct category from shelf where chat_id=? and order_id=? and coalesce(category,'')!=''", (chat_id, oid))]
                tips = [CARE_TIPS[c] for c in cats if c in CARE_TIPS][:3]
                if tips:
                    try:
                        send(chat_id, "💧 <b>Кілька порад, щоб ваші засоби дали максимум:</b>\n\n" + "\n\n".join("🔸 " + t for t in tips) + "\n\nПитання по застосуванню? Тисніть «💬 Підтримка» внизу 💛")
                    except Exception as e: print("onb", e)
                DB.execute("insert or ignore into sent values(?,?,?)", (chat_id, f"onb:{oid}", now))
        # unpaid-nudge: дотиск неоплачених/непідтверджених (статус NEW); # ponytail: live-перевірка статусу на кожен NEW-ордер щогодини, при обсязі — рідше
        for order_id, chat_id, ts0, st in (DB.execute("select order_id, chat_id, ts, status from orders where status in (0,1)") if os.environ.get("ANTIAGE_NUDGE") else []):
            for hrs, key, text in NUDGES:
                k = f"{key}:{order_id}"
                if now - ts0 >= hrs * 3600 and not DB.execute("select 1 from sent where chat_id=? and key=?", (chat_id, k)).fetchone():
                    o = sd_order(order_id); live = int((o or {}).get("statusId") or st or 0)
                    if live != st:
                        DB.execute("update orders set status=? where order_id=?", (live, order_id)); st = live
                    if live in (0, 1):
                        try: send(chat_id, text, [[("🛍 Завершити на сайті", SITE)]])
                        except Exception as e: print("nudge", e)
                    DB.execute("insert or ignore into sent values(?,?,?)", (chat_id, k, now))
        # поповнення + крос-сел за датою SOLD
        for chat_id, rep in DB.execute("select chat_id, replenish from orders where replenish>0 and replenish<=?", (now,)):
            using_shelf = DB.execute("select 1 from shelf where chat_id=? and opened>0 limit 1", (chat_id,)).fetchone()
            if not using_shelf and not DB.execute("select 1 from sent where chat_id=? and key='replenish'", (chat_id,)).fetchone():
                ph_ = (DB.execute("select phone from orders where chat_id=? order by ts desc limit 1", (chat_id,)).fetchone() or [""])[0]
                try:
                    send(chat_id, replenish_text(ph_), [[("🛍 Поповнити запас", SITE)]])
                    DB.execute("insert into sent values(?,?,?)", (chat_id, "replenish", now))
                except Exception as e: print("replenish", e)
            DB.execute("update orders set replenish=0 where chat_id=? and replenish<=?", (chat_id, now))
        for chat_id, ts0 in DB.execute("select chat_id, ts from orders group by chat_id having max(ts)=ts"):
            if now - ts0 >= 14 * DAY and not DB.execute("select 1 from sent where chat_id=? and key='cross'", (chat_id,)).fetchone():
                try:
                    send(chat_id, CROSS_TEXT, [[("🌿 Каталог", SITE)]])
                    DB.execute("insert into sent values(?,?,?)", (chat_id, "cross", now))
                except Exception as e: print("cross", e)
        # полиця: по-товарні нагадування про докупівлю
        for chat_id, rid, prod, ph_ in DB.execute("select s.chat_id, s.id, s.product, (select phone from orders o where o.chat_id=s.chat_id order by o.ts desc limit 1) from shelf s where s.opened>0 and s.remind>0 and s.remind<=? and s.reminded=0", (now,)):
            try:
                ll = level_line(ph_ or "")
                send(chat_id, f"🧴 Ваш засіб <b>{short_prod(prod)}</b>, мабуть, добігає кінця 💧 Докупити, щоб не переривати догляд?" + ("\n\n" + ll if ll else ""), [[("🛍 Докупити", SITE)], [("⏳ Ще є — нагадай згодом", f"sh:l:{rid}")]])
                DB.execute("update shelf set reminded=1 where id=?", (rid,))
            except Exception as e: print("shelf-remind", e)
        DB.commit()
        time.sleep(3600)

CAB_CSS = '''<style>
*{box-sizing:border-box}body{font:13.5px/1.5 "Golos Text",system-ui,sans-serif;margin:0;background:#F2F5F1;color:#22301F;padding:18px}
.top{display:flex;align-items:center;gap:12px;margin-bottom:8px}.top h1{font-size:19px;margin:0}.upd{font-size:11.5px;color:#93A28C}
.nav{display:flex;gap:6px;margin:8px 0 16px}.nav a{padding:6px 14px;border-radius:999px;background:#fff;border:1px solid #DFE7DB;color:#5F7057;text-decoration:none;font-size:13px}
.nav a.on{background:#4E7A63;color:#fff;border-color:#4E7A63}
.tiles{display:flex;flex-wrap:wrap;gap:10px;margin-bottom:16px}
.tile{background:#fff;border:1px solid #DFE7DB;border-radius:10px;padding:9px 15px;min-width:108px}
.tile b{display:block;font-size:21px}.tile span{font-size:10.5px;color:#93A28C;text-transform:uppercase}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:14px}
.p{background:#fff;border:1px solid #DFE7DB;border-radius:12px;padding:14px}.p.wide{grid-column:1/-1}
.p h2{font-size:13px;color:#5F7057;margin:0 0 10px;font-weight:600}.p h2 small{color:#A9B6A2;font-weight:400}
table{border-collapse:collapse;width:100%;font-size:12.5px}td,th{padding:5px 8px;border-bottom:1px solid #EEF2EC;text-align:left}
th{color:#93A28C;font-weight:500}td.n{text-align:right;font-variant-numeric:tabular-nums}
.bar{width:64px}.bar i{display:inline-block;height:7px;background:#9FD8BE;border-radius:4px}
a{color:#4E7A63}
</style>'''

def admin_page():
    q = lambda sql: DB.execute(sql).fetchall()
    n = lambda sql: q(sql)[0][0]
    peer = os.environ.get("PEER_ADMIN", "")
    AK = os.environ.get("ADMIN_KEY", "")
    CAT = {"face": "Обличчя", "body": "Тіло", "hair": "Волосся", "intimate": "Інтимний", "complex": "Комплексний", "": "—"}
    SRC = {"promo": "попап сайту", "qr": "QR з пакування", "direct": "самі знайшли", "": "—"}
    GIFTU = {"dila": "Dila −20%", "ship": "Безкошт. доставка", "repeat": "−10% повторне"}
    CONC = {"early": "Перші зморшки", "dry": "Сухість", "pigment": "Пігментація", "sens": "Чутливість", "mature": "Глибокі зморшки",
            "good": "Підтримка", "firm": "Пружність", "cellu": "Целюліт", "stretch": "Розтяжки", "oily": "Жирність", "dandruff": "Лупа", "loss": "Випадіння"}
    pct = lambda a, b: f"{a/b*100:.0f}%" if b else "—"
    nc = n("select count(*) from users")
    done = n("select count(*) from sent where key='quiz_done'")
    ord_all = n("select count(*) from orders")
    sold = n("select count(*) from orders where status=5")
    buyers = n("select count(distinct chat_id) from orders")
    sold_buyers = n("select count(distinct chat_id) from orders where status=5")
    giftn = n("select count(*) from gifts")
    phones = n("select count(distinct phone) from orders where coalesce(phone,'')!=''")
    sms7 = n("select count(distinct chat_id) from orders where ts > strftime('%s','now') - 7*86400")
    # ponytail: orders rows are created only by /start <order_id> — i.e. the SMS link
    cards = [("Клієнтів у боті", nc), ("Прийшли з SMS", buyers), ("З SMS за 7 дн", sms7), ("Пройшли квіз", done), ("Замовлень", ord_all),
             ("Викуплено", sold), ("Подарунків", giftn), ("З телефоном", phones)]
    tiles = "".join(f"<div class=tile><b>{v}</b><span>{k}</span></div>" for k, v in cards)

    def bars(data, names=None, tot=None):
        mx = max([r[1] for r in data], default=1) or 1
        t = tot or sum(r[1] for r in data) or 1
        return "".join(f"<tr><td>{(names or {}).get(k, k)}</td><td class=n>{v}</td><td class=n>{v/t*100:.0f}%</td><td class=bar><i style=width:{int(v/mx*100)}%></i></td></tr>" for k, v in data) or "<tr><td>—</td></tr>"

    fun = (f"<tr><td>Зайшли в бот</td><td class=n>{nc}</td><td class=n>100%</td></tr>"
           f"<tr><td>Пройшли квіз</td><td class=n>{done}</td><td class=n>{pct(done, nc)}</td></tr>"
           f"<tr><td>Зробили замовлення</td><td class=n>{buyers}</td><td class=n>{pct(buyers, nc)}</td></tr>"
           f"<tr><td><b>Викупили</b></td><td class=n><b>{sold_buyers}</b></td><td class=n><b>{pct(sold_buyers, nc)}</b></td></tr>")
    cats_h = bars(q("select cat, count(*) from users group by cat order by 2 desc"), CAT)
    conc_h = bars(q("select concern, count(*) from users where concern!='' group by concern order by 2 desc limit 10"), CONC)
    src_h = bars(q("select coalesce(nullif(src,''),''), count(*) from users group by 1 order by 2 desc"), SRC)
    gifts_h = bars(q("select gift, count(*) from gifts group by gift order by 2 desc"), GIFTU)
    drip = {k: n(f"select count(*) from sent where key='{k}'") for k in ("d2", "d5", "replenish", "cross")}
    auto = (f"<tr><td>Драйп D+2</td><td class=n>{drip['d2']}</td></tr>"
            f"<tr><td>Драйп D+5</td><td class=n>{drip['d5']}</td></tr>"
            f"<tr><td>Поповнення D+50</td><td class=n>{drip['replenish']}</td></tr>"
            f"<tr><td>Крос-сел D+14</td><td class=n>{drip['cross']}</td></tr>")

    lvlc = {nm: 0 for _, _, nm in LVL}
    near = []
    for ph, tot in q("select phone, sum(amount) from orders where status=5 and coalesce(phone,'')!='' group by phone"):
        tot = tot or 0
        cur = next(((t, p, nm) for t, p, nm in LVL if tot >= t), None)
        if cur: lvlc[cur[2]] += 1
        nxt = ([l for l in reversed(LVL) if tot < l[0]] or [None])[0]
        if nxt and tot: near.append((ph, tot, nxt[0] - tot, nxt[1]))
    lvl_rows = "".join(f"<tr><td>{nm}</td><td class=n>{lvlc.get(nm, 0)}</td></tr>" for _, _, nm in LVL)
    near_rows = "".join(f"<tr><td>{ph}</td><td class=n>{t:,.0f} грн</td><td class=n>{d:,.0f} грн до {p}%</td></tr>".replace(",", " ") for ph, t, d, p in sorted(near, key=lambda x: x[2])[:10]) or "<tr><td>—</td></tr>"

    recent = q("select chat_id, coalesce(nullif(cat,''),'—'), coalesce(nullif(concern,''),'—'), coalesce(nullif(src,''),'—'), coalesce(datetime(created,'unixepoch','localtime'),''), (select count(*) from gifts g where g.chat_id=users.chat_id), (select count(*) from orders o where o.chat_id=users.chat_id) from users order by created desc limit 200")
    rec_rows = "".join(f"<tr><td><a href='/client?key={AK}&id={r[0]}'>{r[0]}</a></td><td>{CAT.get(r[1], r[1])}</td><td>{CONC.get(r[2], r[2])}</td><td>{SRC.get(r[3], r[3])}</td><td class=n>{(r[4] or '')[5:16]}</td><td class=n>{r[5]}</td><td class=n>{r[6]}</td></tr>" for r in recent)

    def panel(title, inner, wide=False):
        return f'<section class="p{" wide" if wide else ""}"><h2>{title}</h2>{inner}</section>'
    nav = '<div class=nav><a class=on href="#">🌿 AntiAge</a>' + (f'<a href="{peer}">💗 Mamulya</a>' if peer else "") + '</div>'
    grid = (panel("Воронка · бот → квіз → замовлення → викуп", f"<table>{fun}</table>")
            + panel("Категорії інтересу (квіз)", f"<table>{cats_h}</table>")
            + panel("Що турбує (concern)", f"<table>{conc_h}</table>")
            + panel("Звідки прийшли", f"<table>{src_h}</table>")
            + panel("Обрані подарунки", f"<table>{gifts_h}</table>")
            + panel("Автосерії надіслано", f"<table>{auto}</table>")
            + panel("Рівні лояльності <small>лок. по викуплених</small>", f"<table>{lvl_rows}</table>")
            + panel("Трішки до рівня", f"<table>{near_rows}</table>")
            + panel("Останні клієнти", f"<table><tr><th>ID</th><th>Категорія</th><th>Турбує</th><th>Джерело</th><th>Зайшла</th><th>🎁</th><th>Замовл.</th></tr>{rec_rows}</table>", wide=True))
    return f"""<!doctype html><html lang=uk><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>AntiAge Bot — кабінет</title><link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>🌿</text></svg>">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Golos+Text:wght@400;500;600&display=swap">
{CAB_CSS}
<div class=top><h1>🌿 AntiAge Bot</h1><span class=upd>оновлено {time.strftime("%d.%m %H:%M")}</span></div>
{nav}
<div class=tiles>{tiles}</div>
<div class=grid>{grid}</div></html>"""

def client_page(cid):
    AK = os.environ.get("ADMIN_KEY", "")
    try: ci = int(cid)
    except Exception: ci = 0
    CAT = {"face": "Обличчя", "body": "Тіло", "hair": "Волосся", "intimate": "Інтимний", "complex": "Комплексний", "": "—"}
    SRC = {"promo": "попап сайту", "qr": "QR з пакування", "direct": "самі знайшли", "": "—"}
    CONC = {"early": "Перші зморшки", "dry": "Сухість", "pigment": "Пігментація", "sens": "Чутливість", "mature": "Глибокі зморшки", "good": "Підтримка", "firm": "Пружність", "cellu": "Целюліт", "stretch": "Розтяжки", "oily": "Жирність", "dandruff": "Лупа", "loss": "Випадіння"}
    GIFTU = {"dila": "Dila −20%", "ship": "Безкошт. доставка", "repeat": "−10% повторне"}
    KEYU = {"quiz_done": "Пройшов квіз", "d2": "Драйп D+2", "d5": "Драйп D+5", "replenish": "Поповнення D+50", "cross": "Крос-сел D+14"}
    PR = {"speed": "Швидкий результат", "reviews": "Відгуки", "safety": "Безпечний склад", "brand": "Бренд", "value": "Ціна/якість", "": "—"}
    money = lambda x: f"{(x or 0):,.0f}".replace(",", " ")
    esc = lambda t: (t or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    head = f"""<!doctype html><html lang=uk><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>AntiAge · клієнт {ci}</title>{CAB_CSS}"""
    back = f"<div class=nav><a href='/admin?key={AK}'>← кабінет</a></div>"
    row = DB.execute("select src,cat,concern,priority,created from users where chat_id=?", (ci,)).fetchone()
    if not row:
        return head + f"<div class=top><h1>🌿 Клієнт {ci}</h1></div>{back}<p style='padding:14px;color:#93A28C'>Такого клієнта нема в базі.</p></html>"
    src, cat, concern, priority, created = row
    created_s = (DB.execute("select coalesce(datetime(?,'unixepoch','localtime'),'')", (created,)).fetchone()[0] or "")[:16]
    phone = (DB.execute("select phone from orders where chat_id=? and coalesce(phone,'')!='' order by ts desc limit 1", (ci,)).fetchone() or [""])[0]
    tot = (DB.execute("select coalesce(sum(amount),0) from orders where chat_id=? and status=5", (ci,)).fetchone() or [0])[0] or 0
    cur = next(((t, p, nm) for t, p, nm in LVL if tot >= t), None)
    lvl = f"{cur[1]}% «{cur[2]}»" if cur else "рівня ще нема"
    prof = (f"<tr><td>Категорія</td><td>{CAT.get(cat, cat or '—')}</td></tr>"
            f"<tr><td>Турбує</td><td>{CONC.get(concern, concern or '—')}</td></tr>"
            f"<tr><td>Пріоритет</td><td>{PR.get(priority, priority or '—')}</td></tr>"
            f"<tr><td>Джерело</td><td>{SRC.get(src, src or '—')}</td></tr>"
            f"<tr><td>Телефон</td><td>{phone or '—'}</td></tr>"
            f"<tr><td>Зайшов</td><td>{created_s or '—'}</td></tr>"
            f"<tr><td>Викуплено всього</td><td>{money(tot)} грн</td></tr>"
            f"<tr><td>Рівень лояльності</td><td>{lvl}</td></tr>")
    st = lambda s: {5: "викуплено", 6: "скасовано", 13: "скасовано"}.get(s, "в роботі")
    orders = DB.execute("select order_id, amount, status, coalesce(datetime(ts,'unixepoch','localtime'),'') from orders where chat_id=? order by ts desc", (ci,)).fetchall()
    ord_rows = "".join(f"<tr><td>{o[0]}</td><td class=n>{money(o[1])} грн</td><td>{st(o[2])}</td><td class=n>{o[3][:16]}</td></tr>" for o in orders) or "<tr><td>—</td></tr>"
    gifts = DB.execute("select gift, coalesce(datetime(ts,'unixepoch','localtime'),'') from gifts where chat_id=?", (ci,)).fetchall()
    gift_rows = "".join(f"<tr><td>{GIFTU.get(g[0], g[0])}</td><td class=n>{g[1][:16]}</td></tr>" for g in gifts) or "<tr><td>—</td></tr>"
    sent = DB.execute("select key, coalesce(datetime(ts,'unixepoch','localtime'),'') from sent where chat_id=? order by ts", (ci,)).fetchall()
    sent_rows = "".join(f"<tr><td>{KEYU.get(s[0], s[0])}</td><td class=n>{s[1][:16]}</td></tr>" for s in sent if not s[0].startswith('post:')) or "<tr><td>—</td></tr>"
    shelf = DB.execute("select product, category, opened, days, reminded from shelf where chat_id=? order by ts desc", (ci,)).fetchall()
    def shst(o2, d2, r2):
        if not o2: return "не відкрито"
        if r2: return "нагадано докупити"
        return f"лишилось ~{max(int((o2 + (d2 or REPLENISH_DAYS) * DAY - time.time()) / DAY), 0)} дн."
    shelf_rows = "".join(f"<tr><td>{(p or '')[:46]}</td><td>{c or '—'}</td><td>{shst(o2, d2, r2)}</td></tr>" for p, c, o2, d2, r2 in shelf) or "<tr><td>—</td></tr>"
    msgs = DB.execute("select dir, text, coalesce(datetime(ts,'unixepoch','localtime'),'') from msgs where chat_id=? order by ts desc limit 300", (ci,)).fetchall()
    msg_rows = "".join(f"<tr><td class=n style='white-space:nowrap;color:#93A28C'>{m[2][5:16]}</td><td style='white-space:nowrap'>{'→ бот' if m[0]=='out' else '← клієнт'}</td><td>{esc(m[1])[:500]}</td></tr>" for m in msgs) or "<tr><td colspan=3 style='color:#93A28C'>Поки порожньо — логування щойно увімкнено, накопичуватиметься з нових повідомлень.</td></tr>"
    def panel(title, inner, wide=False):
        return f'<section class="p{" wide" if wide else ""}"><h2>{title}</h2>{inner}</section>'
    grid = (panel("Профіль", f"<table>{prof}</table>")
            + panel("Замовлення", f"<table>{ord_rows}</table>")
            + panel("Подарунки", f"<table>{gift_rows}</table>")
            + panel("Отримані автосерії", f"<table>{sent_rows}</table>")
            + panel("🧴 Полиця догляду", f"<table>{shelf_rows}</table>")
            + panel("Історія переписки <small>останні 300</small>", f"<table>{msg_rows}</table>", wide=True))
    top = f"<div class=top><h1>🌿 Клієнт {ci}</h1><span class=upd>{phone or ''}</span></div>"
    return head + top + back + f"<div class=grid>{grid}</div></html>"

# ---------- NOREPLY nudge: confirm landing + auto-cancel (ported from Mamulya bot.py) ----------
# SalesDrive шле 3 SMS із лінком /confirm на статус 10; бот віддає сторінку, міняє статус і скасовує на 5-й день.
ST_NOREPLY, ST_CONFIRMED, ST_CANCELLED = 10, 2, 13
AA_SAJTS = {22, 46}  # AntiAge sajt-id (з bot.py STORES)
DECLINE_REASONS = [("Вже придбав(ла) в іншому місці", 104),
                   ("Передумав(ла) робити замовлення", 108),
                   ("Товар не підійшов", 107),
                   ("Інша причина", 0)]
REASON_OK = {str(i) for _, i in DECLINE_REASONS if i}

def sd_update(order_id, data):
    body = json.dumps({"id": int(order_id), "data": data}).encode()
    req = urllib.request.Request("https://aleyana.salesdrive.me/api/order/update/", body,
        {"Form-Api-Key": SD_KEY, "Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=20))

esc = lambda s: str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
fmt_uah = lambda n: f"{float(n or 0):,.0f}".replace(",", " ") + " грн"

_CF_CSS = """<meta name=viewport content="width=device-width,initial-scale=1"><style>
*{box-sizing:border-box}body{margin:0;background:#F2F5F1;font-family:-apple-system,Segoe UI,Roboto,sans-serif;color:#22301F}
.wrap{max-width:420px;margin:0 auto;padding:16px}.card{background:#fff;border-radius:16px;border:1px solid #DFE7DB;overflow:hidden}
.hd{padding:20px 18px;border-bottom:1px solid #EEF2EC;text-align:center;font-size:18px;font-weight:700;color:#4E7A63}
.bd{padding:18px}.muted{color:#93A28C;font-size:13px}
.ord{background:#F6F9F5;border-radius:12px;padding:12px 14px;margin:10px 0 16px}
.ord .r{display:flex;justify-content:space-between;font-size:13px;padding:3px 0;color:#4a5a44}.ord .pr{white-space:nowrap;padding-left:10px}
.ord .tot{display:flex;justify-content:space-between;font-size:15px;font-weight:700;border-top:1px solid #E4EBE0;margin-top:6px;padding-top:8px}
.q{font-size:17px;font-weight:600;margin:0 0 14px}
.bp{display:block;width:100%;height:54px;border:0;border-radius:12px;background:#4E7A63;color:#fff;font-size:16px;font-weight:600;text-decoration:none;text-align:center;line-height:54px;margin-bottom:12px;cursor:pointer}
.bs{display:block;width:100%;height:44px;border:1px solid #DFE7DB;border-radius:10px;background:#fff;color:#5F7057;font-size:14px;text-decoration:none;text-align:center;line-height:44px;margin-bottom:10px}
.bg{display:block;width:100%;height:44px;line-height:44px;text-align:center;color:#93A28C;font-size:14px;text-decoration:none;border:1px solid #EEF2EC;border-radius:10px;background:#fff;cursor:pointer;list-style:none}
.bg::-webkit-details-marker{display:none}
.ok{text-align:center;padding:26px 18px}.ok .ic{width:60px;height:60px;border-radius:50%;background:#E6F3EC;color:#4E7A63;font-size:30px;line-height:60px;margin:0 auto 14px}
.ok.gray .ic{background:#F0F0F0;color:#999}
.ft{padding:12px 18px;border-top:1px solid #EEF2EC;font-size:13px;color:#93A28C;text-align:center}.ft a{color:#4E7A63;text-decoration:none}
</style>"""

def _shell(inner):
    return ("<!doctype html><html lang=uk><head><meta charset=utf-8><title>AntiAge Cosmetics</title>" + _CF_CSS +
            "</head><body><div class=wrap><div class=card><div class=hd>🌿 AntiAge Cosmetics</div>" + inner +
            '<div class=ft>Питання? <a href="' + SITE + '">antiagecosmetics.com.ua</a></div></div></div></body></html>').encode()

def _ord_rows(o):
    rows = ""
    for p in (o.get("products") or []):
        nm = (p.get("text") or "").strip()
        if not nm or nm.upper() == "КУПОН": continue
        qty = float(p.get("amount") or 1); unit = float(p.get("price") or p.get("costPerItem") or 0)
        rows += '<div class=r><span>%s%s</span><span class=pr>%s</span></div>' % (
            esc(nm), (" ×%g" % qty if qty != 1 else ""), fmt_uah(unit * qty) if unit > 0 else "")
    return rows or '<div class=r><span>Замовлення</span></div>'

def confirm_page(o):
    oid = o.get("id")
    dest = esc(o.get("shipping_address") or o.get("adresaDostavki") or "")
    deliv = ('<div class=muted style="margin-top:8px">🚚 %s</div>' % dest) if dest else ""
    reasons = "".join('<a class=bs href="/confirm?order=%s&do=decline&r=%d">%s</a>' % (oid, rid, esc(txt))
                      for txt, rid in DECLINE_REASONS)
    inner = (
        '<div class=bd><div class=muted>Замовлення</div>'
        '<div style="font-size:20px;font-weight:600;margin:2px 0 4px">№ %s</div>'
        '<div class=ord>%s<div class=tot><span>Разом</span><span>%s</span></div>%s</div>'
        '<p class=q>Підтверджуєте замовлення?</p>'
        '<a class=bp href="/confirm?order=%s&do=confirm">Так, підтверджую</a>'
        '<details><summary class=bg>Замовлення не актуальне</summary><div style="margin-top:8px">%s</div></details>'
        '</div>'
    ) % (oid, _ord_rows(o), fmt_uah(o.get("paymentAmount")), deliv, oid, reasons)
    return _shell(inner)

def done_page(kind):
    if kind == "confirmed":
        inner = ('<div class="ok"><div class=ic>✓</div><p style="font-size:18px;font-weight:600;margin:0 0 6px">Дякуємо, підтверджено</p>'
                 '<p class=muted style="line-height:1.6">Готуємо ваше замовлення до відправки 💛</p></div>')
    else:
        inner = ('<div class="ok gray"><div class=ic>♡</div><p style="font-size:18px;font-weight:600;margin:0 0 6px">Дякуємо за відповідь</p>'
                 '<p class=muted style="line-height:1.6;margin-bottom:18px">Будемо раді бачити вас згодом 💛</p>'
                 '<a class=bp href="%s/?utm_source=confirm&utm_medium=winback">Завітати в магазин</a></div>' % SITE)
    return _shell(inner)

def info_page(text):
    return _shell('<div class="ok gray"><div class=ic>•</div><p class=muted style="line-height:1.6">%s</p></div>' % esc(text))

def mark_recovered(oid, o):
    try:
        if DB.execute("select 1 from noreply where order_id=?", (str(oid),)).fetchone():
            DB.execute("insert or ignore into recovered values(?,?,?)", (str(oid), time.time(), float(o.get("paymentAmount") or 0))); DB.commit()
    except Exception as e: print("recovered", e)

def handle_confirm(oid, do, reason):
    try: o = sd_order(oid)
    except Exception as e:
        print("sd_order", e); return info_page("Не вдалось відкрити замовлення. Спробуйте пізніше.")
    if not o: return info_page("Замовлення не знайдено.")
    st = int(o.get("statusId") or 0)
    if st in (ST_CONFIRMED, 3, 4, 5, 11, 16): return done_page("confirmed")  # вже підтверджено/в роботі/викуплено
    if st in (ST_CANCELLED, 6, 7, 8, 15): return info_page("Це замовлення вже закрите. Якщо це помилка — напишіть нам.")
    if do == "confirm":
        sd_update(oid, {"statusId": ST_CONFIRMED}); mark_recovered(oid, o); return done_page("confirmed")
    if do == "decline":
        data = {"statusId": ST_CANCELLED}
        if reason in REASON_OK: data["rejectionReasonId"] = int(reason)
        sd_update(oid, data); return done_page("declined")
    return confirm_page(o)

def auto_cancel_noreply():
    # NOREPLY 5+ днів без реакції (день після фінальної SMS) -> Скасовано, причина «Немає відповіді» (102)
    now = time.time()
    for (oid,) in DB.execute("select order_id from noreply where ?-ts >= ?", (now, 5 * DAY)).fetchall():
        try:
            o = sd_order(oid)
            if o and int(o.get("statusId") or 0) == 10:  # перевіряємо живий статус — не чіпаємо підтверджені
                sd_update(oid, {"statusId": ST_CANCELLED, "rejectionReasonId": 102})
            DB.execute("delete from noreply where order_id=?", (oid,)); DB.commit()
        except Exception as e: print("auto_cancel", oid, e)

HTTPServer.allow_reuse_address = True
class Hook(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or b"{}"))
        o = body.get("data", body)
        if isinstance(o, list): o = o[0]
        try:
            oid = str(o.get("id")); status = int(o.get("statusId") or 0)
            phone = norm_phone((o.get("contacts") or [{}])[0].get("phone", [""])[0]) if isinstance(o.get("contacts"), list) else ""
            row = DB.execute("select chat_id, replenish from orders where order_id=?", (oid,)).fetchone()
            if row:
                cid = row[0]
                if status == 5 and not row[1]:
                    DB.execute("update orders set status=5, replenish=? where order_id=?", (time.time() + REPLENISH_DAYS * DAY, oid))
                    send(cid, "Замовлення отримано 🎉 Дякуємо! Гарного догляду 💛")
                    DB.execute("insert or ignore into sent values(?,?,?)", (cid, f"sold:{oid}", time.time()))
                    if not tier_up(cid, phone):
                        ll = level_line(phone)
                        if ll: send(cid, ll)
                    gift_menu(cid)
                    shelf_prompt(cid, seed_shelf(cid, oid, sd_order(oid)))
                elif status in (6, 13):
                    DB.execute("update orders set replenish=0 where order_id=?", (oid,))
                DB.commit()
        except Exception as e: print("hook", e)
        # NOREPLY-трекінг для авто-скасування (усі AntiAge-замовлення, не лише бот-клієнти)
        try:
            _oid = str(o.get("id")); _st = int(o.get("statusId") or 0); _sajt = int(o.get("sajt") or 0)
            if _st == ST_NOREPLY and _sajt in AA_SAJTS:
                DB.execute("insert or ignore into noreply values(?,?)", (_oid, time.time()))
            else:
                DB.execute("delete from noreply where order_id=?", (_oid,))
            DB.commit()
        except Exception as e: print("noreply-track", e)
        self.send_response(200); self.end_headers()

    def do_GET(self):
        from urllib.parse import urlparse, parse_qs
        u = urlparse(self.path)
        if u.path == "/dbdump":  # consistent SQLite snapshot for server migration; Bearer ADMIN_KEY only
            ak = os.environ.get("ADMIN_KEY", "")
            if not ak or self.headers.get("Authorization", "") != f"Bearer {ak}":
                self.send_response(403); self.end_headers(); return
            import tempfile
            with tempfile.NamedTemporaryFile(suffix=".db") as tf:
                dst = sqlite3.connect(tf.name); DB.backup(dst); dst.close()
                data = open(tf.name, "rb").read()
            self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data); return
        if u.path == "/stats.json" and parse_qs(u.query).get("key", [""])[0] == os.environ.get("ADMIN_KEY", ""):
            n = lambda q: DB.execute(q).fetchone()[0]
            data = {
                "bot": "AntiAge",
                "users": n("select count(*) from users"),
                "quiz_done": n("select count(*) from sent where key='quiz_done'"),
                "categories": dict(DB.execute("select cat, count(*) from users where cat!='' group by cat").fetchall()),
                "orders": n("select count(*) from orders"),
                "orders_sold": n("select count(*) from orders where status=5"),
                "gifts_chosen": n("select count(*) from gifts"),
                "gifts_by_type": dict(DB.execute("select gift, count(*) from gifts group by gift").fetchall()),
                "replenish_pending": n("select count(*) from orders where replenish>0"),
                "replenish_sent": n("select count(*) from sent where key='replenish'"),
                "cross_sent": n("select count(*) from sent where key='cross'"),
                "sources": dict(DB.execute("select coalesce(nullif(src,''),'direct'), count(*) from users group by 1").fetchall()),
                "ts": int(time.time()),
            }
            self.send_response(200); self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*"); self.end_headers()
            self.wfile.write(json.dumps(data, ensure_ascii=False).encode()); return
        if u.path == "/admin" and parse_qs(u.query).get("key", [""])[0] == os.environ.get("ADMIN_KEY", ""):
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers()
            self.wfile.write(admin_page().encode()); return
        if u.path == "/client" and parse_qs(u.query).get("key", [""])[0] == os.environ.get("ADMIN_KEY", ""):
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers()
            self.wfile.write(client_page(parse_qs(u.query).get("id", [""])[0]).encode()); return
        if u.path == "/confirm":  # публічний: підтвердження замовлення з NOREPLY-SMS
            qp = parse_qs(u.query)
            oid = qp.get("order", [""])[0]; do = qp.get("do", [""])[0]; r = qp.get("r", [""])[0]
            body = handle_confirm(oid, do, r) if oid.isdigit() else info_page("Некоректне посилання.")
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(body); return
        self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
    def log_message(self, *a): pass

if __name__ == "__main__":
    threading.Thread(target=poll, daemon=True).start()
    threading.Thread(target=cron, daemon=True).start()
    HTTPServer(("0.0.0.0", int(os.environ.get("PORT", 8080))), Hook).serve_forever()
