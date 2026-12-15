# FREE FOREX AI AUDITOR

V4 va V6 Forex botlari uchun mustaqil, bepul va read-only auditor.

## Vazifalari

- V4 signal natijalarini tekshirish.
- V6 signal natijalarini tekshirish.
- TP1 ga yetib, keyin SL bo'lgan V4 signallarini TP1 muvaffaqiyati deb hisoblash.
- TP1 ga yetmasdan SL bo'lgan signallarni alohida sanash.
- Instrumentlar bo'yicha natijalarni chiqarish.
- Timeframe bo'yicha natijalarni chiqarish.
- V4 diagnostika indikatorlarini natijalar bilan taqqoslash.
- Hisobotlarni Markdown va JSON formatida saqlash.

## Xavfsizlik

Auditor quyidagi fayllarni o'zgartirmaydi:

- bot_v4.py
- signal_tracker.py
- v4_delivery.py
- V6 kodlari
- V4/V6 strategiya sozlamalari

Auditor faqat mavjud JSON holat fayllarini o'qiydi.

## Ishga tushirish

GitHub repository ichida:

Actions → FREE FOREX AI AUDITOR → Run workflow

Yoki har kuni avtomatik ishga tushadi.

## Hisobot

Actions ichidagi muvaffaqiyatli run sahifasida:

Artifacts → forex-audit-report

Hisobot ichida:

- latest_report.md
- latest_report.json

## Hisoblash qoidasi

V4:
- TP1 ga yetgan signal muvaffaqiyat hisoblanadi.
- TP1 dan keyingi SL alohida ko'rsatiladi.
- TP1 ga yetmasdan SL bo'lgan signal zarar hisoblanadi.
- Ochiq va noaniq signallar Win Rate hisobiga kiritilmaydi.

V6:
- Hozirgi state formatidagi TP, SL, AMBIGUOUS va OPEN natijalari sanaladi.

## Cheklov

Birinchi versiya saqlangan natijalarni tahlil qiladi.
Bu tarixiy shamlar asosida indikatorlarni mustaqil backtest qilish emas.
Keyingi bosqichda tarixiy candle ma'lumotlari bilan indikator va strategiya backtest moduli qo'shiladi.
