"""Exact candidate completions with bounded local alignment proofs.

SQL filters necessary leg matches. A candidate counts only when every possible
incoming path proves the same start; unresolved alignment uses the original
full replay. This module never writes to a database.
"""

def _aligned(matches,rows,initial):
    states=initial
    for issue,number in rows:
        advanced=set()
        for leg,start in states:
            if leg==0:start=issue
            leg=leg+1 if number in matches[leg] else 0
            if leg==len(matches):leg=0
            advanced.add((leg,start))
        states=advanced
    return states


def _expand_alignment(db,matches,state,right,*,leg_only=False):
    """Resolve a rare ambiguous eight-draw boundary using at most 256 draws.

    Extra history proves alignment; it never assumes a reset at the left edge.
    Persistently repetitive data still uses the original complete replay.
    """
    after=state['last'][0]
    for span in (16,32,64,128,256):
        left=max(after+1,right-span+1)
        rows=list(db.execute('SELECT issue,number FROM occurrence_draws WHERE issue BETWEEN ? AND ? ORDER BY issue',(left,right)))
        if len(rows)!=right-left+1:return None
        initial={(state['leg'],state['start'][0] if state['start'] else None)} if left==after+1 else {(i,None) for i in range(len(matches))}
        final=_aligned(matches,rows,initial)
        legs={leg for leg,_ in final}
        resolved=(len(legs)==1 or 0 not in legs) if leg_only else len(final)==1
        if resolved:
            return final
    return None


def verified_candidates(db,matches,state,right):
    legs=len(matches);after=state['last'][0];reference=state['reference'];context=8
    if legs not in (2,3):return None
    if right==after:return [],(state['leg'],state['start'][0] if state['start'] else None)
    anchor=min(range(legs),key=lambda i:len(matches[i]))
    if len(matches[anchor])>100:return None
    joins=[];params=[]
    for i in range(legs):
        if i==anchor:continue
        values=sorted(matches[i]);params.extend(values)
        joins.append(f" JOIN occurrence_draws d{i} ON d{i}.issue=d{anchor}.issue+({i-anchor}) AND d{i}.number IN ("+','.join('?' for _ in values)+')')
    joins.extend(f' LEFT JOIN occurrence_draws c{i} ON c{i}.issue=d0.issue-{i}' for i in range(1,context+1))
    fields=[f'd{legs-1}.issue']+[f'c{i}.number' for i in range(context,0,-1)]
    values=sorted(matches[anchor]);params.extend(values);params.extend([after-(legs-1-anchor),right-(legs-1-anchor),reference])
    # Also bound SQLite's sorted result, before Python sees its first row.
    sql='SELECT '+','.join(fields)+f' FROM occurrence_draws d{anchor} INDEXED BY occurrence_draw_number'+''.join(joins)+f' WHERE d{anchor}.number IN ('+','.join('?' for _ in values)+f') AND d{anchor}.issue>? AND d{anchor}.issue<=? AND d0.issue>? ORDER BY d{anchor}.issue LIMIT 50001'
    done=[];seen=0
    for row in db.execute(sql,params):
        seen+=1
        if seen>50000:return None
        end=row[0];start=end-legs+1
        if start<=after:
            # A candidate overlapping the checkpoint must continue its exact
            # saved partial attempt; an already consumed draw cannot restart.
            if state['leg']==after-start+1 and state['start'] and state['start'][0]==start:done.append(end)
            continue
        left=max(after+1,start-context)
        initial={(state['leg'],state['start'][0] if state['start'] else None)} if left==after+1 else {(i,None) for i in range(legs)}
        rows=[(issue,row[1+issue-(start-context)]) for issue in range(left,start)]
        if any(number is None for _,number in rows):return None
        possible={leg for leg,_ in _aligned(matches,rows,initial)}
        if possible=={0}:done.append(end)
        elif 0 in possible:
            final=_expand_alignment(db,matches,state,start-1,leg_only=True)
            if final is None:return None
            possible={leg for leg,_ in final}
            if possible=={0}:done.append(end)
    left=max(after+1,right-context+1)
    rows=list(db.execute('SELECT issue,number FROM occurrence_draws WHERE issue BETWEEN ? AND ? ORDER BY issue',(left,right)))
    if len(rows)!=right-left+1:return None
    initial={(state['leg'],state['start'][0] if state['start'] else None)} if left==after+1 else {(i,None) for i in range(legs)}
    final=_aligned(matches,rows,initial)
    if len(final)!=1:
        final=_expand_alignment(db,matches,state,right)
    # Preserve the final attempt's start even after a failure/completion.
    if final is None or len(final)!=1 or next(iter(final))[1] is None:return None
    return done,next(iter(final))

