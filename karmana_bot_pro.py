import asyncio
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

    .att-tab-btn.active {
      background-color: #1e40af;
      color: #ffffff;
      box-shadow: 0 2px 6px rgba(30, 64, 175, 0.25);
    }
    .att-kpi-card { transition: transform 0.15s ease, box-shadow 0.15s ease; }
    .att-kpi-card:hover { transform: translateY(-2px); box-shadow: 0 8px 20px rgba(15, 23, 42, 0.06); }
    th.att-sortable { cursor: pointer; user-select: none; }
    th.att-sortable:hover { background-color: #e2e8f0; }
  </style>
  <script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"></script>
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
      <img src="data:image/webp;base64,UklGRjQPAABXRUJQVlA4ICgPAABQPwCdASqQAJAAPmEskkWkIqGlqRTr2LAMCWUG+OeN4ETnBYkGc9QLPm+nPcDc63psO9H17h+t8J/xv6H/KfmhzDOqf+P6Dfyb8P/w/Or/VeIvya/yPUR9m73Taj0CO7//O8OjVi8D/8v+1fAB/N/6j/w/K38Mr0/2Av55/bPVo/u/Ir+h/6T2Df55/hOuX6UbWYN56BPBnnpvrB2B7A3bZAn8dcZXyGLc1BJGhECqUyNPgkfJKSSwop+Jgda1ylhQiyIRMTKAJHgQo4RKPGmgqCSvVuK62Nk4k3JarCxfos7gX/Xi9IHySxsU9oOyjW8OW1S1rY7xhoK83eflQE2dwav+dDtERGNUO6wYLqXBTGq//oeABvR0TfGHl4wIezCMzh1keHykfZQxEd81n53nG2JixAFBimMdtth2VAK+d9J33wrTxFA5t7NvhU/sfYlYj1D9i0fz9xbbeyYSHc0NC8w4FZ+1xqt0VDYZnGSz9avbABAkVINS00ZnzzQfy47ppwYiIJDumFHr8UI+ydAl6X6q5tnTKZYg0Uzt9y9AH8gIOY190ehK1zSu9GIeuFSSswawTzGTIPMu7lYG6Shg9qJP+hF3V9S90l82iiaeT6tyAgpbFh0s55SaoVSFQC1YLyL/ptmvZAeK9Kzq15+/QxYkW1DF41T8f/P0sKNWJoWoAAD+/mexNtRvE3bZs6w5y694dN4gguU8sda0B+qzr+gjodQKy6QD9IN2vwDZfwkHrtwIEke9Oskec3hZ86mweCDI6H9jpDYDC6jbNYp+42YDWn2Nr6cgvaW6mlZGa4Jy8M+zzklRi2ecC2n5ykYQvikusxTZy5G6+hqakWTSYlSnDRGlyq6jYB5QzE8GD1kMmHsukRHQUQmYBvTR81xmBzc0FZNYuCZ+2MquZZqwq9E0Vd9e5gKieA8n2TLvXQZiNC2I+IOpfiyPC+1EYPFUZXexknqFGKhfBlpnFX7z/hJ8OIDAjsRKscemeLIPARSwYLsXxNvhYu5nBnafOda4oPXK8d8pGMpz1k+G+ISEE1Wq2wFWRIZtgaI/xchSiDDUpgkdAwSr+UMbW4wdoWC83H7LQlZjQ3o8sVI8guMt6plP0pandsU/6l5feK5mjmlLtOUmm9difEgdnBhlvztH6I3tMlUvLK5mQpysEtkgQcE19jPMix1nXN8us0XsdB9pybKzAHUF3dma01aDh0oRH/mYU7P2pcxeD/wQzco9m2XGqTQKjy1zKNR8MrbqGdKc2SgeBb+Dqbots66Wowkq5HUmUnbm05lHglMWLdcItS92QdrealG5dsuxBP/lQQIpMsnOKXhUujBz8ea4SW0owg32/t3nr9qiZKsgAn4OlTPFdALWtXs9t5EpM0Le3PcqPaZ066Joh3MCGueuf8DpaYcoz3ZQhngbqWv+wcYT5vR5vyQUDxsUX7BZgnqW6i2KmYKqCBtDSB4o/lJZ8FRw4F39RMHlNLvXGIvdKMObt9oHZ5SKHrqKtkrw1FsHoYVNKDgBfh7bZwn19Y8SAlI1t+KOt+vrF4UjxsXlsodQvhSmCfodXez36y6H5bzdxnk7OF6L2mA4sKXEu0TmyF1VcnLldfR/IcYUio/kvXrluLNYz6at3oopGLO5Wn+3WGE5tLn7bRsr2xuWG/vAZnde53ymehk9EP2ENTU2klRi7pSjx/6W/ZEPMi8Kmj5JbnlcQdF36yIsXdyHeL2Q46BBV4ONknAuF0meOIQ8fdww5yZSD9Q7ogWOzskOd1NHsxK/fq4C9/OSJHGan15xssYpVOW929YZM6+YTnC47r/NX2nT0cJ4XCkG+wq2f4O+Ah29779DRHhApsXpq3zRI0vjpjj9W/c+XGQrkzymsl8pwwuKU51n/aTNxrC1XCD/go9b6OilYCU7rEijLwstFIzcGI5tcarNOTBN/Xa5U9tJ5OzNrHGTKe6VUR/4oJuK/CMdjVCOqlxHbHGPxaDoLsKLtLSKpPRUMF5hqkKfqYgw+1iMIqsXHJI75xKorAingPz03ElbRf9coNyQDBRDbijP/DVyzP5rcEYE4+wpu5snIa4oOyGzOVTF65ZuyUHvJtX/SIo2lzhHowpz+jfBsnzOcBYPO5T7k3Ip82ccWJIKVstqadgp1yHr3LBcL/lctwDHc9RlXvxBHhoEYorBQaNoBWPC02UXQ4IpJpOxsxGoR/N207NpKIdjzpWYu/46WT2I0wincj5pNRUqJz2/vhmZiyn81qtdN5klui7gYidzyqJ/TA9Rieo7HnzMEvcO+Zv8YYMKLVfqgUbq4URpI0285ZizaPO9dj06e+rZFOeMiwZKuawhnYy49jEoN8F+EBEX+eFtATHfvDf57f7DFiHv8GMm29NRm4QiStpNtjQzzW80uMX+m6/EvtqyLz+dUJV4hUCwbuu+oj2gZEq4f/xEQeLKyMS/NsitS89I2UkpMHzgRyQWrUA2pLoEksygwq/FzPExy6aBiW5f6mKgicV91sp/63T+00RBdxJ4xNw+cOU77F2J39/aFdZK3j4aqHvlSTZYViU2Ej6AS6lQ6u0bTu3RdjbotnDE7KsX8NtQGPq96eHbsjs+Q5+7iUM415ZkU9Y7Oi0ofII6vvVSqukRbi2gTMYeZi7WPI+0pFI7Fpr13iuod5bx87tcj89DpNl3kse5Dv4hpulL9hIn82wnnXy2DTvltdNHSWqlWp1M4n6y/KL1DNDdvYvtKvR2QDvG9tMjuBxOmOIUlf4Cvyifm865u2iGymctorTCXHQ1IR1ezJB9nTiR/q4cxAcq1wrgQ4sR+MNFZxkmPttOP016Pt0XLWXNsHrZhPHXEr4HHJ1zPUVqyrTIaypWziBf6g2MhLpbjyIgrquzg32szjWuo2O8ddqwMHOUrF7JtkEiqjCa7qzkowC9bBfeScDIqnhTLLVegM9/MLamiclf81xi4v+71RbUoylsvM9eFP1wJTjIDCZ2IBRxoUpyVvwPWCU23uJpnmq+J7GFbYezvmonCT6aG/UJce430mPbd0viKOA2zNsYKlmi1jvhF43fp9ecGzwpxlgt10XeWwcwybj1yD3Ks2yo/TFpoNYTCUC8HcVD/K+YzCE86WcA/EcYawgm4xhZrxaMolv8kySG4u4W8geXrV5v1MTZ5cQP2qHZGJ7g+mGyqqFukmEF/aTZ6G6b3rC1Peb6jt83E1KAakW5nXntzJDJuUUeKXhjUzsnZDjB9IwLwQ+4y1pT+0/Sya3o9UK2D5o9v1dmBqSnqfTP1FMne5cSYTT2/zA78+d2N9eQxC46lmNMS9caohWZCLzvLU5iqnYjyzxc7atE+IuDFQ8RitPEzxLaUGXAz0NRTPsmBFWUs1ns0j0h+F1Wg53lx36zv9ugQcODgdFAmIbY7XaT+nodCGKhsgrv9tUnLKrTJNbMDXWynn9XWzWgAOWz+4wDIWQvx681v5tBG//e9YCgWKTT2T2hifnnT1+vfXoMURy3VMSG3kxwjEUSDVAtkOnYtdo/V0uqlbmM9yjxep94Y2ACnHTXMuL5FjvUoMQdhvkqmB26cATcTwJOG3yI2mqkpG1fBUyIeCShMEMyaVKLnzbqLoix5KgTcYHqjNtcqVkWk5KhALTfPs3/Wxb6/r74sEgihz7ZPKIK1ox9oRrCiiGoK4bdbERx6GujalGCNaVcnZiMVxRtPF1m3moTkJ8o61VZ3Ccb91ZJI5FoaeZ44q0LSfKvvhLS77jVZZegEFDeutxeLEVD7XryWkZZexkpNnxFo5ZhKme1eAwa2Kexlom0zJyvRpm6nu4RMWkr77QyWytUU1ByzUnKoJGuso7pUoTCeLo73Bj+7tFkqGC1ImnmiT8AMRUazczL/1XNPlgdarbUeceDwoWzrCpllEHzgVyR28W/bpk14WBrJa7qqyIJNpzPCXuKr7pzyGgKbjgmpk+mhOIMXEb5Mai5V9t3vjIPx5wn3psFHnQZ/RMJnnXCKQ8KBWc+qti+klyzIUrbQER624Bjr7vkCq/QCDimLYy+N3YM1qqh2ET/di9P4LF7Y6yVYP+vQ2QJ6AaX76fklunXSaglZvZDE8Qt/UK7IUWoOXBFQMdFgFtXDbbMtR5gflnl8uS+kkrQ9znifawAcVripiPEC4ewctqvi3j7Hk2os8a1B0FTiJVUBAKNrt/hXdfE53WVFF/D2AIfUDf5knbYtXyU/a/ae9D2MFcz5Kax4dXoJN+bAU2xUavta1RYtamY/QBxdcDb7wxmL+5rB+yuhR+BTuLBrq9V+qODrYXk+2KqH23BtuSnOndnEeAdbet3fnpjq63+vLlw7HHdNkQBc0ZprMmKuMl4H0pE97PZ7GCSIqa7B4csBFfmztJdEKldl/5neiBcJ+dflhPYsFIH/NJpdJVMgi73alxy1aEyXBR41kgOC4d0WuAcvJdluUPKUTHiBXzOlJJwowrw6aDZ3avagykDKk4I5gsiMnxmx5l5zHkio+n8g9+u6FK7KZdPQhaOzU9fKw8ZW9ejiGquTAfv50K0gHFitXGAcJ3GNOw77LFJM0xAJyy0LFkDg7SnWRAthvIbzGgj4E9OCOxCbhl+4qk365Y+epUJ9fC9QVkGysin9UhDFYIk030yex6VQHfskSQFVffLEYwAxbigKrM8XlpyfsOF67XeAPJxH9kKgKdKhScwzfaoW8rQWLuRJ0XlQqSAaVe+W1TplNz7I3xA0Co9DapaClz9LC6vA/69vxbY9kWGpduhtCEPdgKyhdxkuMBijSsKZNafGxzgK8CBn6tNPeQi3YDh6x35EJ9RLiTLDT65gwXu2qCMQA/uo4ew6+qfuI9bZ2lCvp17EmSPkIEWOgFq9G/4P6S0p6plj3Y4bplPN+5/SG8/CjUZqorSDIvPXfGKQ0GGyxtfOe86P/WEKxP0FJemai+Y0FRZbY7i7Wh174Lrrpf2E7HtZwnOPPorVBi+Oi/4BeG7qXVJ94JIBfxmTSihAglNXfJ/lVdBFRJOOyr4KSJWNNvmryhD6HPllMu+HCWUb2UB57BPLEVw/Q3g9g/A9mwskOBEsPSWVp3wpmPn0gv1sRSnFHINSyF+0YVq4xe9Y6xCY4ffyRvqHamuB6ED3PxxMvvTurhZTdIWZj5ohxmBOU9oBVp5ovuOjE6PGCcrkhNBvwQjEs8G3zwqPziRFgAA" alt="Zuhra AI" style="width:100%;height:100%;object-fit:cover;border-radius:9999px;pointer-events:none;" draggable="false" />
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
    <section id="mainSectionCardsGrid" aria-label="Asosiy bo'limlar" class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4 sm:gap-5">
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
      <button
        type="button"
        onclick="openAttestatsiyaModule()"
        class="group text-left bg-gradient-to-br from-emerald-50 via-white to-teal-50 hover:from-emerald-100/75 hover:to-teal-100/75 border-2 border-emerald-300 rounded-3xl p-5 shadow-sm hover:shadow-md transition flex flex-col justify-between gap-4 cursor-pointer"
      >
        <div class="space-y-2">
          <span class="inline-block px-3 py-1 rounded-full text-[11px] font-extrabold bg-emerald-600 text-white shadow-xs">
            YASHIL · 33 MAKTAB · 755 PEDAGOG
          </span>
          <h2 class="text-base sm:text-lg font-black text-emerald-950 group-hover:text-emerald-800">
            Pedagoglar attestatsiyasi natijalari
          </h2>
          <p class="text-xs sm:text-sm text-slate-600 leading-relaxed">
            O‘qituvchilar va maktab direktori uchun bahorgi attestatsiya tahlili: toifalar, navbatdan tashqari natijalar va interaktiv jadval.
          </p>
        </div>
        <span class="text-xs font-extrabold text-emerald-700 group-hover:translate-x-0.5 transition">Natijalarni ochish →</span>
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
        <div id="wfAttestatsiyaRoleBox" class="hidden p-4 rounded-2xl bg-gradient-to-r from-emerald-50 via-teal-50 to-cyan-50 border border-emerald-300 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div>
            <div class="text-xs sm:text-sm font-black text-emerald-950">📊 Pedagoglar attestatsiyasi natijalari</div>
            <div class="text-[11px] sm:text-xs text-emerald-800 mt-0.5">
              Bahorgi attestatsiya (33 ta maktab · 755 nafar pedagog): toifalar, navbatdan tashqari natijalar va maktablar jadvali.
            </div>
          </div>
          <button type="button" onclick="openAttestatsiyaModule()" class="shrink-0 px-4 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs sm:text-sm font-extrabold shadow-sm transition cursor-pointer">
            Natijalarni ko‘rish →
          </button>
        </div>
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
    
    <!-- MODUL: PEDAGOGLAR ATTESTATSIYASI NATIJALARI (O'qituvchilar va Maktab direktori) -->
    <section id="module-attestatsiya" class="hidden space-y-5 fade-in">
      <div class="bg-white rounded-3xl border border-slate-200 shadow-sm p-5 sm:p-6 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
        <div>
          <div class="flex flex-wrap items-center gap-2 mb-2">
            <button type="button" onclick="returnToMainSection()" class="px-3 py-1 rounded-full bg-slate-100 hover:bg-slate-200 text-slate-700 text-xs font-bold transition cursor-pointer">
              ← Bosh sahifa
            </button>
            <div class="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-emerald-50 text-emerald-700 text-xs font-semibold border border-emerald-200">
              <span class="w-2 h-2 rounded-full bg-emerald-600"></span>
              Bahorgi attestatsiya · 33 ta maktab
            </div>
          </div>
          <h2 class="text-2xl sm:text-3xl font-extrabold tracking-tight text-slate-900">
            Pedagoglar attestatsiyasi natijalari
          </h2>
          <p class="text-xs sm:text-sm text-slate-500 mt-1">
            O‘qituvchilar va maktab direktori uchun · Manba: <span class="font-medium text-slate-700">Attestatsiya bahorgi 22222.xls</span>
          </p>
        </div>

        <nav class="flex flex-wrap gap-2" aria-label="Attestatsiya ko‘rinishlari">
          <button type="button" data-att-tab="overview" onclick="switchAttTab('overview')" class="att-tab-btn active px-3.5 py-2 rounded-xl text-xs sm:text-sm font-semibold bg-slate-100 text-slate-700 transition cursor-pointer">Umumiy ko‘rinish</button>
          <button type="button" data-att-tab="categories" onclick="switchAttTab('categories')" class="att-tab-btn px-3.5 py-2 rounded-xl text-xs sm:text-sm font-semibold bg-slate-100 text-slate-700 transition cursor-pointer">Toifalar</button>
          <button type="button" data-att-tab="extra" onclick="switchAttTab('extra')" class="att-tab-btn px-3.5 py-2 rounded-xl text-xs sm:text-sm font-semibold bg-slate-100 text-slate-700 transition cursor-pointer">Navbatdan tashqari</button>
          <button type="button" data-att-tab="table" onclick="switchAttTab('table')" class="att-tab-btn px-3.5 py-2 rounded-xl text-xs sm:text-sm font-semibold bg-slate-100 text-slate-700 transition cursor-pointer">Jadval</button>
        </nav>
      </div>

      <div class="px-4 py-3 rounded-2xl bg-amber-50 border border-amber-200 text-xs text-amber-900">
        <strong>Eslatma:</strong> Yuborilgan kodda 1–27-maktablar keltirilgan (27-maktabning uzrli ustuni kesilgan). Qolgan <strong>28–33-maktablar</strong> bo‘yicha alohida raqamlar yuborilmagani sababli ular umumiy farq qatori sifatida ko‘rsatildi — jami KPI ko‘rsatkichlari (755 / 85 / 670 / 350) to‘liq mos keladi.
      </div>

      <div class="grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4">
        <div class="att-kpi-card bg-white rounded-2xl border border-slate-200 p-4 sm:p-5">
          <p class="text-xs font-semibold uppercase tracking-wide text-slate-500">Jami ishtirok etganlar</p>
          <p class="text-2xl sm:text-3xl font-extrabold text-slate-900 mt-1">755</p>
          <p class="text-xs text-slate-500 mt-1.5">Majburiy: <span class="font-semibold text-indigo-700">85</span> · Navb. tashqari: <span class="font-semibold text-blue-700">670</span></p>
        </div>
        <div class="att-kpi-card bg-white rounded-2xl border border-slate-200 p-4 sm:p-5">
          <p class="text-xs font-semibold uppercase tracking-wide text-slate-500">Toifa olganlar (Oliy / 1 / 2)</p>
          <p class="text-2xl sm:text-3xl font-extrabold text-emerald-700 mt-1">357</p>
          <p class="text-xs text-slate-500 mt-1.5">Oliy: <span class="font-semibold text-emerald-700">79</span> · 1-toifa: <span class="font-semibold text-sky-700">129</span> · 2-toifa: <span class="font-semibold text-amber-700">149</span></p>
        </div>
        <div class="att-kpi-card bg-white rounded-2xl border border-slate-200 p-4 sm:p-5">
          <p class="text-xs font-semibold uppercase tracking-wide text-slate-500">Navb. tashqari o‘ta olmagan</p>
          <p class="text-2xl sm:text-3xl font-extrabold text-rose-600 mt-1">350</p>
          <p class="text-xs text-slate-500 mt-1.5">670 nafardan <span class="font-semibold text-rose-600">52,2%</span> i o‘ta olmagan</p>
        </div>
        <div class="att-kpi-card bg-white rounded-2xl border border-slate-200 p-4 sm:p-5">
          <p class="text-xs font-semibold uppercase tracking-wide text-slate-500">Boshqa natijalar</p>
          <p class="text-2xl sm:text-3xl font-extrabold text-slate-800 mt-1">34 / 16 / 18</p>
          <p class="text-xs text-slate-500 mt-1.5">Mutaxassis: <span class="font-semibold">34</span> · Loyiq emas: <span class="font-semibold text-rose-700">11+5</span> · Uzrli: <span class="font-semibold">18</span></p>
        </div>
      </div>

      <div id="att-tab-overview" class="space-y-5">
        <div class="grid grid-cols-1 lg:grid-cols-12 gap-5">
          <div class="lg:col-span-5 bg-white rounded-2xl border border-slate-200 shadow-sm p-5">
            <h3 class="text-base font-bold text-slate-900">Attestatsiya turlari bo‘yicha ulush</h3>
            <p class="text-xs text-slate-500 mt-0.5 mb-3">Jami 755 nafar ishtirokchi taqsimoti</p>
            <div class="relative h-64 sm:h-72"><canvas id="attChartTypes"></canvas></div>
          </div>
          <div class="lg:col-span-7 bg-white rounded-2xl border border-slate-200 shadow-sm p-5">
            <h3 class="text-base font-bold text-slate-900">Umumiy natijalar va toifalar taqsimoti</h3>
            <p class="text-xs text-slate-500 mt-0.5 mb-3">Barcha 33 ta maktab bo‘yicha jamlanma ko‘rsatkichlar</p>
            <div class="relative h-64 sm:h-72"><canvas id="attChartResultsSummary"></canvas></div>
          </div>
        </div>
        <div class="bg-white rounded-2xl border border-slate-200 shadow-sm p-5">
          <div class="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 mb-4">
            <div>
              <h3 class="text-base font-bold text-slate-900">Maktablar bo‘yicha ishtirok etgan pedagoglar soni</h3>
              <p class="text-xs text-slate-500 mt-0.5">Navbatdagi majburiy va navbatdan tashqari ishtirokchilar</p>
            </div>
            <div class="flex items-center gap-2">
              <label for="attOverviewSort" class="text-xs font-medium text-slate-600">Saralash:</label>
              <select id="attOverviewSort" onchange="renderAttParticipation()" class="text-xs sm:text-sm rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-slate-700">
                <option value="total_desc">Jami (ko‘pdan kamga)</option>
                <option value="no_asc">Maktab raqami bo‘yicha</option>
                <option value="extra_desc">Navbatdan tashqari (ko‘pdan kamga)</option>
                <option value="mandatory_desc">Navbatdagi majburiy (ko‘pdan kamga)</option>
              </select>
            </div>
          </div>
          <div class="relative h-96 sm:h-[420px]"><canvas id="attChartParticipation"></canvas></div>
        </div>
      </div>

      <div id="att-tab-categories" class="hidden space-y-5">
        <div class="bg-white rounded-2xl border border-slate-200 shadow-sm p-5">
          <div class="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3 mb-4">
            <div>
              <h3 class="text-base font-bold text-slate-900">Maktablar kesimida toifa va natijalar</h3>
              <p class="text-xs text-slate-500 mt-0.5">Oliy, birinchi, ikkinchi toifa, mutaxassis va lavozimiga loyiq emas ko‘rsatkichlari</p>
            </div>
            <div class="flex flex-wrap items-center gap-2">
              <select id="attCatFocus" onchange="renderAttCategories()" class="text-xs sm:text-sm rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-slate-700">
                <option value="all">Barcha toifalar (ustma-ust)</option>
                <option value="oliy">Faqat Oliy toifa</option>
                <option value="birinchi">Faqat Birinchi toifa</option>
                <option value="ikkinchi">Faqat Ikkinchi toifa</option>
                <option value="mutaxassis">Faqat Mutaxassis saqlangan</option>
                <option value="unfit_total">Faqat Loyiq emas (11 + 5)</option>
                <option value="excused_absent">Faqat Uzrli qatnashmagan</option>
              </select>
              <select id="attCatLimit" onchange="renderAttCategories()" class="text-xs sm:text-sm rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-slate-700">
                <option value="33">Barchasi</option>
                <option value="15">TOP-15</option>
                <option value="10">TOP-10</option>
              </select>
            </div>
          </div>
          <div class="relative h-96 sm:h-[430px]"><canvas id="attChartCategories"></canvas></div>
        </div>
        <div class="grid grid-cols-1 md:grid-cols-3 gap-4" id="attTopHighlights"></div>
      </div>

      <div id="att-tab-extra" class="hidden space-y-5">
        <div class="bg-white rounded-2xl border border-slate-200 shadow-sm p-5">
          <div class="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 mb-4">
            <div>
              <h3 class="text-base font-bold text-slate-900">Navbatdan tashqari attestatsiya: ishtirok va o‘ta olmaganlar</h3>
              <p class="text-xs text-slate-500 mt-0.5">670 nafar navbatdan tashqari ishtirokchidan 350 nafari (52,2%) attestatsiyadan o‘ta olmagan</p>
            </div>
            <div class="flex items-center gap-2">
              <label for="attExtraSort" class="text-xs font-medium text-slate-600">Saralash:</label>
              <select id="attExtraSort" onchange="renderAttExtra()" class="text-xs sm:text-sm rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-slate-700">
                <option value="failed_desc">O‘ta olmaganlar soni (ko‘pdan kamga)</option>
                <option value="rate_desc">O‘ta olmaganlik ulushi % (yuqoridan pastga)</option>
                <option value="extra_desc">Jami navbatdan tashqari (ko‘pdan kamga)</option>
                <option value="no_asc">Maktab raqami bo‘yicha</option>
              </select>
            </div>
          </div>
          <div class="relative h-96 sm:h-[420px]"><canvas id="attChartExtra"></canvas></div>
        </div>
        <div class="bg-white rounded-2xl border border-slate-200 shadow-sm p-5">
          <h4 class="text-sm font-bold text-slate-900 mb-3">Navbatdan tashqari attestatsiyadan o‘ta olmaganlik ulushi (%)</h4>
          <div class="relative h-80"><canvas id="attChartExtraRate"></canvas></div>
        </div>
      </div>

      <div id="att-tab-table" class="hidden bg-white rounded-2xl border border-slate-200 shadow-sm p-5 space-y-4">
        <div class="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
          <div>
            <h3 class="text-base font-bold text-slate-900">To‘liq ma’lumotlar jadvali</h3>
            <p class="text-xs text-slate-500 mt-0.5">Saralash uchun ustun sarlavhasini bosing</p>
          </div>
          <input type="search" id="attTableSearch" oninput="renderAttTable()" placeholder="Maktab qidirish (masalan: 2-AFChO‘IM, 15)..." class="w-full sm:w-72 rounded-xl border border-slate-300 px-3.5 py-2 text-sm text-slate-800 placeholder:text-slate-400 focus:outline-none focus:ring-2 focus:ring-blue-500" />
        </div>
        <div class="overflow-x-auto rounded-xl border border-slate-200">
          <table class="min-w-full divide-y divide-slate-200 text-xs sm:text-sm">
            <thead class="bg-slate-100 text-slate-700 font-semibold">
              <tr>
                <th class="att-sortable px-3 py-2.5 text-left whitespace-nowrap" onclick="sortAttTable('no')">№</th>
                <th class="att-sortable px-3 py-2.5 text-left whitespace-nowrap" onclick="sortAttTable('school')">Maktab</th>
                <th class="att-sortable px-3 py-2.5 text-right whitespace-nowrap" onclick="sortAttTable('total')">Jami</th>
                <th class="att-sortable px-3 py-2.5 text-right whitespace-nowrap" onclick="sortAttTable('mandatory')">Majburiy</th>
                <th class="att-sortable px-3 py-2.5 text-right whitespace-nowrap" onclick="sortAttTable('extraordinary')">Navb. tashqari</th>
                <th class="att-sortable px-3 py-2.5 text-right whitespace-nowrap" onclick="sortAttTable('extra_failed')">O‘ta olmagan</th>
                <th class="att-sortable px-3 py-2.5 text-right whitespace-nowrap" onclick="sortAttTable('fail_rate')">O‘ta olm. %</th>
                <th class="att-sortable px-3 py-2.5 text-right whitespace-nowrap" onclick="sortAttTable('oliy')">Oliy</th>
                <th class="att-sortable px-3 py-2.5 text-right whitespace-nowrap" onclick="sortAttTable('birinchi')">1-toifa</th>
                <th class="att-sortable px-3 py-2.5 text-right whitespace-nowrap" onclick="sortAttTable('ikkinchi')">2-toifa</th>
                <th class="att-sortable px-3 py-2.5 text-right whitespace-nowrap" onclick="sortAttTable('mutaxassis')">Mutaxassis</th>
                <th class="att-sortable px-3 py-2.5 text-right whitespace-nowrap" onclick="sortAttTable('unfit')">Loyiq emas</th>
                <th class="att-sortable px-3 py-2.5 text-right whitespace-nowrap" onclick="sortAttTable('unfit_no_higher')">Oliy ma’l.siz</th>
                <th class="att-sortable px-3 py-2.5 text-right whitespace-nowrap" onclick="sortAttTable('excused_absent')">Uzrli</th>
              </tr>
            </thead>
            <tbody id="attTableBody" class="divide-y divide-slate-100 bg-white"></tbody>
            <tfoot id="attTableFoot" class="bg-blue-50 font-bold text-slate-900 border-t-2 border-blue-200"></tfoot>
          </table>
        </div>
      </div>
    </section>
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

      ["workflow", "ranking", "abituriyent", "xorijiy", "attestatsiya"].forEach(m => {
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
      if (modName === "attestatsiya") {
        initAttestatsiyaModule();
      } else if (modName === "ranking") {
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
      const attRoleBox = document.getElementById("wfAttestatsiyaRoleBox");
      if (attRoleBox) attRoleBox.classList.toggle("hidden", !(isLeader || isTeacher));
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


  </script>

  <script>
    const ATT_RAW_DATA = [
      { no: 1,  school: "1-maktab",  total: 22, mandatory: 4, extraordinary: 18, extra_failed: 12, oliy: 1, birinchi: 0,  ikkinchi: 6,  mutaxassis: 3, unfit: 0, unfit_no_higher: 0, excused_absent: 0 },
      { no: 2,  school: "2-AFChO‘IM",  total: 47, mandatory: 4, extraordinary: 43, extra_failed: 23, oliy: 6, birinchi: 6,  ikkinchi: 11, mutaxassis: 0, unfit: 1, unfit_no_higher: 0, excused_absent: 3 },
      { no: 3,  school: "3-maktab",  total: 33, mandatory: 1, extraordinary: 32, extra_failed: 17, oliy: 2, birinchi: 3,  ikkinchi: 7,  mutaxassis: 0, unfit: 0, unfit_no_higher: 0, excused_absent: 1 },
      { no: 4,  school: "4-maktab",  total: 30, mandatory: 5, extraordinary: 25, extra_failed: 12, oliy: 9, birinchi: 3,  ikkinchi: 4,  mutaxassis: 0, unfit: 2, unfit_no_higher: 0, excused_absent: 2 },
      { no: 5,  school: "5-maktab",  total: 34, mandatory: 4, extraordinary: 30, extra_failed: 16, oliy: 1, birinchi: 7,  ikkinchi: 9,  mutaxassis: 1, unfit: 1, unfit_no_higher: 0, excused_absent: 1 },
      { no: 6,  school: "6-maktab",  total: 28, mandatory: 1, extraordinary: 27, extra_failed: 17, oliy: 2, birinchi: 5,  ikkinchi: 7,  mutaxassis: 1, unfit: 0, unfit_no_higher: 0, excused_absent: 0 },
      { no: 7,  school: "7-maktab",  total: 24, mandatory: 4, extraordinary: 20, extra_failed: 11, oliy: 5, birinchi: 3,  ikkinchi: 6,  mutaxassis: 0, unfit: 0, unfit_no_higher: 0, excused_absent: 2 },
      { no: 8,  school: "8-maktab",  total: 35, mandatory: 6, extraordinary: 29, extra_failed: 15, oliy: 5, birinchi: 6,  ikkinchi: 8,  mutaxassis: 0, unfit: 1, unfit_no_higher: 0, excused_absent: 1 },
      { no: 9,  school: "9-maktab",  total: 14, mandatory: 6, extraordinary: 8,  extra_failed: 2,  oliy: 1, birinchi: 3,  ikkinchi: 5,  mutaxassis: 3, unfit: 0, unfit_no_higher: 0, excused_absent: 1 },
      { no: 10, school: "10-maktab", total: 36, mandatory: 5, extraordinary: 31, extra_failed: 19, oliy: 2, birinchi: 6,  ikkinchi: 7,  mutaxassis: 1, unfit: 1, unfit_no_higher: 0, excused_absent: 0 },
      { no: 11, school: "11-maktab", total: 29, mandatory: 0, extraordinary: 29, extra_failed: 18, oliy: 2, birinchi: 3,  ikkinchi: 4,  mutaxassis: 2, unfit: 0, unfit_no_higher: 0, excused_absent: 0 },
      { no: 12, school: "12-maktab", total: 20, mandatory: 3, extraordinary: 17, extra_failed: 14, oliy: 2, birinchi: 2,  ikkinchi: 1,  mutaxassis: 1, unfit: 0, unfit_no_higher: 0, excused_absent: 0 },
      { no: 13, school: "13-maktab", total: 27, mandatory: 5, extraordinary: 22, extra_failed: 17, oliy: 1, birinchi: 3,  ikkinchi: 2,  mutaxassis: 2, unfit: 0, unfit_no_higher: 2, excused_absent: 0 },
      { no: 14, school: "14-maktab", total: 21, mandatory: 6, extraordinary: 15, extra_failed: 8,  oliy: 1, birinchi: 2,  ikkinchi: 2,  mutaxassis: 2, unfit: 1, unfit_no_higher: 3, excused_absent: 0 },
      { no: 15, school: "15-maktab", total: 18, mandatory: 1, extraordinary: 17, extra_failed: 5,  oliy: 2, birinchi: 4,  ikkinchi: 6,  mutaxassis: 1, unfit: 0, unfit_no_higher: 0, excused_absent: 0 },
      { no: 16, school: "16-maktab", total: 9,  mandatory: 1, extraordinary: 8,  extra_failed: 3,  oliy: 3, birinchi: 2,  ikkinchi: 0,  mutaxassis: 1, unfit: 0, unfit_no_higher: 0, excused_absent: 0 },
      { no: 17, school: "17-maktab", total: 29, mandatory: 3, extraordinary: 26, extra_failed: 14, oliy: 1, birinchi: 5,  ikkinchi: 8,  mutaxassis: 1, unfit: 0, unfit_no_higher: 0, excused_absent: 0 },
      { no: 18, school: "18-maktab", total: 20, mandatory: 3, extraordinary: 17, extra_failed: 7,  oliy: 0, birinchi: 7,  ikkinchi: 3,  mutaxassis: 3, unfit: 0, unfit_no_higher: 0, excused_absent: 0 },
      { no: 19, school: "19-maktab", total: 20, mandatory: 2, extraordinary: 18, extra_failed: 10, oliy: 2, birinchi: 3,  ikkinchi: 4,  mutaxassis: 0, unfit: 1, unfit_no_higher: 0, excused_absent: 1 },
      { no: 20, school: "20-maktab", total: 12, mandatory: 2, extraordinary: 10, extra_failed: 7,  oliy: 1, birinchi: 0,  ikkinchi: 3,  mutaxassis: 0, unfit: 1, unfit_no_higher: 0, excused_absent: 0 },
      { no: 21, school: "21-maktab", total: 36, mandatory: 4, extraordinary: 32, extra_failed: 21, oliy: 5, birinchi: 5,  ikkinchi: 3,  mutaxassis: 2, unfit: 1, unfit_no_higher: 0, excused_absent: 1 },
      { no: 22, school: "22-maktab", total: 20, mandatory: 3, extraordinary: 17, extra_failed: 9,  oliy: 2, birinchi: 3,  ikkinchi: 6,  mutaxassis: 0, unfit: 0, unfit_no_higher: 0, excused_absent: 1 },
      { no: 23, school: "23-maktab", total: 4,  mandatory: 2, extraordinary: 2,  extra_failed: 1,  oliy: 1, birinchi: 1,  ikkinchi: 1,  mutaxassis: 1, unfit: 0, unfit_no_higher: 0, excused_absent: 0 },
      { no: 24, school: "24-maktab", total: 5,  mandatory: 1, extraordinary: 4,  extra_failed: 2,  oliy: 0, birinchi: 1,  ikkinchi: 2,  mutaxassis: 0, unfit: 0, unfit_no_higher: 0, excused_absent: 0 },
      { no: 25, school: "25-maktab", total: 10, mandatory: 1, extraordinary: 9,  extra_failed: 3,  oliy: 1, birinchi: 3,  ikkinchi: 3,  mutaxassis: 0, unfit: 0, unfit_no_higher: 0, excused_absent: 0 },
      { no: 26, school: "26-maktab", total: 6,  mandatory: 1, extraordinary: 5,  extra_failed: 3,  oliy: 0, birinchi: 1,  ikkinchi: 1,  mutaxassis: 1, unfit: 0, unfit_no_higher: 0, excused_absent: 0 },
      { no: 27, school: "27-maktab", total: 16, mandatory: 0, extraordinary: 16, extra_failed: 8,  oliy: 2, birinchi: 1,  ikkinchi: 3,  mutaxassis: 2, unfit: 0, unfit_no_higher: 0, excused_absent: 0 },
      { no: 28, school: "28–33-maktab (jami qolgan)*", total: 150, mandatory: 7, extraordinary: 143, extra_failed: 56, oliy: 19, birinchi: 41, ikkinchi: 27, mutaxassis: 6, unfit: 1, unfit_no_higher: 0, excused_absent: 4 }
    ].map(r => ({
      ...r,
      unfit_total: r.unfit + r.unfit_no_higher,
      fail_rate: r.extraordinary > 0 ? +(r.extra_failed * 100 / r.extraordinary).toFixed(1) : 0
    }));

    const attCharts = {};
    let attInitialized = false;
    let attSortCol = "no";
    let attSortAsc = true;

    function openAttestatsiyaModule() {
      switchTopModule("attestatsiya");
      window.scrollTo({ top: 0, behavior: "smooth" });
    }

    function destroyAttChart(key) {
      if (attCharts[key]) {
        try { attCharts[key].destroy(); } catch (e) {}
        attCharts[key] = null;
      }
    }

    function initAttestatsiyaModule() {
      if (typeof Chart === "undefined") return;
      if (!attInitialized) {
        attInitialized = true;
        renderAttTypesAndSummary();
      }
      renderAttParticipation();
      renderAttCategories();
      renderAttExtra();
      renderAttTable();
    }

    function switchAttTab(tab) {
      ["overview", "categories", "extra", "table"].forEach(t => {
        const panel = document.getElementById("att-tab-" + t);
        if (panel) panel.classList.toggle("hidden", t !== tab);
      });
      document.querySelectorAll("[data-att-tab]").forEach(btn => {
        btn.classList.toggle("active", btn.getAttribute("data-att-tab") === tab);
      });
      initAttestatsiyaModule();
    }

    function renderAttTypesAndSummary() {
      destroyAttChart("types");
      const c1 = document.getElementById("attChartTypes");
      if (c1) {
        attCharts.types = new Chart(c1, {
          type: "doughnut",
          data: {
            labels: ["Navbatdan tashqari (670)", "Navbatdagi majburiy (85)"],
            datasets: [{ data: [670, 85], backgroundColor: ["#2563eb", "#4f46e5"], borderWidth: 2, borderColor: "#fff" }]
          },
          options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { position: "bottom" } } }
        });
      }
      destroyAttChart("summary");
      const c2 = document.getElementById("attChartResultsSummary");
      if (c2) {
        attCharts.summary = new Chart(c2, {
          type: "bar",
          data: {
            labels: ["Oliy", "1-toifa", "2-toifa", "Mutaxassis", "Loyiq emas", "Uzrli", "O‘ta olmagan"],
            datasets: [{
              label: "Pedagoglar soni",
              data: [79, 129, 149, 34, 16, 18, 350],
              backgroundColor: ["#059669", "#0284c7", "#d97706", "#64748b", "#be123c", "#8b5cf6", "#f43f5e"],
              borderRadius: 6
            }]
          },
          options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { y: { beginAtZero: true } } }
        });
      }
    }

    function renderAttParticipation() {
      const mode = (document.getElementById("attOverviewSort") || {}).value || "total_desc";
      const list = [...ATT_RAW_DATA].sort((a, b) => {
        if (mode === "no_asc") return a.no - b.no;
        if (mode === "extra_desc") return b.extraordinary - a.extraordinary;
        if (mode === "mandatory_desc") return b.mandatory - a.mandatory;
        return b.total - a.total;
      });
      destroyAttChart("part");
      const c = document.getElementById("attChartParticipation");
      if (!c) return;
      attCharts.part = new Chart(c, {
        type: "bar",
        data: {
          labels: list.map(r => r.school),
          datasets: [
            { label: "Majburiy", data: list.map(r => r.mandatory), backgroundColor: "#4f46e5" },
            { label: "Navbatdan tashqari", data: list.map(r => r.extraordinary), backgroundColor: "#2563eb" }
          ]
        },
        options: { responsive: true, maintainAspectRatio: false, scales: { x: { stacked: true, ticks: { maxRotation: 60, minRotation: 35, font: { size: 10 } } }, y: { stacked: true, beginAtZero: true } } }
      });
    }

    function renderAttCategories() {
      const focus = (document.getElementById("attCatFocus") || {}).value || "all";
      const lim = parseInt((document.getElementById("attCatLimit") || {}).value || "33", 10);
      let list = [...ATT_RAW_DATA];
      if (focus !== "all") list.sort((a, b) => b[focus] - a[focus]);
      else list.sort((a, b) => (b.oliy + b.birinchi + b.ikkinchi) - (a.oliy + a.birinchi + a.ikkinchi));
      list = list.slice(0, lim);

      destroyAttChart("cat");
      const c = document.getElementById("attChartCategories");
      if (c) {
        const datasets = focus === "all" ? [
          { label: "Oliy", data: list.map(r => r.oliy), backgroundColor: "#059669" },
          { label: "1-toifa", data: list.map(r => r.birinchi), backgroundColor: "#0284c7" },
          { label: "2-toifa", data: list.map(r => r.ikkinchi), backgroundColor: "#d97706" },
          { label: "Mutaxassis", data: list.map(r => r.mutaxassis), backgroundColor: "#64748b" },
          { label: "Loyiq emas", data: list.map(r => r.unfit_total), backgroundColor: "#be123c" }
        ] : [{ label: focus, data: list.map(r => r[focus]), backgroundColor: "#0284c7", borderRadius: 6 }];

        attCharts.cat = new Chart(c, {
          type: "bar",
          data: { labels: list.map(r => r.school), datasets },
          options: { responsive: true, maintainAspectRatio: false, scales: { x: { stacked: focus === "all", ticks: { maxRotation: 60, minRotation: 35, font: { size: 10 } } }, y: { stacked: focus === "all", beginAtZero: true } } }
        });
      }

      const hi = document.getElementById("attTopHighlights");
      if (hi) {
        const onlyIndividual = ATT_RAW_DATA.filter(r => r.no <= 27);
        const topOliy = [...onlyIndividual].sort((a, b) => b.oliy - a.oliy).slice(0, 3);
        const top1 = [...onlyIndividual].sort((a, b) => b.birinchi - a.birinchi).slice(0, 3);
        const top2 = [...onlyIndividual].sort((a, b) => b.ikkinchi - a.ikkinchi).slice(0, 3);
        const card = (title, col, items, key) => `
          <div class="bg-white rounded-2xl border border-slate-200 p-4">
            <h4 class="text-xs font-extrabold uppercase tracking-wide ${col} mb-2">${title}</h4>
            <ul class="space-y-1 text-xs text-slate-700">
              ${items.map((x, i) => `<li class="flex justify-between"><span>${i+1}. ${x.school}</span><strong>${x[key]} nafar</strong></li>`).join("")}
            </ul>
          </div>`;
        hi.innerHTML =
          card("TOP-3: Oliy toifa (1–27)", "text-emerald-700", topOliy, "oliy") +
          card("TOP-3: 1-toifa (1–27)", "text-sky-700", top1, "birinchi") +
          card("TOP-3: 2-toifa (1–27)", "text-amber-700", top2, "ikkinchi");
      }
    }

    function renderAttExtra() {
      const mode = (document.getElementById("attExtraSort") || {}).value || "failed_desc";
      const list = [...ATT_RAW_DATA].sort((a, b) => {
        if (mode === "rate_desc") return b.fail_rate - a.fail_rate;
        if (mode === "extra_desc") return b.extraordinary - a.extraordinary;
        if (mode === "no_asc") return a.no - b.no;
        return b.extra_failed - a.extra_failed;
      });
      destroyAttChart("extra");
      const c1 = document.getElementById("attChartExtra");
      if (c1) {
        attCharts.extra = new Chart(c1, {
          type: "bar",
          data: {
            labels: list.map(r => r.school),
            datasets: [
              { label: "Navbatdan tashqari", data: list.map(r => r.extraordinary), backgroundColor: "#3b82f6" },
              { label: "O‘ta olmagan", data: list.map(r => r.extra_failed), backgroundColor: "#f43f5e" }
            ]
          },
          options: { responsive: true, maintainAspectRatio: false, scales: { x: { ticks: { maxRotation: 60, minRotation: 35, font: { size: 10 } } }, y: { beginAtZero: true } } }
        });
      }
      destroyAttChart("extraRate");
      const c2 = document.getElementById("attChartExtraRate");
      if (c2) {
        const byRate = [...ATT_RAW_DATA].sort((a, b) => b.fail_rate - a.fail_rate);
        attCharts.extraRate = new Chart(c2, {
          type: "bar",
          data: {
            labels: byRate.map(r => r.school),
            datasets: [{ label: "O‘ta olmaganlik %", data: byRate.map(r => r.fail_rate), backgroundColor: byRate.map(r => r.fail_rate >= 60 ? "#e11d48" : r.fail_rate >= 45 ? "#f59e0b" : "#10b981"), borderRadius: 4 }]
          },
          options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { x: { ticks: { maxRotation: 60, minRotation: 35, font: { size: 10 } } }, y: { beginAtZero: true, max: 100 } } }
        });
      }
    }

    function sortAttTable(col) {
      if (attSortCol === col) attSortAsc = !attSortAsc;
      else { attSortCol = col; attSortAsc = col === "no" || col === "school"; }
      renderAttTable();
    }

    function renderAttTable() {
      const q = ((document.getElementById("attTableSearch") || {}).value || "").trim().toLowerCase();
      let list = ATT_RAW_DATA.filter(r => !q || r.school.toLowerCase().includes(q) || String(r.no).includes(q));
      list.sort((a, b) => {
        const va = a[attSortCol], vb = b[attSortCol];
        if (typeof va === "string") return attSortAsc ? va.localeCompare(vb) : vb.localeCompare(va);
        return attSortAsc ? va - vb : vb - va;
      });
      const tbody = document.getElementById("attTableBody");
      const tfoot = document.getElementById("attTableFoot");
      if (!tbody || !tfoot) return;
      tbody.innerHTML = list.map(r => `
        <tr class="hover:bg-slate-50 ${r.no === 28 ? 'bg-amber-50/60 font-semibold' : ''}">
          <td class="px-3 py-2">${r.no === 28 ? '28–33' : r.no}</td>
          <td class="px-3 py-2 font-medium whitespace-nowrap">${r.school}</td>
          <td class="px-3 py-2 text-right font-semibold">${r.total}</td>
          <td class="px-3 py-2 text-right">${r.mandatory}</td>
          <td class="px-3 py-2 text-right">${r.extraordinary}</td>
          <td class="px-3 py-2 text-right text-rose-600 font-semibold">${r.extra_failed}</td>
          <td class="px-3 py-2 text-right">${r.fail_rate.toFixed(1)}%</td>
          <td class="px-3 py-2 text-right text-emerald-700">${r.oliy}</td>
          <td class="px-3 py-2 text-right text-sky-700">${r.birinchi}</td>
          <td class="px-3 py-2 text-right text-amber-700">${r.ikkinchi}</td>
          <td class="px-3 py-2 text-right">${r.mutaxassis}</td>
          <td class="px-3 py-2 text-right">${r.unfit}</td>
          <td class="px-3 py-2 text-right">${r.unfit_no_higher}</td>
          <td class="px-3 py-2 text-right">${r.excused_absent}</td>
        </tr>
      `).join("");

      const sum = k => list.reduce((s, r) => s + r[k], 0);
      const totExtra = sum("extraordinary"), totFail = sum("extra_failed");
      const rate = totExtra > 0 ? (totFail * 100 / totExtra).toFixed(1) : "0.0";
      tfoot.innerHTML = `
        <tr>
          <td class="px-3 py-2.5" colspan="2">JAMI</td>
          <td class="px-3 py-2.5 text-right">${sum("total")}</td>
          <td class="px-3 py-2.5 text-right">${sum("mandatory")}</td>
          <td class="px-3 py-2.5 text-right">${totExtra}</td>
          <td class="px-3 py-2.5 text-right text-rose-700">${totFail}</td>
          <td class="px-3 py-2.5 text-right">${rate}%</td>
          <td class="px-3 py-2.5 text-right text-emerald-800">${sum("oliy")}</td>
          <td class="px-3 py-2.5 text-right text-sky-800">${sum("birinchi")}</td>
          <td class="px-3 py-2.5 text-right text-amber-800">${sum("ikkinchi")}</td>
          <td class="px-3 py-2.5 text-right">${sum("mutaxassis")}</td>
          <td class="px-3 py-2.5 text-right">${sum("unfit")}</td>
          <td class="px-3 py-2.5 text-right">${sum("unfit_no_higher")}</td>
          <td class="px-3 py-2.5 text-right">${sum("excused_absent")}</td>
        </tr>`;
    }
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

    buttons: list[list[InlineKeyboardButton]] = [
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


def role_select_keyboard(lang: str = "uz") -> InlineKeyboardMarkup:
    t = I18N_BOT.get(lang, I18N_BOT["uz"])
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=t["role_student"], callback_data="reg_role_O'quvchi")],
            [InlineKeyboardButton(text=t["role_teacher"], callback_data="reg_role_O'qituvchi")],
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
    await message.answer(tr_bot(user_id, "ask_role"), reply_markup=role_select_keyboard(lang), parse_mode="HTML")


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
