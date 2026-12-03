import sys,re
from hp_load import *
for store in ['coles','woolies']:
    cur,old=load(store)
    rows=[]
    for iid in set(cur)|set(old):
        x=cur.get(iid) or old.get(iid)
        nm=f"{x['name']} {x['quantity']}{x['unit']}"
        if any(re.search(p,nm,re.I) for p in sys.argv[1:]):
            segs=segments(cur.get(iid),old.get(iid))
            days=sum((s[1]-s[0]).days for s in segs)
            nchg=sum(len(s[2]) for s in segs)
            rows.append((days,store,iid,nm[:70],x['price'],nchg,'cur' if iid in cur else 'GONE'))
    for r in sorted(rows,reverse=True)[:int(os.environ.get('N','6'))]: print(*r)
