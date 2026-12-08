# 架构说明

本文说明代码是怎么组织的、数据怎么流动、增量同步怎么做，以及安全上的考虑。接口格式见 [api.md](api.md)。

## 总体结构

```
 sco（官方命令行，凭据由它自己读取）
   ^  只读白名单
   |
 sco.py ── 调用、错误分类、分页、表格解析
   ^
   |  原始记录 ──> model.normalize_job（白名单取字段，丢弃脚本/环境变量/挂载）
   |
 collector.py ── 后台线程，每 poll_seconds 一轮 ──> store.py（SQLite）
   |                                              |
   |  metrics.py（纯函数：汇总、集群、成员、排队统计）  |
   v                                              v
 快照（内存缓存）                     历史样本、事件、AFS 样本
   |
 server.py ── 127.0.0.1，Host 校验，令牌
   |
   +── web/（浏览器或 macOS 应用里的 WKWebView）
   +── macOS 外壳：菜单栏摘要（/api/summary）、原生通知（/api/events）
   +── 终端：python3 -m scpanel top / snapshot（直接读快照，不经过 HTTP）
```

后端是一个纯标准库的 Python 包，运行环境 Python 3.9 及以上。前端是 `scpanel/web/` 下的静态文件，没有构建步骤，也没有第三方库。
macOS 应用是 `macos/main.swift` 编译出来的外壳，用系统里的 `python3` 启动同一个后端。

## 模块

| 文件 | 职责 |
|---|---|
| `scpanel/__main__.py` | 命令行入口：`serve`、`doctor`、`top`、`snapshot`、`version`；终端文字渲染 |
| `scpanel/paths.py` | 数据目录、配置、数据库、日志文件的位置 |
| `scpanel/config.py` | 默认配置、逐项校验、原子写入（0600）、线程安全的 `ConfigStore`（保存前读回运行中的手动修改） |
| `scpanel/sco.py` | 只读白名单、子进程执行、错误分类、分页与去重、JSON 和表格输出解析 |
| `scpanel/model.py` | 任务规范化（字段白名单）、阶段判定、AFS 卷识别 |
| `scpanel/metrics.py` | 纯函数：全空间/我的汇总、集群行、成员行、排队统计、GPU 时、历史样本与降采样、AFS 增速 |
| `scpanel/store.py` | SQLite（WAL）：任务、历史样本、事件、AFS 样本、键值状态 |
| `scpanel/collector.py` | 后台采集线程、增量同步、回填、事件与告警、快照拼装、环境自检 |
| `scpanel/notify.py` | 系统通知（macOS `osascript`，Linux `notify-send`） |
| `scpanel/server.py` | HTTP 服务、访问控制、接口、导出 |
| `scpanel/demo.py` | 演示模式：模拟工作空间，输出与真实 sco 同格式的文本 |
| `scpanel/web/` | `index.html`、`app.js`（页面逻辑）、`charts.js`（手写 SVG 图表）、`style.css`、`favicon.svg`（内嵌 128 px 的学院标识） |
| `macos/` | `main.swift`（外壳）、`make_icon.swift`（用学院标识画应用图标和菜单栏图标）、`assets/slai-emblem.png`（学院标识）、`build.sh`、`install.sh` |
| `tests/` | `unittest` 测试和脱敏的真实输出样本 `tests/fixtures/` |

## 一轮采集

`Collector.run_cycle` 每 `poll_seconds` 秒跑一次，`wake()`（立即刷新、改配置）可以提前触发。没有设置工作空间时只拼一份
`setup_required: true` 的空快照。每轮：

1. **并发取数据源**（线程池 4 个线程，`sco` 进程同时最多 3 个）：
   - `jobs_active`：用状态过滤器分页取全部活跃任务（`RUNNING`、`STARTING`、`QUEUEING`、`WAITING`、`INIT`、`CREATING`、`RESTARTING`、`RECOVERING`、`SUSPENDING`）。
   - `jobs_recent`：用 `--created-after` 取上一轮以来新建的任务（见下文水位）。
   - `cci`：到了 `cci_poll_seconds` 才取。
   - `afs`：有卷 ID 且到了 `afs_poll_seconds` 才取。

   整轮等待上限是 `max(90, 3 × poll_seconds)` 秒。超时的数据源记为失败，它的调用继续在后台跑，跑完之前下一轮不会重复提交。
   一个数据源失败只影响它自己，快照照常生成，沿用上次的值并标记过期。
2. **写库**：规范化后的任务按“任务名 + `uid`”（一次运行）写入 `jobs` 表。
3. **补终态**：库里标为活跃、但这一轮活跃列表和新任务列表里都已不活跃的任务，逐个 `describe` 拿最终状态（见下文）。
4. **识别 AFS 卷**（需要时）。
5. **回填**（需要时，后台线程）。
6. **生成快照**：从内存里的活跃任务和库里时间窗口内的任务算出各项数字；活跃任务这一源成功时写一条历史样本并检测事件。
7. 每小时清理一次超过 `retention_days` 的数据。

## 增量同步

`sco acp jobs list` 列出的是整个工作空间所有人的任务，每条记录很大（启动脚本常有几 KB），所以不能每轮全量拉。做法是：

- **活跃任务每轮全量**：活跃任务数量有限，用状态过滤器一次取全（实测约 2 秒）。这是“现在有多少在跑、在排”的唯一来源。
- **新任务按水位增量**：键值表里存 `ws:watermark`，即见过的最大创建时间。每轮取 `--created-after = 水位 − 300 秒`，
  留 5 分钟重叠防止边界漏掉；还没有水位时取最近 10 分钟。
- **首次回填**：第一次启动（或换了工作空间）时，后台线程分页取最近 `max(24, history_hours) + 24` 小时创建的全部任务，最多 100 页。
  多取的一天是为了算上更早提交、但在统计窗口里运行或结束的任务（例如 24 小时 GPU 时）。每页规范化后立即写库、
  更新进度（`sources.jobs_recent.backfill`），不在内存里攒。完成后记下 `ws:backfill_done` 和覆盖起点 `ws:coverage_from`
  （回填覆盖到的最早创建时间；到了页数上限时取实际拿到的最早任务），快照里以 `sources.jobs_recent.coverage_from` 给出，
  前端据此提示哪些时间窗口的数字可能偏小。失败则把 sco 的错误说明写进 `backfill.error`，5 分钟后重试；
  换工作空间或退出时中止。`snapshot` 命令会同步完成回填再打印。
- **长时间中断后**：如果新任务列表距上次同步成功（`ws:synced_at`）超过 `max(1 小时, 10 × poll_seconds)`
  （面板关着、电脑休眠，或者这个列表一直失败），不从旧水位一口气追，而是清掉回填标记，在后台重新回填，
  并把水位移到现在减 5 分钟写回数据库，之后的增量从这里接着取。每段间隔只处理一次：列表继续失败时，
  后面几轮沿用新的水位和回填状态，不会反复重置回填，恢复后也不会退回旧水位。
  间隔比回填范围还长时，覆盖起点也一并清掉，等新的回填完成后再记。事件基线另外判断，见下文“事件与告警”。
- **离开活跃列表的任务**：任务结束后不再出现在活跃列表里。对这些任务调用 `describe` 拿终态，每轮最多 40 个，我的任务优先，
  其余留到下一轮（`collector.vanished_pending`）。`describe` 返回 404 时记为 `DELETED`，没有结束时间的用最后一次在列表里见到它的时间，
  这样休眠或关闭期间被删除的任务不会把整段间隔算成运行时间。`describe` 按名字查到的如果是另一次运行（`uid` 不同），
  库里那次运行同样记为 `DELETED`，新的一次单独写库。`describe` 显示仍然活跃的（状态不在过滤器里）当作活跃任务计入本轮。
- **分页**：页码从 1 开始，一页不足 `page_size` 条即最后一页，最多 20 页，按任务名去重。默认每页 200 条（约 2–2.5 MB）。
  遇到 `received message larger than max`（单页超过 4 MB）时把每页条数减半重试，并换算页码保持偏移不变，最少 25 条。
- **写库规则**：同一次运行只在新记录的 `update_time` 不早于库里的时才覆盖，避免旧数据覆盖新数据。
  任务名在任务删除后可以重新使用，所以按名字加 `uid` 区分运行，“近期结束”里可能出现两条同名记录。
- **换工作空间**：清空 `jobs`、`history`、`afs_samples` 和 `ws:*` 状态（包括水位和覆盖起点），事件保留。

快照里的“近期结束”来自库里最近 `max(24, history_hours)` 小时内创建、开跑或结束的非活跃任务。

## AFS 卷识别

`afs_volume_id` 为空、并且设置了账号名时，采集器在**规范化之前**看一眼我自己任务原始记录的 `mount[]`，
找 `type == "PV_AFS"` 且 `subdir` 等于 AFS 目录的那一项的 `id`。识别到后写回配置、记一条 `afs_detected` 事件并立即取一次配额。
这是唯一会读 `mount` 的地方，读完即丢。活跃任务和新任务里都没有我的任务时，最多每小时用 `--user-name` 取一次我最近的 20 个任务再找。
换了卷 ID 或 AFS 目录时，旧的用量样本会被清掉，避免把两个目录的用量拟合成一条增速。

## 统计口径

`metrics.py` 里都是纯函数，显式接收 `now`，方便测试：

- **运行/排队**：只数活跃阶段的任务；卡数是每副本卡数 × 副本数在所有角色上求和，MIG 份数单独记。
- **GPU 时**：任务运行区间 `[开跑, 结束或暂停或现在]` 与 `[现在 − 24 小时, 现在]` 的交集时长 × 卡数。
- **排队时长**：开跑时间 − 创建时间。集群行用近 6 小时开跑的任务；排队分析页用所选窗口内开跑的任务。百分位线性插值。
- **1 卡闲时预计**：近 6 小时在该集群开跑的 1 卡闲时任务排队时长的中位数，样本少于 3 个不估计。
- **AFS 增速**：最近 7 天配额样本的最小二乘斜率，跨度不足 6 小时不估计；只有增速为正时才算“几天写满”。
- **历史样本**：每轮一条，记录全空间、我的、各集群的运行/排队任务数和卡数（集群还按资源类型拆分），以及 AFS 用量。
  接口返回时按时间分桶平均，最多 600 个点。

## 事件与告警

事件只针对“我的”任务和我的资源，写入 `events` 表，同一次运行的同一类事件靠唯一键 `dedupe` 只记一次。

- **基线**：启动（或换工作空间、换账号，或者长时间中断之后）第一轮成功的采集只记下我每个任务当前的阶段，不发任何事件。
  长时间中断指超过 `max(1 小时, 10 × poll_seconds)` 没有成功取到活跃任务，例如电脑休眠或 `sco` 一直连不上。
  只有新任务列表失败时不算中断，状态转换照常通知。
- **状态转换**：之后每轮比较我每个任务的阶段。基线之后才出现、创建时间不早于基线前 60 秒的任务，视为从“排队”开始，
  所以提交后很快开跑或结束的任务也会有通知；更早的任务第一次出现时只记阶段。阶段记忆 2 天没更新就丢掉。
- **排队过久、标准卡空着、AFS 快满、数据源出错** 的条件见 [api.md](api.md#事件类型)。AFS 的触发状态存在数据库里，重启后不会重复提醒。
- **告警**（快照里的 `alerts`）是每轮重新计算的“当前仍成立”的情况，和一次性的事件分开。
- **通知**：后端在 `notify.enabled` 和对应开关允许时调用 `notify.py`；`SCPANEL_NATIVE_NOTIFY=1` 时后端不发，由 macOS 外壳发。

## 存储

`store.py` 用一个 SQLite 连接加一把锁，WAL 模式。表结构：

| 表 | 内容 |
|---|---|
| `jobs` | 一次运行一行，主键 `key` 是“任务名:uid”（没有 `uid` 时是“任务名:创建时间”）；`name`、`user`、`cluster`、`quota`、`phase`、`created`、`started`、`ended`、`updated`、`seen`、`active` 便于查询，`data` 是规范化任务的 JSON |
| `history` | `t` 和历史样本 JSON |
| `events` | 自增 `id`、`t`、`level`、`kind`、`title`、`body`、`job`、唯一的 `dedupe` |
| `afs_samples` | `t`、`used_bytes`、`quota_bytes` |
| `kv` | `workspace`、`ws:watermark`、`ws:synced_at`、`ws:backfill_done`、`ws:coverage_from`、`ws:afs_high_fired`、`ws:afs_target` |

库里只有规范化后的任务，没有原始记录。清理时删除结束（或创建）早于保留期的非活跃任务，以及更早的历史、事件和 AFS 样本。

表结构版本记在 `PRAGMA user_version` 里，目前是 2。打开按任务名存储的旧库（版本 1）时，会删掉 `jobs` 表和同步水位、回填标记，
让采集器重新回填；历史样本、事件和 AFS 样本保留。

## 安全模型

目标是：只读、不碰凭据、不让别人的私密字段落地、只在本机可访问。

**只读**

- 所有 `sco` 调用都经过 `sco.check_command`：参数必须以 `acp jobs list`、`acp jobs describe`、`acp jobs get-workers`、
  `cci apps list`、`afs dir-quota list` 或 `version` 开头，否则在启动进程前抛 `ScoError(kind="forbidden_command")`。
  `--debug`（会打印签名请求头）在任何位置都被拒绝，包括藏在 `--profile=--debug` 这样的值里。追加 `--profile` 后会再检查一次。
- `sco.Sco` 的子类（演示模式）只能覆盖最底层的 `_exec`，白名单检查在它之前。
- 子进程用参数列表启动，不经过 shell；标准输入接空设备；在新的进程组里运行，超时（默认 60 秒）时整组结束。
  面板退出或重启时，`Sco.kill_all` 结束所有还在运行的 `sco` 进程，之后不再启动新的调用。
- 表格输出里的时间是 `sco` 所在机器的本地时间加时区偏移，解析时按偏移换算成 UTC；子进程环境里也设了 `TZ=UTC`。
- 配置里会拼进命令行的值都有字符白名单：工作空间、账号名、AFS 目录只允许 `[A-Za-z0-9._/-]`，卷 ID 只允许 UUID 字符，
  profile 不能以 `-` 开头；任务名必须匹配 `^[a-z0-9][a-z0-9-]{0,62}$`。

**凭据**

- 程序不打开 `~/.sco`、`~/.config/sco`，不调用 `sco init`、`sco config`。凭据只由 `sco` 自己读取。

**别人的私密字段**

- `model.normalize_job` 按白名单复制字段，`startup_script`、`env`、`mount` 等其余字段当场丢弃，不进数据库、快照、日志、导出。
  唯一的例外是上文的 AFS 卷识别，只读我自己任务的 `mount` 里的卷 ID。
- 日志不记录 `sco` 的原始输出，出错时只记录错误类型。`get-workers` 返回的 IP 只在打开任务详情时现取，不保存。
- 测试检查了规范化结果、快照、数据库和任务详情接口里都找不到 `startup_script`、`env` 等字段和脚本内容。

**只在本机**

- 服务只绑定 `127.0.0.1`，并校验 `Host` 头只能是 `127.0.0.1:<端口>` 或 `localhost:<端口>`，防 DNS 重绑定。
- 每次启动生成两个随机值：API 令牌和 cookie 密钥，进程退出前一直有效。打开 `?t=<令牌>` 时设置名为 `scpanel_t_<端口>` 的
  HttpOnly、SameSite=Strict cookie，值是 cookie 密钥而不是令牌，所以 cookie 泄露也不能拿来发 POST。名字带端口号是因为浏览器不按端口区分 cookie；
  `Cookie` 头手工逐项解析，别的本地网页应用留下的格式不规范的 cookie 不会让它失效。
- 只有带有效 `?t=` 或请求头的页面请求，返回的页面里才填入令牌。前端把令牌存进 `localStorage`（按来源隔离，含端口），
  并从地址栏去掉；后端重启后旧令牌失效，页面提示“会话已过期”。
- GET（页面、静态文件、读取接口）接受 cookie 或 `X-SCPanel-Token` 请求头；POST 必须带请求头，并检查 `Origin`。比较用 `hmac.compare_digest`。
- 通过接口修改 `sco_path` 时，新路径必须是绝对路径、文件名为 `sco`、属于当前用户或 root、同组和其他用户不可写，所在目录也不能所有人可写；
  否则只能手动编辑 `config.json`。这样即使令牌泄露，也不能让面板以用户身份运行任意程序。
- 响应带 CSP（不允许内联脚本，只允许同源连接）、`nosniff`、`X-Frame-Options: DENY`、`no-referrer`、`no-store`。
- 前端所有来自数据的文字都用 `textContent` 写入，不拼 HTML；页面不加载外部资源。CSV 导出防公式注入。
- 数据目录每次启动都设为 0700（已有的目录也会收紧，演示模式的 `demo/` 子目录同样），配置、数据库、日志文件 0600，
  日志轮转后新建的文件也是 0600。

## 演示模式

`demo.FakeSco` 继承 `Sco`，只替换 `_exec`，按命令返回与真实 `sco` 同格式的文本：JSON 任务列表、`No jobs found`、
带边框和硬折行的表格、空白对齐的 AFS 表、出错时 stderr 上的 JSON 错误行和退出码 70、超过 4 MB 时的 `larger than max` 错误。
因此解析、分页减半、错误分类等真实代码路径都会被执行。

演示世界（`DemoWorld`）是固定种子和当前时间的纯函数：以 5 分钟为一格，按泊松过程生成任务，排队时长随一天中的时间和多日漂移起伏，
任务排队、开跑、结束、失败、被回收或被取消；另有标准资源任务块、十几个 CCI 应用和缓慢增长的 AFS 用量。重启后状态连续。
空的演示数据库会预先填入 24 小时的历史样本和 7 天的 AFS 样本，让趋势图一开始就有内容。

## macOS 外壳

`macos/main.swift` 是一个单文件 AppKit 程序，用 `swiftc` 直接编译：

- **后端进程**：按 `SCPANEL_PYTHON`、`/usr/bin/python3`、`/opt/homebrew/bin/python3`、`/usr/local/bin/python3` 的顺序找 python3
  （没有安装开发者工具时 `/usr/bin/python3` 只是安装引导，放到最后）。以 `python3 -m scpanel serve --announce --no-browser --port 0`
  启动包内 `Contents/Resources/backend` 里的后端，环境变量带 `SCPANEL_NATIVE_NOTIFY=1` 和 `PYTHONDONTWRITEBYTECODE=1`（不往签名过的包里写字节码），
  `PATH` 补上 Homebrew 的目录（从访达打开的应用 `PATH` 很短），工作目录设为后端目录。读标准输出第一行 JSON 拿端口和令牌，20 秒内没有就报错。
- **退出**：应用退出时先发 SIGTERM，后端会结束正在运行的 `sco` 调用后立即退出；4 秒后还在，就对后端和它启动的 `sco` 进程
  （各自在单独的进程组里）发 SIGKILL。以 `--announce` 启动的后端也会每 3 秒检查父进程，父进程没了就自己退出。
  后端意外退出时菜单栏显示错误，菜单里可“重启后端”，并发一条通知。
- **窗口**：WKWebView 打开带令牌的链接，使用不落盘的网站数据存储，所以页面的偏好存在后端的 `config.json`（`ui`）里；
  窗口位置和大小会记住；最小内容宽度 880 点，和页面 `body` 的 `min-width` 一致；关窗不退出。
  导出文件通过保存面板存到用户选择的位置。只允许运行一份，再次打开会把已有的那份调到前台。
  演示模式（`SCPANEL_DEMO=1`）例外：它与正式副本并存，窗口标题、菜单栏提示和通知都标有“演示数据”，通知的标识也分开。
- **菜单栏**：每 10 秒取 `/api/summary`，标题显示运行/排队任务数，有告警时加警告符号；摘要里 `mine` 为 `null`（没填账号名）时，
  菜单里显示“未填写账号名，只显示全空间”；第一轮采集完成前显示省略号，
  一直没采集成功、后端出错或连续 3 次取不到摘要时显示对应提示。菜单：打开面板、立即刷新、在浏览器中打开、
  开机自动启动（`SMAppService.mainApp`）、重启后端、退出。
- **通知**：启动时取最新事件 id 作基线，之后每 15 秒取新事件。级别为 warn/error、类型以 `job_` 开头或为 `source_recovered`
  的事件，在设置里的对应开关允许时转成 `UNUserNotification`；每批最多 4 条，多出的合并成一条“另有 N 条新事件”。

`build.sh` 在临时目录里编译（默认 arm64 + x86_64 通用二进制）、用 `make_icon.swift` 把 `assets/slai-emblem.png` 放到白色圆角底板上画成应用图标并生成 `.icns`，同时画出菜单栏用的黑色轮廓 `StatusIcon.png` 与 `@2x`（外壳按模板图像显示，缺失时退回系统符号）、写 `Info.plist`、
复制 `scpanel/`（不含 `__pycache__`）、ad-hoc 签名并校验，最后复制到 `dist/`。在临时目录组装是因为 iCloud 同步的文件夹
会给 `.app` 加上 codesign 不接受的扩展属性。`install.sh` 调用 `build.sh` 后只替换 `~/Applications/SLAI Panel.app`；
当前用户有副本（包括演示副本）在运行时拒绝安装。`NSApp.activate()` 只在 macOS 14 SDK 里有，`main.swift` 用
`#if compiler(>=5.9)` 加运行时判断，较早的 SDK 改用旧接口。网页检查器开关用到的 `isInspectable` 从 macOS 13.3 SDK 才有，
同样用 `#if compiler(>=5.8)` 包住，并在运行时检查 macOS 13.3。

## 测试

`python3 -m unittest discover -s tests` 覆盖：白名单与 `--debug` 拒绝、错误分类、分页减半、各种表格解析（用脱敏的真实输出样本）、
任务规范化与阶段判定、统计函数、配置校验、数据库、采集与事件（用假时钟和假 sco）、演示模式、HTTP 访问控制与各接口、通知命令、命令行。
CI（`.github/workflows/ci.yml`）在 Ubuntu 上用 Python 3.9（ubuntu-24.04，较新的镜像没有 3.9）和 3.12 跑测试和演示快照冒烟测试，
并检查前端脚本语法；在 macOS 上先用系统自带的 `/usr/bin/python3` 跑一遍测试，再构建应用、检查包结构和签名。
