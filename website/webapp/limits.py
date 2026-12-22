"""Shared input limits; existing stored values are never rewritten by validation."""
import unicodedata

import regex

NICKNAME_MAX = 8
ALGORITHM_NAME_MAX = 6
SCHEME_NAME_MAX = 6
REMARK_MAX = 50
PASSWORD_MIN = 10
PASSWORD_MAX = 64
RUNNING_TASK_MAX = 20
SAVED_SCHEME_MAX = 50


def text_length(value):
    return len(regex.findall(r'\X', value))


def clean_text(value, label, maximum, *, required=True):
    if not isinstance(value, str) or len(value) > 4096:
        raise ValueError(f'{label}格式不正确')
    # Control/format characters include newlines, zero-width spaces and bidi marks.
    # A ZWJ is only accepted within a joined emoji, not as invisible name padding.
    for cluster in regex.findall(r'\X', value):
        emoji_count = len(regex.findall(r'\p{Extended_Pictographic}', cluster))
        for char in cluster:
            category = unicodedata.category(char)
            emoji_part = (char == '\u200d' and emoji_count >= 2) or (
                char in ('\ufe0e', '\ufe0f') and (emoji_count > 0 or '\u20e3' in cluster))
            if (category in ('Cc', 'Cf', 'Cs') or regex.fullmatch(r'\p{Default_Ignorable_Code_Point}', char)) and not emoji_part:
                raise ValueError(f'{label}不能包含换行、控制或不可见字符')
        if not any(unicodedata.category(c)[0] in 'LNPSZ' for c in cluster):
            raise ValueError(f'{label}不能只包含不可见字符')
    value = unicodedata.normalize('NFC', value).strip()
    if not (1 if required else 0) <= text_length(value) <= maximum:
        raise ValueError(f'{label}需要1～{maximum}个字' if required else f'{label}最多{maximum}个字')
    return value


def nickname(value):
    return clean_text(value, '昵称', NICKNAME_MAX)


def algorithm_name(value):
    return clean_text(value, '算法名称', ALGORITHM_NAME_MAX)


def scheme_name(value):
    return clean_text(value, '方案名称', SCHEME_NAME_MAX)


def remark(value):
    return clean_text(value, '备注', REMARK_MAX, required=False)


def password(value):
    if not isinstance(value, str) or len(value) > 256 or not PASSWORD_MIN <= text_length(value) <= PASSWORD_MAX:
        raise ValueError('登录密码需要10～64个字符')
    # Validate characters without stripping or normalizing the actual password.
    clean_text(value, '登录密码', PASSWORD_MAX)
    if value != value.strip():
        raise ValueError('登录密码不能以空格开头或结尾')
    return value
