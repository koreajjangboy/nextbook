"""선호 설정 페이지가 늦게 열리는 원인 찾기: 페이지 전환 시간과 오래 걸린 함수 (실제 DB, 화면 없이 AppTest).

실행: .venv/Scripts/python.exe scripts/time_settings_page.py
"""

import cProfile
import pstats
import time
from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parents[1] / "app" / "streamlit_app.py")

t = time.perf_counter()
at = AppTest.from_file(APP, default_timeout=120)
at.run()
print(f"첫 화면(알림함): {time.perf_counter() - t:.2f}초")

for page in ("settings_page.py", "libraries_page.py", "settings_page.py"):
    prof = cProfile.Profile()
    t = time.perf_counter()
    prof.enable()
    at.switch_page(page).run()
    prof.disable()
    print(f"\n{page}: {time.perf_counter() - t:.2f}초, 오류 {list(at.exception)}")
    stats = pstats.Stats(prof)
    stats.sort_stats("cumulative")
    rows = [(k, v) for k, v in stats.stats.items()
            if "nextbook" in k[0] or "psycopg" in k[0] or "requests" in k[0]]
    rows.sort(key=lambda kv: -kv[1][3])
    for (file, line, name), (cc, nc, tt, ct, callers) in rows[:12]:
        print(f"  {ct:6.2f}s  {nc:4d}회  {Path(file).name}:{line} {name}")
