import html
import json
import logging
import os
import sys
import threading
import time
from typing import Optional

import config
import poll_generator
import storage
from keep_alive import start_keep_alive

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("AutoPollBot")

_POST_LOCK = threading.Lock()


def run_offline_check() -> int:
    """Validate all JSON poll banks in data/ without requiring BOT_TOKEN."""
    files = [f for f in poll_generator.list_data_files() if f.lower().endswith(".json")]
    print("=== AutoPollBot Offline Self-Check ===")
    print(f"DATA_DIR: {config.DATA_DIR}")
    print(f"JSON files found: {len(files)}")

    all_valid = []
    seen = set()
    dups = 0
    invalid = 0
    for fname in files:
        fpath = os.path.join(config.DATA_DIR, fname)
        with open(fpath, "r", encoding="utf-8") as f:
            raw = json.load(f)
        items = raw if isinstance(raw, list) else raw.get("polls", [])
        file_ok = 0
        for item in items:
            p = poll_generator.sanitize_poll(item, source_label=fname)
            if not p:
                invalid += 1
                continue
            key = poll_generator._norm_q(p["question"])
            if key in seen:
                dups += 1
                continue
            seen.add(key)
            all_valid.append(p)
            file_ok += 1
        print(f"  • {fname}: {file_ok}/{len(items)} valid unique")

    mixed = poll_generator.mix_polls(all_valid)
    ku, ar = poll_generator.count_languages(mixed)
    total = len(mixed)
    print(f"\nTotal valid unique polls: {total} | Invalid: {invalid} | Duplicates skipped: {dups}")
    if total > 0:
        print(f"Languages: {ku} Kurdish ({ku * 100 / total:.1f}%) / {ar} Arabic ({ar * 100 / total:.1f}%)")
    print(f"Subjects/sources: {len(poll_generator.get_source_breakdown(mixed))}")
    return 0 if (total > 0 and invalid == 0) else 1


if "--check" in sys.argv:
    raise SystemExit(run_offline_check())

if not config.BOT_TOKEN:
    raise SystemExit(
        "❌ تکایە BOT_TOKEN لە فایلی .env یان Environment Variables دابنێ!\n"
        "بۆ تاقیکردنەوەی پرسیارەکان بێ تۆکن بنووسە: python bot.py --check"
    )

import telebot
from telebot import types

bot = telebot.TeleBot(config.BOT_TOKEN, parse_mode="HTML")


def is_admin(user_id: Optional[int]) -> bool:
    if not user_id:
        return False
    admin_id = storage.get_admin_id()
    if admin_id == 0:
        return storage.claim_admin_if_unset(user_id)
    return int(user_id) == int(admin_id)


def send_poll_to_chat(chat_id: str | int, poll: dict, poll_type: str = "quiz") -> None:
    """Send a Telegram poll safely (plain-text explanation avoids HTML entity errors)."""
    kwargs = {
        "chat_id": chat_id,
        "question": poll["question"],
        "options": poll["options"],
        "is_anonymous": True,  # پێویستە True بێت بۆ پۆستکردن لە چەناڵ
        "type": poll_type,
    }
    if poll_type == "quiz":
        kwargs["correct_option_id"] = int(poll.get("correct_option_id", 0))
        expl = str(poll.get("explanation") or "").strip()
        if expl:
            kwargs["explanation"] = expl
            kwargs["explanation_parse_mode"] = None

    bot.send_poll(**kwargs)


def ensure_polls_ready() -> str:
    state = storage.load_state()
    if len(state.get("pending_polls", [])) < 1:
        try:
            _, msg = poll_generator.generate_next_batch()
            return msg
        except Exception as exc:
            logger.exception("Error loading polls")
            return f"⚠️ هەڵە لە بارکردنی پۆڵەکان: {html.escape(str(exc))}"
    return ""


def post_one_poll_to_channel() -> str:
    with _POST_LOCK:
        channel_id = storage.get_channel_id()
        if not channel_id:
            return (
                "⚠️ هێشتا هیچ چەناڵێک دانەنراوە!\n"
                "بۆتەکە بکە بە Admin لە چەناڵەکەت، پاشان فەرمانی:\n"
                "<code>/setchannel @YourChannel</code>\n"
                "بنێرە (یان پۆستێکی چەناڵەکەت Forward بکە بۆ ئەم چاتە)."
            )

        gen_msg = ensure_polls_ready()
        poll = storage.pop_next_poll()
        if not poll:
            return gen_msg or "ℹ️ هیچ پۆڵێک لە ڕیزدا نییە."

        state = storage.load_state()
        poll_type = state.get("poll_type", config.POLL_TYPE)
        safe_channel = html.escape(channel_id)
        try:
            send_poll_to_chat(channel_id, poll, poll_type=poll_type)
            logger.info("Posted poll to %s: %s", channel_id, poll["question"][:60])
            remaining = len(storage.load_state().get("pending_polls", []))
            return (
                f"✅ پۆڵێک بە سەرکەوتوویی لە چەناڵ (<code>{safe_channel}</code>) پۆست کرا.\n"
                f"• ماوە لە ڕیزدا: <b>{remaining}</b>"
            )
        except Exception as exc:
            storage.requeue_front(poll)
            logger.exception("Failed posting poll to channel")
            return (
                f"❌ نەتوانرا پۆڵەکە بنێردرێت بۆ <code>{safe_channel}</code>.\n"
                f"دڵنیابە بۆتەکەت کردووە بە <b>Admin</b> لە چەناڵ بە دەسەڵاتی <b>Post Messages</b>.\n"
                f"<i>وردەکاری: {html.escape(str(exc))}</i>"
            )


def scheduler_loop() -> None:
    logger.info("Auto-posting scheduler started.")
    while True:
        try:
            state = storage.load_state()
            channel_id = storage.get_channel_id()
            if state.get("auto_post_enabled", True) and channel_id:
                interval_sec = max(60, int(state.get("interval_minutes", config.POST_INTERVAL_MINUTES)) * 60)
                last_ts = float(state.get("last_post_ts", 0.0))
                if time.time() - last_ts >= interval_sec:
                    res = post_one_poll_to_channel()
                    logger.info("Scheduler tick: %s", res)
                    if res.startswith(("⚠️", "❌", "ℹ️")):
                        storage.update_setting("last_post_ts", time.time())
        except Exception:
            logger.exception("Scheduler loop error")
        time.sleep(15)


def main_menu_markup() -> types.InlineKeyboardMarkup:
    state = storage.load_state()
    enabled = state.get("auto_post_enabled", True)
    toggle_label = "⏸️ وەستاندنی خۆکار" if enabled else "▶️ دەستپێکردنەوەی خۆکار"

    kb = types.InlineKeyboardMarkup()
    kb.row(
        types.InlineKeyboardButton("👀 تاقیکردنەوەی پۆڵێک لێرە", callback_data="preview_one"),
        types.InlineKeyboardButton("📤 پۆستکردن ئێستا", callback_data="post_now"),
    )
    kb.row(
        types.InlineKeyboardButton("🎲 تێکەڵکردنەوە", callback_data="reshuffle"),
        types.InlineKeyboardButton("📚 لیستی بابەتەکان", callback_data="sources"),
    )
    kb.row(
        types.InlineKeyboardButton("📊 نوێکردنەوەی دۆخ", callback_data="status"),
        types.InlineKeyboardButton("📢 بەستنەوەی چەناڵ", callback_data="how_channel"),
    )
    kb.row(
        types.InlineKeyboardButton(toggle_label, callback_data="toggle_auto"),
    )
    kb.row(
        types.InlineKeyboardButton("⏱ ١ خولەک", callback_data="set_int_1"),
        types.InlineKeyboardButton("⏱ ١٥ خولەک", callback_data="set_int_15"),
        types.InlineKeyboardButton("⏱ ٣٠ خولەک", callback_data="set_int_30"),
    )
    kb.row(
        types.InlineKeyboardButton("⏱ ١ کاتژمێر", callback_data="set_int_60"),
        types.InlineKeyboardButton("⏱ ٢ کاتژمێر", callback_data="set_int_120"),
        types.InlineKeyboardButton("⏱ ٤ کاتژمێر", callback_data="set_int_240"),
    )
    return kb


def build_status_text() -> str:
    state = storage.load_state()
    files = poll_generator.list_data_files()
    channel_id = storage.get_channel_id()
    status_emoji = "🟢 چالاکە" if state.get("auto_post_enabled", True) else "🔴 وەستاوە"
    channel_display = (
        f"<code>{html.escape(channel_id)}</code>"
        if channel_id
        else "<i>دانەنراوە (بە /setchannel دایبنێ)</i>"
    )

    pending = state.get("pending_polls", [])
    pending_count = len(pending)
    ku_count, ar_count = poll_generator.count_languages(pending)
    if pending_count > 0:
        ku_pct = round(ku_count * 100 / pending_count)
        ar_pct = 100 - ku_pct
        lang_line = (
            f"• دابەشبوونی زمان لە ڕیزدا: <b>{ku_count}</b> کوردی (%{ku_pct}) / "
            f"<b>{ar_count}</b> عەرەبی (%{ar_pct})"
        )
    else:
        lang_line = "• دابەشبوونی زمان لە ڕیزدا: <i>بەتاڵە</i>"

    total_posted = int(state.get("total_posted", 0))
    cycle_count = int(state.get("cycle_count", 1))
    interval = int(state.get("interval_minutes", config.POST_INTERVAL_MINUTES))
    subject_count = len(poll_generator.get_source_breakdown(pending))

    max_show = 12
    shown_files = files[:max_show]
    files_lines = [f"  • <code>{html.escape(f)}</code>" for f in shown_files]
    if len(files) > max_show:
        files_lines.append(f"  • <i>... و {len(files) - max_show} فایلی تر</i>")
    files_str = "\n".join(files_lines) if files_lines else "  • (هیچ فایلێک نییە)"

    return (
        f"<b>📊 پانێڵی بۆتی پۆڵی خۆکار (بەشی یاسا — v2)</b>\n\n"
        f"• دۆخی پۆستی خۆکار: <b>{status_emoji}</b>\n"
        f"• چەناڵ: {channel_display}\n"
        f"• کاتی نێوان پۆڵەکان: هەر <b>{interval}</b> خولەک جارێک\n"
        f"• پرسیاری ئامادە لە ڕیزدا: <b>{pending_count}</b> ({subject_count} بابەت)\n"
        f"{lang_line}\n"
        f"• خولی ئێستا: <b>{cycle_count}</b> | کۆی پۆستکراوەکان: <b>{total_posted}</b>\n\n"
        f"<b>📁 فایلەکانی ناو data/ ({len(files)}):</b>\n{files_str}\n\n"
        f"<i>فەرمانەکان: /status · /post · /preview · /setchannel · /setinterval · /sources · /reshuffle · /reset</i>"
    )


def build_sources_text() -> str:
    state = storage.load_state()
    pending = state.get("pending_polls", [])
    breakdown = poll_generator.get_source_breakdown(pending)
    if not breakdown:
        return "ℹ️ هیچ پرسیارێک لە ڕیزدا نییە."
    lines = [f"<b>📚 بابەتەکانی ناو ڕیز ({len(breakdown)} بابەت / {len(pending)} پرسیار):</b>\n"]
    for src, cnt in breakdown:
        lines.append(f"• {html.escape(src)}: <b>{cnt}</b>")
    text = "\n".join(lines)
    if len(text) > 3900:
        text = text[:3890].rstrip() + "\n..."
    return text


@bot.message_handler(commands=["start", "menu", "help"])
def handle_start(message: types.Message):
    if not is_admin(message.from_user.id):
        bot.reply_to(message, "⛔ ببوورە، تەنها ئەدمینی بۆتەکە دەتوانێت ئەم پانێڵە بەکاربهێنێت.")
        return
    ensure_polls_ready()
    bot.send_message(
        message.chat.id,
        build_status_text(),
        reply_markup=main_menu_markup(),
    )


@bot.message_handler(commands=["status"])
def handle_status_cmd(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    ensure_polls_ready()
    bot.reply_to(message, build_status_text(), reply_markup=main_menu_markup())


@bot.message_handler(commands=["sources"])
def handle_sources_cmd(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    ensure_polls_ready()
    bot.reply_to(message, build_sources_text(), reply_markup=main_menu_markup())


@bot.message_handler(commands=["post", "next"])
def handle_post_cmd(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    msg = post_one_poll_to_channel()
    bot.reply_to(message, msg, reply_markup=main_menu_markup())


@bot.message_handler(commands=["preview"])
def handle_preview_cmd(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    ensure_polls_ready()
    poll = storage.next_preview_poll()
    if not poll:
        bot.reply_to(message, "ℹ️ هیچ پۆڵێکی ئامادە نییە.")
        return
    state = storage.load_state()
    send_poll_to_chat(message.chat.id, poll, poll_type=state.get("poll_type", config.POLL_TYPE))


@bot.message_handler(commands=["setchannel"])
def handle_setchannel(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        bot.reply_to(
            message,
            "بۆ دانانی چەناڵ بەم شێوەیە بنووسە:\n"
            "<code>/setchannel @YourChannelUsername</code>\n"
            "یان بۆ چەناڵی تایبەت: <code>/setchannel -1001234567890</code>\n"
            "یان پۆستێکی چەناڵەکەت Forward بکە بۆ ئەم چاتە.",
        )
        return

    ch = parts[1].strip()
    if not ch.startswith("@") and not ch.startswith("-100") and not ch.lstrip("-").isdigit():
        ch = "@" + ch
    storage.update_setting("channel_id", ch)
    bot.reply_to(
        message,
        f"✅ چەناڵەکە دانرا بە: <code>{html.escape(ch)}</code>\n"
        f"ئێستا دەتوانیت <b>📤 پۆستکردن ئێستا</b> دابگریت بۆ تاقیکردنەوە!",
        reply_markup=main_menu_markup(),
    )


@bot.message_handler(commands=["setinterval"])
def handle_setinterval(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip().isdigit():
        bot.reply_to(
            message,
            "بۆ گۆڕینی کات بە خولەک بەم شێوەیە بنووسە:\n<code>/setinterval 45</code> (نێوان ١ بۆ ١٠٠٨٠ خولەک)",
        )
        return
    minutes = int(parts[1].strip())
    if not (1 <= minutes <= 10080):
        bot.reply_to(message, "⚠️ تکایە ژمارەیەک لە نێوان ١ بۆ ١٠٠٨٠ خولەک بنووسە.")
        return
    storage.update_setting("interval_minutes", minutes)
    bot.reply_to(
        message,
        f"✅ کاتی نێوان پۆڵەکان کرا بە هەر <b>{minutes}</b> خولەک جارێک.",
        reply_markup=main_menu_markup(),
    )


@bot.message_handler(commands=["reshuffle", "shuffle"])
def handle_reshuffle_cmd(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    _, msg = poll_generator.reshuffle_pending_polls()
    bot.reply_to(message, msg, reply_markup=main_menu_markup())


@bot.message_handler(commands=["reset"])
def handle_reset(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    with _POST_LOCK:
        storage.reset_progress(increment_cycle=False)
        _, msg = poll_generator.load_all_json_banks()
    bot.reply_to(
        message,
        f"🔄 ڕیز سفر کرایەوە و هەموو پرسیارەکان سەرلەنوێ تێکەڵ کران.\n{html.escape(msg)}",
        reply_markup=main_menu_markup(),
    )


@bot.message_handler(
    func=lambda m: (
        getattr(m, "forward_from_chat", None) is not None
        or getattr(getattr(m, "forward_origin", None), "chat", None) is not None
    ),
    content_types=["text", "photo", "video", "document", "audio", "voice", "poll"],
)
def handle_forwarded_channel_post(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    fwd_chat = getattr(message, "forward_from_chat", None)
    if fwd_chat is None:
        origin = getattr(message, "forward_origin", None)
        fwd_chat = getattr(origin, "chat", None)

    if fwd_chat and getattr(fwd_chat, "type", "") == "channel":
        ch_id = f"@{fwd_chat.username}" if getattr(fwd_chat, "username", None) else str(fwd_chat.id)
        storage.update_setting("channel_id", ch_id)
        bot.reply_to(
            message,
            f"✅ چەناڵی <b>{html.escape(fwd_chat.title or '')}</b> (<code>{html.escape(ch_id)}</code>) "
            f"بە خۆکاری ناسرایەوە و پاشەکەوت کرا!\n"
            f"دڵنیابە بۆتەکەت کردووە بە Admin لەو چەناڵەدا بە دەسەڵاتی <b>Post Messages</b>.",
            reply_markup=main_menu_markup(),
        )


@bot.message_handler(content_types=["document"])
def handle_document_upload(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    doc = message.document
    raw_name = os.path.basename(doc.file_name or "polls.json").replace("..", "").strip()
    if not raw_name or raw_name.startswith("."):
        raw_name = "uploaded_polls.json"
    ext = os.path.splitext(raw_name)[1].lower()
    if ext not in poll_generator.SUPPORTED_EXTS:
        bot.reply_to(message, "⚠️ تەنها فایلی <code>.json</code>، <code>.pdf</code> یان <code>.txt</code> قبووڵ دەکرێت.")
        return

    try:
        file_info = bot.get_file(doc.file_id)
        downloaded = bot.download_file(file_info.file_path)
        os.makedirs(config.DATA_DIR, exist_ok=True)
        save_path = os.path.join(config.DATA_DIR, raw_name)
        with open(save_path, "wb") as f:
            f.write(downloaded)
        with _POST_LOCK:
            if ext == ".json":
                _, msg = poll_generator.load_all_json_banks(force_files={raw_name})
            else:
                _, msg = poll_generator.generate_next_batch()
        bot.reply_to(
            message,
            f"✅ فایلی <code>{html.escape(raw_name)}</code> پاشەکەوت کرا!\n{html.escape(msg)}",
            reply_markup=main_menu_markup(),
        )
    except Exception as exc:
        bot.reply_to(message, f"❌ هەڵە لە پاشەکەوتکردنی فایل: {html.escape(str(exc))}")


@bot.callback_query_handler(func=lambda c: True)
def handle_callbacks(call: types.CallbackQuery):
    if not is_admin(call.from_user.id):
        bot.answer_callback_query(call.id, "⛔ دەسەڵاتت نییە", show_alert=True)
        return

    data = call.data or ""

    if data == "status":
        ensure_polls_ready()
        bot.answer_callback_query(call.id, "نوێکرایەوە ✅")
        try:
            bot.edit_message_text(
                build_status_text(),
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                reply_markup=main_menu_markup(),
            )
        except Exception:
            pass

    elif data == "sources":
        ensure_polls_ready()
        bot.answer_callback_query(call.id)
        bot.send_message(call.message.chat.id, build_sources_text(), reply_markup=main_menu_markup())

    elif data == "reshuffle":
        _, msg = poll_generator.reshuffle_pending_polls()
        bot.answer_callback_query(call.id, "تێکەڵ کرایەوە 🎲")
        bot.send_message(call.message.chat.id, msg, reply_markup=main_menu_markup())

    elif data == "how_channel":
        bot.answer_callback_query(call.id)
        bot.send_message(
            call.message.chat.id,
            "<b>📢 چۆنیەتی بەستنەوەی چەناڵ بە بۆتەکەوە (بە ٢ هەنگاو):</b>\n\n"
            "١. بڕۆ ناو چەناڵەکەت ← <b>Administrators</b> ← <b>Add Admin</b> و ئەم بۆتە زیاد بکە "
            "(دەسەڵاتی <b>Post Messages</b>ی بدەرێ).\n"
            "٢. ئەم فەرمانە بنێرە: <code>/setchannel @ChannelName</code>\n"
            "   (یان بۆ چەناڵی تایبەت: پۆستێکی ناو چەناڵەکەت <b>Forward</b> بکە بۆ ئەم چاتە!)",
        )

    elif data == "post_now":
        bot.answer_callback_query(call.id, "خەریکی پۆستکردنە...")
        msg = post_one_poll_to_channel()
        bot.send_message(call.message.chat.id, msg, reply_markup=main_menu_markup())

    elif data == "preview_one":
        bot.answer_callback_query(call.id, "ناردنی نموونەی پۆڵ...")
        ensure_polls_ready()
        poll = storage.next_preview_poll()
        if not poll:
            bot.send_message(call.message.chat.id, "ℹ️ هیچ پۆڵێکی ئامادە نییە.")
            return
        state = storage.load_state()
        send_poll_to_chat(call.message.chat.id, poll, poll_type=state.get("poll_type", config.POLL_TYPE))

    elif data == "toggle_auto":
        state = storage.load_state()
        new_val = not state.get("auto_post_enabled", True)
        storage.update_setting("auto_post_enabled", new_val)
        bot.answer_callback_query(call.id, "چالاک کرا ✅" if new_val else "وەستێنرا ⏸️")
        try:
            bot.edit_message_text(
                build_status_text(),
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                reply_markup=main_menu_markup(),
            )
        except Exception:
            pass

    elif data.startswith("set_int_"):
        raw_min = data.replace("set_int_", "")
        if not raw_min.isdigit():
            bot.answer_callback_query(call.id, "هەڵە!", show_alert=True)
            return
        minutes = max(1, min(10080, int(raw_min)))
        storage.update_setting("interval_minutes", minutes)
        bot.answer_callback_query(call.id, f"کات کرا بە هەر {minutes} خولەک جارێک ✅")
        try:
            bot.edit_message_text(
                build_status_text(),
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                reply_markup=main_menu_markup(),
            )
        except Exception:
            pass


if __name__ == "__main__":
    _, load_msg = poll_generator.load_all_json_banks()
    logger.info("Startup poll load: %s", load_msg)

    try:
        bot.remove_webhook()
    except Exception as exc:
        logger.warning("Could not remove webhook (continuing): %s", exc)

    start_keep_alive()
    sched_thread = threading.Thread(target=scheduler_loop, daemon=True, name="AutoPostScheduler")
    sched_thread.start()
    logger.info("AutoPollBot v2 is running! Open Telegram and send /start.")

    while True:
        try:
            bot.infinity_polling(timeout=30, long_polling_timeout=25, skip_pending=True)
        except KeyboardInterrupt:
            logger.info("Stopping AutoPollBot...")
            break
        except Exception:
            logger.exception("Polling crashed; restarting in 5 seconds...")
            time.sleep(5)
