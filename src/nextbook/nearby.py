"""기준점 근처 도서관에서 책을 빌릴 수 있는지 찾는다.

순서 (정보나루 호출을 최소로):
1. 전체 도서관 목록(위도·경도)에서 기준점 반경 안의 도서관을 고른다      — DB에서 (월 1회 갱신)
2. 그 도서관들이 속한 광역 지역마다 '도서 소장 도서관 조회'로 소장 도서관을 받는다 — 지역 수만큼
3. 반경 안 + 소장 도서관만 '대출 가능 여부'를 조회한다                      — 소장 도서관 수만큼
대출 가능 여부는 정보나루 기준 조회일 전날 상태다.
"""

import math

from nextbook import library_api, library_store

EARTH_RADIUS_KM = 6371.0


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """두 좌표 사이의 거리 (하버사인 공식)."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def _coord(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def libraries_within(lat: float, lon: float, radius_km: float) -> list[dict]:
    """기준점 반경 안의 정보공개 도서관을 가까운 순으로 돌려준다."""
    found = []
    for lib in library_store.all_libraries():
        lib_lat, lib_lon = _coord(lib.get("latitude")), _coord(lib.get("longitude"))
        if lib_lat is None or lib_lon is None:
            continue  # 좌표가 없는 도서관은 거리를 알 수 없어 제외
        d = distance_km(lat, lon, lib_lat, lib_lon)
        if d <= radius_km:
            found.append({
                "lib_code": str(lib.get("libCode")),
                "lib_name": lib.get("libName"),
                "address": lib.get("address"),
                "latitude": lib_lat,
                "longitude": lib_lon,
                "distance_km": round(d, 2),
            })
    return sorted(found, key=lambda x: x["distance_km"])


def find_nearby_available(isbn13: str, lat: float, lon: float, radius_km: float) -> dict:
    """반경 안 도서관 중 이 책을 소장한 곳과 대출 가능 여부를 가까운 순으로 돌려준다."""
    nearby = libraries_within(lat, lon, radius_km)
    result = {
        "isbn13": isbn13,
        "center": {"lat": lat, "lon": lon},
        "radius_km": radius_km,
        "libraries_in_radius": len(nearby),
        "holding": [],
        "basis": "대출 가능 여부는 조회일 전날 상태",
    }
    if not nearby:
        return result

    regions_by_code = library_store.library_regions()
    regions = {regions_by_code[lib["lib_code"]] for lib in nearby if lib["lib_code"] in regions_by_code}
    holder_codes: set[str] = set()
    for region in sorted(regions):
        holder_codes |= {str(lib.get("libCode")) for lib in library_api.libraries_holding_book(isbn13, region)}

    for lib in nearby:
        if lib["lib_code"] not in holder_codes:
            continue
        status = library_api.book_exists(lib["lib_code"], isbn13)
        result["holding"].append({**lib, "loan_available": status["loan_available"]})

    # 대출 가능한 곳을 먼저, 같으면 가까운 순
    result["holding"].sort(key=lambda x: (x["loan_available"] is not True, x["distance_km"]))
    result["available_count"] = sum(1 for x in result["holding"] if x["loan_available"])
    return result
