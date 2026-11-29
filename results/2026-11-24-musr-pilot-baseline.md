| run | method | n | accuracy | abstained | gate pass | 1st-pass ungrounded quotes | 1st-pass dangling IDs | common-knowledge claims | Brier | human solve rate |
|---|---|---|---|---|---|---|---|---|---|---|
| musr-pilot-baseline | baseline | 20 | 100% | 0 | 20/20 | 0% | 0 | 0 | 0.092 | - |

### musr-pilot-baseline (baseline)

| case | answer | truth | ok | conf | gate | validations | human |
|---|---|---|---|---|---|---|---|
| musr-010 | a | a | ✓ | 0.60 | pass | 1 | - |
| musr-066 | a | a | ✓ | 0.72 | pass | 1 | - |
| musr-077 | b | b | ✓ | 0.75 | pass | 1 | - |
| musr-091 | b | b | ✓ | 0.70 | pass | 1 | - |
| musr-098 | a | a | ✓ | 0.75 | pass | 1 | - |
| musr-103 | b | b | ✓ | 0.62 | pass | 1 | - |
| musr-107 | b | b | ✓ | 0.65 | pass | 1 | - |
| musr-122 | a | a | ✓ | 0.65 | pass | 1 | - |
| musr-124 | a | a | ✓ | 0.75 | pass | 1 | - |
| musr-130 | a | a | ✓ | 0.72 | pass | 1 | - |
| musr-149 | b | b | ✓ | 0.70 | pass | 1 | - |
| musr-194 | a | a | ✓ | 0.72 | pass | 1 | - |
| musr-200 | a | a | ✓ | 0.72 | pass | 1 | - |
| musr-212 | a | a | ✓ | 0.75 | pass | 1 | - |
| musr-216 | a | a | ✓ | 0.70 | pass | 1 | - |
| musr-227 | b | b | ✓ | 0.80 | pass | 1 | - |
| musr-228 | a | a | ✓ | 0.75 | pass | 1 | - |
| musr-232 | a | a | ✓ | 0.62 | pass | 1 | - |
| musr-235 | b | b | ✓ | 0.65 | pass | 1 | - |
| musr-247 | b | b | ✓ | 0.72 | pass | 1 | - |

## 해석

**목적:** MuSR 살인 미스터리(합성 이야기 약 900단어, 용의자 2명, 찍으면 50%)를 두 번째 벤치마크로 쓰기 전에, baseline이 천장에 걸리는지 확인하는 예비 실행이다. 250문제 중 무작위 20문제(`--seed 0`)를 baseline으로만 풀었다.

**실행 환경:** `b221 solve`(사건마다 새 `claude -p` 세션, `221b-detective` 에이전트, Claude Opus 5.5, 동시 6세션). 스킬 버전 `skill_sha` `2dfa709033f9`. 블라인드 위반 0건, 재시도 0건, 게이트 20/20. 사건당 약 0.7분·$0.21(API 환산), 전체 2분 46초·$4.10.

1. **baseline이 20/20을 맞혔다.** 20문제 전부 정답이면 실제 정답률의 95% 신뢰 하한은 약 83%다. 구조화나 반증이 더 올릴 여지가 거의 없으므로, **이 모델에서 MuSR 살인 미스터리로는 방식 간 정답률 차이를 잴 수 없다.** 계획했던 100문제 × 3방식 본 실행은 하지 않는다.
2. **확신도는 낮게 잡혔다.** 전부 맞혔는데 확신도는 0.60~0.80이었다(Brier 0.092). 과신이 아니라 과소 확신이다.
3. **이 결과가 말해 주지 않는 것:** 절차가 True Detective에 과적합됐는지는 여전히 알 수 없다. baseline만 돌렸고, 돌렸더라도 천장 때문에 차이가 드러나지 않는다. MuSR이 학습 데이터에 있었을 가능성도 배제하지 못한다.
4. **남는 용도:** 구조화·반증이 맞던 답을 틀리게 만드는지(과교정) 보는 검사로는 쓸 수 있다. 정답률을 올리는 효과를 보려면 baseline이 60% 안팎인 문제 집합이 필요하다.
