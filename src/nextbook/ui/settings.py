"""Step 3-1: 선호 설정 페이지와 환경설정 페이지.

- 선호 설정(render): 관심 주제(대주제 고르기 + 관심 키워드), 제외 조건(제외할 주제 고르기 + 제외 키워드).
  (관심 세부 주제 입력 칸과 제외할 독자 대상은 12/17 뺌,
  저장된 exclude.add_code는 그대로 둠. 관심 세부 주제 interests.dtl_kdc는 12/18 판단에서도 뺌)
- 주 이용 도서관(render_libraries): 등록·우선순위, 찾기 탭 '이름으로 검색' / '근처에서 찾기'(지도와 가까운 순 목록).
  근처 도서관 기준점·반경은 12/17 선호 설정에서 이 페이지(근처에서 찾기)로 옮김.
  등록할 때 그 도서관이 신착 정보를 주는지 한 번 확인해 DB에 남기고(library_store.check_arrival_support, U-2),
  주지 않으면(libCodeErr·libTypeErr) 등록은 하되 순위 목록 아래 안내와 이름 뒤 '신착 없음' 표시. 확인 못 하면 안내 없음.
  확인 결과가 없는 등록 도서관(기능 전에 등록했거나 그때 확인 못 한 곳)은 순위 목록을 그릴 때 세션마다 한 번 확인한다.
  이름으로 검색 결과도 근처에서 찾기와 같은 목록(줄마다 이름 · 지역, '등록'/'등록됨' 버튼, lib_rows)으로 보인다 (12/17).
- 환경설정(render_env, 알림함 아래 메뉴): '내 책 고르기'(화면 테마)와 알림(알림 강도, 알아서 해 줄 일 = 미리 허락한 행동).
  12/22: '먼저 물어볼 일'(체크 = 승인 필요)을 '알아서 해 줄 일'(체크 = 미리 허락, 알아서 실행)로 바꿈.
  저장 형식은 그대로 approval_required = 체크하지 않은 행동 (승인 없이는 실행하지 않음 = 하지 않음).
- 세 페이지는 같은 프로필을 편집하고, 각 페이지의 '저장'은 그 페이지 항목만 바꿔 저장한다 (나머지는 마지막으로 불러온·저장한 값).

- 프로필은 profile_store.load_profile()로 불러오고 save_profile()로 저장한다 (형식은 data/profiles/README.md).
- 주 이용 도서관은 DB의 전체 도서관 목록에서 이름으로 검색해 최대 MAX_LIBRARIES곳 등록, 순서가 우선순위.
- 근처 도서관 기준점은 지도를 클릭하거나 '현재 위치로'로 정하고, 반경은 1~10km.
  (12/17 '기준점 사용' 체크박스와 위도·경도 칸은 뺌. 기준점이 없는 프로필은 정할 때까지 home_point = null)
  '현재 위치로' 버튼은 브라우저 위치(streamlit-js-eval)를 기준점으로 쓴다. 클릭·현재 위치로 바꾸면 기준점 이름도 바꾼다.
  지도에는 반경 안의 도서관을 점으로 찍는다 (주 이용 도서관은 테마 강조색, 그 밖은 옅은 잉크색, 마우스를 올리면 이름·거리).
  지도 안 이름표·버튼·핀·반경 색은 테마를 따른다 (map_style).
- '내 책 고르기'(화면 테마)는 고르는 즉시 이 세션 화면에 입혀 보고, '저장'을 누르면 프로필 ui_theme에 남는다.
  불러오기·다른 페이지에 다녀오기로 저장값으로 돌아가면 화면 테마도 저장값으로 돌아간다.
  이벤트 테마(선물 포장)를 저장하면 그 전 책·기간 끝 날짜도 함께 남기고, 기간이 끝나면 그 전 책으로 보이고 그 책이
  골라져 있다 (theme.profile_theme·with_theme_choice, U-8).
- 화면에서 다루지 않는 항목(reader, 읽은 책·찜한 책·대출 중인 책 등)은 불러온 값을 그대로 저장한다.
- 위젯 값은 session_state의 's_' 키에 둔다. 불러오기 → fill_state(), 저장 → build_profile(s, part).
  다른 페이지에서 오면 위젯 값이 지워지거나 그 페이지에서 바꾼 값이 남아 있으므로, 마지막으로 불러온·저장한 값으로 다시 채운다.
"""

import html
import sys

import streamlit as st
from streamlit_js_eval import get_geolocation

from nextbook import library_store, nearby, profile_store
from nextbook.actions import ACTIONS
# 환경설정 '알아서 해 줄 일'에 보이는 행동 (12/22: 예약 안내는 화면에서 뺌, 알림 카드의 '예약' 단추가 도서관 홈페이지로 잇는다).
# 화면에 없는 행동은 저장할 때 늘 approval_required에 넣어 허락하지 않은 것으로 둔다 (보이지 않는 행동이 자동 실행되지 않게)
SHOWN_ACTIONS = ("email_draft", "kakao_message")
from nextbook.names import short_library_name
from nextbook.ui import theme

# 지도 패키지(folium·streamlit_folium, 그리고 folium을 쓰는 map_style)는 '근처에서 찾기' 탭을 열 때만 불러온다.
# folium이 pandas까지 불러와 약 1초 걸려서, 맨 위에서 불러오면 선호 설정·환경설정 첫 방문이 그만큼 늦었음 (12/17 측정)

DEFAULT_USER = "demo"
MAX_LIBRARIES = 20  # 화면에서 등록할 수 있는 주 이용 도서관 수 (12/16 3곳 → 20곳). 저장소는 개수를 제한하지 않음
DEFAULT_CENTER = (37.5665, 126.9780)  # 기준점도 현재 위치도 없을 때 지도 중심 (서울시청). map_center 참고
KDC_NAMES = {
    "0": "총류", "1": "철학", "2": "종교", "3": "사회과학", "4": "자연과학",
    "5": "기술과학", "6": "예술", "7": "언어", "8": "문학", "9": "역사",
}
PREFS, LIBS, ENV = "prefs", "libs", "env"  # build_profile의 part: 각 페이지 항목 (None이면 전부)
ALERT_NAMES = {"quiet": "조용", "normal": "보통", "active": "적극"}
# 알림 강도 설명: 라디오의 captions로 넘기고, 화면에서는 마우스를 올리거나 고를 때만 쪽지로 보인다 (base.css)
ALERT_HELP = {
    "quiet": "꼭 필요한 소식만 알려요. 인기 순위 변화는 건너뛰어요",
    "normal": "반납 임박처럼 급한 소식은 바로, 추천은 주간 묶음으로",
    "active": "추천도 생기는 대로 바로 알려요",
}
# 알아서 해 줄 일: 각 행동이 무엇을 하는지 (이름 옆 한 줄). reservation_guide는 화면에 없음 (12/22)
ACTION_HELP = {
    "reservation_guide": "대출 중인 책을 예약하는 방법을 정리해 드려요",
    "email_draft": "책 소식을 메일로 보내요",
    "kakao_message": "책 소식을 카톡으로 짧게 보내요",
}


# ---- 화면과 상관없는 변환 (검사에서 직접 부름) ----

def parse_list(text: str | None) -> list[str]:
    """쉼표로 나눈 목록. 앞뒤 공백을 지우고 빈 값과 중복은 뺀다 (순서 유지)."""
    items = [x.strip() for x in (text or "").split(",")]
    return list(dict.fromkeys(x for x in items if x))


def join_list(items) -> str:
    return ", ".join(str(x) for x in items or [])


def ex_topic_options(exclude: dict | None) -> list[str]:
    """'제외할 주제' 보기: 대주제 10개 + 예전에 두 자리로 저장한 제외 세부 주제(보이고 뺄 수 있게).
    사전 필터는 분류번호가 이 코드로 시작하는지 보므로 한 자리('8')도 두 자리('81')도 그대로 동작한다."""
    legacy = [str(c) for c in (exclude or {}).get("dtl_kdc", []) if str(c) not in KDC_NAMES]
    return list(KDC_NAMES) + list(dict.fromkeys(legacy))


def ex_topic_name(code: str) -> str:
    return KDC_NAMES[code] if code in KDC_NAMES else f"{code} (예전에 고른 세부 주제)"


def renumber(libs: list[dict]) -> list[dict]:
    """목록 순서대로 priority를 1부터 다시 매긴다."""
    return [{**lib, "priority": i + 1} for i, lib in enumerate(libs)]


def click_to_point(result: dict | None, last: tuple | None) -> tuple[float, float] | None:
    """st_folium 결과에서 새로 클릭한 위치(위도, 경도)를 꺼낸다. 클릭이 없거나 이미 반영한 위치면 None."""
    clicked = (result or {}).get("last_clicked")
    if not clicked:
        return None
    point = (round(float(clicked["lat"]), 5), round(float(clicked["lng"]), 5))
    return None if last is not None and tuple(last) == point else point


def fill_state(profile: dict) -> None:
    """프로필 값을 위젯 상태로 옮긴다 (위젯을 그리기 전에 불러야 함)."""
    s = st.session_state
    interests, exclude = (profile.get(k) or {} for k in ("interests", "exclude"))
    point = profile.get("home_point")
    s["s_base"] = profile
    s["s_libs"] = renumber(sorted(profile.get("libraries", []), key=lambda lib: lib.get("priority") or 99))
    s["s_kdc"] = [str(c) for c in interests.get("kdc", []) if str(c) in KDC_NAMES]
    s["s_keywords"] = join_list(interests.get("keywords"))
    s["s_ex_kdc"] = list(dict.fromkeys(str(c) for c in exclude.get("dtl_kdc", [])))
    s["s_ex_kw"] = join_list(exclude.get("keywords"))
    s["s_alert"] = profile.get("alert_level") if profile.get("alert_level") in ALERT_NAMES else "normal"
    for action in SHOWN_ACTIONS:
        s[f"s_appr_{action}"] = action not in profile.get("approval_required", list(ACTIONS))  # 체크 = 미리 허락
    s["s_use_point"] = point is not None
    s["s_lat"] = float(point["lat"]) if point else DEFAULT_CENTER[0]
    s["s_lon"] = float(point["lon"]) if point else DEFAULT_CENTER[1]
    s["s_label"] = (point or {}).get("label") or ""
    s["s_radius"] = int(round(profile.get("nearby_radius_km", profile_store.DEFAULT_RADIUS_KM)))
    s["s_theme"] = theme.profile_theme(profile)  # 끝난 이벤트 테마면 이벤트 전 책, 신규 사용자는 독서 여권 (U-8)
    s["s_search_results"] = None
    s["s_near_pick"] = None  # 근처에서 찾기에서 지도·목록으로 고른 도서관
    s["s_saved"] = None  # 불러오거나 페이지를 옮기면 버튼은 다시 '저장'


def build_profile(s, part: str | None = None) -> tuple[dict, list[str]]:
    """위젯 상태로 저장할 프로필을 만든다. (프로필, 입력 오류 목록)을 돌려준다.
    part가 PREFS·LIBS·ENV면 그 페이지 항목만 바꾸고 나머지는 불러온 값(s_base) 그대로."""
    errors = []
    base = s["s_base"]
    profile = dict(base)  # 화면에서 다루지 않는 항목과 키 순서를 그대로 둔다
    if part in (None, PREFS):
        errors += _apply_prefs(s, profile)
    if part in (None, LIBS):  # 주 이용 도서관 페이지: 도서관 목록과 근처 찾기의 기준점·반경 (12/17 선호 설정에서 옮김)
        profile["libraries"] = renumber(s["s_libs"])
        profile["home_point"] = ({"lat": float(s["s_lat"]), "lon": float(s["s_lon"]),
                                  "label": s["s_label"].strip() or "지도에서 고른 곳"}
                                 if s["s_use_point"] else None)
        profile["nearby_radius_km"] = int(s["s_radius"])
    if part in (None, ENV):
        profile["alert_level"] = s["s_alert"]
        # 체크 안 한 행동 + 화면에 없는 행동(예약 안내)
        profile["approval_required"] = [a for a in ACTIONS if a not in SHOWN_ACTIONS or not s[f"s_appr_{a}"]]
        # 고른(보이는) 책을 ui_theme으로. 이벤트 테마면 이벤트 전 책·끝 날짜도 함께, 다른 책이면 지움 (U-8)
        # 기간이 끝난 뒤 저장하면 라디오가 이벤트 전 책이므로 기본 책으로 덮이지 않음.
        # 선호 설정·주 이용 도서관 저장(PREFS·LIBS)은 테마 항목을 건드리지 않음
        profile = theme.with_theme_choice(profile, s.get("s_theme"))
    profile.pop("event_theme", None)  # 예전 '이벤트 테마 자동 켜기' 항목 (이벤트 테마도 고르는 책이 됨)
    return profile, errors


def _apply_prefs(s, profile: dict) -> list[str]:
    """선호 설정 페이지 항목을 profile에 넣는다. 입력 오류 목록을 돌려준다 (12/17 숫자 입력 칸을 없애 지금은 늘 빈 목록).
    관심 세부 주제(interests.dtl_kdc)는 12/17 화면에서, 12/18 판단에서도 뺐다 (저장할 때 profile_store가 지움).
    '제외할 주제'는 exclude.dtl_kdc에 그대로 저장한다 (대주제 한 자리 + 예전 두 자리 값).
    제외할 독자 대상(exclude.add_code)도 12/17 화면에서 뺐고, 저장된 값은 그대로 둔다."""
    base = s["s_base"]
    interests = base.get("interests") or {}
    profile["interests"] = {**interests, "kdc": sorted(s["s_kdc"]), "keywords": parse_list(s["s_keywords"])}
    profile["interests"].pop("dtl_kdc", None)
    profile["exclude"] = {**(base.get("exclude") or {}),
                          "dtl_kdc": sorted(s["s_ex_kdc"]), "keywords": parse_list(s["s_ex_kw"])}
    return []


# ---- 버튼 콜백 (스크립트가 다시 돌기 전에 실행됨) ----

def _load(user_id: str) -> bool:
    s = st.session_state
    try:
        profile = profile_store.load_profile(user_id)
    except Exception as e:  # DB 미설정·연결 실패를 화면에 보여 줌
        s["s_notice"] = ("error", f"프로필을 불러오지 못했습니다: {e}")
        return False
    if profile is None:
        s["s_notice"] = ("error", f"'{user_id}' 프로필이 없습니다 (DB와 data/profiles/{user_id}.json 모두).")
        return False
    fill_state(profile)  # 성공하면 따로 알리지 않음 (불러온 값이 화면에 보이므로)
    return True


def _preview_theme() -> None:
    """'내 책 고르기'를 바꾸면 다음 실행부터 그 테마 CSS로 그림 (저장 전 미리보기).
    이벤트 테마를 미리 보다가 기간이 끝나면 저장된 프로필로 보이는 책으로."""
    s = st.session_state
    s["ui_theme"] = s["s_theme"]
    s["ui_theme_fallback"] = theme.profile_theme(s["s_base"])


def _search() -> None:
    s = st.session_state
    query = s["s_search_q"].strip()
    if not query:
        s["s_search_results"] = None
        return
    try:
        s["s_search_results"] = library_store.find_libraries_by_name(query)
    except library_store.LibraryListEmpty as e:  # 목록이 비었으면 오류 대신 만드는 명령을 안내 (U-4)
        s["s_search_results"] = None
        s["s_lib_notice"] = ("info", str(e))
    except Exception as e:
        s["s_search_results"] = None
        s["s_lib_notice"] = ("error", f"도서관 검색 실패: {e}")


NO_ARRIVALS = "이 도서관은 정보나루에 신착 정보가 없어 신착 알림이 오지 않습니다."


def check_arrivals(lib_code: str) -> bool | None:
    """도서관이 신착 정보를 주는지 (저장된 결과 → 없으면 newArrivalBook 1번 → 저장).
    확인 못 하면(캐시 모드·키 없음·조회 실패·DB 오류) None. 등록은 결과와 상관없이 한다.
    이 세션에서 확인을 시도한 도서관은 s_arrival_tried에 남겨, 순위 목록을 그릴 때 다시 시도하지 않는다."""
    st.session_state.setdefault("s_arrival_tried", set()).add(str(lib_code))
    try:
        return library_store.check_arrival_support(lib_code)
    except Exception as e:  # 조용히 넘기되 원인은 남김 (12/17: public에 마이그레이션 004가 없어 확인이 안 됐음)
        print(f"[신착 제공 확인] {lib_code}: 확인 실패 ({e})", file=sys.stderr)
        return None


def _arrival_marks(codes: tuple[str, ...]) -> dict[str, bool]:
    """순위 목록의 '신착 없음' 표시에 쓰는 확인 결과. 못 읽으면 표시 없이.
    저장된 결과가 없는 등록 도서관(이 기능 전에 등록했거나 그때 확인하지 못한 곳)은 세션마다 한 번만 확인한다.
    확인되면 저장되므로 그다음부터는 호출 0번."""
    try:
        marks = library_store.arrival_support(list(codes))
    except Exception as e:
        print(f"[신착 제공 확인] 저장된 결과를 읽지 못함 ({e})", file=sys.stderr)
        return {}
    tried = st.session_state.get("s_arrival_tried", set())
    for code in codes:
        if code not in marks and code not in tried:
            result = check_arrivals(code)
            if result is not None:
                marks[code] = result
    return marks


def _register(lib: dict) -> None:
    """도서관을 주 이용 도서관 목록 끝에 더한다 (이름 검색·근처에서 찾기 공통).
    알림은 순위 목록 바로 아래(s_reg_notice)에 보여 두 탭 어디서 등록해도 보인다."""
    s = st.session_state
    libs = s["s_libs"]
    name = short_library_name(lib["lib_name"])
    if any(x["lib_code"] == lib["lib_code"] for x in libs):
        s["s_reg_notice"] = ("warning", f"{name}은(는) 이미 등록되어 있습니다.")
    elif len(libs) >= MAX_LIBRARIES:
        s["s_reg_notice"] = ("warning", f"주 이용 도서관은 최대 {MAX_LIBRARIES}곳까지 등록할 수 있습니다.")
    else:
        new = {"lib_code": str(lib["lib_code"]), "lib_name": lib["lib_name"], "address": lib.get("address")}
        s["s_libs"] = renumber([*libs, new])  # 목록에 바로 보이므로 따로 알리지 않음
        if check_arrivals(new["lib_code"]) is False:  # 신착을 주지 않는 도서관만 안내 (확인 못 함은 조용히)
            s["s_reg_notice"] = ("info", f"{name}: {NO_ARRIVALS}")


def _move(index: int, step: int) -> None:
    libs = list(st.session_state["s_libs"])
    j = index + step
    if 0 <= j < len(libs):
        libs[index], libs[j] = libs[j], libs[index]
    st.session_state["s_libs"] = renumber(libs)


def _remove(index: int) -> None:
    libs = list(st.session_state["s_libs"])
    libs.pop(index)
    st.session_state["s_libs"] = renumber(libs)


def _show(notice_key: str) -> None:
    notice = st.session_state.pop(notice_key, None)
    if notice:
        getattr(st, notice[0])(notice[1])


# ---- 화면 ----

def _theme_section() -> None:
    s = st.session_state
    st.header("내 책 고르기")
    today = theme.kst_today()
    ids = theme.available_themes(today)  # 기간 밖 이벤트 테마는 목록에 없음
    base = s["s_base"]
    if s["s_theme"] not in ids:  # 화면을 연 채 이벤트 기간이 끝난 경우: 이벤트 전 책(없으면 기본 책)으로
        s["s_theme"] = theme.profile_theme(base, today)
        s["ui_theme"] = s["s_theme"]
    st.radio("책", options=ids, key="s_theme", format_func=lambda t: theme.THEMES[t].name,
             captions=[theme.THEMES[t].blurb for t in ids], on_change=_preview_theme,
             label_visibility="collapsed")
    if theme.event_ended(base, today):  # 저장된 이벤트 테마의 기간이 끝나 이벤트 전 책으로 보임
        saved = theme.get_theme(base.get("ui_theme"))
        year = f"{str(base.get(theme.EVENT_UNTIL_KEY))[:4]}년 " if base.get(theme.EVENT_UNTIL_KEY) else ""
        st.caption(f"저장된 '{saved.name}'은 {year}고를 수 있는 기간({saved.period_text()})이 지나 "
                   f"'{theme.THEMES[theme.profile_theme(base, today)].name}'으로 보입니다.")


@st.cache_data(ttl=3600, show_spinner=False)
def _homepages_cached(codes: tuple[str, ...]) -> dict[str, str]:
    return library_store.library_homepages(list(codes))


def _homepages(codes: tuple[str, ...]) -> dict[str, str]:
    """등록된 도서관의 홈페이지 주소. 못 읽으면(DB 연결 실패 등) 링크 없이 이름만."""
    try:
        return _homepages_cached(codes)
    except Exception:
        return {}


def _libraries_section() -> None:
    s = st.session_state
    libs = s["s_libs"]
    if len(libs) > MAX_LIBRARIES:
        st.warning(f"등록된 도서관이 {len(libs)}곳입니다. 화면에서는 {MAX_LIBRARIES}곳까지만 새로 등록할 수 있습니다.")
    if not libs:
        st.info("등록된 도서관이 없습니다. 아래에서 이름으로 검색하거나 근처에서 찾아 등록하세요.")
    homepages = _homepages(tuple(lib["lib_code"] for lib in libs))
    marks = _arrival_marks(tuple(lib["lib_code"] for lib in libs))
    for i, lib in enumerate(libs):
        code = lib["lib_code"]
        # 한 줄: 순위·이름(조금 크게, 누르면 홈페이지) | 오른쪽 끝에 올리기·내리기·삭제를 테마 그림으로 같은 크기·좁은 간격으로,
        # 줄바꿈 없이 한 줄에 (base.css .st-key-s_lib_btns_). 12/17 주소는 뺌
        with st.container(key=f"s_lib_row_{code}"):
            name_col, btn_col = st.columns([3, 1], vertical_alignment="center")
            name = html.escape(short_library_name(lib["lib_name"]))
            url = homepages.get(code)
            if url:
                name = (f'<a class="nb-lib-home" href="{html.escape(url, quote=True)}" target="_blank" '
                        f'rel="noopener" title="도서관 홈페이지 열기">{name}</a>')
            # 신착을 주지 않는 도서관은 이름 뒤에 작은 '신착 없음' (마우스를 올리면 이유). 확인 못 한 도서관은 표시 없음
            badge = (f' <span class="nb-lib-noarrival" title="{html.escape(NO_ARRIVALS, quote=True)}">신착 없음</span>'
                     if marks.get(code) is False else "")
            name_col.markdown(f'<span class="nb-lib-rank">{i + 1}순위</span> <span class="nb-lib-name">{name}</span>'
                              f'{badge}', unsafe_allow_html=True)
            with btn_col.container(key=f"s_lib_btns_{code}", horizontal=True, horizontal_alignment="right",
                                   gap="small"):
                st.button("↑", key=f"s_up_{code}", on_click=_move, args=(i, -1), disabled=i == 0,
                          help="우선순위 올리기")
                st.button("↓", key=f"s_down_{code}", on_click=_move, args=(i, 1),
                          disabled=i == len(libs) - 1, help="우선순위 내리기")
                st.button("×", key=f"s_del_{code}", on_click=_remove, args=(i,), help="목록에서 삭제")
    _show("s_reg_notice")


def _name_search() -> None:
    """이름으로 검색 탭."""
    s = st.session_state
    libs = s["s_libs"]
    query_col, button_col = st.columns([4, 1], vertical_alignment="bottom")
    # 검색어를 넣고 엔터를 쳐도 검색 (값이 바뀌면 on_change가 불림)
    query_col.text_input("도서관 이름으로 검색", key="s_search_q", placeholder="예: 구로, 서울도서관",
                         on_change=_search)
    button_col.button("검색", key="s_search", on_click=_search)
    _show("s_lib_notice")
    results = s.get("s_search_results")
    if results is None:
        return
    if not results:
        st.info("검색 결과가 없습니다.")
        return
    # 근처에서 찾기와 같은 목록 모양: 줄마다 이름 · 지역, 오른쪽 '등록' 또는 '등록됨' (12/17, 예전엔 고르기 칸 + 등록 버튼)
    st.caption(f"검색 결과 {len(results)}곳")
    registered = {str(x["lib_code"]) for x in libs}
    lib_rows(results, registered, "s_name", place_text, height=360 if len(results) > 8 else "content")


def place_text(lib: dict) -> str:
    """이름 검색 목록에서 이름 옆에 붙일 곳: '서울 구로구'처럼 지역과 주소 둘째 단어(시·군·구). 모르면 '주소 없음'."""
    words = (lib.get("address") or "").split()
    district = words[1] if len(words) > 1 else ""
    return " ".join(x for x in (lib.get("region"), district) if x) or "주소 없음"


def lib_rows(libs: list[dict], registered: set[str], prefix: str, detail, pick: str | None = None,
             height: int | str = 360) -> None:
    """도서관 목록 (이름 검색·근처에서 찾기 공통). 줄마다 굵은 이름 · 덧붙임(detail(lib)), 오른쪽에 '등록' 또는 '등록됨'.
    키: 목록 {prefix}_list, 줄 {prefix}_row_/{prefix}_pick_(고른 도서관), 버튼 {prefix}_add_/{prefix}_done_ (모양은 base.css)."""
    full = len(st.session_state["s_libs"]) >= MAX_LIBRARIES
    with st.container(height=height, key=f"{prefix}_list"):
        for lib in libs:
            code = str(lib["lib_code"])
            with st.container(key=f"{prefix}_{'pick' if code == pick else 'row'}_{code}"):
                # 줄 높이·버튼 칸 너비·말줄임은 base.css (이름만 줄이고 덧붙임은 남김)
                name_col, btn_col = st.columns([4, 1.2], vertical_alignment="center")
                name = html.escape(short_library_name(lib["lib_name"] or code))
                name_col.markdown(f'<span class="nb-near-name"><b>{name}</b></span>'
                                  f'<span class="nb-near-dist"> · {html.escape(str(detail(lib)))}</span>',
                                  unsafe_allow_html=True)
                if code in registered:  # '등록'과 같은 크기·자리의 비활성 버튼 (모양은 점선·흐린 잉크)
                    btn_col.button("등록됨", key=f"{prefix}_done_{code}", disabled=True, width="stretch")
                else:
                    btn_col.button("등록", key=f"{prefix}_add_{code}", on_click=_register, args=(lib,),
                                   disabled=full, width="stretch")
    if full:
        st.caption(f"이미 {MAX_LIBRARIES}곳이 등록되어 있습니다. 하나를 삭제한 뒤 등록하세요.")


@st.cache_data(ttl=3600, show_spinner=False)
def _libraries_within(lat: float, lon: float, radius_km: float) -> list[dict]:
    return nearby.libraries_within(lat, lon, radius_km)


def _library_markers(fmap, libs: list[dict], registered, theme_id: str = theme.DEFAULT_THEME,
                     pick: str | None = None) -> None:
    """반경 안의 도서관을 테마 핀 그림으로 찍는다 (map_style.pin_icon). 주 이용 도서관은 우선순위 번호를 넣어 크게,
    그 밖은 번호 없이 작게, 지도·목록에서 고른 도서관은 가장 크게 맨 위에. registered는 우선순위 순서의 코드 목록
    (집합이면 번호 없이). 핀을 눌러도 지도 클릭(기준점 옮기기)으로 번지지 않음 (Leaflet 핀 기본값)."""
    import folium

    from nextbook.ui import map_style

    ranks = {code: i + 1 for i, code in enumerate(registered)} if isinstance(registered, (list, tuple)) else {}
    mine_codes = set(registered)
    for lib in sorted(libs, key=lambda x: (x["lib_code"] == pick, x["lib_code"] in mine_codes)):
        mine, picked = lib["lib_code"] in mine_codes, lib["lib_code"] == pick
        name = short_library_name(lib["lib_name"] or lib["lib_code"])
        folium.Marker(
            (lib["latitude"], lib["longitude"]),
            icon=map_style.pin_icon(theme_id, ranks.get(lib["lib_code"]), mine=mine, picked=picked),
            tooltip=map_style.tooltip(name, lib["distance_km"], mine),
            z_index_offset=1000 if picked else 500 if mine else 0,
        ).add_to(fmap)


def object_click_to_library(result: dict | None, libs: list[dict], last_count,
                            max_km: float = 0.3) -> tuple[str | None, int | None]:
    """st_folium 결과에서 새로 누른 도서관 점을 찾는다. (도서관 코드 또는 None, 이번 클릭 횟수).
    st_folium은 점의 중심이 아니라 누른 자리를 주므로, 그 자리에서 가장 가까운 도서관(max_km 안)을 고른다."""
    result = result or {}
    count = result.get("last_object_clicked_count")
    clicked = result.get("last_object_clicked")
    if count is None or count == last_count or not clicked or not libs:
        return None, count if count is not None else last_count
    lat, lng = float(clicked["lat"]), float(clicked["lng"])
    dist, code = min((nearby.distance_km(lat, lng, x["latitude"], x["longitude"]), x["lib_code"]) for x in libs)
    return (code if dist <= max_km else None), count


def _sync(widget_key: str, key: str) -> None:
    """탭 안 위젯 값을 상태 값으로 옮긴다. 탭을 닫으면 그 안 위젯 값은 Streamlit이 지우므로
    기준점 이름·반경은 위젯이 아닌 상태 값(s_label·s_radius)에 두고 위젯은 _w 키로 따로 쓴다."""
    st.session_state[key] = st.session_state[widget_key]


def set_point(s, point: tuple[float, float], label: str) -> None:
    """기준점을 새 위치로 바꾼다 (지도 클릭·현재 위치). 이름도 함께 바꿔, 예전 이름이 남지 않게 한다.
    위도·경도·이름 칸을 그리기 전에 불러야 한다."""
    s["s_lat"], s["s_lon"] = round(float(point[0]), 5), round(float(point[1]), 5)
    s["s_label"] = label
    s["s_use_point"] = True


def gps_result(value) -> tuple[tuple[float, float] | None, str | None]:
    """브라우저 위치 응답을 (위치, 오류 문구)로 바꾼다. 아직 응답이 없으면 (None, None)."""
    if not isinstance(value, dict):
        return None, None
    coords = value.get("coords") or {}
    if coords.get("latitude") is not None and coords.get("longitude") is not None:
        return (float(coords["latitude"]), float(coords["longitude"])), None
    code = (value.get("error") or {}).get("code")
    if code == 1:
        return None, "브라우저에서 위치 권한이 거부되었습니다. 주소창의 위치 권한을 허용한 뒤 다시 눌러 주세요."
    return None, "현재 위치를 확인하지 못했습니다. 잠시 뒤 다시 시도하거나 지도를 클릭해 정해 주세요."


def _ask_gps() -> None:
    s = st.session_state
    s["s_gps_n"] = s.get("s_gps_n", 0) + 1  # 누를 때마다 새 키로 물어야 브라우저가 다시 위치를 잰다
    s["s_gps_wait"] = True


def _gps_button() -> None:
    """'현재 위치로' 버튼: 지도 오른쪽 위에 올린 작은 정사각형 (위치 표시 아이콘, base.css).
    지도 상자(s_map_box) 안에서 그려야 지도 위에 놓인다."""
    st.button(":material/my_location:", key="s_gps", help="현재 위치로", on_click=_ask_gps)


def _gps_section() -> None:
    """'현재 위치로' 버튼을 누른 뒤 브라우저 위치(GPS·와이파이)를 받아 기준점으로 쓴다.
    응답은 비동기로 오므로, 기다리는 동안은 숨긴 컴포넌트를 계속 그린다. 버튼은 _gps_button."""
    s = st.session_state
    if not s.get("s_gps_wait"):
        return
    with st.container(key="s_gps_box"):  # 화면에는 안 보이게 (base.css)
        value = get_geolocation(component_key=f"s_gps_{s['s_gps_n']}")
    point, error = gps_result(value)
    if point:
        s["s_gps_wait"] = False
        set_point(s, point, "")  # 이름은 비워 둠: 칸에 '예: 집, 회사' 안내가 보이고, 비우면 '지도에서 고른 곳'으로 저장
        st.rerun()
    elif error:
        s["s_gps_wait"] = False
        st.warning(error)
    else:
        st.caption("현재 위치를 확인하고 있습니다...")


def map_center(s) -> tuple[float, float]:
    """지도를 처음 펼칠 곳: ① 가장 최근 위치(정해 둔 기준점, 이번에 지도·현재 위치로 고른 곳 포함)
    ② 없으면 브라우저가 알려 준 현재 위치(s_here) ③ 그것도 없으면 서울시청."""
    if s.get("s_use_point"):
        return (s["s_lat"], s["s_lon"])
    return tuple(s["s_here"]) if s.get("s_here") else DEFAULT_CENTER


def _locate_once() -> None:
    """기준점이 없을 때 한 번만 브라우저에 현재 위치를 묻는다 (지도 중심용, 기준점으로 정하지는 않음).
    응답이 오기 전·권한 거부·실패면 서울시청. 거부·실패면 이 세션에서는 다시 묻지 않는다 (s_here = None)."""
    s = st.session_state
    if s.get("s_use_point") or "s_here" in s:
        return
    with st.container(key="s_gps_box_auto"):  # 화면에는 안 보이게 (base.css)
        value = get_geolocation(component_key="s_gps_auto")
    point, error = gps_result(value)
    if point:
        s["s_here"] = point
    elif error:
        s["s_here"] = None


def _near_section() -> None:
    """근처에서 찾기 탭: 지도(기준점·반경·도서관 점)와 가까운 순 목록. 점이나 목록에서 골라 등록한다.
    기준점·반경은 알림함 '근처에서 빌리기'에도 쓰인다. 빈 곳을 누르면 기준점, 점을 누르면 그 도서관을 고름."""
    import folium  # 이 탭을 열 때만 (맨 위 주석 참고)
    from streamlit_folium import st_folium

    from nextbook.ui import map_style

    s = st.session_state
    _gps_section()
    _locate_once()
    center = map_center(s)
    tid = theme.current_theme_id()
    c = map_style.colors(tid)
    registered = {str(lib["lib_code"]) for lib in s["s_libs"]}
    no_list = False
    try:
        libs = _libraries_within(center[0], center[1], s["s_radius"])
    except library_store.LibraryListEmpty as e:  # 목록이 비었으면 오류 대신 안내, 지도만 보여 줌 (U-4)
        libs, no_list = [], True
        st.info(str(e))
    except Exception as e:  # DB 연결 실패 등: 지도만 보여 줌
        libs = []
        st.error(f"도서관 목록을 읽지 못했습니다: {e}")
    pick = s.get("s_near_pick")
    fmap = folium.Map(location=center, zoom_start=13)
    map_style.apply(fmap, tid)  # 지도 안 이름표·버튼·저작권 표시를 테마 색·글꼴로
    if s["s_use_point"]:  # 반경 원은 눌러도 반응하지 않게 (안쪽 빈 곳 클릭이 기준점 옮기기로 가도록)
        folium.Circle(center, radius=s["s_radius"] * 1000, color=c["point"], weight=1.5, dash_array="6 4",
                      fill=True, fill_color=c["point"], fill_opacity=0.06, interactive=False).add_to(fmap)
    _library_markers(fmap, libs, [str(lib["lib_code"]) for lib in s["s_libs"]], tid, pick)
    if s["s_use_point"]:
        folium.Marker(center, icon=map_style.point_icon(tid),
                      tooltip=folium.Tooltip(html.escape(s["s_label"] or "기준점"))).add_to(fmap)
    with st.container(key="s_map_box"):  # 지도 테두리 (base.css)
        result = st_folium(fmap, key="s_map", height=380, use_container_width=True,
                           returned_objects=["last_clicked", "last_object_clicked", "last_object_clicked_count"])
        _gps_button()
    code, s["s_obj_count"] = object_click_to_library(result, libs, s.get("s_obj_count"))
    if code:
        s["s_near_pick"] = code
        st.rerun()
    point = click_to_point(result, s.get("s_last_click"))
    if point:  # 이름 칸을 그리기 전에 값을 바꾸고, 지도 표시를 새 위치로 다시 그림
        set_point(s, point, "")  # 새로 고른 곳이므로 예전 이름(예: 구로디지털단지역)은 지움
        s["s_last_click"] = point
        st.rerun()

    # 기준점은 지도 클릭·현재 위치로만 정하고 한 번 정하면 늘 쓴다 (s_use_point·s_lat·s_lon은 상태 값)
    name_col, radius_col = st.columns([1, 1])
    s["s_label_w"], s["s_radius_w"] = s["s_label"], s["s_radius"]
    name_col.text_input("기준점 이름", key="s_label_w", placeholder="예: 집, 회사", disabled=not s["s_use_point"],
                        on_change=_sync, args=("s_label_w", "s_label"))
    low, high = profile_store.NEARBY_RADIUS_KM
    radius_col.slider("반경 (km)", min_value=low, max_value=high, step=1, key="s_radius_w",
                      on_change=_sync, args=("s_radius_w", "s_radius"))
    if not no_list:  # 목록이 없을 때는 위 안내만 ('반경 안에 없음'은 헷갈림)
        _near_list(libs, registered, pick)


def _near_list(libs: list[dict], registered: set[str], pick: str | None) -> None:
    """반경 안 도서관을 가까운 순으로 (고른 도서관은 맨 위에 강조). 줄마다 '등록' 또는 '등록됨'."""
    if not libs:
        st.info("반경 안에 위치가 알려진 도서관이 없습니다. 반경을 늘리거나 지도에서 다른 곳을 고르세요.")
        return
    ordered = sorted(libs, key=lambda x: (x["lib_code"] != pick, x["distance_km"]))
    lib_rows(ordered, registered, "s_near", lambda lib: f"{lib['distance_km']}km", pick)


def _open_profile(title: str, page: str, marker: str, back: bool = False) -> bool:
    """페이지 머리: 제목, 알림. 편집할 프로필이 있으면 True. 사용자는 세션 사용자(theme.session_user).
    처음이면 DB에서 불러오고, 다른 페이지에서 왔거나(page) 이 페이지 위젯 값이 지워졌으면(marker)
    마지막으로 불러온·저장한 값으로 채운다 (저장하지 않은 변경은 버림)."""
    s = st.session_state
    if back:  # 선호 설정·환경설정: 도서 정보처럼 제목 앞에 '뒤로'(화살표 그림, base.css .st-key-bk_head) → 마지막 탭 화면
        with st.container(horizontal=True, vertical_alignment="center", key="bk_head"):
            if st.button("뒤로", key="bk_back_btn", help="이전 화면으로 돌아가기"):
                st.switch_page(theme.back_page())
            st.title(title)
    else:
        st.title(title)
    user_id = theme.session_user()
    filled = False
    if (s.get("s_base") or {}).get("user_id") != user_id:
        filled = _load(user_id)
    elif s.get("s_page") != page or marker not in s:
        fill_state(s["s_base"])
        filled = True
    s["s_page"] = page
    if filled:  # 화면 테마도 불러온·저장한 책으로 (다르면 새 CSS로 다시 실행, 끝난 이벤트 테마면 이전 책)
        theme.use_profile(s["s_base"])
    _show("s_notice")
    return "s_base" in s


def _save(part: str) -> None:
    """저장 버튼 콜백. 화면을 다시 그리기 전에 저장해서, 같은 실행에서 버튼 글자를 '완료'로 바꿀 수 있게 한다."""
    s = st.session_state
    profile, errors = build_profile(s, part)
    if not errors:
        try:
            profile_store.save_profile(profile)
        except profile_store.ProfileError as e:
            errors.append(f"프로필 형식 오류: {e}")
        except Exception as e:
            errors.append(f"저장 실패: {e}")
    if errors:
        s["s_save_errors"] = errors
        s["s_saved"] = None
    else:  # 성공하면 문구 없이 버튼 글자만 '완료'로
        s["s_base"] = profile
        s["s_saved"] = part


def is_saved(s, part: str) -> bool:
    """이 페이지에서 저장한 뒤 화면 값이 바뀌지 않았으면 True ('완료'). 하나라도 바꾸면 False ('저장')."""
    if s.get("s_saved") != part:
        return False
    profile, errors = build_profile(s, part)
    return not errors and profile == s["s_base"]


def _save_button(part: str) -> None:
    s = st.session_state
    # 구분선 없이 바로 아래에 (구분선은 위아래 여백이 커서 마지막 항목과 너무 떨어짐)
    done = is_saved(s, part)
    # 모양은 같은 주 버튼. 저장 전: 강조색 '저장' / 저장 후: 옅은 잉크색 '완료' (색은 base.css의 .st-key-s_done)
    # '완료'를 눌러도 같은 값을 다시 저장할 뿐
    with st.container(key="s_done" if done else "s_pending"):
        st.button("완료" if done else "저장", type="primary", key="s_save", on_click=_save, args=(part,),
                  help="저장한 값 그대로입니다." if done else "바꾼 내용은 '저장'을 눌러야 반영됩니다.")
    for error in s.pop("s_save_errors", []):
        st.error(error)


def render() -> None:
    """선호 설정 페이지."""
    if not _open_profile("선호 설정", PREFS, "s_kdc", back=True):
        return

    # 두 부분 모두 '고르기 + 키워드' 모양. 숫자를 직접 적는 칸은 없음 (12/17 세부 주제 입력 칸을 뺌)
    st.header("관심 주제")
    st.multiselect("대주제", options=list(KDC_NAMES), key="s_kdc", format_func=lambda c: KDC_NAMES[c])
    st.text_input("관심 키워드 (쉼표로 구분)", key="s_keywords", placeholder="예: 인공지능, 통계")

    st.header("제외 조건")
    st.multiselect("제외할 주제", options=ex_topic_options(st.session_state["s_base"].get("exclude")),
                   key="s_ex_kdc", format_func=ex_topic_name, placeholder="알리지 않을 주제를 고르세요")
    st.text_input("제외 키워드 (쉼표로 구분)", key="s_ex_kw", placeholder="예: 수험서, 만화")
    _save_button(PREFS)


LIB_TABS = ("이름으로 검색", "근처에서 찾기")


def render_libraries() -> None:
    """주 이용 도서관 페이지: 등록된 목록, 찾기 탭(이름으로 검색 / 근처에서 찾기), 저장.
    탭은 고른 것만 그린다(on_change="rerun"이면 .open으로 알 수 있음). 지도는 숨은 탭에서 그리면 크기가 깨짐."""
    if not _open_profile("나의 도서관", LIBS, "s_lib_tab"):
        return
    _libraries_section()
    # 처음 들어오면 '이름으로 검색'부터 (12/22 사용자 요청, v7 시안은 '근처에서 찾기'였음)
    st.session_state.setdefault("s_lib_tab", LIB_TABS[0])
    name_tab, near_tab = st.tabs(LIB_TABS, key="s_lib_tab", on_change="rerun")
    if name_tab.open:
        with name_tab:
            _name_search()
    if near_tab.open:
        with near_tab:
            _near_section()
    _save_button(LIBS)


def render_env() -> None:
    """환경설정 페이지: 내 책 고르기와 알림."""
    if not _open_profile("환경설정", ENV, "s_alert", back=True):
        return
    _theme_section()

    st.header("알림")
    # 강도: 세 칸 카드(이름 + 늘 보이는 설명), 알아서 해 줄 일: 한 줄씩 카드(체크 + 이름 + 설명) (base.css)
    st.markdown("**알림 강도**")
    st.radio("알림 강도", options=list(ALERT_NAMES), key="s_alert", format_func=ALERT_NAMES.get,
             captions=[ALERT_HELP[a] for a in ALERT_NAMES], horizontal=True, label_visibility="collapsed",
             width="stretch")
    st.markdown("**알아서 해 줄 일**")
    with st.container(key="s_appr_row"):
        for action in SHOWN_ACTIONS:
            label = ACTIONS[action]
            with st.container(key=f"s_appr_item_{action}"):
                st.checkbox(label, key=f"s_appr_{action}")
                st.caption(ACTION_HELP[action])

    _save_button(ENV)
