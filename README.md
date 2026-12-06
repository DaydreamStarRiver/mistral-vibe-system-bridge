# Mistral Vibe System Bridge

简体中文 | [English](README.en.md)

让第三方客户端通过 Magpie 使用 Mistral Vibe 时，能够把自己的系统提示词传入 Vibe 运行时的 `system_prompt` 字段。

上游 Magpie Vibe 插件会将客户端的系统提示词包在 `<instructions>` 中，作为 ACP 用户消息的一部分发送。本项目提供两份补丁，将这段文本改为通过会话元数据传递，再映射到 `SessionOptions.system_prompt`。该配置类型与 Vibe App Server 的 `agentConfig.systemPrompt` 相同，文本由 Vibe 运行时组装进模型的系统消息。

目前属于实验性源码补丁。2026 年 12 月 6 日已在 Magpie v0.1.5831、v0.1.5832 和 Vibe 3.2.0 的组合上完成真实接口验收，使用 DeepSeek 模型验证了系统指令和客户端工具调用，DSH 用户端也已实测通过。其他客户端的具体版本及工具格式需要分别验收。

## 工作原理

```mermaid
sequenceDiagram
    participant Client as 第三方客户端
    participant Gateway as Magpie 网关
    participant Relay as 打补丁后的 Vibe 插件
    participant ACP as 打补丁后的 vibe-acp
    participant Runtime as Vibe 运行时
    Client->>Gateway: Chat / Responses / Anthropic 请求
    Gateway->>Relay: 统一后的 system、messages、tools
    Relay->>ACP: initialize
    ACP-->>Relay: 通过 _meta 声明扩展能力
    Relay->>ACP: session/new，携带 _meta.systemPrompt
    ACP->>Runtime: SessionOptions(system_prompt=客户端指令)
    Relay->>ACP: session/prompt，传递用户消息和历史
    Runtime-->>Client: 经网关返回回复与客户端工具调用
```

Vibe 运行时仍会组装自身的核心运行指引和能力说明。客户端提示词内部的项目指令等结构也会保留。工具由调用方客户端在自己的执行环境中运行，结果经网关交回 Vibe。

## 支持的版本

| 组件 | 源码基准 | 对应补丁 |
| --- | --- | --- |
| Mistral Vibe | v3.2.0，提交 `4f1f29beb9586757b1015728913f842bfb1f9def` | `patches/0001-vibe-acp-host-system-prompt.patch` |
| Magpie 社区 Vibe 插件 | v0.1.3，提交 `1e710d1d24494dfe1a0969dca9d5e244f049e6b5` | `patches/0002-magpie-system-prompt-transport.patch` |

`upstream.lock.json` 记录了准备测试所需的上游提交和每个文件的 SHA-256。升级基准版本时，需要重新检查补丁并运行测试。

部署验收使用了官方 Magpie v0.1.5831 和 v0.1.5832 Docker 镜像。修改后的插件与 Vibe 运行时放在持久化配置卷中，替换网关容器后仍可使用。

## 快速验证

准备 Python 3.12 或以上版本、Node.js 22 或以上版本和 Git。测试工具使用标准库，无需额外安装 Python 包或 npm 依赖。

```sh
git clone https://github.com/DaydreamStarRiver/mistral-vibe-system-bridge.git
cd mistral-vibe-system-bridge
python scripts/prepare.py
python -m unittest discover -s tests -v
npm test
```

准备脚本通过 HTTPS 下载固定版本的公开源码，并校验每个文件的哈希。无法访问 `raw.githubusercontent.com` 时，会尝试 GitHub Contents API。离线测试使用模拟 ACP 进程、测试密钥和本地 MCP 进程。

后续可使用缓存运行。

```sh
python scripts/prepare.py --offline
```

下载内容和打补丁后的源码位于 Git 忽略的 `.cache/` 中。脚本会检查缓存和生成文件是否发生变化。修改补丁后，先将对应的 `.cache/patched/<组件名>` 目录移到别处，再重新准备。

测试覆盖元数据校验、真实 ACP 方法向运行时传参、客户端会话隔离、能力握手、连续对话、流式回复，以及客户端工具调用和结果回传。GitHub Actions 在 Linux 和 Windows 上运行这些测试。

## 安装补丁

两端需要配套安装。Vibe 端负责接收会话系统指令，Magpie 插件端负责发送这些指令并检查扩展能力。

### 方式一，在完整源码工作区应用

分别拉取上表中固定提交的完整源码，在对应仓库根目录使用补丁文件的绝对路径。

Mistral Vibe 仓库执行以下命令。

```sh
git apply --check /path/to/mistral-vibe-system-bridge/patches/0001-vibe-acp-host-system-prompt.patch
git apply /path/to/mistral-vibe-system-bridge/patches/0001-vibe-acp-host-system-prompt.patch
```

Magpie plugins 仓库执行以下命令。

```sh
git apply --check /path/to/mistral-vibe-system-bridge/patches/0002-magpie-system-prompt-transport.patch
git apply /path/to/mistral-vibe-system-bridge/patches/0002-magpie-system-prompt-transport.patch
```

按 Vibe 上游说明构建或安装修改后的源码，将插件进程的 `VIBE_ACP_PATH` 指向这套环境中的 `vibe-acp` 可执行文件。再通过 Magpie 的本地插件安装流程加载修改后的插件目录，并用新会话验证。

`.cache/patched/vibe` 只包含测试所需的源码文件。构建完整 Vibe 需要完整上游工作区及其依赖。官方打包可执行文件可能内置冻结的 Python 模块，旁边的 `.py` 文件未必会被加载，因此应使用从源码安装的环境，或重新构建可执行文件。

### 方式二，修改已发布的 Vibe wheel

Linux 上发布的 Vibe wheel 包含 ACP Python 源码和编译后的运行时。先完成本项目的源码准备，再创建独立环境并安装固定版本。

以下命令适用于 Linux，需预先安装 `uv`。

```sh
uv venv --python 3.14 .cache/runtime
uv pip install --python .cache/runtime/bin/python --only-binary :all: --index-url https://pypi.org/simple mistral-vibe==3.2.0
.cache/runtime/bin/python scripts/install_runtime_patch.py --prepared-root .cache/patched/vibe
.cache/runtime/bin/vibe-acp --version
```

`install_runtime_patch.py` 会校验已安装的包版本及原始 ACP 源码哈希，再写入准备好的补丁文件。原始 `agent.py` 会备份在同一目录，已完成的安装可以重复执行。运行脚本时须使用目标环境自己的 Python，以便定位正确的 Vibe 安装目录。

随后仍需安装修改后的 Magpie 插件，并将 `VIBE_ACP_PATH` 指向这个环境的可执行文件。

### Docker 部署

在容器的持久化挂载目录中创建 Vibe 环境，使用容器内可见的可执行文件路径设置 `VIBE_ACP_PATH`。修改后的插件也应放在独立的本地目录中。这样替换网关容器后，运行时文件与插件配置仍然保留。

使用本地补丁期间，插件升级由维护者手动执行，以便先检查新版本兼容性。

### 回退

将插件切回原来的可执行文件和原插件目录，再创建新会话。源码工作区可以先执行 `git apply --reverse --check`，确认能够回退后，再执行 `git apply --reverse` 移除相应补丁。

## 扩展协议

本项目针对固定版本的 ACP SDK 使用私有 `_meta` 扩展。修改后的 ACP Agent 会在 `initialize` 响应中声明以下能力。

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

插件在创建会话时携带客户端的系统指令。

```json
{
  "method": "session/new",
  "params": {
    "cwd": "/example/workspace",
    "mcpServers": [],
    "_meta": {
      "vibe-system-bridge": {
        "version": 1,
        "systemPrompt": "由客户端应用提供的系统指令。"
      }
    }
  }
}
```

Vibe 端也接受 `session/load` 中的同一份元数据。省略元数据时沿用上游提示词选择逻辑。提供元数据时，`version` 必须为整数 `1`，`systemPrompt` 必须为非空白字符串。参数不合法会在创建或加载会话前返回错误。

如果请求包含系统指令，而 ACP Agent 未声明匹配的扩展能力，插件会返回 HTTP 503，提示安装配套补丁。

新版 ACP 标准已经定义了自己的 `systemPrompt` 能力。后续迁移到标准字段时，需要同时检查 SDK 与 Agent 实现的支持情况。

## 兼容范围与已知限制

桥接依据请求字段工作。通过 Magpie 支持的 Chat Completions、Responses 或 Anthropic Messages 入口发送系统指令的客户端，都可以使用这套映射。具体客户端版本及其工具格式需要分别完成端到端验证。

系统指令发生变化时，上游会话指纹机制会创建新的桥接会话。不同会话及客户端作用域保存各自的提示词。Responses 对话中途追加的 `developer` 消息，在到达插件前可能已被 Magpie 转为提醒文本。完整保留多层 `system` 和 `developer` 消息的顺序，需要进一步修改网关。

插件将客户端工具定义的哈希加入 MCP 服务器的使用提示。Vibe 会把这个提示计入工具目录缓存的标识，因此工具定义不同的客户端会使用不同的缓存，同时沿用 `host` 工具命名空间。这能避免切换应用后复用上一套工具列表。

本项目调整本地提示词传递及工具目录缓存标识。账户鉴权、上游服务政策、模型访问权限和用量计费仍由服务端决定。

## 目录结构

| 路径 | 用途 |
| --- | --- |
| `patches/` | 两端的上游源码补丁 |
| `scripts/prepare.py` | 下载并校验固定源码，生成打补丁后的测试文件 |
| `scripts/install_runtime_patch.py` | 向经过校验的 Vibe wheel 安装目录应用 ACP 补丁 |
| `tests/` | ACP 参数映射、会话隔离、协议兼容及工具回传测试 |
| `upstream.lock.json` | 上游提交与文件哈希 |
| `.github/workflows/ci.yml` | Linux 和 Windows 自动测试 |

## 参与维护

每次修改尽量聚焦提示词传输或协议兼容性。先用测试提示词和模拟工具复现问题，再修改补丁。提交前运行 Python 与 Node.js 两组测试；调整支持版本时，再同步更新上游锁定文件。

提交 Issue、日志或补丁前，请移除私有提示词、账户信息、主机地址和凭据。涉及安全的问题可通过仓库维护者的私密联系渠道报告。

## 许可证

本项目原创工具、测试与文档采用 MIT 许可证，见 [LICENSE](LICENSE)。

补丁引用的上游代码保留各自的版权与许可条款。Mistral Vibe 采用 Apache-2.0，Magpie 社区 Vibe 插件采用 MIT，具体声明见 [NOTICE](NOTICE) 和 [LICENSES](LICENSES/)。
