<p align="center"><img src="./studio/web/mark.svg" width="54" alt="Shixu"></p>

<h1 align="center">Shixu · Shop Floor Scheduling Agent</h1>

<p align="center"><a href="./README.md">简体中文</a>　·　<strong>English</strong></p>

Why does an idle drill have to wait after a milling machine fails? Trace the dependency chain, drag an operation on the Gantt chart, then check which orders will arrive late. **Shixu** combines discrete-event simulation, interactive rescheduling and an agent that can explain each decision. The workbench and its operator prompts are in Simplified Chinese.

![Five workstations, linked operations and delivery impact for E02](./acceptance/screens/v5-projection.png)

## Follow a disruption

Select **S2 实测推演** on the home screen. All three stops use the same simulation inputs. The walkthrough runs without a model request.

1. **Trace the hold.** At 13:00, T06 is still waiting. Follow its predecessor T03 and the queue behind T02 back to a two-hour outage on M01.
2. **Make an edit.** Move T05 to 11:10. A direct move overlaps another operation. The next continuous gap makes J05 an hour late. Pushing the queue back makes urgent order J02 ten minutes late.
3. **Compare outcomes.** Keep the proposed start for T05 and rerun both strategies. J02 is now on time and J03 is 90 minutes late. Select **同刻对照** to inspect both schedules at the same minute.

[Dependency trace](./acceptance/screens/v5-guide.png) · [Conflict preview](./acceptance/screens/v5-preview.png) · [Synchronized plans](./acceptance/screens/v5-pair.png)

## Run locally

Use Python 3.11+ with SQLite 3.38+, FTS5, serialize and deserialize. The desktop runtime only needs the Python standard library.

```sh
git clone https://github.com/asdstrind/shixu-dispatch.git
cd shixu-dispatch
python -I -B -S -X utf8 dispatch.py open --offline
```

The app opens a loopback service, preferring port 38450. Run `python -I -B -S -X utf8 dispatch.py stop` to stop it. Windows users can also double-click `启动离线工作台.cmd` to start or `停止工作台.cmd` to stop. To prepare a bundled interpreter for Windows, run `python qa/prepare_windows.py --fetch` on a Windows build machine with Python. The script checks the pinned archive hash.

For live calls, stop the offline service, start `启动工作台.cmd` on Windows and open **模型与 API → 添加连接**. Add your own OpenAI-compatible or Anthropic Messages endpoint. Windows protects local keys with DPAPI. The public build does not inherit a course account, CLI credentials or the author's connection. Your chosen provider receives the necessary request data and may charge you.

## What to inspect

| Component | Behavior |
| --- | --- |
| [Discrete-event simulation](./studio/simulation.py) | Step through events or select a minute to inspect processing, holds, queues, outages and machine time. |
| [Scheduling](./studio/solver.py) | Compare right shifts and machine substitution. [Independent checks](./studio/validator.py) cover eligibility, capacity, precedence, calendars and frozen work. |
| [What-if sandbox](./studio/lab.py) | Drag tasks, choose an exact time or find a continuous gap. Pin edits before rerunning the solver, then name and reopen a branch. |
| [Agent](./studio/agent.py) | Retrieve rules and interpret follow-ups. The model selects tools. The engine computes the schedule, processing time and delivery metrics. |
| [Decision records](./studio/history.py) | Inspect evidence, replay your own decisions and export JSON, CSV, SVG or shift handovers. |

All production inputs come from the [topic 3 simulated database and eight scenarios](./doc/车间制造执行智能体_课程配套资料/03_车间动态调度/). The four datasets and eight scenarios yield 12 snapshots. The [32 rule summaries and six case notes](./studio/rules.tsv) were written for this edition. The S2 guide uses selected operations and verification digests. The repository excludes course handouts, the assignment PDF, personal keys and local histories.

The simulator uses whole minutes and uninterrupted batches. Workstation illustrations convey machine roles. The solver ranks verified candidates without a global optimality guarantee. There is no interface to control physical machines.

## Verify

```sh
python -I -B -S -X utf8 dispatch.py verify
python -I -B -S -X utf8 dispatch.py test
```

The suite runs without model credits and checks 99 conversational turns and schedule digests for eight scenarios. Optional UI tests require Node.js 20.11+ and Chrome. Run `npm --prefix qa ci` and `npm --prefix qa test` from the repository root.
