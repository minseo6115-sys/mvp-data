"""KRX 일별 시세(marcap 형식) 공통 읽기.
- 보관본: marcap-archive 브랜치의 marcap-YYYY.parquet (FinanceData/marcap 원본이 2026-12 접근 불가 → 2018~2026-12-03 보관)
- 이어 붙임: main 브랜치 data/px/YYYY-MM.parquet (collect_prices.py가 매일 네이버 일별 시세로 추가)
MARCAP_DIR가 있으면 그 폴더의 파일을 보관본으로 씀(로컬·연구용)."""
import os, io, glob
import pandas as pd
from common import get
ARCH = 'https://raw.githubusercontent.com/minseo6115-sys/mvp-data/marcap-archive/marcap-{y}.parquet'
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def archive(y, cols=None):
    d = os.environ.get('MARCAP_DIR', '')
    if d and os.path.exists(f'{d}/marcap-{y}.parquet'): return pd.read_parquet(f'{d}/marcap-{y}.parquet', columns=cols)
    try: return pd.read_parquet(io.BytesIO(get(ARCH.format(y=y), binary=True, timeout=180)), columns=cols)
    except Exception: return pd.DataFrame(columns=cols or [])


def recent(y, cols=None):
    fs = sorted(glob.glob(f'{ROOT}/data/px/{y}-*.parquet'))
    if not fs: return pd.DataFrame(columns=cols or [])
    x = pd.concat([pd.read_parquet(f) for f in fs])
    return x[[c for c in (cols or x.columns) if c in x.columns]]


def marcap(y, cols=None):
    a = archive(y, cols); b = recent(y, cols)
    if len(a): a['Date'] = pd.to_datetime(a.Date)
    if len(b):
        b['Date'] = pd.to_datetime(b.Date)
        if len(a): b = b[b.Date > a.Date.max()]
        a = pd.concat([a, b], ignore_index=True) if len(a) else b
    return a
