<p align="center"><img src="./studio/web/mark.svg" width="54" alt="时序"></p>

<h1 align="center">时序 · 车间动态调度智能体</h1>

<p align="center"><strong>简体中文</strong>　·　<a href="./README.en.md">English</a></p>

一台铣床停机后，另一台空闲设备为什么也开不了工？在**时序**中沿工序依赖向前追溯，拖动甘特图上的任务，观察调整如何改变下游工序和订单交期。

![E02 五台设备、任务依赖与调整前后的交期](./acceptance/screens/v5-projection.png)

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
