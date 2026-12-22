"""대회 제출용 설명서(10쪽)를 만든다: docs/description/description.html → description.pdf (A4).

- 실행 기록 표와 토큰 숫자는 records/*.json(make_run_records.py)과
  records/personalization/*.json(compare_personalization.py)에서 읽어 채운다. 손으로 옮겨 적지 않는다.
- 3쪽 흐름도는 이 스크립트가 SVG로 그린다. 4쪽 화면은 docs/description/img/*.png(shot_description.py가 찍음)이고,
  그림 파일이 없으면 점선 빈칸(그림 자리)으로 둔다.
- PDF는 Microsoft Edge 헤드리스 인쇄로 만든다 (API 호출 없음).

실행:
  uv run python scripts/build_description.py            # HTML + PDF
  uv run python scripts/build_description.py --html     # HTML만
"""

import argparse
import html
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "docs" / "description"
RECORDS = ROOT / "records"
PERSONAL = RECORDS / "personalization"
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(errors="replace")

TEAM = "code-jb.dev"
TITLE = "다음책 (NextBook)"
SUBTITLE = "도서관 독서 비서 에이전트"
COMPETITION = "2026 LangChain Personal Agent Hackathon"
REPO = "https://github.com/koreajjangboy/nextbook"
APP_URL = "https://nextbook.code-jb.dev"

LABEL = {"act": "개입", "digest": "묶음", "hold": "보류", "silent": "침묵", None: "기록 없음"}
RULE = {"already_read": "이미 읽은 책", "excluded": "제외 조건", "repeat_limit": "알림 반복 한도",
        "already_returned": "이미 반납함", "rejected_before": "관심 없음으로 거절함",
        "not_in_wishlist": "찜 목록에서 뺌", "already_borrowed": "이미 대출 중", "quiet_mode": "알림 강도 조용"}


def esc(text) -> str:
    return html.escape(str(text if text is not None else ""))


def table(head: list[str], rows: list[list[str]], cls: str = "") -> str:
    th = "".join(f"<th>{h}</th>" for h in head)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f'<table class="{cls}"><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>'


def fig(what: str, height_mm: int) -> str:
    return f'<div class="fig" style="height:{height_mm}mm"><span>그림 자리 — {what}</span></div>'


def shot(name: str, what: str) -> str:
    """4쪽 화면 그림. 아직 찍지 않았으면 그림 자리."""
    if not (OUT_DIR / "img" / f"{name}.png").exists():
        return fig(what, 88)
    return f'<div class="shot"><img src="img/{name}.png" alt="{esc(what)}"></div>'


def flow_svg() -> str:
    """3쪽 처리 흐름도 (docs/flowchart.mmd를 한눈에 읽히게 줄인 것). 단위는 mm."""
    def box(x, y, w, h, lines, kind=""):
        step = 4.1
        y0 = y + h / 2 - step * (len(lines) - 1) / 2 + 1.1
        ink = ' style="fill:#fff"' if kind == "agent" else ""
        text = "".join(f'<text{ink} x="{x + w / 2}" y="{y0 + i * step}" class="{"t" if i == 0 else "s"}">{esc(t)}</text>'
                       for i, t in enumerate(lines))
        return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" class="b {kind}"/>{text}'

    def line(d, label="", lx=0, ly=0, dash=False):
        t = f'<text x="{lx}" y="{ly}" class="l">{esc(label)}</text>' if label else ""
        return f'<path d="{d}" class="a{" d" if dash else ""}" marker-end="url(#ar)"/>{t}'

    parts = [
        box(0, 10, 30, 16, ["실시간 감지기", "새로 들어온 책", "찜한 책·반납 기한"]),
        box(37, 10, 28, 16, ["이벤트 처리", "검증·시각 순", "처리한 건 건너뜀"]),
        box(73, 10, 28, 16, ["사전 필터 (코드)", "읽은 책·제외 조건", "거절·반복 한도"], "code"),
        box(109, 10, 32, 16, ["Deep Agents 판단", "gpt-6-luna", "근거 확인 뒤 결정"], "agent"),
        box(109, 34, 32, 10, ["읽기 도구 6종", "정보나루·DB 조회"]),
        '<rect x="148" y="-1.4" width="30" height="40.8" rx="1.2" class="grp"/>',
        box(150, 0, 26, 8, ["개입"], "act"),
        box(150, 10, 26, 8, ["묶음"]),
        box(150, 20, 26, 8, ["보류"]),
        box(150, 30, 26, 8, ["침묵"], "quiet"),
        box(73, 34, 28, 10, ["침묵", "모델 호출 없음"], "quiet"),
        box(109, 51, 32, 11, ["외부 행동", "미리 허락한 것만"], "act"),
        box(150, 51, 26, 11, ["알림함", "카드·묶음·기록"]),
        box(0, 51, 101, 11, ["판단 기록 (PostgreSQL) · LangSmith 추적", "결정·이유·확인한 사실·도구·토큰, 행동과 결과"], "log"),
        line("M30 18 H36.4"),
        line("M65 18 H72.4"), line("M101 18 H108.4", "통과", 104.6, 16.6),
        line("M87 26 V33.4", "걸림", 91.5, 30.8),
        line("M121 26 V33.4"), line("M129 34 V26.6"),
        line("M141 18 H147.4"),
        line("M163 39.4 V50.4"), line("M150 56.5 H141.6", "제안", 145.8, 55.4),
        line("M109 56.5 H101.6"),
        line("M51 51 V26.6", "다음 판단에 반영", 38.5, 41, dash=True),
    ]
    return ('<svg class="flow" viewBox="-0.5 -2 179 65" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="처리 흐름도">'
            '<defs><marker id="ar" viewBox="0 0 6 6" refX="5" refY="3" markerWidth="4.5" markerHeight="4.5" orient="auto">'
            '<path d="M0 0 L6 3 L0 6 z" fill="#6b655c"/></marker></defs>' + "".join(parts) + "</svg>")


def ul(*items: str) -> str:
    return "<ul>" + "".join(f"<li>{i}</li>" for i in items) + "</ul>"


def page(n: int, title: str, body: str, lead: str = "") -> str:
    lead_html = f'<p class="lead">{lead}</p>' if lead else ""
    return (f'<section class="page"><header><span>{esc(TITLE)} · {esc(TEAM)}</span><span>{n} / 10</span></header>'
            f"<h2>{title}</h2>{lead_html}{body}</section>")


# ---------------------------------------------------------------- 자료 읽기


def load_records() -> list[dict]:
    recs = []
    for p in sorted(RECORDS.glob("0*.json")):
        r = json.loads(p.read_text(encoding="utf-8"))
        if r.get("format", "").startswith("nextbook-run-record"):
            recs.append(r)
    return recs


def load_personalization() -> dict | None:
    files = sorted(PERSONAL.glob("compare_personalization_real_*.json")) if PERSONAL.exists() else []
    return json.loads(files[-1].read_text(encoding="utf-8")) if files else None


def decision_text(step: dict) -> str:
    text = LABEL.get(step.get("decision"), step.get("decision"))
    if step.get("stage") == "prefilter":
        return f"{text}<br><small>사전 필터: {RULE.get(step.get('rule'), step.get('rule'))}</small>"
    return text


def tok(n) -> str:
    return f"{n:,}" if isinstance(n, int) else "-"


# ---------------------------------------------------------------- 쪽


def p1_cover(recs: list[dict]) -> str:
    n_agent = sum(1 for r in recs for s in r["steps"] if s.get("stage") == "agent")
    return f"""<section class="page cover">
<p class="kicker">{esc(COMPETITION)} 제출작</p>
<h1>{esc(TITLE)}</h1>
<p class="sub">{esc(SUBTITLE)}</p>
<p class="story">독서가 취미인 저는 최근 AI를 공부하고 있습니다. 새로운 개념을 만나면 관련된 책을 적어도 두세 권은 읽으며 익히는데,
그 책들은 주로 도서관에서 빌립니다. 요즘은 아키텍처 설계가 중요하다는 걸 알게 되어 UML 관련 책을 읽고 있습니다.
그런데 도서관마다 책이 있는지 하나하나 검색해야 하고, 새로 들어온 책이나 대출 중이어서 찜해 둔 책을 빌릴 수 있게 됐는지도
사이트마다 들어가 확인해야 합니다. 그렇다고 알림을 켜 두면 너무 자주 울립니다.
그래서 이 일을 대신 맡아 줄 에이전트를 만들었습니다.</p>
<p class="pitch">매번 도서관 홈페이지를 찾아보지 않아도, 단골 도서관에서 생긴 변화를 대신 지켜보다가
<b>내 관심과 맞을 때만</b> 어디서 빌릴 수 있는지와 이유를 붙여 알려 주는 개인 에이전트입니다.
맞지 않으면 침묵하고, 분명하지 않으면 알림함에만 두며, 바깥으로 나가는 행동은 미리 허락받은 것만 실행합니다.</p>
{table(["항목", "내용"], [
    ["팀명", f"<b>{esc(TEAM)}</b>"],
    ["사용자", "공공도서관을 이용하며, 관심 주제의 책을 빌릴 수 있는 때를 놓치고 싶지 않은 사람"],
    ["입력 이벤트", "찜한 책 대출 가능, 반납 기한, 신착 입고 (실시간 감지)<br>"
                  "인기 순위 변화, 다 읽음 (판단까지 구현, 자동 감지는 아직 없음)"],
    ["판단", "LangChain Deep Agents (OpenAI gpt-6-luna) + 읽기 도구 6종, 그 앞의 사전 필터(코드)"],
    ["결과", "책 카드(대출 가능한 도서관·예약 버튼), 이번 주 묶음, 미리 허락한 메일·카톡 알림"],
    ["데이터", "도서관 정보나루 Open API"],
    ["실행 기록", f"{len(recs)}건, 실제 모델 gpt-6-luna (<code>records/</code>)"],
    ["앱 주소", f"<code>{APP_URL}</code>"],
    ["소스", f"<code>{REPO}</code>"],
], "kv")}
<p class="statement">본 산출물은 LangChain KR(랭체인코리아)이 주최하고 AIFactory(인공지능팩토리)가 주관하는
“{esc(COMPETITION)}”에 제출하기 위해 작성했습니다.</p>
</section>"""


def p2_problem() -> str:
    body = f"""
<h3>누구의 어떤 수고를 줄이는가</h3>
{ul("구로·서울·신대방처럼 단골 도서관이 여러 곳이면, 새 책과 대출 가능 여부를 곳마다 찾아봐야 합니다.",
    "찜해 둔 책이 언제 반납되어 빌릴 수 있게 되는지 알 방법이 없어, 생각날 때마다 검색합니다.",
    "추천 피드와 알림은 관심 밖의 책까지 쏟아내서, 정작 읽고 싶은 책을 고르는 시간이 줄어듭니다.")}
<h3>사용 전과 후</h3>
{table(["", "사용 전", "다음책을 쓴 뒤"], [
    ["새 책", "세 곳의 신착 목록을 각각 확인", "관심과 맞는 신착만 묶어서 받음"],
    ["찜한 책", "대출 가능한지 수시로 검색", "빌릴 수 있는 도서관을 모두 담아 한 번 알림"],
    ["반납", "반납일을 잊어 연체", "D-3·D-1에 알림, 이미 반납했으면 생략"],
    ["일부만 맞는 책", "추천 목록에 섞여 직접 판단", "알리지 않고 알림함에만 둠(보류)"],
    ["외부 행동", "-", "미리 허락한 것만 대신 실행"],
    ["같은 알림", "여러 번 반복", "처리한 이벤트는 건너뜀, 같은 책은 정한 횟수까지"],
], "fit")}
<h3>사용자가 정하는 것</h3>
{table(["설정", "demo 값", "판단에 미치는 영향"], [
    ["주 이용 도서관", "구로 → 서울 → 신대방누리", "이 순서로 대출 가능 여부를 확인"],
    ["관심 주제(KDC)", "3 사회과학, 5 기술과학", "주제분류가 맞으면 '분명히 맞음'"],
    ["관심 키워드", "인공지능, 데이터", "중심 주제면 '분명히 맞음', 곁가지면 보류"],
    ["제외 조건", "키워드 '수험서'", "사전 필터에서 모델 없이 침묵"],
    ["알림 강도", "보통 (조용·보통·적극)", "급하지 않은 개입을 바로 알릴지 묶을지"],
    ["알아서 해 줄 일", "없음 (메일 알림·카톡 알림 꺼 둠)", "켠 행동만 실행, 끈 행동은 제안만 기록"],
], "fit")}"""
    return page(2, "해결하는 문제와 사용 전후", body,
                "“내가 매번 묻지 않아도 무엇을 해야 하는지 알아차리고, 실제로 도움이 되는 다음 단계까지 준비할 수 있는가?” "
                "다음책의 답은 ‘알릴 이유가 분명할 때만, 바로 빌릴 수 있게 정리해서’입니다.")


def p3_architecture() -> str:
    body = f"""
{flow_svg()}
{table(["구성 요소", "하는 일", "코드"], [
    ["실시간 감지기", "신착·찜한 책·반납 기한을 이벤트로 만듦", "<code>detectors.py</code>"],
    ["이벤트 처리", "형식 검증, 시각 순 정렬, 처리한 건 건너뜀", "<code>events.py</code>"],
    ["사전 필터", "분명한 침묵을 모델 없이 결정 (규칙 6개)", "<code>prefilter.py</code>"],
    ["판단 에이전트", "근거를 모아 개입·보류·침묵과 행동 제안", "<code>judge.py</code>"],
    ["알림 강도 규칙", "급하지 않은 개입을 묶음으로 넘김", "<code>judge.py</code>"],
    ["책 카드", "대출 가능한 도서관과 상태 문구", "<code>cards.py</code>"],
    ["행동과 실행", "허락한 행동만 실행, 제안·승인·거절 기록", "<code>actions.py</code>"],
    ["저장소", "프로필·판단·승인 기록(PostgreSQL), 캐시", "<code>history_store.py</code>"],
    ["화면", "알림함·검색·설정 등 7개 (Streamlit)", "<code>app/</code>"],
    ["추적", "판단마다 LangSmith 실행 id·태그", "<code>judge.py</code>"],
])}
<p class="note">제출한 실행 기록은 예시 이벤트를 같은 처리 흐름에 넣어 만들었습니다(만든 방법은 10쪽).</p>"""
    return page(3, "서비스 구성", body,
                "이벤트 하나가 들어오면 코드가 먼저 걸러 내고, 남은 것만 에이전트가 판단합니다. "
                "판단 뒤의 묶음 처리·카드·행동 실행은 다시 코드가 맡습니다.")


def p4_screens() -> str:
    shots = [
        ("inbox", "알림함", "바로 알린 책과 빌릴 수 있는 도서관. 대출 중이면 도서관 홈페이지로 가는 예약 버튼"),
        ("book", "도서 정보", "주 이용 도서관과 근처 도서관의 대출 가능 여부"),
        ("libraries", "나의 도서관", "확인할 순서와 근처 도서관 찾기. 지도 © OpenStreetMap contributors"),
        ("settings", "선호 설정", "관심 주제·키워드와 제외 조건. 저장하면 다음 판단부터 반영"),
        ("actions", "환경설정: 알림", "알림 강도와 알아서 해 줄 일. 체크한 일만 실행"),
        ("themes", "환경설정: 테마", "중세 필사본, 전통 선장본, 별빛 바다, 크리스마스 중에서 선택"),
    ]
    cells = "".join(f'<div>{shot(n, t)}<p class="cap"><b>{t}</b> — {d}</p></div>' for n, t, d in shots)
    return page(4, "화면", f'<div class="grid3">{cells}</div>')


def p5_rules() -> str:
    body = f"""
<h3>결정 네 가지</h3>
{table(["결정", "언제", "사용자에게"], [
    ["개입", "관심 주제가 맞거나 키워드가 중심 주제, 찜한 책·반납", "바로 알림, 행동 제안"],
    ["묶음", "개입이지만 급하지 않음", "이번 주 묶음으로"],
    ["보류", "관심과 일부만 겹침, 또는 책 정보 부족", "알림함에만"],
    ["침묵", "관심과 무관, 제외 조건, 이미 알린 책", "이유만 기록"],
])}
<h3>사전 필터: 모델을 부르기 전에 코드로 침묵</h3>
{table(["순서", "규칙", "예"], [
    ["1", "이미 해결된 건", "반납한 책의 기한, 찜에서 뺐거나 대출 중인 책"],
    ["2", "이미 읽은 책", "읽은 책 목록에 있는 책의 신착"],
    ["3", "제외 조건", "제외할 주제(KDC), 제외 키워드(제목·책소개)"],
    ["4", "관심 없음으로 거절한 책", "‘이 책 관심 없음’으로 거절해 둔 책"],
    ["5", "알림 반복 한도", "신착·인기 순위는 1번, 찜한 책은 3번까지"],
    ["6", "알림 강도 ‘조용’", "인기 순위 변화"],
])}
<h3>알림 강도</h3>
{table(["강도", "개입(급함)", "개입(급하지 않음)", "인기 순위 변화"], [
    ["조용", "바로 알림", "묶음", "사전 필터에서 침묵"],
    ["보통", "바로 알림", "묶음", "에이전트 판단"],
    ["적극", "바로 알림", "바로 알림", "에이전트 판단"],
])}"""
    return page(5, "판단 기준", body)


def p6_deepagents() -> str:
    body = f"""
<h3>Deep Agents가 수행한 단계</h3>
{table(["단계", "하는 일", "쓰는 도구"], [
    ["1. 사용자 확인", "관심·제외 조건, 알림 강도, 읽은·찜한·빌린 책", "<code>get_user_profile</code>"],
    ["2. 이력 확인", "이미 알렸는지, 거절한 행동, 지난 판단", "<code>get_history</code>"],
    ["3. 책 확인", "정보가 부족하면 주제분류와 책소개", "<code>get_book_detail</code>"],
    ["4. 대출 확인", "주 이용 도서관을 우선순위대로 조회", "<code>check_book_availability</code>"],
    ["", "어디에도 없을 때만 근처 도서관", "<code>find_nearby_available</code>"],
    ["5. 비교", "같은 시기 신착과 비교할 때", "<code>get_new_arrivals</code>"],
    ["6. 결정", "정해진 형식(<code>Judgment</code>)으로 제출", "<code>response_format</code>"],
])}
<h3>에이전트 구성</h3>
{table(["항목", "설정"], [
    ["생성", "<code>create_deep_agent</code> (<code>judge.py</code>), 모델 <code>openai:gpt-6-luna</code>"],
    ["도구", "읽기 전용 6종, 바깥에 변화를 만드는 도구 없음"],
    ["시스템 프롬프트", "원칙, 결정 기준(5쪽), 행동 제안 조건, 답변 규칙"],
    ["응답 형식", "<code>Judgment</code>: decision, urgent, reason, evidence, proposed_action"],
    ["기본 제공 기능", "계획·가상 파일·서브에이전트는 기본 포함, 강제하지 않음"],
    ["쓰지 않은 옵션", "<code>subagents</code>, <code>interrupt_on</code>, <code>memory</code>, <code>skills</code>, <code>checkpointer</code>"],
    ["판단 결과 없음", "한 번 더 묻고, 그래도 없으면 다음에 다시 판단"],
])}
<p class="note">이벤트 처리 순서(검증 → 사전 필터 → 판단 → 묶음 나누기 → 카드 → 행동 실행)는 코드가 정하고, 에이전트는 판단 하나만 맡습니다.
외부 행동을 도구로 주지 않고 제안(<code>proposed_action</code>)만 받아, 허락하지 않은 행동은 실행될 길이 없게 했습니다.</p>"""
    return page(6, "Deep Agents 활용", body,
                "에이전트는 하나이고, 판단에 필요한 사실을 읽기 도구로 직접 확인한 뒤에만 결정합니다. 추측으로 판단하지 않습니다.")


EVENT_NAME = {"new_arrival": "신착", "wishlist_available": "찜한 책 대출 가능", "due_soon": "반납 기한",
              "popularity_change": "인기 순위 변화", "finished_reading": "다 읽음"}
# 같은 기록 안 두 번째 단계부터 붙이는 설명
STEP_NOTE = {("04", 1): "거절 뒤 같은 이벤트", ("05", 1): "제외 키워드 '자본주의' 추가 뒤",
             ("07", 1): "다음 날 다른 도서관에 같은 책 신착", ("07", 2): "반납한 뒤 들어온 반납 기한 D-1"}


def book_short(name: str) -> str:
    name = (name or "").strip()
    for sep in (" :", ":"):
        name = name.split(sep)[0]
    return name.strip()


def event_cell(r: dict, i: int, s: dict) -> str:
    e = s.get("event") or {}
    book = book_short(((e.get("payload") or {}).get("book") or {}).get("bookname"))
    if i == 0 or (r["number"], i) not in STEP_NOTE:
        text = f"{EVENT_NAME.get(e.get('type'), e.get('type'))} 『{esc(book)}』"
        if s.get("rule") == "already_read":
            text += " (이미 읽은 책)"
        return text if i == 0 else f"　└ {text}"
    return f"　└ {esc(STEP_NOTE[(r['number'], i)])}"


APPR = {"pending": "대기", "approved": "승인", "rejected": "거절", "skipped": "건너뜀"}
ACT = {"kakao_message": "카톡 알림", "email_draft": "메일 알림", "reservation_guide": "예약 안내"}


def p7_cases(recs: list[dict]) -> str:
    rows, reasons = [], []
    for r in recs:
        rows.append(f'<tr class="grp"><td colspan="3">{r["number"]} {esc(r["title"])}</td></tr>')
        for i, s in enumerate(r["steps"]):
            fa = s.get("final_action") or {}
            appr = ", ".join(f"{ACT.get(a['action'], a['action'])} {APPR.get(a['status'], a['status'])}"
                             for a in fa.get("approvals") or [])
            if fa.get("executed"):
                appr += " → 실행"
            dec = LABEL.get(s.get("decision"), s.get("decision"))
            if s.get("stage") == "prefilter":
                dec += f" <small>(사전 필터: {RULE.get(s.get('rule'), s.get('rule'))})</small>"
            rows.append(f"<tr><td>{event_cell(r, i, s)}</td><td>{dec}</td><td>{esc(appr) or '-'}</td></tr>")
            if s.get("stage") == "agent" and s.get("reason"):
                reasons.append(f"<b>{r['number']} {LABEL.get(s.get('decision'), s.get('decision'))}</b> — {esc(s['reason'])}")
    table_html = ('<table class="small cases"><thead><tr><th>이벤트와 책</th><th>판단</th><th>외부 행동</th></tr></thead><tbody>'
                  + "".join(rows) + "</tbody></table>")
    body = f"""
{table_html}
<h3>에이전트가 남긴 이유 (판단 기록 그대로)</h3>
<ul class="reasons">{"".join(f"<li>{x}</li>" for x in reasons)}</ul>
"""
    return page(7, "대표 사례: 실행 기록 7건", body,
                "예시 사용자 demo에게 도서관 이벤트가 들어온 장면들입니다. 개입·보류·침묵·승인·승인 거절과 중복·해결 건을 모두 담았습니다.")


def p8_control(recs: list[dict]) -> str:
    by = {r["number"]: r for r in recs}
    executed = ""
    r6 = by.get("06")
    if r6:
        ex = (r6["steps"][0].get("final_action") or {}).get("executed") or {}
        # 결과물 끝의 '연동 전이라 보내지 않음' 안내 줄은 설명서에 싣지 않음
        lines = [ln for ln in ex.get("content", "").splitlines() if "실제로 보내지는 않습니다" not in ln]
        executed = esc("\n".join(lines).rstrip())
    body = f"""
<h3>허락과 거절</h3>
{table(["경우", "다음책이 하는 일", "실행 기록"], [
    ["환경설정에서 켠 행동", "제안되면 바로 실행하고 결과를 기록", "-"],
    ["켜지 않은 행동", "실행하지 않고 제안만 기록", "01"],
    ["기록된 제안을 승인", "만들어 둔 내용 그대로 실행하고 결과를 기록", "06"],
    ["이 행동만 거절", "같은 행동은 다시 제안하지 않음 (코드가 막음)", "04"],
    ["이 책 관심 없음", "다음부터 사전 필터에서 침묵", "-"],
])}
<p class="note">화면에서는 허락할 행동을 미리 정하고, 건마다 승인·거절하는 일은 명령줄(<code>nextbook.actions</code>)로 합니다. 06과 04는 이 코드로 만든 기록입니다.</p>
<h3>06에서 승인 뒤 실행한 내용</h3>
<pre>{executed}</pre>
<h3>추적: 무엇을 남기는가</h3>
{table(["기록", "내용"], [
    ["판단 기록", "결정·이유·확인한 사실·도구·모델·토큰·실행 id"],
    ["처리한 이벤트", "이벤트 id, 다시 들어오면 건너뜀"],
    ["행동 제안", "행동·미리보기·상태·거절 범위·실행 결과"],
    ["LangSmith", "판단마다 실행 하나: 도구 호출 순서·입출력·태그"],
])}"""
    return page(8, "통제와 추적", body,
                "에이전트는 외부 행동을 실행할 수 없고 제안만 합니다. 실행은 사용자가 허락한 행동만 코드가 하고, 거절은 다음 판단에 반영됩니다.")


def p9_personal(recs: list[dict], pers: dict | None) -> str:
    if pers is None:
        compare = fig("개인화 비교 결과 (compare_personalization.py 실제 모델 실행 결과가 들어갈 자리)", 60)
    else:
        compare = personalization_table(pers)
    tok_rows = [[r["number"], esc(r["title"]), str(sum(1 for s in r["steps"] if s.get("stage") == "agent")),
                 tok((r["tokens_total"] or {}).get("input")), tok((r["tokens_total"] or {}).get("output")),
                 tok((r["tokens_total"] or {}).get("total"))] for r in recs]
    tot = {k: sum((r["tokens_total"] or {}).get(k, 0) for r in recs) for k in ("input", "output", "total")}
    n = sum(int(row[2]) for row in tok_rows)
    tok_rows.append(["", "<b>합계</b>", str(n), tok(tot["input"]), tok(tot["output"]), f"<b>{tok(tot['total'])}</b>"])
    avg = tot["total"] // n if n else 0
    body = f"""
<h3>설정 하나만 바꾸고 같은 이벤트를 다시 판단</h3>
{compare}
<h3>토큰 사용량 (실행 기록 7건)</h3>
{table(["기록", "", "모델 판단", "입력", "출력", "합계"], tok_rows, "small num")}
<p class="note">모델 판단 1번에 평균 약 {avg:,}토큰입니다. 사전 필터에서 끝난 이벤트(03, 05·07의 뒤 단계)는 토큰이 들지 않습니다.
토큰은 모델 답변의 <code>usage_metadata</code> 합계이며 LangSmith에서도 실행별로 볼 수 있습니다.</p>"""
    return page(9, "개인화와 토큰 사용량", body,
                "사용자가 정한 기준이 판단을 바꿉니다. 바뀐 곳이 코드(사전 필터·알림 강도)인지 모델 판단인지도 함께 기록합니다.")


def personalization_table(pers: dict) -> str:
    """compare_personalization.py JSON → 경우별 바뀐 판단 표."""
    def lab(s: dict) -> str:
        return LABEL.get(s.get("decision"), s.get("decision"))

    rows, reasons = [], []
    for v in pers.get("variants", []):
        rows.append(f'<tr class="grp"><td colspan="3">{esc(v.get("title"))}</td></tr>')
        changed = [c for c in v.get("comparison", []) if c.get("differs")]
        if not changed:
            rows.append('<tr><td>-</td><td>바뀐 판단 없음</td><td></td></tr>')
        for c in changed:
            book = c.get("title", "").split(":")[0].strip() or c["event_id"]
            rows.append(f"<tr><td>{esc(book)}</td><td>{lab(c['base'])} → <b>{lab(c['changed'])}</b></td>"
                        f"<td>{esc(c.get('cause'))}</td></tr>")
            if "모델" in (c.get("cause") or "") and c["changed"].get("reason"):
                reasons.append(f"<b>{esc(book)}</b> — {esc(c['changed']['reason'])}")
    n_events = len(pers.get("events", []))
    out = ('<table class="small cases"><thead><tr><th>책</th><th>판단</th><th>바뀐 곳</th></tr></thead><tbody>'
           + "".join(rows) + "</tbody></table>")
    if reasons:
        out += '<p class="note"><b>모델 판단이 바뀐 이유 (판단 기록 그대로)</b></p><ul class="reasons">' + "".join(f"<li>{x}</li>" for x in reasons) + "</ul>"
    return out + (f'<p class="note">같은 이벤트 {n_events}건을 기준 설정과, 설정을 하나만 바꾼 경우마다 새 임시 DB에서 실제 모델로 다시 판단했습니다. '
                  f"판단이 같은 이벤트는 표에서 뺐습니다. 결과 전체는 <code>records/personalization/</code>.</p>")


def p10_scope() -> str:
    body = f"""
<h3>기존 자산과 새로 구현한 범위</h3>
{table(["구분", "내용"], [
    ["가져다 쓴 것", "LangChain·Deep Agents·LangGraph, LangSmith, OpenAI 모델"],
    ["", "Streamlit·streamlit-folium, PostgreSQL 18 + pgvector(Docker)"],
    ["", "도서관 정보나루 Open API, OpenStreetMap 지도"],
    ["새로 만든 것", "정보나루 클라이언트, 응답 캐시·예시 캐시"],
    ["", "이벤트 형식·실시간 감지기, 사전 필터"],
    ["", "판단 에이전트 (프롬프트·읽기 도구 6종·응답 형식)"],
    ["", "알림 강도 규칙, 책 카드, 행동 허락·거절·실행, DB 스키마"],
    ["", "화면 7개와 책 테마 4종"],
    ["", "실행 기록·개인화 비교 스크립트, 검사 스크립트"],
], "kv")}
<h3>재현 방법</h3>
{ul("예시 데이터로 사전 필터와 알림함 화면까지 재현할 수 있습니다: Docker로 DB를 띄우고 마이그레이션 → 예시 캐시로 도서관 목록 → <code>replay data/events/demo_basic.json --no-llm</code>",
    "<code>OPENAI_API_KEY</code>를 넣으면 같은 예시로 에이전트 판단까지 실행하고, <code>scripts/make_run_records.py</code>로 실행 기록 7건을 다시 만들 수 있습니다.",
    "자세한 명령은 저장소 README에서 설치 → Docker DB → 마이그레이션 → 예시 실행 → 화면 실행 순서로 볼 수 있습니다.")}
<h3>알려진 한계</h3>
{ul("모델 판단은 실행마다 달라질 수 있습니다. 실행 기록은 의도와 다르면 고치지 않고 ‘불일치’로 남깁니다.",
    "대출 가능 여부는 정보나루 기준 조회일 전날 상태입니다.",
    "실시간 신착 감지는 기준선만 기록한 상태로, 새로 들어온 책이 아직 없어 신착 알림은 나오지 않았습니다(12/22 기준).",
    "이번 제출본에서는 메일 알림·카톡 알림을 실제로 보내지 않고 결과물 파일로 만듭니다.")}
<h3>데이터 출처</h3>
{ul("도서·도서관 데이터: 도서관 정보나루 Open API (https://www.data4library.kr).",
    "지도: © OpenStreetMap contributors")}"""
    return page(10, "구현 범위, 재현 방법, 한계", body)


CSS = """
@page { size: A4; margin: 0; }
* { box-sizing: border-box; }
body { margin: 0; font-family: "Malgun Gothic", "맑은 고딕", sans-serif; font-size: 9.6pt; line-height: 1.55; color: #1d1b18; }
.page { width: 210mm; height: 297mm; padding: 16mm 17mm 14mm; page-break-after: always; position: relative; overflow: hidden; }
.page:last-child { page-break-after: auto; }
header { display: flex; justify-content: space-between; font-size: 8pt; color: #6b655c; border-bottom: 0.4pt solid #b8b0a3; padding-bottom: 2mm; margin-bottom: 6mm; }
h1, h2, h3 { font-family: "Batang", "바탕", serif; font-weight: 700; color: #1d1b18; }
h2 { font-size: 17pt; margin: 0 0 3mm; }
h3 { font-size: 11pt; margin: 5mm 0 2mm; padding-left: 2.5mm; border-left: 1.2mm solid #7a2e22; }
p.lead { margin: 0 0 3mm; color: #3c3832; }
p.note, p.cap { font-size: 8.6pt; color: #4a453e; margin: 2mm 0; }
table { width: 100%; border-collapse: collapse; margin: 1mm 0 2mm; }
th, td { border-top: 0.4pt solid #b8b0a3; border-bottom: 0.4pt solid #b8b0a3; padding: 1.4mm 2mm; vertical-align: top; text-align: left; }
th { background: #efe9df; font-weight: 700; font-size: 8.8pt; }
table.small td, table.small th { font-size: 8.2pt; padding: 1.1mm 1.6mm; }
table.num td:nth-child(n+3) { text-align: right; }
th, td { white-space: nowrap; }
tr.grp td { background: #f6f2ea; font-weight: 700; color: #4a453e; }
ul.reasons { font-size: 8.4pt; margin: 1mm 0 2mm; padding-left: 4.5mm; }
ul.reasons li { margin: 0.6mm 0; }
table.kv td:first-child { width: 26mm; font-weight: 700; color: #4a453e; }
code { font-family: Consolas, monospace; font-size: 8.4pt; }
small { color: #6b655c; }
ul { margin: 1mm 0 2mm; padding-left: 5mm; } li { margin: 0.6mm 0; }
pre { font-family: Consolas, "Malgun Gothic", monospace; font-size: 8pt; background: #f6f2ea; border: 0.4pt solid #d6cfc2; padding: 2.5mm 3mm; white-space: pre-wrap; margin: 1mm 0 2mm; }
.fig { border: 0.6pt dashed #9b9286; display: flex; align-items: center; justify-content: center; text-align: center; color: #8a8276; font-size: 8.6pt; margin: 2mm 0; padding: 3mm; background: repeating-linear-gradient(135deg, #fbf9f5 0 6px, #f6f2ea 6px 7px); }
.grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 3mm 6mm; }
.grid3 { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 2mm 5mm; margin-top: 4mm; } .grid3 .cap { font-size: 8pt; margin: 1.5mm 0 1mm; }
.shot { width: 54mm; height: 98mm; margin: 0 auto; border: 0.4pt solid #b8b0a3; border-radius: 1.5mm; overflow: hidden; }
.shot img { display: block; width: 100%; }
.flow { display: block; width: 100%; margin: 1mm 0 3mm; font-family: "Malgun Gothic", sans-serif; }
.flow .b { fill: #fbf9f5; stroke: #9b9286; stroke-width: 0.25; rx: 1; }
.flow .grp { fill: none; stroke: #9b9286; stroke-width: 0.25; stroke-dasharray: 1 0.8; }
.flow .code { fill: #efe9df; } .flow .agent { fill: #7a2e22; stroke: #7a2e22; } .flow .act { stroke: #7a2e22; stroke-width: 0.45; }
.flow .quiet, .flow .log { fill: #f1eeea; }
.flow text { text-anchor: middle; } .flow .t { font-size: 3.1px; font-weight: 700; fill: #1d1b18; }
.flow .s { font-size: 2.6px; fill: #4a453e; } .flow .l { font-size: 2.4px; fill: #6b655c; }
.flow .a { fill: none; stroke: #6b655c; stroke-width: 0.3; } .flow .d { stroke-dasharray: 1 0.8; }
.cover { padding-top: 26mm; }
.cover .kicker { font-size: 10pt; color: #7a2e22; margin: 0 0 4mm; }
.cover h1 { font-size: 34pt; margin: 0; }
.cover .sub { font-family: "Batang", serif; font-size: 15pt; margin: 2mm 0 8mm; color: #3c3832; }
.cover .story { font-size: 10pt; margin: 0 0 4mm; max-width: 165mm; color: #3c3832; border-left: 2pt solid #7a2e22; padding-left: 4mm; }
.cover .pitch { font-size: 10.5pt; margin: 0 0 9mm; max-width: 165mm; }
.cover .statement { position: absolute; bottom: 16mm; left: 17mm; right: 17mm; font-size: 8.4pt; color: #6b655c; border-top: 0.4pt solid #b8b0a3; padding-top: 3mm; }
"""


def build_html() -> str:
    recs = load_records()
    pers = load_personalization()
    pages = [p1_cover(recs), p2_problem(), p3_architecture(), p4_screens(), p5_rules(), p6_deepagents(),
             p7_cases(recs), p8_control(recs), p9_personal(recs, pers), p10_scope()]
    return (f'<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><title>{esc(TITLE)} 설명서 · {esc(TEAM)}</title>'
            f"<style>{CSS}</style></head><body>{''.join(pages)}</body></html>")


def edge_path() -> str | None:
    for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if Path(p).exists():
            return p
    return shutil.which("msedge")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="대회 제출용 설명서 10쪽 (HTML → PDF)")
    ap.add_argument("--html", action="store_true", help="HTML만 만들기")
    args = ap.parse_args(argv)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    html_path = OUT_DIR / "description.html"
    html_path.write_text(build_html(), encoding="utf-8")
    print(f"HTML: {html_path.relative_to(ROOT)}")
    if args.html:
        return 0
    edge = edge_path()
    if not edge:
        print("Microsoft Edge를 찾지 못해 PDF를 만들지 않았습니다.", file=sys.stderr)
        return 1
    pdf_path = OUT_DIR / "description.pdf"
    pdf_path.unlink(missing_ok=True)  # 예전 PDF가 새것처럼 보이지 않게
    subprocess.run([edge, "--headless", "--disable-gpu", "--no-pdf-header-footer",
                    f"--print-to-pdf={pdf_path}", html_path.resolve().as_uri()], check=True, timeout=120)
    # Edge는 PDF를 다 쓰기 전에 끝날 수 있어, 파일이 끝(%%EOF)까지 쓰일 때까지 기다린다
    deadline = time.monotonic() + 30
    while not (pdf_path.exists() and pdf_path.read_bytes().rstrip().endswith(b"%%EOF")):
        if time.monotonic() > deadline:
            print("PDF가 만들어지지 않았습니다.", file=sys.stderr)
            return 1
        time.sleep(0.3)
    print(f"PDF: {pdf_path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
