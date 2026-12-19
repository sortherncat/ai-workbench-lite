# AI Workbench Lite

轻量、宿主无关的 Agent 工作台与桌宠：自动探测本机编码 Agent，生成标准 MCP/Skill 接入片段，把多模型调用收敛为可观测的调用树，并附带一个原生 Swift 低内存桌宠。

## 特性

- 一键探测 6 大宿主 CLI 与 3 类模型 Key（**只判存在，绝不读值**）
- 项目级配置生成，绝不改动全局配置
- P0–P3 防回调地狱护栏
- 0-Token 实时调用树看板（纯本地遥测，不消耗模型 Token）
- 原生 Swift 桌宠，`skin.json` / `pet.json` 换肤，兼容 Petdex / dsh-pet / VPet / itch.io CC0 素材

## 架构

```mermaid
flowchart LR
  subgraph Hosts[主流宿主]
    DS[DeepSeek Harness · dsh]
    CX[Codex · codex]
    CU[Cursor · cursor]
    WB[WorkBuddy · codebuddy/cbc]
    CC[Claude Code · claude]
    AG[Antigravity · agy]
  end
  Hosts -->|MCP / SKILL.md| Core[AI Workbench Lite]
  Core --> Guard[P0–P3 护栏 / 统一调度器]
  Guard --> Prov[模型提供方<br/>DeepSeek · OpenAI · Anthropic]
  Guard --> Board[0-Token 调用树看板]
  Guard --> Pet[Swift 桌宠]
  Pet --> Skin[skin.json / pet.json]
  Prov --> Key[环境变量 Key<br/>永不落盘 / 打印]
```

## 3 分钟一键部署

```bash
# 1. 探测（默认 dry-run，不写任何文件）
python3 scripts/detect_and_setup.py --dry-run

# 2. 生成项目级配置（只写 config/，不碰全局配置）
python3 scripts/detect_and_setup.py --apply

# 3. 验证
python3 -m py_compile scripts/detect_and_setup.py
python3 scripts/detect_and_setup.py --dry-run
```

生成物位于 `config/`：`models.yaml` 与 `generated_mcp_snippets/`。把对应宿主的片段**手动合并**进宿主 MCP 配置（追加，不要替换）；密钥以环境变量名引用，文件中不含明文。

## 跨宿主兼容表

| 宿主 | CLI | MCP 片段 | 建议配置位置 |
| --- | --- | --- | --- |
| DeepSeek Harness | `dsh` | `deepseek_harness.json` | `~/.config/deepseek-harness/mcp.json` |
| Codex | `codex` | `codex.toml` | `~/.codex/config.toml` |
| Cursor | `cursor` | `cursor.json` | `<project>/.cursor/mcp.json` |
| WorkBuddy / CodeBuddy | `codebuddy` / `cbc` | `workbuddy.json` | `~/.codebuddy/mcp.json` |
| Claude Code | `claude` | `claude_code.json` | `<project>/.mcp.json` |
| Antigravity | `agy` | `antigravity.json` | `~/.config/antigravity/mcp.json` |

## P0–P3 防回调地狱

四级护栏，把嵌套异步/委托收敛成扁平、可取消、可观测的调用链。

| 级别 | 目标 | 规则 |
| --- | --- | --- |
| **P0** | 消除嵌套回调 | 统一 `async/await`，禁止超过 1 层嵌套回调或 `.then` 链 |
| **P1** | 单入口调度 | 所有工具调用经统一 dispatcher，工具不得直接调用工具 |
| **P2** | 上下文隔离 | 子任务在独立 context 执行，委托深度上限可配置 |
| **P3** | 可观测性 | 全链路打点，调用树可回溯、可重放 |

P0/P1 为强制项（合入前校验），P2/P3 为运行期增强。

## 0-Token 实时调用树看板

看板读取本地事件流（SSE/WebSocket）渲染实时调用树，不调用模型、不消耗 Token。每个节点记录 `span_id`、父节点、耗时、工具名与状态；支持按 P0–P3 护栏命中过滤，并能一键展开嵌套链路定位回调热点。

## 原生 Swift 低内存桌宠

原生 Swift 实现，常驻内存目标 < 64 MB：仅按当前状态解码所需帧，闲置时释放未用 sprite。内置默认皮肤位于 `pet/skins/default/`（`idle.png` / `working.png` / `alert.png`）。

### `pet.json` — 状态与动画

```json
{
  "id": "default",
  "name": "Desk Companion",
  "size": [128, 128],
  "anchor": "bottom-right",
  "states": ["idle", "working", "alert"],
  "animations": {
    "idle": {"frames": 4, "fps": 8},
    "working": {"frames": 4, "fps": 12},
    "alert": {"frames": 2, "fps": 6}
  }
}
```

### `skin.json` — 贴图与配色

```json
{
  "name": "Default",
  "license": "CC0-1.0",
  "sprites": {
    "idle": "pet/skins/default/idle.png",
    "working": "pet/skins/default/working.png",
    "alert": "pet/skins/default/alert.png"
  },
  "palette": {"accent": "#7C5CFC"},
  "memory_budget_mb": 64
}
```

### 换肤 / 素材导入指南

| 来源 | 导入方式 |
| --- | --- |
| **Petdex** | 下载 CC0 精灵包，按 `states` 映射帧，放入 `pet/skins/<name>/` |
| **dsh-pet** | 复制精灵与 `pet.json`，对齐状态名后改 `skin.json` 的 `sprites` |
| **VPet** | 将 Live2D/精灵导出为 PNG 序列帧，缩放到 `size` 指定尺寸 |
| **itch.io** | 筛选 CC0 素材，下载后置于 `pet/skins/<name>/`，新建 `skin.json` |

通用步骤：准备等尺寸 PNG 帧 → 写入 `skin.json` / `pet.json` → 启动时选择皮肤。请遵守素材原始许可，仅导入 CC0 或已授权内容。

## License

MIT © 2026 sortherncat
