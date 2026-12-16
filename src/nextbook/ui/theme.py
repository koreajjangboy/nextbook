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
- 커서·클릭 효과는 나중 작업 (CONCEPT.md 3장 ③ '나중에 할 것').
"""

import html
import time
from dataclasses import dataclass
from pathlib import Path

import streamlit as st

THEME_DIR = Path(__file__).resolve().parent / "themes"
BASE_CSS = THEME_DIR / "base.css"
DEFAULT_THEME = "manuscript"
COVER_SECONDS = 4.0  # 표지 애니메이션(약 2.8초)보다 조금 길게
AGENT_NAME = "다음책"

# 테마 CSS가 반드시 정해야 하는 변수 (base.css가 이 변수로만 색·글꼴·질감을 씀)
REQUIRED_VARS = (
    "--nb-desk", "--nb-paper", "--nb-paper-deep", "--nb-ink", "--nb-ink-soft", "--nb-rule",
    "--nb-accent", "--nb-accent-ink", "--nb-font-body", "--nb-font-title", "--nb-paper-texture",
    "--nb-cover", "--nb-cover-ink", "--nb-cover-texture", "--nb-hinge", "--nb-open-angle",
)


@dataclass(frozen=True)
class Theme:
    id: str
    name: str          # 선호 설정 '내 책 고르기'에 보일 이름
    css_file: str      # THEME_DIR 안의 파일 이름
    cover_subtitle: str
    cover_mark: str    # 표지 아래쪽 작은 표시 (글자만, 이모지 쓰지 않음)
    blurb: str = ""    # '내 책 고르기'에서 이름 옆 한 줄 설명


# id는 프로필 ui_theme 값 (profile_store.UI_THEMES와 같아야 함, check_theme.py가 확인)
THEMES: dict[str, Theme] = {
    "manuscript": Theme("manuscript", "중세 필사본", "manuscript.css",
                        cover_subtitle="도서관을 대신 지켜보는 독서 비서", cover_mark="Liber Proximus",
                        blurb="양피지에 갈색 잉크, 붉은 주서. 왼쪽으로 펼침"),
    "seonjang": Theme("seonjang", "한국 옛 책 (선장본)", "seonjang.css",
                      cover_subtitle="도서관을 대신 지켜보는 독서 비서", cover_mark="卷之一",
                      blurb="한지에 먹, 붉은 인주. 실로 꿰맨 오른쪽을 축으로 펼침"),
    "passport": Theme("passport", "독서 여권", "passport.css",
                      cover_subtitle="도서관을 오가는 독서 비서", cover_mark="독서 여권",
                      blurb="무늬 인쇄 속지에 도장. 수첩처럼 왼쪽으로 펼침"),
    # 선물 포장(이벤트 테마)도 CSS 파일만 추가해 여기에 등록한다.
}


def get_theme(theme_id: str | None) -> Theme:
    """없는 테마 id면 기본 테마."""
    return THEMES.get(theme_id or "", THEMES[DEFAULT_THEME])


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


def saved_theme(user_id: str) -> str:
    """프로필에 저장된 테마('내 책 고르기'). 프로필이 없거나 DB를 못 읽으면 기본 테마."""
    from nextbook import profile_store  # 화면 밖 검사(check_css 등)가 DB 없이 이 모듈을 쓰도록 늦게 불러옴

    try:
        profile = profile_store.load_profile(user_id)
    except Exception:
        return DEFAULT_THEME
    return get_theme((profile or {}).get("ui_theme")).id


def current_theme_id(user_id: str | None = None) -> str:
    """지금 세션의 테마. 세션 처음에는 user_id 프로필에 저장된 테마로 정한다.
    그 뒤에는 화면이 정한 값(선호 설정 '내 책 고르기' 미리보기, 불러온 프로필)을 따른다."""
    s = st.session_state
    if "ui_theme" not in s:
        s["ui_theme"] = saved_theme(user_id) if user_id else DEFAULT_THEME
    return get_theme(s["ui_theme"]).id


def use(theme_id: str | None) -> None:
    """페이지가 그리는 중에 테마를 바꾼다. 이미 그 테마면 아무것도 하지 않고,
    다르면 이번 실행의 CSS가 이미 들어갔으므로 다시 실행해 새 CSS로 그린다."""
    tid = get_theme(theme_id).id
    if st.session_state.get("ui_theme") != tid:
        st.session_state["ui_theme"] = tid
        st.rerun()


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
    if should_show_cover():
        st.html(cover_html(theme_id))
