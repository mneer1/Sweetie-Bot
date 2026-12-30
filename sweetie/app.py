"""The Discord bot: startup checkpoints 3-10 (steps 1-2 are done in bot.py)."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import sys
import time

import discord
from discord.ext import commands

from . import __version__
from .backup import Backup
from .console import console
from .database import Database
from .derpibooru import DerpiClient, rating_query
from .i18n import t
from .guilds import GuildManager
from .premium import Premium
from .repo import Repo
from .review import ReviewView
from .services import Services

log = logging.getLogger("sweetie")
EXTENSIONS = ("tags", "admin", "stats", "legendary", "fetcher", "premium_commands", "setup", "ui")


def _server_only(ctx) -> bool:
    """Settings belong to a server, so commands don't run in DMs (except the owner's backup tools)."""
    if ctx.guild is None and not ctx.command.extras.get("dm_ok"):
        raise commands.NoPrivateMessage()
    return True


class SweetieBot(commands.Bot):
    def __init__(self, cfg) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(command_prefix=cfg.prefix, intents=intents, allowed_mentions=discord.AllowedMentions.none())
        self.add_check(_server_only)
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
        revived, lost = await repo.recover_after_crash()
        pruned = await repo.prune()
        console.ok(f"{db.backend_name} جاهزة · الجداول سليمة")
        if revived or lost or pruned:
            console.info(f"استرداد: {revived} طلب معلّق أُعيد، {lost} غير مكتمل أُعيد جلبه، {pruned} سجل قديم نُظّف")

        console.step("تحميل السيرفرات")
        learning = "مفعّل" if cfg.nb_enabled else "معطّل"
        console.ok(f"سيرفرات مُعدّة: {len(await repo.configured_guilds())} · التعلّم الآلي: {learning} "
                   "· كل سيرفر له فلاتره وإعداداته المستقلة")

        console.step("فحص وصول Derpibooru API (قبل أي جلب)")
        client = DerpiClient(session, user_agent=cfg.user_agent, api_key=cfg.api_key, filter_id=cfg.filter_id)
        pf = await client.preflight(base_query=rating_query(("safe",)))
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

        guilds = GuildManager(cfg=cfg, repo=repo, client=client, fetch_bytes=fetch_bytes, cursor_mode=pf.cursor_mode)

        premium = Premium(repo=repo, cfg=cfg)
        backup = Backup(db=db, cfg=cfg)

        self.sweetie = Services(cfg=cfg, db=db, repo=repo, session=session, client=client, guilds=guilds,
                                premium=premium, backup=backup)

        # top.gg
        from .topgg import TopGG
        topgg = TopGG(
            token=cfg.topgg_token,
            bot_id=cfg.topgg_bot_id,
            webhook_auth=cfg.topgg_webhook_auth,
            webhook_port=cfg.topgg_webhook_port,
            on_vote=self._on_topgg_vote,
        )
        try:
            await topgg.start()
        except Exception as exc:  # optional feature must never stop the bot
            console.warn(f"top.gg معطّل: {exc}")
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
        digest = hashlib.sha1(",".join([__version__, *names]).encode()).hexdigest()[:12]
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

        console.step("فحص السيرفرات ونقل البيانات القديمة")
        await self._migrate_legacy()
        configured = [g for g in await sv.repo.configured_guilds() if self.get_guild(g) is not None]
        console.ok(f"{len(configured)} سيرفر جاهز للجلب · الباقي ينتظر أمر /setup من أدمن السيرفر")

        console.step("تشغيل مهمة الجلب")
        fetcher = self.get_cog("Fetcher")
        if fetcher is not None:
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

    async def _migrate_legacy(self) -> None:
        """First start after upgrading: the old server keeps its tags, stats and pending reviews."""
        sv, cfg = self.sweetie, self.cfg
        if not cfg.admin_channel_id or await sv.repo.state_get("legacy_migrated") is not None:
            return
        try:
            channel = self.get_channel(cfg.admin_channel_id) or await self.fetch_channel(cfg.admin_channel_id)
            guild_id = channel.guild.id
        except Exception as exc:
            console.warn(f"تعذّر الوصول لقناة الإدارة القديمة {cfg.admin_channel_id}: {exc}")
            return
        if await sv.repo.migrate_legacy(guild_id, channel.id, cfg.webhook_url, cfg.reviewer_role_ids):
            await sv.repo.recover_after_crash()
            sv.guilds.drop(guild_id)
            console.info(f"تم نقل الإعدادات والتاغات القديمة إلى السيرفر {guild_id}")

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
        channel = guild.system_channel
        if sv and channel is not None:
            try:
                await channel.send(t(self.cfg.default_language, "welcome", prefix=self.cfg.prefix))
            except discord.HTTPException:
                pass  # no permission to talk there: the admin can still run /setup

    async def on_guild_remove(self, guild: discord.Guild) -> None:
        sv = self.sweetie
        if sv:
            sv.guilds.drop(guild.id)  # data stays, in case the bot is invited again
        if sv and sv.topgg and sv.topgg.enabled:
            await sv.topgg.post_stats(len(self.guilds))

    async def on_command_error(self, ctx, error) -> None:
        if isinstance(error, commands.CommandNotFound):
            return
        lang = self.cfg.default_language
        if ctx.guild and self.sweetie:
            lang = (await self.sweetie.guilds.get(ctx.guild.id)).lang
        if isinstance(error, commands.CommandInvokeError):
            log.error("command %s failed", ctx.command, exc_info=error.original)
            await ctx.send(t(lang, "err.unexpected"))
        elif isinstance(error, commands.NoPrivateMessage):
            await ctx.send(t(lang, "err.guild_only"))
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