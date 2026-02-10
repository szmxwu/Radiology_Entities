
from Extract_Entities import text_extrac_process
import configparser
import numpy as np
import re
import pandas as pd
from flashtext.keyword import KeywordProcessor 
conf_user = configparser.ConfigParser()
conf_user.read("config/user_config.ini", encoding="utf-8")
subtraction = conf_user.get("Part_standard", "subtraction").split("|")
Position_orientation = conf_user.get("Part_standard", "Position_orientation")
Exam_orientation = conf_user.get("Part_standard", "Exam_orientation")
Exam_enhance = conf_user.get("Part_standard", "Exam_enhance")
second_part = conf_user.get("Part_standard", "second_part").split("|")
dul_part = conf_user.get("Part_standard", "dul_part").split("|")
def Get_special_exam(exam):
    """从excel部位字典中读取keyword."""
    partdic = {}
    for index, row in exam.iterrows():
        Partlist = []
        parts = [[], [], []]
        if row["三级项目"] is not np.nan:
            parts[2] = row['三级项目'].split("|")
            Partlist.append(parts[2][0])

        if row["二级项目"] is not np.nan:
            parts[1] = row['二级项目'].split("|")
            Partlist.append(parts[1][0])

        if row["一级项目"] is not np.nan:
            parts[0] = row['一级项目'].split("|")
            Partlist.append(parts[0][0])

        for i in range(3):
            newlist = Partlist[::-1]
            newlist = newlist[:i+1]
            if parts[i] != []:
                partdic[tuple(newlist)] = parts[i]
    return partdic

# 特殊检查项目字典读取
ct_special = Get_special_exam(pd.read_excel("config/exam_special.xlsx", sheet_name=0))
dr_special = Get_special_exam(pd.read_excel("config/exam_special.xlsx", sheet_name=1))
mr_special = Get_special_exam(pd.read_excel("config/exam_special.xlsx", sheet_name=2))
# 计算部位数量
def merge_intervals(a_list_of_intervals):
    # 求两个区间的并集
    a_list_of_intervals = [list(x) for x in a_list_of_intervals]
    sorted_intervals = sorted(a_list_of_intervals, key=lambda x: x[0])
    temp = []
    for interval in sorted_intervals:
        if temp and temp[-1][1] >= interval[0]:
            temp[-1][1] = max(temp[-1][1], interval[1])
        else:
            temp.append(interval)
    return temp
def get_standardPart(studypart:str, modality:str):
    """解析检查部位获得标准化的部位列表，包括部位分类、检查方式、患者方位、检查方位、特殊检查."""
    studypart_analyze = text_extrac_process(studypart,version="标题",modality=modality) if studypart else []
    if len(studypart_analyze) == 0:
        return {
            'StandardPart':'',
            'parts_sum': 0,
            'Part_list':[]
            }
    starts = set([d['sentence_start'] for d in studypart_analyze])
    "在多个备选部位中挑选坐标范围最长的部位"
    clearUp = []
    for start in starts:
        temp = [x for x in studypart_analyze if x['sentence_start'] == start]
        for item in temp:
            if len(item['axis']) == 1:
                item['axis']=item['axis'][0]
                item['partlist']=item['partlist'][0]
                item['root']=item['partlist'][0]
                if item['partlist'][0] in second_part and len(item['partlist'])>1:
                    item['root']=item['partlist'][1]
                clearUp.append(item)
            else:
                axis_length = max([x[1]-x[0] for x in item['axis']])
                for index, x in enumerate(item['axis']):
                    if x[1]-x[0]==axis_length:
                        item['axis']=x
                        item['partlist']=item['partlist'][index]
                        if index>len(item['partlist'])-1:
                            print(item['axis'],item['partlist'])
                        
                        item['root']=item['partlist'][index]
                        if item['partlist'][index] in second_part and len(item['partlist'])>1:
                            item['root']=item['partlist'][1]
                        break
                clearUp.append(item)

    axis_list = []
    # if modality=="CT":
    for sub in subtraction:
        sub_index = [i for i, d in enumerate(
            clearUp) if sub in d['original_short_sentence']]
        for i in sub_index:
            if clearUp[i]['axis'][1]-clearUp[i]['axis'][0]>1:
                clearUp[i]['axis'] = (
                    clearUp[i]['axis'][0], clearUp[i]['axis'][1]-1)
    axis_list += [d['axis'] for d in clearUp]
    axis_list = merge_intervals(axis_list)
    parts_sum = sum(np.ceil([x[1]-x[0] for x in axis_list]))

    studyparts = set([d['root'] for d in clearUp])
    result = []
    for root in studyparts:
        part_dict = {}
        part_analyze = [d for d in clearUp if d['root'] == root]
        primary = ''.join([d['short_sentence'] for d in part_analyze])
        primary = primary.replace("两", '双')
        part_dict['Position_orientation'] = ''
        part_dict['Exam_orientation'] = ''
        part_dict['Exam_method'] = '平扫'
        part_dict['Exam_special'] = ''
        part_dict['root'] = root
        part_dict['position'] = list(set(d['position'] for d in part_analyze))
        if root in dul_part:
            part_dict['Position_orientation'] = re.findall(Position_orientation, primary)
            if (("左" in part_dict['Position_orientation'] and "右" in part_dict['Position_orientation']) or
                    "双" in part_dict['Position_orientation']):
                part_dict['Position_orientation'] = '双'
                if part_analyze[0]['axis'][0]>299:
                    parts_sum += 1
        part_dict['Position_orientation'] = list(
            set(part_dict['Position_orientation']))
        part_dict['Exam_orientation'] = re.findall(Exam_orientation, primary)
        part_dict['Exam_orientation'] = list(
            set(part_dict['Exam_orientation']))
        if "平扫" in primary and "增强" in primary:
            part_dict['Exam_method'] = '平扫+增强'
        elif re.search(rf"{Exam_enhance}", primary):
            part_dict['Exam_method'] = "增强"
        if modality == "DR" or modality == "CR" or modality == "MG" or modality == "DX":
            dict_special = dr_special
            if len(part_dict['Exam_orientation']) > 1:
                parts_sum += len(part_dict['Exam_orientation'])-1
        elif modality == "MR":
            dict_special = mr_special
        else:
            dict_special = ct_special
            if len(part_dict['Exam_orientation']) > 1:
                parts_sum += len(part_dict['Exam_orientation'])-1    
        Special_Processor = KeywordProcessor()
        Special_Processor.add_keywords_from_dict(dict_special)
        part_dict['Exam_special'] = list(
            set(Special_Processor.extract_keywords(primary)))
        result.append(part_dict)

    return {
        'StandardPart':",".join(studyparts),
        'parts_sum': parts_sum,
        'Part_list':result
        }
    
if __name__ == "__main__":
    test=get_standardPart("腰椎MRI平扫未见明显异常。腰背部筋膜炎。",modality="MR")
    print(test)