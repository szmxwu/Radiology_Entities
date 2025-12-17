# 解剖实体与疾病描述抽取流程详解

本文档基于 `Extract_Entities` 项目的源码，梳理解剖实体（`keyword`）与疾病描述实体（`illness`）的抽取流程，帮助开发者快速理解端到端的处理链路与可扩展点。

## 总体流程概览

整个抽取过程由 `Extract_Entities.text_extrac_process` 驱动，核心步骤如下：

1. **文本预处理**：`tools.medical_preprocessor.preprocess_text` 对原始句子进行清洗、扩展和同义词标准化。
2. **解剖实体识别**：`Extract_Keywords` 使用统一构建的 FlashText 处理器在预处理文本中定位解剖实体，生成锚点信息。
3. **虚拟短句重分割**：`resplit_sentence_by_entities` 将长句切分为聚焦实体的“虚拟短句”，并调整实体位置信息。
4. **方位补全与疾病描述获取**：`extract_orientation` 补全方位后，`get_all_illness_descriptions` 针对每个实体提取对应的病理描述（`illness`）。
5. **后处理**：包括阳性判断、歧义消解与实体合并，确保输出结构化结果的一致性。

下文重点描述 `keyword` 与 `illness` 的来源及内部逻辑。

## 文本预处理基础

预处理阶段由 `tools.medical_preprocessor.MedicalPreprocessor` 完成，主要功用包括：

- **分句与结构化**：`split_sentences` 根据 `config.ini` 中的停顿符号，将原文拆分为句子并保留起始位置。
- **基础清洗**：删除编号、噪声符号与多余空格，归一化中英文标点、大小写。
- **同义词与缩写替换**：通过 `ReplacementRules` 动态加载 `config/replace*.xlsx` 中的规则，对高频术语、设备特定词汇做统一替换。
- **医学模式扩展**：借助 `MedicalExpander` 将范围表达式（如“腰3/4”）展开为标准解剖词汇，保证后续匹配覆盖率。
- **输出结构**：每个句子以 `{"original": 原句, "preprocessed": 预处理后句子}` 形式返回，供下游使用。

预处理的目标是最大化解剖实体被知识图谱命中，同时为句法规则提供稳定、简洁的上下文。

## 解剖实体（keyword）提取

### 1. 知识图谱加载与统一处理器构建

`build_unified_processor` 读取 `config/knowledgegraph.xlsx`（或标题模式对应的 `knowledgegraph_title.xlsx`），并完成以下操作：

- **多层级聚合**：遍历一至六级部位字段，构建父子路径 `partlist`，同步缓存父节点的整体坐标范围（`axis_cache`）。
- **同义词映射**：拆分每个层级的同义词（以 `|` 分隔），将所有同义词映射到相同的 `(partlist, axis)` 信息集合。
- **FlashText 处理器填充**：将上述聚合结果写入 `KeywordProcessor`，得到统一的高速匹配器，避免传统多处理器切换带来的性能损耗。

该处理器被缓存为 `report_processor` 与 `title_processor`，分别覆盖报告正文与标题场景。

### 2. FlashText 实体匹配

`Extract_Keywords(text, version, modality)` 对预处理句子执行 FlashText 抽取，得到包含多层信息的实体锚点：

- `keyword`：在文本中实际匹配到的串（保留原文形态）。
- `position`：知识图谱中的标准化部位名（路径终点）。
- `partlist`：同一实体在知识图谱中的父子链路，用于后续歧义消解/实体合并。
- `axis`：对应节点的解剖坐标区间，结合上下文可用于定位与冲突消解。
- `start` / `end`：实体在预处理句子中的字符范围。

FlashText 匹配只负责定位实体，未涉及句法语义，因此直接保留了较大的上下文窗口。

### 3. 虚拟短句重分割与锚点标准化

为保障病理描述定位的准确性，`resplit_sentence_by_entities` 会：

- 以逗号等弱分隔符对长句进行再次切分，同时剔除引用模板语（`BOILERPLATE_KEYWORDS`）。
- 检查强依存关键词（如“压迫”、“引起”），在需要时合并相邻子句，防止实体与描述被拆散。
- 根据虚拟短句的起始坐标重新计算实体的 `start` / `end`，并记录 `sentence_start`、`long_sentence`、`short_sentence` 等上下文字段。

这一阶段确保每个实体锚点具有精准的局部上下文，为 `illness` 抽取提供稳定输入。

### 4. 方位推理与后续准备

`tools.Get_Attributes.extract_orientation` 在虚拟短句中两轮搜索：

1. **显式提取**：从实体前后查找“左/右/双/两”等方位词，支持括号内表达。
2. **上下文推理**：若实体属于双侧器官且未找到显式方位，尝试从邻近实体继承信息。

处理结果写回 `orientation` 字段，同时实体列表被按 `sentence_index` 与位置排序，为下一步骤分组做准备。

## 疾病描述（illness）提取

疾病描述由 `tools.Get_Attributes.get_all_illness_descriptions` 主导，核心思想是“句内分组 + 模式匹配”。

### 1. 按虚拟短句分组与连接词切分

- 以 `short_sentence` 为键，将同一句中的所有实体聚合。
- `_split_by_connector` 识别“伴有/合并/并”等连接词，并在两侧同时存在实体时断开子句，避免描述跨实体串联。
- 每个子句内的实体根据局部偏移重新对齐，保证下游计算的 `start` / `end` 是相对坐标。

### 2. 对单个实体执行描述抽取

`get_illness_description` 对子句中的实体依次处理：

1. **定位实体顺序**：仅依赖实体在列表中的顺序，不再访问全局绝对坐标。
2. **引导词裁剪**：检测 `config.ini` 中的 `tipwords`（如“提示”、“考虑”），若它们位于目标实体前并左右均存在实体，则裁剪掉引导部分，防止描述被错误吸收。
3. **上下文窗口计算**：
   - `left_text`：前一个实体末尾与当前实体开头之间的文本。
   - `right_text`：当前实体末尾与下一个实体开头之间的文本；若右侧极短，会尝试使用句子末尾补足。
4. **模式识别**：
   - *否定前置模式*：若句子以 `deny_words`（如“未见”）开头，且右侧描述很短，则构造“未见+描述”型表达。
   - *倒置句模式*：当右侧无内容且左侧存在描述（且不含引导词）时，取左侧作为描述。
   - *默认后置模式*：清理 `stopwords` 与标点后，返回右侧文本。
5. **结果写入**：以 `(sentence_index, keyword)` 为键保存结果，并回填到原实体列表中。

### 3. 配置驱动的灵活性

`RULE_KEYWORDS` 动态读取以下配置项，便于在医疗场景中持续调优：

- `deny_words`：常见的否定前缀（例如“未见”、“未发现”）。
- `tipwords`：提示/引导性词语，决定是否需要裁剪句首。
- `stop_pattern`：需要在描述中剔除的噪声字符。
- `illness_words`、`sole_words`：辅助后续阳性判断及异常描述识别。

通过更新 `config.ini`，即可调整病理描述抽取的敏感度和覆盖面。

## 关键交互与后续步骤

- **阳性判断**：`get_positive` 综合测量值与疾病描述词汇对 `illness` 进行阳性/阴性标注。
- **歧义消解**：`tools.disambiguation.disambiguate_entities` 借助 `partlist`、`axis` 与上下文实体，解决一词多义问题。
- **实体合并**：`tools.entity_merge.merge_part` 在父子节点、标题模式之间做裁剪合并，减少冗余。

这些环节虽然不直接生成 `keyword`/`illness`，但依赖上游产物，确保最终结构化结果可用于知识图谱构建和统计。

## 示例：从原句到结构化输出

以句子“左肺上叶见结节，伴轻度磨玻璃影。”为例：

1. **预处理**：句子被标准化，拆分为一个虚拟短句。
2. **关键词抽取**：FlashText 命中“左肺”、“上叶”，生成包含 `partlist` 的锚点。
3. **短句定位**：`resplit_sentence_by_entities` 保留短句原貌，并将实体坐标定位到短句内。
4. **方位补全**：`extract_orientation` 识别“左”字，将其写入 `orientation`。
5. **疾病描述**：
   - 对“左肺”实体，默认后置模式捕获“结节，伴轻度磨玻璃影”。
   - 对“上叶”实体，右侧描述为空，左侧为“左肺上叶见结节，伴轻度磨玻璃影”，倒置模式返回“结节，伴轻度磨玻璃影”。

此后阳性判断与合并模块会按需精炼结果，形成结构化记录：`keyword="左肺"`，`illness="结节伴轻度磨玻璃影"`。

## 扩展建议

- **新增解剖词**：在 `knowledgegraph.xlsx` 中补充并维护同义词、坐标信息；无需改动代码即可生效。
- **优化描述规则**：调整 `config.ini` 的 `deny_words`、`tipwords` 等，或在 `get_illness_description` 中加入新的句式分支，以覆盖更多报告风格。
- **引入测试样本**：为典型报告增加单元测试或集成脚本，验证 `keyword` 与 `illness` 抽取的准确性与稳定性。

通过理解上述流程，您可以有针对性地扩展词库、调优规则或迁移到新的医疗科室与设备类型。