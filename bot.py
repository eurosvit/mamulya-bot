"""Mamulya TG-бот лояльності. Тільки stdlib: long-polling Telegram + HTTP-вебхук SalesDrive + sqlite.
ENV: BOT_TOKEN, SALESDRIVE_KEY, MEDUSA_URL, MEDUSA_KEY, DILA_CODE, BOT_NAME, PORT
"""
import html, json, os, re, sqlite3, threading, time, urllib.request, urllib.parse, urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
os.environ["TZ"] = "Europe/Kyiv"
try: time.tzset()
except Exception: pass

from rules import infer_stage, gifts_for, LIFECYCLE, STAGE_RULES, GIFTS, TEXTS as T, STAGE_PITCH
from emails import (order_memo_html, memo_category, MEMO_SUBJECT, delivered_html, DELIVERED_SUBJECT,
                    payment_html, payment_subject, iban_ok)

TOKEN = os.environ["BOT_TOKEN"]
API = f"https://api.telegram.org/bot{TOKEN}/"
BOT_NAME = os.environ.get("BOT_NAME", "mamulya_bot")
DILA_CODE = os.environ.get("DILA_CODE", "667562")
DB = sqlite3.connect(os.environ.get("DB", "bot.db"), check_same_thread=False)
DB.executescript("""
create table if not exists orders(order_id text primary key, phone text, items text, ts real);
create table if not exists customers(chat_id integer primary key, order_id text, phone text, stage text, dob text, created real, picked int default 0);
create table if not exists gifts(chat_id int, gift text, ts real);
create table if not exists coupons(code text primary key, chat_id int, expires real, reminded int default 0);
create table if not exists sent(chat_id int, key text, ts real, primary key(chat_id,key));
create table if not exists posts(id integer primary key autoincrement, ts real, target text, text text);
create table if not exists legacy(chat_id integer primary key, name text, phone text, added real);
create table if not exists pool(code text primary key, chat_id int, ts real);
create table if not exists names(phone text primary key, name text);
create table if not exists b2b(phone text primary key);
create table if not exists scheduled(id integer primary key autoincrement, run_ts real, seg text, body text, btn text, done int default 0, sent int default 0, total int default 0, img text default '');
create table if not exists sched_excl(sid int, chat_id int, primary key(sid, chat_id));
create table if not exists clicks(pid int, chat_id int, ts real);
create table if not exists maillog(k text primary key, kind text, email text, sent real, opened real default 0, entered real default 0, newuser int default 0);
create table if not exists kpi_cache(store text, ym text, zay int, canc int, decl int, sold int, updated real, ret_num int default 0, ret_den int default 0, seo_sold int default 0, seo_rev int default 0, seo_new int default 0, seo_den int default 0, primary key(store, ym));
create table if not exists blog_rev(slug text primary key, leads int default 0, sold int default 0, amount real default 0, updated real);
create table if not exists ga_cache(name text primary key, data text, updated real);
create table if not exists conv_daily(day text primary key, orders int default 0, sold int default 0, amount real default 0, updated real);
""")
try: DB.execute("alter table orders add column amount real default 0")
except Exception: pass
try: DB.execute("alter table orders add column store text default ''")
except Exception: pass
try: DB.execute("alter table orders add column coupon text default ''")
except Exception: pass
try: DB.execute("alter table customers add column store text default ''")
except Exception: pass
try:  # заплановані до переїзду (04.12) розсилки з фото на старому Render-хості → новий хост
    DB.execute("update scheduled set img=replace(img,'https://mamulya-bot.onrender.com','https://mamulya-bot.memoram.com.ua') where img like 'https://mamulya-bot.onrender.com%'")
except Exception: pass
try: DB.execute("alter table sent add column ts real")
except Exception: pass
try: DB.execute("alter table customers add column bonus int default 0")
except Exception: pass
try: DB.execute("alter table orders add column status int default 0")
except Exception: pass
try: DB.execute("alter table customers add column src text default ''")
except Exception: pass
try: DB.execute("alter table kpi_cache add column ret_num int default 0")
except Exception: pass
try: DB.execute("alter table kpi_cache add column ret_den int default 0")
except Exception: pass
try: DB.execute("alter table maillog add column clicked real default 0")  # клік по кнопці в бот (через /eb)
except Exception: pass
for _c in ("seo_sold", "seo_rev", "seo_new", "seo_den", "seo_sess", "sess_all", "returned"):
    try: DB.execute(f"alter table kpi_cache add column {_c} int default 0")
    except Exception: pass
try: DB.execute("alter table kpi_cache add column canc_amt real default 0")  # сума скасованих замовлень
except Exception: pass
try: DB.execute("alter table kpi_cache add column sold_amt real default 0")  # сума проданих (SOLD) замовлень
except Exception: pass
try: DB.execute("alter table kpi_cache add column bot_n int default 0")  # SOLD-замовлень з бота (utmMedium=bot)
except Exception: pass
try: DB.execute("alter table kpi_cache add column bot_amt real default 0")  # оборот бота (SOLD, utmMedium=bot)
except Exception: pass
try: DB.execute("alter table kpi_cache add column sd_n int default 0")  # SOLD за ДАТОЮ ПРОДАЖУ (paymentDate) — реальна виручка місяця
except Exception: pass
try: DB.execute("alter table kpi_cache add column sd_amt real default 0")  # сума SOLD за датою продажу (paymentDate)
except Exception: pass
DB.execute("create table if not exists recovered(order_id text primary key, ts real, amount real)")  # NOREPLY-повернені (клієнт підтвердив після нуджа)
DB.execute("create table if not exists poll_votes(chat_id int, poll text, option text, custom text default '', ts real, primary key(chat_id,poll))")  # відповіді на опитування
DB.execute("create table if not exists poll_wait(chat_id int primary key, poll text, ts real)")  # очікуємо вільний текст (свій варіант / які товари)
try: DB.execute("alter table scheduled add column img text default ''")
except Exception: pass
try: DB.execute("alter table customers add column blocked real default 0")  # коли заблокував/видалив бота (ts), 0 = активний
except Exception: pass
DB.execute("create table if not exists noreply(order_id text primary key, ts real)")  # коли замовлення зайшло в NOREPLY
DB.execute("create table if not exists spir_ev(kind text, oid text, ts real)")  # трекінг офера спіруліни: open/order/paid
DB.execute("update customers set src='migrate' where coalesce(src,'')='' and chat_id in (select chat_id from legacy)")
DB.execute("update customers set src='sms' where coalesce(src,'')='' and coalesce(order_id,'') not in ('', 'demo', 'web', 'migrate', 'qr')")
DB.execute("update orders set store='Mamulya.lviv' where store='Mamulya'")
DB.execute("update customers set store='Mamulya.lviv' where store='Mamulya'")
DAY = 86400
PREG_FLOW_START = 1792886400  # 2026-10-25: корисні статті (pz1/pz2) — тільки лідам, що зайшли від цієї дати; старих беремо окремою розсилкою
PREG_FLOW_NEW = {"pz1", "pz2"}

# ---------- helpers ----------
# Усі посилання на наші магазини йдуть із міткою джерела: у SalesDrive заведена
# кампанія «Telegram Bot» (utm_source=telegram, utm_medium=bot), і без мітки
# замовлення з бота лягають у «без джерела». Ставимо її тут, у єдиному місці,
# через яке проходить кожне повідомлення, — щоб нове посилання не забулось.
SHOPS = ("znanamama.com.ua", "modnamama.ua", "mamulya.lviv.ua", "antiagecosmetics.com.ua", "lipoland.fun")
UTM = "utm_source=telegram&utm_medium=bot"

def utm(url, amp="&"):
    # amp="&amp;" — для посилань усередині HTML-тексту: Telegram парсить його як HTML
    if not isinstance(url, str) or not url.startswith("http"): return url
    if "utm_source=" in url or not any(h in url for h in SHOPS): return url
    head, sep, frag = url.partition("#")
    return head + (amp if "?" in head else "?") + UTM.replace("&", amp) + sep + frag

def stamp(kw):
    for k in ("text", "caption"):
        if isinstance(kw.get(k), str):
            kw[k] = re.sub(r'href="([^"]+)"', lambda m: 'href="%s"' % utm(m.group(1), "&amp;"), kw[k])
    for row in (kw.get("reply_markup") or {}).get("inline_keyboard") or []:
        for btn in row:
            if btn.get("url"): btn["url"] = utm(btn["url"])
    return kw

def tg(method, **kw):
    req = urllib.request.Request(API + method, json.dumps(stamp(kw)).encode(), {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=30))

KB = {"keyboard": [[{"text": "🎁 Подарунки"}, {"text": "🎟 Мої купони"}],
                   [{"text": "💎 Мій рівень"}, {"text": "🛍 Добірка для малюка"}],
                   [{"text": "💬 Менеджер"}]],
      "resize_keyboard": True, "is_persistent": True}

class BlockedChat(Exception):
    pass

def _blocked(chat_id):
    # заблокував/видалив бота — більше не пишемо (знімається, щойно людина сама щось надішле боту або розблокує)
    try: return bool((DB.execute("select coalesce(blocked,0) from customers where chat_id=?", (chat_id,)).fetchone() or [0])[0])
    except Exception: return False

def send(chat_id, text, buttons=None):
    if _blocked(chat_id): raise BlockedChat(f"chat {chat_id} blocked the bot")
    kw = dict(chat_id=chat_id, text=text, parse_mode="HTML", disable_web_page_preview=True)
    if buttons:  # [[("label","data_or_url"),...]]
        kw["reply_markup"] = {"inline_keyboard": [[
            {"text": t, **({"url": d} if d.startswith("http") else {"callback_data": d})} for t, d in row] for row in buttons]}
    else:
        kw["reply_markup"] = KB  # ponytail: постійна клавіатура на кожному звичайному повідомленні
    try:
        r = tg("sendMessage", **kw)
        # дійшло — якщо раніше був позначений заблокованим, знімаємо (пере-підписався)
        try: DB.execute("update customers set blocked=0 where chat_id=? and blocked!=0", (chat_id,)); DB.commit()
        except Exception: pass
        return r
    except urllib.error.HTTPError as e:
        # 403 = заблокував/деактивований, 400 chat not found = видалив діалог — позначаємо й прокидаємо далі
        if e.code in (403, 400):
            try:
                desc = (e.read() or b"").decode("utf-8", "ignore").lower()
            except Exception:
                desc = ""
            if "blocked" in desc or "deactivated" in desc or "chat not found" in desc or e.code == 403:
                try: DB.execute("update customers set blocked=? where chat_id=? and coalesce(blocked,0)=0", (time.time(), chat_id)); DB.commit()
                except Exception: pass
        raise

def send_photo(chat_id, path, caption):
    # ponytail: multipart руками, щоб не тягнути requests
    b = open(path, "rb").read(); bd = "----mamulya"
    body = (f"--{bd}\r\nContent-Disposition: form-data; name=\"chat_id\"\r\n\r\n{chat_id}\r\n"
            f"--{bd}\r\nContent-Disposition: form-data; name=\"parse_mode\"\r\n\r\nHTML\r\n"
            f"--{bd}\r\nContent-Disposition: form-data; name=\"caption\"\r\n\r\n{caption}\r\n"
            f"--{bd}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"qr.png\"\r\nContent-Type: image/png\r\n\r\n").encode() + b + f"\r\n--{bd}--\r\n".encode()
    req = urllib.request.Request(API + "sendPhoto", body, {"Content-Type": f"multipart/form-data; boundary={bd}"})
    return json.load(urllib.request.urlopen(req, timeout=30))

def send_photo_url(chat_id, photo_url, caption, buttons=None):
    if _blocked(chat_id): raise BlockedChat(f"chat {chat_id} blocked the bot")
    # ponytail: фото/гіф/відео за URL — Telegram сам тягне; .gif та .mp4 шлемо як анімацію (автоплей, без звуку), інакше фото
    # старий хост Render спить і віддає HTML «waking up» замість картинки → Telegram відхиляє фото для всіх; беремо файл з нового хоста
    photo_url = re.sub(r"^https?://mamulya-bot\.onrender\.com", "https://mamulya-bot.memoram.com.ua", photo_url or "")
    is_anim = photo_url.lower().split("?")[0].endswith((".gif", ".mp4"))
    method = "sendAnimation" if is_anim else "sendPhoto"
    kw = dict(chat_id=chat_id, caption=caption[:1024], parse_mode="HTML")
    kw["animation" if is_anim else "photo"] = photo_url
    if buttons:
        kw["reply_markup"] = {"inline_keyboard": [[
            {"text": t, **({"url": d} if d.startswith("http") else {"callback_data": d})} for t, d in row] for row in buttons]}
    r = tg(method, **kw)
    if len(caption) > 1024:  # підпис обрізався — дошлемо хвіст окремим повідомленням
        send(chat_id, caption[1024:])
    return r

MAIL_FROM = os.environ.get("MAIL_FROM", "Mamulya.lviv <info@mamulya.lviv.ua>")
MAIL_REPLY = os.environ.get("MAIL_REPLY", "mamulyashopping@gmail.com")  # куди йдуть відповіді клієнтів

LAST_MAIL_ERR = ""

# ponytail: виправляємо ТІЛЬКИ явні, неіснуючі-як-домен описки ДО відправки (gmaill.com → баунс).
# Словник, а не евристика відстані: та зачіпала б реальні домени (ymail.com Yahoo → gmail.com = мис-сенд). Дописати новий варіант — рядок сюди.
MAIL_TYPO = {
    "gmaill.com": "gmail.com", "gmai.com": "gmail.com", "gmial.com": "gmail.com", "gmil.com": "gmail.com",
    "gmal.com": "gmail.com", "gmali.com": "gmail.com", "gmaul.com": "gmail.com", "gnail.com": "gmail.com",
    "gmails.com": "gmail.com", "gmaik.com": "gmail.com", "gmaail.com": "gmail.com",
    "gmail.co": "gmail.com", "gmail.con": "gmail.com", "gmail.cm": "gmail.com", "gmail.om": "gmail.com",
    "gmail.comm": "gmail.com", "gmail.ocm": "gmail.com", "gmailc.om": "gmail.com", "gmail.ua": "gmail.com",
    "ukr.ne": "ukr.net", "ukr.nt": "ukr.net", "ukr.met": "ukr.net", "ukrr.net": "ukr.net",
    "outlok.com": "outlook.com", "hotmai.com": "hotmail.com",
    "hotmial.com": "hotmail.com", "hotmaill.com": "hotmail.com", "yaho.com": "yahoo.com", "iclod.com": "icloud.com",
    "ymail.com": "gmail.com",  # за рішенням Яни: у нашій базі це описка gmail, не реальний Yahoo
}

def fix_email(addr):
    addr = (addr or "").strip()
    if "@" not in addr: return addr
    local, _, dom = addr.rpartition("@")
    fixed = MAIL_TYPO.get(dom.lower().strip())
    return f"{local}@{fixed}" if fixed else addr

assert fix_email("kseniasaulak@gmaill.com") == "kseniasaulak@gmail.com"
assert fix_email("a@gmial.com") == "a@gmail.com" and fix_email("a@ukr.ne") == "a@ukr.net"
assert fix_email("a@gmail.com") == "a@gmail.com" and fix_email("a@ymail.com") == "a@gmail.com"
assert fix_email("a@mycompany.com") == "a@mycompany.com" and fix_email("bad") == "bad"

MX_CACHE = {}  # домен -> чи є поштові сервери (щоб не питати DNS щоразу)
def domain_has_mx(dom):
    # перевіряємо через Cloudflare DoH: є MX або A → домен приймає пошту. Нема — гарантований баунс.
    dom = (dom or "").lower().strip()
    if not dom: return False
    if dom in MX_CACHE: return MX_CACHE[dom]
    try:
        for typ in ("MX", "A"):
            req = urllib.request.Request(f"https://cloudflare-dns.com/dns-query?name={urllib.parse.quote(dom)}&type={typ}",
                                         headers={"accept": "application/dns-json", "User-Agent": "mamulya-bot"})
            if json.load(urllib.request.urlopen(req, timeout=6)).get("Answer"):
                MX_CACHE[dom] = True; return True
        MX_CACHE[dom] = False; return False
    except Exception as e:
        print("mx-check", dom, e); return True  # fail-open: на збої DNS не блокуємо відправку

def send_email(to, subject, html):
    # транзакційний лист через Resend; тихо вимкнено, якщо нема RESEND_API_KEY
    global LAST_MAIL_ERR
    orig = to; to = fix_email(to)
    if to != orig: print("email-fixed", orig, "->", to)  # лог, щоб можна було поправити й у SalesDrive
    key = os.environ.get("RESEND_API_KEY", "")
    if not key or "@" not in (to or ""):
        LAST_MAIL_ERR = "no key or bad email"; return False
    dom = to.rpartition("@")[2]
    if not domain_has_mx(dom):  # мертвий/опечатаний домен — не шлемо, щоб не ловити баунс
        LAST_MAIL_ERR = f"skip: домен без пошти ({dom})"; print("email-skip-nomx", to); return False
    data = json.dumps({"from": MAIL_FROM, "to": [to], "reply_to": MAIL_REPLY, "subject": subject, "html": html}).encode()
    req = urllib.request.Request("https://api.resend.com/emails", data=data,
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                                          "User-Agent": "Mozilla/5.0 (mamulya-bot)", "Accept": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=20); LAST_MAIL_ERR = ""; return True
    except urllib.error.HTTPError as e:
        LAST_MAIL_ERR = f"{e.code}: {e.read().decode('utf-8','ignore')[:300]}"; print("resend", LAST_MAIL_ERR); return False
    except Exception as e:
        LAST_MAIL_ERR = str(e); print("resend", e); return False

def np_track(ttn):
    # статус посилки з публічного API Нової Пошти (ключ не потрібен)
    try:
        data = json.dumps({"apiKey": "", "modelName": "TrackingDocument", "calledMethod": "getStatusDocuments",
                           "methodProperties": {"Documents": [{"DocumentNumber": ttn}]}}).encode()
        req = urllib.request.Request("https://api.novaposhta.ua/v2.0/json/", data=data,
                                     headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0 (mamulya-bot)"})
        r = json.load(urllib.request.urlopen(req, timeout=15))
        return (r.get("data") or [{}])[0] if r.get("success") and r.get("data") else {}
    except Exception as e:
        print("np_track", e); return {}

def track_page(ttn, d):
    esc = lambda s: str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    status = esc(d.get("Status"))
    city = esc(d.get("CityRecipient") or d.get("WarehouseRecipient"))
    wh = esc(d.get("WarehouseRecipient"))
    sched = esc((d.get("ScheduledDeliveryDate") or "")[:10])
    actual = esc((d.get("ActualDeliveryDate") or "")[:16])
    nplink = "https://novaposhta.ua/tracking/"
    if status:
        rows = f'<div class=st>{status}</div>'
        if wh: rows += f'<div class=row><span>Куди</span><b>{wh}</b></div>'
        if actual: rows += f'<div class=row><span>Отримано</span><b>{actual}</b></div>'
        elif sched: rows += f'<div class=row><span>Орієнтовна доставка</span><b>{sched}</b></div>'
        body = rows
    else:
        body = ('<div class=st>Статус ще готується</div>'
                '<p class=muted>Нова Пошта ще обробляє відправлення — зазвичай статус зʼявляється протягом кількох годин після відправки. Спробуйте трохи пізніше.</p>')
    return f"""<!doctype html><html lang=uk><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>Відстеження · Mamulya.lviv</title>
<style>:root{{color-scheme:light}}body{{margin:0;background:#f4ece9;font-family:-apple-system,'Segoe UI',Roboto,Arial,sans-serif;color:#3a2f34}}
.wrap{{max-width:440px;margin:0 auto;padding:22px 16px}}.card{{background:#fff;border-radius:18px;padding:24px 22px;box-shadow:0 2px 14px rgba(140,90,110,.1);text-align:center}}
img.logo{{width:170px;max-width:60%;height:auto;margin-bottom:6px}}.h{{font-size:15px;color:#9a8b90;margin:6px 0 2px}}
.ttn{{font-size:22px;font-weight:700;letter-spacing:1px;margin-bottom:8px}}
.cp{{background:#fff;border:1.5px solid #E05A50;color:#E05A50;font-size:13px;font-weight:600;padding:7px 16px;border-radius:9px;cursor:pointer;margin-bottom:14px}}
.st{{display:inline-block;background:#FCEBEA;color:#E05A50;font-weight:700;font-size:16px;padding:10px 18px;border-radius:12px;margin:4px 0 14px}}
.row{{display:flex;justify-content:space-between;gap:12px;text-align:left;border-top:1px solid #f0e2de;padding:10px 2px;font-size:14px}}
.row span{{color:#9a8b90}}.row b{{text-align:right;max-width:62%}}.muted{{color:#9a8b90;font-size:13.5px;line-height:1.6}}
a.btn{{display:inline-block;margin-top:18px;background:#E05A50;color:#fff;text-decoration:none;font-size:14px;font-weight:600;padding:12px 22px;border-radius:10px}}
.ft{{text-align:center;color:#a99ba0;font-size:12px;margin-top:16px}}</style></head>
<body><div class=wrap><div class=card>
<img class=logo src="https://mamulya.lviv.ua/uploads/images/logo-mamulya-lviv.png" alt="Mamulya.lviv">
<div class=h>📦 Ваша посилка · ТТН</div><div class=ttn>{esc(ttn)}</div>
<button class=cp type=button onclick="cp()">📋 Копіювати номер</button>
<script>function cp(){{navigator.clipboard.writeText('{esc(ttn)}').then(function(){{var b=document.querySelector('.cp');var o=b.textContent;b.textContent='Скопійовано ✓';setTimeout(function(){{b.textContent=o}},1500)}})}}</script>
{body}
<div><a class=btn href="{nplink}">Детальніше на Новій Пошті</a></div>
</div><div class=ft>Mamulya.lviv · турботливий магазин для мам 💗</div></div></body></html>"""

def norm_phone(p):
    d = "".join(c for c in str(p) if c.isdigit())
    return "380" + d[-9:] if len(d) >= 9 else d

def create_coupon(chat_id):
    req = urllib.request.Request("https://api.modnamama.ua/api/promos/issue", b"{}",
                                 {"Content-Type": "application/json", "x-secret": os.environ.get("MM_SECRET", "")})
    r = json.load(urllib.request.urlopen(req, timeout=20))
    code = r["code"]; exp = time.time() + 30 * DAY
    DB.execute("insert into coupons values(?,?,?,0)", (code, chat_id, exp)); DB.commit()
    return code, exp

# Магазин із поля контакту «Магазин» (conmagazin) — для ручних замовлень без «Сайту». Варіанти (id → назва) беремо з meta.fields.
SHOP_OPTS = {"52": "Mamulya"}  # id_52 = Mamulya (див. sd_create_order)
SHOP_DIAG = {}
def _learn_shop_opts(node, depth=0):
    if depth > 4 or not isinstance(node, dict): return
    for k, v in node.items():
        if "magazin" in str(k).lower() and isinstance(v, dict) and isinstance(v.get("options"), list):
            for op in v["options"]:
                if isinstance(op, dict) and op.get("value") is not None:
                    SHOP_OPTS[str(op["value"]).replace("id_", "")] = str(op.get("text") or "")
            SHOP_DIAG["opts_key"] = str(k)
        elif isinstance(v, dict):
            _learn_shop_opts(v, depth + 1)

def _shop_label(text):
    t = (text or "").lower()
    for kw, lab in (("mamul", "Mamulya.lviv"), ("мамул", "Mamulya.lviv"), ("modnamama", "Modnamama"), ("модна", "Modnamama"),
                    ("znana", "Znana Mama"), ("знана", "Znana Mama"), ("lipoland", "Lipoland"), ("ліполенд", "Lipoland"), ("ліполанд", "Lipoland"),
                    ("antiage", "AntiAge"), ("анти", "AntiAge"), ("rozetka", "Rozetka"), ("розетк", "Rozetka")):
        if kw in t: return lab
    return (text or "").strip()

def contact_shop(o, c0):
    raw = None
    for src in (c0 or {}, o):
        for k, v in src.items():
            if "magazin" in str(k).lower() and v not in (None, "", [], {}):
                raw = v; SHOP_DIAG.setdefault("raw", f"{k}={v!r}"[:120]); break
        if raw is not None: break
    if raw is None: return ""
    if isinstance(raw, list): raw = raw[0] if raw else ""
    if isinstance(raw, dict): raw = raw.get("text") or raw.get("name") or raw.get("value") or raw.get("id") or ""
    key = str(raw).replace("id_", "").strip()
    return _shop_label(SHOP_OPTS.get(key) or ("" if key.isdigit() else key))

def product_names(resp):
    try: _learn_shop_opts((resp.get("meta") or {}).get("fields") or {})
    except Exception: pass
    try: return {o["value"]: o["text"] for o in resp["meta"]["fields"]["products"]["options"]}
    except Exception: return {}

def fetch_order(order_id):
    row = DB.execute("select phone,items,store from orders where order_id=?", (order_id,)).fetchone()
    if row: return row[0], json.loads(row[1]), row[2]
    # ponytail: fallback — тягнемо з SalesDrive API, якщо вебхук не встиг
    if os.environ.get("SALESDRIVE_KEY"):
        try:
            req = urllib.request.Request(f"https://aleyana.salesdrive.me/api/order/list/?filter[id][from]={order_id}&filter[id][to]={order_id}",
                                         headers={"Form-Api-Key": os.environ["SALESDRIVE_KEY"]})
            resp = json.load(urllib.request.urlopen(req, timeout=20))
            # лише точний збіг id — ніколи не data[0]: це може бути чуже замовлення
            o = next((r for r in (resp.get("data") or []) if str(r.get("id")) == str(order_id)), None)
            if o:
                ph, it = save_order(o, product_names(resp))
                return ph, it, STORES.get(o.get("sajt"), "")
        except Exception as e: print("salesdrive", e)
    return None, [], ""

STORES = {94: "Mamulya.lviv", 97: "Mamulya.lviv", 134: "Mamulya.lviv", 120: "Modnamama", 150: "Modnamama", 157: "Modnamama", 164: "Znana Mama", 22: "AntiAge", 46: "AntiAge",
          100: "Rozetka", 110: "Rozetka", 145: "Rozetka", 98: "Etsy", 26: "Lipoland (eBay)", 170: "Lipoland", 30: "kolyaska.ua", 39: "happyparents", 76: "Vdomagarno", 82: "Mama_Sling", 111: "Eva.ua"}
MARKETPLACE_FALLBACK = "Hubber та інші маркетплейси"  # усі sajt поза мапою — це Hubber-канали
# ponytail: рахуємо все живе одразу; DECLINED/Повернення/Скасований/TEST/Видалений випадають самі при зміні статусу (вебхук)

BOT_COUPONS = ("FREESHIP", "MAMA150", "MMBOT", "ZNBOT", "LOVE7", "ANTIAGE10")
# ponytail: welcome/промо-коди — діють на будь-яке замовлення, НЕ підпадають під правило «наступне після отриманого»
WELCOME_COUPONS = {"LOVE7"}

def coupon_in(o):
    # ponytail: SalesDrive кладе код по-різному (comment/certificate/payment) — шукаємо у всьому обʼєкті
    blob = json.dumps(o, ensure_ascii=False).upper()
    return next((c for c in BOT_COUPONS if c in blob), None)

def abuse_check(o):
    # ponytail: детекція, не блокування — рішення за менеджером
    try:
        oid = str(o.get("id")); code = coupon_in(o)
        c0 = (o.get("contacts") or [{}])[0] if isinstance(o.get("contacts"), list) else {}
        phone = norm_phone((c0.get("phone") or [""])[0] if c0 else "")
        if not phone: return
        if code and code not in WELCOME_COUPONS:
            prev = DB.execute("select order_id, status from orders where phone=? and order_id!=? and status in (1,2,3,4,10,11) order by ts desc limit 1", (phone, oid)).fetchone()
            # ponytail: SalesDrive шле вебхук на КОЖНУ зміну замовлення — алертимо раз на замовлення (dedup через sent)
            if prev and DB.execute("insert or ignore into sent values(0,?,?)", (f"abuse:{oid}", time.time())).rowcount:
                DB.commit()
                for a in ADMINS: send(a, f"⚠️ <b>Підозра на обхід подарунків</b>\nЗамовлення №{oid} використовує купон <code>{code}</code>, а попереднє №{prev[0]} того ж телефону ({phone}) ще НЕ отримане.\nПеревірте при підтвердженні: купон діє на наступне замовлення після отримання першого.")
        if int(o.get("statusId") or 0) in (6, 13):
            used = DB.execute("select order_id from orders where phone=? and order_id!=?", (phone, oid)).fetchall()
            row = DB.execute("select 1 from orders where order_id=? and status not in (6,7,13,15,8)", (oid,)).fetchone()
            if row and used and coupon_in(o) is None:
                pass  # скасування без купона — не сигнал
    except Exception as e: print("abuse", e)

def save_order(o, names=None):
    c0 = (o.get("contacts") or [{}])[0] if isinstance(o.get("contacts"), list) else {}
    phone = norm_phone((c0.get("phone") or [""])[0] if c0 else o.get("phone", ""))
    full = (str(c0.get("fName") or "") + " " + str(c0.get("lName") or "")).strip()
    if phone and full: DB.execute("insert or replace into names values(?,?)", (phone, full))
    if phone and (c0.get("company") or "").strip(): DB.execute("insert or ignore into b2b values(?)", (phone,))
    names = names or {}
    items = [p.get("name") or names.get(p.get("productId"), "") for p in o.get("products", [])]
    store = STORES.get(int(o.get("sajt") or 0), MARKETPLACE_FALLBACK if o.get("sajt") else "")
    if not store:  # ручне замовлення без «Сайту» — магазин із поля контакту «Магазин»
        try: store = contact_shop(o, c0)
        except Exception as e: print("contact_shop", e)
    # ponytail: справжня дата замовлення з SalesDrive (orderTime), а не момент синку
    ots = time.time()
    raw = str(o.get("orderTime") or o.get("timeEntryOrder") or "")[:19]
    if raw:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try: ots = time.mktime(time.strptime(raw, fmt)); break
            except Exception: pass
    DB.execute("insert or replace into orders(order_id,phone,items,ts,amount,store,status,coupon) values(?,?,?,?,?,?,?,?)", (str(o.get("id")), phone, json.dumps(items, ensure_ascii=False), ots, float(o.get("paymentAmount") or 0), store, int(o.get("statusId") or 0), coupon_in(o) or "")); DB.commit()
    return phone, items

# ---------- gifts ----------
def give(chat_id, gift):
    DB.execute("insert into gifts values(?,?,?)", (chat_id, gift, time.time())); DB.commit()
    if gift == "coupon":
        try:
            code, exp = create_coupon(chat_id)
        except Exception as e:
            print("mm", e)
            DB.execute("delete from gifts where chat_id=? and gift=?", (chat_id, gift)); DB.commit()
            return send(chat_id, "Не вдалось видати код 🙏 Спробуйте інший подарунок або напишіть менеджеру.")
        return send(chat_id, T["gift_coupon"].format(code=code, date=time.strftime("%d.%m", time.localtime(exp))),
                    [[("Обрати на Modnamama", f"https://modnamama.ua/?c={code}")]])
    if gift == "dila":
        send_photo(chat_id, "assets/dila_qr.png", T["gift_dila"].format(code=DILA_CODE))
    elif gift == "znana10":
        body = json.dumps({"prefix": "ZNBOT", "percent": 10, "uses": 1, "days": 30}).encode()
        req = urllib.request.Request("https://znana-stock.memoram.com.ua/api/promos/issue", body,
                                     {"Content-Type": "application/json", "x-secret": os.environ.get("ZNANA_SECRET", "")})
        try:
            r = json.load(urllib.request.urlopen(req, timeout=20))
            code = r["code"]; exp = time.time() + 30 * DAY
            DB.execute("insert into coupons values(?,?,?,0)", (code, chat_id, exp)); DB.commit()
            send(chat_id, T["gift_znana"].format(code=code, date=time.strftime("%d.%m", time.localtime(exp))),
                 [[("На Znana Mama", add_utm("https://znanamama.com.ua/khity", "gift"))]])
        except Exception as e:
            print("znana", e)
            DB.execute("delete from gifts where chat_id=? and gift=?", (chat_id, gift)); DB.commit()
            send(chat_id, "Не вдалось видати код 🙏 Спробуйте інший подарунок або напишіть менеджеру."); return
    elif gift == "antiage":
        code = os.environ.get("ANTIAGE_CODE", "")
        if not code:
            DB.execute("delete from gifts where chat_id=? and gift=?", (chat_id, gift)); DB.commit()
            return send(chat_id, T["gift_mam150_empty"])
        send(chat_id, T["gift_antiage"].format(code=code, desc=os.environ.get("ANTIAGE_DESC", "−10%")),
             [[("На AntiAge Cosmetics", "https://antiagecosmetics.com.ua")]])
    elif gift == "freeship":
        send(chat_id, T["gift_freeship"])
    elif gift == "referral":
        send(chat_id, T["gift_referral"].format(bot=BOT_NAME, chat_id=chat_id))
    elif gift == "mam150":
        # ponytail: Image CMS без API — один статичний код у env; персональні коди, якщо колись зʼявиться API
        code = os.environ.get("MAM150_CODE", "")
        if not code:
            DB.execute("delete from gifts where chat_id=? and gift=?", (chat_id, gift)); DB.commit()
            return send(chat_id, T["gift_mam150_empty"])
        send(chat_id, T["gift_mam150"].format(code=code), [[("На Mamulya", "https://mamulya.lviv.ua")]])

def send_support(chat_id):
    tg("sendMessage", chat_id=chat_id, parse_mode="HTML",
       text=T["support"] + "\n\n📞 Viber: +38 063 632 40 10",
       reply_markup={"inline_keyboard": [
           [{"text": "💬 Telegram", "url": "https://t.me/+380636324010"}],
           [{"text": "💚 WhatsApp", "url": "https://wa.me/380636324010"}],
           [{"text": "❓ Часті питання", "callback_data": "faq"}]]})

def has_sold(phone):
    return bool(phone) and bool(DB.execute("select 1 from orders where phone=? and status=5 limit 1", (phone,)).fetchone())

def level_of(total):
    lvls = [(25000, 10, "Діамант 💎"), (15000, 7, "VIP 👑"), (9000, 5, "Смарт 🧠"), (4500, 3, "Базовий 💙")]
    cur = next(((t, p, n) for t, p, n in lvls if total >= t), None)
    nxt = ([l for l in reversed(lvls) if total < l[0]] or [None])[0]
    return cur, nxt

def show_menu(chat_id, stage):
    picked = DB.execute("select count(*) from gifts where chat_id=?", (chat_id,)).fetchone()[0]
    limit = 2 + (DB.execute("select coalesce(bonus,0) from customers where chat_id=?", (chat_id,)).fetchone() or [0])[0]
    if picked >= limit:
        send(chat_id, T["gifts_done"])
        row = DB.execute("select stage,dob from customers where chat_id=?", (chat_id,)).fetchone()
        if row and not row[1] and row[0] in ("pregnant", "unknown"):
            send(chat_id, T["ask_dob"])
        return
    options = [g for g in gifts_for(stage) if not DB.execute("select 1 from gifts where chat_id=? and gift=?", (chat_id, g["id"])).fetchone()]
    if not os.environ.get("MM_SECRET"):
        options = [g for g in options if g["id"] != "coupon"]
    if not os.environ.get("ZNANA_SECRET"):
        options = [g for g in options if g["id"] != "znana10"]  # ponytail: без секрета кнопку не показуємо
    if not os.environ.get("MAM150_CODE"):
        options = [g for g in options if g["id"] != "mam150"]  # код не заданий — кнопку ховаємо
    if not os.environ.get("ANTIAGE_CODE"):
        options = [g for g in options if g["id"] != "antiage"]
    send(chat_id, T["menu_header"].format(left=2 - picked), [[(g["label"], "gift:" + g["id"])] for g in options])

def znana_api(path, body=None):
    req = urllib.request.Request("https://znana-stock.memoram.com.ua" + path,
                                 json.dumps(body).encode() if body is not None else None,
                                 {"Content-Type": "application/json", "x-secret": os.environ.get("ZNANA_SECRET", "")})
    return json.load(urllib.request.urlopen(req, timeout=30))

def ask_reviews():
    """Просимо відгук у тих, кому замовлення вже доставили. Склад знає, кому
    пора; ми знаємо, в який чат це написати. Кого в боті немає — показуємо
    менеджеру, хай надішле у Viber: таких поки більшість."""
    if not os.environ.get("ZNANA_SECRET"): return
    try: asks = znana_api("/api/reviews/asks?days=10")
    except Exception as e: return print("review asks", e)
    done, manual = [], []
    for a in asks:
        phone = norm_phone(a.get("phone"))
        row = DB.execute("select chat_id from customers where phone=? order by created desc limit 1", (phone,)).fetchone()
        link = f"https://znanamama.com.ua/vidhuk/{a['token']}?utm_source=telegram&utm_medium=bot"
        what = ", ".join(i["name"] for i in a.get("items", [])[:2]) or "замовлення"
        if row:
            try:
                send(row[0], T["zn_review"].format(name=a.get("name") or "Вітаємо", what=what),
                     [[("Залишити відгук", link)]])
                done.append(a["token"])
            except Exception as e: print("review send", e)
        else:
            manual.append(f"{a.get('name') or '—'} {phone}\n{what}\n{link}")
    if manual:
        for adm in ADMINS:
            try: send(adm, "📝 Попросіть відгук (цих людей немає в боті):\n\n" + "\n\n".join(manual[:10]))
            except Exception: pass
        done += [a["token"] for a in asks if not DB.execute(
            "select 1 from customers where phone=?", (norm_phone(a.get("phone")),)).fetchone()]
    if done:
        try: znana_api("/api/reviews/asked", {"tokens": done})
        except Exception as e: print("review asked", e)

# ---------- handlers ----------
def znana_welcome(chat_id):
    """Вітальна знижка з попапа на сайті. Видаємо до покупки й один раз на людину:
    інакше та сама людина назбирає десяток кодів, попросивши посилання ще раз."""
    row = DB.execute("select code, expires from coupons where chat_id=? and code like 'ZNBOT%' and expires>? order by expires desc limit 1",
                     (chat_id, time.time())).fetchone()
    if row:
        code, exp = row
        return send(chat_id, T["zn_welcome_again"].format(code=code, date=time.strftime("%d.%m", time.localtime(exp))),
                    [[("Відкрити магазин зі знижкою", f"https://znanamama.com.ua/?promo={code}")]])
    body = json.dumps({"prefix": "ZNBOT", "percent": 10, "uses": 1, "days": 7, "note": f"tg:{chat_id}"}).encode()
    req = urllib.request.Request("https://znana-stock.memoram.com.ua/api/promos/issue", body,
                                 {"Content-Type": "application/json", "x-secret": os.environ.get("ZNANA_SECRET", "")})
    try:
        r = json.load(urllib.request.urlopen(req, timeout=20))
        code = r["code"]; exp = time.time() + 7 * DAY
        DB.execute("insert into coupons values(?,?,?,0)", (code, chat_id, exp)); DB.commit()
        return send(chat_id, T["zn_welcome"].format(code=code, date=time.strftime("%d.%m", time.localtime(exp))),
                    [[("Відкрити магазин зі знижкою", f"https://znanamama.com.ua/?promo={code}")]])
    except Exception as e:
        print("znana welcome", e)
        return send(chat_id, T["zn_welcome_fail"])


def on_start(chat_id, arg):
    _emailsrc = False
    if arg.startswith("em") and arg[2:].isdigit():  # прийшов у бот із листа «забрали» → лог переходу
        oid = arg[2:]; _emailsrc = True
        newu = 0 if DB.execute("select 1 from customers where chat_id=?", (chat_id,)).fetchone() else 1
        try: DB.execute("update maillog set entered=?, newuser=? where k=? and entered=0", (time.time(), newu, f"d{oid}")); DB.commit()
        except Exception as e: print("mail-entered", e)
        arg = oid  # далі — як звичайний вхід по замовленню
    if arg.startswith("ref"):
        DB.execute("insert or ignore into customers(chat_id,order_id,phone,stage,created) values(?,?,?,?,?)", (chat_id, arg, "", "unknown", time.time())); DB.commit()
        return send(chat_id, T["ref_welcome"], [[("Mamulya", "https://mamulya.lviv.ua"), ("Modnamama −300 грн", "https://modnamama.ua/?c=FRIEND300")]])
    if arg == "znana-welcome":
        return znana_welcome(chat_id)
    if arg[:1] == "c" and arg[1:].isdigit():   # підтвердження замовлення з NOREPLY-нуджа
        return confirm_in_bot(chat_id, arg[1:])
    src = "email" if _emailsrc else ("sms" if arg.isdigit() else (arg or "direct"))  # email / sms / qr / web / migrate / direct
    phone, items, store = fetch_order(arg) if arg.isdigit() else (None, [], "")
    if not phone:
        DB.execute("insert or ignore into customers(chat_id,order_id,phone,stage,created,src) values(?, '', '', 'unknown', ?, ?)", (chat_id, time.time(), src))
        DB.execute("update customers set src=? where chat_id=? and coalesce(src,'')=''", (src, chat_id)); DB.commit()
        if arg == "promo" or arg.startswith("blog_"):  # blog_<slug>: readers from blog articles, src keeps the slug
            return send(chat_id, T["promo_intro"], [
                [("🤰 Для себе — чекаю малюка", "promo:pregnant")],
                [("🤱 Для себе — вже мама", "promo:mama")],
                [("🎁 Купую на подарунок", "promo:gift")],
                [("🏢 Від організації / установи", "promo:org")],
                [("👀 Просто роздивляюсь", "promo:look")]])
        # без замовлення в посиланні — просимо підтвердити номер кнопкою Telegram
        return tg("sendMessage", chat_id=chat_id, parse_mode="HTML",
            text=T["ask_phone"],
            reply_markup={"keyboard": [[{"text": "📱 Підтвердити номер", "request_contact": True}]], "resize_keyboard": True, "one_time_keyboard": True})
    stage = infer_stage(items)
    if phone and DB.execute("select 1 from b2b where phone=?", (phone,)).fetchone(): stage = "b2b"
    old = DB.execute("select order_id, coalesce(bonus,0) from customers where chat_id=?", (chat_id,)).fetchone()
    if old and old[0] and old[0] != arg:
        # повторне замовлення: +1 вибір, купонні подарунки знову доступні (буде новий код)
        DB.execute("update customers set order_id=?, phone=?, stage=?, created=?, store=? where chat_id=?",
                   (arg, phone, stage, time.time(), store, chat_id)); DB.commit()
        total = loyal_total(phone)
        cur, nxt = level_of(total)
        lvl = f"рівень {cur[2]}, ваша постійна знижка {cur[1]}%" if cur else (f"до знижки {nxt[1]}% лишилось {nxt[0]-total:,.0f} грн".replace(",", " ") if nxt else "")
        send(chat_id, T["welcome_repeat"].format(store=store or "нашому магазині", total=f"{total:,.0f}".replace(",", " "), lvl=lvl))
        return send(chat_id, T["gate_repeat"])
    if DB.execute("select 1 from customers where chat_id=?", (chat_id,)).fetchone():
        DB.execute("update customers set order_id=?, phone=?, stage=?, created=?, store=?, src=case when coalesce(src,'')='' then ? else src end where chat_id=?",
                   (arg, phone, stage, time.time(), store, src, chat_id))
    else:
        DB.execute("insert into customers(chat_id,order_id,phone,stage,created,store,src) values(?,?,?,?,?,?,?)", (chat_id, arg, phone, stage, time.time(), store, src))
    DB.commit()
    send(chat_id, T["welcome_store"].format(store=store) if store else T["welcome"])
    if has_sold(phone):
        show_menu(chat_id, stage)
    else:
        send(chat_id, T["gate_first"])
        if stage in ("pregnant", "unknown"):
            send(chat_id, T["ask_dob"])

ADMINS = {int(x) for x in os.environ.get("ADMIN_IDS", "").split(",") if x}

def stage_from_dob(dob):
    try: d, mth, y = map(int, dob.split("."))
    except Exception: return None
    import datetime
    bd = datetime.date(y, mth, d); today = datetime.date.today()
    if bd > today: return "pregnant"
    months = (today - bd).days / 30.44
    return "m0_3" if months < 3 else "m3_6" if months < 6 else "m6_12" if months < 12 else "lipoland"

SHOP_BTN = {"mamulya": ("🛍 На Mamulya.lviv", "https://mamulya.lviv.ua"),
            "modnamama": ("🛍 На Modnamama", "https://modnamama.ua"),
            "znana": ("🛍 На Znana Mama", "https://znanamama.com.ua"),
            "antiage": ("🛍 На AntiAge", "https://antiagecosmetics.com.ua")}
STORE_ARG = {"mamulya": "Mamulya.lviv", "modnamama": "Modnamama", "znana": "Znana Mama"}
SOLD_F = "status not in (6,7,13,15,8)"
# Баланс лояльності. LOYAL_RULE=terms у .env → правило умов програми: лише ОТРИМАНІ (statusId 5) замовлення
# з 5 магазинів (Rozetka, Hubber та інші маркетплейси не рахуються). Без прапорця — як раніше (усі живі статуси, усі магазини).
LOYAL_STORES = ("Mamulya.lviv", "Modnamama", "Znana Mama", "Lipoland", "AntiAge")
LOYAL_TERMS = os.environ.get("LOYAL_RULE", "").strip().lower() == "terms"
_OLD_LOYAL_F = "{a}status not in (6,7,13,15,8)"
_NEW_LOYAL_F = "{a}status=5 and {a}store in (" + ",".join("'%s'" % x for x in LOYAL_STORES) + ")"

def loyal_f(a="", terms=None):
    # SQL-умова «замовлення рахується в баланс»; a — аліас таблиці orders, напр. "o."
    return (_NEW_LOYAL_F if (LOYAL_TERMS if terms is None else terms) else _OLD_LOYAL_F).format(a=a)

def loyal_total(phone, terms=None):
    if not phone: return 0
    return DB.execute(f"select coalesce(sum(amount),0) from orders where phone=? and {loyal_f('', terms)}", (phone,)).fetchone()[0] or 0

def loyal_sums(terms=None):
    return dict(DB.execute(f"select phone, sum(amount) from orders where phone!='' and {loyal_f('', terms)} group by phone"))

# Дозаливка магазину: замовлення, що записались у базу бота без магазину, перечитуємо з SalesDrive за id.
# Повільно (1 запит на 45 с ≈ 80/год, ліміт SalesDrive 100/год), клієнтам нічого не шле, лише оновлює orders через save_order.
STOREFIX = {"running": False, "phones": 0, "done": 0, "orders": 0, "fixed": 0, "errors": 0, "started": 0, "finished": 0, "last": ""}
STOREFIX_PAUSE = 45

def storefix_run():
    # по одному замовленню за id (той самий надійний фільтр, що й у fetch_order); фільтр за телефоном у API не спрацював
    if STOREFIX["running"]: return
    ids = [r[0] for r in DB.execute("select order_id from orders where coalesce(store,'')='' and coalesce(phone,'')!='' and status not in (6,7,13,15,8) order by ts desc")]
    STOREFIX.update(running=True, phones=len(ids), done=0, orders=0, fixed=0, errors=0, started=time.time(), finished=0, last="")
    try:
        for oid in ids:
            for attempt in range(3):
                try:
                    r = sd_get(f"?filter[id][from]={oid}&filter[id][to]={oid}")
                    o = next((x for x in (r.get("data") or []) if str(x.get("id")) == str(oid)), None)
                    if o:
                        c0 = (o.get("contacts") or [{}])[0] if isinstance(o.get("contacts"), list) and o.get("contacts") else None
                        if c0 is not None and isinstance(c0.get("phone"), str):
                            c0["phone"] = [c0["phone"]]  # список замовлень може віддавати телефон рядком, save_order чекає список
                        old_ph = (DB.execute("select phone from orders where order_id=?", (str(oid),)).fetchone() or [""])[0]
                        save_order(o, product_names(r)); STOREFIX["orders"] += 1
                        if old_ph and (DB.execute("select phone from orders where order_id=?", (str(oid),)).fetchone() or [""])[0] != old_ph:
                            DB.execute("update orders set phone=? where order_id=?", (old_ph, str(oid))); DB.commit()  # телефон не псуємо
                        if (DB.execute("select coalesce(store,'') from orders where order_id=?", (str(oid),)).fetchone() or [""])[0]:
                            STOREFIX["fixed"] += 1
                    break
                except urllib.error.HTTPError as e:
                    STOREFIX["errors"] += 1; STOREFIX["last"] = f"{oid}: {e}"[:200]
                    time.sleep(15 * 60)  # ймовірно годинний ліміт SalesDrive — чекаємо й пробуємо ще
                except Exception as e:
                    STOREFIX["errors"] += 1; STOREFIX["last"] = f"{oid}: {e}"[:200]
                    break
            STOREFIX["done"] += 1
            time.sleep(STOREFIX_PAUSE)
    finally:
        STOREFIX.update(running=False, finished=time.time())

def storefix_line():
    f = STOREFIX
    if not f["started"]: return "Дозаливка магазинів ще не запускалась."
    st = "йде" if f["running"] else "завершена " + time.strftime("%d.%m %H:%M", time.localtime(f["finished"]))
    return (f"Дозаливка магазинів: {st} · замовлень перевірено {f['done']}/{f['phones']} · знайдено в SalesDrive {f['orders']} · "
            f"отримали магазин {f['fixed']} · помилок {f['errors']}" + (f" (остання: {f['last']})" if f["last"] else "")
            + f" · поле магазину: {SHOP_DIAG.get('raw', 'не знайдено')} · варіантів: {len(SHOP_OPTS)}")

def loyalcheck_page():
    # read-only звіт: хто змінить рівень, якщо ввімкнути LOYAL_RULE=terms
    AK = os.environ.get("ADMIN_KEY", "")
    old, new = loyal_sums(False), loyal_sums(True)
    nm = dict(DB.execute("select phone, name from names where coalesce(name,'')!=''"))
    in_bot = {r[0] for r in DB.execute("select coalesce(phone,'') from customers where coalesce(phone,'')!=''")}
    rank = {None: 0, "Базовий": 1, "Смарт": 2, "VIP": 3, "Діамант": 4}
    lvl = lambda t: (next((nm_ for th, _, nm_ in LVL if t >= th), None))
    rows, up, down, same = [], 0, 0, 0
    for ph in set(old) | set(new):
        o, n_ = old.get(ph, 0) or 0, new.get(ph, 0) or 0
        lo, ln = lvl(o), lvl(n_)
        if lo == ln: same += 1 if (lo or ln) else 0; continue
        if rank[ln] > rank[lo]: up += 1
        else: down += 1
        rows.append((rank[ln] - rank[lo], ph, o, n_, lo or "—", ln or "—"))
    rows.sort(key=lambda r: (r[0], -r[2]))
    def dropped(ph):  # які замовлення старе правило рахувало, а нове — ні: магазин/статус і сума
        q = f"select coalesce(nullif(store,''),'без магазину'), status, sum(amount) from orders where phone=? and {loyal_f('', False)} and not ({loyal_f('', True)}) group by 1, 2 order by 3 desc"
        return ", ".join(f"{st} (ст.{stt}): {fmt_(a)}" for st, stt, a in DB.execute(q, (ph,))) or "—"
    nostore = DB.execute("select count(*), coalesce(sum(amount),0) from orders where status=5 and coalesce(store,'')=''").fetchone()
    fmt_ = lambda x: f"{x:,.0f}".replace(",", " ")
    body = "".join(f"<tr><td>{ph}</td><td>{nm.get(ph, '—')}</td><td class=n>{fmt_(o)}</td><td class=n>{fmt_(n_)}</td>"
                   f"<td>{lo} → <b>{ln}</b></td><td>{dropped(ph)}</td><td class=n>{'🤖' if ph in in_bot else '—'}</td></tr>" for _, ph, o, n_, lo, ln in rows[:1000])
    state = "УВІМКНЕНО (LOYAL_RULE=terms)" if LOYAL_TERMS else "вимкнено — бот рахує по-старому"
    return f"""<!doctype html><html lang=uk><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Перевірка правила лояльності</title>{CAB_CSS}
<div class=top><h1>💎 Хто змінить рівень за новим правилом</h1><span class=upd style=margin-left:auto><a href="/admin?key={AK}">← до кабінету</a></span></div>
<div class=grid><section class="p wide">
<p>Нове правило: лише отримані замовлення (статус 5) з {", ".join(LOYAL_STORES)}. Зараз: <b>{state}</b>. Звіт нічого не змінює.</p>
<p><b>{storefix_line()}</b></p>
<p>Знизять рівень: <b>{down}</b> · Підвищать: <b>{up}</b> · Рівень не зміниться (з рівнем): <b>{same}</b><br>
Отримані замовлення без магазину (випадуть з балансу): <b>{nostore[0]}</b> на {fmt_(nostore[1])} грн</p>
<table><tr><th>Телефон</th><th>Імʼя</th><th class=n>Зараз, грн</th><th class=n>Нове, грн</th><th>Рівень</th><th>Що не враховано</th><th class=n>Бот</th></tr>{body or '<tr><td>ніхто</td></tr>'}</table>
{'<p>Показано 1000 з ' + str(len(rows)) + '</p>' if len(rows) > 1000 else ''}</section></div></html>"""
SPIR_BANNER = os.environ.get("SPIR_BANNER", "https://mamulya-bot.memoram.com.ua/spir.jpg")  # банер офера (бот віддає сам)
REVIEW_LINK = os.environ.get("REVIEW_LINK", "https://g.page/r/CaKOUgSoR6BJEAE/review")  # пряме посилання на Google-відгук
_SPIR_IMG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "spirulina-offer.jpg")
ALLOWED_HOSTS = ("mamulya.lviv.ua", "modnamama.ua", "znanamama.com.ua", "antiagecosmetics.com.ua", "lipoland.fun")
BASE_URL = os.environ.get("BASE_URL", "https://mamulya-bot.memoram.com.ua").rstrip("/")
# клієнтський редирект кліків: Cloudflare Worker (завжди онлайн), fallback — /r самого бота
# дефолт = Cloudflare Worker (завжди онлайн), щоб клієнтські кнопки НЕ залежали від бота навіть якщо env не заданий
CLICK_BASE = os.environ.get("CLICK_BASE", "").rstrip("/") or "https://mamulya-click.aleyana-vdy-08d.workers.dev"

def add_utm(url, seg):
    # обовʼязкові UTM, щоб SalesDrive бачила замовлення як кампанію «Telegram Bot»
    if not url.startswith("http"): return url
    host = urllib.parse.urlparse(url).hostname or ""
    if host not in ALLOWED_HOSTS: return url  # зовнішні лінки не чіпаємо
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}utm_source=telegram&utm_medium=bot&utm_campaign={seg or 'post'}"

def track_url(url, pid, cid, seg):
    # UTM + редирект через Worker (CLICK_BASE) або /r бота; клієнтський лінк не залежить від рестартів бота
    url = add_utm(url, seg)
    if not url.startswith("http"): return url
    # лінки на сам бот (напр. /spir) чи зовнішні довірені (Google-відгук g.page) не ганяємо
    # через воркер — його allowlist лише наші магазини, інакше він кине на головну.
    host = urllib.parse.urlparse(url).hostname or ""
    if host == (urllib.parse.urlparse(BASE_URL).hostname or "") or host.endswith("g.page") or host.endswith("google.com"):
        return url
    return f"{CLICK_BASE}?p={pid}&c={cid}&u={urllib.parse.quote(url, safe='')}"

def parse_button(body):
    img = None
    if "@img" in body:
        body, _, img = body.partition("@img"); body = body.strip(); img = img.strip() or None
    body = body.replace("\\n", "\n")  # ponytail: щоб у команді можна було писати \n замість реального переносу
    btns = []   # одна або кілька кнопок: "текст || кнопка1 || кнопка2" (кожна: ярлик магазину або «label | url»)
    if "||" in body:
        parts = body.split("||"); body = parts[0].strip()
        for raw in parts[1:]:
            raw = raw.strip()
            if not raw: continue
            if raw.lower() in SHOP_BTN: btns.append(SHOP_BTN[raw.lower()])
            elif "|" in raw:
                lbl, _, url = raw.partition("|"); btns.append((lbl.strip(), url.strip()))
    return body, (btns or None), img

def resolve_ids(seg):
    seg = (seg or "").lower()
    if "~" in seg:   # виключення: A~B = з A прибрати B (напр. all~bought:іпсіт — усі, крім покупців хіпсіта)
        parts = seg.split("~")
        base = set(resolve_ids(parts[0]))
        for p in parts[1:]:
            if p: base -= set(resolve_ids(p))
        return list(base)
    if "+" in seg:   # обʼєднання сегментів: bought:вагітн|годуюч+nobuy
        out = set()
        for part in seg.split("+"):
            if part: out.update(resolve_ids(part))
        return list(out)
    if seg == "postpartum":
        # постпартум/годуючі для офера спіруліни: купили товар для немовляти або годування
        return resolve_ids("bought:годув|слінг|ерго|кокон|прикорм|тарілк|стільч|смоктання")
    if seg.startswith("bought:"):
        # хто купував товар за ключем(ами через |): bought:вагітн|годуюч
        kws = [k for k in seg[7:].split("|") if k]
        if not kws: return []
        conds = " or ".join("o.items like ?" for _ in kws)
        rows = DB.execute(f"select distinct c.chat_id from customers c join orders o on o.phone=c.phone and o.phone!='' where o.{SOLD_F} and ({conds})", [f"%{k}%" for k in kws]).fetchall()
        return [r[0] for r in rows]
    if seg.startswith("bought30:"):
        # купував товар за ключем за ОСТАННІ 30 днів — щоб не слати знижку свіжим покупцям (напр. all~bought30:амин)
        kws = [k for k in seg[9:].split("|") if k]
        if not kws: return []
        cut = int(time.time()) - 30 * 86400
        conds = " or ".join("o.items like ?" for _ in kws)
        rows = DB.execute(f"select distinct c.chat_id from customers c join orders o on o.phone=c.phone and o.phone!='' where o.{SOLD_F} and o.ts>? and ({conds})", [cut] + [f"%{k}%" for k in kws]).fetchall()
        return [r[0] for r in rows]
    if seg == "doman":
        # Картки Домана / Ліполенд: малюки за віком (усі baby-стадії + lipoland) АБО минулі покупці бренду Ліполенд
        rows = DB.execute(f"""select chat_id from customers c where c.stage in ('m0_3','m3_6','m6_12','lipoland')
            or exists(select 1 from orders o where o.phone=c.phone and {SOLD_F}
                and (lower(o.items) like '%lipoland%' or o.items like '%іполенд%' or o.items like '%омана%'))""").fetchall()
        return [r[0] for r in rows]
    if seg.startswith("poll:"):   # хто обрав цю опцію в опитуванні (напр. poll:discount) — для персональних ЧП-розсилок
        opt = seg[5:]
        return [r[0] for r in DB.execute("select chat_id from poll_votes where poll=? and option=?", (BF_POLL, opt))]
    if seg.startswith("lvl:"):   # рівень лояльності (виключна смуга за сумою покупок) — як у блоці «Рівні бази»
        lo, hi = {"diamond": (25000, 1e12), "vip": (15000, 25000), "smart": (9000, 15000),
                  "basic": (4500, 9000), "none": (0.01, 4500)}.get(seg[4:], (None, None))
        if lo is None: return []
        sums = loyal_sums()
        return [cid for cid, ph in DB.execute("select chat_id, coalesce(phone,'') from customers where coalesce(phone,'')!=''") if lo <= sums.get(ph, 0) < hi]
    if seg == "nobuy":
        sql = f"c.phone='' or not exists(select 1 from orders o where o.phone=c.phone and {SOLD_F})"
    elif seg == "vip":
        sql = f"(select coalesce(sum(o.amount),0) from orders o where o.phone=c.phone and {loyal_f('o.')}) >= 15000"
    elif seg == "buyers":
        sql = f"exists(select 1 from orders o where o.phone=c.phone and {SOLD_F})"
    elif seg == "sleeping":
        sql = f"exists(select 1 from orders o where o.phone=c.phone and {SOLD_F}) and not exists(select 1 from orders o where o.phone=c.phone and {SOLD_F} and o.ts > {int(time.time())-60*86400})"
    elif seg == "near":
        # 0 < (поріг наступного рівня − сума) ≤ 1000, тобто вже є покупки й майже рівень
        # виключаємо тих, у кого є замовлення «в дорозі» (оформлене, але ще не отримане) — рано нудити
        conds = " or ".join(f"(tot > {th-1000} and tot < {th})" for th in (4500, 9000, 15000, 25000))
        rows = DB.execute(f"""select chat_id from (
            select chat_id, (select coalesce(sum(o.amount),0) from orders o where o.phone=c.phone and {loyal_f('o.')}) tot
            from customers c
            where not exists(select 1 from orders p where p.phone=c.phone and p.status in (1,2,3,4))
        ) where {conds}""").fetchall()
        return [r[0] for r in rows]
    else:
        sql = None
    if sql:
        return [r[0] for r in DB.execute(f"select chat_id from customers c where {sql}")]
    if seg == "reviewask":  # купили (SOLD) понад тиждень тому — аудиторія під прохання відгуку
        cut = time.time() - 7 * DAY
        return [r[0] for r in DB.execute("select distinct c.chat_id from customers c join orders o on o.phone=c.phone and o.phone!='' where o.status=5 and o.ts<?", (cut,))]
    if seg == "lipoland":   # Lipoland як магазин: усі з lipoland.fun (store) + стадія lipoland
        return [r[0] for r in DB.execute("select chat_id from customers where stage='lipoland' or store='Lipoland'")]
    if seg in LIFECYCLE:
        return [r[0] for r in DB.execute("select chat_id from customers where stage=?", (seg,))]
    if seg in STORE_ARG:
        return [r[0] for r in DB.execute("select chat_id from customers where store=?", (STORE_ARG[seg],))]
    return [r[0] for r in DB.execute("select chat_id from customers")]

def fmt(n): return f"{n:,.0f}".replace(",", " ")

def loyalty_block(total, cur, nxt):
    # персональний блок лояльності для розсилок: є рівень → знижка; близько до наступного → нудж; не наш клієнт → порожньо
    if total <= 0:
        return ""   # не знаємо / ще не клієнт → нічого
    lines = []
    if cur:
        lines.append(f"💎 Ваш рівень — <b>{cur[2]}</b>, постійна знижка <b>{cur[1]}%</b> на всі покупки у наших магазинах.")
        lines.append("<i>Знижка рівня діє на товари без акції та не сумується з іншими знижками.</i>")
    else:
        lines.append(f"🌱 Ваших покупок у нас уже на <b>{fmt(total)} грн</b>.")
    if nxt and (nxt[0] - total) <= 2500:   # лишилось трішки до наступного рівня
        lines.append(f"🔥 До знижки <b>{nxt[1]}%</b> ({nxt[2]}) лишилось всього <b>{fmt(nxt[0]-total)} грн</b> — саме час на подарунки!")
    return "\n".join(lines)

def personalize(body, cid):
    # ponytail: заповнюємо {імя}/{сума}/{залишок}/{рівень}/{поточна}/{лояльність} під кожного; немає токенів — повертаємо як є
    if "{" not in body: return body
    row = DB.execute("select coalesce(phone,'') from customers where chat_id=?", (cid,)).fetchone()
    phone = row[0] if row else ""
    name = ""
    if phone:
        r = DB.execute("select name from names where phone=?", (phone,)).fetchone()
        if r and r[0]: name = r[0].split()[0]
    if not name:
        r = DB.execute("select name from legacy where chat_id=?", (cid,)).fetchone()
        if r and r[0]: name = r[0].split()[0]
    total = loyal_total(phone) if phone else 0
    cur, nxt = level_of(total)
    if name:
        for k in ("{імя}", "{ім'я}", "{name}"): body = body.replace(k, name)
    else:
        # нема імені → без звертання: прибираємо токен (+ кому/пробіл) на початку, решту речення з великої літери
        body = re.sub(r"^\s*\{(?:імя|ім'я|name)\}\s*,?\s*", "", body)
        for k in ("{імя}", "{ім'я}", "{name}"): body = body.replace(k, "")
        body = body.lstrip()
        if body: body = body[0].upper() + body[1:]
    repl = {"{сума}": fmt(total),
            "{залишок}": fmt(nxt[0] - total) if nxt else "0",
            "{рівень}": f"{nxt[1]}%" if nxt else f"{cur[1]}%" if cur else "",
            "{поточна}": f"{cur[1]}%" if cur else "0%",
            "{лояльність}": loyalty_block(total, cur, nxt)}
    for k, v in repl.items(): body = body.replace(k, v)
    body = re.sub(r"\n{3,}", "\n\n", body).strip()   # прибираємо зайві пусті рядки, якщо блок порожній
    return body

def _bcast_send(cid, img, msg, kb):
    # одна повторна спроба на 429 (Telegram rate-limit), з повагою до retry_after
    for attempt in (1, 2):
        try:
            return send_photo_url(cid, img, msg, kb) if img else send(cid, msg, kb)
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt == 1:
                try: ra = json.loads((e.read() or b"{}").decode("utf-8", "ignore")).get("parameters", {}).get("retry_after", 2)
                except Exception: ra = 2
                time.sleep(min(int(ra), 30) + 0.5); continue
            raise

def run_broadcast(seg, body, btn, img=None, exclude=None):
    ids = [c for c in resolve_ids(seg) if not exclude or c not in exclude]
    cur = DB.execute("insert into posts(ts,target,text) values(?,?,?)", (time.time(), seg or "всі", body))
    pid = cur.lastrowid; DB.commit()
    ok = 0
    for cid in ids:
        try:
            msg = personalize(body, cid)
            kb = [[(b[0], track_url(b[1], pid, cid, seg))] for b in btn] if btn else None
            _bcast_send(cid, img, msg, kb)
            ok += 1
            DB.execute("insert or ignore into sent values(?,?,?)", (cid, f"post:{pid}", time.time()))
        except Exception as e: print("bcast", e)
        time.sleep(0.05)   # ponytail: ~20/с, під лімітом Telegram 30/с; без паузи масова розсилка ловила 429 і губила ~30%
    DB.commit()
    return ok, len(ids)

def looks_male(name):
    # укр. жіночі імена майже всі на -а/-я; без імені або жіноче → не чоловік (не виключаємо)
    if not name: return False
    fn = name.strip().split()[0].lower() if name.strip() else ""
    MALE_EXC = {"микита", "ілля", "кузьма", "сава", "хома", "фома", "мина", "лука", "нікіта", "данила"}
    FEM_CONS = {"любов", "адель", "нінель", "рахіль", "ізабель", "мірабель"}
    if not fn: return False
    if fn in MALE_EXC: return True
    if fn in FEM_CONS: return False
    return fn[-1] not in "ая"

def name_of(cid, phone):
    r = (DB.execute("select name from names where phone=?", (phone,)).fetchone() if phone else None)
    if r and r[0]: return r[0]
    r = DB.execute("select name from legacy where chat_id=?", (cid,)).fetchone()
    return (r[0] if r and r[0] else "")

def add_scheduled(arg):
    # парсить "ДД.ММ ГГ:ХХ сегмент текст || кнопка @img url" і ставить у scheduled; повертає (sid, run_ts, seg, cnt)
    m = re.match(r"(\d{1,2})\.(\d{1,2})\s+(\d{1,2}):(\d{2})\s+(\S+)\s+(.+)", arg.strip(), re.S)
    if not m: raise ValueError("format")
    d, mo, hh, mm, seg, rest = m.groups()
    yr = time.localtime().tm_year
    run_ts = time.mktime((yr, int(mo), int(d), int(hh), int(mm), 0, 0, 0, -1))
    if run_ts < time.time(): run_ts = time.mktime((yr + 1, int(mo), int(d), int(hh), int(mm), 0, 0, 0, -1))
    body, btn, img = parse_button(rest.strip())
    cur = DB.execute("insert into scheduled(run_ts,seg,body,btn,img) values(?,?,?,?,?)",
                     (run_ts, seg.lower(), body, "||".join(f"{l}|{u}" for l, u in btn) if btn else "", img or ""))
    DB.commit()
    return cur.lastrowid, run_ts, seg.lower(), len(resolve_ids(seg.lower()))

def on_text(chat_id, text):
    t = text.strip()
    MENU_LABELS = {"🎁 Подарунки", "🎟 Мої купони", "💎 Мій рівень", "🛍 Добірка для малюка", "💬 Менеджер"}
    if t and not t.startswith("/") and t not in MENU_LABELS:  # очікуємо вільний текст опитування?
        pw = DB.execute("select poll from poll_wait where chat_id=?", (chat_id,)).fetchone()
        if pw:
            DB.execute("update poll_votes set custom=? where chat_id=? and poll=?", (t[:500], chat_id, pw[0]))
            DB.execute("delete from poll_wait where chat_id=?", (chat_id,)); DB.commit()
            return send(chat_id, "Дякуємо, записали! 🙌 На Чорну пʼятницю чекайте від нас сюрприз 💗")
    if t == "🎁 Подарунки":
        row = DB.execute("select stage, coalesce(phone,'') from customers where chat_id=?", (chat_id,)).fetchone()
        if not row or not row[1]:
            return send(chat_id, T["gate_nobuy"])
        if not has_sold(row[1]):
            has_any = DB.execute("select 1 from orders where phone=? and status not in (6,7,13,15,8) limit 1", (row[1],)).fetchone()
            return send(chat_id, T["gate_button"] if has_any else T["gate_nobuy"])
        return show_menu(chat_id, row[0])
    if t == "🎟 Мої купони":
        rows = DB.execute("select code,expires from coupons where chat_id=? and expires>?", (chat_id, time.time())).fetchall()
        rows += DB.execute("select code,ts+30*86400 from pool where chat_id=?", (chat_id,)).fetchall()
        if not rows: return send(chat_id, T["coupons_none"])
        return send(chat_id, "\n".join(f"🎟 <code>{c}</code> — до {time.strftime('%d.%m', time.localtime(e))}" for c, e in rows))
    if t == "💎 Мій рівень":
        row = DB.execute("select phone from customers where chat_id=?", (chat_id,)).fetchone()
        if not row or not row[0]: return send(chat_id, "Спершу підтвердіть номер телефону: /start")
        total = loyal_total(row[0])
        cur, nxt = level_of(total)
        msg = f"💎 Ваші покупки в наших магазинах разом: <b>{total:,.0f} грн</b>\n".replace(",", " ")
        msg += f"Рівень: <b>{cur[2]}</b> — постійна знижка {cur[1]}%\n" if cur else "Рівень: на старті програми 🚀\n"
        if nxt: msg += f"До рівня «{nxt[2]}» ({nxt[1]}%) лишилось {nxt[0]-total:,.0f} грн".replace(",", " ")
        else: msg += "Це максимальний рівень — вітаємо! 🎉"
        return send(chat_id, msg)
    if t == "🛍 Добірка для малюка":
        row = DB.execute("select stage from customers where chat_id=?", (chat_id,)).fetchone()
        st = row[0] if row and row[0] in LIFECYCLE else "unknown"
        url = next((u for _, k, _, u, *_ in LIFECYCLE.get(st, []) if u and "modnamama" in u), "https://modnamama.ua")
        return send(chat_id, STAGE_PITCH.get(st, T["stage_link"]) + "\n\nЗібрали все в одному місці 👇", [[("Відкрити добірку", url)]])
    if t == "💬 Менеджер":
        return send_support(chat_id)
    if t.lower() in ("/znana", "znana", "🤍 znana mama"):
        return znana_menu(chat_id)
    if chat_id in ADMINS and t.startswith("/demo"):
        st = (t.split() + ["pregnant"])[1]
        if st not in LIFECYCLE: return send(chat_id, "Стадії: " + ", ".join(LIFECYCLE))
        send(chat_id, f"🔎 Демо для стадії «{STAGE_UA.get(st, st)}». Так це побачить клієнт:")
        DB.execute("insert or replace into customers(chat_id,order_id,phone,stage,created) values(?,?,?,?,?)", (chat_id, "demo", "", st, time.time())); DB.execute("delete from gifts where chat_id=?", (chat_id,)); DB.commit()
        send(chat_id, "Дякуємо за замовлення 💗 Ми підготували подарунки — оберіть два, які вам зараз корисні.")
        show_menu(chat_id, st)
        for days, key, text, url, *rest in LIFECYCLE[st]:
            send(chat_id, f"⏰ <i>через {days} дн:</i>\n{text}", [[(rest[0] if rest else "Подивитись", url)]] if url else None)
        return
    if chat_id in ADMINS and t == "/stats":
        n = lambda q: DB.execute(q).fetchone()[0]
        live = n("select count(*) from coupons where expires>" + str(int(time.time())))
        return send(chat_id, f"👥 Клієнтів у боті: {n('select count(*) from customers')}\n"
            f"🎁 Подарунків видано: {n('select count(*) from gifts')}\n"
            f"🎟 Активних купонів: {live}\n"
            f"🎟 Вільних кодів −150: {n('select count(*) from pool where chat_id is null')}\n"
            f"📦 Замовлень у базі: {n('select count(*) from orders')}")
    if chat_id in ADMINS and t in ("/watch", "/storozh"):
        st, now = WATCH_STATE, time.time()
        if not st["started"]:
            return send(chat_id, "🛡 Сторож <b>не запущений</b> — алертів не буде. Гляньте логи бота в Render.")
        lines = [f"🛡 <b>Сторож сайту Znana</b>",
                 f"працює {int((now - st['started']) / 60)} хв · перевірок: {st['runs']} · остання {int(now - st['last_run'])} с тому",
                 f"кому пишемо: {len(ADMINS)} адмін(и){' — ти в списку' if chat_id in ADMINS else ''}", ""]
        for name, _url, _ok in WATCH:
            c = st["checks"].get(name)
            if not c:
                lines.append(f"▫️ {name} — ще не перевіряв"); continue
            mark = "🟢" if c["good"] else "🔴"
            tail = "" if c["good"] else f" · {c['why']}"
            if c["fail_count"]: tail += f" · провалів: {c['fail_count']}"
            lines.append(f"{mark} {name}{tail}")
        log = st["log"][-10:]
        lines.append("")
        for label, url in (("склад", "https://znana-stock.memoram.com.ua/api/health"),
                           ("сайт", "https://znanamama.com.ua/api/health")):
            try:
                h = json.loads(urllib.request.urlopen(urllib.request.Request(
                    url, headers={"User-Agent": "znana-watchdog"}), timeout=15).read())
                up = int(h.get("upMin") or 0)
                # малий аптайм після тривоги = інстанс перезапускали, причина не в коді сторінки
                mark = " ⚠️ щойно перезапускався" if up < 30 else ""
                lines.append(f"Памʼять ({label}): <b>{h.get('memMb','?')} МБ</b> · аптайм {up} хв{mark}")
            except Exception as e:
                lines.append(f"Памʼять ({label}): не відповів ({str(e)[:40]})")
        lines.append("")
        lines.append("<b>Останні провали:</b>")
        lines += [f"{time.strftime('%d.%m %H:%M', time.localtime(x[0]))} · {x[1]} · {x[2]}" for x in reversed(log)] or ["жодного від старту бота"]
        lines.append("")
        lines.append("Перевірити, чи доходять тривоги: <code>/watchtest</code>")
        return send(chat_id, "\n".join(lines))
    if chat_id in ADMINS and t == "/watchtest":
        # Той самий шлях, яким іде справжня тривога: якщо це повідомлення
        # прийшло всім адмінам — значить алерти працюють.
        ok, bad = [], []
        for a in ADMINS:
            try:
                send(a, "🔴 <b>Znana: тестова тривога</b>\nЦе перевірка — сайт у порядку. Якщо ти це бачиш, справжні алерти теж дійдуть.")
                ok.append(a)
            except Exception as e:
                bad.append(f"{a}: {str(e)[:60]}")
        return send(chat_id, f"Надіслано {len(ok)} з {len(ADMINS)}." + (f"\nНе дійшло: {'; '.join(bad)}" if bad else " Усе гаразд ✅"))
    if chat_id in ADMINS and t == "/testspir":
        send_photo_url(chat_id, SPIR_BANNER, T["spir_offer"], [[("Оформити за 500 грн", BASE_URL + "/spir")]])
        return send(chat_id, "👆 Так виглядатиме авто-офер спіруліни клієнту.\nУвімкнути розсилку всім постпартум: <code>SPIR_OFFER_LIVE=1</code> у Render.")
    if chat_id in ADMINS and t == "/post":
        return send(chat_id, "Розсилка. Формат: <code>/post &lt;сегмент&gt; текст</code>\n\nСегменти:\n• <b>(без сегмента)</b> — усім у боті\n• <b>nobuy</b> — ще без покупок (дотиск до першої)\n• <b>buyers</b> — з покупками\n• <b>vip</b> — рівень VIP+ (від 15 000)\n• <b>sleeping</b> — купували, але тиша 60+ днів\n• <b>near</b> — лишилось ≤1000 грн до наступного рівня\n• <b>doman</b> — малюки за віком + минулі покупці Ліполенд\n• <b>pregnant/m0_3/m3_6/m6_12</b> — за стадією\n• <b>mamulya/modnamama/znana/lipoland</b> — за магазином\n\n<b>Кнопка</b> (необовʼязково): додайте в кінці <code>|| текст | посилання</code> або ярлик магазину <code>|| mamulya</code> (modnamama/znana/antiage).\n<b>Фото</b> (необовʼязково): додайте в кінці <code>@img https://…jpg</code> (після кнопки).\n\n<b>Персоналізація</b> — підставляються під кожного:\n<code>{імя}</code> імʼя (або «Мамо»), <code>{сума}</code> всього покупок, <code>{залишок}</code> грн до наступного рівня, <code>{рівень}</code> % наступного рівня, <code>{поточна}</code> % поточної знижки.\nНапр.: <code>/post near {імя}, лишилось {залишок} грн до знижки {рівень} 💗</code>\n\nПриклади:\n<code>/post nobuy Знижка −7% чекає 💗 || mamulya</code>\n<code>/post doman Новинка! || mamulya @img https://mamulya.lviv.ua/…png</code>\n\n⏰ Запланувати: <code>/schedule 07.10 11:00 nobuy текст || mamulya</code> · список/скасування: <code>/schedule</code>")
    if chat_id in ADMINS and (t == "/schedule" or t.startswith("/schedule ")):
        arg = t[9:].strip()
        if arg.startswith("cancel"):
            try: sid = int(arg.split()[1])
            except Exception: return send(chat_id, "Формат: /schedule cancel &lt;id&gt;")
            DB.execute("delete from scheduled where id=? and done=0", (sid,)); DB.commit()
            return send(chat_id, f"Заплановану розсилку #{sid} скасовано.")
        if not arg:
            rows = DB.execute("select id,run_ts,seg,done,sent,total from scheduled order by run_ts desc limit 20").fetchall()
            if not rows: return send(chat_id, "Запланованих розсилок нема.\nФормат: <code>/schedule 07.10 11:00 nobuy текст || mamulya</code>")
            out = ["⏰ <b>Заплановані розсилки</b>"]
            for sid, rts, seg, done, snt, tot in rows:
                when = time.strftime("%d.%m %H:%M", time.localtime(rts))
                st = f"✅ {snt}/{tot}" if done else "⏳ очікує"
                out.append(f"#{sid} · {when} · {seg or 'всі'} · {st} · текст: <code>/schedule {sid}</code>" + ("" if done else f" · <code>/schedule cancel {sid}</code>"))
            return send(chat_id, "\n".join(out))
        if arg.isdigit():  # /schedule <id> — повний текст запланованої
            r = DB.execute("select run_ts,seg,body,btn,img,done,sent,total from scheduled where id=?", (int(arg),)).fetchone()
            if not r: return send(chat_id, f"Розсилки #{arg} нема.")
            rts, seg, body, btn, img, done, snt, tot = r
            when = time.strftime("%d.%m о %H:%M", time.localtime(rts))
            st = f"✅ надіслано {snt}/{tot}" if done else f"⏳ очікує · ~{len(resolve_ids((seg or '').lower()))} отримувачів"
            head = f"📨 <b>Розсилка #{arg}</b>\n{when} · {seg or 'всі'} · {st}"
            head += f"\n🔘 кнопка: {btn.split('|')[0]}" if btn else ""
            head += "\n🖼 з фото" if img else ""
            return send(chat_id, head + "\n\n<b>Повний текст:</b>\n" + personalize(body, chat_id))
        try:
            sid, run_ts, seg, cnt = add_scheduled(arg)
        except ValueError:
            return send(chat_id, "Формат: <code>/schedule ДД.ММ ГГ:ХХ сегмент текст || кнопка</code>")
        body, btn, img = parse_button(arg.split(" ", 3)[3] if len(arg.split(" ", 3)) > 3 else "")
        when = time.strftime("%d.%m о %H:%M", time.localtime(run_ts))
        prev = personalize(body, chat_id)
        pnote = "\n\n<i>(приклад заповнення — на вашому імені й сумі; кожен отримає свої)</i>" if "{" in body else ""
        return send(chat_id, f"✅ Заплановано #{sid} на <b>{when}</b>\nСегмент: <b>{seg}</b> (~{cnt} отримувачів)" + (" · з кнопкою" if btn else "") + (" · з фото" if img else "") + f"\n\nПревʼю:\n{prev}{pnote}")
    if chat_id in ADMINS and t == "/postold":
        n_ = DB.execute("select count(*) from legacy").fetchone()[0]
        lvl = near = zero = 0
        for (cid,) in DB.execute("select chat_id from legacy"):
            row = DB.execute("select coalesce(phone,'') from legacy where chat_id=?", (cid,)).fetchone()
            ph = norm_phone(row[0]) if row and row[0] else ""
            if not ph: continue
            total = loyal_total(ph)
            cur, nxt = level_of(total)
            if cur: lvl += 1
            elif total == 0: zero += 1
            elif nxt and (nxt[0] - total) <= 1500: near += 1
        return send(chat_id, f"У списку старого бота: {n_}.\n💎 З рівнем (персональний текст про знижку): {lvl}\n📈 «За крок до рівня» (≤1500 грн): {near}\n🌱 Без покупок — текст із LOVE7 на першу: {zero}\n📨 Решта (без телефону) — загальний текст.\n\nЗапуск: /postold go")
    if chat_id in ADMINS and t == "/postold go":
        if not OLD_TOKEN: return send(chat_id, "OLD_BOT_TOKEN не заданий на Render")
        ok = bad = 0
        for (cid,) in DB.execute("select chat_id from legacy"):
            try:
                old_reply(cid); ok += 1
                DB.execute("insert or ignore into sent values(?,?,?)", (cid, "mig1", time.time()))
            except Exception: bad += 1
            time.sleep(0.05)  # ~20 msg/s — під ліміт Telegram
        DB.commit()
        return send(chat_id, f"Міграційна розсилка: доставлено {ok}, недоступні {bad} (заблокували бота — це нормально)")
    if chat_id in ADMINS and t.startswith("/b2b "):
        ph = norm_phone(t.split()[1])
        if DB.execute("select 1 from b2b where phone=?", (ph,)).fetchone():
            DB.execute("delete from b2b where phone=?", (ph,))
            DB.execute("update customers set stage='unknown' where phone=?", (ph,)); DB.commit()
            return send(chat_id, f"🏢 {ph} — позначку «Організація» знято")
        DB.execute("insert or ignore into b2b values(?)", (ph,))
        DB.execute("update customers set stage='b2b' where phone=?", (ph,)); DB.commit()
        return send(chat_id, f"🏢 {ph} — позначено як «Організація»: без вікових розсилок")
    if chat_id in ADMINS and t.startswith("/pool "):
        DB.executemany("insert or ignore into pool(code) values(?)", [(c,) for c in t.split()[1:]]); DB.commit()
        return send(chat_id, f"Додано. У пулі вільних: {DB.execute('select count(*) from pool where chat_id is null').fetchone()[0]}")
    if chat_id in ADMINS and t.startswith("/post"):
        parts = t.split(" ", 2)
        seg = parts[1].lower() if len(parts) > 2 else None
        body = parts[2] if seg else t[5:].strip()
        body, btn, img = parse_button(body)
        ok, total = run_broadcast(seg, body, btn, img)
        return send(chat_id, f"Надіслано {ok}/{total}" + (" (з кнопкою)" if btn else "") + (" (з фото)" if img else ""))
    if t.lower().strip("!. ") in ("подарунок", "це подарунок", "на подарунок", "купувала на подарунок"):
        DB.execute("update customers set stage='unknown', dob='' where chat_id=?", (chat_id,)); DB.commit()
        return send(chat_id, "Зрозуміла 🎁 Вікових порад не надсилатиму — лише найкорисніше зрідка. Подарунки і купони працюють як завжди!")
    digits = "".join(c for c in t if c.isdigit())
    if len(digits) >= 10 and len(digits) <= 13 and not ("." in t or "," in t):
        return on_contact(chat_id, digits)
    if len(t) == 10 and t[2] == "." and t[5] == ".":
        st = stage_from_dob(t)
        if not st: return send(chat_id, "Не розібрала дату 😅 Напишіть у форматі 15.11.2026")
        DB.execute("update customers set dob=?, stage=? where chat_id=?", (t, st, chat_id)); DB.commit()
        return send(chat_id, T["dob_saved"] + "\n" + STAGE_PITCH.get(st, "").split("\n")[0])
    send_support(chat_id)

def on_contact(chat_id, phone):
    ph = norm_phone(phone)
    row = DB.execute("select order_id,items,store from orders where phone=? order by ts desc limit 1", (ph,)).fetchone()
    if not row:
        DB.execute("insert or replace into customers(chat_id,order_id,phone,stage,created) values(?,?,?,?,?)", (chat_id, "", ph, "unknown", time.time())); DB.commit()
        send(chat_id, T["order_missing"])
        return send(chat_id, T["gate_nobuy"])
    items = json.loads(row[1]); stage = infer_stage(items)
    if DB.execute("select 1 from b2b where phone=?", (ph,)).fetchone(): stage = "b2b"
    if DB.execute("select 1 from customers where chat_id=?", (chat_id,)).fetchone():
        DB.execute("update customers set order_id=?, phone=?, stage=?, store=? where chat_id=?", (row[0], ph, stage, row[2] or "", chat_id))
    else:
        DB.execute("insert into customers(chat_id,order_id,phone,stage,created,store) values(?,?,?,?,?,?)", (chat_id, row[0], ph, stage, time.time(), row[2] or ""))
    DB.commit()
    send(chat_id, T["order_found"].format(order_id=row[0], item=items[0][:60]) if items else T["order_missing"])
    src_row = DB.execute("select coalesce(src,'') from customers where chat_id=?", (chat_id,)).fetchone()
    if src_row and src_row[0] == "migrate":
        total = loyal_total(ph)
        cur, nxt = level_of(total)
        t = f"{total:,.0f}".replace(",", " ")
        msg = f"💎 Ваш баланс: <b>{t} грн</b>\n"
        msg += f"Рівень: <b>{cur[2]}</b> — постійна знижка <b>{cur[1]}%</b> діє на всі покупки!" if cur else (f"До знижки {nxt[1]}% лишилось {nxt[0]-total:,.0f} грн".replace(",", " ") if nxt else "")
        send(chat_id, msg)
    if has_sold(ph): show_menu(chat_id, stage)
    else: send(chat_id, T["gate_first"])

# ───────── каталог Znana в боті ─────────
# Кнопка розміру — це одразу посилання в кошик із цим артикулом
# (сайт уміє /checkout?sku=…). Один тап замість «відкрий сайт → знайди →
# обери колір → обери розмір → поклади в кошик».
ZNANA_FEED = "https://znanamama.com.ua/feed/google.xml"
SIZE_ORDER = {"XS": 0, "S": 1, "M": 2, "L": 3, "XL": 4, "2XL": 5, "XXL": 5, "3XL": 6}
_zn = {"at": 0, "cats": {}}

def znana_items():
    """Товари Znana з того самого фіда, який читає Google. Беремо лише те, що
    є на складі: кнопка «купити» на відсутній розмір — найгірше, що можна
    показати. Фід на сайті перебудовується раз на пів години, тож і копію
    тримаємо стільки ж."""
    if _zn["cats"] and time.time() - _zn["at"] < 1800:
        return _zn["cats"]
    req = urllib.request.Request(ZNANA_FEED, headers={"User-Agent": "znana-bot"})
    xml = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")
    groups = {}
    for raw in re.findall(r"<item>.*?</item>", xml, re.S):
        def g(tag):
            m = re.search(r"<%s>(.*?)</%s>" % (tag, tag), raw, re.S)
            return html.unescape(m.group(1)).strip() if m else ""
        if g("g:availability") != "in_stock":
            continue
        sku, size = g("g:id"), g("g:size")
        if not sku:
            continue
        key = (g("g:item_group_id"), g("g:color"))
        it = groups.get(key)
        if not it:
            # у заголовку фіда назва вже з брендом, кольором і розміром — для
            # підпису лишаємо тільки саму назву
            title = g("title").split(", Znana Mama")[0]
            price = (g("g:sale_price") or g("g:price")).replace(" UAH", "").replace(".00", "")
            full = g("g:price").replace(" UAH", "").replace(".00", "")
            it = groups[key] = {"name": title, "colour": g("g:color"), "cat": g("g:product_type"),
                                "price": price, "old": full if g("g:sale_price") else "",
                                "link": g("link"), "img": g("g:image_link"), "sizes": []}
        it["sizes"].append((size, sku))
    cats = {}
    for it in groups.values():
        it["sizes"].sort(key=lambda x: SIZE_ORDER.get(x[0].upper(), 9))
        cats.setdefault(it["cat"] or "Інше", []).append(it)
    _zn["cats"], _zn["at"] = cats, time.time()
    return cats

def znana_menu(chat_id):
    try:
        cats = znana_items()
    except Exception as e:
        print("znana feed", e)
        return send(chat_id, "Каталог зараз не вантажиться 😔 Відкрийте сайт:",
                    [[("Znana Mama", add_utm("https://znanamama.com.ua", "bot-catalog"))]])
    if not cats:
        return send(chat_id, "Зараз нічого немає в наявності — зазирніть трохи пізніше 💛")
    rows = [[(f"{c} · {len(v)}", f"zncat:{c}"[:60])] for c, v in sorted(cats.items(), key=lambda x: -len(x[1]))]
    return send(chat_id, "🤍 <b>Znana Mama</b> — наш пошив для вагітності й годування.\n"
                         "Оберіть розділ, а далі тисніть розмір — товар одразу буде в кошику.", rows)

def znana_cat(chat_id, cat):
    try:
        items = znana_items().get(cat, [])
    except Exception as e:
        print("znana feed", e)
        items = []
    if not items:
        return send(chat_id, "У цьому розділі зараз порожньо. Гляньте інші:", [[("Каталог", "zn")]])
    for it in items[:6]:
        price = f"<b>{it['price']} грн</b>" + (f" <s>{it['old']} грн</s>" if it["old"] else "")
        cap = f"<b>{it['name']}</b>\n{it['colour']}\n{price}\n\nТисніть розмір — і він уже в кошику 👇"
        buy = [(sz or "Купити", add_utm(f"https://znanamama.com.ua/checkout?sku={urllib.parse.quote(sku)}", "bot-catalog"))
               for sz, sku in it["sizes"][:8]]
        rows = [buy[i:i + 4] for i in range(0, len(buy), 4)]
        rows.append([("Докладніше про модель", add_utm(it["link"], "bot-catalog"))])
        try:
            if it["img"]:
                send_photo_url(chat_id, it["img"], cap, rows)
            else:
                send(chat_id, cap, rows)
        except Exception as e:
            print("znana card", e)
    rows = [[("⬅️ Інші розділи", "zn")]]
    if len(items) > 6:
        # показали шість — решту дивляться на сайті, інакше бот сипле
        # двадцятьма фото поспіль
        rows.insert(0, [(f"Ще {len(items) - 6} у цьому розділі",
                         add_utm(items[0]["link"].rsplit("/", 1)[0] + "/catalog", "bot-catalog"))])
    return send(chat_id, "Що далі?", rows)

BF_POLL = "bf2026"
BF_OPTS = {"discount": "💰 Знижка на товари", "delivery": "🚚 Безкоштовна доставка",
           "cert": "🎟 Подарунковий сертифікат", "gift": "🎁 Секретний подарунок (500–1000 грн)",
           "own": "✍️ Свій варіант"}
BF_MSG = ("🖤 <b>Чорна пʼятниця вже близько!</b>\n\n"
          "Хочемо зробити акцію корисною саме для вас. Що було б для вас найкращим подарунком? Тисніть кнопку 👇")
BF_THANKS = ("🖤 Готово, ви в грі! На Чорну пʼятницю зробимо вам пропозицію саме під ваш вибір 💗 "
             "Чекайте від нас звістку на ЧП!")
BF_THANKS_GIFT = ("🎁 Чудовий вибір! На Чорну пʼятницю — <b>секретний подарунок на суму від 500 до 1000 грн</b> "
                  "до замовлення від 1500 грн 💗 Чекайте від нас звістку на ЧП!")

def bf_poll_send(seg):
    # розсилка опитування (callback-кнопки); пропускаємо тих, хто вже відповів — безпечно запускати повторно
    voted = {r[0] for r in DB.execute("select chat_id from poll_votes where poll=?", (BF_POLL,))}
    btns = [[(v, f"bf:{k}")] for k, v in BF_OPTS.items()]
    ids = [c for c in resolve_ids(seg) if c not in voted]
    ok = 0
    for cid in ids:
        try: send(cid, BF_MSG, btns); ok += 1
        except Exception: pass
        time.sleep(0.05)  # ~20 msg/s — під ліміт Telegram
    for a in ADMINS:
        try: send(a, f"📊 Опитування ЧП надіслано: {ok}/{len(ids)} (сегмент: {seg or 'усі'})")
        except Exception: pass

def on_callback(cb):
    chat_id, data = cb["message"]["chat"]["id"], cb["data"]
    tg("answerCallbackQuery", callback_query_id=cb["id"])
    if data.startswith("bf:"):
        opt = data[3:]
        if opt not in BF_OPTS: return
        prev = DB.execute("select option from poll_votes where chat_id=? and poll=?", (chat_id, BF_POLL)).fetchone()
        if prev and prev[0] == opt:   # повторний клік по тому ж — без спаму
            return send(chat_id, "Ваш вибір уже зафіксовано ✅ На ЧП надішлемо саме його 💗")
        DB.execute("insert into poll_votes(chat_id,poll,option,ts) values(?,?,?,?) "
                   "on conflict(chat_id,poll) do update set option=excluded.option, ts=excluded.ts",
                   (chat_id, BF_POLL, opt, time.time()))
        DB.execute("delete from poll_wait where chat_id=?", (chat_id,))   # прибираємо застряглий запит тексту при зміні вибору
        DB.commit()
        thanks = BF_THANKS_GIFT if opt == "gift" else BF_THANKS
        if prev: thanks = "🔄 Оновили ваш вибір — рахується лише останній.\n\n" + thanks
        send(chat_id, thanks)
        if opt in ("discount", "own"):
            DB.execute("insert into poll_wait(chat_id,poll,ts) values(?,?,?) "
                       "on conflict(chat_id) do update set poll=excluded.poll, ts=excluded.ts",
                       (chat_id, BF_POLL, time.time())); DB.commit()
            q = ("А на які саме товари особливо чекаєте знижку? Напишіть — ми врахуємо це в акції 👇"
                 if opt == "discount" else "Напишіть, що хотіли б отримати — ми подумаємо, як це зробити 👇")
            send(chat_id, q)
        return
    if data.startswith("cfmok:"):
        return cfm_do(chat_id, data[6:], None)
    if data.startswith("cfmno:"):
        oid = data[6:]
        return send(chat_id, "Чому не актуально?", [[(txt, f"cfmr:{oid}:{rid}")] for txt, rid in DECLINE_REASONS])
    if data.startswith("cfmr:"):
        _, oid, rid = data.split(":")
        return cfm_do(chat_id, oid, rid)
    if data.startswith("promo:"):
        kind = data[6:]
        stage = {"pregnant": "pregnant", "org": "b2b"}.get(kind, "unknown")
        DB.execute("update customers set stage=? where chat_id=?", (stage, chat_id))
        DB.execute("insert or ignore into sent values(?,?,?)", (chat_id, "promo0", time.time()))
        DB.execute("insert or ignore into sent values(?,?,?)", (chat_id, f"promoans:{kind}", time.time())); DB.commit()
        _src = (DB.execute("select src from customers where chat_id=?", (chat_id,)).fetchone() or [""])[0] or ""
        _camp = _src if _src.startswith("blog_") else "promo"  # blog readers → utm_campaign=blog_<slug> for per-article revenue in CRM
        send(chat_id, T["promo_code"], [[("Обрати на Mamulya.lviv", add_utm("https://mamulya.lviv.ua", _camp))]])
        if kind == "mama":
            send(chat_id, "І щоб підказувати корисне за віком: напишіть дату народження малюка (наприклад 15.03.2026) 😊")
        return
    if data == "zn":
        return znana_menu(chat_id)
    if data.startswith("zncat:"):
        return znana_cat(chat_id, data[6:])
    if data == "faq":
        row = DB.execute("select coalesce(store,'') from customers where chat_id=?", (chat_id,)).fetchone()
        store = row[0] if row else ""
        return send(chat_id, T.get(f"faq_{store}", T["faq"]))
    if data == "reviewdone":  # клієнт лишив Google-відгук → веде надіслати скрін Оксані (виплата 150 грн вручну)
        return tg("sendMessage", chat_id=chat_id, parse_mode="HTML", text=T["review_done"],
                  reply_markup={"inline_keyboard": [
                      [{"text": "💬 Написати менеджеру (Telegram)", "url": "https://t.me/+380636324010"}]]})
    if data.startswith("gift:"):
        give(chat_id, data[5:])
        stage = DB.execute("select stage from customers where chat_id=?", (chat_id,)).fetchone()[0]
        show_menu(chat_id, stage)

OLD_TOKEN = os.environ.get("OLD_BOT_TOKEN", "")
MIGRATE_TEXT = ("<b>Великі новини від Mamulya! 🎉</b>\n\n"
    "Ми оновились і переїхали в нового помічника — розумнішого і щедрішого 💗\n\n"
    "Що нового:\n"
    "🎁 <b>Подарунки за кожне замовлення</b> — на вибір: −20% на аналізи в лабораторії Dila, купони на наступні покупки, безкоштовна доставка\n"
    "💎 <b>Єдина програма лояльності</b> — покупки в Mamulya, Modnamama, Znana Mama та Lipoland складаються в одну суму і відкривають постійну знижку до 10%. Усе, що ви купували раніше, вже зараховано!\n"
    "🤱 <b>Підказки за віком малюка</b> — що знадобиться саме на вашому етапі\n\n"
    "Цей бот більше не оновлюється. Переходьте за хвилинку — ваші накопичення чекають 👇")

WHATS_NEW = ("Що нового в помічнику:\n"
    "🎁 <b>Подарунки за кожне замовлення</b> — Dila −20% на аналізи, купони, безкоштовна доставка\n"
    "🤱 <b>Підказки за віком малюка</b> — що знадобиться саме на вашому етапі\n"
    "🛍 Одна програма на всі магазини: Mamulya, Modnamama, Znana Mama, Lipoland")

def tg_old(method, **kw):
    req = urllib.request.Request(f"https://api.telegram.org/bot{OLD_TOKEN}/" + method, json.dumps(kw).encode(), {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=30))

def legacy_text(chat_id):  # -> (text, button_label)
    row = DB.execute("select coalesce(phone,''), coalesce(name,'') from legacy where chat_id=?", (chat_id,)).fetchone()
    ph, name = (norm_phone(row[0]) if row and row[0] else "", row[1] if row else "")
    hello = (name.split()[0] + ", в") if name else "В"
    if ph:
        total = loyal_total(ph)
        cur, nxt = level_of(total)
        t = f"{total:,.0f}".replace(",", " ")
        if cur:
            return ((f"<b>{hello}ас чекає приємний сюрприз 💎</b>\n\n"
                f"Ваші покупки в наших магазинах — уже <b>{t} грн</b>, і у вас є <b>постійна знижка {cur[1]}%</b> (рівень «{cur[2]}»). Так, вона вже діє — можливо, ви й не знали!\n\n"
                f"Ми переїхали в нового помічника — там ваш баланс, знижка і подарунки 💗\n\n{WHATS_NEW}\n\nПеревірте свій баланс 👇"), "💎 Перевірити мій баланс")
        if total == 0:
            return ((f"<b>Ваша знижка на першу покупку досі чекає 💗</b>\n\n"
                f"Промокод <code>LOVE7</code> (−7%) діє на першу покупку в Mamulya.lviv — а тепер у нас ще більше причин ним скористатись:\n\n{WHATS_NEW}\n\n"
                "Ми переїхали в нового помічника — там промокод, подарунки і все найкорисніше 👇"), "💗 Забрати знижку −7%")
        if nxt and total > 0 and (nxt[0] - total) <= 1500:
            need = f"{nxt[0]-total:,.0f}".replace(",", " ")
            return ((f"<b>{hello}и за крок від постійної знижки! 💎</b>\n\n"
                f"Ваші покупки — вже <b>{t} грн</b>. До знижки <b>{nxt[1]}% назавжди</b> лишилось всього <b>{need} грн</b>.\n\n" + MIGRATE_TEXT), "💎 Перевірити мій баланс")
    return (MIGRATE_TEXT, "💗 Перейти в новий бот")

def old_reply(chat_id):
    text, label = legacy_text(chat_id)
    tg_old("sendMessage", chat_id=chat_id, text=text, parse_mode="HTML", disable_web_page_preview=True,
           reply_markup={"inline_keyboard": [[{"text": label, "url": "https://t.me/mamulyalvivbot?start=migrate"}]]})

def poll_old():
    try: tg_old("deleteWebhook")  # знести вебхук SendPulse, інакше getUpdates дає 409
    except Exception as e: print("old_webhook", e)
    offset = 0
    while True:
        try:
            for u in tg_old("getUpdates", offset=offset, timeout=50)["result"]:
                offset = u["update_id"] + 1
                m = u.get("message") or {}
                cid = (m.get("chat") or {}).get("id")
                if cid:
                    DB.execute("insert or ignore into legacy(chat_id, name, added) values(?,?,?)", (cid, (m.get("chat") or {}).get("first_name", ""), time.time())); DB.commit()
                    try: old_reply(cid)
                    except Exception as e: print("old_reply", e)
        except Exception as e:
            print("poll_old", e); time.sleep(10)

from concurrent.futures import ThreadPoolExecutor
# кожне оновлення — в окремому воркері, щоб повільна операція одного юзера (fetch_order→SalesDrive до 20с,
# ліміт 65с) НЕ блокувала відповіді всім іншим («бот не відкривається»). DB — check_same_thread=False.
# ponytail: пул на 8; якщо всі 8 застрягнуть на 65с-очікуваннях SalesDrive, 9-те оновлення зачекає — малоймовірно за нашого трафіку.
_upool = ThreadPoolExecutor(max_workers=8)

def handle_update(u):
    try:
        mcm = u.get("my_chat_member")
        if mcm:  # людина заблокувала / розблокувала бота
            st = ((mcm.get("new_chat_member") or {}).get("status") or "")
            cid = (mcm.get("chat") or {}).get("id")
            if cid and st == "kicked":
                DB.execute("update customers set blocked=? where chat_id=? and coalesce(blocked,0)=0", (time.time(), cid)); DB.commit()
            elif cid and st == "member":
                DB.execute("update customers set blocked=0 where chat_id=? and coalesce(blocked,0)!=0", (cid,)); DB.commit()
            return
        cid = ((u.get("message") or {}).get("chat") or {}).get("id") or (((u.get("callback_query") or {}).get("message") or {}).get("chat") or {}).get("id")
        if cid:  # сама написала / натиснула — точно не заблокований
            DB.execute("update customers set blocked=0 where chat_id=? and coalesce(blocked,0)!=0", (cid,)); DB.commit()
        if "callback_query" in u: on_callback(u["callback_query"])
        elif "message" in u and "contact" in u["message"]:
            m = u["message"]; c = m["contact"]
            if c.get("user_id") != m["chat"]["id"]:
                send(m["chat"]["id"], T["wrong_contact"])
            else: on_contact(m["chat"]["id"], c["phone_number"])
        elif "message" in u and "text" in u["message"]:
            m = u["message"]; txt = m["text"]
            if txt.startswith("/start"): on_start(m["chat"]["id"], txt.split(" ", 1)[1] if " " in txt else "")
            else: on_text(m["chat"]["id"], txt)
    except Exception as e:
        print("handle_update", e)

def poll():
    offset = 0
    while True:
        try:
            for u in tg("getUpdates", offset=offset, timeout=50)["result"]:
                offset = u["update_id"] + 1
                _upool.submit(handle_update, u)   # не блокуємо цикл опитування
        except Exception as e:
            print("poll", e); time.sleep(5)

# ---------- lifecycle cron ----------
KPI_STORES = [("Mamulya", [94, 97]), ("Modnamama", [120, 150]), ("Znana Mama", [164]), ("Lipoland", [170]), ("AntiAge", [22])]

def sd_get(qs):
    # запит до SalesDrive order/list; на ліміт 10/хв чекаємо 65с, на ліміт 100/год — одразу падаємо (чекати марно)
    url = "https://aleyana.salesdrive.me/api/order/list/" + qs.replace(" ", "%20")
    for attempt in range(4):
        try:
            return json.load(urllib.request.urlopen(urllib.request.Request(url, headers={"Form-Api-Key": os.environ["SALESDRIVE_KEY"]}), timeout=40))
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "ignore") if e.code == 400 else ""
            if e.code == 400 and "1 minute" in msg and attempt < 3:
                time.sleep(65); continue
            raise

def sd_count(qs):
    return (sd_get(qs).get("totals") or {}).get("count", 0)

def as_int(v):
    # ponytail: SalesDrive-поле може бути скаляром, списком або порожнім — безпечно в int
    if isinstance(v, (list, tuple)): v = v[0] if v else 0
    try: return int(v)
    except (TypeError, ValueError): return 0

def pull_all(sajts, max_pages=80):
    # один прохід по історії магазину: (phone, час, statusId, campaignId, amount) для кожного замовлення
    sj = "".join(f"&filter[sajt][]={s}" for s in sajts)
    out = []
    page = 1
    while page <= max_pages:
        r = sd_get(f"?page={page}&limit=100{sj}")
        data = r.get("data") or []
        for o in data:
            c0 = (o.get("contacts") or [{}])[0] if isinstance(o.get("contacts"), list) else {}
            ph = norm_phone((c0.get("phone") or [""])[0] if c0 else "")
            ot = str(o.get("orderTime") or "")[:19]  # повний час для порівняння «перше/повторне»
            if len(ot) >= 7:
                pd = str(o.get("paymentDate") or "")[:7]  # дата продажу (міс) — для виручки за датою продажу
                out.append((ph, ot, int(o.get("statusId") or 0), o.get("campaignId"), float(o.get("paymentAmount") or 0), (o.get("utmMedium") or "").strip().lower(), pd, as_int(o.get("rejectionReason")), (o.get("utmCampaign") or "").strip()))
        if len(data) < 100: break
        page += 1; time.sleep(7)
    return out

def retag_stores():
    # бекфіл магазину: читаємо всі замовлення 4 магазинів, кожному клієнту БЕЗ мітки
    # проставляємо store за ПЕРШИМ замовленням (acquisition). Один прогін, щоб вкластись у ліміти.
    if not os.environ.get("SALESDRIVE_KEY"): return
    sajts = [94, 97, 134, 120, 150, 157, 164, 170]
    sj = "".join(f"&filter[sajt][]={s}" for s in sajts)
    phone_first = {}  # phone -> (orderTime, store)
    page = 1
    while page <= 80:
        try: r = sd_get(f"?page={page}&limit=100{sj}")
        except Exception as e: print("retag pull", e); break
        data = r.get("data") or []
        for o in data:
            c0 = (o.get("contacts") or [{}])[0] if isinstance(o.get("contacts"), list) else {}
            ph = norm_phone((c0.get("phone") or [""])[0] if c0 else "")
            ot = str(o.get("orderTime") or "")[:19]
            store = STORES.get(int(o.get("sajt") or 0))
            if ph and store and (ph not in phone_first or ot < phone_first[ph][0]):
                phone_first[ph] = (ot, store)
        if len(data) < 100: break
        page += 1; time.sleep(7)
    n = 0
    for ph, (ot, store) in phone_first.items():
        n += DB.execute("update customers set store=? where phone=? and coalesce(store,'')=''", (store, ph)).rowcount
    DB.commit()
    for a in ADMINS:
        try: send(a, f"🔖 Перепозначено магазинів: <b>{n}</b> клієнтів (без мітки → за першим замовленням)")
        except Exception: pass

def ga_sessions(prop, channel="Organic Search"):
    # {YYYY-MM: сесії GA4} з початку року; channel=None → усі канали (весь трафік).
    # потрібні env GA_SA_KEY(JSON) + property
    key = os.environ.get("GA_SA_KEY", "")
    if not (key and prop): return {}
    try:
        from google.oauth2 import service_account
        from google.auth.transport.requests import Request
        import requests
        creds = service_account.Credentials.from_service_account_info(
            json.loads(key), scopes=["https://www.googleapis.com/auth/analytics.readonly"])
        creds.refresh(Request())
        body = {"dateRanges": [{"startDate": "2026-01-01", "endDate": "today"}],
                "dimensions": [{"name": "yearMonth"}], "metrics": [{"name": "sessions"}]}
        if channel:
            body["dimensionFilter"] = {"filter": {"fieldName": "sessionDefaultChannelGroup",
                    "stringFilter": {"value": channel}}}
        r = requests.post(f"https://analyticsdata.googleapis.com/v1beta/properties/{prop}:runReport",
                          headers={"Authorization": f"Bearer {creds.token}"}, json=body, timeout=30)
        r.raise_for_status()
        out = {}
        for row in r.json().get("rows", []):
            ym = row["dimensionValues"][0]["value"]  # YYYYMM
            out[f"{ym[:4]}-{ym[4:]}"] = int(row["metricValues"][0]["value"])
        return out
    except Exception as e:
        print("ga_sessions", e); return {}

# мітка магазину (KPI_STORES) → GA4 property (той самий SA-ключ має доступ до обох)
GA_PROPS = {s: p for s, p in (("Mamulya", os.environ.get("GA_PROPERTY", "")),
                              ("AntiAge", os.environ.get("GA_PROPERTY_ANTIAGE", "286530447")),
                              ("Modnamama", os.environ.get("GA_PROPERTY_MODNAMAMA", "395530781"))) if p}

# site property that holds the custom interaction events (G-PQFLCEFWN5); same SA as sessions
GA_EVENTS_PROP = GA_PROPS.get("Mamulya") or "317228316"

# виключаємо тестовий трафік власника (Луцьк) з усіх івент-звітів (README property 317228316)
GA_EXCL_LUTSK = {"notExpression": {"filter": {"fieldName": "city", "stringFilter": {"value": "Lutsk"}}}}

def ga_report(prop, dims, metrics=("eventCount",), start="29daysAgo", end="today", limit=None, dim_filter=None):
    # generic GA4 runReport → list of (dim_values[], metric_values_int[]); [] on any error
    key = os.environ.get("GA_SA_KEY", "")
    if not (key and prop): return []
    try:
        from google.oauth2 import service_account
        from google.auth.transport.requests import Request
        import requests
        creds = service_account.Credentials.from_service_account_info(
            json.loads(key), scopes=["https://www.googleapis.com/auth/analytics.readonly"])
        creds.refresh(Request())
        body = {"dateRanges": [{"startDate": start, "endDate": end}],
                "dimensions": [{"name": d} for d in dims],
                "metrics": [{"name": m} for m in metrics]}
        if dim_filter: body["dimensionFilter"] = dim_filter
        if limit: body["limit"] = str(limit)
        r = requests.post(f"https://analyticsdata.googleapis.com/v1beta/properties/{prop}:runReport",
                          headers={"Authorization": f"Bearer {creds.token}"}, json=body, timeout=30)
        r.raise_for_status()
        return [([dv["value"] for dv in row["dimensionValues"]], [int(mv["value"]) for mv in row["metricValues"]])
                for row in r.json().get("rows", [])]
    except Exception as e:
        print("ga_report", dims, e); return []

def ga_events_refresh():
    # pull site interaction events from GA4 into ga_cache (daily); dashboard reads the cache, 0 API calls on render
    prop = GA_EVENTS_PROP
    if not (os.environ.get("GA_SA_KEY") and prop): return
    def save(name, obj):
        DB.execute("insert into ga_cache(name,data,updated) values(?,?,?) on conflict(name) do update set data=excluded.data, updated=excluded.updated",
                   (name, json.dumps(obj, ensure_ascii=False), time.time()))
    F = GA_EXCL_LUTSK
    nk = lambda v: v if (v and v != "(not set)") else "(не визначено)"   # merge GA4 (not set)/empty into one bucket
    # 1) all event counts (last 30d) — one call covers the funnel totals + navigation volumes
    save("events", {d[0]: m[0] for d, m in ga_report(prop, ["eventName"], dim_filter=F)})
    # 1b) sessions per day: [всі, залучені] (Луцьк виключено). CR рахуємо від залучених (боти/сміття миттєво відскакують → не engaged)
    pull_sess = lambda start: {f"{d[0][:4]}-{d[0][4:6]}-{d[0][6:]}": [m[0], m[1]]
                               for d, m in ga_report(prop, ["date"], metrics=("sessions", "engagedSessions"), start=start, dim_filter=F)}
    sd = pull_sess("330daysAgo") or pull_sess("29daysAgo")   # відносна дата безпечніша за абсолютну; fallback на 30 днів
    if sd: save("sess_daily", sd)   # не затирати добрий кеш порожнім результатом
    # 2) Blog CTA per article (registered dim cta_article)
    cta = {}
    for d, m in ga_report(prop, ["customEvent:cta_article", "eventName"], dim_filter=F):
        if not d[1].startswith("blog_cta"): continue
        a = cta.setdefault(nk(d[0]), {}); a[d[1]] = a.get(d[1], 0) + m[0]
    save("blog_cta", cta)
    # 3) «Мій розмір» per brand (registered dim mysize_brand)
    ms = {}
    for d, m in ga_report(prop, ["customEvent:mysize_brand", "eventName"], dim_filter=F):
        if not d[1].startswith("mysize"): continue
        b = ms.setdefault(nk(d[0]), {}); b[d[1]] = b.get(d[1], 0) + m[0]
    save("mysize", ms)
    # 4) Слінг-фіт: розподіл результату (registered dim cf_fit)
    cf = {}
    for d, m in ga_report(prop, ["customEvent:cf_fit", "eventName"], dim_filter=F):
        if d[1] != "carrierfit_result": continue
        cf[nk(d[0])] = cf.get(nk(d[0]), 0) + m[0]
    save("carrier", cf)
    DB.commit(); print("ga_events_refresh done")

def ga_get(name):
    r = DB.execute("select data, updated from ga_cache where name=?", (name,)).fetchone()
    try: return (json.loads(r[0]), r[1]) if r else ({}, 0)
    except Exception: return ({}, 0)

def recent_months(n):
    # ['2026-11','2026-10',...] — n останніх місяців від поточного (localtime)
    y, m = time.localtime().tm_year, time.localtime().tm_mon
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0: m = 12; y -= 1
    return out

def month_bounds(ym):
    # ('YYYY-MM-01','YYYY-MM-last') для фільтра paymentDate
    import calendar
    y, m = map(int, ym.split("-"))
    return f"{ym}-01", f"{ym}-{calendar.monthrange(y, m)[1]:02d}"

def kpi_refresh():
    # один прохід по магазину (вкладаємось у 100 запитів/год SalesDrive): усе рахуємо локально
    if not os.environ.get("SALESDRIVE_KEY"): return
    from collections import defaultdict
    blog_agg = defaultdict(lambda: [0, 0, 0.0])   # slug -> [leads, sold, amount] from utmCampaign=blog_<slug>
    for store, sajts in KPI_STORES:
        try:
            orders = pull_all(sajts)
        except Exception as e:
            print("kpi_pull", store, e); continue
        M = defaultdict(lambda: {"zay": 0, "canc": 0, "canc_amt": 0.0, "decl": 0, "sold": 0, "sold_amt": 0.0, "returned": 0, "seo_sold": 0, "seo_rev": 0.0, "bot_n": 0, "bot_amt": 0.0})
        # повторні рахуємо ЛИШЕ по SOLD (реально отримане) — інакше ловимо дублі-заявки
        first = {}
        for ph, ot, st, camp, amt, utm, pd, rr, uc in orders:
            if ph and st == 5:
                if ph not in first or ot < first[ph]: first[ph] = ot
        buyers = defaultdict(set); repeat = defaultdict(set)
        seo_buyers = defaultdict(set); seo_new = defaultdict(set)
        SD = defaultdict(lambda: [0, 0.0])   # SOLD за ДАТОЮ ПРОДАЖУ (paymentDate) — реальна виручка місяця
        for ph, ot, st, camp, amt, utm, pd, rr, uc in orders:
            if st == 13 and rr == 109: continue   # «Дубль замовлення» — не реальна заявка, не рахуємо ніде
            if uc.startswith("blog_"):            # виручка за статтею блогу (utmCampaign=blog_<slug>)
                slug = uc[5:]
                if st not in (15, 8): blog_agg[slug][0] += 1
                if st == 5: blog_agg[slug][1] += 1; blog_agg[slug][2] += amt
            if st == 5 and pd: SD[pd][0] += 1; SD[pd][1] += amt
            ym = ot[:7]
            organic = not camp   # «без реклами» (порожня кампанія) = органіка/прямі = SEO
            if st not in (15, 8):           # чисті заявки (без тесту/видалених)
                d = M[ym]; d["zay"] += 1
                if st == 13: d["canc"] += 1; d["canc_amt"] += amt
                if st == 6: d["decl"] += 1
                if st == 5: d["sold"] += 1; d["sold_amt"] += amt
                if st == 7: d["returned"] += 1   # Повернення — повернули гроші після викупу (менеджер)
            if st == 5:                     # SOLD
                if utm == "bot":            # замовлення з Telegram-бота (utmMedium=bot) — розсилки + органіка бота
                    M[ym]["bot_n"] += 1; M[ym]["bot_amt"] += amt
                if ph:
                    buyers[ym].add(ph)
                    if ot > first[ph]: repeat[ym].add(ph)   # не перша отримана → повторний
                if organic:
                    M[ym]["seo_sold"] += 1; M[ym]["seo_rev"] += amt
                    if ph:
                        seo_buyers[ym].add(ph)
                        if first.get(ph) == ot: seo_new[ym].add(ph)   # перша отримана покупка клієнта → новий
        for ym, d in M.items():
            if ym < "2026-01": continue
            B = buyers.get(ym, set()); R = repeat.get(ym, set())
            sb = seo_buyers.get(ym, set()); sn = seo_new.get(ym, set())
            DB.execute("insert into kpi_cache(store,ym,zay,canc,decl,sold,updated,ret_num,ret_den,seo_sold,seo_rev,seo_new,seo_den,returned,canc_amt,sold_amt,bot_n,bot_amt) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                       "on conflict(store,ym) do update set zay=excluded.zay,canc=excluded.canc,decl=excluded.decl,sold=excluded.sold,updated=excluded.updated,ret_num=excluded.ret_num,ret_den=excluded.ret_den,seo_sold=excluded.seo_sold,seo_rev=excluded.seo_rev,seo_new=excluded.seo_new,seo_den=excluded.seo_den,returned=excluded.returned,canc_amt=excluded.canc_amt,sold_amt=excluded.sold_amt,bot_n=excluded.bot_n,bot_amt=excluded.bot_amt",
                       (store, ym, d["zay"], d["canc"], d["decl"], d["sold"], time.time(), len(R), len(B), d["seo_sold"], round(d["seo_rev"]), len(sn), len(sb), d["returned"], round(d["canc_amt"]), round(d["sold_amt"]), d["bot_n"], round(d["bot_amt"])))
        for ym, (n, s) in SD.items():   # виручка за датою продажу (paymentDate) для цього магазину
            if ym < "2026-01": continue
            DB.execute("insert into kpi_cache(store,ym,sd_n,sd_amt,updated) values(?,?,?,?,?) "
                       "on conflict(store,ym) do update set sd_n=excluded.sd_n, sd_amt=excluded.sd_amt",
                       (store, ym, n, round(s), time.time()))
        DB.commit()
        if store == "Mamulya":   # денна воронка сайту: замовлення/продажі по днях (за orderTime), весь 2026-й для перемикача місяців
            CD = defaultdict(lambda: [0, 0, 0.0])   # day -> [orders, sold, amount]
            for ph, ot, st, camp, amt, utm, pd, rr, uc in orders:
                day = ot[:10]
                if day < "2026-01-01" or st in (15, 8) or (st == 13 and rr == 109): continue
                CD[day][0] += 1
                if st == 5: CD[day][1] += 1; CD[day][2] += amt
            DB.execute("delete from conv_daily")
            for day, (o_, s_, a_) in CD.items():
                DB.execute("insert into conv_daily(day,orders,sold,amount,updated) values(?,?,?,?,?)", (day, o_, s_, round(a_), time.time()))
            DB.commit()
        prop = GA_PROPS.get(store, "")  # Mamulya + AntiAge мають GA4-property (той самий SA)
        if prop:
            for ym, s in ga_sessions(prop).items():
                if ym >= "2026-01": DB.execute("update kpi_cache set seo_sess=? where store=? and ym=?", (s, store, ym))
            for ym, s in ga_sessions(prop, None).items():   # усі канали (весь трафік) для KPI
                if ym >= "2026-01": DB.execute("update kpi_cache set sess_all=? where store=? and ym=?", (s, store, ym))
            DB.commit()
    # блогова виручка за статтею — перезаписуємо повністю (тягнеться з того ж проходу, 0 зайвих запитів)
    DB.execute("delete from blog_rev")
    for slug, (leads, sold, amt) in blog_agg.items():
        DB.execute("insert into blog_rev(slug,leads,sold,amount,updated) values(?,?,?,?,?)", (slug, leads, sold, round(amt), time.time()))
    DB.commit()
    # «Усі магазини» за датою продажу — прямий запит без фільтра sajt (= те, що видно в CRM), останні 4 міс
    for ym in recent_months(4):
        try:
            a, b = month_bounds(ym)
            t = sd_get(f"?limit=1&filter[statusId][]=5&filter[paymentDate][from]={a}&filter[paymentDate][to]={b}").get("totals") or {}
            DB.execute("insert into kpi_cache(store,ym,sd_n,sd_amt,updated) values('ALL',?,?,?,?) "
                       "on conflict(store,ym) do update set sd_n=excluded.sd_n, sd_amt=excluded.sd_amt",
                       (ym, int(t.get("count") or 0), round(float(t.get("paymentAmount") or 0)), time.time()))
            DB.commit(); time.sleep(7)
        except Exception as e: print("all_sd", ym, e)
    print("kpi_refresh done")

def sync_orders(pages, limit=50):
    if not os.environ.get("SALESDRIVE_KEY"): return 0
    tot = 0
    for page in range(1, pages + 1):
        req = urllib.request.Request(f"https://aleyana.salesdrive.me/api/order/list/?limit={limit}&page={page}",
                                     headers={"Form-Api-Key": os.environ["SALESDRIVE_KEY"]})
        for attempt in range(4):
            try:
                resp = json.load(urllib.request.urlopen(req, timeout=30)); break
            except urllib.error.HTTPError as e:
                if e.code != 400 or attempt == 3: raise
                time.sleep(65)  # ponytail: ліміт 10 запитів/хв — чекаємо нове вікно
        names = product_names(resp)
        for o in resp.get("data", []): save_order(o, names); tot += 1
        if len(resp.get("data", [])) < limit: break
        time.sleep(7)  # ponytail: ліміт SalesDrive 10 запитів/хв на order/list
    return tot

def auto_cancel_noreply():
    # NOREPLY 5+ днів без реакції (день після фінальної SMS) -> Скасований, причина «Немає відповіді» (102)
    now = time.time()
    for (oid,) in DB.execute("select order_id from noreply where ?-ts >= ?", (now, 5 * DAY)).fetchall():
        try:
            o = sd_order(oid)
            if o and int(o.get("statusId") or 0) == 10:
                sd_update(oid, {"statusId": ST_CANCELLED, "rejectionReasonId": 102})
            DB.execute("delete from noreply where order_id=?", (oid,)); DB.commit()
        except Exception as e:
            print("auto_cancel", oid, e)

def cron():
    while True:
        now = time.time()
        for chat_id, ts0 in DB.execute("select s.chat_id, s.ts from sent s where s.key='promo0'"):
            cust = DB.execute("select phone, created, coalesce(src,'') from customers where chat_id=?", (chat_id,)).fetchone()
            if not cust: continue
            has_order = cust[0] and DB.execute("select 1 from orders where phone=? limit 1", (cust[0],)).fetchone()
            if has_order: continue
            camp = cust[2] if cust[2].startswith("blog_") else "promo"  # per-article attribution for blog readers
            for days, key, tkey in ((2, "promo_r1", "promo_r1"), (5, "promo_r2", "promo_r2"), (10, "promo_r3", "promo_r3")):
                if now - (ts0 or 0) >= days * DAY and not DB.execute("select 1 from sent where chat_id=? and key=?", (chat_id, key)).fetchone():
                    try:
                        send(chat_id, T[tkey], [[("На Mamulya.lviv", add_utm("https://mamulya.lviv.ua", camp))]])
                        DB.execute("insert into sent values(?,?,?)", (chat_id, key, now))
                    except Exception as e: print("promo_rem", e)
        DB.commit()
        for chat_id, dob, cur_stage in DB.execute("select chat_id,dob,stage from customers where dob is not null and dob!='' and stage!='b2b'"):
            st = stage_from_dob(dob)
            if st and st != cur_stage:
                DB.execute("update customers set stage=? where chat_id=?", (st, chat_id))
        DB.commit()
        for chat_id, stage, created, store in DB.execute("select chat_id,stage,created,coalesce(store,'') from customers where picked>=0"):
            for days, key, text, url, *rest in LIFECYCLE.get(stage, []):
                label = rest[0] if rest else "Подивитись"  # 5-й елемент тупла = напис кнопки (статті → «Читати статтю»)
                if key == "p3" and store == "Znana Mama": continue  # ponytail: не рекламуємо Znana її ж покупцям
                if key in PREG_FLOW_NEW and created < PREG_FLOW_START: continue  # нові корисні статті — тільки новим лідам
                if now - created >= days * DAY and not DB.execute("select 1 from sent where chat_id=? and key=?", (chat_id, key)).fetchone():
                    try: send(chat_id, text, [[(label, add_utm(url, "lifecycle"))]] if url else None)
                    except Exception as e: print("send", e)
                    DB.execute("insert into sent values(?,?,?)", (chat_id, key, now))
        for code, chat_id, exp in DB.execute("select code,chat_id,expires from coupons where reminded=0 and expires-? < ?", (now, 5 * DAY)):
            try:
                # значення купона + магазин за префіксом коду
                cu = code.upper()
                if cu.startswith("ZNBOT"):
                    val = "−10% на одяг Znana Mama"
                    what = "Топи, сорочки, халати, білизна власного бренду Znana Mama"
                    btn = ("На Znana Mama", add_utm(f"https://znanamama.com.ua/?promo={code}", "coupon"))
                elif cu.startswith("FREESHIP"):
                    val = "безкоштовну доставку"
                    what = "Усе для вагітності й малюка на Mamulya.lviv"
                    btn = ("На Mamulya.lviv", add_utm("https://mamulya.lviv.ua", "coupon"))
                elif cu.startswith("ANTIAGE"):
                    val = "−10% на догляд"
                    what = "Доглядова косметика AntiAge Cosmetics"
                    btn = ("На AntiAge", add_utm("https://antiagecosmetics.com.ua", "coupon"))
                else:  # MAM…/MMBOT… — купон Modnamama
                    val = "−300 грн на замовлення від 2 000 грн"
                    what = "Все для малюка в Modnamama — коляски, купання, іграшки, одяг"
                    btn = ("На Modnamama", add_utm(f"https://modnamama.ua/?c={code}", "coupon"))
                send(chat_id, T["coupon_left"].format(code=code, val=val, what=what), [[btn]])
                DB.execute("insert or ignore into sent values(?,?,?)", (chat_id, f"coupexp:{code}", now))
            except Exception as e: print("remind", e)
            DB.execute("update coupons set reminded=1 where code=?", (code,))
        DB.commit()
        # нагадування про невибраний подарунок: є отримане (SOLD) замовлення + 0 подарунків; каданс 14/45/90 днів, 3 дотики
        for chat_id, phone in DB.execute("select chat_id, phone from customers where coalesce(phone,'')!='' and not exists(select 1 from gifts g where g.chat_id=customers.chat_id)").fetchall():
            sold = DB.execute("select min(ts) from orders where phone=? and status=5", (phone,)).fetchone()[0]
            if not sold: continue
            days = (now - sold) / DAY
            for d, key in ((14, "giftrem1"), (45, "giftrem2"), (90, "giftrem3")):
                if d <= days < d + 7 and not DB.execute("select 1 from sent where chat_id=? and key=?", (chat_id, key)).fetchone():
                    try:
                        send(chat_id, T[key])
                        DB.execute("insert into sent values(?,?,?)", (chat_id, key, now))
                    except Exception as e: print("giftrem", e)
                    break
        DB.commit()
        # близько до рівня: нагадування «лишилось X до знижки» — до 3 дотиків, раз на 10 днів, поки не перейде рівень
        try:
            for cid in resolve_ids("near"):
                row = DB.execute("select count(*), coalesce(max(ts),0) from sent where chat_id=? and key like 'nearlvl_%'", (cid,)).fetchone()
                cnt, last = row[0] or 0, row[1] or 0
                if cnt >= 3 or (cnt > 0 and now - last < 10 * DAY): continue
                try:
                    send(cid, personalize(T["nearlvl"], cid), [[("На Mamulya.lviv", add_utm("https://mamulya.lviv.ua", "nearlvl"))]])
                    DB.execute("insert into sent values(?,?,?)", (cid, f"nearlvl_{cnt+1}", now))
                except Exception as e: print("nearlvl", e)
        except Exception as e: print("nearlvl-block", e)
        DB.commit()
        # 🌿 Спіруліна-офер постпартум-клієнтам: ~10 днів після покупки, один раз (вмикається env SPIR_OFFER_LIVE=1)
        if False:   # спіруліна-офер вимкнено 27.11.2026 — не давав результату (увімкнути: повернути os.environ.get("SPIR_OFFER_LIVE") == "1")
            try:
                # прибрати порожні рядки догону (0 доставлено) — напр. від заблокованих чатів
                DB.execute("delete from posts where target='postpartum' and not exists(select 1 from sent s where s.key='post:'||posts.id)")
                due = []
                for cid in resolve_ids("postpartum"):
                    if DB.execute("select 1 from sent where chat_id=? and key='spiroffer'", (cid,)).fetchone(): continue
                    pr = DB.execute("select phone from customers where chat_id=?", (cid,)).fetchone()
                    ph = pr[0] if pr else ""
                    if not ph: continue
                    last = DB.execute(f"select max(ts) from orders where phone=? and {SOLD_F}", (ph,)).fetchone()[0]
                    if last and now - last >= 10 * DAY: due.append(cid)
                sent_cids = []
                for cid in due:
                    try:
                        send_photo_url(cid, SPIR_BANNER, T["spir_offer"], [[("Оформити за 500 грн", BASE_URL + "/spir")]])
                        DB.execute("insert into spir_ev values('sent','',?)", (now,)); sent_cids.append(cid)
                    except Exception as e: print("spiroffer", e)
                    DB.execute("insert or ignore into sent values(?,?,?)", (cid, "spiroffer", now))  # позначаємо оброблене навіть при помилці — без ретраю
                if sent_cids:
                    pid = DB.execute("insert into posts(ts,target,text) values(?,?,?)",
                                     (now, "postpartum", "🌿 Спіруліна-офер (авто, 10 днів після покупки) · воронка в секції 🌿")).lastrowid
                    for cid in sent_cids:
                        DB.execute("insert or ignore into sent values(?,?,?)", (cid, f"post:{pid}", now))
                    DB.commit()  # авто-флоу — без сповіщень адмінам (видно в дашборді /posts)
                else:
                    DB.commit()
            except Exception as e: print("spiroffer-block", e)
        # 📝 Прохання про Google-відгук: ЩОСЕРЕДИ до 5 осіб, раз на клієнта (середа — щоб не збігатись із блог-розсилками по вівторках).
        # Спочатку повторні (≥2 SOLD, SOLD>7д); коли закінчаться — будь-які покупці SOLD>7д («потім просто»).
        # Вмикається REVIEW_LIVE=1 у Render (вимкнути — прибрати/змінити цю змінну).
        if False and time.localtime().tm_wday == 2:  # авто-відгук Google вимкнено 27.11.2026 — не давав результату (увімкнути: повернути os.environ.get("REVIEW_LIVE") == "1")
            try:
                recent = DB.execute("select count(*) from sent where key='reviewask' and ts>?", (now - 2 * DAY,)).fetchone()[0]
                if recent == 0:  # цієї середи ще не слали — одна вибірка на тиждень
                    cut = now - 7 * DAY
                    cands = DB.execute(
                        "select c.chat_id from customers c where coalesce(c.phone,'')!='' "
                        "and (select count(*) from orders o where o.phone=c.phone and o.status=5) >= 2 "
                        "and exists(select 1 from orders o where o.phone=c.phone and o.status=5 and o.ts<?) "
                        "and not exists(select 1 from sent s where s.chat_id=c.chat_id and s.key='reviewask') limit 5",
                        (cut,)).fetchall()
                    if not cands:  # повторні вичерпались → будь-які покупці SOLD>7д
                        cands = DB.execute(
                            "select distinct c.chat_id from customers c join orders o on o.phone=c.phone and o.phone!='' "
                            "where o.status=5 and o.ts<? and not exists(select 1 from sent s where s.chat_id=c.chat_id and s.key='reviewask') limit 5",
                            (cut,)).fetchall()
                    sent_cids = []
                    for (cid,) in cands:
                        try:
                            send(cid, personalize(T["reviewask"], cid), [[("Залишити відгук на Google", REVIEW_LINK)], [("📸 Я залишив відгук", "reviewdone")]])
                            sent_cids.append(cid)
                        except Exception as e: print("reviewask", e)
                        DB.execute("insert or ignore into sent values(?,?,?)", (cid, "reviewask", now))  # мітимо навіть при помилці — без ретраю
                    if sent_cids:
                        pid = DB.execute("insert into posts(ts,target,text) values(?,?,?)",
                                         (now, "reviewask", "📝 Прохання про Google-відгук (авто, середа) · кешбек 150 грн")).lastrowid
                        for cid in sent_cids:
                            DB.execute("insert or ignore into sent values(?,?,?)", (cid, f"post:{pid}", now))
                    DB.commit()
            except Exception as e: print("reviewask-block", e)
        for sid, seg, body, btn_s, img in DB.execute("select id,seg,body,btn,coalesce(img,'') from scheduled where done=0 and run_ts<=?", (now,)).fetchall():
            btn = [tuple(x.split("|", 1)) for x in btn_s.split("||") if x] or None
            excl = {r[0] for r in DB.execute("select chat_id from sched_excl where sid=?", (sid,))}
            try:
                ok, total = run_broadcast(seg or None, body, btn, img or None, excl)
                DB.execute("update scheduled set done=1, sent=?, total=? where id=?", (ok, total, sid))
                for a in ADMINS:
                    try: send(a, f"📬 Заплановану розсилку надіслано: {ok}/{total} ({seg or 'всі'})")
                    except Exception: pass
            except Exception as e:
                print("sched", e); DB.execute("update scheduled set done=1 where id=?", (sid,))
        DB.commit()
        try: sync_orders(1)
        except Exception as e: print("sync", e)
        try: ask_reviews()
        except Exception as e: print("reviews", e)
        try: auto_cancel_noreply()
        except Exception as e: print("auto_cancel", e)
        try:  # KPI з SalesDrive — раз на добу
            last = DB.execute("select max(updated) from kpi_cache").fetchone()[0]
            if not last or now - last > 20 * 3600: kpi_refresh()
        except Exception as e: print("kpi_cron", e)
        try:  # GA4 івенти сайту — раз на добу
            lastg = DB.execute("select max(updated) from ga_cache").fetchone()[0]
            if not lastg or now - lastg > 20 * 3600: ga_events_refresh()
        except Exception as e: print("ga_events_cron", e)
        time.sleep(3600)

# ---------- order-confirm landing (NOREPLY nudge) ----------
import base64, hashlib
ST_NOREPLY, ST_CONFIRMED, ST_CANCELLED = 10, 2, 13
DEPOSIT = 200
# усі варіанти наложки/післяплати (різні назви одного) — потребують завдатку 200 грн
COD_KEYWORDS = ("наклад", "наложен", "післяплат", "при отриман", "при доставц")

def is_cod(pm_val, pm_text):
    # наложка = ключове слово у способі оплати АБО порожній спосіб.
    # Онлайн-оплата завжди проставляє payment_method, тож порожнє = не передоплата = наложка.
    return (not pm_val) or any(k in (pm_text or "").lower() for k in COD_KEYWORDS)
PHONE_HREF, PHONE_TXT = "+380636324010", "+380 63 632 40 10"
# видимі клієнту причини -> rejectionReasonId у SalesDrive (0 = без причини)
DECLINE_REASONS = [("Вже придбав(ла) в іншому місці", 104),
                   ("Передумав(ла) робити замовлення", 108),
                   ("Товар не підійшов", 107),
                   ("Інша причина", 0)]
REASON_OK = {str(i) for _, i in DECLINE_REASONS if i}

def sd_update(order_id, data):
    body = json.dumps({"id": int(order_id), "data": data}).encode()
    req = urllib.request.Request("https://aleyana.salesdrive.me/api/order/update/", body,
        {"Form-Api-Key": os.environ.get("SALESDRIVE_KEY", ""), "Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=20))

# ---- Спіруліна-офер (TOP, дроп, передоплата LiqPay, доставка Укрпошта) ----
# КРИТИЧНО (перевірено): products[].id = ID товару в КАТАЛОЗІ (матч по ID, не по SKU!).
# top011 = ID «Спіруліна в таблетках Top 100 г». Без id — товар тихо випадає.
SPIR = {"id": "top011", "sku": "top002", "name": "Спіруліна в таблетках Top 100 г", "price": 500}

def sd_create_order(fname, lname, phone, addr_text):
    """Створює замовлення в SalesDrive через POST /handler/. Повертає orderId або None."""
    payload = {
        "getResultData": 1,
        "fName": fname, "lName": lname, "phone": phone,
        "products": [{"id": SPIR["id"], "name": SPIR["name"], "sku": SPIR["sku"],
                      "costPerItem": SPIR["price"], "amount": 1}],
        "shipping_method": "id_16",                               # Укрпошта
        "shipping_address": addr_text,
        "payment_method": "Оплата онлайн Liqpay (0% комісії)",
        "con_conmagazin": "id_52",                                # магазин Mamulya
        "sajt": "https://mamulya.lviv.ua/",
        "utmSource": "telegram", "utmMedium": "bot", "utmCampaign": "spirulina_offer",
        "comment": "Спіруліна-офер (бот). Передоплата онлайн LiqPay. Дроп TOP Superfoods.",
        "externalId": "spir-%d" % int(time.time()),
    }
    body = json.dumps(payload, ensure_ascii=False).encode()
    req = urllib.request.Request("https://aleyana.salesdrive.me/handler/", body,
        {"Form-Api-Key": os.environ.get("SALESDRIVE_KEY", ""), "Content-Type": "application/json"})
    r = json.load(urllib.request.urlopen(req, timeout=25))
    return (r.get("data") or {}).get("orderId") if r.get("success") else None

_SPIR_CSS = ("*{box-sizing:border-box}body{margin:0;background:#faf7f5;font-family:-apple-system,Segoe UI,Roboto,sans-serif;color:#1a1a1a}"
 ".wrap{max-width:420px;margin:0 auto;padding:16px}.card{background:#fff;border-radius:16px;border:1px solid #eee;overflow:hidden}"
 ".hd{padding:20px 18px 14px;text-align:center;border-bottom:1px solid #f0f0f0}.hd img{height:44px}.bd{padding:18px}"
 ".badge{display:inline-block;background:#FCEBEA;color:#E05A50;font-size:12px;font-weight:700;letter-spacing:.4px;padding:5px 12px;border-radius:20px;margin-bottom:12px}"
 ".q{font-size:18px;font-weight:600;margin:0 0 14px}"
 ".ord{background:#faf7f5;border-radius:12px;padding:14px;margin:0 0 16px;display:flex;gap:12px;align-items:center}"
 ".ord img{width:56px;height:82px;object-fit:contain;border-radius:8px;background:#fff}"
 ".ord .nm{font-size:17px;font-weight:700;color:#E05A50;line-height:1.25}.ord .sub{font-size:12.5px;color:#9a8b90;margin-top:4px}"
 ".prow{display:flex;justify-content:space-between;font-size:13.5px;color:#555;padding:4px 0}"
 ".prow .old{color:#b4b2a9;text-decoration:line-through;margin-right:8px}.prow .free{color:#1d9e75;font-weight:600}"
 ".tot{display:flex;justify-content:space-between;font-size:17px;font-weight:700;border-top:1px solid #eee;margin-top:6px;padding-top:10px}.tot .c{color:#E05A50}"
 "label{display:block;font-size:12.5px;color:#9a8b90;margin:12px 0 5px;font-weight:600}"
 "input{width:100%;height:46px;border:1px solid #e6ddd9;border-radius:11px;padding:0 13px;font-size:15px}input:focus{outline:0;border-color:#E05A50}"
 ".bp{display:block;width:100%;height:54px;border:0;border-radius:13px;background:#E05A50;color:#fff;font-size:16px;font-weight:700;margin:20px 0 10px;cursor:pointer}"
 ".sec{font-size:12px;color:#9a8b90;text-align:center;line-height:1.5}.err{background:#fdecea;color:#c0392b;border-radius:10px;padding:10px 12px;margin-bottom:12px;font-size:13px}"
 ".ft{padding:12px 18px;border-top:1px solid #f0f0f0;font-size:12.5px;color:#9a8b90;text-align:center}")

def spir_page(err=""):
    errhtml = ('<div class=err>%s</div>' % esc(err)) if err else ""
    return ("<!doctype html><html lang=uk><head><meta charset=utf-8>"
      "<meta name=viewport content=\"width=device-width,initial-scale=1\">"
      "<link rel=\"icon\" href=\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='%23f07269'%3E%3Cpath d='M12 21s-8-5.3-8-11a4.5 4.5 0 0 1 8-2.8 4.5 4.5 0 0 1 8 2.8c0 5.7-8 11-8 11z'/%3E%3C/svg%3E\">"
      "<title>Спіруліна — спецпропозиція Mamulya.lviv</title><style>" + _SPIR_CSS + "</style></head>"
      "<body><div class=wrap><div class=card>"
      "<div class=hd><img src=\"https://mamulya.lviv.ua/uploads/images/logo-mamulya-lviv.png\" alt=\"Mamulya.lviv\"></div>"
      "<div class=bd><div class=badge>СПЕЦПРОПОЗИЦІЯ · ДІЄ 7 ДНІВ</div><div class=q>Оформлення</div>" + errhtml +
      "<div class=ord><img src=\"https://media.top-superfoods.com/pages/home/products/spirulina-tablets.webp\" alt=\"\">"
      "<div><div class=nm>Спіруліна в таблетках, 100&nbsp;г</div><div class=sub>турбота про маму після пологів</div></div></div>"
      "<div class=prow><span>Ціна</span><span><span class=old>540&nbsp;грн</span>500&nbsp;грн</span></div>"
      "<div class=prow><span>Доставка Укрпоштою</span><span class=free>безкоштовно</span></div>"
      "<div class=tot><span>Разом</span><span class=c>500&nbsp;грн</span></div>"
      "<form method=post action=/spir>"
      "<label>Ім'я</label><input name=fName required>"
      "<label>Прізвище</label><input name=lName required>"
      "<label>Телефон</label><input name=phone inputmode=tel placeholder=\"+380\" required>"
      "<label>Місто / село</label><input name=city required>"
      "<label>Поштовий індекс <span style=color:#b4b2a9>(визначає відділення Укрпошти)</span></label><input name=index inputmode=numeric placeholder=\"напр. 43021\" required>"
      "<button class=bp type=submit>Оплатити 500&nbsp;грн</button></form>"
      "<div class=sec>🔒 Оплата через захищену сторінку LiqPay.<br>Після оплати оформимо відправку Укрпоштою.</div>"
      "</div><div class=ft>Mamulya.lviv</div></div></div></body></html>").encode()

def sd_order(order_id):
    # SalesDrive фільтрує id лише діапазоном from/to — для точного збігу задаємо однакові межі
    url = "https://aleyana.salesdrive.me/api/order/list/?filter[id][from]=%s&filter[id][to]=%s" % (order_id, order_id)
    resp = json.load(urllib.request.urlopen(
        urllib.request.Request(url, headers={"Form-Api-Key": os.environ.get("SALESDRIVE_KEY", "")}), timeout=20))
    # беремо лише рядок з точним id — ніколи не rows[0]: це може бути чуже замовлення
    o = next((r for r in (resp.get("data") or []) if str(r.get("id")) == str(order_id)), None)
    return enrich_order(o, resp) if o else None

def enrich_order(o, resp):
    # додає розшифровані поля; resp — відповідь API або тіло вебхука (в обох є meta з довідниками)
    names = product_names(resp)
    o["_rows"] = []
    for p in o.get("products", []):
        nm = p.get("text") or p.get("name") or names.get(p.get("productId"), "")
        if not nm: continue
        qty = float(p.get("amount") or 1)
        unit = float(p.get("price") or p.get("costPerItem") or 0)
        o["_rows"].append((nm, unit, qty))
    m = re.search(r"Certificate:\s*([A-Za-z0-9_-]+)\s*\(([\d.]+)\)", o.get("comment") or "")
    o["_coupon"] = (m.group(1), float(m.group(2))) if m else None
    pm_opts = {x.get("value"): (x.get("text") or "") for x in
               ((((resp.get("meta") or {}).get("fields") or {}).get("payment_method") or {}).get("options") or [])}
    o["_pm_text"] = pm_opts.get(o.get("payment_method")) or ""
    o["_cod"] = is_cod(o.get("payment_method"), o["_pm_text"])
    return o

# ---- лист з реквізитами одразу після оформлення (LiqPay на сайті більше нема) ----
IBAN_KEYWORDS = ("реквізит", "реквизит", "iban", "рахунок", "фоп")
ST_NEW = 1

def pay_req():
    # реквізити лише в .env (репозиторій публічний); None → лист не шлемо
    req = {"name": os.environ.get("PAY_NAME", "").strip(), "code": os.environ.get("PAY_CODE", "").strip(),
           "iban": os.environ.get("PAY_IBAN", "").replace(" ", "").upper()}
    return req if req["name"] and req["code"] and iban_ok(req["iban"]) else None

def pay_kind(pm_val, pm_text):
    # 'cod' → передплата 200 грн, 'iban' → вся сума, None → лист не потрібен (Оплата частинами, картка тощо)
    if is_cod(pm_val, pm_text): return "cod"
    return "iban" if any(k in (pm_text or "").lower() for k in IBAN_KEYWORDS) else None

def order_age(o):
    raw = str(o.get("orderTime") or "")[:19].replace("T", " ")
    try: return time.time() - time.mktime(time.strptime(raw, "%Y-%m-%d %H:%M:%S"))
    except Exception: return 0

def pay_mail(o, body):
    # раз на замовлення: нове, з Mamulya.lviv, ще не оплачене, оформлене за останні 2 дні
    req = pay_req()
    if os.environ.get("PAY_LIVE") != "1" or not req: return
    if int(o.get("statusId") or 0) != ST_NEW or STORES.get(int(o.get("sajt") or 0)) != "Mamulya.lviv": return
    if float(o.get("payedAmount") or 0) > 0 or float(o.get("paymentAmount") or 0) <= 0 or order_age(o) > 2 * DAY: return
    c0 = (o.get("contacts") or [{}])[0] if isinstance(o.get("contacts"), list) else {}
    emv = c0.get("email"); em = (emv[0] if isinstance(emv, list) and emv else (emv or "")).strip()
    oid = str(o.get("id"))
    if "@" not in em or DB.execute("select 1 from sent where key=?", (f"opay:{oid}",)).fetchone(): return
    o = enrich_order(dict(o), body)
    if o.get("payment_method") and not o["_pm_text"]:  # вебхук без довідника — назву способу оплати беремо з API
        o = sd_order(oid) or o
    kind = pay_kind(o.get("payment_method"), o["_pm_text"])
    if not kind:
        print("pay-mail skip", oid, o.get("payment_method"), o["_pm_text"]); return
    cod, total = kind == "cod", float(o.get("paymentAmount") or 0)
    DB.execute("insert into sent values(?,?,?)", (0, f"opay:{oid}", time.time()))
    DB.execute("insert or ignore into maillog(k,kind,email,sent) values(?,?,?,?)", (f"b{oid}", f"pay_{kind}", em, time.time())); DB.commit()
    html = payment_html(cod, oid, total, req, (c0.get("fName") or "").strip(), o["_rows"], f"b{oid}")
    threading.Thread(target=send_email, args=(em, payment_subject(cod, oid, total), html), daemon=True).start()

def liqpay_sign(data):
    p = os.environ.get("LIQPAY_PRIVATE_KEY", "")
    return base64.b64encode(hashlib.sha1((p + data + p).encode()).digest()).decode()

def liqpay_checkout(order_id, amount, desc, sandbox=False):
    # per-order лінк: order_id = № заявки -> платіж матчиться в SalesDrive
    params = {"public_key": os.environ.get("LIQPAY_PUBLIC_KEY", ""), "version": "3",
        "action": "pay", "amount": amount, "currency": "UAH", "description": desc,
        "order_id": str(order_id), "result_url": f"{BASE_URL}/confirm?order={order_id}&paid=1",
        "server_url": f"{BASE_URL}/liqpay"}
    if sandbox: params["sandbox"] = "1"   # тест без реальних грошей (картка 4242…)
    data = base64.b64encode(json.dumps(params).encode()).decode()
    return data, liqpay_sign(data)

def esc(s): return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
def fmt_uah(n): return f"{float(n or 0):,.0f}".replace(",", " ") + " грн"

PAGE_CSS = """<meta name=viewport content="width=device-width,initial-scale=1">
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='%23f07269'%3E%3Cpath d='M12 21s-8-5.3-8-11a4.5 4.5 0 0 1 8-2.8 4.5 4.5 0 0 1 8 2.8c0 5.7-8 11-8 11z'/%3E%3C/svg%3E">
<style>*{box-sizing:border-box}body{margin:0;background:#faf7f5;font-family:-apple-system,Segoe UI,Roboto,sans-serif;color:#1a1a1a}
.wrap{max-width:420px;margin:0 auto;padding:16px}.card{background:#fff;border-radius:16px;border:1px solid #eee;overflow:hidden}
.hd{padding:22px 18px;border-bottom:1px solid #f0f0f0;display:flex;align-items:center;justify-content:center}.hd img{height:48px}
.bd{padding:18px}.muted{color:#888;font-size:13px}.ord{background:#faf7f5;border-radius:12px;padding:12px 14px;margin:10px 0 16px}
.ord .r{display:flex;justify-content:space-between;font-size:13px;padding:3px 0;color:#555}.ord .r b{color:#aaa;font-weight:600;margin-right:3px}.ord .pr{white-space:nowrap;padding-left:10px;color:#333}.ord .disc{color:#16a34a}
.ord .tot{display:flex;justify-content:space-between;font-size:15px;font-weight:600;color:#1a1a1a;border-top:1px solid #eee;margin-top:6px;padding-top:8px}
.q{font-size:17px;font-weight:600;margin:0 0 14px}
.note{background:#faf7f5;border-radius:10px;padding:10px 12px;margin-bottom:14px;font-size:13px;line-height:1.5;color:#555}
.bp{display:block;width:100%;height:54px;border:0;border-radius:12px;background:#16a34a;color:#fff;font-size:16px;font-weight:600;text-decoration:none;text-align:center;line-height:54px;margin-bottom:12px;cursor:pointer;animation:pulse 2.1s ease-in-out infinite}
.bp:active{opacity:.9}@keyframes pulse{0%,100%{transform:scale(1)}50%{transform:scale(1.035)}}
@media(prefers-reduced-motion:reduce){.bp{animation:none}}
.bs{display:block;width:100%;height:44px;border:1px solid #e3e3e3;border-radius:10px;background:#fff;color:#333;font-size:14px;text-decoration:none;text-align:center;line-height:44px;margin-bottom:10px}
.bg{display:block;width:100%;height:44px;line-height:44px;text-align:center;color:#999;font-size:14px;text-decoration:none;border:1px solid #eee;border-radius:10px;background:#fff;cursor:pointer;list-style:none}
.bg::-webkit-details-marker{display:none}details[open] .bg{margin-bottom:10px}
.ft{padding:12px 18px;border-top:1px solid #f0f0f0;font-size:13px;color:#888}.ft a{color:#f07269;text-decoration:none}
.ok{text-align:center;padding:26px 18px}.ok .ic{width:60px;height:60px;border-radius:50%;background:#e8f6ef;color:#1d9e75;font-size:30px;line-height:60px;margin:0 auto 14px}
.ok.gray .ic{background:#f0f0f0;color:#999}
.help{margin-top:6px}.help>summary{list-style:none;color:#888;font-size:13px;text-align:center;cursor:pointer;padding:10px}.help>summary::-webkit-details-marker{display:none}
.helpbody{font-size:13px;color:#555;line-height:1.5;padding:4px 2px}.helpbody p{margin:0 0 10px}.helpbody b{color:#333}
.hc{display:flex;gap:8px;margin-top:4px}.hc a{flex:1;text-align:center;border:1px solid #e3e3e3;border-radius:8px;padding:9px;color:#16a34a;text-decoration:none;font-size:13px}</style>"""

def page_shell(inner):
    return ("<!doctype html><html lang=uk><head><meta charset=utf-8><title>Mamulya.lviv</title>" + PAGE_CSS +
            "</head><body><div class=wrap><div class=card>" + inner +
            '<div class=ft>Питання? <a href="tel:' + PHONE_HREF + '">' + PHONE_TXT + "</a></div></div></div></body></html>").encode()

def confirm_page(o):
    oid = o.get("id")
    tok = esc(o.get("token") or "")
    is_dep = bool(o.get("_cod"))
    rws = (o.get("_rows") or [])[:8]
    rows = "".join('<div class=r><span><b>%d.</b> %s%s</span>%s</div>' % (
        i, esc(nm), (" ×%g" % q if q != 1 else ""),
        ('<span class=pr>%s</span>' % fmt_uah(unit * q)) if unit > 0 else "")
        for i, (nm, unit, q) in enumerate(rws, 1)) or '<div class=r><span>Замовлення</span></div>'
    cp = o.get("_coupon")
    if cp: rows += '<div class="r disc"><span>Купон %s</span><span class=pr>−%s</span></div>' % (esc(cp[0]), fmt_uah(cp[1]))
    dest = esc(o.get("shipping_address") or o.get("adresaDostavki") or "")
    deliv = ('<div class="muted" style="margin-top:8px">🚚 %s</div>' % dest) if dest else ""
    note = ('<div class=note>Завдаток <b>200 грн</b> підтверджує замовлення й <b>входить у вартість</b> — '
            'решту сплачуєте при отриманні.</div>') if is_dep else ""
    label = "Так, оплатити завдаток 200 грн" if is_dep else "Так, підтверджую"
    act = "pay" if is_dep else "confirm"
    reasons = "".join('<a class=bs href="/confirm?order=%s&do=decline&r=%d&t=%s">%s</a>' % (oid, rid, tok, esc(txt))
                      for txt, rid in DECLINE_REASONS)
    inner = (
        '<div class=hd><img src="https://mamulya.lviv.ua/uploads/images/logo-mamulya.png" alt="Mamulya.lviv"></div><div class=bd>'
        '<div class=muted>Замовлення</div><div style="font-size:20px;font-weight:600;margin:2px 0 4px">№ %s</div>'
        '<div class=ord>%s<div class=tot><span>Разом</span><span>%s</span></div>%s</div>'
        '%s<p class=q>Підтверджуєте замовлення?</p>'
        '<a class=bp href="/confirm?order=%s&do=%s&t=%s">%s</a>'
        '<details><summary class=bg>Замовлення не актуальне</summary><div style="margin-top:8px">%s</div></details>'
        '<details class=help><summary>Потрібна допомога?</summary><div class=helpbody>'
        '<p><b>Не вдалось оплатити завдаток?</b><br>Спробуйте ще раз або зверніться до нас — допоможемо оформити.</p>'
        '<p><b>Хочете змінити товари чи кількість?</b><br>Напишіть менеджеру — скоригуємо замовлення.</p>'
        '<p><b>Помилка в номері чи адресі?</b><br>Повідомте правильні дані — виправимо до відправки.</p>'
        '<div class=hc><a href="tel:+380636324010">Подзвонити</a>'
        '<a href="viber://chat?number=%%2B380636324010">Viber</a>'
        '<a href="https://t.me/+380636324010">Telegram</a></div>'
        '</div></details>'
        '</div>'
    ) % (oid, rows, fmt_uah(o.get("paymentAmount")), deliv, note, oid, act, tok, esc(label), reasons)
    return page_shell(inner)

def done_page(kind):
    if kind == "confirmed":
        inner = ('<div class="ok"><div class=ic>✓</div><p style="font-size:18px;font-weight:600;margin:0 0 6px">Дякуємо, підтверджено</p>'
                 '<p class=muted style="line-height:1.6">Готуємо замовлення до відправки. Надішлемо ТТН, щойно передамо на пошту.</p>'
                 '<a class=bs style="display:inline-block;padding:0 18px;margin-top:8px" href="https://t.me/%s">Стежити в Telegram</a></div>' % BOT_NAME)
    elif kind == "deposit_ok":
        inner = ('<div class="ok"><div class=ic>✓</div><p style="font-size:18px;font-weight:600;margin:0 0 6px">Завдаток отримано</p>'
                 '<p class=muted style="line-height:1.6">Замовлення підтверджено. Готуємо до відправки, решту сплатите при отриманні.</p></div>')
    else:
        inner = ('<div class="ok gray"><div class=ic>♡</div><p style="font-size:18px;font-weight:600;margin:0 0 6px">Дякуємо за відповідь</p>'
                 '<p class=muted style="line-height:1.6;margin-bottom:18px">Будемо раді бачити вас згодом. Якщо передумаєте — замовлення легко поновити.</p>'
                 '<a class=bp style="animation:none" href="https://mamulya.lviv.ua/?utm_source=confirm&utm_medium=winback">Завітати в магазин</a></div>')
    return page_shell(inner)

def info_page(text):
    return page_shell('<div class="ok gray"><div class=ic>•</div><p class=muted style="line-height:1.6">%s</p></div>' % esc(text))

def mark_recovered(oid, o):
    # клієнт підтвердив замовлення, що було в NOREPLY → це повернений нуджем
    try:
        if DB.execute("select 1 from noreply where order_id=?", (str(oid),)).fetchone():
            DB.execute("insert or ignore into recovered values(?,?,?)", (str(oid), time.time(), float(o.get("paymentAmount") or 0))); DB.commit()
    except Exception as e: print("recovered", e)

def handle_confirm(oid, do, reason, test=False, token=""):
    """Повертає (html_bytes, extra) для /confirm. extra={'liqpay':(data,sign)} якщо треба оплата."""
    try: o = sd_order(oid)
    except Exception as e:
        print("sd_order", e); return info_page("Не вдалось відкрити замовлення. Спробуйте пізніше."), None
    if not o: return info_page("Замовлення не знайдено."), None
    # ponytail: токен вимкнено на прохання — SalesDrive не дає його як SMS-змінну.
    # Увімкнути назад: розкоментувати нижче + додати &t=<токен> у SMS-лінк.
    # if (o.get("token") or "") != (token or ""):
    #     return info_page("Посилання недійсне або застаріле. Зателефонуйте нам."), None
    st = int(o.get("statusId") or 0)
    if st in (ST_CONFIRMED, 3, 4, 5, 11, 16):  # вже підтверджено/в роботі/відправлено
        return done_page("confirmed"), None
    if st in (ST_CANCELLED, 6, 7, 8, 15):
        return info_page("Це замовлення вже закрите. Якщо це помилка — зателефонуйте нам."), None
    is_dep = bool(o.get("_cod"))
    if do == "confirm" and not is_dep:
        sd_update(oid, {"statusId": ST_CONFIRMED}); mark_recovered(oid, o); return done_page("confirmed"), None
    if do == "decline":
        data = {"statusId": ST_CANCELLED}
        if reason in REASON_OK: data["rejectionReasonId"] = int(reason)
        sd_update(oid, data); return done_page("declined"), None
    if do == "pay" and is_dep:
        d, s = liqpay_checkout(oid, DEPOSIT, "Завдаток за замовлення №%s, Mamulya.lviv" % oid, sandbox=test)
        return None, (d, s)
    return confirm_page(o), None

def liqpay_submit(data, sign):
    # авто-POST форма на LiqPay-checkout
    return ("<!doctype html><meta charset=utf-8>"
            "<link rel=\"icon\" href=\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='%23f07269'%3E%3Cpath d='M12 21s-8-5.3-8-11a4.5 4.5 0 0 1 8-2.8 4.5 4.5 0 0 1 8 2.8c0 5.7-8 11-8 11z'/%3E%3C/svg%3E\">"
            "<body onload=document.f.submit()>"
            '<form name=f method=POST action="https://www.liqpay.ua/api/3/checkout" accept-charset=utf-8>'
            '<input type=hidden name=data value="%s"><input type=hidden name=signature value="%s">'
            "</form>Переходимо до оплати…</body>" % (data, sign)).encode()

def confirm_in_bot(chat_id, oid):
    try: o = sd_order(oid)
    except Exception as e: print("cfm order", e); o = None
    if not o: return send(chat_id, "Не знайшли це замовлення 🙈 Напишіть менеджеру.")
    st = int(o.get("statusId") or 0)
    if st in (ST_CONFIRMED, 3, 4, 5, 11, 16): return send(chat_id, "Це замовлення вже підтверджене ✅")
    if st in (ST_CANCELLED, 6, 7, 8, 15): return send(chat_id, "Це замовлення вже закрите.")
    items = ", ".join(r[0] for r in (o.get("_rows") or [])) or "замовлення"
    txt = f"Ваше замовлення №{oid}\n{items}\nРазом: {fmt_uah(o.get('paymentAmount'))}\n\nПідтверджуєте?"
    if o.get("_cod"):
        return send(chat_id, txt + "\n\nЗавдаток 200 грн підтверджує замовлення й входить у вартість.",
            [[("✅ Оплатити завдаток 200 грн", f"{BASE_URL}/confirm?order={oid}&do=pay&t={o.get('token','')}")], [("Замовлення не актуальне", f"cfmno:{oid}")]])
    return send(chat_id, txt, [[("✅ Так, підтверджую", f"cfmok:{oid}")], [("Замовлення не актуальне", f"cfmno:{oid}")]])

def cfm_do(chat_id, oid, reason):
    try:
        o = sd_order(oid)
        if not o: return send(chat_id, "Не знайшли замовлення 🙈")
        st = int(o.get("statusId") or 0)
        if reason is None:
            if st in (ST_CANCELLED, 6, 7, 8, 15): return send(chat_id, "Це замовлення вже закрите.")
            sd_update(oid, {"statusId": ST_CONFIRMED}); mark_recovered(oid, o)
            return send(chat_id, f"Дякуємо! Замовлення №{oid} підтверджено ✅ Готуємо до відправки 💚")
        data = {"statusId": ST_CANCELLED}
        if reason in REASON_OK: data["rejectionReasonId"] = int(reason)
        sd_update(oid, data)
        return send(chat_id, "Дякуємо за відповідь 🤍 Якщо передумаєте — замовлення легко поновити.")
    except Exception as e:
        print("cfm_do", e); return send(chat_id, "Ой, не вдалось 🙈 Напишіть менеджеру, будь ласка.")

# ---------- SalesDrive webhook ----------
HTTPServer.allow_reuse_address = True

class Hook(BaseHTTPRequestHandler):
    def do_POST(self):
        from urllib.parse import urlparse, parse_qs
        if urlparse(self.path).path == "/liqpay":  # LiqPay callback (підтверджена оплата завдатку)
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0)) or 0).decode("utf-8", "ignore")
            q = parse_qs(raw); data = q.get("data", [""])[0]; sign = q.get("signature", [""])[0]
            try:
                if data and sign == liqpay_sign(data):
                    p = json.loads(base64.b64decode(data).decode("utf-8", "ignore"))
                    if p.get("status") in ("success", "sandbox", "wait_accept") and float(p.get("amount") or 0) >= DEPOSIT:
                        sd_update(p.get("order_id"), {"statusId": ST_CONFIRMED})
                        oidp = str(p.get("order_id"))
                        if DB.execute("select 1 from spir_ev where kind='order' and oid=?", (oidp,)).fetchone() and not DB.execute("select 1 from spir_ev where kind='paid' and oid=?", (oidp,)).fetchone():
                            DB.execute("insert into spir_ev values('paid',?,?)", (oidp, time.time())); DB.commit()
            except Exception as e: print("liqpay", e)
            self.send_response(200); self.end_headers(); return
        if urlparse(self.path).path == "/spir":  # оформлення офера спіруліни → створення замовлення → LiqPay
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0)) or 0).decode("utf-8", "ignore")
            f = {k: (v[0] if v else "") for k, v in parse_qs(raw).items()}
            def _html(b):
                self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(b)
            fn = f.get("fName", "").strip(); ln = f.get("lName", "").strip()
            ph = f.get("phone", "").strip(); idx = "".join(c for c in f.get("index", "") if c.isdigit())
            city = f.get("city", "").strip()
            if not (fn and ln and len("".join(c for c in ph if c.isdigit())) >= 10 and len(idx) == 5 and city):
                return _html(spir_page("Заповніть усі поля. Телефон і 5-значний індекс — коректно."))
            try:
                oid = sd_create_order(fn, ln, ph, "Укрпошта, %s, індекс %s" % (city, idx))
                if not oid:
                    return _html(spir_page("Не вдалося оформити. Спробуйте ще раз або напишіть менеджеру."))
                DB.execute("insert into spir_ev values('order',?,?)", (str(oid), time.time())); DB.commit()
                d, s = liqpay_checkout(oid, SPIR["price"], "Спіруліна в таблетках 100 г — Mamulya.lviv")
                return _html(liqpay_submit(d, s))
            except Exception as e:
                print("spir", e); return _html(spir_page("Технічна помилка. Напишіть менеджеру, будь ласка."))
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or b"{}"))
        o = body.get("data", body)
        if isinstance(o, list): o = o[0]
        prev_status = (DB.execute("select status from orders where order_id=?", (str(o.get("id")),)).fetchone() or [None])[0]
        _ph, _items = save_order(o, product_names(body))
        abuse_check(o)
        try: pay_mail(o, body)  # реквізити для оплати — одразу після оформлення
        except Exception as e: print("pay-mail", e)
        # памятка на email КОЛИ замовлення поїхало (statusId 4 = Відправлено), один раз, під категорію товару
        try:
            if os.environ.get("MEMO_LIVE") == "1" and int(o.get("statusId") or 0) == 4 and prev_status != 4 and STORES.get(int(o.get("sajt") or 0)) == "Mamulya.lviv":
                c0 = (o.get("contacts") or [{}])[0] if isinstance(o.get("contacts"), list) else {}
                emv = c0.get("email"); em = (emv[0] if isinstance(emv, list) and emv else (emv or "")).strip()
                oid_ = str(o.get("id"))
                if "@" in em and not DB.execute("select 1 from sent where key=?", (f"omemo:{oid_}",)).fetchone():
                    dd = o.get("ord_delivery_data") or []
                    d0 = dd[0] if isinstance(dd, list) and dd else {}
                    ttn = d0.get("trackingNumber") or d0.get("declarationNumber") or d0.get("number") or ""
                    pm_opts = {x.get("value"): (x.get("text") or "") for x in ((((body.get("meta") or {}).get("fields") or {}).get("payment_method") or {}).get("options") or [])}
                    cod = is_cod(o.get("payment_method"), pm_opts.get(o.get("payment_method")))
                    DB.execute("insert into sent values(?,?,?)", (0, f"omemo:{oid_}", time.time()))
                    DB.execute("insert or ignore into maillog(k,kind,email,sent) values(?,?,?,?)", (f"p{oid_}", "memo", em, time.time())); DB.commit()
                    threading.Thread(target=send_email, args=(em, MEMO_SUBJECT, order_memo_html(_items, ttn, cod, f"p{oid_}")), daemon=True).start()
        except Exception as e: print("order-memo", e)
        # фіксуємо момент входу в NOREPLY (Mamulya) для авто-скасування на 7-й день
        try:
            oid_ = str(o.get("id"))
            if int(o.get("statusId") or 0) == 10 and STORES.get(int(o.get("sajt") or 0)) == "Mamulya.lviv":
                DB.execute("insert or ignore into noreply values(?,?)", (oid_, time.time()))
            else:
                DB.execute("delete from noreply where order_id=?", (oid_,))
            DB.commit()
        except Exception as e: print("noreply-track", e)
        # замовлення отримано (SOLD) → відкриваємо подарунки
        try:
            if int(o.get("statusId") or 0) == 5 and prev_status != 5:
                c0 = (o.get("contacts") or [{}])[0] if isinstance(o.get("contacts"), list) else {}
                ph_ = norm_phone((c0.get("phone") or [""])[0] if c0 else "")
                if ph_:
                    sold_cnt = DB.execute("select count(*) from orders where phone=? and status=5", (ph_,)).fetchone()[0]
                    for (cid_,) in DB.execute("select chat_id from customers where phone=?", (ph_,)):
                        limit_ = 2 + (DB.execute("select coalesce(bonus,0) from customers where chat_id=?", (cid_,)).fetchone() or [0])[0]
                        picked_ = DB.execute("select count(*) from gifts where chat_id=?", (cid_,)).fetchone()[0]
                        st_ = (DB.execute("select stage from customers where chat_id=?", (cid_,)).fetchone() or ["unknown"])[0]
                        if picked_ < limit_:
                            send(cid_, T["sold_open"]); show_menu(cid_, st_)
                        elif sold_cnt > 1:
                            DB.execute("update customers set bonus=coalesce(bonus,0)+1 where chat_id=?", (cid_,))
                            DB.execute("delete from gifts where chat_id=? and gift in ('coupon','znana10')", (cid_,)); DB.commit()
                            send(cid_, T["sold_open"]); show_menu(cid_, st_)
        except Exception as e: print("sold-open", e)
        # лист «забрали посилку»: знайомимо з лояльністю + подарунок (на кожне SOLD Mamulya, якщо MEMO_LIVE)
        try:
            if os.environ.get("DELIV_LIVE") == "1" and int(o.get("statusId") or 0) == 5 and prev_status != 5 and STORES.get(int(o.get("sajt") or 0)) == "Mamulya.lviv":
                c0d = (o.get("contacts") or [{}])[0] if isinstance(o.get("contacts"), list) else {}
                emv = c0d.get("email"); emd = (emv[0] if isinstance(emv, list) and emv else (emv or "")).strip()
                phd = norm_phone((c0d.get("phone") or [""])[0] if c0d else "")
                oidd = str(o.get("id"))
                if "@" in emd and not DB.execute("select 1 from sent where key=?", (f"odeliv:{oidd}",)).fetchone():
                    total = loyal_total(phd) if LOYAL_TERMS else (DB.execute("select coalesce(sum(amount),0) from orders where phone=? and status=5", (phd,)).fetchone()[0] or 0)
                    cur, nxt = level_of(total)
                    nm = (c0d.get("fName") or "").strip()
                    has_gift = bool(DB.execute("select 1 from gifts g join customers c on c.chat_id=g.chat_id where c.phone=? limit 1", (phd,)).fetchone())
                    bot_url = f"{BASE_URL}/eb?o={oidd}"  # через редірект /eb: ловимо клік ще до Telegram, тоді → ?start=em<oid>
                    DB.execute("insert into sent values(?,?,?)", (0, f"odeliv:{oidd}", time.time()))
                    DB.execute("insert or ignore into maillog(k,kind,email,sent) values(?,?,?,?)", (f"d{oidd}", "delivered", emd, time.time())); DB.commit()
                    threading.Thread(target=send_email, args=(emd, DELIVERED_SUBJECT, delivered_html(nm, total, cur, nxt, bot_url, has_gift, f"d{oidd}")), daemon=True).start()
        except Exception as e: print("delivered-mail", e)
        # скасували замовлення, з якого клієнт уже взяв подарунки → алерт
        try:
            if int(o.get("statusId") or 0) in (6, 13) and prev_status not in (6, 13):
                cid_row = DB.execute("select chat_id from customers where order_id=?", (str(o.get("id")),)).fetchone()
                if cid_row:
                    g = DB.execute("select count(*) from gifts where chat_id=?", (cid_row[0],)).fetchone()[0]
                    if g:
                        for a in ADMINS: send(a, f"⚠️ <b>Скасовано замовлення №{o.get('id')}</b>, з якого клієнт уже забрав {g} подарунк(и) в боті. Гляньте картку клієнта в кабінеті.")
        except Exception as e: print("cancel-alert", e)
        self.send_response(200); self.end_headers()
    def do_PUT(self):
        from urllib.parse import urlparse, parse_qs
        u = urlparse(self.path)
        if u.path == "/legacy" and parse_qs(u.query).get("key", [""])[0] == os.environ.get("ADMIN_KEY", ""):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8", "ignore")
            n_ = 0
            for line in body.splitlines():
                parts = [p.strip().strip('"') for p in line.replace(";", ",").split(",")]
                ids = [p for p in parts if p.isdigit() and 6 <= len(p) <= 12]
                if ids:
                    name = next((p for p in parts if p and not p.isdigit()), "")
                    ph = next((p for p in parts if p.isdigit() and len(p) >= 10 and p.startswith(("38", "0"))), "")
                    DB.execute("insert or ignore into legacy(chat_id, name, phone, added) values(?,?,?,?)", (int(ids[0]), name[:60], ph, time.time())); n_ += 1
            DB.commit()
            self.send_response(200); self.end_headers(); self.wfile.write(f"imported {n_}".encode()); return
        self.send_response(404); self.end_headers()

    def do_GET(self):
        from urllib.parse import urlparse, parse_qs
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        authed = qs.get("key", [""])[0] == os.environ.get("ADMIN_KEY", "")
        if u.path == "/dbdump":  # consistent SQLite snapshot for server migration; Bearer ADMIN_KEY only (no key in URL/logs)
            ak = os.environ.get("ADMIN_KEY", "")
            if not ak or self.headers.get("Authorization", "") != f"Bearer {ak}":
                self.send_response(403); self.end_headers(); return
            import tempfile
            with tempfile.NamedTemporaryFile(suffix=".db") as tf:
                dst = sqlite3.connect(tf.name); DB.backup(dst); dst.close()
                data = open(tf.name, "rb").read()
            self.send_response(200); self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data); return
        if u.path == "/r":  # публічний: клієнт тисне кнопку розсилки → лог кліку → редирект
            pid = int(qs.get("p", ["0"])[0] or 0); cid = int(qs.get("c", ["0"])[0] or 0)
            dest = qs.get("u", [""])[0]
            d = urlparse(dest)
            target = dest if d.scheme in ("http", "https") and (d.hostname or "") in ALLOWED_HOSTS else "https://mamulya.lviv.ua"
            try: DB.execute("insert into clicks values(?,?,?)", (pid, cid, time.time())); DB.commit()
            except Exception as e: print("click", e)
            self.send_response(302); self.send_header("Location", target); self.end_headers(); return
        if u.path == "/track":  # публічний: брендова сторінка трекінгу (статус з API Нової Пошти)
            ttn = "".join(c for c in qs.get("ttn", [""])[0] if c.isdigit())[:18]
            d = np_track(ttn) if len(ttn) >= 10 else {}
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers()
            self.wfile.write(track_page(ttn, d).encode()); return
        if u.path == "/clicklog":  # публічний: Worker логить клік (без редиректу)
            try: DB.execute("insert into clicks values(?,?,?)", (int(qs.get("p", ["0"])[0] or 0), int(qs.get("c", ["0"])[0] or 0), time.time())); DB.commit()
            except Exception as e: print("clicklog", e)
            self.send_response(204); self.end_headers(); return
        if u.path == "/px":  # публічний: піксель відкриття листа ?k=KEY
            k = qs.get("k", [""])[0][:40]
            if k:
                try: DB.execute("update maillog set opened=? where k=? and opened=0", (time.time(), k)); DB.commit()
                except Exception as e: print("px", e)
            self.send_response(200); self.send_header("Content-Type", "image/gif"); self.send_header("Cache-Control", "no-store"); self.end_headers()
            self.wfile.write(base64.b64decode("R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7")); return
        if u.path == "/watch" and authed:  # живий стан сторожа сайту
            st, now = WATCH_STATE, time.time()
            out = "🛡 Сторож Znana\n"
            out += ("не запущений!\n" if not st["started"] else
                    f"працює {int((now - st['started']) / 60)} хв, кіл перевірок: {st['runs']}, "
                    f"останнє {int(now - st['last_run'])} с тому\n")
            out += f"кому йдуть тривоги: {len(ADMINS)} адмін(и){' — ПОРОЖНЬО, алерти нікуди не підуть!' if not ADMINS else ''}\n\n"
            for name, url, _ in WATCH:
                c = st["checks"].get(name)
                if not c: out += f"? {name} — ще не перевіряв\n"; continue
                mark = "🟢" if c["good"] else "🔴"
                out += f"{mark} {name} — {int(now - c['at'])} с тому"
                if not c["good"]: out += f" · {c['why']}"
                if c["fail_count"]: out += f" · провалів від старту: {c['fail_count']}"
                out += "\n"
            out += "\nПослідні провали:\n"
            out += "".join(f"{time.strftime('%d.%m %H:%M', time.localtime(t))} · {n} · {w}\n"
                           for t, n, w in reversed(st["log"][-30:])) or "жодного від старту\n"
            self.send_response(200); self.send_header("Content-Type", "text/plain; charset=utf-8"); self.end_headers()
            self.wfile.write(out.encode()); return
        if u.path == "/clicksclean" and authed:  # прибрати синтетичні тест-кліки
            nd = DB.execute("delete from clicks where chat_id in (0, 88888)").rowcount
            DB.commit()
            self.send_response(200); self.end_headers(); self.wfile.write(f"deleted {nd} synthetic clicks".encode()); return
        if u.path == "/mailstats" and authed:  # статистика листів: відкриття + перехід у бот
            rows = DB.execute("select kind, count(*), sum(case when opened>0 then 1 else 0 end), "
                              "sum(case when entered>0 then 1 else 0 end), sum(newuser) from maillog group by kind order by kind").fetchall()
            out = "📧 Статистика листів\n(лист «memo» = памятка «в дорозі», «delivered» = «забрали», «pay_iban» / «pay_cod» = реквізити для оплати)\n\n"
            for kind, n, op, ent, nu in rows:
                op, ent, nu = op or 0, ent or 0, nu or 0
                out += (f"{kind}: надіслано {n}\n"
                        f"  відкрито {op} ({op/n*100:.0f}%)\n"
                        f"  перейшли в бот {ent} ({ent/n*100:.0f}%), з них НОВІ (догнали листом) {nu}\n\n")
            if not rows: out += "ще нема даних"
            self.send_response(200); self.send_header("Content-Type", "text/plain; charset=utf-8"); self.end_headers()
            self.wfile.write(out.encode()); return
        if u.path == "/popupconv" and authed:  # конверсія попапних (src=promo): скільки купили, за який час, чи через розсилку
            total = DB.execute("select count(*) from customers where src='promo'").fetchone()[0]
            wph = DB.execute("select count(*) from customers where src='promo' and coalesce(phone,'')!=''").fetchone()[0]
            conv = DB.execute("select c.created, min(o.ts), c.chat_id from customers c join orders o on o.phone=c.phone and o.status=5 "
                              "where c.src='promo' and coalesce(c.phone,'')!='' group by c.chat_id").fetchall()
            DAY = 86400
            buckets = {"того ж дня": 0, "1–7 днів": 0, "8–30 днів": 0, "понад 30 днів": 0}
            assisted = 0
            for created, first_sold, cid in conv:
                d = (first_sold or 0) - (created or 0)
                if time.strftime("%Y-%m-%d", time.localtime(created)) == time.strftime("%Y-%m-%d", time.localtime(first_sold)): buckets["того ж дня"] += 1
                elif d <= 7 * DAY: buckets["1–7 днів"] += 1
                elif d <= 30 * DAY: buckets["8–30 днів"] += 1
                else: buckets["понад 30 днів"] += 1
                if DB.execute("select 1 from clicks cl where cl.chat_id=? and cl.ts<? limit 1", (cid, first_sold)).fetchone(): assisted += 1
            nc = len(conv)
            love7 = DB.execute("select count(*), coalesce(sum(amount),0) from orders where upper(coalesce(coupon,''))='LOVE7' and status=5").fetchone()
            out = "🪧 Конверсія попапних (SEO-попап −7%, вхід у бот)\n\n"
            out += f"Усього попапних у боті: {total}\n  з них лишили телефон: {wph}\n  з них КУПИЛИ (отримане): {nc}"
            out += f" ({nc/wph*100:.0f}% від тих, хто з телефоном)\n\n" if wph else "\n\n"
            out += "⏱ Час до першої покупки:\n" + "".join(f"  {k}: {v} ({v/nc*100:.0f}%)\n" for k, v in buckets.items()) if nc else "⏱ ще нема покупок\n"
            out += f"\n📬 З допомогою розсилки (клікнули розсилку ДО покупки): {assisted} з {nc}\n"
            out += f"\n🎟 Замовлень з кодом LOVE7 (попап −7%), отриманих: {love7[0]} на {love7[1]:,.0f} грн".replace(",", " ")
            out += "\n\n⚠️ Вимірюється лише по тих, хто лишив телефон у боті. Хто зайшов за кодом і не лишив телефон — покупку не прив'язати (код LOVE7 статичний). Щоб бачити ВСІХ — давати персональні коди або брати телефон на вході."
            self.send_response(200); self.send_header("Content-Type", "text/plain; charset=utf-8"); self.end_headers()
            self.wfile.write(out.encode()); return
        if u.path == "/exclmen" and authed:  # виключити чоловіків із запланованої ?id=N (за іменем)
            sid = int(qs.get("id", ["0"])[0] or 0)
            seg = (DB.execute("select seg from scheduled where id=?", (sid,)).fetchone() or [""])[0]
            n_ = 0
            for cid in resolve_ids((seg or "").lower()):
                ph = (DB.execute("select coalesce(phone,'') from customers where chat_id=?", (cid,)).fetchone() or [""])[0]
                if looks_male(name_of(cid, ph)):
                    if DB.execute("insert or ignore into sched_excl values(?,?)", (sid, cid)).rowcount: n_ += 1
            DB.commit()
            self.send_response(200); self.end_headers(); self.wfile.write(f"excluded {n_} men from #{sid}".encode()); return
        if u.path == "/exclbought" and authed:  # виключити тих, хто вже купив товар за ключем ?id=N&kw=уртк,уховик
            sid = int(qs.get("id", ["0"])[0] or 0)
            kws = [k for k in qs.get("kw", [""])[0].split(",") if k]
            seg = (DB.execute("select seg from scheduled where id=?", (sid,)).fetchone() or [""])[0]
            n_ = 0
            for cid in resolve_ids((seg or "").lower()):
                ph = (DB.execute("select coalesce(phone,'') from customers where chat_id=?", (cid,)).fetchone() or [""])[0]
                if ph and any(DB.execute("select 1 from orders where phone=? and status not in (6,7,13,15,8) and items like ? limit 1", (ph, f"%{k}%")).fetchone() for k in kws):
                    if DB.execute("insert or ignore into sched_excl values(?,?)", (sid, cid)).rowcount: n_ += 1
            DB.commit()
            self.send_response(200); self.end_headers(); self.wfile.write(f"excluded {n_} buyers from #{sid}".encode()); return
        if u.path == "/schedpreview" and authed:  # надіслати прев'ю розсилки ?id=N лише адмінам (перегляд перед запуском)
            sid = qs.get("id", [""])[0]
            row = DB.execute("select seg,body,btn,coalesce(img,'') from scheduled where id=?", (sid,)).fetchone()
            if not row:
                msg = "not found"
            else:
                seg, body, btn_s, img = row
                btn = [tuple(x.split("|", 1)) for x in btn_s.split("||") if x] or None
                kb = [[(b[0], add_utm(b[1], seg))] for b in btn] if btn else None
                n = 0
                for a in ADMINS:
                    try:
                        send(a, "👁 <b>Прев'ю розсилки #" + str(sid) + "</b> (так її побачать клієнти):")
                        send_photo_url(a, img, body, kb) if img else send(a, body, kb)
                        n += 1
                    except Exception as e: print("preview", e)
                msg = f"прев'ю #{sid} надіслано {n} адмінам у Telegram"
            self.send_response(200); self.send_header("Content-Type", "text/plain; charset=utf-8"); self.end_headers()
            self.wfile.write(msg.encode()); return
        if u.path == "/scheddel" and authed:  # скасувати заплановану розсилку ?id=N
            sid = int(qs.get("id", ["0"])[0] or 0)
            nd = DB.execute("delete from scheduled where id=? and done=0", (sid,)).rowcount
            DB.commit()
            self.send_response(200); self.end_headers(); self.wfile.write(f"deleted {nd}".encode()); return
        if u.path == "/schededit" and authed:  # оновити ТІЛЬКИ текст запланованої ?id=N&body=... (час/сегмент/фото/кнопка лишаються)
            sid = int(qs.get("id", ["0"])[0] or 0); body = qs.get("body", [""])[0]
            n = DB.execute("update scheduled set body=? where id=? and done=0", (body, sid)).rowcount if (sid and body) else 0
            DB.commit()
            cur = DB.execute("select body from scheduled where id=?", (sid,)).fetchone()
            self.send_response(200); self.send_header("Content-Type", "text/plain; charset=utf-8"); self.end_headers()
            self.wfile.write((f"updated={n} id={sid}\n---\n" + (cur[0] if cur else "")).encode()); return
        if u.path == "/schedadd" and authed:  # запланувати розсилку: ?cmd=ДД.ММ ГГ:ХХ сегмент текст || кнопка
            try:
                sid, run_ts, seg, cnt = add_scheduled(qs.get("cmd", [""])[0])
                msg = f"scheduled #{sid} {seg} {time.strftime('%d.%m %H:%M', time.localtime(run_ts))} ~{cnt}"
            except Exception as e:
                msg = f"error: {e}"
            self.send_response(200); self.end_headers(); self.wfile.write(msg.encode()); return
        if u.path == "/schednow" and authed:  # миттєво відправити заплановану розсилку (не чекати годинного тіку)
            sid = qs.get("id", [""])[0]
            row = DB.execute("select id,seg,body,btn,coalesce(img,'') from scheduled where id=? and done=0", (sid,)).fetchone()
            if not row:
                msg = "not found or already sent"
            else:
                _id, seg, body, btn_s, img = row
                btn = [tuple(x.split("|", 1)) for x in btn_s.split("||") if x] or None
                excl = {r[0] for r in DB.execute("select chat_id from sched_excl where sid=?", (_id,))}
                ok, total = run_broadcast(seg or None, body, btn, img or None, excl)
                DB.execute("update scheduled set done=1, sent=?, total=? where id=?", (ok, total, _id)); DB.commit()
                msg = f"sent {ok}/{total} ({seg or 'всі'})"
            if qs.get("raw", [""])[0] == "1":
                self.send_response(200); self.end_headers(); self.wfile.write(msg.encode()); return
            self.send_response(302); self.send_header("Location", f"/posts?key={os.environ.get('ADMIN_KEY','')}"); self.end_headers(); return
        if u.path == "/resendmiss" and authed:  # дослати розсилку #id лише тим, хто НЕ отримав (виключаємо вже доставлених цього ж тексту)
            sid = qs.get("id", [""])[0]
            row = DB.execute("select seg,body,btn,coalesce(img,'') from scheduled where id=?", (sid,)).fetchone()
            if not row:
                msg = "not found"
            else:
                seg, body, btn_s, img = row
                btn = [tuple(x.split("|", 1)) for x in btn_s.split("||") if x] or None
                got = set()
                for (p,) in DB.execute("select id from posts where text=?", (body,)):
                    got |= {r[0] for r in DB.execute("select chat_id from sent where key=?", (f"post:{p}",))}
                ok, total = run_broadcast(seg or None, body, btn, img or None, got)
                msg = f"resent {ok}/{total} (excluded already-delivered {len(got)})"
            self.send_response(200); self.end_headers(); self.wfile.write(msg.encode()); return
        if u.path == "/whyme" and authed:  # діагностика: чому адмін(и) не в сегменті розсилки
            seg = qs.get("seg", ["buyers~bought:автокрісл"])[0]
            in_seg = set(resolve_ids(seg)); lines = [f"сегмент: {seg} ({len(in_seg)} осіб)"]
            for a in ADMINS:
                cust = DB.execute("select coalesce(phone,''), coalesce(blocked,0) from customers where chat_id=?", (a,)).fetchone()
                ph = cust[0] if cust else ""
                sold = DB.execute("select count(*) from orders where phone=? and status not in (6,7,13,15,8)", (ph,)).fetchone()[0] if ph else 0
                allo = DB.execute("select count(*), coalesce(group_concat(distinct status),'') from orders where phone=?", (ph,)).fetchone() if ph else (0, "")
                lines.append(f"admin {a}: в_customers={'так' if cust else 'НІ'} · телефон={'є' if ph else 'нема'} · blocked={'так' if cust and cust[1] else 'ні'} · SOLD-замовлень={sold} · усього_замовлень={allo[0]} (статуси: {allo[1] or '—'}) · у_сегменті={'ТАК' if a in in_seg else 'НІ'}")
            self.send_response(200); self.send_header("Content-Type", "text/plain; charset=utf-8"); self.end_headers()
            self.wfile.write("\n".join(lines).encode()); return
        if u.path == "/confirm":  # публічний: сторінка підтвердження замовлення (NOREPLY-нудж)
            oid = qs.get("order", [""])[0]; do = qs.get("do", [""])[0]; reason = qs.get("r", [""])[0]
            test = qs.get("test", [""])[0] == "1"; token = qs.get("t", [""])[0]
            if qs.get("paid", [""])[0] == "1":   # повернення з LiqPay — подяка без токена
                body = done_page("deposit_ok")
            elif oid.isdigit():
                html, extra = handle_confirm(oid, do, reason, test, token)
                body = liqpay_submit(*extra) if extra else html
            else:
                body = info_page("Некоректне посилання.")
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(body); return
        if u.path in ("/spir.jpg", "/home.jpg", "/gift.jpg", "/beaba.jpg"):  # банери розсилок (бот віддає сам)
            _D = os.path.dirname(os.path.abspath(__file__))
            fn = {"/spir.jpg": _SPIR_IMG, "/home.jpg": os.path.join(_D, "home-wear.jpg"),
                  "/gift.jpg": os.path.join(_D, "gift_collage.jpg"), "/beaba.jpg": os.path.join(_D, "beaba.jpg")}[u.path]
            try:
                with open(fn, "rb") as fh: data = fh.read()
                self.send_response(200); self.send_header("Content-Type", "image/jpeg")
                self.send_header("Cache-Control", "public, max-age=86400"); self.end_headers(); self.wfile.write(data)
            except Exception as e:
                print("banner", u.path, e); self.send_response(404); self.end_headers()
            return
        if u.path.startswith("/b/") and u.path.lower().endswith((".jpg", ".jpeg", ".png", ".gif")):  # загальний хост банерів з banners/
            fn = os.path.join(os.path.dirname(os.path.abspath(__file__)), "banners", os.path.basename(u.path))
            try:
                with open(fn, "rb") as fh: data = fh.read()
                self.send_response(200); self.send_header("Content-Type", {"png": "image/png", "gif": "image/gif"}.get(fn.lower().rsplit(".", 1)[-1], "image/jpeg"))
                self.send_header("Cache-Control", "public, max-age=86400"); self.end_headers(); self.wfile.write(data)
            except Exception as e:
                print("banner_b", u.path, e); self.send_response(404); self.end_headers()
            return
        if u.path == "/eb":  # клік по кнопці «в бот» з листа → лог + редірект у Telegram deep-link
            oid = "".join(c for c in qs.get("o", [""])[0] if c.isdigit())[:12]
            try: DB.execute("update maillog set clicked=? where k=? and clicked=0", (time.time(), f"d{oid}")); DB.commit()
            except Exception as e: print("eb", e)
            bot = os.environ.get("BOT_NAME", "mamulyalvivbot")
            self.send_response(302); self.send_header("Location", f"https://t.me/{bot}?start=em{oid}")
            self.send_header("Cache-Control", "no-store"); self.end_headers(); return
        if u.path == "/es":  # клік на сайт із памятки → лог (maillog p{oid}) + редірект на дозволений сайт
            oid = "".join(c for c in qs.get("o", [""])[0] if c.isdigit())[:12]
            dest = qs.get("u", [""])[0]
            dd = urlparse(dest)
            target = dest if dd.scheme in ("http", "https") and (dd.hostname or "") in ALLOWED_HOSTS else "https://mamulya.lviv.ua"
            try: DB.execute("update maillog set clicked=? where k=? and clicked=0", (time.time(), f"p{oid}")); DB.commit()
            except Exception as e: print("es", e)
            self.send_response(302); self.send_header("Location", target)
            self.send_header("Cache-Control", "no-store"); self.end_headers(); return
        if u.path == "/spir":  # публічна сторінка оформлення офера спіруліни
            try: DB.execute("insert into spir_ev values('open','',?)", (time.time(),)); DB.commit()
            except Exception as e: print("spir open", e)
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(spir_page()); return
        if u.path == "/stats.json" and authed:
            LAUNCH = 1789045200
            def n(q, *a): return DB.execute(q, a).fetchone()[0]
            nc = n("select count(*) from customers")
            orders_since = n(f"select count(*) from orders where ts>={LAUNCH} and status not in (6,7,13,15,8) and store in ('Mamulya.lviv','Modnamama','Znana Mama')")
            entered = n(f"select count(*) from customers where created>={LAUNCH}")
            base = base_levels(); lc = {}
            for _, _, nm, *_ in base: lc[nm] = lc.get(nm, 0) + 1
            data = {
                "bot": "Mamulya Family",
                "customers": nc,
                "with_phone": n("select count(*) from customers where phone!=''"),
                "orders_since_launch": orders_since,
                "entered_from_sms": entered,
                "gifts_chosen": n("select count(*) from gifts"),
                "gifts_by_type": dict(DB.execute("select gift, count(*) from gifts group by gift").fetchall()),
                "sources": dict(DB.execute("select coalesce(nullif(src,''),'—'), count(*) from customers group by 1").fetchall()),
                "levels": {k: lc.get(k, 0) for k in ("Діамант", "VIP", "Смарт", "Базовий")},
                "migration_sent": n("select count(*) from sent where key='mig1'"),
                "migration_entered": n("select count(*) from legacy l where exists(select 1 from customers c where c.chat_id=l.chat_id)"),
                "coupon_orders": dict(DB.execute(f"select case when coupon like 'MMBOT%' then 'MMBOT' when coupon like 'ZNBOT%' then 'ZNBOT' else coupon end, count(*) from orders where coupon!='' and ts>={LAUNCH} group by 1").fetchall()),
                "ts": int(time.time()),
            }
            self.send_response(200); self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*"); self.end_headers()
            self.wfile.write(json.dumps(data, ensure_ascii=False).encode()); return
        if u.path == "/sync" and authed:
            pages = int(qs.get("pages", ["1"])[0])
            threading.Thread(target=lambda: print("manual sync:", sync_orders(pages)), daemon=True).start()
            self.send_response(200); self.end_headers(); self.wfile.write(b"sync started"); return
        if u.path == "/seedweek" and authed:
            # ставить три заплановані розсилки тижня (ПН doman / ВТ nobuy / СР near); ідемпотентно
            IMG = "https://mamulya.lviv.ua/uploads/shop/products/large/20e9abf2c47140a5ce2b2a3fd7163f01.png"
            PROD = "Подивитись картки|https://mamulya.lviv.ua/kartki-domana-lipoland-a6"
            MAM = "🛍 На Mamulya.lviv|https://mamulya.lviv.ua"
            doman = ("🧒 <b>Новинка від Ліполенд — картки Домана!</b>\n\n"
                     "Картки для раннього розвитку малюка:\n• яскраві зображення й слова\n"
                     "• тренують увагу, памʼять і мовлення\n• підходять з перших місяців\n\n"
                     "📐 Формат А6 — компактні, зручно брати з собою.\n\nСаме для вашого віку 🤍")
            nobuy = ("Знаєте, що нас найбільше тішить? 💗\nВже понад <b>8 000 мам</b> обрали нас для себе й свого малюка.\n\n"
                     "🎁 А на першу покупку діє <b>−7%</b> — промокод <b>LOVE7</b>.\n\n"
                     "Вагаєтесь із вибором? Напишіть — залюбки підкажемо 🤍")
            near = ("{імя}, вам лишилось зовсім трохи 💗\n\n"
                    "✨ Ще <b>{залишок} грн</b> покупок — і відкривається постійна знижка <b>{рівень}</b>.\n"
                    "📌 Зараз разом у ваших покупках: <b>{сума} грн</b>.\n\n"
                    "Знижка діє завжди й ніколи не згорає — застосовується автоматично, щойно ви залогінені на сайті 🤍\n\n"
                    "💎 Перевірити рівень — кнопка «Мій рівень» тут у боті.")
            yr = time.localtime().tm_year
            plan = [("doman", 5, doman, PROD, IMG), ("nobuy", 6, nobuy, MAM, ""), ("near", 7, near, MAM, "")]
            out = []
            for seg, day, body, btn, img in plan:
                rts = time.mktime((yr, 10, day, 11, 0, 0, 0, 0, -1))
                DB.execute("delete from scheduled where done=0 and seg=?", (seg,))  # прибрати попередній чернетковий, щоб не дублити
                DB.execute("insert into scheduled(run_ts,seg,body,btn,img) values(?,?,?,?,?)", (rts, seg, body, btn, img))
                out.append(f"{seg} {time.strftime('%d.%m %H:%M', time.localtime(rts))}")
            DB.commit()
            self.send_response(200); self.end_headers(); self.wfile.write(("seeded: " + "; ".join(out)).encode()); return
        if u.path == "/preview" and authed:
            # тестова відправка трьох запланованих розсилок лише адмінам (сегменти не чіпаємо)
            IMG = "https://mamulya.lviv.ua/uploads/shop/products/large/20e9abf2c47140a5ce2b2a3fd7163f01.png"
            MAM = ("🛍 На Mamulya.lviv", "https://mamulya.lviv.ua")
            PROD = ("Подивитись картки", "https://mamulya.lviv.ua/kartki-domana-lipoland-a6")
            doman = ("🧒 <b>Новинка від Ліполенд — картки Домана!</b>\n\n"
                     "Картки для раннього розвитку малюка:\n"
                     "• яскраві зображення й слова\n"
                     "• тренують увагу, памʼять і мовлення\n"
                     "• підходять з перших місяців\n\n"
                     "📐 Формат А6 — компактні, зручно брати з собою.\n\n"
                     "Саме для вашого віку 🤍")
            nobuy = ("Знаєте, що нас найбільше тішить? 💗\n"
                     "Вже понад <b>8 000 мам</b> обрали нас для себе й свого малюка.\n\n"
                     "🎁 А на першу покупку діє <b>−7%</b> — промокод <b>LOVE7</b>.\n\n"
                     "Вагаєтесь із вибором? Напишіть — залюбки підкажемо 🤍")
            near_t = ("{імя}, вам лишилось зовсім трохи 💗\n\n"
                      "✨ Ще <b>{залишок} грн</b> покупок — і відкривається постійна знижка <b>{рівень}</b>.\n"
                      "📌 Зараз разом у ваших покупках: <b>{сума} грн</b>.\n\n"
                      "Знижка діє завжди й ніколи не згорає — застосовується автоматично, щойно ви залогінені на сайті 🤍\n\n"
                      "💎 Перевірити рівень — кнопка «Мій рівень» тут у боті.")
            sent = 0
            for a in ADMINS:
                try:
                    send(a, "🔧 <b>Три тестові розсилки</b> (лише вам, сегменти не чіпала). Нижче — ПН (фото), ВТ, СР. У СР імʼя/сума/рівень підставляються під кожного:")
                    send_photo_url(a, IMG, doman, [[PROD]])
                    send(a, nobuy, [[MAM]])
                    near = personalize(near_t, a)
                    if "{сума} грн" in near or " 0 грн" in near:  # у адміна нема покупок у базі — показуємо приклад
                        near = ("Оля, вам лишилось зовсім трохи 💗\n\n"
                                "✨ Ще <b>300 грн</b> покупок — і відкривається постійна знижка <b>3%</b>.\n"
                                "📌 Зараз разом у ваших покупках: <b>4 200 грн</b>.\n\n"
                                "Знижка діє завжди й ніколи не згорає — застосовується автоматично, щойно ви залогінені на сайті 🤍\n\n"
                                "💎 Перевірити рівень — кнопка «Мій рівень» тут у боті.\n\n"
                                "<i>(приклад заповнення — кожен клієнт отримає свої цифри)</i>")
                    send(a, near, [[MAM]])
                    sent += 1
                except Exception as e: print("preview", e)
            self.send_response(200); self.end_headers(); self.wfile.write(f"preview sent to {sent} admins".encode()); return
        if u.path == "/segments.csv" and authed:
            self.send_response(200); self.send_header("Content-Type", "text/csv; charset=utf-8"); self.end_headers()
            in_bot = {ph for (ph,) in DB.execute("select distinct coalesce(phone,'') from customers where coalesce(phone,'')!=''")}
            rows = ["phone;name;total;level;discount;next_level;to_next;in_bot"]
            for ph, total, lvl, pc, nx, need in base_levels():
                nm = (DB.execute("select name from names where phone=?", (ph,)).fetchone() or [""])[0]
                rows.append(f"{ph};{nm};{total:.0f};{lvl};{pc};{nx};{need:.0f};{1 if ph in in_bot else 0}")
            self.wfile.write("\n".join(rows).encode()); return
        if u.path == "/b2b" and authed:
            ph = qs.get("phone", [""])[0]
            if DB.execute("select 1 from b2b where phone=?", (ph,)).fetchone():
                DB.execute("delete from b2b where phone=?", (ph,))
                DB.execute("update customers set stage='unknown' where phone=?", (ph,))
            else:
                DB.execute("insert or ignore into b2b values(?)", (ph,))
                DB.execute("update customers set stage='b2b' where phone=?", (ph,))
            DB.commit()
            cid = qs.get("id", ["0"])[0]
            self.send_response(302); self.send_header("Location", f"/client?key={os.environ.get('ADMIN_KEY','')}&id={cid}"); self.end_headers(); return
        if u.path == "/near" and authed:
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers()
            self.wfile.write(near_page().encode()); return
        if u.path == "/loyal" and authed:  # баланс лояльності за правилом програми — для AntiAge-бота (той самий ADMIN_KEY)
            ph = norm_phone(qs.get("phone", [""])[0])
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
            self.wfile.write(json.dumps({"phone": ph, "total": loyal_total(ph, terms=True) if ph else 0}).encode()); return
        if u.path == "/storefix" and authed:  # запустити дозаливку магазину (фоново, ~1 запит/хв); повторний виклик — лише статус
            if qs.get("go", [""])[0] == "1" and not STOREFIX["running"]:
                threading.Thread(target=storefix_run, daemon=True).start(); time.sleep(0.5)
            self.send_response(200); self.send_header("Content-Type", "text/plain; charset=utf-8"); self.end_headers()
            self.wfile.write(storefix_line().encode()); return
        if u.path == "/loyalcheck" and authed:  # read-only: хто змінить рівень за правилом LOYAL_RULE=terms
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers()
            self.wfile.write(loyalcheck_page().encode()); return
        if u.path == "/posts" and authed:
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers()
            self.wfile.write(posts_page(qs.get("month", [""])[0]).encode()); return
        if u.path == "/kpi" and authed:
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers()
            self.wfile.write(kpi_page(qs.get("store", [None])[0]).encode()); return
        if u.path == "/seo" and authed:
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers()
            self.wfile.write(seo_page(qs.get("store", [None])[0]).encode()); return
        if u.path == "/behavior" and authed:
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers()
            self.wfile.write(behavior_page(qs.get("m", [""])[0]).encode()); return
        if u.path == "/gaeventsrefresh" and authed:   # GA4 івенти сайту → ga_cache
            threading.Thread(target=ga_events_refresh, daemon=True).start()
            self.send_response(302); self.send_header("Location", f"/behavior?key={os.environ.get('ADMIN_KEY','')}"); self.end_headers(); return
        if u.path == "/kpirefresh" and authed:
            threading.Thread(target=kpi_refresh, daemon=True).start()
            self.send_response(302); self.send_header("Location", f"/kpi?key={os.environ.get('ADMIN_KEY','')}"); self.end_headers(); return
        if u.path == "/retagstores" and authed:  # бекфіл магазину для клієнтів без мітки
            threading.Thread(target=retag_stores, daemon=True).start()
            self.send_response(200); self.send_header("Content-Type", "text/plain; charset=utf-8"); self.end_headers()
            self.wfile.write("Перепозначення запущено (~5-10 хв). Прийде сповіщення адмінам із кількістю.".encode()); return
        if u.path == "/reviewn" and authed:  # аудиторія під прохання відгуку
            n = len(set(resolve_ids("reviewask")))
            rep = DB.execute(
                "select count(*) from (select c.chat_id from customers c "
                "join orders o on o.phone=c.phone and o.status=5 "
                "where coalesce(c.phone,'')!='' group by c.chat_id "
                "having count(*)>=2 and min(o.ts)<?)",
                (time.time() - 7 * 86400,)).fetchone()[0]
            self.send_response(200); self.send_header("Content-Type", "text/plain; charset=utf-8"); self.end_headers()
            self.wfile.write(f"SOLD>7d всього: {n}\nз них повторні (>=2 SOLD): {rep}".encode()); return
        if u.path == "/segn" and authed:  # розмір сегмента(ів): /segn?seg=pregnant&seg=m0_3+m3_6
            out = []
            for s in qs.get("seg", []):
                try: out.append(f"{s}: {len(set(resolve_ids(s)))}")
                except Exception as e: out.append(f"{s}: ERR {e}")
            self.send_response(200); self.send_header("Content-Type", "text/plain; charset=utf-8"); self.end_headers()
            self.wfile.write(("\n".join(out) or "дай ?seg=").encode()); return
        if u.path == "/noreplyn" and authed:  # NOREPLY-повернені по місяцях (кількість + сума)
            rows = DB.execute("select strftime('%Y-%m', ts, 'unixepoch', 'localtime') ym, count(*), coalesce(sum(amount),0) from recovered group by ym order by ym desc").fetchall()
            cur = DB.execute("select count(*) from noreply").fetchone()[0]
            lines = [f"{ym}: повернено {c} на {a:,.0f} грн".replace(",", " ") for ym, c, a in rows] or ["ще нема повернених (трекінг з цього деплою)"]
            lines.append(f"зараз у NOREPLY (чекають): {cur}")
            self.send_response(200); self.send_header("Content-Type", "text/plain; charset=utf-8"); self.end_headers()
            self.wfile.write("\n".join(lines).encode()); return
        if u.path == "/badmails" and authed:  # скільки битих email по місяцях (опечатка/мертвий домен)
            rows = DB.execute("select strftime('%Y-%m', sent, 'unixepoch', 'localtime') ym, email from maillog where coalesce(email,'')!=''").fetchall()
            first = {}  # email -> перший місяць появи
            for ym, em in rows:
                if em not in first: first[em] = ym or "?"
            dcache = {}; bym = {}
            for em, ym in first.items():
                dom = fix_email(em).rpartition("@")[2].lower()
                bad = dcache.get(dom)
                if bad is None: bad = (not domain_has_mx(dom)); dcache[dom] = bad
                b = bym.setdefault(ym, [0, 0]); b[0] += 1; b[1] += (1 if bad else 0)
            lines = [f"{ym}: битих {bad} із {tot} ({bad*100//tot if tot else 0}%)" for ym, (tot, bad) in sorted(bym.items(), reverse=True)]
            tot_all = sum(t for t, _ in bym.values()); bad_all = sum(b for _, b in bym.values())
            lines.append(f"РАЗОМ: {bad_all} битих із {tot_all}")
            self.send_response(200); self.send_header("Content-Type", "text/plain; charset=utf-8"); self.end_headers()
            self.wfile.write(("\n".join(lines) or "нема логів").encode()); return
        if u.path == "/testdeliv" and authed:  # тест листа «забрали»: /testdeliv?key=&to=&total=12000&gift=0
            to = qs.get("to", [""])[0].strip()
            total = float(qs.get("total", ["12000"])[0] or 0)
            cur, nxt = level_of(total)
            has_gift = qs.get("gift", ["0"])[0] == "1"
            ok = send_email(to, DELIVERED_SUBJECT, delivered_html("Оля", total, cur, nxt, f"https://t.me/{os.environ.get('BOT_NAME','mamulyalvivbot')}?start=delivered", has_gift))
            self.send_response(200); self.send_header("Content-Type", "text/plain; charset=utf-8"); self.end_headers()
            self.wfile.write(f"sent={ok} to={to} total={total:.0f} level={cur[2] if cur else 'нема'}\n{('' if ok else ('ключ не заданий' if not os.environ.get('RESEND_API_KEY') else LAST_MAIL_ERR))}".encode()); return
        if u.path == "/testpay" and authed:  # тест листа з реквізитами: /testpay?key=..&to=email&pay=iban|cod&total=2497.05
            to = qs.get("to", [""])[0].strip(); cod = qs.get("pay", ["iban"])[0] == "cod"
            total = float(qs.get("total", ["1280"])[0] or 0); req = pay_req()
            ok = bool(req) and send_email(to, "ТЕСТ: " + payment_subject(cod, "00000", total),
                                          payment_html(cod, "00000", total, req, "Оля", [("Сукня для вагітних", total, 1)]))
            msg = f"sent={ok} to={to} pay={'cod' if cod else 'iban'} PAY_LIVE={os.environ.get('PAY_LIVE', '0')}\n"
            if not req: msg += "⚠️ PAY_NAME / PAY_IBAN / PAY_CODE не задані або IBAN з помилкою\n"
            elif not ok: msg += f"Resend error → {LAST_MAIL_ERR}"
            self.send_response(200); self.send_header("Content-Type", "text/plain; charset=utf-8"); self.end_headers()
            self.wfile.write(msg.encode()); return
        if u.path == "/testmemo" and authed:  # тест памятки: /testmemo?key=..&to=email&cat=clothing|furniture|sling|toy|nonreturn
            to = qs.get("to", [""])[0].strip()
            SAMPLE = {"clothing": ["Сукня для вагітних"], "furniture": ["Стілець для годування"],
                      "sling": ["Ерго-рюкзак"], "toy": ["Гра Lipoland на ліпучках"], "nonreturn": ["Бюстгальтер для годування"]}
            cat = qs.get("cat", ["clothing"])[0]
            items = SAMPLE.get(cat, SAMPLE["clothing"])
            pay = qs.get("pay", [""])[0]
            cod = True if pay == "cod" else (False if pay == "prepaid" else None)
            ok = send_email(to, MEMO_SUBJECT, order_memo_html(items, "20451234567890", cod))
            self.send_response(200); self.send_header("Content-Type", "text/plain; charset=utf-8"); self.end_headers()
            msg = f"sent={ok} to={to} cat={memo_category(items)} from={MAIL_FROM}\n"
            if not ok: msg += ("⚠️ RESEND_API_KEY не заданий\n" if not os.environ.get("RESEND_API_KEY") else f"Resend error → {LAST_MAIL_ERR}")
            self.wfile.write(msg.encode()); return
        if u.path == "/garefresh" and authed:  # GA4-сесії для всіх GA-магазинів (без вантаження SalesDrive)
            n = 0; res = {}
            for st, prop in GA_PROPS.items():
                g = ga_sessions(prop)
                for ym, s in g.items():
                    if ym >= "2026-01":
                        n += DB.execute("update kpi_cache set seo_sess=? where store=? and ym=?", (s, st, ym)).rowcount
                for ym, s in ga_sessions(prop, None).items():   # усі канали (весь трафік) для KPI
                    if ym >= "2026-01": DB.execute("update kpi_cache set sess_all=? where store=? and ym=?", (s, st, ym))
                res[st] = len(g)
            DB.commit()
            self.send_response(200); self.send_header("Content-Type", "text/plain; charset=utf-8"); self.end_headers()
            self.wfile.write(f"updated={n} stores={json.dumps(res, ensure_ascii=False)}".encode()); return
        if u.path == "/sched" and authed:
            sid = int(qs.get("id", ["0"])[0])
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers()
            self.wfile.write(sched_page(sid).encode()); return
        if u.path == "/border" and authed:
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers()
            self.wfile.write(border_page(int(qs.get("id", ["0"])[0])).encode()); return
        if u.path == "/schedx" and authed:
            sid = int(qs.get("id", ["0"])[0]); cid = int(qs.get("cid", ["0"])[0])
            if DB.execute("select 1 from sched_excl where sid=? and chat_id=?", (sid, cid)).fetchone():
                DB.execute("delete from sched_excl where sid=? and chat_id=?", (sid, cid))
            else:
                DB.execute("insert or ignore into sched_excl values(?,?)", (sid, cid))
            DB.commit()
            self.send_response(302); self.send_header("Location", f"/sched?key={os.environ.get('ADMIN_KEY','')}&id={sid}"); self.end_headers(); return
        if u.path == "/client" and authed:
            cid = int(qs.get("id", ["0"])[0])
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers()
            self.wfile.write(client_page(cid).encode()); return
        if u.path == "/seglist" and authed:
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers()
            self.wfile.write(seglist_page(qs.get("seg", [""])[0]).encode()); return
        if u.path == "/bfpollsend" and authed:   # розіслати опитування ЧП (фоново)
            threading.Thread(target=bf_poll_send, args=(qs.get("seg", [""])[0],), daemon=True).start()
            self.send_response(302); self.send_header("Location", f"/bfpoll?key={os.environ.get('ADMIN_KEY','')}"); self.end_headers(); return
        if u.path == "/bfpoll" and authed:   # результати опитування ЧП
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers()
            self.wfile.write(bfpoll_page().encode()); return
        if u.path != "/admin" or not authed:
            self.send_response(200); self.end_headers(); self.wfile.write(b"ok"); return
        self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers()
        self.wfile.write(admin_page().encode())
    def log_message(self, *a): pass

STAGE_UA = {"b2b": "Організація 🏢", "pregnant": "Вагітність/0–1", "m0_3": "0–3 міс", "m3_6": "3–6 міс", "m6_12": "6–12 міс", "lipoland": "Lipoland", "unknown": "Невідомо"}
GIFT_UA = {"dila": "Dila −20%", "coupon": "−300 грн Modnamama", "mam150": "−150 грн Mamulya.lviv", "freeship": "Безкошт. доставка", "referral": "Реферальна", "znana10": "−10% Znana", "antiage": "AntiAge догляд"}

LVL = [(25000, 10, "Діамант"), (15000, 7, "VIP"), (9000, 5, "Смарт"), (4500, 3, "Базовий")]

def base_levels():
    rows = list(loyal_sums().items())
    out = []
    for ph, total in rows:
        cur = next(((t, p, n) for t, p, n in LVL if total >= t), (0, 0, "—"))
        nxt = ([l for l in reversed(LVL) if total < l[0]] or [None])[0]
        out.append((ph, total, cur[2], cur[1], nxt[2] if nxt else "", nxt[0] - total if nxt else 0))
    return out

LVL_LABEL = {"lvl:diamond": "💎 Діамант (≥25 000)", "lvl:vip": "👑 VIP (15–25k)", "lvl:smart": "🧠 Смарт (9–15k)",
             "lvl:basic": "💙 Базовий (4.5–9k)", "lvl:none": "— ще без рівня (<4.5k)"}

def seglist_page(seg):
    # список клієнтів сегмента. Рівні (lvl:) — усі покупці рівня по телефону (= число в блоці «Рівні бази»),
    # з позначкою «у боті» (кому реально можна слати). Інші сегменти — підписники бота (resolve_ids).
    AK = os.environ.get("ADMIN_KEY", "")
    nm_ph = dict(DB.execute("select phone, name from names where coalesce(name,'')!=''"))
    nm_cid = dict(DB.execute("select chat_id, name from legacy where coalesce(name,'')!=''"))
    cid_by_phone = {}
    for ph, cid in DB.execute("select coalesce(phone,''), chat_id from customers where coalesce(phone,'')!=''"):
        cid_by_phone.setdefault(ph, cid)
    recs = []  # (cid|None, name, phone, sum)
    if seg.startswith("lvl:"):
        want = {"diamond": "Діамант", "vip": "VIP", "smart": "Смарт", "basic": "Базовий", "none": "—"}.get(seg[4:])
        for ph, total, name, *_ in base_levels():
            if name != want: continue
            cid = cid_by_phone.get(ph)
            recs.append((cid, nm_ph.get(ph) or (nm_cid.get(cid) if cid else "") or "—", ph, total))
    else:
        sums = loyal_sums()
        for cid in resolve_ids(seg):
            ph = (DB.execute("select coalesce(phone,'') from customers where chat_id=?", (cid,)).fetchone() or [""])[0]
            recs.append((cid, nm_ph.get(ph) or nm_cid.get(cid) or "—", ph, sums.get(ph, 0)))
    recs.sort(key=lambda r: -r[3])
    total = len(recs); in_bot = sum(1 for r in recs if r[0])
    body = "".join(
        (f"<tr><td>{'<a href=/client?key='+AK+'&id='+str(r[0])+'>'+r[1]+'</a>' if r[0] else r[1]}</td>"
         f"<td>{r[2] or '—'}</td><td class=n>{r[3]:,.0f} грн</td>"
         f"<td class=n>{'🤖' if r[0] else '—'}</td></tr>").replace(",", " ") for r in recs[:400])
    more = f"<p style=color:var(--ink3);font-size:12.5px>Показано 400 з {total}. Повний список — <a href='/segments.csv?key={AK}'>CSV ↓</a></p>" if total > 400 else ""
    label = LVL_LABEL.get(seg, seg)
    return f"""<!doctype html><html lang=uk><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Сегмент — {label}</title><link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>💗</text></svg>">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Golos+Text:wght@400;500;600;700&display=swap">
{CAB_CSS}
<div class=top><h1>👥 {label}</h1><span class=upd>{total} клієнтів · 🤖 {in_bot} у боті</span><span class=upd style=margin-left:auto><a href="/admin?key={AK}">← до кабінету</a></span></div>
<div class=grid><section class="p wide">
<p style=color:var(--ink2);font-size:12.5px;margin:0 0 8px>🤖 = є в боті, кому реально можна слати (<b>{in_bot}</b> з {total}). Розсилка: <code>/schedule ДД.ММ ГГ:ХХ {seg} текст</code> — піде лише цим {in_bot}.</p>
<table><tr><th>Клієнт</th><th>Телефон</th><th class=n>Сума покупок</th><th class=n>Бот</th></tr>{body or '<tr><td>порожньо</td></tr>'}</table>
{more}</section></div></html>"""

def bfpoll_page():
    AK = os.environ.get("ADMIN_KEY", "")
    cnt = {o: n for o, n in DB.execute("select option, count(*) from poll_votes where poll=? group by option", (BF_POLL,))}
    total = sum(cnt.values())
    mx = max(cnt.values(), default=1) or 1
    order = ["discount", "delivery", "cert", "gift", "own"]
    bars = "".join(
        f"<tr><td><a href='/seglist?key={AK}&seg=poll:{k}'>{BF_OPTS[k]}</a></td><td class=n>{cnt.get(k,0)}</td>"
        f"<td class=n>{(cnt.get(k,0)/total*100 if total else 0):.0f}%</td>"
        f"<td class=b><i style=width:{int(cnt.get(k,0)/mx*100)}%></i></td></tr>" for k in order)
    customs = DB.execute("select option, custom, ts from poll_votes where poll=? and coalesce(custom,'')!='' order by ts desc", (BF_POLL,)).fetchall()
    clist = "".join(f"<tr><td>{BF_OPTS.get(o, o)}</td><td>{html.escape(c)}</td>"
                    f"<td class=n>{time.strftime('%d.%m %H:%M', time.localtime(ts))}</td></tr>" for o, c, ts in customs)
    return f"""<!doctype html><html lang=uk><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Опитування ЧП</title><link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>🖤</text></svg>">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Golos+Text:wght@400;500;600;700&display=swap">
{CAB_CSS}
<div class=top><h1>🖤 Опитування · Чорна пʼятниця</h1><span class=upd>{total} відповіли</span><span class=upd style=margin-left:auto><a href="/admin?key={AK}">← до кабінету</a></span></div>
<div class=grid>
<section class="p wide"><h2>Що хочуть на ЧП</h2>
<table><tr><th>Варіант</th><th class=n>Голосів</th><th class=n>%</th><th class=b></th></tr>{bars}</table>
<p style=color:var(--ink2);font-size:12.5px;margin-top:8px>Клік по варіанту — список тих, хто його обрав. Потім кожній групі шлемо її бонус: <code>/schedule ДД.ММ ГГ:ХХ poll:discount текст</code> (poll:discount / poll:delivery / poll:cert / poll:own).</p>
</section>
<section class="p wide"><h2>📨 Розіслати опитування</h2>
<form action="/bfpollsend" method="get" onsubmit="return confirm('Надіслати опитування? Тим, хто вже відповів, не піде.')" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
<input type=hidden name=key value="{AK}">
<input name=seg placeholder="сегмент (порожньо = усі підписники)" style="flex:1;min-width:220px;padding:8px 10px;border:1px solid var(--line);border-radius:8px">
<button style="background:#C94F72;color:#fff;border:0;padding:9px 18px;border-radius:8px;font-size:14px;cursor:pointer">📨 Надіслати</button>
</form>
<p style=color:var(--ink2);font-size:12.5px;margin-top:8px>Піде лише тим, хто ще не відповів — можна запускати повторно, щоб зловити нових. Сегменти: <code>buyers</code>, <code>lvl:vip</code>, <code>all~bought:...</code> тощо.</p>
</section>
<section class="p wide"><h2>✍️ Текстові відповіді <small>які товари / свій варіант</small></h2>
<table><tr><th>Варіант</th><th>Відповідь</th><th class=n>Коли</th></tr>{clist or '<tr><td colspan=3 style=color:var(--ink3)>Поки порожньо</td></tr>'}</table>
</section>
</div></html>"""

def client_page(cid):
    c = DB.execute("select phone,stage,dob,created,coalesce(store,''),order_id from customers where chat_id=?", (cid,)).fetchone()
    if not c: return "<p>Клієнта не знайдено</p>"
    phone, stage, dob, created, store, oid = c
    name = (DB.execute("select name from names where phone=?", (phone,)).fetchone() or ["—"])[0]
    total = loyal_total(phone) if phone else 0
    gifts = [GIFT_UA.get(g, g) for (g,) in DB.execute("select gift from gifts where chat_id=?", (cid,))]
    coup = DB.execute("select code, datetime(expires,'unixepoch','localtime') from coupons where chat_id=?", (cid,)).fetchall()
    static_map = {"mam150": ("MAM150_CODE", "Mamulya"), "freeship": (None, "FREESHIP · Mamulya"), "antiage": ("ANTIAGE_CODE", "AntiAge")}
    taken = {g for (g,) in DB.execute("select gift from gifts where chat_id=?", (cid,))}
    statics = []
    if "freeship" in taken: statics.append("<code>FREESHIP</code> (безстроковий · Mamulya.lviv)")
    if "mam150" in taken and os.environ.get("MAM150_CODE"): statics.append(f"<code>{os.environ['MAM150_CODE']}</code> (статичний · Mamulya.lviv)")
    if "antiage" in taken and os.environ.get("ANTIAGE_CODE"): statics.append(f"<code>{os.environ['ANTIAGE_CODE']}</code> (статичний · AntiAge)")
    lif_texts = {k: t for st in LIFECYCLE.values() for _, k, t, _ in st}
    sent_rows = DB.execute("select key, ts from sent where chat_id=? order by coalesce(ts,0)", (cid,)).fetchall()
    hist = []
    for k, ts in sent_rows:
        when = time.strftime("%d.%m %H:%M", time.localtime(ts)) if ts else "—"
        if k.startswith("post:"):
            row = DB.execute("select text from posts where id=?", (k[5:],)).fetchone()
            hist.append((when, "розсилка", (row[0] if row else "?")[:120]))
        elif k.startswith("coupexp:"):
            hist.append((when, "службове", f"⏳ Нагадування: купон {k[8:]} діє ще 5 днів"))
        else:
            hist.append((when, "автонагадування", lif_texts.get(k, k)[:120]))
    plan = []
    done = {k for k, _ in sent_rows}
    for days, k, txt, url in LIFECYCLE.get(stage, []):
        if k in done or (k == "p3" and store == "Znana Mama"): continue
        plan.append((created + days * DAY, txt[:120]))
    for code, exp, rem in DB.execute("select code, expires, reminded from coupons where chat_id=? and expires>?", (cid, time.time())):
        if not rem and f"coupexp:{code}" not in done:
            plan.append((exp - 5 * DAY, f"⏳ Службове: купон {code} діє ще 5 днів"))
    plan = [(time.strftime("%d.%m.%Y", time.localtime(ts)), txt) for ts, txt in sorted(plan)]
    tr = lambda cells: "<tr>" + "".join(f"<td>{x}</td>" for x in cells) + "</tr>"
    money = f"{total:,.0f}".replace(",", " ")
    coup_html = "<br>".join([f"<code>{c}</code> до {e[:10]}" for c, e in coup] + statics) or "—"
    return f"""<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Клієнт {cid}</title>
<style>body{{font:14px/1.5 -apple-system,sans-serif;margin:0;background:#FBF7F5;color:#2B2226;padding:24px}}h1{{font-size:20px}}h2{{font-size:15px;margin:22px 0 8px}}
table{{border-collapse:collapse;background:#fff;border:1px solid #E8DCD8;border-radius:10px;width:100%;font-size:13px;max-width:760px}}
td,th{{padding:7px 12px;border-bottom:1px solid #E8DCD8;text-align:left;vertical-align:top}}a{{color:#B8325A}}</style>
<p><a href="javascript:history.back()">← назад до кабінету</a></p>
<h1>{name} · {phone or "без телефону"}</h1>
<table>
{tr(("Магазин", store or "—"))}{tr(("Стадія", STAGE_UA.get(stage, stage) + (f' · <a href="/b2b?key={os.environ.get("ADMIN_KEY","")}&phone={phone}&id={cid}">{"зняти позначку організації" if stage=="b2b" else "позначити як організацію 🏢"}</a>' if phone else "")))}{tr(("Дата народження/ПДР", dob or "—"))}
{tr(("Останнє замовлення", oid or "—"))}{tr(("Сума покупок", money + " грн"))}
{tr(("У боті з", time.strftime("%d.%m.%Y", time.localtime(created))))}
{tr(("Подарунки", ", ".join(gifts) or "ще не обрано"))}
{tr(("Купони", coup_html))}
</table>
<h2>📨 Вже отримано ({len(hist)})</h2>
<table><tr><th>Коли</th><th>Тип</th><th>Повідомлення</th></tr>{"".join(tr(r) for r in hist) or tr(("—","—","поки нічого"))}</table>
<h2>📅 Заплановано ({len(plan)})</h2>
<table><tr><th>Дата</th><th>Повідомлення</th></tr>{"".join(tr(r) for r in plan) or tr(("—","для цієї стадії все надіслано"))}</table>
<p style="color:#A1939A">Плюс службові: нагадування про купон за 5 днів до кінця дії (якщо є активний купон).</p>"""

def attrib_orders():
    # last-click атрибуція: замовлення → тій розсилці, чию кнопку клієнт клікнув останньою перед покупкою (вікно 7 днів)
    from collections import defaultdict
    now = time.time()
    byphone = defaultdict(list)
    for pid, cts, ph in DB.execute("select cl.pid, cl.ts, c.phone from clicks cl join customers c on c.chat_id=cl.chat_id where coalesce(c.phone,'')!=''"):
        byphone[ph].append((cts, pid))
    res = defaultdict(list)
    for amt, items, ots, phone, store in DB.execute(f"select amount, items, ts, phone, coalesce(store,'') from orders where {SOLD_F} and coalesce(phone,'')!='' and ts > ?", (now - 45 * 86400,)):
        cand = [(cts, pid) for cts, pid in byphone.get(phone, []) if ots - 7 * 86400 <= cts <= ots]
        if cand:
            _, pid = max(cand)
            nm = (DB.execute("select name from names where phone=?", (phone,)).fetchone() or [""])[0]
            res[pid].append((amt or 0, items, ots, phone, nm, store))
    return res

def posts_page(month=""):
    AK = os.environ.get("ADMIN_KEY", "")
    q = lambda sql, *a: DB.execute(sql, a).fetchall()
    n = lambda sql, *a: DB.execute(sql, a).fetchone()[0]
    SOLD = "status not in (6,7,13,15,8)"
    SEG_UA = {"nobuy": "🆕 без покупок", "buyers": "💜 покупці", "vip": "⭐ VIP", "sleeping": "😴 сплячі", "near": "✨ за крок до рівня", "doman": "🧒 Домана/Ліполенд",
              "pregnant": "вагітність", "m0_3": "0–3 міс", "m3_6": "3–6 міс", "m6_12": "6–12 міс", "lipoland": "Lipoland", "postpartum": "🤱 постпартум",
              "Mamulya.lviv": "Mamulya", "Modnamama": "Modnamama", "Znana Mama": "Znana", "всі": "усім"}
    # фільтр по місяцю (?month=YYYY-MM); без нього — усі
    all_months = [r[0] for r in q("select distinct strftime('%Y-%m', ts, 'unixepoch', 'localtime') m from posts order by m desc")]
    if month not in all_months: month = ""
    if month:
        allposts = q("select id, ts, target, text from posts where strftime('%Y-%m', ts, 'unixepoch', 'localtime')=? order by ts desc", month)
    else:
        allposts = q("select id, ts, target, text from posts order by ts desc")
    mail_rows = ""
    for kind, cnt, op, cl, ent, nu in q("select kind, count(*), sum(case when opened>0 then 1 else 0 end), sum(case when clicked>0 then 1 else 0 end), sum(case when entered>0 then 1 else 0 end), sum(newuser) from maillog group by kind order by kind"):
        op, cl, ent, nu = op or 0, cl or 0, ent or 0, nu or 0
        label = {"memo": "📦 Памятка «в дорозі»", "delivered": "🎉 «Забрали» + лояльність",
                 "pay_iban": "💳 Реквізити (вся сума)", "pay_cod": "💳 Передплата 200 грн"}.get(kind, kind)
        mail_rows += f"<tr><td>{label}</td><td class=n>{cnt}</td><td class=n>{op} ({op/cnt*100:.0f}%)</td><td class=n>{cl} ({cl/cnt*100:.0f}%)</td><td class=n>{ent} ({ent/cnt*100:.0f}%)</td><td class=n><b>{nu}</b></td></tr>"
    AT = attrib_orders()  # last-click атрибуція
    pm = {}  # pid -> (deliv, clk, orders, rev) — метрики кожної розсилки за період
    tot_deliv = tot_clk = tot_ord = 0; tot_rev = 0.0
    mom = {}   # 'YYYY-MM' -> [розсилок, доставлено, кліки, замовлень, оборот]
    segm = {}  # target -> те саме, по сегменту
    for pid, ts, target, text in allposts:
        deliv = n("select count(*) from sent where key=?", f"post:{pid}")
        clk = n("select count(distinct chat_id) from clicks where pid=?", pid)
        lst = AT.get(pid, []); orders = len(lst); rev = sum(a[0] for a in lst)
        pm[pid] = (deliv, clk, orders, rev)
        tot_deliv += deliv; tot_clk += clk; tot_ord += orders; tot_rev += rev
        for bucket in (mom.setdefault(time.strftime("%Y-%m", time.localtime(ts)), [0, 0, 0, 0, 0.0]),
                       segm.setdefault(target or "усі", [0, 0, 0, 0, 0.0])):
            bucket[0] += 1; bucket[1] += deliv; bucket[2] += clk; bucket[3] += orders; bucket[4] += rev
    # 🚫 Відписки: прив'язка до останньої отриманої дії перед блоком + тип клієнта.
    # ponytail: N+1 по заблокованих (їх небагато); згрупувати, якщо колись стане повільно.
    def _after_label(k):
        if k.startswith("post:"): return "post"
        for pfx in ("promo_r", "promo0", "near", "reviewask", "coupexp", "spir"):
            if k.startswith(pfx): return "remind"
        return "other"
    unsub_by_pid = {}
    unsub_after = {"📨 Розсилка": 0, "🔔 Нагадування": 0, "· Інше / до 1-го меседжу": 0}
    unsub_type = {"🆕 Не купували": 0, "💜 Нові (1 покупка)": 0, "⭐ Повторні (2+)": 0}
    for cid, bts, ph in q("select chat_id, blocked, coalesce(phone,'') from customers where coalesce(blocked,0)>0"):
        sc = n(f"select count(*) from orders where phone=? and {SOLD_F}", ph) if ph else 0
        unsub_type["⭐ Повторні (2+)" if sc >= 2 else "💜 Нові (1 покупка)" if sc == 1 else "🆕 Не купували"] += 1
        last = DB.execute("select key from sent where chat_id=? and ts<=? order by ts desc limit 1", (cid, bts)).fetchone()
        lab = _after_label(last[0]) if last else "other"
        if lab == "post":
            pid = int(last[0][5:]); unsub_by_pid[pid] = unsub_by_pid.get(pid, 0) + 1; unsub_after["📨 Розсилка"] += 1
        elif lab == "remind": unsub_after["🔔 Нагадування"] += 1
        else: unsub_after["· Інше / до 1-го меседжу"] += 1
    posts = allposts[:50]
    rows = ""
    for pid, ts, target, text in posts:
        deliv, clk, orders, rev = pm[pid]
        ctr = f"{clk/deliv*100:.0f}%" if deliv else "—"
        when = time.strftime("%d.%m %H:%M", time.localtime(ts))
        conv = f"{orders/deliv*100:.0f}%" if deliv else "—"
        ord_cell = f"<a href='/border?key={AK}&id={pid}'>{orders}</a>" if orders else "0"
        rows += f"<tr><td>{when}</td><td>{SEG_UA.get(target, target)}</td><td class=n>{deliv}</td><td class=n>{clk}</td><td class=n>{ctr}</td><td class=n>{ord_cell}</td><td class=n>{conv}</td><td class=n>{rev:,.0f}".replace(",", " ") + f"</td><td class=n style=color:#E05A50>{unsub_by_pid.get(pid, 0) or ''}</td><td style=max-width:240px;white-space:normal;color:#6E5F65>{text[:80]}</td></tr>"
    # розріз по магазинах: замовлення отримувачів розсилок ЗА ПЕРІОД, 7 днів, по магазину
    bs = {}
    for pid in pm:
        for amt, items, ots, phone, nm, store in AT.get(pid, []):
            if store: bs.setdefault(store, [0, 0]); bs[store][0] += 1; bs[store][1] += amt
    store_rows = "".join(f"<tr><td>{st}</td><td class=n>{c}</td><td class=n>{r:,.0f}".replace(",", " ") + "</td></tr>" for st, (c, r) in sorted(bs.items(), key=lambda x: -x[1][1])) or "<tr><td>поки нема</td></tr>"
    sched = q("select id, run_ts, seg, body, btn, done, sent, total, coalesce(img,'') from scheduled order by done, run_ts")
    sched_rows = ""
    for sid, rts, seg, body, btn, done, snt, tot, img in sched:
        when = time.strftime("%d.%m %H:%M", time.localtime(rts))
        nex = n("select count(*) from sched_excl where sid=?", sid)
        if done:
            st = f"✅ надіслано {snt}/{tot}"; who = "—"
        else:
            eff = len([c for c in resolve_ids((seg or '').lower()) if not nex or not DB.execute('select 1 from sched_excl where sid=? and chat_id=?', (sid, c)).fetchone()])
            st = f"⏳ очікує · <b>{eff}</b> отримувачів" + (f" <span style=color:#B8325A>(−{nex} вручну)</span>" if nex else "")
            who = (f"<a href='/sched?key={AK}&id={sid}'>👁 кому піде</a> · "
                   f"<a href='/schedpreview?key={AK}&id={sid}' style=color:#7C3AED>👁 прев'ю мені</a> · "
                   f"<a href='/schednow?key={AK}&id={sid}' onclick=\"return confirm('Відправити розсилку #{sid} зараз ({eff} отримувачів)?')\" "
                   f"style=color:#2E8B57;font-weight:600>▶️ зараз</a>")
        sched_rows += f"<tr><td>#{sid}</td><td>{when}</td><td>{SEG_UA.get(seg, seg or 'усі')}</td><td>{st}</td><td>{who}</td><td style=max-width:420px;white-space:pre-wrap;color:#6E5F65;font-size:12.5px>{body or ''}" + ("  🔘" if btn else "") + ("  🖼" if img else "") + "</td></tr>"
    # 🌿 трекінг спіруліни + 🔥 апгрейд знижки
    sp_open = n("select count(*) from spir_ev where kind='open'")
    sp_ord = n("select count(*) from spir_ev where kind='order'")
    sp_paid = n("select count(*) from spir_ev where kind='paid'")
    sp_conv = f"{sp_paid/sp_open*100:.0f}%" if sp_open else "—"
    sp_rev = f"{sp_paid*SPIR['price']:,.0f}".replace(",", " ")
    sp_sent = n("select count(*) from spir_ev where kind='sent'")
    sp_cs = f"{sp_paid/sp_sent*100:.0f}%" if sp_sent else "—"
    pr1 = n("select count(distinct chat_id) from sent where key='promo_r1'")
    pr2 = n("select count(distinct chat_id) from sent where key='promo_r2'")
    pr3 = n("select count(distinct chat_id) from sent where key='promo_r3'")
    ml_cnt = n("select count(*) from orders where upper(coupon) like '%MALYA10%' and " + SOLD)
    ml_rev = f"{n('select coalesce(sum(amount),0) from orders where upper(coupon) like ? and ' + SOLD, '%MALYA10%'):,.0f}".replace(",", " ")
    lv_cnt = n("select count(*) from orders where upper(coupon) like '%LOVE7%' and " + SOLD)
    spir_html = (f"<section class=p><h2>🌿 Спіруліна-офер <small>авто: 10 днів після покупки · передоплата LiqPay</small></h2><table>"
        f"<tr><td>Надіслано офер (авто)</td><td class=n>{sp_sent}</td></tr>"
        f"<tr><td>Відкрили сторінку</td><td class=n>{sp_open}</td></tr>"
        f"<tr><td>Оформили</td><td class=n>{sp_ord}</td></tr>"
        f"<tr><td>Оплатили</td><td class=n><b>{sp_paid}</b></td></tr>"
        f"<tr><td>Конверсія (оплата/надіслано)</td><td class=n>{sp_cs}</td></tr>"
        f"<tr><td>Конверсія (оплата/відкриття)</td><td class=n>{sp_conv}</td></tr>"
        f"<tr><td>Оборот, грн</td><td class=n>{sp_rev}</td></tr></table></section>"
        f"<section class=p><h2>🔥 Апгрейд знижки 7→10% <small>попап-ліди, хто не купив</small></h2><table>"
        f"<tr><td>Нагадування день 2 (−7%)</td><td class=n>{pr1}</td></tr>"
        f"<tr><td>Нагадування день 5 (−7%)</td><td class=n>{pr2}</td></tr>"
        f"<tr><td>Нагадування день 10 (−10% MALYA10)</td><td class=n>{pr3}</td></tr>"
        f"<tr><td>Замовлень з LOVE7 (−7%)</td><td class=n>{lv_cnt}</td></tr>"
        f"<tr><td>Замовлень з MALYA10 (−10%)</td><td class=n><b>{ml_cnt}</b> · {ml_rev} грн</td></tr></table></section>")
    # 👥 користувачі бота по магазинах + 🚫 заблокували
    store_rows_c = DB.execute(
        "select coalesce(nullif(store,''),'(не вказано)') st, count(*) c, "
        "sum(case when coalesce(blocked,0)!=0 then 1 else 0 end) bl "
        "from customers group by st order by c desc").fetchall()
    tot_block = DB.execute("select count(*) from customers where coalesce(blocked,0)!=0").fetchone()[0]
    tot_cust = DB.execute("select count(*) from customers").fetchone()[0]
    block7 = DB.execute("select count(*) from customers where blocked > ?", (time.time() - 7 * 86400,)).fetchone()[0]
    storecust_html = ("<section class=p><h2>👥 Користувачі бота по магазинах <small>активні · 🚫 = заблокували/видалили бота</small></h2>"
        "<table><tr><th>Магазин</th><th class=n>Активних</th><th class=n>🚫 Заблок.</th></tr>"
        + "".join(f"<tr><td>{st}</td><td class=n>{c - (bl or 0)}</td><td class=n>{bl or 0}</td></tr>" for st, c, bl in store_rows_c) + "</table>"
        f"<p class=sub>Всього заблокували бот: <b>{tot_block}</b> із {tot_cust} ({tot_block * 100 // tot_cust if tot_cust else 0}%) · за 7 днів: <b>{block7}</b></p></section>")
    # 🚫 розклад відписок: хто (тип клієнта) + після чого (остання дія перед блоком)
    def _unsub_rows(d, tot):
        return "".join(f"<tr><td>{k}</td><td class=n>{v}</td><td class=n>{v * 100 // tot if tot else 0}%</td></tr>" for k, v in d.items())
    _ut = sum(unsub_type.values()); _ua = sum(unsub_after.values())
    unsub_html = ('<section class=p><h2>🚫 Хто відписується <small>тип клієнта на момент блоку</small></h2>'
        "<table><tr><th>Тип</th><th class=n>Відписок</th><th class=n>%</th></tr>"
        + _unsub_rows(unsub_type, _ut) + "</table>"
        f"<p class=sub>Усього: <b>{_ut}</b></p></section>"
        '<section class=p><h2>🚫 Після чого відписуються <small>остання отримана дія перед блоком</small></h2>'
        "<table><tr><th>Дія</th><th class=n>Відписок</th><th class=n>%</th></tr>"
        + _unsub_rows(unsub_after, _ua) + "</table>"
        "<p class=sub>Яка саме розсилка — колонка «−Відпис→» у таблиці нижче.</p></section>")
    # 📝 статус дрипу прохань про Google-відгук
    rev_live = os.environ.get("REVIEW_LIVE") == "1"
    rev_sent = DB.execute("select count(*) from sent where key='reviewask'").fetchone()[0]
    _rcut = time.time() - 7 * 86400
    rev_rep = DB.execute("select count(*) from (select c.chat_id from customers c join orders o on o.phone=c.phone and o.phone!='' and o.status=5 where coalesce(c.phone,'')!='' and not exists(select 1 from sent s where s.chat_id=c.chat_id and s.key='reviewask') group by c.chat_id having count(*)>=2 and min(o.ts)<?)", (_rcut,)).fetchone()[0]
    rev_all = DB.execute("select count(distinct c.chat_id) from customers c join orders o on o.phone=c.phone and o.phone!='' where o.status=5 and o.ts<? and not exists(select 1 from sent s where s.chat_id=c.chat_id and s.key='reviewask')", (_rcut,)).fetchone()[0]
    _dtt = (2 - time.localtime().tm_wday) % 7
    _next_wed = time.strftime("%d.%m", time.localtime(time.time() + _dtt * 86400))
    _rep_wk = -(-rev_rep // 5) if rev_rep else 0   # ceil: скільки серед піде на повторних
    _all_wk = -(-rev_all // 5) if rev_all else 0
    review_html = ("<section class=p><h2>📝 Прохання про Google-відгук <small>авто · кешбек 150 грн</small></h2>"
        f"<p class=sub>Статус: <b>{'🟢 увімкнено' if rev_live else '🔴 вимкнено'}</b> · надсилаємо <b>по 5 осіб щосереди</b> (кожному 1 раз) · наступна: <b>{_next_wed}</b> · надіслано всього: <b>{rev_sent}</b></p>"
        "<table><tr><th>Черга — кому ще не слали</th><th class=n>Осіб</th><th class=n>≈ серед по 5</th></tr>"
        f"<tr><td>Спочатку повторні</td><td class=n>{rev_rep}</td><td class=n>{_rep_wk}</td></tr>"
        f"<tr><td>Усього в черзі (разом)</td><td class=n>{rev_all}</td><td class=n>{_all_wk}</td></tr></table>"
        "<p class=sub>Йдуть по 5 щосереди: спершу повторні, коли закінчаться — автоматично решта покупців.</p></section>")
    # 📊 агрегати + динаміка (формат як у KPI: % жирним + (кількість) сірим)
    pct = lambda a, b: f"{a/b*100:.0f}%" if b else "—"
    grn = lambda v: f"{v:,.0f}".replace(",", " ")
    def rate(num, den, good, warn):  # KPI-стиль + бенчмарк-колір: 🟢≥good 🟠≥warn 🔴<warn
        if not den: return "—"
        p = num / den * 100
        col = "#2E8B57" if p >= good else "#A86A1F" if p >= warn else "#B8325A"
        return f"<b style=color:{col}>{p:.1f}%</b> <span style=color:#A1939A;font-weight:400>({num})</span>"
    MON_UA = {"01": "Січень", "02": "Лютий", "03": "Березень", "04": "Квітень", "05": "Травень", "06": "Червень",
              "07": "Липень", "08": "Серпень", "09": "Вересень", "10": "Жовтень", "11": "Листопад", "12": "Грудень"}
    mlabel = lambda m: f"{MON_UA.get(m[5:7], m[5:7])} {m[:4]}"
    agg_ctr = pct(tot_clk, tot_deliv); agg_conv = pct(tot_ord, tot_deliv)
    avg_check = grn(tot_rev / tot_ord) if tot_ord else "—"
    rev_per = grn(tot_rev / len(allposts)) if allposts else "—"
    def _ym_end(ym):  # ts початку наступного місяця
        y, m = int(ym[:4]), int(ym[5:7])
        return time.mktime(((y + 1, 1) if m == 12 else (y, m + 1)) + (1, 0, 0, 0, 0, 0, -1))
    mom_rows = ""
    for ym in sorted(mom, reverse=True):
        p, dv, ck, od, rv = mom[ym]
        joined = n("select count(*) from customers where strftime('%Y-%m', created, 'unixepoch', 'localtime')=?", ym)
        churned = n("select count(*) from customers where coalesce(blocked,0)>0 and strftime('%Y-%m', blocked, 'unixepoch', 'localtime')=?", ym)
        yme = _ym_end(ym)
        active = n("select count(*) from customers where created<? and (coalesce(blocked,0)=0 or blocked>=?)", yme, yme)
        churn_cell = f"<span style=color:#B8325A>−{churned}</span>" if churned else "0"
        mom_rows += (f"<tr><td>{mlabel(ym)}</td><td class=n>{p}</td><td class=n>{dv}</td>"
                     f"<td class=n>{rate(ck, dv, 3, 1)}</td><td class=n>{rate(od, dv, 1, 0.3)}</td>"
                     f"<td class=n>{grn(rv)}</td><td class=n>{grn(rv / od) if od else '—'}</td>"
                     f"<td class=n><b>{active}</b></td><td class=n style=color:#2E8B57>+{joined}</td><td class=n>{churn_cell}</td></tr>")
    opts = "<option value=''" + (" selected" if not month else "") + ">усі місяці</option>" + "".join(
        f"<option value='{m}'{' selected' if m == month else ''}>{mlabel(m)}</option>" for m in all_months)
    filter_form = ("<form method=get class=p style='display:flex;gap:8px;align-items:center;flex-wrap:wrap;max-width:1100px;margin:0 auto 14px;padding:10px 14px;box-sizing:border-box'>"
        f"<input type=hidden name=key value='{AK}'>"
        "<b style=font-size:14px>Місяць:</b>"
        f"<select name=month onchange='this.form.submit()' style='padding:5px 10px'>{opts}</select>"
        "<noscript><button type=submit style='padding:5px 14px'>Показати</button></noscript>"
        "<span style='font-size:12px;color:var(--ink3);margin-left:auto'>метрики нижче — за обраний місяць</span></form>")
    mom_html = ('<section class="p wide"><h2>📊 Динаміка по місяцях <small>у дужках — кількість</small></h2>'
        "<table><tr><th>Місяць</th><th class=n>Розсилок</th><th class=n>Доставлено</th><th class=n>CTR</th><th class=n>Конв.</th><th class=n>Оборот</th><th class=n>Сер.чек</th><th class=n>Підписників</th><th class=n>+Нових</th><th class=n>−Відписалось</th></tr>"
        f"{mom_rows or '<tr><td>нема даних за період</td></tr>'}</table></section>")
    seg_rows = ""
    for tgt, (p, dv, ck, od, rv) in sorted(segm.items(), key=lambda x: (x[1][3] / x[1][1] if x[1][1] else 0), reverse=True):
        seg_rows += (f"<tr><td>{SEG_UA.get(tgt, tgt)}</td><td class=n>{p}</td><td class=n>{dv}</td>"
                     f"<td class=n>{rate(ck, dv, 3, 1)}</td><td class=n>{rate(od, dv, 1, 0.3)}</td>"
                     f"<td class=n>{grn(rv)}</td><td class=n>{grn(rv / od) if od else '—'}</td></tr>")
    seg_html = ('<section class="p wide"><h2>🎯 По сегментах <small>відсортовано за конверсією — кому слати вигідніше · у дужках кількість</small></h2>'
        "<table><tr><th>Сегмент</th><th class=n>Розсилок</th><th class=n>Доставлено</th><th class=n>CTR</th><th class=n>Конв.</th><th class=n>Оборот</th><th class=n>Сер.чек</th></tr>"
        f"{seg_rows or '<tr><td>нема даних за період</td></tr>'}</table></section>")
    bot_rows = ""; bot_tot_n = 0; bot_tot_amt = 0.0
    for ym, bn, ba in DB.execute("select ym, sum(coalesce(bot_n,0)), sum(coalesce(bot_amt,0)) from kpi_cache group by ym having sum(coalesce(bot_n,0))>0 order by ym desc"):
        bot_tot_n += bn; bot_tot_amt += ba
        bot_rows += f"<tr><td>{mlabel(ym)}</td><td class=n>{bn}</td><td class=n>{grn(ba)}</td><td class=n>{grn(ba/bn) if bn else '—'}</td></tr>"
    bot_html = ('<section class="p wide"><h2>💬 Бот загалом <small>усі магазини · SOLD з міткою бота (utmMedium=bot) · розсилки + органіка · атрибуція last-touch SalesDrive</small></h2>'
        f'<div class=tiles style=margin-bottom:10px><div class=tile><b>{bot_tot_n}</b><span>Замовлень з бота</span></div>'
        f'<div class=tile><b>{grn(bot_tot_amt)}</b><span>Оборот бота, грн</span></div>'
        f'<div class=tile><b>{grn(bot_tot_amt / bot_tot_n) if bot_tot_n else "—"}</b><span>Сер. чек</span></div></div>'
        "<table><tr><th>Місяць</th><th class=n>Замовлень</th><th class=n>Оборот</th><th class=n>Сер.чек</th></tr>"
        f"{bot_rows or '<tr><td>ще нема даних — підтягнеться після kpi-refresh (нічний або ручний на вкладці KPI)</td></tr>'}</table></section>")
    cards = [("Розсилок", len(allposts)), ("Доставлено", tot_deliv), ("Кліків", tot_clk), ("CTR", agg_ctr),
             ("Замовлень", tot_ord), ("Конверсія", agg_conv), ("Оборот, грн", grn(tot_rev)),
             ("Сер. чек", avg_check), ("Дохід/розсилку", rev_per), ("🚫 Заблокували", tot_block)]
    return f"""<!doctype html><html lang=uk><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Розсилки — Mamulya Bot</title><link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>💗</text></svg>">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Golos+Text:wght@400;500;600;700&display=swap">
{CAB_CSS}
<div class=top><h1>💗 Розсилки</h1><span class=upd>оновлено {time.strftime("%d.%m %H:%M")}</span></div>
{_nav("Розсилки", AK)}
{filter_form}
<div class=tiles>{"".join(f'<div class=tile><b>{v}</b><span>{k}</span></div>' for k, v in cards)}</div>
<div class=grid>
{bot_html}
{mom_html}
{seg_html}
<section class="p wide"><h2>Надіслані розсилки <small>останні 50 · замовлення/оборот — отримувачі протягом 7 днів після</small></h2>
<table><tr><th>Коли</th><th>Сегмент</th><th class=n>Доставлено</th><th class=n>Кліки</th><th class=n>CTR</th><th class=n>Замовлень</th><th class=n>Конв.</th><th class=n>Оборот</th><th class=n>−Відпис→</th><th>Текст</th></tr>{rows or '<tr><td>ще не було розсилок — надішліть /post у боті</td></tr>'}</table></section>
<section class="p"><h2>Результат по магазинах <small>замовлення отримувачів розсилок, 7 днів</small></h2>
<table><tr><th>Магазин</th><th class=n>Замовлень</th><th class=n>Оборот</th></tr>{store_rows}</table></section>
<section class="p wide"><h2>📧 Авто-листи <small>відкриття приблизні (Gmail проксує картинки) · «перейшли в бот» і «нові» — точні</small></h2>
<table><tr><th>Лист</th><th class=n>Надіслано</th><th class=n>Відкрито</th><th class=n>Клікнули</th><th class=n>Перейшли в бот</th><th class=n>Нові (догнали листом)</th></tr>{mail_rows or '<tr><td>ще нема даних — зʼявиться після перших листів клієнтам</td></tr>'}</table></section>
{spir_html}
{review_html}
{storecust_html}
{unsub_html}
<section class="p wide"><h2>Заплановані <small>бот надішле сам у вказаний час · керування: <code>/schedule</code> у боті</small></h2>
<table><tr><th>ID</th><th>Коли</th><th>Сегмент</th><th>Статус</th><th>Отримувачі</th><th>Текст</th></tr>{sched_rows or '<tr><td>нема запланованих — додайте <code>/schedule ДД.ММ ГГ:ХХ сегмент текст</code></td></tr>'}</table></section>
</div></html>"""

def border_page(pid):
    AK = os.environ.get("ADMIN_KEY", "")
    p = DB.execute("select ts, target from posts where id=?", (pid,)).fetchone()
    if not p: return "<p>Розсилку не знайдено</p>"
    ts, target = p
    when = time.strftime("%d.%m %H:%M", time.localtime(ts))
    ords = sorted(attrib_orders().get(pid, []), key=lambda r: r[2], reverse=True)
    rows = ""
    tot = 0
    for amt, items, ots, phone, nm, store in ords:
        tot += amt or 0
        try: prod = " · ".join(json.loads(items)[:3]) or "—"
        except Exception: prod = "—"
        rows += (f"<tr><td class=n><b>{amt:,.0f} грн</b></td>".replace(",", " ")
                 + f"<td>{prod[:120]}</td><td style=color:#6E5F65;white-space:nowrap>{time.strftime('%d.%m %H:%M', time.localtime(ots))}</td>"
                 + f"<td style=color:#6E5F65>{nm or '—'}</td></tr>")
    return f"""<!doctype html><html lang=uk><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Замовлення #{pid}</title><link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>💗</text></svg>">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Golos+Text:wght@400;500;600;700&display=swap">
{CAB_CSS}
<div class=top><h1>🛒 Замовлення після розсилки</h1><span class=upd>{when} · {SEG_UA_G.get(target, target)}</span></div>
<p><a href="/posts?key={AK}">← до розсилок</a></p>
<section class="p wide"><h2>Замовлення отримувачів <small>протягом 7 днів після розсилки · {len(ords)} шт · {("%.0f" % tot).replace(",", " ")} грн</small></h2>
<table><tr><th>Сума</th><th>Товар</th><th>Коли</th><th>Клієнт</th></tr>{rows or '<tr><td>поки нема</td></tr>'}</table>
<p style=color:#A1939A;font-size:12px>Атрибуція за <b>останнім кліком</b>: замовлення зараховане цій розсилці, бо клієнт натиснув саме її кнопку останньою перед покупкою (вікно 7 днів). Хто не клікав — не зараховується нікому.</p></section>
</div></html>"""

def sched_page(sid):
    AK = os.environ.get("ADMIN_KEY", "")
    row = DB.execute("select run_ts, seg, body, done, coalesce(btn,''), coalesce(img,'') from scheduled where id=?", (sid,)).fetchone()
    if not row: return "<p>Розсилку не знайдено</p>"
    rts, seg, body, done, btn, img = row
    when = time.strftime("%d.%m о %H:%M", time.localtime(rts))
    excl = {r[0] for r in DB.execute("select chat_id from sched_excl where sid=?", (sid,))}
    ids = resolve_ids((seg or "").lower())
    getname = lambda ph, cid: ((DB.execute("select name from names where phone=?", (ph,)).fetchone() or [None])[0]
                               or (DB.execute("select name from legacy where chat_id=?", (cid,)).fetchone() or [None])[0] or "—")
    rows = ""
    for cid in ids:
        c = DB.execute("select coalesce(phone,''), coalesce(stage,'') from customers where chat_id=?", (cid,)).fetchone()
        ph, stage = (c or ("", ""))
        total = loyal_total(ph) if ph else 0
        last = DB.execute("select items, ts from orders where phone=? and status not in (6,7,13,15,8) order by ts desc limit 1", (ph,)).fetchone() if ph else None
        lasttxt = ""
        if last:
            try: its = ", ".join(json.loads(last[0])[:2])
            except Exception: its = ""
            lasttxt = f"{its[:48]} · {time.strftime('%d.%m.%y', time.localtime(last[1]))}"
        off = cid in excl
        act = (f"<a href='/schedx?key={AK}&id={sid}&cid={cid}&back=1' style='color:#2E8B57'>↩ повернути</a>" if off
               else f"<a href='/schedx?key={AK}&id={sid}&cid={cid}' style='color:#B8325A'>✕ виключити</a>")
        style = " style='opacity:.4;text-decoration:line-through'" if off else ""
        rows += (f"<tr{style}><td>{getname(ph, cid)}</td><td class=n>{ph or '—'}</td><td class=n>{total:,.0f}</td>".replace(",", " ")
                 + f"<td>{STAGE_UA.get(stage, stage or '—')}</td><td style=color:#6E5F65>{lasttxt}</td><td>{'' if done else act}</td></tr>")
    eff = len([c for c in ids if c not in excl])
    note = "" if done else f"<p class=lead>Надіслати отримають <b>{eff}</b> із {len(ids)} (виключено вручну: {len(excl)}). Виключення застосується автоматично, коли розсилка піде {when}.</p>"
    doneb = "<p style='color:#2E8B57'>Розсилку вже надіслано — список лише для перегляду.</p>" if done else ""
    return f"""<!doctype html><html lang=uk><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Кому піде #{sid}</title><link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>💗</text></svg>">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Golos+Text:wght@400;500;600;700&display=swap">
{CAB_CSS}
<div class=top><h1>👁 Кому піде розсилка #{sid}</h1><span class=upd>{when}</span></div>
<p><a href="/posts?key={AK}">← до розсилок</a></p>
<section class="p wide"><h2>{SEG_UA_G.get(seg, seg or 'усі')} <small>{when}</small></h2>
{doneb}{note}
<div style="font-size:12px;color:#A1939A;margin:0 0 4px">Повний текст розсилки{(" · 🖼 з фото" if img else "")}{(" · 🔘 " + btn.split("|")[0] if btn else "")}:</div>
<div style="background:#FBF7F5;border:1px dashed #E8DCD8;border-radius:8px;padding:12px 14px;margin:0 0 14px;color:#2B2226;white-space:pre-wrap;font-size:14px;line-height:1.5">{body or ''}</div>
<h2 style=margin-top:16px>Отримувачі</h2>
<table><tr><th>Імʼя</th><th>Телефон</th><th>Покупки</th><th>Стадія</th><th>Останнє замовлення</th><th></th></tr>{rows or '<tr><td>нема отримувачів</td></tr>'}</table></section>
</div></html>"""

SEG_UA_G = {"nobuy": "🆕 без покупок", "buyers": "💜 покупці", "vip": "⭐ VIP", "sleeping": "😴 сплячі", "near": "✨ за крок до рівня", "doman": "🧒 Домана/Ліполенд"}

def near_page():
    AK = os.environ.get("ADMIN_KEY", "")
    base = base_levels()
    near = sorted([b for b in base if 0 < b[5] <= 1000], key=lambda b: b[5])
    getname = lambda ph: (DB.execute("select name from names where phone=?", (ph,)).fetchone() or ["—"])[0]
    rows = "".join(f"<tr><td>{b[0]}</td><td>{getname(b[0])}</td><td class=n>{b[1]:,.0f} грн</td><td>{b[2]}</td><td class=n>{b[5]:,.0f} грн</td><td>{b[4]}</td></tr>".replace(",", " ") for b in near)
    return f"""<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Трішки до рівня</title><link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>💗</text></svg>">
<style>body{{font:13.5px/1.5 "Golos Text",system-ui,sans-serif;margin:0;background:#F7F2F0;color:#2B2226;padding:24px}}
h1{{font-size:18px}}table{{border-collapse:collapse;background:#fff;border:1px solid #EADFDB;border-radius:12px;width:100%;max-width:860px;font-size:13px}}
td,th{{padding:6px 12px;border-bottom:1px solid #EADFDB;text-align:left}}th{{font-size:10.5px;text-transform:uppercase;color:#A1939A}}
td.n{{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}}a{{color:#B8325A}}</style>
<p><a href="/admin?key={AK}">← кабінет</a></p>
<h1>«Трішки до рівня» ≤1000 грн — {len(near)} клієнтів</h1>
<p style=color:#6E5F65;font-size:13px>Найгарячіший сегмент для SMS: маленька сума до постійної знижки. <a href="/segments.csv?key={AK}">Вивантажити CSV ↓</a></p>
<table><tr><th>Телефон</th><th>Імʼя</th><th>Сума</th><th>Рівень</th><th>До наступного</th><th>Наступний</th></tr>{rows}</table>"""

CAB_CSS = """<style>
:root{--bg:#F7F2F0;--card:#FFF;--line:#EADFDB;--ink:#2B2226;--ink2:#6E5F65;--ink3:#A1939A;--acc:#B8325A;--acc-dim:#F8E4EA}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:13.5px/1.45 "Golos Text",system-ui,sans-serif;padding:20px}
.top{display:flex;align-items:baseline;gap:12px;max-width:1100px;margin:0 auto 14px}
h1{font-size:19px;font-weight:700;margin:0}.upd{color:var(--ink3);font-size:12px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:8px;max-width:1100px;margin:0 auto 14px}
.tile{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:8px 12px}
.tile b{display:block;font-size:20px;font-variant-numeric:tabular-nums}.tile span{font-size:10.5px;color:var(--ink3);text-transform:uppercase;letter-spacing:.04em}
.p .tiles{max-width:none;margin:0 0 10px;grid-template-columns:repeat(auto-fit,minmax(88px,1fr))}.p .tile{background:var(--bg)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(330px,1fr));gap:12px;max-width:1100px;margin:0 auto}
.p{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px;overflow-x:auto}
.p.wide{grid-column:1/-1}
h2{font-size:13px;font-weight:600;margin:0 0 8px;color:var(--ink2)}
h2 small{font-weight:400;color:var(--ink3)}
table{border-collapse:collapse;width:100%;font-size:12.5px}
td,th{padding:4px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
tr:last-child td{border-bottom:0}th{font-size:10.5px;text-transform:uppercase;letter-spacing:.05em;color:var(--ink3)}
td.n,th.n{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
td.b{width:34%}td.b i{display:block;height:6px;background:var(--acc);border-radius:3px;min-width:2px}
tr.sub td{color:var(--ink2);font-size:12px;padding-left:20px}
a{color:var(--acc);text-decoration:none}a:hover{text-decoration:underline}
code{font-size:11.5px;background:var(--acc-dim);padding:0 4px;border-radius:4px}
details.p summary{cursor:pointer;font-size:13px;font-weight:600;color:var(--ink2)}
details.p[open] summary{margin-bottom:8px}
.nav{display:flex;gap:6px;margin:0 auto 14px;max-width:1100px}.nav a{padding:6px 14px;border-radius:8px;font-size:13px;font-weight:600;color:#6E5F65;background:#fff;border:1px solid #EADFDB}.nav a.on{background:#B8325A;color:#fff;border-color:#B8325A}
</style>"""

def kpi_page(store=None):
    AK = os.environ.get("ADMIN_KEY", "")
    order = [s for s, _ in KPI_STORES]
    have = set(r[0] for r in DB.execute("select distinct store from kpi_cache"))
    all_stores = [s for s in order if s in have] or order
    STORE = store if store in all_stores else all_stores[0]
    sw = "".join(f'<a class="{"on" if s==STORE else ""}" href="/kpi?key={AK}&store={urllib.parse.quote(s)}">{s}</a>' for s in all_stores)
    UA_MON = ["", "січень", "лютий", "березень", "квітень", "травень", "червень", "липень", "серпень", "вересень", "жовтень", "листопад", "грудень"]
    rows = DB.execute("select ym, zay, canc, decl, sold, ret_num, ret_den, returned, coalesce(canc_amt,0), coalesce(sold_amt,0), coalesce(sess_all,0) from kpi_cache where store=? order by ym desc", (STORE,)).fetchall()
    money = lambda v: f"{v or 0:,.0f}".replace(",", " ")
    upd = DB.execute("select max(updated) from kpi_cache").fetchone()[0]
    upd_s = time.strftime("%d.%m %H:%M", time.localtime(upd)) if upd else "—"
    def cell(num, den, color, good=None, hi=None):
        if not den: return "<td>—</td>"
        p = num / den * 100
        col = color
        if hi is not None: col = "#2E8B57" if (p <= hi) else "#B8325A"
        if good is not None: col = "#2E8B57" if (p >= good) else "#B8325A"
        return f"<td style=color:{col}><b>{p:.1f}%</b> <span style=color:#A1939A;font-weight:400>({num})</span></td>"
    out = ""
    tz = tc = td_ = ts = trn = trd = tret = 0
    tca = tsa = tsess = 0
    for ym, zay, canc, decl, sold, rn, rd, ret, camt, samt, sess in rows:
        if ym < "2026-09": continue   # KPI-скасування рахуємо з вересня
        y, mm = ym.split("-"); nm = f"{UA_MON[int(mm)]} {y}"
        tz += zay; tc += canc; td_ += decl; ts += sold; trn += rn; trd += rd; tret += (ret or 0); tca += (camt or 0); tsa += (samt or 0); tsess += (sess or 0)
        out += (f"<tr><td>{nm}</td><td class=n>{sess or '—'}</td><td>{zay}</td>"
                + cell(canc, zay, "#B8325A", hi=18)
                + f"<td class=n style=color:#B8325A>{money(camt)} грн</td>"
                + cell(decl, zay, "#A86A1F")
                + cell(sold, zay, "#2E8B57")
                + f"<td class=n style=color:#2E8B57>{money(samt)} грн</td>"
                + cell(ret or 0, zay, "#A86A1F")
                + cell(rn, rd, "#7C3AED", good=15) + "</tr>")
    if rows:
        out += (f"<tr style=border-top:2px solid #E8DCD8;font-weight:700><td>Разом</td><td class=n>{tsess or '—'}</td><td>{tz}</td>"
                + cell(tc, tz, "#B8325A", hi=18)
                + f"<td class=n style=color:#B8325A>{money(tca)} грн</td>"
                + cell(td_, tz, "#A86A1F")
                + cell(ts, tz, "#2E8B57")
                + f"<td class=n style=color:#2E8B57>{money(tsa)} грн</td>"
                + cell(tret, tz, "#A86A1F")
                + cell(trn, trd, "#7C3AED", good=15) + "</tr>")
    empty = not rows
    nr_html = ""
    if STORE == "Mamulya":   # NOREPLY-нудж трекаємо лише по Mamulya
        nrows = DB.execute("select strftime('%Y-%m', ts, 'unixepoch', 'localtime') ym, count(*), coalesce(sum(amount),0) from recovered group by ym order by ym desc").fetchall()
        waiting = DB.execute("select count(*) from noreply").fetchone()[0]
        tn = sum(r[1] for r in nrows); ta = sum(r[2] for r in nrows)
        mr = "".join(f"<tr><td>{UA_MON[int(r[0][5:7])]} {r[0][:4]}</td><td>{r[1]}</td><td style=color:#2E8B57;text-align:right>{money(r[2])} грн</td></tr>" for r in nrows)
        tbody = (f"<table id=nrt><tr><th>Місяць</th><th>Повернено</th><th>Сума</th></tr>{mr}</table>"
                 if nrows else "<p style=color:#A1939A;font-size:12.5px;margin:4px 0 0>Ще нема повернених — цифри наростатимуть з новими підтвердженнями після нуджа (трекінг з деплою).</p>")
        nr_html = (f'<section class="p wide"><h2>↩ Повернені з NOREPLY <small>Mamulya · клієнт підтвердив замовлення після нуджа</small></h2>'
                   f'<div class=tiles style=margin-bottom:10px>'
                   f'<div class=tile><b>{tn}</b><span>Повернено нуджем</span></div>'
                   f'<div class=tile><b>{money(ta)} грн</b><span>Сума повернених</span></div>'
                   f'<div class=tile><b style=color:#A86A1F>{waiting}</b><span>Зараз у NOREPLY</span></div></div>'
                   f'{tbody}</section>')
    # 💰 Виручка за ДАТОЮ ПРОДАЖУ (paymentDate) — реальні продажі місяця (окремо від таблиці за датою заявки)
    sd_store = {ym: (n, a) for ym, n, a in DB.execute("select ym,coalesce(sd_n,0),coalesce(sd_amt,0) from kpi_cache where store=?", (STORE,))}
    sd_all = {ym: (n, a) for ym, n, a in DB.execute("select ym,coalesce(sd_n,0),coalesce(sd_amt,0) from kpi_cache where store='ALL'")}
    sd_yms = [ym for ym in sorted(set(sd_store) | set(sd_all), reverse=True) if (sd_store.get(ym, (0, 0))[0] or sd_all.get(ym, (0, 0))[0])][:6]
    sd_html = ""
    if sd_yms:
        srows = ""
        for ym in sd_yms:
            y, mm = ym.split("-"); nm = f"{UA_MON[int(mm)]} {y}"
            sn, sa = sd_store.get(ym, (0, 0)); an, aa = sd_all.get(ym, (0, 0))
            srows += (f"<tr><td>{nm}</td><td class=n>{sn}</td><td class=n style=color:#2E8B57>{money(sa)} грн</td>"
                      f"<td class=n>{an}</td><td class=n style=color:#2E8B57>{money(aa)} грн</td></tr>")
        sd_html = (f'<section class="p wide"><h2>💰 Виручка за датою продажу <small>SOLD · paymentDate · реальні продажі місяця</small></h2>'
                   f'<table><tr><th>Місяць</th><th class=n>{STORE} шт</th><th class=n>{STORE} сума</th><th class=n>Усі магазини шт</th><th class=n>Усі магазини сума</th></tr>{srows}</table>'
                   f'<p style=color:#6E5F65;font-size:12.5px;margin-top:8px>Рахується за <b>датою продажу</b> (коли виставлено SOLD) — збігається з фільтром «дата продажу» у SalesDrive. Таблиця «KPI по місяцях» нижче — за <b>датою заявки</b> (для конверсії й скасувань). «Усі магазини» = весь SalesDrive, разом із маркетплейсами (Rozetka/Etsy).</p></section>')
    return f"""<!doctype html><html lang=uk><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>KPI — {STORE}</title><link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>💗</text></svg>">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Golos+Text:wght@400;500;600;700&display=swap">
{CAB_CSS}
<style>#kt th,#kt td{{text-align:left !important}}#kt th:first-child,#kt td:first-child{{min-width:120px}}</style>
<div class=top><h1>📈 KPI · по місяцях</h1><span class=upd>дані SalesDrive, оновлено {upd_s}</span></div>
{_nav("KPI", AK)}
<div class=nav style=margin-top:-6px>{sw}</div>
<div class=grid>
{sd_html}
{nr_html}
<section class="p wide"><h2>KPI по місяцях <small>{STORE} · джерело SalesDrive · % і кількість у дужках</small></h2>
<table id=kt><tr><th>Місяць</th><th>Відвідувачі</th><th>Заявки</th><th>Скасовано ≤18%</th><th>Сума скасов.</th><th>Відмова</th><th>Продано</th><th>Сума продано</th><th>Повернення</th><th>Повторні ≥15%</th></tr>{out or ('<tr><td>ще не завантажено — тисни «Оновити з SalesDrive»</td></tr>' if empty else '')}</table>
<div style=color:#6E5F65;font-size:12.5px;margin-top:8px>
<p style=margin:0 0 6px>У кожній клітинці — <b>% (кількість)</b>.</p>
<ul style=margin:0;padding-left:18px;line-height:1.75>
<li><b>Відвідувачі</b> — усі сесії сайту з GA4 (<b>весь трафік, усі канали</b>), а не лише органіка. «—» для магазинів без підключеної GA4-property. (Органіка окремо — на вкладці SEO.)</li>
<li><b>Заявки</b> — усі замовлення місяця, без тесту й видалених (видалені = зазвичай спам/дублі).</li>
<li><b>Скасовано</b> — статус «Скасований» до відправки ÷ заявки. Ціль <b>≤18%</b> (зелений = у нормі).</li>
<li><b>Відмова</b> — Decline, не викупили посилку. Пізній статус — свіжий місяць занижує.</li>
<li><b>Продано</b> — статус SOLD ÷ заявки.</li>
<li><b>Повернення</b> — статус «Повернення» (гроші повернули ПІСЛЯ викупу, ставить менеджер) ÷ заявки. Уже <b>виключені</b> з «Продано», оборотів, лояльності й повторних.</li>
<li><b>Повторні</b> — рахуються лише по <b>отриманих (SOLD)</b> замовленнях: покупці місяця, для кого це не перша отримана покупка ÷ усі, хто отримав того місяця. Ціль <b>≥15%</b>. Історія з усіх даних SalesDrive.</li>
</ul>
<p style=margin:6px 0 0>Усе прямо з SalesDrive, кожне замовлення рахується раз.</p>
</div>
<p><a href="/kpirefresh?key={AK}" style="display:inline-block;background:#C94F72;color:#fff;padding:7px 16px;border-radius:8px;font-size:13px">↻ Оновити з SalesDrive</a> <span style=color:#A1939A;font-size:12px>займає ~10 хв (ліміти SalesDrive; з історією для «Повторні»)</span></p></section>
</div>
</div></html>"""

def seo_page(store=None):
    AK = os.environ.get("ADMIN_KEY", "")
    order = [s for s, _ in KPI_STORES]
    have = set(r[0] for r in DB.execute("select distinct store from kpi_cache"))
    all_stores = [s for s in order if s in have] or order
    STORE = store if store in all_stores else all_stores[0]
    sw = "".join(f'<a class="{"on" if s==STORE else ""}" href="/seo?key={AK}&store={urllib.parse.quote(s)}">{s}</a>' for s in all_stores)
    UA_MON = ["", "січень", "лютий", "березень", "квітень", "травень", "червень", "липень", "серпень", "вересень", "жовтень", "листопад", "грудень"]
    rows = DB.execute("select ym, seo_sold, seo_rev, seo_new, seo_den, seo_sess from kpi_cache where store=? order by ym desc", (STORE,)).fetchall()
    upd = DB.execute("select max(updated) from kpi_cache").fetchone()[0]
    upd_s = time.strftime("%d.%m %H:%M", time.localtime(upd)) if upd else "—"
    out = ""
    for ym, ssold, srev, snew, sden, sess in rows:
        y, mm = ym.split("-"); nm = f"{UA_MON[int(mm)]} {y}"
        rep = sden - snew
        newp = f"{snew/sden*100:.0f}%" if sden else "—"
        vis = f"{sess:,}".replace(",", " ") if sess else "—"
        conv = f"{ssold/sess*100:.1f}%" if sess else "—"
        rpv = f"{srev/sess:.1f} грн" if sess else "—"   # дохід з одного органічного відвідувача
        cg = "#6E5F65" if sess else "#C9BDB8"
        out += (f"<tr><td>{nm}</td><td><b>{ssold}</b></td><td>{('%d' % srev).replace(chr(44),' ')} грн</td>"
                f"<td>{snew} <span style=color:#A1939A>({newp})</span></td><td>{rep}</td>"
                f"<td style=color:{cg}>{vis}</td><td style=color:{cg}>{conv}</td><td style=color:{cg}>{rpv}</td></tr>")
    return f"""<!doctype html><html lang=uk><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>SEO — {STORE}</title><link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>💗</text></svg>">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Golos+Text:wght@400;500;600;700&display=swap">
{CAB_CSS}
<style>#st th,#st td{{text-align:left !important}}</style>
<div class=top><h1>🔎 SEO / органіка · по місяцях</h1><span class=upd>дані SalesDrive, оновлено {upd_s}</span></div>
{_nav("SEO", AK)}
<div class=nav style=margin-top:-6px>{sw}</div>
<div class=grid>
<section class="p wide"><h2>Органічні продажі <small>{STORE} · «без рекламної кампанії» = органіка/прямі</small></h2>
<table id=st><tr><th>Місяць</th><th>Продажі</th><th>Оборот</th><th>Нові</th><th>Повторні</th><th>Відвідувачі</th><th>Конверсія</th><th>Грн/відвідувач</th></tr>{out or '<tr><td>ще не завантажено — тисни «Оновити» на вкладці KPI</td></tr>'}</table>
<div style="color:#6E5F65;font-size:12.5px;margin-top:8px">
<ul style=margin:0;padding-left:18px;line-height:1.75>
<li><b>Продажі / Оборот</b> — отримані (SOLD) замовлення <b>без рекламної кампанії</b> (органічний пошук + прямі заходи; реклама/бот/соцмережі виключені).</li>
<li><b>Нові / Повторні</b> — серед органічних покупців місяця: для кого це перша отримана покупка / хто вже купував.</li>
<li><b>Відвідувачі</b> — органічні сесії з <b>GA4</b> (канал Organic Search), <b>Конверсія</b> = органічні продажі ÷ сесії. «—» для магазинів без підключеної GA4-property.</li>
<li><b>Грн/відвідувач</b> — органічний оборот ÷ органічні сесії (дохід з одного візиту з пошуку).</li>
</ul></div></section>
</div></html>"""

CHART_JS = r"""(function(){
 var D=CDATA,cur="Виручка",svg=document.getElementById('csvg');
 var W=1000,H=300,pl=58,pr=18,pt=22,pb=30;
 function fmt(v,m){ if(D.pct.indexOf(m)>=0) return (Math.round(v*100)/100).toFixed(2)+'%';
   return Math.round(v).toLocaleString('uk-UA').replace(/[  ]/g,' '); }
 function draw(){
  var data=D.series[cur],labs=D.labels,n=data.length;
  var max=Math.max.apply(null,data.concat([0]));if(max<=0)max=1;
  var iw=W-pl-pr,ih=H-pt-pb;
  var x=function(i){return pl+(n<=1?iw/2:iw*i/(n-1));};
  var y=function(v){return pt+ih*(1-v/(max*1.12));};
  var s='';
  for(var g=0;g<=4;g++){var gv=max*1.12*g/4,gy=pt+ih*(1-g/4);
   s+='<line x1="'+pl+'" y1="'+gy+'" x2="'+(W-pr)+'" y2="'+gy+'" stroke="var(--line)" stroke-width="1"/>';
   s+='<text x="'+(pl-8)+'" y="'+(gy+4)+'" text-anchor="end" font-size="12" fill="var(--ink3)">'+fmt(gv,cur)+'</text>';}
  s+='<polyline points="'+data.map(function(v,i){return x(i)+','+y(v);}).join(' ')+'" fill="none" stroke="var(--acc)" stroke-width="2.5" stroke-linejoin="round"/>';
  for(var i=0;i<n;i++){s+='<circle cx="'+x(i)+'" cy="'+y(data[i])+'" r="3.6" fill="var(--acc)"/>';
   s+='<text x="'+x(i)+'" y="'+(y(data[i])-9)+'" text-anchor="middle" font-size="11.5" fill="var(--ink2)">'+fmt(data[i],cur)+'</text>';
   s+='<text x="'+x(i)+'" y="'+(H-9)+'" text-anchor="middle" font-size="12" fill="var(--ink3)">'+labs[i]+'</text>';}
  svg.innerHTML=s;
 }
 var btns=document.querySelectorAll('.mch a');
 btns.forEach(function(b){b.onclick=function(){cur=b.getAttribute('data-m');btns.forEach(function(z){z.classList.remove('on');});b.classList.add('on');draw();};});
 draw();
})();"""

def behavior_page(month=""):
    AK = os.environ.get("ADMIN_KEY", "")
    ev, upd = ga_get("events")
    cta, _ = ga_get("blog_cta"); ms, _ = ga_get("mysize"); cf, _ = ga_get("carrier")
    sel_m = month   # обраний місяць 'YYYY-MM' для блоку конверсії
    upd_s = time.strftime("%d.%m %H:%M", time.localtime(upd)) if upd else "—"
    g = lambda k: int(ev.get(k, 0))
    pct = lambda a, b: f"{a/b*100:.0f}%" if b else "—"
    rat = lambda a, b: f"{a/b:.1f}×" if b else "—"
    lab = lambda k: "— без мітки (до 29.11)" if (not k or k in ("(not set)", "(не визначено)")) else k
    tiles = lambda *pv: "<div class=tiles>" + "".join(f"<div class=tile><b>{v}</b><span>{l}</span></div>" for v, l in pv) + "</div>"

    cta_v, cta_c, cta_s, cta_x = g("blog_cta_view"), g("blog_cta_click"), g("blog_cta_swap"), g("blog_cta_close")
    cta_warn = cta_c > cta_v and cta_v > 0
    cta_tot = tiles((cta_v, "показів"), (cta_c, "кліків"), (rat(cta_c, cta_v), "кліків/показ"), (cta_s, "перегорт."), (cta_x, "закрили ×"))
    art_cell = lambda a: (lab(a) if lab(a).startswith("—")
                          else f'<a href="https://mamulya.lviv.ua/blog/{a}" target=_blank rel=noopener style="color:var(--acc)">{a}</a>')
    cta_rows = "".join(f"<tr><td>{art_cell(a)}</td><td class=n>{d.get('blog_cta_view',0)}</td><td class=n>{d.get('blog_cta_click',0)}</td><td class=n>{rat(d.get('blog_cta_click',0), d.get('blog_cta_view',0))}</td></tr>"
                       for a, d in sorted(cta.items(), key=lambda x: -x[1].get("blog_cta_view", 0))
                       if d.get('blog_cta_view', 0) or d.get('blog_cta_click', 0))
    cta_art = f"<table><tr><th>Стаття</th><th class=n>Показів</th><th class=n>Кліків</th><th class=n>Кліків/показ</th></tr>{cta_rows or '<tr><td colspan=4>ще збирається (за статтею — з 29.11)</td></tr>'}</table>"
    cta_note = ("<div style='color:#B8325A;font-size:12.5px;margin-top:8px'>⚠️ Кліків значно більше за покази — подія <code>blog_cta_view</code> недораховує (або <code>blog_cta_click</code> спрацьовує на кожне перегортання/зайве). CTR поки некоректний — варто перевірити GTM-тег <code>blog-cta.js</code>. Цифри сирі, як у GA4.</div>" if cta_warn else "")

    ms_o, ms_r, ms_h, ms_m = g("mysize_open"), g("mysize_result"), g("mysize_help"), g("mysize_more")
    ms_tot = tiles((ms_o, "почали ввід"), (ms_r, "результат"), (ms_h, "хелп TG/Viber"), (ms_m, "моделі →"))
    ms_rows = "".join(f"<tr><td>{lab(b)}</td><td class=n>{d.get('mysize_result',0)}</td><td class=n>{d.get('mysize_help',0)}</td><td class=n>{d.get('mysize_more',0)}</td></tr>"
                      for b, d in sorted(ms.items(), key=lambda x: -x[1].get("mysize_result", 0))
                      if d.get('mysize_result', 0) or d.get('mysize_help', 0) or d.get('mysize_more', 0))
    ms_brand = f"<table><tr><th>Бренд</th><th class=n>Результатів</th><th class=n>Хелп</th><th class=n>Моделі →</th></tr>{ms_rows or '<tr><td colspan=4>ще збирається (за брендом — з 29.11)</td></tr>'}</table>"

    cf_r, cf_c, cf_e = g("carrierfit_result"), g("carrierfit_click"), g("carrierfit_edit")
    CF_UA = {"yes": "✅ підійде", "no": "❌ не підійде", "unknown": "🤔 уточнити"}
    cf_dist = "".join(f"<tr><td>{CF_UA.get(k, k)}</td><td class=n>{v}</td><td class=n>{pct(v, cf_r)}</td></tr>" for k, v in sorted(cf.items(), key=lambda x: -x[1]))
    cf_tbl = (tiles((cf_r, "результатів"), (cf_c, "кліки товар/хелп"), (cf_e, "зміна мірок"))
              + (f"<table><tr><th>Вердикт</th><th class=n>К-сть</th><th class=n>%</th></tr>{cf_dist}</table>" if cf_dist else ""))

    NAV = [("search", "🔎 Пошук (сабмітів)"), ("filter_apply", "Фільтр застосовано"), ("sort_change", "Зміна сортування"),
           ("menu_click", "Клік по меню"), ("tab_click", "Вкладки PDP"), ("select_size", "Вибір розміру"),
           ("size_chart_open", "Таблиця розмірів"), ("add_to_wishlist_click", "В обране"), ("add_to_compare", "До порівняння"),
           ("select_promotion", "Клік по банеру"), ("select_related_item", "Клік «Схожі»"), ("click_phone", "📞 Клік по телефону"),
           ("discount_widget_click", "Віджет −7%")]
    nav_rows = "".join(f"<tr><td>{lbl}</td><td class=n>{g(k)}</td></tr>" for k, lbl in NAV)
    sect = g("section_view")

    # денна воронка сайту: сесії (GA4) × замовлення/продажі (SalesDrive, за датою замовлення)
    import datetime as _dt
    sess_d, _ = ga_get("sess_daily")
    conv = {r[0]: (r[1], r[2], r[3]) for r in DB.execute("select day,orders,sold,amount from conv_daily").fetchall()}
    WD = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Нд"]
    MON = ["", "січ", "лют", "бер", "кві", "тра", "чер", "лип", "сер", "вер", "жов", "лис", "гру"]
    money = lambda a: f"{a:,.0f}".replace(",", " ") if a else "—"
    pctf = lambda a, b: f"{a/b*100:.2f}%" if b else "—"   # CR сайту <1% — треба 2 десяткові, інакше злипаються
    cmonths = sorted({d[:7] for d in set(sess_d) | set(conv)}, reverse=True)   # 'YYYY-MM' за спаданням
    if sel_m not in cmonths: sel_m = cmonths[0] if cmonths else time.strftime("%Y-%m")
    msw = "".join(f'<a class="{"on" if m == sel_m else ""}" href="/behavior?key={AK}&m={m}">{MON[int(m[5:])]} {m[2:4]}</a>' for m in cmonths)
    conv_sw = f'<div class=nav style="margin:0 0 10px">{msw}</div>' if cmonths else ""
    def _se(day):   # сесії: [всі, залучені]; старий кеш (int) → обидва однакові до першого рефрешу
        v = sess_d.get(day)
        if not v: return 0, 0
        return (v[0], v[1]) if isinstance(v, list) else (v, v)
    cdays = sorted((d for d in set(sess_d) | set(conv) if d[:7] == sel_m), reverse=True)
    tst = tseng = to = ts = 0; ta = 0.0; crows = []
    for day in cdays:
        st_, en_ = _se(day); o_, s_, a_ = conv.get(day, (0, 0, 0))
        tst += st_; tseng += en_; to += o_; ts += s_; ta += a_
        try: wd = WD[_dt.date(*map(int, day.split("-"))).weekday()]
        except Exception: wd = ""
        we = " style='color:var(--ink3)'" if wd in ("Сб", "Нд") else ""
        crows.append(f"<tr{we}><td>{day[8:]}.{day[5:7]} {wd}</td><td class=n>{st_ or '—'}</td><td class=n>{en_ or '—'}</td><td class=n>{o_ or '—'}</td><td class=n>{pctf(o_, en_)}</td><td class=n>{s_ or '—'}</td><td class=n><b>{pctf(s_, en_)}</b></td><td class=n>{money(a_)}</td></tr>")
    conv_tiles = tiles((tst, "сесій усього"), (tseng, "залучені"), (to, "замовлень"), (ts, "продано"), (pctf(to, tseng), "CR заявки"), (pctf(ts, tseng), "CR продаж"))
    conv_tbl = (f"<table><tr><th>Дата</th><th class=n>Сесії</th><th class=n>Залуч.</th><th class=n>Замовл.</th><th class=n>CR заявки</th><th class=n>Продано</th><th class=n>CR продаж</th><th class=n>Виручка, грн</th></tr>{''.join(crows)}</table>"
                if cdays else "<div style='color:var(--ink3)'>Нема даних за місяць.</div>")
    conv_note = "<div style='color:#6E5F65;font-size:12.5px;margin-top:8px'><b>Залучені</b> — сесії, де людина реально взаємодіяла (GA4 engaged: ≥10с / ≥2 стор. / подія); боти й сміття миттєво відскакують і сюди НЕ потрапляють. <b>CR рахуємо від залучених</b> — чесніша воронка. «Сесії» — увесь трафік (для порівняння й ловлі аномалій). Замовлення/продажі — SalesDrive за датою <b>замовлення</b> (sajt 94/97). CR продаж за останні 2–4 дні занижений (замовлення ще дозрівають). Атрибуція: день сесії = день замовлення.</div>"

    # річний графік із перемикачем метрик (між рядком місяців і плитками)
    import json as _json
    mo_asc = sorted({d[:7] for d in set(sess_d) | set(conv)})
    agg = {m: [0, 0, 0, 0, 0.0] for m in mo_asc}   # [сесії, залучені, замовлення, продано, виручка]
    for d in sess_d:
        if d[:7] in agg: st_, en_ = _se(d); agg[d[:7]][0] += st_; agg[d[:7]][1] += en_
    for d, (o_, s_, a_) in conv.items():
        if d[:7] in agg: agg[d[:7]][2] += o_; agg[d[:7]][3] += s_; agg[d[:7]][4] += a_
    cj = _json.dumps({
        "labels": [MON[int(m[5:])] for m in mo_asc],
        "series": {
            "Виручка": [round(agg[m][4]) for m in mo_asc],
            "CR продаж": [round(agg[m][3] / agg[m][1] * 100, 2) if agg[m][1] else 0 for m in mo_asc],
            "CR заявки": [round(agg[m][2] / agg[m][1] * 100, 2) if agg[m][1] else 0 for m in mo_asc],
            "Залучені": [agg[m][1] for m in mo_asc],
            "Сесії усього": [agg[m][0] for m in mo_asc],
            "Замовлення": [agg[m][2] for m in mo_asc],
            "Продано": [agg[m][3] for m in mo_asc],
        },
        "pct": ["CR продаж", "CR заявки"],
    }, ensure_ascii=False)
    mbtns = "".join(f'<a href="javascript:void(0)" data-m="{m}"{" class=on" if m == "Виручка" else ""}>{m}</a>'
                    for m in ["Виручка", "CR продаж", "CR заявки", "Залучені", "Сесії усього", "Замовлення", "Продано"])
    conv_chart = ('<div class="nav mch" style="margin:2px 0 6px">' + mbtns + '</div>'
                  '<svg id=csvg viewBox="0 0 1000 300" style="width:100%;height:auto;display:block;margin-bottom:10px"></svg>'
                  '<script>CDATA=' + cj + ';' + CHART_JS + '</script>') if mo_asc else ""

    note = "<div style='color:#6E5F65;font-size:12.5px;margin-top:8px'>Дані GA4 за останні 30 днів. Розрізи за статтею/брендом/вердиктом — з 29.11 (GA4 не бекфілить виміри).</div>"
    miss = "<div style='color:#B8325A;font-size:12.5px;margin-top:6px'>⚠️ Деталізація (яка секція / запит / фільтр / розмір) поки недоступна: у GA4 не зареєстровані виміри <code>section_name, search_term, filter_type, sort_type, tab_name, size, menu_item</code>. Скажи — підготую список до реєстрації (місце є: 36/50).</div>"
    empty = "" if upd else "<section class='p wide'><h2>⏳ Ще не завантажено</h2><div>Тисни «🔄 Оновити» вище — перший збір з GA4 за 30 днів.</div></section>"

    return f"""<!doctype html><html lang=uk><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Поведінка на сайті</title><link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>💗</text></svg>">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Golos+Text:wght@400;500;600;700&display=swap">
{CAB_CSS}
<div class=top><h1>🧭 Поведінка на сайті <small>GA4 · останні 30 днів</small></h1><span class=upd>оновлено {upd_s} <a class=upd style='margin-left:8px' href="/gaeventsrefresh?key={AK}">🔄 Оновити</a></span></div>
{_nav("Поведінка", AK)}
{empty}
<div class=grid>
<section class="p wide"><h2>📈 Конверсія сайту по днях <small>Mamulya.lviv · замовлення й продаж ÷ сесії</small></h2>{conv_sw}{conv_chart}{conv_tiles}{conv_tbl}{conv_note}</section>
<section class="p"><h2>🆕 Новинки · Blog sticky CTA <small>плашка в статтях блогу</small></h2>{cta_tot}{cta_note}{note}</section>
<section class="p"><h2>📐 Віджет «Мій розмір»</h2>{ms_tot}<div style=margin-top:10px>{ms_brand}</div><div style='color:#6E5F65;font-size:12.5px;margin-top:8px'>«Результат» рахується на кожен перерахунок (зміна варіанта/розміру теж), тому може бути більший за «почали ввід».</div></section>
<section class="p"><h2>🧸 Слінг-фіт <small>«Чи підійде малюку?»</small></h2>{cf_tbl}</section>
<section class="p wide"><h2>📖 Blog CTA за статтями <small>розріз з 29.11 · клік — відкрити статтю</small></h2>{cta_art}</section>
<section class="p"><h2>📜 Догортування секцій</h2>{tiles((sect, "section_view, всього"))}{miss}</section>
<section class="p"><h2>🧭 Навігація й пошук <small>кількість подій</small></h2><table><tr><th>Взаємодія</th><th class=n>За 30 днів</th></tr>{nav_rows}</table>{miss}</section>
</div></html>"""

def _nav(active, AK):
    tabs = [("Огляд", f"/admin?key={AK}"), ("Розсилки", f"/posts?key={AK}"), ("Опитування", f"/bfpoll?key={AK}"), ("KPI", f"/kpi?key={AK}"), ("SEO", f"/seo?key={AK}"), ("Поведінка", f"/behavior?key={AK}")]
    return '<div class=nav>' + "".join(f'<a class="{"on" if active==lbl else ""}" href="{url}">{lbl}</a>' for lbl, url in tabs) + '</div>'

def admin_page():
    AK = os.environ.get("ADMIN_KEY", "")
    q = lambda sql, *a: DB.execute(sql, a).fetchall()
    n = lambda sql: q(sql)[0][0]
    now = time.time()
    LAUNCH = 1789045200  # 10.09.2026 — старт SMS
    LOYAL = "('Mamulya.lviv','Modnamama','Znana Mama','AntiAge')"  # воронка лише по магазинах програми
    orders_since = n(f"select count(*) from orders where ts>={LAUNCH} and status not in (6,7,13,15,8) and store in {LOYAL}")
    entered = n(f"select count(*) from customers where created>={LAUNCH}")
    conv = f"{entered/orders_since*100:.0f}%" if orders_since else "—"
    nc = n("select count(*) from customers")
    picks = {r[0]: r[1] for r in q("select cnt, count(*) from (select c.chat_id, (select count(*) from gifts g where g.chat_id=c.chat_id) cnt from customers c) group by cnt")}
    p0 = picks.get(0, 0); p1 = picks.get(1, 0); p2 = sum(v for k, v in picks.items() if k >= 2)
    pickers = nc - p0
    # чекають подарунка = мають отримане замовлення (SOLD) і ще 0 подарунків → можуть обрати
    waiting = n("select count(*) from customers c where coalesce(c.phone,'')!='' and not exists(select 1 from gifts g where g.chat_id=c.chat_id) and exists(select 1 from orders o where o.phone=c.phone and o.status=5)")
    bso = dict(q(f"select store, count(*) from orders where ts>={LAUNCH} and status not in (6,7,13,15,8) and store in {LOYAL} group by 1"))
    bse = dict(q(f"select store, count(*) from customers where created>={LAUNCH} and coalesce(store,'')!='' group by 1"))
    daily_o = dict(q(f"select date(ts,'unixepoch','localtime') d, count(*) from orders where ts>={LAUNCH} and status not in (6,7,13,15,8) and store in {LOYAL} group by d"))
    daily_e = dict(q(f"select date(created,'unixepoch','localtime') d, count(*) from customers where created>={LAUNCH} group by d"))
    daily_rows = ""
    for d in sorted(set(daily_o) | set(daily_e), reverse=True)[:14]:
        o, e = daily_o.get(d, 0), daily_e.get(d, 0)
        c = f"{e/o*100:.0f}%" if o else "—"
        daily_rows += f"<tr><td>{d[8:10]}.{d[5:7]}</td><td class=n>{o}</td><td class=n>{e}</td><td class=n>{c}</td></tr>"
    mg_total = n("select count(*) from legacy")
    mg_sent = n("select count(*) from sent where key='mig1'")
    mg_in = n("select count(*) from legacy l where exists(select 1 from customers c where c.chat_id=l.chat_id)")
    mg_phone = n("select count(*) from legacy l where exists(select 1 from customers c where c.chat_id=l.chat_id and c.phone!='')")
    mg_gift = n("select count(*) from legacy l where exists(select 1 from gifts g where g.chat_id=l.chat_id)")
    def mrow(label, v, base):
        return f"<tr><td>{label}</td><td class=n>{v}</td><td class=n>{(v/base*100 if base else 0):.0f}%</td></tr>"
    mg_rows = (f"<tr><td>У списку старого бота</td><td class=n>{mg_total}</td><td></td></tr>"
        + mrow("Розсилку доставлено", mg_sent, mg_total)
        + mrow("Перейшли в новий бот", mg_in, mg_sent or mg_total)
        + mrow("Підтвердили номер", mg_phone, mg_in or 1)
        + mrow("Взяли подарунок", mg_gift, mg_in or 1))
    stages = q("select stage,count(*) from customers group by stage order by 2 desc")
    stores = q("select coalesce(nullif(store,''),'інше'), count(*) from orders group by 1 order by 2 desc")
    srcs = q("select case when src like 'blog_%' then 'blog' else coalesce(nullif(src,''),'—') end, count(*) from customers group by 1 order by 2 desc")
    # blog readers per article (src = blog_<slug>): entered → left phone → traced to a real order
    blog_arts = q("""select substr(src,6), count(*),
        sum(case when coalesce(phone,'')!='' then 1 else 0 end),
        sum(case when coalesce(phone,'')!='' and exists(select 1 from orders o where o.phone=customers.phone and o.status not in (6,7,13,15,8)) then 1 else 0 end)
        from customers where src like 'blog_%' group by 1 order by 2 desc""")
    gifts = q("select gift,count(*) from gifts group by gift order by 2 desc")
    base = base_levels()
    lvl_counts = {}
    for _, _, name, *_ in base: lvl_counts[name] = lvl_counts.get(name, 0) + 1
    near_all = sorted([b for b in base if 0 < b[5] <= 1000], key=lambda b: b[5])
    near = near_all[:10]
    getname = lambda ph: (DB.execute("select name from names where phone=?", (ph,)).fetchone() or ["—"])[0]
    cptype = lambda pfx: (n(f"select count(*) from coupons where code like '{pfx}%'"), n(f"select count(*) from coupons where code like '{pfx}%' and expires>{now}"))
    mm_all, mm_live = cptype("MMBOT"); zn_all, zn_live = cptype("ZNBOT")
    cpn = q("select c.code, coalesce(nullif(cu.phone,''),c.chat_id), datetime(c.expires,'unixepoch','localtime'), c.expires>?, c.reminded from coupons c left join customers cu on cu.chat_id=c.chat_id order by c.expires desc limit 50", now)
    pr_in = n("select count(*) from customers where src='promo'")
    pr_ans = n("select count(*) from sent where key='promo0'")
    ANS_UA = {"pregnant": "🤰 чекає малюка", "mama": "🤱 вже мама", "gift": "🎁 на подарунок", "org": "🏢 організація", "look": "👀 роздивляється"}
    pr_answers = q("select substr(key,10), count(*) from sent where key like 'promoans:%' group by 1 order by 2 desc")
    pr_bought = n("select count(*) from customers c where c.src='promo' and c.phone!='' and exists(select 1 from orders o where o.phone=c.phone)")
    love7 = n(f"select count(*) from orders where coupon='LOVE7' and ts>={LAUNCH} and status not in (6,7,13,15,8)")
    pr_r1 = n("select count(*) from sent where key='promo_r1'"); pr_r2 = n("select count(*) from sent where key='promo_r2'")
    pr_rows = f"""<tr><td>Перейшли з попапа</td><td class=n>{pr_in}</td><td></td></tr>
<tr><td>Відповіли на питання → LOVE7</td><td class=n>{pr_ans}</td><td class=n>{(pr_ans/pr_in*100 if pr_in else 0):.0f}%</td></tr>"""
    for k, v in pr_answers:
        pr_rows += f"<tr class=sub><td>{ANS_UA.get(k, k)}</td><td class=n>{v}</td><td class=n>{(v/pr_ans*100 if pr_ans else 0):.0f}%</td></tr>"
    pr_rows += f"""<tr><td>Нагадувань про код (д2/д5)</td><td class=n>{pr_r1}/{pr_r2}</td><td></td></tr>
<tr><td><b>Замовлень із кодом LOVE7 (по CRM)</b></td><td class=n><b>{love7}</b></td><td></td></tr>
<tr class=sub><td>з них простежено до бота</td><td class=n>{pr_bought}</td><td></td></tr>"""
    cust = q("select c.chat_id, coalesce(nullif(c.phone,''),'—'), coalesce((select name from names nm where nm.phone=c.phone),'—'), c.stage, c.dob, datetime(c.created,'unixepoch','localtime'), (select count(*) from gifts g where g.chat_id=c.chat_id), coalesce(nullif(c.src,''),'—'), coalesce(nullif(c.store,''),'—'), case when coalesce(c.phone,'')='' then 0 else (select coalesce(sum(o.amount),0) from orders o where o.phone=c.phone and " + loyal_f("o.") + ") end, (select count(*) from sent s where s.chat_id=c.chat_id and s.key like 'promo_r%') from customers c order by c.created desc limit 1000")
    CODE_UA = {"LOVE7": "LOVE7 · велком-попап −7%", "FREESHIP": "FREESHIP · безкошт. доставка", "MAMA150": "MAMA150 · −150 грн Mamulya",
               "MMBOT": "−300 грн Modnamama (персон.)", "ZNBOT": "−10% Znana (персон.)", "FRIEND300": "FRIEND300 · реферал −300"}
    coup_use = q(f"""select case when coupon like 'MMBOT%' then 'MMBOT' when coupon like 'ZNBOT%' then 'ZNBOT' else coupon end code,
        count(*), coalesce(sum(amount),0), coalesce(sum(case when status=5 then amount else 0 end),0)
        from orders where coupon!='' and ts>={LAUNCH} group by code order by 3 desc""")
    coup_use_rows = "".join(f"<tr><td>{CODE_UA.get(c, c)}</td><td class=n>{cnt}</td><td class=n>{tot:,.0f}</td><td class=n>{sold:,.0f}</td></tr>".replace(",", " ") for c, cnt, tot, sold in coup_use)
    no_purchase = n("select count(*) from customers c where not exists(select 1 from orders o where o.phone=c.phone and o.status not in (6,7,13,15,8) and c.phone!='')")
    cards = [("Клієнтів у боті", nc), ("З номером", n("select count(*) from customers where phone!=''")),
             ("Ще без покупок", no_purchase),
             ("Замовлень у базі", n("select count(*) from orders")), ("Подарунків", n("select count(*) from gifts")),
             ("Активних купонів", n(f"select count(*) from coupons where expires>{now}"))]

    def rows(data, names=None, pct_of=None):
        mx = max([r[1] for r in data], default=1) or 1
        tot = pct_of or sum(r[1] for r in data) or 1
        out = ""
        for k, v in data:
            label = (names or {}).get(k, k)
            out += f"<tr><td>{label}</td><td class=n>{v}</td><td class=n>{v/tot*100:.0f}%</td><td class=b><i style=width:{int(v/mx*100)}%></i></td></tr>"
        return out

    SRC_UA = {"sms": "SMS", "qr": "QR з пакування", "web": "сайт", "migrate": "міграція", "direct": "самі знайшли", "promo": "попап −7%", "loyal": "SMS лояльність", "blog": "📖 Блог (усі статті)", "—": "—"}
    src_ua = lambda s: ("📖 " + s[5:]) if s and s.startswith("blog_") else SRC_UA.get(s, s)
    blog_bot = {a: ent for a, ent, wph, bgt in blog_arts}                        # slug -> зайшли в бот
    blog_crm = {s: (l, so, am) for s, l, so, am in q("select slug,leads,sold,amount from blog_rev")}  # slug -> (заявок, продано, грн) з SalesDrive
    _blog_slugs = sorted(set(blog_bot) | set(blog_crm), key=lambda s: (-blog_crm.get(s, (0, 0, 0))[2], -blog_bot.get(s, 0)))
    blog_tbl = "".join(
        f"<tr><td>📖 {s}</td><td class=n>{blog_bot.get(s, 0) or '—'}</td>"
        f"<td class=n>{blog_crm.get(s, (0, 0, 0))[0] or '—'}</td>"
        f"<td class=n>{blog_crm.get(s, (0, 0, 0))[1] or '—'}</td>"
        f"<td class=n>{(format(int(blog_crm[s][2]), ',').replace(',', ' ')) if s in blog_crm and blog_crm[s][2] else '—'}</td></tr>"
        for s in _blog_slugs) or "<tr><td colspan=5>ще нема переходів з блогу</td></tr>"
    fun = f"""<tr><td>Замовлень з 10.09</td><td class=n>{orders_since}</td><td></td></tr>
<tr><td><b>Перейшли в бот</b></td><td class=n><b>{entered}</b></td><td class=n><b>{conv}</b></td></tr>"""
    for st in sorted(set(bso) | set(bse), key=lambda x: -bso.get(x, 0)):
        o, e = bso.get(st, 0), bse.get(st, 0)
        sms_store = st in ("Mamulya.lviv", "Modnamama", "Znana Mama")
        c = (f"{e/o*100:.0f}%" if o else "—") if sms_store else ("окремий бот" if st == "AntiAge" else "без SMS")
        fun += f"<tr class=sub><td>{st}</td><td class=n>{o} → {e}</td><td class=n>{c}</td></tr>"
    fun += f"""<tr><td>Нічого не обрали</td><td class=n>{p0}</td><td class=n>{(p0/nc*100 if nc else 0):.0f}%</td></tr>
<tr><td>↳ 🎁 Чекають подарунка <small style=color:#A1939A>(є отримане замовл., ще 0 подарунків)</small></td><td class=n style=color:#B8325A><b>{waiting}</b></td><td class=n>{(waiting/p0*100 if p0 else 0):.0f}% з них</td></tr>
<tr><td>Обрали 1</td><td class=n>{p1}</td><td class=n>{(p1/nc*100 if nc else 0):.0f}%</td></tr>
<tr><td>Обрали 2+</td><td class=n>{p2}</td><td class=n>{(p2/nc*100 if nc else 0):.0f}%</td></tr>"""

    coup_sum = f"""<tr><td>🛍 Modnamama −300</td><td class=n>{mm_all}</td><td class=n>акт. {mm_live}</td></tr>
<tr><td>🤍 Znana −10%</td><td class=n>{zn_all}</td><td class=n>акт. {zn_live}</td></tr>
<tr><td>🎟 −150 (натискань)</td><td class=n>{n("select count(*) from gifts where gift='mam150'")}</td><td></td></tr>"""
    coup_list = "".join(f"<tr><td><code>{c}</code></td><td>{who}</td><td class=n>{exp[:10]}</td><td>{'🟢' if live else '⚪'}{' 🔔' if rem else ''}</td></tr>" for c, who, exp, live, rem in cpn)

    LVL_SEG = {"Діамант": "diamond", "VIP": "vip", "Смарт": "smart", "Базовий": "basic", "—": "none"}
    _lvo = ["Діамант", "VIP", "Смарт", "Базовий", "—"]
    _lvmx = max((lvl_counts.get(nm, 0) for nm in _lvo), default=1) or 1; _lvtot = len(base) or 1
    lvl_rows = "".join(
        f"<tr><td><a href='/seglist?key={AK}&seg=lvl:{LVL_SEG[nm]}'>{nm}</a></td><td class=n>{lvl_counts.get(nm,0)}</td>"
        f"<td class=n>{lvl_counts.get(nm,0)/_lvtot*100:.0f}%</td>"
        f"<td class=b><i style=width:{int(lvl_counts.get(nm,0)/_lvmx*100)}%></i></td></tr>" for nm in _lvo)
    near_rows = "".join(f"<tr><td>{b[0]}</td><td>{getname(b[0])}</td><td class=n>{b[1]:,.0f} грн</td><td class=n>{b[5]:,.0f} грн до «{b[4]}»</td></tr>".replace(",", " ") for b in near)
    def _disc(total):
        cur = next(((t, p, n) for t, p, n in LVL if total >= t), None)
        return f"{cur[1]}% {cur[2]}" if cur else "—"
    def _icon(total):
        if total >= 25000: return "💎 "
        if total >= 15000: return "⭐ "
        if total == 0: return "🆕 "
        return "💜 "
    def _ccls(r):
        return ("named" if r[2] != '—' else "noname") + (" popup" if (r[7] == "promo" and not r[9]) else "")
    cust_rows = "".join(f"<tr class='crow {_ccls(r)}'><td>{_icon(r[9])}<a href=/client?key={AK}&id={r[0]}>{r[2] if r[2]!='—' else r[0]}</a></td><td>{r[1]}</td><td>{r[8]}</td><td>{STAGE_UA.get(r[3], r[3])}</td><td>{r[4] or '—'}</td><td>{src_ua(r[7])}</td><td class=n>{r[5][5:16]}</td><td class=n>{('🔔 ' + str(r[10])) if r[10] else '—'}</td><td class=n>{r[6]}</td><td class=n>{r[9]:,.0f}".replace(",", " ") + f"</td><td class=n>{_disc(r[9])}</td></tr>" for r in cust)
    n_all = len(cust); n_named = sum(1 for r in cust if r[2] != '—'); n_popup = sum(1 for r in cust if r[7] == "promo" and not r[9])
    cust_filter = ("<style>.cfilt button{background:#fff;border:1px solid #e9d9d3;color:#6E5F65;border-radius:999px;padding:6px 14px;font-size:13px;cursor:pointer}.cfilt button.on{background:#C94F72;color:#fff;border-color:#C94F72}.cfilt b{font-weight:700}</style>"
        "<div class=cfilt style='margin:0 0 10px;display:flex;gap:8px;flex-wrap:wrap'>"
        f"<button type=button class=on onclick=\"cf(this,'all')\">Усі <b>{n_all}</b></button>"
        f"<button type=button onclick=\"cf(this,'named')\">👤 Знаємо імʼя <b>{n_named}</b></button>"
        f"<button type=button onclick=\"cf(this,'popup')\">🪧 З попапа · ще не купили <b>{n_popup}</b></button></div>"
        "<script>function cf(b,f){document.querySelectorAll('.cfilt button').forEach(x=>x.classList.remove('on'));b.classList.add('on');"
        "document.querySelectorAll('tr.crow').forEach(r=>{r.style.display=(f=='all'||r.classList.contains(f))?'':'none'})}</script>")

    cfg_stage = "".join(f"<tr><td>{STAGE_UA.get(st, st)}</td><td>{', '.join(kws)}</td></tr>" for st, kws in STAGE_RULES)
    cfg_gifts = "".join(f"<tr><td>{STAGE_UA.get(st, st)}</td><td>{' → '.join(g['label'] for g in gs)}</td></tr>" for st, gs in GIFTS.items())
    cfg_life = "".join(f"<tr><td>{STAGE_UA.get(st, st)}</td><td class=n>+{it[0]}д</td><td>{it[2]}</td><td>{(it[3] or '—').replace('https://','')}</td></tr>" for st, items in LIFECYCLE.items() for it in items)  # index, не unpack — тупли бувають 4 і 5 полів
    cfg_texts = "".join(f"<tr><td><code>{k}</code></td><td>{v.replace(chr(10),'<br>')}</td></tr>" for k, v in T.items())

    def panel(title, inner, wide=False, extra=""):
        return f'<section class="p{" wide" if wide else ""}"><h2>{title}{extra}</h2>{inner}</section>'
    def det(title, inner):
        return f'<details class="p wide"><summary>{title}</summary>{inner}</details>'

    return f"""<!doctype html><html lang=uk><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Mamulya Bot — кабінет</title><link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>💗</text></svg>">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Golos+Text:wght@400;500;600;700&display=swap">
{CAB_CSS}
<div class=top><h1>💗 Mamulya Bot</h1>{("<a class=upd style='margin-left:10px' href='" + os.environ.get("PEER_ANTIAGE", "") + "'>🌿 AntiAge →</a>") if os.environ.get("PEER_ANTIAGE") else ""}<span class=upd>оновлено {time.strftime("%d.%m %H:%M")}</span>
<span class=upd style=margin-left:auto><a href="/segments.csv?key={AK}">CSV сегментів ↓</a></span></div>
{_nav("Огляд", AK)}
<div class=tiles>{"".join(f"<div class=tile><b>{v}</b><span>{k}</span></div>" for k, v in cards)}</div>
<div class=grid>
{panel("Воронка · SMS → бот → подарунки <small>лише магазини програми</small>", f"<table>{fun}</table>")}
{panel("Звідки прийшли в бот", f"<table>{rows(srcs, SRC_UA)}</table>")}
{panel("📖 Блог → бот → продажі <small>за статтею · виручка з SalesDrive (utm_campaign)</small>", f"<table><tr><th>Стаття</th><th>У бот</th><th>Заявок<br><small>CRM</small></th><th>Продано<br><small>CRM</small></th><th>Виручка, грн</th></tr>{blog_tbl}</table>")}
{panel("Міграція зі старого бота", f"<table>{mg_rows}</table>")}
{panel("Попап −7% (велком-потік)", f"<table>{pr_rows}</table>")}
{panel("По днях", f"<table><tr><th>Дата</th><th>Замовл.</th><th>У бот</th><th>Конв.</th></tr>{daily_rows}</table>", extra=" <small>останні 14 днів</small>")}
{panel("Обрані подарунки", f"<table>{rows(gifts, GIFT_UA, pct_of=pickers or 1)}</table>", extra=f" <small>% від {pickers} з подарунками</small>")}
{panel("Купони", f"<table>{coup_sum}</table>")}
{panel("Використання кодів у замовленнях <small>з 10.09, по CRM</small>", f"<table><tr><th>Код</th><th>Замовлень</th><th>Сума, грн</th><th>з них отримано</th></tr>{coup_use_rows or '<tr><td>поки нема</td></tr>'}</table>", wide=True)}
{panel("Замовлення за магазинами", f"<table>{rows(stores)}</table>")}
{panel("Клієнти за стадіями", f"<table>{rows(stages, STAGE_UA)}</table>")}
{panel("Рівні бази", f"<table>{lvl_rows}</table>", extra=f" <small>{len(base)} клієнтів з покупками</small>")}
{panel("Останні клієнти", cust_filter + f"<table><tr><th>Клієнт</th><th>Телефон</th><th>Магазин</th><th>Стадія</th><th>ДН/ПДР</th><th>Джерело</th><th>Зайшла</th><th>Нагадування</th><th>🎁</th><th>Покупки</th><th>Знижка</th></tr>{cust_rows}</table>", wide=True)}
{det("🎟 Останні видані купони", f"<table><tr><th>Код</th><th>Кому</th><th>До</th><th></th></tr>{coup_list or '<tr><td>поки нема</td></tr>'}</table>")}
{det("⚙️ Стадія ← товар", f"<table>{cfg_stage}</table>")}
{det("⚙️ Подарунки за стадією", f"<table>{cfg_gifts}</table>")}
{det("⚙️ Автонагадування", f"<table><tr><th>Стадія</th><th>Коли</th><th>Текст</th><th>Куди</th></tr>{cfg_life}</table><p style=color:var(--ink3);font-size:12px>Плюс службові: нагадування про купон за 5 днів до кінця. Тексти правляться у rules.py. Демо: /demo стадія в боті.</p>")}
{det("⚙️ Усі тексти повідомлень", f"<table>{cfg_texts}</table>")}
</div></html>"""

# ---------- сторож сайту ----------
# Живе в боті, а не на самому сайті: сервіс, який впав, про себе не напише.
# Перевіряє не «чи відповідає сервер», а чи працює те, що приносить гроші:
# сторінка каталогу, чекаут, пошук міст і відділень Нової Пошти, склад.
WATCH = [
    ("Головна",            "https://znanamama.com.ua/",                                     lambda t: "ZNANA" in t or "znana" in t.lower()),
    ("Каталог",            "https://znanamama.com.ua/khalaty",                              lambda t: "грн" in t),
    ("Чекаут",             "https://znanamama.com.ua/checkout",                             lambda t: "Лишився один крок" in t),
    ("Пошук міст НП",      "https://znanamama.com.ua/api/np/cities?q=%D0%9A%D0%B8%D1%97%D0%B2", lambda t: '"ref"' in t),
    ("Відділення НП",      "https://znanamama.com.ua/api/np/warehouses?cityRef=8d5a980d-391c-11dd-90d9-001a92567626", lambda t: '"ref"' in t),
    # дзеркало довідника НП — головна дорога чекауту; якщо лежить воно,
    # клієнтка ще поїде через сайт, але знати про це треба одразу
    ("Дзеркало міст НП",   "https://znana-stock.memoram.com.ua/api/np/cities?q=%D0%9A%D0%B8%D1%97%D0%B2", lambda t: '"ref"' in t),
    ("Дзеркало відділень", "https://znana-stock.memoram.com.ua/api/np/warehouses?cityRef=e718a680-4b33-11e4-ab6d-005056801329", lambda t: '"ref"' in t),
    ("Свіжість довідника", "https://znana-stock.memoram.com.ua/api/np/status",                  lambda t: np_fresh(t)),
    ("Склад (фід)",        "https://znana-stock.memoram.com.ua/export/rozetka.xml",            lambda t: "<offer" in t),
    ("Підрахунок кошика",  "https://znana-stock.memoram.com.ua/api/health",                    lambda t: '"ok":true' in t.replace(" ", "")),
    # Render вбиває інстанс за перевищення памʼяті, і чекаут на секунди зникає.
    # Хочемо знати ДО того: 400 МБ — це вже близько до межі найменшого плану.
    ("Памʼять складу",     "https://znana-stock.memoram.com.ua/api/health",                    lambda t: mem_ok(t)),
    # сторінка може відкритись, а скрипти не завантажитись — тоді нічого не
    # натискається, хоча «сайт працює». Тягнемо перший чанк із самої сторінки.
    ("Скрипти сайту",      "https://znanamama.com.ua/checkout",                             lambda t: chunk_ok(t)),
]

def mem_ok(body, limit=400):
    try:
        mb = int(json.loads(body).get("memMb") or 0)
    except Exception:
        return True            # поле зʼявилось не скрізь — не кричимо даремно
    return mb < limit

def np_fresh(body):
    """Копія довідника оновлюється раз на добу. Порожня або старша за три дні —
    привід подивитись: нові відділення НП у нас просто не з'являються."""
    try:
        d = json.loads(body)
        if int(d.get("settlements") or 0) < 20000 or int(d.get("warehouses") or 0) < 20000: return False
        last = d.get("last")
        if not last: return True          # ще жодного планового оновлення — не кричимо
        age = time.time() - time.mktime(time.strptime(last[:19], "%Y-%m-%dT%H:%M:%S"))
        return age < 3 * 86400
    except Exception:
        return False

def chunk_ok(html):
    m = re.search(r'/_next/static/[^"\']+?\.js', html)
    if not m: return False
    try:
        # без свого User-Agent Cloudflare відповідає 403 — тоді сторож кричав би
        # про поламаний сайт, який насправді працює
        req = urllib.request.Request("https://znanamama.com.ua" + m.group(0), headers={"User-Agent": "znana-watchdog"})
        return urllib.request.urlopen(req, timeout=20).status == 200
    except Exception:
        return False

def watch_check(name, url, ok):
    try:
        body = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "znana-watchdog"}),
                                      timeout=25).read().decode("utf-8", "ignore")
        return (bool(ok(body)), "сторінка відкрилась, але вміст не той")
    except urllib.error.HTTPError as e:
        return (False, f"HTTP {e.code}")
    except Exception as e:
        return (False, str(e)[:60])

# Шлях до грошей: тут провал одразу коштує замовлення, тож кричимо з першого
# разу. Решта може раз ікнути через мережу — для них лишаємо два поспіль.
MONEY = {"Чекаут", "Пошук міст НП", "Відділення НП", "Дзеркало міст НП", "Дзеркало відділень", "Скрипти сайту"}

# Стан сторожа видно через /watch?key= — інакше «сторож не алертив» і
# «сторожа немає» виглядають однаково.
WATCH_STATE = {"started": 0, "last_run": 0, "runs": 0, "checks": {}, "log": []}

def watchdog():
    """Шлях до грошей — тривога з першого провалу, решта — з другого.
    Про відновлення теж пишемо: інакше не зрозуміло, чи воно само минулось."""
    WATCH_STATE["started"] = time.time()
    while True:
        for name, url, ok in WATCH:
            good, why = watch_check(name, url, ok)
            st = WATCH_STATE["checks"].setdefault(name, {"fails": 0, "told": False, "good": None, "at": 0, "why": "", "down_since": 0, "fail_count": 0})
            st["good"], st["at"] = good, time.time()
            if good:
                if st["told"]:
                    mins = int((time.time() - (st["down_since"] or time.time())) / 60)
                    for a in ADMINS:
                        try: send(a, f"🟢 <b>Znana: {name}</b> знову працює (лежало ~{mins} хв)")
                        except Exception: pass
                st["fails"], st["told"], st["down_since"], st["why"] = 0, False, 0, ""
                continue
            st["fails"] += 1
            st["fail_count"] += 1
            st["why"] = why
            if not st["down_since"]: st["down_since"] = time.time()
            WATCH_STATE["log"] = (WATCH_STATE["log"] + [(time.time(), name, why)])[-100:]
            if st["fails"] >= (1 if name in MONEY else 2) and not st["told"]:
                st["told"] = True
                for a in ADMINS:
                    try: send(a, f"🔴 <b>Znana: {name}</b> не працює\n{why}\n{url}")
                    except Exception: pass
        WATCH_STATE["last_run"], WATCH_STATE["runs"] = time.time(), WATCH_STATE["runs"] + 1
        time.sleep(120)

if __name__ == "__main__":
    print(f"сторож: адмінів для тривог — {len(ADMINS)}" + ("  ⚠️ ADMIN_IDS порожній, алерти нікуди не підуть" if not ADMINS else ""))
    threading.Thread(target=watchdog, daemon=True).start()
    threading.Thread(target=poll, daemon=True).start()
    if OLD_TOKEN: threading.Thread(target=poll_old, daemon=True).start()
    threading.Thread(target=cron, daemon=True).start()
    # ThreadingHTTPServer: один повільний запит/розсилка не блокує /health → Render не кидає 502
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", 8080))), Hook).serve_forever()
