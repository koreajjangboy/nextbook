"""Step 3-1 선호 설정·주 이용 도서관·환경설정(알림) 페이지를 streamlit.testing.v1.AppTest로 검사한다.

'불러오기 → 값 변경 → 저장 → 다시 불러오기'가 맞는지, 도서관 등록(최대 3곳·우선순위·중복 거부)과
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


def new_app(page: str = "settings_page.py") -> AppTest:
    """새 세션으로 앱을 열고(첫 화면은 알림함) page로 간다."""
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception, at.exception
    assert at.title[0].value == "알림함", "첫 화면은 알림함"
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
    assert settings.bad_dtl_kdc(["00", "31", "3", "3a", "123"]) == ["3", "3a", "123"]
    libs = settings.renumber([{"lib_code": "B", "priority": 5}, {"lib_code": "A", "priority": 1}])
    assert [(x["lib_code"], x["priority"]) for x in libs] == [("B", 1), ("A", 2)]
    # 지도 클릭: 새 클릭만 반영, 같은 위치를 다시 받으면 무시, 클릭이 없으면 None
    click = {"last_clicked": {"lat": 37.4852512, "lng": 126.9014833}}
    assert settings.click_to_point(click, None) == (37.48525, 126.90148)
    assert settings.click_to_point(click, (37.48525, 126.90148)) is None
    assert settings.click_to_point({"last_clicked": None}, None) is None
    assert settings.click_to_point(None, None) is None
    print("변환 함수 OK (쉼표 목록, 세부 주제 검사, 우선순위, 지도 클릭)")


def check_load(at: AppTest) -> dict:
    demo = json.loads((PROFILE_DIR / f"{USER}.json").read_text(encoding="utf-8"))
    assert at.title[0].value == "선호 설정"
    assert lib_codes(at) == ["111009", "111314", "111525"]
    assert at.multiselect(key="s_kdc").value == ["3", "5"]
    assert at.text_input(key="s_dtl_kdc").value == "00, 31, 32"
    assert at.text_input(key="s_keywords").value == "인공지능, 데이터"
    assert at.multiselect(key="s_ex_add").value == ["5", "6"]
    assert at.text_input(key="s_ex_kw").value == "수험서"
    assert at.date_input(key="s_goal_start").value == date(2027, 1, 1)
    assert at.number_input(key="s_goal_count").value == 12
    assert at.checkbox(key="s_use_point").value
    assert not [r for r in at.radio if r.key in ("s_alert", "s_theme")], "알림·내 책 고르기는 환경설정 페이지"
    assert "주 이용 도서관" not in [h.value for h in at.header], "주 이용 도서관은 따로 된 페이지"
    assert abs(at.number_input(key="s_lat").value - 37.48525) < 1e-9
    assert at.text_input(key="s_label").value == "구로디지털단지역"
    assert at.slider(key="s_radius").value == 3
    print("처음 열면 demo 프로필 불러오기 OK (도서관 3곳, 주제, 제외, 목표, 기준점)")
    return demo


def check_libraries(at: AppTest) -> None:
    run(at.switch_page("libraries_page.py"))
    assert at.title[0].value == "주 이용 도서관"
    # 3곳이 차 있으면 등록 버튼이 꺼져 있음
    at.text_input(key="s_search_q").set_value("가상")
    run(at.button(key="s_search").click())
    assert len(at.session_state["s_search_results"]) == 2
    assert at.button(key="s_add").disabled
    # 삭제 → 2곳, 우선순위가 다시 매겨짐
    run(at.button(key="s_del_111314").click())
    assert lib_codes(at) == ["111009", "111525"]
    assert [x["priority"] for x in at.session_state["s_libs"]] == [1, 2]
    # 이미 등록된 도서관은 거부
    at.text_input(key="s_search_q").set_value("신대방 누리")  # 띄어쓰기 무시
    run(at.button(key="s_search").click())
    assert not at.button(key="s_add").disabled
    run(at.button(key="s_add").click())
    assert lib_codes(at) == ["111009", "111525"] and at.warning, "중복 등록 거부"
    # 검색 결과에서 골라 등록 → 3순위
    at.text_input(key="s_search_q").set_value("가상")
    run(at.button(key="s_search").click())
    pick = [r["lib_code"] for r in at.session_state["s_search_results"]].index("900002")
    at.selectbox(key="s_search_pick").select_index(pick)  # 가상 둘째 도서관 (AppTest는 표시 문자열로 고름)
    run(at.button(key="s_add").click())
    assert lib_codes(at) == ["111009", "111525", "900002"], lib_codes(at)
    assert at.button(key="s_add").disabled, "3곳이 되면 더 등록할 수 없음"
    # 우선순위 바꾸기: 신대방누리를 1순위로
    run(at.button(key="s_up_111525").click())
    assert lib_codes(at) == ["111525", "111009", "900002"]
    assert at.button(key="s_up_111525").disabled and at.button(key="s_down_900002").disabled
    # 검색 결과가 없을 때
    at.text_input(key="s_search_q").set_value("없는이름도서관")
    run(at.button(key="s_search").click())
    assert any("검색 결과가 없습니다" in x.value for x in at.info)
    print("도서관 검색·등록 OK (최대 3곳, 중복 거부, 삭제, 우선순위 변경)")
    run(at.button(key="s_save").click())
    assert not at.error, [e.value for e in at.error]
    saved = profile_store.load_profile(USER)
    assert [x["lib_code"] for x in saved["libraries"]] == ["111525", "111009", "900002"]
    assert saved["nearby_radius_km"] == 3, "도서관 저장은 다른 항목을 건드리지 않음"
    run(at.switch_page("settings_page.py"))
    assert lib_codes(at) == ["111525", "111009", "900002"], "다른 페이지로 가도 저장한 도서관 그대로"
    print("주 이용 도서관 저장 OK (그 페이지 항목만 저장)")


def change_values(at: AppTest) -> None:
    at.multiselect(key="s_kdc").set_value(["0", "3"])
    at.text_input(key="s_dtl_kdc").set_value("00, 31")
    at.text_input(key="s_keywords").set_value("인공지능, 머신 러닝")
    at.multiselect(key="s_ex_add").set_value(["5"])
    at.text_input(key="s_ex_dtl").set_value("81")
    at.text_input(key="s_ex_kw").set_value("")
    at.date_input(key="s_goal_end").set_value(date(2027, 6, 30))
    at.number_input(key="s_goal_count").set_value(20)
    at.text_input(key="s_goal_topic").set_value("머신 러닝 기초")
    at.number_input(key="s_lat").set_value(37.5)
    at.number_input(key="s_lon").set_value(127.0)
    at.text_input(key="s_label").set_value("회사")
    at.slider(key="s_radius").set_value(5)
    run(at)


def check_save_and_reload(at: AppTest, demo: dict) -> None:
    run(at.button(key="s_save").click())
    assert not at.error, [e.value for e in at.error]
    assert any("저장했습니다" in x.value for x in at.success)
    saved = profile_store.load_profile(USER)
    assert saved["alert_level"] == demo["alert_level"] and saved["nearby_radius_km"] == 5, "선호 설정 저장은 알림을 건드리지 않음"

    # 환경설정 페이지(알림함 아래 메뉴): 알림 강도·승인이 필요한 행동
    run(at.switch_page("preferences_page.py"))
    assert at.title[0].value == "환경설정"
    assert [h.value for h in at.header] == ["내 책 고르기", "알림"]
    assert at.radio(key="s_alert").value == "normal"
    assert at.checkbox(key="s_appr_reservation_guide").value and at.checkbox(key="s_appr_email_draft").value
    at.radio(key="s_alert").set_value("active")
    at.checkbox(key="s_appr_email_draft").uncheck()
    run(at)
    run(at.button(key="s_save").click())
    assert not at.error, [e.value for e in at.error]
    assert any("저장했습니다" in x.value for x in at.success)
    print("환경설정 페이지 OK (알림 강도·승인 행동 저장, 선호 설정에서 바꾼 값 유지)")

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
        "interests": {"kdc": ["0", "3"], "dtl_kdc": ["00", "31"], "keywords": ["인공지능", "머신 러닝"]},
        "exclude": {"add_code": ["5"], "dtl_kdc": ["81"], "keywords": []},
        "goal": {"start": "2027-01-01", "end": "2027-06-30", "target_count": 20, "topic": "머신 러닝 기초"},
        "alert_level": "active",
        "approval_required": ["reservation_guide"],
    }
    assert saved == expected, json.dumps(saved, ensure_ascii=False, indent=1)
    assert set(saved) == set(demo), "프로필 키 구성이 demo.json과 같아야 함 (jsonb라 순서는 보존되지 않음)"
    for key in ("interests", "exclude", "goal", "home_point"):
        assert set(saved[key]) == set(demo[key]), key
    assert set(saved["libraries"][2]) == set(demo["libraries"][0])
    assert saved["read_books"] == demo["read_books"] and saved["loans"] == demo["loans"], "화면 밖 항목 유지"
    print("값 변경 → 저장 OK (DB 값이 바꾼 값과 같고 구조는 demo.json과 같음)")

    # 새 세션에서 열면 DB에서 다시 불러옴
    fresh = new_app()
    assert lib_codes(fresh) == ["111525", "111009", "900002"]
    assert fresh.multiselect(key="s_kdc").value == ["0", "3"]
    assert fresh.text_input(key="s_keywords").value == "인공지능, 머신 러닝"
    assert fresh.text_input(key="s_ex_dtl").value == "81"
    assert fresh.date_input(key="s_goal_end").value == date(2027, 6, 30)
    assert fresh.number_input(key="s_goal_count").value == 20
    assert fresh.number_input(key="s_lon").value == 127.0
    assert fresh.slider(key="s_radius").value == 5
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
    fresh.slider(key="s_radius").set_value(9)
    run(fresh)
    assert fresh.slider(key="s_radius").value == 9
    run(fresh.button(key="s_load").click())
    assert fresh.slider(key="s_radius").value == 5
    run(fresh.switch_page("libraries_page.py"))
    run(fresh.button(key="s_del_900002").click())
    assert len(lib_codes(fresh)) == 2
    run(fresh.button(key="s_load").click())
    assert len(lib_codes(fresh)) == 3
    print("불러오기 버튼 OK (저장하지 않은 변경은 버리고 DB 값으로)")


def check_errors_and_point_off() -> None:
    at = new_app()
    before = profile_store.load_profile(USER)
    at.text_input(key="s_dtl_kdc").set_value("00, 3a")
    run(at.button(key="s_save").click())
    assert any("3a" in e.value for e in at.error), [e.value for e in at.error]
    assert profile_store.load_profile(USER) == before, "입력 오류면 저장하지 않음"
    at.text_input(key="s_dtl_kdc").set_value("00")
    at.date_input(key="s_goal_start").set_value(date(2027, 7, 1))  # 종료일(6/30)보다 늦음
    run(at.button(key="s_save").click())
    assert any("시작일" in e.value for e in at.error)
    assert profile_store.load_profile(USER) == before
    print("입력 오류 OK (세부 주제 형식, 목표 기간 → 저장하지 않음)")

    at.date_input(key="s_goal_start").set_value(date(2027, 1, 1))
    at.checkbox(key="s_use_point").uncheck()
    run(at)
    assert at.number_input(key="s_lat").disabled
    run(at.button(key="s_save").click())
    assert not at.error
    saved = profile_store.load_profile(USER)
    assert saved["home_point"] is None and saved["interests"]["dtl_kdc"] == ["00"]
    assert not new_app().checkbox(key="s_use_point").value
    print("기준점 끄기 OK (home_point = null로 저장, 다시 열어도 꺼져 있음)")


def check_unknown_user() -> None:
    at = new_app()
    at.sidebar.text_input(key="s_user_id").set_value("no_such_user")
    run(at.sidebar.button(key="s_load").click())
    assert any("no_such_user" in e.value for e in at.error)
    assert at.session_state["s_base"]["user_id"] == USER, "없는 사용자면 이전 프로필을 그대로 둠"
    print("없는 사용자 불러오기 OK (오류 표시, 이전 프로필 유지)")


def main() -> None:
    seed_libraries()
    with mock.patch.object(library_api, "DATA4LIBRARY_API_KEY", ""), \
         mock.patch.object(library_api, "MODE", "cache"), \
         mock.patch.object(requests, "get", no_http), \
         mock.patch.object(requests, "post", no_http):
        check_helpers()
        at = new_app()
        demo = check_load(at)
        check_libraries(at)
        change_values(at)
        check_save_and_reload(at, demo)
        check_errors_and_point_off()
        check_unknown_user()
    assert not http_calls, http_calls
    print("외부 호출 0번")
    print("모두 통과")


if __name__ == "__main__":
    try:
        main()
    finally:
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
