"""근처 도서관 찾기와 프로필 변경(도서관 수 제한 없음, 기준점·반경)을 검사한다.

임시 DB 스키마에서만 쓰고 끝나면 지운다. 정보나루 HTTP 응답은 가짜로 대체한다.
실행: uv run python scripts/check_nearby.py
"""

import json
import os
import sys
import tempfile
import uuid
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

SCHEMA = f"check_{uuid.uuid4().hex[:8]}"
os.environ["NEXTBOOK_DB_SCHEMA"] = SCHEMA

import requests  # noqa: E402

TEST_CACHE = Path(tempfile.mkdtemp(prefix="nextbook_cache_"))  # 가짜 응답은 진짜 캐시(data/cache)에 쓰지 않음

from nextbook import db, library_api, library_store, nearby, profile_store as ps, tools  # noqa: E402

ISBN = "9780000000050"
CENTER = (37.4979, 127.0276)  # 기준점 (예: 강남역 부근)
# (코드, 이름, 위도, 경도, 지역, 소장, 대출 가능) — 테스트용 가짜 도서관
LIBS = [
    ("A", "가까운도서관", 37.5000, 127.0300, 11, True, True),     # 약 0.3km
    ("B", "대출중도서관", 37.5050, 127.0400, 11, True, False),    # 약 1.4km
    ("C", "미소장도서관", 37.4900, 127.0200, 11, False, False),   # 약 1.1km
    ("D", "경기도서관", 37.4700, 127.0500, 31, True, True),       # 약 3.7km, 다른 지역
    ("E", "먼도서관", 37.5800, 127.0300, 11, True, True),         # 약 9km
    ("F", "좌표없는도서관", None, None, 11, True, True),
]
calls: list[str] = []


class Resp:
    def __init__(self, body): self.body = body
    def raise_for_status(self): pass
    def json(self): return {"response": self.body}
    @property
    def text(self): return json.dumps(self.json(), ensure_ascii=False)


def fake_get(url, params, timeout):
    endpoint = url.rsplit("/", 1)[-1]
    calls.append(endpoint)
    def lib(c, n, la, lo, region=11):
        address = {11: "서울특별시 강남구", 31: "경기도 성남시"}[region]  # 지역은 주소로 정해짐
        return {"lib": {"libCode": c, "libName": n, "address": address,
                        "latitude": "" if la is None else str(la), "longitude": "" if lo is None else str(lo)}}
    if endpoint == "libSrch":
        rows = [x for x in LIBS if "region" not in params or x[4] == params["region"]]
        return Resp({"numFound": len(rows), "libs": [lib(*x[:5]) for x in rows]})
    if endpoint == "libSrchByBook":
        rows = [x for x in LIBS if x[4] == params["region"] and x[5]]
        return Resp({"numFound": len(rows), "libs": [lib(*x[:5]) for x in rows]})
    if endpoint == "bookExist":
        x = next(x for x in LIBS if x[0] == params["libCode"])
        return Resp({"result": {"hasBook": "Y" if x[5] else "N", "loanAvailable": "Y" if x[6] else "N"}})
    raise AssertionError(f"예상하지 못한 호출: {endpoint}")


def check_profile() -> None:
    profile = ps.load_profile("sample")
    profile["libraries"] = [{"lib_code": str(i), "lib_name": f"도서관{i}"} for i in range(12)]
    ps.save_profile(profile)  # 3곳 넘게 등록 가능
    for bad, expected in [
        ({**profile, "libraries": [{"lib_code": "1"}, {"lib_code": "1"}]}, "두 번"),
        ({**profile, "home_point": {"lat": 137.5, "lon": 127.0}}, "위도"),
        ({**profile, "nearby_radius_km": 11}, "1~10"),
        ({**profile, "nearby_radius_km": 0.5}, "1~10"),
    ]:
        try:
            ps.save_profile(bad)
            raise AssertionError(f"통과하면 안 됨: {expected}")
        except ps.ProfileError as e:
            assert expected in str(e), (expected, e)
    print("프로필 OK (도서관 12곳 등록, 중복·좌표·반경 검사)")


def check_nearby() -> None:
    assert abs(nearby.distance_km(37.4979, 127.0276, 37.5665, 126.9780) - 8.8) < 0.3  # 강남역~시청 약 8.8km

    with mock.patch.object(library_api, "DATA4LIBRARY_API_KEY", "TEST"), \
         mock.patch.object(requests, "get", fake_get), \
         mock.patch.object(library_api, "CACHE_DIR", TEST_CACHE), \
         mock.patch.object(library_api, "EXAMPLE_CACHE_DIR", TEST_CACHE / "_example"):
        # 쓰는 순간 자동으로 만들지 않으므로(U-4) 밤 갱신 명령처럼 먼저 만든다 (가짜 목록)
        assert library_store.sync() == len(LIBS)
        r = nearby.find_nearby_available(ISBN, *CENTER, radius_km=2)
        assert [x["lib_code"] for x in r["holding"]] == ["A", "B"], r["holding"]
        assert r["holding"][0]["loan_available"] is True and r["available_count"] == 1
        assert r["libraries_in_radius"] == 3  # A, B, C (좌표 없는 F 제외)

        r = nearby.find_nearby_available(ISBN, *CENTER, radius_km=5)
        assert [x["lib_code"] for x in r["holding"]] == ["A", "D", "B"], r["holding"]  # 대출 가능 먼저

        calls.clear()
        nearby.find_nearby_available(ISBN, *CENTER, radius_km=5)
        assert calls == [], f"같은 날 같은 검색은 DB와 캐시로만 답해야 함: {calls}"

        r = nearby.find_nearby_available(ISBN, 35.1, 129.0, radius_km=3)  # 근처에 도서관 없음
        assert r["holding"] == [] and r["libraries_in_radius"] == 0

        out = tools.find_nearby_available.invoke({"isbn13": ISBN})
        assert "기준점이 설정되지 않음" in out
        profile = ps.load_profile("sample")
        ps.save_profile({**profile, "home_point": {"lat": CENTER[0], "lon": CENTER[1], "label": "회사"},
                         "nearby_radius_km": 2})
        out = json.loads(tools.find_nearby_available.invoke({"isbn13": ISBN}))
        assert [x["lib_code"] for x in out["holding"]] == ["A", "B"]
    print("근처 도서관 찾기 OK (반경, 다른 지역 포함, 대출 가능 우선 정렬, 같은 날 재검색은 호출 0번, 도구)")


if __name__ == "__main__":
    try:
        db.migrate()
        check_profile()
        check_nearby()
        print("모두 통과")
    finally:
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
