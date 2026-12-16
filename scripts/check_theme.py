"""책 테마 틀(표지 열기 + 테마별 CSS)과 A 중세 필사본 테마를 검사한다.

1. 정적 검사: 등록된 테마마다 CSS 파일이 있고 공통 변수(REQUIRED_VARS)를 모두 정하는지,
   공통 뼈대(base.css)가 색을 직접 쓰지 않고 변수만 쓰는지(그림자용 검정 rgba 제외),
   'AI가 만든 티'(보라색 계열 색, 글래스모피즘 backdrop-filter, 둥근 모서리, 이모지)와
   외부 글꼴·이미지 불러오기, 커서 바꾸기(나중 작업)가 없는지, 화면 코드에 이모지가 없는지.
2. 표지: 모든 테마가 같은 HTML 구조, 열기 애니메이션은 테마 변수(축·각도)를 쓰고
   끝나면 숨김·클릭 통과, '동작 줄이기'면 회전하지 않음.
3. AppTest: 앱을 열면 테마 CSS와 표지가 들어가고, COVER_SECONDS가 지나면 표지는 빠지고 CSS는 남음.
   알림함 페이지에도 같은 CSS. 임시 DB 스키마, requests 차단(외부 호출 0번).
실행: uv run python scripts/check_theme.py
"""

import colorsys
import os
import re
import sys
import uuid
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

from nextbook import db, library_api  # noqa: E402
from nextbook.ui import theme  # noqa: E402

APP = str(ROOT / "app" / "streamlit_app.py")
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
    used = set(re.findall(r"var\((--nb-[a-z-]+)\)", base))
    assert used <= set(theme.REQUIRED_VARS), f"base.css가 쓰는데 REQUIRED_VARS에 없음: {used - set(theme.REQUIRED_VARS)}"

    assert theme.DEFAULT_THEME in theme.THEMES
    for tid, t in theme.THEMES.items():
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
        assert "@import" not in full and not re.search(r"url\(\s*['\"]?https?:", full), f"{tid}: 외부에서 불러옴"
        assert not re.search(r"(^|[;{\s])cursor\s*:", full), f"{tid}: 커서 바꾸기는 나중 작업"
        assert "max-width: 30rem" in full and "@media (max-width: 34rem)" in full, "모바일 폭 책 페이지"
    print(f"테마 CSS OK ({', '.join(theme.THEMES)}: 변수 {len(theme.REQUIRED_VARS)}개, "
          "보라색·글래스모피즘·둥근 모서리·이모지·외부 불러오기·커서 없음, 모바일 폭)")

    for f in [*(ROOT / "src" / "nextbook" / "ui").glob("*.py"), *(ROOT / "app").glob("*.py")]:
        hit = EMOJI.search(f.read_text(encoding="utf-8"))
        assert not hit, f"{f.name}: 이모지 {hit.group(0)!r}"
    print("화면 코드 이모지 없음 OK (ui/*.py, app/*.py)")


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
        assert at.title[0].value == "선호 설정", "표지 뒤에 같은 화면 구조"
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

        at.switch_page("inbox_page.py").run()
        assert not at.exception, at.exception
        bodies = html_bodies(at)
        assert at.title[0].value == "알림함"
        assert sum(b.lstrip().startswith("<style>") for b in bodies) == 1
        assert not any(is_cover(b) for b in bodies)
        print("알림함 페이지 OK (같은 테마 CSS, 표지 다시 안 나옴)")


def main() -> None:
    check_css()
    check_cover()
    db.migrate()
    with mock.patch.object(library_api, "DATA4LIBRARY_API_KEY", ""), \
         mock.patch.object(library_api, "MODE", "cache"), \
         mock.patch.object(requests, "get", no_http), \
         mock.patch.object(requests, "post", no_http):
        check_app()
    assert not http_calls, http_calls
    print("외부 호출 0번")
    print("모두 통과")


if __name__ == "__main__":
    try:
        main()
    finally:
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
