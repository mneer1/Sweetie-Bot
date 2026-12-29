import importlib
from types import SimpleNamespace


class CommandError(Exception):
    pass


class CommandNotFound(CommandError):
    pass


class CommandInvokeError(CommandError):
    def __init__(self, original=None):
        self.original = original


class CheckFailure(CommandError):
    pass


class MissingPermissions(CheckFailure):
    pass


class UserInputError(CommandError):
    pass


class MissingRequiredArgument(UserInputError):
    pass


class BadArgument(UserInputError):
    pass


class CommandOnCooldown(CommandError):
    retry_after = 3.0


class BucketType:
    user = 1


class Cog:
    @staticmethod
    def listener(*a, **k):
        return lambda f: f


def command(name=None, **kw):
    def deco(fn):
        fn.__command_name__ = name or fn.__name__
        return fn

    return deco


def hybrid_command(name=None, description=None, **kw):
    def deco(fn):
        fn.__command_name__ = name or fn.__name__
        fn.__command_desc__ = description
        return fn

    return deco


def has_permissions(**kw):
    return lambda fn: fn


def cooldown(*a, **k):
    return lambda fn: fn


class _Tree:
    def __init__(self):
        self.names, self.synced = [], 0

    def get_commands(self):
        return [SimpleNamespace(name=n) for n in self.names]

    async def sync(self):
        self.synced += 1
        return self.get_commands()


class Bot:
    def __init__(self, command_prefix=None, intents=None, allowed_mentions=None, **kw):
        self.command_prefix, self.intents = command_prefix, intents
        self.cogs, self.views, self.user = {}, [], "SweetieTest#0001"
        self.guilds, self.latency, self.channels = [], 0.042, {}
        self.tree = _Tree()

    async def add_cog(self, cog):
        self.cogs[type(cog).__name__] = cog
        for attr in dir(type(cog)):
            fn = getattr(type(cog), attr, None)
            if hasattr(fn, "__command_name__"):
                self.tree.names.append(fn.__command_name__)

    def get_cog(self, name):
        return self.cogs.get(name)

    async def load_extension(self, name):
        await importlib.import_module(name).setup(self)

    def add_view(self, view):
        self.views.append(view)

    def get_channel(self, cid):
        return self.channels.get(cid)

    async def fetch_channel(self, cid):
        return self.channels[cid]

    async def close(self):
        pass
