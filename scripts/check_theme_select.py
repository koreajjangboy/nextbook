"""이벤트 테마(크리스마스 선물 포장 책)가 '내 책 고르기'에서 기간에만 고를 수 있는 한 항목으로 동작하는지 검사한다.

1. 함수
   - is_available: 기간 없는 테마는 늘 True, 선물 포장은 12/1~12/25만 (11/30·12/26·11/1은 False)
   - available_themes: 12/16은 네 벌, 12/26은 선물 포장이 빠진 세 벌
   - resolve: 고른 테마를 그대로, 기간 밖 선물 포장만 기본 테마로 (자동으로 입히는 일 없음)
   - kst_today(): UTC 11/30 15:00 = KST 12/1, UTC 12/25 15:00 = KST 12/26 (KST 기준 경계)
   - 프로필 ui_theme에 giftwrap 저장 가능, 없는 id는 거부
2. AppTest (임시 DB 스키마, 날짜 고정, requests 차단·외부 호출 0번, LLM 안 부름)
   - 기간 중이라도 고른 책(선장본)이 그대로 보임, 목록에 선물 포장이 있음
   - 선물 포장을 고르면 바로 입혀 보고, 저장하면 프로필 ui_theme=giftwrap
   - 새 세션: 12/1·12/16·12/25는 표지·CSS 모두 선물 포장, 11/30·12/26은 기본 책 + 목록에 없음 + 안내 문구
   - 화면을 연 채 날짜가 기간 밖으로 넘어가도 오류 없이 기본 책
   - 알림함도 그 사용자의 ui_theme을 기간에 맞게 따름
실행: uv run python scripts/check_theme_select.py
"""

import os
import sys
import uuid
from datetime import date, datetime, timezone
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
USER = "demo"  # 앱이 세션 처음에 읽는 기본 사용자 (settings.DEFAULT_USER)
PICKED = "seonjang"  # 기간 중에도 이 책이 그대로 보여야 함 (자동으로 덮지 않음)
GIFT = "giftwrap"
DEFAULT = theme.DEFAULT_THEME
IN = {"12/1": date(2026, 12, 1), "12/16": date(2026, 12, 16), "12/25": date(2026, 12, 25)}
OUT = {"11/30": date(2026, 11, 30), "12/26": date(2026, 12, 26)}
http_calls: list[str] = []


def no_http(url, *args, **kwargs):
    http_calls.append(url)
    raise AssertionError(f"외부 호출 금지: {url}")


def check_functions() -> None:
    assert GIFT in theme.THEMES and theme.THEMES[GIFT].period == ((12, 1), (12, 25))
    regular = [t for t, info in theme.THEMES.items() if info.period is None]
    assert DEFAULT in regular and PICKED in regular
    for label, day in {**IN, **OUT, "11/1": date(2026, 11, 1), "1/10": date(2027, 1, 10)}.items():
        want = label in IN
        assert theme.is_available(GIFT, day) is want, (label, want)
        assert all(theme.is_available(t, day) for t in regular), label
        assert theme.available_themes(day) == (regular + [GIFT] if want else regular), (label, theme.available_themes(day))
        assert theme.resolve(GIFT, day) == (GIFT if want else DEFAULT), label
        assert theme.resolve(PICKED, day) == PICKED, "기간 중에도 고른 책 그대로"
        assert theme.resolve(None, day) == DEFAULT and theme.resolve("없는테마", day) == DEFAULT
        print(f"  {label}: 선물 포장 {'고를 수 있음' if want else '목록에 없음 → 저장돼 있으면 기본 책'}")
    print("기간 함수 OK (12/1~12/25만 고를 수 있음, 기간 밖이면 기본 책, 다른 책은 늘 그대로)")

    utc = timezone.utc
    assert theme.kst_today(datetime(2026, 11, 30, 14, 59, tzinfo=utc)) == date(2026, 11, 30)
    assert theme.kst_today(datetime(2026, 11, 30, 15, 0, tzinfo=utc)) == date(2026, 12, 1)
    assert theme.kst_today(datetime(2026, 12, 25, 14, 59, tzinfo=utc)) == date(2026, 12, 25)
    assert theme.kst_today(datetime(2026, 12, 25, 15, 0, tzinfo=utc)) == date(2026, 12, 26)
    assert theme.kst_today(datetime(2026, 12, 25, 15, 0)) == date(2026, 12, 26)  # 시간대 없으면 UTC
    print("kst_today OK (UTC 15:00 = KST 다음 날 0시 경계)")

    base = profile_store.read_seed(USER)
    assert "event_theme" not in base, "예전 '이벤트 자동 켜기' 항목은 없앰"
    profile_store.validate_profile({**base, "ui_theme": GIFT})
    try:
        profile_store.validate_profile({**base, "ui_theme": "christmas"})
    except profile_store.ProfileError:
        pass
    else:
        raise AssertionError("없는 테마 id는 거부해야 함")
    print("프로필 형식 OK (ui_theme에 giftwrap 저장 가능, 없는 id 거부)")


def shown(at: AppTest) -> tuple[str, str | None]:
    """이번 실행에 들어간 (CSS의 테마, 표지의 테마). 표지가 없으면 None."""
    bodies = [e.proto.body for e in at.get("html")]
    styles = [b for b in bodies if b.lstrip().startswith("<style>")]
    assert len(styles) == 1, len(styles)
    files = {t: theme.THEME_DIR / info.css_file for t, info in theme.THEMES.items()}
    css_theme = [t for t, f in files.items() if f.read_text(encoding="utf-8") in styles[0]]
    assert len(css_theme) == 1, css_theme
    covers = [b for b in bodies if 'class="nb-cover-stage' in b]
    cover = next((t for t in theme.THEMES for c in covers if f"nb-theme-{t}\"" in c), None)
    return css_theme[0], cover


def run(at: AppTest, day: date) -> AppTest:
    with mock.patch.object(theme, "kst_today", lambda now=None: day):
        at.run()
    assert not at.exception, at.exception
    return at


def open_app(day: date) -> AppTest:
    """새 세션으로 앱을 열고 '내 책 고르기'가 있는 환경설정 페이지로 간다."""
    at = run(AppTest.from_file(APP, default_timeout=60), day)
    at.switch_page("preferences_page.py")
    return run(at, day)


def radio_ids(at: AppTest) -> list[str]:
    names = {t.name: tid for tid, t in theme.THEMES.items()}
    return [names[n] for n in at.radio(key="s_theme").options]


def captions(at: AppTest) -> str:
    return " ".join(c.value for c in at.caption)


def saved() -> str | None:
    return profile_store.load_profile(USER).get("ui_theme")


def check_app() -> None:
    dec16 = IN["12/16"]
    profile_store.save_profile({**profile_store.load_profile(USER), "ui_theme": PICKED})

    at = open_app(dec16)
    assert shown(at) == (PICKED, PICKED), "기간 중이라도 고른 책 그대로 (자동으로 입히지 않음)"
    assert radio_ids(at) == list(theme.THEMES), radio_ids(at)
    assert at.radio(key="s_theme").value == PICKED
    assert "고를 수 있음" not in " ".join(at.radio(key="s_theme").proto.captions), "기간 안내 문구는 뺌"
    assert all(c.key != "s_event_theme" for c in at.checkbox), "예전 '이벤트 기간에는 이벤트 책으로 보기' 체크박스는 없앰"
    print("기간 중 기본 동작 OK (고른 책 그대로, 목록에 선물 포장)")

    at.radio(key="s_theme").set_value(GIFT)
    run(at, dec16)
    assert shown(at)[0] == GIFT and saved() == PICKED, "고르면 바로 입혀 보고, 저장 전 프로필 그대로"
    at.button(key="s_save").click()
    run(at, dec16)
    assert not at.error, [e.value for e in at.error]
    assert saved() == GIFT and "event_theme" not in profile_store.load_profile(USER)
    print("선물 포장 고르기·저장 OK (프로필 ui_theme=giftwrap)")

    for label, day in IN.items():
        at = open_app(day)
        assert shown(at) == (GIFT, GIFT), (label, shown(at))
        assert at.radio(key="s_theme").value == GIFT
        print(f"  새 세션 {label}: 표지·CSS 선물 포장")
    for label, day in OUT.items():
        at = open_app(day)
        assert shown(at) == (DEFAULT, DEFAULT), (label, shown(at))
        assert GIFT not in radio_ids(at) and at.radio(key="s_theme").value == DEFAULT
        assert "기간(12월 1일~25일)이 지나" in captions(at), captions(at)
        assert saved() == GIFT, "화면을 열기만 해서는 프로필을 바꾸지 않음"
        print(f"  새 세션 {label}: 기본 책, 목록에 선물 포장 없음, 안내 문구")
    print("기간 안팎 새 세션 OK")

    at = open_app(IN["12/25"])
    assert shown(at)[0] == GIFT
    run(at, OUT["12/26"])  # 화면을 연 채 자정이 지남
    assert shown(at)[0] == DEFAULT and at.radio(key="s_theme").value == DEFAULT
    print("화면을 연 채 기간이 끝남 OK (오류 없이 기본 책)")

    at = open_app(dec16)
    at.switch_page("inbox_page.py")
    run(at, dec16)
    assert at.title[0].value == "알림함" and shown(at)[0] == GIFT
    at.switch_page("inbox_page.py")
    run(at, OUT["12/26"])
    assert shown(at)[0] == DEFAULT
    print("알림함 OK (사용자의 ui_theme을 기간에 맞게 따름)")


def main() -> None:
    check_functions()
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
