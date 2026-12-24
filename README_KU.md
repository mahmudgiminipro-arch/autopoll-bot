# AutoPollBot v2 — بۆتی پۆڵی یاسایی (٢,٠٠٠ پرسیاری ئامادە)

ئەم پاکێجە **٢,٠٠٠ پرسیاری بێدووبارە** (**١,٨٠٠ کوردی = ٪٩٠ / ٢٠٠ عەرەبی = ٪١٠**) لە فۆڵدەری `data/`دا هەڵدەگرێت و بەبێ هیچ API Keyـی ژیریی دەستکرد (100% offline) کار دەکات.

## ١) کارپێکردن لەسەر کۆمپیوتەر (Windows / VS Code)
1. فایلی زیپەکە دەربهێنە (Extract) و فۆڵدەرەکە لە **VS Code** بکەرەوە.
2. فایلی `.env.example` کۆپی بکە و ناوی بگۆڕە بۆ `.env`، پاشان `BOT_TOKEN` (لە `@BotFather`)، و باشترە `ADMIN_ID` و `CHANNEL_ID` تێیدا دابنێیت.
3. لە Terminal بنووسە:
   ```bash
   pip install -r requirements.txt
   python bot.py --check
   python bot.py
   ```
   (یان لە ویندۆز دەتوانیت دوو کلیک لەسەر `start_bot.bat` بکەیت.)

## ٢) کارپێکردنی ٢٤ کاتژمێری (GitHub + Render)
1. لە **GitHub** پڕۆژەیەکی **Private** دروست بکە و **هەموو فایلەکان**ی ناو ئەم فۆڵدەرە بار بکە (فایلی `.env` بار **مەکە**).
2. لە **Render** کلیکی **New + → Web Service** بکە و پڕۆژەی GitHub هەڵبژێرە:
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `python bot.py`
   - **Health Check Path:** `/health`
3. لە بەشی **Environment Variables** ئەمانە زیاد بکە:
   - `BOT_TOKEN` = تۆکنەکەی `@BotFather`
   - `ADMIN_ID` = ئایدیی خۆت لە `@userinfobot`
   - `CHANNEL_ID` = `@YourChannel` (یان `-100...`)
   - `POST_INTERVAL_MINUTES` = `30` (یان هەر کاتێک دەتەوێت)
   - `POLL_TYPE` = `quiz`
   - `LOOP_WHEN_DONE` = `true`
4. دوای Deploy، لینکی وێب سێرڤیسەکە لەگەڵ `/health` (وەک `https://your-bot.onrender.com/health`) بخە ناو **UptimeRobot** (هەر ٥ خولەک جارێک) تا بۆتەکە نەخەوێت.

## ٣) بەستنەوە لە تیلیگرام
1. بۆتەکە لە چەناڵەکەت بکە بە **Admin** بە دەسەڵاتی **Post Messages**.
2. لە چاتی تایبەتی بۆتەکە بنووسە `/start`.
3. ئەگەر `CHANNEL_ID`ت دانەنابوو، بنووسە `/setchannel @YourChannel` یان پۆستێکی چەناڵەکە **Forward** بکە بۆ بۆتەکە.
4. دوگمەی **تاقیکردنەوەی پۆڵێک لێرە** یان **پۆستکردن ئێستا** تاقی بکەرەوە.

## فەرمانەکانی بۆتەکە
- `/start` یان `/menu` — پانێڵی کۆنترۆڵ
- `/status` — دۆخی ڕیز و زمان و خول
- `/post` (یان `/next`) — ناردنی پۆڵێک ڕاستەوخۆ بۆ چەناڵ
- `/preview` — تاقیکردنەوەی پۆڵێک لە چاتی خۆت
- `/sources` — ژمارەی پرسیارەکانی هەر بابەتێک
- `/setchannel @Name` — بەستنەوەی چەناڵ
- `/setinterval 45` — دیاریکردنی کات بە خولەک (١–١٠٠٨٠)
- `/reshuffle` — تێکەڵکردنەوەی پرسیارەکان
- `/reset` — سفرکردنەوەی ڕیز و بارکردنەوەی سەرلەنوێی هەموو فایلەکانی `data/`
