"""Inline local CSS imports before concatenation, preserving their cascade position."""
import re


LOCAL_IMPORT = re.compile(r"@import\s+url\(['\"]?/static/([\w.-]+\.css)(?:\?[^'\"\s)]*)?['\"]?\)\s*([^;{}]*);")


def read_stylesheet(path, static, chain=()):
    if path in chain:
        raise ValueError('Circular stylesheet import: ' + path.name)
    source = path.read_text(encoding='utf-8')

    def include(match):
        content = read_stylesheet(static / match[1], static, chain + (path,))
        media = match[2].strip()
        return '@media ' + media + '{\n' + content + '\n}' if media else content

    return LOCAL_IMPORT.sub(include, source)
