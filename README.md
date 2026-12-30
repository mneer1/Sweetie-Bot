# Sweetie Bot v3.0

## تعدد السيرفرات (Multi-server)
كل سيرفر مستقل تماماً: قناتا المراجعة والنشر، التاغات، الكلمات، الرافعون، الإعدادات، اللغة، رتب المراجعة، الإحصائيات وطلبات المراجعة.
وأدمن السيرفر (صلاحية Administrator) هو وحده من يغيّر إعدادات سيرفره.

1. أضف البوت بنطاقي `bot` و`applications.commands`.
2. أدمن السيرفر يكتب: `/setup review_channel:#المراجعة publish_channel:#النشر`
3. اختياري: `/block_tag` · `/add_tag` · `/reviewer_add` · `/language` · `/set`.

- **الترقية من v2:** عند أول تشغيل تُنقل بياناتك القديمة إلى السيرفر الذي فيه `ADMIN_CHANNEL_ID`، ويستمر النشر عبر `WEBHOOK_URL` حتى تستخدم `/setup` هناك. السيرفرات الأخرى لا تحتاج أي متغير.
- **أوامر مالك البوت فقط** (ليست في قائمة `/`): `!backup` · `!restore <url>` (في الخاص) · `!sync`. النسخة تحتوي بيانات كل السيرفرات.
- التصنيف `safe` مقفل لكل السيرفرات ولا يمكن تغييره بـ `/set`.

بوت Discord (discord.py) يجلب صور **Derpibooru** تلقائياً، يفلترها بقواعدك، ثم يعرضها على المراجعين بأزرار **قبول / رفض**، وما يُقبل يُنشر في القناة العامة.

*English summary:* a Discord bot that fetches Derpibooru art, filters it with your tag/word/uploader rules (everything is compared in memory, so the number of blocked tags is not limited by URL length), and lets reviewers approve or reject each post with one click. English is the default language; Arabic is optional (`/language ar`).

📘 **كيف تعمل الفلترة والحظر وتاغ `safe`؟** اقرأ [`docs/FILTERING.md`](docs/FILTERING.md).

## ملخص الفلترة

لكل صورة جديدة، بهذا الترتيب:

1. **نضج الصورة:** تنتظر `delay_minutes` (15 دقيقة) ليصحح المجتمع تاغاتها.
2. **القواعد (في الذاكرة):** التصنيف `safe` (مقفل)، الـ score، عدد التاغات، التاغات المحظورة (مع أنماط `gore*`)، التاغات المطلوبة (`any` / `all`)، الرافعون، كلمات الوصف، والصور المخفية/المكررة.
3. **منع التكرار** في قاعدة البيانات.
4. **المراجع** يضغط قبول أو رفض. وعند القبول تُجلب الصورة مجدداً وتُفحص قبل النشر.

والاستعلام المرسل للموقع قصير دائماً (`safe` + المؤشر + ما اتسع من المحظورات)، وكل ما لم يتسع يُطبَّق داخل البوت، فلا تفشل القوائم الطويلة. التعلّم الآلي وبصمات الصور **موجودان لكنهما معطّلان افتراضياً**.

## الحماية من حظر الموقع

عند كل تشغيل وقبل أي جلب، يرسل البوت طلب فحص إلى الـ API. إذا حُظر (403 / 429 / صفحة Anubis / ردّ غير JSON) يتوقف الجلب فقط والأوامر الأخرى تعمل، ويعيد الاختبار تلقائياً بفواصل متزايدة حتى ساعة، وتصل رسالة واحدة لقناة الإدارة عند الحظر وأخرى عند العودة. ضع `BOT_CONTACT` في المتغيرات (يظهر في User-Agent).

## اللغة

- الافتراضي **الإنجليزية**. غيّرها بـ `/language ar` أو `/language en`، وتُحفظ في القاعدة.
- كل رسائل البوت (أوامر، أزرار، رسائل المراجعة والنشر) تتبع اللغة. أما وصف الأوامر في قائمة `/` فيبقى إنجليزياً لأن Discord لا يدعم واجهة عربية.
- سجل الـ Terminal (نقاط التحقق العشر) بالعربية لأنه للمطوّر.

## من يستطيع القبول والرفض؟

- المدراء ومن يملك **Manage Server**: دائماً.
- غيرهم: من يحمل **رتبة مراجعة**: `/reviewer_add @الرتبة` (حتى 10 رتب)، `/reviewer_remove`، `/reviewers`.
- بدون رتبة مضافة: المدراء فقط. **تنبيه:** صلاحية `Manage Messages` وحدها لم تعد كافية.
- عند الضغط تُعدَّل رسالة المراجعة نفسها (الأزرار تتعطل واسم المراجع في الأسفل). لا رسالتان ولا رد إضافي.

## التشغيل على Railway

1. ارفع المشروع إلى GitHub وأنشئ مشروع Railway منه.
2. أضف قاعدة بيانات (MySQL) وصِلها بخدمة البوت، أو اترك البوت يستخدم SQLite (انظر التحذير).
3. في **Variables**: `DISCORD_BOT_TOKEN` · `WEBHOOK_URL` · `BOT_CONTACT` (و`ADMIN_CHANNEL_ID` إن تغيرت القناة).
4. في Discord Developer Portal فعّل **Message Content Intent** (للأوامر بـ `!`).
5. لتظهر الأوامر في `/`: ادعُ البوت بنطاقي `bot` و`applications.commands`، واكتب `!sync` (مالك البوت) إن لزم.
6. انشر وراقب الـ Logs: عشر خطوات مرقّمة ثم ورقة الأوامر.

> بدون MySQL على Railway يعمل البوت بـ SQLite لكن **تضيع البيانات عند كل نشر** (يظهر تحذير). إن استعملت SQLite فضع `SQLITE_PATH` على Volume.

محلياً:
```bash
cp .env.example .env   # املأه
python bot.py          # يثبّت المكتبات الناقصة تلقائياً عند أول تشغيل
```
يتطلب Python 3.10+.

## المتغيرات

| المتغير | افتراضي | الوصف |
|---|---|---|
| `DISCORD_BOT_TOKEN` | - | **مطلوب** |
| `WEBHOOK_URL` | - | للترقية من v2 فقط: نشر السيرفر القديم |
| `ADMIN_CHANNEL_ID` | القيمة القديمة | للترقية من v2 فقط: لمعرفة السيرفر القديم |
| `MYSQLHOST/PORT/USER/PASSWORD/DATABASE` أو `MYSQL_URL` | - | MySQL؛ وإلا SQLite في `SQLITE_PATH` |
| `DEFAULT_LANGUAGE` | `en` | لغة البدء (`en` / `ar`) |
| `REVIEWER_ROLE_IDS` | - | أرقام رتب المراجعة مفصولة بفواصل |
| `BOT_CONTACT` | unknown | يُضاف إلى User-Agent |
| `DERPIBOORU_API_KEY` / `DERPIBOORU_FILTER_ID` | - | تطبيق فلتر حسابك/فلتر عام في الخادم |
| `FETCH_INTERVAL_MIN` | 5 | دقائق بين الدورات |
| `MAX_REVIEWS_PER_CYCLE` | 10 | حد الصور المرسلة للمراجعة في الدورة |
| `QUERY_BUDGET` | 180 | أقصى طول لاستعلام الخادم |
| `MIN_TAGS` · `MIN_SCORE` · `DELAY_MINUTES` · `INCLUDE_MODE` | 6 · 0 · 15 · any | قابلة للتغيير لاحقاً بـ `/set` |
| `NB_ENABLED` | 0 | تفعيل التعلّم الآلي (معطّل افتراضياً) |
| `NB_AUTO_REJECT` · `NB_THRESHOLD` · `NB_MIN_SAMPLES` | 1 · 0.985 · 100 | تعمل فقط مع `NB_ENABLED=1` |
| `HASH_ENABLED` · `HASH_DISTANCE` | 0 · 4 | بصمات الصور المرفوضة (معطّلة افتراضياً) |

## الأوامر

كل أمر يعمل بـ `/` وبـ `!` معاً (مثل `/block_tag` و`!block_tag`).

| الأمر | الصلاحية | الوصف |
|---|---|---|
| `add_tag <تاغ>` | Admin | تاغ مطلوب (يدعم `*` و`?`) |
| `block_tag <تاغ>` | Admin | حظر تاغ |
| `block_bulk a, b, c` | Admin | حظر عدة تاغات دفعة واحدة |
| `remove_tag <تاغ>` | Admin | حذف من القاعدة |
| `show_tags` | Admin | عرض القوائم |
| `include_mode any\|all` | Admin | منطق التاغات المطلوبة |
| `block_word` / `unblock_word` | Admin | كلمات الوصف |
| `block_uploader` / `unblock_uploader` | Admin | رافعون |
| `show_rules` · `settings` · `set <مفتاح> <قيمة>` | Admin | القواعد والإعدادات الحية |
| `language en\|ar` | Admin | لغة البوت |
| `reviewer_add` / `reviewer_remove` / `reviewers` | Admin | رتب المراجعة |
| `stats [@عضو]` | Admin | إحصائيات عامة/لعضو + أفضل المراجعين |
| `risky_tags` | Admin | تاغات مرتبطة بالرفض (يتطلب `NB_ENABLED=1`) |
| `status` | Admin | حالة الـ API والمؤشر وآخر دورة وأسباب الفلترة |
| `test_fetch` · `check_db` | Admin | دورة جلب الآن / فحص القاعدة |
| `clear <1-100>` | Manage Messages | مسح رسائل |
| `legendary` | الجميع | صورة عشوائية عالية التصويت (بنفس الفلاتر، cooldown 8 ثوانٍ) |
| `ping` · `test` | الجميع | فحص سريع |

## الهيكل

```
sweetie-bot/
├── bot.py                  # نقطة الدخول (الخطوتان 1-2 ثم التطبيق)
├── requirements.txt  Procfile  railway.json  .env.example  .gitignore
├── docs/FILTERING.md       # آليات الحظر وتاغ safe والتاغات الأخرى
├── sweetie/
│   ├── config.py settings.py bootstrap.py console.py
│   ├── i18n.py locales/en.json locales/ar.json   # الترجمة
│   ├── permissions.py      # من يقبل/يرفض
│   ├── database.py repo.py # MySQL (pool) أو SQLite
│   ├── derpibooru.py       # عميل الـ API + قاطع الحظر + باني الاستعلام
│   ├── filters.py          # قواعد الفلترة في الذاكرة
│   ├── pipeline.py         # دورة الجلب (بلا اعتماد على Discord)
│   ├── review.py app.py    # المراجعة والأزرار والبوت
│   ├── bayes.py imagehash.py  # ميزتان معطّلتان افتراضياً
│   └── cogs/ fetcher admin tags stats legendary
└── tests/                  # 66 اختباراً بلا شبكة:  python -m unittest discover -s tests
```

## الترحيل من v2.1

- لا تغيير في قاعدة البيانات: كل شيء يعمل على جداولك الحالية.
- اللغة تبدأ **إنجليزية**: اكتب `/language ar` لإرجاع العربية.
- أضف رتبة مراجعة (`/reviewer_add`) إن كان لديك مشرفون دون صلاحية المدير.
- رسائل القبول والرفض صارت رسالة واحدة (هذا مقصود).
- التعلّم الآلي معطّل: لتفعيله `NB_ENABLED=1`.

## استكشاف الأخطاء

| الأعراض | الحل |
|---|---|
| `Privileged intent` عند الإقلاع | فعّل Message Content Intent من بوابة المطورين |
| تحذير: الـ API محظور | انظر "الحماية من حظر الموقع"؛ الأوامر الأخرى تعمل |
| الأوامر لا تظهر في `/` | ادعُ البوت بنطاق `applications.commands` ثم `!sync` (مالك البوت) |
| ضغط الأزرار يعطي "Only reviewers" | أضف رتبتك بـ `/reviewer_add` أو امنح Manage Server |
| لماذا لم تظهر صورة؟ | `/status` (أسباب الفلترة) و[`docs/FILTERING.md`](docs/FILTERING.md) |
| البيانات تضيع على Railway | تستخدم SQLite؛ أضف MySQL أو Volume |

# Sweetie Bot v2.2

بوت Discord يجلب صور Derpibooru، يفلترها، ويعرضها للمراجعين. يتضمن:
- **Dodo Payments** للاشتراكات (مفاتيح ترخيص).
- **TiDB Cloud Starter** قاعدة بيانات خارجية (MySQL متوافق).
- **Cloudflare R2** نسخ احتياطي بروابط مؤقتة.
- **top.gg** نشر الإحصائيات واستقبال التصويتات.

## التشغيل السريع

1. انسخ `.env.example` إلى `.env` واملأ المتغيرات.
2. `pip install -r requirements.txt`
3. `python bot.py`

## متغيرات البيئة الأساسية

| المتغير | مطلوب | الوصف |
|---|---|---|
| `DISCORD_BOT_TOKEN` | ✅ | توكن البوت |
| `WEBHOOK_URL` | ❌ | للترقية من v2 فقط |
| `ADMIN_CHANNEL_ID` | ❌ | للترقية من v2 فقط |
| `MYSQLHOST` / `MYSQLPORT` / `MYSQLUSER` / `MYSQLPASSWORD` / `MYSQLDATABASE` | ✅ (TiDB) | اتصال TiDB |
| `MYSQL_SSL` | ❌ | افتراضي `1` (TiDB يتطلب SSL) |
| `DODO_API_KEY` | ❌ (لتفعيل الاشتراك) | مفتاح Dodo السري |
| `DODO_WEBHOOK_KEY` | ❌ | سر webhook (إن استُخدم) |
| `DODO_PRODUCT_ID` | ❌ | افتراضي `pdt_0Nv8iuGNa4wXs939j12D3` |
| `DODO_ENVIRONMENT` | ❌ | `test_mode` أو `live_mode` |
| `R2_ACCOUNT_ID` / `R2_ACCESS_KEY_ID` / `R2_SECRET_ACCESS_KEY` / `R2_BUCKET` | ❌ (للنسخ) | إعدادات R2 |
| `R2_PRESIGN_EXPIRY` | ❌ | افتراضي 86400 ثانية |
| `TOPGG_TOKEN` | ❌ | إحصائيات top.gg |

## الأوامر الجديدة

| الأمر | الوصف |
|---|---|
| `/redeem <key>` | تفعيل اشتراك لسيرفرك |
| `/premium` | عرض حالة الاشتراك |
| `!backup` | إنشاء نسخة + رابط مؤقت في الخاص (مالك البوت) |
| `!restore <url>` | استرجاع من نسخة، في الخاص (مالك البوت) |

## ما قبل النشر (مهم)

قبل رفع التحديث:
1. أنشئ قاعدة TiDB Cloud Starter (مجاني) واحصل على بيانات الاتصال.
2. أنشئ حاوية R2 واحصل على مفاتيح API.
3. أضف المتغيرات في Railway.
4. **لا تنقل البيانات يدويًا**: TiDB هي مصدر الحقيقة. بعد التشغيل، شغّل `!backup` مرة، ثم استخدم الرابط المؤقت للاحتفاظ بنسخة على جهازك.

## ملاحظات أمان

- لا تضع API keys في الكود؛ كلها متغيرات بيئة.
- مفاتيح الترخيص تُخزَّن مجزأة (SHA-256) في TiDB.
- روابط R2 المؤقتة تنتهي تلقائيًا.