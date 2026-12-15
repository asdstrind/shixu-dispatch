<p align="center"><img src="./studio/web/mark.svg" width="54" alt="Shixu"></p>

<h1 align="center">Shixu · Shop Floor Scheduling Agent</h1>

<p align="center"><strong><a href="https://asdstrind.github.io/shixu-dispatch/">Launch web app ↗</a></strong>　·　<a href="./README.md">简体中文</a>　·　<strong>English</strong></p>

Why does an idle drill have to wait after a milling machine fails? Trace the dependency chain, drag an operation on the Gantt chart, then check which orders will arrive late. **Shixu** combines discrete-event simulation, interactive rescheduling and an agent that can explain each decision. The workbench and its operator prompts are in Simplified Chinese.

![Five workstations, linked operations and delivery impact for E02](./acceptance/screens/v5-projection.png)

## Web app and API keys

**[Open the web app](https://asdstrind.github.io/shixu-dispatch/)** · [Run locally](#run-locally) · [Deploy the static site](#deploy-the-static-site)

The landing page compares two S2 schedules without a key. The full web workbench requires **your own API key on the first visit from each device or browser profile**. Saving a connection does not send a test request or confirm that your key is valid. Use the local offline edition for key-free access.

1. For the course preset, enter an Alibaba Cloud Model Studio Beijing API key with access to `qwen3.7-flash` and `text-embedding-v4`. The shared Beijing endpoint is prefilled. Expand the settings to customize the provider, models or storage. Clear the embedding model for local keyword search. Existing profiles stay unchanged. To switch a saved profile, select the model at the top right, choose 恢复百炼默认配置 and save. The app supports OpenAI-compatible Chat Completions and Anthropic Messages. A custom endpoint must use HTTPS and allow cross-origin requests from the deployed site.
2. Use a revocable key with a spending limit. Inference goes directly from the browser to your selected provider. There is no project-operated model proxy. Select the model name at the top right to test, replace or delete a connection. Tests, live scheduling and live sandbox questions may be billable.
3. Changing the service URL or protocol requires a new key. Under **工作台与数据** you can download history, forget all connections or erase this browser's workspace. Forgetting connections removes model settings and keys while preserving saved schedules. Backups include conversations and exclude keys.
4. A new computer, another browser profile or cleared site data requires setup again. The app has no credential sync service. Private browsing, permissions and storage eviction can affect persistence.

| Storage mode | Next visit | History |
| --- | --- | --- |
| 记住此浏览器 · Remember this browser (default) | Automatic local unlock | Stored in this browser |
| 每次用本地口令解锁 · Passphrase | Unlock locally each time. Reset connections if you lose the passphrase. | Stored locally. The passphrase protects connections only. |
| 仅本次使用 · This session only | Re-enter after reload or close | Temporary workspace, separate from existing history |

**Key security.** The default mode stores AES-GCM ciphertext and a non-exportable browser key in IndexedDB. Passphrase mode derives a key with PBKDF2. Browser storage is scoped to an origin, which can include other projects hosted under the same domain. Automatic unlock cannot protect against malicious same-origin code, a compromised device or privileged extensions. Avoid production credentials. If your provider prohibits client-side keys or your data is sensitive, use the local edition or a controlled deployment. See [MDN on the same-origin policy](https://developer.mozilla.org/en-US/docs/Web/Security/Defenses/Same-origin_policy) and [OpenAI's key safety recommendations](https://help.openai.com/en/articles/5112595-best-practices-for-api-key-safety).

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

## Deploy the static site

The [Pages workflow](./.github/workflows/pages.yml) builds from main, checks all eight scenarios and publishes only `site/`. Set the Pages source to **GitHub Actions** in your own repository. To preview locally, install Node.js 22+, npm and Python 3.11+, then run the following commands.

```sh
npm ci --prefix browser --ignore-scripts
python browser/build.py
node qa/engine.mjs
python browser/serve.py
```

Open the [loopback preview](http://127.0.0.1:39563/shixu-dispatch/). In a second terminal, run `npm ci --prefix qa --ignore-scripts` and `node qa/web.mjs` for the first-use, key removal, redirect and device isolation checks. All provider requests are intercepted by test doubles. With Edge installed, run `node qa/reopen.mjs` to check automatic unlock, branch isolation and clearing across five browser launches using two disposable profiles.

[Pyodide](https://pyodide.org/en/stable/usage/webworker.html) runs Python and SQLite in a dedicated Web Worker. Use a modern browser with WebAssembly, Web Crypto and Web Locks. Prefer a dedicated HTTPS origin, serve `.mjs` as JavaScript and `.wasm` as `application/wasm`. The runtime downloads on first use. Other tabs wait for the active tab to close to avoid overwriting local history. See the [runtime notices](./browser/NOTICE.txt).
