# Model catalog (measured models and explicit-only presets)

Generated from `conf/*_models.json` by `scripts/generate_model_catalog.py` on 2026-12-26. Do not edit by hand; run the script after a catalog change.

- **Scope:** every model with a measured Artificial Analysis (AA) Intelligence Index value, plus the explicit-only presets. Older and unmeasured entries are in the conf files only.
- **Score:** the 1-20 `intelligence_score` that auto mode ranks by. See [model_ranking.md](model_ranking.md) for how it is anchored to the AA Index.
- **AA Index by effort:** the AA Intelligence Index v5.1.1 leaderboard value at each effort level (`aa_index_by_effort`, leaderboard read 2026-12-27). AA has not measured some models on this version: their rows keep the older values and name the Index version, for example `(v5.0.1)`. Each version has its own score ladder (see [model_ranking.md](model_ranking.md)). `default` means AA lists one row for the model.
- **Routes:** `native` is the creator's own API (needs that creator's key); `openrouter` is the OpenRouter mirror (needs `OPENROUTER_API_KEY`); `tinker` is Thinking Machines' Tinker serving (needs `TINKER_API_KEY`); `chatgpt` is a ChatGPT plan through the Codex CLI (needs `CHATGPT_ENABLED=true` and `codex login`, see [chatgpt_provider.md](chatgpt_provider.md)). Local, LAN and cloud endpoint routes are in [model_routes.md](model_routes.md).
- **Explicit-only:** `auto_selectable: false`. Auto mode never picks the model; call it by name.
- **Flag-only aliases:** these bare aliases point at the model only when `DYNAMIC_MODEL_SELECTION` is on; otherwise they keep the target that upstream PAL gives them.

## Anthropic

| Model | Score | AA Index by effort | Routes (model ID) | Aliases | Notes |
|---|---|---|---|---|---|
| Claude Fable 5.2 | 20 | low 51, medium 54, high 58, xhigh 59, max 62 | native: `claude-fable-5-2`<br>openrouter: `anthropic/claude-fable-5.2` | `claude-fable-5.2`, `fable`, `fable-5.2` |  |
| Claude Opus 5.5 | 20 | low 32, medium 45, high 48, xhigh 54, max 55 | native: `claude-opus-5-5`<br>openrouter: `anthropic/claude-opus-5.5` | `claude-opus`, `claude-opus-5.5`, `opus`, `opus-5.5` |  |
| Claude Opus 5.6 | 20 | low 59, medium 59, high 61, xhigh 62, max 65 | native: `claude-opus-5-6`<br>openrouter: `anthropic/claude-opus-5.6` | `claude-opus`, `claude-opus-5.6`, `opus`, `opus-5.6` | explicit-only |
| Claude Sonnet 5.6 | 20 | low 46, medium 49, high 54, xhigh 57, max 59 | native: `claude-sonnet-5-6`<br>openrouter: `anthropic/claude-sonnet-5.6` | `claude-sonnet`, `claude-sonnet-5.6`, `sonnet-5.6`; flag-only: `sonnet` | explicit-only |
| Claude Fable 5.1 | 19 | low 39, medium 43, high 47, xhigh 50, max 49 (v5.0.1) | native: `claude-fable-5-1`<br>openrouter: `anthropic/claude-fable-5.1` | `claude-fable-5.1`, `fable-5.1` |  |
| Claude Sonnet 5.5 | 18 | low 23, medium 28, high 38, xhigh 46, max 52 | native: `claude-sonnet-5-5`<br>openrouter: `anthropic/claude-sonnet-5.5` | `claude-sonnet`, `claude-sonnet-5.5`, `sonnet`, `sonnet-5.5` |  |
| Claude Haiku 5.5 | 15 | low 17, medium 22, high 26, xhigh 31, max 34 | native: `claude-haiku-5-5`<br>openrouter: `anthropic/claude-haiku-5.5` | `claude-haiku`, `claude-haiku-5.5`, `haiku`, `haiku-5.5`, `or-claude-haiku` |  |

## OpenAI

| Model | Score | AA Index by effort | Routes (model ID) | Aliases | Notes |
|---|---|---|---|---|---|
| OpenAI (GPT-6.1 Sol) | 20 | low 35, medium 46, high 50, xhigh 52, max 55 (v5.0.1) | native: `gpt-6.1-sol`<br>openrouter: `openai/gpt-6.1-sol`<br>chatgpt: `chatgpt/gpt-6.1-sol` | `gpt6.1-sol`, `gpt6.1sol`, `or-gpt6.1-sol`, `sol` |  |
| GPT-6.1 Sol Pro | 20 | not measured | openrouter: `openai/gpt-6.1-sol-pro` | `gpt-6.1-sol-pro`, `or-gpt6.1-sol-pro` | explicit-only, provisional score |
| OpenAI (GPT-6.3 Astra) | 20 | low 39, medium 54, high 58, xhigh 59, max 62 | native: `gpt-6.3-astra`<br>openrouter: `openai/gpt-6.3-astra` | `astra`, `gpt6.3-astra`, `gpt6.3astra`, `or-gpt6.3-astra` |  |
| OpenAI (GPT-6 Astra) | 20 | low 43, medium 52, high 55, xhigh 55, max 57 (v5.0.1) | native: `gpt-6-astra`<br>openrouter: `openai/gpt-6-astra`<br>chatgpt: `chatgpt/gpt-6-astra` | `gpt6-astra`, `gpt6astra`, `or-gpt6-astra` |  |
| GPT-6 Astra Pro | 20 | not measured | openrouter: `openai/gpt-6-astra-pro` | `astra-pro`, `gpt6-astra-pro`, `or-gpt6-astra-pro` | explicit-only, provisional score |
| OpenAI (GPT-6.1 Terra) | 18 | non-reasoning 28, low 25, medium 34, high 38, xhigh 41, max 47 | native: `gpt-6.1-terra`<br>openrouter: `openai/gpt-6.1-terra`<br>chatgpt: `chatgpt/gpt-6.1-terra` | `gpt6.1-terra`, `gpt6.1terra`, `or-gpt6.1-terra`, `terra` |  |
| GPT-6.1 Terra Pro | 18 | not measured | openrouter: `openai/gpt-6.1-terra-pro` | `gpt-6.1-terra-pro`, `or-gpt6.1-terra-pro` | explicit-only, provisional score |
| OpenAI (GPT-6 Luna) | 13 | non-reasoning 9, low 9, medium 16, high 19, xhigh 21, max 24 | native: `gpt-6-luna`<br>openrouter: `openai/gpt-6-luna`<br>chatgpt: `chatgpt/gpt-6-luna` | `gpt6-luna`, `gpt6luna`, `luna`, `or-gpt6-luna` |  |
| GPT-6 Luna Pro | 13 | not measured | openrouter: `openai/gpt-6-luna-pro` | `gpt-6-luna-pro`, `or-gpt6-luna-pro` | explicit-only, provisional score |
| GPT-OSS 120B | 5 | high 4 (v5.0.1) | openrouter: `openai/gpt-oss-120b` | `gpt-oss`, `gpt-oss-120b` |  |

## Google

| Model | Score | AA Index by effort | Routes (model ID) | Aliases | Notes |
|---|---|---|---|---|---|
| Gemini (4 Argon) | 20 | high 50 (v5.0.1) | native: `gemini-4-argon`<br>openrouter: `google/gemini-4-argon` | `argon`, `gemini-4-argon-or`, `gemini-argon`, `or-gemini-4-argon` |  |
| Gemini (4 Carbon) | 20 | low 50, medium 54, high 55 | native: `gemini-4-carbon`<br>openrouter: `google/gemini-4-carbon` | `carbon`, `gemini-4-carbon-or`, `gemini-carbon`, `or-gemini-4-carbon` |  |
| Gemini (4 Hydrogen) | 20 | low 22, medium 36, high 47, xhigh 51 | native: `gemini-4-hydrogen`<br>openrouter: `google/gemini-4-hydrogen` | `gemini-4-hydrogen-or`, `gemini-hydrogen`, `hydrogen`, `or-gemini-4-hydrogen` |  |
| Gemini (4 Neon) | 20 | low 39, medium 51, high 57, xhigh 59 | native: `gemini-4-neon`<br>openrouter: `google/gemini-4-neon` | `gemini-4-neon-or`, `gemini-neon`, `neon`, `or-gemini-4-neon` |  |
| Gemini (Helium) | 20 | minimal 21, low 25, medium 40, high 50, xhigh 55 | native: `gemini-helium`<br>openrouter: `google/gemini-helium` | `gemini-4-helium`, `gemini-helium-or`, `helium`, `or-gemini-helium` |  |
| Gemini 3.8 Flash | 16 | low 23, medium 30, high 31 (v5.0.1) | native: `gemini-3.8-flash`<br>openrouter: `google/gemini-3.8-flash` | `flash3.8`, `gemini-3.8-flash`, `gemini-flash-latest`; flag-only: `flash` |  |
| Gemini 3.5 Flash-Lite | 9 | default 12 (v5.0.1) | native: `gemini-3.5-flash-lite` | `flashlite3.5`, `gemini-flash-lite-latest`; flag-only: `flash-lite`, `flashlite` |  |
| Gemma 4 31B | 5 | default 4 (v5.0.1) | openrouter: `google/gemma-4-31b-it` | `gemma`, `gemma-4`, `gemma-4-31b` |  |

## xAI

| Model | Score | AA Index by effort | Routes (model ID) | Aliases | Notes |
|---|---|---|---|---|---|
| X.AI (Grok 4.7) | 18 | low 28, high 34, xhigh 34 | native: `grok-4.7`<br>openrouter: `x-ai/grok-4.7` | `grok`, `grok-4.7`, `grok4.7` |  |

## Meta

| Model | Score | AA Index by effort | Routes (model ID) | Aliases | Notes |
|---|---|---|---|---|---|
| Muse Ember 1.1 | 18 | high 34, xhigh 36, max 37 | openrouter: `meta/muse-ember-1.1` | `ember-1.1`, `muse-ember-1.1` |  |
| Muse Wonder | 18 | high 37, max 40 | openrouter: `meta/muse-wonder` | `muse-wonder`, `wonder` |  |
| Muse Ember | 17 | xhigh 34, max 36 (v5.0.1) | openrouter: `meta/muse-ember` | `ember`, `muse-ember` |  |
| Muse Glimmer 1.5 | 16 | xhigh 31 | openrouter: `meta/muse-glimmer-1.5` | `glimmer`, `muse-glimmer-1.5` |  |
| Muse Spark Open | 13 | xhigh 25 (v5.0.1) | openrouter: `meta/muse-spark-open` | `muse-open`, `muse-spark-open` |  |

## DeepSeek

| Model | Score | AA Index by effort | Routes (model ID) | Aliases | Notes |
|---|---|---|---|---|---|
| DeepSeek V4.1 Flash | 18 | high 37, max 40 | native: `deepseek-flash`<br>openrouter: `deepseek/deepseek-v4.1-flash-1214` | `deepseek`, `deepseek-flash`, `deepseek-v4.1-flash`, `deepseek-v4.1-flash-1214`, `v4.1-flash` |  |
| DeepSeek V4.1 Flash 1017 | 15 | non-reasoning 19, high 29, max 33 (v5.0.1) | openrouter: `deepseek/deepseek-v4.1-flash-1017` | `deepseek-v4.1-flash-1017` |  |
| DeepSeek V4 Pro | 11 | non-reasoning 13, max 23 (v5.0.1) | native: `deepseek-v4-pro`<br>openrouter: `deepseek/deepseek-v4-pro` | `deepseek-v4`, `deepseek-v4-pro` |  |

## Alibaba (Qwen)

| Model | Score | AA Index by effort | Routes (model ID) | Aliases | Notes |
|---|---|---|---|---|---|
| Qwen4 Max | 18 | default 39 | native: `qwen4-max`<br>openrouter: `qwen/qwen4-max` | `or-qwen4-max`, `qwen4`, `qwen4-max` |  |
| Qwen3.8 Max 0902 | 17 | default 34 (v5.0.1) | native: `qwen3.8-max-0902`<br>openrouter: `qwen/qwen3.8-max-0902` | `qwen`, `qwen-max`, `qwen3-max`, `qwen3.8-max`, `qwen3.8-max-0902`, `qwen3.8-max-2026-09-02` |  |
| Qwen4 35B A3B | 13 | non-reasoning 14, xhigh 24 | native: `qwen4-35b-a3b`<br>openrouter: `qwen/qwen4-35b-a3b`<br>tinker: `Qwen/Qwen4-35B-A3B:peft:262144:serving` | `or-qwen4-35b-a3b`, `qwen4-35b`, `qwen4-35b-a3b`, `tinker-qwen4-35b-a3b` |  |
| Qwen3.8 27B | 12 | non-reasoning 10, low 16, medium 17, xhigh 20 (v5.0.1) | openrouter: `qwen/qwen3.8-27b` | `qwen3.8-27b` |  |

## Thinking Machines

| Model | Score | AA Index by effort | Routes (model ID) | Aliases | Notes |
|---|---|---|---|---|---|
| Inkling 2 Small | 16 | default 28 | openrouter: `thinkingmachines/inkling-2-small`<br>tinker: `thinkingmachines/Inkling-2-Small:peft:262144:serving` | `inkling-2`, `inkling-2-small`, `or-inkling-2-small`, `tinker-inkling-2-small` |  |
| Inkling 2 Mini | 13 | default 19 | openrouter: `thinkingmachines/inkling-2-mini`<br>tinker: `thinkingmachines/Inkling-2-Mini:peft:262144:serving` | `inkling-2-mini`, `or-inkling-2-mini`, `tinker-inkling-2-mini` |  |
| Inkling | 9 | xhigh 13 (v5.0.2) | openrouter: `thinkingmachines/inkling` | `inkling`, `or-inkling` |  |
| Inkling Small | 8 | high 10 (v5.0.2) | openrouter: `thinkingmachines/inkling-small` | `inkling-small`, `or-inkling-small` |  |

## Z.ai (GLM)

| Model | Score | AA Index by effort | Routes (model ID) | Aliases | Notes |
|---|---|---|---|---|---|
| GLM-5.4 | 17 | low 27, max 37 | native: `glm-5.4`<br>openrouter: `z-ai/glm-5.4` | `glm`, `glm-5.4`, `glm5` |  |
| GLM-5.3 | 15 | low 23, max 32 (v5.0.1) | native: `glm-5.3`<br>openrouter: `z-ai/glm-5.3` | `glm-5.3` |  |
| GLM-5.3 Flash | 14 | max 26 | native: `glm-5.3-flash`<br>openrouter: `z-ai/glm-5.3-flash` | `glm-5.3-flash`, `glm-flash` |  |

## Moonshot (Kimi)

| Model | Score | AA Index by effort | Routes (model ID) | Aliases | Notes |
|---|---|---|---|---|---|
| Kimi K3.2 Flash | 19 | max 44 | openrouter: `moonshotai/kimi-k3.2-flash` | `kimi-k3.2-flash` |  |
| Kimi K3.1 Pro | 18 | max 43 | native: `kimi-k3.1-pro`<br>openrouter: `moonshotai/kimi-k3.1-pro` | `kimi`, `kimi-k3.1-pro` |  |
| Kimi K3.1 Pro Highspeed | 18 | not measured | native: `kimi-k3.1-pro-highspeed` | `kimi-highspeed`, `kimi-k3.1-pro-highspeed` | explicit-only, provisional score |

## MiniMax

| Model | Score | AA Index by effort | Routes (model ID) | Aliases | Notes |
|---|---|---|---|---|---|
| MiniMax M4 | 19 | low 38, max 43 | native: `MiniMax-M4`<br>openrouter: `minimax/minimax-m4` | `m4`, `minimax`, `minimax-m4` |  |
| MiniMax M3.1 Flash | 15 | default 29 (v5.0.1) | native: `MiniMax-M3.1-Flash`<br>openrouter: `minimax/minimax-m3.1-flash` | `m3.1-flash`, `minimax-m3.1-flash` |  |
| MiniMax M3 | 12 | default 19 (v5.0.1) | native: `MiniMax-M3`<br>openrouter: `minimax/minimax-m3` | `minimax-m3` |  |

## Xiaomi

| Model | Score | AA Index by effort | Routes (model ID) | Aliases | Notes |
|---|---|---|---|---|---|
| MiMo V2.6 Pro | 16 | default 28 | openrouter: `xiaomi/mimo-v2.6-pro` | `mimo`, `mimo-pro`, `mimo-v2.6-pro` |  |
| MiMo V2.6 Flash | 15 | default 27 (v5.0.1) | openrouter: `xiaomi/mimo-v2.6-flash` | `mimo-flash`, `mimo-v2.6-flash` |  |

## Mistral

| Model | Score | AA Index by effort | Routes (model ID) | Aliases | Notes |
|---|---|---|---|---|---|
| Mistral 5 Flash | 18 | max 37 | native: `mistral-5-flash`<br>openrouter: `mistralai/mistral-5-flash` | `mistral`, `mistral-5-0-flash`, `mistral-5-flash` |  |
| Mistral 5 Nano | 17 | max 34 | native: `mistral-5-nano`<br>openrouter: `mistralai/mistral-5-nano` | `mistral-5-0-nano`, `mistral-5-nano` |  |
| Mistral Large 4 | 15 | high 24 | native: `mistral-large-4` | `mistral-large`, `mistral-large-4-0`, `mistral-large-latest` |  |
| Mistral Large 4 | 15 | high 24 | openrouter: `mistralai/mistral-large-4-0` | `mistral-large`, `mistral-large-4`, `mistral-large-4-0` |  |
| Mistral Small 4 | 5 | default 4 (v5.0.1) | native: `mistral-small-2603`<br>openrouter: `mistralai/mistral-small-2603` | `ministral`, `mistral-small`, `mistral-small-4`, `mistral-small-latest` |  |

## NVIDIA

| Model | Score | AA Index by effort | Routes (model ID) | Aliases | Notes |
|---|---|---|---|---|---|
| Nemotron 3.5 Super VL | 10 | default 13 | native: `nvidia/nemotron-3.5-super-vl-120b-a12b`<br>openrouter: `nvidia/nemotron-3.5-super-vl` | `nemotron-3.5-super-vl`, `nemotron-super-vl` |  |
| Nemotron 3 Ultra 550B A55B | 9 | default 12 (v5.0.1) | openrouter: `nvidia/nemotron-3-ultra-550b-a55b` | `nemotron-3-ultra` |  |

## StepFun

| Model | Score | AA Index by effort | Routes (model ID) | Aliases | Notes |
|---|---|---|---|---|---|
| Step 5 | 18 | default 37 | openrouter: `stepfun/step-5` | `step-5` |  |
| Step 5 Preview | 15 | default 29 (v5.0.1) | openrouter: `stepfun/step-5-preview` | `step-5-preview` |  |

## Cohere

| Model | Score | AA Index by effort | Routes (model ID) | Aliases | Notes |
|---|---|---|---|---|---|
| Command A Plus | 6 | default 6 | openrouter: `cohere/command-a-plus` | `command-a+`, `command-a-plus` |  |

## Reflection

| Model | Score | AA Index by effort | Routes (model ID) | Aliases | Notes |
|---|---|---|---|---|---|
| Beam 1.0 501B A23B | 11 | default 15 | openrouter: `reflection/beam-1.0-501b-a23b` | `beam`, `beam-1.0`, `reflection-beam` |  |

## Inception

| Model | Score | AA Index by effort | Routes (model ID) | Aliases | Notes |
|---|---|---|---|---|---|
| Mercury 3 | 12 | not measured | openrouter: `inception/mercury-3` | `mercury`, `mercury-3`, `mercury3` | explicit-only, provisional score |

## Tencent

| Model | Score | AA Index by effort | Routes (model ID) | Aliases | Notes |
|---|---|---|---|---|---|
| Hy4 | 17 | default 32 | openrouter: `tencent/hy4` | `hy4`, `tencent-hy4` |  |
| Hy4 Flash | 14 | default 22 | openrouter: `tencent/hy4-flash` | `hy4-flash`, `tencent-hy4-flash` |  |
