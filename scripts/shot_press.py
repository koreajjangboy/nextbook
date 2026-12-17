"""테마별 클릭 효과(U-9)를 실제 브라우저(Edge, Playwright)에서 눌러 보고 찍는다.

테마 4종마다 환경설정 페이지의 네 곳(보조 버튼 '불러오기', 주 버튼 '저장', 제목 글자, 책 페이지 밖 빈 곳)을
마우스로 눌러, 누른 직후·누르고 있는 중·뗀 직후를 누른 자리 둘레로 잘라 찍고
(logs/shots/press_<theme>_<곳>_<0before|1pressed|2held|3released>.png), 테마마다 짧은 녹화
(logs/shots/press_<theme>.webm)를 남긴다. 확인하는 것:
- 누른 좌표에 .nb-click-mark가 하나 붙고 테마 그림·애니메이션 nb-press
- 누르는 동안 커서 끝점이 (5, 27)로 옮겨짐(내려앉음), 떼면 (2, 30)
- 손을 일찍 떼도 표시가 남아 움직임이 이어지고, 1.5초 뒤에는 지워짐
- 스크립트 칸이 자리를 차지하지 않음, '동작 줄이기'(prefers-reduced-motion)면 표시를 붙이지 않음
'저장'은 버튼 밖으로 끌어서 떼므로 눌리지 않는다. 임시 DB 스키마(shot_controls와 같은 준비), 외부 호출 없음.
실행: .venv/Scripts/python.exe scripts/shot_press.py [테마 id ...]
"""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import shot_controls as sc  # noqa: E402  (임시 스키마를 정하고 seed·set_theme을 줌)
from playwright.sync_api import sync_playwright  # noqa: E402

from nextbook import db  # noqa: E402

PORT = 8613
# (이름, 누를 요소 선택자 또는 None(좌표), 버튼 밖에서 뗄지)
TARGETS = (
    ("보조", ".st-key-s_load button >> visible=true", False),
    ("주", ".st-key-s_save button >> visible=true", True),
    ("제목", "h1 >> visible=true", False),
    ("빈곳", None, False),
)
STATE_JS = """([x, y]) => {
  const marks = [...document.querySelectorAll('.nb-click-mark')];
  const m = marks[marks.length - 1];
  const s = m && getComputedStyle(m);
  const box = document.querySelector('.nb-click-js');
  const holder = box && box.closest('[data-testid="stElementContainer"]');
  return {
    marks: marks.length,
    at: m ? [Math.round(parseFloat(m.style.left)), Math.round(parseFloat(m.style.top))] : null,
    opacity: s ? parseFloat(s.opacity) : 0,
    animation: s ? s.animationName : '',
    image: s ? s.backgroundImage.slice(0, 30) : '',
    cursor: getComputedStyle(document.elementFromPoint(x, y)).cursor.replace(/url\\([^)]*\\)/, 'url(..)'),
    holder: holder ? getComputedStyle(holder).display : 'missing',
  };
}"""


def point(page, sel: str | None) -> tuple[float, float]:
    if sel is None:  # 책 페이지 오른쪽 밖 책상 자리
        return 1060.0, 420.0
    el = page.locator(sel).first
    el.scroll_into_view_if_needed()
    box = el.bounding_box()
    return box["x"] + min(box["width"] / 2, 60), box["y"] + box["height"] / 2


def press(page, theme_id: str, name: str, sel: str | None, drag_out: bool, failures: list[str]) -> None:
    x, y = point(page, sel)
    clip = {"x": max(x - 70, 0), "y": max(y - 50, 0), "width": 140, "height": 100}
    shot = lambda moment: page.screenshot(path=str(sc.OUT / f"press_{theme_id}_{name}_{moment}.png"), clip=clip)
    page.mouse.move(x, y)
    page.wait_for_timeout(300)
    shot("0before")
    page.mouse.down()
    page.wait_for_timeout(60)
    shot("1pressed")
    page.wait_for_timeout(250)
    held = page.evaluate(STATE_JS, [x, y])
    shot("2held")
    if drag_out:  # 버튼 밖에서 떼면 클릭이 되지 않음 (저장되지 않게)
        page.mouse.move(x, y + 300)
    page.mouse.up()
    if drag_out:
        page.mouse.move(x, y)
    page.wait_for_timeout(100)
    released = page.evaluate(STATE_JS, [x, y])
    shot("3released")
    page.wait_for_timeout(1500)
    gone = page.evaluate(STATE_JS, [x, y])
    print(f"[{theme_id}/{name}] 누르는 중 {held}\n    뗀 직후 표시 {released['marks']}개 opacity {released['opacity']:.2f} "
          f"커서 {released['cursor']} / 1.5초 뒤 표시 {gone['marks']}개")
    ok = (held["marks"] == 1 and held["at"] == [round(x), round(y)] and held["animation"].startswith("nb-press")
          and "svg" in held["image"] and held["opacity"] > 0.3 and "5 27" in held["cursor"])
    if not ok:
        failures.append(f"{theme_id}/{name}: 누르는 중 {held}")
    if released["marks"] != 1 or released["opacity"] < 0.3 or "2 30" not in released["cursor"]:
        failures.append(f"{theme_id}/{name}: 뗀 직후 {released}")
    if gone["marks"] != 0:
        failures.append(f"{theme_id}/{name}: 1.5초 뒤에도 남음 {gone}")
    if held["holder"] != "none":
        failures.append(f"{theme_id}: 스크립트 칸이 보임 ({held['holder']})")


def main() -> None:
    themes = [a for a in sys.argv[1:] if a in sc.THEMES] or list(sc.THEMES)
    sc.OUT.mkdir(parents=True, exist_ok=True)
    video_dir = sc.OUT / "press_video_tmp"
    sc.seed()
    env = {**os.environ, "NEXTBOOK_DB_SCHEMA": sc.SCHEMA, "PYTHONPATH": str(ROOT / "src")}
    server = subprocess.Popen(
        [sys.executable, "-m", "streamlit", "run", str(ROOT / "app" / "streamlit_app.py"),
         "--server.headless", "true", "--server.port", str(PORT), "--browser.gatherUsageStats", "false"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    failures: list[str] = []
    try:
        time.sleep(6)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge")
            for theme_id in themes:
                sc.set_theme(theme_id)
                ctx = browser.new_context(viewport={"width": 1100, "height": 800},
                                          record_video_dir=str(video_dir), record_video_size={"width": 1100, "height": 800})
                page = ctx.new_page()
                page.goto(f"http://localhost:{PORT}/preferences")
                page.wait_for_timeout(5500)  # 표지 애니메이션이 끝날 때까지
                for name, sel, drag_out in TARGETS:
                    press(page, theme_id, name, sel, drag_out, failures)
                # 동작 줄이기: 표시를 붙이지 않음
                page.emulate_media(reduced_motion="reduce")
                page.mouse.click(1060, 420)
                page.wait_for_timeout(100)
                reduced = page.evaluate(STATE_JS, [1060, 420])
                print(f"[{theme_id}] 동작 줄이기 표시 {reduced['marks']}개")
                if reduced["marks"]:
                    failures.append(f"{theme_id}: 동작 줄이기인데 표시 붙음")
                video = page.video
                ctx.close()
                shutil.move(video.path(), sc.OUT / f"press_{theme_id}.webm")
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)
        shutil.rmtree(video_dir, ignore_errors=True)
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{sc.SCHEMA}" CASCADE')
    print("\n".join(["", *failures]) if failures else
          "\n클릭 효과 모두 확인 (어디를 눌러도 누른 자리에 테마 표시, 누르는 동안 커서 내려앉음, 뗀 뒤에도 이어지다 사라짐, "
          "동작 줄이기면 없음)")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
