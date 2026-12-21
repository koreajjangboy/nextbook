"""모든 페이지의 버튼·글자 입력 칸을 실제 브라우저(Playwright, Edge)로 열어 계산된 스타일을 재고,
테마가 입혀지지 않은 것(Streamlit 기본 모양: 흰 바탕, 기본 글꼴, 기본 글자색, 기본 강조색)을 찾는다.
모서리 모양은 v7 디자인(둥근 입력·버튼)을 따르므로 보지 않는다.

임시 DB 스키마에 demo 프로필과 가짜 도서관을 넣고 Streamlit을 띄운다. 끝나면 스키마를 지운다.
외부 API는 부르지 않는다 (검색 버튼 등은 누르지 않음, 정보나루는 DATA4LIBRARY_MODE=cache로 저장된 응답만).
실행: uv run python scripts/shot_controls.py [테마 ...] [--page=이름] [--all] [--tree]
      (--page: PAGES의 이름 하나만, --all: 문제없는 요소도 출력, --tree: 펼친 고르기 목록의 구조 출력)
결과: logs/shots/controls_<theme>_<page>.png, 테마가 안 입혀진 요소 목록은 화면에 출력 (없으면 '모두 테마 적용')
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

PORT = 8612
OUT = ROOT / "logs" / "shots"
THEMES = ("manuscript", "seonjang", "passport", "giftwrap")
HOME = (37.48525, 126.90148)
LIBS = [
    ("111009", "서울특별시교육청구로도서관", 0.002, 0.001),
    ("111314", "서울도서관", 0.05, 0.08),
    ("111525", "신대방누리도서관", -0.002, 0.009),
    ("900101", "구로꿈나무어린이도서관", 0.0015, -0.002),
]
# (이름, 주소, 열고 나서 할 일)
PAGES = [
    ("inbox", "", "inbox_demo"),
    ("search", "search", None),
    ("favorites", "favorites", None),
    ("settings", "settings", None),
    ("libraries", "libraries", None),
    ("libraries_search", "libraries", "search"),  # 이름으로 검색 결과 목록 (DB만 읽음, 정보나루 호출 없음)
    ("libraries_near", "libraries", "near"),
    ("preferences", "preferences", None),
    # 도서 정보(U-11, 메뉴에 없음): 뒤로 버튼 + 표지·서지·내 책장 표시. demo 즐겨찾기의 책, 빠진 서지는 상세 캐시에서
    ("book", "book?isbn=9788994405216", None),
    ("book_add", "book?isbn=9791156644781", None),  # 즐겨찾기가 아닌 책: '내 책장에 담기' 버튼
    ("book_none", "book", None),  # ISBN 없음: 안내 + '도서 검색으로' 버튼
    ("settings_dropdown", "settings", "dropdown"),  # '제외할 주제' 고르기 목록을 펼친 모습
]

# 버튼·입력 칸마다 계산된 스타일. 테마 변수 값(--nb-*)과 비교해 테마가 안 입혀진 것을 고른다
AUDIT_JS = """() => {
  const root = getComputedStyle(document.querySelector('.stApp') || document.body);
  const v = n => root.getPropertyValue(n).trim();
  const probe = document.createElement('div');
  document.body.appendChild(probe);
  const rgb = c => { probe.style.color = ''; probe.style.color = c; return getComputedStyle(probe).color; };
  const theme = {
    paper: rgb(v('--nb-paper')), deep: rgb(v('--nb-paper-deep')), ink: rgb(v('--nb-ink')),
    soft: rgb(v('--nb-ink-soft')), accent: rgb(v('--nb-accent')), accentInk: rgb(v('--nb-accent-ink')),
    rule: rgb(v('--nb-rule')), font: v('--nb-font-body'),
  };
  probe.remove();
  const key = e => { for (let x = e; x; x = x.parentElement) {
    const k = [...(x.classList || [])].find(c => c.startsWith('st-key-')); if (k) return k.slice(7); } return ''; };
  const visible = e => { const b = e.getBoundingClientRect(); return b.width > 2 && b.height > 2; };
  const out = [];
  const add = (kind, e, box) => {
    if (!visible(e)) return;
    // 글자색·글꼴은 실제 글자를 그리는 가장 안쪽 요소(버튼 안 p·span 등)에서 잰다
    const leaf = [...e.querySelectorAll('*')].reverse().find(x => x.children.length === 0 && x.textContent.trim()) || e;
    const s = getComputedStyle(box || e), t = getComputedStyle(e.tagName === 'INPUT' || e.tagName === 'TEXTAREA' ? e : leaf);
    out.push({kind, testid: e.dataset.testid || (box && box.dataset.testid) || '', key: key(e),
      text: (e.innerText || e.value || e.placeholder || e.getAttribute('aria-label') || '').trim().slice(0, 30),
      bg: s.backgroundColor, bgimg: s.backgroundImage.slice(0, 40), border: s.borderTopColor + ' ' + s.borderTopWidth,
      bottom: s.borderBottomColor + ' ' + s.borderBottomWidth, radius: s.borderTopLeftRadius,
      color: t.color, font: t.fontFamily.slice(0, 40), sidebar: !!e.closest('[data-testid="stSidebar"]'),
      disabled: !!e.disabled});
  };
  // react-aria의 화면 낭독기용 'Dismiss' 버튼은 화면에 보이지 않으므로(clip) 뺀다
  document.querySelectorAll('button').forEach(b => { if (b.getAttribute('aria-label') !== 'Dismiss') add('button', b); });
  document.querySelectorAll('[role="option"]').forEach(o => add('option', o, o.closest('[role="listbox"]') || o));
  document.querySelectorAll('input[type="text"], input:not([type]), input[type="number"], input[type="password"], textarea')
    .forEach(i => add('input', i, i.closest('[data-testid="stTextInputRootElement"], [data-testid="stNumberInputContainer"], [data-testid="stTextAreaRootElement"], [role="group"]') || i));
  return {theme, items: out};
}"""


POPOVER_JS = """() => {
  const out = [];
  for (let e = document.querySelector('[role="option"]'); e && e !== document.body; e = e.parentElement) {
    const s = getComputedStyle(e);
    out.push(e.tagName.toLowerCase() + ' testid=' + (e.dataset.testid || '') + ' role=' + (e.getAttribute('role') || '')
      + ' class=' + [...e.classList].join('.').slice(0, 60) + ` bg=${s.backgroundColor} radius=${s.borderTopLeftRadius}`
      + ` border=${s.borderTopWidth} ${s.borderTopColor} shadow=${s.boxShadow.slice(0, 30)} font=${s.fontFamily.slice(0, 20)}`);
  }
  return out.join('\\n');
}"""


def problems(theme: dict, item: dict) -> list[str]:
    """테마가 안 입혀졌다고 볼 만한 점."""
    bad = []
    # 모서리 반경은 보지 않음: v7 디자인(base.css 'v7 디자인' 절)이 둥근 입력·버튼을 씀 (12/21)
    if item["bg"] in ("rgb(255, 255, 255)", "rgb(240, 242, 246)", "rgb(255, 75, 75)", "rgb(14, 17, 23)", "rgb(38, 39, 48)"):
        bad.append(f"Streamlit 기본 바탕 {item['bg']}")
    if item["font"].startswith('"Source Sans"') or item["font"].startswith("Source Sans"):
        bad.append(f"기본 글꼴 {item['font']}")
    if item["color"] in ("rgb(49, 51, 63)", "rgb(250, 250, 250)", "rgb(255, 75, 75)") and not item["disabled"]:
        bad.append(f"기본 글자색 {item['color']}")
    if "rgb(255, 75, 75)" in item["border"] or "rgb(255, 75, 75)" in item["bottom"]:
        bad.append("기본 강조색 테두리")
    return bad


def seed() -> None:
    db.migrate()
    with db.connect() as conn:
        conn.execute("DELETE FROM libraries")
        for code, name, dlat, dlon in LIBS:
            conn.execute(
                "INSERT INTO libraries (lib_code, lib_name, address, region, latitude, longitude, synced_at) "
                "VALUES (%s, %s, %s, 11, %s, %s, now())",
                (code, name, "서울특별시 구로구", HOME[0] + dlat, HOME[1] + dlon))
        # 신착 정보가 없는 도서관 (순위 목록의 '신착 없음' 표시가 화면에 나오게, U-2)
        conn.execute("INSERT INTO library_arrival_support (lib_code, provides, basis) VALUES "
                     "('111009', false, 'libCodeErr'), ('111314', false, 'libTypeErr'), ('111525', true, 'cache')")


def set_theme(theme_id: str) -> None:
    demo = json.loads((PROFILE_DIR / "demo.json").read_text(encoding="utf-8"))
    profile_store.save_profile({**demo, "ui_theme": theme_id})


def main() -> None:
    themes = [a for a in sys.argv[1:] if a in THEMES] or list(THEMES)
    OUT.mkdir(parents=True, exist_ok=True)
    seed()
    sys.path.insert(0, str(ROOT / "scripts"))
    import seed_inbox_demo  # 임시 스키마에 inbox_demo 예시 판단 기록 (가짜 판단, 외부 호출 없음)
    seed_inbox_demo.seed()
    # 정보나루는 저장된 응답만 (캐시 전용). 즐겨찾기·도서 정보 페이지는 화면을 열기만 해도 조회하므로
    env = {**os.environ, "NEXTBOOK_DB_SCHEMA": SCHEMA, "PYTHONPATH": str(ROOT / "src"), "DATA4LIBRARY_MODE": "cache"}
    server = subprocess.Popen(
        [sys.executable, "-m", "streamlit", "run", str(ROOT / "app" / "streamlit_app.py"),
         "--server.headless", "true", "--server.port", str(PORT), "--browser.gatherUsageStats", "false"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    total = 0
    try:
        time.sleep(6)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge")
            for theme_id in themes:
                set_theme(theme_id)
                only = [a.split("=", 1)[1] for a in sys.argv if a.startswith("--page=")]
                for name, path, action in PAGES:
                    if only and name not in only:
                        continue
                    # 스크롤 영역이 페이지가 아니라 stMain이라 화면을 길게 열어 한 장에 다 담는다
                    page = browser.new_page(viewport={"width": 900, "height": 4000})
                    page.goto(f"http://localhost:{PORT}/{path}")
                    page.wait_for_timeout(5500)  # 표지 애니메이션이 끝날 때까지
                    if action == "inbox_demo":  # 예시 판단 기록이 있는 사용자로 (카드·승인 버튼이 보이게)
                        box = page.locator(".st-key-i_user_id input")
                        box.fill("inbox_demo")
                        box.press("Enter")
                        page.wait_for_timeout(4000)
                    if action == "dropdown":
                        page.locator(".st-key-s_ex_kdc input").click()
                        page.wait_for_timeout(1500)
                        if "--tree" in sys.argv:  # 펼친 목록에서 body까지 올라가며 구조와 모양
                            print(page.evaluate(POPOVER_JS))
                    if action == "search":  # '도서관'으로 검색 → 등록된 3곳은 '등록됨', 나머지 1곳은 '등록'
                        # v7: 처음에는 '근처에서 찾기' 탭이 열려 있으므로 '이름으로 검색' 탭으로 옮김
                        page.get_by_role("tab", name="이름으로 검색").click()
                        page.wait_for_timeout(3000)
                        box = page.locator(".st-key-s_search_q input")
                        box.fill("도서관")
                        box.press("Enter")
                        page.wait_for_timeout(3000)
                    if action == "near":
                        page.get_by_role("tab", name="근처에서 찾기").click()
                        page.wait_for_timeout(4000)
                    result = page.evaluate(AUDIT_JS)
                    page.screenshot(path=str(OUT / f"controls_{theme_id}_{name}.png"), full_page=True)
                    for item in result["items"]:
                        bad = problems(result["theme"], item)
                        if bad or "--all" in sys.argv:
                            total += bool(bad)
                            where = "사이드바" if item["sidebar"] else "본문"
                            print(f"[{theme_id}/{name}/{where}] {item['kind']} {item['testid']} key={item['key']} "
                                  f"'{item['text']}': {', '.join(bad) or 'OK'}")
                            if "--all" in sys.argv or bad:
                                print("    ", json.dumps({k: item[k] for k in ("bg", "border", "bottom", "radius", "color", "font")},
                                                         ensure_ascii=False))
                    page.close()
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
    print(f"\n테마가 안 입혀진 요소 {total}개" if total else "\n모두 테마 적용")


if __name__ == "__main__":
    main()
