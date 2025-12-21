from Extract_Entities import report_extrac_process,text_extrac_process,Report,ignore_conditions,save_to_jsonl
import json
import time
import pandas as pd
from tqdm import tqdm
import os
import glob
import multiprocessing  # 导入多进程模块
import threading
import tempfile
from pathlib import Path
from typing import Optional
import configparser
from pprint import pprint
import numpy as np
import re
from functools import lru_cache
# import sentence_coherence 
from random import sample
import time
from datetime import datetime
from radiology_classifier import call_llm_api
from Extract_Entities import text_extrac_process
from dotenv import load_dotenv
load_dotenv()
LLM_API_URL = os.getenv('LLM_API_URL')
LLM_MODEL_NAME = os.getenv('LLM_MODEL_NAME')


def partlist_to_str(pl):
    # pl 可能是列表或已经是字符串
    try:
        if isinstance(pl, str):
            # 尝试解析为 JSON
            import ast
            try:
                parsed = ast.literal_eval(pl)
            except Exception:
                return pl
            pl = parsed
        if not pl:
            return ''
        parts = []
        for item in pl:
            if isinstance(item, (list, tuple)):
                parts.append('/'.join([str(x) for x in item if x is not None and x != '']))
            else:
                parts.append(str(item))
        return ','.join(parts)
    except Exception:
        return str(pl)

@lru_cache(maxsize=5000)
def build_groundTruth_prompt(radiology_diagnosis:str,clinical_diagnosis:str)->str:
    """
    构建用于生成金标准的提示词。
    """

    prompt=f"""
## 目标
- 你是一名专业的放射科医生，你的任务是从结合放射诊断报和临床诊断，提取金标准诊断。/no_think
## 要求
- 首先确认放射诊断和临床诊断是否具有相关性，如果均没有相关性，请直接回复“无法确认”
- 如果放射诊断和临床诊断存在冲突，请优先参考临床诊断
- 请综合放射诊断和临床诊断，总结出标准化的医学诊断结论，要求简洁明了，避免冗长描述

## 输入:
- 放射诊断:"{radiology_diagnosis}"
- 临床诊断:"{clinical_diagnosis}"
## 输出格式：
- 直接输出你的诊断结论文本，不需要任何多余的说明
"""
    return prompt


def merge_excel_files(corpus_dir='radiology_data'):
    # 获取所有Excel文件路径
    excel_files = glob.glob(os.path.join(corpus_dir, "all_data_match*.xlsx"))
    
    # 读取并合并所有Excel文件
    dataframes = []
    for file in excel_files:
        try:
            df = pd.read_excel(file)
            dataframes.append(df)
        except Exception as e:
            print(f"Error reading file {file}: {e}")
    
    # 合并所有数据
    if not dataframes:
        raise ValueError("未找到任何有效的Excel文件")
    
    combined_df = pd.concat(dataframes, ignore_index=True)
    # combined_df = combined_df.drop_duplicates("结论").reset_index(drop=True)
    # combined_df=combined_df[:1000]
    print(f"Finished merging {len(excel_files)} files; total {len(combined_df)} reports")
    return combined_df

def matche_radiology_clinical(partlist,orientation,clinical_diagnosis)->bool:
    clinical=text_extrac_process(clinical_diagnosis)
    for item in clinical:
        item_partlist=partlist_to_str(item['partlist'])
        if (item['orientation']=="左" and orientation=="右") or (item['orientation']=="右" and orientation=="左"):
            continue
        parts=item_partlist.split(',')
        for part in parts:
            if part in partlist or partlist in part:
                return True
    return False
def main():
    db_path = 'radiology_data/reports.db'
    corpus_dir = 'radiology_data'
    excel_df = merge_excel_files(corpus_dir=corpus_dir)
    excel_df['groundTruth'] = np.nan    
    # 创建数据库连接
    import sqlite3
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    for index,row in excel_df.iterrows():
        if pd.isna(row['病理']) or pd.isna(row['出院诊断']):
            continue
        cur.execute(f'select partlist,orientation,original_short_sentence from reports where 影像号="{row["影像号"]}" and report_field="conclusion" ')
        conn.commit()
        res=cur.fetchall()
        if not res:
            continue
        for item in res:
            clinical_diagnosis = row['出院诊断'] + '; ' + row['病理']
            radiology_diagnosis = item[2]
            partlist = item[0]
            orientation = item[1]
            if not matche_radiology_clinical(partlist, orientation, clinical_diagnosis):
                continue
            prompt = build_groundTruth_prompt(radiology_diagnosis, clinical_diagnosis)
            response_text = call_llm_api(prompt, LLM_MODEL_NAME)
            if "无法判断" in response_text or "无法确认" in response_text:
                excel_df.at[index, 'groundTruth'] = radiology_diagnosis
            else:
                excel_df.at[index, 'groundTruth'] = response_text    
   