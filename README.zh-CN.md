# FlowPilot · 可视化工作流编辑器

[在线体验](https://jusyind-afk.github.io/flowpilot/) · [English](README.md)

在画布上连接节点，运行一条消息，查看每一步的输入路径与输出。**公开网页是浏览器模拟器**，不需要密钥，也不会调用真实模型。本地 Python 服务支持并发调度、节点事件流和版本历史。

![工单分流：紧急路径已执行，普通队列被跳过](preview.png)

## 一分钟复现条件分支

1. 在 **Support triage** 示例中点击 **Run workflow**。默认输入包含小写 `urgent`，走上方分支，普通队列显示 `skipped`。
2. 把右侧输入改成 `Routine`，再次运行。结果应为 `Standard queue: Routine`，不会经过模型节点。点击时间线条目可展开该步的输出。
3. 选择 **Parallel review**，同一段输入会被送到风险分析与后续行动两个节点。即使后者先完成，合并仍遵循连接顺序。浏览器按顺序模拟，本地 Python 引擎可以并发执行。

拖动节点调整位置，点击节点修改设置，拖动连接点创建边。选中节点或边后按 Delete 删除。静态版关闭前请导出 JSON，导入时会先检查结构。

## 本地启动

仓库已附前端构建产物。在仓库根目录的 Python 3.11+ 虚拟环境运行：

```sh
python -m pip install -r requirements.txt
python -m uvicorn app:app --host 127.0.0.1 --port 8100 --no-proxy-headers --no-access-log
```

也可以用 `docker compose up --build` 启动仅绑定回环地址、带持久卷的模拟服务。打开 [本地编辑器](http://127.0.0.1:8100/)，确认显示 **Local · mock**。点击 **Save revision** 按名称保存新版本，点击 **Versions and runs** 载入已有版本或查看最终输出。

## 提交任务后关闭网页

**已有队列要升级？** 先停止服务与执行器，备份队列数据库，再一起更新两端（Compose 需要重新构建）。[LeaseQueue 0.3](https://github.com/jusyind-afk/leasequeue/releases/tag/v0.3.0) 首次打开时会新增一列。不要把新编辑器连接到旧版 API，旧版会忽略重试标识。

保持本地服务运行，在相同目录、相同环境的第二个终端执行 `python worker.py --concurrency 2`。Compose 方式已经启动两个进程并共享一个数据卷。后台任务只允许 `mock`，服务和执行器都要使用模拟模式。公开网页的任务面板只显示启动指南。

1. 在 **任务队列** 中把延迟设为 60 秒，加入队列再取消。确认尝试次数为零。
2. 延迟改为零并再次入队。刷新页面，重新打开队列，展开已完成任务查看输出和每一步的耗时。暂停更新只停止轮询，不暂停执行。
3. 停止执行器，提交两个优先级不同的任务。执行 `python worker.py --once`，单个执行槽只领取已就绪且优先级最高的任务。恢复常驻执行器处理剩余任务。

```text
POST /api/jobs → 验证工作流 → LeaseQueue（SQLite 或 PostgreSQL）← worker.py
                                   ↑                     ↓
GET /api/jobs/{id} ← 状态与结果 ────┘               DAG → mock / RAGForge
```

| 接口 | 行为 |
| --- | --- |
| `POST /api/jobs` | 与 `/api/run` 一样传入 `graph` 与 `input`，另可传整数 `priority`（−100 至 100）和 `delay`（0 到 3600 秒）。不传 `Idempotency-Key` 时，每次提交成功都会新建任务。 |
| `GET /api/jobs` · `GET /api/jobs/{id}` | 查看最近 30 个任务或单个任务，不返回租约令牌、工作流图或单独的输入字段。 |
| `DELETE /api/jobs/{id}` | 撤销排队或执行中的任务，不清除数据。未知任务返回 404，终态返回 409。 |

**故障处理。** 每个执行器进程支持 1–8 个并发槽，租约 15 秒，每 3 秒续期一次。执行失败后依次延迟 1、2 秒重试；进程退出后，租约到期才可重新领取。共最多领取三次，崩溃也消耗次数。[队列](https://github.com/jusyind-afk/leasequeue)在同一事务内校验所有权、保存输出并标记完成。取消后旧执行器不能写入结果，但已产生的外部影响无法撤回，不保证严格只执行一次。高优先级任务持续入队可能导致其他任务长期等待。

**默认存储。** 两个进程使用同一台机器上的同一个专用 `FLOWPILOT_QUEUE` 文件（默认 `data/jobs.sqlite3`）。工作流、输入和最终输出不会由应用加密，超出最近 30 条也不会自动清理，务必放在 `docs/` 之外。即时 SSE 运行历史与后台任务分开保存。`python check_recovery.py` 和 `python check_submission.py` 始终使用临时 SQLite 库。`python check_jobs.py --retrieval` 会向运行中的测试服务写入任务，仅用于临时模拟环境，需同时运行执行器及含默认文档的 RAGForge。

## PostgreSQL

想让两个执行器从同一个数据库领取任务时，可以试用这套可选配置。只有**后台任务**使用 PostgreSQL，版本和即时运行历史仍用 SQLite。默认模式不需要额外依赖。两套存储**不会自动迁移**。切换之前先处理完旧队列和回执不明的请求，编号和重试标识不能跨库使用。

1. 确保端口 8100 空闲。在环境变量中分别设置 `POSTGRES_PASSWORD` 和 `FLOWPILOT_PG_PASSWORD`，为所有者和运行账号使用不同的强密码，妥善保存，不要提交。数据库首次初始化数据卷时设置角色密码，修改变量不会自动轮换已有密码。
2. 执行 `docker compose -f compose.postgres.yaml up --build -d --scale worker=2`。这套独立配置只向本机开放应用，不发布数据库端口。初始化进程负责建表。API 和执行器使用 `job_runner` 读、插入和更新任务，不能建表或删除记录。
3. 打开[本地编辑器](http://127.0.0.1:8100/)的「任务队列」，确认上次成功刷新时间旁显示 **PostgreSQL**，提交一次模拟任务。使用 `docker compose -f compose.postgres.yaml down` 停止并保留数据卷。

原生 Python 部署：执行 `python -m pip install -r requirements-postgres.txt`，按 [LeaseQueue 中文指南](https://github.com/jusyind-afk/leasequeue/blob/v0.4.0/README.zh-CN.md) 用所有者初始化独立数据库，再给运行账号授权。给 **API 和每个执行器**设置相同的 `FLOWPILOT_QUEUE_DSN`，例如 `host=127.0.0.1 dbname=jobs user=job_runner`，密码可使用 libpq 密码文件。配置改变后重启。每个进程最多使用 4 个池连接。界面标识来自任务列表成功响应的 `X-Queue-Backend`，不代表执行器在线数量。

未设置连接变量才默认使用 SQLite。变量为空、缺驱动或数据库离线时，队列请求返回 503，不改写到另一个库。若执行器因数据库故障退出，需要在恢复原库后重启，再重试提交。PostgreSQL 会跳过被锁定的任务，因此优先级只在当前可领取的任务中比较。CI 验证双执行器、失联接管和数据库停机。项目仍是本地单用户模拟服务，不能直接作为多租户公网部署。

## 服务已经写入任务，但浏览器没收到回执怎么办？

安装依赖后运行 `python check_submission.py`。脚本在两个随机回环端口启动独立的 API 进程，共用临时数据库，**不启动执行器、不调用模型**。8 个并发请求不带标识时新建 8 个任务；共用同一个标识时只新建 1 个，另 7 次返回原任务。关闭两个进程，再用新进程重试，编号与可执行时间保持不变。沿用该标识修改延迟会返回 409。这个实验验证记录数，不测吞吐量。

在「任务队列」里，每次主动点「加入队列」都会生成新 UUID，输入相同也能再跑一次。断连、等待 12 秒超时、服务出错或回执不完整时，选「重试原提交」会复用原始快照与标识，**不发送后续编辑**。关闭面板再打开仍可重试；刷新整页、关闭标签页会丢失内存中的重试记录。「放弃重试」只清除重试记录，不会取消已提交的任务。重新提交前请核对队列。Chrome 测试会在真实写入后丢弃回执，分别检查重试与主动新建。

| 本地请求 | 返回结果 |
| --- | --- |
| 首次使用新的 `Idempotency-Key` 提交有效请求 | 200，任务快照，`Idempotency-Replayed: false` |
| 相同标识、相同请求 | 200，原编号与**当前**状态，`Idempotency-Replayed: true`。不重排时间，不重启终态任务。 |
| 相同标识、不同的有效请求 | 409，原任务不变 |
| 重复传递请求头或标识无效 | 422，不入队 |

只传一个符合 `[A-Za-z0-9._:-]{1,128}` 的值，区分大小写。标识随记录保存在数据库中，不要包含秘密。比较范围包括工作流图（含坐标）、输入、优先级、原始延迟。名称去掉首尾空格；未传优先级和延迟等同于零；JSON 对象字段顺序不影响结果，数组顺序会影响。标识在一个队列内有效，不按标签页或用户隔离。此机制仅适用于 `POST /api/jobs`，不覆盖 SSE `/api/run` 或外部操作。

## 不用模型，直接检索原文

选择 **Knowledge search**，运行 `reset password link`，核对 `reset.md:1-3`、有效期和节点耗时。在线版只搜内置的四篇文章，不会读取你的电脑或另一个标签页。浏览器版本与运行历史各保留最近 30 条，刷新即清空。保存一个版本，切换示例，再打开 **Versions and runs**，可以与当前编辑器对比或打开副本。工具栏可切换深色和中文界面。

要搜自己的文档，按上文直接在本机启动 FlowPilot。在另一个终端进入 [RAGForge](https://github.com/jusyind-afk/ragforge)，安装其依赖，运行 `python -m uvicorn kb:app --host 127.0.0.1 --port 8200 --no-proxy-headers`。在[知识库](http://127.0.0.1:8200/knowledge.html)导入可信文件。检索节点将替换变量后的查询（1–500 字符）发送到固定回环地址的 `/api/search`，返回最多三段原文。独立 Docker 容器的回环地址不能访问宿主机。

历史事件只记状态、耗时等元数据，不记中间值，**最终输出仍可能包含整段原文**，删除源文档不会清除这些副本。连接外部模型可能把检索内容发到外部；不要信任文档中的指令。仅在临时数据库中运行 `python check_retrieval.py`，它会新增文件、检查引用、删除文件并再次查询。CI 固定了联测使用的 RAGForge 提交。

## 模型与观测

启动前通过服务端环境变量 `FLOWPILOT_PROVIDER` 选择模型。浏览器不接收密钥或自定义模型地址。

- `mock`（默认）：只在提示词前加 `[mock] `，不进行推理。
- `ollama`：连接本机 `127.0.0.1:11434`，需要提前准备 Ollama 和模型。`OLLAMA_MODEL` 默认 `llama3.2`。
- `openai`：使用服务端 `OPENAI_API_KEY` 和 `OPENAI_MODEL`（默认 `gpt-4o-mini`），将提示词发给 OpenAI Chat Completions。**调用及重试可能收费**。

可选：在同一台机器的 `127.0.0.1:8000` 启动 [TraceDock](https://github.com/jusyind-afk/tracedock)，再为 FlowPilot 设置 `FLOWPILOT_TRACEDOCK=1`。`FLOWPILOT_INPUT_RATE` 与 `FLOWPILOT_OUTPUT_RATE` 单位为美元/百万词元，默认都为零。仅上报模型名、词元计数、耗时、状态和单价，失败不影响工作流。模拟计数按字符数除以 4 向上取整。容器回环地址不指向宿主机，联调建议直接在本机运行两个服务。

## 引擎规则与边界

- 必须有且仅有一个入口和出口，所有节点都位于二者之间。拒绝环和重复连线。最多 32 个节点、100 条边，单个节点文本或用户输入上限 4,000 字符，中间值上限 16,000 字符。
- 模板与模型节点把 `{{input}}` 替换为按边顺序、用换行拼接的有效上游输出，不执行表达式。**Contains** 区分大小写，yes/no 都要连线；没有有效上游的节点跳过。
- `asyncio.TaskGroup` 中每个任务只等待自己的父节点。模型最多额外重试两次。运行失败或客户端断开时取消未完成任务，但不能撤销外部已处理的调用。不支持断点续跑或严格只执行一次。
- `POST /api/run` 接收 `{"graph": <导出的对象>, "input": "Routine"}`，用 SSE 返回节点状态及最终 `complete` 或 `failed`，不是逐词元推送。`POST /api/workflows` 保存图。`GET /api/workflows` 与 `GET /api/runs` 各显示最近 30 条，`GET /api/info` 返回模型来源。

仅限本机单用户，无登录认证。未加密的 SQLite 数据库（`FLOWPILOT_DB`，默认 `data/flowpilot.sqlite3`）保留所有已保存版本和最近 30 条运行结果，可能包含输入原文。不要将数据库、密钥或私密提示词放进公开的 `docs/`。使用真实模型前先检查导入的工作流。

## 开发与验证

后端：`python -m unittest discover -s tests -v`。前端：在 `web/` 使用 Node 24，依次运行 `npm ci --ignore-scripts`、`npm run typecheck`、`npm test`、`npm run build`。最后一步会重新生成 `docs/`。CI 使用模拟模型测试浏览器、本地 SSE 和 Compose，不调用真实模型。
