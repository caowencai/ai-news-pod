# AI 早晚报（news-pod）

每天北京时间 06:00 / 18:00 各生成一集 45–55 分钟的中文双主播新闻播客，并发布为播客 RSS 与网页播放页；配一个 Android 车机 APK 用于下载、缓存、续播。

## 内容

1. **AI 技术圈**：昨日全球与国内 AI 大事（模型发布、开源、产品、算力/芯片）
2. **国内 AI / AI4S / 机器人 / 先进制造 投融资**
3. **世界宏观与政治**：主要经济体政策、地缘、央行、大宗商品
4. **国内金融板块**：A 股、监管、货币财政、银行/券商/保险

每集覆盖此前 12 小时；同一事件多来源合并、跨期去重；双主播（云希/晓晓）交替播报。

## 架构

```
sources.yaml(源/查询/配额)
   └─ fetch(Google News RSS + 媒体 RSS, 12h 窗口) → dedup → DeepSeek 筛选抽取
        → DeepSeek 口播稿 → edge-tts 逐段合成 + ffmpeg 拼接 → MP3(40kbps, ≤20MB)
        → 生成 feed.xml / episodes.json / index.html → 孤儿提交强推 gh-pages(保留最近 8 集)
```

- GitHub Actions：`.github/workflows/daily.yml`（每天 2 次 cron，也可手动触发）
- APK：`.github/workflows/android.yml`，构建产物附到 Release `apk-latest`

## 一次性配置（需要你做）

1. 在 GitHub 创建一个**公开**仓库，把本目录推送上去：
   ```bash
   git remote add origin git@github.com:<OWNER>/<REPO>.git
   git push -u origin main
   ```
2. 把 `pipeline/config/sources.yaml` 里的 `publish.base_url`（`https://OWNER.github.io/REPO`）和 `android/res/values/strings.xml` 里的默认源地址中的 `OWNER/REPO` 换成你的仓库，提交推送。
3. 仓库 Settings → Secrets and variables → Actions → New repository secret：`DEEPSEEK_API_KEY`。
4. 仓库 Settings → Pages → Source 选 `Deploy from a branch`，分支 `gh-pages`，目录 `/ (root)`，保存。
5. Actions → daily-podcast → Run workflow 手动跑一次，等 15–25 分钟；完成后打开 `https://OWNER.github.io/REPO/` 应能看到播放页。
6. Actions → build-apk 跑一次（或推送 android 变更自动触发），在 Releases 的 `apk-latest` 下载 `news-pod.apk`。

## 本地试跑

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env   # 填入 DEEPSEEK_API_KEY
.venv/bin/python -m pipeline.run --no-publish --date 2026-12-31 --slot am
# 产物在 dist/：index.html 可直接用浏览器打开试听
.venv/bin/pytest -q
```

## 车机安装与使用

- 把 `news-pod.apk` 拷到 U 盘插车机，用文件管理器打开安装（需允许"未知来源安装"）；支持 Android 5.0+，不需要 Google 服务。
- 打开 App 自动拉取节目索引并下载最新一集；点主按钮播放/续播。支持后台播放、锁屏续播、蓝牙/方向盘媒体键、上一集/下一集、快退 15 秒/快进 30 秒。
- 若刷新失败：设置里检查订阅源地址（默认依次为 GitHub Pages → raw.githubusercontent → jsDelivr），首页状态文字会显示当前使用的源；国内网络下 jsDelivr 通常可达（但新集可能有最多约 12 小时缓存延迟）。

## 配置

- 新闻源、查询词、板块配额、音色、保留集数：`pipeline/config/sources.yaml`
- 筛选/写稿提示词：`pipeline/prompts/*.md`
