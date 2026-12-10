# cc-token

macOS 菜单栏里的 AI Agent 额度看板。只显示账户余额、订阅剩余额度与重置时间，工作日（周一至周五）本地时间 09:00–22:00 每 10 分钟自动查询，也可点击「刷新额度」立即查询。面板顶部可切换到「统计」，按今天/7 天/30 天/所有查看本地会话的 token 消耗；「今天」按 24 小时分时展示。

菜单全部展开，统一收进「全部额度」一屏：API 余额、订阅额度、Antigravity 依次排列，不再分区标题。Antigravity 每个账号一行，只显示 Gemini 的 5h / 每周百分比（Claude/GPT 分组不展示）；查询、缓存及账号登录状态不受展示调整影响。

「统计」读取本地会话文件，自动发现所有 `~/.codex*`、`~/.claude*` 与 Antigravity profile：Codex 按 home 分列（含 sub2api 共享日志说明），Claude 按模型拆成官方 / Kimi / DeepSeek，Antigravity 按 profile 分列。增量扫描缓存位于 `~/.config/cc-token/usage-cache.json`，最近一次结果快照位于 `~/.config/cc-token/usage-snapshot.json`：打开面板先显示快照，后台每 10 分钟增量刷新。若本机有 cc-switch 的归档表，只对本地日志未覆盖的日期做历史补齐（不覆盖、不重复本地已有的日期）。不读取会话正文。

## 支持的额度

| 来源 | 展示内容 | 读取方式 |
| --- | --- | --- |
| Codex API / 中转 | 余额、接口提供的总额与剩余比例 | 已配置的 HTTPS `/usage` 接口 |
| OpenAI API（个人） | 本月已花费（组织账单、本地自然月） | 官方组织 costs API，使用独立 Admin Key |
| Codex 订阅 | 所有本机已配置账号的周期额度、重置时间、额外积分 | 默认 Codex 登录、指定 profile、CodexRunway 账号注册表 |
| DeepSeek API | 真实余额和币种 | 官方 `/user/balance` |
| Kimi Code 订阅 | 服务返回的 5 小时、周或月度总额度 | Kimi Code API key |
| Grok / GrokBot 订阅 | 套餐标签、周/月包含额度剩余、重置时间与产品分项（如 GrokBot 已用占比） | 读取 `~/.grok/auth.json`、`grok_homes` 或 CodexRunway/Quosparr `grok-index.json`，调用官方 CLI `/v1/billing?format=credits`（不读浏览器 Cookie）；6 小时 access token 过期时自动用 `refresh_token` 向 `auth.x.ai` 续期并原子写回关联 `auth.json` |
| Gemini / Antigravity | Gemini 分组的周期额度（忽略 Claude/GPT 分组） | 官方 `agy --print /usage`；`gemini.antigravity_profiles` 可配置多个 HOME 以显示多个账号，未配置时读当前登录；未安装 CLI 时读取本机 OAuth |

Codex API 余额与 Codex 订阅分开展示。周期名称来自接口，不假设每个订阅都有 5 小时与每周两个窗口。Kimi 的月度 Code 子池与月度总池共享上限，只展示总池，避免重复计算。Gemini 网页版、Gemini CLI 与 Antigravity 使用不同额度，本看板只读取 Antigravity 本机登录。多账号：`gemini.antigravity_profiles` 为列表，每项可含 `home`（该账号的 HOME，省略表示当前登录）与可选 `name`（显示名）；看板对每个 HOME 分别运行官方 CLI 并汇总为多行。

不访问 Claude，不扫描对话，不显示累计成本、Token 历史、节省金额、等级、排行或跨机统计。旧的历史和同步文件留在原位置，不再读取。

## 原生 macOS 菜单栏 App（CCQuota.app）

除 SwiftBar 插件模式外，仓库 `macos/` 提供零第三方依赖的原生 SwiftUI 菜单栏 Popover 应用，直接复用 `cc-token.5m.py --json` 与限频缓存引擎，支持深浅模式卡片看板、点击展开详情，以及菜单栏「双行四指标（C/G/K/A） / 极简水位柱 / 单行精简」三种样式（右键菜单切换）：

```sh
./macos/build.sh --install
open -g "$HOME/Applications/CCQuota.app"
```

## 安装（SwiftBar 模式）

需要 macOS、Python 3.9+、curl 和 [SwiftBar](https://github.com/swiftbar/SwiftBar)。

```sh
brew install --cask swiftbar
curl -q -fsS https://raw.githubusercontent.com/jayson-jia-dev/cc-token/main/install.sh | bash
```

安装与更新都保留原配置。安装文件必须通过 SHA256 检查。旧命名插件及可执行备份会移到配置目录下的 `retired-plugins.*`，避免继续运行 Claude 查询，不删除历史数据或其他插件。插件不在后台自行覆盖源码；后续更新需再次运行安装命令。本机尚未推送的改动需从本地源码安装，远端安装命令只对应已发布版本。

## 配置

菜单「设置」打开 `~/.config/cc-token/config.json`，参考 [config.example.json](config.example.json)。修改后点击「刷新额度」立即查询；手动刷新不受自动查询时段与30分钟间隔限制，仍遵守HTTP 429后的冷却及 OpenAI 月度停查。切换凭据的来源独立计时。原 `balance_endpoint` 单对象与 `balance_endpoints` 列表均兼容。

密钥优先引用已有私有文件：`api_key_from` 为 `文件路径:JSON.字段路径`，`api_key_file` 为现有纯文本密钥文件，`api_key_env` 为环境变量名。SwiftBar 不一定继承终端变量，因此本机已有文件更适合长期使用。不要把真实密钥写进仓库或命令行。API 余额接口的 URL 来自本机配置，只支持 HTTPS，不跟随重定向。

Codex 自动读取 `CODEX_HOME/auth.json`、`~/.codex/auth.json`、`~/.codex-openai-account-*/auth.json` 与 CodexRunway 当前注册的账号。其他登录目录可放入 `codex_homes`。相同工作区账号去重，不合并不同账号的额度。登录文件仅读取，不刷新或轮换共享 token；需要重新登录时在原 Agent 完成。

同一完整邮箱的多个工作空间归在一个账号组中，组内分别展示个人空间与工作空间的额度、重置时间和登录状态；工作空间名称优先读取 CodexRunway 注册信息。分组使用完整邮箱的摘要，不按脱敏邮箱合并，也不累加不同空间的额度。

`codex-2` 使用的 `~/.codex-openai-account-2` 登录后，菜单单独标为「Codex-2 订阅」，显示该账号的套餐、周期剩余额度与重置时间。同一工作区也出现在其他登录来源时仍只展示一次，并保留 Codex-2 标签；不会累加相同账号的额度。

### 个人 OpenAI API 费用

`~/.codex-api` 存在时增加「OpenAI API（个人）」条目。使用[官方组织费用接口](https://developers.openai.com/api/reference/resources/admin/subresources/organization/subresources/usage/methods/costs)读取本地自然月已产生费用，完整处理分页。它是组织账单金额，不是账户剩余余额。官方费用数据可能延迟。刷新只做HTTPS只读请求，不读取或操作浏览器，不改变前台焦点。

额度按「累加发放」模型计算：`openai.grant_day` 为每月发放日（默认 23），`monthly_credit_usd` 为每月发放金额（默认 100），每笔额度在次月月底到期；`first_grant_date` / `first_grant_usd` 记录首笔发放日期与金额（例如 2026-10-23 发 77）。菜单显示累计余额（有效发放总额减去按发放顺序扣减的累计花费）、到期日与累计花费；`stop_at_remaining_usd` 为剩余低于该值后停止查询的阈值（默认 1）。达到阈值后保留上次账单和时间，不因缓存老化或插件重启恢复查询；新发放日额度到账后自动恢复一次查询。停查只控制费用查询，不限制模型使用；官方数据延迟可能导致实际余额偏乐观。

这一路径需要单独的组织Admin Key，普通 `codex-api login` Key不具备组织账单查询权限，也不会被复制或替换。Admin Key不能用于Codex模型请求；保留原来的普通API Key登录。先在官方组织设置的Admin keys页创建自己的Key，再在本机终端运行：

```sh
python3 "$HOME/Library/Application Support/SwiftBar/plugins/cc-token.5m.py" --set-openai-admin-key
```

命令在本机隐藏输入并先验证查询权限；成功后才原子保存为 `~/.config/cc-token/openai-admin-key.txt`（0600），失败保留原有Key。不要把真实Key放入聊天、命令参数或仓库。可在私有配置 `openai` 下用 `admin_key_file` 指定其他私有文件，用 `organization_id` 明确组织；参考配置只保存路径和示例ID。该Key只发给固定的 `https://api.openai.com/v1/organization/costs`，不发给中转或其他来源；子进程复用已配置的macOS HTTPS代理，不修改系统网络。

未配置时显示待配置，不显示虚构的0。读取失败沿用本来源最多一小时的旧数据并明确标旧；跨月、更换Key或组织后不会混用。原网页余额方案因实测会抢前台焦点已撤回，不作为当前能力保留。

Kimi 设置 `kimi.api_key_file` 或 `KIMI_CODE_API_KEY`，使用 Kimi **Code** key，不是 Moonshot 开放平台 key。暂只支持中国区 `api.kimi.com`。不会猜测套餐额度或根据价格换算请求数。

Antigravity 优先运行官方 `agy --print /usage`，使用客户端自己管理的当前登录，避免把旧文件误报为登录过期；只有未安装 `agy` 时才读取 `~/.gemini/jetski-standalone-oauth-token`。后台查询阻止客户端打开浏览器，并限制返回时长。官方 CLI 未提供账号标识，因此这一路径不保留跨次缓存，避免切换账号后展示旧额度。来源分开展示，不读取浏览器 Cookie 或切换账号。确实需要交互登录时会显示缺项。直接 OAuth 路径需要服务返回有效订阅项目，否则显示具体缺项。

网络或认证失败只影响对应来源。最多保留一小时的同凭据旧数据，并显示查询失败与原数据时间；已经跨过重置时间的旧百分比不显示。错误或缺失值不转换成 0% 或 100%。额外积分保持服务原单位，不冒充美元余额。

## 查询时段与限频

自动查询仅在本机时区周一至周五 09:00（含）至 22:00（不含）发起，每个来源至少间隔 10 分钟；不接入节假日日历。手动点击「刷新额度」或命令行传入 `--refresh` 会立即查询，包括非工作时段。手动与自动查询共享锁、缓存和请求记录，手动查询后自动查询重新等待10分钟；插件重启不会绕过自动查询间隔。HTTP 429 后该来源至少等待 60 分钟，手动刷新也不会绕过，其他来源不受影响。失败尝试也记录时间，避免后台连续重试。

SwiftBar 保留 `cc-token.5m.py` 文件名，每 5 分钟重绘菜单与重置倒计时；网络查询独立受上述调度控制。非查询时段的自动运行不发起网络请求或运行额度 CLI，显示暂停原因及缓存时间。余额与同自然月费用在等待查询期间最多保留 7 天且标注数据时间；订阅缓存仍最多 1 小时，已跨过重置时间的旧百分比不展示。无缓存的来源只显示等待状态，不补造数值。不支持安全缓存的官方额度 CLI 来源仍不缓存账号数据，间隔期间显示等待查询。

## 验证

```sh
python3 -m unittest discover -s tests -v
python3 cc-token.5m.py --json
```

`--json` 是只读查询，输出脱敏账号与额度，不输出凭据；会更新本机 `quota-cache.json`，权限为 600。网络请求通过 curl 标准输入传鉴权，密钥不进入进程参数。每个来源独立查询、限时返回。只有菜单「设置」会在用户点击后打开配置文件。

## 资料与许可

界面层级与 Grok 只读账单协议参考 [Quosparr（原 CodexRunway）](https://github.com/Licoy/Quosparr)；其他服务协议参考官方客户端及 [CodexBar 的提供商说明](https://github.com/steipete/CodexBar/tree/main/docs)。

[MIT License](LICENSE)
