"""config.toml의 primaryColor(한 가지 색)가 화면에 남는 곳을 찾는다 (U-6 강조색을 테마별로).

방법: Streamlit을 명령줄 --theme.primaryColor로 표시용 자홍(#ff00ff)을 넣어 띄운다(config.toml은 그대로).
테마 CSS는 보라·자홍 계열을 쓰지 않으므로(check_theme.py가 막음) 화면에서 자홍 계열 색이 보이면
그곳은 테마 CSS가 덮지 못해 primaryColor가 남은 곳이다. 테마 4종 × 앱 모든 페이지(shot_controls.PAGES)
+ 위젯 모음(scripts/accent_gallery.py: 슬라이더·토글·진행 표시·스피너 등 앱에 아직 없는 위젯)에서
  1) 평소 화면의 모든 요소(::before·::after 포함)
  2) Tab 키로 포커스를 옮길 때마다 포커스 요소와 그 위·아래 요소
  3) 마우스를 올린 상태(탭, 체크박스, 라디오, 펼침 목록 제목, 메뉴 링크, 버튼, 입력 칸, 링크)
  4) 고르기 목록을 펼친 상태, 스피너가 도는 상태
를 계산된 스타일로 재서 자홍이 남은 곳을 모아 출력한다.

임시 DB 스키마(shot_controls와 같은 demo 데이터), 외부 API 호출 없음.
실행: .venv/Scripts/python.exe scripts/check_accent.py [테마 ...] [--page=이름]
      --shots --label=before|after : 표시용 색 없이(실제 config.toml) Tab 포커스 모습을 종류별로 잘라
                                     logs/shots/accent_<label>_<theme>_<종류>.png 로 남김
      --compare : before·after 조각을 테마마다 한 장(logs/shots/accent_compare_<theme>.png)으로 나란히
결과: 남은 곳이 없으면 'primaryColor 남은 곳 없음', 있으면 목록과 개수 (종료 코드 1)
"""

import base64
import os
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.stdout.reconfigure(errors="replace")

import shot_controls as sc  # noqa: E402  (임시 스키마 이름·demo 데이터·페이지 목록을 같이 씀)
from playwright.sync_api import sync_playwright  # noqa: E402

from nextbook import db  # noqa: E402

SENTINEL = "#ff00ff"
APP_PORT, GALLERY_PORT = 8616, 8617
if "--dom" in sys.argv:  # 구조 보기·스크린샷은 다른 검사와 함께 돌릴 수 있게 다른 포트
    GALLERY_PORT = 8618
if "--shots" in sys.argv:
    APP_PORT, GALLERY_PORT = 8619, 8620
if "--alt" in sys.argv:  # 다른 check_accent 실행과 동시에 돌릴 때
    APP_PORT, GALLERY_PORT = 8621, 8622
OUT = sc.OUT
GALLERY = [("gallery", ""), ("gallery_spin", "spin=1")]
TAB_LIMIT = 90

# 자홍 계열 색을 찾는 도구. url(...) 안(테마 그림 SVG)은 보지 않는다
SCAN_JS = r"""() => {
  if (window.__nb) return;
  const hit = v => {
    if (!v) return false;
    v = v.replace(/url\([^)]*\)/g, '');
    for (const m of v.matchAll(/rgba?\(([\d.]+),\s*([\d.]+),\s*([\d.]+)(?:,\s*([\d.]+))?\)/g)) {
      const r = +m[1], g = +m[2], b = +m[3], a = m[4] === undefined ? 1 : +m[4];
      if (a > 0.02 && r > 100 && b > 100 && g < 0.55 * Math.min(r, b) && Math.abs(r - b) < 70) return true;
    }
    return false;
  };
  const key = e => { for (let x = e; x && x.classList; x = x.parentElement) {
    const k = [...x.classList].find(c => c.startsWith('st-key-')); if (k) return k.slice(7); } return ''; };
  const testid = e => { for (let x = e, i = 0; x && i < 8; x = x.parentElement, i++) if (x.dataset && x.dataset.testid) return x.dataset.testid; return ''; };
  const desc = e => {
    const own = e.dataset && e.dataset.testid ? '' : ' in ' + testid(e);
    const role = e.getAttribute && e.getAttribute('role') ? ` role=${e.getAttribute('role')}` : '';
    const k = key(e);
    return `${e.tagName.toLowerCase()}${e.dataset && e.dataset.testid ? '[' + e.dataset.testid + ']' : ''}${own === ' in ' ? '' : own}${role}${k ? ' key=' + k.replace(/_\d+$/, '_*') : ''}`;
  };
  const visible = e => { const b = e.getBoundingClientRect(); return b.width > 0 && b.height > 0; };
  const check = (e, pseudo) => {
    const s = getComputedStyle(e, pseudo || null);
    if (pseudo && (s.content === 'none' || s.content === 'normal')) return [];
    if (!pseudo && s.display === 'none') return [];
    const out = [], add = (p, v) => { if (hit(v)) out.push({prop: p + (pseudo || ''), value: v.slice(0, 90)}); };
    const sides = ['Top', 'Right', 'Bottom', 'Left'];
    for (const side of sides)
      if (s['border' + side + 'Style'] !== 'none' && parseFloat(s['border' + side + 'Width']) > 0)
        add('border-' + side.toLowerCase(), s['border' + side + 'Color']);
    if (s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) > 0) add('outline', s.outlineColor);
    add('background-color', s.backgroundColor);
    add('background-image', s.backgroundImage);
    add('box-shadow', s.boxShadow);
    const parent = e.parentElement && getComputedStyle(e.parentElement).color;
    if (pseudo || s.color !== parent) add('color', s.color);
    if (e instanceof SVGElement) { add('fill', s.fill); add('stroke', s.stroke); }
    if (e.tagName === 'INPUT' || e.tagName === 'TEXTAREA') add('caret-color', s.caretColor);
    add('text-decoration-color', s.textDecorationLine !== 'none' ? s.textDecorationColor : '');
    add('accent-color', s.accentColor);
    return out;
  };
  const scan = els => {
    const out = [];
    for (const e of els) {
      if (!(e instanceof Element) || !visible(e)) continue;
      for (const pseudo of ['', '::before', '::after'])
        for (const f of check(e, pseudo)) out.push({...f, el: desc(e)});
    }
    return out;
  };
  window.__nb = {
    all: () => scan(document.querySelectorAll('body *')),
    // 포커스 요소가 든 위젯 전체(체크박스·라디오는 숨은 input에 포커스가 있고 보이는 상자는 그 형제)와 그 위 요소
    around: e => {
      if (!e || e === document.body) return [];
      const root = e.closest('[data-testid="stElementContainer"]') || e;
      const els = [e, root, ...root.querySelectorAll('*')];
      for (let x = root.parentElement, i = 0; x && x !== document.body && i < 6; x = x.parentElement, i++) els.push(x);
      return scan(els);
    },
    kind: e => {
      if (!e || e === document.body) return null;
      if (e.closest('[data-testid="stSidebarNavLink"]')) return 'nav';
      if (e.getAttribute('role') === 'tab') return 'tab';
      for (const [t, k] of [['stCheckbox', 'checkbox'], ['stRadio', 'radio'], ['stSlider', 'slider'],
                            ['stCheckbox', 'toggle'], ['stSelectbox', 'selectbox'], ['stMultiSelect', 'multiselect'],
                            ['stTextInput', 'text'], ['stTextArea', 'textarea'], ['stNumberInput', 'number']])
        if (e.closest(`[data-testid="${t}"]`)) return (t === 'stCheckbox' && e.closest('[data-testid="stToggle"]')) ? 'toggle' : k;
      if (e.tagName === 'SUMMARY') return 'expander';
      if (e.matches('[data-testid="stBaseButton-primary"]')) return 'button_primary';
      if (e.matches('[data-testid^="stBaseButton-"]')) return 'button';
      if (e.tagName === 'A') return 'link';
      return null;
    },
    box: e => {
      const c = e.closest('[role="tablist"]') || e.closest('[data-testid="stSidebarNavLink"]')
        || (e.tagName === 'SUMMARY' ? e : null) || e.closest('[data-testid="stElementContainer"]') || e;
      const r = c.getBoundingClientRect(), f = e.getBoundingClientRect();
      const top = Math.max(Math.min(r.top, f.top) - 10, f.top - 60);
      const bottom = Math.min(Math.max(r.bottom, f.bottom) + 10, f.bottom + 60);
      return {x: Math.max(0, Math.min(r.left, f.left) - 10), y: Math.max(0, top),
              width: Math.min(Math.max(r.right, f.right) + 10, innerWidth) - Math.max(0, Math.min(r.left, f.left) - 10),
              height: bottom - Math.max(0, top)};
    },
  };
}"""

STRIP_U6_JS = r"""() => {
  let n = 0;
  for (const s of document.querySelectorAll('style')) {
    const t = s.textContent, a = t.indexOf('/* ---- 포커스·선택 표시는 테마 강조색 (U-6)'), b = t.indexOf('/* 접는 목록 */');
    if (a >= 0 && b > a) { s.textContent = t.slice(0, a) + t.slice(b); n++; }
  }
  return n;
}"""

HOVER = ['[role="tab"]', '[data-testid="stCheckbox"] label', '[data-testid="stRadio"] label',
         '[data-testid="stExpander"] summary', '[data-testid="stSidebarNavLink"]', '[data-testid^="stBaseButton-"]',
         '[data-testid="stTextInputRootElement"]', '[data-testid="stSelectbox"] [role="group"]',
         '[data-testid="stSlider"] [role="slider"]', '[data-testid="stMainBlockContainer"] a']


def set_theme(theme_id: str) -> None:
    """demo와 inbox_demo(알림함 예시 사용자) 둘 다 그 테마로. 알림함은 보고 있는 사용자의 책을 따르므로
    inbox_demo도 바꿔야 알림함 화면이 그 테마로 그려진다."""
    from nextbook import profile_store

    sc.set_theme(theme_id)
    profile = profile_store.load_profile("inbox_demo")
    if profile:
        profile_store.save_profile({**profile, "ui_theme": theme_id})


def start(script: Path, port: int, sentinel: bool) -> subprocess.Popen:
    env = {**os.environ, "NEXTBOOK_DB_SCHEMA": sc.SCHEMA, "PYTHONPATH": str(ROOT / "src")}
    args = [sys.executable, "-m", "streamlit", "run", str(script), "--server.headless", "true",
            "--server.port", str(port), "--browser.gatherUsageStats", "false"]
    if sentinel:
        args += ["--theme.primaryColor", SENTINEL]
    return subprocess.Popen(args, cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def visits(theme_id: str, only: list[str]):
    """(이름, 주소, 열고 나서 할 일). 앱 페이지 + 위젯 모음."""
    for name, path, action in sc.PAGES:
        if not only or name in only:
            yield name, f"http://localhost:{APP_PORT}/{path}", action
    for name, query in GALLERY:
        if not only or name in only:
            yield name, f"http://localhost:{GALLERY_PORT}/?theme={theme_id}&{query}", None


def open_page(browser, url: str, action: str | None):
    page = browser.new_page(viewport={"width": 900, "height": 4000})
    page.goto(url)
    page.wait_for_timeout(5500 if str(APP_PORT) in url else 4000)
    page.mouse.move(899, 3999)  # 마우스가 무엇 위에도 있지 않게
    if action == "inbox_demo":
        box = page.locator(".st-key-i_user_id input")
        box.fill("inbox_demo")
        box.press("Enter")
        page.wait_for_timeout(4000)
    if action == "search":
        box = page.locator(".st-key-s_search_q input")
        box.fill("도서관")
        box.press("Enter")
        page.wait_for_timeout(3000)
    if action == "near":
        page.get_by_role("tab", name="근처에서 찾기").click()
        page.wait_for_timeout(4000)
    page.mouse.move(899, 3999)
    page.evaluate(SCAN_JS)
    return page


def tab_walk(page, on_focus) -> None:
    """Tab 키로 포커스를 끝까지(또는 TAB_LIMIT번) 옮기며 포커스마다 on_focus(page). 처음 요소로 돌아오면 멈춤."""
    page.locator("body").focus()
    first = None
    for _ in range(TAB_LIMIT):
        page.keyboard.press("Tab")
        page.wait_for_timeout(60)
        ident = page.evaluate("() => { const e = document.activeElement; if (!e || e === document.body) return null;"
                              " if (!e.__nbId) e.__nbId = Math.random().toString(36).slice(2); return e.__nbId; }")
        if ident is None:
            continue
        if first is None:
            first = ident
        elif ident == first:
            break
        on_focus(page)


def find(theme_ids: list[str], only: list[str]) -> int:
    found: dict[tuple, set] = defaultdict(set)
    sample: dict[tuple, str] = {}

    def record(items, state, where):
        for f in items:
            found[(f["el"], f["prop"], state)].add(where)
            sample.setdefault((f["el"], f["prop"], state), f["value"])

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge")
        for theme_id in theme_ids:
            set_theme(theme_id)
            for name, url, action in visits(theme_id, only):
                page = open_page(browser, url, action)
                where = f"{theme_id}/{name}"
                record(page.evaluate("() => window.__nb.all()"), "평소", where)
                if name == "gallery_spin":
                    page.close()
                    continue
                if action == "dropdown":
                    page.locator(".st-key-s_ex_kdc input").click()
                    page.wait_for_timeout(1500)
                    record(page.evaluate("() => window.__nb.all()"), "고르기 목록 펼침", where)
                    page.keyboard.press("ArrowDown")
                    page.wait_for_timeout(300)
                    record(page.evaluate("() => window.__nb.all()"), "고르기 목록 펼침", where)
                    page.keyboard.press("Escape")
                tab_walk(page, lambda p: record(p.evaluate("() => window.__nb.around(document.activeElement)"),
                                                "Tab 포커스", where))
                page.locator("body").focus()
                for sel in HOVER:
                    loc = page.locator(sel)
                    for i in range(min(loc.count(), 2)):
                        try:
                            loc.nth(i).hover(timeout=1500)
                            page.wait_for_timeout(150)
                            record(loc.nth(i).evaluate("e => window.__nb.around(e)"), "마우스 올림", where)
                        except Exception:
                            pass
                page.close()
                print(f"{where} 확인", flush=True)
        browser.close()

    print()
    for (el, prop, state), wheres in sorted(found.items(), key=lambda x: (x[0][2], x[0][0])):
        themes = sorted({w.split("/")[0] for w in wheres})
        pages = sorted({w.split("/")[1] for w in wheres})
        print(f"[{state}] {el} :: {prop}  (테마 {len(themes)}종, 페이지 {', '.join(pages)})")
        print(f"      {sample[(el, prop, state)]}")
    print(f"\nprimaryColor 남은 곳 {len(found)}개" if found else "\nprimaryColor 남은 곳 없음")
    return len(found)


def shots(theme_ids: list[str], only: list[str], label: str) -> None:
    """실제 config.toml 색으로 Tab 포커스 모습을 종류마다 한 장씩 잘라 남긴다."""
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge")
        for theme_id in theme_ids:
            set_theme(theme_id)
            done: set[str] = set()
            for name, url, action in visits(theme_id, only):
                if name == "gallery_spin":
                    continue
                page = open_page(browser, url, action)
                if label == "before":  # 이번에 더한 U-6 덩어리만 빼서 고치기 전 base.css와 같게
                    removed = page.evaluate(STRIP_U6_JS)
                    assert removed, "U-6 덩어리를 찾지 못함"

                def snap(p):
                    kind = p.evaluate("() => window.__nb.kind(document.activeElement)")
                    if not kind or kind in done:
                        return
                    box = p.evaluate("() => window.__nb.box(document.activeElement)")
                    if box["width"] < 4 or box["height"] < 4:
                        return
                    p.wait_for_timeout(200)  # 포커스 전환 효과가 끝나게
                    p.screenshot(path=str(OUT / f"accent_{label}_{theme_id}_{kind}.png"), clip=box)
                    done.add(kind)

                tab_walk(page, snap)
                page.close()
            print(f"{theme_id}: {', '.join(sorted(done))}", flush=True)
        browser.close()


def compare(theme_ids: list[str]) -> None:
    """before·after 조각을 테마마다 한 장으로 나란히."""
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge")
        for theme_id in theme_ids:
            rows = []
            for after in sorted(OUT.glob(f"accent_after_{theme_id}_*.png")):
                kind = after.stem.split(f"accent_after_{theme_id}_", 1)[1]
                before = OUT / f"accent_before_{theme_id}_{kind}.png"
                img = lambda p: (f'<img src="data:image/png;base64,{base64.b64encode(p.read_bytes()).decode()}">'
                                 if p.exists() else "(없음)")
                rows.append(f"<tr><th>{kind}</th><td>{img(before)}</td><td>{img(after)}</td></tr>")
            html = ("<html><body style='font-family:sans-serif;background:#888;margin:8px'>"
                    f"<h3 style='margin:4px'>{theme_id}: Tab 포커스 (왼쪽 바꾸기 전, 오른쪽 바꾼 뒤)</h3>"
                    "<table style='border-collapse:collapse' cellpadding=4>"
                    "<tr><th></th><th>before</th><th>after</th></tr>" + "".join(rows) + "</table></body></html>")
            page = browser.new_page(viewport={"width": 1900, "height": 800})
            page.set_content(html)
            page.screenshot(path=str(OUT / f"accent_compare_{theme_id}.png"), full_page=True)
            page.close()
            print(f"logs/shots/accent_compare_{theme_id}.png ({len(rows)}종)")
        browser.close()


DOM_JS = r"""(sel) => {
  const out = [];
  const walk = (e, d) => {
    if (d > 7) return;
    const s = getComputedStyle(e);
    const attrs = [...e.attributes].filter(a => a.name.startsWith('data-') || a.name === 'role' || a.name.startsWith('aria-'))
      .map(a => `${a.name}=${a.value.slice(0, 20)}`).join(' ');
    out.push('  '.repeat(d) + `${e.tagName.toLowerCase()} ${attrs} | bg=${s.backgroundColor} color=${s.color}`
      + ` border=${s.borderBottomWidth} ${s.borderBottomColor} shadow=${s.boxShadow.slice(0, 50)} h=${Math.round(e.getBoundingClientRect().height)}`);
    [...e.children].forEach(c => walk(c, d + 1));
  };
  const e = document.querySelector(sel);
  if (e) walk(e, 0); else out.push('없음: ' + sel);
  return out.join('\n');
}"""


def dom(selectors: list[str]) -> None:
    """위젯 모음에서 요소 구조와 색 (선택자 고르기용). 포커스 상태는 Tab으로 옮긴 뒤 다시 출력."""
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge")
        page = open_page(browser, f"http://localhost:{GALLERY_PORT}/?theme=passport", None)
        for sel in selectors:
            if sel.startswith("focus:"):  # 'focus:<포커스할 요소>:<출력할 요소>' 키보드로 옮긴 것처럼 포커스한 뒤 출력
                _, target, sel = sel.split(":", 2)
                page.keyboard.press("Shift")
                page.locator(target).first.focus()
                page.wait_for_timeout(300)
            if sel.startswith("tab:"):  # 'tab:<도착할 요소>:<출력할 요소>' Tab 키를 눌러 그 요소까지 옮긴 뒤 출력
                _, target, sel = sel.split(":", 2)
                page.locator("body").focus()
                for _ in range(TAB_LIMIT):
                    page.keyboard.press("Tab")
                    if page.evaluate("t => document.activeElement && document.activeElement.matches(t)", target):
                        break
                page.wait_for_timeout(300)
            print(f"== {sel}")
            print(page.evaluate(DOM_JS, sel))
        browser.close()


def main() -> int:
    theme_ids = [a for a in sys.argv[1:] if a in sc.THEMES] or list(sc.THEMES)
    if "--dom" in sys.argv:
        selectors = [a for a in sys.argv[1:] if not a.startswith("--") and a not in sc.THEMES]
        servers = [start(ROOT / "scripts" / "accent_gallery.py", GALLERY_PORT, True)]
        try:
            time.sleep(6)
            dom(selectors)
        finally:
            servers[0].terminate()
        return 0
    only = [a.split("=", 1)[1] for a in sys.argv if a.startswith("--page=")]
    OUT.mkdir(parents=True, exist_ok=True)
    if "--compare" in sys.argv:
        compare(theme_ids)
        return 0
    take_shots = "--shots" in sys.argv
    label = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--label=")), "after")
    sc.seed()
    import seed_inbox_demo
    seed_inbox_demo.seed()
    servers = [start(ROOT / "app" / "streamlit_app.py", APP_PORT, not take_shots),
               start(ROOT / "scripts" / "accent_gallery.py", GALLERY_PORT, not take_shots)]
    try:
        time.sleep(7)
        if take_shots:
            shots(theme_ids, only, label)
            return 0
        return 1 if find(theme_ids, only) else 0
    finally:
        for s in servers:
            s.terminate()
            s.wait(timeout=10)
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{sc.SCHEMA}" CASCADE')


if __name__ == "__main__":
    sys.exit(main())
