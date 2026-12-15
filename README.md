<p align="center"><img src="./studio/web/mark.svg" width="54" alt="时序"></p>

<h1 align="center">时序 · 车间动态调度智能体</h1>

<p align="center"><strong><a href="https://asdstrind.github.io/shixu-dispatch/">打开网页版 ↗</a></strong>　·　<strong>简体中文</strong>　·　<a href="./README.en.md">English</a></p>

一台铣床停机后，另一台空闲设备为什么也开不了工？在**时序**中沿工序依赖向前追溯，拖动甘特图上的任务，观察调整如何改变下游工序和订单交期。

![E02 五台设备、任务依赖与调整前后的交期](./acceptance/screens/v5-projection.png)

## 网页与密钥

**[打开网页版](https://asdstrind.github.io/shixu-dispatch/)**　·　[本机离线运行](#本机运行)　·　[构建静态站](#部署网页)

未填写密钥也能在首屏切换两份 S2 排程。进入完整网页版时，每个新设备或浏览器配置文件都要填写使用者自己的密钥。**保存连接不会发起模型请求**，因此不代表密钥已通过鉴权。若只想离线使用，请启动本机版。

1. 使用课程配置时，只需填写有相应权限的阿里云百炼北京 API Key，点击「进入工作台」。默认使用北京共享接口、`qwen3.7-flash` 和 `text-embedding-v4`。展开「修改服务、模型和保存方式」可修改配置，向量模型留空时使用本地关键词检索。已有连接保留原设置，可在右上角「模型与 API」点击「恢复百炼默认配置」，核对后保存并启用。支持 OpenAI 兼容接口和 Anthropic Messages。自定义服务需使用 HTTPS，并允许来自当前站点的浏览器跨域请求。
2. 填写你自己可撤销、有限额的密钥。浏览器只向所选服务发送模型请求，不经项目提供的代理。点击右上角模型名称可以测试、替换或删除连接。测试连接、模型调度和选择真实模型的追问可能计费。
3. 更换服务地址或协议须重新填写密钥。右上角的「工作台与数据」可下载历史备份、忘记全部连接或清空此浏览器的工作区。忘记连接会删除模型设置与密钥，保留已保存的调度历史。备份不含密钥，请妥善保管其中的对话。
4. 更换电脑、切换浏览器配置文件或清除网站数据后，重新配置连接。密钥不随项目同步。浏览器关闭后是否保留数据还取决于无痕模式、站点权限与空间策略。

| 保存方式 | 下次访问 | 调度记录 |
| --- | --- | --- |
| 记住此浏览器（默认） | 由当前浏览器自动解密 | 保存在此浏览器 |
| 本地口令 | 重新输入本地口令，口令丢失须清除连接重设 | 保存在此浏览器，口令只保护连接 |
| 仅本次使用 | 刷新或关闭后重新填写 | 使用独立的临时工作区，不覆盖已有历史 |

**密钥边界**　默认模式在 IndexedDB 中保存 AES-GCM 密文和不可导出的浏览器密钥。口令模式使用 PBKDF2 派生密钥。浏览器存储按源隔离，同一域名下的其他项目可能共享这个边界。自动解锁无法防止同源恶意脚本、受控设备或高权限扩展读取使用中的密钥。请勿使用生产主密钥。若服务商禁止浏览器使用密钥，或需要处理真实敏感信息，请使用本机版或受控环境。可参考 [MDN 的同源策略](https://developer.mozilla.org/en-US/docs/Web/Security/Defenses/Same-origin_policy) 和 [OpenAI 的密钥安全建议](https://help.openai.com/en/articles/5112595-best-practices-for-api-key-safety)。

## 先试一次故障调度

进入首页的 **S2 实测推演**。三个定位点从同一份快照复算，无需访问模型。

1. **追踪等待**　13:00 时 T06 仍未开工。沿着 T03 和 T02 的同机队列，找到 M01 的两小时故障。
2. **试排工序**　把 T05 推迟到 11:10。只移动它会产生重叠，找连续空档会让 J05 晚 60 分钟，联动顺延则让急单 J02 晚 10 分钟。
3. **比较取舍**　保留 T05 的指定时段再求解。J02 恢复按期，J03 晚 90 分钟。在「同刻对照」中把两个方案拉到相同分钟，核对设备与订单。

[查看等待链和智能体解释](./acceptance/screens/v5-guide.png) · [查看冲突预览](./acceptance/screens/v5-preview.png) · [查看双轨对照](./acceptance/screens/v5-pair.png)

## 本机运行

使用 Python 3.11+ 和支持 FTS5、serialize、deserialize 的 SQLite 3.38+。应用只用 Python 标准库，日常运行无需 Node.js。

```sh
git clone https://github.com/asdstrind/shixu-dispatch.git
cd shixu-dispatch
python -I -B -S -X utf8 dispatch.py open --offline
```

浏览器默认打开本机 38450 端口。结束时运行 `python -I -B -S -X utf8 dispatch.py stop`。Windows 也可以双击 `启动离线工作台.cmd` 和 `停止工作台.cmd`。若未安装 Python，可先在有 Python 的 Windows 构建机运行 `python qa/prepare_windows.py --fetch`，按固定哈希准备嵌入版解释器。

需要真实模型时，先停止离线服务，再双击 `启动工作台.cmd`。从「模型与 API → 添加连接」配置自己的 OpenAI 兼容接口或 Anthropic Messages。Windows 本机通过 DPAPI 保护密钥。公开版不会自动使用机器上的课程账号、命令行凭证或作者的连接。真实请求会将本轮必要数据发送到所选服务商并可能计费。

## 运行机制

| 环节 | 可检查的内容 |
| --- | --- |
| [离散事件仿真](./studio/simulation.py) | 逐事件推进或跳到指定分钟，查看在制、等待、排队、故障和工位用时 |
| [调度与独立验证](./studio/solver.py) | 任务右移和设备替代均经过[独立检查](./studio/validator.py)，核对资格、互斥、前序、日历及在制保护 |
| [交互沙盘](./studio/lab.py) | 拖动、指定时刻、寻找整段空档，保留人工指定再求解，命名分支并复算操作记录 |
| [智能体](./studio/agent.py) | 结合规则检索、多轮条件和工具结果回答问题。模型选择工具，排程、工时和交付由程序核算 |
| [决策复核](./studio/history.py) | 查看变更、核对依据、回放本人记录，导出 JSON、CSV、SVG 和交接摘要 |

只读输入来自课程第三题的[模拟数据库与 8 个场景](./doc/车间制造执行智能体_课程配套资料/03_车间动态调度/)。含基础与扩展数据集在内共 12 个快照。[32 条规则和 6 个案例](./studio/rules.tsv)是公开版释义。S2 使用经过筛选的操作和校验摘要。仓库不含课程 PDF、配套讲义、个人密钥或本机历史。

仿真按分钟和整批连续加工计算。设备图表示工艺角色，不代表实测厂房。推荐在已验证候选中比较，不保证全局最优。系统没有生产下发接口。

## 复核

```sh
python -I -B -S -X utf8 dispatch.py verify
python -I -B -S -X utf8 dispatch.py test
```

自测无需模型额度，含 99 轮连续交互和 8 个场景的方案摘要核对。可选浏览器测试需要 Node.js 20.11+ 与 Chrome，在仓库根目录运行 `npm --prefix qa ci` 后执行 `npm --prefix qa test`。

## 部署网页

[发布工作流](./.github/workflows/pages.yml)从主分支构建，校验 8 个场景后只部署 `site/`。在自己的仓库启用 Pages 时选择 **GitHub Actions**。也可在本机安装 Node.js 22+、npm 和 Python 3.11+ 后执行下列命令。

```sh
npm ci --prefix browser --ignore-scripts
python browser/build.py
node qa/engine.mjs
python browser/serve.py
```

预览地址为 [本机 39563 端口的 /shixu-dispatch/](http://127.0.0.1:39563/shixu-dispatch/)。在新终端运行 `npm ci --prefix qa --ignore-scripts` 和 `node qa/web.mjs` 可测试首次设置、密钥清除、重定向拦截与跨设备隔离，所有模型请求由测试替身接管。安装 Edge 后可运行 `node qa/reopen.mjs`，用两个临时用户目录和五次独立进程启动，复核自动解锁、沙盘分支隔离与清除。

网页版通过 [Pyodide](https://pyodide.org/en/stable/usage/webworker.html) 在独立 Web Worker 中执行 Python 与 SQLite。请用支持 WebAssembly、Web Crypto 和 Web Locks 的现代浏览器。建议部署在独立的 HTTPS 源，按 JavaScript 提供 `.mjs`，按 `application/wasm` 提供 `.wasm`。首次加载需下载运行时。打开多个标签页时，后开的页面会等待已有工作台关闭，以免覆盖记录。运行时归属见[第三方说明](./browser/NOTICE.txt)。
