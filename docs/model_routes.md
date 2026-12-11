# Qwen4 and Inkling: models, routes and test status

This page records which Qwen4 and Inkling routes PAL supports and what was tested. It covers tickets #64
(Qwen4), #65 (Azure), #66 (AWS), #67 (local engines) and #69 (Inkling).

- **Read and test date:** 2026-12-11, unless a row says otherwise.
- **Test machine:** Apple M3 Max, 96 GB, macOS 27.2.1. PAL ran from this branch.
- **Status words:**
  - **tested:** a real request through PAL's own provider code (``scripts/route_smoke.py``) passed;
  - **failed:** the same test ran and failed (the row says how);
  - **blocked:** the route cannot work now, with the evidence;
  - **untested:** the route is implemented, but no live test ran (the row says why).
- Mocked unit tests cover every route in addition (``tests/test_endpoint_profiles.py``,
  ``tests/test_qwen4_inkling_catalog.py``). A mock is not a "tested" route on this page.

## Models

| Model | Kind | Official artifacts (revision) | License | Size | Native context |
|---|---|---|---|---|---|
| Qwen4 Max | hosted only, no weights | none | proprietary | not published | 1M |
| Qwen4-35B-A3B | open weights | ``Qwen/Qwen4-35B-A3B`` (c93e56b), ``Qwen/Qwen4-35B-A3B-FP8`` (96ea0a8) | Apache-2.0 | about 35B MoE parameters, about 3.8B active, plus about 20.5B per-layer n-gram embedding parameters (56.8B stored) | 1,048,576 |
| Inkling | open weights | ``thinkingmachines/Inkling`` (828496e), ``-NVFP4`` (42a75a9) | Apache-2.0 | 952B stored parameters | 1M |
| Inkling Small | open weights | ``thinkingmachines/Inkling-Small`` (8cc5877), ``-NVFP4`` (b6a9953) | Apache-2.0 | 266B stored parameters | 512K on OpenRouter |
| Inkling 2 Small | open weights | ``thinkingmachines/Inkling-2-Small`` (885d78b), ``-MXFP8`` (14f2cb2) | Apache-2.0 | 594B MoE, 17B active | 1M |
| Inkling 2 Mini | open weights | ``thinkingmachines/Inkling-2-Mini`` (fcd43a4) | Apache-2.0 | 26.4B; 3.4B active weights | 1M |

- **The Qwen4 collection has only the 35B-A3B checkpoint and its FP8 artifact.** FP8 is a quantization of the same
  model, not another size. Qwen4 Max has no downloadable weights, so no self-hosted route exists for it.
- **Inkling 2 Mini, 3.4B or 5.4B active:** both numbers are correct. The model card says 3.4B active weights, and
  "each extra pass through the looped layers adds about 1.0B effective active parameters". The middle 12 of 24
  layers run three times, so a token uses about 5.4B effective active parameters. The config confirms the loop
  (``loop_config``: layers 6-17, ``num_passes`` 3).
- **Not in scope:** ``thinkingmachines/TML-d24-varloop-research`` (research-only; no alias), and Looped-Qwen4
  (#68, cancelled).
- **Sources:** the Hugging Face API for each repository, the Qwen4 and Inkling 2 Mini model cards, the Qwen Cloud
  model page, the Hugging Face Qwen4 launch post, and the OpenRouter models API.

## Hosted routes

| Model | Route | PAL model name (aliases) | Status |
|---|---|---|---|
| Qwen4 Max | OpenRouter | ``qwen/qwen4-max`` (``qwen4-max``, ``qwen4``, ``or-qwen4-max``) | tested: text, effort none to max, image |
| Qwen4-35B-A3B | OpenRouter | ``qwen/qwen4-35b-a3b`` (``qwen4-35b-a3b``, ``qwen4-35b``, ``or-qwen4-35b-a3b``) | tested: text, effort none to max, image |
| Inkling | OpenRouter | ``thinkingmachines/inkling`` (``inkling``, ``or-inkling``) | tested: text, effort none to max, image |
| Inkling Small | OpenRouter | ``thinkingmachines/inkling-small`` (``inkling-small``, ``or-inkling-small``) | tested: text, effort none to max, image |
| Inkling 2 Small | OpenRouter | ``thinkingmachines/inkling-2-small`` (``inkling-2-small``, ``inkling-2``, ``or-inkling-2-small``) | tested: text, effort minimal to max, image; ``none`` returns HTTP 400 (reasoning is mandatory) |
| Inkling 2 Mini | OpenRouter | ``thinkingmachines/inkling-2-mini`` (``inkling-2-mini``, ``or-inkling-2-mini``) | tested: text, effort none to max, image |
| Qwen4 Max | DashScope / Qwen Cloud | ``qwen4-max`` (``qwen4``) | untested: no DashScope key |
| Qwen4-35B-A3B | DashScope / Qwen Cloud | ``qwen4-35b-a3b`` (``qwen4-35b``) | untested: no DashScope key |
| Inkling 2 Small | Tinker serving | ``thinkingmachines/Inkling-2-Small:peft:262144:serving`` (``inkling-2-small``, ``inkling-2``, ``tinker-inkling-2-small``) | untested: no Tinker key |
| Inkling 2 Mini | Tinker serving | ``thinkingmachines/Inkling-2-Mini:peft:262144:serving`` (``inkling-2-mini``, ``tinker-inkling-2-mini``) | untested: no Tinker key |
| Qwen4-35B-A3B | Tinker serving | ``Qwen/Qwen4-35B-A3B:peft:262144:serving`` (``tinker-qwen4-35b-a3b``) | untested: no Tinker key |
| Inkling, Inkling Small | Tinker serving | none | blocked: not in Tinker's serving table (``serverless.json``) |

- **OpenRouter effort:** OpenRouter accepted every level in a direct probe. ``none`` gave 0 reasoning tokens on
  every model except Inkling 2 Small. The conf entries declare the confirmed levels.
- **OpenRouter variants:** ``:tee`` and ``:batch`` are separate routes. PAL does not list them.
- **When a native key is set,** the bare alias goes to the native route, because native providers rank before
  OpenRouter. The ``or-…`` aliases always mean OpenRouter, and the ``tinker-…`` aliases always mean Tinker.
- **Native thinking controls (documented, not yet sent):**
  - DashScope: ``enable_thinking`` switches thinking; ``reasoning_effort`` or ``thinking_budget`` sets the
    amount; do not send the two amount controls together.
  - Tinker: Inkling 2 accepts ``none`` to ``max`` (``none`` does not turn reasoning off); Qwen4-35B-A3B accepts
    ``low``, ``high``, ``xhigh``.
  - The native entries declare no ``effort_levels`` until a live call confirms them, so the server default applies.
- **Base URLs:**
  - DashScope: the default is ``https://dashscope-intl.aliyuncs.com/compatible-mode/v1``.
    ``DASHSCOPE_BASE_URL`` selects Qwen Cloud (``https://ap-southeast-1.maas.qwencloudapi.com/compatible-mode/v1``)
    or a Model Studio workspace URL. Use a key from the same region.
  - Tinker: ``https://serving.thinkingmachines.dev/prod/oai/api/v1``; ``TINKER_BASE_URL`` overrides it.
- **Tinker fine-tunes:** add a conf entry with ``serving_id`` and ``checkpoint_env`` (the variable that holds the
  ``tinker://`` path). PAL refuses a checkpoint path in a model name, so the path stays out of logs. Base
  inference never starts a training session.

## Cloud deployment routes

| Route | Qwen4 Max | Qwen4-35B-A3B | Inkling, Inkling Small | Inkling 2 Small | Inkling 2 Mini |
|---|---|---|---|---|---|
| Azure AI Foundry, managed model | blocked: not listed | blocked: not listed | blocked: not listed | blocked: not listed | blocked: not listed |
| Azure Machine Learning, your container | blocked: no weights | untested: recipe below | untested: needs multi-GPU nodes | untested: needs multi-GPU nodes | untested: recipe below |
| Amazon Bedrock, managed model | blocked: not listed | blocked: not listed | blocked: not listed | blocked: not listed | blocked: not listed |
| Amazon Bedrock, Custom Model Import | blocked: no weights | blocked: architecture not supported | blocked: architecture not supported | blocked: architecture not supported | blocked: architecture not supported |
| Amazon SageMaker, your endpoint | blocked: no weights | untested: published recipe below | untested: needs multi-GPU nodes | untested: needs multi-GPU nodes | untested: recipe below |

- **Azure Foundry evidence:** "Foundry Models sold directly by Azure" lists Qwen3-32B, Qwen3.6-35B-A3B and
  Qwen3.8-27B, and no Qwen4 or Inkling model; the partner-model page lists none either (read 2026-12-11). A region
  can differ, so check the Foundry catalog for yours.
- **Bedrock evidence:** the Qwen model-card page and the API-compatibility table list only Qwen3 models; no Inkling
  model is listed. Custom Model Import supports Qwen architectures up to ``Qwen3ForCausalLM`` and
  ``Qwen3MoeForCausalLM``. ``Qwen4MoeForConditionalGeneration``, ``InklingForConditionalGeneration``,
  ``Inkling2ForConditionalGeneration`` and ``Inkling2LoopForConditionalGeneration`` are not in that list.
- **"untested"** means: the PAL adapter works in mocked tests, but no endpoint was deployed. Deploying creates
  GPU charges, so it is a separate decision. When you deploy one, add a profile and run the smoke script.

### SageMaker recipe for Qwen4-35B-A3B (from the Hugging Face launch post)

- **Image:** ``public.ecr.aws/huggingface/huggingface/hubcap:vllm-qwen4``. SageMaker pulls only from a private
  ECR repository, so create an ECR pull-through cache rule for ECR Public and cache the image in your account.
- **Before you deploy, pin the image digest** (``aws ecr describe-images``). The tag can move.
- **Instance:** ``ml.p5.4xlarge`` (1 × H100 80 GB), with ``ContainerStartupHealthCheckTimeoutInSeconds`` 1800.
- **Environment:**
  - ``SM_VLLM_MODEL=Qwen/Qwen4-35B-A3B-FP8``, ``SM_VLLM_TRUST_REMOTE_CODE=true``, ``SM_VLLM_MAX_MODEL_LEN=auto``;
  - ``SM_VLLM_KV_CACHE_DTYPE=nvfp4``;
  - ``SM_VLLM_ENABLE_AUTO_TOOL_CHOICE=true``, ``SM_VLLM_TOOL_CALL_PARSER=qwen4``, ``SM_VLLM_REASONING_PARSER=qwen4``;
  - ``HF_ENABLE_LMCACHE=0``: LMCache does not support Qwen4's hybrid attention layers.
- **PAL profile:** engine ``sagemaker``, ``served_id`` ``Qwen/Qwen4-35B-A3B-FP8`` (see
  [endpoint_profiles.md](endpoint_profiles.md)).

### Azure Machine Learning recipe (vLLM custom container)

- **Qwen4-35B-A3B:**
  - image ``vllm/vllm-openai:qwen4`` (vLLM 0.36.0 or later), pinned by digest;
  - ``vllm serve Qwen/Qwen4-35B-A3B-FP8 --trust-remote-code --max-model-len auto --kv-cache-dtype nvfp4 --enable-auto-tool-choice --tool-call-parser qwen4 --reasoning-parser qwen4``;
  - one H100 80 GB fits the FP8 checkpoint (39.7 GB of GPU-resident weights, plus 20.5 GB of host memory for the
    n-gram embeddings, per the vLLM recipe).
- **Inkling 2 Mini:**
  - vLLM 0.35.0 or later;
  - ``vllm serve thinkingmachines/Inkling-2-Mini --reasoning-parser inkling``, with the ``inkling`` tool-call
    parser for tools.
- **Endpoint:** a managed online endpoint with ``inference_config``: liveness and readiness routes on ``/health``,
  and the scoring route on ``/v1/chat/completions``.
- **PAL profile:** engine ``azure-ml`` (see [endpoint_profiles.md](endpoint_profiles.md)).

### Hardware notes

- **Do not plan the large Inkling models on a laptop.**
  - Inkling 2 Small: 594B parameters; the MXFP8 weights alone are about 600 GB.
  - Inkling: 952B stored parameters.
  - Both need multi-accelerator servers.
- **Measured on the M3 Max (96 GB), 4-bit GGUF:**
  - Qwen4-35B-A3B UD-Q4_K_M: 35.2 GB of files plus a 0.9 GB vision projector; LM Studio reported 33.6 GiB loaded
    with the projector.
  - Inkling 2 Mini UD-Q4_K_M: 16.6 GB of files; 16.1 GiB loaded.

## Local engines (#67)

All local tests ran on the M3 Max with the server on the same machine (``--topology same-host``), through
endpoint profiles, with a 64K context.

- **Checks:**
  - **text:** a short answer, streamed;
  - **effort:** one call per declared level;
  - **image:** a generated red PNG, and the answer must name the color;
  - **tools:** a direct request with one tool, which must come back as a structured ``tool_calls`` entry;
  - **closed port:** the profile with an unused port, about 1.05 s to a clear error (2 attempts);
  - **dropped stream:** a local proxy cuts the connection after the first response bytes; PAL stops at once and
    does not retry;
  - **wrong key:** the server must return HTTP 401, and PAL must report it.

| Engine | Model, artifact | Served ID | Text + stream | Effort | Image | Tools | Failure checks | Status |
|---|---|---|---|---|---|---|---|---|
| llama.cpp b13171 | Qwen4-35B-A3B, ``unsloth/Qwen4-35B-A3B-GGUF`` UD-Q4_K_M + mmproj BF16 | ``Qwen4-35B-A3B-UD-Q4_K_M`` | pass | ``none``, ``low``, ``high``, ``xhigh`` accepted; ``none`` turns thinking off | pass | pass | port pass; drop pass (0.3 s); key pass (401) | tested |
| llama.cpp b13171 | Inkling 2 Mini, ``unsloth/Inkling-2-Mini-GGUF`` UD-Q4_K_M + mmproj BF16 | ``Inkling-2-Mini-UD-Q4_K_M`` | pass | ``none`` to ``max`` accepted; reasoning stays on at ``none`` (as the card says) | pass | pass | port pass; drop pass (0.5 s); key pass (401) | tested |
| LM Studio 0.4.31, llama.cpp runtime 2.86.1 | Qwen4-35B-A3B, same GGUF | ``qwen4-35b-a3b-gguf`` (``lms load --identifier``) | pass | ``none`` to ``xhigh`` accepted (``max``, ``off`` → HTTP 400); ``none`` turns thinking off | pass after the projector was put beside the GGUF | pass | port pass; drop pass (0.4 s); no key auth | tested |
| LM Studio 0.4.31, llama.cpp runtime 2.86.1 | Inkling 2 Mini, same GGUF | ``inkling-2-mini-gguf`` | pass | ``none`` to ``xhigh`` accepted; no visible effect | pass | pass | port pass; drop pass (1.2 s); no key auth | tested |
| Splash 1.8.0 | Qwen4-35B-A3B, same GGUF + ``incoai/Qwen4-35B-A3B-DFlash2`` draft | ``local/qwen4-35b-a3b`` | pass | ``none`` to ``max`` and ``off`` accepted; ``none`` and ``off`` turn thinking off | pass | pass | port pass; drop pass (0.2 s, no finish reason); key pass (401) | tested |
| Splash 1.8.0 | Inkling 2 Mini, same GGUF + ``incoai/Inkling-2-Mini-DFlash2`` draft | ``local/inkling-2-mini`` | pass | ``none`` to ``max`` accepted | pass | pass | port pass; drop pass (0.2 s); key pass (401) | tested |
| MLX: mlx-lm 0.32.3.dev30 (ml-explore/mlx-lm PR #2086 at de9a97b), mlx 0.32.5 | Inkling 2 Mini, ``mlx-community/Inkling-2-Mini-4bit`` | the ``--model`` path | pass, with ``reasoning_parser: inkling-channels`` | no effect; none declared | pass | failed: raw ``<\|content_invoke_tool_json\|>`` tokens, no ``tool_calls`` | port pass; drop pass (0.3 s); no key auth | tested (tools: failed) |
| MLX: mlx-lm (ml-explore/mlx-lm PR #2141 at 9e1accb), mlx 0.32.5 | Qwen4-35B-A3B, ``mlx-community/Qwen4-35B-A3B-4bit`` (text and image; no MTP head) | the ``--model`` path | pass | ``none``, ``low``, ``high``, ``xhigh`` through ``chat_template_kwargs.reasoning_effort``; ``none`` sends ``enable_thinking: false`` (top-level ``reasoning_effort`` has no effect; ``reasoning_effort: "off"`` conflicts with the default ``enable_thinking``) | pass | pass | port pass; drop pass (0.2 s); no key auth | tested |
| MLX: mlx-lm 0.32.2 (release) | Qwen4, Inkling 2 Mini | | | | | | | blocked: no ``qwen4_moe`` or ``inkling2`` model in the release |
| MLX: mlx-vlm 0.8.4 | Inkling 2 Mini, ``mlx-community/Inkling-2-Mini-4bit`` | | | | | | | blocked: "Received 1559 parameters not in model" (the conversion targets mlx-lm PR #2086) |
| MLX: mlx-vlm 0.8.4 | Qwen4-35B-A3B, ``mlx-community/Qwen4-35B-A3B-4bit`` | | | | | | | blocked: "[transpose] Received 5 axes for array with 2 dimensions" (the conversion targets mlx-lm PR #2141) |
| oMLX 0.3.9.dev2 (app bundle CLI) | Inkling 2 Mini, ``mlx-community/Inkling-2-Mini-4bit`` | ``Inkling-2-Mini-4bit`` | failed: HTTP 500 "Model type inkling2_loop not supported" | | | | | blocked |
| oMLX 0.3.9.dev2 (app bundle CLI) | Qwen4-35B-A3B, ``mlx-community/Qwen4-35B-A3B-4bit`` | ``Qwen4-35B-A3B-4bit`` | failed: HTTP 500 "Model type qwen4_moe not supported" | | | | | blocked |
| Ollama 0.40.21 (MLX runner, 262,144 context) | Qwen4-35B-A3B, library tag ``qwen4:35b-a3b`` (8669a5d169d3, NVFP4, 35 GB; needs Ollama 0.40.21) | ``qwen4:35b-a3b`` | pass | ``none`` to ``max`` accepted; ``none`` turns thinking off | pass | pass | port pass; drop pass (0.3 s); no key auth | tested |
| Ollama 0.40.21 (MLX runner, 262,144 context) | Inkling 2 Mini, library tag ``inkling-2-mini:26b-a5b`` (4645c417ab0f, NVFP4, 20 GB; needs 0.40.17) | ``inkling-2-mini:26b-a5b`` | pass | ``none`` to ``max`` accepted; ``none`` hides the reasoning, but the model still reasons | pass | pass | port pass; drop pass (7.8 s, during the model load); no key auth | tested |
| every engine | both models | | | | | | | LAN topology: pending; needs a second machine on the LAN |

- **Do not record a pass from a model listing.** A server can list a model that it cannot run, as oMLX did.
- **Inkling 2 Mini's loop needs runtime support.** llama.cpp b13171, LM Studio's runtime 2.86.1, Splash 1.8.0 and
  the mlx-lm PR #2086 build gave correct answers. mlx-vlm 0.8.4 and oMLX 0.3.9.dev2 did not load it.
- **Follow-ups:**
  - LAN tests for each engine;
  - a released mlx-lm with these models, then the MLX rows again;
  - an mlx-lm release with PRs #2086 (Inkling 2 Mini) and #2141 (Qwen4 images), and an oMLX release on top of it;
  - DashScope, Tinker and cloud endpoints when keys or deployments exist.

## Reproduce a row

1. Start the engine (see [endpoint_profiles.md](endpoint_profiles.md)).
2. Add a profile with the served ID that ``GET <base_url>/models`` reports.
3. Run the smoke script:

   ```bash
   ENDPOINTS_CONFIG_PATH=~/.config/pal/endpoints.json \
     python scripts/route_smoke.py <endpoint>/<served_id> \
     --checks text,effort,image,tools,unreachable,drop,auth --topology same-host
   ```

4. For a hosted route, give the PAL model name, for example ``python scripts/route_smoke.py qwen/qwen4-max --checks text,effort,image``.
