> 历史资料，适用于旧版 Prime MCP。当前安装和调用方式见 [Prime CLI](../README.md)。

# Prime MCP 中文使用指南

用 Prime MCP 将启元 Q1 接入同一台电脑上的腾讯 WorkBuddy。Mac 用户按下方步骤安装并配置 HTTP 连接。Windows 用户请参阅[在 Windows 上使用](#在-windows-上使用)。

## 在 Mac 上使用

准备 macOS 14 或更新版本（Apple 芯片或 Intel）、Node.js 22 或更新版本，以及安装包 `prime-mcp-1.1.5.tgz`。

准备 Q1 的 IP 地址、序列号（SN）、本机 SSH 私钥文件路径，以及用于核对的机器人 SSH 主机指纹。Mac 需要能通过网络访问 Q1，首次设置还需要联网下载 Python 运行环境和依赖。

### 1 安装 Prime MCP

在「终端」进入安装包所在目录，运行以下命令。

```sh
npm install -g --ignore-scripts ./prime-mcp-1.1.5.tgz
prime-mcp --version
```

如果 npm 提示 EACCES，且报错路径在 /usr/local 下，用管理员权限重试安装。安装完成后，用普通用户身份启动。

```sh
sudo npm install -g --ignore-scripts ./prime-mcp-1.1.5.tgz
/usr/local/bin/prime-mcp --version
```

### 2 首次启动

```sh
prime-mcp start
```

按提示填写 Q1 IP 地址、序列号和 SSH 私钥路径。SSH 用户名和端口可按回车接受默认值 run 和 22。设置会保存到 `~/.prime-mcp/config.json`。如果当前机器人需要认证，启动流程会提示输入私钥口令并核对 SSH 主机指纹。私钥没有口令时可直接回车。认证成功后会打开终端面板。

保持此终端运行，WorkBuddy 才能连接。需要停止服务时，在面板中按 Q 或 Ctrl-C。

### 3 接入腾讯 WorkBuddy

让 Prime MCP 保持运行。在第二个终端生成连接配置，然后打开 WorkBuddy 的配置文件。

```sh
prime-mcp config
open -e ~/.workbuddy/mcp.json
```

将命令输出中的 qiyuan-q1 条目复制到文件现有的 mcpServers 对象中。如果已有同名条目，替换该条目。保留其他连接器。若配置文件尚未创建，可将完整的命令输出保存到该路径。

默认端口下，生成的配置结构如下。实际配置请复制命令输出，其中的 Authorization 已填入本机令牌。

```json
{
  "mcpServers": {
    "qiyuan-q1": {
      "type": "streamableHttp",
      "url": "http://127.0.0.1:8787/mcp",
      "headers": { "Authorization": "Bearer YOUR_GENERATED_TOKEN" },
      "timeout": 120000
    }
  }
}
```

保存文件后，在 WorkBuddy 中重新连接 qiyuan-q1。Bearer 后面的令牌必须填写，并与当前服务使用的令牌一致。请勿公开含有令牌的配置或截图。

### 4 检查连接

```sh
prime-mcp check
```

看到 34 个工具，表示本机 MCP 服务可以连接。接着在 WorkBuddy 中查询 Q1 的型号和序列号，确认机器人连接也正常。

### Mac 常见问题

连接被拒绝：确认 prime-mcp start 仍在运行，并核对 WorkBuddy 的 URL。如果启动时指定了 --port，生成配置和执行检查时使用相同的端口。

出现 401 Unauthorized：重新运行 prime-mcp config，复制完整的 Authorization 值。

工具可见但机器人连不上时，先确认电脑能访问 Q1。若主机指纹发生变化，请先向设备管理员核实。需要重新认证时，停止当前服务，再运行 `prime-mcp start --reauth`。

## 在 Windows 上使用

准备 Windows x64、Node.js 22 或更新版本，以及同一个 `prime-mcp-1.1.5.tgz` 安装包。确认电脑能访问 Q1，并准备机器人的 IP 地址、序列号和 SSH 私钥文件路径。首次启动需要联网下载 Python 运行环境和依赖。

### 1 安装并启动

在 PowerShell 中进入安装包所在目录，运行以下命令。

```powershell
npm.cmd install -g --ignore-scripts .\prime-mcp-1.1.5.tgz
prime-mcp.cmd --version
prime-mcp.cmd start
```

按提示填写 Q1 信息。SSH 私钥路径可以填写本机绝对路径，例如 `C:\Users\你的用户名\.ssh\id_ed25519`。SSH 用户名和端口可按回车接受默认值 `run` 和 `22`。设置会保存到 `%USERPROFILE%\.prime-mcp\config.json`。如需认证，`start` 会提示输入私钥口令并核对 SSH 主机指纹。看到终端面板后，保持该窗口运行。

### 2 接入 WorkBuddy

另开一个 PowerShell 窗口，生成配置并打开 WorkBuddy 的配置文件。

```powershell
prime-mcp.cmd config
notepad.exe "$env:USERPROFILE\.workbuddy\mcp.json"
```

将生成的 `qiyuan-q1` 条目复制到 WorkBuddy 配置的 `mcpServers` 对象中。如果已有同名条目，替换它并保留其他连接器。Windows 和 Mac 使用相同的 HTTP 配置结构，默认地址为 `http://127.0.0.1:8787/mcp`。请复制完整的 `Authorization` 值。

### 3 检查连接

在 WorkBuddy 中启用或重新连接 `qiyuan-q1`，然后运行 `prime-mcp.cmd check`。看到 34 个工具后，可以在 WorkBuddy 中查询 Q1 的型号和序列号，确认机器人连接。

## 更换机器人或重新认证

更换机器人时，运行 `prime-mcp setup`，Windows 使用 `prime-mcp.cmd setup`。按提示输入新机器人的信息，保存后运行 `prime-mcp start`。如果只是修改当前机器人的配置，方括号内显示的值可按回车沿用。启动时若提示核对 SSH 主机指纹，请与设备管理员提供的信息比对。

如需重新认证，停止当前服务后运行 `prime-mcp start --reauth`，Windows 使用 `prime-mcp.cmd start --reauth`。需要单独输入私钥解锁口令时，启动时加上 `--separate-passphrase`。
