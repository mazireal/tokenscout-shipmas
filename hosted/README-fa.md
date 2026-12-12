# راه‌اندازی TokenScout روی Agentverse (نسخه‌ی میزبانی‌شده)

این نسخه روی سرورهای خود Agentverse اجرا می‌شود؛ نه کامپیوتر تو لازم است
روشن بماند، نه تونل. کل کار حدود ۱۰ دقیقه است و با گوشی هم می‌شود، ولی
چسباندن کد با کامپیوتر راحت‌تر است.

## قدم‌ها

1. وارد [agentverse.ai](https://agentverse.ai) شو (همان حسابی که ساختی).
2. دکمه‌ی **Launch an Agent** را بزن، بعد **Create an Agent** را انتخاب کن
   (نه Connect Agent؛ آن برای ایجنت خارجی است).
3. **Blank Agent** یا **Skeleton Agent** را انتخاب کن و نام ایجنت را
   `TokenScout` بگذار.
4. تب **Build** را باز کن، کد پیش‌فرض را کامل پاک کن و کل محتوای فایل
   `hosted/agent.py` همین مخزن را بچسبان:
   https://github.com/mazireal/tokenscout-shipmas/blob/main/hosted/agent.py
5. بخش **Agent Secrets** را باز کن و دو مقدار اضافه کن:
   - `MS_INGEST_KEY` — همان کلیدی که از اپ Merry Shipmas گرفتی؛ خودت
     همین‌جا بچسبانش و در چت نفرست.
   - `MS_PROJECT_ID` — مقدارش این است:
     `tokenscout-solana-token-research-age-98b446`
6. دکمه‌ی **Start** را بزن و لاگ پایین ویرایشگر را نگاه کن؛ باید بدون
   خطا بالا بیاید. اگر خطایی دیدی اسکرین‌شات بفرست.
7. هندل ایجنت را بگیر: اول `tokenscout` را امتحان کن؛ اگر گرفته شده بود
   به‌ترتیب `tokenscout-sol` و بعد `maziar-tokenscout`.
8. در پروفایل ایجنت (Overview/README) توضیح و پرامپت نمونه را بگذار:

   > TokenScout researches Solana tokens: it scans live DexScreener pools,
   > scores them 0–100 on liquidity, volume, momentum, activity and pool
   > maturity, and returns a ranked shortlist with plain-language reasons,
   > risk flags and an alternate pick. Research only — not financial advice.
   >
   > Example prompt: "Research Solana tokens now: give me your top 3
   > ranked picks with reasons and risk flags."

9. تست کن: لینک مستقیم `https://asi1.ai/ai/<handle>` را باز کن (به‌جای
   `<handle>` هندلی که گرفتی) و پرامپت نمونه را بفرست؛ جواب باید زیر
   ۲۰ ثانیه بیاید و با «TokenScout — Solana token research» شروع شود.
10. در اپ Merry Shipmas، لینک پروفایل Agentverse و لینک مستقیم ASI:One
    را بچسبان. فقط لینک مستقیم هندل را بده، نه asi1.ai خالی.

## نکته‌ها

- ایندکس‌شدن ایجنت در ASI:One بین ۸ تا ۲۴ ساعت طول می‌کشد؛ برای همین
  همین امروز ثبتش کن، نه نزدیک مهلت ارسال.
- اگر داده‌ی زنده‌ی DexScreener در دسترس نباشد، ایجنت با داده‌ی نمونه
  جواب می‌دهد و رویش می‌نویسد Simulated؛ این رفتار عمدی و صادقانه است.
- کلید تله‌متری فقط در Agent Secrets می‌ماند؛ در کد هیچ رازی نیست.
