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
