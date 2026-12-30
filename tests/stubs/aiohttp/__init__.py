"""Minimal aiohttp stub for offline tests."""


class ClientError(Exception):
    pass


class ClientTimeout:
    def __init__(self, total=None):
        self.total = total


class _Ctx:
    def __init__(self, resp):
        self.resp = resp

    async def __aenter__(self):
        return self.resp

    async def __aexit__(self, *exc):
        return False


class ClientSession:
    handler = None  # tests assign: handler(url, kwargs) -> response object

    def __init__(self, *a, **k):
        self.closed = False

    def get(self, url, **kw):
        return _Ctx(ClientSession.handler(url, kw))

    async def close(self):
        self.closed = True

from . import web  # noqa: E402,F401
