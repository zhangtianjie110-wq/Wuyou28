"""Validate and normalize a website account's uploaded avatar."""
import base64
import binascii
import io
import re
import warnings

from PIL import Image, ImageOps


def normalize_avatar(value):
    if value == '':
        return ''
    match = re.fullmatch(r'data:image/(?:png|jpeg|webp);base64,([A-Za-z0-9+/=]+)', value)
    if not match or len(value) > 180000:
        raise ValueError('请选择有效的 JPG、PNG 或 WebP 头像')
    try:
        raw = base64.b64decode(match[1], validate=True)
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw)) as source:
                if source.format not in ('JPEG', 'PNG', 'WEBP') or max(source.size) > 4096:
                    raise ValueError()
                source.load()
                rgba = ImageOps.fit(ImageOps.exif_transpose(source).convert('RGBA'), (256, 256),
                                    method=Image.Resampling.LANCZOS)
                image = Image.new('RGB', rgba.size, 'white')
                image.paste(rgba, mask=rgba.getchannel('A'))
                output = io.BytesIO()
                image.save(output, format='JPEG', quality=88)
        return 'data:image/jpeg;base64,'+base64.b64encode(output.getvalue()).decode('ascii')
    except (ValueError, OSError, binascii.Error, Image.DecompressionBombWarning, Image.DecompressionBombError):
        raise ValueError('头像无法读取，请重新选择 JPG、PNG 或 WebP 图片') from None
