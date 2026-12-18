"""도서 정보 페이지(U-11 Step 2 윗부분, Step 3 주 이용 도서관 목록)를 실제 브라우저(Playwright, Edge)로
네 경우 × 두 폭 × 테마로 찍고 배치를 잰다.
Step 3: 소제목·전날 기준 안내가 있는지, 도서관 칸·상태 도장이 본문 안에 있는지. 거리는 demo 기준점과
실제 도서관 좌표(public.libraries에서 읽기만 해 임시 스키마에 복사).

네 경우: A 표지 있음·즐겨찾기 안 됨(도서 검색 'UML' → 첫 책 표지 누름) / B 표지 있음·즐겨찾기 됨(A에서 '내 책장에 담기')
         C 표지 없음·즐겨찾기 됨(주소로 바로, demo 즐겨찾기의 책) / D 표지 없음·즐겨찾기 안 됨(주소로 바로, 다른 책)
폭: 휴대폰 375px, 넓은 화면 1200px.
잰 것: 표지·내 책장 표시(버튼)가 본문 가운데(±2px)에 있는지, 표지 폭, 가로 넘침 없음, 표지 그림이 실제로 그려졌는지(A·B).
Step 4 테마 꾸밈: 뒤로 버튼·제목 글자가 가려지지 않는지(그 자리의 맨 위 요소), 휴대폰에서 뒤로 버튼이 상단 바(3rem) 아래인지,
바닥 장식·표지 뒤 무대·뒤로 화살표 그림이 그려졌는지.

정보나루는 부르지 않는다: 서버를 DATA4LIBRARY_MODE=cache로 띄워 저장된 응답(data/cache, 예시 캐시)만 읽는다
(도서관별 대출 여부는 캐시가 없으면 '확인 못 함'). 표지 그림은 브라우저가 알라딘에서 받아 그린다(앱과 같음).
임시 DB 스키마에 demo 프로필(테마만 바꿈)과 도서관을 넣고, 끝나면 지운다.
실행: uv run python scripts/shot_book_info.py [테마 ...]
결과: logs/shots/book_info_<theme>_<폭>_<경우>.png, 잰 값과 문제는 화면에 출력 (없으면 '모두 통과')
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

PORT = 8613
OUT = ROOT / "logs" / "shots"
THEMES = ("manuscript", "seonjang", "passport", "giftwrap")
WIDTHS = {"375": (375, 812), "1200": (1200, 900)}
QUERY = "UML"                     # 캐시에 첫 쪽(30권, 표지 주소 포함)이 있는 검색어
FAV_ISBN = "9788936434120"        # demo 즐겨찾기의 책 (상세 캐시 있음)
OTHER_ISBN = "9791156644781"      # 즐겨찾기가 아닌 책 (상세 캐시 있음)

MEASURE_JS = """() => {
  const q = s => document.querySelector(s);
  const box = e => e ? e.getBoundingClientRect() : null;
  const mid = b => b ? (b.left + b.right) / 2 : null;
  const body = box(q('.st-key-bk_body'));
  const cover = box(q('.nb-bookinfo-cover .nb-book-cover'));
  // 도움말(help)이 있는 버튼은 툴팁용 숨은 버튼이 하나 더 있어 보이는 것만
  const favEl = q('.nb-bookinfo-fav')
    || [...document.querySelectorAll('.st-key-bk_fav_add button')].find(b => b.getBoundingClientRect().width > 0);
  const img = q('.nb-bookinfo-cover img');
  const title = q('.nb-bookinfo-title');
  return {
    bodyMid: mid(body), coverMid: mid(cover), coverW: cover && cover.width, coverH: cover && cover.height,
    favMid: mid(box(favEl)), fav: favEl ? favEl.innerText.trim() : null, marked: !!q('.nb-bookinfo-fav'),
    img: !!img, imgLoaded: !!(img && img.complete && img.naturalWidth > 0),
    title: title ? title.innerText.trim() : null, titleRight: title ? box(title).right : null,
    meta: (q('.nb-bookinfo-meta') || {}).innerText || null,
    favGap: favEl && q('.nb-bookinfo-isbn') ? box(favEl).top - box(q('.nb-bookinfo-isbn')).bottom : null,
    imgFit: img ? getComputedStyle(img).objectFit : null,
    // Step 3 주 이용 도서관 목록: 본문 폭 안, 칸마다 이름·거리·도장이 칸 안에, 맨 아래 안내
    libs: (() => {
      const sec = box(q('.st-key-bk_libs'));
      const rows = [...document.querySelectorAll('.nb-bookinfo-lib')].map(r => {
        const b = r.getBoundingClientRect(), t = r.querySelector('.nb-status').getBoundingClientRect();
        const d = r.querySelector('.nb-bookinfo-lib-dist');
        return {left: b.left, right: b.right, tagRight: t.right, tagTop: t.top, top: b.top, bottom: b.bottom,
                name: r.querySelector('.nb-bookinfo-lib-name').innerText.trim(), dist: d ? d.innerText.trim() : null,
                status: r.querySelector('.nb-status').innerText.trim(), link: !!r.querySelector('a.nb-lib-link[target="_blank"]')};
      });
      const note = q('.nb-bookinfo-libs-note');
      return {secLeft: sec && sec.left, secRight: sec && sec.right, rows,
              title: (q('.nb-bookinfo-libs-title') || {}).innerText || null,
              titleClear: !q('.nb-bookinfo-libs-title') || !rows.length
                || q('.nb-bookinfo-libs-title').getBoundingClientRect().bottom <= rows[0].top,
              none: !!q('.nb-bookinfo-libs-none'), note: note ? note.innerText.trim() : null,
              noteBelow: note && rows.length ? note.getBoundingClientRect().top >= rows[rows.length - 1].bottom : true};
    })(),
    // Step 4 테마 꾸밈: 머리 줄(뒤로 버튼·제목 글자)이 상단 바·제목 머리띠 등에 가려지지 않는지(그 자리에서 맨 위 요소),
    // 머리·바닥 장식과 표지 뒤 무대가 그려졌는지, 뒤로 버튼 화살표 그림
    head: (() => {
      const hit = (x, y, sel) => { const e = document.elementFromPoint(x, y); return !!(e && e.closest(sel)); };
      const back = [...document.querySelectorAll('.st-key-bk_back_btn button')].find(b => b.getBoundingClientRect().width > 0);
      const bb = back && back.getBoundingClientRect();
      const h1 = q('.st-key-bk_head h1');
      const hb = h1 && h1.getBoundingClientRect(), hs = h1 && getComputedStyle(h1);
      const textY = hb && hb.bottom - parseFloat(hs.paddingBottom) - 8;  // 제목 글자 줄 (머리띠 아래 여백 위)
      const bodyEl = q('.st-key-bk_body');
      const pseudo = p => bodyEl ? getComputedStyle(bodyEl, p) : null;
      const stage = q('.nb-bookinfo-cover') ? getComputedStyle(q('.nb-bookinfo-cover'), '::before') : null;
      const backPic = back ? getComputedStyle(back.querySelector('p'), '::before').backgroundImage : 'none';
      return {backFree: !!bb && hit(bb.left + bb.width / 2, bb.top + bb.height / 2, '.st-key-bk_back_btn'),
              titleFree: !!hb && hit(hb.left + Math.min(40, hb.width / 2), textY, '[data-testid="stHeading"]'),
              backTop: bb ? bb.top : null, titleTextY: textY,
              headDeco: pseudo('::before') ? pseudo('::before').backgroundImage : null,
              footDeco: pseudo('::after') ? pseudo('::after').backgroundImage : null,
              footH: pseudo('::after') ? parseFloat(pseudo('::after').height) : 0,
              stage: stage ? stage.backgroundImage.slice(0, 30) : null, backPic: backPic.slice(0, 30)};
    })(),
    overflow: document.documentElement.scrollWidth > window.innerWidth + 1,
    viewW: window.innerWidth,
  };
}"""


def seed() -> None:
    """demo 주 이용 도서관을 임시 스키마에 넣는다. 좌표·홈페이지는 실제 목록(public.libraries)에서 읽기만 한다 (거리·링크용)."""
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


def check(case: str, m: dict) -> list[str]:
    bad = []
    if m["coverMid"] is None or abs(m["coverMid"] - m["bodyMid"]) > 2:
        bad.append(f"표지가 가운데가 아님 {m['coverMid']} / {m['bodyMid']}")
    if m["favMid"] is None or abs(m["favMid"] - m["bodyMid"]) > 2:
        bad.append(f"내 책장 표시·버튼이 가운데가 아님 {m['favMid']} / {m['bodyMid']}")
    if not m["coverW"] or m["coverW"] < 130:
        bad.append(f"표지가 작음 {m['coverW']}")
    if m["favGap"] is None or m["favGap"] < 6:
        bad.append(f"ISBN 줄과 내 책장 표시·버튼이 붙음 {m['favGap']}")
    if m["img"] and m["imgFit"] == "scale-down":
        bad.append("표지 그림이 칸보다 작게 남음 (object-fit scale-down)")
    if m["overflow"]:
        bad.append("가로 넘침")
    if m["titleRight"] and m["titleRight"] > m["viewW"]:
        bad.append("제목이 화면 밖")
    want_img, want_marked = case in ("A", "B"), case in ("B", "C")
    if m["img"] != want_img:
        bad.append(f"표지 그림 {m['img']} (기대 {want_img})")
    if want_img and not m["imgLoaded"]:
        bad.append("표지 그림을 받지 못함")
    if m["marked"] != want_marked:
        bad.append(f"내 책장 표시 {m['marked']} (기대 {want_marked})")
    libs = m["libs"]
    if libs["title"] != "주 이용 도서관":
        bad.append(f"주 이용 도서관 소제목 없음 {libs['title']}")
    if not libs["titleClear"]:
        bad.append("소제목이 첫 도서관 칸과 겹침")
    if libs["note"] != "대출 정보는 전날 기준이에요." or not libs["noteBelow"]:
        bad.append(f"전날 기준 안내가 없거나 목록 위에 있음 {libs['note']}")
    if not libs["rows"] and not libs["none"]:
        bad.append("도서관 칸도 '소장 안 함' 안내도 없음")
    for r in libs["rows"]:
        if r["left"] < libs["secLeft"] - 1 or r["right"] > libs["secRight"] + 1 or r["right"] > m["viewW"]:
            bad.append(f"도서관 칸이 본문 밖 {r['name']}")
        if r["tagRight"] > r["right"] or r["tagTop"] < r["top"]:
            bad.append(f"상태 도장이 칸 밖 {r['name']}")
    head = m["head"]
    if not head["backFree"]:
        bad.append(f"뒤로 버튼이 가려짐 (위 {head['backTop']})")
    if not head["titleFree"]:
        bad.append(f"제목 글자가 가려짐 (글자 줄 {head['titleTextY']})")
    if m["viewW"] <= 544 and head["backTop"] is not None and head["backTop"] < 48:
        bad.append(f"휴대폰 상단 바(3rem) 아래로 뒤로 버튼이 들어감 {head['backTop']}")
    if not head["footDeco"] or head["footDeco"] == "none" or head["footH"] < 20:
        bad.append("바닥 장식 없음")
    if head["headDeco"] is None:
        bad.append("머리 장식 자리 없음")
    if not head["stage"] or head["stage"] == "none":
        bad.append("표지 뒤 무대 그림 없음")
    if not head["backPic"].startswith("url("):
        bad.append("뒤로 버튼 화살표 그림 없음")
    return bad


def main() -> None:
    themes = [a for a in sys.argv[1:] if a in THEMES] or list(THEMES)
    OUT.mkdir(parents=True, exist_ok=True)
    seed()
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
                for wname, (w, h) in WIDTHS.items():
                    set_profile(theme_id)  # 즐겨찾기를 demo 그대로 (B에서 담은 것을 되돌림)
                    page = browser.new_page(viewport={"width": w, "height": h})

                    def shot(case: str) -> None:
                        nonlocal total
                        try:
                            page.wait_for_selector(".st-key-bk_top .nb-bookinfo-title", timeout=60000)
                        except Exception:
                            page.screenshot(path=str(OUT / f"book_info_{theme_id}_{wname}_{case}_fail.png"), full_page=True)
                            raise
                        page.wait_for_timeout(2500)  # 표지 그림·글꼴
                        m = page.evaluate(MEASURE_JS)
                        page.screenshot(path=str(OUT / f"book_info_{theme_id}_{wname}_{case}.png"), full_page=True)
                        bad = check(case, m)
                        total += bool(bad)
                        libs = "; ".join(f"{r['name']} {r['dist'] or '-'} {r['status']}{' (링크)' if r['link'] else ''}"
                                         for r in m["libs"]["rows"]) or ("소장 안 함 안내" if m["libs"]["none"] else "-")
                        print(f"[{theme_id}/{wname}/{case}] 표지 {m['coverW']:.0f}x{m['coverH']:.0f} 그림={m['img']} "
                              f"'{m['title'][:20]}' / {m['meta']} / {m['fav']} / 도서관: {libs}: {', '.join(bad) or 'OK'}")

                    page.goto(f"http://localhost:{PORT}/search")
                    page.wait_for_timeout(5500)  # 표지 애니메이션
                    box = page.locator(".st-key-b_q input")
                    box.fill(QUERY)
                    box.press("Enter")
                    # 표지 위의 투명 버튼은 글자가 없어 '보이지 않음'으로 잡히므로 사람처럼 표지 칸 가운데를 누른다
                    page.wait_for_selector(".st-key-b_link_cover_0 .nb-book-cover", timeout=120000)
                    page.wait_for_timeout(3000)  # 검색 뒤 다시 그리기가 끝날 때까지
                    # 투명 버튼이 표지 칸을 꽉 덮는지 (실제 브라우저에서 폭 16px·높이 0이던 문제, 12/18)
                    sizes = page.evaluate("""() => ['.st-key-b_link_cover_0', '.st-key-b_link_title_0'].map(s => {
                      const c = document.querySelector(s).getBoundingClientRect();
                      const b = [...document.querySelectorAll(s + ' button')].map(x => x.getBoundingClientRect())
                        .find(r => r.width > 0) || {width: 0, height: 0};
                      return [c.width, c.height, b.width, b.height]; })""")
                    for name, (cw, ch, bw, bh) in zip(("표지", "제목"), sizes):
                        ok = abs(cw - bw) <= 1 and abs(ch - bh) <= 1
                        total += not ok
                        print(f"[{theme_id}/{wname}] 책 카드 {name} 칸 {cw:.0f}x{ch:.0f}, 투명 버튼 {bw:.0f}x{bh:.0f}: "
                              f"{'OK' if ok else '버튼이 칸을 덮지 않음'}")
                    cover = page.locator(".st-key-b_link_cover_0 .nb-book-cover").first.bounding_box()
                    page.mouse.click(cover["x"] + cover["width"] / 2, cover["y"] + cover["height"] / 2)  # 사람처럼 표지 가운데
                    shot("A")
                    page.get_by_role("button", name="내 책장에 담기").click()
                    page.wait_for_selector(".nb-bookinfo-fav", timeout=30000)
                    shot("B")
                    page.goto(f"http://localhost:{PORT}/book?isbn={FAV_ISBN}")
                    page.wait_for_timeout(5500)
                    shot("C")
                    page.goto(f"http://localhost:{PORT}/book?isbn={OTHER_ISBN}")
                    page.wait_for_timeout(5500)
                    shot("D")
                    page.close()
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
    print(f"\n문제 있는 화면 {total}개" if total else "\n모두 통과")


if __name__ == "__main__":
    main()
