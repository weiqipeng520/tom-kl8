# Tom杀号系统

福彩快乐8历史开奖，包含 10／15／20／25／30 码「杀号排中」参考，以及同档位的「号码预测命中」分组；每期锁号后固定号码并记录赛后结果。网页部署在 GitHub Pages。GitHub Actions 尝试定时拉取官网；若云端访问被拒，可由能够正常访问官网的设备核验，提交后交 GitHub 发布。只看网页不要求手机开机。

## 仅用手机发布

1. 下载并保存 `tom-kl8-source.zip` 到手机的 `Download/DSH-Go`。在手机的 DSH Ubuntu 终端运行下面这组命令，把包解压到独立目录：

   ```sh
   mkdir -p ~/tom-kl8-publish
   cd ~/tom-kl8-publish
   python3 -m zipfile -e /sdcard/Download/DSH-Go/tom-kl8-source.zip .
   cd tom-kl8
   ```

2. 在同一终端登录 GitHub：

   ```sh
   gh auth login --hostname github.com --git-protocol https --web
   gh auth setup-git
   ```

   如果手机不能自动打开网页，照终端提示手动打开 GitHub 设备授权链接并输入终端显示的临时代码。登录和授权在 GitHub 页面完成，不要把代码、口令或令牌发到聊天。若使用的已登录凭据不能推送工作流文件，可运行 `gh auth refresh --hostname github.com --scopes workflow`，然后在 GitHub 授权。

3. 从刚解压的目录初始化并发布。把示例提交人姓名和邮箱换成自己的（可用 GitHub Settings → Emails 提供的 `noreply` 邮箱）。`gh repo create` 会新建名为 `tom-kl8` 的公开仓库，无需事先建同名仓库；若名称被占用，换个名字。

   ```sh
   git init -b main
   git config user.name "Tom"
   git config user.email "YOUR_GITHUB_NOREPLY_EMAIL"
   git add .
   git commit -m "Add Tom KL8 site"
   gh repo create tom-kl8 --public --source=. --remote=origin --push
   gh repo view --web
   ```

4. 在仓库网页进入 **Settings → Pages → Build and deployment → Source → GitHub Actions**；手机网页没有显示 Settings 时，打开浏览器的「桌面版网站」。再进入 **Actions → Tom杀号系统 · 官网同步与网页发布 → Run workflow**，选 `main`。如果 GitHub 提示需启用 Actions，按页面提示开启。
5. 等 `build` 和 `publish` 成功，从 **Settings → Pages** 打开站点，通常是 `https://你的用户名.github.io/tom-kl8/`。若第一次没有出号，先看当前时间和官网同步状态；错过锁号截止不补造。源码、开奖数据和锁号档案都会公开。不需要个人服务器、彩票账号或仓库 Secrets。

## 数据和时间

- 已收录 **2,143 期**：从 [2020001（2020-10-28）](https://www.cwl.gov.cn/c/2020/10/28/476288.shtml) 到 [2026322（2026-12-02）](https://www.cwl.gov.cn/html5/c/2026/12/02/675178.shtml)。前 2,136 期来自已有中国福彩网快照，校验摘要、日期顺序、期号连续性和每期 20 个不重复号码；最近 7 期从官网公告重新采集。没有声称重新逐页抓取其余 2,136 期。页面可查历史分页并导出全部 CSV。
- GitHub Actions 每天北京时间 **21:32–22:27 每 5 分钟**尝试自动同步，并在 **22:35、22:55、次日 01:32、02:15** 补跑。已打开的网页在 **21:32–22:35** 每 30 秒读取一次已发布数据；自动同步不需要打开网页。后端优先读取 [全国福彩首页](https://www.cwl.gov.cn/html5/) 和 [静态索引](https://www.cwl.gov.cn/ygkj/kl8/wqkj/list.shtml)，按公告期号、日期和开奖号核验后才保存。全国来源不可用或应开奖期仍未更新时，检查 [广东福彩官方近 100 期](https://www.gdfc.org.cn/lottery/kl8.html?period=100)：必须和现有档案末期相接，日期符合开奖日历，号码不冲突且不能跳期。备用记录会单独标注，随后可由全国公告复核。20:17 复查最近最多 20 期，其他时段低频补查。
- 普通开奖日以北京时间 **21:30** 为起点，核验当期结果后同一次运行结算并锁定下一期，目标是 **22:30 前**生成。遇到官网延迟或 GitHub 排队，22:30 起生成会标记为「延后生成」；到下一期开奖日 **21:00** 停止补锁。没有核验结果就不锁号；已锁号码不变。估算期号与日期以实发公告核对为准，不一致不计入实盘。GitHub 定时任务可能推迟或漏跑，1 小时是目标，不是保证。
- 代码不内置任何休市日期。官方休市公告发布后，必须按公告配置休市区间；未配置时系统会按开奖日处理，休市日生成的锁号会在结算时因日期不符被排除、不计入实盘。休市期间不生成，恢复开奖日仍从 **01:30** 开放锁号，目标 **02:30**。在 **Settings → Secrets and variables → Actions → Variables** 设置 `KL8_CLOSED`，用 `YYYY-MM-DD:YYYY-MM-DD` 表示区间（首日含、末日不含，多段用逗号分隔）。官网数据缺期时不跳过缺口；若停机过久且超出静态索引覆盖，需要从官方公告补齐档案。公开仓库长期不活跃，GitHub 可能停用定时任务。

## 回测和锁号

公平开奖下，单个号码开出的概率都是 25%。排除 `k` 个号码，平均有 `k/4` 个实际开出，零排中的概率为 `C(60,k)/C(80,k)`。这是数学基线，不是模型承诺。

网站可切换「杀号参考」和「号码预测」，每种都有 10／15／20／25／30 码：前者取锁定排序末尾的一组号码，统计里面有几个实际开出，越少越好；后者取排序开头的一组号码，统计和开奖号码重合几个，越多越好。二者共用同一条开奖前锁定的 1–80 排序，均为嵌套号码组，预测不是对中奖的保证。首页同时展示两类历史均值、开奖记录和可筛选的逐期命中号码；CSV 也分别包含 `kill_drawn_*` 与 `prediction_hits_*` 列。

按首期到最新一期逐期回放，每期只用此前开奖训练。以五档排中数的平均值比较公平散列排序、80 期偏热／偏冷及 32 期指数加权。最多用最近 365 个已评分样本；至少满 180 个样本且候选平均少排中超过 0.10 个并超过配对差值的 3 倍标准误才允许切换。这是预设筛选规则，不是获胜概率或统计显著性保证。新数据自动更新训练和评分，不保证准确率上涨。

本次 2,142 期回放全部采用公平基线，没有候选达到门槛。10／15／20／25／30 码平均排中 **2.56／3.81／5.05／6.35／7.56** 个。历史回放不冒充当年实盘。五档共用排序且彼此嵌套，页面把排除号码实际开出称为「排中」，这个数越低越好。

杀号锁号文件以期号保存到 `store/locks/`，正常流程只创建，不修改已有杀号号码；预测分组同次写入新锁号，旧版锁则按锁定时历史重放后绑定原锁摘要，另存 `store/predictions/`。开奖后分别记录预测命中和杀号排中，更正时只追加新结算版本，不改原锁与旧结算。摘要用来核对存档，不是第三方时间戳；仓库管理员仍可手工改写历史，因此请保留正常 Git 提交历史，勿删除 `store/` 或强制推送。若分支保护拦截机器人写入，工作流会中止，不会先展示未存档的号码。

## 云端返回 403 时：从手机更新并发布

GitHub 托管运行器曾收到全国福彩 HTTP 403。若两个官方来源都无法从云端访问，或 GitHub 没有启动计划任务，可从能读取官网的设备补齐。在已授权的仓库本地副本中运行以下命令（与云端并行写入时，若普通推送被拒，先核对远端再重新同步，**不要强推**）：

```sh
bash sync-phone.sh
```

该命令先同步默认分支，再直接核验官方数据，保存更新和符合截止要求的锁号。推送新回执后自动触发只读发布，无新回执时手动触发。若 Actions 没有 `schedule` 运行记录，或页面发布成功但开奖未更新，请检查 Actions 摘要中的档案末期和同步状态。本命令不会安装定时任务；GitHub 不调度或两个官方源均不可达时，无人值守更新需要能正常访问官方源的长期在线环境。

## 本机运行与回滚

需要 Python 3.10+ 和时区数据库，无第三方 Python 依赖：

```sh
python3 -B -m unittest discover -s tests -v
python3 -B tom.py --offline
python3 -m http.server 8080 --directory _site --bind 127.0.0.1
```

在浏览器打开 `http://127.0.0.1:8080/`。`python3 -B tom.py --persist` 可联网并写入本地档案，`--no-lock` 可只同步结算。`--recheck` 复核索引覆盖的最近公告，不等于全量重抓。源码包没有预填任何实盘锁号。暂停更新可在 GitHub Actions 停用工作流；需要回滚网页代码时，用新提交还原页面代码并重新运行，不回退锁号和开奖档案。

[GitHub Pages 发布说明](https://docs.github.com/en/pages/getting-started-with-github-pages/creating-a-github-pages-site) · [GitHub Actions 定时任务](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)
