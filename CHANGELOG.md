# Changelog

## v3.0.1 - tag/rating separation audit

Follow-up to the v3.0.0 multi-server release, after an audit of the actual source
(not just the README) requested against the following three concerns:
an ordinary user-managed tag string, the rating metadata returned by the external
API, and the fixed content-eligibility policy.

### Audit findings
- The separation already existed in v3.0.0: `policy.py` (publish-time gate) carries
  the explicit docstring "Tag storage, parsing and management do not depend on this
  module," and only the literal word `safe` was special-cased in the tag parser.
  `suggestive`/`questionable`/`explicit`/other rating words were never rejected,
  never stripped from command output, and the `tags` table schema never had a
  rating column to begin with (ratings are policy, not per-server config), so there
  was nothing to "remove from the schema."
- `add_tag`, `remove_tag`, `block_tag`, `block_bulk`, `show_tags`, `clear`, `ping`,
  `stats`, `legendary` had no dependency on the rating gate beyond `legendary`
  correctly reusing the same `FilterRules.check()` as the review queue, because it
  also publishes directly.

### Changed
- `clean_tag()` no longer special-cases the word `safe`: it is now an ordinary tag
  string like any other word, exactly like `suggestive`/`questionable`/`explicit`
  already were. `/add_tag safe` or `/block_tag safe` are now accepted and stored
  like any other tag instead of being rejected with an error message.
- This is purely a tag-parser change. `FilterRules` already stripped `safe` back out
  of any include/exclude list at rule-compile time ("safe is controlled via
  allowed_ratings") - that line is untouched, so storing `safe` as an ordinary tag
  still has zero effect on what is fetched, queued for review, or published.
  `settings.allowed_ratings_tuple` and `policy.UNDELIVERABLE_RATINGS` - the two
  places that actually decide eligibility - are unchanged: every server still only
  ever sees and publishes `safe`-rated images.
- Removed the now-unused `tag.err.safe` translation key from `en.json`/`ar.json`.
- `docs/FILTERING.md` section 2 rewritten to describe the three layers explicitly
  (ordinary tag storage / rating metadata / fixed eligibility policy) instead of
  describing the old parser-level rejection.

### Added
- `tests/test_rating_tag_separation.py` (11 tests): the parser treats every rating
  word alike including `safe`; storing any rating word as an ordinary tag never
  changes `allowed_ratings` or `policy.undeliverable()`; one server storing `safe`
  does not affect another server; the fetch→review pipeline and `/legendary` still
  only ever surface `safe`-rated images after the parser change; `ping`/`stats`/
  `clear`/`remove_tag` are unaffected.
- Updated `test_app_cogs.py::test_tag_commands` to assert the new (accepted, inert)
  behavior for `/block_tag safe` instead of the old rejection message.

### Verified unchanged (regression-tested)
- Multi-server isolation (`test_multiguild.py`).
- Publish-time re-check in `review.py` / `policy.py`.
- All v3.0.0 behavior: independent channels/tags/words/uploaders/settings/reviewer
  roles/stats/queue per server, bot-owner-only `!backup`/`!restore`/`!sync`, and the
  fixed `safe`-only eligibility policy.

**Test results:** 83/83 passing (the original 71 + 12 new), run against the stub
`discord.py`/`aiohttp` test doubles already in `tests/stubs/` (still not run against
live Discord or MySQL/TiDB - test on two real servers before merging to `main`, same
as noted for v3.0.0).

### Project-wide search for other hardcoded Safe-only restrictions
Grepped every `.py`/`.md`/`.json` file in the project for `safe`. Outside the fixed
policy layer itself (`filters.py`, `settings.py`, `policy.py`, `derpibooru.py`,
`config.py`, `app.py`, `pipeline.py` - left unchanged on purpose) and test fixtures,
nothing else special-cased the word. `README.md` still states the rating policy is
locked and can't be changed with `/set` - that's the policy layer, accurately
described, not a tag-command restriction, so it was left as-is.

Added `test_add_block_remove_are_consistent_across_all_four_rating_words`: runs the
real `add_tag`/`remove_tag`/`block_tag` commands (not just `clean_tag`) for `safe`,
`suggestive`, `questionable` and `explicit` in turn and asserts identical messages
and storage for all four, then confirms the server's `allowed_ratings_tuple` is
still locked to `("safe",)` afterward.

## v3.0.0 - multi-server
- Every server has its own channels, tags, words, uploaders, settings, language, reviewer roles, stats and review queue (`/setup`).
- Old single-server data is copied once to the server that owns `ADMIN_CHANNEL_ID`; the old tables are not touched.
- Security: backup/restore/sync are bot-owner only; `/redeem` needs Administrator; the `safe` rating can no longer be changed per server; limited `*` wildcards per tag.
- One shared API request serves all servers that are at the same position.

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
