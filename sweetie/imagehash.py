"""Perceptual hash (dHash) of rejected images, so the same picture is never queued again.
Needs Pillow; without it the feature switches itself off and the bot keeps working."""
from __future__ import annotations

import io

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None


def available() -> bool:
    return Image is not None


def dhash_bytes(data: bytes) -> int | None:
    """64-bit difference hash of an image given as bytes. None if it cannot be decoded."""
    if Image is None:
        return None
    try:
        with Image.open(io.BytesIO(data)) as im:
            im = im.convert("L").resize((9, 8))
            px = list(im.getdata())
    except Exception:
        return None
    value = 0
    for row in range(8):
        base = row * 9
        for col in range(8):
            value = (value << 1) | (1 if px[base + col] > px[base + col + 1] else 0)
    return value


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


class HashIndex:
    def __init__(self, max_items: int = 20000) -> None:
        self.max_items = max_items
        self._items: list[int] = []

    @property
    def enabled(self) -> bool:
        return available()

    def __len__(self) -> int:
        return len(self._items)

    def load(self, values: list[int]) -> None:
        self._items = list(values)[-self.max_items:]

    def add(self, value: int) -> None:
        if value not in self._items:
            self._items.append(value)
            if len(self._items) > self.max_items:
                self._items.pop(0)

    def find(self, value: int, max_distance: int) -> int | None:
        for item in self._items:
            if hamming(item, value) <= max_distance:
                return item
        return None
