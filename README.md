# S24 手机端 GKD 全自动聚合订阅中心（零耗电 · 自动切源 · 失效推送手机）

## 核心特性
- **手机端 0 额外 App、0 后台耗电**：所有巡检、故障转移、缓存刷新全部在免费 GitHub Actions 云端每天北京时间 04:00 自动完成。
- **GKD 内永远只填 1 条固定链接，真正无感自动切源**：
  - 按顺序检测：`Lin-arm` → `奥怪` → `甘霖`（每条还内置多个镜像防单点抖动）。
  - 自动统一固定 `id: 667001` 与单调递增 `version` 并同步生成 `gkd.version.json5`，**彻底避免切换上游后 GKD 报 ID 冲突或版本号倒退拒绝更新**。
  - 更新完成后自动调用 `purge.jsdelivr.net` 秒刷国内 Fastly CDN 缓存。
- **手机实时弹窗告警**：
  - 主源挂了自动切备用源时推送提醒（手机 GKD 无需手动换链接）；
  - **全部源都挂了时立刻向手机发告警通知**（支持 Telegram 机器人、微信 PushPlus、微信 Server酱、自定义 Webhook，且不填任何 Secret 时 GitHub 也会自动发邮件告警）。

---

## 2 分钟部署步骤（纯网页操作，电脑/手机都能做）

### 第 1 步：新建公开仓库并上传文件
1. 登录 [GitHub](https://github.com/new)，新建一个 **Public（公开）** 仓库（公开仓库才能享受免费的 `fastly.jsdelivr.net` 国内直连加速！），比如命名为 `my-gkd-hub`。
2. 在仓库里点击 **Add file → Upload files**，把本文件夹里的全部文件（`sources.json`、`scripts/sync_gkd.py`、`.github/workflows/sync-gkd.yml`、`README.md`）上传并提交到 `main` 分支。
   > 注意：如果网页直接拖拽隐藏文件夹 `.github` 不方便，可以先点 **Create new file**，文件名输入 `.github/workflows/sync-gkd.yml`，粘贴该文件内容提交即可。

### 第 2 步：配置手机告警通知（30 秒，任选一种）
进入仓库 **Settings → Secrets and variables → Actions → New repository secret**：
- **方式 A（微信推送 · 最省心，手机 0 额外 App）**：
  1. 微信打开 [PushPlus](https://www.pushplus.plus/) 扫码登录，复制你的 `Token`。
  2. 在 GitHub Secrets 新建 `PUSHPLUS_TOKEN`，值填该 Token。
- **方式 B（Telegram 推送）**：
  1. 在 Telegram 找 `@BotFather` 创建机器人拿到 Token，找 `@userinfobot` 拿到自己的 Chat ID。
  2. 在 GitHub Secrets 新建 `TG_BOT_TOKEN` 和 `TG_CHAT_ID`。
- *(也可同时配微信 + TG，或暂不配——全挂时 GitHub Actions 会自动给你的注册邮箱发失败提醒。)*

### 第 3 步：手动跑第一次并把唯一固定链接填进手机 GKD
1. 进入仓库顶部 **Actions → Auto Sync GKD Subscriptions → Run workflow**，等待 ~15 秒变绿！
2. 打开手机 **GKD → 订阅 → `+`**，粘贴下面这条属于你自己的永久国内直连加速链接（把 `<用户名>` 和 `<仓库名>` 换成你的）：
   ```text
   https://fastly.jsdelivr.net/gh/<你的GitHub用户名>/<你的仓库名>@main/dist/gkd.json5
   ```
3. 完成！以后每天 04:00 云端自动检测并顺延切换，手机 GKD 自动静默更新，彻底告别手动找源换链接。

---

## 以后全挂了怎么换新源？
收到手机告警后，去 [Adpro-Team/GKD_THS_List](https://github.com/Adpro-Team/GKD_THS_List) 找一条新源，直接在手机浏览器打开你仓库里的 `sources.json` 点编辑把新链接加进去即可，手机 GKD 里永远不用改链接！
