"""Frozen sum/pattern selections with stable decoding of historical routes.

Market limits and rounding belong to execution. No account data is modified.
"""
from collections.abc import Mapping
from fractions import Fraction
from functools import cached_property, lru_cache
from copy import deepcopy
import hashlib
import json
from pathlib import Path

VERSION = 'sum-two-three-1000-20000-20261211'
MIN_ODDS, MAX_ODDS = 1000, 20000
SUM_RATES = (1000000,316000,160000,97000,64500,46000,35000,27000,22000,18000,15600,14300,13500,13200)
FAMILIES = {
    'sum': dict(name='和值', prefix='H', options=tuple(('sum',str(i)) for i in range(28))),
    'pattern': dict(name='形态', prefix='X', options=tuple(('pattern',v) for v in ('对子','顺子','豹子'))),
    'triple': dict(name='三中三单关', prefix='S', options=tuple(('triple',f'{i:03d}') for i in range(1000))),
    'double': dict(name='二中二单关', prefix='D', options=tuple((kind,f'{i:02d}') for kind in ('ab','ac','bc') for i in range(100))),
}
ACTIVE_FAMILIES = {'sum':dict(name='和值串投')}
RETIRED_NOTICE = '仅保留实际赔率1000～20000倍的和值二串、三串条件；有序且允许重复，旧条件历史记录保留。'


def rate(kind,value):
    if kind=='sum':return SUM_RATES[min(int(value),27-int(value))]
    if kind=='triple':return 928000
    if kind in ('ab','ac','bc'):return 93000
    if kind=='pattern':return {'对子':3600,'顺子':20000,'豹子':99000}[value]
    if kind in ('p0','p1','p2'):return 9980
    if kind in ('size','parity'):return 1990
    if kind=='shape':return 4320 if value in ('大单','小双') else 3710
    from .catalog1086 import price
    return price(kind,value)


def identify(types,seq):
    pairs=tuple(zip(types,seq,strict=True))
    if pairs:
        for family,spec in FAMILIES.items():
            if all(pair in spec['options'] for pair in pairs):return family
    raise ValueError('仅支持和值、形态独立串投及定位波胆单关')


@lru_cache(maxsize=1)
def legacy_numbers():
    source=(Path(__file__).parent/'combination_assets/combination-ids.js').read_text(encoding='utf-8')
    keys=json.loads(source.split('const keys=',1)[1].split(';',1)[0])
    return {key:'S'+str(index+1).zfill(4) for index,key in enumerate(keys)}


def number(types,seq):
    if identify(types,seq)=='double':
        if len(types)!=1:raise ValueError('二中二仅支持单关')
        return 'D'+str(FAMILIES['double']['options'].index((types[0],seq[0]))+1).zfill(4)
    if identify(types,seq)=='triple':
        if len(types)!=1:raise ValueError('三中三仅支持单关')
        return legacy_numbers()['triple:'+seq[0]]
    spec=FAMILIES[identify(types,seq)];value=1
    for pair in zip(types,seq,strict=True):value=value*len(spec['options'])+spec['options'].index(pair)
    return spec['prefix']+str(value)


@lru_cache(maxsize=4096)
def probability(kind,value):
    if kind=='triple':return .001
    if kind in ('ab','ac','bc'):return .01
    from .combination_runtime import features
    return sum(features((0,'',f'{a}+{b}+{c}',a+b+c))[kind]==value
               for a in range(10) for b in range(10) for c in range(10))/1000


@lru_cache(maxsize=1)
def all_configurations():
    result={}
    def visit(family,pairs=(),product=Fraction(1),theory=1.0):
        for option in FAMILIES[family]['options']:
            odds=product*Fraction(rate(*option),1000)
            if odds>20000:continue  # Historical sum/pattern identifiers.
            current=pairs+(option,);p=theory*probability(*option)
            if odds>=200:
                types=[t for t,_ in current];seq=[v for _,v in current]
                key=','.join(types)+':'+ '|'.join(seq)
                result[key]=dict(key=key,types=types,seq=seq,label=' → '.join(seq),family=family,
                    category=FAMILIES[family]['name'],number=number(types,seq),odds=float(odds),
                    highOdds=float(odds),theory=p)
            visit(family,current,odds,p)
    for family in ('sum','pattern'):visit(family)
    # New sums have exactly two legs and no odds ceiling. Keep every former
    # H/X route above decodable for saved tasks and outstanding orders.
    for a in range(28):
        for b in range(28):
            types=['sum','sum'];seq=[str(a),str(b)];key='sum,sum:'+ '|'.join(seq)
            odds=Fraction(rate('sum',str(a))*rate('sum',str(b)),1000000)
            result[key]=dict(key=key,types=types,seq=seq,label=' → '.join(seq),family='sum',
                category='和值',number=number(types,seq),odds=float(odds),highOdds=float(odds),
                theory=probability('sum',str(a))*probability('sum',str(b)))
    triples=[dict(key='triple:'+value,number=number(['triple'],[value]),types=['triple'],seq=[value],odds=928)
             for _,value in FAMILIES['triple']['options']]
    doubles=[dict(key=kind+':'+value,number=number([kind],[value]),types=[kind],seq=[value],odds=93)
             for kind,value in FAMILIES['double']['options']]
    for row in legacy_selection()['sums']['conditions']+legacy_selection()['patterns']['conditions']+triples+doubles:
        types,seq=row['types'],row['seq'];odds=Fraction(1);theory=1.0
        for kind,value in zip(types,seq,strict=True):
            odds*=Fraction(rate(kind,value),1000);theory*=probability(kind,value)
        assert number(types,seq)==row['number'] and float(odds)==row['odds']
        family=identify(types,seq)
        result[row['key']]=dict(row,label='ABC'+seq[0] if family=='triple' else types[0].upper()+seq[0] if family=='double' else ' → '.join(seq),family=family,category=FAMILIES[family]['name'],
                               highOdds=float(odds),theory=theory)
    for row in selection()['conditions']:
        odds=Fraction(1);theory=1.0
        for kind,value in zip(row['types'],row['seq'],strict=True):
            odds*=Fraction(rate(kind,value),1000);theory*=probability(kind,value)
        if abs(float(odds)-row['odds'])>1e-8:raise ValueError('精选条件赔率校验失败')
        result[row['key']]=dict(row,highOdds=float(odds),theory=theory)
    return result


@lru_cache(maxsize=1)
def legacy_selection():
    return json.loads(Path(__file__).with_name('condition_legacy_selection.json').read_text(encoding='utf-8'))


@lru_cache(maxsize=1)
def selection():
    return json.loads(Path(__file__).with_name('condition_selection.json').read_text(encoding='utf-8'))


@lru_cache(maxsize=1)
def configurations():
    # Compatibility definitions only: saved tasks/orders still need their
    # original prices and identifiers. Never expose these as active selections.
    all_configs=all_configurations()
    return {r['key']:all_configs[r['key']] for r in selection()['conditions']}


def config(key):
    if not isinstance(key,str) or len(key)>200:raise KeyError(key)
    return active_configurations()[key]


@lru_cache(maxsize=1)
def active_configurations():
    from .zhima_catalog import sum_conditions
    return sum_conditions()


def count(family):
    return sum(c['family']==family for c in active_configurations().values())


@lru_cache(maxsize=1)
def numbers():
    return {c['number']:key for key,c in active_configurations().items()}


def key_for_number(value):return numbers().get(value)


def historical_digit_number(key):
    """Decode saved digit task names only; never register them as active conditions."""
    if not isinstance(key,str) or len(key)>200 or key.count(':')!=1:return None
    kinds,values=key.split(':');types,seq=kinds.split(','),values.split('|')
    if (len(types) not in (3,4) or len(types)!=len(seq) or types[0] not in ('p0','p1','p2')
            or any(t!=types[0] for t in types) or any(v not in '0123456789' or len(v)!=1 for v in seq)):
        return None
    offset=int(types[0][1])*11000+(1000 if len(seq)==4 else 0)+int(''.join(seq))
    return f'S{offset+1:05d}'


def historical_catalog_number(key):
    """Decode former published IDs without making their routes selectable."""
    if not isinstance(key, str) or len(key) > 200 or key.count(':') != 1:
        return None
    from .zhima_catalog import historical_conditions, conditions
    from .tail_catalog import conditions as tails
    old = active_configurations().get(key) or conditions().get(key) or historical_conditions().get(key) or tails().get(key)
    if old:
        return old['number']
    kinds, values = key.split(':')
    seq = values.split('|')
    if (kinds == 'tail,tail,tail,tail' and len(seq) == 4
            and all(len(v) == 1 and v in '0123456789' for v in seq)):
        return f'W{int("".join(seq)) + 1:05d}'
    return None


class Universe(Mapping):
    def __getitem__(self,key):return config(key)
    def __len__(self):return len(active_configurations())
    def __iter__(self):return iter(active_configurations())
    def __contains__(self,key):return isinstance(key,str) and key in active_configurations()
    def page(self,offset=0,limit=25,category='all',sort='',direction='desc'):
        if category not in ('all',*ACTIVE_FAMILIES):raise ValueError('仅支持和值和尾数分类')
        result=[c for c in self.values() if category=='all' or c['family']==category]
        if sort=='odds':result.sort(key=lambda c:c['odds'],reverse=direction=='desc')
        return result[offset:offset+limit]
    @cached_property
    def _metadata(self):
        configs=active_configurations()
        return dict(version=VERSION,total=len(self),minimumOdds=min(c['odds'] for c in self.values()),
                    maximumOdds=max(c['odds'] for c in self.values()),
                    selection=dict(source='zhima',legs=[2,3],counts={str(legs):sum(len(c['seq'])==legs for c in configs.values()) for legs in (2,3)},allowRepeated=True,bothDirections=True,offsets='continuous',minimumOddsInclusive=MIN_ODDS,maximumOddsInclusive=MAX_ODDS),
                    oddsBasis='actual-product',categories=[dict(id=f,**spec,count=count(f)) for f,spec in ACTIVE_FAMILIES.items()],
                    paginated=True,analysisOnly=True,recordNote=RETIRED_NOTICE)

    def metadata(self):
        # Definitions are frozen for this process. Each caller still owns its
        # response, including nested category and selection dictionaries.
        return deepcopy(self._metadata)


universe=Universe()
from .zhima_catalog import HALF_SUM_RATES, HIGH_SUMS
SIGNATURE=hashlib.sha256(json.dumps(dict(version=VERSION,rates=SUM_RATES,standardRates=HALF_SUM_RATES,legs=[2,3]),
                                  ensure_ascii=False,sort_keys=True).encode()).hexdigest()
