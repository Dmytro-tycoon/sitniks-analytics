"""Дотиск «замовкла посеред розмови» (Instagram skin.one.ua) — A/B-тест.

Погоджено з власником 08.12.2026 (аналіз 28.11–06.12: 172 таких чати за 9 днів, нагадали лише 19%):
- кандидат = новий IG-чат (≤7 днів), клієнтка ВЕЛА розмову (писала щось, крім кнопки реклами, після
  першої відповіді), останнє слово за нами, тиша ≥20 год, вікно Instagram ще відкрите;
- не пишемо: є замовлення; клієнтка сказала «подумаю / пізніше / ні / дорого»; менеджерка вже нагадала;
  крок оплати / даних на відправку / «чекати 3–5 днів» (менеджерки ведуть самі); анкета з питаннями
  про шкіру (власник 08.12 змінює шаблон на одне питання і міряє окремо); чат уже в дотиску «ціна»;
- текст за кроком, на якому зупинилась (затверджено 08.12, TEXT_*), одне повідомлення на чат назавжди;
- група A — пишемо, група B — контроль (нічого); паузи 20–60 с; звіт кожного проходу — у «Чернетки».

Режими (env SILENT_MID_MODE): off | shadow (за замовчуванням — нічого не надсилає, лише журнал і звіт) | live.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

import pytz

from src.followup.after_delivery import KYIV, WINDOW_H, _is_client, _ts, notify_text

IG_OWNER = "skin.one.ua"
CHAT_AGE_DAYS = 7
MIN_SILENCE_H = 20
WINDOW_SAFETY_H = 2
REMINDER_GAP_H = 3        # повідомлення менеджерки через 3+ год після її відповіді = вже нагадала
SEND_HOURS = (10, 20)     # [з, до) за Києвом
MAX_SENDS_PER_RUN = 40

TEXT_TRY = ("{hello}! 🌸\nПідкажіть, будь ласка, чи вдалося вам визначитися? 😊 "
            "Якщо є сумніви, із задоволенням допоможу обрати, з чого краще почати 🤍")
TEXT_VOLUME = ("{hello}! ✨\nПідкажіть, будь ласка, чи актуальне ще для вас питання щодо {product}? 😊 "
               "Для першого знайомства раджу {volume} за {price} грн: цього вистачить, щоб оцінити результат 🌷")
TEXT_SINGLE = ("{hello}! ✨\nПідкажіть, будь ласка, чи актуальне ще для вас питання щодо {product}? 😊 "
               "Із задоволенням оформлю його для вас або підберу схожий засіб, якщо хочеться інший варіант 🌷")
# власник 09.12: догляд ще НЕ підібрали (цін не надсилали) — питання з нового шаблону менеджерок
TEXT_NEED_INFO = ("{hello}! 🤍\nЗорієнтуйте, будь ласка, які основні проблеми вас турбують? 😊 "
                  "Так я зможу підібрати для вас найкращий догляд 🌷")
PRICE_SENT = re.compile(r"\d[\d\s.,]*\s*(грн|₴)", re.I)
# власник 09.12: менеджерка поставила питання, клієнтка не відповіла — м'яко нагадати про нього
TEXT_QUESTION = ("{hello}! 🤍\nПідкажіть, будь ласка, коли вам буде зручно, відповідь на моє попереднє питання 😊 "
                 "Так я зможу підібрати для вас найкращий варіант 🌷")
# власник 10.12 (розбір 06–07.12): повторюємо саме питання менеджерки, а не «попереднє питання»
TEXT_QUESTION_Q = "{hello}! 🤍\nПідкажіть, будь ласка, {q} 😊 Так я зможу підібрати для вас найкращий варіант 🌷"
TEXT_QUESTION_ITEM = "{hello}! 🤍\nПідкажіть, будь ласка, {q} 😊 Ваше замовлення: {item} — {price} грн 🌷"
# власник 10.12: менеджерка запропонувала порахувати («Порахувати вам?»)
TEXT_CALC = ("{hello}! ✨\nПідкажіть, будь ласка, порахувати для вас вартість? 😊 "
             "Із задоволенням підготую все до відправки 🌷")
CALC_Q = re.compile(r"порахувати|порахую|рахуємо", re.I)
# власник 10.12: менеджерка надіслала набір (3+ картки) — весь набір у міні-форматі із сумою
TEXT_SET = ("{hello}! ✨\nДля першого знайомства можна взяти весь набір у міні-форматі: {items} — разом {total} грн{vs} 💛 "
            "Порахувати для вас? 😊")
KIND = re.compile(r"молочк\w*|крем[-‑]гель|гель|тонер|міст|крем|сироватк\w*|ампул\w*|флюїд|маск\w*|пілінг|олі\w*|есенці\w*|бальзам|пінк\w*|емульсі\w*", re.I)
_KIND_NOM = {"молочк": "молочко", "сироватк": "сироватка", "ампул": "ампула", "маск": "маска", "олі": "олія", "есенці": "есенція",
             "пінк": "пінка", "емульсі": "емульсія"}
SET_PRICE = re.compile(r"набор\w*\W{0,4}(\d[\d\s]*\d)\s*грн", re.I)
# власник 09.12: клієнтка вже обрала, менеджерка спитала «Рахуємо? / Порахувати вам?»
TEXT_ORDER = ("{hello}! ✨\nПідкажіть, будь ласка, чи оформлюємо для вас замовлення? 😊 "
              "Із задоволенням порахую суму й підготую все до відправки 🌷")
# власник 10.12 (розбір 4 чатів): клієнтка вже сказала «так» / обрала об'єм, але не оформила
TEXT_AGREED = ("{hello}! ✨\nПідкажіть, будь ласка, оформлюємо для вас {item} за {price} грн? 😊 "
               "Для відправки знадобляться ПІБ, телефон і відділення НП 🌷")
# власник 10.12: пообіцяла оплатити й не оплатила — нагадує бот (варіант А), без «будь ласка»
TEXT_PAY = ("{hello}! 🌸\nНагадую про ваше замовлення: {item} — {price} грн 😊 "
            "Надіслати вам реквізити для оплати? 🤍")
TEXT_PAY_PLAIN = "{hello}! 🌸\nНагадую про ваше замовлення 😊 Надіслати вам реквізити для оплати? 🤍"
# власник 10.12: менеджерка надіслала дві картки — найменший об'єм кожного засобу
TEXT_TWO = ("{hello}! ✨\nДля першого знайомства раджу почати з менших об'ємів: {a} {va} за {pa} грн "
            "і {b} {vb} за {pb} грн 🌷 Оформити для вас обидва чи почнемо з одного? 😊")
TEXT_CONSULT = ("{hello}! 🌿\nПідкажіть, будь ласка, чи залишились у вас ще питання? 😊 "
                "Із задоволенням відповім і допоможу обрати 💛")
# власник 14.12 (розбір 10–14.12): менеджерка сказала «немає в наявності» — пропонуємо інший об'єм / аналог
TEXT_OOS = ("{hello}! 🌿\nПідкажіть, будь ласка, чи розглянете інший об'єм або схожий засіб? 😊 "
            "Із задоволенням підберу варіант, який є в наявності 🌷")
OOS = re.compile(r"нема[єе]?\s+в\s+наявност|на\s*жаль,?\s+нема|нажаль,?\s+нема|закінчи(вся|лась|лись)|відсутн\w*\s+в\s+наявн"
                 r"|нема\w*\s+(такого|такої|цієї|цього)\b|\b(такого|такої|цієї|цього)\s+(\w+\s+)?нема|не\s+можу\s+запропонувати|\bне\s+маємо\b", re.I)
# власник 14.12: клієнтка вже погодилась на обидва засоби — конкретна пропозиція із сумою
TEXT_TWO_AGREED = ("{hello}! ✨\nПідкажіть, будь ласка, оформлюємо для вас {a} {va} ({pa} грн) і {b} {vb} ({pb} грн) — "
                   "разом {total} грн? 😊 Для відправки знадобляться ПІБ, телефон і відділення НП 🌷")
BOTH = re.compile(r"обо[єї]|обидв|обидві|\bвсі\b|\bусі\b|\bвсе\b|комплекс", re.I)
MGR_CLOSE = re.compile(r"звертайтес|^\s*пишіть\W*$|пишіть,?\s+(якщо|як|коли|за\s+потреби)", re.I)   # «Звертайтеся за потреби» — менеджерка ввічливо завершила
# власник 11.12: клієнтка пообіцяла надіслати фото шкіри й не надіслала — нагадуємо саме про фото
TEXT_PHOTO = ("{hello}! 🌿\nНагадую про фото шкіри без макіяжу — коли вам буде зручно 🤍 "
              "Так я зможу точно підібрати для вас догляд 🌷")
PHOTO_PROMISE = re.compile(r"сфотограф|(надішлю|скину|відправлю|зроблю)\s+фото|фото\s+(надішлю|скину|відправлю|зроблю|пізніше|ввечері|завтра)", re.I)
# 14.12: відповідь на прохання менеджерки про фото — «завтра / зранку / немає світла / вдома»
PHOTO_ASK = re.compile(r"надішліть[^.?!]{0,30}фото|фото\s+(шкір|обличч|без\s+макіяж)|потрібн\w*\s+(\w+\s+)?фото|зробіть\s+фото", re.I)
PHOTO_LATER = re.compile(r"завтра|зранку|ввечері|пізніше|вдома|світла|сфотограф|надішлю|скину|зроблю|не\s+вийшло", re.I)
# власник 10.12: на питання вже відповіли — ближче до покупки
TEXT_CONSULT_P = ("{hello}! 🌿\nПідкажіть, будь ласка, чи бажаєте спробувати {product}? 😊 "
                  "Якщо залишились питання — із задоволенням відповім 🌷")

QUICK = re.compile(r"^(хочу догляд|яка вартість|скільки коштує|ціна|хочу дізнатись більше|детальніше|"
                   r"хочу знижку|розкажіть більше)\W*$", re.I)
PRICE_ONLY = re.compile(r"^(а\s+)?(яка\s+)?(ціна|цена|вартість|стоимость|скільки\s+коштує|сколько\s+стоит|прайс)\b[^?]{0,25}\??\s*$", re.I)
NO = re.compile(r"подума|^\s*думаю\W*$|поміркую|\bзачекаю|\bпочекаю|\bне\s+треба|\bне\s+потрібн|\bні,? дякую|^\s*(ні|нет)\b|^\s*дякую\W*$|дякую за (інформацію|відповідь|консультац)"
                r"|дорого|\bне\s+цікав|пізніше|через (тиждень|місяць|кілька)|наступного (разу|місяця)|\bпоки (що )?(ні|не)\b"
                r"|\bне\s+визначил|відпишу|вам\s+напишу|напишу\s+(як|коли)|\bпоки\W+(що\W+)?(ні|не)\b|позже|^\s*(спасибо|благодарю)(\s+большое)?\W*$"
                r"|сначала попробую|спочатку спробую|уточн\w*\s+(у|в|с)\s+(\w+\s+)?(косметолог|лікар|врач|дерматолог)|(по|про)консульту\w*\s+(з|с|у)\s+(\w+\s+)?(косметолог|лікар|врач|дерматолог)"
                r"|почитаю|обдумаю|хочу\s+(почитати|поситати|ознайом)|дайте\s+(\w+\s+)?час|ознайомлю\w*|ознакомлюсь|шука\w+\s+(саме\s+)?(цей|цю|це|той|такий)\b|придивлю|відмов|\bне\s+буду\b|зарплат|порадитись|напишу (вам|пізніше|сама)|\bне\s+зараз|\bне\s+на\s+часі"
                r"|^\s*(зрозуміл\w*|добре|ок|гаразд)\W*дякую\W*$|^\s*(зрозуміл\w*|добре|ок|гаразд)\W+дякую\W+гарного|^\s*поки\W*(що\W*)?дякую|дякую\W+гарного\s+(дня|вечора)|дякую,? але|\bце\s+не\s+те\b|коли буде\s+(якась\s+)?акці", re.I)
# 14.12 (симуляція 20–27.11): уже замовила / йде замовляти на сайті
SITE = re.compile(r"(замовлення|замовила|замовлю|оформила|оформлю|заказала|заказ)\W+(\w+\W+)?(на|через)\s+(вашому\s+|ваш\s+)?сайт|перехожу\s+на\s+(ваш\s+)?сайт|на\s+сайті\s+(вже\s+)?(замовил|оформил)", re.I)
# 14.12: переписка з брендом / постачальником (співпраця), а не з клієнткою
B2B = re.compile(r"власниця\s+магазину|до\s+нашого\s+асортименту|співпрац|наш\s+менеджер\s+зв.яжеться|передали\s+ваш\s+контакт", re.I)
# 14.12: менеджерка запропонувала повідомити про надходження — далі веде вона
NOTIFY = re.compile(r"повідомити\s+(\w+\s+)?про\s+(наявн|надходж)|повідомлю\s+(\w+\s+)?(коли|про)", re.I)
GREET = re.compile(r"^\s*(добр\w*\s+(день|дня|вечір|вечора|ранок|ранку)|вітаю|привіт|здравствуйте|добрый\s+\w+)\W*$", re.I)
ANKETA = re.compile(r"тип\s+шкіри|уточнюючих\s+питан|що\s+(вас\s+)?турбує|проблеми\s+вас\s+турбують|підібрати\s+догляд", re.I)
ASK_IMP = re.compile(r"^\s*(скажіть|підкажіть|напишіть|уточніть|зорієнтуйте)\b|\.\s*(скажіть|підкажіть|напишіть|уточніть)\b", re.I)
SMALLER = re.compile(r"менш\w*|інш\w*\s+(варіант|об.?єм)|пробн", re.I)
AVAIL = re.compile(r"(доступн\w*|найменш\w*|наразі\s+є|є\s+(лише|тільки|в\s+об.?ємі|у\s+форматі)|\bє\s+\d)", re.I)
NO_VOL = re.compile(r"(\d+)\s*(мл|г)\.?\s+(\w+\s+){0,2}нема|нема\w*\s+(\w+\s+){0,2}(\d+)\s*(мл|г)", re.I)
NO_LOOKBACK_H = 6   # відмову шукаємо в усіх повідомленнях клієнтки за 6 год до її останнього (власник 09.12)
DONE = re.compile(r"оформили замовлення|замовлення оформлен|очікуйте на повідомлення про відправку|оплату отримал", re.I)
PRICE_FU = re.compile(r"Хочете, підкажу, чи підійде")
PAY_Q = re.compile(r"оплат|передоплат|передплат|накладн", re.I)                 # питання менеджерки про оплату
PROMISE = re.compile(r"оплач|оплат|переведу|перекажу|скину", re.I)     # «завтра оплачу» / «зроблю оплату»
REQS = re.compile(r"IBAN|\bUA\d{10}|реквізити\s*:|privat24\.ua/payments", re.I)  # реквізити / посилання вже надіслані
# допродаж до оформлення — не точка зупинки (власник 10.12)
UPSELL = re.compile(r"повн\w*\s+догляд|підібрати\s+(ще\s+)?(гель|тонер|крем|сироватк|догляд)|"
                    r"додати\s+до\s+(замовлення|нього|неї)|в\s+комплексі|для\s+кращого\s+результату", re.I)
AGREE = re.compile(r"^\s*(так|да|ага|бажаю|беру|давайте|хочу|оформ|можна|підходить|згодна)|"
                   r"\b\d+\s*(мл|ml)\b|один\s+флакон", re.I)
VOL = re.compile(r"(\d+(?:[.,]\d+)?)\s*(мл|ml|г)\b", re.I)

# крок за ОСТАННІМ питанням менеджерки (порядок важливий)
STOPS = [
    ("payment", r"privat24|пол[іе]\s+суми|реквізит|IBAN|\bUA\d{10}|скрін|оплат|переказ|накладен|передоплат|передплат"),
    ("delivery", r"ПІБ|відділенн|нова пошта|адрес|дані для відправ|номер телефону"),
    ("wait", r"3-5|3–5|під замовлення|від виробника"),
    ("order", r"рахуємо|порахувати(\s+(вам|для вас))?\s*\?|оформлюємо|оформляємо|оформити\s+(вам|для вас)"),
    ("volume", r"об['’ʼ]?єм|мініатюр|розпив|скільки мл|який варіант"),
    ("try", r"бажаєте|спробу|оформ|замовля|берете|беремо|почнемо з|що скажете"),
    ("anketa", r"питан|тип шкіри|вік\??|фото|анкет|розкажіть|опишіть|використову|турбує|розраховуєте"),
]
STOPS = [(n, re.compile(p, re.I)) for n, p in STOPS]
SKIP_STOPS = {"payment": "крок оплати — веде менеджерка", "delivery": "дані на відправку — веде менеджерка",
              "wait": "«чекати 3–5 днів» — веде менеджерка", "anketa": "анкета — окремий тест шаблону"}
STOP_UA = {"try": "«бажаєте спробувати?»", "volume": "вибір об'єму", "consult": "консультація",
           "need_info": "догляд ще не підібрали", "question": "питання менеджерки без відповіді",
           "order": "«рахуємо?» — обрала", "agreed": "погодилась, але не оформила",
           "pay_promised": "обіцяла оплатити", "photo": "обіцяла фото шкіри",
           "oos": "немає в наявності"}

# у пам'яті процесу: чати, які не зміняться без нового повідомлення (не перечитуємо кожен прохід)
_STATIC_REASONS = {"немає розмови", "лише кнопка реклами — не розмова", "останнє слово за клієнткою",
                   "лише питала ціну — не розмова"}
_seen: dict = {}   # chat_id → lastMessageCreatedAt

VOL_PRICE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(мл|ml|г)\.?[\s\-–—:=💰]*(\d[\d\s]*?)\s*(?:грн|₴)", re.I)


def mode() -> str:
    m = (os.getenv("SILENT_MID_MODE") or "shadow").strip().lower()
    return m if m in ("off", "shadow", "live") else "shadow"


CONTROL_SHARE = 0.20   # власник 14.12: контроль 20% (було 50%); кожен чат вирішується раз — старі записи не змінюються


def group_of(chat_id: str) -> str:
    h = int(hashlib.sha1(("sm:" + chat_id).encode()).hexdigest(), 16) % 100
    return "B" if h < CONTROL_SHARE * 100 else "A"


def stop_of(text: str) -> str:
    for n, p in STOPS:
        if p.search(text or ""):
            return n
    return "consult"


def smallest_offer(texts: list) -> Optional[tuple]:
    """Найменший об'єм із цін менеджерки: ('10 мл', '463'); None, якщо об'єм лише один (немає з чого обирати)."""
    best, vols = None, set()
    for t in texts:
        for v, unit, price in VOL_PRICE.findall(t or ""):
            vol = float(v.replace(",", "."))
            vols.add(vol)
            if best is None or vol < best[0]:
                best = (vol, f"{v} {unit.lower().replace('ml', 'мл')}", re.sub(r"\s", "", price))
    return (best[1], best[2]) if best and len(vols) > 1 else None


def _unit(u: str) -> str:
    return u.lower().replace("ml", "мл")


def smallest_any(text: str) -> Optional[tuple]:
    """Найменший об'єм у картці (навіть якщо об'єм один): ('10 мл', '375')."""
    best = None
    for v, unit, price in VOL_PRICE.findall(text or ""):
        vol = float(v.replace(",", "."))
        if best is None or vol < best[0]:
            best = (vol, f"{v} {_unit(unit)}", re.sub(r"\s", "", price))
    return (best[1], best[2]) if best else None


def _is_q(t: str) -> bool:
    """Питання менеджерки — коротке повідомлення з «?» (не картка засобу з «Кому підійде?»)."""
    return "?" in (t or "") and len(t) < 250 and not VOL_PRICE.search(t)


def kind_of(card: str) -> Optional[str]:
    """Тип засобу з картки (перше слово-тип у перших 160 символах): «гель», «тонер», «крем», «сироватка»…"""
    m = KIND.search((card or "")[:160])
    if not m:
        return None
    k = m.group(0).lower()
    for stem, nom in _KIND_NOM.items():
        if k.startswith(stem):
            return nom
    return "тонер" if k == "міст" else k


EYE = re.compile(r"для\s+(шкіри\s+)?(навколо\s+)?очей|навколо\s+очей|\beye\b|повік", re.I)
SPF = re.compile(r"SPF\s*(\d+\+?)?", re.I)
ADJ = re.compile(r"^[а-яґєіїʼ'-]+(ий|ій|а|е|і)$", re.I)


def name_of(card: str, k: str, plain: bool = True) -> str:
    """Назва засобу для набору: «крем для очей», «крем SPF 50+»; plain=False — ще й прикметник
    з назви («заспокійливий крем»), щоб розрізнити однакові типи."""
    head = (card or "")[:160]
    if EYE.search(head) and k in ("крем", "сироватка", "гель", "маска", "крем-гель"):
        return f"{k} для очей"
    m = SPF.search(head)
    if m and k in ("крем", "флюїд", "емульсія", "крем-гель"):
        return f"{k} SPF {m.group(1)}" if m.group(1) else f"{k} SPF"
    if not plain:
        words = re.findall(r"[А-Яа-яҐґЄєІіЇїʼ'-]+", head.split("\n")[0])
        for w in words:
            if w.lower().startswith(k[:4]):
                break
            if ADJ.match(w) and len(w) > 4:
                return f"{w.lower()} {k}"
    return k


def set_offer(cards: list, manager_texts: list) -> Optional[tuple]:
    """3+ картки → ('гель 50 мл, тонер 50 мл і крем 15 мл', '2361', '4745' | None)."""
    big = [c for c in cards if len(c) >= 80]
    if len(big) < 3:
        return None
    items, total, parts = [], 0, []
    for c in big:
        k, sm_ = kind_of(c), smallest_any(c)
        if not k or not sm_:
            return None
        parts.append((c, k, sm_))
        total += int(sm_[1])
    names = [name_of(c, k) for c, k, _ in parts]
    kinds = [k for _, k, _ in parts]   # кілька кремів — безіменному додаємо прикметник («заспокійливий крем»)
    names = [name_of(c, k, plain=False) if n == k and kinds.count(k) > 1 else n for (c, k, _), n in zip(parts, names)]
    items = [f"{n} {sm_[0]}" for n, (_, _, sm_) in zip(names, parts)]
    full = None
    for t in reversed(manager_texts):
        m = SET_PRICE.search(t or "")
        if m:
            full = re.sub(r"\s", "", m.group(1))
            break
    names = ", ".join(items[:-1]) + " і " + items[-1]
    return names, str(total), (full if full and int(full) > total else None)


def block_offer(cards: list, manager_texts: list) -> Optional[tuple]:
    """Найменший об'єм: картка + окремі короткі повідомлення з цінами («Є також 15 мл - 725 грн»)."""
    if cards and len([c for c in cards if len(c) >= 80]) <= 1:
        o = smallest_offer(cards)
        if o:
            return o
    return smallest_offer([last_priced(manager_texts)])


def fix_volume(offer: Optional[tuple], block_texts: list, price_texts: list) -> Optional[tuple]:
    """14.12: менеджерка написала «10 мл немає» / «доступні 15 та 50» / «найменший об'єм 15 мл» — беремо найменший
    доступний об'єм із ціною з карток; немає ціни — без конкретної пропозиції (None)."""
    banned, allowed = set(), set()
    for t in block_texts:
        if not t or len(t) >= 250:
            continue
        for m in NO_VOL.finditer(t):
            banned.add(float(m.group(1) or m.group(6)))
        a = AVAIL.search(t)
        if a:
            tail = t[a.start():]
            for n, nxt in re.findall(r"\b(\d{1,3}(?:[.,]\d)?)\b\s*(грн|₴)?", tail):
                if not nxt:
                    allowed.add(float(n.replace(",", ".")))
    if not banned and not allowed:
        return offer
    if offer:
        v = float(re.match(r"[\d.,]+", offer[0]).group(0).replace(",", "."))
        if v not in banned and (not allowed or v in allowed):
            return offer
    prices = {}
    for t in price_texts:
        for v, u, p in VOL_PRICE.findall(t or ""):
            prices.setdefault(float(v.replace(",", ".")), (f"{v} {_unit(u)}", re.sub(r"\s", "", p)))
    ok = sorted(v for v in prices if v not in banned and (not allowed or v in allowed))
    return prices[ok[0]] if ok else None


def last_priced(texts: list) -> str:
    return next((t for t in reversed(texts) if VOL_PRICE.search(t or "")), "")


def chosen_offer(vol_sources: list, price_texts: list) -> Optional[tuple]:
    """Обраний об'єм і його ціна: об'єм — з першого джерела, де він є; ціна — з найсвіжішої картки з цим об'ємом.
    Без явного об'єму — лише якщо в останній картці об'єм один."""
    vol = None
    for t in vol_sources:
        m = VOL.search(t or "")
        if m:
            vol = float(m.group(1).replace(",", "."))
            break
    for t in reversed(price_texts):
        found = VOL_PRICE.findall(t or "")
        if not found:
            continue
        if vol is None:
            if len({float(v.replace(",", ".")) for v, _, _ in found}) == 1:
                v, u, p = found[0]
                return f"{v} {_unit(u)}", re.sub(r"\s", "", p)
            return None
        for v, u, p in found:
            if float(v.replace(",", ".")) == vol:
                return f"{v} {_unit(u)}", re.sub(r"\s", "", p)
    return None


def hello(now: datetime) -> str:
    return "Доброго вечора" if now.astimezone(KYIV).hour >= 18 else "Доброго дня"


def render(stop: str, now: datetime, product: Optional[str] = None, offer: Optional[tuple] = None,
           chosen: Optional[tuple] = None, two: Optional[list] = None, q: Optional[str] = None,
           calc: bool = False, kit: Optional[tuple] = None, both: bool = False) -> tuple:
    """→ (текст, фактичний варіант). Без назви засобу — загальні тексти.
    two = [(назва, об'єм, ціна), (назва, об'єм, ціна)] — дві картки в чаті."""
    h = hello(now)
    if stop == "photo":
        return TEXT_PHOTO.format(hello=h), "photo"
    if stop == "oos":
        return TEXT_OOS.format(hello=h), "oos"
    if stop == "pay_promised":
        if product and chosen:
            return TEXT_PAY.format(hello=h, item=f"{product} {chosen[0]}", price=chosen[1]), "pay"
        return TEXT_PAY_PLAIN.format(hello=h), "pay_plain"
    if stop == "agreed":
        if product and chosen:
            return TEXT_AGREED.format(hello=h, item=f"{product} {chosen[0]}", price=chosen[1]), "agreed"
        return TEXT_ORDER.format(hello=h), "order"
    if stop in ("volume", "try") and kit:
        n = lambda x: f"{int(x):,}".replace(",", " ")   # 2 361
        vs = f" замість {n(kit[2])}" if kit[2] else ""
        return TEXT_SET.format(hello=h, items=kit[0], total=n(kit[1]), vs=vs), "set"
    if stop in ("volume", "try") and two and len(two) >= 2:
        (a, va, pa), (b, vb, pb) = two[:2]
        if both:
            total = f"{int(pa) + int(pb):,}".replace(",", " ")
            return TEXT_TWO_AGREED.format(hello=h, a=a, va=va, pa=pa, b=b, vb=vb, pb=pb, total=total), "two_agreed"
        return TEXT_TWO.format(hello=h, a=a, va=va, pa=pa, b=b, vb=vb, pb=pb), "two"
    if stop == "order":
        if calc:
            return TEXT_CALC.format(hello=h), "calc"
        return TEXT_ORDER.format(hello=h), "order"
    if stop == "question":
        if q and product and chosen:
            return TEXT_QUESTION_ITEM.format(hello=h, q=q, item=f"{product} {chosen[0]}", price=chosen[1]), "question_item"
        if q:
            return TEXT_QUESTION_Q.format(hello=h, q=q), "question_q"
        return TEXT_QUESTION.format(hello=h), "question"
    if stop == "need_info":
        return TEXT_NEED_INFO.format(hello=h), "need_info"
    if stop in ("volume", "try") and product and offer:
        return TEXT_VOLUME.format(hello=h, product=product, volume=offer[0], price=offer[1]), "volume"
    if stop in ("volume", "try") and product:
        return TEXT_SINGLE.format(hello=h, product=product), "single"   # власник 08.12: один об'єм — варіант А
    if stop == "consult":
        if product:
            return TEXT_CONSULT_P.format(hello=h, product=product), "consult_p"
        return TEXT_CONSULT.format(hello=h), "consult"
    return TEXT_TRY.format(hello=h), "try"


@dataclass
class Verdict:
    ok: bool
    reason: str
    final: bool = False            # рішення остаточне (пишемо в журнал і більше не перевіряємо)
    stop: Optional[str] = None
    client_last: Optional[datetime] = None
    block_at: Optional[datetime] = None
    manager_texts: list = field(default_factory=list)
    last_client_text: str = ""
    product_texts: list = field(default_factory=list)   # для назви засобу (agreed / pay_promised — до допродажу)
    chosen: Optional[tuple] = None                      # (об'єм, ціна) для agreed / pay_promised
    cards: list = field(default_factory=list)           # картки з цінами в останньому блоці менеджерки
    set_ctx: list = field(default_factory=list)         # де шукати ціну набору: питання перед відповіддю клієнтки + блок
    question_ctx: list = field(default_factory=list)    # для «question»: останні повідомлення менеджерки
    calc: bool = False                                  # «Порахувати вам?»
    prev_cards: list = field(default_factory=list)      # картки останньої рекомендації ДО відповіді клієнтки (14.12)
    both: bool = False                                  # клієнтка сказала «обоє / всі» (14.12)
    recent_cards: list = field(default_factory=list)    # картки за ≤15 хв до її репліки (напр. «Добрий вечір» посеред карток)
    dialog: list = field(default_factory=list)          # останні репліки чату [(«К»/«М», текст)] — контекст (15.12)
    block_texts: list = field(default_factory=list)     # усі тексти останнього блоку менеджерки (14.12: доступні об'єми)


def classify(msgs: list, uid, has_order: bool, now: datetime) -> Verdict:
    msgs = sorted((m for m in msgs if (m.get("messageScope") or "standard") == "standard"
                   and m.get("createdAt") and not m.get("isDeleted")), key=lambda m: m["createdAt"])
    if has_order:
        return Verdict(False, "має замовлення", final=True)
    cl = [m for m in msgs if _is_client(m, uid)]
    first_out = next((m for m in msgs if not _is_client(m, uid)), None)
    if not cl or not first_out:
        return Verdict(False, "немає розмови")
    engaged = any(_ts(m["createdAt"]) > _ts(first_out["createdAt"])
                  and not QUICK.match((m.get("text") or "").strip()) for m in cl)
    if not engaged:
        return Verdict(False, "лише кнопка реклами — не розмова")
    # власник 10.12: лише питала ціну (хоч і кілька разів), на питання не відповідала — не розмова
    if all(PRICE_ONLY.match((m.get("text") or "").strip()) or QUICK.match((m.get("text") or "").strip())
           for m in cl if (m.get("text") or "").strip()):
        return Verdict(False, "лише питала ціну — не розмова")
    last_c = cl[-1]
    lc_at = _ts(last_c["createdAt"])
    block = [m for m in msgs if not _is_client(m, uid) and _ts(m["createdAt"]) > lc_at]
    if not block:
        return Verdict(False, "останнє слово за клієнткою")
    lc_text = (last_c.get("text") or "").strip()
    outs = [m for m in msgs if not _is_client(m, uid)]
    # крок оплати: менеджерка спитала про оплату, клієнтка пообіцяла («завтра оплачу») — нагадуємо (власник 10.12)
    pq = next((m for m in reversed(outs) if "?" in (m.get("text") or "") and PAY_Q.search(m.get("text") or "")), None)
    promise = None
    if pq:
        after = [m for m in cl if _ts(m["createdAt"]) > _ts(pq["createdAt"])]
        promise = next((m for m in after if PROMISE.search(m.get("text") or "")), None)
        if promise and any(m.get("attachments") or m.get("attachmentUrl") for m in after):
            return Verdict(False, "після питання про оплату клієнтка надіслала файл (квитанція?)", final=True)
        if promise and any(REQS.search(m.get("text") or "") for m in outs):
            return Verdict(False, "реквізити вже надіслані — веде менеджерка", final=True)
    prev = next((m for m in reversed(outs) if _ts(m["createdAt"]) < lc_at and (m.get("text") or "").strip()), None)
    prev_t = (prev.get("text") or "").strip() if prev else ""
    # фото: прохання менеджерки + обіцянка клієнтки («завтра / немає світла / вдома сфотографую») — 14.12
    before = [(m.get("text") or "") for m in outs if _ts(m["createdAt"]) < lc_at][-4:]
    photo_case = ((PHOTO_PROMISE.search(lc_text) or (any(PHOTO_ASK.search(t) for t in before) and PHOTO_LATER.search(lc_text)))
                  and any(PHOTO_ASK.search(m.get("text") or "") for m in outs)
                  and not any(m.get("attachments") not in (None, [], "[]") or m.get("attachmentUrl")
                              for m in cl if _ts(m["createdAt"]) >= lc_at))
    recent = [(m.get("text") or "") for m in cl if lc_at - _ts(m["createdAt"]) <= timedelta(hours=NO_LOOKBACK_H)
              and m is not promise]
    if QUICK.match(lc_text):
        recent = [lc_text]   # 14.12: знову натиснула «Хочу Догляд!» після «Спасибо» — інтерес повернувся
    if any(SITE.search(t) for t in recent):
        return Verdict(False, "клієнтка замовляє на сайті", final=True)
    if any(B2B.search(m.get("text") or "") for m in msgs):
        return Verdict(False, "переписка з брендом / партнером", final=True)
    if not photo_case and any(NO.search(t.strip()) for t in recent):
        return Verdict(False, "клієнтка: подумаю / пізніше / ні", final=True)
    b_at = _ts(block[0]["createdAt"])
    texts = [(m.get("text") or "").strip() for m in block]
    if any(PRICE_FU.search(t) for t in texts):
        return Verdict(False, "уже дотиск «ціна»", final=True)
    if any(_ts(m["createdAt"]) - b_at >= timedelta(hours=REMINDER_GAP_H) for m in block):
        return Verdict(False, "менеджерка вже нагадала", final=True)
    full = " | ".join(t for t in texts if t)
    if NOTIFY.search(full):
        return Verdict(False, "менеджерка повідомить про надходження", final=True)
    if DONE.search(full):
        return Verdict(False, "замовлення оформлено в чаті", final=True)
    if not photo_case and MGR_CLOSE.search(full) and not any(_is_q(t) for t in texts):
        return Verdict(False, "менеджерка ввічливо завершила («звертайтеся»)", final=True)
    out_texts = [(m.get("text") or "") for m in outs]
    reply = [t for t in texts if t and not UPSELL.search(t)]   # допродаж — не точка зупинки
    # картки останньої рекомендації до відповіді клієнтки: від останньої картки з цінами назад до попередньої репліки клієнтки
    prev_cards, recent_cards, both = [], [], False
    last_card = next((m for m in reversed(outs) if _ts(m["createdAt"]) < lc_at
                      and len(m.get("text") or "") >= 80 and VOL_PRICE.search(m.get("text") or "")), None)
    if last_card:
        lc_card = _ts(last_card["createdAt"])
        cl_before = [m for m in cl if _ts(m["createdAt"]) < lc_card]
        start = _ts(cl_before[-1]["createdAt"]) if cl_before else datetime.min.replace(tzinfo=pytz.utc)
        pc = [m for m in outs if start < _ts(m["createdAt"]) <= lc_card
              and len(m.get("text") or "") >= 80 and VOL_PRICE.search(m.get("text") or "")]
        prev_cards = [(m.get("text") or "") for m in pc]
        # власник 14.12: старі картки беремо лише з тієї ж «пачки» — клієнтка привіталась посеред карток
        # (≤15 хв) або написала посеред пачки карток (≤60 с після картки)
        win = timedelta(minutes=15) if GREET.match(lc_text) else timedelta(seconds=60)
        recent_cards = [(m.get("text") or "") for m in pc if lc_at - _ts(m["createdAt"]) <= win]
        both = any(BOTH.search(m.get("text") or "") for m in cl if _ts(m["createdAt"]) > lc_card)
    product_texts, chosen, question_ctx, calc = [], None, [], False
    if promise:
        stop = "pay_promised"
        product_texts = [(m.get("text") or "") for m in outs if _ts(m["createdAt"]) < _ts(pq["createdAt"])]
        vol_src = [(m.get("text") or "") for m in reversed(cl)]   # останній названий об'єм («І візьму 50мл»)
        vol_src += [t for t in reversed(product_texts) if len(t) < 80]
        chosen = chosen_offer(vol_src, product_texts)
        later_q = next((t for t in reversed(reply) if _is_q(t)), None)
        if later_q and not PAY_Q.search(later_q) and _ts(block[0]["createdAt"]) > _ts(promise["createdAt"]):
            stop = "question"   # після обіцянки менеджерка спитала інше (напр. «лише Нова пошта, підходить?»)
            question_ctx = [lc_text] + reply
    elif photo_case:
        stop = "photo"   # пообіцяла фото шкіри — нагадуємо саме про фото (власник 11.12, ширше 14.12)
    elif OOS.search(full):
        stop = "oos"     # «немає в наявності» — пропонуємо інший об'єм / аналог (власник 14.12)
    elif (AGREE.search(lc_text) and "?" not in lc_text and "?" in prev_t and not PRICE_FU.search(prev_t)
          and stop_of(prev_t) in ("try", "volume", "order") and not any("?" in t for t in reply)):
        stop = "agreed"   # сказала «так» / обрала об'єм, далі тиша (або лише допродаж)
        product_texts = [(m.get("text") or "") for m in outs if _ts(m["createdAt"]) < lc_at]
        chosen = chosen_offer([lc_text, prev_t], product_texts)
    else:
        if not reply:
            reply = [t for t in texts if t]
        lastq = next((t for t in reversed(reply) if _is_q(t)), reply[-1] if reply else "")
        stop = stop_of(lastq) if lastq else "consult"
        if stop == "try" and _is_q(lastq) and re.search(r"підібрати|підберемо|підберу", lastq, re.I):
            stop = "question"   # 14.12: «Бажаєте підібрати крем для свого типу?» — повторюємо питання
            question_ctx = [lc_text] + reply
        # побічне питання («Виробник?» → «Корея») — повертаємось до відкритої пропозиції (14.12)
        side_q = "?" in lc_text or bool(re.match(r"\s*(хто|який|яка|яке|які|чи|де|скільки|виробник|країна)\b", lc_text, re.I))
        if (stop == "consult" and not any(_is_q(t) for t in reply) and side_q and "?" in prev_t
                and not PRICE_FU.search(prev_t) and stop_of(prev_t) in ("try", "volume", "order")):
            stop = stop_of(prev_t)
        if stop == "consult" and _is_q(lastq):
            stop = "question"   # менеджерка щось спитала, а клієнтка не відповіла — нагадуємо про питання
            question_ctx = [lc_text] + reply
        calc = stop == "order" and bool(CALC_Q.search(lastq))
        if stop == "consult" and not any(_is_q(t) for t in reply) and reply and ASK_IMP.search(reply[-1]):
            stop = "question"   # «Скажіть, яка саме сироватка вас цікавить» — теж питання (14.12)
            question_ctx = [lc_text] + reply
        if (stop not in SKIP_STOPS and stop not in ("question", "try", "volume", "order")
                and not any(PRICE_SENT.search(t) for t in out_texts)):
            if not any(ANKETA.search(t) for t in out_texts):
                pass   # 14.12: анкету не починали (питали про конкретний товар) — лишаємо консультацію
            elif _is_q(lastq):
                stop = "question"   # 14.12: проблему вже назвала — повторюємо питання менеджерки, а не «що турбує»
                question_ctx = [lc_text] + reply
            else:
                stop = "need_info"   # ще нічого не порадили — питаємо, що турбує (власник 09.12)
    v = Verdict(False, "", stop=stop, client_last=lc_at, block_at=b_at, last_client_text=lc_text,
                manager_texts=out_texts, product_texts=product_texts, chosen=chosen,
                cards=[t for t in texts if VOL_PRICE.search(t)], question_ctx=question_ctx, calc=calc,
                prev_cards=prev_cards, recent_cards=recent_cards, both=both, block_texts=texts,
                dialog=[("К" if _is_client(m, uid) else "М", (m.get("text") or "").strip())
                        for m in msgs if (m.get("text") or "").strip()][-30:],
                set_ctx=([prev_t] if prev and lc_at - _ts(prev["createdAt"]) <= timedelta(hours=12) else []) + texts)
    if stop in SKIP_STOPS:
        v.reason, v.final = SKIP_STOPS[stop], True
        return v
    if now - b_at < timedelta(hours=MIN_SILENCE_H):
        v.reason = "ще рано (<20 год тиші)"
        return v
    if now > lc_at + timedelta(hours=WINDOW_H - WINDOW_SAFETY_H):
        v.reason, v.final = "вікно Instagram закрите", True
        return v
    v.ok, v.reason = True, "кандидат"
    return v


# ---------- назва засобу (родовий відмінок: «щодо крему …») ----------

_CASES = {
    "gen": ("родовому відмінку, щоб читалось «питання щодо …»", "«крему з вітаміном К USOLAB» або «сироватки Azulene Cica»"),
    "acc": ("знахідному відмінку, щоб читалось «оформлюємо для вас …»", "«крем з вітаміном К USOLAB» або «сироватку Azulene Cica»"),
    "nom": ("називному відмінку, щоб читалось «ваше замовлення: …»", "«крем з вітаміном К USOLAB» або «сироватка Azulene Cica»"),
}


def _product_prompt(case: str) -> str:
    how, ex = _CASES.get(case, _CASES["gen"])
    return ("Нижче повідомлення менеджерки магазину косметики клієнтці в Instagram (найсвіжіші в кінці). "
            "Визнач ОДИН засіб, який обговорювали останнім. Поверни тільки JSON "
            f'{{"product": "<коротка назва (2–5 слів) в {how}, напр. {ex}>"}} '
            'або {"product": null}, якщо засобів кілька (набір/догляд з кількох) чи назва незрозуміла. Не вигадуй.')


async def _ask_json(system: str, text: str) -> Optional[dict]:
    from src.config import settings
    if not settings.ANTHROPIC_API_KEY or not text:
        return None
    from anthropic import AsyncAnthropic
    client = AsyncAnthropic(api_key=settings.ANTHROPIC_API_KEY)
    resp = await client.messages.create(
        model="claude-opus-5-5", max_tokens=1024, output_config={"effort": "low"},
        system=system, messages=[{"role": "user", "content": text}],
    )
    if resp.stop_reason == "refusal":
        return None
    raw = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()
    m = re.search(r"\{.*\}", raw, re.S)
    return json.loads(m.group(0)) if m else None


_Q_PROMPT = ("Менеджерка магазину косметики в Instagram поставила клієнтці питання, клієнтка не відповіла. "
             "Нижче кінець переписки: репліки клієнтки (КЛІЄНТКА) і менеджерки (МЕНЕДЖЕРКА). "
             "Перепиши ОСТАННЄ питання менеджерки так, щоб воно продовжувало фразу «Підкажіть, будь ласка, …»: "
             "з малої літери, без привітання і без слова «підкажіть», від імені менеджерки (жіночий рід), "
             "зрозуміле без контексту: якщо питання коротке або має «це», «зараз є?», «підходить?» — назви прямо, про що мова, "
             "з попередніх реплік (напр. «Лущення немає?» – «Час від часу» – «Зараз є?» → «чи є у вас зараз лущення?»), "
             "до 110 символів, закінчується знаком «?». Зміст не змінюй і нічого не додавай. "
             'Поверни тільки JSON {"question": "..."} або {"question": null}, якщо питання немає.')


async def rephrase_question(ctx: list, dialog: Optional[list] = None) -> Optional[str]:
    """«Зможете уточнити, які саме засоби викликають таку реакцію?» → «які саме засоби викликають у вас таку реакцію?»"""
    if not ctx:
        return None
    text = f"КЛІЄНТКА: {ctx[0]}\n" + "\n".join(f"МЕНЕДЖЕРКА: {t}" for t in ctx[1:] if t.strip())
    if dialog:   # 15.12: «Зараз є?» — про що мова, видно лише з попередніх реплік
        text = "\n".join(f"{'КЛІЄНТКА' if w == 'К' else 'МЕНЕДЖЕРКА'}: {t[:400]}" for w, t in dialog[-10:])
    try:
        q = ((await _ask_json(_Q_PROMPT, text[-3000:])) or {}).get("question")
    except Exception as e:  # noqa: BLE001
        print(f"[silent_mid] question rephrase failed: {e}")
        return None
    if not q or "\n" in q:
        return None
    q = re.sub(r"^\s*підкажіть,?\s*(будь ласка,?)?\s*", "", q.strip(), flags=re.I).strip()
    if not (5 <= len(q) <= 120) or not q.endswith("?"):
        return None
    return q[0].lower() + q[1:]


_TOPIC_PROMPT = (
    "Нижче кінець переписки магазину косметики: К — клієнтка, М — менеджерка. Повідомлення менеджерки з цінами мають номер [n]. "
    "Визнач, який засіб менеджерка пропонувала ОСТАННІМ (її останнє питання «Спробуєте?», «Бажаєте?» тощо). "
    "ОСТАННЯ КАРТКА — це повідомлення [{last}]. Якщо мова й далі про засіб(и) з цієї картки або з пачки карток поруч з нею, "
    'чи це незрозуміло — поверни {{"changed": false}}. Якщо остання пропозиція — ІНШИЙ засіб (напр. після картки обговорили '
    'інший бренд і менеджерка спитала «Спробуєте нічний?»), поверни {{"changed": true, "product": "<коротка назва з брендом, '
    '2–5 слів, у родовому відмінку, щоб читалось «питання щодо …»>", "n": <номер повідомлення з ціною саме цього засобу або null>, '
    '"only": <true, якщо в тому повідомленні ціни лише цього засобу>}}. Не вигадуй. Поверни тільки JSON.')


async def switched_offer(dialog: list) -> Optional[tuple]:
    """15.12: після картки розмова перейшла на інший засіб → (назва, (об'єм, ціна) | None); None — мова про ту саму картку."""
    lines, priced = [], {}
    for w, t in dialog:
        tag = ""
        if w == "М" and VOL_PRICE.search(t):
            priced[len(priced) + 1] = t
            tag = f" [{len(priced)}]"
        lines.append(f"{w}{tag}: {t[:700]}")
    last = max((n for n, t in priced.items() if len(t) >= 80), default=None)
    if not last:
        return None
    try:
        a = await _ask_json(_TOPIC_PROMPT.format(last=last), "\n".join(lines)[-9000:]) or {}
    except Exception as e:  # noqa: BLE001
        print(f"[silent_mid] topic check failed: {e}")
        return None
    name = a.get("product")
    if a.get("changed") is not True or not isinstance(name, str) or not (2 <= len(name) <= 60) or "\n" in name:
        return None
    card = priced.get(a.get("n")) if a.get("only") is True else None
    return name.strip().strip("\"' "), (smallest_offer([card]) if card else None)   # один об'єм — без ціни (TEXT_SINGLE)


async def extract_product(manager_texts: list, case: str = "gen") -> Optional[str]:
    text = "\n---\n".join(t for t in manager_texts if t.strip())[-6000:]
    if not text:
        return None
    try:
        name = ((await _ask_json(_product_prompt(case), text)) or {}).get("product") or None
        if name and 2 <= len(name) <= 90 and "\n" not in name:   # 21.12: «омолоджуючим кремом для очей Bio Renaturation Repair Eye Cream» = 62
            name = re.sub(r"\s*\(.*?\)", "", name).strip().strip("\"' ")
            if name.count("«") > name.count("»"):
                name += "»"
            return name or None
    except Exception as e:  # noqa: BLE001
        print(f"[silent_mid] product extraction failed: {e}")
    return None


# ---------- журнал (Supabase analytics, таблиця silent_mid_log) ----------

def _db():
    from src.database.supabase_client import get_client
    return get_client()


def logged(table: str, chat_ids: list) -> set:
    out = set()
    for i in range(0, len(chat_ids), 200):
        res = _db().table(table).select("chat_id").in_("chat_id", chat_ids[i:i + 200]).execute()
        out |= {r["chat_id"] for r in (res.data or [])}
    return out


def followup_sent(chat_ids: list) -> dict:
    """{chat_id: час відправки} — чати, куди дотиск «спитала ціну й замовкла» реально надіслано (група A)."""
    out = {}
    for i in range(0, len(chat_ids), 200):
        res = (_db().table("followup_log").select("chat_id,grp,sent_at,sent_ok")
               .in_("chat_id", chat_ids[i:i + 200]).execute())
        for r in res.data or []:
            if r.get("grp") == "A" and r.get("sent_ok") and r.get("sent_at"):
                out[r["chat_id"]] = _ts(r["sent_at"])
    return out


def log_row(row: dict):
    _db().table("silent_mid_log").upsert(row, on_conflict="chat_id").execute()


async def compose(v: Verdict, now: datetime) -> tuple:
    """Текст дотиску для кандидата → (назва засобу, текст, варіант)."""
    product = offer = two = q = kit = None
    # картки з останнього блоку; якщо там лише питання — з рекомендації, на яку відповідала клієнтка (14.12)
    block_big = [c for c in v.cards if len(c) >= 80]
    if block_big:
        cards = v.recent_cards + v.cards          # картки до «Добрий вечір» + картки після — одна рекомендація
    elif v.cards:
        cards = v.cards                           # у блоці лише короткі ціни («120 г - 680 грн») — старі картки не беремо
    else:
        cards = v.prev_cards
    if v.stop in ("volume", "try") and not v.cards and v.prev_cards:
        sw = await switched_offer(v.dialog)
        if sw:
            text, variant = render(v.stop, now, sw[0], fix_volume(sw[1], v.block_texts, []))
            return sw[0], text, variant
    big = [c for c in cards if len(c) >= 80]
    if v.stop in ("volume", "try") and len(big) >= 3:
        kit = set_offer(cards, v.set_ctx)   # 3+ картки — лише набір; дві перші картки НЕ беремо (14.12, Тетяна)
    if v.stop in ("volume", "try") and len(big) == 2 and SMALLER.search(v.last_client_text or ""):
        cards = big = [big[-1]]     # 14.12: просила менший / інший варіант — пропонуємо лише альтернативу
    if v.stop in ("volume", "try") and len(big) == 2:
        two = []
        for card in big:
            name, small = await extract_product([card], "acc"), smallest_any(card)
            if name and small:
                two.append((name, small[0], small[1]))
        two = two if len(two) == 2 else None
        if two and two[0][0].lower() == two[1][0].lower():
            cards = big = [big[-1]]; two = None   # та сама картка двічі (клієнтка переслала) — 14.12
    if v.stop in ("volume", "try") and not two and not kit and len(big) <= 1:
        product = await extract_product(big or (v.manager_texts[-6:] if v.cards else v.manager_texts))
        offer = block_offer(cards, v.manager_texts)
        if not offer and v.cards and not block_big:   # коротка ціна в блоці («120 г - 680 грн») — це і є пропозиція (14.12)
            offer = smallest_any(v.cards[-1])
        offer = fix_volume(offer, v.block_texts, cards + v.manager_texts[-8:])
    elif v.stop == "consult":
        product = await extract_product(v.manager_texts, "acc")
    elif v.stop in ("agreed", "pay_promised") and v.chosen:
        product = await extract_product(v.product_texts, "acc" if v.stop == "agreed" else "nom")
    elif v.stop == "question":
        q = await rephrase_question(v.question_ctx, v.dialog)
        if v.chosen:
            product = await extract_product(v.product_texts, "nom")
    text, variant = render(v.stop, now, product, offer, v.chosen, two, q, v.calc, kit, v.both)
    return product, text, variant


# ---------- прохід ----------

async def run(now: Optional[datetime] = None, notify: bool = True, dry: bool = False) -> dict:
    """dry=True — без годин роботи, журналу, відправки і звіту (лише показати)."""
    import asyncio
    from src.sitniks.client import SitniksClient

    m = mode()
    now = now or datetime.now(pytz.utc)
    stats: dict = {"mode": m, "checked": 0, "reasons": {}, "A": [], "B": [], "errors": []}
    if m == "off":
        return stats
    h = now.astimezone(KYIV).hour
    if not dry and not (SEND_HOURS[0] <= h < SEND_HOURS[1]):
        return stats
    sc = SitniksClient()
    try:
        chats = await sc.get_all_chats(now - timedelta(days=CHAT_AGE_DAYS), now, by_first_message=True)
        chats = [c for c in chats if c.get("ownerName") == IG_OWNER and c.get("initialSource") == "instagram"
                 and c.get("lastMessageCreatedAt")
                 and timedelta(hours=MIN_SILENCE_H) <= now - _ts(c["lastMessageCreatedAt"]) <= timedelta(hours=WINDOW_H)]
        ids = [c["id"] for c in chats]
        # чати дотиску «спитала ціну й замовкла»: беремо лише ті, де бот написав (A) і клієнтка потім
        # відповіла, а далі знову замовкла (власник 14.12) — решта лишається за followup
        fu_sent = followup_sent(ids)
        done = logged("silent_mid_log", ids) | (logged("followup_log", ids) - set(fu_sent))
        chats = [c for c in chats if c["id"] not in done]
        with_order: set = set()
        if chats:
            orders = await sc.get_orders(now - timedelta(days=CHAT_AGE_DAYS + 3), now + timedelta(days=1))
            with_order = {o.get("chatId") for o in orders if o.get("chatId")}
        sent = 0
        for c in chats:
            if _seen.get(c["id"]) == c["lastMessageCreatedAt"]:
                continue
            stats["checked"] += 1
            try:
                msgs = await sc.get_chat_messages(c["id"])
            except Exception as e:  # noqa: BLE001 — наступний прохід
                stats["errors"].append(f"{c.get('userName')}: чат не прочитався ({type(e).__name__})")
                continue
            await asyncio.sleep(0.3)
            v = classify(msgs, c.get("userId"), c["id"] in with_order, now)
            if c["id"] in fu_sent and v.ok and not (v.client_last and v.client_last > fu_sent[c["id"]]):
                v = Verdict(False, "дотиск після ціни без відповіді клієнтки")
            stats["reasons"][v.reason] = stats["reasons"].get(v.reason, 0) + 1
            base = {"chat_id": c["id"], "mode": m, "manager": c.get("assignedManagerName"),
                    "client_name": c.get("userName"), "stop": v.stop, "reason": v.reason,
                    "last_client": (v.last_client_text or "")[:300] or None,
                    "client_last_at": v.client_last.isoformat() if v.client_last else None,
                    "block_at": v.block_at.isoformat() if v.block_at else None, "found_at": now.isoformat()}
            if not v.ok:
                if v.reason in _STATIC_REASONS:
                    _seen[c["id"]] = c["lastMessageCreatedAt"]
                if v.final and not dry:
                    log_row({**base, "decision": "skip"})
                continue
            g = group_of(c["id"])
            row = {**base, "grp": g, "decision": "send" if g == "A" else "control",
                   "product": None, "message": None, "variant": None, "sent_at": None, "sent_ok": None, "error": None}
            # власник 14.12: текст складаємо і для контрольної групи B (лише в журнал і звіт — B ніколи не надсилаємо)
            product, text, variant = await compose(v, now)
            row.update(product=product, message=text, variant=variant)
            if g == "A":
                if m == "live" and not dry and sent < MAX_SENDS_PER_RUN:
                    try:
                        if sent:
                            from src.followup.pacing import human_pause
                            await human_pause()   # правило власника: по одній, 20–60 с
                        await sc.send_message(c["id"], text)
                        row.update(sent_at=datetime.now(pytz.utc).isoformat(), sent_ok=True)
                        sent += 1
                    except Exception as e:  # noqa: BLE001
                        row.update(sent_ok=False, error=str(e)[:300])
                        stats["errors"].append(f"{c.get('userName')}: {str(e)[:150]}")
                        stats[g].append(row)
                        continue   # не логуємо — спробуємо наступним проходом
            if not dry:
                log_row(row)
            stats[g].append(row)
    finally:
        await sc.close()
    if notify and not dry and (stats["A"] or stats["B"] or stats["errors"]):
        for part in report_parts(stats, now):
            await notify_text(part)
    return stats


def report_parts(stats: dict, now: datetime, limit: int = 3900) -> list:
    """Звіт частинами ≤ limit символів (Telegram обрізає довші)."""
    parts, cur = [], ""
    for line in report_text(stats, now).split("\n\n"):
        if cur and len(cur) + len(line) + 2 > limit:
            parts.append(cur)
            cur = line
        else:
            cur = f"{cur}\n\n{line}" if cur else line
    if cur:
        parts.append(cur)
    return [p[:limit] for p in parts]


def report_text(stats: dict, now: datetime) -> str:
    from src.price_agent.agent import sitniks_link
    t = now.astimezone(KYIV).strftime("%d.%m %H:%M")
    live = stats["mode"] == "live"
    head = "💬 Дотиск «замовкла посеред розмови»" if live else \
        "👻 Дотиск «замовкла посеред розмови» (тіньовий режим — нічого НЕ надіслано)"
    lines = [f"{head} · {t}", f"Перевірено чатів: {stats['checked']} · група A: {len(stats['A'])} · контроль B: {len(stats['B'])}"]
    for r in stats["A"]:
        verb = "✅ надіслано" if r.get("sent_ok") else ("⚠️ помилка" if r.get("sent_ok") is False else "надіслав би")
        lines.append(f"\n• {r['client_name'] or '—'} ({r['manager'] or '—'}, зупинилась: {STOP_UA.get(r['stop'], r['stop'])}) — {verb} · "
                     f"{sitniks_link(r['chat_id'])}\n  Клієнтка: «{(r.get('last_client') or '')[:80]}»\n  «{r['message']}»")
    if stats["B"] and not live:   # shadow: показуємо й тексти контролю — для розбору (власник 14.12)
        lines.append("\nКонтроль B (не надсилаємо ніколи, текст — для розбору):")
        for r in stats["B"]:
            lines.append(f"• {r['client_name'] or '—'} ({r['manager'] or '—'}, зупинилась: {STOP_UA.get(r['stop'], r['stop'])}) · "
                         f"{sitniks_link(r['chat_id'])}\n  Клієнтка: «{(r.get('last_client') or '')[:80]}»\n  «{r.get('message') or '—'}»")
    elif stats["B"]:
        lines.append("\nКонтроль (нічого не пишемо): " + ", ".join((r["client_name"] or "—") for r in stats["B"]))
    if stats["errors"]:
        lines.append("\n⚠️ " + "; ".join(stats["errors"][:5]))
    return "\n".join(lines)


async def silent_mid_job():
    try:
        res = await run()
        if res["checked"]:
            print(f"[silent_mid] {res['mode']} checked={res['checked']} A={len(res['A'])} B={len(res['B'])} "
                  f"reasons={res['reasons']} errors={len(res['errors'])}", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"[silent_mid] FAILED: {e}", flush=True)
