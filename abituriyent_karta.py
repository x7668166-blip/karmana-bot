import sqlite3
from aiogram import Router, F
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

ab_karta_router = Router()

DB_PATH = "karmana_talim_pro.db"


def init_abituriyent_karta_db():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS abituriyent_karta (
            user_id INTEGER PRIMARY KEY,
            full_name TEXT NOT NULL,
            school TEXT NOT NULL,
            grade TEXT NOT NULL,
            target_otm TEXT DEFAULT 'Belgilanmagan',
            fan1_name TEXT DEFAULT '1-fan',
            fan1_score REAL DEFAULT 0.0,
            fan2_name TEXT DEFAULT '2-fan',
            fan2_score REAL DEFAULT 0.0,
            majburiy_score REAL DEFAULT 0.0,
            parent_phone TEXT DEFAULT 'Kiritilmagan',
            mentor_note TEXT DEFAULT 'Tavsiya kiritilmagan',
            student_plan TEXT DEFAULT 'Reja kiritilmagan',
            auto_synced_count INTEGER DEFAULT 0,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    # Agar jadval oldin yaratilgan bo'lsa, yangi ustunni xavfsiz qo'shamiz
    cur.execute("PRAGMA table_info(abituriyent_karta)")
    cols = {row[1] for row in cur.fetchall()}
    if "auto_synced_count" not in cols:
        cur.execute(
            "ALTER TABLE abituriyent_karta ADD COLUMN auto_synced_count INTEGER DEFAULT 0"
        )
    conn.commit()
    conn.close()


class AbituriyentKartaFSM(StatesGroup):
    full_name = State()
    school = State()
    grade = State()
    target_otm = State()
    fan1_name = State()
    fan1_score = State()
    fan2_name = State()
    fan2_score = State()
    majburiy_score = State()
    parent_phone = State()
    mentor_note = State()
    student_plan = State()


def _normalize_percent(raw_val) -> float | None:
    """Sonni 0-100 oralig'idagi foizga o'tkazadi."""
    if raw_val is None:
        return None
    try:
        val = float(str(raw_val).replace(",", ".").split("/")[0].strip())
    except (ValueError, TypeError):
        return None
    if val < 0:
        return 0.0
    if val > 100:
        return 100.0
    return round(val, 1)


def sync_karta_from_test_results(user_id: int) -> dict:
    """
    Bazada foydalanuvchining test natijalarini qidiradi va karta fan foizlarini
    avtomatik yangilaydi. Qaytaradi: {"synced": bool, "tests_count": int, "subjects_found": int}
    """
    init_abituriyent_karta_db()
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    cur.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name != 'abituriyent_karta'"
    )
    tables = [r["name"] for r in cur.fetchall()]

    subject_scores: dict[str, list[float]] = {}
    matched_rows = 0

    score_candidates = {"percent", "score_pct", "foiz", "accuracy", "score", "ball", "correct_pct", "result"}
    subj_candidates = {"subject", "fan", "fan_nomi", "subject_name", "topic", "mavzu", "direction", "yoqnalish"}
    total_candidates = {"total", "total_q", "questions_count", "savollar_soni", "max_score"}

    for tbl in tables:
        cur.execute(f"PRAGMA table_info({tbl})")
        info = cur.fetchall()
        col_names = [c["name"] for c in info]
        col_lower = {c["name"].lower(): c["name"] for c in info}

        if "user_id" not in col_lower:
            continue

        uid_col = col_lower["user_id"]
        score_col = next((col_lower[k] for k in score_candidates if k in col_lower), None)
        subj_col = next((col_lower[k] for k in subj_candidates if k in col_lower), None)
        total_col = next((col_lower[k] for k in total_candidates if k in col_lower), None)

        if not score_col:
            continue

        cur.execute(f"SELECT * FROM {tbl} WHERE {uid_col} = ?", (user_id,))
        rows = cur.fetchall()
        for r in rows:
            raw_score = r[score_col]
            pct = _normalize_percent(raw_score)

            # Agar score foiz emas, masalan 18/30 yoki 18 (total=30) ko'rinishida bo'lsa:
            if raw_score is not None and "/" in str(raw_score):
                try:
                    parts = str(raw_score).split("/")
                    a, b = float(parts[0]), float(parts[1])
                    if b > 0:
                        pct = round(max(0.0, min(100.0, (a / b) * 100)), 1)
                except (ValueError, ZeroDivisionError):
                    pass
            elif pct is not None and total_col and r[total_col]:
                try:
                    tot = float(r[total_col])
                    val_num = float(raw_score)
                    if 0 < tot <= 200 and val_num <= tot and tot != 100:
                        pct = round(max(0.0, min(100.0, (val_num / tot) * 100)), 1)
                except (ValueError, ZeroDivisionError):
                    pass

            if pct is None:
                continue

            subj_name = "Umumiy test"
            if subj_col and r[subj_col]:
                subj_name = str(r[subj_col]).strip()

            subject_scores.setdefault(subj_name, []).append(pct)
            matched_rows += 1

    conn.close()

    if matched_rows == 0 or not subject_scores:
        return {"synced": False, "tests_count": 0, "subjects_found": 0}

    # Har bir fan bo'yicha o'rtacha foiz
    averaged = {
        subj: round(sum(vals) / len(vals), 1)
        for subj, vals in subject_scores.items()
    }

    majburiy_vals = []
    main_subjects = []

    for subj, avg_val in averaged.items():
        if "majburiy" in subj.lower():
            majburiy_vals.append(avg_val)
        else:
            main_subjects.append((subj, avg_val))

    # Eng ko'p ishlangan yoki eng muhim asosiy fanlarni tartiblash
    main_subjects.sort(key=lambda item: len(subject_scores[item[0]]), reverse=True)

    conn = sqlite3.connect(DB_PATH, timeout=15)
    cur = conn.cursor()

    updates = ["auto_synced_count = ?", "updated_at = CURRENT_TIMESTAMP"]
    params = [matched_rows]

    if majburiy_vals:
        maj_avg = round(sum(majburiy_vals) / len(majburiy_vals), 1)
        updates.append("majburiy_score = ?")
        params.append(maj_avg)

    if len(main_subjects) >= 1:
        updates.extend(["fan1_name = ?", "fan1_score = ?"])
        params.extend([main_subjects[0][0], main_subjects[0][1]])

    if len(main_subjects) >= 2:
        updates.extend(["fan2_name = ?", "fan2_score = ?"])
        params.extend([main_subjects[1][0], main_subjects[1][1]])

    params.append(user_id)
    cur.execute(
        f"UPDATE abituriyent_karta SET {', '.join(updates)} WHERE user_id = ?",
        params,
    )
    conn.commit()
    conn.close()

    return {
        "synced": True,
        "tests_count": matched_rows,
        "subjects_found": len(averaged),
    }


def get_or_create_karta(user_id: int, default_name: str = "O'quvchi", auto_sync: bool = True) -> dict:
    init_abituriyent_karta_db()
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("SELECT * FROM abituriyent_karta WHERE user_id = ?", (user_id,))
    row = cur.fetchone()
    if not row:
        cur.execute(
            """
            INSERT INTO abituriyent_karta (user_id, full_name, school, grade)
            VALUES (?, ?, 'Kiritilmagan', '11-sinf')
            """,
            (user_id, default_name),
        )
        conn.commit()
        cur.execute("SELECT * FROM abituriyent_karta WHERE user_id = ?", (user_id,))
        row = cur.fetchone()
    conn.close()

    if auto_sync:
        sync_karta_from_test_results(user_id)
        conn = sqlite3.connect(DB_PATH, timeout=15)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute("SELECT * FROM abituriyent_karta WHERE user_id = ?", (user_id,))
        row = cur.fetchone()
        conn.close()

    return dict(row)


def update_karta_field(user_id: int, field: str, value):
    allowed_fields = {
        "full_name",
        "school",
        "grade",
        "target_otm",
        "fan1_name",
        "fan1_score",
        "fan2_name",
        "fan2_score",
        "majburiy_score",
        "parent_phone",
        "mentor_note",
        "student_plan",
    }
    if field not in allowed_fields:
        return
    init_abituriyent_karta_db()
    conn = sqlite3.connect(DB_PATH, timeout=15)
    cur = conn.cursor()
    cur.execute(
        f"""
        UPDATE abituriyent_karta
        SET {field} = ?, updated_at = CURRENT_TIMESTAMP
        WHERE user_id = ?
        """,
        (value, user_id),
    )
    conn.commit()
    conn.close()


def format_karta_text(k: dict) -> str:
    f1 = float(k.get("fan1_score") or 0)
    f2 = float(k.get("fan2_score") or 0)
    maj = float(k.get("majburiy_score") or 0)
    synced_cnt = int(k.get("auto_synced_count") or 0)

    subjects = [
        (k.get("fan1_name") or "1-fan", f1),
        (k.get("fan2_name") or "2-fan", f2),
    ]
    weakest_name, weakest_val = min(subjects, key=lambda x: x[1])
    avg_pct = round((f1 + f2 + maj) / 3, 1)

    if avg_pct >= 75:
        status_badge = "🟢 Yuqori tayyorgarlik"
    elif avg_pct >= 50:
        status_badge = "🟡 O'rtacha tayyorgarlik"
    else:
        status_badge = "🔴 Kuchaytirilgan nazorat zarur"

    sync_line = (
        f"🔄 <b>Test bazasidan ulangan natijalar:</b> {synced_cnt} ta test\n"
        if synced_cnt > 0
        else "🔄 <b>Test bazasi:</b> Hali test natijasi topilmadi (qo'lda ham kiritish mumkin)\n"
    )

    return (
        "🪪 <b>ABITURIYENT KARTASI</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 <b>O'quvchi:</b> {k.get('full_name', '-')}\n"
        f"🏫 <b>Muassasa:</b> {k.get('school', '-')}\n"
        f"🎓 <b>Sinf:</b> {k.get('grade', '-')}\n"
        f"🏛 <b>Maqsadli OTM / yo'nalish:</b> {k.get('target_otm', '-')}\n"
        f"{sync_line}\n"
        "📊 <b>FANLAR KESIMIDA KO'RSATKICH (%)</b>\n"
        f"• {k.get('fan1_name', '1-fan')}: <b>{f1}%</b>\n"
        f"• {k.get('fan2_name', '2-fan')}: <b>{f2}%</b>\n"
        f"• Majburiy fanlar: <b>{maj}%</b>\n"
        f"• O'rtacha ko'rsatkich: <b>{avg_pct}%</b> ({status_badge})\n"
        f"⚠️ <b>Zaif fan:</b> <b>{weakest_name}</b> ({weakest_val}%)\n\n"
        "🤝 <b>MАKTAB + O'QUVCHI + OTA-ONA HAMKORLIGI</b>\n"
        f"👨‍👩‍👧 <b>Ota-ona aloqasi:</b> {k.get('parent_phone', '-')}\n"
        f"📌 <b>O'quvchi rejasi:</b> {k.get('student_plan', '-')}\n"
        f"🧑‍🏫 <b>Maktab / ustoz tavsiyasi:</b> {k.get('mentor_note', '-')}"
    )


def ab_shtab_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🪪 Abituriyent kartasi", callback_data="ab_karta_open"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🏠 Bosh menyu", callback_data="main_menu"
                )
            ],
        ]
    )


def ab_karta_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔄 Test bazasidan yangilash", callback_data="karta_sync_tests"
                )
            ],
            [
                InlineKeyboardButton(
                    text="✏️ Asosiy ma'lumot / OTM", callback_data="karta_edit_basic"
                ),
                InlineKeyboardButton(
                    text="📈 Fan natijalari (%)", callback_data="karta_edit_scores"
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🎯 O'quvchi rejasi", callback_data="karta_edit_plan"
                ),
                InlineKeyboardButton(
                    text="👨‍👩‍👧 Ota-ona / Ustoz", callback_data="karta_edit_collab"
                ),
            ],
            [
                InlineKeyboardButton(
                    text="⬅️ Abituriyent shtabiga", callback_data="ab_shtab_open"
                )
            ],
        ]
    )


@ab_karta_router.callback_query(F.data == "ab_shtab_open")
async def open_ab_shtab(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    text = (
        "🎓 <b>ABITURIYENT SHTABI</b>\n"
        "11-sinf bitiruvchilarining OTM ga kirish tayyorgarligini tizimli "
        "yuritish, test bazasi asosida zaif fanlarni aniqlash va ota-ona + "
        "maktab + o'quvchi hamkorligini yo'lga qo'yish bo'limi."
    )
    await callback.message.edit_text(text, reply_markup=ab_shtab_kb())
    await callback.answer()


@ab_karta_router.callback_query(F.data == "ab_karta_open")
async def open_ab_karta(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    default_name = callback.from_user.full_name or "O'quvchi"
    karta = get_or_create_karta(callback.from_user.id, default_name, auto_sync=True)
    await callback.message.edit_text(
        format_karta_text(karta), reply_markup=ab_karta_kb()
    )
    await callback.answer()


@ab_karta_router.callback_query(F.data == "karta_sync_tests")
async def karta_sync_tests(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    res = sync_karta_from_test_results(callback.from_user.id)
    karta = get_or_create_karta(callback.from_user.id, auto_sync=False)
    try:
        await callback.message.edit_text(
            format_karta_text(karta), reply_markup=ab_karta_kb()
        )
    except Exception:
        pass

    if res["synced"]:
        await callback.answer(
            f"✅ {res['tests_count']} ta test natijasi bo'yicha yangilandi!",
            show_alert=False,
        )
    else:
        await callback.answer(
            "ℹ️ Bazada hali test natijasi topilmadi. Test ishlagach qayta bosing.",
            show_alert=True,
        )


@ab_karta_router.callback_query(F.data == "karta_edit_basic")
async def karta_edit_basic(callback: CallbackQuery, state: FSMContext):
    await state.set_state(AbituriyentKartaFSM.full_name)
    await callback.message.answer(
        "O'quvchining <b>Familiya, Ism, Sharifini</b> kiriting:"
    )
    await callback.answer()


@ab_karta_router.message(AbituriyentKartaFSM.full_name)
async def step_full_name(message: Message, state: FSMContext):
    update_karta_field(message.from_user.id, "full_name", message.text.strip())
    await state.set_state(AbituriyentKartaFSM.school)
    await message.answer("Maktabni kiriting (masalan: <code>11-maktab</code>):")


@ab_karta_router.message(AbituriyentKartaFSM.school)
async def step_school(message: Message, state: FSMContext):
    update_karta_field(message.from_user.id, "school", message.text.strip())
    await state.set_state(AbituriyentKartaFSM.grade)
    await message.answer("Sinfni kiriting (masalan: <code>11-A</code> yoki <code>11-sinf</code>):")


@ab_karta_router.message(AbituriyentKartaFSM.grade)
async def step_grade(message: Message, state: FSMContext):
    update_karta_field(message.from_user.id, "grade", message.text.strip())
    await state.set_state(AbituriyentKartaFSM.target_otm)
    await message.answer(
        "Maqsadli <b>OTM va yo'nalishni</b> kiriting\n"
        "(masalan: <i>TDPU — Matematika va informatika</i>):"
    )


@ab_karta_router.message(AbituriyentKartaFSM.target_otm)
async def step_target_otm(message: Message, state: FSMContext):
    update_karta_field(message.from_user.id, "target_otm", message.text.strip())
    await state.clear()
    karta = get_or_create_karta(message.from_user.id, auto_sync=False)
    await message.answer(
        "✅ Asosiy ma'lumotlar saqlandi.\n\n" + format_karta_text(karta),
        reply_markup=ab_karta_kb(),
    )


@ab_karta_router.callback_query(F.data == "karta_edit_scores")
async def karta_edit_scores(callback: CallbackQuery, state: FSMContext):
    await state.set_state(AbituriyentKartaFSM.fan1_name)
    await callback.message.answer(
        "1-asosiy fan nomini kiriting (masalan: <code>Matematika</code>):"
    )
    await callback.answer()


@ab_karta_router.message(AbituriyentKartaFSM.fan1_name)
async def step_fan1_name(message: Message, state: FSMContext):
    update_karta_field(message.from_user.id, "fan1_name", message.text.strip())
    await state.set_state(AbituriyentKartaFSM.fan1_score)
    await message.answer("1-fan bo'yicha o'rtacha tayyorgarlik foizini kiriting (0–100):")


@ab_karta_router.message(AbituriyentKartaFSM.fan1_score)
async def step_fan1_score(message: Message, state: FSMContext):
    try:
        val = max(0.0, min(100.0, float(message.text.replace(",", "."))))
    except ValueError:
        await message.answer("Faqat son kiriting (masalan: <code>68.5</code>):")
        return
    update_karta_field(message.from_user.id, "fan1_score", val)
    await state.set_state(AbituriyentKartaFSM.fan2_name)
    await message.answer("2-asosiy fan nomini kiriting (masalan: <code>Ingliz tili</code>):")


@ab_karta_router.message(AbituriyentKartaFSM.fan2_name)
async def step_fan2_name(message: Message, state: FSMContext):
    update_karta_field(message.from_user.id, "fan2_name", message.text.strip())
    await state.set_state(AbituriyentKartaFSM.fan2_score)
    await message.answer("2-fan bo'yicha o'rtacha tayyorgarlik foizini kiriting (0–100):")


@ab_karta_router.message(AbituriyentKartaFSM.fan2_score)
async def step_fan2_score(message: Message, state: FSMContext):
    try:
        val = max(0.0, min(100.0, float(message.text.replace(",", "."))))
    except ValueError:
        await message.answer("Faqat son kiriting (masalan: <code>72</code>):")
        return
    update_karta_field(message.from_user.id, "fan2_score", val)
    await state.set_state(AbituriyentKartaFSM.majburiy_score)
    await message.answer("Majburiy fanlar bo'yicha ko'rsatkich foizini kiriting (0–100):")


@ab_karta_router.message(AbituriyentKartaFSM.majburiy_score)
async def step_majburiy_score(message: Message, state: FSMContext):
    try:
        val = max(0.0, min(100.0, float(message.text.replace(",", "."))))
    except ValueError:
        await message.answer("Faqat son kiriting (masalan: <code>60</code>):")
        return
    update_karta_field(message.from_user.id, "majburiy_score", val)
    await state.clear()
    karta = get_or_create_karta(message.from_user.id, auto_sync=False)
    await message.answer(
        "✅ Fan ko'rsatkichlari yangilandi va zaif fan avtomatik aniqlandi.\n\n"
        + format_karta_text(karta),
        reply_markup=ab_karta_kb(),
    )


@ab_karta_router.callback_query(F.data == "karta_edit_plan")
async def karta_edit_plan(callback: CallbackQuery, state: FSMContext):
    await state.set_state(AbituriyentKartaFSM.student_plan)
    await callback.message.answer(
        "O'quvchining haftalik tayyorgarlik rejasini kiriting "
        "(masalan: <i>Har kuni 25 ta test va zaif mavzularni takrorlash</i>):"
    )
    await callback.answer()


@ab_karta_router.message(AbituriyentKartaFSM.student_plan)
async def step_student_plan(message: Message, state: FSMContext):
    update_karta_field(message.from_user.id, "student_plan", message.text.strip())
    await state.clear()
    karta = get_or_create_karta(message.from_user.id, auto_sync=False)
    await message.answer(
        "✅ O'quvchi rejasi saqlandi.\n\n" + format_karta_text(karta),
        reply_markup=ab_karta_kb(),
    )


@ab_karta_router.callback_query(F.data == "karta_edit_collab")
async def karta_edit_collab(callback: CallbackQuery, state: FSMContext):
    await state.set_state(AbituriyentKartaFSM.parent_phone)
    await callback.message.answer(
        "Ota-ona telefon raqami yoki aloqa ma'lumotini kiriting:"
    )
    await callback.answer()


@ab_karta_router.message(AbituriyentKartaFSM.parent_phone)
async def step_parent_phone(message: Message, state: FSMContext):
    update_karta_field(message.from_user.id, "parent_phone", message.text.strip())
    await state.set_state(AbituriyentKartaFSM.mentor_note)
    await message.answer(
        "Maktab / sinf rahbari / fan ustozi tavsiyasini kiriting:"
    )


@ab_karta_router.message(AbituriyentKartaFSM.mentor_note)
async def step_mentor_note(message: Message, state: FSMContext):
    update_karta_field(message.from_user.id, "mentor_note", message.text.strip())
    await state.clear()
    karta = get_or_create_karta(message.from_user.id, auto_sync=False)
    await message.answer(
        "✅ Hamkorlik qaydnomasi saqlandi.\n\n" + format_karta_text(karta),
        reply_markup=ab_karta_kb(),
    )
