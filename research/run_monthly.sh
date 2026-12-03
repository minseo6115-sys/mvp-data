#!/usr/bin/env bash
# 매달 검증 다시 계산: 시세(marcap)·금감원 지표·VIX를 받은 뒤 연구 파이프라인을 처음부터 돌려 research/*.json 갱신.
# 사용: MVP_ROOT=<작업 루트> bash research/run_monthly.sh   (루트 아래 mvp-data, financedata/marcap/data, fss/data, vixrepo/data)
set -euo pipefail
ROOT=${MVP_ROOT:?MVP_ROOT 필요}
RS=$ROOT/mvp-data/research
W=$ROOT/work; rm -rf "$W"; mkdir -p "$W"; cp "$RS"/*.py "$W"/; cd "$W"
cp "$RS/backtest.json" prev_backtest.json
step(){ echo "== $1 $(date -u +%H:%M:%S)"; python "$1" > "log_${1%.py}.txt" 2>&1 || { tail -30 "log_${1%.py}.txt"; exit 1; }; tail -3 "log_${1%.py}.txt"; }
for s in factors.py fund.py t_52w.py t_flow.py t_final.py; do step $s; done
step export_research.py
for s in t_theory.py t_crash.py t_crash_cases.py; do step $s; done
python - <<'P'
import json,sys
import os; o=json.load(open('prev_backtest.json')); n=json.load(open(os.environ['MVP_ROOT']+'/mvp-data/research/backtest.json'))
c=json.load(open('crash_tests.json')); t=json.load(open('theory_tests.json'))
ok = n['months']>=o['months']-1 and 0<n['stats']['model']['sharpe']<5 and 0.6<c['auc']<0.95 and 'runs' in t
print('검증 개월', o['months'],'→',n['months'],'| 연', n['stats']['model']['ann'],'샤프', n['stats']['model']['sharpe'],'| 급락 AUC', c['auc'])
sys.exit(0 if ok else 1)
P
cp theory_tests.json crash_tests.json crash_cases.json "$RS"/
echo "done $(date -u +%Y-%m-%dT%H:%MZ)"
