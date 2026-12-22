"""Cut the Chinese web fonts down to the characters the site can show.

usage: python website/release/tools/subset_fonts.py      (needs: pip install fonttools brotli)

release/fonts/ holds the complete fonts (4.6 MB); webapp/web/noto-ui-<weight>.woff2 are the subsets that are served.
Run it again after adding text with new characters; tests/test_web_client.py fails until that is done.
Anything outside the set, such as a nickname, falls back to the system's Chinese font.
"""
from pathlib import Path

from fontTools import subset

SITE = Path(__file__).resolve().parents[2]
FULL, WEB = SITE / 'release/fonts', SITE / 'webapp/web'


def characters():
    """Page text, plus everything in the server sources: error messages are shown in the page."""
    sources = [*WEB.glob('*.js'), WEB / 'index.html', *(SITE / 'webapp').glob('*.py'), *(SITE / 'app').rglob('*.py')]
    text = ''.join(p.read_text(encoding='utf-8-sig') for p in sources)
    return {c for c in text if c > '~'} | set(map(chr, range(32, 127)))


def main():
    wanted = characters()
    for source in sorted(FULL.glob('*.woff2')):
        weight = source.stem.split('-')[-2]
        options = subset.Options(flavor='woff2', layout_features=['*'])
        font = subset.load_font(source, options)
        cutter = subset.Subsetter(options)
        cutter.populate(unicodes=[ord(c) for c in wanted])
        cutter.subset(font)
        target = WEB / f'noto-ui-{weight}.woff2'
        subset.save_font(font, target, options)
        print(target.name, target.stat().st_size)


if __name__ == '__main__':
    main()
