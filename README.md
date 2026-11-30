# PediaMind 儿童健康助手

儿科预问诊与家庭健康助手（课程项目：儿科基座大模型与多智能体协同诊疗）。
功能包括：勾选症状加两个智能体协同问诊（A1 问诊、A2 复核）、分诊（观察还是就医）、每日状况记录（小变化先排查危险信号，再给出平和的解释）、科室推荐、附近医院、挂号（两步确认）、病历拍照识别与复查提醒、每周膳食计划（可发邮件）、家族健康图谱、保险提示。

**用真实儿科问诊数据训练和评测**：用公开数据集 IMCS-21（4,116 段真实儿科问诊）统计医生的追问习惯，让 A1 按数据多问 3 个关键问题；还在本机笔记本显卡上微调了一个儿科模型（Qwen3-4B + QLoRA），用来识别症状、写病历草稿，并按官方测试集和 Kimi 做了对比。见 [docs/IMCS21训练与评测.md](docs/IMCS21训练与评测.md)。

**提高问诊能力**：把 IMCS-21 训练集做成"相似问诊"知识库，A1 每答一题重新决定追问什么，问几个也是动态的（诊断有把握、又没有值得问的就停，拿不准就多问）；再训练一个本地问诊模型，只能从知识库候选里挑。用测试集做的模拟家长量化：问 5 个问题时，能问出的隐藏症状从改进前的 46.5% 升到 55.1%；同一个 Kimi 加上知识库后，从 39.0% 升到 66.4%。追问结束后按医生的写法给出诊断（主要诊断、诊断依据、鉴别诊断、建议检查；测试集上主要诊断与医生一致约 58%，医生的诊断在列出的诊断里约 89%），每个诊断旁写出可能性；出现危险信号或超出 10 种常见病时，也先按指南给出诊断和可能性，再给立即就医建议。诊断之后给出用药建议：用药模型从真实问诊里学医生常用哪类药（与医生一致 F1 50.9，先诊断再列常用药为 49.3），剂量只来自指南和说明书、按体重计算，处方药只提示需医生开具。同样的用药任务上，用医生用药微调的 Qwen3-4B 比 Kimi 高 16 分（54.6 对 38.2，同样 200 段），训练数据越多，逻辑回归和 Qwen 都越准；Qwen 与逻辑回归差别不显著，网站用更快的逻辑回归。网站还会记住每个孩子的情况：复诊时先问是不是同一次生病，是的话从上次知道的开始问、病程天数累加，上次有的症状先确认一次；在模拟复诊上（网站的问诊模型 + Harness），问 5 个问题后掌握的情况比家长重新讲一遍多 13～17 分，相当于每次复诊省约 5 个问题。见 [docs/问诊能力评测.md](docs/问诊能力评测.md)。

不配置任何 API key 也能完整运行（演示模式）。它是一个**多账号网站**：登录后使用，每个家庭的数据单独存放；可以用 Docker 部署到云服务器，让别人在任何地方登录使用，见 [docs/部署指南.md](docs/部署指南.md)。

## 快速开始

```bash
cd pediamind
python -m venv .venv
.venv\Scripts\activate            # macOS / Linux: source .venv/bin/activate
pip install -r requirements-app.txt
python -m app                     # 打开 http://127.0.0.1:8765，用 .env 里的 INVITE_CODE 注册第一个账号（管理员）
python tests/smoke_test.py        # 端到端检查（强制演示模式），应显示 109/109 checks passed
python tests/ocr_eval.py          # 病历识别评测（需要在 .env 配好视觉模型）
python tests/ocr_crosscheck.py    # 网上真实图片交叉验证（图片放在 data/raw/web_record_images/）
```

接入真实服务：把 `.env.example` 复制成 `.env`，填入你有的 key。要准备什么见 [docs/系统文档.md](docs/系统文档.md) 第 11 节。

放到网上：
- 用本机：双击 `start_public_site.cmd`，会得到一个 `https://…trycloudflare.com` 公网链接（电脑要一直开着、不睡眠）；
- 用云服务器：`python scripts/pack_for_server.py` 打包，上传后运行 `docker compose up -d --build`。

详见 [docs/部署指南.md](docs/部署指南.md)。

给老师演示：照 [docs/演示手册.md](docs/演示手册.md) 的路线操作，这份手册里也写了现场出意外时怎么办；备用录屏在 `demo/PediaMind-demo.mp4`，可以用 `node scripts/demo/record_demo.mjs` 和 `python scripts/demo/make_video.py` 重新录制。

## 目录

| 路径 | 内容 |
|---|---|
| `app/` | 系统代码：`agents/` 智能体，`knowledge/` 规则与知识，`plugins/` 外部服务插件，`web/` 网页，`accounts.py` 账号与登录 |
| `Dockerfile`、`docker-compose.yml`、`deploy/` | 网站部署（Docker + Caddy 自动 HTTPS） |
| `skills/pediamind-care/SKILL.md` | 给外部 Agent 用的技能说明（配合 `python -m app.cli`） |
| `tests/smoke_test.py` | 端到端冒烟测试 |
| `training/` | IMCS-21：数据转换、问诊清单统计、QLoRA 微调配置、本机推理与官方指标评测、本地模型服务 |
| `docs/` | 系统文档、部署指南、邮件配置指南、重新设计方案、数据源调研报告、危险信号标注说明、数据采集任务单 |
| `scripts/` | 数据处理：IMCS-21 统计、家长提问爬虫与清洗、政府文件核验 |
| `data/` | 原始与派生数据（不进版本库） |
| `app_data/` | 运行时数据：`auth.sqlite3` 账号，`accounts/<编号>/` 每个家庭的数据（不进版本库） |

诊断由 PediaMind 根据问诊作出，就诊时请把诊断和病历交给医生核对；用药前请核对说明书，处方药须由医生开具。紧急情况请拨打 120。
