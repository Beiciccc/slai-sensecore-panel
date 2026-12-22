# SLAI 算力面板（slai-sensecore-panel）

装在自己电脑上的实时算力看板，给在商汤大装置 SenseCore 上跑实验的深圳河套学院（SLAI）同学用。
它通过本机已经配置好的官方命令行 `sco`，**只读地**拉取工作空间里的任务、CCI 容器和 AFS 用量
（打开对象存储扫描后，还会用 S3 接口只读地统计你指定的桶），把每张卡画成一格，并回答几件平台不直接说的事：

- 哪些卡占着，却没在算
- 下一个任务交到哪个集群，更快跑完
- 在排队的请求，大约几点开跑
- 闲时卡什么时候被成批收回，之后有没有再跑起来
- AFS 按现在的速度，哪天写满

macOS、Windows、Linux 都能用：macOS 有菜单栏应用（本机构建），Windows 有安装包和便携版，
Linux 有预编译包和源码安装脚本；装了 Python 3.9 的任何系统也可以直接在浏览器里用。

> **非官方声明**：本项目是社区自发维护的非官方工具，与商汤科技（SenseTime）、商汤大装置 SenseCore、
> 深圳河套学院（SLAI）均没有隶属、合作或背书关系。文中提到的名称只用于说明用途。
> 本工具只读取你自己账号本来就能通过 `sco` 看到的信息，不提供、也不绕过任何权限。

![总览页（演示数据）](docs/img/overview.png)

## 怎么看图

每一页都用同样的几个记号，按 `?` 随时能翻到：

| 样子 | 意思 |
|---|---|
| 玫红色的格子 | 在算的卡，一格一张。深色主题里越亮越忙，浅色主题里越深越忙。别的东西都不用这个颜色 |
| 暗格里有圆圈，或者两条竖线 | 没在算：什么都没加载，或者占着显存不动 |
| 空心的框 | 在排队的请求 |
| 斜线 | 还没发生，是估计 |
| 红色小旗，旁边写着 B −19 | 回收潮：集群 B 在几分钟里收回了我的 19 张闲时卡 |
| 小色块 | 项目。同一个项目在每一页都是同一个颜色 |

## 功能

侧栏分三组：“我的”只看自己，“工作空间”看所有人，“资源”看存储、记录和设置。

### 我的

- **总览**：在用几张卡，几张在算，几张没在算，按项目和集群排在一块芯片上。两侧是在排队的请求和大约几点开跑。
  下面写着每个集群现在要等多久、开跑以后一般能留多久，以及下一个任务交到哪边。
  再往下是近 24 小时的用卡曲线、需要留意的事（点“知道了”就收起来，变严重了会再出现），和从上次看到现在的进出。
- **显卡**：每张卡一格，可以换着看利用率、显存、温度和功率，按项目或按集群排。每一格下面挂着它最近 6 小时到 3 天的过程。
  点一张卡，看它的曲线、和自己别的卡比在什么位置、照以往的记录还能留多久。
- **时间线**：每次运行是一条线，被收回的地方有红色记号，回收潮贯穿整张图。可以缩放、拖动，只看一个项目或一种结果。
- **用量**：每天的卡时堆成格子，在算的亮，没用上的暗，哪天、哪个项目没用上一眼就能看出。
  还有按月的日历，和可以复制成 Markdown 的周报（上周、本月或任意一段）。
- **任务**：近 14 天的每个任务名一行，历次运行排在同一条时间轴上，反复被收回的名字会点出来。可以筛选、排序、选几个一起比较、导出。
  点开一次运行，能看到它的经过、每张卡的读数、同名的历次运行和**实时日志**。
  日志上方直接写出走到第几步、大约还要多久，以及 loss、学习率、吞吐等指标的走势，不用改训练代码，也不用另接工具。
- **卡池**：几个项目的调度器共用一批卡时才出现，看谁的卡正在跑谁的任务，标准卡和调试卡轮到了谁。

### 工作空间

- **集群**：每个集群现在要等多久，多少卡在用，哪些是我的，哪些在别人手里，队伍有多长，近几天什么时候涨、什么时候被收回。
- **抢卡**：写上“这个活要跑多久”，页面直接回答交到哪个集群、平均多久跑完、几成能一次跑完。
  旁边是自己的请求大约几点开跑，下面是近 3 天的开跑和回收，以及一天里几点交最快。
- **回放**：把时间拖回近 7 天的任意一刻，看当时的卡在谁手里，之后一小时发生了什么。可以按几种速度播放，一次回收潮从头看到尾，也可以拿两个时刻对比。
- **成员**：每个人用了多少卡时，现在占着多少张，什么时候多什么时候少，自己那一行最醒目。可以在设置里关掉其他成员。
- **CCI**：谁开着容器，占着几张卡或几份 MIG、多少核和内存，开了多久。自己的排在最前，带着启动或停止它的命令。

### 资源

- **存储**：AFS 按现在的速度哪天写满，这几天写进了多少。对象存储按桶和文件夹拆开（可选，默认关闭），见下文“AOSS 对象存储”。
- **事件**：一小时一行，上半截开跑，下半截结束；旁边用一句话说清这一小时的要紧事，比如回收潮、失败、等得太久。可以往回看 14 天，按任务名或消息搜。
- **设置**：按任务名的开头把任务归到项目，改项目的名字和颜色，保存以前就能看到每个任务会归到哪里；还有采集、采样、通知、外观、自检和导出。

### 每一页都能

- 按 `⌘K`（Windows 和 Linux 上是 `Ctrl K`）搜任务、页面、名词和操作；按 `?` 看记号、名词和快捷键；按 `Esc` 撤掉上一个选择。
- 点“…”把图换成表格，导出 CSV，复制或存成图片。
- 按 `⌘P`（Windows 和 Linux 上是 `Ctrl P`）把整页打印出来或存成 PDF，深色主题下也印成浅色。
- 用深色或浅色主题。挂在显示器上时按 `F` 换成**大屏**，它在现在、过去一天和接下来三幕之间自己翻；
  macOS 上点菜单栏图标会弹出一个**小窗**，几秒看完现状。

### 其他

- **系统通知**：回收潮、卡空着、排队过久、标准卡空着、AFS 快满、数据源连续出错等，按类型开关；事件页始终记录。
- **菜单栏和托盘**：macOS 应用常驻菜单栏，显示我在跑和在排队的卡（没填账号名时显示所有人的，菜单里会注明），有要紧事时带警告符号。
  Windows 和 Linux 应用常驻系统托盘，菜单相同；Windows 托盘图标旁不能显示文字，数字在鼠标悬停提示里。
- **显卡采样会对你自己的在跑任务执行只读 exec**：在容器里运行一条固定的 nvidia-smi 查询，读完就退出。默认每 5 分钟一轮、
  同时最多 3 个、每轮最多 64 个，“立即采样”至少隔 60 秒；都可以在设置里调整或关闭。Windows 上暂不支持（见“已知限制”）。
- **终端模式**：`python3 -m scpanel top` 在终端里实时刷新摘要，适合 SSH。
- **导出**：在跑和在排队的任务、近期任务、成员、集群可导出 CSV 或 JSON。
- **演示模式**：不需要 sco 和账号，用合成数据体验全部功能。

## 截图

以下截图全部来自演示模式的合成数据。

| 显卡 | 任务 |
|---|---|
| ![显卡](docs/img/wall.png) | ![任务](docs/img/jobs.png) |

| 抢卡 | 一个任务的日志 |
|---|---|
| ![抢卡](docs/img/spot.png) | ![日志](docs/img/log.png) |

| 时间线 | 用量 |
|---|---|
| ![时间线](docs/img/timeline.png) | ![用量](docs/img/usage.png) |

| 只有几张卡时 | 浅色主题 |
|---|---|
| ![只有几张卡时](docs/img/few.png) | ![浅色主题](docs/img/overview-light.png) |

## 准备工作

1. **Python 3.9 或更新版本**，只用标准库，不需要 `pip install` 任何东西。
   macOS 上安装 Xcode 命令行工具（`xcode-select --install`）后自带 `/usr/bin/python3`；Linux 发行版一般自带 `python3`。
   Windows 安装包、Windows 便携版和 Linux 预编译包自带运行环境，用它们就不需要另装 Python。
2. **官方命令行 `sco`，并用你自己的 AccessKey 完成初始化。**
   - 安装方式以大装置官方文档为准。官方安装脚本是 <https://sco.sensecore.cn/registry/install.sh>（macOS、Linux）
     和 <https://sco.sensecore.cn/registry/install.ps1>（Windows），建议下载后先查看内容再运行。
     Windows 默认不允许直接运行下载来的 PowerShell 脚本，看过以后在它所在的文件夹里运行
     `powershell -ExecutionPolicy Bypass -File .\install.ps1`（PowerShell 和命令提示符里都能用）。
     安装后可执行文件默认在 `~/.sco/bin/sco`，Windows 上是 `%USERPROFILE%\.sco\bin\sco.exe`
     （设置了 `SCO_HOME` 时在 `%SCO_HOME%\bin`，设置了 `HOME` 时在 `%HOME%\.sco\bin`）。
     Windows 的安装脚本不会改 `PATH`，结束时只提示“Next: Run sco init”，并在 `PATH` 里没有这个 `bin` 文件夹时提示你自己加上。
     没加之前，在终端里请用完整路径运行 sco。面板不依赖 `PATH`，会自己找到它。
   - 请**自己**在终端运行 `sco init`（或 `~/.sco/bin/sco init`），按提示填入你在大装置控制台创建的 AccessKey。
     Windows 上用完整路径：PowerShell 里是 `& "$env:USERPROFILE\.sco\bin\sco.exe" init`，
     命令提示符（cmd）里是 `"%USERPROFILE%\.sco\bin\sco.exe" init`。本工具不会替你初始化，也不会读取或保存 sco 的凭据。
     （可选的 AOSS 扫描用的是另一份 AccessKey，由你自己用 `aoss-key` 命令写进数据目录，见下文“AOSS 对象存储”。）
   - 用 `sco version` 和 `sco acp jobs list --workspace-name=<你的工作空间> --page-size=1` 确认能用。
     Windows 上同样把 `sco` 换成上面的完整路径。
   - “存储”页的 AFS 用量要用到 sco 的 afs 组件。没有数字时，在终端里运行一次 `sco components install afs`。没装它，其他页照常。
3. 知道你的**工作空间名称**（控制台里的 workspace name）和**账号名**（子账号用户名，用来区分“我的”任务）。
4. 构建 macOS 应用还需要 macOS 13 或更新版本，以及 Xcode 命令行工具（提供 `swiftc`、`iconutil`、`codesign`）。
   建议使用 Xcode 15 或更新版本的命令行工具（需要 macOS 13.5 或更新版本），更早的版本没有经过测试。
   自己构建 Windows 或 Linux 包的要求见“参与开发”。

## 安装 macOS 应用

```bash
git clone https://github.com/Beiciccc/slai-sensecore-panel.git
cd slai-sensecore-panel
./macos/install.sh --open
```

`install.sh` 会先构建 `dist/SLAI Panel.app`，再只替换 `~/Applications/SLAI Panel.app`，不需要 sudo，不会动同目录的其他应用。
应用在访达和启动台里显示为“SLAI 算力面板”。第一次打开是“开始使用”：先确认找到了 sco，再填写工作空间和账号，点“开始”。十几秒后第一轮数据就到，
同一页上会写明读到了多少个任务、其中多少个是你的；更早的任务在后台接着取。点“进入总览”开始用。

- 本机构建的应用是临时（ad-hoc）签名、没有公证，但也没有隔离标记，一般可以直接打开。
  如果系统提示无法验证开发者，先关掉提示，再到“系统设置 → 隐私与安全性”，在页面下方点“仍要打开”。
  在 macOS 13 和 14 上也可以按住 Control 点按应用，选“打开”；macOS 15 起这个办法已经无效。
- 系统询问是否允许通知时选“允许”。
- 开机自动启动：点菜单栏图标，勾选“开机自动启动”。
- 关掉窗口不会退出，应用留在菜单栏；要退出请在菜单栏菜单里选“退出 SLAI 算力面板”。
- 更新：先退出应用，然后 `git pull && ./macos/install.sh`。你自己的应用副本（包括演示副本）还在运行时，脚本会拒绝安装。
  如果新版本改了数据库格式，第一次启动时会自动升级，已有的任务记录、历史样本和事件都保留。
- 只构建不安装：`./macos/build.sh` 或 `make app`，结果在 `dist/`。

应用本身只是一个外壳：它用系统里的 `python3` 启动包内的后端（`python3 -m scpanel serve`），
在窗口里显示面板，菜单栏每 10 秒刷新一次摘要，每 15 秒问一次有没有要发的系统通知（发哪些、怎么合并，由后端按设置决定）。

## 安装 Windows 应用

适用于 64 位的 Windows 10 和 Windows 11。应用自带运行环境，不需要另装 Python。

1. 先按“准备工作”装好 `sco`，并自己运行一次 `sco init`。
2. 到 [Releases](https://github.com/Beiciccc/slai-sensecore-panel/releases) 下载其中一个：
   - `SLAI-Panel-Setup-<版本>-x64.exe`：安装包。只装给当前用户，不需要管理员权限，装到 `%LOCALAPPDATA%\Programs\SLAI Panel`，
     开始菜单里显示为“SLAI 算力面板”。安装时可以选择创建桌面快捷方式和开机自动启动（默认都不勾），装完可以立即运行。
   - `SLAI-Panel-<版本>-windows-x64.zip`：便携版。解压到任意文件夹，运行里面的 `SLAI Panel.exe`。
3. 安装包和程序都没有代码签名。第一次运行时如果出现“Windows 已保护你的电脑”（SmartScreen），
   先确认文件是从本项目的 Releases 页面下载的，再点“更多信息”，然后点“仍要运行”。

第一次打开时，任务栏右侧的通知区域会出现托盘图标，同时打开面板窗口，里面是“开始使用”，步骤和 macOS 应用相同。

下文的路径按 Windows 的习惯写成 `%LOCALAPPDATA%\…`，这是命令提示符（cmd）的写法；在 PowerShell 里要写成 `$env:LOCALAPPDATA\…`。

- **面板窗口**：借用 Edge 的应用模式打开（没有 Edge 时依次找 Chrome、Brave，都没有就在默认浏览器里开一个标签页）。
  窗口用数据目录里单独的浏览器配置（`webview` 文件夹），不会碰你自己浏览器的登录、历史和扩展。
  关掉窗口不会退出，应用留在托盘里。点托盘图标或再从开始菜单打开时，应用这次运行中打开、现在还开着的面板窗口会被调到前面；
  没有这样的窗口（例如应用退出后又重新打开过，或者后端换了端口）就开一个新窗口。
  标题里带“SLAI 算力面板”的普通浏览器窗口（例如 Releases 页面）和另一份副本（例如演示副本）的窗口都不会被调出来。
- **托盘图标**：鼠标停在图标上可以看到我的和所有人的在跑、在排队的任务和卡；有事要留意或出错时图标会变。
  左键单击打开面板；右键单击弹出菜单：状态信息、打开面板、立即刷新、在浏览器中打开、开机自动启动、重启后端、退出 SLAI 算力面板。
  Windows 11 默认把新图标收在任务栏的“^”里，可以把它拖到任务栏上常驻。
- **通知**：我的任务开跑、结束、失败等事件以系统通知弹出，点通知打开面板。两秒内来的事件超过 4 条时，
  只显示前 3 条，其余合并成一条“另有 N 条新事件”。没有弹出时，检查系统设置里的通知开关和“请勿打扰”是否打开。
- **开机自动启动**：在托盘菜单里勾选，或者安装时勾选。它写在当前用户的启动项
  `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` 里，值名是 `SLAI Panel`，登录后在后台启动、不开窗口。
  值是 `"<程序目录>\SLAI Panel.exe" --background`（用了非默认的数据目录时后面再加 `--data-dir`），
  托盘菜单和安装程序写的完全相同；用命令行程序 `scpanel.exe app --autostart on` 开启时，写的也是同目录的 `SLAI Panel.exe`。
- **数据目录**：`%LOCALAPPDATA%\SCPanel`，里面是设置、数据库和日志。0.1.0 版在 Windows 上用 `%APPDATA%\SCPanel`，
  新版本不会自动搬过来；要沿用原来的设置，先退出面板，再把旧目录里的 `config.json` 复制过来。
- **命令行**：程序目录里的 `scpanel.exe` 与 `python -m scpanel` 用法相同。它不在 `PATH` 里，要用完整路径运行，
  例如在 PowerShell 里运行 `& "$env:LOCALAPPDATA\Programs\SLAI Panel\scpanel.exe" doctor`
  （命令提示符里是 `"%LOCALAPPDATA%\Programs\SLAI Panel\scpanel.exe" doctor`）。同样的路径加上 `app --quit` 让正在运行的应用退出。
- **更新**：直接运行新版本的安装包，设置和数据都保留。应用还在运行时，安装程序会提示先退出。
  安装程序里的“桌面快捷方式”和“开机自动启动”每次都默认不勾，升级和静默安装也一样。
  不勾时保留你现在的设置（包括在托盘菜单里关掉的开机自启），勾上“开机自动启动”就会把它打开。
  便携版先在托盘菜单里退出，再用新的文件夹替换旧的。
- **卸载**：在系统设置的“应用”里卸载“SLAI 算力面板”。卸载会删除程序、快捷方式和指向这个安装目录的开机启动项，
  数据目录 `%LOCALAPPDATA%\SCPanel` 保留，不需要了可以手动删除。便携版先在托盘菜单里关掉“开机自动启动”并退出，再删除文件夹。

也可以从源码运行：装好 Python 3.9 或更新版本后，在仓库根目录运行 `py -m scpanel app`。
这样开启的开机自动启动用同目录的 `pythonw.exe` 启动，不会弹出命令行窗口。

## 安装 Linux 应用

有两种装法，都只装给当前用户，不需要 sudo。

- **预编译包**：到 [Releases](https://github.com/Beiciccc/slai-sensecore-panel/releases) 下载
  `slai-panel-<版本>-linux-x86_64.tar.gz`。它自带运行环境，需要 x86_64 和 glibc 2.31 或更新（Debian 11、Ubuntu 20.04 及以后）。
  预编译包里没有 PyGObject，所以**没有托盘图标**，其他功能相同（见下文“没有托盘图标时”）。

  ```bash
  tar -xzf slai-panel-<版本>-linux-x86_64.tar.gz
  cd slai-panel-<版本>
  ./install.sh --open
  ```

- **从源码安装**：用系统自带的 Python 3.9 或更新版本，能显示托盘图标。

  ```bash
  git clone https://github.com/Beiciccc/slai-sensecore-panel.git
  cd slai-sensecore-panel
  sh packaging/linux/install.sh --open
  ```

  脚本优先用 `/usr/bin/python3`（发行版的 `python3-gi` 是给它装的），把 `scpanel/` 复制到 `~/.local/share/slai-panel/lib/`。
  启动命令只从这个目录加载程序，不受当前目录和 `PYTHONPATH` 影响；`--open` 和更新后的重新启动也都从家目录启动应用。
  所以装完以后仓库可以删掉，正在运行的那份也不受影响。

两种装法都会写入启动命令 `~/.local/bin/slai-panel`、程序文件 `~/.local/share/slai-panel/`、
应用菜单项 `~/.local/share/applications/slai-panel.desktop` 和图标（设置了 `XDG_DATA_HOME` 时用它代替 `~/.local/share`）。
`~/.local/bin` 不在 `PATH` 里时，脚本会提示怎么加。`--open` 表示装完立即打开。

**托盘图标**需要 PyGObject 和 AppIndicator 库，源码安装时检测不到会提示：

- Debian、Ubuntu：`sudo apt install python3-gi gir1.2-ayatanaappindicator3-0.1`
- Fedora：`sudo dnf install python3-gobject libayatana-appindicator-gtk3`
- GNOME 还需要启用 AppIndicator 扩展（Ubuntu 默认已启用）；KDE Plasma 自带这类托盘支持。

使用：

- 从应用菜单打开“SLAI 算力面板”，或在终端运行 `slai-panel`（不带参数等同于 `slai-panel app`）。第一次打开是“开始使用”，步骤和 macOS 应用相同。
- **面板窗口**：借用 Chrome、Chromium、Edge 或 Brave 的应用模式打开（按这个顺序找，也认 Snap 和 Flatpak 版），
  都没有就用默认浏览器。窗口一般用数据目录里单独的浏览器配置；Snap 和 Flatpak 版浏览器不能用这个目录，
  窗口会和你平时用的那份浏览器共用配置。Linux 上没法把已经打开的窗口调到前面，每次“打开面板”都会开一个新窗口。
- **托盘图标**：菜单和 Windows 相同；有的桌面（例如 GNOME 的 AppIndicator 扩展）会在图标旁显示 `▶3 ⏳1` 这样的数字。
  中键单击图标打开面板。
- **通知**：用 `notify-send`（`libnotify-bin` 包），没有时用 libnotify；合并规则和 Windows 相同。
- **没有托盘图标时**（预编译包、没装托盘库、桌面不支持托盘或者没有图形界面），应用在后台运行，通知照常发。
  再次从应用菜单打开或运行 `slai-panel` 会打开面板；退出用应用菜单项右键菜单里的“退出”，或运行 `slai-panel app --quit`；
  开机自动启动用 `slai-panel app --autostart on` 打开，`off` 关闭。
- **开机自动启动**：写在 `~/.config/autostart/slai-panel.desktop`（设置了 `XDG_CONFIG_HOME` 时在它下面），登录后在后台启动、不开窗口。
  源码安装的启动项运行启动命令 `~/.local/bin/slai-panel app --background`，预编译包运行 `~/.local/share/slai-panel/bundle/slai-panel --background`。
  这两个路径更新后都不变。
- **命令行**：`slai-panel doctor`、`slai-panel top`、`slai-panel snapshot` 等与 `python3 -m scpanel` 的同名命令相同。
- **数据目录**：`~/.local/share/scpanel`（设置了 `XDG_DATA_HOME` 时是 `$XDG_DATA_HOME/scpanel`）。
- **更新**：用新版本再运行一次 `install.sh`（源码安装先 `git pull`，预编译包解压新版本）。
  脚本先在暂存目录里试运行新版本。试运行失败（例如预编译包遇到太旧的 glibc）就直接退出，原来的安装和正在运行的应用都不动。
  试运行通过后，正在运行的应用先退出，装完在后台重新启动。
  已有的开机自动启动项保持原样，包括你在桌面环境的设置里关掉的状态和其中的 `--data-dir`；
  以下两种情况才按新的安装重写，原来的 `--data-dir` 照旧保留：它启动的程序已经不存在（例如从预编译包换成了源码安装），
  或者它是从仓库直接运行时开启的（`python3 -m scpanel`），这时会改成指向安装好的程序，之后仓库可以删。
- **卸载**：`sh ~/.local/share/slai-panel/install.sh --uninstall`。会删除程序、启动命令、菜单项、图标和开机启动项，数据目录保留。

## 在任意系统上运行（浏览器）

不想装桌面应用，也可以在仓库根目录直接运行（Windows 上把 `python3` 换成 `py`）：

```bash
python3 -m scpanel            # 等同于 python3 -m scpanel serve
```

它会在 `127.0.0.1:8765` 启动本地服务（这个默认端口被占用时自动换一个随机端口，并在终端提示），
再用默认浏览器打开面板。终端里会打印带令牌的链接。按 Ctrl-C 退出，关掉这个终端也会退出（用 `nohup` 启动的除外）。
交给浏览器的链接里不是令牌，而是只能用一次的启动码（见“隐私与安全”）。
令牌每次启动重新生成，在这次运行结束之前一直有效，请不要把链接发给别人。常用参数：

| 命令 | 作用 |
|---|---|
| `python3 -m scpanel serve [--port N] [--no-browser] [--demo] [--data-dir DIR]` | 启动本地面板（默认命令） |
| `python3 -m scpanel app [--background] [--quit] [--autostart on\|off\|refresh] [--demo]` | Windows、Linux 桌面应用：托盘图标和面板窗口（见上文） |
| `python3 -m scpanel doctor` | 自检，打印中文结果；有必需项未通过时退出码为 1（新账号还没有任务之类的提示项不算） |
| `python3 -m scpanel top [--demo]` | 终端实时摘要（画面每 2 秒重绘，数据按轮询间隔更新，Ctrl-C 退出） |
| `python3 -m scpanel snapshot [--json] [--demo]` | 采集一轮并打印（文字摘要或完整 JSON 快照） |
| `python3 -m scpanel report [--days N] [--month 2026-11] [--from 日期 --to 日期] [--demo]` | 采集一轮并打印算力小结，Markdown 格式，可以直接贴进消息或文档。默认是最近 7 天，也可以是最近 N 天（最多 400）、一个月，或者两个日期之间，例如 `--from 2026-12-14 --to 2026-12-20`。三种只能用一种，写了两种时报错，退出码是 2 |
| `python3 -m scpanel aoss-key [--profile NAME] [--file PATH] [--data-dir DIR]` | 写入 AOSS 的 AccessKey（输入时不显示，见下文“AOSS 对象存储”） |
| `python3 -m scpanel version` | 打印版本 |

`--port 0` 表示随机端口。用 `--port N` 指定的端口被占用时不会换端口，面板会提示“端口 N 已被占用”并以退出码 1 结束
（Windows 上端口落在系统保留的范围里时，提示是“已被占用或被系统保留”）。
`--announce` 是给 macOS 外壳用的（就绪后在标准输出打印一行 JSON）。
`app --autostart refresh` 是给 Linux 的 `install.sh` 更新时用的：开机自动启动项不存在或已被关掉时什么都不改；它启动的程序已经不存在，或者它是从仓库直接运行时开启的（`python3 -m scpanel`），才按当前的安装重写，并保留原来的 `--data-dir`；其余情况不改。命令行上给的 `--data-dir` 对它不起作用。Windows 安装包不调用它：如果你在 Windows 上先从仓库运行过并开了自启，装好以后在托盘菜单里把“开机自动启动”关掉再打开一次，自启项就会指向安装好的程序。
仓库里的 `Makefile` 提供了同样的快捷方式：`make run`、`make demo`、`make top`、`make doctor`、`make test`、`make app`、`make install`、`make clean`。

## 演示模式

```bash
python3 -m scpanel serve --demo      # 或 make demo
python3 -m scpanel top --demo
```

演示模式不调用真实的 `sco`，而是模拟一个工作空间（12 个成员、4 个集群，任务提交、排队、开跑、跑完或被收回，
十几个 CCI 容器，AFS 用量缓慢增长），并输出与真实 `sco` 完全同格式的文本，所以所有解析和统计代码都会真实运行。
显卡读数、任务日志和卡池也是模拟的。第一次打开时要先补上过去两周的运行记录，会多等一两秒。
演示数据存放在数据目录下的 `demo/` 子目录，与真实数据互不影响。页名旁边有“演示数据”标记，页面标题末尾也带“（演示数据）”。

macOS 应用也可以用演示数据启动（从终端直接运行应用里的可执行文件，环境变量才会生效）：

```bash
SCPANEL_DEMO=1 "$HOME/Applications/SLAI Panel.app/Contents/MacOS/SLAIPanel"
```

演示副本用自己的数据目录和随机端口，可以和正在运行的正式副本同时运行，各有一个菜单栏图标；
它的窗口标题、菜单栏提示和菜单第一行都标有“演示数据”。用完请在演示副本自己的菜单栏菜单里选“退出 SLAI 算力面板”。
注意：只有演示副本在运行时，从访达或用 `open` 打开应用，系统会把这个演示副本调到前台，而不是启动正式副本，
所以要先退出演示副本，再正常打开应用。

Windows 和 Linux 应用加 `--demo` 启动演示副本。Windows 上在 PowerShell 里运行
`& "$env:LOCALAPPDATA\Programs\SLAI Panel\SLAI Panel.exe" --demo`，Linux 上运行 `slai-panel app --demo`，
从源码运行时是 `python3 -m scpanel app --demo`。它同样用自己的数据目录和随机端口，可以和正式副本同时运行；
窗口标题、托盘提示和菜单第一行标有“演示数据”，也不能设置开机自动启动。演示里发生的事不发系统通知，只有设置页的“发一条试试”会弹出来。
用完在它自己的托盘菜单里选“退出 SLAI 算力面板”，或者运行 `& "$env:LOCALAPPDATA\Programs\SLAI Panel\scpanel.exe" app --demo --quit`
（Linux 上是 `slai-panel app --demo --quit`）。

## 终端模式

`python3 -m scpanel top` 在终端里显示与面板相同的数据：所有人和我的在跑、在排队的数、标准卡占用、
我的节点构成（例如 `1 张×5  8 张×2`）和显卡利用率、各集群表和我的项目表（在跑和在排队都写成“张/个”）、我的活跃任务（只用 MIG 的任务显示为 `MIG×N`）、当前告警和各数据源状态。适合在 SSH 会话里看。
`python3 -m scpanel report` 打印最近几天、一个月或两个日期之间的算力小结：总共用了多少卡时、和上一段时间比、平均利用率和没用上的卡时、每个项目的用量、回收潮、各集群对比。里面有你的项目名和集群名，没有账号名。
如果想在远程机器上跑网页面板，可以在远程运行 `python3 -m scpanel serve --no-browser --port 8765`，
再在本地用 `ssh -L 8765:127.0.0.1:8765 <主机>` 转发端口，然后打开远程终端里打印的链接
（本地和远程用**同一个端口号**，因为服务只接受 `127.0.0.1:<端口>` 或 `localhost:<端口>` 的 Host 头）。
如果这个端口在远程已经被占用（例如别人也在同一台服务器上用 8765），面板会报错退出而不会悄悄换端口，请两边一起换一个端口号。
多人共用的服务器上，其他用户也能连到这台机器的 `127.0.0.1`，令牌是唯一的保护，不要把带令牌的链接发给别人。

## AOSS 对象存储

AOSS 是大装置的对象存储，兼容 S3 接口。`sco` 没有查看 AOSS 用量的命令，所以面板直接用 S3 的 ListObjectsV2 接口逐页列出桶里的对象
（每页 1000 个，请求用 AWS Signature V4 签名），把大小按桶和顶层文件夹加起来。它只读：只发 GET 列举请求，不上传、不删除、不改任何东西。
这项功能默认关闭，不打开时面板和以前完全一样，也不会发出任何 AOSS 请求。

**打开步骤**

1. 在终端运行下面的命令，按提示输入 AOSS 的 AccessKey ID 和 Secret（输入时屏幕上不显示）。从源码运行时要先进入仓库根目录：

   ```bash
   python3 -m scpanel aoss-key            # 可加 --profile <名字>、--file <路径>、--data-dir <目录>
   ```

   Windows 上从源码运行时把 `python3` 换成 `py`；Windows 安装版用 `& "$env:LOCALAPPDATA\Programs\SLAI Panel\scpanel.exe" aoss-key`，
   便携版在解压目录里运行 `.\scpanel.exe aoss-key`；Linux 安装版用 `slai-panel aoss-key`；macOS 应用的用户在仓库根目录运行上面的命令即可。
   打开 AOSS 后，“存储”页会直接显示这台电脑上该用的完整命令（面板用的不是默认数据目录时，命令里会带上 `--data-dir`）。
   命令把这两个值写进数据目录里的 `aoss_credentials`（AWS 凭据文件格式，`[default]` 一节；macOS 和 Linux 上文件权限是 0600，
   Windows 上靠用户目录的默认权限保护），只打印写到了哪里。已有的文件里别的 profile、注释和换行符都原样保留，符号链接也保留。
   它必须在能隐藏输入的终端里运行：在 IDE 的运行窗口里、或者标准输入被重定向时，它什么都不读就退出。
   你也可以自己写这个文件（保存为 UTF-8，带不带 BOM 都可以），或者在设置里改用别的凭据文件（例如 `~/.aws/credentials` 里专门的一节）。
   用 `--file` 写到别的文件、或用 `--profile` 写到别的一节时，命令会提醒你在设置里改成这个文件和这一节，否则面板读不到。
2. 在面板的“设置 → 对象存储”里打开“扫描存储桶”，在“存储桶”里填上桶名。多个桶用逗号分开，最多 8 个；
   写成 `桶名/文件夹` 时只扫描这个文件夹，并按它下面的子文件夹统计，文件夹名里可以有空格。地址默认是公网地址
   `https://aoss.cn-sh-01b.sensecoreapi-oss.cn`；`https://aoss-internal.cn-sh-01b.sensecoreapi-oss.cn` 是内网地址，只能在平台内使用。
3. 保存后面板在 10 秒内开始第一次扫描，结果显示在“存储”页的 AOSS 部分。之后用 `aoss-key` 写入新的凭据：上次没读到凭据的桶
   在 10 秒内用它扫描；上次被服务器拒绝的桶（被拒绝、签名不对、AccessKey 无效、桶不存在）换了 AccessKey 后自动重扫，但离上次扫描开始
   至少 5 分钟；其余的桶照常按扫描间隔扫描。想马上看结果可以按“立即扫描”。

**请求次数**：每列一页（最多 1000 个对象）就是一次请求，计入学院每月的请求额度。所以列得不勤，而且分小步列：

- 从第一个对象列到最后一个算一遍。两遍开始之间默认隔 30 分钟（最少 5 分钟）。对象多的桶自动隔得更久：4 万个对象以内是 30 分钟，
  100 万个对象大约 12.5 小时。默认设置下，每个桶每月最多约 5.8 万次请求。
- 一遍分几轮列，每轮最多 40 页。没列完时隔一分钟左右，从停下的地方接着列，面板重启后也接着列。
- 页面显示的是上一次完整列完的数字。只有第一遍还没列完时，总量和各文件夹的数字才是下限，写成“至少”，也不据此估计增速。
- “立即扫描”至少隔 60 秒才能再按一次。面板重启后不会提前重扫，同一个数据目录下的另一份面板（例如桌面应用旁边的 `top`）也直接用已有的结果。
- “存储”页显示本月本机已经发出的请求次数（按北京时间的自然月）。

**常见的错误**：从你的电脑（公网）列举时，如果学院设置了“禁止公网读，允许公网写”，AOSS 会返回 AccessDenied，
页面会写明这种可能，此时只有在平台内用内网地址才能看到，或者请学院的管理员放开公网读。签名不对通常是 Secret 填错了或本机时间不准；
连不上通常是网络问题，或者在自己的电脑上填了内网地址；证书校验失败时可以试试在“设置 → 对象存储 → 更多”里打开“用路径方式访问”。见 [docs/faq.md](docs/faq.md)。

**凭据的处理**：AccessKey 只从凭据文件读取，每次扫描读一次，文件被改写后也重读一次（只在内存里留加盐的摘要，用来判断 AccessKey 换没换），不写进 `config.json`、数据库、日志、快照或任何接口，也不出现在错误提示里；
页面只显示凭据文件在不在、能不能读、权限是否过宽，不显示内容。为了防止令牌泄露后被人把签名请求发往别处，
设置页只接受 `sensecoreapi-oss.cn` 下的 https 地址；确实要用别的地址时，请退出面板后直接编辑 `config.json`。

## 配置

第一次运行会生成 `config.json`。可以在面板的“设置”页修改（会校验并立即生效），也可以直接编辑文件。
面板在启动时读取这个文件，运行中不会主动重新读取，所以直接编辑前请先退出面板，改完再打开。
如果面板运行时文件被改过，下一次保存（包括页面自动保存显示偏好）会先读回你的改动，不会把它覆盖掉；
改过的文件不是合法的 JSON 对象时，这次保存会报错，文件保持原样。
设置写不进文件时（例如磁盘满了），新设置照样马上生效，面板每轮采集再试着写一次，写成之前会一直提示；这时重启面板，会变回原来的设置。
启动时如果 `config.json` 不是合法的 JSON 对象，面板会把它改名为 `config.json.invalid` 保留下来，用默认配置启动，并在日志里记一条警告。

| 键 | 默认值 | 取值范围 | 含义 |
|---|---|---|---|
| `workspace` | `""` | 字母、数字和 `. _ / -` | 工作空间名称（必填）。未设置时不采集，页面停在“开始使用”。更换后本地缓存的任务和历史会自动清空 |
| `user_name` | `""` | 同上 | 你的账号名。用来区分“我的”任务、计算标准卡占用和发提醒；留空时只有所有人的数据 |
| `sco_path` | `""` | 见说明 | sco 可执行文件。留空时依次查找：环境变量 `SCO_PATH`、`$SCO_HOME/bin/sco`、`~/.sco/bin/sco`（Windows 上是 `sco.exe`，设置了 `HOME` 时还查 `%HOME%\.sco\bin\sco.exe`）、`PATH` 里的 `sco`。设置页只接受空值，或通过安全检查的绝对路径（文件名是 `sco`、属于你自己或 root、其他用户不能修改；Windows 上不检查文件权限，改为要求文件在你的用户目录或 Program Files 里，并且不在 `%TEMP%`、`%TMP%` 里）；其他路径请先退出面板，再直接编辑 `config.json` |
| `profile` | `""` | 字母、数字和 `. _ -` | sco 的 profile 名。填写后每次调用都会加 `--profile=<名>`；一般留空 |
| `afs_volume_id` | `""` | UUID 字符 | AFS 卷 ID。留空时从你自己任务的挂载信息里自动识别，识别到后写回配置 |
| `afs_dir` | `""` | 字母、数字和 `. _ / -` | 要看配额的 AFS 目录，留空时用 `/<user_name>` |
| `poll_seconds` | `30` | 15–600 | 任务轮询间隔（秒） |
| `cci_poll_seconds` | `60` | 30–3600 | CCI 容器轮询间隔（秒） |
| `afs_poll_seconds` | `300` | 60–86400 | AFS 配额轮询间隔（秒） |
| `history_hours` | `24` | 1–72 | 导出“结束的任务”时往回算多久（小时）。第一次启动时在后台回填最近 max(24, 本值) + 24 小时内提交的任务 |
| `retention_days` | `14` | 1–90 | 本机数据库保留多少天的任务、历史样本、每张卡的采样和事件，也是各项统计最多能往回看的天数。调大只管以后，已经清掉的补不回来。每日用量另外保留 400 天，不受此项影响 |
| `reserved_quota_gpus` | `1` | 0–1024 | 你的标准（RESERVED）卡配额，用于“标准卡占用”和空闲提醒；0 表示不关心，也就不会有空闲提醒 |
| `show_other_users` | `true` | `true`/`false` | 成员页和成员导出是否包含其他成员。CCI 页，以及在跑、在排队的任务和结束的任务的导出不受影响 |
| `ui_refresh_seconds` | `5` | 2–600 | 页面多久向本机后端取一次快照（不会额外调用 sco） |
| `port` | `8765` | 0–65535 | 命令行 `serve` 的默认端口，下次启动时生效；被占用时自动换随机端口；0 表示随机。桌面应用（macOS、Windows、Linux）每次启动使用随机端口，不受此项影响 |
| `ui` | `{}` | 见说明 | 页面的显示偏好（主题、分组、时间范围等），由页面自动保存，一般不用手动改。最多 48 项，键名是小写字母开头的小写字母、数字和下划线，值只能是布尔值、数字或不超过 256 个字符的字符串 |
| `projects` | `[]` | 最多 24 条 | 把你的任务分成项目的规则，例如 `[{"name": "奖励模型", "prefixes": ["rm-", "reward-"]}]`：显示名以其中一个开头的归到这个项目（不分大小写）。几条都对得上时，写得最长的那个开头生效，和顺序无关。`name` 最多 24 个字符，每条最多 8 个开头；`slot`（0–7）是颜色，可以不写。没有规则管到的任务按显示名的第一个词自动分组 |
| `logs.enabled` | `true` | | 能不能在面板里看自己正在运行的任务的日志（见“隐私与安全”） |
| `pool.enabled` | `true` | | 是否读取本机调度程序的卡池状态文件（见“读取哪些数据”）。没有这些文件时什么也不显示 |
| `pool.dir` | `""` | 路径 | 卡池状态文件所在的文件夹，留空时是 `~/.sensecore_locks/relay`。通过设置页修改时，必须是已经存在、属于你自己的文件夹 |
| `notify.enabled` | `true` | | 是否发系统通知。关闭后事件页照常记录 |
| `notify.digest` | `"each"` | `"each"`、`"10min"` 或 `"waves"` | 我的任务的消息怎么发：逐条，十分钟一条，或者只发回收潮和失败。不管选哪一种，自己失败的任务都会说，同一次回收潮收走的都合成一条，十分钟后还没有再排队的再说一次 |
| `notify.job_running` | `true` | | 我的任务开跑时通知 |
| `notify.job_finished` | `true` | | 我的任务跑完、停掉或被删除时通知 |
| `notify.job_reclaimed` | `true` | | 我的闲时任务被收回时通知。旧的配置文件里没有这一项时，和 `notify.job_failed` 一样 |
| `notify.job_failed` | `true` | | 我的任务自己失败、或者不知道为什么失败时通知，不包括被收回的 |
| `notify.queue_long_minutes` | `120` | 0–10080 | 我的请求等了这么多分钟时提醒一次；0 表示不提醒 |
| `notify.afs_warn_pct` | `90` | 1–100 | AFS 用量达到这个百分比时提醒一次，回落 5 个百分点后复位 |
| `notify.reserved_idle_minutes` | `10` | 0–1440 | 标准卡没有用满持续这么多分钟后提醒一次，用满后复位 |
| `notify.source_error_cycles` | `3` | 1–100 | 某个数据源连续失败这么多轮才提醒 |
| `notify.gpu_idle` | `true` | | 我的卡没在算（空着，或者占着显存）时发系统通知，同一个节点同一段时间只说一次。旧的配置文件里没有这一项时算关着，只在面板里提示 |
| `gpu.enabled` | `true` | | 是否做显卡采样（对你自己的在跑节点执行只读 exec，运行固定的 nvidia-smi 查询）。关闭后其他页照常，“显卡”页改按每张卡跑了多久上色 |
| `gpu.interval_seconds` | `300` | 120–86400 | 两轮显卡采样开始之间的间隔（秒）；一轮比半个间隔长时，下一轮在它结束半个间隔后才开始 |
| `gpu.concurrency` | `3` | 1–6 | 同时进行的 exec 个数 |
| `gpu.timeout_seconds` | `45` | 20–300 | 单个节点一次 exec 的超时（秒），超时记为失败，不影响别的节点 |
| `gpu.max_nodes` | `64` | 1–1000 | 每轮最多采样的节点数，也是每轮最多调用 `get-workers` 的次数。节点更多时，没轮到的留到下一轮，最久没采的先采 |
| `aoss.enabled` | `false` | | 是否扫描 AOSS 存储桶（见上文“AOSS 对象存储”） |
| `aoss.buckets` | `[]` | 最多 8 个 | 要扫描的桶：`桶名`，或 `桶名/文件夹`（只扫描这个文件夹，文件夹名里可以有空格）。桶名是 3–63 个小写字母、数字、点或短横线。设置页里多个桶用逗号分开 |
| `aoss.endpoint` | `"https://aoss.cn-sh-01b.sensecoreapi-oss.cn"` | https 地址，不带路径 | AOSS 的 S3 接口地址。设置页只接受 `sensecoreapi-oss.cn` 下的地址，其他地址请直接编辑 `config.json` |
| `aoss.region` | `"cn-sh-01b"` | 小写字母、数字和 `-` | 签名用的区域名，AOSS 接受任意值 |
| `aoss.path_style` | `false` | | 用 `https://<地址>/<桶名>` 访问（默认是 `https://<桶名>.<地址>`）。桶名里有点时总是用路径方式 |
| `aoss.credentials_file` | `""` | 路径 | AWS 凭据文件；留空时用数据目录里的 `aoss_credentials`。通过设置页修改时必须是绝对路径 |
| `aoss.profile` | `"default"` | 字母、数字和 `. _ -` | 用凭据文件里的哪一节（也接受 `[profile <名字>]` 的写法） |
| `aoss.poll_seconds` | `1800` | 300–86400 | 两遍列举开始之间的间隔（秒），对象多的桶自动隔得更久（见上文“请求次数”） |
| `aoss.max_pages` | `40` | 1–1000 | 每个桶每轮最多列多少页（每页 1000 个对象，一次请求）；一轮列不完时，隔一分钟左右接着列 |

### 数据目录与环境变量

| 系统 | 默认数据目录 |
|---|---|
| macOS | `~/Library/Application Support/SCPanel` |
| Linux | `${XDG_DATA_HOME:-~/.local/share}/scpanel` |
| Windows | `%LOCALAPPDATA%\SCPanel`（0.1.0 版是 `%APPDATA%\SCPanel`，不会自动迁移） |

目录里有 `config.json`（配置）、`panel.db`（SQLite，含 `-wal`/`-shm` 文件）和 `panel.log`（日志，1 MB 轮转 3 份）；
用 `aoss-key` 写过 AOSS 凭据时还有 `aoss_credentials`（0600）。
Windows 和 Linux 桌面应用还会用到 `desktop.lock`（只允许运行一份）、`desktop.json`（运行中那份的本机控制端口和密钥，退出时删除）
和 `webview/`（面板窗口专用的浏览器配置）。
在 macOS 和 Linux 上，每次启动都会把这个目录的权限设为 0700（已有的目录也会收紧），配置、数据库和日志文件的权限为 0600，
日志轮转后新建的文件也一样；Windows 上不改权限：数据目录在当前用户自己的 `AppData\Local` 下，按系统默认的权限只有你自己（以及系统和管理员）能访问。
演示模式使用其中的 `demo/` 子目录。删除这个目录即可清空所有本地数据。

| 环境变量 | 作用 |
|---|---|
| `SCPANEL_HOME` | 改用指定的数据目录（命令行的 `--data-dir` 优先级更高） |
| `SCO_PATH` | 指定 sco 可执行文件（配置里的 `sco_path` 优先） |
| `SCO_HOME` | sco 的安装目录，面板会查找其中的 `bin/sco`（与官方安装脚本一致） |
| `SCPANEL_NATIVE_NOTIFY=1` | 后端不自己发通知，由 macOS 外壳发（应用会自动设置） |
| `SCPANEL_NO_NOTIFICATIONS=1` | Windows、Linux 桌面应用不发系统通知，事件页照常记录（macOS 应用见下文） |
| `SCPANEL_LAUNCHER` | Linux 启动脚本自动设置为它自己的路径，源码安装的开机自动启动项写这个路径（预编译包写的是 `bundle/slai-panel` 自己的路径）；一般不用手动设置 |

macOS 应用还认识以下变量（从终端直接运行 `SLAI Panel.app/Contents/MacOS/SLAIPanel` 时才生效）：
`SCPANEL_PYTHON`（指定 python3）、`SCPANEL_DEMO=1`（演示数据，与正式副本分开运行）、`SCPANEL_START_HIDDEN=1`（启动时不开窗口）、
`SCPANEL_NO_NOTIFICATIONS=1`（不请求通知权限、不发通知）、`SCPANEL_BACKEND_DIR`（指定后端目录）、
`SCPANEL_WEB_INSPECTOR=1`（允许 Safari 网页检查器调试页面，macOS 13.3 起可用）。

## 读取哪些数据（只读）

程序里所有 `sco` 调用都要先经过 `scpanel/sco.py` 的白名单，只允许下面这些只读命令，其他任何命令在启动进程之前就会被拒绝
（`ScoError(kind="forbidden_command")`），`--debug` 也会被拒绝。有两条命令不在通用入口 `Sco.run` 里，只能从各自专门的入口启动，
参数形状固定，任务名和 worker 名都要通过严格的正则检查：

- `acp jobs exec`：唯一的用处是显卡采样，只有 `Sco.gpu_query` 能启动它。在容器里输入的是代码里的常量命令，不接受任何外部输入。
- `acp jobs stream-logs`：读一个任务的日志，只有 `Sco.stream_logs` 能启动它。它不往容器里输入任何东西。

| 命令 | 用途 | 频率 |
|---|---|---|
| `sco acp jobs list --workspace-name=<ws> --page-size=<n> --page-token=<页> --format json --filter '<活跃状态>'` | 当前所有活跃任务 | 每轮一次（分页） |
| `sco acp jobs list ... --created-after=<时间>` | 上一轮以来新建的任务；第一次启动时回填最近 max(24, `history_hours`) + 24 小时 | 每轮一次 |
| `sco acp jobs list ... --user-name=<账号> --page-size=20` | 找你自己的任务（自检，以及识别 AFS 卷） | 自检时；未识别出卷时最多每小时一次 |
| `sco acp jobs describe <任务名> --workspace-name=<ws> --format json` | 离开活跃列表的任务的最终状态；任务详情 | 每轮最多 40 个；打开详情时 |
| `sco acp jobs get-workers <任务名> --workspace-name=<ws>` | 任务的 worker 列表 | 打开活跃任务详情时；显卡采样时，我的每个有显卡的任务通常每次运行取一次（worker 没全部 Running、列取失败或节点不见了时下一轮再取），每轮最多 `gpu.max_nodes` 次 |
| `sco acp jobs exec --workspace-name=<ws> --worker-name=<worker> <任务名>` | 在我自己的在跑节点里运行固定的 nvidia-smi 查询（见下文） | 每 `gpu.interval_seconds` 一轮，每轮最多 `gpu.max_nodes` 个节点、同时 `gpu.concurrency` 个；“立即采样”至少隔 60 秒 |
| `sco acp jobs stream-logs --workspace-name=<ws> <任务名>` | 我自己的一个正在运行的任务的日志 | 只在你打开日志时，同时最多 2 个；关掉日志，或 30 秒没有页面在读，就结束 |
| `sco cci apps list -w <ws> --page-size 500` | CCI 容器 | 每 `cci_poll_seconds` 一次 |
| `sco afs dir-quota list -i <卷 ID> -d <目录>` | 你的 AFS 目录配额 | 每 `afs_poll_seconds` 一次 |
| `sco version` | 自检 | 自检时 |

打开 AOSS 扫描后，面板还会直接向设置里的 AOSS 地址发 HTTPS 请求（不经过 `sco`）：`GET /?list-type=2&max-keys=1000&encoding-type=url[&prefix=…][&continuation-token=…][&start-after=…]`，
即 S3 的 ListObjectsV2，一页一次，次数和间隔见上文“请求次数”；自检时每个桶另发一次 `max-keys=1` 的请求。
不跟随重定向，每个请求 30 秒超时。没有凭据文件时一个请求也不发。

有的人在一台电脑上开着几个调度程序，它们互相借节点。这些程序把各自节点的情况写在 `~/.sensecore_locks/relay` 下的 `<线>.json` 里，面板读这些文件，
用来显示一张卡正在替哪个项目干活。它只读这些文件，从不写入，谁在什么时候替谁干活记在面板自己的数据库里。它只认属于你自己的普通文件；没有这个文件夹时什么也不显示。

显卡采样在容器的 shell 里输入的命令是固定的：两条 nvidia-smi 查询（`--query-gpu=index,name,uuid,utilization.gpu,utilization.memory,memory.used,memory.total,temperature.gpu,power.draw,power.limit`
和 `--query-compute-apps=gpu_uuid,pid,used_memory`，CSV 格式），前者在 3 秒内读几次（容器里没有 `timeout` 时改为循环 4 次），
后者用 `timeout 5` 限时，前后各打印一个标记，然后 `exit`。这一行以空格和 `unset HISTFILE` 开头，一般不会写进容器用户的 shell 历史记录；
例外是 zsh 开了即时追加历史（`INC_APPEND_HISTORY` 或 `SHARE_HISTORY`）、又没开 `HIST_IGNORE_SPACE`，这时每次采样会在历史文件里记下这一行。
程序只解析两个标记之间的内容；超时、登录失败、容器里没有 nvidia-smi、输出无法解析都按类别记在这个节点上，
不影响其他节点和其他数据源；认证失败或请求过于频繁时本轮剩下的节点不再 exec。容器里卡住的查询靠命令里的 `timeout` 和行末的 `exit` 结束；
超时的会话在被结束前还会尝试写入 Ctrl-C 和 `exit`，但这一步不一定能传到容器里。
exec 需要终端，macOS 和 Linux 上用标准库的伪终端；Windows 上暂不支持。

程序**不会**调用 `sco init`、`sco config` 或任何创建、删除、停止、修改类命令，也不会打开 `~/.sco`、`~/.config/sco` 等凭据文件；
凭据只由 `sco` 自己读取。普通的只读调用同一时间最多 3 个，单次超过 60 秒就结束；显卡采样的 exec 另算，同一时间最多 `gpu.concurrency` 个（最多 6），
单次超过 `gpu.timeout_seconds` 就结束；打开着的日志也另算，最多 2 个。面板退出或重启后端时，正在运行的这些调用都会被结束。
Windows 上调用 `sco` 时不弹出命令行窗口，结束调用时连同 `sco` 自己启动的子进程一起结束。

## 隐私与安全

- **别人的启动脚本和环境变量不落地**：`sco acp jobs list/describe` 返回的原始记录里有每个人的 `startup_script`、`env`、`mount` 等字段。
  程序在 `model.normalize_job` 里按白名单只取需要的字段（任务名、成员、集群、规格、卡数、状态和时间等），其余字段当场丢弃，
  不会写进数据库、快照、日志或导出文件。日志里也不记录 `sco` 的原始输出。
- **只在本机**：服务只绑定 `127.0.0.1`，并且只接受 Host 头为 `127.0.0.1:<端口>` 或 `localhost:<端口>` 的请求。
  页面不加载任何外部资源，程序除了调用你本机的 `sco`、以及打开 AOSS 扫描后向你设置的 AOSS 地址发出只读的列举请求外，
  不发任何网络请求，没有统计或上报。
- **AOSS 的 AccessKey**：只从凭据文件读取，不写进配置、数据库、日志、快照、接口和错误提示；`aoss-key` 用不回显的方式读入（终端没法隐藏输入时拒绝运行），只打印文件路径。
  错误提示只用面板自己写的说明和 S3 的错误代码，不转述服务器返回的内容（签名错误的回复里会带着 AccessKey ID 和被签名的字符串）。
- **任务日志只在内存里**：只能打开你自己的、正在运行的任务的日志。日志不写进数据库、文件和面板自己的日志。
  任务结束时日志正开着的，最后 200 行在内存里留到面板退出，别的关掉以后就没有了。
  看起来像密钥的内容（各家的 AccessKey 和令牌、私钥、`password=` 后面的值等）在显示之前就换成 `••••`。
  这只是最后一道防线：样子不认识、前面也没有名字的密钥认不出来，所以不要往日志里打印密钥。不需要看日志时，可以在设置里关掉这个功能。
- **本地令牌**：每次启动生成一个随机令牌，在这次运行结束之前一直有效。macOS 应用的“重启后端”会换新令牌；
  Windows、Linux 桌面应用的“重启后端”在端口不变时沿用原来的令牌，换了端口时令牌和下面说的 cookie 都换新。
  打开带 `?t=<令牌>` 的链接后，页面把令牌存进浏览器的本地存储（只对这个地址和端口可见），并把它从地址栏去掉。
  浏览器同时得到一个 HttpOnly、SameSite=Strict 的 cookie，名字里带端口号，值是另一个随机数而不是令牌，只能用来打开页面和读取数据。
  所有 API 都要令牌或这个 cookie（`/api/health` 除外），所有 POST 请求（保存设置、立即刷新等）必须带 `X-SCPanel-Token` 请求头。
  响应带严格的内容安全策略（CSP）。
- **一次性启动码**：程序自己打开浏览器时（`serve` 自动打开的页面，以及 Windows、Linux 应用的面板窗口），链接里放的不是令牌，
  而是一个一次性启动码 `?c=<码>`：120 秒内有效，只能用一次，用掉后页面照样拿到令牌和 cookie。
  原因是浏览器的命令行会一直带着这个链接，而在 Linux 上任何用户都能从 `/proc` 读到别人进程的命令行。
  浏览器用掉启动码以后，被读到的码就没有用处了。在浏览器用掉它之前的短短一段时间里，别的用户可能抢先拿去用，
  所以 Linux 上服务会先从 `/proc/net/tcp` 查这个连接属于哪个用户：不是你自己时当作没带启动码，码也不会被用掉。
  查不到时（例如没有 `/proc`）照常放行；其他系统不做这项检查。终端里打印的链接和 `--announce` 的输出仍然带令牌。
- **桌面应用的控制通道**：Windows 和 Linux 应用在 `127.0.0.1` 的随机端口上开一个控制通道，再次启动时用它让正在运行的那份
  打开窗口或退出。它只接受带随机密钥的请求，密钥写在数据目录的 `desktop.json` 里（0600），应用退出时删除。
- **sco 的位置**：在设置页只能把“sco 的位置”改成空值（自动查找），或者改成文件名是 `sco`、属于你自己或 root、其他用户不能修改的可执行文件。
  Windows 上不检查文件权限，改为只接受你的用户目录（`%USERPROFILE%`、`%LOCALAPPDATA%`）和 Program Files 里的文件，
  临时目录（`%TEMP%`、`%TMP%`）除外；`C:\Users\Public`、`C:\ProgramData` 这类本机其他账户也能放文件的位置一律不接受。
  这样即使令牌泄露，别人也不能借面板运行任意程序；在 Windows 上，这一点靠的是系统给这些目录的默认权限。
  确实要用别的路径时，请退出面板后直接编辑 `config.json`。
- **其他成员的信息**：“成员”“集群”“回放”和 CCI 页，任务页的“所有人”，以及任务和成员的导出里，会出现同一工作空间其他成员的账号名、任务名、显示名和镜像，
  这些信息本来就能通过 `sco` 看到。关掉 `show_other_users` 以后，“成员”页、成员导出和过去的运行记录只显示你自己，
  现在的任务列表，以及在跑、在排队的任务和结束的任务的导出仍然包含所有人。分享导出文件或截图前请自行检查。
- 任务详情里的 worker IP 只在打开详情时现取，不保存。
- **显卡采样只碰你自己的节点**：只对账号名是你的、状态为运行中、并且有显卡的任务里处于 Running 的 worker 执行 exec，输入的是固定的只读查询，
  不会修改容器里的任何东西，一般也不写 shell 的历史记录（例外见上文“读取哪些数据”一节）。保存下来的只有每张卡的利用率、显存、温度、功耗和容器内的进程号与显存，GPU 的 UUID 用完即丢；
  另外，为了不让同一数据目录下的两份面板同时采样，库里会记下正在采样的面板的进程号和本机标识（主机名的散列，不是主机名本身）；
  按节点的明细只保留 6 小时；每张卡每次采样的利用率、显存占用、温度和功耗，以及平均值的趋势，按 `retention_days` 保留。

## 已知限制

- **看不到集群的空闲卡数**。成员账号通过 CLI 拿不到集群总容量或剩余卡数，面板里“在排队”的张数是本工作空间排队任务要的卡数，
  不等于集群缺多少卡；其他工作空间的任务也看不到。
- **还要等多久、能留多久来自近期历史**。要等多久、开跑以后能留多久、一天里能跑几小时，都按最近 72 小时里同类请求的记录估计，
  还在排队和还在跑的也算在内；几点能开跑，还看队伍最近 3 小时走得多快。终端里的“1卡闲时一般等”更简单，是近 6 小时在该集群开跑的 1 卡闲时任务等了多久的中位数。
  样本少于 3 个时都不估计。它们无法预测之后别人的提交和闲时资源的回收，只能参考。
- **任务日志只有正在运行的任务才有**。平台先给最近的一段（约 1000 行），再给新的；任务结束以后就取不到了，
  只有结束时日志正开着的，面板替你留着最后 200 行，关掉面板也没有了。要留的内容请让任务自己写进文件。
- **项目是按显示名分的**。自动分组只看显示名的第一个词（例如 `agent-grpo-1` 归到 `agent`），分得不合适时在设置里加规则。
- **AOSS 用量靠逐页列举得到**：大桶要很多次请求，所以分几轮列，对象多的桶隔得更久，第一遍列完之前只显示下限。
  请求次数计入学院每月的额度，请按需要调整扫描间隔。学院禁止公网读时，在自己的电脑上看不到 AOSS 用量。
- **AFS 用量精度只有 0.1 TB**（`sco` 就是这样显示的）。增速和写满的日子都从最近 7 天样本拟合的直线算起，至少要有 6 小时的数据；
  读数最多差半档，用量增长很慢时，写满的日子就可能差好几天，所以同时写出最早是哪天。一下子删掉或搬走很多以后，从那时起重新算，头一天没有增速。
- **Windows 上没有显卡采样**：`sco acp jobs exec` 需要终端，Windows 版暂未实现，页面和自检里会写明，“显卡”页改按每张卡跑了多久上色。
- **显卡指标是抽样**：默认每 5 分钟采一轮，每次在几秒内读几次取平均，看不到两次采样之间的变化；节点多于每轮上限时，单个节点的采样间隔会更长。
  “没在算”是按连续两次采样的利用率判断的，请结合任务自己的日志判断。
- **“被收回”是推断**：平台不说一次失败是收回了卡还是程序出错，闲时任务开跑后变成失败的都先算被收回。任务详情里会说哪一种更像，拿不准时看日志。
  我的一个项目接连一开跑就失败、又不像是回收潮的，面板会提醒先看日志，也不把它们算进回收潮。
- **统计只覆盖本机有记录的时间段**。第一次启动只回填最近 max(24, `history_hours`) + 24 小时提交的任务，每日用量和每张卡的采样从那时起慢慢积累。
  回填还没完成或失败时，页名旁边写着“回填历史中”或“回填失败”，受影响的地方会写明数字可能偏小；
  选的时间范围（例如时间线的 7 天）早于本机最早的完整记录时，页面会提示数字可能偏小。
- 面板关闭期间发生的状态变化不会补发通知，重新打开后第一轮只建立基线。电脑休眠或 `sco` 长时间连不上也类似：
  超过 1 小时（且超过 10 个轮询间隔）没有成功取到活跃任务时，恢复后的第一轮重新建立基线，这段时间里的变化不逐条通知。
  只有新任务列表出错、活跃任务照常取到时，通知不受影响。
- 新任务列表超过同样的时长没有同步成功时（面板关着、电脑休眠，或者这个列表一直出错），面板不从旧位置一口气追，
  而是在后台把断开的那段重新取回来（最多 `retention_days` 天），增量同步从当前时间接着取。
- 任务被删除后，同一个任务名可以再次使用。面板按任务名和 `uid` 区分每一次运行，所以“任务”页选“每个任务”时可能有两条同名的记录。
  `sco` 按名字只能查到最新的一次运行，所以打开较早那次的详情时，页面显示本机记录的信息，并可以切换到最新一次运行。
- 每轮最多查询 40 个刚离开活跃列表的任务的终态（我的任务优先），其余的留到下一轮。
- 系统通知：macOS 用系统通知（直接运行 `python3 -m scpanel` 时通知以“脚本编辑器”的名义出现）；Linux 需要 `notify-send` 或 libnotify；
  Windows 桌面应用用托盘通知，直接运行 `python -m scpanel` 时用 PowerShell 弹出通知（以 Windows PowerShell 的名义出现）。
- macOS 应用需要 macOS 13 或更新版本，只能本机构建（ad-hoc 签名、未公证），每次启动使用随机端口。
  页面里的主题、时间范围、分组等偏好保存在 `config.json` 的 `ui` 里，换端口或重启后都会保留。
- **Windows 安装包和程序没有代码签名**，第一次运行时 SmartScreen 会提示，见“安装 Windows 应用”。
- **Linux 不一定有托盘图标**：预编译包、没装 PyGObject 和 AppIndicator 库、GNOME 没启用 AppIndicator 扩展、
  或者没有图形界面时，应用在后台运行，只能通过应用菜单、通知和 `slai-panel app --quit` 等命令操作。
  Linux 预编译包只有 x86_64 版本。
- **Windows 和 Linux 的面板窗口借用浏览器的应用模式**：需要装有 Edge、Chrome、Chromium 或 Brave，
  没有时在默认浏览器里开一个标签页。窗口用单独的浏览器配置，不共享你平时浏览器的登录和扩展（Snap、Flatpak 版浏览器除外）；
  Linux 上每次“打开面板”都会开一个新窗口。
- 每个打开面板的人都会按自己的轮询间隔调用 `sco`。请不要把 `poll_seconds` 调得太小，一般 30 秒足够。

更多问题和排错见 [docs/faq.md](docs/faq.md)。接口和实现细节见 [docs/api.md](docs/api.md) 和 [docs/architecture.md](docs/architecture.md)。

## 参与开发

欢迎提 issue 和 pull request。几条约定：

- 后端只用 Python 3.9 标准库，前端是不需要构建的原生 HTML/CSS/JS，不引入第三方库或 CDN。
- 提交前运行 `make test`（即 `python3 -m unittest discover -s tests`）。其中前端的测试需要 Node，没有装时会跳过。CI 会在 Ubuntu 和 Windows 上用 Python 3.9 和 3.12 跑测试，
  在 macOS 上用系统自带的 `/usr/bin/python3` 再跑一遍并构建应用；另外构建 Windows 安装包和 Linux 预编译包，
  跑桌面应用的自检，并测试静默安装、升级、`install.sh` 安装、重装和卸载。
- Windows 专属代码（例如 `scpanel/desktop/win32.py`）在其他系统上也要能 import，测试用打桩的方式在所有系统上跑。
  文本文件的读写都要写明 `encoding="utf-8"`，因为 Windows 的默认编码不是 UTF-8。
- 页面的最小宽度（`scpanel/web/css/frame.css` 里 `.app` 的 `min-width: 880px`）要和 macOS 窗口的最小宽度（`main.swift` 里的 `kMinContentSize`）一致，改一处时另一处也要改。
- **仓库里不能出现任何真实标识**：真实的工作空间名、账号名、UUID、集群名、IP。测试只用 `tests/fixtures/` 里已脱敏的样本
  （集群叫 `gpu-cluster-a` 之类，账号叫 `L900000001` 之类，工作空间叫 `demo-ws`）；新增样本前请先脱敏。截图只用演示模式。
- 新的 `sco` 调用必须是只读命令，加进 `sco.py` 的 `ALLOWED_COMMANDS` 并补测试。`acp jobs exec` 不进这个白名单，
  只能经过 `Sco.gpu_query`；不要给它加参数，也不要让任何外部输入进入在容器里执行的命令。
  `acp jobs stream-logs` 也不进，只能经过 `Sco.stream_logs`；它的输出只能由 `logs.py` 遮住密钥以后给页面，不能写进文件、数据库或日志。
- 原始任务记录里的新字段只能通过 `model.normalize_job` 的白名单引入，不要把原始记录存起来或传给前端。

### 打包 Windows 和 Linux 应用

两边都用 PyInstaller（版本固定在构建脚本里），产物放在 `dist/`。

- **Windows**：在 64 位 Windows 上装好 Python 3.9 或更新版本（会把 PyInstaller 装进这个 Python，建议先建一个虚拟环境），
  要出安装包还需要 [Inno Setup](https://jrsoftware.org/isinfo.php) 6.3 或更新版本，然后在仓库根目录运行：

  ```powershell
  powershell -ExecutionPolicy Bypass -File packaging\windows\build.ps1
  ```

  产物是 `dist\SLAI Panel\`（`SLAI Panel.exe` 是托盘应用，`scpanel.exe` 是命令行）、便携版 `SLAI-Panel-<版本>-windows-x64.zip`
  和安装包 `SLAI-Panel-Setup-<版本>-x64.exe`。没有 Inno Setup 时只出前两个。安装包的简体中文界面文件在构建时从 Inno Setup 的源码仓库
  （固定版本并校验）下载，下载失败时安装包只有英文界面。
- **Linux**：为了让程序在较老的发行版上也能运行，发布用的包在 glibc 2.31 的容器里构建：

  ```bash
  docker run --rm -v "$PWD":/src -w /src python:3.11-slim-bullseye sh packaging/linux/build.sh
  ```

  容器以 root 运行，`build.sh` 结束时（构建失败也一样）会把 `dist/` 交还给仓库的属主，也不往仓库里写 `__pycache__`，
  所以之后不用 sudo 就能清理或重新构建。
  也可以直接在装有 Python 3.9 或更新版本（带 `venv` 模块）和 binutils 的 Linux 上运行 `sh packaging/linux/build.sh`。
  产物是 `dist/slai-panel/` 和 `dist/slai-panel-<版本>-linux-<架构>.tar.gz`，后者里有程序、`install.sh` 和说明。
- **自检**：`python3 -m scpanel app --demo --self-test result.json` 用演示数据启动桌面应用，检查后端、接口、第一轮采集、
  托盘刷新、通知和一次性启动码，然后退出；不开窗口，也不改开机自动启动。结果写进 JSON（`ok`、`tray`、`browser`、`checks`），
  有必需项没通过时退出码为 1。同一数据目录里已经有一份在运行时自检会直接失败，这时请用单独的 `--data-dir` 或 `SCPANEL_HOME`。
  打包好的程序同样可以用。Linux 上运行 `slai-panel app --demo --self-test result.json`。
  Windows 上建议用命令行程序 `scpanel.exe`：它会等自检结束，打印“自检通过。”或没通过的项目，退出码在 `$LASTEXITCODE`
  （命令提示符里是 `%ERRORLEVEL%`）。`SLAI Panel.exe` 是窗口程序，终端不会等它结束，也拿不到它的退出码，
  要检查它本身时用 `Start-Process -Wait -PassThru`。在仓库根目录的 PowerShell 里：

  ```powershell
  & "dist\SLAI Panel\scpanel.exe" app --demo --self-test result.json; $LASTEXITCODE
  $p = Start-Process -FilePath "dist\SLAI Panel\SLAI Panel.exe" -Wait -PassThru `
    -ArgumentList '--demo', '--self-test', "`"$PWD\result-app.json`""
  $p.ExitCode
  ```

- **图标**：`scpanel/desktop/icons/` 里的托盘图标和应用图标由 `packaging/icons/make_icons.sh` 从学院标识生成（需要 macOS），
  生成结果直接提交在仓库里。
- **发布**：推送 `v<版本号>` 标签（必须与 `scpanel/__init__.py` 里的 `__version__` 一致）后，CI 全部通过时会自动创建 GitHub Release，
  附上 Windows 安装包、便携版、Linux 预编译包和它们的 SHA-256 校验值。macOS 不出预编译包，仍然用 `macos/install.sh` 本机构建。

## 许可证

代码采用 [MIT](LICENSE) 许可。

应用图标、菜单栏和托盘图标、网页图标使用深圳河套学院的标识（`macos/assets/slai-emblem.png`，取自学院官网；Windows 和 Linux 的图标由它生成）。标识的权利归深圳河套学院所有，不在 MIT 许可范围内；本项目不是学院官方产品。如果要把代码用于与学院无关的项目，请换掉这个标识。

---

## English summary

**SLAI Compute Panel** is an unofficial, community-maintained, read-only dashboard for members of SLAI who run jobs on the SenseCore platform.
It is not affiliated with or endorsed by SenseTime, SenseCore or SLAI.

It calls the official `sco` command line tool that you have installed and initialised yourself (`sco init` with your own AccessKey;
installers: <https://sco.sensecore.cn/registry/install.sh> for macOS and Linux, <https://sco.sensecore.cn/registry/install.ps1> for Windows)
and shows, in real time: running, starting and queued jobs and GPUs
for the whole workspace and for you, split by cluster and by quota type (RESERVED / SPOT); queue-time statistics and a
"how long would a 1-GPU spot job wait now" estimate; per-member usage; CCI containers; AFS quota usage; and events with desktop notifications.
Optionally (off by default) it also sums up AOSS object storage buckets (S3 compatible) per top-level folder, listing them read-only
with ListObjectsV2 signed with SigV4; large buckets are listed rarely and in small steps, because every request counts against the institute's monthly budget.
The AOSS AccessKey is entered with `python3 -m scpanel aoss-key` (hidden input, stored in a 0600 credentials file in the data directory)
and is never written to the config, the log or anything the web page receives.
The overview draws every GPU you hold as one cell: rose when it computes, dark when it does not. Other pages show the timeline of every run with the
waves in which spot GPUs were taken back, GPU hours per day and project, where to submit the next job (which cluster finishes it sooner, by the record of
the last days), about when your queued jobs will start, a replay of the last seven days, and, from a read-only `nvidia-smi` query, utilisation, memory,
temperature and power per GPU. The log of a running job is shown with its progress, the time left and the course of its metrics.
Every chart can be turned into a table, exported as CSV or saved as a picture, and a page can be printed to a one-sheet PDF.

- macOS app (menu bar + window, built on your Mac): `git clone https://github.com/Beiciccc/slai-sensecore-panel.git && cd slai-sensecore-panel && ./macos/install.sh --open`
- Windows 10/11 (x64): download the installer (`SLAI-Panel-Setup-<version>-x64.exe`, per-user, no admin rights) or the portable zip
  from [Releases](https://github.com/Beiciccc/slai-sensecore-panel/releases). It runs in the notification area and opens the panel
  in an Edge (or Chrome) app window. The files are not code-signed, so SmartScreen asks once ("More info", then "Run anyway").
  Data lives in `%LOCALAPPDATA%\SCPanel`; uninstalling keeps it.
- Linux: the x86_64 release archive (`./install.sh` inside it; no tray icon) or `sh packaging/linux/install.sh` from a checkout,
  which uses the system Python and shows a tray icon when PyGObject and AyatanaAppIndicator are installed.
  Without a tray, use the menu entry's "Quit" action, `slai-panel app --quit` and `slai-panel app --autostart on|off`.
- Anywhere with Python 3.9+ (standard library only): `python3 -m scpanel` opens the panel in your browser.
- Try it without an account: `python3 -m scpanel serve --demo` (or `app --demo` for the Windows/Linux desktop app). Terminal view: `python3 -m scpanel top`; `python3 -m scpanel report` prints a summary of the last days as Markdown.

Only an allowlist of read-only `sco` commands can run (`acp jobs list/describe/get-workers`, `cci apps list`, `afs dir-quota list`, `version`).
GPU sampling runs a read-only exec in your own running nodes: `acp jobs exec` is refused by the general entry point and can only be started by one
method with validated job and worker names, typing a constant `nvidia-smi` query (every 5 minutes by default, can be turned off; not available on Windows).
The log of one of your own running jobs (`acp jobs stream-logs`) also has a single checked entry point; it is kept in memory only, and what looks like a secret is masked before it is shown.
Other users' startup scripts, environment variables and mounts are dropped when a job record is first parsed and are never stored or served.
The server binds to 127.0.0.1, checks the Host header and requires a token that is new on every launch; links handed to a browser
carry a one-time launch code instead of the token. The code is licensed under MIT.
The icons use the emblem of the Shenzhen Loop Area Institute (`macos/assets/slai-emblem.png`, taken from the institute's website); the emblem belongs to the institute and is not covered by the MIT license. Replace it if you reuse the code elsewhere.
