import json
import tempfile
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import _setup  # noqa: F401
from sweetie.config import Config


def make_cfg(**over):
    import os

    for k in list(os.environ):
        if k.startswith("MYSQL"):
            del os.environ[k]
    tmp = tempfile.mkdtemp()
    os.environ["SQLITE_PATH"] = f"{tmp}/t.db"
    os.environ["DISCORD_BOT_TOKEN"] = "x"
    os.environ["WEBHOOK_URL"] = "https://discord.com/api/webhooks/1/abc"
    os.environ["DELAY_MINUTES"] = "0"
    os.environ["MIN_TAGS"] = "2"
    cfg = Config.load()
    if over:
        from dataclasses import replace

        cfg = replace(cfg, **over)
    return cfg


def iso(minutes_ago=60):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_img(i, tags=("safe", "twilight sparkle", "pony"), age=60, **kw):
    img = {"id": i, "tags": list(tags), "created_at": iso(age), "uploader": "bob", "description": "hi",
           "score": 10, "upvotes": 12, "faves": 3, "format": "png", "width": 10, "height": 10,
           "view_url": f"https://x/{i}.png", "representations": {"large": f"https://x/l{i}.png", "thumb": f"https://x/t{i}.png"}}
    img.update(kw)
    return img


class FakeResp:
    def __init__(self, status=200, body=b"", ctype="application/json", headers=None):
        self.status = status
        self._body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.headers = {"Content-Type": ctype, **(headers or {})}
        self.content_length = len(self._body)

    async def read(self):
        return self._body


class _Ctx:
    def __init__(self, r):
        self.r = r

    async def __aenter__(self):
        if isinstance(self.r, Exception):
            raise self.r
        return self.r

    async def __aexit__(self, *a):
        return False


class FakeSession:
    """Returns queued responses in order; records requests."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kw):
        self.calls.append((url, kw.get("params")))
        return _Ctx(self.responses.pop(0))


async def no_sleep(_):
    return None


class SiteSession:
    """Emulates the Derpibooru API: search (id.gt:, sort, paging) and /images/<id>."""

    def __init__(self, images):
        self.images = {i["id"]: i for i in images}
        self.queries = []
        self.block = None  # set to a FakeResp to simulate blocking

    def add(self, img):
        self.images[img["id"]] = img

    def get(self, url, **kw):
        if self.block is not None:
            return _Ctx(self.block)
        params = kw.get("params") or {}
        if "/search/images" in url:
            q = params["q"]
            self.queries.append(q)
            gt = 0
            for part in q.split(","):
                if part.startswith("id.gt:"):
                    gt = int(part[6:])
            rows = sorted((i for i in self.images.values() if i["id"] > gt), key=lambda i: i["id"],
                          reverse=params.get("sd") == "desc")
            per = int(params.get("per_page", 50))
            page = int(params.get("page", 1))
            return _Ctx(FakeResp(body={"images": rows[(page - 1) * per: page * per], "total": len(rows)}))
        iid = int(url.rsplit("/", 1)[1])
        if iid in self.images:
            return _Ctx(FakeResp(body={"image": self.images[iid]}))
        return _Ctx(FakeResp(404, b"{}"))


class FakeGuildServices:
    """One server's state for tests that drive the pipeline and buttons directly."""

    guild_id = 1
    publish_channel_id = None

    def __init__(self, **kw):
        self.__dict__.update(kw)

        async def get(guild_id):
            return self

        self.guilds = SimpleNamespace(get=get)

    webhook_url = "https://discord.com/api/webhooks/1/abc"
    has_destination = True
