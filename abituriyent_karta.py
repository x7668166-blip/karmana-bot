from datetime import datetime
from io import BytesIO
import sqlite3
from typing import Optional

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from openpyxl import Workbook

ab_karta_router = Router(name="abituriyent_karta")

DB_PATH = "Karmana_talim_pro.db"
ADMIN_IDS: set[int] = set()


def set_abituriyent_admins(admin_ids: set[int] | list[int] | tuple[int, ...]) -> None:
    global ADMIN_IDS
    ADMIN_IDS = {int(x) for x in admin_ids}


def _is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


class KartaRegistrationFSM(StatesGroup):
    school = State()
    grade_group = State()
    subject_1 = State()
    subject_2 = State()
    target_score = State()
    full_name = State()
    phone_or_confirm = State()


SUBJECTS = [
    "Matematika",
    "Fizika",
    "Ingliz tili",
    "Tarix",
    "Biologiya",
    "Kimyo",
    "Ona tili va adabiyot",
    "Geografiya",
    "Informatika",
]

TARGET_PRESETS = [
    ("189.0 (Grant)", 189.0),
    ("165.0 (Yuqori)", 165.0),
    ("145.0 (Kontrakt+)", 145.0),
    ("125.0 (Baza)", 125.0),
]


def calc_status_group(score: Optional[float], tests_count: int) -> str:
    if score is None or tests_count == 0 or score < 110:
        return "risk"
    if score >= 150:
        return "grant"
    return "contract"


def format_status_badge(status_group: str) -> str:
    mapping = {
        "grant": "🟢 GRANT (Yuqori natija)",
        "contract": "🟡 KONTRAKT (O'rta natija)",
        "risk": "🔴 XAVF GURUHI (Past / faollik kam)",
    }
    return mapping.get(status_group, "🔴 XAVF GURUHI")


def _get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_abituriyent_karta_db(db_path: Optional[str] = None) -> None:
    global DB_PATH
    if db_path:
        DB_PATH = db_path

    with _get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS abituriyent_kartalar (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER UNIQUE NOT NULL,
                username TEXT,
                full_name TEXT NOT NULL,
                school_name TEXT NOT NULL,
                class_info TEXT,
                subject_1 TEXT NOT NULL,
                subject_2 TEXT NOT NULL,
                target_score REAL NOT NULL DEFAULT 150.0,
                initial_score REAL,
                last_score REAL,
                best_score REAL,
                tests_count INTEGER NOT NULL DEFAULT 0,
                status_group TEXT NOT NULL DEFAULT 'risk',
                mentor_name TEXT DEFAULT '',
                staff_note TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.commit()


def upsert_abituriyent_profile(
    telegram_id: int,
    username: Optional[str],
    full_name: str,
    school_name: str,
    class_info: str,
    subject_1: str,
    subject_2: str,
    target_score: float,
) -> dict:
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    clean_username = f"@{username.lstrip('@')}" if username else ""

    with _get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM abituriyent_kartalar WHERE telegram_id = ?",
            (telegram_id,),
        ).fetchone()

        if row is None:
            status_group = calc_status_group(None, 0)
            conn.execute(
                """
                INSERT INTO abituriyent_kartalar (
                    telegram_id, username, full_name, school_name, class_info,
                    subject_1, subject_2, target_score, initial_score, last_score,
                    best_score, tests_count, status_group, mentor_name, staff_note,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, 0, ?, '', '', ?, ?)
                """,
                (
                    telegram_id,
                    clean_username,
                    full_name.strip(),
                    school_name,
                    class_info,
                    subject_1,
                    subject_2,
                    float(target_score),
                    status_group,
                    now,
                    now,
                ),
            )
        else:
            current_score = (
                row["last_score"] if row["last_score"] is not None else row["best_score"]
            )
            status_group = calc_status_group(current_score, row["tests_count"])
            conn.execute(
                """
                UPDATE abituriyent_kartalar
                SET username = ?,
                    full_name = ?,
                    school_name = ?,
                    class_info = ?,
                    subject_1 = ?,
                    subject_2 = ?,
                    target_score = ?,
                    status_group = ?,
                    updated_at = ?
                WHERE telegram_id = ?
                """,
                (
                    clean_username or row["username"],
                    full_name.strip(),
                    school_name,
                    class_info,
                    subject_1,
                    subject_2,
                    float(target_score),
                    status_group,
                    now,
                    telegram_id,
                ),
            )
        conn.commit()
        updated = conn.execute(
            "SELECT * FROM abituriyent_kartalar WHERE telegram_id = ?",
            (telegram_id,),
        ).fetchone()
        return dict(updated)


def sync_abituriyent_score(
    telegram_id: int,
    score: float,
    username: Optional[str] = None,
) -> Optional[dict]:
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    new_score = round(float(score), 1)
    clean_username = f"@{username.lstrip('@')}" if username else None

    with _get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM abituriyent_kartalar WHERE telegram_id = ?",
            (telegram_id,),
        ).fetchone()

        if row is None:
            return None

        tests_count = int(row["tests_count"] or 0) + 1
        initial_score = row["initial_score"]
        if initial_score is None:
            initial_score = new_score

        prev_best = row["best_score"]
        best_score = (
            new_score if prev_best is None else max(float(prev_best), new_score)
        )
        status_group = calc_status_group(new_score, tests_count)

        conn.execute(
            """
            UPDATE abituriyent_kartalar
            SET username = COALESCE(?, username),
                initial_score = ?,
                last_score = ?,
                best_score = ?,
                tests_count = ?,
                status_group = ?,
                updated_at = ?
            WHERE telegram_id = ?
            """,
            (
                clean_username,
                float(initial_score),
                new_score,
                float(best_score),
                tests_count,
                status_group,
                now,
                telegram_id,
            ),
        )
        conn.commit()
        updated = conn.execute(
            "SELECT * FROM abituriyent_kartalar WHERE telegram_id = ?",
            (telegram_id,),
        ).fetchone()
        return dict(updated)


def get_abituriyent_card(telegram_id: int) -> Optional[dict]:
    with _get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM abituriyent_kartalar WHERE telegram_id = ?",
            (telegram_id,),
        ).fetchone()
        return dict(row) if row else None


def get_all_abituriyent_cards(school_name: Optional[str] = None) -> list[dict]:
    with _get_conn() as conn:
        if school_name:
            rows = conn.execute(
                """
                SELECT * FROM abituriyent_kartalar
                WHERE school_name = ?
                ORDER BY status_group ASC, COALESCE(last_score, 0) DESC, full_name ASC
                """,
                (school_name,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM abituriyent_kartalar
                ORDER BY school_name ASC, COALESCE(last_score, 0) DESC, full_name ASC
                """
            ).fetchall()
        return [dict(r) for r in rows]


def _fmt_score(val: Optional[float]) -> str:
    return "— hali ishlanmagan" if val is None else f"{float(val):.1f} ball"


def format_card_text(card: dict) -> str:
    target = float(card.get("target_score") or 150.0)
    current = card.get("last_score")
    if current is None:
        gap_text = f"-{target:.1f} ball (test topshirilmagan)"
    else:
        diff = round(float(current) - target, 1)
        gap_text = f"+{diff:.1f} ball (maqsad bajarildi!)" if diff >= 0 else f"{diff:.1f} ball"

    mentor = (card.get("mentor_name") or "").strip()
    note = (card.get("staff_note") or "").strip()
    staff_block = ""
    if mentor or note:
        staff_block = (
            f"\n👨‍🏫 Mas'ul / Izoh: {mentor or 'Shtab'} — {note or 'Izoh kiritilmagan'}"
        )

    return (
        "🪪 <b>ABITURIYENT KARTASI</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 <b>F.I.Sh.:</b> {card['full_name']}\n"
        f"🏫 <b>Maktab:</b> {card['school_name']} ({card.get('class_info') or '11-sinf'})\n"
        f"📚 <b>Blok fanlar:</b> {card['subject_1']} + {card['subject_2']}\n"
        f"🎯 <b>Maqsadli ball:</b> {target:.1f} ball\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🔹 <b>Boshlang'ich ball:</b> {_fmt_score(card.get('initial_score'))}\n"
        f"🔸 <b>Hozirgi (oxirgi) ball:</b> {_fmt_score(card.get('last_score'))}\n"
        f"🏅 <b>Eng yuqori (rekord) ball:</b> {_fmt_score(card.get('best_score'))}\n"
        f"📉 <b>Maqsadgacha:</b> <b>{gap_text}</b>\n"
        f"📝 <b>Topshirilgan testlar:</b> {int(card.get('tests_count') or 0)} ta\n"
        f"📊 <b>Holati:</b> {format_status_badge(card.get('status_group') or 'risk')}"
        f"{staff_block}\n"
        f"🕒 <b>Yangilangan:</b> {card.get('updated_at') or '—'}"
    )


def _card_menu_kb(is_admin: bool = False) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="🪪 Mening kartam", callback_data="abk_my_card"),
            InlineKeyboardButton(text="✏️ Kartani yangilash", callback_data="abk_start_reg"),
        ]
    ]
    if is_admin:
        rows.append(
            [
                InlineKeyboardButton(
                    text="📥 Excel (Tuman bo'yicha)", callback_data="abk_export_all"
                ),
                InlineKeyboardButton(
                    text="🏫 Excel (Maktab kesimida)", callback_data="abk_export_school"
                ),
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _schools_kb() -> InlineKeyboardMarkup:
    rows = []
    chunk = []
    for i in range(1, 34):
        name = f"{i}-maktab"
        chunk.append(InlineKeyboardButton(text=name, callback_data=f"abk_sch:{name}"))
        if len(chunk) == 3:
            rows.append(chunk)
            chunk = []
    if chunk:
        rows.append(chunk)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _class_kb() -> InlineKeyboardMarkup:
    options = ["11-sinf", "10-sinf", "9-sinf", "Bitiruvchi / 2026"]
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=opt, callback_data=f"abk_cls:{opt}")]
            for opt in options
        ]
    )


def _subjects_kb(prefix: str, exclude: Optional[str] = None) -> InlineKeyboardMarkup:
    rows = []
    row = []
    for subj in SUBJECTS:
        if exclude and subj == exclude:
            continue
        row.append(InlineKeyboardButton(text=subj, callback_data=f"{prefix}:{subj}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _targets_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=label, callback_data=f"abk_tgt:{val}")
                for label, val in TARGET_PRESETS[:2]
            ],
            [
                InlineKeyboardButton(text=label, callback_data=f"abk_tgt:{val}")
                for label, val in TARGET_PRESETS[2:]
            ],
            [
                InlineKeyboardButton(
                    text="✍️ Boshqa ball yozish", callback_data="abk_tgt:custom"
                )
            ],
        ]
    )


def _confirm_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Kartani saqlash", callback_data="abk_confirm_yes"
                ),
                InlineKeyboardButton(
                    text="🔄 Qayta boshlash", callback_data="abk_start_reg"
                ),
            ]
        ]
    )


def build_excel_bytes(cards: list[dict], title_label: str) -> BytesIO:
    wb = Workbook()
    ws = wb.active
    ws.title = "Abituriyent kartalari"[:31]

    ws.append([f"Karmana tumani — {title_label} ({datetime.now().strftime('%Y-%m-%d %H:%M')})"])
    ws.append([])

    headers = [
        "T/r",
        "Telegram ID",
        "Username",
        "F.I.Sh.",
        "Maktab",
        "Sinf / Holat",
        "1-fan",
        "2-fan",
        "Maqsadli ball",
        "Boshlang'ich ball",
        "Oxirgi ball",
        "Rekord ball",
        "Maqsadgacha farq",
        "Testlar soni",
        "Toifa (status_group)",
        "Mas'ul",
        "Shtab izohi",
        "Yangilangan sana",
    ]
    ws.append(headers)

    for idx, c in enumerate(cards, start=1):
        target = float(c.get("target_score") or 150.0)
        last_s = c.get("last_score")
        gap = "" if last_s is None else round(float(last_s) - target, 1)
        ws.append(
            [
                idx,
                c.get("telegram_id"),
                c.get("username") or "",
                c.get("full_name") or "",
                c.get("school_name") or "",
                c.get("class_info") or "",
                c.get("subject_1") or "",
                c.get("subject_2") or "",
                target,
                c.get("initial_score") if c.get("initial_score") is not None else "",
                last_s if last_s is not None else "",
                c.get("best_score") if c.get("best_score") is not None else "",
                gap,
                int(c.get("tests_count") or 0),
                c.get("status_group") or "risk",
                c.get("mentor_name") or "",
                c.get("staff_note") or "",
                c.get("updated_at") or "",
            ]
        )

    for col in ws.columns:
        max_len = max(len(str(cell.value or "")) for cell in col)
        ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 34)

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


async def _open_karta_hub(message: Message, user_id: int, state: FSMContext) -> None:
    await state.clear()
    init_abituriyent_karta_db()
    card = get_abituriyent_card(user_id)
    admin_flag = _is_admin(user_id)

    if card:
        text = f"{format_card_text(card)}\n\nKerakli amalni tanlang:"
    else:
        text = (
            "🪪 <b>Abituriyent kartasi</b> bo'limiga xush kelibsiz!\n\n"
            "Sizda hali karta ochilmagan. 7 ta qisqa bosqichda kartangizni yarating "
            "va blok testlardagi natijalaringiz avtomatik yangilanib borsin."
        )

    await message.answer(text, reply_markup=_card_menu_kb(is_admin=admin_flag))


@ab_karta_router.message(Command("karta"))
@ab_karta_router.message(F.text.contains("Abituriyent kartasi"))
async def cmd_karta_entry(message: Message, state: FSMContext) -> None:
    await _open_karta_hub(message, message.from_user.id, state)


@ab_karta_router.callback_query(F.data == "abk_my_card")
async def cb_my_card(callback: CallbackQuery) -> None:
    init_abituriyent_karta_db()
    card = get_abituriyent_card(callback.from_user.id)
    if not card:
        await callback.answer("Avval kartani yarating.", show_alert=True)
        return
    await callback.message.answer(
        format_card_text(card),
        reply_markup=_card_menu_kb(is_admin=_is_admin(callback.from_user.id)),
    )
    await callback.answer()


@ab_karta_router.callback_query(F.data == "abk_start_reg")
async def cb_start_reg(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(KartaRegistrationFSM.school)
    await callback.message.answer(
        "<b>1/7-bosqich:</b> Maktabingizni tanlang:",
        reply_markup=_schools_kb(),
    )
    await callback.answer()


@ab_karta_router.callback_query(KartaRegistrationFSM.school, F.data.startswith("abk_sch:"))
async def fsm_school(callback: CallbackQuery, state: FSMContext) -> None:
    school_name = callback.data.split(":", 1)[1]
    await state.update_data(school_name=school_name)
    await state.set_state(KartaRegistrationFSM.grade_group)
    await callback.message.edit_text(
        f"🏫 Maktab: <b>{school_name}</b>\n\n"
        "<b>2/7-bosqich:</b> Sinf yoki maqomingizni tanlang:",
        reply_markup=_class_kb(),
    )
    await callback.answer()


@ab_karta_router.callback_query(KartaRegistrationFSM.grade_group, F.data.startswith("abk_cls:"))
async def fsm_class(callback: CallbackQuery, state: FSMContext) -> None:
    class_info = callback.data.split(":", 1)[1]
    await state.update_data(class_info=class_info)
    await state.set_state(KartaRegistrationFSM.subject_1)
    await callback.message.edit_text(
        f"🎓 Sinf/holat: <b>{class_info}</b>\n\n"
        "<b>3/7-bosqich:</b> 1-blok fanini tanlang:",
        reply_markup=_subjects_kb("abk_s1"),
    )
    await callback.answer()


@ab_karta_router.callback_query(KartaRegistrationFSM.subject_1, F.data.startswith("abk_s1:"))
async def fsm_subj1(callback: CallbackQuery, state: FSMContext) -> None:
    s1 = callback.data.split(":", 1)[1]
    await state.update_data(subject_1=s1)
    await state.set_state(KartaRegistrationFSM.subject_2)
    await callback.message.edit_text(
        f"📘 1-fan: <b>{s1}</b>\n\n"
        "<b>4/7-bosqich:</b> 2-blok fanini tanlang:",
        reply_markup=_subjects_kb("abk_s2", exclude=s1),
    )
    await callback.answer()


@ab_karta_router.callback_query(KartaRegistrationFSM.subject_2, F.data.startswith("abk_s2:"))
async def fsm_subj2(callback: CallbackQuery, state: FSMContext) -> None:
    s2 = callback.data.split(":", 1)[1]
    await state.update_data(subject_2=s2)
    await state.set_state(KartaRegistrationFSM.target_score)
    await callback.message.edit_text(
        f"📗 2-fan: <b>{s2}</b>\n\n"
        "<b>5/7-bosqich:</b> Maqsadli balingizni tanlang (0 dan 189.0 gacha):",
        reply_markup=_targets_kb(),
    )
    await callback.answer()


@ab_karta_router.callback_query(KartaRegistrationFSM.target_score, F.data.startswith("abk_tgt:"))
async def fsm_target_btn(callback: CallbackQuery, state: FSMContext) -> None:
    raw = callback.data.split(":", 1)[1]
    if raw == "custom":
        await callback.message.edit_text(
            "<b>5/7-bosqich:</b> Maqsadli balingizni raqamda kiriting (masalan: <code>156.5</code>):"
        )
        await callback.answer()
        return

    target = float(raw)
    await state.update_data(target_score=target)
    await state.set_state(KartaRegistrationFSM.full_name)
    await callback.message.edit_text(
        f"🎯 Maqsadli ball: <b>{target:.1f}</b>\n\n"
        "<b>6/7-bosqich:</b> Familiya, ism va otasining ismini kiriting\n"
        "(masalan: <i>Karimov Jasurbek Rustamovich</i>):"
    )
    await callback.answer()


@ab_karta_router.message(KartaRegistrationFSM.target_score)
async def fsm_target_text(message: Message, state: FSMContext) -> None:
    txt = (message.text or "").replace(",", ".").strip()
    try:
        val = float(txt)
        if not (0.0 <= val <= 189.0):
            raise ValueError()
    except ValueError:
        await message.answer("Iltimos, 0 dan 189.0 gacha ball kiriting (masalan: <code>152.0</code>).")
        return

    await state.update_data(target_score=round(val, 1))
    await state.set_state(KartaRegistrationFSM.full_name)
    await message.answer(
        f"🎯 Maqsadli ball: <b>{round(val, 1):.1f}</b>\n\n"
        "<b>6/7-bosqich:</b> Familiya, ism va otasining ismini kiriting:"
    )


@ab_karta_router.message(KartaRegistrationFSM.full_name)
async def fsm_fullname(message: Message, state: FSMContext) -> None:
    full_name = (message.text or "").strip()
    if len(full_name) < 5:
        await message.answer("F.I.Sh. ni to'liqroq kiriting (kamida 5 ta belgi).")
        return

    data = await state.get_data()
    await state.update_data(full_name=full_name)
    await state.set_state(KartaRegistrationFSM.phone_or_confirm)

    summary = (
        "<b>7/7-bosqich:</b> Ma'lumotlarni tasdiqlang:\n\n"
        f"👤 F.I.Sh.: <b>{full_name}</b>\n"
        f"🏫 Maktab: <b>{data['school_name']}</b> ({data['class_info']})\n"
        f"📚 Blok fanlar: <b>{data['subject_1']} + {data['subject_2']}</b>\n"
        f"🎯 Maqsadli ball: <b>{data['target_score']:.1f}</b>"
    )
    await message.answer(summary, reply_markup=_confirm_kb())


@ab_karta_router.callback_query(KartaRegistrationFSM.phone_or_confirm, F.data == "abk_confirm_yes")
async def fsm_confirm_yes(callback: CallbackQuery, state: FSMContext) -> None:
    init_abituriyent_karta_db()
    data = await state.get_data()
    user = callback.from_user

    card = upsert_abituriyent_profile(
        telegram_id=user.id,
        username=user.username,
        full_name=data["full_name"],
        school_name=data["school_name"],
        class_info=data["class_info"],
        subject_1=data["subject_1"],
        subject_2=data["subject_2"],
        target_score=data["target_score"],
    )
    await state.clear()
    await callback.message.edit_text(
        "✅ Abituriyent kartangiz saqlandi!\n\n" + format_card_text(card),
        reply_markup=_card_menu_kb(is_admin=_is_admin(user.id)),
    )
    await callback.answer("Karta tayyor!")


@ab_karta_router.callback_query(F.data == "abk_export_all")
async def cb_export_all(callback: CallbackQuery) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Bu amal faqat admin/shtab uchun.", show_alert=True)
        return

    init_abituriyent_karta_db()
    cards = get_all_abituriyent_cards()
    if not cards:
        await callback.answer("Hozircha bazada karta ma'lumotlari yo'q.", show_alert=True)
        return

    excel_io = build_excel_bytes(cards, "Tuman bo'yicha barcha kartalar")
    file_name = f"karmana_abituriyent_kartalari_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    doc = BufferedInputFile(excel_io.getvalue(), filename=file_name)
    await callback.message.answer_document(
        document=doc,
        caption=f"📥 Tuman bo'yicha jami <b>{len(cards)}</b> ta abituriyent kartasi yuklandi.",
    )
    await callback.answer()


@ab_karta_router.callback_query(F.data == "abk_export_school")
async def cb_export_school(callback: CallbackQuery) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Bu amal faqat admin/shtab uchun.", show_alert=True)
        return

    init_abituriyent_karta_db()
    cards = get_all_abituriyent_cards()
    if not cards:
        await callback.answer("Hozircha bazada karta ma'lumotlari yo'q.", show_alert=True)
        return

    schools = sorted({c["school_name"] for c in cards if c.get("school_name")})
    kb_rows = []
    row = []
    for sch in schools:
        row.append(InlineKeyboardButton(text=sch, callback_data=f"abk_dl_sch:{sch}"))
        if len(row) == 3:
            kb_rows.append(row)
            row = []
    if row:
        kb_rows.append(row)

    await callback.message.answer(
        "🏫 Qaysi maktab bo'yicha `.xlsx` jadvalni yuklab olmoqchisiz?",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows),
    )
    await callback.answer()


@ab_karta_router.callback_query(F.data.startswith("abk_dl_sch:"))
async def cb_download_by_school(callback: CallbackQuery) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Bu amal faqat admin/shtab uchun.", show_alert=True)
        return

    school_name = callback.data.split(":", 1)[1]
    init_abituriyent_karta_db()
    cards = get_all_abituriyent_cards(school_name=school_name)
    if not cards:
        await callback.answer(f"{school_name} bo'yicha kartalar topilmadi.", show_alert=True)
        return

    excel_io = build_excel_bytes(cards, f"{school_name} kesimida")
    safe_sch = school_name.replace(" ", "_")
    file_name = f"{safe_sch}_kartalar_{datetime.now().strftime('%Y%m%d')}.xlsx"
    doc = BufferedInputFile(excel_io.getvalue(), filename=file_name)
    await callback.message.answer_document(
        document=doc,
        caption=f"🏫 <b>{school_name}</b> — jami <b>{len(cards)}</b> ta karta.",
    )
    await callback.answer()
