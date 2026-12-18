"""시연·재현용 예시 캐시를 만든다: data/cache/ → data/example_cache/ (커밋함).

정보나루 키 없이도 예시 프로필(demo, 영상용 video)과 예시 시나리오를 재생할 수 있게, 그에 필요한 응답만 고른다.
- 전국 도서관 목록(libSrch, 조건 없는 페이지): 도서관 목록 DB를 만드는 데 씀
- 예시 프로필·시나리오에 나오는 ISBN이나 도서관 코드가 들어간 요청
책표지 URL(bookImageURL)은 저장·재배포가 금지되어 있어 지운다. 인증키는 원래 캐시에도 없다.
실행: uv run python scripts/export_example_cache.py   (API 호출 없음)
"""

import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.stdout.reconfigure(errors="replace")

from nextbook.config import CACHE_DIR, EVENT_DIR, EXAMPLE_CACHE_DIR, PROFILE_DIR  # noqa: E402

PROFILES = [PROFILE_DIR / "demo.json", PROFILE_DIR / "video.json"]
SCENARIOS = sorted([*EVENT_DIR.glob("demo_*.json"), *EVENT_DIR.glob("video_*.json")])


def strip_images(value):
    if isinstance(value, dict):
        return {k: strip_images(v) for k, v in value.items() if k != "bookImageURL"}
    if isinstance(value, list):
        return [strip_images(v) for v in value]
    return value


def wanted() -> tuple[set[str], set[str]]:
    """예시에 나오는 ISBN과 도서관 코드."""
    isbns, libs = set(), set()

    def walk(value):
        if isinstance(value, dict):
            for k, v in value.items():
                if k in ("isbn13", "isbn") and v:
                    isbns.add(str(v))
                elif k == "lib_code" and v:
                    libs.add(str(v))
                else:
                    walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)

    for path in [*PROFILES, *SCENARIOS]:
        walk(json.loads(path.read_text(encoding="utf-8")))
    return isbns, libs


def keep(endpoint: str, params: dict, isbns: set[str], libs: set[str]) -> bool:
    if endpoint == "libSrch" and not set(params) - {"pageNo", "pageSize"}:
        return True
    values = {str(v) for v in params.values()}
    return bool(values & isbns) or (endpoint != "bookExist" and bool(values & libs))


def main() -> None:
    isbns, libs = wanted()
    if EXAMPLE_CACHE_DIR.exists():
        shutil.rmtree(EXAMPLE_CACHE_DIR)
    counts: dict[str, int] = {}
    for path in sorted(CACHE_DIR.glob("*/*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        endpoint = record["endpoint"]
        if not keep(endpoint, record["params"], isbns, libs):
            continue
        record["response"] = strip_images(record["response"])
        out = EXAMPLE_CACHE_DIR / endpoint / path.name
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(record, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        counts[endpoint] = counts.get(endpoint, 0) + 1
    text = "\n".join(p.read_text(encoding="utf-8") for p in EXAMPLE_CACHE_DIR.glob("*/*.json"))
    assert "bookImageURL" not in text and "authKey" not in text
    print(f"ISBN {len(isbns)}개, 도서관 {len(libs)}곳 기준으로 내보냄: {counts}")


if __name__ == "__main__":
    main()
