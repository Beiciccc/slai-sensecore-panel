# SLAI 算力面板（slai-sensecore-panel）

装在自己电脑上的实时算力看板，给在商汤大装置 SenseCore 上跑实验的深圳河套学院（SLAI）同学用。
它通过你本机已经配置好的官方命令行 `sco`，**只读地**拉取工作空间里的任务、CCI 应用和 AFS 存储信息，
在本地网页、macOS 应用窗口和菜单栏里实时显示：现在有多少任务和卡在跑、在排队，按集群和资源类型怎么分布，
排队大概要等多久，我自己的任务和标准卡用得怎么样，存储还剩多少。

> **非官方声明**：本项目是社区自发维护的非官方工具，与商汤科技（SenseTime）、商汤大装置 SenseCore、
> 深圳河套学院（SLAI）均没有隶属、合作或背书关系。文中提到的名称只用于说明用途。
> 本工具只读取你自己账号本来就能通过 `sco` 看到的信息，不提供、也不绕过任何权限。

![总览页（演示数据）](docs/img/overview.png)

## 功能

- **运行与排队一目了然**：全工作空间运行中、排队中、启动中的任务数和卡数，活跃成员数；
  按集群拆开，再按标准资源（RESERVED）和闲时资源（SPOT）拆开。
- **我的任务**：我在跑和在排的任务与卡数、标准卡占用（例如 1/1）、近 24 小时 GPU 时、完成数、失败数和可能被回收的闲时任务数。
- **集群明细**：每个集群的最久排队时间、近 6 小时排队时长中位数和 P90、“现在交 1 卡闲时任务大概要等多久”、近 1 小时开跑/结束/闲时失败数。
- **趋势图**：运行卡数和排队卡数随时间的变化，可看全空间、单个集群或只看自己，范围 1 小时到 7 天。
- **排队分析**：各集群、各资源类型的排队时长分布直方图、P50/P90、按每任务卡数拆分、按小时的中位数趋势。
- **任务列表**：活跃任务和近期结束的任务，可按“只看我的”、集群、阶段、资源类型、关键词筛选和排序；
  点一行打开详情（基本信息、时间线、worker 列表）。
- **成员**：每个成员当前占用的卡数、近 24 小时任务数和 GPU 时，自己那行高亮（可在设置里关掉其他成员）。
- **CCI 应用**：应用列表（状态、集群、规格、副本就绪数、创建者），按状态和集群汇总。
- **AFS 存储**：已用/配额/百分比、文件数、7 天用量趋势、按近期增速估计几天写满。
- **事件与提醒**：我的任务开跑、完成、失败（闲时任务会注明“可能被回收”）、停止，排队过久，标准卡空着，
  AFS 快满，数据源连续出错。事件页始终记录，系统通知可以按类型关闭。
- **菜单栏**（macOS 应用）：菜单栏常驻显示我的运行中/排队中任务数（没填账号名时显示全空间的，菜单里会注明），有告警时带警告符号；菜单里能看到全空间的数字，可立即刷新、在浏览器中打开、开机自动启动。
- **终端模式**：`python3 -m scpanel top` 在终端里实时刷新摘要，适合 SSH。
- **导出**：活跃任务、近期任务、成员、集群可导出 CSV 或 JSON。
- **演示模式**：不需要 sco 和账号，用合成数据体验全部功能。

## 截图

以下截图全部来自演示模式的合成数据。

| 任务列表 | 排队分析 |
|---|---|
| ![任务列表](docs/img/jobs.png) | ![排队分析](docs/img/queue.png) |

| 设置 | 深色主题 |
|---|---|
| ![设置](docs/img/settings.png) | ![深色主题](docs/img/overview-dark.png) |

## 准备工作

1. **Python 3.9 或更新版本**，只用标准库，不需要 `pip install` 任何东西。
   macOS 上安装 Xcode 命令行工具（`xcode-select --install`）后自带 `/usr/bin/python3`。
2. **官方命令行 `sco`，并用你自己的 AccessKey 完成初始化。**
   - 安装方式以大装置官方文档为准，官方安装脚本是 <https://sco.sensecore.cn/registry/install.sh>。
     安装后可执行文件默认在 `~/.sco/bin/sco`。
   - 请**自己**在终端运行 `sco init`（或 `~/.sco/bin/sco init`），按提示填入你在大装置控制台创建的 AccessKey。
     本工具不会替你初始化，也不会读取或保存任何凭据。
   - 用 `sco version` 和 `sco acp jobs list --workspace-name=<你的工作空间> --page-size=1` 确认能用。
3. 知道你的**工作空间名称**（控制台里的 workspace name）和**账号名**（子账号用户名，用来区分“我的”任务）。
4. 构建 macOS 应用还需要 macOS 13 或更新版本，以及 Xcode 命令行工具（提供 `swiftc`、`iconutil`、`codesign`）。
   建议使用 Xcode 15 或更新版本的命令行工具（需要 macOS 13.5 或更新版本），更早的版本没有经过测试。

## 安装 macOS 应用

```bash
git clone https://github.com/Beiciccc/slai-sensecore-panel.git
cd slai-sensecore-panel
./macos/install.sh --open
```

`install.sh` 会先构建 `dist/SLAI Panel.app`，再只替换 `~/Applications/SLAI Panel.app`，不需要 sudo，不会动同目录的其他应用。
应用在访达和启动台里显示为“SLAI 算力面板”。第一次打开会进入设置向导：先确认找到了 sco，再填写工作空间名称和账号名，点“保存并检查”后会显示自检结果。首次采集需要十几秒，历史任务在后台回填。

- 本机构建的应用是临时（ad-hoc）签名、没有公证，但也没有隔离标记，一般可以直接打开。
  如果系统提示无法验证开发者，先关掉提示，再到“系统设置 → 隐私与安全性”，在页面下方点“仍要打开”。
  在 macOS 13 和 14 上也可以按住 Control 点按应用，选“打开”；macOS 15 起这个办法已经无效。
- 系统询问是否允许通知时选“允许”。
- 开机自动启动：点菜单栏图标，勾选“开机自动启动”。
- 关掉窗口不会退出，应用留在菜单栏；要退出请在菜单栏菜单里选“退出 SLAI 算力面板”。
- 更新：先退出应用，然后 `git pull && ./macos/install.sh`。你自己的应用副本（包括演示副本）还在运行时，脚本会拒绝安装。
  如果新版本改了数据库格式，第一次启动时会清空本机缓存的任务列表并在后台重新回填，历史样本和事件不受影响。
- 只构建不安装：`./macos/build.sh` 或 `make app`，结果在 `dist/`。

应用本身只是一个外壳：它用系统里的 `python3` 启动包内的后端（`python3 -m scpanel serve`），
在窗口里显示面板，菜单栏每 10 秒刷新一次摘要，每 15 秒取一次新事件转成系统通知。

## 在任意系统上运行（浏览器）

不想装应用，或者在 Linux/Windows 上，直接在仓库根目录运行：

```bash
python3 -m scpanel            # 等同于 python3 -m scpanel serve
```

它会在 `127.0.0.1:8765` 启动本地服务（这个默认端口被占用时自动换一个随机端口，并在终端提示），
再用默认浏览器打开带令牌的链接。终端里也会打印这个链接，按 Ctrl-C 退出。
令牌每次启动重新生成，在这次运行结束之前一直有效，请不要把链接发给别人。常用参数：

| 命令 | 作用 |
|---|---|
| `python3 -m scpanel serve [--port N] [--no-browser] [--demo] [--data-dir DIR]` | 启动本地面板（默认命令） |
| `python3 -m scpanel doctor` | 环境自检，打印中文结果；有必需项未通过时退出码为 1（新账号还没有任务之类的提示项不算） |
| `python3 -m scpanel top [--demo]` | 终端实时摘要（画面每 2 秒重绘，数据按轮询间隔更新，Ctrl-C 退出） |
| `python3 -m scpanel snapshot [--json] [--demo]` | 采集一轮并打印（文字摘要或完整 JSON 快照） |
| `python3 -m scpanel version` | 打印版本 |

`--port 0` 表示随机端口。用 `--port N` 指定的端口被占用时不会换端口，面板会提示“端口 N 已被占用”并以退出码 1 结束。
`--announce` 是给 macOS 外壳用的（就绪后在标准输出打印一行 JSON）。
仓库里的 `Makefile` 提供了同样的快捷方式：`make run`、`make demo`、`make top`、`make doctor`、`make test`、`make app`、`make install`、`make clean`。

## 演示模式

```bash
python3 -m scpanel serve --demo      # 或 make demo
python3 -m scpanel top --demo
```

演示模式不调用真实的 `sco`，而是模拟一个工作空间（6 个成员、4 个集群、任务按随机到达、排队、开跑、结束或被回收，
十几个 CCI 应用，AFS 用量缓慢增长），并输出与真实 `sco` 完全同格式的文本，所以所有解析和统计代码都会真实运行。
演示数据存放在数据目录下的 `demo/` 子目录，与真实数据互不影响。

macOS 应用也可以用演示数据启动（从终端直接运行应用里的可执行文件，环境变量才会生效）：

```bash
SCPANEL_DEMO=1 "$HOME/Applications/SLAI Panel.app/Contents/MacOS/SLAIPanel"
```

演示副本用自己的数据目录和随机端口，可以和正在运行的正式副本同时运行，各有一个菜单栏图标；
它的窗口标题、菜单栏提示和菜单第一行都标有“演示数据”。用完请在演示副本自己的菜单栏菜单里选“退出 SLAI 算力面板”。
注意：只有演示副本在运行时，从访达或用 `open` 打开应用，系统会把这个演示副本调到前台，而不是启动正式副本，
所以要先退出演示副本，再正常打开应用。

## 终端模式

`python3 -m scpanel top` 在终端里显示与面板相同的数据：全空间和我的运行/排队数、标准卡占用、
各集群表（运行和排队都写成“卡数/任务数”）、我的活跃任务（只用 MIG 的任务显示为 `MIG×N`）、当前告警和各数据源状态。适合在 SSH 会话里看。
如果想在远程机器上跑网页面板，可以在远程运行 `python3 -m scpanel serve --no-browser --port 8765`，
再在本地用 `ssh -L 8765:127.0.0.1:8765 <主机>` 转发端口，然后打开远程终端里打印的链接
（本地和远程用**同一个端口号**，因为服务只接受 `127.0.0.1:<端口>` 或 `localhost:<端口>` 的 Host 头）。
如果这个端口在远程已经被占用（例如别人也在同一台服务器上用 8765），面板会报错退出而不会悄悄换端口，请两边一起换一个端口号。
多人共用的服务器上，其他用户也能连到这台机器的 `127.0.0.1`，令牌是唯一的保护，不要把带令牌的链接发给别人。

## 配置

第一次运行会生成 `config.json`。可以在面板的“设置”页修改（会校验并立即生效），也可以直接编辑文件。
面板在启动时读取这个文件，运行中不会主动重新读取，所以直接编辑前请先退出面板，改完再打开。
如果面板运行时文件被改过，下一次保存（包括页面自动保存显示偏好）会先读回你的改动，不会把它覆盖掉；
改过的文件不是合法的 JSON 对象时，这次保存会报错，文件保持原样。
启动时如果 `config.json` 不是合法的 JSON 对象，面板会把它改名为 `config.json.invalid` 保留下来，用默认配置启动，并在日志里记一条警告。

| 键 | 默认值 | 取值范围 | 含义 |
|---|---|---|---|
| `workspace` | `""` | 字母、数字和 `. _ / -` | 工作空间名称（必填）。未设置时不采集，页面进入设置向导。更换后本地缓存的任务和历史会自动清空 |
| `user_name` | `""` | 同上 | 你的账号名。用来区分“我的”任务、计算标准卡占用和发提醒；留空时只显示全空间数据 |
| `sco_path` | `""` | 见说明 | sco 可执行文件。留空时依次查找：环境变量 `SCO_PATH`、`~/.sco/bin/sco`、`PATH` 里的 `sco`。设置页只接受空值，或通过安全检查的绝对路径（文件名是 `sco`、属于你自己或 root、其他用户不能修改）；其他路径请先退出面板，再直接编辑 `config.json` |
| `profile` | `""` | 字母、数字和 `. _ -` | sco 的 profile 名。填写后每次调用都会加 `--profile=<名>`；一般留空 |
| `afs_volume_id` | `""` | UUID 字符 | AFS 卷 ID。留空时从你自己任务的挂载信息里自动识别，识别到后写回配置 |
| `afs_dir` | `""` | 字母、数字和 `. _ / -` | 要看配额的 AFS 目录，留空时用 `/<user_name>` |
| `poll_seconds` | `30` | 15–600 | 任务轮询间隔（秒） |
| `cci_poll_seconds` | `60` | 30–3600 | CCI 应用轮询间隔（秒） |
| `afs_poll_seconds` | `300` | 60–86400 | AFS 配额轮询间隔（秒） |
| `history_hours` | `24` | 1–72 | “近期结束”任务的时间窗口（小时）。第一次启动时在后台回填最近 max(24, 本值) + 24 小时内提交的任务 |
| `retention_days` | `14` | 1–90 | 本机数据库保留多少天的任务、历史样本和事件 |
| `reserved_quota_gpus` | `1` | 0–1024 | 你的标准（RESERVED）卡配额，用于“标准卡占用”和空闲提醒；0 表示不关心，也就不会有空闲提醒 |
| `show_other_users` | `true` | `true`/`false` | 成员页和成员导出是否包含其他成员。任务列表、CCI 页以及活跃任务、近期任务的导出不受影响 |
| `ui_refresh_seconds` | `5` | 2–600 | 页面多久向本机后端取一次快照（不会额外调用 sco） |
| `port` | `8765` | 0–65535 | 命令行 `serve` 的默认端口，下次启动时生效；被占用时自动换随机端口；0 表示随机。macOS 应用每次使用随机端口，不受此项影响 |
| `ui` | `{}` | 见说明 | 页面的显示偏好（主题、趋势图和排队分析的范围、事件已读位置），由页面自动保存，一般不用手动改。最多 24 项，键名是小写字母开头的小写字母、数字和下划线，值只能是布尔值、数字或不超过 64 个字符的字符串 |
| `notify.enabled` | `true` | | 是否发系统通知。关闭后事件页照常记录 |
| `notify.job_running` | `true` | | 我的任务开始运行时通知 |
| `notify.job_finished` | `true` | | 我的任务成功结束、被停止或被删除时通知 |
| `notify.job_failed` | `true` | | 我的任务失败时通知 |
| `notify.queue_long_minutes` | `120` | 0–10080 | 我的任务排队超过这么多分钟时提醒一次；0 表示不提醒 |
| `notify.afs_warn_pct` | `90` | 1–100 | AFS 用量达到这个百分比时提醒一次，回落 5 个百分点后复位 |
| `notify.reserved_idle_minutes` | `10` | 0–1440 | 标准卡没有用满持续这么多分钟后提醒一次，用满后复位 |
| `notify.source_error_cycles` | `3` | 1–100 | 某个数据源连续失败这么多轮才提醒 |

### 数据目录与环境变量

| 系统 | 默认数据目录 |
|---|---|
| macOS | `~/Library/Application Support/SCPanel` |
| Linux | `${XDG_DATA_HOME:-~/.local/share}/scpanel` |
| Windows | `%APPDATA%\SCPanel` |

目录里有 `config.json`（配置）、`panel.db`（SQLite，含 `-wal`/`-shm` 文件）和 `panel.log`（日志，1 MB 轮转 3 份）。
每次启动都会把这个目录的权限设为 0700（已有的目录也会收紧），配置、数据库和日志文件的权限为 0600，日志轮转后新建的文件也一样。
演示模式使用其中的 `demo/` 子目录。删除这个目录即可清空所有本地数据。

| 环境变量 | 作用 |
|---|---|
| `SCPANEL_HOME` | 改用指定的数据目录（命令行的 `--data-dir` 优先级更高） |
| `SCO_PATH` | 指定 sco 可执行文件（配置里的 `sco_path` 优先） |
| `SCPANEL_NATIVE_NOTIFY=1` | 后端不自己发通知，由 macOS 外壳发（应用会自动设置） |

macOS 应用还认识以下变量（从终端直接运行 `SLAI Panel.app/Contents/MacOS/SLAIPanel` 时才生效）：
`SCPANEL_PYTHON`（指定 python3）、`SCPANEL_DEMO=1`（演示数据，与正式副本分开运行）、`SCPANEL_START_HIDDEN=1`（启动时不开窗口）、
`SCPANEL_NO_NOTIFICATIONS=1`（不请求通知权限、不发通知）、`SCPANEL_BACKEND_DIR`（指定后端目录）、
`SCPANEL_WEB_INSPECTOR=1`（允许 Safari 网页检查器调试页面，macOS 13.3 起可用）。

## 读取哪些数据（只读）

程序里所有 `sco` 调用都要先经过 `scpanel/sco.py` 的白名单，只允许下面这些只读命令，其他任何命令在启动进程之前就会被拒绝
（`ScoError(kind="forbidden_command")`），`--debug` 也会被拒绝。

| 命令 | 用途 | 频率 |
|---|---|---|
| `sco acp jobs list --workspace-name=<ws> --page-size=<n> --page-token=<页> --format json --filter '<活跃状态>'` | 当前所有活跃任务 | 每轮一次（分页） |
| `sco acp jobs list ... --created-after=<时间>` | 上一轮以来新建的任务；第一次启动时回填最近 max(24, `history_hours`) + 24 小时 | 每轮一次 |
| `sco acp jobs list ... --user-name=<账号> --page-size=20` | 找你自己的任务（自检，以及识别 AFS 卷） | 自检时；未识别出卷时最多每小时一次 |
| `sco acp jobs describe <任务名> --workspace-name=<ws> --format json` | 离开活跃列表的任务的最终状态；任务详情 | 每轮最多 40 个；打开详情时 |
| `sco acp jobs get-workers <任务名> --workspace-name=<ws>` | 任务的 worker 列表 | 只在打开活跃任务详情时 |
| `sco cci apps list -w <ws> --page-size 500` | CCI 应用 | 每 `cci_poll_seconds` 一次 |
| `sco afs dir-quota list -i <卷 ID> -d <目录>` | 你的 AFS 目录配额 | 每 `afs_poll_seconds` 一次 |
| `sco version` | 自检 | 自检时 |

程序**不会**调用 `sco init`、`sco config` 或任何创建、删除、停止、修改类命令，也不会打开 `~/.sco`、`~/.config/sco` 等凭据文件；
凭据只由 `sco` 自己读取。同一时间最多 3 个 `sco` 进程，单次调用超过 60 秒会被结束；面板退出或重启后端时，正在运行的 `sco` 调用也会被结束。

## 隐私与安全

- **别人的启动脚本和环境变量不落地**：`sco acp jobs list/describe` 返回的原始记录里有每个人的 `startup_script`、`env`、`mount` 等字段。
  程序在 `model.normalize_job` 里按白名单只取需要的字段（任务名、成员、集群、规格、卡数、状态和时间等），其余字段当场丢弃，
  不会写进数据库、快照、日志或导出文件。日志里也不记录 `sco` 的原始输出。
- **只在本机**：服务只绑定 `127.0.0.1`，并且只接受 Host 头为 `127.0.0.1:<端口>` 或 `localhost:<端口>` 的请求。
  页面不加载任何外部资源，程序除了调用你本机的 `sco` 外不发任何网络请求，没有统计或上报。
- **本地令牌**：每次启动生成一个随机令牌，在这次运行结束（退出或重启后端）之前一直有效。
  打开带 `?t=<令牌>` 的链接后，页面把令牌存进浏览器的本地存储（只对这个地址和端口可见），并把它从地址栏去掉。
  浏览器同时得到一个 HttpOnly、SameSite=Strict 的 cookie，名字里带端口号，值是另一个随机数而不是令牌，只能用来打开页面和读取数据。
  所有 API 都要令牌或这个 cookie（`/api/health` 除外），所有 POST 请求（保存设置、立即刷新等）必须带 `X-SCPanel-Token` 请求头。
  响应带严格的内容安全策略（CSP）。
- **sco 路径**：在设置页只能把 sco 路径改成空值（自动查找），或者改成文件名是 `sco`、属于你自己或 root、其他用户不能修改的可执行文件。
  这样即使令牌泄露，别人也不能借面板运行任意程序。确实要用别的路径时，请退出面板后直接编辑 `config.json`。
- **其他成员的信息**：成员页、任务列表、CCI 页，以及活跃任务、近期任务和成员的导出里，会出现同一工作空间其他成员的账号名、任务名、显示名和镜像，
  这些信息本来就能通过 `sco` 看到。关掉 `show_other_users` 只会让“成员”页和成员导出只显示你自己，
  活跃任务和近期任务的导出总会包含所有人。分享导出文件或截图前请自行检查。
- 任务详情里的 worker IP 只在打开详情时现取，不保存。

## 已知限制

- **看不到集群的空闲卡数**。成员账号通过 CLI 拿不到集群总容量或剩余卡数，面板里的“排队卡数”是本工作空间排队任务请求的卡数，
  不等于集群缺多少卡；其他工作空间的任务也看不到。
- **排队预计来自近期历史**。“1 卡闲时预计”是近 6 小时在该集群开跑的 1 卡闲时任务排队时长的中位数，样本少于 3 个时不估计。
  它无法预测之后别人的提交和闲时资源的回收，只能参考。
- **AFS 用量精度只有 0.1 TB**（`sco` 就是这样显示的）。增速用最近 7 天的样本做线性拟合，至少要有 6 小时的数据；
  用量增长很慢时，“几天写满”的估计误差很大。
- **“可能被回收”是推断**：闲时任务开跑后变成失败就会这样标注，可能是资源被回收，也可能是程序本身出错，请结合日志判断。
- **统计只覆盖本机有记录的时间段**。第一次启动只回填最近 max(24, `history_hours`) + 24 小时提交的任务。
  回填还没完成或失败时，顶栏状态灯显示“回填中”或“回填失败”，受影响的数字会标注“还不完整”；
  选的时间范围（例如排队分析的 7 天）早于本机最早的完整记录时，页面会提示数字可能偏小。
- 面板关闭期间发生的状态变化不会补发通知，重新打开后第一轮只建立基线。电脑休眠或 `sco` 长时间连不上也类似：
  超过 1 小时（且超过 10 个轮询间隔）没有成功取到活跃任务时，恢复后的第一轮重新建立基线，这段时间里的变化不逐条通知。
  只有新任务列表出错、活跃任务照常取到时，通知不受影响。
- 新任务列表超过同样的时长没有同步成功时（面板关着、电脑休眠，或者这个列表一直出错），面板不从旧位置一口气追，
  而是在后台重新回填最近 max(24, `history_hours`) + 24 小时的任务，增量同步从当前时间接着取。
- 任务被删除后，同一个任务名可以再次使用。面板按任务名和 `uid` 区分每一次运行，所以“近期结束”里可能出现两条同名的记录。
  `sco` 按名字只能查到最新的一次运行，所以打开较早那次的详情时，页面显示本机记录的信息，并可以切换到最新一次运行。
- 每轮最多查询 40 个刚离开活跃列表的任务的终态（我的任务优先），其余的留到下一轮。
- 系统通知：macOS 用系统通知（直接运行 `python3 -m scpanel` 时通知以“脚本编辑器”的名义出现）；Linux 需要 `notify-send`；Windows 不发通知，只记录在事件页。
- macOS 应用需要 macOS 13 或更新版本，只能本机构建（ad-hoc 签名、未公证），每次启动使用随机端口。
  页面里的主题、图表范围等偏好保存在 `config.json` 的 `ui` 里，换端口或重启后都会保留。
- 每个打开面板的人都会按自己的轮询间隔调用 `sco`。请不要把 `poll_seconds` 调得太小，一般 30 秒足够。

更多问题和排错见 [docs/faq.md](docs/faq.md)。接口和实现细节见 [docs/api.md](docs/api.md) 和 [docs/architecture.md](docs/architecture.md)。

## 参与开发

欢迎提 issue 和 pull request。几条约定：

- 后端只用 Python 3.9 标准库，前端是不需要构建的原生 HTML/CSS/JS，不引入第三方库或 CDN。
- 提交前运行 `make test`（即 `python3 -m unittest discover -s tests`）。CI 会在 Ubuntu 上用 Python 3.9 和 3.12 跑测试，
  在 macOS 上用系统自带的 `/usr/bin/python3` 再跑一遍，并构建应用。
- 页面的最小宽度（`style.css` 里 `body` 的 `min-width: 880px`）要和 macOS 窗口的最小宽度（`main.swift` 里的 `kMinContentSize`）一致，改一处时另一处也要改。
- **仓库里不能出现任何真实标识**：真实的工作空间名、账号名、UUID、集群名、IP。测试只用 `tests/fixtures/` 里已脱敏的样本
  （集群叫 `gpu-cluster-a` 之类，账号叫 `L900000001` 之类，工作空间叫 `demo-ws`）；新增样本前请先脱敏。截图只用演示模式。
- 新的 `sco` 调用必须是只读命令，加进 `sco.py` 的 `ALLOWED_COMMANDS` 并补测试。
- 原始任务记录里的新字段只能通过 `model.normalize_job` 的白名单引入，不要把原始记录存起来或传给前端。

## 许可证

代码采用 [MIT](LICENSE) 许可。

应用图标、菜单栏图标和网页图标使用深圳河套学院的标识（`macos/assets/slai-emblem.png`，取自学院官网）。标识的权利归深圳河套学院所有，不在 MIT 许可范围内；本项目不是学院官方产品。如果要把代码用于与学院无关的项目，请换掉这个标识。

---

## English summary

**SLAI Compute Panel** is an unofficial, community-maintained, read-only dashboard for members of SLAI who run jobs on the SenseCore platform.
It is not affiliated with or endorsed by SenseTime, SenseCore or SLAI.

It calls the official `sco` command line tool that you have installed and initialised yourself (`sco init` with your own AccessKey;
installer: <https://sco.sensecore.cn/registry/install.sh>) and shows, in real time: running, starting and queued jobs and GPUs
for the whole workspace and for you, split by cluster and by quota type (RESERVED / SPOT); queue-time statistics and a
"how long would a 1-GPU spot job wait now" estimate; per-member usage; CCI apps; AFS quota usage; and events with desktop notifications.

- macOS app (menu bar + window): `git clone https://github.com/Beiciccc/slai-sensecore-panel.git && cd slai-sensecore-panel && ./macos/install.sh --open`
- Anywhere with Python 3.9+ (standard library only): `python3 -m scpanel` opens the panel in your browser.
- Try it without an account: `python3 -m scpanel serve --demo`. Terminal view: `python3 -m scpanel top`.

Only an allowlist of read-only `sco` commands can run (`acp jobs list/describe/get-workers`, `cci apps list`, `afs dir-quota list`, `version`).
Other users' startup scripts, environment variables and mounts are dropped when a job record is first parsed and are never stored or served.
The server binds to 127.0.0.1, checks the Host header and requires a token that is new on every launch. The code is licensed under MIT.
The icons use the emblem of the Shenzhen Loop Area Institute (`macos/assets/slai-emblem.png`, taken from the institute's website); the emblem belongs to the institute and is not covered by the MIT license. Replace it if you reuse the code elsewhere.
