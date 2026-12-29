"""The Discord bot: startup checkpoints 3-10 (steps 1-2 are done in bot.py)."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import sys
import time

import discord
from discord.ext import commands

from .backup import Backup
from .bayes import NaiveBayes
from .console import console
from .database import Database
from .derpibooru import DerpiClient, rating_query
from .filters import RulesStore
from .i18n import t
from .imagehash import HashIndex
from .pipeline import Pipeline
from .premium import Premium
from .repo import Repo
from .review import ReviewView
from .services import Services
from .settings import RuntimeSettings

log = logging.getLogger("sweetie")
EXTENSIONS = ("tags", "admin", "stats", "legendary", "fetcher", "premium_commands")


class SweetieBot(commands.Bot):
    def __init__(self, cfg) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(command_prefix=cfg.prefix, intents=intents, allowed_mentions=discord.AllowedMentions.none())
        self.cfg = cfg
        self.sweetie: Services | None = None
        self._ready_once = False
        self._topgg_task: asyncio.Task | None = None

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

        console.step("تحميل الفلاتر والذاكرة")
        settings = RuntimeSettings(cfg, repo)
        await settings.load()
        rules_store = RulesStore(repo, settings)
        rules = await rules_store.reload()
        nb = NaiveBayes()
        hashes = HashIndex()
        if cfg.nb_enabled:
            counts, n_acc, n_rej = await repo.nb_load()
            nb.load(counts, n_acc, n_rej)
        if cfg.hash_enabled:
            hashes.load(await repo.hash_all())
        reviewer_roles = set(await repo.get_reviewer_roles()) | set(cfg.reviewer_role_ids)
        c = rules.counts()
        learning = f"تعلّم: {nb.samples} قرار" if cfg.nb_enabled else "التعلّم الآلي: معطّل"
        console.ok(f"محظورة {c['exclude']} · مطلوبة {c['include']} · كلمات {c['words']} · رافعون {c['uploaders']} "
                   f"| {learning} | اللغة: {settings.language} | رتب المراجعة: {len(reviewer_roles)}")

        console.step("فحص وصول Derpibooru API (قبل أي جلب)")
        client = DerpiClient(session, user_agent=cfg.user_agent, api_key=cfg.api_key, filter_id=cfg.filter_id)
        pf = await client.preflight(base_query=rating_query(settings.allowed_ratings_tuple))
        if pf.ok:
            console.ok(f"الـ API متاح · {pf.latency_ms}ms · مؤشر الجلب: {pf.cursor_mode}")
        elif pf.state == "blocked":
            console.warn(f"Derpibooru يحظر الطلب ({pf.detail}). الجلب موقوف مؤقتاً.")
        else:
            console.warn(f"تعذّر فحص الـ API: {pf.detail}")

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

        premium = Premium(repo=repo, cfg=cfg)
        backup = Backup(db=db, cfg=cfg)

        self.sweetie = Services(
            cfg=cfg, db=db, repo=repo, session=session, client=client, settings=settings,
            rules_store=rules_store, nb=nb, hashes=hashes, pipeline=pipeline,
            reviewer_roles=reviewer_roles, premium=premium, backup=backup,
        )

        # top.gg
        from .topgg import TopGG
        topgg = TopGG(
            token=cfg.topgg_token,
            bot_id=cfg.topgg_bot_id,
            webhook_auth=cfg.topgg_webhook_auth,
            webhook_port=cfg.topgg_webhook_port,
            on_vote=self._on_topgg_vote,
        )
        await topgg.start()
        self.sweetie.topgg = topgg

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

        try:
            synced = await self.sync_slash()
            if synced:
                console.info(f"قائمة أوامر / حُدّثت: {synced} أمر")
        except Exception as exc:
            console.warn(f"تعذّرت مزامنة أوامر / ({exc})")

        console.step("تسجيل أزرار المراجعة الدائمة")
        self.add_view(ReviewView())
        console.ok("الأزرار ستعمل حتى بعد إعادة التشغيل")

    async def sync_slash(self, force: bool = False) -> int:
        names = sorted(c.name for c in self.tree.get_commands())
        digest = hashlib.sha1(",".join(names).encode()).hexdigest()[:12]
        repo = self.sweetie.repo
        if not force and await repo.state_get("slash_hash") == digest:
            return 0
        await self.tree.sync()
        await repo.state_set("slash_hash", digest)
        return len(names)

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

        console.step("تشغيل مهمة الجلب")
        fetcher = self.get_cog("Fetcher")
        if fetcher is not None and sv.admin_channel_ok and sv.webhook_ok:
            fetcher.start()
            state = "متاح" if sv.client.available else "موقوف مؤقتاً"
            console.ok(f"الجلب كل {cfg.fetch_interval_min:g} دقيقة · الـ API {state}")
        else:
            console.warn("مهمة الجلب لم تبدأ")

        if sv.topgg and sv.topgg.enabled:
            if not sv.topgg.bot_id:
                sv.topgg.bot_id = self.user.id
            await sv.topgg.post_stats(len(self.guilds))
            self._topgg_task = asyncio.create_task(self._topgg_stats_loop())
            console.info(f"top.gg: الإحصائيات ستُرسل كل 30 دقيقة ({len(self.guilds)} سيرفر)")

        if sv.premium and sv.premium.enabled:
            console.info("Dodo Payments: جاهز (التحقق عبر API عند /redeem)")
        else:
            console.warn("Dodo Payments معطّل (DODO_API_KEY غير مضبوط)")

        if sv.backup and sv.backup.enabled:
            sv.backup.start()
            console.info(f"النسخ الاحتياطي إلى R2: كل {cfg.backup_interval_min} دقيقة")
        else:
            console.warn("النسخ الاحتياطي معطّل (R2 غير مضبوط)")

        console.done()

    async def _topgg_stats_loop(self) -> None:
        try:
            while not self.is_closed():
                await asyncio.sleep(1800)
                sv = self.sweetie
                if sv and sv.topgg and sv.topgg.enabled:
                    await sv.topgg.post_stats(len(self.guilds))
        except asyncio.CancelledError:
            return

    async def _on_topgg_vote(self, vote) -> None:
        sv = self.sweetie
        if sv is not None:
            await sv.repo.state_set(f"topgg_vote:{vote.user_id}", int(time.time()))

    async def on_guild_join(self, guild: discord.Guild) -> None:
        sv = self.sweetie
        if sv and sv.topgg and sv.topgg.enabled:
            await sv.topgg.post_stats(len(self.guilds))

    async def on_guild_remove(self, guild: discord.Guild) -> None:
        sv = self.sweetie
        if sv and sv.topgg and sv.topgg.enabled:
            await sv.topgg.post_stats(len(self.guilds))

    async def on_command_error(self, ctx, error) -> None:
        lang = self.sweetie.lang if self.sweetie else "en"
        if isinstance(error, commands.CommandNotFound):
            return
        if isinstance(error, commands.CommandInvokeError):
            log.error("command %s failed", ctx.command, exc_info=error.original)
            await ctx.send(t(lang, "err.unexpected"))
        elif isinstance(error, (commands.MissingPermissions, commands.CheckFailure)):
            await ctx.send(t(lang, "err.no_permission"))
        elif isinstance(error, commands.MissingRequiredArgument):
            await ctx.send(t(lang, "err.missing_arg", name=error.param.name, prefix=self.cfg.prefix, command=ctx.command))
        elif isinstance(error, (commands.BadArgument, commands.UserInputError)):
            await ctx.send(t(lang, "err.bad_arg"))
        elif isinstance(error, commands.CommandOnCooldown):
            await ctx.send(t(lang, "err.cooldown", seconds=f"{error.retry_after:.0f}"))
        else:
            log.error("unhandled command error", exc_info=error)

    async def close(self) -> None:
        sv = self.sweetie
        if sv:
            try:
                await sv.repo.set_mode("readonly", reason="shutdown")
                if sv.backup:
                    await sv.backup.stop()
            except Exception:
                log.exception("shutdown backup failed")
        await super().close()
        if sv:
            try:
                if self._topgg_task and not self._topgg_task.done():
                    self._topgg_task.cancel()
                if sv.topgg:
                    await sv.topgg.close()
                await sv.session.close()
                await sv.db.close()
            except Exception:
                log.exception("cleanup failed")


def run(cfg) -> None:
    bot = SweetieBot(cfg)
    try:
        bot.run(cfg.token, log_handler=None)
    except discord.LoginFailure:
        console.fail("توكن Discord غير صحيح.")
        sys.exit(1)
    except discord.PrivilegedIntentsRequired:
        console.fail("فعّل MESSAGE CONTENT INTENT من Developer Portal.")
        sys.exit(1)