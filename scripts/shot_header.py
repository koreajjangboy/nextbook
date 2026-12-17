"""휴대폰 폭 상단 바(U-7)를 실제 브라우저(Edge, Playwright)에서 찍고 잰다.

테마 4종 × 폭 320·375·768px(+ 데스크톱 1100px 비교용)에서 환경설정 페이지를 열어
스크롤 전·스크롤 뒤를 찍는다 (logs/shots/header_<theme>_<폭>_<0top|1scrolled|2menu>.png).
확인하는 것 (글자는 본문의 보이는 글자 조각마다 실제 그려진 상자로 잼):
- 휴대폰 폭(≤34rem, 320·375): 상단 바(stHeader)가 테마 띠(--nb-topbar)로 불투명하게 칠해져, 스크롤한 글은
  바 밑으로 들어감. 스크롤 전에는 바 밑에 깔린 글자가 없음
- 바가 투명한 폭(768·1100)에서는 메뉴 열기 버튼이 글자 위에 겹치지 않음 (스크롤 전·뒤)
- 사이드바 열기 버튼(stExpandSidebarButton)이 보이고, 스크롤한 상태에서 눌러 메뉴가 열리며 사이드바가 바 위에 그려짐
- 넓은 화면(768·1100)에서 상단 바는 예전처럼 투명
실행: .venv/Scripts/python.exe scripts/shot_header.py [테마 id ...] [--dom] [--before]
  --before: 고치기 전 모습(투명한 바)을 브라우저에서 덮어씌워 검사가 겹침을 잡는지 확인 (logs/shots/header_before_*.png)
임시 DB 스키마(shot_controls와 같은 준비), 외부 호출 없음.
"""

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import shot_controls as sc  # noqa: E402  (임시 스키마를 정하고 seed·set_theme을 줌)
from playwright.sync_api import sync_playwright  # noqa: E402

from nextbook import db  # noqa: E402

PORT = 8614
WIDTHS = (320, 375, 768)
DESKTOP = 1100
HEIGHT = 640
PHONE_MAX = 544  # base.css의 @media (max-width: 34rem): 종이가 화면 폭을 다 채우는 폭

DOM_JS = """() => {
  const h = document.querySelector('[data-testid="stHeader"]');
  const out = [];
  const walk = (e, d) => {
    const s = getComputedStyle(e), b = e.getBoundingClientRect();
    out.push(' '.repeat(d * 2) + e.tagName.toLowerCase() + ' testid=' + (e.dataset.testid || '')
      + ' class=' + [...e.classList].join('.').slice(0, 40)
      + ` box=${Math.round(b.x)},${Math.round(b.y)} ${Math.round(b.width)}x${Math.round(b.height)}`
      + ` pos=${s.position} z=${s.zIndex} bg=${s.backgroundColor} disp=${s.display}`);
    if (d < 6) [...e.children].forEach(c => walk(c, d + 1));
  };
  if (h) walk(h, 0);
  const x = document.querySelector('[data-testid="stExpandSidebarButton"]');
  out.push('expand: ' + (x ? (() => { const b = x.getBoundingClientRect(); let p = x, path = [];
    while (p && p !== document.body) { path.push((p.dataset.testid || p.tagName.toLowerCase())); p = p.parentElement; }
    return `${Math.round(b.x)},${Math.round(b.y)} ${Math.round(b.width)}x${Math.round(b.height)} path=` + path.join(' < '); })() : 'none'));
  const m = document.querySelector('[data-testid="stMainBlockContainer"]').getBoundingClientRect();
  out.push(`block: top=${Math.round(m.top)} left=${Math.round(m.left)} w=${Math.round(m.width)}`);
  return out.join('\\n');
}"""

# 상단 바 모양과 본문 글자(글자 조각마다 실제 그려진 상자)가 바·메뉴 열기 버튼과 겹치는지.
# 바가 불투명하면 바 밑으로 들어간 글은 '스크롤해서 넘어간 글'이라 괜찮고, 스크롤 전에 바 밑에 깔린 글만 문제.
# 바가 투명하면 버튼과 겹치는 글자가 있으면 문제 (글 위에 버튼이 얹혀 보임)
STATE_JS = """() => {
  const h = document.querySelector('[data-testid="stHeader"]');
  const hs = getComputedStyle(h), hb = h.getBoundingClientRect();
  const root = getComputedStyle(document.querySelector('.stApp'));
  const probe = document.createElement('div'); document.body.appendChild(probe);
  const rgb = c => { probe.style.color = ''; probe.style.color = c; return getComputedStyle(probe).color; };
  probe.style.background = root.getPropertyValue('--nb-topbar').trim();
  const topbar = getComputedStyle(probe).backgroundColor;  // 테마 바 바탕의 맨 아래 색
  probe.remove();
  const x = document.querySelector('[data-testid="stExpandSidebarButton"]');
  const xb = x ? x.getBoundingClientRect() : null;
  const texts = [];
  const walker = document.createTreeWalker(document.querySelector('[data-testid="stMainBlockContainer"]'), NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    // 보이지 않는 글자(애니메이션이 끝나 visibility: hidden이 된 표지 글자 등)는 빼고
    if (!n.textContent.trim() || !n.parentElement.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})) continue;
    const r = document.createRange(); r.selectNodeContents(n);
    for (const b of r.getClientRects()) if (b.width > 1 && b.height > 1 && b.bottom > 0)
      texts.push({t: n.textContent.trim().slice(0, 12), x: b.left, y: b.top, r: b.right, b: b.bottom});
  }
  const hit = (a, m) => a.x < m.right + m.pad && a.r > m.left - m.pad && a.y < m.bottom + m.pad && a.b > m.top - m.pad;
  const underButton = xb ? texts.filter(a => hit(a, {left: xb.left, right: xb.right, top: xb.top, bottom: xb.bottom, pad: 4})) : [];
  const underBar = texts.filter(a => a.y < hb.bottom - 1 && a.b > hb.top);
  const main = document.querySelector('[data-testid="stMain"]');
  const opaque = /^rgb\\(/.test(hs.backgroundColor);
  return {
    headerBg: hs.backgroundColor, topbar, opaque, headerH: Math.round(hb.height),
    headerImg: hs.backgroundImage.slice(0, 26),
    headerBorder: hs.borderBottomWidth + ' ' + hs.borderBottomColor,
    expand: xb ? [Math.round(xb.x), Math.round(xb.y), Math.round(xb.width), Math.round(xb.height)] : null,
    expandVisible: !!(xb && xb.width > 0 && getComputedStyle(x).visibility === 'visible'),
    underButton: underButton.map(a => a.t).slice(0, 3), underBar: underBar.map(a => a.t).slice(0, 3),
    scrollTop: main ? Math.round(main.scrollTop) : -1,
  };
}"""


def scroll_down(page) -> None:
    """스크롤 영역(stMain)을 끝까지 (페이지가 짧아 끝까지 가도 몇백 px)."""
    page.evaluate("() => { const m = document.querySelector('[data-testid=\"stMain\"]'); m.scrollTo(0, m.scrollHeight); }")
    page.wait_for_timeout(400)


BEFORE_CSS = """[data-testid="stHeader"], [data-testid="stHeader"] [data-testid="stToolbar"]
  { background: transparent !important; border: none !important; height: 3.75rem !important; min-height: 3.75rem !important; }"""


def check_width(browser, theme_id: str, width: int, failures: list[str], dom: bool, before: bool = False) -> None:
    page = browser.new_page(viewport={"width": width, "height": HEIGHT})
    page.goto(f"http://localhost:{PORT}/preferences")
    page.wait_for_timeout(5500)  # 표지 애니메이션이 끝날 때까지
    label = "header_before" if before else "header"
    if before:  # 고치기 전 모습(투명한 60px 바)으로 되돌려 검사가 문제를 잡는지 봄
        page.add_style_tag(content=BEFORE_CSS)
        page.wait_for_timeout(200)
    shot = lambda moment: page.screenshot(path=str(sc.OUT / f"{label}_{theme_id}_{width}_{moment}.png"))
    if dom:
        print(f"--- {theme_id} {width}px ---\n" + page.evaluate(DOM_JS))
    top = page.evaluate(STATE_JS)
    shot("0top")
    scroll_down(page)
    scrolled = page.evaluate(STATE_JS)
    shot("1scrolled")
    print(f"[{theme_id}/{width}] 스크롤 전 {top}\n    스크롤 뒤 {scrolled}")
    tag = f"{theme_id}/{width}"
    if width > PHONE_MAX:  # 종이 양옆에 책상이 보이는 폭(태블릿·데스크톱): 상단 바는 예전처럼 투명
        if scrolled["opaque"]:
            failures.append(f"{tag}: 넓은 화면인데 상단 바가 칠해짐 ({scrolled['headerBg']})")
    else:  # 휴대폰: 바가 테마 띠(--nb-topbar, 불투명)로 칠해짐
        if not scrolled["opaque"] or scrolled["headerBg"] != scrolled["topbar"]:
            failures.append(f"{tag}: 상단 바 바탕 {scrolled['headerBg']} ≠ 테마 바 {scrolled['topbar']}")
    if scrolled["scrollTop"] < 60:
        failures.append(f"{tag}: 충분히 스크롤되지 않음 ({scrolled['scrollTop']})")
    for when, st in (("스크롤 전", top), ("스크롤 뒤", scrolled)):
        if not st["opaque"] and st["underButton"]:
            failures.append(f"{tag}: {when} 메뉴 열기 버튼이 글자 위에 겹침 {st['underButton']}")
    if top["opaque"] and top["underBar"]:
        failures.append(f"{tag}: 스크롤 전 글자가 상단 바 밑에 깔림 {top['underBar']}")
    if width >= DESKTOP:
        pass  # 데스크톱은 사이드바가 펼쳐져 있어 열기 버튼이 없음
    elif not scrolled["expandVisible"]:
        failures.append(f"{tag}: 사이드바 열기 버튼이 안 보임")
    else:  # 눌러서 메뉴가 열리고, 열린 사이드바가 상단 바보다 위에 그려지는지 (스크롤한 상태에서)
        page.locator('[data-testid="stExpandSidebarButton"]').click()
        page.wait_for_timeout(900)
        opened = page.evaluate("""() => { const s = document.querySelector('[data-testid="stSidebar"]');
          const b = s.getBoundingClientRect(); const e = document.elementFromPoint(b.left + 40, 20);
          return {x: Math.round(b.x), w: Math.round(b.width),
            nav: [...document.querySelectorAll('[data-testid="stSidebarNavLink"]')].filter(a => a.getBoundingClientRect().width > 0).length,
            sidebarOnTop: !!(e && e.closest('[data-testid="stSidebar"]'))}; }""")
        shot("2menu")
        print(f"    메뉴 열기 {opened}")
        if opened["x"] < 0 or opened["w"] < 200 or opened["nav"] == 0 or not opened["sidebarOnTop"]:
            failures.append(f"{tag}: 메뉴가 제대로 열리지 않음 {opened}")
    page.close()


def main() -> None:
    themes = [a for a in sys.argv[1:] if a in sc.THEMES] or list(sc.THEMES)
    dom = "--dom" in sys.argv
    sc.OUT.mkdir(parents=True, exist_ok=True)
    sc.seed()
    env = {**os.environ, "NEXTBOOK_DB_SCHEMA": sc.SCHEMA, "PYTHONPATH": str(ROOT / "src")}
    server = subprocess.Popen(
        [sys.executable, "-m", "streamlit", "run", str(ROOT / "app" / "streamlit_app.py"),
         "--server.headless", "true", "--server.port", str(PORT), "--browser.gatherUsageStats", "false"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    failures: list[str] = []
    try:
        time.sleep(6)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge")
            for theme_id in themes:
                sc.set_theme(theme_id)
                for width in (*WIDTHS, DESKTOP):
                    check_width(browser, theme_id, width, failures, dom, "--before" in sys.argv)
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{sc.SCHEMA}" CASCADE')
    print("\n".join(["", *failures]) if failures else
          "\n상단 바 모두 확인 (휴대폰 폭은 바가 테마 띠라 글이 버튼 밑으로 비치지 않고 스크롤 전 글을 가리지 않음, "
          "넓은 화면은 투명 그대로이고 버튼이 글자와 겹치지 않음, 스크롤한 상태에서 메뉴가 열림)")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
