"""선호 설정 지도: 기준점 반경 안의 도서관이 점으로 찍히고, 지도 모양이 테마를 따르는지 확인한다.
도서관 목록은 실제 DB를 쓴다.

실행: .venv/Scripts/python.exe scripts/check_map_markers.py
"""

import folium

from nextbook import profile_store
from nextbook.ui import map_style, settings, theme

profile = profile_store.load_profile("demo")
point = profile.get("home_point") or {"lat": settings.DEFAULT_CENTER[0], "lon": settings.DEFAULT_CENTER[1]}
radius = profile.get("nearby_radius_km") or 3
center = (point["lat"], point["lon"])
registered = [str(lib["lib_code"]) for lib in profile.get("libraries", [])]

for tid in theme.THEMES:
    c = map_style.colors(tid)
    assert all(v.startswith("#") for v in c.values()), (tid, c)
    fmap = folium.Map(location=center, zoom_start=13)
    map_style.apply(fmap, tid)
    libs = settings.nearby.libraries_within(center[0], center[1], radius)
    settings._library_markers(fmap, libs, registered, tid, pick=libs[0]["lib_code"])
    markers = [m for m in fmap._children.values() if isinstance(m, folium.Marker)]
    assert markers, "반경 안 도서관이 하나도 찍히지 않음"
    icons = [m.icon for m in markers]
    assert all(f"/app/static/nb/{tid}/map-pin.png" in i.options["html"] for i in icons), f"{tid}: 테마 핀 그림"
    by_code = {lib["lib_code"]: m for lib, m in zip(sorted(libs, key=lambda x: (x["lib_code"] == libs[0]["lib_code"],
                                                                         x["lib_code"] in registered)), markers)}
    for rank, code in enumerate(registered, 1):  # 주 이용 도서관 핀에는 우선순위 번호
        if code in by_code:
            assert f">{rank}</span>" in by_code[code].icon.options["html"], f"{tid}: {code} 핀 번호 {rank}"
    page = fmap.get_root().render()
    assert ".leaflet-tooltip {" in page and c["mine"] in page, tid
    assert 'a[href*="leafletjs"]' in page and "OpenStreetMap" in page, "Leaflet 글자만 숨기고 OSM 출처는 남김"
    cursor = map_style.theme_vars(tid)["cursor"]
    assert f"cursor: {cursor} 2 30, auto !important" in page, f"{tid}: 지도 안에도 테마 커서"
    tips = [t for m in markers for t in m._children.values() if isinstance(t, folium.Tooltip)]
    assert tips and all("<b>" in t.text and "km" in t.text for t in tips), tid
    print(f"{tid}: 도서관 {len(markers)}곳 테마 핀, 이름표·버튼·저작권 표시·커서 테마 스타일")

print(f"기준점 {center}, 반경 {radius}km")
print("OK")
