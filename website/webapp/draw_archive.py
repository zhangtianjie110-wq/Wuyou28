"""Validate the immutable draw archive used by condition statistics."""
from array import array
from functools import lru_cache
import hashlib
import re
import sys

@lru_cache(maxsize=2)
def archive(path, digest, last):
    raw = path.read_bytes()
    if len(raw) != last*2 or hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError('长遗漏观察历史校验失败')
    values = array('H'); values.frombytes(raw)
    if sys.byteorder != 'little': values.byteswap()
    # Native character validation keeps the full 0..999 check off a
    # per-draw Python loop; surrogatepass also rejects malformed code units.
    if re.search(r'[^\u0000-\u03e7]',raw.decode('utf-16-le',errors='surrogatepass')):
        raise ValueError('长遗漏观察开奖格式无效')
    return values

