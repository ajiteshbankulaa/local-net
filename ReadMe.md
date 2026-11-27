# Local Net

Local Net is a Windows-first app for chatting with a local model, working on projects with files, and running a persistent personal agent. Use the browser dashboard or Windows app window.

## Quick start

Run this from the Local Net folder with **Python 3.11 or newer** and **Git** on PATH:

```powershell
python -m harness
```

The dashboard opens a new Chat at [127.0.0.1:9731](http://127.0.0.1:9731). On first launch, choose **Set up a model → Guided setup**, select a hardware profile and model, and click **Install and start**. Local Net downloads its Windows runtime and model, installs optional retrieval dependencies if selected, and tests the connection. For a 4 GB GPU, start with Qwen2.5-Coder 3B Q4_K_M at a 4096-token context. The 1.5B model leaves more VRAM headroom.

| Mode | Launch |
| --- | --- |
| Browser dashboard | Double-click **Start Local Net.cmd** or run `python -m harness` |
| Windows app window | Double-click **Start Windows App.cmd** or run `python -m harness desktop` |

The Windows app window uses Edge or Chrome in app mode with a separate browser profile. All modes share settings and conversation history. Keep the launcher terminal open while you use the dashboard. If port 9731 is in use, pass `--port 9732`.

## Chat, Projects, and Personal Agent

Use the sidebar dropdown to switch between **Chat**, **Projects**, and **Assistant**. Saved projects stay in the sidebar. Model configuration lives under **Models**, with MCP, harness, memory, and appearance controls under **Settings & tools**. Press Enter to send and Shift+Enter for a new line. Composer **Options** holds effort, plan-first, and advanced controls. Draft comparisons make extra model calls.

Replies appear as the model server sends text. Activity dots and a text label show when Local Net is preparing, thinking, writing, or using a tool. To steer the next message, find **Steer** under **Options → Advanced options**. After a Best-of-N run with distinct drafts, **Choose draft** lets you change the latest reply before continuing the chat.

| Mode | What to do |
| --- | --- |
| **Chat** | Start typing to create a saved conversation. Use **Attach files** or **Import folder** for documents, source files, PDFs and images. Ask questions, run calculations, read supported public documentation, or request a downloadable file. |
| **Projects** | Create a named project and add instructions and reference material. Mount an existing folder by absolute path to let the project read current files. Request research summaries, comparisons, reports, or CSVs. For Git operations, configure a Git MCP server and request its tools in the project. |
| **Personal Agent** | Create a profile and give it preferences, facts, and reusable skills. Add routines with an interval and use **Run now**, **Pause**, or **Resume**. The local service runs enabled routines while it is open and records the output in the profile conversation. |

**Attachments.** Use **Attach folder** below the composer to choose a folder in the browser and import a copy of its supported files. For a live read-only reference, use **Details → Link live folder**. PDFs with a text layer are read locally and excerpts carry page labels. If the parser is missing, use **Runtime → Install attachment tools**. On Windows, image text can be extracted using Windows OCR when the decoder and recognizer are available. Tesseract on PATH is also supported. For visual analysis beyond text, enable vision in the space and use a local OpenAI-compatible endpoint that accepts images. Managed llama.cpp supports an optional matching **Vision projector GGUF** field in Runtime. Large folders and images are sampled within local limits. Narrow the request to a filename or section when you need specific evidence. [Windows OCR](https://learn.microsoft.com/en-us/uwp/api/windows.media.ocr.ocrengine) · [llama.cpp multimodal setup](https://github.com/ggml-org/llama.cpp/blob/master/tools/mtmd/README.md)

**Built-in tools.** The model can retrieve and read scoped files, calculate, check the local clock, read supported HTTPS documentation, and create Markdown, text, CSV, TSV, and JSON files. Use `/calc (12+4)/2`, `/time`, or `/search launch date` to call those tools directly without loading a model. When learning is enabled in Personal Agent, the model can propose a memory or skill. Select **Keep** to make it active. General agent outputs are downloadable files in the app. Mounted folders are read-only. For external connectors, use **Tools & MCP** to discover and explicitly run a tool. **Run and attach to last space** adds its result to the most recently selected conversation, project, or agent.

**Memory and small context.** In **Context & settings**, choose Compact, Balanced, or Deep. You can set the model ID on the configured local endpoint, number of recent messages, memory and evidence token caps, and the maximum number of tool calls. Approved entries and relevant older excerpts are retrieved separately from recent messages. The per-turn footer shows the prompt size and tool activity. The global **Runtime** context and **Workflow** prompt/output budgets still apply. Export memory as JSON or Markdown under **Memory & skills**. All space state lives in `.localnet/studio/`.

### Design references

| Reference | Pattern used in Local Net |
| --- | --- |
| [Hermes Agent](https://hermes-agent.nousresearch.com/docs/user-guide/features/overview) | Editable cross-session memory, reusable skills, agent profiles, and recurring work. |
| [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/architecture.md) and [OpenCode](https://opencode.ai/docs/providers/) | Separate modes and model settings on a shared runtime, with tools and provider configuration outside the raw transcript. |
| [Aider](https://aider.chat/docs/repomap.html) and [Agentless](https://github.com/OpenAutoCoder/Agentless) | Scoped context retrieval and task guidance. |
| [Small-context harness study](https://arxiv.org/abs/2609.20804) and [mini-SWE-agent](https://github.com/SWE-agent/mini-swe-agent) | Trim evidence before prompting, cap tool steps, and keep the simple path available for small models. |

This release implements local text chat and file work, plus profiles and routines hosted by the running Local Net process. Personal Agent can read a reply aloud when the browser has an on-device voice. Voice input, chat-platform bridges, cloud-hosted agents, and general browser automation are outside this release.

## Runtime settings

The guided setup offers CPU, NVIDIA CUDA 12.4, and Vulkan profiles. It recommends CUDA when it detects an NVIDIA GPU and chooses GPU layers conservatively using the available VRAM. The curated llama.cpp archives are verified against pinned SHA-256 digests before use. To change models or rerun setup, open **Runtime → Guided setup**. Stop the managed runtime before installing a different profile. [llama.cpp release build provenance](https://github.com/ggml-org/llama.cpp/attestations/68314231)

**Already running a local model server?** In **Runtime**, enter its OpenAI-compatible loopback base URL, such as `http://127.0.0.1:8080/v1`. Leave the model ID blank to use the first reported model, or enter an exact ID. Save and click **Test connection**. Set `LOCALNET_MODEL_KEY` in the launcher environment if the server uses a bearer key.

**Bring your own llama.cpp build.** This is optional if you used guided setup.

1. Download a [Windows llama.cpp release](https://github.com/ggml-org/llama.cpp/releases). For a CUDA build, extract the corresponding runtime DLLs alongside `llama-server.exe`.
2. In **Runtime**, enter the full executable path. Use **Download GGUF**, then select **Use file**, or enter the path to a GGUF you already have.
3. Use a 4096-token context to start. Set a conservative GPU-layer count, save, and click **Start runtime**. Click **Test connection** after the model loads.
4. Use **Refresh hardware** or `nvidia-smi -l 1` to watch memory. If loading fails, check the server log and lower the GPU layers or batch size. GPU layers of `0` select CPU-only operation.

On a 4 GB card, the [Qwen2.5-Coder 3B Q4_K_M](https://huggingface.co/bartowski/Qwen2.5-Coder-3B-Instruct-GGUF) catalog entry is the smaller starting point. The [Qwen3.5 4B Q4_K_M](https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF) entry is about 3 GB on disk, with additional memory required for inference. The desktop's VRAM use changes how many layers will fit. Retest after changing context, KV cache precision, or offload. [llama.cpp server options](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)

### Optional Modal GPU

The included [Modal worker](deploy/modal_worker.py) runs Qwen2.5-Coder 7B Q4_K_M at an 8192-token context with llama.cpp. It defaults to a T4 and starts on demand with one container maximum and a 30-second idle window. Modal Starter includes $30/month of compute credits for this kind of worker. With one physical CPU core and 6 GiB of memory requested, published rates imply about $0.69 per billed T4 hour, or about 44 hours from $30 before higher resource usage. Review your workspace spend limit in **Usage & Billing** before testing. [Pricing](https://modal.com/pricing) · [Budgets](https://modal.com/docs/guide/budgets)

1. Install and authenticate the Modal CLI in the workspace you want to bill.

   ```powershell
   python -m pip install modal
   modal setup
   modal run deploy/modal_worker.py::cache_model
   modal deploy deploy/modal_worker.py
   ```

   The cache command downloads and verifies the public weights in a Modal Volume using CPU compute. To explicitly choose an L4, set `$env:LOCALNET_MODAL_GPU = 'L4'` in the deploy shell before deploying. [Modal GPU options](https://modal.com/docs/guide/gpu)
2. Create a Modal proxy token in your workspace. Set `LOCALNET_MODAL_TOKEN` in the shell that launches Local Net, or save the token ID and secret joined by a period in the ignored `.localnet/modal.proxy` file. [Proxy authentication](https://modal.com/docs/guide/webhook-proxy-auth)
3. Open **Models → Modal GPU**. Save the deployed worker URL with `/v1` appended, the model ID `qwen2.5-coder-7b`, and a context window of `8192`. Use **Test saved connection** and allow for a cold start.
4. Pick **Modal GPU** in the composer for an individual message. The picker returns to local after submission. Modal receives the prompt and included context.

### Hybrid orchestrator

In Chat, Projects or Assistant, choose **Hybrid · 14B + local** in the composer. Modal receives one planning request, then the local model uses that plan to reply and run available tools. The turn can continue locally if the planner is unavailable.

The 14B worker drops to zero containers after its two-second idle window. A later task starts a fresh worker. Use the 7B option when you want the cloud model to handle the whole turn and local mode when you want all inference on your PC. The handoff follows the architect/editor split used by Aider. [Aider architect mode](https://aider.chat/docs/usage/modes.html#architect-mode-and-the-editor-model) · [Modal scaling](https://modal.com/docs/guide/cold-start)

To prepare or redeploy the separate T4 planner, set `$env:LOCALNET_MODAL_VARIANT = 'planner'` before running the same cache and deploy commands above. Save the resulting URL with `/v1` appended under **Models → Modal GPU → 14B planner URL**. Cache preparation runs on CPU. Opening the dashboard does not start the planner.

### Enable semantic retrieval later

In **Workflow**, click **Install optional RAG** to add CPU embeddings and additional Tree-sitter parsers. You can switch the embedding model or return to lexical retrieval there. To use your own virtual environment instead:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-rag.txt
.\.venv\Scripts\python.exe -m harness serve
```

This enables additional Tree-sitter languages and CPU embeddings. Choose an embedding model under **Workflow**. Embedding weights and additional Tree-sitter grammars may download on first use. The Windows launchers prefer this virtual environment when present.

## Tools, documents and cloud

Under **Tools & MCP**, click **Load bundled example**, **Save servers**, and **Discover tools**. Select `project_note`, inspect its schema, and choose **Run tool** or **Add to task**. To add another server, paste its `mcpServers` configuration. Example:

```json
{
  "mcpServers": {
    "notes": {
      "command": "python",
      "args": ["-m", "harness.example_mcp"],
      "env": {}
    }
  }
}
```

Use `${env:NAME}` to pass an environment variable without saving its value. Servers use the standard stdio transport and run with your account's filesystem permissions. Discovering tools starts the configured process. Explicit tool calls can run directly or supply context to a task. This version supports stdio MCP and user-selected calls. [MCP stdio transport guide](https://ts.sdk.modelcontextprotocol.io/v2/serving/stdio)

A task can fetch text from up to four supported public HTTPS documentation URLs such as Python, MDN, Microsoft Learn, GitHub Docs and Rust. Use configured MCP tools for other services.

## Terminal examples

```powershell
python -m harness doctor
python -m harness model qwen25
python -m harness runtime command
python -m harness config --preset deep --thinking 'max++' --setting layers=12
python -m harness mcp list notes
```


## Data and troubleshooting

| Path | Contents |
| --- | --- |
| `models/` | Downloaded GGUF weights |
| `.localnet/settings.json` | Shared configuration |
| `.localnet/index.sqlite3` | Source excerpts and cached vectors |
| `.localnet/mcp.json` | MCP server settings |
| `.localnet/memory/` | Optional project memory |
| `.localnet/runtime.log` | Managed llama.cpp log |
| `.localnet/runtime/` and `.localnet/packages-*/` | In-app runtime and optional Python dependencies |

Set `LOCALNET_DATA_DIR` to choose a different data directory. Logs can contain source and verifier output. The dashboard binds to loopback. MCP servers use the operating-system permissions of the launching account.

- **Model offline.** Check the port, base URL, loaded model and server log.

Real-model quality and latency depend on the selected model, available memory, and verification. Frontier-model parity has not been benchmarked.

### Chat commands and public web access

Type / at the start of the composer or select **Commands**. Use the arrow keys
and Enter or Tab to choose a command. Escape closes the picker.

- /web Python documentation searches Brave Search for public links.
- /open https://example.com reads text from a public page. Add a question on a
  new line with Shift+Enter to ask your configured model about the result.
  A second line also works with /web.
- /search searches attached sources. /calc evaluates arithmetic. /time shows local time.
- /mcp lets you pick a server configured under **Tools → MCP**, then choose a
  tool and edit its JSON arguments before sending.

Web requests run directly from Local Net on your PC and require no API key,
subscription or browser setup. The search provider receives your search terms
and public sites receive ordinary HTTP requests. The page reader supports public
text and HTML without signing in, running JavaScript, or using browser cookies.
Sites can block automated requests. MCP tools have their own setup and pricing.
Turn off Manual steering to execute slash commands.

## License

Local Net is released under the [MIT License](LICENSE). Model weights and
third-party runtimes downloaded during setup are distributed under their own
licenses.
