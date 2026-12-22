"""설명서 4쪽에 넣을 화면을 실제 브라우저(Playwright, Edge)로 찍는다.

- 앱 DB(public)의 'video' 사용자가 실제 모델로 받은 판단·승인 기록을 임시 스키마에 복사해 보여 준다
  (public은 읽기만, 끝나면 임시 스키마를 지운다). 화면마다 다른 책 테마를 입힌다.
- 정보나루는 저장된 응답만 읽는다(DATA4LIBRARY_MODE=cache). 모델도 부르지 않는다.

실행: uv run python scripts/shot_description.py   # → docs/description/img/*.png
다음: uv run python scripts/build_description.py  # 그림을 넣어 HTML·PDF
"""

import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.stdout.reconfigure(errors="replace")

SCHEMA = f"shot_{uuid.uuid4().hex[:8]}"
os.environ["NEXTBOOK_DB_SCHEMA"] = SCHEMA

from playwright.sync_api import sync_playwright  # noqa: E402

from nextbook import db, profile_store  # noqa: E402

PORT = 8613
OUT = ROOT / "docs" / "description" / "img"
USER = "video"
WIDTH, HEIGHT, EDGE = 390, 684, 10  # 휴대폰 크기 화면. 바깥 여백(EDGE)은 잘라 낸다 (비율은 설명서 .shot과 같음)
# (파일 이름, 주소, 테마, 맨 위로 올릴 제목 글자). 제목이 None이면 화면 처음부터
SHOTS = [
    ("inbox", "", "manuscript", None),
    ("book", "book?isbn=9788992649520", "seonjang", "주 이용 도서관"),
    ("libraries", "libraries", "passport", None),
    ("settings", "settings", "giftwrap", None),
    ("actions", "preferences", "seonjang", "알림"),
    ("themes", "preferences", "passport", None),
]


def seed() -> None:
    video = json.loads((ROOT / "data" / "profiles" / f"{USER}.json").read_text(encoding="utf-8"))
    db.migrate()
    themes = sorted({theme for _, _, theme, _ in SHOTS})  # 테마마다 같은 기록을 가진 사용자를 하나씩
    with db.connect() as conn:
        for table in ("libraries", "library_arrival_support", "profiles", "decisions", "approvals"):
            cols = [f'"{r["column_name"]}"' for r in conn.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_schema = %s AND table_name = %s "
                "ORDER BY ordinal_position", (SCHEMA, table))]
            conn.execute(f'DELETE FROM "{SCHEMA}".{table}')
            if table.startswith("librar"):
                conn.execute(f'INSERT INTO "{SCHEMA}".{table} SELECT {", ".join(cols)} FROM public.{table}')
                continue
            offsets = {"decisions": ('"id"',), "approvals": ('"id"', '"decision_id"')}.get(table, ())
            for i, theme in enumerate(themes):
                values = [f"'{theme}'" if c == '"user_id"' else f"{c} + {i * 1000000}" if c in offsets else c for c in cols]
                conn.execute(f'INSERT INTO "{SCHEMA}".{table} ({", ".join(cols)}) '
                             f'SELECT {", ".join(values)} FROM public.{table} WHERE user_id = %s', (USER,))
    for theme in themes:  # 메일 알림만 허락 (영상용 프로필)
        profile_store.save_profile({**profile_store.load_profile(theme), "user_id": theme, "ui_theme": theme,
                                    "approval_required": video["approval_required"]})


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    server = None
    try:
        seed()
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "DATA4LIBRARY_MODE": "cache", "LANGSMITH_TRACING": "false"}
        server = subprocess.Popen(
            [sys.executable, "-m", "streamlit", "run", str(ROOT / "app" / "streamlit_app.py"),
             "--server.headless", "true", "--server.port", str(PORT), "--browser.gatherUsageStats", "false"],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(5)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge")
            pages = []
            for name, path, theme, heading in SHOTS:  # 한꺼번에 열고 한 번만 기다린다
                page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=2.5)
                page.goto(f"http://localhost:{PORT}/{path}{'&' if '?' in path else '?'}user={theme}")
                pages.append((name, heading, page))
            pages[-1][2].wait_for_timeout(9000)  # 표지 애니메이션·표지 그림
            for name, heading, page in pages:
                if name == "libraries":  # 지도가 있는 탭
                    page.get_by_role("tab", name="근처에서 찾기").click()
                    page.locator("iframe").last.content_frame.locator("img.leaflet-tile-loaded").nth(5).wait_for(timeout=20000)
                    page.wait_for_timeout(3000)  # 나머지 지도 조각
                if heading:
                    page.get_by_text(heading, exact=True).first.evaluate(
                        "(e, top) => { e.style.scrollMarginTop = top; e.scrollIntoView({block: 'start', behavior: 'instant'}); }",
                        "370px" if name == "book" else "24px")  # 도서 정보는 표지까지 보이게
                    page.wait_for_timeout(600)
                page.screenshot(path=str(OUT / f"{name}.png"),
                                clip={"x": EDGE, "y": EDGE + 2, "width": WIDTH - 2 * EDGE, "height": HEIGHT - EDGE - 2})
                print("찍음:", name)
            browser.close()
    finally:
        if server:
            server.terminate()
            server.wait(timeout=10)
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')


if __name__ == "__main__":
    main()
