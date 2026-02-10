# Radiology Entities 抽取工具

这是一个用于从中文放射学报告中抽取解剖部位（keyword）与疾病描述（illness）的 Python 项目。它基于规则与知识图谱（knowledgegraph）+ 模式匹配的混合方法，面向批量报告处理、标注预处理与知识库构建。
项目主要解决行业两大痛点：
1. **实时性问题**：医生在提交报告的瞬间就需要得到实时质量反馈，因此无法使用大模型。本项目使用了知识图谱规则引擎来解决实时性问题。另外，在清洗文本时，采用了Flashtext关键词匹配技术，提升了文本处理速度，实现毫秒级解析。
2. **方言问题**：不同医院之间的报告风格存在很大差异，对于同一种疾病存在大量不同的描述。然而，医疗报告是闭源数据，大模型在处理方言问题上存在很大幻觉。本项目采用了20年资历的放射专家维护知识库，解决方言问题。

## 核心功能
- 文本预处理：清洗、同义词/缩写替换、范围展开等（`tools/medical_preprocessor.py`）。
- 解剖实体抽取：基于本地修改过的 FlashText 处理器（`flashtext/keyword.py`）进行高性能匹配（`Extract_Entities.Extract_Keywords`）。
- 虚拟短句切分：将长句重分割为聚焦实体的短句，保证锚点的局部上下文准确。
- 方位与属性抽取：从局部上下文推断左右/双侧等方位信息（`tools/Get_Attributes.py`）。
- 疾病描述抽取：句内分组 + 模式匹配逻辑来获取每个实体对应的病理描述（`get_all_illness_descriptions`）。
- 后处理：阳性判断、歧义消解与实体合并，最终产出结构化记录（`tools/disambiguation.py`、`tools/entity_merge.py`）。
- **数据迁移与向量化**：支持将 SQLite 结构化结果迁移至 PostgreSQL，并自动调用 Embedding API 为“结论”字段生成 1024 维向量用于相似度检索（`save_to_db.py`）。
- **医学影像全文/向量检索系统**：基于 Flask + pgvector 的现代化 Web 界面，支持语义搜索、Rerank 精排、相似度阈值过滤以及百万级结果的后台导出服务。

## 检索系统与导出
本项目集成了一个高性能的放射学记录检索系统（位于 `radiology_search/`），其核心特性包括：
- **混合检索**：结合 `pgvector` 的向量余弦相似度检索与 `Rerank` 精排模型（bge-reranker），大幅提升检索准确率。
- **阈值筛选与大批量导出**：支持设置相似度阈值（1 - cosine_distance），并提供后台异步导出任务。
- **Keyset 分页**：采用游标分页技术，支持在 5100 万级大数据量下实现平滑的分批拉取与进度展示。
- **交互式 UI**：实时反馈检索进度、统计分布图表（方位/部位分布）以及分片 Excel 压缩包下载。

## 设计与流程简介
整体流程由 `Extract_Entities.text_extrac_process` 或 `Extract_Entities.report_extrac_process` 驱动，主要阶段为：

1. 文本预处理（分句、同义词替换、医学表达展开）
2. 知识图谱加载与 FlashText 处理器构建（`config/knowledgegraph.xlsx`）
3. 基于 FlashText 的关键词匹配，生成带有 `partlist`、`axis`、位置（start/end）等信息的锚点
4. 将长句切分为虚拟短句并重新对齐实体坐标
5. 提取方位并按短句分组抽取疾病描述（illness）
6. 后处理（阳性检测、歧义消解、实体合并）并输出 JSONL

先决条件：已安装 Python 3.8+。推荐在虚拟环境（venv/conda）中运行。

**检索系统额外要求**：
- **PostgreSQL 15+**：需安装 [pgvector](https://github.com/pgvector/pgvector) 扩展。
- **AI 模型接口**：需运行兼容 OpenAI 协议的 Embedding (bge-m3) 与 Rerank (bge-reranker-v2-m3) 模型服务。默认地址可在 `radiology_search/config.py` 中修改。

1) 克隆仓库

```bash
  - `short_sentence_match.py`: 短句与原句的匹配算法，支持多子句匹配并返回位置与相似度。
  - `Knowlege_split.py`: 将知识图谱的 Excel 切分为按一级部位的文本分片，便于查看与维护。
  - `Konwnlege_complete.py`: （辅助脚本）借助本地 LLM 或远端接口为知识图谱节点补全结构化属性并修复 JSON 输出。
  - `__init__.py`: 工具包初始化（空文件，便于以包形式导入）。
```


建议使用 pip 安装根目录下的 `requirements.txt`：

```bash
source .venv/bin/activate
pip install -r requirements.txt
```
3) 准备配置和知识图谱

- `config/config.ini`：主配置文件，控制分句标点、规则词表位置等（仓库内已有示例）。

4) 运行示例（处理单个 JSONL 报告文件或目录）


```bash
# 处理单个文件并输出到 result/
python report_process.py --input result/reports.jsonl --output result/extracted.jsonl

# 将结果导入数据库并向量化
# 需先在 PostgreSQL 中创建数据库并安装 pgvector 扩展
python save_to_db.py

# 启动检索 Web 服务 (默认 5000 端口)
python app.py
```

请注意：`report_process.py` 支持并行处理、采样等选项，详细参数可在脚本顶部查看或直接运行 `python report_process.py -h`。

## 文件与模块
- `Extract_Entities.py`：主抽取逻辑入口（构建处理器、实体抽取、短句重分割、描述抽取与流水线封装）。
- `report_process.py`：批量处理与脚本化入口，包含多进程/多线程选项与进度展示。
- `save_to_db.py`：数据迁移工具，连接 SQLite -> PostgreSQL，并调用 Embedding API 实现结论向量化。
- `app.py`：检索系统 Web 入口（Flask）。
- `radiology_search/`：检索后端核心逻辑。
  - `db.py`：PostgreSQL 交互与 pgvector 召回（含 Keyset 分页逻辑）。
  - `ai_client.py`：Embedding & Rerank 模型客户端。
  - `search_service.py`：检索逻辑流控。
  - `export_task.py`：后台异步导出任务管理器。
- `Entities_to_Doccano.py`：将抽取结果转换为 Doccano 标注格式的工具。
  - `medical_preprocessor.py`：预处理与替换规则
  - `Get_Attributes.py`：方位、属性与疾病描述抽取
  - `entity_merge.py`：实体合并与裁剪
  - `medical_expander.py`：医学缩写展开
  - `text_utils.py`：若干文本/正则工具
- `flashtext/keyword.py`：本项目修改过的 FlashText 实现（用于高速关键字匹配）。
- `config/`：配置文件与词表，核心文件 `config.ini`、`knowledgegraph.xlsx`。
## report_process.py 所需的 Excel 输入格式（必需字段）

`report_process.py` 会从 `radiology_data` 目录读取 `.xlsx` 文件并合并为一个数据集。Excel 文件中必须包含以下字段（列名为中文）：

- `描述`：影像报告的主体描述文本（string）。用于抽取实体与疾病描述。
- `结论`：报告结论文本（string），会用于部分抽取或作为去重依据。
- `部位`：检查的解剖部位（string），用于过滤与定位（示例：'胸部'、'右肺'）。
- `性别`：患者性别（string，可选但建议提供，示例：'M' 或 'F' 或 '男'/'女'）。
- `影像号`：检查或影像的唯一编号（用于追溯输出结果）。
- `设备`：检查设备/模态（例如 'CT','MR','DR','MG' 或 'DX'）。脚本会把 'DX' 替换为 'DR' 以兼容。

可选字段（若存在则会被保留到输出）：

- `unique_id`：数据库中 `reports` 表的主键，采用 `INTEGER PRIMARY KEY AUTOINCREMENT` 自增长生成。
- `applyTable`：申请单/检查单文本（如果需要，可传入，当前脚本以空字符串占位）。

注意：脚本会在合并后以 `结论` 列做去重（drop_duplicates("结论")），因此请确保 `结论` 字段不丢失重要信息以免误删记录。
## 配置与调优建议
- 通过编辑 `config/config.ini` 调整 `deny_words`、`tipwords`、`stop_pattern` 等规则可快速改变抽取敏感度。
- 向 `config/knowledgegraph.xlsx` 添加或修改同义词和坐标信息可直接生效，无需改动代码。
## 例子
```
左肺上叶见4*3mm结节，伴轻度磨玻璃影。
```json
{
  "keyword": "肺上叶",
  "position": "肺上叶",
  "partlist":[["胸部","肺","肺上叶"]], #如果position存在歧义，可能包含多个不同的列表，例如“胫骨”可能同时属于膝关节和踝关节
  "orientation": "左",
  "illness": "见结节, 伴轻度磨玻璃影",
  "positive": "3=主要病变,2=次要病变（被主要病变累及、侵犯、积压等）,1=老年性改变或先天变异,0=正常" ,
  "original_short_sentence":"左肺上叶见结节，伴轻度磨玻璃影",
  "measure": 4.0, #句子中最大的测量值，单位为mm
  "percent": 0.0, #句子中最大的百分比
  "volume": 0.0 #句子中的体积，单位为ml
}
```

## 依赖
项目依赖列在 `requirements.txt`，请通过 pip 安装。主要依赖示例包括：pandas、numpy、tqdm、pydantic、requests、python-dotenv 等。

## 贡献
欢迎提交 issue 与 PR。建议：
- 提交可复现的单元测试与示例数据。
- 对知识图谱（Excel）或 `config.ini` 的修改请在 PR 中补充变更说明。

## 许可证
项目包含 `LICENSE` 文件，请查阅以了解许可协议。

---
更多实现细节请阅读仓库中 `docs/entity_extraction.md`。
