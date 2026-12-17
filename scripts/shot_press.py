"""테마별 클릭 효과(U-9)를 실제 브라우저(Edge, Playwright)에서 눌러 보고 찍는다.

테마 4종마다 환경설정 페이지의 보조 버튼('불러오기')과 주 버튼('저장')을 마우스로 누른 채
누른 직후·누르고 있는 중·뗀 직후를 잘라 찍고(logs/shots/press_<theme>_<보조|주>_<순간>.png),
테마마다 짧은 녹화(logs/shots/press_<theme>.webm)를 남긴다. 누르는 동안 ::after의 계산된 스타일
(그림·진하기·애니메이션 이름)을 재서 효과가 실제로 붙는지, '동작 줄이기'(prefers-reduced-motion)면
효과가 없는지(display: none) 확인한다. '저장'은 버튼 밖으로 끌어서 떼므로 눌리지 않는다.
임시 DB 스키마(shot_controls와 같은 준비), 외부 호출 없음.
실행: uv run python scripts/shot_press.py [테마 id ...]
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
BUTTONS = (("보조", ".st-key-s_load button >> visible=true"), ("주", ".st-key-s_save button >> visible=true"))
AFTER_JS = """el => {
  const s = getComputedStyle(el, '::after');
  return {display: s.display, opacity: parseFloat(s.opacity), image: s.backgroundImage.slice(0, 40),
          animation: s.animationName, blend: s.mixBlendMode, active: el.matches(':active')};
}"""


def press(page, theme_id: str, label: str, sel: str, failures: list[str]) -> None:
    btn = page.locator(sel).first
    btn.scroll_into_view_if_needed()
    box = btn.bounding_box()
    clip = {"x": max(box["x"] - 24, 0), "y": max(box["y"] - 24, 0),
            "width": box["width"] + 48, "height": box["height"] + 48}
    shot = lambda moment: page.screenshot(path=str(sc.OUT / f"press_{theme_id}_{label}_{moment}.png"), clip=clip)
    cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(cx, cy)
    page.wait_for_timeout(300)
    shot("0before")
    page.mouse.down()
    page.wait_for_timeout(60)
    shot("1pressed")
    page.wait_for_timeout(450)
    held = btn.evaluate(AFTER_JS)
    shot("2held")
    page.mouse.move(cx, cy + 300)  # 버튼 밖에서 떼면 클릭이 되지 않음 (저장되지 않게)
    page.mouse.up()
    page.wait_for_timeout(120)
    shot("3released")
    page.wait_for_timeout(700)
    gone = btn.evaluate(AFTER_JS)
    print(f"[{theme_id}/{label}] 누르는 중 {held} / 뗀 뒤 opacity {gone['opacity']}")
    if not (held["opacity"] > 0.3 and "svg" in held["image"] and held["animation"] == "nb-press"):
        failures.append(f"{theme_id}/{label}: 누르는 중 효과 없음 {held}")
    if gone["opacity"] > 0.01:
        failures.append(f"{theme_id}/{label}: 뗀 뒤에도 남음 {gone}")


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
                for label, sel in BUTTONS:
                    press(page, theme_id, label, sel, failures)
                    press(page, theme_id, label, sel, failures)  # 녹화에서 두 번 보이게
                # 동작 줄이기: 효과 그림이 아예 없음
                page.emulate_media(reduced_motion="reduce")
                first = page.locator(BUTTONS[0][1]).first
                first.hover()
                page.mouse.down()
                page.wait_for_timeout(300)
                reduced = first.evaluate(AFTER_JS)
                page.mouse.move(10, 10)
                page.mouse.up()
                print(f"[{theme_id}] 동작 줄이기 {reduced}")
                if reduced["display"] != "none":
                    failures.append(f"{theme_id}: 동작 줄이기인데 효과 있음 {reduced}")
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
    print("\n".join(["", *failures]) if failures else "\n클릭 효과 모두 확인 (누르는 중 테마 그림, 뗀 뒤 사라짐, 동작 줄이기면 없음)")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
