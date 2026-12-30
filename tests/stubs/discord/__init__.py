"""Minimal discord.py stub: just enough surface to import and exercise the bot offline."""
from . import app_commands, ui  # noqa: F401
from . import ext  # noqa: F401


class Color:
    def __init__(self, value=0):
        self.value = value

    @classmethod
    def _make(cls, v):
        return cls(v)

    orange = classmethod(lambda cls: cls(1))
    green = classmethod(lambda cls: cls(2))
    red = classmethod(lambda cls: cls(3))
    blue = classmethod(lambda cls: cls(4))
    gold = classmethod(lambda cls: cls(5))
    blurple = classmethod(lambda cls: cls(6))
    dark_grey = classmethod(lambda cls: cls(7))


class Embed:
    def __init__(self, title=None, description=None, url=None, color=None):
        self.title, self.description, self.url, self.color = title, description, url, color
        self.fields, self.image, self.footer = [], None, None

    def add_field(self, *, name, value, inline=True):
        self.fields.append((name, str(value), inline))
        return self

    def set_image(self, *, url):
        self.image = url
        return self

    def set_footer(self, *, text):
        self.footer = text
        return self

    def copy(self):
        e = Embed(self.title, self.description, self.url, self.color)
        e.fields, e.image, e.footer = list(self.fields), self.image, self.footer
        return e


class ButtonStyle:
    green, red, link, primary = "green", "red", "link", "primary"


class Intents:
    def __init__(self):
        self.message_content = False

    @classmethod
    def default(cls):
        return cls()


class AllowedMentions:
    @classmethod
    def none(cls):
        return cls()


class DiscordException(Exception):
    pass


class HTTPException(DiscordException):
    pass


class Forbidden(HTTPException):
    pass


class NotFound(HTTPException):
    pass


class LoginFailure(DiscordException):
    pass


class PrivilegedIntentsRequired(DiscordException):
    pass


class Interaction:
    pass


class Message:
    pass


class Member:
    pass


class Role:
    pass


class TextChannel:
    pass


class SelectOption:
    def __init__(self, **kw):
        pass


class Webhook:
    sent: list = []
    fail_with = None
    valid = True

    def __init__(self, url):
        self.url = url

    @classmethod
    def from_url(cls, url, *, session=None):
        if "/api/webhooks/" not in url:
            raise ValueError("Invalid webhook URL given.")
        return cls(url)

    async def send(self, **kw):
        if Webhook.fail_with:
            raise Webhook.fail_with
        Webhook.sent.append(kw)

    async def fetch(self):
        if not Webhook.valid:
            raise NotFound("unknown webhook")
        return self
