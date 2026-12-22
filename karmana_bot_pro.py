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
from cert_pdf import generate_certificate_pdf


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
from leader_test import (
    LEADER_TEST_50_BANK,
    allocate_unique_leader_50_questions as _alloc_unique_lt,
)


def allocate_unique_leader_50_questions(user_id: int) -> list[dict]:
    return _alloc_unique_lt(user_id, _get_db_conn)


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
