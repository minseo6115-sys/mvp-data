"""KRX 일별 시세 이어 받기 — 네이버 금융 차트(fchart) 일봉으로 보관본 이후 날짜를 채움.
대상: 보관본 마지막 날 시가총액 상위 400(코스피·코스닥 보통주) + 수집 대상(universe.json).
상장주식수·시장·종목명은 마지막으로 알려진 값을 이어 씀(주식 수 변동은 다음 보관본 갱신 전까지 반영 안 됨).
거래대금(Amount)은 네이버 일봉에 없어 거래량×종가로 근사.
저장: data/px/YYYY-MM.parquet (marcap 열 이름 그대로) + data/marcap-recent.parquet(앱용 최근 140거래일)"""
import os, re, sys, datetime, time
import pandas as pd
from common import get, universe
from prices import archive, recent, ROOT
COLS = ['Code', 'Name', 'Market', 'Date', 'Close', 'Changes', 'ChangesRatio', 'Open', 'High', 'Low', 'Volume', 'Amount', 'Marcap', 'Stocks']
Y = datetime.date.today().year
base = pd.concat([archive(Y - 1, COLS), archive(Y, COLS)], ignore_index=True); base['Date'] = pd.to_datetime(base.Date)
new0 = pd.concat([recent(Y - 1, COLS), recent(Y, COLS)], ignore_index=True)
if len(new0): new0['Date'] = pd.to_datetime(new0.Date); new0 = new0[new0.Date > base.Date.max()]
# 마지막 2거래일은 다시 받는다: 장중에 돌면 당일 봉이 미완성이라, 장 마감 후 실행에서 확정값으로 덮어쓴다
if len(new0):
    _ds = sorted(new0.Date.unique()); new0 = new0[new0.Date < _ds[-2]] if len(_ds) >= 2 else new0.iloc[0:0]
allp = pd.concat([base, new0], ignore_index=True)
lastd = allp.Date.max(); arch_last = base.Date.max()
b0 = base[(base.Date == arch_last) & base.Code.str.endswith('0') & base.Market.isin(['KOSPI', 'KOSDAQ', 'KOSDAQ GLOBAL'])]
codes = list(dict.fromkeys(list(b0.sort_values('Marcap', ascending=False).Code[:400]) + list(universe())))
info = allp.sort_values('Date').groupby('Code').tail(1).set_index('Code')
need = max(5, int((pd.Timestamp.today() - lastd).days) + 5)
print('archive last', arch_last.date(), '| have until', lastd.date(), '| codes', len(codes), '| fetch days', need)
rows, fails, T0 = [], 0, time.time()
for i, c in enumerate(codes):
    if c not in info.index: continue
    try: x = get(f'https://fchart.stock.naver.com/sise.nhn?symbol={c}&timeframe=day&count={need}&requestType=0', timeout=15, tries=2)
    except Exception as e: fails += 1; continue
    prev = float(info.Close[c]); last = info.Date[c]
    for d, o, h, l, cl, v in re.findall(r'data="(\d{8})\|([\d.]+)\|([\d.]+)\|([\d.]+)\|([\d.]+)\|([\d.]+)"', x):
        dt = pd.Timestamp(d)
        if dt <= last: prev = float(cl); continue
        cl, v = float(cl), float(v); st = int(info.Stocks[c])
        rows.append({'Code': c, 'Name': info.Name[c], 'Market': info.Market[c], 'Date': dt, 'Close': cl, 'Changes': cl - prev,
                     'ChangesRatio': round((cl / prev - 1) * 100, 2) if prev else 0.0, 'Open': float(o), 'High': float(h), 'Low': float(l),
                     'Volume': v, 'Amount': v * cl, 'Marcap': cl * st, 'Stocks': st})
        prev = cl
    if i and i % 100 == 0: print(i, 'codes', round(time.time() - T0), 's')
print('new rows', len(rows), 'fails', fails)
if fails > len(codes) * 0.5: sys.exit('fetch failed for most codes')
N = pd.DataFrame(rows, columns=COLS)
if len(N):
    N = N[N.Date.dt.normalize() < pd.Timestamp.today().normalize() + pd.Timedelta(days=1)]
    allnew = pd.concat([new0, N], ignore_index=True).drop_duplicates(['Code', 'Date'], keep='last')
    allnew['Date'] = pd.to_datetime(allnew.Date)
    os.makedirs(f'{ROOT}/data/px', exist_ok=True)
    for ym, g in allnew.groupby(allnew.Date.dt.strftime('%Y-%m')):
        g.sort_values(['Date', 'Code']).to_parquet(f'{ROOT}/data/px/{ym}.parquet', index=False)
    allp = pd.concat([base, allnew], ignore_index=True)
    allp['Date'] = pd.to_datetime(allp.Date)
# 앱용 최근 140거래일 (보관본+이어 받은 값, 대상 종목만)
ds = sorted(allp.Date.unique())[-140:]
R = allp[allp.Date.isin(ds) & allp.Code.isin(codes)][['Code', 'Date', 'ChangesRatio', 'Close', 'Marcap', 'Amount', 'Market']].copy()
R['Date'] = R.Date.dt.strftime('%Y-%m-%d'); R.sort_values(['Date', 'Code']).to_parquet(f'{ROOT}/data/marcap-recent.parquet', index=False)
print('recent', R.Date.min(), '~', R.Date.max(), len(R), 'rows')
