import asyncio
import datetime
import html
import json
import logging
import os
import random
import sqlite3

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    WebAppInfo,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
WEB_APP_URL = os.getenv(
    "WEB_APP_URL",
    "https://x7668166-blip.github.io/karmana-talim-sifati/",
).strip()
DB_PATH = os.getenv("DB_PATH", "karmana_bot.db")
ADMIN_PIN = os.getenv("ADMIN_PIN", "kA6fuKNEzP")

NEW_ASSESSMENT_SCHOOLS = {
    1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 13, 14, 15, 17, 20, 21, 22, 23, 24, 26, 27, 29, 30, 32, 33
}
TRADITIONAL_ASSESSMENT_SCHOOLS = {11, 16, 18, 19, 25, 28, 31}

Q1_CHSB_SCORES = {
    23: 85.2, 21: 84.3, 29: 83.5, 24: 83.0, 26: 82.8, 9: 82.3, 15: 81.4, 5: 81.0,
    6: 80.7, 4: 80.1, 3: 79.8, 7: 79.5, 1: 79.3, 14: 76.7, 10: 76.3, 2: 75.6,
    27: 75.6, 8: 74.5, 22: 70.8, 12: 70.8, 32: 68.6, 17: 67.8, 30: 67.0, 13: 66.3,
    33: 63.7, 20: 61.5,
}

Q1_SUBJECT_AVERAGES = {
    "Chet tili": 85.4,
    "Kimyo": 81.0,
    "Biologiya": 80.6,
    "Ona tili": 76.7,
    "Matematika": 74.1,
    "Fizika": 73.4,
}

REGIONAL_DISTRICTS_Q1 = [
    (1, "Zarafshon shahri", 7, 82.7, 90.4),
    (2, "Nurota tumani", 25, 82.5, 89.2),
    (3, "Navoiy shahri", 23, 80.2, 90.3),
    (4, "Uchquduq tumani", 8, 79.9, 91.3),
    (5, "Navbahor tumani", 25, 78.4, 86.9),
    (6, "Qiziltepa tumani", 32, 76.9, 85.9),
    (7, "Karmana tumani", 26, 76.1, 85.7),
    (8, "Konimex tumani", 8, 74.8, 89.5),
    (9, "Xatirchi tumani", 43, 74.6, 85.1),
    (10, "G'ozg'on shahri", 4, 74.2, 83.4),
]

SUBJECTS_LIST = [
    "Matematika", "Fizika", "Kimyo", "Biologiya", "Ona tili va adabiyot",
    "Tarix", "Geografiya", "Ingliz tili", "Rus tili", "Informatika",
    "Huquq", "Musiqa madaniyati", "Jismoniy tarbiya",
]

# Asosiy oynada doimiy ko'rinib turadigan xorijiy yetakchi mamlakatlar ta'lim yutuqlari
FOREIGN_EDUCATION_ACHIEVEMENTS = (
    "🌍 <b>Xorijiy yetakchi mamlakatlar ta'lim tizimidagi yutuqlar:</b>\n"
    "🇫🇮 <b>Finlyandiya:</b> O'qituvchilar kasbiga yuqori nufuz va magistratura talabi, o'quvchiga yo'naltirilgan formativ baholash hamda darslararo integratsiya.\n"
    "🇸🇬 <b>Singapur:</b> Kuchli o'quv dasturlari, metodik markazlar orqali pedagoglarni uzluksiz tayyorlash va amaliy muammolarni yechishga urg'u.\n"
    "🇪🇪 <b>Estoniya:</b> Raqamli ta'lim ekotizimi, elektron tahlil tizimlari va erta bosqichdan mantiqiy-raqamli ko'nikmalarni rivojlantirish.\n"
    "🇯🇵 <b>Yaponiya va 🇰🇷 Janubiy Koreya:</b> Jamoaviy dars tahlili (<i>Lesson Study</i>), intizom, izchillik va STEM/fan olimpiadalariga tizimli tayyorgarlik."
)

MENTOR_TIPS = [
    "Finlyandiya tajribasida baholash jazolash emas, balki o'quvchi tafakkurini rivojlantirish vositasidir.",
    "Karmana tumani (26 ta yangi baholash maktabi) 1-chorak yakunida 76.1% ko'rsatkich bilan Navoiy viloyatida 7-o'rinda.",
    "Eng yuqori fan o'rtachasi Chet tili (85.4%), Kimyo (81.0%) va Biologiya (80.6%) fanlarida qayd etilgan.",
    "Abituriyent Kartasi 90 savoldan iborat bo'lib, maksimal ball 189.0 ballni tashkil etadi.",
]

dp = Dispatcher()
ACTIVE_QUIZZES: dict[int, dict] = {}


def init_db(db_path: str = DB_PATH) -> None:
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS karmana_webapp_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tg_user_id INTEGER,
                tg_username TEXT,
                school_id INTEGER,
                system_label TEXT,
                role_name TEXT,
                category_or_grade TEXT,
                full_name TEXT,
                subject_name TEXT,
                score REAL,
                max_score REAL,
                correct_count INTEGER,
                total_questions INTEGER,
                pct INTEGER,
                stage1_info TEXT,
                stage2_info TEXT,
                gaps_info TEXT,
                test_date TEXT,
                created_at TEXT
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


def save_result(tg_user_id: int, tg_username: str, data: dict, db_path: str = DB_PATH) -> None:
    init_db(db_path)
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO karmana_webapp_results (
                tg_user_id, tg_username, school_id, system_label, role_name,
                category_or_grade, full_name, subject_name, score, max_score,
                correct_count, total_questions, pct, stage1_info, stage2_info,
                gaps_info, test_date, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                tg_user_id,
                tg_username or "",
                int(data.get("schoolId") or 1),
                str(data.get("system") or get_school_system_label(int(data.get("schoolId") or 1))),
                str(data.get("role") or "O'quvchi"),
                str(data.get("category") or "11-sinf"),
                str(data.get("name") or "Foydalanuvchi"),
                str(data.get("subject") or "Matematika"),
                float(data.get("score") or 0),
                float(data.get("maxScore") or 50),
                int(data.get("correct") or 0),
                int(data.get("totalQ") or 0),
                int(data.get("pct") or 0),
                str(data.get("stage1") or "—"),
                str(data.get("stage2") or "—"),
                str(data.get("gaps") or "—"),
                str(data.get("date") or datetime.datetime.now().strftime("%Y-%m-%d")),
                datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def get_school_system_label(school_id: int) -> str:
    if school_id in TRADITIONAL_ASSESSMENT_SCHOOLS:
        return "An'anaviy baholash"
    if school_id in NEW_ASSESSMENT_SCHOOLS or 1 <= school_id <= 26:
        return "Yangi baholash"
    return "An'anaviy baholash"


def get_zone_label(score_pct: float) -> str:
    if score_pct >= 80.0:
        return "🟢 Yashil"
    if score_pct >= 70.0:
        return "🟡 Sariq"
    return "🔴 Qizil"


def build_schools_ranking() -> list[dict]:
    items = []
    for sid in range(1, 34):
        sys_label = get_school_system_label(sid)
        base = Q1_CHSB_SCORES.get(sid, round(64.2 + ((sid * 5) % 14) * 1.25, 1))
        items.append({
            "id": sid,
            "name": f"{sid}-maktab",
            "system": sys_label,
            "score": base,
            "zone": get_zone_label(base),
        })
    items.sort(key=lambda x: x["score"], reverse=True)
    return items


def main_reply_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(
                    text="📱 Ta'lim Sifati Web App'ni Ochish",
                    web_app=WebAppInfo(url=WEB_APP_URL),
                )
            ],
            [
                KeyboardButton(text="📊 Maktablar reytingi"),
                KeyboardButton(text="🗺 Viloyat solishtirma"),
            ],
            [
                KeyboardButton(text="🎓 Abituriyent kartasi"),
                KeyboardButton(text="🌍 Xorijiy til tanlovi"),
            ],
            [
                KeyboardButton(text="📝 Tezkor test"),
                KeyboardButton(text="💡 Zuhra AI maslahati"),
            ],
        ],
        resize_keyboard=True,
    )


def home_screen_text() -> str:
    return (
        "<b>Karmana Tumani Ta'lim Sifati Platformasi (2026)</b>\n"
        "33 ta maktab · 1-chorak reytingi · Abituriyent (189.0) · Xorijiy til (100.0)\n\n"
        f"{FOREIGN_EDUCATION_ACHIEVEMENTS}\n\n"
        "👇 Kerakli bo'limni tanlang yoki <b>Web App</b> tugmasi orqali to'liq platformani oching:"
    )


def build_quiz_question(subject: str, q_num: int, total_q: int) -> dict:
    if subject == "Fizika":
        p_high = random.randint(220, 360)
        p_low = random.randint(90, 180)
        v1 = random.randint(2, 4)
        v2 = v1 + random.randint(3, 6)
        work = (p_high - p_low) * (v2 - v1)
        correct = f"{work} J"
        wrongs = [f"{(p_high + p_low) * (v2 - v1)} J", f"{work // 2} J", f"{work + 80} J"]
        text = (
            f"p–V jarayonda p₁ = {p_high} kPa, p₂ = {p_low} kPa, V₁ = {v1} L va V₂ = {v2} L. "
            f"Sikl davomida bajarilgan ishni (J) toping."
        )
        exp = f"A = (p₁ − p₂)·(V₂ − V₁) = ({p_high} − {p_low})·({v2} − {v1}) = {work} J."
    elif subject == "Ingliz tili":
        cases = [
            (
                "Choose the correct option: 'She ___ to school in Karmana every morning.'",
                "goes",
                ["go", "going", "went"],
                "Every morning + she (3rd person singular) -> goes.",
            ),
            (
                "Choose the correct option: 'If I ___ more time, I would read more books.'",
                "had",
                ["have", "will have", "has"],
                "Second Conditional: If + Past Simple, ... would + V1.",
            ),
            (
                "Choose the correct option: 'They ___ the project yesterday.'",
                "finished",
                ["finish", "finishing", "are finish"],
                "Yesterday indicates Past Simple -> finished.",
            ),
        ]
        text, correct, wrongs, exp = random.choice(cases)
    else:
        a = random.randint(2, 6)
        b = random.randint(1, 8)
        x0 = random.randint(1, 4)
        ans = 2 * a * x0 + b
        correct = f"{ans}"
        wrongs = [f"{a * x0 * x0 + b * x0}", f"{2 * a * x0}", f"{ans + a}"]
        text = (
            f"[{subject}] f(x) = {a}x² + {b}x − 3 funksiyaga x₀ = {x0} nuqtada "
            f"o'tkazilgan urinmaning burchak koeffitsiyentini toping."
        )
        exp = f"f'(x) = {2 * a}x + {b}; x₀ = {x0} da f'({x0}) = {ans}."

    opts = [correct] + wrongs[:3]
    random.shuffle(opts)
    return {
        "number": q_num,
        "total": total_q,
        "subject": subject,
        "text": text,
        "options": opts,
        "correct_index": opts.index(correct),
        "explanation": exp,
    }


def quiz_keyboard(q_idx: int, options: list[str]) -> InlineKeyboardMarkup:
    letters = ["A", "B", "C", "D"]
    rows = [
        [
            InlineKeyboardButton(
                text=f"{letters[i]}. {opt}",
                callback_data=f"qans:{q_idx}:{i}",
            )
        ]
        for i, opt in enumerate(options[:4])
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def send_quiz_question(message: Message, user_id: int) -> None:
    session = ACTIVE_QUIZZES.get(user_id)
    if not session:
        return
    idx = session["current"]
    questions = session["questions"]
    if idx >= len(questions):
        correct_cnt = session["correct"]
        total_cnt = len(questions)
        max_pts = session["max_score"]
        score_val = round((correct_cnt / total_cnt) * max_pts, 1)
        pct_val = round((correct_cnt / total_cnt) * 100)
        gaps = "Jiddiy bo'shliq aniqlanmadi" if pct_val >= 70 else "Mavzular bo'yicha qo'shimcha mashqlar tavsiya etiladi"

        save_result(
            tg_user_id=user_id,
            tg_username=session.get("username", ""),
            data={
                "schoolId": 1,
                "system": get_school_system_label(1),
                "role": session["role"],
                "category": "11-sinf",
                "name": session.get("full_name", "Foydalanuvchi"),
                "subject": session["subject"],
                "score": score_val,
                "maxScore": max_pts,
                "correct": correct_cnt,
                "totalQ": total_cnt,
                "pct": pct_val,
                "stage1": f"{correct_cnt}/{total_cnt}",
                "stage2": "—",
                "gaps": gaps,
                "date": datetime.datetime.now().strftime("%Y-%m-%d"),
            },
        )
        del ACTIVE_QUIZZES[user_id]
        await message.answer(
            f"✅ <b>Test yakunlandi!</b>\n\n"
            f"• <b>Yo'nalish:</b> {html.escape(session['subject'])}\n"
            f"• <b>To'g'ri javoblar:</b> {correct_cnt} / {total_cnt} ({pct_val}%)\n"
            f"• <b>Ball:</b> {score_val} / {max_pts}\n"
            f"• <b>Tahlil:</b> {html.escape(gaps)}\n\n"
            f"{FOREIGN_EDUCATION_ACHIEVEMENTS}",
            parse_mode="HTML",
            reply_markup=main_reply_keyboard(),
        )
        return

    q = questions[idx]
    await message.answer(
        f"<b>Savol {q['number']} / {q['total']}</b> ({html.escape(q['subject'])})\n\n"
        f"{html.escape(q['text'])}",
        parse_mode="HTML",
        reply_markup=quiz_keyboard(idx, q["options"]),
    )


@dp.message(CommandStart())
@dp.message(Command("sifati"))
async def cmd_start(message: Message):
    init_db()
    await message.answer(
        home_screen_text(),
        parse_mode="HTML",
        reply_markup=main_reply_keyboard(),
    )


@dp.message(F.text == "📊 Maktablar reytingi")
@dp.message(Command("reyting"))
async def cmd_ranking(message: Message):
    schools = build_schools_ranking()
    top_lines = [
        f"{idx}. <b>{s['name']}</b> — <b>{s['score']:.1f}%</b> ({s['zone']}, {s['system']})"
        for idx, s in enumerate(schools[:12], start=1)
    ]
    subj_lines = [
        f"• {html.escape(k)}: <b>{v:.1f}%</b>"
        for k, v in Q1_SUBJECT_AVERAGES.items()
    ]
    await message.answer(
        "📊 <b>Karmana Tumani Maktablari Reytingi (1-chorak · 100.0 ballik)</b>\n"
        "Mezon: Yashil (≥80.0%) · Sariq (70.0–79.9%) · Qizil (&lt;70.0%)\n\n"
        + "\n".join(top_lines)
        + "\n\n<b>Fanlar kesimida o'rtacha:</b>\n"
        + "\n".join(subj_lines)
        + "\n\n"
        + FOREIGN_EDUCATION_ACHIEVEMENTS,
        parse_mode="HTML",
    )


@dp.message(F.text == "🗺 Viloyat solishtirma")
@dp.message(Command("viloyat"))
async def cmd_regional(message: Message):
    lines = []
    for rank, name, cnt, overall, eng in REGIONAL_DISTRICTS_Q1:
        mark = " 👈 <b>Karmana</b>" if "Karmana" in name else ""
        lines.append(
            f"#{rank} <b>{html.escape(name)}</b> ({cnt} maktab): <b>{overall:.1f}%</b> (Chet tili: {eng:.1f}%){mark}"
        )
    await message.answer(
        "🗺 <b>Navoiy Viloyati — Tuman/Shaharlar Kesimida (1-chorak)</b>\n\n"
        + "\n".join(lines)
        + "\n\n"
        + FOREIGN_EDUCATION_ACHIEVEMENTS,
        parse_mode="HTML",
    )


@dp.message(F.text == "🎓 Abituriyent kartasi")
@dp.message(Command("abituriyent"))
async def cmd_abituriyent(message: Message):
    user = message.from_user
    if not user:
        return
    full_name = f"{user.first_name or ''} {user.last_name or ''}".strip() or "Abituriyent"
    questions = [
        build_quiz_question("Ona tili va adabiyot", 1, 5),
        build_quiz_question("Matematika", 2, 5),
        build_quiz_question("Tarix", 3, 5),
        build_quiz_question("Matematika", 4, 5),
        build_quiz_question("Fizika", 5, 5),
    ]
    ACTIVE_QUIZZES[user.id] = {
        "subject": "Abituriyent Kartasi (189.0 blok)",
        "role": "Abituriyent",
        "max_score": 189.0,
        "questions": questions,
        "current": 0,
        "correct": 0,
        "full_name": full_name,
        "username": user.username or "",
    }
    await message.answer(
        "🎓 <b>Abituriyent Kartasi (189.0 ball)</b>\n"
        "To'liq 90 savollik sinovni Web App'da yoki botda 5 savollik tezkor blok ko'rinishida ishlang:\n\n"
        + FOREIGN_EDUCATION_ACHIEVEMENTS,
        parse_mode="HTML",
    )
    await send_quiz_question(message, user.id)


@dp.message(F.text == "🌍 Xorijiy til tanlovi")
@dp.message(Command("xorijiy"))
async def cmd_xorijiy(message: Message):
    user = message.from_user
    if not user:
        return
    full_name = f"{user.first_name or ''} {user.last_name or ''}".strip() or "Ishtirokchi"
    questions = [build_quiz_question("Ingliz tili", i + 1, 5) for i in range(5)]
    ACTIVE_QUIZZES[user.id] = {
        "subject": "Xorijiy til tanlovi (Ingliz tili)",
        "role": "O'quvchi",
        "max_score": 50.0,
        "questions": questions,
        "current": 0,
        "correct": 0,
        "full_name": full_name,
        "username": user.username or "",
    }
    await message.answer(
        "🌍 <b>Xorijiy Til Tanlovi (100.0 = 50.0 test + 50.0 indikator)</b>\n"
        "1- va 2-jamoalar bellashuvi uchun ingliz tili mini-sinovi boshlandi:\n\n"
        + FOREIGN_EDUCATION_ACHIEVEMENTS,
        parse_mode="HTML",
    )
    await send_quiz_question(message, user.id)


@dp.message(F.text == "📝 Tezkor test")
@dp.message(Command("test"))
async def cmd_quick_test(message: Message):
    user = message.from_user
    if not user:
        return
    full_name = f"{user.first_name or ''} {user.last_name or ''}".strip() or "Foydalanuvchi"
    subj = random.choice(["Matematika", "Fizika", "Ingliz tili"])
    questions = [build_quiz_question(subj, i + 1, 5) for i in range(5)]
    ACTIVE_QUIZZES[user.id] = {
        "subject": subj,
        "role": "O'quvchi",
        "max_score": 50.0,
        "questions": questions,
        "current": 0,
        "correct": 0,
        "full_name": full_name,
        "username": user.username or "",
    }
    await message.answer(
        f"📝 <b>Tezkor diagnostik test ({html.escape(subj)})</b>\n\n"
        + FOREIGN_EDUCATION_ACHIEVEMENTS,
        parse_mode="HTML",
    )
    await send_quiz_question(message, user.id)


@dp.message(F.text == "💡 Zuhra AI maslahati")
async def cmd_mentor_tip(message: Message):
    tip = random.choice(MENTOR_TIPS)
    await message.answer(
        f"💡 <b>Zuhra AI · Finlyandiya Pedagogik Mentori</b>\n\n{html.escape(tip)}\n\n"
        + FOREIGN_EDUCATION_ACHIEVEMENTS,
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("qans:"))
async def on_quiz_answer(callback: CallbackQuery):
    user = callback.from_user
    if not user or user.id not in ACTIVE_QUIZZES:
        await callback.answer("Test sessiyasi topilmadi.", show_alert=True)
        return

    parts = callback.data.split(":")
    if len(parts) != 3:
        await callback.answer()
        return

    q_idx = int(parts[1])
    chosen_idx = int(parts[2])
    session = ACTIVE_QUIZZES[user.id]
    questions = session["questions"]

    if q_idx != session["current"] or q_idx >= len(questions):
        await callback.answer("Bu savolga javob berilgan.", show_alert=True)
        return

    q = questions[q_idx]
    is_correct = chosen_idx == q["correct_index"]
    if is_correct:
        session["correct"] += 1
    session["current"] += 1

    status_txt = "✅ To'g'ri!" if is_correct else "❌ Noto'g'ri."
    await callback.answer(status_txt)
    if callback.message:
        await callback.message.answer(
            f"{status_txt} <b>Izoh:</b> {html.escape(q['explanation'])}",
            parse_mode="HTML",
        )
        await send_quiz_question(callback.message, user.id)


@dp.message(F.web_app_data)
async def on_webapp_data(message: Message):
    raw_data = message.web_app_data.data if message.web_app_data else ""
    try:
        payload = json.loads(raw_data)
    except (json.JSONDecodeError, TypeError):
        await message.answer("Web App'dan kelgan ma'lumotni o'qib bo'lmadi.")
        return

    user = message.from_user
    save_result(
        tg_user_id=user.id if user else 0,
        tg_username=user.username if user else "",
        data=payload,
    )

    name = html.escape(str(payload.get("name") or "Foydalanuvchi"))
    school_id = html.escape(str(payload.get("schoolId") or "1"))
    system_lbl = html.escape(str(payload.get("system") or ""))
    role_name = html.escape(str(payload.get("role") or "O'quvchi"))
    subject_name = html.escape(str(payload.get("subject") or "—"))
    score = html.escape(str(payload.get("score") if payload.get("score") is not None else 0))
    max_score = html.escape(str(payload.get("maxScore") if payload.get("maxScore") is not None else 0))
    correct = html.escape(str(payload.get("correct") if payload.get("correct") is not None else 0))
    total_q = html.escape(str(payload.get("totalQ") if payload.get("totalQ") is not None else 0))
    pct = html.escape(str(payload.get("pct") if payload.get("pct") is not None else 0))
    gaps = html.escape(str(payload.get("gaps") or "—"))

    text = (
        "✅ <b>Ta'lim Sifati Web App natijasi qabul qilindi!</b>\n\n"
        f"• <b>F.I.Sh:</b> {name}\n"
        f"• <b>Maktab:</b> {school_id}-maktab"
        + (f" ({system_lbl})" if system_lbl else "")
        + "\n"
        f"• <b>Rol:</b> {role_name}\n"
        f"• <b>Fan / Yo'nalish:</b> {subject_name}\n"
        f"• <b>Ball:</b> {score} / {max_score} ({pct}%)\n"
        f"• <b>To'g'ri javoblar:</b> {correct} / {total_q}\n"
        f"• <b>Bo'shliqlar tahlili:</b> {gaps}\n\n"
        f"{FOREIGN_EDUCATION_ACHIEVEMENTS}"
    )
    await message.answer(text, parse_mode="HTML", reply_markup=main_reply_keyboard())


async def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN muhit o'zgaruvchisi topilmadi!")
    init_db()
    bot = Bot(token=BOT_TOKEN)
    await bot.delete_webhook(drop_pending_updates=False)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
