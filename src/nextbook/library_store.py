"""정보공개 도서관 목록을 DB(libraries 테이블)에 두고 월 1회 갱신한다.

도서관 목록은 거의 바뀌지 않는데, 정보나루에서 전체를 받으려면 수십 번 호출해야 한다.
그래서 한 번 받아 DB에 두고, 이름 검색·근처 도서관 찾기·지역 매핑은 DB에서 처리한다.
- 화면·도구·감지기는 있는 목록을 그대로 쓰고 갱신하지 않는다 (U-4, 12/17: 갱신 중 몇 분 멈추지 않게).
  목록이 아예 비었으면 LibraryListEmpty(안내 문구)를 낸다.
- 밤 갱신: uv run python -m nextbook.library_store --if-stale  (스케줄러로 매일 23:00 KST.
  SYNC_DAYS가 지났을 때만 갱신, 결과를 logs/library_sync.log에 한 줄)
- 직접 갱신: uv run python -m nextbook.library_store  (전국 목록 100건씩, 약 17번 호출)
- 갱신(sync)은 트랜잭션 하나라, 도중에 앱이 읽어도 커밋 전의 이전 목록이 그대로 보인다.
- 지역 코드는 주소의 시·도 이름으로 정한다. 정보나루의 지역별 조회는 빈 응답이 잦아 쓰지 않는다.
- 도서관이 신착 정보를 주는지(U-2)는 주 이용 도서관을 등록할 때 한 번 확인해 library_arrival_support 표에 남긴다
  (check_arrival_support). 목록 갱신과 상관없이 남고, 확인 못 한 경우는 남기지 않는다.
"""

import json
import sys
from datetime import datetime, timedelta, timezone

from psycopg.types.json import Jsonb

from nextbook import db, library_api
from nextbook.config import LOG_DIR

SYNC_DAYS = 30
SYNC_LOG = LOG_DIR / "library_sync.log"
KST = timezone(timedelta(hours=9))
EMPTY_MESSAGE = "도서관 목록이 없습니다. uv run python -m nextbook.library_store를 실행하세요"


class LibraryListEmpty(library_api.LibraryAPIError):
    """libraries 표가 비어 있을 때. 화면·도구는 오류 대신 이 안내(EMPTY_MESSAGE)를 보여 준다.
    LibraryAPIError를 이어받아, 이것을 따로 잡지 않는 곳(카드 등)도 '조회 실패'처럼 넘어간다."""

    def __init__(self):
        super().__init__(EMPTY_MESSAGE)


def _coord(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_api(row: dict) -> dict:
    """DB 행을 정보나루 응답과 같은 키로 돌려준다 (기존 코드가 그대로 쓰도록)."""
    return {"libCode": row["lib_code"], "libName": row["lib_name"], "address": row["address"],
            "tel": row["tel"], "homepage": row["homepage"],
            "latitude": row["latitude"], "longitude": row["longitude"], "region": row["region"]}


def last_synced() -> datetime | None:
    with db.connect() as conn:
        return conn.execute("SELECT max(synced_at) AS t FROM libraries").fetchone()["t"]


# 주소 첫 단어(시·도) → 광역 지역 코드
ADDRESS_REGIONS = {
    "서울": 11, "부산": 21, "대구": 22, "인천": 23, "광주": 24, "대전": 25, "울산": 26, "세종": 29,
    "경기": 31, "강원": 32, "충청북": 33, "충북": 33, "충청남": 34, "충남": 34,
    "전라북": 35, "전북": 35, "전라남": 36, "전남": 36, "경상북": 37, "경북": 37,
    "경상남": 38, "경남": 38, "제주": 39,
}
GWANGJU_DISTRICTS = ("동구", "서구", "남구", "북구", "광산구")


def region_from_address(address: str | None) -> int | None:
    """주소로 광역 지역 코드를 정한다. 전남광주통합특별시는 광주 5개 구와 전남 시·군으로 나눈다."""
    words = (address or "").split()
    if not words:
        return None
    if words[0].startswith("전남광주"):
        return 24 if len(words) > 1 and words[1] in GWANGJU_DISTRICTS else 36
    for prefix, region in ADDRESS_REGIONS.items():
        if words[0].startswith(prefix):
            return region
    return None


def _assign_regions(libs: dict[str, dict], previous: dict[str, int]) -> None:
    """주소로 지역을 정하고, 주소가 없으면 이전 값 → 도서관 코드 앞 두 자리가 같은 도서관들의 지역 순으로 채운다."""
    by_prefix: dict[str, dict[int, int]] = {}
    for code, lib in libs.items():
        lib["region"] = region_from_address(lib.get("address"))
        if lib["region"] is not None:
            counts = by_prefix.setdefault(code[:2], {})
            counts[lib["region"]] = counts.get(lib["region"], 0) + 1
    for code, lib in libs.items():
        if lib["region"] is None:
            guess = by_prefix.get(code[:2])
            lib["region"] = previous.get(code) or (max(guess, key=guess.get) if guess else None)


def _cached_library_list() -> list[dict]:
    """최근에 받아 둔 전국 목록 응답(페이지 크기와 상관없이)을 모아 하나의 목록으로 만든다.
    모은 수가 numFound보다 적으면 LibraryAPIError (목록 일부만으로 DB를 바꾸지 않게)."""
    libs: dict[str, dict] = {}
    total = 0
    since = datetime.now() - timedelta(days=SYNC_DAYS)
    # 실행 중 캐시는 최근 것만, 커밋된 예시 캐시는 날짜와 상관없이 쓴다
    paths = [(p, True) for p in (library_api.CACHE_DIR / "libSrch").glob("*.json")]
    paths += [(p, False) for p in (library_api.EXAMPLE_CACHE_DIR / "libSrch").glob("*.json")]
    for path, check_age in paths:
        record = json.loads(path.read_text(encoding="utf-8"))
        if set(record["params"]) - {"pageNo", "pageSize"}:
            continue  # 지역별·도서관별 조회는 제외
        if check_age and datetime.fromisoformat(record["fetched_at"]) < since:
            continue
        total = max(total, int(record["response"].get("numFound") or 0))
        for lib in library_api._items(record["response"], "libs", "lib"):
            if lib.get("libCode"):
                libs[str(lib["libCode"])] = lib
    if not libs or len(libs) < total:
        raise library_api.LibraryAPIError(f"캐시에 전국 목록이 다 있지 않음 ({len(libs)}/{total}곳)")
    return list(libs.values())


def sync(cache_only: bool = False) -> int:
    """정보나루에서 전국 도서관 목록을 받아 DB를 갱신한다. 저장한 도서관 수를 돌려준다.
    목록을 끝까지 받지 못하면 LibraryAPIError를 내고 DB는 바꾸지 않는다 (목록 일부가 사라지지 않게).
    cache_only=True이면 호출 없이 저장된 응답(data/cache의 최근 SYNC_DAYS일, data/example_cache)만으로 다시 만든다."""
    libs: dict[str, dict] = {}
    for lib in (_cached_library_list() if cache_only else library_api.library_list(force=True)):
        code = str(lib.get("libCode") or "").strip()
        if code:
            libs[code] = dict(lib)
    if not libs:
        raise library_api.LibraryAPIError("도서관 목록이 비어 있음")

    with db.connect() as conn:
        previous = {r["lib_code"]: r["region"] for r in
                    conn.execute("SELECT lib_code, region FROM libraries WHERE region IS NOT NULL")}
        _assign_regions(libs, previous)
        unknown = [lib.get("libName") for lib in libs.values() if lib["region"] is None]
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO libraries (lib_code, lib_name, address, tel, homepage,
                                          latitude, longitude, region, raw, synced_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, now())
                   ON CONFLICT (lib_code) DO UPDATE SET
                     lib_name = EXCLUDED.lib_name, address = EXCLUDED.address, tel = EXCLUDED.tel,
                     homepage = EXCLUDED.homepage, latitude = EXCLUDED.latitude,
                     longitude = EXCLUDED.longitude, region = EXCLUDED.region,
                     raw = EXCLUDED.raw, synced_at = now()""",
                [(code, lib.get("libName") or code, lib.get("address"), lib.get("tel"),
                  lib.get("homepage"), _coord(lib.get("latitude")), _coord(lib.get("longitude")),
                  lib["region"], Jsonb({k: v for k, v in lib.items() if k != "region"}))
                 for code, lib in libs.items()],
            )
        # 정보공개 목록에 더는 없는 도서관은 지운다 (목록을 끝까지 받았을 때만 여기까지 옴)
        conn.execute("DELETE FROM libraries WHERE NOT (lib_code = ANY(%s))", (list(libs),))
    if unknown:
        print(f"[도서관 목록] 지역을 정하지 못한 도서관 {len(unknown)}곳: {unknown[:5]}", file=sys.stderr)
    return len(libs)


def is_stale(synced: datetime | None) -> bool:
    """목록이 비었거나 마지막 갱신에서 SYNC_DAYS가 지났는지."""
    return synced is None or datetime.now(timezone.utc) - synced >= timedelta(days=SYNC_DAYS)


def _log(line: str) -> None:
    """logs/library_sync.log에 'YYYY-MM-DD HH:MM:SS KST  결과' 한 줄을 덧붙이고 화면에도 찍는다."""
    text = f"{datetime.now(KST):%Y-%m-%d %H:%M:%S} KST  {line}"
    SYNC_LOG.parent.mkdir(parents=True, exist_ok=True)
    with SYNC_LOG.open("a", encoding="utf-8") as f:
        f.write(text + "\n")
    print(text)


def sync_if_stale() -> bool:
    """밤 갱신(--if-stale): 비었거나 SYNC_DAYS가 지났을 때만 갱신하고 결과를 로그에 한 줄 남긴다.
    30일 안이면 정보나루를 부르지 않는다. 실패하면 이전 목록을 그대로 두고 False (종료 코드 1).
    키가 없거나 캐시 모드면 호출하지 않고 저장된 응답(예시 캐시 포함)으로 만든다 (심사자 재현)."""
    try:
        synced = last_synced()
    except Exception as e:  # DB 연결 실패 등. 스케줄러에서 조용히 실패하지 않게 로그를 남김
        _log(f"실패: 도서관 목록을 읽지 못함 ({type(e).__name__}: {e})")
        return False
    if not is_stale(synced):
        days = (datetime.now(timezone.utc) - synced).days
        _log(f"건너뜀: 마지막 갱신 {synced.astimezone(KST):%Y-%m-%d} ({days}일 전, {SYNC_DAYS}일 안)")
        return True
    offline = not library_api.DATA4LIBRARY_API_KEY or library_api.MODE == "cache"
    why = "목록 없음" if synced is None else f"마지막 갱신 {synced.astimezone(KST):%Y-%m-%d}"
    how = "저장된 응답으로" if offline else "정보나루 호출"
    try:
        count = sync(cache_only=offline)
    except Exception as e:  # LibraryAPIError, DB 오류 등. sync는 한 트랜잭션이라 이전 목록이 그대로 남음
        _log(f"실패: {why}, {how}, 이전 목록 유지 ({type(e).__name__}: {e})")
        return False
    _log(f"갱신: {why} → {count}곳 저장 ({how})")
    return True


def _require_list(conn) -> None:
    """목록이 아예 비었으면 LibraryListEmpty. 갱신하지 않는다 (밤 갱신은 sync_if_stale)."""
    if not conn.execute("SELECT EXISTS (SELECT 1 FROM libraries) AS has").fetchone()["has"]:
        raise LibraryListEmpty()


def copy_from(schema: str = "public") -> int:
    """다른 스키마(기본: 실제 데이터)의 도서관 목록을 지금 스키마로 복사한다. 복사한 수를 돌려준다.
    임시 스키마(NEXTBOOK_DB_SCHEMA)에서 실제 데이터로 확인할 때, 빈 목록('도서관 목록이 없습니다')이 되지 않게 쓴다."""
    with db.connect() as conn:
        conn.execute("DELETE FROM libraries")
        return conn.execute(f'INSERT INTO libraries SELECT * FROM "{schema}".libraries').rowcount


def all_libraries() -> list[dict]:
    """정보공개 도서관 전체 (위도·경도, 지역 코드 포함). 비었으면 LibraryListEmpty."""
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM libraries ORDER BY lib_code").fetchall()
    if not rows:
        raise LibraryListEmpty()
    return [_as_api(r) for r in rows]


def library_regions() -> dict[str, int]:
    """도서관 코드 → 광역 지역 코드. 목록이 비었으면 LibraryListEmpty."""
    with db.connect() as conn:
        _require_list(conn)
        rows = conn.execute("SELECT lib_code, region FROM libraries WHERE region IS NOT NULL").fetchall()
    return {r["lib_code"]: r["region"] for r in rows}


def library_homepages(codes: list[str]) -> dict[str, str]:
    """도서관 코드 → 홈페이지 주소. 도서 검색 화면의 도서관 링크에 쓴다.
    'www.…'처럼 앞의 http가 빠진 주소는 http://를 붙이고, 주소 모양이 아니면 뺀다."""
    if not codes:
        return {}
    with db.connect() as conn:
        _require_list(conn)
        rows = conn.execute("SELECT lib_code, homepage FROM libraries WHERE lib_code = ANY(%s)",
                            (list(codes),)).fetchall()
    out = {}
    for r in rows:
        url = (r["homepage"] or "").strip()
        if url and not url.lower().startswith(("http://", "https://")):
            url = "http://" + url
        if "." in url and " " not in url:
            out[r["lib_code"]] = url
    return out


def library_points(codes: list[str]) -> dict[str, tuple[float, float]]:
    """도서관 코드 → (위도, 경도). 도서 정보 페이지의 거리에 쓴다. 좌표가 없거나 목록에 없는 도서관은 빠진다.
    호출하지 않는다 (DB만 읽음)."""
    if not codes:
        return {}
    with db.connect() as conn:
        rows = conn.execute("SELECT lib_code, latitude, longitude FROM libraries WHERE lib_code = ANY(%s)",
                            (list(codes),)).fetchall()
    out = {}
    for r in rows:
        lat, lon = _coord(r["latitude"]), _coord(r["longitude"])
        if lat is not None and lon is not None:
            out[r["lib_code"]] = (lat, lon)
    return out


def find_libraries_by_name(name: str, limit: int = 20) -> list[dict]:
    """도서관 이름(부분 일치, 띄어쓰기 무시)으로 전체 지역에서 검색한다."""
    needle = "".join(name.split())
    if not needle:
        return []
    with db.connect() as conn:
        _require_list(conn)
        rows = conn.execute(
            """SELECT lib_code, lib_name, address, region FROM libraries
               WHERE replace(lib_name, ' ', '') ILIKE %s
               ORDER BY length(lib_name), lib_name LIMIT %s""",
            (f"%{needle}%", limit),
        ).fetchall()
    return [{"lib_code": r["lib_code"], "lib_name": r["lib_name"], "address": r["address"],
             "region": library_api.REGION_CODES.get(r["region"])} for r in rows]


def arrival_support(codes: list[str]) -> dict[str, bool]:
    """저장해 둔 신착 제공 여부 (도서관 코드 → True/False). 확인 못 한 도서관은 빠진다. 호출하지 않는다."""
    if not codes:
        return {}
    with db.connect() as conn:
        rows = conn.execute("SELECT lib_code, provides FROM library_arrival_support WHERE lib_code = ANY(%s)",
                            (list(codes),)).fetchall()
    return {r["lib_code"]: r["provides"] for r in rows}


def check_arrival_support(lib_code: str) -> bool | None:
    """이 도서관이 신착 정보를 주는지. 저장된 결과가 있으면 그것을, 없으면 한 번 확인해 저장한다.
    확인 못 하면(캐시 모드·키 없음·조회 실패) None을 돌려주고 저장하지 않는다 (다음에 다시 확인)."""
    code = str(lib_code)
    known = arrival_support([code])
    if code in known:
        return known[code]
    provides, basis = library_api.arrival_support(code)
    if provides is None:
        print(f"[신착 제공 확인] {code}: 확인 못 함 ({basis})", file=sys.stderr)
        return None
    with db.connect() as conn:
        conn.execute(
            """INSERT INTO library_arrival_support (lib_code, provides, basis) VALUES (%s, %s, %s)
               ON CONFLICT (lib_code) DO UPDATE SET provides = EXCLUDED.provides, basis = EXCLUDED.basis,
                                                    checked_at = now()""",
            (code, provides, basis))
    return provides


if __name__ == "__main__":  # uv run python -m nextbook.library_store [--cache | --if-stale]
    if "--if-stale" in sys.argv:  # 밤 갱신 (스케줄러): 30일이 지났을 때만. 무슨 일이 있어도 로그 한 줄
        try:
            db.migrate()
        except Exception as e:
            _log(f"실패: DB 준비 못 함 ({type(e).__name__}: {e})")
            sys.exit(1)
        sys.exit(0 if sync_if_stale() else 1)
    db.migrate()
    print(f"도서관 {sync(cache_only='--cache' in sys.argv)}곳 저장")
