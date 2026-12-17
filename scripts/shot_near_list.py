"""주 이용 도서관 > 근처에서 찾기의 '가까운 도서관 목록'을 실제 브라우저(Playwright)로 열어
줄 높이·이름·버튼 위치를 재고 화면을 캡처한다. 테마 4종 × 너비(데스크톱, 모바일 375px).

임시 DB 스키마에 가짜 도서관(좌표 포함)과 demo 프로필을 넣고 Streamlit을 띄운다. 끝나면 스키마를 지운다.
외부 API는 부르지 않는다 (도서관 목록은 방금 갱신한 것으로 표시).
실행: uv run python scripts/shot_near_list.py [--measure-only]
결과: logs/shots/near_<theme>_<width>.png, 측정값은 화면에 출력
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

PORT = 8611
OUT = ROOT / "logs" / "shots"
THEMES = ("manuscript", "seonjang", "passport", "giftwrap")
WIDTHS = (900, 375)
HOME = (37.48525, 126.90148)  # demo 기준점 (구로디지털단지역)
# (코드, 이름, 위도·경도 차이). 111009는 demo에 등록된 도서관이라 '등록됨'
LIBS = [
    ("111009", "서울특별시교육청구로도서관", 0.002, 0.001),
    ("900101", "구로꿈나무어린이도서관", 0.0015, -0.002),
    ("900102", "구로구립 아주 긴 이름의 작은도서관 디지털단지분관", -0.003, 0.002),
    ("900103", "신도림도서관", 0.004, -0.004),
    ("900104", "개봉도서관", -0.005, -0.006),
    ("900105", "가리봉작은도서관", 0.006, 0.003),
    ("900106", "대림도서관", -0.007, 0.007),
    ("900107", "구로중앙도서관", 0.008, -0.001),
    ("111525", "신대방누리도서관", -0.002, 0.009),
]

MEASURE_JS = """() => {
  const rows = [...document.querySelectorAll('[class*="st-key-s_near_row_"], [class*="st-key-s_near_pick_"]')];
  return rows.map(r => {
    const rb = r.getBoundingClientRect();
    const p = r.querySelector('[data-testid="stMarkdown"] p');
    const md = r.querySelector('[data-testid="stMarkdown"]');
    const btn = r.querySelector('[data-testid^="stBaseButton-"]');
    const cap = r.querySelector('[data-testid="stCaptionContainer"]');
    const box = e => e && e.getBoundingClientRect();
    const name = r.querySelector('.nb-near-name'), dist = r.querySelector('.nb-near-dist');
    const pb = box(p), bb = box(btn), cb = box(cap), db_ = box(dist);
    const mds = md && getComputedStyle(md);
    const ps = p && getComputedStyle(p);
    return {
      key: [...r.classList].find(c => c.startsWith('st-key-')),
      row_h: Math.round(rb.height * 10) / 10,
      row_bottom: Math.round(rb.bottom),
      name_top: pb && Math.round(pb.top - rb.top), name_bottom: pb && Math.round(pb.bottom - rb.top),
      name_text: p && p.innerText,
      name_ellipsis: name && name.scrollWidth > name.clientWidth + 1,
      dist_visible: !!(db_ && db_.width > 0 && bb && db_.right <= bb.left),
      md_margin_bottom: mds && mds.marginBottom, p_margin: ps && ps.margin,
      btn_top: bb && Math.round(bb.top - rb.top), btn_h: bb && Math.round(bb.height),
      btn_w: bb && Math.round(bb.width), btn_right: bb && Math.round(bb.right), btn_text: btn && btn.innerText,
      cap_top: cb && Math.round(cb.top - rb.top), cap_h: cb && Math.round(cb.height),
    };
  });
}"""


TREE_JS = """(sel) => {
  const root = document.querySelector(sel);
  const out = [];
  const walk = (e, d) => {
    if (d > 7) return;
    const s = getComputedStyle(e), b = e.getBoundingClientRect();
    out.push(' '.repeat(d * 2) + e.tagName.toLowerCase() + ' ' + (e.dataset.testid || '') + ' '
      + [...e.classList].filter(c => c.startsWith('st-key')).join(' ')
      + ` h=${Math.round(b.height)} top=${Math.round(b.top)} disp=${s.display} pos=${s.position}`
      + ` mt=${s.marginTop} mb=${s.marginBottom} pt=${s.paddingTop} pb=${s.paddingBottom}`
      + ` minh=${s.minHeight} hgt=${s.height} ovf=${s.overflow} flex=${s.flex} ai=${s.alignItems}`);
    [...e.children].forEach(c => walk(c, d + 1));
  };
  walk(root.parentElement, 0);
  return out.join('\\n');
}"""


def seed() -> None:
    db.migrate()
    with db.connect() as conn:
        conn.execute("DELETE FROM libraries")
        for code, name, dlat, dlon in LIBS:
            conn.execute(
                "INSERT INTO libraries (lib_code, lib_name, address, region, latitude, longitude, synced_at) "
                "VALUES (%s, %s, %s, 11, %s, %s, now())",
                (code, name, "서울특별시 구로구", HOME[0] + dlat, HOME[1] + dlon))


def set_theme(theme_id: str) -> None:
    demo = json.loads((PROFILE_DIR / "demo.json").read_text(encoding="utf-8"))
    profile_store.save_profile({**demo, "ui_theme": theme_id})


def open_near(page) -> None:
    page.goto(f"http://localhost:{PORT}/libraries")
    page.wait_for_timeout(5000)  # 표지 애니메이션이 끝날 때까지
    page.get_by_role("tab", name="근처에서 찾기").click()
    page.wait_for_selector('[class*="st-key-s_near_row_"]', timeout=30000)
    page.wait_for_timeout(2500)


def pick_on_map(page) -> None:
    """지도에서 도서관 점 하나를 눌러 '고른 도서관' 줄을 만든다 (가까운 순 세 번째 점)."""
    frame = page.frame_locator('.st-key-s_map_box iframe').first
    dots = frame.locator('path.leaflet-interactive')
    if dots.count() > 2:
        dots.nth(2).click(force=True)
        page.wait_for_selector('[class*="st-key-s_near_pick_"]', timeout=20000)
        page.wait_for_timeout(1500)


def main() -> None:
    measure_only = "--measure-only" in sys.argv
    OUT.mkdir(parents=True, exist_ok=True)
    seed()
    env = {**os.environ, "NEXTBOOK_DB_SCHEMA": SCHEMA, "PYTHONPATH": str(ROOT / "src")}
    server = subprocess.Popen(
        [sys.executable, "-m", "streamlit", "run", str(ROOT / "app" / "streamlit_app.py"),
         "--server.headless", "true", "--server.port", str(PORT), "--browser.gatherUsageStats", "false"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(6)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge")  # Windows 기본 Edge (Playwright 브라우저 내려받기 없이)
            for theme_id in THEMES if not measure_only else THEMES[:1]:
                set_theme(theme_id)
                for width in WIDTHS:
                    page = browser.new_page(viewport={"width": width, "height": 1400})
                    open_near(page)
                    pick_on_map(page)
                    if "--tree" in sys.argv:
                        for sel in ('.st-key-s_near_row_111009', '.st-key-s_near_row_900101'):
                            print(page.evaluate(TREE_JS, sel))
                        return
                    rows = page.evaluate(MEASURE_JS)
                    print(f"\n== {theme_id} {width}px")
                    for r in rows:
                        print(" ", json.dumps(r, ensure_ascii=False))
                    target = page.locator(".st-key-s_near_list")
                    target.scroll_into_view_if_needed()
                    target.screenshot(path=str(OUT / f"near_{theme_id}_{width}.png"))
                    page.close()
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')


if __name__ == "__main__":
    main()
