# AI 早晚报（news-pod）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 每天北京时间 06:00 / 18:00 各自动产出一集 45–55 分钟的双主播中文新闻播客（AI 技术圈、国内 AI/AI4S/机器人/先进制造投融资、世界宏观与政治、国内金融），经 GitHub Actions 发布到 `gh-pages`（播客 RSS + MP3 + 网页播放页），并提供一个纯框架 Java 的 Android 车机 APK 下载/缓存/续播。

**Architecture:** Python 流水线（抓取 → 12 小时窗口过滤 → 去重 → DeepSeek 筛选抽取 → DeepSeek 口播稿 → edge-tts + ffmpeg 合成 → 生成 RSS/episodes.json → 孤儿单提交强推 `gh-pages`）。APK 读取 `episodes.json`（Pages → raw.githubusercontent → jsDelivr 依次尝试），下载 MP3 到应用私有目录并用 MediaPlayer + MediaSession 前台服务播放。

**Tech Stack:** Python 3.12（httpx, feedparser, PyYAML, edge-tts, trafilatura, pytest）、ffmpeg、DeepSeek Chat API（OpenAI 兼容）、GitHub Actions + GitHub Pages、Android framework Java（minSdk 21 / targetSdk 34，无 Gradle / AndroidX），构建用 aapt2 + javac + d8 + zipalign + apksigner。

**Spec:** `docs/superpowers/specs/2026-12-31-ai-news-pod-design.md`

## Global Constraints

- 集标识 `YYYY-MM-DD-am` / `YYYY-MM-DD-pm`；窗口 = [T−12h, T]，T 为北京时间 06:00 或 18:00，边界容差 60 分钟。时区一律用 `zoneinfo.ZoneInfo("Asia/Shanghai")`。
- 板块与配额（`sources.yaml` 可改）：`ai_tech` 8–12 条/约 15 分钟；`funding` 8–12 条/约 15 分钟；`macro` 5–7 条/约 10 分钟；`cn_finance` 5–8 条/约 8 分钟。总条数 < 4 时出 5–10 分钟简版。
- 口播稿纯文本：无 Markdown、URL、emoji、括号注释；每条带来源（"据××报道"）；投融资按"公司 + 做什么 + 轮次 + 金额 + 投资方"；金额/轮次/投资方原文没有就填 `null` 且不得推测；所有 `url` 必须来自输入候选。
- 音色 `zh-CN-YunxiNeural`（A/男）、`zh-CN-XiaoxiaoNeural`（B/女），`rate=+5%`；输出 MP3 40kbps 单声道 24kHz，单集 ≤ 20MB（超了降 32kbps），目标时长 45–55 分钟。
- 只保留最近 8 集；`gh-pages` 每次发布为无父提交的孤儿提交并 `git push --force`。
- 仓库公开；APK 包名 `com.aipod.news`，应用名 `AI 早晚报`，minSdk 21，targetSdk 34，无 third-party 依赖，无 GMS。
- `state/recent.json` 保留最近 3 天已报事件，由 workflow 提交回 `main`。
- 一次性签名密钥：`android/keystore/pod.p12`（storepass/keypass `android`，alias `pod`），提交进仓库。
- 密钥不写入代码：本地 `.env`（`DEEPSEEK_API_KEY`），CI 用仓库 Secret，`.gitignore` 排除 `.env`。

## Review Focus

1. **RSS 时间与异常源**：`published` 缺失、时区错乱、单个源超时/返回 HTML 错误页时，期望：无日期条目被丢弃，单源失败记录日志后继续，其余源正常进入筛选。
2. **LLM 输出不可信**：DeepSeek 返回非 JSON、字段缺失、编造的 URL/金额/投资方时，期望：校验后丢弃非法条目或保留为 `partial` 且口播只说有依据的话，整集不因单板块解析失败而中断。
3. **TTS/合成部分失败**：某段 edge-tts 重试耗尽、单段文本过长、ffmpeg 输出超 20MB 时，期望：该段用静音占位并记录，整集仍产出；超限自动降码率。
4. **APK 播放与生命周期**：下载中切集、来电/导航抢音频焦点、蓝牙断开、本地文件损坏/被清理、进程被杀后重开时，期望：不崩溃，状态与续播进度正确（听到 ≥95% 视为听完）。
5. **发布边界**：`gh-pages` 分支首次不存在、推送被拒、发布中断、旧集清理后仍被 feed 引用时，期望：首次自动创建孤儿分支；推送失败重试一次后报错且旧 feed 不变；feed/episodes.json/索引中不出现已删除的文件。

---

### Task 1: 项目骨架、配置与模型

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `pipeline/__init__.py`, `pipeline/config/sources.yaml`, `pipeline/config.py`, `pipeline/models.py`, `tests/test_config.py`, `tests/test_models.py`

**Interfaces:**
- Produces: `pipeline/models.py`:
  - `@dataclass Item(section: str, title: str, url: str, source: str, published: datetime, snippet: str = "", content: str = "")`（`published` 为 UTC aware datetime）
  - `@dataclass SelectedItem(section: str, rank: int, headline: str, facts: str, source_name: str, url: str, event_key: str, event_date: str | None = None, is_followup: bool = False, extra: dict = field(default_factory=dict))`
  - `@dataclass Segment(speaker: str, text: str, section: str)`
  - `@dataclass EpisodeScript(episode_id: str, date: str, slot: str, title: str, description: str, segments: list[Segment], sources: list[dict], event_keys: list[str])`
  - `@dataclass SectionConfig(id: str, display_name: str, quota_min: int, quota_max: int, target_minutes: int, host: str, queries: list[dict], feeds: list[dict])`，`queries` 元素 `{"q": str, "lang": "zh"|"en"}`，`feeds` 元素 `{"name": str, "url": str}`
  - `@dataclass AppConfig(llm: dict, window: dict, tts: dict, publish: dict, sections: dict[str, SectionConfig])`
- Produces: `pipeline/config.py: def load_config(path: str | Path = "pipeline/config/sources.yaml") -> AppConfig`、`def episode_id_for(dt: datetime) -> tuple[str, str]`（返回 `("YYYY-MM-DD", "am"|"pm")`，dt 按 Asia/Shanghai 解释：hour<12 → am，其余 pm）、`def window_for(date: str, slot: str) -> tuple[datetime, datetime]`（UTC aware，[T−12h, T]）。
- `sources.yaml` 必须含四个板块及设计文档 §6.1 的种子查询/源，至少：`ai_tech` 含机器之心 `https://www.jiqizhixin.com/rss`、36氪 `https://36kr.com/feed` 及中英查询；`funding` 含"AI 融资 / 具身智能 融资 / 人形机器人 融资 / AI4S 融资 / 先进制造 融资 / 半导体 融资"查询；`macro` 含美联储、地缘政治、全球经济中英查询；`cn_finance` 含 A股、证监会、央行 货币政策、银行、券商、保险查询。`publish.base_url` 先用占位 `https://OWNER.github.io/REPO`，`publish.show_title: "AI 早晚报"`、`keep_episodes: 8`。

- [ ] **Step 1:** `git init`；写 `.gitignore`（`.venv/`, `__pycache__/`, `.env`, `dist/`, `build/`, `*.pyc`, `.pytest_cache/`）与 `pyproject.toml`（deps: `httpx`, `feedparser`, `PyYAML`, `edge-tts`, `trafilatura`, `python-dateutil`; dev: `pytest`）。创建 venv 并安装。
- [ ] **Step 2:** 写失败测试 `tests/test_config.py`：
  - `test_window_for_am`: `window_for("2026-12-31", "am")` → `(2026-12-30 10:00 UTC, 2026-12-30 22:00 UTC)`；
  - `test_window_for_pm` → `(2026-12-30 22:00 UTC, 2026-12-31 10:00 UTC)`；
  - `test_episode_id_for`：北京时间 2026-12-31 06:00 → `("2026-12-31","am")`，18:00 → `("2026-12-31","pm")`；
  - `test_load_config_has_four_sections`：四板块 id、host 值、`quota_max >= quota_min`。
- [ ] **Step 3:** 运行 `pytest tests/test_config.py -v`，确认失败（模块不存在）。
- [ ] **Step 4:** 实现 `models.py`、`sources.yaml`、`config.py` 使测试通过；再写 `tests/test_models.py` 验证 dataclass 默认值与 `AppConfig.sections` 键类型。
- [ ] **Step 5:** `pytest tests/test_config.py tests/test_models.py -v` 全绿；`git add -A && git commit -m "chore: scaffold pipeline config and models"`。

### Task 2: 抓取与时间窗口

**Files:**
- Create: `pipeline/fetch.py`, `tests/test_fetch.py`, `tests/fixtures/gn_sample.xml`, `tests/fixtures/rss_sample.xml`
- Test: `tests/test_fetch.py`

**Interfaces:**
- Produces: `build_gn_url(query: dict) -> str`（lang=zh: `https://news.google.com/rss/search?q={quote(q)}&hl=zh-CN&gl=CN&ceid=CN:zh-Hans`；lang=en: `hl=en-US&gl=US&ceid=US:en`）
- Produces: `in_window(published: datetime | None, start: datetime, end: datetime, tolerance_minutes: int = 60) -> bool`（None → False；UTC 比较，允许 `start - tol <= p <= end + tol` 之外的边界放宽）
- Produces: `parse_feed(xml: bytes | str, source_name: str, section: str) -> list[Item]`（兼容 RSS/Atom 经 feedparser；source 优先条目自带 source 字段否则 source_name；`published` 解析为 UTC aware，缺失或无法解析 → 丢弃；`snippet` 取 summary 纯文本截断 300 字）
- Produces: `fetch_feed(url: str, timeout: float = 15) -> bytes`（httpx，UA `Mozilla/5.0 (compatible; AIPodBot/1.0)`，1 次重试，异常抛 `FetchError`）
- Produces: `fetch_section(section: SectionConfig, start: datetime, end: datetime, tolerance_minutes: int = 60, *, fetch=..., log=...) -> list[Item]`（抓全部 queries + feeds，单源失败记录并继续；结果按 `in_window` 过滤，再经 `dedup_items` 合并）
- Produces: `enrich_content(item: Item, timeout: float = 10) -> None`（trafilatura 尽力抽取正文写 `item.content`，截断 800 字；失败静默返回；只对候选前 N 条调用由 run.py 决定）

- [ ] **Step 1:** 写失败测试：
  - `test_in_window_boundaries`（含 None、容差内外）；
  - `test_parse_feed_drops_missing_date`（fixture 含一条无 pubDate）；
  - `test_parse_feed_google_news_source_name`（使用 `<source>` 字段）；
  - `test_fetch_section_continues_on_source_error`（注入 fake fetch 对第一个 URL 抛 `FetchError`，断言其余源结果仍在）；
  - `test_build_gn_url_encodes_query`。
- [ ] **Step 2:** 运行确认失败。
- [ ] **Step 3:** 实现 `fetch.py`（feedparser 用 `parse(xml)`；google news 条目 `source` 从 `entry.source.title` 取）。测试通过。
- [ ] **Step 4:** `pytest tests/test_fetch.py -v` 全绿；commit `feat: add feed fetching with 12h window filtering`。

### Task 3: 去重、内容抽取辅助与跨期状态

**Files:**
- Create: `pipeline/dedup.py`, `pipeline/state.py`, `tests/test_dedup.py`, `tests/test_state.py`

**Interfaces:**
- Produces: `canonical_url(url: str) -> str`（scheme/host 小写，去 `utm_*`/`fbclid`/`gclid`/`ref` 等跟踪参数并排序查询串，去 fragment，末尾 `/` 归一）
- Produces: `title_similarity(a: str, b: str) -> float`（小写去标点空白后字符二元组 Jaccard；完全相同返回 1.0）
- Produces: `dedup_items(items: list[Item], threshold: float = 0.6) -> list[Item]`（canonical URL 相同或相似度 ≥ threshold 视为重复；保留首次出现项，若后续项 `content`/`snippet` 更长则拷贝其内容）
- Produces: `pipeline/state.py`:
  - `load_recent(path: Path, now: datetime, keep_days: int = 3) -> list[dict]`（返回未过期记录 `[{"event_key","headline","episode_id","date"}]`；文件不存在返回 `[]`；损坏 JSON 返回 `[]`）
  - `update_recent(path: Path, episode_id: str, date: str, selected: list[SelectedItem], now: datetime, keep_days: int = 3) -> None`（按 episode_id 覆盖同集记录、追加、过滤过期、原子写）

- [ ] **Step 1:** 写失败测试：URL 跟踪参数归一、相同标题不同来源合并、`load_recent` 过期过滤与损坏 JSON、`update_recent` 同 episode 覆盖与原子性（写临时文件后 replace）。
- [ ] **Step 2:** 运行确认失败 → 实现 → 通过；commit `feat: add dedup and cross-episode seen state`。

### Task 4: DeepSeek 客户端与筛选抽取

**Files:**
- Create: `pipeline/llm.py`, `pipeline/select.py`, `pipeline/prompts/select_common.md`, `pipeline/prompts/select_funding.md`, `pipeline/prompts/select_ai_tech.md`, `pipeline/prompts/select_macro.md`, `pipeline/prompts/select_cn_finance.md`, `tests/test_select.py`

**Interfaces:**
- Produces: `pipeline/llm.py`:
  - `class LLMError(Exception)`
  - `class LLMClient: def __init__(self, cfg: dict, api_key: str | None = None); def chat_json(self, system: str, user: str) -> dict`（POST `{base_url}/chat/completions`，`model`、`temperature`、`response_format={"type":"json_object"}`、`Authorization: Bearer`，超时取 cfg，连接/5xx/429 重试 2 次指数退避；解析失败抛 `LLMError`）
  - `def extract_json(text: str) -> dict`（允许 ```json 围栏，截取首个 `{` 到末个 `}` 后 `json.loads`，失败抛 `LLMError`）
- Produces: `pipeline/select.py`:
  - `class LLMProtocol(Protocol): def chat_json(self, system: str, user: str) -> dict`
  - `def build_select_prompt(section: SectionConfig, items: list[Item], recent: list[dict]) -> tuple[str, str]`（候选每行 `[i] 标题 | 来源 | 时间 | 摘要`，附最近已报列表与 quotas）
  - `def validate_selected(section_id: str, raw: dict, items: list[Item], quota_max: int, quota_min: int) -> list[SelectedItem]`（校验：`url` 必须等于某候选 `url`（按 canonical_url 比）；`headline/facts/event_key` 非空；funding 的 `extra` 含 `company/field/round/amount/investors/what_they_do`，缺失字段为 None 且若 `company` 或 `facts` 缺失则丢弃；`rank` 排序截断 quota_max）
  - `def select_items(section: SectionConfig, items: list[Item], recent: list[dict], llm: LLMProtocol, prompts_dir: Path) -> list[SelectedItem]`（无候选返回 `[]`；LLM 抛错向上传播由 run.py 捕获；读取该 section 的 select prompt：`select_common.md` + `select_<section.id>.md`）
- prompt 内容要求：通用部分规定 JSON 结构 `{"items":[{"url","headline","facts","source_name","event_key","event_date","is_followup","funding":{...}?}]}`、同事件合并、不得编造、已报事件无新进展不选；`select_funding.md` 规定投融资字段与"未披露填 null"；其余各板块给收/不收标准。

- [ ] **Step 1:** 写失败测试（用 FakeLLM 返回 dict，不打真实网络）：
  - `test_extract_json_handles_code_fence`
  - `test_validate_drops_unknown_url`（LLM 编造 url → 被丢弃）
  - `test_validate_funding_missing_amount_kept_with_null`（amount 缺失保留为 None，不补数字）
  - `test_validate_funding_missing_company_dropped`
  - `test_validate_sorts_and_truncates_to_quota`
  - `test_select_items_empty_candidates_skips_llm`
  - `test_llm_client_retries_then_raises`（monkeypatch httpx 抛 `httpx.ConnectError` 两次 → 第三次仍失败抛 LLMError）
- [ ] **Step 2:** 运行失败 → 实现 → 通过；commit `feat: add DeepSeek selection with strict validation`。

### Task 5: 口播稿生成、清洗与兜底

**Files:**
- Create: `pipeline/script.py`, `pipeline/prompts/script_common.md`, `pipeline/prompts/script_section.md`, `pipeline/prompts/script_intro_outro.md`, `tests/test_script.py`

**Interfaces:**
- Produces: `sanitize_tts_text(text: str) -> str`（去 Markdown 标记 `*#>`、URL、emoji/符号区、方括号圆括号注释内容保留文字、合并空白；保留中文标点）
- Produces: `fallback_section_segments(section_name: str, host: str, items: list[SelectedItem]) -> list[Segment]`（模板："下面播报……" + 每条"据{source_name}报道，{headline}。{facts}"）
- Produces: `build_script(episode_id: str, date: str, slot: str, selected: dict[str, list[SelectedItem]], cfg: AppConfig, llm: LLMProtocol, prompts_dir: Path, log=...) -> EpisodeScript`
  - 每板块：调用 LLM（`script_section.md` + 板块条目事实 + 目标字数 ≈ target_minutes × 240）→ 期望 `{"segments":[{"speaker":"A"|"B","text":...}]}`；校验 speaker ∈ {A,B}、text 非空；清洗后若板块总字数 < 0.4 × 目标或调用失败重试 1 次，仍失败用兜底模板。
  - 开场/收尾：`script_intro_outro.md` 生成 `{"intro":[{"speaker","text"}],"outro":[...]}`，输入为各板块 top 条目 headline；失败用固定模板。
  - 按板块顺序 `ai_tech, funding, macro, cn_finance` 拼接，跳过无条目的板块；`sources` 汇总 `{section, headline, source_name, url}`；`event_keys` 为选中项 event_key。
- Produces: `estimate_chars(segments) -> int`、`total_chars(script) -> int`。

- [ ] **Step 1:** 写失败测试：
  - `test_sanitize_strips_markdown_urls_emoji`
  - `test_build_script_orders_sections_and_skips_empty`
  - `test_build_script_falls_back_on_llm_error`（LLM 抛 LLMError → 兜底模板且带来源名）
  - `test_build_script_rejects_bad_speaker_and_retries`
  - `test_intro_outro_failure_uses_template`
- [ ] **Step 2:** 失败 → 实现 → 通过；commit `feat: add spoken script generation with fallbacks`。

### Task 6: TTS 合成与音频处理

**Files:**
- Create: `pipeline/tts.py`, `tests/test_tts.py`

**Interfaces:**
- Produces: `split_for_tts(text: str, max_chars: int = 280) -> list[str]`（按句号/问号/感叹号/分号切分再合并到 ≤ max_chars）
- Produces: `async def synth_text(text: str, voice: str, rate: str, out_path: Path, *, communicate_cls=..., retries: int = 3) -> None`（edge_tts.Communicate(text, voice, rate=rate).save(str(out_path))；异常重试，仍失败抛 `TTSError`）
- Produces: `def build_audio(segments: list[Segment], out_mp3: Path, cfg: AppConfig, work_dir: Path, *, synth=..., log=...) -> float`（逐段合成（同 voice 合并保持顺序，段间 0.35s、板块间 1.2s 静音），单段失败写该时长静音 mp3 并记录；ffmpeg 拼接 + `loudnorm=I=-16:TP=-1.5:LRA=11` 输出 24kHz/40kbps 单声道；若输出 > `tts.max_bytes` 用 32kbps 重编；返回 `probe_duration(out_mp3)` 秒）
- Produces: `def probe_duration(path: Path) -> float`（ffprobe json 解析 format.duration）

- [ ] **Step 1:** 写失败测试：
  - `test_split_for_tts_respects_max_chars_and_punctuation`
  - `test_build_audio_concatenates_and_reports_duration`（用 ffmpeg 生成 2 段各 0.5s 静音作 fake synth 输出，断言 out_mp3 存在、duration 在 1.0–4.0s、采样率 24000、单声道；要求本机 ffmpeg/ffprobe 已装——已确认 `/usr/bin/ffmpeg`）
  - `test_build_audio_placeholder_on_segment_failure`（fake synth 第一段抛 TTSError → 仍产出音频）
  - `test_build_audio_downgrades_bitrate_over_limit`（把 `cfg.tts["max_bytes"]` 设极小值触发 32kbps 分支，断言码率字符串或文件大小降级）
- [ ] **Step 2:** 失败 → 实现 → 通过；commit `feat: add edge-tts synthesis and ffmpeg assembly`。

### Task 7: 发布（RSS、索引、网页、裁剪、orphan 推送）

**Files:**
- Create: `pipeline/publish.py`, `web/index.html`, `web/cover.jpg`（880×880 纯色+文字占位，脚本或 Pillow 生成一次并提交）, `tests/test_publish.py`

**Interfaces:**
- Produces: `episode_to_dict(script: EpisodeScript, audio_rel: str, duration_sec: float, size: int, chapters: list[dict]) -> dict`（键：`id,title,date,slot,description,audio,duration_sec,size,chapters,sources`）
- Produces: `write_episodes_json(episodes: list[dict], out_dir: Path, cfg: AppConfig) -> None`（`episodes.json` = `{"updated_at": iso, "episodes": [...]}` 按 `(date, slot)` 倒序；同时写 `episodes/<id>.json` 单集不可变 JSON）
- Produces: `write_feed(episodes: list[dict], out_dir: Path, cfg: AppConfig) -> None`（RSS 2.0 + itunes 命名空间；enclosure url = `{base_url}/episodes/{id}.mp3`，length=size，type=`audio/mpeg`；item 的 guid 为 `{base_url}/episodes/{id}.mp3`；description 为 HTML 列出来源链接）
- Produces: `write_index_html(out_dir: Path, template_path: Path) -> None`（拷贝模板；模板用 fetch('episodes.json') + `<audio controls>` 列表）
- Produces: `prune_episodes(out_dir: Path, keep: int) -> None`（按 `(date, slot)` 保留最新 keep 集的 `.mp3` 与单集 `.json`；episodes.json/feed 只引用保留集）
- Produces: `publish_gh_pages(out_dir: Path, cfg: AppConfig, repo_dir: Path, run_git=...) -> None`（在临时目录 clone/fetch `gh-pages`（不存在则新建孤儿分支），清空工作区后拷入 out_dir 内容，`git checkout --orphan` 等价操作 → 单提交 → `git push --force origin gh-pages`，失败重试 1 次）

- [ ] **Step 1:** 写失败测试：
  - `test_feed_contains_itunes_and_enclosure`（解析输出 XML 校验 channel/item/enclosure/iTunes duration）
  - `test_feed_and_index_only_reference_pruned_episodes`（3 集 keep=2 → 最旧 mp3 与 json 被删且 feed 无其 id）
  - `test_episodes_json_sorted_desc_and_immutable_per_episode_file`
  - `test_orphan_push_is_single_commit`（用本地裸仓库 + monkeypatch `git` 命令或真实子进程，断言 push 后目标分支 `git log --oneline` 仅 1 条、旧 mp3 不在树中）
- [ ] **Step 2:** 失败 → 实现 → 通过；commit `feat: add RSS publishing with orphan gh-pages branch`。

### Task 8: 编排入口与端到端集成测试

**Files:**
- Create: `pipeline/run.py`, `tests/test_run.py`, `scripts/local_demo.sh`（可选）

**Interfaces:**
- Produces: `pipeline/run.py` CLI：`python -m pipeline.run [--date YYYY-MM-DD] [--slot am|pm] [--config PATH] [--out-dir PATH=dist] [--work-dir PATH] [--no-publish] [--skip-tts] [--keep-dir DIR]`；无 `--slot` 时按当前北京时间判断（hour<12→am）；读取配置、加载 key（参数/env/`.env` 文件，仅本地读 `.env`）。
- Produces: `def run_pipeline(cfg: AppConfig, date: str, slot: str, out_dir: Path, work_dir: Path, *, publish: bool = True, skip_tts: bool = False, llm: LLMProtocol | None = None, repo_dir: Path | None = None, log=...) -> int`（返回 0 成功；抓取全部失败或总条目 0 → 返回 2 且不发布；单板块失败跳过并继续；写 `run_summary.md` 到 Actions summary 环境变量 `GITHUB_STEP_SUMMARY` 存在时追加；`state/recent.json` 在主分支仓库根，发布成功后更新）。
- 流程：`fetch_section` → 候选按 `(section, rank)` 预筛标题 → `enrich_content` 前 20 条/板块 → `select_items` → `build_script` → `build_audio` → 组装 `episode_to_dict` + chapters → `write_*` → `prune_episodes` → `publish_gh_pages` → `update_recent`。

- [ ] **Step 1:** 写失败测试：用 fixture feed + FakeLLM + 真实 ffmpeg 合成 2 段短音频，`--skip-tts` 之外跑完整 `run_pipeline(..., publish=False)`，断言 `out_dir` 出现 `feed.xml`、`episodes.json`、`episodes/<id>.mp3`、`episodes/<id>.json`、`index.html`；断言总条目 0 时返回 2 且 out_dir 无新文件；断言单板块 LLM 抛错时仍成功且 summary 记录该板块失败。
- [ ] **Step 2:** 失败 → 实现 → 通过；commit `feat: add pipeline orchestrator`。

### Task 9: GitHub Actions 定时工作流与仓库配置文档

**Files:**
- Create: `.github/workflows/daily.yml`, `README.md`, `.env.example`
- Modify: `pipeline/config/sources.yaml`（`publish.base_url` 填入实际仓库地址——需要用户 GitHub 仓库后填）

**Interfaces:**
- `daily.yml`：`on.schedule: [{cron: '0 22 * * *'}, {cron: '0 10 * * *'}]` + `workflow_dispatch.inputs: {date, slot}`；`permissions: contents: write`；步骤：checkout（fetch-depth 0）、setup-python 3.12、`pip install -e .`（或 `pip install -r` 由 pyproject 推导）、`python -m pipeline.run`（env `DEEPSEEK_API_KEY: ${{ secrets.DEEPSEEK_API_KEY }}`），然后 `git add state/recent.json && git commit && git push`（仅当变化；带 `[skip ci]`）。
- `README.md`：一次性步骤清单——建公开仓库、设 Secret `DEEPSEEK_API_KEY`、Settings→Pages 选 `gh-pages` 分支、手动触发第一次 run、下载 APK（Task 14 的 Release）、车机安装与订阅源排查。

- [ ] **Step 1:** 写 workflow 与 README；`python -c "import yaml; yaml.safe_load(open('.github/workflows/daily.yml'))"` 校验 YAML 合法。
- [ ] **Step 2:** commit `ci: add twice-daily pipeline workflow and setup docs`。

### Task 10: Android 工具链与空壳 APK 构建

**Files:**
- Create: `android/AndroidManifest.xml`, `android/res/values/strings.xml`, `android/res/values/colors.xml`, `android/res/values/styles.xml`, `android/res/layout/activity_main.xml`, `android/res/drawable/ic_launcher.xml`, `android/src/com/aipod/news/MainActivity.java`, `android/build.sh`, `android/keystore/pod.p12`

**Interfaces:**
- `android/build.sh`：环境变量 `ANDROID_HOME`（默认 `$HOME/android-sdk`）、`BUILD_TOOLS=34.0.0`；输出 `dist/news-pod.apk`；内部 `keytool` 若 keystore 不存在则生成。步骤：aapt2 compile `res/` → aapt2 link（`--min-sdk-version 21 --target-sdk-version 34 --version-code 1 --version-name 1.0 --java build/gen`）→ `javac --release 8 -J-Xmx512m -cp $ANDROID_HOME/platforms/android-34/android.jar -d build/classes $(find build/gen src -name '*.java')` → `d8 --release --min-api 21 --lib android.jar --output build/dex $(find build/classes -name '*.class')` → 拷贝 base apk + `zip -j` 加 `classes.dex` → `zipalign -f 4` → `apksigner sign --ks android/keystore/pod.p12 --ks-pass pass:android --key-pass pass:android --ks-key-alias pod`。
- `AndroidManifest.xml`：`package="com.aipod.news"`（或 namespace 经 aapt2 设置），`application android:label="@string/app_name" android:theme="@style/AppTheme" android:icon="@drawable/ic_launcher" android:usesCleartextTraffic="false"`，`MainActivity`（`exported=true`, `launcher` intent-filter，`configChanges="orientation|screenSize|keyboardHidden"`），`PlayerService`（`exported=false`, `foregroundServiceType="mediaPlayback"`）；权限 `INTERNET`, `FOREGROUND_SERVICE`, `FOREGROUND_SERVICE_MEDIA_PLAYBACK`, `POST_NOTIFICATIONS`, `WAKE_LOCK`。
- 主题：深色高对比、无 ActionBar（`android:Theme.Material.NoActionBar` 或 `Theme.DeviceDefault.NoActionBar`），`strings.xml`：`app_name=AI 早晚报`。

- [ ] **Step 1:** 本机安装工具链：`sudo apt-get update && sudo apt-get install -y openjdk-17-jdk-headless unzip`；下载 cmdline-tools 到 `~/android-sdk/cmdline-tools/latest`；`yes | sdkmanager --licenses`；`sdkmanager "platforms;android-34" "build-tools;34.0.0"`（JDK 选项加 `-Xmx512m` 以适配 2GB 内存）。
- [ ] **Step 2:** 生成 keystore 并提交；写 `build.sh` 与最小 `MainActivity`（仅显示标题文本）。
- [ ] **Step 3:** 运行 `bash android/build.sh`；验证：`aapt2 dump badging dist/news-pod.apk | grep -E 'package|sdkVersion'` 显示 minSdk 21 / targetSdk 34，`apksigner verify --verbose dist/news-pod.apk` 输出 `Verifies`。commit `feat(android): add framework-only build toolchain`。

### Task 11: APK 数据层（索引解析、源回退、下载与缓存）

**Files:**
- Create: `android/src/com/aipod/news/Episode.java`, `FeedStore.java`, `Downloader.java`, `ProgressStore.java`, `Http.java`

**Interfaces:**
- `Episode.java`：字段 `String id,title,date,slot,description,audio; long durationSec; long size;` + `static Episode fromJson(JSONObject)`、`static List<Episode> parseEpisodes(String json)`（解析 `episodes` 数组，跳过非法条目）。
- `Http.java`：`static HttpURLConnection open(String url, int connectTimeoutMs, int readTimeoutMs)`；`static String getString(String url, int timeoutMs)`（跟随重定向，2xx 返回体，否则抛 `IOException`）。
- `FeedStore.java`：`FeedStore(Context ctx, List<String> baseUrls)`；`List<Episode> loadCached()`；`List<Episode> refresh()`（依次 GET `{base}/episodes.json`，首个成功写缓存文件 `filesDir/episodes.json` 并记录 `lastSource`；全部失败抛 `IOException` 且保留缓存）；`String lastSource()`；`File audioFile(String id)`（`getExternalFilesDir("episodes")/<id>.mp3`，目录不存在时创建，失败回退 `filesDir/episodes`）。
- `Downloader.java`：`interface Listener { void onProgress(int percent); }`；`static boolean download(String url, File target, Listener l)`（下载到 `target.part`，已存在部分用 `Range: bytes=N-` 续传，HTTP 206 追加否则重下；校验 Content-Length/最终大小与 episode.size 相差 ≤ 1% 或完成；成功后 rename；失败重试 2 次；异常返回 false）。
- `ProgressStore.java`：`long getPosition(String id)`、`void setPosition(String id, long posMs)`、`void clear(String id)`、`boolean isFinished(String id, long durationMs)`（≥95% 视为听完）。
- 默认源列表（常量放 `MainActivity` 或 `Config.java`）：`https://OWNER.github.io/REPO`、`https://raw.githubusercontent.com/OWNER/REPO/gh-pages`、`https://cdn.jsdelivr.net/gh/OWNER/REPO@gh-pages`（用户仓库确定后替换，存 `res/values/strings.xml` 的 `default_sources` 数组）。

- [ ] **Step 1:** 写代码并在 `build.sh` 下编译通过（`bash android/build.sh` 无 javac 错误）。
- [ ] **Step 2:** commit `feat(android): add feed, download and progress data layer`。

### Task 12: APK 播放服务（MediaPlayer、MediaSession、通知、音频焦点）

**Files:**
- Create: `android/src/com/aipod/news/PlayerService.java`, `PlayerBinder.java`（或内嵌 Binder 接口）
- Modify: `android/AndroidManifest.xml`（已声明 service）

**Interfaces:**
- `PlayerService extends Service`，本地 Binder 提供：`void playEpisode(Episode ep, int index)`（同一 ep 且未听完则 seek 到 `ProgressStore` 位置续播；下载由 Activity 负责完成后再调用或 service 内部回调）、`void toggle()`、`void seekTo(long ms)`、`void skipBy(long ms)`、`void playNext()`、`void playPrev()`、`void setPlaylist(List<Episode> eps)`、`State getState()`（`enum State {IDLE, PREPARING, PLAYING, PAUSED, ENDED}`）、`long getPosition()`、`long getDuration()`、`Episode getCurrent()`、`void setSpeed(float speed)`、`void addListener(Listener)`/`removeListener`。
- 播放：`MediaPlayer`（`setAudioStreamType(STREAM_MUSIC)` 或 `AudioAttributes`，`setWakeMode(PARTIAL_WAKE_LOCK)`，prepareAsync，OnPrepared → seek 续播 → start；OnCompletion → 标记听完并自动下一集；OnError → 清理并通知 UI 失败态）。
- 音频焦点：`requestAudioFocus`（`AUDIOFOCUS_GAIN`，USAGE_MEDIA/CONTENT_TYPE_SPEECH）；`LOSS_TRANSIENT`/`LOSS_TRANSIENT_CAN_DUCK` → 暂停并记 `resumeOnFocusGain=true`；`LOSS` → 暂停不恢复；`GAIN` 且 `resumeOnFocusGain` → 恢复。
- `ACTION_AUDIO_BECOMING_NOISY` 广播 → 暂停。
- 前台服务通知：`Notification.Builder` + `Notification.MediaStyle().setMediaSession(session.getSessionToken())`，`setOngoing(true)`，Action：上一集/播放暂停/下一集（PendingIntent 指向 service 的 action，用 `FLAG_IMMUTABLE`）；`MediaSession` 注册 `PlaybackState`（ACTION_PLAY/PAUSE/PLAY_PAUSE/SKIP_TO_NEXT/SKIP_TO_PREVIOUS/SEEK_TO）与 `MediaMetadata`（标题、专辑"AI 早晚报"）。
- 进度保存：每 5 秒 + onPause/onCompletion/onDestroy 写 `ProgressStore`。
- Android 13+ 启动前台服务前检查 `POST_NOTIFICATIONS`（未授权也启动，只是通知不可见）。

- [ ] **Step 1:** 实现并 `bash android/build.sh` 编译通过。
- [ ] **Step 2:** commit `feat(android): add playback foreground service with media session`。

### Task 13: APK 首页与设置界面

**Files:**
- Create/Modify: `android/res/layout/activity_main.xml`, `android/res/layout/item_episode.xml`, `android/res/menu/*`（如需）, `android/src/com/aipod/news/MainActivity.java`, `android/src/com/aipod/news/Config.java`

**Interfaces:**
- 布局（横屏优先，深色）：顶部最新一集卡片（日期+早/晚、"AI 早晚报 · 12月31日早间版"、时长、`▶ 播放/继续` 主按钮 ≥ 56dp）；控制条（上一集、快退 15s、播放/暂停、快进 30s、下一集、SeekBar + 时间）；历史列表（8 集，显示日期+时段、时长、已下载/进度）；底部/顶栏：刷新按钮、设置按钮、当前源与状态文本。`item_episode.xml`：标题、副标题、状态。
- `MainActivity`：
  - 启动时 `bindService`；读取缓存索引立即显示；若距上次刷新 > 30 分钟自动后台 `refresh()`；手动刷新按钮强制刷新；刷新后自动下载最新一集（偏好 `auto_download` 默认 true）到本地。
  - 点击播放：若本地文件不存在 → 后台线程 `Downloader.download(audioUrl, file, progress)`，进度显示在卡片；成功后 `service.playEpisode(ep, idx)`；失败提示"下载失败，点击重试"。
  - 每 500ms 用 Handler 更新进度条/按钮文字/列表状态；`onDestroy` 解绑。
  - 权限：API 33+ 请求 `POST_NOTIFICATIONS`（`requestPermissions`，拒绝不阻塞）。
  - 设置对话框（`AlertDialog` + 简单布局/SharedPreferences `settings`）：源地址列表（多行文本，每行一个 base URL，空则用默认）、自动下载最新一集开关、播放速度（0.9/1.0/1.1/1.25，存 float，应用 `service.setSpeed`）、清除缓存（删已下载 mp3 和进度，但保留当前播放文件）。
  - 状态文本显示 `lastSource()`（主源/raw/jsDelivr/本地缓存）便于排查。
- `Config.java`：`static List<String> sources(Context)`（SharedPreferences 覆盖或 `strings.xml` 默认）、`autoDownload`、`speed` getter/setter。

- [ ] **Step 1:** 实现布局与 Activity，`bash android/build.sh` 编译通过；`aapt2 dump badging dist/news-pod.apk` 检查 launcher activity 与权限。
- [ ] **Step 2:** commit `feat(android): add car-friendly player UI and settings`。

### Task 14: APK CI 工作流与 Release 分发

**Files:**
- Create: `.github/workflows/android.yml`

**Interfaces:**
- `on: push paths: ['android/**', '.github/workflows/android.yml']` + `workflow_dispatch`；ubuntu-latest，setup-java 17，`android-actions/setup-android`（或 `sdkmanager` 安装 platforms;android-34 build-tools;34.0.0），`bash android/build.sh`，`softprops/action-gh-release@v2` 附 `dist/news-pod.apk` 到 tag `apk-latest`（`prerelease: true`，允许覆盖同名资产或每次先删再上传）。

- [ ] **Step 1:** 写 workflow，YAML 校验；commit `ci: build and publish car APK`。

### Task 15: 真实端到端首跑与收尾

**依赖用户：** GitHub 仓库地址（把 `sources.yaml` 的 `base_url`、`strings.xml` 默认源里的 `OWNER/REPO` 替换）、仓库 Secret `DEEPSEEK_API_KEY`、本地 `.env` 的 key。

**Files:**
- Modify: `pipeline/config/sources.yaml`, `android/res/values/strings.xml`, `README.md`（填实际地址）

- [ ] **Step 1:** 本地 `python -m pipeline.run --date <昨天> --slot <当前时段> --no-publish`，用真实 DeepSeek 与 edge-tts 跑通；`ffprobe` 校验时长 45–55 分钟（或合理简版）、大小 ≤ 20MB；打开 `dist/index.html` 人工试听前 2 分钟，确认双主播、无 Markdown/URL、投融资字段有出处。
- [ ] **Step 2:** 推送 `main`；在 Actions 手动触发 `daily` 一次，确认 `gh-pages` 分支生成 `feed.xml`/`episodes.json`/`episodes/*.mp3`/`index.html`；在仓库 Pages 开启后访问网页播放页；记录三个源地址在本机/手机网络的可达性，必要时调整 `strings.xml` 默认顺序。
- [ ] **Step 3:** Actions 触发 `android`，从 Release 下载 APK；`apksigner verify --print-certs` 确认与本地一致；用户装车实测：刷新、下载最新集、播放、锁屏续播、切后台、方向盘/蓝牙媒体键、熄火重启续播。
- [ ] **Step 4:** 把实测结果写进 README「车机使用」小节；commit `docs: finalize deployment notes`。

---

## 自检记录（Self-Review）

- 规格覆盖：§6.1 板块/源 → Task 1/2/9；§6.2 窗口/跨日去重 → Task 1/3/8；§6.3 抓取去重 → Task 2/3；§6.4 筛选校验 → Task 4；§6.5 口播 → Task 5；§6.6 TTS → Task 6；§6.7 发布/裁剪/孤儿提交/8 集 → Task 7；§7 APK → Task 10–14；§8 降级 → Task 4/5/6/8；§10 验证 → 各任务测试 + Task 15。
- 遗留：`web/cover.jpg` 可用 Pillow 或纯色图占位生成后提交（Task 7 内完成，不额外建任务）。
