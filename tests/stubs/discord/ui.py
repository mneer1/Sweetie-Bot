import functools


class Item:
    disabled = False


class Button(Item):
    def __init__(self, *, label=None, style=None, custom_id=None, url=None):
        self.label, self.style, self.custom_id, self.url = label, style, custom_id, url
        self.disabled = False


class View:
    def __init__(self, *, timeout=180):
        self.timeout = timeout
        self.children = []
        for name in sorted(dir(type(self))):
            fn = getattr(type(self), name, None)
            meta = getattr(fn, "__button_meta__", None)
            if meta:
                btn = Button(**meta)
                btn.callback = functools.partial(fn, self)
                setattr(self, name, btn)
                self.children.append(btn)

    def add_item(self, item):
        self.children.append(item)


def button(*, label=None, style=None, custom_id=None):
    def deco(fn):
        fn.__button_meta__ = {"label": label, "style": style, "custom_id": custom_id}
        return fn

    return deco
