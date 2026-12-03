"""연구 스크립트 공통 경로. 로컬: /home/claude 아래, GitHub Actions: MVP_ROOT 환경변수로 지정."""
import os, pandas as pd
R = os.environ.get('MVP_ROOT', '/home/claude')
YEARS = range(2018, pd.Timestamp.today().year + 1)   # 해가 바뀌어도 새 연도 시세 파일을 자동으로 포함
