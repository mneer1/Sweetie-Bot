# Changelog

## v2.2.0 - 2026-12-28  (Phase 1)

### Added
- **English by default, Arabic optional.** Every message the bot sends comes from translation catalogs (`sweetie/locales/en.json`, `ar.json`). Switch with `/language en|ar` (or `DEFAULT_LANGUAGE`). Slash-command descriptions stay English because Discord has no Arabic interface language.
- **Reviewer roles:** `/reviewer_add`, `/reviewer_remove`, `/reviewers` (`REVIEWER_ROLE_IDS` also supported). Administrators and members with Manage Server can always review.
- `docs/FILTERING.md`: a full explanation of how blocking, the `safe` tag and every other filter work.
- Tests for translations (identical keys/placeholders, every key used in code exists), reviewer permissions and the single-message flow (66 tests total).

### Changed
- **One message on approve/reject:** the review message is edited in place (buttons disabled, reviewer shown in the footer). The private confirmation and the public reply are gone; private messages only appear for errors.
- **Learning (Naive Bayes) and image hashes are disabled by default** (`NB_ENABLED`, `HASH_ENABLED`). The code and tables stay. While disabled: no risk field, no learning, no tags stored in the review table, no thumbnail downloads, learning settings hidden.
- `Manage Messages` alone no longer allows approving/rejecting; set a reviewer role if moderators need it.
- Filter verdict details are language-neutral and translated where shown.

### Fixed
- Found by the new tests: a keyword clash in the translation helper (`key=`) that would have broken `/set`.


## v2.1.0 - 2026-12-19

### Added
- **أوامر Slash**: كل الأوامر أصبحت هجينة، تعمل بـ `!` وتظهر في قائمة `/` مع وصف عربي (الإدارية منها تُخفى عن غير الأدمن حيث يدعم Discord ذلك).
- مزامنة تلقائية لقائمة `/` عند الإقلاع **فقط إذا تغيّرت الأوامر** (Discord يحدّ عدد المزامنات)، وأمر `!sync` / `/sync` للمزامنة اليدوية.
- `/include_mode` يعرض الخيارين any/all كقائمة اختيار.

### Changed
- `!clear` تعمل صحيحاً في الحالتين (لا تحذف رسالة زائدة عند استخدام `/clear`).

## v2.0.0 - 2026-12-19  (إعادة بناء كاملة)

### Added
- **فلترة التاغات داخل البوت**: كل تاغ محظور يُقارَن بتاغات كل صورة في الذاكرة (`set`) - لا حد لعدد التاغات، ولا رابط طويل يتعطل.
- استعلام الخادم قصير دائماً (`QUERY_BUDGET` = 180 حرفاً): `safe` + المؤشر + أكثر التاغات رفضاً التي تتسع.
- دعم الأنماط في التاغات (`gore*`, `artist:bad?`)، ووضع `any`/`all` للتاغات المطلوبة (`!include_mode`).
- فلاتر إضافية: كلمات الوصف (`!block_word`)، رافعون محظورون (`!block_uploader`)، حد أدنى للتاغات والـ score.
- **تأخير النشر** (`delay_minutes`) ليصحّح المجتمع التاغات قبل العرض.
- **إعادة فحص قبل النشر**: عند "قبول" تُجلب الصورة من جديد وتُفحص بالفلاتر.
- **Naive Bayes** يتعلم من قرارات الأدمن ويعرض درجة خطورة 🟢🟡🔴، ورفض تلقائي اختياري بعد التدريب (`!risky_tags`).
- بصمات dHash للصور المرفوضة لمنع تكرارها (يتعطل تلقائياً بدون Pillow).
- **فحص وصول الـ API قبل البدء** + قاطع دائرة (circuit breaker) مع تراجع أسّي وتنبيه في قناة الإدارة.
- نقاط تحقق (checkpoints) مرقّمة في الـ Terminal + ورقة أوامر سريعة عند الاكتمال.
- تثبيت المكتبات الناقصة تلقائياً عند أول إقلاع.
- أوامر جديدة: `!status`, `!settings`, `!set`, `!show_rules`, `!risky_tags`, `!test`.
- أزرار المراجعة **دائمة** (تعمل بعد إعادة التشغيل) مع أزرار 🔗 المنشور و 📥 تحميل.
- حماية من الضغط المزدوج على القبول/الرفض (حجز ذري في القاعدة) وفحص صلاحية من يضغط.
- SQLite تلقائياً عند غياب متغيرات MySQL (للتطوير)، مع تحذير على Railway.
- اختبارات آلية (50 اختباراً) تعمل بلا شبكة.

### Changed
- `legendary` يمر بنفس الفلاتر (كان يتجاهل التاغات المحظورة) ويحمل cooldown وكاش للصفحات.
- `safe` أصبحت شرطاً ثابتاً (كانت تختفي عند إضافة أي تاغ مطلوب).
- مجمع اتصالات MySQL بدل اتصال جديد لكل استعلام؛ تحديثات الإحصائيات في معاملة واحدة.
- الجلب بمؤشر `id.gt` محفوظ في القاعدة بدل `sent_images` في الذاكرة (لا تكرار بعد إعادة التشغيل ولا ضياع عند تدفق >3 صور).
- هيكل جديد: حزمة `sweetie/` بدل ملفات متفرقة، ومنطق بناء الاستعلام في مكان واحد.

### Fixed
- `!test_fetch` كان يستدعي خاصية غير موجودة.
- الأسرار عبر متغيرات البيئة فقط؛ README لا يطلب كتابتها في الكود.

### Removed
- `stats_and_legendary.py` و`stats.json` القديمان، و`derpibooru.py` القديم (كان غير مستخدم).

> جداول `tags` و`stats` و`stats_user` بقيت بنفس الأسماء والأعمدة، فبياناتك وموقعك يعملان دون ترحيل.

## v0.2 - 2026-06-18
نظام تاغات، إحصائيات، Cogs، زر تحميل، سجل الإدارة.
