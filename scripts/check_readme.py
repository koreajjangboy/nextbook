"""README의 재현 절차가 실제 코드·파일과 맞는지 검사한다 (Step 4-4).

1. README 순서: 소개 → 준비물 → 설치 → Docker DB → 마이그레이션 → 도서관 목록 → 예시 재생 → 화면 실행
   → 실시간 감지기 → 실행 기록 → 폴더 구조 → 알려진 한계 → 데이터 출처
2. README의 `uv run python -m 모듈`과 `uv run python scripts/파일.py`가 있고, 붙인 옵션(--no-llm 등)을 그 코드가 받음.
   README에 적은 파일·폴더 경로가 있음 (records/처럼 실행해야 생기는 것은 따로 표시)
3. compose.yaml: pgvector/pgvector:pg18, 호스트 포트는 127.0.0.1에만 열고 5432·5433이 아님,
   볼륨은 PostgreSQL 18 이미지의 /var/lib/postgresql. .env.example의 DATABASE_URL과 사용자·비밀번호·DB·포트가 같음
4. .env.example: DATA4LIBRARY_MODE=cache, API 키 칸은 비어 있음, LANGSMITH_TRACING=false.
   신착 감지 변수 3개(NEXTBOOK_*)가 있고 값이 코드 기본값과 같으며 README에 설명이 있음
5. 예시 캐시에 인증키(authKey)가 없음
6. README의 키 없는 절차를 임시 DB 스키마에서 그대로 실행 (README와 같은 모듈을 __main__으로):
   마이그레이션 → 도서관 목록 --cache → 예시 재생 --no-llm 두 번. 출력이 README에 적은 문구와 같음
   정보나루·OpenAI·LangSmith 호출 0번 (requests 차단, 키 비움, 캐시 모드, 실행 중 캐시는 빈 임시 폴더)

Docker는 실행하지 않는다 (DB는 .env의 DATABASE_URL, 임시 스키마만 쓰고 끝나면 지움).
실행: uv run python scripts/check_readme.py
"""

import contextlib
import io
import json
import os
import re
import runpy
import sys
import tempfile
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.stdout.reconfigure(errors="replace")

SCHEMA = f"check_{uuid.uuid4().hex[:8]}"
os.environ["NEXTBOOK_DB_SCHEMA"] = SCHEMA
os.environ["LANGSMITH_TRACING"] = "false"
os.environ["DATA4LIBRARY_MODE"] = "cache"
os.environ["OPENAI_API_KEY"] = ""  # README의 키 없는 절차: OpenAI 키 없음
os.environ["LANGSMITH_API_KEY"] = ""

import requests  # noqa: E402

from nextbook import db, library_api  # noqa: E402

README = (ROOT / "README.md").read_text(encoding="utf-8")
COMPOSE = (ROOT / "compose.yaml").read_text(encoding="utf-8")
ENV_EXAMPLE = (ROOT / ".env.example").read_text(encoding="utf-8")

SECTIONS = ["준비물", "설치", "Docker DB", "마이그레이션", "도서관 목록 (--cache)", "예시 재생", "화면 실행",
            "실시간 감지기 (정보나루 인증키 필요)", "실행 기록 (records/)", "폴더 구조", "알려진 한계", "데이터 출처"]
# 실행해야 생기는 경로 (없어도 됨)
GENERATED = {"records/", "records/README.md", "logs/run_records_fake_<시각>/",
             "logs/library_sync.log", "logs/detectors_daily.log", "logs/actions/"}


def check_sections() -> None:
    assert README.startswith("# 다음책"), "첫 줄은 제목"
    heads = re.findall(r"^## (.+)$", README, flags=re.M)
    assert heads == SECTIONS, heads
    intro = README.split("\n## ", 1)[0]
    assert "키 없이" in intro and "OPENAI_API_KEY" in intro, "소개에서 키 없이 되는 것과 키가 필요한 것을 나눔"
    assert "준비 중" not in README, "옛 문구 '(준비 중)'이 남음"
    print(f"README 순서 OK ({' → '.join(['소개', *SECTIONS])})")


def _code_blocks() -> list[str]:
    return re.findall(r"```(?:bash|powershell)\n(.*?)```", README, flags=re.S)


def check_commands() -> None:
    lines = [ln.split("#", 1)[0].strip() for block in _code_blocks() for ln in block.splitlines()]
    lines = [ln for ln in lines if ln]
    # 본문 안의 `uv run ...`도 함께 본다
    lines += [m for m in re.findall(r"`(uv run [^`]+)`", README)]
    seen = 0
    for ln in lines:
        m = re.search(r"uv run python (-m (\S+)|(scripts/\S+\.py))(.*)$", ln)
        if not m:
            continue
        if m.group(2):
            path = ROOT / "src" / Path(*m.group(2).split("."))
            path = path.with_suffix(".py") if path.with_suffix(".py").exists() else path / "__main__.py"
        else:
            path = ROOT / m.group(3)
        assert path.exists(), f"README 명령의 코드가 없음: {ln}"
        source = path.read_text(encoding="utf-8")
        assert "__main__" in source, f"직접 실행할 수 없는 모듈: {ln}"
        for opt in re.findall(r"(--[a-z][a-z-]*)", m.group(4)):
            assert f'"{opt}"' in source or f"'{opt}'" in source, f"{path.name}가 {opt}를 받지 않음: {ln}"
        for arg in re.findall(r"\s((?:data|app)/\S+)", m.group(4)):
            assert (ROOT / arg).exists(), f"명령의 파일이 없음: {arg}"
        seen += 1
    for ln in lines:
        if ln.startswith("uv run streamlit run "):
            assert (ROOT / ln.split()[-1]).exists(), ln
            seen += 1
    assert "uv run nextbook" not in README or "nextbook" in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    print(f"README 명령 OK ({seen}개: 모듈·스크립트가 있고 옵션을 받음)")


def check_paths() -> None:
    paths = set(re.findall(r"`((?:app|src|sql|data|scripts|records|logs|docs)/[^`\s]*)`", README))
    paths |= set(re.findall(r"\]\(((?:data|docs|src|app)/[^)]+)\)", README))
    paths |= {"compose.yaml", ".env.example", "CONCEPT.md", "plan.md"}
    missing = [p for p in sorted(paths) if p not in GENERATED and not (ROOT / p.replace("<시각>", "")).exists()]
    assert not missing, f"README에 적었지만 없는 경로: {missing}"
    # 폴더 구조 블록의 맨 앞 경로
    block = README.split("## 폴더 구조", 1)[1].split("```", 2)[1]
    tree = [ln.split()[0] for ln in block.splitlines()[1:] if ln and not ln.startswith(" ")]
    absent = [p for p in tree if p not in GENERATED and not (ROOT / p).exists()]
    assert not absent, f"폴더 구조에 적었지만 없는 경로: {absent}"
    for name in re.findall(r"([\w*]+\.py)", block):
        hits = [p for d in ("src/nextbook", "app", "scripts") for p in (ROOT / d).glob(name)]
        assert hits, f"폴더 구조의 파일이 없음: {name}"
    print(f"README 경로 OK ({len(paths)}개, 실행해야 생기는 것: {', '.join(sorted(GENERATED))})")


def _env_value(key: str) -> str | None:
    m = re.search(rf"^{key}=(.*)$", ENV_EXAMPLE, flags=re.M)
    return m.group(1).strip() if m else None


def check_compose_and_env() -> None:
    assert re.search(r"^\s*image:\s*pgvector/pgvector:pg18\s*$", COMPOSE, flags=re.M)
    ports = re.findall(r'-\s*"([^"]+):5432"', COMPOSE)
    assert len(ports) == 1, ports
    host_ip, host_port = ports[0].rsplit(":", 1)
    assert host_ip == "127.0.0.1", "127.0.0.1에만 열어야 함"
    assert host_port not in ("5432", "5433"), host_port
    vol = re.findall(r"-\s*(\w+):(/var/lib/postgresql\S*)", COMPOSE)
    assert vol and vol[0][1] == "/var/lib/postgresql", f"PostgreSQL 18 이미지는 /var/lib/postgresql에 붙임: {vol}"
    assert re.search(rf"^\s*{vol[0][0]}:\s*$", COMPOSE, flags=re.M), "이름 있는 볼륨 선언"
    env = {k: re.search(rf"^\s*{k}:\s*(\S+)", COMPOSE, flags=re.M).group(1)
           for k in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB")}

    url = _env_value("DATABASE_URL")
    want = f"postgresql://{env['POSTGRES_USER']}:{env['POSTGRES_PASSWORD']}@127.0.0.1:{host_port}/{env['POSTGRES_DB']}"
    assert url == want, (url, want)
    assert want in README, "README에 같은 DATABASE_URL"
    assert f"127.0.0.1:{host_port}" in README and f'"127.0.0.1:{host_port}:5432"' in README

    assert _env_value("DATA4LIBRARY_MODE") == "cache"
    assert "cache" in ENV_EXAMPLE and "data/example_cache/" in ENV_EXAMPLE
    for key in ("OPENAI_API_KEY", "LANGSMITH_API_KEY", "DATA4LIBRARY_API_KEY", "GEMINI_API_KEY"):
        assert _env_value(key) == "", f".env.example의 {key}는 비어 있어야 함 (가짜 값이면 호출을 시도함)"
    assert _env_value("LANGSMITH_TRACING") == "false"
    # 코드가 읽는 변수만 적었는지
    code = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "src" / "nextbook").rglob("*.py"))
    for key in re.findall(r"^([A-Z0-9_]+)=", ENV_EXAMPLE, flags=re.M):
        # 영상 내레이션용(GEMINI_API_KEY, VIDEO_TTS_*)은 앱이 아니라 영상 만들 때만 씀
        assert key in code or key.startswith(("LANGSMITH_", "OPENAI_", "VIDEO_TTS_")) or key == "GEMINI_API_KEY", \
            f"코드가 읽지 않는 변수: {key}"
    # 코드가 읽는 신착 감지 변수는 .env.example에 있고, 예시 값이 코드 기본값과 같으며 README에 설명이 있음
    from nextbook import config
    env_keys = set(re.findall(r'os\.getenv\("(NEXTBOOK_(?!DB_SCHEMA)[A-Z_]+)"', code)) | set(
        re.findall(r'_int_env\("(NEXTBOOK_[A-Z_]+)"', code))
    assert env_keys == {"NEXTBOOK_LIVE_ARRIVALS", "NEXTBOOK_ARRIVAL_MAX_PAGES", "NEXTBOOK_DAILY_JUDGE_LIMIT"}, env_keys
    with mock.patch.dict(os.environ, {k: "" for k in env_keys}):
        defaults = {"NEXTBOOK_LIVE_ARRIVALS": "", "NEXTBOOK_ARRIVAL_MAX_PAGES": str(config.arrival_max_pages()),
                    "NEXTBOOK_DAILY_JUDGE_LIMIT": str(config.daily_judge_limit())}
        assert not config.live_arrivals_enabled()
    for key, want in defaults.items():
        assert _env_value(key) == want, f".env.example의 {key}={_env_value(key)!r}, 코드 기본값 {want!r}"
        assert key in README, f"README에 {key} 설명 없음"
    print(f"compose.yaml·.env.example OK (pg18+pgvector, 127.0.0.1:{host_port}, 볼륨 /var/lib/postgresql, "
          "캐시 모드, 키 비어 있음)")


def check_example_cache() -> None:
    files = list((ROOT / "data" / "example_cache").rglob("*.json"))
    bad = [f.name for f in files if re.search(r"authKey", f.read_text(encoding="utf-8"))]
    assert files and not bad, bad
    dates = {json.loads(f.read_text(encoding="utf-8"))["fetched_at"][:10] for f in files}
    print(f"예시 캐시 OK ({len(files)}개 파일, 인증키 없음, 받은 날짜 {sorted(dates)})")
    return dates


def _run_main(module: str, *args: str) -> str:
    out = io.StringIO()
    with mock.patch.object(sys, "argv", [module, *args]), contextlib.redirect_stdout(out), \
         contextlib.redirect_stderr(out):
        runpy.run_module(module, run_name="__main__", alter_sys=False)
    return out.getvalue()


def no_http(*a, **kw):
    raise AssertionError(f"네트워크 호출 시도: {a[:1]}")


def check_keyless_flow() -> None:
    empty_cache = Path(tempfile.mkdtemp(prefix="nextbook_cache_"))
    with mock.patch.object(library_api, "DATA4LIBRARY_API_KEY", ""), \
         mock.patch.object(library_api, "MODE", "cache"), \
         mock.patch.object(library_api, "CACHE_DIR", empty_cache), \
         mock.patch.object(requests, "get", no_http), mock.patch.object(requests, "post", no_http), \
         mock.patch.object(requests.Session, "request", no_http):
        out = _run_main("nextbook.db")
        MIGRATED = "마이그레이션 완료: " + ", ".join(p.name for p in sorted((ROOT / "sql").glob("*.sql")))
        assert MIGRATED in out, out
        assert MIGRATED in README

        out = _run_main("nextbook.library_store", "--cache")
        m = re.search(r"도서관 (\d+)곳 저장", out)
        assert m, out
        assert f"`도서관 {m.group(1)}곳 저장`" in README, f"README의 도서관 수가 실제({m.group(1)})와 다름"
        print(f"도서관 목록 --cache OK ({m.group(1)}곳, 예시 캐시만, 호출 0번)")

        out1 = _run_main("nextbook.replay", "data/events/demo_basic.json", "--no-llm")
        out2 = _run_main("nextbook.replay", "data/events/demo_basic.json", "--no-llm")
        first, second = out1.strip().splitlines()[-1], out2.strip().splitlines()[-1]
        assert first == "처리 7건, 중복 건너뜀 0건, 형식 오류 0건", out1
        assert second == "처리 0건, 중복 건너뜀 7건, 형식 오류 0건", out2
        assert f"`{first}`" in README and "처리 0건, 중복 건너뜀 7건" in README
        silent = [ln for ln in out1.splitlines() if "침묵" in ln]
        passed = [ln for ln in out1.splitlines() if ln.strip().startswith("[") and "침묵" not in ln]
        assert len(silent) == 1 and "already_read" in silent[0], out1
        assert len(passed) == 6, out1
        assert "침묵 (already_read)" in README and "나머지 6건" in README
        out3 = _run_main("nextbook.replay", "data/events/demo_basic.json", "--no-llm", "--reset")
        assert out3.strip().splitlines()[-1] == first, "--reset이면 처음부터 다시"
        print("예시 재생 --no-llm OK (7건: 사전 필터 침묵 1 + 넘김 6, 다시 실행하면 중복 7, --reset이면 다시 7)")
        assert not list(empty_cache.rglob("*.json")), "실행 중 캐시에 쓰지 않음"
    print("외부 호출 0번 (requests 차단, 키 없음, 캐시 모드)")


def main() -> None:
    check_sections()
    check_commands()
    check_paths()
    check_compose_and_env()
    check_example_cache()
    check_keyless_flow()
    print("모두 통과")


if __name__ == "__main__":
    try:
        main()
    finally:
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
