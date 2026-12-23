import asyncio
import datetime
import html
import io
import os
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer


def ensure_packages():
    """Kerakli tashqi kutubxonalar mavjudligini tekshiradi va o'rnatadi."""
    required = {
        "aiogram": "aiogram>=3.4.0",
        "openpyxl": "openpyxl>=3.1.0",
        "PIL": "Pillow>=10.0.0",
        "qrcode": "qrcode[pil]>=7.4.0",

    }
    for mod, pkg in required.items():
        try:
            __import__(mod)
        except ImportError:
            subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", pkg])


ensure_packages()

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
import qrcode
from PIL import Image, ImageDraw, ImageFont
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    WebAppInfo,
)

DEFAULT_ADMIN_ID = 1870109200


OLIMLAR_HTML_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "olimlar_3d_galereya.html")
OLIMLAR_ASSETS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")


def get_olimlar_webapp_url() -> str:
    """WebApp URL ni muhit o'zgaruvchisidan oladi (Render/Railway/custom domen)."""
    custom = os.environ.get("OLIMLAR_WEBAPP_URL", "").strip()
    if custom:
        return custom
    render_url = os.environ.get("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
    if render_url:
        return f"{render_url}/olimlar"
    return ""


def get_teacher_webapp_url() -> str:
    """O'qituvchi web platforma URL ni muhit o'zgaruvchisidan oladi."""
    custom = os.environ.get("TEACHER_WEBAPP_URL", "").strip()
    if custom:
        return custom
    base_url = os.environ.get("WEBAPP_BASE_URL", "").strip().rstrip("/")
    if base_url:
        return f"{base_url}/teacher"
    render_url = os.environ.get("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
    if render_url:
        return f"{render_url}/teacher"
    return ""


def get_director_webapp_url() -> str:
    """Maktab rahbari (direktor) web platforma URL ni muhit o'zgaruvchisidan oladi."""
    custom = os.environ.get("DIRECTOR_WEBAPP_URL", "").strip()
    if custom:
        return custom
    base_url = os.environ.get("WEBAPP_BASE_URL", "").strip().rstrip("/")
    if base_url:
        return f"{base_url}/director"
    render_url = os.environ.get("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
    if render_url:
        return f"{render_url}/director"
    return ""


class HealthCheckHandler(BaseHTTPRequestHandler):
    """Bulutli serverlar (Render, Replit va b.) botni 24/7 faol ushlab turishi va /olimlar sahifasini berishi uchun HTTP javob."""

    def do_GET(self):
        path_only = self.path.split("?", 1)[0]
        if path_only in ("/olimlar", "/olimlar/", "/olimlar_3d_galereya.html"):
            if os.path.exists(OLIMLAR_HTML_PATH):
                data = open(OLIMLAR_HTML_PATH, "rb").read()
                self.send_response(200)
                self.send_header("Content-type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            self.send_response(404)
            self.send_header("Content-type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"olimlar_3d_galereya.html fayli bot yonida topilmadi.")
            return
        self.send_response(200)
        self.send_header("Content-type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"Karmana Ta'lim Boti 24/7 faol ishlamoqda!")

    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, format, *args):
        return


def start_keep_alive_server():
    """Fon rejimida web-portni ochib turadi (Render Web Service / UptimeRobot uchun)."""
    port = int(os.environ.get("PORT", "8080"))
    try:
        server = HTTPServer(("0.0.0.0", port), HealthCheckHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        print(f"🌐 24/7 Keep-Alive server {port}-portda ishga tushdi.", flush=True)
    except Exception as exc:
        print(f"ℹ️ Keep-Alive server ogohlantirishi: {exc}", flush=True)


def get_env_or_prompt(key: str, label: str, default_val: str = "") -> str:
    """Muhit o'zgaruvchisini oladi yoki interaktiv konsoldan so'raydi."""
    val = os.environ.get(key, "").strip()
    if val:
        return val
    try:
        entered = input(f"{label} [{default_val}]: ").strip()
        return entered if entered else default_val
    except EOFError:
        return default_val


BOT_TOKEN = get_env_or_prompt("BOT_TOKEN", "Telegram Bot Token kiriting", "")
ADMIN_ID_RAW = get_env_or_prompt("ADMIN_ID", "Admin Telegram ID raqamini kiriting", str(DEFAULT_ADMIN_ID))

try:
    SUPER_ADMIN_ID = int(str(ADMIN_ID_RAW).strip()) if ADMIN_ID_RAW else DEFAULT_ADMIN_ID
except ValueError:
    SUPER_ADMIN_ID = DEFAULT_ADMIN_ID

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN kiritilmadi! Muhit o'zgaruvchisini bering yoki qiymat kiriting.")

DB_PATH = "karmana_talim_pro.db"
QUESTION_BANK_VERSION = 4

SCHOOLS = [f"{i}-maktab" for i in range(1, 34)]

SUBJECTS = [
    "Matematika",
    "Fizika",
    "Informatika",
    "Kimyo",
    "Biologiya",
    "Ona tili va adabiyot",
    "Tarix",
    "Geografiya",
    "Ingliz tili",
    "Rus tili",
    "Texnologiya",
    "Musiqa madaniyati",
    "Tasviriy san'at va chizmachilik",
    "Jismoniy tarbiya",
    "Tarbiya / Huquq",
]

SUBJECT_DIFFICULTY = {
    "Matematika": ("Murakkab (Aniq/Texnik)", 105),
    "Fizika": ("Murakkab (Aniq/Texnik)", 100),
    "Informatika": ("Murakkab (Aniq/Texnik)", 95),
    "Kimyo": ("Murakkab (Aniq/Texnik)", 100),
    "Biologiya": ("O'rta-murakkab (Tabiiy)", 80),
    "Ona tili va adabiyot": ("O'rta-murakkab (Filologik)", 75),
    "Tarix": ("O'rta (Ijtimoiy-gumanitar)", 70),
    "Geografiya": ("O'rta (Tabiiy-ijtimoiy)", 75),
    "Ingliz tili": ("O'rta-murakkab (Til)", 80),
    "Rus tili": ("O'rta-murakkab (Til)", 75),
    "Texnologiya": ("Yengil-o'rta (Amaliy)", 55),
    "Musiqa madaniyati": ("Yengil-o'rta (San'at)", 55),
    "Tasviriy san'at va chizmachilik": ("Yengil-o'rta (San'at)", 60),
    "Jismoniy tarbiya": ("Yengil (Amaliy/Nazariy)", 50),
    "Tarbiya / Huquq": ("O'rta (Ijtimoiy-huquqiy)", 65),
}

REAL_SUBJECT_ITEMS = {
    "Matematika": [
        ("2x + 6 = 14 tenglamaning ildizini toping.", "x = 4", ["x = 10", "x = 2", "x = -4"]),
        ("Kvadratning tomoni 6 sm bo'lsa, uning yuzini toping.", "36 sm^2", ["24 sm^2", "12 sm^2", "18 sm^2"]),
        ("15 va 20 sonlarining eng katta umumiy bo'luvchisini (EKUB) toping.", "5", ["60", "10", "15"]),
        ("Teng yonli uchburchakning asosidagi burchagi 50° bo'lsa, uchidagi burchagini toping.", "80°", ["50°", "130°", "65°"]),
        ("0.25 kasrni foiz ko'rinishida ifodalang.", "25%", ["2.5%", "250%", "0.25%"]),
        ("f(x) = 3x - 5 funksiya uchun f(4) ning qiymatini toping.", "7", ["17", "12", "-7"]),
    ],
    "Fizika": [
        ("Nyutonning ikkinchi qonuni formulasini ko'rsating.", "F = m * a", ["F = m / g", "A = F * S", "P = m * g"]),
        ("Elektr tokining kuchi qaysi birlikda o'lchanadi?", "Amper (A)", ["Volt (V)", "Om (Om)", "Joul (J)"]),
        ("Jism 20 m/s tezlik bilan 3 sekund tekis harakatlansa, qanday yo'l o'tadi?", "60 m", ["23 m", "6.67 m", "120 m"]),
        ("Zichlik qaysi formula bilan aniqlanadi?", "rho = m / V", ["rho = m * V", "rho = V / m", "rho = F / S"]),
        ("Kuch momenti qaysi harf bilan belgilanadi?", "M", ["N", "Q", "I"]),
    ],
    "Informatika": [
        ("1 bayt necha bitdan iborat?", "8 bit", ["10 bit", "16 bit", "1024 bit"]),
        ("Algoritmning asosiy xossalaridan biri qaysi?", "Diskretlik va aniqlik", ["Tasodifiylik", "Cheksizlik", "Faqat grafik ko'rinish"]),
        ("O'nlik sanoq sistemasidagi 10 soni ikkilik sanoq sistemasida qanday yoziladi?", "1010", ["1100", "1001", "1110"]),
        ("Python tilida ro'yxat (list) oxiriga element qo'shish metodi qaysi?", "append()", ["push()", "add()", "insert_end()"]),
    ],
    "Kimyo": [
        ("Suv molekulasining kimyoviy formulasini ko'rsating.", "H2O", ["CO2", "NaCl", "H2SO4"]),
        ("Davriy jadvalda kislorodning tartib raqami nechaga teng?", "8", ["6", "16", "12"]),
        ("Osh tuzining kimyoviy formulasi qaysi?", "NaCl", ["KCl", "CaCO3", "NaOH"]),
        ("Neytral muhitda lakmus qanday rangda bo'ladi?", "Binafsha", ["Qizil", "Ko'k", "Sariq"]),
    ],
    "Biologiya": [
        ("Hujayrada energiya sintezlovchi organoid qaysi?", "Mitoxondriya", ["Ribosoma", "Lizosoma", "Vakuola"]),
        ("O'simliklarda fotosintez jarayoni asosan qaysi qismda kechadi?", "Bargdagi xloroplastlarda", ["Ildiz tukchalarida", "Po'stloq tolalarida", "Urug' po'stida"]),
        ("Inson yuragi necha kamerali?", "4 kamerali", ["2 kamerali", "3 kamerali", "5 kamerali"]),
    ],
    "Ona tili va adabiyot": [
        ("Gapning bosh bo'laklari qaysilar?", "Ega va kesim", ["Aniqlovchi va to'ldiruvchi", "Hol va undalma", "Kirish so'z va bog'lovchi"]),
        ("'Xamsa' dostonlar turkumining muallifi kim?", "Alisher Navoiy", ["Lutfiy", "Boborahim Mashrab", "Ogahiy"]),
        ("Mustaqil so'z turkumi qaysi qatorda berilgan?", "Ot, sifat, son, fe'l", ["Bog'lovchi, ko'makchi, yuklama", "Undov, taqlid, modal", "Old qo'shimcha, affiks"]),
    ],
    "Tarix": [
        ("Amir Temur davlatining poytaxti qaysi shahar bo'lgan?", "Samarqand", ["Buxoro", "Xiva", "Qo'qon"]),
        ("O'zbekiston Respublikasi Konstitutsiyasi qabul qilingan sana qaysi?", "8-dekabr", ["1-sentabr", "31-avgust", "21-mart"]),
        ("Jadidchilik harakatining ko'zga ko'ringan namoyandasi kim?", "Mahmudxo'ja Behbudiy", ["Jaloliddin Manguberdi", "Mirzo Ulug'bek", "Abu Rayhon Beruniy"]),
    ],
    "Geografiya": [
        ("Dunyo okeanidagi eng katta materik qaysi?", "Yevrosiyo", ["Afrika", "Shimoliy Amerika", "Avstraliya"]),
        ("Yer ekvatorining uzunligi taxminan qancha?", "40 000 km", ["10 000 km", "25 000 km", "60 000 km"]),
        ("O'zbekistonning eng yirik daryolari qaysilar?", "Amudaryo va Sirdaryo", ["Zarafshon va Chirchiq", "Surxondaryo va Qashqadaryo", "Naryn va Qoradaryo"]),
    ],
    "Ingliz tili": [
        ("Choose the correct form: 'She ____ to school every day.'", "goes", ["go", "going", "gone"]),
        ("Which word is a synonym of 'happy'?", "joyful", ["angry", "tired", "afraid"]),
        ("Choose the correct past tense of 'write':", "wrote", ["writed", "written", "writing"]),
    ],
    "Rus tili": [
        ("Укажите слово с чередующейся гласной в корне:", "загорать", ["горный", "горевать", "гористый"]),
        ("Какой член предложения отвечает на вопросы «кто? что?» и обозначает предмет речи?", "Подлежащее", ["Сказуемое", "Определение", "Обстоятельство"]),
        ("Выберите слово, в котором пишется «Ь» (мягкий знак):", "ночь", ["врач", "товарищ", "этаж"]),
        ("Какая часть речи обозначает признак предмета?", "Имя прилагательное", ["Имя числительное", "Местоимение", "Наречие"]),
    ],
    "Texnologiya": [
        ("Yog'och materiallarni silliqlash va pardozlashda qaysi asbob qo'llaniladi?", "Jilvir qog'oz (shkurka)", ["Bolg'a", "Ombur", "Qisqich"]),
        ("Tikuv mashinasida ip tarangligini rostlash nimaga xizmat qiladi?", "Chokning bir tekis va mustahkam chiqishiga", ["Ignani sindirishga", "Gazlamani kesishga", "Matorni o'chirishga"]),
        ("Pazandachilikda sabzavotlarni yuvgandan keyin qanday ishlov beriladi?", "Tozalash va kesish", ["Quritish va muzlatish", "Qovurish va tuzlash", "Qaynatish va suzish"]),
        ("Elektr asboblari bilan ishlashda birinchi navbatda nimaga rioya qilinadi?", "Texnika xavfsizligi qoidalariga", ["Ishni tez tugatishga", "Asbobni qizdirishga", "Simni tortishga"]),
    ],
    "Musiqa madaniyati": [
        ("Notaning balandligi va o'rnini ko'rsatuvchi maxsus belgi nima deyiladi?", "Kalit (masalan, skripka kaliti)", ["Pauza", "Takt chizig'i", "Dinamik belgi"]),
        ("O'zbek an'anaviy musiqasidagi eng yirik mumtoz turkum qaysi?", "Shashmaqom", ["Vals", "Simfoniya", "Opera"]),
        ("Tovushning qisqa yoki uzoq cho'zilishi musiqada nima bilan belgilanadi?", "Nota cho'zilimi (butun, yarim, chorak va h.k.)", ["Tembr", "Registr", "Akustika"]),
        ("Musiqiy asarning qattiq yoki mayin ijro etilishini bildiruvchi belgilar qaysi?", "Dinamik belgilar (piano, forte)", ["Metronom", "Armatura", "Transpozitsiya"]),
    ],
    "Tasviriy san'at va chizmachilik": [
        ("Asosiy (birlamchi) ranglar qaysilar?", "Qizil, sariq, ko'k", ["Yashil, binafsha, zarg'aldoq", "Oq, qora, kulrang", "Pushti, jigarrang, havorang"]),
        ("Chizmachilikda buyumning ko'rinadigan kontur chizig'i qaysi chiziq bilan chiziladi?", "Yaxlit asosiy yo'g'on chiziq", ["Ingichka shtrix chiziq", "Nuqtali chiziq", "To'lqinsimon chiziq"]),
        ("Uzoqlashgan narsalarning ko'zga kichik bo'lib ko'rinishi qaysi qonuniyatga bog'liq?", "Perspektiva qonuniyatiga", ["Simmetriya qonuniyatiga", "Proportsiya qonuniyatiga", "Kontrastga"]),
        ("Issiq ranglar guruhiga qaysi ranglar kiradi?", "Qizil, sariq, to'q sariq", ["Ko'k, havorang, binafsha", "Kulrang, oq, qora", "Yashil-ko'k, moviy"]),
    ],
    "Jismoniy tarbiya": [
        ("Yengil atletikada estafeta tayoqchasini uzatish qaysi zonada amalga oshiriladi?", "Maxsus belgilangan uzatish zonasida", ["Start chizig'idan oldin", "Finishdan keyin", "Hakamlarga topshirish joyida"]),
        ("Futbolda darvozabon jarima maydoni ichida to'pni qo'l bilan ushlashi mumkinmi?", "Ha, ushlashi mumkin", ["Yo'q, faqat oyoqda o'ynaydi", "Faqat burchak zarbasida", "Faqat penaltida"]),
        ("Chidamlilik sifatini rivojlantirish uchun qaysi mashg'ulot samaraliroq?", "Uzoq masofaga bir maromda yugurish", ["5 metrga sakrash", "1 sekundlik kuchlanish", "Faqat cho'zilish mashqi"]),
        ("Mashg'ulot oldidan chigil yozdi (razminka) mashqlarining asosiy vazifasi nima?", "Organizmni yuklamaga tayyorlash va jarohatlanishning oldini olish", ["Musobaqa vaqtini to'xtatish", "Charchoqni kuchaytirish", "To'pni almashtirish"]),
    ],
    "Tarbiya / Huquq": [
        ("O'zbekiston Respublikasida davlat hokimiyatining birdan-bir manbai nima?", "Xalq", ["Vazirliklar", "Hokimliklar", "Sud organlari"]),
        ("Voyaga yetmagan shaxslarning huquq va manfaatlarini himoya qilish nimaga asoslanadi?", "Qonunchilik va bola huquqlari kafolatlariga", ["Faqat og'zaki kelishuvga", "Tasodifiy qoidalarga", "Ish haqi miqdoriga"]),
        ("Fuqarolarning o'z majburiyatlarini vijdonan bajarishi jamiyatda nimani mustahkamlaydi?", "Qonun ustuvorligi va o'zaro ishonchni", ["Huquqbuzarlikni", "Beparvolikni", "Tartibsizlikni"]),
        ("Inson huquqlari va erkinliklari qaysi hujjatda oliy qadriyat sifatida mustahkamlangan?", "O'zbekiston Respublikasi Konstitutsiyasida", ["Mehnat daftarida", "Reklama bukletida", "Kundalik daftarda"]),
    ],
}

REAL_PEDAGOGY_ITEMS = [
    (
        "Darsda o'quvchilarning mustaqil fikrlashi va amaliy ko'nikmalarini rivojlantirish uchun qaysi yondashuv eng samarali?",
        "Faol va interfaol metodlar asosida formativ baholash",
        ["Faqat dars oxirida yodlangan qoidalarni so'rash", "Barcha o'quvchilarga bir xil shablon baho qo'yish", "Dars davomida savol-javob o'tkazmaslik"],
    ),
    (
        "Formativ baholashning asosiy maqsadi nimadan iborat?",
        "O'quvchining o'quv jarayonidagi o'sishini kuzatish va o'z vaqtida yo'naltirish",
        ["Faqat chorak oxirida yakuniy ball qo'yish", "O'quvchilarni sinfdan chetlatish", "Faqat darslikdagi sanalarni yodlatish"],
    ),
    (
        "Differensial ta'lim nima?",
        "O'quvchilarning qobiliyati va tayyorgarlik darajasiga mos topshiriqlar berish",
        ["Barcha o'quvchilarga bir xil murakkablikdagi vazifa berish", "Faqat a'lochi o'quvchilar bilan ishlash", "Darsni faqat mustaqil o'qishga topshirish"],
    ),
]


def esc(text: object) -> str:
    """HTML formatlashda xavfsiz matn qaytaradi."""
    return html.escape(str(text or ""))


def get_conn():
    """SQLite ulanishini yaratadi."""
    return sqlite3.connect(DB_PATH, check_same_thread=False)


def init_db():
    """Jadvallarni yaratadi, ustunlarni tekshiradi va savollar bankini to'ldiradi."""
    conn = get_conn()
    cur = conn.cursor()

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS meta_info (
            m_key TEXT PRIMARY KEY,
            m_val TEXT
        )
        """
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            full_name TEXT,
            role TEXT,
            school TEXT,
            subject TEXT,
            class_grade TEXT,
            total_points REAL DEFAULT 0.0,
            attempts_count INTEGER DEFAULT 0,
            created_at TEXT
        )
        """
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS test_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            full_name TEXT,
            role TEXT,
            school TEXT,
            category TEXT,
            subject TEXT,
            attempt_mode TEXT,
            correct_count INTEGER,
            total_questions INTEGER,
            score REAL,
            max_score REAL,
            percent REAL,
            duration_sec INTEGER DEFAULT 0,
            ai_summary TEXT,
            cert_code TEXT,
            created_at TEXT
        )
        """
    )

    cur.execute("PRAGMA table_info(test_results)")
    existing_cols = {row[1] for row in cur.fetchall()}
    if "duration_sec" not in existing_cols:
        cur.execute("ALTER TABLE test_results ADD COLUMN duration_sec INTEGER DEFAULT 0")
    if "ai_summary" not in existing_cols:
        cur.execute("ALTER TABLE test_results ADD COLUMN ai_summary TEXT DEFAULT ''")

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS questions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT,
            subject TEXT,
            difficulty TEXT,
            question_text TEXT,
            opt_a TEXT,
            opt_b TEXT,
            opt_c TEXT,
            opt_d TEXT,
            correct_opt TEXT,
            weight REAL DEFAULT 1.0,
            time_sec INTEGER DEFAULT 60
        )
        """
    )

    conn.commit()
    seed_questions_if_empty(conn)
    conn.close()


def _distribute_options(correct_text: str, wrong_texts: list[str], seed_key: int):
    """To'g'ri va noto'g'ri variantlarni A, B, C, D o'rinlariga muvozanatli taqsimlaydi."""
    letters = ["A", "B", "C", "D"]
    target_idx = (seed_key * 7 + 3) % 4
    correct_letter = letters[target_idx]

    rotated_wrong = wrong_texts[:]
    shift = seed_key % len(rotated_wrong)
    rotated_wrong = rotated_wrong[shift:] + rotated_wrong[:shift]

    slots = [""] * 4
    slots[target_idx] = correct_text
    w_i = 0
    for i in range(4):
        if i != target_idx:
            slots[i] = rotated_wrong[w_i]
            w_i += 1

    return slots[0], slots[1], slots[2], slots[3], correct_letter


def _make_clean_question_bank(
    category: str,
    subject: str,
    count: int,
    difficulty: str,
    weight: float,
    time_sec: int,
    is_pedagogy: bool = False,
):
    """Berilgan fan va bo'lim uchun savollar ro'yxatini shakllantiradi."""
    rows = []
    source_pool = REAL_PEDAGOGY_ITEMS if is_pedagogy else REAL_SUBJECT_ITEMS.get(subject, [])

    for idx in range(1, count + 1):
        if source_pool:
            base_q, correct_ans, wrong_ans = source_pool[(idx - 1) % len(source_pool)]
            q_text = f"{idx}. {base_q}"
            if idx > len(source_pool):
                q_text = f"{idx}. [{subject} — {idx}-savol] {base_q}"
        else:
            q_text = f"{idx}. {subject} fani bo'yicha nazariy va amaliy bilimlarni tekshiruvchi {idx}-savol."
            correct_ans = f"{subject} fanining asosiy qonuniyatiga mos to'g'ri javob"
            wrong_ans = [
                f"{subject} fanidagi boshqa mavzuga oid chalg'ituvchi javob",
                "Shartdagi kattaliklar teskari olingan noto'g'ri javob",
                "Qisman to'g'ri, ammo yakuniy xulosasi xato javob",
            ]

        seed_val = sum(ord(ch) for ch in f"{category}:{subject}:{idx}") + idx
        opt_a, opt_b, opt_c, opt_d, correct_opt = _distribute_options(correct_ans, wrong_ans, seed_val)

        rows.append(
            (
                category,
                subject,
                difficulty,
                q_text,
                opt_a,
                opt_b,
                opt_c,
                opt_d,
                correct_opt,
                weight,
                time_sec,
            )
        )
    return rows


def seed_questions_if_empty(conn):
    """Savollar bazasi bo'sh bo'lsa yoki versiyasi yangilangan bo'lsa bazani to'ldiradi."""
    cur = conn.cursor()
    cur.execute("SELECT m_val FROM meta_info WHERE m_key = 'q_bank_version'")
    ver_row = cur.fetchone()
    current_ver = int(ver_row[0]) if ver_row and str(ver_row[0]).isdigit() else 0

    cur.execute("SELECT COUNT(*) FROM questions")
    existing_count = cur.fetchone()[0]

    if existing_count > 0 and current_ver >= QUESTION_BANK_VERSION:
        cur.execute("SELECT COUNT(DISTINCT correct_opt) FROM questions")
        if cur.fetchone()[0] > 1:
            return

    cur.execute("DELETE FROM questions")
    conn.commit()

    all_rows = []
    for subj in SUBJECTS:
        diff_label, base_sec = SUBJECT_DIFFICULTY[subj]

        all_rows.extend(
            _make_clean_question_bank("attestation_subject", subj, 40, diff_label, 2.0, base_sec, is_pedagogy=False)
        )
        all_rows.extend(
            _make_clean_question_bank("attestation_pedagogy", subj, 10, diff_label, 2.0, 60, is_pedagogy=True)
        )
        all_rows.extend(
            _make_clean_question_bank("qualification_subject", subj, 20, diff_label, 1.0, base_sec, is_pedagogy=False)
        )
        all_rows.extend(
            _make_clean_question_bank("qualification_method", subj, 5, diff_label, 1.0, 60, is_pedagogy=True)
        )
        all_rows.extend(
            _make_clean_question_bank("teacher_dtm", subj, 30, diff_label, 1.0, base_sec, is_pedagogy=False)
        )
        all_rows.extend(
            _make_clean_question_bank("abitur_main", subj, 30, diff_label, 3.1, base_sec, is_pedagogy=False)
        )
        all_rows.extend(
            _make_clean_question_bank("abitur_compulsory", subj, 10, diff_label, 2.1, 60, is_pedagogy=False)
        )
        all_rows.extend(
            _make_clean_question_bank("olympiad", subj, 10, diff_label, 0.9, max(45, base_sec - 15), is_pedagogy=False)
        )
        all_rows.extend(
            _make_clean_question_bank("olympiad", subj, 10, diff_label, 1.5, base_sec, is_pedagogy=False)
        )
        all_rows.extend(
            _make_clean_question_bank("olympiad", subj, 10, diff_label, 2.6, base_sec + 25, is_pedagogy=False)
        )

    cur.executemany(
        """
        INSERT INTO questions (
            category, subject, difficulty, question_text,
            opt_a, opt_b, opt_c, opt_d, correct_opt, weight, time_sec
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        all_rows,
    )
    cur.execute(
        "INSERT OR REPLACE INTO meta_info (m_key, m_val) VALUES ('q_bank_version', ?)",
        (str(QUESTION_BANK_VERSION),),
    )
    conn.commit()


def get_user(user_id: int):
    """Foydalanuvchi profilini bazadan oladi; SUPER_ADMIN_ID bo'lsa rolini admin qilib sinxronlaydi."""
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
    row = cur.fetchone()
    conn.close()
    if row and SUPER_ADMIN_ID and int(user_id) == int(SUPER_ADMIN_ID) and row[2] != "admin":
        conn = get_conn()
        cur = conn.cursor()
        cur.execute("UPDATE users SET role = 'admin' WHERE user_id = ?", (user_id,))
        conn.commit()
        conn.close()
        row = (row[0], row[1], "admin", row[3], row[4], row[5], row[6], row[7], row[8])
    return row


def upsert_user(user_id: int, full_name: str, role: str, school: str, subject: str, class_grade: str = "-"):
    """Foydalanuvchi ma'lumotlarini bazaga qo'shadi yoki yangilaydi."""
    conn = get_conn()
    cur = conn.cursor()
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cur.execute("SELECT user_id FROM users WHERE user_id = ?", (user_id,))
    exists = cur.fetchone()
    if exists:
        cur.execute(
            """
            UPDATE users
            SET full_name = ?, role = ?, school = ?, subject = ?, class_grade = ?
            WHERE user_id = ?
            """,
            (full_name, role, school, subject, class_grade, user_id),
        )
    else:
        cur.execute(
            """
            INSERT INTO users (user_id, full_name, role, school, subject, class_grade, total_points, attempts_count, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 0.0, 0, ?)
            """,
            (user_id, full_name, role, school, subject, class_grade, now),
        )
    conn.commit()
    conn.close()


def has_previous_attempt(user_id: int, category: str, subject: str) -> bool:
    """Foydalanuvchi ushbu bo'lim va fandan avval test ishlaganini tekshiradi."""
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "SELECT COUNT(*) FROM test_results WHERE user_id = ? AND category = ? AND subject = ?",
        (user_id, category, subject),
    )
    cnt = cur.fetchone()[0]
    conn.close()
    return cnt > 0


def format_duration(seconds: int) -> str:
    """Sekundlarni o'qishga qulay soat/daqiqa/soniya ko'rinishiga keltiradi."""
    sec = max(0, int(seconds or 0))
    mins, rem = divmod(sec, 60)
    hrs, mins = divmod(mins, 60)
    if hrs > 0:
        return f"{hrs} soat {mins} daq {rem} son"
    if mins > 0:
        return f"{mins} daq {rem} son"
    return f"{rem} soniya"


def ai_analyze_attempt(
    full_name: str,
    role: str,
    school: str,
    title: str,
    subject: str,
    correct_count: int,
    total_questions: int,
    score: float,
    max_score: float,
    percent: float,
    duration_sec: int,
    attempt_mode: str,
):
    """Har bir test jarayonini vaqt, tezlik, foiz va anomal signallar bo'yicha SI tahlil qiladi."""
    sec_per_q = round(duration_sec / total_questions, 1) if total_questions > 0 else 0.0
    _, recommended_sec_per_q = SUBJECT_DIFFICULTY.get(subject, ("Standart", 70))

    if percent >= 90:
        level_tag = "A'lo daraja (Yuqori o'zlashtirish)"
    elif percent >= 80:
        level_tag = "Sertifikat darajasi (Mustahkam bilim)"
    elif percent >= 60:
        level_tag = "Qoniqarli / O'rta daraja (Mavzularni mustahkamlash zarur)"
    else:
        level_tag = "Past ko'rsatkich (Baza va metodika ustida ishlash kerak)"

    if total_questions > 0 and duration_sec < total_questions * 3:
        pace_tag = f"⚠️ Juda tezkor ({sec_per_q} son/savol — shoshqaloqlik yoki tasodifiy bosish ehtimoli)"
    elif sec_per_q <= recommended_sec_per_q:
        pace_tag = f"⚡ Optimal sur'at ({sec_per_q} son/savol; tavsiya: {recommended_sec_per_q} son/savol)"
    else:
        pace_tag = f"🐢 Sekinroq sur'at ({sec_per_q} son/savol; tavsiya: {recommended_sec_per_q} son/savol)"

    anomaly_note = ""
    if "MASHQ" in attempt_mode.upper():
        anomaly_note = " | ℹ️ Qayta urinish (mashq) sifatida qayd etildi."
    elif total_questions >= 10 and duration_sec < 15 and percent >= 70:
        anomaly_note = " | 🚨 Diqqat: Juda qisqa vaqtda yuqori natija — nazoratga olish tavsiya etiladi."

    ai_text = (
        f"🤖 <b>SI Tahlil:</b> {esc(full_name)} ({esc(role)}, {esc(school)}) — <b>{esc(title)}</b>\n"
        f"• Vaqt sarfi: <b>{esc(format_duration(duration_sec))}</b> ({esc(pace_tag)})\n"
        f"• Natija: <b>{correct_count}/{total_questions}</b> to'g'ri | <b>{score:.1f}/{max_score:.1f}</b> ball (<b>{percent:.1f}%</b>)\n"
        f"• Baho xulosasi: <b>{esc(level_tag)}</b>{esc(anomaly_note)}"
    )
    return ai_text, level_tag, pace_tag


def build_ai_admin_report(limit: int = 12) -> str:
    """Admin uchun SI tahlil hisobotini tuzadi."""
    conn = get_conn()
    cur = conn.cursor()

    cur.execute(
        """
        SELECT COUNT(*), COALESCE(AVG(duration_sec), 0), COALESCE(AVG(percent), 0),
               SUM(CASE WHEN percent >= 80 THEN 1 ELSE 0 END)
        FROM test_results
        """
    )
    total_tests, avg_dur, avg_pct, cert_cnt = cur.fetchone()
    total_tests = total_tests or 0
    avg_dur = int(round(avg_dur or 0))
    avg_pct = round(float(avg_pct or 0.0), 1)
    cert_cnt = cert_cnt or 0

    cur.execute(
        """
        SELECT full_name, role, school, category, subject, correct_count,
               total_questions, score, max_score, percent, duration_sec,
               attempt_mode, ai_summary, created_at
        FROM test_results
        ORDER BY id DESC LIMIT ?
        """,
        (limit,),
    )
    recent_rows = cur.fetchall()

    cur.execute(
        """
        SELECT school, COUNT(*) AS cnt, ROUND(AVG(percent), 1) AS avg_p, ROUND(AVG(duration_sec), 0) AS avg_d
        FROM test_results
        GROUP BY school
        ORDER BY avg_p DESC, cnt DESC
        LIMIT 5
        """
    )
    top_schools = cur.fetchall()

    cur.execute(
        """
        SELECT subject, COUNT(*) AS cnt, ROUND(AVG(percent), 1) AS avg_p
        FROM test_results
        GROUP BY subject
        ORDER BY avg_p ASC
        LIMIT 3
        """
    )
    weak_subjects = cur.fetchall()
    conn.close()

    if total_tests == 0:
        return (
            "🤖 <b>SI TAHLIL MARKAZI (ADMIN)</b>\n\n"
            "Hozircha bazada tahlil qilinadigan test jarayonlari mavjud emas."
        )

    lines = [
        "🤖 <b>SUN'IY INTELLEKT — JARAYONLAR TAHLILI (ADMIN)</b>\n",
        f"📊 Jami tahlil qilingan testlar: <b>{total_tests} ta</b>",
        f"⏱ O'rtacha test ishlash vaqti: <b>{esc(format_duration(avg_dur))}</b>",
        f"📈 O'rtacha o'zlashtirish: <b>{avg_pct}%</b> | 🏅 80%+ natijalar: <b>{cert_cnt} ta</b>\n",
    ]

    if top_schools:
        lines.append("🏫 <b>Eng yuqori o'rtacha foiz ko'rsatgan maktablar:</b>")
        for sch, cnt, ap, ad in top_schools:
            lines.append(f"• {esc(sch)}: <b>{ap}%</b> ({cnt} test, o'rtacha {esc(format_duration(int(ad or 0)))})")
        lines.append("")

    if weak_subjects:
        lines.append("📉 <b>Qo'shimcha metodik yordam talab etuvchi fanlar (SI tavsiyasi):</b>")
        for subj, cnt, ap in weak_subjects:
            lines.append(f"• {esc(subj)}: o'rtacha <b>{ap}%</b> ({cnt} test)")
        lines.append("")

    lines.append(f"📝 <b>Oxirgi {len(recent_rows)} ta test jarayoni tafsiloti:</b>")
    for name, role, sch, _cat, subj, corr, tot, sc, mx, pct, dur, mode, ai_sum, dt in recent_rows:
        if ai_sum:
            lines.append(f"\n{ai_sum}\n🕒 Sana: <i>{esc(dt)}</i>")
        else:
            lines.append(
                f"\n• <b>{esc(name)}</b> ({esc(role)}, {esc(sch)}) — <b>{esc(subj)}</b>\n"
                f"  Natija: <b>{corr}/{tot}</b> ({sc}/{mx} ball, <b>{pct}%</b>) | Vaqt: <b>{esc(format_duration(dur))}</b> | {esc(mode)} | <i>{esc(dt)}</i>"
            )

    full_report = "\n".join(lines)
    if len(full_report) > 3950:
        full_report = full_report[:3920] + "\n\n<i>... (To'liq jadvalni Excel Hisobot orqali yuklab oling)</i>"
    return full_report


def build_full_admin_statistics() -> str:
    """Admin uchun barcha foydalanuvchilar, testlar, vaqt va reyting statistikasini tuzadi."""
    conn = get_conn()
    cur = conn.cursor()

    cur.execute("SELECT COUNT(*) FROM users")
    total_users = cur.fetchone()[0] or 0

    cur.execute("SELECT role, COUNT(*) FROM users GROUP BY role")
    role_counts = {r[0]: r[1] for r in cur.fetchall()}

    cur.execute("SELECT COUNT(DISTINCT school) FROM users WHERE school IS NOT NULL AND school != ''")
    active_schools = cur.fetchone()[0] or 0

    cur.execute("SELECT COUNT(*) FROM questions")
    total_questions = cur.fetchone()[0] or 0

    cur.execute(
        """
        SELECT COUNT(*), COALESCE(AVG(score), 0), COALESCE(AVG(percent), 0),
               COALESCE(SUM(duration_sec), 0), COALESCE(AVG(duration_sec), 0),
               SUM(CASE WHEN percent >= 80 THEN 1 ELSE 0 END)
        FROM test_results
        """
    )
    res_cnt, avg_score, avg_pct, sum_dur, avg_dur, cert_cnt = cur.fetchone()
    res_cnt = res_cnt or 0
    avg_score = round(float(avg_score or 0.0), 2)
    avg_pct = round(float(avg_pct or 0.0), 1)
    sum_dur = int(sum_dur or 0)
    avg_dur = int(round(avg_dur or 0))
    cert_cnt = cert_cnt or 0

    cur.execute(
        """
        SELECT full_name, school, subject, total_points, attempts_count
        FROM users
        ORDER BY total_points DESC
        LIMIT 5
        """
    )
    top_users = cur.fetchall()

    cur.execute(
        """
        SELECT school, COUNT(*) AS u_cnt, COALESCE(SUM(total_points), 0.0) AS pts
        FROM users
        GROUP BY school
        ORDER BY pts DESC
        LIMIT 5
        """
    )
    top_schools = cur.fetchall()

    cur.execute(
        """
        SELECT subject, COUNT(*) AS t_cnt, ROUND(AVG(percent), 1) AS avg_p
        FROM test_results
        GROUP BY subject
        ORDER BY t_cnt DESC, avg_p DESC
        LIMIT 5
        """
    )
    top_subjects = cur.fetchall()
    conn.close()

    lines = [
        "📊 <b>ADMIN — BARCHA STATISTIK MA'LUMOTLAR</b>\n",
        "👥 <b>Foydalanuvchilar statistikasi:</b>",
        f"• Jami ro'yxatdan o'tganlar: <b>{total_users} nafar</b>",
        f"• O'quvchilar: <b>{role_counts.get('oquvchi', 0)} nafar</b>",
        f"• O'qituvchilar: <b>{role_counts.get('oqituvchi', 0)} nafar</b>",
        f"• Direktorlar: <b>{role_counts.get('direktor', 0)} nafar</b>",
        f"• Faol maktablar: <b>{active_schools} / 33</b>\n",
        "📝 <b>Testlar va natijalar statistikasi:</b>",
        f"• Bazadagi jami savollar: <b>{total_questions} ta</b>",
        f"• Ishlangan testlar soni: <b>{res_cnt} ta</b>",
        f"• O'rtacha ball: <b>{avg_score}</b> | O'rtacha o'zlashtirish: <b>{avg_pct}%</b>",
        f"• Sertifikat (80%+) olganlar: <b>{cert_cnt} ta</b>",
        f"• Umumiy sarflangan vaqt: <b>{esc(format_duration(sum_dur))}</b>",
        f"• O'rtacha 1 ta test vaqti: <b>{esc(format_duration(avg_dur))}</b>\n",
    ]

    if top_users:
        lines.append("🏆 <b>TOP-5 Eng yuqori ball to'plagan foydalanuvchilar:</b>")
        for idx, (u_name, u_sch, u_subj, u_pts, u_att) in enumerate(top_users, start=1):
            lines.append(
                f"{idx}. <b>{esc(u_name)}</b> ({esc(u_sch)}, {esc(u_subj)}) — <b>{round(float(u_pts or 0), 2)}</b> ball ({u_att} urinish)"
            )
        lines.append("")

    if top_schools:
        lines.append("🏫 <b>TOP-5 Maktablar (reyting bali bo'yicha):</b>")
        for idx, (s_name, s_users, s_pts) in enumerate(top_schools, start=1):
            lines.append(f"{idx}. <b>{esc(s_name)}</b> — <b>{round(float(s_pts or 0), 2)}</b> ball ({s_users} foydalanuvchi)")
        lines.append("")

    if top_subjects:
        lines.append("📚 <b>Eng ko'p ishlangan fanlar:</b>")
        for subj_name, t_cnt, avg_p in top_subjects:
            lines.append(f"• <b>{esc(subj_name)}</b>: {t_cnt} ta test (o'rtacha <b>{avg_p}%</b>)")

    text = "\n".join(lines)
    if len(text) > 3950:
        text = text[:3920] + "\n\n<i>... (Batafsil ma'lumotlar Excel Hisobotda)</i>"
    return text


def record_test_result(
    user_id: int,
    full_name: str,
    role: str,
    school: str,
    category: str,
    subject: str,
    title: str,
    correct_count: int,
    total_questions: int,
    score: float,
    max_score: float,
    duration_sec: int,
):
    """Test natijasini va SI tahlilini bazaga saqlaydi."""
    first_time = not has_previous_attempt(user_id, category, subject)
    attempt_mode = "ASOSIY (Reytingga kiradi)" if first_time else "MASHQ (Qayta urinish)"
    percent = round((score / max_score) * 100.0, 1) if max_score > 0 else 0.0
    cert_code = f"KRM-{uuid.uuid4().hex[:8].upper()}" if percent >= 80.0 else ""

    ai_summary, level_tag, pace_tag = ai_analyze_attempt(
        full_name=full_name,
        role=role,
        school=school,
        title=title,
        subject=subject,
        correct_count=correct_count,
        total_questions=total_questions,
        score=score,
        max_score=max_score,
        percent=percent,
        duration_sec=duration_sec,
        attempt_mode=attempt_mode,
    )

    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO test_results (
            user_id, full_name, role, school, category, subject,
            attempt_mode, correct_count, total_questions, score, max_score,
            percent, duration_sec, ai_summary, cert_code, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            full_name,
            role,
            school,
            category,
            subject,
            attempt_mode,
            correct_count,
            total_questions,
            score,
            max_score,
            percent,
            duration_sec,
            ai_summary,
            cert_code,
            now,
        ),
    )

    if first_time:
        cur.execute(
            """
            UPDATE users
            SET total_points = COALESCE(total_points, 0.0) + ?,
                attempts_count = COALESCE(attempts_count, 0) + 1
            WHERE user_id = ?
            """,
            (score, user_id),
        )

    conn.commit()
    conn.close()
    return first_time, attempt_mode, percent, cert_code, ai_summary, level_tag, pace_tag


def _load_font(size: int, bold: bool = False):
    """Sertifikat rasmi uchun shrift yuklaydi."""
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "arialbd.ttf" if bold else "arial.ttf",
    ]
    for path in candidates:
        try:
            if os.path.exists(path):
                return ImageFont.truetype(path, size=size)
        except Exception:
            pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def generate_certificate_image(
    full_name: str,
    school: str,
    title_text: str,
    subject: str,
    score: float,
    max_score: float,
    percent: float,
    cert_code: str,
) -> bytes:
    """80%+ natija uchun QR kodli sertifikat rasmini yaratadi."""
    w, h = 1280, 860
    img = Image.new("RGB", (w, h), (248, 250, 252))
    draw = ImageDraw.Draw(img)

    draw.rectangle([24, 24, w - 24, h - 24], outline=(15, 52, 96), width=8)
    draw.rectangle([42, 42, w - 42, h - 42], outline=(201, 162, 39), width=3)
    draw.rectangle([42, 42, w - 42, 165], fill=(15, 52, 96))

    f_banner = _load_font(28, bold=True)
    f_cert_title = _load_font(46, bold=True)
    f_sub = _load_font(22, bold=False)
    f_name = _load_font(40, bold=True)
    f_info = _load_font(24, bold=False)
    f_small = _load_font(18, bold=False)

    draw.text((w // 2, 85), "KARMANA TUMANI TA'LIM SIFATINI OSHIRISH PLATFORMASI", fill=(255, 255, 255), font=f_banner, anchor="mm")
    draw.text((w // 2, 132), "RASMIY ELEKTRON SERTIFIKAT", fill=(250, 204, 21), font=f_sub, anchor="mm")

    draw.text((w // 2, 235), "SERTIFIKAT", fill=(15, 52, 96), font=f_cert_title, anchor="mm")
    draw.text((w // 2, 290), "Ushbu sertifikat bilan taqdirlanadi:", fill=(71, 85, 105), font=f_sub, anchor="mm")

    draw.text((w // 2, 355), full_name, fill=(15, 23, 42), font=f_name, anchor="mm")
    draw.line([260, 392, w - 260, 392], fill=(201, 162, 39), width=3)

    draw.text((w // 2, 445), f"Muassasa: {school}", fill=(30, 41, 59), font=f_info, anchor="mm")
    draw.text((w // 2, 490), f"Yo'nalish: {title_text} — {subject}", fill=(30, 41, 59), font=f_info, anchor="mm")
    draw.text(
        (w // 2, 540),
        f"Natija: {score:.1f} / {max_score:.1f} ball ({percent:.1f}%)",
        fill=(22, 101, 52),
        font=_load_font(28, bold=True),
        anchor="mm",
    )

    date_str = datetime.datetime.now().strftime("%Y-%m-%d")
    draw.text((110, 680), f"Sertifikat kodi: {cert_code}", fill=(15, 52, 96), font=_load_font(22, bold=True), anchor="lm")
    draw.text((110, 720), f"Berilgan sana: {date_str}", fill=(71, 85, 105), font=f_small, anchor="lm")
    draw.text((110, 755), "Karmana tumani ta'lim nazorati va metodik markazi", fill=(71, 85, 105), font=f_small, anchor="lm")

    qr = qrcode.QRCode(box_size=5, border=2)
    qr.add_data(f"KARMANA-CERT|{cert_code}|{full_name}|{school}|{subject}|{percent}%")
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="black", back_color="white").convert("RGB").resize((165, 165))
    img.paste(qr_img, (w - 255, 635))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf.getvalue()


def generate_excel_report() -> bytes:
    """1-33 maktablar reytingi, foydalanuvchilar va test natijalari bo'yicha Excel fayl yaratadi."""
    conn = get_conn()
    cur = conn.cursor()

    wb = openpyxl.Workbook()
    ws_schools = wb.active
    ws_schools.title = "1-33 Maktablar Reytingi"

    header_fill = PatternFill(start_color="0F3460", end_color="0F3460", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True, size=11)
    thin_side = Side(style="thin", color="CBD5E1")
    border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    school_headers = ["O'rin", "Maktab", "Foydalanuvchilar soni", "Test urinishlari", "Jami reyting balli", "O'rtacha ball"]
    ws_schools.append(school_headers)
    for cell in ws_schools[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = border

    cur.execute("SELECT school, COUNT(*), COALESCE(SUM(attempts_count), 0), COALESCE(SUM(total_points), 0.0) FROM users GROUP BY school")
    stats_map = {r[0]: (r[1], r[2], round(float(r[3]), 2)) for r in cur.fetchall()}

    ranked_schools = []
    for s in SCHOOLS:
        u_cnt, a_cnt, pts = stats_map.get(s, (0, 0, 0.0))
        avg_pts = round(pts / u_cnt, 2) if u_cnt > 0 else 0.0
        ranked_schools.append((s, u_cnt, a_cnt, pts, avg_pts))

    ranked_schools.sort(key=lambda x: x[3], reverse=True)
    for idx, (s, u_cnt, a_cnt, pts, avg_pts) in enumerate(ranked_schools, start=1):
        row = [idx, s, u_cnt, a_cnt, pts, avg_pts]
        ws_schools.append(row)
        for col_idx in range(1, len(row) + 1):
            c = ws_schools.cell(row=idx + 1, column=col_idx)
            c.border = border
            c.alignment = Alignment(horizontal="center" if col_idx != 2 else "left", vertical="center")

    ws_users = wb.create_sheet(title="Foydalanuvchilar")
    u_headers = ["ID", "Ism-familiya", "Rol", "Maktab", "Asosiy fan", "Sinf", "Reyting ball", "Urinishlar"]
    ws_users.append(u_headers)
    for cell in ws_users[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = border

    cur.execute(
        """
        SELECT user_id, full_name, role, school, subject, class_grade, total_points, attempts_count
        FROM users
        ORDER BY total_points DESC
        """
    )
    for r_idx, r in enumerate(cur.fetchall(), start=2):
        ws_users.append(list(r))
        for c_idx in range(1, len(r) + 1):
            cell = ws_users.cell(row=r_idx, column=c_idx)
            cell.border = border

    ws_res = wb.create_sheet(title="Test Natijalari")
    res_headers = [
        "Ism-familiya", "Rol", "Maktab", "Bo'lim", "Fan",
        "Rejim", "To'g'ri", "Jami savol", "Ball", "Maks ball", "Foiz (%)",
        "Sarflangan vaqt", "SI bahosi", "Sertifikat", "Sana"
    ]
    ws_res.append(res_headers)
    for cell in ws_res[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = border

    cur.execute(
        """
        SELECT full_name, role, school, category, subject, attempt_mode,
               correct_count, total_questions, score, max_score, percent,
               duration_sec, ai_summary, cert_code, created_at
        FROM test_results
        ORDER BY id DESC
        """
    )
    for r_idx, r in enumerate(cur.fetchall(), start=2):
        row_vals = list(r)
        row_vals[11] = format_duration(int(row_vals[11] or 0))
        ws_res.append(row_vals)
        for c_idx in range(1, len(row_vals) + 1):
            cell = ws_res.cell(row=r_idx, column=c_idx)
            cell.border = border

    for ws in wb.worksheets:
        for col in ws.columns:
            max_len = max(len(str(cell.value or "")) for cell in col)
            ws.column_dimensions[col[0].column_letter].width = min(max(max_len + 4, 12), 42)

    conn.close()
    out = io.BytesIO()
    wb.save(out)
    out.seek(0)
    return out.getvalue()


class RegState(StatesGroup):
    waiting_role = State()
    waiting_school = State()
    waiting_subject = State()
    waiting_class = State()
    waiting_fullname = State()


class TestState(StatesGroup):
    active = State()


def _is_admin_user(user_id: int) -> bool:
    """Foydalanuvchi administrator ekanligini tekshiradi."""
    if SUPER_ADMIN_ID and int(user_id) == int(SUPER_ADMIN_ID):
        return True
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT role FROM users WHERE user_id = ?", (user_id,))
    row = cur.fetchone()
    conn.close()
    return bool(row and row[0] == "admin")


def main_menu_keyboard(user_id: int) -> ReplyKeyboardMarkup:
    """Asosiy menyuni qaytaradi; O'qituvchi va Direktor tugmalari HTTPS URL sozlanganda to'g'ridan-to'g'ri WebApp ochadi."""
    teacher_url = get_teacher_webapp_url()
    director_url = get_director_webapp_url()

    teacher_btn = (
        KeyboardButton(text="👨‍🏫 O'qituvchiman", web_app=WebAppInfo(url=teacher_url))
        if teacher_url.startswith("https://")
        else KeyboardButton(text="👨‍🏫 O'qituvchiman")
    )
    director_btn = (
        KeyboardButton(text="🏫 Maktab direktoriman", web_app=WebAppInfo(url=director_url))
        if director_url.startswith("https://")
        else KeyboardButton(text="🏫 Maktab direktoriman")
    )

    rows = [
        [KeyboardButton(text="🎓 O'quvchiman"), teacher_btn],
        [KeyboardButton(text="🏅 Fan olimpiadalari"), KeyboardButton(text="🏆 TOP-10 Liderlar")],
        [KeyboardButton(text="👨‍🔬 Olimlar (3D Galereya)"), director_btn],
        [KeyboardButton(text="👤 Profilim"), KeyboardButton(text="🔄 Qayta ro'yxatdan o'tish")],
    ]
    if _is_admin_user(user_id):
        rows.append([KeyboardButton(text="🛡 Admin")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_panel_keyboard() -> ReplyKeyboardMarkup:
    """Admin nazorat paneli klaviaturasini qaytaradi."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📊 Barcha Statistika (Admin)"), KeyboardButton(text="🤖 SI Tahlil (Admin)")],
            [KeyboardButton(text="📊 Excel Hisobot (Admin)"), KeyboardButton(text="🏫 1-33 Maktablar Reytingi")],
            [KeyboardButton(text="⬅️ Asosiy menyu")],
        ],
        resize_keyboard=True,
    )


def student_menu_keyboard() -> ReplyKeyboardMarkup:
    """O'quvchi menyusini qaytaradi."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🎯 Abituriyent shtabi (Blok test)")],
            [KeyboardButton(text="🏅 Fan olimpiadalari"), KeyboardButton(text="🏆 TOP-10 Liderlar")],
            [KeyboardButton(text="⬅️ Asosiy menyu")],
        ],
        resize_keyboard=True,
    )


def teacher_menu_keyboard() -> ReplyKeyboardMarkup:
    """O'qituvchi menyusini qaytaradi."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📜 Attestatsiyaga tayyorlanamiz")],
            [KeyboardButton(text="📚 Malaka oshirish va Metodika testlari")],
            [KeyboardButton(text="🎯 O'z fanimdan DTM testlari")],
            [KeyboardButton(text="⬅️ Asosiy menyu")],
        ],
        resize_keyboard=True,
    )


def subjects_inline_keyboard(prefix: str) -> InlineKeyboardMarkup:
    """Fanlar ro'yxati uchun inline tugmalar yaratadi."""
    buttons = []
    for i in range(0, len(SUBJECTS), 2):
        row = [InlineKeyboardButton(text=SUBJECTS[i], callback_data=f"{prefix}:{i}")]
        if i + 1 < len(SUBJECTS):
            row.append(InlineKeyboardButton(text=SUBJECTS[i + 1], callback_data=f"{prefix}:{i + 1}"))
        buttons.append(row)
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def schools_inline_keyboard(prefix: str = "reg_sch") -> InlineKeyboardMarkup:
    """1-33 maktablar uchun inline tugmalar yaratadi."""
    buttons = []
    for i in range(0, len(SCHOOLS), 3):
        row = []
        for j in range(3):
            if i + j < len(SCHOOLS):
                idx = i + j
                row.append(InlineKeyboardButton(text=SCHOOLS[idx], callback_data=f"{prefix}:{idx}"))
        buttons.append(row)
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def _fetch_questions_with_fallback(cur, category: str, subject: str, limit: int):
    """Kerakli savollarni bazadan oladi, yetishmasa shu fan bo'yicha to'ldiradi."""
    cur.execute(
        """
        SELECT question_text, opt_a, opt_b, opt_c, opt_d, correct_opt, weight, time_sec, difficulty
        FROM questions WHERE category = ? AND subject = ?
        ORDER BY id ASC LIMIT ?
        """,
        (category, subject, limit),
    )
    rows = list(cur.fetchall())
    if len(rows) < limit:
        cur.execute(
            """
            SELECT question_text, opt_a, opt_b, opt_c, opt_d, correct_opt, weight, time_sec, difficulty
            FROM questions WHERE subject = ?
            ORDER BY id ASC LIMIT ?
            """,
            (subject, limit - len(rows)),
        )
        rows.extend(cur.fetchall())
    return rows[:limit]


def build_test_session(mode: str, subject: str):
    """Tanlangan rejim va fan bo'yicha test sessiyasini yaratadi."""
    conn = get_conn()
    cur = conn.cursor()
    questions = []
    title = ""
    category = mode

    if mode == "attestation":
        title = f"Attestatsiya testi — {subject}"
        subj_q = _fetch_questions_with_fallback(cur, "attestation_subject", subject, 40)
        ped_q = _fetch_questions_with_fallback(cur, "attestation_pedagogy", subject, 10)
        questions = subj_q + ped_q

    elif mode == "qualification":
        title = f"Malaka oshirish va Metodika — {subject}"
        q1 = _fetch_questions_with_fallback(cur, "qualification_subject", subject, 20)
        q2 = _fetch_questions_with_fallback(cur, "qualification_method", subject, 5)
        questions = q1 + q2

    elif mode == "teacher_dtm":
        title = f"DTM testi — {subject}"
        questions = _fetch_questions_with_fallback(cur, "teacher_dtm", subject, 30)

    elif mode == "abitur_block":
        title = f"Abituriyent blok testi — {subject}"
        others = [s for s in SUBJECTS if s != subject]
        main2 = others[0] if others else subject
        comp3 = others[1:4] if len(others) >= 4 else [subject, main2, subject]

        questions.extend(_fetch_questions_with_fallback(cur, "abitur_main", subject, 30))
        questions.extend(_fetch_questions_with_fallback(cur, "abitur_main", main2, 30))
        for c_subj in comp3:
            questions.extend(_fetch_questions_with_fallback(cur, "abitur_compulsory", c_subj, 10))

    elif mode == "olympiad":
        title = f"Fan olimpiadasi — {subject}"
        questions = _fetch_questions_with_fallback(cur, "olympiad", subject, 30)

    conn.close()
    max_score = round(sum(float(q[6]) for q in questions), 2)
    return {
        "title": title,
        "category": category,
        "subject": subject,
        "questions": questions,
        "index": 0,
        "correct_count": 0,
        "score": 0.0,
        "max_score": max_score,
        "started_at": time.time(),
        "skipped_indices": [],
        "pending_advance": False,
    }


def question_inline_keyboard(q_idx: int) -> InlineKeyboardMarkup:
    """Savolga javob berish, o'tkazish va yakunlash tugmalari."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="A", callback_data=f"ans:{q_idx}:A"),
                InlineKeyboardButton(text="B", callback_data=f"ans:{q_idx}:B"),
                InlineKeyboardButton(text="C", callback_data=f"ans:{q_idx}:C"),
                InlineKeyboardButton(text="D", callback_data=f"ans:{q_idx}:D"),
            ],
            [InlineKeyboardButton(text="⏭ Savolni o'tkazish", callback_data=f"skip:{q_idx}")],
            [InlineKeyboardButton(text="🛑 Testni yakunlash", callback_data="finish_test")],
        ]
    )


def answered_question_keyboard(chosen: str, correct: str) -> InlineKeyboardMarkup:
    """Javob berilgach natija belgisi va 'Keyingi savol' tugmasini ko'rsatadi."""
    opts = ["A", "B", "C", "D"]
    row = []
    for opt in opts:
        if opt == correct:
            label = f"🟢 {opt}"
        elif opt == chosen and chosen != correct:
            label = f"🔴 {opt}"
        else:
            label = opt
        row.append(InlineKeyboardButton(text=label, callback_data="noop"))
    return InlineKeyboardMarkup(
        inline_keyboard=[
            row,
            [InlineKeyboardButton(text="➡️ Keyingi savol", callback_data="next_q")],
        ]
    )


def _format_question_body(
    q_text: str,
    opt_a: str,
    opt_b: str,
    opt_c: str,
    opt_d: str,
    chosen: str | None = None,
    correct: str | None = None,
) -> str:
    """Savol va variantlarni HTML ko'rinishda formatlaydi."""
    options = {"A": opt_a, "B": opt_b, "C": opt_c, "D": opt_d}
    formatted_lines = []
    for key in ("A", "B", "C", "D"):
        val = esc(options[key])
        if chosen is not None and correct is not None:
            if key == correct:
                formatted_lines.append(f"🟢 <b>{key}) {val}</b>")
            elif key == chosen and chosen != correct:
                formatted_lines.append(f"🔴 <s>{key}) {val}</s>")
            else:
                formatted_lines.append(f"{key}) {val}")
        else:
            formatted_lines.append(f"{key}) {val}")

    status_line = ""
    if chosen is not None and correct is not None:
        if chosen == correct:
            status_line = f"\n\n🟢 <b>To'g'ri javob ({esc(correct)})!</b>"
        else:
            status_line = f"\n\n🔴 <b>Xato javob!</b> Siz <b>{esc(chosen)}</b> ni tanladingiz. To'g'ri javob: 🟢 <b>{esc(correct)}</b>"

    return f"{esc(q_text)}\n\n" + "\n".join(formatted_lines) + status_line


async def send_next_question(target_message: Message, state: FSMContext, edit_existing: bool = False):
    """Navbatdagi savolni yuboradi yoki mavjud xabarda yangilaydi."""
    data = await state.get_data()
    session = data.get("session")
    if not session:
        return

    idx = session["index"]
    questions = session.get("questions", [])
    total = len(questions)

    if idx >= total:
        await finalize_test(target_message, state, bot_instance=target_message.bot)
        return

    q_text, opt_a, opt_b, opt_c, opt_d, _correct, weight, _time_sec, diff = questions[idx]
    skipped_note = " (⏭ O'tkazilgan savol)" if session.get("skipped_indices") and idx in session["skipped_indices"] else ""

    header = (
        f"📌 <b>{esc(session['title'])}</b>\n"
        f"❓ Savol: <b>{idx + 1} / {total}</b>{esc(skipped_note)} | ⭐ Ball: <b>{esc(weight)}</b>\n"
        f"📊 Daraja: <i>{esc(diff)}</i>\n\n"
    )
    body = header + _format_question_body(q_text, opt_a, opt_b, opt_c, opt_d)
    kb = question_inline_keyboard(idx)

    if edit_existing:
        try:
            await target_message.edit_text(body, reply_markup=kb, parse_mode="HTML")
            return
        except Exception:
            pass

    await target_message.answer(body, reply_markup=kb, parse_mode="HTML")


async def finalize_test(target_message: Message, state: FSMContext, bot_instance: Bot | None = None):
    """Testni yakunlaydi, natijani saqlaydi, SI tahlilini adminga yuboradi va sertifikat beradi."""
    data = await state.get_data()
    session = data.get("session")
    await state.clear()

    if not session:
        await target_message.answer("Test yakunlandi.")
        return

    chat_id = target_message.chat.id
    user = get_user(chat_id)
    full_name = user[1] if user else (target_message.chat.full_name or "Foydalanuvchi")
    role = user[2] if user else "oquvchi"
    school = user[3] if user else "1-maktab"

    correct_count = session["correct_count"]
    total_questions = len(session["questions"])
    score = round(float(session["score"]), 2)
    max_score = round(float(session["max_score"]), 2)
    started_at = float(session.get("started_at", time.time()))
    duration_sec = max(1, int(round(time.time() - started_at)))

    _first_time, attempt_mode, percent, cert_code, ai_summary, level_tag, pace_tag = record_test_result(
        user_id=chat_id,
        full_name=full_name,
        role=role,
        school=school,
        category=session["category"],
        subject=session["subject"],
        title=session["title"],
        correct_count=correct_count,
        total_questions=total_questions,
        score=score,
        max_score=max_score,
        duration_sec=duration_sec,
    )

    summary = (
        f"🏁 <b>{esc(session['title'])} yakunlandi!</b>\n\n"
        f"👤 Ism-familiya: <b>{esc(full_name)}</b>\n"
        f"🏫 Maktab: <b>{esc(school)}</b>\n"
        f"📌 Rejim: <b>{esc(attempt_mode)}</b>\n"
        f"⏱ Sarflangan vaqt: <b>{esc(format_duration(duration_sec))}</b>\n"
        f"✅ To'g'ri javoblar: <b>{correct_count} / {total_questions}</b>\n"
        f"⭐ To'plangan ball: <b>{score} / {max_score}</b> (<b>{percent}%</b>)\n\n"
        f"🤖 <b>SI xulosasi:</b> {esc(level_tag)}\n"
        f"⚡ <b>Sur'at tahlili:</b> {esc(pace_tag)}"
    )
    await target_message.answer(summary, parse_mode="HTML", reply_markup=main_menu_keyboard(chat_id))

    active_bot = bot_instance or target_message.bot
    if SUPER_ADMIN_ID and active_bot:
        try:
            admin_notice = (
                f"🆕 <b>Yangi test jarayoni tahlil qilindi:</b>\n\n"
                f"{ai_summary}\n"
                f"📌 Rejim: <b>{esc(attempt_mode)}</b>"
            )
            await active_bot.send_message(SUPER_ADMIN_ID, admin_notice, parse_mode="HTML")
        except Exception:
            pass

    if percent >= 80.0 and cert_code:
        cert_bytes = generate_certificate_image(
            full_name=full_name,
            school=school,
            title_text=session["title"],
            subject=session["subject"],
            score=score,
            max_score=max_score,
            percent=percent,
            cert_code=cert_code,
        )
        await target_message.answer_photo(
            photo=BufferedInputFile(cert_bytes, filename=f"sertifikat_{cert_code}.png"),
            caption=(
                f"🎉 Tabriklaymiz! Siz <b>{percent}%</b> natija bilan yuqori ko'rsatkichga erishdingiz.\n"
                f"📜 Sertifikat raqami: <code>{esc(cert_code)}</code>"
            ),
            parse_mode="HTML",
        )


dp = Dispatcher(storage=MemoryStorage())


async def _start_registration_flow(message: Message, state: FSMContext):
    """Yangi ro'yxatdan o'tish jarayonini boshlaydi."""
    await state.clear()
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🎓 O'quvchi", callback_data="reg_role:oquvchi")],
            [InlineKeyboardButton(text="👨‍🏫 O'qituvchi", callback_data="reg_role:oqituvchi")],
            [InlineKeyboardButton(text="🏫 Maktab direktori", callback_data="reg_role:direktor")],
        ]
    )
    await state.set_state(RegState.waiting_role)
    await message.answer(
        "🇺🇿 <b>Karmana tumani ta'lim sifatini oshirish platformasi</b>\n\n"
        "Ro'yxatdan o'tish uchun avval rolingizni tanlang:",
        parse_mode="HTML",
        reply_markup=kb,
    )


@dp.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    """Botni ishga tushiradi va ro'yxatdan o'tish yoki menyuni ochadi."""
    await state.clear()
    uid = message.from_user.id
    user = get_user(uid)

    if _is_admin_user(uid):
        name_txt = user[1] if user else (message.from_user.full_name or "Administrator")
        school_txt = user[3] if user else "Tuman ta'lim bo'limi"
        await message.answer(
            f"👑 <b>Assalomu alaykum, Administrator ({esc(name_txt)})!</b>\n"
            f"🏫 Muassasa: <b>{esc(school_txt)}</b>\n"
            f"Asosiy menyuda <b>🛡 Admin</b> tugmasi faol.",
            parse_mode="HTML",
            reply_markup=main_menu_keyboard(uid),
        )
        return

    if user:
        await message.answer(
            f"Assalomu alaykum, <b>{esc(user[1])}</b> ({esc(user[3])})!\n"
            f"Karmana tumani ta'lim platformasiga xush kelibsiz.",
            parse_mode="HTML",
            reply_markup=main_menu_keyboard(uid),
        )
        return

    await _start_registration_flow(message, state)


@dp.message(F.text == "🔄 Qayta ro'yxatdan o'tish")
async def re_register_handler(message: Message, state: FSMContext):
    """Foydalanuvchi profil ma'lumotlarini qayta kiritishi uchun."""
    await _start_registration_flow(message, state)


@dp.message(Command("admin"))
async def cmd_admin(message: Message):
    """/admin buyrug'i orqali admin huquqini tekshiradi va panelni ochadi."""
    uid = message.from_user.id
    if not _is_admin_user(uid):
        await message.answer(
            "⛔ Ushbu bo'lim faqat administrator uchun.",
            parse_mode="HTML",
            reply_markup=main_menu_keyboard(uid),
        )
        return
    await open_admin_panel(message)


@dp.message(F.text.casefold() == "admin")
async def text_admin_command(message: Message):
    """Matn ko'rinishidagi 'Admin' buyrug'ini qayta ishlaydi."""
    await cmd_admin(message)


@dp.callback_query(F.data.startswith("reg_role:"))
async def reg_role_chosen(callback: CallbackQuery, state: FSMContext):
    """Ro'yxatdan o'tishda rol tanlashni FSM holatidan qat'i nazar ishlatadi."""
    role = callback.data.split(":", 1)[1]
    await state.update_data(role=role)
    await state.set_state(RegState.waiting_school)
    await callback.message.edit_text(
        "🏫 1–33 maktablardan o'zingizga tegishlisini tanlang:",
        reply_markup=schools_inline_keyboard("reg_sch"),
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("reg_sch:"))
async def reg_school_chosen(callback: CallbackQuery, state: FSMContext):
    """Ro'yxatdan o'tishda maktab tanlashni boshqaradi."""
    idx = int(callback.data.split(":", 1)[1])
    school = SCHOOLS[idx]
    data = await state.get_data()
    if "role" not in data:
        await state.update_data(role="oquvchi")
    await state.update_data(school=school)
    await state.set_state(RegState.waiting_subject)
    await callback.message.edit_text(
        f"Tanlangan maktab: <b>{esc(school)}</b>\n📚 Asosiy faningizni tanlang:",
        parse_mode="HTML",
        reply_markup=subjects_inline_keyboard("reg_subj"),
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("reg_subj:"))
async def reg_subject_chosen(callback: CallbackQuery, state: FSMContext):
    """Ro'yxatdan o'tishda fan tanlashni boshqaradi."""
    idx = int(callback.data.split(":", 1)[1])
    subject = SUBJECTS[idx]
    await state.update_data(subject=subject)
    data = await state.get_data()

    if data.get("role", "oquvchi") == "oquvchi":
        await state.set_state(RegState.waiting_class)
        await callback.message.edit_text("🎒 Sinfingizni kiriting (masalan: 11-A yoki 9-B):")
    else:
        await state.update_data(class_grade="-")
        await state.set_state(RegState.waiting_fullname)
        await callback.message.edit_text("✍️ Ism-familiyangizni to'liq kiriting (masalan: Azizbek Karimov):")
    await callback.answer()


@dp.message(RegState.waiting_class)
async def reg_class_entered(message: Message, state: FSMContext):
    await state.update_data(class_grade=message.text.strip())
    await state.set_state(RegState.waiting_fullname)
    await message.answer("✍️ Ism-familiyangizni to'liq kiriting (masalan: Madina Rustamova):")


@dp.message(RegState.waiting_fullname)
async def reg_fullname_entered(message: Message, state: FSMContext):
    full_name = message.text.strip()
    if len(full_name) < 3:
        await message.answer("Iltimos, ism-familiyangizni to'liq kiriting:")
        return

    data = await state.get_data()
    role = data.get("role", "oquvchi")
    if SUPER_ADMIN_ID and int(message.from_user.id) == int(SUPER_ADMIN_ID):
        role = "admin"
    school = data.get("school", "1-maktab")
    subject = data.get("subject", "Matematika")
    class_grade = data.get("class_grade", "-")

    upsert_user(message.from_user.id, full_name, role, school, subject, class_grade)
    await state.clear()

    await message.answer(
        f"✅ Ro'yxatdan o'tdingiz!\n\n"
        f"👤 Ism-familiya: <b>{esc(full_name)}</b>\n"
        f"🏫 Maktab: <b>{esc(school)}</b>\n"
        f"📚 Fan: <b>{esc(subject)}</b>",
        parse_mode="HTML",
        reply_markup=main_menu_keyboard(message.from_user.id),
    )


@dp.message(F.text == "⬅️ Asosiy menyu")
async def back_to_main(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Asosiy menyu:", reply_markup=main_menu_keyboard(message.from_user.id))


@dp.message(F.text == "👨‍🏫 O'qituvchiman")
async def open_teacher_menu(message: Message, state: FSMContext):
    await state.clear()
    teacher_url = get_teacher_webapp_url()
    if teacher_url.startswith("https://"):
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="🌐 O'qituvchi web platformasini ochish", web_app=WebAppInfo(url=teacher_url))]
            ]
        )
        await message.answer(
            "👨‍🏫 <b>O'qituvchilar web platformasi</b>\n"
            "Quyidagi tugma orqali platformani ochishingiz mumkin:",
            parse_mode="HTML",
            reply_markup=kb,
        )
        return
    await message.answer(
        "👨‍🏫 <b>O'qituvchilar bo'limi</b>\n"
        "Kerakli test bo'limini tanlang:",
        parse_mode="HTML",
        reply_markup=teacher_menu_keyboard(),
    )


@dp.message(F.text == "📜 Attestatsiyaga tayyorlanamiz")
async def choose_attestation_subject(message: Message):
    await message.answer(
        "📜 <b>Attestatsiyaga tayyorlanamiz</b>\n"
        "Fanni tanlang:",
        parse_mode="HTML",
        reply_markup=subjects_inline_keyboard("start_att"),
    )


@dp.message(F.text == "📚 Malaka oshirish va Metodika testlari")
async def choose_qual_subject(message: Message):
    await message.answer(
        "📚 <b>Malaka oshirish va Metodika testlari</b>\n"
        "Fanni tanlang:",
        parse_mode="HTML",
        reply_markup=subjects_inline_keyboard("start_qual"),
    )


@dp.message(F.text == "🎯 O'z fanimdan DTM testlari")
async def choose_teacher_dtm_subject(message: Message):
    await message.answer(
        "🎯 <b>O'z fanimdan DTM testlari</b>\n"
        "Fanni tanlang:",
        parse_mode="HTML",
        reply_markup=subjects_inline_keyboard("start_tdtm"),
    )


@dp.message(F.text == "🎓 O'quvchiman")
async def open_student_menu(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "🎓 <b>O'quvchilar bo'limi</b>\n"
        "Kerakli bo'limni tanlang:",
        parse_mode="HTML",
        reply_markup=student_menu_keyboard(),
    )


@dp.message(F.text == "🎯 Abituriyent shtabi (Blok test)")
async def choose_abitur_subject(message: Message):
    await message.answer(
        "🎯 <b>Abituriyent blok testi</b>\n"
        "Asosiy faningizni tanlang:",
        parse_mode="HTML",
        reply_markup=subjects_inline_keyboard("start_ab"),
    )


@dp.message(F.text == "🏅 Fan olimpiadalari")
async def choose_olympiad_subject(message: Message):
    await message.answer(
        "🏅 <b>Fan olimpiadalari</b>\n"
        "Fanni tanlang:",
        parse_mode="HTML",
        reply_markup=subjects_inline_keyboard("start_oly"),
    )


@dp.callback_query(F.data.regexp(r"^start_(att|qual|tdtm|ab|oly):\d+$"))
async def start_test_callback(callback: CallbackQuery, state: FSMContext):
    prefix, idx_str = callback.data.split(":", 1)
    subj = SUBJECTS[int(idx_str)]
    mode_map = {
        "start_att": "attestation",
        "start_qual": "qualification",
        "start_tdtm": "teacher_dtm",
        "start_ab": "abitur_block",
        "start_oly": "olympiad",
    }
    mode = mode_map[prefix]
    session = build_test_session(mode, subj)
    await state.set_state(TestState.active)
    await state.update_data(session=session)
    await callback.answer("Test boshlandi.")
    await send_next_question(callback.message, state, edit_existing=True)


@dp.callback_query(F.data.regexp(r"^ans:\d+:[ABCD]$"))
async def answer_question_callback(callback: CallbackQuery, state: FSMContext):
    """Javobni qayd etadi, holatni darhol ko'rsatadi va 'Keyingi savol' tugmasini beradi."""
    _, q_idx_str, chosen = callback.data.split(":")
    q_idx = int(q_idx_str)

    data = await state.get_data()
    session = data.get("session")
    if not session:
        await callback.answer("Test sessiyasi topilmadi. Qaytadan boshlang.", show_alert=True)
        return
    if q_idx != session["index"]:
        await callback.answer("Bu savol yakunlangan.", show_alert=False)
        return

    q = session["questions"][q_idx]
    q_text, opt_a, opt_b, opt_c, opt_d, correct, weight, _time_sec, diff = q
    weight = float(weight)

    if chosen == correct:
        session["correct_count"] += 1
        session["score"] = round(session["score"] + weight, 2)
        fb = "🟢 To'g'ri!"
    else:
        fb = f"🔴 Xato! To'g'ri javob: {correct}"

    skipped = set(session.get("skipped_indices", []))
    skipped.discard(q_idx)
    session["skipped_indices"] = list(skipped)
    session["pending_advance"] = True

    await callback.answer(fb, show_alert=False)
    await state.set_state(TestState.active)
    await state.update_data(session=session)

    header = (
        f"📌 <b>{esc(session['title'])}</b>\n"
        f"❓ Savol: <b>{q_idx + 1} / {len(session['questions'])}</b> | ⭐ Ball: <b>{esc(weight)}</b>\n"
        f"📊 Daraja: <i>{esc(diff)}</i>\n\n"
    )
    updated_body = header + _format_question_body(
        q_text, opt_a, opt_b, opt_c, opt_d, chosen=chosen, correct=correct
    )
    try:
        await callback.message.edit_text(
            updated_body,
            reply_markup=answered_question_keyboard(chosen=chosen, correct=correct),
            parse_mode="HTML",
        )
    except Exception:
        pass


@dp.callback_query(F.data.regexp(r"^skip:\d+$"))
async def skip_question_callback(callback: CallbackQuery, state: FSMContext):
    """Javobsiz o'tkazilgan savolni test oxiriga ko'chiradi va keyingisiga o'tadi."""
    _, q_idx_str = callback.data.split(":")
    q_idx = int(q_idx_str)

    data = await state.get_data()
    session = data.get("session")
    if not session:
        await callback.answer("Test sessiyasi topilmadi.", show_alert=True)
        return
    if q_idx != session["index"]:
        await callback.answer("Bu savol allaqachon o'tilgan.", show_alert=False)
        return

    questions = list(session.get("questions", []))
    current_q = questions.pop(q_idx)
    questions.append(current_q)

    new_skipped = set()
    for s_i in session.get("skipped_indices", []):
        if s_i < q_idx:
            new_skipped.add(s_i)
        elif s_i > q_idx:
            new_skipped.add(s_i - 1)
    new_skipped.add(len(questions) - 1)

    session["questions"] = questions
    session["skipped_indices"] = list(new_skipped)
    session["pending_advance"] = False

    await callback.answer("⏭ Savol o'tkazildi.", show_alert=False)
    await state.set_state(TestState.active)
    await state.update_data(session=session)
    await send_next_question(callback.message, state, edit_existing=True)


@dp.callback_query(F.data == "next_q")
async def next_question_callback(callback: CallbackQuery, state: FSMContext):
    """'Keyingi savol' tugmasi bosilganda kutishlarsiz darhol keyingi savolga o'tadi."""
    await callback.answer()

    data = await state.get_data()
    session = data.get("session")
    if not session:
        return

    questions = session.get("questions", [])
    total = len(questions)

    if session.get("pending_advance"):
        session["index"] = min(session.get("index", 0) + 1, total)
        session["pending_advance"] = False
        await state.update_data(session=session)

    idx = session["index"]
    if idx >= total:
        await finalize_test(callback.message, state, bot_instance=callback.bot)
        return

    q_text, opt_a, opt_b, opt_c, opt_d, _correct, weight, _time_sec, diff = questions[idx]
    skipped_note = " (⏭ O'tkazilgan savol)" if session.get("skipped_indices") and idx in session["skipped_indices"] else ""
    body = (
        f"📌 <b>{esc(session['title'])}</b>\n"
        f"❓ Savol: <b>{idx + 1} / {total}</b>{esc(skipped_note)} | ⭐ Ball: <b>{esc(weight)}</b>\n"
        f"📊 Daraja: <i>{esc(diff)}</i>\n\n"
    ) + _format_question_body(q_text, opt_a, opt_b, opt_c, opt_d)

    try:
        await callback.message.edit_text(body, reply_markup=question_inline_keyboard(idx), parse_mode="HTML")
    except Exception:
        await callback.message.answer(body, reply_markup=question_inline_keyboard(idx), parse_mode="HTML")


@dp.callback_query(F.data == "noop")
async def noop_callback(callback: CallbackQuery):
    await callback.answer("Ushbu savolga javob berilgan.", show_alert=False)


@dp.callback_query(F.data == "finish_test")
async def finish_test_callback(callback: CallbackQuery, state: FSMContext):
    await callback.answer("Test yakunlanmoqda.")
    await finalize_test(callback.message, state, bot_instance=callback.bot)


@dp.message(F.text == "🏆 TOP-10 Liderlar")
async def top_10_leaders(message: Message):
    conn = get_conn()
    cur = conn.cursor()

    cur.execute(
        """
        SELECT full_name, school, subject, total_points
        FROM users WHERE role = 'oquvchi'
        ORDER BY total_points DESC LIMIT 10
        """
    )
    students = cur.fetchall()

    cur.execute(
        """
        SELECT full_name, school, subject, total_points
        FROM users WHERE role = 'oqituvchi'
        ORDER BY total_points DESC LIMIT 10
        """
    )
    teachers = cur.fetchall()
    conn.close()

    s_lines = ["🎓 <b>TOP-10 O'quvchilar:</b>"]
    if not students:
        s_lines.append("Hali natijalar yo'q.")
    else:
        for i, (name, sch, subj, pts) in enumerate(students, start=1):
            s_lines.append(f"{i}. <b>{esc(name)}</b> ({esc(sch)}, {esc(subj)}) — <b>{pts}</b> ball")

    t_lines = ["\n👨‍🏫 <b>TOP-10 O'qituvchilar:</b>"]
    if not teachers:
        t_lines.append("Hali natijalar yo'q.")
    else:
        for i, (name, sch, subj, pts) in enumerate(teachers, start=1):
            t_lines.append(f"{i}. <b>{esc(name)}</b> ({esc(sch)}, {esc(subj)}) — <b>{pts}</b> ball")

    await message.answer("\n".join(s_lines + t_lines), parse_mode="HTML")


@dp.message(F.text == "🏫 Maktab direktoriman")
async def director_panel(message: Message):
    director_url = get_director_webapp_url()
    if director_url.startswith("https://"):
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="🌐 Maktab rahbari web platformasini ochish", web_app=WebAppInfo(url=director_url))]
            ]
        )
        await message.answer(
            "🏫 <b>Maktab rahbari web platformasi</b>\n"
            "Quyidagi tugma orqali platformani ochishingiz mumkin:",
            parse_mode="HTML",
            reply_markup=kb,
        )
        return
    user = get_user(message.from_user.id)
    school = user[3] if user else "1-maktab"

    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*), COALESCE(SUM(total_points), 0.0) FROM users WHERE school = ?", (school,))
    u_cnt, s_pts = cur.fetchone()
    cur.execute(
        """
        SELECT full_name, role, subject, score, percent, created_at
        FROM test_results WHERE school = ?
        ORDER BY id DESC LIMIT 10
        """,
        (school,),
    )
    recent = cur.fetchall()
    conn.close()

    lines = [
        f"🏫 <b>{esc(school)} — Direktor nazorat paneli</b>",
        f"👥 Ro'yxatdan o'tganlar: <b>{u_cnt}</b> | Jami reyting balli: <b>{round(float(s_pts), 2)}</b>\n",
        "<b>So'nggi test natijalari:</b>",
    ]
    if not recent:
        lines.append("Hali test topshirilmagan.")
    else:
        for name, role, subj, sc, pct, dt in recent:
            lines.append(f"• {esc(name)} ({esc(role)}, {esc(subj)}) — <b>{sc}</b> ball ({pct}%) | <i>{esc(dt[:10])}</i>")

    await message.answer("\n".join(lines), parse_mode="HTML")


@dp.message(F.text == "🏫 1-33 Maktablar Reytingi")
async def schools_rating_list(message: Message):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT school, COALESCE(SUM(total_points), 0.0) FROM users GROUP BY school")
    pts_map = {r[0]: round(float(r[1]), 2) for r in cur.fetchall()}
    conn.close()

    ranked = sorted(((s, pts_map.get(s, 0.0)) for s in SCHOOLS), key=lambda x: x[1], reverse=True)
    lines = ["🏫 <b>Karmana tumani 1–33 maktablar reytingi:</b>\n"]
    for idx, (s, pts) in enumerate(ranked, start=1):
        lines.append(f"{idx}. <b>{esc(s)}</b> — <b>{pts}</b> ball")

    await message.answer("\n".join(lines), parse_mode="HTML")


def _is_admin(message: Message) -> bool:
    return _is_admin_user(message.from_user.id)


@dp.message(F.text == "🛡 Admin")
async def open_admin_panel(message: Message):
    if not _is_admin(message):
        await message.answer("⛔ Ushbu bo'lim faqat administrator uchun.")
        return

    stats_text = build_full_admin_statistics()
    await message.answer(stats_text, parse_mode="HTML", reply_markup=admin_panel_keyboard())


@dp.message(F.text == "📊 Barcha Statistika (Admin)")
async def admin_all_statistics(message: Message):
    if not _is_admin(message):
        await message.answer("⛔ Ushbu bo'lim faqat administrator uchun.")
        return

    stats_text = build_full_admin_statistics()
    await message.answer(stats_text, parse_mode="HTML", reply_markup=admin_panel_keyboard())


@dp.message(F.text == "📊 Excel Hisobot (Admin)")
async def admin_excel_report(message: Message):
    if not _is_admin(message):
        await message.answer("⛔ Ushbu bo'lim faqat administrator uchun.")
        return

    await message.answer("⏳ Excel hisobot tayyorlanmoqda...")
    excel_bytes = generate_excel_report()
    fname = f"karmana_hisobot_{datetime.datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    await message.answer_document(
        document=BufferedInputFile(excel_bytes, filename=fname),
        caption="📊 1–33 maktablar reytingi, foydalanuvchilar va test natijalari hisoboti.",
    )


@dp.message(F.text == "🤖 SI Tahlil (Admin)")
async def admin_ai_report(message: Message):
    if not _is_admin(message):
        await message.answer("⛔ Ushbu bo'lim faqat administrator uchun.")
        return

    report_text = build_ai_admin_report(limit=12)
    await message.answer(report_text, parse_mode="HTML", reply_markup=admin_panel_keyboard())


@dp.message(F.text == "👤 Profilim")
async def my_profile(message: Message):
    user = get_user(message.from_user.id)
    if not user:
        await message.answer("Siz hali ro'yxatdan o'tmagansiz. /start bosing.")
        return

    _uid, name, role, school, subject, grade, total_pts, att_cnt, created = user
    await message.answer(
        f"👤 <b>Shaxsiy profil</b>\n\n"
        f"• Ism-familiya: <b>{esc(name)}</b>\n"
        f"• Rol: <b>{esc(role)}</b>\n"
        f"• Maktab: <b>{esc(school)}</b>\n"
        f"• Asosiy fan: <b>{esc(subject)}</b>\n"
        f"• Sinf: <b>{esc(grade)}</b>\n"
        f"• Reyting bali: <b>{total_pts}</b>\n"
        f"• Reytingga yozilgan urinishlar: <b>{att_cnt}</b>\n"
        f"• Ro'yxatdan o'tgan sana: <i>{esc(created[:10])}</i>",
        parse_mode="HTML",
        reply_markup=main_menu_keyboard(message.from_user.id),
    )




# ==============================================================================
# OLIMLAR — 3D GALEREYA (52/52 REAL KINO PORTRETLAR VA REAL O'ZBEKCHA OVOZLAR)
# ==============================================================================
OLIMLAR_SUBJECTS = [
  {
    "id": "history",
    "label": "Tarix",
    "icon": "👑"
  },
  {
    "id": "math",
    "label": "Matematika",
    "icon": "📐"
  },
  {
    "id": "uzbek",
    "label": "Ona tili va adabiyot",
    "icon": "📚"
  },
  {
    "id": "physics",
    "label": "Fizika",
    "icon": "⚛️"
  },
  {
    "id": "chem",
    "label": "Kimyo",
    "icon": "🧪"
  },
  {
    "id": "bio",
    "label": "Biologiya",
    "icon": "🧬"
  },
  {
    "id": "geo",
    "label": "Geografiya",
    "icon": "🌍"
  },
  {
    "id": "it",
    "label": "Informatika",
    "icon": "💻"
  },
  {
    "id": "eng",
    "label": "Ingliz tili",
    "icon": "🪶"
  },
  {
    "id": "rus",
    "label": "Rus tili",
    "icon": "📖"
  },
  {
    "id": "law",
    "label": "Huquq",
    "icon": "⚖️"
  },
  {
    "id": "music",
    "label": "Musiqa",
    "icon": "🎻"
  },
  {
    "id": "pe",
    "label": "Jismoniy tarbiya",
    "icon": "🏅"
  }
]

OLIMLAR_SCHOLARS = [
  {
    "id": "amir_temur",
    "subject": "history",
    "name": "Amir Temur",
    "era": "1336–1405",
    "title": "Sohibqiron, buyuk sarkarda va davlat arbobi",
    "discTitle": "Temuriylar oltin taxti va «Temur tuzuklari»",
    "discDesc": "Samarqandda ilm-fan, me’morchilik va madaniyat gullab-yashnagan Temuriylar Renessansiga asos solgan.",
    "bio": "1370-yilda Movarounnahrda buyuk saltanatga asos solgan davlat arbobi va sarkarda. Uning «Temur tuzuklari» asarida adolatli boshqaruv, qo‘shin tuzilishi va davlatchilik qoidalari bayon etilgan.",
    "facts": [
      "1370-yilda saltanatga asos solgan",
      "Samarqandni poytaxtga aylantirgan",
      "«Kuch — adolatdadir» shiori"
    ],
    "speech": "Assalomu alaykum! Men Amir Temur — Sohibqiron, buyuk sarkarda va davlat arbobiman. 1370-yilda Movarounnahrda buyuk saltanatga asos soldim. Samarqandni ilm-fan, me'morchilik va madaniyat markaziga aylantirib, Temuriylar Renessansini boshlab berdim. Men yozdirgan Temur tuzuklari adolatli boshqaruv va davlatchilik dasturidir.",
    "audioKey": "amir_temur"
  },
  {
    "id": "ulugbek_hist",
    "subject": "history",
    "name": "Mirzo Ulug‘bek",
    "era": "1394–1449",
    "title": "Buyuk hukmdor, astronom va ma’rifatparvar olim",
    "discTitle": "Ulug‘bek rasadxonasi va 3D sekstant",
    "discDesc": "1420-yillarda Samarqandda ulkan rasadxona qurdirib, 1018 ta yulduz xaritasini tuzgan.",
    "bio": "Amir Temurning nabirasi, Samarqand hokimi va buyuk olim. Uning davrida Samarqand, Buxoro va G‘ijduvonda madrasalar qurilib, ilm-fan yuksak darajaga chiqdi.",
    "facts": [
      "1018 ta yulduz koordinatasini o‘lchagan",
      "«Ziji jadidi Ko‘ragoniy» muallifi",
      "1409-yildan Samarqand hokimi"
    ],
    "speech": "Assalomu alaykum! Men Mirzo Ulug'bek — Samarqand hokimi, buyuk astronom va matematikman. Samarqandda ulkan rasadxona qurdirib, bahaybat sekstant yordamida ming o'n sakkizta yulduzning aniq koordinatalarini o'lchadim va Ziji jadidi Ko'ragoniy yulduzlar xaritasini yaratdim. Yulduz yilining uzunligini deyarli xatosiz hisobladim.",
    "audioKey": "mirzo_ulugbek"
  },
  {
    "id": "manguberdi",
    "subject": "history",
    "name": "Jaloliddin Manguberdi",
    "era": "1199–1231",
    "title": "Xorazmshohlarning so‘nggi jasur sarkardasi",
    "discTitle": "Jasorat va vatanparvarlik merosi",
    "discDesc": "Mo‘g‘ul bosqiniga qarshi mardona kurashgan va Parvon jangida yorqin g‘alabaga erishgan.",
    "bio": "Xorazmshohlar davlatining buyuk sarkardasi. Hind daryosi bo‘yidagi jasorati va Parvon jangidagi g‘alabasi tarixda abadiy muhrlangan.",
    "facts": [
      "Parvon jangida g‘alaba qozongan",
      "Hind daryosidan otda suzib o‘tgan",
      "Vatan ozodligi timsoli"
    ],
    "speech": "Men Jaloliddin Manguberdiman. Xorazmshohlarning jasur sarkardasi sifatida Vatan ozodligi uchun mardona kurashdim va Parvon jangida g'alaba qozondim.",
    "audioKey": "manguberdi"
  },
  {
    "id": "fargoniy",
    "subject": "history",
    "name": "Ahmad al-Farg‘oniy",
    "era": "797–865",
    "title": "Astronom, geograf va muhandis",
    "discTitle": "Miqyos an-Nil va astronomiya risolasining 3D modeli",
    "discDesc": "Qohira yaqinidagi Roda orolida Nil daryosi suv sathini o‘lchaydigan mashhur inshoot qurgan.",
    "bio": "Yevropada «Alfraganus» nomi bilan mashhur qomusiy olim. Uning «Astronomiya asoslari» asari asrlar davomida Yevropa universitetlarida o‘qitilgan.",
    "facts": [
      "Yevropada «Alfraganus» nomi bilan tanilgan",
      "Nil o‘lchagich (Miqyos an-Nil) muallifi",
      "Oy kraterlaridan biri uning nomida"
    ],
    "speech": "Men Ahmad al-Farg'oniyman. Yevropada Alfraganus nomi bilan tanilganman. Nil daryosining sathini o'lchaydigan inshoot qurdim va Astronomiya asoslari asarini yozdim.",
    "audioKey": "fargoniy"
  },
  {
    "id": "al_xorazmiy",
    "subject": "math",
    "name": "Muhammad al-Xorazmiy",
    "era": "780–850",
    "title": "Algebra va algoritm fanlarining asoschisi",
    "discTitle": "«Al-Jabr val-muqobala» va 3D kristall ko‘pyoqlik",
    "discDesc": "Algebra fani va zamonaviy dasturlash asosidagi «algoritm» tushunchasi aynan uning nomidan kelib chiqqan.",
    "bio": "Buyuk vatandoshimiz, Bayt ul-hikma (Donishmandlik uyi) rahbari. U tenglamalarni yechish usullarini tizimlashtirdi va o‘nlik sanoq tizimini dunyoga yoydi.",
    "facts": [
      "«Algebra» so‘zi uning kitobidan olingan",
      "«Algoritm» uning ismidan kelib chiqqan",
      "O‘nlik sanoq tizimi va nolni targ‘ib qilgan"
    ],
    "speech": "Assalomu alaykum! Men Muhammad ibn Muso al-Xorazmiyman. Algebra va algoritm fanlarining asoschisiman. Mening Al-Jabr val-muqobala asarim zamonaviy matematikaning poydevorini qo'ygan, o'nlik sanoq tizimi va algoritm tushunchalari esa bugungi kompyuter va dasturlash olamiga asos bo'lgan.",
    "audioKey": "al_xorazmiy"
  },
  {
    "id": "ulugbek_math",
    "subject": "math",
    "name": "Mirzo Ulug‘bek",
    "era": "1394–1449",
    "title": "Buyuk astronom va trigonometriya dahosi",
    "discTitle": "3D sekstant va «Ziji jadidi Ko‘ragoniy»",
    "discDesc": "Sinus va tangens jadvallarini 9–10 xona aniqlikda hisoblagan hamda yulduz yili davomiyligini aniqlagan.",
    "bio": "Samarqandda ulkan rasadxona barpo etib, uning atrofida Qozizoda Rumiy, G‘iyosiddin Koshiy va Ali Qushchi kabi olimlarni jamlagan.",
    "facts": [
      "1018 ta yulduz xaritasini tuzgan",
      "Yulduz yilini deyarli xatosiz topgan",
      "Samarqand ilmiy maktabi asoschisi"
    ],
    "speech": "Assalomu alaykum! Men Mirzo Ulug'bek — Samarqand hokimi, buyuk astronom va matematikman. Samarqandda ulkan rasadxona qurdirib, bahaybat sekstant yordamida ming o'n sakkizta yulduzning aniq koordinatalarini o'lchadim va Ziji jadidi Ko'ragoniy yulduzlar xaritasini yaratdim. Yulduz yilining uzunligini deyarli xatosiz hisobladim.",
    "audioKey": "mirzo_ulugbek"
  },
  {
    "id": "evklid",
    "subject": "math",
    "name": "Evklid",
    "era": "mil. avv. 325–265",
    "title": "Geometriya fanining otasi",
    "discTitle": "Realistik 3D «Negizlar» (Elementlar) kitobi",
    "discDesc": "Ming yillar davomida geometriyaning asosiy darsligi bo‘lib xizmat qilgan qadimiy ilmiy asar.",
    "bio": "Qadimgi yunon matematigi. Iskandariya maktabida faoliyat yuritib, geometriyani mantiqiy aksioma va teoremalar tizimiga keltirgan.",
    "facts": [
      "13 jildlik «Negizlar» asari muallifi",
      "Evklid geometriyasi asoschisi",
      "Tub sonlar cheksizligini isbotlagan"
    ],
    "speech": "Men Evklidman. Geometriya qonunlarini qat'iy aksiomalar va teoremalar asosida tizimlashtirib, ming yillar o'qitilgan Negizlar kitobini yaratdim.",
    "audioKey": "evklid"
  },
  {
    "id": "gauss",
    "subject": "math",
    "name": "Karl Fridrix Gauss",
    "era": "1777–1855",
    "title": "«Matematiklar qiroli»",
    "discTitle": "Gauss taqsimoti va oliy algebra",
    "discDesc": "Sonlar nazariyasi, statistika, geometriya va fizika fanlariga ulkan hissa qo‘shgan.",
    "bio": "Nemis matematigi va fizigi. 10 yoshidayoq 1 dan 100 gacha bo‘lgan sonlar yig‘indisini bir zumda hisoblab ustozini hayratga solgan.",
    "facts": [
      "Normal taqsimot (Gauss qo‘ng‘irog‘i)",
      "Algebra asosiy teoremasini isbotlagan",
      "Sonlar nazariyasi dahosi"
    ],
    "speech": "Men Karl Fridrix Gaussman. Sonlar nazariyasi, geometriya va ehtimollar qonunlarini o'rganib, zamonaviy statistika asoslarini yaratdim.",
    "audioKey": "gauss"
  },
  {
    "id": "alisher_navoiy",
    "subject": "uzbek",
    "name": "Alisher Navoiy",
    "era": "1441–1501",
    "title": "O‘zbek adabiy tilining asoschisi va buyuk shoir",
    "discTitle": "Realistik 3D «Xamsa» qo‘lyozma kitobi",
    "discDesc": "Besh ulkan dostondan iborat «Xamsa» asari turkiy adabiyotning eng buyuk cho‘qqisi sanaladi.",
    "bio": "Buyuk shoir, mutafakkir va davlat arbobi. «Muhokamat ul-lug‘atayn» asarida turkiy tilning go‘zalligi va boyligini ilmiy jihatdan isbotlab bergan.",
    "facts": [
      "«Xamsa» — 5 doston (1483–1485)",
      "30 dan ortiq yirik asarlar muallifi",
      "O‘zbek adabiy tilining asoschisi"
    ],
    "speech": "Assalomu alaykum! Men Alisher Navoiyman — buyuk o'zbek shoiri, mutafakkir va davlat arbobi. Besh dostondan iborat Xamsa asarim va Muhokamat ul-lug'atayn orqali turkiy tilning naqadar boy, go'zal va qudratli ekanini butun dunyoga isbotladim.",
    "audioKey": "alisher_navoiy"
  },
  {
    "id": "bobur",
    "subject": "uzbek",
    "name": "Zahiriddin Muhammad Bobur",
    "era": "1483–1530",
    "title": "Shoir, sarkarda va «Boburnoma» muallifi",
    "discTitle": "«Boburnoma» va oltin patqalam",
    "discDesc": "O‘rta Osiyo, Afg‘oniston va Hindiston tarixi hamda tabiati haqida tengsiz qomusiy memuar asar.",
    "bio": "Andijonda tug‘ilgan buyuk shoir, tarixchi va Boburiylar saltanati asoschisi. Uning g‘azal va ruboiylari vatan sog‘inchi bilan yo‘g‘rilgan.",
    "facts": [
      "«Boburnoma» jahon adabiyoti durdonasi",
      "Boburiylar saltanati asoschisi",
      "O‘nlab go‘zal g‘azal va ruboiylar"
    ],
    "speech": "Men Zahiriddin Muhammad Boburman. Shoir va tarixchi sifatida Boburnoma asarimda vatan tabiati, tarixi va odamlari haqida tengsiz xotiralar yozib qoldirdim.",
    "audioKey": "bobur"
  },
  {
    "id": "koshgariy",
    "subject": "uzbek",
    "name": "Mahmud Koshg‘ariy",
    "era": "1029–1101",
    "title": "Buyuk tilshunos va turkologiya asoschisi",
    "discTitle": "«Devonu lug‘otit-turk» va ilk dunyo xaritasi",
    "discDesc": "Turkiy so‘zlar izohli lug‘ati hamda ilk dumaloq dunyo xaritalaridan birini yaratgan.",
    "bio": "Turkiy xalqlarning tillari, urf-odatlari, she’r va maqollarini to‘plab, ilmiy asosda o‘rgangan buyuk alloma.",
    "facts": [
      "«Devonu lug‘otit-turk» (1072–1074)",
      "Ilk turkiy xalqlar xaritasi",
      "Tilshunoslik va etnografiya asoschisi"
    ],
    "speech": "Men Mahmud Koshg'ariyman. Turkiy xalqlar orasida kezib, ularning boy tili va maqollarini Devonu lug'otit-turk asarimda hamda ilk xaritada jamladim.",
    "audioKey": "koshgariy"
  },
  {
    "id": "yusuf_xos_hojib",
    "subject": "uzbek",
    "name": "Yusuf Xos Hojib",
    "era": "1019–1077",
    "title": "Alloma va «Qutadg‘u bilig» muallifi",
    "discTitle": "«Qutadg‘u bilig» (Saodatga boshlovchi bilim)",
    "discDesc": "Turkiy tildagi ilk yirik falsafiy-axloqiy doston.",
    "bio": "Bolosog‘unlik buyuk mutafakkir. Uning dostonida adolat, baxt, aql va qanoat kabi ezgu fazilatlar badiiy obrazlarda tarannum etilgan.",
    "facts": [
      "1069–1070 yillarda yozilgan",
      "6500 dan ortiq baytdan iborat",
      "Turkiy didaktik adabiyot asosi"
    ],
    "speech": "Men Yusuf Xos Hojibman. Qutadg'u bilig dostonim orqali adolat, aql va ilm insonni haqiqiy saodatga boshlashini tarannum etdim.",
    "audioKey": "yusuf"
  },
  {
    "id": "newton",
    "subject": "physics",
    "name": "Isaak Nyuton",
    "era": "1643–1727",
    "title": "Klassik fizika va gravitatsiya qonuni asoschisi",
    "discTitle": "Butun olam tortishish va 3D prizma modeli",
    "discDesc": "Mexanikaning 3 qonuni, gravitatsiya va optika sohasidagi kashfiyotlari zamonaviy ilmga asos bo‘lgan.",
    "bio": "Ingliz fizigi va matematigi. Yorug‘likning yetti rangdan iboratligini prizma yordamida isbotlagan va differensial hisobni yaratgan.",
    "facts": [
      "Nyutonning 3 harakat qonuni",
      "Butun olam tortishish qonuni",
      "Yorug‘lik dispersiyasini kashf etgan"
    ],
    "speech": "Men Isaak Nyutonman. Harakat qonunlari va butun olam tortishish qonunini kashf etdim hamda prizma yordamida oq yorug'lik kamalak ranglariga ajralishini isbotladim.",
    "audioKey": "newton"
  },
  {
    "id": "einstein",
    "subject": "physics",
    "name": "Albert Eynshteyn",
    "era": "1879–1955",
    "title": "Nisbiylik nazariyasi yaratuvchisi",
    "discTitle": "Nisbiylik nazariyasi va E = mc²",
    "discDesc": "Fotoeffekt qonunini tushuntirgani uchun 1921-yilda Nobel mukofotini olgan.",
    "bio": "XX asrning eng buyuk nazariy fizigi. Uning ishlari kvant fizikasi, atom energiyasi va zamonaviy GPS texnologiyasiga asos bo‘lgan.",
    "facts": [
      "E = mc² mashhur formulasi",
      "1921-yil Nobel mukofoti",
      "Maxsus va umumiy nisbiylik"
    ],
    "speech": "Men Albert Eynshteynman. Nisbiylik nazariyasi orqali fazo, vaqt va energiya bog'liqligini tushuntirdim hamda fotoeffekt uchun Nobel mukofotini oldim.",
    "audioKey": "einstein"
  },
  {
    "id": "galileo",
    "subject": "physics",
    "name": "Galileo Galiley",
    "era": "1564–1642",
    "title": "Zamonaviy eksperimental fizika asoschisi",
    "discTitle": "Teleskopik kuzatuvlar va inersiya qonuni",
    "discDesc": "Yupiterning 4 ta yirik yo‘ldoshini va Oy yuzasidagi kraterlarni birinchi bo‘lib ko‘rgan.",
    "bio": "Italyan astronomi va fizigi. Ilmiy tajriba va kuzatish usulini fanga olib kirgan.",
    "facts": [
      "Yupiter yo‘ldoshlarini kashf etgan",
      "Inersiya tamoyilini ilgari surgan",
      "Teleskopni takomillashtirgan"
    ],
    "speech": "Men Galileo Galileyman. Teleskop yordamida osmon jismlarini kuzatdim, Yupiter yo'ldoshlarini kashf etdim va tajribaviy fizikaga asos soldim.",
    "audioKey": "galileo"
  },
  {
    "id": "tesla",
    "subject": "physics",
    "name": "Nikola Tesla",
    "era": "1856–1943",
    "title": "O‘zgaruvchan tok va elektr ixtirochisi",
    "discTitle": "O‘zgaruvchan tok (AC) va simsiz energiya",
    "discDesc": "Bugungi uylar va shaharlarni yoritayotgan elektr tarmog‘i aynan Tesla tizimiga asoslangan.",
    "bio": "Serb-amerikalik ixtirochi va elektrotexnik. 300 dan ortiq patentlar egasi.",
    "facts": [
      "O‘zgaruvchan tok motori",
      "Tesla g‘altaklari",
      "Radio va simsiz boshqaruv g‘oyalari"
    ],
    "speech": "Men Nikola Teslaman. O'zgaruvchan tok tizimini yaratdim va elektr energiyasini uzoq masofalarga yetkazish hamda simsiz texnologiyalarga yo'l ochdim.",
    "audioKey": "tesla"
  },
  {
    "id": "mendeleyev",
    "subject": "chem",
    "name": "Dmitriy Mendeleyev",
    "era": "1834–1907",
    "title": "Davriy jadval asoschisi",
    "discTitle": "Kimyoviy elementlar davriy tizimi",
    "discDesc": "Hali ochilmagan elementlarning xossalarini oldindan aniq bashorat qilib bergan.",
    "bio": "Buyuk rus kimyogari. 1869-yilda elementlarning davriy qonunini kashf etib, kimyo fanini yagona tizimga keltirgan.",
    "facts": [
      "1869-yilda Davriy jadvalni yaratgan",
      "Yangi elementlarni oldindan aytgan",
      "600 dan ortiq ilmiy ishlar"
    ],
    "speech": "Men Dmitriy Mendeleyevman. Kimyoviy elementlarning davriy qonunini kashf etdim va hali ochilmagan elementlarning xossalarini oldindan bashorat qildim.",
    "audioKey": "mendeleyev"
  },
  {
    "id": "lavuazye",
    "subject": "chem",
    "name": "Antuan Lavuazye",
    "era": "1743–1794",
    "title": "Zamonaviy kimyoning otasi",
    "discTitle": "Massaning saqlanish qonuni",
    "discDesc": "Kislorodning yonishdagi rolini tushuntirgan va kimyoviy nomenklaturani yaratgan.",
    "bio": "Fransuz kimyogari. Kimyoda aniq o‘lchov va tarozidan foydalanishni joriy etgan.",
    "facts": [
      "Massaning saqlanish qonuni",
      "Kislorod nomini bergan",
      "Suvning tarkibini aniqlagan"
    ],
    "speech": "Men Antuan Lavuazyeman. Kimyoviy reaksiyalarda massa saqlanish qonunini isbotladim va kislorodning yonishdagi rolini aniqlab, zamonaviy kimyo asoslarini yaratdim.",
    "audioKey": "lavuazye"
  },
  {
    "id": "curie",
    "subject": "chem",
    "name": "Mariya Kyuri",
    "era": "1867–1934",
    "title": "Radioaktivlik tadqiqotchisi, 2 karra Nobel laureati",
    "discTitle": "Poloniy va radiy kashfiyoti",
    "discDesc": "Fizika va kimyo fanlaridan alohida-alohida Nobel mukofoti olgan yagona olima.",
    "bio": "Polshalik-fransuz olima. Radioaktivlik atamasini fanga kiritgan va tibbiyotda rentgen apparatlarini rivojlantirgan.",
    "facts": [
      "2 marta Nobel mukofoti sohibasi",
      "Radiy va poloniyni kashf etgan",
      "Radioaktivlik atamasi muallifi"
    ],
    "speech": "Men Mariya Kyuriman. Radiy va poloniy elementlarini kashf etdim hamda fizika va kimyo fanlaridan ikki karra Nobel mukofotiga sazovor bo'ldim.",
    "audioKey": "curie"
  },
  {
    "id": "jabir",
    "subject": "chem",
    "name": "Jobir ibn Hayyon",
    "era": "721–815",
    "title": "Sharq kimyosining asoschisi",
    "discTitle": "Laboratoriya kolbalari va distillash usuli",
    "discDesc": "Sulfat va nitrat kislotalarni olish, filtrlash va distillash usullarini rivojlantirgan.",
    "bio": "O‘rta asrlarning buyuk olimi. U kimyoviy tajribalarni tartibli o‘tkazish madaniyatiga asos solgan.",
    "facts": [
      "Distillash apparatini takomillashtirgan",
      "Kislotalar olish usullari",
      "Laboratoriya kimyosi poydevori"
    ],
    "speech": "Men Jobir ibn Hayyonman. Shisha idishlarda distillash va filtrlash usullarini rivojlantirib, Sharq va dunyo tajribaviy kimyosiga asos soldim.",
    "audioKey": "jabir"
  },
  {
    "id": "ibn_sino",
    "subject": "bio",
    "name": "Abu Ali ibn Sino",
    "era": "980–1037",
    "title": "Buyuk tabib, faylasuf va qomusiy olim",
    "discTitle": "«Al-Qonun fit-tibb» va 3D tibbiyot ramzi",
    "discDesc": "5 jildlik «Tib qonunlari» 600 yil davomida Yevropa va Sharq universitetlarida asosiy darslik bo‘lgan.",
    "bio": "Buxoro yaqinidagi Afshona qishlog‘ida tug‘ilgan alloma. G‘arbda «Avitsenna» nomi bilan mashhur. Yuqumli kasalliklar va gigiyena asoschisi.",
    "facts": [
      "«Tib qonunlari» — 5 jild",
      "G‘arbda «Avitsenna» nomi",
      "450 dan ortiq asarlar muallifi"
    ],
    "speech": "Assalomu alaykum! Men Abu Ali ibn Sinoman — sharqda Shayx ur-Rais, G'arbda Avitsenna nomi bilan tanilgan tabib va faylasuf. Besh jildlik Al-Qonun fit-tibb, ya'ni Tib qonunlari asarim olti asr davomida Yevropa va Sharq universitetlarida asosiy tibbiyot darsligi bo'lib xizmat qilgan.",
    "audioKey": "ibn_sino"
  },
  {
    "id": "darwin",
    "subject": "bio",
    "name": "Charlz Darvin",
    "era": "1809–1882",
    "title": "Evolyutsiya va tabiiy tanlanish nazariyasi",
    "discTitle": "«Turlarning kelib chiqishi»",
    "discDesc": "Biologiyada organizmlarning atrof-muhitga moslashishi qonuniyatlarini ochib bergan.",
    "bio": "Ingliz tabiatshunosi. «Bigl» kemasida 5 yillik sayohati davomida to‘plagan dalillari asosida evolyutsiya nazariyasini yaratgan.",
    "facts": [
      "Tabiiy tanlanish nazariyasi",
      "Galapagos orollari kuzatuvlari",
      "Zamonaviy biologiya asosi"
    ],
    "speech": "Men Charlz Darvinman. Dunyo bo'ylab sayohat qilib, tirik organizmlarning moslashishi va tabiiy tanlanish qonunini kashf etdim.",
    "audioKey": "darwin"
  },
  {
    "id": "pasteur",
    "subject": "bio",
    "name": "Lui Paster",
    "era": "1822–1895",
    "title": "Mikrobiologiya va emlash asoschisi",
    "discTitle": "Pasterizatsiya va vaksinalar",
    "discDesc": "Quturish va kuydirgi kabi xavfli kasalliklarga qarshi ilk vaksinalarni yaratgan.",
    "bio": "Fransuz mikrobiologi va kimyogari. Uning kashfiyotlari millionlab insonlar hayotini saqlab qolgan.",
    "facts": [
      "Pasterizatsiya usuli",
      "Quturishga qarshi vaksina",
      "Mikrobiologiya otasi"
    ],
    "speech": "Men Lui Pasterman. Pasterizatsiya usulini va xavfli kasalliklarga qarshi ilk vaksinalarni yaratib, millionlab insonlar hayotini asrashga hissa qo'shdim.",
    "audioKey": "pasteur"
  },
  {
    "id": "mendel",
    "subject": "bio",
    "name": "Gregor Mendel",
    "era": "1822–1884",
    "title": "Genetika fanining asoschisi",
    "discTitle": "Mendel irsiyat qonunlari",
    "discDesc": "No‘xat o‘simligi ustidagi tajribalar orqali belgilarning avloddan avlodga o‘tishini isbotlagan.",
    "bio": "Avstriyalik biolog. Uning kashfiyotlari zamonaviy genetika va DNK tadqiqotlariga yo‘l ochgan.",
    "facts": [
      "3 ta irsiyat qonuni",
      "Genetika fanining otasi",
      "Tajribaviy seleksiyaga asos solgan"
    ],
    "speech": "Men Gregor Mendelman. O'simliklar ustidagi tajribalarim orqali irsiyat qonunlarini kashf etdim va zamonaviy genetika faniga asos soldim.",
    "audioKey": "mendel"
  },
  {
    "id": "beruniy",
    "subject": "geo",
    "name": "Abu Rayhon Beruniy",
    "era": "973–1048",
    "title": "Buyuk qomusiy olim, geograf va astronom",
    "discTitle": "Realistik 3D Yer globusi va meridianlar",
    "discDesc": "1000 yil avval Yer shari radiusini hayratlanarli aniqlikda hisoblagan va ilk globuslardan birini yasagan.",
    "bio": "Xorazmda tug‘ilgan buyuk alloma. 150 dan ortiq asarlar muallifi. Hindiston tarixi, mineralogiya, astronomiya va geografiyaga ulkan hissa qo‘shgan.",
    "facts": [
      "Yer radiusini aniq hisoblagan",
      "Ilk globuslardan birini yasagan",
      "150 dan ortiq ilmiy asar"
    ],
    "speech": "Assalomu alaykum! Men Abu Rayhon Beruniyman — qomusiy olim, astronom, geograf va matematik. Bundan ming yil avval Yer shari radiusini hayratlanarli aniqlik bilan hisobladim, ilk globuslardan birini yasadim va yuz ellikdan ortiq ilmiy asarlar yozib qoldirdim.",
    "audioKey": "beruniy"
  },
  {
    "id": "magellan",
    "subject": "geo",
    "name": "Fernando Magellan",
    "era": "1480–1521",
    "title": "Dunyo bo‘ylab ilk sayohat rahbari",
    "discTitle": "Yer sharining yumaloqligini amalda isbotlash",
    "discDesc": "Tinch okeanini kesib o‘tib, unga «Tinch okeani» nomini bergan.",
    "bio": "Portugal dengizchisi. Uning ekspeditsiyasi insoniyat tarixida birinchi bo‘lib Yer sharini aylanib chiqqan.",
    "facts": [
      "1519–1522 ilk dunyo sayohati",
      "Tinch okeaniga nom bergan",
      "Magellan bo‘g‘ozini ochgan"
    ],
    "speech": "Men Fernando Magellanman. Ekspeditsiyam Yer sharini aylanib chiqib, dunyo okeanlari yagona va Yer dumaloq ekanini amalda isbotladi.",
    "audioKey": "magellan"
  },
  {
    "id": "columbus",
    "subject": "geo",
    "name": "Kristofor Kolumb",
    "era": "1451–1506",
    "title": "Buyuk geografik kashfiyotlar dengizchisi",
    "discTitle": "1492-yil Atlantika ekspeditsiyasi",
    "discDesc": "Yevropadan g‘arbga suzib, Amerika qit’asiga yetib borgan sayyoh.",
    "bio": "Italiyalik dengizchi. Uning to‘rt marotaba amalga oshirgan ekspeditsiyasi dunyo xaritasini butunlay o‘zgartirib yuborgan.",
    "facts": [
      "1492-yilda Amerikaga yetgan",
      "4 ta yirik ekspeditsiya",
      "Savdo va madaniyat almashinuvi"
    ],
    "speech": "Men Kristofor Kolumbman. Bir ming to'rt yuz to'qson ikkinchi yilda Atlantika okeani orqali g'arbga suzib, Amerika qit'asiga yetib bordim.",
    "audioKey": "columbus"
  },
  {
    "id": "humboldt",
    "subject": "geo",
    "name": "Aleksandr Gumboldt",
    "era": "1769–1859",
    "title": "Zamonaviy geografiya asoschisi",
    "discTitle": "Izotermalar va tabiat birligi",
    "discDesc": "Iqlimshunoslik, o‘simliklar geografiyasi va okean oqimlarini tizimli o‘rgangan.",
    "bio": "Nemis tabiatshunosi va sayyohi. Janubiy Amerika va Osiyo bo‘ylab katta ilmiy ekspeditsiyalar uyushtirgan.",
    "facts": [
      "Izoterma tushunchasini kiritgan",
      "Tabiatning o‘zaro bog‘liqligi",
      "Peru (Gumboldt) oqimi"
    ],
    "speech": "Men Aleksandr Gumboldtman. Tabiatdagi barcha jarayonlar bir-biri bilan uzviy bog'liqligini isbotlab, izotermalar va zamonaviy geografiyaga asos soldim.",
    "audioKey": "humboldt"
  },
  {
    "id": "turing",
    "subject": "it",
    "name": "Alan Tyuring",
    "era": "1912–1954",
    "title": "Zamonaviy kompyuter va AI asoschisi",
    "discTitle": "Tyuring mashinasi va 3D kvant kubi",
    "discDesc": "Zamonaviy kompyuter arxitekturasi va sun’iy intellekt nazariyasiga asos solgan.",
    "bio": "Britaniyalik matematik va kriptograf. Uning «Tyuring testi» bugungi kunda ham sun’iy intellekt rivojida muhim o‘rin tutadi.",
    "facts": [
      "Tyuring mashinasi g‘oyasi",
      "Tyuring testi (AI)",
      "Enigma kodini yechishga hissa"
    ],
    "speech": "Men Alan Tyuringman. Zamonaviy kompyuterlarning nazariy modeli — Tyuring mashinasini yaratdim va sun'iy intellekt haqidagi ilk g'oyalarni ilgari surdim.",
    "audioKey": "turing"
  },
  {
    "id": "ada",
    "subject": "it",
    "name": "Ada Lavleys",
    "era": "1815–1852",
    "title": "Dunyodagi birinchi dasturchi",
    "discTitle": "Tarixdagi ilk kompyuter dasturi",
    "discDesc": "Charlz Bebbijning analitik mashinasi uchun birinchi algoritmni yozib qoldirgan.",
    "bio": "Ingliz matematigi. U mashinalar nafaqat hisoblash, balki musiqa va matn bilan ham ishlay olishini birinchi bo‘lib bashorat qilgan.",
    "facts": [
      "Dunyoning birinchi dasturchisi",
      "«Ada» dasturlash tili uning nomida",
      "1843-yil ilk algoritm"
    ],
    "speech": "Men Ada Lavleysman. Tarixdagi birinchi kompyuter algoritmini yozdim va mashinalar kelajakda musiqa hamda ilm yaratishini bashorat qildim.",
    "audioKey": "ada"
  },
  {
    "id": "berners_lee",
    "subject": "it",
    "name": "Tim Berners-Li",
    "era": "1955–hozir",
    "title": "World Wide Web (WWW) ixtirochisi",
    "discTitle": "WWW, HTTP va HTML standarti",
    "discDesc": "Insoniyatni birlashtirgan zamonaviy veb-sahifalar va internet tarmog‘ini yaratgan.",
    "bio": "Britaniyalik dasturchi. 1989-yilda CERNda butun dunyo o‘rgimchak to‘ri (WWW) tizimini yaratib, uni hammaga bepul taqdim etgan.",
    "facts": [
      "1989-yil WWW ixtirosi",
      "HTML va HTTP muallifi",
      "Ilk veb-brauzer yaratuvchisi"
    ],
    "speech": "Men Tim Berners-Liman. Bir ming to'qqiz yuz sakson to'qqizinchi yilda butun dunyo bo'ylab bilim almashish uchun World Wide Web tarmog'ini ixtiro qildim.",
    "audioKey": "berners_lee"
  },
  {
    "id": "neumann",
    "subject": "it",
    "name": "Jon fon Neyman",
    "era": "1903–1957",
    "title": "Zamonaviy kompyuter arxitekturasi muallifi",
    "discTitle": "Fon Neyman arxitekturasi",
    "discDesc": "Dastur va ma’lumotlarning bitta umumiy xotirada saqlanishi tamoyilini yaratgan.",
    "bio": "Venger-amerikalik matematik. Deyarli barcha zamonaviy shaxsiy kompyuterlar uning tamoyilida ishlaydi.",
    "facts": [
      "Umumiy xotira arxitekturasi",
      "O‘yinlar nazariyasi asoschisi",
      "Kvant mexanikasiga hissa"
    ],
    "speech": "Men Jon fon Neymanman. Dastur va ma'lumotlarni bir xotirada saqlaydigan zamonaviy kompyuter arxitekturasini yaratdim.",
    "audioKey": "neumann"
  },
  {
    "id": "shakespeare",
    "subject": "eng",
    "name": "Uilyam Shekspir",
    "era": "1564–1616",
    "title": "Ingliz adabiyoti va dramaturgiya dahosi",
    "discTitle": "Oltin patqalam va 37 ta buyuk pyesa",
    "discDesc": "Ingliz tiliga 1700 dan ortiq yangi so‘z va iboralarni olib kirgan.",
    "bio": "Buyuk ingliz shoiri va dramaturgi. «Hamlet», «Romeo va Julyetta», «Otello» kabi asarlari butun jahon sahnalarida qo‘yiladi.",
    "facts": [
      "37 ta pyesa va 154 ta sonet",
      "1700+ yangi inglizcha so‘zlar",
      "Globe teatri asoschilaridan"
    ],
    "speech": "Men Uilyam Shekspirman. Hamlet, Romeo va Julyetta kabi o'lmas pyesalarim hamda sonetlarim bilan jahon adabiyotini va ingliz tilini boyitdim.",
    "audioKey": "shakespeare"
  },
  {
    "id": "austen",
    "subject": "eng",
    "name": "Jeyn Ostin",
    "era": "1775–1817",
    "title": "Ingliz klassik romanchisi",
    "discTitle": "«Andisha va g‘urur» (Pride and Prejudice)",
    "discDesc": "Nozik kinoya va insoniy xarakterlarni chuqur ochib beruvchi jahon klassikasi.",
    "bio": "Ingliz yozuvchisi. Uning asarlari bugungi kungacha kino va adabiyotda eng sevimli hikoyalardan biri.",
    "facts": [
      "«Andisha va g‘urur» (1813)",
      "6 ta yirik mashhur roman",
      "Realizm va psixologik tahlil"
    ],
    "speech": "Men Jeyn Ostinman. Andisha va g'urur kabi romanlarimda inson xarakteri, mehr-oqibat va jamiyat hayotini nozik kinoya bilan tasvirladim.",
    "audioKey": "austen"
  },
  {
    "id": "dickens",
    "subject": "eng",
    "name": "Charlz Dikkens",
    "era": "1812–1870",
    "title": "Viktoriya davrining eng mashhur yozuvchisi",
    "discTitle": "«Oliver Tvist» va «Devid Kopperfild»",
    "discDesc": "Adolat, mehr-oqibat va oddiy insonlar taqdirini ta’sirli tasvirlagan.",
    "bio": "Ingliz adibi. Uning asarlari jamiyatdagi ijtimoiy muammolarga e’tibor qaratishda katta rol o‘ynagan.",
    "facts": [
      "«Oliver Tvist» asari",
      "«Rojdestvo qo‘shig‘i»",
      "15 ta yirik roman muallifi"
    ],
    "speech": "Men Charlz Dikkensman. Oliver Tvist va Devid Kopperfild asarlarim orqali adolat, mehr va oddiy insonlar taqdirini ta'sirli yoritdim.",
    "audioKey": "dickens"
  },
  {
    "id": "orwell",
    "subject": "eng",
    "name": "Jorj Oruell",
    "era": "1903–1950",
    "title": "Yozuvchi, jurnalist va esseist",
    "discTitle": "«1984» va «Molxona»",
    "discDesc": "Erkin fikr, haqiqat va til kuchi haqidagi eng mashhur zamonaviy asarlar.",
    "bio": "Ingliz yozuvchisi. Uning ravon va sodda yozuv uslubi jurnalistika uchun namuna sanaladi.",
    "facts": [
      "«1984» antiutopiya romani",
      "«Molxona» allegoriyasi",
      "Erkin fikr va adolat himoyachisi"
    ],
    "speech": "Men Jorj Oruellman. Asarlarimda erkin fikr, haqiqatni asrash va ravon tilning insoniyat uchun naqadar muhimligini ko'rsatdim.",
    "audioKey": "orwell"
  },
  {
    "id": "pushkin",
    "subject": "rus",
    "name": "Aleksandr Pushkin",
    "era": "1799–1837",
    "title": "Zamonaviy rus adabiy tilining asoschisi",
    "discTitle": "«Yevgeniy Onegin» va oltin patqalam",
    "discDesc": "Rus tilini yuksak badiiy darajaga olib chiqqan buyuk shoir va nosir.",
    "bio": "Buyuk rus shoiri. Uning ertaklari, dostonlari va lirik she’rlari bolalikdan har bir kitobxonga tanish.",
    "facts": [
      "«Yevgeniy Onegin» romani",
      "Ko‘plab mashhur ertaklar",
      "Rus adabiy tilining quyoshi"
    ],
    "speech": "Men Aleksandr Pushkinman. Zamonaviy rus adabiy tiliga asos soldim, she'rlarim va ertaklarim bilan inson qalbining go'zalligini kuyladim.",
    "audioKey": "pushkin"
  },
  {
    "id": "tolstoy",
    "subject": "rus",
    "name": "Lev Tolstoy",
    "era": "1828–1910",
    "title": "Jahon adabiyotining buyuk epik yozuvchisi",
    "discTitle": "«Urush va tinchlik» hamda «Anna Karenina»",
    "discDesc": "Insoniyat tarixidagi eng chuqur va keng ko‘lamli romanlar muallifi.",
    "bio": "Rus yozuvchisi va mutafakkiri. Yasnaya Polyana qo‘rg‘onida dehqon bolalari uchun bepul maktab ham ochgan.",
    "facts": [
      "«Urush va tinchlik» epopeyasi",
      "«Anna Karenina» romani",
      "Ma’rifatparvarlik faoliyati"
    ],
    "speech": "Men Lev Tolstoyman. Urush va tinchlik hamda Anna Karenina romanlarim orqali insoniylik, tinchlik va haqiqatni izladim.",
    "audioKey": "tolstoy"
  },
  {
    "id": "dostoevsky",
    "subject": "rus",
    "name": "Fyodor Dostoyevskiy",
    "era": "1821–1881",
    "title": "Psixologik roman ustasi",
    "discTitle": "«Jinoyat va jazo»",
    "discDesc": "Inson vijdoni, axloq va ma’naviyat masalalarini eng chuqur ochgan asar.",
    "bio": "Rus adibi va faylasufi. Uning asarlari jahon falsafasi va adabiyotiga ulkan ta’sir ko‘rsatgan.",
    "facts": [
      "«Jinoyat va jazo» (1866)",
      "«Aka-uka Karamazovlar»",
      "Psixologik realizm cho‘qqisi"
    ],
    "speech": "Men Fyodor Dostoyevskiyman. Jinoyat va jazo kabi asarlarimda inson vijdoni, mehr va ma'naviy yuksalish mavzularini chuqur tahlil qildim.",
    "audioKey": "dostoevsky"
  },
  {
    "id": "chekhov",
    "subject": "rus",
    "name": "Anton Chexov",
    "era": "1860–1904",
    "title": "Qisqa hikoya va dramaturgiya ustasi",
    "discTitle": "Jahon klassik hikoyalari va pyesalari",
    "discDesc": "«Qisqalik — iste’dod singlisi» tamoyili bilan adabiyotda yangi uslub yaratgan.",
    "bio": "Shifokor va buyuk rus yozuvchisi. Uning hikoya va pyesalari butun dunyo teatrlarida sahnalashtiriladi.",
    "facts": [
      "600 dan ortiq hikoya",
      "«Olcha bog‘i» pyesasi",
      "Shifokorlik va xayriya ishlari"
    ],
    "speech": "Men Anton Chexovman. Qisqalik — iste'dodning singlisi. Hayotiy hikoyalarim va pyesalarim orqali odamlarga mehr bilan nazar soldim.",
    "audioKey": "chekhov"
  },
  {
    "id": "marginoniy",
    "subject": "law",
    "name": "Burhoniddin al-Marg‘inoniy",
    "era": "1123–1197",
    "title": "Buyuk huquqshunos va faqih",
    "discTitle": "«Al-Hidoya» va 3D oltin adolat tarozisi",
    "discDesc": "800 yildan ortiq vaqt davomida dunyo huquqshunosligida eng nufuzli manba sifatida o‘qitiladi.",
    "bio": "Farg‘ona vodiysida tug‘ilib, Samarqandda ijod qilgan buyuk olim. Uning «Al-Hidoya» asari ko‘plab tillarga tarjima qilingan.",
    "facts": [
      "«Al-Hidoya» — 57 kitobdan iborat",
      "Farg‘ona va Samarqandda ijod qilgan",
      "Xalqaro huquqiy meros"
    ],
    "speech": "Men Burhoniddin al-Marg'inoniyman. Adolat va halollikka asoslangan Al-Hidoya asarim asrlar davomida huquqshunoslikda asosiy qo'llanma bo'lib xizmat qilmoqda.",
    "audioKey": "marginoniy"
  },
  {
    "id": "hammurapi",
    "subject": "law",
    "name": "Hammurapi",
    "era": "mil. avv. 1810–1750",
    "title": "Ilk yozma qonunlar majmuasi muallifi",
    "discTitle": "Hammurapi qonunlari (282 modda)",
    "discDesc": "Insoniyat tarixidagi eng qadimgi va to‘liq saqlanib qolgan yozma qonunlar to‘plami.",
    "bio": "Qadimgi Bobil podshohi. Qonunlarni hamma ko‘rishi va bilishi uchun tosh ustunga o‘yib yozdirgan.",
    "facts": [
      "282 moddali qonunlar",
      "Bazalt ustunga o‘yilgan",
      "Ilk yozma huquq tizimi"
    ],
    "speech": "Men Bobil podshohi Hammurapiman. Adolatni mustahkamlash uchun tarixdagi ilk yozma qonunlar majmuasini yaratib, tosh ustunga yozdirdim.",
    "audioKey": "hammurapi"
  },
  {
    "id": "montesquieu",
    "subject": "law",
    "name": "Sharl de Monteskye",
    "era": "1689–1755",
    "title": "Hokimiyatlar bo‘linishi nazariyasi muallifi",
    "discTitle": "«Qonunlar ruhi»",
    "discDesc": "Zamonaviy demokratik davlatlar konstitutsiyasining asosiy g‘oyasini yaratgan.",
    "bio": "Fransuz faylasufi va huquqshunosi. U qonun chiqaruvchi, ijro etuvchi va sud hokimiyati alohida bo‘lishi kerakligini asoslagan.",
    "facts": [
      "Hokimiyatlar bo‘linishi tamoyili",
      "«Qonunlar ruhi» (1748)",
      "Konstitutsion huquq asosi"
    ],
    "speech": "Men Sharl de Monteskyeman. Qonunlar ruhi asarimda adolatli davlat uchun hokimiyatlar bo'linishi zarurligini asoslab berdim.",
    "audioKey": "montesquieu"
  },
  {
    "id": "locke",
    "subject": "law",
    "name": "Jon Lokk",
    "era": "1632–1704",
    "title": "Inson huquqlari va erkinlik nazariyotchisi",
    "discTitle": "Tabiiy huquqlar falsafasi",
    "discDesc": "Har bir inson tug‘ilgandan hayot, erkinlik va mulk huquqiga egaligini ilgari surgan.",
    "bio": "Ingliz faylasufi va siyosiy mutafakkiri. Uning g‘oyalari ko‘plab davlatlarning huquqiy hujjatlariga kirgan.",
    "facts": [
      "Hayot, erkinlik va mulk huquqi",
      "Ijtimoiy shartnoma g‘oyasi",
      "Zamonaviy demokratiya asoschisi"
    ],
    "speech": "Men Jon Lokkman. Har bir inson tug'ilishidan hayot, erkinlik va mulk huquqiga ega ekanini ta'kidlab, inson huquqlari falsafasiga asos soldim.",
    "audioKey": "locke"
  },
  {
    "id": "mozart",
    "subject": "music",
    "name": "V. A. Motsart",
    "era": "1756–1791",
    "title": "Buyuk avstriyalik bastakor",
    "discTitle": "600 dan ortiq klassik asar va 3D skripka",
    "discDesc": "5 yoshidayoq musiqa yoza boshlagan, simfoniya, opera va konsertlar ustasi.",
    "bio": "Vena klassik maktabining eng yorqin vakillaridan biri. Uning musiqalari inson xotirasi va ijodkorligiga ijobiy ta’sir ko‘rsatadi.",
    "facts": [
      "600+ musiqa asari muallifi",
      "5 yoshidan kuy bastalagan",
      "«Sehrli nay», «Rekviyem»"
    ],
    "speech": "Men Volfgang Amadey Motsartman. Musiqa — inson qalbining eng go'zal tili. Men olti yuzdan ortiq simfoniya, konsert va operalar yaratdim.",
    "audioKey": "mozart"
  },
  {
    "id": "beethoven",
    "subject": "music",
    "name": "Lyudvig van Betxoven",
    "era": "1770–1827",
    "title": "Iroda va simfonik musiqa dahosi",
    "discTitle": "«Oy sonatasi» va 9-simfoniya",
    "discDesc": "Eshitish qobiliyatini yo‘qotganiga qaramay, eng buyuk asarlarini yaratgan.",
    "bio": "Nemis bastakori va pianinochisi. Uning 9-simfoniyasi Yevropa madaniy merosining eng yuksak namunalaridan.",
    "facts": [
      "9 ta buyuk simfoniya",
      "«Oy sonatasi» va «Elizaga»",
      "Eshitmasdan asarlar yaratgan"
    ],
    "speech": "Men Lyudvig van Betxovenman. Eshitish qobiliyatimni yo'qotsam-da, musiqani qalbim bilan his qilib, eng buyuk simfoniyalarimni yaratdim.",
    "audioKey": "beethoven"
  },
  {
    "id": "farobi",
    "subject": "music",
    "name": "Abu Nasr Forobiy",
    "era": "873–950",
    "title": "«Ikkinchi muallim» va musiqashunos alloma",
    "discTitle": "«Katta musiqa kitobi» (Kitob al-musiqiy al-kabir)",
    "discDesc": "Tovush fizikasi, ritm, nota va cholg‘u asboblari nazariyasini yaratgan.",
    "bio": "Sharqning buyuk faylasufi va musiqashunosi. Arastudan keyin «Muallim us-soniy» (Ikkinchi muallim) unvoniga sazovor bo‘lgan.",
    "facts": [
      "«Katta musiqa kitobi» muallifi",
      "Musiqa terapiyasi asoschilaridan",
      "«Ikkinchi muallim» unvoni"
    ],
    "speech": "Men Abu Nasr Forobiyman. Musiqaning inson ruhiyati va salomatligiga ta'sirini o'rganib, Katta musiqa kitobini yaratdim.",
    "audioKey": "farobi"
  },
  {
    "id": "bach",
    "subject": "music",
    "name": "Iogann Sebastyan Bax",
    "era": "1685–1750",
    "title": "Polifoniya va barokko musiqasi ustasi",
    "discTitle": "1000 dan ortiq barokko asarlari",
    "discDesc": "Matematik aniqlik va chuqur hissiyot uyg‘unlashgan fuga hamda organ musiqalari.",
    "bio": "Nemis bastakori va organchisi. Uning ijodi ko‘plab keyingi bastakorlarga ilhom manbai bo‘lgan.",
    "facts": [
      "«Yaxshi temperlangan klavir»",
      "Polifoniya va fuga dahosi",
      "1000+ musiqa asari"
    ],
    "speech": "Men Iogann Sebastyan Baxman. Garmoniya va polifoniya qonunlarini mukammallashtirib, barokko musiqasining cho'qqisini yaratdim.",
    "audioKey": "bach"
  },
  {
    "id": "coubertin",
    "subject": "pe",
    "name": "Pyer de Kuberten",
    "era": "1863–1937",
    "title": "Zamonaviy Olimpiya o‘yinlarining asoschisi",
    "discTitle": "3D Olimpiya mash’ali va dafna halqalari",
    "discDesc": "Sport orqali xalqlar o‘rtasida tinchlik, do‘stlik va sog‘lom hayotni targ‘ib qilgan.",
    "bio": "Fransuz pedagogi va tarixchisi. 1894-yilda Xalqaro Olimpiya qo‘mitasini tuzib, 1896-yilda ilk zamonaviy o‘yinlarni o‘tkazgan.",
    "facts": [
      "1896-yil ilk zamonaviy Olimpiada",
      "5 qit’a birlashuv ramzi",
      "«Muhimi — ishtirok etish» shiori"
    ],
    "speech": "Men Pyer de Kubertenman. Zamonaviy Olimpiya o'yinlariga asos solib, sport orqali dunyoda tinchlik, do'stlik va sog'lom hayotni targ'ib qildim.",
    "audioKey": "coubertin"
  },
  {
    "id": "m_ali",
    "subject": "pe",
    "name": "Muhammad Ali",
    "era": "1942–2016",
    "title": "Afsonaviy boks chempioni va tinchlik elchisi",
    "discTitle": "Olimpiya oltin medali va chempionlik merosi",
    "discDesc": "«Kapalakdek uch, aridek chaq» shiori bilan boks tarixida o‘chmas iz qoldirgan.",
    "bio": "Og‘ir vaznda uch karra jahon chempioni va 1960-yilgi Olimpiya g‘olibi.",
    "facts": [
      "1960-yil Olimpiya chempioni",
      "3 karra jahon chempioni",
      "«Asr sportchisi» unvoni"
    ],
    "speech": "Men Muhammad Aliman. Iroda, tezlik va o'zingga ishonch orqali har qanday cho'qqini zabt etish mumkinligini uch karra jahon chempioni bo'lib isbotladim.",
    "audioKey": "m_ali"
  },
  {
    "id": "jalolov",
    "subject": "pe",
    "name": "Bahodir Jalolov",
    "era": "1994–hozir",
    "title": "O‘zbekistonlik 2 karra Olimpiya chempioni",
    "discTitle": "2 karra Olimpiya oltin medali",
    "discDesc": "Tokio-2020 va Parij-2024 Olimpiya o‘yinlarida O‘zbekiston bayrog‘ini yuksakka ko‘targan.",
    "bio": "O‘zbekistonning faxri bo‘lgan og‘ir vaznli bokschi, jahon va ikki karra Olimpiya chempioni.",
    "facts": [
      "Tokio-2020 Olimpiya chempioni",
      "Parij-2024 Olimpiya chempioni",
      "Jahon chempioni"
    ],
    "speech": "Men Bahodir Jalolovman. Tinimsiz mehnat va vatanimiz ishonchi tufayli ikki karra Olimpiya chempioni bo'lib, O'zbekiston bayrog'ini yuksakka ko'tardim.",
    "audioKey": "jalolov"
  },
  {
    "id": "chusovitina",
    "subject": "pe",
    "name": "Oksana Chusovitina",
    "era": "1975–hozir",
    "title": "8 marta Olimpiya o‘yinlari ishtirokchisi",
    "discTitle": "Ginnes rekordchisi — 8 ta Olimpiada",
    "discDesc": "Jahon sport gimnastikasida chidamlilik va sadoqatning tirik afsonasi.",
    "bio": "O‘zbekistonlik mashhur gimnastikachi. Olimpiya chempioni va ko‘p karra jahon chempioni.",
    "facts": [
      "8 ta Olimpiadada qatnashgan",
      "1992-yil Olimpiya chempioni",
      "Ginnes rekordlari kitobiga kirgan"
    ],
    "speech": "Men Oksana Chusovitinaman. Sportga sadoqat va matonat tufayli sakkizta Olimpiya o'yinlarida ishtirok etib, O'zbekiston sharafini himoya qildim.",
    "audioKey": "chusovitina"
  }
]

OLIMLAR_BY_ID = {s["id"]: s for s in OLIMLAR_SCHOLARS}
OLIMLAR_SUBJECT_MAP = {sub["id"]: sub for sub in OLIMLAR_SUBJECTS}


def olimlar_subjects_keyboard() -> InlineKeyboardMarkup:
    """13 ta fan bo'yicha olimlar ro'yxatini ochuvchi tugmalar."""
    rows = []
    for i in range(0, len(OLIMLAR_SUBJECTS), 2):
        row = []
        for j in range(2):
            if i + j < len(OLIMLAR_SUBJECTS):
                sub = OLIMLAR_SUBJECTS[i + j]
                row.append(
                    InlineKeyboardButton(
                        text=f"{sub['icon']} {sub['label']}",
                        callback_data=f"olim_subj:{sub['id']}",
                    )
                )
        rows.append(row)

    webapp_url = get_olimlar_webapp_url()
    if webapp_url.startswith("https://"):
        rows.insert(0, [InlineKeyboardButton(text="🎬 Interaktiv 3D Galereyani ochish (WebApp)", web_app=WebAppInfo(url=webapp_url))])
    rows.append([InlineKeyboardButton(text="📥 3D Galereya HTML faylini yuklab olish", callback_data="olim_send_html")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def olimlar_list_keyboard(subject_id: str) -> InlineKeyboardMarkup:
    """Tanlangan fan bo'yicha 4 ta olim tugmasini qaytaradi."""
    scholars = [s for s in OLIMLAR_SCHOLARS if s["subject"] == subject_id]
    rows = [
        [InlineKeyboardButton(text=f"👤 {s['name']} ({s['era']})", callback_data=f"olim_show:{s['id']}")]
        for s in scholars
    ]
    rows.append([InlineKeyboardButton(text="⬅️ Fanlar ro'yxatiga qaytish", callback_data="olim_back")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def olimlar_detail_keyboard(sch: dict) -> InlineKeyboardMarkup:
    """Olim kartasi ostidagi tugmalar."""
    rows = []
    webapp_url = get_olimlar_webapp_url()
    if webapp_url.startswith("https://"):
        rows.append([InlineKeyboardButton(text="🎬 Real kino ko'rinishida ochish", web_app=WebAppInfo(url=webapp_url))])
    rows.append([InlineKeyboardButton(text="📥 3D Galereya HTML faylini yuklash", callback_data="olim_send_html")])
    rows.append([InlineKeyboardButton(text="⬅️ Shu fan olimlari", callback_data=f"olim_subj:{sch['subject']}")])
    rows.append([InlineKeyboardButton(text="📚 Barcha fanlar", callback_data="olim_back")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@dp.message(Command("olimlar"))
@dp.message(F.text == "👨‍🔬 Olimlar (3D Galereya)")
async def open_olimlar_menu(message: Message):
    """52 ta olim va realistik 3D galereya bo'limini ochadi."""
    text = (
        "👨‍🔬 <b>Buyuk olimlar va realistik 3D kashfiyotlar</b>\n\n"
        "• <b>13 ta fan</b>, jami <b>52 nafar buyuk olim</b>\n"
        "• Barchasida <b>real kino portreti</b> va <b>avtomatik o'zbekcha studiya ovozi</b>\n\n"
        "Quyidan fanni tanlang yoki to'liq interaktiv HTML galereyani oching:"
    )
    await message.answer(text, parse_mode="HTML", reply_markup=olimlar_subjects_keyboard())


@dp.callback_query(F.data == "olim_back")
async def olim_back_callback(callback: CallbackQuery):
    text = (
        "👨‍🔬 <b>Buyuk olimlar va realistik 3D kashfiyotlar</b>\n\n"
        "Fanni tanlang (har bir fanda 4 ta olim):"
    )
    try:
        await callback.message.edit_text(text, parse_mode="HTML", reply_markup=olimlar_subjects_keyboard())
    except Exception:
        await callback.message.answer(text, parse_mode="HTML", reply_markup=olimlar_subjects_keyboard())
    await callback.answer()


@dp.callback_query(F.data.startswith("olim_subj:"))
async def olim_subject_callback(callback: CallbackQuery):
    subject_id = callback.data.split(":", 1)[1]
    sub = OLIMLAR_SUBJECT_MAP.get(subject_id)
    if not sub:
        await callback.answer("Fan topilmadi.", show_alert=True)
        return
    text = f"{sub['icon']} <b>{esc(sub['label'])} — buyuk olimlar</b>\n\nOlimni tanlang:"
    try:
        await callback.message.edit_text(text, parse_mode="HTML", reply_markup=olimlar_list_keyboard(subject_id))
    except Exception:
        await callback.message.answer(text, parse_mode="HTML", reply_markup=olimlar_list_keyboard(subject_id))
    await callback.answer()


@dp.callback_query(F.data.startswith("olim_show:"))
async def olim_show_callback(callback: CallbackQuery):
    sch_id = callback.data.split(":", 1)[1]
    sch = OLIMLAR_BY_ID.get(sch_id)
    if not sch:
        await callback.answer("Olim topilmadi.", show_alert=True)
        return
    sub = OLIMLAR_SUBJECT_MAP.get(sch["subject"], {"icon": "📚", "label": ""})
    facts_text = "\n".join(f"• {esc(f)}" for f in sch.get("facts", []))
    text = (
        f"{sub['icon']} <b>{esc(sub['label'])}</b> | ⏳ <i>{esc(sch['era'])}</i>\n\n"
        f"👤 <b>{esc(sch['name'])}</b>\n"
        f"<i>{esc(sch['title'])}</i>\n\n"
        f"{esc(sch['bio'])}\n\n"
        f"✨ <b>Asosiy kashfiyot:</b> {esc(sch['discTitle'])}\n"
        f"{esc(sch['discDesc'])}\n\n"
        f"📌 <b>Muhim faktlar:</b>\n{facts_text}"
    )
    kb = olimlar_detail_keyboard(sch)

    # Agar bot yonida assets/portrait_<id>.webp bo'lsa, rasm bilan yuboradi
    portrait_file = os.path.join(OLIMLAR_ASSETS_DIR, f"portrait_{sch['id']}.webp")
    if sch["id"] in ("ulugbek_hist", "ulugbek_math"):
        portrait_file = os.path.join(OLIMLAR_ASSETS_DIR, "portrait_ulugbek.webp")
    elif sch["id"] == "amir_temur":
        portrait_file = os.path.join(OLIMLAR_ASSETS_DIR, "portrait_temur.webp")
    elif sch["id"] == "alisher_navoiy":
        portrait_file = os.path.join(OLIMLAR_ASSETS_DIR, "portrait_navoiy.webp")
    elif sch["id"] == "al_xorazmiy":
        portrait_file = os.path.join(OLIMLAR_ASSETS_DIR, "portrait_xorazmiy.webp")

    if os.path.exists(portrait_file):
        with open(portrait_file, "rb") as pf:
            await callback.message.answer_photo(
                photo=BufferedInputFile(pf.read(), filename=f"{sch['id']}.webp"),
                caption=text[:1024],
                parse_mode="HTML",
                reply_markup=kb,
            )
    else:
        try:
            await callback.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
        except Exception:
            await callback.message.answer(text, parse_mode="HTML", reply_markup=kb)

    # Agar bot yonida assets/<audioKey>.mp3 bo'lsa, real o'zbekcha ovozni ham yuboradi
    audio_key = sch.get("audioKey", "")
    audio_file = os.path.join(OLIMLAR_ASSETS_DIR, f"{audio_key}.mp3")
    if audio_key and os.path.exists(audio_file):
        with open(audio_file, "rb") as af:
            await callback.message.answer_audio(
                audio=BufferedInputFile(af.read(), filename=f"{audio_key}.mp3"),
                title=f"{sch['name']} — o'z ovozida",
                performer="Karmana Ta'lim Platformasi",
            )
    await callback.answer()


@dp.callback_query(F.data == "olim_send_html")
async def olim_send_html_callback(callback: CallbackQuery):
    if not os.path.exists(OLIMLAR_HTML_PATH):
        await callback.answer(
            "olimlar_3d_galereya.html fayli bot yonidagi papkaga joylashtirilmagan.",
            show_alert=True,
        )
        return
    await callback.answer("⏳ 3D Galereya yuborilmoqda...")
    with open(OLIMLAR_HTML_PATH, "rb") as f:
        await callback.message.answer_document(
            document=BufferedInputFile(f.read(), filename="olimlar_3d_galereya.html"),
            caption=(
                "🎬 <b>Olimlar — 3D Galereya</b>\n"
                "• 52 / 52 olim real kino ko'rinishida\n"
                "• 52 / 52 real o'zbekcha avtomatik ovoz\n"
                "• 13 ta realistik 3D kashfiyot\n\n"
                "<i>Faylni oching — brauzerda internetsiz ham ishlaydi!</i>"
            ),
            parse_mode="HTML",
        )


@dp.message()
async def fallback_handler(message: Message, state: FSMContext):
    """Noma'lum xabar yuborilganda foydalanuvchiga menyuni ko'rsatadi."""
    current_state = await state.get_state()
    if current_state is None:
        uid = message.from_user.id
        user = get_user(uid)
        if not user and not _is_admin_user(uid):
            await _start_registration_flow(message, state)
        else:
            await message.answer(
                "Quyidagi menyudan kerakli bo'limni tanlang:",
                reply_markup=main_menu_keyboard(uid),
            )


async def main():
    """24/7 rejimda bazani tayyorlaydi, HTTP keep-alive va Telegram pollingni uzluksiz yuritadi."""
    init_db()
    start_keep_alive_server()

    bot = Bot(token=BOT_TOKEN)
    try:
        while True:
            try:
                print("⏳ Telegram serveri tekshirilmoqda...", flush=True)
                me = await bot.get_me()
                await bot.delete_webhook(drop_pending_updates=False)
                print(
                    f"✅ Bot 24/7 rejimda ishga tushdi: @{me.username} (ID: {me.id}) | ADMIN_ID: {SUPER_ADMIN_ID}",
                    flush=True,
                )

                await dp.start_polling(
                    bot,
                    handle_signals=False,
                    polling_timeout=25,
                    allowed_updates=["message", "callback_query"],
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                err_name = type(exc).__name__
                err_msg = str(exc)
                if "Conflict" in err_name or "getUpdates" in err_msg:
                    print(
                        "⚠️ Eski ulanish bilan to'qnashuv (Conflict). 5 soniyada qayta ulaniladi...",
                        flush=True,
                    )
                    await asyncio.sleep(5)
                else:
                    print(
                        f"⚠️ Ulanish uzildi ({err_name}): {err_msg} — 5 soniyada avtomatik qayta ishga tushadi...",
                        flush=True,
                    )
                    await asyncio.sleep(5)
    finally:
        try:
            await bot.session.close()
        except Exception:
            pass


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    
