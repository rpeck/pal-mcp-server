# Clink Tool - CLI-to-CLI Bridge

**Spawn AI subagents, connect external CLIs, orchestrate isolated contexts – all without leaving your session**

The `clink` tool transforms your CLI into a multi-agent orchestrator. Launch isolated Codex instances from _within_ Codex, delegate to Gemini's 1M context, or run specialized Claude agents—all while preserving conversation continuity. Instead of context-switching or token bloat, spawn fresh subagents that handle complex tasks in isolation and return only the results you need.

> **CAUTION**: Clink launches real CLI agents with relaxed permission flags (Gemini ships with `--yolo`, Codex with `--dangerously-bypass-approvals-and-sandbox`, Claude with `--permission-mode acceptEdits`; `agy` runs in its own `auto` mode) so they can edit files and run tools autonomously via MCP. If that’s more access than you want, remove those flags—the CLI can still open/read files and report findings, it just won’t auto-apply edits. You can also tighten role prompts or system prompts with stop-words/guardrails, or disable clink entirely. Otherwise, keep the shipped presets confined to workspaces you fully trust.

## Why Use Clink (CLI + Link)?

### Codex-within-Codex: The Ultimate Context Management

**The Problem**: You're deep in a Codex session debugging authentication. Now you need a comprehensive security audit, but that'll consume 50K tokens of context you can't spare.

**The Solution**: Spawn a fresh Codex subagent in an isolated context:
```bash
clink with codex codereviewer to audit auth/ for OWASP Top 10 vulnerabilities
```

The subagent:
- Launches in a **pristine context** with full token budget
- Performs deep analysis using its own MCP tools and web search
- Returns **only the final security report** (not intermediate steps)
- Your main session stays **laser-focused** on debugging

**Works with any supported CLI**: Codex can spawn Codex / Claude Code / Gemini CLI subagents, or mix and match between different CLIs.

---

### Cross-CLI Orchestration

**Scenario 1**: You're in Codex and need Gemini's 1M context window to analyze a massive legacy codebase.

**Without clink**: Open new terminal → run `gemini` → lose conversation context → manually copy/paste findings → context mismatch hell.

**With clink**: `"clink with gemini to map dependencies across this 500-file monorepo"` – Gemini processes, returns insights, conversation flows seamlessly.

**Scenario 2**: Use [`consensus`](consensus.md) to debate features with multiple models, then hand off to Gemini for implementation.

```
"Use consensus with pro and gpt5 to decide whether to add dark mode or offline support next"
[consensus runs, models deliberate, recommendation emerges]

Use continuation with clink - implement the recommended feature
```

Gemini receives the full conversation context from `consensus` including the consensus prompt + replies, understands the chosen feature, technical constraints discussed, and can start implementation immediately. No re-explaining, no context loss - true conversation continuity across tools and models.

## Key Features

- **Stay in one CLI**: No switching between terminal sessions or losing context
- **Full conversation continuity**: Gemini's responses participate in the same conversation thread
- **Role-based prompts**: Pre-configured roles for planning, code review, or general questions
- **Full CLI capabilities**: Gemini can use its own web search, file tools, and latest features
- **Token efficiency**: File references (not full content) to conserve tokens
- **Cross-tool collaboration**: Combine with other PAL tools like `planner` → `clink` → `codereview`
- **Free tier available**: Gemini offers 1,000 requests/day free with a personal Google account - great for cost savings across tools

## Available Roles

**Default Role** - General questions, summaries, quick answers
```
Use clink to ask gemini about the latest React 19 features
```

**Planner Role** - Strategic planning with multi-phase approach
```
clink with gemini with planner role to map out our microservices migration strategy
```

**Code Reviewer Role** - Focused code analysis with severity levels
```
Use clink codereviewer role to review auth.py for security issues
```

You can make your own custom roles in `conf/cli_clients/` or tweak any of the shipped presets.

## Tool Parameters

- `prompt`: Your question or task for the external CLI (required)
- `cli_name`: Which CLI to use - `gemini` (default), `claude`, `codex`, `agy` (Antigravity CLI), or add your own in `conf/cli_clients/`
- `role`: Preset role - `default`, `planner`, `codereviewer` (default: `default`)
- `files`: Optional file paths for context (references only, CLI opens files itself)
- `images`: Optional image paths for visual context
- `continuation_id`: Continue previous clink conversations
- `working_directory_absolute_path`: Optional folder that the CLI runs in (see below)
- `cli_model`, `cli_effort`: Optional model and reasoning effort of the CLI itself (see below)

## Per-Call CLI Settings

> On a continuation, an input that the follow-up leaves out comes from the call that **started** the thread, as
> for `role`, not from the latest call. Example: call 1 sets `cli_model` A, call 2 sets B, call 3 leaves it out:
> call 3 uses A.
>
> A `clink` follow-up on a thread that `chat` started inherits chat's `working_directory_absolute_path`. So the
> CLI runs in chat's folder, even when the client config sets `working_dir`. Before this change it ran in the
> config's folder.

### Working folder

- `working_directory_absolute_path` sets the process folder of the CLI, for every client (`codex`, `gemini`,
  `claude`, `agy`). Use it to point the CLI at the project to work on: relative paths and "this repo" then mean that
  folder.
- The path must be absolute (`~` is expanded) and must be an existing directory. Otherwise PAL rejects the call
  before the CLI runs.
- Without it, the CLI runs in the client config's `working_dir`. Without that, it runs in the PAL server's own
  folder.
- The response metadata gives the folder in `working_dir`.
- Codex takes its working root from the process folder, so PAL does not also pass `codex exec -C`.

### Model and reasoning effort

- `cli_model` and `cli_effort` set the CLI's own model and reasoning effort. They are not PAL models: PAL does
  not route them. (They are not named `model`, because server.py treats `model` as a PAL model.)
- For `codex`:

  | Input        | Argument                               |
  |--------------|----------------------------------------|
  | `cli_model`  | `-m <model>`                           |
  | `cli_effort` | `-c model_reasoning_effort="<effort>"` |

  A per-call value replaces a `-m` or a `model_reasoning_effort` override from the config or the role.
- For `agy`:

  | Input        | Argument             |
  |--------------|----------------------|
  | `cli_model`  | `--model <model>`    |
  | `cli_effort` | `--effort <effort>`  |

  A per-call value replaces a `--model` or an `--effort` from the config or the role.
- The client config lists the allowed values:

  ```json
  "allowed_models": ["gpt-6.1-terra", "gpt-5.6-terra"],
  "allowed_efforts": ["low", "medium", "high", "xhigh", "max"]
  ```

  - A value that is not in the list is rejected before the CLI runs. The error lists the allowed values.
  - A client with an empty list (the default) rejects the input.
  - The shipped `codex.json` lists the models of Codex CLI 0.164.0 and the efforts `low` to `max`. `ultra`
    (automatic task delegation) is left out; add it in `~/.pal/cli_clients/codex.json` if you want it.
  - The shipped `agy.json` lists the efforts `low` to `max` and the 20 model slugs that `agy models` listed for
    agy 1.5.30 on 2026-12-12 (Gemini 4 Neon, Carbon and Hydrogen, the Gemini Pro orchestrators, and Claude Opus
    5.5 and Sonnet 5.5, each at its effort levels). Your account can list others: run `agy models`, and change
    the list in `~/.pal/cli_clients/agy.json`. A slug that agy does not know fails with agy's error (exit status
    1); agy does not fall back to another model.
- `gemini` and `claude` do not take these inputs yet. A call that passes them is rejected, and a config with
  `allowed_models` or `allowed_efforts` for them fails to load.
- A follow-up that switches to another CLI also inherits `cli_model` and `cli_effort` of the first call. If that
  CLI does not take them, pass `""` to clear them.

### CLI sessions on a continuation

`codex` and `agy` keep their own sessions, and a follow-up continues them. The rules below are the same for both
CLIs. Only the argument that resumes the session differs:

| CLI     | Session id                                    | Resume argument                     |
|---------|-----------------------------------------------|-------------------------------------|
| `codex` | `thread_id` of the `thread.started` event     | `codex exec ... resume <id> -`      |
| `agy`   | `conversation_id` of the JSON envelope        | `agy ... --conversation <id> -p ...` |

#### Codex sessions

Codex keeps its own sessions. A `clink` follow-up continues the Codex session, so Codex keeps its own tool
results and working state.

- PAL stores the Codex session id (from the `thread.started` event of `codex exec --json`) with each Codex
  answer in the thread (the assistant turn's `model_metadata["clink"]`).
- A follow-up with the same `continuation_id` resumes that session when the thread's last answer came from
  `clink` with the same CLI, the same role and the same working folder:

  ```
  codex exec --json ... resume <session id> -
  ```

  - The prompt (on stdin) is only the new input (with the `prompt.txt` text) and its file references. It holds
    no PAL history, no role prompt and no guidance: the session already has them.
  - The response metadata has `cli_session_id` and `cli_session_resumed: true`. The history report
    (`embedded_files`, `omitted_files`, `dropped_turns`) is empty, because Codex got no PAL history.
- Otherwise the call starts a new Codex session with PAL's history, as before. This happens when the last answer
  came from another tool or CLI, or the role or the folder changed.
- If Codex no longer has the session, the resume exits with an error before the session starts. PAL then starts
  a new session with PAL's history, and the response metadata has `cli_session_fallback: true` and
  `cli_session_fallback_reason`. An error after Codex started a session (under any id) stays an error: that
  session may have edited files, so PAL does not run the task again.
- If Codex answers in another session than the one PAL resumed, `cli_session_resumed` is `false` and PAL logs a
  warning. The next follow-up resumes the session of that answer.
- PAL never uses `codex exec resume --last`: with parallel calls, the most recent session can belong to another
  caller.
- The thread stores the user's turn and the answer as for any other call.

#### agy conversations

- The same rules apply. PAL stores the `conversation_id` of each agy answer, and a follow-up in the same CLI, role
  and folder runs `agy ... --conversation <id> -p <new prompt>`.
- agy no longer has the conversation when the resume fails before a turn runs: the run exits non-zero, and its
  envelope has no turn (`num_turns` 0), no response and no tokens (or there is no envelope). PAL then starts a new
  conversation with PAL's history, with `cli_session_fallback: true`.
- A failure after the turn started (`num_turns` above 0, a response or tokens) stays an error. PAL does not run
  the task again.
- PAL never uses `--continue` (`-c`): with parallel calls, the most recent conversation can belong to another
  caller. Do not add it to `additional_args` or `role_args`.

### Codex sandbox per role

- The shipped `codex.json` runs every role with `--dangerously-bypass-approvals-and-sandbox`, as before.
- A role can choose another sandbox with `sandbox`:

  ```json
  "codereviewer": {
    "prompt_path": "systemprompts/clink/codex_codereviewer.txt",
    "role_args": [],
    "sandbox": "read-only"
  }
  ```

  | `sandbox`            | Argument                                     |
  |----------------------|----------------------------------------------|
  | (not set)            | the config's arguments, unchanged            |
  | `read-only`          | `-s read-only`                               |
  | `workspace-write`    | `-s workspace-write`                         |
  | `danger-full-access` | `-s danger-full-access`                      |
  | `bypass`             | `--dangerously-bypass-approvals-and-sandbox` |

- A `sandbox` setting replaces the bypass flag (and its alias `--yolo`) and any `-s` or `--sandbox` from
  `additional_args` or `role_args`. So PAL never passes the bypass flag and `-s` together. A resumed session gets
  the same `-s`.
- Codex checks for a Git repository unless it runs with the bypass flag. To use `-s` in a folder that is not a
  Git repository, add `--skip-git-repo-check` to the role's `role_args`.
- A `read-only` sandbox also stops the commands that Codex runs from writing files, for example test caches.
- Only `codex` has this setting. A `sandbox` in a `gemini` or `claude` role fails to load, and an unknown value
  fails with the list of values.
- The shipped `codereviewer` role does not set `sandbox`: its behavior does not change.

## Antigravity CLI (`agy`)

`conf/cli_clients/agy.json` runs the Antigravity CLI in headless mode:

```
agy --output-format json --print-timeout <seconds>s [--model <model>] [--effort <effort>] [--conversation <id>] -p <prompt>
```

- **Prompt:** agy takes the prompt as the value of `-p`, not on stdin. (agy reads stdin only with
  `--input-format stream-json`.) PAL puts `-p <prompt>` at the end of the command, and drops a `-p`,
  `--print` or `--prompt` from `additional_args` or `role_args`.
  - The response metadata `command` shows `<prompt: N characters>`, not the prompt.
  - A prompt larger than 131071 bytes fails before agy runs, because Linux limits one argument to 128 KiB. This can
    happen when PAL sends a long history to a new conversation. Start a new thread, or send less history.
- **Output:** agy prints one JSON envelope. PAL returns `response` and puts these fields in the response metadata:

  | Envelope field     | Metadata key           |
  |--------------------|------------------------|
  | `conversation_id`  | `conversation_id`, `cli_session_id` |
  | `status`           | `agy_status`           |
  | `num_turns`        | `num_turns`            |
  | `duration_seconds` | `agy_duration_seconds` |
  | `usage`            | `usage`                |

  - A `status` other than `SUCCESS` (`ERROR`, `CANCELED`, `INTERRUPTED`, `INVALID`, `WAITING`, `RUNNING`) is
    an error, with the envelope's `error` as the message.
  - A non-zero exit status is an error. The message names the exit status (`1`: a general error, for example an
    unknown model or no sign-in; `2`: a stream validation error), the envelope's status and its `error`.
- **Timeout:** PAL passes `--print-timeout` from the client's `timeout_seconds` (default 1800), less a margin of
  30 seconds (a tenth of a shorter timeout), so agy stops before PAL stops the process. The default is
  `--print-timeout 1770s`. A `--print-timeout` in `additional_args` or `role_args` replaces it.
- **Permissions:** the shipped config passes no permission flag, so agy uses its own default. Since agy 1.5.7 that
  is the `auto` mode, unless `agentMode` in `~/.gemini/antigravity-cli/settings.json` sets another mode.
  - `auto` approves edits in the workspace and safe commands. It denies risky actions that need an approval,
    because no one can approve them in headless mode. agy writes a notice to stderr and continues.
  - To pin a mode, add `--mode auto`, `--mode accept-edits` or `--mode plan` to `additional_args` or to a role's
    `role_args`.
  - `--dangerously-skip-permissions` approves every tool call, also writes outside the workspace and risky
    commands. Add it only on purpose, and only for workspaces that you trust fully, as for the Codex bypass flag.
  - `--sandbox` adds terminal restrictions.
- **Sign-in:** headless runs use the credentials of an earlier interactive `agy` session. Without them, agy exits
  with an `authentication required` error.

### Flags checked against agy 1.5.30

These flags are in the `agy --help` output of agy 1.5.30 (checked 2026-12-12): `-p`/`--print`/`--prompt`,
`--output-format` (`text`, `json`, `stream-json`), `--conversation` (aliases `-r` and `--resume`),
`--continue`/`-c`, `--model`, `--effort`, `--print-timeout` (default `0s`), `--mode`, `--sandbox` and
`--dangerously-skip-permissions`. No live prompt ran, so the envelope shape comes from the
[headless docs](https://antigravity.google/docs/cli/headless/).

Differences between `agy --help` and the docs:

- `--effort` in the help also takes `none`. The docs list `low` to `max` only. The shipped allow-list has
  `low` to `max`.
- The help lists `--mode` (`accept-edits`, `auto`, `plan`). The flag table of the headless docs does not.
- The help gives `-r` and `--resume` as aliases of `--conversation`. The docs do not.
- The help does not say if `-p` takes a value. The docs show `agy -p "<prompt>"`, and give no default for `-p`, as
  for other flags that take a value. PAL puts the prompt right after `-p`, at the end of the command, so it works
  in both cases.
- The docs do not say what agy prints when `--conversation` names a conversation that it no longer has. PAL's
  fallback rule above is an assumption until a live check.

## Usage Examples

**Architecture Planning:**
```
Use clink with gemini planner to design a 3-phase rollout plan for our feature flags system
```

**Code Review with Context:**
```
clink to gemini codereviewer: Review payment_service.py for race conditions and concurrency issues
```

**Codex Code Review:**
```
"clink with codex cli and perform a full code review using the codereview role"
```

**Quick Research Question:**
```
"Ask gemini via clink: What are the breaking changes in TypeScript 5.5?"
```

**Multi-Tool Workflow:**
```
"Use planner to outline the refactor, then clink gemini planner for validation,
then codereview to verify the implementation"
```

**Leveraging Gemini's Web Search:**
```
"Clink gemini to research current best practices for Kubernetes autoscaling in 2025"
```

## How Clink Works

1. **Your request** - You ask your current CLI to use `clink` with a specific CLI and role
2. **Background execution** - PAL spawns the configured CLI (e.g., `gemini --output-format json`)
3. **Context forwarding** - Your prompt, files (as references), and conversation history are sent as part of the prompt (a Codex or agy follow-up resumes the CLI's session instead, see [CLI sessions](#cli-sessions-on-a-continuation))
4. **CLI processing** - Gemini (or other CLI) uses its own tools: web search, file access, thinking modes
5. **Seamless return** - Results flow back into your conversation with full context preserved
6. **Continuation support** - Future tools and models can reference Gemini's findings via [continuation support](../context-revival.md) within PAL.

## Best Practices

- **Pre-authenticate CLIs**: Install and configure Gemini CLI first (`npm install -g @google/gemini-cli`)
- **Choose appropriate roles**: Use `planner` for strategy, `codereviewer` for code, `default` for general questions
- **Leverage CLI strengths**: Gemini's 1M context for large codebases, web search for current docs
- **Combine with PAL tools**: Chain `clink` with `planner`, `codereview`, `debug` for powerful workflows
- **File efficiency**: Pass file paths, let the CLI decide what to read (saves tokens)

## Configuration

Clink configurations live in `conf/cli_clients/`. We ship presets for the supported CLIs:

- `gemini.json` – runs `gemini --telemetry false --yolo -o json`
- `claude.json` – runs `claude --print --output-format json --permission-mode acceptEdits --model sonnet`
- `codex.json` – runs `codex exec --json --dangerously-bypass-approvals-and-sandbox`
- `agy.json` – runs `agy --output-format json --print-timeout 1770s -p <prompt>` in agy's own permission mode

> **CAUTION**: These flags intentionally bypass each CLI's safety prompts so they can edit files or launch tools autonomously via MCP. Only enable them in trusted sandboxes and tailor role prompts or CLI configs if you need more guardrails.

Each preset points to role-specific prompts in `systemprompts/clink/`. Duplicate those files to add more roles or adjust CLI flags.

> **Why `--yolo` for Gemini?** The Gemini CLI currently requires automatic approvals to execute its own tools (for example `run_shell_command`). Without the flag it errors with `Tool "run_shell_command" not found in registry`. See [issue #5382](https://github.com/google-gemini/gemini-cli/issues/5382) for more details.

**Adding new CLIs**: Drop a JSON config into `conf/cli_clients/`, create role prompts in `systemprompts/clink/`, and register a parser/agent if the CLI outputs a new format.

## When to Use Clink vs Other Tools

- **Use `clink`** for: Leveraging external CLI capabilities (Gemini's web search, 1M context), specialized CLI features, cross-CLI collaboration
- **Use `chat`** for: Direct model-to-model conversations within PAL
- **Use `planner`** for: PAL's native planning workflows with step validation
- **Use `codereview`** for: PAL's structured code review with severity levels

## Setup Requirements

Ensure the relevant CLI is installed and configured:

- [Claude Code](https://www.anthropic.com/claude-code)
- [Gemini CLI](https://github.com/google-gemini/gemini-cli)
- [Codex CLI](https://docs.sourcegraph.com/codex)
- [Antigravity CLI](https://antigravity.google/docs/cli/) (`agy`): sign in once in an interactive session

## Related Guides

- [Chat Tool](chat.md) - Direct model conversations
- [Planner Tool](planner.md) - PAL's native planning workflows
- [CodeReview Tool](codereview.md) - Structured code reviews
- [Context Revival](../context-revival.md) - Continuing conversations across tools
- [Advanced Usage](../advanced-usage.md) - Complex multi-tool workflows
