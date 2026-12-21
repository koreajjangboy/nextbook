"""Step 3-1 선호 설정·주 이용 도서관·환경설정(알림) 페이지를 streamlit.testing.v1.AppTest로 검사한다.

'불러오기 → 값 변경 → 저장 → 다시 불러오기'가 맞는지, 도서관 등록(최대 20곳·우선순위·중복 거부)과
입력 오류 처리를 확인한다. 임시 DB 스키마에 가짜 도서관 목록을 넣어 쓰고 끝나면 지운다.
정보나루·OpenAI·LangSmith는 호출하지 않는다 (requests.get을 막아 두고 호출이 0번인지 확인).
실행: uv run python scripts/check_settings_page.py
"""

import json
import os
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

import requests  # noqa: E402
from psycopg.types.json import Jsonb  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

from nextbook import db, library_api, profile_store  # noqa: E402
from nextbook.config import PROFILE_DIR  # noqa: E402
from nextbook.ui import settings  # noqa: E402

APP = str(ROOT / "app" / "streamlit_app.py")
USER = "demo"  # data/profiles/demo.json이 임시 스키마에 처음 저장됨 (파일은 바꾸지 않음)
# 가짜 도서관 목록 (코드, 이름, 주소, 지역). demo의 세 도서관도 넣어 둔다
LIBS = [
    ("111009", "서울특별시교육청구로도서관", "서울특별시 구로구 공원로 15", 11),
    ("111314", "서울도서관", "서울특별시 중구 세종대로 110", 11),
    ("111525", "신대방누리도서관", "서울특별시 동작구 신대방1다길 19", 11),
    ("900001", "가상 첫째 도서관", "서울특별시 가상구 1", 11),
    ("900002", "가상 둘째 도서관", "경기도 가상시 2", 31),
]
http_calls: list[str] = []


def no_http(url, *args, **kwargs):
    http_calls.append(url)
    raise AssertionError(f"외부 호출 금지: {url}")


def seed_libraries() -> None:
    db.migrate()
    with db.connect() as conn:
        conn.execute("DELETE FROM libraries")
        for code, name, address, region in LIBS:
            conn.execute(
                "INSERT INTO libraries (lib_code, lib_name, address, region, synced_at) VALUES (%s, %s, %s, %s, now())",
                (code, name, address, region))


def seed_old_profile() -> None:
    """예전에 저장된 프로필처럼, 지금은 쓰지 않는 필드가 남은 demo 프로필을 DB에 직접 넣는다 (save_profile을 거치지 않음)."""
    demo = json.loads((PROFILE_DIR / f"{USER}.json").read_text(encoding="utf-8"))
    old = {**demo, **{key: {"start": "2027-01-01", "end": "2027-12-31", "target_count": 12, "topic": "예전 값"}
                      for key in profile_store.DROPPED_KEYS}}
    with db.connect() as conn:
        conn.execute("INSERT INTO profiles (user_id, data) VALUES (%s, %s)", (USER, Jsonb(old)))
    assert set(raw_profile(USER)) - set(demo) == set(profile_store.DROPPED_KEYS)
    loaded = profile_store.load_profile(USER)
    assert loaded == demo, "불러올 때 쓰지 않는 필드는 빠지고 나머지는 그대로"
    print(f"예전 프로필 불러오기 OK (DB에 남은 {list(profile_store.DROPPED_KEYS)}는 무시, 오류 없음)")


def raw_profile(user_id: str) -> dict:
    """load_profile을 거치지 않은 DB 저장값 그대로."""
    with db.connect() as conn:
        return conn.execute("SELECT data FROM profiles WHERE user_id = %s", (user_id,)).fetchone()["data"]


def new_app(page: str = "settings_page.py") -> AppTest:
    """새 세션으로 앱을 열고(첫 화면은 알림함) page로 간다."""
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception, at.exception
    assert any(t.key == "nb_home_q" for t in at.text_input), "첫 화면은 알림함"
    return run(at.switch_page(page))


def run(target) -> AppTest:
    """AppTest나 위젯(click·set_value 뒤)을 받아 스크립트를 다시 실행한다."""
    at = target.run()
    assert not at.exception, at.exception
    return at


def lib_codes(at: AppTest) -> list[str]:
    return [lib["lib_code"] for lib in at.session_state["s_libs"]]


def check_helpers() -> None:
    assert settings.parse_list(" 인공지능, 데이터 ,,인공지능, 머신 러닝 ") == ["인공지능", "데이터", "머신 러닝"]
    assert settings.parse_list("") == [] and settings.parse_list(None) == []
    # 제외할 주제 보기: 대주제 10개 + 예전에 두 자리로 저장한 값 (보이고 뺄 수 있게)
    assert settings.ex_topic_options({}) == list(settings.KDC_NAMES)
    assert settings.ex_topic_options({"dtl_kdc": ["8", "81", "81"]}) == [*settings.KDC_NAMES, "81"]
    assert settings.ex_topic_name("8") == "문학" and "예전" in settings.ex_topic_name("81")
    libs = settings.renumber([{"lib_code": "B", "priority": 5}, {"lib_code": "A", "priority": 1}])
    assert [(x["lib_code"], x["priority"]) for x in libs] == [("B", 1), ("A", 2)]
    # 지도 클릭: 새 클릭만 반영, 같은 위치를 다시 받으면 무시, 클릭이 없으면 None
    click = {"last_clicked": {"lat": 37.4852512, "lng": 126.9014833}}
    assert settings.click_to_point(click, None) == (37.48525, 126.90148)
    assert settings.click_to_point(click, (37.48525, 126.90148)) is None
    assert settings.click_to_point({"last_clicked": None}, None) is None
    assert settings.click_to_point(None, None) is None
    # 기준점을 새 위치로 바꾸면 예전 이름은 남지 않음 (12/17 오류: 클릭해도 '구로디지털단지역'으로 남음)
    state = {"s_lat": 37.48, "s_lon": 126.90, "s_label": "구로디지털단지역", "s_use_point": False}
    settings.set_point(state, (37.5123456, 127.0012345), "")
    assert state == {"s_lat": 37.51235, "s_lon": 127.00123, "s_label": "", "s_use_point": True}
    # 현재 위치 응답: 아직 없음 / 위치 / 권한 거부 / 그 밖의 오류
    assert settings.gps_result(None) == (None, None)
    assert settings.gps_result({"coords": {"latitude": 37.5, "longitude": 127.0}}) == ((37.5, 127.0), None)
    point, error = settings.gps_result({"error": {"code": 1, "message": "denied"}})
    assert point is None and "권한" in error
    point, error = settings.gps_result({"error": {"code": 3, "message": "timeout"}})
    assert point is None and error
    # 지도 처음 위치: 가장 최근 기준점 → 현재 위치 → 서울시청
    assert settings.map_center(state) == (37.51235, 127.00123)
    assert settings.map_center({"s_use_point": False, "s_here": (37.4, 126.9)}) == (37.4, 126.9)
    assert settings.map_center({"s_use_point": False, "s_here": None}) == settings.DEFAULT_CENTER
    assert settings.map_center({"s_use_point": False}) == settings.DEFAULT_CENTER == (37.5665, 126.9780)
    print("변환 함수 OK (쉼표 목록, 제외할 주제 보기, 우선순위, 지도 클릭, 기준점 이름, 현재 위치 응답, 지도 처음 위치)")


def check_load(at: AppTest) -> dict:
    demo = json.loads((PROFILE_DIR / f"{USER}.json").read_text(encoding="utf-8"))
    assert at.title[0].value == "선호 설정"
    assert lib_codes(at) == ["111009", "111314", "111525"]
    assert at.multiselect(key="s_kdc").value == ["3", "5"]
    assert at.text_input(key="s_keywords").value == "인공지능, 데이터"
    assert at.multiselect(key="s_ex_kdc").value == []
    assert at.multiselect(key="s_ex_kdc").options == list(settings.KDC_NAMES.values())
    assert at.text_input(key="s_ex_kw").value == "수험서"
    # 숫자를 직접 적는 칸은 없음: 관심 주제·제외 조건 모두 '고르기 + 키워드'
    assert [w.key for w in at.main.text_input] == ["s_keywords", "s_ex_kw"]
    assert [w.key for w in at.main.multiselect] == ["s_kdc", "s_ex_kdc"], "제외할 독자 대상은 뺌"
    assert at.multiselect(key="s_kdc").options[0] == "총류", "대주제는 이름으로 고름"
    assert any("제목·소개" in c.value for c in at.caption), "제외 키워드 아래 짧은 안내"
    assert not at.date_input, "날짜 입력 칸 없음"
    assert set(at.session_state["s_base"]) == set(demo), "예전에 저장된 쓰지 않는 필드는 불러올 때 빠짐"
    assert at.session_state["s_use_point"]
    assert not [c for c in at.checkbox if c.key == "s_use_point"], "'기준점 사용' 체크박스는 뺌"
    assert not [n for n in at.number_input if n.key in ("s_lat", "s_lon")], "위도·경도 칸은 뺌"
    assert not [r for r in at.radio if r.key in ("s_alert", "s_theme")], "알림·내 책 고르기는 환경설정 페이지"
    assert "주 이용 도서관" not in [h.value for h in at.header], "주 이용 도서관은 따로 된 페이지"
    assert abs(at.session_state["s_lat"] - 37.48525) < 1e-9
    assert at.session_state["s_label"] == "구로디지털단지역" and at.session_state["s_radius"] == 3
    assert "근처 도서관" not in [h.value for h in at.header], "지도는 주 이용 도서관 페이지(근처에서 찾기)로 옮김"
    print("처음 열면 demo 프로필 불러오기 OK (도서관 3곳, 주제, 제외, 기준점, 예전 필드는 빠짐)")
    return demo


def name_tab(at: AppTest) -> AppTest:
    """나의 도서관은 v7 디자인부터 '근처에서 찾기'(지도)로 열린다. 이름 검색을 볼 때는 탭을 고른다."""
    at.session_state["s_lib_tab"] = settings.LIB_TABS[0]
    return run(at)


def check_libraries(at: AppTest) -> None:
    run(at.switch_page("libraries_page.py"))
    assert at.title[0].value == "나의 도서관"
    assert at.session_state["s_lib_tab"] == settings.LIB_TABS[1], "처음에는 근처에서 찾기(지도) 탭"
    name_tab(at)
    # 최대 20곳: 3곳이 차 있어도 더 등록할 수 있음
    assert settings.MAX_LIBRARIES == 20
    at.text_input(key="s_search_q").set_value("가상")
    run(at.button(key="s_search").click())
    assert len(at.session_state["s_search_results"]) == 2
    # 검색 결과는 근처에서 찾기와 같은 목록: 줄마다 이름 · 지역 구, 오른쪽 '등록' (고르기 칸 없음)
    assert not at.selectbox, "고르기 칸 대신 목록"
    assert any("검색 결과 2곳" in c.value for c in at.caption)
    rows = [m.value for m in at.markdown if "nb-near-name" in m.value]
    assert len(rows) == 2 and "가상 둘째 도서관" in rows[0] and "· 경기 가상시" in rows[0], rows
    assert "가상 첫째 도서관" in rows[1] and "· 서울 가상구" in rows[1], rows
    assert at.button(key="s_name_add_900001").label == "등록" and not at.button(key="s_name_add_900001").disabled, \
        "20곳 전에는 등록 가능"
    # 삭제 → 2곳, 우선순위가 다시 매겨짐
    run(at.button(key="s_del_111314").click())
    assert lib_codes(at) == ["111009", "111525"]
    assert [x["priority"] for x in at.session_state["s_libs"]] == [1, 2]
    # 이미 등록된 도서관은 목록에 '등록됨'(누를 수 없음)으로
    at.text_input(key="s_search_q").set_value("신대방 누리")  # 띄어쓰기 무시
    run(at.button(key="s_search").click())
    assert len(at.session_state["s_search_results"]) == 1
    done = at.button(key="s_name_done_111525")
    assert done.label == "등록됨" and done.disabled
    assert not [b for b in at.button if b.key == "s_name_add_111525"]
    assert lib_codes(at) == ["111009", "111525"]
    # 목록에서 '등록' → 3순위, 그 줄은 '등록됨'으로
    at.text_input(key="s_search_q").set_value("가상")
    run(at.button(key="s_search").click())
    run(at.button(key="s_name_add_900002").click())  # 가상 둘째 도서관
    assert lib_codes(at) == ["111009", "111525", "900002"], lib_codes(at)
    assert at.button(key="s_name_done_900002").disabled
    assert not at.button(key="s_name_add_900001").disabled, "3곳이어도 20곳 전이면 등록 가능"
    assert settings.place_text({"region": None, "address": None}) == "주소 없음"
    # 우선순위 바꾸기: 신대방누리를 1순위로
    run(at.button(key="s_up_111525").click())
    assert lib_codes(at) == ["111525", "111009", "900002"]
    assert at.button(key="s_up_111525").disabled and at.button(key="s_down_900002").disabled
    # 검색 결과가 없을 때
    at.text_input(key="s_search_q").set_value("없는이름도서관")
    run(at.button(key="s_search").click())
    assert any("검색 결과가 없습니다" in x.value for x in at.info)
    # 검색 버튼 없이 엔터만 쳐도 검색 (검색어 입력 → 다시 실행)
    run(at.text_input(key="s_search_q").set_value("구로"))
    assert [r["lib_code"] for r in at.session_state["s_search_results"]] == ["111009"], "엔터로 검색"
    print("도서관 검색·등록 OK (근처 찾기와 같은 목록, 최대 20곳, 등록된 도서관은 '등록됨', 삭제, 우선순위 변경)")
    run(at.button(key="s_save").click())
    assert not at.error, [e.value for e in at.error]
    assert at.button(key="s_save").label == "완료"
    run(at.button(key="s_down_111525").click())
    assert at.button(key="s_save").label == "저장", "순서를 바꾸면 다시 저장"
    run(at.button(key="s_up_111525").click())
    assert at.button(key="s_save").label == "완료"
    saved = profile_store.load_profile(USER)
    assert [x["lib_code"] for x in saved["libraries"]] == ["111525", "111009", "900002"]
    assert saved["nearby_radius_km"] == 3, "도서관 저장은 다른 항목을 건드리지 않음"
    run(at.switch_page("settings_page.py"))
    assert lib_codes(at) == ["111525", "111009", "900002"], "다른 페이지로 가도 저장한 도서관 그대로"
    assert at.button(key="s_save").label == "저장", "다른 페이지 버튼은 '저장'"
    print("주 이용 도서관 저장 OK (그 페이지 항목만 저장)")


def change_values(at: AppTest) -> None:
    at.multiselect(key="s_kdc").set_value(["0", "3"])
    at.text_input(key="s_keywords").set_value("인공지능, 머신 러닝")
    at.multiselect(key="s_ex_kdc").set_value(["8"])
    at.text_input(key="s_ex_kw").set_value("")
    assert not [w for w in at.text_input if w.key in ("s_label", "s_label_w")], "기준점은 주 이용 도서관 페이지로 옮김"
    run(at)


def check_near_tab(at: AppTest) -> None:
    """주 이용 도서관 > 근처에서 찾기: 기준점·반경 저장, 가까운 순 목록에서 등록, 지도 점 클릭으로 고르기."""
    name_tab(run(at.switch_page("libraries_page.py")))
    # 순위 목록: 이름만(주소 없음), 홈페이지가 있으면 이름이 링크
    rows = [m.value for m in at.markdown if "nb-lib-name" in m.value]
    assert len(rows) == len(at.session_state["s_libs"]) and rows[0].startswith('<span class="nb-lib-rank">1순위</span>')
    addresses = [x.get("address") for x in at.session_state["s_libs"] if x.get("address")]
    assert not any(a in r for a in addresses for r in rows), "순위 목록에서 주소는 뺌"
    with mock.patch.object(settings.library_store, "library_homepages", lambda codes: {c: "http://lib.example" for c in codes}):
        settings._homepages_cached.clear()
        run(at)
        assert all('href="http://lib.example"' in m.value for m in at.markdown if "nb-lib-name" in m.value)
    settings._homepages_cached.clear()
    assert [t.label for t in at.tabs] == list(settings.LIB_TABS)
    assert at.text_input(key="s_search_q"), "이름으로 검색 탭을 고르면 검색 칸"
    at.session_state["s_lib_tab"] = settings.LIB_TABS[1]
    run(at)
    assert not [w for w in at.text_input if w.key == "s_search_q"], "고른 탭만 그림"
    at.session_state["s_lat"], at.session_state["s_lon"] = 37.5, 127.0  # 지도 클릭과 같음 (set_point)
    run(at)
    at.text_input(key="s_label_w").set_value("회사")
    at.slider(key="s_radius_w").set_value(5)
    run(at)
    assert at.session_state["s_label"] == "회사" and at.session_state["s_radius"] == 5
    run(at.button(key="s_save").click())
    assert not at.error, [e.value for e in at.error]
    assert at.button(key="s_save").label == "완료"
    at.slider(key="s_radius_w").set_value(6)
    run(at)
    assert at.button(key="s_save").label == "저장"
    at.slider(key="s_radius_w").set_value(5)
    run(at)
    assert at.button(key="s_save").label == "완료"
    saved = profile_store.load_profile(USER)
    assert saved["home_point"] == {"lat": 37.5, "lon": 127.0, "label": "회사"} and saved["nearby_radius_km"] == 5
    # 지도 점 클릭 → 가장 가까운 도서관, 같은 클릭 횟수면 무시, 멀면 무시
    libs = [{"lib_code": "A", "latitude": 37.5, "longitude": 127.0}, {"lib_code": "B", "latitude": 37.51, "longitude": 127.0}]
    click = {"last_object_clicked": {"lat": 37.5001, "lng": 127.0001}, "last_object_clicked_count": 2}
    assert settings.object_click_to_library(click, libs, 1) == ("A", 2)
    assert settings.object_click_to_library(click, libs, 2) == (None, 2)
    far = {"last_object_clicked": {"lat": 37.6, "lng": 127.0}, "last_object_clicked_count": 3}
    assert settings.object_click_to_library(far, libs, 2) == (None, 3)
    assert settings.object_click_to_library(None, libs, 2) == (None, 2)
    print("근처에서 찾기 OK (탭 전환, 기준점·반경 저장, 저장 → '완료', 지도 점 클릭으로 고르기)")


def check_save_and_reload(at: AppTest, demo: dict) -> None:
    run(at.button(key="s_save").click())
    assert not at.error, [e.value for e in at.error]
    assert not at.success, "저장 성공 문구는 보이지 않음"
    assert at.button(key="s_save").label == "완료", "선호 설정도 저장하면 완료"
    at.text_input(key="s_ex_kw").set_value("수험서")
    run(at)
    assert at.button(key="s_save").label == "저장"
    at.text_input(key="s_ex_kw").set_value("")
    run(at)
    assert at.button(key="s_save").label == "완료"
    check_near_tab(at)
    saved = profile_store.load_profile(USER)
    assert saved["alert_level"] == demo["alert_level"] and saved["nearby_radius_km"] == 5, "선호 설정 저장은 알림을 건드리지 않음"

    # 환경설정 페이지(알림함 아래 메뉴): 알림 강도·승인이 필요한 행동
    run(at.switch_page("preferences_page.py"))
    assert at.title[0].value == "환경설정"
    assert [h.value for h in at.header] == ["내 책 고르기", "알림"]
    assert at.radio(key="s_alert").value == "normal"
    # 알림 강도: 제목은 '승인이 필요한 행동'과 같은 굵은 글씨, 강도는 한 줄에 짧은 이름, 설명은 caption(마우스를 올리면 보임)
    alert = at.radio(key="s_alert")
    assert alert.options == ["조용", "보통", "적극"] and alert.proto.horizontal
    assert list(alert.proto.captions) == [settings.ALERT_HELP[a] for a in settings.ALERT_NAMES]
    assert {"**알림 강도**", "**승인이 필요한 행동**"} <= {m.value for m in at.markdown}
    assert at.checkbox(key="s_appr_reservation_guide").value and at.checkbox(key="s_appr_email_draft").value
    assert at.checkbox(key="s_appr_kakao_message").value
    assert [c.label for c in at.checkbox if c.key.startswith("s_appr_")] == ["예약 안내", "메일 초안", "카톡 알림"]
    at.radio(key="s_alert").set_value("active")
    at.checkbox(key="s_appr_email_draft").uncheck()
    run(at)
    assert at.button(key="s_save").label == "저장" and not at.button(key="s_save").disabled
    run(at.button(key="s_save").click())
    assert not at.error, [e.value for e in at.error]
    assert not at.success, "저장 성공 문구는 보이지 않음"
    # 저장하면 버튼 글자가 '완료'(눌러도 할 일 없음), 다시 바꾸면 '저장', 원래 값으로 돌려놓으면 다시 '완료'
    done = at.button(key="s_save")
    assert done.label == "완료" and not done.disabled and done.proto.type == "primary", "완료도 저장과 같은 모양"
    assert at.session_state["s_saved"] == settings.ENV and settings.is_saved(at.session_state, settings.ENV), \
        "완료일 때 버튼을 s_done 상자에 넣어 base.css가 색을 바꿈"
    at.checkbox(key="s_appr_email_draft").check()
    run(at)
    assert at.button(key="s_save").label == "저장" and at.button(key="s_save").proto.type == "primary", "바꾸면 다시 저장"
    at.checkbox(key="s_appr_email_draft").uncheck()
    run(at)
    assert at.button(key="s_save").label == "완료", "저장한 값과 같아지면 완료"
    print("환경설정 페이지 OK (알림 강도·승인 행동 저장, 저장 → '완료', 바꾸면 '저장')")

    saved = profile_store.load_profile(USER)
    expected = {
        **demo,
        "libraries": [
            {**demo["libraries"][2], "priority": 1},
            {**demo["libraries"][0], "priority": 2},
            {"lib_code": "900002", "lib_name": "가상 둘째 도서관", "address": "경기도 가상시 2", "priority": 3},
        ],
        "home_point": {"lat": 37.5, "lon": 127.0, "label": "회사"},
        "nearby_radius_km": 5,
        # 관심 세부 주제(interests.dtl_kdc)는 12/18 판단에서도 뺐으므로 저장하지 않음
        "interests": {"kdc": ["0", "3"], "keywords": ["인공지능", "머신 러닝"]},
        # 제외할 독자 대상도 화면에서 뺐으므로 저장된 값 그대로
        "exclude": {"add_code": demo["exclude"]["add_code"], "dtl_kdc": ["8"], "keywords": []},
        "alert_level": "active",
        "approval_required": ["reservation_guide", "kakao_message"],
    }
    assert saved == expected, json.dumps(saved, ensure_ascii=False, indent=1)
    assert set(saved) == set(demo), "프로필 키 구성이 demo.json과 같아야 함 (jsonb라 순서는 보존되지 않음)"
    assert set(raw_profile(USER)) == set(demo), "DB에 남아 있던 예전 필드는 저장할 때 빠짐"
    for key in ("interests", "exclude", "home_point"):
        assert set(saved[key]) == set(demo[key]), key
    assert set(saved["libraries"][2]) == set(demo["libraries"][0])
    assert saved["read_books"] == demo["read_books"] and saved["loans"] == demo["loans"], "화면 밖 항목 유지"
    print("값 변경 → 저장 OK (DB 값이 바꾼 값과 같고 구조는 demo.json과 같음)")

    # 새 세션에서 열면 DB에서 다시 불러옴
    fresh = new_app()
    assert lib_codes(fresh) == ["111525", "111009", "900002"]
    assert fresh.multiselect(key="s_kdc").value == ["0", "3"]
    assert fresh.text_input(key="s_keywords").value == "인공지능, 머신 러닝"
    assert fresh.multiselect(key="s_ex_kdc").value == ["8"]
    assert fresh.session_state["s_lon"] == 127.0
    assert fresh.session_state["s_radius"] == 5
    env = new_app()
    run(env.switch_page("preferences_page.py"))
    assert env.radio(key="s_alert").value == "active"
    assert not env.checkbox(key="s_appr_email_draft").value
    print("다시 불러오기 OK (새 세션에서 저장한 값이 그대로 보임, 두 페이지 모두)")

    # 환경설정에서 저장하지 않고 바꾼 값은 다른 페이지에 다녀오면 저장값으로
    env.radio(key="s_alert").set_value("quiet")
    run(env)
    run(env.switch_page("settings_page.py"))
    run(env.switch_page("preferences_page.py"))
    assert env.radio(key="s_alert").value == "active"
    print("페이지 오가기 OK (저장하지 않은 변경은 버리고 마지막 저장값으로)")

    # 저장하지 않은 변경은 '불러오기'를 누르면 저장된 값으로 돌아감
    fresh.text_input(key="s_ex_kw").set_value("만화")
    run(fresh)
    assert fresh.text_input(key="s_ex_kw").value == "만화"
    run(fresh.button(key="s_load").click())
    assert fresh.text_input(key="s_ex_kw").value == ""
    name_tab(run(fresh.switch_page("libraries_page.py")))
    run(fresh.button(key="s_del_900002").click())
    assert len(lib_codes(fresh)) == 2
    run(fresh.button(key="s_load").click())
    assert len(lib_codes(fresh)) == 3
    print("불러오기 버튼 OK (저장하지 않은 변경은 버리고 DB 값으로)")


def check_errors_and_point_off() -> None:
    # 예전에 두 자리로 저장한 제외 세부 주제: '제외할 주제'에 보이고, 빼면 저장에서도 빠짐
    before = profile_store.load_profile(USER)
    profile_store.save_profile({**before, "exclude": {**before["exclude"], "dtl_kdc": ["8", "81"]}})
    at = new_app()
    ex = at.multiselect(key="s_ex_kdc")
    assert ex.value == ["8", "81"] and ex.options[-1] == "81 (예전에 고른 세부 주제)", (ex.value, ex.options)
    run(ex.set_value(["8"]))
    run(at.button(key="s_save").click())
    assert not at.error, [e.value for e in at.error]
    assert profile_store.load_profile(USER)["exclude"]["dtl_kdc"] == ["8"]
    assert "81 (예전에 고른 세부 주제)" not in at.multiselect(key="s_ex_kdc").options
    print("예전 제외 세부 주제 OK (보기에 보이고, 빼면 저장에서도 빠짐)")

    # 기준점이 없는 프로필: 지도에 아무것도 없고 이름 칸은 잠김, 저장해도 home_point는 null
    before = profile_store.load_profile(USER)
    profile_store.save_profile({**before, "home_point": None})
    at = new_app()
    at.text_input(key="s_keywords").set_value("통계")
    run(at.button(key="s_save").click())
    name_tab(run(at.switch_page("libraries_page.py")))
    at.session_state["s_lib_tab"] = settings.LIB_TABS[1]
    run(at)
    assert not at.session_state["s_use_point"] and at.text_input(key="s_label_w").disabled
    # 현재 위치 응답이 아직 없으면(검사에서는 브라우저가 없음) 서울시청, 기준점으로 정하지는 않음
    assert "s_here" not in at.session_state and settings.map_center(at.session_state) == settings.DEFAULT_CENTER
    run(at.button(key="s_save").click())
    assert not at.error
    saved = profile_store.load_profile(USER)
    assert saved["home_point"] is None and saved["interests"]["keywords"] == ["통계"]
    assert "dtl_kdc" not in saved["interests"], "관심 세부 주제는 저장하지 않음"
    # 예전 관심 세부 주제가 DB에 남아 있어도 불러올 때 빠지고, 저장하면 DB에서도 빠짐 (12/18)
    with db.connect() as conn:
        conn.execute("UPDATE profiles SET data = jsonb_set(data, '{interests,dtl_kdc}', '[\"00\", \"56\"]') WHERE user_id = %s",
                     (USER,))
    assert "dtl_kdc" not in profile_store.load_profile(USER)["interests"]
    prefs = new_app()
    prefs.multiselect(key="s_kdc").set_value(["5"])
    run(prefs.button(key="s_save").click())
    with db.connect() as conn:
        stored = conn.execute("SELECT data FROM profiles WHERE user_id = %s", (USER,)).fetchone()["data"]
    assert stored["interests"] == {"kdc": ["5"], "keywords": ["통계"]}, stored["interests"]
    profile_store.save_profile(saved)
    print("예전 관심 세부 주제 무시 OK (불러올 때 빠지고, 저장하면 DB에서도 빠짐)")
    # 지도를 클릭하면(set_point) 그때부터 기준점을 쓰고, 이름이 없으면 '지도에서 고른 곳'으로 저장
    settings.set_point(at.session_state, (37.51, 127.02), "")
    run(at)
    assert not at.text_input(key="s_label_w").disabled
    run(at.button(key="s_save").click())
    assert profile_store.load_profile(USER)["home_point"] == {"lat": 37.51, "lon": 127.02, "label": "지도에서 고른 곳"}
    print("기준점 없는 프로필 OK (home_point = null 유지, 지도에서 고르면 그때부터 저장)")


def check_unknown_user() -> None:
    at = new_app()
    at.sidebar.text_input(key="s_user_id").set_value("no_such_user")
    run(at.sidebar.button(key="s_load").click())
    assert any("no_such_user" in e.value for e in at.error)
    assert at.session_state["s_base"]["user_id"] == USER, "없는 사용자면 이전 프로필을 그대로 둠"
    print("없는 사용자 불러오기 OK (오류 표시, 이전 프로필 유지)")


def check_gps_button() -> None:
    """'현재 위치로'를 누르면 브라우저 응답을 기다리는 안내가 뜨고 화면이 깨지지 않는다.
    (실제 위치는 브라우저에서만 오므로 응답 처리는 gps_result 검사로 확인)"""
    at = new_app()
    name_tab(run(at.switch_page("libraries_page.py")))
    at.session_state["s_lib_tab"] = settings.LIB_TABS[1]
    run(at)
    gps = at.button(key="s_gps")  # 지도 위에 올린 작은 정사각형: 글자 대신 위치 아이콘, 설명은 마우스를 올리면
    assert gps.label == ":material/my_location:" and gps.help == "현재 위치로", (gps.label, gps.help)
    gps.click().run()
    assert not at.exception, at.exception
    assert at.session_state["s_gps_wait"] and at.session_state["s_gps_n"] == 1
    assert any("현재 위치를 확인" in c.value for c in at.caption)
    print("현재 위치 버튼 OK (응답을 기다리는 안내 표시)")


def check_arrival_notice() -> None:
    """U-2: 등록할 때 신착 제공 여부를 한 번 확인. 없음(구로 libCodeErr·서울도서관 libTypeErr)이면 안내와 '신착 없음' 표시,
    있음(신대방누리)·확인 못 함(조회 실패)이면 안내 없음. 이름 검색·근처에서 찾기 둘 다. 가짜 정보나루 확인 결과를 씀."""
    answers = {"111009": (False, "libCodeErr"), "111314": (False, "libTypeErr"),
               "111525": (True, "response"), "900001": (None, "newArrivalBook 호출 실패, 캐시 없음: 연결 실패"),
               "900002": (False, "libCodeErr")}
    asked: list[str] = []

    def fake_support(code):
        asked.append(code)
        return answers[code]

    with db.connect() as conn:  # 근처에서 찾기 목록에 보이게 서울도서관만 위치를 줌
        conn.execute("DELETE FROM library_arrival_support")
        conn.execute("UPDATE libraries SET latitude = 37.5101, longitude = 127.0201 WHERE lib_code = '111314'")
    settings._libraries_within.clear()
    before = profile_store.load_profile(USER)
    # 확인 기능(또는 표)이 생기기 전에 등록해 둔 도서관 (12/17 정독도서관처럼 확인 결과가 없음)
    old = {"lib_code": "900002", "lib_name": "가상 둘째 도서관", "address": "경기도 가상시 2", "priority": 1}
    profile_store.save_profile({**before, "home_point": {"lat": 37.51, "lon": 127.02, "label": "회사"},
                                "libraries": [old]})

    def marked(at: AppTest) -> list[str]:
        rows = [m.value for m in at.markdown if "nb-lib-name" in m.value]
        return [lib_codes(at)[i] for i, r in enumerate(rows) if "nb-lib-noarrival" in r]

    def notices(at: AppTest) -> list[str]:
        return [x.value for x in at.info if settings.NO_ARRIVALS in x.value]

    with mock.patch.object(library_api, "arrival_support", fake_support):
        at = name_tab(new_app("libraries_page.py"))
        # 확인 결과가 없는 등록 도서관: 화면을 열 때 한 번 확인해 표시 (안내 문구는 등록할 때만)
        assert lib_codes(at) == ["900002"] and marked(at) == ["900002"] and not notices(at), marked(at)
        assert asked == ["900002"], asked
        run(at)
        assert asked == ["900002"], "확인한 뒤에는 다시 부르지 않음"
        run(at.button(key="s_del_900002").click())
        assert lib_codes(at) == [] and marked(at) == []
        # 이름으로 검색 → 구로 등록: 신착 없음 안내와 표시, 등록은 그대로
        run(at.text_input(key="s_search_q").set_value("구로"))
        run(at.button(key="s_name_add_111009").click())
        assert lib_codes(at) == ["111009"], "신착이 없어도 등록은 함"
        assert len(notices(at)) == 1 and "구로" in notices(at)[0], [x.value for x in at.info]
        assert marked(at) == ["111009"]
        # 신대방누리(신착 있음): 안내·표시 없음
        run(at.text_input(key="s_search_q").set_value("신대방"))
        run(at.button(key="s_name_add_111525").click())
        assert lib_codes(at) == ["111009", "111525"] and not notices(at) and marked(at) == ["111009"]
        # 조회 실패(확인 못 함): 안내·표시 없음, 저장하지 않음. 화면을 다시 그려도 이 세션에서는 다시 시도하지 않음
        run(at.text_input(key="s_search_q").set_value("가상 첫째"))
        run(at.button(key="s_name_add_900001").click())
        assert lib_codes(at)[-1] == "900001" and not notices(at) and marked(at) == ["111009"]
        # 근처에서 찾기 → 서울도서관 등록: 신착 없음 안내(순위 목록 아래라 이 탭에서도 보임)
        at.session_state["s_lib_tab"] = settings.LIB_TABS[1]
        run(at)
        run(at.button(key="s_near_add_111314").click())
        assert lib_codes(at)[-1] == "111314" and len(notices(at)) == 1, [x.value for x in at.info]
        assert marked(at) == ["111009", "111314"]
        # 안내는 한 번만 보이고, 표시는 남음
        run(at)
        assert not notices(at) and marked(at) == ["111009", "111314"]
        assert asked == ["900002", "111009", "111525", "900001", "111314"], asked
        # 지웠다 다시 등록해도 저장된 결과로 (다시 확인하지 않음). 조회 실패였던 곳은 등록할 때 다시 확인
        run(at.button(key="s_del_111009").click())
        at.session_state["s_lib_tab"] = settings.LIB_TABS[0]
        run(at)
        run(at.text_input(key="s_search_q").set_value("구로"))
        run(at.button(key="s_name_add_111009").click())
        assert len(notices(at)) == 1 and "111009" in marked(at)
        run(at.button(key="s_del_900001").click())
        run(at.text_input(key="s_search_q").set_value("가상 첫째"))
        run(at.button(key="s_name_add_900001").click())
        assert asked == ["900002", "111009", "111525", "900001", "111314", "900001"], asked
        # 새 세션: 저장된 표시는 호출 없이 보이고, 확인 못 한 곳(900001)만 한 번 다시 확인
        run(at.button(key="s_save").click())
        fresh = name_tab(new_app("libraries_page.py"))
        assert set(marked(fresh)) == {"111009", "111314"} and not notices(fresh)
        assert asked[6:] == ["900001"], asked
        run(fresh)
        assert len(asked) == 7
    profile_store.save_profile(before)
    print("신착 없는 도서관 안내 OK (구로·서울도서관은 안내와 '신착 없음', 신대방누리·확인 못 함은 없음, "
          "이름 검색·근처에서 찾기 둘 다, 같은 도서관은 다시 확인하지 않음, 예전에 등록한 도서관은 화면을 열 때 한 번 확인)")


def check_empty_list() -> None:
    """U-4: 도서관 목록이 비었으면 화면은 갱신하지 않고(호출 0번) 오류 대신 만드는 명령을 안내한다.
    주 이용 도서관(이름 검색·근처에서 찾기)과 알림함 '근처 다시 찾기'. 마지막 검사라 목록을 비워도 됨."""
    from nextbook import library_store
    from nextbook.ui import inbox
    with db.connect() as conn:
        conn.execute("DELETE FROM libraries")
    settings._libraries_within.clear()
    settings._homepages_cached.clear()
    msg = library_store.EMPTY_MESSAGE
    at = name_tab(new_app("libraries_page.py"))
    assert lib_codes(at), "등록된 도서관 순위 목록은 그대로 보임 (홈페이지 링크만 없음)"
    run(at.text_input(key="s_search_q").set_value("구로"))
    assert at.session_state["s_search_results"] is None
    assert [x.value for x in at.info if x.value == msg] == [msg], [x.value for x in at.info]
    assert not at.error, [e.value for e in at.error]
    at.session_state["s_lib_tab"] = settings.LIB_TABS[1]
    run(at)
    assert msg in [x.value for x in at.info] and not at.error, ([x.value for x in at.info], [e.value for e in at.error])
    assert not [x for x in at.info if "반경 안에" in x.value], "목록이 없을 때 '반경 안에 없음'은 보이지 않음"
    state: dict = {}
    profile = {"home_point": {"lat": 37.5, "lon": 127.0, "label": "회사"}, "nearby_radius_km": 3, "libraries": []}
    with mock.patch.object(inbox.st, "session_state", state):
        inbox._search_nearby(1, "9780000000001", profile)
    assert state["i_nearby"][1] == msg, state
    print(f"빈 도서관 목록 안내 OK (이름 검색·근처에서 찾기·알림함 근처 다시 찾기 모두 '{msg}', 오류 없음, 호출 0번)")


def main() -> None:
    seed_libraries()
    with mock.patch.object(library_api, "DATA4LIBRARY_API_KEY", ""), \
         mock.patch.object(library_api, "MODE", "cache"), \
         mock.patch.object(requests, "get", no_http), \
         mock.patch.object(requests, "post", no_http):
        check_helpers()
        seed_old_profile()
        at = new_app()
        demo = check_load(at)
        check_libraries(at)
        change_values(at)
        check_save_and_reload(at, demo)
        check_errors_and_point_off()
        check_unknown_user()
        check_gps_button()
        check_arrival_notice()
        check_empty_list()
    assert not http_calls, http_calls
    print("외부 호출 0번")
    print("모두 통과")


if __name__ == "__main__":
    try:
        main()
    finally:
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
