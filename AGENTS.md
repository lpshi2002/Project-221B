# 221B — 추리 탐정 AI 하네스

개념과 로드맵은 `prototype-221B.md`. 이 저장소는 그 축소판(1~3단계)을 **Claude Code / Codex에서 실행하는 하네스**로 구현한다.
추리는 에이전트가 하고, `b221` CLI(`src/b221/`)는 사건 준비·탐정 실행(`solve`)·검증·채점만 한다.

## 구성

| 경로 | 역할 |
|---|---|
| `.agents/skills/221b-investigate/` | 사건 1건 추리 절차 (정리 → 교차 검증 → 가설 → 결론 → 게이트 → 보고서) |
| `.agents/skills/221b-eval/` | 벤치마크 오케스트레이터 (사건마다 새 탐정 배정 → 확인 → 채점) |
| `.claude/skills` | `.agents/skills`로 가는 심볼릭 링크 (Claude Code용) |
| `.claude/agents/221b-detective.md`, `.codex/agents/221b-detective.toml` | 사건 하나를 푸는 탐정 에이전트 (두 도구용, 내용 동일) |
| `harness/` | 복잡도 판단과 완료 기준 |
| `src/b221/casefile.py`, `.agents/skills/221b-investigate/references/casefile.md` | 사건 파일 방식(`casefile`): 여러 파일로 된 자료를 구간별로 읽고 `casefile/`에 증거·메모를 쌓아 가며 푼다 |
| `fixtures/` | 직접 만든 시험용 사건(원본 `sources/` + 정답 `key.json`). 탐정은 읽지 않는다 |
| `docs/investigative-methods.md` | 추리·수사 방법론 정리와 탐정 스킬 반영 상태 (사람이 읽는 용도) |
| `results/` | 채점 결과 (커밋 대상) |

## 명령

```
uv sync                                   # 의존성 (pydantic, pytest)
uv run pytest -q                          # 검증기·채점 테스트
uv run b221 fetch                         # True Detective 데이터 → data/ (--dataset musr: MuSR 살인 미스터리 250개)
uv run b221 prepare --method structured --n 10 --seed 0   # --hardest: 사람 정답률 최하위 N문제, --dataset musr, --open: 선택지 가리기
uv run b221 vote runs/<run-a> runs/<run-b> runs/<run-c>   # 독립 실행 여러 개의 다수결과 일치 수준별 정답률
uv run b221 solve runs/<run> --jobs 3              # 사건마다 새 `claude -p` 탐정, 실패 시 1회 재시도, 블라인드 감사
uv run b221 validate runs/<run>/<case-id>
uv run b221 report runs/<run>/<case-id>     # verdict → report.md
uv run b221 score runs/<run-a> runs/<run-b> --out results/<파일>.md
uv run b221 new <이름> --text story.txt --suspects "A; B; C"   # 직접 만든 사건
uv run b221 new <이름> --sources <폴더> --suspects "A; B; C"   # 문서(.txt .md)와 표(.csv) 여러 개 → casefile 사건
uv run b221 status|read|record|memo|recall <사건 폴더> ...     # casefile: 사건 파일 읽고 쓰기 (references/casefile.md)
uv run b221 derive <사건 폴더> work/<계산>.py --what "..."      # casefile: 표를 계산한 결과를 보관. 게이트가 다시 실행해 확인한다
uv run b221 solve runs/adhoc --ids <이름>                    # 직접 만든 사건을 탐정 세션으로 실행
uv run b221 key fixtures/<이름>/key.json runs/adhoc/<이름>   # casefile: 정답 파일의 결정적 증거를 몇 개 기록하고 결론에 썼는지
```

Codex 샌드박스에서 uv 캐시 쓰기가 막히면: `UV_CACHE_DIR=/tmp/uv-cache uv run --offline b221 ...` (먼저 `uv sync`가 되어 있어야 한다).

## 규칙

- `data/`, `runs/`는 커밋하지 않는다. True Detective는 학술 연구용으로만 쓸 수 있다.
- 사건을 푸는 에이전트는 자기 사건 폴더 밖(`data/`, `fixtures/`, 다른 `runs/`, `results/`)을 읽지 않는다. 정답이 새면 평가가 무효가 된다.
- 실존 인물이나 진행 중인 실제 사건에는 쓰지 않는다(명예훼손·2차 피해). 추리 퍼즐, 소설, 판결이 끝난 공개 사례로 한정한다.
- 검증 기준(`src/b221/checks.py`)을 통과시키려고 약화하지 않는다. 바꿀 때는 테스트를 함께 고친다.
