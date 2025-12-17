## 先验知识处理
1. 当句子（short_sentence）中包含脊柱相关词语（spine_words）时，从候选实体中去除明显不相关的“女性附件”，然后再进入下一轮消歧
   原代码：
        if re.search(rf"{spine_words}",ambiguity[0]['primary']):
            ambiguity=[x for x in ambiguity if "女性附件" not in x['partlist']]
2. 在基于检查部位进行消歧时，同时满足以下情况时，直接返回结果，不再进行后续消歧步骤：
- 假设部位消歧后的实体集合为filtered，消歧前的候选实体集合为candidates
- len(filtered)<len(candidates)，或者filtered中任何一个实体的partlist中包含“上肢”或者“下肢”
- filtered中任何一个实体的的partlist中都不包含“脊柱”和“皮肤软组织”
3. 在基于上下文交替进行消歧时，如果相邻实体的句子（short_sentence）中包含脊柱相关词语（spine_words），则从候选实体集合中去除"partlist中包含'女性附件'的实体"，再进行下一步骤