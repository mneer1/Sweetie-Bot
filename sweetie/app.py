"""The Discord bot: startup checkpoints 3-10 (steps 1-2 are done in bot.py)."""
from __future__ import annotations

import logging
import sys

import discord
from discord.ext import commands

from .bayes import NaiveBayes
from .console import console
from .database import Database
from .derpibooru import DerpiClient
from .filters import RulesStore
from .imagehash import HashIndex
from .pipeline import Pipeline
from .repo import Repo
from .review import ReviewView
from .services import Services
from .settings import RuntimeSettings

log = logging.getLogger("sweetie")
EXTENSIONS = ("tags", "admin", "stats", "legendary", "fetcher")


class SweetieBot(commands.Bot):
    def __init__(self, cfg) -> None:
        intents = discord.Intents.default()
        intents.message_content = True  # required for !commands (enable it in the Developer Portal)
        super().__init__(command_prefix=cfg.prefix, intents=intents, allowed_mentions=discord.AllowedMentions.none())
        self.cfg = cfg
        self.sweetie: Services | None = None
        self._ready_once = False

    # ------------------------------------------------------------ steps 3-7
    async def setup_hook(self) -> None:
        import aiohttp

        cfg = self.cfg
        session = aiohttp.ClientSession()

        console.step("قاعدة البيانات")
        db = Database(cfg)
        try:
            await db.connect()
        except Exception as exc:
            console.fail(f"تعذّر الاتصال بقاعدة البيانات: {exc}")
            await session.close()
            raise SystemExit(1)
        repo = Repo(db)
        await repo.ensure_rows()
        revived, lost = await repo.recover_after_crash()
        pruned = await repo.prune()
        console.ok(f"{db.backend_name} جاهزة · الجداول سليمة")
        if revived or lost or pruned:
            console.info(f"استرداد: {revived} طلب معلّق أُعيد، {lost} غير مكتمل أُعيد جلبه، {pruned} سجل قديم نُظّف")
        if not db.mysql and cfg.on_railway:
            console.warn("لا توجد متغيرات MySQL على Railway: يُستخدم SQLite وستضيع البيانات عند كل نشر "
                         "(أضف خدمة MySQL أو Volume)")

        console.step("تحميل الفلاتر والذاكرة")
        settings = RuntimeSettings(cfg, repo)
        await settings.load()
        rules_store = RulesStore(repo, settings)
        rules = await rules_store.reload()
        nb = NaiveBayes()
        counts, n_acc, n_rej = await repo.nb_load()
        nb.load(counts, n_acc, n_rej)
        hashes = HashIndex()
        hashes.load(await repo.hash_all())
        c = rules.counts()
        console.ok(f"محظورة {c['exclude']} · مطلوبة {c['include']} · كلمات {c['words']} · رافعون {c['uploaders']} "
                   f"| تعلّم: {nb.samples} قرار | بصمات: {len(hashes)}")
        if not hashes.enabled:
            console.warn("Pillow غير مثبت: ميزة بصمات الصور المرفوضة معطّلة")

        console.step("فحص وصول Derpibooru API (قبل أي جلب)")
        client = DerpiClient(session, user_agent=cfg.user_agent, api_key=cfg.api_key, filter_id=cfg.filter_id)
        pf = await client.preflight()
        if pf.ok:
            console.ok(f"الـ API متاح · {pf.latency_ms}ms · مؤشر الجلب: {pf.cursor_mode}")
            if pf.note:
                console.warn(pf.note)
        elif pf.state == "blocked":
            console.warn(f"Derpibooru يحظر الطلب ({pf.detail}). الجلب موقوف وسيُعاد الاختبار تلقائياً بعد "
                         f"~{int(pf.retry_in // 60) + 1} دقيقة، والأوامر الأخرى تعمل.")
        else:
            console.warn(f"تعذّر فحص الـ API: {pf.detail}. سيُعاد المحاولة مع أول دورة جلب.")

        async def fetch_bytes(url: str, limit: int = 2_000_000) -> bytes | None:
            try:
                async with session.get(url, headers={"User-Agent": cfg.user_agent},
                                       timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    if resp.status != 200 or (resp.content_length or 0) > limit:
                        return None
                    data = await resp.read()
                    return data if len(data) <= limit else None
            except Exception:
                return None

        pipeline = Pipeline(cfg=cfg, repo=repo, client=client, rules_store=rules_store, settings=settings,
                            nb=nb, hashes=hashes, fetch_bytes=fetch_bytes)
        pipeline.cursor_mode = pf.cursor_mode
        self.sweetie = Services(cfg=cfg, db=db, repo=repo, session=session, client=client, settings=settings,
                                rules_store=rules_store, nb=nb, hashes=hashes, pipeline=pipeline)

        console.step("تحميل ملفات الأوامر (Cogs)")
        loaded, failed = [], []
        for name in EXTENSIONS:
            try:
                await self.load_extension(f"sweetie.cogs.{name}")
                loaded.append(name)
            except Exception as exc:
                failed.append(name)
                log.exception("failed to load cog %s", name)
                console.fail(f"{name}: {exc}")
        if failed:
            console.warn(f"لم تُحمَّل: {', '.join(failed)}")
        else:
            console.ok(f"تم تحميل {len(loaded)} ملفات: {', '.join(loaded)}")

        console.step("تسجيل أزرار المراجعة الدائمة")
        self.add_view(ReviewView())
        console.ok("الأزرار ستعمل حتى بعد إعادة التشغيل")

    # ------------------------------------------------------------ steps 8-10
    async def on_ready(self) -> None:
        if self._ready_once:
            return
        self._ready_once = True
        sv = self.sweetie
        cfg = self.cfg

        console.step("الاتصال بـ Discord")
        console.ok(f"{self.user} · {len(self.guilds)} سيرفر · {round(self.latency * 1000)}ms")

        console.step("فحص قناة الإدارة والـ Webhook")
        try:
            channel = self.get_channel(cfg.admin_channel_id) or await self.fetch_channel(cfg.admin_channel_id)
            perms = channel.permissions_for(channel.guild.me)
            missing = [n for n in ("view_channel", "send_messages", "embed_links") if not getattr(perms, n)]
            if missing:
                console.warn(f"ينقص البوت صلاحيات في قناة الإدارة: {', '.join(missing)}")
            else:
                sv.admin_channel, sv.admin_channel_ok = channel, True
                console.ok(f"قناة الإدارة: #{getattr(channel, 'name', channel.id)}")
        except Exception as exc:
            console.warn(f"لا يمكن الوصول لقناة الإدارة {cfg.admin_channel_id}: {exc}")

        if cfg.webhook_url:
            try:
                hook = discord.Webhook.from_url(cfg.webhook_url, session=sv.session)
                await hook.fetch()
                sv.webhook_ok = True
                console.ok("الـ Webhook صالح")
            except Exception as exc:
                console.warn(f"الـ Webhook غير صالح: {exc}")
        else:
            console.warn("لا يوجد WEBHOOK_URL")

        console.step("تشغيل مهمة الجلب")
        fetcher = self.get_cog("Fetcher")
        if fetcher is not None and sv.admin_channel_ok and sv.webhook_ok:
            fetcher.start()
            state = "متاح" if sv.client.available else "موقوف مؤقتاً (محظور)"
            console.ok(f"الجلب كل {cfg.fetch_interval_min:g} دقيقة · الـ API {state}")
        else:
            console.warn("مهمة الجلب لم تبدأ (قناة الإدارة أو الـ Webhook أو ملف الجلب غير جاهز)")
        console.done()

    # ---------------------------------------------------------------- errors
    async def on_command_error(self, ctx, error) -> None:
        if isinstance(error, commands.CommandNotFound):
            return
        if isinstance(error, commands.CommandInvokeError):
            log.error("command %s failed", ctx.command, exc_info=error.original)
            await ctx.send("❌ حدث خطأ غير متوقع أثناء تنفيذ الأمر، تم تسجيله.")
        elif isinstance(error, (commands.MissingPermissions, commands.CheckFailure)):
            await ctx.send("⛔ ليس لديك صلاحية استخدام هذا الأمر.")
        elif isinstance(error, commands.MissingRequiredArgument):
            await ctx.send(f"⚠️ ينقصك المعامل `{error.param.name}`. اكتب `{self.cfg.prefix}help {ctx.command}`")
        elif isinstance(error, (commands.BadArgument, commands.UserInputError)):
            await ctx.send("⚠️ قيمة غير صالحة. تحقق من صيغة الأمر.")
        elif isinstance(error, commands.CommandOnCooldown):
            await ctx.send(f"⏳ انتظر {error.retry_after:.0f} ثانية.")
        else:
            log.error("unhandled command error", exc_info=error)

    async def close(self) -> None:
        await super().close()
        sv = self.sweetie
        if sv:
            try:
                await sv.session.close()
                await sv.db.close()
            except Exception:
                log.exception("cleanup failed")


def run(cfg) -> None:
    bot = SweetieBot(cfg)
    try:
        bot.run(cfg.token, log_handler=None)
    except discord.LoginFailure:
        console.fail("توكن Discord غير صحيح. تحقق من DISCORD_BOT_TOKEN.")
        sys.exit(1)
    except discord.PrivilegedIntentsRequired:
        console.fail("فعّل MESSAGE CONTENT INTENT من Discord Developer Portal > Bot > Privileged Gateway Intents.")
        sys.exit(1)
