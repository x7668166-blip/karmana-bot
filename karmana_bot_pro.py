import asyncio
import base64
import hashlib
import hmac
import html
import io
import json
import logging
import os
import secrets
import sqlite3
import time
from collections import defaultdict, deque
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl
from aiohttp import ClientSession, ClientTimeout, web
from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)

logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
APP_URL = os.environ.get("APP_URL", "https://karmana-bot-3.onrender.com").strip()
_ENV_ADMIN_PIN = os.environ.get("ADMIN_PIN", "").strip()
if _ENV_ADMIN_PIN:
    ADMIN_PIN = _ENV_ADMIN_PIN
else:
    ADMIN_PIN = secrets.token_urlsafe(9)
    logging.warning(
        "DIQQAT: ADMIN_PIN muhit o'zgaruvchisi berilmagan! Vaqtinchalik tasodifiy PIN yaratildi: %s (Render -> Environment ga ADMIN_PIN qo'shing)",
        ADMIN_PIN,
    )
REQUIRE_INIT_DATA = os.environ.get("REQUIRE_INIT_DATA", "0").strip() == "1"
ADMIN_IDS_RAW = os.environ.get("ADMIN_IDS", "").strip()
ADMIN_IDS: set[int] = {
    int(x.strip()) for x in ADMIN_IDS_RAW.split(",") if x.strip().isdigit()
}

DATA_FILE = Path(os.environ.get("DATA_FILE", "karmana_data_store.json"))
DB_PATH = Path(os.environ.get("DB_PATH", "karmana_data.db"))

# Ma'lumotlarni xotirada va SQLite bazada saqlash
registered_users: dict[int, dict] = {}
user_languages: dict[int, str] = {}
test_results: list[dict] = []
used_question_signatures: set[str] = set()
user_used_signatures: dict[str, set[str]] = defaultdict(set)
authenticated_admins: set[int] = set(ADMIN_IDS)
bot_instance: Bot | None = None
http_session: ClientSession | None = None

# Yengil IP rate-limiter: { (ip, bucket): deque([timestamps]) }
_rate_buckets: dict[tuple[str, str], deque[float]] = defaultdict(deque)


def _client_ip(request: web.Request) -> str:
    fwd = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    return fwd or (request.remote or "unknown")


def _check_rate_limit(request: web.Request, bucket: str, limit: int, window_sec: float) -> bool:
    ip = _client_ip(request)
    key = (ip, bucket)
    now = time.monotonic()
    dq = _rate_buckets[key]
    cutoff = now - window_sec
    while dq and dq[0] < cutoff:
        dq.popleft()
    if len(dq) >= limit:
        return False
    dq.append(now)
    return True


def _verify_admin_pin(candidate: str) -> bool:
    if not candidate or not ADMIN_PIN:
        return False
    return hmac.compare_digest(candidate.strip(), ADMIN_PIN)


def _extract_admin_pin(request: web.Request, body: dict | None = None) -> str:
    header_pin = request.headers.get("X-Admin-Pin", "").strip()
    if header_pin:
        return header_pin
    if isinstance(body, dict) and body.get("pin"):
        return str(body.get("pin", "")).strip()
    return request.query.get("pin", "").strip()


def verify_telegram_init_data(init_data: str) -> dict | None:
    """Telegram WebApp initData HMAC-SHA256 tekshiruvi."""
    if not init_data or not BOT_TOKEN:
        return None
    try:
        parsed = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = parsed.pop("hash", None)
        if not received_hash:
            return None
        data_check_string = "\n".join(
            f"{k}={v}" for k, v in sorted(parsed.items(), key=lambda kv: kv[0])
        )
        secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode("utf-8"), hashlib.sha256).digest()
        computed_hash = hmac.new(
            secret_key, data_check_string.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(computed_hash, received_hash):
            return None
        user_raw = parsed.get("user")
        if user_raw:
            parsed["user_obj"] = json.loads(user_raw)
        return parsed
    except Exception:
        return None


def _resolve_request_user_key(request: web.Request, body: dict | None = None) -> tuple[str, dict | None]:
    """Telegram initData orqali foydalanuvchi ID sini aniqlaydi."""
    init_data = request.headers.get("X-Telegram-Init-Data", "").strip()
    if init_data:
        verified = verify_telegram_init_data(init_data)
        if verified and isinstance(verified.get("user_obj"), dict):
            uid = verified["user_obj"].get("id")
            if uid is not None:
                return f"tg:{uid}", verified["user_obj"]
    if isinstance(body, dict):
        fallback_uid = str(body.get("userId", "")).strip()
        if fallback_uid and len(fallback_uid) <= 64:
            return f"cli:{fallback_uid}", None
    q_uid = request.query.get("user_id", "").strip()
    if q_uid and len(q_uid) <= 64:
        return f"cli:{q_uid}", None
    return "global", None


def _get_db_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=15)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


def init_sqlite_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _get_db_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                payload TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_languages (
                user_id INTEGER PRIMARY KEY,
                lang TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS test_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                saved_at TEXT NOT NULL,
                role TEXT,
                school_id INTEGER,
                user_key TEXT,
                payload TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS used_signatures (
                user_key TEXT NOT NULL,
                signature TEXT NOT NULL,
                created_at REAL NOT NULL,
                PRIMARY KEY (user_key, signature)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_progress (
                user_id INTEGER PRIMARY KEY,
                xp INTEGER NOT NULL DEFAULT 0,
                streak INTEGER NOT NULL DEFAULT 0,
                best_streak INTEGER NOT NULL DEFAULT 0,
                total_quizzes INTEGER NOT NULL DEFAULT 0,
                correct_quizzes INTEGER NOT NULL DEFAULT 0,
                last_quiz_date TEXT,
                last_reminded_date TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS daily_quiz_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                school_id INTEGER NOT NULL DEFAULT 0,
                quiz_date TEXT NOT NULL,
                is_correct INTEGER NOT NULL,
                xp_earned INTEGER NOT NULL,
                UNIQUE(user_id, quiz_date)
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_results_role ON test_results(role)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS leader_test_sessions (
                user_id INTEGER PRIMARY KEY,
                current_idx INTEGER NOT NULL DEFAULT 0,
                answers_json TEXT NOT NULL DEFAULT '{}',
                questions_json TEXT NOT NULL DEFAULT '[]',
                started_at TEXT NOT NULL
            )
            """
        )
        # Eski v5 jadval bo'lsa, questions_json ustunini xavfsiz qo'shish
        cols = {r[1] for r in conn.execute("PRAGMA table_info(leader_test_sessions)").fetchall()}
        if "questions_json" not in cols:
            conn.execute("ALTER TABLE leader_test_sessions ADD COLUMN questions_json TEXT NOT NULL DEFAULT '[]'")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS leader_question_reservations (
                signature TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                assigned_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_daily_log_date ON daily_quiz_log(quiz_date)")
        conn.commit()


def load_data_store() -> None:
    global registered_users, user_languages, test_results, used_question_signatures, user_used_signatures
    init_sqlite_db()
    with _get_db_conn() as conn:
        u_rows = conn.execute("SELECT user_id, payload FROM users").fetchall()
        l_rows = conn.execute("SELECT user_id, lang FROM user_languages").fetchall()
        r_rows = conn.execute("SELECT payload FROM test_results ORDER BY id DESC").fetchall()
        s_rows = conn.execute("SELECT user_key, signature FROM used_signatures").fetchall()

    # Bir martalik JSON -> SQLite migratsiya (agar SQLite bo'sh va JSON mavjud bo'lsa)
    if not u_rows and not r_rows and DATA_FILE.exists():
        try:
            raw = json.loads(DATA_FILE.read_text(encoding="utf-8"))
            users_raw = raw.get("registered_users", {})
            langs_raw = raw.get("user_languages", {})
            results_raw = raw.get("test_results", [])
            used_raw = raw.get("used_question_signatures", [])
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            now_ts = time.time()
            with _get_db_conn() as conn:
                for k, v in users_raw.items():
                    if str(k).isdigit() and isinstance(v, dict):
                        conn.execute(
                            "INSERT OR REPLACE INTO users(user_id, payload, updated_at) VALUES (?, ?, ?)",
                            (int(k), json.dumps(v, ensure_ascii=False), now_str),
                        )
                for k, v in langs_raw.items():
                    if str(k).isdigit() and v in ("uz", "en", "de", "fr", "ru", "tr"):
                        conn.execute(
                            "INSERT OR REPLACE INTO user_languages(user_id, lang) VALUES (?, ?)",
                            (int(k), str(v)),
                        )
                if isinstance(results_raw, list):
                    for rec in reversed(results_raw):
                        if isinstance(rec, dict):
                            conn.execute(
                                "INSERT INTO test_results(saved_at, role, school_id, user_key, payload) VALUES (?, ?, ?, ?, ?)",
                                (
                                    str(rec.get("saved_at", now_str)),
                                    str(rec.get("role", "")),
                                    int(rec.get("schoolId") or 0) if str(rec.get("schoolId", "")).isdigit() else 0,
                                    "legacy",
                                    json.dumps(rec, ensure_ascii=False),
                                ),
                            )
                if isinstance(used_raw, list):
                    conn.executemany(
                        "INSERT OR IGNORE INTO used_signatures(user_key, signature, created_at) VALUES (?, ?, ?)",
                        [("global", str(x), now_ts) for x in used_raw if x],
                    )
                conn.commit()
            logging.info("JSON fayldan SQLite bazaga migratsiya yakunlandi: %s", DATA_FILE)
            with _get_db_conn() as conn:
                u_rows = conn.execute("SELECT user_id, payload FROM users").fetchall()
                l_rows = conn.execute("SELECT user_id, lang FROM user_languages").fetchall()
                r_rows = conn.execute("SELECT payload FROM test_results ORDER BY id DESC").fetchall()
                s_rows = conn.execute("SELECT user_key, signature FROM used_signatures").fetchall()
        except Exception as exc:
            logging.warning("JSON migratsiyasida xatolik: %s", exc)

    registered_users = {int(uid): json.loads(p) for uid, p in u_rows}
    user_languages = {int(uid): str(lg) for uid, lg in l_rows if lg in ("uz", "en", "de", "fr", "ru", "tr")}
    test_results = [json.loads(p) for (p,) in r_rows]
    user_used_signatures = defaultdict(set)
    used_question_signatures = set()
    for ukey, sig in s_rows:
        user_used_signatures[ukey].add(sig)
        if ukey == "global":
            used_question_signatures.add(sig)
    logging.info(
        "SQLite baza yuklandi (%s): %d foydalanuvchi, %d test natijasi, %d band imzo.",
        DB_PATH,
        len(registered_users),
        len(test_results),
        sum(len(v) for v in user_used_signatures.values()),
    )


def save_data_store() -> None:
    """Registered users va til sozlamalarini SQLite bazaga sinxronlaydi."""
    try:
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with _get_db_conn() as conn:
            for uid, u in registered_users.items():
                conn.execute(
                    "INSERT OR REPLACE INTO users(user_id, payload, updated_at) VALUES (?, ?, ?)",
                    (int(uid), json.dumps(u, ensure_ascii=False), now_str),
                )
            for uid, lg in user_languages.items():
                if lg in ("uz", "en", "de", "fr", "ru", "tr"):
                    conn.execute(
                        "INSERT OR REPLACE INTO user_languages(user_id, lang) VALUES (?, ?)",
                        (int(uid), str(lg)),
                    )
            conn.commit()
    except Exception as exc:
        logging.warning("SQLite bazaga saqlashda xatolik: %s", exc)


def save_test_result_db(rec: dict, user_key: str = "global") -> None:
    try:
        school_raw = str(rec.get("schoolId", ""))
        school_id = int(school_raw) if school_raw.isdigit() else 0
        with _get_db_conn() as conn:
            conn.execute(
                "INSERT INTO test_results(saved_at, role, school_id, user_key, payload) VALUES (?, ?, ?, ?, ?)",
                (
                    str(rec.get("saved_at", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))),
                    str(rec.get("role", "")),
                    school_id,
                    user_key,
                    json.dumps(rec, ensure_ascii=False),
                ),
            )
            conn.commit()
    except Exception as exc:
        logging.warning("Test natijasini SQLite ga saqlashda xatolik: %s", exc)


def save_used_signatures_db(user_key: str, signatures: list[str]) -> None:
    if not signatures:
        return
    try:
        now_ts = time.time()
        with _get_db_conn() as conn:
            conn.executemany(
                "INSERT OR IGNORE INTO used_signatures(user_key, signature, created_at) VALUES (?, ?, ?)",
                [(user_key, s, now_ts) for s in signatures],
            )
            conn.commit()
    except Exception as exc:
        logging.warning("Savol imzolarini SQLite ga saqlashda xatolik: %s", exc)


def generate_admin_xlsx_bytes() -> tuple[bytes, str, str]:
    """openpyxl mavjud bo'lsa haqiqiy .xlsx, aks holda tuzatilgan .xls HTML qaytaradi."""
    try:
        import openpyxl
        from openpyxl.styles import Font, PatternFill, Alignment

        wb = openpyxl.Workbook()
        header_fill = PatternFill(start_color="DBEAFE", end_color="DBEAFE", fill_type="solid")
        header_font = Font(bold=True, color="0F172A")

        def style_sheet(ws, headers, rows):
            ws.append(headers)
            for col_idx in range(1, len(headers) + 1):
                c = ws.cell(row=1, column=col_idx)
                c.fill = header_fill
                c.font = header_font
                c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
            for r in rows:
                ws.append(r)
            for col in ws.columns:
                max_len = max((len(str(cell.value or "")) for cell in col), default=10)
                ws.column_dimensions[col[0].column_letter].width = min(max(max_len + 2, 12), 45)

        ws_users = wb.active
        ws_users.title = "Foydalanuvchilar"
        user_rows = [
            [
                idx,
                uid,
                u.get("full_name", ""),
                f"{u.get('school', '')}-maktab",
                u.get("role", ""),
                u.get("username", ""),
                u.get("lang", "uz"),
                u.get("registered_at", ""),
            ]
            for idx, (uid, u) in enumerate(registered_users.items(), start=1)
        ]
        style_sheet(
            ws_users,
            ["#", "Telegram ID", "F.I.Sh", "Maktab", "Rol", "Username", "Til", "Ro'yxatdan o'tgan vaqt"],
            user_rows,
        )

        ws_res = wb.create_sheet("Test natijalari")
        res_rows = [
            [
                idx,
                r.get("saved_at") or r.get("date", ""),
                f"{r.get('schoolId', '')}-maktab",
                r.get("system", ""),
                r.get("role", ""),
                r.get("category", ""),
                r.get("name", ""),
                r.get("subject", ""),
                r.get("score", ""),
                r.get("maxScore", ""),
                f"{r.get('correct', '')}/{r.get('totalQ', '')}",
                r.get("pct", ""),
                r.get("stage1", ""),
                r.get("stage2", ""),
                r.get("gaps", ""),
            ]
            for idx, r in enumerate(test_results, start=1)
        ]
        style_sheet(
            ws_res,
            [
                "#", "Sana", "Maktab", "Tizim", "Rol", "Sinf/Toifa", "F.I.Sh",
                "Fan/Yo'nalish", "Ball", "Maks. ball", "To'g'ri", "Foiz", "1-bosqich", "2-bosqich", "Bo'shliqlar",
            ],
            res_rows,
        )

        ws_lead = wb.create_sheet("Rahbarlar AI")
        lead_rows = []
        for idx, r in enumerate([x for x in test_results if x.get("role") == "Maktab rahbari"], start=1):
            ai = r.get("aiAnalysis") or {}
            lead_rows.append([
                idx,
                r.get("saved_at") or r.get("date", ""),
                f"{r.get('schoolId', '')}-maktab",
                r.get("name", ""),
                r.get("score", ""),
                r.get("pct", ""),
                ai.get("levelTitle", ""),
                ai.get("aiOverview", ""),
                ai.get("horizon30", ""),
                ai.get("horizon60", ""),
                ai.get("horizon90", ""),
            ])
        style_sheet(
            ws_lead,
            ["#", "Sana", "Maktab", "F.I.Sh", "Ball", "Foiz", "Daraja", "AI xulosa", "1-30 kun", "31-60 kun", "61-90 kun"],
            lead_rows,
        )

        buf = io.BytesIO()
        wb.save(buf)
        return (
            buf.getvalue(),
            "xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    except Exception as exc:
        logging.info("openpyxl ishlatilmadi (%s), .xls HTML fallback qaytariladi.", exc)
        return generate_admin_excel_html(), "xls", "application/vnd.ms-excel"


def build_leader_ai_summary_text(rec: dict) -> str:
    """Maktab rahbari testi natijasidan AI tahlil xulosasini tayyorlaydi."""
    ai = rec.get("aiAnalysis") or {}
    if ai:
        level = ai.get("levelTitle", "Aniqlanmagan")
        overview = ai.get("aiOverview", "")
        breakdown = ai.get("breakdown") or []
        lines = [
            f"🏫 <b>{html.escape(str(rec.get('schoolId', '')))}-maktab</b> | 👤 <b>{html.escape(str(rec.get('name', 'Rahbar')))}</b>",
            f"Lavozim: {html.escape(str(rec.get('category', 'Maktab rahbari')))}",
            f"📊 Ball: <b>{rec.get('score', 0)} / {rec.get('maxScore', 100)}</b> ({rec.get('correct', 0)}/{rec.get('totalQ', 40)} to'g'ri, {rec.get('pct', 0)}%)",
            f"🏅 Daraja: <b>{html.escape(str(level))}</b>",
        ]
        if overview:
            lines.append(f"\n🤖 <b>AI xulosasi:</b> {html.escape(str(overview))}")
        if breakdown:
            lines.append("\n📌 <b>Yo'nalishlar kesimida:</b>")
            for b in breakdown:
                lines.append(
                    f"• {html.escape(str(b.get('label', '')))}: <b>{b.get('score', 0)}/{b.get('max', 25)} ({b.get('pct', 0)}%)</b>"
                )
        if ai.get("horizon30"):
            lines.append(f"\n🗓 <b>1–30 kun:</b> {html.escape(str(ai.get('horizon30')))}")
        if ai.get("horizon60"):
            lines.append(f"🗓 <b>31–60 kun:</b> {html.escape(str(ai.get('horizon60')))}")
        if ai.get("horizon90"):
            lines.append(f"🗓 <b>61–90 kun:</b> {html.escape(str(ai.get('horizon90')))}")
        return "\n".join(lines)

    # Agar aiAnalysis obyekt kelmagan bo'lsa, mavjud maydonlardan tuzish
    pct = int(rec.get("pct") or 0)
    score = float(rec.get("score") or 0)
    if score >= 85:
        level = "Strategik transformatsion rahbar"
        advice = "Tizimli tahlil va mentorlik tajribasini boshqa yo'nalishlarga yoyish tavsiya etiladi."
    elif score >= 65:
        level = "Barqaror operativ rahbar"
        advice = "Tahliliy chuqurlik va jamoani faol jalb etishni kuchaytirish lozim."
    elif score >= 45:
        level = "Reaktiv / o'tish bosqichidagi rahbar"
        advice = "Oldindan rejalashtirish, nazorat ro'yxatlari va metodik qo'llab-quvvatlashni kuchaytiring."
    else:
        level = "Shoshilinch metodik va boshqaruv ko'magiga muhtoj rahbar"
        advice = "Tuman metodik xizmati ko'magida 30-60-90 kunlik ustuvor reja tuzish zarur."

    return (
        f"🏫 <b>{html.escape(str(rec.get('schoolId', '')))}-maktab</b> | 👤 <b>{html.escape(str(rec.get('name', 'Rahbar')))}</b>\n"
        f"📊 Ball: <b>{score} / {rec.get('maxScore', 100)}</b> ({pct}%)\n"
        f"🏅 Daraja: <b>{level}</b>\n"
        f"⚠️ Bo'shliqlar: {html.escape(str(rec.get('gaps', '—')))}\n"
        f"🤖 AI tavsiya: {advice}"
    )


def generate_admin_excel_html() -> bytes:
    """Botdan ro'yxatdan o'tganlar, test natijalari va rahbarlar AI tahlilini .XLS formatda yaratadi."""
    esc = lambda v: html.escape(str(v if v is not None else ""))

    users_rows_list = list(registered_users.items())
    results_rows_list = list(test_results)
    leader_rows = [r for r in results_rows_list if r.get("role") == "Maktab rahbari"]

    avg_pct = (
        round(sum(float(r.get("pct") or 0) for r in results_rows_list) / len(results_rows_list))
        if results_rows_list
        else 0
    )
    leader_avg = (
        f"{sum(float(r.get('score') or 0) for r in leader_rows) / len(leader_rows):.1f}"
        if leader_rows
        else "0.0"
    )

    users_table_html = (
        "".join(
            f"""
            <tr>
              <td>{idx}</td>
              <td>{esc(uid)}</td>
              <td>{esc(u.get('full_name', ''))}</td>
              <td>{esc(u.get('school', ''))}-maktab</td>
              <td>{esc(u.get('role', ''))}</td>
              <td>{esc(u.get('username', '—'))}</td>
              <td>{esc(u.get('registered_at', '—'))}</td>
            </tr>"""
            for idx, (uid, u) in enumerate(users_rows_list, start=1)
        )
        or '<tr><td colspan="7">Hozircha botdan ro\'yxatdan o\'tgan foydalanuvchilar yo\'q.</td></tr>'
    )

    all_results_html = (
        "".join(
            f"""
            <tr>
              <td>{idx}</td>
              <td>{esc(r.get('date', ''))}</td>
              <td>{esc(r.get('schoolId', ''))}-maktab</td>
              <td>{esc(r.get('system', ''))}</td>
              <td>{esc(r.get('role', ''))}</td>
              <td>{esc(r.get('category', ''))}</td>
              <td>{esc(r.get('name', ''))}</td>
              <td>{esc(r.get('subject', ''))}</td>
              <td>{esc(r.get('score', ''))}</td>
              <td>{esc(r.get('maxScore', ''))}</td>
              <td>{esc(r.get('correct', ''))} / {esc(r.get('totalQ', ''))}</td>
              <td>{esc(r.get('pct', ''))}%</td>
              <td>{esc(r.get('stage1', '—'))}</td>
              <td>{esc(r.get('stage2', '—'))}</td>
              <td>{esc(r.get('gaps', '—'))}</td>
            </tr>"""
            for idx, r in enumerate(results_rows_list, start=1)
        )
        or '<tr><td colspan="15">Hali test natijalari mavjud emas.</td></tr>'
    )

    leader_table_parts = []
    for idx, r in enumerate(leader_rows, start=1):
        ai = r.get("aiAnalysis") or {}
        bd = {b.get("key"): b for b in (ai.get("breakdown") or [])}
        m_txt = f"{bd['method']['score']}/{bd['method']['max']} ({bd['method']['pct']}%)" if "method" in bd else esc(r.get("stage1", "—"))
        t_txt = f"{bd['teachers']['score']}/{bd['teachers']['max']} ({bd['teachers']['pct']}%)" if "teachers" in bd else "—"
        s_txt = f"{bd['students']['score']}/{bd['students']['max']} ({bd['students']['pct']}%)" if "students" in bd else "—"
        st_txt = f"{bd['staff']['score']}/{bd['staff']['max']} ({bd['staff']['pct']}%)" if "staff" in bd else "—"
        plan_txt = " | ".join(
            x
            for x in [
                f"30 kun: {ai.get('horizon30')}" if ai.get("horizon30") else "",
                f"60 kun: {ai.get('horizon60')}" if ai.get("horizon60") else "",
                f"90 kun: {ai.get('horizon90')}" if ai.get("horizon90") else "",
            ]
            if x
        ) or "—"
        leader_table_parts.append(
            f"""
            <tr>
              <td>{idx}</td>
              <td>{esc(r.get('date', ''))}</td>
              <td>{esc(r.get('schoolId', ''))}-maktab</td>
              <td>{esc(r.get('name', ''))}</td>
              <td>{esc(r.get('category', ''))}</td>
              <td>{esc(r.get('score', ''))} / {esc(r.get('maxScore', 100))}</td>
              <td>{esc(r.get('correct', ''))} / {esc(r.get('totalQ', 40))} ({esc(r.get('pct', ''))}%)</td>
              <td>{esc(ai.get('levelTitle', 'Tahlil qilingan'))}</td>
              <td>{m_txt}</td>
              <td>{t_txt}</td>
              <td>{s_txt}</td>
              <td>{st_txt}</td>
              <td>{esc(ai.get('aiOverview', r.get('gaps', '—')))}</td>
              <td>{esc(plan_txt)}</td>
            </tr>"""
        )

    leader_table_html = (
        "".join(leader_table_parts)
        or '<tr><td colspan="14">Maktab rahbarlari tomonidan hali test topshirilmagan.</td></tr>'
    )

    doc = f"""<html xmlns:o="urn:schemas-microsoft-com:office:office"
      xmlns:x="urn:schemas-microsoft-com:office:excel"
      xmlns="http://www.w3.org/TR/REC-html40">
<head>
  <meta charset="UTF-8" />
  <style>
    body {{ font-family: Arial, sans-serif; font-size: 11pt; }}
    h2 {{ color: #1e3a8a; }}
    h3 {{ color: #312e81; margin-top: 20px; }}
    table {{ border-collapse: collapse; width: 100%; margin-top: 8px; }}
    th {{ background: #dbeafe; color: #0f172a; font-weight: bold; border: 1px solid #94a3b8; padding: 6px; text-align: left; }}
    td {{ border: 1px solid #cbd5e1; padding: 5px; vertical-align: top; }}
    .summary-box td {{ background: #f8fafc; font-weight: bold; }}
  
  </style>
</head>
<body>
  <h2>Karmana Tumani Ta'lim Sifati Platformasi — Admin Excel Hisoboti</h2>
  <p>Yaratilgan vaqt: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}</p>

  <table class="summary-box">
    <tr>
      <td>Botdan ro'yxatdan o'tganlar:</td>
      <td>{len(users_rows_list)} nafar</td>
      <td>Jami test natijalari:</td>
      <td>{len(results_rows_list)} ta (O'rtacha: {avg_pct}%)</td>
      <td>Maktab rahbarlari testlari:</td>
      <td>{len(leader_rows)} ta (O'rtacha: {leader_avg} / 100.0)</td>
    </tr>
  </table>

  <h3>1. Botdan ro'yxatdan o'tgan foydalanuvchilar</h3>
  <table>
    <thead>
      <tr>
        <th>#</th>
        <th>Telegram ID</th>
        <th>F.I.Sh</th>
        <th>Maktab</th>
        <th>Rol</th>
        <th>Username</th>
        <th>Ro'yxatdan o'tgan vaqt</th>
      </tr>
    </thead>
    <tbody>{users_table_html}</tbody>
  </table>

  <h3>2. Barcha foydalanuvchilar test natijalari</h3>
  <table>
    <thead>
      <tr>
        <th>#</th>
        <th>Sana</th>
        <th>Maktab</th>
        <th>Baholash tizimi</th>
        <th>Rol</th>
        <th>Sinf / Toifa</th>
        <th>F.I.Sh</th>
        <th>Fan / Yo'nalish</th>
        <th>Ball</th>
        <th>Maks. ball</th>
        <th>To'g'ri javob</th>
        <th>Foiz</th>
        <th>1-bosqich</th>
        <th>2-bosqich</th>
        <th>Aniqlangan bo'shliqlar</th>
      </tr>
    </thead>
    <tbody>{all_results_html}</tbody>
  </table>

  <h3>3. Maktab rahbarlari testlari va AI tahlili (40 savol × 2.5 = 100.0 ball)</h3>
  <table>
    <thead>
      <tr>
        <th>#</th>
        <th>Sana</th>
        <th>Maktab</th>
        <th>Rahbar F.I.Sh</th>
        <th>Lavozim</th>
        <th>Yakuniy ball</th>
        <th>To'g'ri javoblar</th>
        <th>Rahbarlik darajasi (AI)</th>
        <th>Metodika (25)</th>
        <th>O'qituvchilar (25)</th>
        <th>O'quvchilar (25)</th>
        <th>Xodimlar (25)</th>
        <th>AI tahlil xulosasi</th>
        <th>30-60-90 kunlik reja</th>
      </tr>
    </thead>
    <tbody>{leader_table_html}</tbody>
  </table>
</body>
</html>"""
    return ("\uFEFF" + doc).encode("utf-8")


async def notify_admins_about_leader_result(rec: dict) -> None:
    if bot_instance is None or not authenticated_admins:
        return
    text = (
        "🧑‍💼 <b>Yangi maktab rahbari testi AI tahlili</b>\n\n"
        + build_leader_ai_summary_text(rec)
    )
    for admin_id in list(authenticated_admins):
        try:
            await bot_instance.send_message(admin_id, text, parse_mode="HTML")
        except Exception as exc:
            logging.warning("Adminga (%s) xabar yuborib bo'lmadi: %s", admin_id, exc)


class RegState(StatesGroup):
    full_name = State()
    school = State()
    role = State()


PLATFORM_HTML = r"""<!DOCTYPE html>
<html lang="uz">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Karmana Tumani Ta'lim Sifati Platformasi — 2026</title>
  <script src="https://telegram.org/js/telegram-web-app.js"></script>
  <script src="https://cdn.tailwindcss.com"></script>
  <style>
    @keyframes fadeIn {
      from { opacity: 0; transform: translateY(8px); }
      to { opacity: 1; transform: translateY(0); }
    }
    @keyframes ratingEntrance {
      0% { opacity: 0; transform: translateY(14px) scale(0.985); }
      100% { opacity: 1; transform: translateY(0) scale(1); }
    }
    @keyframes abiturEntrance {
      0% { opacity: 0; transform: translateX(18px) scale(0.985); }
      100% { opacity: 1; transform: translateX(0) scale(1); }
    }
    @keyframes langEntrance {
      0% { opacity: 0; transform: scale(0.965) translateY(12px); }
      65% { opacity: 1; transform: scale(1.008) translateY(-2px); }
      100% { opacity: 1; transform: scale(1) translateY(0); }
    }
    @keyframes cardPressPulse {
      0% { transform: scale(1); }
      45% { transform: scale(0.972); }
      100% { transform: scale(1); }
    }

    .fade-in { animation: fadeIn 0.25s ease-out; }
    .fx-rating-enter { animation: ratingEntrance 0.34s cubic-bezier(0.22, 1, 0.36, 1) both; }
    .fx-abitur-enter { animation: abiturEntrance 0.36s cubic-bezier(0.22, 1, 0.36, 1) both; }
    .fx-lang-enter { animation: langEntrance 0.4s cubic-bezier(0.2, 0.9, 0.25, 1) both; }
    .home-card-press { animation: cardPressPulse 0.28s cubic-bezier(0.22, 1, 0.36, 1); }

    .option-card { transition: all 0.15s ease; }
    .option-card:hover:not(:disabled) { transform: translateX(2px); }
    .svg-box svg { width: 100%; height: auto; max-height: 230px; display: block; margin: 0 auto; }
  
    /* === ZUHRA AI ROBOT BOOT OVERLAY & FLOATING ASSISTANT === */
    @keyframes aiFloat {
      0%, 100% { transform: translateY(0px) rotate(0deg); }
      50% { transform: translateY(-10px) rotate(1.2deg); }
    }
    @keyframes aiWaveArm {
      0%, 100% { transform: rotate(0deg); }
      20% { transform: rotate(-28deg); }
      40% { transform: rotate(12deg); }
      60% { transform: rotate(-24deg); }
      80% { transform: rotate(8deg); }
    }
    @keyframes aiPulseRing {
      0% { transform: scale(0.88); opacity: 0.85; }
      70% { transform: scale(1.22); opacity: 0; }
      100% { transform: scale(1.22); opacity: 0; }
    }
    @keyframes aiSpinSlow {
      from { transform: rotate(0deg); }
      to { transform: rotate(360deg); }
    }
    @keyframes aiSpinReverse {
      from { transform: rotate(360deg); }
      to { transform: rotate(0deg); }
    }
    @keyframes aiScanBeam {
      0%, 100% { transform: translateY(-48px); opacity: 0; }
      20%, 80% { opacity: 0.9; }
      50% { transform: translateY(62px); opacity: 1; }
    }
    @keyframes aiBlink {
      0%, 92%, 100% { transform: scaleY(1); }
      95%, 97% { transform: scaleY(0.12); }
    }
    @keyframes aiVoiceBar {
      0%, 100% { transform: scaleY(0.35); }
      50% { transform: scaleY(1); }
    }
    @keyframes aiAntennaGlow {
      0%, 100% { filter: drop-shadow(0 0 4px #38bdf8); transform: scale(1); }
      50% { filter: drop-shadow(0 0 12px #22d3ee); transform: scale(1.18); }
    }
    @keyframes aiDockBounce {
      0%, 100% { transform: translateY(0) scale(1); }
      35% { transform: translateY(-10px) scale(1.09); }
      65% { transform: translateY(-3px) scale(1.03); }
    }
    @keyframes aiBubblePop {
      from { opacity: 0; transform: translateY(10px) scale(0.92); }
      to { opacity: 1; transform: translateY(0) scale(1); }
    }

    #aiBootOverlay {
      position: fixed;
      inset: 0;
      z-index: 9999;
      display: flex;
      align-items: center;
      justify-content: center;
      background: radial-gradient(circle at 50% 35%, #0f172a 0%, #060b1d 58%, #020617 100%);
      color: #f8fafc;
      overflow: hidden;
      transition: opacity 0.6s cubic-bezier(0.22, 1, 0.36, 1), transform 0.6s cubic-bezier(0.22, 1, 0.36, 1);
    }
    #aiBootOverlay.ai-boot-hidden {
      opacity: 0;
      transform: scale(1.06);
      pointer-events: none;
    }
    #aiNeuralCanvas {
      position: absolute;
      inset: 0;
      width: 100%;
      height: 100%;
      opacity: 0.72;
    }
    #aiConfettiCanvas {
      position: fixed;
      inset: 0;
      width: 100%;
      height: 100%;
      pointer-events: none;
      z-index: 9990;
    }
    .ai-boot-stage {
      position: relative;
      z-index: 2;
      display: flex;
      flex-direction: column;
      align-items: center;
      text-align: center;
      padding: 24px 20px;
      max-width: 440px;
      width: 100%;
    }
    .ai-holo-wrap {
      position: relative;
      width: 210px;
      height: 210px;
      display: flex;
      align-items: center;
      justify-content: center;
      margin-bottom: 18px;
    }
    .ai-ring-outer {
      position: absolute;
      inset: 0;
      border-radius: 9999px;
      border: 1.5px dashed rgba(56, 189, 248, 0.55);
      animation: aiSpinSlow 14s linear infinite;
    }
    .ai-ring-inner {
      position: absolute;
      inset: 16px;
      border-radius: 9999px;
      border: 2px solid transparent;
      border-top-color: #22d3ee;
      border-bottom-color: #818cf8;
      animation: aiSpinReverse 6s linear infinite;
      box-shadow: 0 0 28px rgba(34, 211, 238, 0.25);
    }
    .ai-ring-pulse {
      position: absolute;
      inset: 22px;
      border-radius: 9999px;
      border: 2px solid rgba(56, 189, 248, 0.5);
      animation: aiPulseRing 2.2s ease-out infinite;
    }
    .ai-robot-hero {
      width: 150px;
      height: 150px;
      animation: aiFloat 3.1s ease-in-out infinite;
      filter: drop-shadow(0 16px 32px rgba(14, 165, 233, 0.35));
    }
    .ai-arm-wave {
      transform-origin: 124px 95px;
      animation: aiWaveArm 2.1s ease-in-out infinite;
    }
    .ai-eye-group {
      transform-origin: center;
      animation: aiBlink 4.2s infinite;
    }
    .ai-antenna-tip {
      transform-origin: 80px 18px;
      animation: aiAntennaGlow 1.6s ease-in-out infinite;
    }
    .ai-scan-line {
      position: absolute;
      left: 34px;
      right: 34px;
      height: 2px;
      background: linear-gradient(90deg, transparent, #22d3ee, #ffffff, #22d3ee, transparent);
      box-shadow: 0 0 12px #22d3ee;
      animation: aiScanBeam 2.4s ease-in-out infinite;
      pointer-events: none;
    }
    .ai-voice-bars {
      display: inline-flex;
      align-items: center;
      gap: 3px;
      height: 18px;
    }
    .ai-voice-bars span {
      display: block;
      width: 3px;
      height: 100%;
      border-radius: 9999px;
      background: linear-gradient(180deg, #38bdf8, #818cf8);
      animation: aiVoiceBar 0.9s ease-in-out infinite;
    }
    .ai-voice-bars span:nth-child(2) { animation-delay: 0.15s; }
    .ai-voice-bars span:nth-child(3) { animation-delay: 0.3s; }
    .ai-voice-bars span:nth-child(4) { animation-delay: 0.45s; }
    .ai-voice-bars span:nth-child(5) { animation-delay: 0.6s; }
    .ai-boot-progress-track {
      width: 100%;
      max-width: 280px;
      height: 7px;
      border-radius: 9999px;
      background: rgba(148, 163, 184, 0.2);
      overflow: hidden;
      margin: 14px auto 10px;
      border: 1px solid rgba(56, 189, 248, 0.25);
    }
    .ai-boot-progress-fill {
      height: 100%;
      width: 0%;
      border-radius: 9999px;
      background: linear-gradient(90deg, #06b6d4, #3b82f6, #8b5cf6, #22d3ee);
      background-size: 200% 100%;
      transition: width 0.2s linear;
      box-shadow: 0 0 12px rgba(34, 211, 238, 0.65);
    }

    
    /* === 3D PARALLAX, LASER GRID FLOOR, TELEPORT BEAM & MOOD STATES === */
    @keyframes aiGridScroll {
      from { background-position: 0 0; }
      to { background-position: 0 44px; }
    }
    @keyframes aiTeleportIn {
      0% { opacity: 0; transform: scaleY(1.35) scaleX(0.25) translateY(-40px); filter: brightness(2.8) blur(6px); }
      55% { opacity: 1; transform: scaleY(0.95) scaleX(1.06) translateY(0); filter: brightness(1.35) blur(0); }
      100% { opacity: 1; transform: scaleY(1) scaleX(1) translateY(0); filter: brightness(1) blur(0); }
    }
    @keyframes aiThrusterFlame {
      0%, 100% { transform: scaleY(0.85) scaleX(0.95); opacity: 0.78; }
      50% { transform: scaleY(1.32) scaleX(1.08); opacity: 1; }
    }
    @keyframes aiOopsShake {
      0%, 100% { transform: translateX(0) rotate(0deg); }
      20% { transform: translateX(-6px) rotate(-6deg); }
      40% { transform: translateX(6px) rotate(6deg); }
      60% { transform: translateX(-4px) rotate(-3deg); }
      80% { transform: translateX(4px) rotate(3deg); }
    }
    @keyframes aiThinkingTilt {
      0%, 100% { transform: rotate(-5deg) translateY(-2px); }
      50% { transform: rotate(5deg) translateY(-5px); }
    }
    .ai-cyber-floor {
      position: absolute;
      left: -25%;
      right: -25%;
      bottom: -8%;
      height: 46%;
      background-image:
        linear-gradient(to right, rgba(34, 211, 238, 0.24) 1px, transparent 1px),
        linear-gradient(to bottom, rgba(56, 189, 248, 0.28) 1px, transparent 1px);
      background-size: 44px 44px;
      transform: perspective(360px) rotateX(68deg);
      transform-origin: center top;
      mask-image: linear-gradient(to bottom, rgba(0,0,0,0.9) 0%, rgba(0,0,0,0) 92%);
      -webkit-mask-image: linear-gradient(to bottom, rgba(0,0,0,0.9) 0%, rgba(0,0,0,0) 92%);
      animation: aiGridScroll 1.8s linear infinite;
      pointer-events: none;
      z-index: 1;
    }
    .ai-holo-wrap {
      perspective: 900px;
      transform-style: preserve-3d;
    }
    .ai-holo-3d-tilt {
      position: relative;
      width: 100%;
      height: 100%;
      display: flex;
      align-items: center;
      justify-content: center;
      transform-style: preserve-3d;
      transition: transform 0.12s ease-out;
      animation: aiTeleportIn 0.9s cubic-bezier(0.22, 1, 0.36, 1) both;
    }
    .ai-teleport-beam {
      position: absolute;
      top: -30%;
      bottom: -15%;
      left: 28%;
      right: 28%;
      background: linear-gradient(180deg, rgba(34, 211, 238, 0), rgba(34, 211, 238, 0.22), rgba(56, 189, 248, 0));
      filter: blur(8px);
      pointer-events: none;
      opacity: 0.7;
    }
    .ai-thruster {
      transform-origin: center top;
      animation: aiThrusterFlame 0.32s ease-in-out infinite;
    }
    #aiRobotFab.ai-mood-happy {
      background: radial-gradient(circle at 30% 25%, #34d399, #059669 65%, #064e3b 100%);
      border-color: #6ee7b7;
      box-shadow: 0 0 32px rgba(52, 211, 153, 0.75);
      animation: aiDockBounce 0.6s cubic-bezier(0.22, 1, 0.36, 1);
    }
    #aiRobotFab.ai-mood-oops {
      background: radial-gradient(circle at 30% 25%, #fb7185, #be123c 65%, #4c0519 100%);
      border-color: #fda4af;
      box-shadow: 0 0 28px rgba(251, 113, 133, 0.7);
      animation: aiOopsShake 0.48s ease-in-out;
    }
    #aiRobotFab.ai-mood-thinking {
      background: radial-gradient(circle at 30% 25%, #facc15, #ca8a04 65%, #422006 100%);
      border-color: #fde047;
      box-shadow: 0 0 28px rgba(250, 204, 21, 0.65);
      animation: aiThinkingTilt 1.4s ease-in-out infinite;
    }
    #aiRobotFab.ai-mood-celebrate {
      background: radial-gradient(circle at 30% 25%, #facc15, #8b5cf6 52%, #06b6d4 100%);
      border-color: #fef08a;
      box-shadow: 0 0 40px rgba(168, 85, 247, 0.85);
      animation: aiDockBounce 0.7s ease-in-out infinite;
    }

    
    @keyframes aiHeroBreath {
      0%, 100% { transform: translateY(0px) scale(1); filter: drop-shadow(0 0 28px rgba(34, 211, 238, 0.55)); }
      50% { transform: translateY(-9px) scale(1.045); filter: drop-shadow(0 0 44px rgba(129, 140, 248, 0.72)); }
    }
    @keyframes aiHeroSheen {
      0% { transform: translateX(-140%) skewX(-24deg); opacity: 0; }
      35% { opacity: 0.45; }
      65% { opacity: 0.45; }
      100% { transform: translateX(180%) skewX(-24deg); opacity: 0; }
    }
    .ai-holo-wrap { width: 244px !important; height: 244px !important; }
    .ai-hero-3d-frame {
      position: relative;
      width: 214px;
      height: 214px;
      border-radius: 9999px;
      overflow: hidden;
      border: 2px solid rgba(56, 189, 248, 0.72);
      box-shadow: 0 0 40px rgba(34, 211, 238, 0.42), inset 0 0 24px rgba(15, 23, 42, 0.85);
      animation: aiHeroBreath 3.2s ease-in-out infinite;
    }
    .ai-hero-3d-img {
      width: 100%;
      height: 100%;
      object-fit: cover;
      display: block;
      -webkit-mask-image: radial-gradient(circle, #000 66%, transparent 100%);
      mask-image: radial-gradient(circle, #000 66%, transparent 100%);
    }
    .ai-hero-sheen {
      position: absolute;
      inset: 0;
      width: 48%;
      background: linear-gradient(90deg, transparent, rgba(224, 242, 254, 0.35), transparent);
      animation: aiHeroSheen 3.8s ease-in-out infinite;
      pointer-events: none;
    }
    #aiRobotFab {
      padding: 0 !important;
      overflow: visible !important;
    }

    /* Floating Mini Robot Dock */
    #aiRobotDock {
      position: fixed;
      right: 16px;
      bottom: 74px;
      z-index: 45;
      display: flex;
      flex-direction: column;
      align-items: flex-end;
      gap: 10px;
    }
    @media (min-width: 640px) {
      #aiRobotDock { right: 24px; bottom: 24px; }
    }
    #aiRobotFab {
      position: relative;
      width: 62px;
      height: 62px;
      border-radius: 9999px;
      background: radial-gradient(circle at 30% 25%, #0ea5e9, #1e3a8a 65%, #0f172a 100%);
      border: 2px solid rgba(125, 211, 252, 0.8);
      box-shadow: 0 10px 28px rgba(14, 165, 233, 0.45), inset 0 0 12px rgba(56, 189, 248, 0.45);
      display: flex;
      align-items: center;
      justify-content: center;
      cursor: pointer;
      animation: aiFloat 3.4s ease-in-out infinite;
      transition: transform 0.2s ease, box-shadow 0.2s ease;
    }
    #aiRobotFab:hover {
      transform: scale(1.09);
      box-shadow: 0 12px 32px rgba(34, 211, 238, 0.65);
    }
    #aiRobotFab.ai-excited {
      animation: aiDockBounce 0.65s cubic-bezier(0.22, 1, 0.36, 1);
    }
    .ai-fab-ring {
      position: absolute;
      inset: -5px;
      border-radius: 9999px;
      border: 2px solid rgba(34, 211, 238, 0.45);
      animation: aiPulseRing 2.6s ease-out infinite;
      pointer-events: none;
    }
    .ai-fab-badge {
      position: absolute;
      top: -2px;
      right: -2px;
      width: 14px;
      height: 14px;
      border-radius: 9999px;
      background: #22c55e;
      border: 2px solid #0f172a;
      box-shadow: 0 0 8px #22c55e;
    }
    #aiRobotBubble {
      width: 320px;
      max-width: calc(100vw - 32px);
      background: rgba(15, 23, 42, 0.94);
      backdrop-filter: blur(14px);
      -webkit-backdrop-filter: blur(14px);
      color: #f8fafc;
      border: 1px solid rgba(56, 189, 248, 0.4);
      border-radius: 20px;
      padding: 14px;
      box-shadow: 0 20px 45px rgba(2, 6, 23, 0.55);
      animation: aiBubblePop 0.28s cubic-bezier(0.22, 1, 0.36, 1) both;
    }
    #aiRobotBubble.hidden { display: none; }
    #aiRobotToast {
      max-width: 220px;
      background: rgba(15, 23, 42, 0.92);
      color: #e0f2fe;
      border: 1px solid rgba(56, 189, 248, 0.45);
      border-radius: 14px;
      padding: 7px 11px;
      font-size: 11px;
      font-weight: 700;
      box-shadow: 0 10px 24px rgba(2, 6, 23, 0.35);
      animation: aiBubblePop 0.25s ease both;
      pointer-events: none;
    }
    #aiRobotToast.hidden { display: none; }
  
  
    /* === FAN OLIMLARI (FULL-BODY 3D SCHOLARS & 3D DISCOVERY ENGINE) === */
    @keyframes schHoverFloat {
      0%, 100% { transform: translateY(0px) rotateY(var(--rx, 0deg)) rotateX(var(--ry, 0deg)); }
      50% { transform: translateY(-8px) rotateY(var(--rx, 0deg)) rotateX(var(--ry, 0deg)); }
    }
    @keyframes schScanSweep {
      0% { transform: translateY(-120%); opacity: 0; }
      20%, 80% { opacity: 0.7; }
      100% { transform: translateY(420px); opacity: 0; }
    }
    #scholarsModal {
      position: fixed;
      inset: 0;
      z-index: 9500;
      background: radial-gradient(circle at 50% 18%, #0f172a 0%, #050a1b 65%, #020617 100%);
      color: #f8fafc;
      overflow-y: auto;
      display: flex;
      flex-direction: column;
      padding: 14px 12px 96px;
    }
    #scholarsModal.hidden { display: none; }
    .sch-stage-card {
      position: relative;
      background: linear-gradient(160deg, rgba(15, 23, 42, 0.92), rgba(7, 13, 30, 0.96));
      border: 1px solid rgba(56, 189, 248, 0.35);
      border-radius: 22px;
      padding: 14px;
      box-shadow: 0 20px 55px rgba(2, 6, 23, 0.65), inset 0 0 32px rgba(14, 165, 233, 0.08);
      overflow: hidden;
    }
    .sch-fullbody-wrap {
      position: relative;
      width: 100%;
      max-width: 280px;
      aspect-ratio: 2 / 3;
      margin: 0 auto;
      border-radius: 20px;
      overflow: hidden;
      background: #050a1b;
      border: 1.5px solid rgba(56, 189, 248, 0.45);
      box-shadow: 0 0 34px rgba(34, 211, 238, 0.25);
      perspective: 900px;
    }
    .sch-fullbody-img {
      width: 100%;
      height: 100%;
      object-fit: cover;
      object-position: center bottom;
      display: block;
      animation: schHoverFloat 4.2s ease-in-out infinite;
      transition: transform 0.15s ease-out;
    }
    .sch-scan-line {
      position: absolute;
      left: 0; right: 0; top: 0;
      height: 2px;
      background: linear-gradient(90deg, transparent, #22d3ee, #ffffff, #22d3ee, transparent);
      box-shadow: 0 0 12px #22d3ee;
      animation: schScanSweep 3.4s ease-in-out infinite;
      pointer-events: none;
    }
    #scholar3dCanvas {
      width: 100%;
      height: 250px;
      display: block;
      border-radius: 16px;
      background: radial-gradient(circle at center, rgba(14, 165, 233, 0.16), rgba(2, 6, 23, 0.92));
      border: 1px solid rgba(129, 140, 248, 0.35);
      cursor: grab;
      touch-action: none;
    }
    #scholar3dCanvas:active { cursor: grabbing; }

  </style>
</head>
<body class="bg-slate-50 text-slate-800 min-h-screen flex flex-col pb-24">

  <!-- CONFETTI EFFEKTLARI -->
  <canvas id="aiConfettiCanvas"></canvas>

  <!-- ZUHRA AI ROBOT KIRISH ANIMATSIYASI (BOOT INTRO) -->
  <div id="aiBootOverlay" aria-label="Zuhra AI Intro" data-no-auto-translate="1">
    <canvas id="aiNeuralCanvas"></canvas>
    <div class="ai-cyber-floor"></div>
    <div class="ai-boot-stage">
      <div class="ai-holo-wrap">
        <div class="ai-teleport-beam"></div>
        <div id="aiHoloTilt" class="ai-holo-3d-tilt">
        <div class="ai-ring-outer"></div>
        <div class="ai-ring-inner"></div>
        <div class="ai-ring-pulse"></div>
        <div class="ai-scan-line"></div>
        <div class="ai-hero-3d-frame"><img src="data:image/webp;base64,UklGRs5CAABXRUJQVlA4IMJCAABwIAGdASrMAcwBPmEuk0ckIqGqJJM6KUAMCWdu/CXkzWJkh3szmRr0rPz+3G6okS2yvUr/YenJ6sOdH9Pm9i+jx0zuQMTPuY/7Hw//HfrX83/ff3Z/xfRA9Z/xPMn+Xfij+L/h/T7wV+geoj+T/1D/f8Encb0C+/v/N8PfVZ8Lf9H3Av6P/ZP+d5bPh9/gP+h7A384/wH/u/0X+M9zz/5/3Xob/R/9X/9f9l8Cn8//wnpwf//3e+kX+6pH7cINueAIW0gtTN+pW3PALaYXVWAr4IT7khHzJt3W5yQN40psqrOEB0iCirWb2FsPqTfaK/srcWmp4ZoXkbKpu7XFLQvyNQ+jkLznLRFzdySsK1b64RSaO/np8sd8D1TSLuwLcEu13iZpNoX7TRS/h2DjQM7Tp4xn5gbm89CL/dX8L2MxX9QaB0oMHDf4zouqvpolRuohj0/G3OoQHH3z4Rd9bYA55hLUZiynhaxJJGVaqYCQci5BsXC+0S6kJVpW/RLcxaJ2FhT7ysfebtUYTin2IXEIX54ZUsIrv1nD9/yweIWXTcXP0lsq8bGC36udlrIrd9KxTzUEsWUIhbE6UKBFpBfzVm4J6V02KVSgutHbIrvTyqaSzsCkR70TGOEvcPHBFNcAXIqdGtBTfSeiSGkQhvEAA/BS3Y0f4nJ3kFDLp+mj6nLv4AOFfnJkgCjb2N2Kf771Tsj74px+7gcIuw3/JhjQ/jN/ZsRmbhpf6+AMmRRFP/y2aO150vgShPPlk9Wv83gvB4ZNp37NwThpuSfeTH1NqegCFxe02Um3ld2pem5P675t4i1SdomxRvqblr8zT9Mk8rFjmysBawDgqpId9nAkSgK1NjJDAcJrktGZeL0aQ6pGuyloImSM6Y7KAxTOoUAdu0ltgw2w6bjXL8oxSmaYp1THKnKoKyjCuBGPsTeHH4sxGbOIpjrt/jgTM3xFKWRm9ikcbfRqjKhiUS2v+6QrwLM+UiVzPxGezXwNWKlRxnwQ/JeM15J8ITnlLxut6wK8dPGYKPCMhqzTOhcUKhMJ9xjYfWNq0ElvWuUG77Tu6vxknz+RAVj0LDa4C2x1FLoc/Ujm/fZJOI4UfuZO65Ai+QQLug6k+3yMJJeOccRHyIuATtm1YaR01BMmNwepZ874GPF7MAw2Kgdj3Z5Q4vU+Z1GBgSVGXMDSkTxiSu0+O5hrBiC7JijXnOmAH6N8b5iqwEZSLJ87k6fOGxz46ezZugkvnBIjI2REIu4Hk9hX2I5sfkEwGwnIwLM+TTxcadJGQnaRm3Zgi35YGitF997dh5z657xxHY83ULeArK/9rGUr76cZ2BMlf8fpuMLmqDh/kJirKPsdkLzVtkKo0WxwdhlwimhiQFE65d9skcU8HhBjiMHnEgzlP/+gBfefZsZN+/iTaxWsX0ipPoTy4FnrRk0jadKlqkaIYvel8Zf2zuQkP91aKY1lyfVQib5IVLUo3spkxyQLGdRd46yZVBHbTdxVpZcQv7UOZNKlqIsKrtNKASG6oEFa0/Oa19JdbD3Y1jEChOZNvKHBdQaVkGtONENUISffRvsVBZ9Q2Wnyw+YDa3UI/JR4FA6sxtYheKjkdqSvZpH8x7C5D+Saf4jeitVgHyFcRTX8Slgw9EDWGrstu+Dikys78pRzAEP0P2PhYCo5aRxJC6WsXKp/t700xkmCqAKW94QxvG7FbyiPIC8sandkMd1Jmj8T/PDsohODs3zmZE9LTU1tWT3bWEsxfhZRZ7g3WwlQwb1J1atyvWV4z7FAUvXk6n4Km3qxzjpnO58FK5BPr35y8/e//cWxJk8sn7AI9zG8TQO7isLI+iuhsDnjJT8wND7o1GQyzhL96LdUxijvTaWfUnh5VUcj2I+hwljAehuXq+rdFbqFyp2yZ2GD/Eo4kIhRxvkpkEprHrIHbkJikKnj9rD9G2XPqysBH/npLGFP3TNyw1X0qPWIhsUV8vFbnFV8i5TKdWGRuN5J+K7himANaE18ChK72L5GqQizmVefkHfic2N1F6A29F96n5fAgD/6IRXPy/g83r9Zu/TeVG/bUZlwP0E41QlGu75eLAEVh99UnUZugJAuulrgCTHQHnSe1xBZgjhQ9hgzOIJ4g96pzNxZWgOOr0ONVp/SyNGYptiy17uFoaHyySVIAzF9Sn5WFHL5lBivEckQCBYJNiPe7NdJzw+hxwjuimdQnF2sllukQhwkfhAdpwZEtRHpXzSN2VwNcyCLMGVhqenlX6zcKRBVh9PqFq4xpv7vXosS2gHm2pFdHIu7mCfMyenCDqgXkG97B1lrzkr5Uv/hRVQTd+NOD5bvnkxzdYJBCuMBxn20Bgqd5YHH2mPlmSzwXy36W6WcqrpbEj6wE6PKVsTWQZGb40rmjIMdVZ9ap9SzgxvHDjJWT4TN5Xy8WUsvqKKyh3v/3UWLwBjejEjCH7E5sH7e+DRG1qI9nocZt+uqCI+1om3n5Z3bLIkMvW0BJ5nS3K72ZM0cYMUWq2/ulEk1TYYswtjm1q/u6DA73BEDF101r4Pj5188cK/4N8YO9YY0eIEZYUcWB0p2k7jCavELZ3nBsIQfQrgHaa24zEDXev1KNUplIPlW1X+G3fk24odN/2m053lrD/k82vCb+lStly+VC7ZrEqvJ2grZxavvUf2lp9nVFuJK2dr4xd/ZTBh4elrUMOiHdGYeO6A1Cbts6B4BhbSDdV4E0bzw/9Snj3djIucuZwcDSWozl8YfxbAgA65GpkmEDC5a7e/QJ78sZ1Ma3p4+KjYBkTt8iqky2w68Xhk7tdITWwwbUszzVOSOh8vw8y86D+autAvToQ88dZ8NW7qmx7WatAX59108bgjupCIwYpPkxITIvmH5gzktOYj032wSOR0mezgnyu50ExLHZtX6CSZHNV+6AWsaNHGxcwKkgS0DQPAU+rmvybCE2/vLpib3NW52Zfp5I8/8r60NUXOUhalqI7zoaRfJYn1XUZumxeqVr8Hhzwd5XDOcOQRdo1QzKP4VvwS/WP259S3O7r5/vBATTCfxolCn958MjY11cJ9aydapykqM49qsfAtMp6H9szfeYYXngyBSMAAA/vVD6SWdVJkL4Q1Z41OUfO0UOpWKVyB1eYRarTMx2fRXOpV4A4dgU0MFTrSAM4UqZ6IWcVtMjv2cARKYBJW7qJTyXvPrxmACqvCfsQt+BLNGi29kVYJINuUy+Kgw41I34WD5f/YYd0BPUvOe+wA0WmEPWKiYeCoR8yibYQIWDGg8rWC7Q18uJEfk2NzqhDc+Gwjfu/dyzeTRKF4ontUp0sGOpfiNUMMN7lscfDEs25BUi7xB+uDpZ+VKB4Q6m1lgfsVQgjvIF9KPk0nf4TA2tnbHYheu5lMvC0Avop6wrrf7BhGVwmPcUHyEGBXGeKh3BwzyQ3w9lq/hSl/QuQS+BffN8qdS/ssEXJHCJWkhCiUpgu8QIly3n3NQqY46rfMsaHC0bM5IFJWxm3K6+mDuGiDi9zVS9kGsKdEFlKKr+94O84zx9/gLg0b4VMLmfkbLcC7iULj8nx3XbJlsC+kjdog3W6kTIcNNHqSghCqHrTY6sohKmlLy8sfrGBh/7gyvUvtgHAyRBbpw/r6yVN7T2OlPDguA9tvMwFbzWD8XiSmpzkpLvyZrimA5dnfcYWzAL4m2mUl5EwC4ag1r2HjQZ6Bfui5MILlq+XJkkjSanjjdzlU41LrgZxHBmX+bSFmgqaacDxEw/l4w+eSvMSoS2tycK4thHdRXUpyyvUl/aK480v7/mxyD7vZxLXa728lNmmbPOMRYI1Fq7+uXtls4jdN3MF5auOU8hymzeroGt/gKEWuFsjF/0WaK9lPB4wpcdw1CZ23obV6+xXi+Hs+wAsGbMau1kb89gqZAySWXdeyxSyva9SSLRZ4zskXqG/9S0jH+KgABrWoBnqUn/hq4tt/dGR9Ck576g3DGrPQ78RxKW+l13tYKw9mXDoD0DPLUHZzWceguVBIHxRe7lrTA7ExO8EL017VD5644MHCIulhovtpfVRLWbcBVScN9qSrZGWR2Ymyk14MYsORdp0hFvIHhuMIhu8EET001jnWYfPSxmCuVyImNkOz5cdDOimJwcVMuymwYT8FiK0l7LGchbCOamWADJ2hJTWBGm0nF9KnSj5H5uhuKPsy7XMgKDIQjtfVNf5Pg4NulN8fUzCykEEXlANe6I1rwz6n2mRfq8DN8kwDhv/NucnNwjBTJ0f7YvLu9zxPiPcBg1G32otvXTsYaIDgOvekk1UmH8Vw5FOQuqhzcJ3D+P/ZDxBEUAxPdqb2NgKOX08hSQRDgAWqr+WTS8XpXsIXVZWZpxkQ9UJzv2RsW6vkiGiu6Kaa8HBeANj6zzr1nE/H1upterKMx9hAljtsBgFzNy7igwru7rNlpGGgHjS/hwxYMV0+l0yWnK9INiT0R5q5iVugop85l25h166XdpomvK023GmSu69k4Pi2ODroJbdPJgFqtbkXfcUhtiZMg6STvQ3XAUL4OkcFuAzJ0coDf023e4xgs8xnSo4/cmbLYjYcs4T39fzHieJOF45WwKeXyuJ7sO2iJc2BeLKLJwbiCvIKGwezQqKI2aewGz+ThDJ3uxaOMGKlP2XoKCDcVGwMtWESZyGMQ92K2Lzpm3Mpizh0KY4tYgGPatRxGnjhXgKtZn/UGAf5C/GkkGEyEZ7KS7xa384ubCFQjQbrmaKbio3cJg/Oujo2vSbI5o7/d5r8/UkKhkFZ0hHhNb+3+QMa1ElhvXshQP8gWBGow4ofkhe2+D6Y0ksaOmc7zRJ3Lf+hsUCyHqiFFGLGwyCZwsi+o2G6968L4LgpYIPopuZEJNvoIjBucJVH9JKTTfk/YhW31JjtlrzBnGjQjcRwbGS78b4Ht6/pYTg+NZZjkVNZ2WxSZR5b8RpK9Ir4Q9IwW9NaiHIEKWQ20X9Nhu1uAPqmVKc2z6qYFSsfm9jMluuuJLYvpBcoozUX5d+BTP/ZpxEXW27hPQ6IyV/wNsCO4ieE4ia0Awcc4kGQbkheqSaHiE3uhjNILeGEAg77yDYebD0KAQKGWAyJGYdsIRoYSmlFgnLBD2WtyCq+XH2aUq8U5im+5G1pqF3cA+8cGxew16EhXv2y8dDZt+oy7psovOXPaS7e5zafjAeWvfJXxBlXDuhT7cJRs9yHJ+gOfbZMpfBms1vXdbmlOG2r/dnmlDnXcOLOMviu1Mah1O5SdWPXFvZ25FGrTKR4vOIsEjXNH/wSIECIsRI/Lrl3HKqlnJobzSLDIDXx/G2BLpFj2NqpvMfzIAaT3v+sYGFIE9B2HG546x17aeVoguscphwd/B9teawpAuEHRkGZwWXC+Ly9Iyin8dSsFd37yhFyY64Z+4Ou/QLM5I/+wJ9ZI2Wm5g8x8Fr8lVwe7aIDL9I3J2hxKinoWQirvjdN1D5k4L7Dj6fh9e1DmK7pqetsj9hgVNI1u+cwY6hJnWuO/kuRPcfWjloNdyR0qSAggjEMp0oHwNhRTPT22jRajgGJK+fna+AFEHynrINiFBOCvB+c1/aQ5Y2kjclxqo9N3h4KHg4zbZm5qrjM/MNb/dy96QMUxJT/Y8+ZfNITL113rlYlGs2Tbx8nCKFsb34nAJO7gp+gixO8BRcRHPxSnYVnDtvAZTZ0q/uFmwIMsNW2NeOVMIwOq2TuLPIzEMRs4VHDRtGE7e2NYLndYrGDUC4IJ/ErBfv9XYaczxB7UqXGP2zpzQlXBXOySE1vb/YMCpI2AAsmWBtO++O0KlL+NZshJUZOvIVKk0r0taUbOXZFV0wH3SxgfimXkvZgkkQdvipKOHaDFPekLsLpq1D7/XtgyNxSCF35kRwsIn+Ddyl65RF5k4LB7sG/xss+DXqqT37UfTNqiF4MyqpzcGxHQW+TndZR2ZXKoR12Zq+A4vt/HrbMTf7dbt1VcocVlSUVOTJH0dDQ4pGLJDngk0bP29EBfHM8AYI52wP4LIF5NuopG2gBIx73rHiTyWBKos2UFBvRQxiJX1+0WE4W1D6fHpiR8OQq+pdLT90i5cZAWLLJHzAA/p1J8fZ5AhrSomipPMv1z9KpTk7vSfWmivtkwQynlLzJG6gzsQlmKTbAPOQSv6m/iVGZ0pksdEH3FlNTdG7niYPUTFd4cEij3zOsdlK+p/TLi1dBjuavFvTuP9VbuOMerZTjVf0F8097jJ3fXXhVZ3K1PnS3ThU7zD0fXQYKciEpsEtry7KtzteUvOQAe1/999QpQC3EXkFJycPhouCbictUyanb9I7TF4ig4YfKR7B8amDQbyuCGpT5z1OCRdWb2sUpWAhGikDhxoF61Dtbhuocy7R5dehV+XktDqgvA3aZ7DboZJKUHo62KjHom/sgqF8PnzSQZIXwlVbJtmIM8ZC03s1kUlN2TPBDpaHOaKIyFvm1fCmAZefM7HFaGVRf1VYonOCbosXXUI5xL5noy/VGEt0W2Z63n/ZQF3oMvLcd3hOvm0sGWA1ze7JYwefBEd7rQB54hPh4gJVgq4+LQ89i3SOJ0RN/2xMyzQtQEd5NbPP2a5d9JJ/4yM7xpGmYRLfz+6LqhMsz/gYGveRDB1zVZ4bS4Pxpndx2Zwv/ngpx0ntb+1iJuAYd5buOYsZlVg9hBMNq+C5fKPTdzR3DmJM2u5hw7s6Oc97bpSsrHOY8/cLlYkMUsJTH0N0kxLu8BUWrvVX6/ghimu/MPcgW2m4dvHDas7mmueBQA5/wv/OXBO0yATP80tXtpJBjy/r5o8vr3GdLvR/y18EN/J1lGEKefbU2zsAnt/cOt+IzPyqRBEpdmylhasbzEKXY83ucFRRKGBrGXai8e9IvDfY961j3fD3+Fo6u9NTz1y9DsKTFy5lXNPaNPEdf6FekSxbPdMn2NohxpjnB61nOkI2QQ4MxTQwcD3bLf/n7VjbSiLBlTj6uU2AxMkHsSKBJIAZXCvmbmrC6ERQHydkTJ64abDFkmeHhkgLuj50DLrRzsWXSd1rAuOLsg67Oz3/hBqisPz4onzJYmTayVMmkIPJLsIHQO9iPJusPm3OriXcmHTbLjwafvzETGMFFMF+19BAwg8FCv05zBZw126sHQjGXJUxB7eoLh3i+0ighYXNKpE441hMv9WSdhu6h6YCOXugCwG/7EVKZp2iQgZ35F+igI1BVmomRn3l3D/vzlKpJ8veb6TWS+QCHE9wc1YUJIM2fNaif/Uq+OMBxLBn5QH4iY5khh1KJQbZq62TyxArTU63JX0XH6QwfMQWH/8zb5E+yZwOuIVJmZBM4o+fMRNFVHVcU9DdmQAJVSARpJzXRMeo3nXdDEyAvNJpUL1eIj1q8YgUcM6KHb/KpO5Bn8fHGeNMX0v9Bn17Yox43K+7hMLzQWwHhE/Qdd+4k7l2cgiOpm4VaVIvZtw0tF6G5cz/NPolOxiKLdsWHTeP4RKlcBm25o0l863ogK38m38bqc/11VZ9XXlCXZSdKLwoxGjKZezp0oLAr1pC74hEY2nufCO14ip0d6oM1/vIc9WZUSkmOuThYIEw/JkT5UppFs7zdF2sgKDWgyhqD+W3PeOgNrzAWbLiVjv+vV/O+tXdf/LGPgbV9Q57MgmlmRK2tbbozX/swOuN02WGyU166QH+kF4PED74Vjh+Gz/C8a/1iBsXeOpWm8SgYWlM47UuwmU4Bl7zc+3mytO3C1/Xeh9jDF02l37RLuXf8hWCBG/QnxGDsk5mhhiUVqt1F5ooeHC0G8CzmOAqIU7VYepbAcIxN+XhTj6hQDULaY7vOtHbH4q1NkYSXWUk198Onz3cMP1b/2x5avUS1Lx7NVFAsNXSHbHiVVYEraOx2PngEJ7thDk61up7uO4Bb0v0/EfJxtgUPkOhd+g6AvwPRGTbdO6qza1RINa6Vb8EHtmsE8JlGFsRGrTttBSUBL7dtvu0yt8PShn01dKWBVI8AK7lmz2+ZvitZlj8Y+n0cBTw/iHxmkmpen2DoMQdXvnm6RxQPbmm4a4nohxDB7WfPizCfgKwuzgoIJYe3adc8/nce9n9EWTROlAc/qHVS1a4CtkZ/JVjvsQcK8GCes+fzsHYj/vR8V5dc5xgpW14/uIyPqdXkhpiBpaQTu9UFmkeD5Xu35FVMItKk+yE+YXF164/mTah0Aq5tuvPaL/FldOBTbhUL6v4mwrSes5aBsJ5I6QQlCoO6Bm2tVgAHhIPMYJorv7jGY6nhZRyQHuOFq67tnjI6V1rivzO7Poh3HkftE0mEm9cGaC8dAXnq80SU+yjoDS3zw7YXYSvwZ2ubhvvHHAoHuqkxTOUU4DKaKwF15Jzujlch2GCFDCJFvlCR9Erq5nmnlgEG9xi58fpWEdzhJMud6763WebecSggNVSVXqrALCihWwme0VysgmnptymWIQPfPpjUrLAaRl3to4b0MUFvyo4NP6dKh/+A56TwHNqjxeDBg0XO2hIrIGh2DIrzMRvzt1rNKMbgx79Blv5qKOysyhttXawvyZPQKnxitoGPGn+qPGEbr/0sG4pbtZHNztHWwfgGBwSbblahAOGjMMZaCr7P1/0dGXSQWh3quJvMvPwzwG58TUqnOgnm/R3lhNfmr3JMBglpAqSCGgewGOB54DmejZwf6+A8oh+0Th/tAtyIEOldJshO37rwtgdQkXub7ulmIsHx1B+k/NuAE1NW7CKmnb111bMJeC8JEGy0WHSKrFEE282pP5wHprgvGWC5Hob2W5JmBMTrw0qgxyZ2Nv7411fn2O23QGyffW+JwhSbkFAJfpQPVCs9DRvokLDEIsrngQ24z7OKbt6u+4M2GtTXH4Gs0xvq/fRLClV9n+cNvaZ7b1050BTCSVi7yHYJ3AW2HMew8sOBtL+E7HCmxkgBMwrAZv3YuiJfWditNEcGpIeI0eEr70aslgJfigLse2xu/LhC0OZJEoCnK/UkZ3hFZqpJzaHObw5+B6VQSSObovFIyTY41KBDZx1ZjtYHvNjCO8Di78DlLD4qZOlbufL9pt2uIMWLz2cq3gk/hU0hJEOjsoMcico4n92m3jR9AnGvG7xDRet27uc1+KywscN0RbKQ0De1lNSDMMTmzIG2trA2dIRa6Zka/ZQ7OYW1VurNG6Fj5IZkIk3GjdZ2M1YBfa32484G3margTy2t7gNQAnV4ZBjQoc7mJSqu6+bsQSDELR7TOUU0ZBrqX98EW30mZ6T2uJihSBYfFz7Qbamp85RXE1V4N526k4ZolgC3ANrjzZBr5ABekAwCWt8OJw4zjWfv+jOK13YvswegNTHsyn+tiKu0E0E1i0C72maFOAgMBQQ7PRxL8jRidw3/D+pOLhSMueQ5l/NP34EeatHjBxkseka9MQ+vICwkzg8VJKgDbTrtj/IYJhcstR5EgdpN9tvcVoEjmIUnXzEE0DQWwzfrW5v0bCCww0eufeG8l9UIdJamZhtyu1APxXiYtb47u00QrcdP9Z2YLLFBcxTFLWKuZcCCjTbGDtSmKhLukigfP5LEE9zN5akcwqGJvB/ZndemSZ+6TPn83hGKmIV2NeOaUjmziH5NGNhVpGqf6SU3ghzA4xtD82iuQKiJ+009udQ6eH3icopIahWwmVVY71DBbQgKwnKyWETix5KqGapizIvhx3kBxWz68rY0nlfKKZBKnJY3Ia+CyRBptiRCCEOrE8eLhePH6xNwYsZ/gb1+XOFBFiU+ALx7tl7T5GfzPPUW4p3T8vpr0wNxP/8jyIGyT1cTrV8yD0uE0w1/O3Jndp9htfjj7ipv/Kdyj4SgvodMdc5zv6nytlKaIPHm86agxRjEmi7zH62p9+J0QqgKSOQb/oCFKAlagM0Nj7HEcDfDsHcV3Y5lA4Va8I91cx1iZXNOfxAs3Ls9i3eXlpVTICci4j0fZtXk9TQtmSYzMpTsiPepnKfY9Wd99I7hgzq7EbHUrQwePcy2+TIpB1qzoiToBbgqFBtuSb0nSvsxmQOK67rz1GLNXZoWcJQamsvjKxP2eG+j6oVdAPZixce+m4D4GBEZQT+Tc6erb4tRN06pJ5qpSiKC7BV8BMNZ6Aw9DVqgd5iKlOIpXIzATKyQMJo5P8qNSzhSxyojU15H05J+/14Ls4G2mcNqEf/jq91huLp0k12lykp2j2CBdGOIUOd2LllRS9TRTDvg4lR/0G/hXPVlDzVZltwBVs0sDqel29NpH+wRA7XuyVPYrIvkHr9RXlKmwN9aFBdvvJbxqFBbisWLjZDPaMBuwoMsSH2EJMANnC3dCxZZ14UCoV0Ay892gJsakWhOym8jDRbAJYKLvgUukY5nDsYp3NCcZzeg239r9JxTCSeg2JwfPBQ03y5MDp7dUN7yNv1/H2z+GcmL48+jJJfGmRmXpC/TKwGa5QrFI7vVkfPIIdt4RjT+1/CXZ7PUF1RxFl1H2D/bPbZwSfTifxTRr87mBZhZ4r/DZpCNfs9hwwrj30QviyUmQJUD0VIPtPltpRvHsE6LOJz4DTPSQyMTlTZ2Sr5SEmWXwnI3juxGWC5UrNQ1r5NOzukjSYESotiR4+wf0ix7BQMb537ZC1apvEQ/0F4hvqcCvrbNm1z4B2jp/OaPwDJb0xU/QzTcX54NVhCRWG4MOAf1rWdlyd0umBCkLg78eRHdq2W7MHUFQ1IwODD6uCpUPp0HZczNYg8CHNJUudlBXqBXnr8mkuZDUGEO4dycDsBV+6+lLVqLtMK8nermRPpZGDQ1tNOnv2c1N7som18ubHrUcFE+qziu0+uWKo7YUAhbBnzZ/4AGybr5mbj8Tsrm28661WYg8/H/YXIQOrIn5+7Htph+lyi39ClpoAkLF2wwBsjUbRnx8eff8DSwsPVqKeIddcvG3oQt/pukzWC6+PtLiL3CD+ZvFSz82WxQUeUoZ1Vg/3tG91erdclSZIZox1VTfp7Obfew4plfdXQ/EfDxVmNARzS6zALaKY28ww3pftv9Bx2AOVv0oCSJ8U0ER/dDPVWW3IseCJxQtwqZ6u59s9vcE8+TQ6xRARjk5n55b1kwG5jE0KLb6hL2bOABNQrzznlGoOtcoLWcL0B3QjFYs4+47Emt1KYs4TrZqcvxDMyn5xWl24uxwaIw2WOg9KN9TdOznfmvoISr/OBsWM2CXzCJWKXeY8q1sYBLEo4SSUd86mArsJNr0jWm/f/EKB2KC0QE7y6uaHBAS+OXstgoo6+yLmt8qz7nWavSYlj//r8FzWFzrdYBNNIZWM7kpi8xwd/Sy7OypfdVvpQ7hd4aQCxqv2s5iKdmN3bfrId1ntZisanY9G0e9+POfCTZbjA88DGBRUBJ6CR1bAZbKB6ltdVuXkNLCxHWyF/V73J2Q6ZMNXGcmEcjbdhH0E6tCjGd7Ol0Le9xvpjUWKn/8nl7iHpKbAbODRCutObP+9jI05KbfaS2KNxI1V8epRbYcCUKvkAzZcGRBN2NEYMIOSrc8ig1TfMBLHxA44c8VQ94TNcvdHNLBPHEyKj3GXxC5aLfBpGfoC2A/8LzyLd/2JGOL1B3CT4L/6Mqe7pk1RPlWOjmP138H6qJA7KnEK0j8KnMF9exAk0nNNc7hEAbGBlWDUsZHWufySDi1zvEXFDyIb2TXzlyl8NdB/rYo08UjXXqOLcHG2M9sBTeoG4/1uf0NA6sV+x5BBIF9Z24KgJZABtSQouz/Llf6gmZ5r9jhPrVxBEMjRv3WlNtLe7adUp5w1Dbu7jaXcW9unJcCgehPQ9t8rzNSK3k2dK4M/XLos3M2liM0AlI66bQ1wNV6CG6OUQAnjkiFk0vHB7FELFtho3MTcPAjoVinBtgrpVJg5BCe/g+2qslRLjNxAEwJDuW5oPNBy5qcAeKBeTj1WyRrX1UQ1TnfUg5XZp0S1KcXcHk01denRkd8Zmcp9Cszo1YIb6mSU/udHbGgi5Zp+P+asvyKq31vTnQf1QgZVI4zO8KUM8KhEk29TWIaG9ovB55oePfuWiQOIztxb8Pn3p0AqKu5AYgs56rYvl0X91sMJCHQDi2XAEuzmxBFSOG5J204QVz+NfWou6Gz/pBk/ugPptv/ECtbjpymsc8qk6MPiw7svJz09IPy6xF/LgtCIawPwhGWZMdeS71zWYENHNk8Tztx59OmyYRQNXsVlrqU9nfNC6xKEh7A7VMr7Hm19NhwNAFa/6yJCvgfrIpFSDsaLCbzC9zvHEy1Ttc4jUhQ96ETm5TH3FPSHLYo4/vVHMS0Xaca3FKTYv6mOBhOsnEqbbuGQGxukvs6N77Lt6GQlXLvQtLVnfrDlGE4Z0oYiENQu7XTDth6gk65LEcjVhXzRuL5iS26KNK4B4D9U2j8mVJFNDjoWY01NLF1yVHK8YQcr31kOdM5chh+EWZHngViS5Rp01ESpozAzzfX3drVF4gyEBk4crehFNPTA0r4tHiwfbQrcxeal3F2pwPsrlj5fkD1IptYGVU2jRJq/64ubF5yJVX9++3FsWYVgl9JSRyQx6h8CCL7RKKtyEmqyCDfH5ub6evEgrnvxgYg/RR9DAL8yl99wDQCAhICXQFAjwT9hKs1md9Zp7h9rmx+l8PO7nuZffOMhohePTB63Yl15C9OKBqr5GqD0JVUAyopsGdGIdh766IC6n5gm0o9hFbWqZwhvJp+3sNhFKw+uw9Of6XiaaNlxImGHSBwKVfxakC/e213u32qBU6gp11Y2UyJIgZLyFMAQ86iPmLF8jejf4N0k4gSmKdb80CSh0iWx2OynuK0E49ItrGQ27DPP1kA8xQDo6GqfG2D62G35DhCANhNdvgkYPG7stDQfp8wHXHGQ5LgEqrMZAstzs6pXAqs1izdQpj/bY6zv98DB6MGKvsuAOIDNF9TtAHjE6GcKqIWVIuFf0T9yM5Ws4QSnJEw2hQ/IrrWNAFcYZP+qmByggaRMNVJSxia0l3e3KXJoI0e8QOPpG1SMh/aG/eXmhAP2P+/L70qYZienP0Kft9Fd6aboP8LwLUOuFnz3ofzhVJSudqL1o5FBq0ZInA8xubQrCoRzzezAAqK7M2JpBe91zUYEJYngKYAADahcpyU7jzw17mzNIoSODYJ5rY1bAMcKPsg0haaMztpoIrmdJuvlMEh+N3H9lUtt8kBo0br7nTyZLWHJEHOEtO6v8DXergDpPNT866wbRHXCM5hkH2jZZ4vQOs+l1ixGGZRfqHBerJKMmQDAFXW+84ynx4CVmz+QNIt6a5JLkwXecagF0SPi58BUVdYx5R9/Av+MlwMHaLh+mpxSyKfb4eMdVoep8DhAVyTUwRLjLNB3m7gkO0Gj7lHHp11gW6Tr8C/lLR1S9bhZvvrSpkRGo4iCgiBXCGcyed79O2WARx8ReUnm8TTfZJStY6fGtKydO2rLMQdMuBzHU4RgYpQiEzQlPoVYqGKg7xT5pdyUkFAVGa/joiay2GCRU+KfJncX7MU50uzUFhx2177ZfJauMfyZPV11HpUPHyCea8eFSUYkVCTxEPmDQ9BkPJL6Wma2vRXADUM/7bN+Z/iaZOjO1XVekfxi0li7EyCbcqwU1pLKOnmT5h84CL802u/sgxcyC3L7gQ7AYQxYSE/dryCWGO7MmY9YhW4eSTr1ODA7ImEePgqjhDP+ufQo6djW8prdnQVqYSR0fG/Y/X/VpwBaJFZE3CgnDdKscEL3E9EclkzeYt2dMHqJxE6zaaKkHpPcUotNijEJzIEIw3Pdx+CyKt36gyhfCTCka2J+vsNogu93KhvVUCQphRVY/c7Za5sxzcaw+9vQzoE/3FbJJnwgkT8d/I2CP5GDBtUakjTdnGv+8dc143OeiAEb7cShqnK0ngz/YbKVUCgH7IS7yIMlZt2k08rB+W5sLesWO30nMlLuj2eF837W2Zn4Yybl/Qxg/X3BYQ+mEHdPrvoI258RnKyXJUm+FRpgrxJXDESKq1TPex1gcuxIUv0EzReSZPwVswpKCKL1FzQYYmMdqVTSQXIr14fkt+LLbZD6B3K7apA8tqQXGo7o30tdA/7K/yGCP/Wigeos39tvrDJ0yZmKVuBww+t9hIlAKyr9DdTYeViaNOv7zvQof+utHFFW9Ygrp3XAIpdHJfz1XAL3601Ch3wpgDbo14HlyVl0TLkNQj1/U3oGjt6MMjpxaQlJNsOJMmjzNl7QRJCxMibZGAMg2WimTWH89ZGxpfgNPn5Tb+a/djfyWMWvYcEAY2bs2vnCzyKT3D8Xa3pyRMf60mGTKlBj9UppdGAf0MjUM3HcBot3E1yj7bOZPj2mNtJ6VO9Yg5YX9seq/md2nAJ2QsSA7sGrO/7V/nmFGIqYpsCMIw7G0eMog/uuF+GFd1GbuJK/pC8FIvBdXUUi7Xxq8sjlRjDrhS5APAEDfglJLoel6LS+5a7Gel3xnMdTxEK7O+xNixnMtKv/PL6n2kf2ZD8wK6Pv4QC7Sm0v/R55Xsv9a6w1LwGXW0ysLFw/3trc9PSerf08TrW4N7o50mwwUKl2YQ9My+4PALt10BuL8aYGigYwepdohqjX2ijWIjVO2EiI9zD7Hr3zeQA32MHa5G8Wd/cOTsbZUbBPFdMf2zMNpwi37WYT/IOkz1sBfgndPdnbJt+o6RWxPyrvoOCzF2IqOoHubqQ5Gudw5u3fwL4kTd+ZNFhl1TXhhmHo/JOEOO2T6UBRTiEODHpG/jCiSJRwu/kA6NOZ9w8TTjg/lwgv1wqLN4V7M/dMT1gRZuqURq2YlKuIjIHPtY067mdsxUL6in+qe9sf6/75X8RzUsx/+zMfwyovQqHabbwTbl7hp/F3wJBjfny2zsUUMGQDELnI/Szmn1UTu/g/NceM9X6IQ1CNK0bmj7uerx1mSUcLgY7FhkQzUqRKYfj9JB8FZO5Dwn4C3z2h738KnV96rbziTDpm3rkfblrSu/RpDha3y3sHI68Y1MDoUZzIC3qfXQyKz4cO70ufTnMnfxc+b06nifHK/sw33s/e1p8aW26n64sIYym3Iqk4b7TtKhyGKOka6sCXJAgh41x4sW0re6+BIIcUy2hX4rv/dOMEgBV5G7DvZBSbW9Zal3xZB72eCp77GveyH8/QtWZn/ssSo4Rx5yCPypjZXL0CiisWSFtOdPNXtUh+oVaBxJrFxkZ4KAdQmy4OHJlfoQQTpNSk2bdFlSAW84K0q+kLO64uVb6kO+aE3+eRetaZIu43OKGd6gmcbX2KXyE+sJ6SFQGNDvbYvOzMP/FFptuEgdVd3C/teWijQ6OBoKzoFCI52rrCrf76Ky/gEP7nWpJRclRkC8iKYarZYp71Z+yjj6dwJU/AK4ewlmVYXcUebVqqMvueXKA4ldB/e3S36hK30N1/Gisms18+goOrD0C6Is907e+RNB1UxK5sVDehPDWtTn4aweYOT4Q0nCFjZ5fVBAkfMeflJZJpMDh0U9GNny32rJAPqXht1FONSj3ye3Bg37zAuy9L2gpdFL92V4HviIO3tMKpxJ8XSCDT9qM/SAhV347bL0X5i+4pYQV9Ygz4lAL9SMLyMF7XRwv6to6aQ3GQEkOrAzRlcWWrkdMBPQvTz1e32MIaI5tPVSjXZw1bDJPLq3lusyB4y3u9nvKo13nfL+G7uaE+xarrWEnhWYqNJu2c9c3jcaqHp+rhcvyv0fo+h5tHmHkpEySNS7VKJLM3NIkXoVc8MV5AddBmaUa0OXwVjPKIs4124Dvdd/xMwv63AQG7TwsC0KX6C773mmE3coW7AITErGYXZVkbeSKW5kDwGccuHjeooKltfoaq7Txu40ht7ynuAI2S+eiSTwQr8UteC4ussOZdlsLSyXecrBNrAuBOMKthtLxvk7DfqA9j26YM+7xpmYUiMy7rijtQV1JW8pxUz1wnboqlBgy7WPcCPtT6yVk/Ts5rSQ8Z635lL6h1iACx4n4E6l8b1bD3flTzvMO0paXO6pwTQ138qjSN8Vr6sA6oaU25SJHBvBD1YOFcCmE3ZvSbv6hVGozSxPH/9Mc22tOA+m4cs7UabTKVDZCncCNtQ952+dIXFTK7WbfVWEhkYGYKaVk2BwUGxwgi2LvmQuUs++/OihdPoqesMUeMihjcYUL23uoK5/rtMEdutXgMgAw3F0OgldoUQGa9QOS9V4wPiOwQiSl+RenGWXyZphCEYsB/d28fzJT6xXGalY09UhnJDwLjtDguDqZGOgSqW5CSr9b5SV5HMhEwcPfrWSPUTenAAlhOkOUIz4xJktLKUi3VkuFBz2JdtHVSfz2kIcFaVa6032FigYRrRZlEoSqeGKPbu9jnVTXuQMD+4prz/vFstOyI5SiFRV7qPyaA/Ew0toupGi0dglPbmcZivcoX4STGJi2DPdNihzZIusn/5P/VHqx00sA4+YFDQvNbCCYkxuDNpv+y2RhgPx/Ys8QyPke/OGgyg2WLuJjXY2Lsrj0887EbR+IcWatz5WwZVMWYneCHMrZfSaRxJbGXjQhBnADd2N7+lalam8gSg5IPiRsJ6DVxv63rmFs7vniSKJ4dh/0JNECVq0BcfS9ysRuy9WZNXvqFLzk7Ilbbp7s/A0UfocGgPPA9Abtk1NUrbN0i5l8n3tJTafAlhCVIddR993jS+bcVAVgFp4OfE8sSij1wR11yg4TCOJvEfecphAqb5inWtiNr9SWqECSVNIMfgH9UMAQx6v+sWPcVBgDPd8vvsE3IG4T94uI4w+duQmpne4MeCcIZWv/ATmVzXfLxo0QsfT+AB/U8MkNiknFqNVCJ8a4tP+TTbjruZ8/lTz2ks1xpm/+bWp2/gfStqRLkGmbLPsMuTN7luhpPgH3zPL5id/lmO1jWEweG7f671VgRs0/DoDcIbfJtPO2JjNEoyycUAperdz3PjV7o1LEsIpf3uJ5MkegLwD9d4AymmgQgu+xl2gCXYXRTzCKQYpXqcPLWrQ672Btth1f+LPYNcxGV0O/5ipuoRm5Ysk/eh8z5zNUabH7lKzfUPnwu+efb1PClQkUWYGZEPLOD6jnTaZPEbqIn+zoug5xUNMOM21m0fEdZeneNUVJr+XzDM9IAPyCGNfj/s7nw/PUawzVsjCRohwCjMQGb7j7YTjkUDIRUBMyON7vTLx5aKueS16h85Gv9XeFAQAZKcN4uAFYGXZRrrWODXW8XZlOuXyx+owWPT0b/B2dtyWbRRT3etZcFsIbAWay01+c7/1aJgtaXcyBOgtPK3E/u72W/IiS/yfrXaokVhj6O2ipnlteP1iGrugVE8sgE7qAl/DLr0l0ccoBP08xR4BY3NiD8wratfZKg0WX9iAl+qO2p+got1m5RTc9DeNvc9HV80oBPtEAIzHtTpf+USHik0ZXzw+WzChoHWl3xhSIFK0oO+cPzeFNjWj4z/li//HWNx6OSOgaTCl5FEQcHKj+v0aMIxmAOYKN2hQGwMdpb9y49jv3DCa0A3AyP7IQaA/ipVVuRasm59/sgNqh+AKKLuYqw5zJ3AGvE5PGpoXYI7QfrwBdw/yuZCpbyFbh+eb1jKUXDFLxZ/vb7wQSgyX4wdK4rJr64goJ/3BzgJNYm7NAe2IZn0OAUS1CJxo9yyC1SNOcKoKUmK5oVQok8VYFGp7ZQ5S+FuLQFwUYlZgLw/f+KJuXzbi3Pu5CGzdNFUcgN4mgO72tXEbkDzsT+UXiq9kj6XU6kTAwb84un96BExeBqEnxNWznxUVT6atFgluRKTi5EKpEC9Gidm9aLuE1fR1AcASR8XjTkR+zRuRJmVVTNOQ98PF6dVcb26KoV2gv5oHETblZt4mCXS1XeuXuhLw3McrwdsjnmhWp0Rp+Y3pSGbK0xit4Mbb6mrg15meUMFb7glgey7zKN6xubxjojUrl6MfSHmlr51KDSI9fqOQvdm8CtqXuLQcYjqtY0l+4tq+RFo6b8pTxGUXhvYQanGgKKdqVBSbv/E/bSTH9dlHV/hLUkiYTf/25b0Jj8c7Pysub20F+2hRpAAdtnv0NNzrxlP9yr5ApQH0Rsmv9NWaJjR+e0ntVkR10/ifgIn4prIEOzPofbOQu2WQO1eb+Z2VK31BjVSYRjWfZ1D6Xc/EBcW5bLYQxnqIcU0aOOOeYWUKoPkyVYfsiOWM/EYCJ5/o2+RwMXxdwON7n/TDoGap24u7rl1DtVDMbUYpcZBMcEDhKzkZHJY0z4ib5sZb8AiqjIFDotRI8gVYcBM0FBpzYvn7Y0eyndE7L/fOLl/XvrgSp6nV2xz8vwSpeKSlW58Yo6hwSvf4h5+KtF5JMaBUR2BOtiB0tPJq6C8QcJxbqHcWLV8jivBzasAoyhNNIWNSSVvnTzh0XxQTisXkkyfsTNwZ9eSP+U1Ar71nwKiPWWKntsJFwm4Lv8UG2q5jczGsFnkrPNfshrz2Ho4/OYh1TNigI3k8WZe7jz6nPvsWpnX5NPXMmCXE7HpvA4afyu1Ci+WibSI/f2WOpNm9sJgzb2WDUbo5+yZF6r6QFFo7Fu+Yc4lMiYYkH6V98tve03WcfIcPBplTA0vgnEyY0CD0Qb7N0YK7OkJLCo1qCPlCLIzCAIkdk27IZuWe4jRxYz46Tv9XbOIbG31+SQvDHSvbulUmnkyKRGdQorOrDBmpZjx0gWbNO3FZEiEekVgxAceJzrYVmOt4/pUI0s9w9ce3kz7fxD5MO8Y5Cf+E3Hv7Aqa/0zts4WxoTEsRrfY33Qcl6cNkgz9iD8C9GUtNCVevvGYPdzVHYXGXTuHVVBPBMkaHYuWh4HIUsk0hYFQNK5MnfZGNRbfSsPmNCHIcx/P34usswIsIKHJKseuX8dYDy/FlvFG6dQHtGR/Ql6EXtlswT/GQC6AiOZF0GJZAhAkdXhrJG6c+gtpDEajdy4iTUKWZ/2UCpmxnObrmN45bQy4HaYybAkNrMO3modhelJlt7iAOketQI3vgGJZbTgMj842IIQKYneql/FtgoClC7FtWeMi61KGnayUtebN1LJLbcEcJ/uihM5ApyuEKX+eG8LbcEkImobOpLc3jmX37Y5kTB9u0Z5Z/MS4ITztmPpaT3Ow7ITQDnpKbXmDd6ar39cWYz2gFaaenoMPNj+fDYB7E4cmnQOrvI/IQ2WQURWSQfSibDM5iuaeJK+d7vVlz2mO6akcPPyRGO4u9ILMSfRK4T9itCnQ3OFIk8Ap1Gx0PZZh1zuc46JGXxSd4a+FZ+uMcUquLSaFgSduUWinyHsiVetQC5nRxAj24wefUY1AuNQZqdGs70zvh2jwhLR54aDjORSg42TOiAfAzwjAvMJRyFY8zOOmHqUXFx8r6MWcixy9T+SweXW4wu76hIzMntPfGsNnRPfKICc6vzzoUjqNFY/w3jveaeBEY67t283AL33u3DPTB99hCfWn7o031Vj/bSN5RW2r3hUI7nG8+tWUZJHE/bCt1PDUPjDWvIs5EVG4liRUY4N7v1rEm2rbLt+3TTSMuMrmY/WpAZfyqIuCw7rd3uAhdU2FGfbSz+pGKKoyziNsVLcPP8E8MeIDvHSDgWXXAhyzf3Di9g2kaRmwYOqOIXef9bFHzbKurr+X+F6D4tj16oMVc0PhIR1TkODURGqCMLcPSmDUdOcjkRJRBBiXdx8oHuLjPZZUtg+jSU4yN/4jSduHRC9ob9d4mLgqNCBUOjdmeSTeajP5zXlpsa1gJ/JdkUSlxnDZFiIJ1+ZyUEEu5JJIn/TFqxLVQPjrgJgMKx+y6YFGS43MkXsTy9QxhSpBzBtSVHyJjcN4gMQ8957tIrsS0eXonFAhxgRlHVYWo0yS0JYAYri6aYWXB+t49EOFAamLxERN6c1pCN+tXX8hjDDbx/s0O/hI7+q20B5kdMqZLb2w9/8KeU5xrpxfs8gxIk7vh9SUzgxKb6dYf4SGMA3Ar5UXiZi7D35VeYdK1AeIweWiSRQBI4NyBjnn8LXX7L5orxF3Gy1inHPQxgqGOarCokaCw4yKx+y48IDMM0TfFh0WNIqPEp6YhcPLdsNXXD/jujiYWFqPx4Gn3k1uStapgxnPNgnAwG7F6uuc3YfwrGU+P/DuHZUTLMagA5MrzcJ6sbMahEXs1vzIP1lt7kbTRgFYX3F/2tvo0odiWaAsq0PI5uF/bQ3zD1HE79gTuv0s00nmWzVPmCg5rGtIXwVgiiFd+hgXQ3LnPO0XuYN83mVkDCuD89r9iGPyDAGDaFwB3ixWHpHxVqf7J+wK22k/MQlrXzH/jMdMJQgabAG7G50snkbsbMHoA6eSS4+8EhRbDOC3C2rFA3bIKUEjwJW8oXDq3Sq/iONTT6TJ+j0jZ2bKAQvBHjEuDM50l9SWujI4Ht1r+I9JdnsjWON7y51cXFj1aJqacX+GZoOy0EEL3npdBpZmdPXIGnkdecLcE7+wPLdfAsPtnrG0CKBQumYQqG3MZzGGmQi5XErRGr5SiBG091aYqK9hnrssI2NZ+eVBwL5yIiNh6M8N1Z41adFwAS/HahSISFlsdTKDhR/relHQWFqjJLFSSFH2V2krvMonYBqXQdZhAFmpIjPk2aB7863DKH+7e2oOrtkrEAi4arc0AzsgMjBoOEfS+b01cCsKYiAFZpWZ85Ymjt2B4xlF2mvDMUY0e/m2DbR1fgEwpz69Q69jufFPqkJ7t4YMa0YE7+uEn8BBlD2mmvHmeFDJX0N60FE/jom1LEyEAjumhXpTf3ZzbsR5IFmFSe/XlKu878HyCOcFEvVu4qWzSaWIFhbccsjtrEmukwYZ+HvpAvVz0yUtSKheV23PISUf75ocW1k81TGTK5nY8/k4nuraPujDQvATwgywjD9ZgDJkLAc/+fSuW58mByslo+nOpYrVVV3vyWYcqZtWISEHoxT3fRQTAfj73nckn1l7l81oFlZvN3h7vYnR4dWXI2WbZGLKDmPkkfTjRQaYJwQrMq1WUfclfu1I4Yao5i1FvNXm6kiXSlfHtNHoG/0A4ppT3Z/sE0x7cob+xigA3GkhKS4wFQ5Qxe0OlCexCOKaw7LbosPaqsXfXIRueSCX6FBDfCEBhRCoLIdWaVPoRJc0cE2xEMIXjZ4hKiGCMf1JkyEvPPtV9ztzC52pkqhzYYe/BoB9i4P78XyvIcDrCnhJZaixsXO9cf0a1jl8N0+eVkXLBcmq/x+YtavHW4lPE/oRNJnjJgr5z7hswhJ/tjgFsloxIoXqLhHTRcXzbDxb0YgJL0nYxlP7H8FJ5UPTWTEDQiUkMYlB/vKdFmtXMLjJN3MR1Q9/LY3Wo7RO1vM05lGFSP5/1BAvjwJDl2zmR92mZl53mD1nEYWLRRbK1sRp1yMgHy68a/kVPuNt+93P9g0eQ9LoNjjgfYCwnurpZOQaJkiSCNWHR1cAlfrNMQygIK5ztKaJJWGNSpfe803BVmupFbsfdjKqP4+suljk/HwePOxZ0m/mPoznDMOy3EerTYf1JyywEB0BMHLRCGvVmvGNEu+QJy4NmIXmKUNXDmBQvjoMCjPJ1Enpzbxd7xBS2byTQuDf0kWW+lAJ9VsLJn7SJHN9w/7z/9DACJNwuYPX/bUf7O16gUL3zi7KztQWmrO/PYuUog1+mtydggC0/1ba64VxD9YmIUny7GlRuuULcBm/Uj+9D+r8CBhpQCY39Mw1rUOHJJSovAidW+c9KiauCJ69w0t5sP5GT3zChv50ZAkshlAGNqvDVwjV6jlq6vFIvCMcOEV/ei1t4W10W8BLWMBNpYoXQ7dVkcL3cXllwfvxMKWrR5ajWOG5xjv1BlMXLilTls9nBHXTLDEBR9o1GGj/gc9sAYqovmWFX99Rfu5GKfW/gFskD2AMVok1j/7zeATFqJWslH5RD8sbjRYGMwPr2sB0AbzEIDtea3lhF3fIuNONwgy1FaCCTEPBGLFk1WAW2Fw6nQE27FQBq0DgrFXUXlPCrDfk97HgcyNpiNU2ke/ikOTrCmAOrRq82e5dfdkKM9ATb32Yw/R9TFbIch+lnSkB6cBWg9L1JxSUAVcRZPpCFN/nupqtAaRVLT1fKMRuDcUMKbl7rLKZf25OexvSc1dFjdjMOvFFjKSrwQjF+yd+d1OuR27G+F7tAAr2yNZN7J7HhiT/hHoG9hWclxYo6NihsYJhjDhOfo3sL495AdoHAN75ILKGj6bs4QGAnhKJyimyBxXC1a0/Xx9MazJZLn9bgLfVhafdBtNQDITU8pPxzwb5L8BkUxjbhoZkCca5Uosn1k8fJcxcmFVzGrg8INoo6V6FLcQO4qXKx6MDamfDDzwFa6rXRUDuwCrF3UmxEh0S41fA/uMIItZAvF5ZPJ7PGO7stG54DsVrolPfy9jexnE1HTE9uS6/hGKMsPZgE/262jCQqTPis7I16bfbeOJAVyDDSl+FtBJhYKHrv7H0Q2gKlYqSY/qXzQYtv+VZxS/KF1UtH4yieq3QzKZh089wG2IhZw4Pes6lQoRZGjJuGY+7zE9NYKmCwLcnm948TSQ0IGbZk7D2bveRZ8/qyyzUUcdOS9x6glYlbgCz7XJa619YKjLx0ka4ThcnO2xLK6+0DBUV/uvRBWracnRiwyN3UOi+7+Hp+Fkc9jkUY5j6J738mSbhL0Wbio1ff+/U29h2KXKmrhQA4HcJeu7G58OMtqHlojdb4hFljbfPZbV+N7XVQXMGevWDZqKCaOhP9mUrHwy3CYbm+4nxOHSliZaHts1P54tGS5eXJxof/BWdf5bFqnsVK5DQzeeFEsUhpvFWXQhNLUTRWDnkQmJz4slyjnZlQk1XZNi0RT4tdVjUkDnI7bVK/XEOR32v+bcdcc8XkNqWvxx+USCxaaUMmGAQrwgrVhPH5Zy8pEOoPl0h3t5U7rAIx9R2xJJHIRIO5qSO2KcHx7yAMb3AAAA==" alt="Zuhra AI 3D Robot" class="ai-hero-3d-img" draggable="false" /><div class="ai-hero-sheen"></div></div>
        </div>
      </div>

      <div class="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-cyan-500/15 border border-cyan-400/35 text-cyan-200 text-xs font-bold mb-2">
        <span class="ai-voice-bars"><span></span><span></span><span></span><span></span><span></span></span>
        <span id="aiBootBadge">ZUHRA AI · 2026</span>
      </div>
      <h2 id="aiBootTitle" class="text-xl sm:text-2xl font-extrabold tracking-tight text-white">
        Zuhra AI tizimi ishga tushmoqda
      </h2>
      <p id="aiBootSubtitle" class="text-xs sm:text-sm text-sky-200/90 mt-1.5 min-h-[20px]">
        Neyron tahlil moduli va 33 maktab bazasi ulanmoqda...
      </p>

      <div class="ai-boot-progress-track">
        <div id="aiBootProgressFill" class="ai-boot-progress-fill"></div>
      </div>
      <div class="flex flex-wrap items-center justify-center gap-2.5 mt-3">
        <button
          id="aiBootEnterBtn"
          type="button"
          class="px-5 py-2.5 rounded-xl bg-gradient-to-r from-cyan-400 to-blue-500 hover:from-cyan-300 hover:to-blue-400 text-slate-950 font-extrabold text-sm shadow-lg shadow-cyan-500/30 transition active:scale-95"
        >
          🔊 Platformaga kirish →
        </button>
        <button
          id="aiBootSoundToggle"
          type="button"
          class="px-3.5 py-2.5 rounded-xl bg-slate-800/80 hover:bg-slate-700 border border-cyan-400/40 text-cyan-200 font-bold text-xs transition"
          title="Ovozni yoqish / o'chirish"
        >
          🔊 Ovoz: Yoqilgan
        </button>
      </div>
    </div>
  </div>

  <!-- DOIMIY INTERAKTIV ZUHRA AI ROBOT YORDAMCHI -->
  



  <div id="aiRobotDock" data-no-auto-translate="1">
    <div id="aiRobotToast" class="hidden"></div>
    <div id="aiRobotBubble" class="hidden">
      <div class="flex items-center justify-between gap-2 mb-2">
        <div class="flex items-center gap-2">
          <span class="w-2.5 h-2.5 rounded-full bg-emerald-400 shadow-[0_0_8px_#34d399]"></span>
          <span class="text-xs font-extrabold text-cyan-300">Zuhra AI Robot</span>
          <span class="ai-voice-bars" style="height:12px;"><span></span><span></span><span></span></span>
        </div>
        <button id="aiBubbleCloseBtn" type="button" class="text-slate-400 hover:text-white text-sm font-bold leading-none px-1">✕</button>
      </div>
      <p id="aiRobotSpeech" class="text-xs text-slate-100 leading-relaxed min-h-[42px] max-h-[155px] overflow-y-auto mb-2.5 pr-1"></p>
      <div id="aiWorldEduPanel" class="hidden mb-2.5 rounded-xl bg-slate-800/90 border border-cyan-400/30 p-2.5 text-[11px]">
        <div id="aiWorldEduTabs" class="flex flex-wrap gap-1 mb-2"></div>
        <div id="aiWorldEduBody" class="space-y-1.5 text-slate-200 leading-snug"></div>
      </div>
      <div class="flex flex-wrap gap-1.5">
        <button id="aiBtnTip" type="button" class="px-2.5 py-1.5 rounded-lg bg-cyan-500/20 hover:bg-cyan-500/30 border border-cyan-400/30 text-cyan-200 text-[11px] font-bold transition">✨ Maslahat</button>
        <button id="aiBtnAbout" type="button" class="px-2.5 py-1.5 rounded-lg bg-sky-500/20 hover:bg-sky-500/30 border border-sky-400/30 text-sky-200 text-[11px] font-bold transition">🤖 Bot haqida</button>
        <button id="aiBtnWorld" type="button" class="px-2.5 py-1.5 rounded-lg bg-violet-500/20 hover:bg-violet-500/30 border border-violet-400/30 text-violet-200 text-[11px] font-bold transition">🌍 Dunyo ta'limi</button>
<button id="aiBtnReplay" type="button" class="px-2.5 py-1.5 rounded-lg bg-indigo-500/20 hover:bg-indigo-500/30 border border-indigo-400/30 text-indigo-200 text-[11px] font-bold transition">🎬 Intro</button>
        <button id="aiBtnConfetti" type="button" class="px-2.5 py-1.5 rounded-lg bg-amber-500/20 hover:bg-amber-500/30 border border-amber-400/30 text-amber-200 text-[11px] font-bold transition">🎉 Bayroq</button>
        <button id="aiBtnSpeak" type="button" class="px-2.5 py-1.5 rounded-lg bg-emerald-500/20 hover:bg-emerald-500/30 border border-emerald-400/30 text-emerald-200 text-[11px] font-bold transition">🗣 Gapir</button>
        <button id="aiBtnMute" type="button" class="px-2.5 py-1.5 rounded-lg bg-slate-700/70 hover:bg-slate-600 border border-slate-500/40 text-slate-200 text-[11px] font-bold transition">🔊</button>
      </div>
    </div>
    <button id="aiRobotFab" type="button" aria-label="Zuhra AI Assistant">
      <span class="ai-fab-ring"></span>
      <span class="ai-fab-badge"></span>
      <img src="data:image/webp;base64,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" alt="Zuhra AI" style="width:100%;height:100%;object-fit:cover;border-radius:9999px;pointer-events:none;" draggable="false" />
    </button>
  </div>


  <!-- YUQORI SARLAVHA PANELI -->
  <header class="bg-gradient-to-r from-blue-950 via-blue-900 to-indigo-900 text-white shadow-lg sticky top-0 z-30">
    <div class="max-w-6xl mx-auto px-4 sm:px-6 py-3.5 flex flex-wrap items-center justify-between gap-3">
      <div class="flex items-center gap-3">
        <div class="w-10 h-10 rounded-xl bg-amber-400 text-slate-950 font-black flex items-center justify-center text-lg shadow">
          K
        </div>
        <div>
          <h1 class="text-base sm:text-lg font-extrabold tracking-tight leading-snug">
            Karmana Tumani Ta'lim Sifati Platformasi
          </h1>
          <p class="text-[11px] sm:text-xs text-blue-200">
            33 maktab · Finlyandiya metodikasi · 2026 BBA/DTM va Attestatsiya tizimi
          </p>
        </div>
      </div>

      <div class="flex items-center gap-2 sm:gap-3">
        <span id="headerActiveSchoolBadge" class="hidden sm:inline-flex items-center px-3 py-1 rounded-full text-xs font-semibold bg-white/15 border border-white/20">
          1-maktab · Yangi baholash
        </span>
<select
          id="platformLangSelect"
          onchange="changePlatformLanguage(this.value)"
          aria-label="Language"
          class="px-2.5 py-1.5 rounded-xl bg-white/15 hover:bg-white/25 text-white border border-white/25 text-xs font-bold outline-none cursor-pointer">
          <option value="uz" class="text-slate-900">🇺🇿 O'zbekcha</option>
          <option value="en" class="text-slate-900">🇬🇧 English</option>
          <option value="de" class="text-slate-900">🇩🇪 Deutsch</option>
          <option value="fr" class="text-slate-900">🇫🇷 Français</option>
          <option value="ru" class="text-slate-900">🇷🇺 Русский</option>
          <option value="tr" class="text-slate-900">🇹🇷 Türkçe</option>
        </select>
        <button
          type="button"
          id="adminHeaderBtn"
          onclick="openAdminModal()"
          class="px-3.5 py-1.5 rounded-xl bg-amber-400 hover:bg-amber-300 text-slate-950 text-xs font-extrabold shadow transition cursor-pointer">
          Admin
        </button>
      </div>
    </div>
  </header>

  <!-- XABARNOMA (TOAST) -->
  <div id="toastBanner" class="hidden fixed top-20 right-4 z-50 max-w-sm bg-slate-900 text-white px-4 py-3 rounded-2xl shadow-2xl border border-slate-700 flex items-start gap-3 fade-in">
    <span class="text-amber-400 font-bold text-sm">!</span>
    <p id="toastMessage" class="text-xs sm:text-sm font-medium leading-snug flex-1"></p>
    <button type="button" onclick="hideToast()" class="text-slate-400 hover:text-white text-xs font-bold cursor-pointer">✕</button>
  </div>

  <!-- ASOSIY KONTENT -->
  <main class="max-w-6xl w-full mx-auto px-4 sm:px-6 pt-6 space-y-6 flex-1">

    <!-- ZUHRA AI MENTOR KARTASI -->
    <section aria-label="Zuhra AI Mentor" class="bg-gradient-to-r from-indigo-50 via-blue-50 to-sky-50 border border-blue-200/80 rounded-3xl p-5 sm:p-6 shadow-sm">
      <div class="flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div class="flex items-start gap-4">
          <div class="w-12 h-12 rounded-2xl bg-gradient-to-br from-blue-700 to-indigo-800 text-white font-black flex items-center justify-center text-base shrink-0 shadow">
            AI
          </div>
          <div class="space-y-1.5">
            <div class="flex flex-wrap items-center gap-2">
              <span class="text-sm font-extrabold text-blue-950">Zuhra AI · Finlyandiya Pedagogik Mentori</span>
              <span id="zuhraXpBadge" class="px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-amber-100 text-amber-900 border border-amber-300">
                120 XP · 3 kunlik seriya
              </span>
              <span id="zuhraProfileBadge" class="px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-blue-100 text-blue-900 border border-blue-200">
                O'quvchi · 11-sinf (17 yosh) · BBA/DTM (30 savol · 50.0 ball)
              </span>
            </div>
            <p id="zuhraMentorText" class="text-xs sm:text-sm text-slate-700 leading-relaxed">
              Finlyandiya tajribasida baholash jazolash emas, balki o'quvchi tafakkurini rivojlantirish vositasidir. Har bir diagramma savol shartidagi sonlar asosida chiziladi.
            </p>
          </div>
        </div>

        <button
          type="button"
          onclick="cycleZuhraTip()"
          class="self-start md:self-center px-4 py-2 rounded-xl bg-white hover:bg-blue-50 text-blue-900 border border-blue-200 text-xs font-extrabold shadow-sm transition shrink-0 cursor-pointer">
          Yangi maslahat (+10 XP)
        </button>
      </div>
    </section>

    <!-- ASOSIY BO'LIMLAR KARTALARI -->
    <section id="mainSectionCardsGrid" aria-label="Asosiy bo'limlar" class="grid grid-cols-1 md:grid-cols-3 gap-4 sm:gap-5">
      <button
        type="button"
        onclick="openAnimatedModule('ranking', this)"
        class="group text-left bg-gradient-to-br from-blue-50 via-white to-sky-50 hover:from-blue-100/70 hover:to-sky-100/70 border-2 border-blue-300 hover:border-blue-600 rounded-3xl p-5 sm:p-6 shadow-sm hover:shadow-md transition flex flex-col justify-between gap-4 cursor-pointer">
        <div class="space-y-2">
          <span class="inline-block px-3 py-1 rounded-full text-[11px] font-extrabold bg-blue-600 text-white shadow-xs">
            KO'K · 100.0 BALL · VILOYAT & MAKTAB
          </span>
          <h2 class="text-base sm:text-lg font-black text-blue-950 group-hover:text-blue-800">
            Maktablar reytingi va statistika
          </h2>
          <p class="text-xs sm:text-sm text-slate-600 leading-relaxed">
            26 ta yangi baholash maktabining 1-chorak CHSB, fanlar kesimidagi reytingi, Yashil/Sariq/Qizil tasnifi va Navoiy viloyati solishtirma jadvali.
          </p>
        </div>
        <span class="text-xs font-extrabold text-blue-700 group-hover:translate-x-0.5 transition">Reytingni ochish →</span>
      </button>

      <button
        type="button"
        onclick="openAnimatedModule('abituriyent', this)"
        class="group text-left bg-gradient-to-br from-amber-50 via-white to-yellow-50 hover:from-amber-100/75 hover:to-yellow-100/75 border-2 border-amber-300 hover:border-amber-500 rounded-3xl p-5 sm:p-6 shadow-sm hover:shadow-md transition flex flex-col justify-between gap-4 cursor-pointer">
        <div class="space-y-2">
          <span class="inline-block px-3 py-1 rounded-full text-[11px] font-extrabold bg-amber-400 text-slate-950 shadow-xs">
            SARIQ · 189.0 BALL · 90 SAVOL
          </span>
          <h2 class="text-base sm:text-lg font-black text-amber-950 group-hover:text-amber-800">
            Abituriyent Kartasi
          </h2>
          <p class="text-xs sm:text-sm text-slate-600 leading-relaxed">
            3 ta majburiy fan (33.0 ball) va 2 ta Tanlov fan (93.0 + 63.0 = 156.0 ball) bo'yicha 90 savollik sinov hamda AI OTM tahlili.
          </p>
        </div>
        <span class="text-xs font-extrabold text-amber-800 group-hover:translate-x-0.5 transition">Sinovni boshlash →</span>
      </button>

      <button
        type="button"
        onclick="openAnimatedModule('xorijiy', this)"
        class="group text-left bg-gradient-to-br from-purple-50 via-white to-fuchsia-50 hover:from-purple-100/75 hover:to-fuchsia-100/75 border-2 border-purple-300 hover:border-purple-600 rounded-3xl p-5 sm:p-6 shadow-sm hover:shadow-md transition flex flex-col justify-between gap-4 cursor-pointer">
        <div class="space-y-2">
          <span class="inline-block px-3 py-1 rounded-full text-[11px] font-extrabold bg-purple-600 text-white shadow-xs">
            BINAFSHA · 100.0 BALL · JAMOAVIY
          </span>
          <h2 class="text-base sm:text-lg font-black text-purple-950 group-hover:text-purple-800">
            Xorijiy Til Tanlovi va Laboratoriya
          </h2>
          <p class="text-xs sm:text-sm text-slate-600 leading-relaxed">
            5 a'zolik 1- va 2-jamoalar bellashuvi, 30 savollik ingliz tili testi hamda interaktiv lug'at va grammatika laboratoriyasi.
          </p>
        </div>
        <span class="text-xs font-extrabold text-purple-700 group-hover:translate-x-0.5 transition">Tanlovni ochish →</span>
      </button>
    </section>

    <!-- MODUL 1: ASOSIY 4 QADAMLIK ISH JARAYONI -->
    <section id="module-workflow" class="space-y-5 fade-in">
      <div class="bg-white rounded-3xl p-3 sm:p-4 border border-slate-200 shadow-sm">
        <div class="grid grid-cols-2 sm:grid-cols-4 gap-2">
          <button type="button" id="stepBtn-1" onclick="goToStep(1)" class="py-2 px-2 rounded-xl text-[11px] sm:text-xs font-extrabold text-center bg-blue-800 text-white transition cursor-pointer">
            1-QADAM · Bosh sahifa
          </button>
          <button type="button" id="stepBtn-2" onclick="goToStep(2)" class="py-2 px-2 rounded-xl text-[11px] sm:text-xs font-bold text-center bg-slate-100 text-slate-700 hover:bg-slate-200 transition cursor-pointer">
            2-QADAM · Maktab va rol
          </button>
          <button type="button" id="stepBtn-3" onclick="goToStep(3)" class="py-2 px-2 rounded-xl text-[11px] sm:text-xs font-bold text-center bg-slate-100 text-slate-700 hover:bg-slate-200 transition cursor-pointer">
            3-QADAM · Test sinovi
          </button>
          <button type="button" id="stepBtn-4" onclick="goToStep(4)" class="py-2 px-2 rounded-xl text-[11px] sm:text-xs font-bold text-center bg-slate-100 text-slate-700 hover:bg-slate-200 transition cursor-pointer">
            4-QADAM · Natija va tahlil
          </button>
        </div>
      </div>

      <!-- 1-QADAM: BOSH SAHIFA -->
      <div id="stepPanel-1" class="bg-white rounded-3xl p-6 sm:p-8 border border-slate-200 shadow-md space-y-6">
        <div class="space-y-2">
          <span class="inline-block px-3.5 py-1 rounded-full text-xs sm:text-sm font-bold bg-blue-50 text-blue-800 border border-blue-200">
            Karmana tumani · 33 ta umumta'lim maktabi · Viloyat reytingida 7-o'rin (76,1%) · 26 yangi baholash maktabi
          </span>
          <h2 class="text-xl sm:text-3xl font-black text-slate-900 leading-tight">
            Ta'lim sifatini baholash va metodik qo'llab-quvvatlash platformasi
          </h2>
          <p class="text-sm sm:text-base text-slate-600 max-w-3xl leading-relaxed">
            26 ta yangi baholashga o‘tgan maktabning 1-chorak markazlashgan CHSB va fanlar kesimidagi natijalari asosida maktablar <strong>Yashil (≥80.0%)</strong>, <strong>Sariq (70.0–79.9%)</strong> va <strong>Qizil (&lt;70.0%)</strong> toifalarga ajratilgan hamda Navoiy viloyati kesimida solishtirilgan.
          </p>
        </div>

        <div class="grid grid-cols-1 sm:grid-cols-3 gap-4">
          <div class="p-4 rounded-2xl bg-emerald-50/80 border border-emerald-200">
            <div class="text-xs font-extrabold text-emerald-800">YASHIL MAKTABLAR (≥ 80.0% · 10 ta)</div>
            <div class="text-xs sm:text-sm font-black text-emerald-950 mt-1 leading-snug">
              23 (85.2%), 21 (84.3%), 29 (83.5%), 24 (83.0%), 26 (82.8%), 9 (82.3%), 15 (81.4%), 5 (81.0%), 6 (80.7%), 4 (80.1%)
            </div>
          </div>
          <div class="p-4 rounded-2xl bg-amber-50/80 border border-amber-200">
            <div class="text-xs font-extrabold text-amber-800">SARIQ MAKTABLAR (70.0–79.9% · 10 ta)</div>
            <div class="text-xs sm:text-sm font-black text-amber-950 mt-1 leading-snug">
              3 (79.8%), 7 (79.5%), 1 (79.3%), 14 (76.7%), 10 (76.3%), 2 (75.6%), 27 (75.6%), 8 (74.5%), 22 (70.8%), 12 (70.8%)
            </div>
          </div>
          <div class="p-4 rounded-2xl bg-rose-50/80 border border-rose-200">
            <div class="text-xs font-extrabold text-rose-800">QIZIL MAKTABLAR (&lt; 70.0% · 6 ta)</div>
            <div class="text-xs sm:text-sm font-black text-rose-950 mt-1 leading-snug">
              32 (68.6%), 17 (67.8%), 30 (67.0%), 13 (66.3%), 33 (63.7%), 20 (61.5%)
            </div>
          </div>
        </div>

        <div class="flex flex-wrap items-center gap-3 pt-2">
          <button
            type="button"
            onclick="goToStep(2)"
            class="min-h-[48px] px-6 py-3 rounded-2xl bg-blue-800 hover:bg-blue-900 text-white text-sm font-extrabold shadow-md transition cursor-pointer">
            2-QADAM: Maktab va rolni tanlash →
          </button>
        </div>
      </div>

      <!-- 2-QADAM: MAKTAB VA ROL SOZLAMALARI -->
      <div id="stepPanel-2" class="hidden bg-white rounded-3xl p-6 sm:p-8 border border-slate-200 shadow-md space-y-6">
        <div class="flex flex-wrap items-center justify-between gap-3 pb-4 border-b border-slate-100">
          <div>
            <h2 class="text-lg sm:text-2xl font-black text-slate-900">2-QADAM · Maktab, rol va sozlamalar</h2>
            <p class="text-xs sm:text-sm text-slate-500">Har bir maktab, rol va foydalanuvchi uchun alohida ma'lumotlar saqlanadi.</p>
          </div>
          <span id="step2SchoolSystemBadge" class="px-3 py-1 rounded-full text-xs font-bold bg-blue-50 text-blue-800 border border-blue-200">
            Yangi baholashdagi maktab
          </span>
        </div>

        <div class="grid grid-cols-1 md:grid-cols-3 gap-4">
          <div class="space-y-1.5">
            <label for="wfSchoolSelect" class="block text-xs font-extrabold text-slate-700">Maktabni tanlang (1–33)</label>
            <select id="wfSchoolSelect" onchange="syncSchoolSelection()" class="w-full p-3 rounded-2xl border border-slate-300 bg-white text-sm font-bold text-slate-900"></select>
          </div>

          <div id="wfRoleFieldWrap" class="space-y-1.5">
            <label for="wfRoleSelect" class="block text-xs font-extrabold text-slate-700">Foydalanuvchi roli</label>
            <select id="wfRoleSelect" onchange="syncRoleSelection(true)" class="w-full p-3 rounded-2xl border border-slate-300 bg-white text-sm font-bold text-blue-900">
              <option value="O'quvchi">O'quvchi (BBA/DTM · 30 savol)</option>
              <option value="O'qituvchi">O'qituvchi (Attestatsiya · 40 savol)</option>
              <option value="Maktab rahbari">Maktab rahbari (Boshqaruv & Ta'lim sifati · 40 savol × 2.5 ball = 100 ball)</option>
            </select>
          </div>

          <div id="wfSubjectSelectWrap" class="space-y-1.5">
            <label for="wfSubjectSelect" class="block text-xs font-extrabold text-slate-700">Fan</label>
            <select id="wfSubjectSelect" onchange="onWfSubjectChange()" class="w-full p-3 rounded-2xl border border-slate-300 bg-white text-sm font-bold text-slate-900"></select>
          </div>

          <div id="wfLeaderNoSubjectInfo" class="hidden p-3.5 rounded-2xl bg-indigo-50 border border-indigo-200 flex flex-col justify-center">
            <div class="text-xs font-black text-indigo-950">Fan tanlanmaydi — Rahbarlik salohiyati testi</div>
            <div class="text-[11px] text-indigo-800 mt-0.5">
              Metodika, o'qituvchilar, o'quvchilar va ishchi-xodimlar bilan ishlash (40 savol × 2.5 ball = 100.0 ball)
            </div>
          </div>
        </div>

        <div class="grid grid-cols-1 md:grid-cols-3 gap-4">
          <div id="wfNameFieldWrap" class="space-y-1.5">
            <label for="wfNameInput" class="block text-xs font-extrabold text-slate-700">F.I.Sh (ixtiyoriy)</label>
            <input id="wfNameInput" type="text" oninput="onWfProfileFieldChange()" placeholder="Masalan: Azizbek Karimov" class="w-full p-3 rounded-2xl border border-slate-300 bg-white text-sm font-semibold" />
          </div>

          <div id="wfStudentFields" class="md:col-span-2 grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div class="space-y-1.5">
              <label for="wfGradeSelect" class="block text-xs font-extrabold text-slate-700">Sinf</label>
              <select id="wfGradeSelect" onchange="onWfProfileFieldChange()" class="w-full p-3 rounded-2xl border border-slate-300 bg-white text-sm font-semibold">
                <option value="7-sinf">7-sinf</option>
                <option value="8-sinf">8-sinf</option>
                <option value="9-sinf">9-sinf</option>
                <option value="10-sinf">10-sinf</option>
                <option value="11-sinf" selected>11-sinf</option>
              </select>
            </div>
            <div class="space-y-1.5">
              <label for="wfAgeInput" class="block text-xs font-extrabold text-slate-700">Yoshi</label>
              <input id="wfAgeInput" type="number" min="12" max="22" value="17" oninput="onWfProfileFieldChange()" class="w-full p-3 rounded-2xl border border-slate-300 bg-white text-sm font-semibold" />
            </div>
          </div>

          <div id="wfTeacherFields" class="hidden md:col-span-2 grid-cols-1 sm:grid-cols-2 gap-4">
            <div class="space-y-1.5">
              <label for="wfCategorySelect" class="block text-xs font-extrabold text-slate-700">Malaka toifasi / Lavozim</label>
              <select id="wfCategorySelect" onchange="onWfProfileFieldChange()" class="w-full p-3 rounded-2xl border border-slate-300 bg-white text-sm font-semibold">
                <option value="Mutaxassis">Mutaxassis</option>
                <option value="Ikkinchi toifa">Ikkinchi toifa</option>
                <option value="Birinchi toifa">Birinchi toifa</option>
                <option value="Oliy toifa" selected>Oliy toifa</option>
                <option value="Maktab direktori">Maktab direktori</option>
              </select>
            </div>
            <div class="space-y-1.5">
              <label for="wfExpInput" class="block text-xs font-extrabold text-slate-700">Pedagogik / rahbarlik staj (yil)</label>
              <input id="wfExpInput" type="number" min="0" max="50" value="9" oninput="onWfProfileFieldChange()" class="w-full p-3 rounded-2xl border border-slate-300 bg-white text-sm font-semibold" />
            </div>
          </div>
        </div>

        <div id="wfBotProfileBadge" class="hidden p-3.5 rounded-2xl bg-emerald-50 border border-emerald-200 text-xs sm:text-sm text-emerald-950 font-bold"></div>
        <div class="p-4 rounded-2xl bg-blue-50/70 border border-blue-200 text-xs sm:text-sm text-blue-950" id="wfModeSummary">
          Rejim: <strong>O'quvchi (BBA/DTM · 30 savol)</strong> · Oddiy, O'rta va Murakkab savollar = 50.0 ball
        </div>

        <div class="flex flex-wrap items-center justify-between gap-3 pt-2">
          <button type="button" onclick="goToStep(1)" class="px-4 py-2.5 rounded-2xl bg-slate-100 hover:bg-slate-200 text-slate-800 text-xs sm:text-sm font-bold cursor-pointer">
            ← 1-Qadamga qaytish
          </button>
          <button type="button" id="startDiagBtn" onclick="startDiagnosticTest()" class="min-h-[48px] px-6 py-3 rounded-2xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs sm:text-sm font-extrabold shadow-md cursor-pointer">
            30 savollik testni boshlash →
          </button>
        </div>
      </div>

      <!-- 3-QADAM: TEST SINOVI -->
      <div id="stepPanel-3" class="hidden space-y-5">
        <div class="bg-white rounded-3xl p-5 sm:p-6 border border-slate-200 shadow-sm flex flex-wrap items-center justify-between gap-4">
          <div class="space-y-1">
            <div class="flex flex-wrap items-center gap-2">
              <span id="diagSubjectTag" class="px-3 py-0.5 rounded-full text-xs font-extrabold bg-blue-900 text-white">Matematika</span>
              <span id="diagRoleTag" class="px-3 py-0.5 rounded-full text-xs font-bold bg-indigo-50 text-indigo-800 border border-indigo-200">O'quvchi</span>
              <span id="diagSchoolTag" class="px-3 py-0.5 rounded-full text-xs font-bold bg-slate-100 text-slate-700">1-maktab</span>
            </div>
            <h2 id="diagTitleHeading" class="text-lg sm:text-xl font-black text-slate-900">30 savollik test sinovi</h2>
          </div>

          <div class="flex items-center gap-2">
            <span id="diagTimerBadge" class="px-3 py-2 rounded-2xl bg-amber-50 border border-amber-200 text-amber-900 text-xs font-extrabold tabular-nums">
              ⏱ 00:00
            </span>
            <span id="diagProgressBadge" class="px-3.5 py-2 rounded-2xl bg-slate-100 text-slate-800 text-xs font-extrabold">
              Belgilandi: 0 / 30
            </span>
          </div>
        </div>

        <div id="diagQuestionsContainer" class="space-y-4"></div>

        <!-- FAQAT BARCHA SAVOLLAR BAJARILGACH CHIQADIGAN YAKUNLASH PANELI -->
        <div id="diagFinalSubmitBar" class="hidden bg-emerald-50 border-2 border-emerald-400 rounded-3xl p-5 flex flex-wrap items-center justify-between gap-3 shadow-md">
          <div class="text-xs sm:text-sm font-extrabold text-emerald-950">
            Barcha savollarga javob berildi! Testni yakunlab natijangizni ko'rishingiz mumkin.
          </div>
          <button type="button" onclick="finishDiagnosticTest()" class="min-h-[48px] px-6 py-3 rounded-2xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs sm:text-sm font-extrabold shadow cursor-pointer">
            Testni yakunlash
          </button>
        </div>
      </div>

      <!-- 4-QADAM: NATIJA VA TAHLIL -->
      <div id="stepPanel-4" class="hidden space-y-5">
        <div id="diagResultBox" class="bg-white rounded-3xl p-6 sm:p-8 border border-slate-200 shadow-md space-y-5">
          <p class="text-sm text-slate-600">Natija va individual rivojlanish rejasi test yakunlangach bu yerda ko'rinadi.</p>
        </div>
      </div>
    </section>

    <!-- MODUL 2: 33 MAKTAB REYTINGI, YASHIL/SARIQ/QIZIL TASNIF, FANLAR REYTINGI VA VILOYAT SOLISHTIRMA JADVALI -->
    <section id="module-ranking" class="hidden space-y-5">
      <div class="bg-white rounded-3xl p-6 sm:p-8 border-2 border-blue-300 shadow-md space-y-5">
        <div class="flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div class="space-y-1.5">
            <div class="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onclick="returnToMainSection()"
                class="px-3.5 py-1.5 rounded-xl bg-blue-50 hover:bg-blue-100 text-blue-950 border border-blue-200 text-xs font-extrabold transition cursor-pointer">
                ← Asosiy bo'limga qaytish
              </button>
              <span class="inline-block px-3.5 py-1 rounded-full text-xs sm:text-sm font-bold bg-blue-600 text-white">
                1-CHORAK CHSB · 26 YANGI BAHOLASH MAKTABI · VILOYATDA 7-O'RIN (76,1%)
              </span>
            </div>
            <h2 class="text-xl sm:text-2xl font-black text-blue-950">
              Karmana Tumani Maktablari Reytingi (1-chorak natijalari · 100.0 ballik)
            </h2>
            <p class="text-xs sm:text-sm text-slate-600">
              Mezon: <strong>Yashil (≥ 80.0%)</strong> · <strong>Sariq (70.0% – 79.9%)</strong> · <strong>Qizil (&lt; 70.0%)</strong> · Tuman o‘rtachasi: <strong>76,1%</strong> (Viloyatda 7-o‘rin).
            </p>
          </div>

          <button
            type="button"
            id="statsToggleBtn"
            onclick="toggleAllUsersStatistics()"
            class="min-h-[46px] px-5 py-2.5 rounded-2xl bg-blue-700 hover:bg-blue-800 text-white text-xs sm:text-sm font-extrabold shadow-sm shrink-0 cursor-pointer">
            Statistik ma'lumotlarni ko'rish
          </button>
        </div>

        <div id="zoneSummaryCards" class="grid grid-cols-1 sm:grid-cols-3 gap-4"></div>

        <div id="allUsersStatsPanel" class="hidden p-5 rounded-2xl bg-blue-50/50 border border-blue-200 space-y-5">
          <div class="grid grid-cols-1 sm:grid-cols-4 gap-4">
            <div class="p-4 rounded-2xl bg-white border border-blue-200">
              <div class="text-xs font-bold text-slate-500">Yangi baholash (26 ta maktab)</div>
              <div id="statNewAvg" class="text-xl font-black text-blue-700 mt-1">— / 100.0</div>
            </div>
            <div class="p-4 rounded-2xl bg-white border border-emerald-200">
              <div class="text-xs font-bold text-emerald-700">Yashil maktablar (≥80.0%)</div>
              <div id="statGreenCount" class="text-xl font-black text-emerald-700 mt-1">— ta</div>
            </div>
            <div class="p-4 rounded-2xl bg-white border border-amber-200">
              <div class="text-xs font-bold text-amber-700">Sariq maktablar (70.0–79.9%)</div>
              <div id="statYellowCount" class="text-xl font-black text-amber-600 mt-1">— ta</div>
            </div>
            <div class="p-4 rounded-2xl bg-white border border-rose-200">
              <div class="text-xs font-bold text-rose-700">Qizil maktablar (&lt;70.0%)</div>
              <div id="statRedCount" class="text-xl font-black text-rose-700 mt-1">— ta</div>
            </div>
          </div>

          <div class="space-y-3">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <h3 class="text-xs sm:text-sm font-extrabold text-blue-950">
                1-chorak fanlar kesimidagi reyting va ko‘rsatkichlar (2026–2027)
              </h3>
              <span class="text-[11px] font-bold text-slate-500">
                Fan kartasini bosing — o‘sha fan bo‘yicha maktablar reytingini ko‘ring
              </span>
            </div>
            <div id="elevenSubjectsStatGrid" class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3"></div>
          </div>

          <div id="selectedSubjectSchoolRankingBox" class="p-4 rounded-2xl bg-white border border-blue-200 space-y-3">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <h4 id="selectedSubjectTitle" class="text-sm font-black text-blue-950">Chet tili — Maktablar reytingi (O‘rtacha: 85.4%)</h4>
              <span id="selectedSubjectExtremes" class="text-xs font-bold text-slate-600">Eng yuqori: 95.1% (26-maktab) · Eng past: 62.1% (20-maktab)</span>
            </div>
            <div id="selectedSubjectSchoolsBars" class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2 text-xs"></div>
          </div>
        </div>

        <div class="flex flex-col lg:flex-row lg:items-center justify-between gap-3">
          <div class="flex flex-wrap gap-2">
            <button type="button" id="rankFilter-all" onclick="setRankingFilter('all')" class="min-h-[40px] px-3.5 py-2 rounded-2xl text-xs font-extrabold bg-blue-700 text-white cursor-pointer">
              Barchasi (33)
            </button>
            <button type="button" id="rankFilter-green" onclick="setRankingFilter('green')" class="min-h-[40px] px-3.5 py-2 rounded-2xl text-xs font-bold bg-emerald-50 text-emerald-900 border border-emerald-300 hover:bg-emerald-100 cursor-pointer">
              Yashil (≥80%)
            </button>
            <button type="button" id="rankFilter-yellow" onclick="setRankingFilter('yellow')" class="min-h-[40px] px-3.5 py-2 rounded-2xl text-xs font-bold bg-amber-50 text-amber-900 border border-amber-300 hover:bg-amber-100 cursor-pointer">
              Sariq (70–79.9%)
            </button>
            <button type="button" id="rankFilter-red" onclick="setRankingFilter('red')" class="min-h-[40px] px-3.5 py-2 rounded-2xl text-xs font-bold bg-rose-50 text-rose-900 border border-rose-300 hover:bg-rose-100 cursor-pointer">
              Qizil (&lt;70%)
            </button>
            <button type="button" id="rankFilter-new" onclick="setRankingFilter('new')" class="min-h-[40px] px-3.5 py-2 rounded-2xl text-xs font-bold bg-blue-50 text-blue-900 border border-blue-200 hover:bg-blue-100 cursor-pointer">
              Yangi (26)
            </button>
            <button type="button" id="rankFilter-trad" onclick="setRankingFilter('trad')" class="min-h-[40px] px-3.5 py-2 rounded-2xl text-xs font-bold bg-slate-100 text-slate-800 border border-slate-300 hover:bg-slate-200 cursor-pointer">
              An'anaviy (7)
            </button>
          </div>

          <input
            id="rankingSearchInput"
            type="text"
            oninput="renderSchoolsRanking()"
            placeholder="Maktab raqami yoki nomini qidiring..."
            class="w-full lg:w-64 p-2.5 rounded-2xl border border-blue-300 bg-white text-xs sm:text-sm font-semibold"
          />
        </div>

        <div class="overflow-x-auto rounded-2xl border border-blue-200">
          <table class="w-full text-left border-collapse text-xs sm:text-sm">
            <thead class="bg-blue-100/80 text-blue-950 font-extrabold">
              <tr>
                <th class="py-3 px-4">O'rin</th>
                <th class="py-3 px-4">Maktab</th>
                <th class="py-3 px-4">Baholash tizimi</th>
                <th class="py-3 px-4">Holat (Rang)</th>
                <th class="py-3 px-4 text-right">1-chorak natijasi (100.0)</th>
                <th class="py-3 px-4 text-right">Ishtirokchilar</th>
              </tr>
            </thead>
            <tbody id="schoolsRankingBody" class="divide-y divide-slate-100 bg-white"></tbody>
          </table>
        </div>
      </div>

      <!-- NAVOIY VILOYATI SOLISHTIRMA JADVALI -->
      <div id="regionalComparisonSection" class="bg-white rounded-3xl p-6 sm:p-8 border-2 border-indigo-300 shadow-md space-y-5">
        <div class="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
          <div class="space-y-1.5">
            <span class="inline-block px-3.5 py-1 rounded-full text-xs sm:text-sm font-bold bg-indigo-600 text-white">
              NAVOIY VILOYATI · TUMAN / SHAHARLAR KESIMIDA NATIJALAR (1-CHORAK)
            </span>
            <h3 class="text-lg sm:text-2xl font-black text-indigo-950">
              Yangi Baholashga O'tgan Maktablar — Viloyat Solishtirma Jadvali
            </h3>
            <p class="text-xs sm:text-sm text-slate-600">
              <strong>Karmana tumani</strong> (26 maktab) <strong>76.1%</strong> umumiy natija bilan viloyatda <strong>7-o'rin</strong>da qayd etilgan. Ustun bo'yicha tartiblash uchun quyidagi tugmalardan foydalaning.
            </p>
          </div>

          <div class="p-4 rounded-2xl bg-indigo-50 border border-indigo-200 text-xs space-y-1 shrink-0">
            <div class="font-black text-indigo-950">Karmana vs Viloyat (1-chorak)</div>
            <div class="text-slate-700">O‘rni: <strong>7 / 10</strong> · Umumiy: <strong>76.1%</strong></div>
            <div id="karmanaRegionalDeltaSummary" class="font-bold text-indigo-800">Chet tili: 85.7% · Biol: 80.7% · Kim: 80.1%</div>
          </div>
        </div>

        <div class="flex flex-col lg:flex-row lg:items-center justify-between gap-3">
          <div class="flex flex-wrap gap-1.5 sm:gap-2">
            <button type="button" id="regSort-overall" onclick="setRegionalSortKey('overall')" class="px-3 py-2 rounded-xl text-xs font-extrabold bg-indigo-700 text-white cursor-pointer">
              Umumiy (%)
            </button>
            <button type="button" id="regSort-ona" onclick="setRegionalSortKey('ona')" class="px-3 py-2 rounded-xl text-xs font-bold bg-indigo-50 text-indigo-950 border border-indigo-200 hover:bg-indigo-100 cursor-pointer">
              Ona tili
            </button>
            <button type="button" id="regSort-mater" onclick="setRegionalSortKey('mater')" class="px-3 py-2 rounded-xl text-xs font-bold bg-indigo-50 text-indigo-950 border border-indigo-200 hover:bg-indigo-100 cursor-pointer">
              Matematika
            </button>
            <button type="button" id="regSort-che" onclick="setRegionalSortKey('che')" class="px-3 py-2 rounded-xl text-xs font-bold bg-indigo-50 text-indigo-950 border border-indigo-200 hover:bg-indigo-100 cursor-pointer">
              Chet tili
            </button>
            <button type="button" id="regSort-fiz" onclick="setRegionalSortKey('fiz')" class="px-3 py-2 rounded-xl text-xs font-bold bg-indigo-50 text-indigo-950 border border-indigo-200 hover:bg-indigo-100 cursor-pointer">
              Fizika
            </button>
            <button type="button" id="regSort-biol" onclick="setRegionalSortKey('biol')" class="px-3 py-2 rounded-xl text-xs font-bold bg-indigo-50 text-indigo-950 border border-indigo-200 hover:bg-indigo-100 cursor-pointer">
              Biologiya
            </button>
            <button type="button" id="regSort-kim" onclick="setRegionalSortKey('kim')" class="px-3 py-2 rounded-xl text-xs font-bold bg-indigo-50 text-indigo-950 border border-indigo-200 hover:bg-indigo-100 cursor-pointer">
              Kimyo
            </button>
          </div>

          <input
            id="regionalSearchInput"
            type="text"
            oninput="renderRegionalComparisonTable()"
            placeholder="Tuman yoki shaharni qidiring..."
            class="w-full lg:w-60 p-2.5 rounded-2xl border border-indigo-300 bg-white text-xs sm:text-sm font-semibold"
          />
        </div>

        <div class="overflow-x-auto rounded-2xl border border-indigo-200">
          <table class="w-full text-left border-collapse text-xs sm:text-sm">
            <thead class="bg-indigo-100/80 text-indigo-950 font-extrabold">
              <tr>
                <th class="py-3 px-3">Vil. o'rni</th>
                <th class="py-3 px-3">Tuman / shahar</th>
                <th class="py-3 px-3 text-center">Maktab</th>
                <th class="py-3 px-3 text-right">Umumiy natija</th>
                <th class="py-3 px-3 text-right">Ona tili</th>
                <th class="py-3 px-3 text-right">Matematika</th>
                <th class="py-3 px-3 text-right">Chet tili</th>
                <th class="py-3 px-3 text-right">Fizika</th>
                <th class="py-3 px-3 text-right">Biologiya</th>
                <th class="py-3 px-3 text-right">Kimyo</th>
              </tr>
            </thead>
            <tbody id="regionalComparisonBody" class="divide-y divide-slate-100 bg-white"></tbody>
          </table>
        </div>
      </div>
    </section>

    <!-- MODUL 3: ABITURIYENT KARTASI (SARIQ RANG) -->
    <section id="module-abituriyent" class="hidden space-y-5">
      <div class="bg-white rounded-3xl p-6 sm:p-8 border-2 border-amber-400 shadow-md space-y-5">
        <div class="space-y-1.5">
          <div class="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onclick="returnToMainSection()"
              class="px-3.5 py-1.5 rounded-xl bg-amber-100 hover:bg-amber-200 text-amber-950 border border-amber-300 text-xs font-extrabold transition cursor-pointer">
              ← Asosiy bo'limga qaytish
            </button>
            <span class="inline-block px-3.5 py-1 rounded-full text-xs sm:text-sm font-extrabold bg-amber-400 text-slate-950">
              SARIQ BO'LIM · 189.0 ball · 90 savol
            </span>
          </div>
          <h2 class="text-xl sm:text-2xl font-black text-amber-950">
            Abituriyent Kartasi — 3 majburiy fan + 2 Tanlov fan
          </h2>
          <p class="text-xs sm:text-sm text-slate-600 leading-relaxed">
            O'zingiz 3 ta majburiy fan (har biri 10×1.1 = 11.0 ball, jami 33.0 ball) va 2 ta Tanlov fan (1-fan: 30×3.1 = 93.0 ball, 2-fan: 30×2.1 = 63.0 ball, jami 156.0 ball) hamda kirishni istagan OTM nomini tanlang.
          </p>
        </div>

        <div class="p-4 rounded-2xl bg-amber-50/80 border border-amber-300 space-y-2">
          <label for="abitTargetUniversity" class="block text-xs sm:text-sm font-extrabold text-amber-950">
            O'zbekistondagi qaysi oliy ta'lim muassasasiga (OTM) kirish istagingiz bor?
          </label>
          <input
            id="abitTargetUniversity"
            type="text"
            list="uzUniversitiesList"
            placeholder="Masalan: Toshkent axborot texnologiyalari universiteti (TATU) yoki Navoiy davlat universiteti"
            class="min-h-[48px] w-full p-3.5 rounded-2xl border border-amber-300 bg-white text-sm sm:text-base font-bold text-amber-950 focus:outline-none focus:ring-2 focus:ring-amber-500"
          />
          <datalist id="uzUniversitiesList">
            <option value="O'zbekiston Milliy universiteti (O'zMU)"></option>
            <option value="Toshkent davlat texnika universiteti (TDTU)"></option>
            <option value="Toshkent axborot texnologiyalari universiteti (TATU)"></option>
            <option value="Toshkent davlat iqtisodiyot universiteti (TDIU)"></option>
            <option value="Toshkent davlat yuridik universiteti (TDYU)"></option>
            <option value="Toshkent tibbiyot akademiyasi (TTA)"></option>
            <option value="Toshkent moliya instituti / TDIU"></option>
            <option value="O'zbekiston davlat jahon tillari universiteti (O'zDJTU)"></option>
            <option value="Toshkent davlat pedagogika universiteti (TDPU)"></option>
            <option value="Samarqand davlat universiteti (SamDU)"></option>
            <option value="Samarqand davlat chet tillar instituti (SamDChTI)"></option>
            <option value="Samarqand davlat tibbiyot universiteti (SamDTU)"></option>
            <option value="Buxoro davlat universiteti (BuxDU)"></option>
            <option value="Buxoro davlat tibbiyot instituti"></option>
            <option value="Navoiy davlat universiteti (NavDU)"></option>
            <option value="Navoiy davlat konchilik va texnologiyalar universiteti (NDKTU)"></option>
            <option value="Qarshi davlat universiteti (QarDU)"></option>
            <option value="Farg'ona davlat universiteti (FarDU)"></option>
            <option value="Namangan davlat universiteti (NamDU)"></option>
            <option value="Andijon davlat universiteti (ADU)"></option>
            <option value="Urganch davlat universiteti (UrDU)"></option>
            <option value="Termiz davlat universiteti (TerDU)"></option>
            <option value="Jizzax davlat pedagogika universiteti (JDPU)"></option>
            <option value="Guliston davlat universiteti (GulDU)"></option>
            <option value="Nukus davlat pedagogika instituti"></option>
          </datalist>
        </div>

        <div class="space-y-2">
          <div class="text-xs sm:text-sm font-extrabold text-amber-950">3 ta Majburiy fan (har biri 10 savol × 1.1 ball = 11.0 ball)</div>
          <div class="grid grid-cols-1 md:grid-cols-3 gap-4">
            <div class="p-3.5 rounded-2xl bg-slate-50 border border-amber-200">
              <label for="abitMandSubject1" class="block text-xs font-extrabold text-amber-950 mb-1.5">1-Majburiy fan</label>
              <select id="abitMandSubject1" class="min-h-[46px] w-full p-3 rounded-2xl border border-amber-300 bg-white text-sm font-bold text-slate-900"></select>
            </div>
            <div class="p-3.5 rounded-2xl bg-slate-50 border border-amber-200">
              <label for="abitMandSubject2" class="block text-xs font-extrabold text-amber-950 mb-1.5">2-Majburiy fan</label>
              <select id="abitMandSubject2" class="min-h-[46px] w-full p-3 rounded-2xl border border-amber-300 bg-white text-sm font-bold text-slate-900"></select>
            </div>
            <div class="p-3.5 rounded-2xl bg-slate-50 border border-amber-200">
              <label for="abitMandSubject3" class="block text-xs font-extrabold text-amber-950 mb-1.5">3-Majburiy fan</label>
              <select id="abitMandSubject3" class="min-h-[46px] w-full p-3 rounded-2xl border border-amber-300 bg-white text-sm font-bold text-slate-900"></select>
            </div>
          </div>
        </div>

        <div class="space-y-2">
          <div class="text-xs sm:text-sm font-extrabold text-amber-950">2 ta Tanlov fan (156.0 ball)</div>
          <div class="grid grid-cols-1 md:grid-cols-2 gap-5">
            <div class="p-4 rounded-2xl bg-amber-50/70 border border-amber-200">
              <label for="abitMainSubject1" class="block text-xs sm:text-sm font-extrabold text-amber-950 mb-2">1-Tanlov fan (30 savol × 3.1 ball)</label>
              <select id="abitMainSubject1" class="min-h-[48px] w-full p-3.5 rounded-2xl border border-amber-300 bg-white text-sm sm:text-base font-bold text-amber-950"></select>
            </div>
            <div class="p-4 rounded-2xl bg-amber-50/70 border border-amber-200">
              <label for="abitMainSubject2" class="block text-xs sm:text-sm font-extrabold text-amber-950 mb-2">2-Tanlov fan (30 savol × 2.1 ball)</label>
              <select id="abitMainSubject2" class="min-h-[48px] w-full p-3.5 rounded-2xl border border-amber-300 bg-white text-sm sm:text-base font-bold text-amber-950"></select>
            </div>
          </div>
        </div>

        <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pt-3 border-t border-amber-100">
          <span id="abitSelectionStatus" class="text-xs sm:text-sm font-semibold text-slate-600">
            3 ta majburiy fan, 2 ta farqli Tanlov fan va maqsad OTM ni kiriting.
          </span>
          <button
            type="button"
            onclick="confirmAbituriyentSubjects()"
            class="min-h-[50px] px-6 py-3.5 rounded-2xl bg-amber-400 hover:bg-amber-300 text-slate-950 text-xs sm:text-sm font-extrabold shadow-md transition cursor-pointer">
            Fanlarni tasdiqlash va 90 savollik testni ochish
          </button>
        </div>
      </div>

      <div id="abitTestWorkspace" class="hidden space-y-5">
        <div class="bg-amber-950 text-amber-50 rounded-3xl p-5 sm:p-6 flex flex-wrap items-center justify-between gap-4 shadow-md border border-amber-500">
          <div>
            <div id="abitComboSubtitle" class="text-xs sm:text-sm text-amber-200 font-semibold">Majburiy + Tanlov blok</div>
            <div class="text-base sm:text-xl font-black mt-0.5">90 savollik Abituriyent sinovi (189.0 ball)</div>
          </div>
          <div class="flex items-center gap-3">
            <span id="abitAnsweredCount" class="px-4 py-2 rounded-2xl bg-amber-400/20 border border-amber-300/40 text-xs sm:text-sm font-extrabold">0 / 90</span>
          </div>
        </div>

        <div id="abitScoreBanner" class="hidden bg-white rounded-3xl p-5 sm:p-6 border-2 border-amber-500 shadow-sm"></div>
        <div id="abitQuestionsContainer" class="space-y-4"></div>

        <!-- FAQAT 90 TA SAVOL TO'LIQ BAJARILGACH CHIQADIGAN YAKUNLASH PANELI -->
        <div id="abitFinalSubmitBar" class="hidden bg-amber-50 border-2 border-amber-400 rounded-3xl p-5 flex flex-wrap items-center justify-between gap-3 shadow-md">
          <div class="text-xs sm:text-sm font-extrabold text-amber-950">
            Barcha 90 savolga javob berildi! Testni yakunlab, OTM ga kirish imkoniyati bo'yicha AI tahlilni ko'ring.
          </div>
          <button
            type="button"
            onclick="submitAbituriyentExam()"
            class="min-h-[48px] px-6 py-3 rounded-2xl bg-amber-400 hover:bg-amber-300 text-slate-950 text-xs sm:text-sm font-extrabold shadow cursor-pointer">
            Testni yakunlash
          </button>
        </div>
      </div>
    </section>

    <!-- MODUL 4: XORIJIY TIL TANLOVI (BINAFSHA RANG) -->
    <section id="module-xorijiy" class="hidden space-y-5">
      <div class="bg-white rounded-3xl p-6 sm:p-8 border-2 border-purple-400 shadow-md space-y-5">
        <div class="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
          <div class="space-y-1.5">
            <div class="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onclick="returnToMainSection()"
                class="px-3.5 py-1.5 rounded-xl bg-purple-100 hover:bg-purple-200 text-purple-950 border border-purple-300 text-xs font-extrabold transition cursor-pointer">
                ← Asosiy bo'limga qaytish
              </button>
              <span class="inline-block px-3.5 py-1 rounded-full text-xs sm:text-sm font-bold bg-purple-600 text-white">
                BINAFSHA BO'LIM · 100.0 ball = 50.0 test + 50.0 indikator
              </span>
            </div>
            <h2 class="text-xl sm:text-2xl font-black text-purple-950">
              Xorijiy Til Tanlovi (5 a'zolik 1-jamoa va 2-jamoa)
            </h2>
            <p class="text-xs sm:text-sm text-slate-600">
              Har bir jamoada 5 nafar o'quvchi. 30 savollik ingliz tili testi 50.0 ball bilan baholanadi.
            </p>
          </div>
          <button
            type="button"
            onclick="randomizeContestTeamsWithAI()"
            class="min-h-[48px] px-5 py-3 rounded-2xl bg-purple-700 hover:bg-purple-800 text-white text-xs sm:text-sm font-extrabold shadow-sm shrink-0 cursor-pointer">
            AI random jamoa tanlash
          </button>
        </div>

        <div id="contestTeamsGrid" class="grid grid-cols-1 lg:grid-cols-2 gap-5"></div>

        <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pt-4 border-t border-purple-100">
          <div class="flex items-center gap-2.5">
            <label for="contestActiveTeamSelect" class="text-xs sm:text-sm font-bold text-purple-950">Test topshiruvchi jamoa:</label>
            <select id="contestActiveTeamSelect" class="min-h-[44px] p-2.5 rounded-2xl border border-purple-300 bg-white text-xs sm:text-sm font-bold">
              <option value="1">1-jamoa</option>
              <option value="2">2-jamoa</option>
            </select>
          </div>

          <div class="flex flex-wrap items-center gap-2.5">
            <button
              type="button"
              onclick="confirmContestTeams()"
              class="min-h-[46px] px-5 py-2.5 rounded-2xl bg-purple-700 hover:bg-purple-800 text-white text-xs sm:text-sm font-extrabold cursor-pointer">
              Jamoalarni tasdiqlash
            </button>
            <button
              type="button"
              id="startContestExamBtn"
              onclick="startContestEnglishExam()"
              class="hidden min-h-[46px] px-5 py-2.5 rounded-2xl bg-fuchsia-700 hover:bg-fuchsia-800 text-white text-xs sm:text-sm font-extrabold shadow cursor-pointer">
              30 savollik testni boshlash →
            </button>
          </div>
        </div>

        <div class="grid grid-cols-1 md:grid-cols-3 gap-4 pt-2">
          <div class="p-5 rounded-2xl bg-purple-50 border border-purple-200">
            <div class="text-xs sm:text-sm font-bold text-purple-900">1-jamoa (Test: max 50.0)</div>
            <div id="team1ResultVal" class="text-2xl sm:text-3xl font-black text-purple-950 mt-1">0.0 / 50.0</div>
            <div id="team1ResultNote" class="text-xs text-purple-700 font-semibold mt-1">Kutilmoqda</div>
          </div>
          <div class="p-5 rounded-2xl bg-fuchsia-50 border border-fuchsia-200">
            <div class="text-xs sm:text-sm font-bold text-fuchsia-900">2-jamoa (Test: max 50.0)</div>
            <div id="team2ResultVal" class="text-2xl sm:text-3xl font-black text-fuchsia-950 mt-1">0.0 / 50.0</div>
            <div id="team2ResultNote" class="text-xs text-fuchsia-700 font-semibold mt-1">Kutilmoqda</div>
          </div>
          <div class="p-5 rounded-2xl bg-violet-50 border border-violet-300">
            <div class="text-xs sm:text-sm font-bold text-violet-900">Yakuniy ko'rsatkich (100.0)</div>
            <div id="contestTotal100Val" class="text-2xl sm:text-3xl font-black text-violet-950 mt-1">50.0 / 100.0</div>
            <div class="text-xs text-violet-700 font-semibold mt-1">50.0 jamoa testi + 50.0 maktab indikatori</div>
          </div>
        </div>
      </div>

      <div id="contestExamPanel" class="hidden bg-white rounded-3xl p-6 sm:p-8 border-2 border-purple-300 shadow-md space-y-5">
        <div class="flex flex-wrap items-center justify-between gap-3 pb-4 border-b border-purple-100">
          <div>
            <h3 id="contestExamTitle" class="text-base sm:text-lg font-extrabold text-purple-950">1-jamoa · Ingliz tili testi</h3>
            <p class="text-xs sm:text-sm text-slate-500">30 savol · Jami 50.0 ball</p>
          </div>
          <span id="contestAnsweredCount" class="px-4 py-2 rounded-2xl bg-purple-100 text-purple-950 text-xs sm:text-sm font-extrabold">
            Belgilandi: 0 / 30
          </span>
        </div>
        <div id="contestQuestionsContainer" class="space-y-4"></div>

        <!-- FAQAT 30 TA SAVOL TO'LIQ BAJARILGACH CHIQADIGAN YAKUNLASH PANELI -->
        <div id="contestFinalSubmitBar" class="hidden bg-purple-50 border-2 border-purple-400 rounded-3xl p-5 flex flex-wrap items-center justify-between gap-3 shadow-md">
          <div class="text-xs sm:text-sm font-extrabold text-purple-950">
            Barcha 30 savolga javob berildi! Jamoa testini yakunlashingiz mumkin.
          </div>
          <button
            type="button"
            onclick="submitContestEnglishExam()"
            class="min-h-[48px] px-6 py-3 rounded-2xl bg-purple-700 hover:bg-purple-800 text-white text-xs sm:text-sm font-extrabold shadow cursor-pointer">
            Testni yakunlash
          </button>
        </div>
      </div>

      <div class="bg-white rounded-3xl p-6 sm:p-8 border-2 border-purple-300 shadow-md space-y-5">
        <div class="flex flex-col lg:flex-row lg:items-center justify-between gap-3">
          <div class="space-y-1">
            <h3 class="text-base sm:text-xl font-black text-purple-950">
              Xorijiy Tillar Laboratoriyasi
            </h3>
            <p class="text-xs sm:text-sm text-slate-500">
              Lug'at sprinti, savol-javob, grammatika konstruktori va zerikishga qarshi tezkor o'yinlar.
            </p>
          </div>
          <div class="flex flex-wrap gap-2">
            <button type="button" onclick="setLabTab('vocab')" id="labTab-vocab" class="min-h-[42px] px-4 py-2 rounded-2xl text-xs sm:text-sm font-bold bg-purple-700 text-white shadow-sm cursor-pointer">Lug'at sprinti</button>
            <button type="button" onclick="setLabTab('dialogue')" id="labTab-dialogue" class="min-h-[42px] px-4 py-2 rounded-2xl text-xs sm:text-sm font-bold bg-purple-50 text-purple-900 border border-purple-200 cursor-pointer">Savol-javob</button>
            <button type="button" onclick="setLabTab('grammar')" id="labTab-grammar" class="min-h-[42px] px-4 py-2 rounded-2xl text-xs sm:text-sm font-bold bg-purple-50 text-purple-900 border border-purple-200 cursor-pointer">Grammatika</button>
            <button type="button" onclick="setLabTab('fun')" id="labTab-fun" class="min-h-[42px] px-4 py-2 rounded-2xl text-xs sm:text-sm font-bold bg-purple-50 text-purple-900 border border-purple-200 cursor-pointer">Mini-o'yin</button>
          </div>
        </div>

        <div id="langLabWorkspace" class="p-5 sm:p-6 rounded-2xl bg-purple-50/40 border border-purple-200 space-y-4 text-sm"></div>
      </div>
    </section>
  </main>

  <!-- DOIMIY PASTKI NAVIGATSIYA PANELI -->
  <nav aria-label="Pastki navigatsiya" class="fixed bottom-0 inset-x-0 z-40 bg-white/95 backdrop-blur border-t border-slate-200 shadow-lg">
    <div class="max-w-6xl mx-auto px-3 sm:px-6 py-2.5 flex items-center justify-between gap-3">
      <button
        type="button"
        id="bottomBackBtn"
        onclick="navigateBackStep()"
        class="flex-1 sm:flex-initial min-h-[44px] px-5 py-2.5 rounded-2xl bg-slate-100 hover:bg-slate-200 text-slate-900 text-xs sm:text-sm font-extrabold border border-slate-300 flex items-center justify-center gap-2 transition cursor-pointer">
        <span>←</span>
        <span>Orqaga</span>
      </button>

      <span id="bottomNavLocationLabel" class="hidden md:inline-block text-xs font-bold text-slate-500 truncate">
        1-QADAM · Bosh sahifa
      </span>

      <button
        type="button"
        onclick="returnToMainSection()"
        class="flex-1 sm:flex-initial min-h-[44px] px-5 py-2.5 rounded-2xl bg-blue-800 hover:bg-blue-900 text-white text-xs sm:text-sm font-extrabold shadow-sm flex items-center justify-center gap-2 transition cursor-pointer">
        <span>⌂</span>
        <span>Bosh menyu</span>
      </button>
    </div>
  </nav>

  <!-- ADMIN MODAL OYNASI -->
  <div id="adminModalOverlay" class="hidden fixed inset-0 z-50 bg-slate-900/60 backdrop-blur-sm flex items-center justify-center p-4">
    <div class="bg-white rounded-2xl max-w-md w-full p-5 border border-slate-200 shadow-2xl space-y-4">
      <div class="flex items-center justify-between">
        <h3 class="text-base font-black text-slate-900">Admin boshqaruv oynasi</h3>
        <button type="button" onclick="closeAdminModal()" class="text-slate-400 hover:text-slate-800 font-extrabold text-lg cursor-pointer">✕</button>
      </div>

      <div id="adminAuthBox" class="space-y-3">
        <label for="adminPinField" class="block text-xs font-bold text-slate-700">Maxfiy PIN kodni kiriting</label>
        <input
          id="adminPinField"
          type="password"
          placeholder="PIN kod..."
          class="w-full p-3 rounded-xl border border-slate-300 text-sm font-bold focus:outline-none focus:ring-2 focus:ring-blue-700"
        />
        <button
          type="button"
          onclick="unlockAdminPanel()"
          class="w-full py-2.5 rounded-xl bg-blue-800 hover:bg-blue-900 text-white text-xs font-extrabold cursor-pointer">
          Tasdiqlash
        </button>
      </div>

      <div id="adminExportBox" class="hidden space-y-3">
        <div class="p-3 rounded-xl bg-slate-50 border border-slate-200 text-xs space-y-1">
          <div>Botdan ro'yxatdan o'tganlar: <strong id="adminBotUsersCount">0</strong> ta</div>
          <div>Saqlangan test natijalari (server): <strong id="adminTotalResults">0</strong> ta</div>
          <div>Maktab rahbarlari testlari (AI tahlil): <strong id="adminLeadersCount">0</strong> ta</div>
          <div>Takrorlanmas savollar bazasida: <strong id="adminSeenQuestionsCount">0</strong> ta imzo</div>
        </div>

        <p class="text-[11px] text-slate-600 leading-snug">
          <strong>.XLS</strong> hisobot serverdan yuklab olinadi: botdan ro‘yxatdan o‘tgan foydalanuvchilar, barcha test natijalari va maktab rahbarlari testlarining AI tahlili jamlangan.
        </p>

        <div class="grid grid-cols-2 gap-2">
          <button
            type="button"
            onclick="downloadResultsFile('csv')"
            class="py-2.5 px-3 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold cursor-pointer">
            .CSV yuklab olish
          </button>
          <button
            type="button"
            onclick="downloadResultsFile('xls')"
            class="py-2.5 px-3 rounded-xl bg-blue-800 hover:bg-blue-900 text-white text-xs font-extrabold cursor-pointer">
            .XLS Tahlil yuklab olish
          </button>
        </div>

        <button
          type="button"
          onclick="clearSeenQuestionSignatures()"
          class="w-full py-2.5 rounded-xl bg-amber-100 hover:bg-amber-200 text-amber-950 text-xs font-bold border border-amber-300 cursor-pointer">
          Anti-takrorlanish tarixini yangilash
        </button>
      </div>
    </div>
  </div>

  <script>
    const STORAGE_KEYS = {
      STATE: "karmana_platform_state_v9",
      RESULTS: "karmana_platform_results_v9",
      SEEN_SIGS: "karmana_bba_hard_used_v4",
      DIAG_AUTOSAVE: "karmana_diag_autosave_v2",
      SEEN_BOOT: "karmana_seen_boot_v2"
    };

    const tgWebApp = (window.Telegram && window.Telegram.WebApp) ? window.Telegram.WebApp : null;
    try {
      if (tgWebApp) {
        tgWebApp.ready();
        tgWebApp.expand();
      }
    } catch (err) {}

    let __adminSessionPin = "";
    let __diagTimerInterval = null;
    let __diagStartedAt = 0;

    function getAuthHeaders(extra) {
      const h = Object.assign({ "Content-Type": "application/json" }, extra || {});
      try {
        if (tgWebApp && tgWebApp.initData) {
          h["X-Telegram-Init-Data"] = tgWebApp.initData;
        }
      } catch (err) {}
      return h;
    }

    function getClientUserId() {
      try {
        if (tgWebApp && tgWebApp.initDataUnsafe && tgWebApp.initDataUnsafe.user && tgWebApp.initDataUnsafe.user.id) {
          return String(tgWebApp.initDataUnsafe.user.id);
        }
      } catch (err) {}
      let localId = localStorage.getItem("karmana_anon_uid_v2");
      if (!localId) {
        localId = "u_" + Math.random().toString(36).slice(2, 12);
        localStorage.setItem("karmana_anon_uid_v2", localId);
      }
      return localId;
    }

    function formatTimerMMSS(sec) {
      const m = Math.floor(sec / 60);
      const s = sec % 60;
      return String(m).padStart(2, "0") + ":" + String(s).padStart(2, "0");
    }

    const HARD_TIMED_SUBJECTS = new Set([
      "Matematika", "Fizika", "Kimyo", "Biologiya", "Informatika", "Geometriya", "Algebra"
    ]);

    function getMinutesPerQuestion(subject) {
      return HARD_TIMED_SUBJECTS.has(subject) ? 3 : 2;
    }

    function startDiagTimer(existingStartMs, totalSecondsOverride) {
      stopDiagTimer();
      __diagStartedAt = existingStartMs || Date.now();
      const qCount = (Array.isArray(state.diagQuestions) && state.diagQuestions.length > 0)
        ? state.diagQuestions.length
        : (state.role === "O'quvchi" ? 30 : 40);
      const minsPerQ = getMinutesPerQuestion(state.subject);
      const totalSec = totalSecondsOverride || (qCount * minsPerQ * 60);
      const badge = document.getElementById("diagTimerBadge");
      let warned = false;
      const tick = () => {
        if (!badge) return;
        const elapsed = Math.max(0, Math.floor((Date.now() - __diagStartedAt) / 1000));
        const remaining = Math.max(0, totalSec - elapsed);
        badge.textContent = `⏱ Qolgan vaqt: ${formatTimerMMSS(remaining)}`;
        badge.classList.remove("bg-amber-50", "border-amber-200", "text-amber-900", "bg-rose-100", "border-rose-400", "text-rose-900", "animate-pulse");
        if (remaining <= 180) {
          badge.classList.add("bg-rose-100", "border-rose-400", "text-rose-900", "animate-pulse");
        } else {
          badge.classList.add("bg-amber-50", "border-amber-200", "text-amber-900");
        }
        if (remaining === 0 && !warned && !state.diagSubmitted) {
          warned = true;
          stopDiagTimer();
          showToast("Vaqt tugadi! Natijalarni yakunlash uchun tugmani bosing.");
        }
      };
      tick();
      __diagTimerInterval = setInterval(tick, 1000);
    }

    function stopDiagTimer() {
      if (__diagTimerInterval) {
        clearInterval(__diagTimerInterval);
        __diagTimerInterval = null;
      }
    }

    function saveDiagAutosave() {
      try {
        if (state.diagSubmitted || !Array.isArray(state.diagQuestions) || state.diagQuestions.length === 0) {
          localStorage.removeItem(STORAGE_KEYS.DIAG_AUTOSAVE);
          return;
        }
        localStorage.setItem(STORAGE_KEYS.DIAG_AUTOSAVE, JSON.stringify({
          schoolId: state.schoolId,
          role: state.role,
          userName: state.userName,
          grade: state.grade,
          age: state.age,
          category: state.category,
          experience: state.experience,
          subject: state.subject,
          diagQuestions: state.diagQuestions,
          diagAnswers: state.diagAnswers,
          startedAt: __diagStartedAt || Date.now()
        }));
      } catch (err) {}
    }

    function clearDiagAutosave() {
      try {
        localStorage.removeItem(STORAGE_KEYS.DIAG_AUTOSAVE);
      } catch (err) {}
    }

    const NEW_ASSESSMENT_SCHOOLS = new Set([
      1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 13, 14, 15, 17, 20, 21, 22, 23, 24, 26, 27, 29, 30, 32, 33
    ]);
    const TRADITIONAL_ASSESSMENT_SCHOOLS = new Set([11, 16, 18, 19, 25, 28, 31]);

    const Q1_CHSB_SCORES = {
      23: 85.2, 21: 84.3, 29: 83.5, 24: 83.0, 26: 82.8, 9: 82.3, 15: 81.4, 5: 81.0, 6: 80.7, 4: 80.1,
      3: 79.8, 7: 79.5, 1: 79.3, 14: 76.7, 10: 76.3, 2: 75.6, 27: 75.6, 8: 74.5, 22: 70.8, 12: 70.8,
      32: 68.6, 17: 67.8, 30: 67.0, 13: 66.3, 33: 63.7, 20: 61.5
    };

    const Q1_SUBJECT_RANKINGS = {
      "Chet tili": {
        avg: 85.4,
        highNote: "95.1% (26-maktab)",
        lowNote: "62.1% (20-maktab)",
        schools: {
          26: 95.1, 21: 93.5, 15: 93.3, 22: 92.5, 9: 91.5, 6: 90.8, 30: 90.5, 7: 89.6,
          27: 89.5, 5: 88.9, 3: 88.8, 23: 88.6, 2: 88.4, 32: 85.7, 14: 85.6, 4: 85.3,
          1: 85.1, 17: 84.1, 10: 83.3, 24: 81.6, 29: 80.7, 8: 80.2, 12: 79.6, 13: 78.1,
          33: 67.3, 20: 62.1
        }
      },
      "Kimyo": {
        avg: 81.0,
        highNote: "94.9% (23-maktab)",
        lowNote: "63.2% (33-maktab)",
        schools: {
          23: 94.9, 24: 93.6, 3: 89.0, 9: 88.8, 2: 87.1, 26: 86.1, 15: 84.8, 1: 84.2,
          5: 83.5, 10: 82.5, 22: 82.5, 29: 82.3, 27: 82.0, 6: 81.2, 14: 81.1, 21: 81.0,
          12: 80.7, 4: 80.6, 30: 78.7, 7: 78.6, 32: 75.3, 20: 73.5, 17: 72.4, 8: 71.3,
          13: 66.7, 33: 63.2
        }
      },
      "Biologiya": {
        avg: 80.6,
        highNote: "94.8% (23-maktab)",
        lowNote: "55.0% (17-maktab)",
        schools: {
          23: 94.8, 26: 91.0, 21: 89.9, 29: 89.7, 9: 88.7, 15: 88.7, 2: 88.6, 5: 88.6,
          24: 86.3, 3: 85.1, 22: 85.1, 1: 84.8, 6: 84.7, 7: 84.4, 27: 83.8, 4: 82.8,
          8: 79.5, 32: 78.3, 14: 76.3, 13: 75.6, 12: 75.3, 10: 71.8, 30: 68.3, 33: 63.1,
          20: 55.1, 17: 55.0
        }
      },
      "Ona tili": {
        avg: 76.7,
        highNote: "87.0% (23-maktab)",
        lowNote: "65.2% (13-maktab)",
        schools: {
          23: 87.0, 24: 83.5, 4: 83.2, 21: 83.1, 26: 82.8, 29: 82.7, 6: 82.7, 9: 80.8,
          1: 80.2, 15: 80.0, 5: 79.3, 30: 78.2, 3: 78.2, 7: 77.6, 14: 77.2, 10: 77.1,
          22: 74.1, 27: 72.8, 8: 71.8, 20: 70.7, 32: 70.5, 2: 69.8, 12: 69.4, 17: 68.5,
          33: 65.4, 13: 65.2
        }
      },
      "Matematika": {
        avg: 74.1,
        highNote: "83.5% (21-maktab)",
        lowNote: "57.7% (20-maktab)",
        schools: {
          21: 83.5, 29: 83.5, 26: 81.9, 23: 81.3, 24: 80.8, 9: 80.5, 15: 80.3, 5: 80.1,
          7: 78.9, 6: 78.5, 3: 77.8, 1: 77.8, 4: 77.6, 14: 76.2, 10: 75.7, 8: 74.6,
          2: 73.7, 27: 73.1, 12: 68.5, 17: 67.8, 22: 66.1, 32: 64.1, 13: 63.7, 33: 61.8,
          30: 61.3, 20: 57.7
        }
      },
      "Fizika": {
        avg: 73.4,
        highNote: "89.8% (23-maktab)",
        lowNote: "48.6% (30-maktab)",
        schools: {
          23: 89.8, 29: 84.8, 24: 84.4, 9: 82.0, 3: 80.8, 4: 80.3, 2: 79.4, 21: 78.9,
          26: 78.1, 7: 77.9, 5: 77.7, 27: 76.9, 6: 76.8, 15: 73.8, 8: 73.6, 13: 73.4,
          1: 73.0, 32: 71.4, 12: 71.0, 14: 69.2, 22: 61.7, 17: 61.6, 33: 56.2, 20: 54.2,
          30: 48.6
        }
      }
    };

    const REGIONAL_DISTRICTS_Q1 = [
      { rank: 1, name: "Zarafshon shahri", schoolsCount: 7, overall: 82.7, ona: 83.5, mater: 81.2, che: 90.4, fiz: 80.3, biol: 86.5, kim: 84.5 },
      { rank: 2, name: "Nurota tumani", schoolsCount: 25, overall: 82.5, ona: 81.8, mater: 81.4, che: 89.2, fiz: 80.0, biol: 87.1, kim: 86.7 },
      { rank: 3, name: "Navoiy shahri", schoolsCount: 23, overall: 80.2, ona: 79.5, mater: 78.7, che: 90.3, fiz: 78.9, biol: 86.2, kim: 80.0 },
      { rank: 4, name: "Uchquduq tumani", schoolsCount: 8, overall: 79.9, ona: 80.1, mater: 77.8, che: 91.3, fiz: 79.0, biol: 84.9, kim: 83.9 },
      { rank: 5, name: "Navbahor tumani", schoolsCount: 25, overall: 78.4, ona: 78.1, mater: 77.2, che: 86.9, fiz: 76.8, biol: 82.6, kim: 80.5 },
      { rank: 6, name: "Qiziltepa tumani", schoolsCount: 32, overall: 76.9, ona: 77.9, mater: 75.2, che: 85.9, fiz: 73.9, biol: 80.4, kim: 80.2 },
      { rank: 7, name: "Karmana tumani", schoolsCount: 26, overall: 76.1, ona: 76.0, mater: 74.4, che: 85.7, fiz: 73.6, biol: 80.7, kim: 80.1 },
      { rank: 8, name: "Konimex tumani", schoolsCount: 8, overall: 74.8, ona: 72.8, mater: 73.6, che: 89.5, fiz: 73.2, biol: 84.3, kim: 78.5 },
      { rank: 9, name: "Xatirchi tumani", schoolsCount: 43, overall: 74.6, ona: 74.6, mater: 72.7, che: 85.1, fiz: 72.1, biol: 80.1, kim: 78.7 },
      { rank: 10, name: "G'ozg'on shahri", schoolsCount: 4, overall: 74.2, ona: 74.9, mater: 71.4, che: 83.4, fiz: 74.5, biol: 83.3, kim: 74.6 }
    ];

    function classifySchoolZone(score100) {
      const val = Number(score100);
      if (val >= 80.0) {
        return {
          key: "green",
          label: "YASHIL MAKTAB",
          rangeText: "≥ 80.0%",
          badgeClass: "bg-emerald-100 text-emerald-900 border border-emerald-300",
          scoreClass: "text-emerald-700",
          rowClass: "hover:bg-emerald-50/40"
        };
      }
      if (val >= 70.0) {
        return {
          key: "yellow",
          label: "SARIQ MAKTAB",
          rangeText: "70.0–79.9%",
          badgeClass: "bg-amber-100 text-amber-950 border border-amber-300",
          scoreClass: "text-amber-700",
          rowClass: "hover:bg-amber-50/40"
        };
      }
      return {
        key: "red",
        label: "QIZIL MAKTAB",
        rangeText: "< 70.0%",
        badgeClass: "bg-rose-100 text-rose-900 border border-rose-300",
        scoreClass: "text-rose-700",
        rowClass: "hover:bg-rose-50/40"
      };
    }

    function isNewAssessmentSchool(schoolId) {
      const id = Number(schoolId);
      if (TRADITIONAL_ASSESSMENT_SCHOOLS.has(id)) return false;
      if (NEW_ASSESSMENT_SCHOOLS.has(id)) return true;
      return id <= 26;
    }

    function getSchoolSystemLabel(schoolId) {
      return isNewAssessmentSchool(schoolId)
        ? "Yangi baholashdagi maktab"
        : "An'anaviy baholashdagi maktab";
    }

    const SUBJECTS_LIST = [
      "Matematika", "Fizika", "Kimyo", "Biologiya", "Ona tili va adabiyot",
      "Tarix", "Geografiya", "Ingliz tili", "Rus tili", "Informatika",
      "Huquq", "Musiqa madaniyati", "Jismoniy tarbiya"
    ];

    const LEADER_TOPIC_META = {
      method: {
        label: "Metodik ish va ta'lim sifati",
        strengthTip: "Metodik tahlil va o'quv sifatini oshirish tizimi yaxshi yo'lga qo'yilgan; buni maktab ichki mentorlik va o'zaro dars tahlili madaniyatiga aylantiring.",
        gapTip: "Dars kuzatuvlarini nazoratdan ko'ra metodik hamrohlikka burish, choraklik diagnostika bo'yicha aniq o'quv maqsadlari va metodik yordam rejasini tuzish zarur."
      },
      teachers: {
        label: "O'qituvchilar bilan ishlash",
        strengthTip: "Pedagogik jamoada ishonch, hamkorlik va kasbiy rivojlanishni qo'llab-quvvatlash yondashuvi kuchli.",
        gapTip: "Yosh pedagoglarga ustoz-biriktirish, kelishmovchiliklarni ochiq muloqotda yechish va o'qituvchilarning kasbiy zo'riqishini (burnout) kamaytirishga e'tibor qarating."
      },
      students: {
        label: "O'quvchilar bilan ishlash",
        strengthTip: "O'quvchilarning ta'lim olishi, xavfsizligi, tarbiyasi va rivojlanishiga yo'naltirilgan yondashuv yaxshi shakllangan.",
        gapTip: "Darsga qatnashi yoki o'zlashtirishi sust o'quvchilar bilan erta aralashuv, o'quvchilar kengashi faolligi va kasbga yo'naltirishni kuchaytirish lozim."
      },
      staff: {
        label: "Ishchi-xodimlar va ma'muriy-xo'jalik muhit",
        strengthTip: "Xodimlar vazifalari, tartib-intizom va maktab infratuzilmasi/xavfsizligi tizimli boshqarilmoqda.",
        gapTip: "Lavozim majburiyatlarini aniq belgilash, kundalik nazorat ro'yxatlari (checklist) yuritish va xo'jalik/texnik xodimlarning ham jamoa a'zosi sifatidagi ishtirokini oshirish kerak."
      }
    };

    const LEADER_SCENARIO_BANK = {
      method: [
        {
          q: "Maktabda 9-sinf o'quvchilarining nazorat ishlari natijalari kutilganidan past chiqdi. Direktor sifatida birinchi qadamingiz qanday bo'ladi?",
          right: "Mavzular va sinflar kesimida xatolar tahlilini o'tkazib, fan o'qituvchilari bilan birga manzilli metodik tuzatish rejasini belgilash",
          wrong: [
            "Darhol barcha sinflarda qayta nazorat ishini o'tkazib, ballarni qayd etish",
            "Natijani faqat o'quvchilarning dangasaligiga bog'lab, tahlilsiz qoldirish",
            "Faqat bir nafar o'qituvchiga majlisda qattiq tanbeh berish"
          ],
          exp: "Ta'lim sifatini oshirish sababni aniqlash (diagnostika) va amaliy metodik yechim rejasidan boshlanadi."
        },
        {
          q: "Tajribali o'qituvchi yangi baholash yoki metodik talabni darsda qo'llashga ikkilanmoqda. Qanday yo'l tutasiz?",
          right: "Sababini samimiy eshitib, namuna/ochiq dars va bosqichma-bosqich metodik qo'llab-quvvatlash orqali ishonch uyg'otish",
          wrong: [
            "Buyruq asosida darhol majburiy hisobot topshirishni talab qilish",
            "Tajribali bo'lgani uchun unga yangi talabni qo'llamaslik",
            "Boshqa o'qituvchilar oldida uning ikkilanishini tanqid qilish"
          ],
          exp: "Pedagogik o'zgarishlarda bosim emas, tushuntirish va metodik ko'mak barqaror natija beradi."
        },
        {
          q: "Maktabda o'zaro dars tahlillari faqat 'hisobot uchun' rasmiyatchilikka aylanib qolgan bo'lsa, uni qanday o'zgartirasiz?",
          right: "Tahlil fokusini aniq o'quv maqsadiga (o'quvchi faolligi, savollar sifati) qaratib, konstruktiv muhokama formatiga o'tkazish",
          wrong: [
            "Dars tahlillari sonini ikki baravar ko'paytirish",
            "Faqat yil oxirida tekshirib ko'rish uchun qoldirish",
            "Tahlil daftarlarini yig'ib olish bilan cheklanish"
          ],
          exp: "Sifatli dars tahlili kam bo'lsa ham, aniq o'quv mezoniga tayangan tahliliy suhbatga asoslanadi."
        },
        {
          q: "Maktabda fan oyliklari qanday o'tkazilsa, o'quvchilarning real bilim va ko'nikmalariga ta'sir qiladi?",
          right: "Amaliy loyihalar, tajribalar, mantiqiy bellashuvlar va o'quvchilarning mustaqil izlanishiga tayangan holda",
          wrong: [
            "Faqat devoriy gazetalar va bitta ochiq tadbir o'tkazish bilan",
            "Dars jadvalini buzib, faqat sahna ko'rinishlari tayyorlash bilan",
            "Faqat a'lochi o'quvchilarni qatnashtirish bilan"
          ],
          exp: "Fan oyligi real bilim va amaliy ko'nikmani rivojlantirgandagina ta'lim sifatiga hissa qo'shadi."
        },
        {
          q: "Olimpiada va ko'rik-tanlovlarga tayyorgarlikda keng qamrov va zaxira yaratish uchun qanday yo'l tutasiz?",
          right: "Erta bosqichda qobiliyatli o'quvchilarni aniqlab, muntazam qo'shimcha mashg'ulot va zaxira guruhini shakllantirish",
          wrong: [
            "Faqat tanlovga bir hafta qolganda kuchli o'quvchilarni chaqirish",
            "Barcha mas'uliyatni faqat bitta fan o'qituvchisiga yuklash",
            "Faqat yuqori sinflarni jalb etib, quyi sinflarni e'tiborsiz qoldirish"
          ],
          exp: "Barqaror yutuq zaxira shakllantirish va muntazam tizimli tayyorgarlik orqali keladi."
        },
        {
          q: "Dars kuzatuvi davomida o'qituvchining kuchli jihati va kamchiligi ko'rindi. Suhbatni qanday boshlaysiz?",
          right: "Darsdagi ijobiy topilmalar va o'quvchi yutug'idan boshlab, keyin bitta aniq rivojlanish nuqtasini birga muhokama qilish",
          wrong: [
            "Kamchiliklar ro'yxatini boshidan oxirigacha sanab berish",
            "O'qituvchining fikrini eshitmasdan o'z xulosani yozdirish",
            "Faqat maqtov aytib, muammoni umuman aytmaslik"
          ],
          exp: "Kuchli jihatdan boshlab, aniq va do'stona tavsiya berish o'qituvchini himoyaga o'tishdan saqlaydi."
        },
        {
          q: "O'quv yili boshida maktabning metodik va sifat maqsadlarini jamoaga qanday yetkazasiz?",
          right: "O'tgan yil tahlili, aniq maqsadlar va har bir bo'lim/metodbirlashmaning rolini ochiq muhokama qilib",
          wrong: [
            "Faqat umumiy buyruqni o'qib eshittirib, imzo qo'ydirish bilan",
            "Maqsadlarni faqat o'rinbosarlar bilan bo'lishish bilan",
            "Yil davomida maqsadlarga qaytmaslik bilan"
          ],
          exp: "Umumiy maqsadni jamoa birgalikda tushunganda ijro sifati va mas'uliyat sezilarli ortadi."
        },
        {
          q: "Bir xil fandan dars beradigan ikki o'qituvchining natijasida katta farq bor. Sababini qanday o'rganasiz?",
          right: "Dars o'tish metodikasi, o'quvchilar bilan ishlash usuli va sinf xususiyatlarini xolis solishtirib o'rganish",
          wrong: [
            "Birini darhol maqtab, ikkinchisini qiyosiy izohsiz tanqid qilish",
            "Natijalarni faqat qog'ozda tenglashtirishga harakat qilish",
            "Sababini o'rganmay, faqat yakuniy ballga qarash"
          ],
          exp: "Farq sababini xolis o'rganish kuchli tajribani jamoaga yoyish imkonini beradi."
        },
        {
          q: "O'quvchilarning o'qish savodxonligi va tanqidiy fikrlashini oshirish uchun qanday maktab tashabbusini yo'lga qo'yasiz?",
          right: "Muntazam mutolaa va muhokama soatlari, matn/ma'lumot bilan ishlash topshiriqlari va fanlararo loyihalar",
          wrong: [
            "Faqat yodlashga asoslangan testlar sonini ko'paytirish",
            "O'qishni faqat adabiyot darsiga cheklash",
            "Hech qanday qo'shimcha muhokama yoki tahlil o'tkazmaslik"
          ],
          exp: "O'qish savodxonligi va tanqidiy fikrlash turli fanlarda matn va dalil bilan ishlash orqali rivojlanadi."
        },
        {
          q: "Chorak yakunida o'quv sifati tahlilini qanday o'tkazasizki, u keyingi chorakning aniq rejasiga aylansin?",
          right: "Muammo — sabab — mas'ul — muddat — kutiladigan natija jadvalini shakllantirib, ijrosini kuzatish",
          wrong: [
            "Faqat umumiy foizlarni aytib, yig'ilishni yakunlash",
            "Faqat past ko'rsatkichli sinflarni ro'yxat qilish",
            "Keyingi chorak rejasini eski shablondan ko'chirib qo'yish"
          ],
          exp: "Tahlil aniq chora-tadbir, mas'ul va muddatga bog'langandagina amaliy natija beradi."
        }
      ],
      teachers: [
        {
          q: "Ikki o'qituvchi o'rtasida dars taqsimoti yoki dars jadvali sabab kelishmovchilik chiqdi. Qanday hal qilasiz?",
          right: "Ikkala tomonni alohida va birgalikda tinglab, me'yoriy talab va dars sifati manfaatidan kelib chiqib yechim topish",
          wrong: [
            "Kim balandroq gapirsa, o'sha tomonga yon bosish",
            "Muammoni o'zlari hal qilsin deb aralashmaslik",
            "Hech qanday tushuntirishsiz keskin buyruq chiqarish"
          ],
          exp: "Adolatli eshitish va aniq mezon asosidagi yechim jamoada ishonchni saqlaydi."
        },
        {
          q: "Yangi ishga kirgan yosh o'qituvchi dastlabki oylarda sinfni boshqarishda qiynalmoqda. Qanday yordam berasiz?",
          right: "Tajribali ustoz biriktirish, dars boshqaruvi bo'yicha maslahat berish va bosqichma-bosqich qo'llab-quvvatlash",
          wrong: [
            "Dars o'ta olmasa boshqa ish topshirish bilan qo'rqitish",
            "Uni yolg'iz qoldirib, faqat yakuniy natijasini tekshirish",
            "Barcha murakkab sinflarni darhol unga berish"
          ],
          exp: "Yosh pedagogga mentorlik va bosqichma-bosqich ko'mak uning kasbda mustahkamlanishiga yordam beradi."
        },
        {
          q: "Kuchli va faol o'qituvchining charchashi va kasbiy kuyish (burnout) holatini oldini olish uchun nima qilasiz?",
          right: "Yuklamani oqilona taqsimlash, mehnatini e'tirof etish va dam olish/tiklanish imkonini yaratish",
          wrong: [
            "Kuchli bo'lgani uchun barcha qo'shimcha topshiriqlarni unga yuklash",
            "Charchoqni shaxsiy muammo deb hisoblash",
            "Faqat ish talabini kuchaytirish"
          ],
          exp: "Eng faol xodimlarni haddan tashqari yuklamaslik jamoa salohiyatini asraydi."
        },
        {
          q: "O'qituvchi ota-ona bilan bahslashib, vaziyatni keskinlashtirib yubordi. Direktor sifatida qanday harakat qilasiz?",
          right: "Vaziyatni yumshatib, o'qituvchi va ota-ona bilan alohida suhbatlashish va o'quvchi manfaatida konstruktiv muloqot o'rnatish",
          wrong: [
            "Ota-ona oldida o'qituvchini keskin kamsitish",
            "O'qituvchi haq bo'lsa ham ota-onani ayblab, bahsni davom ettirish",
            "Masalani e'tiborsiz qoldirish"
          ],
          exp: "Direktor vaziyatni keskinlashtirmasdan, o'quvchi manfaati yo'lida tomonlarni murosaga keltiradi."
        },
        {
          q: "Attestatsiyaga tayyorlanayotgan o'qituvchilarni qo'llab-quvvatlashda qanday amaliy yordam ko'rsatasiz?",
          right: "Sinov/amaliy mashg'ulotlarga tayyorgarlik muhitini yaratish, metodik materiallar va o'zaro yordamni tashkil etish",
          wrong: [
            "Attestatsiya har kimning o'z ishi deb aralashmaslik",
            "Faqat natija chiqqandan keyin so'rash",
            "Tayyorgarlik davrida ortiqcha rasmiy topshiriqlar ko'paytirish"
          ],
          exp: "Pedagoglarning kasbiy o'sishini qo'llab-quvvatlash maktabning umumiy sifatini oshiradi."
        },
        {
          q: "Pedagogik kengash yig'ilishlari quruq va bir tomonlama bo'lib qolmasligi uchun qanday format qo'llaysiz?",
          right: "Aniq keys/muammolar muhokamasi, amaliy misollar va o'qituvchilar takliflariga tayangan interaktiv muhokama",
          wrong: [
            "Faqat uzun ma'ruzalarni o'qib eshittirish",
            "Savol va fikrlarga vaqt qoldirmaslik",
            "Yig'ilishni faqat ogohlantirish bilan o'tkazish"
          ],
          exp: "Mazmunli va ochiq pedagogik kengash jamoani birlashtiradi."
        },
        {
          q: "Ayrim o'qituvchilar yangi usullarni sinashda 'xato qilsam nima deydilar?' deb tortinadi. Qanday muhit yaratasiz?",
          right: "O'rganish jarayonida xatoni tabiiy bosqich sifatida qabul qiladigan, qo'llab-quvvatlovchi va xavfsiz muhit",
          wrong: [
            "Har bir kichik xato uchun jazo qo'llash",
            "Yangi usullarni taqiqlash",
            "Xatolarni jamoa oldida masxara qilish"
          ],
          exp: "Psixologik xavfsiz muhitda o'qituvchilar samarali metodlarni izlashdan qo'rqmaydi."
        },
        {
          q: "Mehnat intizomini buzgan o'qituvchiga tanbeh berishda qanday tartibga amal qilasiz?",
          right: "Yakkama-yakka suhbatda faktlarni aniq aytish, sababini aniqlash va qonunchilik/ichki tartib doirasida chora ko'rish",
          wrong: [
            "Boshqa o'qituvchi va o'quvchilar ko'z o'ngida kamsitish",
            "Sababini surishtirmasdan hissiyot bilan gapirish",
            "Hech qanday chora ko'rmaslik"
          ],
          exp: "Intizomiy choralar qat'iy, lekin odob va qonun doirasida, shaxsni kamsitmasdan qo'llanadi."
        },
        {
          q: "Maktabda 'Ustoz-shogird' tizimi qog'ozda emas, amalda ishlashi uchun nimani kuzatasiz?",
          right: "Ustoz va shogird o'rtasidagi muntazam muloqot, dars tahlili va shogird ko'nikmalaridagi o'sishni",
          wrong: [
            "Faqat yil boshida biriktirish ro'yxati tuzishni",
            "Faqat imzolangan reja mavjudligini",
            "Jarayonni umuman nazorat qilmaslikni"
          ],
          exp: "Ustoz-shogirdlikning samarasi qog'ozda emas, shogirdning amaliy o'sishida ko'rinadi."
        },
        {
          q: "Jamoa ichida guruhbozlik yoki ichki sovuqlik sezilsa, rahbar sifatida qanday yondashasiz?",
          right: "Ochiq muloqot, umumiy maqsadli loyihalar va adolatli munosabat orqali jamoa birdamligini mustahkamlash",
          wrong: [
            "Qaysidir guruhga ochiq tarafkashlik qilish",
            "Muammoni yashirib, keskinlashishini kutish",
            "Jamoani keskin bo'lib tashlaydigan qarorlar qabul qilish"
          ],
          exp: "Xolislik va birlashtiruvchi maqsad jamoa ichidagi ziddiyatlarni kamaytiradi."
        }
      ],
      students: [
        {
          q: "Yuqori sinf o'quvchisining darsga qatnashishi keskin kamaydi va o'zlashtirishi tushdi. Qanday ishlaysiz?",
          right: "Sinf rahbari, psixolog va ota-ona bilan bog'lanib, sababini aniqlash va o'quvchini qo'llab-quvvatlash rejasini tuzish",
          wrong: [
            "Faqat davomat daftariga 'sababsiz' deb yozib qo'yish",
            "O'quvchini maktabdan chetlatish haqida o'ylash",
            "Sababini o'rganmasdan faqat bahoni pasaytirish"
          ],
          exp: "Davomat va o'zlashtirish pasayishining ildiz sababini aniqlab, oila bilan ishlash eng to'g'ri yo'l."
        },
        {
          q: "Sinfda o'quvchilar o'rtasida masxaralash yoki chetlatish (bulling) holati kuzatildi. Birinchi navbatda nima qilasiz?",
          right: "Jabrlangan o'quvchining xavfsizligini ta'minlash, vaziyatni xolis o'rganish va sinf/ota-onalar bilan tarbiyaviy ish olib borish",
          wrong: [
            "Buni 'bolalar o'rtasidagi hazil' deb e'tiborsiz qoldirish",
            "Faqat jazo qo'llab, o'quvchilar o'rtasidagi munosabatni tahlil qilmaslik",
            "Vaziyatni yashirishga urinish"
          ],
          exp: "Maktabda zo'ravonlik va kamsitishga nisbatan tezkor, adolatli va tarbiyaviy munosabat shart."
        },
        {
          q: "Bitiruvchi sinf o'quvchilarining kasb tanlash va kelajak rejasiga ongli tayyorlanishi uchun nima qilasiz?",
          right: "Kasbga yo'naltirish uchrashuvlari, amaliy tanishuvlar va o'quvchining qobiliyatiga mos yo'nalish tanlashga ko'maklashish",
          wrong: [
            "Faqat yakuniy imtihon sanalarini aytish bilan cheklanish",
            "Barcha o'quvchiga bir xil kasbni majburiy tavsiya qilish",
            "Bu masalani faqat ota-onalarning o'ziga qoldirish"
          ],
          exp: "Ongli kasb tanlash o'quvchining motivatsiyasi va kelajak muvaffaqiyatiga zamin yaratadi."
        },
        {
          q: "Iqtidorli, lekin dars intizomi biroz bo'sh o'quvchi bilan qanday ishlash samaraliroq?",
          right: "Qobiliyatini foydali va mas'uliyatli vazifalarga yo'naltirish, hurmat va aniq kelishuv asosida ishlash",
          wrong: [
            "Qobiliyatini inobatga olmay, faqat jazolash choralarini qo'llash",
            "Darsdan chiqarib yuborish",
            "Intizomsizligiga ko'z yumish"
          ],
          exp: "Iqtidorni to'g'ri yo'naltirish va aniq chegara belgilash o'quvchining salohiyatini ochadi."
        },
        {
          q: "O'quvchilarning o'zini o'zi boshqarish kengashi faoliyatini qanday jonlantirasiz?",
          right: "O'quvchilarga haqiqiy tashabbus va loyihalarni ishonib topshirish, fikrlarini eshitish",
          wrong: [
            "Kengashni faqat tadbirlar uchun rasmiy nom sifatida saqlash",
            "Har bir qarorni direktorning o'zi yozib berishi",
            "O'quvchilar tashabbusini doim rad etish"
          ],
          exp: "Haqiqiy ishtirok va mas'uliyat o'quvchilarda yetakchilik va fuqarolik madaniyatini shakllantiradi."
        },
        {
          q: "Darsdan tashqari to'garaklarga kengroq o'quvchilarni jalb etish uchun nima qilasiz?",
          right: "O'quvchilar qiziqishini o'rganib, turli yo'nalishdagi qulay va qiziqarli to'garaklarni yo'lga qo'yish",
          wrong: [
            "Faqat bir xil turdagi to'garak bilan cheklanish",
            "O'quvchilarning qiziqishini so'ramaslik",
            "To'garaklar jadvalini e'lon qilmaslik"
          ],
          exp: "Turfa qiziqishlarga mos to'garaklar o'quvchilarning bo'sh vaqtini mazmunli tashkil etadi."
        },
        {
          q: "Dars vaqtida telefon/gadjetlardan noto'g'ri foydalanishga qarshi qanday yo'l tutasiz?",
          right: "Maktabda aniq tartib-qoidani joriy etish, ota-onalarni xabardor qilish va darsni qiziqarli tashkil etishga ko'maklashish",
          wrong: [
            "Qoidani yozmasdan, faqat tasodifiy tekshiruvlar o'tkazish",
            "O'quvchilarning shaxsiy mulkiga qo'pol munosabatda bo'lish",
            "Muammoni umuman ko'rmaslik"
          ],
          exp: "Aniq qoida, ota-onalar hamkorligi va mazmunli dars samarali natija beradi."
        },
        {
          q: "Oilaviy muhiti murakkab o'quvchi bilan psixolog, sinf rahbari va ota-ona hamkorligini qanday yo'lga qo'yasiz?",
          right: "Maxfiylik va hurmatni saqlagan holda muntazam hamkorlik qilib, o'quvchiga psixologik-pedagogik yordam berish",
          wrong: [
            "O'quvchining oilaviy holatini boshqalarga oshkor qilish",
            "Faqat muammo chiqqanda bir martalik suhbat o'tkazish",
            "E'tiborsiz qoldirish"
          ],
          exp: "Nozik vaziyatlarda ehtiyotkorlik, hamkorlik va qo'llab-quvvatlash hal qiluvchi ahamiyatga ega."
        },
        {
          q: "O'quvchilarning maktab mulkiga ehtiyotkorona munosabatini qanday shakllantirasiz?",
          right: "Maktab bizning umumiy uyimiz g'oyasini amaliy ishlar, tozalik va mas'uliyat madaniyati orqali singdirish",
          wrong: [
            "Faqat tahdid va jarima bilan qo'rqitish",
            "Buzilgan jihozlarni uzoq vaqt tuzatmasdan qoldirish",
            "Bu mavzuda umuman gapirmaslik"
          ],
          exp: "O'quvchilar o'z muhitini qadrlashi uchun tartibli va e'tiborli muhit yaratish kerak."
        },
        {
          q: "O'quvchilarning taklif va fikrlarini erkin eshitish uchun qanday usul qo'llaysiz?",
          right: "Anonim yoki ochiq taklif qutisi/so'rovnomalar va muntazam ochiq uchrashuvlar tashkil etish",
          wrong: [
            "O'quvchilarning fikrini ahamiyatsiz deb hisoblash",
            "Faqat yuqoridan kelgan ko'rsatmalarni yetkazish",
            "Takliflarga javob bermaslik"
          ],
          exp: "O'quvchi ovozini eshitish maktab muhitini sog'lom va ochiq qiladi."
        }
      ],
      staff: [
        {
          q: "Qishki mavsum oldidan maktabning issiqlik, elektr va xavfsizlik holatini tekshirishda qanday reja tuzasiz?",
          right: "Mavsum boshlanishidan ancha oldin mas'ullar bilan tekshiruv ro'yxati asosida ko'rik o'tkazib, kamchiliklarni bartaraf etish",
          wrong: [
            "Sovuq tushgandan keyin muammo chiqqanda harakat qilish",
            "Tekshiruvni faqat hujjatda belgilash",
            "Mas'ul xodimlarni aniq tayinlamaslik"
          ],
          exp: "Oldindan tayyorgarlik va aniq mas'uliyat mavsumiy muammolarning oldini oladi."
        },
        {
          q: "Texnik xodimlar (farrosh, qorovul, xo'jalik xodimlari) vazifasini o'z vaqtida bajarmasa, qanday tartibda ishlaysiz?",
          right: "Vazifani aniq tushuntirish, jadval va nazoratni yo'lga qo'yish, zarurat bo'lsa rasmiy ogohlantirish/chora ko'rish",
          wrong: [
            "Texnik xodimlarni ikkinchi darajali deb e'tiborsiz qoldirish",
            "Vazifani aniq aytmasdan, faqat norozi bo'lish",
            "Hech qanday chora ko'rmaslik"
          ],
          exp: "Aniq vazifa va muntazam nazorat har bir xodimning mas'uliyatini oshiradi."
        },
        {
          q: "Maktab binosi va hududida sanitariya-gigiyena hamda xavfsizlik talablarining kundalik bajarilishini qanday nazorat qilasiz?",
          right: "Kundalik ertalabki aylanma va mas'ul xodimlarning nazorat ro'yxati (checklist) orqali muntazam tekshirish",
          wrong: [
            "Faqat tekshiruv kelishini kutib, o'sha kuni shoshilinch tartibga keltirish",
            "Nazoratni faqat bitta kishiga tashlab qo'yish",
            "Sanitariya holatini kuzatmaslik"
          ],
          exp: "Kundalik tizimli nazorat maktabda doimiy tartib va xavfsizlikni ta'minlaydi."
        },
        {
          q: "Ishchi-xodimlarning vazifalari aniq taqsimlanmagani sababli ishlar bir-biriga ag'darilmoqda. Qanday hal qilasiz?",
          right: "Har bir xodimning lavozim majburiyatlari va ish grafigini aniq belgilab, javobgarlik chegarasini oydinlashtirish",
          wrong: [
            "Xodimlarni o'zaro tortishuvga qo'yib berish",
            "Vazifalarni og'zaki va noaniq topshirish",
            "Muammoni hal qilmaslik"
          ],
          exp: "Aniq vazifa taqsimoti mas'uliyatni qochishning oldini oladi."
        },
        {
          q: "Xo'jalik ehtiyojlari uchun mablag' yoki resurs cheklangan sharoitda ustuvorlikni qanday belgilaysiz?",
          right: "Avvalo xavfsizlik, sanitariya va o'quv jarayoniga bevosita ta'sir qiluvchi ehtiyojlarni birinchi o'ringa qo'yish",
          wrong: [
            "Eng ko'rinadigan, lekin zarur bo'lmagan narsaga mablag' sarflash",
            "Rejasiz va tasodifiy xarajat qilish",
            "Resurs cheklanganini bahona qilib umuman harakat qilmaslik"
          ],
          exp: "Xavfsizlik va ta'lim jarayonini birinchi o'ringa qo'yish eng oqilona ustuvorlikdir."
        },
        {
          q: "Maktab oshxonasi yoki bufeti faoliyatida tartib va sanitariya nazoratini qanday tashkil etasiz?",
          right: "Sanitariya qoidalari, mahsulot sifati va o'quvchilar navbatini muntazam nazorat qilib, kamchiliklarni darhol bartaraf etish",
          wrong: [
            "Oshxona ishiga umuman aralashmaslik",
            "Faqat shikoyat tushgandagina tekshirish",
            "Nazoratni faqat bir martalik ko'rik bilan cheklash"
          ],
          exp: "O'quvchilar salomatligi uchun oshxona va bufet nazorati doimiy bo'lishi shart."
        },
        {
          q: "Favqulodda vaziyat yoki kutilmagan texnik nosozlik yuz berganda rahbarning harakati qanday bo'lishi kerak?",
          right: "O'quvchilar va xodimlar xavfsizligini birinchi o'ringa qo'yib, tezkor va aniq harakat algoritmi bo'yicha ishlash",
          wrong: [
            "Sarosimaga tushib, aniq ko'rsatma bermaslik",
            "Xavfsizlik choralarini kechiktirish",
            "Mas'uliyatni boshqalarga ag'darish"
          ],
          exp: "Favqulodda holatda xavfsizlik, sovuqqonlik va tezkor qaror eng muhim omildir."
        },
        {
          q: "Xodimlar o'rtasida mehnat muhofazasi va xavfsizlik texnikasi yo'riqnomalarini amaliyotga qanday bog'laysiz?",
          right: "Quruq o'qish o'rniga amaliy ko'rsatma, mashg'ulot va ish joyida xavfsizlik qoidalariga rioya etishni tekshirish",
          wrong: [
            "Faqat jurnalga imzo qo'ydirish bilan cheklanish",
            "Yo'riqnomani faqat yangi kirganda bir marta aytish",
            "Xavfsizlik qoidalarini e'tiborsiz qoldirish"
          ],
          exp: "Amaliy ko'rsatma va muntazam tekshiruv baxtsiz hodisalarning oldini oladi."
        },
        {
          q: "Yangi o'quv yiliga maktabni tayyorlashda mas'uliyatni qanday taqsimlaysiz?",
          right: "Har bir yo'nalish (o'quv, tarbiya, xo'jalik, xavfsizlik) bo'yicha aniq vazifa, muddat va mas'ul shaxsni belgilab",
          wrong: [
            "Barcha ishlarni oxirgi haftaga qoldirish",
            "Mas'uliyatni aniq yozmaslik",
            "Faqat bitta o'rinbosarga barcha ishni yuklash"
          ],
          exp: "Aniq reja va mas'uliyat taqsimoti o'quv yilini o'z vaqtida va sifatli boshlashni ta'minlaydi."
        },
        {
          q: "Barcha xodimlar (pedagog ham, texnik xodim ham) o'zini jamoaning qadrli a'zosi deb his qilishi uchun nima qilasiz?",
          right: "Har bir mehnat turini hurmat qilish, xodimlarning fikrini eshitish va yutuqlarini munosib e'tirof etish",
          wrong: [
            "Xodimlarni 'yuqori' va 'past' toifaga ajratib munosabat qilish",
            "Faqat kamchiliklarni qayd etish",
            "Jamoaviy madaniyatga e'tibor bermaslik"
          ],
          exp: "Hurmat va e'tirof muhiti maktabda sog'lom va barqaror jamoa shakllantiradi."
        }
      ]
    };

    function generateLeader40Questions() {
      const topicsOrder = ["method", "teachers", "students", "staff"];
      const list = [];
      let qNum = 1;

      topicsOrder.forEach(topicKey => {
        const pool = LEADER_SCENARIO_BANK[topicKey] || [];
        for (let i = 0; i < 10; i++) {
          const item = pool[i % pool.length];
          const { options, correctIndex } = makeFourUniqueOptions(item.right, item.wrong);
          list.push({
            number: qNum,
            templateId: `leader40_${topicKey}_${i + 1}`,
            signature: `leader40_${topicKey}_${i + 1}_${randInt(1000, 9999)}`,
            subject: LEADER_TOPIC_META[topicKey].label,
            leaderTopic: topicKey,
            grade: state.category || "Maktab rahbari",
            difficulty: i < 5 ? "O'rta" : "Murakkab",
            points: 2.5,
            stage: "Rahbarlik testi",
            tag: `[Maktab rahbari · ${LEADER_TOPIC_META[topicKey].label} · 2.5 ball]`,
            text: item.q,
            svg: null,
            options,
            correctIndex,
            explanation: `${item.exp} (2.5 ball)`
          });
          qNum++;
        }
      });

      recordSeenSignatures(list);
      return list;
    }

    function analyzePrincipalLeadershipScore(questions, answersMap) {
      const totals = { method: 0, teachers: 0, students: 0, staff: 0 };
      const counts = { method: 0, teachers: 0, students: 0, staff: 0 };
      let correctTotal = 0;

      questions.forEach((q, idx) => {
        const tKey = q.leaderTopic || "method";
        counts[tKey] = (counts[tKey] || 0) + 1;
        if (answersMap[idx] === q.correctIndex) {
          correctTotal++;
          totals[tKey] = +(totals[tKey] + 2.5).toFixed(1);
        }
      });

      const totalScore = +(
        totals.method + totals.teachers + totals.students + totals.staff
      ).toFixed(1);

      const breakdown = ["method", "teachers", "students", "staff"].map(key => {
        const maxT = (counts[key] || 10) * 2.5;
        const sc = +totals[key].toFixed(1);
        const pct = maxT > 0 ? Math.round((sc / maxT) * 100) : 0;
        return {
          key,
          label: LEADER_TOPIC_META[key].label,
          score: sc,
          max: maxT,
          pct,
          strengthTip: LEADER_TOPIC_META[key].strengthTip,
          gapTip: LEADER_TOPIC_META[key].gapTip
        };
      });

      const sorted = [...breakdown].sort((a, b) => a.pct - b.pct);
      const weakest = sorted[0];
      const secondWeakest = sorted[1];
      const strongest = sorted[sorted.length - 1];

      let levelTitle = "";
      let levelBadgeClass = "";
      let aiOverview = "";
      let horizon30 = "";
      let horizon60 = "";
      let horizon90 = "";

      if (totalScore >= 85) {
        levelTitle = "Strategik transformatsion rahbar";
        levelBadgeClass = "bg-emerald-100 text-emerald-900 border-emerald-300";
        aiOverview = `AI tahlil xulosasi: ${totalScore} / 100.0 ball (${correctTotal}/40 to'g'ri). Siz ta'lim sifatini oshirishda ma'muriy bosim bilan birga tizimli tahlil, jamoa salohiyati va qo'llab-quvvatlovchi boshqaruvga tayanasiz.`;
        horizon30 = `${weakest.label} (${weakest.score}/${weakest.max} ball) yo'nalishida diagnostik xarita tuzing va pedagogik/xo'jalik jamoasi bilan aniq kelishuvlar o'rnating.`;
        horizon60 = `${strongest.label} (${strongest.score}/${strongest.max} ball) tajribasini boshqa yo'nalishlarga tatbiq eting va dars/jarayon kuzatuvlarini metodik rivojlanishga bog'lang.`;
        horizon90 = `Maktab ichida o'zaro o'rganish, mentorlik va choraklik tahlil tizimini barqaror an'anaga aylantirib, ta'lim sifati ko'rsatkichlarini mustahkamlang.`;
      } else if (totalScore >= 65) {
        levelTitle = "Barqaror operativ rahbar";
        levelBadgeClass = "bg-blue-100 text-blue-900 border-blue-300";
        aiOverview = `AI tahlil xulosasi: ${totalScore} / 100.0 ball (${correctTotal}/40 to'g'ri). Maktabdagi kundalik jarayonlarni ushlab tura olasiz, biroq ayrim boshqaruv holatlarida tahliliy chuqurlik va jamoani faol jalb etishni kuchaytirish lozim.`;
        horizon30 = `Eng past ko'rsatkichli "${weakest.label}" (${weakest.pct}%) yo'nalishida 2–3 ta tezkor amaliy qadamni belgilab, haftalik nazoratga oling.`;
        horizon60 = `"${secondWeakest.label}" (${secondWeakest.pct}%) bo'yicha suhbatlar, metodik yordam va jarayonlarni tartibga solish ishlarini yo'lga qo'ying.`;
        horizon90 = `Yakuniy chorak kesimida natijalarni solishtirib, boshqaruv qarorlarini faqat dalil va tahlilga asoslab qabul qilish madaniyatini kuchaytiring.`;
      } else if (totalScore >= 45) {
        levelTitle = "Reaktiv / o'tish bosqichidagi rahbar";
        levelBadgeClass = "bg-amber-100 text-amber-950 border-amber-300";
        aiOverview = `AI tahlil xulosasi: ${totalScore} / 100.0 ball (${correctTotal}/40 to'g'ri). Boshqaruvda ko'proq joriy vaziyatga javob berish ustunlik qilmoqda. Jarayonlarni oldindan rejalashtirish, metodik qo'llab-quvvatlash va jamoaviy muloqotni kuchaytirish muhim.`;
        horizon30 = `Mas'uliyat taqsimoti va kundalik nazorat ro'yxatlarini (checklist) aniq belgilab, "${weakest.label}" (${weakest.pct}%) bo'yicha tezkor reja tuzing.`;
        horizon60 = `O'qituvchilar, o'quvchilar va ishchi-xodimlar bilan ochiq uchrashuvlar o'tkazib, nizolar va bo'shliqlarning asl sabablarini bartaraf eting.`;
        horizon90 = `Dars sifati, metodik qo'llab-quvvatlash va maktab ichki muhitini muntazam monitoring qilish tizimini to'liq ishga tushiring.`;
      } else {
        levelTitle = "Shoshilinch metodik va boshqaruv ko'magiga muhtoj rahbar";
        levelBadgeClass = "bg-rose-100 text-rose-900 border-rose-300";
        aiOverview = `AI tahlil xulosasi: ${totalScore} / 100.0 ball (${correctTotal}/40 to'g'ri). Rahbarlik qarorlarida tizimlilik va pedagogik-boshqaruv yondashuvlarini mustahkamlash zarur. Metodik qo'llab-quvvatlash va aniq tartib-intizom algoritmlari tavsiya etiladi.`;
        horizon30 = `Tuman metodik xizmati va tajribali rahbarlar ko'magida "${weakest.label}" hamda "${secondWeakest.label}" yo'nalishlari bo'yicha ustuvor chora-tadbirlar rejasi tuzing.`;
        horizon60 = `Har bir bo'lim va xodimning vazifasini aniq belgilab, haftalik ishchi yig'ilishlar va diagnostik tahlillarni yo'lga qo'ying.`;
        horizon90 = `Maktabda ta'lim sifati, o'qituvchilar qo'llab-quvvatlovi va o'quvchi-xodimlar xavfsizligi bo'yicha barqaror boshqaruv tizimini shakllantiring.`;
      }

      const weakTopicsForGaps = breakdown
        .filter(b => b.pct < 75)
        .map(b => `${b.label} (${b.score}/${b.max} · ${b.pct}%)`);

      const gapsText =
        weakTopicsForGaps.length > 0
          ? `Rivojlantirilishi lozim bo'lgan rahbarlik yo'nalishlari: ${weakTopicsForGaps.join(", ")}`
          : "Barcha 4 rahbarlik yo'nalishida yuqori salohiyat (≥75%)";

      return {
        totalScore,
        correctTotal,
        levelTitle,
        levelBadgeClass,
        aiOverview,
        breakdown,
        weakest,
        strongest,
        horizon30,
        horizon60,
        horizon90,
        gapsText
      };
    }

    const FINNISH_MENTOR_TIPS = [
      "Finlyandiya tajribasida baholash jazolash emas, balki o'quvchi tafakkurini rivojlantirish vositasidir. Har bir diagramma savol shartidagi sonlar asosida chiziladi.",
      "Navoiy viloyati reytingida Karmana tumani (26 maktab) 76.1% umumiy ko‘rsatkich bilan 7-o‘rinni egallagan.",
      "Fanlar kesimida eng yuqori o‘rtacha ko‘rsatkich Chet tili (85.4%), Kimyo (81.0%) va Biologiya (80.6%) fanlarida qayd etildi.",
      "Maktab rahbari uchun 40 ta boshqaruv savoli har biri 2.5 balldan (jami 100 ball) baholanadi va AI salohiyat tahlili bilan tavsiya beriladi."
    ];

    const state = {
      schoolId: 1,
      role: "O'quvchi",
      userName: "",
      grade: "11-sinf",
      age: 17,
      category: "Oliy toifa",
      experience: 9,
      subject: "Matematika",
      currentStep: 1,
      activeModule: "workflow",
      tipIndex: 0,
      xp: 120,
      streak: 3,
      diagQuestions: [],
      diagAnswers: {},
      diagSubmitted: false,
      abitQuestions: [],
      abitAnswers: {},
      abitSubmitted: false,
      abitCombo: { mand: ["Ona tili va adabiyot", "Matematika", "Tarix"], main1: "Matematika", main2: "Fizika", targetUni: "" },
      teams: {
        1: [
          { name: "Karimov Sardor", grade: "11-sinf" },
          { name: "Rustamova Madina", grade: "11-sinf" },
          { name: "Tohirov Jasur", grade: "10-sinf" },
          { name: "Nazarova Sevinch", grade: "11-sinf" },
          { name: "Qodirov Bobur", grade: "10-sinf" }
        ],
        2: [
          { name: "Xamidova Nilufar", grade: "11-sinf" },
          { name: "Murodov Aziz", grade: "10-sinf" },
          { name: "Sobirova Zarina", grade: "11-sinf" },
          { name: "Ergashev Doston", grade: "11-sinf" },
          { name: "Aliyeva Dilnoza", grade: "10-sinf" }
        ]
      },
      teamScores: { 1: null, 2: null },
      contestQuestions: [],
      contestAnswers: {},
      contestSubmitted: false,
      rankingFilter: "all",
      regionalSortKey: "overall",
      selectedSubjectForRanking: "Chet tili",
      labTab: "vocab"
    };

    function isLeaderRole(role) {
      return role === "Maktab rahbari";
    }

    function isTeacherRole(role) {
      return role === "O'qituvchi";
    }

    function isStaffOrLeaderRole(role) {
      return role === "O'qituvchi" || role === "Maktab rahbari";
    }

    function isReducedPointSubject(subject) {
      return subject === "Musiqa madaniyati" || subject === "Jismoniy tarbiya";
    }

    function getTeacherPointsPerQuestion(subject) {
      return 2.5;
    }

    function getTeacherMaxScore(subject) {
      return 100.0;
    }

    function computeSafePercent(score, maxScore) {
      const s = Number(score);
      const m = Number(maxScore);
      if (!Number.isFinite(s) || !Number.isFinite(m) || m <= 0) return 0;
      return Math.max(0, Math.min(100, Math.round((s / m) * 100)));
    }

    function normalizeUserSlug(nameStr) {
      const cleaned = (nameStr || "default").trim().toLowerCase().replace(/[^a-z0-9\u0400-\u04ff]+/gi, "_");
      return cleaned || "default";
    }

    function getScopeProfileKey(schoolId = state.schoolId, role = state.role, userName = state.userName) {
      const roleSlug =
        role === "Maktab rahbari"
          ? "rahbar"
          : role === "O'qituvchi"
          ? "oqituvchi"
          : "oquvchi";
      const userSlug = normalizeUserSlug(userName);
      return `maktab_${Number(schoolId) || 1}__rol_${roleSlug}__foydalanuvchi_${userSlug}`;
    }

    function savePlatformState() {
      try {
        const scopeKey = getScopeProfileKey(state.schoolId, state.role, state.userName);
        const existingRaw = localStorage.getItem(STORAGE_KEYS.STATE);
        const store = existingRaw ? JSON.parse(existingRaw) : { profiles: {} };
        if (!store.profiles || typeof store.profiles !== "object") store.profiles = {};

        store.lastActive = {
          schoolId: state.schoolId,
          role: state.role,
          userName: state.userName,
          tipIndex: state.tipIndex,
          rankingFilter: state.rankingFilter,
          regionalSortKey: state.regionalSortKey,
          selectedSubjectForRanking: state.selectedSubjectForRanking,
          labTab: state.labTab
        };

        store.profiles[scopeKey] = {
          userName: state.userName,
          grade: state.grade,
          age: state.age,
          category: state.category,
          experience: state.experience,
          subject: state.subject,
          xp: state.xp,
          streak: state.streak,
          teams: state.teams,
          teamScores: state.teamScores
        };

        localStorage.setItem(STORAGE_KEYS.STATE, JSON.stringify(store));
      } catch (err) {}
    }

    function loadScopeProfileIntoState(schoolId, role, userName = "") {
      try {
        const raw = localStorage.getItem(STORAGE_KEYS.STATE);
        if (!raw) return;
        const store = JSON.parse(raw);
        if (store.lastActive) {
          if (typeof store.lastActive.tipIndex === "number") state.tipIndex = store.lastActive.tipIndex;
          if (store.lastActive.rankingFilter) state.rankingFilter = store.lastActive.rankingFilter;
          if (store.lastActive.regionalSortKey) state.regionalSortKey = store.lastActive.regionalSortKey;
          if (store.lastActive.selectedSubjectForRanking) state.selectedSubjectForRanking = store.lastActive.selectedSubjectForRanking;
          if (store.lastActive.labTab) state.labTab = store.lastActive.labTab;
        }
        const scopeKey = getScopeProfileKey(schoolId, role, userName);
        const prof = store.profiles && store.profiles[scopeKey];
        if (prof) {
          state.userName = prof.userName || userName || "";
          state.grade = prof.grade || "11-sinf";
          state.age = prof.age || 17;
          state.category = prof.category || (role === "Maktab rahbari" ? "Maktab direktori" : "Oliy toifa");
          state.experience = prof.experience || 9;
          state.subject = prof.subject || "Matematika";
          state.xp = typeof prof.xp === "number" ? prof.xp : 120;
          state.streak = typeof prof.streak === "number" ? prof.streak : 3;
          if (prof.teams) state.teams = prof.teams;
          if (prof.teamScores) state.teamScores = prof.teamScores;
        } else {
          state.userName = userName || "";
          if (role === "Maktab rahbari" && !state.category.includes("direktor")) {
            state.category = "Maktab direktori";
          } else if (role === "O'qituvchi" && state.category.includes("direktor")) {
            state.category = "Oliy toifa";
          }
          state.xp = 120;
          state.streak = 3;
          state.teamScores = { 1: null, 2: null };
        }
      } catch (err) {}
    }

    function loadInitialPlatformState() {
      try {
        const raw = localStorage.getItem(STORAGE_KEYS.STATE);
        if (!raw) return;
        const store = JSON.parse(raw);
        if (store.lastActive && store.lastActive.schoolId) {
          state.schoolId = Number(store.lastActive.schoolId) || 1;
          state.role = store.lastActive.role || "O'quvchi";
          state.userName = store.lastActive.userName || "";
        }
        loadScopeProfileIntoState(state.schoolId, state.role, state.userName);
      } catch (err) {}
    }

    function onWfProfileFieldChange() {
      state.userName = document.getElementById("wfNameInput").value.trim();
      state.grade = document.getElementById("wfGradeSelect").value;
      state.age = Number(document.getElementById("wfAgeInput").value) || 17;
      state.category = document.getElementById("wfCategorySelect").value;
      state.experience = Number(document.getElementById("wfExpInput").value) || 9;
      updateZuhraHeader();
      savePlatformState();
    }

    function randInt(min, max) {
      return Math.floor(Math.random() * (max - min + 1)) + min;
    }

    function pickOne(arr) {
      return arr[Math.floor(Math.random() * arr.length)];
    }

    function shuffleCopy(arr) {
      const copy = arr.slice();
      for (let i = copy.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1));
        [copy[i], copy[j]] = [copy[j], copy[i]];
      }
      return copy;
    }

    function makeFourUniqueOptions(correctAns, distractorList) {
      const cleanCorrect = String(correctAns).trim();
      const uniqueSet = new Set([cleanCorrect]);

      for (const item of shuffleCopy(distractorList)) {
        const candidate = String(item).trim();
        if (candidate && candidate !== "undefined" && candidate !== "NaN" && !uniqueSet.has(candidate)) {
          uniqueSet.add(candidate);
        }
        if (uniqueSet.size === 4) break;
      }

      let salt = 1;
      while (uniqueSet.size < 4 && salt < 40) {
        const fallback = `${cleanCorrect} (${salt})`;
        if (!uniqueSet.has(fallback)) uniqueSet.add(fallback);
        salt++;
      }

      const ordered = shuffleCopy(Array.from(uniqueSet));
      return {
        options: ordered,
        correctIndex: ordered.indexOf(cleanCorrect)
      };
    }

    let globalUsedSignaturesCache = new Set();

    function getSeenSignaturesSet() {
      const merged = new Set(globalUsedSignaturesCache);
      try {
        const local = JSON.parse(localStorage.getItem(STORAGE_KEYS.SEEN_SIGS) || "[]");
        if (Array.isArray(local)) local.forEach(s => merged.add(String(s)));
      } catch (err) {}
      return merged;
    }

    async function syncGlobalUsedSignaturesFromServer() {
      try {
        const res = await fetch(`/api/questions/used?user_id=${encodeURIComponent(getClientUserId())}`, {
          headers: getAuthHeaders()
        });
        if (res.ok) {
          const data = await res.json();
          if (Array.isArray(data.signatures)) {
            data.signatures.forEach(s => globalUsedSignaturesCache.add(String(s)));
          }
        }
      } catch (err) {}
      return getSeenSignaturesSet();
    }

    function recordSeenSignatures(questions) {
      const batch = [];
      try {
        const localSeen = new Set(JSON.parse(localStorage.getItem(STORAGE_KEYS.SEEN_SIGS) || "[]"));
        questions.forEach(q => {
          if (q.signature) {
            const sig = String(q.signature);
            localSeen.add(sig);
            globalUsedSignaturesCache.add(sig);
            batch.push(sig);
          }
        });
        localStorage.setItem(STORAGE_KEYS.SEEN_SIGS, JSON.stringify(Array.from(localSeen).slice(-5000)));
      } catch (err) {}
      if (batch.length > 0) {
        fetch("/api/questions/reserve", {
          method: "POST",
          headers: getAuthHeaders(),
          body: JSON.stringify({ signatures: batch, userId: getClientUserId() })
        }).catch(() => {});
      }
    }

    function buildCoupledVisualQuestion(subject, difficulty, pts, isStaffMode, stageBlock) {
      if (subject === "Fizika") {
        const pLow = randInt(100, 180);
        const pHigh = pLow + randInt(120, 240);
        const v1 = randInt(2, 4);
        const v2 = v1 + randInt(3, 6);
        const usefulWork = (pHigh - pLow) * (v2 - v1);
        const { options, correctIndex } = makeFourUniqueOptions(
          `${usefulWork} J`,
          [
            `${(pHigh + pLow) * (v2 - v1)} J`,
            `${Math.round(usefulWork / 2)} J`,
            `${usefulWork + 90} J`
          ]
        );

        const svg = `
          <svg viewBox="0 0 420 215" xmlns="http://www.w3.org/2000/svg">
            <rect x="0" y="0" width="420" height="215" rx="14" fill="#F8FAFC" stroke="#CBD5E1"/>
            <text x="16" y="22" font-size="11" font-weight="800" fill="#1E3A8A">p–V sikl diagrammasi (1 kPa · 1 L = 1 J)</text>
            <line x1="68" y1="175" x2="380" y2="175" stroke="#334155" stroke-width="2"/>
            <line x1="68" y1="175" x2="68" y2="34" stroke="#334155" stroke-width="2"/>
            <text x="360" y="194" font-size="11" font-weight="700">V (L)</text>
            <text x="16" y="42" font-size="11" font-weight="700">p (kPa)</text>
            <line x1="68" y1="62" x2="145" y2="62" stroke="#94A3B8" stroke-dasharray="4,3"/>
            <line x1="68" y1="132" x2="145" y2="132" stroke="#94A3B8" stroke-dasharray="4,3"/>
            <line x1="145" y1="132" x2="145" y2="175" stroke="#94A3B8" stroke-dasharray="4,3"/>
            <line x1="310" y1="132" x2="310" y2="175" stroke="#94A3B8" stroke-dasharray="4,3"/>
            <rect x="145" y="62" width="165" height="70" fill="#DBEAFE" fill-opacity="0.7" stroke="#1D4ED8" stroke-width="2.5"/>
            <text x="20" y="66" font-size="11" font-weight="800">${pHigh}</text>
            <text x="20" y="136" font-size="11" font-weight="800">${pLow}</text>
            <text x="140" y="192" font-size="11" font-weight="800">${v1}</text>
            <text x="305" y="192" font-size="11" font-weight="800">${v2}</text>
          </svg>`;

        return {
          templateId: `svg_phys_pv_${randInt(1, 999)}`,
          signature: `svg_pv_${pHigh}_${pLow}_${v1}_${v2}_${isStaffMode ? "t" : "s"}_${randInt(1, 9999)}`,
          subject,
          grade: isStaffMode ? state.category : `${state.grade} (${state.age} yosh)`,
          difficulty,
          points: pts,
          stage: stageBlock,
          tag: isStaffMode ? `[2026 ${state.role} · ${stageBlock} · Fizika]` : "[2026 BBA/DTM · Termodinamika]",
          text: isStaffMode
            ? `Chizmadagi p₁ = ${pHigh} kPa, p₂ = ${pLow} kPa, V₁ = ${v1} L va V₂ = ${v2} L ko'rsatkichlari asosida sikl ishi (${usefulWork} J) topiladi. Kasbiy kompetensiyani baholashda o'quvchilar kPa·L = J birlik bog'liqligini tushunishi uchun qaysi tahliliy bosqich eng muhim?`
            : `Rasmdagi p–V sikl diagrammasida p₁ = ${pHigh} kPa, p₂ = ${pLow} kPa, V₁ = ${v1} L va V₂ = ${v2} L berilgan. Sikl davomida bajarilgan foydali ishni (J) hisoblang.`,
          svg,
          options,
          correctIndex,
          explanation: `Sikl yuzi A = (p₁ − p₂)·(V₂ − V₁) = (${pHigh} − ${pLow})·(${v2} − ${v1}) = ${usefulWork} J (chunki 1 kPa · 1 L = 1 J).`
        };
      }

      if (subject === "Matematika") {
        const m = randInt(1, 4);
        const k = 3 * m;
        const b = randInt(2, 5);
        const area = m * b * b * b;
        const { options, correctIndex } = makeFourUniqueOptions(
          `${area}`,
          [`${k * b * b}`, `${area * 3}`, `${area + b + 2}`]
        );

        const svg = `
          <svg viewBox="0 0 420 215" xmlns="http://www.w3.org/2000/svg">
            <rect x="0" y="0" width="420" height="215" rx="14" fill="#F8FAFC" stroke="#CBD5E1"/>
            <text x="16" y="22" font-size="11" font-weight="800" fill="#1E3A8A">Shtrixlangan soha: y = ${k}x², x ∈ [0; ${b}]</text>
            <line x1="70" y1="178" x2="375" y2="178" stroke="#334155" stroke-width="2"/>
            <line x1="92" y1="190" x2="92" y2="34" stroke="#334155" stroke-width="2"/>
            <path d="M 92 178 Q 185 168 275 56 L 275 178 Z" fill="#93C5FD" fill-opacity="0.65" stroke="#1D4ED8" stroke-width="2"/>
            <path d="M 92 178 Q 185 168 275 56" fill="none" stroke="#1D4ED8" stroke-width="3"/>
            <text x="76" y="194" font-size="11" font-weight="700">0</text>
            <text x="268" y="194" font-size="11" font-weight="800">x = ${b}</text>
            <text x="282" y="54" font-size="11" font-weight="800" fill="#1D4ED8">y = ${k}x²</text>
          </svg>`;

        return {
          templateId: `svg_math_integral_${randInt(1, 999)}`,
          signature: `svg_int_${k}_${b}_${isStaffMode ? "t" : "s"}_${randInt(1, 9999)}`,
          subject,
          grade: isStaffMode ? state.category : `${state.grade} (${state.age} yosh)`,
          difficulty,
          points: pts,
          stage: stageBlock,
          tag: isStaffMode ? `[2026 ${state.role} · ${stageBlock} · Matematika]` : "[2026 BBA/DTM · Integral]",
          text: `Chizmada tasvirlangan y = ${k}x² egri chiziq, OX o'qi va x = ${b} chiziq bilan chegaralangan bo'yalgan soha yuzini toping.`,
          svg,
          options,
          correctIndex,
          explanation: `S = ∫₀^${b} ${k}x² dx = [${m}x³]₀^${b} = ${m} · ${b}³ = ${area}.`
        };
      }

      const items = [
        { label: "A", val: randInt(25, 45) },
        { label: "B", val: randInt(50, 75) },
        { label: "C", val: randInt(30, 60) },
        { label: "D", val: randInt(65, 90) }
      ];
      const sumAll = items.reduce((acc, x) => acc + x.val, 0);
      const { options, correctIndex } = makeFourUniqueOptions(
        `${sumAll}`,
        [`${sumAll - items[0].val}`, `${sumAll + items[1].val}`, `${Math.round(sumAll / 2)}`]
      );

      const svg = `
        <svg viewBox="0 0 420 205" xmlns="http://www.w3.org/2000/svg">
          <rect x="0" y="0" width="420" height="205" rx="14" fill="#F8FAFC" stroke="#CBD5E1"/>
          <text x="16" y="22" font-size="11" font-weight="800" fill="#1E3A8A">${subject} — Ko'rsatkichlar diagrammasi</text>
          ${items.map((it, idx) => {
            const x = 45 + idx * 90;
            const h = Math.round(it.val * 1.1);
            const y = 165 - h;
            return `
              <rect x="${x}" y="${y}" width="48" height="${h}" rx="6" fill="#2563EB"/>
              <text x="${x + 12}" y="${y - 6}" font-size="11" font-weight="800">${it.val}</text>
              <text x="${x + 19}" y="184" font-size="11" font-weight="800">${it.label}</text>
            `;
          }).join("")}
        </svg>`;

      return {
        templateId: `svg_gen_${subject}_${randInt(1, 999)}`,
        signature: `svg_${subject}_${items.map(i => i.val).join("_")}_${isStaffMode ? "t" : "s"}_${randInt(1, 9999)}`,
        subject,
        grade: isStaffMode ? state.category : `${state.grade} (${state.age} yosh)`,
        difficulty,
        points: pts,
        stage: stageBlock,
        tag: isStaffMode ? `[2026 ${state.role} · ${stageBlock} · ${subject}]` : `[2026 BBA/DTM · ${subject}]`,
        text: `Diagrammadagi A (${items[0].val}), B (${items[1].val}), C (${items[2].val}) va D (${items[3].val}) ko'rsatkichlarining umumiy yig'indisini toping.`,
        svg,
        options,
        correctIndex,
        explanation: `Yig'indi = ${items[0].val} + ${items[1].val} + ${items[2].val} + ${items[3].val} = ${sumAll}.`
      };
    }

    // 11-SINF / DTM / BBA DARAJASIDAGI KO'P BOSQICHLI VA TABAQALASHTIRILGAN SAVOLLAR BAZASI
    // Avval ASOSIY BLOK fanlari (Ona tili va adabiyot, Matematika, Tarix), so'ng TANLOV fanlari.
    const SUBJECT_SHABLONLAR = {
      "Matematika": [
        // 1. Oddiy: chiziqli / kvadrat tenglama va progressiya
        () => {
          const a1 = randInt(4, 15), d = randInt(3, 9), n = randInt(10, 22);
          const an = a1 + (n - 1) * d;
          const sn = ((a1 + an) * n) / 2;
          return {
            level: "Oddiy", topic: "Arifmetik progressiya yig'indisi",
            text: `Arifmetik progressiyada a₁ = ${a1} va ayirma d = ${d}. Uning dastlabki ${n} ta hadi yig'indisi (S_${n}) ni toping.`,
            ans: `${sn}`, wrong: [`${an}`, `${sn + d * n}`, `${sn - a1 * 2}`],
            exp: `a_${n} = ${a1} + ${n - 1}·${d} = ${an}. S_${n} = (${a1} + ${an})·${n}/2 = ${sn}.`
          };
        },
        () => {
          const a = randInt(2, 7), b = randInt(3, 12), c = randInt(5, 25);
          const k = randInt(12, 45);
          const pct = pickOne([15, 20, 25, 30, 40]);
          const orig = k * 20;
          const inc = Math.round(orig * (1 + pct / 100));
          const dec = Math.round(inc * (1 - pct / 100));
          return {
            level: "Oddiy", topic: "Foizlar va ketma-ket o'zgarish",
            text: `Mahsulot narxi ${orig} ming so'm edi. Avval ${pct}% ga oshirilib, so'ng yangi narx ${pct}% ga tushirildi. Yakuniy narxni (ming so'm) toping.`,
            ans: `${dec}`, wrong: [`${orig}`, `${inc}`, `${orig - pct * 2}`],
            exp: `Oshgach: ${inc}. Tushgach: ${inc} · (1 − ${pct}/100) = ${dec} ming so'm.`
          };
        },
        // 2. O'rta: logarifm, trigonometriya, Viyet, hosila
        () => {
          const base = pickOne([2, 3, 5]);
          const p1 = randInt(2, 5), p2 = randInt(1, 3);
          const x = Math.pow(base, p1), y = Math.pow(base, p2);
          const ans = p1 + p2 - 1;
          return {
            level: "O'rta", topic: "Logarifmik ifodalar",
            text: `log_${base}(${x}) + log_${base}(${y}) − log_${base}(${base}) ifodaning qiymatini hisoblang.`,
            ans: `${ans}`, wrong: [`${p1 + p2}`, `${p1 * p2}`, `${Math.abs(p1 - p2)}`],
            exp: `log_${base}(${x})=${p1}, log_${base}(${y})=${p2}, log_${base}(${base})=1 ⇒ ${p1}+${p2}−1 = ${ans}.`
          };
        },
        () => {
          const k = randInt(2, 6), x0 = randInt(1, 4), b = randInt(1, 9);
          const y0 = k * x0 * x0 + b * x0 - 4;
          const m = 2 * k * x0 + b;
          const sum = y0 + m;
          return {
            level: "O'rta", topic: "Hosila va urinma tenglamasi",
            text: `f(x) = ${k}x² + ${b}x − 4 funksiyaga x₀ = ${x0} nuqtada urinma o'tkazilgan. f(x₀) + f'(x₀) qiymatini toping.`,
            ans: `${sum}`, wrong: [`${m}`, `${y0}`, `${sum + k}`],
            exp: `f(${x0}) = ${y0}, f'(${x0}) = 2·${k}·${x0} + ${b} = ${m}. Yig'indi = ${sum}.`
          };
        },
        () => {
          const x1 = randInt(2, 7), x2 = x1 + randInt(2, 6);
          const b = -(x1 + x2), c = x1 * x2;
          const ans = x1 * x1 * x2 + x1 * x2 * x2;
          return {
            level: "O'rta", topic: "Viyet teoremasi (kubik kombinatsiya)",
            text: `x² ${b}x + ${c} = 0 tenglamaning ildizlari x₁ va x₂ bo'lsa, x₁²x₂ + x₁x₂² qiymatini toping.`,
            ans: `${ans}`, wrong: [`${x1 * x2}`, `${(x1 + x2) * 2}`, `${ans + c}`],
            exp: `x₁+x₂ = ${-b}, x₁x₂ = ${c}. x₁x₂(x₁+x₂) = ${c}·${-b} = ${ans}.`
          };
        },
        () => {
          const num = pickOne([1, 2, 3, 4]);
          const q = pickOne([
            { txt: `2·sin²(${num}x) + 2·cos²(${num}x) + ${num + 3}`, ans: `${num + 5}`, exp: "sin²α + cos²α = 1 ⇒ 2·1 + " + (num + 3) + " = " + (num + 5) },
            { txt: `tg(45°) + ${num}·cos(60°)·2`, ans: `${num + 1}`, exp: "tg45° = 1, cos60° = 0.5 ⇒ 1 + " + num + " = " + (num + 1) },
            { txt: `${num * 2}·sin(30°) + cos(0°) + ${num}`, ans: `${num * 2 + 1}`, exp: "sin30° = 0.5, cos0° = 1 ⇒ " + num + " + 1 + " + num + " = " + (num * 2 + 1) }
          ]);
          return {
            level: "O'rta", topic: "Trigonometriya",
            text: `Ifodaning qiymatini toping: ${q.txt}.`,
            ans: q.ans, wrong: [`${Number(q.ans) + 2}`, `${Number(q.ans) - 1}`, `${Number(q.ans) * 2}`],
            exp: q.exp
          };
        },
        // 3. Murakkab: integral, kombinatorika, geometriya/stereometriya, parametrli tenglama
        () => {
          const a = randInt(1, 3), b = randInt(2, 5), d = randInt(1, 4);
          // ∫_0^b (3ax² + 2dx) dx = ab³ + db²
          const val = a * b * b * b + d * b * b;
          return {
            level: "Murakkab", topic: "Aniq integral",
            text: `∫₀^${b} (${3 * a}x² + ${2 * d}x) dx aniq integralning qiymatini hisoblang.`,
            ans: `${val}`, wrong: [`${val + b * b}`, `${3 * a * b * b + 2 * d * b}`, `${Math.round(val / 2)}`],
            exp: `Boshlang'ich funksiya F(x) = ${a}x³ + ${d}x². F(${b}) − F(0) = ${a}·${b}³ + ${d}·${b}² = ${val}.`
          };
        },
        () => {
          const n = randInt(6, 10), k = randInt(2, 3);
          const fact = x => { let r = 1; for (let i = 2; i <= x; i++) r *= i; return r; };
          const comb = fact(n) / (fact(k) * fact(n - k));
          return {
            level: "Murakkab", topic: "Kombinatorika (C_n^k)",
            text: `Sinfda ${n} nafar nomzod bor. Ulardan tartibsiz ravishda ${k} nafar vakilni nechta usulda tanlash mumkin?`,
            ans: `${comb}`, wrong: [`${comb * k}`, `${n * k}`, `${comb + n}`],
            exp: `C(${n},${k}) = ${n}! / (${k}!·${n - k}!) = ${comb}.`
          };
        },
        () => {
          const r = randInt(3, 8), h = randInt(5, 12);
          const volCoeff = r * r * h; // V = π r² h
          return {
            level: "Murakkab", topic: "Stereometriya · Silindr",
            text: `Asosining radiusi R = ${r} sm, balandligi H = ${h} sm bo'lgan silindrning hajmini (V/π ko'rinishida, sm³) toping.`,
            ans: `${volCoeff}`, wrong: [`${2 * r * h}`, `${Math.round(volCoeff / 3)}`, `${volCoeff + r * r}`],
            exp: `V = πR²H = π·${r}²·${h} = ${volCoeff}π ⇒ V/π = ${volCoeff}.`
          };
        },
        () => {
          const m = randInt(2, 6);
          // x² - 2mx + (m² - 1) = 0 -> diskriminant > 0; k = 2m
          const b1 = randInt(2, 5), q = randInt(2, 3);
          const s4 = b1 * (Math.pow(q, 4) - 1) / (q - 1);
          return {
            level: "Murakkab", topic: "Geometrik progressiya (S₄)",
            text: `Geometrik progressiyada b₁ = ${b1}, maxraj q = ${q}. Dastlabki 4 ta hadi yig'indisini (S₄) toping.`,
            ans: `${s4}`, wrong: [`${b1 * Math.pow(q, 4)}`, `${s4 - b1}`, `${s4 + b1 * q}`],
            exp: `S₄ = b₁(q⁴ − 1)/(q − 1) = ${b1}·(${Math.pow(q, 4)} − 1)/(${q - 1}) = ${s4}.`
          };
        },
        () => {
          const p = randInt(2, 7), r = randInt(1, 5);
          // |x - p| = r ildizlari yig'indisi = 2p, ko'paytmasi = p² - r²
          const prod = (p + r) * (p - r);
          return {
            level: "Murakkab", topic: "Modulli tenglama",
            text: `|x − ${p}| = ${r} tenglamaning barcha haqiqiy ildizlari ko'paytmasini toping.`,
            ans: `${prod}`, wrong: [`${2 * p}`, `${p * p}`, `${prod + r * 2}`],
            exp: `Ildizlar: x₁ = ${p + r}, x₂ = ${p - r}. Ko'paytmasi = ${prod}.`
          };
        },
        () => {
          const red = randInt(3, 7), blue = randInt(4, 9);
          const tot = red + blue;
          const gcd = (a, b) => b ? gcd(b, a % b) : a;
          const g = gcd(red, tot);
          return {
            level: "Murakkab", topic: "Ehtimollar nazariyasi",
            text: `Qutida ${red} ta qizil va ${blue} ta ko'k shar bor. Tasodifiy olingan 1 ta sharning qizil bo'lish ehtimolini qisqarmas kasr ko'rinishida toping.`,
            ans: `${red / g}/${tot / g}`, wrong: [`${blue / gcd(blue, tot)}/${tot / gcd(blue, tot)}`, `${red}/${blue}`, `1/${tot}`],
            exp: `P = ${red} / (${red} + ${blue}) = ${red}/${tot} = ${red / g}/${tot / g}.`
          };
        },
        () => {
          const a = randInt(2, 6), b = randInt(1, 9), c = randInt(1, 10), x0 = randInt(1, 5);
          const fPrime = 2 * a * x0 + b;
          return {
            level: "Murakkab", topic: "Matematik analiz · Hosila",
            text: `f(x) = ${a}x² + ${b}x + ${c} funksiyaning x₀ = ${x0} nuqtadagi hosilasini f'(x₀) toping.`,
            ans: `${fPrime}`,
            wrong: [`${a * x0 * x0 + b * x0 + c}`, `${a * x0 + b}`, `${fPrime + b}`],
            exp: `f'(x) = ${2 * a}x + ${b}, shuning uchun f'(${x0}) = ${2 * a}·${x0} + ${b} = ${fPrime}.`
          };
        },
        () => {
          const k = randInt(1, 4), b = randInt(1, 5), n = randInt(2, 4);
          // ∫_0^n (3k x² + 2b x) dx = k n³ + b n²
          const val = k * n * n * n + b * n * n;
          return {
            level: "Murakkab", topic: "Matematik analiz · Aniq integral",
            text: `∫₀^${n} (${3 * k}x² + ${2 * b}x) dx aniq integralning qiymatini toping.`,
            ans: `${val}`,
            wrong: [`${val - b * n}`, `${3 * k * n * n + 2 * b * n}`, `${val + k * n}`],
            exp: `Boshlang'ich funksiya F(x) = ${k}x³ + ${b}x². F(${n}) − F(0) = ${k}·${n}³ + ${b}·${n}² = ${val}.`
          };
        },
        () => {
          const triples = [
            { s: "3/5", c: "4/5", t: "3/4", ct: "4/3" },
            { s: "5/13", c: "12/13", t: "5/12", ct: "12/5" },
            { s: "8/17", c: "15/17", t: "8/15", ct: "15/8" },
            { s: "7/25", c: "24/25", t: "7/24", ct: "24/7" }
          ];
          const tr = pickOne(triples);
          return {
            level: "O'rta", topic: "Trigonometriya · Asosiy ayniyatlar",
            text: `Agar α ∈ (0; π/2) va sin α = ${tr.s} bo'lsa, tg α ning qiymatini toping.`,
            ans: tr.t,
            wrong: [tr.ct, tr.c, tr.s],
            exp: `cos α = √(1 − sin²α) = ${tr.c}, demak tg α = sin α / cos α = ${tr.t}.`
          };
        },
        () => {
          const r = randInt(3, 8), b = randInt(4, 9);
          const total = r + b;
          // gcd helper
          const gcd = (x, y) => (y === 0 ? x : gcd(y, x % y));
          const g = gcd(r, total);
          const num = r / g, den = total / g;
          const g2 = gcd(b, total);
          return {
            level: "O'rta", topic: "Ehtimollar nazariyasi",
            text: `Qutida ${r} ta qizil va ${b} ta ko'k shar bor. Tavakkaliga bitta shar olinganda uning qizil bo'lish ehtimolini (qisqarmas kasr ko'rinishida) toping.`,
            ans: `${num}/${den}`,
            wrong: [`${b / g2}/${total / g2}`, `${r}/${b}`, `${num}/${den + 1}`],
            exp: `Jami sharlar soni ${total} ta. Qizil chiqish ehtimoli P = ${r}/${total} = ${num}/${den}.`
          };
        },
        () => {
          const h = randInt(-3, 3);
          const k = randInt(-4, 4);
          const a = pickOne([1, -1, 2]);
          const xTest = h + pickOne([-2, 2, 3]);
          const yTest = a * (xTest - h) * (xTest - h) + k;
          // SVG coordinate plane
          const cx = 160, cy = 110, sc = 18;
          const pts = [];
          for (let dx = -4; dx <= 4; dx += 0.25) {
            const x = h + dx;
            const y = a * dx * dx + k;
            const sx = cx + x * sc;
            const sy = cy - y * sc;
            if (sy >= 8 && sy <= 212 && sx >= 15 && sx <= 305) pts.push(`${sx.toFixed(1)},${sy.toFixed(1)}`);
          }
          const vx = cx + h * sc, vy = cy - k * sc;
          const svg = `<svg viewBox="0 0 320 220" xmlns="http://www.w3.org/2000/svg">
            <rect x="0" y="0" width="320" height="220" rx="12" fill="#f8fafc"/>
            <g stroke="#e2e8f0" stroke-width="1">
              <line x1="20" y1="${cy}" x2="300" y2="${cy}" stroke="#64748b" stroke-width="1.5"/>
              <line x1="${cx}" y1="15" x2="${cx}" y2="205" stroke="#64748b" stroke-width="1.5"/>
            </g>
            <text x="303" y="${cy + 4}" font-size="11" fill="#334155" font-weight="bold">x</text>
            <text x="${cx + 5}" y="18" font-size="11" fill="#334155" font-weight="bold">y</text>
            <polyline fill="none" stroke="#2563eb" stroke-width="2.5" points="${pts.join(" ")}"/>
            <circle cx="${vx}" cy="${vy}" r="4.5" fill="#dc2626"/>
            <text x="${Math.min(240, vx + 7)}" y="${Math.max(22, vy - 6)}" font-size="10.5" fill="#991b1b" font-weight="bold">V(${h}; ${k})</text>
            <text x="16" y="20" font-size="10" fill="#1e3a8a" font-weight="bold">a = ${a}</text>
          </svg>`;
          return {
            level: "Murakkab", topic: "Funksiya grafigi · Parabola tahlili",
            text: `Chizmada uchi V(${h}; ${k}) bo'lgan y = a(x − h)² + k parabola tasvirlangan (a = ${a}). Grafikning x = ${xTest} nuqtadagi ordinatasini (y qiymatini) toping.`,
            svg,
            ans: `${yTest}`,
            wrong: [`${yTest + a * 2}`, `${a * xTest * xTest + k}`, `${yTest - 2}`],
            exp: `Parabola tenglamasi: y = ${a}(x − (${h}))² + (${k}). x = ${xTest} qo'yilsa: y = ${a}·(${xTest - h})² + (${k}) = ${yTest}.`
          };
        },
        () => {
          const triples = [[6, 8, 10], [5, 12, 13], [9, 12, 15], [8, 15, 17], [12, 16, 20]];
          const [a, b, c] = pickOne(triples);
          const area = (a * b) / 2;
          const perim = a + b + c;
          const svg = `<svg viewBox="0 0 320 200" xmlns="http://www.w3.org/2000/svg">
            <rect x="0" y="0" width="320" height="200" rx="12" fill="#f8fafc"/>
            <polygon points="75,160 235,160 75,45" fill="#dbeafe" stroke="#1d4ed8" stroke-width="2.5"/>
            <rect x="75" y="144" width="16" height="16" fill="none" stroke="#1d4ed8" stroke-width="1.5"/>
            <text x="148" y="178" font-size="12" fill="#0f172a" font-weight="bold">b = ${b} sm</text>
            <text x="20" y="108" font-size="12" fill="#0f172a" font-weight="bold">a = ${a} sm</text>
            <text x="165" y="96" font-size="12" fill="#dc2626" font-weight="bold">c = ?</text>
          </svg>`;
          return {
            level: "O'rta", topic: "Geometriya · Chizma tahlili (Pifagor + Yuza)",
            text: `Chizmadagi to'g'ri burchakli uchburchakning katetlari a = ${a} sm va b = ${b} sm. Uchburchakning perimetri (P) va yuzasini (S) toping.`,
            svg,
            ans: `P = ${perim} sm, S = ${area} sm²`,
            wrong: [`P = ${perim + 2} sm, S = ${area} sm²`, `P = ${perim} sm, S = ${a * b} sm²`, `P = ${a + b} sm, S = ${area} sm²`],
            exp: `Gipotenuza c = √(${a}² + ${b}²) = ${c} sm. P = ${a} + ${b} + ${c} = ${perim} sm, S = (${a}·${b})/2 = ${area} sm².`
          };
        },
        () => {
          const vals = [randInt(20, 45), randInt(35, 65), randInt(25, 55), randInt(40, 75)];
          const labels = ["I chorak", "II chorak", "III chorak", "IV chorak"];
          const total = vals.reduce((s, x) => s + x, 0);
          const avg = +(total / 4).toFixed(1);
          const maxH = 120;
          const bars = vals.map((v, i) => {
            const h = Math.round((v / 80) * maxH);
            const x = 52 + i * 62;
            const y = 160 - h;
            return `<rect x="${x}" y="${y}" width="38" height="${h}" rx="4" fill="${i === 3 ? '#16a34a' : '#2563eb'}"/>
              <text x="${x + 19}" y="${y - 5}" text-anchor="middle" font-size="11" font-weight="bold" fill="#0f172a">${v}</text>
              <text x="${x + 19}" y="178" text-anchor="middle" font-size="9.5" fill="#475569">${labels[i]}</text>`;
          }).join("");
          const svg = `<svg viewBox="0 0 320 200" xmlns="http://www.w3.org/2000/svg">
            <rect x="0" y="0" width="320" height="200" rx="12" fill="#f8fafc"/>
            <line x1="36" y1="160" x2="296" y2="160" stroke="#64748b" stroke-width="1.5"/>
            <line x1="36" y1="28" x2="36" y2="160" stroke="#64748b" stroke-width="1.5"/>
            ${bars}
            <text x="160" y="20" text-anchor="middle" font-size="11" font-weight="bold" fill="#1e3a8a">Choraklar bo'yicha o'rtacha ball/natija</text>
          </svg>`;
          return {
            level: "O'rta", topic: "Statistika · Ustunli diagramma tahlili",
            text: `Diagrammada maktab jamoasining 4 ta chorakda olgan ballari berilgan. Jami ball va choraklar bo'yicha o'rtacha arifmetik qiymatni toping.`,
            svg,
            ans: `Jami ${total}, o'rtacha ${avg}`,
            wrong: [`Jami ${total}, o'rtacha ${+(avg + 2.5).toFixed(1)}`, `Jami ${total + 10}, o'rtacha ${avg}`, `Jami ${total - 5}, o'rtacha ${+(avg - 1.5).toFixed(1)}`],
            exp: `Jami = ${vals.join(" + ")} = ${total}. O'rtacha = ${total} / 4 = ${avg}.`
          };
        },
        () => {
          const v1 = randInt(40, 70), v2 = randInt(50, 80);
          const tMeet = randInt(2, 4);
          const s = (v1 + v2) * tMeet;
          const tAlone = +(s / v1).toFixed(1);
          return {
            level: "Murakkab", topic: "Ko'p bosqichli matnli masala · Harakat",
            text: `Ikki shahar orasidan bir vaqtda bir-biriga qarab ${v1} km/soat va ${v2} km/soat tezlik bilan ikki avtomobil yo'lga chiqib, ${tMeet} soatdan keyin uchrashdi. Birinchi avtomobil butun yo'lni yolg'iz o'zi necha soatda bosib o'tadi?`,
            ans: `${tAlone} soat`,
            wrong: [`${+(s / v2).toFixed(1)} soat`, `${tMeet * 2} soat`, `${+(tAlone + 1.5).toFixed(1)} soat`],
            exp: `1-qadam: S = (${v1} + ${v2}) · ${tMeet} = ${s} km. 2-qadam: t₁ = ${s} / ${v1} ≈ ${tAlone} soat.`
          };
        }
      ],
      "Ona tili va adabiyot": [
        () => {
          const item = pickOne([
            { w: "boshqargan", t: "sifatdosh (fe'l shakli)" },
            { w: "kulib", t: "ravishdosh (fe'l shakli)" },
            { w: "o'qish", t: "harakat nomi (fe'l shakli)" },
            { w: "mehnatsevar", t: "yasama sifat" },
            { w: "bilimdon", t: "yasama sifat" },
            { w: "donolik", t: "mavhum ot" },
            { w: "ezgulik", t: "mavhum ot" },
            { w: "birdan", t: "holat ravishi" },
            { w: "darhol", t: "payt ravishi" },
            { w: "avval", t: "payt ravishi" },
            { w: "tushunmoq", t: "o'timli fe'l" },
            { w: "kuzatmoq", t: "o'timli fe'l" },
            { w: "albatta", t: "modal so'z" },
            { w: "balki", t: "modal so'z" },
            { w: "uchun", t: "ko'makchi" },
            { w: "sayin", t: "ko'makchi" },
            { w: "hatto", t: "yuklama" },
            { w: "faqat", t: "yuklama" },
            { w: "sharaq-shuruq", t: "taqlid so'z" },
            { w: "qirs-qirs", t: "taqlid so'z" }
          ]);
          return {
            level: "Oddiy", topic: "Morfologiya va so'z turkumlari",
            text: `"${item.w}" so'zining grammatik xususiyati to'g'ri ko'rsatilgan qatorni toping.`,
            ans: item.t,
            wrong: shuffleCopy(["tub ot", "modal so'z", "ko'makchi", "taqlid so'z", "yuklama", "yasama sifat", "o'timli fe'l", "mavhum ot", "payt ravishi"]).filter(x => x !== item.t).slice(0, 3),
            exp: `"${item.w}" grammatik jihatdan ${item.t} hisoblanadi.`
          };
        },
        () => {
          const item = pickOne([
            { w: "Xushxabar", ok: "qo'shma so'z qo'shib yoziladi", bad: ["Xush xabar", "Xush-xabar", "Hushxabar"] },
            { w: "Ma'naviyat", ok: "tutuq belgisi to'g'ri qo'yilgan", bad: ["Manaviyat", "Ma'naviat", "Maanaviyat"] },
            { w: "Muvaffaqiyat", ok: "ikki 'f' va 'q' to'g'ri", bad: ["Muvofaqiyat", "Muvaffaqiat", "Muvoffaqiyat"] },
            { w: "Taassurot", ok: "ikki 'a' va ikki 's' to'g'ri", bad: ["Tasurot", "Taasurot", "Taassurat"] },
            { w: "Mas'uliyat", ok: "tutuq belgisi to'g'ri qo'yilgan", bad: ["Masuliyat", "Mas'ulyat", "Massuliyat"] },
            { w: "E'tirof", ok: "tutuq belgisi to'g'ri qo'yilgan", bad: ["Etirof", "E'tirof'", "Eterof"] },
            { w: "Tadqiqot", ok: "'d' va 'q' harflari to'g'ri", bad: ["Tatqiqot", "Tadqiqat", "Tatqiqat"] },
            { w: "Mutolaa", ok: "oxirida ikki 'a' to'g'ri", bad: ["Mutola", "Mutolaha", "Mutoola"] },
            { w: "Hukumat", ok: "'h' va 'u' to'g'ri", bad: ["Xukumat", "Hukmat", "Xukmat"] },
            { w: "Xulosa", ok: "'x' va 'u' to'g'ri", bad: ["Hulosa", "Xulasa", "Hulasa"] },
            { w: "Sa'y-harakat", ok: "chiziqcha va tutuq belgisi to'g'ri", bad: ["Say harakat", "Sa'y harakat", "Say-xarakat"] },
            { w: "Tabiiy", ok: "ikki 'i' to'g'ri yozilgan", bad: ["Tabiy", "Tabi'iy", "Tabiey"] },
            { w: "Muammo", ok: "ikki 'm' to'g'ri yozilgan", bad: ["Muamo", "Muoammo", "Muammo'"] },
            { w: "Tashkilot", ok: "asos va qo'shimcha to'g'ri", bad: ["Tashkilat", "Tashqilot", "Toshkilot"] },
            { w: "Adabiyotshunos", ok: "qo'shib yozilishi to'g'ri", bad: ["Adabiyot shunos", "Adabiotshunos", "Adabiyot-shunos"] }
          ]);
          return {
            level: "Oddiy", topic: "Imlo qoidalari (DTM)",
            text: `Adabiy imlo me'yoriga ko'ra qaysi variant to'g'ri yozilgan?`,
            ans: `${item.w} (${item.ok})`,
            wrong: item.bad.map(b => `${b}`),
            exp: `O'zbek adabiy tili imlo qoidasiga ko'ra "${item.w}" shakli to'g'ri: ${item.ok}.`
          };
        },
        () => {
          const item = pickOne([
            { ex: "O'qituvchining so'zlari hammani o'ylantirib qo'ydi.", target: "O'qituvchining", ans: "Qaratqichli aniqlovchi" },
            { ex: "Bog'dagi gullar ifor taratmoqda.", target: "Bog'dagi", ans: "Sifatlovchi aniqlovchi" },
            { ex: "U kitobni mehr bilan o'qidi.", target: "mehr bilan", ans: "Ravish holi" },
            { ex: "Karmana tumanidan kelgan o'quvchilar g'olib bo'ldi.", target: "Karmana tumanidan kelgan", ans: "Sifatlovchi aniqlovchi (o'ram)" },
            { ex: "Ertaga barcha maktablarda yakuniy sinov boshlanadi.", target: "Ertaga", ans: "Payt holi" },
            { ex: "Yangi bino shahar markazida qad rostladi.", target: "shahar markazida", ans: "O'rin holi" },
            { ex: "Ustoz, bu masalani yana bir bor tushuntiring.", target: "Ustoz", ans: "Undalma (gap bo'lagi emas)" },
            { ex: "Shubhasiz, bu qaror ta'lim sifatini oshiradi.", target: "Shubhasiz", ans: "Kirish so'z (gap bo'lagi emas)" },
            { ex: "Biz kelajagimiz uchun bilimli bo'lishimiz kerak.", target: "kelajagimiz uchun", ans: "Maqsad holi" },
            { ex: "Kitobni ehtiyotkorlik bilan javonga qo'ydi.", target: "Kitobni", ans: "Vositasiz to'ldiruvchi" }
          ]);
          return {
            level: "O'rta", topic: "Sintaksis · Gap bo'laklari",
            text: `"${item.ex}" gapida "${item.target}" birligi qanday sintaktik vazifada kelgan?`,
            ans: item.ans,
            wrong: shuffleCopy(["Kesim", "Ega", "Vositasiz to'ldiruvchi", "Ravish holi", "Payt holi", "O'rin holi", "Qaratqichli aniqlovchi", "Undalma (gap bo'lagi emas)"]).filter(x => x !== item.ans).slice(0, 3),
            exp: `"${item.target}" gapda "${item.ans}" vazifasini bajaradi.`
          };
        },
        () => {
          const item = pickOne([
            { ex: "Kimki mehnat qilsa, u albatta muvaffaqiyatga erishadi.", ans: "Ega ergash gapli qo'shma gap" },
            { ex: "Qor yog'gani uchun yo'llar sirpanchiq edi.", ans: "Sabab ergash gapli qo'shma gap" },
            { ex: "Agar vaqtida boshlasak, loyihani bugun tugatamiz.", ans: "Shart ergash gapli qo'shma gap" },
            { ex: "Quyosh botgach, atrof salqinlashdi.", ans: "Payt ergash gapli qo'shma gap" },
            { ex: "Shunday kitob o'qidimki, undan katta taassurot oldim.", ans: "Aniqlovchi/natija ergash gapli qo'shma gap" },
            { ex: "U juda tez ishladi, biroq sifatni pasaytirmadi.", ans: "Zidlov bog'lovchili qo'shma gap" },
            { ex: "Bahor keldi, daraxtlar gulladi, qushlar sayradi.", ans: "Bog'lovchisiz qo'shma gap" },
            { ex: "O'quvchilar tayyor bo'lsin deb, darsliklar erta tarqatildi.", ans: "Maqsad ergash gapli qo'shma gap" },
            { ex: "Qancha ko'p o'qisang, shuncha chuqur fikrlaysan.", ans: "O'lchov-daraja/shart ergash gapli qo'shma gap" },
            { ex: "Qayerda birlik bo'lsa, o'sha yerda baraka bo'ladi.", ans: "O'rin ergash gapli qo'shma gap" }
          ]);
          return {
            level: "O'rta", topic: "Qo'shma gap turlari",
            text: `"${item.ex}" gapining sintaktik turini aniqlang.`,
            ans: item.ans,
            wrong: shuffleCopy(["Bog'lovchisiz qo'shma gap", "Atov gap", "Shaxssiz sodda gap", "Zidlov bog'lovchili qo'shma gap", "Sabab ergash gapli qo'shma gap", "Shart ergash gapli qo'shma gap"]).filter(x => x !== item.ans).slice(0, 3),
            exp: `Bu gap tuzilishiga ko'ra: ${item.ans}.`
          };
        },
        () => {
          const item = pickOne([
            { p: "«Qo'li gul»", m: "juda mahoratli, hunarmand inson" },
            { p: "«Tishini tishiga qo'ymoq»", m: "sabr-bardosh bilan chidamoq" },
            { p: "«Ko'z qirini tashlamoq»", m: "e'tibor bilan, zimdan kuzatmoq" },
            { p: "«Yer yorilib ketgudek bo'ldi»", m: "qattiq uyalmoq, xijolat tortmoq" },
            { p: "«Pichoq suyagiga yetmoq»", m: "toqati tamom bo'lmoq, oxirgi chegara" },
            { p: "«Bir yoqadan bosh chiqarmoq»", m: "hamjihat, birlashib harakat qilmoq" },
            { p: "«Yuragi orqaga tortib ketmoq»", m: "qattiq qo'rqmoq, seskanmoq" },
            { p: "«Og'zi qulog'ida»", m: "nihoyatda xursand, mamnun" },
            { p: "«Boshi osmonga yetmoq»", m: "cheksiz quvonmoq, g'ururlanmoq" },
            { p: "«Suvdan quruq chiqmoq»", m: "aybdor bo'lsa ham jazodan qutulmoq" }
          ]);
          return {
            level: "O'rta", topic: "Frazeologiya va ma'no ko'chishi",
            text: `${item.p} iborasining ma'nosi qaysi javobda to'g'ri izohlangan?`,
            ans: item.m,
            wrong: ["qattiq charchab uxlab qolmoq", "uzoq safarga tayyorlanmoq", "jim turishni afzal ko'rmoq", "to'satdan kasal bo'lib qolmoq", "rejasiz ish boshlamoq"].filter(x => x !== item.m).slice(0, 3),
            exp: `${item.p} iborasi "${item.m}" degan ma'noni anglatadi.`
          };
        },
        () => {
          const item = pickOne([
            { a: "Abdulla Qodiriy", w: "«O'tkan kunlar»", note: "o'zbek romanchiligi asoschisi" },
            { a: "Abdulla Qodiriy", w: "«Mehrobdan chayon»", note: "Qo'qon xonligi davri haqidagi roman" },
            { a: "Cho'lpon", w: "«Kecha va kunduz»", note: "jadid adabiyotining mashhur romani" },
            { a: "Alisher Navoiy", w: "«Xamsa»", note: "besh dostondan iborat turkiy asar (1483–1485)" },
            { a: "Alisher Navoiy", w: "«Mahbub ul-qulub»", note: "nasriy axloqiy-falsafiy asar (1500)" },
            { a: "Alisher Navoiy", w: "«Muhokamat ul-lug'atayn»", note: "turkiy va forsiy tillar qiyosi" },
            { a: "Zahiriddin Muhammad Bobur", w: "«Boburnoma»", note: "memuar-tarixiy nasr durdonasi" },
            { a: "Oybek", w: "«Navoiy»", note: "tarixiy-biografik roman" },
            { a: "Oybek", w: "«Qutlug' qon»", note: "XX asr boshidagi ijtimoiy hayot tasviri" },
            { a: "Pirimqul Qodirov", w: "«Yulduzli tunlar»", note: "Bobur hayoti va faoliyatiga bag'ishlangan roman" },
            { a: "Tog'ay Murod", w: "«Otamdan qolgan dalalar»", note: "zamonaviy o'zbek nasri namunasi" },
            { a: "Said Ahmad", w: "«Ufq»", note: "trilogiya janridagi yirik roman" },
            { a: "Odil Yoqubov", w: "«Ulug'bek xazinasi»", note: "tarixiy roman" },
            { a: "Abdulla Qahhor", w: "«Sarob»", note: "psixologik-ijtimoiy roman" },
            { a: "G'afur G'ulom", w: "«Shum bola»", note: "mashhur qissa" },
            { a: "Fitrat", w: "«Abulfayzxon»", note: "o'zbek dramaturgiyasidagi dastlabki tragediyalardan" }
          ]);
          return {
            level: "Murakkab", topic: "Adabiyot tarixi va badiiy tahlil",
            text: `${item.w} asarining muallifi va janr/mazmun tavsifi qaysi javobda to'g'ri berilgan?`,
            ans: `${item.a} (${item.note})`,
            wrong: ["Muhammad Yusuf (she'riy to'plam)", "Erkin Vohidov (g'azallar)", "Hamid Olimjon (doston)", "Usmon Nosir (she'r)"].filter(x => !x.includes(item.a)).slice(0, 3),
            exp: `${item.w} — ${item.a} qalamiga mansub: ${item.note}.`
          };
        },
        () => {
          const item = pickOne([
            { ex: "«Til — millat ko'zgusi».", ans: "Tashbeh / metafora" },
            { ex: "«Bahor kulib kirib keldi».", ans: "Tashxis (jonlantirish)" },
            { ex: "«Uning ovozi tog'larni titratdi».", ans: "Mubolag'a (bo'rttirish)" },
            { ex: "«Shirin ham, achchiq ham — hayotning o'zi».", ans: "Tazod (qarama-qarshi qo'yish)" },
            { ex: "«Ko'nglim qoldi, qo'lim qoldi yo'llarda» (omonim so'z).", ans: "Tajnis" },
            { ex: "«Yetti o'lchab, bir kes» maqolining she'rda ishlatilishi.", ans: "Irsoli masal" },
            { ex: "«Zulmat ortidan doim tong otar».", ans: "Tazod (antonim tushunchalar)" },
            { ex: "«O'zbekiston — oltin vodiy, gulshan diyor».", ans: "Sifatlash (epitet)" }
          ]);
          return {
            level: "Murakkab", topic: "Badiiy tasvir vositalari",
            text: `${item.ex} misolida qaysi badiiy san'at qo'llangan?`,
            ans: item.ans,
            wrong: shuffleCopy(["Tajnis", "Tazod (qarama-qarshi qo'yish)", "Irsoli masal", "Mubolag'a (bo'rttirish)", "Tashxis (jonlantirish)"]).filter(x => x !== item.ans).slice(0, 3),
            exp: `Mazkur parchada "${item.ans}" badiiy vositasi qo'llangan.`
          };
        },
        () => {
          const pool = [
            { q: "Quyidagi gapda qaysi badiiy tasviriy vosita qo'llangan: «Toshkent — sharqning oltin darvozasi»?", a: "Istiora (metafora)", w: ["O'xshatish", "Mubolag'a", "Kinoya"], e: "O'xshatish qo'shimchalarisiz bir narsa boshqasiga bevosita ko'chirilgan." },
            { q: "«Ko'z yoshlaridan daryolar oqdi» jumlasida qaysi san'at qo'llangan?", a: "Mubolag'a (giperbola)", w: ["Sifatlash", "Jonlantirish", "Tashbeh"], e: "Hodisa haddan tashqari bo'rttirib tasvirlangan." },
            { q: "«Shamol deraza oynasini ohista chertib, bizni chaqirdi» — bu qaysi badiiy vosita?", a: "Jonlantirish (tashxis)", w: ["Mubolag'a", "Kinoya", "Litota"], e: "Jonsiz narsaga (shamolga) insonga xos harakat ko'chirilgan." },
            { q: "«Yuzi oydek yorug'» iborasida qaysi tasviriy vosita mavjud?", a: "O'xshatish (tashbeh)", w: ["Istiora", "Mubolag'a", "Sifatlash"], e: "«-dek» o'xshatish qo'shimchasi orqali tashbeh yasalgan." },
            { q: "«Kichkinagina chumoli» o'rniga «no'xatday bola» deyilsa, bu qaysi san'at turiga kiradi?", a: "Kichraytirish (litota / tafrit)", w: ["Mubolag'a", "Kinoya", "Tajnis"], e: "Hajm/holat kichraytirib ko'rsatilmoqda." }
          ];
          const it = pickOne(pool);
          return { level: "O'rta", topic: "Adabiyot · Badiiy tasviriy vositalar", text: it.q, ans: it.a, wrong: it.w, exp: it.e };
        },
        () => {
          const pool = [
            { q: "Undalma gapning o'rtasida kelganda qaysi tinish belgisi bilan ajratiladi?", a: "Ikki tomondan vergul bilan", w: ["Nuqtali vergul bilan", "Tire bilan", "Faqat oldidan vergul bilan"], e: "Gap o'rtasidagi undalma ikki tomonidan vergul bilan ajratiladi." },
            { q: "Kirish so'zlar (albatta, demak, ehtimol) gapda qanday tinish belgisi bilan ajratiladi?", a: "Vergul bilan", w: ["Ikki nuqta bilan", "Qavs bilan", "Tire bilan"], e: "Kirish so'zlar boshqa bo'laklardan vergul bilan ajratiladi." },
            { q: "«Men ishonamanki, siz albatta g'alaba qozonasiz» gapidagi vergul nima uchun qo'yilgan?", a: "Ergash gapli qo'shma gap bo'laklarini ajratish uchun", w: ["Uyushiq bo'laklar uchun", "Undalmani ajratish uchun", "Ajratilgan bo'lak uchun"], e: "«-ki» bog'lovchisi bilan bog'langan ergash gap oldidan/keyin vergul qo'yiladi." },
            { q: "Ega va ot-kesim orasida bog'lama bo'lmaganda, odatda qanday tinish belgisi qo'yiladi?", a: "Tire (—)", w: ["Ikki nuqta (:)", "Nuqtali vergul (;)", "Ko'p nuqta (...)"], e: "Masalan: «Bilim — baxt kaliti»." }
          ];
          const it = pickOne(pool);
          return { level: "Murakkab", topic: "Ona tili · Punktuatsiya", text: it.q, ans: it.a, wrong: it.w, exp: it.e };
        },
        () => {
          const pool = [
            {
              q: "MATN: «Orol dengizi qurishi natijasida uning tubida paydo bo'lgan tuzli cho'l — Orolqum maydoni kengaydi. Olimlar chang-tuz bo'ronlarini kamaytirish uchun saksovul kabi sho'rga chidamli o'simliklarni ekish eng samarali ekologik yechim ekanini ta'kidlashmoqda.»\n\nMatndan kelib chiqadigan asosiy xulosa nima?",
              a: "Saksovul ekish chang-tuz bo'ronlarini kamaytirishning samarali chorasidir",
              w: ["Orol dengizi yaqin yillarda o'z-o'zidan to'ladi", "Orolqumda hech qanday o'simlik o'smaydi", "Olimlar cho'llanishni to'xtatish mumkin emas deb hisoblashadi"],
              e: "Matnda aynan saksovul kabi o'simliklarni ekish samarali ekologik yechim sifatida keltirilgan."
            },
            {
              q: "MATN: «Qadimiy Karmana shahri Buyuk Ipak yo'li bo'yida joylashgani sababli savdo va ilm-fan markazlaridan biri bo'lgan. Mirzo Ulug'bek davrida qurilgan Qosim Shayx xonaqohi va Sardoba kabi yodgorliklar bu hududning boy me'moriy merosidan dalolat beradi.»\n\nMatnga ko'ra, Karmananing savdo markazi bo'lishiga nima sabab bo'lgan?",
              a: "Buyuk Ipak yo'li bo'yida joylashganligi",
              w: ["Faqat dengizga chiqish yo'li borligi", "Qosim Shayx xonaqohining balandligi", "Zamonaviy zavodlarning ko'pligi"],
              e: "Matnning birinchi gapida sabab ochiq ko'rsatilgan: «Buyuk Ipak yo'li bo'yida joylashgani sababli»."
            },
            {
              q: "MATN: «Sun'iy intellekt vositalari o'quvchilarning mustaqil fikrlashini almashtirmasligi, aksincha, ularga murakkab mavzularni tezroq tushunish va amaliy mashq qilishda yordamchi bo'lishi lozim.»\n\nMatndagi «aksincha» so'zining vazifasi nima?",
              a: "Avvalgi fikrga zid bo'lgan to'g'ri yondashuvni bog'lash",
              w: ["Sabab-oqibat munosabatini bildirish", "Vaqt chegarasini ko'rsatish", "Miqdor oshishini ifodalash"],
              e: "«Aksincha» — zidlovchi bog'lovchi vazifasida keladi."
            }
          ];
          const it = pickOne(pool);
          return { level: "Murakkab", topic: "O'qish savodxonligi (Reading)", text: it.q, ans: it.a, wrong: it.w, exp: it.e };
        },
        () => {
          const pool = [
            {
              q: "MATN: «Suv insoniyat uchun cheklangan tabiiy resursdir. Dunyo bo'ylab chuchuk suvning asosiy qismi qishloq xo'jaligida sug'orishga sarflanadi. Tomchilatib sug'orish texnologiyasi esa suv sarfini 40–60 foizgacha tejash imkonini beradi.»\n\nMatn asosida qaysi hukm TO'G'RI?",
              a: "Tomchilatib sug'orish suvni sezilarli darajada tejaydi",
              w: ["Chuchuk suv asosan sanoatda ishlatiladi", "Suv zaxiralari cheksiz hisoblanadi", "Tomchilatib sug'orish hosildorlikni yo'qotadi"],
              e: "Matnda tomchilatib sug'orish suv sarfini 40–60% gacha tejashi ko'rsatilgan."
            },
            {
              q: "MATN: «Kitobxonlik nafaqat so'z boyligini oshiradi, balki diqqatni jamlash va tanqidiy fikrlash ko'nikmasini ham rivojlantiradi. Qisqa va uzuq-yuluq ma'lumotlar o'qishdan farqli ravishda, badiiy asar mutolaasi xotirani mustahkamlaydi.»\n\nMatn muallifi qisqa ma'lumotlar va badiiy kitobni nima jihatdan solishtirmoqda?",
              a: "Diqqat va xotiraga ko'rsatadigan ta'siri bo'yicha",
              w: ["Narxi va bosma sifati bo'yicha", "Hajmi va mualliflari soni bo'yicha", "Nashr etilgan yili bo'yicha"],
              e: "Solishtirish aynan kognitiv foyda — diqqat va xotira nuqtayi nazaridan olib borilgan."
            }
          ];
          const it = pickOne(pool);
          return { level: "O'rta", topic: "O'qish savodxonligi · Matn tahlili", text: it.q, ans: it.a, wrong: it.w, exp: it.e };
        }
      ],
      "Tarix": [
        () => {
          const fact = pickOne([
            { y: 1991, e: "O'zbekiston Davlat mustaqilligining e'lon qilinishi" },
            { y: 1992, e: "O'zbekiston Respublikasi Konstitutsiyasining qabul qilinishi" },
            { y: 1993, e: "O'zbekistonning YUNESKOga a'zo bo'lishi / lotin yozuvi qonuni" },
            { y: 1994, e: "Milliy valyuta — so'mning muomalaga kiritilishi" },
            { y: 1370, e: "Amir Temurning Movarounnahrda hokimiyatga kelishi" },
            { y: 1409, e: "Mirzo Ulug'bekning Samarqand hokimi etib tayinlanishi" },
            { y: 1441, e: "Alisher Navoiyning tavallud yili" },
            { y: 1483, e: "Zahiriddin Muhammad Boburning tavallud yili" },
            { y: 1500, e: "Muhammad Shayboniyxonning Samarqandni egallashi" },
            { y: 1526, e: "Boburning Panipat jangidan so'ng Hindistonda saltanat tuzishi" },
            { y: 1709, e: "Qo'qon xonligining tashkil topishi" },
            { y: 1756, e: "Muhammad Rahimxon tomonidan Buxoro amirligiga asos solinishi" },
            { y: 1865, e: "Toshkentning chor Rossiyasi tomonidan bosib olinishi" },
            { y: 1867, e: "Turkiston general-gubernatorligining tuzilishi" },
            { y: 1916, e: "Turkistonda mardikorlikka olishga qarshi qo'zg'olon" },
            { y: 1924, e: "O'rta Osiyoda milliy-hududiy chegaralanish o'tkazilishi" },
            { y: 1989, e: "O'zbek tiliga davlat tili maqomi berilishi" }
          ]);
          return {
            level: "Oddiy", topic: "O'zbekiston tarixi xronologiyasi",
            text: `${fact.y}-yil qaysi muhim tarixiy voqea bilan bog'liq?`,
            ans: fact.e,
            wrong: shuffleCopy([
              "Buxoro amirligining tugatilishi",
              "Xiva xonligining tashkil topishi",
              "Temuriylar davlatining qulashi",
              "Samarqandda birinchi universitet ochilishi",
              "Qoraxoniylar davlatining tashkil topishi",
              "Birinchi temir yo'lning Toshkentga yetib kelishi"
            ]).filter(x => x !== fact.e).slice(0, 3),
            exp: `${fact.y}-yilda: ${fact.e}.`
          };
        },
        () => {
          const startY = randInt(1220, 1985);
          const delta = randInt(11, 95);
          const endY = startY + delta;
          const century = Math.floor((startY - 1) / 100) + 1;
          return {
            level: "Oddiy", topic: "Tarixiy davomiylik va asr hisobi",
            text: `Biror tarixiy jarayon ${startY}-yildan ${endY}-yilgacha davom etgan bo'lsa, uning davomiyligi va boshlangan asri qaysi?`,
            ans: `${delta} yil, ${century}-asr`,
            wrong: [`${delta + 1} yil, ${century - 1}-asr`, `${delta - 2} yil, ${century + 1}-asr`, `${delta + 5} yil, ${century}-asr`],
            exp: `${endY} − ${startY} = ${delta} yil. ${startY}-yil ${century}-asrga kiradi.`
          };
        },
        () => {
          const pair = pickOne([
            { q: "Amir Temurning «Tuzuklar» asari davlat boshqaruvida nimani asosiy tamoyil qilib ko'rsatadi?", ans: "Adolat, qonun ustuvorligi va kuchli markazlashgan boshqaruv" },
            { q: "Jaloliddin Manguberdining tarixiy xizmati nimada?", ans: "Mo'g'ullar bosqiniga qarshi mardonavor kurashib, jasorat timsoliga aylangani" },
            { q: "Jadidchilik harakatining asosiy maqsadi nima edi?", ans: "Ma'rifat, yangi usul maktablari va milliy taraqqiyot orqali jamiyatni yangilash" },
            { q: "Somoniylar davlatining poytaxti qaysi shahar bo'lgan?", ans: "Buxoro" },
            { q: "Qaysi olim «Al-Qonun fit-tibb» (Tib qonunlari) asarini yaratgan?", ans: "Abu Ali ibn Sino" },
            { q: "«Al-Jabr val-muqobala» asari orqali algebra faniga asos solgan alloma:", ans: "Muhammad ibn Muso al-Xorazmiy" },
            { q: "«Qutadg'u bilig» dostonining muallifi kim?", ans: "Yusuf Xos Hojib" },
            { q: "«Devonu lug'otit-turk» asarining muallifi kim?", ans: "Mahmud Qoshg'ariy" },
            { q: "Buxoroning Qadimgi Yunon manbalaridagi yoki mashhur «Qubbat ul-islom» maqomi nimani anglatadi?", ans: "Islom ilm-fani va madaniyati markazi" },
            { q: "«Hindiston» va «Geodeziya» asarlari muallifi bo'lgan buyuk qomusiy olim:", ans: "Abu Rayhon Beruniy" },
            { q: "Ilk o'zbek bosma gazetalaridan «Oyina» jurnaliga kim asos solgan?", ans: "Mahmudxo'ja Behbudiy" },
            { q: "«Turkiy guliston yoxud axloq» asari qaysi jadid mutafakkiriga tegishli?", ans: "Abdulla Avloniy" }
          ]);
          return {
            level: "O'rta", topic: "Sabab-oqibat va shaxslar tahlili",
            text: pair.q,
            ans: pair.ans,
            wrong: shuffleCopy([
              "Faqat tashqi savdo bojlarini bekor qilish",
              "Feodal tarqoqlikni kuchaytirish",
              "Samarqand",
              "Xiva",
              "Ahmad al-Farg'oniy",
              "Abu Nasr Forobiy"
            ]).filter(x => x !== pair.ans).slice(0, 3),
            exp: `To'g'ri javob: ${pair.ans}.`
          };
        },
        () => {
          const item = pickOne([
            { e1: "1370 — Amir Temur saltanati", e2: "1409 — Ulug'bek Samarqand hokimi", diff: 39 },
            { e1: "1441 — Alisher Navoiy tavalludi", e2: "1483 — Bobur tavalludi", diff: 42 },
            { e1: "1709 — Qo'qon xonligi", e2: "1756 — Buxoro amirligi", diff: 47 },
            { e1: "1865 — Toshkent bosib olinishi", e2: "1916 — mardikorlik qo'zg'oloni", diff: 51 },
            { e1: "1924 — milliy-hududiy chegaralanish", e2: "1991 — O'zbekiston mustaqilligi", diff: 67 },
            { e1: "1500 — Shayboniyxon Samarqandni egallashi", e2: "1526 — Boburiylar saltanati", diff: 26 },
            { e1: "1494 — Boburning Farg'ona taxtiga chiqishi", e2: "1556 — Akbarshoh taxtga chiqishi", diff: 62 },
            { e1: "1989 — Davlat tili qonuni", e2: "1994 — Milliy valyuta so'm", diff: 5 }
          ]);
          return {
            level: "O'rta", topic: "Voqealar orasidagi xronologik farq",
            text: `"${item.e1}" va "${item.e2}" voqealari orasidagi vaqt farqi necha yil?`,
            ans: `${item.diff} yil`,
            wrong: [`${item.diff + 4} yil`, `${Math.max(1, item.diff - 3)} yil`, `${item.diff + 10} yil`],
            exp: `Ikki tarixiy sana orasidagi farq: ${item.diff} yil.`
          };
        },
        () => {
          const item = pickOne([
            { q: "1865-yilda Toshkentning chor Rossiyasi tomonidan bosib olinishi oqibatida nima yuz berdi?", ans: "Turkiston general-gubernatorligi tashkil etilishiga zamin yaratildi (1867)" },
            { q: "1941–1945-yillar urushi davrida O'zbekistonning front ortidagi asosiy hissasi qanday bo'ldi?", ans: "100 dan ortiq sanoat korxonalari ko'chirildi, 1,5 mln kishi evakuatsiya qilindi" },
            { q: "XIV–XV asrlarda Temuriylar renessansining jahon ilm-faniga qo'shgan eng mashhur hissasi:", ans: "Ulug'bek rasadxonasi va «Ziji jadidi Ko'ragoniy» astronomik jadvali" },
            { q: "Buyuk Ipak yo'lining XVI asrdan boshlab ahamiyati pasayishining asosiy sababi nima?", ans: "Buyuk geografik kashfiyotlar va dengiz savdo yo'llarining ochilishi" },
            { q: "XX asr boshlarida Turkistonda «usuli jadid» maktablarining eski maktablardan asosiy farqi nimada edi?", ans: "Tovush usuli, dunyoviy fanlar va yangi darsliklar joriy etilgani" },
            { q: "1991-yil 29-dekabrdagi referendum natijasi nimani tasdiqladi?", ans: "O'zbekiston xalqining Davlat mustaqilligini qo'llab-quvvatlashini" },
            { q: "«Avesto» asari qaysi tarixiy hudud va davr madaniyati haqida muhim manba hisoblanadi?", ans: "Qadimgi Xorazm va O'rta Osiyo xalqlari tarixi hamda zardushtiylik" },
            { q: "Qoraxoniylar davrida qaysi me'moriy obidalar va ilm-fan rivoji yuqori cho'qqiga chiqdi?", ans: "Minorai Kalon, Raboti Malik va ilk turkiy yozma adabiyot namunalari" }
          ]);
          return {
            level: "Murakkab", topic: "Tarixiy jarayonlar va jahon sinxronligi",
            text: item.q,
            ans: item.ans,
            wrong: [
              "G'arbiy Yevropa qirolliklarining O'rta Osiyoga ko'chishi",
              "Buxoro amirligining Hindistonni egallashi",
              "Barcha shaharlarning tashqi dunyodan uzilib qolishi"
            ],
            exp: `Tarixiy tahlil: ${item.ans}.`
          };
        },
        () => {
          const pool = [
            { q: "Buyuk Fransuz inqilobi nechanchi yilda boshlangan?", a: "1789-yil", w: ["1776-yil", "1799-yil", "1815-yil"], e: "1789-yil 14-iyulda Bastiliya qal'asi egallanishi bilan boshlangan." },
            { q: "Ikkinchi jahon urushi qaysi yillar oralig'ida bo'lib o'tgan?", a: "1939–1945-yillar", w: ["1914–1918-yillar", "1941–1945-yillar", "1936–1943-yillar"], e: "II jahon urushi 1939-yil 1-sentabrda boshlanib, 1945-yil 2-sentabrda tugagan." },
            { q: "Birlashgan Millatlar Tashkiloti (BMT) qachon tashkil etilgan?", a: "1945-yil", w: ["1941-yil", "1948-yil", "1955-yil"], e: "BMT Nizomi 1945-yil 24-oktabrda kuchga kirgan." },
            { q: "Qadimgi Rimda respublika boshqaruvi qachon o'rnatilgan?", a: "Mil. avv. 509-yil", w: ["Mil. avv. 753-yil", "Mil. avv. 44-yil", "Mil. avv. 331-yil"], e: "Oxirgi podsho quvilgach, mil. avv. 509-yilda Rim respublikasi tuzilgan." },
            { q: "Birinchi jahon urushi qaysi yillarda davom etgan?", a: "1914–1918-yillar", w: ["1912–1916-yillar", "1917–1921-yillar", "1904–1908-yillar"], e: "I jahon urushi 1914-yil 28-iyuldan 1918-yil 11-noyabrgacha davom etgan." },
            { q: "AQSh Mustaqillik deklaratsiyasi nechanchi yilda qabul qilingan?", a: "1776-yil", w: ["1787-yil", "1789-yil", "1765-yil"], e: "1776-yil 4-iyulda Filadelfiyada qabul qilingan." },
            { q: "1215-yilda Angliyada qaysi muhim hujjat imzolangan?", a: "Buyuk ozodlik xartiyasi (Magna Carta)", w: ["Vestfaliya tinchligi", "Huquqlar billi", "Nant edikti"], e: "Qirol Ioann 1215-yilda Magna Carta hujjatini imzolagan." }
          ];
          const it = pickOne(pool);
          return { level: "O'rta", topic: "Jahon tarixi · Muhim sanalar", text: it.q, ans: it.a, wrong: it.w, exp: it.e };
        },
        () => {
          const pool = [
            { q: "O'zbekiston Respublikasi qachon BMT ga a'zo bo'lgan?", a: "1992-yil 2-mart", w: ["1991-yil 1-sentabr", "1992-yil 8-dekabr", "1993-yil 15-may"], e: "1992-yil 2-martda O'zbekiston BMTning teng huquqli a'zosiga aylandi." },
            { q: "O'zbekistonning milliy valyutasi — so'm qachon muomalaga kiritilgan?", a: "1994-yil 1-iyul", w: ["1993-yil 15-noyabr", "1992-yil 10-dekabr", "1995-yil 1-yanvar"], e: "1994-yil 1-iyuldan milliy valyuta — so'm muomalaga kiritildi." },
            { q: "O'zbekiston Respublikasining Davlat bayrog'i qachon qabul qilingan?", a: "1991-yil 18-noyabr", w: ["1992-yil 2-iyul", "1992-yil 10-dekabr", "1991-yil 31-avgust"], e: "Davlat bayrog'i to'g'risidagi qonun 1991-yil 18-noyabrda qabul qilingan." },
            { q: "O'zbekiston Respublikasining Davlat gerbi qachon qabul qilingan?", a: "1992-yil 2-iyul", w: ["1991-yil 18-noyabr", "1992-yil 10-dekabr", "1992-yil 8-dekabr"], e: "Davlat gerbi 1992-yil 2-iyulda tasdiqlangan." },
            { q: "O'zbekiston Respublikasining Davlat madhiyasi qachon tasdiqlangan?", a: "1992-yil 10-dekabr", w: ["1992-yil 8-dekabr", "1991-yil 18-noyabr", "1993-yil 2-sentabr"], e: "Davlat madhiyasi 1992-yil 10-dekabrda qabul qilingan." },
            { q: "Yangi tahrirdagi O'zbekiston Respublikasi Konstitutsiyasi referendumda qachon qabul qilingan?", a: "2023-yil 30-aprel", w: ["2022-yil 8-dekabr", "2023-yil 1-may", "2024-yil 1-yanvar"], e: "Umumxalq referendumi 2023-yil 30-aprelda o'tkazilgan." }
          ];
          const it = pickOne(pool);
          return { level: "Oddiy", topic: "Mustaqil O'zbekiston tarixi", text: it.q, ans: it.a, wrong: it.w, exp: it.e };
        }
      ],
      "Fizika": [
        () => {
          const m = randInt(2, 9), v = randInt(4, 14);
          const ek = 0.5 * m * v * v;
          return {
            level: "Oddiy", topic: "Mexanika · Kinetik energiya",
            text: `Massasi ${m} kg jism ${v} m/s tezlik bilan harakatlanmoqda. Uning kinetik energiyasini (J) toping.`,
            ans: `${ek} J`, wrong: [`${m * v} J`, `${m * v * v} J`, `${ek + m * 5} J`],
            exp: `E_k = mv²/2 = (${m}·${v}²)/2 = ${ek} J.`
          };
        },
        () => {
          const u = randInt(12, 48), r = randInt(2, 8);
          const p = +((u * u) / r).toFixed(1);
          return {
            level: "O'rta", topic: "Elektrodinamika · Quvvat",
            text: `Qarshiligi ${r} Ω bo'lgan rezistorga ${u} V kuchlanish ulandi. Unda ajraladigan quvvatni (W) hisoblang.`,
            ans: `${p} W`, wrong: [`${+(u / r).toFixed(1)} W`, `${u * r} W`, `${+(p + 20).toFixed(1)} W`],
            exp: `P = U² / R = ${u}² / ${r} = ${p} W.`
          };
        },
        () => {
          const r1 = randInt(3, 12), r2 = randInt(4, 16);
          const rPar = +((r1 * r2) / (r1 + r2)).toFixed(2);
          return {
            level: "O'rta", topic: "Parallel ulanish",
            text: `Qarshiliklari ${r1} Ω va ${r2} Ω bo'lgan ikkita rezistor parallel ulangan. Umumiy qarshilikni (Ω, 2 xona aniqlikda) toping.`,
            ans: `${rPar} Ω`, wrong: [`${r1 + r2} Ω`, `${+((r1 + r2) / 2).toFixed(2)} Ω`, `${+(rPar + 1.5).toFixed(2)} Ω`],
            exp: `R = (R₁·R₂)/(R₁+R₂) = ${r1 * r2}/${r1 + r2} ≈ ${rPar} Ω.`
          };
        },
        () => {
          const v0 = randInt(10, 35);
          const g = 10;
          const hMax = +((v0 * v0) / (2 * g)).toFixed(1);
          const tAll = +((2 * v0) / g).toFixed(1);
          return {
            level: "Murakkab", topic: "Kinematika · Vertikal otilgan jism",
            text: `Jism tik yuqoriga v₀ = ${v0} m/s tezlik bilan otildi (g = 10 m/s²). Maksimal ko'tarilish balandligi va umumiy uchish vaqtini toping.`,
            ans: `${hMax} m va ${tAll} s`,
            wrong: [`${v0 * 2} m va ${tAll} s`, `${hMax} m va ${+(tAll / 2).toFixed(1)} s`, `${+(hMax * 2).toFixed(1)} m va ${tAll} s`],
            exp: `H = v₀²/(2g) = ${hMax} m, t_uchish = 2v₀/g = ${tAll} s.`
          };
        },
        () => {
          const c = randInt(2, 10), u = randInt(10, 40) * 10; // mkF, V -> mJ
          const w = +(0.5 * c * 1e-6 * u * u * 1000).toFixed(2);
          return {
            level: "Murakkab", topic: "Kondensator energiyasi",
            text: `Sig'imi ${c} μF bo'lgan kondensator ${u} V kuchlanishgacha zaryadlandi. Uning elektr maydon energiyasini (mJ) toping.`,
            ans: `${w} mJ`, wrong: [`${+(w * 2).toFixed(2)} mJ`, `${+(c * u / 100).toFixed(2)} mJ`, `${+(w + 5).toFixed(2)} mJ`],
            exp: `W = CU²/2 = (${c}·10⁻⁶ · ${u}²)/2 J = ${w} mJ.`
          };
        },
        () => {
          const q1 = randInt(300, 800), q2 = randInt(100, q1 - 80);
          const eta = Math.round(((q1 - q2) / q1) * 100);
          return {
            level: "Murakkab", topic: "Termodinamika · Issiqlik mashinasi FIK",
            text: `Issiqlik mashinasi isitkichdan ${q1} J issiqlik olib, sovutkichga ${q2} J berdi. Mashinaning FIK ini (% da, yaxlitlab) toping.`,
            ans: `${eta}%`, wrong: [`${Math.round((q2 / q1) * 100)}%`, `${eta + 12}%`, `${Math.max(5, eta - 10)}%`],
            exp: `η = (Q₁ − Q₂)/Q₁ · 100% = ${q1 - q2}/${q1}·100% ≈ ${eta}%.`
          };
        },
        () => {
          const m1 = randInt(2, 6), v1 = randInt(4, 12), m2 = randInt(2, 6);
          const v = +((m1 * v1) / (m1 + m2)).toFixed(2);
          return {
            level: "Murakkab", topic: "Impulsning saqlanish qonuni",
            text: `Massasi ${m1} kg jism ${v1} m/s tezlik bilan tinch turgan ${m2} kg jismga noelastik to'qnashdi. Ularning birgalikdagi tezligini (m/s) toping.`,
            ans: `${v} m/s`,
            wrong: [`${+(v1 / 2).toFixed(2)} m/s`, `${+((m1 * v1) / m2).toFixed(2)} m/s`, `${+(v + 1.5).toFixed(2)} m/s`],
            exp: `Impuls saqlanadi: m₁v₁ = (m₁ + m₂)v ⇒ v = ${m1 * v1}/${m1 + m2} ≈ ${v} m/s.`
          };
        },
        () => {
          const rho = pickOne([1000, 800, 1200]), h = randInt(2, 15), g = 10;
          const pKpa = +((rho * g * h) / 1000).toFixed(1);
          return {
            level: "Oddiy", topic: "Gidrostatika · Suyuqlik bosimi",
            text: `Zichligi ${rho} kg/m³ bo'lgan suyuqlikning ${h} m chuqurligidagi gidrostatik bosimini (kPa) toping (g = 10 m/s²).`,
            ans: `${pKpa} kPa`,
            wrong: [`${+(pKpa * 10).toFixed(1)} kPa`, `${+(rho * h / 1000).toFixed(1)} kPa`, `${+(pKpa + 20).toFixed(1)} kPa`],
            exp: `p = ρgh = ${rho}·10·${h} Pa = ${pKpa} kPa.`
          };
        },
        () => {
          const t1 = pickOne([27, 47, 77, 127]), v1 = randInt(2, 6), k = randInt(2, 3);
          const T1 = t1 + 273;
          const T2 = T1 * k;
          const t2 = T2 - 273;
          return {
            level: "O'rta", topic: "Molekulyar fizika · Izobarik jarayon",
            text: `Ideal gaz izobarik kengayib, hajmi ${v1} L dan ${v1 * k} L gacha oshdi. Boshlang'ich harorat ${t1}°C bo'lsa, oxirgi haroratni (°C) toping.`,
            ans: `${t2}°C`,
            wrong: [`${t1 * k}°C`, `${T2}°C`, `${t2 - 50}°C`],
            exp: `Izobarik jarayonda V₁/T₁ = V₂/T₂. T₁ = ${T1} K ⇒ T₂ = ${T2} K = ${t2}°C.`
          };
        },
        () => {
          const d = pickOne([30, 40, 60]), f = pickOne([15, 20]);
          const dd = d > f ? d : f + 15;
          const invF = 1 / f - 1 / dd;
          const img = +(1 / invF).toFixed(1);
          return {
            level: "Murakkab", topic: "Geometrik optika · Yig'uvchi linza",
            text: `Fokus masofasi F = ${f} sm bo'lgan yig'uvchi linzadan buyum d = ${dd} sm masofada turibdi. Tasvirning linzadan masofasini f (sm) toping.`,
            ans: `${img} sm`,
            wrong: [`${dd - f} sm`, `${dd + f} sm`, `${+(img * 2).toFixed(1)} sm`],
            exp: `1/F = 1/d + 1/f ⇒ 1/f = 1/${f} − 1/${dd} ⇒ f ≈ ${img} sm.`
          };
        },
        () => {
          const v = pickOne([10, 12, 16, 20]);
          const t1 = randInt(2, 4), t2 = randInt(3, 6), t3 = randInt(2, 4);
          const s = +(0.5 * v * t1 + v * t2 + 0.5 * v * t3).toFixed(1);
          const tAll = t1 + t2 + t3;
          const xScale = 240 / tAll;
          const p0 = `42,155`;
          const p1 = `${(42 + t1 * xScale).toFixed(1)},45`;
          const p2 = `${(42 + (t1 + t2) * xScale).toFixed(1)},45`;
          const p3 = `${(42 + tAll * xScale).toFixed(1)},155`;
          const svg = `<svg viewBox="0 0 320 200" xmlns="http://www.w3.org/2000/svg">
            <rect x="0" y="0" width="320" height="200" rx="12" fill="#f8fafc"/>
            <polygon points="${p0} ${p1} ${p2} ${p3}" fill="#bfdbfe" stroke="#1d4ed8" stroke-width="2.5"/>
            <line x1="42" y1="155" x2="296" y2="155" stroke="#475569" stroke-width="1.5"/>
            <line x1="42" y1="25" x2="42" y2="155" stroke="#475569" stroke-width="1.5"/>
            <text x="12" y="49" font-size="11" font-weight="bold" fill="#0f172a">${v}</text>
            <text x="10" y="22" font-size="10" fill="#475569">v (m/s)</text>
            <text x="292" y="170" font-size="10" fill="#475569">t (s)</text>
            <text x="${(42 + t1 * xScale).toFixed(1)}" y="172" text-anchor="middle" font-size="10" fill="#0f172a">${t1}</text>
            <text x="${(42 + (t1 + t2) * xScale).toFixed(1)}" y="172" text-anchor="middle" font-size="10" fill="#0f172a">${t1 + t2}</text>
            <text x="${(42 + tAll * xScale).toFixed(1)}" y="172" text-anchor="middle" font-size="10" fill="#0f172a">${tAll}</text>
            <text x="160" y="112" text-anchor="middle" font-size="11" font-weight="bold" fill="#1e3a8a">S = trapetsiya yuzi</text>
          </svg>`;
          return {
            level: "Murakkab", topic: "Kinematika · v(t) grafik tahlili",
            text: `Rasmdagi tezlik-vaqt v(t) grafigiga ko'ra jism ${tAll} s davomida bosib o'tgan umumiy yo'lni (m) toping.`,
            svg,
            ans: `${s} m`,
            wrong: [`${v * tAll} m`, `${v * t2} m`, `${+(s + v).toFixed(1)} m`],
            exp: `Yo'l = grafik ostidagi trapetsiya yuzi: S = (${tAll} + ${t2}) / 2 · ${v} = ${s} m.`
          };
        },
        () => {
          const r1 = pickOne([2, 3, 4, 5]);
          const r2 = pickOne([6, 12]), r3 = pickOne([6, 12]);
          const rPar = (r2 * r3) / (r2 + r3);
          const rTot = r1 + rPar;
          const u = rTot * pickOne([2, 3, 4]);
          const iTot = +(u / rTot).toFixed(2);
          const svg = `<svg viewBox="0 0 320 180" xmlns="http://www.w3.org/2000/svg">
            <rect x="0" y="0" width="320" height="180" rx="12" fill="#f8fafc"/>
            <line x1="30" y1="90" x2="75" y2="90" stroke="#0f172a" stroke-width="2"/>
            <rect x="75" y="76" width="52" height="28" rx="4" fill="#fef3c7" stroke="#b45309" stroke-width="2"/>
            <text x="101" y="94" text-anchor="middle" font-size="11" font-weight="bold">R₁=${r1}Ω</text>
            <line x1="127" y1="90" x2="155" y2="90" stroke="#0f172a" stroke-width="2"/>
            <line x1="155" y1="50" x2="155" y2="130" stroke="#0f172a" stroke-width="2"/>
            <line x1="155" y1="50" x2="180" y2="50" stroke="#0f172a" stroke-width="2"/>
            <rect x="180" y="36" width="60" height="28" rx="4" fill="#dbeafe" stroke="#1d4ed8" stroke-width="2"/>
            <text x="210" y="54" text-anchor="middle" font-size="10.5" font-weight="bold">R₂=${r2}Ω</text>
            <line x1="240" y1="50" x2="265" y2="50" stroke="#0f172a" stroke-width="2"/>
            <line x1="155" y1="130" x2="180" y2="130" stroke="#0f172a" stroke-width="2"/>
            <rect x="180" y="116" width="60" height="28" rx="4" fill="#dbeafe" stroke="#1d4ed8" stroke-width="2"/>
            <text x="210" y="134" text-anchor="middle" font-size="10.5" font-weight="bold">R₃=${r3}Ω</text>
            <line x1="240" y1="130" x2="265" y2="130" stroke="#0f172a" stroke-width="2"/>
            <line x1="265" y1="50" x2="265" y2="130" stroke="#0f172a" stroke-width="2"/>
            <line x1="265" y1="90" x2="295" y2="90" stroke="#0f172a" stroke-width="2"/>
            <text x="160" y="166" text-anchor="middle" font-size="11.5" font-weight="bold" fill="#dc2626">U = ${u} V</text>
          </svg>`;
          return {
            level: "Murakkab", topic: "Elektr zanjiri sxemasi · Aralash ulanish",
            text: `Sxemada R₁ = ${r1} Ω ketma-ket, R₂ = ${r2} Ω va R₃ = ${r3} Ω esa parallel ulangan. Zanjirga U = ${u} V kuchlanish berilsa, umumiy tok kuchini I (A) toping.`,
            svg,
            ans: `${iTot} A`,
            wrong: [`${+(u / (r1 + r2 + r3)).toFixed(2)} A`, `${+(iTot + 1).toFixed(2)} A`, `${+(u / r1).toFixed(2)} A`],
            exp: `R₂₃ = (${r2}·${r3})/(${r2}+${r3}) = ${rPar} Ω. R_um = ${r1} + ${rPar} = ${rTot} Ω. I = ${u}/${rTot} = ${iTot} A.`
          };
        },
        () => {
          const m1 = randInt(3, 12), d1 = randInt(2, 6), d2 = pickOne([2, 3, 4]);
          const m2 = +((m1 * d1) / d2).toFixed(1);
          const svg = `<svg viewBox="0 0 320 150" xmlns="http://www.w3.org/2000/svg">
            <rect x="0" y="0" width="320" height="150" rx="12" fill="#f8fafc"/>
            <line x1="40" y1="88" x2="280" y2="88" stroke="#334155" stroke-width="6" stroke-linecap="round"/>
            <polygon points="160,91 144,125 176,125" fill="#d97706" stroke="#92400e" stroke-width="1.5"/>
            <rect x="52" y="50" width="44" height="35" rx="5" fill="#2563eb"/>
            <text x="74" y="72" text-anchor="middle" font-size="11" fill="#fff" font-weight="bold">${m1} kg</text>
            <rect x="224" y="50" width="44" height="35" rx="5" fill="#dc2626"/>
            <text x="246" y="72" text-anchor="middle" font-size="11" fill="#fff" font-weight="bold">m₂=?</text>
            <text x="115" y="108" text-anchor="middle" font-size="10.5" fill="#1e3a8a" font-weight="bold">d₁ = ${d1} m</text>
            <text x="205" y="108" text-anchor="middle" font-size="10.5" fill="#991b1b" font-weight="bold">d₂ = ${d2} m</text>
          </svg>`;
          return {
            level: "O'rta", topic: "Statika · Richag muvozanati (SVG)",
            text: `Chizmadagi vaznsiz richag muvozanatda turibdi. Chap tomonda m₁ = ${m1} kg yuk tayanchdan d₁ = ${d1} m masofada. O'ng tomondan d₂ = ${d2} m masofaga qanday m₂ (kg) yuk osish kerak?`,
            svg,
            ans: `${m2} kg`,
            wrong: [`${+((m1 * d2) / d1).toFixed(1)} kg`, `${m1} kg`, `${+(m2 + 2).toFixed(1)} kg`],
            exp: `Momentlar qoidasi: m₁·d₁ = m₂·d₂ ⇒ m₂ = (${m1}·${d1})/${d2} = ${m2} kg.`
          };
        }
      ],
      "Kimyo": [
        () => {
          const mol = randInt(2, 7), mr = pickOne([18, 28, 32, 44, 58.5, 98]);
          const mass = +(mol * mr).toFixed(1);
          return {
            level: "Oddiy", topic: "Molyar massa va modda miqdori",
            text: `Molyar massasi ${mr} g/mol bo'lgan moddadan ${mol} mol olindi. Massasini (g) toping.`,
            ans: `${mass} g`, wrong: [`${+(mr / mol).toFixed(1)} g`, `${mol + mr} g`, `${+(mass + mr).toFixed(1)} g`],
            exp: `m = ν · M = ${mol} · ${mr} = ${mass} g.`
          };
        },
        () => {
          const m1 = randInt(100, 250), w1 = randInt(10, 25);
          const m2 = randInt(100, 250), w2 = randInt(30, 50);
          const wMix = Math.round(((m1 * w1 + m2 * w2) / (m1 + m2)));
          return {
            level: "O'rta", topic: "Eritmalarni aralashtirish",
            text: `${m1} g ${w1}% li va ${m2} g ${w2}% li tuz eritmalari aralashtirildi. Hosil bo'lgan eritmaning massa ulushini (%, yaxlitlab) toping.`,
            ans: `${wMix}%`, wrong: [`${Math.round((w1 + w2) / 2)}%`, `${wMix + 6}%`, `${Math.max(5, wMix - 6)}%`],
            exp: `ω = (${m1}·${w1} + ${m2}·${w2}) / (${m1} + ${m2}) ≈ ${wMix}%.`
          };
        },
        () => {
          const nuH2 = randInt(2, 6);
          const nuNH3Theor = (2 / 3) * nuH2;
          const yieldPct = pickOne([60, 75, 80, 90]);
          const vol = +((nuNH3Theor * (yieldPct / 100)) * 22.4).toFixed(1);
          return {
            level: "Murakkab", topic: "Reaksiya unumi (N₂ + 3H₂ → 2NH₃)",
            text: `N₂ + 3H₂ → 2NH₃ reaksiyasida ${nuH2} mol H₂ qatnashdi. Reaksiya unumi ${yieldPct}% bo'lsa, n.sh. da necha litr NH₃ olinadi?`,
            ans: `${vol} l`, wrong: [`${+(nuNH3Theor * 22.4).toFixed(1)} l`, `${+(vol * 1.5).toFixed(1)} l`, `${+(vol / 2).toFixed(1)} l`],
            exp: `Nazariy NH₃ = 2/3·${nuH2} mol. Amaliy hajm = nazariy · ${yieldPct}% · 22.4 ≈ ${vol} l.`
          };
        },
        () => {
          const mr = pickOne([28, 30, 44, 46, 64, 71]);
          const dH2 = +(mr / 2).toFixed(1);
          return {
            level: "O'rta", topic: "Gazlarning nisbiy zichligi",
            text: `Molyar massasi ${mr} g/mol bo'lgan gazning vodorodga (H₂) nisbatan zichligini toping.`,
            ans: `${dH2}`, wrong: [`${mr * 2}`, `${+(mr / 29).toFixed(1)}`, `${+(dH2 + 4).toFixed(1)}`],
            exp: `D(H₂) = M(gaz) / M(H₂) = ${mr} / 2 = ${dH2}.`
          };
        },
        () => {
          const mol = pickOne([0.25, 0.5, 1.5, 2, 2.5, 3, 4]);
          const vol = +(mol * 22.4).toFixed(1);
          return {
            level: "Oddiy", topic: "Avogadro qonuni · Gaz hajmi",
            text: `Normal sharoitda (n.sh.) ${mol} mol CO₂ gazi qancha hajm (litr) egallaydi?`,
            ans: `${vol} L`,
            wrong: [`${+(mol * 44).toFixed(1)} L`, `${+(mol * 11.2).toFixed(1)} L`, `${+(vol + 11.2).toFixed(1)} L`],
            exp: `n.sh.da 1 mol gaz 22.4 L hajm egallaydi: V = ${mol} · 22.4 = ${vol} L.`
          };
        },
        () => {
          const mol = pickOne([0.2, 0.4, 0.5, 1, 1.5, 2]), volL = pickOne([0.5, 1, 2]);
          const cm = +(mol / volL).toFixed(2);
          return {
            level: "O'rta", topic: "Eritmalar · Molyar konsentratsiya",
            text: `Hajmi ${volL} L bo'lgan eritmada ${mol} mol NaOH eritilgan. Eritmaning molyar konsentratsiyasini (mol/L) toping.`,
            ans: `${cm} mol/L`,
            wrong: [`${+(mol * volL).toFixed(2)} mol/L`, `${+(cm + 0.5).toFixed(2)} mol/L`, `${+(cm * 2).toFixed(2)} mol/L`],
            exp: `Cₘ = ν / V = ${mol} / ${volL} = ${cm} mol/L.`
          };
        },
        () => {
          const theor = randInt(40, 120), eta = pickOne([60, 70, 75, 80, 85, 90]);
          const prac = +((theor * eta) / 100).toFixed(1);
          return {
            level: "Murakkab", topic: "Reaksiya unumi",
            text: `Nazariy jihatdan ${theor} g mahsulot olinishi kerak edi, ammo reaksiya unumi ${eta}% ni tashkil etdi. Amalda olingan mahsulot massasini (g) toping.`,
            ans: `${prac} g`,
            wrong: [`${+((theor * 100) / eta).toFixed(1)} g`, `${theor - eta} g`, `${+(prac + 10).toFixed(1)} g`],
            exp: `m_amaliy = m_nazariy · η / 100% = ${theor} · ${eta}/100 = ${prac} g.`
          };
        },
        () => {
          const pool = [
            { q: "KMnO₄ birikmasida marganes (Mn) ning oksidlanish darajasi necha?", a: "+7", w: ["+4", "+6", "+2"], e: "K(+1), O(−2)×4=−8 ⇒ +1 + x − 8 = 0 ⇒ x = +7." },
            { q: "H₂SO₄ da oltingugurt (S) ning oksidlanish darajasini aniqlang.", a: "+6", w: ["+4", "−2", "+2"], e: "2(+1) + x + 4(−2) = 0 ⇒ x = +6." },
            { q: "HNO₃ da azot (N) ning oksidlanish darajasi nechaga teng?", a: "+5", w: ["+3", "+4", "−3"], e: "+1 + x + 3(−2) = 0 ⇒ x = +5." },
            { q: "K₂Cr₂O₇ da xrom (Cr) ning oksidlanish darajasini toping.", a: "+6", w: ["+3", "+5", "+7"], e: "2(+1) + 2x + 7(−2) = 0 ⇒ 2x = 12 ⇒ x = +6." },
            { q: "NH₃ molekulasida azot (N) ning oksidlanish darajasi qancha?", a: "−3", w: ["+3", "+5", "0"], e: "H(+1)×3 = +3 ⇒ N ning oksidlanish darajasi −3." },
            { q: "Qaysi modda ishqoriy metall oksidi hisoblanadi?", a: "Na₂O", w: ["CO₂", "SO₃", "Al₂O₃"], e: "Na — ishqoriy metall, Na₂O esa asosli (ishqoriy) oksid." },
            { q: "Amfoter oksidlar qatorini ko'rsating.", a: "Al₂O₃, ZnO", w: ["Na₂O, CaO", "CO₂, SO₂", "K₂O, BaO"], e: "Al₂O₃ va ZnO ham kislotalar, ham ishqorlar bilan reaksiyaga kirishadi." },
            { q: "Qaysi kislota ikki asosli kuchli kislota?", a: "H₂SO₄", w: ["HCl", "HNO₃", "H₂CO₃"], e: "Sulfat kislota (H₂SO₄) ikkita H⁺ ion beruvchi kuchli kislota." }
          ];
          const it = pickOne(pool);
          return { level: "O'rta", topic: "Anorganik kimyo · Oksidlanish darajasi", text: it.q, ans: it.a, wrong: it.w, exp: it.e };
        },
        () => {
          const nNaoh = pickOne([0.2, 0.4, 0.6, 0.8, 1.0, 1.2]);
          const nH2so4 = +(nNaoh / 2).toFixed(2);
          return {
            level: "Murakkab", topic: "Neytrallanish reaksiyasi",
            text: `2NaOH + H₂SO₄ → Na₂SO₄ + 2H₂O tenglama bo'yicha ${nNaoh} mol NaOH ni to'liq neytrallash uchun necha mol H₂SO₄ kerak?`,
            ans: `${nH2so4} mol`,
            wrong: [`${nNaoh} mol`, `${+(nNaoh * 2).toFixed(2)} mol`, `${+(nH2so4 + 0.3).toFixed(2)} mol`],
            exp: `Koeffitsientlar nisbati NaOH : H₂SO₄ = 2 : 1, demak ν(H₂SO₄) = ${nNaoh}/2 = ${nH2so4} mol.`
          };
        },
        () => {
          const sample = pickOne([20, 40, 50, 80, 100]);
          const purity = pickOne([65, 80, 90]);
          // Zn (65 g/mol) + 2HCl -> ZnCl2 + H2 (22.4 L)
          const pureZn = (sample * purity) / 100;
          const molZn = pureZn / 65;
          const volH2 = +(molZn * 22.4).toFixed(2);
          return {
            level: "Murakkab", topic: "Stexiometriya · Aralashmali metall + kislota",
            text: `Tarkibida ${purity}% sof rux (Zn, M = 65 g/mol) bo'lgan ${sample} g texnik rux namunasi mo'l miqdordagi HCl bilan reaksiyaga kiritildi (Zn + 2HCl → ZnCl₂ + H₂↑). Ajralib chiqqan vodorod (H₂) hajmini (n.sh., litr) toping.`,
            ans: `${volH2} L`,
            wrong: [`${+((sample / 65) * 22.4).toFixed(2)} L`, `${+(volH2 * 2).toFixed(2)} L`, `${+(volH2 + 3.2).toFixed(2)} L`],
            exp: `1) m(Zn) = ${sample}·${purity}/100 = ${pureZn} g. 2) ν(Zn) = ${pureZn}/65 ≈ ${molZn.toFixed(3)} mol. 3) V(H₂) = ν·22.4 ≈ ${volH2} L.`
          };
        },
        () => {
          const m1 = pickOne([100, 150, 200, 250]);
          const w1 = pickOne([20, 25, 30, 40]);
          const mWater = pickOne([50, 100, 150]);
          const salt = (m1 * w1) / 100;
          const w2 = +((salt / (m1 + mWater)) * 100).toFixed(1);
          return {
            level: "Murakkab", topic: "Eritmalar · Suyultirish (2-bosqichli)",
            text: `${m1} g ${w1}% li tuz eritmasiga ${mWater} g toza suv qo'shildi. Hosil bo'lgan yangi eritmadagi tuzning massa ulushini (%) toping.`,
            ans: `${w2}%`,
            wrong: [`${w1}%`, `${+(w2 + 4.5).toFixed(1)}%`, `${+(w1 - 5).toFixed(1)}%`],
            exp: `1) Tuz massasi = ${m1}·${w1}/100 = ${salt} g. 2) Yangi eritma massasi = ${m1} + ${mWater} = ${m1 + mWater} g. 3) ω₂ = ${salt}/${m1 + mWater}·100% ≈ ${w2}%.`
          };
        },
        () => {
          const mol = pickOne([0.5, 1.5, 2, 2.5, 3]);
          const dH = pickOne([394, 286, 890]);
          const q = +(mol * dH).toFixed(1);
          return {
            level: "O'rta", topic: "Termokimyo · Reaksiya issiqlik effekti",
            text: `1 mol modda to'liq yonganda ${dH} kJ issiqlik ajraladi (ΔH = −${dH} kJ/mol). ${mol} mol shu modda yonganda qancha issiqlik (kJ) ajraladi?`,
            ans: `${q} kJ`,
            wrong: [`${+(dH / mol).toFixed(1)} kJ`, `${+(q + dH).toFixed(1)} kJ`, `${+(q * 2).toFixed(1)} kJ`],
            exp: `Q = ν · |ΔH| = ${mol} · ${dH} = ${q} kJ.`
          };
        }
      ],
      "Biologiya": [
        () => {
          const n = randInt(12, 36);
          return {
            level: "Oddiy", topic: "Xromosomalar to'plami",
            text: `Organizmning jinsiy hujayrasida n = ${n} xromosoma bo'lsa, somatik hujayradagi diploid to'plam (2n) nechta?`,
            ans: `${2 * n} ta`, wrong: [`${n} ta`, `${Math.round(n / 2)} ta`, `${2 * n + 4} ta`],
            exp: `Diploid to'plam 2n = 2·${n} = ${2 * n}.`
          };
        },
        () => {
          const aPct = randInt(15, 32);
          const gPct = 50 - aPct;
          return {
            level: "O'rta", topic: "Chargaff qoidasi (DNK)",
            text: `Ikki zanjirli DNK molekulasida Adenin (A) nukleotidlari ${aPct}% ni tashkil etadi. Guanin (G) nukleotidlari ulushini (%) toping.`,
            ans: `${gPct}%`, wrong: [`${aPct}%`, `${100 - aPct}%`, `${Math.max(5, gPct - 10)}%`],
            exp: `Chargaff qoidasiga ko'ra A + G = 50% ⇒ G = 50% − ${aPct}% = ${gPct}%.`
          };
        },
        () => {
          const gluc = randInt(2, 6);
          const totalAtp = gluc * 38;
          return {
            level: "Murakkab", topic: "Energetik almashinuv (to'liq parchalanish)",
            text: `${gluc} mol glyukoza to'liq (glikoliz + kislorodli bosqichda) parchalanganda jami nechta mol ATF sintezlanadi?`,
            ans: `${totalAtp} mol`, wrong: [`${gluc * 2} mol`, `${gluc * 36} mol`, `${totalAtp + 12} mol`],
            exp: `1 mol glyukozadan 2 + 36 = 38 mol ATF ⇒ ${gluc} · 38 = ${totalAtp} mol ATF.`
          };
        },
        () => {
          const aa = randInt(40, 120);
          const dnaNuc = aa * 6;
          return {
            level: "Murakkab", topic: "DNK → i-RNK → oqsil",
            text: `Polipeptid zanjiri ${aa} ta aminokislotadan iborat bo'lsa, uni kodlovchi qo'sh zanjirli DNK qismidagi jami nukleotidlar sonini toping.`,
            ans: `${dnaNuc} ta`, wrong: [`${aa * 3} ta`, `${aa} ta`, `${aa * 2} ta`],
            exp: `i-RNK da ${aa}·3 ta, qo'sh zanjirli DNK da esa ikki baravar ko'p: ${aa}·6 = ${dnaNuc} ta.`
          };
        },
        () => {
          const aPct = randInt(14, 34);
          const gPct = 50 - aPct;
          return {
            level: "Murakkab", topic: "Molekulyar biologiya · Chargaff qoidasi",
            text: `Ikki zanjirli DNK molekulasida adenin (A) nukleotidlarining ulushi ${aPct}% ni tashkil etsa, guanin (G) ning ulushi qancha (%) bo'ladi?`,
            ans: `${gPct}%`,
            wrong: [`${aPct}%`, `${100 - aPct}%`, `${Math.max(5, 50 - aPct * 2)}%`],
            exp: `Chargaff qoidasiga ko'ra A = T va G = C, shuning uchun A + G = 50% ⇒ G = 50% − ${aPct}% = ${gPct}%.`
          };
        },
        () => {
          const aa = randInt(60, 250);
          const codons = aa;
          const nucl = aa * 3;
          return {
            level: "Murakkab", topic: "Oqsil biosintezi",
            text: `Polipeptid zanjiri ${aa} ta aminokislotadan iborat. Uni kodlovchi i-RNK qismida (stop-kodonni hisobga olmaganda) nechta nukleotid bo'ladi?`,
            ans: `${nucl} ta`,
            wrong: [`${aa * 6} ta`, `${aa * 2} ta`, `${aa + 3} ta`],
            exp: `1 ta aminokislota 1 ta kodon (3 ta nukleotid) bilan kodlanadi: ${aa} · 3 = ${nucl} ta.`
          };
        },
        () => {
          const e0 = pickOne([1000, 2000, 5000, 10000, 20000]);
          const e2 = e0 / 100;
          return {
            level: "O'rta", topic: "Ekologiya · 10% qoidasi",
            text: `Oziq zanjirida produtsentlar (o'simliklar) ${e0} kJ energiya to'plagan. Ikkinchi tartibli konsument (yirtqich) ga 10% qoidasiga ko'ra qancha energiya o'tadi?`,
            ans: `${e2} kJ`,
            wrong: [`${e0 / 10} kJ`, `${e0 / 1000} kJ`, `${e0 / 20} kJ`],
            exp: `Produtsent → 1-konsument (${e0 / 10} kJ) → 2-konsument (${e2} kJ).`
          };
        },
        () => {
          const pool = [
            { q: "Monogibrid chatishtirishda (Aa × Aa) F₂ avlodda genotip bo'yicha ajralish nisbati qanday?", a: "1 : 2 : 1", w: ["3 : 1", "9 : 3 : 3 : 1", "1 : 1"], e: "Aa × Aa → 1 AA : 2 Aa : 1 aa." },
            { q: "Monogibrid to'liq dominantlikda (Aa × Aa) F₂ avlodda fenotip bo'yicha nisbat qanday?", a: "3 : 1", w: ["1 : 2 : 1", "1 : 1", "9 : 3 : 3 : 1"], e: "AA va Aa bir xil dominant belgi beradi: 3 dominant : 1 retsessiv." },
            { q: "Digibrid mustaqil irsiylanishda (AaBb × AaBb) F₂ avlodda fenotip bo'yicha ajralish nisbati qanday?", a: "9 : 3 : 3 : 1", w: ["3 : 1", "1 : 2 : 1", "1 : 1 : 1 : 1"], e: "Mendelning uchinchi qonuniga ko'ra 9 : 3 : 3 : 1." },
            { q: "Tahliliy chatishtirish (Aa × aa) da avlodlar nisbati qanday bo'ladi?", a: "1 : 1", w: ["3 : 1", "1 : 2 : 1", "2 : 1"], e: "Aa × aa → 50% Aa : 50% aa (1 : 1)." }
          ];
          const it = pickOne(pool);
          return { level: "O'rta", topic: "Genetika · Mendel qonunlari", text: it.q, ans: it.a, wrong: it.w, exp: it.e };
        },
        () => {
          const pool = [
            { q: "Hujayraning «energetik stansiyasi» deb ataladigan organoid qaysi?", a: "Mitoxondriya", w: ["Ribosoma", "Golji majmuasi", "Lizosoma"], e: "Mitoxondriya ATF sintezining asosiy markazidir." },
            { q: "Oqsil sintezi bevosita qaysi organoidda amalga oshadi?", a: "Ribosoma", w: ["Mitoxondriya", "Vakuola", "Sentriola"], e: "Ribosomalar i-RNK matritsasida oqsil sintezlaydi." },
            { q: "O'simlik hujayrasida fotosintez qaysi organoidda kechadi?", a: "Xloroplast", w: ["Leykoplast", "Xromoplast", "Peroksisoma"], e: "Xloroplastlarda xlorofill pigmenti yordamida fotosintez boradi." },
            { q: "Odam yuragi nechta kameradan iborat?", a: "4 ta", w: ["2 ta", "3 ta", "5 ta"], e: "Sutemizuvchilar va qushlarda yurak 2 bo'lmacha va 2 qorinchadan iborat." },
            { q: "Qonning qaysi shaklli elementi kislorod tashish vazifasini bajaradi?", a: "Eritrotsit", w: ["Leykotsit", "Trombotsit", "Limfotsit"], e: "Eritrotsitlar tarkibidagi gemoglobin O₂ ni to'qimalarga tashiydi." },
            { q: "Qon ivishida asosiy rol o'ynaydigan qon hujayralari (plastinkalari) nima?", a: "Trombotsitlar", w: ["Eritrotsitlar", "Leykotsitlar", "Neytrofillar"], e: "Trombotsitlar shikastlangan joyda tromb hosil qiladi." },
            { q: "Odam organizmida insulin gormonini qaysi bez ishlab chiqaradi?", a: "Oshqozon osti bezi", w: ["Qalqonsimon bez", "Buyrak usti bezi", "Gipofiz"], e: "Oshqozon osti bezidagi Langergans orolchalari insulin ajratadi." },
            { q: "DNK ning qaysi azotli asosi RNK tarkibida uchramaydi?", a: "Timin (T)", w: ["Adenin (A)", "Guanin (G)", "Sitozin (C)"], e: "RNK da timin (T) o'rnida uratsil (U) bo'ladi." }
          ];
          const it = pickOne(pool);
          return { level: "Oddiy", topic: "Hujayra va odam anatomiyasi", text: it.q, ans: it.a, wrong: it.w, exp: it.e };
        },
        () => {
          const total = pickOne([400, 600, 800, 1000, 1200]);
          const aPct = pickOne([15, 20, 25, 30]);
          const aCount = (total * aPct) / 100;
          const gCount = (total / 2) - aCount;
          const hBonds = aCount * 2 + gCount * 3;
          return {
            level: "Murakkab", topic: "DNK · Chargaff + vodorod bog'lari (2-bosqichli)",
            text: `Jami ${total} ta nukleotiddan iborat ikki zanjirli DNK fragmentida adenin (A) ulushi ${aPct}% ni tashkil qiladi. Ushbu DNK dagi jami vodorod bog'lari sonini toping (A=T orasida 2 ta, G≡C orasida 3 ta).`,
            ans: `${hBonds} ta`,
            wrong: [`${total} ta`, `${aCount * 2 + gCount * 2} ta`, `${hBonds + 50} ta`],
            exp: `A = T = ${aCount} ta, G = C = ${gCount} ta. Vodorod bog'lari = 2·${aCount} + 3·${gCount} = ${hBonds} ta.`
          };
        },
        () => {
          const svg = `<svg viewBox="0 0 320 190" xmlns="http://www.w3.org/2000/svg">
            <rect x="0" y="0" width="320" height="190" rx="12" fill="#f8fafc"/>
            <text x="160" y="22" text-anchor="middle" font-size="11.5" font-weight="bold" fill="#1e3a8a">Pennet katagi: Aa × Aa</text>
            <g font-size="12" font-weight="bold" text-anchor="middle">
              <text x="125" y="48" fill="#334155">A</text>
              <text x="205" y="48" fill="#334155">a</text>
              <text x="68" y="88" fill="#334155">A</text>
              <text x="68" y="142" fill="#334155">a</text>
              <rect x="85" y="58" width="80" height="52" fill="#dbeafe" stroke="#2563eb" stroke-width="1.5"/>
              <text x="125" y="89" fill="#1e3a8a">AA</text>
              <rect x="165" y="58" width="80" height="52" fill="#fef3c7" stroke="#d97706" stroke-width="1.5"/>
              <text x="205" y="89" fill="#92400e">Aa</text>
              <rect x="85" y="110" width="80" height="52" fill="#fef3c7" stroke="#d97706" stroke-width="1.5"/>
              <text x="125" y="141" fill="#92400e">Aa</text>
              <rect x="165" y="110" width="80" height="52" fill="#fee2e2" stroke="#dc2626" stroke-width="1.5"/>
              <text x="205" y="141" fill="#991b1b">?</text>
            </g>
          </svg>`;
          const pool = [
            { q: "Chizmadagi Pennet katagiga (Aa × Aa) ko'ra noma'lum katak genotipi va retsessiv fenotip ulushini (%) toping.", a: "aa (25%)", w: ["Aa (50%)", "AA (25%)", "aa (50%)"], e: "4 ta teng ehtimolli kombinatsiyadan 1 tasi aa — ya'ni 25%." },
            { q: "Chizmadagi Pennet katagiga ko'ra geterozigota (Aa) avlodlarning foiz ulushi qancha?", a: "50%", w: ["25%", "75%", "100%"], e: "4 ta katakdan 2 tasi Aa (geterozigota) = 50%." },
            { q: "Chizmadagi chatishtirishda dominant belgi namoyon bo'ladigan avlodlar ulushi (%) qancha?", a: "75%", w: ["25%", "50%", "100%"], e: "AA + Aa + Aa = 3/4 = 75%." }
          ];
          const it = pickOne(pool);
          return { level: "O'rta", topic: "Genetika · Pennet katagi tahlili (SVG)", text: it.q, svg, ans: it.a, wrong: it.w, exp: it.e };
        },
        () => {
          const pred = pickOne([2, 5, 8, 12, 20]); // kg
          const prod = pred * 1000;
          const svg = `<svg viewBox="0 0 320 190" xmlns="http://www.w3.org/2000/svg">
            <rect x="0" y="0" width="320" height="190" rx="12" fill="#f8fafc"/>
            <polygon points="160,24 128,62 192,62" fill="#dc2626"/>
            <text x="160" y="54" text-anchor="middle" font-size="9.5" fill="#fff" font-weight="bold">${pred} kg</text>
            <polygon points="122,66 198,66 226,104 94,104" fill="#f59e0b"/>
            <text x="160" y="89" text-anchor="middle" font-size="9.5" fill="#fff" font-weight="bold">2-konsument</text>
            <polygon points="88,108 232,108 260,146 60,146" fill="#2563eb"/>
            <text x="160" y="131" text-anchor="middle" font-size="9.5" fill="#fff" font-weight="bold">1-konsument</text>
            <polygon points="54,150 266,150 294,180 26,180" fill="#16a34a"/>
            <text x="160" y="169" text-anchor="middle" font-size="10" fill="#fff" font-weight="bold">Produtsent = ? kg</text>
          </svg>`;
          return {
            level: "Murakkab", topic: "Ekologiya · Biomassa piramidasi (SVG)",
            text: `Rasmdagi 4 pog'onali oziq piramidasida eng yuqori yirtqichning massasi ${pred} kg. 10% qoidasiga ko'ra uni boqish uchun qancha produtsent (o'simlik) biomassasi (kg) zarur?`,
            svg,
            ans: `${prod} kg`,
            wrong: [`${pred * 100} kg`, `${pred * 10} kg`, `${pred * 10000} kg`],
            exp: `Har bir pog'onada massa 10 marta kamayadi (3 marta o'tish): ${pred} × 10 × 10 × 10 = ${prod} kg.`
          };
        }
      ],
      "Ingliz tili": [
        () => {
          const item = pickOne([
            { q: "She usually ___ to the library before her classes start.", ans: "goes", wrong: ["go", "going", "gone"] },
            { q: "We ___ in Karmana for ten years now.", ans: "have lived", wrong: ["lived", "are living", "live"] },
            { q: "He bought ___ interesting book about astronomy yesterday.", ans: "an", wrong: ["a", "the", "—"] },
            { q: "The students are interested ___ modern robotics.", ans: "in", wrong: ["on", "at", "with"] },
            { q: "This exercise is ___ than the previous one.", ans: "easier", wrong: ["more easy", "easiest", "easy"] },
            { q: "They ___ football when it suddenly started to rain.", ans: "were playing", wrong: ["played", "have played", "play"] },
            { q: "You ___ wear a seatbelt while driving; it is the law.", ans: "must", wrong: ["might", "could", "needn't"] },
            { q: "How ___ homework do you have for tomorrow?", ans: "much", wrong: ["many", "few", "several"] },
            { q: "There isn't ___ milk left in the fridge.", ans: "any", wrong: ["some", "many", "a few"] },
            { q: "She speaks English very ___, so everyone understands her.", ans: "fluently", wrong: ["fluent", "fluency", "more fluent"] }
          ]);
          return {
            level: "Oddiy", topic: "Core English Grammar (A2–B1)",
            text: `Choose the correct answer: "${item.q}"`,
            ans: item.ans, wrong: item.wrong,
            exp: `Correct completion: "${item.q.replace('___', item.ans)}".`
          };
        },
        () => {
          const item = pickOne([
            { q: "By the time the train arrived, we ___ for forty minutes.", ans: "had been waiting", wrong: ["have waited", "waited", "are waiting"] },
            { q: "If she ___ harder last term, she would have passed the scholarship exam.", ans: "had studied", wrong: ["studied", "would study", "studies"] },
            { q: "Neither the teacher nor the students ___ satisfied with the delay.", ans: "were", wrong: ["was", "is", "has been"] },
            { q: "He insisted on ___ the report before submitting it.", ans: "reviewing", wrong: ["review", "to review", "reviewed"] },
            { q: "The new library ___ by the local municipality next month.", ans: "will be opened", wrong: ["will open", "opened", "has open"] },
            { q: "She asked me where I ___ my English certificate.", ans: "had taken", wrong: ["have take", "did took", "am take"] },
            { q: "Not only ___ late, but he also forgot his presentation.", ans: "was he", wrong: ["he was", "he did", "did he"] },
            { q: "I wish I ___ more time to prepare for the university test.", ans: "had", wrong: ["have", "will have", "am having"] },
            { q: "The essay, ___ was written in 2025, won the national prize.", ans: "which", wrong: ["who", "where", "whom"] },
            { q: "Hardly had we entered the hall ___ the lecture began.", ans: "when", wrong: ["than", "then", "which"] },
            { q: "Despite ___ tired, Aziza completed all 90 questions.", ans: "being", wrong: ["be", "to be", "she was"] },
            { q: "The manager made every employee ___ the safety rules.", ans: "sign", wrong: ["to sign", "signing", "signed"] },
            { q: "Scarcely ___ the announcement when people started clapping.", ans: "had he finished", wrong: ["he finished", "he had finished", "did he finish"] },
            { q: "Had I known about the traffic, I ___ earlier.", ans: "would have left", wrong: ["will leave", "left", "would leave"] }
          ]);
          return {
            level: "Murakkab", topic: "B1–B2 Grammar & Structure (DTM/CEFR)",
            text: `Choose the grammatically correct option: "${item.q}"`,
            ans: item.ans, wrong: item.wrong,
            exp: `Correct structure: "${item.q.replace('___', item.ans)}".`
          };
        },
        () => {
          const item = pickOne([
            { w: "abundant", ans: "plentiful", wrong: ["scarce", "fragile", "uncertain"] },
            { w: "mitigate", ans: "reduce in severity", wrong: ["intensify", "ignore completely", "celebrate"] },
            { w: "feasible", ans: "possible to achieve", wrong: ["impossible", "illegal", "accidental"] },
            { w: "reluctant", ans: "unwilling / hesitant", wrong: ["eager", "confident", "wealthy"] },
            { w: "deteriorate", ans: "become worse", wrong: ["improve rapidly", "stay constant", "disappear"] },
            { w: "comprehensive", ans: "thorough and complete", wrong: ["incomplete", "brief", "confusing"] },
            { w: "ambiguous", ans: "unclear / having multiple meanings", wrong: ["obvious", "precise", "simple"] },
            { w: "resilient", ans: "able to recover quickly", wrong: ["weak", "stubborn", "careless"] },
            { w: "crucial", ans: "extremely important", wrong: ["optional", "minor", "delayed"] },
            { w: "inevitable", ans: "unavoidable / certain to happen", wrong: ["preventable", "rare", "surprising"] },
            { w: "enhance", ans: "improve the quality of", wrong: ["damage", "reduce", "postpone"] },
            { w: "fluctuate", ans: "rise and fall irregularly", wrong: ["remain fixed", "stop suddenly", "double once"] }
          ]);
          return {
            level: "O'rta", topic: "Academic Vocabulary (CEFR B2)",
            text: `Select the closest synonym for the word "${item.w}":`,
            ans: item.ans, wrong: item.wrong,
            exp: `"${item.w}" means "${item.ans}".`
          };
        },
        () => {
          const item = pickOne([
            { ctx: "She had to ___ the meeting until Friday because of the storm.", ans: "put off", wrong: ["put on", "put up", "put out"] },
            { ctx: "Don't ___ your dreams even when the exam feels hard.", ans: "give up", wrong: ["give in to", "give out", "give off"] },
            { ctx: "Researchers ___ a detailed survey across 26 schools.", ans: "carried out", wrong: ["carried on", "carried away", "carried off"] },
            { ctx: "I accidentally ___ my old classmate at the train station.", ans: "ran into", wrong: ["ran out of", "ran over", "ran away"] },
            { ctx: "We have ___ paper, so please buy another pack.", ans: "run out of", wrong: ["run into", "put off", "looked after"] },
            { ctx: "Could you ___ the meaning of this term in the dictionary?", ans: "look up", wrong: ["look after", "look into", "look out"] },
            { ctx: "He decided to ___ the job offer in another city.", ans: "turn down", wrong: ["turn up", "turn into", "turn on"] },
            { ctx: "The committee will ___ the cause of the low scores.", ans: "look into", wrong: ["look up", "give up", "call off"] }
          ]);
          return {
            level: "O'rta", topic: "Phrasal Verbs in Context",
            text: `Complete the sentence with the right phrasal verb: "${item.ctx}"`,
            ans: item.ans, wrong: item.wrong,
            exp: `"${item.ans}" fits the context: "${item.ctx.replace('___', item.ans)}".`
          };
        },
        () => {
          const pool = [
            { q: "If I ___ harder last year, I would have passed the exam with a high score.", a: "had studied", w: ["studied", "would study", "have studied"], e: "Third Conditional: If + Past Perfect (had studied), would have + V3." },
            { q: "If she ___ enough money, she would buy a new laptop for university.", a: "had", w: ["has", "have", "would have"], e: "Second Conditional: If + Past Simple (had), would + V1." },
            { q: "The new school building ___ by the local construction team next month.", a: "will be finished", w: ["will finish", "is finishing", "finished"], e: "Future Simple Passive: will be + V3." },
            { q: "Unless it ___ tomorrow, we will hold the football match outdoors.", a: "rains", w: ["will rain", "don't rain", "rained"], e: "First Conditional: after 'unless', use Present Simple (rains)." },
            { q: "This book ___ into more than twenty languages since 2015.", a: "has been translated", w: ["translated", "was translating", "is translated"], e: "Present Perfect Passive with 'since': has been + V3." }
          ];
          const it = pickOne(pool);
          return { level: "Murakkab", topic: "Ingliz tili · Conditionals & Passive", text: it.q, ans: it.a, wrong: it.w, exp: it.e };
        },
        () => {
          const pool = [
            { q: "Please ___ your shoes before entering the laboratory.", a: "take off", w: ["put on", "give up", "turn down"], e: "'take off' — yechmoq (kiyim/oyoq kiyim)." },
            { q: "She never ___ even when the math problems were very difficult.", a: "gave up", w: ["got up", "turned on", "looked after"], e: "'give up' — taslim bo'lmoq / tashlab qo'ymoq." },
            { q: "Can you ___ my little brother while I go to the library?", a: "look after", w: ["look for", "look up", "look at"], e: "'look after' — g'amxo'rlik qilmoq, qarab turmoq." },
            { q: "He is very good ___ solving logical puzzles quickly.", a: "at", w: ["in", "on", "for"], e: "Correct collocation: 'good at + V-ing / noun'." },
            { q: "We are really looking forward ___ meeting our new teacher.", a: "to", w: ["at", "for", "with"], e: "'look forward to + V-ing' — intizorlik bilan kutmoq." }
          ];
          const it = pickOne(pool);
          return { level: "O'rta", topic: "Ingliz tili · Phrasal Verbs & Prepositions", text: it.q, ans: it.a, wrong: it.w, exp: it.e };
        },
        () => {
          const pool = [
            {
              q: "READING: «Solar energy has become one of the fastest-growing renewable sources in Central Asia. Because the region receives over 300 sunny days per year, large solar plants can significantly reduce reliance on fossil fuels while cutting carbon emissions.»\n\nWhat is the main reason Central Asia is well suited for solar power?",
              a: "It receives a very high number of sunny days annually",
              w: ["It has no fossil fuels at all", "Solar panels cost nothing in the region", "It rains almost every week"],
              e: "The passage states: 'Because the region receives over 300 sunny days per year'."
            },
            {
              q: "READING: «Unlike memorizing isolated word lists, reading short authentic articles helps language learners understand how grammar and vocabulary work together in natural context. Over time, this habit dramatically improves both comprehension and writing speed.»\n\nWhat does the author recommend instead of memorizing isolated word lists?",
              a: "Reading short authentic articles in context",
              w: ["Skipping grammar completely", "Listening only to music", "Translating every single word into a notebook"],
              e: "Directly stated: 'Unlike memorizing isolated word lists, reading short authentic articles helps...'."
            },
            {
              q: "READING: «Many modern cities are expanding bicycle lanes to decrease traffic congestion. Studies show that when safe lanes exist, up to a third of commuters living within five kilometers choose cycling over driving.»\n\nAccording to the text, what encourages commuters to switch to cycling?",
              a: "The availability of safe bicycle lanes",
              w: ["Free car parking downtown", "Higher bus ticket prices", "Longer distances to work"],
              e: "The text says: 'when safe lanes exist, up to a third of commuters... choose cycling'."
            }
          ];
          const it = pickOne(pool);
          return { level: "Murakkab", topic: "Ingliz tili · Reading Comprehension (B1–B2)", text: it.q, ans: it.a, wrong: it.w, exp: it.e };
        },
        () => {
          const pool = [
            {
              q: "READING: «Sleep plays a vital role in memory consolidation. Students who pull all-nighters before an exam often forget complex formulas, whereas those who sleep 7–8 hours recall information far more accurately.»\n\nThe word 'vital' in the passage is closest in meaning to:",
              a: "Essential",
              w: ["Optional", "Harmful", "Temporary"],
              e: "'vital' means extremely important / essential."
            },
            {
              q: "READING: «Although electronic books are convenient for travel, many readers still prefer printed editions because paper pages do not cause eye strain during long study sessions.»\n\nWhich statement is TRUE according to the passage?",
              a: "Printed books are preferred by many for long study sessions",
              w: ["Electronic books cannot be taken on trips", "Paper books are always cheaper", "Nobody reads printed books anymore"],
              e: "The passage notes many still prefer printed editions to avoid eye strain."
            }
          ];
          const it = pickOne(pool);
          return { level: "O'rta", topic: "Ingliz tili · Reading (Vocabulary & Detail)", text: it.q, ans: it.a, wrong: it.w, exp: it.e };
        }
      ],
      "Geografiya": [
        () => {
          const lonDiff = pickOne([30, 45, 60, 75, 90, 120]);
          const hrs = lonDiff / 15;
          return {
            level: "O'rta", topic: "Mahalliy vaqt va meridianlar",
            text: `Ikki shahar orasidagi geografik uzunlik farqi ${lonDiff}°. Ularning mahalliy vaqtlari orasidagi farq necha soat?`,
            ans: `${hrs} soat`, wrong: [`${hrs * 2} soat`, `${Math.max(1, hrs - 1)} soat`, `${lonDiff / 10} soat`],
            exp: `Yer 1 soatda 15° ga aylanadi ⇒ ${lonDiff}° / 15° = ${hrs} soat.`
          };
        },
        () => {
          const hKm = randInt(2, 5);
          const tBase = randInt(18, 32);
          const tTop = tBase - hKm * 6;
          return {
            level: "Murakkab", topic: "Balandlik bo'yicha harorat o'zgarishi",
            text: `Tog' etagida harorat +${tBase}°C bo'lsa, ${hKm} km balandlikdagi cho'qqida taxminan necha °C bo'ladi (har 1 km da −6°C)?`,
            ans: `${tTop}°C`, wrong: [`${tBase + hKm * 6}°C`, `${tBase - hKm * 3}°C`, `${tTop + 5}°C`],
            exp: `Δt = ${hKm} · 6 = ${hKm * 6}°C ⇒ ${tBase} − ${hKm * 6} = ${tTop}°C.`
          };
        },
        () => {
          const scaleKm = pickOne([1, 2, 5, 10, 20, 25, 50]);
          const cm = randInt(3, 14);
          const dist = scaleKm * cm;
          return {
            level: "Oddiy", topic: "Xaritashunoslik · Masshtab",
            text: `Xarita masshtabi 1:${scaleKm}00 000 ga teng (1 sm = ${scaleKm} km). Xaritada ikki shahar orasidagi masofa ${cm} sm bo'lsa, haqiqiy masofa necha km?`,
            ans: `${dist} km`,
            wrong: [`${dist + scaleKm * 2} km`, `${+(dist / 2).toFixed(1)} km`, `${cm * 10} km`],
            exp: `Haqiqiy masofa = ${cm} sm · ${scaleKm} km/sm = ${dist} km.`
          };
        },
        () => {
          const tBase = randInt(16, 34);
          const hKm = pickOne([1, 1.5, 2, 2.5, 3, 4, 5]);
          const drop = hKm * 6;
          const tTop = +(tBase - drop).toFixed(1);
          return {
            level: "O'rta", topic: "Atmosfera · Harorat gradienti",
            text: `Tog' etagida havo harorati +${tBase}°C ga teng. Agar har 1000 m ko'tarilganda harorat 6°C ga pasaysa, ${hKm * 1000} m balandlikda harorat necha °C bo'ladi?`,
            ans: `${tTop >= 0 ? "+" : ""}${tTop}°C`,
            wrong: [`+${tBase + drop}°C`, `${+(tTop + 4).toFixed(1)}°C`, `${+(tTop - 6).toFixed(1)}°C`],
            exp: `Δt = ${hKm} · 6 = ${drop}°C. Yuqorida: ${tBase} − ${drop} = ${tTop}°C.`
          };
        },
        () => {
          const lonDiff = pickOne([15, 30, 45, 60, 75, 90, 105, 120]);
          const hours = lonDiff / 15;
          return {
            level: "Murakkab", topic: "Vaqt mintaqalari",
            text: `Ikki punkt orasidagi geografik uzunlik farqi ${lonDiff}° ni tashkil etadi. Ularning mahalliy vaqtlari o'rtasidagi farq necha soat?`,
            ans: `${hours} soat`,
            wrong: [`${hours + 1} soat`, `${+(lonDiff / 10).toFixed(1)} soat`, `${hours * 2} soat`],
            exp: `Yer 1 soatda 15° aylanadi: ${lonDiff}° / 15° = ${hours} soat.`
          };
        },
        () => {
          const pop = randInt(40, 240) * 1000;
          const area = pickOne([1000, 2000, 4000, 5000]);
          const density = +(pop / area).toFixed(1);
          return {
            level: "O'rta", topic: "Aholi geografiyasi · Zichlik",
            text: `Hududning maydoni ${area} km², aholisi esa ${pop.toLocaleString("en-US")} kishi. Aholi zichligini (kishi/km²) toping.`,
            ans: `${density} kishi/km²`,
            wrong: [`${+(density * 2).toFixed(1)} kishi/km²`, `${+(density / 2).toFixed(1)} kishi/km²`, `${+(density + 15).toFixed(1)} kishi/km²`],
            exp: `Zichlik = Aholi / Maydon = ${pop} / ${area} = ${density} kishi/km².`
          };
        },
        () => {
          const pool = [
            { q: "O'zbekistonning eng uzun daryosi qaysi?", a: "Sirdaryo", w: ["Amudaryo", "Zarafshon", "Qashqadaryo"], e: "Sirdaryo umumiy uzunligi bo'yicha O'zbekiston va Markaziy Osiyodagi eng uzun daryo." },
            { q: "O'zbekistonning eng yirik cho'li qaysi?", a: "Qizilqum", w: ["Qoraqum", "Mirzacho'l", "Ustyurt"], e: "Qizilqum cho'li mamlakat shimoli-g'arbida keng maydonni egallaydi." },
            { q: "O'zbekistonning eng baland nuqtasi (4643 m) qaysi cho'qqi?", a: "Hazrat Sulton", w: ["Chimyon", "Beshqozon", "Oqtosh"], e: "Hazrat Sulton cho'qqisi Hisor tizmasida joylashgan." },
            { q: "Navoiy viloyati ma'muriy maydoni jihatidan O'zbekistonda nechanchi o'rinda turadi?", a: "1-o'rinda", w: ["2-o'rinda", "3-o'rinda", "5-o'rinda"], e: "Navoiy viloyati maydoni bo'yicha O'zbekistonning eng katta viloyati." },
            { q: "O'zbekiston nechta davlat bilan chegaradosh?", a: "5 ta", w: ["4 ta", "6 ta", "7 ta"], e: "Qozog'iston, Qirg'iziston, Tojikiston, Afg'oniston va Turkmaniston bilan." },
            { q: "Qaysi daryo Farg'ona vodiysidan oqib o'tadi?", a: "Sirdaryo", w: ["Zarafshon", "Surxondaryo", "Chirchiq"], e: "Sirdaryo Norin va Qoradaryoning qo'shilishidan Farg'ona vodiysida hosil bo'ladi." },
            { q: "O'zbekistondagi eng yirik tabiiy-texnogen ko'l qaysi?", a: "Aydarko'l", w: ["Tuzkon", "Sariqamish", "Sudochye"], e: "Aydar-Arnasoy ko'llar tizimi tarkibidagi Aydarko'l mamlakatning eng katta ko'lidir." }
          ];
          const it = pickOne(pool);
          return { level: "Oddiy", topic: "O'zbekiston tabiiy geografiyasi", text: it.q, ans: it.a, wrong: it.w, exp: it.e };
        },
        () => {
          const pool = [
            { q: "Yer yuzidagi eng chuqur botiq (Mariana chuqurligi) qaysi okeanda joylashgan?", a: "Tinch okeani", w: ["Atlantika okeani", "Hind okeani", "Shimoliy Muz okeani"], e: "Mariana chuqurligi Tinch okeanining g'arbiy qismida (~11 022 m)." },
            { q: "Dunyodagi eng baland tog' cho'qqisi (Jomolungma / Everest) qaysi tog' tizmasida?", a: "Himolay", w: ["And", "Alp", "Pomir"], e: "Everest (8848 m) Himolay tog'larida joylashgan." },
            { q: "Aholisi bo'yicha eng katta materik qaysi?", a: "Yevrosiyo", w: ["Afrika", "Shimoliy Amerika", "Janubiy Amerika"], e: "Yevrosiyoda dunyo aholisining 70% dan ortig'i yashaydi." },
            { q: "Dunyodagi eng katta orol qaysi?", a: "Grenlandiya", w: ["Madagaskar", "Borneo", "Islandiya"], e: "Grenlandiya — Shimoliy Amerika qit'asiga tegishli eng katta orol." },
            { q: "Qaysi davlat poytaxti Ottava?", a: "Kanada", w: ["Avstraliya", "Braziliya", "Shveysariya"], e: "Kanadaning poytaxti — Ottava." },
            { q: "Dunyodagi eng uzun tog' tizmasi (quruqlikda) qaysi?", a: "And tog'lari", w: ["Himolay", "Ural", "Alp"], e: "Janubiy Amerikadagi And tog'lari ~7000 km ga cho'zilgan." },
            { q: "Ekvator chizig'i qaysi materikni deyarli o'rtasidan kesib o'tadi?", a: "Afrika", w: ["Yevrosiyo", "Avstraliya", "Shimoliy Amerika"], e: "Ekvator Afrikani Shimoliy va Janubiy yarim sharlarga deyarli teng bo'ladi." }
          ];
          const it = pickOne(pool);
          return { level: "O'rta", topic: "Jahon geografiyasi", text: it.q, ans: it.a, wrong: it.w, exp: it.e };
        },
        () => {
          const seasons = ["Qish", "Bahor", "Yoz", "Kuz"];
          const tMin = randInt(-6, 4);
          const tMax = randInt(24, 38);
          const temps = [tMin, Math.round((tMin + tMax) / 2) - 2, tMax, Math.round((tMin + tMax) / 2)];
          const amp = tMax - tMin;
          const pts = temps.map((t, i) => `${68 + i * 62},${125 - (t + 10) * 2}`).join(" ");
          const labels = seasons.map((s, i) =>
            `<circle cx="${68 + i * 62}" cy="${125 - (temps[i] + 10) * 2}" r="4" fill="#dc2626"/>
             <text x="${68 + i * 62}" y="${115 - (temps[i] + 10) * 2}" text-anchor="middle" font-size="10" font-weight="bold" fill="#991b1b">${temps[i]}°C</text>
             <text x="${68 + i * 62}" y="170" text-anchor="middle" font-size="10.5" fill="#334155">${s}</text>`
          ).join("");
          const svg = `<svg viewBox="0 0 320 190" xmlns="http://www.w3.org/2000/svg">
            <rect x="0" y="0" width="320" height="190" rx="12" fill="#f8fafc"/>
            <line x1="36" y1="150" x2="292" y2="150" stroke="#64748b" stroke-width="1.5"/>
            <polyline fill="none" stroke="#dc2626" stroke-width="2.5" points="${pts}"/>
            ${labels}
            <text x="160" y="20" text-anchor="middle" font-size="11" font-weight="bold" fill="#1e3a8a">Yillik harorat grafigi (°C)</text>
          </svg>`;
          return {
            level: "O'rta", topic: "Iqlimshunoslik · Harorat amplitudasi (SVG)",
            text: `Grafikda hududning fasllar bo'yicha o'rtacha havo harorati ko'rsatilgan. Yillik harorat amplitudasini (°C) toping.`,
            svg,
            ans: `${amp}°C`,
            wrong: [`${tMax + tMin}°C`, `${Math.round(amp / 2)}°C`, `${amp + 5}°C`],
            exp: `Amplituda = eng yuqori − eng past harorat = ${tMax} − (${tMin}) = ${amp}°C.`
          };
        }
      ],
      "Informatika": [
        () => {
          const num = randInt(19, 125);
          const bin = num.toString(2);
          return {
            level: "O'rta", topic: "Sanoq sistemalari",
            text: `O'nlik sanoq sistemasidagi ${num} sonining ikkilik sanoq sistemasidagi ko'rinishini toping.`,
            ans: bin, wrong: [(num + 1).toString(2), (num - 2).toString(2), (num + 4).toString(2)],
            exp: `${num}₁₀ = ${bin}₂.`
          };
        },
        () => {
          const kb = pickOne([2, 4, 8, 16]);
          const bytes = kb * 1024;
          return {
            level: "Oddiy", topic: "Axborot hajmi",
            text: `${kb} KB (kilobayt) axborot necha baytga teng?`,
            ans: `${bytes} bayt`, wrong: [`${kb * 1000} bayt`, `${kb * 512} bayt`, `${bytes * 2} bayt`],
            exp: `1 KB = 1024 bayt ⇒ ${kb}·1024 = ${bytes} bayt.`
          };
        },
        () => {
          const a = pickOne([0, 1]), b = pickOne([0, 1]), c = pickOne([0, 1]);
          const res = ((a && b) || (!c ? 1 : 0)) ? 1 : 0;
          return {
            level: "Murakkab", topic: "Mantiqiy amallar (Boolean)",
            text: `A = ${a}, B = ${b}, C = ${c} bo'lsa, (A AND B) OR (NOT C) ifodaning qiymatini toping.`,
            ans: `${res}`, wrong: [`${res ? 0 : 1}`, "2", "aniqlanmaydi"],
            exp: `(${a} AND ${b}) = ${a && b}, NOT ${c} = ${c ? 0 : 1} ⇒ natija ${res}.`
          };
        },
        () => {
          const dec = randInt(19, 63);
          const bin = dec.toString(2);
          return {
            level: "Oddiy", topic: "Sanoq sistemalari · Ikkilik",
            text: `O'nlik sanoq sistemasidagi ${dec}₁₀ sonini ikkilik sanoq sistemasiga o'tkazing.`,
            ans: `${bin}₂`,
            wrong: [`${(dec + 1).toString(2)}₂`, `${(dec - 2).toString(2)}₂`, `${(dec + 4).toString(2)}₂`],
            exp: `${dec} sonini ketma-ket 2 ga bo'lib qoldiqlarni teskari yozsak: ${bin}₂.`
          };
        },
        () => {
          const hex = randInt(26, 200);
          const hexStr = hex.toString(16).toUpperCase();
          return {
            level: "Murakkab", topic: "Sanoq sistemalari · O'n oltilik",
            text: `O'n oltilik sanoq sistemasidagi ${hexStr}₁₆ sonining o'nlik sanoq sistemasidagi qiymatini toping.`,
            ans: `${hex}₁₀`,
            wrong: [`${hex + 16}₁₀`, `${hex - 10}₁₀`, `${hex + 6}₁₀`],
            exp: `${hexStr}₁₆ ni darajalar bo'yicha yoyish natijasida ${hex}₁₀ hosil bo'ladi.`
          };
        },
        () => {
          const mb = pickOne([2, 4, 5, 8, 10]);
          const kb = mb * 1024;
          return {
            level: "O'rta", topic: "Axborot hajmini o'lchash",
            text: `${mb} MB (megabayt) axborot necha KB (kilobayt) ga teng?`,
            ans: `${kb} KB`,
            wrong: [`${mb * 1000} KB`, `${mb * 512} KB`, `${kb + 1024} KB`],
            exp: `1 MB = 1024 KB ⇒ ${mb} MB = ${mb} · 1024 = ${kb} KB.`
          };
        },
        () => {
          const a = pickOne([0, 1]), b = pickOne([0, 1]), c = pickOne([0, 1]);
          const res = (a && b) || (!c ? 1 : 0) ? 1 : 0;
          return {
            level: "O'rta", topic: "Mantiqiy ifodalar",
            text: `A = ${a}, B = ${b}, C = ${c} bo'lganda (A AND B) OR (NOT C) mantiqiy ifodaning qiymatini toping.`,
            ans: `${res}`,
            wrong: [`${res === 1 ? 0 : 1}`, "2", "aniqlanmagan"],
            exp: `A AND B = ${a && b ? 1 : 0}, NOT C = ${!c ? 1 : 0}. OR amali natijasi: ${res}.`
          };
        },
        () => {
          const n = randInt(4, 9);
          const start = randInt(1, 3);
          let s = 0;
          for (let i = start; i <= n; i++) s += i;
          return {
            level: "Murakkab", topic: "Algoritmlash · Python sikl",
            text: `Quyidagi Python kodi bajarilganda ekranga nima chiqadi? s = 0; for i in range(${start}, ${n + 1}): s += i; print(s)`,
            ans: `${s}`,
            wrong: [`${s - n}`, `${s + n}`, `${s - start}`],
            exp: `range(${start}, ${n + 1}) ${start} dan ${n} gacha sonlarni oladi. Yig'indi s = ${s}.`
          };
        }
      ],
      "Rus tili": [
        () => {
          const item = pickOne([
            { q: "Мы долго готовились ___ итоговому экзамену.", ans: "к", wrong: ["на", "в", "о"] },
            { q: "Ученик решил задачу ___ помощью учителя.", ans: "с", wrong: ["от", "по", "за"] },
            { q: "Она гордится ___ результатами.", ans: "своими", wrong: ["своих", "своим", "своему"] },
            { q: "Дети поехали ___ экскурсию в Самарканд.", ans: "на", wrong: ["в", "к", "о"] },
            { q: "Он интересуется ___ литературой.", ans: "русской", wrong: ["русская", "русскойо", "русскую"] },
            { q: "Мы встретились ___ библиотеке после уроков.", ans: "в", wrong: ["на", "к", "от"] },
            { q: "Эта книга предназначена ___ старшеклассников.", ans: "для", wrong: ["от", "по", "у"] },
            { q: "Спасибо ___ помощь и поддержку!", ans: "за", wrong: ["на", "в", "о"] },
            { q: "Успех зависит ___ ежедневного труда.", ans: "от", wrong: ["из", "для", "к"] },
            { q: "Учитель объяснил тему ___ доске.", ans: "на", wrong: ["в", "под", "к"] }
          ]);
          return {
            level: "Oddiy", topic: "Предлоги и падежи",
            text: `Выберите правильный вариант: «${item.q}»`,
            ans: item.ans, wrong: item.wrong,
            exp: `Правильный вариант: «${item.q.replace('___', item.ans)}».`
          };
        },
        () => {
          const item = pickOne([
            { q: "Ученики ___ готовятся к поступлению в вуз.", ans: "усердно", wrong: ["усердный", "усердная", "усердные"] },
            { q: "Мы пришли рано, ___ успеть повторить правила.", ans: "чтобы", wrong: ["потому", "если", "хотя"] },
            { q: "Он не пришёл на занятие, ___ заболел.", ans: "потому что", wrong: ["чтобы", "несмотря на", "если"] },
            { q: "___ погода была холодной, мы пошли в парк.", ans: "Хотя", wrong: ["Потому что", "Чтобы", "Так как"] },
            { q: "Если ты ___ больше читать, твой словарь расширится.", ans: "будешь", wrong: ["будет", "был", "будем"] },
            { q: "Письмо было ___ аккуратным почерком.", ans: "написано", wrong: ["написал", "пишет", "написанный"] },
            { q: "Книга, ___ я читаю сейчас, очень увлекательная.", ans: "которую", wrong: ["который", "которой", "которая"] },
            { q: "В классе не ___ ни одного опоздавшего.", ans: "было", wrong: ["были", "был", "быть"] },
            { q: "Студенты успешно ___ сложный проект.", ans: "завершили", wrong: ["завершил", "завершила", "завершит"] },
            { q: "Два ___ лежали на столе рядом с тетрадью.", ans: "учебника", wrong: ["учебников", "учебнику", "учебником"] }
          ]);
          return {
            level: "O'rta", topic: "Синтаксис и согласование",
            text: `Вставьте пропущенное слово: «${item.q}»`,
            ans: item.ans, wrong: item.wrong,
            exp: `Верно: «${item.q.replace('___', item.ans)}».`
          };
        },
        () => {
          const item = pickOne([
            { w: "«Преодолеть»", a: "справиться с трудностью", bad: ["увеличить", "отложить", "потерять"] },
            { w: "«Откровенный»", a: "искренний, честный", bad: ["скрытный", "тихий", "случайный"] },
            { w: "«Надёжный»", a: "верный, вызывающий доверие", bad: ["опасный", "временный", "слабый"] },
            { w: "«Скрупулёзный»", a: "предельно тщательный, точный", bad: ["небрежный", "быстрый", "громкий"] },
            { w: "«Перспектива»", a: "будущая возможность развития", bad: ["прошлая ошибка", "запрет", "граница"] },
            { w: "«Последовательный»", a: "логичный, шаг за шагом", bad: ["случайный", "резкий", "непонятный"] }
          ]);
          return {
            level: "Murakkab", topic: "Лексика и синонимы (B1–B2)",
            text: `Выберите наиболее близкий по значению вариант для слова ${item.w}:`,
            ans: item.a, wrong: item.bad,
            exp: `${item.w} означает «${item.a}».`
          };
        },
        () => {
          const pool = [
            { q: "Выберите правильный предлог: «Ученик пошёл ___ библиотеку за книгой».", a: "в", w: ["на", "к", "из"], e: "Направление внутрь здания: идти в библиотеку (В.п.)." },
            { q: "Укажите правильную форму: «Я горжусь ___ (мой брат)».", a: "моим братом", w: ["моего брата", "моему брату", "о моём брате"], e: "Глагол «гордиться» требует творительного падежа (кем? чем?)." },
            { q: "Выберите правильный вариант: «На столе нет ___ (тетрадь)».", a: "тетради", w: ["тетрадь", "тетрадью", "о тетради"], e: "После слова «нет» употребляется родительный падеж: нет тетради." },
            { q: "Укажите правильную форму: «Учитель объяснил правило ___ (ученики)».", a: "ученикам", w: ["учеников", "учениками", "об учениках"], e: "Кому? — дательный падеж: ученикам." }
          ];
          // ensure unique wrong option for тетрадь
          const it = pickOne(pool);
          if (it.a === "тетради") it.w = ["тетрадь", "тетрадью", "о тетради"];
          return { level: "O'rta", topic: "Rus tili · Падежи и предлоги", text: it.q, ans: it.a, wrong: it.w, exp: it.e };
        },
        () => {
          const pool = [
            { q: "Укажите глагол совершенного вида (что сделать?):", a: "решить", w: ["решать", "читать", "писать"], e: "«Решить» отвечает на вопрос «что сделать?» — совершенный вид (СВ)." },
            { q: "Укажите глагол несовершенного вида (что делать?):", a: "учить", w: ["выучить", "написать", "сказать"], e: "«Учить» отвечает на вопрос «что делать?» — несовершенный вид (НСВ)." },
            { q: "Выберите верную форму страдательного причастия: «задача, ___ учеником».", a: "решённая", w: ["решающая", "решившая", "решавший"], e: "Страдательное причастие прошедшего времени: решённая (кем? учеником)." },
            { q: "Какое предложение содержит деепричастный оборот?", a: "Прочитав книгу, он сделал конспект.", w: ["Книга была очень интересной.", "Он любит читать книги вечерами.", "Прочитанная книга лежала на столе."], e: "«Прочитав книгу» — деепричастный оборот." }
          ];
          const it = pickOne(pool);
          return { level: "Murakkab", topic: "Rus tili · Виды глагола и причастия", text: it.q, ans: it.a, wrong: it.w, exp: it.e };
        },
        () => {
          const pool = [
            {
              q: "ЧТЕНИЕ: «Чтение художественной литературы развивает не только словарный запас, но и умение анализировать поступки героев. В отличие от коротких новостей, книги учат читателя длительной концентрации внимания.»\n\nКакая главная мысль выражена в тексте?",
              a: "Книги развивают словарный запас, анализ и концентрацию",
              w: ["Короткие новости лучше книг", "Читать нужно только учебники", "Словарный запас не зависит от чтения"],
              e: "Текст прямо перечисляет эти три преимущества художественной литературы."
            },
            {
              q: "ЧТЕНИЕ: «Возобновляемые источники энергии — солнце и ветер — помогают снизить загрязнение атмосферы. Многие страны активно строят солнечные электростанции, чтобы уменьшить зависимость от угля и газа.»\n\nСлово «снизить» в тексте ближе всего по смыслу к:",
              a: "уменьшить",
              w: ["увеличить", "сохранить", "проверить"],
              e: "«Снизить» — синоним слова «уменьшить»."
            }
          ];
          const it = pickOne(pool);
          return { level: "Murakkab", topic: "Rus tili · Чтение и анализ текста", text: it.q, ans: it.a, wrong: it.w, exp: it.e };
        }
      ],
      "Huquq": [
        () => {
          const item = pickOne([
            { t: "O'zbekiston Respublikasida qonun chiqaruvchi oliy organ qaysi?", a: "Oliy Majlis (Qonunchilik palatasi va Senat)", w: ["Vazirlar Mahkamasi", "Oliy sud", "Bosh prokuratura"] },
            { t: "O'zbekiston Respublikasida ijro etuvchi hokimiyatni qaysi organ amalga oshiradi?", a: "Vazirlar Mahkamasi", w: ["Oliy Majlis", "Konstitutsiyaviy sud", "Markaziy saylov komissiyasi"] },
            { t: "O'zbekiston Respublikasi Mehnat kodeksiga ko'ra, mehnat shartnomasi tuzishning umumiy yoshi necha yosh?", a: "16 yosh", w: ["14 yosh", "18 yosh", "21 yosh"] },
            { t: "To'liq muomala layoqati va saylovda ovoz berish huquqi necha yoshdan vujudga keladi?", a: "18 yosh", w: ["14 yosh", "16 yosh", "21 yosh"] },
            { t: "Jinoyat javobgarligiga tortishning umumiy yoshi necha yoshdan boshlanadi?", a: "16 yosh (ayrim og'ir jinoyatlarda 14 yosh)", w: ["12 yosh", "18 yosh", "20 yosh"] },
            { t: "O'zbekiston Respublikasida Konstitutsiya qachon qabul qilingan?", a: "1992-yil 8-dekabr", w: ["1991-yil 31-avgust", "1993-yil 2-sentabr", "1994-yil 1-iyul"] },
            { t: "Inson huquq va erkinliklarining oliy qadriyat sifatida kafolatlanishi qaysi hujjatda mustahkamlangan?", a: "O'zbekiston Respublikasi Konstitutsiyasida", w: ["Mahalliy qarorlarda", "Maktab nizomida", "Tashkilot buyrug'ida"] },
            { t: "14 yoshdan 18 yoshgacha bo'lgan voyaga yetmaganlar qanday muomala layoqatiga ega?", a: "Qisman muomala layoqati", w: ["To'liq muomala layoqati", "Muomalaga butunlay layoqatsiz", "Faqat yuridik shaxs layoqati"] }
          ]);
          return {
            level: "Oddiy", topic: "Konstitutsiya va huquq asoslari",
            text: item.t, ans: item.a, wrong: item.w,
            exp: `To'g'ri javob: ${item.a}.`
          };
        },
        () => {
          const item = pickOne([
            { t: "Qonunchilik palatasida deputatlikka nomzod bo'lish uchun eng kam yosh talabi qancha?", a: "25 yosh", w: ["18 yosh", "21 yosh", "35 yosh"] },
            { t: "O'zbekiston Respublikasi Prezidenti lavozimiga saylanish uchun eng kam yosh talabi qancha?", a: "35 yosh", w: ["25 yosh", "30 yosh", "40 yosh"] },
            { t: "Aybsizlik prezumpsiyasi tamoyili nimani anglatadi?", a: "Shaxsning aybi sudning qonuniy hukmi bilan isbotlanmaguncha u aybsiz hisoblanadi", w: ["Har qanday gumondor darhol aybdor sanaladi", "Advokat ishtiroki ixtiyoriy emas", "Faqat prokuror hukm chiqaradi"] },
            { t: "Shartnoma buzilganda qaysi huquqiy javobgarlik turi qo'llaniladi?", a: "Fuqarolik-huquqiy javobgarlik", w: ["Jinoiy javobgarlik", "Intizomiy javobgarlik", "Faqat ma'muriy qamoq"] },
            { t: "Yo'l harakati qoidasini yengil buzish odatda qaysi javobgarlikka sabab bo'ladi?", a: "Ma'muriy javobgarlik", w: ["Fuqarolik javobgarligi", "Intizomiy javobgarlik", "Konstitutsiyaviy javobgarlik"] },
            { t: "Ishga kechikish yoki mehnat intizomini buzish qaysi javobgarlik turiga kiradi?", a: "Intizomiy javobgarlik", w: ["Jinoiy javobgarlik", "Ma'muriy javobgarlik", "Xalqaro javobgarlik"] },
            { t: "Hokimiyatlar bo'linishi tamoyiliga ko'ra uch asosiy tarmoq qaysilar?", a: "Qonun chiqaruvchi, ijro etuvchi va sud hokimiyati", w: ["Matbuot, biznes va sud", "Politsiya, bank va maktab", "Vazirlik, hokimlik va mahalla"] },
            { t: "Sud hokimiyati faoliyatining asosiy prinsipi nima?", a: "Mustaqillik va faqat qonunga bo'ysunish", w: ["Ijro hokimiyatiga bo'ysunish", "Faqat yopiq tartibda ishlash", "Hokim ruxsati bilan qaror chiqarish"] }
          ]);
          return {
            level: "O'rta", topic: "Davlat hokimiyati va javobgarlik turlari",
            text: item.t, ans: item.a, wrong: item.w,
            exp: `Huquqiy qoida: ${item.a}.`
          };
        },
        () => {
          const item = pickOne([
            { t: "Qaysi holatda qonunbuzarlik fuqarolik-huquqiy shartnoma va jinoyat huquqidan farqlanadi?", a: "Ijtimoiy xavflilik darajasi va qo'llaniladigan sanksiya (jazo/undiruv) turiga ko'ra", w: ["Faqat sodir etilgan kun nomiga ko'ra", "Faqat guvohlar yoshiga ko'ra", "Hech qanday farqi yo'q"] },
            { t: "Majburiy mehnat qanday hollarda qat'iyan taqiqlanadi?", a: "Qonunda belgilangan favqulodda istisnolardan tashqari barcha hollarda taqiqlanadi", w: ["Faqat yakshanba kunlari taqiqlanadi", "Faqat xususiy sektorda taqiqlanadi", "Ruxsat berilsa doim qo'llash mumkin"] },
            { t: "Yangi tahrirdagi O'zbekiston Konstitutsiyasida davlatning ijtimoiy xususiyati qanday belgilangan?", a: "O'zbekiston — suveren, demokratik, huquqiy, ijtimoiy va dunyoviy davlat", w: ["Faqat iqtisodiy ittifoq", "Monarxiya davlati", "Harbiy-ma'muriy tuzilma"] },
            { t: "Fuqarolar murojaatlari bo'yicha davlat organlarining asosiy majburiyati nima?", a: "Murojaatni qonunda belgilangan muddatda ko'rib chiqib, asoslantirilgan javob berish", w: ["Murojaatlarni javobsiz arxivlash", "Faqat og'zaki shikoyatlarni rad etish", "Har qanday murojaatni boshqa fuqaroga yuborish"] }
          ]);
          return {
            level: "Murakkab", topic: "Keys-tahlil va konstitutsiyaviy me'yorlar",
            text: item.t, ans: item.a, wrong: item.w,
            exp: `Amaldagi huquqiy me'yor: ${item.a}.`
          };
        },
        () => {
          const pool = [
            { q: "O'zbekiston Respublikasi Mehnat kodeksiga ko'ra umumiy qoida bo'yicha mehnatga oid munosabatlarga kirishish yoshi necha yosh?", a: "16 yosh", w: ["14 yosh", "15 yosh", "18 yosh"], e: "Umumiy qoida bo'yicha 16 yosh (15 yoshdan ota-ona roziligi bilan ruxsat etilishi mumkin)." },
            { q: "O'zbekistonda ma'muriy javobgarlikka tortish umumiy yoshi nechadan boshlanadi?", a: "16 yosh", w: ["14 yosh", "18 yosh", "15 yosh"], e: "Ma'muriy huquqbuzarlik uchun javobgarlik 16 yoshga to'lgan shaxslarga nisbatan qo'llaniladi." },
            { q: "O'zbekiston Respublikasida nikoh yoshi erkaklar va ayollar uchun necha yosh etib belgilangan?", a: "18 yosh", w: ["17 yosh", "16 yosh", "20 yosh"], e: "Oila kodeksiga muvofiq erkaklar va ayollar uchun teng 18 yosh." },
            { q: "Qaysi yoshdan boshlab fuqarolar to'liq muomala layoqatiga ega bo'ladi?", a: "18 yosh", w: ["16 yosh", "14 yosh", "21 yosh"], e: "Voyaga yetganda — 18 yoshga to'lganda to'liq muomala layoqati vujudga keladi." }
          ];
          const it = pickOne(pool);
          return { level: "O'rta", topic: "Huquq · Yosh chegaralari va kodekslar", text: it.q, ans: it.a, wrong: it.w, exp: it.e };
        },
        () => {
          const pool = [
            { q: "O'zbekiston Respublikasi Konstitutsiyasiga ko'ra qonun chiqaruvchi hokimiyat qaysi organ?", a: "Oliy Majlis", w: ["Vazirlar Mahkamasi", "Oliy sud", "Prokuratura"], e: "Oliy Majlis (Qonunchilik palatasi va Senat) — oliy davlat vakillik va qonun chiqaruvchi organ." },
            { q: "Ijro etuvchi hokimiyatni qaysi organ amalga oshiradi?", a: "Vazirlar Mahkamasi", w: ["Oliy Majlis", "Konstitutsiyaviy sud", "Markaziy bank"], e: "Vazirlar Mahkamasi — O'zbekiston Respublikasining Hukumati." },
            { q: "«O'zbekiston — suveren, demokratik, huquqiy, ijtimoiy va dunyoviy davlat» qoidasi Konstitutsiyaning nechanchi moddasida belgilangan?", a: "1-modda", w: ["2-modda", "7-modda", "13-modda"], e: "2023-yilgi yangi tahrirdagi Konstitutsiyaning 1-moddasi." },
            { q: "Xalq davlat hokimiyatining birdan bir manbaidir — bu qoida nechanchi moddada?", a: "7-modda", w: ["1-modda", "15-modda", "20-modda"], e: "Konstitutsiyaning 7-moddasida mustahkamlangan." }
          ];
          const it = pickOne(pool);
          return { level: "Murakkab", topic: "Konstitutsiyaviy huquq (2023)", text: it.q, ans: it.a, wrong: it.w, exp: it.e };
        }
      ],
      "Musiqa madaniyati": [
        () => {
          const beats = pickOne([2, 3, 4]), denom = pickOne([4, 8]);
          return {
            level: "Oddiy", topic: "Musiqa o'lchovi",
            text: `${beats}/${denom} musiqa o'lchovida har bir taktda nechta hisob hissasi mavjud?`,
            ans: `${beats} hisob`, wrong: [`${denom} hisob`, `${beats + denom} hisob`, `${beats * 2} hisob`],
            exp: `${beats}/${denom} o'lchovda yuqori son (${beats}) takt ichidagi hisob hissalarini bildiradi.`
          };
        }
      ],
      "Jismoniy tarbiya": [
        () => {
          const item = pickOne([
            { q: "Mashg'ulot boshida organizmni yuklamaga tayyorlash bosqichi qanday ataladi?", ans: "Chigil yozish (razminka)", wrong: ["Yakuniy dam olish", "Maksimal tezlanish", "Statik cho'zilish"], exp: "Chigil yozish mushaklar va yurak-qon tomir tizimini tayyorlaydi." },
            { q: "Estafeta yugurishida tayoqchani uzatish qayerda amalga oshiriladi?", ans: "Maxsus belgilangan almashuv zonasida", wrong: ["Start chizig'idan 50 m oldin", "Finish chizig'idan keyin", "Istalgan joyda"], exp: "Estafeta tayoqchasi faqat almashuv zonasida topshiriladi." }
          ]);
          return {
            level: "Oddiy", topic: "Jismoniy madaniyat metodikasi",
            text: item.q, ans: item.ans, wrong: item.wrong, exp: item.exp
          };
        }
      ]
    };

    function createStudentQuestion(subject, difficulty, qIdx) {
      const pts = difficulty === "Oddiy" ? 0.9 : difficulty === "O'rta" ? 1.5 : 2.6;
      const gradeNum = parseInt(state.grade, 10) || 11;
      const ageNum = Number(state.age) || 17;
      const levelNote = `${gradeNum}-sinf · ${ageNum} yosh`;

      const fullPool = SUBJECT_SHABLONLAR[subject] || SUBJECT_SHABLONLAR["Matematika"];
      // Berilgan qiyinlik darajasiga mos shablonlarni ustuvor tanlaymiz
      const matchedPool = fullPool.filter(fn => {
        try {
          const sample = fn();
          return !sample.level || sample.level === difficulty;
        } catch (e) { return true; }
      });
      const pool = matchedPool.length > 0 ? matchedPool : fullPool;
      const builder = pool[(qIdx + randInt(0, pool.length - 1)) % pool.length];
      const built = builder();
      const { options, correctIndex } = makeFourUniqueOptions(built.ans, built.wrong);
      const uniqueSalt = `${Math.random().toString(36).slice(2, 7)}`;

      return {
        number: qIdx + 1,
        templateId: `${subject}_${built.topic}_${difficulty}`,
        signature: `g_${subject}_${difficulty}_${built.topic}_${built.text.slice(0, 40)}_${built.ans}_${uniqueSalt}`,
        subject,
        grade: levelNote,
        difficulty,
        points: pts,
        stage: "1-bosqich",
        tag: `[2026 BBA/DTM · ${levelNote} · ${built.topic}]`,
        text: built.text,
        svg: built.svg || null,
        options,
        correctIndex,
        explanation: built.exp
      };
    }


    function createTeacherQuestion(subject, qIdx) {
      const pts = getTeacherPointsPerQuestion(subject);
      const isSecondStageTheme = qIdx >= 35;
      const stageBlock = isSecondStageTheme ? "Kasb standarti" : "Mutaxassislik fani";
      const diffLabel = "Murakkab";

      if (stageBlock === "2-bosqich") {
        const pedCases = [
          {
            code: "PED-MAH-01",
            prompt: `${subject} darsida o'quvchilarning 40% i mavzuni to'liq tushundi, 35% i qisman o'zlashtirdi, 25% i psixologik zo'riqish va mavzu bo'shlig'i sabab qiynaldi. Pedagogik mahorat va psixologik tayyorgarlik nuqtayi nazaridan eng samarali yondashuv qaysi?`,
            right: "Xavfsiz psixologik muhit yaratish, tabaqalashtirilgan topshiriqlar berish va bosqichma-bosqich formativ qayta aloqa ko'rsatish",
            wrong: [
              "Barcha o'quvchilarga bir xil murakkab nazorat ishini darhol topshirish",
              "Qiynalgan guruhni mustaqil o'qishga qoldirib, yangi mavzuni tez o'tib ketish",
              "Faqat eng yuqori natijali o'quvchilarni rag'batlantirib, qolganlarga izoh bermaslik"
            ],
            exp: "Pedagogik mahorat va psixologik tayyorgarlikda qo'llab-quvvatlovchi muhit, differensial yondashuv va konstruktiv qayta aloqa ustuvor."
          },
          {
            code: "PED-PSI-02",
            prompt: `O'quvchida imtihon oldi xavotir va o'ziga ishonchsizlik kuzatilganda, ${subject} o'qituvchisining kasbiy kompetensiyasiga mos to'g'ri psixologik-pedagogik harakati qaysi?`,
            right: "Muvaffaqiyatga erishish mumkin bo'lgan bosqichma-bosqich vazifalar ajratish va jarayonni baholash orqali ishonchni mustahkamlash",
            wrong: [
              "Xavotirni kamaytirish uchun baholash mezonlarini umuman e'lon qilmaslik",
              "O'quvchini boshqa sinfdoshlari oldida solishtirib tanbeh berish",
              "Psixologik holatni inobatga olmay faqat nazariy ta'rif yodlatish"
            ],
            exp: "Psixologik tayyorgarlik va kasbiy kompetensiya o'quvchining ichki motivatsiyasini qo'llab-quvvatlashga qaratiladi."
          }
        ];
        const sc = pedCases[(qIdx + randInt(0, pedCases.length - 1)) % pedCases.length];
        const { options, correctIndex } = makeFourUniqueOptions(sc.right, sc.wrong);
        return {
          number: qIdx + 1,
          templateId: `staff_s2_${sc.code}_${qIdx}`,
          signature: `staff_s2_${subject}_${qIdx}_${sc.code}_${randInt(100, 999)}`,
          subject,
          grade: state.category,
          difficulty: diffLabel,
          points: pts,
          stage: stageBlock,
          tag: `[2026 O'qituvchi · ${stageBlock} · ${sc.code} · Pedagogik mahorat & Psixologik tayyorgarlik]`,
          text: sc.prompt,
          svg: null,
          options,
          correctIndex,
          explanation: sc.exp
        };
      }

      const pool = SUBJECT_SHABLONLAR[subject] || SUBJECT_SHABLONLAR["Matematika"];
      const builder = pool[(qIdx + randInt(0, pool.length - 1)) % pool.length];
      const built = builder();
      const { options, correctIndex } = makeFourUniqueOptions(built.ans, built.wrong);

      return {
        number: qIdx + 1,
        templateId: `staff_s1_${subject}_${built.topic}_${qIdx}`,
        signature: `staff_s1_${subject}_${qIdx}_${built.ans}_${randInt(100, 999)}`,
        subject,
        grade: state.category,
        difficulty: diffLabel,
        points: pts,
        stage: stageBlock,
        tag: `[2026 O'qituvchi · ${stageBlock} · ${subject} · ${built.topic}]`,
        text: `[Attestatsiya · Murakkab] ${built.text} — aniq yechim va tahliliy asosini toping.`,
        svg: null,
        options,
        correctIndex,
        explanation: `${built.exp} (${pts} ballik mezon)`
      };
    }

    function generateTestSuiteForRole(subject, isStaffMode) {
      const seen = getSeenSignaturesSet();
      const totalCount = isStaffMode ? 40 : 30;
      const ptsPerQ = isStaffMode ? getTeacherPointsPerQuestion(subject) : null;
      const studentTiers = [
        ...Array(10).fill("Oddiy"),
        ...Array(10).fill("O'rta"),
        ...Array(10).fill("Murakkab")
      ];
      const visualIndices = new Set([3, 14, 24]);
      const list = [];

      for (let i = 0; i < totalCount; i++) {
        const diff = isStaffMode ? "Murakkab" : studentTiers[i];
        const qPts = isStaffMode
          ? ptsPerQ
          : diff === "Oddiy"
          ? 0.9
          : diff === "O'rta"
          ? 1.5
          : 2.6;
        const stageBlock = isStaffMode ? (i >= 35 ? "Kasb standarti" : "Mutaxassislik fani") : "1-bosqich";

        let qObj;
        if (visualIndices.has(i)) {
          qObj = buildCoupledVisualQuestion(subject, diff, qPts, isStaffMode, stageBlock);
          qObj.number = i + 1;
        } else {
          let attempts = 0;
          const batchTexts = new Set(list.map(x => x.text));
          do {
            qObj = isStaffMode
              ? createTeacherQuestion(subject, i + attempts)
              : createStudentQuestion(subject, diff, i + attempts);
            qObj.number = i + 1;
            qObj.points = qPts;
            attempts++;
          } while ((seen.has(qObj.signature) || batchTexts.has(qObj.text)) && attempts < 35);
          seen.add(qObj.signature);
        }

        list.push(qObj);
      }

      recordSeenSignatures(list);
      return list;
    }

    const ALL_MODULE_FX_CLASSES = ["fx-rating-enter", "fx-abitur-enter", "fx-lang-enter"];

    function triggerSectionEffect(el, fxClass) {
      if (!el) return;
      el.classList.remove(...ALL_MODULE_FX_CLASSES);
      void el.offsetWidth;
      el.classList.add(fxClass);
    }

    function playHomeCardPressEffect(cardBtn) {
      if (!cardBtn) return;
      cardBtn.classList.remove("home-card-press");
      void cardBtn.offsetWidth;
      cardBtn.classList.add("home-card-press");
    }

    function showToast(msg) {
      const el = document.getElementById("toastBanner");
      document.getElementById("toastMessage").textContent = msg;
      el.classList.remove("hidden");
      clearTimeout(window._toastTimer);
      window._toastTimer = setTimeout(hideToast, 3800);
    }

    function hideToast() {
      document.getElementById("toastBanner").classList.add("hidden");
    }

    function isMainHomeActive() {
      const workflowSection = document.getElementById("module-workflow");
      return (
        state.activeModule === "workflow" &&
        state.currentStep === 1 &&
        workflowSection !== null &&
        !workflowSection.classList.contains("hidden")
      );
    }

    function syncAdminVisibility() {
      const canShowAdmin = isMainHomeActive();
      const adminBtn = document.getElementById("adminHeaderBtn");
      if (adminBtn) {
        adminBtn.classList.toggle("hidden", !canShowAdmin);
      }
      if (!canShowAdmin) {
        closeAdminModal();
      }
    }

    function syncMainCardsVisibility() {
      const cardsGrid = document.getElementById("mainSectionCardsGrid");
      const isOnMainHome = isMainHomeActive();
      if (cardsGrid) {
        cardsGrid.classList.toggle("hidden", !isOnMainHome);
      }
      syncAdminVisibility();
    }

    function updateBottomNavIndicator() {
      const locEl = document.getElementById("bottomNavLocationLabel");
      if (!locEl) return;
      if (state.activeModule === "ranking") {
        locEl.textContent = "33 Maktab & Viloyat Reytingi (Ko'k)";
      } else if (state.activeModule === "abituriyent") {
        locEl.textContent = "Abituriyent Kartasi · 189.0 ball (Sariq)";
      } else if (state.activeModule === "xorijiy") {
        locEl.textContent = "Xorijiy Til Tanlovi · 100.0 ball (Binafsha)";
      } else {
        const stepLabels = {
          1: "1-QADAM · Bosh sahifa",
          2: "2-QADAM · Maktab va rol sozlamalari",
          3: "3-QADAM · Test sinovi",
          4: "4-QADAM · Natija va tahlil"
        };
        locEl.textContent = stepLabels[state.currentStep] || "1-QADAM · Bosh sahifa";
      }
    }

    function navigateBackStep() {
      if (state.activeModule !== "workflow") {
        returnToMainSection();
        return;
      }
      if (state.currentStep > 1) {
        goToStep(state.currentStep - 1);
        window.scrollTo({ top: 0, behavior: "smooth" });
      } else {
        showToast("Siz allaqachon Bosh sahifadasiz.");
      }
    }

    function switchTopModule(modName) {
      state.activeModule = modName;
      const moduleFxMap = {
        ranking: "fx-rating-enter",
        abituriyent: "fx-abitur-enter",
        xorijiy: "fx-lang-enter"
      };

      ["workflow", "ranking", "abituriyent", "xorijiy"].forEach(m => {
        const el = document.getElementById(`module-${m}`);
        if (!el) return;
        const shouldShow = m === modName;
        el.classList.toggle("hidden", !shouldShow);

        if (shouldShow && moduleFxMap[m]) {
          triggerSectionEffect(el, moduleFxMap[m]);
        } else if (!shouldShow) {
          el.classList.remove(...ALL_MODULE_FX_CLASSES);
        }
      });

      syncMainCardsVisibility();
      updateBottomNavIndicator();
      if (modName === "ranking") {
        renderSchoolsRanking();
        renderRegionalComparisonTable();
      }
    }

    function openAnimatedModule(modName, cardEl) {
      if (!isMainHomeActive()) {
        showToast("Bu bo'limlarga faqat 1-QADAM · Bosh sahifadan kiriladi.");
        return;
      }
      playHomeCardPressEffect(cardEl);
      switchTopModule(modName);
      window.scrollTo({ top: 0, behavior: "smooth" });
    }

    function returnToMainSection() {
      switchTopModule("workflow");
      goToStep(1);
      window.scrollTo({ top: 0, behavior: "smooth" });
    }

    function goToStep(stepNum) {
      state.activeModule = "workflow";
      state.currentStep = stepNum;
      [1, 2, 3, 4].forEach(n => {
        const panel = document.getElementById(`stepPanel-${n}`);
        const tab = document.getElementById(`stepBtn-${n}`);
        if (panel) panel.classList.toggle("hidden", n !== stepNum);
        if (tab) {
          tab.className =
            n === stepNum
              ? "py-2 px-2 rounded-xl text-[11px] sm:text-xs font-extrabold text-center bg-blue-800 text-white transition cursor-pointer"
              : "py-2 px-2 rounded-xl text-[11px] sm:text-xs font-bold text-center bg-slate-100 text-slate-700 hover:bg-slate-200 transition cursor-pointer";
        }
      });
      syncMainCardsVisibility();
      updateBottomNavIndicator();
    }

    function cycleZuhraTip() {
      state.tipIndex = (state.tipIndex + 1) % FINNISH_MENTOR_TIPS.length;
      document.getElementById("zuhraMentorText").textContent = FINNISH_MENTOR_TIPS[state.tipIndex];
      state.xp += 10;
      updateZuhraHeader();
      savePlatformState();
    }

    function updateZuhraHeader() {
      document.getElementById("zuhraXpBadge").textContent = `${state.xp} XP · ${state.streak} kunlik seriya`;
      if (state.role === "Maktab rahbari") {
        document.getElementById("zuhraProfileBadge").textContent =
          "Maktab rahbari · Fan tanlanmaydi · Boshqaruv va ta'lim sifati (40 savol × 2.5 ball = 100.0 ball)";
      } else if (state.role === "O'qituvchi") {
        document.getElementById("zuhraProfileBadge").textContent =
          `O'qituvchi · Attestatsiya (35 fan + 5 kasb standarti = 40 savol × 2.5 = 100 ball · Oliy ≥80 / 1-toifa ≥70 / 2-toifa ≥60)`;
      } else {
        document.getElementById("zuhraProfileBadge").textContent =
          `O'quvchi · ${state.grade} (${state.age} yosh) · BBA/DTM (30 savol · 50.0 ball)`;
      }
      document.getElementById("headerActiveSchoolBadge").textContent =
        `${state.schoolId}-maktab · ${getSchoolSystemLabel(state.schoolId)}`;
    }

    function populateDropdowns() {
      const wfSchool = document.getElementById("wfSchoolSelect");
      wfSchool.innerHTML = "";
      for (let i = 1; i <= 33; i++) {
        const opt = new Option(`${i}-maktab (${getSchoolSystemLabel(i)})`, i);
        if (i === Number(state.schoolId)) opt.selected = true;
        wfSchool.appendChild(opt);
      }

      const wfSubj = document.getElementById("wfSubjectSelect");
      const abM1 = document.getElementById("abitMandSubject1");
      const abM2 = document.getElementById("abitMandSubject2");
      const abM3 = document.getElementById("abitMandSubject3");
      const ab1 = document.getElementById("abitMainSubject1");
      const ab2 = document.getElementById("abitMainSubject2");
      wfSubj.innerHTML = "";
      if (abM1) abM1.innerHTML = "";
      if (abM2) abM2.innerHTML = "";
      if (abM3) abM3.innerHTML = "";
      ab1.innerHTML = "";
      ab2.innerHTML = "";

      SUBJECTS_LIST.forEach((subj, idx) => {
        const o1 = new Option(subj, subj);
        if (subj === state.subject) o1.selected = true;
        wfSubj.appendChild(o1);

        if (abM1) {
          const om1 = new Option(subj, subj);
          if (subj === "Ona tili va adabiyot") om1.selected = true;
          abM1.appendChild(om1);
        }
        if (abM2) {
          const om2 = new Option(subj, subj);
          if (subj === "Matematika") om2.selected = true;
          abM2.appendChild(om2);
        }
        if (abM3) {
          const om3 = new Option(subj, subj);
          if (subj === "Tarix") om3.selected = true;
          abM3.appendChild(om3);
        }

        const o2 = new Option(subj, subj);
        if (idx === 0) o2.selected = true;
        ab1.appendChild(o2);

        const o3 = new Option(subj, subj);
        if (idx === 1) o3.selected = true;
        ab2.appendChild(o3);
      });

      syncFormInputsFromState();
    }

    function syncFormInputsFromState() {
      document.getElementById("wfRoleSelect").value = state.role;
      document.getElementById("wfNameInput").value = state.userName || "";
      document.getElementById("wfGradeSelect").value = state.grade || "11-sinf";
      document.getElementById("wfAgeInput").value = state.age || 17;
      document.getElementById("wfCategorySelect").value = state.category || "Oliy toifa";
      document.getElementById("wfExpInput").value = state.experience || 9;
      document.getElementById("wfSubjectSelect").value = state.subject || "Matematika";
    }

    function syncSchoolSelection() {
      state.schoolId = Number(document.getElementById("wfSchoolSelect").value) || 1;
      const typedName = document.getElementById("wfNameInput").value.trim();
      loadScopeProfileIntoState(state.schoolId, state.role, typedName);
      syncFormInputsFromState();

      const isNew = isNewAssessmentSchool(state.schoolId);
      const label = getSchoolSystemLabel(state.schoolId);
      const badge = document.getElementById("step2SchoolSystemBadge");
      badge.textContent = label;
      badge.className = isNew
        ? "px-3 py-1 rounded-full text-xs font-bold bg-blue-50 text-blue-800 border border-blue-200"
        : "px-3 py-1 rounded-full text-xs font-bold bg-amber-50 text-amber-800 border border-amber-200";
      syncRoleSelection(false);
    }

    function onWfSubjectChange() {
      const subjEl = document.getElementById("wfSubjectSelect");
      if (!subjEl) return;
      const selected = subjEl.value;
      if (!selected) return;
      state.subject = selected;
      subjEl.value = selected;
      syncRoleSelection(false);
    }

    function syncRoleSelection(reloadScope = true) {
      state.role = document.getElementById("wfRoleSelect").value;
      const typedName = document.getElementById("wfNameInput").value.trim();
      if (reloadScope) {
        loadScopeProfileIntoState(state.schoolId, state.role, typedName);
        if (state.role === "Maktab rahbari" && !document.getElementById("wfCategorySelect").value.includes("direktor")) {
          state.category = "Maktab direktori";
        } else if (state.role === "O'qituvchi" && document.getElementById("wfCategorySelect").value.includes("direktor")) {
          state.category = "Oliy toifa";
        }
        syncFormInputsFromState();
      }

      const isLeader = isLeaderRole(state.role);
      const isTeacher = isTeacherRole(state.role);
      const subj = document.getElementById("wfSubjectSelect").value || state.subject;
      state.subject = subj;

      const subjWrap = document.getElementById("wfSubjectSelectWrap");
      const leaderNoSubjBox = document.getElementById("wfLeaderNoSubjectInfo");
      if (subjWrap) subjWrap.classList.toggle("hidden", isLeader);
      if (leaderNoSubjBox) leaderNoSubjBox.classList.toggle("hidden", !isLeader);

      const stuFields = document.getElementById("wfStudentFields");
      const tchFields = document.getElementById("wfTeacherFields");
      stuFields.classList.toggle("hidden", isLeader || isTeacher);
      tchFields.classList.toggle("hidden", !(isLeader || isTeacher));
      tchFields.classList.toggle("grid", isLeader || isTeacher);

      if (isLeader) {
        document.getElementById("wfModeSummary").innerHTML =
          "Rejim: <strong>Maktab rahbari (Fan tanlanmaydi · 40 savol)</strong> · Metodik ish, o'qituvchilar, o'quvchilar va ishchi-xodimlar bilan ishlash · Har bir savol <strong>2.5 ball</strong> (jami <strong>100.0 ball</strong>) + AI tahlil va tavsiya";
        document.getElementById("startDiagBtn").textContent = "40 savollik rahbarlik testini boshlash →";
      } else if (isTeacher) {
        const ptsQ = getTeacherPointsPerQuestion(subj);
        const maxS = getTeacherMaxScore(subj);
        const exceptionNote = isReducedPointSubject(subj)
          ? " (Istisno fan: 1 ball × 40 = 40 ball)"
          : " (2 ball × 40 = 80 ball)";
        document.getElementById("wfModeSummary").innerHTML =
          `Rejim: <strong>O'qituvchi (Attestatsiya · 40 savol)</strong> · ${ptsQ} ball/savol, maksimal <strong>${maxS} ball</strong>${exceptionNote}`;
        document.getElementById("startDiagBtn").textContent = "40 savollik testni boshlash →";
      } else {
        document.getElementById("wfModeSummary").innerHTML =
          "Rejim: <strong>O'quvchi (BBA/DTM · 30 savol)</strong> · Oddiy, O'rta va Murakkab savollar = 50.0 ball";
        document.getElementById("startDiagBtn").textContent = "30 savollik testni boshlash →";
      }

      updateZuhraHeader();
      savePlatformState();
    }

    async function startDiagnosticTest() {
      await syncGlobalUsedSignaturesFromServer();
      state.schoolId = Number(document.getElementById("wfSchoolSelect").value) || 1;
      state.role = document.getElementById("wfRoleSelect").value;
      state.userName = document.getElementById("wfNameInput").value.trim() || "Foydalanuvchi";
      state.grade = document.getElementById("wfGradeSelect").value;
      state.age = Number(document.getElementById("wfAgeInput").value) || 17;
      state.category = document.getElementById("wfCategorySelect").value;
      state.experience = Number(document.getElementById("wfExpInput").value) || 9;
      state.subject = document.getElementById("wfSubjectSelect").value;

      const isLeader = isLeaderRole(state.role);
      const isTeacher = isTeacherRole(state.role);

      state.diagQuestions = isLeader
        ? generateLeader40Questions()
        : generateTestSuiteForRole(state.subject, isTeacher);

      state.diagAnswers = {};
      state.diagSubmitted = false;

      const totalQ = state.diagQuestions.length;
      const maxPts = isLeader ? 100.0 : isTeacher ? getTeacherMaxScore(state.subject) : 50.0;

      document.getElementById("diagSubjectTag").textContent = isLeader
        ? "Rahbarlik va boshqaruv (Fan tanlanmaydi)"
        : state.subject;
      document.getElementById("diagRoleTag").textContent = isLeader
        ? "Maktab rahbari · 2.5 ball/savol"
        : isTeacher
        ? `O'qituvchi (${state.category})`
        : `O'quvchi · ${state.grade} (${state.age} yosh) · BBA/DTM`;
      document.getElementById("diagSchoolTag").textContent = `${state.schoolId}-maktab`;
      document.getElementById("diagTitleHeading").textContent =
        `${totalQ} savollik test sinovi (Maksimal: ${maxPts} ball)`;
      document.getElementById("diagFinalSubmitBar").classList.add("hidden");

      renderQuestionCards("diagQuestionsContainer", state.diagQuestions, state.diagAnswers, false, "diag");
      updateDiagCounter();
      startDiagTimer(Date.now());
      saveDiagAutosave();
      savePlatformState();
      goToStep(3);
      window.scrollTo({ top: 0, behavior: "smooth" });
    }

    function scrollToQuestionCard(containerId, targetIdx) {
      const container = document.getElementById(containerId);
      if (!container) return;
      const cards = container.querySelectorAll("article");
      if (cards[targetIdx]) {
        cards[targetIdx].scrollIntoView({ behavior: "smooth", block: "center" });
      }
    }

    function renderQuestionCards(containerId, list, answersMap, submitted, scope) {
      const container = document.getElementById(containerId);
      const letters = ["A", "B", "C", "D"];

      container.innerHTML = list
        .map((rawQ, idx) => {
        const q = localizeQuestionForLang(rawQ, window.__platformLang || 'uz');
          const picked = answersMap[idx];
          const diffTone =
            q.difficulty === "Oddiy"
              ? "bg-emerald-50 text-emerald-800 border-emerald-200"
              : q.difficulty === "O'rta"
              ? "bg-amber-50 text-amber-800 border-amber-200"
              : "bg-rose-50 text-rose-800 border-rose-200";

          return `
            <article class="bg-white rounded-2xl p-4 sm:p-5 border border-slate-200 shadow-sm space-y-3">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <span class="px-3 py-1 rounded-full text-xs font-extrabold bg-blue-900 text-white">
                  ${q.number}-savol
                </span>
                <span class="px-2.5 py-0.5 rounded-full text-[11px] font-bold border ${diffTone}">
                  ${q.difficulty} · ${q.points} ball · ${q.grade}
                </span>
              </div>

              <p class="text-sm sm:text-[15px] font-semibold text-slate-900 leading-relaxed">
                <span class="text-blue-800 font-bold">${q.tag}</span> ${q.text}
              </p>

              ${
                q.svg
                  ? `<div class="svg-box p-3 rounded-2xl bg-slate-50 border border-blue-200">${q.svg}</div>`
                  : ""
              }

              <div class="space-y-2 pt-1">
                ${q.options
                  .map((optText, optIdx) => {
                    let cls = "bg-white hover:bg-slate-50 border-slate-200 text-slate-800";
                    let badgeCls = "bg-slate-100 text-slate-700";

                    if (!submitted && picked === optIdx) {
                      cls = "bg-blue-50 border-blue-600 text-blue-950 ring-1 ring-blue-600";
                      badgeCls = "bg-blue-700 text-white";
                    } else if (submitted) {
                      if (optIdx === q.correctIndex) {
                        cls = "bg-emerald-50 border-emerald-600 text-emerald-950 font-bold";
                        badgeCls = "bg-emerald-600 text-white";
                      } else if (picked === optIdx && optIdx !== q.correctIndex) {
                        cls = "bg-rose-50 border-rose-500 text-rose-950";
                        badgeCls = "bg-rose-600 text-white";
                      }
                    }

                    return `
                      <button
                        type="button"
                        ${submitted ? "disabled" : `onclick="handleSelectAnswer('${scope}', ${idx}, ${optIdx})"`}
                        class="option-card w-full text-left p-3 rounded-xl border ${cls} flex items-center gap-3 cursor-pointer disabled:cursor-default">
                        <span class="w-7 h-7 rounded-full ${badgeCls} flex items-center justify-center text-xs font-extrabold shrink-0">
                          ${letters[optIdx]}
                        </span>
                        <span class="text-xs sm:text-sm font-medium">${optText}</span>
                      </button>
                    `;
                  })
                  .join("")}
              </div>

              ${
                submitted
                  ? `<div class="p-3 rounded-xl bg-indigo-50 border border-indigo-200 text-xs text-indigo-950 leading-relaxed">
                      <strong>Zuhra AI tahlili:</strong> ${q.explanation}
                    </div>`
                  : ""
              }

              <div class="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-slate-100">
                <div class="flex items-center gap-2">
                  <button
                    type="button"
                    ${idx === 0 ? "disabled" : `onclick="scrollToQuestionCard('${containerId}', ${idx - 1})"`}
                    class="px-3 py-1.5 rounded-xl border border-slate-200 text-xs font-bold ${idx === 0 ? "text-slate-300 cursor-not-allowed" : "text-slate-700 hover:bg-slate-50 cursor-pointer"}">
                    ← Ortga
                  </button>
                  <button
                    type="button"
                    ${idx === list.length - 1 ? "disabled" : `onclick="scrollToQuestionCard('${containerId}', ${idx + 1})"`}
                    class="px-3 py-1.5 rounded-xl border border-slate-200 text-xs font-bold ${idx === list.length - 1 ? "text-slate-300 cursor-not-allowed" : "text-blue-800 hover:bg-blue-50 cursor-pointer"}">
                    Keyingi savol →
                  </button>
                </div>
              </div>
            </article>
          `;
        })
        .join("");
    }

    function handleSelectAnswer(scope, qIdx, optIdx) {
      if (scope === "diag") {
        state.diagAnswers[qIdx] = optIdx;
        renderQuestionCards("diagQuestionsContainer", state.diagQuestions, state.diagAnswers, false, "diag");
        updateDiagCounter();
        saveDiagAutosave();
      } else if (scope === "abit") {
        state.abitAnswers[qIdx] = optIdx;
        renderQuestionCards("abitQuestionsContainer", state.abitQuestions, state.abitAnswers, false, "abit");
        updateAbitCounter();
      } else if (scope === "contest") {
        state.contestAnswers[qIdx] = optIdx;
        renderQuestionCards("contestQuestionsContainer", state.contestQuestions, state.contestAnswers, false, "contest");
        updateContestCounter();
      }
    }

    function updateDiagCounter() {
      const totalQ = state.diagQuestions.length || 30;
      const answered = Object.keys(state.diagAnswers).length;
      document.getElementById("diagProgressBadge").textContent = `Belgilandi: ${answered} / ${totalQ}`;
      const bar = document.getElementById("diagFinalSubmitBar");
      if (bar) {
        const ready = totalQ > 0 && answered >= totalQ && !state.diagSubmitted;
        bar.classList.toggle("hidden", !ready);
      }
    }

    function updateAbitCounter() {
      const totalQ = state.abitQuestions.length || 90;
      const answered = Object.keys(state.abitAnswers).length;
      document.getElementById("abitAnsweredCount").textContent = `${answered} / ${totalQ}`;
      const bar = document.getElementById("abitFinalSubmitBar");
      if (bar) {
        const ready = totalQ > 0 && answered >= totalQ && !state.abitSubmitted;
        bar.classList.toggle("hidden", !ready);
      }
    }

    function updateContestCounter() {
      const totalQ = state.contestQuestions.length || 30;
      const answered = Object.keys(state.contestAnswers).length;
      const badge = document.getElementById("contestAnsweredCount");
      if (badge) badge.textContent = `Belgilandi: ${answered} / ${totalQ}`;
      const bar = document.getElementById("contestFinalSubmitBar");
      if (bar) {
        const ready = totalQ > 0 && answered >= totalQ && !state.contestSubmitted;
        bar.classList.toggle("hidden", !ready);
      }
    }

    function finishDiagnosticTest() {
      const isLeader = isLeaderRole(state.role);
      const isTeacher = isTeacherRole(state.role);
      const isStaff = isStaffOrLeaderRole(state.role);
      const totalQ = state.diagQuestions.length;

      if (Object.keys(state.diagAnswers).length < totalQ) {
        showToast(`Iltimos, avval barcha ${totalQ} ta savolga javob bering!`);
        return;
      }
      stopDiagTimer();
      clearDiagAutosave();

      if (isLeader) {
        const analysis = analyzePrincipalLeadershipScore(state.diagQuestions, state.diagAnswers);
        const maxScore = 100.0;
        const score = analysis.totalScore;
        const correct = analysis.correctTotal;
        const pct = computeSafePercent(score, maxScore);

        state.diagSubmitted = true;
        state.xp += Math.max(20, Math.round(score * 0.4));
        updateZuhraHeader();

        renderQuestionCards("diagQuestionsContainer", state.diagQuestions, state.diagAnswers, true, "diag");
        document.getElementById("diagFinalSubmitBar").classList.add("hidden");

        appendResultRecord({
          schoolId: state.schoolId,
          system: getSchoolSystemLabel(state.schoolId),
          role: state.role,
          category: state.category,
          name: state.userName,
          subject: "Rahbarlik salohiyati (4 yo'nalish · fan tanlanmaydi)",
          score,
          maxScore,
          correct,
          totalQ,
          pct,
          stage1: `${analysis.breakdown[0].score}/${analysis.breakdown[0].max} (Metodika)`,
          stage2: `${analysis.breakdown[1].score + analysis.breakdown[2].score + analysis.breakdown[3].score}/75 (Jamoa & Muhit)`,
          gaps: analysis.gapsText,
          aiAnalysis: {
            levelTitle: analysis.levelTitle,
            aiOverview: analysis.aiOverview,
            breakdown: analysis.breakdown,
            horizon30: analysis.horizon30,
            horizon60: analysis.horizon60,
            horizon90: analysis.horizon90
          },
          date: new Date().toLocaleDateString("uz-UZ")
        });

        const topicsCardsHtml = analysis.breakdown
          .map(b => {
            const barColor =
              b.pct >= 80 ? "bg-emerald-600" : b.pct >= 65 ? "bg-blue-600" : b.pct >= 45 ? "bg-amber-500" : "bg-rose-600";
            const adviceText = b.pct >= 75 ? b.strengthTip : b.gapTip;
            return `
              <div class="p-4 rounded-2xl bg-slate-50 border border-slate-200 space-y-2">
                <div class="flex items-center justify-between gap-2">
                  <span class="text-xs font-extrabold text-slate-900">${b.label}</span>
                  <span class="text-xs font-black text-blue-900">${b.score} / ${b.max} (${b.pct}%)</span>
                </div>
                <div class="w-full h-2 rounded-full bg-slate-200 overflow-hidden">
                  <div class="h-full ${barColor}" style="width: ${b.pct}%"></div>
                </div>
                <p class="text-[11px] text-slate-700 leading-relaxed">
                  <strong>${b.pct >= 75 ? "Kuchli tomon:" : "AI tavsiya:"}</strong> ${adviceText}
                </p>
              </div>
            `;
          })
          .join("");

        document.getElementById("diagResultBox").innerHTML = `
          <div class="flex flex-wrap items-center justify-between gap-3 pb-4 border-b border-slate-100">
            <div class="space-y-1">
              <div class="flex flex-wrap items-center gap-2">
                <span class="px-2.5 py-0.5 rounded-full text-xs font-bold bg-indigo-50 text-indigo-900 border border-indigo-200">
                  ${state.schoolId}-maktab · Maktab rahbari · 40 savol × 2.5 ball
                </span>
                <span class="px-2.5 py-0.5 rounded-full text-xs font-extrabold border ${analysis.levelBadgeClass}">
                  ${analysis.levelTitle}
                </span>
              </div>
              <h3 class="text-lg font-black text-slate-900 mt-1">${state.userName} — Rahbarlik salohiyati AI tahlili</h3>
            </div>
            <div class="text-right">
              <div class="text-2xl font-black text-blue-900">${score.toFixed(1)} / 100.0 ball</div>
              <div class="text-xs font-bold text-emerald-700">${correct}/${totalQ} to'g'ri (${pct}%)</div>
            </div>
          </div>

          <div class="p-4 rounded-2xl bg-indigo-50/80 border border-indigo-200 text-xs sm:text-sm text-indigo-950 leading-relaxed">
            ${analysis.aiOverview}
          </div>

          <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
            ${topicsCardsHtml}
          </div>

          <div class="grid grid-cols-1 md:grid-cols-3 gap-3">
            <div class="p-4 rounded-2xl bg-blue-50 border border-blue-200 space-y-1">
              <div class="text-xs font-extrabold text-blue-900">1–30 KUNLIK RAHBARLIK REJASI</div>
              <p class="text-xs text-blue-950 leading-relaxed">${analysis.horizon30}</p>
            </div>
            <div class="p-4 rounded-2xl bg-indigo-50 border border-indigo-200 space-y-1">
              <div class="text-xs font-extrabold text-indigo-900">31–60 KUNLIK RAHBARLIK REJASI</div>
              <p class="text-xs text-indigo-950 leading-relaxed">${analysis.horizon60}</p>
            </div>
            <div class="p-4 rounded-2xl bg-emerald-50 border border-emerald-200 space-y-1">
              <div class="text-xs font-extrabold text-emerald-900">61–90 KUNLIK RAHBARLIK REJASI</div>
              <p class="text-xs text-emerald-950 leading-relaxed">${analysis.horizon90}</p>
            </div>
          </div>

          <div class="flex flex-wrap gap-2 pt-2">
            <button type="button" onclick="goToStep(3)" class="px-4 py-2.5 rounded-xl bg-slate-900 text-white text-xs font-bold cursor-pointer">
              ← Savollar izohiga qaytish
            </button>
            <button type="button" onclick="startDiagnosticTest()" class="px-4 py-2.5 rounded-xl bg-blue-800 text-white text-xs font-bold cursor-pointer">
              Yangi 40 savollik rahbarlik testini boshlash
            </button>
          </div>
        `;

        savePlatformState();
        goToStep(4);
        showToast(`Rahbarlik testi yakunlandi: ${score.toFixed(1)} / 100.0 ball`);
        return;
      }

      const maxScore = isTeacher ? getTeacherMaxScore(state.subject) : 50.0;

      let score = 0;
      let correct = 0;
      let stage1Correct = 0;
      let stage1Total = 0;
      let stage2Correct = 0;
      let stage2Total = 0;
      const diffStats = {
        "Oddiy": { total: 0, ok: 0 },
        "O'rta": { total: 0, ok: 0 },
        "Murakkab": { total: 0, ok: 0 }
      };

      state.diagQuestions.forEach((q, idx) => {
        const isStage2 = q.stage === "2-bosqich";
        if (isStage2) stage2Total++;
        else stage1Total++;

        if (diffStats[q.difficulty]) diffStats[q.difficulty].total++;

        if (state.diagAnswers[idx] === q.correctIndex) {
          score += q.points;
          correct++;
          if (diffStats[q.difficulty]) diffStats[q.difficulty].ok++;
          if (isStage2) stage2Correct++;
          else stage1Correct++;
        }
      });

      score = +score.toFixed(1);
      state.diagSubmitted = true;
      state.xp += Math.max(15, Math.round((score / maxScore) * 40));
      updateZuhraHeader();

      renderQuestionCards("diagQuestionsContainer", state.diagQuestions, state.diagAnswers, true, "diag");
      document.getElementById("diagFinalSubmitBar").classList.add("hidden");

      const pct = computeSafePercent(correct, totalQ);
      const weakAreas = [];
      if (stage1Total > 0 && stage1Correct / stage1Total < 0.7) {
        weakAreas.push("1-bosqich (fan/nazariya)");
      }
      if (stage2Total > 0 && stage2Correct / stage2Total < 0.7) {
        weakAreas.push("2-bosqich (pedagogik/psixologik)");
      }
      Object.entries(diffStats).forEach(([dName, st]) => {
        if (st.total > 0 && st.ok / st.total < 0.65) {
          weakAreas.push(`${dName} darajadagi savollar (${st.ok}/${st.total})`);
        }
      });
      const gapSummary = weakAreas.length > 0 ? weakAreas.join("; ") : "Jiddiy bo'shliq aniqlanmadi (yuqori barqarorlik)";

      appendResultRecord({
        schoolId: state.schoolId,
        system: getSchoolSystemLabel(state.schoolId),
        role: state.role,
        category: isStaff ? state.category : state.grade,
        name: state.userName,
        subject: state.subject,
        score,
        maxScore,
        correct,
        totalQ,
        pct,
        stage1: `${stage1Correct}/${stage1Total}`,
        stage2: `${stage2Correct}/${stage2Total}`,
        gaps: gapSummary,
        date: new Date().toLocaleDateString("uz-UZ")
      });

      const stageBreakdownHtml = isStaff
        ? `
          <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div class="p-3.5 rounded-xl bg-blue-50 border border-blue-200">
              <div class="text-xs font-extrabold text-blue-900">1-bosqich: Mutaxassislik fani va kasb standarti</div>
              <div class="text-base font-black text-blue-950 mt-0.5">${stage1Correct} / ${stage1Total} to'g'ri</div>
              <div class="text-[11px] text-blue-800 mt-0.5">Har bir to'g'ri javob: ${getTeacherPointsPerQuestion(state.subject)} ball (maksimal ${maxScore} ball)</div>
            </div>
            <div class="p-3.5 rounded-xl bg-purple-50 border border-purple-200">
              <div class="text-xs font-extrabold text-purple-900">2-bosqich: Pedagogik mahorat va psixologik tayyorgarlik</div>
              <div class="text-base font-black text-purple-950 mt-0.5">${stage2Correct} / ${stage2Total} to'g'ri</div>
              <div class="text-[11px] text-purple-800 mt-0.5">Amaliy vaziyatlar va kompetensiyalar tahlili</div>
            </div>
          </div>
        `
        : "";

      document.getElementById("diagResultBox").innerHTML = `
        <div class="flex flex-wrap items-center justify-between gap-3 pb-4 border-b border-slate-100">
          <div>
            <span class="px-2.5 py-0.5 rounded-full text-xs font-bold bg-emerald-50 text-emerald-800 border border-emerald-200">
              ${state.schoolId}-maktab · ${state.role} · ${state.subject}
            </span>
            <h3 class="text-lg font-black text-slate-900 mt-1">${state.userName} — Yakuniy natija</h3>
          </div>
          <div class="text-right">
            <div class="text-2xl font-black text-blue-900">${score} / ${maxScore} ball</div>
            <div class="text-xs font-bold text-emerald-700">${correct}/${totalQ} to'g'ri (${pct}%)</div>
          </div>
        </div>

        ${stageBreakdownHtml}

        <div class="p-3.5 rounded-2xl bg-amber-50 border border-amber-200 text-xs text-amber-950">
          <strong>Aniqlangan bo'shliqlar tahlili:</strong> ${gapSummary}
        </div>

        <div class="grid grid-cols-1 md:grid-cols-3 gap-3">
          <div class="p-4 rounded-2xl bg-blue-50 border border-blue-200 space-y-1">
            <div class="text-xs font-extrabold text-blue-900">1–30 KUNLIK BOSQICH</div>
            <p class="text-xs text-blue-950 leading-relaxed">
              ${isStaff
                ? `${state.subject} bo'yicha 1-bosqich va 2-bosqich yo'nalishlaridagi mavzular hamda aniqlangan bo'shliqlarni tahlil qilish.`
                : `${state.subject} fanidan ${state.grade} (${state.age} yosh) mavzulari bo'yicha asosiy formulalar va grafik/sxemalarni tahlil qilish, tahliliy masalalar yechish.`}
            </p>
          </div>
          <div class="p-4 rounded-2xl bg-indigo-50 border border-indigo-200 space-y-1">
            <div class="text-xs font-extrabold text-indigo-900">31–60 KUNLIK BOSQICH</div>
            <p class="text-xs text-indigo-950 leading-relaxed">
              ${isStaff
                ? `Differensial o'qitish va psixologik tayyorgarlik keys-topshiriqlarini amaliyotga tatbiq etish.`
                : `O'rta va murakkab masalalarni mustaqil yechish, vaqt bo'yicha sinovlarni muntazam topshirish.`}
            </p>
          </div>
          <div class="p-4 rounded-2xl bg-emerald-50 border border-emerald-200 space-y-1">
            <div class="text-xs font-extrabold text-emerald-900">61–90 KUNLIK BOSQICH</div>
            <p class="text-xs text-emerald-950 leading-relaxed">
              ${isStaff
                ? `40 savollik test simulyatsiyalarida yuqori ballga erishish va maktab metodik birlashmasida ilg'or tajriba almashish.`
                : `Abituriyent 189.0 ballik blok testlarda yuqori ko'rsatkichga chiqish va xatolar ustida Finlyandiya refleksiya usulida ishlash.`}
            </p>
          </div>
        </div>

        <div class="flex flex-wrap gap-2 pt-2">
          <button type="button" onclick="goToStep(3)" class="px-4 py-2.5 rounded-xl bg-slate-900 text-white text-xs font-bold cursor-pointer">
            ← Savollar izohiga qaytish
          </button>
          <button type="button" onclick="startDiagnosticTest()" class="px-4 py-2.5 rounded-xl bg-blue-800 text-white text-xs font-bold cursor-pointer">
            Yangi noyob test boshlash
          </button>
        </div>
      `;

      savePlatformState();
      goToStep(4);
      showToast(`Test yakunlandi: ${score} / ${maxScore} ball`);
    }

    function build33SchoolsList() {
      const records = getStoredResults();
      const list = [];
      for (let id = 1; id <= 33; id++) {
        const isNew = isNewAssessmentSchool(id);
        const schoolRecs = records.filter(r => Number(r.schoolId) === id && Number(r.maxScore) > 0);
        const hasOfficialQ1 = Object.prototype.hasOwnProperty.call(Q1_CHSB_SCORES, id);
        const baseScore = hasOfficialQ1
          ? Q1_CHSB_SCORES[id]
          : 64.2 + ((id * 5) % 14) * 1.25;

        let avg100 = baseScore;
        if (schoolRecs.length > 0) {
          const rec100Sum = schoolRecs.reduce((sum, r) => {
            const pctVal =
              typeof r.pct === "number" && Number.isFinite(r.pct)
                ? r.pct
                : computeSafePercent(r.score, r.maxScore);
            return sum + pctVal;
          }, 0);
          avg100 = (baseScore * 4 + rec100Sum) / (4 + schoolRecs.length);
        }

        const roundedAvg = +Math.min(100.0, Math.max(0, avg100)).toFixed(1);
        list.push({
          id,
          name: `${id}-maktab`,
          isNew,
          categoryLabel: getSchoolSystemLabel(id),
          zone: classifySchoolZone(roundedAvg),
          avg: roundedAvg,
          participants: 40 + ((id * 13) % 35) + schoolRecs.length
        });
      }
      return list.sort((a, b) => b.avg - a.avg);
    }

    function renderZoneSummaryCards(schools) {
      const box = document.getElementById("zoneSummaryCards");
      if (!box) return;
      const newSchools = schools.filter(s => s.isNew);
      const green = newSchools.filter(s => s.zone.key === "green");
      const yellow = newSchools.filter(s => s.zone.key === "yellow");
      const red = newSchools.filter(s => s.zone.key === "red");

      box.innerHTML = `
        <button type="button" onclick="setRankingFilter('green')" class="text-left p-4 rounded-2xl bg-emerald-50/90 hover:bg-emerald-100/80 border-2 border-emerald-300 transition cursor-pointer">
          <div class="flex items-center justify-between">
            <span class="text-xs font-black text-emerald-900">YASHIL MAKTABLAR (≥ 80.0%)</span>
            <span class="px-2.5 py-0.5 rounded-full text-xs font-black bg-emerald-600 text-white">${green.length} ta</span>
          </div>
          <p class="text-[11px] text-emerald-950 font-semibold mt-1.5 leading-snug">
            ${green.map(s => `${s.id}-m. (${s.avg}%)`).join(", ") || "—"}
          </p>
        </button>

        <button type="button" onclick="setRankingFilter('yellow')" class="text-left p-4 rounded-2xl bg-amber-50/90 hover:bg-amber-100/80 border-2 border-amber-300 transition cursor-pointer">
          <div class="flex items-center justify-between">
            <span class="text-xs font-black text-amber-950">SARIQ MAKTABLAR (70.0–79.9%)</span>
            <span class="px-2.5 py-0.5 rounded-full text-xs font-black bg-amber-400 text-slate-950">${yellow.length} ta</span>
          </div>
          <p class="text-[11px] text-amber-950 font-semibold mt-1.5 leading-snug">
            ${yellow.map(s => `${s.id}-m. (${s.avg}%)`).join(", ") || "—"}
          </p>
        </button>

        <button type="button" onclick="setRankingFilter('red')" class="text-left p-4 rounded-2xl bg-rose-50/90 hover:bg-rose-100/80 border-2 border-rose-300 transition cursor-pointer">
          <div class="flex items-center justify-between">
            <span class="text-xs font-black text-rose-900">QIZIL MAKTABLAR (&lt; 70.0%)</span>
            <span class="px-2.5 py-0.5 rounded-full text-xs font-black bg-rose-600 text-white">${red.length} ta</span>
          </div>
          <p class="text-[11px] text-rose-950 font-semibold mt-1.5 leading-snug">
            ${red.map(s => `${s.id}-m. (${s.avg}%)`).join(", ") || "—"}
          </p>
        </button>
      `;
    }

    function setRegionalSortKey(key) {
      state.regionalSortKey = key;
      const keys = ["overall", "ona", "mater", "che", "fiz", "biol", "kim"];
      keys.forEach(k => {
        const btn = document.getElementById(`regSort-${k}`);
        if (!btn) return;
        btn.className =
          k === key
            ? "px-3 py-2 rounded-xl text-xs font-extrabold bg-indigo-700 text-white cursor-pointer"
            : "px-3 py-2 rounded-xl text-xs font-bold bg-indigo-50 text-indigo-950 border border-indigo-200 hover:bg-indigo-100 cursor-pointer";
      });
      savePlatformState();
      renderRegionalComparisonTable();
    }

    function renderRegionalComparisonTable() {
      const tbody = document.getElementById("regionalComparisonBody");
      if (!tbody) return;

      const q = (document.getElementById("regionalSearchInput")?.value || "").trim().toLowerCase();
      const sortKey = state.regionalSortKey || "overall";

      let rows = REGIONAL_DISTRICTS_Q1.slice();
      if (q) {
        rows = rows.filter(r => r.name.toLowerCase().includes(q));
      }

      if (sortKey === "overall") {
        rows.sort((a, b) => a.rank - b.rank);
      } else {
        rows.sort((a, b) => Number(b[sortKey]) - Number(a[sortKey]));
      }

      const karmanaRow = REGIONAL_DISTRICTS_Q1.find(r => r.name.toLowerCase().includes("karmana"));
      const regAvgOverall = (
        REGIONAL_DISTRICTS_Q1.reduce((acc, r) => acc + r.overall, 0) / REGIONAL_DISTRICTS_Q1.length
      ).toFixed(1);

      const deltaSummaryEl = document.getElementById("karmanaRegionalDeltaSummary");
      if (deltaSummaryEl && karmanaRow) {
        const diff = (karmanaRow.overall - Number(regAvgOverall)).toFixed(1);
        const sign = Number(diff) >= 0 ? `+${diff}` : diff;
        deltaSummaryEl.textContent = `Viloyat o‘rtachasi: ${regAvgOverall}% (${sign}% farq) · Chet tili: ${karmanaRow.che}%`;
      }

      tbody.innerHTML = rows
        .map((r, idx) => {
          const isKarmana = r.name.toLowerCase().includes("karmana");
          const displayOrder = sortKey === "overall" ? r.rank : idx + 1;
          const rowCls = isKarmana
            ? "bg-amber-50/90 hover:bg-amber-100/70 font-bold"
            : "hover:bg-indigo-50/40";

          const fmtCell = (val, field) => {
            const activeCls = sortKey === field ? "underline decoration-indigo-600 decoration-2 font-black" : "font-bold";
            return `<td class="py-3 px-3 text-right ${activeCls} text-slate-800">${Number(val).toFixed(1)}%</td>`;
          };

          return `
            <tr class="${rowCls}">
              <td class="py-3 px-3 font-extrabold text-indigo-950">#${displayOrder} <span class="text-[10px] text-slate-400">(Vil: ${r.rank})</span></td>
              <td class="py-3 px-3 font-extrabold text-slate-900">
                ${r.name}
                ${
                  isKarmana
                    ? `<span class="ml-1.5 px-2 py-0.5 rounded-full text-[10px] font-black bg-amber-400 text-slate-950">BIZNING TUMAN</span>`
                    : ""
                }
              </td>
              <td class="py-3 px-3 text-center font-bold text-slate-700">${r.schoolsCount} ta</td>
              <td class="py-3 px-3 text-right font-black ${isKarmana ? "text-indigo-900" : "text-blue-900"}">${r.overall.toFixed(1)}%</td>
              ${fmtCell(r.ona, "ona")}
              ${fmtCell(r.mater, "mater")}
              ${fmtCell(r.che, "che")}
              ${fmtCell(r.fiz, "fiz")}
              ${fmtCell(r.biol, "biol")}
              ${fmtCell(r.kim, "kim")}
            </tr>
          `;
        })
        .join("");
    }

    function renderSelectedSubjectSchoolsBreakdown(subjName) {
      const titleEl = document.getElementById("selectedSubjectTitle");
      const extEl = document.getElementById("selectedSubjectExtremes");
      const barsEl = document.getElementById("selectedSubjectSchoolsBars");
      if (!titleEl || !extEl || !barsEl) return;

      const data = Q1_SUBJECT_RANKINGS[subjName];
      if (!data) {
        titleEl.textContent = `${subjName} — 1-chorak fan reytingi`;
        extEl.textContent = "100.0 ballik o‘lchov";
        barsEl.innerHTML = `<div class="text-xs text-slate-600">Ushbu fan bo‘yicha 1-chorak markazlashgan fan diagrammasi ma'lumoti kiritilmagan.</div>`;
        return;
      }

      const entries = Object.entries(data.schools)
        .map(([schoolId, val]) => ({ id: Number(schoolId), score: Number(val) }))
        .sort((a, b) => b.score - a.score);

      titleEl.textContent = `${subjName} — Maktablar kesimida reyting (O‘rtacha: ${data.avg}%)`;
      extEl.textContent = `Eng yuqori: ${data.highNote} · Eng past: ${data.lowNote}`;

      barsEl.innerHTML = entries
        .map((item, idx) => {
          const z = classifySchoolZone(item.score);
          return `
            <div class="flex items-center justify-between px-3 py-2 rounded-xl border border-slate-200 bg-slate-50/70">
              <span class="font-bold text-slate-800">#${idx + 1} · ${item.id}-maktab</span>
              <span class="px-2 py-0.5 rounded-full text-[10px] font-extrabold ${z.badgeClass}">${z.label.split(" ")[0]}</span>
              <span class="font-black ${z.scoreClass}">${item.score.toFixed(1)}%</span>
            </div>
          `;
        })
        .join("");
    }

    function selectSubjectForRankingView(subjName) {
      state.selectedSubjectForRanking = subjName;
      savePlatformState();
      populateStatsPanelContent();
    }

    function populateStatsPanelContent() {
      const schools = build33SchoolsList();
      const newS = schools.filter(s => s.isNew);
      const greenS = newS.filter(s => s.zone.key === "green");
      const yellowS = newS.filter(s => s.zone.key === "yellow");
      const redS = newS.filter(s => s.zone.key === "red");
      const avgFn = arr => (arr.length ? (arr.reduce((acc, x) => acc + x.avg, 0) / arr.length).toFixed(1) : "0.0");

      document.getElementById("statNewAvg").textContent = `${avgFn(newS)} / 100.0`;
      document.getElementById("statGreenCount").textContent = `${greenS.length} ta`;
      document.getElementById("statYellowCount").textContent = `${yellowS.length} ta`;
      document.getElementById("statRedCount").textContent = `${redS.length} ta`;

      const subjectOrder = Object.keys(Q1_SUBJECT_RANKINGS);
      document.getElementById("elevenSubjectsStatGrid").innerHTML = subjectOrder
        .map(subj => {
          const info = Q1_SUBJECT_RANKINGS[subj];
          const isSelected = state.selectedSubjectForRanking === subj;
          const z = classifySchoolZone(info.avg);
          return `
            <button
              type="button"
              onclick="selectSubjectForRankingView('${subj.replace(/'/g, "\\'")}')"
              class="text-left p-3.5 rounded-2xl bg-white border-2 ${isSelected ? "border-blue-700 ring-2 ring-blue-200" : "border-blue-200 hover:border-blue-400"} shadow-sm transition cursor-pointer">
              <div class="flex items-center justify-between gap-2">
                <span class="text-xs font-extrabold text-blue-950 truncate">${subj}</span>
                <span class="px-2 py-0.5 rounded-full text-[10px] font-bold ${z.badgeClass}">${z.label.split(" ")[0]}</span>
              </div>
              <div class="text-lg font-black text-blue-900 mt-1">${info.avg.toFixed(1)} / 100.0</div>
              <div class="text-[10px] text-slate-600 mt-1">▲ ${info.highNote}</div>
              <div class="text-[10px] text-slate-600">▼ ${info.lowNote}</div>
            </button>
          `;
        })
        .join("");

      renderSelectedSubjectSchoolsBreakdown(state.selectedSubjectForRanking);
    }

    function toggleAllUsersStatistics() {
      const panel = document.getElementById("allUsersStatsPanel");
      const btn = document.getElementById("statsToggleBtn");
      const opening = panel.classList.contains("hidden");
      panel.classList.toggle("hidden");
      btn.textContent = opening ? "Statistikani yashirish" : "Statistik ma'lumotlarni ko'rish";

      if (opening) {
        populateStatsPanelContent();
      }
    }

    function setRankingFilter(filterType) {
      state.rankingFilter = filterType;
      const filterIds = ["all", "green", "yellow", "red", "new", "trad"];
      filterIds.forEach(t => {
        const el = document.getElementById(`rankFilter-${t}`);
        if (!el) return;
        const active = t === filterType;
        if (active) {
          el.className = "min-h-[40px] px-3.5 py-2 rounded-2xl text-xs font-extrabold bg-blue-700 text-white shadow-xs cursor-pointer";
        } else if (t === "green") {
          el.className = "min-h-[40px] px-3.5 py-2 rounded-2xl text-xs font-bold bg-emerald-50 text-emerald-900 border border-emerald-300 hover:bg-emerald-100 cursor-pointer";
        } else if (t === "yellow") {
          el.className = "min-h-[40px] px-3.5 py-2 rounded-2xl text-xs font-bold bg-amber-50 text-amber-900 border border-amber-300 hover:bg-amber-100 cursor-pointer";
        } else if (t === "red") {
          el.className = "min-h-[40px] px-3.5 py-2 rounded-2xl text-xs font-bold bg-rose-50 text-rose-900 border border-rose-300 hover:bg-rose-100 cursor-pointer";
        } else if (t === "trad") {
          el.className = "min-h-[40px] px-3.5 py-2 rounded-2xl text-xs font-bold bg-slate-100 text-slate-800 border border-slate-300 hover:bg-slate-200 cursor-pointer";
        } else {
          el.className = "min-h-[40px] px-3.5 py-2 rounded-2xl text-xs font-bold bg-blue-50 text-blue-900 border border-blue-200 hover:bg-blue-100 cursor-pointer";
        }
      });
      savePlatformState();
      renderSchoolsRanking();
    }

    function renderSchoolsRanking() {
      const allSchools = build33SchoolsList();
      renderZoneSummaryCards(allSchools);

      const q = (document.getElementById("rankingSearchInput").value || "").trim().toLowerCase();
      let rows = allSchools.slice();

      if (state.rankingFilter === "green") rows = rows.filter(r => r.zone.key === "green");
      else if (state.rankingFilter === "yellow") rows = rows.filter(r => r.zone.key === "yellow");
      else if (state.rankingFilter === "red") rows = rows.filter(r => r.zone.key === "red");
      else if (state.rankingFilter === "new") rows = rows.filter(r => r.isNew);
      else if (state.rankingFilter === "trad") rows = rows.filter(r => !r.isNew);

      if (q) {
        rows = rows.filter(
          r =>
            String(r.id).includes(q) ||
            r.name.toLowerCase().includes(q) ||
            r.zone.label.toLowerCase().includes(q)
        );
      }

      document.getElementById("schoolsRankingBody").innerHTML = rows
        .map(
          (s, idx) => `
          <tr class="${s.zone.rowClass}">
            <td class="py-3.5 px-4 font-extrabold text-slate-900">#${idx + 1}</td>
            <td class="py-3.5 px-4 font-bold text-blue-950">${s.name}</td>
            <td class="py-3.5 px-4">
              <span class="px-2.5 py-1 rounded-full text-[11px] font-bold ${
                s.isNew ? "bg-blue-100 text-blue-900" : "bg-slate-100 text-slate-800"
              }">
                ${s.categoryLabel}
              </span>
            </td>
            <td class="py-3.5 px-4">
              <span class="px-2.5 py-1 rounded-full text-[11px] font-extrabold ${s.zone.badgeClass}">
                ${s.zone.label} (${s.zone.rangeText})
              </span>
            </td>
            <td class="py-3.5 px-4 text-right font-black ${s.zone.scoreClass}">${s.avg.toFixed(1)} / 100.0</td>
            <td class="py-3.5 px-4 text-right text-slate-600">${s.participants} nafar</td>
          </tr>
        `
        )
        .join("");
    }

    // O'zbekiston OTM lari bo'yicha taxminiy o'tish ballari bazasi (189.0 ballik shkala)
    const UZ_UNIVERSITIES_DB = [
      { name: "Toshkent davlat yuridik universiteti (TDYU)", aliases: ["tdyu", "yuridik", "huquq"], grant: 174, contract: 146, tags: ["Huquq", "Tarix", "Ona tili va adabiyot"] },
      { name: "Toshkent tibbiyot akademiyasi (TTA)", aliases: ["tta", "tibbiyot akademiya", "med"], grant: 168, contract: 138, tags: ["Biologiya", "Kimyo"] },
      { name: "Toshkent davlat iqtisodiyot universiteti (TDIU)", aliases: ["tdiu", "iqtisod", "narxoz", "moliya"], grant: 160, contract: 128, tags: ["Matematika", "Ingliz tili", "Geografiya"] },
      { name: "O'zbekiston Milliy universiteti (O'zMU)", aliases: ["ozmu", "o'zmu", "milliy"], grant: 154, contract: 118, tags: ["Matematika", "Fizika", "Kimyo", "Biologiya", "Tarix", "Ona tili va adabiyot"] },
      { name: "Toshkent axborot texnologiyalari universiteti (TATU)", aliases: ["tatu", "axborot", "it"], grant: 152, contract: 112, tags: ["Matematika", "Fizika", "Informatika"] },
      { name: "Toshkent davlat texnika universiteti (TDTU)", aliases: ["tdtu", "texnika", "politexnika"], grant: 140, contract: 98, tags: ["Matematika", "Fizika", "Informatika"] },
      { name: "O'zbekiston davlat jahon tillari universiteti (O'zDJTU)", aliases: ["ozdjtu", "o'zdjtu", "jahon tillari"], grant: 156, contract: 122, tags: ["Ingliz tili", "Rus tili", "Ona tili va adabiyot"] },
      { name: "Toshkent davlat pedagogika universiteti (TDPU)", aliases: ["tdpu", "nizomiy", "pedagogika"], grant: 136, contract: 94, tags: ["Ona tili va adabiyot", "Tarix", "Matematika", "Ingliz tili", "Jismoniy tarbiya", "Musiqa madaniyati"] },
      { name: "Samarqand davlat tibbiyot universiteti (SamDTU)", aliases: ["samdtu", "samarqand tibbiyot"], grant: 158, contract: 126, tags: ["Biologiya", "Kimyo"] },
      { name: "Samarqand davlat universiteti (SamDU)", aliases: ["samdu", "samarqand davlat"], grant: 138, contract: 98, tags: ["Matematika", "Fizika", "Kimyo", "Biologiya", "Tarix", "Geografiya", "Ona tili va adabiyot"] },
      { name: "Samarqand davlat chet tillar instituti (SamDChTI)", aliases: ["samdchti", "samarqand chet"], grant: 148, contract: 110, tags: ["Ingliz tili", "Rus tili"] },
      { name: "Buxoro davlat tibbiyot instituti", aliases: ["buxoro tibbiyot", "buxdti"], grant: 152, contract: 120, tags: ["Biologiya", "Kimyo"] },
      { name: "Buxoro davlat universiteti (BuxDU)", aliases: ["buxdu", "buxoro davlat"], grant: 130, contract: 90, tags: ["Matematika", "Tarix", "Ona tili va adabiyot", "Geografiya", "Ingliz tili", "Biologiya"] },
      { name: "Navoiy davlat universiteti (NavDU)", aliases: ["navdu", "navoiy davlat", "navdpi", "navoiy pedagogika"], grant: 124, contract: 84, tags: ["Matematika", "Fizika", "Tarix", "Ona tili va adabiyot", "Ingliz tili", "Biologiya", "Kimyo", "Geografiya", "Musiqa madaniyati", "Jismoniy tarbiya"] },
      { name: "Navoiy davlat konchilik va texnologiyalar universiteti (NDKTU)", aliases: ["ndktu", "konchilik", "navoiy tex"], grant: 122, contract: 82, tags: ["Matematika", "Fizika", "Kimyo", "Informatika"] },
      { name: "Qarshi davlat universiteti (QarDU)", aliases: ["qardu", "qarshi davlat"], grant: 126, contract: 86, tags: ["Matematika", "Fizika", "Tarix", "Ona tili va adabiyot", "Biologiya", "Geografiya"] },
      { name: "Farg'ona davlat universiteti (FarDU)", aliases: ["fardu", "farg'ona", "fargona"], grant: 128, contract: 88, tags: ["Matematika", "Tarix", "Ona tili va adabiyot", "Ingliz tili", "Biologiya", "Kimyo"] },
      { name: "Namangan davlat universiteti (NamDU)", aliases: ["namdu", "namangan"], grant: 126, contract: 85, tags: ["Matematika", "Tarix", "Ona tili va adabiyot", "Ingliz tili", "Kimyo"] },
      { name: "Andijon davlat universiteti (ADU)", aliases: ["adu", "andijon davlat"], grant: 125, contract: 85, tags: ["Matematika", "Tarix", "Ona tili va adabiyot", "Biologiya"] },
      { name: "Urganch davlat universiteti (UrDU)", aliases: ["urdu", "urganch"], grant: 124, contract: 82, tags: ["Matematika", "Fizika", "Tarix", "Ona tili va adabiyot", "Ingliz tili"] },
      { name: "Jizzax davlat pedagogika universiteti (JDPU)", aliases: ["jdpu", "jizzax"], grant: 118, contract: 78, tags: ["Ona tili va adabiyot", "Tarix", "Matematika", "Ingliz tili", "Biologiya", "Musiqa madaniyati", "Jismoniy tarbiya"] },
      { name: "Guliston davlat universiteti (GulDU)", aliases: ["guldu", "guliston"], grant: 116, contract: 76, tags: ["Matematika", "Tarix", "Ona tili va adabiyot", "Biologiya", "Geografiya"] },
      { name: "Termiz davlat universiteti (TerDU)", aliases: ["terdu", "termiz"], grant: 115, contract: 75, tags: ["Matematika", "Tarix", "Ona tili va adabiyot", "Fizika", "Geografiya"] },
      { name: "Nukus davlat pedagogika instituti", aliases: ["nukus", "ndpi", "qoraqalpoq"], grant: 110, contract: 72, tags: ["Ona tili va adabiyot", "Tarix", "Matematika", "Ingliz tili", "Jismoniy tarbiya"] }
    ];

    function findUzUniversity(query) {
      const q = (query || "").trim().toLowerCase();
      if (!q) return null;
      return UZ_UNIVERSITIES_DB.find(u =>
        u.name.toLowerCase().includes(q) ||
        q.includes(u.name.toLowerCase()) ||
        u.aliases.some(a => q.includes(a))
      ) || null;
    }

    function analyzeAbituriyentUniversityChance(totalScore, targetUniName, tanlov1, tanlov2) {
      const matched = findUzUniversity(targetUniName);
      const refUni = matched || {
        name: targetUniName || "Tanlangan OTM",
        grant: 142,
        contract: 98,
        isEstimatedDefault: true
      };

      let targetStatus = "";
      let targetStatusClass = "";
      let targetDetail = "";
      let canEnterTarget = false;

      if (totalScore >= refUni.grant) {
        canEnterTarget = true;
        targetStatus = "HA — Grant asosida kirish imkoniyati yuqori";
        targetStatusClass = "bg-emerald-100 text-emerald-950 border-emerald-400";
        targetDetail = `Sizning ballingiz (${totalScore}) taxminiy grant chegarasidan (${refUni.grant}) ${(totalScore - refUni.grant).toFixed(1)} ballga yuqori.`;
      } else if (totalScore >= refUni.contract) {
        canEnterTarget = true;
        targetStatus = "HA — Shartnoma (kontrakt) asosida kirish imkoniyati bor";
        targetStatusClass = "bg-amber-100 text-amber-950 border-amber-400";
        targetDetail = `Kontrakt chegarasidan (${refUni.contract}) ${(totalScore - refUni.contract).toFixed(1)} ball yuqori. Grant uchun yana ${(refUni.grant - totalScore).toFixed(1)} ball kerak.`;
      } else {
        canEnterTarget = false;
        targetStatus = "HOZIRCHA YO'Q — Ball yetarli emas";
        targetStatusClass = "bg-rose-100 text-rose-950 border-rose-400";
        targetDetail = `Kontrakt chegarasigacha (${refUni.contract}) yana ${(refUni.contract - totalScore).toFixed(1)} ball, grantgacha (${refUni.grant}) ${(refUni.grant - totalScore).toFixed(1)} ball yetishmayapti.`;
      }

      if (refUni.isEstimatedDefault) {
        targetDetail += " (Eslatma: kiritilgan OTM bazada aniq topilmagani uchun o'rtacha mezon olindi.)";
      }

      // Tanlov fanlari va ballga mos 5 ta eng yaxshi OTM tavsiyasi
      const scoredList = UZ_UNIVERSITIES_DB.map(u => {
        const tagMatch = (u.tags.includes(tanlov1) ? 2 : 0) + (u.tags.includes(tanlov2) ? 2 : 0);
        const canGrant = totalScore >= u.grant;
        const canContract = totalScore >= u.contract;
        const chanceType = canGrant ? "Grant" : canContract ? "Kontrakt" : "Ball yetishmaydi";
        // Moslik balli: kirish imkoni bor + fan mosligi + ballga yaqinligi
        let fit = tagMatch * 10;
        if (canGrant) fit += 60 - Math.min(25, Math.abs(totalScore - u.grant) * 0.4);
        else if (canContract) fit += 45 - Math.min(20, Math.abs(totalScore - u.contract) * 0.3);
        else fit += Math.max(0, 20 - (u.contract - totalScore) * 0.5);
        return { ...u, tagMatch, canGrant, canContract, chanceType, fit };
      });

      const eligible = scoredList.filter(u => u.canContract).sort((a, b) => b.fit - a.fit);
      let top5 = eligible.slice(0, 5);
      if (top5.length < 5) {
        const rest = scoredList
          .filter(u => !top5.some(t => t.name === u.name))
          .sort((a, b) => (a.contract - totalScore) - (b.contract - totalScore));
        top5 = [...top5, ...rest.slice(0, 5 - top5.length)];
      }

      return {
        targetUniName: targetUniName || "Kiritilmagan",
        canEnterTarget,
        targetStatus,
        targetStatusClass,
        targetDetail,
        refGrant: refUni.grant,
        refContract: refUni.contract,
        top5
      };
    }

    async function confirmAbituriyentSubjects() {
      await syncGlobalUsedSignaturesFromServer();
      const targetUni = (document.getElementById("abitTargetUniversity")?.value || "").trim();
      const mand1 = document.getElementById("abitMandSubject1")?.value || "Ona tili va adabiyot";
      const mand2 = document.getElementById("abitMandSubject2")?.value || "Matematika";
      const mand3 = document.getElementById("abitMandSubject3")?.value || "Tarix";
      const m1 = document.getElementById("abitMainSubject1").value;
      const m2 = document.getElementById("abitMainSubject2").value;

      if (!targetUni) {
        showToast("Iltimos, qaysi oliy ta'lim muassasasiga kirish istagingiz borligini yozing!");
        document.getElementById("abitTargetUniversity")?.focus();
        return;
      }
      if (new Set([mand1, mand2, mand3]).size < 3) {
        showToast("3 ta majburiy fan bir-biridan farqli bo'lishi kerak!");
        return;
      }
      if (m1 === m2) {
        showToast("1-Tanlov fan va 2-Tanlov fan bir xil bo'lmasligi kerak!");
        return;
      }

      const buildBlock = (subj, cnt, pts, label) =>
        generateTestSuiteForRole(subj, false)
          .slice(0, cnt)
          .map(q => ({ ...q, points: pts, tag: `[${label} · ${subj} · ${pts} ball]` }));

      const full90 = [
        ...buildBlock(mand1, 10, 1.1, "Majburiy"),
        ...buildBlock(mand2, 10, 1.1, "Majburiy"),
        ...buildBlock(mand3, 10, 1.1, "Majburiy"),
        ...buildBlock(m1, 30, 3.1, "1-Tanlov fan"),
        ...buildBlock(m2, 30, 2.1, "2-Tanlov fan")
      ].map((q, idx) => ({ ...q, number: idx + 1 }));

      state.abitCombo = { mand: [mand1, mand2, mand3], main1: m1, main2: m2, targetUni };
      state.abitQuestions = full90;
      state.abitAnswers = {};
      state.abitSubmitted = false;

      document.getElementById("abitSelectionStatus").textContent = `OTM: ${targetUni} | Majburiy: ${mand1}, ${mand2}, ${mand3} | Tanlov: ${m1} (3.1), ${m2} (2.1)`;
      document.getElementById("abitComboSubtitle").textContent = `${targetUni} · Majburiy (30) + Tanlov: ${m1} (30) + ${m2} (30)`;
      document.getElementById("abitScoreBanner").classList.add("hidden");
      document.getElementById("abitFinalSubmitBar").classList.add("hidden");
      document.getElementById("abitTestWorkspace").classList.remove("hidden");

      renderQuestionCards("abitQuestionsContainer", full90, {}, false, "abit");
      updateAbitCounter();
      showToast("90 savollik Abituriyent bloki tayyorlandi!");
    }

    function submitAbituriyentExam() {
      const totalQ = state.abitQuestions.length || 90;
      if (Object.keys(state.abitAnswers).length < totalQ) {
        showToast(`Iltimos, avval barcha ${totalQ} ta savolga javob bering!`);
        return;
      }

      let total = 0;
      let correctCnt = 0;
      state.abitQuestions.forEach((q, idx) => {
        if (state.abitAnswers[idx] === q.correctIndex) {
          total += q.points;
          correctCnt++;
        }
      });
      total = +total.toFixed(1);
      state.abitSubmitted = true;

      const pct = computeSafePercent(total, 189);
      const mandStr = (state.abitCombo.mand || []).join(", ");
      const targetUni = state.abitCombo.targetUni || "";
      const comboLabel = `${state.abitCombo.main1} + ${state.abitCombo.main2} (Majburiy: ${mandStr}) · OTM: ${targetUni}`;

      const uniAI = analyzeAbituriyentUniversityChance(total, targetUni, state.abitCombo.main1, state.abitCombo.main2);
      const top5Summary = uniAI.top5.map(u => `${u.name} (${u.chanceType})`).join("; ");

      state.xp += Math.max(20, Math.round((total / 189) * 50));
      updateZuhraHeader();
      savePlatformState();

      appendResultRecord({
        schoolId: state.schoolId,
        system: getSchoolSystemLabel(state.schoolId),
        role: "Abituriyent",
        category: state.grade,
        name: state.userName || "Foydalanuvchi",
        subject: comboLabel,
        score: total,
        maxScore: 189,
        correct: correctCnt,
        totalQ: 90,
        pct,
        stage1: `${correctCnt}/90`,
        stage2: targetUni || "—",
        gaps: `AI OTM xulosasi: ${uniAI.targetStatus}. Tavsiya etilgan 5 OTM: ${top5Summary}`,
        date: new Date().toLocaleDateString("uz-UZ")
      });

      renderQuestionCards("abitQuestionsContainer", state.abitQuestions, state.abitAnswers, true, "abit");
      document.getElementById("abitFinalSubmitBar").classList.add("hidden");

      const top5Html = uniAI.top5
        .map((u, idx) => {
          const badgeCls = u.canGrant
            ? "bg-emerald-100 text-emerald-900 border-emerald-300"
            : u.canContract
            ? "bg-amber-100 text-amber-950 border-amber-300"
            : "bg-rose-100 text-rose-900 border-rose-300";
          const statusLabel = u.canGrant
            ? "Grant ehtimoli yuqori"
            : u.canContract
            ? "Kontrakt ehtimoli bor"
            : `Yana ${(u.contract - total).toFixed(1)} ball kerak`;
          return `
            <div class="p-3.5 rounded-2xl bg-slate-50 border border-slate-200 flex flex-wrap items-center justify-between gap-2">
              <div class="space-y-0.5">
                <div class="text-xs sm:text-sm font-black text-slate-900">${idx + 1}. ${u.name}</div>
                <div class="text-[11px] text-slate-600">Taxminiy chegara — Grant: <strong>${u.grant}</strong> | Kontrakt: <strong>${u.contract}</strong></div>
              </div>
              <span class="px-2.5 py-1 rounded-full text-[11px] font-extrabold border ${badgeCls}">${statusLabel}</span>
            </div>
          `;
        })
        .join("");

      const banner = document.getElementById("abitScoreBanner");
      banner.classList.remove("hidden");
      banner.innerHTML = `
        <div class="space-y-4">
          <div class="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-amber-200">
            <div>
              <div class="text-xs font-bold text-amber-800">Abituriyent yakuniy balli</div>
              <div class="text-xl sm:text-2xl font-black text-slate-900">${total} / 189.0 ball (${correctCnt}/90 to'g'ri)</div>
            </div>
            <span class="px-3.5 py-1.5 rounded-xl bg-amber-100 text-amber-950 text-xs sm:text-sm font-extrabold">
              ${pct}% natija
            </span>
          </div>

          <div class="p-4 rounded-2xl border-2 ${uniAI.targetStatusClass} space-y-1.5">
            <div class="text-xs font-extrabold uppercase tracking-wide">AI tahlil — Tanlangan OTM: ${uniAI.targetUniName}</div>
            <div class="text-sm sm:text-base font-black">${uniAI.targetStatus}</div>
            <p class="text-xs sm:text-sm leading-relaxed">${uniAI.targetDetail}</p>
          </div>

          <div class="space-y-2.5">
            <h4 class="text-xs sm:text-sm font-black text-slate-900">
              AI tavsiyasi: Olgan ballingiz (${total}) bo'yicha O'zbekistondagi 5 ta OTM imkoniyati
            </h4>
            <div class="space-y-2">${top5Html}</div>
            <p class="text-[11px] text-slate-500">
              Eslatma: O'tish ballari taxminiy yo'naltiruvchi ko'rsatkichlar bo'lib, rasmiy qabul kvotalari va yil bo'yicha o'zgarishi mumkin.
            </p>
          </div>
        </div>
      `;
      banner.scrollIntoView({ behavior: "smooth", block: "center" });
      showToast(`Abituriyent natijasi: ${total} / 189.0 ball`);
    }

    function renderContestTeams() {
      const grid = document.getElementById("contestTeamsGrid");
      [1, 2].forEach(teamNo => {
        let card = document.getElementById(`teamCard-${teamNo}`);
        if (!card) {
          card = document.createElement("div");
          card.id = `teamCard-${teamNo}`;
          card.className = "p-4 rounded-2xl bg-purple-50/50 border border-purple-200 space-y-2";

          const titleEl = document.createElement("div");
          titleEl.className = "team-card-title text-xs sm:text-sm font-extrabold text-purple-950";
          titleEl.textContent = `${teamNo}-jamoa (5 nafar o'quvchi)`;
          card.appendChild(titleEl);

          const rowsWrap = document.createElement("div");
          rowsWrap.className = "team-members-wrap space-y-2";
          card.appendChild(rowsWrap);

          grid.appendChild(card);
        }

        const rowsWrap = card.querySelector(".team-members-wrap");
        state.teams[teamNo].forEach((m, idx) => {
          let row = document.getElementById(`team-${teamNo}-member-${idx}`);
          if (!row) {
            row = document.createElement("div");
            row.id = `team-${teamNo}-member-${idx}`;
            row.className = "grid grid-cols-3 gap-2";

            const inp = document.createElement("input");
            inp.type = "text";
            inp.className = "col-span-2 p-2 rounded-xl border border-purple-200 bg-white text-xs font-semibold";
            inp.oninput = e => {
              state.teams[teamNo][idx].name = e.target.value;
              savePlatformState();
            };

            const sel = document.createElement("select");
            sel.className = "p-2 rounded-xl border border-purple-200 bg-white text-xs font-semibold";
            ["7-sinf", "8-sinf", "9-sinf", "10-sinf", "11-sinf"].forEach(g => {
              sel.appendChild(new Option(g, g));
            });
            sel.onchange = e => {
              state.teams[teamNo][idx].grade = e.target.value;
              savePlatformState();
            };

            row.appendChild(inp);
            row.appendChild(sel);
            rowsWrap.appendChild(row);
          }

          const inpEl = row.querySelector("input");
          if (document.activeElement !== inpEl && inpEl.value !== m.name) {
            inpEl.value = m.name;
          }
          const selEl = row.querySelector("select");
          if (selEl.value !== m.grade) {
            selEl.value = m.grade;
          }
        });
      });

      refreshContestTotalsUI();
    }

    function randomizeContestTeamsWithAI() {
      const namesPool = [
        "Mirzayev Alisher", "Sultonova Kamola", "Ergashev Sherzod", "Xolmatova Shahzoda", "Rahmonov Bobur",
        "Tursunova Malika", "Ismoilov Otabek", "Nurmurodova Durdona", "Qobilov Sanjar", "Yusupova Gulnoza"
      ];
      const gradesPool = ["8-sinf", "9-sinf", "10-sinf", "11-sinf"];
      const shuf = shuffleCopy(namesPool);
      state.teams[1] = shuf.slice(0, 5).map((n, i) => ({ name: n, grade: gradesPool[(i + 1) % gradesPool.length] }));
      state.teams[2] = shuf.slice(5, 10).map((n, i) => ({ name: n, grade: gradesPool[(i + 2) % gradesPool.length] }));
      savePlatformState();
      renderContestTeams();
      showToast("AI tomonidan 1- va 2-jamoalar tasodifiy shakllantirildi!");
    }

    function confirmContestTeams() {
      document.getElementById("startContestExamBtn").classList.remove("hidden");
      showToast("Jamoalar tasdiqlandi! Testni boshlash mumkin.");
    }

    async function startContestEnglishExam() {
      await syncGlobalUsedSignaturesFromServer();
      const teamNo = Number(document.getElementById("contestActiveTeamSelect").value);
      const raw = generateTestSuiteForRole("Ingliz tili", false);
      const perQ = +(50 / 30).toFixed(2);
      state.contestQuestions = raw.map((q, idx) => ({
        ...q,
        number: idx + 1,
        points: perQ,
        tag: `[Xorijiy til tanlovi · ${teamNo}-jamoa]`
      }));
      state.contestAnswers = {};
      state.contestSubmitted = false;

      document.getElementById("contestExamTitle").textContent = `${teamNo}-jamoa · 30 savollik Ingliz tili testi (50.0 ball)`;
      document.getElementById("contestFinalSubmitBar").classList.add("hidden");
      document.getElementById("contestExamPanel").classList.remove("hidden");
      renderQuestionCards("contestQuestionsContainer", state.contestQuestions, {}, false, "contest");
      updateContestCounter();
    }

    function submitContestEnglishExam() {
      const totalQ = state.contestQuestions.length || 30;
      if (Object.keys(state.contestAnswers).length < totalQ) {
        showToast(`Iltimos, avval barcha ${totalQ} ta savolga javob bering!`);
        return;
      }

      const teamNo = Number(document.getElementById("contestActiveTeamSelect").value);
      let rawScore = 0;
      let correctCnt = 0;
      state.contestQuestions.forEach((q, idx) => {
        if (state.contestAnswers[idx] === q.correctIndex) {
          rawScore += q.points;
          correctCnt++;
        }
      });
      const capped = Math.min(50.0, +rawScore.toFixed(1));
      state.teamScores[teamNo] = capped;
      state.contestSubmitted = true;

      appendResultRecord({
        schoolId: state.schoolId,
        system: getSchoolSystemLabel(state.schoolId),
        role: `Xorijiy til (${teamNo}-jamoa)`,
        category: "Jamoaviy tanlov",
        name: `${teamNo}-jamoa (${state.schoolId}-maktab)`,
        subject: "Ingliz tili (Xorijiy til tanlovi)",
        score: capped,
        maxScore: 50,
        correct: correctCnt,
        totalQ: totalQ,
        pct: computeSafePercent(capped, 50),
        stage1: `${correctCnt}/${totalQ}`,
        stage2: "—",
        gaps: capped < 30 ? "Grammatika va lug'at boyligini oshirish zarur" : "Yaxshi jamoaviy natija",
        date: new Date().toLocaleDateString("uz-UZ")
      });

      renderQuestionCards("contestQuestionsContainer", state.contestQuestions, state.contestAnswers, true, "contest");
      document.getElementById("contestFinalSubmitBar").classList.add("hidden");
      savePlatformState();
      refreshContestTotalsUI();
      showToast(`${teamNo}-jamoa test natijasi: ${capped} / 50.0 ball`);
    }

    function refreshContestTotalsUI() {
      const t1 = state.teamScores[1];
      const t2 = state.teamScores[2];
      document.getElementById("team1ResultVal").textContent = `${t1 !== null ? t1 : 0.0} / 50.0`;
      document.getElementById("team1ResultNote").textContent = t1 !== null ? "Test yakunlangan" : "Kutilmoqda";
      document.getElementById("team2ResultVal").textContent = `${t2 !== null ? t2 : 0.0} / 50.0`;
      document.getElementById("team2ResultNote").textContent = t2 !== null ? "Test yakunlangan" : "Kutilmoqda";

      const bestTeamTest = Math.max(t1 || 0, t2 || 0);
      const schoolIndicator = 50.0;
      const total100 = Math.min(100.0, +(bestTeamTest + schoolIndicator).toFixed(1));
      document.getElementById("contestTotal100Val").textContent = `${total100} / 100.0`;
    }

    const LAB_BANK = {
      vocab: [
        { word: "Perseverance", hint: "Qiyinchilikka qaramay maqsad sari intilish (matonat)", ans: "matonat" },
        { word: "Breakthrough", hint: "Fan yoki texnikada katta yangilik / yutuq", ans: "yutuq" },
        { word: "Reliable", hint: "Ishonchli, so'zida turadigan", ans: "ishonchli" },
        { word: "Achievement", hint: "Mehnat yoki o'qishdagi muhim muvaffaqiyat", ans: "muvaffaqiyat" }
      ],
      dialogue: [
        {
          partner: "How have you prepared for the Karmana English Olympiad?",
          good: "I've been practicing reading and speaking every evening.",
          bad: "I am practicing yesterday evening for two hours.",
          goodNote: "Ajoyib javob! Present Perfect Continuous tajribani tabiiy ifodalaydi. (+15 XP)",
          badNote: "Present Perfect Continuous: I have been practicing... shaklida ishlatiladi."
        },
        {
          partner: "What is your main goal for this school term?",
          good: "My goal is to improve my academic vocabulary and pass the mock exam.",
          bad: "My goal is pass mock exam tomorrow always.",
          goodNote: "To'g'ri va tabiiy akademik inglizcha gap! (+15 XP)",
          badNote: "To + verb (to improve, to pass) tuzilmasiga e'tibor bering."
        }
      ],
      grammar: [
        {
          prompt: "So'zlarni to'g'ri tartibda joylashtiring (Present Perfect):",
          chunks: ["finished", "has", "Sardor", "project", "his"],
          correctSentence: "Sardor has finished his project"
        },
        {
          prompt: "So'zlarni to'g'ri tartibda joylashtiring (First Conditional):",
          chunks: ["study", "will", "you", "pass", "if", "hard"],
          correctSentence: "If you study hard you will pass"
        }
      ],
      fun: [
        {
          q: "\"Knowledge\" so'zining to'g'ri sinonimi qaysi?",
          options: ["Wisdom / Learning", "Weather / River", "Kitchen / Garden"],
          correctIndex: 0
        },
        {
          q: "\"Fast\" so'zining antonimi (teskari ma'nosi) qaysi?",
          options: ["Quick", "Slow", "Bright"],
          correctIndex: 1
        },
        {
          q: "\"I am very ___ to meet you\" — bo'sh joyga qaysi so'z mos keladi?",
          options: ["table", "pencil", "pleased"],
          correctIndex: 2
        },
        {
          q: "\"Begin\" fe'lining sinonimi qaysi?",
          options: ["Start", "Finish", "Close"],
          correctIndex: 0
        },
        {
          q: "Qaysi so'z \"kutubxona\" ma'nosini bildiradi?",
          options: ["Bookstore", "Library", "Laboratory"],
          correctIndex: 1
        }
      ]
    };

    let labState = {
      vocabIdx: 0,
      dialogueIdx: 0,
      grammarIdx: 0,
      grammarPicked: [],
      funIdx: 0,
      funScore: 0,
      funCorrectCount: 0,
      funAnswered: false,
      funPickedIdx: null,
      funFinished: false
    };

    function setLabTab(tabName) {
      state.labTab = tabName;
      ["vocab", "dialogue", "grammar", "fun"].forEach(t => {
        const btn = document.getElementById(`labTab-${t}`);
        btn.className =
          t === tabName
            ? "min-h-[42px] px-4 py-2 rounded-2xl text-xs sm:text-sm font-bold bg-purple-700 text-white shadow-sm cursor-pointer"
            : "min-h-[42px] px-4 py-2 rounded-2xl text-xs sm:text-sm font-bold bg-purple-50 text-purple-900 border border-purple-200 cursor-pointer";
      });
      savePlatformState();
      renderLanguageLab();
    }

    function renderLanguageLab() {
      const box = document.getElementById("langLabWorkspace");
      const tab = state.labTab;

      if (tab === "vocab") {
        const item = LAB_BANK.vocab[labState.vocabIdx % LAB_BANK.vocab.length];
        box.innerHTML = `
          <div class="flex items-center justify-between gap-2">
            <span class="text-xs font-extrabold text-purple-800 uppercase">Lug'at sprinti #${(labState.vocabIdx % LAB_BANK.vocab.length) + 1}</span>
            <button type="button" onclick="labState.vocabIdx++; renderLanguageLab();" class="px-3.5 py-1.5 rounded-xl bg-white border border-purple-200 text-xs font-bold text-purple-900 cursor-pointer">
              Keyingi so'z →
            </button>
          </div>
          <div class="text-2xl font-black text-purple-950">${item.word}</div>
          <p class="text-xs sm:text-sm text-slate-600">Izoh: ${item.hint}</p>
          <div class="flex flex-wrap gap-2">
            <input id="vocabGuessInput" type="text" placeholder="O'zbekcha tarjimasini yozing..." class="flex-1 min-w-[200px] p-3 rounded-2xl border border-purple-300 bg-white text-xs sm:text-sm font-semibold" />
            <button type="button" onclick="checkVocabGuess('${item.ans}')" class="min-h-[44px] px-5 py-2 rounded-2xl bg-purple-700 hover:bg-purple-800 text-white text-xs sm:text-sm font-extrabold cursor-pointer">
              Tekshirish
            </button>
          </div>
          <div id="vocabFeedback" class="text-xs sm:text-sm font-bold"></div>
        `;
      } else if (tab === "dialogue") {
        const d = LAB_BANK.dialogue[labState.dialogueIdx % LAB_BANK.dialogue.length];
        const choices = shuffleCopy([
          { txt: d.good, ok: true, note: d.goodNote },
          { txt: d.bad, ok: false, note: d.badNote }
        ]);
        box.innerHTML = `
          <div class="flex items-center justify-between gap-2">
            <span class="text-xs font-extrabold text-purple-800 uppercase">Suhbatdosh savoli</span>
            <button type="button" onclick="labState.dialogueIdx++; renderLanguageLab();" class="px-3.5 py-1.5 rounded-xl bg-white border border-purple-200 text-xs font-bold text-purple-900 cursor-pointer">
              Yangi dialog →
            </button>
          </div>
          <p class="text-sm sm:text-base font-bold text-slate-900">"${d.partner}"</p>
          <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
            ${choices
              .map(
                c => `
              <button type="button" onclick="checkDialogueChoice(${c.ok}, '${c.note.replace(/'/g, "\\'")}')" class="min-h-[48px] text-left p-3.5 rounded-2xl bg-white hover:bg-purple-100 border border-purple-200 text-xs sm:text-sm font-semibold text-slate-800 cursor-pointer">
                ${c.txt}
              </button>
            `
              )
              .join("")}
          </div>
          <div id="dialogueFeedback" class="text-xs sm:text-sm font-bold"></div>
        `;
      } else if (tab === "grammar") {
        const g = LAB_BANK.grammar[labState.grammarIdx % LAB_BANK.grammar.length];
        box.innerHTML = `
          <div class="flex items-center justify-between gap-2">
            <span class="text-xs font-extrabold text-purple-800 uppercase">Grammatika konstruktori</span>
            <button type="button" onclick="labState.grammarIdx++; labState.grammarPicked=[]; renderLanguageLab();" class="px-3.5 py-1.5 rounded-xl bg-white border border-purple-200 text-xs font-bold text-purple-900 cursor-pointer">
              Keyingi gap →
            </button>
          </div>
          <p class="text-xs sm:text-sm font-bold text-slate-800">${g.prompt}</p>
          <div class="min-h-[48px] p-3.5 rounded-2xl bg-white border border-purple-300 font-bold text-purple-950 text-xs sm:text-sm">
            ${labState.grammarPicked.join(" ") || "Quyidagi so'z tugmalarini bosing..."}
          </div>
          <div class="flex flex-wrap gap-2">
            ${g.chunks
              .map(
                ch => `
              <button type="button" onclick="pickGrammarChunk('${ch}')" class="min-h-[40px] px-3.5 py-2 rounded-2xl bg-white hover:bg-purple-100 border border-purple-200 text-xs sm:text-sm font-bold text-purple-950 cursor-pointer">
                ${ch}
              </button>
            `
              )
              .join("")}
          </div>
          <div class="flex flex-wrap gap-2">
            <button type="button" onclick="checkGrammarSentence('${g.correctSentence}')" class="min-h-[44px] px-5 py-2 rounded-2xl bg-purple-700 hover:bg-purple-800 text-white text-xs sm:text-sm font-extrabold cursor-pointer">
              Gapni tekshirish
            </button>
            <button type="button" onclick="labState.grammarPicked=[]; renderLanguageLab();" class="min-h-[44px] px-4 py-2 rounded-2xl bg-slate-100 text-slate-800 text-xs sm:text-sm font-bold cursor-pointer">
              Tozalash
            </button>
          </div>
          <div id="grammarFeedback" class="text-xs sm:text-sm font-bold"></div>
        `;
      } else {
        const funList = LAB_BANK.fun;
        if (labState.funFinished) {
          box.innerHTML = `
            <div class="p-5 rounded-2xl bg-white border-2 border-purple-400 text-center space-y-3">
              <div class="text-xs font-extrabold text-purple-700 uppercase">Mini-o'yin yakunlandi</div>
              <div class="text-2xl font-black text-purple-950">${labState.funScore} ball</div>
              <div class="text-sm font-bold text-slate-700">To'g'ri javoblar: ${labState.funCorrectCount} / ${funList.length}</div>
              <button type="button" onclick="restartFunMini()" class="min-h-[44px] px-5 py-2 rounded-2xl bg-purple-700 hover:bg-purple-800 text-white text-xs sm:text-sm font-extrabold cursor-pointer">
                Qayta o'ynash
              </button>
            </div>
          `;
          return;
        }

        const item = funList[labState.funIdx];
        const isLast = labState.funIdx === funList.length - 1;

        box.innerHTML = `
          <div class="flex items-center justify-between gap-2">
            <span class="text-xs font-extrabold text-purple-800 uppercase">
              Savol ${labState.funIdx + 1} / ${funList.length} · Ball: ${labState.funScore}
            </span>
            <button type="button" onclick="restartFunMini()" class="px-3.5 py-1.5 rounded-xl bg-white border border-purple-200 text-xs font-bold text-purple-900 cursor-pointer">
              Qayta boshlash
            </button>
          </div>
          <p class="text-sm sm:text-base font-bold text-slate-900">${item.q}</p>
          <div class="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
            ${item.options
              .map((opt, idx) => {
                let cls = "bg-white hover:bg-purple-100 border-purple-200 text-slate-800";
                if (labState.funAnswered) {
                  if (idx === item.correctIndex) {
                    cls = "bg-emerald-100 border-emerald-500 text-emerald-950 font-extrabold";
                  } else if (idx === labState.funPickedIdx) {
                    cls = "bg-rose-100 border-rose-500 text-rose-950";
                  } else {
                    cls = "bg-slate-50 border-slate-200 text-slate-400";
                  }
                }
                return `
                  <button type="button"
                    ${labState.funAnswered ? "disabled" : `onclick="playFunMini(${idx})"`}
                    class="min-h-[46px] p-3 rounded-2xl border ${cls} font-bold text-xs sm:text-sm cursor-pointer disabled:cursor-default">
                    ${opt}
                  </button>
                `;
              })
              .join("")}
          </div>
          <div id="funFeedback" class="text-xs sm:text-sm font-bold ${
            labState.funAnswered
              ? labState.funPickedIdx === item.correctIndex
                ? "text-emerald-700"
                : "text-rose-700"
              : ""
          }">
            ${
              labState.funAnswered
                ? labState.funPickedIdx === item.correctIndex
                  ? "To'g'ri! +10 o'yin bali va +10 XP."
                  : `Noto'g'ri. To'g'ri javob: "${item.options[item.correctIndex]}".`
                : ""
            }
          </div>
          ${
            labState.funAnswered
              ? `<div class="flex flex-wrap items-center gap-2.5 pt-2">
                  ${
                    !isLast
                      ? `<button type="button" onclick="nextFunMiniQuestion()" class="min-h-[44px] px-5 py-2 rounded-2xl bg-purple-700 hover:bg-purple-800 text-white text-xs sm:text-sm font-extrabold cursor-pointer">
                          Keyingi savol →
                        </button>`
                      : ""
                  }
                  <button type="button" onclick="finishFunMini()" class="min-h-[44px] px-5 py-2 rounded-2xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs sm:text-sm font-extrabold cursor-pointer">
                    Yakunlash
                  </button>
                </div>`
              : ""
          }
        `;
      }
    }

    function checkVocabGuess(expected) {
      const val = (document.getElementById("vocabGuessInput").value || "").trim().toLowerCase();
      const fb = document.getElementById("vocabFeedback");
      if (val.includes(expected.toLowerCase())) {
        fb.className = "text-xs sm:text-sm font-bold text-emerald-700";
        fb.textContent = `To'g'ri! "${expected}" — +10 XP qo'shildi.`;
        state.xp += 10;
        updateZuhraHeader();
        savePlatformState();
      } else {
        fb.className = "text-xs sm:text-sm font-bold text-rose-700";
        fb.textContent = `Qayta urinib ko'ring. To'g'ri ma'no: "${expected}".`;
      }
    }

    function checkDialogueChoice(ok, note) {
      const fb = document.getElementById("dialogueFeedback");
      fb.className = ok ? "text-xs sm:text-sm font-bold text-emerald-700" : "text-xs sm:text-sm font-bold text-amber-800";
      fb.textContent = note;
      if (ok) {
        state.xp += 15;
        updateZuhraHeader();
        savePlatformState();
      }
    }

    function pickGrammarChunk(ch) {
      labState.grammarPicked.push(ch);
      renderLanguageLab();
    }

    function checkGrammarSentence(target) {
      const built = labState.grammarPicked.join(" ");
      const fb = document.getElementById("grammarFeedback");
      if (built === target) {
        fb.className = "text-xs sm:text-sm font-bold text-emerald-700";
        fb.textContent = `Ajoyib! To'g'ri gap: "${target}". (+15 XP)`;
        state.xp += 15;
        updateZuhraHeader();
        savePlatformState();
      } else {
        fb.className = "text-xs sm:text-sm font-bold text-rose-700";
        fb.textContent = `Hozircha: "${built}". To'g'ri tartib: "${target}".`;
      }
    }

    function playFunMini(pickedIdx) {
      if (labState.funAnswered || labState.funFinished) return;
      const item = LAB_BANK.fun[labState.funIdx];
      labState.funAnswered = true;
      labState.funPickedIdx = pickedIdx;

      if (pickedIdx === item.correctIndex) {
        labState.funScore += 10;
        labState.funCorrectCount += 1;
        state.xp += 10;
        updateZuhraHeader();
        savePlatformState();
      }
      renderLanguageLab();
    }

    function nextFunMiniQuestion() {
      if (labState.funIdx < LAB_BANK.fun.length - 1) {
        labState.funIdx += 1;
        labState.funAnswered = false;
        labState.funPickedIdx = null;
        renderLanguageLab();
      }
    }

    function finishFunMini() {
      labState.funFinished = true;
      renderLanguageLab();
      showToast(`Mini-o'yin yakunlandi: ${labState.funScore} ball`);
    }

    function restartFunMini() {
      labState.funIdx = 0;
      labState.funScore = 0;
      labState.funCorrectCount = 0;
      labState.funAnswered = false;
      labState.funPickedIdx = null;
      labState.funFinished = false;
      renderLanguageLab();
    }

    function getStoredResults() {
      try {
        return JSON.parse(localStorage.getItem(STORAGE_KEYS.RESULTS) || "[]");
      } catch (err) {
        return [];
      }
    }

    function appendResultRecord(rec) {
      const list = getStoredResults();
      list.unshift(rec);
      localStorage.setItem(STORAGE_KEYS.RESULTS, JSON.stringify(list.slice(0, 300)));

      // Natijani serverga (bot bazasiga) yuborish
      const payload = Object.assign({ userId: getClientUserId() }, rec);
      fetch("/api/results", {
        method: "POST",
        headers: getAuthHeaders(),
        body: JSON.stringify(payload)
      }).catch(() => {});
    }

    function openAdminModal() {
      if (!isMainHomeActive()) {
        showToast("Admin oynasi faqat Bosh sahifada ochiladi.");
        return;
      }
      document.getElementById("adminModalOverlay").classList.remove("hidden");
      document.getElementById("adminAuthBox").classList.remove("hidden");
      document.getElementById("adminExportBox").classList.add("hidden");
      document.getElementById("adminPinField").value = "";
      document.getElementById("adminPinField").focus();
    }

    function closeAdminModal() {
      document.getElementById("adminModalOverlay").classList.add("hidden");
    }

    async function unlockAdminPanel() {
      const pin = document.getElementById("adminPinField").value.trim();
      if (!pin) {
        showToast("Iltimos, PIN kodni kiriting!");
        return;
      }

      const list = getStoredResults();
      let botUsersCount = 0;
      let serverResultsCount = list.length;
      let leaderCount = list.filter(r => r.role === "Maktab rahbari").length;

      try {
        const res = await fetch("/api/admin/stats", {
          method: "POST",
          headers: getAuthHeaders({ "X-Admin-Pin": pin }),
          body: JSON.stringify({})
        });
        if (res.status === 403) {
          showToast("PIN kod noto'g'ri!");
          return;
        }
        if (res.status === 429) {
          showToast("Juda ko'p urinish. Bir oz kutib qayta urinib ko'ring.");
          return;
        }
        if (!res.ok) {
          showToast("Server bilan bog'lanishda xatolik!");
          return;
        }
        const data = await res.json();
        botUsersCount = data.bot_users_count || 0;
        serverResultsCount = data.results_count || 0;
        leaderCount = data.leader_results_count || 0;
        __adminSessionPin = pin;
      } catch (err) {
        showToast("Server bilan bog'lanishda xatolik!");
        return;
      }

      document.getElementById("adminBotUsersCount").textContent = botUsersCount;
      document.getElementById("adminTotalResults").textContent = serverResultsCount;
      document.getElementById("adminLeadersCount").textContent = leaderCount;
      document.getElementById("adminSeenQuestionsCount").textContent = getSeenSignaturesSet().size;
      document.getElementById("adminAuthBox").classList.add("hidden");
      document.getElementById("adminExportBox").classList.remove("hidden");
    }

    function clearSeenQuestionSignatures() {
      localStorage.removeItem(STORAGE_KEYS.SEEN_SIGS);
      document.getElementById("adminSeenQuestionsCount").textContent = "0";
      showToast("Anti-takrorlanish tarixi tozalandi!");
    }

    async function downloadResultsFile(ext) {
      const pin = __adminSessionPin || document.getElementById("adminPinField").value.trim();
      if (!pin) {
        showToast("Avval PIN kod bilan kiring!");
        return;
      }
      const reqType = ext === "csv" ? "csv" : "xls";
      try {
        showToast("Hisobot tayyorlanmoqda...");
        const res = await fetch(`/api/admin/export?type=${encodeURIComponent(reqType)}`, {
          method: "POST",
          headers: getAuthHeaders({ "X-Admin-Pin": pin }),
          body: JSON.stringify({ type: reqType })
        });
        if (!res.ok) {
          showToast(res.status === 403 ? "PIN kod noto'g'ri!" : "Yuklab olishda xatolik!");
          return;
        }
        const blob = await res.blob();
        const disp = res.headers.get("Content-Disposition") || "";
        const m = disp.match(/filename="([^"]+)"/);
        const fname = m ? m[1] : `karmana_admin_hisobot.${reqType}`;
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = fname;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 5000);
        showToast(`${fname} yuklab olindi!`);
      } catch (err) {
        showToast("Yuklab olishda tarmoq xatoligi!");
      }
    }

    
    // === 5-LANGUAGE I18N ENGINE (uz / en / de / fr / ru) ===
    const SUPPORTED_WEB_LANGS = ["uz", "en", "de", "fr", "ru", "tr"];
    window.__platformLang = "uz";
    const __origTextNodes = new WeakMap();
    const __origPlaceholders = new WeakMap();

    const I18N_WEB = {
      uz: {
        title: "Karmana Tumani Ta'lim Sifati Platformasi — 2026",
        headerTitle: "Karmana Tumani Ta'lim Sifati Platformasi",
        headerSub: "33 maktab · Finlyandiya metodikasi · 2026 BBA/DTM va Attestatsiya tizimi",
        adminBtn: "Admin",
        tipBtn: "Yangi maslahat (+10 XP)",
        zuhraTitle: "Zuhra AI · Finlyandiya Pedagogik Mentori",
        zuhraTip: "Finlyandiya tajribasida baholash jazolash emas, balki o'quvchi tafakkurini rivojlantirish vositasidir. Har bir diagramma savol shartidagi sonlar asosida chiziladi.",
        card1Badge: "KO'K · 100.0 BALL · VILOYAT & MAKTAB",
        card1Title: "Maktablar reytingi va statistika",
        card1Desc: "26 ta yangi baholash maktabining 1-chorak CHSB, fanlar kesimidagi reytingi, Yashil/Sariq/Qizil tasnifi va Navoiy viloyati solishtirma jadvali.",
        card1Cta: "Reytingni ochish →",
        card2Badge: "SARIQ · 189.0 BALL · 90 SAVOL",
        card2Title: "Abituriyent Kartasi",
        card2Desc: "3 ta majburiy fan (33.0 ball) va 2 ta Tanlov fan (93.0 + 63.0 = 156.0 ball) bo'yicha 90 savollik sinov hamda AI OTM tahlili.",
        card2Cta: "Sinovni boshlash →",
        card3Badge: "BINAFSHA · 100.0 BALL · JAMOAVIY",
        card3Title: "Xorijiy Til Tanlovi va Laboratoriya",
        card3Desc: "5 a'zolik 1- va 2-jamoalar bellashuvi, 30 savollik ingliz tili testi hamda interaktiv lug'at va grammatika laboratoriyasi.",
        card3Cta: "Tanlovni ochish →",
        diffMap: { "Oddiy": "Oddiy", "O'rta": "O'rta", "Murakkab": "Murakkab" }
      },
      en: {
        title: "Karmana District Education Quality Platform — 2026",
        headerTitle: "Karmana District Education Quality Platform",
        headerSub: "33 schools · Finnish methodology · 2026 BBA/DTM & Attestation system",
        adminBtn: "Admin",
        tipBtn: "New tip (+10 XP)",
        zuhraTitle: "Zuhra AI · Finnish Pedagogical Mentor",
        zuhraTip: "In the Finnish approach, assessment is not punishment — it develops student thinking. Every diagram is generated directly from the numbers in the problem.",
        card1Badge: "BLUE · 100.0 PTS · REGION & SCHOOL",
        card1Title: "School Rankings & Statistics",
        card1Desc: "Quarter 1 CHSB ratings for 26 schools, subject breakdowns, Green/Yellow/Red tiers, and Navoi region comparison table.",
        card1Cta: "Open rankings →",
        card2Badge: "YELLOW · 189.0 PTS · 90 QUESTIONS",
        card2Title: "Applicant Card (DTM/BBA)",
        card2Desc: "90-question exam across 3 mandatory subjects (33.0 pts) and 2 elective subjects (93.0 + 63.0 = 156.0 pts) with AI university admission analysis.",
        card2Cta: "Start test →",
        card3Badge: "PURPLE · 100.0 PTS · TEAM CHALLENGE",
        card3Title: "Foreign Language Challenge & Lab",
        card3Desc: "Competition between two 5-member teams, 30-question English test, plus interactive vocabulary and grammar lab.",
        card3Cta: "Open challenge →",
        diffMap: { "Oddiy": "Easy", "O'rta": "Medium", "Murakkab": "Hard" }
      },
      de: {
        title: "Bildungsqualitätsplattform Bezirk Karmana — 2026",
        headerTitle: "Bildungsqualitätsplattform Bezirk Karmana",
        headerSub: "33 Schulen · Finnische Methodik · 2026 BBA/DTM & Attestation",
        adminBtn: "Admin",
        tipBtn: "Neuer Tipp (+10 XP)",
        zuhraTitle: "Zuhra AI · Finnische Pädagogik-Mentorin",
        zuhraTip: "Im finnischen Ansatz ist Bewertung keine Strafe, sondern fördert das Denken der Schüler. Jedes Diagramm wird aus den Zahlen der Aufgabe erzeugt.",
        card1Badge: "BLAU · 100.0 PKT · REGION & SCHULE",
        card1Title: "Schulranking & Statistiken",
        card1Desc: "Q1-CHSB-Bewertungen von 26 Schulen, Fächerübersichten, Grün/Gelb/Rot-Klassen und Navoiy-Regionsvergleich.",
        card1Cta: "Ranking öffnen →",
        card2Badge: "GELB · 189.0 PKT · 90 FRAGEN",
        card2Title: "Bewerberkarte (DTM/BBA)",
        card2Desc: "90-Fragen-Test in 3 Pflichtfächern (33.0 Pkt) und 2 Wahlfächern (93.0 + 63.0 = 156.0 Pkt) mit KI-Hochschulanalyse.",
        card2Cta: "Test starten →",
        card3Badge: "LILA · 100.0 PKT · TEAMWETTBEWERB",
        card3Title: "Fremdsprachen-Wettbewerb & Labor",
        card3Desc: "Wettkampf zweier 5er-Teams, 30-Fragen-Englischtest sowie interaktives Wortschatz- und Grammatiklabor.",
        card3Cta: "Wettbewerb öffnen →",
        diffMap: { "Oddiy": "Leicht", "O'rta": "Mittel", "Murakkab": "Schwer" }
      },
      fr: {
        title: "Plateforme Qualité Éducative District de Karmana — 2026",
        headerTitle: "Plateforme Qualité Éducative de Karmana",
        headerSub: "33 écoles · Méthode finlandaise · Système BBA/DTM & Attestation 2026",
        adminBtn: "Admin",
        tipBtn: "Nouveau conseil (+10 XP)",
        zuhraTitle: "Zuhra AI · Mentore Pédagogique Finlandaise",
        zuhraTip: "Dans l'approche finlandaise, l'évaluation n'est pas une punition, mais un outil pour développer la réflexion des élèves.",
        card1Badge: "BLEU · 100.0 PTS · RÉGION & ÉCOLE",
        card1Title: "Classement des écoles et statistiques",
        card1Desc: "Résultats CHSB du 1er trimestre pour 26 écoles, répartition par matière, niveaux Vert/Jaune/Rouge et comparaison régionale.",
        card1Cta: "Ouvrir le classement →",
        card2Badge: "JAUNE · 189.0 PTS · 90 QUESTIONS",
        card2Title: "Fiche Candidat (DTM/BBA)",
        card2Desc: "Examen de 90 questions sur 3 matières obligatoires (33.0 pts) et 2 matières au choix (93.0 + 63.0 = 156.0 pts) avec analyse IA d'admission.",
        card2Cta: "Commencer le test →",
        card3Badge: "VIOLET · 100.0 PTS · EN ÉQUIPE",
        card3Title: "Concours de langues étrangères et Labo",
        card3Desc: "Compétition entre deux équipes de 5 membres, test d'anglais de 30 questions et laboratoire interactif de vocabulaire.",
        card3Cta: "Ouvrir le concours →",
        diffMap: { "Oddiy": "Facile", "O'rta": "Moyen", "Murakkab": "Difficile" }
      },
      ru: {
        title: "Платформа качества образования Карманинского района — 2026",
        headerTitle: "Платформа качества образования Карманинского района",
        headerSub: "33 школы · Финская методика · Система BBA/DTM и Аттестации 2026",
        adminBtn: "Админ",
        tipBtn: "Новый совет (+10 XP)",
        zuhraTitle: "Zuhra AI · Финский педагогический ментор",
        zuhraTip: "В финской модели оценивание — это не наказание, а инструмент развития мышления ученика. Каждая диаграмма строится по данным задачи.",
        card1Badge: "СИНИЙ · 100.0 БАЛЛОВ · ОБЛАСТЬ И ШКОЛА",
        card1Title: "Рейтинг школ и статистика",
        card1Desc: "Рейтинг 26 школ за 1-ю четверть CHSB, разрез по предметам, зоны Зелёная/Жёлтая/Красная и сравнение по Навоийской области.",
        card1Cta: "Открыть рейтинг →",
        card2Badge: "ЖЁЛТЫЙ · 189.0 БАЛЛОВ · 90 ВОПРОСОВ",
        card2Title: "Карта абитуриента (DTM/BBA)",
        card2Desc: "Тест из 90 вопросов по 3 обязательным (33.0 балла) и 2 предметам по выбору (93.0 + 63.0 = 156.0 балла) с ИИ-анализом вузов.",
        card2Cta: "Начать тест →",
        card3Badge: "ФИОЛЕТОВЫЙ · 100.0 БАЛЛОВ · КОМАНДЫ",
        card3Title: "Конкурс иностранных языков и Лаборатория",
        card3Desc: "Соревнование двух команд по 5 человек, тест по английскому на 30 вопросов и интерактивная лаборатория лексики и грамматики.",
        card3Cta: "Открыть конкурс →",
        diffMap: { "Oddiy": "Лёгкий", "O'rta": "Средний", "Murakkab": "Сложный" }
      },
      tr: {
        title: "Karmana İlçesi Eğitim Kalitesi Platformu — 2026",
        headerTitle: "Karmana İlçesi Eğitim Kalitesi Platformu",
        headerSub: "33 okul · Finlandiya metodolojisi · 2026 BBA/DTM ve Değerlendirme sistemi",
        adminBtn: "Yönetici",
        tipBtn: "Yeni ipucu (+10 XP)",
        zuhraTitle: "Zuhra AI · Finlandiya Pedagojik Mentoru",
        zuhraTip: "Finlandiya yaklaşımında değerlendirme ceza değildir; öğrencinin düşünme becerisini geliştirir. Her grafik sorudaki sayılardan otomatik çizilir.",
        card1Badge: "MAVİ · 100.0 PUAN · BÖLGE & OKUL",
        card1Title: "Okul Sıralamaları ve İstatistikler",
        card1Desc: "26 okulun 1. çeyrek CHSB sonuçları, ders bazında sıralama, Yeşil/Sarı/Kırmızı seviyeler ve Navoiy bölgesi karşılaştırma tablosu.",
        card1Cta: "Sıralamayı aç →",
        card2Badge: "SARI · 189.0 PUAN · 90 SORU",
        card2Title: "Aday Kartı (DTM/BBA)",
        card2Desc: "3 zorunlu ders (33.0 puan) ve 2 seçmeli ders (93.0 + 63.0 = 156.0 puan) olmak üzere 90 soruluk sınav ve YZ üniversite analizi.",
        card2Cta: "Sınava başla →",
        card3Badge: "MOR · 100.0 PUAN · TAKIM",
        card3Title: "Yabancı Dil Yarışması ve Laboratuvar",
        card3Desc: "5'er kişilik 2 takım arasında yarışma, 30 soruluk İngilizce testi ve etkileşimli kelime/dilbilgisi laboratuvarı.",
        card3Cta: "Yarışmayı aç →",
        diffMap: { "Oddiy": "Kolay", "O'rta": "Orta", "Murakkab": "Zor" }
      }
    };

    const SUBJECT_I18N = {
      "Matematika": { en: "Mathematics", de: "Mathematik", fr: "Mathématiques", ru: "Математика", tr: "Matematik" },
      "Ona tili va adabiyot": { en: "Mother Tongue & Literature", de: "Muttersprache & Literatur", fr: "Langue maternelle & Littérature", ru: "Родной язык и литература", tr: "Ana Dil ve Edebiyat" },
      "Tarix": { en: "History", de: "Geschichte", fr: "Histoire", ru: "История", tr: "Tarih" },
      "Fizika": { en: "Physics", de: "Physik", fr: "Physique", ru: "Физика", tr: "Fizik" },
      "Kimyo": { en: "Chemistry", de: "Chemie", fr: "Chimie", ru: "Химия", tr: "Kimya" },
      "Biologiya": { en: "Biology", de: "Biologie", fr: "Biologie", ru: "Биология", tr: "Biyoloji" },
      "Ingliz tili": { en: "English", de: "Englisch", fr: "Anglais", ru: "Английский язык", tr: "İngilizce" },
      "Geografiya": { en: "Geography", de: "Geografie", fr: "Géographie", ru: "География", tr: "Coğrafya" },
      "Informatika": { en: "Computer Science", de: "Informatik", fr: "Informatique", ru: "Информатика", tr: "Bilişim" },
      "Rus tili": { en: "Russian", de: "Russisch", fr: "Russe", ru: "Русский язык", tr: "Rusça" },
      "Huquq": { en: "Law", de: "Recht", fr: "Droit", ru: "Право", tr: "Hukuk" },
      "Musiqa madaniyati": { en: "Music", de: "Musik", fr: "Musique", ru: "Музыка", tr: "Müzik" },
      "Jismoniy tarbiya": { en: "Physical Education", de: "Sport", fr: "Éducation physique", ru: "Физкультура", tr: "Beden Eğitimi" }
    };

    // UI text-node dictionary for buttons, headings, tabs, badges, labels
    const UI_EXACT_I18N = [
      ["Har bir maktab, rol va foydalanuvchi uchun alohida ma'lumotlar saqlanadi.", {
        en: "Separate data is saved for each school, role, and user.",
        de: "Für jede Schule, Rolle und jeden Nutzer werden getrennte Daten gespeichert.",
        fr: "Des données distinctes sont enregistrées pour chaque école, rôle et utilisateur.",
        ru: "Для каждой школы, роли и пользователя сохраняются отдельные данные.",
        tr: "Her okul, rol ve kullanıcı için ayrı veriler kaydedilir."
      }],
      ["Masalan: Azizbek Karimov", {
        en: "e.g., Azizbek Karimov",
        de: "z. B. Azizbek Karimov",
        fr: "ex. : Azizbek Karimov",
        ru: "Например: Азизбек Каримов",
        tr: "Örn: Azizbek Karimov"
      }],
      ["O'quvchi (BBA/DTM · 30 savol)", {
        en: "Student (BBA/DTM · 30 questions)",
        de: "Schüler (BBA/DTM · 30 Fragen)",
        fr: "Élève (BBA/DTM · 30 questions)",
        ru: "Ученик (BBA/DTM · 30 вопр.)",
        tr: "Öğrenci (BBA/DTM · 30 soru)"
      }],
      ["O'qituvchi (Attestatsiya · 40 savol)", {
        en: "Teacher (Attestation · 40 questions)",
        de: "Lehrkraft (Attestation · 40 Fragen)",
        fr: "Enseignant (Attestation · 40 questions)",
        ru: "Учитель (Аттестация · 40 вопр.)",
        tr: "Öğretmen (Değerlendirme · 40 soru)"
      }],
      ["Maktab rahbari (Boshqaruv & Ta'lim sifati · 40 savol × 2.5 ball = 100 ball)", {
        en: "School Leader (Management & Quality · 40 q × 2.5 pts = 100 pts)",
        de: "Schulleitung (Management & Qualität · 40 Fr. × 2,5 Pkt = 100 Pkt)",
        fr: "Direction d'école (Gestion & Qualité · 40 q × 2,5 pts = 100 pts)",
        ru: "Руководитель школы (Управление и качество · 40 вопр. × 2,5 б. = 100 б.)",
        tr: "Okul Müdürü (Yönetim ve Kalite · 40 soru × 2,5 p. = 100 p.)"
      }],
      ["30 savollik test sinovi (Maksimal: 50 ball)", {
        en: "30-question test (Max: 50 pts)",
        de: "30-Fragen-Test (Max: 50 Pkt)",
        fr: "Test de 30 questions (Max : 50 pts)",
        ru: "Тест из 30 вопросов (Макс.: 50 баллов)",
        tr: "30 soruluk test (Maks: 50 puan)"
      }],
      ["90 savollik Abituriyent sinovi (189.0 ball)", {
        en: "90-question Applicant Exam (189.0 pts)",
        de: "90-Fragen-Bewerberprüfung (189.0 Pkt)",
        fr: "Examen Candidat 90 questions (189.0 pts)",
        ru: "Экзамен абитуриента: 90 вопросов (189.0 балла)",
        tr: "90 soruluk Aday Sınavı (189.0 puan)"
      }],
      ["2-QADAM · Maktab va rol sozlamalari", {
        en: "STEP 2 · School & role settings",
        de: "SCHRITT 2 · Schul- & Rolleneinstellungen",
        fr: "ÉTAPE 2 · Paramètres école & rôle",
        ru: "ШАГ 2 · Настройки школы и роли",
        tr: "2. ADIM · Okul ve rol ayarları"
      }],
      ["Tuman yoki shaharni qidiring...", {
        en: "Search district or city...",
        de: "Bezirk oder Stadt suchen...",
        fr: "Rechercher un district ou une ville...",
        ru: "Поиск района или города...",
        tr: "İlçe veya şehir ara..."
      }],
      ["Adabiy imlo me'yoriga ko'ra qaysi variant to'g'ri yozilgan?", {
        en: "Which option is spelled correctly according to literary orthography?",
        de: "Welche Variante ist nach der literarischen Rechtschreibung richtig geschrieben?",
        fr: "Quelle option est correctement orthographiée selon la norme littéraire ?",
        ru: "Какой вариант написан правильно согласно литературной орфографии?",
        tr: "Edebi yazım kurallarına göre hangi seçenek doğru yazılmıştır?"
      }],
      ["1-CHORAK CHSB · 26 YANGI BAHOLASH MAKTABI · VILOYATDA 7-O'RIN (76,1%)", {
        en: "Q1 CHSB · 26 NEW ASSESSMENT SCHOOLS · 7TH IN REGION (76.1%)",
        de: "Q1 CHSB · 26 SCHULEN NEUE BEWERTUNG · 7. IN REGION (76,1%)",
        fr: "T1 CHSB · 26 ÉCOLES NOUVELLE ÉVAL. · 7E RÉGION (76,1%)",
        ru: "1-Я ЧЕТВ. CHSB · 26 ШКОЛ НОВОЙ ОЦЕНКИ · 7-Е МЕСТО В ОБЛ. (76,1%)",
        tr: "1. ÇEYREK CHSB · 26 YENİ DEĞERLENDİRME OKULU · BÖLGEDE 7. (%76,1)"
      }],
      ["Mezon: Yashil (≥ 80.0%) · Sariq (70.0% – 79.9%) · Qizil (< 70.0%) · Tuman o'rtachasi: 76,1% (Viloyatda 7-o'rin).", {
        en: "Criteria: Green (≥ 80.0%) · Yellow (70.0% – 79.9%) · Red (< 70.0%) · District average: 76.1% (7th in region).",
        de: "Kriterien: Grün (≥ 80,0%) · Gelb (70,0% – 79,9%) · Rot (< 70,0%) · Bezirksdurchschnitt: 76,1% (7. Platz).",
        fr: "Critères : Vert (≥ 80,0%) · Jaune (70,0% – 79,9%) · Rouge (< 70,0%) · Moyenne district : 76,1% (7e).",
        ru: "Критерии: Зелёная (≥ 80,0%) · Жёлтая (70,0% – 79,9%) · Красная (< 70,0%) · Среднее по району: 76,1% (7-е место).",
        tr: "Ölçütler: Yeşil (≥ %80,0) · Sarı (%70,0 – %79,9) · Kırmızı (< %70,0) · İlçe ortalaması: %76,1 (Bölgede 7.)."
      }],
      ["NAVOIY VILOYATI · TUMAN / SHAHARLAR KESIMIDA NATIJALAR (1-CHORAK)", {
        en: "NAVOI REGION · RESULTS BY DISTRICT / CITY (Q1)",
        de: "REGION NAVOIY · ERGEBNISSE NACH BEZIRK / STADT (Q1)",
        fr: "RÉGION DE NAVOÏ · RÉSULTATS PAR DISTRICT / VILLE (T1)",
        ru: "НАВОИЙСКАЯ ОБЛАСТЬ · РЕЗУЛЬТАТЫ ПО РАЙОНАМ И ГОРОДАМ (1-Я ЧЕТВ.)",
        tr: "NAVOİY BÖLGESİ · İLÇE / ŞEHİR BAZINDA SONUÇLAR (1. ÇEYREK)"
      }],
      ["Karmana vs Viloyat (1-chorak)", {
        en: "Karmana vs Region (Q1)",
        de: "Karmana vs. Region (Q1)",
        fr: "Karmana vs Région (T1)",
        ru: "Кармана vs Область (1-я четв.)",
        tr: "Karmana / Bölge (1. Çeyrek)"
      }],
      ["O'rni: 7 / 10 · Umumiy: 76.1%", {
        en: "Rank: 7 / 10 · Overall: 76.1%",
        de: "Rang: 7 / 10 · Gesamt: 76,1%",
        fr: "Rang : 7 / 10 · Global : 76,1%",
        ru: "Место: 7 / 10 · Общий: 76,1%",
        tr: "Sıra: 7 / 10 · Genel: %76,1"
      }],
      ["Viloyat o'rtachasi: 78.0% (-1.9% farq)", {
        en: "Region average: 78.0% (-1.9% diff)",
        de: "Regionsdurchschnitt: 78,0% (-1,9% Diff.)",
        fr: "Moyenne régionale : 78,0% (-1,9% d'écart)",
        ru: "Среднее по области: 78,0% (-1,9% разница)",
        tr: "Bölge ortalaması: %78,0 (-%1,9 fark)"
      }],
      ["SARIQ BO'LIM · 189.0 ball · 90 savol", {
        en: "YELLOW SECTION · 189.0 pts · 90 questions",
        de: "GELBER BEREICH · 189.0 Pkt · 90 Fragen",
        fr: "SECTION JAUNE · 189.0 pts · 90 questions",
        ru: "ЖЁЛТЫЙ РАЗДЕЛ · 189.0 балла · 90 вопросов",
        tr: "SARI BÖLÜM · 189.0 puan · 90 soru"
      }],
      ["O'zingiz 3 ta majburiy fan (har biri 10×1.1 = 11.0 ball, jami 33.0 ball) va 2 ta Tanlov fan (1-fan: 30×3.1 = 93.0 ball, 2-fan: 30×2.1 = 63.0 ball, jami 156.0 ball) hamda kirishni istagan OTM nomini tanlang.", {
        en: "Choose 3 mandatory subjects (10×1.1 = 11.0 pts each, 33.0 total), 2 elective subjects (1st: 30×3.1 = 93.0 pts, 2nd: 30×2.1 = 63.0 pts, 156.0 total), and your target university.",
        de: "Wählen Sie 3 Pflichtfächer (je 10×1,1 = 11,0 Pkt, gesamt 33,0), 2 Wahlfächer (1.: 93,0 Pkt, 2.: 63,0 Pkt, gesamt 156,0) und Ihre Wunschuniversität.",
        fr: "Choisissez 3 matières obligatoires (33,0 pts), 2 matières au choix (93,0 + 63,0 = 156,0 pts) et votre université cible.",
        ru: "Выберите 3 обязательных предмета (по 10×1,1 = 11,0 б., итого 33,0 б.), 2 предмета по выбору (1-й: 93,0 б., 2-й: 63,0 б., итого 156,0 б.) и желаемый вуз.",
        tr: "3 zorunlu ders (toplam 33,0 puan), 2 seçmeli ders (93,0 + 63,0 = 156,0 puan) ve hedef üniversitenizi seçin."
      }],
      ["3 ta Majburiy fan (har biri 10 savol × 1.1 ball = 11.0 ball)", {
        en: "3 Mandatory Subjects (10 questions × 1.1 pts = 11.0 pts each)",
        de: "3 Pflichtfächer (je 10 Fragen × 1,1 Pkt = 11,0 Pkt)",
        fr: "3 matières obligatoires (10 q × 1,1 pt = 11,0 pts chacune)",
        ru: "3 обязательных предмета (по 10 вопр. × 1,1 б. = 11,0 б.)",
        tr: "3 Zorunlu Ders (her biri 10 soru × 1,1 p. = 11,0 puan)"
      }],
      ["2 ta Tanlov fan (156.0 ball)", {
        en: "2 Elective Subjects (156.0 pts)",
        de: "2 Wahlfächer (156,0 Pkt)",
        fr: "2 matières au choix (156,0 pts)",
        ru: "2 предмета по выбору (156,0 балла)",
        tr: "2 Seçmeli Ders (156,0 puan)"
      }],
      ["3 ta majburiy fan, 2 ta farqli Tanlov fan va maqsad OTM ni kiriting.", {
        en: "Select 3 mandatory subjects, 2 different elective subjects, and enter your target university.",
        de: "Wählen Sie 3 Pflichtfächer, 2 verschiedene Wahlfächer und geben Sie Ihre Wunschuniversität ein.",
        fr: "Sélectionnez 3 matières obligatoires, 2 matières au choix différentes et saisissez votre université cible.",
        ru: "Выберите 3 обязательных предмета, 2 разных предмета по выбору и укажите целевой вуз.",
        tr: "3 zorunlu ders, 2 farklı seçmeli ders ve hedef üniversiteyi girin."
      }],
      ["Kutilmoqda", { en: "Pending", de: "Ausstehend", fr: "En attente", ru: "Ожидается", tr: "Bekleniyor" }],
      ["Yakuniy ko'rsatkich (100.0)", { en: "Final Score (100.0)", de: "Endergebnis (100.0)", fr: "Score final (100.0)", ru: "Итоговый показатель (100.0)", tr: "Sonuç Puanı (100.0)" }],
      ["50.0 jamoa testi + 50.0 maktab indikatori", { en: "50.0 team test + 50.0 school indicator", de: "50,0 Teamtest + 50,0 Schulindikator", fr: "50,0 test équipe + 50,0 indicateur école", ru: "50,0 тест команды + 50,0 индикатор школы", tr: "50,0 takım testi + 50,0 okul göstergesi" }],
      ["Lug'at sprinti, savol-javob, grammatika konstruktori va zerikishga qarshi tezkor o'yinlar.", {
        en: "Vocabulary sprint, Q&A, grammar builder, and fast interactive mini-games.",
        de: "Vokabel-Sprint, Frage-Antwort, Grammatik-Trainer und schnelle Mini-Spiele.",
        fr: "Sprint vocabulaire, Q&R, atelier de grammaire et mini-jeux rapides.",
        ru: "Словарь-спринт, вопрос-ответ, конструктор грамматики и быстрые мини-игры.",
        tr: "Kelime sprinti, soru-cevap, dilbilgisi yapıcı ve hızlı mini oyunlar."
      }],
      ["Abituriyent Kartasi · 189.0 ball (Sariq)", {
        en: "Applicant Card · 189.0 pts (Yellow)",
        de: "Bewerberkarte · 189,0 Pkt (Gelb)",
        fr: "Fiche Candidat · 189,0 pts (Jaune)",
        ru: "Карта абитуриента · 189,0 балла (Жёлтая)",
        tr: "Aday Kartı · 189,0 puan (Sarı)"
      }],
      ["Xorijiy Til Tanlovi · 100.0 ball (Binafsha)", {
        en: "Foreign Language Challenge · 100.0 pts (Purple)",
        de: "Fremdsprachen-Wettbewerb · 100,0 Pkt (Lila)",
        fr: "Concours de langues · 100,0 pts (Violet)",
        ru: "Конкурс иностранных языков · 100,0 балла (Фиолет.)",
        tr: "Yabancı Dil Yarışması · 100,0 puan (Mor)"
      }],
      ["33 Maktab & Viloyat Reytingi (Ko'k)", {
        en: "33 Schools & Regional Ranking (Blue)",
        de: "33 Schulen & Regionalranking (Blau)",
        fr: "33 écoles & Classement régional (Bleu)",
        ru: "Рейтинг 33 школ и области (Синий)",
        tr: "33 Okul ve Bölge Sıralaması (Mavi)"
      }],
      ["Maktab raqami yoki nomini qidiring...", {
        en: "Search school number or name...",
        de: "Schulnummer oder Name suchen...",
        fr: "Rechercher par numéro ou nom...",
        ru: "Поиск по номеру или названию школы...",
        tr: "Okul numarası veya adı ara..."
      }],
      ["Tuman yoki shaharni qidiring...", {
        en: "Search district or city...",
        de: "Bezirk oder Stadt suchen...",
        fr: "Rechercher un district ou une ville...",
        ru: "Поиск района или города...",
        tr: "İlçe veya şehir ara..."
      }],
      ["Masalan: Toshkent axborot texnologiyalari universiteti (TATU) yoki Navoiy davlat universiteti", {
        en: "e.g., Tashkent University of Information Technologies (TUIT) or Navoi State University",
        de: "z. B. Universität für Informationstechnologie Taschkent (TUIT) oder Staatliche Universität Navoiy",
        fr: "ex. : Université des technologies de l'information de Tachkent (TUIT) ou Université d'État de Navoï",
        ru: "Например: Ташкентский университет информационных технологий (ТУИТ) или Навоийский госуниверситет",
        tr: "Örn: Taşkent Bilgi Teknolojileri Üniversitesi (TUIT) veya Navoiy Devlet Üniversitesi"
      }],
      ["Bosh menyu", { en: "Main menu", de: "Hauptmenü", fr: "Menu principal", ru: "Главное меню", tr: "Ana menü" }],
      ["Qayta boshlash", { en: "Restart", de: "Neu starten", fr: "Recommencer", ru: "Начать заново", tr: "Yeniden başla" }],
      ["Keyingi savol →", { en: "Next question →", de: "Nächste Frage →", fr: "Question suivante →", ru: "Следующий вопрос →", tr: "Sonraki soru →" }],
      ["Keyingi savol", { en: "Next question", de: "Nächste Frage", fr: "Question suivante", ru: "Следующий вопрос", tr: "Sonraki soru" }],
      ["YASHIL MAKTABLAR (≥ 80.0% · 10 ta)", { en: "GREEN SCHOOLS (≥ 80.0% · 10)", de: "GRÜNE SCHULEN (≥ 80.0% · 10)", fr: "ÉCOLES VERTES (≥ 80.0% · 10)", ru: "ЗЕЛЁНЫЕ ШКОЛЫ (≥ 80.0% · 10)", tr: "YEŞİL OKULLAR (≥ %80.0 · 10)" }],
      ["Yashil maktablar (≥80.0%)", { en: "Green schools (≥80.0%)", de: "Grüne Schulen (≥80.0%)", fr: "Écoles vertes (≥80.0%)", ru: "Зелёные школы (≥80.0%)", tr: "Yeşil okullar (≥%80.0)" }],
      ["Yashil maktablar", { en: "Green schools", de: "Grüne Schulen", fr: "Écoles vertes", ru: "Зелёные школы", tr: "Yeşil okullar" }],
      ["YASHIL MAKTAB", { en: "GREEN SCHOOL", de: "GRÜNE SCHULE", fr: "ÉCOLE VERTE", ru: "ЗЕЛЁНАЯ ШКОЛА", tr: "YEŞİL OKUL" }],
      ["SARIQ MAKTABLAR (70.0–79.9% · 10 ta)", { en: "YELLOW SCHOOLS (70.0–79.9% · 10)", de: "GELBE SCHULEN (70.0–79.9% · 10)", fr: "ÉCOLES JAUNES (70.0–79.9% · 10)", ru: "ЖЁЛТЫЕ ШКОЛЫ (70.0–79.9% · 10)", tr: "SARI OKULLAR (%70.0–79.9 · 10)" }],
      ["Sariq maktablar (70.0–79.9%)", { en: "Yellow schools (70.0–79.9%)", de: "Gelbe Schulen (70.0–79.9%)", fr: "Écoles jaunes (70.0–79.9%)", ru: "Жёлтые школы (70.0–79.9%)", tr: "Sarı okullar (%70.0–79.9)" }],
      ["Sariq maktablar", { en: "Yellow schools", de: "Gelbe Schulen", fr: "Écoles jaunes", ru: "Жёлтые школы", tr: "Sarı okullar" }],
      ["SARIQ MAKTAB", { en: "YELLOW SCHOOL", de: "GELBE SCHULE", fr: "ÉCOLE JAUNE", ru: "ЖЁЛТАЯ ШКОЛА", tr: "SARI OKUL" }],
      ["QIZIL MAKTABLAR (< 70.0% · 6 ta)", { en: "RED SCHOOLS (< 70.0% · 6)", de: "ROTE SCHULEN (< 70.0% · 6)", fr: "ÉCOLES ROUGES (< 70.0% · 6)", ru: "КРАСНЫЕ ШКОЛЫ (< 70.0% · 6)", tr: "KIRMIZI OKULLAR (< %70.0 · 6)" }],
      ["Qizil maktablar (<70.0%)", { en: "Red schools (<70.0%)", de: "Rote Schulen (<70.0%)", fr: "Écoles rouges (<70.0%)", ru: "Красные школы (<70.0%)", tr: "Kırmızı okullar (<%70.0)" }],
      ["Qizil maktablar", { en: "Red schools", de: "Rote Schulen", fr: "Écoles rouges", ru: "Красные школы", tr: "Kırmızı okullar" }],
      ["QIZIL MAKTAB", { en: "RED SCHOOL", de: "ROTE SCHULE", fr: "ÉCOLE ROUGE", ru: "КРАСНАЯ ШКОЛА", tr: "KIRMIZI OKUL" }],
      ["Yangi baholashdagi maktab", { en: "New assessment school", de: "Schule mit neuer Bewertung", fr: "École nouvelle évaluation", ru: "Школа с новой системой оценки", tr: "Yeni değerlendirme okulu" }],
      ["Yangi baholash", { en: "New assessment", de: "Neue Bewertung", fr: "Nouvelle évaluation", ru: "Новая оценка", tr: "Yeni değerlendirme" }],
      ["An'anaviy baholash", { en: "Traditional assessment", de: "Traditionelle Bewertung", fr: "Évaluation traditionnelle", ru: "Традиционная оценка", tr: "Geleneksel değerlendirme" }],
      ["Zarafshon shahri", { en: "Zarafshan City", de: "Stadt Zarafschon", fr: "Ville de Zarafchan", ru: "г. Зарафшан", tr: "Zarafşan Şehri" }],
      ["Nurota tumani", { en: "Nurota District", de: "Bezirk Nurota", fr: "District de Nurota", ru: "Нуратинский район", tr: "Nurota İlçesi" }],
      ["Navoiy shahri", { en: "Navoi City", de: "Stadt Navoiy", fr: "Ville de Navoï", ru: "г. Навои", tr: "Navoiy Şehri" }],
      ["Uchquduq tumani", { en: "Uchquduq District", de: "Bezirk Uchquduq", fr: "District d'Outchkoudouk", ru: "Учкудукский район", tr: "Uçkuduk İlçesi" }],
      ["Navbahor tumani", { en: "Navbahor District", de: "Bezirk Navbahor", fr: "District de Navbahor", ru: "Навбахорский район", tr: "Navbahar İlçesi" }],
      ["Qiziltepa tumani", { en: "Qiziltepa District", de: "Bezirk Qiziltepa", fr: "District de Kiziltepa", ru: "Кызылтепинский район", tr: "Kızıltepe İlçesi" }],
      ["Karmana tumani", { en: "Karmana District", de: "Bezirk Karmana", fr: "District de Karmana", ru: "Карманинский район", tr: "Karmana İlçesi" }],
      ["Konimex tumani", { en: "Konimex District", de: "Bezirk Konimex", fr: "District de Konimekh", ru: "Конимехский район", tr: "Konimeh İlçesi" }],
      ["Xatirchi tumani", { en: "Xatirchi District", de: "Bezirk Xatirchi", fr: "District de Khatirchi", ru: "Хатырчинский район", tr: "Hatirçi İlçesi" }],
      ["G'ozg'on shahri", { en: "Gozgon City", de: "Stadt Gozgon", fr: "Ville de Gozgon", ru: "г. Газган", tr: "Gozgon Şehri" }],
      ["maktab", { en: "school", de: "Schule", fr: "école", ru: "школа", tr: "okul" }],
      ["Asosiy menyu", { en: "Main menu", de: "Hauptmenü", fr: "Menu principal", ru: "Главное меню", tr: "Ana menü" }],
      ["⌂ Bosh menyu", { en: "⌂ Main menu", de: "⌂ Hauptmenü", fr: "⌂ Menu principal", ru: "⌂ Главное меню", tr: "⌂ Ana menü" }],
      ["Orqaga", { en: "Back", de: "Zurück", fr: "Retour", ru: "Назад", tr: "Geri" }],
      ["← Orqaga", { en: "← Back", de: "← Zurück", fr: "← Retour", ru: "← Назад", tr: "← Geri" }],
      ["← 1-Qadamga qaytish", { en: "← Back to Step 1", de: "← Zurück zu Schritt 1", fr: "← Retour à l'étape 1", ru: "← Назад к шагу 1", tr: "← 1. Adıma dön" }],
      ["← Asosiy bo'limga qaytish", { en: "← Back to main section", de: "← Zurück zum Hauptbereich", fr: "← Retour à la section principale", ru: "← Назад в главный раздел", tr: "← Ana bölüme dön" }],
      ["Keyingi", { en: "Next", de: "Weiter", fr: "Suivant", ru: "Далее", tr: "İleri" }],
      ["Yopish", { en: "Close", de: "Schließen", fr: "Fermer", ru: "Закрыть", tr: "Kapat" }],
      ["Saqlash", { en: "Save", de: "Speichern", fr: "Enregistrer", ru: "Сохранить", tr: "Kaydet" }],
      ["Tasdiqlash", { en: "Confirm", de: "Bestätigen", fr: "Confirmer", ru: "Подтвердить", tr: "Onayla" }],
      ["Yakunlash", { en: "Finish", de: "Beenden", fr: "Terminer", ru: "Завершить", tr: "Bitir" }],
      ["Testni yakunlash", { en: "Finish test", de: "Test beenden", fr: "Terminer le test", ru: "Завершить тест", tr: "Testi bitir" }],
      ["Testni boshlash", { en: "Start test", de: "Test starten", fr: "Commencer le test", ru: "Начать тест", tr: "Teste başla" }],
      ["Sinovni boshlash", { en: "Start exam", de: "Prüfung starten", fr: "Commencer l'examen", ru: "Начать экзамен", tr: "Sınava başla" }],
      ["30 savollik testni boshlash →", { en: "Start 30-question test →", de: "30-Fragen-Test starten →", fr: "Démarrer le test (30 questions) →", ru: "Начать тест из 30 вопросов →", tr: "30 soruluk testi başlat →" }],
      ["30 savollik test sinovi", { en: "30-question test", de: "30-Fragen-Test", fr: "Test de 30 questions", ru: "Тест из 30 вопросов", tr: "30 soruluk test sınavı" }],
      ["1-QADAM · Bosh sahifa", { en: "STEP 1 · Home", de: "SCHRITT 1 · Start", fr: "ÉTAPE 1 · Accueil", ru: "ШАГ 1 · Главная", tr: "1. ADIM · Ana sayfa" }],
      ["2-QADAM · Maktab va rol", { en: "STEP 2 · School & Role", de: "SCHRITT 2 · Schule & Rolle", fr: "ÉTAPE 2 · École & Rôle", ru: "ШАГ 2 · Школа и роль", tr: "2. ADIM · Okul ve rol" }],
      ["3-QADAM · Test sinovi", { en: "STEP 3 · Test", de: "SCHRITT 3 · Test", fr: "ÉTAPE 3 · Test", ru: "ШАГ 3 · Тестирование", tr: "3. ADIM · Test sınavı" }],
      ["4-QADAM · Natija va tahlil", { en: "STEP 4 · Results & Analysis", de: "SCHRITT 4 · Ergebnis & Analyse", fr: "ÉTAPE 4 · Résultats & Analyse", ru: "ШАГ 4 · Результат и анализ", tr: "4. ADIM · Sonuç ve analiz" }],
      ["2-QADAM: Maktab va rolni tanlash →", { en: "STEP 2: Choose school & role →", de: "SCHRITT 2: Schule & Rolle wählen →", fr: "ÉTAPE 2 : Choisir l'école et le rôle →", ru: "ШАГ 2: Выбор школы и роли →", tr: "2. ADIM: Okul ve rol seç →" }],
      ["2-QADAM · Maktab, rol va sozlamalar", { en: "STEP 2 · School, role & settings", de: "SCHRITT 2 · Schule, Rolle & Einstellungen", fr: "ÉTAPE 2 · École, rôle et paramètres", ru: "ШАГ 2 · Школа, роль и настройки", tr: "2. ADIM · Okul, rol ve ayarlar" }],
      ["Ta'lim sifatini baholash va metodik qo'llab-quvvatlash platformasi", { en: "Education quality assessment and methodological support platform", de: "Plattform für Bildungsqualitätsbewertung und methodische Unterstützung", fr: "Plateforme d'évaluation de la qualité éducative et d'appui méthodologique", ru: "Платформа оценки качества образования и методической поддержки", tr: "Eğitim kalitesi değerlendirme ve metodolojik destek platformu" }],
      ["Maktabni tanlang (1–33)", { en: "Select school (1–33)", de: "Schule wählen (1–33)", fr: "Choisir l'école (1–33)", ru: "Выберите школу (1–33)", tr: "Okul seçin (1–33)" }],
      ["Foydalanuvchi roli", { en: "User role", de: "Benutzerrolle", fr: "Rôle de l'utilisateur", ru: "Роль пользователя", tr: "Kullanıcı rolü" }],
      ["Fan", { en: "Subject", de: "Fach", fr: "Matière", ru: "Предмет", tr: "Ders" }],
      ["F.I.Sh (ixtiyoriy)", { en: "Full name (optional)", de: "Vollständiger Name (optional)", fr: "Nom complet (optionnel)", ru: "Ф.И.О. (необязательно)", tr: "Ad Soyad (isteğe bağlı)" }],
      ["Sinf", { en: "Grade", de: "Klasse", fr: "Classe", ru: "Класс", tr: "Sınıf" }],
      ["Yoshi", { en: "Age", de: "Alter", fr: "Âge", ru: "Возраст", tr: "Yaş" }],
      ["Yosh", { en: "Age", de: "Alter", fr: "Âge", ru: "Возраст", tr: "Yaş" }],
      ["Malaka toifasi / Lavozim", { en: "Qualification / Position", de: "Qualifikation / Position", fr: "Qualification / Poste", ru: "Категория / Должность", tr: "Unvan / Pozisyon" }],
      ["Pedagogik / rahbarlik staj (yil)", { en: "Teaching / leadership experience (years)", de: "Lehr- / Führungserfahrung (Jahre)", fr: "Expérience (années)", ru: "Педагогический / руководящий стаж (лет)", tr: "Deneyim süresi (yıl)" }],
      ["Karmana Tumani Maktablari Reytingi (1-chorak natijalari · 100.0 ballik)", { en: "Karmana District School Rankings (Q1 · 100.0 pts)", de: "Schulranking Bezirk Karmana (Q1 · 100.0 Pkt)", fr: "Classement des écoles de Karmana (T1 · 100.0 pts)", ru: "Рейтинг школ Карманинского района (1-я четв. · 100.0 баллов)", tr: "Karmana İlçesi Okul Sıralaması (1. Çeyrek · 100.0 puan)" }],
      ["Statistik ma'lumotlarni ko'rish", { en: "View statistics", de: "Statistiken ansehen", fr: "Voir les statistiques", ru: "Смотреть статистику", tr: "İstatistikleri görüntüle" }],
      ["1-chorak fanlar kesimidagi reyting va ko‘rsatkichlar (2026–2027)", { en: "Q1 subject ratings and metrics (2026–2027)", de: "Q1-Fachbewertungen und Kennzahlen (2026–2027)", fr: "Classement par matière T1 (2026–2027)", ru: "Рейтинг и показатели по предметам за 1-ю четв. (2026–2027)", tr: "1. çeyrek ders bazında sıralama (2026–2027)" }],
      ["Chet tili — Maktablar reytingi (O‘rtacha: 85.4%)", { en: "Foreign Language — School Rankings (Avg: 85.4%)", de: "Fremdsprache — Schulranking (Ø: 85.4%)", fr: "Langue étrangère — Classement (Moy.: 85.4%)", ru: "Иностранный язык — Рейтинг школ (Средн.: 85.4%)", tr: "Yabancı Dil — Okul Sıralaması (Ort: %85.4)" }],
      ["Barchasi (33)", { en: "All (33)", de: "Alle (33)", fr: "Tous (33)", ru: "Все (33)", tr: "Tümü (33)" }],
      ["Barcha maktablar", { en: "All schools", de: "Alle Schulen", fr: "Toutes les écoles", ru: "Все школы", tr: "Tüm okullar" }],
      ["Yashil (≥80%)", { en: "Green (≥80%)", de: "Grün (≥80%)", fr: "Vert (≥80%)", ru: "Зелёная (≥80%)", tr: "Yeşil (≥%80)" }],
      ["Sariq (70–79.9%)", { en: "Yellow (70–79.9%)", de: "Gelb (70–79.9%)", fr: "Jaune (70–79.9%)", ru: "Жёлтая (70–79.9%)", tr: "Sarı (%70–79.9)" }],
      ["Qizil (<70%)", { en: "Red (<70%)", de: "Rot (<70%)", fr: "Rouge (<70%)", ru: "Красная (<70%)", tr: "Kırmızı (<%70)" }],
      ["Yangi (26)", { en: "New (26)", de: "Neu (26)", fr: "Nouveau (26)", ru: "Новая (26)", tr: "Yeni (26)" }],
      ["An'anaviy (7)", { en: "Traditional (7)", de: "Traditionell (7)", fr: "Traditionnel (7)", ru: "Традиционная (7)", tr: "Geleneksel (7)" }],
      ["O'rin", { en: "Rank", de: "Rang", fr: "Rang", ru: "Место", tr: "Sıra" }],
      ["Maktab", { en: "School", de: "Schule", fr: "École", ru: "Школа", tr: "Okul" }],
      ["Baholash tizimi", { en: "Assessment system", de: "Bewertungssystem", fr: "Système d'évaluation", ru: "Система оценки", tr: "Değerlendirme sistemi" }],
      ["Holat (Rang)", { en: "Status (Tier)", de: "Status (Farbe)", fr: "Statut (Couleur)", ru: "Статус (Цвет)", tr: "Durum (Renk)" }],
      ["1-chorak natijasi (100.0)", { en: "Q1 Result (100.0)", de: "Q1-Ergebnis (100.0)", fr: "Résultat T1 (100.0)", ru: "Результат 1-й четв. (100.0)", tr: "1. Çeyrek Sonucu (100.0)" }],
      ["Ishtirokchilar", { en: "Participants", de: "Teilnehmer", fr: "Participants", ru: "Участники", tr: "Katılımcılar" }],
      ["Yangi Baholashga O'tgan Maktablar — Viloyat Solishtirma Jadvali", { en: "New Assessment Schools — Regional Comparison Table", de: "Schulen mit neuer Bewertung — Regionsvergleich", fr: "Écoles nouvelle évaluation — Comparaison régionale", ru: "Школы с новой оценкой — Сравнение по области", tr: "Yeni Değerlendirme Okulları — Bölge Karşılaştırması" }],
      ["Umumiy (%)", { en: "Overall (%)", de: "Gesamt (%)", fr: "Global (%)", ru: "Общий (%)", tr: "Genel (%)" }],
      ["Ona tili", { en: "Mother tongue", de: "Muttersprache", fr: "Langue maternelle", ru: "Родной язык", tr: "Ana dil" }],
      ["Matematika", { en: "Mathematics", de: "Mathematik", fr: "Mathématiques", ru: "Математика", tr: "Matematik" }],
      ["Chet tili", { en: "Foreign language", de: "Fremdsprache", fr: "Langue étrangère", ru: "Иностранный язык", tr: "Yabancı dil" }],
      ["Fizika", { en: "Physics", de: "Physik", fr: "Physique", ru: "Физика", tr: "Fizik" }],
      ["Biologiya", { en: "Biology", de: "Biologie", fr: "Biologie", ru: "Биология", tr: "Biyoloji" }],
      ["Kimyo", { en: "Chemistry", de: "Chemie", fr: "Chimie", ru: "Химия", tr: "Kimya" }],
      ["Vil. o'rni", { en: "Reg. rank", de: "Reg.-Rang", fr: "Rang rég.", ru: "Место в обл.", tr: "Bölge sırası" }],
      ["Tuman / shahar", { en: "District / City", de: "Bezirk / Stadt", fr: "District / Ville", ru: "Район / город", tr: "İlçe / Şehir" }],
      ["Umumiy natija", { en: "Overall score", de: "Gesamtergebnis", fr: "Score global", ru: "Общий результат", tr: "Genel sonuç" }],
      ["Abituriyent Kartasi — 3 majburiy fan + 2 Tanlov fan", { en: "Applicant Card — 3 Mandatory + 2 Elective Subjects", de: "Bewerberkarte — 3 Pflicht- + 2 Wahlfächer", fr: "Fiche Candidat — 3 Obligatoires + 2 Au choix", ru: "Карта абитуриента — 3 обязательных + 2 по выбору", tr: "Aday Kartı — 3 Zorunlu + 2 Seçmeli Ders" }],
      ["O'zbekistondagi qaysi oliy ta'lim muassasasiga (OTM) kirish istagingiz bor?", { en: "Which university in Uzbekistan do you want to enter?", de: "An welcher Universität in Usbekistan möchten Sie studieren?", fr: "Quelle université en Ouzbékistan souhaitez-vous intégrer ?", ru: "В какой вуз Узбекистана вы хотите поступить?", tr: "Özbekistan'da hangi üniversiteye girmek istiyorsunuz?" }],
      ["1-Majburiy fan", { en: "1st Mandatory Subject", de: "1. Pflichtfach", fr: "1re matière obligatoire", ru: "1-й обязательный предмет", tr: "1. Zorunlu ders" }],
      ["2-Majburiy fan", { en: "2nd Mandatory Subject", de: "2. Pflichtfach", fr: "2e matière obligatoire", ru: "2-й обязательный предмет", tr: "2. Zorunlu ders" }],
      ["3-Majburiy fan", { en: "3rd Mandatory Subject", de: "3. Pflichtfach", fr: "3e matière obligatoire", ru: "3-й обязательный предмет", tr: "3. Zorunlu ders" }],
      ["1-Tanlov fan (30 savol × 3.1 ball)", { en: "1st Elective (30 q × 3.1 pts)", de: "1. Wahlfach (30 Fr. × 3.1 Pkt)", fr: "1re option (30 q × 3.1 pts)", ru: "1-й по выбору (30 вопр. × 3.1 б.)", tr: "1. Seçmeli (30 soru × 3.1 p.)" }],
      ["2-Tanlov fan (30 savol × 2.1 ball)", { en: "2nd Elective (30 q × 2.1 pts)", de: "2. Wahlfach (30 Fr. × 2.1 Pkt)", fr: "2e option (30 q × 2.1 pts)", ru: "2-й по выбору (30 вопр. × 2.1 б.)", tr: "2. Seçmeli (30 soru × 2.1 p.)" }],
      ["Fanlarni tasdiqlash va 90 savollik testni ochish", { en: "Confirm subjects & start 90-question test", de: "Fächer bestätigen & 90-Fragen-Test öffnen", fr: "Confirmer et ouvrir le test de 90 questions", ru: "Подтвердить предметы и открыть тест (90 вопр.)", tr: "Dersleri onayla ve 90 soruluk testi aç" }],
      ["Xorijiy Til Tanlovi (5 a'zolik 1-jamoa va 2-jamoa)", { en: "Foreign Language Challenge (2 teams of 5)", de: "Fremdsprachen-Wettbewerb (2 Teams à 5)", fr: "Concours de langues (2 équipes de 5)", ru: "Конкурс иностранных языков (2 команды по 5)", tr: "Yabancı Dil Yarışması (5'er kişilik 2 takım)" }],
      ["AI random jamoa tanlash", { en: "AI random team draw", de: "KI-Zufallsteams bilden", fr: "Tirage aléatoire IA", ru: "ИИ случайный выбор команд", tr: "YZ rastgele takım seç" }],
      ["Test topshiruvchi jamoa:", { en: "Testing team:", de: "Testteam:", fr: "Équipe testée :", ru: "Тестируемая команда:", tr: "Test yapan takım:" }],
      ["Jamoalarni tasdiqlash", { en: "Confirm teams", de: "Teams bestätigen", fr: "Confirmer les équipes", ru: "Подтвердить команды", tr: "Takımları onayla" }],
      ["1-jamoa · Ingliz tili testi", { en: "Team 1 · English test", de: "Team 1 · Englischtest", fr: "Équipe 1 · Test d'anglais", ru: "Команда 1 · Тест по английскому", tr: "1. Takım · İngilizce testi" }],
      ["Xorijiy Tillar Laboratoriyasi", { en: "Foreign Languages Lab", de: "Fremdsprachenlabor", fr: "Laboratoire de langues", ru: "Лаборатория иностранных языков", tr: "Yabancı Diller Laboratuvarı" }],
      ["Lug'at sprinti", { en: "Vocabulary sprint", de: "Vokabel-Sprint", fr: "Sprint vocabulaire", ru: "Словарь-спринт", tr: "Kelime sprinti" }],
      ["Savol-javob", { en: "Q&A", de: "Frage-Antwort", fr: "Questions-réponses", ru: "Вопрос-ответ", tr: "Soru-cevap" }],
      ["Grammatika", { en: "Grammar", de: "Grammatik", fr: "Grammaire", ru: "Грамматика", tr: "Dilbilgisi" }],
      ["Mini-o'yin", { en: "Mini-game", de: "Minispiel", fr: "Mini-jeu", ru: "Мини-игра", tr: "Mini oyun" }],
      ["Admin boshqaruv oynasi", { en: "Admin Control Window", de: "Admin-Steuerung", fr: "Fenêtre Admin", ru: "Окно администратора", tr: "Yönetici Paneli" }],
      ["Maxfiy PIN kodni kiriting", { en: "Enter secret PIN code", de: "Geheime PIN eingeben", fr: "Entrez le code PIN", ru: "Введите секретный PIN", tr: "Gizli PIN kodunu girin" }],
      [".CSV yuklab olish", { en: "Download .CSV", de: ".CSV herunterladen", fr: "Télécharger .CSV", ru: "Скачать .CSV", tr: ".CSV İndir" }],
      [".XLS Tahlil yuklab olish", { en: "Download .XLS Analysis", de: ".XLS-Analyse herunterladen", fr: "Télécharger .XLS Analyse", ru: "Скачать .XLS анализ", tr: ".XLS Analiz İndir" }],
      ["Anti-takrorlanish tarixini yangilash", { en: "Reset anti-repetition history", de: "Verlauf zurücksetzen", fr: "Réinitialiser l'historique", ru: "Сбросить историю повторов", tr: "Tekrar geçmişini sıfırla" }],
      ["Yashil", { en: "Green", de: "Grün", fr: "Vert", ru: "Зелёная", tr: "Yeşil" }],
      ["Sariq", { en: "Yellow", de: "Gelb", fr: "Jaune", ru: "Жёлтая", tr: "Sarı" }],
      ["Qizil", { en: "Red", de: "Rot", fr: "Rouge", ru: "Красная", tr: "Kırmızı" }],
      ["O'quvchi", { en: "Student", de: "Schüler", fr: "Élève", ru: "Ученик", tr: "Öğrenci" }],
      ["O'qituvchi", { en: "Teacher", de: "Lehrkraft", fr: "Enseignant", ru: "Учитель", tr: "Öğretmen" }],
      ["Maktab rahbari", { en: "School Leader", de: "Schulleitung", fr: "Direction d'école", ru: "Руководитель школы", tr: "Okul Müdürü" }],
      ["Tanlov fan", { en: "Elective Subject", de: "Wahlfach", fr: "Matière au choix", ru: "Предмет по выбору", tr: "Seçmeli Ders" }],
      ["Majburiy fan", { en: "Mandatory Subject", de: "Pflichtfach", fr: "Matière obligatoire", ru: "Обязательный предмет", tr: "Zorunlu Ders" }],
      ["Rol", { en: "Role", de: "Rolle", fr: "Rôle", ru: "Роль", tr: "Rol" }],
      ["Chiqish", { en: "Exit", de: "Beenden", fr: "Quitter", ru: "Выход", tr: "Çıkış" }],
      ["Yuklab olish", { en: "Download", de: "Herunterladen", fr: "Télécharger", ru: "Скачать", tr: "İndir" }],
      ["Admin paneli", { en: "Admin Panel", de: "Admin-Panel", fr: "Panneau Admin", ru: "Админ-панель", tr: "Yönetici Paneli" }]
    ];

    const PHRASE_I18N = [
      ["toping.", { en: "find.", de: "bestimmen.", fr: "trouvez.", ru: "найдите.", tr: "bulun." }],
      ["hisoblang.", { en: "calculate.", de: "berechnen.", fr: "calculez.", ru: "вычислите.", tr: "hesaplayın." }],
      ["aniqlang.", { en: "determine.", de: "ermitteln.", fr: "déterminez.", ru: "определите.", tr: "belirleyin." }],
      ["qiymatini toping", { en: "find the value of", de: "bestimmen Sie den Wert von", fr: "trouvez la valeur de", ru: "найдите значение", tr: "değerini bulun" }],
      ["nechaga teng", { en: "equals what", de: "ergibt was", fr: "est égal à quoi", ru: "чему равно", tr: "kaça eşittir" }],
      ["necha", { en: "how many", de: "wie viele", fr: "combien", ru: "сколько", tr: "kaç" }],
      ["agar ", { en: "if ", de: "wenn ", fr: "si ", ru: "если ", tr: "eğer " }],
      ["bo'lsa,", { en: "then,", de: "dann,", fr: "alors,", ru: "то,", tr: "ise," }],
      ["Massasi ", { en: "Mass ", de: "Masse ", fr: "Masse ", ru: "Масса ", tr: "Kütle " }],
      ["tezlik bilan", { en: "with speed", de: "mit Geschwindigkeit", fr: "à la vitesse de", ru: "со скоростью", tr: "hızla" }],
      ["Jami ", { en: "Total ", de: "Gesamt ", fr: "Total ", ru: "Всего ", tr: "Toplam " }],
      ["o'rtacha ", { en: "average ", de: "Durchschnitt ", fr: "moyenne ", ru: "среднее ", tr: "ortalama " }],
      ["soat", { en: "hours", de: "Stunden", fr: "heures", ru: "ч.", tr: "saat" }],
      ["kishi", { en: "people", de: "Personen", fr: "personnes", ru: "чел.", tr: "kişi" }],
      ["1-qadam:", { en: "Step 1:", de: "Schritt 1:", fr: "Étape 1:", ru: "Шаг 1:", tr: "Adım 1:" }],
      ["2-qadam:", { en: "Step 2:", de: "Schritt 2:", fr: "Étape 2:", ru: "Шаг 2:", tr: "Adım 2:" }],
      ["3-qadam:", { en: "Step 3:", de: "Schritt 3:", fr: "Étape 3:", ru: "Шаг 3:", tr: "Adım 3:" }],
      ["Yangi baholash", { en: "New Assessment", de: "Neue Bewertung", fr: "Nouvelle évaluation", ru: "Новая оценка", tr: "Yeni Değerlendirme" }],
      ["kunlik seriya", { en: "day streak", de: "Tage Serie", fr: "jours de série", ru: "дн. подряд", tr: "günlük seri" }],
      ["savol", { en: "questions", de: "Fragen", fr: "questions", ru: "вопр.", tr: "soru" }],
      ["ball", { en: "pts", de: "Pkt", fr: "pts", ru: "балл.", tr: "puan" }],
      ["-maktab", { en: " school", de: " Schule", fr: " école", ru: " школа", tr: " okul" }],
      ["-sinf", { en: " grade", de: " Klasse", fr: " classe", ru: " класс", tr: " sınıf" }],
      ["yosh", { en: "y/o", de: "J.", fr: "ans", ru: "лет", tr: "yaş" }]
    ];

    function localizeTextByPhrases(text, lang) {
      if (!text || lang === "uz") return text;
      let out = String(text);
      for (const [uzP, map] of PHRASE_I18N) {
        if (map[lang] && out.includes(uzP)) {
          out = out.split(uzP).join(map[lang]);
        }
      }
      return out;
    }

    function localizeQuestionForLang(q, lang) {
      if (!q || !lang || lang === "uz") return q;
      const tr = I18N_WEB[lang] || I18N_WEB.uz;
      const subjTr = (SUBJECT_I18N[q.subject] && SUBJECT_I18N[q.subject][lang]) || q.subject;
      const diffTr = (tr.diffMap && tr.diffMap[q.difficulty]) || q.difficulty;
      return {
        ...q,
        subject: subjTr,
        difficulty: diffTr,
        tag: `[2026 BBA/DTM · ${subjTr} · ${diffTr}]`,
        text: (__liveTrCache.get(`${lang}::${String(q.text || "").trim()}`) || q.text),
        options: Array.isArray(q.options) ? q.options.map(o => __liveTrCache.get(`${lang}::${String(o || "").trim()}`) || o) : q.options,
        explanation: (__liveTrCache.get(`${lang}::${String(q.explanation || "").trim()}`) || q.explanation)
      };
    }

    function applyPatternTranslations(str, lang) {
      if (!str || lang === "uz") return str;
      let s = str;
      const schoolTpl = { en: "School #$1", de: "Schule Nr. $1", fr: "École n° $1", ru: "Школа № $1", tr: "$1. Okul" }[lang];
      const teamTpl = { en: "Team $1", de: "Team $1", fr: "Équipe $1", ru: "Команда $1", tr: "$1. Takım" }[lang];
      const gradeTpl = { en: "Grade $1", de: "$1. Klasse", fr: "Classe $1", ru: "$1 класс", tr: "$1. Sınıf" }[lang];
      const rankTpl = { en: "#$1 place", de: "$1. Platz", fr: "$1e place", ru: "$1-е место", tr: "$1. sıra" }[lang];
      const cityTpl = { en: "$1 City", de: "Stadt $1", fr: "Ville de $1", ru: "г. $1", tr: "$1 Şehri" }[lang];
      const distTpl = { en: "$1 District", de: "Bezirk $1", fr: "District de $1", ru: "$1 район", tr: "$1 İlçesi" }[lang];
      const newAss = { en: "New assessment", de: "Neue Bewertung", fr: "Nouvelle évaluation", ru: "Новая оценка", tr: "Yeni değerlendirme" }[lang];
      const tradAss = { en: "Traditional assessment", de: "Traditionelle Bewertung", fr: "Évaluation traditionnelle", ru: "Традиционная оценка", tr: "Geleneksel değerlendirme" }[lang];
      const schoolWord = { en: "school", de: "Schule", fr: "école", ru: "школа", tr: "okul" }[lang];
      const qWord = { en: "questions", de: "Fragen", fr: "questions", ru: "вопр.", tr: "soru" }[lang];
      const ptsWord = { en: "pts", de: "Pkt", fr: "pts", ru: "балл.", tr: "puan" }[lang];
      const pcsWord = { en: "", de: "", fr: "", ru: "шт.", tr: "adet" }[lang];

      // Replace exact Uzbek district names embedded inside longer sentences too
      const distPairs = [
        ["Zarafshon shahri", { en: "Zarafshan City", de: "Stadt Zarafschon", fr: "Ville de Zarafchan", ru: "г. Зарафшан", tr: "Zarafşan Şehri" }],
        ["Nurota tumani", { en: "Nurota District", de: "Bezirk Nurota", fr: "District de Nurota", ru: "Нуратинский район", tr: "Nurota İlçesi" }],
        ["Navoiy shahri", { en: "Navoi City", de: "Stadt Navoiy", fr: "Ville de Navoï", ru: "г. Навои", tr: "Navoiy Şehri" }],
        ["Uchquduq tumani", { en: "Uchquduq District", de: "Bezirk Uchquduq", fr: "District d'Outchkoudouk", ru: "Учкудукский район", tr: "Uçkuduk İlçesi" }],
        ["Navbahor tumani", { en: "Navbahor District", de: "Bezirk Navbahor", fr: "District de Navbahor", ru: "Навбахорский район", tr: "Navbahar İlçesi" }],
        ["Qiziltepa tumani", { en: "Qiziltepa District", de: "Bezirk Qiziltepa", fr: "District de Kiziltepa", ru: "Кызылтепинский район", tr: "Kızıltepe İlçesi" }],
        ["Karmana tumani", { en: "Karmana District", de: "Bezirk Karmana", fr: "District de Karmana", ru: "Карманинский район", tr: "Karmana İlçesi" }],
        ["Konimex tumani", { en: "Konimex District", de: "Bezirk Konimex", fr: "District de Konimekh", ru: "Конимехский район", tr: "Konimeh İlçesi" }],
        ["Xatirchi tumani", { en: "Xatirchi District", de: "Bezirk Xatirchi", fr: "District de Khatirchi", ru: "Хатырчинский район", tr: "Hatirçi İlçesi" }],
        ["G'ozg'on shahri", { en: "Gozgon City", de: "Stadt Gozgon", fr: "Ville de Gozgon", ru: "г. Газган", tr: "Gozgon Şehri" }],
        ["Yangi baholashdagi maktab", { en: "New assessment school", de: "Schule mit neuer Bewertung", fr: "École nouvelle évaluation", ru: "Школа с новой оценкой", tr: "Yeni değerlendirme okulu" }],
        ["Yashil maktablar", { en: "Green schools", de: "Grüne Schulen", fr: "Écoles vertes", ru: "Зелёные школы", tr: "Yeşil okullar" }],
        ["Sariq maktablar", { en: "Yellow schools", de: "Gelbe Schulen", fr: "Écoles jaunes", ru: "Жёлтые школы", tr: "Sarı okullar" }],
        ["Qizil maktablar", { en: "Red schools", de: "Rote Schulen", fr: "Écoles rouges", ru: "Красные школы", tr: "Kırmızı okullar" }],
        ["YASHIL MAKTABLAR", { en: "GREEN SCHOOLS", de: "GRÜNE SCHULEN", fr: "ÉCOLES VERTES", ru: "ЗЕЛЁНЫЕ ШКОЛЫ", tr: "YEŞİL OKULLAR" }],
        ["SARIQ MAKTABLAR", { en: "YELLOW SCHOOLS", de: "GELBE SCHULEN", fr: "ÉCOLES JAUNES", ru: "ЖЁЛТЫЕ ШКОЛЫ", tr: "SARI OKULLAR" }],
        ["QIZIL MAKTABLAR", { en: "RED SCHOOLS", de: "ROTE SCHULEN", fr: "ÉCOLES ROUGES", ru: "КРАСНЫЕ ШКОЛЫ", tr: "KIRMIZI OKULLAR" }],
        ["YASHIL MAKTAB", { en: "GREEN SCHOOL", de: "GRÜNE SCHULE", fr: "ÉCOLE VERTE", ru: "ЗЕЛЁНАЯ ШКОЛА", tr: "YEŞİL OKUL" }],
        ["SARIQ MAKTAB", { en: "YELLOW SCHOOL", de: "GELBE SCHULE", fr: "ÉCOLE JAUNE", ru: "ЖЁЛТАЯ ШКОЛА", tr: "SARI OKUL" }],
        ["QIZIL MAKTAB", { en: "RED SCHOOL", de: "ROTE SCHULE", fr: "ÉCOLE ROUGE", ru: "КРАСНАЯ ШКОЛА", tr: "KIRMIZI OKUL" }],
        ["Bosh menyu", { en: "Main menu", de: "Hauptmenü", fr: "Menu principal", ru: "Главное меню", tr: "Ana menü" }],
        ["Qayta boshlash", { en: "Restart", de: "Neu starten", fr: "Recommencer", ru: "Начать заново", tr: "Yeniden başla" }],
        ["Keyingi savol", { en: "Next question", de: "Nächste Frage", fr: "Question suivante", ru: "Следующий вопрос", tr: "Sonraki soru" }]
      ];
      for (const [uzTerm, map] of distPairs) {
        if (map[lang] && s.includes(uzTerm)) s = s.split(uzTerm).join(map[lang]);
      }

      if (schoolTpl) s = s.replace(/\b(\d+)-maktab\b/gi, schoolTpl);
      if (teamTpl) s = s.replace(/\b(\d+)-jamoa\b/gi, teamTpl);
      if (gradeTpl) s = s.replace(/\b(\d+)-sinf\b/gi, gradeTpl);
      if (rankTpl) s = s.replace(/\b(\d+)-o'rin\b/gi, rankTpl);
      if (newAss) s = s.replace(/Yangi baholash/gi, newAss);
      if (tradAss) s = s.replace(/An'anaviy baholash/gi, tradAss);
      if (schoolWord) s = s.replace(/\bmaktab\b/gi, schoolWord);
      const qLblTop = { en: "QUESTION", de: "FRAGE", fr: "QUESTION", ru: "ВОПРОС", tr: "SORU" }[lang];
      const sLblTop = { en: "SCORE", de: "PUNKTE", fr: "SCORE", ru: "БАЛЛ", tr: "PUAN" }[lang];
      if (qLblTop && sLblTop) s = s.replace(/SAVOL\s+(\d+\s*\/\s*\d+)\s*·\s*BALL:\s*(\d+)/gi, `${qLblTop} $1 · ${sLblTop}: $2`);
      const qNumEarly = { en: "Question $1", de: "Frage $1", fr: "Question $1", ru: "Вопрос $1", tr: "Soru $1" }[lang];
      if (qNumEarly) s = s.replace(/\b(\d+)-savol\b/gi, qNumEarly);
      if (qWord) s = s.replace(/\bsavol\b/gi, qWord);
      if (ptsWord) s = s.replace(/\bball\b/gi, ptsWord);
      if (pcsWord !== undefined) s = s.replace(/\b(\d+)\s+ta\b/gi, pcsWord ? `$1 ${pcsWord}` : "$1");
      if (cityTpl) s = s.replace(/([A-Za-z'‘`]+)\s+shahri/g, cityTpl);
      if (distTpl) s = s.replace(/([A-Za-z'‘`]+)\s+tumani/g, distTpl);

      // Extra screenshot patterns
      const peopleWord = { en: "participants", de: "Teilnehmer", fr: "participants", ru: "чел.", tr: "kişi" }[lang];
      const streakWord = { en: "day streak", de: "Tage Serie", fr: "jours de série", ru: "дн. подряд", tr: "günlük seri" }[lang];
      const qLabel = { en: "QUESTION", de: "FRAGE", fr: "QUESTION", ru: "ВОПРОС", tr: "SORU" }[lang];
      const sLabel = { en: "SCORE", de: "PUNKTE", fr: "SCORE", ru: "БАЛЛ", tr: "PUAN" }[lang];
      const synTpl = {
        en: 'Which is the correct synonym of "$1"?',
        de: 'Was ist das richtige Synonym für „$1“?',
        fr: 'Quel est le synonyme correct de « $1 » ?',
        ru: 'Какой правильный синоним слова «$1»?',
        tr: '"$1" kelimesinin doğru eş anlamlısı hangisidir?'
      }[lang];
      const antTpl = {
        en: 'Which is the correct antonym of "$1"?',
        de: 'Was ist das richtige Antonym für „$1“?',
        fr: 'Quel est l\'antonyme correct de « $1 » ?',
        ru: 'Какой правильный антоним слова «$1»?',
        tr: '"$1" kelimesinin doğru zıt anlamlısı hangisidir?'
      }[lang];
      const meaningTpl = {
        en: 'What is the correct meaning of "$1"?',
        de: 'Was bedeutet „$1“?',
        fr: 'Que signifie « $1 » ?',
        ru: 'Что означает слово «$1»?',
        tr: '"$1" kelimesinin anlamı nedir?'
      }[lang];
      const regSentenceTpl = {
        en: "$1 ($2 schools) ranked $3th in the region with an overall score of $4%. Use the buttons below to sort by column.",
        de: "$1 ($2 Schulen) liegt mit $4% Gesamtergebnis auf Platz $3 in der Region. Nutzen Sie die Schaltflächen unten zum Sortieren.",
        fr: "$1 ($2 écoles) se classe $3e de la région avec $4%. Utilisez les boutons ci-dessous pour trier par colonne.",
        ru: "$1 ($2 школ) занимает $3-е место в области с общим результатом $4%. Используйте кнопки ниже для сортировки по столбцам.",
        tr: "$1 ($2 okul) %$4 genel sonuçla bölgede $3. sıradadır. Sütunlara göre sıralamak için aşağıdaki düğmeleri kullanın."
      }[lang];

      if (peopleWord) s = s.replace(/\b(\d+)\s+nafar\b/gi, `$1 ${peopleWord}`);
      if (streakWord) s = s.replace(/\b(\d+)\s+kunlik\s+seriya\b/gi, `$1 ${streakWord}`);
      if (qLabel && sLabel) s = s.replace(/SAVOL\s+(\d+\s*\/\s*\d+)\s*·\s*BALL:\s*(\d+)/gi, `${qLabel} $1 · ${sLabel}: $2`);
      if (synTpl) s = s.replace(/"([^"]+)"\s+so'zining\s+to'g'ri\s+sinonimi\s+qaysi\??/gi, synTpl);
      if (antTpl) s = s.replace(/"([^"]+)"\s+so'zining\s+to'g'ri\s+antonimi\s+qaysi\??/gi, antTpl);
      if (meaningTpl) s = s.replace(/"([^"]+)"\s+so'zining\s+ma'nosi\s+nima\??/gi, meaningTpl);
      if (regSentenceTpl) {
        s = s.replace(
          /(.+?)\s*\((\d+)\s+(?:maktab|school|Schule|école|школа|okul)\)\s+(\d+(?:\.\d+)?)%\s+umumiy\s+natija\s+bilan\s+viloyatda\s+(\d+)-o'rinda\s+qayd\s+etilgan\.\s*Ustun\s+bo'yicha\s+tartiblash\s+uchun\s+quyidagi\s+tugmalardan\s+foydalaning\./i,
          (_, dist, cnt, pct, rk) => regSentenceTpl.replace("$1", dist).replace("$2", cnt).replace("$3", rk).replace("$4", pct)
        );
      }
      // Also translate standalone school/team number inside badges even with middle dot
      const badgeAge = { en: "y/o", de: "J.", fr: "ans", ru: "лет", tr: "yaş" }[lang];
      const studentWord = { en: "Student", de: "Schüler", fr: "Élève", ru: "Ученик", tr: "Öğrenci" }[lang];
      const teacherWord = { en: "Teacher", de: "Lehrkraft", fr: "Enseignant", ru: "Учитель", tr: "Öğretmen" }[lang];
      const leaderWord = { en: "School Leader", de: "Schulleitung", fr: "Direction", ru: "Руководитель", tr: "Okul Müdürü" }[lang];
      if (studentWord) s = s.replace(/\bO'quvchi\b/g, studentWord);
      if (teacherWord) s = s.replace(/\bO'qituvchi\b/g, teacherWord);
      if (leaderWord) s = s.replace(/\bMaktab rahbari\b/g, leaderWord);
      if (badgeAge) s = s.replace(/(\d+)\s+yosh\b/gi, `$1 ${badgeAge}`);

      // Additional Step-2 / Step-3 / Abituriyent dynamic patterns (all 5 non-uz langs)
      const qNumTpl = { en: "Question $1", de: "Frage $1", fr: "Question $1", ru: "Вопрос $1", tr: "Soru $1" }[lang];
      const selTpl = { en: "Answered: $1", de: "Beantwortet: $1", fr: "Répondu : $1", ru: "Отвечено: $1", tr: "Cevaplanan: $1" }[lang];
      const modeWord = { en: "Mode:", de: "Modus:", fr: "Mode :", ru: "Режим:", tr: "Mod:" }[lang];
      const maxWord = { en: "Max:", de: "Max:", fr: "Max :", ru: "Макс.:", tr: "Maks:" }[lang];
      const flWord = { en: "Foreign lang:", de: "Fremdspr.:", fr: "Langue étr. :", ru: "Ин. язык:", tr: "Yabancı dil:" }[lang];
      const mandWord = { en: "Mandatory", de: "Pflicht", fr: "Obligatoires", ru: "Обяз.", tr: "Zorunlu" }[lang];
      const elecWord = { en: "Elective:", de: "Wahlfach:", fr: "Au choix :", ru: "По выбору:", tr: "Seçmeli:" }[lang];
      const gramTpl = {
        en: 'Find the line showing the correct grammatical property of "$1".',
        de: 'Finden Sie die Zeile mit der richtigen grammatischen Eigenschaft von „$1“.',
        fr: 'Trouvez la ligne indiquant la propriété grammaticale correcte de « $1 ».',
        ru: 'Найдите строку с правильной грамматической характеристикой слова «$1».',
        tr: '"$1" kelimesinin doğru dilbilgisi özelliğini gösteren satırı bulun.'
      }[lang];
      if (qNumTpl) s = s.replace(/\b(\d+)-savol\b/gi, qNumTpl);
      if (selTpl) s = s.replace(/Belgilandi:\s*(\d+\s*\/\s*\d+)/gi, selTpl);
      if (modeWord) s = s.replace(/\bRejim:/g, modeWord);
      if (maxWord) s = s.replace(/\bMaksimal:/g, maxWord);
      if (flWord) s = s.replace(/Chet tili:/g, flWord);
      if (mandWord) s = s.replace(/\bMajburiy\b/g, mandWord);
      if (elecWord) s = s.replace(/\bTanlov:/g, elecWord);
      if (gramTpl) s = s.replace(/"([^"]+)"\s+so'zining\s+grammatik\s+xususiyati\s+to'g'ri\s+ko'rsatilgan\s+qatorni\s+toping\./gi, gramTpl);
      s = s.replace(/\((\d+)-maktab\s*\(/gi, "($1-maktab (");
      // Also handle "1-maktab (New assessment school)" style dropdown options cleanly
      s = s.replace(/\b(\d+)-maktab\b/gi, { en: "School #$1", de: "Schule Nr. $1", fr: "École n° $1", ru: "Школа № $1", tr: "$1. Okul" }[lang] || "$1-maktab");
      s = s.replace(/\bSAVOL\s+(\d+\s*\/\s*\d+)\s*·\s*BALL:\s*(\d+)/gi, {
        en: "QUESTION $1 · SCORE: $2",
        de: "FRAGE $1 · PUNKTE: $2",
        fr: "QUESTION $1 · SCORE : $2",
        ru: "ВОПРОС $1 · БАЛЛ: $2",
        tr: "SORU $1 · PUAN: $2"
      }[lang] || "SAVOL $1 · BALL: $2");
      // Translate placeholder strings in UI_EXACT_I18N too!
      return s;
    }

    function translateVisibleUi(lang) {
      const safeLang = SUPPORTED_WEB_LANGS.includes(lang) ? lang : "uz";
      const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, {
        acceptNode(node) {
          const p = node.parentElement;
          if (!p) return NodeFilter.FILTER_REJECT;
          const tag = p.tagName;
          if (tag === "SCRIPT" || tag === "STYLE") return NodeFilter.FILTER_REJECT;
          if (tag === "OPTION" && p.parentElement && p.parentElement.id === "platformLangSelect") {
            return NodeFilter.FILTER_REJECT;
          }
          if (!node.nodeValue || !node.nodeValue.trim()) return NodeFilter.FILTER_REJECT;
          return NodeFilter.FILTER_ACCEPT;
        }
      });
      let node;
      while ((node = walker.nextNode())) {
        if (!__origTextNodes.has(node)) {
          __origTextNodes.set(node, node.nodeValue);
        }
        const orig = __origTextNodes.get(node);
        if (safeLang === "uz") {
          node.nodeValue = orig;
          continue;
        }
        const trimmed = orig.trim();
        const exact = UI_EXACT_I18N.find(([k]) => k === trimmed);
        if (exact && exact[1][safeLang]) {
          const leading = orig.match(/^\s*/)[0] || "";
          const trailing = orig.match(/\s*$/)[0] || "";
          node.nodeValue = `${leading}${exact[1][safeLang]}${trailing}`;
        } else if (SUBJECT_I18N[trimmed] && SUBJECT_I18N[trimmed][safeLang]) {
          const leading = orig.match(/^\s*/)[0] || "";
          const trailing = orig.match(/\s*$/)[0] || "";
          node.nodeValue = `${leading}${SUBJECT_I18N[trimmed][safeLang]}${trailing}`;
        } else if (__liveTrCache.has(`${safeLang}::${trimmed}`)) {
          const leading = orig.match(/^\s*/)[0] || "";
          const trailing = orig.match(/\s*$/)[0] || "";
          node.nodeValue = `${leading}${applyPatternTranslations(__liveTrCache.get(`${safeLang}::${trimmed}`), safeLang)}${trailing}`;
        } else {
          const pat = applyPatternTranslations(trimmed, safeLang);
          if (pat !== trimmed) {
            const leading = orig.match(/^\s*/)[0] || "";
            const trailing = orig.match(/\s*$/)[0] || "";
            node.nodeValue = `${leading}${pat}${trailing}`;
          }
        }
        // Leave unknown sentences pure Uzbek until /api/translate returns clean full translation
      }
      document.querySelectorAll("input[placeholder], textarea[placeholder]").forEach(el => {
        if (!__origPlaceholders.has(el)) __origPlaceholders.set(el, el.getAttribute("placeholder") || "");
        const origPh = __origPlaceholders.get(el).trim();
        if (safeLang === "uz") {
          el.setAttribute("placeholder", __origPlaceholders.get(el));
          return;
        }
        const exactPh = UI_EXACT_I18N.find(([k]) => k === origPh);
        if (exactPh && exactPh[1][safeLang]) {
          el.setAttribute("placeholder", exactPh[1][safeLang]);
        } else if (__liveTrCache.has(`${safeLang}::${origPh}`)) {
          el.setAttribute("placeholder", __liveTrCache.get(`${safeLang}::${origPh}`));
        } else {
          el.setAttribute("placeholder", applyPatternTranslations(origPh, safeLang));
        }
      });
    }


    // === FRONTEND LIVE TRANSLATION CLIENT (/api/translate + local cache) ===
    const __liveTrCache = new Map();
    let __liveTrTimer = null;
    let __liveTrInFlight = false;
    let __liveTrPendingAgain = false;

    function shouldLiveTranslateText(str) {
      const s = (str || "").trim();
      if (s.length < 2) return false;
      if (/^[\d\s.,:%+\-×÷=√²³°()\/[\]·•→←—]+$/.test(s)) return false;
      if (!/[A-Za-z\u0400-\u04FF]/.test(s)) return false;
      return true;
    }

    async function scheduleLiveDomTranslation(lang) {
      if (!lang || lang === "uz") return;
      if (__liveTrInFlight) {
        __liveTrPendingAgain = true;
        return;
      }
      if (__liveTrTimer) clearTimeout(__liveTrTimer);
      __liveTrTimer = setTimeout(async () => {
        if ((window.__platformLang || "uz") !== lang) return;
        __liveTrInFlight = true;
        try {
          const nodesToTranslate = [];
          const placeholdersToTranslate = [];
          const uniqueTexts = [];
          const seen = new Set();

          const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, {
            acceptNode(node) {
              const p = node.parentElement;
              if (!p) return NodeFilter.FILTER_REJECT;
              const tag = p.tagName;
              if (tag === "SCRIPT" || tag === "STYLE") return NodeFilter.FILTER_REJECT;
              if (tag === "OPTION" && p.parentElement && p.parentElement.id === "platformLangSelect") {
                return NodeFilter.FILTER_REJECT;
              }
              const orig = __origTextNodes.get(node) ?? node.nodeValue;
              if (!shouldLiveTranslateText(orig)) return NodeFilter.FILTER_REJECT;
              return NodeFilter.FILTER_ACCEPT;
            }
          });

          let node;
          while ((node = walker.nextNode())) {
            if (!__origTextNodes.has(node)) __origTextNodes.set(node, node.nodeValue);
            const raw = __origTextNodes.get(node);
            const orig = raw.trim();
            if (UI_EXACT_I18N.some(([k]) => k === orig)) continue;
            if (SUBJECT_I18N[orig] && SUBJECT_I18N[orig][lang]) continue;
            const cacheKey = `${lang}::${orig}`;
            if (__liveTrCache.has(cacheKey)) {
              const leading = raw.match(/^\s*/)[0] || "";
              const trailing = raw.match(/\s*$/)[0] || "";
              const nextVal = `${leading}${__liveTrCache.get(cacheKey)}${trailing}`;
              if (node.nodeValue !== nextVal) {
                window.__translatingDom = true;
                node.nodeValue = nextVal;
                window.__translatingDom = false;
              }
              continue;
            }
            nodesToTranslate.push({ node, orig });
            if (!seen.has(orig)) {
              seen.add(orig);
              uniqueTexts.push(orig);
            }
          }

          document.querySelectorAll("input[placeholder], textarea[placeholder]").forEach(el => {
            if (!__origPlaceholders.has(el)) __origPlaceholders.set(el, el.getAttribute("placeholder") || "");
            const origPh = __origPlaceholders.get(el).trim();
            if (!shouldLiveTranslateText(origPh)) return;
            const cacheKey = `${lang}::${origPh}`;
            if (__liveTrCache.has(cacheKey)) {
              el.setAttribute("placeholder", __liveTrCache.get(cacheKey));
              return;
            }
            placeholdersToTranslate.push({ el, orig: origPh });
            if (!seen.has(origPh)) {
              seen.add(origPh);
              uniqueTexts.push(origPh);
            }
          });

          if (uniqueTexts.length === 0) return;

          for (let i = 0; i < uniqueTexts.length; i += 40) {
            if ((window.__platformLang || "uz") !== lang) return;
            const batch = uniqueTexts.slice(i, i + 40);
            try {
              const resp = await fetch("/api/translate", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ target: lang, texts: batch })
              });
              if (!resp.ok) continue;
              const data = await resp.json();
              if (!data || !data.ok || !Array.isArray(data.translations)) continue;
              if ((window.__platformLang || "uz") !== lang) return;
              batch.forEach((origText, idx) => {
                const trVal = data.translations[idx];
                if (trVal) __liveTrCache.set(`${lang}::${origText}`, trVal);
              });
              window.__translatingDom = true;
              nodesToTranslate.forEach(({ node: n, orig }) => {
                const trVal = __liveTrCache.get(`${lang}::${orig}`);
                if (trVal && n.parentElement) {
                  const raw = __origTextNodes.get(n) || orig;
                  const leading = raw.match(/^\s*/)[0] || "";
                  const trailing = raw.match(/\s*$/)[0] || "";
                  n.nodeValue = `${leading}${trVal}${trailing}`;
                }
              });
              placeholdersToTranslate.forEach(({ el, orig }) => {
                const trVal = __liveTrCache.get(`${lang}::${orig}`);
                if (trVal) el.setAttribute("placeholder", trVal);
              });
              window.__translatingDom = false;
            } catch (e) {
              // Ignore transient network errors
            }
          }
        } finally {
          __liveTrInFlight = false;
          if (__liveTrPendingAgain) {
            __liveTrPendingAgain = false;
            scheduleLiveDomTranslation(window.__platformLang);
          }
        }
      }, 120);
    }

    function applyPlatformLanguage(lang) {
      const safeLang = SUPPORTED_WEB_LANGS.includes(lang) ? lang : "uz";
      window.__platformLang = safeLang;
      try { localStorage.setItem("karmana_lang", safeLang); } catch (e) {}
      const sel = document.getElementById("platformLangSelect");
      if (sel && sel.value !== safeLang) sel.value = safeLang;
      document.documentElement.lang = safeLang;
      try {
        if (window.history && window.history.replaceState) {
          const u = new URL(window.location.href);
          u.searchParams.set("lang", safeLang);
          window.history.replaceState({}, "", u.toString());
        }
      } catch (e) {}
      try { if (typeof _aiApplyRobotLabels === "function") _aiApplyRobotLabels(); } catch (e) {}
      try { if (typeof _syncWorldEduButtonLabels === "function") _syncWorldEduButtonLabels(); } catch (e) {}
      try { if (typeof _syncScholarsUiLabels === "function") _syncScholarsUiLabels(); } catch (e) {}
      try {
        const sm = document.getElementById("scholarsModal");
        if (sm && !sm.classList.contains("hidden") && typeof selectScholar === "function") {
          selectScholar(_activeScholarId, false);
        }
      } catch (e) {}
      const t = I18N_WEB[safeLang];
      document.title = t.title;

      // Run global reversible DOM translation first, then set crisp hero strings
      window.__translatingDom = true; try { translateVisibleUi(safeLang); } catch (e) { console.warn("translateVisibleUi error:", e); } window.__translatingDom = false;

      const h1 = document.querySelector("header h1");
      if (h1) h1.textContent = t.headerTitle;
      const hSub = document.querySelector("header p");
      if (hSub) hSub.textContent = t.headerSub;
      const adminBtn = document.getElementById("adminHeaderBtn");
      if (adminBtn) adminBtn.textContent = t.adminBtn;
      const zuhraText = document.getElementById("zuhraMentorText");
      if (zuhraText) zuhraText.textContent = t.zuhraTip;
      const zuhraTitleEl = document.querySelector('section[aria-label="Zuhra AI Mentor"] span.text-sm.font-extrabold');
      if (zuhraTitleEl) zuhraTitleEl.textContent = t.zuhraTitle;
      const tipBtn = document.querySelector('button[onclick="cycleZuhraTip()"]');
      if (tipBtn) tipBtn.textContent = t.tipBtn;

      // Ensure dynamic DOM updates (tabs, tables, modals, tests) stay translated
      if (!window.__langObserverInstalled && typeof MutationObserver !== "undefined") {
        window.__langObserverInstalled = true;
        window.__translatingDom = false;
        const obs = new MutationObserver(() => {
          if (window.__translatingDom) return;
          if ((window.__platformLang || "uz") === "uz") return;
          window.__translatingDom = true;
          try { translateVisibleUi(window.__platformLang); } catch (e) {}
          window.__translatingDom = false;
          scheduleLiveDomTranslation(window.__platformLang);
        });
        obs.observe(document.body, { childList: true, subtree: true });
      }
      const cards = document.querySelectorAll("#mainSectionCardsGrid > button");
      if (cards[0]) {
        const sp = cards[0].querySelectorAll("span");
        const h2 = cards[0].querySelector("h2");
        const p = cards[0].querySelector("p");
        if (sp[0]) sp[0].textContent = t.card1Badge;
        if (h2) h2.textContent = t.card1Title;
        if (p) p.textContent = t.card1Desc;
        if (sp[1]) sp[1].textContent = t.card1Cta;
      }
      if (cards[1]) {
        const sp = cards[1].querySelectorAll("span");
        const h2 = cards[1].querySelector("h2");
        const p = cards[1].querySelector("p");
        if (sp[0]) sp[0].textContent = t.card2Badge;
        if (h2) h2.textContent = t.card2Title;
        if (p) p.textContent = t.card2Desc;
        if (sp[1]) sp[1].textContent = t.card2Cta;
      }
      if (cards[2]) {
        const sp = cards[2].querySelectorAll("span");
        const h2 = cards[2].querySelector("h2");
        const p = cards[2].querySelector("p");
        if (sp[0]) sp[0].textContent = t.card3Badge;
        if (h2) h2.textContent = t.card3Title;
        if (p) p.textContent = t.card3Desc;
        if (sp[1]) sp[1].textContent = t.card3Cta;
      }
      if (safeLang !== "uz") {
        scheduleLiveDomTranslation(safeLang);
      }
    }

    function changePlatformLanguage(lang) {
      applyPlatformLanguage(lang);
      try {
        if (typeof renderDiagnosticQuestions === "function") renderDiagnosticQuestions();
        if (typeof renderAbituriyentQuestions === "function") renderAbituriyentQuestions();
        if (typeof renderContestQuestions === "function") renderContestQuestions();
      } catch (e) {}
    }

    document.addEventListener("DOMContentLoaded", () => {
      loadInitialPlatformState();
      populateDropdowns();
      syncSchoolSelection();
      setRankingFilter(state.rankingFilter || "all");
      setRegionalSortKey(state.regionalSortKey || "overall");
      renderContestTeams();
      setLabTab(state.labTab || "vocab");
      updateZuhraHeader();
      goToStep(1);
      // Apply selected language AFTER initial Uzbek render so nothing overwrites it
      try {
        const qp = new URLSearchParams(window.location.search).get("lang");
        const saved = localStorage.getItem("karmana_lang");
        const serverLang = window.__platformLang;
        const initLang = (qp && SUPPORTED_WEB_LANGS.includes(qp))
          ? qp
          : (SUPPORTED_WEB_LANGS.includes(serverLang))
            ? serverLang
            : (saved && SUPPORTED_WEB_LANGS.includes(saved) ? saved : "uz");
        applyPlatformLanguage(initLang);
      } catch (e) {}
    });
  
    /* === ZUHRA AI ROBOT ANIMATION & INTERACTION ENGINE === */
    const AI_ROBOT_I18N = {
      uz: {
        title: "Zuhra AI tizimi ishga tushmoqda",
        steps: [
          "Neyron tahlil moduli faollashmoqda...",
          "33 maktab va 13 fan generatori ulanmoqda...",
          "Xush kelibsiz! Bugun rekord natija ko‘rsatamiz 🚀"
        ],
        enter: "Platformaga kirish →",
        tipBtn: "✨ Maslahat",
        replayBtn: "🎬 Intro",
        confettiBtn: "🎉 Tabrik",
        greeting: "Salom! Men Zuhra AI robotman. Har bir savolda sizni qo‘llab-quvvatlayman va natijangizni tahlil qilaman!",
        langChanged: "Til yangilandi! Men shu tilda yordam berishga tayyorman 🌍",
        finishCelebration: "Ajoyib natija! Testni muvaffaqiyatli yakunladingiz 🎉",
        tips: [
          "Murakkab savoldan qo‘rqmang — avval shartdagi raqam va kalit so‘zlarni ajrating.",
          "Vaqt boshqaruvi muhim: oson savollarni tez yechib, murakkablariga ko‘proq vaqt qoldiring.",
          "Har kuni atigi 15 daqiqa mashq qilish natijangizni 30% gacha oshirishi mumkin!",
          "Xato qilish — bu o‘rganishning eng tezkor yo‘li. Har bir xato sizni kuchliroq qiladi!"
        ]
      },
      en: {
        title: "Zuhra AI is booting up",
        steps: [
          "Activating neural analysis core...",
          "Connecting 33 schools & 13 subject engines...",
          "Welcome! Ready to break your record today 🚀"
        ],
        enter: "Enter Platform →",
        tipBtn: "✨ AI Tip",
        replayBtn: "🎬 Intro",
        confettiBtn: "🎉 Celebrate",
        greeting: "Hi! I am Zuhra AI Robot. I guide you through every test and analyze your performance!",
        langChanged: "Language updated! I'm ready to assist you in English 🌍",
        finishCelebration: "Awesome job! Test completed successfully 🎉",
        tips: [
          "Don't fear tough questions — highlight numbers and keywords first.",
          "Solve easy questions quickly to save time for harder ones.",
          "Just 15 minutes of daily practice can boost your score significantly!",
          "Every mistake is data for growth. Keep pushing forward!"
        ]
      },
      de: {
        title: "Zuhra AI wird gestartet",
        steps: [
          "Neuronales Analysemodul wird aktiviert...",
          "33 Schulen & 13 Fachmodule werden verbunden...",
          "Willkommen! Bereit für ein Top-Ergebnis 🚀"
        ],
        enter: "Plattform öffnen →",
        tipBtn: "✨ Tipp",
        replayBtn: "🎬 Intro",
        confettiBtn: "🎉 Feiern",
        greeting: "Hallo! Ich bin der Zuhra AI Roboter. Ich begleite dich durch jeden Test!",
        langChanged: "Sprache geändert! Ich helfe dir jetzt auf Deutsch 🌍",
        finishCelebration: "Großartig! Test erfolgreich abgeschlossen 🎉",
        tips: [
          "Markiere bei schwierigen Aufgaben zuerst Zahlen und Schlüsselwörter.",
          "Löse leichte Fragen schnell, um mehr Zeit für komplexe zu haben.",
          "15 Minuten tägliches Üben machen einen großen Unterschied!",
          "Jeder Fehler hilft dir, schneller zu lernen."
        ]
      },
      fr: {
        title: "Zuhra AI démarre",
        steps: [
          "Activation du noyau d'analyse neuronale...",
          "Connexion des 33 écoles et 13 matières...",
          "Bienvenue ! Prêt pour un score record 🚀"
        ],
        enter: "Entrer →",
        tipBtn: "✨ Conseil",
        replayBtn: "🎬 Intro",
        confettiBtn: "🎉 Fêter",
        greeting: "Salut ! Je suis le robot Zuhra AI. Je t'accompagne dans chaque test !",
        langChanged: "Langue mise à jour ! Je t'aide en français 🌍",
        finishCelebration: "Bravo ! Test terminé avec succès 🎉",
        tips: [
          "Repère d'abord les chiffres et mots-clés dans l'énoncé.",
          "Traite vite les questions simples pour garder du temps.",
          "15 minutes d'entraînement par jour suffisent pour progresser vite !",
          "Chaque erreur est une étape vers la réussite."
        ]
      },
      ru: {
        title: "Zuhra AI запускается",
        steps: [
          "Активация нейронного ядра анализа...",
          "Подключение 33 школ и 13 предметов...",
          "Добро пожаловать! Готовы к рекорду 🚀"
        ],
        enter: "Войти на платформу →",
        tipBtn: "✨ Совет",
        replayBtn: "🎬 Интро",
        confettiBtn: "🎉 Салют",
        greeting: "Привет! Я робот Zuhra AI. Помогаю решать тесты и анализирую ваши результаты!",
        langChanged: "Язык обновлён! Готов помогать на русском 🌍",
        finishCelebration: "Отличный результат! Тест успешно завершён 🎉",
        tips: [
          "В сложных задачах сначала выделяйте числа и ключевые слова.",
          "Быстро решайте лёгкие вопросы, чтобы оставить время на сложные.",
          "Всего 15 минут практики в день заметно повышают балл!",
          "Ошибки — это самый быстрый способ научиться."
        ]
      },
      tr: {
        title: "Zuhra AI başlatılıyor",
        steps: [
          "Sinirsel analiz çekirdeği aktif ediliyor...",
          "33 okul ve 13 ders modülü bağlanıyor...",
          "Hoş geldiniz! Bugün rekor kırıyoruz 🚀"
        ],
        enter: "Platforma gir →",
        tipBtn: "✨ İpucu",
        replayBtn: "🎬 Intro",
        confettiBtn: "🎉 Kutla",
        greeting: "Merhaba! Ben Zuhra AI robotuyum. Her testte yanındayım!",
        langChanged: "Dil güncellendi! Türkçe yardımcı olmaya hazırım 🌍",
        finishCelebration: "Harika! Test başarıyla tamamlandı 🎉",
        tips: [
          "Zor sorularda önce sayıları ve anahtar kelimeleri belirle.",
          "Kolay soruları hızlı çöz, zorlara zaman ayır.",
          "Günde sadece 15 dakika çalışmak büyük fark yaratır!",
          "Her hata öğrenmenin en hızlı yoludur."
        ]
      }
    };

    const AI_EXTRA_LABELS = {
      uz: { soundOn: "🔊 Ovoz: Yoqilgan", soundOff: "🔇 Ovoz: O'chiq", speakBtn: "🗣 Gapir" },
      en: { soundOn: "🔊 Sound: On", soundOff: "🔇 Sound: Off", speakBtn: "🗣 Speak" },
      de: { soundOn: "🔊 Ton: An", soundOff: "🔇 Ton: Aus", speakBtn: "🗣 Sprechen" },
      fr: { soundOn: "🔊 Son: Activé", soundOff: "🔇 Son: Coupé", speakBtn: "🗣 Parler" },
      ru: { soundOn: "🔊 Звук: Вкл", soundOff: "🔇 Звук: Выкл", speakBtn: "🗣 Говорить" },
      tr: { soundOn: "🔊 Ses: Açık", soundOff: "🔇 Ses: Kapalı", speakBtn: "🗣 Konuş" }
    };

    function _aiCurrentLang() {
      if (window.__platformLang && AI_ROBOT_I18N[window.__platformLang]) return window.__platformLang;
      const sel = document.getElementById("platformLangSelect");
      if (sel && sel.value && AI_ROBOT_I18N[sel.value]) return sel.value;
      try {
        const qp = new URLSearchParams(window.location.search).get("lang");
        if (qp && AI_ROBOT_I18N[qp]) return qp;
      } catch (e) {}
      try {
        const saved = localStorage.getItem("karmana_lang");
        if (saved && AI_ROBOT_I18N[saved]) return saved;
      } catch (e) {}
      return "uz";
    }

    function _aiApplyRobotLabels() {
      const lang = _aiCurrentLang();
      const d = AI_ROBOT_I18N[lang];
      const ex = AI_EXTRA_LABELS[lang] || AI_EXTRA_LABELS.en;
      const t = document.getElementById("aiBootTitle");
      const sub = document.getElementById("aiBootSubtitle");
      const e = document.getElementById("aiBootEnterBtn");
      const b1 = document.getElementById("aiBtnTip");
      const b2 = document.getElementById("aiBtnReplay");
      const b3 = document.getElementById("aiBtnConfetti");
      const b4 = document.getElementById("aiBtnSpeak");
      const sToggle = document.getElementById("aiBootSoundToggle");
      const speechEl = document.getElementById("aiRobotSpeech");
      if (t) t.textContent = d.title;
      if (sub && !sub.dataset.booting) sub.textContent = d.steps[0];
      if (e) e.textContent = d.enter;
      if (b1) b1.textContent = d.tipBtn;
      if (b2) b2.textContent = d.replayBtn;
      if (b3) b3.textContent = d.confettiBtn;
      if (b4) b4.textContent = ex.speakBtn;
      if (sToggle && typeof aiSoundEngine !== "undefined") {
        sToggle.textContent = aiSoundEngine.isEnabled() ? ex.soundOn : ex.soundOff;
      }
      if (speechEl && !speechEl.dataset.custom) speechEl.textContent = d.greeting;
    }

    let _aiTypingTimer = null;
    function aiRobotSay(msg) {
      const el = document.getElementById("aiRobotSpeech");
      if (!el) return;
      if (_aiTypingTimer) clearInterval(_aiTypingTimer);
      el.textContent = "";
      let idx = 0;
      _aiTypingTimer = setInterval(() => {
        idx += 2;
        el.textContent = msg.slice(0, idx);
        if (idx >= msg.length) {
          el.textContent = msg;
          clearInterval(_aiTypingTimer);
          _aiTypingTimer = null;
        }
      }, 22);
    }

    let _aiToastTimer = null;
    function aiRobotToast(msg) {
      const toast = document.getElementById("aiRobotToast");
      const fab = document.getElementById("aiRobotFab");
      if (!toast) return;
      toast.textContent = msg;
      toast.classList.remove("hidden");
      if (fab) {
        fab.classList.remove("ai-excited");
        void fab.offsetWidth;
        fab.classList.add("ai-excited");
      }
      if (_aiToastTimer) clearTimeout(_aiToastTimer);
      _aiToastTimer = setTimeout(() => toast.classList.add("hidden"), 3200);
    }

    function launchAiConfetti() {
      const canvas = document.getElementById("aiConfettiCanvas");
      if (!canvas) return;
      const ctx = canvas.getContext("2d");
      canvas.width = window.innerWidth;
      canvas.height = window.innerHeight;
      const colors = ["#22d3ee", "#38bdf8", "#818cf8", "#facc15", "#34d399", "#fb7185"];
      const pieces = Array.from({ length: 85 }, () => ({
        x: Math.random() * canvas.width,
        y: -20 - Math.random() * 140,
        r: 4 + Math.random() * 5,
        vx: -2.2 + Math.random() * 4.4,
        vy: 3.2 + Math.random() * 4.5,
        rot: Math.random() * Math.PI * 2,
        vr: -0.15 + Math.random() * 0.3,
        c: colors[Math.floor(Math.random() * colors.length)]
      }));
      let frames = 0;
      function draw() {
        frames++;
        ctx.clearRect(0, 0, canvas.width, canvas.height);
        for (const p of pieces) {
          p.x += p.vx;
          p.y += p.vy;
          p.rot += p.vr;
          ctx.save();
          ctx.translate(p.x, p.y);
          ctx.rotate(p.rot);
          ctx.fillStyle = p.c;
          ctx.fillRect(-p.r, -p.r * 0.5, p.r * 2, p.r);
          ctx.restore();
        }
        if (frames < 115) {
          requestAnimationFrame(draw);
        } else {
          ctx.clearRect(0, 0, canvas.width, canvas.height);
        }
      }
      requestAnimationFrame(draw);
    }

    let _aiNeuralRaf = null;
    function startAiNeuralCanvas() {
      const canvas = document.getElementById("aiNeuralCanvas");
      if (!canvas) return;
      const ctx = canvas.getContext("2d");
      const resize = () => {
        canvas.width = window.innerWidth;
        canvas.height = window.innerHeight;
      };
      resize();
      const W = () => canvas.width;
      const H = () => canvas.height;
      const stars = Array.from({ length: 130 }, () => ({
        x: (Math.random() - 0.5) * W() * 1.4,
        y: (Math.random() - 0.5) * H() * 1.4,
        z: Math.random() * 900 + 80
      }));
      const nodes = Array.from({ length: 34 }, () => ({
        x: Math.random() * W(),
        y: Math.random() * H(),
        vx: -0.75 + Math.random() * 1.5,
        vy: -0.75 + Math.random() * 1.5,
        r: 1.6 + Math.random() * 2.4
      }));
      let tick = 0;
      const rings = [];

      function frame() {
        const overlay = document.getElementById("aiBootOverlay");
        if (!overlay || overlay.classList.contains("ai-boot-hidden")) {
          _aiNeuralRaf = null;
          return;
        }
        tick++;
        const cw = W(), ch = H();
        const cx = cw * 0.5, cy = ch * 0.42;

        // Motion trail clear for cinematic warp streaks
        ctx.fillStyle = "rgba(3, 8, 24, 0.34)";
        ctx.fillRect(0, 0, cw, ch);

        // 1. Warp-speed star tunnel
        for (const s of stars) {
          const prevZ = s.z;
          s.z -= 16;
          if (s.z <= 25) {
            s.x = (Math.random() - 0.5) * cw * 1.4;
            s.y = (Math.random() - 0.5) * ch * 1.4;
            s.z = 950;
            continue;
          }
          const k = 320 / s.z;
          const pk = 320 / prevZ;
          const px = cx + s.x * pk;
          const py = cy + s.y * pk;
          const x = cx + s.x * k;
          const y = cy + s.y * k;
          const alpha = Math.min(1, (1 - s.z / 950) * 1.25);
          ctx.beginPath();
          ctx.moveTo(px, py);
          ctx.lineTo(x, y);
          ctx.strokeStyle = (s.z < 360)
            ? "rgba(167, 139, 250, " + alpha.toFixed(2) + ")"
            : "rgba(34, 211, 238, " + alpha.toFixed(2) + ")";
          ctx.lineWidth = Math.max(0.8, (1 - s.z / 950) * 3.1);
          ctx.stroke();
        }

        // 2. Expanding holographic shockwave rings
        if (tick % 38 === 1) {
          rings.push({ r: 32, alpha: 0.72, color: tick % 76 === 1 ? "34,211,238" : "129,140,248" });
        }
        for (let i = rings.length - 1; i >= 0; i--) {
          const rg = rings[i];
          rg.r += 7.2;
          rg.alpha -= 0.011;
          if (rg.alpha <= 0) { rings.splice(i, 1); continue; }
          ctx.beginPath();
          ctx.arc(cx, cy, rg.r, 0, Math.PI * 2);
          ctx.strokeStyle = "rgba(" + rg.color + ", " + rg.alpha.toFixed(2) + ")";
          ctx.lineWidth = 2;
          ctx.stroke();
        }

        // 3. Neural constellation web
        for (let i = 0; i < nodes.length; i++) {
          const a = nodes[i];
          a.x += a.vx; a.y += a.vy;
          if (a.x < 0 || a.x > cw) a.vx *= -1;
          if (a.y < 0 || a.y > ch) a.vy *= -1;
          ctx.beginPath();
          ctx.arc(a.x, a.y, a.r, 0, Math.PI * 2);
          ctx.fillStyle = "rgba(56, 189, 248, 0.9)";
          ctx.fill();
          for (let j = i + 1; j < nodes.length; j++) {
            const b = nodes[j];
            const dist = Math.hypot(a.x - b.x, a.y - b.y);
            if (dist < 130) {
              ctx.beginPath();
              ctx.moveTo(a.x, a.y);
              ctx.lineTo(b.x, b.y);
              ctx.strokeStyle = "rgba(99, 102, 241, " + ((1 - dist / 130) * 0.36).toFixed(2) + ")";
              ctx.lineWidth = 1;
              ctx.stroke();
            }
          }
        }

        _aiNeuralRaf = requestAnimationFrame(frame);
      }
      if (_aiNeuralRaf) cancelAnimationFrame(_aiNeuralRaf);
      _aiNeuralRaf = requestAnimationFrame(frame);
    }

    let _aiBootTimer = null;
    function runAiBootSequence(forceShow) {
      const overlay = document.getElementById("aiBootOverlay");
      const fill = document.getElementById("aiBootProgressFill");
      const sub = document.getElementById("aiBootSubtitle");
      if (!overlay) return;
      _aiApplyRobotLabels();
      const d = AI_ROBOT_I18N[_aiCurrentLang()];
      // Kinetic cyber-decrypt title effect
      const titleEl = document.getElementById("aiBootTitle");
      if (titleEl && d.title) {
        const target = d.title;
        const glyphs = "01XZ#@*<>+";
        let frameIdx = 0;
        const decTimer = setInterval(() => {
          let out = "";
          for (let i = 0; i < target.length; i++) {
            if (target[i] === " " || i < frameIdx) out += target[i];
            else out += glyphs[Math.floor(Math.random() * glyphs.length)];
          }
          titleEl.textContent = out;
          frameIdx += 2;
          if (frameIdx > target.length + 2) {
            titleEl.textContent = target;
            clearInterval(decTimer);
          }
        }, 32);
      }
      overlay.classList.remove("ai-boot-hidden");
      startAiNeuralCanvas();
      if (_aiBootTimer) clearInterval(_aiBootTimer);
      let pct = 0;
      if (fill) fill.style.width = "0%";
      if (sub) sub.textContent = d.steps[0];
      _aiBootTimer = setInterval(() => {
        pct += 4;
        if (fill) fill.style.width = Math.min(pct, 100) + "%";
        if (sub) {
          if (pct < 38) sub.textContent = d.steps[0];
          else if (pct < 78) sub.textContent = d.steps[1];
          else sub.textContent = d.steps[2];
        }
        if (pct >= 100) {
          clearInterval(_aiBootTimer);
          _aiBootTimer = null;
          if (!forceShow) {
            setTimeout(dismissAiBoot, 520);
          } else {
            setTimeout(dismissAiBoot, 700);
          }
        }
      }, 95);
    }

    function dismissAiBoot() {
      const overlay = document.getElementById("aiBootOverlay");
      if (overlay) overlay.classList.add("ai-boot-hidden");
      if (_aiBootTimer) {
        clearInterval(_aiBootTimer);
        _aiBootTimer = null;
      }
    }

    function initAiRobotExperience() {
      try {
        _aiApplyRobotLabels();

        // Eye tracking for both Hero & Floating Robot
        const trackEyes = (clientX, clientY) => {
          const dx = (clientX / Math.max(window.innerWidth, 1) - 0.5) * 2;
          const dy = (clientY / Math.max(window.innerHeight, 1) - 0.5) * 2;
          document.querySelectorAll(".ai-pupil, .ai-glint").forEach((el) => {
            const cx = parseFloat(el.getAttribute("data-cx") || "0");
            const cy = parseFloat(el.getAttribute("data-cy") || "0");
            el.setAttribute("cx", (cx + dx * 3.2).toFixed(1));
            el.setAttribute("cy", (cy + dy * 2.5).toFixed(1));
          });
        };
        window.addEventListener("mousemove", (e) => trackEyes(e.clientX, e.clientY), { passive: true });
        window.addEventListener("touchmove", (e) => {
          if (e.touches && e.touches[0]) trackEyes(e.touches[0].clientX, e.touches[0].clientY);
        }, { passive: true });

        const enterBtn = document.getElementById("aiBootEnterBtn");
        if (enterBtn) enterBtn.addEventListener("click", () => {
          dismissAiBoot();
          aiRobotToast(AI_ROBOT_I18N[_aiCurrentLang()].greeting.slice(0, 56) + "...");
        });

        const fab = document.getElementById("aiRobotFab");
        const bubble = document.getElementById("aiRobotBubble");
        const closeBtn = document.getElementById("aiBubbleCloseBtn");
        const tipBtn = document.getElementById("aiBtnTip");
        const replayBtn = document.getElementById("aiBtnReplay");
        const confettiBtn = document.getElementById("aiBtnConfetti");

        if (fab && bubble) {
          fab.addEventListener("click", () => {
            const willOpen = bubble.classList.contains("hidden");
            bubble.classList.toggle("hidden");
            fab.classList.remove("ai-excited");
            void fab.offsetWidth;
            fab.classList.add("ai-excited");
            if (willOpen) {
              _aiApplyRobotLabels();
              aiRobotSay(AI_ROBOT_I18N[_aiCurrentLang()].greeting);
            }
          });
        }
        if (closeBtn && bubble) {
          closeBtn.addEventListener("click", () => bubble.classList.add("hidden"));
        }
        if (tipBtn) {
          tipBtn.addEventListener("click", () => {
            const tips = AI_ROBOT_I18N[_aiCurrentLang()].tips;
            aiRobotSay(tips[Math.floor(Math.random() * tips.length)]);
          });
        }
        if (replayBtn) {
          replayBtn.addEventListener("click", () => {
            if (bubble) bubble.classList.add("hidden");
            runAiBootSequence(true);
          });
        }
        if (confettiBtn) {
          confettiBtn.addEventListener("click", () => {
            launchAiConfetti();
            aiRobotToast(AI_ROBOT_I18N[_aiCurrentLang()].finishCelebration);
          });
        }

        // React to language selector change
        const langSel = document.getElementById("platformLangSelect");
        if (langSel) {
          langSel.addEventListener("change", () => {
            setTimeout(() => {
              const newLang = langSel.value || _aiCurrentLang();
              window.__platformLang = newLang;
              _aiApplyRobotLabels();
              aiRobotToast(AI_ROBOT_I18N[newLang].langChanged);
              aiSoundEngine.speak(AI_ROBOT_I18N[newLang].langChanged, newLang);
            }, 120);
          });
        }

        // React when user finishes a test (buttons containing Yakunlash / Finish)
        document.addEventListener("click", (e) => {
          const btn = e.target && e.target.closest ? e.target.closest("button") : null;
          if (!btn) return;
          const id = (btn.id || "").toLowerCase();
          if (id.includes("finish") || id.includes("submit")) {
            launchAiConfetti();
            aiRobotToast(AI_ROBOT_I18N[_aiCurrentLang()].finishCelebration);
          }
        }, true);

        // Apply registered Telegram bot profile automatically (hide redundant Name/School/Role fields)
        try {
          const bp = window.__tgBotProfile;
          if (bp && (bp.name || bp.role || bp.school)) {
            if (bp.school) {
              const sEl = document.getElementById("wfSchoolSelect");
              if (sEl) sEl.value = String(bp.school);
              state.schoolId = Number(bp.school) || state.schoolId;
            }
            if (bp.role) {
              const rEl = document.getElementById("wfRoleSelect");
              if (rEl) rEl.value = String(bp.role);
              state.role = String(bp.role);
              if (typeof syncRoleSelection === "function") syncRoleSelection(false);
            }
            if (bp.name) {
              const nEl = document.getElementById("wfNameInput");
              if (nEl) nEl.value = String(bp.name);
              state.userName = String(bp.name);
            }
            const sWrap = document.getElementById("wfSchoolSelect")?.parentElement;
            if (sWrap) sWrap.classList.add("hidden");
            const rWrap = document.getElementById("wfRoleFieldWrap");
            if (rWrap) rWrap.classList.add("hidden");
            const nWrap = document.getElementById("wfNameFieldWrap");
            if (nWrap) nWrap.classList.add("hidden");
            const badge = document.getElementById("wfBotProfileBadge");
            if (badge) {
              badge.textContent = `👤 ${bp.name || "Foydalanuvchi"} · ${bp.school || ""}-maktab · ${bp.role || ""} (botdan avtomatik ulandi)`;
              badge.classList.remove("hidden");
            }
          }
        } catch (err) {}

        // Returning users skip full boot overlay for instant load
        try {
          if (localStorage.getItem(STORAGE_KEYS.SEEN_BOOT) === "1") {
            dismissAiBoot();
          } else {
            localStorage.setItem(STORAGE_KEYS.SEEN_BOOT, "1");
            runAiBootSequence(false);
          }
        } catch (err) {
          runAiBootSequence(false);
        }

        // Restore in-progress diagnostic answers if user reloaded accidentally
        try {
          const savedRaw = localStorage.getItem(STORAGE_KEYS.DIAG_AUTOSAVE);
          if (savedRaw) {
            const saved = JSON.parse(savedRaw);
            if (saved && Array.isArray(saved.diagQuestions) && saved.diagQuestions.length > 0) {
              Object.assign(state, {
                schoolId: saved.schoolId || state.schoolId,
                role: saved.role || state.role,
                userName: saved.userName || state.userName,
                grade: saved.grade || state.grade,
                age: saved.age || state.age,
                category: saved.category || state.category,
                experience: saved.experience || state.experience,
                subject: saved.subject || state.subject,
                diagQuestions: saved.diagQuestions,
                diagAnswers: saved.diagAnswers || {},
                diagSubmitted: false
              });
              renderQuestionCards("diagQuestionsContainer", state.diagQuestions, state.diagAnswers, false, "diag");
              updateDiagCounter();
              startDiagTimer(saved.startedAt || Date.now());
              goToStep(3);
              showToast("Yakunlanmagan testingiz tiklandi!");
            }
          }
        } catch (err) {}
      } catch (err) {
        dismissAiBoot();
      }
    }

    document.addEventListener("DOMContentLoaded", () => {
      setTimeout(initAiRobotExperience, 40);
    });

  
    /* === aiSoundEngine: WEB AUDIO SCI-FI SFX + WEB SPEECH VOICE + 3D PARALLAX === */
    const aiSoundEngine = (() => {
      let enabled = true;
      try {
        const saved = localStorage.getItem("karmana_ai_sound");
        if (saved === "0") enabled = false;
      } catch (e) {}

      let ctx = null;
      function ensureCtx() {
        try {
          if (!enabled) return null;
          const AudioCtx = window.AudioContext || window.webkitAudioContext;
          if (!AudioCtx) return null;
          if (!ctx) ctx = new AudioCtx();
          if (ctx.state === "suspended") ctx.resume().catch(() => {});
          return ctx;
        } catch (e) {
          return null;
        }
      }

      function tone(freqStart, freqEnd, dur, type, vol, delay) {
        const ac = ensureCtx();
        if (!ac) return;
        try {
          const t0 = ac.currentTime + (delay || 0);
          const osc = ac.createOscillator();
          const gain = ac.createGain();
          osc.type = type || "sine";
          osc.frequency.setValueAtTime(freqStart, t0);
          if (freqEnd && freqEnd !== freqStart) {
            osc.frequency.exponentialRampToValueAtTime(Math.max(40, freqEnd), t0 + dur);
          }
          gain.gain.setValueAtTime(0.0001, t0);
          gain.gain.linearRampToValueAtTime(vol || 0.08, t0 + 0.02);
          gain.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
          osc.connect(gain);
          gain.connect(ac.destination);
          osc.start(t0);
          osc.stop(t0 + dur + 0.03);
        } catch (e) {}
      }

      function boot() {
        tone(180, 620, 0.28, "sawtooth", 0.035, 0);
        tone(440, 880, 0.24, "sine", 0.06, 0.14);
        tone(660, 1180, 0.28, "triangle", 0.055, 0.28);
      }
      function click() {
        tone(520, 780, 0.07, "sine", 0.045, 0);
      }
      function correct() {
        tone(523.25, 523.25, 0.11, "triangle", 0.065, 0);
        tone(659.25, 659.25, 0.12, "triangle", 0.065, 0.09);
        tone(783.99, 1046.5, 0.22, "sine", 0.07, 0.18);
      }
      function wrong() {
        tone(290, 210, 0.14, "sawtooth", 0.04, 0);
        tone(220, 150, 0.2, "sawtooth", 0.04, 0.11);
      }
      function celebrate() {
        const notes = [523.25, 659.25, 783.99, 1046.5, 1318.5];
        notes.forEach((n, i) => tone(n, n, 0.22, "triangle", 0.06, i * 0.075));
      }

      const VOICE_LOCALE_MAP = {
        uz: "uz-UZ",
        en: "en-US",
        de: "de-DE",
        fr: "fr-FR",
        ru: "ru-RU",
        tr: "tr-TR"
      };

      let _audioEl = null;
      let _voicesLoaded = [];
      if ("speechSynthesis" in window) {
        try {
          _voicesLoaded = window.speechSynthesis.getVoices() || [];
          window.speechSynthesis.onvoiceschanged = () => {
            try { _voicesLoaded = window.speechSynthesis.getVoices() || []; } catch (e) {}
          };
        } catch (e) {}
      }

      function _fallbackSpeechSynthesis(clean, lang) {
        if (!("speechSynthesis" in window)) return;
        try {
          window.speechSynthesis.cancel();
          const u = new SpeechSynthesisUtterance(clean);
          const wanted = VOICE_LOCALE_MAP[lang] || "en-US";
          const prefix = wanted.slice(0, 2).toLowerCase();
          u.lang = wanted;
          u.rate = 1.02;
          u.pitch = 1.06;
          const voices = (_voicesLoaded && _voicesLoaded.length)
            ? _voicesLoaded
            : (window.speechSynthesis.getVoices() || []);
          const exact = voices.find((v) => (v.lang || "").toLowerCase().startsWith(prefix));
          if (exact) {
            u.voice = exact;
            window.speechSynthesis.speak(u);
          } else if (lang === "uz") {
            // Uzbek fallback only if server TTS is unreachable
            const trV = voices.find((v) => (v.lang || "").toLowerCase().startsWith("tr"));
            if (trV) { u.voice = trV; window.speechSynthesis.speak(u); }
          }
          // For en/de/fr/tr/ru, do NOT blindly speak with a mismatched OS voice if exact isn't present
        } catch (e) {}
      }

      function speak(text, forcedLang) {
        if (!enabled) return;
        try {
          const lang = (forcedLang && VOICE_LOCALE_MAP[forcedLang])
            ? forcedLang
            : ((typeof _aiCurrentLang === "function") ? _aiCurrentLang() : "uz");
          const clean = String(text || "")
            .replace(/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/gu, "")
            .replace(/\s+/g, " ")
            .trim()
            .slice(0, 185);
          if (!clean) return;

          if (!_audioEl) {
            _audioEl = new Audio();
            _audioEl.preload = "auto";
          } else {
            try { _audioEl.pause(); } catch (e) {}
          }
          if ("speechSynthesis" in window) {
            try { window.speechSynthesis.cancel(); } catch (e) {}
          }

          const url = "/api/tts?lang=" + encodeURIComponent(lang) + "&text=" + encodeURIComponent(clean);
          _audioEl.src = url;
          _audioEl.volume = 1.0;
          const p = _audioEl.play();
          if (p && typeof p.catch === "function") {
            p.catch(() => _fallbackSpeechSynthesis(clean, lang));
          }
        } catch (e) {}
      }

      function setEnabled(val) {
        enabled = !!val;
        try { localStorage.setItem("karmana_ai_sound", enabled ? "1" : "0"); } catch (e) {}
        if (!enabled && "speechSynthesis" in window) {
          try { window.speechSynthesis.cancel(); } catch (e) {}
        }
        syncButtons();
      }
      function toggle() {
        setEnabled(!enabled);
        if (enabled) click();
      }
      function isEnabled() { return enabled; }

      function syncButtons() {
        const bBoot = document.getElementById("aiBootSoundToggle");
        const bMute = document.getElementById("aiBtnMute");
        const lang = (typeof _aiCurrentLang === "function") ? _aiCurrentLang() : "en";
        const ex = (typeof AI_EXTRA_LABELS !== "undefined" && AI_EXTRA_LABELS[lang]) ? AI_EXTRA_LABELS[lang] : { soundOn: "🔊 Sound: On", soundOff: "🔇 Sound: Off" };
        if (bBoot) bBoot.textContent = enabled ? ex.soundOn : ex.soundOff;
        if (bMute) bMute.textContent = enabled ? "🔊" : "🔇";
      }

      return { boot, click, correct, wrong, celebrate, speak, setEnabled, toggle, isEnabled, syncButtons };
    })();

    let _aiMoodTimer = null;
    function setAiRobotMood(mood, ms) {
      const fab = document.getElementById("aiRobotFab");
      if (!fab) return;
      fab.classList.remove("ai-mood-happy", "ai-mood-oops", "ai-mood-thinking", "ai-mood-celebrate", "ai-excited");
      if (mood && mood !== "idle") {
        void fab.offsetWidth;
        fab.classList.add("ai-mood-" + mood);
      }
      if (_aiMoodTimer) clearTimeout(_aiMoodTimer);
      if (ms && ms > 0) {
        _aiMoodTimer = setTimeout(() => {
          fab.classList.remove("ai-mood-happy", "ai-mood-oops", "ai-mood-thinking", "ai-mood-celebrate");
        }, ms);
      }
    }

    document.addEventListener("DOMContentLoaded", () => {
      setTimeout(() => {
        try {
          aiSoundEngine.syncButtons();

          // 3D parallax tilt for Hero Robot (mouse, touch, and phone gyroscope)
          const tiltEl = document.getElementById("aiHoloTilt");
          const applyTilt = (nx, ny) => {
            if (!tiltEl) return;
            const ry = (nx * 20).toFixed(1);
            const rx = (-ny * 16).toFixed(1);
            tiltEl.style.transform = "rotateY(" + ry + "deg) rotateX(" + rx + "deg)";
          };
          window.addEventListener("mousemove", (e) => {
            applyTilt((e.clientX / Math.max(window.innerWidth, 1) - 0.5) * 2, (e.clientY / Math.max(window.innerHeight, 1) - 0.5) * 2);
          }, { passive: true });
          window.addEventListener("deviceorientation", (e) => {
            if (typeof e.gamma === "number" && typeof e.beta === "number") {
              applyTilt(Math.max(-1, Math.min(1, e.gamma / 30)), Math.max(-1, Math.min(1, (e.beta - 45) / 30)));
            }
          }, { passive: true });

          const bootSoundBtn = document.getElementById("aiBootSoundToggle");
          if (bootSoundBtn) bootSoundBtn.addEventListener("click", () => aiSoundEngine.toggle());

          const muteBtn = document.getElementById("aiBtnMute");
          if (muteBtn) muteBtn.addEventListener("click", () => aiSoundEngine.toggle());

          const speakBtn = document.getElementById("aiBtnSpeak");
          if (speakBtn) {
            speakBtn.addEventListener("click", () => {
              const speechEl = document.getElementById("aiRobotSpeech");
              const msg = (speechEl && speechEl.textContent) || AI_ROBOT_I18N[_aiCurrentLang()].greeting;
              aiSoundEngine.click();
              aiSoundEngine.speak(msg, _aiCurrentLang());
              setAiRobotMood("happy", 1200);
            });
          }

          // Unlock audio + speak welcome greeting on Enter click
          const enterBtn = document.getElementById("aiBootEnterBtn");
          if (enterBtn) {
            enterBtn.addEventListener("click", () => {
              const curLang = _aiCurrentLang();
              aiSoundEngine.boot();
              aiSoundEngine.speak(AI_ROBOT_I18N[curLang].greeting, curLang);
              setAiRobotMood("happy", 1400);
            });
          }

          // Sound + voice reaction on FAB click, Tip, Replay, Confetti
          const fab = document.getElementById("aiRobotFab");
          if (fab) fab.addEventListener("click", () => aiSoundEngine.click());
          const tipBtn = document.getElementById("aiBtnTip");
          if (tipBtn) tipBtn.addEventListener("click", () => {
            aiSoundEngine.click();
            setAiRobotMood("thinking", 1300);
            setTimeout(() => {
              const speechEl = document.getElementById("aiRobotSpeech");
              if (speechEl && speechEl.textContent) aiSoundEngine.speak(speechEl.textContent, _aiCurrentLang());
            }, 300);
          });
          const replayBtn = document.getElementById("aiBtnReplay");
          if (replayBtn) replayBtn.addEventListener("click", () => aiSoundEngine.boot());
          const confettiBtn = document.getElementById("aiBtnConfetti");
          if (confettiBtn) confettiBtn.addEventListener("click", () => {
            aiSoundEngine.celebrate();
            setAiRobotMood("celebrate", 2600);
          });

          // Live sound & mood reactions on test option clicks and finish buttons
          document.addEventListener("click", (e) => {
            const btn = e.target && e.target.closest ? e.target.closest("button") : null;
            if (!btn) return;
            const id = (btn.id || "").toLowerCase();
            if (id.includes("finish") || id.includes("submit")) {
              aiSoundEngine.celebrate();
              setAiRobotMood("celebrate", 3200);
              aiSoundEngine.speak(AI_ROBOT_I18N[_aiCurrentLang()].finishCelebration, _aiCurrentLang());
            } else if (btn.classList && btn.classList.contains("option-card")) {
              aiSoundEngine.click();
              setAiRobotMood("thinking", 700);
            }
          }, true);
        } catch (err) {}
      }, 90);
    });

  
    /* === AUTO BOT INTRO + WORLD TOP-5 EDUCATION SYSTEMS (PISA 2022 OECD) === */
    const AI_BOT_OVERVIEW = {
      uz: {
        aboutBtn: "🤖 Bot haqida",
        worldBtn: "🌍 Dunyo ta'limi",
        scoreLabels: ["Matematika", "Tabiiy fanlar", "O'qish"],
        pisaNote: "Manba: OECD PISA 2022 (OECD o'rtacha: 472 / 485 / 476)",
        spokenIntro: "Assalomu alaykum! Karmana Ta'lim Sifati platformasiga xush kelibsiz. Men Zuhra AI robotman. Bu botda 33 maktab reytingi, 13 fan bo'yicha takrorlanmaydigan testlar, Abituriyent kartasi va 6 tilli jonli tarjima mavjud.",
        fullIntro: "Salom! Men Zuhra AI robotman — Karmana Tumani Ta'lim Sifati Platformasi (2026) yo'lboshchisiman. Afzalliklarimiz: (1) 33 maktab va viloyat reytingi; (2) 13 fan bo'yicha takrorlanmaydigan 113 ta test generatori va SVG diagrammalar; (3) Abituriyent kartasi va OTMga kirish AI tahlili; (4) 6 tilda jonli tarjima va ovozli yordam; (5) Xorijiy 5 yetakchi davlat ta'lim tajribasi."
      },
      en: {
        aboutBtn: "🤖 About Bot",
        worldBtn: "🌍 World Edu",
        scoreLabels: ["Math", "Science", "Reading"],
        pisaNote: "Source: OECD PISA 2022 (OECD avg: 472 / 485 / 476)",
        spokenIntro: "Welcome to the Karmana Education Quality Platform. I am Zuhra AI Robot. Here you get 33-school rankings, 13 subject test engines, an Applicant Card with AI analysis, and 6-language voice support.",
        fullIntro: "Welcome! I am Zuhra AI Robot — your guide to the Karmana District Education Quality Platform (2026). Advantages: (1) 33-school & regional rankings; (2) 113 non-repeating test generators across 13 subjects with SVG diagrams; (3) Applicant Card & AI admission analysis; (4) Live 6-language translation & voice; (5) Top-5 global education systems guide."
      },
      de: {
        aboutBtn: "🤖 Über Bot",
        worldBtn: "🌍 Bildung",
        scoreLabels: ["Mathe", "Naturw.", "Lesen"],
        pisaNote: "Quelle: OECD PISA 2022 (OECD-Schnitt: 472 / 485 / 476)",
        spokenIntro: "Willkommen auf der Karmana Bildungsplattform. Ich bin Zuhra AI. Dich erwarten 33-Schulen-Rankings, 13 Fächer-Tests, KI-Studienanalyse und 6 Sprachen mit Sprachausgabe.",
        fullIntro: "Willkommen! Ich bin Zuhra AI Robot. Vorteile: (1) Rankings von 33 Schulen; (2) 113 Testgeneratoren in 13 Fächern mit SVG-Diagrammen; (3) Bewerberkarte mit KI-Analyse; (4) Live-Übersetzung in 6 Sprachen; (5) Top-5 Bildungssysteme weltweit."
      },
      fr: {
        aboutBtn: "🤖 À propos",
        worldBtn: "🌍 Monde Édu",
        scoreLabels: ["Maths", "Sciences", "Lecture"],
        pisaNote: "Source : OCDE PISA 2022 (moy. OCDE : 472 / 485 / 476)",
        spokenIntro: "Bienvenue sur la plateforme éducative de Karmana. Je suis le robot Zuhra AI. Découvrez les classements de 33 écoles, 13 matières, l'analyse IA et 6 langues avec voix.",
        fullIntro: "Bienvenue ! Je suis Zuhra AI Robot. Nos atouts : (1) Classement de 33 écoles ; (2) 113 générateurs de tests dans 13 matières avec schémas SVG ; (3) Carte candidat et analyse IA ; (4) Traduction vocale en 6 langues ; (5) Guide des 5 meilleurs systèmes éducatifs."
      },
      ru: {
        aboutBtn: "🤖 О боте",
        worldBtn: "🌍 Образ. мира",
        scoreLabels: ["Матем.", "Науки", "Чтение"],
        pisaNote: "Источник: OECD PISA 2022 (среднее: 472 / 485 / 476)",
        spokenIntro: "Добро пожаловать на платформу качества образования Карманы. Я робот Zuhra AI. Здесь есть рейтинг 33 школ, тесты по 13 предметам, карта абитуриента с ИИ-анализом и 6 языков с голосом.",
        fullIntro: "Привет! Я робот Zuhra AI — ваш помощник на платформе Карманы (2026). Преимущества: (1) Рейтинг 33 школ и области; (2) 113 неповторяющихся генераторов тестов по 13 предметам со схемами SVG; (3) Карта абитуриента и ИИ-анализ вузов; (4) Живой перевод на 6 языков и голос; (5) Обзор 5 ведущих систем образования мира."
      },
      tr: {
        aboutBtn: "🤖 Bot Hakkında",
        worldBtn: "🌍 Dünya Eğitimi",
        scoreLabels: ["Matematik", "Fen", "Okuma"],
        pisaNote: "Kaynak: OECD PISA 2022 (OECD ort.: 472 / 485 / 476)",
        spokenIntro: "Karmana Eğitim Kalitesi platformuna hoş geldiniz. Ben Zuhra AI robotuyum. 33 okul sıralaması, 13 ders testi, yapay zeka analizi ve 6 dilde sesli destek sizi bekliyor.",
        fullIntro: "Merhaba! Ben Zuhra AI robotuyum. Avantajlarımız: (1) 33 okul ve bölge sıralaması; (2) 13 derste 113 tekrarlanmayan test ve SVG diyagramları; (3) Başvuru kartı ve yapay zeka üniversite analizi; (4) 6 dilde canlı çeviri ve ses; (5) Dünyanın en iyi 5 eğitim sistemi rehberi."
      }
    };

    const WORLD_EDU_DATA = [
      {
        id: "sg", flag: "🇸🇬", math: 575, sci: 561, read: 543,
        names: { uz: "Singapur", en: "Singapore", de: "Singapur", fr: "Singapour", ru: "Сингапур", tr: "Singapur" },
        system: {
          uz: "Kuchli ustoz saralashi, amaliy matematika va erta qobiliyatni rivojlantirish tizimi.",
          en: "Selective teacher training, mastery-based math, and strong early foundations.",
          de: "Strenge Lehrerauswahl, praxisnahe Mathematik und starke Grundlagen.",
          fr: "Formation exigeante des enseignants, maths appliquées et bases solides.",
          ru: "Строгий отбор педагогов, прикладная математика и сильная базовая школа.",
          tr: "Seçici öğretmen eğitimi, uygulamalı matematik ve güçlü temel eğitim."
        },
        ach: {
          uz: "PISA 2022 da barcha 3 yo'nalishda 1-o'rin; o'quvchilarning 92% i tabiiy fanlarda bazaviy darajadan yuqori.",
          en: "Ranked #1 globally in all 3 PISA 2022 subjects; 92% meet baseline proficiency in science.",
          de: "Platz 1 weltweit in allen 3 PISA-2022-Bereichen; 92% erreichen das Basisniveau in Naturwissenschaften.",
          fr: "N°1 mondial dans les 3 domaines PISA 2022 ; 92% atteignent le niveau de base en sciences.",
          ru: "1-е место в мире по всем 3 предметам PISA 2022; 92% выше базового уровня по естественным наукам.",
          tr: "PISA 2022'de 3 alanda dünya 1.'si; öğrencilerin %92'si fende temel seviyenin üstünde."
        }
      },
      {
        id: "jp", flag: "🇯🇵", math: 536, sci: 547, read: 516,
        names: { uz: "Yaponiya", en: "Japan", de: "Japan", fr: "Japon", ru: "Япония", tr: "Japonya" },
        system: {
          uz: "Intizom, jamoada muammo yechish (lesson study) va mustahkam boshlang'ich ta'lim.",
          en: "Strong discipline, collaborative lesson study, and holistic school culture.",
          de: "Hohe Disziplin, gemeinsames Lernen (Lesson Study) und starke Schulkultur.",
          fr: "Discipline, résolution collective (lesson study) et forte culture scolaire.",
          ru: "Дисциплина, командное решение задач (lesson study) и сильная культура школы.",
          tr: "Disiplin, iş birlikçi ders modeli ve güçlü okul kültürü."
        },
        ach: {
          uz: "Tabiiy fanlarda dunyoda top-3 natija (547 ball) va yuqori savodxonlik darajasi.",
          en: "Top-3 globally in science (547 pts) with consistently high reading literacy.",
          de: "Weltweit Top-3 in Naturwissenschaften (547 Pkt.) und hohe Lesekompetenz.",
          fr: "Top 3 mondial en sciences (547 pts) avec un très haut niveau de lecture.",
          ru: "Топ-3 мира по естественным наукам (547 б.) и стабильно высокая грамотность.",
          tr: "Fen bilimlerinde dünyada ilk 3 (547 puan) ve yüksek okuma başarısı."
        }
      },
      {
        id: "kr", flag: "🇰🇷", math: 527, sci: 528, read: 515,
        names: { uz: "Jan. Koreya", en: "South Korea", de: "Südkorea", fr: "Corée du Sud", ru: "Южная Корея", tr: "Güney Kore" },
        system: {
          uz: "Raqamli darsliklar, yuqori maqsadlilik va kuchli STEM yo'nalishi.",
          en: "Digital-first classrooms, high ambition, and intensive STEM focus.",
          de: "Digitale Klassenräume, hohe Zielstrebigkeit und starker MINT-Fokus.",
          fr: "Classes numériques, forte ambition et accent majeur sur les STEM.",
          ru: "Цифровые классы, высокая мотивация и сильный уклон в STEM.",
          tr: "Dijital sınıflar, yüksek motivasyon ve güçlü STEM odağı."
        },
        ach: {
          uz: "Barcha 3 yo'nalishda 515+ ball va dunyoning eng yuqori oliy ta'lim qamrovlaridan biri.",
          en: "Over 515 pts across all 3 PISA subjects and leading tech-driven education.",
          de: "Über 515 Pkt. in allen 3 Bereichen und führend in digitaler Bildung.",
          fr: "Plus de 515 pts dans les 3 domaines et leader de l'éducation numérique.",
          ru: "Более 515 баллов по всем 3 направлениям и лидерство в цифровом обучении.",
          tr: "3 alanda da 515+ puan ve teknoloji odaklı eğitimde liderlik."
        }
      },
      {
        id: "ee", flag: "🇪🇪", math: 510, sci: 526, read: 511,
        names: { uz: "Estoniya", en: "Estonia", de: "Estland", fr: "Estonie", ru: "Эстония", tr: "Estonya" },
        system: {
          uz: "100% raqamlashtirilgan maktab boshqaruvi, maktab avtonomiyasi va kuchli tenglik.",
          en: "100% digital school governance, teacher autonomy, and equitable access.",
          de: "100% digitale Schulverwaltung, Autonomie und hohe Chancengleichheit.",
          fr: "Gestion scolaire 100% numérique, autonomie et grande équité.",
          ru: "100% цифровизация школ, автономия педагогов и равный доступ к знаниям.",
          tr: "%100 dijital okul yönetimi, özerklik ve güçlü eğitimde eşitlik."
        },
        ach: {
          uz: "Yevropada eng kuchli natijalardan biri (Tabiiy fanlar 526 ball, O'qish 511 ball).",
          en: "Europe's top performer across PISA subjects (Science 526, Reading 511).",
          de: "Spitzenreiter in Europa bei PISA (Naturw. 526, Lesen 511).",
          fr: "Parmi les meilleurs d'Europe (Sciences 526, Lecture 511).",
          ru: "Лидер Европы по PISA (Естественные науки 526, Чтение 511).",
          tr: "Avrupa'da zirvede (Fen 526, Okuma 511)."
        }
      },
      {
        id: "fi", flag: "🇫🇮", math: 484, sci: 511, read: 490,
        names: { uz: "Finlyandiya", en: "Finland", de: "Finnland", fr: "Finlande", ru: "Финляндия", tr: "Finlandiya" },
        system: {
          uz: "Stresssiz o'rganish, formativ baholash va magistr darajali o'qituvchilar.",
          en: "Low-stress learning, formative assessment, and master's-level teachers.",
          de: "Stressarmes Lernen, formatives Feedback und Master-Lehrkräfte.",
          fr: "Apprentissage sans stress, évaluation formative et enseignants diplômés master.",
          ru: "Обучение без стресса, формирующее оценивание и педагоги-магистры.",
          tr: "Stresten uzak öğrenme, biçimlendirici değerlendirme ve yüksek lisanslı öğretmenler."
        },
        ach: {
          uz: "Barcha fanlarda OECD o'rtachasidan yuqori; tabiiy fanlarda 82% bazaviy daraja (511 ball).",
          en: "Above OECD average in all subjects; 82% baseline proficiency in science (511 pts).",
          de: "In allen Fächern über OECD-Schnitt; 82% Basisniveau in Naturwissenschaften (511 Pkt.).",
          fr: "Au-dessus de la moyenne OCDE partout ; 82% niveau de base en sciences (511 pts).",
          ru: "Выше среднего по OECD во всех предметах; 82% выше базы в науках (511 б.).",
          tr: "Tüm alanlarda OECD ortalamasının üstünde; fende %82 temel seviye (511 puan)."
        }
      }
    ];

    let _activeWorldEduId = "sg";
    function _syncWorldEduButtonLabels() {
      const lang = _aiCurrentLang();
      const ov = AI_BOT_OVERVIEW[lang] || AI_BOT_OVERVIEW.en;
      const bAbout = document.getElementById("aiBtnAbout");
      const bWorld = document.getElementById("aiBtnWorld");
      if (bAbout) bAbout.textContent = ov.aboutBtn;
      if (bWorld) bWorld.textContent = ov.worldBtn;
    }

    function renderWorldEduPanel(countryId, speakIt) {
      if (countryId) _activeWorldEduId = countryId;
      const panel = document.getElementById("aiWorldEduPanel");
      const tabs = document.getElementById("aiWorldEduTabs");
      const body = document.getElementById("aiWorldEduBody");
      if (!panel || !tabs || !body) return;
      const lang = _aiCurrentLang();
      const ov = AI_BOT_OVERVIEW[lang] || AI_BOT_OVERVIEW.en;
      panel.classList.remove("hidden");

      tabs.innerHTML = WORLD_EDU_DATA.map((c) => {
        const active = c.id === _activeWorldEduId;
        return '<button type="button" data-we-id="' + c.id + '" class="px-1.5 py-0.5 rounded-md text-[10px] font-bold border transition ' +
          (active ? 'bg-cyan-400 text-slate-950 border-cyan-300' : 'bg-slate-700/80 text-slate-200 border-slate-600 hover:border-cyan-400/50') +
          '">' + c.flag + ' ' + c.names[lang] + '</button>';
      }).join("");

      tabs.querySelectorAll("button[data-we-id]").forEach((btn) => {
        btn.addEventListener("click", () => {
          aiSoundEngine.click();
          renderWorldEduPanel(btn.getAttribute("data-we-id"), true);
        });
      });

      const cur = WORLD_EDU_DATA.find((c) => c.id === _activeWorldEduId) || WORLD_EDU_DATA[0];
      const bar = (label, val, color) => {
        const pct = Math.max(20, Math.min(100, Math.round((val / 600) * 100)));
        return '<div>' +
          '<div class="flex justify-between text-[10px] mb-0.5"><span>' + label + '</span><span class="font-extrabold text-cyan-300">' + val + '</span></div>' +
          '<div class="h-1.5 rounded-full bg-slate-700 overflow-hidden"><div class="h-full rounded-full ' + color + '" style="width:' + pct + '%;transition:width .4s ease"></div></div>' +
          '</div>';
      };

      body.innerHTML =
        '<div class="font-extrabold text-cyan-300 text-xs">' + cur.flag + ' ' + cur.names[lang] + '</div>' +
        '<div class="text-slate-200">' + cur.system[lang] + '</div>' +
        '<div class="space-y-1 my-1">' +
          bar(ov.scoreLabels[0], cur.math, "bg-gradient-to-r from-cyan-400 to-blue-500") +
          bar(ov.scoreLabels[1], cur.sci, "bg-gradient-to-r from-emerald-400 to-cyan-400") +
          bar(ov.scoreLabels[2], cur.read, "bg-gradient-to-r from-violet-400 to-indigo-400") +
        '</div>' +
        '<div class="text-amber-200/95">🏆 ' + cur.ach[lang] + '</div>' +
        '<div class="text-[9px] text-slate-400 pt-0.5">' + ov.pisaNote + '</div>';

      if (speakIt) {
        const spoken = cur.names[lang] + ". " + cur.system[lang] + " " + cur.ach[lang];
        aiSoundEngine.speak(spoken, lang);
        setAiRobotMood("thinking", 1600);
      }
    }

    // Hook auto-greeting + auto-intro after site opens
    let _autoGreetedOnce = false;
    function runAutoWelcomeAndOverview() {
      if (_autoGreetedOnce) return;
      _autoGreetedOnce = true;
      _syncWorldEduButtonLabels();
      const lang = _aiCurrentLang();
      const ov = AI_BOT_OVERVIEW[lang] || AI_BOT_OVERVIEW.en;
      const bubble = document.getElementById("aiRobotBubble");
      const speechEl = document.getElementById("aiRobotSpeech");
      if (bubble) bubble.classList.remove("hidden");
      if (speechEl) speechEl.dataset.custom = "1";
      aiRobotSay(ov.fullIntro);
      aiSoundEngine.speak(ov.spokenIntro, lang);
      setAiRobotMood("happy", 2200);
    }

    document.addEventListener("DOMContentLoaded", () => {
      setTimeout(() => {
        try {
          _syncWorldEduButtonLabels();

          // Update labels whenever language changes
          const langSel = document.getElementById("platformLangSelect");
          if (langSel) {
            langSel.addEventListener("change", () => {
              setTimeout(() => {
                _syncWorldEduButtonLabels();
                const panel = document.getElementById("aiWorldEduPanel");
                if (panel && !panel.classList.contains("hidden")) {
                  renderWorldEduPanel(_activeWorldEduId, false);
                }
                const ov = AI_BOT_OVERVIEW[_aiCurrentLang()] || AI_BOT_OVERVIEW.en;
                const speechEl = document.getElementById("aiRobotSpeech");
                if (speechEl && !document.getElementById("aiRobotBubble").classList.contains("hidden")) {
                  aiRobotSay(ov.fullIntro);
                }
              }, 140);
            });
          }

          // About Bot button
          const bAbout = document.getElementById("aiBtnAbout");
          if (bAbout) {
            bAbout.addEventListener("click", () => {
              const lang = _aiCurrentLang();
              const ov = AI_BOT_OVERVIEW[lang] || AI_BOT_OVERVIEW.en;
              const panel = document.getElementById("aiWorldEduPanel");
              if (panel) panel.classList.add("hidden");
              aiSoundEngine.click();
              aiRobotSay(ov.fullIntro);
              aiSoundEngine.speak(ov.spokenIntro, lang);
              setAiRobotMood("happy", 1500);
            });
          }

          // World Education button
          const bWorld = document.getElementById("aiBtnWorld");
          if (bWorld) {
            bWorld.addEventListener("click", () => {
              const panel = document.getElementById("aiWorldEduPanel");
              aiSoundEngine.click();
              if (panel && !panel.classList.contains("hidden")) {
                panel.classList.add("hidden");
              } else {
                renderWorldEduPanel(_activeWorldEduId, true);
              }
            });
          }

          // Automatically trigger welcome & bot overview right after intro closes OR on Enter button
          const enterBtn = document.getElementById("aiBootEnterBtn");
          if (enterBtn) {
            enterBtn.addEventListener("click", () => {
              setTimeout(runAutoWelcomeAndOverview, 120);
            });
          }
          setTimeout(() => {
            const ovl = document.getElementById("aiBootOverlay");
            if (!ovl || ovl.classList.contains("ai-boot-hidden")) {
              runAutoWelcomeAndOverview();
            }
          }, 3800);

          // If mobile browser blocked autoplay before user gesture, unlock audio on very first tap
          let _unlockedOnce = false;
          document.addEventListener("pointerdown", () => {
            if (_unlockedOnce) return;
            _unlockedOnce = true;
            const ovl = document.getElementById("aiBootOverlay");
            if (ovl && ovl.classList.contains("ai-boot-hidden") && _autoGreetedOnce) return;
          }, { passive: true, once: true });
        } catch (e) {}
      }, 140);
    });

  
    /* === FAN OLIMLARI: 13 SCHOLARS + FULL-BODY 3D + REAL 3D DISCOVERY CANVAS === */
    const SCHOLARS_IMAGES = {"math": "data:image/webp;base64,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", "uzbek": "data:image/webp;base64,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", "history": "data:image/webp;base64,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", "physics": "data:image/webp;base64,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", "chem": "data:image/webp;base64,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", "bio": "data:image/webp;base64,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", "eng": "data:image/webp;base64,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", "geo": "data:image/webp;base64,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", "it": "data:image/webp;base64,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", "rus": "data:image/webp;base64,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", "law": "data:image/webp;base64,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", "music": "data:image/webp;base64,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", "pe": "data:image/webp;base64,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"};
    const SCHOLARS_UI = {
      uz: { open: "👨‍🔬 Fan olimlari", fabBtn: "👨‍🔬 Olimlar", title: "👨‍🔬 Fan olimlari — 3D Galereya", sub: "13 fan asoschilari (to‘liq tana) · 360° aylanuvchi 3D kashfiyot · AI ovozli hikoya", close: "✕ Yopish", discLabel: "3D Kashfiyot modeli", drag: "↔ 360° aylantirish uchun suring", speak: "🔊 Robot o‘qib bersin", stop: "⏹ To‘xtatish" },
      en: { open: "👨‍🔬 Scientists", fabBtn: "👨‍🔬 Scholars", title: "👨‍🔬 Great Scientists — 3D Gallery", sub: "13 subject pioneers (full body) · 360° 3D invention · AI voice story", close: "✕ Close", discLabel: "3D Discovery Model", drag: "↔ Drag to spin 360°", speak: "🔊 Robot Narrate", stop: "⏹ Stop" },
      de: { open: "👨‍🔬 Wissenschaftler", fabBtn: "👨‍🔬 Forscher", title: "👨‍🔬 Große Wissenschaftler — 3D Galerie", sub: "13 Fächer-Pioniere (Ganzkörper) · 360° 3D-Erfindung · KI-Stimme", close: "✕ Schließen", discLabel: "3D-Erfindungsmodell", drag: "↔ Ziehen zum Drehen (360°)", speak: "🔊 Roboter erzählen", stop: "⏹ Stopp" },
      fr: { open: "👨‍🔬 Savants", fabBtn: "👨‍🔬 Savants", title: "👨‍🔬 Grands Savants — Galerie 3D", sub: "13 pionniers (corps entier) · Invention 3D 360° · Voix IA", close: "✕ Fermer", discLabel: "Modèle 3D", drag: "↔ Glisser pour pivoter à 360°", speak: "🔊 Raconter (IA)", stop: "⏹ Arrêter" },
      ru: { open: "👨‍🔬 Учёные", fabBtn: "👨‍🔬 Учёные", title: "👨‍🔬 Великие учёные — 3D Галерея", sub: "13 основателей наук (в полный рост) · 3D модель 360° · Голос ИИ", close: "✕ Закрыть", discLabel: "3D модель открытия", drag: "↔ Тяните, чтобы вращать 360°", speak: "🔊 Озвучить роботом", stop: "⏹ Стоп" },
      tr: { open: "👨‍🔬 Bilim İnsanları", fabBtn: "👨‍🔬 Bilim", title: "👨‍🔬 Bilim İnsanları — 3D Galeri", sub: "13 ders öncüsü (tam boy) · 360° 3D icat · Yapay zeka ses", close: "✕ Kapat", discLabel: "3D Keşif Modeli", drag: "↔ 360° döndürmek için sürükle", speak: "🔊 Robot Anlatsın", stop: "⏹ Durdur" }
    };

    const SCHOLARS_LIST = [
      {
        id: "math", era: "780–850", model: "cube", color: "#22d3ee",
        subj: { uz: "Matematika", en: "Mathematics", de: "Mathematik", fr: "Mathématiques", ru: "Математика", tr: "Matematik" },
        name: { uz: "Muhammad al-Xorazmiy", en: "Muhammad al-Khwarizmi", de: "Muhammad al-Chwarizmi", fr: "Al-Khwârizmî", ru: "Мухаммад аль-Хорезми", tr: "Muhammed el-Harezmi" },
        bio: {
          uz: "Buyuk vatandoshimiz, algebra fanining asoschisi. U tenglamalarni yechishning tizimli usullarini yaratgan va «algoritm» atamasi uning nomidan kelib chiqqan.",
          en: "Father of algebra whose systematic methods for solving equations gave rise to the modern word 'algorithm'.",
          de: "Vater der Algebra, dessen systematische Rechenmethoden den Begriff 'Algorithmus' prägten.",
          fr: "Père de l'algèbre dont le nom a donné naissance au mot 'algorithme'.",
          ru: "Основатель алгебры; от его имени произошло современное понятие «алгоритм».",
          tr: "Cebirin kurucusu; 'algoritma' kelimesi onun adından türemiştir."
        },
        disc: {
          uz: "Kashfiyot: 3D algoritmik tesseract — algebra va hisoblash mantiqining ramzi.",
          en: "Discovery: Algebra & algorithms — symbolized by a 3D rotating tesseract.",
          de: "Entdeckung: Algebra & Algorithmen — 3D-Tesserakt.",
          fr: "Découverte : Algèbre et algorithmes — tesseract 3D.",
          ru: "Открытие: Алгебра и алгоритмы — вращающийся 3D-тессеракт.",
          tr: "Keşif: Cebir ve algoritmalar — 3D dönen küp."
        }
      },
      {
        id: "uzbek", era: "1441–1501", model: "book", color: "#f59e0b",
        subj: { uz: "Ona tili va adabiyot", en: "Native Language & Literature", de: "Muttersprache & Literatur", fr: "Langue et littérature", ru: "Родной язык и литература", tr: "Ana Dil ve Edebiyat" },
        name: { uz: "Alisher Navoiy", en: "Alisher Navoi", de: "Alischer Nawoi", fr: "Alisher Navoï", ru: "Алишер Навои", tr: "Ali Şîr Nevâî" },
        bio: {
          uz: "O'zbek adabiy tilining asoschisi, buyuk shoir va davlat arbobi. Mashhur «Xamsa» asari bilan jahon adabiyotida o'chmas iz qoldirgan.",
          en: "Founder of Uzbek literary language, great poet and statesman, author of the monumental 'Khamsa'.",
          de: "Begründer der usbekischen Literatursprache und Autor des weltberühmten 'Chamsa'.",
          fr: "Fondateur de la langue littéraire ouzbèke et auteur du célèbre « Khamsa ».",
          ru: "Основатель узбекского литературного языка и автор великого «Хамсе».",
          tr: "Özbek edebiyat dilinin kurucusu ve 'Hamse' eserinin büyük şairi."
        },
        disc: {
          uz: "Kashfiyot: «Xamsa» va so'z san'ati — 3D nurli kitob modeli.",
          en: "Discovery: 'Khamsa' & poetic heritage — 3D luminous book.",
          de: "Werk: 'Chamsa' — leuchtendes 3D-Buch.",
          fr: "Œuvre : « Khamsa » — livre lumineux 3D.",
          ru: "Наследие: «Хамсе» — светящаяся 3D-книга.",
          tr: "Eser: 'Hamse' — ışıklı 3D kitap modeli."
        }
      },
      {
        id: "history", era: "1336–1405", model: "rings", color: "#14b8a6",
        subj: { uz: "Tarix", en: "History", de: "Geschichte", fr: "Histoire", ru: "История", tr: "Tarih" },
        name: { uz: "Amir Temur", en: "Amir Timur", de: "Amir Timur", fr: "Amir Timour", ru: "Амир Темур", tr: "Emir Timur" },
        bio: {
          uz: "Buyuk sarkarda, davlat arbobi va ilm-fan homiysi. Uning davrida Samarqandda Temuriylar Renessansi — ilm va me'morchilik gullab-yashnagan.",
          en: "Statesman and patron of science who sparked the Timurid Renaissance in Samarkand.",
          de: "Staatsmann und Förderer der Wissenschaften der Timuriden-Renaissance.",
          fr: "Homme d'État et mécène qui a impulsé la Renaissance timouride à Samarcande.",
          ru: "Государственный деятель и покровитель наук, эпоха Ренессанса Тимуридов.",
          tr: "Bilim ve mimariyi yücelten Timurlu Rönesansı'nın lideri."
        },
        disc: {
          uz: "Meros: Temuriylar Renessansi — 3D oltin astrolab halqalari.",
          en: "Legacy: Timurid Renaissance — 3D golden astrolabe rings.",
          de: "Erbe: Timuriden-Renaissance — 3D-Astrolabium-Ringe.",
          fr: "Héritage : Renaissance timouride — anneaux 3D.",
          ru: "Наследие: Ренессанс Тимуридов — золотые 3D-кольца.",
          tr: "Miras: Timurlu Rönesansı — 3D altın halkalar."
        }
      },
      {
        id: "physics", era: "1643–1727", model: "atom", color: "#38bdf8",
        subj: { uz: "Fizika", en: "Physics", de: "Physik", fr: "Physique", ru: "Физика", tr: "Fizik" },
        name: { uz: "Isaak Nyuton", en: "Isaac Newton", de: "Isaac Newton", fr: "Isaac Newton", ru: "Исаак Ньютон", tr: "Isaac Newton" },
        bio: {
          uz: "Klassik mexanika va optika asoschisi. Butunjahon tortishish qonuni va harakatning 3 qonunini kashf etib, koinotni tushunishimizni o'zgartirdi.",
          en: "Founder of classical mechanics who discovered universal gravitation and the three laws of motion.",
          de: "Begründer der klassischen Mechanik, Entdecker der Gravitation und Bewegungsgesetze.",
          fr: "Fondateur de la mécanique classique et découvreur de la gravitation universelle.",
          ru: "Основатель классической механики, открывший закон всемирного тяготения.",
          tr: "Klasik mekaniğin kurucusu; yerçekimi ve hareket yasalarını keşfetti."
        },
        disc: {
          uz: "Kashfiyot: Gravitatsiya va orbital harakat — 3D sayyora orbitasi.",
          en: "Discovery: Gravity & orbits — 3D orbital physics model.",
          de: "Entdeckung: Gravitation — 3D-Umlaufbahnmodell.",
          fr: "Découverte : Gravitation — modèle orbital 3D.",
          ru: "Открытие: Гравитация и орбиты — 3D орбитальная модель.",
          tr: "Keşif: Yerçekimi ve yörüngeler — 3D yörünge modeli."
        }
      },
      {
        id: "chem", era: "1834–1907", model: "atom", color: "#a78bfa",
        subj: { uz: "Kimyo", en: "Chemistry", de: "Chemie", fr: "Chimie", ru: "Химия", tr: "Kimya" },
        name: { uz: "Dmitriy Mendeleyev", en: "Dmitri Mendeleev", de: "Dmitri Mendelejew", fr: "Dmitri Mendeleïev", ru: "Дмитрий Менделеев", tr: "Dmitri Mendeleyev" },
        bio: {
          uz: "Kimyoviy elementlarning davriy jadvalini yaratib, hali ochilmagan yangi elementlarning xossalarini oldindan bashorat qilgan olim.",
          en: "Creator of the Periodic Table who predicted the properties of undiscovered elements.",
          de: "Schöpfer des Periodensystems der Elemente.",
          fr: "Créateur du tableau périodique des éléments chimiques.",
          ru: "Создатель Периодической таблицы химических элементов.",
          tr: "Periyodik Tablo'nun yaratıcısı."
        },
        disc: {
          uz: "Kashfiyot: Elementlar davriyligi — 3D atom elektron qobiqlari.",
          en: "Discovery: Periodic law — 3D atomic shell model.",
          de: "Entdeckung: Periodengesetz — 3D-Atommodell.",
          fr: "Découverte : Loi périodique — modèle atomique 3D.",
          ru: "Открытие: Периодический закон — 3D-модель атома.",
          tr: "Keşif: Periyodik yasa — 3D atom modeli."
        }
      },
      {
        id: "bio", era: "980–1037", model: "helix", color: "#34d399",
        subj: { uz: "Biologiya", en: "Biology", de: "Biologie", fr: "Biologie", ru: "Биология", tr: "Biyoloji" },
        name: { uz: "Ibn Sino (Avitsenna)", en: "Ibn Sina (Avicenna)", de: "Ibn Sina (Avicenna)", fr: "Ibn Sina (Avicenne)", ru: "Ибн Сина (Авиценна)", tr: "İbn-i Sina" },
        bio: {
          uz: "Buyuk tabib va qomusiy olim. Uning «Tib qonunlari» asari asrlar davomida Yevropa va Sharq universitetlarida asosiy darslik bo'lgan.",
          en: "Renowned physician whose 'Canon of Medicine' served as the core textbook for centuries.",
          de: "Berühmter Arzt, dessen 'Kanon der Medizin' jahrhundertelang Standardwerk war.",
          fr: "Grand médecin dont le « Canon de la médecine » a formé des générations.",
          ru: "Великий врач, автор знаменитого «Канона врачебной науки».",
          tr: "Asırlarca ders kitabı olan 'El-Kanun fi't-Tıb' eserinin yazarı."
        },
        disc: {
          uz: "Kashfiyot: Tibbiyot va hayot ilmi — 3D DNK qo'sh spirali.",
          en: "Discovery: Medical science — 3D rotating DNA helix.",
          de: "Entdeckung: Medizin — rotierende 3D-DNA-Helix.",
          fr: "Découverte : Médecine — double hélice ADN 3D.",
          ru: "Открытие: Медицина — вращающаяся 3D-спираль ДНК.",
          tr: "Keşif: Tıp bilimi — dönen 3D DNA sarmalı."
        }
      },
      {
        id: "eng", era: "1564–1616", model: "book", color: "#60a5fa",
        subj: { uz: "Ingliz tili", en: "English", de: "Englisch", fr: "Anglais", ru: "Английский язык", tr: "İngilizce" },
        name: { uz: "Uilyam Shekspir", en: "William Shakespeare", de: "William Shakespeare", fr: "William Shakespeare", ru: "Уильям Шекспир", tr: "William Shakespeare" },
        bio: {
          uz: "Jahon dramaturgiyasi va ingliz adabiyotining eng buyuk vakili. U ingliz tiliga 1700 dan ortiq yangi so'z va iboralarni olib kirgan.",
          en: "Greatest playwright in English literature who enriched the language with over 1,700 expressions.",
          de: "Größter Dramatiker der englischen Literatur.",
          fr: "Plus grand dramaturge de la littérature anglaise.",
          ru: "Величайший драматург, обогативший английский язык тысячами выражений.",
          tr: "İngiliz edebiyatının en büyük oyun yazarı."
        },
        disc: {
          uz: "Meros: «Hamlet», sonetlar — 3D nurli sahifalar modeli.",
          en: "Legacy: 'Hamlet' & sonnets — 3D floating manuscript.",
          de: "Erbe: 'Hamlet' & Sonette — 3D-Buch.",
          fr: "Héritage : « Hamlet » et sonnets — livre 3D.",
          ru: "Наследие: «Гамлет» и сонеты — 3D-книга.",
          tr: "Miras: 'Hamlet' ve soneler — 3D kitap."
        }
      },
      {
        id: "geo", era: "973–1048", model: "globe", color: "#0ea5e9",
        subj: { uz: "Geografiya", en: "Geography", de: "Geografie", fr: "Géographie", ru: "География", tr: "Coğrafya" },
        name: { uz: "Abu Rayhon Beruniy", en: "Abu Rayhan al-Biruni", de: "Al-Biruni", fr: "Al-Bîrûnî", ru: "Абу Райхан Беруни", tr: "Ebu Reyhan el-Biruni" },
        bio: {
          uz: "Buyuk alloma, Yer radiusini matematik usul bilan deyarli xatosiz hisoblagan va ilk globus yaratuvchilaridan biri.",
          en: "Polymath who calculated Earth's radius with remarkable accuracy centuries ahead of his time.",
          de: "Universalgelehrter, der den Erdradius erstaunlich genau berechnete.",
          fr: "Savant ayant calculé le rayon de la Terre avec une précision remarquable.",
          ru: "Учёный, почти точно вычисливший радиус Земли и создавший один из первых глобусов.",
          tr: "Dünya'nın yarıçapını yüksek doğrulukla hesaplayan büyük bilgin."
        },
        disc: {
          uz: "Kashfiyot: Yer radiusi va globus — 3D aylanuvchi Yer shari.",
          en: "Discovery: Earth's radius — 3D rotating globe.",
          de: "Entdeckung: Erdradius — rotierender 3D-Globus.",
          fr: "Découverte : Rayon terrestre — globe 3D.",
          ru: "Открытие: Радиус Земли — вращающийся 3D-глобус.",
          tr: "Keşif: Dünya yarıçapı — dönen 3D küre."
        }
      },
      {
        id: "it", era: "1912–1954", model: "cube", color: "#818cf8",
        subj: { uz: "Informatika", en: "Informatics", de: "Informatik", fr: "Informatique", ru: "Информатика", tr: "Bilişim" },
        name: { uz: "Alan Tyuring", en: "Alan Turing", de: "Alan Turing", fr: "Alan Turing", ru: "Алан Тьюринг", tr: "Alan Turing" },
        bio: {
          uz: "Zamonaviy kompyuter fanlari va sun'iy intellektning otasi. U yaratgan nazariy mashina barcha bugungi kompyuterlar asosidir.",
          en: "Father of modern computer science and artificial intelligence.",
          de: "Vater der modernen Informatik und künstlichen Intelligenz.",
          fr: "Père de l'informatique moderne et de l'intelligence artificielle.",
          ru: "Отец современной информатики и искусственного интеллекта.",
          tr: "Modern bilgisayar bilimi ve yapay zekanın babası."
        },
        disc: {
          uz: "Kashfiyot: Tyuring mashinasi va AI — 3D raqamli kub.",
          en: "Discovery: Turing machine & AI — 3D matrix cube.",
          de: "Entdeckung: Turingmaschine & KI — 3D-Matrixwürfel.",
          fr: "Découverte : Machine de Turing — cube 3D.",
          ru: "Открытие: Машина Тьюринга и ИИ — 3D-куб.",
          tr: "Keşif: Turing makinesi ve AI — 3D küp."
        }
      },
      {
        id: "rus", era: "1799–1837", model: "book", color: "#fb7185",
        subj: { uz: "Rus tili", en: "Russian", de: "Russisch", fr: "Russe", ru: "Русский язык", tr: "Rusça" },
        name: { uz: "Aleksandr Pushkin", en: "Alexander Pushkin", de: "Alexander Puschkin", fr: "Alexandre Pouchkine", ru: "Александр Пушкин", tr: "Aleksandr Puşkin" },
        bio: {
          uz: "Zamonaviy rus adabiy tilining asoschisi, shoir va yozuvchi. «Yevgeniy Onegin» va ko'plab ertaklari dunyoga mashhur.",
          en: "Founder of modern Russian literature, celebrated for poetry and 'Eugene Onegin'.",
          de: "Begründer der modernen russischen Literatursprache.",
          fr: "Fondateur de la langue littéraire russe moderne.",
          ru: "Основатель современного русского литературного языка.",
          tr: "Modern Rus edebiyat dilinin kurucusu."
        },
        disc: {
          uz: "Meros: She'riyat va adabiy til — 3D qo'lyozma modeli.",
          en: "Legacy: Poetry & literature — 3D floating scroll.",
          de: "Erbe: Poesie — 3D-Manuskript.",
          fr: "Héritage : Poésie — manuscrit 3D.",
          ru: "Наследие: Поэзия — 3D-рукопись.",
          tr: "Miras: Şiir ve edebiyat — 3D el yazması."
        }
      },
      {
        id: "law", era: "1123–1197", model: "scales", color: "#facc15",
        subj: { uz: "Huquq", en: "Law", de: "Recht", fr: "Droit", ru: "Право", tr: "Hukuk" },
        name: { uz: "Burhoniddin al-Marg'inoniy", en: "Al-Marghinani", de: "Al-Marghinani", fr: "Al-Marghinânî", ru: "Бурханиддин аль-Маргинани", tr: "Burhaneddin el-Merginani" },
        bio: {
          uz: "Buyuk vatandoshimiz, huquqshunos alloma. Uning «Al-Hidoya» asari dunyo huquqshunosligi tarixida yuksak o'rin tutadi.",
          en: "Great Central Asian jurist author of the renowned legal compendium 'Al-Hidaya'.",
          de: "Bedeutender Jurist und Autor des Rechtswerks 'Al-Hidaya'.",
          fr: "Grand juriste, auteur de l'œuvre juridique « Al-Hidâya ».",
          ru: "Великий правовед, автор всемирно известного труда «Аль-Хидоя».",
          tr: "'El-Hidaye' adlı hukuk eserinin büyük yazarı."
        },
        disc: {
          uz: "Kashfiyot: «Al-Hidoya» — 3D adolat tarozisi.",
          en: "Legacy: 'Al-Hidaya' — 3D scales of justice.",
          de: "Werk: 'Al-Hidaya' — 3D-Waage der Gerechtigkeit.",
          fr: "Œuvre : « Al-Hidâya » — balance 3D.",
          ru: "Труд: «Аль-Хидоя» — 3D-весы правосудия.",
          tr: "Eser: 'El-Hidaye' — 3D adalet terazisi."
        }
      },
      {
        id: "music", era: "1756–1791", model: "torus", color: "#e879f9",
        subj: { uz: "Musiqa madaniyati", en: "Music", de: "Musik", fr: "Musique", ru: "Музыка", tr: "Müzik" },
        name: { uz: "V. A. Motsart", en: "W. A. Mozart", de: "W. A. Mozart", fr: "W. A. Mozart", ru: "В. А. Моцарт", tr: "W. A. Mozart" },
        bio: {
          uz: "Klassik musiqa dahosi. Qisqa umrida 600 dan ortiq simfoniya, opera va sonatalar yaratgan.",
          en: "Classical music genius who composed over 600 symphonies, operas, and masterpieces.",
          de: "Genie der Klassik mit über 600 Meisterwerken.",
          fr: "Génie classique auteur de plus de 600 chefs-d'œuvre.",
          ru: "Гений классической музыки, создавший более 600 произведений.",
          tr: "600'den fazla başyapıt besteleyen klasik müzik dehası."
        },
        disc: {
          uz: "Meros: Garmoniya va simfoniya — 3D ovoz to'lqini torusi.",
          en: "Legacy: Harmony & symphonies — 3D sound torus.",
          de: "Erbe: Harmonie — 3D-Klangtorus.",
          fr: "Héritage : Harmonie — tore sonore 3D.",
          ru: "Наследие: Гармония — 3D звуковой тор.",
          tr: "Miras: Armoni — 3D ses halkası."
        }
      },
      {
        id: "pe", era: "1863–1937", model: "rings", color: "#fb923c",
        subj: { uz: "Jismoniy tarbiya", en: "Physical Education", de: "Sport", fr: "Éducation physique", ru: "Физкультура", tr: "Beden Eğitimi" },
        name: { uz: "Pyer de Kuberten", en: "Pierre de Coubertin", de: "Pierre de Coubertin", fr: "Pierre de Coubertin", ru: "Пьер де Кубертен", tr: "Pierre de Coubertin" },
        bio: {
          uz: "Zamonaviy Olimpiya o'yinlarining asoschisi. U sport orqali tinchlik, do'stlik va sog'lom hayotni targ'ib qilgan.",
          en: "Founder of the modern Olympic Games, championing peace and fair play through sport.",
          de: "Gründer der modernen Olympischen Spiele.",
          fr: "Fondateur des Jeux olympiques modernes.",
          ru: "Основатель современных Олимпийских игр.",
          tr: "Modern Olimpiyat Oyunları'nın kurucusu."
        },
        disc: {
          uz: "Meros: Olimpiya harakati — 3D energiya halqalari.",
          en: "Legacy: Olympic movement — 3D interlocking rings.",
          de: "Erbe: Olympische Bewegung — 3D-Ringe.",
          fr: "Héritage : Mouvement olympique — anneaux 3D.",
          ru: "Наследие: Олимпийское движение — 3D-кольца.",
          tr: "Miras: Olimpiyat ruhu — 3D halkalar."
        }
      }
    ];

    let _activeScholarId = "math";
    let _schRaf = null;
    let _schRotX = 0.35;
    let _schRotY = 0.0;
    let _schDragging = false;
    let _schLastX = 0, _schLastY = 0;

    function _syncScholarsUiLabels() {
      const lang = _aiCurrentLang();
      const ui = SCHOLARS_UI[lang] || SCHOLARS_UI.en;
      const hb = document.getElementById("headerScholarsBtn");
      const fb = document.getElementById("aiBtnScholars");
      const mt = document.getElementById("schModalTitle");
      const ms = document.getElementById("schModalSub");
      const cb = document.getElementById("schCloseBtn");
      const dl = document.getElementById("schDiscoveryLabel");
      const dh = document.getElementById("schDragHint");
      const sb = document.getElementById("schSpeakBtn");
      const st = document.getElementById("schStopBtn");
      if (hb) hb.textContent = ui.open;
      if (fb) fb.textContent = ui.fabBtn;
      if (mt) mt.textContent = ui.title;
      if (ms) ms.textContent = ui.sub;
      if (cb) cb.textContent = ui.close;
      if (dl) dl.textContent = ui.discLabel;
      if (dh) dh.textContent = ui.drag;
      if (sb) sb.textContent = ui.speak;
      if (st) st.textContent = ui.stop;
    }

    function _proj3d(x, y, z, rx, ry, cx, cy, scale) {
      const cosY = Math.cos(ry), sinY = Math.sin(ry);
      const x1 = x * cosY - z * sinY;
      const z1 = x * sinY + z * cosY;
      const cosX = Math.cos(rx), sinX = Math.sin(rx);
      const y2 = y * cosX - z1 * sinX;
      const z2 = y * sinX + z1 * cosX;
      const f = 3.2 / (3.2 + z2);
      return [cx + x1 * scale * f, cy + y2 * scale * f, z2];
    }

    function _drawScholar3D() {
      const modal = document.getElementById("scholarsModal");
      const canvas = document.getElementById("scholar3dCanvas");
      if (!modal || modal.classList.contains("hidden") || !canvas) {
        _schRaf = null;
        return;
      }
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const w = canvas.clientWidth || 320;
      const h = canvas.clientHeight || 250;
      if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
        canvas.width = Math.round(w * dpr);
        canvas.height = Math.round(h * dpr);
      }
      const ctx = canvas.getContext("2d");
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);

      if (!_schDragging) _schRotY += 0.014;
      const cur = SCHOLARS_LIST.find((s) => s.id === _activeScholarId) || SCHOLARS_LIST[0];
      const cx = w * 0.5, cy = h * 0.5, sc = Math.min(w, h) * 0.31;
      const p = (x, y, z) => _proj3d(x, y, z, _schRotX, _schRotY, cx, cy, sc);
      const col = cur.color || "#22d3ee";
      ctx.lineWidth = 1.6;
      ctx.strokeStyle = col;

      if (cur.model === "cube") {
        // 3D outer cube + inner glowing cube (tesseract style)
        const drawCube = (r, stroke) => {
          const v = [[-r,-r,-r],[r,-r,-r],[r,r,-r],[-r,r,-r],[-r,-r,r],[r,-r,r],[r,r,r],[-r,r,r]].map((pt) => p(pt[0], pt[1], pt[2]));
          const e = [[0,1],[1,2],[2,3],[3,0],[4,5],[5,6],[6,7],[7,4],[0,4],[1,5],[2,6],[3,7]];
          ctx.strokeStyle = stroke;
          ctx.beginPath();
          for (const [a, b] of e) { ctx.moveTo(v[a][0], v[a][1]); ctx.lineTo(v[b][0], v[b][1]); }
          ctx.stroke();
          return v;
        };
        const outer = drawCube(0.92, col);
        const inner = drawCube(0.46, "#ffffff");
        ctx.strokeStyle = "rgba(129,140,248,0.65)";
        ctx.beginPath();
        for (let i = 0; i < 8; i++) { ctx.moveTo(outer[i][0], outer[i][1]); ctx.lineTo(inner[i][0], inner[i][1]); }
        ctx.stroke();
      } else if (cur.model === "helix") {
        // 3D DNA double-helix
        for (let i = 0; i < 26; i++) {
          const t = (i / 25) * Math.PI * 3.2;
          const y = -1.05 + (i / 25) * 2.1;
          const a = p(Math.cos(t) * 0.68, y, Math.sin(t) * 0.68);
          const b = p(Math.cos(t + Math.PI) * 0.68, y, Math.sin(t + Math.PI) * 0.68);
          ctx.strokeStyle = "rgba(255,255,255,0.45)";
          ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke();
          ctx.fillStyle = col; ctx.beginPath(); ctx.arc(a[0], a[1], 4, 0, Math.PI * 2); ctx.fill();
          ctx.fillStyle = "#38bdf8"; ctx.beginPath(); ctx.arc(b[0], b[1], 4, 0, Math.PI * 2); ctx.fill();
        }
      } else if (cur.model === "globe") {
        // 3D latitude & longitude Earth globe
        for (let lat = -60; lat <= 60; lat += 30) {
          const r = Math.cos(lat * Math.PI / 180) * 0.95;
          const y = Math.sin(lat * Math.PI / 180) * 0.95;
          ctx.beginPath();
          for (let i = 0; i <= 32; i++) {
            const a = (i / 32) * Math.PI * 2;
            const pt = p(Math.cos(a) * r, y, Math.sin(a) * r);
            if (i === 0) ctx.moveTo(pt[0], pt[1]); else ctx.lineTo(pt[0], pt[1]);
          }
          ctx.stroke();
        }
        for (let lon = 0; lon < 180; lon += 30) {
          const lr = lon * Math.PI / 180;
          ctx.beginPath();
          for (let i = 0; i <= 32; i++) {
            const a = (i / 32) * Math.PI * 2;
            const pt = p(Math.cos(a) * Math.cos(lr) * 0.95, Math.sin(a) * 0.95, Math.cos(a) * Math.sin(lr) * 0.95);
            if (i === 0) ctx.moveTo(pt[0], pt[1]); else ctx.lineTo(pt[0], pt[1]);
          }
          ctx.stroke();
        }
      } else if (cur.model === "atom") {
        // 3D orbiting rings + glowing nucleus
        const c0 = p(0, 0, 0);
        ctx.fillStyle = col;
        ctx.beginPath(); ctx.arc(c0[0], c0[1], 11, 0, Math.PI * 2); ctx.fill();
        for (let k = 0; k < 3; k++) {
          const tilt = k * Math.PI / 3;
          ctx.strokeStyle = k === 1 ? "#ffffff" : col;
          ctx.beginPath();
          for (let i = 0; i <= 40; i++) {
            const a = (i / 40) * Math.PI * 2;
            const x = Math.cos(a) * 1.05;
            const y = Math.sin(a) * Math.sin(tilt) * 1.05;
            const z = Math.sin(a) * Math.cos(tilt) * 1.05;
            const pt = p(x, y, z);
            if (i === 0) ctx.moveTo(pt[0], pt[1]); else ctx.lineTo(pt[0], pt[1]);
          }
          ctx.stroke();
          const ea = _schRotY * 2.1 + k * 2.1;
          const ept = p(Math.cos(ea) * 1.05, Math.sin(ea) * Math.sin(tilt) * 1.05, Math.sin(ea) * Math.cos(tilt) * 1.05);
          ctx.fillStyle = "#fef08a";
          ctx.beginPath(); ctx.arc(ept[0], ept[1], 5, 0, Math.PI * 2); ctx.fill();
        }
      } else if (cur.model === "torus") {
        // 3D harmonic torus
        for (let i = 0; i < 18; i++) {
          const u = (i / 18) * Math.PI * 2;
          ctx.beginPath();
          for (let j = 0; j <= 20; j++) {
            const v = (j / 20) * Math.PI * 2;
            const R = 0.78, r = 0.3;
            const x = (R + r * Math.cos(v)) * Math.cos(u);
            const y = r * Math.sin(v);
            const z = (R + r * Math.cos(v)) * Math.sin(u);
            const pt = p(x, y, z);
            if (j === 0) ctx.moveTo(pt[0], pt[1]); else ctx.lineTo(pt[0], pt[1]);
          }
          ctx.stroke();
        }
      } else if (cur.model === "scales") {
        // 3D balanced scales of justice
        const top = p(0, -0.75, 0), bot = p(0, 0.85, 0);
        const l1 = p(-0.95, -0.45, 0), r1 = p(0.95, -0.45, 0);
        ctx.strokeStyle = col; ctx.lineWidth = 2.6;
        ctx.beginPath(); ctx.moveTo(top[0], top[1]); ctx.lineTo(bot[0], bot[1]);
        ctx.moveTo(l1[0], l1[1]); ctx.lineTo(r1[0], r1[1]); ctx.stroke();
        [l1, r1].forEach((side, idx) => {
          const base = p(idx === 0 ? -0.95 : 0.95, 0.15, 0);
          ctx.strokeStyle = "#fde047"; ctx.lineWidth = 1.6;
          ctx.beginPath(); ctx.moveTo(side[0], side[1]); ctx.lineTo(base[0] - 20, base[1]);
          ctx.moveTo(side[0], side[1]); ctx.lineTo(base[0] + 20, base[1]); ctx.stroke();
          ctx.beginPath(); ctx.ellipse(base[0], base[1], 22, 6, 0, 0, Math.PI * 2); ctx.stroke();
        });
      } else if (cur.model === "book") {
        // 3D open glowing book
        const drawPage = (ang) => {
          const v = [[0,-0.75,0],[Math.cos(ang)*0.95,-0.75,Math.sin(ang)*0.95],[Math.cos(ang)*0.95,0.75,Math.sin(ang)*0.95],[0,0.75,0]].map((pt) => p(pt[0], pt[1], pt[2]));
          ctx.beginPath(); ctx.moveTo(v[0][0], v[0][1]);
          for (let i = 1; i < 4; i++) ctx.lineTo(v[i][0], v[i][1]);
          ctx.closePath(); ctx.stroke();
        };
        drawPage(0.35); drawPage(Math.PI - 0.35);
        ctx.strokeStyle = "#fef08a";
        drawPage(0.75 + Math.sin(_schRotY * 2) * 0.25);
        drawPage(Math.PI - 0.75 - Math.sin(_schRotY * 2) * 0.25);
      } else {
        // Interlocking 3D energy rings (History / PE)
        const offsets = [[-0.55, -0.15], [0, -0.15], [0.55, -0.15], [-0.28, 0.28], [0.28, 0.28]];
        const cols = ["#38bdf8", "#facc15", "#f8fafc", "#34d399", "#fb7185"];
        offsets.forEach((off, idx) => {
          ctx.strokeStyle = cols[idx % cols.length];
          ctx.lineWidth = 2.2;
          ctx.beginPath();
          for (let i = 0; i <= 32; i++) {
            const a = (i / 32) * Math.PI * 2;
            const pt = p(off[0] + Math.cos(a) * 0.32, off[1] + Math.sin(a) * 0.32, Math.sin(a + idx) * 0.12);
            if (i === 0) ctx.moveTo(pt[0], pt[1]); else ctx.lineTo(pt[0], pt[1]);
          }
          ctx.stroke();
        });
      }
      _schRaf = requestAnimationFrame(_drawScholar3D);
    }

    function _renderScholarTabs() {
      const bar = document.getElementById("schTabsBar");
      if (!bar) return;
      const lang = _aiCurrentLang();
      bar.innerHTML = SCHOLARS_LIST.map((s) => {
        const active = s.id === _activeScholarId;
        return '<button type="button" data-sch-id="' + s.id + '" class="px-2.5 py-1 rounded-xl text-[11px] font-bold border transition ' +
          (active ? 'bg-cyan-400 text-slate-950 border-cyan-300 shadow' : 'bg-slate-800/80 text-slate-200 border-slate-700 hover:border-cyan-400/60') +
          '">' + s.subj[lang] + '</button>';
      }).join("");
      bar.querySelectorAll("button[data-sch-id]").forEach((btn) => {
        btn.addEventListener("click", () => {
          aiSoundEngine.click();
          selectScholar(btn.getAttribute("data-sch-id"), true);
        });
      });
    }

    function selectScholar(id, narrate) {
      _activeScholarId = id;
      const cur = SCHOLARS_LIST.find((s) => s.id === id) || SCHOLARS_LIST[0];
      const lang = _aiCurrentLang();
      const img = document.getElementById("schPortraitImg");
      const name = document.getElementById("schName");
      const era = document.getElementById("schEra");
      const badge = document.getElementById("schSubjectBadge");
      const bio = document.getElementById("schBio");
      const disc = document.getElementById("schDiscoveryText");
      if (img) img.src = SCHOLARS_IMAGES[cur.id] || "";
      if (name) name.textContent = cur.name[lang];
      if (era) era.textContent = cur.era;
      if (badge) badge.textContent = cur.subj[lang];
      if (bio) bio.textContent = cur.bio[lang];
      if (disc) disc.textContent = "✨ " + cur.disc[lang];
      _renderScholarTabs();
      if (narrate) {
        const text = cur.name[lang] + ". " + cur.bio[lang] + " " + cur.disc[lang];
        aiSoundEngine.speak(text, lang);
        setAiRobotMood("happy", 1600);
      }
    }

    function openScholarsModal() { /* Olimlar bo'limi olib tashlandi */ }

    document.addEventListener("DOMContentLoaded", () => {
      setTimeout(() => {
        try {
          _syncScholarsUiLabels();
          const hb = document.getElementById("headerScholarsBtn");
          const fb = document.getElementById("aiBtnScholars");
          const cb = document.getElementById("schCloseBtn");
          const sb = document.getElementById("schSpeakBtn");
          const st = document.getElementById("schStopBtn");
          const modal = document.getElementById("scholarsModal");
          const canvas = document.getElementById("scholar3dCanvas");
          const wrap = document.getElementById("schFullbodyWrap");

          if (hb) hb.addEventListener("click", openScholarsModal);
          if (fb) fb.addEventListener("click", () => {
            const bub = document.getElementById("aiRobotBubble");
            if (bub) bub.classList.add("hidden");
            openScholarsModal();
          });
          if (cb && modal) cb.addEventListener("click", () => {
            modal.classList.add("hidden");
            const frame = document.getElementById("olimlarGalleryFrame");
            if (frame) frame.src = "about:blank";
            document.body.style.overflow = "";
          });
          if (sb) sb.addEventListener("click", () => selectScholar(_activeScholarId, true));
          if (st) st.addEventListener("click", () => {
            try { if ("speechSynthesis" in window) window.speechSynthesis.cancel(); } catch (e) {}
            document.querySelectorAll("audio").forEach((a) => { try { a.pause(); } catch (e) {} });
          });

          // Drag/touch 360° spin on 3D discovery canvas
          if (canvas) {
            const start = (x, y) => { _schDragging = true; _schLastX = x; _schLastY = y; };
            const move = (x, y) => {
              if (!_schDragging) return;
              _schRotY += (x - _schLastX) * 0.014;
              _schRotX = Math.max(-1.2, Math.min(1.2, _schRotX + (y - _schLastY) * 0.012));
              _schLastX = x; _schLastY = y;
            };
            const end = () => { _schDragging = false; };
            canvas.addEventListener("pointerdown", (e) => start(e.clientX, e.clientY));
            window.addEventListener("pointermove", (e) => move(e.clientX, e.clientY));
            window.addEventListener("pointerup", end);
          }

          // Subtle 3D parallax tilt on full-body scholar portrait
          if (wrap) {
            wrap.addEventListener("pointermove", (e) => {
              const r = wrap.getBoundingClientRect();
              const nx = ((e.clientX - r.left) / Math.max(r.width, 1) - 0.5) * 18;
              const ny = ((e.clientY - r.top) / Math.max(r.height, 1) - 0.5) * -12;
              const img = document.getElementById("schPortraitImg");
              if (img) { img.style.setProperty("--rx", nx.toFixed(1) + "deg"); img.style.setProperty("--ry", ny.toFixed(1) + "deg"); }
            });
          }

          const langSel = document.getElementById("platformLangSelect");
          if (langSel) {
            langSel.addEventListener("change", () => {
              setTimeout(() => {
                _syncScholarsUiLabels();
                if (modal && !modal.classList.contains("hidden")) selectScholar(_activeScholarId, false);
              }, 140);
            });
          }
        } catch (e) {}
      }, 180);
    });

  </script>
</body>
</html>
"""


router = Router()


LANG_OPTIONS = [
    ("en", "🇬🇧 English"),
    ("de", "🇩🇪 Deutsch"),
    ("fr", "🇫🇷 Français"),
    ("ru", "🇷🇺 Русский"),
    ("tr", "🇹🇷 Türkçe"),
    ("uz", "🇺🇿 O'zbekcha"),
]

I18N_BOT = {
    "uz": {
        "choose_lang": "Tilni tanlang / Choose language / Sprache wählen / Choisissez la langue / Выберите язык:",
        "welcome_reg": (
            "Assalomu alaykum! <b>Karmana Tumani Ta'lim Sifati Platformasi</b> botiga xush kelibsiz.\n\n"
            "Platformadan foydalanish uchun avval ro'yxatdan o'ting.\n"
            "1/3. <b>Familiya va ismingizni</b> kiriting:"
        ),
        "welcome_back": "Xush kelibsiz, <b>{name}</b>!\n🏫 Maktab: <b>{school}-maktab</b> | 👤 Rol: <b>{role}</b>\n\nQuyidagi bo'limlardan birini tanlang:",
        "btn_open": "🌐 Platformani ochish (Web App)",
        "btn_rank": "📊 Maktablar reytingi (1-chorak)",
        "btn_abitur": "🎓 Abituriyent kartasi",
        "btn_lang_contest": "🌍 Xorijiy til tanlovi",
        "btn_help": "ℹ️ Yordam",
        "btn_change_lang": "🌐 Tilni o'zgartirish",
        "role_student": "👨‍🎓 O'quvchi",
        "role_teacher": "👩‍🏫 O'qituvchi",
        "role_leader": "🧑‍💼 Maktab rahbari",
        "name_err": "Iltimos, familiya va ismingizni to'liqroq kiriting (kamida 3 ta belgi):",
        "ask_school": "2/3. <b>Maktabingiz raqamini</b> kiriting (1 dan 33 gacha son):",
        "school_err": "Iltimos, <b>1 dan 33 gacha</b> bo'lgan maktab raqamini kiriting:",
        "ask_role": "3/3. <b>Rolingizni</b> tanlang:",
        "reg_done": "✅ <b>Ro'yxatdan o'tish muvaffaqiyatli yakunlandi!</b>\n\n👤 F.I.Sh: <b>{name}</b>\n🏫 Maktab: <b>{school}-maktab</b>\n📌 Rol: <b>{role}</b>\n\nEndi barcha bo'limlardan foydalanishingiz mumkin:",
        "reg_toast": "Muvaffaqiyatli ro'yxatdan o'tdingiz!",
        "reg_restart": "Ma'lumotlar topilmadi, qaytadan boshlang.",
        "help": "<b>Buyruqlar:</b>\n/start — Til tanlash, asosiy menyu va veb-platforma\n/admin — Admin paneli (Excel hisobot va AI tahlil)\n/status — Servis holati\n/help — Yordam",
        "status": "✅ Bot va veb-server ishlamoqda.\nManzil: <code>{url}</code>",
        "info_rank": "📊 <b>Karmana tumani (1-chorak CHSB · 26 yangi baholash maktabi)</b>\n• Viloyat reytingida: <b>7-o'rin (76.1%)</b>\n• Yashil (≥80.0%): 10 | Sariq (70.0–79.9%): 10 | Qizil (&lt;70.0%): 6\n\nBatafsil jadval: {url}",
        "info_abitur": "🎓 <b>Abituriyent Kartasi (189.0 ball · 90 savol)</b>\n• 3 ta majburiy fan: 30 savol (33.0 ball)\n• 2 ta Tanlov fan: 60 savol (93.0 + 63.0 = 156.0 ball)\n\nSinovni boshlash: {url}",
        "info_xorijiy": "🌍 <b>Xorijiy Til Tanlovi va Laboratoriya</b>\n• 1- va 2-jamoalar (5 a'zodan), 30 savollik test (50.0 ball).\n\nTanlovni ochish: {url}",
        "info_help": "Platforma manzili: {url}\nSavol yoki takliflar bo'lsa, /start buyrug'i orqali menyuni oching.",
        "lang_saved": "Til saqlandi: O'zbekcha 🇺🇿",
    },
    "en": {
        "choose_lang": "Choose your language:",
        "welcome_reg": (
            "Welcome to the <b>Karmana District Education Quality Platform</b> bot!\n\n"
            "Please register first to use the platform.\n"
            "1/3. Enter your <b>full name</b>:"
        ),
        "welcome_back": "Welcome back, <b>{name}</b>!\n🏫 School: <b>#{school}</b> | 👤 Role: <b>{role}</b>\n\nChoose a section below:",
        "btn_open": "🌐 Open Platform (Web App)",
        "btn_rank": "📊 School Rankings (Q1)",
        "btn_abitur": "🎓 Applicant Card (DTM)",
        "btn_lang_contest": "🌍 Language Challenge",
        "btn_help": "ℹ️ Help",
        "btn_change_lang": "🌐 Change Language",
        "role_student": "👨‍🎓 Student",
        "role_teacher": "👩‍🏫 Teacher",
        "role_leader": "🧑‍💼 School Leader",
        "name_err": "Please enter your full name (at least 3 characters):",
        "ask_school": "2/3. Enter your <b>school number</b> (1 to 33):",
        "school_err": "Please enter a school number from <b>1 to 33</b>:",
        "ask_role": "3/3. Choose your <b>role</b>:",
        "reg_done": "✅ <b>Registration completed!</b>\n\n👤 Name: <b>{name}</b>\n🏫 School: <b>#{school}</b>\n📌 Role: <b>{role}</b>\n\nYou can now use all sections:",
        "reg_toast": "Successfully registered!",
        "reg_restart": "Data not found, please start again.",
        "help": "<b>Commands:</b>\n/start — Choose language, main menu & web app\n/admin — Admin panel (Excel report & AI analysis)\n/status — Service status\n/help — Help",
        "status": "✅ Bot and web server are running.\nURL: <code>{url}</code>",
        "info_rank": "📊 <b>Karmana District (Q1 CHSB · 26 schools)</b>\n• Regional rank: <b>7th (76.1%)</b>\n• Green (≥80.0%): 10 | Yellow (70.0–79.9%): 10 | Red (&lt;70.0%): 6\n\nFull table: {url}",
        "info_abitur": "🎓 <b>Applicant Card (189.0 pts · 90 questions)</b>\n• 3 mandatory subjects: 30 questions (33.0 pts)\n• 2 elective subjects: 60 questions (93.0 + 63.0 = 156.0 pts)\n\nStart test: {url}",
        "info_xorijiy": "🌍 <b>Foreign Language Challenge & Lab</b>\n• 2 teams (5 members each), 30-question test (50.0 pts).\n\nOpen challenge: {url}",
        "info_help": "Platform URL: {url}\nSend /start anytime to reopen the menu.",
        "lang_saved": "Language saved: English 🇬🇧",
    },
    "de": {
        "choose_lang": "Wählen Sie Ihre Sprache:",
        "welcome_reg": (
            "Willkommen beim Bot der <b>Bildungsqualitätsplattform Bezirk Karmana</b>!\n\n"
            "Bitte registrieren Sie sich zuerst.\n"
            "1/3. Geben Sie Ihren <b>vollständigen Namen</b> ein:"
        ),
        "welcome_back": "Willkommen zurück, <b>{name}</b>!\n🏫 Schule: <b>Nr. {school}</b> | 👤 Rolle: <b>{role}</b>\n\nWählen Sie einen Bereich:",
        "btn_open": "🌐 Plattform öffnen (Web App)",
        "btn_rank": "📊 Schulranking (Q1)",
        "btn_abitur": "🎓 Bewerberkarte (DTM)",
        "btn_lang_contest": "🌍 Sprachwettbewerb",
        "btn_help": "ℹ️ Hilfe",
        "btn_change_lang": "🌐 Sprache ändern",
        "role_student": "👨‍🎓 Schüler",
        "role_teacher": "👩‍🏫 Lehrkraft",
        "role_leader": "🧑‍💼 Schulleitung",
        "name_err": "Bitte geben Sie Ihren vollständigen Namen ein (mind. 3 Zeichen):",
        "ask_school": "2/3. Geben Sie Ihre <b>Schulnummer</b> ein (1 bis 33):",
        "school_err": "Bitte geben Sie eine Zahl zwischen <b>1 und 33</b> ein:",
        "ask_role": "3/3. Wählen Sie Ihre <b>Rolle</b>:",
        "reg_done": "✅ <b>Registrierung abgeschlossen!</b>\n\n👤 Name: <b>{name}</b>\n🏫 Schule: <b>Nr. {school}</b>\n📌 Rolle: <b>{role}</b>\n\nAlle Bereiche stehen Ihnen nun offen:",
        "reg_toast": "Erfolgreich registriert!",
        "reg_restart": "Daten nicht gefunden, bitte neu starten.",
        "help": "<b>Befehle:</b>\n/start — Sprache, Hauptmenü & Web-App\n/admin — Admin-Panel (Excel & KI-Analyse)\n/status — Serverstatus\n/help — Hilfe",
        "status": "✅ Bot und Webserver laufen.\nAdresse: <code>{url}</code>",
        "info_rank": "📊 <b>Bezirk Karmana (Q1 CHSB · 26 Schulen)</b>\n• Regionalrang: <b>7. Platz (76.1%)</b>\n• Grün: 10 | Gelb: 10 | Rot: 6\n\nDetails: {url}",
        "info_abitur": "🎓 <b>Bewerberkarte (189.0 Pkt · 90 Fragen)</b>\n• 3 Pflichtfächer: 30 Fragen (33.0 Pkt)\n• 2 Wahlfächer: 60 Fragen (156.0 Pkt)\n\nTest starten: {url}",
        "info_xorijiy": "🌍 <b>Fremdsprachen-Wettbewerb & Labor</b>\n• 2 Teams (je 5 Mitglieder), 30-Fragen-Test (50.0 Pkt).\n\nÖffnen: {url}",
        "info_help": "Plattform: {url}\nNutzen Sie /start für das Menü.",
        "lang_saved": "Sprache gespeichert: Deutsch 🇩🇪",
    },
    "fr": {
        "choose_lang": "Choisissez votre langue :",
        "welcome_reg": (
            "Bienvenue sur le bot de la <b>Plateforme Qualité Éducative de Karmana</b> !\n\n"
            "Veuillez d'abord vous inscrire.\n"
            "1/3. Entrez votre <b>nom complet</b> :"
        ),
        "welcome_back": "Bon retour, <b>{name}</b> !\n🏫 École : <b>n° {school}</b> | 👤 Rôle : <b>{role}</b>\n\nChoisissez une section :",
        "btn_open": "🌐 Ouvrir la plateforme (Web App)",
        "btn_rank": "📊 Classement des écoles (T1)",
        "btn_abitur": "🎓 Fiche Candidat (DTM)",
        "btn_lang_contest": "🌍 Concours de langues",
        "btn_help": "ℹ️ Aide",
        "btn_change_lang": "🌐 Changer de langue",
        "role_student": "👨‍🎓 Élève",
        "role_teacher": "👩‍🏫 Enseignant",
        "role_leader": "🧑‍💼 Direction d'école",
        "name_err": "Veuillez entrer votre nom complet (au moins 3 caractères) :",
        "ask_school": "2/3. Entrez le <b>numéro de votre école</b> (1 à 33) :",
        "school_err": "Veuillez entrer un numéro entre <b>1 et 33</b> :",
        "ask_role": "3/3. Choisissez votre <b>rôle</b> :",
        "reg_done": "✅ <b>Inscription réussie !</b>\n\n👤 Nom : <b>{name}</b>\n🏫 École : <b>n° {school}</b>\n📌 Rôle : <b>{role}</b>\n\nVous pouvez maintenant utiliser toutes les sections :",
        "reg_toast": "Inscription réussie !",
        "reg_restart": "Données introuvables, veuillez recommencer.",
        "help": "<b>Commandes :</b>\n/start — Langue, menu principal et Web App\n/admin — Panneau admin (Excel & IA)\n/status — État du service\n/help — Aide",
        "status": "✅ Le bot et le serveur fonctionnent.\nURL : <code>{url}</code>",
        "info_rank": "📊 <b>District de Karmana (T1 CHSB · 26 écoles)</b>\n• Rang régional : <b>7e (76.1%)</b>\n• Vert : 10 | Jaune : 10 | Rouge : 6\n\nDétails : {url}",
        "info_abitur": "🎓 <b>Fiche Candidat (189.0 pts · 90 questions)</b>\n• 3 matières obligatoires : 30 questions (33.0 pts)\n• 2 matières au choix : 60 questions (156.0 pts)\n\nCommencer : {url}",
        "info_xorijiy": "🌍 <b>Concours de langues étrangères</b>\n• 2 équipes (5 membres), test de 30 questions (50.0 pts).\n\nOuvrir : {url}",
        "info_help": "Plateforme : {url}\nEnvoyez /start pour ouvrir le menu.",
        "lang_saved": "Langue enregistrée : Français 🇫🇷",
    },
    "ru": {
        "choose_lang": "Выберите язык:",
        "welcome_reg": (
            "Добро пожаловать в бот <b>Платформы качества образования Карманинского района</b>!\n\n"
            "Для начала пройдите регистрацию.\n"
            "1/3. Введите ваши <b>Фамилию и Имя</b>:"
        ),
        "welcome_back": "С возвращением, <b>{name}</b>!\n🏫 Школа: <b>№ {school}</b> | 👤 Роль: <b>{role}</b>\n\nВыберите раздел:",
        "btn_open": "🌐 Открыть платформу (Web App)",
        "btn_rank": "📊 Рейтинг школ (1-я четв.)",
        "btn_abitur": "🎓 Карта абитуриента (DTM)",
        "btn_lang_contest": "🌍 Конкурс языков",
        "btn_help": "ℹ️ Помощь",
        "btn_change_lang": "🌐 Сменить язык",
        "role_student": "👨‍🎓 Ученик",
        "role_teacher": "👩‍🏫 Учитель",
        "role_leader": "🧑‍💼 Руководитель школы",
        "name_err": "Пожалуйста, введите полное имя (минимум 3 символа):",
        "ask_school": "2/3. Введите <b>номер школы</b> (от 1 до 33):",
        "school_err": "Пожалуйста, введите номер школы от <b>1 до 33</b>:",
        "ask_role": "3/3. Выберите вашу <b>роль</b>:",
        "reg_done": "✅ <b>Регистрация успешно завершена!</b>\n\n👤 Ф.И.О.: <b>{name}</b>\n🏫 Школа: <b>№ {school}</b>\n📌 Роль: <b>{role}</b>\n\nТеперь доступны все разделы:",
        "reg_toast": "Вы успешно зарегистрировались!",
        "reg_restart": "Данные не найдены, начните сначала.",
        "help": "<b>Команды:</b>\n/start — Выбор языка, меню и веб-платформа\n/admin — Админ-панель (Excel и ИИ-анализ)\n/status — Статус сервиса\n/help — Помощь",
        "status": "✅ Бот и веб-сервер работают.\nАдрес: <code>{url}</code>",
        "info_rank": "📊 <b>Карманинский район (1-я четв. CHSB · 26 школ)</b>\n• В области: <b>7-е место (76.1%)</b>\n• Зелёная: 10 | Жёлтая: 10 | Красная: 6\n\nПодробнее: {url}",
        "info_abitur": "🎓 <b>Карта абитуриента (189.0 балла · 90 вопросов)</b>\n• 3 обязательных предмета: 30 вопросов (33.0 балла)\n• 2 предмета по выбору: 60 вопросов (156.0 балла)\n\nНачать тест: {url}",
        "info_xorijiy": "🌍 <b>Конкурс иностранных языков</b>\n• 2 команды (по 5 участников), тест из 30 вопросов (50.0 балла).\n\nОткрыть: {url}",
        "info_help": "Адрес платформы: {url}\nИспользуйте /start для открытия меню.",
        "lang_saved": "Язык сохранён: Русский 🇷🇺",
    },
    "tr": {
        "choose_lang": "Lütfen dilinizi seçin:",
        "welcome_reg": (
            "<b>Karmana İlçesi Eğitim Kalitesi Platformu</b> botuna hoş geldiniz!\n\n"
            "Platformu kullanmak için lütfen önce kayıt olun.\n"
            "1/3. <b>Adınızı ve soyadınızı</b> girin:"
        ),
        "welcome_back": "Tekrar hoş geldiniz, <b>{name}</b>!\n🏫 Okul: <b>#{school}</b> | 👤 Rol: <b>{role}</b>\n\nAşağıdan bir bölüm seçin:",
        "btn_open": "🌐 Platformu Aç (Web App)",
        "btn_rank": "📊 Okul Sıralaması (1. Çeyrek)",
        "btn_abitur": "🎓 Aday Kartı (DTM)",
        "btn_lang_contest": "🌍 Dil Yarışması",
        "btn_help": "ℹ️ Yardım",
        "btn_change_lang": "🌐 Dili Değiştir",
        "role_student": "👨‍🎓 Öğrenci",
        "role_teacher": "👩‍🏫 Öğretmen",
        "role_leader": "🧑‍💼 Okul Müdürü",
        "name_err": "Lütfen adınızı ve soyadınızı girin (en az 3 karakter):",
        "ask_school": "2/3. <b>Okul numaranızı</b> girin (1 ile 33 arası):",
        "school_err": "Lütfen <b>1 ile 33</b> arasında bir okul numarası girin:",
        "ask_role": "3/3. <b>Rolünüzü</b> seçin:",
        "reg_done": "✅ <b>Kayıt tamamlandı!</b>\n\n👤 Ad Soyad: <b>{name}</b>\n🏫 Okul: <b>#{school}</b>\n📌 Rol: <b>{role}</b>\n\nArtık tüm bölümleri kullanabilirsiniz:",
        "reg_toast": "Başarıyla kayıt oldunuz!",
        "reg_restart": "Veriler bulunamadı, lütfen baştan başlayın.",
        "help": "<b>Komutlar:</b>\n/start — Dil seçimi, ana menü ve web platformu\n/admin — Yönetici paneli (Excel ve YZ analizi)\n/status — Servis durumu\n/help — Yardım",
        "status": "✅ Bot ve web sunucusu çalışıyor.\nAdres: <code>{url}</code>",
        "info_rank": "📊 <b>Karmana İlçesi (1. çeyrek CHSB · 26 okul)</b>\n• Bölge sıralaması: <b>7. sıra (%76.1)</b>\n• Yeşil: 10 | Sarı: 10 | Kırmızı: 6\n\nDetaylar: {url}",
        "info_abitur": "🎓 <b>Aday Kartı (189.0 puan · 90 soru)</b>\n• 3 zorunlu ders: 30 soru (33.0 puan)\n• 2 seçmeli ders: 60 soru (156.0 puan)\n\nTeste başla: {url}",
        "info_xorijiy": "🌍 <b>Yabancı Dil Yarışması ve Laboratuvar</b>\n• 2 takım (5'er üye), 30 soruluk test (50.0 puan).\n\nAç: {url}",
        "info_help": "Platform adresi: {url}\nMenüyü açmak için /start komutunu gönderin.",
        "lang_saved": "Dil kaydedildi: Türkçe 🇹🇷",
    },
}


def get_user_lang(user_id: int) -> str:
    lang = user_languages.get(user_id)
    if lang in I18N_BOT:
        return lang
    u = registered_users.get(user_id)
    if u and u.get("lang") in I18N_BOT:
        return u["lang"]
    return "uz"


def tr_bot(user_id: int, key: str, **kwargs) -> str:
    lang = get_user_lang(user_id)
    text = I18N_BOT.get(lang, I18N_BOT["uz"]).get(key, I18N_BOT["uz"].get(key, ""))
    return text.format(**kwargs) if kwargs else text


def web_app_url_for_lang(lang: str, user_id: int | None = None) -> str:
    sep = "&" if "?" in APP_URL else "?"
    safe = lang if lang in I18N_BOT else "uz"
    url = f"{APP_URL}{sep}lang={safe}"
    if user_id and user_id in registered_users:
        from urllib.parse import urlencode
        url += "&" + urlencode({"uid": str(user_id)})
    return url


def pedagog_web_app_url(
    lang: str = "uz",
    user_id: int | None = None,
    full_name: str | None = None,
    school: str | int | None = None,
) -> str:
    from urllib.parse import urlencode
    base = APP_URL.split("?", 1)[0].rstrip("/")
    safe = lang if lang in I18N_BOT else "uz"
    params: dict[str, str] = {"lang": safe}
    if user_id:
        params["uid"] = str(user_id)
    if full_name:
        params["name"] = str(full_name)
    if school is not None and str(school) != "":
        params["school"] = str(school)
    return f"{base}/pedagog?{urlencode(params)}"


def language_select_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🇬🇧 English", callback_data="set_lang_en"),
                InlineKeyboardButton(text="🇩🇪 Deutsch", callback_data="set_lang_de"),
            ],
            [
                InlineKeyboardButton(text="🇫🇷 Français", callback_data="set_lang_fr"),
                InlineKeyboardButton(text="🇷🇺 Русский", callback_data="set_lang_ru"),
            ],
            [
                InlineKeyboardButton(text="🇹🇷 Türkçe", callback_data="set_lang_tr"),
                InlineKeyboardButton(text="🇺🇿 O'zbekcha", callback_data="set_lang_uz"),
            ],
        ]
    )


def is_admin_user(user_id: int) -> bool:
    return user_id in authenticated_admins or user_id in ADMIN_IDS


def settings_menu_keyboard(lang: str = "uz") -> InlineKeyboardMarkup:
    labels = {
        "uz": ("🏅 Sertifikatim", "✏️ Profilni o'zgartirish", "🌐 Tilni o'zgartirish", "ℹ️ Yordam", "⬅️ Asosiy menyu"),
        "en": ("🏅 My Certificate", "✏️ Edit Profile", "🌐 Language", "ℹ️ Help", "⬅️ Main Menu"),
        "de": ("🏅 Mein Zertifikat", "✏️ Profil ändern", "🌐 Sprache", "ℹ️ Hilfe", "⬅️ Hauptmenü"),
        "fr": ("🏅 Mon Certificat", "✏️ Modifier profil", "🌐 Langue", "ℹ️ Aide", "⬅️ Menu principal"),
        "ru": ("🏅 Мой сертификат", "✏️ Изменить профиль", "🌐 Язык", "ℹ️ Помощь", "⬅️ Главное меню"),
        "tr": ("🏅 Sertifikam", "✏️ Profili Düzenle", "🌐 Dil", "ℹ️ Yardım", "⬅️ Ana Menü"),
    }.get(lang, ("🏅 Sertifikatim", "✏️ Profilni o'zgartirish", "🌐 Tilni o'zgartirish", "ℹ️ Yordam", "⬅️ Asosiy menyu"))
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=labels[0], callback_data="my_certificate_pdf")],
            [
                InlineKeyboardButton(text=labels[1], callback_data="edit_profile_start"),
                InlineKeyboardButton(text=labels[2], callback_data="open_lang_picker"),
            ],
            [
                InlineKeyboardButton(text=labels[3], callback_data="info_help"),
                InlineKeyboardButton(text=labels[4], callback_data="back_to_main_menu"),
            ],
        ]
    )


def main_menu_keyboard(lang: str = "uz", user_id: int | None = None) -> InlineKeyboardMarkup:
    t = I18N_BOT.get(lang, I18N_BOT["uz"])
    lbl = {
        "uz": ("🔥 Kunlik savol", "🏆 Reyting", "🏅 Sertifikatim", "🧑‍💼 Rahbar testi", "⚙️ Sozlamalar", "🛠 Admin panel"),
        "en": ("🔥 Daily Quiz", "🏆 Ranking", "🏅 Certificate", "🧑‍💼 Leader Test", "⚙️ Settings", "🛠 Admin Panel"),
        "de": ("🔥 Tagesfrage", "🏆 Rangliste", "🏅 Zertifikat", "🧑‍💼 Leitungstest", "⚙️ Einstellungen", "🛠 Admin-Panel"),
        "fr": ("🔥 Quiz du jour", "🏆 Classement", "🏅 Certificat", "🧑‍💼 Test Direction", "⚙️ Paramètres", "🛠 Panneau Admin"),
        "ru": ("🔥 Вопрос дня", "🏆 Рейтинг", "🏅 Сертификат", "🧑‍💼 Тест руководителя", "⚙️ Настройки", "🛠 Админ-панель"),
        "tr": ("🔥 Günlük Soru", "🏆 Sıralama", "🏅 Sertifikam", "🧑‍💼 Müdür Testi", "⚙️ Ayarlar", "🛠 Yönetici Paneli"),
    }.get(lang, ("🔥 Kunlik savol", "🏆 Reyting", "🏅 Sertifikatim", "🧑‍💼 Rahbar testi", "⚙️ Sozlamalar", "🛠 Admin panel"))

    role = (registered_users.get(user_id) or {}).get("role", "O'quvchi") if user_id else "O'quvchi"
    is_adm = user_id is not None and is_admin_user(user_id)

    if role == "O'qituvchi":
        ped_btn_txt = {
            "uz": "🎓 Pedagoglar Portalini ochish",
            "ru": "🎓 Открыть Портал педагогов",
            "en": "🎓 Open Teachers Portal",
        }.get(lang, "🎓 Pedagoglar Portalini ochish")
        buttons: list[list[InlineKeyboardButton]] = [
            [InlineKeyboardButton(text=ped_btn_txt, web_app=WebAppInfo(url=pedagog_web_app_url(lang, user_id=user_id)))]
        ]
    else:
        buttons = [
            [InlineKeyboardButton(text=t["btn_open"], web_app=WebAppInfo(url=web_app_url_for_lang(lang, user_id=user_id)))]
        ]

    if role == "Maktab rahbari":
        buttons.append([
            InlineKeyboardButton(text=lbl[3], callback_data="leader_test_start"),
            InlineKeyboardButton(text=lbl[2], callback_data="my_certificate_pdf"),
        ])
        buttons.append([
            InlineKeyboardButton(text=lbl[1], callback_data="weekly_top_open"),
            InlineKeyboardButton(text=lbl[4], callback_data="open_settings_menu"),
        ])
    elif role == "O'qituvchi":
        buttons.append([
            InlineKeyboardButton(text=lbl[2], callback_data="my_certificate_pdf"),
            InlineKeyboardButton(text=lbl[1], callback_data="weekly_top_open"),
        ])
        buttons.append([
            InlineKeyboardButton(text=lbl[0], callback_data="daily_quiz_open"),
            InlineKeyboardButton(text=lbl[4], callback_data="open_settings_menu"),
        ])
    else:
        buttons.append([
            InlineKeyboardButton(text=lbl[0], callback_data="daily_quiz_open"),
            InlineKeyboardButton(text=lbl[1], callback_data="weekly_top_open"),
        ])
        buttons.append([
            InlineKeyboardButton(text=lbl[2], callback_data="my_certificate_pdf"),
            InlineKeyboardButton(text=lbl[4], callback_data="open_settings_menu"),
        ])

    if is_adm:
        buttons.append([InlineKeyboardButton(text=lbl[5], callback_data="open_admin_panel")])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


def admin_menu_keyboard(lang: str = "uz") -> InlineKeyboardMarkup:
    labels = {
        "uz": ("📥 Excel hisobot (.xls)", "🤖 Rahbarlar AI tahlili", "📊 Umumiy statistika"),
        "en": ("📥 Download Excel (.xls)", "🤖 Leaders AI Analysis", "📊 Overall Stats"),
        "de": ("📥 Excel herunterladen (.xls)", "🤖 Schulleitung KI-Analyse", "📊 Statistik"),
        "fr": ("📥 Télécharger Excel (.xls)", "🤖 Analyse IA Direction", "📊 Statistiques"),
        "ru": ("📥 Скачать Excel (.xls)", "🤖 ИИ-анализ руководителей", "📊 Общая статистика"),
        "tr": ("📥 Excel İndir (.xls)", "🤖 Müdürler YZ Analizi", "📊 Genel İstatistik"),
    }.get(lang, ("📥 Excel hisobot (.xls)", "🤖 Rahbarlar AI tahlili", "📊 Umumiy statistika"))
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=labels[0], callback_data="admin_export_xls")],
            [InlineKeyboardButton(text=labels[1], callback_data="admin_leaders_ai")],
            [InlineKeyboardButton(text=labels[2], callback_data="admin_stats")],
        ]
    )


def role_select_keyboard(
    lang: str = "uz",
    user_id: int | None = None,
    full_name: str | None = None,
    school: str | int | None = None,
) -> InlineKeyboardMarkup:
    t = I18N_BOT.get(lang, I18N_BOT["uz"])
    ped_url = pedagog_web_app_url(lang, user_id=user_id, full_name=full_name, school=school)
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=t["role_student"], callback_data="reg_role_O'quvchi")],
            [InlineKeyboardButton(text=t["role_teacher"], web_app=WebAppInfo(url=ped_url))],
            [InlineKeyboardButton(text=t["role_leader"], callback_data="reg_role_Maktab rahbari")],
        ]
    )


async def prompt_registration(message: Message, state: FSMContext, lang: str = "uz") -> None:
    await state.clear()
    await state.update_data(lang=lang)
    await state.set_state(RegState.full_name)
    t = I18N_BOT.get(lang, I18N_BOT["uz"])
    await message.answer(t["welcome_reg"], parse_mode="HTML")


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    uid = message.from_user.id if message.from_user else None
    saved_lang = user_languages.get(uid) if uid else None
    # Ro'yxatdan o'tgan foydalanuvchiga darhol asosiy menyuni ko'rsatish
    if uid and uid in registered_users and saved_lang in I18N_BOT:
        u = registered_users[uid]
        t = I18N_BOT[saved_lang]
        prog = get_user_progress(uid)
        role_label = t.get(
            {"O'quvchi": "role_student", "O'qituvchi": "role_teacher", "Maktab rahbari": "role_leader"}.get(u.get("role", ""), "role_student"),
            u.get("role", ""),
        )
        today_done = prog.get("last_quiz_date") == _today_tashkent_str()
        action_hint = (
            "✅ Bugungi kunlik savol bajarilgan."
            if today_done
            else "💡 Bugungi tavsiya: <b>Kunlik savol</b>ga javob berib +15 XP oling!"
        )
        if u.get("role") == "Maktab rahbari":
            action_hint = "💡 Diagnostika uchun <b>Rahbar testi (50 unikal savol)</b> ni boshlashingiz mumkin."
        await message.answer(
            f"👋 <b>{html.escape(u['full_name'])}</b> · {u['school']}-maktab · {html.escape(role_label)}\n"
            f"🔥 {prog['streak']} kun streak · ⭐ {prog['xp']} XP\n\n"
            f"{action_hint}",
            reply_markup=main_menu_keyboard(saved_lang, user_id=uid),
            parse_mode="HTML",
        )
        return
    boot_copy = {
        "en": ("Initializing AI core...", "33 schools & 6 languages connected", "Zuhra AI Online!"),
        "de": ("KI-Kern wird gestartet...", "33 Schulen & 6 Sprachen verbunden", "Zuhra AI bereit!"),
        "fr": ("Activation du noyau IA...", "33 écoles et 6 langues connectées", "Zuhra AI prête !"),
        "ru": ("Активация ядра ИИ...", "33 школы и 6 языков подключены", "Zuhra AI готова!"),
        "tr": ("AI çekirdeği başlatılıyor...", "33 okul ve 6 dil bağlandı", "Zuhra AI hazır!"),
        "uz": ("Neyron yadro faollashmoqda...", "33 maktab va 6 til ulandi", "Zuhra AI tayyor!"),
    }
    b1, b2, b3 = boot_copy.get(saved_lang or "", ("AI Core Initializing...", "33 Schools · 6 Languages · 2026", "Zuhra AI Ready!"))
    frames = [
        f"🤖 <b>Zuhra AI</b> · <code>[███░░░░░░░] 30%</code>\n⚡ {b1}",
        f"🤖⚡ <b>Zuhra AI</b> · <code>[███████░░░] 75%</code>\n🛰 {b2}",
        (
            f"🤖✨ <b>{b3}</b> · <code>[██████████] 100%</code>\n"
            "Karmana Education Quality Platform · 2026\n\n"
            "🌐 Tilni tanlang / Choose language / Sprache wählen / Choisissez la langue / Выберите язык / Dil seçin:"
        ),
    ]
    boot_msg = None
    try:
        boot_msg = await message.answer(frames[0], parse_mode="HTML")
        await asyncio.sleep(0.32)
        await boot_msg.edit_text(frames[1], parse_mode="HTML")
        await asyncio.sleep(0.32)
        await boot_msg.edit_text(
            frames[2],
            reply_markup=language_select_keyboard(),
            parse_mode="HTML",
        )
    except Exception:
        if boot_msg is None:
            await message.answer(
                frames[2],
                reply_markup=language_select_keyboard(),
                parse_mode="HTML",
            )
        else:
            try:
                await boot_msg.edit_reply_markup(reply_markup=language_select_keyboard())
            except Exception:
                await message.answer(
                    frames[2],
                    reply_markup=language_select_keyboard(),
                    parse_mode="HTML",
                )


@router.callback_query(F.data == "open_lang_picker")
async def cb_open_lang_picker(callback: CallbackQuery) -> None:
    if callback.message:
        await callback.message.answer(
            "🌐 Tilni tanlang / Choose language / Sprache wählen / Choisissez la langue / Выберите язык / Dil seçin:",
            reply_markup=language_select_keyboard(),
        )
    await callback.answer()


@router.callback_query(F.data.startswith("set_lang_"))
async def cb_set_lang(callback: CallbackQuery, state: FSMContext) -> None:
    lang = callback.data.replace("set_lang_", "", 1)
    if lang not in I18N_BOT:
        lang = "uz"
    user_id = callback.from_user.id
    user_languages[user_id] = lang
    if user_id in registered_users:
        registered_users[user_id]["lang"] = lang
    save_data_store()

    t = I18N_BOT[lang]
    await callback.answer(t["lang_saved"])
    if not callback.message:
        return

    if user_id in registered_users:
        await state.clear()
        u = registered_users[user_id]
        role_label = t.get(
            {"O'quvchi": "role_student", "O'qituvchi": "role_teacher", "Maktab rahbari": "role_leader"}.get(u.get("role", ""), "role_student"),
            u.get("role", ""),
        )
        await callback.message.answer(
            t["welcome_back"].format(name=html.escape(u["full_name"]), school=u["school"], role=html.escape(role_label)),
            reply_markup=main_menu_keyboard(lang, user_id=user_id),
            parse_mode="HTML",
        )
    else:
        await prompt_registration(callback.message, state, lang)


@router.message(Command("admin"))
async def cmd_admin(message: Message) -> None:
    user_id = message.from_user.id
    parts = (message.text or "").strip().split(maxsplit=1)
    if len(parts) == 2 and _verify_admin_pin(parts[1]):
        authenticated_admins.add(user_id)

    if not is_admin_user(user_id):
        unauth_txt = {
            "uz": "🔐 Admin paneliga kirish uchun PIN kod bilan yozing:\n<code>/admin PIN_KOD</code>",
            "en": "🔐 To enter the Admin panel, send your PIN code:\n<code>/admin PIN_CODE</code>",
            "de": "🔐 Für das Admin-Panel bitte mit PIN schreiben:\n<code>/admin PIN_CODE</code>",
            "fr": "🔐 Pour ouvrir le panneau Admin, envoyez le code PIN :\n<code>/admin CODE_PIN</code>",
            "ru": "🔐 Для входа в админ-панель введите PIN-код:\n<code>/admin PIN_КОД</code>",
            "tr": "🔐 Yönetici paneline girmek için PIN kodunu yazın:\n<code>/admin PIN_KODU</code>",
        }.get(get_user_lang(user_id), "🔐 <code>/admin PIN</code>")
        await message.answer(unauth_txt, parse_mode="HTML")
        return

    leader_count = sum(1 for r in test_results if r.get("role") == "Maktab rahbari")
    lang = get_user_lang(user_id)
    admin_hdr = {
        "uz": "🛠 <b>Admin boshqaruv paneli</b>\n\n👥 Botdan ro'yxatdan o'tganlar: <b>{u}</b>\n📝 Jami test natijalari: <b>{r}</b>\n🧑‍💼 Rahbarlar testlari: <b>{l}</b>",
        "en": "🛠 <b>Admin Panel</b>\n\n👥 Registered users: <b>{u}</b>\n📝 Total test results: <b>{r}</b>\n🧑‍💼 Leader tests (AI): <b>{l}</b>",
        "de": "🛠 <b>Admin-Panel</b>\n\n👥 Registrierte Nutzer: <b>{u}</b>\n📝 Testergebnisse gesamt: <b>{r}</b>\n🧑‍💼 Schulleitungstests (KI): <b>{l}</b>",
        "fr": "🛠 <b>Panneau Admin</b>\n\n👥 Utilisateurs inscrits : <b>{u}</b>\n📝 Résultats de tests : <b>{r}</b>\n🧑‍💼 Tests direction (IA) : <b>{l}</b>",
        "ru": "🛠 <b>Админ-панель</b>\n\n👥 Зарегистрировано пользователей: <b>{u}</b>\n📝 Всего результатов тестов: <b>{r}</b>\n🧑‍💼 Тесты руководителей (ИИ): <b>{l}</b>",
        "tr": "🛠 <b>Yönetici Paneli</b>\n\n👥 Kayıtlı kullanıcılar: <b>{u}</b>\n📝 Toplam test sonuçları: <b>{r}</b>\n🧑‍💼 Müdür testleri (YZ): <b>{l}</b>",
    }[lang].format(u=len(registered_users), r=len(test_results), l=leader_count)
    await message.answer(
        admin_hdr,
        reply_markup=admin_menu_keyboard(lang),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "open_settings_menu")
async def cb_open_settings_menu(callback: CallbackQuery) -> None:
    lang = get_user_lang(callback.from_user.id)
    title = {
        "uz": "⚙️ <b>Sozlamalar va profil</b>\nQuyidagi bo'limni tanlang:",
        "en": "⚙️ <b>Settings & Profile</b>\nChoose an option:",
        "de": "⚙️ <b>Einstellungen & Profil</b>\nOption wählen:",
        "fr": "⚙️ <b>Paramètres & Profil</b>\nChoisissez une option :",
        "ru": "⚙️ <b>Настройки и профиль</b>\nВыберите раздел:",
        "tr": "⚙️ <b>Ayarlar ve Profil</b>\nBir seçenek belirleyin:",
    }.get(lang, "⚙️ <b>Sozlamalar</b>")
    await callback.answer()
    if callback.message:
        try:
            await callback.message.edit_text(title, reply_markup=settings_menu_keyboard(lang), parse_mode="HTML")
        except Exception:
            await callback.message.answer(title, reply_markup=settings_menu_keyboard(lang), parse_mode="HTML")


@router.callback_query(F.data == "back_to_main_menu")
async def cb_back_to_main_menu(callback: CallbackQuery) -> None:
    uid = callback.from_user.id
    lang = get_user_lang(uid)
    u = registered_users.get(uid) or {}
    prog = get_user_progress(uid)
    name = html.escape(str(u.get("full_name") or "Foydalanuvchi"))
    school = u.get("school", "")
    txt = f"👋 <b>{name}</b> · {school}-maktab\n🔥 {prog['streak']} kun streak · ⭐ {prog['xp']} XP"
    await callback.answer()
    if callback.message:
        try:
            await callback.message.edit_text(txt, reply_markup=main_menu_keyboard(lang, user_id=uid), parse_mode="HTML")
        except Exception:
            await callback.message.answer(txt, reply_markup=main_menu_keyboard(lang, user_id=uid), parse_mode="HTML")


@router.message(Command("profile"))
async def cmd_profile(message: Message, state: FSMContext) -> None:
    if not message.from_user:
        return
    lang = get_user_lang(message.from_user.id)
    await state.clear()
    await prompt_registration(message, state, lang)


@router.callback_query(F.data == "edit_profile_start")
async def cb_edit_profile_start(callback: CallbackQuery, state: FSMContext) -> None:
    lang = get_user_lang(callback.from_user.id)
    await state.clear()
    await callback.answer()
    if callback.message:
        await prompt_registration(callback.message, state, lang)


@router.callback_query(F.data == "open_admin_panel")
async def cb_open_admin_panel(callback: CallbackQuery) -> None:
    user_id = callback.from_user.id
    lang = get_user_lang(user_id)
    denied = {"uz": "Ruxsat yo'q!", "en": "Access denied!", "de": "Zugriff verweigert!", "fr": "Accès refusé !", "ru": "Доступ запрещён!", "tr": "Erişim reddedildi!"}.get(lang, "Access denied!")
    if not is_admin_user(user_id):
        await callback.answer(denied, show_alert=True)
        return
    leader_count = sum(1 for r in test_results if r.get("role") == "Maktab rahbari")
    admin_hdr = {
        "uz": "🛠 <b>Admin boshqaruv paneli</b>\n\n👥 Botdan ro'yxatdan o'tganlar: <b>{u}</b>\n📝 Jami test natijalari: <b>{r}</b>\n🧑‍💼 Rahbarlar testlari: <b>{l}</b>",
        "en": "🛠 <b>Admin Panel</b>\n\n👥 Registered users: <b>{u}</b>\n📝 Total test results: <b>{r}</b>\n🧑‍💼 Leader tests (AI): <b>{l}</b>",
        "de": "🛠 <b>Admin-Panel</b>\n\n👥 Registrierte Nutzer: <b>{u}</b>\n📝 Testergebnisse gesamt: <b>{r}</b>\n🧑‍💼 Schulleitungstests (KI): <b>{l}</b>",
        "fr": "🛠 <b>Panneau Admin</b>\n\n👥 Utilisateurs inscrits : <b>{u}</b>\n📝 Résultats de tests : <b>{r}</b>\n🧑‍💼 Tests direction (IA) : <b>{l}</b>",
        "ru": "🛠 <b>Админ-панель</b>\n\n👥 Зарегистрировано пользователей: <b>{u}</b>\n📝 Всего результатов тестов: <b>{r}</b>\n🧑‍💼 Тесты руководителей (ИИ): <b>{l}</b>",
        "tr": "🛠 <b>Yönetici Paneli</b>\n\n👥 Kayıtlı kullanıcılar: <b>{u}</b>\n📝 Toplam test sonuçları: <b>{r}</b>\n🧑‍💼 Müdür testleri (YZ): <b>{l}</b>",
    }[lang].format(u=len(registered_users), r=len(test_results), l=leader_count)
    if callback.message:
        await callback.message.answer(
            admin_hdr,
            reply_markup=admin_menu_keyboard(lang),
            parse_mode="HTML",
        )
    await callback.answer()


@router.callback_query(F.data == "admin_stats")
async def cb_admin_stats(callback: CallbackQuery) -> None:
    lang = get_user_lang(callback.from_user.id)
    denied = {"uz": "Ruxsat yo'q!", "en": "Access denied!", "de": "Zugriff verweigert!", "fr": "Accès refusé !", "ru": "Доступ запрещён!", "tr": "Erişim reddedildi!"}.get(lang, "Access denied!")
    if not is_admin_user(callback.from_user.id):
        await callback.answer(denied, show_alert=True)
        return
    leader_count = sum(1 for r in test_results if r.get("role") == "Maktab rahbari")
    stats_tpl = {
        "uz": "📊 <b>Platforma statistikasi</b>\n• Ro'yxatdan o'tganlar: <b>{u}</b>\n• Jami testlar: <b>{r}</b>\n• Rahbarlar testlari: <b>{l}</b>",
        "en": "📊 <b>Platform Statistics</b>\n• Registered users: <b>{u}</b>\n• Total tests: <b>{r}</b>\n• Leader tests: <b>{l}</b>",
        "de": "📊 <b>Plattformstatistik</b>\n• Registrierte Nutzer: <b>{u}</b>\n• Tests gesamt: <b>{r}</b>\n• Schulleitungstests: <b>{l}</b>",
        "fr": "📊 <b>Statistiques de la plateforme</b>\n• Utilisateurs inscrits : <b>{u}</b>\n• Tests totaux : <b>{r}</b>\n• Tests direction : <b>{l}</b>",
        "ru": "📊 <b>Статистика платформы</b>\n• Зарегистрировано: <b>{u}</b>\n• Всего тестов: <b>{r}</b>\n• Тесты руководителей: <b>{l}</b>",
        "tr": "📊 <b>Platform İstatistikleri</b>\n• Kayıtlı kullanıcılar: <b>{u}</b>\n• Toplam test: <b>{r}</b>\n• Müdür testleri: <b>{l}</b>",
    }.get(lang, "📊 <b>Statistics</b>\n• Users: {u} | Tests: {r} | Leaders: {l}")
    if callback.message:
        await callback.message.answer(stats_tpl.format(u=len(registered_users), r=len(test_results), l=leader_count), parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data == "admin_export_xls")
async def cb_admin_export_xls(callback: CallbackQuery) -> None:
    lang = get_user_lang(callback.from_user.id)
    denied = {"uz": "Ruxsat yo'q!", "en": "Access denied!", "de": "Zugriff verweigert!", "fr": "Accès refusé !", "ru": "Доступ запрещён!", "tr": "Erişim reddedildi!"}.get(lang, "Access denied!")
    if not is_admin_user(callback.from_user.id):
        await callback.answer(denied, show_alert=True)
        return
    file_bytes, ext, _ = generate_admin_xlsx_bytes()
    filename = f"karmana_admin_hisobot_{datetime.now().strftime('%Y-%m-%d_%H-%M')}.{ext}"
    caption_tpl = {
        "uz": "📥 <b>Excel hisobot tayyor ({ext})!</b>\n👥 Foydalanuvchilar: {u} | 📝 Test natijalari: {r}",
        "en": "📥 <b>Excel report ready ({ext})!</b>\n👥 Users: {u} | 📝 Test results: {r}",
        "de": "📥 <b>Excel-Bericht bereit ({ext})!</b>\n👥 Nutzer: {u} | 📝 Testergebnisse: {r}",
        "fr": "📥 <b>Rapport Excel prêt ({ext}) !</b>\n👥 Utilisateurs : {u} | 📝 Résultats : {r}",
        "ru": "📥 <b>Excel-отчёт готов ({ext})!</b>\n👥 Пользователи: {u} | 📝 Результаты: {r}",
        "tr": "📥 <b>Excel raporu hazır ({ext})!</b>\n👥 Kullanıcılar: {u} | 📝 Sonuçlar: {r}",
    }.get(lang, "📥 <b>Excel report ({ext})</b>\n👥 {u} | 📝 {r}")
    sent_msg = {
        "uz": "Excel fayl yuborildi!",
        "en": "Excel file sent!",
        "de": "Excel-Datei gesendet!",
        "fr": "Fichier Excel envoyé !",
        "ru": "Файл Excel отправлен!",
        "tr": "Excel dosyası gönderildi!",
    }.get(lang, "Sent!")
    if callback.message:
        await callback.message.answer_document(
            document=BufferedInputFile(file_bytes, filename=filename),
            caption=caption_tpl.format(ext=ext.upper(), u=len(registered_users), r=len(test_results)),
            parse_mode="HTML",
        )
    await callback.answer(sent_msg)


@router.callback_query(F.data == "admin_leaders_ai")
async def cb_admin_leaders_ai(callback: CallbackQuery) -> None:
    lang = get_user_lang(callback.from_user.id)
    denied = {"uz": "Ruxsat yo'q!", "en": "Access denied!", "de": "Zugriff verweigert!", "fr": "Accès refusé !", "ru": "Доступ запрещён!", "tr": "Erişim reddedildi!"}.get(lang, "Access denied!")
    if not is_admin_user(callback.from_user.id):
        await callback.answer(denied, show_alert=True)
        return
    leader_rows = [r for r in test_results if r.get("role") == "Maktab rahbari"]
    if not leader_rows:
        empty_txt = {
            "uz": "Hozircha maktab rahbarlari tomonidan test topshirilmagan.",
            "en": "No school leaders have completed the test yet.",
            "de": "Noch keine Schulleitungstests vorhanden.",
            "fr": "Aucun test de direction n'a encore été soumis.",
            "ru": "Пока нет результатов тестов руководителей школ.",
            "tr": "Henüz okul müdürü testi tamamlanmadı.",
        }.get(lang, "No leader tests yet.")
        if callback.message:
            await callback.message.answer(empty_txt)
        await callback.answer()
        return

    hdr_tpl = {
        "uz": "🤖 <b>Maktab rahbari #{i} — AI tahlil</b>\n\n",
        "en": "🤖 <b>School Leader #{i} — AI Analysis</b>\n\n",
        "de": "🤖 <b>Schulleitung #{i} — KI-Analyse</b>\n\n",
        "fr": "🤖 <b>Direction #{i} — Analyse IA</b>\n\n",
        "ru": "🤖 <b>Руководитель #{i} — ИИ-анализ</b>\n\n",
        "tr": "🤖 <b>Okul Müdürü #{i} — YZ Analizi</b>\n\n",
    }.get(lang, "🤖 <b>Leader #{i}</b>\n\n")
    for idx, rec in enumerate(leader_rows[:5], start=1):
        if callback.message:
            await callback.message.answer(
                hdr_tpl.format(i=idx) + build_leader_ai_summary_text(rec),
                parse_mode="HTML",
            )
    if len(leader_rows) > 5 and callback.message:
        more_tpl = {
            "uz": "Jami {n} ta rahbar testi bor. To'liq ro'yxat Excel hisobotda mavjud.",
            "en": "Total {n} leader tests. Full list is in the Excel report.",
            "de": "Insgesamt {n} Schulleitungstests. Vollständige Liste im Excel-Bericht.",
            "fr": "Total {n} tests de direction. Liste complète dans le rapport Excel.",
            "ru": "Всего {n} тестов руководителей. Полный список в отчёте Excel.",
            "tr": "Toplam {n} müdür testi. Tam liste Excel raporunda.",
        }.get(lang, "Total {n} leader tests.")
        await callback.message.answer(more_tpl.format(n=len(leader_rows)))
    await callback.answer()


@router.message(RegState.full_name)
async def reg_full_name(message: Message, state: FSMContext) -> None:
    user_id = message.from_user.id
    lang = get_user_lang(user_id)
    name = (message.text or "").strip()
    if len(name) < 3:
        await message.answer(tr_bot(user_id, "name_err"))
        return
    await state.update_data(full_name=name, lang=lang)
    await state.set_state(RegState.school)
    await message.answer(tr_bot(user_id, "ask_school"), parse_mode="HTML")


@router.message(RegState.school)
async def reg_school(message: Message, state: FSMContext) -> None:
    user_id = message.from_user.id
    lang = get_user_lang(user_id)
    text = (message.text or "").strip()
    if not text.isdigit() or not (1 <= int(text) <= 33):
        await message.answer(tr_bot(user_id, "school_err"), parse_mode="HTML")
        return
    await state.update_data(school=int(text), lang=lang)
    await state.set_state(RegState.role)
    reg_data = await state.get_data()
    # Save user's basic profile immediately so Pedagoglar Portali opens with their real data
    if user_id and reg_data.get("full_name"):
        registered_users[user_id] = {
            **(registered_users.get(user_id) or {}),
            "full_name": reg_data["full_name"],
            "school": int(text),
            "role": (registered_users.get(user_id) or {}).get("role", "O'qituvchi"),
            "lang": lang,
            "username": f"@{message.from_user.username}" if (message.from_user and message.from_user.username) else "—",
            "registered_at": (registered_users.get(user_id) or {}).get("registered_at") or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        user_languages[user_id] = lang
        save_data_store()
    await message.answer(
        tr_bot(user_id, "ask_role"),
        reply_markup=role_select_keyboard(lang, user_id=user_id, full_name=reg_data.get("full_name"), school=int(text)),
        parse_mode="HTML",
    )


@router.callback_query(RegState.role, F.data.startswith("reg_role_"))
async def reg_role(callback: CallbackQuery, state: FSMContext) -> None:
    role = callback.data.replace("reg_role_", "", 1)
    user_id = callback.from_user.id
    lang = get_user_lang(user_id)
    t = I18N_BOT[lang]
    data = await state.get_data()
    if not data.get("full_name") or not data.get("school"):
        await callback.answer(t["reg_restart"], show_alert=True)
        if callback.message:
            await prompt_registration(callback.message, state, lang)
        return

    username = f"@{callback.from_user.username}" if callback.from_user.username else "—"
    registered_users[user_id] = {
        "full_name": data["full_name"],
        "school": data["school"],
        "role": role,
        "lang": lang,
        "username": username,
        "registered_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    user_languages[user_id] = lang
    save_data_store()
    await state.clear()
    role_label = t.get(
        {"O'quvchi": "role_student", "O'qituvchi": "role_teacher", "Maktab rahbari": "role_leader"}.get(role, "role_student"),
        role,
    )
    if callback.message:
        await callback.message.edit_text(
            t["reg_done"].format(name=html.escape(data["full_name"]), school=data["school"], role=html.escape(role_label)),
            reply_markup=main_menu_keyboard(lang, user_id=user_id),
            parse_mode="HTML",
        )
    await callback.answer(t["reg_toast"])



@router.message(Command("pedagog"))
async def cmd_pedagog_portal(message: Message) -> None:
    uid = message.from_user.id if message.from_user else None
    lang = get_user_lang(uid) if uid else "uz"
    url = pedagog_web_app_url(lang, user_id=uid)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="🎓 Pedagoglar Portalini ochish", web_app=WebAppInfo(url=url))]]
    )
    await message.answer(
        "🎓 <b>Pedagoglar Portali Web App</b> tayyor! Ochish uchun quyidagi tugmani bosing:",
        reply_markup=kb,
        parse_mode="HTML",
    )


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(tr_bot(message.from_user.id, "help"), parse_mode="HTML")


@router.message(Command("status"))
async def cmd_status(message: Message) -> None:
    lang = get_user_lang(message.from_user.id)
    await message.answer(tr_bot(message.from_user.id, "status", url=web_app_url_for_lang(lang)), parse_mode="HTML")


@router.callback_query(F.data == "info_ranking")
async def cb_ranking(callback: CallbackQuery) -> None:
    lang = get_user_lang(callback.from_user.id)
    if callback.message:
        await callback.message.answer(
            tr_bot(callback.from_user.id, "info_rank", url=web_app_url_for_lang(lang)),
            parse_mode="HTML",
        )
    await callback.answer()


@router.callback_query(F.data == "info_abitur")
async def cb_abitur(callback: CallbackQuery) -> None:
    lang = get_user_lang(callback.from_user.id)
    if callback.message:
        await callback.message.answer(
            tr_bot(callback.from_user.id, "info_abitur", url=web_app_url_for_lang(lang)),
            parse_mode="HTML",
        )
    await callback.answer()


@router.callback_query(F.data == "info_xorijiy")
async def cb_xorijiy(callback: CallbackQuery) -> None:
    lang = get_user_lang(callback.from_user.id)
    if callback.message:
        await callback.message.answer(
            tr_bot(callback.from_user.id, "info_xorijiy", url=web_app_url_for_lang(lang)),
            parse_mode="HTML",
        )
    await callback.answer()


@router.callback_query(F.data == "info_help")
async def cb_help(callback: CallbackQuery) -> None:
    lang = get_user_lang(callback.from_user.id)
    if callback.message:
        await callback.message.answer(tr_bot(callback.from_user.id, "info_help", url=web_app_url_for_lang(lang)))
    await callback.answer()


_html_etag_cache: dict[str, str] = {}


async def handle_index(request: web.Request) -> web.Response:
    lang = request.query.get("lang", "uz").strip().lower()
    if lang not in I18N_BOT:
        lang = "uz"
    uid_raw = request.query.get("uid", "").strip()
    profile_js = "window.__tgBotProfile = null;"
    if uid_raw.isdigit() and int(uid_raw) in registered_users:
        u = registered_users[int(uid_raw)]
        prof_obj = {
            "name": str(u.get("full_name", "")),
            "school": str(u.get("school", "")),
            "role": str(u.get("role", "")),
        }
        profile_js = f"window.__tgBotProfile = {json.dumps(prof_obj, ensure_ascii=False)};"
    html_out = PLATFORM_HTML.replace(
        'window.__platformLang = "uz";',
        f'window.__platformLang = "{lang}"; {profile_js}',
        1,
    )
    if uid_raw.isdigit():
        return web.Response(
            text=html_out,
            content_type="text/html",
            charset="utf-8",
            headers={"Cache-Control": "no-store"},
        )
    etag = _html_etag_cache.get(lang)
    if not etag:
        etag = f'"{hashlib.md5(html_out.encode("utf-8")).hexdigest()}"'
        _html_etag_cache[lang] = etag
    if request.headers.get("If-None-Match") == etag:
        return web.Response(status=304, headers={"ETag": etag, "Cache-Control": "no-cache"})
    return web.Response(
        text=html_out,
        content_type="text/html",
        charset="utf-8",
        headers={"ETag": etag, "Cache-Control": "no-cache"},
    )


# === ICHKI INTEGRATSIYA: PEDAGOGLAR PORTALI WEB APP ===
_PEDAGOG_ETAG = '"08d1bb592c507f055332133bd482361a"'
_PEDAGOG_GZ_B64 = (
"""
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
X/z/y36lW9RkAQA=
"""
)

_pedagog_html_cache: dict[str, bytes] = {}

# === ICHKI INTEGRATSIYA: 2026-YIL BAHORGI ATTESTATSIYA NATIJALARI (33 MAKTAB, 755 PEDAGOG) ===
_ATTESTATSIYA_GZ_B64 = (
"""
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
"""
)

_attestatsiya_html_cache: dict[str, bytes] = {}


def _get_attestatsiya_payload() -> tuple[bytes, bytes]:
    """Ichiga joylashtirilgan 2026-yil bahorgi attestatsiya interaktiv sahifasini keshlaydi."""
    if "gz" not in _attestatsiya_html_cache:
        import gzip as _gzip
        gz_raw = base64.b64decode("".join(_ATTESTATSIYA_GZ_B64.split()))
        _attestatsiya_html_cache["gz"] = gz_raw
        _attestatsiya_html_cache["raw"] = _gzip.decompress(gz_raw)
    return _attestatsiya_html_cache["gz"], _attestatsiya_html_cache["raw"]


async def handle_attestatsiya_dashboard(request: web.Request) -> web.Response:
    """2026-yil bahorgi attestatsiya natijalari (33 ta maktab, 755 nafar pedagog) interaktiv sahifasini uzatadi."""
    gz_raw, raw_bytes = _get_attestatsiya_payload()
    accept_enc = request.headers.get("Accept-Encoding", "").lower()
    if "gzip" in accept_enc:
        return web.Response(
            body=gz_raw,
            content_type="text/html",
            charset="utf-8",
            headers={
                "Content-Encoding": "gzip",
                "Cache-Control": "public, max-age=3600",
                "X-Content-Type-Options": "nosniff",
            },
        )
    return web.Response(
        body=raw_bytes,
        content_type="text/html",
        charset="utf-8",
        headers={
            "Cache-Control": "public, max-age=3600",
            "X-Content-Type-Options": "nosniff",
        },
    )



def _get_pedagog_payload() -> tuple[bytes, bytes]:
    """Ichiga joylashtirilgan Pedagoglar Portali Web App ni xotirada keshlaydi."""
    if "gz" not in _pedagog_html_cache:
        import gzip as _gzip
        gz_raw = base64.b64decode("".join(_PEDAGOG_GZ_B64.split()))
        _pedagog_html_cache["gz"] = gz_raw
        _pedagog_html_cache["raw"] = _gzip.decompress(gz_raw)
    return _pedagog_html_cache["gz"], _pedagog_html_cache["raw"]


async def handle_pedagog_portal(request: web.Request) -> web.Response:
    """Pedagoglar Portali Web App sahifasini tezkor uzatadi."""
    lang = request.query.get("lang", "uz").strip().lower()
    if lang not in I18N_BOT:
        lang = "uz"
    uid_raw = request.query.get("uid", "").strip()
    name_q = request.query.get("name", "").strip()
    school_q = request.query.get("school", "").strip()

    prof_obj = None
    if uid_raw.isdigit() and int(uid_raw) in registered_users:
        u = registered_users[int(uid_raw)]
        prof_obj = {
            "name": str(u.get("full_name", "")),
            "school": str(u.get("school", "")),
            "role": "O'qituvchi",
            "uid": str(uid_raw),
        }
    elif name_q or school_q:
        prof_obj = {
            "name": name_q,
            "school": school_q,
            "role": "O'qituvchi",
            "uid": uid_raw if uid_raw.isdigit() else "",
        }

    gz_raw, html_raw = _get_pedagog_payload()
    if prof_obj is not None:
        inject = f'<script>window.__platformLang={json.dumps(lang)};window.__tgBotProfile={json.dumps(prof_obj, ensure_ascii=False)};</script>'
        html_text = html_raw.decode("utf-8").replace("</head>", inject + "</head>", 1)
        return web.Response(
            text=html_text,
            content_type="text/html",
            charset="utf-8",
            headers={"Cache-Control": "no-store"},
        )

    if request.headers.get("If-None-Match") == _PEDAGOG_ETAG:
        return web.Response(status=304, headers={"ETag": _PEDAGOG_ETAG, "Cache-Control": "no-cache"})

    accept_enc = request.headers.get("Accept-Encoding", "")
    if "gzip" in accept_enc:
        return web.Response(
            body=gz_raw,
            content_type="text/html",
            charset="utf-8",
            headers={
                "Content-Encoding": "gzip",
                "ETag": _PEDAGOG_ETAG,
                "Cache-Control": "no-cache",
            },
        )
    return web.Response(
        body=html_raw,
        content_type="text/html",
        charset="utf-8",
        headers={
            "ETag": _PEDAGOG_ETAG,
            "Cache-Control": "no-cache",
        },
    )



async def handle_health(request: web.Request) -> web.Response:
    return web.Response(text="OK", status=200)


# === SERVER-SIDE AI VOICE TTS PROXY (/api/tts) ===
_tts_cache: dict[tuple[str, str], bytes] = {}
_TTS_CACHE_MAX = 250
_TTS_LANG_MAP = {
    "uz": "uz",
    "en": "en",
    "de": "de",
    "fr": "fr",
    "ru": "ru",
    "tr": "tr",
}


async def handle_tts(request: web.Request) -> web.Response:
    if not _check_rate_limit(request, "tts", limit=30, window_sec=60):
        return web.Response(status=429, text="Too many requests")
    lang = request.query.get("lang", "uz").strip().lower()
    text = request.query.get("text", "").strip()
    if not text:
        return web.Response(status=400, text="Missing text")
    text = text[:190]
    tl = _TTS_LANG_MAP.get(lang, "en")
    cache_key = (tl, text)
    cached_audio = _tts_cache.get(cache_key)
    if cached_audio:
        return web.Response(
            body=cached_audio,
            content_type="audio/mpeg",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    tts_url = "https://translate.google.com/translate_tts"
    params = {
        "ie": "UTF-8",
        "client": "tw-ob",
        "tl": tl,
        "q": text,
    }
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Linux; Android 13; Mobile) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36"
        ),
        "Referer": "https://translate.google.com/",
    }
    try:
        session = http_session
        if session is None or session.closed:
            session = ClientSession()
            _own_session = True
        else:
            _own_session = False
        try:
            async with session.get(tts_url, params=params, headers=headers, timeout=ClientTimeout(total=10)) as resp:
                if resp.status == 200:
                    audio_bytes = await resp.read()
                    if audio_bytes and len(audio_bytes) > 500:
                        if len(_tts_cache) >= _TTS_CACHE_MAX:
                            for k in list(_tts_cache.keys())[:40]:
                                _tts_cache.pop(k, None)
                        _tts_cache[cache_key] = audio_bytes
                        return web.Response(
                            body=audio_bytes,
                            content_type="audio/mpeg",
                            headers={"Cache-Control": "public, max-age=86400"},
                        )
                logging.warning("TTS HTTP %s for lang=%s", resp.status, tl)
        finally:
            if _own_session:
                await session.close()
    except Exception as e:
        logging.warning("TTS error for lang=%s: %s", tl, e)

    return web.Response(status=502, text="TTS unavailable")



# === LIVE SERVER-SIDE TRANSLATION (6 LANGUAGES: uz/en/de/fr/ru/tr) ===
import time as _time

translation_cache: dict[tuple[str, str], str] = {}
TRANSLATE_CACHE_MAX = 20000
_google_cooldown_until: float = 0.0
_BATCH_SEP = "\n[[[§]]]\n"


def _cache_put(target_lang: str, orig: str, translated: str) -> None:
    if not translated or translated.strip().lower() == orig.strip().lower():
        return
    if len(translation_cache) >= TRANSLATE_CACHE_MAX:
        for k in list(translation_cache.keys())[:3000]:
            translation_cache.pop(k, None)
    translation_cache[(target_lang, orig)] = translated.strip()


async def _translate_chunk_via_providers(
    session: ClientSession,
    joined_text: str,
    target_lang: str,
) -> str | None:
    global _google_cooldown_until

    # Optional official Google Cloud Translation API (if GOOGLE_TRANSLATE_API_KEY env var is set)
    api_key = os.environ.get("GOOGLE_TRANSLATE_API_KEY", "").strip()
    if api_key:
        try:
            url = f"https://translation.googleapis.com/language/translate/v2?key={api_key}"
            payload = {"q": joined_text, "source": "uz", "target": target_lang, "format": "text"}
            async with session.post(url, json=payload, timeout=ClientTimeout(total=10)) as resp:
                if resp.status == 200:
                    data = await resp.json(content_type=None)
                    tr_list = ((data or {}).get("data") or {}).get("translations") or []
                    if tr_list and tr_list[0].get("translatedText"):
                        return tr_list[0]["translatedText"]
        except Exception as e:
            logging.warning("Google Cloud Translate error for %s: %s", target_lang, e)

    # Optional Gemini API translation (if GEMINI_API_KEY env var is set)
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if gemini_key:
        try:
            lang_names = {"en": "English", "de": "German", "fr": "French", "ru": "Russian", "tr": "Turkish"}
            t_name = lang_names.get(target_lang, target_lang)
            g_url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={gemini_key}"
            prompt = (
                f"Translate the following Uzbek segments into {t_name}. "
                "Keep the exact separator '[[[§]]]' between segments, keep numbers, formulas, and symbols unchanged. "
                "Return ONLY the translated text:\n\n" + joined_text
            )
            g_payload = {"contents": [{"parts": [{"text": prompt}]}]}
            async with session.post(g_url, json=g_payload, timeout=ClientTimeout(total=15)) as resp:
                if resp.status == 200:
                    g_data = await resp.json(content_type=None)
                    cands = (g_data or {}).get("candidates") or []
                    if cands:
                        parts = ((cands[0].get("content") or {}).get("parts")) or []
                        if parts and parts[0].get("text"):
                            return parts[0]["text"].strip()
        except Exception as e:
            logging.warning("Gemini Translate error for %s: %s", target_lang, e)

    # Free Provider 1: Google Translate gtx (with 120s cooldown on HTTP 429)
    now = _time.monotonic()
    if now >= _google_cooldown_until:
        try:
            url = "https://translate.googleapis.com/translate_a/single"
            params = {
                "client": "gtx",
                "sl": "uz",
                "tl": target_lang,
                "dt": "t",
                "q": joined_text,
            }
            async with session.get(url, params=params, timeout=ClientTimeout(total=8)) as resp:
                if resp.status == 200:
                    data = await resp.json(content_type=None)
                    if isinstance(data, list) and data and isinstance(data[0], list):
                        return "".join(
                            part[0] for part in data[0] if isinstance(part, list) and part and part[0]
                        )
                elif resp.status == 429:
                    _google_cooldown_until = now + 120.0
                    logging.warning("Google Translate HTTP 429 for %s — pausing 120s and using fallback", target_lang)
                else:
                    logging.warning("Google Translate HTTP %s for %s", resp.status, target_lang)
        except Exception as e:
            logging.warning("Google Translate error for %s: %s", target_lang, e)

    # Free Provider 2: MyMemory API (batched delimiter request)
    try:
        mm_url = "https://api.mymemory.translated.net/get"
        mm_params = {"q": joined_text, "langpair": f"uz|{target_lang}"}
        async with session.get(mm_url, params=mm_params, timeout=ClientTimeout(total=10)) as resp:
            if resp.status == 200:
                mm_data = await resp.json(content_type=None)
                out = ((mm_data or {}).get("responseData") or {}).get("translatedText", "")
                if out and "MYMEMORY WARNING" not in out.upper():
                    return out
            elif resp.status == 429:
                logging.warning("MyMemory HTTP 429 for %s", target_lang)
    except Exception as e:
        logging.warning("MyMemory fallback error for %s: %s", target_lang, e)

    return None


async def handle_live_translate(request: web.Request) -> web.Response:
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Invalid JSON"}, status=400)

    target = str(data.get("target", "uz")).strip().lower()
    texts = data.get("texts", [])
    if not isinstance(texts, list):
        return web.json_response({"ok": False, "error": "texts must be a list"}, status=400)
    if target not in I18N_BOT or target == "uz" or not texts:
        return web.json_response({"ok": True, "target": target, "translations": [str(t) for t in texts]})

    safe_texts = [str(t) for t in texts[:80]]
    results = list(safe_texts)
    missing_indices: list[int] = []
    missing_items: list[str] = []

    for i, raw in enumerate(safe_texts):
        clean = raw.strip()
        if len(clean) < 2:
            continue
        cached = translation_cache.get((target, clean))
        if cached:
            results[i] = cached
        else:
            missing_indices.append(i)
            missing_items.append(clean)

    if not missing_items:
        return web.json_response({"ok": True, "target": target, "translations": results})

    # Pack uncached items into small chunks (max ~420 chars for MyMemory compatibility, 1 HTTP call per chunk!)
    chunks: list[list[tuple[int, str]]] = []
    cur_chunk: list[tuple[int, str]] = []
    cur_len = 0
    for idx, item in zip(missing_indices, missing_items):
        add_len = len(item) + len(_BATCH_SEP)
        if cur_chunk and cur_len + add_len > 420:
            chunks.append(cur_chunk)
            cur_chunk = []
            cur_len = 0
        cur_chunk.append((idx, item[:400]))
        cur_len += add_len
    if cur_chunk:
        chunks.append(cur_chunk)

    if not _check_rate_limit(request, "translate", limit=25, window_sec=60):
        return web.json_response({"ok": False, "error": "Too many requests"}, status=429)

    sem = asyncio.Semaphore(2)
    session = http_session
    _own_tr_session = session is None or session.closed
    if _own_tr_session:
        session = ClientSession()
    try:
        async def run_chunk(chunk: list[tuple[int, str]]) -> None:
            async with sem:
                joined = _BATCH_SEP.join(it for _, it in chunk)
                tr_joined = await _translate_chunk_via_providers(session, joined, target)
                if not tr_joined:
                    return
                parts = [p.strip() for p in tr_joined.split("[[[§]]]")]
                if len(parts) == len(chunk):
                    for (orig_idx, orig_text), tr_part in zip(chunk, parts):
                        if tr_part:
                            results[orig_idx] = tr_part
                            _cache_put(target, orig_text, tr_part)
                elif len(chunk) == 1:
                    orig_idx, orig_text = chunk[0]
                    results[orig_idx] = tr_joined.strip()
                    _cache_put(target, orig_text, tr_joined.strip())

        await asyncio.gather(*(run_chunk(c) for c in chunks))
    finally:
        if _own_tr_session:
            await session.close()

    return web.json_response({"ok": True, "target": target, "translations": results})


async def handle_save_result(request: web.Request) -> web.Response:
    if not _check_rate_limit(request, "results", limit=20, window_sec=60):
        return web.json_response({"ok": False, "error": "Too many requests"}, status=429)

    try:
        data = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Invalid JSON"}, status=400)

    if not isinstance(data, dict):
        return web.json_response({"ok": False, "error": "Invalid payload"}, status=400)

    user_key, tg_user = _resolve_request_user_key(request, data)
    if REQUIRE_INIT_DATA and tg_user is None:
        return web.json_response({"ok": False, "error": "Invalid Telegram initData"}, status=401)

    # Server tomonida ball va maydonlarni asosiy tekshirish
    try:
        score = float(data.get("score", 0))
        max_score = float(data.get("maxScore", 100))
        if max_score <= 0 or max_score > 250 or score < 0 or score > max_score + 0.5:
            return web.json_response({"ok": False, "error": "Score out of valid bounds"}, status=400)
        data["score"] = round(score, 2)
        data["maxScore"] = round(max_score, 2)
        data["pct"] = round(min(100.0, max(0.0, (score / max_score) * 100.0)), 1)
    except Exception:
        return web.json_response({"ok": False, "error": "Invalid score fields"}, status=400)

    data["name"] = str(data.get("name", ""))[:120]
    data["subject"] = str(data.get("subject", ""))[:160]
    data["gaps"] = str(data.get("gaps", ""))[:1000]
    data["saved_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    data["init_data_verified"] = bool(tg_user is not None)
    if tg_user and tg_user.get("id"):
        data["tg_user_id"] = int(tg_user["id"])

    test_results.insert(0, data)
    save_test_result_db(data, user_key=user_key)

    if data.get("role") == "Maktab rahbari":
        asyncio.create_task(notify_admins_about_leader_result(data))

    return web.json_response({"ok": True})


async def handle_admin_stats(request: web.Request) -> web.Response:
    if not _check_rate_limit(request, "admin", limit=15, window_sec=60):
        return web.json_response({"ok": False, "error": "Too many requests"}, status=429)

    body = None
    if request.method == "POST":
        try:
            body = await request.json()
        except Exception:
            body = {}
    pin = _extract_admin_pin(request, body)
    if not _verify_admin_pin(pin):
        return web.json_response({"ok": False, "error": "Unauthorized"}, status=403)
    leader_count = sum(1 for r in test_results if r.get("role") == "Maktab rahbari")
    return web.json_response(
        {
            "ok": True,
            "bot_users_count": len(registered_users),
            "results_count": len(test_results),
            "leader_results_count": leader_count,
        }
    )


async def handle_admin_export(request: web.Request) -> web.Response:
    if not _check_rate_limit(request, "admin", limit=10, window_sec=60):
        return web.Response(text="Too many requests", status=429)

    body = None
    if request.method == "POST":
        try:
            body = await request.json()
        except Exception:
            body = {}
    pin = _extract_admin_pin(request, body)
    if not _verify_admin_pin(pin):
        return web.Response(text="Unauthorized", status=403)

    export_type = (
        str(body.get("type", "")).lower()
        if isinstance(body, dict) and body.get("type")
        else request.query.get("type", "xls").lower()
    )
    date_tag = datetime.now().strftime("%Y-%m-%d")

    if export_type == "csv":
        headers = [
            "Turi", "Sana", "Maktab", "Rol", "F.I.Sh", "Username / Toifa",
            "Fan / Yo'nalish", "Ball", "Maksimal ball", "Foiz (%)", "Bo'shliqlar / AI xulosa"
        ]
        lines = [";".join(headers)]
        for uid, u in registered_users.items():
            row = [
                "Bot foydalanuvchisi",
                u.get("registered_at", ""),
                f"{u.get('school', '')}-maktab",
                u.get("role", ""),
                u.get("full_name", ""),
                u.get("username", ""),
                "", "", "", "", f"Telegram ID: {uid}",
            ]
            lines.append(";".join(f'"{str(v).replace(chr(34), chr(34)*2)}"' for v in row))
        for r in test_results:
            ai = r.get("aiAnalysis") or {}
            row = [
                "Test natijasi",
                r.get("saved_at") or r.get("date", ""),
                f"{r.get('schoolId', '')}-maktab",
                r.get("role", ""),
                r.get("name", ""),
                r.get("category", ""),
                r.get("subject", ""),
                r.get("score", ""),
                r.get("maxScore", ""),
                r.get("pct", ""),
                ai.get("aiOverview") or r.get("gaps", ""),
            ]
            lines.append(";".join(f'"{str(v).replace(chr(34), chr(34)*2)}"' for v in row))
        body_bytes = ("\uFEFF" + "\n".join(lines)).encode("utf-8")
        return web.Response(
            body=body_bytes,
            content_type="text/csv",
            charset="utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="karmana_admin_hisobot_{date_tag}.csv"'
            },
        )

    file_bytes, ext, content_type = generate_admin_xlsx_bytes()
    return web.Response(
        body=file_bytes,
        content_type=content_type,
        headers={
            "Content-Disposition": f'attachment; filename="karmana_admin_hisobot_{date_tag}.{ext}"'
        },
    )


async def handle_get_used_questions(request: web.Request) -> web.Response:
    user_key, _ = _resolve_request_user_key(request)
    sigs = user_used_signatures.get(user_key, set())
    return web.json_response(
        {"ok": True, "user_key": user_key, "signatures": list(sigs)[-5000:]}
    )


async def handle_reserve_questions(request: web.Request) -> web.Response:
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Invalid JSON"}, status=400)

    sigs = data.get("signatures", [])
    if not isinstance(sigs, list):
        return web.json_response({"ok": False, "error": "Invalid signatures"}, status=400)

    user_key, _ = _resolve_request_user_key(request, data)
    bucket = user_used_signatures[user_key]

    accepted = []
    rejected = []
    for s in sigs[:300]:
        key = str(s).strip()[:160]
        if not key:
            continue
        if key in bucket:
            rejected.append(key)
        else:
            bucket.add(key)
            accepted.append(key)

    if accepted:
        save_used_signatures_db(user_key, accepted)

    return web.json_response(
        {"ok": True, "accepted": accepted, "rejected": rejected, "total_used": len(bucket)}
    )


# ===========================================================================
# === V3: KUNLIK SAVOL + STREAK (XP), HAFTALIK TOP & PDF SERTIFIKAT ===
# ===========================================================================
from datetime import timedelta, timezone

TASHKENT_TZ = timezone(timedelta(hours=5))
ENABLE_DAILY_REMINDER = os.environ.get("DAILY_REMINDER", "1").strip() == "1"

STREAK_MILESTONES: dict[int, tuple[int, str]] = {
    3: (25, "🔥 3 kunlik seriya"),
    7: (60, "⚡ 7 kunlik faol"),
    14: (120, "🌟 14 kunlik yulduz"),
    30: (250, "👑 30 kunlik chempion"),
}

DAILY_QUIZ_BANK: list[dict] = [
    {
        "topic": "Matematika",
        "q": "2x + 7 = 21 tenglamaning ildizi nechaga teng?",
        "opts": ["6", "7", "8", "14"],
        "ans": 1,
        "exp": "2x = 21 − 7 = 14, demak x = 7.",
    },
    {
        "topic": "Finlyandiya metodikasi",
        "q": "Finlyandiya ta'lim tizimida baholashning asosiy maqsadi nima?",
        "opts": [
            "O'quvchilarni qattiq jazolash",
            "O'quvchining o'sishini va tafakkurini qo'llab-quvvatlash",
            "Faqat yakuniy imtihon ballini qo'yish",
            "Sinfdoshlar bilan solishtirish",
        ],
        "ans": 1,
        "exp": "Finlyandiyada baholash formativ bo'lib, o'quvchi o'z kuchli va zaif tomonlarini ko'rishiga xizmat qiladi.",
    },
    {
        "topic": "Ingliz tili",
        "q": "Choose the correct option: She _____ to school every day.",
        "opts": ["go", "goes", "going", "gone"],
        "ans": 1,
        "exp": "Present Simple'da he/she/it bilan fe'lga -s/-es qo'shiladi: goes.",
    },
    {
        "topic": "Fizika",
        "q": "Tezlikning XBS (SI) dagi asosiy o'lchov birligi qaysi?",
        "opts": ["km/soat", "m/s", "m/s²", "N"],
        "ans": 1,
        "exp": "SI tizimida masofa metrda, vaqt sekundda o'lchanadi: m/s.",
    },
    {
        "topic": "Mantiq",
        "q": "Ketma-ketlikni davom ettiring: 2, 6, 12, 20, 30, ?",
        "opts": ["36", "40", "42", "44"],
        "ans": 2,
        "exp": "Ayirmalar +4, +6, +8, +10, +12 bo'ladi: 30 + 12 = 42.",
    },
    {
        "topic": "Matematika",
        "q": "To'g'ri to'rtburchakning eni 6 sm, bo'yi 9 sm bo'lsa, perimetri nechaga teng?",
        "opts": ["15 sm", "30 sm", "54 sm", "27 sm"],
        "ans": 1,
        "exp": "P = 2 × (a + b) = 2 × (6 + 9) = 30 sm.",
    },
    {
        "topic": "Kimyo",
        "q": "Suvning kimyoviy formulasi qaysi?",
        "opts": ["CO₂", "H₂O", "NaCl", "O₂"],
        "ans": 1,
        "exp": "Suv molekulasi 2 ta vodorod va 1 ta kislorod atomidan iborat: H₂O.",
    },
    {
        "topic": "Ingliz tili",
        "q": "What is the synonym of 'important'?",
        "opts": ["tiny", "crucial", "quiet", "slow"],
        "ans": 1,
        "exp": "'Crucial' so'zi 'muhim / hal qiluvchi' ma'nosida 'important' ga sinonim.",
    },
    {
        "topic": "Ona tili",
        "q": "Qaysi gap bo'lagi 'kim?' yoki 'nima?' so'rog'iga javob beradi?",
        "opts": ["Kesim", "Ega", "To'ldiruvchi", "Aniqlovchi"],
        "ans": 1,
        "exp": "Ega bosh kelishikdagi so'z bo'lib, 'kim?' yoki 'nima?' so'rog'iga javob beradi.",
    },
    {
        "topic": "Biologiya",
        "q": "O'simliklarda fotosintez jarayoni asosan qaysi organoidda kechadi?",
        "opts": ["Mitoxondriya", "Xloroplast", "Ribosoma", "Yadro"],
        "ans": 1,
        "exp": "Xloroplastlardagi xlorofill yorug'lik energiyasini yutib, fotosintezni amalga oshiradi.",
    },
    {
        "topic": "Geografiya",
        "q": "Karmana tumani qaysi viloyat tarkibida joylashgan?",
        "opts": ["Buxoro", "Navoiy", "Samarqand", "Jizzax"],
        "ans": 1,
        "exp": "Karmana tumani Navoiy viloyatining qadimiy va yirik tumanlaridan biri.",
    },
    {
        "topic": "Informatika",
        "q": "1 bayt nechta bitdan iborat?",
        "opts": ["4 bit", "8 bit", "16 bit", "1024 bit"],
        "ans": 1,
        "exp": "Axborotning asosiy o'lchov birligi: 1 bayt = 8 bit.",
    },
    {
        "topic": "Tarix",
        "q": "Buyuk Ipak yo'lining markaziy qismi qaysi hududdan o'tgan?",
        "opts": ["Skandinaviya", "Markaziy Osiyo", "Janubiy Amerika", "Avstraliya"],
        "ans": 1,
        "exp": "Buyuk Ipak yo'li Sharq va G'arbni Markaziy Osiyo orqali bog'lagan.",
    },
    {
        "topic": "Matematika",
        "q": "120 ning 25% i nechaga teng?",
        "opts": ["20", "25", "30", "40"],
        "ans": 2,
        "exp": "25% = 1/4 qism, demak 120 ÷ 4 = 30.",
    },
    {
        "topic": "Pedagogika",
        "q": "Blum taksonomiyasida eng yuqori tafakkur darajasi qaysi?",
        "opts": ["Esga tushirish", "Tushunish", "Qo'llash", "Yaratish"],
        "ans": 3,
        "exp": "Yangilangan Blum taksonomiyasida eng yuqori bosqich — Yaratish (Creating).",
    },
    {
        "topic": "Ingliz tili",
        "q": "Past tense of the verb 'write' is:",
        "opts": ["writed", "wrote", "written", "writing"],
        "ans": 1,
        "exp": "'Write' noto'g'ri fe'l: write – wrote – written.",
    },
    {
        "topic": "Fizika",
        "q": "Om qonuniga ko'ra tok kuchi formulasini toping:",
        "opts": ["I = U · R", "I = U / R", "I = R / U", "I = U + R"],
        "ans": 1,
        "exp": "Zanjirning bir qismi uchun Om qonuni: I = U / R.",
    },
    {
        "topic": "Mantiq",
        "q": "Soat 3:00 da soat va minut millari orasidagi burchak necha gradus?",
        "opts": ["60°", "75°", "90°", "120°"],
        "ans": 2,
        "exp": "Har bir soat bo'lagi 30°: 3 × 30° = 90°.",
    },
    {
        "topic": "Matematika",
        "q": "Uchburchakning ichki burchaklari yig'indisi necha gradus?",
        "opts": ["90°", "180°", "270°", "360°"],
        "ans": 1,
        "exp": "Evklid geometriyasida har qanday uchburchak ichki burchaklari yig'indisi 180°.",
    },
    {
        "topic": "Informatika",
        "q": "Python'da ro'yxat oxiriga element qo'shish metodi qaysi?",
        "opts": [".add()", ".push()", ".append()", ".insert_end()"],
        "ans": 2,
        "exp": "Python list obyektida oxiriga element qo'shish uchun .append() ishlatiladi.",
    },
]


def _today_tashkent_str() -> str:
    return datetime.now(TASHKENT_TZ).strftime("%Y-%m-%d")


def _yesterday_tashkent_str() -> str:
    return (datetime.now(TASHKENT_TZ) - timedelta(days=1)).strftime("%Y-%m-%d")


def get_daily_question_for_date(date_str: str | None = None) -> tuple[str, dict]:
    d_str = date_str or _today_tashkent_str()
    idx = int(hashlib.sha256(d_str.encode("utf-8")).hexdigest(), 16) % len(DAILY_QUIZ_BANK)
    return d_str, DAILY_QUIZ_BANK[idx]


def get_user_progress(user_id: int) -> dict:
    with _get_db_conn() as conn:
        row = conn.execute(
            "SELECT xp, streak, best_streak, total_quizzes, correct_quizzes, last_quiz_date FROM user_progress WHERE user_id = ?",
            (int(user_id),),
        ).fetchone()
    if not row:
        return {
            "xp": 0,
            "streak": 0,
            "best_streak": 0,
            "total_quizzes": 0,
            "correct_quizzes": 0,
            "last_quiz_date": None,
        }
    return {
        "xp": int(row[0]),
        "streak": int(row[1]),
        "best_streak": int(row[2]),
        "total_quizzes": int(row[3]),
        "correct_quizzes": int(row[4]),
        "last_quiz_date": row[5],
    }


def record_daily_quiz_answer(user_id: int, quiz_date: str, chosen_idx: int) -> dict:
    _, q_obj = get_daily_question_for_date(quiz_date)
    is_correct = chosen_idx == q_obj["ans"]
    prog = get_user_progress(user_id)

    if prog["last_quiz_date"] == quiz_date:
        return {
            "already_answered": True,
            "is_correct": is_correct,
            "xp_earned": 0,
            "bonus_label": None,
            "progress": prog,
            "question": q_obj,
        }

    yesterday = _yesterday_tashkent_str()
    if prog["last_quiz_date"] == yesterday:
        new_streak = prog["streak"] + 1
    else:
        new_streak = 1

    best_streak = max(prog["best_streak"], new_streak)
    xp_earned = 15 if is_correct else 5
    bonus_label = None
    if new_streak in STREAK_MILESTONES:
        b_xp, b_lbl = STREAK_MILESTONES[new_streak]
        xp_earned += b_xp
        bonus_label = f"{b_lbl} (+{b_xp} XP bonus!)"

    new_xp = prog["xp"] + xp_earned
    new_total = prog["total_quizzes"] + 1
    new_correct = prog["correct_quizzes"] + (1 if is_correct else 0)
    school_id = int((registered_users.get(user_id) or {}).get("school") or 0)

    with _get_db_conn() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO user_progress
            (user_id, xp, streak, best_streak, total_quizzes, correct_quizzes, last_quiz_date, last_reminded_date)
            VALUES (?, ?, ?, ?, ?, ?, ?, (SELECT last_reminded_date FROM user_progress WHERE user_id = ?))
            """,
            (user_id, new_xp, new_streak, best_streak, new_total, new_correct, quiz_date, user_id),
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO daily_quiz_log (user_id, school_id, quiz_date, is_correct, xp_earned)
            VALUES (?, ?, ?, ?, ?)
            """,
            (user_id, school_id, quiz_date, 1 if is_correct else 0, xp_earned),
        )
        conn.commit()

    return {
        "already_answered": False,
        "is_correct": is_correct,
        "xp_earned": xp_earned,
        "bonus_label": bonus_label,
        "progress": {
            "xp": new_xp,
            "streak": new_streak,
            "best_streak": best_streak,
            "total_quizzes": new_total,
            "correct_quizzes": new_correct,
            "last_quiz_date": quiz_date,
        },
        "question": q_obj,
    }


def _daily_quiz_keyboard(date_str: str, opts: list[str]) -> InlineKeyboardMarkup:
    letters = ["A", "B", "C", "D"]
    rows = []
    for i, opt in enumerate(opts):
        short = opt if len(opt) <= 36 else opt[:33] + "…"
        rows.append([
            InlineKeyboardButton(
                text=f"{letters[i]}) {short}",
                callback_data=f"dq:{date_str}:{i}",
            )
        ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _send_daily_quiz(target_msg: Message, user_id: int) -> None:
    date_str, q_obj = get_daily_question_for_date()
    prog = get_user_progress(user_id)
    if prog["last_quiz_date"] == date_str:
        await target_msg.answer(
            f"✅ <b>Bugungi savolga javob bergansiz!</b>\n\n"
            f"🔥 Joriy seriya (Streak): <b>{prog['streak']} kun</b>\n"
            f"🏅 Rekord seriya: <b>{prog['best_streak']} kun</b>\n"
            f"⭐ Jami XP: <b>{prog['xp']} XP</b>\n\n"
            f"Ertaga yangi savol kutib qoladi! Bugun esa WebApp'da to'liq test ishlab ko'ring.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🏆 Haftalik Top", callback_data="weekly_top_open")],
                [InlineKeyboardButton(text="🏅 Sertifikatim", callback_data="my_certificate_pdf")],
            ]),
            parse_mode="HTML",
        )
        return

    text_msg = (
        f"🔥 <b>Kunlik savol · {date_str}</b>\n"
        f"📚 Mavzu: <b>{html.escape(q_obj['topic'])}</b> | "
        f"🔥 Streak: <b>{prog['streak']} kun</b> | ⭐ <b>{prog['xp']} XP</b>\n\n"
        f"❓ <b>{html.escape(q_obj['q'])}</b>\n\n"
        f"To'g'ri javob: <b>+15 XP</b> · Urinish: <b>+5 XP</b>"
    )
    await target_msg.answer(
        text_msg,
        reply_markup=_daily_quiz_keyboard(date_str, q_obj["opts"]),
        parse_mode="HTML",
    )


@router.message(Command("daily"))
async def cmd_daily(message: Message) -> None:
    if message.from_user:
        await _send_daily_quiz(message, message.from_user.id)


@router.callback_query(F.data == "daily_quiz_open")
async def cb_daily_quiz_open(callback: CallbackQuery) -> None:
    if callback.message:
        await _send_daily_quiz(callback.message, callback.from_user.id)
    await callback.answer()


@router.callback_query(F.data.startswith("dq:"))
async def cb_daily_quiz_answer(callback: CallbackQuery) -> None:
    parts = (callback.data or "").split(":")
    if len(parts) != 3 or not parts[2].isdigit():
        await callback.answer("Noto'g'ri ma'lumot", show_alert=True)
        return
    date_str, chosen_idx = parts[1], int(parts[2])
    res = record_daily_quiz_answer(callback.from_user.id, date_str, chosen_idx)
    prog = res["progress"]
    q_obj = res["question"]
    correct_text = q_obj["opts"][q_obj["ans"]]

    if res["already_answered"]:
        await callback.answer("Bugungi savolga allaqachon javob bergansiz!", show_alert=True)
        return

    status_line = (
        f"🎉 <b>To'g'ri javob!</b> (+{res['xp_earned']} XP)"
        if res["is_correct"]
        else f"💡 <b>Bu safar xato bo'ldi</b> (+{res['xp_earned']} XP urinish uchun)"
    )
    bonus_block = f"\n🎊 <b>{html.escape(res['bonus_label'])}</b>" if res["bonus_label"] else ""
    reply_txt = (
        f"{status_line}{bonus_block}\n\n"
        f"✅ To'g'ri javob: <b>{html.escape(correct_text)}</b>\n"
        f"🧠 Izoh: {html.escape(q_obj['exp'])}\n\n"
        f"🔥 Streak: <b>{prog['streak']} kun</b> (rekord: {prog['best_streak']} kun)\n"
        f"⭐ Jami XP: <b>{prog['xp']} XP</b>"
    )
    if callback.message:
        try:
            await callback.message.edit_text(
                reply_txt,
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="🏆 Haftalik Top", callback_data="weekly_top_open")],
                    [InlineKeyboardButton(text="🏅 Sertifikatim", callback_data="my_certificate_pdf")],
                ]),
                parse_mode="HTML",
            )
        except Exception:
            await callback.message.answer(reply_txt, parse_mode="HTML")
    await callback.answer(f"+{res['xp_earned']} XP!")


# --- HAFTALIK TOP MAKTABLAR REYTINGI ---
def build_weekly_leaderboard_text(viewer_user_id: int | None = None) -> str:
    cutoff_date = (datetime.now(TASHKENT_TZ) - timedelta(days=6)).strftime("%Y-%m-%d")
    cutoff_dt = (datetime.now(TASHKENT_TZ) - timedelta(days=7)).strftime("%Y-%m-%d 00:00:00")

    school_stats: dict[int, dict] = defaultdict(lambda: {"points": 0.0, "tests": 0, "quizzes": 0, "pct_sum": 0.0})

    for r in test_results:
        saved = str(r.get("saved_at") or "")
        if saved and saved < cutoff_dt:
            continue
        sid_raw = str(r.get("schoolId") or "")
        if not sid_raw.isdigit():
            continue
        sid = int(sid_raw)
        pct = float(r.get("pct") or 0)
        school_stats[sid]["tests"] += 1
        school_stats[sid]["pct_sum"] += pct
        school_stats[sid]["points"] += 20.0 + (pct * 0.5)

    with _get_db_conn() as conn:
        dq_rows = conn.execute(
            "SELECT school_id, COUNT(*), SUM(is_correct) FROM daily_quiz_log WHERE quiz_date >= ? GROUP BY school_id",
            (cutoff_date,),
        ).fetchall()
        top_users_rows = conn.execute(
            "SELECT user_id, xp, streak FROM user_progress ORDER BY xp DESC, streak DESC LIMIT 5"
        ).fetchall()

    for sid, cnt, corr in dq_rows:
        if sid and int(sid) > 0:
            s = school_stats[int(sid)]
            s["quizzes"] += int(cnt or 0)
            s["points"] += int(cnt or 0) * 10.0 + int(corr or 0) * 5.0

    ranked_schools = sorted(
        school_stats.items(),
        key=lambda kv: (kv[1]["points"], kv[1]["tests"] + kv[1]["quizzes"]),
        reverse=True,
    )

    lines = [
        f"🏆 <b>Haftalik Top Maktablar Reytingi</b>",
        f"<i>Oxirgi 7 kun ({cutoff_date} dan boshlab)</i>\n",
    ]
    medals = ["🥇", "🥈", "🥉"]
    if not ranked_schools:
        lines.append("Hozircha bu hafta faollik qayd etilmagan. Birinchi bo'lib <b>Kunlik savol</b> yoki test ishlang!")
    else:
        for idx, (sid, st) in enumerate(ranked_schools[:10], start=1):
            badge = medals[idx - 1] if idx <= 3 else f"{idx}."
            avg_txt = f" · o'rt. {st['pct_sum']/st['tests']:.0f}%" if st["tests"] > 0 else ""
            lines.append(
                f"{badge} <b>{sid}-maktab</b> — <b>{int(round(st['points']))} ball</b> "
                f"({st['tests']} test, {st['quizzes']} kunlik{avg_txt})"
            )

    if viewer_user_id and viewer_user_id in registered_users:
        my_school = int(registered_users[viewer_user_id].get("school") or 0)
        pos = next((i for i, (s, _) in enumerate(ranked_schools, 1) if s == my_school), None)
        if my_school:
            if pos:
                lines.append(f"\n📍 Sizning maktabingiz ({my_school}-maktab): <b>{pos}-o'rin</b>")
            else:
                lines.append(f"\n📍 Sizning maktabingiz ({my_school}-maktab): hali ball yo'q — birinchi ballni qo'shing!")

    if top_users_rows:
        lines.append("\n⭐ <b>Eng faol ishtirokchilar (XP / Streak):</b>")
        for idx, (uid, xp, streak) in enumerate(top_users_rows, start=1):
            u = registered_users.get(int(uid)) or {}
            uname = html.escape(str(u.get("full_name") or f"Ishtirokchi #{uid}"))
            sch = f" ({u['school']}-m.)" if u.get("school") else ""
            lines.append(f"{idx}. {uname}{sch} — <b>{xp} XP</b> · 🔥 {streak} kun")

    lines.append("\n💡 <i>Har bir test +20 ball (+foiz bonusi), kunlik savol +10–15 ball beradi!</i>")
    return "\n".join(lines)


@router.message(Command("top"))
async def cmd_top(message: Message) -> None:
    uid = message.from_user.id if message.from_user else None
    await message.answer(
        build_weekly_leaderboard_text(uid),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔥 Kunlik savol (+XP)", callback_data="daily_quiz_open")],
        ]),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "weekly_top_open")
async def cb_weekly_top_open(callback: CallbackQuery) -> None:
    if callback.message:
        await callback.message.answer(
            build_weekly_leaderboard_text(callback.from_user.id),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🔥 Kunlik savol (+XP)", callback_data="daily_quiz_open")],
            ]),
            parse_mode="HTML",
        )
    await callback.answer()


# --- PREMIUM PDF SERTIFIKAT GENERATOR (REPORTLAB + QR + OLTIN MUHR) ---
def _safe_pdf_text(val: str) -> str:
    """Standart shriftlarda muammosiz chiqishi uchun maxsus tirnoqlarni tozalaydi."""
    s = str(val or "").strip()
    return (
        s.replace("‘", "'")
        .replace("’", "'")
        .replace("ʻ", "'")
        .replace("ʼ", "'")
        .replace("“", '"')
        .replace("”", '"')
        .replace("—", "-")
        .replace("–", "-")
    )


def _register_cert_fonts() -> tuple[str, str]:
    try:
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont

        candidates = [
            ("/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
            ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        ]
        for bold_p, reg_p in candidates:
            if Path(bold_p).exists() and Path(reg_p).exists():
                if "KarmanaBold" not in pdfmetrics.getRegisteredFontNames():
                    pdfmetrics.registerFont(TTFont("KarmanaBold", bold_p))
                if "KarmanaReg" not in pdfmetrics.getRegisteredFontNames():
                    pdfmetrics.registerFont(TTFont("KarmanaReg", reg_p))
                return "KarmanaBold", "KarmanaReg"
    except Exception:
        pass
    return "Times-Bold", "Helvetica"


def generate_certificate_pdf(
    full_name: str,
    school_id: int | str,
    role: str,
    achievement_title: str,
    score_label: str,
    cert_id: str,
    issue_date: str | None = None,
    verify_url: str | None = None,
) -> bytes:
    from reportlab.graphics import renderPDF
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.pdfgen import canvas as pdf_canvas

    buf = io.BytesIO()
    page_w, page_h = landscape(A4)
    c = pdf_canvas.Canvas(buf, pagesize=(page_w, page_h))
    font_bold, font_reg = _register_cert_fonts()

    issue_str = issue_date or datetime.now(TASHKENT_TZ).strftime("%d.%m.%Y")
    name_txt = _safe_pdf_text(full_name or "Ishtirokchi")
    school_txt = _safe_pdf_text(f"{school_id}-maktab" if school_id else "Karmana tumani")
    role_txt = _safe_pdf_text(role or "Foydalanuvchi")
    ach_txt = _safe_pdf_text(achievement_title or "Karmana Ta'lim Sifati Platformasi")
    score_txt = _safe_pdf_text(score_label or "Faol ishtirokchi")
    verify_payload = verify_url or f"{APP_URL}?cert={cert_id}"

    navy = colors.HexColor("#0F2957")
    navy_deep = colors.HexColor("#091936")
    gold = colors.HexColor("#C99A2E")
    gold_light = colors.HexColor("#E8C97A")
    ivory = colors.HexColor("#FCF9F2")
    slate = colors.HexColor("#334155")
    muted = colors.HexColor("#64748B")

    # 1. Ivory background
    c.setFillColor(ivory)
    c.rect(0, 0, page_w, page_h, fill=1, stroke=0)

    # 2. Subtle geometric corner accents (deep navy triangles)
    corner_s = 72
    c.setFillColor(navy)
    for pts in [
        [(0, page_h), (corner_s, page_h), (0, page_h - corner_s)],
        [(page_w, page_h), (page_w - corner_s, page_h), (page_w, page_h - corner_s)],
        [(0, 0), (corner_s, 0), (0, corner_s)],
        [(page_w, 0), (page_w - corner_s, 0), (page_w, corner_s)],
    ]:
        p = c.beginPath()
        p.moveTo(pts[0][0], pts[0][1])
        p.lineTo(pts[1][0], pts[1][1])
        p.lineTo(pts[2][0], pts[2][1])
        p.close()
        c.drawPath(p, fill=1, stroke=0)

    # 3. Gold outer & inner ornamental frames
    c.setStrokeColor(navy)
    c.setLineWidth(5)
    c.rect(24, 24, page_w - 48, page_h - 48, fill=0, stroke=1)

    c.setStrokeColor(gold)
    c.setLineWidth(2.2)
    c.rect(34, 34, page_w - 68, page_h - 68, fill=0, stroke=1)

    c.setStrokeColor(gold_light)
    c.setLineWidth(0.9)
    c.rect(40, 40, page_w - 80, page_h - 80, fill=0, stroke=1)

    # Subtle watermark text
    c.saveState()
    c.setFillColor(colors.Color(0.06, 0.16, 0.34, alpha=0.035))
    c.setFont(font_bold, 58)
    c.translate(page_w / 2, page_h / 2 - 12)
    c.rotate(18)
    c.drawCentredString(0, 0, "KARMANA 2026")
    c.restoreState()

    # 4. Top navy ribbon banner
    banner_w, banner_h = 460, 34
    bx = (page_w - banner_w) / 2
    by = page_h - 92
    c.setFillColor(navy)
    c.roundRect(bx, by, banner_w, banner_h, 8, fill=1, stroke=0)
    c.setStrokeColor(gold)
    c.setLineWidth(1.2)
    c.roundRect(bx + 2, by + 2, banner_w - 4, banner_h - 4, 7, fill=0, stroke=1)
    c.setFillColor(gold_light)
    c.setFont(font_bold, 11.5)
    c.drawCentredString(page_w / 2, by + 12, "KARMANA TUMANI TA'LIM SIFATI PLATFORMASI · 2026")

    # 5. Main Title
    c.setFillColor(navy_deep)
    c.setFont(font_bold, 40)
    c.drawCentredString(page_w / 2, page_h - 156, "SERTIFIKAT")

    c.setFillColor(gold)
    c.setFont(font_bold, 11)
    c.drawCentredString(page_w / 2, page_h - 178, "FAXRIY E'TIROF VA YUTUQ HUJJATI")

    # Ornamental divider line with center diamond
    div_y = page_h - 194
    c.setStrokeColor(gold)
    c.setLineWidth(1.2)
    c.line(page_w / 2 - 180, div_y, page_w / 2 - 14, div_y)
    c.line(page_w / 2 + 14, div_y, page_w / 2 + 180, div_y)
    c.setFillColor(gold)
    dm = c.beginPath()
    dm.moveTo(page_w / 2, div_y + 6)
    dm.lineTo(page_w / 2 + 6, div_y)
    dm.lineTo(page_w / 2, div_y - 6)
    dm.lineTo(page_w / 2 - 6, div_y)
    dm.close()
    c.drawPath(dm, fill=1, stroke=0)

    # 6. Recipient label & name
    c.setFillColor(muted)
    c.setFont(font_reg, 12.5)
    c.drawCentredString(page_w / 2, page_h - 224, "Ushbu sertifikat quyidagi ishtirokchiga taqdim etiladi:")

    # Fit font size if name is long
    name_size = 30 if len(name_txt) <= 28 else 24 if len(name_txt) <= 38 else 19
    c.setFillColor(navy)
    c.setFont(font_bold, name_size)
    c.drawCentredString(page_w / 2, page_h - 266, name_txt)

    # Gold underline under name
    c.setStrokeColor(gold)
    c.setLineWidth(1.6)
    c.line(page_w / 2 - 210, page_h - 278, page_w / 2 + 210, page_h - 278)

    # School & role line
    c.setFillColor(slate)
    c.setFont(font_bold, 13.5)
    c.drawCentredString(page_w / 2, page_h - 304, f"{school_txt}  ·  {role_txt}")

    # Achievement description
    c.setFillColor(slate)
    c.setFont(font_reg, 12)
    c.drawCentredString(page_w / 2, page_h - 332, ach_txt)

    # 7. Score / Achievement Pill Card
    pill_w, pill_h = 380, 44
    px = (page_w - pill_w) / 2
    py = page_h - 392
    c.setFillColor(colors.HexColor("#EEF2FF"))
    c.setStrokeColor(gold)
    c.setLineWidth(1.4)
    c.roundRect(px, py, pill_w, pill_h, 10, fill=1, stroke=1)
    c.setFillColor(navy)
    c.setFont(font_bold, 15)
    c.drawCentredString(page_w / 2, py + 16, score_txt)

    # 8. Bottom Left: Date, Cert ID & Signature line
    left_x = 84
    c.setStrokeColor(navy)
    c.setLineWidth(1)
    c.line(left_x, 114, left_x + 200, 114)
    c.setFillColor(navy)
    c.setFont(font_bold, 10.5)
    c.drawString(left_x, 98, "Zuhra AI · Platforma Ma'muriyati")
    c.setFillColor(muted)
    c.setFont(font_reg, 9.5)
    c.drawString(left_x, 82, f"Berilgan sana: {issue_str}")
    c.drawString(left_x, 68, f"Sertifikat ID: {cert_id}")

    # 9. Bottom Center: Gold Medallion Seal
    sx, sy = page_w / 2, 112
    c.setFillColor(gold)
    c.circle(sx, sy, 48, fill=1, stroke=0)
    c.setFillColor(navy)
    c.circle(sx, sy, 41, fill=1, stroke=0)
    c.setStrokeColor(gold_light)
    c.setLineWidth(1.3)
    c.circle(sx, sy, 36, fill=0, stroke=1)
    c.setFillColor(gold_light)
    c.setFont(font_bold, 8.2)
    c.drawCentredString(sx, sy + 12, "KARMANA")
    c.setFont(font_bold, 11)
    c.drawCentredString(sx, sy - 3, "· 2026 ·")
    c.setFont(font_bold, 6.4)
    c.drawCentredString(sx, sy - 16, "TASDIQLANGAN")

    # 10. Bottom Right: Real QR Code
    qr_size = 78
    qx = page_w - 84 - qr_size
    qy = 68
    c.setFillColor(colors.white)
    c.setStrokeColor(gold)
    c.setLineWidth(1.2)
    c.roundRect(qx - 5, qy - 5, qr_size + 10, qr_size + 10, 6, fill=1, stroke=1)
    qr_widget = QrCodeWidget(verify_payload)
    bounds = qr_widget.getBounds()
    bw = bounds[2] - bounds[0]
    bh = bounds[3] - bounds[1]
    d = Drawing(qr_size, qr_size, transform=[qr_size / bw, 0, 0, qr_size / bh, 0, 0])
    d.add(qr_widget)
    renderPDF.draw(d, c, qx, qy)
    c.setFillColor(muted)
    c.setFont(font_reg, 7.5)
    c.drawCentredString(qx + qr_size / 2, qy - 16, "QR tekshiruv")

    c.showPage()
    c.save()
    return buf.getvalue()


def build_user_certificate_data(user_id: int) -> dict:
    u = registered_users.get(user_id) or {}
    prog = get_user_progress(user_id)
    full_name = str(u.get("full_name") or f"Ishtirokchi #{user_id}")
    school_id = u.get("school") or ""
    role = str(u.get("role") or "O'quvchi")

    # Foydalanuvchining eng yaxshi test natijasini qidirish
    user_key = f"tg:{user_id}"
    best_rec = None
    best_pct = -1.0
    for r in test_results:
        if r.get("tg_user_id") == user_id or (
            u.get("full_name")
            and str(r.get("name", "")).strip().lower() == str(u["full_name"]).strip().lower()
            and str(r.get("schoolId", "")) == str(school_id)
        ):
            pct = float(r.get("pct") or 0)
            if pct > best_pct:
                best_pct = pct
                best_rec = r

    if best_rec is not None:
        subj = str(best_rec.get("subject") or "Diagnostik test")
        ach = f'"{subj}" yo\'nalishida muvaffaqiyatli natija ko\'rsatgani uchun'
        score_lbl = f"Natija: {best_rec.get('score', 0)} / {best_rec.get('maxScore', 100)} ball ({best_rec.get('pct', 0)}%)"
    else:
        ach = "Karmana Tumani Ta'lim Sifati Platformasida faol ishtirok etgani uchun"
        score_lbl = f"Faollik: {prog['xp']} XP  ·  Eng yaxshi seriya: {prog['best_streak']} kun"

    cert_hash = hashlib.sha256(f"{user_id}:{school_id}:{score_lbl}".encode("utf-8")).hexdigest()[:8].upper()
    cert_id = f"KRM-2026-{cert_hash}"
    return {
        "full_name": full_name,
        "school_id": school_id,
        "role": role,
        "achievement_title": ach,
        "score_label": score_lbl,
        "cert_id": cert_id,
    }


async def _send_certificate_to_user(target_msg: Message, user_id: int) -> None:
    if user_id not in registered_users:
        await target_msg.answer(
            "🏅 Sertifikat olish uchun avval ro'yxatdan o'ting (/start buyrug'ini bosing)."
        )
        return
    data = build_user_certificate_data(user_id)
    try:
        pdf_bytes = generate_certificate_pdf(**data)
    except Exception as exc:
        logging.warning("PDF sertifikat yaratishda xatolik: %s", exc)
        await target_msg.answer(
            "⚠️ Serverda <code>reportlab</code> kutubxonasi o'rnatilmagan. "
            "Render'da <code>pip install reportlab</code> qo'shing.",
            parse_mode="HTML",
        )
        return

    fname = f"karmana_sertifikat_{data['cert_id']}.pdf"
    await target_msg.answer_document(
        document=BufferedInputFile(pdf_bytes, filename=fname),
        caption=(
            f"🏅 <b>Sertifikatingiz tayyor!</b>\n"
            f"👤 {html.escape(data['full_name'])}\n"
            f"📊 {html.escape(data['score_label'])}\n"
            f"🆔 <code>{data['cert_id']}</code>"
        ),
        parse_mode="HTML",
    )


@router.message(Command("cert"))
async def cmd_cert(message: Message) -> None:
    if message.from_user:
        await _send_certificate_to_user(message, message.from_user.id)


@router.callback_query(F.data == "my_certificate_pdf")
async def cb_my_certificate_pdf(callback: CallbackQuery) -> None:
    if callback.message:
        await callback.answer("PDF sertifikat tayyorlanmoqda...")
        await _send_certificate_to_user(callback.message, callback.from_user.id)
    else:
        await callback.answer()


async def handle_certificate_api(request: web.Request) -> web.Response:
    if not _check_rate_limit(request, "cert", limit=10, window_sec=60):
        return web.Response(text="Too many requests", status=429)
    user_key, tg_user = _resolve_request_user_key(request)
    uid = int(tg_user["id"]) if tg_user and tg_user.get("id") else 0
    if not uid:
        q_uid = request.query.get("user_id", "").strip()
        if q_uid.isdigit():
            uid = int(q_uid)
    if not uid or uid not in registered_users:
        return web.json_response({"ok": False, "error": "User not registered"}, status=404)
    data = build_user_certificate_data(uid)
    try:
        pdf_bytes = generate_certificate_pdf(**data)
    except Exception as exc:
        logging.warning("Certificate API error: %s", exc)
        return web.json_response({"ok": False, "error": "PDF library unavailable"}, status=500)
    return web.Response(
        body=pdf_bytes,
        content_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="karmana_sertifikat_{data["cert_id"]}.pdf"'
        },
    )


async def daily_reminder_loop(bot: Bot) -> None:
    """Har kuni soat 19:00 (Toshkent vaqti) da kunlik savolni ishlamaganlarga eslatma yuboradi."""
    while True:
        try:
            now_t = datetime.now(TASHKENT_TZ)
            today_str = now_t.strftime("%Y-%m-%d")
            if now_t.hour == 19 and now_t.minute < 30:
                with _get_db_conn() as conn:
                    rows = conn.execute(
                        "SELECT user_id, last_quiz_date, last_reminded_date, streak FROM user_progress"
                    ).fetchall()
                prog_map = {int(r[0]): (r[1], r[2], int(r[3] or 0)) for r in rows}

                reminded_ids = []
                for uid in list(registered_users.keys()):
                    last_q, last_rem, cur_streak = prog_map.get(uid, (None, None, 0))
                    if last_q == today_str or last_rem == today_str:
                        continue
                    try:
                        streak_note = (
                            f"🔥 <b>{cur_streak} kunlik</b> seriyangiz uzilib qolmasin!"
                            if cur_streak > 0
                            else "⭐ Bugungi savolga javob berib <b>+15 XP</b> yuting!"
                        )
                        await bot.send_message(
                            uid,
                            f"⏰ <b>Kunlik savol vaqti!</b>\n{streak_note}",
                            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                                [InlineKeyboardButton(text="🔥 Kunlik savolni ochish", callback_data="daily_quiz_open")],
                            ]),
                            parse_mode="HTML",
                        )
                        reminded_ids.append(uid)
                        await asyncio.sleep(0.08)
                    except Exception:
                        pass

                if reminded_ids:
                    with _get_db_conn() as conn:
                        for uid in reminded_ids:
                            conn.execute(
                                "INSERT INTO user_progress(user_id, last_reminded_date) VALUES (?, ?) "
                                "ON CONFLICT(user_id) DO UPDATE SET last_reminded_date=excluded.last_reminded_date",
                                (uid, today_str),
                            )
                        conn.commit()
                    logging.info("Kunlik eslatma yuborildi: %d foydalanuvchi", len(reminded_ids))
        except Exception as exc:
            logging.warning("daily_reminder_loop xatolik: %s", exc)
        await asyncio.sleep(1500)


# ===========================================================================
# === V5: MAKTAB RAHBARI 50 SAVOLLIK DIAGNOSTIK TESTI (HAR BIRI 2 BALL = 100) ===
# ===========================================================================
LEADER_TEST_50_BANK: list[dict] = [
    {
        "cat": "Ta'lim muassasasini boshqarish",
        "q": "Maktabning yillik rivojlanish rejasini tuzishda eng to'g'ri birinchi qadam qaysi?",
        "opts": ['Faqat moliyaviy xarajatlarni yozib chiqish', 'Ota-onalar bilan maslahatlashmasdan yakka qaror chiqarish', "Joriy holatni SWOT va aniq ko'rsatkichlar asosida tahlil qilish", "O'tgan yilgi rejani sanasini o'zgartirib ko'chirish"],
        "ans": 2,
    },
    {
        "cat": "Ta'lim muassasasini boshqarish",
        "q": 'Maktab ichki nazoratining asosiy strategik maqsadi nima?',
        "opts": ["O'qituvchilardan kamchilik qidirib jarima qo'llash", 'Faqat yuqori tashkilot tekshiruviga tayyorlanish', "Qog'oz hujjatlar sonini ko'paytirish", "Ta'lim jarayonidagi bo'shliqlarni erta aniqlab, sifatni oshirishga ko'maklashish"],
        "ans": 3,
    },
    {
        "cat": "Ta'lim muassasasini boshqarish",
        "q": "Direktor vazifalarni o'rinbosarlariga taqsimlashda (delegatsiya) nimaga amal qilishi kerak?",
        "opts": ["Barcha muhim ishlarni faqat o'zi bajarishi", "Mas'uliyat bilan birga vakolat, muddat va aniq natija mezonini berish", "Vazifani og'zaki aytib, nazoratsiz qoldirish", 'Eng kam tajribali xodimga eng murakkab vazifani yuklash'],
        "ans": 1,
    },
    {
        "cat": "Ta'lim muassasasini boshqarish",
        "q": "Maktab kengashi va pedagogik kengash qarorlari samarali bo'lishi uchun nima muhim?",
        "opts": ["Faqat o'quv yili oxirida bir marta yig'ilish o'tkazish", 'Qarorlarni umumiy, noaniq jumlalar bilan yozish', 'Majlisda faqat direktor gapirishi', "Ma'lumotlarga asoslangan muhokama, mas'ul shaxs va ijro muddatini belgilash"],
        "ans": 3,
    },
    {
        "cat": "Ta'lim muassasasini boshqarish",
        "q": 'Maktab byudjeti va moddiy-texnik resurslarini boshqarishda eng muhim tamoyil qaysi?',
        "opts": ["Barcha mablag'ni yil oxirigacha ishlatmasdan ushlab turish", "Faqat tashqi ko'rinishga e'tibor berib, laboratoriyalarni e'tiborsiz qoldirish", "Shaffoflik, ustuvor ehtiyojlarga yo'naltirish va hisobdorlik", 'Resurslarni tasodifiy taqsimlash'],
        "ans": 2,
    },
    {
        "cat": "Ta'lim muassasasini boshqarish",
        "q": 'Maktabda raqamli boshqaruv (eMaktab/Kundalik va h.k.) qanday foyda beradi?',
        "opts": ['Ota-onalar bilan muloqotni cheklaydi', "Davomat, baholash va tahlilni real vaqtda ko'rib, tezkor qaror qabul qilish imkonini beradi", "Faqat o'qituvchilarning vaqtini oladi", "Metodik ishlar o'rnini to'liq egallaydi"],
        "ans": 1,
    },
    {
        "cat": "Ta'lim muassasasini boshqarish",
        "q": "Favqulodda vaziyatda (xavfsizlik, yong'in, sog'liq bilan bog'liq holat) rahbarning birinchi harakati qanday bo'lishi kerak?",
        "opts": ['Keyingi kun pedagogik kengashini kutish', "O'quvchilar va xodimlar xavfsizligini ta'minlab, mas'ul xizmatlarga zudlik bilan xabar berish", 'Avval ijtimoiy tarmoqqa post joylash', 'Holatni yashirishga harakat qilish'],
        "ans": 1,
    },
    {
        "cat": "O'quvchilar bilan ishlash",
        "q": "O'quvchilarda o'qishga bo'lgan ichki motivatsiyani oshirishning eng samarali yo'li qaysi?",
        "opts": ["Doimiy ravishda yomon baho bilan qo'rqitish", 'Faqat sinfdan tashqari tadbirlarni bekor qilish', 'Qiziqishlarga mos loyiha, ijobiy qayta aloqa va muvaffaqiyat muhitini yaratish', "Barcha o'quvchilarni bir xil qolipda solishtirish"],
        "ans": 2,
    },
    {
        "cat": "O'quvchilar bilan ishlash",
        "q": "Iqtidorli o'quvchilar bilan ishlashda maktab rahbari nimalarni tashkil etishi lozim?",
        "opts": ["Individual rivojlanish trayektoriyasi, fan to'garaklari va olimpiada mentorligini yo'lga qo'yish", 'Ularni boshqa fanlardan ozod qilish', "Ularni sinfdagi qolganlardan ajratib qo'yish", "Hech qanday qo'shimcha topshiriq bermaslik"],
        "ans": 0,
    },
    {
        "cat": "O'quvchilar bilan ishlash",
        "q": "O'quvchilar davomati pasayib ketgan sinfda rahbar qanday yo'l tutishi maqsadga muvofiq?",
        "opts": ["Hech qanday chora ko'rmaslik", "Sababini o'rganish, sinf rahbari, psixolog va ota-ona bilan hamkorlikda yechim topish", "O'quvchini darhol haydash haqida ogohlantirish", "Jurnalda davomatni o'zgartirib ko'rsatish"],
        "ans": 1,
    },
    {
        "cat": "O'quvchilar bilan ishlash",
        "q": "O'quvchilar o'zini o'zi boshqarish tizimi (sardorlar kengashi) nimaga xizmat qiladi?",
        "opts": ["O'quvchilar o'rtasida nazoratsizlik yaratishga", "Rahbariyat ishini to'liq almashtirishga", "O'quvchilarda mas'uliyat, liderlik va jamoaviy qaror qabul qilish ko'nikmasini shakllantirishga", 'Faqat tadbir bezash ishlariga'],
        "ans": 2,
    },
    {
        "cat": "O'quvchilar bilan ishlash",
        "q": "Inklyuziv ta'lim muhitida alohida ehtiyojli o'quvchi uchun eng to'g'ri yondashuv qaysi?",
        "opts": ["Uningsiz baholash mezonlarini o'zgartirmaslik", "Moslashtirilgan o'quv sharoiti, bag'rikeng muhit va individual qo'llab-quvvatlashni ta'minlash", 'Uni umumiy sinf tadbirlaridan chetlatish', "Boshqa o'quvchilarga undan uzoq yurishni aytish"],
        "ans": 1,
    },
    {
        "cat": "O'quvchilar bilan ishlash",
        "q": "Yuqori sinf o'quvchilarini kasbga yo'naltirishda qaysi amaliyot eng foydali?",
        "opts": ["Faqat devorga plakat osib qo'yish", 'Bu ishni faqat bitiruv kechasida eslash', "Qiziqish diagnostikasi, mutaxassislar bilan uchrashuvlar va oliy/kasb ta'limi ekskursiyalari", "Barcha o'quvchilarga bitta kasbni majburlab tavsiya qilish"],
        "ans": 2,
    },
    {
        "cat": "Tarbiyasi og'ir o'quvchilar",
        "q": "Xulqida murakkablik bo'lgan (tarbiyasi og'ir) o'quvchi bilan ishlashni nimadan boshlash kerak?",
        "opts": ['Darsdan chiqarib yuborishdan', 'Darhol ichki ishlar organlariga yuborishdan', "Xulq ortidagi asl sababni (oila, muhit, psixologik holat) maxfiy va hurmat bilan o'rganishdan", 'Butun maktab oldida tanbeh berishdan'],
        "ans": 2,
    },
    {
        "cat": "Tarbiyasi og'ir o'quvchilar",
        "q": "Tarbiyasi og'ir o'quvchilar bilan profilaktik ishda eng samarali uchlik hamkorligi qaysi?",
        "opts": ['Faqat ijtimoiy tarmoq orqali ogohlantirish', "Faqat sinf sardori va o'quvchining o'zi", 'Maktab (psixolog, sinf rahbari) — Oila (ota-ona) — Mahalla / mutaxassislar', 'Direktor — qorovul — kotiba'],
        "ans": 2,
    },
    {
        "cat": "Tarbiyasi og'ir o'quvchilar",
        "q": "O'quvchining darsdan tashqari bo'sh vaqtini mazmunli tashkil etish qanday natija beradi?",
        "opts": ["O'quvchini charchatib, o'zlashtirishni pasaytiradi", "Salbiy muhit ta'sirini kamaytiradi, sport/san'at/kasb orqali o'ziga ishonchni oshiradi", "Profilaktikaga hech qanday ta'siri yo'q", 'Faqat maktab xarajatlarini oshiradi'],
        "ans": 1,
    },
    {
        "cat": "Tarbiyasi og'ir o'quvchilar",
        "q": "Maktabda bulling (zo'ravonlik va kamsitish) holati aniqlanganda rahbar qanday yo'l tutadi?",
        "opts": ["Bolalar o'zlari kelishib oladi deb e'tibor bermaydi", "Jabrlanuvchini himoya qiladi, har ikki tomon bilan psixologik ish va ota-onalar bilan uchrashuv o'tkazadi", "Jabrlanuvchini boshqa sinfga ko'chirib, muammoni yopadi", 'Holatni sinf chatida muhokama qiladi'],
        "ans": 1,
    },
    {
        "cat": "Tarbiyasi og'ir o'quvchilar",
        "q": "Tarbiyasi og'ir o'quvchining kichik ijobiy o'zgarishiga rahbar qanday munosabat bildirishi kerak?",
        "opts": ["O'z vaqtida e'tirof etib rag'batlantirish va ijobiy xulqni mustahkamlash", 'Sinfdoshlari oldida mazax qilish', 'Eski xatolarini yana eslatib tanqid qilish', "E'tibor bermaslik, chunki bu uning majburiyati"],
        "ans": 0,
    },
    {
        "cat": "Tarbiyasi og'ir o'quvchilar",
        "q": "Profilaktik hisobdagi o'quvchi uchun tuziladigan individual reja nimani o'z ichiga olishi shart?",
        "opts": ['Hech qanday muddatsiz umumiy maslahatlarni', 'Faqat yillik xulosa yozuvini', 'Faqat jazo choralarini', "Aniq maqsad, mas'ul mentor, to'garak/psixologik qo'llab-quvvatlash va oylik monitoringni"],
        "ans": 3,
    },
    {
        "cat": "O'qituvchilar bilan ishlash",
        "q": "O'qituvchi darsini kuzatib bo'lgach, rahbar qanday qayta aloqa (feedback) berishi eng to'g'ri?",
        "opts": ["Hech qanday tahlilsiz 'yaxshi' deb chiqib ketish", 'Faqat xatolarni sanab, jamoa oldida tanqid qilish', "Avval kuchli tomonlarini e'tirof etib, aniq dalillarga asoslangan 1–2 ta rivojlanish tavsiyasini yakkama-yakka berish", 'Dars kuzatuv natijasini sir saqlash'],
        "ans": 2,
    },
    {
        "cat": "O'qituvchilar bilan ishlash",
        "q": "Yosh (yangi ish boshlagan) o'qituvchini maktabga moslashtirishning eng samarali shakli qaysi?",
        "opts": ['Tajribali ustoz (mentor) biriktirish, ochiq darslar va muntazam metodik yordam tashkil etish', "Birinchi oydanoq qattiq tekshiruv o'tkazish", "Darhol eng og'ir sinf va ko'p soat berib qo'yish", "Uni pedagogik jamoadan ajratib qo'yish"],
        "ans": 0,
    },
    {
        "cat": "O'qituvchilar bilan ishlash",
        "q": "Jamoada ikki o'qituvchi o'rtasida nizo chiqqanda rahbar qanday pozitsiyada turishi kerak?",
        "opts": ["O'ziga yaqin bo'lgan tomonni qo'llab-quvvatlash", "Xolis vositachi bo'lib, faktlarga tayanib, ikki tomonni ham eshitgan holda konstruktiv yechimga olib kelish", 'Nizoni butun maktab chatida muhokama qilish', "Ikkala o'qituvchini ham ogohlantirishsiz ishdan bo'shatish"],
        "ans": 1,
    },
    {
        "cat": "O'qituvchilar bilan ishlash",
        "q": "O'qituvchilarning kasbiy charchashini (burnout) oldini olish uchun rahbar nima qilishi mumkin?",
        "opts": ["Ortiqcha majlis va keraksiz qog'ozbozlikni yanada oshirish", "Yuklamani adolatli taqsimlash, ortiqcha hisobotlarni qisqartirish va mehnatni munosib e'tirof etish", "Bu faqat o'qituvchining shaxsiy muammosi deb qarash", 'Dam olish kunlarida ham doimiy topshiriq yuborish'],
        "ans": 1,
    },
    {
        "cat": "O'qituvchilar bilan ishlash",
        "q": 'Maktabda metodik birlashmalar faoliyatini kuchaytirishning eng yaxshi usuli qaysi?',
        "opts": ["Faqat bir xil ma'ruzalarni o'qib eshittirish", "Dars tadqiqoti (Lesson Study), o'zaro dars tahlili va murakkab mavzular bo'yicha amaliy tajriba almashish", "Har bir o'qituvchini yakka holda ishlashga undash", 'Faqat bayonnoma yozib topshirish'],
        "ans": 1,
    },
    {
        "cat": "O'qituvchilar bilan ishlash",
        "q": "O'qituvchilarni attestatsiya va malaka toifalariga tayyorlashda maktab rahbarining roli nima?",
        "opts": ["Faqat hujjat yig'ish bilan cheklanish", 'Aralashmaslik', 'Ehtiyojni aniqlash, ichki trening va test simulyatsiyalarini tashkil etib, sharoit yaratish', "Toifa olishga xohishi yo'qlarni jazolash"],
        "ans": 2,
    },
    {
        "cat": "Ta'lim sifatini oshirish",
        "q": "Ta'lim sifatini baholashda faqat o'rtacha bahoga qaramasdan yana qaysi ko'rsatkich muhim?",
        "opts": ['Bayram tadbirlari soni', 'Maktab devorining rangi', "Bilim o'sish dinamikasi (qo'shilgan qiymat), o'quvchi savodxonligi va tanqidiy fikrlash natijalari", "O'qituvchilar yozgan konspektlar og'irligi"],
        "ans": 2,
    },
    {
        "cat": "Ta'lim sifatini oshirish",
        "q": 'CHSB yoki diagnostika natijalari past chiqqan fanda birinchi qilinadigan tizimli ish nima?',
        "opts": ["Barcha o'quvchilarga bir xil uy vazifasini 3 baravar ko'paytirish", "Savollar kesimida bilim bo'shliqlarini tahlil qilib, maqsadli qo'shimcha dars va qayta o'qitishni yo'lga qo'yish", "Faqat o'qituvchini ayblash", 'Natijalarni yashirish'],
        "ans": 1,
    },
    {
        "cat": "Ta'lim sifatini oshirish",
        "q": 'Formativ baholashning summativ baholashdan asosiy farqi nimada?',
        "opts": ["Farqi yo'q", "Formativ baholash faqat yil oxirida qo'yiladi", "Formativ baholash o'qish jarayonida qayta aloqa berib, o'quvchini rivojlantirishga xizmat qiladi", "Formativ baholash faqat direktor tomonidan qo'yiladi"],
        "ans": 2,
    },
    {
        "cat": "Ta'lim sifatini oshirish",
        "q": "PISA/TIMSS kabi xalqaro tadqiqotlar qanday ko'nikmalarni baholaydi?",
        "opts": ['Faqat qoidalarni yodlab aytib berishni', "Olgan bilimlarni real hayotiy vaziyatlarda qo'llash va tahliliy fikrlashni", 'Faqat rasmiy hujjatlarni bilishni', 'Tez yozish qobiliyatini'],
        "ans": 1,
    },
    {
        "cat": "Ta'lim sifatini oshirish",
        "q": "Maktabda xorijiy tillar va IT ta'limi sifatini oshirish uchun eng amaliy qadam qaysi?",
        "opts": ['Dars soatlarini faqat nazariy yodlashga ajratish', "Amaliy muloqot/loyiha muhitini yaratish, til sertifikatli kadrlarni qo'llab-quvvatlash va zamonaviy resurslardan foydalanish", 'Kompyuter sinfini doimo yopiq saqlash', 'Faqat imtihon oldidan tayyorlanish'],
        "ans": 1,
    },
    {
        "cat": "Ta'lim sifatini oshirish",
        "q": "O'quvchilarning o'qish savodxonligini oshirishga qaysi amaliyot bevosita yordam beradi?",
        "opts": ['Har kuni qisqa mutolaa, matnni tushunib muhokama qilish va barcha fanlarda matn bilan ishlash', 'Kutubxonani faqat ombor sifatida ishlatish', "Faqat ona tili o'qituvchisiga yuklash", 'Faqat qisqa test yechtirish'],
        "ans": 0,
    },
    {
        "cat": "Ta'lim sifatini oshirish",
        "q": "Ta'lim sifatini oshirishda ota-onalarning roli qanday bo'lishi eng samarali?",
        "opts": ["O'qituvchi ishiga qo'pol aralashish", 'Faqat baho talab qilish', "Farzandi taraqqiyotini kuzatib boruvchi, uyda qulay o'quv muhitini yaratuvchi hamkor bo'lish", 'Maktabga umuman kelmaslik'],
        "ans": 2,
    },
    {
        "cat": 'Psixologiya',
        "q": "Rahbarning emotsional intellekti (EQ) nimada namoyon bo'ladi?",
        "opts": ['Faqat buyruq berishda', 'Muammoga duch kelganda tez asabiylashishda', "O'z hissiyotlarini boshqara olish, boshqalarning holatini tushunish (empatiya) va munosabatni to'g'ri qurishda", "Har qanday holatda hissiyotlarni yashirib, qattiqqo'l ko'rinishda"],
        "ans": 2,
    },
    {
        "cat": 'Psixologiya',
        "q": "Stressli vaziyatda o'smir o'quvchi bilan suhbatlashganda eng muhim qoida qaysi?",
        "opts": ["Sinfdoshlari oldida so'roq qilish", 'Xotirjam tinglash, hissiyotini tan olish va ayblamasdan yechim izlash', "Ovozini balandlatib, gapini bo'lish", 'Muammosini kichik deb kulib yuborish'],
        "ans": 1,
    },
    {
        "cat": 'Psixologiya',
        "q": "O'smirlik davrining (12–16 yosh) asosiy psixologik xususiyatlaridan biri qaysi?",
        "opts": ["Hissiy barqarorlikning to'liq shakllanganligi", "O'zini namoyon etishga intilish, mustaqillik ehtiyoji va tengdoshlar e'tirofining muhimligi", 'Tengdoshlar fikriga mutlaqo befarqlik', "Kattalarning barcha gapini so'zsiz qabul qilish"],
        "ans": 1,
    },
    {
        "cat": 'Psixologiya',
        "q": "Faol tinglash (active listening) ko'nikmasi nimani anglatadi?",
        "opts": ["Suhbatdoshning o'rniga gapni tugatib qo'yish", "Suhbatdosh gapirganda telefonga qarab o'tirish", "To'liq diqqat bilan tinglash, asosiy fikrni qayta aniqlashtirish va ochiq savollar berish", "Faqat o'z fikrini isbotlash"],
        "ans": 2,
    },
    {
        "cat": 'Psixologiya',
        "q": 'Jamoaga psixologik xavfsiz muhit yaratish qanday natijaga olib keladi?',
        "opts": ["Intizom butunlay yo'qoladi", "Hamma faqat tanqid bilan shug'ullanadi", "Hech kim ishlamay qo'yadi", "Xodimlar va o'quvchilar yangi g'oya aytishdan, xatosini tan olib tuzatishdan qo'rqmaydi"],
        "ans": 3,
    },
    {
        "cat": 'Psixologiya',
        "q": "Ota-ona bilan murakkab suhbatni boshlashda 'sendvich' yoki ijobiy yondashuv qanday ishlaydi?",
        "opts": ['Muammoni aytmasdan suhbatni tugatish', 'Darhol shikoyat va ayblovdan boshlash', 'Yozma ravishda keskin ogohlantirish yuborish', "Avval bola haqidagi ijobiy jihatni aytib, so'ng aniq masalani muhokama qilish va hamkorlikdagi yechim bilan yakunlash"],
        "ans": 3,
    },
    {
        "cat": 'Rahbarlik vazifalari va etika',
        "q": 'Zamonaviy maktab direktorining asosiy liderlik uslubi qaysi?',
        "opts": ['Hech qanday qaror qabul qilmaydigan passiv uslub', 'Transformatsion va hamkorlikka asoslangan — jamoani umumiy maqsad atrofida birlashtiruvchi', "Barcha ishga o'zi aralashadigan mikromenejment", "Faqat buyruq beruvchi va qo'rqituvchi"],
        "ans": 1,
    },
    {
        "cat": 'Rahbarlik vazifalari va etika',
        "q": "Korrupsiyaga qarshi kurashishda maktab rahbarining shaxsiy mas'uliyati nimada?",
        "opts": ["Halollik, moliyaviy va kadrlar qarorlarida to'liq shaffoflik hamda manfaatlar to'qnashuviga yo'l qo'ymaslik", 'Bu masalani boshqalarga yuklash', "Norasmiy yig'imlarga ko'z yumish", 'Faqat tekshiruv kelganda ogohlantirish'],
        "ans": 0,
    },
    {
        "cat": 'Rahbarlik vazifalari va etika',
        "q": "Samarali vaqt boshqaruvi (Eyzenxauer matritsasi) bo'yicha rahbar avvalo qaysi ishlarga e'tibor beradi?",
        "opts": ['Barcha ishlarni oxirgi daqiqaga qoldirishga', 'Faqat telefonga javob berishga', "Shoshilinch ham, muhim ham bo'lmagan ishlarga", "Muhim va shoshilinch ishlarni tez bajarib, muhim lekin shoshilinch bo'lmagan strategik ishlarni rejalashtiradi"],
        "ans": 3,
    },
    {
        "cat": 'Rahbarlik vazifalari va etika',
        "q": "Ma'lumotlarga asoslangan qaror qabul qilish (data-driven leadership) deganda nima tushuniladi?",
        "opts": ['Faqat taxmin va eshitgan gaplarga tayanish', "Test natijalari, davomat, so'rovnomalar va dinamika tahliliga tayangan holda qaror chiqarish", 'Boshqa maktab rahbari nima qilsa shuni nusxalash', "Doim o'tgan yilgi qarorni takrorlash"],
        "ans": 1,
    },
    {
        "cat": 'Rahbarlik vazifalari va etika',
        "q": "Maktab rahbari o'zgarishlarni joriy etayotganda jamoa qarshiligini qanday kamaytiradi?",
        "opts": ["O'zgarishni kutilmaganda bir kunda majburlash orqali", 'Rejani hech kimga aytmaslik orqali', "Qarshilik qilganlarga bosim o'tkazish orqali", "O'zgarish sababini ochiq tushuntirish, jamoani muhokamaga jalb etish va kichik bosqichlardan boshlash orqali"],
        "ans": 3,
    },
    {
        "cat": 'Rahbarlik vazifalari va etika',
        "q": "Pedagogik va rahbarlik etikasiga ko'ra maxfiy ma'lumotlar bilan qanday ishlanadi?",
        "opts": ["O'quvchi va xodimlarning shaxsiy ma'lumotlari qat'iy maxfiy saqlanadi", 'Umumiy Telegram guruhlarda ulashiladi', 'Tanish-bilishlarga aytib beriladi', "Kerak bo'lmaganda ham ochiq e'lon qilinadi"],
        "ans": 0,
    },
    {
        "cat": 'Qonunchilik va qarorlar',
        "q": "O'zbekiston Respublikasining yangi tahrirdagi 'Ta'lim to'g'risida'gi Qonuni qaysi yilda qabul qilingan?",
        "opts": ['2022 yil', '2017 yil', '2024 yil', '2020 yil'],
        "ans": 3,
    },
    {
        "cat": 'Qonunchilik va qarorlar',
        "q": "'Pedagogning maqomi to'g'risida'gi Qonunining asosiy maqsadi nimadan iborat?",
        "opts": ["O'qituvchilarning malaka oshirishini bekor qilish", "Pedagogning huquqlarini, sha'ni va qadr-qimmatini himoya qilish, ularni kasbiga oid bo'lmagan ishlarga jalb qilishni taqiqlash", "O'qituvchilarga qo'shimcha ma'muriy yuklamalar berish", 'Faqat xususiy maktablarni nazorat qilish'],
        "ans": 1,
    },
    {
        "cat": 'Qonunchilik va qarorlar',
        "q": "'O'zbekiston — 2030' strategiyasida ta'lim sohasidagi asosiy ustuvor yo'nalishlardan biri qaysi?",
        "opts": ['Faqat yagona darslik bilan cheklanish', "Inklyuziv ta'limni to'xtatish", "Maktablarda xorijiy tillar va IT o'qitishni qisqartirish", "Ta'lim sifatini xalqaro standartlar darajasiga ko'tarish, o'qituvchilar nufuzini oshirish va zamonaviy maktab infratuzilmasini yaratish"],
        "ans": 3,
    },
    {
        "cat": 'Qonunchilik va qarorlar',
        "q": "O'qituvchilarni majburiy mehnatga va kasbiga oid bo'lmagan ishlarga jalb qilish qonunchilikka ko'ra qanday baholanadi?",
        "opts": ['Faqat bahor oylarida ruxsat etiladi', 'Direktor ixtiyorida', "Qat'iyan taqiqlanadi va javobgarlikka sabab bo'ladi", "Ota-onalar so'rasa mumkin"],
        "ans": 2,
    },
    {
        "cat": 'Qonunchilik va qarorlar',
        "q": "Umumiy o'rta ta'lim muassasalarida yangi baholash tizimi va malaka toifalarini berish (attestatsiya) qanday tamoyilga asoslanadi?",
        "opts": ["Mahalliy hokimiyat tavsiyasiga ko'ra", 'Faqat ish stajiga qarab avtomatik berish', "Faqat qog'oz hujjatlar soniga qarab", "O'qituvchining fan bilimi, pedagogik mahorati va shaffof sinov natijalariga asoslanish"],
        "ans": 3,
    },
    {
        "cat": 'Qonunchilik va qarorlar',
        "q": "O'zbekistonda maktab ta'limini rivojlantirishga qaratilgan Prezident va Vazirlar Mahkamasi qarorlari ijrosini ta'minlashda maktab rahbarining vazifasi nima?",
        "opts": ["Faqat yuqori tashkilot so'raganda eslash", "O'qituvchilardan imzo olib, amaliy ish qilmaslik", "Mazmunini jamoaga yetkazish, aniq yo'l xaritasi tuzib, bosqichma-bosqich ijrosini va hisobdorligini ta'minlash", "Qarorni shunchaki papkaga tikib qo'yish"],
        "ans": 2,
    },
]
assert len(LEADER_TEST_50_BANK) == 50, f"Expected 50 leader questions, got {len(LEADER_TEST_50_BANK)}"


import threading as _threading
import random as _random

_leader_alloc_lock = _threading.Lock()

# 8 yo'nalish bo'yicha yuzlab unikal ssenariy/situatsion savollar generatori
_LEADER_SCENARIO_SEEDS: dict[str, list[dict]] = {
    "Ta'lim muassasasini boshqarish": [
        {
            "tpl": "{m}-maktabda {s} choragida {k} ta sinfda hujjatlar kechikishi va nazorat sustligi aniqlandi. Direktor birinchi bo'lib qanday boshqaruv qarorini qabul qilishi kerak?",
            "good": "Mas'ul o'rinbosarlar bilan aniq muddat, ijro mezoni va haftalik qisqa monitoring jadvalini tasdiqlash",
            "bads": [
                "Barcha sinf rahbarlariga sababini o'rganmay bir xil intizomiy jazo qo'llash",
                "Muammoni keyingi o'quv yiligacha qoldirib, tekshiruv bo'lsa yashirish",
                "Faqat ota-onalar chatida o'qituvchilarni tanqid qilish",
            ],
        },
        {
            "tpl": "Maktabda yangi o'quv yili uchun {p}% resursni ustuvor yo'nalishlarga taqsimlash kerak. Qaysi mezon asosiy hisoblanadi?",
            "good": "O'quvchilar natijasi va xavfsizlik/laboratoriya ehtiyojlarini ko'rsatuvchi tahliliy ma'lumotlar",
            "bads": [
                "Hamma bo'limga tahlilsiz bir xil summa yozib qo'yish",
                "Faqat tashqi fasad bezagi uchun sarflash",
                "O'tgan yilgi smetani ko'rmasdan nusxalash",
            ],
        },
        {
            "tpl": "Direktor {k} nafar yosh o'rinbosarga vazifa topshirayotganda (delegatsiya) qanday yondashuv eng samarali?",
            "good": "Aniq maqsad, vakolat chegarasi, kutilayotgan natija va muddatni belgilab, oraliq yordam berish",
            "bads": [
                "Vazifani umumiy aytib, yakunida faqat tanqid qilish",
                "Hech kimga ishonmasdan hamma ishni o'zi bajarish",
                "Vazifa mazmunini yozma yoki aniq tushuntirmaslik",
            ],
        },
        {
            "tpl": "{m}-maktabda raqamli jurnal (eMaktab) bo'yicha o'qituvchilar faolligi {p}% atrofida. Ko'rsatkichni tizimli oshirish uchun nima qilish kerak?",
            "good": "Qiyinchiliklarni aniqlab, amaliy mini-trening o'tkazish va qulay texnik yordam tashkil etish",
            "bads": [
                "Texnik sharoitni tekshirmasdan barcha xodimlarga jarima solish",
                "Raqamli tizimdan voz kechib qog'oz jurnalga qaytish",
                "Faqat tekshiruv kuni tezda to'ldirishni buyurish",
            ],
        },
    ],
    "O'quvchilar bilan ishlash": [
        {
            "tpl": "{g}-sinfda o'quvchilarning {f} fanidan qiziqishi pasayib, uy vazifasini bajarish {p}% ga tushgan. Rahbar qanday tashabbus ko'rsatishi lozim?",
            "good": "Sinf rahbari va fan o'qituvchisi bilan interaktiv loyiha, amaliy mashg'ulot va rag'batlantiruvchi muhit yaratish",
            "bads": [
                "Barcha o'quvchilarga bir xil qattiq tanbeh berish",
                "Uy vazifasi hajmini sababini bilmay 3 baravar oshirish",
                "Bu holatni faqat o'quvchilarning dangasaligi deb e'tiborsiz qoldirish",
            ],
        },
        {
            "tpl": "{g}-sinfda {k} nafar iqtidorli o'quvchi olimpiadaga tayyorlanmoqda. Ularning salohiyatini to'liq ochish uchun eng to'g'ri chora qaysi?",
            "good": "Individual rivojlanish rejasi, tajribali mentor va qo'shimcha amaliy manbalar bilan ta'minlash",
            "bads": [
                "Ularni boshqa barcha fanlardan ozod qilish",
                "Hech qanday tizimsiz, faqat musobaqa kuni tayyorlash",
                "Sinfdoshlaridan ajratib qo'yish",
            ],
        },
        {
            "tpl": "{m}-maktabning {g}-sinfida haftalik davomat {p}% ni tashkil etdi. Muammoni bartaraf etishning eng to'g'ri yo'li qaysi?",
            "good": "Sababsiz qoldirish ildizini o'rganish, ota-ona va psixolog bilan hamkorlikda individual qo'llab-quvvatlash",
            "bads": [
                "Davomat jadvalini sun'iy ravishda to'g'rilab qo'yish",
                "O'quvchini butun sinf oldida uyaltirish",
                "Maktab eshigini yopib, kechikkanlarni uyiga qaytarib yuborish",
            ],
        },
    ],
    "Tarbiyasi og'ir o'quvchilar": [
        {
            "tpl": "{g}-sinfda {k} nafar o'quvchida darsni buzish va tengdoshlari bilan kelishmovchilik ko'paydi. Birinchi to'g'ri qadam qaysi?",
            "good": "Xulq sababini (oila, muhit, psixologik holat) maxfiy o'rganib, psixolog va ota-ona bilan individual reja tuzish",
            "bads": [
                "Butun maktab yig'inida ismini aytib tanqid qilish",
                "Darhol hujjatlarni chiqarib boshqa maktabga o'tkazishga urinish",
                "Hech qanday suhbatsiz darslardan chetlatish",
            ],
        },
        {
            "tpl": "{m}-maktabda {g}-sinf o'quvchisi darsdan keyin ko'chada nazoratsiz qolmoqda. Profilaktik nuqtayi nazardan eng samarali chora qaysi?",
            "good": "Oila va mahalla bilan hamkorlikda o'quvchini sport, san'at yoki kasb to'garagiga jalb etish va mentor biriktirish",
            "bads": [
                "Faqat jurnalga 'ogohlantirildi' deb yozib qo'yish",
                "O'quvchining ota-onasi bilan aloqani uzish",
                "Doimiy qo'pol tanbeh bilan nazorat qilish",
            ],
        },
        {
            "tpl": "Sinfda {g}-sinf o'quvchisiga nisbatan bulling (kamsitish) alomatlari sezildi. Rahbarning ustuvor harakati qanday bo'ladi?",
            "good": "Jabrlanuvchini xavfsiz muhit bilan ta'minlash, psixolog ishtirokida ikkala tomon va ota-onalar bilan ish olib borish",
            "bads": [
                "Bolalar o'zlari hal qiladi deb aralashmaslik",
                "Muammoni ijtimoiy tarmoqlarda oshkor qilish",
                "Jabrlanuvchini ayblab, jim yurishga undash",
            ],
        },
    ],
    "O'qituvchilar bilan ishlash": [
        {
            "tpl": "{f} fani o'qituvchisining dars kuzatuvida o'quvchilarning atigi {p}% i faol qatnashayotgani aniqlandi. Rahbar qanday qayta aloqa beradi?",
            "good": "Yakkama-yakka suhbatda kuchli tomonlarini e'tirof etib, o'quvchilarni jalb etuvchi 1–2 ta aniq metodik tavsiya berish",
            "bads": [
                "Pedagogik kengashda hamma oldida keskin tanqid qilish",
                "Hech qanday tahlilsiz dars soatlarini olib qo'yish",
                "Kuzatuv natijasini sir tutib, hech narsa demaslik",
            ],
        },
        {
            "tpl": "{m}-maktabga {f} fanidan {k} nafar yangi yosh mutaxassis ishga keldi. Ularning tez moslashishi uchun nima tashkil etiladi?",
            "good": "Tajribali ustoz-mentor biriktirish, o'zaro dars kuzatuvi va oyma-oy metodik qo'llab-quvvatlash",
            "bads": [
                "Birinchi haftadanoq eng murakkab sinf va maksimal yuklama berish",
                "Mustaqil o'zi o'rganadi deb hech qanday yordam bermaslik",
                "Darhol qattiq attestatsiya sinovidan o'tkazish",
            ],
        },
        {
            "tpl": "{m}-maktab jamoasida {k} nafar tajribali o'qituvchida kasbiy charchash belgilari ko'rindi. Rahbar qanday chora ko'rishi to'g'ri?",
            "good": "Ortiqcha hisobot va keraksiz yig'ilishlarni qisqartirish, yuklamani adolatli taqsimlash va mehnatni e'tirof etish",
            "bads": [
                "Dam olish kunlarida ham qo'shimcha topshiriq yuborish",
                "Yana ko'proq qog'oz nazoratini joriy etish",
                "Charchashga e'tibor bermay faqat natija talab qilish",
            ],
        },
    ],
    "Ta'lim sifatini oshirish": [
        {
            "tpl": "{m}-maktabning {g}-sinfida {f} fanidan {s} chorak CHSB natijasi {p}% chiqdi. Sifatni oshirishning eng to'g'ri tizimli qadami qaysi?",
            "good": "Mavzular va savollar kesimida bo'shliqlarni tahlil qilib, maqsadli qayta o'qitish va formativ baholashni kuchaytirish",
            "bads": [
                "Natijani yuqori ko'rsatish uchun baholarni sun'iy oshirish",
                "Barcha o'quvchilarga bir xil qo'shimcha ko'chirish vazifasini berish",
                "Faqat sinf rahbariga tanbeh berish bilan cheklanish",
            ],
        },
        {
            "tpl": "{f} fanida PISA/TIMSS tipidagi amaliy savollarda o'quvchilarning natijasi {p}% dan oshmadi. Qanday o'zgarish eng ko'p foyda beradi?",
            "good": "Yodlatish o'rniga hayotiy masalalar, matn/grafik tahlili va tanqidiy fikrlash topshiriqlarini darsga kiritish",
            "bads": [
                "Faqat qoidalarni ovoz chiqarib yodlatishni ko'paytirish",
                "Amaliy topshiriqlarni darsdan butunlay olib tashlash",
                "Faqat chorak oxirida bir marta test o'tkazish",
            ],
        },
        {
            "tpl": "{m}-maktabda {f} fanidan o'quvchilar o'zlashtirishini {p}% dan oshirish uchun metodik birlashma nimaga e'tibor qaratishi kerak?",
            "good": "Lesson Study (dars tadqiqoti), o'zaro tajriba almashish va har bir o'quvchi o'sish dinamikasini kuzatishga",
            "bads": [
                "Faqat bayonnomalarni chiroyli rasmiylashtirishga",
                "Har bir o'qituvchini yakkalanib ishlashga",
                "Dars jarayonida qayta aloqani bekor qilishga",
            ],
        },
    ],
    "Psixologiya": [
        {
            "tpl": "{g}-sinf o'quvchisi imtihon oldidan kuchli xavotir va stress holatida. Rahbar yoki psixolog qanday munosabat bildirishi to'g'ri?",
            "good": "Xotirjam tinglab, hissiyotini tan olish, bosimni kamaytirish va kichik bosqichli tayyorgarlik rejasini tuzish",
            "bads": [
                "Qo'rqmasang ham yiqilasan deb yanada qo'rqitish",
                "Muammosini arzimas deb kulib yuborish",
                "Sinfdoshlari oldida so'roq qilish",
            ],
        },
        {
            "tpl": "Ota-ona bilan {f} fani bahosi yuzasidan keskin suhbat bo'lmoqda. Emotsional intellektga (EQ) ega rahbar qanday yo'l tutadi?",
            "good": "Avval ota-onani bo'lmasdan tinglaydi, o'quvchining kuchli jihatini eslatib, faktlarga asoslangan hamkorlik yechimini taklif etadi",
            "bads": [
                "Ovozini balandlatib, ota-onaga qarshi chiqadi",
                "Faktlarni tekshirmay darhol o'qituvchini ayblaydi",
                "Suhbatni yarmida to'xtatib xonadan chiqarib yuboradi",
            ],
        },
        {
            "tpl": "{m}-maktabda {k} nafar xodim o'rtasida tushunmovchilik yuzaga keldi. Psixologik xavfsiz muhitni tiklash uchun nima muhim?",
            "good": "Xolis vositachi bo'lib, ikki tomonni teng eshitish va o'zaro hurmat asosida konstruktiv kelishuvga olib kelish",
            "bads": [
                "G'iybatlarga tayanib bir tomonni jazolash",
                "Mojaroni butun maktab chatida e'lon qilish",
                "Muammoni ko'rmaslikka olib e'tiborsiz qoldirish",
            ],
        },
    ],
    "Rahbarlik vazifalari va etika": [
        {
            "tpl": "Rahbarga bir kunda {k} ta turli topshiriq keldi. Eyzenxauer matritsasi bo'yicha u ishni nimadan boshlashi kerak?",
            "good": "Avval muhim va shoshilinch masalalarni hal qilib, muhim strategik ishlarga alohida vaqt ajratishdan",
            "bads": [
                "Eng oson, lekin ahamiyatsiz ishlardan",
                "Faqat ijtimoiy tarmoq xabarlariga javob berishdan",
                "Barcha ishlarni kechiktirib oxirgi daqiqaga qoldirishdan",
            ],
        },
        {
            "tpl": "{m}-maktabda yangi baholash yoki boshqaruv tartibi joriy etilayotganda jamoaning {p}% i ikkilanmoqda. Rahbar qanday harakat qiladi?",
            "good": "O'zgarish maqsadini ochiq tushuntirib, jamoani muhokamaga jalb qiladi va kichik amaliy qadamlardan boshlaydi",
            "bads": [
                "Tushuntirishsiz bir kunda qattiq buyruq bilan majburlaydi",
                "Ikkilanganlarni jazolash bilan qo'rqitadi",
                "Rejani yashirin holda amalga oshiradi",
            ],
        },
        {
            "tpl": "Maktab rahbari uchun {k} nafar xodim va o'quvchilarning shaxsiy ma'lumotlari bilan ishlashda qaysi etika qoidasi shart?",
            "good": "Maxfiylikni qat'iy saqlash va faqat xizmat doirasida, qonuniy asosda foydalanish",
            "bads": [
                "Qulay bo'lishi uchun umumiy guruhlarda ulashish",
                "Tanish-bilishlarga og'zaki aytib berish",
                "Keraksiz joylarda ochiq e'lon qilish",
            ],
        },
    ],
    "Qonunchilik va qarorlar": [
        {
            "tpl": "Maktabda yangi Prezident yoki Vazirlar Mahkamasi qarori qabul qilindi ({s} chorak). Rahbarning qonuniy va amaliy vazifasi nima?",
            "good": "Qaror mazmunini jamoaga yetkazib, muddatli yo'l xaritasi tuzish va ijrosini shaffof monitoring qilish",
            "bads": [
                "Hujjatni papkaga tikib, hech qanday ish qilmaslik",
                "Faqat yuqori tashkilot so'raganda eslash",
                "O'qituvchilardan mazmunini tushuntirmay imzo yig'ish",
            ],
        },
        {
            "tpl": "{m}-maktabda o'qituvchilarni kasbiga oid bo'lmagan ishlarga jalb qilish holati so'ralmoqda. 'Pedagogning maqomi to'g'risida'gi Qonunga ko'ra rahbar nima qilishi shart?",
            "good": "Bu talabni rad etish, chunki pedagoglarni kasbiga oid bo'lmagan ishlarga va majburiy mehnatga jalb etish qat'iyan taqiqlangan",
            "bads": [
                "Dam olish kunida bo'lsa ruxsat berish",
                "Yosh o'qituvchilarni majburlash",
                "Shikoyat bo'lmasa ko'z yumish",
            ],
        },
        {
            "tpl": "O'qituvchining malaka toifasini oshirish (attestatsiya) jarayonida {f} fani o'qituvchisiga nisbatan qaysi tamoyil ustuvor?",
            "good": "Fan bilimi, pedagogik mahorat va shaffof sinov natijalariga asoslangan adolatli baholash",
            "bads": [
                "Faqat ish staji ko'pligi uchun avtomatik toifa berish",
                "Shaxsiy munosabatlarga qarab qaror chiqarish",
                "Faqat qog'oz hujjatlar hajmiga qarash",
            ],
        },
    ],
}

_SCENARIO_SCHOOLS = list(range(1, 34))
_SCENARIO_SUBJECTS = ["Matematika", "Fizika", "Ingliz tili", "Ona tili", "Kimyo", "Biologiya", "Tarix", "Informatika", "Geografiya"]
_SCENARIO_GRADES = ["5", "6", "7", "8", "9", "10", "11"]
_SCENARIO_QUARTERS = ["1-", "2-", "3-", "4-"]
_SCENARIO_COUNTS = ["2", "3", "4", "5", "6", "8", "10"]
_SCENARIO_PCTS = ["35", "42", "48", "53", "58", "62", "68"]


def _question_sig(cat: str, q_text: str) -> str:
    return hashlib.sha256(f"{cat}|{q_text.strip().lower()}".encode("utf-8")).hexdigest()[:16]


def _make_shuffled_item(cat: str, q_text: str, opts: list[str], ans_idx: int, rng: _random.Random) -> dict:
    correct_text = opts[ans_idx]
    opts_copy = list(opts)
    rng.shuffle(opts_copy)
    return {
        "sig": _question_sig(cat, q_text),
        "cat": cat,
        "q": q_text,
        "opts": opts_copy,
        "ans": opts_copy.index(correct_text),
    }


def _generate_scenario_question(cat: str, rng: _random.Random, used_sigs: set[str]) -> dict:
    tpls = _LEADER_SCENARIO_SEEDS[cat]
    for _ in range(120):
        item = rng.choice(tpls)
        q_text = item["tpl"].format(
            m=rng.choice(_SCENARIO_SCHOOLS),
            f=rng.choice(_SCENARIO_SUBJECTS),
            g=rng.choice(_SCENARIO_GRADES),
            s=rng.choice(_SCENARIO_QUARTERS),
            k=rng.choice(_SCENARIO_COUNTS),
            p=rng.choice(_SCENARIO_PCTS),
        )
        sig = _question_sig(cat, q_text)
        if sig not in used_sigs:
            return _make_shuffled_item(cat, q_text, [item["good"]] + item["bads"], 0, rng)
    # Fallback — har doim kafolatlangan unikal signature (raqamli maktab/kod qo'shimchasi)
    item = rng.choice(tpls)
    uniq_tag = secrets.token_hex(2).upper()
    q_text = f"[{uniq_tag}] " + item["tpl"].format(
        m=rng.choice(_SCENARIO_SCHOOLS),
        f=rng.choice(_SCENARIO_SUBJECTS),
        g=rng.choice(_SCENARIO_GRADES),
        s=rng.choice(_SCENARIO_QUARTERS),
        k=rng.choice(_SCENARIO_COUNTS),
        p=rng.choice(_SCENARIO_PCTS),
    )
    return _make_shuffled_item(cat, q_text, [item["good"]] + item["bads"], 0, rng)


def allocate_unique_leader_50_questions(user_id: int) -> list[dict]:
    """Barcha rahbarlar uchun bir-biriga takrorlanmaydigan 50 ta savolni atomik band qiladi."""
    rng = _random.SystemRandom()
    now_str = datetime.now(TASHKENT_TZ).strftime("%Y-%m-%d %H:%M:%S")
    # 8 yo'nalish bo'yicha muvozanatli kvota (jami 50 ta)
    cat_quotas = {
        "Ta'lim muassasasini boshqarish": 7,
        "O'quvchilar bilan ishlash": 6,
        "Tarbiyasi og'ir o'quvchilar": 6,
        "O'qituvchilar bilan ishlash": 6,
        "Ta'lim sifatini oshirish": 7,
        "Psixologiya": 6,
        "Rahbarlik vazifalari va etika": 6,
        "Qonunchilik va qarorlar": 6,
    }

    with _leader_alloc_lock:
        with _get_db_conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute("SELECT signature FROM leader_question_reservations").fetchall()
            used_sigs = {r[0] for r in rows}

            # 1-bosqich: asosiy qo'lda yozilgan 50 savoldan hali hech kimga berilmaganlarini olish
            by_cat_static: dict[str, list[dict]] = defaultdict(list)
            for q in LEADER_TEST_50_BANK:
                sig = _question_sig(q["cat"], q["q"])
                if sig not in used_sigs:
                    by_cat_static[q["cat"]].append(q)

            selected: list[dict] = []
            local_sigs: set[str] = set()

            for cat, quota in cat_quotas.items():
                pool = by_cat_static.get(cat, [])
                rng.shuffle(pool)
                cat_picked = 0
                for q in pool:
                    if cat_picked >= quota:
                        break
                    it = _make_shuffled_item(q["cat"], q["q"], q["opts"], q["ans"], rng)
                    if it["sig"] not in used_sigs and it["sig"] not in local_sigs:
                        selected.append(it)
                        local_sigs.add(it["sig"])
                        used_sigs.add(it["sig"])
                        cat_picked += 1
                # 2-bosqich: yetishmagan savollarni unikal ssenariy generatoridan to'ldirish
                while cat_picked < quota:
                    it = _generate_scenario_question(cat, rng, used_sigs)
                    selected.append(it)
                    local_sigs.add(it["sig"])
                    used_sigs.add(it["sig"])
                    cat_picked += 1

            rng.shuffle(selected)

            # Barcha 50 savolni global SQLite bazada darhol band qilish
            conn.executemany(
                "INSERT OR IGNORE INTO leader_question_reservations(signature, user_id, status, assigned_at) VALUES (?, ?, 'active', ?)",
                [(it["sig"], int(user_id), now_str) for it in selected],
            )
            conn.commit()
    return selected


def _mark_leader_questions_completed(user_id: int, questions: list[dict]) -> None:
    sigs = [str(q.get("sig", "")) for q in questions if q.get("sig")]
    if not sigs:
        return
    with _get_db_conn() as conn:
        conn.executemany(
            "UPDATE leader_question_reservations SET status = 'completed' WHERE signature = ? AND user_id = ?",
            [(s, int(user_id)) for s in sigs],
        )
        conn.commit()


def _release_leader_active_reservations(user_id: int) -> None:
    """Agar rahbar testni o'zi bekor qilsa, band qilingan savollarni qayta bo'shatish."""
    with _get_db_conn() as conn:
        conn.execute(
            "DELETE FROM leader_question_reservations WHERE user_id = ? AND status = 'active'",
            (int(user_id),),
        )
        conn.commit()


def _get_leader_session(user_id: int) -> dict | None:
    with _get_db_conn() as conn:
        row = conn.execute(
            "SELECT current_idx, answers_json, questions_json, started_at FROM leader_test_sessions WHERE user_id = ?",
            (int(user_id),),
        ).fetchone()
    if not row:
        return None
    try:
        ans = json.loads(row[1]) if row[1] else {}
    except Exception:
        ans = {}
    try:
        qs = json.loads(row[2]) if row[2] else []
    except Exception:
        qs = []
    return {
        "current_idx": int(row[0]),
        "answers": {str(k): int(v) for k, v in ans.items()},
        "questions": qs if isinstance(qs, list) and len(qs) == 50 else [],
        "started_at": row[3],
    }


def _save_leader_session(
    user_id: int,
    current_idx: int,
    answers: dict,
    questions: list[dict],
    started_at: str,
) -> None:
    with _get_db_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO leader_test_sessions(user_id, current_idx, answers_json, questions_json, started_at) VALUES (?, ?, ?, ?, ?)",
            (
                int(user_id),
                int(current_idx),
                json.dumps(answers),
                json.dumps(questions, ensure_ascii=False),
                started_at,
            ),
        )
        conn.commit()


def _clear_leader_session(user_id: int) -> None:
    with _get_db_conn() as conn:
        conn.execute("DELETE FROM leader_test_sessions WHERE user_id = ?", (int(user_id),))
        conn.commit()


def _build_leader_50_result(user_id: int, answers: dict, questions: list[dict]) -> dict:
    u = registered_users.get(user_id) or {}
    cat_totals: dict[str, dict] = defaultdict(lambda: {"correct": 0, "total": 0})
    correct_total = 0

    for idx, q in enumerate(questions):
        cat = q["cat"]
        cat_totals[cat]["total"] += 1
        picked = answers.get(str(idx))
        if picked is not None and int(picked) == q["ans"]:
            cat_totals[cat]["correct"] += 1
            correct_total += 1

    score = round(correct_total * 2.0, 1)
    max_score = 100.0
    pct = round((score / max_score) * 100.0, 1)

    breakdown = []
    weak_cats = []
    for cat, st in cat_totals.items():
        c_score = st["correct"] * 2.0
        c_max = st["total"] * 2.0
        c_pct = round((st["correct"] / max(1, st["total"])) * 100.0, 1)
        breakdown.append({
            "label": cat,
            "score": c_score,
            "max": c_max,
            "pct": c_pct,
        })
        if c_pct < 70.0:
            weak_cats.append(f"{cat} ({c_pct:.0f}%)")

    if score >= 85:
        level_title = "Strategik transformatsion rahbar"
        overview = (
            "Rahbarlik salohiyati yuqori darajada shakllangan. Tizimli boshqaruv, jamoa bilan ishlash "
            "va ta'lim sifatini oshirish bo'yicha tajribangizni tuman miqyosida mentorlik orqali yoyish tavsiya etiladi."
        )
    elif score >= 65:
        level_title = "Barqaror operativ rahbar"
        overview = (
            "Kundalik boshqaruv va pedagogik jarayonlar barqaror yo'lga qo'yilgan. "
            "Past natija chiqqan yo'nalishlar bo'yicha maqsadli tahlil va zamonaviy metodlarni kuchaytirish lozim."
        )
    elif score >= 45:
        level_title = "Reaktiv / o'tish bosqichidagi rahbar"
        overview = (
            "Asosiy vazifalar bajarilmoqda, ammo profilaktika, psixologik boshqaruv va strategik rejalashtirishda "
            "tizimli yondashuvni kuchaytirish talab etiladi."
        )
    else:
        level_title = "Shoshilinch metodik va boshqaruv ko'magiga muhtoj rahbar"
        overview = (
            "Boshqaruv, qonunchilik va pedagogik sifat ko'rsatkichlari bo'yicha tuman metodik xizmati ko'magida "
            "zudlik bilan individual rivojlanish rejasi tuzish tavsiya etiladi."
        )

    gaps_text = ", ".join(weak_cats) if weak_cats else "Sezilarli bo'shliq aniqlanmadi"
    weak_focus = weak_cats[0] if weak_cats else "strategik sifat monitoringi"

    rec = {
        "saved_at": datetime.now(TASHKENT_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "date": datetime.now(TASHKENT_TZ).strftime("%d.%m.%Y"),
        "tg_user_id": int(user_id),
        "schoolId": u.get("school") or "",
        "system": "Telegram Bot · 50 unikal savol",
        "role": "Maktab rahbari",
        "category": "Maktab rahbari (50 unikal savol × 2 ball)",
        "name": str(u.get("full_name") or f"Rahbar #{user_id}"),
        "subject": "Rahbarlik salohiyati (8 yo'nalish · 50 unikal savol)",
        "score": score,
        "maxScore": max_score,
        "correct": correct_total,
        "totalQ": 50,
        "pct": pct,
        "stage1": f"{sum(b['score'] for b in breakdown[:4]):.0f}/{sum(b['max'] for b in breakdown[:4]):.0f} (Boshqaruv/Jamoa)",
        "stage2": f"{sum(b['score'] for b in breakdown[4:]):.0f}/{sum(b['max'] for b in breakdown[4:]):.0f} (Sifat/Psixologiya/Qonun)",
        "gaps": gaps_text,
        "init_data_verified": True,
        "aiAnalysis": {
            "levelTitle": level_title,
            "aiOverview": overview,
            "breakdown": breakdown,
            "horizon30": f"Ustuvor yo'nalish ({weak_focus}) bo'yicha ichki audit, dars tahlili va qisqa muddatli chora-tadbirlar rejasini ishga tushiring.",
            "horizon60": "Metodik birlashmalar, psixolog va ota-onalar hamkorligini kuchaytirib, oraliq monitoring o'tkazing.",
            "horizon90": "Natijalarni tahlil qiling, o'sish dinamikasini hujjatlashtiring va ilg'or tajribalarni tuman miqyosida ulashing.",
        },
    }
    return rec


def _leader_question_keyboard(q_idx: int, opts: list[str]) -> InlineKeyboardMarkup:
    letters = ["A", "B", "C", "D"]
    rows = []
    for i, opt in enumerate(opts):
        short = opt if len(opt) <= 44 else opt[:41] + "…"
        rows.append([
            InlineKeyboardButton(
                text=f"{letters[i]}) {short}",
                callback_data=f"lt:{q_idx}:{i}",
            )
        ])
    rows.append([
        InlineKeyboardButton(text="🛑 Testni bekor qilish", callback_data="lt_cancel"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _render_leader_question(msg: Message, q_idx: int, questions: list[dict], edit: bool = False) -> None:
    q = questions[q_idx]
    letters = ["A", "B", "C", "D"]
    opts_full = "\n".join(f"<b>{letters[i]})</b> {html.escape(opt)}" for i, opt in enumerate(q["opts"]))
    txt = (
        f"🧑‍💼 <b>Rahbar testi · {q_idx + 1} / 50 savol</b>\n"
        f"📂 Yo'nalish: <b>{html.escape(q['cat'])}</b> · <i>2 ball</i>\n"
        f"🔐 <i>Unikal to'plam (takrorlanmaydi)</i>\n\n"
        f"❓ <b>{html.escape(q['q'])}</b>\n\n"
        f"{opts_full}"
    )
    kb = _leader_question_keyboard(q_idx, q["opts"])
    if edit:
        try:
            await msg.edit_text(txt, reply_markup=kb, parse_mode="HTML")
            return
        except Exception:
            pass
    await msg.answer(txt, reply_markup=kb, parse_mode="HTML")


async def _start_or_resume_leader_test(target_msg: Message, user_id: int) -> None:
    if not is_admin_user(user_id) and (registered_users.get(user_id) or {}).get("role") != "Maktab rahbari":
        await target_msg.answer(
            "🧑‍💼 Bu test <b>Maktab rahbari</b> va adminlar uchun.\n"
            "Rolingizni o'zgartirish uchun <code>/profile</code> buyrug'ini yuboring.",
            parse_mode="HTML",
        )
        return

    sess = _get_leader_session(user_id)
    if sess and sess["questions"] and 0 <= sess["current_idx"] < 50:
        await _render_leader_question(target_msg, sess["current_idx"], sess["questions"], edit=False)
        return

    now_str = datetime.now(TASHKENT_TZ).strftime("%Y-%m-%d %H:%M:%S")
    unique_qs = allocate_unique_leader_50_questions(user_id)
    _save_leader_session(user_id, 0, {}, unique_qs, now_str)
    await target_msg.answer(
        "🧑‍💼 <b>Maktab rahbari diagnostik testi boshlandi!</b>\n\n"
        "• Jami: <b>50 ta unikal savol</b> (8 ta yo'nalish)\n"
        "• 🔐 Har bir rahbar uchun <b>alohida band qilinadi</b> — boshqa rahbarlar bilan takrorlanmaydi!\n"
        "• Baholash: har bir to'g'ri javob <b>2 ball</b> (maksimal <b>100 ball</b>)\n"
        "• Yakunda AI tahlil ko'rsatiladi va natija avtomatik <b>adminga Excel hisobot</b> uchun saqlanadi.",
        parse_mode="HTML",
    )
    await _render_leader_question(target_msg, 0, unique_qs, edit=False)


@router.message(Command("leader_test"))
async def cmd_leader_test(message: Message) -> None:
    if message.from_user:
        await _start_or_resume_leader_test(message, message.from_user.id)


@router.callback_query(F.data == "leader_test_start")
async def cb_leader_test_start(callback: CallbackQuery) -> None:
    await callback.answer()
    if callback.message:
        await _start_or_resume_leader_test(callback.message, callback.from_user.id)


@router.callback_query(F.data == "lt_cancel")
async def cb_leader_test_cancel(callback: CallbackQuery) -> None:
    _release_leader_active_reservations(callback.from_user.id)
    _clear_leader_session(callback.from_user.id)
    await callback.answer("Test bekor qilindi.")
    if callback.message:
        try:
            await callback.message.edit_text("🛑 Rahbar testi bekor qilindi. Qayta boshlash uchun /leader_test yuboring.")
        except Exception:
            await callback.message.answer("🛑 Rahbar testi bekor qilindi.")


@router.callback_query(F.data.startswith("lt:"))
async def cb_leader_test_answer(callback: CallbackQuery) -> None:
    user_id = callback.from_user.id
    parts = (callback.data or "").split(":")
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        await callback.answer("Noto'g'ri tugma", show_alert=True)
        return

    q_idx, chosen_opt = int(parts[1]), int(parts[2])
    sess = _get_leader_session(user_id)
    if not sess or not sess["questions"]:
        await callback.answer("Faol test topilmadi. /leader_test bilan boshlang.", show_alert=True)
        return

    if q_idx != sess["current_idx"]:
        await callback.answer("Bu savol allaqachon belgilangan.", show_alert=False)
        return

    questions = sess["questions"]
    answers = sess["answers"]
    answers[str(q_idx)] = chosen_opt
    next_idx = q_idx + 1

    if next_idx < 50:
        _save_leader_session(user_id, next_idx, answers, questions, sess["started_at"])
        await callback.answer(f"Belgilandi ({next_idx}/50)")
        if callback.message:
            await _render_leader_question(callback.message, next_idx, questions, edit=True)
        return

    # 50/50 yakunlandi!
    _mark_leader_questions_completed(user_id, questions)
    _clear_leader_session(user_id)
    rec = _build_leader_50_result(user_id, answers, questions)
    test_results.insert(0, rec)
    save_test_result_db(rec, user_key=f"tg:{user_id}")
    asyncio.create_task(notify_admins_about_leader_result(rec))

    summary_txt = "🎉 <b>50 savollik Rahbar testi yakunlandi!</b>\n\n" + build_leader_ai_summary_text(rec)
    summary_txt += "\n\n✅ <i>Natijangiz adminga yuborildi va Excel hisobot bazasiga saqlandi.</i>"
    await callback.answer("Test yakunlandi!")
    if callback.message:
        try:
            await callback.message.edit_text(
                summary_txt,
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="🏅 Sertifikatim", callback_data="my_certificate_pdf")],
                    [InlineKeyboardButton(text="🏆 Haftalik Top", callback_data="weekly_top_open")],
                ]),
                parse_mode="HTML",
            )
        except Exception:
            await callback.message.answer(summary_txt, parse_mode="HTML")


async def start_web_server() -> web.AppRunner:
    global http_session
    if http_session is None or http_session.closed:
        http_session = ClientSession(timeout=ClientTimeout(total=15))

    app = web.Application(client_max_size=2 * 1024 * 1024)
    app.router.add_get("/", handle_index)
    app.router.add_get("/index.html", handle_index)
    app.router.add_get("/pedagog", handle_pedagog_portal)
    app.router.add_get("/oqituvchi_portal_app.html", handle_pedagog_portal)
    app.router.add_get("/attestatsiya", handle_attestatsiya_dashboard)
    app.router.add_get("/attestatsiya_2026_bahor_lotin.html", handle_attestatsiya_dashboard)
    app.router.add_get("/health", handle_health)
    app.router.add_post("/api/results", handle_save_result)
    app.router.add_post("/api/translate", handle_live_translate)
    app.router.add_get("/api/tts", handle_tts)
    app.router.add_get("/api/questions/used", handle_get_used_questions)
    app.router.add_post("/api/questions/reserve", handle_reserve_questions)
    app.router.add_get("/api/admin/stats", handle_admin_stats)
    app.router.add_post("/api/admin/stats", handle_admin_stats)
    app.router.add_get("/api/admin/export", handle_admin_export)
    app.router.add_post("/api/admin/export", handle_admin_export)
    app.router.add_get("/api/certificate", handle_certificate_api)

    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", "10000"))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    logging.info("Veb-server %s-portda ishga tushdi.", port)
    return runner


async def main() -> None:
    global bot_instance, http_session
    load_data_store()
    runner = await start_web_server()
    bot = None
    try:
        if not BOT_TOKEN:
            logging.error(
                "BOT_TOKEN muhit o'zgaruvchisi topilmadi! Render -> Environment bo'limiga BOT_TOKEN qo'shing."
            )
            while True:
                await asyncio.sleep(3600)
            return

        bot = Bot(token=BOT_TOKEN)
        bot_instance = bot
        dp = Dispatcher(storage=MemoryStorage())
        dp.include_router(router)

        await bot.delete_webhook(drop_pending_updates=False)
        reminder_task = None
        if ENABLE_DAILY_REMINDER:
            reminder_task = asyncio.create_task(daily_reminder_loop(bot))
        logging.info("Telegram bot polling ishga tushmoqda...")
        try:
            await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
        finally:
            if reminder_task is not None:
                reminder_task.cancel()
    finally:
        if bot is not None:
            await bot.session.close()
        if http_session is not None and not http_session.closed:
            await http_session.close()
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
