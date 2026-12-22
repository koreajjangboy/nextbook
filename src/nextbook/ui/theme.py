"""책 테마 (CONCEPT.md 3장 ③).

- 앱에 들어오면 책 표지(에이전트 이름)가 보이고, 표지가 열리는 애니메이션 뒤 책 페이지 위에서 화면이 동작한다.
- 테마는 겉모습만 바꾼다. 화면 구조(표지 / 이번 주 묶음 / 추천 카드 / 승인·거절 / 알리지 않은 책)와
  표지 HTML은 모든 테마가 같고, 테마마다 CSS 파일 하나(themes/<id>.css)만 바꿔 끼운다.
- 공통 뼈대는 themes/base.css: 모바일 폭 책 페이지, 표지 열기 애니메이션, Streamlit 요소 정리.
  base.css는 색·글꼴·질감을 테마 CSS 변수(REQUIRED_VARS)로만 쓰므로, 새 테마는 변수와 꾸밈만 채우면 된다.
- 표지 애니메이션은 CSS만 쓴다 (JavaScript 없음). '동작 줄이기' 사용자는 회전 없이 짧게 사라진다.
- 표지는 세션마다 처음 COVER_SECONDS 동안만 그린다. 그 사이에 화면이 다시 그려져도(지도 컴포넌트 등)
  같은 자리에 같은 HTML이라 애니메이션이 이어지고, 그 뒤 실행부터는 그리지 않는다.
- 사용자가 고르는 테마('내 책 고르기')는 프로필 ui_theme에 저장한다. 세션 처음에는 기본 사용자의 저장값으로,
  그 뒤에는 화면이 st.session_state["ui_theme"]을 바꾸면(선호 설정 미리보기·불러오기, 알림함 사용자) 그 테마로 그린다.
- 이벤트 테마(지금은 크리스마스 선물 포장)도 '내 책 고르기'의 한 항목이다. 다만 고를 수 있는 기간(period, KST)이
  있어 그 기간에만 목록에 나오고, 기간이 끝나면 고르기 전에 쓰던 책으로 돌아간다 (자동으로 입히지 않음, U-8).
  - 이벤트 테마를 고를 때 그 전 책을 프로필 ui_theme_before_event에, 이번 기간 끝 날짜를 ui_theme_event_until에
    함께 저장한다 (with_theme_choice). 기간 중 다른 책을 다시 고르면 둘 다 지운다.
  - 보여 줄 테마는 profile_theme(): 기간이 끝났거나(이듬해 같은 기간이 와도) 끝 날짜가 지났으면 이전 책,
    이전 값이 없으면(처음부터 이벤트 테마) 기본 책. 환경설정 저장은 보이는 책을 ui_theme으로 저장하므로
    기간 뒤 저장해도 기본 책으로 덮이지 않고, 다른 페이지 저장은 ui_theme을 건드리지 않는다.
  기간 판단은 is_available() 하나, 테마 id 하나만으로 보여 줄 테마는 resolve().
- 신규 사용자(프로필에 ui_theme이 없음)는 독서 여권(NEW_USER_THEME)으로 시작한다 (U-8).
- 커서: 테마마다 --nb-cursor 그림(깃펜·붓·만년필·사탕 지팡이), PC(마우스)에서만. 글자 입력 칸은 기본 커서.
- 누름 효과는 base.css의 버튼 :active(내려앉음) + 누르는 동안 커서가 3px 내려앉음 + 화면 어디를 누르든 누른 자리에
  테마별 클릭 효과(.nb-click-mark에 --nb-press-* 그림: 필사본 잉크 번짐, 선장본 낙관, 여권 도장, 선물 포장 리본 반짝).
  누른 좌표가 필요해 클릭 효과만 작은 JavaScript(CLICK_JS). '동작 줄이기'면 클릭 효과 없음 (CONCEPT.md 3장 ③).
"""

import html
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import streamlit as st

THEME_DIR = Path(__file__).resolve().parent / "themes"
BASE_CSS = THEME_DIR / "base.css"
DEFAULT_THEME = "manuscript"  # 없는 id·이전 값 없는 이벤트 테마가 끝났을 때 보이는 기본 책
NEW_USER_THEME = "passport"  # 신규 사용자(ui_theme 없음)의 처음 책 (profile_store.NEW_USER_UI_THEME와 같음)
BEFORE_EVENT_KEY = "ui_theme_before_event"  # 이벤트 테마를 고르기 전 책 (프로필)
EVENT_UNTIL_KEY = "ui_theme_event_until"    # 고른 이벤트 테마의 이번 기간 끝 날짜 'YYYY-MM-DD' (프로필)
COVER_SECONDS = 4.0  # 표지 애니메이션(약 2.8초)보다 조금 길게
AGENT_NAME = "다음책"

# 테마 CSS가 반드시 정해야 하는 변수 (base.css가 이 변수로만 색·글꼴·질감을 씀)
REQUIRED_VARS = (
    "--nb-desk", "--nb-paper", "--nb-paper-deep", "--nb-ink", "--nb-ink-soft", "--nb-rule",
    "--nb-accent", "--nb-accent-ink", "--nb-font-body", "--nb-font-title", "--nb-paper-texture",
    "--nb-cover", "--nb-cover-ink", "--nb-cover-texture", "--nb-hinge", "--nb-open-angle",
    "--nb-cursor",  # 테마 마우스 커서 그림 (32px SVG, 끝점이 왼쪽 아래 (2, 30))
    "--nb-ok", "--nb-busy",  # 도서 검색의 '대출 가능'·'대출 중' 글자색
    "--nb-fav-on", "--nb-fav-off",  # 책 카드 즐겨찾기 버튼 그림 (20px SVG, 선택됨 / 선택 안 됨)
    "--nb-lib-up", "--nb-lib-down", "--nb-lib-del",  # 주 이용 도서관 순위 버튼 그림 (20px SVG, 올리기·내리기·삭제)
    # 버튼 클릭 효과 (U-9): 찍히는 그림(SVG, 쉼표로 여러 장), 버튼 안 자리·크기(그림 수만큼),
    # 시작·끝 모양(transform), 움직임(길이 + 속도 곡선), 진하기
    "--nb-press-mark", "--nb-press-place", "--nb-press-size",
    "--nb-press-from", "--nb-press-to", "--nb-press-motion", "--nb-press-opacity",
    # 휴대폰 폭 상단 바 (U-7): 바탕(background 값, 맨 아래 층은 불투명한 색)과 아래 선(border 값)
    "--nb-topbar", "--nb-topbar-line",
    # 도서 정보 페이지 꾸밈 (U-11 Step 4): 큰 표지 그림자(box-shadow 값)·표지 뒤 무대 그림(background 값),
    # '내 책장에 담긴 책' 표시 바탕·테두리, 도서관 칸 바탕·테두리(border 값), 뒤로 버튼 그림(20px SVG),
    # 머리 장식(뒤로·제목 아래 가운데, background 값, 없으면 none)·바닥 장식(맨 아래 한 줄, background 값)
    "--nb-bi-cover-shadow", "--nb-bi-stage", "--nb-bi-badge", "--nb-bi-badge-line",
    "--nb-bi-card", "--nb-bi-card-line", "--nb-bi-back", "--nb-bi-head", "--nb-bi-foot",
    # v7 디자인 (다음책 v6 시안): 책상·종이·홈 머리·하위 화면 띠(바탕·아래 풍경·오른쪽 위 덩굴) 그림, 로고,
    # 제목·머리 글자색과 그림자, 주 이용 도서관 칩, 카드·입력 칸·탭 바 바탕, 대출 상태 배지 바탕, 아이콘, 하단 탭 그림
    "--nb7-desk", "--nb7-paper", "--nb7-home", "--nb7-head", "--nb7-head-band", "--nb7-head-flourish",
    "--nb7-wordmark", "--nb7-title", "--nb7-hero-ink", "--nb7-head-ink", "--nb7-head-shadow",
    "--nb7-chip-bg", "--nb7-chip-line", "--nb7-chip-ink", "--nb7-card", "--nb7-field", "--nb7-bar",
    "--nb7-ok-bg", "--nb7-busy-bg", "--nb7-cover-art", "--nb7-cover-ink", "--nb7-cover-shadow", "--nb7-cover-line",
    "--nb7-splash", "--nb7-empty", "--nb7-error-bg", "--nb7-error-line", "--nb7-fade", "--nb7-vignette", *(f"--nb7-cover-{n}{ink}" for n in range(4) for ink in ("", "-ink")), "--nb7-icon-search", "--nb7-icon-settings", "--nb7-icon-prefs", "--nb7-icon-shadow", "--nb7-icon-back", "--nb7-icon-pin",
    *(f"--nb7-nav-{tab}-{state}" for tab in ("home", "find", "shelf", "library") for state in ("on", "off")),
)


@dataclass(frozen=True)
class Theme:
    id: str
    name: str          # 선호 설정 '내 책 고르기'에 보일 이름
    css_file: str      # THEME_DIR 안의 파일 이름
    cover_subtitle: str
    cover_mark: str    # 표지 아래쪽 작은 표시 (글자만, 이모지 쓰지 않음)
    blurb: str = ""    # '내 책 고르기'에서 이름 옆 한 줄 설명
    # 고를 수 있는 기간 ((시작 월, 일), (끝 월, 일)), 양 끝 포함, KST. None이면 언제나 (이벤트 테마만 씀)
    period: tuple[tuple[int, int], tuple[int, int]] | None = None

    def period_text(self) -> str:
        (m1, d1), (m2, d2) = self.period
        return f"{m1}월 {d1}일~{'' if m1 == m2 else f'{m2}월 '}{d2}일"


# id는 프로필 ui_theme 값 (profile_store.UI_THEMES와 같아야 함, check_theme.py가 확인)
THEMES: dict[str, Theme] = {
    "manuscript": Theme("manuscript", "중세 필사본", "manuscript.css",
                        cover_subtitle="도서관을 대신 지켜보는 독서 비서", cover_mark="Liber Proximus",
                        blurb="붉은 가죽 표지에 금박 덩굴, 다리와 성이 있는 들판"),
    "seonjang": Theme("seonjang", "전통 선장본", "seonjang.css",
                      cover_subtitle="도서관을 대신 지켜보는 독서 비서", cover_mark="卷之一",
                      blurb="한지에 먹빛 산수, 붉은 해와 매듭 장식"),
    "passport": Theme("passport", "별빛 바다", "passport.css",
                      cover_subtitle="도서관을 오가는 독서 비서", cover_mark="독서 여권",
                      blurb="밤바다의 등대와 별자리, 금빛 물결"),
    # 이벤트 테마: 기간에만 고를 수 있음. 이벤트를 늘리면 period를 붙여 여기에 더한다
    "giftwrap": Theme("giftwrap", "겨울 선물 (크리스마스)", "giftwrap.css",
                      cover_subtitle="올해의 마지막 책 선물", cover_mark="To. 읽는 당신 From. 다음책",
                      blurb="눈 내린 책방 마을과 붉은 리본",
                      period=((12, 1), (12, 25))),
}
KST = timezone(timedelta(hours=9), "KST")


def get_theme(theme_id: str | None) -> Theme:
    """등록된 테마. 없는 id면 기본 테마 (기간은 보지 않음 → resolve)."""
    return THEMES.get(theme_id or "", THEMES[DEFAULT_THEME])


def kst_today(now: datetime | None = None) -> date:
    """한국 시간(KST) 기준 오늘. now가 시간대 없는 값이면 UTC로 본다."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(KST).date()


def is_available(theme_id: str | None, day: date | None = None) -> bool:
    """그날(KST, 없으면 오늘) 고를 수 있는·보여 줄 수 있는 테마인지. 기간 없는 테마는 늘 True."""
    theme = get_theme(theme_id)
    if theme.period is None:
        return True
    day = day or kst_today()
    start, end = theme.period
    today = (day.month, day.day)
    # 해를 넘기는 기간(예: 12/20~1/5)도 받는다
    return start <= today <= end if start <= end else (today >= start or today <= end)


def available_themes(day: date | None = None) -> list[str]:
    """'내 책 고르기'에 보일 테마 id (등록 순서). 기간 밖 이벤트 테마는 빠진다."""
    day = day or kst_today()
    return [tid for tid in THEMES if is_available(tid, day)]


def _regular(theme_id) -> str | None:
    """기간 없는(언제나 고를 수 있는) 등록 테마 id면 그대로, 아니면 None."""
    t = THEMES.get(theme_id) if isinstance(theme_id, str) else None
    return t.id if t and t.period is None else None


def resolve(theme_id: str | None, day: date | None = None, fallback: str | None = None) -> str:
    """보여 줄 테마 id: 고른 테마가 그날 고를 수 없으면(이벤트 기간이 끝남)
    fallback(이벤트 전 책, 기간 없는 테마일 때만), 없으면 기본 테마."""
    tid = get_theme(theme_id).id
    return tid if is_available(tid, day) else (_regular(fallback) or DEFAULT_THEME)


def period_end(theme_id: str, day: date) -> date | None:
    """그날(기간 안) 고른 이벤트 테마의 이번 기간 끝 날짜. 기간 없는 테마면 None.
    해를 넘기는 기간(12/20~1/5)은 시작 쪽에서 고르면 이듬해 끝 날짜."""
    t = get_theme(theme_id)
    if t.period is None:
        return None
    (m1, d1), (m2, d2) = t.period
    year = day.year + 1 if (m1, d1) > (m2, d2) and (day.month, day.day) >= (m1, d1) else day.year
    return date(year, m2, d2)


def _until(profile: dict) -> date | None:
    try:
        return date.fromisoformat(profile.get(EVENT_UNTIL_KEY) or "")
    except (TypeError, ValueError):
        return None


def profile_theme(profile: dict | None, day: date | None = None) -> str:
    """프로필로 그날 보여 줄 테마 (U-8).
    - ui_theme이 없으면(신규 사용자) NEW_USER_THEME, 없는 id면 기본 테마
    - 이벤트 테마는 기간 안이고 저장된 끝 날짜(ui_theme_event_until)가 지나지 않았을 때만.
      끝났으면 이벤트 전 책(ui_theme_before_event), 그것도 없으면 기본 테마.
      끝 날짜가 있으면 이듬해 같은 기간이 와도 저절로 다시 입히지 않는다 (끝 날짜가 없는 예전 프로필은 기간만 봄)"""
    profile = profile or {}
    if not profile.get("ui_theme"):
        return NEW_USER_THEME
    tid = get_theme(profile["ui_theme"]).id
    if get_theme(tid).period is None:
        return tid
    day = day or kst_today()
    until = _until(profile)
    if is_available(tid, day) and (until is None or day <= until):
        return tid
    return _regular(profile.get(BEFORE_EVENT_KEY)) or DEFAULT_THEME


def event_ended(profile: dict | None, day: date | None = None) -> bool:
    """저장된 ui_theme이 이벤트 테마인데 그날 보이지 않는지(기간·끝 날짜가 지남)."""
    profile = profile or {}
    saved = get_theme(profile.get("ui_theme"))
    return saved.period is not None and profile.get("ui_theme") == saved.id \
        and profile_theme(profile, day) != saved.id


def with_theme_choice(profile: dict, chosen: str | None, day: date | None = None) -> dict:
    """환경설정 '내 책 고르기'에서 고른 책(chosen)을 넣은 프로필 사본 (U-8). 원본은 바꾸지 않는다.
    - 기간 없는 책: ui_theme = 그 책, 이벤트 전 책·끝 날짜는 지움 (기간 중 다시 다른 책을 고름, 기간 뒤 저장 포함)
    - 이벤트 테마: 이미 그 테마가 보이고 있으면 이전 값은 그대로(끝 날짜만 없으면 채움),
      아니면 지금 보이는 책을 ui_theme_before_event에, 이번 기간 끝 날짜를 ui_theme_event_until에 저장"""
    day = day or kst_today()
    tid = get_theme(chosen).id
    out = dict(profile)
    if get_theme(tid).period is None:
        out["ui_theme"] = tid
        out.pop(BEFORE_EVENT_KEY, None)
        out.pop(EVENT_UNTIL_KEY, None)
        return out
    shown = profile_theme(profile, day)
    if shown != tid:  # 새로 고름: 지금 보이는 책(기간 없는 책)이 이전 값
        out.pop(BEFORE_EVENT_KEY, None)
        if _regular(shown):
            out[BEFORE_EVENT_KEY] = shown
        out[EVENT_UNTIL_KEY] = period_end(tid, day).isoformat()
    elif not _until(profile):  # 예전에 끝 날짜 없이 저장된 이벤트 테마: 이번 기간 끝으로 채움
        out[EVENT_UNTIL_KEY] = period_end(tid, day).isoformat()
    out["ui_theme"] = tid
    return out


def theme_css(theme_id: str | None = None) -> str:
    """공통 뼈대 + 테마 CSS. 같은 선택자면 테마 꾸밈이 이기도록 테마 파일을 뒤에 둔다."""
    theme = get_theme(theme_id)
    return (BASE_CSS.read_text(encoding="utf-8") + "\n"
            + (THEME_DIR / theme.css_file).read_text(encoding="utf-8"))


def cover_html(theme_id: str | None = None) -> str:
    """표지와 그 아래 첫 페이지. 모든 테마가 같은 구조이고 겉모습은 CSS가 정한다."""
    theme = get_theme(theme_id)
    name, sub, mark = (html.escape(x) for x in (AGENT_NAME, theme.cover_subtitle, theme.cover_mark))
    return (
        f'<div class="nb-cover-stage nb-theme-{theme.id}" aria-hidden="true">'
        '<div class="nb-book">'
        '<div class="nb-first-page">'
        f'<p class="nb-first-title">{name}</p>'
        '<p class="nb-first-line">오늘 도서관에서 생긴 일을 펼칩니다</p>'
        '</div>'
        '<div class="nb-cover">'
        '<div class="nb-cover-frame">'
        f'<p class="nb-cover-title">{name}</p>'
        '<p class="nb-cover-rule"></p>'
        f'<p class="nb-cover-sub">{sub}</p>'
        f'<p class="nb-cover-mark">{mark}</p>'
        '</div></div></div></div>'
    )


DEFAULT_USER = "demo"


def session_user() -> str:
    """이 세션의 사용자. 화면에는 사용자 ID 칸이 없다(12/22 삭제). 처음 열 때 주소의 ?user=로 정할 수 있고
    (시연·검사용, 예: ?user=inbox_demo), 없으면 demo. 세션 동안 바뀌지 않는다."""
    s = st.session_state
    if "nb_user" not in s:
        s["nb_user"] = (st.query_params.get("user") or "").strip() or DEFAULT_USER
    return s["nb_user"]


def saved_profile(user_id: str) -> dict | None:
    """user_id 프로필. 없으면 None, DB를 못 읽으면 빈 dict(기본 테마로 보이게)."""
    from nextbook import profile_store  # 화면 밖 검사(check_css 등)가 DB 없이 이 모듈을 쓰도록 늦게 불러옴

    try:
        return profile_store.load_profile(user_id)
    except Exception:
        return {"ui_theme": DEFAULT_THEME}


def saved_theme(user_id: str) -> str:
    """프로필로 오늘 보여 줄 테마 (profile_theme: 끝난 이벤트 테마면 이전 책, 신규 사용자는 독서 여권).
    DB를 못 읽으면 기본 테마."""
    return profile_theme(saved_profile(user_id))


def current_theme_id(user_id: str | None = None) -> str:
    """지금 세션에 보여 줄 테마. 세션 처음에는 user_id 프로필로 정하고(profile_theme),
    그 뒤에는 화면이 정한 값(선호 설정 미리보기, 불러온 프로필)을 따른다.
    화면을 연 채 이벤트 기간이 끝나면 그 프로필의 이벤트 전 책(ui_theme_fallback), 없으면 기본 테마 (resolve)."""
    s = st.session_state
    if "ui_theme" not in s:
        if user_id:
            use_profile(saved_profile(user_id), rerun=False)
        else:
            s["ui_theme"] = DEFAULT_THEME
    return resolve(s["ui_theme"], fallback=s.get("ui_theme_fallback"))


def use(theme_id: str | None, fallback: str | None = None, rerun: bool = True) -> None:
    """페이지가 그리는 중에 고른 테마를 바꾼다. 이미 같으면 아무것도 하지 않고,
    다르면 이번 실행의 CSS가 이미 들어갔으므로 다시 실행해 새 CSS로 그린다.
    fallback: 화면을 연 채 이벤트 기간이 끝나면 보여 줄 책 (프로필의 이벤트 전 책)."""
    s = st.session_state
    tid = get_theme(theme_id).id
    s["ui_theme_fallback"] = _regular(fallback)
    if s.get("ui_theme") != tid:
        s["ui_theme"] = tid
        if rerun:
            st.rerun()


def use_profile(profile: dict | None, rerun: bool = True) -> None:
    """프로필의 책으로 (profile_theme, 끝난 이벤트 테마면 이전 책). 알림함·도서 검색·선호 설정이 부른다."""
    profile = profile or {}
    use(profile_theme(profile), fallback=profile.get(BEFORE_EVENT_KEY), rerun=rerun)


# 클릭 효과 (U-9): 화면 어디를 누르든 누른 자리에 .nb-click-mark를 붙인다 (모양·움직임은 base.css와 --nb-press-*).
# 누른 좌표는 CSS로 알 수 없어 이것만 JavaScript. 다시 실행될 때마다 들어가도 처리기는 창마다 한 번만 단다.
# 마우스 왼쪽 단추·터치·펜 모두(pointerdown), 동작 줄이기면 붙이지 않음. 표지 애니메이션은 여전히 CSS만.
CLICK_JS = (
    '<span class="nb-click-js" hidden></span>'
    "<script>(() => {"
    "if (window.__nbClickMark) return; window.__nbClickMark = true;"
    "const reduce = window.matchMedia('(prefers-reduced-motion: reduce)');"
    "document.addEventListener('pointerdown', (e) => {"
    "if (reduce.matches || e.button > 0) return;"
    "const m = document.createElement('span');"
    "m.className = 'nb-click-mark'; m.setAttribute('aria-hidden', 'true');"
    "m.style.left = e.clientX + 'px'; m.style.top = e.clientY + 'px';"
    "document.body.appendChild(m);"
    "m.addEventListener('animationend', (a) => { if (a.animationName === 'nb-press-fade') m.remove(); });"
    "setTimeout(() => m.remove(), 2000);"
    "}, {capture: true, passive: true});"
    "})();</script>"
)

_clock = time.monotonic  # 검사에서 바꿔 끼움


def should_show_cover(now: float | None = None) -> bool:
    """세션의 첫 실행부터 COVER_SECONDS 동안만 True."""
    now = _clock() if now is None else now
    started = st.session_state.setdefault("ui_cover_started", now)
    return now - started < COVER_SECONDS


def apply(user_id: str | None = None) -> None:
    """모든 페이지 공통: 테마 CSS를 넣고, 세션 처음이면 표지를 그린다. page.run() 전에 부른다.
    user_id: 세션 처음에 저장된 테마를 읽을 사용자 (표지부터 그 사용자의 책으로)."""
    theme_id = current_theme_id(user_id)
    st.html(f"<style>{theme_css(theme_id)}</style>")  # 스타일만 있으면 자리를 차지하지 않음
    st.html(CLICK_JS, unsafe_allow_javascript=True)  # 칸은 base.css가 숨김
    if should_show_cover():
        st.html(cover_html(theme_id))


# ---- v7 디자인: 하단 탭 바와 홈 머리 ----
# 화면 구조: 하단 탭 4개(홈=알림함, 책 찾기=도서 검색, 내 책장=즐겨찾기, 나의 도서관=주 이용 도서관).
# 선호 설정·환경설정은 화면 오른쪽 위 두 단추(settings_links: 조절 막대 → 선호 설정, 톱니바퀴 → 환경설정)에서,
# 도서 정보는 책 카드에서 연다 (탭에는 없음).
TABS = (
    ("home", "홈", "inbox_page.py"),
    ("find", "책 찾기", "book_search_page.py"),
    ("shelf", "내 책장", "favorites_page.py"),
    ("library", "나의 도서관", "libraries_page.py"),
)
# 페이지(url_path) → 선택해 보일 탭. 도서 정보는 책 찾기, 설정 화면은 홈 아래로 본다
TAB_OF_PAGE = {"": "home", "inbox": "home", "settings": "home", "preferences": "home",
               "search": "find", "book": "find", "favorites": "shelf", "libraries": "library"}


SETTINGS_LINKS = (("nb_prefs", "선호 설정", "settings_page.py"), ("nb_gear", "환경설정", "preferences_page.py"))


# 선호 설정·환경설정의 '뒤로'가 돌아갈 화면: 마지막으로 본 하단 탭 화면 (없으면 홈)
BACK_PAGES = {"": "inbox_page.py", "inbox": "inbox_page.py", "search": "book_search_page.py",
              "favorites": "favorites_page.py", "libraries": "libraries_page.py"}


def remember_page(url_path: str | None) -> None:
    """하단 탭 화면이면 기억해 둔다 (back_page). streamlit_app이 페이지마다 부른다."""
    page = BACK_PAGES.get(url_path or "")
    if page:
        st.session_state["nb_back_page"] = page


def back_page() -> str:
    return st.session_state.get("nb_back_page", BACK_PAGES["inbox"])


def _settings_links() -> None:
    """선호 설정(조절 막대 그림)·환경설정(톱니바퀴 그림) 단추 두 개. 그림은 base.css(--nb7-icon-prefs·--nb7-icon-settings)."""
    for key, label, page in SETTINGS_LINKS:
        with st.container(key=key, width="content"):
            st.page_link(page, label=label, help=label)


def settings_links(url_path: str | None) -> None:
    """하위 화면 머리 띠 오른쪽 위에 선호 설정·환경설정 단추. 홈은 머리(home_hero) 안에 따로 두고, 도서 정보에는 두지 않는다."""
    if (url_path or "") in ("", "inbox", "book"):
        return
    with st.container(key="nb_setlinks", horizontal=True, width="content", gap="small"):
        _settings_links()


def tabbar(url_path: str | None) -> None:
    """하단 탭 바 (st.page_link 4개). 모양은 base.css의 .st-key-nb_tabbar, 그림은 --nb7-nav-* 변수.
    선택된 탭은 칸 키 끝에 _on을 붙여 채운 그림·강조색으로 그린다."""
    current = TAB_OF_PAGE.get(url_path or "")
    with st.container(key="nb_tabbar"):
        for tab, label, page in TABS:
            with st.container(key=f"nb_tab_{tab}{'_on' if tab == current else ''}"):
                st.page_link(page, label=label)


def _home_search() -> None:
    """홈 검색창 콜백: 검색어를 남기고(nb_goto_q) 다음 실행에서 책 찾기로 옮긴다 (콜백 안에서는 switch_page 불가)."""
    s = st.session_state
    q = (s.get("nb_home_q") or "").strip()
    if q:
        s["nb_goto_q"] = q
    s["nb_home_q"] = ""


def home_hero(libraries: list[dict] | None = None) -> None:
    """홈(알림함) 머리: 테마 4:3 그림 위에 로고, 선호 설정·환경설정 단추,
    '어떤 책을 찾고 있나요?', 책 제목 검색창(→ 책 찾기에서 바로 검색), 주 이용 도서관 칩(→ 나의 도서관)."""
    s = st.session_state
    q = s.pop("nb_goto_q", None)
    if q:
        from nextbook.ui import book_search  # 늦게 불러와 순환 import를 피함
        s["b_q"] = q
        book_search._search()
        st.switch_page("book_search_page.py")
    libs = sorted(libraries or [], key=lambda x: x.get("priority") or 99)
    if libs:
        from nextbook.names import short_library_name  # '서울특별시교육청구로도서관' → '구로도서관'
        first = short_library_name(libs[0].get("lib_name")) or libs[0].get("lib_name") or "주 이용 도서관"
        loc = first + (f" 외 {len(libs) - 1}곳" if len(libs) > 1 else "")
    else:
        loc = "주 이용 도서관 등록하기"
    with st.container(key="nb_hero"):
        with st.container(key="nb_hero_bar", horizontal=True, vertical_alignment="center"):
            with st.container(key="nb_brand", width="content"):  # 로고만 (링크 없음, 12/22)
                st.html(f'<div class="nb7-brand" role="img" aria-label="{AGENT_NAME}"></div>')
            with st.container(key="nb_hero_links", horizontal=True, width="content", gap="small"):
                _settings_links()
        st.html('<h2 class="nb7-ask">어떤 책을 찾고 있나요?</h2>')
        st.text_input("책 제목", key="nb_home_q", placeholder="책 제목을 입력해 주세요",
                      label_visibility="collapsed", on_change=_home_search)
        with st.container(key="nb_loc", width="content"):
            st.page_link("libraries_page.py", label=f"{loc} ›")
