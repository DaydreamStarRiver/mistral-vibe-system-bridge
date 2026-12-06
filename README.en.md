# Mistral Vibe System Bridge

[简体中文](README.md) | English

Pass a client application's system instructions through the Magpie Mistral Vibe provider into Vibe's runtime `system_prompt` field.

The upstream provider wraps the client's system text inside `<instructions>` in an ACP user message. This project supplies two patches that carry that text as session metadata and map it into `SessionOptions.system_prompt`, which is the same configuration type as the App Server's `agentConfig.systemPrompt`.

This is an experimental source patch project. The contract tests cover the real patched relay and the ACP runtime launch boundary. Live acceptance on 2026-12-06 verified Chat Completions and Anthropic Messages system-instruction behavior, and a complete client tool/result round trip through Responses, using Magpie v0.1.5831 and v0.1.5832, Vibe 3.2.0, and a DeepSeek model. DSH has also passed user-side acceptance. Individual client applications still need their own acceptance check.

## Request flow

```mermaid
sequenceDiagram
    participant Client as Client application
    participant Gateway as Magpie
    participant Relay as Patched Vibe provider
    participant ACP as Patched vibe-acp
    participant Runtime as Vibe runtime
    Client->>Gateway: Chat / Responses / Anthropic request
    Gateway->>Relay: Normalized system, messages, tools
    Relay->>ACP: initialize
    ACP-->>Relay: _meta capability advertisement
    Relay->>ACP: session/new with _meta systemPrompt
    ACP->>Runtime: SessionOptions(system_prompt=host text)
    Relay->>ACP: session/prompt with user content and history
    Runtime-->>Client: Response and client tool calls through the gateway
```

The runtime retains its own core guidance and capability sections. A client's project instructions retain their internal structure. Client tool execution remains in the calling application's execution environment.

## Supported baselines

| Component | Source baseline | Patch |
| --- | --- | --- |
| Mistral Vibe | v3.2.0, commit `4f1f29beb9586757b1015728913f842bfb1f9def` | `patches/0001-vibe-acp-host-system-prompt.patch` |
| Magpie community Vibe provider | v0.1.3 at `1e710d1d24494dfe1a0969dca9d5e244f049e6b5` | `patches/0002-magpie-system-prompt-transport.patch` |

`upstream.lock.json` pins the source files and SHA-256 hashes used by the test preparation script. Other revisions require review and retesting.

The deployment smoke tests used the unmodified Magpie v0.1.5831 and v0.1.5832 Docker images. The provider patch and Vibe runtime were stored in the persistent configuration volume and survived replacing the gateway container.

## Run the tests

Install Python 3.12 or later, Node.js 22 or later, and Git. The test tooling uses their standard libraries and needs no Python packages or npm dependencies.

```sh
git clone https://github.com/DaydreamStarRiver/mistral-vibe-system-bridge.git
cd mistral-vibe-system-bridge
python scripts/prepare.py
python -m unittest discover -s tests -v
npm test
```

The preparation step downloads the pinned public source files over verified HTTPS. If the raw GitHub endpoint cannot be reached, it tries the GitHub contents API. Every file must match its locked hash. The test runs themselves use mock models, synthetic keys, and local ACP/MCP processes.

For subsequent offline runs, use `python scripts/prepare.py --offline`. Downloads and patched outputs live under `.cache/`, which Git ignores. The script refuses changed cached or generated files. When editing a patch, move the corresponding `.cache/patched/<component>` directory aside before preparing again.

## Applying the patches to a full checkout

Check out the exact source revisions shown above in separate working copies, and run these commands from each repository's root with the patch file's absolute path.

```sh
git apply --check /path/to/mistral-vibe-system-bridge/patches/0001-vibe-acp-host-system-prompt.patch
git apply /path/to/mistral-vibe-system-bridge/patches/0001-vibe-acp-host-system-prompt.patch
```

Use `0002-magpie-system-prompt-transport.patch` for the Magpie plugins checkout. Build or install the patched Vibe checkout following its upstream instructions, then configure the provider's `VIBE_ACP_PATH` to that checkout's `vibe-acp` executable. Load the patched provider from its local source directory using Magpie's plugin installation flow. Validate a new conversation before routing normal client traffic through it.

The generated files under `.cache/patched/vibe` are a minimal test source set. A runnable Vibe build requires the complete upstream checkout and its dependencies. A bundled executable can contain frozen Python modules, so changing a `.py` file beside it may have no effect. Use a source-installed executable or rebuild the bundle.

### Installing against the published Vibe wheel

For Linux, the published Vibe wheel includes the Python ACP sources and the compiled runtime. After preparing this project's sources, install it into a dedicated environment and apply the verified files there.

```sh
uv venv --python 3.14 .cache/runtime
uv pip install --python .cache/runtime/bin/python --only-binary :all: --index-url https://pypi.org/simple mistral-vibe==3.2.0
.cache/runtime/bin/python scripts/install_runtime_patch.py --prepared-root .cache/patched/vibe
.cache/runtime/bin/vibe-acp --version
```

`install_runtime_patch.py` verifies the installed package version and the original ACP source hash before writing. It keeps a byte-for-byte backup alongside `agent.py` and supports repeating an already-completed installation. Run it with the environment's own Python so it locates the intended Vibe package.

For Docker, create that environment inside a persistent bind mount and use its container-visible executable path as `VIBE_ACP_PATH`. Install the patched provider from a separate local artifact directory. This keeps both the runtime and provider selection available after a container replacement. Keep plugin updates manual while using a local source patch.

For rollback, point the provider back to the original executable and original plugin artifact, then create a new conversation. For source checkouts, `git apply --reverse --check` followed by `git apply --reverse` can remove each patch after checking for local changes.

## Local extension contract

The patched ACP agent advertises this extension on its `initialize` response.

```json
{
  "_meta": {
    "vibe-system-bridge": {
      "version": 1,
      "systemPrompt": "override"
    }
  }
}
```

The relay sends client system text when it creates a session.

```json
{
  "method": "session/new",
  "params": {
    "cwd": "/example/workspace",
    "mcpServers": [],
    "_meta": {
      "vibe-system-bridge": {
        "version": 1,
        "systemPrompt": "Instructions supplied by the client application."
      }
    }
  }
}
```

The Vibe-side patch accepts the same metadata on `session/load`. Missing metadata keeps upstream prompt selection. Present metadata must contain version `1` and a nonblank string. Invalid metadata is rejected before creating or loading a session. The relay returns HTTP 503 when system text is supplied to an ACP peer that has no matching capability.

This project uses a private `_meta` extension for the pinned ACP SDK. The newer standard ACP `systemPrompt` capability is a separate protocol surface. A future migration should implement that standard after checking the SDK and agent versions together.

## Compatibility and limitations

The mapping operates on protocol fields. Clients that send system instructions through Magpie's supported Chat Completions, Responses, or Anthropic Messages endpoints can use the same bridge. Their product names play no part in prompt selection. Individual applications and their tool formats still require end-to-end tests.

System text changes produce a new relay conversation through the upstream conversation fingerprint. Sessions and client scopes keep independent prompts. Responses `developer` messages inserted mid-conversation may already have been converted to reminder text by Magpie before this provider sees them. Preserving the full sequence of distinct `system` and `developer` roles requires additional gateway work.

Each client tool inventory contributes its schema fingerprint to the MCP server's usage hint. Vibe includes this hint in its descriptor-cache identity, so two clients with different tool definitions get distinct cached descriptors while keeping the `host` tool namespace. This avoids a previous tool list being reused when a different application connects.

The patch changes local prompt transport and the host tool-cache identity. Provider authentication, service-side policies, model access, and metering remain governed by the upstream service.

## Repository layout

- `patches/` contains the two reviewable upstream diffs.
- `scripts/prepare.py` downloads verified test sources and materializes the patches.
- `scripts/install_runtime_patch.py` applies the prepared ACP files to a verified Vibe wheel installation.
- `tests/` checks metadata validation, the actual ACP launch arguments, client isolation, unsupported peers, session reuse, and the client tool/result round trip.
- `upstream.lock.json` records exact upstream commits and file hashes.
- `.github/workflows/ci.yml` runs the tests on Linux and Windows.

## Contributing

Keep each change focused on prompt transport and protocol compatibility. Reproduce failures with a synthetic prompt and mock tool before changing either patch. Run both test commands and update the upstream lock only when deliberately moving the supported baselines. Remove private prompts, account details, hostnames, and credentials from issue reports and patches.

Please report security-sensitive issues through the repository owner's private contact channel. Upstream-derived patch context retains the licenses recorded in `NOTICE` and `LICENSES/`. Original tooling and documentation use MIT.
