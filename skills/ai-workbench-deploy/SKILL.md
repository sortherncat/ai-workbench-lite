---
name: ai-workbench-deploy
description: 探测本机主流 Agent CLI 与 API Key 可用性，生成 ai-workbench-lite 的项目级 MCP/Skill 接入配置（DeepSeek Harness / Codex / Cursor / WorkBuddy / Claude Code / Antigravity），绝不修改全局配置。触发词：自动部署、接入 MCP、部署工作台、deploy workbench。
---

# AI Workbench Deploy

为 `ai-workbench-lite` 执行环境探测与一键部署。适用于任何支持 `SKILL.md` 的 Agent。

## 何时使用
- 用户要求"接入/部署/初始化 ai-workbench-lite"或"生成 MCP 配置"。
- 需要确认本机装了哪些编码 Agent、哪些模型 Key 可用。

## 硬性安全规则
1. **绝不打印、存储或回显任何 API Key 的值**——只报告"已设置/未设置"。
2. **绝不修改用户全局/宿主配置**（如 `~/.codex/config.toml`、`~/.claude.json`）。只写项目内 `config/`。
3. 不覆盖已存在的文件；若存在则跳过并告知用户。
4. 不向生成文件写入任何个人路径、邮箱或密钥明文。

## 执行步骤
1. 定位脚本：项目根目录下的 `scripts/detect_and_setup.py`。
2. 先探测（默认 dry-run，不写文件）：
   ```bash
   python3 scripts/detect_and_setup.py --dry-run
   ```
3. 向用户汇报：已安装 CLI、各 Key 的布尔状态、检测到的宿主、将生成的文件清单。
4. 用户确认后执行生成：
   ```bash
   python3 scripts/detect_and_setup.py --apply
   ```
5. 验证：
   ```bash
   python3 -m py_compile scripts/detect_and_setup.py
   python3 scripts/detect_and_setup.py --dry-run
   ```
6. 告知用户把 `config/generated_mcp_snippets/` 中对应宿主的片段**手动合并**到宿主 MCP 配置（追加，不要替换）。

## 输出文件
- `config/models.yaml`：provider 配置，Key 仅以环境变量名引用（如 `DEEPSEEK_API_KEY`），无明文。
- `config/generated_mcp_snippets/`：6 份宿主片段 + `_INDEX.md`
  - `deepseek_harness.json`、`codex.toml`、`cursor.json`、`workbuddy.json`、`claude_code.json`、`antigravity.json`

## 宿主对照
| 宿主 | CLI | 片段 |
| --- | --- | --- |
| DeepSeek Harness | `dsh` | `deepseek_harness.json` |
| Codex | `codex` | `codex.toml` |
| Cursor | `cursor` | `cursor.json` |
| WorkBuddy / CodeBuddy | `codebuddy` / `cbc` | `workbuddy.json` |
| Claude Code | `claude` | `claude_code.json` |
| Antigravity | `agy` | `antigravity.json` |

## 失败处理
- 脚本不存在：停止并报告路径，不要自行发明脚本。
- `--apply` 因权限失败：报告错误，不改用 sudo，不写全局目录。
- PyYAML 缺失属正常：脚本使用内置 YAML 渲染器回退。
