"""데모 영상의 장면별 내레이션을 Gemini TTS로 만든다: docs/video_scenario.md → <장면>.wav + 자막 .srt.

- 읽는 문장은 시나리오의 각 장면(### 1-1 …) 아래 '> ' 인용 줄이다. 손으로 옮겨 적지 않는다.
- 목소리·말투는 .env의 VIDEO_TTS_*. 말투 지시는 대본에 섞지 않고 별도 필드로 보낸다 (섞으면 지시까지 읽힌다).
- 앞 8ms·끝 60ms를 페이드해 잡음 없이 끝낸다. 장면 길이보다 길면 '넘침'으로 표시하고 종료 코드 1.
- 자막 시각은 문장 글자 수로 나눈 어림값이라 편집할 때 맞춘다.

실행: uv run python scripts/make_narration.py [--only 1-1 3-2] [--out 폴더] [--list]
      (GEMINI_API_KEY 필요, 장면마다 유료 호출 1번. --list는 호출 없이 문장만 출력)
"""

import argparse
import array
import base64
import io
import os
import re
import sys
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
load_dotenv(ROOT / ".env")


def scenes() -> list[dict]:
    out: list[dict] = []
    for line in (ROOT / "docs" / "video_scenario.md").read_text(encoding="utf-8").splitlines():
        if m := re.match(r"### (\d-\d) (.+?) \((\d+)초\)", line):
            out.append({"id": m[1], "title": m[2], "limit": int(m[3]), "lines": []})
        elif line.startswith("#"):
            out.append({"id": None, "lines": []})  # 장면이 아닌 절
        elif out and (m := re.match(r"\s+> (.+)", line)):
            out[-1]["lines"].append(m[1].strip())
    return [s for s in out if s["id"]]


def synthesize(text: str) -> tuple[bytes, int]:
    """(16bit mono PCM, 샘플레이트)"""
    model = os.environ.get("VIDEO_TTS_MODEL") or "gemini-3.8-flash-tts"
    part: dict = {"text": text}
    if style := os.environ.get("VIDEO_TTS_STYLE"):
        part["speechMetadata"] = {"style": style}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {"contents": [{"role": "user", "parts": [part]}], "generationConfig": {
            "responseModalities": ["AUDIO"], "speechConfig": {"voiceConfig": {
                "prebuiltVoiceConfig": {"voiceName": os.environ.get("VIDEO_TTS_VOICE") or "Charon"}}}}}
    for wait in (20, 35, None):  # 분당 한도(429)면 잠깐 기다렸다 다시
        r = requests.post(url, headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]}, timeout=50, json=body)
        if r.status_code != 429 or wait is None:
            break
        time.sleep(wait)
    if not r.ok:
        raise RuntimeError(f"TTS {r.status_code}: {r.text[:200]}")
    data = base64.b64decode(r.json()["candidates"][0]["content"]["parts"][0]["inlineData"]["data"])
    if data[:4] != b"RIFF":
        return data, 24000
    with wave.open(io.BytesIO(data)) as w:  # 뒤에 붙은 서명 청크를 빼고 소리만
        if (w.getnchannels(), w.getsampwidth()) != (1, 2):
            raise RuntimeError("16bit mono가 아닌 응답")
        return w.readframes(w.getnframes()), w.getframerate()


def fade(pcm: bytes, rate: int) -> array.array:
    a = array.array("h", pcm)
    head, tail = int(rate * 0.008), int(rate * 0.06)
    for i in range(min(head, len(a))):
        a[i] = int(a[i] * i / head)
    for i in range(min(tail, len(a))):
        a[-1 - i] = int(a[-1 - i] * i / tail)
    return a


def srt(lines: list[str], seconds: float) -> str:
    def stamp(t: float) -> str:
        ms = round(t * 1000)
        return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"

    total, t, out = sum(map(len, lines)), 0.0, []
    for i, line in enumerate(lines, 1):
        end = t + seconds * len(line) / total
        out.append(f"{i}\n{stamp(t)} --> {stamp(end)}\n{line}\n")
        t = end
    return "\n".join(out)


def make(scene: dict, out: Path) -> tuple[dict, float]:
    pcm, rate = synthesize(" ".join(scene["lines"]))
    samples = fade(pcm, rate)
    seconds = len(samples) / rate
    with wave.open(str(out / f"{scene['id']}.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples.tobytes())
    (out / f"{scene['id']}.srt").write_text(srt(scene["lines"], seconds), encoding="utf-8")
    return scene, seconds


def main() -> int:
    ap = argparse.ArgumentParser(description="데모 영상 내레이션 만들기")
    ap.add_argument("--only", nargs="*", help="장면 번호 (예: 1-1 3-2)")
    ap.add_argument("--out", type=Path, default=ROOT / "logs" / "video" / "narration")
    ap.add_argument("--list", action="store_true", help="문장만 출력")
    args = ap.parse_args()
    todo = [s for s in scenes() if not args.only or s["id"] in args.only]
    if empty := [s["id"] for s in todo if not s["lines"]]:
        print("내레이션 문장이 없는 장면:", ", ".join(empty), file=sys.stderr)
        return 1
    if args.list:
        for s in todo:
            print(f"{s['id']} ({s['limit']}초) {' '.join(s['lines'])}")
        return 0
    if not os.environ.get("GEMINI_API_KEY"):
        print("GEMINI_API_KEY가 없습니다 (.env)", file=sys.stderr)
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    over = 0
    with ThreadPoolExecutor(3) as pool:
        for s, sec in pool.map(lambda s: make(s, args.out), todo):
            late = sec > s["limit"]
            over += late
            print(f"{s['id']}  {sec:5.1f}초 / 장면 {s['limit']}초{'  ← 넘침' if late else ''}  {s['title']}")
    print(f"저장: {args.out}" + (f" · 넘친 장면 {over}개" if over else ""))
    return 1 if over else 0


if __name__ == "__main__":
    sys.exit(main())
