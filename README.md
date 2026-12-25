# Personal Agent · 长期记忆个人助手

一个能**长期记住你**的个人 Agent：基于 **Dify 工作流 + n8n 记忆核心 + Notion 记忆库 + 本地向量语义记忆** 搭建。
按《个人Agent完整对话工作流设计文档》实现「理解用户 → 共同思考 → 形成决定 → 制定计划 → 授权执行 → 反馈结果 → 复盘」的闭环。

> 本仓库不包含任何个人记忆数据与密钥，所有密钥、账号 ID、服务器地址均已替换为占位符（`YOUR_*` / `NOTION_DB_*`），按下方步骤填入你自己的即可使用。

## 功能

- **对话与思考**：路由分流（快速 / 完整）、前置判断（分流、改写、联网意图、对话阶段一次完成）、主对话、失败补救、输出解析
- **三层记忆**
  1. 最近几轮对话（会话上下文）
  2. 人物画像 + 稳定事实（Notion 记忆库，按对话轮次自动做画像增量分析）
  3. 长程语义记忆（每轮问答原文写入 Weaviate，按语义召回相关旧对话）
- **记忆闭环**：记忆确认 / 遗忘 / 限制 / 待确认推断（Pending）的确认与否决
- **计划与决策**：计划、任务、执行记录、决策档案写入 Notion
- **联网搜索**与实时天气（open-meteo）

## 架构

```
              ┌───────────────────────── Dify（对话工作流，advanced-chat）─────────────────────────┐
用户 ⇄ 对话页 ⇄│ 路由 → 前置判断 → 语义召回 → 主对话 → 解析输出 → 写入长程记忆                │
              │    ├─ 画像分支：计数 → 读取画像上下文 → 画像增量分析 → 写入画像                     │
              │    └─ 联网搜索 / 天气 / 计划复盘 / 记忆列表 / 推断确认                              │
              └───────────────────────────────────────────────────────────────────────────────────────┘
                   │ HTTP  X-Personal-Agent-Key                       │ HTTP  :11435
                   ▼                                                  ▼
            n8n（记忆核心，:5678）                            memory-service（本地向量服务）
                   │ Notion API                                       │ GraphQL
                   ▼                                                  ▼
            Notion（记忆库 / 计划执行 / 决策档案）                Weaviate（AgentTurn 向量集合）
```

## 目录结构

```
personal-agent/
├── docs/设计文档.md                   # 原始设计文档
├── workflows/
│   ├── dify-personal-agent.yml        # Dify 工作流 DSL
│   └── n8n-personal-agent-core.json   # n8n 工作流（记忆 / 计划 / 决策核心）
├── memory-service/
│   ├── mem_server.py                  # 语义记忆服务（fastembed + Weaviate）
│   ├── requirements.txt
│   ├── embed.service                  # systemd 常驻配置模板
│   └── watchdog.sh                    # 服务看门狗（可选）
└── deploy/
    ├── docker-compose.n8n.yml         # n8n 容器
    └── crontab.example
```

## 运行前提

| 组件 | 说明 |
| --- | --- |
| Docker + Docker Compose | Dify / n8n / Weaviate 都以容器运行 |
| Dify 1.20.0 | 官方 docker compose 部署 |
| Notion | 3 个数据库 + 1 个 integration（字段见下） |
| Python 3.10+ | 跑 memory-service，依赖 fastembed 0.10.0 |
| LLM | OpenAI 兼容接口；工作流默认模型名 `deepseek-v4.1-flash-1214`，可导入后改成你已有的模型 |
| 联网搜索 | 一个 Anthropic Messages 兼容接口（POST /v1/messages + x-api-key），没有可禁用该分支 |

## 部署步骤

### 1. 安装 Dify

按 Dify 官方 docker 方式部署（1.20.0 测试通过），记录访问地址（默认 80 端口，可自行改端口）。
Dify compose 默认会创建 Docker 网络 `docker_default` 和 Weaviate 容器（名字形如 `docker-weaviate-1`），后面会用到。

### 2. 准备 Notion 的 3 个数据库

新建以下 3 个 Notion 数据库，字段名必须一致，并把每个库都「Connect to」你的 integration：

**① Personal Agent · 记忆库**

| 属性名 | 类型 | 选项 |
| --- | --- | --- |
| 名称 | title | |
| Key | rich_text | 记忆唯一标识，如 `life.exercise` |
| Type | select | `Fact` `Inference` `Meta` `Profile` `Pattern` |
| Status | select | `Active` `Superseded` `Dropped` `Succeeded` `Partial` `Failed` `Pending` |
| Content | rich_text | |
| 用户 | rich_text | 你的用户 ID |

**② Personal Agent · 计划执行**

| 属性名 | 类型 | 选项 |
| --- | --- | --- |
| 名称 | title | |
| Key | rich_text | |
| Type | select | `Plan` `Task` `Execution` |
| Status | select | `Active` `Superseded` `Dropped` `Succeeded` `Partial` `Failed` `Done` |
| Content | rich_text | |
| 用户 | rich_text | |
| Parent | relation → 本库 | 任务/执行挂到所属计划下 |

**③ Personal Agent · 决策档案**

| 属性名 | 类型 | 选项 |
| --- | --- | --- |
| 名称 | title | |
| Key | rich_text | |
| Type | select | `Decision` |
| Status | select | `Active` `Superseded` `Dropped` `Succeeded` `Partial` `Failed` |
| Content | rich_text | |
| 用户 | rich_text | |
| Plan Ref | relation → 计划执行库 | |

记下 3 个库的 database ID（32 位十六进制，在库的 URL 里或 Notion API 获取）。
再准备一个你自己的**用户 ID**（任意 UUID，如 `uuidgen` 生成），Dify 与 n8n 里要填同一个值。

### 3. 启动 n8n

```bash
cd deploy
docker compose -f docker-compose.n8n.yml up -d
```

打开 http://localhost:5678 完成初始化，然后：

1. 新建两个凭据：
   - **Header Auth**：Name 填 `X-Personal-Agent-Key`，Value 填你自己生成的随机串（如 `openssl rand -hex 32`）
   - **Notion API**：填你的 Notion integration secret
2. 编辑 `workflows/n8n-personal-agent-core.json`，替换占位符（导入前替换最省事）：
   - `NOTION_DB_MEMORY_ID` → 记忆库 ID（13 处）
   - `NOTION_DB_PLAN_ID` → 计划执行库 ID（10 处）
   - `NOTION_DB_DECISION_ID` → 决策档案库 ID（3 处）
   - `YOUR_USER_ID` → 你的用户 ID（1 处）
   - `YOUR_HOST_IP` → 仅遗留节点 `History Query` / `Memory Vector` 使用，主链路不用，可不管或直接删除这两个节点
3. n8n → Workflows → Import from File 导入
4. 打开工作流，给带凭据的节点重新选择刚才建的凭据（Notion 节点选 Notion account，Webhook 选 Header Auth）
5. 激活工作流（Active），确认 Webhook path 为 `personal-agent`

### 4. 部署语义记忆服务

```bash
sudo mkdir -p /opt/personal-agent && sudo cp -r memory-service /opt/personal-agent/
cd /opt/personal-agent/memory-service
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

export WEAVIATE_API_KEY=<Dify 的 docker/.env 或 docker/envs/vectorstores/weaviate.env 里的 WEAVIATE_API_KEY>
export WEAVIATE_CONTAINER=docker-weaviate-1   # 以 docker ps 实际名字为准
export EMBED_CACHE_DIR=/opt/personal-agent/embed-models
python3 mem_server.py 11435
```

- 首次启动会下载向量模型 `BAAI/bge-small-zh-v1.5`（约 90MB）
- 验证：`curl http://127.0.0.1:11435/` 返回 `{"ok": true, ..., "dim": 512}`
- 常驻运行：把 `embed.service` 里的路径和 `WEAVIATE_API_KEY` 改成你的，复制到 `/etc/systemd/system/embed.service`，执行 `sudo systemctl enable --now embed.service`
- 可选看门狗：参考 `deploy/crontab.example` 把 `watchdog.sh` 加进 crontab

### 5. 在 Dify 配置模型

- Dify → 设置 → 模型供应商 → 添加 **OpenAI-API-compatible** 供应商，填你的 API Base URL / Key
- 添加模型 `deepseek-v4.1-flash-1214`（或导入工作流后把各 LLM 节点改成你已有的模型）

### 6. 导入 Dify 工作流

用文本编辑器打开 `workflows/dify-personal-agent.yml`，先替换下列占位符再导入：

| 占位符 | 处数 | 替换为 |
| --- | --- | --- |
| `YOUR_N8N_WEBHOOK_KEY` | 11 | 第 3 步 Header Auth 里设的 key |
| `YOUR_USER_ID` | 11 | 你的用户 ID（与 n8n 一致） |
| `YOUR_HOST_IP` | 2 | 宿主机在 Docker 网桥里的 IP（WSL 里用 `ip addr show eth0`，或 `docker network inspect docker_default` 看 Gateway，常见 `172.20.0.1`） |
| `YOUR_LATITUDE` / `YOUR_LONGITUDE` | 各 1 | 你所在城市的经纬度（天气节点） |
| `YOUR_LLM_GATEWAY:3000` | 1 | 你的联网搜索服务地址（Anthropic Messages 协议） |
| `YOUR_ANTHROPIC_API_KEY` | 1 | 联网搜索服务的 API Key |

然后：Dify → 工作室 → 导入 DSL 文件 → 选择该 YAML → 发布。

### 7. 验证

1. `curl http://127.0.0.1:11435/` → `{"ok":true,...,"dim":512}`
2. Dify 对话页发一条消息 → 能正常回复
3. 说「记住：我下周三要交物业费」→ 新开会话问「我什么时候交物业费」→ 能答出
4. 连续聊约 15 轮 → 触发画像增量分析（Notion 记忆库出现 Profile / Inference 记录）

## 占位符与环境变量速查

| 位置 | 名称 | 说明 |
| --- | --- | --- |
| Dify YAML | `YOUR_N8N_WEBHOOK_KEY` | n8n Webhook 的 Header Auth key |
| Dify YAML / n8n JSON | `YOUR_USER_ID` | 自己定的 UUID，两边必须一致 |
| Dify YAML | `YOUR_HOST_IP` | 容器访问宿主机的 IP |
| Dify YAML | `YOUR_LATITUDE` / `YOUR_LONGITUDE` | 天气城市坐标 |
| Dify YAML | `YOUR_LLM_GATEWAY` / `YOUR_ANTHROPIC_API_KEY` | 联网搜索服务与 key |
| n8n JSON | `NOTION_DB_MEMORY_ID` / `NOTION_DB_PLAN_ID` / `NOTION_DB_DECISION_ID` | 三个 Notion 库 ID |
| 环境变量 | `WEAVIATE_API_KEY` | memory-service 访问 Weaviate 的 key（必填） |
| 环境变量 | `WEAVIATE_CONTAINER` | Weaviate 容器名，默认 `docker-weaviate-1` |
| 环境变量 | `EMBED_CACHE_DIR` | 向量模型缓存目录，默认 `~/.cache/embed-models` |
| 环境变量 | `HF_ENDPOINT` | 模型下载源，默认 `https://hf-mirror.com` |

## 说明

- 本仓库**不包含任何个人记忆数据与密钥**：个人实例的 Notion 数据、Weaviate 向量数据、Dify 数据库均未打包。
- 联网搜索节点依赖 Anthropic Messages 兼容 API（`/v1/messages`），没有该服务可禁用/删除该分支，其余功能不受影响。
- 天气节点用 open-meteo 免费接口，改经纬度即可。
- n8n 导出文件里的 credential 只是引用（id + 名字），不含密钥值；导入后重新选择一次凭据即可。
- n8n 工作流里 `History Query`、`Memory Vector` 是旧版本遗留节点（指向 8791/8793 端口），主链路不使用，可以删掉。
- 设计依据见 `docs/设计文档.md`。