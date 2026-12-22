"""Short-lived, browser-bound arithmetic image challenges for authentication."""
import base64
from collections import OrderedDict, deque
import hashlib
import hmac
import io
from pathlib import Path
import secrets
import threading
import time

from PIL import Image, ImageDraw, ImageFont


class CaptchaLimit(ValueError):
    pass


class Captchas:
    ttl = 300
    capacity = 2048

    def __init__(self):
        self._key = secrets.token_bytes(32)
        self._items = OrderedDict()
        self._rates = OrderedDict()
        self._lock = threading.Lock()

    def _new_code(self):
        return f'{secrets.randbelow(9)+1} + {secrets.randbelow(9)+1}'

    def _hash(self, value):
        return hmac.new(self._key, value.encode(), hashlib.sha256).digest()

    def issue(self, browser, ip, purpose):
        now = time.monotonic()
        with self._lock:
            for identity, item in list(self._items.items()):
                if item[0] <= now:
                    del self._items[identity]
            address = self._hash(ip)
            attempts = self._rates.setdefault(address, deque())
            self._rates.move_to_end(address)
            while attempts and attempts[0] <= now-60:
                attempts.popleft()
            if len(attempts) >= 30:
                raise CaptchaLimit('验证码刷新过于频繁，请稍后再试')
            attempts.append(now)
            while len(self._rates) > self.capacity:
                self._rates.popitem(last=False)
            binding = self._hash(browser)
            # Refreshing invalidates the previous image for this form/browser.
            for identity, item in list(self._items.items()):
                if item[1] == binding and item[2] == purpose:
                    del self._items[identity]
            code, identity = self._new_code(), secrets.token_urlsafe(24)
            left, right = code.split(' + ')
            answer = str(int(left)+int(right))
            self._items[identity] = (now+self.ttl, binding, purpose, self._hash(answer))
            while len(self._items) > self.capacity:
                self._items.popitem(last=False)
        return {'id':identity, 'image':'data:image/png;base64,'+base64.b64encode(self._image(code)).decode(),
                'expires_in':self.ttl}

    def verify(self, browser, identity, code, purpose):
        with self._lock:
            item = self._items.get(identity)
            if item is None or not hmac.compare_digest(item[1], self._hash(browser)):
                raise ValueError('验证码无效或已过期，请换一张重试')
            del self._items[identity]
            if item[0] <= time.monotonic() or item[2] != purpose or not hmac.compare_digest(item[3], self._hash(code.strip())):
                raise ValueError('验证码不正确或已过期，请换一张重试')

    @staticmethod
    def _font(size):
        for candidate in ('C:/Windows/Fonts/timesbd.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf'):
            if Path(candidate).is_file():
                return ImageFont.truetype(candidate, size)
        return ImageFont.load_default(size=size)

    @classmethod
    def _image(cls, code):
        # Each character is drawn on its own tile, tilted and shifted at
        # random, then crossed by curves and speckles in the ink colour, so a
        # plain OCR pass no longer reads the sum off a clean white image.
        rand = secrets.SystemRandom()
        canvas = Image.new('RGB', (240, 104), '#ffffff')
        draw = ImageDraw.Draw(canvas)
        for _ in range(260):
            x, y = rand.randrange(canvas.width), rand.randrange(canvas.height)
            shade = rand.randrange(120, 220)
            draw.point((x, y), fill=(shade, shade, shade))
        chars = [c for c in code.replace(' ', '')]
        font = cls._font(52)
        tiles = []
        for char in chars:
            left, top, right, bottom = draw.textbbox((0, 0), char, font=font)
            tile = Image.new('L', (right - left + 16, bottom - top + 16), 0)
            ImageDraw.Draw(tile).text((8 - left, 8 - top), char, font=font, fill=255)
            tiles.append(tile.rotate(rand.uniform(-28, 28), resample=Image.BICUBIC, expand=True))
        gap = 14
        width = sum(t.width for t in tiles) + gap * (len(tiles) - 1)
        x = max(4, (canvas.width - width) // 2 + rand.randint(-12, 12))
        for tile in tiles:
            y = (canvas.height - tile.height) // 2 + rand.randint(-12, 12)
            canvas.paste((22, 22, 22), (x, y), tile)
            x += tile.width + gap
        for _ in range(3):
            points = [(rand.randint(-10, 20), rand.randint(10, 94))]
            for step in range(1, 5):
                points.append((step * 62 + rand.randint(-15, 15), rand.randint(10, 94)))
            draw.line(points, fill=(40, 40, 40), width=rand.choice((2, 3)), joint='curve')
        output = io.BytesIO()
        canvas.save(output, format='PNG')
        return output.getvalue()
