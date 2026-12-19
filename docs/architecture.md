# 架构说明

本文说明代码是怎么组织的、数据怎么流动、增量同步怎么做，以及安全上的考虑。接口格式见 [api.md](api.md)。

## 总体结构

```
 sco（官方命令行，凭据由它自己读取）
   ^  只读白名单；exec 只经过 Sco.gpu_query（伪终端，常量命令）
   |
 sco.py ── 调用、错误分类、分页、表格解析
   ^
   |  原始记录 ──> model.normalize_job（白名单取字段，丢弃脚本/环境变量/挂载）
   |
 collector.py ── 后台线程，每 poll_seconds 一轮 ──> store.py（SQLite）
   |    gpu.py ── 另一个线程，每 gpu.interval_seconds 一轮 ──┤
   |    aoss.py ── 第三个线程，按 aoss.poll_seconds 扫描 AOSS 桶 ──┤   <── HTTPS ListObjectsV2（SigV4），不经过 sco
   |  metrics.py（纯函数：汇总、集群、成员、排队统计、节点构成）|
   v                                              v
 快照（内存缓存）                     历史样本、事件、AFS 样本、显卡样本、AOSS 样本
   |
 server.py ── 127.0.0.1，Host 校验，令牌，一次性启动码
   |
   +── web/（浏览器、macOS 应用里的 WKWebView，或 Windows/Linux 外壳借用的浏览器应用窗口）
   +── macOS 外壳：独立进程，菜单栏摘要（/api/summary）、原生通知（/api/events）
   +── Windows/Linux 外壳：同一进程，直接读快照做托盘摘要，采集器的通知交给托盘
   +── 终端：python3 -m scpanel top / snapshot（直接读快照，不经过 HTTP）
```

后端是一个纯标准库的 Python 包，运行环境 Python 3.9 及以上。前端是 `scpanel/web/` 下的静态文件，没有构建步骤，也没有第三方库。
macOS 应用是 `macos/main.swift` 编译出来的外壳，用系统里的 `python3` 启动同一个后端。
Windows 和 Linux 应用是 `scpanel/desktop/` 下的 Python 外壳（`python3 -m scpanel app`），后端在同一个进程的线程里运行；
发布包用 PyInstaller 打包，自带 Python 运行环境。

## 模块

| 文件 | 职责 |
|---|---|
| `scpanel/__main__.py` | 命令行入口：`serve`、`app`、`doctor`、`top`、`snapshot`、`aoss-key`、`version`；终端文字渲染；Windows 控制台的编码和 ANSI 转义处理 |
| `scpanel/runtime.py` | 命令行和桌面外壳共用的组装：日志（0600 的轮转文件）和 `build()`（配置、数据库、sco、通知器、采集器） |
| `scpanel/paths.py` | 数据目录、配置、数据库、日志文件的位置；桌面外壳的锁文件、状态文件和窗口配置目录 |
| `scpanel/config.py` | 默认配置、逐项校验、原子写入（0600）、线程安全的 `ConfigStore`（保存前读回运行中的手动修改） |
| `scpanel/sco.py` | 只读白名单、子进程执行、错误分类、分页与去重、JSON 和表格输出解析；显卡查询的专用 exec（伪终端、常量命令、标记解析） |
| `scpanel/gpu.py` | nvidia-smi 输出解析、显卡采样的轮转调度（`GpuSampler`）、低利用率判断、汇总和趋势 |
| `scpanel/aoss.py` | AOSS：SigV4 签名、凭据文件的读写、ListObjectsV2 请求与 XML 解析、按文件夹汇总、错误分类和中文说明、扫描线程（`AossScanner`） |
| `scpanel/model.py` | 任务规范化（字段白名单，含每个 worker 的卡数）、阶段判定、AFS 卷识别 |
| `scpanel/metrics.py` | 纯函数：全空间/我的汇总、集群行、成员行、排队统计、GPU 时、我的节点构成、历史样本与降采样、AFS 增速 |
| `scpanel/store.py` | SQLite（WAL）：任务、历史样本、事件、AFS 样本、显卡趋势和按节点的显卡明细、AOSS 样本、键值状态 |
| `scpanel/collector.py` | 后台采集线程、增量同步、回填、事件与告警、快照拼装、环境自检 |
| `scpanel/notify.py` | 系统通知（macOS `osascript`，Linux `notify-send`，Windows 用 PowerShell 弹出 Toast） |
| `scpanel/server.py` | HTTP 服务、访问控制、一次性启动码、接口、导出 |
| `scpanel/demo.py` | 演示模式：模拟工作空间，输出与真实 sco 同格式的文本（包括 exec 里 nvidia-smi 的输出）；模拟的 AOSS 桶，以 ListObjectsV2 的 XML 回答 |
| `scpanel/web/` | `index.html`、`app.js`（页面逻辑）、`charts.js`（手写 SVG 图表）、`style.css`、`favicon.svg`（内嵌 128 px 的学院标识） |
| `scpanel/desktop/__init__.py`、`core.py` | `app` 子命令入口；`Shell` 控制器：状态文案、菜单模型、无托盘模式、启动与退出、单实例交接、自检 |
| `scpanel/desktop/backend.py` | 进程内后端：在线程里运行 HTTP 服务和采集器，可以停止和重启 |
| `scpanel/desktop/notifier.py` | `ShellNotifier`：交给采集器的通知器，排队后每 2 秒成批交给托盘 |
| `scpanel/desktop/window.py` | 找 Edge、Chrome、Chromium、Brave，以应用模式打开面板窗口，记下本副本启动的浏览器进程；找不到时用默认浏览器 |
| `scpanel/desktop/autostart.py` | 开机自启：Windows 注册表 Run 键，Linux XDG autostart；更新后修复指向旧程序的启动项（`refresh`） |
| `scpanel/desktop/instance.py` | 单实例锁和本机控制通道（show / quit） |
| `scpanel/desktop/win32.py` | Windows：用 ctypes 实现的通知区域图标、菜单和气泡通知，安装程序检测用的互斥体，把本副本已打开的面板窗口调到前台 |
| `scpanel/desktop/linux.py` | Linux：AppIndicator 托盘（PyGObject 可选）和 `notify-send` 通知 |
| `scpanel/desktop/icons/` | 托盘图标和应用图标（`.ico`、`.png`），由 `packaging/icons/make_icons.sh` 生成后提交 |
| `macos/` | `main.swift`（外壳）、`make_icon.swift`（用学院标识画应用图标和菜单栏图标）、`assets/slai-emblem.png`（学院标识）、`build.sh`、`install.sh` |
| `packaging/entry_app.py`、`entry_cli.py` | PyInstaller 入口：桌面应用（默认命令 `app`）和命令行（与 `python -m scpanel` 相同） |
| `packaging/windows/` | `slai-panel.spec`（PyInstaller）、`slai-panel.iss`（Inno Setup 安装包）、`build.ps1`（构建 zip 和安装包） |
| `packaging/linux/` | `install.sh`（源码或预编译包安装、卸载）、`build.sh`（PyInstaller 二进制）、`pack.py`（打 tar.gz） |
| `packaging/icons/` | 从学院标识生成 Windows、Linux 图标的脚本（需要 macOS） |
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
6. **生成快照**：从内存里的活跃任务和库里时间窗口内的任务算出各项数字；活跃任务这一源成功时写一条历史样本、检测事件，
   并把我的在跑任务交给显卡采样器（见下文“显卡采样”）。快照里另有我的节点构成（`node_mix`）和采样器的状态（`gpu`）。
7. 每小时清理一次超过 `retention_days` 的数据；按节点的显卡明细只留 6 小时。

一轮采集从不执行 exec。显卡采样在自己的线程里按自己的间隔进行，一轮结束后不调用 sco，只用内存里的数据重新拼一份快照，
这时采集线程正好在跑一轮的话就跳过（那一轮结束时本来就会生成新快照）。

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
- **换工作空间**：清空 `jobs`、`history`、`afs_samples`、`gpu_history`、`gpu_nodes` 和 `ws:*` 状态（包括水位和覆盖起点），事件保留。
- **换账号**（工作空间不变）：只清空 `gpu_history`、`gpu_nodes` 和上一轮显卡采样的统计。账号名记在 `kv` 的 `user_name` 里，
  面板没运行时改了账号，下次启动也会清。

快照里的“近期结束”来自库里最近 `max(24, history_hours)` 小时内创建、开跑或结束的非活跃任务。

## 显卡采样

`gpu.GpuSampler` 读我的在跑节点上每张卡的利用率、显存、温度和功耗。平台没有监控接口（`sco acp jobs` 只有 copy、create、delete、describe、
exec、get-workers、list、start、stop、stream-logs），所以用只读的 exec 在容器里运行 nvidia-smi。

**一轮做什么**

1. 候选是我的任务（账号名相同）里阶段为 `running`、并且有显卡（或 MIG）的任务的 Running worker；纯 CPU 任务不列 worker 也不 exec，
   `get-workers` 的 RESOURCE 列写着“加速芯片:0”的 worker（多角色任务里的 CPU 角色）也跳过。worker 名用 `get-workers` 取，
   按“任务名 + uid”（一次运行）缓存：全部 Running 的列表一直用到这次运行结束或换了一次运行；还有 worker 没 Running、一个 Running 的都没有、
   或者列取失败时，下一轮再取（中间的“立即采样”不重取）；exec 报 `not_found` 时也是下一轮再取。重取到的列表里没有的 worker
   （被替换、改名或缩容）连同它上次的结果一起丢掉。只对要采的任务取，一轮里 `get-workers` 的次数不超过 `gpu.max_nodes`，
   次数用完时剩下的任务记为 `skipped`，下一轮先取。要取的任务按轮转顺序选，选到 `gpu.max_nodes` 个名额占满为止：
   取过的任务按上次 Running 的 worker 数占位（至少 1 个），没取过的按规格上的节点数占位。选好的一批一起取：一轮的第一次调用单独进行，
   报认证失败或请求过于频繁时本轮只调用这一次；其余的同时最多 2 个，给数据采集留出普通 sco 调用 3 个名额里的 1 个。
   取回来的 Running worker 比占的位少时（有 worker 还没 Running，或者列取失败），按实际结果重算剩下的名额，再取下一批。
2. 按上次尝试的时间排序，从没采过的在前，取前 `gpu.max_nodes`（默认 64）个节点；同一个任务里也是上次尝试最早的 worker 在前。
   每轮都要重取列表的任务（有 worker 不是 Running）按它的 Running worker 里最早的一次尝试排队，而不是按上次取列表的时间，
   所以这一轮没轮到的 worker 下一轮照样排在前面。
   没轮到的记为 `skipped`，它们的上次尝试时间最早，下一轮先采。
   失败的尝试也算一次尝试，所以失败的节点不会一直挤在前面。
3. 线程池同时跑 `gpu.concurrency`（默认 3，最多 6）个查询；`Sco` 另有一个 6 个名额的信号量只给 exec 用，exec 不占普通 sco 调用的 3 个名额。
   单个节点超过 `gpu.timeout_seconds`（默认 45 秒）就结束那个会话，记为超时。`get-workers` 或 exec 报认证失败、请求过于频繁或找不到 sco 时，
   换一个节点也会一样失败，所以本轮剩下的调用都不再做，记为 `skipped`，`round.aborted` 写明原因。
4. 结果合并进内存里的节点表：成功的替换数字；失败的保留上次成功的数字，只更新错误类型和时间。
5. 写库：这一轮采到的节点明细（`gpu_nodes`）、所有新鲜样本的平均值（`gpu_history`，一轮一点）、上一轮的统计（`kv` 的 `ws:gpu_round`）。

**什么时候采**

- 采样线程每 10 秒醒一次：知道了我的在跑任务（第一轮采集之后）、并且距上一轮开始已超过 `gpu.interval_seconds`（默认 300 秒，最少 120 秒），
  才开始一轮。上一轮的实际用时超过半个间隔时，还要等它结束满半个间隔，所以长轮之后不会一轮接一轮地 exec。
  实际用时按 `time.monotonic()` 计，不含电脑睡眠的时间：一轮中途睡眠、醒来时墙钟上已过了很久的，不再额外等待。
  `gpu.next_round_at` 按同一规则给出。
- 一轮开始时在 `kv` 的 `ws:gpu_round_at` 里写下开始时间、进程号和本机标识（主机名的 SHA-256 前 16 位，只用来判断是不是同一台电脑），
  结束时把这一轮的统计写进 `ws:gpu_round`。
  同一个数据目录下的另一份面板（例如桌面应用旁边的 `top`）看到别人刚采过，就从库里读那一轮的结果，等下一个间隔再说，不重复 exec。
  `ws:gpu_round_at` 比 `ws:gpu_round` 里的开始时间新，说明那一轮还没结束：这时不管间隔到没到都不开新一轮，“立即采样”也返回“正在采样”，
  `gpu.elsewhere` 为真，页面写明是另一份面板在采样。所以一轮比间隔长时也不会有两份面板同时 exec。
  一轮进行中，每次 `get-workers` 之后、每个节点开始和结束时都会刷新这个标记里的时间。面板退出时如果一轮还没写完，会撤回自己的标记；
  进程被强行结束、崩溃或断电、来不及撤回的，另一份面板（或重启后的这一份）看到写标记的进程已经不在了，就不再等它，并替它撤回标记。
  进程还在、但标记超过“单步最长时间 + 60 秒”没有刷新的（单步是一次 exec 或一次 `get-workers`，默认约 3 分钟），也不再等。
  重启后也从库里读回最近的样本，不会一启动就采一轮。
- “立即采样”（`POST /api/gpu/sample`）至少隔 60 秒；一轮正在进行时不另起一轮。
- 设置里关掉、没有工作空间或账号名、或者这台电脑没有伪终端时不采；`gpu.reason` 给出原因。换工作空间或账号时清空采样器的状态；
  换账号（包括面板没运行时改的）还会清掉库里的 `gpu_history`、`gpu_nodes` 和上一轮的统计，它们是上一个账号的节点。
  切换时正在进行的那一轮不再采剩下的节点，结果整个丢掉，不写趋势点也不写上一轮的统计，取到的 worker 列表也不留下。

**exec 怎么跑**

- `Sco.gpu_query(工作空间, 任务名, worker 名)` 是唯一能启动 `acp jobs exec` 的地方，见“安全模型”。
- exec 需要终端。macOS 和 Linux 上用 `os.forkpty()`（与标准库 `pty.fork()` 相同）在伪终端里启动 sco，子进程只设置终端大小（240 列）然后 `execve`。
  先等 6 秒让 sco 连上、容器里的 shell 起来（实测一个节点的整个 exec 约 12 秒：登录约 6 秒，读数约 3 秒，再加查进程和退出），
  再写入常量命令行 `sco.GPU_QUERY_SCRIPT`，读到结束标记后写 `exit`，最多再等 3 秒。
  容器里卡住的查询靠命令行里的 `timeout`（读数 3 秒、进程列表 5 秒）和行末的 `exit` 结束。超时的时候先写 Ctrl-C 和 `exit`，再等 1 秒，
  然后结束本地的 sco；这一步只是尽力而为：sco 没有把本地终端设成 raw 模式时，Ctrl-C 只会结束本地的 sco，到不了容器。
  容器里没有 `timeout` 时，卡住的 nvidia-smi 会不会随会话断开而结束，取决于平台。
  会话结束时关闭终端、对 sco 的进程组发 SIGKILL 并回收。`Sco.kill_all`（面板退出）也会结束所有还在跑的 exec 会话。
  Windows 上没有伪终端，`tty_supported()` 为假，暂不支持显卡采样；页面、`doctor`（找不到 sco 时也会列出这一项）和快照里的 `gpu.reason` 都会注明，节点构成照常显示。
- 常量命令以一个空格和 `unset HISTFILE` 开头：设置了 `HISTCONTROL=ignorespace` 的 shell 不记录以空格开头的行，没有 `HISTFILE` 的交互式
  bash、zsh 退出时也不写历史文件，所以采样不会往容器用户的 `~/.bash_history` 里加东西，也不会挤掉用户自己的历史。
  一个例外：zsh 开了 `INC_APPEND_HISTORY` 或 `SHARE_HISTORY`、又没开 `HIST_IGNORE_SPACE` 时，一行输入完就写进历史文件，
  比 `unset HISTFILE` 执行得还早，所以每次采样会在历史文件里记下这一行。这在输入的命令里改不了；oh-my-zsh 默认开着 `HIST_IGNORE_SPACE`，不受影响。
  接着先打印一个空行再打印开始标记：sco 登录比 6 秒慢时，命令行会在 shell 起来之前就写进去，dash、busybox sh 这类没有行编辑的 shell
  会把提示符和第一行输出印在同一行，先换一行能让标记总在行首。容器里有 nvidia-smi 时，在 3 秒内用 `timeout 3 nvidia-smi ... -lms 500`
  读约 6 次（没有 `timeout` 时循环 4 次、每次隔 1 秒），再用 `timeout 5` 查一次进程列表（没有 `timeout` 时直接查），最后打印结束标记并 `exit`，
  shell 打印完就自己退出，不依赖本地还在；没有 nvidia-smi 时打印一个专门的标记。标记在命令里写成 `"__SCPANE""L_BEGIN__"` 这样两半，
  shell 回显的命令行里不会出现完整的标记。整行约 650 字节，低于终端一行 1024 字节的限制（测试里断言小于 1000）。
- 只解析两个标记之间的内容（先去掉终端转义序列和回车）。瞬时的利用率常常是 0（数据加载、通信的间隙），所以利用率、显存繁忙度和功耗取几次读数的平均，
  显存已用、温度、功耗上限取最后一次。`[N/A]`、`[Not Supported]` 这类值记为空。GPU 的 UUID 只用来把进程对应到卡上，然后丢掉。
- 失败分类：超时（`timeout`）、认证失败（`auth`）、没能进入容器（`login`）、容器里没有 nvidia-smi（`no_nvidia_smi`）、nvidia-smi 没输出显卡行（`smi_error`）、
  输出不完整或无法解析（`parse`）、任务或 worker 已不存在（`not_found`）。失败只记在那个节点上，不进入 `sources`，不影响其他数据源。日志只记错误类型。

**可能空闲**

一张卡在一次采样里平均利用率低于 5% 记为 `low`；`low` 并且显存占用低于 10% 是空闲迹象，连续两次采样都有空闲迹象记为 `maybe_idle`。
快照的 `alerts` 里每个有这种卡的任务一条 `gpu_idle` 告警，显示在总览和“节点与显卡”页；`/api/summary` 的 `alerts` 不数它（另计在 `gpu_idle`），
所以菜单栏和托盘不会因此显示告警符号。默认不发系统通知，也不写事件（macOS 外壳会把 warn 级别的事件转成通知）；
设置里打开 `notify.gpu_idle` 后才写 `gpu_idle` 事件并通知，同一节点同一段空闲（按开始的采样时间区分）只记一次。

## AOSS 扫描

AOSS 是兼容 S3 的对象存储，`sco` 没有对应的命令，所以 `aoss.AossScanner` 自己用 HTTPS 列举设置里的桶。它和显卡采样一样在自己的线程里运行，
一次扫描再慢也不会拖住采集；采集的一轮从不发 AOSS 请求。扫描结束后调用 `Collector.rebuild_snapshot`，快照里的 `aoss` 块来自 `AossScanner.status`。

**一次扫描**

1. 每次扫描开始时读一次凭据文件（`aoss.load_credentials`）：`aoss.credentials_file`，留空时是数据目录里的 `aoss_credentials`，
   AWS 共享凭据格式，取 `[aoss.profile]` 一节（也认 `[profile <名字>]`）的 `aws_access_key_id`、`aws_secret_access_key`。
   读不到时这次扫描的每个桶都记为 `no_credentials` 或 `bad_credentials`，一个请求也不发。
   启用 AOSS 后，扫描线程在两次扫描之间也会在文件的修改时间或大小变了时重读它，只算出这一节 AccessKey 的加盐摘要留在内存里（见下面“什么时候扫”）。
2. 各桶依次扫描（不并发，请求次数和顺序都可预期）。每个桶逐页调用 ListObjectsV2：`GET /?list-type=2&max-keys=1000&encoding-type=url`，
   有文件夹时加 `prefix`，翻页用上一页的 `NextContinuationToken`。默认用虚拟主机方式（`https://<桶>.<地址>/`）；`aoss.path_style` 为真、
   或桶名里有点（通配证书只覆盖一级）时用路径方式（`https://<地址>/<桶>`）。
3. 列到 `aoss.max_pages` 页还没列完，或者服务器说还有、却没给下一页的令牌（或给了同一个令牌）时停下，结果标为 `truncated`，数字都是下限。
4. 每个对象的大小加到桶的总量和它所在的顶层文件夹上（扫描文件夹时按它下面的子文件夹），键本身不保存。只保留最大的 50 个文件夹，其余合计。
5. 每个桶扫完就写库：`kv` 的 `aoss:state` 里这个桶的最近一次尝试（开始和结束时间、请求数、连接设置、凭据文件的修改时间和大小、错误）
   和最近一次成功的结果；成功时在 `aoss_samples` 里加一个点，并用最近 7 天没截断的点算增速。请求次数累加到 `aoss:requests`（按北京时间的月份）。
   失败的尝试不覆盖上次成功的结果。

**什么时候扫**

- 线程每 10 秒醒一次。一个桶在上次尝试开始 `aoss.poll_seconds` 秒后到期（默认 1800，最少 300）；从没扫过、或者地址、区域、路径方式、
  凭据文件路径、profile 和上次尝试时不同，马上到期。上次因为凭据或权限出错、而凭据文件的修改时间或大小之后变了（用户运行了 `aoss-key`）时，
  分两种情况。上次没读到凭据（没有凭据、凭据格式不对）时没有发出请求，马上到期。上次被服务器拒绝（AccessKey 无效、签名不对、被拒绝、桶不存在）时，
  只有这一节的 AccessKey 和被拒绝的那个不同才提前到期，而且离那次尝试开始至少 `KEY_RETRY_MIN`（300 秒，和扫描间隔的下限相同）。
  被拒绝的那个 AccessKey 只以加盐的摘要存在内存里（盐每个进程随机生成），不写库、不显示。
  那次尝试是同一个数据目录下的另一份面板做的（或者是本进程重启前做的）时，本进程不知道它的摘要，就看自己读到的凭据文件：
  扫描线程每 10 秒查一次文件的修改时间和大小，变了才重读，并记下这一节的 AccessKey 是从哪一版文件起一直没变的。
  文件还是那次尝试读到的那一版，或者本进程从不晚于那一版的某一版起读到的一直是现在这个 AccessKey，就当作那次用的就是它，只改了别的内容不会提前重扫。
  否则（面板在那次尝试之后才启动，启动前文件又被改写过）不知道那次用的是哪个 AccessKey，就当作换了，这时同样至少隔 300 秒，
  每份面板启动后，每个桶通常最多因此多扫一次，之后它就知道自己那次用的 AccessKey。两次改写相隔不到 10 秒、中间那一版换过 AccessKey 时，
  没做那次尝试的一份可能看漏，按间隔扫描，做了那次尝试的那一份仍按摘要判断。上次扫描成功、或者失败在别处（请求过于频繁、连不上、服务端错误）时，
  换了凭据也按间隔扫描。所以凭据文件是 `~/.aws/credentials` 这类经常被别的工具改写的共享文件时，不会因此更频繁地发请求，
  桌面应用和 `top` 同时开着也一样，只是刚启动的那一份可能多扫一次。
- 同一个数据目录下的另一份面板正在扫描这个桶时（见下面的 `running`），换了凭据也不提前，等它扫完再按它的结果判断。
- 上次尝试的开始时间比现在晚 5 分钟以上时，说明本机时钟之后被往回调过（例如按“本机时间不准”的提示校准了），这个时间不再用来算间隔，桶马上到期。
- 状态在数据库里，所以重启后照常按间隔。同一个数据目录下的另一份面板每次醒来都重读 `aoss:state`，看到别人刚扫过就不重复扫描；
  扫描开始时还会在这个桶的记录里写下 `running`（开始时间、进程号和主机名的摘要），另一份面板看到它在 30 分钟内就把这个桶显示为“另一份面板正在扫描”，
  并把它的开始时间当作上次尝试，不会同时扫同一个桶。这个记录在下面几种情况下不算数：写下它的进程在本机已经不在了
  （面板在一页请求的中途退出或被强行结束，`stop` 只等扫描线程 2 秒；macOS、Linux 上用 `os.kill(pid, 0)` 判断，Windows 上用 `OpenProcess`
  和 `GetExitCodeProcess`）、它是本进程写的而本进程此刻没在扫这个桶、开始时间在 5 分钟以后。别的电脑写的记录（数据目录在共享盘上）没法查进程，照旧算 30 分钟。
- “立即扫描”（`POST /api/aoss/scan`）至少隔 60 秒，扫描设置里的所有桶；正在扫描时不另起一轮。这 60 秒按单调时钟计，往回调系统时钟不会把按钮锁住。
  设置变了（`Collector.wake`）只让线程马上重新判断到期，不会强制扫描。
- 面板退出时，正在进行的扫描在下一页之前停下（`cancelled`），这次尝试不记录。

**请求和错误**

- `AossClient.list_page` 用 `urllib` 发请求，默认的 opener 校验 HTTPS 证书、使用环境变量里的代理，但不跟随重定向（请求是按原主机签名的，
  重定向当作错误报告）。每个请求 30 秒超时，回复最多读 16 MB。
- 证书用 Python 自己的默认位置（含环境变量 `SSL_CERT_FILE`、`SSL_CERT_DIR`）。在 macOS 和 Linux 上，默认位置里一个证书都没有时
  （python.org 的 Python 没运行 Install Certificates.command；Linux 预编译包是在 Debian 上打的，它的 OpenSSL 找的是 `/usr/lib/ssl`，Fedora、RHEL、Arch 上没有），
  `aoss.tls_context` 再加载系统的 CA 包：依次找 `/etc/ssl/certs/ca-certificates.crt`、`/etc/pki/tls/certs/ca-bundle.crt`、
  `/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem`、`/etc/ssl/ca-bundle.pem`、`/etc/ssl/cert.pem`，用第一个存在的。Windows 上用系统的证书库，不找这些路径。
- 错误提示里写的是实际连接的主机：虚拟主机方式下是 `<桶>.<地址>`。这个域名解析失败、或证书校验失败时，提示里建议打开“用路径方式访问桶”。
- 签名（`aoss.authorization`）按 SigV4：规范请求（方法、路径、按名字排序并按 RFC 3986 编码的查询串、小写并去掉多余空格的头、
  签名的头名、负载的 SHA-256）、待签字符串、由 `AWS4<Secret>` 依次对日期、区域、服务名和 `aws4_request` 做 HMAC 得到的签名密钥。
  签的头是 `host`、`x-amz-content-sha256`（空负载的 SHA-256）和 `x-amz-date`；URL 里的查询串和签名时用的是同一个串。
  区域取 `aoss.region`，AOSS 接受任意值。
- XML 用 `xml.etree` 解析，标签名去掉命名空间后比较；回复里有 `<!DOCTYPE` 或 `<!ENTITY` 时直接当作无法解析（S3 的回复从不带 DTD）。
  回复声明 `EncodingType` 为 url 时，键按表单编码解码（`+` 是空格）。
- 错误分类见 api.md 的“AOSS 的错误类型”。只取 S3 错误回复里的 `<Code>`（检查它只由字母、数字和点组成），从不转述 `<Message>` 等内容：
  SignatureDoesNotMatch 的回复里带着 AccessKey ID 和被签名的字符串。

**凭据不外泄**

- `aoss.Credentials` 的 `repr`、`str` 都不含 AccessKey ID 和 Secret；`AossError` 的文本只是错误类型，`hint` 是面板自己写的中文说明，
  可能含凭据文件路径和地址，但不含凭据和服务器的原话。
- 凭据文件解析失败、HTTP 库报错时（`http.client` 拒绝某个头时会把整个头的值写进异常），都用 `raise ... from None` 换成 `AossError`，
  原异常不会出现在 traceback 里。扫描线程遇到意外的异常只记“类型 at 文件:行号”，不记异常文本。
- AccessKey 里只能有可见的 ASCII 字符（不能有空格、换行），否则当作 `bad_credentials`，所以它不可能把换行带进请求头。
- `python3 -m scpanel aoss-key` 用 `getpass` 读入两个值（不回显）。`getpass` 关不掉回显时（IDE 的运行窗口、标准输入被重定向、没有控制终端）
  会退回到明文读入，并先发出 `GetPassWarning`；命令把这个警告当作错误，什么都不读、不写就退出。
- 值先写到同一目录里权限 0600 的临时文件（`tempfile.mkstemp`），`fsync` 后改名，所以文件从来不会有一刻对别人可读。
  已有的文件按文本修改（`aoss.write_credentials`）：只替换这个 profile 里的 `aws_access_key_id`、`aws_secret_access_key` 两行（连同它们的续行，
  新行沿用旧行的缩进，否则下面缩进的选项会被读成它的续行），
  缺的加在这一节末尾，没有这一节就加在文件末尾；别的行（包括注释）、换行符和编码（UTF-8、带 BOM 的 UTF-8、UTF-16）都原样保留。
  写之前再解析一遍新文本，确认除了这两个值以外每一节都和原来一样，不一样就拒绝，不改动文件。路径是符号链接时替换的是它指向的文件，链接本身保留。
  已有文件读不了、超过 1 MB 或不是 INI 格式时，在提问之前就拒绝。
- 它只打印写到了哪里，并说明面板会不会读到它：写的文件不是面板读取的凭据文件、或 profile 不是设置里的那个时，指出要改哪一项设置。
  它不创建数据库和 `config.json`，只读取已有的 `config.json` 里的凭据文件和 profile 设置。
- 页面和错误提示里给出的命令由 `aoss.key_command` 按安装方式生成：从仓库运行（包括 macOS 应用，它从应用包里的 `Resources/backend` 运行）时是
  在这个目录里运行 `python3 -m scpanel aoss-key`（Windows 上是 `py`），Windows 安装版和便携版是程序目录里的 `scpanel.exe`（PowerShell 写法），
  Linux 预编译包是 `slai-panel` 程序本身；面板用的不是默认数据目录时加上 `--data-dir`。
- 通过 HTTP 接口修改 `aoss.endpoint` 时，主机必须在 `sensecoreapi-oss.cn` 下（`config.check_trusted_endpoint`），这样令牌泄露也不能把签名请求发往别处；
  修改 `aoss.credentials_file` 时必须是绝对路径。手动编辑 `config.json` 不受限制。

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
- **节点构成**：只算我的任务。一个 worker（副本）是一个节点；每个 worker 的卡数取规格里每副本的卡数（多个角色分别计），
  所以 8 卡 × 2 副本是 2 个 8 卡节点。在跑的按资源类型和集群再拆一层，排队中的只计数。没有 `node_gpus` 的旧记录按总卡数除以副本数估计。
- **显卡汇总**：我的在跑节点里，最近一次成功采样在新鲜期以内的卡的平均值。两轮开始之间的“轮距”是
  `max(gpu.interval_seconds, 一轮用时 + 半个间隔)`，一轮用时取上一轮的（正在进行的一轮已经更久时按它算）。
  用时按 `time.monotonic()` 计，不含电脑睡眠的时间，并且不超过当前设置下一轮最长可能的用时，所以一轮中途合上笔记本也不会把新鲜期拉长。
  因认证失败或请求过于频繁而提前结束的一轮，以及所有节点都失败的一轮（例如断网时每个 exec 都立刻失败），不代表一轮要多久，
  这时沿用上一轮完整的用时（`round.length_s`）。
  新鲜期 = `max(3 × 轮距, 15 分钟, min((轮数 + 1) × 轮距, 6 小时))`，轮数是轮完一圈要几轮，即 `ceil(节点数 / max_nodes)`，
  这样正常轮转的节点都算在里面。快照的 `gpu.fresh_seconds` 是当前的新鲜期，`gpu.period_seconds` 是当前的轮距。

## 事件与告警

事件只针对“我的”任务和我的资源，写入 `events` 表，同一次运行的同一类事件靠唯一键 `dedupe` 只记一次。

- **基线**：启动（或换工作空间、换账号，或者长时间中断之后）第一轮成功的采集只记下我每个任务当前的阶段，不发任何事件。
  长时间中断指超过 `max(1 小时, 10 × poll_seconds)` 没有成功取到活跃任务，例如电脑休眠或 `sco` 一直连不上。
  只有新任务列表失败时不算中断，状态转换照常通知。
- **状态转换**：之后每轮比较我每个任务的阶段。基线之后才出现、创建时间不早于基线前 60 秒的任务，视为从“排队”开始，
  所以提交后很快开跑或结束的任务也会有通知；更早的任务第一次出现时只记阶段。阶段记忆 2 天没更新就丢掉。
- **排队过久、标准卡空着、AFS 快满、数据源出错** 的条件见 [api.md](api.md#事件类型)。AFS 的触发状态存在数据库里，重启后不会重复提醒。
- **告警**（快照里的 `alerts`）是每轮重新计算的“当前仍成立”的情况，和一次性的事件分开。
- **通知**：后端在 `notify.enabled` 和对应开关允许时调用通知器的 `send(title, body)`。命令行 `serve` 用 `notify.py`
  （macOS `osascript`，Linux `notify-send`，Windows 用 PowerShell 弹出 Toast）；`SCPANEL_NATIVE_NOTIFY=1` 时后端不发，由 macOS 外壳发；
  Windows、Linux 桌面外壳把自己的通知器传给采集器，由托盘发（见下文“Windows / Linux 外壳”）。

## 存储

`store.py` 用一个 SQLite 连接加一把锁，WAL 模式。表结构：

| 表 | 内容 |
|---|---|
| `jobs` | 一次运行一行，主键 `key` 是“任务名:uid”（没有 `uid` 时是“任务名:创建时间”）；`name`、`user`、`cluster`、`quota`、`phase`、`created`、`started`、`ended`、`updated`、`seen`、`active` 便于查询，`data` 是规范化任务的 JSON |
| `history` | `t` 和历史样本 JSON |
| `events` | 自增 `id`、`t`、`level`、`kind`、`title`、`body`、`job`、唯一的 `dedupe` |
| `afs_samples` | `t`、`used_bytes`、`quota_bytes` |
| `gpu_history` | `t` 和显卡趋势点 JSON（每轮采样一点：平均利用率、平均显存占用、卡数、低利用率和可能空闲的卡数） |
| `gpu_nodes` | `t`、`node`（“任务名:uid\|worker 名”）和这个节点最近一次的显卡数据 JSON；只保留 6 小时，重启后读回最近的样本 |
| `aoss_samples` | `t`、`bucket`（设置里的那一项，例如 `demo-bucket/a/`）、`bytes`、`objects`、`truncated`；每次成功扫描一点 |
| `kv` | `workspace`、`ws:watermark`、`ws:synced_at`、`ws:backfill_done`、`ws:coverage_from`、`ws:afs_high_fired`、`ws:afs_target`、`ws:gpu_round_at`、`ws:gpu_round`、`aoss:state`、`aoss:requests` |

库里只有规范化后的任务，没有原始记录，也没有 AOSS 的对象键和任何凭据。清理时删除结束（或创建）早于保留期的非活跃任务，以及更早的历史、事件、AFS 样本、AOSS 样本和显卡趋势；
按节点的显卡明细保留 6 小时。

表结构版本记在 `PRAGMA user_version` 里，目前是 4。版本 3 新增了两张显卡表，版本 4 新增了 `aoss_samples`，打开旧版本的库时直接建表。
AOSS 和工作空间无关，换工作空间时 `aoss_samples` 和 `aoss:*` 保留。打开按任务名存储的旧库（版本 1）时，
会删掉 `jobs` 表和同步水位、回填标记，让采集器重新回填；历史样本、事件和 AFS 样本保留。

## 安全模型

目标是：只读、不碰凭据、不让别人的私密字段落地、只在本机可访问。

**只读**

- 所有 `sco` 调用都经过 `sco.check_command`：参数必须以 `acp jobs list`、`acp jobs describe`、`acp jobs get-workers`、
  `cci apps list`、`afs dir-quota list` 或 `version` 开头，否则在启动进程前抛 `ScoError(kind="forbidden_command")`。
  `--debug`（会打印签名请求头）在任何位置都被拒绝，包括藏在 `--profile=--debug` 这样的值里。追加 `--profile` 后会再检查一次。
- **唯一的 exec**：`acp jobs exec`（`sco.EXEC_COMMAND`）不在 `ALLOWED_COMMANDS` 里，`check_command` 明确拒绝它，所以 `Sco.run` 等通用入口都不能执行它。
  只有 `Sco.gpu_query` 能启动它，而且：
  - 任务名必须匹配 `^[a-z0-9][a-z0-9-]{0,62}$`，worker 名必须匹配 `^[a-z0-9](?:[a-z0-9-]{0,126}[a-z0-9])?$`（不会以 `-` 开头，不能冒充参数），
    工作空间只允许 `[A-Za-z0-9._/-]`；都用 `fullmatch` 检查整个值（Python 的 `$` 会放过结尾的换行符），不匹配时在任何进程启动之前就报错。
  - 参数由 `check_exec_command` 按固定形状检查：正好是 `acp jobs exec --workspace-name=<ws> --worker-name=<worker> <任务名>`，
    可选的最后一个 `--profile=<p>`，不能多也不能少，也不能有 `--debug`。
  - 在容器里输入的命令行是模块常量 `GPU_QUERY_SCRIPT`，只由代码里的常量拼成，不包含配置、任务数据或请求里的任何值，也没有接受参数的接口；
    它只运行两条只读的 nvidia-smi 查询，然后 `exit`。它在当前 shell 里 `unset HISTFILE`，并以空格开头，所以一般连 shell 的历史文件也不写
    （例外是 zsh 开了即时追加历史、又没开 `HIST_IGNORE_SPACE`，见上文“显卡采样”）；除了 shell 自己的变量和这种历史记录，容器里不留任何改动。
  - 只采我自己的任务（账号名相同、阶段为 `running`）里 Running 的 worker；输出只解析两个标记之间的内容。
- `sco.Sco` 的子类（演示模式、测试）只能覆盖最底层的 `_exec` 和 `_exec_tty`，白名单、参数形状和常量命令的检查都在它们之前。
- 子进程用参数列表启动，不经过 shell；标准输入接空设备；在新的进程组里运行，超时（默认 60 秒）时整组结束。
  面板退出或重启时，`Sco.kill_all` 结束所有还在运行的 `sco` 进程，之后不再启动新的调用。
  Windows 上没有进程组信号：子进程用 `CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP` 启动（没有控制台的桌面应用调用 `sco.exe`
  时不会闪出命令行窗口），结束时运行系统目录里的 `taskkill /F /T /PID`（5 秒超时）结束整个进程树，因为 `sco` 启动器还会再起一个
  区域版 `sco.exe`，只结束启动器会留下孤儿进程；`taskkill` 失败时再直接结束进程。
- 表格输出里的时间是 `sco` 所在机器的本地时间加时区偏移，解析时按偏移换算成 UTC；子进程环境里也设了 `TZ=UTC`。
  Windows 上的 Go 程序不认 `TZ`，表格时间仍是本地时间，靠解析偏移（例如 `+0800 CST`、`-0500 EST`）保证正确。
- 配置里会拼进命令行的值都有字符白名单：工作空间、账号名、AFS 目录只允许 `[A-Za-z0-9._/-]`，卷 ID 只允许 UUID 字符，
  profile 不能以 `-` 开头；任务名必须匹配 `^[a-z0-9][a-z0-9-]{0,62}$`。

**凭据**

- 程序不打开 `~/.sco`、`~/.config/sco`，不调用 `sco init`、`sco config`。sco 的凭据只由 `sco` 自己读取。
- 唯一读取的凭据是打开 AOSS 扫描后的 AOSS 凭据文件，处理方式见上文“AOSS 扫描”的“凭据不外泄”。

**直接发出的网络请求**

- 除了 `sco` 自己的请求，程序只在打开 AOSS 扫描后向 `aoss.endpoint` 发 HTTPS GET（ListObjectsV2），见上文“AOSS 扫描”。没有凭据文件时一个也不发。

**别人的私密字段**

- `model.normalize_job` 按白名单复制字段，`startup_script`、`env`、`mount` 等其余字段当场丢弃，不进数据库、快照、日志、导出。
  唯一的例外是上文的 AFS 卷识别，只读我自己任务的 `mount` 里的卷 ID。
- 日志不记录 `sco` 的原始输出，出错时只记录错误类型。`get-workers` 返回的 IP 只在打开任务详情时现取，不保存；
  显卡采样只缓存 worker 名，不保存 IP。nvidia-smi 的输出只留每张卡的数字、容器内的进程号和显存，GPU 的 UUID 不保存、不返回。
- 测试检查了规范化结果、快照、数据库和任务详情接口里都找不到 `startup_script`、`env` 等字段和脚本内容。

**只在本机**

- 服务只绑定 `127.0.0.1`，并校验 `Host` 头只能是 `127.0.0.1:<端口>` 或 `localhost:<端口>`，防 DNS 重绑定。
  Windows 的 `SO_REUSEADDR` 允许另一个程序绑定同一个正在监听的端口，所以 Windows 上不设它，改为在绑定前设置 `SO_EXCLUSIVEADDRUSE`
  独占端口（桌面外壳的控制通道也一样）。
- 每次启动生成两个随机值：API 令牌和 cookie 密钥，一直用到进程退出；唯一的例外是 Windows、Linux 桌面应用的“重启后端”换到了别的端口，这时两者都换新（见下文“进程内后端”）。打开 `?t=<令牌>` 时设置名为 `scpanel_t_<端口>` 的
  HttpOnly、SameSite=Strict cookie，值是 cookie 密钥而不是令牌，所以 cookie 泄露也不能拿来发 POST。名字带端口号是因为浏览器不按端口区分 cookie；
  `Cookie` 头手工逐项解析，别的本地网页应用留下的格式不规范的 cookie 不会让它失效。
- 只有带有效 `?t=`、有效的一次性启动码 `?c=` 或请求头的页面请求，返回的页面里才填入令牌。前端把令牌存进 `localStorage`（按来源隔离，含端口），
  并从地址栏去掉 `?t=`；后端换了令牌后，同一端口上的旧页面提示“会话已过期”。
- **一次性启动码**：程序自己启动浏览器时（`serve` 打开默认浏览器、桌面外壳打开应用窗口），链接放在浏览器的命令行上，
  而命令行在浏览器运行期间一直可见，在 Linux 上任何用户都能从 `/proc/<pid>/cmdline` 读到。所以这类链接不带令牌，
  而是带 `PanelApp.issue_launch_code()` 生成的启动码：`secrets.token_urlsafe(18)`，按单调时钟 120 秒过期，只能用一次（第一次匹配就作废，
  过期的也一样），同时最多保留 32 个，比较用 `hmac.compare_digest`，加锁保证并发下只有一个请求成功。有效的启动码等同于 `?t=`：
  页面里填入令牌并设置 cookie。用过、过期或不认识的启动码当作没带令牌。启动码只对页面入口有效，不能用来访问 `/api/*` 和 `/static/*`。
  终端里打印的链接和 `--announce` 输出的仍是令牌，因为它们只给启动它的人或程序看。
- **启动码只给本用户兑换（Linux）**：只能用一次挡住的是浏览器用过之后的复用。挡不住的是抢先：命令行在 `exec` 之后就能读到，
  浏览器却通常要过零点几秒到两秒（冷启动，或者把链接转交给已在运行的同一配置）才请求页面，其他用户可以赶在前面拿码换令牌。
  所以 Linux 上 `Handler._index` 在兑换 `?c=` 之前调用 `server.peer_uid`：在 `/proc/net/tcp` 里找本地端是客户端地址和端口、
  远端是服务器地址和端口的那一行，读出它的 uid。服务器自己接受的那个 socket 两端正好相反，不会被匹配；地址按 `/proc` 的主机字节序比较，
  不只比端口。`/proc/net/tcp6` 里的 `::ffff:127.0.0.1` 映射地址也要查，否则从 IPv6 socket 连过来就能绕过。
  uid 不是 `os.getuid()` 时把启动码当作没带，并且不作废它，浏览器随后照样能用，同时记一条警告日志。
  读不到某个表时跳过它。找不到对应的行、查询出错或者系统没有 `os.getuid` 时放行，只记调试日志，
  因为这个检查只用来缩小多用户机器上的竞争，不能因此把浏览器挡在外面。Snap、Flatpak 版浏览器和用户是同一个 uid，不受影响。
  经由以其他用户身份运行的本地代理访问 `127.0.0.1` 的浏览器会被拒绝。检查只针对启动码，`?t=`、cookie 和请求头不看连接属于谁。
  是否检查由 `PanelHTTPServer.check_peer_uid` 决定（只在 Linux 上为真），测试替换它和 `read_proc_net`，在任何系统上跑这段逻辑。
- GET（页面、静态文件、读取接口）接受 cookie 或 `X-SCPanel-Token` 请求头；POST 必须带请求头，并检查 `Origin`。比较用 `hmac.compare_digest`。
- 通过接口修改 `sco_path` 时，新路径必须是绝对路径、文件名为 `sco`、属于当前用户或 root、同组和其他用户不可写，所在目录也不能所有人可写；
  否则只能手动编辑 `config.json`。这样即使令牌泄露，也不能让面板以用户身份运行任意程序。
  Windows 上文件名不区分大小写（也接受 `sco.exe`），不读 ACL，改为按位置判断：字面路径（不跟随链接）和解析后的真实路径
  都必须落在 `%USERPROFILE%`、`%LOCALAPPDATA%`、`%ProgramFiles%`、`%ProgramFiles(x86)%` 或 `%ProgramW6432%` 下。
  前两个默认只有用户本人、SYSTEM 和管理员能写，Program Files 普通用户不能写；`C:\Users\Public`、`C:\ProgramData`、
  盘符下新建的文件夹则是所有本地账户都能放文件的地方。两种路径都要检查，是因为放在共用目录里的链接可以被其他账户改指向。
  指向盘符根目录的变量会被忽略，否则所有路径都能通过。`%TEMP%`、`%TMP%` 虽然在用户目录里，也照样拒绝（同样两种路径各查一次），
  因为以当前用户身份运行的任何程序都能往那里放文件。所以 Windows 上“令牌泄露也不能运行任意程序”以这些目录的默认权限为前提。
- 响应带 CSP（不允许内联脚本，只允许同源连接）、`nosniff`、`X-Frame-Options: DENY`、`no-referrer`、`no-store`。
- 前端所有来自数据的文字都用 `textContent` 写入，不拼 HTML；页面不加载外部资源。CSV 导出防公式注入。
- 数据目录每次启动都设为 0700（已有的目录也会收紧，演示模式的 `demo/` 子目录同样），配置、数据库、日志文件 0600，
  日志轮转后新建的文件也是 0600。这些权限位只在 macOS 和 Linux 上起作用；Windows 上数据目录在 `%LOCALAPPDATA%` 下，
  靠系统给用户目录的默认 ACL 保护。Windows 上配置和日志文件用二进制模式打开，避免 C 运行库把换行再转换一次。
- Windows 的 PowerShell 通知（`serve` 模式）把标题和正文做 XML 转义后整段 base64 编码，脚本里再解码，
  事件文字不会成为 PowerShell 字符串字面量的一部分。

## 演示模式

`demo.FakeSco` 继承 `Sco`，只替换 `_exec`，按命令返回与真实 `sco` 同格式的文本：JSON 任务列表、`No jobs found`、
带边框和硬折行的表格、空白对齐的 AFS 表、出错时 stderr 上的 JSON 错误行和退出码 70、超过 4 MB 时的 `larger than max` 错误。
因此解析、分页减半、错误分类等真实代码路径都会被执行。显卡采样也一样：`FakeSco` 覆盖 `_exec_tty`，
按真实终端的样子返回登录提示、回显的命令行、标记和 nvidia-smi 的 CSV 输出（多次读数、`[N/A]`、偶尔超时；纯 CPU 任务不会被采样），
解析和调度都走真实代码。演示世界里“我”除了 1 卡任务，每 6 小时还有几个 2 卡、4 卡、8 卡（有的是两个 worker）的任务，
显卡有忙、时忙时闲、空闲、只占显存不计算几种用法，所以节点构成、低利用率和“可能空闲”都有内容。

演示世界（`DemoWorld`）是固定种子和当前时间的纯函数：以 5 分钟为一格，按泊松过程生成任务，排队时长随一天中的时间和多日漂移起伏，
任务排队、开跑、结束、失败、被回收或被取消；另有标准资源任务块、十几个 CCI 应用和缓慢增长的 AFS 用量。重启后状态连续。
空的演示数据库会预先填入 24 小时的历史样本和 7 天的 AFS 样本，让趋势图一开始就有内容。

AOSS 也一样：`demo.FakeAossOpener` 代替 HTTPS 的 opener，检查请求里的 Authorization 头，按 `DemoAoss` 的对象表以 ListObjectsV2 的 XML
（命名空间、URL 编码的键、续页令牌）回答，所以签名、解析和翻页都走真实代码；它不读凭据文件，用一个明显是假的 AccessKey。
`demo-bucket` 一次能列完（含中文和空格的文件夹名），`demo-archive` 超过默认的页数上限（显示“至少”），`demo-locked` 总是返回 AccessDenied，
演示“禁止公网读”的提示。对象数随时间缓慢增长、到周期末清理一次；空的演示数据库会预先填入 7 天的 AOSS 样本。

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

## Windows / Linux 外壳

`python3 -m scpanel app` 是 `scpanel/desktop/` 里的 Python 外壳，Windows 的 `SLAI Panel.exe` 和 Linux 的 `slai-panel` 启动的都是它。
它不像 macOS 应用那样另起一个后端进程，而是把后端放在同一个进程里：打包后只有一个程序，也不会在外壳退出后留下孤儿后端。
在 macOS 上它也能运行（没有托盘，退回无托盘模式），只用于开发调试。

**进程内后端**（`backend.py`）

- `Backend.start()` 依次调用 `runtime.build()`（传入外壳的通知器）、创建 `PanelApp`、`make_server`，设置 `app.port`，
  在守护线程里运行 `serve_forever(poll_interval=0.5)`，最后启动采集器。状态是 `stopped`、`starting`、`ready` 或 `failed`，
  失败时 `error` 是给托盘菜单看的中文说明。
- 外壳在工作线程里启动后端，所以托盘图标马上出现；后端启动失败时托盘照常运行并显示原因，可以“重启后端”。
- “重启后端”优先绑定原来的端口。端口没变时沿用原来的令牌和 cookie 密钥，已经打开的面板窗口（包括刷新页面）继续可用。
  绑不回原来的端口、换到别的端口时，两者都换新：旧窗口的来源、cookie 和存下的令牌都属于旧端口，本来就用不了了，
  但它还会一直把令牌发往旧端口，之后占用那个端口的程序就能拿到。cookie 密钥也要换：浏览器对 `127.0.0.1` 的所有端口都发 cookie，
  占用旧端口的程序同样收得到它，换成新端口的 cookie 名就能用。
- `stop()` 可以重复调用：只在服务线程还在运行时调用 `shutdown()`，最多等 5 秒；然后停采集器、关闭服务和数据库。

**状态与菜单**（`core.py`）

- 每 10 秒读一次 `server.build_summary(collector.snapshot())`，点“立即刷新”后 2.5 秒和 8 秒、后端启动或重启后也各读一次；
  算出标题、悬停提示、图标状态和菜单，有变化才刷新托盘。文案与 macOS 菜单栏逐条对应：`…`、`⚠︎ 后端出错`、
  连续 3 次读不到摘要时 `⚠︎ 无响应`、一直没采集成功时 `⚠︎ 采集出错`、`▶3 ⏳1`，有告警时前面加 `⚠︎`。
- 悬停提示最多 127 个 UTF-16 单元（Windows `szTip` 的上限）：先从末尾整行去掉，还超长才截断并加省略号。
- 图标状态是 `normal`、`alert`（有告警）或 `error`（后端失败、无响应、一直采集失败），对应 `icons/` 里的 `tray*.ico` 和 `tray*.png`。
- 菜单模型是 `MenuItem(kind, label, action, enabled, checked, default)` 的列表：状态信息行、打开面板（默认项）、立即刷新、
  在浏览器中打开、开机自动启动（演示模式或系统不支持时灰显）、重启后端、退出。托盘只负责把它画出来，点击时调用 `Shell.invoke(action)`；
  每个动作都在自己的线程里执行，不会卡住托盘的消息循环。
- 服务线程意外退出时，后端记为失败，并发一条通知“SLAI 算力面板：后端已退出”。判断和标记都在后端的锁里做（`Backend.fail_if_dead`）：
  “重启后端”时服务线程已经停了、状态却还是 `ready` 的那一小段时间，`stop()` 和 `start()` 都持有这把锁，所以不会被误判成意外退出。

**托盘**

托盘对象都提供 `name`、`run()`、`refresh()`、`notify(title, body)` 和 `stop()`，后三个可以在任何线程调用。
平台模块不可用时 `create_tray` 返回 None，外壳退回无托盘模式。

- **Windows**（`win32.py`，纯 ctypes）：每个用到的 Win32 函数都声明了参数和返回类型（64 位下指针被截断是常见的崩溃原因）；
  结构体用定宽类型声明，所以模块在其他系统上也能 import，布局也能检查。进程设成按显示器感知 DPI（v2，不支持时依次退回旧接口），
  图标按当前 DPI 下的小图标尺寸载入。托盘挂在一个隐藏的普通顶层窗口上：纯消息窗口收不到 `TaskbarCreated` 广播，
  资源管理器重启后图标就再也回不来。`Shell_NotifyIconW` 使用 `NOTIFYICON_VERSION_4`：左键（`NIN_SELECT`、`NIN_KEYSELECT`）打开面板，
  右键（`WM_CONTEXTMENU`）弹出按菜单模型现建的菜单，点通知气泡（`NIN_BALLOONUSERCLICK`）打开面板。
  登录时任务栏可能比应用晚起来，添加图标失败就每 2 秒重试，最多 5 分钟。其他线程的刷新、通知和停止请求放进队列，
  再投递消息给窗口线程处理。通知用托盘气泡（`NIF_INFO`），带应用的大图标。从控制台运行时，Ctrl+C 和关闭控制台窗口都会让应用退出，
  注销和关机时也一样。外壳还会创建命名互斥体 `SCPanelDesktop`（演示副本是 `SCPanelDesktopDemo`），安装程序靠它发现正在运行的应用。
- **Linux**（`linux.py`）：没有 `DISPLAY` 和 `WAYLAND_DISPLAY`、没有 PyGObject、没有 GTK 3 或 AppIndicator 库
  （先试 AyatanaAppIndicator3，再试 AppIndicator3）时，都退回无托盘模式。`gi` 只在函数里导入，所以模块在任何系统上都能 import，
  测试可以换上假的 `gi`。图标旁的标签显示标题；菜单结构变了才重建，只有文字、可用状态或勾选变化时原地更新，
  所以打开着的菜单不会每 10 秒被关掉一次。刷新和停止经 `GLib.idle_add` 交给 GTK 主线程；中键单击执行默认项。
- **无托盘**（`HeadlessTray`）：主线程只是等待退出。通知在 Linux 上交给 `notify-send`（或 libnotify），其他系统用 `notify.Notifier`。
  这时靠再次启动（会打开面板）、`app --quit` 和通知来使用。

**通知**（`notifier.py`）

`ShellNotifier` 与 `notify.Notifier` 接口相同，`method()` 返回 `desktop-shell`。采集器调用 `send()` 时只入队就返回，
不会等托盘或通知服务。后台线程每 2 秒取一批：不超过 4 条时全部显示；超过时显示前 3 条，再加一条“另有 N 条新事件”
（正文“打开面板查看事件列表”），免得一轮里很多任务结束时满屏都是通知。演示模式的标题前加“（演示）”。
每条通知交给托盘的 `notify()`，Linux 上失败时再试一次 `notify-send`。设置了 `SCPANEL_NO_NOTIFICATIONS=1` 时一条都不发。
退出时还在队列里的通知直接丢弃。

**面板窗口**（`window.py`）

- 按顺序找 Chromium 系浏览器。Windows：Edge、Chrome、Brave，在 `%ProgramFiles(x86)%`、`%ProgramFiles%`、`%LOCALAPPDATA%` 下找，
  再查注册表的 App Paths。Linux：`PATH` 里的 google-chrome、chromium、microsoft-edge、brave-browser 等，以及 Flatpak 导出的启动器。
- 用 `--app=<链接>` 打开没有标签页和地址栏的窗口，`--user-data-dir` 指向数据目录里的 `webview/`，与用户自己的浏览器配置分开；
  另加 `--no-first-run`、`--no-default-browser-check`、`--window-size=1280,860`。Snap 和 Flatpak 版浏览器的沙盒不能写家目录里的隐藏目录，
  对它们不传 `--user-data-dir`（Ubuntu 上的 `chromium-browser` 是启动 Snap 的脚本，也按 Snap 处理）。
- 浏览器作为独立进程启动（Windows 用 `DETACHED_PROCESS`，POSIX 用新会话），标准输入输出都接空设备。
  没找到浏览器或启动失败时改用 `webbrowser.open`。
- 链接里是一次性启动码（见“安全模型”），每次打开都换一个新的。
- 演示副本的页面标题带“（演示数据）”：后端在返回页面时改 `<title>` 并把 `scpanel-demo` meta 填成 `1`，`app.js` 切页时保留这个标记，
  和 macOS 版的窗口标题一致。`Shell.window_title()` 给出本副本要找的标题。
- Windows 上先找本副本已经打开的面板窗口，找到就调到前台。`window.BrowserProcesses` 记下外壳为自己的配置目录启动、仍在运行的浏览器进程 PID：
  Chromium 的顶层窗口属于浏览器主进程，用单独的配置启动时 `Popen` 得到的就是主进程，同一配置再次启动的进程只把链接转交给它就退出，
  子进程结束时由等待它的线程从集合里删掉。`win32.find_window` 只接受这些进程（并且不是自己进程）的窗口，窗口类以 `Chrome_WidgetWin_` 开头，
  标题正好是面板标题或以“ · 面板标题”结尾（`is_app_window_title`）。普通浏览器窗口的标题以“ - Microsoft Edge”之类结尾，
  所以提到面板名的网页（例如 GitHub 的 Releases 页）、安装向导和另一份副本（例如演示副本）的窗口都不会被调出来。
  如果同一配置的浏览器在外壳启动前就开着（例如开着面板窗口时退出应用再打开），新窗口会交给那个浏览器，刚启动的进程立即退出，
  PID 就认不出窗口了。所以开窗前先列出当前所有面板标题的窗口，开窗后在后台每 0.5 秒再列一次（最多 30 秒），新出现的窗口句柄也记进
  `BrowserProcesses`；`find_window` 接受这些句柄或上面的 PID 对应的窗口。之前就开着的旧窗口不在其中，不会被调出来。
  两者都没有时（例如用的是默认浏览器）直接开新窗口。启动浏览器前先把前台权限交给它，否则新窗口可能出现在其他窗口后面。
  后端换了端口后旧窗口已经失效，这时清空记下的 PID 和窗口句柄，直接开新窗口。Linux 上没有可靠的办法把别的程序的窗口调到前面，每次都开新窗口。

**单实例与控制通道**（`instance.py`）

- 每个数据目录只能运行一份；演示副本用 `demo/` 子目录，所以能和正式副本并存。锁是数据目录里的 `desktop.lock`：
  Windows 用 `msvcrt.locking`，POSIX 用 `fcntl.flock`，进程退出时由系统释放。
- 拿到锁的那份在 `127.0.0.1` 的随机端口上开控制通道，把 `{"pid", "port", "secret"}` 原子写入 `desktop.json`（0600）。
  协议是一行 JSON `{"secret": ..., "cmd": "show" | "quit"}`，回一行 `{"ok": true}`；密钥用 `hmac.compare_digest` 比较，
  每个连接 5 秒超时，命令在单独的线程里执行。
- 第二次启动拿不到锁时，读 `desktop.json` 发 `show`（最多试 3 次），让正在运行的那份打开面板，然后自己退出。
  `--quit` 发 `quit`，再等最多 20 秒直到锁被释放。Windows 上发 `show` 之前先把前台权限交给那个进程，它打开的窗口才能到最前面。
- 退出时停后端、关控制通道、删 `desktop.json`、释放锁。POSIX 上 SIGINT、SIGTERM、SIGHUP 会让应用正常退出；
  启动时已被忽略的信号保持忽略，例如 `nohup` 下的 SIGHUP、非交互 shell 用 `&` 启动时的 SIGINT，所以用 `nohup` 启动的应用
  （包括 `install.sh` 拉起的那份）在终端关闭后继续运行。

**开机自启**（`autostart.py`）

- 启动命令如下。用了非默认的数据目录（`--data-dir` 或 `SCPANEL_HOME`）时都会带上 `--data-dir`；演示模式不能开启。
  - Windows 打包版写 `"<程序目录>\SLAI Panel.exe" --background`，和安装程序写的值完全相同。从命令行程序 `scpanel.exe` 开启时也指向同目录的
    `SLAI Panel.exe`：`scpanel.exe` 是控制台程序，不会自己补上 `app`，登录时会以参数错误退出，带上 `app` 又会在整个登录期间开着一个控制台窗口。
    同目录没有 `SLAI Panel.exe` 时才写 `<程序> app --background`。
  - Linux 打包版写 `<程序> --background`，也就是 `~/.local/share/slai-panel/bundle/slai-panel`；打包版不看 `SCPANEL_LAUNCHER`。
  - 源码运行时，有 `SCPANEL_LAUNCHER`（Linux 启动脚本设置）就写 `<启动脚本> app --background`；
    否则 Windows 用同目录的 `pythonw.exe` 加一行 `-c` 脚本（不依赖工作目录，也不弹控制台），Linux 用 `python3 -m scpanel app --background`。
- Windows 写 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` 下的 `SLAI Panel` 值（用 `subprocess.list2cmdline` 拼命令行），
  与安装程序的“开机自动启动”选项是同一个值。
- Linux 写 `$XDG_CONFIG_HOME/autostart/slai-panel.desktop`。`Exec` 按 Desktop Entry 规范转义：先按参数加引号，再做文件格式本身的转义，
  所以字面的反斜杠最后是四个，`%` 写成 `%%`。源码运行时还写 `Path=`，指向包的上级目录。
- `app --autostart refresh`（`autostart.refresh`）给 `install.sh` 更新时调用，结果是 `missing`、`disabled`、`current` 或 `updated`。
  没有启动项、启动项已被用户关掉、或者它运行的程序仍然存在时什么都不改；只有程序已经不存在时（例如预编译包换成了源码安装），
  才用 `set_enabled(True, data_dir=原来的 --data-dir)` 按本次安装重写，原来没有 `--data-dir` 就不加。
  从源码仓库运行时写下的启动项（Linux 是 `-m scpanel` 加 `Path=`，Windows 是 `pythonw -c` 那种写法）运行的是解释器，解释器总在，
  所以另外判断：已安装的副本（打包版，或设了 `SCPANEL_LAUNCHER`）调用 `refresh` 时，或者它导入的仓库目录已经没有 `scpanel/__init__.py` 时，
  也按本次安装重写。
  “关掉”在 Linux 上是 `Hidden=true` 或 `X-GNOME-Autostart-enabled=false`；在 Windows 上是任务管理器或“设置 → 应用 → 启动”里的开关，
  它记在 `HKCU\…\Explorer\StartupApproved\Run` 下的同名值里，第一个字节是奇数表示关闭。
  Linux 的 `Exec` 先撤销 Desktop Entry 的字符串转义，再按引号规则拆分、去掉 `%f` 之类的字段码（`parse_exec`），缺失或引号没闭合的也会重写；
  Windows 的 Run 值按 `CommandLineToArgvW` 的规则拆分（`split_windows_command`），源码运行写的 `pythonw -c` 脚本里的 `--data-dir`
  也能取出来（`data_dir_argument`）。命令行上的 `--data-dir` 对它不起作用。四种结果都打印一句中文说明并返回 0，读写失败返回 1，
  演示模式和不支持的系统同样返回 1。

**打包**

- Windows 和 Linux 用同一个固定版本的 PyInstaller。入口 `packaging/entry_app.py` 在参数里没有子命令时补上 `app`，
  `entry_cli.py` 与 `python -m scpanel` 相同；两者都在没有控制台时把标准输出接到空设备。
  `scpanel/web/` 和 `scpanel/desktop/icons/` 按原来的相对路径放进包里；所有子模块都显式收入，因为平台模块和演示模块是运行时才导入的。
- Windows（`packaging/windows/`）：一个目录 `SLAI Panel\`，里面的 `SLAI Panel.exe`（没有控制台）和 `scpanel.exe`（有控制台）
  共用 `_internal\`，带版本信息资源。资源里的四段数字版本只取版本号开头的发行段：`0.3.0rc1`、`0.3.0.dev2`、`0.3.0+local`
  都是 0.3.0.0，所以预发布版和正式版相同，不会排在它后面。`slai-panel.spec` 的 `version_tuple` 和 `build.ps1` 的 `Get-NumericVersion`
  必须算出同样的结果，由测试比对。`build.ps1` 再打便携 zip，装有 Inno Setup 6.3 或更新版本时编译安装包。
  安装包按用户安装，不需要管理员权限，装到 `%LOCALAPPDATA%\Programs\SLAI Panel`，用 `AppMutex` 检测正在运行的应用。
  “桌面快捷方式”和“开机自动启动”两个任务每次都默认不勾（`UsePreviousTasks=no`），升级和静默安装也不套用上次安装时的选择：
  装好以后这些设置归应用管（托盘菜单开关开机自启），不勾的任务不会动已有的 Run 值和快捷方式。
  卸载时删除指向本安装目录（或指向已不存在的程序）的 Run 值，保留数据目录。简体中文界面文件在构建时从 Inno Setup
  源码仓库的固定提交下载并校验，不提交进本仓库。
- Linux（`packaging/linux/`）：`build.sh` 在 `python:3.11-slim-bullseye` 容器（glibc 2.31）里用临时虚拟环境装 PyInstaller，
  构建目录形式的程序，再由 `pack.py` 打成 `slai-panel-<版本>-linux-<架构>.tar.gz`。打包的程序带不了发行版的 PyGObject，所以没有托盘。
  构建不往仓库里写字节码（读版本号时加 `-B`，运行 PyInstaller 前设 `PYTHONDONTWRITEBYTECODE=1`）；在容器里以 root 运行时，
  脚本退出时（构建失败也一样）把 `dist/` 交还给仓库的属主，挂载进容器的仓库里不会留下属于 root 的文件。
  PyInstaller 的启动器会把 `LD_LIBRARY_PATH` 指向包里的库，入口脚本一开始就把它还原，免得浏览器、`notify-send` 和 `sco` 加载包里的库。
- `install.sh` 根据旁边有没有 `slai-panel/slai-panel` 判断装预编译包还是源码；源码模式优先用 `/usr/bin/python3`，因为发行版的
  `python3-gi` 是给它装的。源码安装的启动脚本 `~/.local/bin/slai-panel` 先 `unset PYTHONPATH PYTHONHOME`，再用 `python -c` 运行一小段代码：
  把 `lib/` 放到 `sys.path` 最前面、去掉代表当前目录的空项，然后像 `-m scpanel` 那样运行包。直接用 `-m` 会把当前目录排在最前，
  在仓库里或者放着 `json.py` 之类文件的目录里启动时会加载到别的代码。启动脚本把 `SCPANEL_LAUNCHER` 设为自己的路径；
  源码安装的开机自启项写的就是这个路径，预编译包写的是 `bundle/slai-panel`，两者都是固定路径，更新后不用改。
- 安装和更新的顺序：先把新程序复制到暂存目录 `~/.local/share/slai-panel/.install.<进程号>`，试运行它的 `version`
  （源码版用 `-B` 并去掉 `PYTHONPATH`、`PYTHONHOME`）。试运行失败就退出，提示“已有的安装没有改动”：旧安装和正在运行的那份都不动，
  首次安装也不留下空目录。试运行通过后，才让正在运行的那份退出，替换 `lib/` 或 `bundle/`，写启动脚本、菜单项和图标，
  再通过启动脚本试运行一次，检查启动脚本本身。已有的开机自启项交给 `app --autostart refresh`，不重新写。
  最后在后台重新启动原来在运行的那份。这些程序都从家目录运行，运行中的应用不会把仓库当作当前目录。
- 图标：`install.sh` 只 touch `~/.local/share/icons/hicolor`，让正在运行的程序重新扫描；只有 `icon-theme.cache` 本来就存在时
  才用 `gtk-update-icon-cache -q -f -t` 刷新它，安装和卸载都不新建缓存。用户的 hicolor 目录里没有 `index.theme`，
  而 GTK 遇到当前有效的缓存就不再扫描各个尺寸目录，新建的缓存会让别的程序之后放进去的图标显示不出来。
- `install.sh` 和 `build.sh` 开头都 `unset CDPATH`：导出的 `CDPATH` 会让 `cd` 打印目录，脚本目录就被算成两行。

**自检**（`app --self-test PATH`）

照常启动（CI 会加 `--demo`），在工作线程里依次检查：后端在 20 秒内就绪；`/api/health` 和带令牌的 `/api/summary` 正常；
90 秒内完成第一轮采集；托盘刷新不出错；`tray.notify("自检", "SLAI 算力面板自检通知")` 成功（无托盘时只记录，不算失败）；
用一次性启动码打开页面，第一次页面里有令牌、第二次没有。然后找浏览器（不开窗口）、读开机自启状态（这两项只记录），
正常退出并确认后端已停止。结果写成 JSON：`{"ok", "tray", "browser", "checks": [{"name", "ok", "required", "detail"}]}`，
有必需项失败时 `ok` 为 false，退出码为 1。自检不开窗口，不改开机自启；同一数据目录已有一份在运行时直接判为失败。
退出卡住超过 30 秒时，写出结果后强制结束进程，免得 CI 一直等。

**Windows 上的其他适配**

- 数据目录是 `%LOCALAPPDATA%\SCPanel`：数据库和日志属于这台电脑，放在漫游配置里会在每次登录时被来回复制。
- 没有控制台的程序启动时 `sys.stdout`、`sys.stderr` 是 None，统一接到空设备。控制台或管道用 GBK 之类的旧代码页时，
  编码不了的字符换成问号，程序不会因为打印 ✓ 而崩溃。`top` 先打开控制台的 ANSI 转义处理，不支持时退回 `cls` 清屏。
- `serve --announce` 会在父进程退出时跟着退出。POSIX 上父进程退出后父进程号会变；Windows 上不会变，所以改为等待父进程的句柄。

## 测试

`python3 -m unittest discover -s tests` 覆盖：AOSS（`tests/test_aoss.py`：AWS 公布的 SigV4 测试向量和 S3 文档里的示例请求、查询串和路径编码、
ListObjectsV2 解析（命名空间、URL 编码的键、没有编码时不解码、DTD 和坏数据）、翻页和页数上限、按文件夹汇总、每种错误类型的说明、
用 127.0.0.1 上校验签名的 HTTP 服务器走一遍真实的 urllib、扫描的到期规则（重启后、改设置、写入新凭据、反复改写共享凭据文件）、立即扫描的限频、
凭据文件的读写和权限，以及 AccessKey 不出现在异常、traceback、日志、快照、历史接口、数据库和 `config.json` 里；`aoss-key` 用打桩的 `getpass` 测试不回显、0600 和拒绝的情况）、白名单与 `--debug` 拒绝（包括通用入口拒绝 exec、exec 参数形状和名字检查）、
nvidia-smi 解析（多卡、多次读数、缺字段、`[N/A]`、无进程、没有 `timeout` 时的循环输出）、常量命令行本身（用 `/bin/sh`、bash、zsh、dash 和替身 nvidia-smi
跑有无 `timeout`、有无 nvidia-smi 几种情况）、伪终端执行（用 shell 脚本冒充 sco：需要终端、登录失败、超时时先发 Ctrl-C 和 `exit`、`kill_all`；
再让真实的 bash、zsh、dash 当容器 shell：不写历史文件、登录慢时 dash 的提示符、打印完结束标记后 shell 自己退出）、
采样调度（轮转、上限、`get-workers` 次数上限和重取时机、并发、立即采样的限频、worker 缓存、被替换的 worker、纯 CPU 任务、
认证失败或限流时提前结束、并行取 worker 名和按实际结果补取、同一任务的 worker 轮流采、长轮之后留出半个间隔、
重启后先查状态也能读回样本、错误分类、可能空闲、新鲜期覆盖一整圈轮转（包括一轮比间隔长、一轮提前结束、一轮中途电脑睡眠时）、
多份面板共用数据目录时不同时采样、
被强行结束的副本留下的标记不挡住重启后的采样、不支持伪终端的系统）、换账号时清掉显卡数据并丢掉进行中的一轮、
节点构成、页面结构（总览不再渲染全空间数字、事件入口没有未读数）、错误分类、分页减半、各种表格解析（用脱敏的真实输出样本）、
任务规范化与阶段判定、统计函数、配置校验、数据库、采集与事件（用假时钟和假 sco）、演示模式、HTTP 访问控制与各接口
（包括一次性启动码，以及用假的 `/proc/net` 内容测试的 uid 检查）、通知命令、命令行。桌面外壳部分覆盖：状态文案与 macOS 的各个分支一致、
悬停提示长度、菜单模型、通知合并、找浏览器和开窗命令、只调起本副本的窗口（打桩）、
开机自启的命令、`.desktop` 转义和 `refresh`（临时目录和假注册表）、单实例锁和控制通道（真实的 socket）、用演示数据真实启动和停止后端、
重启后端时不误报后端退出、用假托盘跑完整的自检流程；Linux 托盘用假的 `gi` 模块测试，`install.sh` 在假的家目录里真实安装、更新和卸载
（包括新版本无法运行时旧安装不动、不新建图标缓存、保留已有的开机自启项）。Windows 数字版本号的两份实现由测试比对，
`build.ps1` 那份需要 PowerShell，没有时跳过。
Windows 专属的行为（数据目录、sco 的查找顺序和结束方式、PowerShell 通知、独占端口、控制台编码等）用打桩的方式在所有系统上测试。

CI（`.github/workflows/ci.yml`）：

- `test`：在 Ubuntu 上用 Python 3.9（ubuntu-24.04，较新的镜像没有 3.9）和 3.12、在 Windows 上用 3.9 和 3.12 跑测试和演示快照冒烟测试
  （检查快照里有节点构成和显卡字段：Ubuntu 上要有采到的显卡数据，Windows 上要注明不支持），并检查前端脚本语法。
- `macos-app`：先用系统自带的 `/usr/bin/python3` 跑一遍测试，再构建应用、检查包结构和签名。
- `windows-app`：运行 `build.ps1`（需要时先装 Inno Setup），检查产物和版本信息；用打包好的 `SLAI Panel.exe --demo --self-test`
  自检（要求 `tray` 是 `win32`）；用 `scpanel.exe` 跑 `version` 和 `snapshot --demo`；静默安装后检查安装目录、开始菜单快捷方式，
  以及没有勾选时不会写 Run 值；带开机自启任务安装后删掉 Run 值（就像在托盘菜单里关掉），再不带任务静默升级，检查自启没有被重新打开；
  从安装目录再自检一次；静默卸载，检查安装目录、快捷方式和事先写好的 Run 值都已删除。
- `linux-app`：装好 Xvfb、PyGObject、AyatanaAppIndicator 等，用 `/usr/bin/python3` 在 Xvfb 里自检（要求 `tray` 是 `appindicator`），
  再在没有显示的情况下自检（要求 `headless`）；在仓库外的目录里用 `install.sh` 安装到假的家目录（这样测的是装好的副本），
  用 `desktop-file-validate` 检查菜单项，通过启动脚本自检、开启开机自启并检查，重装后检查启动项逐字节不变，最后卸载；
  安装和卸载后都不能有 `icon-theme.cache`。在 `python:3.11-slim-bullseye` 容器里构建预编译包，检查仓库里没有属于 root 的文件；
  解压后用里面的 `install.sh` 安装到另一个假的家目录并自检（预编译包没有托盘，要求 `headless`），
  检查开机自启项指向 `bundle/slai-panel`、重装后不变，卸载后启动项和图标缓存都不存在。
- `release`：只在推送 `v` 开头的标签时运行，等上面所有任务通过；标签必须与 `scpanel/__init__.py` 的版本号一致。
  它下载 Windows 和 Linux 的产物，生成 SHA-256 校验文件，用 `gh release create` 发布。只有这个任务有 `contents: write` 权限，
  其余任务只读。
