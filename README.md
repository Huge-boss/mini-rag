# mini-rag

`helper/`(DocPaws)的精简重构:**功能基本齐全,但每个功能只占一个小文件,有明确的阅读顺序**。
后端 23 个文件约 3000 行,前端 17 个文件约 1000 行,单个文件最长约 300 行。

## 运行

```powershell
cd mini-rag
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env            # 至少填 LLM_* / EMBEDDING_* / SECRET_KEY

# 终端 1:后端
cd backend
..\.venv\Scripts\python.exe -m uvicorn main:app --reload --port 8000

# 终端 2:前端(开发模式,5173 端口,/api 自动代理到后端)
cd frontend
npm install
npm run dev
```

打开 <http://127.0.0.1:5173>:注册 → 新建知识库 → 上传 PDF → 提问。
接口文档:<http://127.0.0.1:8000/docs>。

只想要单进程:`cd frontend && npm run build` 之后,后端会自动托管 `frontend/dist`,直接开 <http://127.0.0.1:8000>。

## 怎么读(推荐顺序)

整个系统只有**两条主链**,先搞懂它们,其余都是围绕它们的管理功能。

### 第 0 步:地基(15 分钟)

| 文件 | 看什么 |
|---|---|
| `settings.py` | 所有配置在这儿;顶部的"配了才启用,没配就降级"是全局设计原则 |
| `models.py` | 17 张表,每张表上方有一句话说明。**先看 `Document` / `Chunk` / `IndexJob` / `IndexArtifact` / `Conversation` / `Message`** |
| `main.py` | 只做组装:挂路由、统一错误格式、启动时恢复被中断的索引任务 |

### 第 1 条链:入库 —— PDF 怎么变成"能检索的东西"

```
documents.py  上传:校验 PDF、按 sha256 去重存文件、同名冲突处理 → 创建 IndexJob
   ↓
tasks.py      把任务丢给后台(默认线程;配了 Celery 就丢给 worker)
   ↓
ingest.py     ★ 核心:manifest 对比 → 只处理新增/修改的文档 → 解析 → 切块 → 向量化 → 重建 FAISS → 登记新版本
   ↓
vectorstore.py  Embedding 调用 + FAISS 构建/加载      storage.py  本地盘 / S3 两种文件存储
```

`ingest.py` 里最值得细看的三件事:
1. **增量**:`compute_diff` 比较"上次索引的 {文档: hash}"和"现在的",得到 added/modified/deleted/unchanged。
2. **向量落库**:每个块的向量存在 `Chunk.embedding`,所以重建 FAISS 时没变的文档**不用再调 Embedding API**。
3. **版本化**:每次成功都写新目录 `indexes/{kb}/v{n}`,旧版本保留;失败的文档不进 manifest,下次任务自动重试。

### 第 2 条链:问答 —— 一个问题怎么变成带引用的回答

```
chat.py       ★ 总指挥:准备会话 → 检查索引就绪 → (深度模式先思考) → 检索预检 → Agent 回答 → 落库
  ├─ scope.py       范围:整库 / 文件夹 / 单文件,创建会话时锁定;题目点名某文档时自动收窄
  ├─ retrieval.py   检索漏斗:距离阈值 → (可选 Rerank) → top_k;带缓存;拒答文案
  ├─ agent.py       LangChain Agent + 5 个工具(统计/列出/查找文档、知识库检索、关键词搜索);逐 token 流式
  ├─ thinking.py    深度模式的"思考过程"流(单独调用,不影响 Agent)
  ├─ conversations.py  历史拼接(按字符预算裁剪) + 会话查询
  └─ memory.py      长期记忆:回答前注入、对话后(可选)自动提取
```

**拒答**是 `chat.py` 的"检索预检"完成的:库内一块够相似的都没有(距离 > `RETRIEVAL_MAX_DISTANCE`),直接返回固定文案,**不调用 LLM**。

**引用怎么来的(正文内联来源)**:
1. `agent._remember` 给本轮每个命中块一个**全局编号**(= 它在 `citations` 里的位置 + 1,跨多次工具调用也不重复),并写进给模型的片段标题 `[3 - 文件名]`。
2. 系统提示要求模型"依据某片段得出的结论,句末标 `[编号]`",只能用出现过的编号。
3. 前端 `markdown.js` 把正文里的 `[1]` / `[1][3]` / `[1,3]` 换成"文件名 +N"胶囊(只认 1..N 内的编号,代码块/链接里的不动),悬停看片段,点击打开 PDF 对应页。回答下面的"[1] 文件 · p页"列表仍保留,是本轮检索到的全部来源。
4. 同一份命中明细也存进 `RetrievalRun` 表(每条助手消息一条:问题、top_k、每块的文件/页/距离/片段)。界面入口:回答下方的 **「检索详情」** 按钮(`GET /messages/{id}/retrieval`),用来排查"为什么这么答"。

SSE 事件:`meta` → `thinking_chunk`(深度) → `tool_running`(深度) → `answer_chunk`(多次,最后一次 `finished=true` 带 `message_id` 和 `citations`) / `error`。

### 第 3 部分:管理功能(按需看)

| 文件 | 内容 |
|---|---|
| `auth.py` | 鉴权(见下节):注册/登录、`current_user`、归属校验 `owned_kb` / `owned_conversation` |
| `kb.py` | 知识库、文件夹 CRUD |
| `projects.py` | 项目(给会话分组,项目记忆只在项目内生效) |
| `ops.py` | 反馈、检索可解释(命中了哪些块/距离)、用量统计、读取评估结果 |
| `cache.py` | 检索缓存 + 限流(内存 / Redis 同一套接口) |
| `llm.py` | 构造 LLM(关闭模型自带思考,避免和 Agent 流式冲突) |

### 鉴权(从 helper 迁移的部分)

| 能力 | 实现 |
|---|---|
| 登录态 | 服务端签名 cookie(`SessionMiddleware`),只存 `user_id`,不给 JS 发 token;登录/注册时**先清空旧会话再写入**(防会话固定) |
| 密码 | bcrypt 哈希;长度 8~128(与 helper 一致);邮箱、用户名均唯一(409) |
| 未登录 | 所有业务接口统一 401(`current_user` 依赖) |
| 资源归属 | 知识库 / 文档 / 文件夹 / 索引任务 / 会话 / 消息反馈 / 项目 / 记忆:**不存在 → 404,存在但不是你的 → 403**(与 helper 的 `authz.py` 同一语义) |
| 提问时的二次校验 | `/chat` 里传入的 `kb_id`、`conversation_id`、`project_id`、`folder_id`、`document_id` 都会逐个校验归属,防止拿别人的会话/项目/文件夹当范围 |

没有迁移的:helper 里 `Service` 层 + 依赖注入的拆分(只是组织方式,逻辑已合并进各模块)。
验证见 `tests/authz.py`(下文)。

### 前端(`frontend/src`)

`api.js`(含 SSE 解析)→ `store.js` → `App.vue`(外壳) → `ChatPanel.vue`(核心:`send()` 里按事件类型拼消息) → 其余面板各管一页:
`FilesPanel`(文件夹 + 上传 + 同名冲突)、`IndexBanner`(索引进度轮询)、`MemoryPanel`、`OpsPanel`。

界面约定:
- **输入/确认都是锚点浮层**(`dialog.js` + `DialogHost.vue`),出现在被点击的按钮旁边,不用浏览器自带的 `prompt/confirm`。
- **左侧会话栏**(`ConversationList.vue`):`+ 新对话` / 项目(可折叠的文件夹,里面嵌套该项目的会话,文件夹上的 `+` 在项目内开新对话)/ 无项目的对话;每条显示相对时间(`time.js`),悬停显示 × 删除。刷新页面 = 一个空白新对话,侧栏顶部高亮"新对话"草稿,第一条消息发出后才真正保存。
- **消息流**(`MessageItem.vue`):用户消息右侧气泡,助手消息左侧通栏,内容限宽居中。
- PDF 画布按设备物理像素一一渲染(用 devicePixelRatio,不做固定倍数超采样,避免非整数缩放插值发糊),默认占窗口一半宽,窗口/浏览器缩放变化后自动重画。

**PDF 阅读器**(`PdfReader.vue`)用 **pdf.js 把一页画到 canvas 上**:点引用 → 页面右侧并排打开 PDF 并直接显示引用所在页(**对话 | PDF 分栏**,分隔条可拖动,宽度记在浏览器里),可上一页/下一页/输入页码/缩放。
没有沿用 helper 的"浏览器自带查看器放进 iframe":IDM 等下载工具会把 PDF 类型的页面/iframe 请求(甚至 `blob:` 地址)当成下载拦走,表现为弹出"重复的下载链接"、阅读器空白。
pdf.js 经 `fetch` 取字节(`/file?raw=true`,不声明为 PDF 类型),整个过程没有浏览器 PDF 导航,所以不需要改 IDM 设置。代价:画面是 canvas,不能选中复制文字;整份 PDF 要先下载完再显示。后端 `/file` 同时保持不带文件名、支持 Range。
点击回答里的引用 → 页面右侧并排打开 PDF 并跳到引用页(**对话 | PDF 分栏**),中间的分隔条可拖动,宽度记在浏览器里。helper 的 `PdfReaderWithChat.vue`(528 行)还自带历史栏和输入框,依赖一堆组件;这里的对话页本身就在左边,所以只取了分栏 + 拖动这部分。

## 与 helper 的取舍

| 保留(功能等价,实现压缩) | 简化 | 去掉 |
|---|---|---|
| 解析/切块/manifest 增量/索引任务与版本/解析失败记录;Agent 工具与深度模式;引用与范围;长期记忆与项目;缩略图与在线阅读;Rerank/检索缓存/限流;用户/知识库/文件夹;反馈与用量;评估 | api/usecases/domain/infra 四层 → 一个功能一个文件;对话历史按**字符**预算裁剪(不再依赖 tiktoken 下载编码);增量时**复用已存向量**(helper 每次全量重新向量化) | `Answer`/`KbFile` 表、幂等键、文档正文冗余存储、Playwright/Vitest 套件、pdfjs 自绘阅读器 |

## 基础设施:默认降级,配了即切换

| 能力 | 默认(零依赖) | 切换方式 |
|---|---|---|
| 数据库 | SQLite 文件 | `.env` 设 `DATABASE_URL=postgresql+psycopg://...` |
| 文件存储 | 本地磁盘 | `STORAGE_BACKEND=s3` + `S3_*`(MinIO)—— **当前 `.env` 已启用** |
| 索引任务 | 后台线程 | `TASK_BACKEND=celery`,另起 `celery -A tasks:celery_app worker --pool=solo`(在 `backend/` 下) |
| 缓存/限流 | 进程内存 | `CACHE_REDIS_URL=redis://...` |

切换只改 `.env`,不改代码。

**MinIO**:沿用 helper 的本机 MinIO(`D:\minio\start.bat`,API `9005`、控制台 `9000`,账号 `minioadmin`)。mini-rag 用**独立的桶 `mini-rag`**(不存在会自动创建),不会和 helper 的 `kb-files` 混在一起。`S3_ENDPOINT_INTERNAL` 与 helper 的变量名相同,可直接照抄。MinIO 没启动时后端会报"无法连接对象存储"并提示解决办法;临时不想用就把 `.env` 里 `STORAGE_BACKEND` 改成 `local`。
已实测:上传 → 对象写入桶 → 经 API 读回 PDF/缩略图 → 检索问答 → 删除文档清除对象;`tests/e2e.py` 在 MinIO 模式下 44/44 通过。

**尚未实际跑过**的非默认路径:Postgres、Celery、Redis(代码已写好,但开发机没有这些服务),首次启用请先小范围试。

## 测试与评估

```powershell
# 端到端(临时目录 + 真实 LLM/Embedding,约 30 秒):注册→建库→上传→增量→问答→拒答→范围→SSE→深度→反馈→记忆→级联删除
$env:PYTHONUTF8=1; .\.venv\Scripts\python.exe -W ignore tests\e2e.py

# 鉴权(约 10 秒,几乎不花钱):未登录访问全部 39 个接口必须 401;用户 B 对用户 A 的资源做 33 种越权操作必须被拒
.\.venv\Scripts\python.exe -W ignore tests\authz.py

# Golden 20(约 1 分钟):20 道题 + 2 份 PDF,输出通过率和 CSV
.\.venv\Scripts\python.exe -W ignore eval\run_eval.py
```

**评估为什么保留、为什么这么精简**:`RETRIEVAL_MAX_DISTANCE` 没有"标准答案",只能用数据标定。`run_eval.py` 记录每道题最近块的距离,并建议阈值落在"库内最大距离"与"库外最小距离"之间。
当前(bge-m3):库内 0.59–0.89,库外 1.18–1.37,阈值设 1.05;**换 Embedding 模型、改切块参数后请重跑**。
helper 里的多模式对比(检索-only / 全流程 / Agent)只服务于调参研究,没有迁移。

## 已知限制

- Golden 20 只有 3 道库外题,拒答阈值的标定样本偏少;换成你自己的文档后建议扩充 `eval/golden_20.jsonl`。
- 只支持文本型 PDF,扫描件没有 OCR(和 helper 一致)。
- PDF 阅读器已用真实浏览器自动化验证(12 页 PDF:点引用跳到第 7 页、翻页、缩放、分栏拖动);"IDM 不再拦截"需要在装了 IDM 的环境里确认。
- `tests/authz.py` 里的 "未登录全部 401" 用的是 OpenAPI 接口清单,新增接口会自动被覆盖。

