# Evaluation results

Made by `evaluation/grade.py` from the saved answers. Do not edit by hand.

| Model | c/R | Wilson 95% | regular | edge | no_answer | provider failures |
|---|---|---|---|---|---|---|
| nemotron-nvidia | 24/35 | 52.0% - 81.4% | 10/18 | 7/9 | 7/8 | 0 |
| nemotron-ultra-nvidia | 30/35 | 70.6% - 93.7% | 15/18 | 7/9 | 8/8 | 0 |

| Model | Median seconds | Requests per question (M) | Requests in total |
|---|---|---|---|
| nemotron-nvidia | 30.0 | 3.89 | 136 |
| nemotron-ultra-nvidia | 5.1 | 3.26 | 114 |

| Criterion | Weight | nemotron-nvidia | nemotron-ultra-nvidia |
|---|---|---|---|
| reliability | 0.7 | 3 | 3 |
| cost | 0.2 | 3 | 5 |
| integration | 0.1 | 5 | 5 |
| autonomy | 0.0 | not relevant | not relevant |
| **weighted total** | 1 | 3.2 | 3.6 |

The intervals overlap, so with this set we cannot say which model is more reliable. Both get the reliability score of their combined result, and the other criteria decide.

Chosen model: **nemotron-ultra-nvidia**

Wrong answers of nemotron-nvidia: E2, S4, S1, N3, M1, N1, M2, M5, M6, A1, C2. Provider failures: none.

Wrong answers of nemotron-ultra-nvidia: J8, S4, J7, N2, A1. Provider failures: none.
