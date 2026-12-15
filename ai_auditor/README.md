# KELAJAK SARI — FREE AI AUDITOR

Kelajak sari Forex signal botining mustaqil, bepul va read-only auditori.

## Vazifalari

- Kelajak sari signal natijalarini tahlil qilish.
- TP1, TP2 va TP3 natijalarini hisoblash.
- TP1 ga yetmasdan SL bo'lgan signallarni sanash.
- TP1 dan keyin SL bo'lgan signallarni alohida ko'rsatish.
- Ochiq va noaniq signallarni ajratish.
- Har bir instrument natijasini chiqarish.
- Timeframe bo'yicha natijalarni chiqarish.
- Instrument + timeframe natijalarini chiqarish.
- Saqlangan indikator diagnostikasini solishtirish.
- Bot strategiyasi konfiguratsiyasini tekshirish.
- Signal tracker kodidagi muhim holatlarni tekshirish.

## Asosiy strategiya

Auditor quyidagi fayldagi haqiqiy strategiyani tekshiradi:

- bot_v4.py

Asosiy qoidalar:
- Signal timeframe: M15.
- H1 va H4 trend tasdig'i.
- D1 yo'nalish bonusi.
- EMA20, EMA50, EMA200.
- RSI.
- ADX va DI.
- MACD.
- Instrument turiga mos bozor filtrlari.
- ATR asosidagi SL.
- TP1 = 1.5R.
- TP2 = 2.0R.
- TP3 = 3.0R.

## Natijalarni hisoblash

TP1 ga yetgan signal keyinchalik SL bo'lsa ham TP1 muvaffaqiyati hisoblanadi.

TP1 ga yetmasdan SL bo'lgan signal zarar hisoblanadi.

Bir shamda TP va SL tegsa, signal AMBIGUOUS hisoblanadi.

Ochiq va noaniq signallar Win Rate hisobiga kiritilmaydi.

## Xavfsizlik

Auditor quyidagilarni o'zgartirmaydi:

- bot_v4.py
- signal_tracker.py
- v4_delivery.py
- v4_quality_filter.py
- v4_state_store.py
- kelajak_sari_state.json

Auditor faqat o'qiydi va hisobot yaratadi.

## Ishga tushirish

GitHub → Actions → KELAJAK SARI AI AUDITOR → Run workflow.

Har kuni avtomatik tekshiruv ham bajariladi.

## Hisobot

Actions → muvaffaqiyatli run → Artifacts:

kelajak-sari-audit-report

Ichida:
- latest_report.md
- latest_report.json

## Cheklov

Ushbu versiya saqlangan signal natijalarini va strategiya kodini tekshiradi.

Mustaqil tarixiy candle backtesti hali qo'shilmagan.
