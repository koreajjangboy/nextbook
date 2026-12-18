"""도서 검색 → 도서 정보 → 뒤로 흐름을 실제 브라우저(Playwright, Edge) 휴대폰 폭으로 찍는다 (U-11 Step 5).

캐시 모드 앱(DATA4LIBRARY_MODE=cache, 포트 8511)을 띄우고 사람처럼 누른다:
1. /search에서 'UML' 입력 → 엔터 → 결과 (search)
2. 첫 책 카드의 표지 가운데를 누름 → 도서 정보 (info, 주소에 ?isbn=)
3. 도서 정보를 아래로 내린 모습 (info_libs, 주 이용 도서관 목록)
4. '뒤로' → 도서 검색 (back: 검색어·첫 책이 그대로인지 확인)
정보나루는 저장된 응답(data/cache, 예시 캐시)만 읽는다 → 실제 호출 0번. 표지 그림은 브라우저가 알라딘에서 받아 그린다(앱과 같음).
임시 DB 스키마에 demo 프로필(테마만 바꿈)과 demo 주 이용 도서관을 넣고(좌표·홈페이지는 public.libraries를 읽기만), 끝나면 지운다.
실행: uv run python scripts/shot_book_flow.py [테마 ...] [--width=375]
결과: logs/shots/book_flow_<theme>_<폭>_<1~4 단계>.png, 확인한 값은 화면에 출력 (문제 없으면 '모두 통과')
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
from nextbook.config import PROFILE_DIR  # noqa: E402

PORT = 8511
OUT = ROOT / "logs" / "shots"
THEMES = ("manuscript", "seonjang", "passport", "giftwrap")
QUERY = "UML"  # 캐시에 첫 쪽(표지 주소 포함)이 있는 검색어

FIRST_CARD_JS = """() => {
  const t = document.querySelector('.st-key-b_link_title_0');
  return t ? t.innerText.trim() : null;
}"""


def seed() -> None:
    """demo 주 이용 도서관을 임시 스키마에 넣는다 (shot_book_info.py와 같음, public은 읽기만)."""
    db.migrate()
    demo = json.loads((PROFILE_DIR / "demo.json").read_text(encoding="utf-8"))
    codes = [lib["lib_code"] for lib in demo.get("libraries") or []]
    with db.connect() as conn:
        real = {r["lib_code"]: r for r in conn.execute(
            'SELECT lib_code, homepage, latitude, longitude FROM "public".libraries WHERE lib_code = ANY(%s)',
            (codes,)).fetchall()}
        conn.execute("DELETE FROM libraries")
        for lib in demo.get("libraries") or []:
            r = real.get(lib["lib_code"]) or {}
            conn.execute("INSERT INTO libraries (lib_code, lib_name, address, homepage, latitude, longitude, region, synced_at) "
                         "VALUES (%s, %s, %s, %s, %s, %s, 11, now())",
                         (lib["lib_code"], lib.get("lib_name") or lib["lib_code"], "서울",
                          r.get("homepage"), r.get("latitude"), r.get("longitude")))


def set_profile(theme_id: str) -> None:
    demo = json.loads((PROFILE_DIR / "demo.json").read_text(encoding="utf-8"))
    profile_store.save_profile({**demo, "ui_theme": theme_id})


def flow(browser, theme_id: str, width: int) -> list[str]:
    bad: list[str] = []
    page = browser.new_page(viewport={"width": width, "height": 812})
    name = f"book_flow_{theme_id}_{width}"
    try:
        page.goto(f"http://localhost:{PORT}/search")
        page.wait_for_timeout(5500)  # 표지 애니메이션
        box = page.locator(".st-key-b_q input")
        box.fill(QUERY)
        box.press("Enter")
        page.wait_for_selector(".st-key-b_link_cover_0 .nb-book-cover", timeout=120000)
        page.wait_for_timeout(3000)
        first = page.evaluate(FIRST_CARD_JS)
        page.screenshot(path=str(OUT / f"{name}_1_search.png"))

        cover = page.locator(".st-key-b_link_cover_0 .nb-book-cover").first.bounding_box()
        page.mouse.click(cover["x"] + cover["width"] / 2, cover["y"] + cover["height"] / 2)  # 사람처럼 표지 가운데
        page.wait_for_selector(".st-key-bk_top .nb-bookinfo-title", timeout=60000)
        page.wait_for_selector(".st-key-bk_libs .nb-bookinfo-libs-note", timeout=60000)
        page.wait_for_timeout(2500)  # 표지 그림·글꼴
        info_title = page.locator(".nb-bookinfo-title").inner_text().strip()
        url = page.url
        if "isbn=" not in url:
            bad.append(f"도서 정보 주소에 isbn 없음 {url}")
        if not first or info_title.split()[0] not in first:
            bad.append(f"누른 책과 도서 정보 제목이 다름: 카드 '{first}' / 정보 '{info_title}'")
        overflow = page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 1")
        if overflow:
            bad.append("도서 정보 가로 넘침")
        page.screenshot(path=str(OUT / f"{name}_2_info.png"))
        page.locator(".st-key-bk_libs").scroll_into_view_if_needed()
        page.wait_for_timeout(800)
        libs = page.evaluate("""() => [...document.querySelectorAll('.nb-bookinfo-lib')].map(r =>
            r.querySelector('.nb-bookinfo-lib-name').innerText.trim() + ' ' +
            ((r.querySelector('.nb-bookinfo-lib-dist') || {}).innerText || '-') + ' ' +
            r.querySelector('.nb-status').innerText.trim())""")
        none = page.locator(".nb-bookinfo-libs-none").count() > 0
        page.screenshot(path=str(OUT / f"{name}_3_info_libs.png"))

        back = [b for b in page.locator(".st-key-bk_back_btn button").all() if b.bounding_box()
                and b.bounding_box()["width"] > 0][0]
        back.click()
        page.wait_for_selector(".st-key-b_link_cover_0 .nb-book-cover", timeout=60000)
        page.wait_for_timeout(2500)
        query = page.locator(".st-key-b_q input").input_value()
        again = page.evaluate(FIRST_CARD_JS)
        if query != QUERY:
            bad.append(f"뒤로 온 뒤 검색어가 다름 '{query}'")
        if again != first:
            bad.append(f"뒤로 온 뒤 첫 책이 다름 '{again}' / '{first}'")
        if "isbn=" in page.url:
            bad.append(f"뒤로 온 뒤 주소가 도서 정보 그대로 {page.url}")
        page.screenshot(path=str(OUT / f"{name}_4_back.png"))
        print(f"[{theme_id}/{width}] 검색 '{QUERY}' 첫 책 '{first[:24] if first else None}' → 도서 정보 '{info_title[:24]}' "
              f"({url.split('/')[-1]}) 도서관: {'; '.join(libs) or ('소장 안 함 안내' if none else '-')} → 뒤로: 검색어 "
              f"'{query}', 첫 책 같음={again == first}: {', '.join(bad) or 'OK'}")
    except Exception:
        page.screenshot(path=str(OUT / f"{name}_fail.png"))
        raise
    finally:
        page.close()
    return bad


def main() -> None:
    themes = [a for a in sys.argv[1:] if a in THEMES] or ["passport"]
    width = next((int(a.split("=", 1)[1]) for a in sys.argv[1:] if a.startswith("--width=")), 375)
    OUT.mkdir(parents=True, exist_ok=True)
    seed()
    env = {**os.environ, "NEXTBOOK_DB_SCHEMA": SCHEMA, "PYTHONPATH": str(ROOT / "src"), "DATA4LIBRARY_MODE": "cache"}
    server = subprocess.Popen(
        [sys.executable, "-m", "streamlit", "run", str(ROOT / "app" / "streamlit_app.py"),
         "--server.headless", "true", "--server.port", str(PORT), "--browser.gatherUsageStats", "false"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    problems = 0
    try:
        time.sleep(6)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge")
            for theme_id in themes:
                set_profile(theme_id)
                problems += bool(flow(browser, theme_id, width))
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
    print(f"\n문제 있는 흐름 {problems}개" if problems else "\n모두 통과")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
