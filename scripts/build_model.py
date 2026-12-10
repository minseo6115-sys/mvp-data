"""매일: 검증된 추천 모델을 '오늘' 기준으로 계산해 data/model.json 으로 저장.

모델(82개월 표본외 검증, 연구 스크립트 fr/t_final.py 와 같은 정의):
  점수 = (52주 고가 근접 + 실적 서프라이즈 + 자사주 공시) 순위 z 평균
  약세 국면(KOSPI 월말 종가 < 최근 10개월 평균, Faber 2007)에는 점수 50% + 저변동성(고유변동성 낮음) 50%
유니버스: 시가총액 상위 150, 20일 평균 거래대금 50억 이상, 최근 252일 중 200일 이상 거래.
가격: KRX 일별 시세(marcap 형식) — FinanceData/marcap 보관본 + 네이버 일봉 이어 받기(collect_prices.py). 재무: DART(접수일 기준). 공시: DART list. 수급: 네이버.
ASOF=YYYY-MM-DD, STRICT=1 로 과거 시점을 재현할 수 있다(STRICT: 기준일 당일 접수분 제외 — 백테스트와 같은 규칙)."""
import os, io, json, datetime, math
import numpy as np, pandas as pd
from common import get, save, load

MDIR = os.environ.get('MARCAP_DIR', '')
STRICT = os.environ.get('STRICT') == '1'
N_UNI, LIQ, N_PICK = 150, 5e9, 15


def marcap(y):
    # 보관본(marcap-archive 브랜치, FinanceData/marcap 원본 접근 불가 이후) + data/px 이어 받은 일별 시세 (scripts/prices.py)
    from prices import marcap as mc
    return mc(y, ['Code', 'Name', 'Market', 'Date', 'Close', 'ChangesRatio', 'Marcap', 'Stocks', 'Amount'])


def zr(x):
    x = x.rank(pct=True); return (x - x.mean()) / x.std()


today = datetime.date.today()
df = pd.concat([marcap(y) for y in (today.year - 1, today.year)])
df['Date'] = pd.to_datetime(df.Date)
df = df[df.Code.str.endswith('0') & df.Market.isin(['KOSPI', 'KOSDAQ', 'KOSDAQ GLOBAL'])]
if os.environ.get('ASOF'): df = df[df.Date <= os.environ['ASOF']]
t = df.Date.max()
px = df.pivot_table(index='Date', columns='Code', values='Close')
cap = df.pivot_table(index='Date', columns='Code', values='Marcap')
sh = df.pivot_table(index='Date', columns='Code', values='Stocks')
amt = df.pivot_table(index='Date', columns='Code', values='Amount')
ret = (df.pivot_table(index='Date', columns='Code', values='ChangesRatio') / 100).clip(-0.3, 0.3)
meta = df[df.Date == t].set_index('Code')

# ---- 유니버스
capt = cap.loc[t].dropna().sort_values(ascending=False)
liq = amt.iloc[-20:].mean()
uni = [c for c in capt.index[:N_UNI] if liq.get(c, 0) >= LIQ and ret[c].iloc[-252:].notna().sum() >= 200]

# ---- 국면: t까지의 KOSPI 월말 종가(이번 달 포함)와 최근 10개월 평균
ecos = load('data/ecos.json', {})
k = pd.Series({pd.Timestamp(d): v for d, v in ecos.get('kospi', [])}).sort_index().loc[:t]
mm = k.groupby(k.index.to_period('M')).last()
ma10 = mm.rolling(10).mean()
bear = bool(mm.iloc[-1] < ma10.iloc[-1])
mkt = k.pct_change().reindex(ret.index)

# ---- 요인 1: 52주 고가 근접 (George-Hwang 2004). 증자·분할 왜곡을 줄이려고 시총/현재 주식수로 수정주가를 만든다
adj = (cap[uni].iloc[-252:]) / sh[uni].iloc[-1]
hi52 = adj.iloc[-1] / adj.max()
hi_date = adj.idxmax()

# ---- 요인 4(약세 국면용): 고유변동성 = 시장모형 잔차의 최근 60일 표준편차
ivol = {}; risk = {}
r = ret[uni].iloc[-252:]; m = mkt.iloc[-252:]
for c in uni:
    y = r[c].values; ok = ~np.isnan(y) & ~np.isnan(m.values)
    if ok.sum() < 100: continue
    X = np.c_[np.ones(ok.sum()), m.values[ok]]
    b = np.linalg.lstsq(X, y[ok], rcond=None)[0]; e = y[ok] - X @ b
    ivol[c] = float(np.std(e[-60:], ddof=1))
    # 급락·점프 위험(점수에는 넣지 않고 경고·비중 조절용): Chen-Hong-Stein(2001) NCSKEW·DUVOL, Jiang-Yao(2013)식 점프
    es = pd.Series(e, index=m.index[ok]); w = np.log1p(es).groupby(es.index.to_period('W')).sum(); w = w - w.mean(); n = len(w)
    rk = {}
    if n >= 40 and (w ** 2).sum() > 0:
        rk['ncskew'] = float(-(n * (n - 1) ** 1.5 * (w ** 3).sum()) / ((n - 1) * (n - 2) * ((w ** 2).sum()) ** 1.5))
        up = w[w > 0]; dn = w[w < 0]
        if len(up) > 2 and len(dn) > 2 and (up ** 2).sum() > 0: rk['duvol'] = float(np.log(((len(up) - 1) * (dn ** 2).sum()) / ((len(dn) - 1) * (up ** 2).sum())))
    sd = es.rolling(60, min_periods=40).std().shift(1); zz = (es / sd).iloc[-126:]
    rk['jumpDn'] = int((zz < -3).sum()); rk['jumpUp'] = int((zz > 3).sum())
    jd = zz[zz.abs() > 3]; rk['jumpDays'] = [[d.strftime('%Y-%m-%d'), round(float(ret[c].get(d, np.nan)) * 100, 1)] for d in jd.index[-6:]]
    a1 = adj[c].dropna(); rk['mdd1y'] = float((a1 / a1.cummax() - 1).min()) if len(a1) else None
    yy = ret[c].iloc[-252:]; rk['worst'] = [yy.idxmin().strftime('%Y-%m-%d'), round(float(yy.min()) * 100, 1)] if yy.notna().any() else None
    rk['vol'] = float(yy.std() * np.sqrt(252)); risk[c] = rk
ivol = pd.Series(ivol)

# ---- 요인 2: 실적 서프라이즈 = (이번 분기 영업이익 − 전년 같은 분기 영업이익) / 시가총액. 접수일 기준 시점정보
fin = load('data/fin.json', {}).get('fin', {})
ORD = {'Q1': 1, 'H1': 2, 'Q3': 3, 'FY': 4}; QN = {1: '1분기', 2: '2분기', 3: '3분기', 4: '4분기'}


def known(d):  # d: Timestamp
    return d < t if STRICT else d <= pd.Timestamp(today)


def qval(d, row, key):
    if row.q == 1: return row.get(key)
    pr = d[(d.y == row.y) & (d.q == row.q - 1)]
    if pr.empty or pd.isna(row.get(key)) or pd.isna(pr.iloc[0].get(key)): return np.nan
    return row.get(key) - pr.iloc[0].get(key)


sue = {}; sue_info = {}
for c in uni:
    rows = fin.get(c)
    if not rows: continue
    d = pd.DataFrame(rows)
    d['OP'] = pd.to_numeric(d['OP'], errors='coerce') if 'OP' in d else np.nan
    d['y'] = d.p.str[:4].astype(int); d['q'] = d.p.str[4:].map(ORD)
    d['rc'] = pd.to_datetime(d.rc, format='%Y%m%d', errors='coerce'); d = d.sort_values(['y', 'q'])
    a = d[d.rc.map(known)]
    if a.empty: continue
    row = a.iloc[-1]
    if (t - row.rc).days > 200: continue
    ly = a[(a.y == row.y - 1) & (a.q == row.q)]
    if ly.empty: continue
    q0 = qval(a, row, 'OP'); q1 = qval(a, ly.iloc[0], 'OP')
    if pd.isna(q0) or pd.isna(q1): continue
    sue[c] = (q0 - q1) / capt[c]
    sue_info[c] = {'p': f'{row.y}년 {QN[row.q]}', 'rc': row.rc.strftime('%Y-%m-%d'), 'q0': float(q0), 'q1': float(q1)}
sue = pd.Series(sue, dtype=float)

# ---- 요인 3: 자사주 취득·소각 공시 건수(최근 180일) + 위험·호재 공시 목록
hist = load('data/dart_events_hist.json', {}).get('events', {})
rec = load('data/dart_events.json', {}).get('events', {})
RULE = {r[0]: (r[1], r[2]) for r in (load('data/dart_events.json', {}).get('rules') or [])}
bb = {}; evs = {}
for c in uni:
    got = {e['no']: e for e in hist.get(c, [])}
    for e in rec.get(c, []): got[e['no']] = e
    L = [e for e in got.values() if known(pd.Timestamp(e['d']))]
    for e in L: e['sub'] = ('자회사' in e['nm']) or ('종속회사' in e['nm']); e['amend'] = e['nm'].startswith('[')
    own = [e for e in L if not e['sub'] and not e['amend']]   # 회사 자신의 최초 공시만 점수·경고에 사용(자회사 공시·정정·연장 제외)
    d180 = (t - pd.Timedelta(days=180)).strftime('%Y%m%d'); d365 = (t - pd.Timedelta(days=365)).strftime('%Y%m%d')
    bbs = [e for e in own if e['k'] in ('buyback', 'cancel') and e['d'] > d180]
    bb[c] = len(bbs)
    evs[c] = [{'d': e['d'], 'k': e['k'], 'nm': e['nm'], 'no': e['no']} for e in sorted(own, key=lambda e: e['d'], reverse=True)
              if e['d'] > d365 and e['k'] != 'earn'][:12]
bb = pd.Series(bb, dtype=float)

# ---- 다음 달 급락 확률 (research/t_crash.py에서 검증: 다음 달 중 하루라도 −10% 이하 급락할 확률, 표본외 AUC 0.75)
# 6개 변수를 그달 유니버스 안에서 표준화(±3 절단)해 로지스틱 계수를 곱한다. 계수는 2020~2026 전체 표본 추정치(고정).
crash = {}
try:
    CT = load('research/crash_tests.json', {}) or {}
    if CT.get('coef'):
        i = len(ret.index) - 1
        r1 = ret[uni].iloc[-252:]
        tov = (amt / cap)[uni]
        V = pd.DataFrame({
            'LTR': -r1.quantile(.01),
            'NCSKEW': pd.Series({c: (risk.get(c) or {}).get('ncskew', np.nan) for c in uni}),
            'NEGJUMP': pd.Series({c: (risk.get(c) or {}).get('jumpDn', np.nan) for c in uni}, dtype=float),
            'IVOL': ivol.reindex(uni),
            'DTURN': tov.iloc[-126:].mean() - tov.iloc[-378:-126].mean(),
            'RET12': (1 + ret[uni].iloc[-252:].fillna(0)).prod() - 1})
        Zc = ((V - V.mean()) / V.std()).clip(-3, 3).fillna(0)
        lin = CT['intercept'] + sum(CT['coef'][k] * Zc[k] for k in CT['coef'])
        # 수준 보정: 급락 빈도가 해마다 크게 달라 평균 예측을 '직전 12개월 실제 급락률'(research, 매달 갱신)에 맞춘다.
        # 절편만 옮기므로 종목 순위는 그대로. 표본외 Brier 0.101 → 0.096 (t_crash.py)
        r12 = CT.get('r12')
        if r12:
            lo, hi = -6.0, 6.0
            for _ in range(60):
                mid = (lo + hi) / 2
                lo, hi = (mid, hi) if (1 / (1 + np.exp(-(lin + mid)))).mean() < r12 else (lo, mid)
            lin = lin + mid
        crash = (1 / (1 + np.exp(-lin))).to_dict()
        crash_base = r12 or CT.get('rate')
except Exception as e:
    print('crash prob fail', repr(e)[:120])

# ---- 점수
F = pd.DataFrame({'HI52': hi52, 'SUE': sue, 'BB': bb, 'IVOL': -ivol}).reindex(uni)
Z = pd.DataFrame({'HI52': zr(F.HI52).fillna(0), 'SUE': zr(F.SUE).fillna(0), 'BB': zr(F.BB.fillna(0)), 'IVOL': zr(F.IVOL).fillna(0)})
core = (Z.HI52 + Z.SUE + Z.BB) / 3
score = (core + Z.IVOL) / 2 if bear else core
rank = score.rank(ascending=False, method='first').astype(int)

# ---- 참고 정보: 수급(점수에는 넣지 않음 — 검증에서 효과 없음), 뉴스 리스크
news = load('data/news_risk.json', {}).get('news', {})
flow = {}
for c in uni:
    f = load(f'data/flow/{c}.json')
    if not f: continue
    X = pd.DataFrame(f['rows'], columns=f['cols']).tail(20)
    if len(X) < 15 or not capt.get(c): continue
    flow[c] = {'frgn20': float((X.frgn * X.close).sum() / capt[c]), 'inst20': float((X.inst * X.close).sum() / capt[c]),
               'hold': float(X.frgnHold.iloc[-1]), 'd': str(X.d.iloc[-1])}


def rnd(x, n=4):
    return None if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))) else round(float(x), n)


# ---- 자본구조(조달순서이론 vs 상충이론): 최신 연간 재무제표(그날까지 접수분)로 부채비율·영업이익률(ROA) 계산
#      횡단면 회귀  부채/자산 = a + b·(영업이익/자산) + c·ln(자산)   (금융업 KSIC 64~66 제외, HC1 표준오차)
#      조달순서이론: 이익 많은 기업은 내부자금 → 부채 적음 (b<0) / 상충이론: 이익·규모가 크면 부채 여력 ↑ (b>0, c>0)
COMP = (load('data/company.json', {}) or {}).get('company', {})
capst, CS = {}, []
for c in uni:
    fy = [x for x in fin.get(c, []) if str(x.get('p', '')).endswith('FY') and x.get('A') and x.get('L') is not None
          and x.get('OP') is not None and str(x.get('rc', '99999999')) <= t.strftime('%Y%m%d')]
    if not fy: continue
    x = sorted(fy, key=lambda z: z['p'])[-1]
    fsec = str((COMP.get(c) or {}).get('ksic') or '')[:2] in ('64', '65', '66')
    capst[c] = {'lev': x['L'] / x['A'], 'de': (x['L'] / x['E'] if x.get('E') and x['E'] > 0 else None), 'roa': x['OP'] / x['A'], 'fy': x['p'], 'fin': fsec}
    if not fsec: CS.append((c, x['L'] / x['A'], x['OP'] / x['A'], math.log(x['A'])))
cap_test = None
if len(CS) >= 40:
    Y = np.array([r[1] for r in CS]); X = np.column_stack([np.ones(len(CS)), [r[2] for r in CS], [r[3] for r in CS]])
    XtXi = np.linalg.inv(X.T @ X); b = XtXi @ X.T @ Y; e = Y - X @ b; n_, k_ = X.shape
    V = XtXi @ (X.T * (e ** 2)) @ X @ XtXi * n_ / (n_ - k_)   # HC1
    tv = b / np.sqrt(np.diag(V)); r2 = 1 - (e @ e) / ((Y - Y.mean()) @ (Y - Y.mean()))
    rk = lambda a: pd.Series(a).rank().values
    cap_test = {'n': len(CS), 'b_roa': rnd(b[1], 3), 't_roa': rnd(tv[1], 2), 'b_size': rnd(b[2], 3), 't_size': rnd(tv[2], 2), 'r2': rnd(r2, 3),
                'rho': rnd(np.corrcoef(rk([r[2] for r in CS]), rk([r[1] for r in CS]))[0, 1], 3),
                'lev_med': rnd(float(np.median(Y)), 3), 'roa_med': rnd(float(np.median([r[2] for r in CS])), 3),
                'pts': [[r[0], rnd(r[2], 3), rnd(r[1], 3)] for r in CS]}

stocks = []
for c in sorted(uni, key=lambda c: rank[c]):
    stocks.append({
        'code': c, 'name': meta.Name.get(c), 'market': meta.Market.get(c), 'rank': int(rank[c]), 'score': rnd(score[c], 3),
        'close': rnd(px[c].iloc[-1], 0), 'mcap': rnd(capt[c] / 1e8, 0),
        'z': {k2: rnd(Z[k2][c], 4) for k2 in Z},
        'hi52': rnd(F.HI52[c]), 'hiDate': hi_date[c].strftime('%Y-%m-%d') if c in hi_date and pd.notna(hi_date[c]) else None,
        'sue': rnd(F.SUE[c], 5), 'sueInfo': sue_info.get(c), 'bb': int(F.BB.fillna(0)[c]), 'ivol': rnd(ivol.get(c), 5),
        'risk': {k2: (rnd(v2, 3) if isinstance(v2, float) else v2) for k2, v2 in (risk.get(c) or {}).items()},
        'crashP': rnd(crash.get(c), 3),
        'cap': ({k2: (rnd(v2, 3) if isinstance(v2, float) else v2) for k2, v2 in capst[c].items()} if c in capst else None),
        'events': evs.get(c, []), 'news': (news.get(c) or {}).get('hits', [])[:6], 'flow': flow.get(c),
    })

out = {
    'updated': datetime.datetime.utcnow().isoformat() + 'Z', 'asOf': t.strftime('%Y-%m-%d'), 'strict': STRICT,
    'model': {'name': '52주 고가 + 실적 서프라이즈 + 자사주 + 약세장 규칙', 'nPick': N_PICK,
              'weights': ({'HI52': 1 / 6, 'SUE': 1 / 6, 'BB': 1 / 6, 'IVOL': 1 / 2} if bear else {'HI52': 1 / 3, 'SUE': 1 / 3, 'BB': 1 / 3, 'IVOL': 0})},
    'regime': {'bear': bear, 'kospi': rnd(mm.iloc[-1], 2), 'ma10': rnd(ma10.iloc[-1], 2),
               'hist': [[str(p), rnd(v, 2), rnd(a, 2)] for p, v, a in zip(mm.index[-36:], mm.values[-36:], ma10.values[-36:])]},
    'universe': {'n': len(uni), 'rule': f'시가총액 상위 {N_UNI} · 20일 평균 거래대금 50억원 이상 · 최근 252일 중 200일 이상 거래'},
    'crash': ({'base': (load('research/crash_tests.json', {}) or {}).get('r12') or (load('research/crash_tests.json', {}) or {}).get('rate'), 'r12': (load('research/crash_tests.json', {}) or {}).get('r12'), 'auc': (load('research/crash_tests.json', {}) or {}).get('auc'), 'top': (load('research/crash_tests.json', {}) or {}).get('top'), 'bot': (load('research/crash_tests.json', {}) or {}).get('bot'), 'p80': rnd(float(np.percentile(list(crash.values()), 80)), 3) if crash else None}),
    'capTest': cap_test,
    'coverage': {'sue': int(F.SUE.notna().sum()), 'bb': int((F.BB > 0).sum()), 'flow': len(flow)},
    'rules': RULE, 'stocks': stocks,
}
save(os.environ.get('OUT', 'data/model.json'), out)
print('model', out['asOf'], 'bear', bear, 'n', len(uni), 'cov', out['coverage'], 'top', [s['name'] for s in stocks[:15]])

# ---- 수집 대상(universe.json)에 새로 상위 150에 든 종목을 추가 → 다음 수집부터 재무·공시·수급을 받음
if not os.environ.get('ASOF'):
    U = load('universe.json')
    have = {s['code'] for s in U['codes']}
    new = [c for c in capt.index[:N_UNI] if c not in have]
    if new:
        U['codes'] += [{'code': c, 'name': meta.Name.get(c)} for c in new]; U['n'] = len(U['codes'])
        json.dump(U, open('universe.json', 'w'), ensure_ascii=False, separators=(',', ':'))
        print('universe +', len(new), [meta.Name.get(c) for c in new])
