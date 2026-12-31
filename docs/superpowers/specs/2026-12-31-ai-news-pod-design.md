# AI 早晚报（news-pod）设计文档

日期：2026-12-31
状态：待用户确认

## 1. 背景与意图

用户每天开车上下班单程约 1 小时，想在车机上听一档每天更新的中文新闻播客，内容为"昨日"：

1. AI 技术圈大事（全球 + 国内：模型发布、开源、产品、算力/芯片、行业动态）
2. 国内 AI / AI4S / 机器人 / 先进制造 方向的投融资新闻
3. 世界宏观与政治大事（主要经济体政策、地缘、央行动向、大宗商品）
4. 国内金融板块头条（A 股、监管、货币财政、银行/券商/保险）

参考项目：Horizon（github.com/Thysrael/Horizon）——AI 新闻雷达，从 RSS/Google News/HN 等抓取，按 profile 用 LLM 打分、去重、补充背景，输出 Markdown 简报，发布到 GitHub Pages/邮件/微信。Horizon 没有音频和手机端。

交付物：每天北京时间 06:00 和 18:00 各自动生成一集 45–55 分钟音频 + 播客 RSS，以及一个装在 Android 车机上的 APK（离线缓存、续播、车机大按钮界面）。

## 2. 目标 / 非目标

**目标**
- 每天两次（含周末，无新闻时缩短为简版）：北京时间 06:00 和 18:00 各生成一集，每集覆盖**此前 12 小时**的新闻（早间版 昨日 18:00 → 今晨 06:00，含美股收盘和欧洲盘；晚间版 06:00 → 18:00，含亚洲时段和欧洲盘）。
- 节目集标识：`YYYY-MM-DD-am`（早间版）与 `YYYY-MM-DD-pm`（晚间版）；早间版对应上班通勤，晚间版对应下班通勤。
- 单集 45–55 分钟、约 1.1–1.3 万字口播稿，两位 AI 主播（一男一女）分板块播报，口语化、适合开车听。
- 每个板块按配额和重要性筛选，同一事件的多家报道合并为一条，不重复。
- 播客 RSS 2.0 + iTunes 标签，可被通用播客客户端订阅；附带一个简单网页播放页。
- APK：零第三方依赖、不依赖 Google 服务（国内车机通常没有 GMS），支持 Android 5.0+，横屏大字体，下载后本地播放，记忆进度，支持上一集/下一集、快进快退、蓝牙/方向盘媒体键。
- 每天两次全流程零人工干预；失败不影响上一集。

**非目标**
- 不做 Horizon 那种"读"的完整每日简报网页、邮件、微信推送。
- 不做用户系统、App 内订阅管理、在线评论。
- 不做实时/盘中新闻；只做昨日汇总。
- 不在车机上做 TTS 或 LLM 调用（全部在云端流水线完成）。
- 不给投资建议，口播稿只陈述事实并注明出处。

**失败条件（anti-goals）**
- 车机连不上/下载慢到无法播放；音频太大（单集应 ≤ 25MB）。
- 新闻有明显重复、编造、张冠李戴；投融资金额/轮次/投资方错乱。
- 口播稿书面化（念不出来的 Markdown、URL、表情符号、长串英文缩写）。
- 需要用户每天手动操作才能听到当天内容。

## 3. 约束

- 生成与托管：**GitHub Actions 定时任务 + GitHub Pages**（用户已选），仓库代码 + 发布物都在一个 GitHub 仓库里。免费、无需自维护服务器。
- 大模型：**DeepSeek API**（用户已选，需要用户提供 `DEEPSEEK_API_KEY`，存为仓库 Secret）。
- TTS：edge-tts（免费、无需 key、中文音色自然：`zh-CN-YunxiNeural` 男、`zh-CN-XiaoxiaoNeural` 女）。GitHub Actions 运行于海外，可正常访问微软 TTS 及 Google News/国际媒体源。
- 国内网络访问 GitHub Pages 可能不稳定：本机实测 `github.io` 超时、`raw.githubusercontent.com` 与 `cdn.jsdelivr.net` 可达（jsDelivr 对单文件上限 20MB、分支内容缓存约 12 小时、HTML 以纯文本返回）。因此发布物按"单集 ≤ 20MB、只保留最近 8 集（总计 ≤ ~130MB）"设计；APK 内置三个可切换的源地址（GitHub Pages → raw.githubusercontent → jsDelivr），任一可达即可使用，设置里也可手动改。
- 开发机：2 核 / 2GB 内存 + 2GB swap / 13GB 空闲磁盘，无 JDK、无 Android SDK、无 GPU、无模拟器，有 sudo 和网络。APK 必须能在该机上从零工具链构建（不依赖 Gradle/AndroidX）。
- 代码仓库为公开仓库（GitHub Pages 免费版要求公开；jsDelivr 也只能读公开仓库）。音频和 RSS 因此公开可访问。

## 4. 方案对比与选择

**A. Fork Horizon 加播客层**：复用其抓取/评分/去重/历史检索，新增自定义 profile，再加"口播稿 → TTS → RSS"和 APK。
- 优点：多源（Twitter/Reddit/HN/GitHub）、历史上下文、profile 机制成熟，后续扩源方便。
- 缺点：Horizon 体量大（Python 依赖多、多语言/邮件/微信等模块要绕开），输出面向"读"而非"听"，仍要另写口播稿与 TTS 层；其依赖在 2GB 内存机器和 Actions 上更慢。

**B. 播客优先的独立小流水线（已选）**：借鉴 Horizon 的"源 → 按板块 rubric 筛选 → 去重 → 生成"思路，自己写四个板块：抓取（Google News RSS + 中文媒体 RSS）→ LLM 筛选/抽取 → 口播稿 → edge-tts → 静态播客 RSS → 轻量原生 APK。
- 优点：链路短、每小时场景每步都为"听"优化；一天一次在 Actions 上 ~20 分钟内跑完；本地可单测；APK 极小（几百 KB）。
- 缺点：不直接拥有 Horizon 的社区讨论、历史检索等能力；源列表需自己维护（放到配置文件，改 YAML 即可）。

**C. 带后台的私有服务**：网页管理源、在线听、APK 当壳。对"车里听"过重，不选。

选择 B。Horizon 的 profile 思想体现为每个板块独立的筛选标准和配额配置。

## 5. 总体架构

```
GitHub Actions (cron 22:00 UTC = 06:00 CST 早间版, cron 10:00 UTC = 18:00 CST 晚间版, 也可手动触发)
  │
  ├─ 1. 抓取 fetch      sources.yaml: 每板块若干 Google News RSS 查询 + 直连 RSS
  ├─ 2. 清洗/窗口过滤   归一化链接、去重(URL/标题相似度)，只保留"北京时间昨日 00:00–24:00"
  ├─ 3. 筛选与抽取      DeepSeek：每板块一次调用，选出条目并结构化事实（JSON）
  ├─ 4. 口播稿          DeepSeek：按板块生成双主播对话稿（JSON，逐段带 speaker）
  ├─ 5. 合成 TTS        edge-tts 逐段合成 → ffmpeg 拼接、响度归一、48kbps 单声道 mp3
  ├─ 6. 发布            写 gh-pages 分支: feed.xml, episodes.json, episodes/YYYY-MM-DD.mp3,
  │                     cover.jpg, index.html（简单网页播放页）；保留最近 8 集，清理更旧的
  │
  └─ 用户车机 APK ──拉取 feed.xml / episodes.json（Pages 主源，jsDelivr 备用）──▶ 下载 mp3 到本机 ──▶ MediaPlayer 播放
```

仓库结构（单仓库，分支 `main` 存代码，`gh-pages` 分支存发布物）：

```
pod/
├── pipeline/
│   ├── run.py            # 入口: python -m pipeline.run [--date YYYY-MM-DD] [--skip-tts] [--dry-run]
│   ├── config/sources.yaml   # 板块、源、查询词、配额、音色、模型/长度目标
│   ├── fetch.py          # RSS/Google News 抓取 + 全文抽取(可选 trafilatura)
│   ├── dedup.py          # URL 归一、标题相似度、同事件合并
│   ├── select.py         # DeepSeek 筛选与结构化抽取
│   ├── script.py         # DeepSeek 生成双主播口播稿
│   ├── tts.py            # edge-tts + ffmpeg 拼接/压缩
│   ├── publish.py        # 生成 RSS/episodes.json/网页，写入输出目录
│   ├── prompts/*.md      # 各板块筛选 rubric、口播稿风格约束
│   └── models.py         # dataclass / JSON schema 校验
├── web/                  # 发布物模板: cover.jpg, index.html
├── android/              # 纯框架 Java，无 Gradle/AndroidX
│   ├── AndroidManifest.xml
│   ├── res/              # layout, values, drawable(图标/按钮矢量), xml
│   ├── src/com/pod/news/ # MainActivity, PlayerService, FeedStore, Downloader, Episode...
│   └── build.sh          # aapt2 → javac → d8 → zipalign → apksigner
├── .github/workflows/
│   ├── daily.yml         # cron 生成并发布到 gh-pages
│   └── android.yml       # (可选) push 代码时构建 APK 并上传为 artifact/Release
├── state/recent.json     # 最近 3 天已报道事件（由 workflow 提交回主分支）
├── tests/                # pytest: 窗口过滤、去重、RSS 生成、脚本 JSON 校验
└── android/keystore/pod.p12  # 一次性签名密钥（公开口令，仅个人侧载用）
└── docs/superpowers/specs/  # 本设计文档
```

## 6. 内容流水线细节

### 6.1 板块、配额与源（初始配置，源和查询词全部写在 `sources.yaml`，可随时增删）

| 板块 | id | 目标时长 | 条目配额 | 种子源 |
|---|---|---|---|---|
| 开场+提要+收尾 | intro/outro | 2 分钟 | — | 由选中条目自动生成 |
| AI 技术圈 | ai_tech | ~15 分钟 | 8–12 | Google News RSS 查询（中英）：AI 模型发布、OpenAI、Anthropic、大模型开源、AI 芯片、算力；直连 RSS：机器之心、36氪、Hugging Face Blog、Simon Willison、vLLM Blog 等 |
| 国内 AI/AI4S/机器人/先进制造投融资 | funding | ~15 分钟 | 8–12 | Google News RSS 查询：AI 融资、具身智能 融资、人形机器人 融资、AI4S 融资、先进制造 融资、半导体 融资、完成 亿元 融资；36氪/投资界等直连 RSS（可用则用） |
| 世界宏观与政治 | macro | ~10 分钟 | 5–7 | Google News RSS 查询（中英）：美联储、欧洲央行、全球 经济 政策、地缘政治、原油 黄金；国际媒体 RSS（Reuters/BBC/FT 中文/WSJ 中文/联合早报，Actions 环境可达者） |
| 国内金融板块 | cn_finance | ~8 分钟 | 5–8 | Google News RSS 查询：A股、证监会、央行 货币政策、银行、券商、保险；第一财经/证券时报/21财经/财新（可用则直连，否则走 Google News site: 查询） |

说明：具体哪些直连 RSS 可用在实现时逐个探测（本机已确认 36kr.com/feed、jiqizhixin.com/rss 可达；量子位 feed 本机 403、Actions 环境另测）。Google News RSS 结果自带来源名与链接，作为出处。

### 6.2 时间窗口与"昨日"
- 抓取时刻 T = 北京时间 06:00 或 18:00（UTC 22:00 / 10:00）。窗口 = [T−12h, T]，即早间版覆盖昨日 18:00 到今晨 06:00，晚间版覆盖今日 06:00 到 18:00。
- 对 RSS 的 `published` 做窗口过滤（边界留 1 小时容差，Google News pubDate 常滞后于事件）；口播措辞：早间版用"昨晚到今天凌晨/今晨"，晚间版用"今天白天/今天下午"。
- `run.py --date YYYY-MM-DD --slot am|pm` 支持重跑当天/前一天的任一时段（实时源只回溯得到最近 1–2 天）；不支持更早的历史补跑。缺省按当前北京时间自动判断 am/pm。
- 周末/节假日新闻少：条目不足配额时按实际数量生成，时长自然缩短（不硬凑），少于 4 条总新闻时生成 5–10 分钟简版。
- **跨日去重**：workflow 在发布后把本集入选条目的 `event_key`（规范化事件描述）+ 标题写入主分支 `state/recent.json`（保留最近 3 天，约 6 期）。筛选时把已报事件作为"已报道"列表传给 LLM：同一事件无实质新进展不再选；有进展（新金额、新表态、新进展）可作为"后续"选取并在稿中说明"此前我们报道过……"。

### 6.3 抓取与去重
- HTTP 用 `httpx`，超时 15s，每个源失败重试 1 次，单源失败不影响整体；记录每个源的条目数到运行日志。
- 直连 RSS 用 `feedparser`；Google News RSS 用统一解析（来自 `news.google.com/rss/search`）。
- 全文抽取：对入选条目候选（每板块按标题预筛后的前 ~40 条）用 `trafilatura` 尽力抓正文前 800 字作为 LLM 依据；抓不到就只用标题+摘要，不阻塞。
- 去重：规范化 URL（去 utm/query 跟踪参数）+ 标题归一化后相似度（字符二元组 Jaccard ≥ 0.6 或标题包含同一关键实体且相似度 ≥ 0.35）合并；最终由 LLM 在筛选调用中再做一次"同事件合并"。

### 6.4 筛选与事实抽取（DeepSeek）
- 每个板块一次 LLM 调用（`deepseek-chat`，JSON 输出，`response_format: json_object`），输入候选列表（序号、标题、来源、时间、摘要/正文片段），输出每个入选条目的结构化字段：
  - 通用：`rank`、`headline`（≤20 字）、`facts`（2–3 句关键事实，供写稿）、`source_name`、`url`、`event_date`
  - funding 额外：`company`、`field`（AI/AI4S/机器人/先进制造）、`round`、`amount`、`investors`、`what_they_do`；金额/轮次/投资方未在原文出现时填 null，**禁止编造或推测**（prompt 明确要求，输出 schema 校验，缺关键字段如公司名/金额则只能标记 `partial: true` 并在稿中只说"完成新一轮融资，金额未披露"这类有依据的表述）。
  - 每板块 rubric（prompt 文件）定义什么该收、什么不该收、重要度排序标准；阈值与配额取 `sources.yaml`。
- 所有 `url` 必须来自输入候选，校验通过否则丢弃该条（防止模型编造链接/事件）。
- 失败重试：API 报错重试 2 次（指数退避）；某板块 LLM 失败则跳过该板块并在日志/Issue 中记录，其余板块照常。

### 6.5 口播稿生成
- 每个板块一次 LLM 调用，输入该板块入选条目的结构化事实，输出 JSON：
  ```json
  {"segments": [{"speaker": "A"|"B", "text": "..."}]}
  ```
- 双主播设定：A（男声）负责开场、AI 技术圈、收尾；B（女声）负责投融资；宏观与金融由 A/B 对话交替（每段 1–3 句，自然接话，如"这条我来补充一下"）。各板块转场由 LLM 生成一句过渡。
- 口播约束（写在 prompt 并做后处理后校验）：
  - 纯口语文本：无 Markdown、无 URL、无 emoji、无括号注释、无表格；
  - 数字与单位读法：大金额写成"约 X 亿元/亿美元"，避免长串数字；英文公司名保留常见中文译名或音译（如 OpenAI→"OpenAI" 可保留，edge-tts 能读常见英文词；生僻缩写用中文读法）；
  - 每条新闻必须以"据××报道"或来源名结尾；投融资条目按"公司名 + 做什么 + 轮次 + 金额 + 投资方（如有）"顺序讲；
  - 不加评价与投资建议；不确定信息用"据报道/暂未披露"；
  - 字数目标：按板块时长 × 约 240 字/分钟（TTS 语速约 1.05x 下实测校准），允许 ±20%。整个脚本生成失败重试 1 次；仍失败则该板块降级为"只读事实列表"的兜底模板稿。
- 开场白/收尾：固定模板 + LLM 生成的 3–5 条一句话提要（取自各板块 rank 最高的条目）。
- 整集元数据：`title`（如"AI 早晚报 · 12月31日早间版｜……"）、`description`（条目清单+来源链接，写 RSS show notes）、`chapters`（板块名+起始时间，TTS 完成后按段累积时长算出）。

### 6.6 TTS 与音频合成
- edge-tts：按 segment 逐段合成 mp3（24kHz/48kbps 单声道，`rate=+5%`），并发 2–3，单段失败重试 3 次；总段数约 80–150 段。
- ffmpeg：把各段解码后按顺序拼接（段间 0.35s 静音，板块间 1.2s），统一 `loudnorm=I=-16:TP=-1.5:LRA=11`，输出 mp3 40kbps 单声道 24kHz（50 分钟约 15MB，保证任何一集 ≤ 20MB 以兼容 jsDelivr 镜像；若超过 20MB 则降到 32kbps）。失败重试 1 次。
- 产出 `episode.mp3` 与 `<date>.json`（脚本原文、条目来源清单、chapters、duration）。
- 可选 `--skip-tts` 只出稿子用于调试。

### 6.7 发布（gh-pages 分支）
- 发布物：
  - `feed.xml`：RSS 2.0 + `itunes:*` 标签（channel: title/link/description/language=zh-cn/itunes:image/itunes:author/itunes:explicit=no；item: title, description(HTML 条目清单), pubDate, guid, enclosure(url, length, type=audio/mpeg), itunes:duration, itunes:episode)；只列最近 8 集。
  - `episodes.json`：给 APK 用的精简索引（比解析 RSS 更稳）：`{"updated_at": "...", "episodes":[{"id":"2026-12-31","title":...,"date":...,"duration_sec":...,"size":...,"audio":"episodes/2026-12-31.mp3","description":...,"chapters":[...]}]}`，按日期倒序；另外每集一份不可变的 `episodes/YYYY-MM-DD.json`（内容同上单集），供 jsDelivr 缓存场景下按日期直接探测。
  - `episodes/YYYY-MM-DD.mp3`、`cover.jpg`（1400×1400，生成一张固定封面图）、`index.html`（极简网页播放页，读 episodes.json，用 `<audio>`，写在 Pages 上；镜像站把 HTML 当纯文本返回，不依赖它）。
- **保留最近 8 集**（约 120MB，兼容 jsDelivr 的单包体积限制；每天 2 集即约 4 天），更旧的删除。
- **gh-pages 历史控制**：每次发布生成一个**孤儿单提交**（无父提交）并 `git push --force` 到 `gh-pages`，彻底丢弃旧历史。未被修改的旧音频 blob 哈希不变，GitHub 不会重传，推送量只有当天新文件（~15MB）。
- 发布用 `git` 直接向 `gh-pages` 分支提交（`git push origin gh-pages`），workflow 给 `contents: write` 权限。首次需在仓库 Settings → Pages 选择 `gh-pages` 分支（一次性手动步骤，写进 README）。
- 发布失败时 workflow 失败并保留旧 feed；整次运行结果写进 Actions job summary。
- 备用镜像：同一 `gh-pages` 分支可经 `https://cdn.jsdelivr.net/gh/<owner>/<repo>@gh-pages/...` 访问，以及 `https://raw.githubusercontent.com/<owner>/<repo>/gh-pages/...`；两者各有 12h 缓存/国内可达性风险，APK 三个源地址依次尝试（可配置顺序/地址），并用按日期命名的不可变文件规避索引缓存问题。

## 7. 车机 APK 设计

### 7.1 平台与构建（关键约束：开发机 2GB 内存、无 Android 工具链）
- 纯 Android framework Java，**不用 AndroidX、不用 Gradle**：`minSdkVersion 21`，`targetSdkVersion 34`，`compileSdk 34`。Android 自带 `org.json`、`XmlPullParser`、`HttpURLConnection`、`MediaPlayer`、`MediaSession`、`Notification.MediaStyle`，足够实现全部功能。
- 构建工具链（一次性安装在开发机，写进 `android/build.sh` 与 README）：
  1. `sudo apt-get install -y openjdk-17-jdk-headless`
  2. 下载 Android cmdline-tools，`sdkmanager "build-tools;34.0.0" "platforms;android-34"`
  3. `build.sh`：`aapt2 compile` 资源 → `aapt2 link` 生成 base APK + R.java → `javac --release 8`（-J-Xmx512m）→ `d8 --release --lib android.jar`（Xmx512m）→ 打包资源与 dex → `zipalign` → `apksigner` 用自动生成的 debug keystore 签名 → `dist/news-pod.apk`。
- 构建也在 GitHub Actions 里自动跑（`android.yml`，ubuntu-latest 有 SDK，天然可构建）并把 APK 附到固定标签的 GitHub Release（`apk-latest`），作为主分发渠道；本机构建用于快速迭代。
- **签名**：一次性生成一个"一次性调试"keystore（`android/keystore/pod.p12`，口令公开写在脚本里）**提交进仓库**，本地和 CI 用同一个，保证后续新 APK 能覆盖安装（保留进度和缓存）。它不是发布到应用商店的密钥，仅用于个人侧载。
- APK 更新方式：用户想更新时手动从 Release 下载新 APK 覆盖安装（不自动更新，避免车机"未知来源"权限麻烦）。
- 不支持模拟器验证（开发机无 KVM/内存不足），APK 行为靠代码审查 + `aapt2 dump badging` / `apksigner verify` + 用户装车实测。

### 7.2 功能与界面（面向"开车时一两下点完"）
- 横屏为主（也兼容竖屏），深色高对比主题，主按钮 ≥ 56dp，正文 ≥ 20sp。
- **首页（单屏）**：
  - 顶部：最新一集卡片——日期、标题、时长、条目提要一行；主按钮 `▶ 播放 / 继续（12:34）`；副按钮 `刷新`、`设置`。
  - 中部：播放控制条（播放/暂停、快退 15s、快进 30s、上一集、下一集、进度条与时间）。
  - 下部：历史节目列表（最近 8 集，每集显示日期+早/晚、时长、是否已下载、已听进度），点击即下载并播放。
  - 状态提示：未联网/下载中（百分比）/下载失败可重试。
- **后台播放**：`PlayerService` 前台服务 + `MediaSession`（播放/暂停/上下集/seek 回调 + 元数据），通知栏用 `Notification.MediaStyle`，蓝牙/方向盘媒体键可用。音频焦点：`AudioManager.requestAudioFocus`（音乐流 USAGE_MEDIA），被导航语音/来电打断时暂停，结束后 `AUDIOFOCUS_GAIN` 恢复（短暂 `LOSS_TRANSIENT` 恢复，`LOSS` 不恢复）。处理耳机/蓝牙断开（`ACTION_AUDIO_BECOMING_NOISY` 暂停）。
- **缓存与下载**：
  - 音频下载到 `getExternalFilesDir("episodes")`（无需存储权限）；`episodes.json` 缓存在应用私有目录。
  - 刷新 = 拉 `episodes.json`（主源失败自动试镜像源；都失败用本地缓存并提示）；发现新集时自动后台下载最新一集（在设置里可关"自动下载最新一集"，默认开）。
  - 磁盘上限 800MB：超出时按最旧且非当前播放的已下载集清理。
  - 播放前若未下载完则显示下载进度，下载完成自动开播；下载用 Range 断点续传（简单实现：临时文件 + 续传头，失败重试 2 次）。
- **续播**：每集进度按 episode id 存 SharedPreferences（每 5s 及暂停/退出时写）；再次打开显示"继续播放（mm:ss）"；播放到 95% 视为听完，下次从头。播放完自动切下一集（若有）。
- **设置**：订阅源地址列表（默认依次为 Pages / raw.githubusercontent / jsDelivr 的 `episodes.json`；可达性实测后调整）、自动下载最新一集、播放速度（0.9x/1.0x/1.1x/1.25x，用 MediaPlayer PlaybackParams）、清除缓存。首页显示当前使用的源（便于排查哪条线路通）。
- **健壮性**：所有网络/IO 异常见 toast/状态文字，不崩溃；无权限（API 33+ 通知权限请求一次，拒绝也能播放只是无通知）；`android:usesCleartextTraffic=false`（全 https）；启动时检查更新仅做一次（上次检查 < 30 分钟则跳过，手动刷新不受限）。
- 包名：`com.aipod.news`；应用名"AI 早晚报"（暂名，可改）；版本号 1。

### 7.3 APK 验收
- `apksigner verify` 通过、`aapt2 dump badging` 显示 minSdk 21 / targetSdk 34 / 无第三方权限。
- 用 `feed.xml` 和 `episodes.json` 在桌面浏览器 `index.html` 试听验证音频可播。
- 用户装车实测：能刷新出最新集、点一次开始播、锁屏/切后台不断播、熄火重开后能续播。

## 8. 失败与降级策略
- 单源抓取失败：跳过并记录；全部源失败：本次不发布，发失败通知（Actions 默认邮件 + job summary）。
- 某板块 LLM 失败：跳过该板块，其余正常；若总条目 < 4，出简版。
- TTS 单段失败：重试 3 次；仍失败则该段替换为静音并记录，不阻断整集。
- 发布失败：旧 `feed.xml` 保持不动。
- Actions 定时任务可能延迟几分钟到几十分钟（GitHub 限制），06:00 / 18:00 是目标而非保证；若早间版延迟，上午稍晚或午休时也能听到，晚间版同理。
- 不会向用户推送"今日无更新"；APK 只显示已有最新集。

## 9. 成本与耗时
- DeepSeek：每集约 15–25 万输入 token（含候选摘要）+ 2 万输出，按当前价约 ¥0.3–1 / 天。
- Actions：每天 2 次（06:00 / 18:00 CST）、每次约 15–25 分钟，公开仓库免费额度足够。
- 仓库体积：8 集 × ~15MB + 代码 ≈ 120MB；gh-pages 只保留单次提交，历史不增长。
- edge-tts 免费。

## 10. 验证方式
- pipeline 单测（pytest）：时间窗口过滤、标题去重合并、funding 字段缺失不编造、RSS 生成合法性、脚本 JSON 校验与后处理（去 Markdown/URL）。
- 端到端：本地用 `--date` 跑真实一天（需用户提供 `DEEPSEEK_API_KEY`），`ffprobe` 校验时长 45–55 分钟、大小 ≤ 25MB；人工抽听前 2 分钟检查口播质量；`index.html` 浏览器试听。
- APK：本机 `build.sh` 产出并校验签名/清单；Actions 产出 Release；用户装车实测。

## 11. 需要用户提供 / 一次性手动步骤
1. 一个 GitHub 仓库（公开），并把本机 git 推送凭据（或 `gh auth login` / PAT）配好；仓库 Pages 设为从 `gh-pages` 分支发布。
2. `DEEPSEEK_API_KEY`（GitHub 仓库 Secret，本地 `.env` 供首次试跑）。

## 12. 暂定项与我做的决定（用户可改）
- 节目名暂定"AI 早晚报"；音色 `YunxiNeural` + `XiaoxiaoNeural`，语速 +5%。
- 每天 2 集（06:00 早间版 / 18:00 晚间版，含周末），每集覆盖此前 12 小时；新闻少则简版。
- 只保留最近 8 集（约 4 天）；音频 40kbps 单声道，单集 ≤ 20MB。
- 跨日去重保留最近 3 天已报事件状态（`state/recent.json` 提交在主分支）。
- APK 采用"先下载后播放"而非边下边播（车机网络抖动时更稳，15MB 下载通常 <15 秒）。
- 源地址顺序 Pages → raw → jsDelivr，APK 自动依次尝试；若用户在中国车机上发现 Pages 直连可用则无需调整。
- 中文媒体直连 RSS 的确切可用清单在实现时探测后定稿（配置化）。
