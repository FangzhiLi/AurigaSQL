# Benchmark usage details

Token usage, run time, and API cost for the experiments reported in the AurigaSQL
paper: 9 models, 3 benchmarks, and 4 harnesses (Codex, Claude Code, and AurigaSQL
without and with Memory). These tables extend the paper's appendix with the cached
share of the input, the median, and the min – max time. Accuracy and model
configurations are reported in the paper.

## How to read the tables

- **Tokens** are means per task, in thousands, summed over all model calls the
  agent makes for the task. Input includes cached tokens; output includes
  reasoning tokens.
- **Cached** is the share of input tokens billed at the cached rate; `~` marks an
  estimate. Claude Code costs for GPT-6.1-Sol assume the cached-input share of
  GPT-6-Luna.
- **Time** is wall-clock seconds per task. It excludes container setup, scoring,
  and teardown.
- **Cost** is the API list price of one run over all tasks (see
  [prices](#prices)). Qwen models are self-hosted and have no API
  cost; their cached share is not recorded by every harness and is left out.
- **User simulator:** BIRD-Interact user-simulator calls are excluded.
- `†` Memory was not run on Spider2-dbt; its w/ Memory rows repeat the w/o Memory
  results.

## BIRD dev, 1,534 tasks

| Model | Harness | Input (k) | Cached | Output (k) | Time (s), mean ± std | Median (s) | Min – max (s) | Total cost ($) | Cost per task (¢) |
|---|---|--:|--:|--:|--:|--:|--:|--:|--:|
| GPT-6.1-Sol | Codex | 27.2 | 87% | 0.15 | 18.9 ± 4.0 | 17.6 | 14.6 – 66.6 | 19.89 | 1.30 |
|  | Claude Code | 27.2 | ~74% | 0.13 | 13.3 ± 3.5 | 12.4 | 9.6 – 63.3 | 32.23 | 2.10 |
|  | AurigaSQL w/o Memory | 13.3 | 89% | 0.22 | 10.3 ± 6.9 | 9.3 | 3.7 – 151 | 10.61 | 0.692 |
|  | AurigaSQL w/ Memory | 13.5 | 91% | 0.22 | 10.5 ± 6.6 | 9.6 | 4.0 – 88.8 | 9.74 | 0.635 |
| GPT-6-Luna | Codex | 30.9 | 62% | 0.52 | 17.8 ± 26.3 | 15.6 | 11.5 – 705 | 2.95 | 0.192 |
|  | Claude Code | 34.3 | ~74% | 0.45 | 10.4 ± 15.4 | 8.7 | 4.8 – 343 | 2.44 | 0.159 |
|  | AurigaSQL w/o Memory | 15.7 | 88% | 0.53 | 10.4 ± 19.2 | 8.7 | 3.3 – 704 | 0.98 | 0.064 |
|  | AurigaSQL w/ Memory | 15.3 | 90% | 0.49 | 10.8 ± 19.4 | 9.0 | 4.0 – 704 | 0.89 | 0.058 |
| Gemini-4-Hydrogen | Codex | 46.4 | 58% | 1.3 | 50.9 ± 44.4 | 34.2 | 13.4 – 363 | 62.23 | 4.06 |
|  | Claude Code | 57.4 | 63% | 1.3 | 41.3 ± 45.0 | 25.3 | 5.7 – 620 | 68.27 | 4.45 |
|  | AurigaSQL w/o Memory | 28.4 | 48% | 1.2 | 39.8 ± 34.5 | 27.1 | 6.4 – 269 | 49.67 | 3.24 |
|  | AurigaSQL w/ Memory | 27.2 | 48% | 1.2 | 38.4 ± 33.2 | 26.8 | 6.8 – 248 | 47.95 | 3.13 |
| GLM-5.3 | Codex | 41.3 | 74% | 0.82 | 44.0 ± 55.6 | 26.3 | 12.8 – 723 | 35.36 | 2.30 |
|  | Claude Code | 47.8 | ~78% | 0.67 | 35.2 ± 91.3 | 15.6 | 5.6 – 2,735 | 37.25 | 2.43 |
|  | AurigaSQL w/o Memory | 15.4 | 66% | 0.46 | 34.2 ± 35.4 | 25.1 | 4.2 – 710 | 15.40 | 1.00 |
|  | AurigaSQL w/ Memory | 15.3 | 66% | 0.46 | 20.5 ± 31.1 | 10.9 | 4.0 – 705 | 15.48 | 1.01 |
| GLM-5.3-Flash | Codex | 40.9 | 95% | 0.51 | 28.9 ± 21.8 | 24.1 | 13.3 – 393 | 2.68 | 0.175 |
|  | Claude Code | 40.5 | 96% | 0.53 | 19.9 ± 33.5 | 13.6 | 4.2 – 1,011 | 2.58 | 0.168 |
|  | AurigaSQL w/o Memory | 10.7 | 62% | 0.29 | 7.8 ± 9.9 | 6.2 | 1.7 – 270 | 1.47 | 0.096 |
|  | AurigaSQL w/ Memory | 10.4 | 53% | 0.26 | 7.6 ± 6.9 | 6.3 | 2.0 – 138 | 1.57 | 0.102 |
| Kimi-K3.1-Pro | Codex | 34.4 | 70% | 0.88 | 44.4 ± 37.2 | 38.1 | 15.8 – 725 | 52.16 | 3.40 |
|  | Claude Code | 38.0 | ~73% | 0.65 | 28.5 ± 22.4 | 23.4 | 9.5 – 362 | 49.95 | 3.26 |
|  | AurigaSQL w/o Memory | 15.2 | 62% | 0.66 | 25.9 ± 18.4 | 21.2 | 7.5 – 245 | 30.78 | 2.01 |
|  | AurigaSQL w/ Memory | 14.6 | 61% | 0.62 | 25.0 ± 22.4 | 19.5 | 5.8 – 310 | 29.79 | 1.94 |
| DeepSeek-V4.1-Flash | Codex | 59.6 | 81% | 2.3 | 68.1 ± 170 | 32.4 | 15.1 – 2,422 | 8.91 | 0.581 |
|  | Claude Code | 48.1 | 77% | 0.83 | 29.3 ± 49.7 | 19.1 | 7.7 – 805 | 6.98 | 0.455 |
|  | AurigaSQL w/o Memory | 118 | 90% | 2.3 | 65.1 ± 147 | 22.5 | 3.7 – 1,941 | 10.87 | 0.709 |
|  | AurigaSQL w/ Memory | 99.1 | 89% | 1.9 | 62.8 ± 152 | 19.7 | 4.0 – 1,776 | 9.49 | 0.618 |
| Qwen3.8-27B | Codex | 43.7 | – | 1.1 | 36.5 ± 44.4 | 24.3 | 13.0 – 683 | – | – |
|  | Claude Code | 44.1 | – | 0.75 | 21.5 ± 28.7 | 15.1 | 6.1 – 691 | – | – |
|  | AurigaSQL w/o Memory | 20.4 | – | 0.79 | 16.8 ± 18.4 | 11.5 | 3.0 – 339 | – | – |
|  | AurigaSQL w/ Memory | 19.5 | – | 0.75 | 16.1 ± 15.2 | 11.4 | 3.0 – 188 | – | – |
| Qwen3.6-35B-A3B | Codex | 72.3 | – | 1.1 | 21.7 ± 17.9 | 17.4 | 11.0 – 293 | – | – |
|  | Claude Code | 57.0 | – | 1.9 | 25.5 ± 74.3 | 12.1 | 3.9 – 1,454 | – | – |
|  | AurigaSQL w/o Memory | 34.3 | – | 2.4 | 17.1 ± 14.3 | 13.2 | 2.8 – 155 | – | – |
|  | AurigaSQL w/ Memory | 49.9 | – | 2.3 | 16.7 ± 31.0 | 11.7 | 2.6 – 1,049 | – | – |

## Spider2-dbt, 62 tasks

| Model | Harness | Input (k) | Cached | Output (k) | Time (s), mean ± std | Median (s) | Min – max (s) | Total cost ($) | Cost per task (¢) |
|---|---|--:|--:|--:|--:|--:|--:|--:|--:|
| GPT-6.1-Sol | Codex | 238 | 90% | 2.0 | 86.9 ± 26.8 | 83.3 | 44.3 – 165 | 6.32 | 10.2 |
|  | Claude Code | 295 | ~95% | 2.9 | 120 ± 43.1 | 116 | 36.0 – 258 | 5.72 | 9.22 |
|  | AurigaSQL w/o Memory | 147 | 84% | 1.7 | 72.9 ± 30.4 | 69.2 | 35.3 – 262 | 5.48 | 8.84 |
|  | AurigaSQL w/ Memory† | 147 | 84% | 1.7 | 72.9 ± 30.4 | 69.2 | 35.3 – 262 | 5.48 | 8.84 |
| GPT-6-Luna | Codex | 782 | 94% | 10.2 | 110 ± 55.9 | 97.6 | 46.2 – 308 | 1.15 | 1.86 |
|  | Claude Code | 917 | ~95% | 13.9 | 150 ± 89.9 | 110 | 36.4 – 422 | 1.31 | 2.11 |
|  | AurigaSQL w/o Memory | 378 | 91% | 5.2 | 68.4 ± 58.9 | 54.3 | 19.8 – 403 | 0.65 | 1.04 |
|  | AurigaSQL w/ Memory† | 378 | 91% | 5.2 | 68.4 ± 58.9 | 54.3 | 19.8 – 403 | 0.65 | 1.04 |
| Gemini-4-Hydrogen | Codex | 489 | 83% | 9.5 | 227 ± 119 | 182 | 79.6 – 659 | 13.89 | 22.4 |
|  | Claude Code | 569 | 85% | 10.4 | 172 ± 89.0 | 144 | 35.7 – 472 | 15.11 | 24.4 |
|  | AurigaSQL w/o Memory | 509 | 84% | 9.4 | 200 ± 90.6 | 182 | 60.1 – 554 | 14.01 | 22.6 |
|  | AurigaSQL w/ Memory† | 509 | 84% | 9.4 | 200 ± 90.6 | 182 | 60.1 – 554 | 14.01 | 22.6 |
| GLM-5.3 | Codex | 1,136 | 95% | 11.6 | 343 ± 236 | 266 | 77.7 – 1,444 | 26.48 | 42.7 |
|  | Claude Code | 1,135 | ~96% | 44.0 | 568 ± 606 | 388 | 31.5 – 2,698 | 33.26 | 53.7 |
|  | AurigaSQL w/o Memory | 804 | 94% | 17.1 | 428 ± 270 | 358 | 73.7 – 1,518 | 21.19 | 34.2 |
|  | AurigaSQL w/ Memory† | 804 | 94% | 17.1 | 428 ± 270 | 358 | 73.7 – 1,518 | 21.19 | 34.2 |
| GLM-5.3-Flash | Codex | 2,439 | 97% | 12.0 | 365 ± 280 | 294 | 80.5 – 1,821 | 5.40 | 8.71 |
|  | Claude Code | 1,061 | 97% | 10.4 | 342 ± 346 | 291 | 41.9 – 2,350 | 2.54 | 4.09 |
|  | AurigaSQL w/o Memory | 395 | 93% | 7.5 | 205 ± 127 | 178 | 32.4 – 598 | 1.17 | 1.89 |
|  | AurigaSQL w/ Memory† | 395 | 93% | 7.5 | 205 ± 127 | 178 | 32.4 – 598 | 1.17 | 1.89 |
| Kimi-K3.1-Pro | Codex | 628 | 92% | 11.1 | 380 ± 206 | 317 | 90.1 – 1,043 | 20.02 | 32.3 |
|  | Claude Code | 1,115 | ~95% | 10.6 | 359 ± 233 | 274 | 68.1 – 1,013 | 26.22 | 42.3 |
|  | AurigaSQL w/o Memory | 359 | 89% | 6.3 | 229 ± 158 | 200 | 50.8 – 1,014 | 12.89 | 20.8 |
|  | AurigaSQL w/ Memory† | 359 | 89% | 6.3 | 229 ± 158 | 200 | 50.8 – 1,014 | 12.89 | 20.8 |
| DeepSeek-V4.1-Flash | Codex | 3,758 | 97% | 106 | 1,555 ± 1,042 | 1,225 | 144 – 3,603 | 10.39 | 16.8 |
|  | Claude Code | 1,644 | 97% | 65.1 | 1,389 ± 792 | 1,275 | 155 – 3,376 | 5.43 | 8.76 |
|  | AurigaSQL w/o Memory | 2,199 | 96% | 29.5 | 746 ± 519 | 666 | 75.9 – 2,509 | 5.40 | 8.71 |
|  | AurigaSQL w/ Memory† | 2,199 | 96% | 29.5 | 746 ± 519 | 666 | 75.9 – 2,509 | 5.40 | 8.71 |
| Qwen3.8-27B | Codex | 1,866 | – | 30.8 | 1,467 ± 968 | 1,248 | 176 – 3,602 | – | – |
|  | Claude Code | 1,036 | – | 25.4 | 1,154 ± 928 | 818 | 125 – 3,602 | – | – |
|  | AurigaSQL w/o Memory | 836 | – | 16.5 | 681 ± 453 | 587 | 90.0 – 2,351 | – | – |
|  | AurigaSQL w/ Memory† | 836 | – | 16.5 | 681 ± 453 | 587 | 90.0 – 2,351 | – | – |
| Qwen3.6-35B-A3B | Codex | 2,208 | – | 18.7 | 377 ± 289 | 267 | 71.5 – 1,224 | – | – |
|  | Claude Code | 1,627 | – | 31.7 | 515 ± 378 | 433 | 74.6 – 1,635 | – | – |
|  | AurigaSQL w/o Memory | 1,259 | – | 9.3 | 192 ± 137 | 163 | 49.1 – 940 | – | – |
|  | AurigaSQL w/ Memory† | 1,259 | – | 9.3 | 192 ± 137 | 163 | 49.1 – 940 | – | – |

## BIRD-Interact-A Lite, 300 tasks

| Model | Harness | Input (k) | Cached | Output (k) | Time (s), mean ± std | Median (s) | Min – max (s) | Total cost ($) | Cost per task (¢) |
|---|---|--:|--:|--:|--:|--:|--:|--:|--:|
| GPT-6.1-Sol | Codex | 258 | 87% | 1.4 | 113 ± 35.6 | 107 | 62.0 – 376 | 35.25 | 11.8 |
|  | Claude Code | 278 | ~87% | 1.5 | 112 ± 43.6 | 104 | 46.7 – 398 | 39.57 | 13.2 |
|  | AurigaSQL w/o Memory | 128 | 77% | 1.7 | 88.4 ± 49.2 | 82.2 | 37.1 – 712 | 30.21 | 10.1 |
|  | AurigaSQL w/ Memory | 124 | 81% | 1.7 | 86.0 ± 25.8 | 82.0 | 39.3 – 237 | 25.78 | 8.59 |
| GPT-6-Luna | Codex | 308 | 86% | 7.6 | 102 ± 60.0 | 97.1 | 41.5 – 767 | 3.54 | 1.18 |
|  | Claude Code | 247 | ~87% | 5.2 | 70.0 ± 23.8 | 66.9 | 21.8 – 225 | 2.65 | 0.884 |
|  | AurigaSQL w/o Memory | 110 | 75% | 3.9 | 57.2 ± 14.2 | 56.1 | 29.8 – 104 | 1.88 | 0.626 |
|  | AurigaSQL w/ Memory | 109 | 75% | 4.0 | 60.7 ± 45.4 | 56.4 | 20.6 – 786 | 1.87 | 0.624 |
| Gemini-4-Hydrogen | Codex | 194 | 70% | 8.6 | 170 ± 90.9 | 149 | 35.7 – 543 | 48.21 | 16.1 |
|  | Claude Code | 316 | 76% | 6.5 | 149 ± 76.3 | 133 | 10.3 – 581 | 53.87 | 18.0 |
|  | AurigaSQL w/o Memory | 147 | 67% | 6.1 | 101 ± 32.5 | 93.1 | 42.4 – 253 | 37.70 | 12.6 |
|  | AurigaSQL w/ Memory | 142 | 68% | 6.0 | 91.5 ± 27.0 | 86.2 | 41.3 – 216 | 35.97 | 12.0 |
| GLM-5.3 | Codex | 260 | 88% | 6.5 | 166 ± 118 | 123 | 43.9 – 875 | 37.76 | 12.6 |
|  | Claude Code | 341 | ~89% | 11.7 | 189 ± 118 | 158 | 31.6 – 578 | 52.39 | 17.5 |
|  | AurigaSQL w/o Memory | 152 | 78% | 6.9 | 149 ± 102 | 116 | 38.0 – 824 | 28.94 | 9.65 |
|  | AurigaSQL w/ Memory | 151 | 78% | 6.5 | 119 ± 82.4 | 98.6 | 17.3 – 748 | 28.31 | 9.44 |
| GLM-5.3-Flash | Codex | 245 | 94% | 2.9 | 129 ± 65.9 | 112 | 24.6 – 496 | 3.18 | 1.06 |
|  | Claude Code | 384 | 92% | 5.7 | 175 ± 116 | 146 | 44.8 – 1,073 | 5.42 | 1.81 |
|  | AurigaSQL w/o Memory | 141 | 79% | 4.8 | 136 ± 71.7 | 116 | 24.4 – 399 | 3.05 | 1.02 |
|  | AurigaSQL w/ Memory | 140 | 79% | 5.0 | 129 ± 74.3 | 111 | 29.0 – 581 | 3.06 | 1.02 |
| Kimi-K3.1-Pro | Codex | 224 | 86% | 5.4 | 216 ± 100 | 198 | 66.1 – 936 | 46.73 | 15.6 |
|  | Claude Code | 322 | ~87% | 4.0 | 154 ± 60.1 | 146 | 48.5 – 425 | 53.85 | 18.0 |
|  | AurigaSQL w/o Memory | 130 | 78% | 4.0 | 142 ± 84.0 | 125 | 47.4 – 943 | 35.07 | 11.7 |
|  | AurigaSQL w/ Memory | 128 | 79% | 4.0 | 148 ± 58.5 | 139 | 33.8 – 444 | 34.41 | 11.5 |
| DeepSeek-V4.1-Flash | Codex | 263 | 89% | 14.9 | 405 ± 262 | 345 | 71.8 – 2,542 | 6.66 | 2.22 |
|  | Claude Code | 504 | 91% | 11.1 | 320 ± 158 | 293 | 60.7 – 1,212 | 8.73 | 2.91 |
|  | AurigaSQL w/o Memory | 181 | 80% | 7.4 | 210 ± 142 | 175 | 44.8 – 1,490 | 5.40 | 1.80 |
|  | AurigaSQL w/ Memory | 180 | 80% | 7.3 | 223 ± 196 | 181 | 43.3 – 2,641 | 5.40 | 1.80 |
| Qwen3.8-27B | Codex | 320 | – | 13.8 | 467 ± 243 | 436 | 73.8 – 1,925 | – | – |
|  | Claude Code | 327 | – | 7.5 | 261 ± 115 | 243 | 52.1 – 755 | – | – |
|  | AurigaSQL w/o Memory | 176 | – | 6.3 | 229 ± 102 | 206 | 38.5 – 744 | – | – |
|  | AurigaSQL w/ Memory | 176 | – | 6.5 | 225 ± 111 | 200 | 34.3 – 911 | – | – |
| Qwen3.6-35B-A3B | Codex | 373 | – | 10.6 | 184 ± 103 | 157 | 48.0 – 1,004 | – | – |
|  | Claude Code | 350 | – | 11.9 | 195 ± 136 | 150 | 26.2 – 897 | – | – |
|  | AurigaSQL w/o Memory | 220 | – | 6.6 | 110 ± 52.1 | 94.5 | 29.9 – 309 | – | – |
|  | AurigaSQL w/ Memory | 220 | – | 6.5 | 108 ± 47.9 | 101 | 21.2 – 362 | – | – |

## Prices

US dollars per million tokens, December 2026. GLM, Kimi, and DeepSeek models use
aiand API rates; GPT and Gemini models use the official OpenAI and Google rates.

| Model | Uncached input | Cached input | Output |
|---|--:|--:|--:|
| GPT-6.1-Sol | 2.50 * | 0.10 | 10.00 |
| GPT-6-Luna | 0.125 * | 0.01 | 0.50 |
| Gemini-4-Hydrogen | 1.50 | 0.075 | 7.50 |
| GLM-5.3 | 1.00 | 0.30 | 4.00 |
| GLM-5.3-Flash | 0.15 | 0.03 | 0.50 |
| Kimi-K3.1-Pro | 2.00 | 0.20 | 10.00 |
| DeepSeek-V4.1-Flash | 0.30 | 0.02 | 0.60 |

\* OpenAI's cache-write price, 1.25 times the standard input price.
