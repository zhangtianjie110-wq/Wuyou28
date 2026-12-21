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
    def _image(code):
        canvas = Image.new('RGB', (240, 104), '#ffffff')
        draw = ImageDraw.Draw(canvas)
        font = None
        for candidate in ('C:/Windows/Fonts/timesbd.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf'):
            if Path(candidate).is_file():
                font = ImageFont.truetype(candidate, 52)
                break
        font = font or ImageFont.load_default(size=52)
        text = code.replace(' + ', '  +  ')
        left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
        draw.text(((canvas.width-right+left)/2-left, (canvas.height-bottom+top)/2-top),
                  text, font=font, fill='#161616')
        output = io.BytesIO()
        canvas.save(output, format='PNG')
        return output.getvalue()
