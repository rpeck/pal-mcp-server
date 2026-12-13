# Context Revival: AI Memory Beyond Context Limits

## **The Most Profound Feature: Context Revival After Reset**

**This powerful feature cannot be highlighted enough**: The PAL MCP Server implements a simple continuation system that seemingly transcends Claude's context limitations. 

## How Context Revival Works

The conversation memory system (`utils/conversation_memory.py`) implements a sophisticated architecture that bridges the gap between Claude's stateless
nature and true persistent AI collaboration (within limits, of course):

### The Architecture Behind the Magic

1. **Persistent Thread Storage**: Every conversation creates a UUID-based thread. PAL stores it in memory, or on
   disk with `PAL_THREAD_STORE=sqlite` (see [Keep Threads on Disk](#keep-threads-on-disk))
2. **Cross-Tool Continuation**: Any tool can pick up where another left off using the same `Continuation ID`, like an email thread identifier
3. **Context Reconstruction**: When Claude's context resets, past conversations persist in the MCP's memory
4. **History Retrieval**: When you prompt Claude to `continue` with another model, the MCP server rebuilds the entire conversation history, including file references
5. **Full Context Transfer**: The complete conversation context gets passed to the other model (O3, Gemini, etc.) with awareness of what was previously discussed
6. **Context Revival**: Upon returning the response to Claude, the other model effectively "reminds" Claude of the entire conversation, re-igniting Claude's understanding

### The Dual Prioritization Strategy

The system employs a sophisticated **"newest-first"** approach that ensures optimal context preservation:

**File Prioritization**:
- Walks backwards through conversation turns (newest to oldest)
- When the same file appears multiple times, only the **newest reference** is kept
- Ensures most recent file context is preserved when token limits require exclusions

**Conversation Turn Prioritization**:
- **Collection Phase**: Processes turns newest-to-oldest to prioritize recent context
- **Presentation Phase**: Reverses to chronological order for natural LLM flow
- When token budget is tight, **older turns are excluded first**
- A turn that does not fit the budget left is skipped, and older turns that fit stay. So one long turn, for
  example a large `prompt.txt`, does not hide the short turns before it.
- A turn is never cut: it is in the history whole, or it is left out.
- A one-line note takes the place of each run of skipped turns, so the model knows that the history has a gap.
  Its tokens count against the history budget. Turn numbers stay the real ones:

```text
--- Turn 2 (gemini-2.5-flash using chat via google) ---
...

[Turn 3 omitted: too large for the history budget]

--- Turn 4 (gemini-2.5-flash using chat via google) ---
...
```

- Consecutive skipped turns share one note, for example `[Turns 3-5 omitted: too large for the history budget]`.

### What the Tool Response Reports

The prompt tells the model which files and turns were left out. The tool response tells the client the same in
`metadata`, so a caller can see that the model answered without a file:

- `embedded_files`: the paths whose content the model received. Directories show as the files they hold.
- `omitted_files`: the paths left out, each with a `reason`:
  - `token_limit`: the file did not fit in the token budget, or it is larger than the read limit.
  - `missing`: the path does not exist, for example it was moved or deleted after an earlier turn.
  - `not_accessible`: the path exists but PAL cannot read it, for example the home directory, which PAL does
    not scan.
- `dropped_turns`: the number of turns left out of the conversation history. The omission notes are not turns.

```json
"metadata": {
  "tool_name": "chat",
  "model_used": "gemini-2.5-flash",
  "embedded_files": ["/repo/src/new.py"],
  "omitted_files": [
    {"path": "/repo/src/old_big.py", "reason": "token_limit"},
    {"path": "/repo/src/deleted.py", "reason": "missing"}
  ],
  "dropped_turns": 2
}
```

Rules:

- The three fields are always present on `chat`, `clink` and workflow tool responses. A call that omits nothing
  has empty lists and `0`.
- The fields describe the model call of that response. A workflow step that calls no model has empty fields.
- Workflow tools send the expert model files but no conversation history, so their `dropped_turns` is `0`.
- `clink` passes `absolute_file_paths` to the CLI, which reads them itself, so only history files show.
- A directory counts as the files in it, on the first turn and on a continuation. The thread stores those
  files, not the directory, so the history of a later turn embeds them.

### When a Thread Is Not Found

By default, PAL keeps threads only in the memory of its server process. A `continuation_id` then stops working in
three cases:

- The thread had no new turn for more than `CONVERSATION_TIMEOUT_HOURS` (default 3).
- The PAL server restarted, for example on `/mcp` in Claude Code, or after a crash.
- The call reached another PAL process. Each client session runs its own PAL server.

With the disk store (`PAL_THREAD_STORE=sqlite`), only the first case remains, and the size cap of the store can
remove a thread too. See [Keep Threads on Disk](#keep-threads-on-disk).

PAL cannot tell these cases apart. The call fails (`isError`) with the status `continuation_not_found`:

```json
{
  "status": "continuation_not_found",
  "content": "Conversation thread '<id>' was not found or has expired. ... Please restart the conversation ...",
  "content_type": "text",
  "metadata": {
    "continuation_id": "<id>",
    "conversation_timeout_hours": 3,
    "server_started_at": "2026-12-01T08:49:24.417000+00:00",
    "recovery": "resend_without_continuation_id"
  }
}
```

- `server_started_at`: when this PAL process started, in ISO 8601 UTC. A client can compare it with the time it
  got the `continuation_id`, for example in a log. PAL itself does not guess the cause.
- `recovery`: always `resend_without_continuation_id`. Send the full question again, with the context the model
  needs, and without `continuation_id`. PAL then starts a new thread.
- The `clink` tool gives the same payload, also when it is called directly.

### Keep Threads on Disk

Set `PAL_THREAD_STORE=sqlite` to keep the threads in a SQLite file. The default is `memory`, which works as
before.

```env
PAL_THREAD_STORE=sqlite
# Optional: the file (default ~/.pal/threads.sqlite3)
PAL_THREAD_STORE_PATH=~/.pal/threads.sqlite3
# Optional: the size cap of the stored threads, in MB (default 200)
PAL_THREAD_STORE_MAX_MB=200
```

What changes:

- A thread survives a restart of the PAL server, for example `/mcp` in Claude Code or a crash.
- All PAL processes of the user share the file. So a `continuation_id` from one client session works in another
  session.
- The `clink` session id (`model_metadata["clink"]`) is part of the stored turn. So after a restart, a `codex`
  follow-up can still resume its Codex session.
- Two PAL processes can add turns to the same thread. Each change is one SQLite transaction (WAL mode). A user
  turn and its answer are stored in one transaction, so the turns of another call do not come between them.

What the file keeps:

- Each thread: the request that started it, and each turn. A turn holds the prompt (with the `prompt.txt` text),
  the model's answer, the file paths, the image paths, the tool and model names, and the metadata of the turn
  (for example token usage, the `clink` session id and the state of a workflow tool).
- The text of a file is not stored: the history reads the file again from disk.
- PAL does not write an entry whose key names a secret, for example `api_key`, `password`, `secret`,
  `authorization` or `access_token`. PAL itself puts no secret in a thread. But a prompt or an answer is stored
  as it is: when you paste a secret into a prompt, the file holds it.

How long it keeps them:

- A thread expires `CONVERSATION_TIMEOUT_HOURS` (default 3) after its last turn, as in memory. Each write removes
  the expired threads.
- When the stored threads are larger than `PAL_THREAD_STORE_MAX_MB`, a write removes the threads with the oldest
  last turn, and PAL logs a warning that names the setting. The thread that the write changes stays.

Safety:

- The file has mode 0600 (only you can read it). The `-wal` and `-shm` files of SQLite get the same mode.
- When PAL makes the folder, it has mode 0700. PAL does not change the mode of a folder that exists. When other
  users can read that folder, PAL logs a warning with the `chmod` command to run.

To delete all stored threads, stop all PAL processes, then delete the file and its `-wal` and `-shm` files:

```bash
rm -f ~/.pal/threads.sqlite3 ~/.pal/threads.sqlite3-wal ~/.pal/threads.sqlite3-shm
```

When PAL cannot open the file (for example the folder is not writable), it logs an error and keeps the threads in
memory. An unknown `PAL_THREAD_STORE` value also gives the memory store, with a warning.

**Show Case**:

The following video demonstartes `continuation` via a casual `continue with gemini...` prompt and the slash command `/continue`.

* We ask Claude code to pick one, then `chat` with `gemini` to make a final decision
* Gemini responds, confirming choice. We use `continuation` to ask another question using the same conversation thread
* Gemini responds with explanation. We use continuation again, using `/pal:continue (MCP)` command the second time

<div style="center">
  
[Chat With Gemini_web.webm](https://github.com/user-attachments/assets/37bd57ca-e8a6-42f7-b5fb-11de271e95db)

</div>

## Real-World Context Revival Example

Here's how this works in practice with a modern AI/ML workflow:

**Session 1 - Claude's Initial Context (before reset):**
You: "Help me design a RAG system for our customer support chatbot. I want to integrate vector embeddings with real-time retrieval. think deeply with pal using 03 after you've come up with a detailed plan."

Claude: "I'll analyze your requirements and design a comprehensive RAG architecture..."
→ Uses [`thinkdeep`](../README.md#1-chat---general-development-chat--collaborative-thinking) to brainstorm the overall approach
→ PAL creates a new thread: abc123-def456-ghi789
→ PAL responds, Claude finalizes the plan and presents it to you

*[Claude's context gets reset/compacted after extensive analysis]*

**Session 2 - After Context Reset:**
You: "Continue our RAG system discussion with O3 - I want to focus on the real-time inference optimization we talked about"

→ Claude re-uses the last continuation identifier it received, _only_ poses the new prompt (since PAL is supposed to know what was being talked about) thus saving on tokens trying to re-prompt Claude
→ O3 receives the FULL conversation history from PAL
→ O3 sees the complete context: "Claude was designing a RAG system, comparing vector databases, and analyzing embedding strategies for customer support..."
→ O3 continues: "Building on our previous vector database analysis, for real-time inference optimization, I recommend implementing semantic caching with embedding similarity thresholds..."
→ O3's response re-ignites Claude's understanding of the entire conversation

Claude: "Ah yes, excellent plan! Based on O3's optimization insights and our earlier vector database comparison, let me implement the semantic caching layer..."

**The Magic**: Even though Claude's context was completely reset, the conversation flows seamlessly because O3 had access to the entire conversation history and could "remind" Claude of everything that was discussed.

## Why This Changes Everything

**Before PAL MCP**: Claude's context resets meant losing entire conversation threads. 
Complex multi-step analyses were fragmented and had to restart from scratch. You most likely need to re-prompt Claude or to make it re-read some previously
saved document / `CLAUDE.md` etc - no need. PAL remembers.

**With PAL MCP**: Claude can orchestrate multi-hour, multi-tool workflows where:
- **O3** handles logical analysis and debugging
- **Gemini Pro** performs deep architectural reviews  
- **Flash** provides quick formatting and style checks
- **Claude** coordinates everything while maintaining full context

**The breakthrough**: Even when Claude's context resets, the conversation continues seamlessly because other models can "remind" Claude of the complete conversation history stored in memory.

## Configuration

The system is highly configurable:

```env
# Maximum conversation turns (default: 20)
MAX_CONVERSATION_TURNS=20

# Thread expiration in hours (default: 3) 
CONVERSATION_TIMEOUT_HOURS=3

# Where PAL keeps the threads: memory (default) or sqlite
PAL_THREAD_STORE=memory
```

For the disk store settings, see [Keep Threads on Disk](#keep-threads-on-disk).

## The Result: True AI Orchestration

This isn't just multi-model access—it's **true AI orchestration** where:
- Conversations persist beyond context limits
- Models can build on each other's work across sessions
- Claude can coordinate complex multi-step workflows
- Context is never truly lost, just temporarily unavailable to Claude

**This is the closest thing to giving Claude permanent memory for complex development tasks.**
