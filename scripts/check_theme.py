"""책 테마 틀(표지 열기 + 테마별 CSS), 테마 세 벌(A 중세 필사본, C 한국 옛 책, D 독서 여권)과
선호 설정 '내 책 고르기'를 검사한다.

1. 정적 검사: 등록된 테마마다 CSS 파일이 있고 공통 변수(REQUIRED_VARS)를 모두 정하는지,
   공통 뼈대(base.css)가 색을 직접 쓰지 않고 변수만 쓰는지(그림자용 검정 rgba 제외),
   'AI가 만든 티'(보라색 계열 색, 글래스모피즘 backdrop-filter, 둥근 모서리, 이모지)와
   외부 글꼴·이미지 불러오기, 커서 바꾸기(나중 작업)가 없는지, 화면 코드에 이모지가 없는지.
2. 표지: 모든 테마가 같은 HTML 구조, 열기 애니메이션은 테마 변수(축·각도)를 쓰고
   끝나면 숨김·클릭 통과, '동작 줄이기'면 회전하지 않음.
3. AppTest: 앱을 열면 테마 CSS와 표지가 들어가고, COVER_SECONDS가 지나면 표지는 빠지고 CSS는 남음.
   알림함 페이지에도 같은 CSS. 임시 DB 스키마, requests 차단(외부 호출 0번).
4. 내 책 고르기: 고르면 바로 그 테마 CSS, 불러오기로 저장값 복귀, 저장하면 프로필 ui_theme에 남고
   새 세션은 표지부터 저장한 책, 알림함은 보는 사용자의 책, 없는 테마 id는 저장 거부.
실행: uv run python scripts/check_theme.py
"""

import colorsys
import os
import re
import sys
import uuid
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.stdout.reconfigure(errors="replace")

SCHEMA = f"check_{uuid.uuid4().hex[:8]}"
os.environ["NEXTBOOK_DB_SCHEMA"] = SCHEMA
os.environ["LANGSMITH_TRACING"] = "false"

import requests  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

from nextbook import db, library_api, profile_store  # noqa: E402
from nextbook.ui import theme  # noqa: E402

APP = str(ROOT / "app" / "streamlit_app.py")
USER = "demo"  # data/profiles/demo.json이 임시 스키마에 처음 저장됨 (신규 사용자, ui_theme: passport)
FIRST = "passport"  # 신규 사용자의 처음 책 (U-8)
EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿⬀-⯿️]")
http_calls: list[str] = []


def no_http(url, *args, **kwargs):
    http_calls.append(url)
    raise AssertionError(f"외부 호출 금지: {url}")


def colors(css: str) -> list[tuple[str, tuple[float, float, float]]]:
    """CSS 안의 #hex·rgb()/rgba() 색을 (원문, (r, g, b) 0~1)로."""
    found = []
    for m in re.finditer(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b", css):
        h = m.group(1)
        h = "".join(c * 2 for c in h) if len(h) == 3 else h
        found.append((m.group(0), tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))))
    for m in re.finditer(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", css):
        found.append((m.group(0), tuple(int(x) / 255 for x in m.groups())))
    return found


def purple(rgb) -> bool:
    """보라·자주 계열(색상 250~320도)이면서 채도가 있는 색."""
    h, l, s = colorsys.rgb_to_hls(*rgb)
    return 250 <= h * 360 <= 320 and s > 0.2 and 0.1 < l < 0.9


def strip_data_uri(css: str) -> str:
    """SVG 질감(data URI) 안의 필터 숫자는 색 검사에서 뺀다."""
    return re.sub(r'url\("data:[^"]*"\)', "url(data)", css)


def check_css() -> None:
    base = theme.BASE_CSS.read_text(encoding="utf-8")
    base_plain = strip_data_uri(base)
    hex_in_base = re.findall(r"#[0-9a-fA-F]{3,6}\b", base_plain)
    assert not hex_in_base, f"base.css는 색을 변수로만: {hex_in_base}"
    non_shadow = [c for c, rgb in colors(base_plain) if rgb != (0, 0, 0)]
    assert not non_shadow, f"base.css의 rgba는 그림자용 검정만: {non_shadow}"
    # base.css가 스스로 정하는 크기 변수(표지 책 크기 --nb-book-w, 표지 길이 단위 --nb-u)는 테마가 정할 필요 없음
    own = set(re.findall(r"(--nb-[a-z-]+)\s*:", base))
    used = set(re.findall(r"var\((--nb-[a-z-]+)\)", base)) - own
    assert own.isdisjoint(theme.REQUIRED_VARS), f"base.css가 테마 변수를 직접 정함: {own & set(theme.REQUIRED_VARS)}"
    assert used <= set(theme.REQUIRED_VARS), f"base.css가 쓰는데 REQUIRED_VARS에 없음: {used - set(theme.REQUIRED_VARS)}"

    assert theme.DEFAULT_THEME in theme.THEMES
    # 프로필 쪽 목록과 화면 쪽 테마가 같은지 (U-8: 기간 있는 테마·신규 사용자 책)
    assert tuple(theme.THEMES) == profile_store.UI_THEMES, (tuple(theme.THEMES), profile_store.UI_THEMES)
    assert profile_store.EVENT_UI_THEMES == tuple(t for t, info in theme.THEMES.items() if info.period)
    assert theme.NEW_USER_THEME == profile_store.NEW_USER_UI_THEME == "passport"
    assert theme.THEMES[theme.NEW_USER_THEME].period is None and theme.THEMES[theme.DEFAULT_THEME].period is None
    for tid, t in theme.THEMES.items():  # 이벤트 테마도 같은 규칙
        path = theme.THEME_DIR / t.css_file
        assert path.exists(), path
        css = path.read_text(encoding="utf-8")
        missing = [v for v in theme.REQUIRED_VARS if not re.search(rf"{v}\s*:", css)]
        assert not missing, f"{tid}: 정하지 않은 변수 {missing}"
        full = theme.theme_css(tid)
        assert full.startswith(base) and full.endswith(css), \
            "테마 CSS가 공통 뼈대 뒤에 와야 같은 선택자에서 테마가 이김"
        plain = strip_data_uri(full)
        bad = [c for c, rgb in colors(plain) if purple(rgb)]
        assert not bad, f"{tid}: 보라·자주 계열 색 {bad}"
        assert "backdrop-filter" not in full, f"{tid}: 글래스모피즘(backdrop-filter)"
        radius = [r for r in re.findall(r"border-radius\s*:\s*([^;]+);", full) if r.strip().split()[0] not in ("0", "0!important")]
        assert not radius, f"{tid}: 둥근 모서리 {radius}"
        assert not EMOJI.search(full), f"{tid}: CSS에 이모지"
        # st.html의 HTML 정리(DOMPurify)는 글 안에 '<글자'·'</'·'<!'가 있으면 스타일 요소를 통째로 지운다
        assert "<<" not in full and "\\00003C" not in full, f"{tid}: '<<' 같은 뜻 없는 기호 줄은 넣지 않음"
        tag_like = re.findall(r"<[/\w!].{0,12}", full)
        assert not tag_like, f"{tid}: CSS 안에 태그처럼 보이는 글자 {tag_like[:3]} (\\00003C로 이스케이프)"
        assert "@import" not in full and not re.search(r"url\(\s*['\"]?https?:", full), f"{tid}: 외부에서 불러옴"
        assert re.search(r"--nb-cursor:\s*url\(\"data:image/svg\+xml,[^\"]*width='32' height='32'", css), \
            f"{tid}: 테마 커서는 32px SVG data URI"
        cursors = re.findall(r"(?<![-\w])cursor\s*:\s*([^;}]+)", full)
        assert set(c.strip() for c in cursors) <= {"var(--nb-cursor) 2 30, auto !important",
                                                   "var(--nb-cursor) 5 27, auto !important", "text !important"}, \
            f"{tid}: 커서는 base.css의 테마 커서(누르는 동안 끝점만 옮김)와 입력 칸 기본 커서만 {cursors}"
        assert "max-width: 30rem" in full and "@media (max-width: 34rem)" in full, "모바일 폭 책 페이지"
        assert t.name and t.blurb and not EMOJI.search(t.name + t.blurb + t.cover_mark + t.cover_subtitle)
        hinge = re.search(r"--nb-hinge:\s*(\w+)", css).group(1)
        angle = float(re.search(r"--nb-open-angle:\s*(-?[\d.]+)deg", css).group(1))
        # 축이 왼쪽이면 음수, 오른쪽이면 양수 각도라야 표지 바깥쪽 가장자리가 보는 사람 쪽으로 넘어옴
        assert (hinge, angle < 0) in (("left", True), ("right", False)), f"{tid}: 축 {hinge}, 각도 {angle}"
    assert re.search(r"--nb-hinge:\s*right", (theme.THEME_DIR / "seonjang.css").read_text(encoding="utf-8")), \
        "한국 옛 책은 오른쪽을 축으로 열림"
    print(f"테마 CSS OK ({', '.join(theme.THEMES)}: 변수 {len(theme.REQUIRED_VARS)}개, "
          "보라색·글래스모피즘·둥근 모서리·이모지·외부 불러오기 없음, 테마 커서, 모바일 폭)")

    for f in [*(ROOT / "src" / "nextbook" / "ui").glob("*.py"), *(ROOT / "app").glob("*.py")]:
        hit = EMOJI.search(f.read_text(encoding="utf-8"))
        assert not hit, f"{f.name}: 이모지 {hit.group(0)!r}"
    print("화면 코드 이모지 없음 OK (ui/*.py, app/*.py)")
    base = theme.BASE_CSS.read_text(encoding="utf-8")
    assert re.search(r'\[data-testid\^="stBaseButton-"\]:not\(:disabled\):active\s*{[^}]*transform: translateY', base), \
        "모든 버튼 누름 효과"
    # 테마별 클릭 효과 (U-9): 어디를 누르든 누른 자리에 테마 그림, 동작 줄이기면 없음 (실제 화면은 scripts/shot_press.py)
    mark = re.search(r'\.nb-click-mark \{([^}]*)\}', base)
    assert mark and all(f"var(--nb-press-{k})" in mark.group(1) for k in ("mark", "place", "size", "motion")) \
        and "pointer-events: none" in mark.group(1) and "position: fixed" in mark.group(1), "클릭 효과 그림은 테마 변수"
    assert re.search(r"@keyframes nb-press-fade", base), "움직임 뒤 서서히 사라짐"
    reduced = re.search(r"@media \(prefers-reduced-motion: reduce\)\s*{(.*?)\n}", base, re.S).group(1)
    assert ".nb-click-mark { display: none; }" in reduced, "동작 줄이기면 클릭 효과 없음"
    js = theme.CLICK_JS
    assert "addEventListener('pointerdown'" in js and "prefers-reduced-motion: reduce" in js \
        and "window.__nbClickMark" in js and "nb-click-mark" in js and "fetch" not in js and "http" not in js, \
        "클릭 처리기: 어디든 누르면, 창마다 한 번, 동작 줄이기면 없음, 밖으로 보내지 않음"
    assert '[data-testid="stElementContainer"]:has(.nb-click-js) { display: none; }' in base, "스크립트 칸은 자리 없음"
    assert "body:active *" in base, "누르는 동안 커서 내려앉음"
    for tid, t in theme.THEMES.items():
        css = (theme.THEME_DIR / t.css_file).read_text(encoding="utf-8")
        marks = re.search(r"--nb-press-mark:\s*([^;]+);", css).group(1)
        n = marks.count('url("data:image/svg+xml,')
        assert n >= 1 and n == marks.count("url("), f"{tid}: 클릭 효과 그림은 SVG data URI"
        for k in ("place", "size"):
            v = re.search(rf"--nb-press-{k}:\s*([^;]+);", css).group(1)
            assert v.count(",") + 1 == n, f"{tid}: --nb-press-{k}는 그림 수({n})만큼"
        assert "drop-shadow" not in marks and "blur" not in marks and "Gradient" not in marks, \
            f"{tid}: 클릭 효과에 빛 번짐·그라데이션 없음"
    print("테마별 클릭 효과 OK (어디를 눌러도 누른 자리에, 그림·자리·움직임은 테마 변수, 누르는 동안 커서 내려앉음, "
          "동작 줄이기면 없음, 빛·그라데이션 없음)")
    assert re.search(r'\[data-testid="InputInstructions"\]\s*{\s*display: none', base), "Press Enter 안내 숨김"
    hover = re.search(r"@media \(hover: hover\) and \(pointer: fine\)\s*{(.*?)\n}", base, re.S)
    assert hover and "body *" in hover.group(1) and "var(--nb-cursor)" in hover.group(1) \
        and "body input" in hover.group(1), "테마 커서는 마우스 기기에서만, 모든 요소에(손가락 커서가 끼어들지 않게), 입력 칸은 글자 커서"
    assert re.search(r'\.st-key-s_done \[data-testid="stBaseButton-primary"\][^{]*{[^}]*background: var\(--nb-ink-soft\)', base), \
        "'완료'는 저장과 같은 모양에 다른 색"
    for status, var in (("available", "--nb-ok"), ("on_loan", "--nb-busy")):
        assert re.search(rf'\[class\*="st-key-b_book_{status}_"\]\s*{{[^}}]*var\({var}\)', base), f"도서 검색 {status} 카드 색"
        assert f'[class*="st-key-b_book_{status}_"] .nb-book-title {{ color: var({var}); }}' in base, f"{status} 제목 색"
    assert re.search(r'\[class\*="st-key-b_fav_on_"\] button \{ background-image: var\(--nb-fav-on\)', base), "즐겨찾기 선택 모양"
    assert "var(--nb-fav-off)" in base, "즐겨찾기 기본 모양"
    for key, var in (("s_up", "--nb-lib-up"), ("s_down", "--nb-lib-down"), ("s_del", "--nb-lib-del")):
        assert f'[class*="st-key-{key}_"] [data-testid^="stBaseButton-"] {{ background-image: var({var}) !important; }}' \
            in base, f"주 이용 도서관 {key} 버튼은 테마 그림"
    assert re.search(r'\[data-testid="stSidebarCollapseButton"\] \{[^}]*visibility: visible !important', base) \
        and '[data-testid="stExpandSidebarButton"] * { color: var(--nb-ink) !important; }' in base, "메뉴 숨김·보이기 버튼 늘 보임"
    # 휴대폰 상단 바 (U-7): 종이가 화면을 다 채우는 폭에서만 바를 불투명한 테마 띠로, 넓은 화면은 투명 그대로
    # (실제 화면은 scripts/shot_header.py)
    phone = re.search(r"@media \(max-width: 34rem\)\s*{(.*?)\n}", base, re.S).group(1)
    assert re.search(r'\[data-testid="stHeader"\] \{\s*background: var\(--nb-topbar\);\s*border-bottom: var\(--nb-topbar-line\);', phone) \
        and re.search(r'\[data-testid="stHeader"\] \[data-testid="stToolbar"\] \{ height: 3rem; min-height: 3rem; \}', phone), \
        "휴대폰 상단 바는 테마 띠, 높이 3rem"
    assert '[data-testid="stHeader"] { background: transparent; }' in base.split("@media")[0], "넓은 화면 상단 바는 투명"
    for tid, t in theme.THEMES.items():
        css = (theme.THEME_DIR / t.css_file).read_text(encoding="utf-8")
        bar = re.search(r"--nb-topbar:\s*([^;]+);", css).group(1).strip()
        last = bar.rsplit(",", 1)[-1].strip()  # 여러 층이면 맨 아래 층 (그림 data URI가 아니라 var()로 둠)
        assert re.fullmatch(r"var\(--nb-[a-z-]+\)|#[0-9a-fA-F]{6}", last), f"{tid}: 상단 바 맨 아래 층은 불투명한 색 ({last})"
    print("휴대폰 상단 바 OK (34rem 이하에서 불투명한 테마 띠·3rem, 넓은 화면은 투명)")
    # 버튼·입력 칸 글자는 어디서든(사이드바·펼친 목록 포함) 테마 글꼴, 펼친 고르기 목록은 테마 종이·각진 모서리
    # (실제 화면 확인은 scripts/shot_controls.py)
    fonts = re.search(r"body button p,(.*?)\{\s*font-family: var\(--nb-font-body\) !important;", base, re.S)
    assert fonts and all(s in fonts.group(0) for s in ("body input", "body textarea", '[role="option"]',
                                                       '[data-testid="stWidgetLabel"] p')), "버튼·입력 칸 글자는 테마 글꼴"
    assert re.search(r'\[data-testid\$="Dropdown"\] \{[^}]*var\(--nb-paper\)[^}]*border-radius: 0 !important', base), \
        "펼친 고르기 목록은 테마 종이"
    print("버튼 누름 효과·입력 안내 숨김·테마 커서·버튼·입력 칸 테마 글꼴·고르기 목록·'완료' 색·도서 검색 카드 색·즐겨찾기 모양·도서관 순위 버튼 그림 OK (공통 CSS라 모든 페이지)")
    # config.toml primaryColor가 남던 곳을 테마 강조색으로 (U-6, 실제 화면 확인은 scripts/check_accent.py)
    focus = re.search(r"body :focus-visible:not\(input\):not\(textarea\) \{([^}]*)\}", base)
    assert focus and "outline: 2px solid var(--nb-accent) !important" in focus.group(1) \
        and "box-shadow: none !important" in focus.group(1), "키보드 포커스 고리는 강조색 테두리"
    for sel in ('[data-testid="stCheckbox"] label[data-focus-visible="true"] > div:not([data-testid])',
                '[data-testid="stSlider"] [role="group"] div[data-focus-visible="true"]',
                '[data-testid="stTab"] > div:not([data-testid]) { background-color: var(--nb-accent)',
                '[data-testid="stProgressBarTrack"] > div { background-color: var(--nb-accent)',
                '[data-testid="stTextAreaRootElement"]:focus-within textarea'):
        assert sel in base, f"primaryColor 덮기: {sel}"
    print("포커스·선택 표시 강조색 OK (포커스 고리, 체크박스·라디오·토글, 슬라이더, 탭, 진행 표시, 긴 글자 칸)")


def check_cover() -> None:
    base = theme.BASE_CSS.read_text(encoding="utf-8")
    assert "transform-origin: var(--nb-hinge)" in base
    assert re.search(r"@keyframes nb-cover-open[^}]*}[^}]*rotateY\(var\(--nb-open-angle\)\)", base, re.S)
    away = re.search(r"@keyframes nb-stage-away\s*{(.*?)\n}", base, re.S).group(1)
    assert "100%" in away and "visibility: hidden" in away and "pointer-events: none" in away, away
    reduced = re.search(r"@media \(prefers-reduced-motion: reduce\)\s*{(.*?)\n}", base, re.S).group(1)
    assert ".nb-cover { animation: none; }" in reduced, reduced
    assert "<script" not in base and "javascript" not in base.lower()

    structure = None
    for tid in theme.THEMES:
        h = theme.cover_html(tid)
        assert f"nb-theme-{tid}" in h and theme.AGENT_NAME in h and "<script" not in h
        shape = re.sub(r"nb-theme-[a-z]+", "nb-theme-X", re.sub(r">[^<]+<", "><", h))
        structure = structure or shape
        assert shape == structure, f"{tid}: 표지 구조가 다름"
    assert theme.get_theme("없는테마").id == theme.DEFAULT_THEME and theme.get_theme(None).id == theme.DEFAULT_THEME
    print("표지 OK (같은 구조, 축·각도는 테마 변수, 끝나면 숨김·클릭 통과, 동작 줄이기면 회전 없음, JS 없음)")


def is_cover(body: str) -> bool:
    return body.lstrip().startswith('<div class="nb-cover-stage')


def html_bodies(at: AppTest) -> list[str]:
    return [e.proto.body for e in at.get("html")]


def check_app() -> None:
    now = {"t": 1000.0}
    with mock.patch.object(theme, "_clock", lambda: now["t"]):
        at = AppTest.from_file(APP, default_timeout=60)
        at.run()
        assert not at.exception, at.exception
        bodies = html_bodies(at)
        styles = [b for b in bodies if b.lstrip().startswith("<style>")]
        covers = [b for b in bodies if is_cover(b)]
        assert len(styles) == 1 and "--nb-paper" in styles[0] and ".nb-cover-stage" in styles[0], len(styles)
        assert len(covers) == 1 and theme.AGENT_NAME in covers[0], len(covers)
        assert at.title[0].value == "알림함", "표지 뒤 첫 화면은 알림함"
        print("앱 첫 실행 OK (테마 CSS 1개 + 표지)")

        now["t"] += theme.COVER_SECONDS / 2  # 표지가 열리는 중에 다시 그려져도 같은 표지 유지
        at.run()
        assert not at.exception, at.exception
        assert sum(is_cover(b) for b in html_bodies(at)) == 1
        now["t"] += theme.COVER_SECONDS
        at.run()
        assert not at.exception, at.exception
        bodies = html_bodies(at)
        assert not any(is_cover(b) for b in bodies), "시간이 지나면 표지를 다시 그리지 않음"
        assert sum(b.lstrip().startswith("<style>") for b in bodies) == 1
        print("표지 시간 OK (여는 중 다시 그려도 유지, 지나면 빠지고 CSS는 남음)")

        at.switch_page("settings_page.py").run()
        assert not at.exception, at.exception
        bodies = html_bodies(at)
        assert at.title[0].value == "선호 설정"
        assert sum(b.lstrip().startswith("<style>") for b in bodies) == 1
        assert not any(is_cover(b) for b in bodies)
        print("선호 설정 페이지 OK (같은 테마 CSS, 표지 다시 안 나옴)")


def shown(at: AppTest) -> str:
    """지금 화면에 들어간 테마 CSS의 id (스타일은 base.css + 테마 파일 하나)."""
    styles = [b for b in html_bodies(at) if b.lstrip().startswith("<style>")]
    assert len(styles) == 1, len(styles)
    hits = [tid for tid, t in theme.THEMES.items()
            if styles[0].rstrip().endswith((theme.THEME_DIR / t.css_file).read_text(encoding="utf-8") + "</style>")]
    assert len(hits) == 1, hits
    return hits[0]


def saved(user_id: str) -> str | None:
    return profile_store.load_profile(user_id).get("ui_theme")


def check_choose() -> None:
    """환경설정 '내 책 고르기'. 이벤트 테마 기간이 아닌 날로 고정 (이벤트는 check_theme_select.py)."""
    def ok(at: AppTest) -> AppTest:
        assert not at.exception, at.exception
        return at

    with mock.patch.object(theme, "kst_today", lambda now=None: date(2027, 1, 10)):
        at = AppTest.from_file(APP, default_timeout=60)
        ok(at.run())
        ok(at.switch_page("preferences_page.py").run())
        assert at.title[0].value == "환경설정"
        radio = at.radio(key="s_theme")
        # 1/10은 이벤트 기간 밖이라 이벤트 테마(선물 포장)는 목록에 없음 (기간 검사는 check_theme_select.py)
        assert radio.options == [t.name for t in theme.THEMES.values() if t.period is None], radio.options
        assert radio.value == FIRST and shown(at) == FIRST and saved(USER) == FIRST, "신규 사용자는 독서 여권으로 시작"
        assert at.header[0].value == "내 책 고르기"

        ok(radio.set_value("seonjang").run())
        assert shown(at) == "seonjang" and saved(USER) == FIRST, "고르면 바로 입혀 보고, 저장 전이라 프로필은 그대로"
        ok(at.radio(key="s_theme").set_value("manuscript").run())
        assert shown(at) == "manuscript"
        ok(at.button(key="s_load").click().run())
        assert at.radio(key="s_theme").value == FIRST and shown(at) == FIRST, "불러오기로 저장값 복귀"
        print("내 책 고르기 미리보기 OK (고르면 바로 그 CSS, 저장 전 프로필 그대로, 불러오기로 복귀)")

        ok(at.radio(key="s_theme").set_value("seonjang").run())
        ok(at.button(key="s_save").click().run())
        assert saved(USER) == "seonjang" and shown(at) == "seonjang", "저장하면 프로필 ui_theme"
        assert not at.success, "저장 성공 문구는 보이지 않음"
        ok(at.switch_page("inbox_page.py").run())
        assert at.title[0].value == "알림함" and shown(at) == "seonjang"
        print("저장 OK (프로필 ui_theme=seonjang, 알림함도 같은 책)")

        now = {"t": 5000.0}
        with mock.patch.object(theme, "_clock", lambda: now["t"]):
            fresh = AppTest.from_file(APP, default_timeout=60)
            ok(fresh.run())
            covers = [b for b in html_bodies(fresh) if is_cover(b)]
            assert len(covers) == 1 and "nb-theme-seonjang" in covers[0], "새 세션은 표지부터 저장한 책"
            assert shown(fresh) == "seonjang"
            ok(fresh.switch_page("preferences_page.py").run())
            assert fresh.radio(key="s_theme").value == "seonjang"
        print("새 세션 OK (표지·CSS·라디오 모두 저장한 책)")

        other = {**profile_store.load_profile("sample"), "ui_theme": "passport"}
        profile_store.save_profile(other)
        ok(fresh.switch_page("inbox_page.py").run())
        assert shown(fresh) == "seonjang"
        fresh.text_input(key="i_user_id").set_value("sample")
        ok(fresh.run())
        assert shown(fresh) == "passport", "알림함은 보고 있는 사용자의 책"
        print("알림함 사용자별 OK (demo는 선장본, sample은 독서 여권)")

    for bad in ("purple", "", 3):
        try:
            profile_store.validate_profile({**other, "ui_theme": bad})
        except profile_store.ProfileError:
            continue
        raise AssertionError(f"없는 테마 id를 저장하면 안 됨: {bad}")
    print("없는 테마 id 저장 거부 OK")


def main() -> None:
    check_css()
    check_cover()
    db.migrate()
    with mock.patch.object(library_api, "DATA4LIBRARY_API_KEY", ""), \
         mock.patch.object(library_api, "MODE", "cache"), \
         mock.patch.object(requests, "get", no_http), \
         mock.patch.object(requests, "post", no_http):
        check_app()
        check_choose()
    assert not http_calls, http_calls
    print("외부 호출 0번")
    print("모두 통과")


if __name__ == "__main__":
    try:
        main()
    finally:
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
