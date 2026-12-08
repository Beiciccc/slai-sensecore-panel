# HTTP 接口与快照格式

本文描述 `scpanel/server.py` 实际提供的接口，版本 0.2.0。前端页面、macOS 外壳和你自己的脚本都通过这些接口取数据。
所有接口都只在本机 `127.0.0.1` 上提供，返回 UTF-8 JSON（导出接口除外）。

## 启动与发现

`python3 -m scpanel serve` 启动后在终端打印带令牌的链接。加 `--announce` 时，就绪后在标准输出打印且只打印一行：

```json
{"event": "ready", "port": 54321, "token": "<随机令牌>", "url": "http://127.0.0.1:54321/?t=<随机令牌>"}
```

令牌由 `secrets.token_urlsafe(24)` 在每次启动时生成，在进程退出前一直有效，不写入任何文件，也不写进日志（请求日志只记录路径，不记录查询串）。
启动时还会另外生成一个同样长度的随机 cookie 密钥，见下文。

没有加 `--no-browser` 时，`serve` 打开默认浏览器用的链接是 `http://127.0.0.1:<端口>/?c=<一次性启动码>`，不带令牌（见下文“一次性启动码”）。
Windows 和 Linux 桌面应用（`python3 -m scpanel app`）在自己的进程里运行同一个服务，不打印链接，也不支持 `--announce`；
它打开面板窗口和“在浏览器中打开”用的也是一次性启动码。它的“重启后端”尽量沿用原来的端口：端口没变时沿用原来的令牌和 cookie 密钥；
换了端口时两者都换新，因为旧窗口还会一直把令牌发往旧端口，之后占用那个端口的程序就能拿到它。

## 访问控制

| 规则 | 不满足时 |
|---|---|
| `Host` 头必须是 `127.0.0.1:<端口>` 或 `localhost:<端口>`（所有请求） | `403 {"error":"forbidden host"}` |
| `GET /api/*` 需要有效的 cookie `scpanel_t_<端口>` 或请求头 `X-SCPanel-Token`，`/api/health` 例外 | `401 {"error":"unauthorized"}` |
| `/static/*` 同样需要 cookie 或请求头 | `401` |
| 所有 POST 必须带 `X-SCPanel-Token` 请求头。cookie 不行：它的值不是令牌，只能用于 GET | `403 {"error":"missing or invalid X-SCPanel-Token header"}` |
| POST 若带 `Origin`，必须是 `http://127.0.0.1:<端口>` 或 `http://localhost:<端口>` | `403 {"error":"forbidden origin"}` |
| POST 请求体不超过 64 KiB，且为合法 JSON（可以为空） | `413` / `400` |

页面入口：

- `GET /` 或 `GET /index.html`：带有效的 `?t=<令牌>` 或有效的 `?c=<一次性启动码>` 时设置 cookie
  `scpanel_t_<端口>=<cookie 密钥>; HttpOnly; SameSite=Strict; Path=/` 并返回页面；带有效的 cookie 或 `X-SCPanel-Token` 请求头时也返回页面；
  否则返回 401 和一个简短的说明页（“请从应用菜单或命令行打印的链接打开”）。
- cookie 的值是启动时单独生成的密钥，不是令牌，所以拿到 cookie 也不能发 POST。浏览器不按端口区分 cookie，
  名字里带上端口号后，同一台机器上的几个面板互不覆盖。解析 `Cookie` 头时逐项按 `;` 和 `=` 拆开，其他本地网页应用留下的格式不规范的 cookie 会被忽略。
- 只有当这次页面请求本身带了有效的 `?t=`、有效的 `?c=` 或请求头时，页面里的 `<meta name="scpanel-token" content="">` 才会填入令牌；
  只凭 cookie 打开的页面里它是空的。所以前端在拿到令牌（来自 meta 或 `?t=`）后把它存进 `localStorage` 的 `scpanel_token`
  （`localStorage` 按来源隔离，端口不同就互不可见），把 `?t=` 从地址栏去掉，之后的请求都用它加 `X-SCPanel-Token` 请求头。
  `?c=` 留在地址栏里也没关系：它已经用过，刷新页面时靠 cookie 和 `localStorage` 里的令牌。
  后端重启后令牌和 cookie 密钥都会换新（Windows、Linux 桌面应用的“重启后端”在端口不变时除外），同一端口上旧页面的请求会得到 401 或 403，
  页面顶部提示“会话已过期”，并继续显示最后一次取到的数据。
- 配置里 `ui.theme` 是 `light` 或 `dark` 时，返回的页面会写成 `<html lang="zh-CN" data-theme="…">`，第一帧就按保存的主题绘制。
- 演示模式下，返回的页面里 `<meta name="scpanel-demo" content="">` 填成 `1`，`<title>` 变成“SLAI 算力面板（演示数据）”。
  前端据此（拿到快照后改看快照里的 `demo`）在标题末尾加上同样的标记，例如“概览 · SLAI 算力面板（演示数据）”。
  Windows 桌面应用按这个标题区分正式副本和演示副本的窗口。
- `GET /favicon.svg`、`GET /favicon.ico`：图标，不需要令牌。
- `GET /static/<文件>`：`scpanel/web/` 下的静态文件。含 `..`、空段、反斜杠或解析后不在该目录内的路径一律 404。

### 一次性启动码（`GET /?c=<码>`）

程序自己启动浏览器时，链接会出现在浏览器进程的命令行里，并在浏览器运行期间一直可见；在 Linux 上任何用户都能从
`/proc/<pid>/cmdline` 读到。所以这类链接不带令牌，而是带一个一次性启动码：

- 启动码由 `PanelApp.issue_launch_code(ttl=120)` 生成（`secrets.token_urlsafe(18)`，24 个 URL 安全字符），
  `PanelApp.launch_url()` 返回 `http://127.0.0.1:<端口>/?c=<新码>`。同时最多保留 32 个未用的启动码，再多时丢掉最早的。
- 未用过、并且在 120 秒内（按单调时钟）的启动码与 `?t=<令牌>` 效果相同：返回 200，页面里填入令牌，并设置 cookie。
- 启动码在第一次匹配时就作废，不管它是否已经过期；并发请求同一个码时只有一个成功。用过、过期或不认识的启动码当作没带令牌：
  没有 cookie 时返回 401 说明页，有 cookie 时返回不含令牌的页面，都不设置 cookie。
- 同时带有效的 `?t=` 时以令牌为准，启动码不会被用掉。`Host` 头不对的请求在检查启动码之前就返回 403，也不会用掉启动码。
- Linux 上兑换启动码之前，服务先在 `/proc/net/tcp` 和 `/proc/net/tcp6` 里找到这个连接客户端一端的那一行，读出它的属主 uid。
  属于其他用户时当作没带启动码（没有 cookie 时返回 401 说明页，有 cookie 时返回不含令牌的页面，都不设置 cookie），
  启动码也不会被用掉，浏览器之后照样能用它打开页面。找不到这一行或读不了这些文件时照常兑换。其他系统不做这项检查。
- 启动码只对页面入口有效，不能用来访问 `/api/*`、`/static/*`，也不能放在 `X-SCPanel-Token` 请求头里。

启动码只能用一次，所以浏览器用过之后，从命令行读到它的人拿它没有用处。在浏览器用掉它之前，Linux 上其他用户的抢先兑换会被上面的 uid 检查拒绝；
macOS 和 Windows 上没有这项检查。uid 检查只针对启动码：`?t=` 链接、cookie 和令牌请求头不看连接属于谁，泄露后在谁手里都能用。
浏览器如果经由以其他用户身份运行的本地代理访问 `127.0.0.1`，启动码会被当作别人的请求拒绝（默认不会这样）。

所有响应都带：

```
Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'
X-Content-Type-Options: nosniff
X-Frame-Options: DENY
Referrer-Policy: no-referrer
Cache-Control: no-store
```

出错时返回 `{"error": "<说明>"}`，部分接口还带 `"kind"`（见文末“错误类型”）。

## 接口一览

| 方法和路径 | 说明 |
|---|---|
| `GET /api/health` | `{"ok": true, "version": "0.2.0"}`，不需要令牌 |
| `GET /api/about` | `{"version", "demo", "data_dir", "python"}` |
| `GET /api/snapshot` | 完整快照，见下文 |
| `GET /api/summary` | 菜单栏用的小摘要 |
| `GET /api/history?hours=24` | 运行/排队数量的历史样本 |
| `GET /api/waits?hours=24` | 排队时长统计 |
| `GET /api/jobs?scope=active\|recent&hours=24` | 任务列表 |
| `GET /api/job?name=<任务名>` | 现查一个任务的详情和 worker |
| `GET /api/events?after=<id>&limit=100` | 事件流 |
| `GET /api/config` | 当前完整配置 |
| `POST /api/config` | 部分更新配置 |
| `POST /api/refresh` | 立即采集一轮 |
| `POST /api/notify-test` | 发一条测试通知 |
| `GET /api/export?what=...&fmt=csv\|json` | 下载导出文件 |
| `GET /api/doctor` | 环境自检 |

### GET /api/summary

```json
{"status": "ok", "title": "...", "alerts": 0, "updated_at": "2026-12-07T21:33:28Z", "demo": false,
 "mine": {"running_gpus": 27, "queued_gpus": 2, "running_jobs": 5, "queued_jobs": 1},
 "ws":   {"running_gpus": 113, "queued_gpus": 23, "running_jobs": 33, "queued_jobs": 7}}
```

- `mine`：我的运行/排队数；没设置账号名时为 `null`。
- `status`：`setup`（没设置工作空间）；`error`（活跃任务这一源失败，并且从没成功过、或已连续失败 3 轮、或错误类型是 `auth`/`not_installed`）；
  `stale`（活跃任务还没成功过一次，或任一数据源过期）；其余为 `ok`。
- `title`：没设置工作空间时是 `"未设置"`；否则是 `"▶<运行中任务数> ⏳<排队中任务数>"`，
  设置了账号名时用“我的”数字，否则用全空间的数字。
- `alerts`：当前告警条数（快照里 `alerts` 的长度）。
- `updated_at`：活跃任务最近一次成功获取的 UTC 时间，从未成功时为空字符串。

### GET /api/history?hours=24

`hours` 取 1 到 `retention_days × 24`。每轮采集成功后写入一个样本，返回时按时间分桶求平均，最多 600 个点。

```json
{"hours": 24, "points": [
  {"t": 1796679208.6,
   "ws":   {"rj": 33, "rg": 113, "qj": 7, "qg": 23},
   "mine": {"rj": 5, "rg": 27, "qj": 1, "qg": 2, "res_g": 1},
   "c": {"gpu-cluster-a": {"rj": 13, "rg": 18, "qj": 2, "qg": 2,
                           "spot_rg": 15, "res_rg": 3, "spot_qg": 2, "res_qg": 0}},
   "afs_used": 1759218604441}
]}
```

`rj/rg` 是运行中的任务数/卡数，`qj/qg` 是排队中的任务数/卡数，`res_g` 是我在跑的标准卡数，`spot_*`/`res_*` 按资源类型拆分。
样本超过 600 个时才降采样，降采样后数值是桶内平均值，可能带小数，某个样本里没有的集群按 0 计。`afs_used` 是字节数，没有时为 `null`。

### GET /api/waits?hours=24

`hours` 取 1 到 168。统计本地数据库里开跑时间落在窗口内的任务，排队时长 = 开跑时间 − 创建时间，单位分钟。

```json
{"hours": 24,
 "clusters": {"gpu-cluster-a": {"ALL": {...}, "SPOT": {...}, "RESERVED": {...}}},
 "trend": [{"t": 1796594400, "c": {"gpu-cluster-a": {"p50": 19.4, "n": 5}}}]}
```

每个统计块：

```json
{"n": 39, "p50": 1.1, "p90": 5.2, "mean": 2.1, "max": 9.7,
 "hist": [{"lo": 0, "hi": 5, "n": 34}, {"lo": 5, "hi": 15, "n": 5}, ..., {"lo": 480, "hi": null, "n": 0}],
 "by_gpus": {"0": {"n": 15, "p50": 1.0, "p90": 7.9}, "1": {"n": 24, "p50": 1.2, "p90": 4.2}}}
```

直方图边界是 0、5、15、30、60、120、240、480 分钟和无穷大（`hi: null`）。`ALL` 包含资源类型未知的任务。
百分位用线性插值；没有样本时为 `null`。`trend` 按开跑时间所在的整点小时分组，`t` 是该小时的起点（epoch 秒）。

### GET /api/jobs

- `scope=active`（默认）：与快照里的 `jobs` 相同。
- `scope=recent&hours=N`：本地数据库里创建时间在最近 N 小时内（1 到 `retention_days × 24`）且已不活跃的任务，按创建时间倒序，最多 2000 条。

返回 `{"jobs": [任务, ...]}`，任务格式见下文“任务字段”。

### GET /api/job?name=<任务名>

任务名必须匹配 `^[a-z0-9][a-z0-9-]{0,62}$`，否则 400。没设置工作空间时 409。
现取 `sco acp jobs describe`，规范化后写回本地数据库；任务仍活跃时再现取 `sco acp jobs get-workers`。

```json
{"job": {任务字段...},
 "workers": [{"name": "pt-abc-...-worker-0", "resource": "N6lS(加速芯片:8, vCPU:176核, 内存:1840GiB)",
              "host_ip": "10.0.0.1", "pod_ip": "10.1.0.1", "phase": "Running"}]}
```

取 worker 失败时多一个 `"workers_error": "<说明>"`，`workers` 为空。任务不存在时 404（带 `kind: "not_found"`），其他 sco 错误 502。
worker 信息不保存。

### GET /api/events?after=<id>&limit=100

返回 id 大于 `after` 的事件，按 id 升序，`limit` 取 1 到 500。

```json
{"events": [{"id": 12, "t": 1796679207.8, "level": "info", "kind": "job_running",
             "title": "任务开始运行", "body": "...", "job": "pt-abc12345"}]}
```

事件类型见下文。macOS 外壳启动时先取最新 id 作为基线，之后每 15 秒用 `after` 轮询。
Windows、Linux 桌面应用不轮询这个接口：它和后端在同一个进程里，采集器产生事件时直接调用它的通知器。

### GET /api/config 与 POST /api/config

`GET` 返回完整配置（字段见 README 的配置表），包括 `ui`。`POST` 接受部分更新，例如：

```json
{"poll_seconds": 45, "notify": {"queue_long_minutes": 60}}
```

`notify` 里的键合并进现有设置，不会覆盖未提到的键；`ui` 则整个替换。未知键、类型不对或超出范围时返回 400 和中文说明，配置不变；
成功时返回新的完整配置，并唤醒采集线程按新配置立即跑一轮。只改 `ui` 时不唤醒采集线程、不重新同步，也不产生事件。
如果面板运行期间 `config.json` 被手动改过（按修改时间、大小和 inode 判断），保存前先读回文件内容，再在它上面应用这次更新，
所以手动修改不会被覆盖。读回的文件不是合法的 JSON 对象时返回 400，文件和配置都保持不变。
`port` 只影响命令行 `serve`，下次启动才生效；桌面应用（macOS、Windows、Linux）总是用随机端口。

- `sco_path`：通过这个接口只能改成空字符串（自动查找），或同时满足以下条件的路径：绝对路径；文件名是 `sco`（Windows 上也可以是 `sco.exe`）；
  是普通的可执行文件；属于当前用户或 root；同组用户和其他用户都不能写；所在目录不是所有用户都可写（符号链接两端的目录都检查）。
  Windows 上文件名不区分大小写，不检查属主和写权限，改为看位置：字面路径和解析链接后的真实路径都必须在 `%USERPROFILE%`、
  `%LOCALAPPDATA%`、`%ProgramFiles%`、`%ProgramFiles(x86)%` 或 `%ProgramW6432%` 下，并且都不在 `%TEMP%`、`%TMP%` 下。
  `C:\Users\Public`、`C:\ProgramData`、盘符下新建的文件夹这类其他账户也能放文件的位置一律拒绝，
  说明是“sco 路径必须在你的用户目录（%USERPROFILE%、%LOCALAPPDATA%）或 Program Files 里……”。
  不满足时返回 400，说明以“sco 路径”开头，指出哪一条不满足，并提示先退出面板、直接编辑数据目录里的 `config.json`、再重新打开。
  值没有变化时不检查。手动编辑 `config.json` 和环境变量 `SCO_PATH` 不受这个限制。
  这样即使令牌泄露，也不能借面板运行任意程序。Windows 上这一点依赖系统的默认权限：用户目录只有你自己、系统和管理员能写，
  Program Files 普通用户不能写。`profile` 仍按原来的字符规则校验。
- `ui`：页面的显示偏好，一个扁平对象，默认 `{}`。最多 24 项；键名必须匹配 `^[a-z][a-z0-9_]{0,31}$`；
  值只能是布尔值、有限的数字，或不超过 64 个字符、不含控制字符的字符串，否则返回 400。
  页面用到的键有 `theme`（`auto`、`light` 或 `dark`）、`trend_scope`、`trend_metric`、`trend_range`、`queue_hours`、`queue_quota`、`last_seen_event`。
  页面启动时从 `GET /api/config` 读取，改动后稍等片刻把整个对象 POST 回来；浏览器的 `localStorage` 只做缓存。

### POST /api/refresh 与 POST /api/notify-test

- `/api/refresh`：唤醒采集线程立即跑一轮，返回 `{"ok": true}`。
- `/api/notify-test`：发一条测试通知，并写入一条 `warn` 级别、类型为 `notify_test` 的事件（供 macOS 外壳转成原生通知）。
  返回 `{"ok": true, "sent": true, "method": "osascript"}`。`method` 是当前通知器的发送方式：

  | `method` | 含义 |
  |---|---|
  | `osascript` | macOS，命令行 `serve` 直接发 |
  | `notify-send` | Linux，命令行 `serve` 直接发 |
  | `powershell-toast` | Windows，命令行 `serve` 用 Windows PowerShell 弹出 Toast（以 Windows PowerShell 的名义显示） |
  | `native-shell` | 后端不发，由 macOS 外壳按事件转发（`SCPANEL_NATIVE_NOTIFY=1`） |
  | `desktop-shell` | Windows、Linux 桌面应用：通知已交给托盘，在 2 秒内成批显示；`sent` 只表示已经入队 |
  | `none` | 这台电脑上没有可用的通知方式，只记录事件 |

### GET /api/export

`what` 取 `active`（活跃任务）、`recent`（近期结束）、`users`（成员）、`clusters`（集群）；`fmt` 取 `csv` 或 `json`。
数据来自当前快照。`show_other_users` 为 `false` 时只有 `users` 会去掉其他成员，`active` 和 `recent` 总是包含工作空间里所有人的任务。
响应带 `Content-Disposition: attachment; filename="scpanel-<what>-<YYYYmmdd-HHMM>.<fmt>"`。

- `active` 和 `recent` 用同一个固定的字段顺序，也就是下文“任务字段”的顺序：`name`、`uid`、`display_name`、`user`、`mine`、
  `cluster`、`cluster_display`、`quota`、`priority`、`spec`、`spec_desc`、`gpus`、`mig`、`cpu`、`mem_gib`、`nodes`、`ready`、
  `state`、`phase`、`created`、`started`、`completed`、`suspended`、`updated`、`image`、`wait_s`、`run_s`、`maybe_preempted`。
  CSV 的列和 JSON 每一行的键都按这个顺序排列；没有任务时 CSV 也有表头。`users` 和 `clusters` 的列按第一次出现的顺序排列。
- JSON：快照里对应的数组（时间是 epoch 秒）。
- CSV：UTF-8 带 BOM（方便 Excel 打开）。嵌套对象展开成 `by_quota.SPOT.running_gpus` 这样的列名，列表写成 JSON 字符串，
  布尔值写成 `true`/`false`（与 JSON 相同），时间字段（`created`、`started`、`completed`、`suspended`、`updated`）转成本地时间 `YYYY-MM-DD HH:MM:SS`。
  以 `= + - @`、制表符或回车开头的单元格前面加单引号，防止被电子表格当成公式。

### GET /api/doctor

```json
{"checks": [{"name": "找到 sco", "ok": true, "detail": "/path/to/sco"},
            {"name": "能看到我的账号", "ok": false, "detail": "...", "warn": true}]}
```

依次检查：找到 sco、sco 版本、工作空间可列任务、能看到我的账号、CCI 应用可读、AFS 可读、数据目录可写。
带 `"warn": true` 的项是新账号也可能出现的情况，不算硬性失败（`python3 -m scpanel doctor` 的退出码也不把它们算进去）。
找不到 sco 时只返回第一项。

## 快照（GET /api/snapshot）

采集线程每轮结束时生成一份快照并缓存，接口直接返回缓存（还没跑过时现场拼一份）。顶层字段：

| 字段 | 说明 |
|---|---|
| `version` | 快照格式版本，目前为 `1` |
| `generated_at` | 生成时间（epoch 秒） |
| `setup_required` | 没设置工作空间时为 `true`，此时不采集，任务、集群、成员等列表为空，前端显示设置向导 |
| `demo` | 是否演示模式 |
| `config` | `{"workspace", "user_name", "poll_seconds", "show_other_users", "reserved_quota_gpus", "ui_refresh_seconds", "history_hours"}` |
| `sources` | 各数据源状态 |
| `summary` | `ws`（全空间）、`mine`（我的）、`cci` 三个汇总块 |
| `clusters` | 集群行 |
| `jobs` | 活跃任务：我的在前，再按阶段（运行、启动中、恢复中、停止中、排队）和创建时间排序 |
| `recent` | 最近 `history_hours` 小时内结束的任务，按结束时间倒序，最多 300 条 |
| `users` | 成员行；`show_other_users` 为 `false` 时只有自己 |
| `cci_apps` | CCI 应用 |
| `afs` | AFS 配额块，没有数据时为 `null` |
| `alerts` | 当前仍成立的告警 |
| `events` | 最近 50 条事件（新的在前） |
| `collector` | 采集统计：`cycles`、`cycle_ms`、`last_cycle_at`、`described`、`deleted`、`describe_failed`、`vanished_pending` |

### sources

键为 `jobs_active`（活跃任务）、`jobs_recent`（新任务）、`cci`、`afs`，每个都是：

```json
{"ok": true, "updated_at": 1796679208.6, "latency_ms": 209, "error": null, "error_kind": null,
 "count": 40, "stale": false, "enabled": true, "fails": 0}
```

- `ok`：`null` 表示还没跑过，`false` 表示最近一次失败（`error`、`error_kind` 给出原因，`fails` 是连续失败轮数）。
- `stale`：数据源启用且最近一次失败，或距上次成功超过“3 倍轮询间隔 + 30 秒”。
- `enabled`：AFS 在没有卷 ID 时为 `false`。
- `jobs_recent` 另有 `backfill`：`{"done": true, "pages": 5, "jobs": 959}`。回填进行中 `done` 为 `false`；
  回填失败时 `done` 也是 `false`，并带 `error`（sco 返回的错误说明），5 分钟后重试。
- `jobs_recent` 还有 `coverage_from`：本机有完整任务记录的起点（epoch 秒），即已完成的回填覆盖到的最早创建时间，
  不早于 `retention_days` 天前。还没完成过回填、换了工作空间，或者新任务列表中断的时间超出了回填范围时为 `null`，
  直到下一次回填完成。中断可能是面板关着、电脑休眠，也可能是这个列表一直失败。
  统计窗口早于这个时间时，数字可能偏小，页面会提示。

### summary

```json
"ws":   {"running_jobs": 33, "running_gpus": 113, "queued_jobs": 7, "queued_gpus": 23,
         "starting_jobs": 0, "starting_gpus": 0, "recovering_jobs": 0, "active_users": 6,
         "spot_running_gpus": 109, "reserved_running_gpus": 4, "spot_queued_gpus": 23, "reserved_queued_gpus": 0},
"mine": {"running_jobs": 5, "running_gpus": 27, "queued_jobs": 1, "queued_gpus": 2, "starting_jobs": 0,
         "reserved_running_gpus": 1, "reserved_quota_gpus": 1, "spot_running_gpus": 26,
         "gpu_hours_24h": 223.6, "finished_24h": 48, "failed_24h": 10, "maybe_preempted_24h": 10},
"cci":  {"apps": 16, "running": 2, "running_gpus": 2, "mine_running": 1}
```

`active_users` 是有活跃任务的成员数。GPU 时 = 任务运行区间与最近 24 小时的交集时长 × 卡数。
`cci.running_gpus` = 运行中应用的每实例卡数 × 就绪实例数。

### clusters

```json
{"name": "gpu-cluster-a", "display_name": "gpu_cluster_a", "kind": "computing",
 "running_jobs": 13, "running_gpus": 18, "queued_jobs": 2, "queued_gpus": 2, "starting_jobs": 0, "starting_gpus": 0,
 "by_quota": {"SPOT": {"running_jobs": 10, "running_gpus": 15, "queued_jobs": 2, "queued_gpus": 2},
              "RESERVED": {"running_jobs": 3, "running_gpus": 3, "queued_jobs": 0, "queued_gpus": 0}},
 "oldest_queue_min": 52.7,
 "wait_recent": {"hours": 6, "n": 28, "p50": 19.5, "p90": 57.3},
 "eta_1gpu_spot_min": 22.4, "eta_samples": 16,
 "started_1h": 10, "finished_1h": 6, "failed_spot_1h": 1, "short_spot_fail_1h": 0,
 "cci_running": 1}
```

- 集群列表是活跃任务、近期任务和 CCI 应用里出现过的集群的并集；名字含 `debug` 的 `kind` 为 `debug`，其余为 `computing`，计算集群排在前面。
- `oldest_queue_min`：当前排队最久的任务已等的分钟数。
- `wait_recent`：近 6 小时开跑的任务的排队时长（分钟）。
- `eta_1gpu_spot_min`：近 6 小时开跑的 1 卡闲时任务排队时长中位数，样本（`eta_samples`）少于 3 个时为 `null`。
- `short_spot_fail_1h`：近 1 小时失败的闲时任务中，开跑后 15 分钟内就失败的个数。

### 任务字段

`jobs`、`recent`、`/api/jobs` 和 `/api/job` 里的任务都是 `model.normalize_job` 的输出，只有下面这些字段。
表格按 `model.JOB_FIELDS` 的顺序列出，导出也用这个顺序；其他接口返回的 JSON 里键的顺序不固定。

| 字段 | 说明 |
|---|---|
| `name` | 任务名（多为 `pt-xxxxxxxx`，也可能是自定义名） |
| `uid` | 这一次运行的唯一 ID（取自 sco 记录的 `uid`，缺失时为空字符串） |
| `display_name` | 显示名 |
| `user`, `mine` | 提交者账号；是否是我的任务 |
| `cluster`, `cluster_display` | 集群名、集群显示名 |
| `quota` | `SPOT`、`RESERVED` 或 `UNKNOWN` |
| `priority` | 调度优先级 |
| `spec`, `spec_desc` | 第一个角色第一个规格的 ID 和描述（如 `1XN6lS-80GB`） |
| `gpus`, `mig` | 总卡数（每副本卡数 × 副本数，跨角色求和）；MIG 份数单独计入 `mig` |
| `cpu`, `mem_gib` | 总 vCPU 和内存（GiB） |
| `nodes`, `ready` | 副本总数；已就绪副本数 |
| `state`, `phase` | 原始状态和归类后的阶段，见下表 |
| `created`, `started`, `completed`, `suspended`, `updated` | epoch 秒，没有时为 `null` |
| `image` | 镜像路径的最后一段 |
| `wait_s` | 已开跑：开跑 − 创建；排队中：现在 − 创建；其他为 `null` |
| `run_s` | 已开跑时的运行时长（到结束、暂停或现在） |
| `maybe_preempted` | 闲时任务开跑后变成 FAILED |

| 原始状态 | 阶段 |
|---|---|
| `RUNNING` | `running` |
| `STARTING` `INIT` `CREATING` `WAITING` `QUEUEING` | 未开跑且没有就绪副本时 `queued`，否则 `starting` |
| `RESTARTING` `RECOVERING` | `recovering` |
| `SUSPENDING` `DELETING` | `stopping` |
| `SUCCEEDED` / `FAILED` / `SUSPENDED` / `DELETED` | `succeeded` / `failed` / `stopped` / `deleted` |
| 其他 | `unknown` |

活跃阶段是 `queued`、`starting`、`running`、`recovering`、`stopping`。查询时返回 404 的任务记为 `DELETED`；
它如果还没有结束时间，就用最后一次在列表里见到它的时间。

任务名在任务删除后可以再次使用，本地数据库按“任务名 + `uid`”（没有 `uid` 时按“任务名 + 创建时间”）区分每一次运行。
所以 `recent` 和 `/api/jobs?scope=recent` 里可能有两条同名记录，区分时请同时看 `uid`。`/api/job?name=` 返回 sco 现在按这个名字查到的那一次运行。
页面打开某一行的详情时会比较 `uid`（任一方没有 `uid` 时比较精确到秒的创建时间）。
查到的不是同一次运行时，抽屉里显示本机记录的那一行，并提供切换到最新一次运行的按钮。

### users

```json
{"user": "L900000003", "mine": false, "running_jobs": 9, "running_gpus": 28, "queued_jobs": 0, "queued_gpus": 0,
 "jobs_24h": 59, "gpu_hours_24h": 239.44, "failed_24h": 6}
```

按运行卡数、排队卡数、24 小时 GPU 时降序排列。

### cci_apps

```json
{"name": "app-b1b5b426", "display_name": "app-b1b5", "cluster": "debug-cluster-a", "cluster_display": "debug_cluster_a",
 "ready": 0, "total": 1, "spec": "0XN6lS-80GB", "gpus": 0, "vcpu": 2, "mem_gib": 8,
 "user": "L900000002", "mine": false, "created": 1796651280.0, "state": "SUSPENDED", "priority": "NORMAL"}
```

### afs

```json
{"volume_id": "11111111-2222-4333-8444-555555555555", "dir": "/L900000001",
 "used_bytes": 1759218604441, "quota_bytes": 2418925581107, "used_text": "1.6 TB", "quota_text": "2.2 TB",
 "used_files": 3155251, "files_quota": null, "state": "setting", "used_pct": 72.7,
 "growth_bytes_per_day": 36421276127, "days_to_full": 18.1}
```

容量按 1024 进位换算，`used_text`/`quota_text` 保留 sco 原样的文字。`files_quota` 为 `null` 表示不限（sco 显示 0）。
`growth_bytes_per_day` 是最近 7 天样本的最小二乘斜率，样本跨度不足 6 小时时为 `null`；只有增速为正时才给 `days_to_full`。

### alerts

当前仍成立的告警，每轮重新计算：

| `kind` | 级别 | 条件 |
|---|---|---|
| `source_error` | `warn`，连续失败达到 `source_error_cycles` 轮后为 `error` | 某个启用的数据源最近一次失败；带 `source` 字段 |
| `queue_long` | `warn` | 我的任务排队超过 `queue_long_minutes`；带 `job` 字段 |
| `afs_high` | `warn` | AFS 用量达到 `afs_warn_pct` |
| `reserved_idle` | `warn` | 我的标准卡没用满已超过 `reserved_idle_minutes` |

每条告警有 `kind`、`level`、`title`、`body`。

## 事件类型

事件写入本地数据库（保留 `retention_days` 天）。只针对“我的”任务和我的资源；同一任务同一次运行的同一类事件只记一次。
首轮采集只建立基线，不对已有状态补发事件。超过 `max(1 小时, 10 × poll_seconds)` 没有成功取到活跃任务时（例如电脑休眠，或 `sco` 长时间连不上），
恢复后的第一轮也会重新建立基线，间隔期间的状态变化不逐条补发。只有新任务列表（`jobs_recent`）失败时不影响事件检测。

| `kind` | 级别 | 何时产生 | 是否发通知 |
|---|---|---|---|
| `job_running` | info | 我的任务从排队/启动中变成运行 | `notify.job_running` |
| `job_finished` | info | 我的任务成功结束 | `notify.job_finished` |
| `job_stopped` | info | 我的任务被停止或删除 | `notify.job_finished` |
| `job_failed` | error | 我的任务失败；闲时任务开跑后失败时标题为“闲时任务结束（可能被回收）” | `notify.job_failed` |
| `queue_long` | warn | 我的任务排队超过阈值 | 是 |
| `reserved_idle` | warn | 标准卡没用满超过阈值（每个空闲期一次） | 是 |
| `afs_high` | warn | AFS 用量越过阈值（回落 5 个百分点后复位） | 是 |
| `source_error` | error | 某数据源连续失败 `source_error_cycles` 轮 | 是 |
| `source_recovered` | info | 上述数据源恢复 | 是 |
| `afs_detected` | info | 自动识别出 AFS 卷 | 否 |
| `notify_test` | warn | 设置页点了“发送测试通知” | 是 |

所有通知都受 `notify.enabled` 总开关控制（测试通知除外）。

## 错误类型

`sco` 调用失败时归为以下几类，出现在 `sources.*.error_kind`、`/api/job` 的 `kind` 和自检结果里：

| `kind` | 含义 |
|---|---|
| `not_found` | 404 或 NotFound |
| `too_large` | 单页结果超过 4 MB（`received message larger than max`）；列任务时会自动把每页条数减半重试，最少 25 条 |
| `rate_limited` | 429 Too Many Requests |
| `auth` | 401/403、AccessKey 或签名错误 |
| `timeout` | 单次调用超过 60 秒，或一轮采集超时 |
| `not_installed` | 找不到或无法启动 sco |
| `server` | 其他错误（包括面板退出时被中止的调用） |
| `forbidden_command` | 不在只读白名单里的命令（程序内部保护，正常使用不会出现） |
