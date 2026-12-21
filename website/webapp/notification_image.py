"""Frozen image snapshots for private notices. No browser, database writes or network."""
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import io
import json
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .condition_reappearance import STOP_REASON

HERE = Path(__file__).parent
MAGIC = 'WY28_PHOTO_V1\n'
EVENTS = {
    'profit': ('止盈停止', '#65e2ac'), 'loss': ('止损停止', '#ff9d9d'),
    'abnormal_stop': ('异常停止', '#ffce82'), 'target': ('目标完成', '#92d5ff'),
    'stopped': ('手动停止', '#e2eaf0'),
}


class ImageNotice(str):
    def __new__(cls, text, fields):
        value = super().__new__(cls, text)
        value.image_fields = fields
        return value


def condition_content(key):
    kinds,values=key.split(':',1)
    return ' '.join(('和' if kind=='sum' else '尾' if kind=='tail' else '')+
                    (value.zfill(2) if kind in ('sum','tail') else value)
                    for kind,value in zip(kinds.split(','),values.split('|'),strict=True))


def encode_notice(text, fields):
    return MAGIC + json.dumps(dict(text=text, fields=fields), ensure_ascii=False, separators=(',', ':'))


def decode_notice(value):
    if not value.startswith(MAGIC):
        return value  # Existing queued plain-text notices retain their delivery behavior.
    data = json.loads(value[len(MAGIC):])
    return ImageNotice(data['text'], data['fields'])


def snapshot_fields(db, event, kind):
    """Read only this account/task; freeze fields before adding to the outbox."""
    run = db.execute('SELECT settings FROM web_task_runs WHERE task_id=? AND run_id=?',
                     (event['task_id'], event['run_id'])).fetchone()
    config = json.loads(run[0]).get('combination', {}) if run else {}
    if not config:
        saved = db.execute('SELECT value FROM config WHERE key=?', ('task_config:'+str(event['task_id']),)).fetchone()
        config = json.loads(saved[0]).get('combination', {}) if saved else {}
    key = config.get('key')
    number = content = odds = '—'
    if key:
        from .condition_universe import universe
        from .zhima_catalog import conditions, historical_conditions
        from .tail_catalog import conditions as historical_tails
        from .combination_execution import registry
        number = registry().get(key, '—')
        content = condition_content(key)
        definition = universe.get(key) or conditions().get(key) or historical_conditions().get(key) or historical_tails().get(key)
        if definition:
            odds = format(definition['odds'], '.8g')
    # Match the task-card definition: lifetime local periods and virtual P&L,
    # excluding historical Telegram wagers and other tasks/accounts. The event
    # ID boundary prevents a newer run from adding future periods to this stop.
    boundary = db.execute('SELECT coalesce(max(order_id),0) FROM web_execution_events '
                          'WHERE task_id=? AND id<=?', (event['task_id'], event['id'])).fetchone()[0]
    totals = db.execute("SELECT count(DISTINCT issue),coalesce(sum(pnl),0) FROM web_task_orders "
        "WHERE task_id=? AND id<=? AND account_id='website-simulation' AND chat_id='local' "
        "AND delivery='LOCAL' AND acceptance='ACCEPTED' AND amount>0", (event['task_id'], boundary)).fetchone()
    return dict(kind=kind, number=number, content=content, odds=odds,
        periods=str(totals[0])+'期', pnl=f'{totals[1]/100:+,.2f} 元',
        time=datetime.fromtimestamp(event['observed_at'], timezone(timedelta(hours=8))).strftime('%m-%d %H:%M:%S'),
        reason=STOP_REASON if event['detail'] == STOP_REASON else '')


@lru_cache(maxsize=64)
def font(size, bold=False):
    windows = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts'
    candidates = [windows / ('msyhbd.ttc' if bold else 'msyh.ttc'),
                  Path('/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc')]
    for path in candidates:
        if path.is_file():
            return ImageFont.truetype(str(path), size)
    raise RuntimeError('A Chinese notification font is required')


def render_notice(fields):
    """Selected layout 2: six individually bordered cards, P&L at the bottom."""
    scale = 2
    with Image.open(HERE / 'notification_assets/sea.webp') as photo:
        image = ImageOps.fit(photo.convert('RGB'), (1440, 1280), method=Image.Resampling.LANCZOS)
    image = Image.blend(image, Image.new('RGB', image.size, '#103a4e'), .59)
    overlay = Image.new('RGBA', image.size); pen = ImageDraw.Draw(overlay)
    def rect(box, radius=0, fill=(16,54,71,38), stroke=(240,248,251,204), width=4):
        pen.rounded_rectangle(tuple(int(v*scale) for v in box), radius=int(radius*scale), fill=fill, outline=stroke, width=width)
    def text(x,y,value,size=19,bold=False,color='#e0edf2',max_width=620):
        value=str(value)
        chosen=font(size*scale,bold)
        while pen.textlength(value,font=chosen)>max_width*scale and size>12:
            size-=1;chosen=font(size*scale,bold)
        pen.text((int(x*scale),int(y*scale)),value,font=chosen,anchor='ms',fill=color)
    title,color=EVENTS[fields['kind']]
    rect((254,16,466,64),24,(16,52,67,217),(240,248,251,153),3)
    pen.ellipse((557,67,583,93),fill=color)
    text(375,50,title,26,True,'#ffffff',170)
    if fields.get('reason'):
        text(360,90,fields['reason'],21,False,'#ffe2b3',664)
    def card(x,y,w,h,label,value,size):
        rect((x,y,x+w,y+h),14)
        text(x+w/2,y+h*.33,label,19,max_width=w-24)
        text(x+w/2,y+h*.74,value,size,True,'#ffffff',w-24)
    card(28,112,664,96,'条件编号',fields['number'],34)
    card(28,222,325,116,'内容',fields['content'],45)
    card(367,222,325,116,'投注期数',fields['periods'],38)
    card(28,352,325,116,'赔率',fields['odds'],38)
    card(367,352,325,116,'时间',fields['time'],27)
    card(28,482,664,130,'累计盈亏',fields['pnl'],48)
    image=Image.alpha_composite(image.convert('RGBA'),overlay).convert('RGB')
    output=io.BytesIO();image.save(output,format='PNG')
    return output.getvalue()
