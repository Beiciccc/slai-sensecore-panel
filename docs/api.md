# HTTP 接口与快照格式

本文描述 `scpanel/server.py` 实际提供的接口，版本 1.0.0。前端页面、macOS 外壳和你自己的脚本都通过这些接口取数据。
所有接口都只在本机 `127.0.0.1` 上提供，返回 UTF-8 JSON（导出接口除外）。0.4.0 的接口和字段在 1.0.0 里都还在，多数只有增加。含义变了的有四处：

- 活跃任务要么算“在跑”，要么算“在排队”：各种 `running_*` 也包括正在恢复和正在停止的任务（它们还占着卡），各种 `queued_*` 也包括正在启动的任务（它还没开跑）。
- `summary.mine` 和 `users` 里的 `failed_24h` 不再包括被收回的，那些单独在 `reclaimed_24h`。
- `GET /api/history` 的点太多时，每一段给最新的一个样本，不再求平均。
- `GET /api/export?what=recent` 给出最近 24 小时（或 `hours`）里结束的每一个任务，不再只是快照里的那 300 个。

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
| `Host` 头必须是 `127.0.0.1:<端口>` 或 `localhost:<端口>`（所有请求） | `403 {"error":"不让从这个地址访问面板","kind":"host"}` |
| `GET /api/*` 需要有效的 cookie `scpanel_t_<端口>` 或请求头 `X-SCPanel-Token`，`/api/health` 例外 | `401 {"error":"要从应用菜单或命令行打印的链接打开面板"}` |
| `/static/*` 同样需要 cookie 或请求头 | `401` |
| 所有 POST 必须带 `X-SCPanel-Token` 请求头。cookie 不行：它的值不是令牌，只能用于 GET | `403 {"error":"请求头里没有 X-SCPanel-Token，或者它不对"}`，没有 `kind` |
| POST 若带 `Origin`，必须是 `http://127.0.0.1:<端口>` 或 `http://localhost:<端口>` | `403 {"error":"不让别的网页改面板","kind":"origin"}` |
| POST 请求体不超过 64 KiB，且为合法 JSON（可以为空） | `413` / `400` |

三种 403 靠 `kind` 区分。只有没带 `kind` 的那一种说的是令牌，常见原因是面板重启过，重新打开就好。
另外两种和令牌无关，重新打开也没有用。

页面入口：

- `GET /` 或 `GET /index.html`：带有效的 `?t=<令牌>` 或有效的 `?c=<一次性启动码>` 时设置 cookie
  `scpanel_t_<端口>=<cookie 密钥>; HttpOnly; SameSite=Strict; Path=/` 并返回页面；带有效的 cookie 或 `X-SCPanel-Token` 请求头时也返回页面；
  否则返回 401 和一个简短的说明页（“请从应用菜单或命令行打印的链接打开”）。
- cookie 的值是启动时单独生成的密钥，不是令牌，所以拿到 cookie 也不能发 POST。浏览器不按端口区分 cookie，
  名字里带上端口号后，同一台机器上的几个面板互不覆盖。解析 `Cookie` 头时逐项按 `;` 和 `=` 拆开，其他本地网页应用留下的格式不规范的 cookie 会被忽略。
- 只有当这次页面请求本身带了有效的 `?t=`、有效的 `?c=` 或请求头时，页面里的 `<meta name="scpanel-token" content="">` 才会填入令牌；
  只凭 cookie 打开的页面里它是空的。所以前端在拿到令牌（来自 meta 或 `?t=`）后把它存进 `localStorage` 的 `scpanel_token`
  （`localStorage` 按来源隔离，端口不同就互不可见），把 `?t=` 和 `?c=` 从地址栏去掉，之后的请求都用它加 `X-SCPanel-Token` 请求头。
  启动码这时已经用过，刷新页面时靠 cookie 和 `localStorage` 里的令牌。
  后端重启后令牌和 cookie 密钥都会换新（Windows、Linux 桌面应用的“重启后端”在端口不变时除外），同一端口上旧页面的请求会得到 401 或 403，
  页面顶部提示“会话已过期”，并继续显示最后一次取到的数据。
- 配置里 `ui.theme` 是 `light` 或 `dark` 时，返回的页面会写成 `<html lang="zh-CN" data-theme="…">`，第一帧就按保存的主题绘制。
- 演示模式下，返回的页面里 `<meta name="scpanel-demo" content="">` 填成 `1`，`<title>` 变成“SLAI 算力面板（演示数据）”。
  前端在这个标题前面加上页名，例如“总览 · SLAI 算力面板（演示数据）”。
  Windows 桌面应用按这个标题区分正式副本和演示副本的窗口。
- `GET /favicon.svg`、`GET /favicon.ico`：图标，不需要令牌。
- `GET /static/<文件>`：`scpanel/web/` 下的静态文件。含 `..`、空段、反斜杠或解析后不在该目录内的路径一律 404。

### 一次性启动码（`GET /?c=<码>`）

程序自己启动浏览器时，链接会出现在浏览器进程的命令行里，并在浏览器运行期间一直可见；在 Linux 上任何用户都能从
`/proc/<pid>/cmdline` 读到。所以这类链接不带令牌，而是带一个一次性启动码：

- 启动码由 `PanelApp.issue_launch_code(ttl=120)` 生成（`secrets.token_urlsafe(18)`，24 个 URL 安全字符），
  `PanelApp.launch_url()` 返回 `http://127.0.0.1:<端口>/?c=<新码>`。另一个进程里的外壳（macOS）用 `POST /api/launch-link` 要，返回 `{"url": "…"}`：
  它和所有 POST 一样要带令牌，换来的链接却可以交给浏览器，因为浏览器会把打开过的地址留在历史记录里。同时最多保留 32 个未用的启动码，再多时丢掉最早的。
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

出错时返回 `{"error": "<说明>"}`，部分接口还带 `"kind"`（见文末“错误类型”）。说明都是可以直接给人看的中文。
问 `sco` 失败时，前面一句按 `kind` 说是怎么回事，后面接平台的原话，例如“问得太频繁，平台暂时不答：429 Too Many Requests”。
面板自己出错时返回 500，原因写在它的日志里。

查询参数的写法对所有接口都一样：

- 数字超出范围时取最近的边界值，不是数字时取默认值，都不报错。例如 `retention_days` 是 14 时，`hours=100000` 按 336 算。
- 只能取几个值的参数（`scope`、`by`、`all`、`more`、`runs`、`what`、`fmt`）写了别的值时返回 400 和中文说明，例如 `scope 只能是 mine 或 all`。
  不写时取表里的第一个值。
- `month`、`from`、`to` 写得不对时返回 400 和中文说明（见 `/api/usage`）。`after` 和 `before` 同时写也是 400。
- 地址本身写得不对时（例如 `//[`）返回 400。
- `/api/runs`、`/api/series`、`/api/usage`、`/api/spot`、`/api/forecast`、`/api/report` 和 `/api/gpu/matrix` 是由本地数据库里的运行记录算出来的统计。
  同一组参数的答复在内存里保留 20 秒，最多保留 64 份、合计约 16 MB。采集到新数据、采完一轮显卡或者改了设置时，保留的答复全部作废，所以它们和快照对得上。
- 大表写成列名加行：`{"fields": ["name", ...], "rows": [[...], ...]}`。这些统计里的时间是取整到秒的 epoch 秒。

统计里反复用到的几个词，定义都在 `docs/architecture.md` 的“统计口径”：

- **一次运行**：一个任务的一次执行。任务名可以重复使用，所以运行的键是 `任务名:uid`（没有 `uid` 时是 `任务名:创建时间`），下文叫 `key`。
- **被收回**：闲时任务开跑后变成 FAILED。平台不说原因，里面有一部分其实是程序自己出错。
- **回收潮**：同一集群里相隔不到 5 分钟的回收合在一起，总共 5 张卡以上，并且不少于那里当时在跑的闲时卡的 8%。
  结束后不到 10 分钟又来的一次，连起来不超过半小时时算同一次。我的程序一开跑就失败的不算在内。
- **项目**：我的任务按显示名分成的组，见 `config.projects` 和快照里的 `projects`。别人的任务没有项目。

## 接口一览

| 方法和路径 | 说明 |
|---|---|
| `GET /api/health` | `{"ok": true, "version": "1.0.0"}`，不需要令牌 |
| `GET /api/about` | `{"version", "demo", "data_dir", "python"}` |
| `GET /api/snapshot?since=<generated_at>` | 完整快照，没有变化时只回一句“没变”，见下文 |
| `GET /api/summary` | 菜单栏用的小摘要 |
| `GET /api/history?hours=24` | 在跑、在排队的数量的历史样本 |
| `GET /api/waits?hours=24` | 排队时长统计 |
| `GET /api/jobs?scope=active\|recent&hours=24` | 任务列表 |
| `GET /api/job?name=<任务名>` | 现查一个任务的详情和 worker |
| `GET /api/job/history?key=<任务名:uid>` | 面板记下的一次运行：每张卡的利用率、事件、同名的其他运行 |
| `GET /api/runs?hours=24&scope=mine\|all` | 时间窗口里的每一次运行和回收潮（时间线用） |
| `GET /api/series?hours=24&by=project\|cluster\|quota&scope=mine\|all` | 在跑和排队的卡数随时间的变化，按项目、集群或资源类型分开 |
| `GET /api/usage?days=14`，或 `?month=2026-11`，或 `?from=…&to=…` | 我的每日用量：卡时、用上的卡时、跑完和失败，按项目分开。也可以按月份或两个日期取 |
| `GET /api/spot?hours=72` | 闲时抢卡：各集群的排队时长、开跑后能留多久、现在好不好抢、往哪提交 |
| `GET /api/forecast` | 我在排队的请求还要等多久，新提一个要等多久 |
| `GET /api/report?days=7`，或 `?month=2026-11`，或 `?from=…&to=…` | 一段可以直接粘贴的 Markdown 小结。也可以按月份或两个日期取 |
| `GET /api/events?after=<id>&limit=100&runs=1\|0` | 事件，从某一条往后。用 `before=<id>` 时从某一条往前，`runs=0` 时没有单个任务的事件 |
| `GET /api/messages?after=<id>` | 要弹的通知，给自己显示通知的外壳用 |
| `GET /api/pool/history?hours=24` | 一个项目的卡替别的项目干了多少活（有卡池时） |
| `GET /api/gpu` | 我的在跑节点最近一次的显卡明细和采样状态 |
| `GET /api/gpu/history?hours=24` | 我的平均显卡利用率和显存占用的趋势 |
| `GET /api/gpu/matrix?hours=6&all=0\|1&more=0\|1` | 每张卡一行、按时间分格的利用率和显存占用，`more=1` 时还有温度和功率（显卡墙用） |
| `POST /api/gpu/sample` | 立即采样一轮（至少隔 60 秒） |
| `POST /api/logs/open` | 打开我的一个在跑任务的日志，或者刚结束的任务留下的最后 200 行 |
| `GET /api/logs/read?id=<会话>&after=<行号>` | 读这份日志的新行 |
| `POST /api/logs/close` | 关掉它 |
| `GET /api/aoss/history?hours=168` | AOSS 各桶每列完一遍的总量 |
| `POST /api/aoss/scan` | 立即扫描 AOSS（至少隔 60 秒） |
| `GET /api/config` | 当前完整配置 |
| `POST /api/config` | 部分更新配置 |
| `POST /api/refresh` | 立即采集一轮 |
| `POST /api/launch-link` | 要一个能打开面板一次的链接，给外壳交给浏览器用 |
| `POST /api/notify-test` | 发一条测试通知 |
| `GET /api/export?what=...&fmt=csv\|json&hours=24` | 下载导出文件，`hours` 只管结束的任务 |
| `GET /api/doctor` | 自检 |

### GET /api/summary

```json
{"status": "ok", "title": "...", "alerts": 0, "gpu_idle": 0, "updated_at": "2026-12-07T21:33:28Z", "demo": false,
 "mine": {"running_gpus": 27, "queued_gpus": 2, "running_jobs": 5, "queued_jobs": 1},
 "ws":   {"running_gpus": 113, "queued_gpus": 23, "running_jobs": 33, "queued_jobs": 7}}
```

- `mine`：我的在跑和在排队的数，没设置账号名时为 `null`。
- `status`：`setup`（没设置工作空间）；`error`（活跃任务这一源失败，并且从没成功过、或已连续失败 3 轮、或错误类型是 `auth`/`not_installed`）；
  `stale`（活跃任务还没成功过一次、任一数据源过期，或者采集停下了，见快照的 `stopped`）；其余为 `ok`。
- `title`：没设置工作空间时是 `"未设置"`；否则是 `"▶<运行中任务数> ⏳<排队中任务数>"`，
  设置了账号名时用“我的”数字，否则用所有人的数字。
- `alerts`：当前告警条数，不含 `gpu_idle`（有卡没在算只在页面上提示，也可以发通知，但不让菜单栏和托盘显示告警符号、切换托盘图标）。
- `gpu_idle`：当前 `gpu_idle` 告警的条数（每个有卡没在算的节点一条）。
- `updated_at`：活跃任务最近一次成功获取的 UTC 时间，从未成功时为空字符串。

### GET /api/history?hours=24

`hours` 取 1 到 `retention_days × 24`。每轮采集成功后写入一个样本。窗口平均分成 600 段，每一段只给最新的一个样本，所以最多 600 个点。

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
每个点都是当时真有过的一个样本，不是平均值，所以同一个点里的数对得上。那一刻没有任务的集群不在 `c` 里。`afs_used` 是字节数，没有时为 `null`。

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

返回 `{"jobs": [任务, ...]}`，任务格式见下文“任务字段”。`scope=recent` 的任务带 `project`，没有 `serving`。

### GET /api/job?name=<任务名>

任务名必须匹配 `^[a-z0-9][a-z0-9-]{0,62}$`，否则 400。没设置工作空间时 409。
现取 `sco acp jobs describe`，规范化后写回本地数据库；任务仍活跃时再现取 `sco acp jobs get-workers`。

```json
{"job": {任务字段...},
 "workers": [{"name": "pt-abc-...-worker-0", "resource": "N6lS(加速芯片:8, vCPU:176核, 内存:1840GiB)",
              "host_ip": "10.0.0.1", "pod_ip": "10.1.0.1", "phase": "Running"}]}
```

取 worker 失败时多一个 `"workers_error": "<说明>"`，`workers` 为空。任务不存在时 404，说明是“平台上没有这个任务：<平台的原话>”（带 `kind: "not_found"`），其他 sco 错误 502。
worker 信息不保存。`job` 带 `project`，没有 `serving`。

### GET /api/job/history?key=<任务名:uid>

面板自己记下的一次运行，不调用 `sco`，所以平台上已经删掉的任务也查得到。

```json
{"job": {任务字段..., "project": "agent", "near": null},
 "cards": [{"worker": "pt-<uid>-worker-0", "gpu": 0,
            "points": [[1797792926, 96.2, 77.0, 58.0, 522.5], [1797793526, 38.0, 77.0, 63.0, 264.4]]}],
 "events": [{"id": 12, "t": 1797792560.1, "kind": "job_running", "...": "..."}],
 "siblings": {"fields": ["key", "name", "display_name", "..."], "rows": [["pt-abc12345:<uid>", "pt-abc12345", "agent-node-s21", "..."]]}}
```

- `cards`：每张采过样的卡一项。`points` 的每一点是 `[时间, 利用率 %, 显存占用 %, 温度 °C, 功率 W]`，没有的值为 `null`。
  一张卡超过 600 个点时，相邻的点合并取平均。只有我的任务有采样，别人的任务这里是空列表。
- `events`：这次运行的事件。任务名重复使用时，后一次运行创建以后的事件不算在前一次里。
- `siblings`：同一个人提交的、显示名相同的运行，最新的在前，最多 20 次，包括这一次。列和 `/api/runs` 相同，没有 `user`、`util`、`samples` 和 `near`。
- `job.near`：我的这次运行被收回时，前后 5 分钟里同一集群还收回了别人几张卡，和 `/api/runs` 的 `near` 一样。
- `key` 不像 `任务名:uid` 时 400。面板里没有这次运行时 404。`show_other_users` 为 `false` 时查别人的任务也是 404。

### GET /api/runs?hours=24&scope=mine|all

`hours` 取 1 到 `retention_days × 24`。窗口里排过队或跑过的每一次运行，最新创建的在前。

```json
{"now": 1797917432, "from": 1797831032, "to": 1797917432, "scope": "mine",
 "fields": ["key", "name", "display_name", "project", "cluster", "quota", "gpus", "mig", "created", "started", "ended", "phase", "reclaimed",
            "util", "samples", "near"],
 "rows": [["pt-abc12345:<uid>", "pt-abc12345", "eval-ruler-ck16800", "eval", "gpu-cluster-b", "SPOT", 1, 0, 1797917286, null, null, "queued", false,
           null, 0, null]],
 "waves": [{"cluster": "gpu-cluster-b", "t": 1797856099, "t_end": 1797856775, "gpus": 63, "jobs": 32,
            "mine_gpus": 19, "mine_jobs": 18, "projects": {"agent": 9, "longctx": 3, "rm": 6, "eval": 1}}],
 "projects": [{"id": "agent", "name": "Agent RL", "slot": 0, "auto": false}],
 "truncated": false}
```

- `scope=all` 时每行多一列 `user`（在 `project` 后面），别人的任务 `project` 为 `null`。`show_other_users` 为 `false` 时只有我的行。
- `ended` 是结束的时间，还活跃时为 `null`。平台没给结束时间的，用开跑或创建的时间。它不会早于 `started`。`reclaimed` 表示被收回。
- `phase` 是 `unknown` 时，说不出这次运行是怎么结束的，`ended` 是最后一次看到它的时间。它不算失败，也不算被收回，用量里记在 `stopped`。有两种情况：
  平台给出了面板不认识的状态；或者在跑的任务列表正常读到 15 分钟都没有它，又问不到它的结果；面板关着或断网超过 15 分钟时，恢复后第一次读到的列表里没有它就算。平台后来给出结果时，以平台为准。
  `/api/job/history` 和所有统计用的是同一条规则。
- `mig` 是 MIG 切分卡的份数，用整卡的任务是 0。
- `util` 和 `samples`：我的任务从开跑到结束所有卡的利用率（%），和它是多少次读数的平均。算的是整次运行，和 `hours` 无关。
  一次都没采到时 `util` 为 `null`、`samples` 为 0，别人的任务两项都是 `null`。
- `near`：我的任务被收回时，前后 5 分钟里同一集群还收回了别人几张卡。0 说明那时没有别人的卡被收回，可能是程序自己出的错。
  没被收回的、别人的任务是 `null`，不知道的也是：`show_other_users` 为 `false`，或者任务记录那时还不完整。
  数到 0 时还要等 5 分钟才算数，因为别人的可能还没报上来；记录开始的第一天里也不算数。
- `waves`：窗口里的回收潮，按时间排列。不管 `scope` 是什么，都按工作空间里所有人的任务算。`t`、`t_end` 是第一次和最后一次回收的时间，
  `projects` 是我被收回的卡按项目分。窗口开始前就开始、窗口里还没结束的也列出来，开头最多往前找 3 小时。离得近的已经合并，页面不用再合。
- `projects`：这些行里出现的项目，`auto` 表示是自动分出来的、不是设置里的规则。
- 最多 20000 行，超过时留最新的，`truncated` 为 `true`。

### GET /api/series?hours=24&by=project|cluster|quota&scope=mine|all

卡数随时间的变化。它由每次运行的开跑和结束时间算出来，不是采样，所以面板没开的那段时间也准（只要那段时间的任务记录取回来了）。

```json
{"now": 1797917432, "from": 1797895832, "to": 1797917432, "step": 60, "by": "project", "scope": "mine",
 "t": [1797895832, 1797895860, 1797895920, "...", 1797917432],
 "groups": [{"id": "agent", "name": "Agent RL", "slot": 0, "values": [30, 30, 30, "...", 37]}],
 "queued": [4, 4, 5, "...", 7]}
```

- `values[i]` 是 `t[i]` 那一刻这一组在用的卡数，`queued[i]` 是那一刻在排队的卡数（不分组）。
- `step` 随窗口变：6 小时以内 60 秒，24 小时以内 5 分钟，3 天以内 15 分钟，7 天以内 30 分钟，更长 1 小时。
  除了头尾两点，时间都落在 `step` 的整数倍上，刷新时不会左右晃动。最后一点是 `now`。
- `slot` 是颜色号。项目用它自己的，集群按固定顺序编号，资源类型里闲时是 0、标准是 1。窗口里没有卡的组不列出。
- `by=project` 只能看自己的，`scope` 写 `all` 时返回 400。
- 正在恢复和正在停止的任务还占着卡，算在用；正在启动的还没开跑，算在排队。`summary` 里的卡数也这样算。

### GET /api/usage?days=14

我的用量，按本机时区的日历天算。要哪些天有三种写法：

- `days=14`：最近几天，1 到 400，今天是最后一天。
- `month=2026-11`：一个月。这个月还没过完时，算到现在。
- `from=2026-12-14&to=2026-12-20`：两个日期之间，两天都算在内，最多 400 天。`to` 晚于今天时算到现在。

同时写了几种时，月份优先，其次是两个日期。写得不对、只写了一个日期，或者那些天还没到时，返回 400 和中文说明。

```json
{"days": 14, "now": 1797917432, "from": 1796774400, "to": 1797917432, "coverage_from": 1796707832, "today": "2026-12-22",
 "projects": [{"id": "agent", "name": "Agent RL", "slot": 0, "auto": false, "gpu_hours": 13186.41, "spot_hours": 12937.58,
               "reserved_hours": 248.83, "util_hours": 7582.89, "util_pct": 57.5, "runs": 2365, "finished": 1563, "failed": 34,
               "never_started": 9, "reclaimed": 696, "stopped": 83, "peak_gpus": 52}],
 "hours": {"t0": 1796774400, "step": 3600, "groups": [{"id": "agent", "values": [31.0, 30.4, "..."]}]},
 "daily": [{"day": "2026-12-22", "gpu_hours": 428.65, "spot_hours": 417.38, "reserved_hours": 11.27, "util_hours": 305.45,
            "runs": 144, "finished": 101, "failed": 0, "never_started": 0, "reclaimed": 39, "stopped": 5, "peak_gpus": 91,
            "by_project": {"agent": 179.53, "rm": 103.69}, "util_by_project": {"agent": 104.86, "rm": 90.21}}],
 "totals": {"gpu_hours": 28999.29, "...": "...", "util_pct": 72.3, "by_project": {"agent": 13186.41}},
 "previous": {"gpu_hours": 27348.68, "...": "...", "util_pct": 71.8, "by_project": {"agent": 12824.21},
              "whole_gpu_hours": 28467.05}}
```

- `from` 是第一天的开头，`to` 是算到什么时候：现在，或者最后一天的最后一秒。那些天都过完了时 `today` 为 `null`。
- `gpu_hours` 是卡时，`spot_hours` 和 `reserved_hours` 是其中的闲时和标准部分。`util_hours` 是用上的卡时，即卡时乘以实测的利用率，
  太短没采到的任务按同一项目的平均算，当天一次都没采过时为 `null`。`util_pct` 是有采样的那些天的平均利用率，
  最多带 3 位小数，显示时再取整。
- `runs` 是开跑的任务数。`finished`、`reclaimed`、`stopped`、`failed` 是跑完、被收回、停掉和失败的，按结束的那天算，
  一次运行只算进其中一项。被删除的、说不出怎么结束的（`unknown`）算停掉。`never_started` 是 `failed` 里还没开跑就失败的那些。`peak_gpus` 是同时在用的最多卡数。
  `never_started` 和 `stopped` 是 1.0.0 加的：更早存下来的那些天没有这两个数，那天和包括那天的合计都是 `null`。
- `daily`：窗口里的每一天，一张卡没用的那天是 0，没有记录的那天各项都是 `null`。`by_project` 是各项目的卡时，
  `util_by_project` 是各项目用上的卡时，只列当天采过样的项目。
- `previous`：拿来比的那段时间，在这些天前面，一样长，最后一天截到现在这个钟点，所以每天早上看也能比。这些天都过完了时整天比整天。
  一个月和上一个月比，这个月还没过完时比到上个月的同一天同一钟点。那段时间里有一天没有记录时，各项都是 `null`。
  `whole_gpu_hours` 是不截断的卡时，也就是把那段时间页面上的每一天加起来的数。
- `hours`：每小时的卡时，从 `t0` 起一小时一个值，最后一个是还没过完的这一小时。最多 31 天，只从任务记录完整的那天开始。
  任务记录还没取全过时 `t0` 为 `null`。
- `coverage_from`：从什么时候起任务记录是完整的，见快照里的 `jobs_recent`。更早的天来自每日用量表，那张表留 400 天。
- 没设置账号名时，各项都是 `null`。

### GET /api/spot?hours=72

闲时抢卡要看的东西，按集群分。`hours` 取 1 到 `retention_days × 24`。

```json
{"hours": 72, "now": 1797917432,
 "clusters": [{"name": "gpu-cluster-a", "display_name": "gpu_cluster_a", "kind": "computing",
   "running_gpus": 78, "mine_gpus": 42, "queued_gpus": 44, "mine_queued_gpus": 20, "peak": {"gpus": 143, "t": 1797160380},
   "hourly": [[1797912000, 25, 25, 0, 10, 0, 82.5, 9], [1797915600, 0, 0, 0, 0, 0, null, 2]],
   "last_3h": {"starts": 30, "survived": 27, "short": 1, "fresh": 2, "reclaimed": 1, "kept_per_h": 9.0},
   "wait": {"n": 391, "started": 371, "p20": 25.6, "p50": 79.0, "p80": 164.2, "p90": 216.7, "max": 662.5},
   "waits": [{"gpus": 1, "n": 391, "started": 371, "p20": 25.6, "p50": 79.0, "p80": 164.2, "p90": 216.7, "max": 662.5},
             {"gpus": 2, "n": 30, "started": 29, "p20": 30.0, "p50": 48.4, "p80": 171.7, "p90": 288.3, "max": 387.9}, "..."],
   "wait_by_hour": [[0, 165.7, 18], [1, 136.2, 17]],
   "wait_by_hour_of": {"2": [[0, 30.1, 2], [1, 45.0, 3]], "4": null, "8": null},
   "standard": {"n": 25, "p50": 3.0, "p80": 3.8},
   "survival": {"n": 446, "events": 63, "curve": [[0.0, 1.0, 446], [7.8, 0.9933, 441], "..."], "tail_min": 1338.1, "s5": 1.0, "s30": 0.9865,
                "s60": 0.9726, "s240": 0.9254, "median_min": null},
   "mood": "normal", "mood_text": "正常", "wait_now": {"n": 18, "p50": 80.6, "usual_p50": 79.0},
   "rhythm": {"days": 14.0, "n": 9, "every_h": 37.3, "last": {"t": 1797840201, "t_end": 1797840733, "gpus": 8, "mine_gpus": 0}},
   "first_day_h": 18.3}],
 "waves": [{"cluster": "gpu-cluster-b", "t": 1797856099, "t_end": 1797856775, "...": "..."}],
 "submit": {"cluster": "gpu-cluster-a", "reason": "要 1 张的请求一般等 1.3 小时。现在提交，24 小时里大约能跑 18 小时"}}
```

- `running_gpus`、`queued_gpus` 是现在的卡数，所有资源类型都算。带 `mine_` 的是其中我的。
- `peak`：最近 14 天里同时在用的最多卡数，所有人的都算，和第一次到这么多的时间。它由开跑和结束的时间算出来，不随 `hours` 变。
  没有记录时为 `null`，切分卡不算，所以只有切分卡的集群也是 `null`。
- `hourly`：每个整点小时一行，`[小时的起点, 开跑, 活过 5 分钟, 被收回, 我的开跑, 我的被收回, 一半等几分钟以内, 请求数]`。
  计算集群只算闲时任务，调试集群都算。最后一行是还没过完的这一小时。
  中间五个数的单位是卡。活过 5 分钟的记在开跑的那个小时，回收的记在回收的那个小时。
  最后两列说的是这个小时里提交的、要 1 张的请求，所有人的都算。不到 3 个请求时，或者还在等的太多、说不出一半等多久时，倒数第二列为 `null`。
- `last_3h`：正好最近 3 小时的同样几个数。`starts` 分成三份：`survived` 活过了 5 分钟；`short` 不到 5 分钟就结束了；
  `fresh` 还在跑，只是开跑还不到 5 分钟。要说“没跑满 5 分钟”就用 `short`。`kept_per_h` 是每小时能留下来的卡数（`survived` ÷ 3）。
- `wait`：`hours` 里提交的 1 卡请求等了多久（分钟）。还在等的请求按“至少等了这么久”算进去（Kaplan-Meier），所以不会因为没人开跑就显得很快。
  `n` 是请求数，`started` 是其中已经开跑的。不到 3 个请求，或者曲线够不到时，分位为 `null`。计算集群只算闲时请求。
  `max` 是见过的最长的等待，还在等的也算，不到 3 个请求时为 `null`。
  调试集群不分资源类型，那里 1 卡的不到 20 个时把别的也算上。
- `waits`：要 1、2、4、8 张卡的请求各等了多久，写法和 `wait` 一样。只算正好要这么多张的，总是最近 72 小时，不随 `hours` 变，
  也不按队伍现在的快慢修正。没有请求的卡数也有一项，`n` 是 0。计算集群上，`hours` 是 72 时的 `wait` 就是其中 1 卡的那一项。
  计算集群只算闲时请求，调试集群把闲时和标准请求算在一起，因为那里只有一条队。
- `standard`：要 1 张标准卡的请求最近 72 小时等了多久，只有计算集群有。`n`、`p50`、`p80` 的意思和 `waits` 一样，不到 3 个请求时整项为 `null`。
- `wait_by_hour`：1 卡请求按提交时的钟点（本机时区）分，`[钟点, 中位数, 请求数]`，0 到 23 点都有。
  `wait_by_hour_of` 是要 2、4、8 张的请求同样分开，写法一样，也按 `hours` 算。`hours` 里不到 24 个请求的卡数为 `null`。
- `survival`：闲时任务开跑后能留多久，只有计算集群有。事件是被收回，自己跑完、停掉和还在跑的按“至少留了这么久”算。
  `curve` 是 `[分钟, 还没被收回的比例, 那时还看着几个任务]`，`s5` 到 `s240` 是 5、30、60、240 分钟后还没被收回的比例，没有任务看过那么久时为 `null`。
  跑得很久的任务，几天里没有几个，所以曲线的尾巴取自最近 14 天：`hours` 里至少还看着 20 个任务的那一段照原样，之后从那里接着往下走，
  每一步降的比例和 14 天的曲线相同。`tail_min` 是从第几分钟起接上的，0 表示整条都是 14 天的，`null` 表示没有接，因为 `hours` 已经够 14 天。
  `n` 和 `events` 说的总是 `hours` 里的。
- `mood` 是现在好不好抢，只有计算集群有，`mood_text` 是它的中文：

  | `mood` | `mood_text` | 条件，从上到下取第一个符合的 |
  |---|---|---|
  | `reclaiming` | 正在回收 | 一次回收潮结束还不到 20 分钟 |
  | `unknown` | 说不准 | 最近 72 小时的 1 卡闲时请求不到 3 个 |
  | `easy` | 好抢 | 近 3 小时至少开跑 3 个，照这个速度一般最多等 10 分钟，或最多是平时的 0.6 倍 |
  | `unknown` | 说不准 | 最近 72 小时的请求有一半以上还没开跑，说不出平时要等多久 |
  | `hard` | 难抢 | 近 3 小时至少开跑 3 个，现在要等平时的 1.7 倍以上 |
  | `normal` | 正常 | 近 3 小时至少开跑 3 个，介于上面两种之间 |
  | `hard`、`normal` | | 近 3 小时开跑不到 3 个时，看等得最久的那个 1 卡闲时请求：超过最近 72 小时的 90% 分位是难抢，否则正常。没有请求在排队时说不准 |

  背后的数字在 `wait_now`：`n` 是近 3 小时开跑的 1 卡闲时任务数，`p50` 是现在新提一个 1 卡闲时请求要等多久（比见过的最长的还长时为 `null`）。
  近 3 小时开跑了 3 个以上时，它由两种估计合成：只看这 3 小时的排队，和最近的等待按这 3 小时的开跑速度折算，取两者的几何平均。开跑不到 3 个时只用后一种，
  要是有请求已经等得比这还久，就是 `null`。页面、提醒和 `/api/forecast` 里 `whatif` 的 1 卡一项用的都是这个数。
  `usual_p50` 是平时要等多久，就是 `waits` 里 1 卡的 `p50`。凡是说“平时”的地方都用它。
- `rhythm`：这个集群多久来一次回收潮，只有计算集群有。`days` 是看了多少天，最多 14 天，任务记录没有这么久时更短。`n` 是这些天里的次数，
  `every_h` 是平均多少小时一次，不到 3 次时为 `null`。`last` 是最近一次的开始、结束、卡数和其中我的，一次都没有时为 `null`。
  还不知道任务记录从什么时候起完整时，整项为 `null`。
- `first_day_h`：现在提一个 1 卡闲时请求，从提交起的 24 小时里平均能跑几小时。先排队再跑，排得越久剩下的时间越短，
  跑起来又可能被收回，两件事都按概率算在内。它总是按最近 72 小时算，不随 `hours` 变。调试集群为 `null`，数据太少时也是 `null`。
- `submit`：现在往哪提交，就是 `first_day_h` 最大的计算集群。`reason` 是一句给人看的理由，里面的两个数也按最近 72 小时算。没有数据时整项为 `null`。
- 集群按“计算集群在前、调试集群在后”再按名字排列。`waves` 的格式和 `/api/runs` 相同。

### GET /api/forecast

我在排队的请求还要等多久。依据有两个：

- 最近 72 小时同一集群、同一资源类型的请求等了多久（调试集群不分资源类型）。先看同样卡数的；不到 20 个时，看卡数不小于它一半的，
  因为要的卡越多一般等得越久；这样的也不到 3 个时，才看所有卡数的。
- 闲时队伍最近 3 小时走得多快：开跑了几个，和照那 72 小时该开跑几个相比。只有一半时，每个请求接下来开跑的机会也只算一半。
  该开跑的本来就没几个时改得很少。标准请求和调试集群不看这一条。

```json
{"now": 1797917432,
 "jobs": [{"key": "pt-abc12345:<uid>", "name": "pt-abc12345", "display_name": "eval-ruler-ck16800", "project": "eval",
           "cluster": "gpu-cluster-b", "quota": "SPOT", "gpus": 1, "waited_min": 2.4, "p20": 3.3, "p50": 11.5, "p80": 40.7, "n": 1445,
           "usual": {"gpus": 1, "n": 1445, "p50": 12.8, "p80": 42.6, "p90": 82.8, "days": 3}, "overtaken": {"n": 2, "same": 2}}],
 "whatif": [{"cluster": "gpu-cluster-a", "gpus": 1, "p20": 25.6, "p50": 79.0, "p80": 164.2, "n": 391}],
 "supply": [{"cluster": "gpu-cluster-a", "at": [0, 10, 20, 30, 45, 60, 90, 120, 180, 240, 300, 360, 480, 600, 720],
             "expected": [0.0, 1.5, 2.3, 2.8, 4.4, 5.2, 7.1, 7.9, 9.1, 12.7, 13.1, 14.4, 14.7, 14.8, 14.8]}]}
```

- `p20`、`p50`、`p80` 是**从现在起**还要等的分钟数，已经等了多久考虑在内：只和同样等过这么久的请求比。例如 `p50` 是其中一半在这之前开跑。
  等得比几乎所有请求都久时没法估，为 `null`。`n` 是依据的请求数。
- `jobs` 按 `p50` 从小到大排列，估不出来的在最后。正在启动的任务已经分到了卡，不用再估，不在其中。
- `usual`：同一集群上要同样多张卡的请求平时等多久（分钟），一半等 `p50` 以内，八成等 `p80` 以内。用最近 3 天的请求，不到 10 个时用最近 14 天的，
  `days` 写明是哪一种，还是不到 3 个时整项为 `null`。它不按队伍现在的快慢修正，也不管这个请求已经等了多久。
- `overtaken`：比它晚提交、却先开跑的请求有几个（`n`），其中要的卡不比它少的有几个（`same`）。只数同一条队里的：
  计算集群上闲时和标准各排各的，调试集群只有一条队。
- `whatif`：现在新提一个闲时请求要等多久。1 卡一项的 `p50` 就是 `/api/spot` 的 `wait_now.p50`。每个计算集群都有 1、2、4、8 卡四项，只看正好要这么多张的请求，`n` 是最近 72 小时里有几个，
  还在等的也算，不到 3 个时分位为 `null`。调试集群有 1 卡的一项，2、4、8 卡的要有 20 个以上请求才有。
- `supply`：我在各集群排队的请求，到 `at` 分钟后一共能开跑几张卡（期望值，所以带小数）。

### GET /api/report?days=7

要哪些天的写法和 `/api/usage` 一样：`days`（1 到 400，默认 7）、`month=2026-11`，或者 `from=2026-12-14&to=2026-12-20`。

```json
{"days": 7, "from": 1797379200, "to": 1797917432, "markdown": "# 算力小结：12-16 至 12-22\n\n- 用了 13,146 卡时，……\n"}
```

`markdown` 是一段中文小结，可以直接贴进消息或文档：合计和上一段时间比、按项目的表、用得最多和最少的一天、回收潮、各集群对比。
合计里有一行平均利用率、用上和没用上的卡时，没用上的再折合成一直空着的卡，例如“平均利用率 72%，用上 10,155 卡时，没用上 3,946 卡时，合 25 张卡”。
按项目的表是卡时、平均利用率、没用上、跑完、被收回、停掉和失败，其中“没用上”也折合成卡，例如“17 张”。一次都没采过样时没有这些数。
集群对比说的是所有人的闲时卡，“要 1 张的请求一般等”是中位数。没被收回的比例里，跑完和停掉的只算到结束那一刻，表前面写明这一点。
里面有项目名和集群名，没有任何账号名。各部分说的是同样几天，都从 `from` 起。回收潮和集群对比只能按任务记录算，
记录没有这么久时（`days` 超过 `retention_days`，或者面板刚用上不久）会写明它们说的是近多少天；还不知道记录从什么时候起完整时，这两部分不写。
依据不到 3 个的数写成“—”。`days` 是 1 时，今天到现在和昨天到同一时刻比。
比较的写法是“比前 7 天同一时刻的 14,517 少 7%，前 7 天总共 15,853”，两个数一样时只写一个。那些天都过完了时，集群对比里没有“现在”一列。
“被收回”的意思见上面，小结的最后一句说明它是怎么判断的。

### GET /api/events?after=<id>&limit=100&runs=1|0

`limit` 取 1 到 500。有两种取法，不能同时用，都写时返回 400：

- `after=<id>`：id 比它大的事件，旧的在前。给不能漏掉事件的程序用，不写时从头开始。
- `before=<id>`：id 比它小的事件，新的在前。给往回翻的页面用。`before=0` 是空列表，不是数字时从最新的一条开始。

```json
{"events": [{"id": 12, "t": 1796679207.8, "level": "info", "kind": "job_running",
             "title": "任务开跑", "body": "eval-ruler-ck16800 在集群 B 开跑，用 1 张闲时卡，等了 5 分钟", "job": "pt-abc12345"}],
 "more": false}
```

- `runs=0` 时不要单个任务的事件，也就是 `kind` 以 `job_` 开头的那些。它们最多，只想看别的时不用一页一页翻过去。
- `more` 为 `true` 时，同一个方向上还有这样的事件。接着取时把最后一条的 `id` 当作 `after` 或 `before`。

事件类型见下文。事件是一件一件记的，和通知怎么发（`notify.digest`）没有关系。要弹通知的外壳请用 `/api/messages`，不要从事件里自己拼。

### GET /api/messages?after=<id>

要弹出来的通知本身，给自己显示通知的外壳用（后端用 `SCPANEL_NATIVE_NOTIFY=1` 启动时自己不弹）。
通知的开关、同一次回收潮合成一条、十分钟合成一条（`notify.digest`），后端都已经算好，拿到的直接显示就行。

```json
{"messages": [{"id": 7, "t": 1797917432.2, "title": "集群 B 收回我的 15 张", "body": "别人的也收回了 6 张。我的是 Agent RL 9 张、奖励模型 6 张", "job": null}],
 "open": [{"title": "6 分钟里 3 件事", "body": "1 个开跑，2 个跑完", "job": null}]}
```

- `messages`：编号大于 `after` 的通知，旧的在前，后端只留最近 200 条。`job` 是它说的那个任务的任务名，说的不止一个任务时为 `null`。
  编号在后端每次启动后从 1 开始，所以后端重启以后要从 `after=0` 重新取。
- `open`：还压着没发的，也就是外壳现在就退出的话应该说的话。外壳退出前再取一次，把 `messages` 和 `open` 都显示出来，再停掉后端。平时不要显示它。
- `POST /api/notify-test` 的测试通知也从这里出来。演示里发生的事是编的，所以演示模式下只有这一种，`open` 总是空的。
  编号可以不连续。

Windows、Linux 桌面应用不用这个接口：它和后端在同一个进程里，采集器直接调用它的通知器，退出时先让采集器把压着的说完。

### GET /api/pool/history?hours=24

有卡池时（见快照里的 `pool`），一个项目的卡替别的项目干了多少活。`hours` 取 1 到 `retention_days × 24`。

```json
{"now": 1797917432.6, "hours": 24, "coverage_from": 1796707832.6, "from": 1797831032.6, "step": 1800.0,
 "pairs": [{"from": "agent", "to": "rm", "gpu_hours": 28.41, "course": [0.0, 1.35, 3.0, "...", null]}]}
```

- `pairs`：每对项目一项，卡时多的在前，没有借过的不列。对不上项目的线用线自己的名字。同一个项目的两条线互相借不算。
- `course`：从 `from` 起分成 48 段，每段 `step` 秒，是这一段里平均借出几张卡。面板没开、没人看的那几段是 `null`。各段加起来乘以 `step` 再除以 3600 就是 `gpu_hours`。
- `coverage_from`：从什么时候起记着谁替谁干活，一次都没记过时为 `null`。面板从 1.0.0 起每轮采集记一次，保留 `retention_days` 天。

### GET /api/gpu

我的在跑节点最近一次的显卡数据，以及采样器的状态。`status` 与快照里的 `gpu` 相同（见下文），`nodes` 每个已知节点一行，
包括已经知道 worker 名、但还没采样过的节点。

```json
{"status": {...},
 "nodes": [{"key": "pt-abc12345:<uid>|pt-<uid>-worker-0", "job": "pt-abc12345", "uid": "<uid>",
            "display_name": "grpo-1a2b", "cluster": "gpu-cluster-a", "cluster_display": "gpu_cluster_a",
            "quota": "SPOT", "spec_desc": "8XN6lS-80GB", "node_gpus": 8, "worker": "pt-<uid>-worker-0",
            "state": "ok", "t": 1796679208.6, "sampled_at": 1796679208.6, "stale": false,
            "error": null, "error_kind": null, "ms": 9120, "samples": 6,
            "gpus": [{"index": 0, "name": "H100 80GB HBM3", "util": 63.5, "mem_util": 21.0,
                      "mem_used_mib": 65134, "mem_total_mib": 81559, "mem_pct": 79.9, "temp_c": 50,
                      "power_w": 471.4, "power_limit_w": 700.0, "readings": 6, "procs": 3, "proc_mem_mib": 65112,
                      "low": false, "idle_streak": 0, "idle_since": null, "maybe_idle": false}],
            "procs": [{"gpu": 0, "pid": 799, "mem_mib": 21598}]}]}
```

- `state`：`ok`（最近一次采样成功）、`error`（最近一次失败，`error_kind`、`error` 给出原因；之前成功过时 `gpus` 仍是上次的数字）、
  `pending`（还没采样）。`stale` 表示上次成功的采样早于新鲜期（`status.fresh_seconds`，见下文 `gpu`）。
- `node_gpus`：这个 worker 应有的卡数（按任务规格）。`gpus` 按 `index` 排序，`name` 去掉了开头的 `NVIDIA `。
- `util`、`mem_util`、`power_w` 是一次采样里几次读数的平均；`mem_used_mib`、`temp_c`、`power_limit_w` 取最后一次读数。
  nvidia-smi 给出 `[N/A]` 或 `[Not Supported]` 的字段为 `null`。`mem_pct` = `mem_used_mib / mem_total_mib`。
- `low`：利用率低于 5%。`maybe_idle` 是卡空着，即连续 `idle_streak ≥ 2` 次采样利用率低于 5% 且显存占用低于 10%，`idle_since` 是这一段开始的采样时间。
- `procs`：容器里使用显卡的进程（容器内的进程号和显存，MiB）；`gpu` 为 `null` 表示进程所在的卡不在查询结果里。GPU 的 UUID 只用来对应进程，不返回也不保存。

### GET /api/gpu/history?hours=24

`hours` 取 1 到 `retention_days × 24`。每轮采样后记一个点：当时所有新鲜样本（新鲜期内的最近一次成功采样，见下文 `gpu` 的 `fresh_seconds`）的平均值，
超过 600 个点时按时间分桶平均。

```json
{"hours": 24, "points": [{"t": 1796679208.6, "util": 63.2, "mem_pct": 71.0, "mem_util": 20.8,
                          "gpus": 120, "nodes": 38, "low": 5, "idle": 2}]}
```

### GET /api/gpu/matrix?hours=6&all=0|1&more=0|1

每张卡一行，时间分成等长的格子，每格是这段时间里采样的平均值。`hours` 取 1 到 `retention_days × 24`。

```json
{"now": 1797917432, "from": 1797896100, "step": 300, "n": 72,
 "cards": [{"key": "pt-abc12345:<uid>|pt-<uid>-worker-0#0", "job": "pt-abc12345", "uid": "<uid>", "display_name": "agent-node-s21",
            "project": "agent", "cluster": "gpu-cluster-a", "quota": "SPOT", "worker": "pt-<uid>-worker-0", "gpu": 0, "gpus": 1,
            "started": 1797792541, "ended": null, "util": [88.3, 33.5, "..."], "mem": [77.0, 77.0, "..."],
            "temp": 63.0, "power": 244.6, "read_at": 1797917189, "state": "ok", "low_since": null, "longer": false}]}
```

- 第 `i` 格从 `from + i × step` 开始，一共 `n` 格，最多 288 格。`step` 至少 5 分钟，也不短于两次采样之间的时间，并且是整分钟。
- `util`、`mem` 是利用率和显存占用（%），没有采样的格子为 `null`。一轮采样不会正好落在每一格里，所以刚好空着的一格沿用前一格的值，
  超过 1.5 个采样间隔没有新采样才算空。`temp`、`power` 是最近一次采样的，太旧时为 `null`。
  `read_at` 是最近一次采样的时间，一次都没采到时为 `null`。请用它，不要从格子里推：没读到的那一轮，格子里还是前一次的值。
- `more=1` 时每张卡多两项：`temps` 和 `powers`，是温度（°C）和功率（W），分格和 `util` 一样。
- `state` 是这张卡现在的情况：`ok` 在算；`idle` 空着；`stall` 占着显存没在算；`none` 没有新鲜的读数，或者任务已经结束。
  连续 2 次以上采样利用率低于 5% 才算没在算，这时显存占用低于 10% 是 `idle`，否则是 `stall`。开跑不到 15 分钟的任务还在加载，算 `ok`。
  `low_since` 是连续这几次里最早一次的时间，最多往回看 72 小时，`ok` 和 `none` 时为 `null`。
  `longer` 为 `true` 时，看得到的读数从头就是低的，实际已经更久，只能说“至少”。这三项和 `hours` 无关。
  请用它，不要从格子里推：还没过完的那一格沿用最近一次的值，一次低读数看起来会像两次。`insights` 的 `idle_cards` 数的就是 `idle` 和 `stall`。
- `all=0`（默认）只列在跑的任务的卡，还没采到样的也有一行，各格都是 `null`。`all=1` 再加上窗口里结束的任务的卡。
- `key` 是 `节点#卡号`，节点的写法和 `/api/gpu` 的 `key` 相同。`gpu` 从 0 开始，`gpus` 是这个任务的总卡数。
  MIG 切分卡采到样以后也有一行，这时 `gpus` 是 0。
- 先按项目的颜色号，再按开跑时间排列，没有颜色的“其他”在最后。

### POST /api/gpu/sample

页面上的“立即采样”。成功时唤醒采样线程，返回 `{"ok": true, "started": true, "running": false}`；
一轮正在进行时（包括同一个数据目录下的另一份面板正在采样）返回 `{"ok": true, "started": false, "running": true}`，不另起一轮。距上次按下不到 60 秒时返回
`429 {"ok": false, "reason": "rate_limited", "retry_after": 37, "error": "请 37 秒后再试"}`，并带 `Retry-After` 头。
采样不可用时返回 `409`，`reason` 是 `unsupported`（Windows）、`disabled`（设置里关了）、`no_workspace` 或 `no_user`。

### 日志（/api/logs/open、read、close）

看我自己的一个在跑任务的输出，后端用 `sco acp jobs stream-logs` 读。日志只在内存里，不写进数据库、文件和面板自己的日志，
看起来像密钥的内容在存进内存之前就换成 `••••`（规则和它的局限见 `docs/architecture.md` 的“安全模型”）。

1. `POST /api/logs/open`，请求体 `{"name": "pt-abc12345"}`。返回 `{"id": "<会话>", "name": "pt-abc12345", "state": "opening", "until": null}`。
   这个任务的日志已经开着时返回同一个会话，`state` 可能已经是 `live`。
   任务已经结束、而它结束时日志正开着，返回的是留下来的最后 200 行，`state` 是 `ended`，`until` 说明它到什么时候为止。
2. `GET /api/logs/read?id=<会话>&after=0`，之后每次把上一次答复里的 `next` 当作 `after`：

   ```json
   {"id": "<会话>", "state": "live", "error": null, "first": 120, "next": 134, "lines": ["step 120 loss 0.41", "..."],
    "dropped": 0, "partial": "eval: 45%|████▌     | 45/100", "until": null}
   ```

3. 看完时 `POST /api/logs/close`，请求体 `{"id": "<会话>"}`，返回 `{"ok": true}`。会话不存在或已经关掉时也是这个答复。

- `state`：`opening`（还没收到任何内容，没有输出的任务会一直停在这里）、`live`、`ended`（任务结束或 `sco` 退出了，已有的行还能读）、
  `error`（读失败了，`error` 是说明）、`closed`（又打开了别的日志，这一份让了位，`error` 是说明；不要自动再打开它，不然两个页面会互相挤）。
- `until`：日志已经结束时，是最后一次读到内容的时间（epoch 秒），其他时候为 `null`。
- 行号从 0 开始。`first` 是 `lines` 第一行的行号，一次最多 500 行，正好 500 行说明后面还有，可以马上再读。
  `dropped` 是从 `after` 到 `first` 之间已经丢掉的行数：每份日志只留最近 5000 行、最多 2 MB。一行最长 4000 个字符。
- `partial` 是还没写完的最后一行（常常是进度条），没有时为 `null`。每次答复都用新的替换旧的，写完以后它会出现在 `lines` 里。
- 30 秒没有人读，会话就自动关掉，最晚在下一轮采集之后。一个面板同时最多开 2 份日志，再开一份时，最久没人读的那份关掉，读它的页面得到 `closed`。
- 任务结束时日志正开着，它的最后 200 行会留到面板退出，最多留 20 个任务的。平台上任务一结束就读不到日志了，所以没打开过的没有。
- 换工作空间、换账号或在设置里关掉日志时，开着的马上都关掉，留下的也都丢掉。
- 一次最多处理 0.3 秒左右。输出特别多时，剩下的留给下一次读，不会丢。
- `name` 不像任务名时 400。其他拒绝都带 `kind`，见文末“日志的错误类型”。

### GET /api/aoss/history?hours=168

`hours` 取 1 到 `retention_days × 24`，默认 168。设置里每个桶（`aoss.buckets` 的每一项）一列，每列完一遍记一个点，时间是这一遍开始的时间，
超过 600 个点时按时间分桶平均（`truncated` 取桶内任一点）。

```json
{"hours": 168, "buckets": {"demo-bucket": [{"t": 1796679208.6, "bytes": 1455325123412, "objects": 12107, "truncated": false}],
                           "demo-archive": [{"t": 1796679210.1, "bytes": 31399912345678, "objects": 46210, "truncated": false}]}}
```

`truncated` 为 `true` 的点是下限，来自没有列完的扫描（例如 0.4.0 留下的）。一个桶只要列完过一遍，就只返回列完的那些点，两种不会混在一起。
第一遍还没列完时，列表可能是空的。

### POST /api/aoss/scan

页面上 AOSS 部分的“立即扫描”。设置里的每个桶马上开始一轮：上一遍没列完的接着列，列完了的开始新的一遍，剩下的几轮自己接着来。
成功时唤醒扫描线程，返回 `{"ok": true, "started": true, "running": false}`；
正在扫描时返回 `{"ok": true, "started": false, "running": true}`。距上次按下不到 60 秒时返回
`429 {"ok": false, "reason": "rate_limited", "retry_after": 37, "error": "请 37 秒后再试"}`，并带 `Retry-After` 头。
没打开 AOSS 扫描时返回 `409`，`reason` 是 `disabled`；没填存储桶时是 `no_buckets`。

### GET /api/config 与 POST /api/config

`GET` 返回完整配置（字段见 README 的配置表），包括 `ui`。`POST` 接受部分更新，例如：

```json
{"poll_seconds": 45, "notify": {"queue_long_minutes": 60}}
```

`notify`、`gpu`、`aoss`、`logs` 和 `pool` 里的键合并进现有设置，不会覆盖未提到的键（`aoss.buckets` 本身作为整体替换）；`projects` 和 `ui` 则整个替换。
未知键、类型不对或超出范围时返回 400 和中文说明，配置不变。说明以设置页上这一项的名字开头，例如“任务多久取一次必须在 15 到 600 之间”，
页面据此把它写在那一栏旁边。成功时返回新的完整配置，马上按新设置重新分项目、重拼一次快照，并唤醒采集线程立即跑一轮。只改 `ui` 时这些都不做，也不产生事件。
如果面板运行期间 `config.json` 被手动改过（按修改时间、大小和 inode 判断），保存前先读回文件内容，再在它上面应用这次更新，
所以手动修改不会被覆盖。读回的文件不是合法的 JSON 对象时返回 400，文件和配置都保持不变。
`config.json` 写不进去时（例如磁盘满了）也返回 200：新设置马上生效，每轮采集再试着写一次，写成之前快照里有一条 `config_error` 告警。
这时重启面板，会变回文件里原来的设置。
`port` 只影响命令行 `serve`，下次启动才生效；桌面应用（macOS、Windows、Linux）总是用随机端口。

- `sco_path`：通过这个接口只能改成空字符串（自动查找），或同时满足以下条件的路径：绝对路径；文件名是 `sco`（Windows 上也可以是 `sco.exe`）；
  是普通的可执行文件；属于当前用户或 root；同组用户和其他用户都不能写；所在目录不是所有用户都可写（符号链接两端的目录都检查）。
  Windows 上文件名不区分大小写，不检查属主和写权限，改为看位置：字面路径和解析链接后的真实路径都必须在 `%USERPROFILE%`、
  `%LOCALAPPDATA%`、`%ProgramFiles%`、`%ProgramFiles(x86)%` 或 `%ProgramW6432%` 下，并且都不在 `%TEMP%`、`%TMP%` 下。
  `C:\Users\Public`、`C:\ProgramData`、盘符下新建的文件夹这类其他账户也能放文件的位置一律拒绝，
  说明是“sco 的位置必须在我的用户目录（%USERPROFILE%、%LOCALAPPDATA%）或 Program Files 里……”。
  不满足时返回 400，说明以“sco 的位置”开头，指出哪一条不满足，并提示先退出面板、直接编辑数据目录里的 `config.json`、再重新打开。
  值没有变化时不检查。手动编辑 `config.json` 和环境变量 `SCO_PATH` 不受这个限制。
  这样即使令牌泄露，也不能借面板运行任意程序。Windows 上这一点依赖系统的默认权限：用户目录只有你自己、系统和管理员能写，
  Program Files 普通用户不能写。`profile` 仍按原来的字符规则校验。
- `aoss.endpoint`：必须是 `https://主机[:端口]`，不带路径，保存时去掉末尾的 `/` 并把主机名转成小写。通过这个接口修改时，主机还必须是
  `sensecoreapi-oss.cn` 或它的子域名，否则返回 400，说明以“地址”开头，并提示退出面板后直接编辑 `config.json`。
  请求用你的 AccessKey 签名，这样令牌泄露后也不能把签名请求发往别的服务器。值没有变化时不检查。
- `aoss.buckets`：列表，也接受用逗号（包括全角逗号）或换行分隔的字符串；空格不分隔，它可以是文件夹名的一部分。每项是桶名
  （3–63 个小写字母、数字、点或短横线）或 `桶名/文件夹`；每项首尾的空白去掉，文件夹部分去掉多余的 `/` 后以一个 `/` 结尾
  （`demo-bucket/a//b` 存成 `demo-bucket/a/b/`），重复的去掉，最多 8 项。桶名部分有空白时，说明里提示“多个桶请用逗号分开”。
- `aoss.credentials_file`：通过这个接口修改时必须是绝对路径（可以用 `~`）或空字符串。凭据文件的内容从不经过这个接口。
- `projects`：把我的任务按显示名开头分成项目的规则，最多 24 条。几条都对得上时，开头写得最长的那条生效，和顺序无关，一样长时才看哪条在前：

  ```json
  {"projects": [{"id": "agent", "name": "Agent RL", "prefixes": ["agent-", "arl-"], "slot": 0}]}
  ```

  `name` 是 1 到 24 个字符。`prefixes` 是 1 到 8 个任务名开头，每个由 1 到 40 个字母、数字和 `. _ -` 组成，比较时不分大小写，也可以写成一个用逗号分隔的字符串。
  `slot` 是颜色号，0 到 7，可以不写。`id` 是小写字母、数字和短横线（最长 32 个字符，不能是 `other`），不写时由第一个开头得出。
  `id` 和 `slot` 不能重复。出错时说明以“项目 <第几条>”开头。没有规则管到的任务自动分组，见 `docs/architecture.md` 的“统计口径”。
- `logs.enabled`：能不能在页面里看日志，默认 `true`。关掉时开着的日志马上断开。
- `pool.enabled`、`pool.dir`：卡池状态文件（见快照里的 `pool`）。`pool.dir` 是空字符串（用默认目录 `~/.sensecore_locks/relay`）或绝对路径（可以用 `~`）。
  通过这个接口改成别的目录时，它必须存在、是文件夹并且属于当前用户（Windows 上必须在你的用户目录里），否则返回 400，说明以“卡池目录”开头。
  这样令牌泄露后也不能让面板去读别人的文件。确实要用别人的目录时，退出面板后直接编辑 `config.json`。值没有变化时不检查。
- `notify`：什么时候发系统通知，怎么发。各个开关见 README 的配置表。`notify.digest` 是我的任务的消息怎么发：`each`（逐条）、
  `10min`（十分钟一条）或 `waves`（回收潮和失败）。不管选哪一种，自己失败的任务都会说。`notify.job_reclaimed` 管被收回的，`notify.job_failed` 只管自己出错和不知道原因的。
  旧的配置文件里没有 `job_reclaimed` 时，取 `job_failed` 的值；没有 `gpu_idle` 时算关着，新建的配置里它是开着的。
- `ui`：页面的显示偏好，一个扁平对象，默认 `{}`。最多 48 项；键名必须匹配 `^[a-z][a-z0-9_]{0,31}$`；
  值只能是布尔值、绝对值不超过 2^53 的数字，或不超过 256 个字符、不含控制字符的字符串，否则返回 400。
  页面用到的键有 `theme`（`auto`、`light` 或 `dark`，后端返回页面时也读它）、`side_folded`（侧栏收起），以及各页记住的时间范围、分组和排序，
  例如 `timeline_hours`、`wall_by`、`usage_days`、`spot_hours`、`members_sort`。旧版本留下的键不再使用，留在配置里也没有影响。
  页面启动时从快照的 `config.ui` 读取，改动后稍等片刻把整个对象 POST 回来；浏览器的 `localStorage` 只做缓存。

### POST /api/refresh 与 POST /api/notify-test

- `/api/refresh`：唤醒采集线程立即跑一轮，返回 `{"ok": true}`。
- `/api/notify-test`：发一条测试通知，走的路和别的通知一样，所以 `/api/messages` 里也有它。它不是发生了什么事，所以不写事件。
  返回 `{"ok": true, "sent": true, "method": "osascript"}`。`method` 是当前通知器的发送方式：

  | `method` | 含义 |
  |---|---|
  | `osascript` | macOS，命令行 `serve` 直接发 |
  | `notify-send` | Linux，命令行 `serve` 直接发 |
  | `powershell-toast` | Windows，命令行 `serve` 用 Windows PowerShell 弹出 Toast（以 Windows PowerShell 的名义显示） |
  | `native-shell` | 后端不弹，由 macOS 外壳从 `/api/messages` 取来显示（`SCPANEL_NATIVE_NOTIFY=1`） |
  | `desktop-shell` | Windows、Linux 桌面应用：通知已交给托盘，在 2 秒内成批显示；`sent` 只表示已经入队 |
  | `none` | 这台电脑上没有可用的通知方式，测试通知没有弹出来 |

### GET /api/export

`what` 取 `active`（在跑、在排队的任务）、`recent`（结束的任务）、`users`（成员）、`clusters`（集群）；`fmt` 取 `csv` 或 `json`。
`active`、`users` 和 `clusters` 来自当前快照。`recent` 来自本地数据库：最近 `hours` 小时（默认 24，1 到 336）里结束的每一个任务，新的在前。`show_other_users` 为 `false` 时只有 `users` 会去掉其他成员，`active` 和 `recent` 总是包含工作空间里所有人的任务。
响应带 `Content-Disposition: attachment; filename="scpanel-<what>-<YYYYmmdd-HHMM>.<fmt>"`。

- `active` 和 `recent` 用同一个固定的字段顺序，也就是下文“任务字段”的顺序：`name`、`uid`、`display_name`、`user`、`mine`、
  `cluster`、`cluster_display`、`quota`、`priority`、`spec`、`spec_desc`、`gpus`、`mig`、`cpu`、`mem_gib`、`nodes`、`ready`、
  `node_gpus`、`state`、`phase`、`created`、`started`、`completed`、`suspended`、`updated`、`image`、`wait_s`、`run_s`、`maybe_preempted`、
  `project`、`serving`。最后两列是 1.0.0 加的，前面的列没有动。
  CSV 的列和 JSON 每一行的键都按这个顺序排列；没有任务时 CSV 也有表头。`users` 和 `clusters` 的列按第一次出现的顺序排列。
- `recent` 可能有上万行，所以边读边发，响应里没有 `Content-Length`。只有快照才知道的列，不在快照里的较早任务是空的（JSON 里是 `null`）。
  一开始就读不了时返回 500，发到一半读不下去时，最后一行是“中断了，后面的没有读到”。
- JSON：对应的数组（时间是 epoch 秒）。
- CSV：UTF-8 带 BOM（方便 Excel 打开）。嵌套对象展开成 `by_quota.SPOT.running_gpus` 这样的列名，列表写成 JSON 字符串，
  布尔值写成 `true`/`false`（与 JSON 相同），时间字段（`created`、`started`、`completed`、`suspended`、`updated`）转成本地时间 `YYYY-MM-DD HH:MM:SS`。
  以 `= + - @`、制表符或回车开头的单元格前面加单引号，防止被电子表格当成公式。

### GET /api/doctor

```json
{"checks": [{"name": "找到 sco", "ok": true, "detail": "/path/to/sco"},
            {"name": "工作空间可列任务", "ok": false, "detail": "server：502 Bad Gateway", "text": "平台出错了：502 Bad Gateway"},
            {"name": "能看到我的账号", "ok": false, "detail": "...", "warn": true}]}
```

`text` 是给人看的说明，只有调用 `sco` 失败的项才有。显示时先用它，没有时用 `detail`。`detail` 在这些项里是“错误类型：平台的原话”，给程序看。

依次检查：找到 sco、sco 版本、sco 已登录、工作空间可列任务、能看到我的账号、CCI 容器可读、AFS 可读、显卡采样、数据目录可写。
“sco 已登录”看的是列任务的回答，不另外发请求。没登录时，后面几项问平台的都不再问，因为会是同一个原因，结果里也没有它们。
平台只说“没有权限”（403）、没提 AccessKey 或签名时，说不准是没登录还是没开通，就不列这一项。没填工作空间时，问平台的只剩“工作空间”和“AFS 可读”两项。
打开 AOSS 扫描时，在显卡采样之后再加“AOSS 凭据”和每个桶一项“AOSS 存储桶 <桶>”：每个桶发一次 `max-keys=1` 的列举请求（计入请求次数），
失败时带 `warn`，说明里是错误的中文说明。
“显卡采样”只看这台电脑能不能用、设置里开没开，不执行 exec；Windows 上它是带 `warn` 的项（暂不支持，别的页照常）。
带 `"warn": true` 的项是新账号也可能出现的情况，不算硬性失败（`python3 -m scpanel doctor` 的退出码也不把它们算进去）。
找不到 sco 时只返回第一项；没有伪终端的平台（Windows）上还会接着返回“显卡采样”这一项。

## 快照（GET /api/snapshot）

采集线程每轮结束时生成一份快照并缓存，接口直接返回缓存（还没跑过时现场拼一份）。

带 `?since=<上次快照的 generated_at>` 时，如果快照没有变过，只返回 `{"unchanged": true, "generated_at": 1796679208.6}`。
页面每几秒问一次，用它省掉重复传整份快照。`since` 不是数字或对不上时照常返回整份。只改了 `ui` 也算没有变。采集停下时（见 `stopped`）总是返回整份。

顶层字段：

| 字段 | 说明 |
|---|---|
| `version` | 快照格式版本，目前为 `1` |
| `generated_at` | 生成时间（epoch 秒） |
| `stopped` | 平时为 `false`。为 `true` 时采集停下了：上一轮中途出错，或者有数据源早该更新却没有更新。这时的数字都是之前取到的 |
| `setup_required` | 没设置工作空间时为 `true`，此时不采集，任务、集群、成员等列表为空，页面停在“开始使用” |
| `demo` | 是否演示模式 |
| `config` | `{"workspace", "user_name", "poll_seconds", "show_other_users", "reserved_quota_gpus", "ui_refresh_seconds", "history_hours", "logs_enabled", "sco_command", "sco_flags", "ui"}`。`ui` 总是现在的值，不等下一份快照。`sco_command` 和 `sco_flags` 给页面写“复制到终端里运行”的命令用：前一个是面板找到的 sco，已经按终端的写法加好引号（Windows 上前面有 `& `），没找到或者演示模式下是空字符串；后一个是要接在最后的参数，设了 `profile` 时是 ` --profile=<名>`，前面带空格，否则是空字符串 |
| `sources` | 各数据源状态 |
| `summary` | `ws`（所有人）、`mine`（我的）、`cci` 三个汇总块 |
| `deltas` | 我的几个数在一小时前（卡时是前一天）是多少，见下文 |
| `projects` | 我的项目，每个项目一行，见下文 |
| `pool` | 几个调度程序互相借节点的情况，没有时为 `null`，见下文 |
| `clusters` | 集群行 |
| `jobs` | 活跃任务：我的在前，再按阶段（运行、启动中、恢复中、停止中、排队）和创建时间排序 |
| `recent` | 最近 `history_hours` 小时内结束的任务，按结束时间倒序，最多 300 条 |
| `users` | 成员行；`show_other_users` 为 `false` 时只有自己 |
| `cci_apps` | CCI 容器 |
| `afs` | AFS 配额块，没有数据时为 `null` |
| `node_mix` | 我的在跑节点和排队请求按每个 worker 卡数的构成，见下文 |
| `gpu` | 显卡采样的状态和我的显卡汇总，见下文 |
| `aoss` | AOSS 扫描的状态和各桶最近一次的结果，见下文；不含任何凭据 |
| `alerts` | 当前仍成立的告警 |
| `events` | 最近 50 条事件（新的在前） |
| `collector` | 采集统计：`cycles`、`cycle_ms`、`last_cycle_at`、`described`、`deleted`、`describe_failed`、`vanished_pending`、`skipped`（上一轮里格式不对、跳过没用的任务记录数） |
| `insights` | 现在值得留意的事，最多 8 条，见下文 |

### sources

键为 `jobs_active`（活跃任务）、`jobs_recent`（新任务）、`cci`（CCI 容器）、`afs`（AFS 用量），每个都是：

```json
{"ok": true, "updated_at": 1796679208.6, "latency_ms": 209, "error": null, "error_kind": null,
 "count": 40, "stale": false, "enabled": true, "fails": 0}
```

- `ok`：`null` 表示还没跑过，`false` 表示最近一次失败（`error`、`error_kind` 给出原因，`fails` 是连续失败轮数）。
- `stale`：数据源启用且最近一次失败，或距上次成功超过“3 倍轮询间隔 + 30 秒”。取快照的时候现看，所以采集停下以后它也会变成 `true`。
- `enabled`：AFS 在没有卷 ID 时为 `false`。
- `jobs_recent` 另有 `backfill`：`{"done": true, "pages": 5, "jobs": 959}`。回填进行中 `done` 为 `false`；
  回填失败时 `done` 也是 `false`，并带 `error`（sco 返回的错误说明），5 分钟后重试。
- `jobs_recent` 还有 `coverage_from`：本机有完整任务记录的起点（epoch 秒），即已完成的回填覆盖到的最早创建时间，
  不早于 `retention_days` 天前。还没完成过回填、换了工作空间，或者新任务列表中断得比 `retention_days` 还久时为 `null`，
  直到下一次回填完成。中断可能是面板关着、电脑休眠，也可能是这个列表一直失败。中断短一些时，回填从断开的地方接着取，这个起点不变。
  清掉旧记录时起点跟着往后移，之后把 `retention_days` 调大也不会退回去，因为那几天的记录已经没有了。
  统计窗口早于这个时间时，数字可能偏小，页面会提示。

### summary

```json
"ws":   {"running_jobs": 33, "running_gpus": 113, "queued_jobs": 7, "queued_gpus": 23,
         "starting_jobs": 0, "starting_gpus": 0, "recovering_jobs": 0, "active_users": 6,
         "spot_running_gpus": 109, "reserved_running_gpus": 4, "spot_queued_gpus": 23, "reserved_queued_gpus": 0},
"mine": {"running_jobs": 5, "running_gpus": 27, "queued_jobs": 1, "queued_gpus": 2, "starting_jobs": 0,
         "reserved_running_gpus": 1, "reserved_quota_gpus": 1, "spot_running_gpus": 26,
         "gpu_hours_24h": 223.6, "finished_24h": 48, "failed_24h": 2, "reclaimed_24h": 8, "maybe_preempted_24h": 8},
"cci":  {"apps": 16, "running": 2, "running_gpus": 2, "mine_running": 1}
```

每个活跃任务只算在一边：已经开跑的占着卡，算 `running`，正在恢复和正在停止的也在内；还没开跑的在等卡，算 `queued`，正在启动的也在内。
`starting_*` 和 `recovering_jobs` 把正在启动和正在恢复的再单独数一次。集群、成员、项目各行，`node_mix` 和历史曲线也这样算。
`reserved_running_gpus` 按资源类型数，调试集群上的标准任务也在内。它们不占标准卡配额，所以“标准卡空着”不看它们。
`active_users` 是有活跃任务的成员数。GPU 时 = 任务运行区间与最近 24 小时的交集时长 × 卡数。
`finished_24h`、`failed_24h`、`reclaimed_24h` 是我最近 24 小时跑完、失败和被收回的任务数，一个任务只算一次。
`maybe_preempted_24h` 是 `reclaimed_24h` 在 0.4.0 里的名字，两个数总是一样。
`cci.running_gpus` = 运行中容器的每实例卡数 × 就绪实例数。

### deltas

```json
{"running_gpus_1h": 85, "queued_gpus_1h": 25, "gpu_hours_24h_prev": 2081.89, "util_1h": 70.7}
```

给数字旁边的小比较用：我一小时前在跑和排队的卡数，再往前 24 小时（48 到 24 小时前）的卡时，一小时前的利用率。
不知道时为 `null`：没设置账号名，任务记录还没有回溯到那么早，或者一小时前后 15 分钟内没有采样。

### projects

```json
{"id": "agent", "name": "Agent RL", "slot": 0, "auto": false,
 "running_jobs": 34, "running_gpus": 37, "queued_jobs": 4, "queued_gpus": 7,
 "gpu_hours_24h": 791.15, "finished_24h": 92, "failed_24h": 1, "reclaimed_24h": 54,
 "sampled_gpus": 35, "util": 59.4, "mem_pct": 73.7, "low_gpus": 1, "idle_gpus": 1, "serving_gpus": 34}
```

- `slot` 是颜色号，0 到 7，一个项目一直用同一个。`id` 为 `other`（其他）的一行收着太小、分不成组的任务，它的 `slot` 是 `null`，排在最后。
  `auto` 表示是自动分出来的，不是设置里的规则。
- `failed_24h` 不含被收回的，那些在 `reclaimed_24h`。
- `util`、`mem_pct` 是新鲜样本的平均值，没有时为 `null`。`sampled_gpus` 是有新鲜样本的卡数，`low_gpus` 是利用率低于 5% 的，
  `idle_gpus` 是其中空着、显存也几乎没占的，条件和 `gpu` 块相同。
- `serving_gpus`：现在真正在给这个项目干活的我的卡数，包括从别的项目借来的，不包括借出去的。没有 `pool` 时为 `null`。
- 快照的 `jobs` 和 `recent` 里出现的项目都在这里，别的不列。没设置账号名时是空列表。

### pool

有的人在一台电脑上跑几个调度程序，每个管一条线，节点空着时互相借用。每个程序把自己的状态写成一个 JSON 文件，
面板只读这些文件（`pool.enabled`、`pool.dir`）。没有这样的文件，或者都超过 30 分钟没更新时，`pool` 是 `null`。

```json
{"lines": [{"line": "agent", "at": 1797917250.0, "template": "2026-12-17a", "lends": 3, "borrows": 0, "project": "agent"}],
 "jobs": {"pt-abc12345": {"owner": "agent", "serving": "rm", "since": 1797914208.0, "slot": "s05"}},
 "standard": {"job": "pt-def67890", "owner": "agent", "serving": null, "since": 1797913634.6}}
```

- `lines`：每条线一行。`at` 是它最近一次写文件的时间，`lends`、`borrows` 是现在借出和借入的节点数（按任务数，不是卡数），
  `project` 是这条线对应的项目，对不上时为 `null`。
- `jobs`：借过节点的那些在跑任务。`owner` 是交这个任务的线，`serving` 是它现在在给哪条线干活，干自己的活时为 `null`。
  `since` 是从什么时候起在给那条线干活，干自己的活时、说不出来时为 `null`。文件里只有第一次和最后一次的时间，同一个节点回到同一条线时，用面板自己记下的。
- `standard`：标准卡现在在哪个任务手里，没有时为 `null`。它的 `since` 是现在用这张卡的那条线从什么时候起拿到它，
  从任务开跑起就是它，或者说不出来时为 `null`。
- 这里的 `owner`、`serving` 都是线的名字（`lines[].line`）。任务字段里的 `serving` 则是项目的 `id`。
  `serving` 可能是一条没有列在 `lines` 里的线，它的文件太旧或者不在这个目录里。

### clusters

```json
{"name": "gpu-cluster-a", "display_name": "gpu_cluster_a", "kind": "computing",
 "running_jobs": 13, "running_gpus": 18, "queued_jobs": 2, "queued_gpus": 2, "starting_jobs": 0, "starting_gpus": 0,
 "by_quota": {"SPOT": {"running_jobs": 10, "running_gpus": 15, "queued_jobs": 2, "queued_gpus": 2},
              "RESERVED": {"running_jobs": 3, "running_gpus": 3, "queued_jobs": 0, "queued_gpus": 0}},
 "oldest_queue_min": 52.7,
 "wait_recent": {"hours": 6, "n": 28, "p50": 19.5, "p80": 41.0, "p90": 57.3},
 "eta_1gpu_spot_min": 22.4, "eta_samples": 16,
 "started_1h": 10, "finished_1h": 6, "failed_spot_1h": 1, "short_spot_fail_1h": 0,
 "cci_running": 1}
```

- 集群列表是活跃任务、近期任务和 CCI 容器里出现过的集群的并集；名字含 `debug` 的 `kind` 为 `debug`，其余为 `computing`，计算集群排在前面。
- `oldest_queue_min`：现在等得最久的请求已经等了几分钟。
- `wait_recent`：近 6 小时开跑的任务等了多久（分钟），一半等 `p50` 以内，八成等 `p80` 以内。
- `eta_1gpu_spot_min`：近 6 小时开跑的 1 卡闲时任务排队时长中位数，样本（`eta_samples`）少于 3 个时为 `null`。
- `short_spot_fail_1h`：近 1 小时失败的闲时任务中，开跑后 15 分钟内就失败的个数。

### 任务字段

`jobs`、`recent`、`/api/jobs` 和 `/api/job` 里的任务都是 `model.normalize_job` 的输出，加上最后两个字段。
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
| `node_gpus` | 每个副本（worker）的卡数及副本数，`[[每副本卡数, 副本数], ...]`，按卡数降序，例如 `[[8, 2]]`。CSV 导出里写成 JSON 字符串 |
| `state`, `phase` | 原始状态和归类后的阶段，见下表 |
| `created`, `started`, `completed`, `suspended`, `updated` | epoch 秒，没有时为 `null` |
| `image` | 镜像路径的最后一段 |
| `wait_s` | 已开跑：开跑 − 创建；排队中：现在 − 创建；其他为 `null` |
| `run_s` | 已开跑时的运行时长（到结束、暂停或现在） |
| `maybe_preempted` | 闲时任务开跑后变成 FAILED |
| `project` | 我的任务所属项目的 `id`，别人的任务为 `null` |
| `serving` | 这个在跑的任务被借去给哪个项目干活（项目的 `id`，对不上项目时是那条线的名字），干自己项目的活时为 `null`。只有快照、`/api/jobs?scope=active` 和导出里有 |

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
要看点开的那一次，用 `/api/job/history?key=<任务名:uid>`，它查的是本机的记录。页面的任务详情就是这样取的。

### node_mix

只统计我的任务（`config.user_name`）；没设置账号名时 `me` 为 `false`，各项都是 0。

```json
{"me": true,
 "running": {"nodes": 12, "gpus": 40, "jobs": 9,
             "by_gpus": [{"gpus": 1, "nodes": 5, "gpu_total": 5, "jobs": 5, "standard": true,
                          "models": [{"name": "H100 80GB HBM3", "nodes": 5}]},
                         {"gpus": 2, "nodes": 3, "gpu_total": 6, "jobs": 2, "standard": true, "models": [...]},
                         {"gpus": 4, ...}, {"gpus": 8, ...}],
             "other": {"nodes": 0, "gpus": 0},
             "by_quota": {"SPOT": {"nodes": 11, "gpus": 39, "jobs": 8, "by_gpus": [...]}, "RESERVED": {...}},
             "by_cluster": [{"name": "gpu-cluster-a", "display_name": "gpu_cluster_a", "kind": "computing",
                             "nodes": 7, "gpus": 23, "jobs": 5, "by_gpus": [...], "by_quota": {...}}],
             "models": [{"name": "H100 80GB HBM3", "source": "nvidia-smi", "nodes": 10, "gpus": 36},
                        {"name": "1XN6lS-80GB", "source": "spec", "nodes": 2, "gpus": 4}]},
 "queued": {"nodes": 2, "gpus": 9, "jobs": 2, "by_gpus": [...], "other": {...}, "by_quota": {...}}}
```

- 节点是 worker（副本）：一个 8 卡 × 2 副本的任务算 2 个 8 卡节点。卡数取任务规格里每个副本的卡数（见任务字段 `node_gpus`）。
- `running` 是占着卡的任务，`queued` 是还没开跑的，和 `summary` 的算法相同。`by_gpus` 按卡数升序，1、2、4、8 卡总是列出（可能为 0），
  其他卡数（包括 0 卡的 CPU 或 MIG 节点）`standard` 为 `false`，并汇总在 `other` 里。
- 型号：采样到的 nvidia-smi 名称（`source: "nvidia-smi"`），还没采样时用任务规格描述（`source: "spec"`）。

### gpu

```json
{"enabled": true, "supported": true, "reason": null, "reason_text": null,
 "interval_seconds": 300, "concurrency": 3, "timeout_seconds": 45, "max_nodes": 64,
 "running": false, "elsewhere": false, "next_round_at": 1796679508.6, "manual_min_interval": 60, "manual_ready_at": null,
 "nodes_known": 52, "fresh_seconds": 900, "period_seconds": 300,
 "round": {"started_at": 1796679208.6, "finished_at": 1796679301.2, "duration_s": 92.6, "length_s": 92.6, "manual": false,
           "nodes_total": 52, "planned": 40, "sampled": 38, "failed": 2, "skipped": 12, "not_ready": 0,
           "worker_lists": 3, "aborted": null, "errors": {"timeout": 1, "smi_error": 1}},
 "summary": {"nodes": 38, "gpus": 120, "avg_util": 63.2, "avg_mem_pct": 71.0, "avg_mem_util": 20.8,
             "low_gpus": 5, "idle_gpus": 2, "power_w": 41250.3, "temp_max": 78, "newest_at": 1796679301.0,
             "oldest_at": 1796678700.4, "models": [{"name": "H100 80GB HBM3", "gpus": 120}]},
 "errors": {"timeout": 1},
 "missed": [{"run": "pt-abc12345:<uid>", "worker": "pt-<uid>-worker-0", "t": 1796679301.2, "kind": "timeout"}],
 "thresholds": {"low_util_pct": 5.0, "idle_mem_pct": 10.0, "idle_streak": 2, "settle_seconds": 900}}
```

- `reason`：不采样的原因，`unsupported`（这台电脑没有伪终端，即 Windows）、`disabled`、`no_workspace`、`no_user`；能采样时为 `null`。
  `reason_text` 是给页面看的中文说明。
- `round`：上一轮。`planned` 是这一轮采的节点数（不超过 `max_nodes`），`skipped` 是没轮到的节点（因为上限、`get-workers` 次数用完或本轮提前结束），
  下一轮先采它们；`not_ready` 是还不是 Running 的 worker；`worker_lists` 是这一轮调用 `get-workers` 的次数（不超过 `max_nodes`）；
  `aborted` 是本轮提前结束的原因（`auth`、`rate_limited` 或 `not_installed`：换一个节点也会一样失败，所以遇到第一个就停），正常结束时为 `null`；
  `errors` 按错误类型计数（见文末“显卡采样的错误类型”）。`failed` 也包括取 worker 列表失败的任务（`errors.workers`）。
  `duration_s` 是这一轮的实际用时（不含电脑睡眠的时间）；`length_s` 是算轮距用的用时，一般等于 `duration_s`；本轮提前结束、或者所有节点都失败时，沿用上一轮完整的用时。
- `period_seconds`：轮距，即两轮开始之间的时间，`max(间隔, 一轮用时 + 半个间隔)`。一轮比半个间隔长时，下一轮在它结束半个间隔后才开始。
- `fresh_seconds`：新鲜期。一个节点最近一次成功采样在这段时间以内才算进汇总、趋势和“没在算”。
  它是 `max(3 × 轮距, 15 分钟, min((轮数 + 1) × 轮距, 6 小时))`，轮数是轮完一圈要几轮，即 `ceil(节点数 / max_nodes)`。
- `summary`：我的在跑节点里新鲜样本的平均值；`errors` 是最近一次采样失败的节点数，按类型。
- `missed`：最近一次没读到的是哪些节点，新的在前，最多 256 个。`run` 是任务的 `key`，`t` 是那次的时间，`kind` 是错误类型。
  连节点名单都没取到的任务，`worker` 是空字符串，`kind` 是 `workers`。
- `manual_ready_at`：“立即采样”下一次可用的时间；`next_round_at`：下一轮计划开始的时间（上一轮开始后一个间隔；上一轮实际用时超过半个间隔时，还要在它结束半个间隔之后）。快照里的 `running` 可能晚一轮采集才更新，
  实时的在 `/api/gpu`。
- `thresholds`：判断一张卡在不在算的界线。开跑不到 `settle_seconds` 的任务还在加载，`/api/gpu/matrix` 的 `state` 和 `insights` 不评价它。
- `elsewhere`：同一个数据目录下的另一份面板正在采样。这时 `running` 是 `false`、`next_round_at` 是 `null`，这一份等它的结果，
  “立即采样”返回 `{"ok": true, "started": false, "running": true}`。那一份被强行结束、来不及收尾时，它的进程不在了，这里马上变回 `false`。

### users

```json
{"user": "L900000003", "mine": false, "running_jobs": 9, "running_gpus": 28, "queued_jobs": 0, "queued_gpus": 0,
 "jobs_24h": 59, "gpu_hours_24h": 239.44, "failed_24h": 1, "reclaimed_24h": 5}
```

按在跑的卡、在排队的卡、24 小时卡时降序排列。`failed_24h` 不含被收回的，那些在 `reclaimed_24h`。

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
 "used_files": 3155251, "files_quota": null, "state": "setting", "used_pct": 72.727, "step_bytes": 109951162777,
 "level_bytes": 1802341204000, "growth_bytes_per_day": 36421276127, "growth_since": null, "jump_bytes": null,
 "days_to_full": 16.9, "full_from": 1798007000, "full_to": 1798268000}
```

容量按 1024 进位换算，`used_text`/`quota_text` 保留 sco 原样的文字。`files_quota` 为 `null` 表示不限（sco 显示 0）。
`used_pct` 最多带 3 位小数，显示时再取整。`step_bytes` 是读数的一档有多大：平台写 `1.6 TB`，实际是 1.55 到 1.65 TB。

`growth_bytes_per_day` 是最近 7 天的读数连成的直线（最小二乘）每天长多少。只有增速为正时才给 `level_bytes`、`days_to_full`、`full_from` 和 `full_to`。
刚用上面板时要等一等：读数变过两档，或者看了 3 天以上，才有增速，在那以前这五项都是 `null`。
头几个小时里正好跳一档，看起来像一天长半个 TB，实际可能只有它的十分之一。样本跨度不足 6 小时时也是 `null`。

- `level_bytes`：现在大约用了多少。写满一档常常要几天，所以它不是读数，而是那条直线现在的位置，离读数最多半档。
- `days_to_full`：从 `level_bytes` 算起还有几天写满。不从读数算，不然读数每跳一档，写满的日子就跳几天。
- `full_from`、`full_to`：写满的日子最早和最晚是什么时候。每个读数都可能差半档。最早的那天，是已经多写了半档、
  又按读数允许的最快速度长。最晚的那天，是少写了半档、又按读数允许的最慢速度长，最慢算到直线的四分之一。
- `growth_since`、`jump_bytes`：用量突然变过时，上面这些只看那次变化以后的读数。突然变化要超过 3 档半，并且超过配额的 10%：
  多出来的看 3 小时以内，少掉的看 24 小时以内，例如删掉了一大批检查点。面板停过一段时间时，前后两次读数之间少了这么多也算。
  `growth_since` 是从什么时候起算，`jump_bytes` 是那次变了多少，少了是负数。变化以后还不到一天时没有增速，也没有写满的日子。没有这样的变化时两项都是 `null`。

写满的日子仍然只是估计，显示时要写“约”，页面同时写出最早是哪天。

### aoss

AOSS 扫描在自己的线程里进行，不属于 `sources`，出错时不产生告警和事件，也不影响 `/api/summary` 的 `status`。
每轮结束后快照会立即重新拼一次。

三个词：**一遍**是把一个桶从第一个键列到最后一个键，只有列完的一遍才给出准确的总量。**一轮**是一遍里连续的最多 `max_pages` 页，
一页就是一次请求、1000 个对象。一轮列不完时隔 `round_pause` 秒接着列下一轮，出错或重启后也从停下的地方接着列。
页面显示的总是上一次列完的结果，下一遍进行时不变。只有还从来没列完过时显示的是下限，它随着每一轮变大。

```json
{"enabled": true, "demo": false, "endpoint": "https://aoss.cn-sh-01b.sensecoreapi-oss.cn", "internal": false,
 "region": "cn-sh-01b", "path_style": false, "poll_seconds": 1800, "max_pages": 40, "page_keys": 1000, "round_pause": 60,
 "manual_min_interval": 60, "manual_ready_at": null, "running": false, "next_scan_at": 1796681008.6,
 "credentials": {"path": "/Users/me/Library/Application Support/SCPanel/aoss_credentials", "profile": "default",
                 "exists": true, "readable": true, "private": true, "demo": false,
                 "key_command": "cd /Users/me/slai-sensecore-panel && python3 -m scpanel aoss-key"},
 "requests_month": {"month": "2026-12", "requests": 345},
 "buckets": [
   {"spec": "demo-bucket", "bucket": "demo-bucket", "prefix": "", "state": "ok", "scanning": false, "elsewhere": false,
    "stale": false, "last_attempt_at": 1796679208.6, "last_requests": 40, "error": null,
    "next_at": 1796679320.1, "every_seconds": 2925,
    "pass": {"started_at": 1796679208.6, "updated_at": 1796679260.1, "rounds": 1, "pages": 40, "requests": 40,
             "objects": 40000, "bytes": 912680550400, "at": "project-c/", "progress": 0.623},
    "scan": {"started_at": 1796676283.0, "finished_at": 1796676394.0, "duration_s": 51.0, "rounds": 2, "pages": 65, "requests": 65,
             "total_bytes": 1455325123412, "objects": 64210, "truncated": false, "max_pages": 40,
             "endpoint": "https://aoss.cn-sh-01b.sensecoreapi-oss.cn", "growth_bytes_per_day": 15642637340,
             "folders": [{"name": "project-a/", "bytes": 1094758342677, "objects": 42890, "truncated": false},
                         {"name": "", "bytes": 1468006, "objects": 13, "truncated": false}],
             "folders_total": 6, "other": null}},
   {"spec": "demo-locked", "bucket": "demo-locked", "prefix": "", "state": "error", "scan": null,
    "error": {"kind": "denied", "label": "被拒绝", "status": 403, "code": "AccessDenied", "at": 1796679210.3,
              "hint": "AOSS 不让列出这个桶，回答是 AccessDenied。可能是学院只允许在平台内网里读，也可能是这个 AccessKey 没有读权限。……"}, "...": "..."}]}
```

- `credentials`：凭据文件的路径和状态，从不包含文件内容。`exists`、`readable` 是文件在不在、能不能读；`private` 是同组和其他用户都不能读写
  （只在 macOS 和 Linux 上判断，Windows 上为 `null`）。演示模式下 `demo` 为 `true`，不读凭据文件。
  `key_command` 是在这台电脑的终端里写入 AccessKey 要运行的整条命令：从仓库运行时是 `cd <目录> && python3 -m scpanel aoss-key`
  （Windows 上是 `cd '<目录>'; py -m scpanel aoss-key`），Windows 安装版和便携版是 `& '<程序目录>\scpanel.exe' aoss-key`，
  Linux 预编译包是 `<程序路径> aoss-key`；面板用的不是默认数据目录时末尾加 `--data-dir <目录>`。错误说明（`hint`）里提到的命令也是它。
- `next_scan_at`：最早到期的桶下一次发请求的时间，每个桶自己的在 `buckets[].next_at`。规则是：
  - 一遍还没列完：上一轮结束 `round_pause` 秒后接着列。这一轮失败时等到它开始 `poll_seconds` 秒后再试。
  - 一遍列完了：从这一遍开始算起，过 `every_seconds` 秒开始下一遍。`every_seconds` 平时就是 `poll_seconds`，大桶更长：
    上一遍每列一页算 `poll_seconds ÷ max_pages` 秒，最多算 90 秒。默认设置下是每页 45 秒，例如一百万个对象大约 12.5 小时列一遍。
  - 从没扫过，或者地址、区域、路径方式、凭据文件、profile 改过：马上到期。
  - 上次没读到凭据（`no_credentials`、`bad_credentials`，没有发出请求）、而凭据文件之后被改写过：马上到期。
  - 上次被服务器拒绝（`invalid_key`、`signature`、`denied`、`no_bucket`）、而凭据文件里这一节的 AccessKey 之后换了：
    在那次尝试开始 5 分钟后到期（只改了文件里别的内容不算，那次尝试是同一个数据目录下的另一份面板做的也一样）。
  - 上次尝试的开始时间比现在晚 5 分钟以上（本机时钟之后被往回调过）：马上到期。

  状态存在数据库里，重启后照常按间隔，不会提前重扫。只有一种情况例外：上次被服务器拒绝，而这份面板是在那次尝试之后才启动的、
  启动前凭据文件又被改写过，这时它不知道那次用的是哪个 AccessKey，就按换了算，在那次尝试开始 5 分钟后到期，每个桶通常最多因此多扫一次。
- `manual_ready_at`：“立即扫描”下一次可以按的时间，可以马上按时为 `null`。60 秒的间隔按单调时钟计，往回调系统时钟不会延长它。
- `requests_month`：本机这个数据目录在本月（北京时间）发出的 AOSS 请求次数，包括失败的请求和自检时的请求。
- 每个桶：`spec` 是设置里的那一项，`prefix` 是文件夹部分（没有时为空字符串）。`state` 是 `running`（正在扫描；`elsewhere` 为真时是
  同一个数据目录下的另一份面板在扫描）、`error`（最近一次尝试失败）、`ok` 或 `pending`（还没扫过）。另一份面板的扫描最多算 30 分钟；
  写下它的进程在本机已经结束时（面板在扫描中途退出或被强行结束）马上不算，`elsewhere` 为假。
  两轮之间 `state` 是 `ok`（上一轮失败时是 `error`），一遍还没列完要看 `pass`。
  `scan` 是最近一次**列完**的结果，之后失败了它也还是那次的数字，`error` 给出失败的原因。
  `stale` 表示上次列完早于“3 倍 `every_seconds` 加 10 分钟”。`last_requests` 是最近一次尝试发出的请求数。
- `next_at`：这个桶下一次发请求的时间，正在扫描或没打开时为 `null`。`every_seconds`：从一遍开始到下一遍开始的秒数。
- `pass`：还没列完的这一遍，没有时（包括第一轮正在进行时）为 `null`。`rounds`、`pages`、`requests`、`objects`、`bytes` 是到现在列了多少，
  `at` 是列到了哪个顶层文件夹（按字母顺序；空字符串是这一层的文件，不知道时为 `null`），`updated_at` 是上一轮结束的时间，
  `progress` 是和上一次列完时的对象数比的进度，0 到 0.99，第一遍不知道总数，为 `null`。
- `scan.folders`：按顶层文件夹（扫描的是 `桶名/文件夹` 时，按它下面的子文件夹）汇总，按大小降序，最多 50 项；`name` 以 `/` 结尾，
  空字符串表示直接放在这一层的文件。其余文件夹合计在 `other`（`{"folders", "bytes", "objects", "truncated"}`），没有时为 `null`；`folders_total` 是文件夹总数。
- `scan.truncated`：还从来没列完过。这时 `total_bytes`、`objects` 是下限，`folders_total` 是到现在见到的文件夹数。
  每个文件夹自己的 `truncated` 为 `false` 时，它已经列完，数字是准的。列完的一遍里全是 `false`。
- `scan.rounds`、`pages`、`requests`、`duration_s` 都是整遍的，`duration_s` 不含两轮之间的停顿。数字是在 `started_at` 到 `finished_at` 之间收集的。
- `scan.growth_bytes_per_day`：最近 7 天列完的各遍的总量的最小二乘斜率，跨度不足 6 小时时为 `null`。
- `error`：`kind` 见文末“AOSS 的错误类型”，`label` 是它的简短中文名，`hint` 是给用户看的中文说明，`status` 是 HTTP 状态码，
  `code` 是 S3 错误代码（例如 `AccessDenied`），`at` 是出错的时间。服务器返回的错误信息本身不转述，因为签名错误的回复里会带着 AccessKey ID。

### insights

现在值得留意的事，由快照和统计里的数字按规则得出，重要的在前，最多 8 条。它们只给页面看，不写进事件，也不发通知。

```json
{"id": "idle_cards", "kind": "idle_cards", "level": "warning", "title": "5 张卡没在算",
 "body": "1 张空着，4 张占着显存。奖励模型 3 张、Agent RL 1 张、长上下文 1 张，最久的已经 21 小时，利用率低于 5%。",
 "metric": "5 张", "since": 1797865989,
 "runs": [{"key": "pt-abc12345:<uid>", "name": "rm-critic-13b-s6", "project": "rm", "state": "stall", "t": 1797865989}],
 "page": "wall", "args": {"card": "pt-abc12345:<uid>|pt-<uid>-worker-0#0"}}
```

- `level` 是 `critical`、`warning`、`good` 或 `info`。`title` 最多 18 个汉字宽，`metric` 是最说明问题的那个数，`body` 是一两句带数字的说明。
- `since`：从什么时候起是这样，说的是几件事时取最久的那件。说不出来、或者没有起点的为 `null`。
- `runs`：它说的是哪几次运行，最久的在前，最多 3 个，不是说任务的为空列表。`state` 是 `idle`、`stall`（没在算）、`running`（太热）、
  `queued`（在排队）或 `taken`（被收回），`t` 是这个状态从什么时候开始的。
- `id` 在同一件事持续期间不变。`page` 和 `args` 说去哪一页看，写法和页面地址里的一样，例如 `#wall?card=…`。
  `args` 里可能有 `cluster`（抢卡页）、`card`（矩阵里的 `key`）、`show`（显卡页先看哪一项，`temp`）、`project`、
  `state`（任务页，`queued` 或 `taken`）、`left`（和 `taken` 一起用，只看没有再排队的）、`only` 和 `pick`（和 `left` 一起用，只看 `pick` 里的任务名，名字之间用 `~` 隔开，最多 12 个）、`from` 和 `to`（时间线的窗口）、`job`（一次运行的 `key`，打开它的详情）。

| `kind` | 级别 | 条件 | `page` |
|---|---|---|---|
| `stale` | 活跃任务是 `critical`，其他 `warning` | 某个启用的数据源连续失败 3 轮 | `settings` |
| `afs` | 95% 或 3 天内写满时 `critical`，其他 `warning` | AFS 用了 85% 以上，或按最近的增速 14 天内写满。标题里有大约哪天写满，最早是另一天时也写上 | `storage` |
| `left` | 我没有别的活跃任务时 `critical`，其他 `warning` | 我的任务被收回以后没有人再排它：最后一次是在 15 分钟到 6 小时前被收回的，那次跑满过 5 分钟，前后连着跑了一个小时以上。历史还在回填时不说 | `jobs` |
| `wave` | 收走我 5 张卡以上时 `critical`，其他 `warning` | 一次回收潮正在进行，或结束不到 20 分钟，和 `mood` 的 `reclaiming` 是同一段时间。标题在这段时间里都是“正在回收”。改交到哪里要看任务跑多久、能不能续跑，这里不说，抢卡页会写 | `spot` |
| `quick_fail` | `warning` | 我的一个项目近 1 小时开跑的任务里，至少 3 个在 5 分钟内失败，别人的回收潮解释不了，而且照同一集群上别的任务最近 3 天的情况，碰巧有这么多的可能不到 0.1% | `timeline` |
| `idle_cards` | `warning` | 我有卡没在算：`/api/gpu/matrix` 里 `state` 是 `idle` 或 `stall` 的。两种合成一条，`card` 是最久的那张 | `wall` |
| `standard_idle` | `warning` | 我有活跃任务，标准卡却没用满，也没有标准请求在排队。刚结束 10 分钟内不提 | `jobs` |
| `hard` | `warning` | 我在难抢的集群有闲时请求在排队，而另一个集群等得更短。现在交到那边，24 小时里能跑得更少时，`body` 里会写明 | `spot` |
| `overdue` | `warning` | 我要整卡的闲时请求等了 30 分钟以上，也超过了 `/api/forecast` 里它自己的 `usual.p80`，依据的请求至少要有 10 个。`body` 里的“一半”和“八成”就是 `usual` 的 `p50` 和 `p80`。页面标出来的也是这些请求，所以两边数目一样 | `jobs` |
| `low_project` | `warning` | 一个项目有 4 张以上的卡采到样，在算的那些利用率低于 30% | `wall` |
| `hot` | `warning` | 我的卡最近半小时里有过 85 °C 以上的读数。最近一次读数已经低于 85 °C 时，标题改说“近半小时到过”，`body` 里写明现在多少度 | `wall` |
| `easy` | `good` | 一个计算集群现在好抢，不比别的集群慢，而我没有请求在排队，或者有请求在别处排队。在别处的只数换过来不吃亏的；现在交到这里，24 小时里能跑得比 `submit` 那个集群少时，`body` 里会写明 | `spot` |
| `wave_over` | `good` | 上一次回收潮结束了 20 到 60 分钟，之后开跑的卡至少有 3 张还在跑。只在它收走过我的卡、或我有闲时请求在排队时提 | `spot` |
| `usage_delta` | `info` | 我近 24 小时的卡时比再往前 24 小时多或少 15% 以上，并且其中多的一天至少有 24 卡时 | `usage` |

- 开跑不到 15 分钟的任务还在加载，不按利用率评价。
- 活跃任务超过 10 分钟没取到时，只剩 `stale` 和 `afs` 两种，因为别的都要靠任务列表。

### alerts

当前仍成立的告警，每轮重新计算：

| `kind` | 级别 | 条件 |
|---|---|---|
| `source_error` | `warn`，连续失败达到 `source_error_cycles` 轮后为 `error` | 某个启用的数据源最近一次失败，标题例如“取不到活跃任务”；带 `source` 字段 |
| `collect_error` | `error` | 上一轮采集中途出错，页面上是之前取到的数。快照的 `stopped` 同时为 `true` |
| `store_error` | `error` | 上一轮有东西没写进数据库，例如磁盘满了。现在的卡和排队的请求照常更新，历史会缺一段 |
| `config_error` | `error` | 设置没写进 `config.json`。现在按新的设置运行，重启面板后会变回原来的 |
| `queue_long` | `warn` | 我的请求等了 `queue_long_minutes` 以上；带 `job` 字段 |
| `afs_high` | `warn` | AFS 用量达到 `afs_warn_pct` |
| `reserved_idle` | `warn` | 我的标准卡没用满已超过 `reserved_idle_minutes`。只数计算集群上的标准任务 |
| `gpu_idle` | `warn` | 我的某个节点上有卡没在算，空着或者占着显存，每个节点一条；带 `job` 字段。和页面用同一个判断：`/api/gpu/matrix` 的 `state` 是 `idle` 或 `stall` |

每条告警有 `kind`、`level`、`title`、`body`。`gpu_idle` 不计入 `/api/summary` 的 `alerts`（单独计在 `gpu_idle`），所以不会让菜单栏和托盘进入告警状态。

## 事件类型

事件写入本地数据库（保留 `retention_days` 天）。只针对“我的”任务和我的资源；同一任务同一次运行的同一类事件只记一次。
首轮采集只建立基线，不对已有状态补发事件。超过 `max(1 小时, 10 × poll_seconds)` 没有成功取到活跃任务时（例如电脑休眠，或 `sco` 长时间连不上），
恢复后的第一轮也会重新建立基线，间隔期间的状态变化不逐条补发。只有新任务列表（`jobs_recent`）失败时不影响事件检测。

| `kind` | 级别 | 何时产生 | 是否发通知 |
|---|---|---|---|
| `job_running` | info | 我的任务开跑了 | `notify.job_running` |
| `job_finished` | info | 我的任务跑完了 | `notify.job_finished` |
| `job_stopped` | info | 我的任务停掉了，或者被删除 | `notify.job_finished` |
| `job_failed` | error | 我的任务失败。闲时任务开跑后失败的，标题是“闲时任务被收回” | `notify.job_failed`，被收回的看 `notify.job_reclaimed` |
| `queue_long` | warn | 我的请求等到了 `queue_long_minutes` | 是 |
| `reserved_idle` | warn | 标准卡没用满超过阈值（每个空闲期一次） | 是 |
| `afs_high` | warn | AFS 用量越过阈值（回落 5 个百分点后复位） | 是 |
| `source_error` | error | 某数据源连续失败 `source_error_cycles` 轮，标题例如“取不到活跃任务” | 是 |
| `source_recovered` | info | 上述数据源恢复，标题例如“又取到活跃任务了” | 是 |
| `afs_detected` | info | 自动识别出 AFS 卷 | 否 |
| `gpu_idle` | warn | 我的节点上有卡没在算，空着或者占着显存；同一个节点同一段时间只记一次。只在 `notify.gpu_idle` 打开时才写入事件并通知 | `notify.gpu_idle` |

所有通知都受 `notify.enabled` 总开关控制（测试通知除外）。

`job_*` 这几类事件马上写下来，通知什么时候发、是不是单独一条，由 `notify.digest` 决定。其他几类马上发，和它无关。

- 不管选哪一种，同一次回收潮收走的任务都合成一条，例如“集群 B 收回我的 15 张”。它在我的任务有 2 分钟没再被收回时发，最晚在第一个被收回后 7 分钟发；
  那时回收潮可能还没完，标题就写“已经收回我的 10 张”。一个小时还没完时再说一次。
- 回收潮结束 10 分钟后，如果有任务没有再排队，再发一条说是哪几个，例如“3 个被收回的任务没有再排队”。
  收走的比第一条说的多时，里面也写一共收回我的几张。都再排队了，而收走的比说过的多 3 张以上、或者多四分之一以上时，单独发一条说总数。
- 单独一个被收回的，要等 5 分钟左右（最多 10 分钟）才发，因为那时才知道它是不是一次回收潮的开头。
- `each`：每件事一条。`10min`：从第一件起十分钟里的合成一条，例如“10 分钟里 12 件事”，只有一件时照常说那一件。
  `waves`：除了回收潮，只发自己失败的任务，每个一条。
- 面板退出时，压着没发的马上说完。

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

### 日志的错误类型

`/api/logs/open` 和 `/api/logs/read` 被拒绝时的 `kind`：

| `kind` | 状态码 | 含义 |
|---|---|---|
| `disabled` | 409 | 设置里关掉了日志查看（`logs.enabled`） |
| `not_found` | 404 | 打开时：这不是我的一个正在运行的任务，它结束时日志也没有开着 |
| `closed` | 404 | 读取时：会话不存在，或者超过 30 秒没人读、已经关掉。重新打开就行 |
| 其他 | 502 | 打开时 `sco` 起不来，类型与上表相同 |

读到一半 `sco` 失败时不返回错误码，而是 `state` 变成 `error`，说明在 `error` 里。

### 显卡采样的错误类型

显卡采样失败时，节点的 `error_kind` 和每轮的 `errors` 用下面这些类型。它们只记在这个节点（或任务）上，不影响 `sources` 里的数据源。

| `kind` | 含义 |
|---|---|
| `timeout` | 单个节点的 exec 超过 `gpu.timeout_seconds` 没有完成 |
| `auth` | `sco` 报认证错误（401/403、AccessKey 或签名错误） |
| `login` | `sco` 没能进入容器（没有看到开始标记就退出了） |
| `no_nvidia_smi` | 容器里没有 nvidia-smi（多见于 CPU 任务） |
| `smi_error` | nvidia-smi 运行了，但没有输出任何显卡行（例如驱动不可用） |
| `parse` | 输出不完整或无法解析 |
| `not_found` | 任务或 worker 已不存在（之后会重新取 worker 列表） |
| `workers` | 取这个任务的 worker 列表失败（只出现在 `round.errors` 里） |
| `rate_limited`、`not_installed`、`server` | 与上表相同 |

### AOSS 的错误类型

出现在快照 `aoss.buckets[].error.kind` 和自检结果里。每种都有对应的中文说明（`hint`）。

| `kind` | 含义 |
|---|---|
| `no_credentials` | 没有凭据文件、文件读不了，或者里面没有这个 profile 的 `aws_access_key_id`、`aws_secret_access_key`。这时不发请求 |
| `bad_credentials` | 凭据文件不是 AWS 凭据文件的格式、不是 UTF-8 或 UTF-16 文本、超过 1 MB，或者 AccessKey 里有空格、换行、非 ASCII 字符 |
| `denied` | 403 AccessDenied 等：常见原因是学院禁止公网读，也可能是 AccessKey 没有这个桶的读权限 |
| `invalid_key` | InvalidAccessKeyId：AccessKey ID 不存在或已停用 |
| `signature` | SignatureDoesNotMatch：Secret 不对，或者本机时间不准 |
| `clock_skew` | RequestTimeTooSkewed：本机时间和服务器相差太多 |
| `region` | AuthorizationHeaderMalformed：签名里的区域和服务器要求的不一致 |
| `no_bucket` | 404 NoSuchBucket：桶不存在 |
| `redirect` | 3xx：服务器要求改用别的地址（面板不跟随重定向，因为请求是按原来的主机签名的） |
| `unreachable` | 连不上地址（域名解析失败、连接被拒绝、连接中断），例如在自己的电脑上填了内网地址。说明里写的是实际连接的主机，虚拟主机方式下是 `<桶>.<地址>`；这个域名解析失败时还建议打开“用路径方式访问” |
| `timeout` | 一个请求超过 30 秒 |
| `tls` | TLS 证书校验失败：证书可能不覆盖 `<桶>.<地址>` 这样的域名（说明里建议打开“用路径方式访问”再试；桶名里有点时本来就用路径方式），网络里的代理拦截了 HTTPS，或者本机 Python 没有可用的根证书 |
| `rate_limited` | 503 SlowDown、429 |
| `server` | 其他 HTTP 错误或内部错误 |
| `parse` | 返回的内容不是 ListObjectsV2 的结果 |
| `cut_off` | 服务器说后面还有对象，但续列的令牌和最后一个键都接不上。这一遍作废，按间隔从头再列 |
