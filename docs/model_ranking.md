# Model Capability Ranking

Auto mode needs a short, trustworthy list of models to suggest. The server
computes a capability rank for every model at runtime using a simple recipe:

1. Start with the human-supplied `intelligence_score` (1–20). This is the
   anchor—multiply it by five to map onto the 0–100 scale the server uses.
2. Add a few light bonuses for hard capabilities:
   - **Context window:** up to +5 (log-scale bonus when the model exceeds ~1K tokens).
   - **Output budget:** +2 for ≥65K tokens, +1 for ≥32K.
   - **Extended thinking:** +3 when the provider supports it.
   - **Function calling / JSON / images:** +1 each when available.
   - **Custom endpoints:** −1 to nudge cloud-hosted defaults ahead unless tuned.
3. Clamp the final score to 0–100 so downstream callers can rely on the range.

In code this looks like:

```python
base = clamp(intelligence_score, 1, 20) * 5
ctx_bonus = min(5, max(0, log10(context_window) - 3))
output_bonus = 2 if max_output_tokens >= 65_000 else 1 if >= 32_000 else 0
feature_bonus = (
    (3 if supports_extended_thinking else 0)
    + (1 if supports_function_calling else 0)
    + (1 if supports_json_mode else 0)
    + (1 if supports_images else 0)
)
penalty = 1 if provider == CUSTOM else 0

effective_rank = clamp(base + ctx_bonus + output_bonus + feature_bonus - penalty, 0, 100)
```

The bonuses are intentionally small—the human intelligence score does most
of the work so you can enforce organisational preferences easily.

## Picking an intelligence score

The scores in this catalog come from the
[Artificial Analysis (AA) Intelligence Index](https://artificialanalysis.ai/leaderboards/models)
**at `high` reasoning effort** (since 2026-10-28). The catalog uses two Index versions:

- **v5.1.1** (leaderboard read 2026-12-27): the entries with `"aa_index_version": "5.1.1"`.
- **v5.0.1** (leaderboard read 2026-11-11): the entries without `aa_index_version`. AA has not measured these
  models on v5.1.1, and each description says so. Inkling and Inkling Small have v5.0.2 values (read 2026-12-11).

Each entry keeps the ladder of its `aa_index_version`: the v5.1.1 ladder for v5.1.1 values, and the v5.0.1
ladder for all other values. A model that AA measures gets its score from its `high` value, rounded to a whole
number, through that ladder.

### Ladder for Index v5.1.1

| AA Index v5.1.1 | Score | | AA Index v5.1.1 | Score | | AA Index v5.1.1 | Score |
|---|---|---|---|---|---|---|---|
| 45+ | 20 | | 22 | 14 | | 8-9 | 8 |
| 40-44 | 19 | | 19-21 | 13 | | 7 | 7 |
| 33-39 | 18 | | 16-18 | 12 | | 5-6 | 6 |
| 29-32 | 17 | | 14-15 | 11 | | 3-4 | 5 |
| 27-28 | 16 | | 12-13 | 10 | | 2 | 4 |
| 23-26 | 15 | | 10-11 | 9 | | 0-1 | 3 |

- **Why this ladder:** AA moved from Index v5.0.1 to v5.1.1 in December 2026.
  - v5.0.2 runs Terminal-Bench 4.1 and grades FrontierCode again.
  - v5.1 replaces CritPt v2 with FrontierPhysics, and uses AutomationBench v1.5 and GDP.pdf v1.1.
  - v5.1.1 runs Terminal-Bench in a new harness with context compaction, and changes the FrontierPhysics grading.
  - The values dropped by 3 to 5 points at the top (Claude Opus 5.5 at high 52 -> 48, Gemini 4 Carbon at high
    60 -> 55). With the v5.0.1 bounds, many scores would drop, but the models did not change.
- **How the ladder was fitted:** the method is the same as for the v5 ladder below. The fit uses 51
  (model, effort) pairs from the 17 models that AA measured on both versions: Beam 1.0, Claude Fable 5.2, Claude Haiku 5.5, Claude Opus 5.5, Claude Sonnet 5.5, Command A+, Gemini 4 Carbon, Gemini 4 Hydrogen, Gemini 4 Neon, GPT-6 Luna, GPT-6.1 Terra, Grok 4.7, MiMo-V2.6 Pro, Mistral Large 4, Muse Wonder, Nemotron 3.5 Super VL, Tencent Hy4.
  - Sort the v5.0.1 values and the v5.1.1 values separately, and pair them by rank.
  - Fit a quadratic curve from v5.1.1 to v5.0.1. The residual SD is 0.73 points; the values go from 5.9 to 61.9.
  - Convert each v5.0.1 step bound to v5.1.1 through the curve, and round it to a whole number. The bound of 14 is
    the closest call (raw value 21.55, so 22). The bound of 3 stays at 0, as in the v5.0.1 ladder.
  - The order of models follows v5.1.1; only the step bounds come from the fit.

### Ladder for Index v5.0.1

The entries without `aa_index_version` use this ladder.

| AA Index v5.0.1 | Score | | AA Index v5.0.1 | Score | | AA Index v5.0.1 | Score |
|---|---|---|---|---|---|---|---|
| 49+ | 20 | | 24-25 | 14 | | 9-10 | 8 |
| 44-48 | 19 | | 21-23 | 13 | | 7-8 | 7 |
| 36-43 | 18 | | 18-20 | 12 | | 5-6 | 6 |
| 32-35 | 17 | | 16-17 | 11 | | 3-4 | 5 |
| 30-31 | 16 | | 13-15 | 10 | | 2 | 4 |
| 26-29 | 15 | | 11-12 | 9 | | 0-1 | 3 |

- **Why this ladder:** AA Intelligence Index v5 (launched 2026-10-27) replaced v4.3. It is harder and
  reorders models: frontier closed models moved by a few points (GPT-6 Astra 51 -> 55, Claude Opus 5.5
  54 -> 52), while most other models dropped by 10 to 16 (Kimi K3.1 Pro 55 -> 46, MiniMax M3.1 Flash
  43 -> 29). The v5 ladder keeps the 1-20 scale of the v4.3 ladder, so that estimated scores of models
  that AA does not measure stay comparable. It comes from the 24 models measured on both versions:
  sort the v4.3 values and the v5 values separately, pair them by rank, fit a quadratic curve from v5
  to v4.3 (residual SD 1.4 points), and convert each v4.3 step bound to v5 through the curve. The
  order of models follows v5; only the step bounds come from the fit.
- **Index versions:** the fit used v5.0 values (read 2026-10-28). AA moved to v5.0.1 for November 2026.
  v5.0.1 grades CritPt v2 again with the authors' robustness fixes; no weight changed.
  - The conf values come from v5.0.1 reads (2026-11-10, checked again 2026-11-11). Under v5.0.1, two
    values moved by 1 point: Gemini 4 Carbon at high (59 -> 60) and Claude Opus 5.5 at max (58 -> 59).
    No score changed.
  - **The ladder was fitted again on v5.0.1 (2026-11-21).** The fit uses the same 24 models and the same
    method, with their v5.0.1 values: Beam 1.0, Claude Fable 5.1, Claude Haiku 5.5, Claude Opus 5.5, Claude
    Sonnet 5.5, Command A+, Gemini 3.5 Flash-Lite, Gemini 3.8 Flash, Gemini 4 Argon, GPT-6 Astra, GPT-6 Luna,
    GPT-6.1 Sol, GPT-6.1 Terra, Grok 4.7, Kimi K3.1 Pro, MiMo-V2.6 Flash, MiMo-V2.6 Pro, MiniMax M3, MiniMax
    M3.1 Flash, Mistral Large 4, Nemotron 3 Ultra, Nemotron 3.5 Super VL, Qwen3.8-Max 0902 and Step 5 Preview.
    - Two of the 24 values changed from v5.0 to v5.0.1: Claude Sonnet 5.5 (41 -> 42) and Mistral Large 4
      (25 -> 26).
    - The converted bounds move by 0.0 to 0.2 points (residual SD 1.5 with n - 3, 1.4 with n).
    - Each bound is the converted value rounded to a whole number, as before. Only the bound of 16 changes,
      from 29 to 30 (raw value 29.6). So the three models at AA 29 drop from 16 to 15: DeepSeek V4.1 Flash,
      MiniMax M3.1 Flash and Step 5 Preview.
    - The bound of 4 stays at 2, as in the first ladder; the curve gives 1.4 there.
  - Each conf file's `_README` names the AA versions and the read dates in `aa_version`, and
    `aa_index_version` names the version of each entry. Change both at each AA regrade.

### Rules for both ladders

- **Effort anchor:** the score describes the model at `high` effort. PAL tools default to
  `thinking_mode: medium`, so a typical call runs one level below the anchor and can score a few Index
  points lower (Claude Sonnet 5.5 on v5.1.1: 38 at high, 28 at medium). Ask for `thinking_mode: high` to get the
  scored behavior. For models that declare `effort_levels`, PAL sends the effort explicitly.
- **No `high` row:** when AA lists one row only (no effort variants), that row is the anchor. When AA
  has rows below and above `high` but not `high` itself, the anchor is a linear interpolation between
  them. When AA has only rows above `high`, the anchor is an **estimate**: the nearest row above, minus
  the median gap between that level and `high` across the models that AA measured at both levels. Each
  interpolated or estimated entry says so in its description, with the rows it used and a range.
  - A `non-reasoning` row is a separate mode, not an effort level below `high`. It is not used for
    interpolation; it is only a floor for an estimate.
  - Compute the median gaps again at each leaderboard read. On v5.1.1 (read 2026-12-27) they are max to
    high 4.0 (13 models) and xhigh to high 2.6 (15 models). On v5.0.1 (read 2026-11-11) they were max to high
    5.5 and xhigh to high 2. An estimate uses the gaps of its own Index version.
- **Measured and estimated scores:** a model that AA does not list keeps an **estimated** score. The
  re-score to the `high` anchor lowered each such score of 12 or more by 1, the median change across
  the measured models with several effort levels; lower scores did not change. When AA publishes a
  value, the estimate is replaced.
- **Measured on v4.3 only:** a model that AA measured on v4.3 but has no v5 value for (for example
  Kimi K3, Qwen3.8 Flash, Gemini 3.1 Pro, GPT-5.6 Terra) keeps its v4.3-based score,
  because the v5 ladder keeps the scale. It has no `aa_index` fields; its description gives the v4.3
  value. When AA publishes a v5 value, score it through the v5 ladder.
- **Provisional scores:** a description that says PROVISIONAL marks a score that waits for an AA value,
  for example a "pro" reasoning-mode preset that AA has not measured.
- **Record the source:** each conf description cites the AA value and the effort level behind the
  score, so later updates stay consistent.

The [model catalog](model_catalog.md) lists every measured model with its per-effort Index values.
Generate it again with `python scripts/generate_model_catalog.py` after you change a conf file.

### Fields that support the score

| Field | Meaning |
|---|---|
| `aa_index` | The AA Index value at the `high` anchor behind the score (interpolated or estimated where AA has no `high` row). When two models share a score, the Anthropic provider uses it as the second sort key, so the model with the higher AA value wins the tie instead of the model whose name sorts last. |
| `aa_index_by_effort` | The AA value at each effort level, for example `{"low": 42, "medium": 48, "high": 50, "xhigh": 51, "max": 52}`. The keys are `non-reasoning`, `minimal`, `low`, `medium`, `high`, `xhigh` and `max`. `default` means AA lists a single row. Values that AA marks as incomplete (`*`) are left out. |
| `aa_index_version` | The AA Index version of `aa_index` and `aa_index_by_effort`, for example `"5.1.1"`. The score follows the ladder of that version. When the field is absent, the values come from v5.0.1 (v5.0.2 where the description says so), and the score follows the v5.0.1 ladder. |
| `effort_levels` | The reasoning-effort levels the route accepts. PAL sends the tool's `thinking_mode` as an explicit effort for these models (see [advanced usage](advanced-usage.md#thinking-modes-as-reasoning-effort)). |
| `auto_selectable` | `false` keeps a model out of auto mode. Use it for presets that cost much more per request, such as the OpenRouter `-pro` reasoning-mode presets and the Fusion meta-routers. |
| `requires_opt_in` | `true` refuses the model, even by explicit name, unless `ALLOW_OPT_IN_MODELS` lists it (see [Cost Guard](configuration.md#cost-guard)). Set it on every OpenAI `-pro` model and every Fusion router; a test enforces both. |
| `input_price_per_m`, `output_price_per_m` | USD per million tokens on this route. `scripts/update_openrouter_prices.py` fills them for OpenRouter entries from OpenRouter's model list; run it at each catalog refresh. `MAX_OUTPUT_PRICE_PER_M` checks the output price. |
| `dynamic_aliases` | Aliases that point at the model only when `DYNAMIC_MODEL_SELECTION` is on. They let a bare alias such as `haiku` follow the newest model without changing upstream defaults. |

### Known gaps

- Scores for models that AA does not list are estimates. Older models (for example Claude Opus 5, GPT-5.6
  Sol, Gemini 3.7 Flash) are no longer on the default AA leaderboard view, so their scores stay estimates.
- AA's per-effort rows can change. Read them again before a catalog refresh, and run
  `scripts/generate_model_catalog.py` after you change a conf file.

## How the rank is used

The ranked list is cached per provider and consumed by:
- Tool schemas (`model` parameter descriptions) when auto mode is active.
- The `listmodels` tool’s “top models” sections.
- Fallback messaging when a requested model is unavailable.

Because the rank is computed after restriction filters, only allowed models
appear in these summaries.

## Customising further

If you need a different weighting you can:
- Override `intelligence_score` in your provider or custom model config.
- Subclass the provider and override `get_effective_capability_rank()`.
- Post-process the rank via `get_capabilities_by_rank()` before surfacing it.

Most teams find that adjusting `intelligence_score` alone is enough to keep
auto mode honest without revisiting code.
