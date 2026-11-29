# 🕵️ 221B — 추리 탐정 AI 하네스

사건 기록을 증거 모델로 정리하고, 모순을 찾고, 경쟁 가설을 세워 비교한 뒤, **원문 인용으로 추적되는 결론**을 내는 추리 하네스입니다.
Claude Code와 Codex에서 스킬로 불러 씁니다. 추리는 에이전트가 하고, 파이썬 CLI는 사건 준비·탐정 실행·검증·채점만 합니다.

비전과 로드맵: [prototype-221B.md](prototype-221B.md) · 티저: [teaser-221B.html](teaser-221B.html)

## 쓰는 법

```bash
uv sync
uv run b221 fetch        # True Detective 퍼즐 191개 → data/ (학술 연구용, 커밋 안 함)
```

**Claude Code** 또는 **Codex**를 이 폴더에서 열고:

| 하고 싶은 것 | 이렇게 말하기 |
|---|---|
| 벤치마크 | "221B 평가 10문제로 baseline이랑 structured 비교해줘" → `221b-eval` |
| 사건 하나 추리 | "runs/…/td-010 사건 풀어줘" 또는 이야기를 붙여 넣고 "범인 추리해줘" → `221b-investigate` |

Codex에서는 `$221b-eval`, `$221b-investigate`로 직접 부를 수도 있습니다.

대화 없이 명령줄에서 벤치마크를 돌릴 수도 있습니다. 사건마다 새 `claude -p` 세션이 탐정을 맡습니다:

```bash
uv run b221 prepare --method structured --open --n 10 --run my-run
uv run b221 solve runs/my-run --jobs 3
uv run b221 score runs/my-run --out results/my-run.md
```

## 추리 절차

```
① 정리      인물·증거·사건 → case_model.json (증거마다 원문 인용, "말해주는 것 / 말해주지 않는 것")
② 교차 검증  타임라인, 알리바이 충돌, 진술 모순, 알 수 없는 정보 누설
③ 가설      선택지마다 수단·동기·기회, 지지/반대 증거, 가능성
④ 결론      답 또는 "증거 부족" + 핵심 근거 + 남은 불확실성 → verdict.json
⑤ 게이트    b221 validate — 인용이 원문에 실제로 있는지, 인용한 ID가 존재하는지, 추리 규칙
⑥ 보고서    report.md
```

방식: `baseline`(④만) · `structured`(①~④) · `casefile`(여러 파일로 된 자료를 구간별로 읽고 사건 파일에 기록하며 푼다).
`full`(structured + 자기 반증 단계)은 2026-11-26에 제거했습니다. 세 번의 실험(반론 78개, 165개 등)에서 반증이 답을 바꾼 적이 없었습니다. 아래 표의 full 결과는 기록으로 남겨 둡니다.

## 평가 지표

| 지표 | 의미 |
|---|---|
| accuracy | 정답률 |
| 1st-pass ungrounded quotes | 첫 제출에서 원문에 없는 인용의 비율 — **환각률** |
| gate pass | 최종적으로 검증을 통과한 사건 수 |
| Brier | 확신도 보정 (낮을수록 좋음) |
| human solve rate | 같은 문제에 대한 사람 평균 정답률 (원 사이트 기록) |

## 지금까지의 결과 (Claude Code, 탐정 에이전트 Claude Opus 5.5, 사건마다 새 컨텍스트)

| 실험 | 문제 | baseline | structured | full v1 | full v2 | full v3 | 사람 평균 |
|---|---|---|---|---|---|---|---|
| [무작위 10](results/2026-09-26-td10-baseline-vs-full.md) | seed 0 | 90% | – | 90% | – | – | 42% |
| [최난도 10](results/2026-09-26-hard10-baseline-vs-full.md) | 사람 정답률 하위 1–10위 | 50% | – | 60% | – | – | 23% |
| [홀드아웃 10](results/2026-09-26-holdout-v1-vs-v2.md) | 하위 11–20위 | 60% | – | 60% | **70%** | – | 30% |
| [홀드아웃 2](results/2026-11-24-holdout2-v3.md) | 하위 21–30위 | 60% | 70% | – | – | **80%** | 34% |

- 9월 실험(70건)에서 첫 제출 기준 환각 인용은 1,053개 중 0개였습니다. 11월 홀드아웃 2(30건)에서는 baseline에서만 2%가 나왔습니다. 게이트는 100/100 통과했습니다.
- 홀드아웃 2에서 ④ 반증은 결론을 하나도 바꾸지 못했습니다. full과 structured의 차이 1건은 반증이 아니라 실행 간 차이였습니다. 반론 검사의 효과는 아직 확인되지 않았습니다.
- v2는 최난도 실험의 실패 분석에서 나온 반증 규칙(제외 검사 등)을 넣은 버전입니다. 규칙을 만든 문제와 다른 홀드아웃에서 검증했고, Brier 점수도 가장 좋았습니다(0.27).
- 모든 차이는 10문제 중 1문제 수준이라 통계적으로 확정되지 않았습니다. 자세한 사례 분석은 각 결과 파일에 있습니다.
- Codex CLI에서도 같은 스킬로 사건을 풀고 게이트를 통과하는 것을 확인했습니다.

## 구조

```
src/b221/            CLI: dataset · schema(Pydantic) · checks(게이트) · runner(claude -p) · score
.agents/skills/      스킬 원본 (Codex가 읽는 위치)
.claude/skills  →    위 폴더로 가는 심볼릭 링크 (Claude Code)
.claude/agents/      Claude Code용 탐정 서브에이전트
.codex/agents/       Codex용 탐정 서브에이전트
harness/             복잡도 판단, 완료 기준
docs/                추리·수사 방법론 정리 (investigative-methods.md)
tests/               게이트·채점 테스트
```

## 한계

- 원작 퍼즐이 모델 학습 데이터에 있을 수 있습니다. 탐정은 기억이 아니라 증거로 풀도록 지시받고, 기억나는 듯하면 기록하게 되어 있지만 완전히 막을 수는 없습니다.
- 근거 정확도(정답 해설과 근거 비교)는 아직 채점하지 않습니다.
- 실존 인물이나 진행 중인 사건에는 쓰지 않습니다.
