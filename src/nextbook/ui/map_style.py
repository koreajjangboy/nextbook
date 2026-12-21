"""선호 설정 지도(folium/Leaflet)를 테마에 맞춘다.

지도는 Streamlit 화면 안의 별도 프레임이라 앱의 테마 CSS가 닿지 않는다.
그래서 테마 CSS 파일의 :root 변수(색·글꼴)를 읽어, 지도 HTML 안에 <style>을 따로 넣고
기준점·반경·도서관 점의 색도 같은 변수로 정한다.

- 이름표(마우스를 올리면 뜨는 도서관 이름·거리): 종이색 쪽지, 잉크 글자, 왼쪽에 강조색 선, 각진 모서리
- 확대·축소 버튼, 저작권 표시: 종이색 바탕, 잉크 글자
- 마우스 커서: 앱과 같은 테마 커서 그림 (프레임 안이라 앱 CSS의 커서 규칙이 닿지 않아 따로 넣음)
- 저작권 표시는 앞의 'Leaflet |'만 숨기고 '© OpenStreetMap contributors'는 남긴다
  (오픈스트리트맵 지도 조각을 쓰는 조건이 출처 표시)
- 지도 조각은 테마 분위기에 맞게 색을 살짝 바랜다 (TILE_FILTERS)
"""

import html
import re
from functools import lru_cache

import folium

from nextbook.ui import theme

# 지도 조각 색 보정: 양피지·한지 테마는 누렇게, 여권은 차분하게, 크리스마스는 조금만
TILE_FILTERS = {
    "manuscript": "sepia(0.45) saturate(0.75) brightness(0.97)",
    "seonjang": "sepia(0.35) saturate(0.6) brightness(0.98)",
    "passport": "saturate(0.65) brightness(0.98)",
    "giftwrap": "sepia(0.2) saturate(0.9)",
}
VAR_RE = re.compile(r"--nb-([a-z-]+):\s*([^;]+);")


@lru_cache(maxsize=None)
def theme_vars(theme_id: str) -> dict[str, str]:
    """테마 CSS :root 블록들의 변수 (이름에서 '--nb-'를 뺀 것 → 값, 뒤 블록이 우선)."""
    css = (theme.THEME_DIR / theme.get_theme(theme_id).css_file).read_text(encoding="utf-8")
    found: dict[str, str] = {}
    # 테마 CSS의 :root 블록을 차례로 읽어 뒤의 값이 앞을 덮는다 (v7 디자인 팔레트·커서는 파일 끝 블록에 있음)
    for block in re.findall(r":root\s*\{(.*?)\n\}", css, flags=re.S):
        found.update({name: " ".join(value.split()) for name, value in VAR_RE.findall(block)})
    return found


def colors(theme_id: str) -> dict[str, str]:
    """지도에 쓸 색: 기준점·반경(강조색), 주 이용 도서관(강조색), 그 밖의 도서관(옅은 잉크), 테두리(종이)."""
    v = theme_vars(theme_id)
    return {"point": v["accent"], "mine": v["accent"], "other": v["ink-soft"],
            "stroke": v["paper"], "ink": v["ink"]}


def css(theme_id: str) -> str:
    v = theme_vars(theme_id)
    paper, deep, ink, soft, accent = v["paper"], v["paper-deep"], v["ink"], v["ink-soft"], v["accent"]
    body = v["font-body"]
    tiles = TILE_FILTERS.get(theme_id, "none")
    rule = v.get("rule", soft)
    # 테마 커서: 앱의 base.css와 같은 규칙 (PC 마우스에서만, 모든 요소에 !important).
    # Leaflet이 확대·축소 버튼·점에는 손가락, 지도 바탕에는 손바닥(끌기) 커서를 걸어 두어 모두 덮는다
    cursor_css = ""
    if v.get("cursor"):
        cursor_css = (f"@media (hover: hover) and (pointer: fine) {{\n"
                      f"  html, body, body * {{ cursor: {v['cursor']} 2 30, auto !important; }}\n}}\n")
    return f"""
.leaflet-container {{ background: {deep}; font-family: {body}; }}
.leaflet-tile-pane {{ filter: {tiles}; }}
.leaflet-tooltip {{
  padding: 0.3rem 0.6rem;
  font-family: {body};
  font-size: 0.85rem;
  line-height: 1.35;
  color: {ink};
  background: {paper};
  border: 1px solid {soft};
  border-left: 3px solid {soft};
  border-radius: 0;
  box-shadow: 1px 2px 0 rgba(0, 0, 0, 0.3);
}}
.leaflet-tooltip.nb-mine {{ border-left-color: {accent}; }}
.leaflet-tooltip b {{ font-weight: 700; }}
.leaflet-tooltip .nb-dist {{ color: {soft}; }}
.leaflet-tooltip .nb-mine-tag {{ color: {accent}; font-weight: 700; }}
.leaflet-tooltip-top:before {{ border-top-color: {soft}; }}
.leaflet-tooltip-bottom:before {{ border-bottom-color: {soft}; }}
.leaflet-tooltip-left:before {{ border-left-color: {soft}; }}
.leaflet-tooltip-right:before {{ border-right-color: {soft}; }}
.leaflet-bar, .leaflet-bar a {{ border-radius: 0 !important; }}
.leaflet-bar {{ border: 1px solid {soft} !important; box-shadow: 1px 2px 0 rgba(0, 0, 0, 0.3) !important; }}
.leaflet-bar a {{ background: {paper}; color: {ink}; border-bottom-color: {soft}; font-family: {body}; }}
.leaflet-bar a:hover {{ background: {deep}; color: {ink}; }}
.leaflet-control-attribution {{
  background: {paper} !important;
  color: {soft};
  font-family: {body};
  font-size: 0.7rem;
  border-top: 1px solid {soft};
  border-left: 1px solid {soft};
}}
.leaflet-control-attribution a {{ color: {soft}; }}
.leaflet-control-attribution > a[href*="leafletjs"],
.leaflet-control-attribution > span[aria-hidden="true"] {{ display: none; }}
/* v7 디자인: 둥근 지도 카드, 둥근 확대·축소 단추(36px), 둥근 이름표, 작은 둥근 저작권 표시 */
.leaflet-container {{ background: {paper}; border-radius: 16px; }}
.leaflet-bar {{ border: 1px solid {rule} !important; border-radius: 12px !important; overflow: hidden;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.14) !important; }}
.leaflet-bar a {{ width: 36px !important; height: 36px !important; line-height: 36px !important; font-size: 20px !important;
  border-bottom-color: {rule}; }}
.leaflet-bar a:hover {{ color: {accent}; }}
.leaflet-tooltip {{ border: 1px solid {rule}; border-radius: 10px; padding: 0.35rem 0.7rem;
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.16); }}
.leaflet-tooltip.nb-mine {{ border-color: {accent}; }}
.leaflet-control-attribution {{ border: none !important; border-radius: 8px 0 0 0; padding: 1px 8px !important; font-size: 0.66rem; }}
{cursor_css}"""


def apply(fmap: folium.Map, theme_id: str) -> None:
    """지도 HTML 머리에 테마 스타일을 넣는다."""
    fmap.get_root().header.add_child(folium.Element(f"<style>{css(theme_id)}</style>"))


def point_icon(theme_id: str) -> folium.DivIcon:
    """기준점: 디자인 키트의 테마별 내 위치 표시(app/static/nb/<테마>/map-me.svg), 가운데가 기준점."""
    tid = theme_id if theme_id in PIN else "manuscript"
    html_ = (f'<img alt="" src="/app/static/nb/{tid}/map-me.svg" '
             f'style="display:block;width:34px;height:34px;max-width:none;filter:drop-shadow(0 2px 3px rgba(0,0,0,0.3))">')
    return folium.DivIcon(html=html_, icon_size=(34, 34), icon_anchor=(17, 17), class_name="nb-point")


# 도서관 핀 그림(디자인 키트 pin.png, app/static/nb/<테마>/map-pin.png)에서
# 번호 자리(x, y)·아래 끝점(tx, ty) 비율과 기본 표시 크기(폭, 높이). 키트의 folium_pin.py 값
PIN = {
    "manuscript": (0.492, 0.378, 0.488, 0.942, 44, 43),
    "seonjang": (0.498, 0.416, 0.495, 0.958, 42, 41),
    "passport": (0.493, 0.351, 0.493, 0.917, 46, 45),
    "giftwrap": (0.495, 0.544, 0.495, 0.902, 48, 47),
}


def pin_icon(theme_id: str, number: int | None = None, *, mine: bool = False,
             picked: bool = False) -> folium.DivIcon:
    """도서관 핀: 테마 그림 핀. 주 이용 도서관은 순위 번호를 넣어 크게, 그 밖은 번호 없이 작고 옅게,
    고른 도서관은 가장 크게. 아래 끝점이 도서관 자리."""
    tid = theme_id if theme_id in PIN else "manuscript"
    x, y, tx, ty, w, h = PIN[tid]
    scale = 1.25 if picked else 1 if mine else 0.72
    w, h = round(w * scale), round(h * scale)
    num = ""
    if mine and number:
        size = round((13 if tid == "giftwrap" else 15) * scale) - (2 if number >= 10 else 0)
        num = (f'<span style="position:absolute;left:{x:.1%};top:{y:.1%};transform:translate(-50%,-50%);'
               f'font:700 {size}px/1 \'Pretendard\',\'Noto Sans KR\',Arial,sans-serif;color:#fff9e5;'
               f'text-shadow:0 1px 2px rgba(0,0,0,0.55)">{number}</span>')
    html_ = (f'<div style="position:relative;width:{w}px;height:{h}px;opacity:{1 if mine or picked else 0.9};'
             f'filter:drop-shadow(0 2px 2px rgba(0,0,0,0.3))">'
             f'<img alt="" src="/app/static/nb/{tid}/map-pin.png" '
             f'style="display:block;width:100%;height:100%;max-width:none">{num}</div>')
    return folium.DivIcon(html=html_, icon_size=(w, h), icon_anchor=(round(tx * w), round(ty * h)),
                          class_name="nb-pin")


def tooltip(name: str, distance_km: float, mine: bool) -> folium.Tooltip:
    """도서관 이름표: 이름(굵게) · 거리, 주 이용 도서관이면 표시."""
    text = f"<b>{html.escape(name)}</b> <span class=\"nb-dist\">{distance_km}km</span>"
    if mine:
        text += '<br><span class="nb-mine-tag">주 이용 도서관</span>'
    return folium.Tooltip(text, class_name="nb-mine" if mine else "nb-other", sticky=False)
