# Direction provider benchmark

Selection: ['page-1', 'page-2'] — 16 clips

| Provider | Model | Wall (s) | Clips | Dialogue pieces | Groups | Model groups | Infer errors | Distinct speakers | Review | Speaker agreement vs rules |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| rules | None | 0.005 | 16 | 7 | 6 | 0 | 0 | 3 | 0 | — |
| mistral | mistral-5-0-flash | 57.619 | 16 | 7 | 6 | 3 | 1 | 3 | 0 | 6/6 (100%) |

Per-clip side-by-side tables: `side-by-side-mistral.json`
