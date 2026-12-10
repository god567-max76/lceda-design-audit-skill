# 官方 lceda-pro CLI / MCP 只读采集规范

> 本文件是 `scripts/collect_from_cli.py` 的**唯一事实来源**。
> 所有命令与 API 签名均已在 **JLCEDA Pro 4.1.126.e878aa07**（2026-12-09）上实机核验。
> **未核验的接口一律不得写入脚本**——这是本 Skill 的第一铁律。

## 核验方法

```bash
lceda-pro --help                 # 顶层命令与全局参数
lceda-pro <command> --help       # 单命令契约
lceda-pro doc api --search <kw>  # 按关键词查 API
lceda-pro doc api --class-name <类名> --method-name <方法名>   # 查精确签名
lceda-pro doc format --search <kw>                            # 查 eprj3 文件格式
```

`doc api` 返回 `visibility`（`public` / `beta`）与 `deprecated` 字段——**这是判断能否调用的唯一依据**，
不得凭文档措辞或记忆推断。

## 四条铁律

### 1. 先探活、再采集

任何 `invoke` 之前必须依次通过：

| 步骤 | 命令 | 通过条件 |
| --- | --- | --- |
| 探活 | `lceda-pro doctor` | `ok == true` 且 `value.connected != false` |
| 模式 | `lceda-pro mode query` | `mode` 为 `OFFLINE` 或 `HALF_OFFLINE` |
| 会话 | `lceda-pro session list` | 返回非空数组，能取到 `id` |

任一不满足：立即返回结构化错误码，**不做任何 `invoke`**。

> 实测：`mode query` 返回 `{"mode":"HALF_OFFLINE"}`；未打开编辑器时 `session list` 返回 `[]`，
> 此时必须报 `no_open_session` 并提示用户先在桌面端打开工程。

### 2. 严禁凭记忆猜官方 API

- 签名必须来自 `doc api --class-name ... --method-name ...` 的实际输出。
- **仅调用 `visibility: public` 的只读接口**。
- **零调用任何 BETA 几何 API**；本 Skill 进一步收紧为：**默认不调用任何 BETA 接口**。
- 官方即将推出自有 Agent，接口可能变动——每次升级客户端后必须重新核验本文件。

### 3. 双层返回值核验（关键）

`lceda-pro invoke` 的官方说明原文：

> `ok:true` means the code ran, **not that the operation succeeded**

因此核验分两层：

| 层 | 检查 | 失败处理 |
| --- | --- | --- |
| 1. 封装层 | `ok == true` | `envelope_not_ok` |
| 2. 业务层 | `value` 存在且非 `null` | `value_missing` |

**业务成功与否必须在被调用的源码内部自行校验并 `throw`**——`collect_from_cli.py` 的
`JS_SOURCES` 中每段源码都遵循这一模式（例如 netlist 为空、JSON 不可解析、DRC 未返回数组时抛错）。

### 4. 严格只读与会话安全

- 采集阶段**只读不写**：不修改工程文件，不写盘。
- **严禁**调用 `session close` / `session abort` / `stop`——会销毁用户未保存的修改。
  `pick_session()` 优先选择 `origin == "user"` 的会话，避免干扰 CLI 自建窗口。
- **严禁**将 MCP 服务暴露到 `127.0.0.1` 之外（`--mcp http --port` 仅限本机回环）。
- **严禁**调用 `activate` 抢占用户焦点。

## 已核验的只读接口白名单

| 键 | 调用 | visibility | 说明 |
| --- | --- | --- | --- |
| `board_info` | `eda.dmt_Board.getCurrentBoardInfo()` | `public` | 取工程/板子名 |
| `netlist` | `eda.sch_Netlist.getNetlist({ type: 'JLCEDA' })` | `public`（**deprecated**） | 主数据来源 |
| `drc_summary` | `eda.sch_Drc.check(true, false, true)` | **`beta`** | 默认**不调用**，需 `--with-drc` 显式开启 |

### 关于 netlist 接口的取舍（必须知情）

- `SCH_Netlist.getNetlist` 标记为 **deprecated**，官方推荐替代品
  `SCH_ManufactureData.getNetlistFile` 标记为 **beta**。
- 本 Skill 选择 **deprecated 但非 beta** 的前者：稳定优先于"最新"。
- 官方原文：默认 `JLCEDA` 格式返回 **JSON，连接关系在 `components[].pins` 里，没有顶层 `nets` 字段**；
  需要按网络分组的文本网表须显式传 `Protel2`，**两者字段集合不同，不能当作同一份数据解析**。
- `type` 必须传**枚举值**（`'JLCEDA'` 而非 `'JLCEDA_PRO'`），否则抛 `SYS_ApiError`（`INVALID_PARAM`），
  不会静默返回空字符串。
- **S0 待办**：向官方确认 deprecated 接口的存续期；若 `getNetlistFile` 转正为 public，则切换并更新本文件。

### 关于 DRC 接口

`SCH_Drc.check(strict, userInterface, includeVerboseError)` 为 **beta**：

- `includeVerboseError=true` 返回 `ISCH_DrcError` 数组，可按 `type` 区分
  `'fatalError'` / `'error'` / `'warn'`。
- `strict=true` 时 **warning 也计为不通过**，这是预期行为而非缺陷。
- 原理图中刻意保留的未连接引脚（`CHECKFLOATPIN`）会触发 warning。

因属 beta，本 Skill **默认不调用**；报告中的"官方 DRC = 0 报错"对照锚点仅在 `--with-drc` 时提供，
否则标注 `official_drc_summary.available = false`。

## 结构化错误码

| 错误码 | 含义 | Agent 处理 |
| --- | --- | --- |
| `cli_not_found` | PATH 中找不到 `lceda-pro` | 走离线通道 |
| `doctor_failed` / `envelope_not_ok` | 封装层失败 | 走离线通道 |
| `session_not_connected` | `connected: false` | 提示启动桌面客户端，或走离线通道 |
| `mode_unsupported` | 模式非 offline / half-offline | 提示切换模式，不静默降级 |
| `no_open_session` | `session list` 为空 | 提示先打开工程 |
| `version_too_low` | bridge 版本低于下限 | 提示升级，不降级 |
| `invoke_failed` / `value_missing` / `business_failed` | 调用或业务层失败 | 走离线通道 |
| `timeout` | 超时 | 走离线通道 |
| `fallback_failed` | 离线降级也失败 | 停止并报人 |

## 平台坑（实测）

- **PowerShell 无法捕获本程序 stdout**。`$x = & lceda-pro --help` 与 `> out.txt` 均得到空。
  必须用 `cmd` / Git Bash / Python `subprocess` 调用。
- **Windows 命令行长度上限约 32 KB**：过大的 `--code` 会在 spawn 阶段以 `ENAMETOOLONG` 失败且
  **不返回 JSON 封装**。大段源码必须走 `--code-file`（`-` 表示 stdin）。
- `--timeout` 是**调用预算（毫秒）**，超时后 CLI 返回 `REQUEST_TIMEOUT`，但**代码不会被中断**，
  可能继续在编辑器中运行。
- 未知的全局参数返回 `UNKNOWN_FLAG`（如 `lceda-pro --version` 不存在）。

## eprj3 离线格式（`doc format` 核验）

- 文件为**按行组织的记录**，一行一条，每条带 `type` 判别字段
  （如 `type:"META"` / `"ATTR"` / `"TEXT"` / `"COMPONENT"` / `"NET"` / `"PAD_NET"`）。
- 原理图属性落在 `TSchAttr`（`type:"ATTR"`）：**网络名、位号、器件/符号 uuid、引脚名号**
  都挂在它身上，通过 `key` / `value` / `parentId` 关联。
- `TNet`（`type:"NET"`）**只承载网络级附加设置**（网络类型、颜色、差分对、等长组），
  **不描述连接关系**——不能拿它重建网表。
- `TPadNetWire`（`type:"PAD_NET"`）是 PCB 侧「器件实例焊盘 ↔ 网络」映射表。
- `TPart` 处理多部件符号，`TMSchComponent.partId` 指向它。
- PCB 族坐标与长度单位为 **1 mil**。
- eprj3 本地文件夹工程使用 **Y 轴向上**（`TYAxisDirection = up`），云格式为向下。

> **S0 必做**：`parse_eprj3.py` 的记录映射必须对照真实 `.esch2` 逐字段锁定，
> 并用官方 `format validate` 与官方网表导出做交叉断言。未对齐前不得信任拓扑级结论。

## 网表一致性交叉核验（S0 必做）

```bash
# 通道一：官方网表
lceda-pro invoke --session <id> --code-file netlist.js > official_netlist.json

# 通道二：离线解析
python scripts/parse_eprj3.py --project <dir> --out offline_ir.json
```

逐条比对 `offline_ir.json` 的 `nets` 与官方网表的引脚-网络关系，**零漏连**后才能进入上层 Prompt 调优。

## 与双通道同构的关系

| 场景 | 优先通道 | 原因 |
| --- | --- | --- |
| Agent 实时画图 / 改图后自检 | 通道一（CLI / MCP） | 直接读取运行中工程的最新状态 |
| 双版本 V1→V2 对比 | 通道二（`.eprj3` 解析） | 单会话难以同时挂载两份历史版本 |
| 评委复现 / CI / 无客户端环境 | 通道二（`.eprj3` 解析） | 评审环境未必安装桌面客户端 |

两条通道产出的 `circuit_ir.json` **必须 100% 同构**；下游脚本与 Prompt 不得区分来源，
只能通过 `data_source` 字段标注。
