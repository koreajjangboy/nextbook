"""이벤트 테마(크리스마스 선물 포장 책)가 '내 책 고르기'에서 기간에만 고를 수 있는 한 항목으로 동작하고,
기간이 끝나면 고르기 전 책으로 돌아가는지(U-8) 검사한다.

1. 함수
   - is_available: 기간 없는 테마는 늘 True, 선물 포장은 12/1~12/25만 (11/30·12/26·11/1은 False)
   - available_themes: 12/16은 네 벌, 12/26은 선물 포장이 빠진 세 벌
   - resolve: 고른 테마를 그대로, 기간 밖 선물 포장만 fallback(이벤트 전 책) 또는 기본 테마
   - kst_today(): UTC 11/30 15:00 = KST 12/1, UTC 12/25 15:00 = KST 12/26 (KST 기준 경계)
   - profile_theme(U-8): 12/24 선물 포장, 12/26·이듬해 12/1은 이벤트 전 책(없으면 기본 책), 신규 사용자는 독서 여권
   - with_theme_choice(U-8): 선물 포장을 고르면 이전 책·기간 끝 날짜 저장, 다른 책을 고르면 지움,
     기간 뒤 저장은 보이는 책(이전 책)으로, 해 넘김 기간의 끝 날짜
   - 프로필 형식: ui_theme에 giftwrap 저장 가능, 없는 id 거부, 이전 값·끝 날짜 형식
2. AppTest (임시 DB 스키마, 날짜 고정, requests 차단·외부 호출 0번, LLM 안 부름)
   - 신규 사용자(초기 데이터로 처음 만든 프로필, ui_theme 없는 프로필)는 독서 여권
   - 기간 중이라도 고른 책(선장본)이 그대로 보임, 목록에 선물 포장이 있음
   - 선물 포장을 고르면 바로 입혀 보고, 저장하면 ui_theme=giftwrap·이전 책 선장본·끝 날짜 2026-12-25
   - 새 세션: 12/1·12/16·12/24·12/25는 선물 포장, 12/26·1/10·이듬해 12/1은 선장본(목록·안내 문구·저장값 그대로)
   - 화면을 연 채 날짜가 기간 밖으로 넘어가면 선장본, 알림함도 같음
   - 기간 뒤 다른 설정 저장: 선호 설정 저장은 테마 항목 그대로, 환경설정 저장은 ui_theme=선장본(기본 책으로 덮이지 않음)
   - 기간 중 다시 다른 책을 고르면 이전 값 지움, 이전 값이 없으면(처음부터 선물 포장) 기간 뒤 기본 책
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
PICKED = "seonjang"  # 기간 중에도 이 책이 그대로 보여야 하고, 기간이 끝나면 이 책으로 돌아와야 함
GIFT = "giftwrap"
FIRST = "passport"  # 신규 사용자의 처음 책
DEFAULT = theme.DEFAULT_THEME  # 이전 값이 없을 때 (중세 필사본)
BEFORE, UNTIL = theme.BEFORE_EVENT_KEY, theme.EVENT_UNTIL_KEY
IN = {"12/1": date(2026, 12, 1), "12/16": date(2026, 12, 16), "12/24": date(2026, 12, 24),
      "12/25": date(2026, 12, 25)}
OUT = {"12/26": date(2026, 12, 26), "1/10": date(2027, 1, 10), "이듬해 12/1": date(2027, 12, 1)}
http_calls: list[str] = []


def no_http(url, *args, **kwargs):
    http_calls.append(url)
    raise AssertionError(f"외부 호출 금지: {url}")


def check_functions() -> None:
    assert GIFT in theme.THEMES and theme.THEMES[GIFT].period == ((12, 1), (12, 25))
    regular = [t for t, info in theme.THEMES.items() if info.period is None]
    assert DEFAULT in regular and PICKED in regular and FIRST in regular
    days = {"12/1": date(2026, 12, 1), "12/16": date(2026, 12, 16), "12/25": date(2026, 12, 25),
            "11/30": date(2026, 11, 30), "12/26": date(2026, 12, 26), "11/1": date(2026, 11, 1),
            "1/10": date(2027, 1, 10)}
    for label, day in days.items():
        want = label in ("12/1", "12/16", "12/25")
        assert theme.is_available(GIFT, day) is want, (label, want)
        assert all(theme.is_available(t, day) for t in regular), label
        assert theme.available_themes(day) == (regular + [GIFT] if want else regular), (label, theme.available_themes(day))
        assert theme.resolve(GIFT, day) == (GIFT if want else DEFAULT), label
        assert theme.resolve(GIFT, day, fallback=PICKED) == (GIFT if want else PICKED), label
        assert theme.resolve(GIFT, day, fallback=GIFT) == (GIFT if want else DEFAULT), "fallback은 기간 없는 책만"
        assert theme.resolve(PICKED, day) == PICKED, "기간 중에도 고른 책 그대로"
        assert theme.resolve(None, day) == DEFAULT and theme.resolve("없는테마", day) == DEFAULT
        print(f"  {label}: 선물 포장 {'고를 수 있음' if want else '목록에 없음'}")
    print("기간 함수 OK (12/1~12/25만 고를 수 있음, 기간 밖이면 이전 책·없으면 기본 책, 다른 책은 늘 그대로)")

    utc = timezone.utc
    assert theme.kst_today(datetime(2026, 11, 30, 14, 59, tzinfo=utc)) == date(2026, 11, 30)
    assert theme.kst_today(datetime(2026, 11, 30, 15, 0, tzinfo=utc)) == date(2026, 12, 1)
    assert theme.kst_today(datetime(2026, 12, 25, 14, 59, tzinfo=utc)) == date(2026, 12, 25)
    assert theme.kst_today(datetime(2026, 12, 25, 15, 0, tzinfo=utc)) == date(2026, 12, 26)
    assert theme.kst_today(datetime(2026, 12, 25, 15, 0)) == date(2026, 12, 26)  # 시간대 없으면 UTC
    print("kst_today OK (UTC 15:00 = KST 다음 날 0시 경계)")

    check_profile_theme()
    check_with_choice()

    base = profile_store.read_seed(USER)
    assert "event_theme" not in base, "예전 '이벤트 자동 켜기' 항목은 없앰"
    assert base["ui_theme"] == FIRST, "초기 데이터(신규 사용자)는 독서 여권"
    profile_store.validate_profile({**base, "ui_theme": GIFT})
    profile_store.validate_profile({**base, "ui_theme": GIFT, BEFORE: PICKED, UNTIL: "2026-12-25"})
    bad = [{"ui_theme": "christmas"},                                   # 없는 id
           {"ui_theme": PICKED, BEFORE: FIRST},                          # 이벤트 테마가 아닌데 이전 값
           {"ui_theme": PICKED, UNTIL: "2026-12-25"},                    # 이벤트 테마가 아닌데 끝 날짜
           {"ui_theme": GIFT, BEFORE: GIFT},                             # 이전 값은 기간 없는 책만
           {"ui_theme": GIFT, BEFORE: "없는테마"},
           {"ui_theme": GIFT, UNTIL: "12/25"}]                           # 날짜 형식
    for change in bad:
        try:
            profile_store.validate_profile({**base, **change})
        except profile_store.ProfileError:
            continue
        raise AssertionError(f"거부해야 함: {change}")
    print("프로필 형식 OK (ui_theme에 giftwrap 저장 가능, 없는 id·잘못된 이전 값·끝 날짜 거부, 초기 데이터는 독서 여권)")


def check_profile_theme() -> None:
    """프로필 → 그날 보여 줄 테마. 12/24·12/26·이듬해 12/1을 중심으로."""
    gift = {"ui_theme": GIFT, BEFORE: PICKED, UNTIL: "2026-12-25"}
    no_before = {"ui_theme": GIFT, UNTIL: "2026-12-25"}
    legacy = {"ui_theme": GIFT}  # U-8 전에 저장한 프로필 (이전 값·끝 날짜 없음)
    d24, d26, next1 = date(2026, 12, 24), date(2026, 12, 26), date(2027, 12, 1)
    cases = [
        (None, {d24: FIRST, d26: FIRST, next1: FIRST}, "프로필 없음 = 신규 사용자"),
        ({}, {d24: FIRST, d26: FIRST, next1: FIRST}, "ui_theme 없음 = 신규 사용자"),
        ({"ui_theme": PICKED}, {d24: PICKED, d26: PICKED, next1: PICKED}, "기간 없는 책은 그대로"),
        ({"ui_theme": "없는테마"}, {d24: DEFAULT, d26: DEFAULT, next1: DEFAULT}, "없는 id는 기본 책"),
        (gift, {d24: GIFT, d26: PICKED, next1: PICKED}, "기간 뒤 이전 책, 이듬해 기간에도 저절로 입히지 않음"),
        (no_before, {d24: GIFT, d26: DEFAULT, next1: DEFAULT}, "이전 값 없으면 기본 책"),
        (legacy, {d24: GIFT, d26: DEFAULT, next1: GIFT}, "끝 날짜 없는 예전 프로필은 기간만 봄"),
    ]
    for profile, want, why in cases:
        got = {d: theme.profile_theme(profile, d) for d in want}
        assert got == want, (why, profile, got)
        print(f"  profile_theme {profile}: 12/24 {got[d24]}, 12/26 {got[d26]}, 이듬해 12/1 {got[next1]} ({why})")
    assert theme.event_ended(gift, d26) and theme.event_ended(gift, next1) and not theme.event_ended(gift, d24)
    assert not theme.event_ended({"ui_theme": PICKED}, d26) and not theme.event_ended({}, d26)
    print("profile_theme OK")


def check_with_choice() -> None:
    """고른 책 → 저장할 테마 항목."""
    d16, d20, d24, d26, next1 = (date(2026, 12, 16), date(2026, 12, 20), date(2026, 12, 24),
                                 date(2026, 12, 26), date(2027, 12, 1))
    base = {"user_id": "x", "alert_level": "normal", "ui_theme": PICKED}

    picked = theme.with_theme_choice(base, GIFT, d16)
    assert picked == {**base, "ui_theme": GIFT, BEFORE: PICKED, UNTIL: "2026-12-25"}, picked
    assert base == {"user_id": "x", "alert_level": "normal", "ui_theme": PICKED}, "원본은 그대로"
    again = theme.with_theme_choice(picked, GIFT, d24)
    assert again == picked, "이미 선물 포장이면 이전 값 그대로 (선물 포장이 이전 값이 되지 않음)"
    back = theme.with_theme_choice(picked, "manuscript", d20)
    assert back == {**base, "ui_theme": "manuscript"} and BEFORE not in back and UNTIL not in back, "기간 중 다른 책: 이전 값 지움"

    shown = theme.profile_theme(picked, d26)  # 기간 뒤 환경설정의 라디오는 보이는 책
    after = theme.with_theme_choice(picked, shown, d26)
    assert shown == PICKED and after == {**base, "ui_theme": PICKED}, "기간 뒤 저장은 이전 책 (기본 책으로 덮지 않음)"
    print("with_theme_choice OK (고르면 이전 책·끝 날짜 저장, 다시 골라도 이전 값 유지, 다른 책이면 지움, 기간 뒤 저장은 이전 책)")

    # 이듬해 기간: 작년 선물 포장이 남아 있어도 이전 책이 보이고, 다시 고르면 이전 책·올해 끝 날짜
    renew = theme.with_theme_choice(picked, GIFT, next1)
    assert renew == {**base, "ui_theme": GIFT, BEFORE: PICKED, UNTIL: "2027-12-25"}, renew
    # 신규 사용자(ui_theme 없음)가 고르면 이전 값은 독서 여권
    fresh = theme.with_theme_choice({"user_id": "y"}, GIFT, d16)
    assert fresh == {"user_id": "y", "ui_theme": GIFT, BEFORE: FIRST, UNTIL: "2026-12-25"}, fresh
    # 끝 날짜 없는 예전 프로필에서 다시 선물 포장을 저장하면 끝 날짜만 채움 (이전 값은 알 수 없으니 없음)
    legacy = theme.with_theme_choice({"ui_theme": GIFT}, GIFT, d16)
    assert legacy == {"ui_theme": GIFT, UNTIL: "2026-12-25"}, legacy
    print("with_theme_choice OK (이듬해 다시 고르기, 신규 사용자, 예전 프로필)")

    # 해를 넘기는 기간 (12/20~1/5): 12월에 고르면 이듬해 1/5, 1월에 고르면 그해 1/5
    wrap = theme.Theme("wrapevent", "해 넘김", "giftwrap.css", "", "", period=((12, 20), (1, 5)))
    with mock.patch.dict(theme.THEMES, {"wrapevent": wrap}):
        assert theme.period_end("wrapevent", date(2026, 12, 22)) == date(2027, 1, 5)
        assert theme.period_end("wrapevent", date(2027, 1, 3)) == date(2027, 1, 5)
        assert theme.period_end(GIFT, d16) == date(2026, 12, 25) and theme.period_end(PICKED, d16) is None
    print("period_end OK (해 넘김 기간 포함)")


# ---- AppTest ----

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


def open_app(day: date, page: str = "preferences_page.py") -> AppTest:
    """새 세션으로 앱을 열고 페이지(기본: '내 책 고르기'가 있는 환경설정)로 간다."""
    at = run(AppTest.from_file(APP, default_timeout=60), day)
    at.switch_page(page)
    return run(at, day)


def radio_ids(at: AppTest) -> list[str]:
    names = {t.name: tid for tid, t in theme.THEMES.items()}
    return [names[n] for n in at.radio(key="s_theme").options]


def captions(at: AppTest) -> str:
    return " ".join(c.value for c in at.caption)


def stored() -> dict:
    """프로필의 테마 항목 (ui_theme, 이전 책, 끝 날짜)."""
    p = profile_store.load_profile(USER)
    return {k: p[k] for k in ("ui_theme", BEFORE, UNTIL) if k in p}


def put(**fields) -> None:
    """프로필의 테마 항목만 바꿔 저장 (나머지 그대로)."""
    p = {k: v for k, v in profile_store.load_profile(USER).items() if k not in ("ui_theme", BEFORE, UNTIL)}
    profile_store.save_profile({**p, **fields})


def save(at: AppTest, day: date) -> None:
    at.button(key="s_save").click()
    run(at, day)
    assert not at.error, [e.value for e in at.error]


def check_new_user() -> None:
    """신규 사용자: 임시 스키마에 demo가 없어 초기 데이터로 처음 만들어짐 → 독서 여권."""
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) AS n FROM profiles WHERE user_id = %s", (USER,)).fetchone()["n"] == 0
    at = open_app(IN["12/16"])
    assert shown(at) == (FIRST, FIRST) and at.radio(key="s_theme").value == FIRST, shown(at)
    assert stored() == {"ui_theme": FIRST}, stored()
    put()  # ui_theme이 없는 프로필(테마 기능 전에 만든 사용자)도 신규 사용자 책
    at = open_app(IN["12/16"])
    assert shown(at) == (FIRST, FIRST) and at.radio(key="s_theme").value == FIRST
    print("신규 사용자 OK (초기 데이터로 만든 프로필·ui_theme 없는 프로필 모두 독서 여권)")


def check_pick_and_days() -> None:
    dec16 = IN["12/16"]
    put(ui_theme=PICKED)

    at = open_app(dec16)
    assert shown(at) == (PICKED, PICKED), "기간 중이라도 고른 책 그대로 (자동으로 입히지 않음)"
    assert radio_ids(at) == list(theme.THEMES), radio_ids(at)
    assert at.radio(key="s_theme").value == PICKED
    assert "고를 수 있음" not in " ".join(at.radio(key="s_theme").proto.captions), "기간 안내 문구는 뺌"
    assert all(c.key != "s_event_theme" for c in at.checkbox), "예전 '이벤트 기간에는 이벤트 책으로 보기' 체크박스는 없앰"
    print("기간 중 기본 동작 OK (고른 책 그대로, 목록에 선물 포장)")

    at.radio(key="s_theme").set_value(GIFT)
    run(at, dec16)
    assert shown(at)[0] == GIFT and stored() == {"ui_theme": PICKED}, "고르면 바로 입혀 보고, 저장 전 프로필 그대로"
    save(at, dec16)
    want = {"ui_theme": GIFT, BEFORE: PICKED, UNTIL: "2026-12-25"}
    assert stored() == want and "event_theme" not in profile_store.load_profile(USER), stored()
    print(f"선물 포장 고르기·저장 OK (저장값 {want})")

    print("  날짜별 새 세션 (보이는 테마 / 라디오 / 저장값):")
    for label, day in IN.items():
        at = open_app(day)
        assert shown(at) == (GIFT, GIFT), (label, shown(at))
        assert at.radio(key="s_theme").value == GIFT and not theme.event_ended(stored(), day)
        assert stored() == want
        print(f"    {label}: 표지·CSS {shown(at)[0]} / {at.radio(key='s_theme').value} / {stored()}")
    for label, day in OUT.items():
        at = open_app(day)
        assert shown(at) == (PICKED, PICKED), (label, shown(at))
        assert at.radio(key="s_theme").value == PICKED
        assert (GIFT in radio_ids(at)) is (label == "이듬해 12/1"), (label, radio_ids(at))
        cap = captions(at)
        assert "2026년 고를 수 있는 기간(12월 1일~25일)이 지나 '전통 선장본'으로 보입니다" in cap, cap
        assert stored() == want, "화면을 열기만 해서는 프로필을 바꾸지 않음"
        print(f"    {label}: 표지·CSS {shown(at)[0]} / {at.radio(key='s_theme').value} / {stored()}"
              f" (선물 포장 {'목록에 있음' if GIFT in radio_ids(at) else '목록에 없음'})")
    print("기간 안팎 새 세션 OK (기간 뒤·이듬해 12/1 모두 고르기 전 책 선장본)")

    at = open_app(IN["12/25"])
    assert shown(at)[0] == GIFT
    run(at, OUT["12/26"])  # 화면을 연 채 자정이 지남
    assert shown(at)[0] == PICKED and at.radio(key="s_theme").value == PICKED, shown(at)
    print("화면을 연 채 기간이 끝남 OK (오류 없이 고르기 전 책)")

    at = open_app(IN["12/25"], "settings_page.py")  # 환경설정이 아닌 페이지(테마 라디오 없음)
    run(at, OUT["12/26"])
    assert shown(at)[0] == PICKED, shown(at)
    at = open_app(dec16, "inbox_page.py")
    assert any(t.key == "nb_home_q" for t in at.text_input) and shown(at)[0] == GIFT
    run(at, OUT["12/26"])
    assert shown(at)[0] == PICKED
    at = open_app(OUT["12/26"], "inbox_page.py")
    assert shown(at) == (PICKED, PICKED)
    print("알림함·선호 설정 OK (기간 안에는 선물 포장, 기간 뒤에는 고르기 전 책)")


def check_save_after() -> None:
    """기간 뒤 다른 설정을 저장해도 ui_theme이 기본 책으로 덮이지 않음."""
    dec26 = OUT["12/26"]
    want = {"ui_theme": GIFT, BEFORE: PICKED, UNTIL: "2026-12-25"}
    assert stored() == want

    at = open_app(dec26, "settings_page.py")  # 선호 설정 저장: 테마 항목을 건드리지 않음
    at.text_input(key="s_keywords").set_value("인공지능, 크리스마스")
    run(at, dec26)
    save(at, dec26)
    assert profile_store.load_profile(USER)["interests"]["keywords"] == ["인공지능", "크리스마스"]
    assert stored() == want, stored()
    assert shown(at)[0] == PICKED
    print(f"  12/26 선호 설정 저장: 저장값 {stored()} (그대로)")

    at = open_app(dec26)  # 환경설정 저장(알림 강도만 바꿈): 라디오가 선장본이라 ui_theme=선장본
    assert at.radio(key="s_theme").value == PICKED
    at.radio(key="s_alert").set_value("active")
    run(at, dec26)
    save(at, dec26)
    assert profile_store.load_profile(USER)["alert_level"] == "active"
    assert stored() == {"ui_theme": PICKED}, stored()
    assert shown(at)[0] == PICKED and "기간" not in captions(at)
    print(f"  12/26 환경설정 저장(알림 강도만 바꿈): 저장값 {stored()} (기본 책으로 덮이지 않음, 이전 값 정리)")

    at = open_app(OUT["이듬해 12/1"])
    assert shown(at) == (PICKED, PICKED) and at.radio(key="s_theme").value == PICKED and GIFT in radio_ids(at)
    assert stored() == {"ui_theme": PICKED}
    print(f"  이듬해 12/1 새 세션: {shown(at)[0]}, 저장값 {stored()}")
    print("기간 뒤 다른 설정 저장 OK")


def check_repick_and_no_before() -> None:
    dec16, dec20 = IN["12/16"], date(2026, 12, 20)
    put(ui_theme=PICKED)
    at = open_app(dec16)
    at.radio(key="s_theme").set_value(GIFT)
    run(at, dec16)
    save(at, dec16)
    assert stored() == {"ui_theme": GIFT, BEFORE: PICKED, UNTIL: "2026-12-25"}
    at = open_app(dec20)
    at.radio(key="s_theme").set_value("manuscript")
    run(at, dec20)
    save(at, dec20)
    assert stored() == {"ui_theme": "manuscript"}, stored()
    assert shown(open_app(OUT["12/26"])) == ("manuscript", "manuscript")
    print(f"기간 중 다시 다른 책 OK (12/20 중세 필사본 저장 → 저장값 {stored()}, 12/26에도 중세 필사본)")

    # 처음부터 선물 포장(U-8 전에 저장해 이전 값·끝 날짜 없음, public demo가 이 상태)
    put(ui_theme=GIFT)
    assert shown(open_app(IN["12/24"]))[0] == GIFT
    at = open_app(OUT["12/26"])
    assert shown(at) == (DEFAULT, DEFAULT) and at.radio(key="s_theme").value == DEFAULT
    assert "고를 수 있는 기간(12월 1일~25일)이 지나 '중세 필사본'으로 보입니다" in captions(at), captions(at)
    assert stored() == {"ui_theme": GIFT}
    print("이전 값 없음 OK (12/24 선물 포장, 12/26 기본 책 중세 필사본, 저장값 그대로)")


def main() -> None:
    check_functions()
    db.migrate()
    with mock.patch.object(library_api, "DATA4LIBRARY_API_KEY", ""), \
         mock.patch.object(library_api, "MODE", "cache"), \
         mock.patch.object(requests, "get", no_http), \
         mock.patch.object(requests, "post", no_http):
        check_new_user()
        check_pick_and_days()
        check_save_after()
        check_repick_and_no_before()
    assert not http_calls, http_calls
    print("외부 호출 0번")
    print("모두 통과")


if __name__ == "__main__":
    try:
        main()
    finally:
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
