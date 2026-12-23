import os, time
os.environ.update(DB=":memory:", BOT_TOKEN="x", PAY_NAME="ФОП Тест", PAY_IBAN="UA21 3223 1300 0002 6007 2335 6600 1", PAY_CODE="1234567890", PAY_LIVE="1")
import base64, bot
from emails import nbu_link, pay_split, iban_ok

sent = []
bot.send_email = lambda to, subj, html: sent.append((to, subj, html))
bot.sd_order = lambda oid: None
META = {"meta": {"fields": {"payment_method": {"options": [
    {"value": 92, "text": "Накладним платежем"}, {"value": 13, "text": "Рахунок ФОП"},
    {"value": 185, "text": "Оплата по реквізитах банку"}, {"value": 144, "text": "Оплата Частинами (Приватбанк) до 6 платежів"}]}}}}

def hook(oid, pm, **kw):
    o = {"id": oid, "statusId": 1, "sajt": 94, "payment_method": pm, "paymentAmount": 2497.05,
         "orderTime": time.strftime("%Y-%m-%d %H:%M:%S"), "products": [{"text": "Сукня <M>", "price": 2497.05, "amount": 1}],
         "contacts": [{"fName": "Оля", "email": ["a@gmail.com"]}], **kw}
    n = len(sent); bot.pay_mail(o, META); time.sleep(0.05)
    return sent[n:]

# IBAN → вся сума з копійками
(to, subj, html), = hook(1, 185)
assert "2 497,05 грн" in subj and "Реквізити" in subj and "UA213223130000026007233566001" in html
assert "Сукня &lt;M&gt;" in html and "%ESD%" not in html
# повторний вебхук того самого замовлення → нічого
assert hook(1, 185) == []
assert len(hook(13, 13)) == 1
# наложка й порожній спосіб → передплата 200, решта при отриманні
for oid, pm in ((2, 92), (3, None)):
    (to, subj, html), = hook(oid, pm)
    assert "Передплата 200 грн" in subj and "2 297,05 грн" in html
# не шлемо: частинами, інший магазин, не новий статус, старе, вже оплачене, без пошти, невідомий спосіб
assert hook(4, 144) == [] and hook(5, 13, sajt=22) == [] and hook(6, 13, statusId=3) == []
assert hook(7, 13, orderTime="2026-01-01 10:00:00") == [] and hook(8, 13, payedAmount=2497.05) == []
assert hook(9, 13, contacts=[{"fName": "Оля"}]) == [] and hook(10, 777) == []
# вимкнено або IBAN з опискою → нічого
os.environ["PAY_LIVE"] = "0"; assert hook(11, 13) == []; os.environ["PAY_LIVE"] = "1"
os.environ["PAY_IBAN"] = "UA213223130000026007233566002"; assert hook(12, 13) == []
assert iban_ok("UA213223130000026007233566001") and not iban_ok("")
assert pay_split(True, 150) == (150, 0) and pay_split(False, 150) == (150, 0)
# посилання НБУ
raw = nbu_link({"name": "ФОП Тест", "iban": "UA1", "code": "1"}, 200, "Передплата").rsplit("/", 1)[1]
assert base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode() == "BCD\n002\n1\nUCT\n\nФОП Тест\nUA1\nUAH200.00\n1\n\n\nПередплата\n"
print("pay mail OK")
