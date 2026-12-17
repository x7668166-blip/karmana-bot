import asyncio
import html
import json
import logging
import os
from datetime import datetime
from pathlib import Path
from aiohttp import web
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
ADMIN_PIN = os.environ.get("ADMIN_PIN", "kA6fuKNEzP").strip()
ADMIN_IDS_RAW = os.environ.get("ADMIN_IDS", "").strip()
ADMIN_IDS: set[int] = {
    int(x.strip()) for x in ADMIN_IDS_RAW.split(",") if x.strip().isdigit()
}

DATA_FILE = Path(os.environ.get("DATA_FILE", "karmana_data_store.json"))

# Ma'lumotlarni xotirada va JSON faylda saqlash
registered_users: dict[int, dict] = {}
test_results: list[dict] = []
used_question_signatures: set[str] = set()
authenticated_admins: set[int] = set(ADMIN_IDS)
bot_instance: Bot | None = None


def load_data_store() -> None:
    global registered_users, test_results, used_question_signatures
    if not DATA_FILE.exists():
        return
    try:
        raw = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        users_raw = raw.get("registered_users", {})
        registered_users = {int(k): v for k, v in users_raw.items() if str(k).isdigit()}
        results_raw = raw.get("test_results", [])
        if isinstance(results_raw, list):
            test_results = results_raw
        used_raw = raw.get("used_question_signatures", [])
        if isinstance(used_raw, list):
            used_question_signatures = {str(x) for x in used_raw if x}
        logging.info(
            "Ma'lumotlar bazasi yuklandi: %d foydalanuvchi, %d test natijasi, %d band savol imzosi.",
            len(registered_users),
            len(test_results),
            len(used_question_signatures),
        )
    except Exception as exc:
        logging.warning("Ma'lumotlar bazasini o'qishda xatolik: %s", exc)


def save_data_store() -> None:
    try:
        # Eng so'nggi 25000 tagacha band savol imzosini saqlaymiz
        used_list = list(used_question_signatures)[-25000:]
        payload = {
            "registered_users": {str(k): v for k, v in registered_users.items()},
            "test_results": test_results[:2000],
            "used_question_signatures": used_list,
        }
        DATA_FILE.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception as exc:
        logging.warning("Ma'lumotlar bazasini saqlashda xatolik: %s", exc)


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
  </style>
</head>
<body class="bg-slate-50 text-slate-800 min-h-screen flex flex-col pb-24">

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

          <div class="space-y-1.5">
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
          <div class="space-y-1.5">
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
                <option value="O'IBDO' / MMIBDO'">O'IBDO' / MMIBDO'</option>
              </select>
            </div>
            <div class="space-y-1.5">
              <label for="wfExpInput" class="block text-xs font-extrabold text-slate-700">Pedagogik / rahbarlik staj (yil)</label>
              <input id="wfExpInput" type="number" min="0" max="50" value="9" oninput="onWfProfileFieldChange()" class="w-full p-3 rounded-2xl border border-slate-300 bg-white text-sm font-semibold" />
            </div>
          </div>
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

          <div class="flex items-center gap-3">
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
    const ADMIN_PIN = "kA6fuKNEzP";
    const STORAGE_KEYS = {
      STATE: "karmana_platform_state_v9",
      RESULTS: "karmana_platform_results_v9",
      SEEN_SIGS: "karmana_bba_hard_used_v4"
    };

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
      return isReducedPointSubject(subject) ? 1 : 2;
    }

    function getTeacherMaxScore(subject) {
      return getTeacherPointsPerQuestion(subject) * 40;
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
          if (role === "Maktab rahbari" && !state.category.includes("direktor") && !state.category.includes("IBDO")) {
            state.category = "Maktab direktori";
          } else if (role === "O'qituvchi" && (state.category.includes("direktor") || state.category.includes("IBDO"))) {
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
        const res = await fetch("/api/questions/used");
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
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ signatures: batch })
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
        svg: null,
        options,
        correctIndex,
        explanation: built.exp
      };
    }


    function createTeacherQuestion(subject, qIdx) {
      const pts = getTeacherPointsPerQuestion(subject);
      const isSecondStageTheme = qIdx >= 26 || qIdx % 4 === 3;
      const stageBlock = isSecondStageTheme ? "2-bosqich" : "1-bosqich";
      const diffLabel = qIdx < 12 ? "O'rta" : "Murakkab";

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
        text: `${built.text} (${state.category} mezoniga ko'ra tahlil qiling.)`,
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
        const diff = isStaffMode ? (i < 14 ? "O'rta" : "Murakkab") : studentTiers[i];
        const qPts = isStaffMode
          ? ptsPerQ
          : diff === "Oddiy"
          ? 0.9
          : diff === "O'rta"
          ? 1.5
          : 2.6;
        const stageBlock = isStaffMode && (i >= 26 || i % 4 === 3) ? "2-bosqich" : "1-bosqich";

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
          `O'qituvchi · Attestatsiya (40 savol · ${getTeacherMaxScore(state.subject)} ball)`;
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
        .map((q, idx) => {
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
      fetch("/api/results", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(rec)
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
      if (pin !== ADMIN_PIN) {
        showToast("PIN kod noto'g'ri!");
        return;
      }

      const list = getStoredResults();
      let botUsersCount = 0;
      let serverResultsCount = list.length;
      let leaderCount = list.filter(r => r.role === "Maktab rahbari").length;

      try {
        const res = await fetch(`/api/admin/stats?pin=${encodeURIComponent(pin)}`);
        if (res.ok) {
          const data = await res.json();
          botUsersCount = data.bot_users_count || 0;
          serverResultsCount = data.results_count || 0;
          leaderCount = data.leader_results_count || 0;
        }
      } catch (err) {}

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

    function downloadResultsFile(ext) {
      const pin = document.getElementById("adminPinField").value.trim() || ADMIN_PIN;
      if (ext === "xls") {
        window.location.href = `/api/admin/export?pin=${encodeURIComponent(pin)}&type=xls`;
        showToast(".XLS tahlil hisoboti serverdan yuklab olinmoqda...");
        return;
      }

      window.location.href = `/api/admin/export?pin=${encodeURIComponent(pin)}&type=csv`;
      showToast(".CSV fayl serverdan yuklab olinmoqda...");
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
    });
  </script>
</body>
</html>
"""


router = Router()


def is_admin_user(user_id: int) -> bool:
    return user_id in authenticated_admins or user_id in ADMIN_IDS


def main_menu_keyboard() -> InlineKeyboardMarkup:
    buttons = [
        [
            InlineKeyboardButton(
                text="🌐 Platformani ochish (Web App)",
                web_app=WebAppInfo(url=APP_URL),
            )
        ],
        [
            InlineKeyboardButton(
                text="📊 Maktablar reytingi (1-chorak)",
                callback_data="info_ranking",
            ),
            InlineKeyboardButton(
                text="🎓 Abituriyent kartasi",
                callback_data="info_abitur",
            ),
        ],
        [
            InlineKeyboardButton(
                text="🌍 Xorijiy til tanlovi",
                callback_data="info_xorijiy",
            ),
            InlineKeyboardButton(
                text="ℹ️ Yordam",
                callback_data="info_help",
            ),
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def admin_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📥 Excel hisobotni yuklab olish (.xls)",
                    callback_data="admin_export_xls",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🤖 Rahbarlar AI tahlili",
                    callback_data="admin_leaders_ai",
                )
            ],
            [
                InlineKeyboardButton(
                    text="📊 Umumiy statistika",
                    callback_data="admin_stats",
                )
            ],
        ]
    )


def role_select_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="👨‍🎓 O'quvchi", callback_data="reg_role_O'quvchi")],
            [InlineKeyboardButton(text="👩‍🏫 O'qituvchi", callback_data="reg_role_O'qituvchi")],
            [InlineKeyboardButton(text="🧑‍💼 Maktab rahbari", callback_data="reg_role_Maktab rahbari")],
        ]
    )


async def prompt_registration(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(RegState.full_name)
    await message.answer(
        "Assalomu alaykum! <b>Karmana Tumani Ta'lim Sifati Platformasi</b> botiga xush kelibsiz.\n\n"
        "Platformadan foydalanish uchun avval ro'yxatdan o'ting.\n"
        "1/3. <b>Familiya va ismingizni</b> kiriting:",
        parse_mode="HTML",
    )


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext) -> None:
    user_id = message.from_user.id
    if user_id in registered_users:
        await state.clear()
        u = registered_users[user_id]
        await message.answer(
            f"Xush kelibsiz, <b>{html.escape(u['full_name'])}</b>!\n"
            f"🏫 Maktab: <b>{u['school']}-maktab</b> | 👤 Rol: <b>{html.escape(u['role'])}</b>\n\n"
            "Quyidagi bo'limlardan birini tanlang:",
            reply_markup=main_menu_keyboard(),
            parse_mode="HTML",
        )
        return

    await prompt_registration(message, state)


@router.message(Command("admin"))
async def cmd_admin(message: Message) -> None:
    user_id = message.from_user.id
    parts = (message.text or "").strip().split(maxsplit=1)
    if len(parts) == 2 and parts[1].strip() == ADMIN_PIN:
        authenticated_admins.add(user_id)

    if not is_admin_user(user_id):
        await message.answer(
            "🔐 Admin paneliga kirish uchun PIN kod bilan yozing:\n"
            "<code>/admin PIN_KOD</code>",
            parse_mode="HTML",
        )
        return

    leader_count = sum(1 for r in test_results if r.get("role") == "Maktab rahbari")
    await message.answer(
        "🛠 <b>Admin boshqaruv paneli</b>\n\n"
        f"👥 Botdan ro'yxatdan o'tganlar: <b>{len(registered_users)}</b> nafar\n"
        f"📝 Jami test natijalari: <b>{len(test_results)}</b> ta\n"
        f"🧑‍💼 Maktab rahbarlari testlari (AI tahlil): <b>{leader_count}</b> ta\n\n"
        "Kerakli bo'limni tanlang:",
        reply_markup=admin_menu_keyboard(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "admin_stats")
async def cb_admin_stats(callback: CallbackQuery) -> None:
    if not is_admin_user(callback.from_user.id):
        await callback.answer("Ruxsat yo'q!", show_alert=True)
        return
    leader_count = sum(1 for r in test_results if r.get("role") == "Maktab rahbari")
    if callback.message:
        await callback.message.answer(
            "📊 <b>Platforma statistikasi</b>\n"
            f"• Botdan ro'yxatdan o'tganlar: <b>{len(registered_users)}</b> nafar\n"
            f"• Jami bajarilgan testlar: <b>{len(test_results)}</b> ta\n"
            f"• Maktab rahbarlari testlari: <b>{leader_count}</b> ta",
            parse_mode="HTML",
        )
    await callback.answer()


@router.callback_query(F.data == "admin_export_xls")
async def cb_admin_export_xls(callback: CallbackQuery) -> None:
    if not is_admin_user(callback.from_user.id):
        await callback.answer("Ruxsat yo'q!", show_alert=True)
        return
    xls_bytes = generate_admin_excel_html()
    filename = f"karmana_admin_hisobot_{datetime.now().strftime('%Y-%m-%d_%H-%M')}.xls"
    if callback.message:
        await callback.message.answer_document(
            document=BufferedInputFile(xls_bytes, filename=filename),
            caption=(
                "📥 <b>Excel hisobot tayyor!</b>\n"
                f"👥 Foydalanuvchilar: {len(registered_users)} | 📝 Test natijalari: {len(test_results)}"
            ),
            parse_mode="HTML",
        )
    await callback.answer("Excel fayl yuborildi!")


@router.callback_query(F.data == "admin_leaders_ai")
async def cb_admin_leaders_ai(callback: CallbackQuery) -> None:
    if not is_admin_user(callback.from_user.id):
        await callback.answer("Ruxsat yo'q!", show_alert=True)
        return
    leader_rows = [r for r in test_results if r.get("role") == "Maktab rahbari"]
    if not leader_rows:
        if callback.message:
            await callback.message.answer("Hozircha maktab rahbarlari tomonidan test topshirilmagan.")
        await callback.answer()
        return

    for idx, rec in enumerate(leader_rows[:5], start=1):
        if callback.message:
            await callback.message.answer(
                f"🤖 <b>Maktab rahbari #{idx} — AI tahlil</b>\n\n"
                + build_leader_ai_summary_text(rec),
                parse_mode="HTML",
            )
    if len(leader_rows) > 5 and callback.message:
        await callback.message.answer(
            f"Jami {len(leader_rows)} ta rahbar testi bor. To'liq ro'yxat Excel hisobotda mavjud."
        )
    await callback.answer()


@router.message(RegState.full_name)
async def reg_full_name(message: Message, state: FSMContext) -> None:
    name = (message.text or "").strip()
    if len(name) < 3:
        await message.answer("Iltimos, familiya va ismingizni to'liqroq kiriting (kamida 3 ta belgi):")
        return
    await state.update_data(full_name=name)
    await state.set_state(RegState.school)
    await message.answer(
        "2/3. <b>Maktabingiz raqamini</b> kiriting (1 dan 33 gacha son):",
        parse_mode="HTML",
    )


@router.message(RegState.school)
async def reg_school(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    if not text.isdigit() or not (1 <= int(text) <= 33):
        await message.answer("Iltimos, <b>1 dan 33 gacha</b> bo'lgan maktab raqamini kiriting:", parse_mode="HTML")
        return
    await state.update_data(school=int(text))
    await state.set_state(RegState.role)
    await message.answer(
        "3/3. <b>Rolingizni</b> tanlang:",
        reply_markup=role_select_keyboard(),
        parse_mode="HTML",
    )


@router.callback_query(RegState.role, F.data.startswith("reg_role_"))
async def reg_role(callback: CallbackQuery, state: FSMContext) -> None:
    role = callback.data.replace("reg_role_", "", 1)
    data = await state.get_data()
    if not data.get("full_name") or not data.get("school"):
        await callback.answer("Ma'lumotlar topilmadi, qaytadan boshlang.", show_alert=True)
        if callback.message:
            await prompt_registration(callback.message, state)
        return

    user_id = callback.from_user.id
    username = f"@{callback.from_user.username}" if callback.from_user.username else "—"
    registered_users[user_id] = {
        "full_name": data["full_name"],
        "school": data["school"],
        "role": role,
        "username": username,
        "registered_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    save_data_store()
    await state.clear()
    if callback.message:
        await callback.message.edit_text(
            f"✅ <b>Ro'yxatdan o'tish muvaffaqiyatli yakunlandi!</b>\n\n"
            f"👤 F.I.Sh: <b>{html.escape(data['full_name'])}</b>\n"
            f"🏫 Maktab: <b>{data['school']}-maktab</b>\n"
            f"📌 Rol: <b>{html.escape(role)}</b>\n\n"
            "Endi barcha bo'limlardan foydalanishingiz mumkin:",
            reply_markup=main_menu_keyboard(),
            parse_mode="HTML",
        )
    await callback.answer("Muvaffaqiyatli ro'yxatdan o'tdingiz!")


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(
        "<b>Buyruqlar:</b>\n"
        "/start — Asosiy menyu va veb-platforma\n"
        "/admin — Admin paneli (Excel hisobot va AI tahlil)\n"
        "/status — Servis holati\n"
        "/help — Yordam",
        parse_mode="HTML",
    )


@router.message(Command("status"))
async def cmd_status(message: Message) -> None:
    await message.answer(
        f"✅ Bot va veb-server ishlamoqda.\nManzil: <code>{APP_URL}</code>",
        parse_mode="HTML",
    )


@router.callback_query(F.data == "info_ranking")
async def cb_ranking(callback: CallbackQuery) -> None:
    if callback.message:
        await callback.message.answer(
            "📊 <b>Karmana tumani (1-chorak CHSB · 26 yangi baholash maktabi)</b>\n"
            "• Viloyat reytingida: <b>7-o'rin (76.1%)</b>\n"
            "• Yashil (≥80.0%): 10 ta maktab\n"
            "• Sariq (70.0–79.9%): 10 ta maktab\n"
            "• Qizil (&lt;70.0%): 6 ta maktab\n\n"
            f"Batafsil jadval: {APP_URL}",
            parse_mode="HTML",
        )
    await callback.answer()


@router.callback_query(F.data == "info_abitur")
async def cb_abitur(callback: CallbackQuery) -> None:
    if callback.message:
        await callback.message.answer(
            "🎓 <b>Abituriyent Kartasi (189.0 ball · 90 savol)</b>\n"
            "• 3 ta majburiy fan: 30 savol (33.0 ball)\n"
            "• 2 ta Tanlov fan: 60 savol (93.0 + 63.0 = 156.0 ball)\n\n"
            f"Sinovni boshlash: {APP_URL}",
            parse_mode="HTML",
        )
    await callback.answer()


@router.callback_query(F.data == "info_xorijiy")
async def cb_xorijiy(callback: CallbackQuery) -> None:
    if callback.message:
        await callback.message.answer(
            "🌍 <b>Xorijiy Til Tanlovi va Laboratoriya</b>\n"
            "• 1- va 2-jamoalar (5 a'zodan), 30 savollik ingliz tili testi (50.0 ball) "
            "va lug'at/grammatika laboratoriyasi.\n\n"
            f"Tanlovni ochish: {APP_URL}",
            parse_mode="HTML",
        )
    await callback.answer()


@router.callback_query(F.data == "info_help")
async def cb_help(callback: CallbackQuery) -> None:
    if callback.message:
        await callback.message.answer(
            f"Platforma manzili: {APP_URL}\n"
            "Savol yoki takliflar bo'lsa, /start buyrug'i orqali menyuni oching.",
        )
    await callback.answer()


async def handle_index(request: web.Request) -> web.Response:
    return web.Response(text=PLATFORM_HTML, content_type="text/html", charset="utf-8")


async def handle_health(request: web.Request) -> web.Response:
    return web.Response(text="OK", status=200)


async def handle_save_result(request: web.Request) -> web.Response:
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Invalid JSON"}, status=400)

    if not isinstance(data, dict):
        return web.json_response({"ok": False, "error": "Invalid payload"}, status=400)

    data["saved_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    test_results.insert(0, data)
    del test_results[2000:]
    save_data_store()

    if data.get("role") == "Maktab rahbari":
        asyncio.create_task(notify_admins_about_leader_result(data))

    return web.json_response({"ok": True})


async def handle_admin_stats(request: web.Request) -> web.Response:
    pin = request.query.get("pin", "").strip()
    if pin != ADMIN_PIN:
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
    pin = request.query.get("pin", "").strip()
    if pin != ADMIN_PIN:
        return web.Response(text="Unauthorized", status=403)

    export_type = request.query.get("type", "xls").lower()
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
                r.get("date", ""),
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
        body = ("\uFEFF" + "\n".join(lines)).encode("utf-8")
        return web.Response(
            body=body,
            content_type="text/csv",
            charset="utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="karmana_admin_hisobot_{date_tag}.csv"'
            },
        )

    xls_bytes = generate_admin_excel_html()
    return web.Response(
        body=xls_bytes,
        content_type="application/vnd.ms-excel",
        charset="utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="karmana_admin_hisobot_{date_tag}.xls"'
        },
    )


async def handle_get_used_questions(request: web.Request) -> web.Response:
    return web.json_response(
        {"ok": True, "signatures": list(used_question_signatures)[-25000:]}
    )


async def handle_reserve_questions(request: web.Request) -> web.Response:
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Invalid JSON"}, status=400)

    sigs = data.get("signatures", [])
    if not isinstance(sigs, list):
        return web.json_response({"ok": False, "error": "Invalid signatures"}, status=400)

    accepted = []
    rejected = []
    for s in sigs:
        key = str(s).strip()
        if not key:
            continue
        if key in used_question_signatures:
            rejected.append(key)
        else:
            used_question_signatures.add(key)
            accepted.append(key)

    if accepted:
        save_data_store()

    return web.json_response(
        {"ok": True, "accepted": accepted, "rejected": rejected, "total_used": len(used_question_signatures)}
    )


async def start_web_server() -> web.AppRunner:
    app = web.Application()
    app.router.add_get("/", handle_index)
    app.router.add_get("/index.html", handle_index)
    app.router.add_get("/health", handle_health)
    app.router.add_post("/api/results", handle_save_result)
    app.router.add_get("/api/questions/used", handle_get_used_questions)
    app.router.add_post("/api/questions/reserve", handle_reserve_questions)
    app.router.add_get("/api/admin/stats", handle_admin_stats)
    app.router.add_get("/api/admin/export", handle_admin_export)

    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", "10000"))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    logging.info("Veb-server %s-portda ishga tushdi.", port)
    return runner


async def main() -> None:
    global bot_instance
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
        logging.info("Telegram bot polling ishga tushmoqda...")
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        if bot is not None:
            await bot.session.close()
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
