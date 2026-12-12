# Endpoint profiles: local, LAN and cloud model servers

Endpoint profiles let PAL call model servers directly. Each server is one named endpoint with its own address,
credential and exact model IDs. Use them for:

- local engines on this machine: Ollama, LM Studio, llama.cpp, MLX (``mlx_lm.server``), oMLX, Splash, vLLM, SGLang;
- engines on other machines on your LAN;
- cloud endpoints: Azure AI Foundry deployments, Azure Machine Learning online endpoints, Amazon Bedrock and
  SageMaker endpoints.

The single ``CUSTOM_API_URL`` setting still works as before. Use profiles when you need more than one server, a
LAN server, or a cloud endpoint. For the models and the tested routes, see [model_routes.md](model_routes.md).

## Rules that always apply

- **One model name, one endpoint.** PAL never sends a request to another endpoint, region, account or provider
  when a call fails. The error names the endpoint and the cause.
- **Exact model IDs.** PAL sends ``served_id`` exactly as written: case, slashes, colon tags and every other
  character stay.
- **Own credential per endpoint.** Each endpoint reads its secret from the environment variable that its own
  profile names, at request time.
- **No automatic actions.** Nothing here downloads a model, starts a server, opens a firewall port or creates cloud
  resources.
- **Opt-in for auto mode.** A profile model is not in auto mode unless its entry sets ``"auto_selectable": true``.
- **No invented prices.** A local model has no price unless you set one.

## Turn profiles on

1. Copy [conf/endpoints.example.json](../conf/endpoints.example.json) to a private location, for example
   ``~/.config/pal/endpoints.json``. Keep it outside the repository: it can contain private host names.
2. Keep the endpoints that you run. Replace the placeholders.
3. Set ``ENDPOINTS_CONFIG_PATH`` in PAL's environment (``.env`` or the MCP server configuration).
4. Restart the MCP client. PAL reads the file at start.

If the file has an error, PAL logs one line that names the endpoint and the field, and disables only the
endpoint profiles. The other providers stay available.

## Model names

PAL names a profile model ``<endpoint>/<served_id>``, for example ``mac-llamacpp/Qwen4-35B-A3B-UD-Q4_K_M``.

- Set ``model_name`` in the entry to use another name. A name with a slash must start with ``<endpoint>/``.
- Add ``aliases`` for short names. An alias must be unique in the file.
- An endpoint name must not be the vendor prefix of another route (for example ``qwen`` or ``openai``).
- OpenRouter refuses every name that starts with a configured endpoint name, so a local model name never goes
  to a hosted route.

## Endpoint fields

| Field | Required | Meaning |
|---|---|---|
| ``name`` | yes | Unique name: letters, digits, ``.``, ``_``, ``-``. |
| ``engine`` | yes | ``ollama``, ``lmstudio``, ``llamacpp``, ``mlx``, ``omlx``, ``splash``, ``vllm``, ``sglang``, ``openai-compatible``, ``azure-foundry``, ``azure-ml``, ``bedrock``, ``bedrock-openai``, ``sagemaker``. |
| ``base_url`` | HTTP engines | The OpenAI-compatible base URL, usually ending in ``/v1``. |
| ``auth`` | no | See [Authentication](#authentication). Default: none (HTTP), ``aws`` (Bedrock, SageMaker). |
| ``headers`` | no | Static, non-secret headers, for example ``azureml-model-deployment``. Credential headers are refused here. |
| ``stream`` | no | Default true. See [Streaming and timeouts](#streaming-and-timeouts). |
| ``stream_usage`` | no | Default true: ask for token usage in the last chunk. Set false for a server that rejects ``stream_options``. |
| ``connect_timeout_s`` | no | Default 10. Time to open a connection. |
| ``idle_timeout_s`` | no | Default 300. Longest silence between two chunks (or the whole answer when ``stream`` is false). |
| ``max_attempts`` | no | Default 2. Attempts for errors that a retry can fix; a stream that stopped after output is never retried. |
| ``region``, ``profile`` | AWS | AWS region (required) and the named credential profile (optional). |
| ``endpoint_name`` | SageMaker | The SageMaker endpoint name. |
| ``inference_component``, ``target_variant`` | no | SageMaker routing. |
| ``models`` | yes | One or more model entries. |

## Model entry fields

| Field | Required | Meaning |
|---|---|---|
| ``served_id`` | yes | The exact ID that the server reports (``GET <base_url>/models``), a deployment name, or a Bedrock model ID. |
| ``context_window`` | yes | The context that this server is configured with. It can be smaller than the model's native window. |
| ``max_output_tokens`` | yes | The output limit that PAL allows for this route. |
| ``family``, ``quantization``, ``artifact``, ``runtime`` | no | Route identity. PAL shows them in responses and in the smoke output. |
| ``effort_levels`` | no | The reasoning-effort levels that this route accepts. Declare only levels that a live call confirmed. |
| ``effort_param`` | no | Default ``reasoning_effort`` (top level). A dotted path such as ``chat_template_kwargs.reasoning_effort`` puts the level there. ``""`` sends no effort. |
| ``effort_wire_values`` | no | Map a PAL level to the server's name, for example ``{"none": "off"}``. |
| ``thinking_off_params`` | no | Fields sent instead of the effort for level ``none``, for example ``{"enable_thinking": false}``. |
| ``reasoning_parser`` | no | ``think-tags`` (default) moves a leading ``<think>`` block out of the answer. ``inkling-channels`` splits Inkling 2's raw channel tokens. |
| Other capability fields | no | ``supports_images``, ``supports_function_calling``, ``aliases``, ``intelligence_score``, ``auto_selectable`` and the other fields of ``conf/custom_models.json``. |

## Authentication

| ``auth.type`` | Fields | What PAL sends |
|---|---|---|
| ``none`` | | No credential. PAL also removes the OpenAI SDK's placeholder bearer header. |
| ``bearer`` | ``env`` | ``Authorization: Bearer <value of env>``. |
| ``api-key`` | ``env``, ``header`` (default ``api-key``) | ``<header>: <value of env>``, and no Authorization header. |
| ``entra`` | ``scope`` | A Microsoft Entra token from ``DefaultAzureCredential`` (``az login``, managed identity). Needs ``azure-identity``. |
| ``aws`` | (endpoint ``region``, ``profile``) | SigV4 signing through ``boto3`` and the AWS credential chain. Needs ``boto3``. |

- ``env`` is the NAME of an environment variable, never the secret. A missing variable gives an error that names
  the variable, and PAL sends no request.
- Each endpoint reads only its own variable.

## Streaming and timeouts

- With ``stream`` on, PAL asks the server to stream and joins the chunks into one answer. The idle timeout then
  limits the silence between chunks, not the whole generation, so a long local answer does not time out while
  tokens still arrive.
- If the connection drops after output started, PAL stops at once and reports how many chunks arrived. It does
  not retry, because a retry would run the whole generation again.
- If the stream ends without a finish reason, PAL reports that too.
- A client cancel stops the stream between two chunks.
- When the output limit stops a model before it writes any answer, PAL reports the reasoning size and the limit
  instead of an empty answer. It does not retry.

Measured on 2026-12-11 (this Mac, same host): a closed port fails in about 1 second with ``max_attempts: 2``, and a
dropped stream fails in under 1.3 seconds. See [model_routes.md](model_routes.md).

## Same-host and LAN setup per engine

Two placements are supported:

- **Same host:** PAL and the server run on the same machine; ``base_url`` uses ``127.0.0.1``.
- **LAN host:** the server runs on another machine; ``base_url`` uses that machine's LAN address or name and port.
  The PAL host does not need the engine or the model files. The model files stay on the server.

> **Caution:** A LAN server accepts requests from every machine that can reach its port. Use the engine's API key
> where it has one, or limit the port with the server machine's firewall. PAL never opens a port or changes a
> firewall.

| Engine | Start the server (same host) | Listen on the LAN | API key | Served ID |
|---|---|---|---|---|
| llama.cpp | ``llama-server -m MODEL.gguf --mmproj MMPROJ.gguf --jinja -c 65536 --port 8081 --alias NAME`` | ``--host 0.0.0.0`` | ``--api-key`` or ``--api-key-file`` | the ``--alias`` value |
| LM Studio | ``lms load MODEL --identifier NAME --context-length 65536``, then ``lms server start --port 1234`` | turn on "Serve on Local Network" in the app's Developer settings | the app's server authentication setting | the ``--identifier`` value |
| Ollama | ``ollama serve`` (port 11434), ``ollama pull TAG`` | ``OLLAMA_HOST=0.0.0.0:11434 ollama serve`` | none: use a firewall or a reverse proxy | the tag, for example ``qwen4:35b-a3b`` |
| MLX | ``mlx_lm.server --model DIR_OR_REPO --port 8080`` | ``--host 0.0.0.0`` (the server warns that it has only basic security) | none | the ``--model`` value (a path when you give a path) |
| oMLX | ``omlx serve --model-dir DIR --port 8000`` | ``--host 0.0.0.0`` | ``--api-key`` | the subfolder name |
| Splash | ``splash serve --model local/NAME --model-dir FILE.gguf --mmproj MMPROJ.gguf --port 8090`` | ``--host 0.0.0.0``, plus ``--allowed-host NAME`` for each host name that clients use | ``SPLASH_API_KEY`` (or ``--api-key``) | the ``--model`` value |
| vLLM / SGLang | ``vllm serve REPO ...`` | ``--host 0.0.0.0`` | ``--api-key`` | ``--served-model-name`` or the repository ID |

Engine notes from the 2026-12-11 tests:

- **llama.cpp b13171:** the top-level ``reasoning_effort`` works (``none`` turns Qwen4 thinking off). Do not send
  ``chat_template_kwargs.reasoning_effort: "off"``: the server sets its own thinking switch, and the template
  fails with HTTP 500.
- **LM Studio 0.4.31:** ``reasoning_effort`` accepts ``none`` to ``xhigh``; ``max`` and ``off`` return HTTP 400. A GGUF's
  vision projector (``mmproj-*.gguf``) must be in the same folder as the model file, or images are refused.
- **Splash 1.8.0:** for local files, download the family's DFlash2 draft first (for example
  ``hf download incoai/Qwen4-35B-A3B-DFlash2``); Splash does not contact the Hub for a local model.
- **oMLX:** the CLI saves its start options (port, model folder, API key) into ``~/.omlx/settings.json``, the same
  file that the oMLX app uses. Note your app settings before you run ``omlx serve`` by hand.
- **MLX:** neither model runs on release mlx-lm 0.32.2 or mlx-vlm 0.8.4. The mlx-community conversions name the
  pull request that they need:
  - Qwen4-35B-A3B: ml-explore/mlx-lm PR #2141. Its server ignores the top-level ``reasoning_effort``. Use
    ``"effort_param": "chat_template_kwargs.reasoning_effort"`` and
    ``"thinking_off_params": {"chat_template_kwargs": {"enable_thinking": false}}``.
  - Inkling 2 Mini: PR #2086. That server returns Inkling's raw channel tokens, so set
    ``"reasoning_parser": "inkling-channels"``. It does not parse tool calls.

## Azure

### Azure AI Foundry (Foundry Models)

- ``engine``: ``azure-foundry``.
- ``base_url``: ``https://<resource>.openai.azure.com/openai/v1`` (the OpenAI v1 route; no ``api-version``).
- ``served_id``: the deployment name.
- ``auth``: ``{"type": "api-key", "env": "AZURE_FOUNDRY_API_KEY"}``, or ``{"type": "entra", "scope": "https://cognitiveservices.azure.com/.default"}``.
- This route is separate from ``AZURE_OPENAI_*`` (Azure OpenAI deployments) and from Claude on Foundry; all three
  can run together.

On 2026-12-11, Foundry sold no Qwen4 or Inkling model. See [model_routes.md](model_routes.md).

### Azure Machine Learning online endpoint

- ``engine``: ``azure-ml``.
- Deploy an OpenAI-compatible container (for example vLLM) as a managed online endpoint. Set the deployment's
  ``scoring_route`` to the container's ``/v1/chat/completions`` path.
- ``base_url``: the endpoint's scoring URI without the final ``/chat/completions`` (``az ml online-endpoint show``
  gives the URI).
- ``auth`` for the endpoint's mode:
  - key mode: ``{"type": "bearer", "env": "AZUREML_ENDPOINT_KEY"}``;
  - Microsoft Entra mode (``aad_token``): ``{"type": "entra", "scope": "https://ml.azure.com/.default"}``;
  - Azure ML token mode (``aml_token``): ``{"type": "bearer", "env": "..."}``, and refresh the token yourself.
- ``headers``: ``{"azureml-model-deployment": "<deployment>"}`` sends every request to one deployment.

## AWS

### Amazon Bedrock

- ``engine``: ``bedrock`` (Converse and ConverseStream, SigV4) with ``region`` and an optional ``profile``.
- ``served_id``: the model ID, inference profile ID or ARN, exactly as Bedrock lists it.
- Reasoning fields are model-specific: ``effort_param`` puts the level into ``additionalModelRequestFields`` at
  that path. Declare it only after a live call.
- ``engine`` ``bedrock-openai`` uses Bedrock's OpenAI-compatible route instead:
  ``base_url`` ``https://bedrock-runtime.<region>.amazonaws.com/openai/v1`` with
  ``{"type": "bearer", "env": "AWS_BEARER_TOKEN_BEDROCK"}`` (a Bedrock API key).
- Install ``boto3`` in PAL's environment for the ``bedrock`` and ``sagemaker`` engines. Other routes do not need it.

### Amazon SageMaker

- ``engine``: ``sagemaker`` with ``region``, ``endpoint_name``, and optional ``profile``, ``inference_component``,
  ``target_variant``.
- PAL sends an OpenAI Chat Completions JSON body through ``InvokeEndpoint`` (or
  ``InvokeEndpointWithResponseStream``). This is the contract of the Hugging Face vLLM container for SageMaker. A
  container with another contract does not work.
- ``served_id``: the model name inside the container, for example ``Qwen/Qwen4-35B-A3B-FP8``.

## Restrictions

``ENDPOINTS_ALLOWED_MODELS`` and ``ENDPOINTS_DISALLOWED_MODELS`` take PAL model names or aliases, like the
other providers.

## Check a route

Run the smoke script with PAL's environment. It uses the same provider code as a PAL tool call, sends only
fixed synthetic prompts, and prints JSON without host names, addresses or credentials:

```bash
ENDPOINTS_CONFIG_PATH=~/.config/pal/endpoints.json \
  python scripts/route_smoke.py mac-llamacpp/Qwen4-35B-A3B-UD-Q4_K_M \
  --checks text,effort,image,tools,unreachable,drop,auth --topology same-host
```

For a LAN server, run it on the PAL host with ``--topology lan``.
